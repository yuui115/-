from flask import Flask, render_template, request
from flask_socketio import SocketIO, emit, join_room
import random
import secrets
import string


# ============================================================
# 1. 基本設定
# ============================================================

app = Flask(__name__)
app.config['SECRET_KEY'] = 'change-this-development-secret'

socketio = SocketIO(app, cors_allowed_origins='*')

rooms = {}

ROLES = [
    '狼人', '狼人',
    '女巫',
    '預言家',
    '村民', '村民', '村民'
]

PLAYER_COUNT = 7
ALLOW_FIRST_NIGHT_SELF_SAVE = True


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
                'has_voted'
            )
        }
        for player in room['players']
    ]


def host_only(room):
    """確認目前連線是否為房主／主持人。"""
    return room['host'] == request.sid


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
        'test_mode': room.get('test_mode', False)
    }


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
    """整理所有存活狼人的選擇狀態。"""
    wolves = [
        player for player in room['players']
        if player.get('role') == '狼人' and player['alive']
    ]

    choices = []
    targets = []

    for wolf in wolves:
        target_number = room['night_actions']['wolf_targets'].get(
            wolf['sid']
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
            targets.append(target['number'])

        choices.append({
            'player_number': wolf['number'],
            'player_name': wolf['name'],
            'target_number': target_number,
            'target_name': target_name
        })

    all_selected = bool(wolves) and len(targets) == len(wolves)
    same_target = all_selected and len(set(targets)) == 1

    if same_target:
        status = '所有狼人已選擇相同目標'
    elif all_selected:
        status = '狼人選擇不一致'
    else:
        status = '尚有狼人未選擇目標'

    return {
        'choices': choices,
        'total_werewolves': len(wolves),
        'selected_count': len(targets),
        'all_selected': all_selected,
        'same_target': same_target,
        'agreed_target_number': targets[0] if same_target else None,
        'status': status
    }


def broadcast_wolves(room):
    """將狼人選擇狀態同步給存活狼人及主持人。"""
    info = wolves_state(room)

    for player in room['players']:
        if player.get('role') == '狼人' and player['alive']:
            socketio.emit(
                'werewolf_action_update',
                info,
                to=player['sid']
            )

    if room['host_mode'] == 'moderator':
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


def begin_night(room):
    """開始新的一晚，重置本晚行動。"""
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

def resolve_night(room):
    """結算狼人襲擊、女巫解藥及毒藥。"""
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
    return render_template('index.html')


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
    name = (data.get('name') or '').strip()
    mode = data.get('host_mode', 'player')

    if not name:
        return error('請輸入暱稱！')

    if mode not in ('player', 'moderator'):
        mode = 'player'

    code = room_code_new()
    players = []

    if mode == 'player':
        players.append({
            'sid': request.sid,
            'name': name,
            'number': 1,
            'is_host': True,
            'alive': True,
            'has_voted': False
        })

    room = {
        'code': code,
        'host': request.sid,
        'host_mode': mode,
        'players': players,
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
            'phase': room['phase']
        }
    )


@socketio.on('create_test_room')
def create_test_room(data):
    """建立測試房間，自動產生七名虛擬玩家。"""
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

    if len(room['players']) >= PLAYER_COUNT:
        return error('目前最多只能有 7 名玩家！')

    player = {
        'sid': request.sid,
        'name': name,
        'number': len(room['players']) + 1,
        'is_host': False,
        'alive': True,
        'has_voted': False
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
            'phase': room['phase']
        }
    )

    socketio.emit(
        'player_list_update',
        {'players': public_players(room)},
        to=code
    )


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

    if len(room['players']) != PLAYER_COUNT:
        return error('需要剛好 7 名玩家才能開始遊戲！')

    roles = ROLES.copy()
    random.shuffle(roles)

    for player, role in zip(room['players'], roles):
        player.update({
            'role': role,
            'alive': True,
            'has_voted': False
        })

    room.update({
        'started': True,
        'phase': 'ready',
        'night_number': 0,
        'potions': {
            'antidote': True,
            'poison': True
        },
        'votes': {},
        'last_day_eliminated': None
    })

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
            if player['alive']
        ]

        if any(
            player['sid'] not in room['votes']
            for player in alive_players
        ):
            return error('還有存活玩家尚未投票！')

        resolve_vote(room)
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

    if room['phase'] != 'night_wolves':
        return error('目前不是狼人行動階段！')

    if not player or not player['alive'] or player.get('role') != '狼人':
        return error('只有存活的狼人才可以選擇目標！')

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
            'current_target': room['night_actions']['wolf_targets'].get(
                player['sid']
            )
        }
    )

    emit('werewolf_action_update', wolves_state(room))


@socketio.on('werewolf_action')
def werewolf_action(data):
    code = (data.get('room_code') or '').strip().upper()
    room = rooms.get(code)

    if not room:
        return error('房間不存在！')

    player = player_sid(room, request.sid)
    target = player_no(room, data.get('target_number'))

    if room['phase'] != 'night_wolves':
        return error('目前不是狼人行動階段！')

    if not player or not player['alive'] or player.get('role') != '狼人':
        return error('只有存活的狼人才可以選擇目標！')

    if not target or not target['alive']:
        return error('目標玩家不存在或已出局！')

    # 狼人可以自刀，也可以選擇另一名狼人。
    room['night_actions']['wolf_targets'][player['sid']] = (
        target['number']
    )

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

    if room['phase'] != 'night_witch':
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

    if use_antidote and wolf_number is None:
        return error('沒有狼人襲擊目標，無法使用解藥！')

    if (
        use_antidote
        and wolf_number == player['number']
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
        'poison_target_number': poison_number
    }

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

    if room['phase'] != 'night_seer':
        return error('目前不是預言家查驗階段！')

    if not player or not player['alive'] or player.get('role') != '預言家':
        return error('只有存活的預言家可以查驗！')

    if room['night_actions'].get('seer_action') is not None:
        return error('預言家本晚已經查驗過！')

    if not target or not target['alive']:
        return error('查驗目標不存在或已出局！')

    if target['sid'] == player['sid']:
        return error('預言家不能查驗自己！')

    is_wolf = target.get('role') == '狼人'

    room['night_actions']['seer_action'] = {
        'target_number': target['number'],
        'is_werewolf': is_wolf
    }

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
        if item['alive']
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
    socketio.run(app, debug=True)
