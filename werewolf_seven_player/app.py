from flask import Flask, jsonify, render_template, request
from flask_socketio import SocketIO, close_room, emit, join_room, leave_room
import os
import random
import secrets
import string


# ============================================================
# 1. 基本設定
# ============================================================

app = Flask(__name__)
app.config['APP_ENV'] = os.environ.get(
    'APP_ENV', 'development'
).strip().lower()
app.config['ENABLE_TEST_TOOLS'] = app.config['APP_ENV'] != 'production'
secret_key = os.environ.get('SECRET_KEY', '').strip()
if (
    not secret_key
    and app.config['APP_ENV'] == 'production'
):
    raise RuntimeError('SECRET_KEY must be configured in production.')
app.config['SECRET_KEY'] = secret_key or secrets.token_urlsafe(32)
app.config['DEBUG'] = (
    app.config['APP_ENV'] == 'development'
    and os.environ.get('FLASK_DEBUG', 'true').strip().lower()
    in {'1', 'true', 'yes', 'on'}
)

cors_origins = [
    origin.strip()
    for origin in os.environ.get('CORS_ALLOWED_ORIGINS', '').split(',')
    if origin.strip()
]
app.config['SOCKETIO_CORS_ALLOWED_ORIGINS'] = cors_origins or None
socketio = SocketIO(
    app,
    cors_allowed_origins=app.config['SOCKETIO_CORS_ALLOWED_ORIGINS']
)

rooms = {}

TEST_ROLES = [
    '狼人', '狼人',
    '女巫',
    '預言家',
    '村民', '村民', '村民'
]
ROLES = TEST_ROLES

# The old test-room flow deliberately stays a seven-player game.
PLAYER_COUNT = 7
ALLOW_FIRST_NIGHT_SELF_SAVE = True
MIN_PLAYER_COUNT = 6
MAX_PLAYER_COUNT = 18

WOLF_ROLES = (
    '狼人', '狼王', '隱狼', '白狼王', '狼美人',
    '惡靈騎士', '石像鬼', '血月使徒'
)
GOD_ROLES = (
    '預言家', '女巫', '獵人', '守衛', '白痴', '訓熊師',
    '禁言長老', '攝夢人', '騎士', '魔術師', '獵魔人',
    '烏鴉', '守墓人', '占卜師'
)
CIVILIAN_ROLES = ('平民', '老流氓')
THIRD_PARTY_ROLES = ('野孩子', '盜賊', '炸彈人', '丘比特')
ALL_ROLES = WOLF_ROLES + GOD_ROLES + CIVILIAN_ROLES + THIRD_PARTY_ROLES
REPEATABLE_ROLES = {'狼人', '平民'}
DEFAULT_GOD_ORDER = (
    '預言家', '女巫', '獵人', '守衛', '白痴', '訓熊師',
    '禁言長老', '攝夢人', '騎士', '魔術師', '獵魔人',
    '烏鴉', '守墓人', '占卜師'
)
PLAYER_PRESETS = {
    6: (2, 2, 2),
    7: (2, 2, 3),
    8: (3, 3, 2),
    9: (3, 3, 3),
    10: (3, 3, 4),
    11: (4, 4, 3),
    12: (4, 4, 4),
    13: (4, 4, 5),
    14: (5, 5, 4),
    15: (5, 5, 5),
    16: (5, 5, 6),
    17: (6, 6, 5),
    18: (6, 6, 6)
}
NIGHT_ROLE_ORDER = (
    '占卜師', '盜賊', '丘比特', '野孩子', '守衛', '魔術師',
    '狼人', '狼美人', '隱狼', '石像鬼', '女巫', '預言家',
    '守墓人', '訓熊師', '禁言長老', '攝夢人', '獵魔人',
    '烏鴉', '獵人', '狼王'
)
WOLF_KILL_ROLES = set(WOLF_ROLES) - {'隱狼', '石像鬼'}


# ============================================================
# 2. 房間與玩家基本工具
# ============================================================

def room_code_new():
    """產生不重複的六位房間代碼。"""
    while True:
        code = ''.join(
            random.choices(string.ascii_uppercase + string.digits, k=6)
        )

        if code not in rooms:
            return code


def default_role_setup(player_count):
    """依照提供的人數表產生可供主持人調整的預設陣容。"""
    wolves, gods, civilians = PLAYER_PRESETS[player_count]
    return (
        ['狼人'] * wolves
        + list(DEFAULT_GOD_ORDER[:gods])
        + ['平民'] * civilians
    )


def valid_role_setup(roles, player_count):
    """檢查角色牌數量、名稱與唯一角色限制。"""
    if not isinstance(roles, list) or len(roles) != player_count:
        return False

    if any(
        not isinstance(role, str) or role not in ALL_ROLES
        for role in roles
    ):
        return False

    counts = {}
    for role in roles:
        counts[role] = counts.get(role, 0) + 1

    return all(
        role in REPEATABLE_ROLES or count == 1
        for role, count in counts.items()
    )


def role_faction(room, player):
    """依角色變化狀態取得目前陣營。"""
    role = player.get('role')

    if (
        room.get('cupid_faction') == 'third_party'
        and player.get('seat_number', player['number'])
        in room.get('couple', [])
    ):
        return 'third_party'

    if role in WOLF_ROLES:
        return 'wolf'

    if role == '野孩子' and player.get('transformed_wolf'):
        return 'wolf'

    if role == '丘比特':
        return room.get('cupid_faction', 'good')

    if role == '炸彈人':
        return 'third_party'

    if role == '盜賊':
        stolen_role = player.get('stolen_role')
        if stolen_role in WOLF_ROLES:
            return 'wolf'
        if stolen_role == '炸彈人':
            return 'third_party'
        if stolen_role == '野孩子':
            return 'good'

    return 'good'


def living_faction(room, faction):
    return [
        player for player in room['players']
        if player['alive'] and role_faction(room, player) == faction
    ]


def player_sid(room, sid):
    """
    根據 Socket ID 找到玩家。

    正式房間：
        直接使用目前連線的 Socket ID。

    測試房間：
        主持人可以透過 test_sessions 切換控制的虛擬玩家。
        多視窗則會將各視窗連線綁定到指定虛擬玩家。
    """
    if room.get('test_mode'):
        sid = room.get('test_sessions', {}).get(sid, sid)

    return next(
        (player for player in room['players'] if player['sid'] == sid),
        None
    )


def player_action_sid(player):
    """取得目前或暫離玩家的行動紀錄識別碼。"""
    return player.get('detached_sid') or player.get('sid')


def player_no(room, number):
    """根據玩家編號取得玩家資料。"""
    try:
        number = int(number)
    except (TypeError, ValueError):
        return None

    return next(
        (player for player in room['players'] if player['number'] == number),
        None
    )


def public_players(room):
    """取得可以公開給所有玩家的資訊。"""
    return [
        {
            key: player.get(key)
            for key in (
                'name',
                'number',
                'is_host',
                'alive',
                'has_voted',
                'can_vote',
                'is_sheriff',
                'silenced'
            )
        }
        for player in room['players']
    ]


def host_only(room):
    """確認目前連線是否為房主／主持人。"""
    return room['host'] == request.sid


def session_has_room_identity(sid, room):
    """確認 Socket 是否仍綁定正式房間中的主持人或玩家身分。"""
    return (
        room.get('host') == sid
        or room.get('host_detached_sid') == sid
        or any(
            player.get('sid') == sid
            or player.get('detached_sid') == sid
            for player in room['players']
        )
    )


def has_room_identity(data, sid):
    """避免同一個正式房間重連憑證建立或加入其他房間。"""
    host_token = data.get('host_token')
    player_token = data.get('player_token')

    for room in rooms.values():
        if room.get('test_mode'):
            continue

        if session_has_room_identity(sid, room):
            return True

        saved_host_token = room.get('host_recovery_token')
        if (
            isinstance(host_token, str)
            and isinstance(saved_host_token, str)
            and secrets.compare_digest(saved_host_token, host_token)
        ):
            return True

        for player in room['players']:
            saved_player_token = player.get('recovery_token')
            if (
                isinstance(player_token, str)
                and isinstance(saved_player_token, str)
                and secrets.compare_digest(saved_player_token, player_token)
            ):
                return True

    return False


def has_identity_in_other_room(sid, room_code):
    return any(
        code != room_code
        and not room.get('test_mode')
        and session_has_room_identity(sid, room)
        for code, room in rooms.items()
    )


def error(message):
    """向目前連線傳送錯誤訊息。"""
    emit('error_message', {'message': message})


def state(room):
    """取得一般房間狀態。"""
    return {
        'room_code': room['code'],
        'host_mode': room['host_mode'],
        'started': room['started'],
        'phase': room['phase'],
        'players': public_players(room),
        'night_number': room['night_number'],
        'player_count': room.get('player_count', PLAYER_COUNT),
        'role_setup': (
            room.get('role_setup', [])
            if not room['started'] else None
        ),
        'night_stage': None,
        'sheriff_number': room.get('sheriff_number'),
        'sheriff_enabled': room.get('sheriff_enabled', False),
        'sheriff_candidates': [
            {
                'number': player['number'],
                'name': player['name']
            }
            for player in room['players']
            if (
                player['alive']
                and player.get('seat_number', player['number'])
                in room.get('sheriff_candidates', [])
            )
        ],
        'test_mode': room.get('test_mode', False)
    }


def player_reconnect_state(room, player):
    """建立只包含指定玩家可見私人資訊的重連資料。"""
    data = {
        'role': player.get('role'),
        'has_voted': player['has_voted'],
        'witch_submitted': False,
        'seer_submitted': False,
        'sheriff_voted': request.sid in room.get('sheriff_votes', {})
    }

    action = role_action_submission(room, player)
    if action is not None:
        data['role_action_submitted'] = True
        data['role_action'] = action
    else:
        data['role_action_submitted'] = False

    if player.get('role') == '女巫':
        data['witch_submitted'] = (
            room['night_actions'].get('witch_action') is not None
        )

    if player.get('role') == '預言家':
        action = room['night_actions'].get('seer_action')
        data['seer_submitted'] = action is not None

        if action:
            target = (
                seat_player(room, action.get('target_seat'))
                or player_no(room, action.get('target_number'))
            )
            data['seer_result'] = {
                'target_number': target['number'] if target else None,
                'target_name': target['name'] if target else '',
                'result': (
                    '壞人（狼人）'
                    if action['is_werewolf']
                    else '好人'
                )
            }

    return data


# ============================================================
# 3. 測試模式資料與同步
# ============================================================

def test_player_view_data(room, player):
    """
    產生單一測試玩家視窗可以取得的資料。

    不公開其他玩家的角色，只提供目前玩家執行行動所需的資訊。
    """
    wolf_target = player_no(
        room,
        room['night_actions'].get('wolf_target')
    )

    data = {
        'room_code': room['code'],
        'test_mode': True,
        'phase': room['phase'],
        'night_number': room['night_number'],
        'players': public_players(room),
        'my_player': {
            'number': player['number'],
            'name': player['name'],
            'role': player.get('role'),
            'alive': player['alive'],
            'has_voted': player['has_voted']
        }
    }

    # 女巫需要知道狼人襲擊目標與藥水剩餘狀態。
    if player.get('role') == '女巫':
        data.update({
            'wolf_target': (
                {
                    'number': wolf_target['number'],
                    'name': wolf_target['name']
                }
                if wolf_target else None
            ),
            'antidote_available': room['potions']['antidote'],
            'poison_available': room['potions']['poison'],
            'allow_self_save': (
                ALLOW_FIRST_NIGHT_SELF_SAVE
                and room['night_number'] == 1
            )
        })

    return data


def test_host_view_data(room):
    """產生主持人專用的完整測試資訊。"""
    return {
        'room_code': room['code'],
        'test_mode': True,
        'phase': room['phase'],
        'night_number': room['night_number'],
        'players': [
            {
                **{
                    key: player.get(key)
                    for key in (
                        'name',
                        'number',
                        'role',
                        'alive',
                        'has_voted',
                        'is_host'
                    )
                }
            }
            for player in room['players']
        ],
        'potions': room['potions'],
        'night_actions': room['night_actions'],
        'votes': room['votes']
    }


def broadcast_test_state(room):
    """同步測試房間的完整狀態。"""
    if not room.get('test_mode'):
        return

    # 主持人可以看到所有玩家的角色與狀態。
    socketio.emit(
        'test_state_update',
        test_host_view_data(room),
        to=room['host']
    )

    # 每個玩家視窗只能看到自己的角色。
    for sid, virtual_sid in room['test_sessions'].items():

        if sid == room['host']:
            continue

        player = next(
            (
                player for player in room['players']
                if player['sid'] == virtual_sid
            ),
            None
        )

        if player:
            socketio.emit(
                'test_state_update',
                test_player_view_data(room, player),
                to=sid
            )


def broadcast_state(room):
    """同步一般房間狀態，測試房間另外同步完整測試資訊。"""
    socketio.emit(
        'state_update',
        state(room),
        to=room['code']
    )

    broadcast_test_state(room)


def create_virtual_players(code):
    """建立七名測試玩家，並產生各自的視窗識別碼。"""
    players = []
    tokens = {}

    for number in range(1, PLAYER_COUNT + 1):
        token = secrets.token_urlsafe(24)

        players.append({
            'sid': f'test-player:{code}:{number}',
            'name': f'測試玩家 {number}',
            'number': number,
            'seat_number': number,
            'is_host': False,
            'alive': True,
            'has_voted': False,
            'role': None
        })

        tokens[number] = token

    return players, tokens


def assign_test_roles(room):
    """隨機分配七人局角色。"""
    roles = ROLES.copy()
    random.shuffle(roles)

    for player, role in zip(room['players'], roles):
        player.update({
            'role': role,
            'alive': True,
            'has_voted': False
        })


def reset_test_game(room):
    """重置測試遊戲，但保留房間及玩家視窗識別碼。"""
    assign_test_roles(room)

    room.update({
        'started': True,
        'phase': 'ready',
        'night_number': 0,
        'night_actions': {
            'wolf_targets': {},
            'wolf_target': None,
            'witch_action': None,
            'seer_action': None
        },
        'potions': {
            'antidote': True,
            'poison': True
        },
        'votes': {},
        'last_day_eliminated': None
    })


# ============================================================
# 4. 勝負判定
# ============================================================

def alive_role(room, role):
    """確認指定角色是否仍有存活玩家。"""
    return any(
        player.get('role') == role and player['alive']
        for player in room['players']
    )


def winner(room):
    """判斷目前是否有陣營獲勝。"""
    alive_players = [
        player for player in room['players']
        if player['alive']
    ]

    if room.get('test_mode'):
        wolves = sum(
            player.get('role') == '狼人'
            for player in alive_players
        )
        good_players = len(alive_players) - wolves

        if wolves == 0:
            return '好人陣營'

        if wolves >= good_players:
            return '狼人陣營'

        return None

    if room.get('winner_override'):
        return room['winner_override']

    third_party = living_faction(room, 'third_party')
    couple = room.get('couple') or []
    cupid = next(
        (
            player for player in room['players']
            if player.get('role') == '丘比特'
        ),
        None
    )
    if room.get('cupid_faction') == 'third_party' and cupid:
        couple_seats = set(couple)
        cupid_seat = cupid.get('seat_number', cupid['number'])
        team_seats = couple_seats | {cupid_seat}
        living_seats = {
            player.get('seat_number', player['number'])
            for player in alive_players
        }
        if (
            team_seats
            and team_seats <= living_seats
            and living_seats == team_seats
        ):
            return '第三方情侶'

    if third_party:
        return None

    wolves = len(living_faction(room, 'wolf'))
    good_players = len(living_faction(room, 'good'))

    if wolves == 0:
        return '好人陣營'

    if wolves >= good_players:
        return '狼人陣營'

    return None


def end_if_won(room):
    """若已有陣營獲勝，結束遊戲。"""
    win = winner(room)

    if not win:
        return False

    room['phase'] = 'ended'

    socketio.emit(
        'game_over',
        {
            'winner': win,
            'message': f'{win}獲勝！',
            'players': public_players(room)
        },
        to=room['code']
    )

    broadcast_state(room)
    return True


# ============================================================
# 5. 狼人行動
# ============================================================

def wolves_state(room):
    """整理存活狼人可見的隊友及襲擊選擇狀態。"""
    wolves = alive_wolves(room)
    actors = alive_wolf_killers(room)
    actor_seats = {
        player.get('seat_number', player['number'])
        for player in actors
    }

    choices = []
    selected_targets = []

    for wolf in wolves:
        action_sid = player_action_sid(wolf)
        target_number = room['night_actions'].get('wolf_targets', {}).get(
            action_sid
        )

        target = (
            player_no(room, target_number)
            if target_number is not None
            else None
        )

        if not target or not target['alive']:
            target_number = None
            target_name = None
        else:
            target_name = target['name']
            if wolf.get('seat_number', wolf['number']) in actor_seats:
                selected_targets.append(target['number'])

        choices.append({
            'player_number': wolf['number'],
            'player_name': wolf['name'],
            'target_number': target_number,
            'target_name': target_name,
            'can_select': (
                wolf.get('seat_number', wolf['number']) in actor_seats
            )
        })

    all_selected = bool(actors) and len(selected_targets) == len(actors)
    same_target = (
        all_selected and len(set(selected_targets)) == 1
    )

    if same_target:
        status = '所有狼人已選擇相同目標'
    elif all_selected:
        status = '狼人選擇不一致'
    else:
        status = '尚有狼人未選擇目標'

    return {
        'choices': choices,
        'total_werewolves': len(actors),
        'selected_count': len(selected_targets),
        'all_selected': all_selected,
        'same_target': same_target,
        'agreed_target_number': (
            selected_targets[0] if same_target else None
        ),
        'status': status
    }


def broadcast_wolves(room):
    """將狼人選擇狀態同步給存活狼人及主持人。"""
    info = wolves_state(room)

    for player in alive_wolves(room):
        if player.get('sid'):
            socketio.emit(
                'werewolf_action_update',
                info,
                to=player['sid']
            )

    if room['host_mode'] == 'moderator' and room.get('host'):
        socketio.emit(
            'werewolf_action_update',
            info,
            to=room['host']
        )

    broadcast_test_state(room)


# ============================================================
# 6. 遊戲開始與夜晚流程
# ============================================================

def send_game_started(room):
    """將角色資訊分別傳送給正式玩家。"""
    for player in room['players']:
        socketio.emit(
            'game_started',
            {
                'role': player['role'],
                'is_host': player['is_host'],
                'player_number': player['number'],
                'players': public_players(room),
                'room_code': room['code'],
                'host_mode': room['host_mode'],
                'phase': room['phase'],
                'test_mode': room.get('test_mode', False)
            },
            to=player['sid']
        )

    if room['host_mode'] == 'moderator':
        socketio.emit(
            'game_started',
            {
                'is_moderator': True,
                'is_host': True,
                'players': public_players(room),
                'room_code': room['code'],
                'host_mode': room['host_mode'],
                'phase': room['phase'],
                'test_mode': room.get('test_mode', False)
            },
            to=room['host']
        )

    broadcast_test_state(room)


def send_role_stage(room, event):
    """依照階段傳送女巫或預言家的專屬資訊。"""
    wolf_target = player_no(
        room,
        room['night_actions'].get('wolf_target')
    )

    for player in room['players']:
        payload = {
            'role': player.get('role'),
            'is_moderator': False
        }

        if event == 'witch_started' and player.get('role') == '女巫':
            payload.update({
                'wolf_target': (
                    {
                        'number': wolf_target['number'],
                        'name': wolf_target['name']
                    }
                    if wolf_target else None
                ),
                'antidote_available': room['potions']['antidote'],
                'poison_available': room['potions']['poison'],
                'allow_self_save': (
                    ALLOW_FIRST_NIGHT_SELF_SAVE
                    and room['night_number'] == 1
                )
            })

        if event == 'seer_started':
            payload.update({
                'players': public_players(room),
                'player_number': player['number']
            })

        socketio.emit(event, payload, to=player['sid'])

    if room['host_mode'] == 'moderator':
        socketio.emit(
            event,
            {'is_moderator': True},
            to=room['host']
        )


def seat_player(room, seat_number):
    """以不受號碼牌交換影響的固定席次取得玩家。"""
    try:
        seat_number = int(seat_number)
    except (TypeError, ValueError):
        return None

    return next(
        (
            player for player in room['players']
            if player.get('seat_number', player['number']) == seat_number
        ),
        None
    )


def update_sheriff_number(room):
    sheriff = next(
        (
            player for player in room['players']
            if player['alive'] and player.get('is_sheriff')
        ),
        None
    )
    room['sheriff_number'] = sheriff['number'] if sheriff else None


def alive_wolf_killers(room, exclude=None):
    """取得目前能參與狼人襲擊的存活狼人。"""
    excluded = set(exclude or ())
    return [
        player for player in room['players']
        if (
            player['alive']
            and role_faction(room, player) == 'wolf'
            and (
                player.get('role') != '隱狼'
                or player.get('awakened_wolf')
            )
            and player.get('role') != '石像鬼'
            and player.get('seat_number') not in excluded
        )
    ]


def alive_wolves(room):
    """取得所有存活狼人陣營玩家，包括不參與襲擊的狼人角色。"""
    return [
        player for player in room['players']
        if player['alive'] and role_faction(room, player) == 'wolf'
    ]


def night_stage_players(room, role):
    """取得當前夜晚階段需要喚醒的玩家。"""
    if role == '訓熊師':
        return []

    if role in ('獵人', '狼王'):
        return []

    if (
        role in ('盜賊', '丘比特', '野孩子')
        and room['night_number'] != 1
    ):
        return []

    if (
        role == '占卜師'
        and any(
            player.get('role') == '占卜師' and player.get('used_fortune')
            for player in room['players']
        )
    ):
        return []

    if role == '狼人':
        return alive_wolf_killers(room)

    if role == '隱狼':
        hidden = [
            player for player in room['players']
            if player['alive'] and player.get('role') == '隱狼'
        ]
        other_wolves = alive_wolf_killers(room)
        if room['night_number'] == 1 or not other_wolves:
            return hidden
        return []

    players = [
        player for player in room['players']
        if player['alive'] and player.get('role') == role
    ]

    if room.get('suppress_gods_this_night') and role in GOD_ROLES:
        return []

    if role == '獵魔人' and room['night_number'] < 2:
        return []

    if role == '守墓人' and (
        room['night_number'] < 2
        or room.get('last_day_eliminated_faction') is None
    ):
        return []

    return players


def night_stage_description(role):
    return {
        '占卜師': '可選擇一次綁定一名玩家及其左右兩位存活玩家。',
        '盜賊': '選擇一張場外身份牌；若兩張都是狼人，必須選狼人。',
        '丘比特': '第一夜選擇兩名玩家成為情侶。',
        '野孩子': '第一夜選擇一名榜樣玩家。',
        '守衛': '選擇一名玩家守護；不可連續兩晚守護同一人。',
        '魔術師': '可交換兩名玩家的號碼牌；每名玩家全場只可被交換一次。',
        '狼人': '存活狼人須選擇相同的襲擊目標。',
        '狼美人': '魅惑一名玩家；若被投票出局或被獵人槍殺，魅惑者也出局。',
        '隱狼': '第一夜得知其他狼人；其他狼人不會知道隱狼身份。',
        '石像鬼': '查驗一名玩家的角色；成為最後存活狼人時也可選擇襲擊。',
        '女巫': '可使用解藥或毒藥，一晚最多使用一瓶。',
        '預言家': '查驗一名玩家的陣營。',
        '守墓人': '得知上一個白天被投票出局者的陣營。',
        '訓熊師': '白天會得知兩側最近存活玩家中是否有狼人。',
        '禁言長老': '可禁言一名玩家至明日白天；不可連續兩晚禁言同一人。',
        '攝夢人': '選擇夢遊者；該玩家免疫當晚傷害。',
        '獵魔人': '第二夜起可狩獵一名玩家；若非狼人，獵魔人出局。',
        '烏鴉': '可詛咒一名玩家，使其在本次投票多承受一票。',
        '獵人': '夜間階段不選擇目標；若因狼殺或投票死亡，會獲得開槍機會。',
        '狼王': '夜間階段不選擇目標；除女巫毒殺或殉情外，死亡時可開槍。'
    }.get(role, '')


def current_targets(room, allow_self=True):
    return [
        {
            'value': player['number'],
            'label': f'{player["number"]} 號｜{player["name"]}'
        }
        for player in room['players']
        if player['alive'] and (allow_self or player['sid'] != request.sid)
    ]


def role_action_fields(room, player, role):
    if (
        role == '隱狼'
        and room['night_number'] == 1
        and alive_wolf_killers(room)
    ):
        return []

    def target_field(name, label, allow_self=True, exclude_seats=None):
        excluded = set(exclude_seats or ())
        return {
            'name': name,
            'label': label,
            'options': [
                {
                    'value': target['number'],
                    'label': (
                        f'{target["number"]} 號｜{target["name"]}'
                    )
                }
                for target in room['players']
                if (
                    target['alive']
                    and (allow_self or target['sid'] != player['sid'])
                    and target.get('seat_number') not in excluded
                )
            ]
        }

    if role in ('占卜師', '野孩子', '狼美人', '守衛', '隱狼',
                '禁言長老', '攝夢人', '獵魔人', '烏鴉',
                '獵人', '狼王'):
        no_self = role in ('野孩子', '狼美人', '獵魔人')
        excluded = (
            [room.get('previous_guarded')]
            if role == '守衛' else
            [room.get('previous_silenced')]
            if role == '禁言長老' else []
        )
        field = target_field(
            'target_number',
            '選擇目標',
            allow_self=not no_self,
            exclude_seats=excluded
        )
        return [field]

    if role == '盜賊':
        return [{
            'name': 'role_choice',
            'label': '選擇場外身份牌',
            'options': [
                {'value': option, 'label': option}
                for option in room.get('thief_options', [])
            ]
        }]

    if role in ('丘比特', '魔術師'):
        first = target_field('target_number', '第一名玩家')
        second = target_field('target_number_2', '第二名玩家')
        return [first, second]

    if role == '石像鬼':
        fields = [target_field('target_number', '查驗對象', False)]
        if not alive_wolf_killers(room):
            fields.append(target_field('target_number_2', '襲擊對象'))
        return fields

    return []


def role_action_submission(room, player):
    return room['night_actions'].get('role_actions', {}).get(
        player.get('seat_number', player['number'])
    )


def send_role_action_prompt(room, player):
    role = player.get('role')
    payload = {
        'role': role,
        'stage': room.get('night_stage'),
        'description': night_stage_description(role),
        'fields': role_action_fields(room, player, role),
        'submitted': role_action_submission(room, player) is not None
    }

    if role == '隱狼' and room['night_number'] == 1:
        payload['known_wolves'] = [
            {
                'number': wolf['number'],
                'name': wolf['name']
            }
            for wolf in alive_wolf_killers(room)
        ]

    if role == '守墓人':
        payload['last_eliminated_faction'] = (
            room.get('last_day_eliminated_faction')
        )

    existing = role_action_submission(room, player)
    if existing:
        payload['existing_action'] = existing

    socketio.emit('role_action_prompt', payload, to=player['sid'])


def activate_night_stage(room, role):
    room['night_stage'] = role
    room['night_stage_players'] = [
        player.get('seat_number', player['number'])
        for player in night_stage_players(room, role)
    ]

    if room['host_mode'] == 'moderator':
        socketio.emit(
            'host_role_stage',
            {'stage': role},
            to=room['host']
        )

    if role == '女巫':
        witch = night_stage_players(room, role)[0]
        socketio.emit(
            'witch_started',
            {
                'role': role,
                'is_moderator': False,
                'wolf_target': (
                    {
                        'number': player_no(
                            room,
                            room['night_actions'].get('wolf_target')
                        )['number'],
                        'name': player_no(
                            room,
                            room['night_actions'].get('wolf_target')
                        )['name']
                    }
                    if player_no(
                        room,
                        room['night_actions'].get('wolf_target')
                    ) else None
                ),
                'antidote_available': room['potions']['antidote'],
                'poison_available': room['potions']['poison'],
                'allow_self_save': (
                    ALLOW_FIRST_NIGHT_SELF_SAVE
                    and room['night_number'] == 1
                ),
                'submitted': (
                    room['night_actions'].get('witch_action') is not None
                )
            },
            to=witch['sid']
        )
    elif role == '預言家':
        seer = night_stage_players(room, role)[0]
        socketio.emit(
            'seer_started',
            {
                'role': role,
                'is_moderator': False,
                'players': public_players(room),
                'player_number': seer['number'],
                'submitted': (
                    room['night_actions'].get('seer_action') is not None
                )
            },
            to=seer['sid']
        )
    elif role == '守墓人':
        gravedigger = night_stage_players(room, role)[0]
        faction = room.get('last_day_eliminated_faction')
        socketio.emit(
            'gravekeeper_result',
            {
                'faction': (
                    '狼人陣營'
                    if faction == 'wolf' else '好人陣營'
                ),
                'number': room.get('last_day_eliminated')
            },
            to=gravedigger['sid']
        )
    elif role == '狼人':
        info = wolves_state(room)
        for wolf in night_stage_players(room, role):
            socketio.emit(
                'werewolf_targets',
                {
                    'targets': [
                        {
                            'number': target['number'],
                            'name': target['name']
                        }
                        for target in room['players']
                        if target['alive']
                    ],
                    'current_target': room['night_actions'][
                        'wolf_targets'
                    ].get(wolf['sid'])
                },
                to=wolf['sid']
            )
            socketio.emit(
                'werewolf_action_update',
                info,
                to=wolf['sid']
            )
        if room['host_mode'] == 'moderator':
            socketio.emit(
                'werewolf_action_update',
                info,
                to=room['host']
            )
    elif (
        role == '隱狼'
        and room['night_number'] == 1
        and alive_wolf_killers(room)
    ):
        for player in night_stage_players(room, role):
            send_role_action_prompt(room, player)
    else:
        for player in night_stage_players(room, role):
            send_role_action_prompt(room, player)

def advance_night_stage(room):
    """依照角色順序前進，略過未加入或當晚不可行動的角色。"""
    start = room.get('night_stage_index', -1) + 1

    for index in range(start, len(NIGHT_ROLE_ORDER)):
        role = NIGHT_ROLE_ORDER[index]
        actors = night_stage_players(room, role)
        if not actors:
            continue

        room['night_stage_index'] = index
        activate_night_stage(room, role)
        return True

    room['night_stage'] = None
    room['night_stage_players'] = []
    resolve_night(room)
    return False


def night_stage_is_ready(room):
    role = room.get('night_stage')
    actors = night_stage_players(room, role) if role else []

    if role == '狼人':
        info = wolves_state(room)
        return info['all_selected'] and info['same_target']

    if role == '守墓人':
        return True

    if role == '隱狼':
        other_wolves = alive_wolf_killers(room)
        if room['night_number'] == 1 and other_wolves:
            return True
        return all(
            player_action_sid(player)
            in room['night_actions']['wolf_targets']
            for player in actors
        )

    if role == '女巫':
        return room['night_actions'].get('witch_action') is not None

    if role == '預言家':
        return room['night_actions'].get('seer_action') is not None

    return all(
        role_action_submission(room, player) is not None
        for player in actors
    )


def player_neighbors(room, player):
    """取得座位左右兩側最近的存活玩家。"""
    ordered = sorted(
        room['players'],
        key=lambda item: item.get('seat_number', item['number'])
    )
    index = ordered.index(player)
    neighbors = []

    for direction in (-1, 1):
        for offset in range(1, len(ordered)):
            candidate = ordered[(index + direction * offset) % len(ordered)]
            if candidate['alive']:
                neighbors.append(candidate)
                break

    return neighbors


def emit_role_stage_progress(room):
    if room['host_mode'] == 'moderator':
        actors = night_stage_players(room, room.get('night_stage'))
        done = sum(
            role_action_submission(room, player) is not None
            or (
                room['night_stage'] == '狼人'
                and player_action_sid(player)
                in room['night_actions']['wolf_targets']
            )
            or (
                room['night_stage'] == '女巫'
                and room['night_actions'].get('witch_action') is not None
            )
            or (
                room['night_stage'] == '預言家'
                and room['night_actions'].get('seer_action') is not None
            )
            for player in actors
        )
        socketio.emit(
            'role_stage_progress',
            {
                'stage': room.get('night_stage'),
                'completed': done,
                'total': len(actors)
            },
            to=room['host']
        )


def is_wolf_kill_stage(room, player):
    if room.get('test_mode'):
        return (
            room['phase'] == 'night_wolves'
            and player.get('role') == '狼人'
        )

    return (
        (
            room['phase'] == 'night_actions'
            and room.get('night_stage') == '狼人'
            and player in night_stage_players(room, '狼人')
        )
        or (
            room['phase'] == 'night_wolves'
            and player.get('role') == '狼人'
        )
    )


@socketio.on('role_action')
def role_action(data):
    """驗證並記錄資料驅動的特殊角色夜間行動。"""
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if not room or room.get('test_mode'):
        return error('正式遊戲房間不存在！')

    player = player_sid(room, request.sid)
    role = room.get('night_stage')

    if room['phase'] != 'night_actions' or not player:
        return error('目前沒有可提交的角色行動！')

    if (
        player.get('role') != role
        or player.get('seat_number', player['number'])
        not in room.get('night_stage_players', [])
    ):
        return error('目前不是你的角色行動階段！')

    if role in ('狼人', '女巫', '預言家'):
        return error('請使用目前角色專屬的行動控制。')

    if role_action_submission(room, player) is not None:
        return error('本階段行動已經提交！')

    pass_action = bool(data.get('pass'))
    first = player_no(room, data.get('target_number'))
    second = player_no(room, data.get('target_number_2'))

    if role == '隱狼' and room['night_number'] == 1:
        return error('第一夜隱狼只需得知其他狼人，不需要提交行動。')

    if role == '守墓人':
        return error('守墓人資訊由主持人自動提供。')

    if pass_action:
        if role in ('丘比特', '野孩子', '狼美人', '攝夢人', '石像鬼'):
            return error('此角色本階段必須選擇目標。')

        action = {'pass': True}
        room['night_actions']['role_actions'][
            player.get('seat_number', player['number'])
        ] = action
        emit(
            'role_action_success',
            {'message': f'{role}已選擇本晚不發動能力。'}
        )
        emit_role_stage_progress(room)
        if room.get('test_mode'):
            broadcast_test_state(room)
        else:
            broadcast_state(room)
        return

    if role == '盜賊':
        choice = data.get('role_choice')
        choices = room.get('thief_options', [])
        if choice not in choices:
            return error('盜賊身份牌選擇無效！')
        if len(choices) == 2 and all(
            role_choice in WOLF_ROLES for role_choice in choices
        ) and choice not in WOLF_ROLES:
            return error('兩張場外身份都是狼人時，盜賊必須選擇狼人！')
        player['role'] = choice
        player['stolen_role'] = choice
        action = {'role_choice': choice}
        emit('role_changed', {'role': choice})
    elif role == '隱狼':
        if not first or not first['alive']:
            return error('隱狼的襲擊目標無效！')
        player['awakened_wolf'] = True
        room['night_actions']['wolf_targets'][player['sid']] = (
            first['number']
        )
        if room['night_number'] > 1 and not alive_wolf_killers(room, [player['seat_number']]):
            room['night_actions']['wolf_target'] = first['number']
            room['night_actions']['wolf_target_seat'] = first['seat_number']
        action = {'target_seat': first['seat_number']}
        emit(
            'role_action_success',
            {'message': f'已選擇襲擊 {first["number"]} 號玩家。'}
        )
    elif role == '占卜師':
        if not first or not first['alive']:
            return error('占卜師的目標無效！')
        if player.get('used_fortune'):
            return error('占卜師本局已經使用過能力！')
        group = [first] + player_neighbors(room, first)
        room['fortune_bound'] = [
            member.get('seat_number', member['number'])
            for member in group
        ]
        player['used_fortune'] = True
        action = {'target_seat': first['seat_number']}
        emit(
            'role_action_success',
            {
                'message': '占卜師已綁定三人，狼人只能襲擊這三人。',
                'targets': [
                    {'number': member['number'], 'name': member['name']}
                    for member in group
                ]
            }
        )
    elif role == '丘比特':
        if (
            not first or not second
            or not first['alive'] or not second['alive']
            or first is second
        ):
            return error('情侶必須是兩名不同的存活玩家！')
        room['couple'] = [first['seat_number'], second['seat_number']]
        factions = {
            role_faction(room, first),
            role_faction(room, second)
        }
        room['cupid_faction'] = (
            'third_party' if len(factions) > 1 else next(iter(factions))
        )
        action = {
            'target_seats': room['couple']
        }
        for lover, partner in ((first, second), (second, first)):
            socketio.emit(
                'lovers_revealed',
                {
                    'partner_number': partner['number'],
                    'partner_name': partner['name'],
                    'cupid': player['name']
                },
                to=lover['sid']
            )
        emit(
            'role_action_success',
            {
                'message': (
                    f'情侶已設定：{first["number"]} 號與'
                    f'{second["number"]} 號。'
                )
            }
        )
    elif role == '野孩子':
        if not first or not first['alive'] or first is player:
            return error('榜樣必須是另一名存活玩家！')
        player['model_seat'] = first['seat_number']
        action = {'model_seat': first['seat_number']}
        emit(
            'role_action_success',
            {'message': f'已選擇 {first["number"]} 號為榜樣。'}
        )
    elif role == '守衛':
        if not first or not first['alive']:
            return error('守衛目標無效！')
        if first['seat_number'] == room.get('previous_guarded'):
            return error('守衛不可連續兩晚守護同一位玩家！')
        room['night_actions']['guard_target'] = first['seat_number']
        room['previous_guarded'] = first['seat_number']
        action = {'target_seat': first['seat_number']}
        emit('role_action_success', {'message': '守衛已完成守護。'})
    elif role == '魔術師':
        if (
            not first or not second or not first['alive'] or not second['alive']
            or first is second
        ):
            return error('魔術師需要選擇兩名不同的存活玩家！')
        swapped = room['swapped_seats']
        if first['seat_number'] in swapped or second['seat_number'] in swapped:
            return error('這名玩家的號碼牌本局已交換過，不能再次交換。')
        first['number'], second['number'] = second['number'], first['number']
        swapped.update((first['seat_number'], second['seat_number']))
        update_sheriff_number(room)
        room['night_actions']['number_swapped'] = True
        action = {
            'target_seats': [first['seat_number'], second['seat_number']]
        }
        for affected in (first, second):
            socketio.emit(
                'player_number_update',
                {'number': affected['number']},
                to=affected['sid']
            )
        emit(
            'role_action_success',
            {'message': '魔術師已交換兩人的號碼牌，效果維持至天亮。'}
        )
    elif role == '狼美人':
        if not first or not first['alive'] or first is player:
            return error('狼美人必須選擇另一名存活玩家！')
        room['night_actions']['wolf_beauty_target'] = first['seat_number']
        action = {'target_seat': first['seat_number']}
        emit(
            'role_action_success',
            {'message': f'已魅惑 {first["number"]} 號玩家。'}
        )
    elif role == '石像鬼':
        if not first or not first['alive']:
            return error('石像鬼查驗目標無效！')
        last_wolf = not alive_wolf_killers(room)
        if last_wolf and (not second or not second['alive']):
            return error('石像鬼成為最後狼人時必須指定襲擊目標！')
        if second and not second['alive']:
            return error('石像鬼襲擊目標已出局！')
        room['night_actions']['gargoyle_check'] = first['seat_number']
        if last_wolf:
            room['night_actions']['gargoyle_kill'] = second['seat_number']
            room['night_actions']['wolf_target'] = second['number']
            room['night_actions']['wolf_target_seat'] = second['seat_number']
        action = {
            'check_seat': first['seat_number'],
            'kill_seat': second['seat_number'] if last_wolf else None
        }
        emit(
            'role_action_success',
            {
                'message': (
                    f'{first["number"]} 號是{first.get("role")}。'
                    + (
                        f'已選擇襲擊 {second["number"]} 號。'
                        if last_wolf else ''
                    )
                ),
                'checked_role': first.get('role')
            }
        )
    elif role == '禁言長老':
        if not first or not first['alive']:
            return error('禁言目標無效！')
        if first['seat_number'] == room.get('previous_silenced'):
            return error('禁言長老不可連續兩晚禁言同一位玩家！')
        room['night_actions']['muted_target'] = first['seat_number']
        room['previous_silenced'] = first['seat_number']
        action = {'target_seat': first['seat_number']}
        emit('role_action_success', {'message': '禁言目標已設定。'})
    elif role == '攝夢人':
        if not first or not first['alive']:
            return error('夢遊者必須是存活玩家！')
        room['night_actions']['dreamwalker_target'] = first['seat_number']
        if room.get('previous_dreamwalker') == first['seat_number']:
            room['night_actions']['dreamwalker_repeats'] = True
        room['previous_dreamwalker'] = first['seat_number']
        action = {'target_seat': first['seat_number']}
        emit('role_action_success', {'message': '夢遊者已設定。'})
    elif role == '獵魔人':
        if room['night_number'] < 2:
            return error('獵魔人從第二晚起才能狩獵！')
        if not first or not first['alive'] or first is player:
            return error('獵魔人必須選擇另一名存活玩家！')
        room['night_actions']['hunter_demon_target'] = first['seat_number']
        action = {'target_seat': first['seat_number']}
        emit('role_action_success', {'message': '狩獵目標已設定。'})
    elif role == '烏鴉':
        if not first or not first['alive']:
            return error('烏鴉的詛咒目標無效！')
        room['night_actions']['cursed_target'] = first['seat_number']
        action = {'target_seat': first['seat_number']}
        emit(
            'role_action_success',
            {'message': f'已詛咒 {first["number"]} 號玩家。'}
        )
    elif role == '獵人':
        return error('獵人只在遭狼殺或投票出局時才能選擇開槍目標。')
    elif role == '狼王':
        return error('狼王只在遭狼殺或投票出局時才能選擇開槍目標。')
    else:
        return error('目前角色沒有可用的夜間行動。')

    room['night_actions']['role_actions'][
        player.get('seat_number', player['number'])
    ] = action
    emit_role_stage_progress(room)
    if room.get('test_mode'):
        broadcast_test_state(room)
    elif role == '魔術師':
        broadcast_state(room)


def begin_night(room):
    """開始新的一晚，重置本晚行動。"""
    if not room.get('test_mode'):
        room['night_number'] += 1
        room['phase'] = 'night_actions'
        room['night_stage'] = None
        room['night_stage_index'] = -1
        room['night_stage_players'] = []
        room['night_completed_stages'] = []
        room['suppress_gods_this_night'] = bool(
            room.pop('suppress_gods_next_night', False)
        )
        room['night_actions'] = {
            'wolf_targets': {},
            'wolf_target': None,
            'wolf_target_seat': None,
            'witch_action': None,
            'seer_action': None,
            'role_actions': {},
            'guard_target': None,
            'wolf_beauty_target': None,
            'dreamwalker_target': None,
            'cursed_target': None,
            'muted_target': None,
            'seer_kill_source': None,
            'hunter_demon_target': None,
            'gargoyle_check': None,
            'gargoyle_kill': None,
            'dreamwalker_repeats': False,
            'evil_knight_revenge': None,
            'night_kills': []
        }
        room['votes'] = {}
        room['delayed_deaths_last_night'] = []

        for player in room['players']:
            player['has_voted'] = False
            player['silenced'] = False

        for player in room['players']:
            socketio.emit(
                'night_started',
                {
                    'phase': 'night_actions',
                    'night_stage': None,
                    'night_number': room['night_number'],
                    'role': player.get('role')
                },
                to=player['sid']
            )

        if room['host_mode'] == 'moderator':
            socketio.emit(
                'night_started',
                {
                    'phase': 'night_actions',
                    'night_stage': None,
                    'night_number': room['night_number'],
                    'is_moderator': True
                },
                to=room['host']
            )

        if room.get('delayed_deaths'):
            delayed = room.pop('delayed_deaths')
            for seat_number in delayed:
                player = seat_player(room, seat_number)
                if player and player['alive']:
                    apply_player_death(room, player, 'delayed')
                    if not player['alive']:
                        room['delayed_deaths_last_night'].append(seat_number)

        if end_if_won(room):
            return

        if room.get('pending_death_actions'):
            room['pending_resolution'] = {'kind': 'start_night'}
            request_next_death_action(room)
            return

        if room.get('pending_sheriff_transfer'):
            room['pending_resolution'] = {'kind': 'start_night'}
            request_sheriff_transfer(room)
            return

        announce_formal_night(room)
        advance_night_stage(room)
        return

    room['night_number'] += 1
    room['phase'] = 'night_wolves'

    room['night_actions'] = {
        'wolf_targets': {},
        'wolf_target': None,
        'witch_action': None,
        'seer_action': None
    }

    room['votes'] = {}

    for player in room['players']:
        player['has_voted'] = False

    for player in room['players']:
        socketio.emit(
            'night_started',
            {
                'night_number': room['night_number'],
                'role': player.get('role')
            },
            to=player['sid']
        )

    if room['host_mode'] == 'moderator':
        socketio.emit(
            'night_started',
            {
                'night_number': room['night_number'],
                'is_moderator': True
            },
            to=room['host']
        )

    socketio.emit(
        'phase_update',
        {
            'phase': room['phase'],
            'message': f'第 {room["night_number"]} 夜開始。'
        },
        to=room['code']
    )

    broadcast_state(room)


# ============================================================
# 7. 夜晚結算
# ============================================================

def player_is_in_couple(room, player):
    return player.get('seat_number', player['number']) in room.get('couple', [])


def schedule_death_action(room, player):
    role = player.get('role')
    if role == '獵人' or role == '狼王':
        seat = player.get('seat_number', player['number'])
        if not any(
            item['seat_number'] == seat
            for item in room['pending_death_actions']
        ):
            room['pending_death_actions'].append({
                'seat_number': seat,
                'role': role
            })


def apply_player_death(room, player, cause):
    """套用死亡原因及只在符合條件時觸發的連鎖能力。"""
    if not player or not player['alive']:
        return False

    role = player.get('role')
    seat = player.get('seat_number', player['number'])

    if role == '白痴' and cause == 'vote' and not player.get('revealed_idiot'):
        player['revealed_idiot'] = True
        player['can_vote'] = False
        socketio.emit(
            'role_revealed',
            {
                'number': player['number'],
                'name': player['name'],
                'role': '白痴',
                'message': (
                    f'{player["number"]} 號玩家翻開白痴身份，'
                    '免於放逐，之後不能再投票。'
                )
            },
            to=room['code']
        )
        return False

    if role == '老流氓' and cause in ('poison', 'hunter_shot'):
        delayed = room.setdefault('delayed_deaths', [])
        if seat not in delayed:
            delayed.append(seat)
            socketio.emit(
                'role_effect',
                {
                    'number': player['number'],
                    'effect': 'old_rogue_delay',
                    'message': (
                        f'{player["number"]} 號玩家暫緩出局，'
                        '會在進入夜晚時離場。'
                    )
                },
                to=room['code']
            )
        return False

    player['alive'] = False
    player['death_cause'] = cause

    if player.get('is_sheriff'):
        player['is_sheriff'] = False
        room['sheriff_number'] = None
        room['pending_sheriff_transfer'] = True

    if (
        player.get('role') == '野孩子'
        and cause == 'vote'
        and player.get('model_seat') is not None
    ):
        model = seat_player(room, player['model_seat'])
        if model and not model['alive']:
            player['transformed_wolf'] = True
            socketio.emit(
                'role_changed',
                {
                    'role': '狼人',
                    'message': '你的榜樣被投票出局，你已轉為狼人陣營。'
                },
                to=player['sid']
            )

    if (
        player.get('role') == '狼美人'
        and cause in ('vote', 'hunter_shot')
    ):
        charmed = seat_player(
            room,
            room['night_actions'].get('wolf_beauty_target')
        )
        if charmed and charmed['alive']:
            apply_player_death(room, charmed, 'charm')

    if (
        player.get('role') == '炸彈人'
        and cause == 'vote'
    ):
        socketio.emit(
            'role_revealed',
            {
                'number': player['number'],
                'name': player['name'],
                'role': role,
                'message': (
                    f'{player["number"]} 號玩家揭露炸彈人身份，'
                    '投給他的玩家將被炸死。'
                )
            },
            to=room['code']
        )
        voters = [
            voter for voter in room['players']
            if room['votes'].get(player_action_sid(voter))
            == player['number']
            and voter['alive']
        ]
        for voter in voters:
            apply_player_death(room, voter, 'bomb')
        if not any(candidate['alive'] for candidate in room['players']):
            room['winner_override'] = '炸彈人'

    if player_is_in_couple(room, player) and cause != 'lover':
        for partner_seat in room.get('couple', []):
            if partner_seat != seat:
                partner = seat_player(room, partner_seat)
                if partner and partner['alive']:
                    apply_player_death(room, partner, 'lover')

    can_react = not (
        room.get('suppress_gods_this_night')
        and role in GOD_ROLES
    )
    if can_react and (
        (role == '獵人' and cause in ('wolf', 'vote'))
        or (role == '狼王' and cause not in ('poison', 'lover'))
    ):
        socketio.emit(
            'role_revealed',
            {
                'number': player['number'],
                'name': player['name'],
                'role': role,
                'message': (
                    f'{player["number"]} 號玩家翻開{role}身份，'
                    '可以發動死亡反擊。'
                )
            },
            to=room['code']
        )
        schedule_death_action(room, player)

    return True


def living_target_options(room, excluded_seat=None):
    return [
        {
            'value': player['number'],
            'label': f'{player["number"]} 號｜{player["name"]}'
        }
        for player in room['players']
        if player['alive']
        and player.get('seat_number', player['number']) != excluded_seat
    ]


def request_next_death_action(room):
    if not room['pending_death_actions']:
        room['active_death_action'] = None
        finish_pending_resolution(room)
        return

    action = room['pending_death_actions'].pop(0)
    player = seat_player(room, action['seat_number'])
    if not player:
        request_next_death_action(room)
        return
    targets = living_target_options(room, action['seat_number'])
    if not targets:
        request_next_death_action(room)
        return

    room['active_death_action'] = action
    room['phase'] = 'death_action'
    payload = {
        'role': action['role'],
        'shooter_number': player['number'],
        'targets': targets
    }
    socketio.emit(
        'death_action_prompt',
        payload,
        to=player['sid']
    )
    socketio.emit(
        'phase_update',
        {
            'phase': room['phase'],
            'message': '死亡角色可以發動反擊能力。'
        },
        to=room['code']
    )
    if room['host_mode'] == 'moderator':
        socketio.emit(
            'host_death_action_prompt',
            payload,
            to=room['host']
        )
    broadcast_state(room)


def request_sheriff_transfer(room):
    room['phase'] = 'sheriff_transfer'
    payload = {
        'players': [
            {
                'number': player['number'],
                'name': player['name']
            }
            for player in room['players']
            if player['alive']
        ]
    }
    socketio.emit(
        'phase_update',
        {
            'phase': room['phase'],
            'message': '警長已出局，請傳遞或撕毀警長徽章。'
        },
        to=room['code']
    )
    socketio.emit(
        'sheriff_transfer_prompt',
        payload,
        to=room['host']
    )
    broadcast_state(room)


def announce_formal_night(room):
    socketio.emit(
        'phase_update',
        {
            'phase': 'night_actions',
            'message': '夜晚角色行動中。'
        },
        to=room['code']
    )
    broadcast_state(room)


def finish_pending_resolution(room):
    if room.get('pending_death_actions'):
        request_next_death_action(room)
        return

    if room.get('pending_sheriff_transfer'):
        if room.get('pending_resolution') and winner(room):
            room['pending_sheriff_transfer'] = False
        else:
            request_sheriff_transfer(room)
            return

    pending = room.pop('pending_resolution', None)
    room.pop('active_death_action', None)
    if not pending:
        return

    kind = pending['kind']
    if kind == 'start_night':
        announce_formal_night(room)
        advance_night_stage(room)
    elif kind == 'night':
        finish_formal_night(room, pending)
    elif kind == 'vote':
        finish_formal_vote(room, pending)
    elif kind == 'knight_duel':
        if end_if_won(room):
            return
        if pending['target_was_wolf']:
            room['phase'] = 'day_result'
            begin_night(room)
        else:
            room['phase'] = pending['resume_phase']
            broadcast_state(room)
    elif kind == 'explosion':
        begin_night(room)


@socketio.on('death_action')
def death_action(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)
    active = room.get('active_death_action') if room else None

    if not room or room.get('test_mode') or room['phase'] != 'death_action':
        return error('目前沒有可發動的死亡反擊。')

    if not active:
        return error('沒有等待處理的死亡反擊。')

    actor = seat_player(room, active['seat_number'])
    is_actor = actor and actor['sid'] == request.sid
    if not is_actor and not host_only(room):
        return error('只有該死亡玩家或主持人可以提交反擊目標！')

    target = player_no(room, data.get('target_number'))
    if not target or not target['alive']:
        return error('反擊目標不存在或已出局！')

    if target.get('seat_number', target['number']) == active['seat_number']:
        return error('不能選擇自己作為反擊目標！')

    cause = (
        'wolf_king_shot'
        if active['role'] == '狼王'
        else 'hunter_shot'
    )
    apply_player_death(room, target, cause)
    result_message = (
        f'{active["role"]}開槍，{target["number"]} 號玩家出局。'
        if not target['alive']
        else (
            f'{active["role"]}開槍，{target["number"]} 號玩家暫緩出局，'
            '將於入夜時離場。'
        )
    )
    socketio.emit(
        'death_action_result',
        {
            'message': result_message,
            'players': public_players(room)
        },
        to=room['code']
    )
    room['active_death_action'] = None
    request_next_death_action(room)


@socketio.on('sheriff_transfer')
def sheriff_transfer(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if not room or room.get('test_mode'):
        return error('正式遊戲房間不存在！')

    if not host_only(room) or room['phase'] != 'sheriff_transfer':
        return error('只有主持人可以處理警長徽章。')

    raw_number = data.get('player_number')
    successor = player_no(room, raw_number) if raw_number not in (None, '') else None
    if successor and not successor['alive']:
        return error('警長繼任者必須仍然存活。')

    for player in room['players']:
        player['is_sheriff'] = player is successor
    room['sheriff_number'] = (
        successor['number'] if successor else None
    )
    room['pending_sheriff_transfer'] = False
    socketio.emit(
        'sheriff_transfer_result',
        {
            'message': (
                f'{successor["number"]} 號玩家接任警長。'
                if successor else '警長徽章已撕毀。'
            ),
            'players': public_players(room)
        },
        to=room['code']
    )
    finish_pending_resolution(room)


@socketio.on('sheriff_candidate')
def sheriff_candidate(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)
    player = player_sid(room, request.sid) if room else None

    if (
        not room or room.get('test_mode')
        or room['phase'] != 'day_sheriff_candidates'
    ):
        return error('目前不是警長候選階段。')
    if not player or not player['alive']:
        return error('只有存活玩家可以參選警長。')

    candidates = room.setdefault('sheriff_candidates', [])
    seat = player.get('seat_number', player['number'])
    if data.get('candidate'):
        if seat not in candidates:
            candidates.append(seat)
    elif seat in candidates:
        candidates.remove(seat)

    socketio.emit(
        'sheriff_candidates_update',
        state(room)['sheriff_candidates'],
        to=room['code']
    )
    broadcast_state(room)


@socketio.on('sheriff_vote')
def sheriff_vote(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)
    voter = player_sid(room, request.sid) if room else None

    if not room or room.get('test_mode') or room['phase'] != 'day_sheriff_vote':
        return error('目前不是警長投票階段。')
    if not voter or not voter['alive'] or not voter.get('can_vote', True):
        return error('只有可投票的存活玩家可以投警長票。')
    if voter['sid'] in room['sheriff_votes']:
        return error('你已經投過警長票了。')

    try:
        seat = int(data.get('candidate_seat'))
    except (TypeError, ValueError):
        return error('警長候選人無效。')
    candidate = seat_player(room, seat)
    if (
        not candidate
        or not candidate['alive']
        or seat not in room.get('sheriff_candidates', [])
    ):
        return error('請選擇一位仍存活的警長候選人。')

    room['sheriff_votes'][voter['sid']] = seat
    voter['has_voted'] = True
    emit('sheriff_vote_success', {'message': '警長票已提交。'})
    if room['host_mode'] == 'moderator':
        socketio.emit(
            'sheriff_vote_progress',
            {
                'voted': len(room['sheriff_votes']),
                'total': sum(
                    player['alive'] and player.get('can_vote', True)
                    for player in room['players']
                )
            },
            to=room['host']
        )
    broadcast_state(room)


@socketio.on('knight_duel')
def knight_duel(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)
    knight = player_sid(room, request.sid) if room else None
    target = player_no(room, data.get('target_number')) if room else None
    day_phases = {
        'day_sheriff_candidates', 'day_sheriff_vote',
        'day_discussion', 'day_vote'
    }

    if (
        not room or room.get('test_mode')
        or room['phase'] not in day_phases
    ):
        return error('騎士只能在白天投票放逐前決鬥。')
    if (
        not knight or not knight['alive']
        or knight.get('role') != '騎士'
    ):
        return error('只有存活的騎士可以發起決鬥。')
    if knight.get('used_knight'):
        return error('騎士本局已經發動過決鬥。')
    if not target or not target['alive'] or target is knight:
        return error('決鬥目標必須是另一名存活玩家。')

    resume_phase = room['phase']
    wolf_target = role_faction(room, target) == 'wolf'
    knight['used_knight'] = True
    socketio.emit(
        'roles_revealed',
        {
            'players': [
                {
                    'number': player['number'],
                    'name': player['name'],
                    'role': player.get('role')
                }
                for player in (knight, target)
            ]
        },
        to=room['code']
    )

    if wolf_target:
        apply_player_death(room, target, 'knight_duel')
    else:
        apply_player_death(room, knight, 'knight_duel')

    room['pending_resolution'] = {
        'kind': 'knight_duel',
        'target_was_wolf': wolf_target,
        'resume_phase': resume_phase
    }
    finish_pending_resolution(room)


@socketio.on('wolf_explode')
def wolf_explode(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)
    player = player_sid(room, request.sid) if room else None
    day_phases = {
        'day_sheriff_candidates', 'day_sheriff_vote',
        'day_discussion', 'day_vote'
    }

    if (
        not room or room.get('test_mode')
        or room['phase'] not in day_phases
    ):
        return error('狼人只能在白天發動自爆。')
    if not player or not player['alive'] or role_faction(room, player) != 'wolf':
        return error('只有存活的狼人陣營玩家可以自爆。')
    if player.get('role') in (
        '隱狼', '惡靈騎士', '狼美人', '石像鬼'
    ):
        return error('你的角色不能發動自爆。')

    target = None
    if player.get('role') == '白狼王':
        target = player_no(room, data.get('target_number'))
        if (
            not target or not target['alive']
            or target.get('seat_number', target['number'])
            == player.get('seat_number', player['number'])
        ):
            return error('白狼王自爆時必須指定另一名存活玩家。')

    socketio.emit(
        'role_revealed',
        {
            'number': player['number'],
            'name': player['name'],
            'role': player.get('role'),
            'message': (
                f'{player["number"]} 號玩家自爆，白天立即結束。'
            )
        },
        to=room['code']
    )
    apply_player_death(room, player, 'explosion')

    if player.get('role') == '血月使徒':
        room['suppress_gods_next_night'] = True

    if target:
        apply_player_death(room, target, 'wolf')

    room['pending_resolution'] = {'kind': 'start_night'}
    if room['pending_death_actions'] or room['pending_sheriff_transfer']:
        finish_pending_resolution(room)
    else:
        begin_night(room)


@socketio.on('blood_moon_final_kill')
def blood_moon_final_kill(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)
    if (
        not room or room.get('test_mode')
        or room['phase'] != 'blood_moon_final'
        or not host_only(room)
    ):
        return error('目前沒有等待主持人處理的血月使徒最後一擊。')

    target = player_no(room, data.get('target_number'))
    if not target or not target['alive']:
        return error('血月使徒的襲擊目標無效。')

    apply_player_death(room, target, 'blood_moon')
    room['winner_override'] = (
        '狼人陣營'
        if not living_faction(room, 'good')
        else '好人陣營'
    )
    room['phase'] = 'ended'
    message = (
        '血月使徒最後一擊完成好人屠邊，狼人陣營獲勝。'
        if room['winner_override'] == '狼人陣營'
        else '血月使徒未能完成好人屠邊，好人陣營獲勝。'
    )
    socketio.emit(
        'game_over',
        {
            'winner': room['winner_override'],
            'message': message,
            'players': public_players(room)
        },
        to=room['code']
    )
    broadcast_state(room)


def is_night_immune(room, target, cause):
    if target.get('role') == '惡靈騎士':
        return cause in {
            'wolf', 'poison', 'hunter_demon', 'gargoyle'
        }

    if target.get('role') == '獵魔人' and cause == 'poison':
        return True

    if (
        target.get('seat_number', target['number'])
        == room['night_actions'].get('dreamwalker_target')
    ):
        return True

    return False


def record_night_death(room, target, cause):
    if is_night_immune(room, target, cause):
        return False
    was_alive = target['alive']
    apply_player_death(room, target, cause)
    return was_alive and not target['alive']


def resolve_formal_night(room):
    actions = room['night_actions']
    deaths_before = {
        player.get('seat_number', player['number'])
        for player in room['players']
        if player['alive']
    }

    wolf_target = seat_player(
        room,
        actions.get('wolf_target_seat')
    )
    if not wolf_target and actions.get('wolf_target') is not None:
        wolf_target = player_no(room, actions['wolf_target'])

    witch = actions.get('witch_action') or {}
    if wolf_target and wolf_target['alive'] and not witch.get('use_antidote'):
        if not actions.get('guard_target') == wolf_target.get('seat_number'):
            record_night_death(room, wolf_target, 'wolf')

    witch_target = seat_player(
        room,
        witch.get('poison_target_seat')
    )
    if witch_target and witch_target['alive']:
        if (
            witch_target.get('role') == '惡靈騎士'
            and actions.get('evil_knight_revenge') is None
        ):
            actions['evil_knight_revenge'] = '女巫'
        else:
            record_night_death(room, witch_target, 'poison')

    demon_target = seat_player(room, actions.get('hunter_demon_target'))
    if demon_target and demon_target['alive']:
        if role_faction(room, demon_target) == 'wolf':
            record_night_death(room, demon_target, 'hunter_demon')
        else:
            demon = next(
                (
                    player for player in room['players']
                    if player['alive'] and player.get('role') == '獵魔人'
                ),
                None
            )
            if demon:
                record_night_death(room, demon, 'hunter_demon_miss')

    if actions.get('dreamwalker_repeats'):
        repeated_target = seat_player(
            room,
            actions.get('dreamwalker_target')
        )
        if repeated_target:
            apply_player_death(room, repeated_target, 'dream_repeat')

    dreamer_dead = any(
        player.get('role') == '攝夢人'
        and not player['alive']
        for player in room['players']
    )
    if dreamer_dead:
        dreamwalker = seat_player(
            room,
            actions.get('dreamwalker_target')
        )
        if dreamwalker and dreamwalker['alive']:
            apply_player_death(room, dreamwalker, 'dream')

    attacker = actions.get('evil_knight_revenge')
    if attacker:
        role_name = '女巫' if attacker == '女巫' else '預言家'
        actor = next(
            (
                player for player in room['players']
                if player['alive'] and player.get('role') == role_name
            ),
            None
        )
        if actor:
            apply_player_death(room, actor, 'evil_knight')

    if actions.get('number_swapped'):
        for player in room['players']:
            player['number'] = player.get(
                'seat_number',
                player['number']
            )
            socketio.emit(
                'player_number_update',
                {'number': player['number']},
                to=player['sid']
            )
        update_sheriff_number(room)

    if actions.get('muted_target') is not None:
        muted = seat_player(room, actions['muted_target'])
        if muted and muted['alive']:
            muted['silenced'] = True

    deaths = [
        player for player in room['players']
        if (
            (
                player.get('seat_number', player['number']) in deaths_before
                or player.get('seat_number', player['number'])
                in room.get('delayed_deaths_last_night', [])
            )
            and not player['alive']
        )
    ]
    room['delayed_deaths_last_night'] = []
    room['pending_resolution'] = {
        'kind': 'night',
        'deaths': [
            {'number': player['number'], 'name': player['name']}
            for player in deaths
        ]
    }

    if room['pending_death_actions'] or room['pending_sheriff_transfer']:
        finish_pending_resolution(room)
        return

    finish_pending_resolution(room)


def finish_formal_night(room, pending):
    if room.get('winner_override'):
        win = room['winner_override']
    else:
        win = winner(room)

    if win:
        room['phase'] = 'ended'
        message = f'{win}獲勝！'
        socketio.emit(
            'night_result',
            {
                'message': message,
                'deaths': pending['deaths'],
                'players': public_players(room),
                'winner': win
            },
            to=room['code']
        )
        socketio.emit(
            'game_over',
            {
                'winner': win,
                'message': message,
                'players': public_players(room)
            },
            to=room['code']
        )
        broadcast_state(room)
        return

    gods_suppressed = room.get('suppress_gods_this_night', False)
    room['suppress_gods_this_night'] = False
    deaths = pending['deaths']
    message = (
        '昨晚出局的玩家：' + '、'.join(
            f'{item["number"]} 號 {item["name"]}'
            for item in deaths
        )
        if deaths else '昨晚是平安夜，沒有玩家出局。'
    )

    bear_roars = []
    for bear in room['players']:
        if (
            not gods_suppressed
            and bear['alive']
            and bear.get('role') == '訓熊師'
        ):
            roar = any(
                role_faction(room, neighbor) == 'wolf'
                for neighbor in player_neighbors(room, bear)
            )
            bear_roars.append(roar)
    bear_roar = any(bear_roars)
    if bear_roar:
        message += ' 訓熊師感受到狼人，熊在咆哮。'
    elif bear_roars:
        message += ' 訓熊師沒有感受到狼人，熊沒有咆哮。'

    room['phase'] = (
        'day_sheriff_candidates'
        if room.get('first_day') and room.get('sheriff_enabled')
        else 'day_discussion'
    )
    if room.get('first_day'):
        room['first_day'] = False

    socketio.emit(
        'night_result',
        {
            'message': message,
            'deaths': deaths,
            'bear_roar': bear_roar if bear_roars else None,
            'players': public_players(room)
        },
        to=room['code']
    )
    socketio.emit(
        'phase_update',
        {
            'phase': room['phase'],
            'message': (
                '開始警長候選與選舉。'
                if room['phase'] == 'day_sheriff_candidates'
                else '白天討論階段。討論結束後由房主開始投票。'
            )
        },
        to=room['code']
    )
    broadcast_state(room)


def resolve_formal_vote(room):
    counts = {}
    for sid, target_number in room['votes'].items():
        voter = next(
            (
                player for player in room['players']
                if player_action_sid(player) == sid
            ),
            None
        )
        target = player_no(room, target_number)
        if not voter or not voter['alive'] or not target or not target['alive']:
            continue
        counts[target_number] = counts.get(target_number, 0) + (
            3 if voter.get('is_sheriff') else 2
        )

    cursed_seat = room['night_actions'].get('cursed_target')
    cursed = seat_player(room, cursed_seat)
    if cursed and cursed['alive']:
        counts[cursed['number']] = counts.get(cursed['number'], 0) + 2

    max_votes = max(counts.values()) if counts else 0
    leaders = [
        number for number, count in counts.items()
        if count == max_votes
    ]
    eliminated = player_no(room, leaders[0]) if len(leaders) == 1 else None
    target_was_wolf = bool(
        eliminated
        and role_faction(room, eliminated) == 'wolf'
        and len(living_faction(room, 'wolf')) == 1
    )

    room['last_day_eliminated'] = None
    room['last_day_eliminated_faction'] = None
    idiot_saved = False
    if eliminated:
        faction = role_faction(room, eliminated)
        apply_player_death(room, eliminated, 'vote')
        if not eliminated['alive']:
            room['last_day_eliminated'] = eliminated['seat_number']
            room['last_day_eliminated_faction'] = faction
            if (
                eliminated.get('role') == '血月使徒'
                and target_was_wolf
            ):
                room['blood_moon_final_night'] = True
        else:
            idiot_saved = eliminated.get('revealed_idiot', False)

    room['pending_resolution'] = {
        'kind': 'vote',
        'eliminated': (
            {
                'number': eliminated['number'],
                'name': eliminated['name']
            }
            if eliminated and not eliminated['alive']
            else None
        ),
        'target_was_wolf': target_was_wolf,
        'idiot_saved': idiot_saved,
        'vote_counts': counts
    }

    finish_pending_resolution(room)


def finish_formal_vote(room, pending):
    if room.get('blood_moon_final_night'):
        room['phase'] = 'blood_moon_final'
        socketio.emit(
            'phase_update',
            {
                'phase': room['phase'],
                'message': '血月使徒發動最後一晚，主持人請選擇襲擊目標。'
            },
            to=room['code']
        )
        socketio.emit(
            'blood_moon_final_prompt',
            {'targets': living_target_options(room)},
            to=room['host']
        )
        broadcast_state(room)
        return

    win = winner(room)
    if win:
        room['phase'] = 'ended'
    else:
        room['phase'] = 'day_result'

    message = (
        f'{pending["eliminated"]["number"]} 號玩家 '
        f'{pending["eliminated"]["name"]} 被投票放逐。'
        if pending.get('eliminated')
        else '投票平票，今天沒有人被放逐。'
    )
    if pending.get('idiot_saved'):
        message = '白痴翻牌免於放逐，今天沒有人出局。'
    if win:
        message += f' {win}獲勝！'

    socketio.emit(
        'vote_result',
        {
            'message': message,
            'eliminated': pending.get('eliminated'),
            'vote_counts': pending.get('vote_counts', {}),
            'players': public_players(room),
            'winner': win
        },
        to=room['code']
    )
    if win:
        socketio.emit(
            'game_over',
            {
                'winner': win,
                'message': f'{win}獲勝！',
                'players': public_players(room)
            },
            to=room['code']
        )
    else:
        socketio.emit(
            'phase_update',
            {
                'phase': room['phase'],
                'message': '白天結束。房主可以開始下一晚。'
            },
            to=room['code']
        )
    broadcast_state(room)


def resolve_night(room):
    """結算狼人襲擊、女巫解藥及毒藥。"""
    if not room.get('test_mode'):
        return resolve_formal_night(room)

    actions = room['night_actions']
    witch = actions.get('witch_action') or {}

    wolf_number = actions.get('wolf_target')
    poison_number = witch.get('poison_target_number')

    deaths = []

    # 狼人襲擊：若女巫沒有使用解藥，目標出局。
    if wolf_number is not None and not witch.get('use_antidote'):
        player = player_no(room, wolf_number)

        if player and player['alive']:
            player['alive'] = False
            deaths.append(player)

    # 女巫毒藥。
    if poison_number is not None:
        player = player_no(room, poison_number)

        if player and player['alive']:
            player['alive'] = False
            deaths.append(player)

    # 避免同一名玩家被重複列入出局名單。
    unique_deaths = list({
        player['number']: player
        for player in deaths
    }.values())

    if unique_deaths:
        message = '昨晚出局的玩家：' + '、'.join(
            f'{player["number"]} 號 {player["name"]}'
            for player in unique_deaths
        )
    else:
        message = '昨晚是平安夜，沒有玩家出局。'

    death_data = [
        {
            'number': player['number'],
            'name': player['name']
        }
        for player in unique_deaths
    ]

    if end_if_won(room):
        socketio.emit(
            'night_result',
            {
                'message': message,
                'deaths': death_data,
                'players': public_players(room),
                'winner': winner(room)
            },
            to=room['code']
        )
        return

    if room.get('test_mode'):
        print('\n========== 夜晚結算診斷 ==========')

    for player in room['players']:
        print(
            f'{player["number"]} 號｜'
            f'{player["name"]}｜'
            f'{player.get("role")}｜'
            f'存活：{player["alive"]}'
        )

    print(
        '存活人數：',
        sum(1 for player in room['players'] if player['alive'])
    )

    print('==================================\n')

    room['phase'] = 'day_discussion'

    socketio.emit(
        'night_result',
        {
            'message': message,
            'deaths': death_data,
            'players': public_players(room)
        },
        to=room['code']
    )

    socketio.emit(
        'phase_update',
        {
            'phase': room['phase'],
            'message': '白天討論階段。討論結束後由房主開始投票。'
        },
        to=room['code']
    )

    broadcast_state(room)


# ============================================================
# 8. 投票結算
# ============================================================

def resolve_vote(room):
    """統計票數，決定放逐玩家或平票。"""
    counts = {}

    for number in room['votes'].values():
        counts[number] = counts.get(number, 0) + 1

    max_votes = max(counts.values()) if counts else 0

    top_players = [
        number
        for number, count in counts.items()
        if count == max_votes
    ]

    eliminated = (
        player_no(room, top_players[0])
        if max_votes and len(top_players) == 1
        else None
    )

    if eliminated and eliminated['alive']:
        eliminated['alive'] = False

    room['last_day_eliminated'] = (
        eliminated['number'] if eliminated else None
    )

    room['phase'] = 'day_result'

    if eliminated:
        message = (
            f'{eliminated["number"]} 號玩家 '
            f'{eliminated["name"]} 被投票放逐。'
        )
    else:
        message = '投票平票，今天沒有人被放逐。'

    win = winner(room)

    if win:
        room['phase'] = 'ended'
        message += f' {win}獲勝！'

    socketio.emit(
        'vote_result',
        {
            'message': message,
            'eliminated': (
                {
                    'number': eliminated['number'],
                    'name': eliminated['name']
                }
                if eliminated else None
            ),
            'players': public_players(room),
            'winner': win
        },
        to=room['code']
    )

    if win:
        socketio.emit(
            'game_over',
            {
                'winner': win,
                'message': f'{win}獲勝！',
                'players': public_players(room)
            },
            to=room['code']
        )
    else:
        socketio.emit(
            'phase_update',
            {
                'phase': room['phase'],
                'message': '白天結束。房主可以開始下一晚。'
            },
            to=room['code']
        )

    broadcast_state(room)


# ============================================================
# 9. 網頁路由
# ============================================================

@app.route('/')
def index():
    return render_template(
        'index.html',
        show_test_tools=app.config['ENABLE_TEST_TOOLS']
    )


@app.route('/healthz')
def health_check():
    return jsonify(status='ok')


@app.route('/test/<code>/<token>')
def test_player_view(code, token):
    """
    測試玩家專用視窗。

    token 必須與測試房間建立時產生的識別碼相符。
    真正的玩家身分會在 Socket.IO 的 test_claim_view 事件中驗證。
    """
    room = rooms.get(code.upper())

    if not room or not room.get('test_mode'):
        return '測試房間不存在。', 404

    number = next(
        (
            player_number
            for player_number, saved_token
            in room['test_tokens'].items()
            if secrets.compare_digest(saved_token, token)
        ),
        None
    )

    if number is None:
        return '測試視窗識別碼無效。', 403

    return render_template(
        'index.html',
        test_view=True,
        test_room_code=code.upper(),
        test_player_number=number
    )


# ============================================================
# 10. 建立正式房間與測試房間
# ============================================================

@socketio.on('create_room')
def create_room(data):
    """建立正式遊戲房間。"""
    if has_room_identity(data, request.sid):
        return error(
            '你仍保留正式房間的身分，請先重連原房，不能建立或加入其他房間。'
        )

    name = (data.get('name') or '').strip()
    mode = data.get('host_mode', 'player')

    if not name:
        return error('請輸入暱稱！')

    if mode not in ('player', 'moderator'):
        mode = 'player'

    code = room_code_new()
    players = []

    if mode == 'player':
        player_token = secrets.token_urlsafe(32)
        players.append({
            'sid': request.sid,
            'name': name,
            'number': 1,
            'seat_number': 1,
            'is_host': True,
            'alive': True,
            'has_voted': False,
            'recovery_token': player_token
        })
    else:
        player_token = None

    host_token = secrets.token_urlsafe(32)

    room = {
        'code': code,
        'host': request.sid,
        'host_recovery_token': host_token,
        'host_mode': mode,
        'players': players,
        'player_count': PLAYER_COUNT,
        'role_setup': default_role_setup(PLAYER_COUNT),
        'sheriff_enabled': True,
        'sheriff_number': None,
        'sheriff_candidates': [],
        'sheriff_votes': {},
        'sheriff_election_done': False,
        'cupid_faction': 'good',
        'couple': [],
        'winner_override': None,
        'started': False,
        'phase': 'lobby',
        'night_number': 0,
        'night_actions': {},
        'potions': {
            'antidote': True,
            'poison': True
        },
        'votes': {},
        'last_day_eliminated': None,
        'test_mode': False
    }

    rooms[code] = room
    join_room(code)

    emit(
        'room_created',
        {
            'room_code': code,
            'player_number': 1 if mode == 'player' else None,
            'is_host': True,
            'host_mode': mode,
            'players': public_players(room),
            'phase': room['phase'],
            'host_recovery_token': host_token,
            'player_recovery_token': player_token,
            'player_count': room['player_count'],
            'role_setup': room['role_setup'],
            'sheriff_enabled': room['sheriff_enabled']
        }
    )


@socketio.on('update_game_config')
def update_game_config(data):
    """主持人在開局前調整正式房間的人數、角色牌與警長選項。"""
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if not room or room.get('test_mode'):
        return error('正式房間不存在！')

    if not host_only(room):
        return error('只有房主／主持人可以調整遊戲設定！')

    if room['started']:
        return error('遊戲開始後不能修改角色設定！')

    try:
        player_count = int(data.get('player_count'))
    except (TypeError, ValueError):
        return error('玩家人數設定無效！')

    if player_count not in PLAYER_PRESETS:
        return error(
            f'玩家人數必須介於 {MIN_PLAYER_COUNT} 至 {MAX_PLAYER_COUNT} 人。'
        )

    roles = data.get('role_setup')
    if not valid_role_setup(roles, player_count):
        return error(
            '角色陣容必須剛好符合玩家人數，且特殊角色不可重複。'
        )

    if len(room['players']) > player_count:
        return error('玩家人數不能低於已加入房間的人數！')
    sheriff_enabled = data.get('sheriff_enabled')
    if not isinstance(sheriff_enabled, bool):
        return error('警長設定無效。')

    room['player_count'] = player_count
    room['role_setup'] = roles.copy()
    room['sheriff_enabled'] = sheriff_enabled

    emit(
        'room_config_saved',
        {
            'player_count': player_count,
            'role_setup': room['role_setup'],
            'sheriff_enabled': room['sheriff_enabled']
        }
    )
    socketio.emit(
        'game_config_update',
        {
            'player_count': player_count,
            'role_setup': room['role_setup'],
            'sheriff_enabled': room['sheriff_enabled']
        },
        to=code
    )
    broadcast_state(room)


@socketio.on('create_test_room')
def create_test_room(data):
    """建立測試房間，自動產生七名虛擬玩家。"""
    if not app.config['ENABLE_TEST_TOOLS']:
        return error('正式網站不提供測試房間功能。')

    if has_room_identity(data, request.sid):
        return error(
            '你仍保留正式房間的身分，請先重連原房，不能建立或加入其他房間。'
        )

    name = (data.get('name') or '').strip()

    if not name:
        return error('請輸入主持人暱稱！')

    code = room_code_new()

    players, tokens = create_virtual_players(code)

    room = {
        'code': code,
        'host': request.sid,
        'host_mode': 'moderator',
        'players': players,
        'player_count': PLAYER_COUNT,
        'role_setup': TEST_ROLES.copy(),
        'sheriff_enabled': False,
        'started': True,
        'phase': 'ready',
        'night_number': 0,
        'night_actions': {
            'wolf_targets': {},
            'wolf_target': None,
            'witch_action': None,
            'seer_action': None
        },
        'potions': {
            'antidote': True,
            'poison': True
        },
        'votes': {},
        'last_day_eliminated': None,
        'test_mode': True,
        'test_tokens': tokens,

        # 主持人單一視窗預設尚未選擇玩家。
        # 多視窗登入後則會各自綁定玩家。
        'test_sessions': {}
    }

    assign_test_roles(room)
    rooms[code] = room

    join_room(code)

    player_views = [
        {
            'number': number,
            'name': f'測試玩家 {number}',
            'url': f'/test/{code}/{token}'
        }
        for number, token in tokens.items()
    ]

    emit(
        'room_created',
        {
            'room_code': code,
            'player_number': None,
            'is_host': True,
            'host_mode': 'moderator',
            'players': public_players(room),
            'phase': room['phase'],
            'test_mode': True
        }
    )

    emit(
        'test_room_created',
        {
            'room_code': code,
            'players': player_views,
            'message': '測試房間已建立，七名虛擬玩家已準備完成。'
        }
    )

    broadcast_test_state(room)


# ============================================================
# 11. 測試模式主持人控制
# ============================================================

@socketio.on('test_set_control')
def test_set_control(data):
    """主持人在單一視窗中切換目前控制的玩家。"""
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if not room or not room.get('test_mode'):
        return error('測試房間不存在！')

    if not host_only(room):
        return error('只有測試房間主持人可以切換玩家！')

    player = player_no(room, data.get('player_number'))

    if not player:
        return error('玩家編號無效！')

    room['test_sessions'][request.sid] = player['sid']

    emit(
        'test_control_changed',
        {
            'player_number': player['number'],
            'player_name': player['name'],
            'role': player.get('role'),
            'alive': player['alive']
        }
    )


@socketio.on('test_claim_view')
def test_claim_view(data):
    """多視窗模式：將目前視窗綁定到指定虛擬玩家。"""
    code = (data.get('room_code') or '').strip().upper()
    token = data.get('token') or ''

    room = rooms.get(code)

    if not room or not room.get('test_mode'):
        return error('測試房間不存在！')

    player_number = next(
        (
            number
            for number, saved_token in room['test_tokens'].items()
            if secrets.compare_digest(saved_token, token)
        ),
        None
    )

    if player_number is None:
        return error('測試視窗識別碼無效！')

    player = player_no(room, player_number)

    if not player:
        return error('找不到對應的測試玩家！')

    # 同一玩家只能由一個視窗控制。
    for sid, virtual_sid in list(room['test_sessions'].items()):
        if virtual_sid == player['sid'] and sid != request.sid:
            del room['test_sessions'][sid]

    room['test_sessions'][request.sid] = player['sid']

    join_room(code)

    emit(
        'test_view_ready',
        {
            'room_code': code,
            'player_number': player['number'],
            'player_name': player['name'],
            'role': player.get('role'),
            'phase': room['phase']
        }
    )

    emit(
        'test_state_update',
        test_player_view_data(room, player)
    )


@socketio.on('test_reset')
def test_reset(data):
    """主持人重置測試遊戲。"""
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if not room or not room.get('test_mode'):
        return error('測試房間不存在！')

    if not host_only(room):
        return error('只有測試房間主持人可以重置遊戲！')

    reset_test_game(room)

    socketio.emit(
        'test_game_reset',
        {
            'message': '測試遊戲已重置，角色已重新分配。',
            'phase': room['phase']
        },
        to=room['code']
    )

    broadcast_state(room)


# ============================================================
# 12. 加入正式房間
# ============================================================

@socketio.on('join_room')
def join_game_room(data):
    """玩家加入正式房間。"""
    if has_room_identity(data, request.sid):
        return error(
            '你仍保留正式房間的身分，請先重連原房，不能建立或加入其他房間。'
        )

    code = (data.get('room_code') or '').strip().upper()
    name = (data.get('player_name') or '').strip()

    if not name:
        return error('請輸入暱稱！')

    if code not in rooms:
        return error('房間不存在！')

    room = rooms[code]

    if room.get('test_mode'):
        return error('這是測試房間，不能使用一般加入功能！')

    if room['started']:
        return error('遊戲已經開始，無法加入！')

    if player_sid(room, request.sid):
        return error('你已經在這個房間裡了！')

    if len(room['players']) >= room.get('player_count', PLAYER_COUNT):
        return error(
            f'目前最多只能有 {room.get("player_count", PLAYER_COUNT)} 名玩家！'
        )

    player = {
        'sid': request.sid,
        'name': name,
        'number': len(room['players']) + 1,
        'seat_number': len(room['players']) + 1,
        'is_host': False,
        'alive': True,
        'has_voted': False,
        'recovery_token': secrets.token_urlsafe(32)
    }

    room['players'].append(player)
    join_room(code)

    emit(
        'join_success',
        {
            'room_code': code,
            'player_number': player['number'],
            'player_name': name,
            'players': public_players(room),
            'host_mode': room['host_mode'],
            'phase': room['phase'],
            'player_count': room['player_count'],
            'player_recovery_token': player['recovery_token']
        }
    )

    socketio.emit(
        'player_list_update',
        {'players': public_players(room)},
        to=code
    )


@socketio.on('formal_reconnect')
def formal_reconnect(data):
    """使用正式房間專屬憑證恢復玩家及／或主持人身分。"""
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if (
        not room
        or room.get('test_mode')
        or has_identity_in_other_room(request.sid, code)
    ):
        return emit(
            'reconnect_failed',
            {'message': '無法恢復房間，請重新建立或加入房間。'}
        )

    host_token = data.get('host_token')
    player_token = data.get('player_token')
    host_reconnected = (
        bool(host_token) and isinstance(host_token, str)
        and isinstance(room.get('host_recovery_token'), str)
        and secrets.compare_digest(
            room['host_recovery_token'],
            host_token
        )
    )
    player = next(
        (
            candidate
            for candidate in room['players']
            if (
                bool(player_token)
                and isinstance(player_token, str)
                and isinstance(candidate.get('recovery_token'), str)
            )
            and secrets.compare_digest(
                candidate['recovery_token'],
                player_token
            )
        ),
        None
    )

    if (
        player
        and not host_reconnected
        and isinstance(room.get('host_recovery_token'), str)
        and isinstance(player_token, str)
        and secrets.compare_digest(
            room['host_recovery_token'],
            player_token
        )
    ):
        host_reconnected = True

    if not host_reconnected and not player:
        return emit(
            'reconnect_failed',
            {'message': '無法恢復房間，請重新建立或加入房間。'}
        )

    if (
        session_has_room_identity(request.sid, room)
        and not (
            (
                player
                and request.sid in (
                    player.get('sid'),
                    player.get('detached_sid')
                )
            )
            or (
                host_reconnected
                and request.sid in (
                    room.get('host'),
                    room.get('host_detached_sid')
                )
            )
        )
    ):
        return emit(
            'reconnect_failed',
            {'message': '此連線已加入其他身分，請先返回目前房間。'}
        )

    join_room(code)

    if player:
        previous_sid = player.get('detached_sid') or player.get('sid')
        if previous_sid and previous_sid != request.sid:
            leave_room(code, sid=previous_sid)
        player['sid'] = request.sid
        player.pop('detached_sid', None)

        if previous_sid and previous_sid in room['votes']:
            room['votes'][request.sid] = room['votes'].pop(previous_sid)

        wolf_targets = room['night_actions'].get('wolf_targets', {})
        if previous_sid and previous_sid in wolf_targets:
            wolf_targets[request.sid] = wolf_targets.pop(previous_sid)
        sheriff_votes = room.get('sheriff_votes', {})
        if previous_sid and previous_sid in sheriff_votes:
            sheriff_votes[request.sid] = sheriff_votes.pop(previous_sid)

    if host_reconnected:
        previous_host_sid = (
            room.get('host_detached_sid') or room.get('host')
        )
        if previous_host_sid and previous_host_sid != request.sid:
            leave_room(code, sid=previous_host_sid)
        room['host'] = request.sid
        room.pop('host_detached_sid', None)

    private_state = (
        player_reconnect_state(room, player)
        if player else {}
    )

    emit(
        'reconnect_success',
        {
            'room_code': code,
            'host_mode': room['host_mode'],
            'is_host': host_reconnected,
            'player_number': player['number'] if player else None,
            'role': private_state.get('role'),
            'has_voted': private_state.get('has_voted', False),
            'sheriff_voted': private_state.get('sheriff_voted', False),
            'witch_submitted': private_state.get(
                'witch_submitted', False
            ),
            'seer_submitted': private_state.get('seer_submitted', False),
            'seer_result': private_state.get('seer_result'),
            'role_action_submitted': private_state.get(
                'role_action_submitted', False
            ),
            'started': room['started'],
            'phase': room['phase'],
            'night_number': room['night_number'],
            'night_stage': (
                room.get('night_stage') if host_reconnected else None
            ),
            'player_count': room.get('player_count', PLAYER_COUNT),
            'role_setup': (
                room.get('role_setup', [])
                if host_reconnected and not room['started'] else None
            ),
            'sheriff_enabled': room.get('sheriff_enabled', False),
            'players': public_players(room)
        }
    )

    if room['started']:
        if room['phase'] == 'day_vote':
            alive_players = [
                candidate for candidate in room['players']
                if candidate['alive'] and candidate.get('can_vote', True)
            ]
            emit(
                'vote_progress',
                {
                    'voted': sum(
                        player_action_sid(candidate) in room['votes']
                        for candidate in alive_players
                    ),
                    'total': len(alive_players),
                    'players': public_players(room)
                }
            )

        if room['phase'] == 'night_wolves':
            if (
                player
                and player['alive']
                and role_faction(room, player) == 'wolf'
            ):
                if is_wolf_kill_stage(room, player):
                    emit(
                        'werewolf_targets',
                        {
                            'targets': [
                                {
                                    'number': target['number'],
                                    'name': target['name']
                                }
                                for target in room['players']
                                if target['alive']
                            ],
                            'current_target': room['night_actions'][
                                'wolf_targets'
                            ].get(player['sid'])
                        }
                    )

                emit('werewolf_action_update', wolves_state(room))

            if (
                host_reconnected
                and room['host_mode'] == 'moderator'
            ):
                emit('werewolf_action_update', wolves_state(room))

        if room['phase'] == 'night_witch':
            witch = next(
                (
                    candidate for candidate in room['players']
                    if candidate.get('role') == '女巫'
                    and candidate['alive']
                ),
                None
            )

            if player and player is witch:
                wolf_target = player_no(
                    room,
                    room['night_actions'].get('wolf_target')
                )
                emit(
                    'witch_started',
                    {
                        'role': '女巫',
                        'is_moderator': False,
                        'submitted': private_state['witch_submitted'],
                        'wolf_target': (
                            {
                                'number': wolf_target['number'],
                                'name': wolf_target['name']
                            }
                            if wolf_target else None
                        ),
                        'antidote_available': room['potions']['antidote'],
                        'poison_available': room['potions']['poison'],
                        'allow_self_save': (
                            ALLOW_FIRST_NIGHT_SELF_SAVE
                            and room['night_number'] == 1
                        )
                    }
                )
            elif host_reconnected and room['host_mode'] == 'moderator':
                emit(
                    'witch_action_update',
                    {
                        'message': (
                            '女巫已完成本階段行動。'
                            if room['night_actions'].get('witch_action')
                            else '等待女巫完成本階段行動。'
                        )
                    }
                )

        if room['phase'] == 'night_seer':
            seer = next(
                (
                    candidate for candidate in room['players']
                    if candidate.get('role') == '預言家'
                    and candidate['alive']
                ),
                None
            )

            if player and player is seer:
                emit(
                    'seer_started',
                    {
                        'role': '預言家',
                        'is_moderator': False,
                        'submitted': private_state['seer_submitted'],
                        'players': public_players(room),
                        'player_number': player['number']
                    }
                )

                if private_state.get('seer_result'):
                    emit('seer_action_result', private_state['seer_result'])
            elif host_reconnected and room['host_mode'] == 'moderator':
                emit(
                    'seer_action_update',
                    {
                        'message': (
                            '預言家已完成查驗。'
                            if room['night_actions'].get('seer_action')
                            else '等待預言家完成查驗。'
                        )
                    }
                )

        if room['phase'] == 'night_actions':
            stage = room.get('night_stage')
            actors = night_stage_players(room, stage) if stage else []
            if (
                host_reconnected
                and room['host_mode'] == 'moderator'
            ):
                emit('host_role_stage', {'stage': stage})

            if player and player in actors:
                if stage == '狼人':
                    emit(
                        'werewolf_targets',
                        {
                            'targets': [
                                {
                                    'number': target['number'],
                                    'name': target['name']
                                }
                                for target in room['players']
                                if target['alive']
                            ],
                            'current_target': room['night_actions'][
                                'wolf_targets'
                            ].get(player['sid'])
                        }
                    )
                elif stage == '女巫':
                    wolf_target = seat_player(
                        room,
                        room['night_actions'].get('wolf_target_seat')
                    )
                    emit(
                        'witch_started',
                        {
                            'role': stage,
                            'submitted': private_state['witch_submitted'],
                            'wolf_target': (
                                {
                                    'number': wolf_target['number'],
                                    'name': wolf_target['name']
                                }
                                if wolf_target else None
                            ),
                            'antidote_available': room['potions']['antidote'],
                            'poison_available': room['potions']['poison'],
                            'allow_self_save': (
                                ALLOW_FIRST_NIGHT_SELF_SAVE
                                and room['night_number'] == 1
                            )
                        }
                    )
                elif stage == '預言家':
                    emit(
                        'seer_started',
                        {
                            'role': stage,
                            'submitted': private_state['seer_submitted'],
                            'players': public_players(room),
                            'player_number': player['number']
                        }
                    )
                    if private_state.get('seer_result'):
                        emit('seer_action_result', private_state['seer_result'])
                else:
                    send_role_action_prompt(room, player)

            if (
                stage == '狼人'
                and player
                and player['alive']
                and role_faction(room, player) == 'wolf'
            ):
                emit('werewolf_action_update', wolves_state(room))

        if room['phase'] == 'death_action':
            active = room.get('active_death_action')
            actor = seat_player(room, active['seat_number']) if active else None
            prompt = {
                'role': active['role'],
                'shooter_number': actor['number'],
                'targets': living_target_options(room, active['seat_number'])
            } if actor and active else None
            if player and actor is player and prompt:
                emit('death_action_prompt', prompt)
            if (
                host_reconnected
                and room['host_mode'] == 'moderator'
                and prompt
            ):
                emit('host_death_action_prompt', prompt)

        if room['phase'] == 'sheriff_transfer' and host_reconnected:
            emit(
                'sheriff_transfer_prompt',
                {
                    'players': [
                        {'number': candidate['number'], 'name': candidate['name']}
                        for candidate in room['players']
                        if candidate['alive']
                    ]
                }
            )

        if room['phase'] == 'blood_moon_final' and host_reconnected:
            emit(
                'blood_moon_final_prompt',
                {'targets': living_target_options(room)}
            )

    broadcast_state(room)


@socketio.on('leave_room')
def return_home_from_room(data):
    """離開大廳，或在遊戲中暫時離開並保留可重連席位。"""
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if not room or room.get('test_mode'):
        return error('正式房間不存在！')

    player = player_sid(room, request.sid)
    is_host = room.get('host') == request.sid
    if not player and not is_host:
        return error('你目前不在這個房間裡。')

    if room['started']:
        if player:
            player['detached_sid'] = player['sid']
            player['sid'] = (
                f'detached:{secrets.token_urlsafe(24)}'
            )
        if is_host:
            room['host_detached_sid'] = request.sid
            room['host'] = f'detached:{secrets.token_urlsafe(24)}'

        emit(
            'returned_home',
            {'room_code': code, 'preserved': True}
        )
        leave_room(code)

        if (
            room['phase'] == 'night_wolves'
            or (
                room['phase'] == 'night_actions'
                and room.get('night_stage') == '狼人'
            )
        ):
            broadcast_wolves(room)
        return

    closes_room = False
    was_host = is_host or bool(player and player.get('is_host'))
    if player:
        room['players'].remove(player)
        for number, remaining in enumerate(room['players'], start=1):
            remaining['number'] = number
            remaining['seat_number'] = number

    if was_host:
        if room['host_mode'] == 'player' and room['players']:
            new_host = room['players'][0]
            room['host'] = new_host['sid']
            room['host_recovery_token'] = new_host['recovery_token']
            for candidate in room['players']:
                candidate['is_host'] = candidate is new_host
            socketio.emit(
                'lobby_host_changed',
                {
                    'room_code': code,
                    'player_number': new_host['number'],
                    'is_host': True,
                    'host_mode': room['host_mode'],
                    'players': public_players(room),
                    'phase': room['phase'],
                    'player_count': room['player_count'],
                    'role_setup': room['role_setup'],
                    'sheriff_enabled': room['sheriff_enabled']
                },
                to=new_host['sid']
            )
        else:
            closes_room = True

    emit(
        'returned_home',
        {'room_code': code, 'preserved': False}
    )
    leave_room(code)

    if closes_room:
        socketio.emit(
            'room_closed',
            {'message': '房主已離開，大廳已關閉。'},
            to=code
        )
        close_room(code)
        rooms.pop(code, None)
        return

    socketio.emit(
        'player_list_update',
        {'players': public_players(room)},
        to=code
    )
    broadcast_state(room)


# ============================================================
# 13. 開始正式遊戲
# ============================================================

@socketio.on('start_game')
def start_game(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if not room:
        return error('房間不存在！')

    if room.get('test_mode'):
        return error('測試房間已自動開始，請使用測試控制功能！')

    if not host_only(room):
        return error('只有房主／主持人可以開始遊戲！')

    if room['started']:
        return error('遊戲已經開始！')

    if len(room['players']) != room.get('player_count', PLAYER_COUNT):
        return error(
            f'需要剛好 {room.get("player_count", PLAYER_COUNT)} 名玩家才能開始遊戲！'
        )

    roles = room.get('role_setup', default_role_setup(PLAYER_COUNT)).copy()
    if not valid_role_setup(roles, room['player_count']):
        return error('角色陣容設定無效，請重新儲存遊戲設定。')

    random.shuffle(roles)

    for player, role in zip(room['players'], roles):
        player.update({
            'role': role,
            'alive': True,
            'has_voted': False,
            'can_vote': True,
            'is_sheriff': False,
            'silenced': False,
            'transformed_wolf': False,
            'awakened_wolf': False,
            'revealed_idiot': False,
            'swapped_number': False
        })
        player['seat_number'] = player['number']

    used_roles = set(roles)
    thief_options = [
        role for role in ALL_ROLES
        if role not in used_roles
    ]

    room.update({
        'started': True,
        'phase': 'ready',
        'night_number': 0,
        'night_stage': None,
        'night_stage_index': -1,
        'night_completed_stages': [],
        'first_day': True,
        'potions': {
            'antidote': True,
            'poison': True
        },
        'votes': {},
        'sheriff_votes': {},
        'sheriff_election_done': not room.get('sheriff_enabled', True),
        'sheriff_candidates': [],
        'sheriff_number': None,
        'last_day_eliminated': None,
        'last_day_eliminated_faction': None,
        'previous_guarded': None,
        'previous_silenced': None,
        'previous_dreamwalker': None,
        'swapped_seats': set(),
        'thief_options': random.sample(thief_options, 2),
        'couple': [],
        'cupid_faction': 'good',
        'winner_override': None,
        'pending_death_actions': [],
        'pending_resolution': None,
        'pending_sheriff_transfer': None,
        'players_marked_to_die_at_dusk': []
    })

    room['night_actions'] = {
        'wolf_targets': {},
        'wolf_target': None,
        'witch_action': None,
        'seer_action': None,
        'role_actions': {},
        'guard_target': None,
        'wolf_beauty_target': None,
        'dreamwalker_target': None,
        'cursed_target': None,
        'muted_target': None,
        'seer_kill_source': None,
        'thief_choices': None,
        'love': None,
        'wild_child_model': None,
        'fortune_bound': None,
        'evil_knight_revenge': None,
        'hunter_shots': {},
        'night_kills': []
    }

    send_game_started(room)

    socketio.emit(
        'phase_update',
        {
            'phase': 'ready',
            'message': '身份已分配，房主可以開始第一晚。'
        },
        to=code
    )

    broadcast_state(room)


def resolve_sheriff_election(room):
    counts = {}
    for seat in room['sheriff_votes'].values():
        counts[seat] = counts.get(seat, 0) + 1

    max_votes = max(counts.values()) if counts else 0
    leaders = [
        seat for seat, count in counts.items()
        if count == max_votes
    ]
    elected = seat_player(room, leaders[0]) if len(leaders) == 1 else None

    for player in room['players']:
        player['is_sheriff'] = player is elected

    room['sheriff_number'] = (
        elected['number'] if elected else None
    )
    room['sheriff_election_done'] = True
    room['phase'] = 'day_discussion'

    message = (
        f'{elected["number"]} 號 {elected["name"]} 當選警長。'
        if elected else '警長投票平票，這一局沒有警長。'
    )
    socketio.emit(
        'sheriff_election_result',
        {
            'message': message,
            'sheriff_number': room['sheriff_number'],
            'players': public_players(room)
        },
        to=room['code']
    )
    socketio.emit(
        'phase_update',
        {
            'phase': room['phase'],
            'message': message + '開始白天討論。'
        },
        to=room['code']
    )
    broadcast_state(room)


# ============================================================
# 14. 遊戲階段切換
# ============================================================

@socketio.on('advance_phase')
def advance_phase(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if not room:
        return error('房間不存在！')

    if not host_only(room):
        return error('只有房主／主持人可以切換階段！')

    phase = room['phase']

    if not room.get('test_mode'):
        if phase in ('ready', 'day_result'):
            if phase == 'day_result' and end_if_won(room):
                return

            begin_night(room)
            return

        if phase == 'night_actions':
            if not night_stage_is_ready(room):
                return error('目前角色尚未提交行動，或狼人目標尚未一致。')

            if room.get('night_stage') == '狼人':
                info = wolves_state(room)
                room['night_actions']['wolf_target'] = (
                    info['agreed_target_number']
                )
                target = player_no(
                    room,
                    info['agreed_target_number']
                )
                room['night_actions']['wolf_target_seat'] = (
                    target['seat_number'] if target else None
                )

            advance_night_stage(room)
            return

        if phase == 'day_sheriff_candidates':
            candidates = [
                seat_player(room, seat)
                for seat in room.get('sheriff_candidates', [])
            ]
            candidates = [
                player for player in candidates
                if player and player['alive']
            ]
            if not candidates:
                room['sheriff_election_done'] = True
                room['phase'] = 'day_discussion'
                socketio.emit(
                    'phase_update',
                    {
                        'phase': room['phase'],
                        'message': '沒有警長候選人，開始白天討論。'
                    },
                    to=code
                )
                broadcast_state(room)
                return

            room['phase'] = 'day_sheriff_vote'
            room['sheriff_votes'] = {}
            socketio.emit(
                'phase_update',
                {
                    'phase': room['phase'],
                    'message': '警長候選人已確定，開始警長投票。'
                },
                to=code
            )
            broadcast_state(room)
            return

        if phase == 'day_sheriff_vote':
            eligible = [
                player for player in room['players']
                if player['alive'] and player.get('can_vote', True)
            ]
            if any(
                player_action_sid(player) not in room['sheriff_votes']
                for player in eligible
            ):
                return error('還有存活玩家尚未投出警長票！')

            resolve_sheriff_election(room)
            return

        if phase == 'death_action':
            return error('請先完成死亡角色的反擊行動。')

        if phase == 'sheriff_transfer':
            return error('請先傳遞或撕毀警長徽章。')

        if phase == 'blood_moon_final':
            return error('請先由主持人選擇血月使徒的最後襲擊目標。')

    if phase in ('ready', 'day_result'):
        if phase == 'day_result' and end_if_won(room):
            return

        begin_night(room)
        return

    if phase == 'night_wolves':
        if alive_role(room, '狼人'):
            info = wolves_state(room)

            if not info['all_selected']:
                return error('還有存活狼人尚未選擇目標！')

            if not info['same_target']:
                return error('狼人選擇不一致，請先協調成相同目標！')

            room['night_actions']['wolf_target'] = (
                info['agreed_target_number']
            )
        else:
            room['night_actions']['wolf_target'] = None

        room['phase'] = 'night_witch'

        send_role_stage(room, 'witch_started')

        socketio.emit(
            'phase_update',
            {
                'phase': room['phase'],
                'message': '狼人階段完成，進入女巫階段。'
            },
            to=code
        )

        broadcast_state(room)
        return

    if phase == 'night_witch':
        if (
            alive_role(room, '女巫')
            and room['night_actions'].get('witch_action') is None
        ):
            return error('請等待女巫提交行動；若女巫已出局，可再次按下一階段跳過。')

        room['phase'] = 'night_seer'

        send_role_stage(room, 'seer_started')

        socketio.emit(
            'phase_update',
            {
                'phase': room['phase'],
                'message': '進入預言家查驗階段。'
            },
            to=code
        )

        broadcast_state(room)
        return

    if phase == 'night_seer':
        if (
            alive_role(room, '預言家')
            and room['night_actions'].get('seer_action') is None
        ):
            return error('請等待預言家完成查驗；若預言家已出局，可再次按下一階段跳過。')

        resolve_night(room)
        return

    if phase == 'day_discussion':
        room['phase'] = 'day_vote'
        room['votes'] = {}

        for player in room['players']:
            player['has_voted'] = False

        socketio.emit(
            'phase_update',
            {
                'phase': room['phase'],
                'message': '開始投票，存活玩家請投給一位玩家。'
            },
            to=code
        )

        socketio.emit(
            'vote_started',
            {'players': public_players(room)},
            to=code
        )

        broadcast_state(room)
        return

    if phase == 'day_vote':
        alive_players = [
            player for player in room['players']
            if player['alive'] and player.get('can_vote', True)
        ]

        if any(
            player_action_sid(player) not in room['votes']
            for player in alive_players
        ):
            return error('還有存活玩家尚未投票！')

        if room.get('test_mode'):
            resolve_vote(room)
        else:
            resolve_formal_vote(room)
        return

    return error('目前階段無法切換。')


# ============================================================
# 15. 狼人事件
# ============================================================

@socketio.on('get_werewolf_targets')
def get_werewolf_targets(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if not room:
        return error('房間不存在！')

    player = player_sid(room, request.sid)

    if (
        not player
        or not player['alive']
        or role_faction(room, player) != 'wolf'
        or not (
            room['phase'] == 'night_wolves'
            or (
                room['phase'] == 'night_actions'
                and room.get('night_stage') == '狼人'
            )
        )
    ):
        return error('只有狼人行動階段的存活狼人可以查看行動面板！')

    emit('werewolf_action_update', wolves_state(room))

    if not is_wolf_kill_stage(room, player):
        return

    emit(
        'werewolf_targets',
        {
            'targets': [
                {
                    'number': target['number'],
                    'name': target['name']
                }
                for target in room['players']
                if target['alive']
                and (
                    not room.get('fortune_bound')
                    or target.get('seat_number') in room['fortune_bound']
                )
                and not (
                    player.get('role') == '狼美人'
                    and target['sid'] == player['sid']
                )
            ],
            'current_target': room['night_actions']['wolf_targets'].get(
                player['sid']
            )
        }
    )


@socketio.on('werewolf_action')
def werewolf_action(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if not room:
        return error('房間不存在！')

    player = player_sid(room, request.sid)
    target = player_no(room, data.get('target_number'))

    if (
        not player
        or not player['alive']
        or not is_wolf_kill_stage(room, player)
    ):
        return error('只有存活的狼人才可以選擇目標！')

    if not target or not target['alive']:
        return error('目標玩家不存在或已出局！')

    if (
        room.get('fortune_bound')
        and target.get('seat_number') not in room['fortune_bound']
    ):
        return error('占卜師的能力限制狼人只能襲擊綁定玩家。')

    if (
        player.get('role') == '狼美人'
        and target['sid'] == player['sid']
    ):
        return error('狼美人不可自刀。')

    room['night_actions']['wolf_targets'][player['sid']] = (
        target['number']
    )
    room['night_actions'].setdefault('role_actions', {})[
        player.get('seat_number', player['number'])
    ] = {'target_seat': target.get('seat_number', target['number'])}

    emit(
        'werewolf_action_success',
        {
            'message': f'已選擇 {target["number"]} 號玩家。',
            'target_number': target['number']
        }
    )

    broadcast_wolves(room)


# ============================================================
# 16. 女巫事件
# ============================================================

@socketio.on('witch_action')
def witch_action(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if not room:
        return error('房間不存在！')

    player = player_sid(room, request.sid)
    formal = not room.get('test_mode')

    if formal:
        correct_phase = (
            room['phase'] == 'night_actions'
            and room.get('night_stage') == '女巫'
        )
    else:
        correct_phase = room['phase'] == 'night_witch'

    if not correct_phase:
        return error('目前不是女巫行動階段！')

    if not player or not player['alive'] or player.get('role') != '女巫':
        return error('只有存活的女巫可以行動！')

    if room['night_actions'].get('witch_action') is not None:
        return error('女巫本晚已經提交行動！')

    use_antidote = bool(data.get('use_antidote'))
    raw_poison = data.get('poison_target_number')

    try:
        poison_number = (
            int(raw_poison)
            if raw_poison not in (None, '', 'none')
            else None
        )
    except (TypeError, ValueError):
        return error('毒藥目標無效！')

    if use_antidote and poison_number is not None:
        return error('女巫每晚最多使用一瓶藥，不能同時使用解藥與毒藥！')

    if use_antidote and not room['potions']['antidote']:
        return error('解藥已經用完！')

    if poison_number is not None and not room['potions']['poison']:
        return error('毒藥已經用完！')

    wolf_number = room['night_actions'].get('wolf_target')
    wolf_target = (
        seat_player(room, room['night_actions'].get('wolf_target_seat'))
        if formal else player_no(room, wolf_number)
    )

    if use_antidote and not wolf_target:
        return error('沒有狼人襲擊目標，無法使用解藥！')

    if (
        use_antidote
        and wolf_target is player
        and not (
            ALLOW_FIRST_NIGHT_SELF_SAVE
            and room['night_number'] == 1
        )
    ):
        return error('女巫不能使用解藥救自己！')

    target = (
        player_no(room, poison_number)
        if poison_number is not None
        else None
    )

    if poison_number is not None and (
        not target or not target['alive']
    ):
        return error('毒藥目標不存在或已出局！')

    room['night_actions']['witch_action'] = {
        'use_antidote': use_antidote,
        'poison_target_number': poison_number,
        'poison_target_seat': (
            target.get('seat_number', target['number'])
            if target and formal else None
        )
    }

    if (
        formal
        and target
        and target.get('role') == '惡靈騎士'
        and room['night_actions'].get('evil_knight_revenge') is None
    ):
        room['night_actions']['evil_knight_revenge'] = '女巫'

    if use_antidote:
        room['potions']['antidote'] = False

    if poison_number is not None:
        room['potions']['poison'] = False

    emit(
        'witch_action_success',
        {
            'message': '女巫行動已提交。',
            'antidote_available': room['potions']['antidote'],
            'poison_available': room['potions']['poison']
        }
    )

    socketio.emit(
        'witch_action_update',
        {'message': '女巫已完成本階段行動。'},
        to=room['host']
    )

    if formal:
        emit_role_stage_progress(room)
    else:
        broadcast_test_state(room)


# ============================================================
# 17. 預言家事件
# ============================================================

@socketio.on('seer_action')
def seer_action(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if not room:
        return error('房間不存在！')

    player = player_sid(room, request.sid)
    target = player_no(room, data.get('target_number'))
    formal = not room.get('test_mode')

    if formal:
        correct_phase = (
            room['phase'] == 'night_actions'
            and room.get('night_stage') == '預言家'
        )
    else:
        correct_phase = room['phase'] == 'night_seer'

    if not correct_phase:
        return error('目前不是預言家查驗階段！')

    if not player or not player['alive'] or player.get('role') != '預言家':
        return error('只有存活的預言家可以查驗！')

    if room['night_actions'].get('seer_action') is not None:
        return error('預言家本晚已經查驗過！')

    if not target or not target['alive']:
        return error('查驗目標不存在或已出局！')

    if target['sid'] == player['sid']:
        return error('預言家不能查驗自己！')

    is_wolf = (
        (
            role_faction(room, target) == 'wolf'
            and target.get('role') != '隱狼'
        )
        if formal else target.get('role') == '狼人'
    )

    room['night_actions']['seer_action'] = {
        'target_number': target['number'],
        'target_seat': target.get('seat_number', target['number']),
        'is_werewolf': is_wolf
    }

    if (
        formal
        and target.get('role') == '惡靈騎士'
        and room['night_actions'].get('evil_knight_revenge') is None
    ):
        room['night_actions']['evil_knight_revenge'] = '預言家'

    emit(
        'seer_action_result',
        {
            'target_number': target['number'],
            'target_name': target['name'],
            'result': '壞人（狼人）' if is_wolf else '好人'
        }
    )

    socketio.emit(
        'seer_action_update',
        {'message': '預言家已完成查驗。'},
        to=room['host']
    )

    if formal:
        emit_role_stage_progress(room)
    else:
        broadcast_test_state(room)


# ============================================================
# 18. 玩家投票事件
# ============================================================

@socketio.on('cast_vote')
def cast_vote(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if not room:
        return error('房間不存在！')

    player = player_sid(room, request.sid)
    target = player_no(room, data.get('target_number'))


    # ========================================================
    # 測試模式投票診斷
    # ========================================================

    if room.get('test_mode'):
        mapped_sid = room.get(
            'test_sessions', {}
        ).get(request.sid, request.sid)

        print('\n========== 投票診斷 ==========')

        print('目前 Socket ID：', request.sid)
        print('對應虛擬玩家 SID：', mapped_sid)

        print(
            '目前控制玩家：',
            {
                'number': player['number'],
                'name': player['name'],
                'role': player.get('role'),
                'alive': player['alive']
            } if player else None
        )

        print('玩家總數：', len(room['players']))

        print(
            '存活玩家：',
            [
                {
                    'number': p['number'],
                    'role': p.get('role'),
                    'alive': p['alive']
                }
                for p in room['players']
                if p['alive']
            ]
        )

        print('存活人數：', sum(
            1 for p in room['players'] if p['alive']
        ))

        print('目前投票紀錄：', room['votes'])

        print('==============================\n')

    if room['phase'] != 'day_vote':
        return error('目前不是投票階段！')

    if not player or not player['alive']:
        return error('只有存活玩家可以投票！')

    if not player.get('can_vote', True):
        return error('你目前不能投票。')

    if player['sid'] in room['votes']:
        return error('你已經投過票了！')

    if not target or not target['alive']:
        return error('投票對象不存在或已出局！')

    room['votes'][player['sid']] = target['number']
    player['has_voted'] = True

    emit(
        'vote_success',
        {
            'message': f'已投票給 {target["number"]} 號玩家。'
        }
    )

    alive_players = [
        item for item in room['players']
        if item['alive'] and item.get('can_vote', True)
    ]

    socketio.emit(
        'vote_progress',
        {
            'voted': len(room['votes']),
            'total': len(alive_players),
            'players': public_players(room)
        },
        to=room['code']
    )

    broadcast_state(room)


# ============================================================
# 19. 玩家離線處理
# ============================================================

@socketio.on('disconnect')
def handle_disconnect():
    """處理玩家或主持人斷線。"""
    for room in rooms.values():

        # 測試視窗斷線時，只解除視窗綁定，不讓虛擬玩家出局。
        if room.get('test_mode'):
            if request.sid in room.get('test_sessions', {}):
                del room['test_sessions'][request.sid]
                broadcast_test_state(room)
                continue

        # 正式遊戲暫時不自動移除玩家。
        # 避免玩家重新連線前，遊戲資料直接遺失。


# ============================================================
# 20. 啟動伺服器
# ============================================================

if __name__ == '__main__':
    socketio.run(
        app,
        host=os.environ.get('HOST', '127.0.0.1'),
        port=int(os.environ.get('PORT', '5000')),
        debug=app.config['DEBUG']
    )
