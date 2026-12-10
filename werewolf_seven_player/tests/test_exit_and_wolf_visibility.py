import unittest

from werewolf_seven_player import app as game


class ExitAndWolfVisibilityTests(unittest.TestCase):
    def setUp(self):
        game.rooms.clear()
        self.clients = []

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

    def make_moderated_room(self, player_count=game.PLAYER_COUNT):
        host = self.new_client()
        host.emit(
            'create_room',
            {'name': 'Moderator', 'host_mode': 'moderator'}
        )
        code = self.event(host, 'room_created')['room_code']

        if player_count != game.PLAYER_COUNT:
            host.emit(
                'update_game_config',
                {
                    'room_code': code,
                    'player_count': player_count,
                    'role_setup': game.default_role_setup(player_count),
                    'sheriff_enabled': False
                }
            )
            self.event(host, 'room_config_saved')

        players = []
        tokens = []
        for number in range(player_count):
            client = self.new_client()
            client.emit(
                'join_room',
                {
                    'room_code': code,
                    'player_name': f'Player {number + 1}'
                }
            )
            joined = self.event(client, 'join_success')
            players.append(client)
            tokens.append(joined['player_recovery_token'])
        return host, code, players, tokens

    def test_leaving_lobby_releases_seat_for_next_player(self):
        _, code, players, _ = self.make_moderated_room()
        leaving_client = players[2]

        leaving_client.emit('leave_room', {'room_code': code})

        result = self.event(leaving_client, 'returned_home')
        self.assertFalse(result['preserved'])
        room = game.rooms[code]
        self.assertEqual(len(room['players']), game.PLAYER_COUNT - 1)
        self.assertNotIn(
            'Player 3',
            [player['name'] for player in room['players']]
        )
        self.assertEqual(
            [player['number'] for player in room['players']],
            list(range(1, game.PLAYER_COUNT))
        )

        replacement = self.new_client()
        replacement.emit(
            'join_room',
            {'room_code': code, 'player_name': 'Replacement'}
        )
        joined = self.event(replacement, 'join_success')

        self.assertEqual(joined['player_number'], game.PLAYER_COUNT)
        self.assertEqual(len(room['players']), game.PLAYER_COUNT)

    def test_player_host_leaving_lobby_transfers_host_authority(self):
        host = self.new_client()
        host.emit(
            'create_room',
            {'name': 'Host', 'host_mode': 'player'}
        )
        code = self.event(host, 'room_created')['room_code']

        guests = []
        recovery_tokens = []
        for number in range(2):
            guest = self.new_client()
            guest.emit(
                'join_room',
                {
                    'room_code': code,
                    'player_name': f'Guest {number + 1}'
                }
            )
            joined = self.event(guest, 'join_success')
            guests.append(guest)
            recovery_tokens.append(joined['player_recovery_token'])

        host.emit('leave_room', {'room_code': code})
        returned = self.event(host, 'returned_home')
        self.assertFalse(returned['preserved'])

        room = game.rooms[code]
        self.assertEqual(room['host'], room['players'][0]['sid'])
        self.assertEqual(
            room['host_recovery_token'],
            recovery_tokens[0]
        )
        self.assertTrue(room['players'][0]['is_host'])
        changed = self.event(guests[0], 'lobby_host_changed')
        self.assertTrue(changed['is_host'])

    def test_in_game_return_home_reserves_identity_and_allows_reconnect(self):
        host, code, players, tokens = self.make_moderated_room()
        host.emit('start_game', {'room_code': code})
        room = game.rooms[code]
        for player, role in zip(
            room['players'],
            ('狼人', '狼人', '女巫', '預言家', '平民', '平民', '平民')
        ):
            player['role'] = role
        room['phase'] = 'night_wolves'

        leaving = players[0]
        old_sid = room['players'][0]['sid']
        leaving.emit(
            'werewolf_action',
            {'room_code': code, 'target_number': 5}
        )
        self.event(leaving, 'werewolf_action_success')

        leaving.emit('leave_room', {'room_code': code})

        returned = self.event(leaving, 'returned_home')
        self.assertTrue(returned['preserved'])
        self.assertNotEqual(room['players'][0]['sid'], old_sid)
        self.assertTrue(room['players'][0]['sid'].startswith('detached:'))
        self.assertEqual(room['players'][0]['detached_sid'], old_sid)
        self.assertTrue(room['players'][0]['alive'])
        self.assertEqual(
            next(
                choice for choice in game.wolves_state(room)['choices']
                if choice['player_number'] == 1
            )['target_number'],
            5
        )

        leaving.get_received()
        game.broadcast_wolves(room)
        self.assertNotIn(
            'werewolf_action_update',
            [item['name'] for item in leaving.get_received()]
        )

        second_host = self.new_client()
        second_host.emit(
            'create_room',
            {'name': 'Another host', 'host_mode': 'moderator'}
        )
        other_code = self.event(second_host, 'room_created')['room_code']

        leaving.emit(
            'join_room',
            {
                'room_code': other_code,
                'player_name': 'Cannot move',
                'player_token': tokens[0]
            }
        )
        self.assertIn(
            '仍保留正式房間的身分',
            self.event(leaving, 'error_message')['message']
        )

        leaving.emit(
            'create_room',
            {
                'name': 'Cannot create',
                'host_mode': 'player',
                'player_token': tokens[0]
            }
        )
        self.assertIn(
            '仍保留正式房間的身分',
            self.event(leaving, 'error_message')['message']
        )
        self.assertEqual(len(game.rooms), 2)
        self.assertEqual(game.rooms[other_code]['players'], [])

        reconnected = self.new_client()
        reconnected.emit(
            'formal_reconnect',
            {'room_code': code, 'player_token': tokens[0]}
        )
        restored = self.event(reconnected, 'reconnect_success')

        self.assertEqual(restored['room_code'], code)
        self.assertEqual(restored['role'], '狼人')
        self.assertTrue(room['players'][0]['alive'])
        self.assertIsNotNone(room['players'][0]['sid'])
        self.assertNotEqual(room['players'][0]['sid'], old_sid)
        self.assertNotIn('detached_sid', room['players'][0])
        reconnected.emit('get_werewolf_targets', {'room_code': code})
        events = reconnected.get_received()
        targets = next(
            item['args'][0]
            for item in events
            if item['name'] == 'werewolf_targets'
        )
        self.assertEqual(targets['current_target'], 5)

    def test_in_game_moderator_can_return_home_and_reconnect_as_host(self):
        host, code, _, _ = self.make_moderated_room()
        room = game.rooms[code]
        room['started'] = True
        old_host_sid = room['host']
        token = room['host_recovery_token']

        host.emit('leave_room', {'room_code': code})

        returned = self.event(host, 'returned_home')
        self.assertTrue(returned['preserved'])
        self.assertTrue(room['host'].startswith('detached:'))
        self.assertIsNotNone(room.get('host_detached_sid'))

        host.emit(
            'create_room',
            {
                'name': 'Cannot create',
                'host_mode': 'moderator',
                'host_token': token
            }
        )
        self.assertIn(
            '仍保留正式房間的身分',
            self.event(host, 'error_message')['message']
        )

        reconnected = self.new_client()
        reconnected.emit(
            'formal_reconnect',
            {'room_code': code, 'host_token': token}
        )
        restored = self.event(reconnected, 'reconnect_success')

        self.assertTrue(restored['is_host'])
        self.assertIsNone(restored['player_number'])
        self.assertNotEqual(room['host'], old_host_sid)
        self.assertNotIn('host_detached_sid', room)

    def test_wolf_targets_are_visible_only_in_private_wolf_updates(self):
        host, code, players, _ = self.make_moderated_room(player_count=6)
        host.emit('start_game', {'room_code': code})
        room = game.rooms[code]
        for player, role in zip(
            room['players'],
            ('狼人', '狼人', '石像鬼', '女巫', '預言家', '平民')
        ):
            player['role'] = role
        room['phase'] = 'night_actions'
        room['night_stage'] = '狼人'
        room['night_actions']['wolf_targets'] = {}

        spectator = self.new_client()
        for client in self.clients:
            client.get_received()

        for wolf in players[:3]:
            wolf.emit('get_werewolf_targets', {'room_code': code})
            events = wolf.get_received()
            state = next(
                item['args'][0]
                for item in events
                if item['name'] == 'werewolf_action_update'
            )
            self.assertEqual(
                [choice['player_name'] for choice in state['choices']],
                ['Player 1', 'Player 2', 'Player 3']
            )
            self.assertTrue(all(
                choice['target_number'] is None
                for choice in state['choices']
                if choice['can_select']
            ))
            self.assertEqual(
                next(
                    choice for choice in state['choices']
                    if choice['player_number'] == 3
                )['can_select'],
                False
            )
            target_events = [
                item['name'] for item in events
                if item['name'] == 'werewolf_targets'
            ]
            self.assertEqual(bool(target_events), wolf in players[:2])

        players[0].emit(
            'werewolf_action',
            {'room_code': code, 'target_number': 5}
        )
        update = self.event(players[1], 'werewolf_action_update')
        selected = next(
            choice for choice in update['choices']
            if choice['player_number'] == 1
        )
        self.assertEqual(selected['target_number'], 5)
        self.assertEqual(selected['target_name'], 'Player 5')
        gargoyle_update = self.event(players[2], 'werewolf_action_update')
        self.assertEqual(
            next(
                choice for choice in gargoyle_update['choices']
                if choice['player_number'] == 1
            )['target_number'],
            5
        )

        self.assertNotIn(
            'werewolf_action_update',
            [item['name'] for item in players[5].get_received()]
        )
        self.assertNotIn(
            'werewolf_action_update',
            [item['name'] for item in spectator.get_received()]
        )
        self.assertNotIn('night_actions', game.state(room))

        players[5].emit('get_werewolf_targets', {'room_code': code})
        self.assertNotIn(
            'werewolf_action_update',
            [item['name'] for item in players[5].get_received()]
        )


if __name__ == '__main__':
    unittest.main()
