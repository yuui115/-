
// ============================================================
// 1. 初始化與共用工具
// ============================================================

const socket = io();

const $ = id => document.getElementById(id);

let roomCode = '';
let myNumber = null;
let myRole = null;
let isHost = false;
let hostMode = 'player';

let currentPhase = 'lobby';
let currentNightStage = null;
let publicPlayers = [];
let playerCount = 7;
let sheriffCandidates = [];
let sheriffVoted = false;
let roleActionPrompt = null;
let hostResolutionKind = null;

let witchSubmitted = false;
let seerSubmitted = false;
let voted = false;

// 測試模式資料
let isTestMode = false;
let isTestView = false;
let testPlayerViews = [];
let testSelectedNumber = null;
const formalRecoveryStorageKey = 'werewolf-formal-recovery';
const roleChoices = [
    '狼人', '狼王', '隱狼', '白狼王', '狼美人', '惡靈騎士',
    '石像鬼', '血月使徒', '預言家', '女巫', '獵人', '守衛',
    '白痴', '訓熊師', '禁言長老', '攝夢人', '騎士', '魔術師',
    '獵魔人', '烏鴉', '守墓人', '占卜師', '平民', '老流氓',
    '野孩子', '盜賊', '炸彈人', '丘比特'
];
const rolePresets = {
    6: [2, 2, 2],
    7: [2, 2, 3],
    8: [3, 3, 2],
    9: [3, 3, 3],
    10: [3, 3, 4],
    11: [4, 4, 3],
    12: [4, 4, 4],
    13: [4, 4, 5],
    14: [5, 5, 4],
    15: [5, 5, 5],
    16: [5, 5, 6],
    17: [6, 6, 5],
    18: [6, 6, 6]
};
const defaultGodRoles = [
    '預言家', '女巫', '獵人', '守衛', '白痴', '訓熊師',
    '禁言長老', '攝夢人', '騎士', '魔術師', '獵魔人',
    '烏鴉', '守墓人', '占卜師'
];


function saveFormalRecovery(data) {
    const recovery = {
        room_code: data.room_code,
        host_token: data.host_recovery_token || null,
        player_token: data.player_recovery_token || null,
        returned_home: false
    };

    if (recovery.host_token || recovery.player_token) {
        localStorage.setItem(
            formalRecoveryStorageKey,
            JSON.stringify(recovery)
        );
    }
}


function updateReconnectOption() {
    const recovery = readFormalRecovery();
    const button = $('reconnect-room');

    if (!button) {
        return;
    }

    if (recovery && recovery.room_code) {
        button.textContent = `重連保留中的房間 ${recovery.room_code}`;
        show('reconnect-room');
    } else {
        hide('reconnect-room');
    }
}


function readFormalRecovery() {
    const saved = localStorage.getItem(formalRecoveryStorageKey);

    if (!saved) {
        return null;
    }

    try {
        return JSON.parse(saved);
    } catch (error) {
        localStorage.removeItem(formalRecoveryStorageKey);
        toast('重連資料無法讀取，請重新加入房間。');
        return null;
    }
}

// 從網址判斷是否為測試玩家視窗
const pathParts = window.location.pathname.split('/').filter(Boolean);

if (pathParts.length === 3 && pathParts[0] === 'test') {
    isTestView = true;
    isTestMode = true;

    roomCode = pathParts[1].toUpperCase();

    const testToken = pathParts[2];

    socket.on('connect', () => {
        socket.emit('test_claim_view', {
            room_code: roomCode,
            token: testToken
        });
    });
} else {
    socket.on('connect', () => {
        const recovery = readFormalRecovery();

        if (recovery && !recovery.returned_home) {
            socket.emit('formal_reconnect', recovery);
        } else {
            updateReconnectOption();
        }
    });
}


// ============================================================
// 2. 共用畫面工具
// ============================================================

function show(id) {
    $(id).classList.remove('hidden');
}


function hide(id) {
    $(id).classList.add('hidden');
}


function toast(message) {
    $('toast').textContent = message;
    show('toast');

    clearTimeout(toast.timer);

    toast.timer = setTimeout(() => {
        hide('toast');
    }, 3000);
}


function msg(message) {
    $('game-message').textContent = message || '';
}


function log(message) {
    const li = document.createElement('li');

    li.textContent = message;

    $('game-log').prepend(li);

    show('log-panel');
}


function emitRoom(event, data = {}) {
    if (!roomCode) {
        return toast('尚未加入房間。');
    }

    socket.emit(event, {
        room_code: roomCode,
        ...data
    });
}


function setOptions(id, players, allowSelf = true, addNone = false) {
    const select = $(id);

    select.innerHTML = '';

    if (addNone) {
        const option = document.createElement('option');

        option.value = '';
        option.textContent = '不使用';

        select.appendChild(option);
    }


    function rolesForPreset(count) {
        const [wolves, gods, civilians] = rolePresets[count];

        return [
            ...Array(wolves).fill('狼人'),
            ...defaultGodRoles.slice(0, gods),
            ...Array(civilians).fill('平民')
        ];
    }


    function renderRoleSetup(roles, count) {
        const container = $('role-setup-fields');
        container.innerHTML = '';
        playerCount = Number(count) || playerCount;

        roles.forEach((role, index) => {
            const label = document.createElement('label');
            const select = document.createElement('select');
            const optionLabel = document.createElement('span');

            optionLabel.textContent = `玩家 ${index + 1} 身份`;
            select.dataset.roleIndex = index;
            select.setAttribute('aria-label', `玩家 ${index + 1} 身份`);

            roleChoices.forEach(choice => {
                const option = document.createElement('option');
                option.value = choice;
                option.textContent = choice;
                option.selected = choice === role;
                select.appendChild(option);
            });

            label.append(optionLabel, select);
            container.appendChild(label);
        });

        $('config-player-count').value = String(playerCount);
        $('player-count').textContent =
            `（${publicPlayers.length}/${playerCount}）`;
    }


    function selectedRoleSetup() {
        return Array.from(
            $('role-setup-fields').querySelectorAll('select')
        ).map(select => select.value);
    }


    function applyRoomConfig(data) {
        if (data.player_count) {
            playerCount = Number(data.player_count);
        }

        if (Array.isArray(data.role_setup) && data.role_setup.length) {
            renderRoleSetup(data.role_setup, playerCount);
        }

        if (typeof data.sheriff_enabled === 'boolean') {
            $('sheriff-enabled').checked = data.sheriff_enabled;
        }
    }


    function setSelectOptions(select, options, allowNone = false) {
        select.innerHTML = '';

        if (allowNone) {
            const none = document.createElement('option');
            none.value = '';
            none.textContent = '不使用';
            select.appendChild(none);
        }


        function renderRoleActionPrompt(data) {
            roleActionPrompt = data;
            if (data.role !== myRole) {
                return;
            }

            $('role-action-title').textContent = `${data.role}行動`;
            $('role-action-description').textContent = data.description || '';
            const container = $('role-action-fields');
            container.innerHTML = '';

            (data.fields || []).forEach(field => {
                const label = document.createElement('label');
                const select = document.createElement('select');
                label.textContent = field.label;
                select.dataset.actionField = field.name;

                (field.options || []).forEach(item => {
                    const option = document.createElement('option');
                    option.value = item.value;
                    option.textContent = item.label;
                    select.appendChild(option);
                });

                label.appendChild(select);
                container.appendChild(label);
            });

            if (data.known_wolves && data.known_wolves.length) {
                $('role-action-description').textContent +=
                    ` 其他狼人：${data.known_wolves.map(
                        player => `${player.number} 號 ${player.name}`
                    ).join('、')}`;
            }

            const mandatory = [
                '丘比特', '野孩子', '狼美人', '攝夢人', '石像鬼'
            ].includes(data.role);
            $('pass-role-action').classList.toggle('hidden', mandatory);
            $('submit-role-action').disabled = !!data.submitted;
            $('pass-role-action').disabled = !!data.submitted;
            show('role-action-area');
        }


        function renderDeathActionPrompt(data) {
            $('death-action-title').textContent =
                `${data.role}（${data.shooter_number} 號）死亡反擊`;
            setSelectOptions(
                $('death-action-target'),
                data.targets || []
            );
            show('death-action-area');
        }


        function renderHostResolutionPrompt(kind, options) {
            hostResolutionKind = kind;
            $('host-resolution-area').querySelector('h3').textContent =
                kind === 'sheriff_transfer'
                    ? '主持人：警長徽章傳遞'
                    : '主持人：血月使徒最後一擊';
            $('submit-sheriff-transfer').classList.toggle(
                'hidden',
                kind !== 'sheriff_transfer'
            );
            $('destroy-sheriff-badge').classList.toggle(
                'hidden',
                kind !== 'sheriff_transfer'
            );
            $('submit-blood-moon-kill').classList.toggle(
                'hidden',
                kind !== 'blood_moon_final'
            );
            setSelectOptions(
                $('host-target-select'),
                (options || []).map(item => ({
                    value: item.number || item.value,
                    label: item.label || `${item.number} 號｜${item.name}`
                }))
            );
            show('host-resolution-area');
        }


        function submitRoleAction(pass = false) {
            const data = { pass };

            $('role-action-fields')
                .querySelectorAll('select')
                .forEach(select => {
                    const value = select.value;
                    data[select.dataset.actionField] =
                        select.dataset.actionField.startsWith('target_number')
                            ? Number(value)
                            : value;
                });

            emitRoom('role_action', data);
        }

        (options || []).forEach(item => {
            const option = document.createElement('option');
            option.value = item.value;
            option.textContent = item.label;
            select.appendChild(option);
        });
    }

    players
        .filter(player => {
            return (
                player.alive !== false
                && (allowSelf || player.number !== myNumber)
            );
        })
        .forEach(player => {
            const option = document.createElement('option');

            option.value = player.number;
            option.textContent =
                `${player.number} 號｜${player.name}`;

            select.appendChild(option);
        });
}


// ============================================================
// 3. 玩家列表與狀態
// ============================================================

function updatePlayers(players) {
    publicPlayers = players || publicPlayers;

    $('player-count').textContent =
        `（${publicPlayers.length}/${isTestMode || isTestView ? 7 : playerCount}）`;

    $('player-list').innerHTML = '';

    publicPlayers.forEach(player => {
        const li = document.createElement('li');

        li.textContent =
            `${player.number} 號｜${player.name}`
            + (player.is_host ? ' 👑 房主' : '')
            + (player.is_sheriff ? ' ★ 警長' : '')
            + (player.silenced ? '｜禁言' : '')
            + (player.alive === false ? '（已出局）' : '');

        if (player.alive === false) {
            li.classList.add('dead');
        }

        $('player-list').appendChild(li);
    });

    $('players-status').innerHTML = '';

    const ul = document.createElement('ul');

    publicPlayers.forEach(player => {
        const li = document.createElement('li');

        li.textContent =
            `${player.number} 號｜${player.name}｜`
            + `${player.alive === false ? '已出局' : '存活'}`
            + (player.is_sheriff ? '｜警長' : '')
            + (player.silenced ? '｜禁言' : '')
            + (player.has_voted ? '｜已投票' : '');

        if (player.alive === false) {
            li.classList.add('dead');
        }

        ul.appendChild(li);
    });

    $('players-status').appendChild(ul);

    if (currentPhase === 'day_vote') {
        setOptions('vote-target', publicPlayers, true, false);
    }
}


function phaseName(phase) {
    const names = {
        lobby: '等待玩家加入',
        ready: '準備開始',
        night_actions: `夜晚｜${currentNightStage || '行動'}`,
        night_wolves: '夜晚｜狼人行動',
        night_witch: '夜晚｜女巫行動',
        night_seer: '夜晚｜預言家查驗',
        day_sheriff_candidates: '白天｜警長候選',
        day_sheriff_vote: '白天｜警長投票',
        day_discussion: '白天｜討論',
        day_vote: '白天｜投票',
        day_result: '白天｜結算',
        death_action: '死亡反擊',
        sheriff_transfer: '警長徽章傳遞',
        blood_moon_final: '血月使徒最後一晚',
        ended: '遊戲結束'
    };

    return names[phase] || phase;
}


// ============================================================
// 4. 遊戲階段管理
// ============================================================

function updatePhase(phase, message, nightStage = currentNightStage) {
    currentPhase = phase;
    currentNightStage = nightStage;

    $('phase-label').textContent = phaseName(phase);

    if (message) {
        msg(message);
    }

    [
        'werewolf-area',
        'witch-area',
        'seer-area',
        'vote-area',
        'role-action-area',
        'sheriff-area',
        'day-abilities-area',
        'death-action-area',
        'host-resolution-area',
        'host-controls'
    ].forEach(hide);

    // 正式房間的主持人，以及測試房間的主持人，
    // 都可以推進遊戲階段。
    if (
        isHost
        && !isTestView
        && !['lobby', 'ended'].includes(phase)
        && ![
            'death_action', 'sheriff_transfer', 'blood_moon_final'
        ].includes(phase)
    ) {
        show('host-controls');
    }

    if (phase === 'day_sheriff_candidates' || phase === 'day_sheriff_vote') {
        show('sheriff-area');
        $('sheriff-candidates-list').textContent = sheriffCandidates.length
            ? `候選人：${sheriffCandidates.map(item => `${item.number} 號 ${item.name}`).join('、')}`
            : '目前尚無候選人。';
        setSelectOptions(
            $('sheriff-vote-target'),
            sheriffCandidates.map(item => ({
                value: item.number,
                label: `${item.number} 號｜${item.name}`
            }))
        );
        $('toggle-sheriff-candidate').classList.toggle(
            'hidden',
            phase !== 'day_sheriff_candidates'
        );
        $('sheriff-vote-target').classList.toggle(
            'hidden',
            phase !== 'day_sheriff_vote'
        );
        $('submit-sheriff-vote').classList.toggle(
            'hidden',
            phase !== 'day_sheriff_vote'
        );
        const me = publicPlayers.find(player => player.number === myNumber);
        const canNominate = !!me && me.alive !== false;
        const canVoteSheriff =
            !!me && me.alive !== false && me.can_vote !== false;
        $('toggle-sheriff-candidate').classList.toggle(
            'hidden',
            phase !== 'day_sheriff_candidates' || !canNominate
        );
        $('sheriff-vote-target').classList.toggle(
            'hidden',
            phase !== 'day_sheriff_vote' || !canVoteSheriff
        );
        $('submit-sheriff-vote').classList.toggle(
            'hidden',
            phase !== 'day_sheriff_vote' || !canVoteSheriff
        );
        $('submit-sheriff-vote').disabled = sheriffVoted;
    }

    const daytimePhases = [
        'day_sheriff_candidates', 'day_sheriff_vote',
        'day_discussion', 'day_vote'
    ];
    const wolfRoles = [
        '狼人', '狼王', '隱狼', '白狼王', '狼美人',
        '惡靈騎士', '石像鬼', '血月使徒'
    ];
    if (
        daytimePhases.includes(phase)
        && (myRole === '騎士' || wolfRoles.includes(myRole))
    ) {
        show('day-abilities-area');
        setOptions('day-ability-target', publicPlayers, false, false);
        setOptions('explosion-target', publicPlayers, false, false);
        $('submit-knight-duel').classList.toggle(
            'hidden',
            myRole !== '騎士'
        );
        $('explosion-target').classList.toggle(
            'hidden',
            myRole !== '白狼王'
        );
        $('submit-wolf-explode').classList.toggle(
            'hidden',
            !wolfRoles.includes(myRole)
            || ['隱狼', '惡靈騎士', '狼美人', '石像鬼'].includes(myRole)
        );
    }

    // 狼人階段
    if (
        wolfRoles.includes(myRole)
        && (
            phase === 'night_wolves'
            || (phase === 'night_actions' && nightStage === '狼人')
        )
    ) {
        show('werewolf-area');
        emitRoom('get_werewolf_targets');
    }

    // 女巫階段
    if (
        phase === 'night_witch'
        && myRole === '女巫'
        && !witchSubmitted
    ) {
        show('witch-area');
    }

    if (phase === 'night_actions' && roleActionPrompt) {
        renderRoleActionPrompt(roleActionPrompt);
    }

    // 預言家階段
    if (
        phase === 'night_seer'
        && myRole === '預言家'
        && !seerSubmitted
    ) {
        show('seer-area');

        setOptions(
            'seer-target',
            publicPlayers,
            false,
            false
        );
    }

    // 投票階段
    if (
        phase === 'day_vote'
        && myNumber !== null
        && publicPlayers.some(player => {
            return (
                player.number === myNumber
                && player.alive !== false
                && player.can_vote !== false
            );
        })
        && !voted
    ) {
        show('vote-area');

        setOptions(
            'vote-target',
            publicPlayers,
            true,
            false
        );
    }

    const labels = {
        ready: '開始第一晚',
        night_wolves: '完成狼人階段',
        night_witch: '進入預言家階段',
        night_seer: '結算夜晚',
        day_discussion: '開始投票',
        day_vote: '結算投票',
        day_result: '開始下一晚',
        day_sheriff_candidates: '結束候選登記',
        day_sheriff_vote: '結算警長選舉'
    };

    $('advance-phase').textContent =
        labels[phase] || '下一階段';

    if (phase === 'ended') {
        hide('host-controls');
    }
}


// ============================================================
// 5. 正式房間管理
// ============================================================

function createRoom(mode) {
    const name = $('nickname').value.trim();

    if (!name) {
        return toast('請先輸入暱稱。');
    }

    hostMode = mode;

    socket.emit('create_room', {
        name,
        host_mode: mode,
        ...roomRecoveryPayload()
    });
}


function joinRoom() {
    const name = $('nickname').value.trim();

    const code = $('room-code-input')
        .value
        .trim()
        .toUpperCase();

    if (!name || !code) {
        return toast('請輸入暱稱和房間代碼。');
    }

    socket.emit('join_room', {
        player_name: name,
        room_code: code,
        ...roomRecoveryPayload()
    });
}


function roomRecoveryPayload() {
    const recovery = readFormalRecovery();
    return recovery
        ? {
            host_token: recovery.host_token,
            player_token: recovery.player_token
        }
        : {};
}


function enterRoom(data) {
    roomCode = data.room_code;

    myNumber = data.player_number ?? myNumber;

    isHost = !!data.is_host || isHost;

    hostMode = data.host_mode || hostMode;
    applyRoomConfig(data);

    $('room-code').textContent = roomCode;

    $('room-meta').textContent =
        hostMode === 'moderator'
            ? '主持人模式（主持人不占玩家名額）'
            : '房主參與模式（房主算一名玩家）';

    $('return-home-room').textContent =
        data.phase === 'lobby'
            ? '離開大廳並返回首頁'
            : '返回首頁（保留本局席位）';
    if (isTestMode) {
        hide('return-home-room');
    } else {
        show('return-home-room');
    }
    hide('return-home-game');

    hide('lobby-panel');
    show('room-panel');

    updatePlayers(data.players || []);

    if (isHost && data.phase === 'lobby' && !data.test_mode) {
        show('start-game');
        show('game-config');
        $('start-game').textContent =
            `開始遊戲（需 ${playerCount} 名玩家）`;
    } else {
        hide('start-game');
        hide('game-config');
    }

    $('lobby-hint').textContent =
        isHost
            ? `你是房主／主持人；玩家滿 ${playerCount} 人後可開始。`
            : `等待房主開始；必須剛好 ${playerCount} 名玩家。`;
    $('start-game').textContent =
        `開始遊戲（需 ${playerCount} 名玩家）`;
}


function reconnectFormalRoom() {
    const recovery = readFormalRecovery();
    if (!recovery || !recovery.room_code) {
        updateReconnectOption();
        return toast('沒有可重連的正式房間。');
    }

    recovery.returned_home = false;
    localStorage.setItem(
        formalRecoveryStorageKey,
        JSON.stringify(recovery)
    );
    socket.emit('formal_reconnect', recovery);
}


function showHomeAfterLeaving(data) {
    if (data.preserved) {
        const recovery = readFormalRecovery();
        if (recovery) {
            recovery.returned_home = true;
            localStorage.setItem(
                formalRecoveryStorageKey,
                JSON.stringify(recovery)
            );
        }
    } else {
        localStorage.removeItem(formalRecoveryStorageKey);
    }

    roomCode = '';
    myNumber = null;
    myRole = null;
    isHost = false;
    hostMode = 'player';
    currentPhase = 'lobby';
    currentNightStage = null;
    publicPlayers = [];
    isTestMode = false;
    isTestView = false;
    testPlayerViews = [];
    testSelectedNumber = null;

    hide('room-panel');
    hide('game-panel');
    hide('test-control-panel');
    hide('log-panel');
    hide('return-home-room');
    hide('return-home-game');
    show('lobby-panel');
    updateReconnectOption();
    toast(data.message || (
        data.preserved
            ? '已返回首頁；本局席位保留，可從首頁重連原房。'
            : '已離開大廳，玩家席位已釋出。'
    ));
}


// ============================================================
// 6. 測試模式：建立與控制
// ============================================================

function createTestRoom() {
    const name = $('nickname').value.trim();

    if (!name) {
        return toast('請先輸入主持人暱稱。');
    }

    socket.emit('create_test_room', {
        name,
        ...roomRecoveryPayload()
    });
}


function selectTestPlayer() {
    const number = Number($('test-player-select').value);

    if (!number) {
        return toast('請先選擇一名玩家。');
    }

    emitRoom('test_set_control', {
        player_number: number
    });
}


function renderTestPlayers(players) {
    const select = $('test-player-select');
    const list = $('test-player-list');

    const previousValue = select.value;

    select.innerHTML = '';
    list.innerHTML = '';

    players.forEach(player => {
        // 主持人選擇玩家
        const option = document.createElement('option');

        option.value = player.number;

        option.textContent =
            `${player.number} 號｜${player.name}｜${player.role}`;

        select.appendChild(option);

        // 測試玩家狀態列表
        const li = document.createElement('li');

        li.textContent =
            `${player.number} 號｜${player.name}`
            + `｜${player.role || '尚未分配'}`
            + `｜${player.alive ? '存活' : '已出局'}`
            + (player.has_voted ? '｜已投票' : '');

        if (player.alive === false) {
            li.classList.add('dead');
        }

        list.appendChild(li);
    });

    if (
        previousValue
        && [...select.options].some(option => {
            return option.value === previousValue;
        })
    ) {
        select.value = previousValue;
    }
}


function openTestPlayer(number) {
    const player = testPlayerViews.find(item => {
        return item.number === number;
    });

    if (!player) {
        return toast('找不到玩家視窗網址。');
    }

    window.open(
        player.url,
        `werewolf-test-player-${number}`
    );
}


function openAllTestPlayers() {
    if (testPlayerViews.length !== 7) {
        return toast('測試玩家視窗資料尚未準備完成。');
    }

    // 這個函式由按鈕直接觸發，逐一開啟七個視窗。
    testPlayerViews.forEach(player => {
        window.open(
            player.url,
            `werewolf-test-player-${player.number}`
        );
    });
}


function resetTestGame() {
    const confirmed = window.confirm(
        '確定要重置測試遊戲嗎？角色與所有行動紀錄都會重新設定。'
    );

    if (!confirmed) {
        return;
    }

    emitRoom('test_reset');
}


// ============================================================
// 7. 測試玩家視窗狀態
// ============================================================

function applyTestPlayerState(data) {
    if (!isTestView || !data.my_player) {
        return;
    }

    const player = data.my_player;

    myNumber = player.number;
    myRole = player.role;

    updatePlayers(data.players || []);

    $('my-role').textContent = myRole || '尚未分配';

    $('my-number').textContent =
        `你的編號：${myNumber}`;

    show('role-card');

    // 女巫專屬資訊
    if (myRole === '女巫') {
        if (data.wolf_target) {
            $('wolf-victim-info').textContent =
                `狼人襲擊目標：${data.wolf_target.number} 號｜`
                + data.wolf_target.name;
        } else {
            $('wolf-victim-info').textContent =
                '沒有有效的狼人襲擊目標。';
        }

        $('potion-status').textContent =
            `解藥：${data.antidote_available ? '可用' : '已用完'}；`
            + `毒藥：${data.poison_available ? '可用' : '已用完'}`;

        $('use-antidote').disabled =
            !data.antidote_available || !data.wolf_target;

        setOptions(
            'poison-target',
            publicPlayers,
            true,
            true
        );
    }

    // 預言家專屬資訊
    if (myRole === '預言家') {
        setOptions(
            'seer-target',
            publicPlayers,
            false,
            false
        );
    }

    if (data.night_number) {
        $('night-label').textContent =
            `第 ${data.night_number} 夜`;
    }

    updatePhase(data.phase);

    if (player.alive === false) {
        msg('你已經出局，無法繼續執行遊戲行動。');
    }
}


// ============================================================
// 8. 測試模式：主持人狀態
// ============================================================

function applyTestHostState(data) {
    if (!isHost || !isTestMode || isTestView) {
        return;
    }

    renderTestPlayers(data.players || []);

    updatePlayers(data.players || []);

    if (data.night_number !== undefined) {
        $('night-label').textContent =
            data.night_number > 0
                ? `第 ${data.night_number} 夜`
                : '';
    }

    // 顯示狼人共同選擇狀態。
    if (data.night_actions) {
        const wolfTargets =
            data.night_actions.wolf_targets || {};

        const selectedCount =
            Object.keys(wolfTargets).length;

        const wolfCount = data.players.filter(player => {
            return player.role === '狼人' && player.alive;
        }).length;

        if (currentPhase === 'night_wolves') {
            $('wolf-status').textContent =
                `已選擇 ${selectedCount}/${wolfCount} 名狼人。`;
        }
    }
    // 如果主持人目前正在控制某名玩家，
    // 更新該玩家的專屬操作資訊。
    if (testSelectedNumber !== null) {
        const selectedPlayer = data.players.find(player => {
            return player.number === testSelectedNumber;
        });

        if (selectedPlayer) {
            applyTestControl({
                player_number: selectedPlayer.number,
                player_name: selectedPlayer.name,
                role: selectedPlayer.role
            });
        }
    }
}


// ============================================================
// 9. 測試模式：主持人切換玩家
// ============================================================


function applyTestControl(data) {
    testSelectedNumber = data.player_number;

myNumber = data.player_number;
myRole = data.role;
witchSubmitted = false;
seerSubmitted = false;

// 根據目前控制的玩家，重新判斷投票狀態。
const selectedPlayer = publicPlayers.find(player => {
    return player.number === myNumber;
});

voted = selectedPlayer
    ? selectedPlayer.has_voted === true
    : false;

    $('test-player-select').value =
        String(data.player_number);

    $('test-control-status').textContent =
        `目前控制：${data.player_number} 號｜`
        + `${data.player_name}｜${data.role}`;

    $('my-role').textContent = data.role;

    $('my-number').textContent =
        `目前控制的玩家編號：${data.player_number}`;

    show('role-card');

    // 依照目前遊戲階段顯示角色操作區。
    updatePhase(currentPhase);

    const testState = window.latestTestState;

    // --------------------------------------------------------
    // 女巫：載入毒藥目標、狼人襲擊目標與藥水狀態
    // --------------------------------------------------------

    if (data.role === '女巫') {
        setOptions(
            'poison-target',
            publicPlayers,
            true,
            true
        );

        const wolfTargetNumber =
            testState?.night_actions?.wolf_target;

        const wolfTarget = publicPlayers.find(player => {
            return player.number === wolfTargetNumber;
        });

        $('wolf-victim-info').textContent =
            wolfTarget
                ? `狼人襲擊目標：${wolfTarget.number} 號｜${wolfTarget.name}`
                : '目前尚無狼人襲擊目標。';

        const potions = testState?.potions || {
            antidote: true,
            poison: true
        };

        $('potion-status').textContent =
            `解藥：${potions.antidote ? '可用' : '已用完'}；`
            + `毒藥：${potions.poison ? '可用' : '已用完'}`;

        $('use-antidote').disabled =
            !potions.antidote || !wolfTarget;

        $('use-antidote').checked = false;

        $('poison-target').disabled =
            !potions.poison;

        show('witch-area');
    }

    // --------------------------------------------------------
    // 預言家：載入可以查驗的玩家
    // --------------------------------------------------------

    if (data.role === '預言家') {
        setOptions(
            'seer-target',
            publicPlayers,
            false,
            false
        );

        show('seer-area');
    }
}



// ============================================================
// 10. 正式房間與測試房間按鈕
// ============================================================

$('create-player-room').onclick = () => {
    createRoom('player');
};

$('create-moderator-room').onclick = () => {
    createRoom('moderator');
};

$('join-room').onclick = joinRoom;
$('reconnect-room').onclick = reconnectFormalRoom;
$('return-home-room').onclick = () => {
    if (!roomCode || isTestMode) {
        return;
    }
    socket.emit('leave_room', { room_code: roomCode });
};
$('return-home-game').onclick = () => {
    if (!roomCode || isTestMode) {
        return;
    }
    socket.emit('leave_room', { room_code: roomCode });
};

const createTestRoomButton = $('create-test-room');
if (createTestRoomButton) {
    createTestRoomButton.onclick = createTestRoom;
}

$('start-game').onclick = () => {
    emitRoom('start_game');
};

$('config-player-count').onchange = event => {
    const count = Number(event.target.value);
    renderRoleSetup(rolesForPreset(count), count);
    $('lobby-hint').textContent =
        `已載入 ${count} 人預設陣容；調整後請儲存設定。`;
};

$('save-game-config').onclick = () => {
    emitRoom('update_game_config', {
        player_count: playerCount,
        role_setup: selectedRoleSetup(),
        sheriff_enabled: $('sheriff-enabled').checked
    });
};

$('advance-phase').onclick = () => {
    emitRoom('advance_phase');
};

$('toggle-sheriff-candidate').onclick = () => {
    const isCandidate = sheriffCandidates.some(
        candidate => candidate.number === myNumber
    );
    emitRoom('sheriff_candidate', { candidate: !isCandidate });
};

$('submit-sheriff-vote').onclick = () => {
    const candidate = $('sheriff-vote-target').value;
    if (!candidate) {
        return toast('目前沒有可投票的警長候選人。');
    }
    emitRoom('sheriff_vote', { candidate_seat: Number(candidate) });
};

$('submit-knight-duel').onclick = () => {
    const target = $('day-ability-target').value;
    if (!target) {
        return toast('請選擇決鬥目標。');
    }
    emitRoom('knight_duel', { target_number: Number(target) });
};

$('submit-wolf-explode').onclick = () => {
    const target = $('explosion-target').value;
    if (myRole === '白狼王' && !target) {
        return toast('白狼王自爆時必須選擇擊殺目標。');
    }
    emitRoom('wolf_explode', {
        target_number: target ? Number(target) : null
    });
};

$('submit-role-action').onclick = () => submitRoleAction(false);
$('pass-role-action').onclick = () => submitRoleAction(true);

$('submit-death-action').onclick = () => {
    const target = $('death-action-target').value;
    if (!target) {
        return toast('請選擇反擊目標。');
    }
    emitRoom('death_action', { target_number: Number(target) });
};

$('submit-sheriff-transfer').onclick = () => {
    const number = $('host-target-select').value;
    if (!number) {
        return toast('請選擇警長繼任者。');
    }
    emitRoom('sheriff_transfer', { player_number: Number(number) });
};

$('destroy-sheriff-badge').onclick = () => {
    emitRoom('sheriff_transfer', { player_number: null });
};

$('submit-blood-moon-kill').onclick = () => {
    const number = $('host-target-select').value;
    if (!number) {
        return toast('請選擇最後一擊的目標。');
    }
    emitRoom('blood_moon_final_kill', {
        target_number: Number(number)
    });
};

$('test-select-player').onclick = selectTestPlayer;

$('test-open-all').onclick = openAllTestPlayers;

$('test-open-selected').onclick = () => {
    const number = Number($('test-player-select').value);

    if (!number) {
        return toast('請先選擇一名玩家。');
    }

    openTestPlayer(number);
};

$('test-reset').onclick = resetTestGame;


// ============================================================
// 11. 房間代碼複製
// ============================================================

$('copy-room-code').onclick = async () => {
    try {
        await navigator.clipboard.writeText(roomCode);

        toast('已複製房間代碼。');
    } catch {
        toast(`房間代碼：${roomCode}`);
    }
};


// ============================================================
// 12. 玩家行動按鈕
// ============================================================

// 狼人襲擊
$('submit-wolf-target').onclick = () => {
    const target = $('wolf-target').value;

    if (!target) {
        return toast('請選擇目標。');
    }

    emitRoom('werewolf_action', {
        target_number: Number(target)
    });
};


// 女巫行動
$('submit-witch-action').onclick = () => {
    const antidote = $('use-antidote').checked;
    const poison = $('poison-target').value;

    if (antidote && poison !== '') {
        return toast('每晚最多使用一瓶藥，請只選解藥或毒藥。');
    }

    emitRoom('witch_action', {
        use_antidote: antidote,
        poison_target_number:
            poison === '' ? null : Number(poison)
    });
};


// 預言家查驗
$('submit-seer-action').onclick = () => {
    const target = $('seer-target').value;

    if (!target) {
        return toast('請選擇查驗對象。');
    }

    emitRoom('seer_action', {
        target_number: Number(target)
    });
};


// 玩家投票
$('submit-vote').onclick = () => {
    const target = $('vote-target').value;

    if (!target) {
        return toast('請選擇投票對象。');
    }

    emitRoom('cast_vote', {
        target_number: Number(target)
    });
};


// ============================================================
// 13. Socket.IO：錯誤訊息
// ============================================================

socket.on('error_message', data => {
    toast(data.message || '發生錯誤。');
});


// ============================================================
// 14. Socket.IO：房間建立與加入
// ============================================================

socket.on('room_created', data => {
    isTestMode = !!data.test_mode;
    isTestView = false;
    isHost = true;
    hostMode = data.host_mode;

    saveFormalRecovery(data);

    enterRoom(data);
});


socket.on('join_success', data => {
    isTestMode = false;
    isTestView = false;
    isHost = false;
    hostMode = data.host_mode || 'player';

    saveFormalRecovery(data);

    enterRoom(data);

    toast(`已加入房間，玩家編號 ${myNumber}。`);
});

socket.on('room_config_saved', data => {
    applyRoomConfig(data);
    $('lobby-hint').textContent =
        `設定已儲存：${playerCount} 人，角色陣容共 ${data.role_setup.length} 張。`;
    toast('遊戲設定已儲存。');
});

socket.on('game_config_update', data => {
    applyRoomConfig(data);
    $('lobby-hint').textContent =
        `等待房主開始；必須剛好 ${playerCount} 名玩家。`;
});


socket.on('reconnect_success', data => {
    isTestMode = false;
    const recovery = readFormalRecovery();
    if (recovery) {
        recovery.returned_home = false;
        localStorage.setItem(
            formalRecoveryStorageKey,
            JSON.stringify(recovery)
        );
    }
    roomCode = data.room_code;
    myNumber = data.player_number ?? null;
    myRole = data.role || null;
    isHost = !!data.is_host;
    hostMode = data.host_mode || 'player';
    witchSubmitted = !!data.witch_submitted;
    seerSubmitted = !!data.seer_submitted;
    voted = !!data.has_voted;
    sheriffVoted = !!data.sheriff_voted;
    applyRoomConfig(data);
    currentNightStage = data.night_stage || null;

    enterRoom({
        room_code: data.room_code,
        player_number: data.player_number,
        is_host: data.is_host,
        host_mode: data.host_mode,
        players: data.players,
        phase: data.phase,
        player_count: data.player_count,
        role_setup: data.role_setup,
        sheriff_enabled: data.sheriff_enabled
    });

    if (!data.started) {
        hide('return-home-game');
        toast('已重新連線至房間。');
        return;
    }

    hide('return-home-room');
    if (isTestMode) {
        hide('return-home-game');
    } else {
        show('return-home-game');
    }
    show('game-panel');
    show('log-panel');
    hide('start-game');

    if (myRole) {
        show('role-card');
        $('my-role').textContent = myRole;
        $('my-number').textContent = `你的編號：${myNumber}`;
    } else {
        hide('role-card');
        msg('你是主持人，負責控制遊戲階段。');
    }

    $('night-label').textContent = `第 ${data.night_number} 夜`;
    updatePhase(data.phase);
    toast('已重新連線，遊戲狀態已恢復。');
});


socket.on('reconnect_failed', data => {
    localStorage.removeItem(formalRecoveryStorageKey);
    updateReconnectOption();
    toast(data.message || '無法恢復房間，請重新加入。');
});

socket.on('returned_home', showHomeAfterLeaving);

socket.on('room_closed', data => {
    showHomeAfterLeaving({
        preserved: false,
        message: data.message || '房間已關閉。'
    });
});

socket.on('lobby_host_changed', data => {
    isHost = true;
    hostMode = data.host_mode || hostMode;
    enterRoom(data);
    toast('原房主已離開，你已接任房主。');
});


socket.on('player_list_update', data => {
    updatePlayers(data.players);
});


// ============================================================
// 15. Socket.IO：一般房間狀態
// ============================================================

socket.on('state_update', data => {
    updatePlayers(data.players);
    applyRoomConfig(data);
    sheriffCandidates = data.sheriff_candidates || sheriffCandidates;
    if (currentPhase === 'day_sheriff_vote') {
        const me = publicPlayers.find(player => player.number === myNumber);
        sheriffVoted = !!(me && me.has_voted);
        $('submit-sheriff-vote').disabled = sheriffVoted;
    }

    if (
        data.phase
        && (
            data.phase !== currentPhase
            || (data.night_stage || null) !== currentNightStage
        )
    ) {
        updatePhase(data.phase, null, data.night_stage || null);
    }

    if (data.night_number) {
        $('night-label').textContent =
            `第 ${data.night_number} 夜`;
    }
});


// ============================================================
// 16. Socket.IO：正式遊戲開始
// ============================================================

socket.on('game_started', data => {
    myRole = data.role || null;

    isHost = isHost || !!data.is_host;

    hostMode = data.host_mode || hostMode;

    myNumber = data.player_number ?? myNumber;
    hide('game-config');
    playerCount = publicPlayers.length || playerCount;

    updatePlayers(data.players || publicPlayers);

    hide('start-game');
    hide('return-home-room');
    if (isTestMode) {
        hide('return-home-game');
    } else {
        show('return-home-game');
    }

    show('game-panel');
    show('log-panel');

    if (myRole) {
        show('role-card');

        $('my-role').textContent = myRole;

        $('my-number').textContent =
            `你的編號：${myNumber}`;
    } else {
        hide('role-card');

        msg('你是主持人，負責控制遊戲階段。');
    }

    updatePhase(
        data.phase || 'ready',
        '身份已分配，等待房主開始第一晚。'
    );
});


// ============================================================
// 17. Socket.IO：測試房間建立
// ============================================================

socket.on('test_room_created', data => {
    isTestMode = true;
    isTestView = false;
    isHost = true;

    localStorage.removeItem(formalRecoveryStorageKey);

    roomCode = data.room_code;

    testPlayerViews = data.players || [];

    hide('lobby-panel');

    show('room-panel');
    show('game-panel');
    show('test-control-panel');

    $('room-code').textContent = roomCode;

    $('room-meta').textContent =
        '測試模式（七名虛擬玩家）';

    $('lobby-hint').textContent =
        '測試房間已建立，可以開始控制玩家。';

    msg(data.message);

    hide('start-game');

    updatePhase('ready');

    toast('測試房間建立成功。');
});


// ============================================================
// 18. Socket.IO：測試玩家切換
// ============================================================

socket.on('test_control_changed', data => {
    applyTestControl(data);
});


// ============================================================
// 19. Socket.IO：測試狀態同步
// ============================================================

socket.on('test_state_update', data => {
    window.latestTestState = data;

    // 主持人取得完整玩家資料。
    if (isHost && !isTestView) {
        applyTestHostState(data);
        return;
    }

    // 玩家視窗只取得自己的角色資訊。
    if (isTestView) {
        applyTestPlayerState(data);
    }
});


// ============================================================
// 20. Socket.IO：測試玩家視窗登入成功
// ============================================================

socket.on('test_view_ready', data => {
    isTestMode = true;
    isTestView = true;

    roomCode = data.room_code;

    myNumber = data.player_number;
    myRole = data.role;

    isHost = false;

    hide('lobby-panel');
    hide('room-panel');
    hide('test-control-panel');
    hide('return-home-room');
    hide('return-home-game');

    show('game-panel');
    show('log-panel');

    $('room-code').textContent = roomCode;

    $('phase-label').textContent =
        phaseName(data.phase);

    $('my-role').textContent = myRole;

    $('my-number').textContent =
        `你的編號：${myNumber}`;

    show('role-card');

    updatePhase(
        data.phase,
        `已登入測試玩家 ${myNumber} 號。`
    );

    toast(`已登入：${myNumber} 號玩家。`);
});


// ============================================================
// 21. Socket.IO：測試遊戲重置
// ============================================================

socket.on('test_game_reset', data => {

    // 重置所有角色行動狀態
    witchSubmitted = false;
    seerSubmitted = false;
    voted = false;

    // 清除目前控制的玩家
    myRole = null;
    myNumber = null;
    testSelectedNumber = null;

    // 清除舊的測試狀態
    window.latestTestState = null;

    // 清除角色操作區域
    [
        'werewolf-area',
        'witch-area',
        'seer-area',
        'vote-area'
    ].forEach(hide);

    // 隱藏角色資訊
    hide('role-card');

    // 清除舊的操作資訊
    $('wolf-status').textContent = '';
    $('wolf-victim-info').textContent = '';
    $('potion-status').textContent = '';
    $('vote-progress').textContent = '';

    // 更新遊戲階段
    updatePhase(
        data.phase || 'ready',
        data.message || '測試遊戲已重置。'
    );

    // 更新主持人提示
    $('test-control-status').textContent =
        '請重新選擇要控制的玩家。';

    // 清除遊戲紀錄
    $('game-log').innerHTML = '';

    toast('測試遊戲已重置。');
});


// ============================================================
// 22. Socket.IO：遊戲階段
// ============================================================

socket.on('phase_update', data => {
    updatePhase(data.phase, data.message, data.night_stage || null);

    log(data.message || phaseName(data.phase));
});


socket.on('night_started', data => {
    witchSubmitted = false;
    seerSubmitted = false;
    voted = false;
    roleActionPrompt = null;
    hide('role-action-area');

    if (data.night_number) {
        $('night-label').textContent =
            `第 ${data.night_number} 夜`;
    }

    updatePhase(
        isTestMode ? 'night_wolves' : 'night_actions',
        `第 ${data.night_number || 1} 夜開始。`,
        null
    );

    if (myRole === '狼人') {
        msg('狼人請選擇襲擊目標，所有存活狼人必須選擇同一人。');
    } else {
        msg('夜晚開始，請等待角色行動。');
    }
});


// ============================================================
// 23. Socket.IO：狼人行動
// ============================================================

socket.on('werewolf_targets', data => {
    show('werewolf-area');
    setOptions(
        'wolf-target',
        (data.targets || []).map(player => ({
            ...player,
            alive: true
        })),
        true,
        false
    );

    if (data.current_target != null) {
        $('wolf-target').value =
            String(data.current_target);
    }
});


socket.on('werewolf_action_success', data => {
    toast(data.message);
});


socket.on('werewolf_action_update', data => {
    $('wolf-status').textContent =
        `${data.status}（${data.selected_count}/${data.total_werewolves}）`;

    const list = $('wolf-choice-list');
    list.replaceChildren();
    (data.choices || []).forEach(choice => {
        const item = document.createElement('li');
        let selection;
        if (!choice.can_select) {
            selection = '不參與本階段襲擊';
        } else if (choice.target_number == null) {
            selection = '尚未選擇目標';
        } else {
            selection = (
                `已選擇 ${choice.target_number} 號`
                + (choice.target_name ? `（${choice.target_name}）` : '')
            );
        }
        item.textContent =
            `${choice.player_number} 號 ${choice.player_name}：${selection}`;
        list.appendChild(item);
    });

    if (myRole === '狼人' || hostMode === 'moderator') {
        msg(
            data.status
            + (
                data.same_target
                    ? `；共同目標：${data.agreed_target_number} 號`
                    : ''
            )
        );
    }
});

socket.on('role_stage_progress', data => {
    if (isHost) {
        msg(
            `${data.stage}階段進度：`
            + `${data.completed}/${data.total} 人已完成。`
        );
    }
});

socket.on('sheriff_vote_progress', data => {
    if (isHost) {
        $('vote-progress').textContent =
            `警長投票：${data.voted}/${data.total} 人已投票。`;
    }
});


// ============================================================
// 24. Socket.IO：女巫行動
// ============================================================

socket.on('witch_started', data => {
    updatePhase(
        isTestMode ? 'night_witch' : 'night_actions',
        '女巫階段。',
        isTestMode ? null : '女巫'
    );

    if (data.role === '女巫' && !data.is_moderator) {
        witchSubmitted = !!data.submitted;

        $('wolf-victim-info').textContent =
            data.wolf_target
                ? `狼人襲擊目標：${data.wolf_target.number} 號｜${data.wolf_target.name}`
                : '沒有有效的狼人襲擊目標。';

        $('potion-status').textContent =
            `解藥：${data.antidote_available ? '可用' : '已用完'}；`
            + `毒藥：${data.poison_available ? '可用' : '已用完'}`;

        $('use-antidote').disabled =
            !data.antidote_available || !data.wolf_target;

        $('use-antidote').checked = false;

        setOptions(
            'poison-target',
            publicPlayers,
            true,
            true
        );

        if (witchSubmitted) {
            hide('witch-area');
        } else {
            show('witch-area');
        }
    }
});


socket.on('witch_action_success', data => {
    witchSubmitted = true;

    hide('witch-area');

    msg(data.message);

    toast(data.message);
});


socket.on('witch_action_update', data => {
    if (isHost) {
        msg(data.message || '女巫已完成行動。');
    }
});


// ============================================================
// 25. Socket.IO：預言家行動
// ============================================================

socket.on('seer_started', data => {
    updatePhase(
        isTestMode ? 'night_seer' : 'night_actions',
        '預言家階段。',
        isTestMode ? null : '預言家'
    );

    if (data.role === '預言家' && !data.is_moderator) {
        seerSubmitted = !!data.submitted;

        setOptions(
            'seer-target',
            publicPlayers,
            false,
            false
        );

        if (seerSubmitted) {
            hide('seer-area');
        } else {
            show('seer-area');
        }
    }
});



socket.on('seer_action_result', data => {
    seerSubmitted = true;

    hide('seer-area');

    const resultMessage =
        `查驗結果：${data.target_number} 號玩家 `
        + `${data.target_name} 是${data.result}。`;

    // 在遊戲主畫面顯示結果。
    msg(resultMessage);

    // 加入遊戲紀錄。
    log(resultMessage);

    // 額外顯示提示。
    toast(resultMessage);
});



socket.on('seer_action_update', data => {
    if (isHost) {
        msg(data.message || '預言家已完成查驗。');
    }
});


socket.on('role_action_prompt', data => {
    if (
        data.role === '隱狼'
        && data.known_wolves
        && data.known_wolves.length
    ) {
        roleActionPrompt = null;
        hide('role-action-area');
        const names = data.known_wolves.map(
            player => `${player.number} 號 ${player.name}`
        ).join('、');
        const message = `第一晚你得知其他狼人：${names}。`;
        msg(message);
        log(message);
        return;
    }
    renderRoleActionPrompt(data);
});


socket.on('role_action_success', data => {
    roleActionPrompt = null;
    hide('role-action-area');
    msg(data.message || '角色行動已提交。');
    toast(data.message || '角色行動已提交。');
    if (data.targets) {
        log(
            `占卜師綁定：${data.targets.map(
                player => `${player.number} 號 ${player.name}`
            ).join('、')}`
        );
    }
});


socket.on('player_number_update', data => {
    myNumber = Number(data.number);
    $('my-number').textContent = `你的編號：${myNumber}`;
    updatePlayers(publicPlayers);
});


socket.on('role_changed', data => {
    myRole = data.role;
    $('my-role').textContent = myRole;
    if (data.message) {
        msg(data.message);
        toast(data.message);
        log(data.message);
    }
});


socket.on('role_revealed', data => {
    const message = data.message
        || `${data.number} 號玩家翻開身份：${data.role}`;
    msg(message);
    log(message);
});


socket.on('roles_revealed', data => {
    const message = (data.players || []).map(
        player => `${player.number} 號 ${player.name} 是${player.role}`
    ).join('；');
    msg(`騎士決鬥揭露身份：${message}`);
    log(`騎士決鬥揭露身份：${message}`);
});


socket.on('role_effect', data => {
    msg(data.message);
    log(data.message);
});

socket.on('gravekeeper_result', data => {
    const message = (
        `守墓人得知：${data.number} 號玩家屬於${data.faction}。`
    );
    msg(message);
    log(message);
    toast(message);
});


socket.on('sheriff_candidates_update', data => {
    sheriffCandidates = data || [];
    if (currentPhase === 'day_sheriff_candidates'
        || currentPhase === 'day_sheriff_vote') {
        updatePhase(currentPhase, null, null);
    }
});


socket.on('sheriff_vote_success', data => {
    sheriffVoted = true;
    $('submit-sheriff-vote').disabled = true;
    toast(data.message);
});


socket.on('sheriff_election_result', data => {
    sheriffCandidates = [];
    updatePlayers(data.players || publicPlayers);
    msg(data.message);
    log(data.message);
});


socket.on('death_action_prompt', data => {
    renderDeathActionPrompt(data);
});


socket.on('host_death_action_prompt', data => {
    renderDeathActionPrompt(data);
});


socket.on('death_action_result', data => {
    hide('death-action-area');
    updatePlayers(data.players || publicPlayers);
    msg(data.message);
    log(data.message);
});


socket.on('sheriff_transfer_prompt', data => {
    renderHostResolutionPrompt('sheriff_transfer', data.players);
});


socket.on('blood_moon_final_prompt', data => {
    renderHostResolutionPrompt('blood_moon_final', data.targets);
});


socket.on('sheriff_transfer_result', data => {
    hide('host-resolution-area');
    updatePlayers(data.players || publicPlayers);
    msg(data.message);
    log(data.message);
});


// ============================================================
// 26. Socket.IO：夜晚結算
// ============================================================

socket.on('night_result', data => {
    updatePlayers(data.players || publicPlayers);

    msg(data.message);

    log(data.message);
});


// ============================================================
// 27. Socket.IO：投票
// ============================================================

socket.on('vote_started', data => {
    voted = false;

    updatePlayers(data.players || publicPlayers);

    updatePhase(
        'day_vote',
        '開始投票，請選擇一名存活玩家。'
    );
});


socket.on('vote_success', data => {
    voted = true;

    hide('vote-area');

    toast(data.message);

    msg(data.message);
});


socket.on('vote_progress', data => {
    updatePlayers(data.players || publicPlayers);

    $('vote-progress').textContent =
        `已投票 ${data.voted}/${data.total} 人。`;
});


socket.on('vote_result', data => {
    updatePlayers(data.players || publicPlayers);

    const counts = data.vote_counts
        ? Object.entries(data.vote_counts)
            .map(([number, points]) => `${number} 號 ${points / 2} 票`)
            .join('、')
        : '';
    const resultMessage = counts
        ? `${data.message} 計票：${counts}。`
        : data.message;
    msg(resultMessage);

    log(resultMessage);

    hide('vote-area');
});


// ============================================================
// 28. Socket.IO：遊戲結束
// ============================================================

socket.on('game_over', data => {
    updatePhase(
        'ended',
        data.message || `${data.winner}獲勝！`
    );

    log(data.message || `${data.winner}獲勝！`);

    toast(data.message || '遊戲結束。');
});
