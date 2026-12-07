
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
let publicPlayers = [];

let witchSubmitted = false;
let seerSubmitted = false;
let voted = false;

// 測試模式資料
let isTestMode = false;
let isTestView = false;
let testPlayerViews = [];
let testSelectedNumber = null;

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
        `（${publicPlayers.length}/7）`;

    $('player-list').innerHTML = '';

    publicPlayers.forEach(player => {
        const li = document.createElement('li');

        li.textContent =
            `${player.number} 號｜${player.name}`
            + (player.is_host ? ' 👑 房主' : '')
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
        night_wolves: '夜晚｜狼人行動',
        night_witch: '夜晚｜女巫行動',
        night_seer: '夜晚｜預言家查驗',
        day_discussion: '白天｜討論',
        day_vote: '白天｜投票',
        day_result: '白天｜結算',
        ended: '遊戲結束'
    };

    return names[phase] || phase;
}


// ============================================================
// 4. 遊戲階段管理
// ============================================================

function updatePhase(phase, message) {
    currentPhase = phase;

    $('phase-label').textContent = phaseName(phase);

    if (message) {
        msg(message);
    }

    [
        'werewolf-area',
        'witch-area',
        'seer-area',
        'vote-area',
        'host-controls'
    ].forEach(hide);

    // 正式房間的主持人，以及測試房間的主持人，
    // 都可以推進遊戲階段。
    if (
        isHost
        && !isTestView
        && !['lobby', 'ended'].includes(phase)
    ) {
        show('host-controls');
    }

    // 狼人階段
    if (phase === 'night_wolves' && myRole === '狼人') {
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
        day_result: '開始下一晚'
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
        host_mode: mode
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
        room_code: code
    });
}


function enterRoom(data) {
    roomCode = data.room_code;

    myNumber = data.player_number ?? myNumber;

    isHost = !!data.is_host || isHost;

    hostMode = data.host_mode || hostMode;

    $('room-code').textContent = roomCode;

    $('room-meta').textContent =
        hostMode === 'moderator'
            ? '主持人模式（主持人不占玩家名額）'
            : '房主參與模式（房主算一名玩家）';

    hide('lobby-panel');
    show('room-panel');

    updatePlayers(data.players || []);

    if (isHost && data.phase === 'lobby') {
        show('start-game');
    } else {
        hide('start-game');
    }

    $('lobby-hint').textContent =
        isHost
            ? '你是房主／主持人；玩家滿七人後可開始。'
            : '等待房主開始；必須剛好七名玩家。';
}


// ============================================================
// 6. 測試模式：建立與控制
// ============================================================

function createTestRoom() {
    const name = $('nickname').value.trim();

    if (!name) {
        return toast('請先輸入主持人暱稱。');
    }

    socket.emit('create_test_room', { name });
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

$('create-test-room').onclick = createTestRoom;

$('start-game').onclick = () => {
    emitRoom('start_game');
};

$('advance-phase').onclick = () => {
    emitRoom('advance_phase');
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
    isHost = true;
    hostMode = data.host_mode;

    enterRoom(data);
});


socket.on('join_success', data => {
    isHost = false;
    hostMode = data.host_mode || 'player';

    enterRoom(data);

    toast(`已加入房間，玩家編號 ${myNumber}。`);
});


socket.on('player_list_update', data => {
    updatePlayers(data.players);
});


// ============================================================
// 15. Socket.IO：一般房間狀態
// ============================================================

socket.on('state_update', data => {
    updatePlayers(data.players);

    if (data.phase && data.phase !== currentPhase) {
        updatePhase(data.phase);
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

    updatePlayers(data.players || publicPlayers);

    hide('start-game');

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
    updatePhase(data.phase, data.message);

    log(data.message || phaseName(data.phase));
});


socket.on('night_started', data => {
    witchSubmitted = false;
    seerSubmitted = false;
    voted = false;

    if (data.night_number) {
        $('night-label').textContent =
            `第 ${data.night_number} 夜`;
    }

    updatePhase(
        'night_wolves',
        `第 ${data.night_number || 1} 夜開始。`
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


// ============================================================
// 24. Socket.IO：女巫行動
// ============================================================

socket.on('witch_started', data => {
    updatePhase('night_witch', '女巫階段。');

    if (data.role === '女巫' && !data.is_moderator) {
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

        show('witch-area');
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
    updatePhase('night_seer', '預言家階段。');

    if (data.role === '預言家' && !data.is_moderator) {
        setOptions(
            'seer-target',
            publicPlayers,
            false,
            false
        );

        show('seer-area');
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

    msg(data.message);

    log(data.message);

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
