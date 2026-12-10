import unittest

from werewolf_seven_player import app as game


class FormalReconnectTests(unittest.TestCase):
    def setUp(self):
        game.rooms.clear()
        self.clients = []
        self.host = self.new_client()
        self.host.emit(
            'create_room',
            {'name': 'Host', 'host_mode': 'moderator'}
        )
        created = self.event(self.host, 'room_created')
        self.code = created['room_code']
        self.host_token = created['host_recovery_token']

        self.player_tokens = []
        self.players = []
        for number in range(game.PLAYER_COUNT):
            client = self.new_client()
            client.emit(
                'join_room',
                {
                    'room_code': self.code,
                    'player_name': f'Player {number + 1}'
                }
            )
            joined = self.event(client, 'join_success')
            self.players.append(joined['player_number'])
            self.player_tokens.append(
                joined['player_recovery_token']
            )

        self.host.emit('start_game', {'room_code': self.code})
        self.room = game.rooms[self.code]
        for player, role in zip(
            self.room['players'],
            ('狼人', '狼人', '女巫', '預言家', '村民', '村民', '村民')
        ):
            player['role'] = role

    def tearDown(self):
        for client in self.clients:
            if client.is_connected():
                client.disconnect()
        game.rooms.clear()

    def new_client(self):
        client = game.socketio.test_client(game.app)
        self.clients.append(client)
        return client

    @staticmethod
    def event(client, name):
        return next(
            item['args'][0]
            for item in client.get_received()
            if item['name'] == name
        )

    def test_host_reconnect_restores_host_authority_and_room_state(self):
        old_host_sid = self.room['host']
        self.room['phase'] = 'night_wolves'
        wolves = [
            player for player in self.room['players']
            if player['role'] == '狼人'
        ]
        target_number = self.room['players'][4]['number']
        self.room['night_actions'] = {
            'wolf_targets': {
                wolf['sid']: target_number for wolf in wolves
            },
            'wolf_target': None,
            'witch_action': None,
            'seer_action': None
        }
        self.host.disconnect()
        reconnected = self.new_client()
        reconnected.emit(
            'formal_reconnect',
            {
                'room_code': self.code,
                'host_token': self.host_token
            }
        )

        received = reconnected.get_received()
        restored = next(
            item['args'][0]
            for item in received
            if item['name'] == 'reconnect_success'
        )
        self.assertTrue(restored['is_host'])
        self.assertEqual(restored['phase'], 'night_wolves')
        self.assertTrue(
            all('role' not in public for public in restored['players'])
        )
        self.assertNotEqual(self.room['host'], old_host_sid)
        wolf_status = next(
            item['args'][0]
            for item in received
            if item['name'] == 'werewolf_action_update'
        )
        self.assertTrue(wolf_status['same_target'])

        reconnected.emit('advance_phase', {'room_code': self.code})
        self.assertEqual(self.room['phase'], 'night_witch')

    def test_player_host_reconnect_restores_both_identities(self):
        owner = self.new_client()
        owner.emit(
            'create_room',
            {'name': 'Player host', 'host_mode': 'player'}
        )
        created = self.event(owner, 'room_created')
        code = created['room_code']

        for number in range(game.PLAYER_COUNT - 1):
            client = self.new_client()
            client.emit(
                'join_room',
                {
                    'room_code': code,
                    'player_name': f'Guest {number + 1}'
                }
            )
            self.event(client, 'join_success')

        owner.emit('start_game', {'room_code': code})
        room = game.rooms[code]
        room['players'][0]['role'] = '狼人'
        old_host_sid = room['host']
        owner.disconnect()

        reconnected = self.new_client()
        reconnected.emit(
            'formal_reconnect',
            {
                'room_code': code,
                'host_token': created['host_recovery_token'],
                'player_token': created['player_recovery_token']
            }
        )

        restored = self.event(reconnected, 'reconnect_success')
        self.assertTrue(restored['is_host'])
        self.assertEqual(restored['player_number'], 1)
        self.assertEqual(restored['role'], '狼人')
        self.assertEqual(room['host'], room['players'][0]['sid'])
        self.assertNotEqual(room['host'], old_host_sid)

    def test_player_reconnect_preserves_vote_and_wolf_selection(self):
        player = self.room['players'][0]
        old_sid = player['sid']
        target_number = self.room['players'][4]['number']
        self.room['phase'] = 'day_vote'
        self.room['votes'][old_sid] = target_number
        player['has_voted'] = True
        self.room['night_actions'].setdefault('wolf_targets', {})
        self.room['night_actions']['wolf_targets'][old_sid] = (
            target_number
        )

        self.clients[1].disconnect()
        reconnected = self.new_client()
        reconnected.emit(
            'formal_reconnect',
            {
                'room_code': self.code,
                'player_token': self.player_tokens[0]
            }
        )

        received = reconnected.get_received()
        restored = next(
            item['args'][0]
            for item in received
            if item['name'] == 'reconnect_success'
        )
        vote_progress = next(
            item['args'][0]
            for item in received
            if item['name'] == 'vote_progress'
        )
        new_sid = self.room['players'][0]['sid']
        self.assertEqual(restored['role'], '狼人')
        self.assertTrue(restored['has_voted'])
        self.assertEqual(vote_progress['voted'], 1)
        self.assertEqual(vote_progress['total'], game.PLAYER_COUNT)
        self.assertNotIn(old_sid, self.room['votes'])
        self.assertEqual(self.room['votes'][new_sid], target_number)
        self.assertNotIn(
            old_sid,
            self.room['night_actions']['wolf_targets']
        )
        self.assertEqual(
            self.room['night_actions']['wolf_targets'][new_sid],
            target_number
        )
        self.assertTrue(
            all('role' not in public for public in restored['players'])
        )

        self.room['phase'] = 'night_wolves'
        reconnected.emit(
            'get_werewolf_targets',
            {'room_code': self.code}
        )
        targets = self.event(reconnected, 'werewolf_targets')
        self.assertEqual(targets['current_target'], target_number)

        self.room['phase'] = 'day_vote'
        reconnected.emit(
            'cast_vote',
            {
                'room_code': self.code,
                'target_number': target_number
            }
        )
        self.assertEqual(
            self.event(reconnected, 'error_message')['message'],
            '你已經投過票了！'
        )

    def test_witch_reconnect_restores_private_stage_without_broadcasting_it(self):
        witch = self.room['players'][2]
        target = self.room['players'][4]
        self.room['phase'] = 'night_witch'
        self.room['night_number'] = 1
        self.room['night_actions'].update({
            'wolf_target': target['number'],
            'witch_action': {
                'use_antidote': False,
                'poison_target_number': None
            }
        })
        self.room['potions']['antidote'] = False

        self.clients[3].disconnect()
        reconnected = self.new_client()
        reconnected.emit(
            'formal_reconnect',
            {
                'room_code': self.code,
                'player_token': self.player_tokens[2]
            }
        )

        received = reconnected.get_received()
        restored = next(
            item['args'][0]
            for item in received
            if item['name'] == 'reconnect_success'
        )
        witch_stage = next(
            item['args'][0]
            for item in received
            if item['name'] == 'witch_started'
        )
        self.assertEqual(restored['role'], '女巫')
        self.assertTrue(restored['witch_submitted'])
        self.assertEqual(witch_stage['wolf_target']['number'], target['number'])
        self.assertTrue(witch_stage['submitted'])

        other_player_events = [
            item['name'] for item in self.clients[1].get_received()
        ]
        self.assertNotIn('witch_started', other_player_events)

    def test_seer_reconnect_restores_only_seer_private_result(self):
        seer = self.room['players'][3]
        target = self.room['players'][0]
        seer_sid = seer['sid']
        self.room['phase'] = 'night_seer'
        self.room['night_actions']['seer_action'] = {
            'target_number': target['number'],
            'is_werewolf': True
        }

        self.clients[4].disconnect()
        reconnected = self.new_client()
        reconnected.emit(
            'formal_reconnect',
            {
                'room_code': self.code,
                'player_token': self.player_tokens[3]
            }
        )

        received = reconnected.get_received()
        restored = next(
            item['args'][0]
            for item in received
            if item['name'] == 'reconnect_success'
        )
        self.assertEqual(restored['role'], '預言家')
        self.assertTrue(restored['seer_submitted'])
        self.assertEqual(
            restored['seer_result'],
            {
                'target_number': target['number'],
                'target_name': target['name'],
                'result': '壞人（狼人）'
            }
        )
        self.assertTrue(
            all('role' not in public for public in restored['players'])
        )
        self.assertIn(
            'seer_started',
            [item['name'] for item in received]
        )
        self.assertIn(
            'seer_action_result',
            [item['name'] for item in received]
        )
        self.assertNotIn(
            'seer_action_result',
            [item['name'] for item in self.clients[1].get_received()]
        )
        self.assertNotIn(seer_sid, self.room['votes'])

    def test_test_room_token_claim_remains_separate_from_formal_reconnect(self):
        test_host = self.new_client()
        test_host.emit(
            'create_test_room',
            {'name': 'Test host'}
        )
        created = self.event(test_host, 'test_room_created')
        token = created['players'][0]['url'].rsplit('/', 1)[-1]
        test_code = created['room_code']
        test_room = game.rooms[test_code]

        test_view = self.new_client()
        test_view.emit(
            'test_claim_view',
            {'room_code': test_code, 'token': token}
        )
        self.event(test_view, 'test_view_ready')
        self.assertEqual(
            list(test_room['test_sessions'].values()),
            [test_room['players'][0]['sid']]
        )

        test_view.emit(
            'formal_reconnect',
            {'room_code': test_code, 'player_token': token}
        )
        self.event(test_view, 'reconnect_failed')
        self.assertEqual(
            list(test_room['test_sessions'].values()),
            [test_room['players'][0]['sid']]
        )


if __name__ == '__main__':
    unittest.main()
