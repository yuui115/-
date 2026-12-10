import unittest

from werewolf_seven_player import app as game


class ExpandedGameTests(unittest.TestCase):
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

    @staticmethod
    def make_player(number, role, sid=None):
        return {
            'sid': sid or f'player-{number}',
            'name': f'Player {number}',
            'number': number,
            'seat_number': number,
            'role': role,
            'alive': True,
            'has_voted': False,
            'can_vote': True,
            'is_host': False,
            'is_sheriff': False,
            'silenced': False
        }

    def make_room(self, roles):
        players = [
            self.make_player(index, role)
            for index, role in enumerate(roles, start=1)
        ]
        return {
            'code': 'TEST42',
            'host': 'moderator-sid',
            'host_mode': 'moderator',
            'players': players,
            'player_count': len(players),
            'role_setup': roles,
            'sheriff_enabled': False,
            'started': True,
            'phase': 'night_actions',
            'night_number': 2,
            'night_stage': None,
            'night_actions': {
                'wolf_targets': {},
                'wolf_target': None,
                'wolf_target_seat': None,
                'witch_action': None,
                'seer_action': None,
                'role_actions': {},
                'guard_target': None,
                'wolf_beauty_target': None,
                'dreamwalker_target': None,
                'dreamwalker_repeats': False,
                'cursed_target': None,
                'muted_target': None,
                'evil_knight_revenge': None
            },
            'votes': {},
            'sheriff_votes': {},
            'sheriff_candidates': [],
            'sheriff_election_done': True,
            'sheriff_number': None,
            'pending_death_actions': [],
            'pending_resolution': None,
            'active_death_action': None,
            'pending_sheriff_transfer': False,
            'delayed_deaths': [],
            'delayed_deaths_last_night': [],
            'first_day': False,
            'last_day_eliminated': None,
            'last_day_eliminated_faction': None,
            'previous_guarded': None,
            'previous_silenced': None,
            'previous_dreamwalker': None,
            'swapped_seats': set(),
            'couple': [],
            'cupid_faction': 'good',
            'fortune_bound': None,
            'potions': {'antidote': True, 'poison': True},
            'winner_override': None,
            'test_mode': False
        }

    def create_formal_room(self, roles, sheriff_enabled=False):
        host = self.new_client()
        host.emit(
            'create_room',
            {'name': 'Host', 'host_mode': 'moderator'}
        )
        code = self.event(host, 'room_created')['room_code']
        host.emit(
            'update_game_config',
            {
                'room_code': code,
                'player_count': len(roles),
                'role_setup': roles,
                'sheriff_enabled': sheriff_enabled
            }
        )
        self.event(host, 'room_config_saved')

        players = []
        for number in range(len(roles)):
            client = self.new_client()
            client.emit(
                'join_room',
                {
                    'room_code': code,
                    'player_name': f'Player {number + 1}'
                }
            )
            self.event(client, 'join_success')
            players.append(client)

        host.emit('start_game', {'room_code': code})
        room = game.rooms[code]
        for player, role in zip(room['players'], roles):
            player['role'] = role
        for client in self.clients:
            client.get_received()
        return host, players, room

    def test_role_presets_cover_six_through_eighteen_players(self):
        for count, (wolves, gods, civilians) in game.PLAYER_PRESETS.items():
            roles = game.default_role_setup(count)
            self.assertEqual(len(roles), count)
            self.assertEqual(roles.count('狼人'), wolves)
            self.assertEqual(
                sum(role in game.GOD_ROLES for role in roles),
                gods
            )
            self.assertEqual(
                sum(role in game.CIVILIAN_ROLES for role in roles),
                civilians
            )
            self.assertTrue(game.valid_role_setup(roles, count))

        self.assertEqual(game.PLAYER_COUNT, 7)
        self.assertEqual(len(game.TEST_ROLES), 7)

    def test_default_rooms_complete_a_night_and_vote_for_every_player_count(self):
        for count in range(game.MIN_PLAYER_COUNT, game.MAX_PLAYER_COUNT + 1):
            with self.subTest(player_count=count):
                roles = game.default_role_setup(count)
                host, clients, room = self.create_formal_room(
                    roles,
                    sheriff_enabled=False
                )
                code = room['code']

                self.assertEqual(room['player_count'], count)
                self.assertEqual(len(room['players']), count)

                host.emit('advance_phase', {'room_code': code})
                for _ in range(10):
                    if room['phase'] != 'night_actions':
                        break

                    stage = room['night_stage']
                    if stage == '守衛':
                        guard_index = roles.index('守衛')
                        clients[guard_index].emit(
                            'role_action',
                            {'room_code': code, 'pass': True}
                        )
                    elif stage == '狼人':
                        target = next(
                            player for player in room['players']
                            if player['alive'] and player['role'] == '平民'
                        )
                        for index, player in enumerate(room['players']):
                            if (
                                player['alive']
                                and player['role'] in game.WOLF_KILL_ROLES
                            ):
                                clients[index].emit(
                                    'werewolf_action',
                                    {
                                        'room_code': code,
                                        'target_number': target['number']
                                    }
                                )
                    elif stage == '女巫':
                        witch_index = roles.index('女巫')
                        clients[witch_index].emit(
                            'witch_action',
                            {
                                'room_code': code,
                                'use_antidote': False,
                                'poison_target_number': None
                            }
                        )
                    elif stage == '預言家':
                        seer_index = roles.index('預言家')
                        target = next(
                            player for player in room['players']
                            if player['alive']
                            and game.role_faction(room, player) == 'wolf'
                        )
                        clients[seer_index].emit(
                            'seer_action',
                            {
                                'room_code': code,
                                'target_number': target['number']
                            }
                        )

                    host.emit('advance_phase', {'room_code': code})

                self.assertEqual(room['phase'], 'day_discussion')
                self.assertEqual(
                    sum(not player['alive'] for player in room['players']),
                    1
                )

                host.emit('advance_phase', {'room_code': code})
                self.assertEqual(room['phase'], 'day_vote')
                wolf = next(
                    player for player in room['players']
                    if player['alive']
                    and game.role_faction(room, player) == 'wolf'
                )
                for index, player in enumerate(room['players']):
                    if player['alive'] and player.get('can_vote', True):
                        clients[index].emit(
                            'cast_vote',
                            {
                                'room_code': code,
                                'target_number': wolf['number']
                            }
                        )
                host.emit('advance_phase', {'room_code': code})
                self.assertEqual(room['phase'], 'day_result')

                host.emit('advance_phase', {'room_code': code})
                self.assertEqual(room['phase'], 'night_actions')
                self.assertEqual(room['night_number'], 2)

    def test_role_setup_rejects_duplicate_specials_and_unknown_roles(self):
        self.assertFalse(
            game.valid_role_setup(
                ['狼人', '狼人', '預言家', '預言家', '平民', '平民'],
                6
            )
        )
        self.assertFalse(
            game.valid_role_setup(
                ['狼人', '狼人', '未知角色', '預言家', '平民', '平民'],
                6
            )
        )

    def test_host_can_set_six_players_and_edit_role_lineup(self):
        host = self.new_client()
        host.emit(
            'create_room',
            {'name': 'Host', 'host_mode': 'moderator'}
        )
        code = self.event(host, 'room_created')['room_code']
        roles = ['狼人', '狼人', '預言家', '女巫', '守衛', '平民']

        host.emit(
            'update_game_config',
            {
                'room_code': code,
                'player_count': 6,
                'role_setup': roles,
                'sheriff_enabled': False
            }
        )

        saved = self.event(host, 'room_config_saved')
        self.assertEqual(saved['player_count'], 6)
        self.assertEqual(saved['role_setup'], roles)
        self.assertFalse(saved['sheriff_enabled'])
        self.assertEqual(game.rooms[code]['player_count'], 6)

    def test_room_code_is_generated_and_returned_when_room_is_created(self):
        host = self.new_client()
        host.emit(
            'create_room',
            {'name': 'Host'}
        )

        created = self.event(host, 'room_created')
        code = created['room_code']

        self.assertRegex(code, r'^[A-Z0-9]{6}$')
        self.assertEqual(created['host_mode'], 'player')
        self.assertEqual(created['player_number'], 1)
        self.assertIn(code, game.rooms)
        self.assertEqual(game.rooms[code]['code'], code)

    def test_lobby_renders_full_player_range_and_role_controls(self):
        response = game.app.test_client().get('/')

        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertRegex(html, r'建立房間\s*</button>')
        self.assertIn('加入現有房間', html)
        self.assertIn('id="room-code"', html)
        self.assertIn('value="18"', html)
        self.assertIn('id="role-setup-fields"', html)
        self.assertIn('id="sheriff-enabled"', html)
        self.assertIn('id="submit-role-action"', html)
        self.assertIn('id="submit-knight-duel"', html)

    def test_public_health_endpoint(self):
        response = game.app.test_client().get('/healthz')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {'status': 'ok'})

    def test_production_mode_disables_test_room_tools(self):
        enabled = game.app.config['ENABLE_TEST_TOOLS']
        game.app.config['ENABLE_TEST_TOOLS'] = False
        try:
            response = game.app.test_client().get('/')
            self.assertNotIn(
                'id="create-test-room"',
                response.get_data(as_text=True)
            )

            client = self.new_client()
            client.emit('create_test_room', {'name': 'Host'})
            self.assertEqual(
                self.event(client, 'error_message')['message'],
                '正式網站不提供測試房間功能。'
            )
        finally:
            game.app.config['ENABLE_TEST_TOOLS'] = enabled

    def test_full_formal_night_and_day_vote_flow(self):
        roles = ['狼人', '狼人', '女巫', '預言家', '平民', '平民']
        host, players, room = self.create_formal_room(roles)
        host.emit('advance_phase', {'room_code': room['code']})
        self.assertEqual(room['phase'], 'night_actions')
        self.assertEqual(room['night_stage'], '狼人')

        for wolf in players[:2]:
            wolf.emit(
                'werewolf_action',
                {'room_code': room['code'], 'target_number': 6}
            )
        host.emit('advance_phase', {'room_code': room['code']})
        self.assertEqual(room['night_stage'], '女巫')

        players[2].emit(
            'witch_action',
            {
                'room_code': room['code'],
                'use_antidote': False,
                'poison_target_number': None
            }
        )
        host.emit('advance_phase', {'room_code': room['code']})
        self.assertEqual(room['night_stage'], '預言家')

        players[3].emit(
            'seer_action',
            {'room_code': room['code'], 'target_number': 5}
        )
        host.emit('advance_phase', {'room_code': room['code']})
        self.assertEqual(room['players'][5]['alive'], False)
        self.assertEqual(room['phase'], 'day_discussion')

        host.emit('advance_phase', {'room_code': room['code']})
        self.assertEqual(room['phase'], 'day_vote')
        for client in players[:5]:
            client.emit(
                'cast_vote',
                {'room_code': room['code'], 'target_number': 1}
            )
        host.emit('advance_phase', {'room_code': room['code']})

        self.assertFalse(room['players'][0]['alive'])
        self.assertEqual(room['phase'], 'day_result')

    def test_formal_night_stage_name_is_private_to_host_and_actor(self):
        roles = ['狼人', '狼人', '女巫', '預言家', '平民', '平民']
        host, players, room = self.create_formal_room(roles)

        host.emit('advance_phase', {'room_code': room['code']})

        self.assertEqual(game.state(room)['night_stage'], None)
        host_events = host.get_received()
        self.assertTrue(
            any(
                item['name'] == 'host_role_stage'
                and item['args'][0]['stage'] == '狼人'
                for item in host_events
            )
        )
        for player in players[2:]:
            events = player.get_received()
            self.assertFalse(
                any(item['name'] == 'host_role_stage' for item in events)
            )
            for item in events:
                if item['name'] == 'phase_update':
                    self.assertNotIn('night_stage', item['args'][0])
                if item['name'] == 'state_update':
                    self.assertIsNone(item['args'][0]['night_stage'])

    def test_sheriff_candidates_vote_and_weighted_role_assignment(self):
        roles = ['狼人', '狼人', '預言家', '女巫', '守衛', '平民']
        host, players, room = self.create_formal_room(
            roles,
            sheriff_enabled=True
        )
        room['phase'] = 'day_sheriff_candidates'
        players[0].emit(
            'sheriff_candidate',
            {'room_code': room['code'], 'candidate': True}
        )
        players[2].emit(
            'sheriff_candidate',
            {'room_code': room['code'], 'candidate': True}
        )
        host.emit('advance_phase', {'room_code': room['code']})
        self.assertEqual(room['phase'], 'day_sheriff_vote')

        for client in players:
            client.emit(
                'sheriff_vote',
                {'room_code': room['code'], 'candidate_seat': 3}
            )
        host.emit('advance_phase', {'room_code': room['code']})

        self.assertEqual(room['phase'], 'day_discussion')
        self.assertEqual(room['sheriff_number'], 3)
        self.assertTrue(room['players'][2]['is_sheriff'])

    def test_hidden_wolf_counts_as_wolf_but_seer_sees_good(self):
        host = self.new_client()
        host.emit(
            'create_room',
            {'name': 'Host', 'host_mode': 'moderator'}
        )
        code = self.event(host, 'room_created')['room_code']

        seer_client = self.new_client()
        seer_client.emit(
            'join_room',
            {'room_code': code, 'player_name': 'Seer'}
        )
        self.event(seer_client, 'join_success')
        hidden_client = self.new_client()
        hidden_client.emit(
            'join_room',
            {'room_code': code, 'player_name': 'Hidden'}
        )
        self.event(hidden_client, 'join_success')

        room = game.rooms[code]
        room.update({
            'started': True,
            'phase': 'night_actions',
            'night_number': 2,
            'night_stage': '預言家',
            'night_stage_players': [1],
            'cupid_faction': 'good',
            'night_actions': {
                'wolf_targets': {},
                'seer_action': None,
                'role_actions': {}
            }
        })
        room['players'][0]['role'] = '預言家'
        room['players'][1]['role'] = '隱狼'
        self.assertEqual(game.role_faction(room, room['players'][1]), 'wolf')

        seer_client.emit(
            'seer_action',
            {'room_code': code, 'target_number': 2}
        )
        result = self.event(seer_client, 'seer_action_result')
        self.assertEqual(result['result'], '好人')
        self.assertFalse(
            any(
                item['name'] == 'seer_action_result'
                for item in hidden_client.get_received()
            )
        )

    def test_anti_wolf_guard_does_not_block_witch_poison_and_dream_repeat(self):
        room = self.make_room([
            '狼人', '女巫', '預言家', '攝夢人', '平民', '平民'
        ])
        target = room['players'][4]
        room['night_actions'].update({
            'wolf_target_seat': target['seat_number'],
            'guard_target': target['seat_number'],
            'witch_action': {
                'use_antidote': False,
                'poison_target_seat': target['seat_number']
            },
            'dreamwalker_target': target['seat_number'],
            'dreamwalker_repeats': True
        })
        room['previous_dreamwalker'] = target['seat_number']

        game.resolve_formal_night(room)

        self.assertFalse(target['alive'])
        self.assertTrue(room['players'][3]['alive'])
        self.assertEqual(room['phase'], 'day_discussion')

    def test_evil_knight_blocks_night_deaths_and_reacts_only_once(self):
        room = self.make_room([
            '狼人', '惡靈騎士', '女巫', '預言家', '平民', '平民'
        ])
        knight = room['players'][1]
        witch = room['players'][2]
        seer = room['players'][3]
        room['night_actions'].update({
            'wolf_target_seat': knight['seat_number'],
            'witch_action': {
                'use_antidote': False,
                'poison_target_seat': knight['seat_number']
            },
            'evil_knight_revenge': '女巫'
        })

        game.resolve_formal_night(room)

        self.assertTrue(knight['alive'])
        self.assertFalse(witch['alive'])
        self.assertTrue(seer['alive'])

    def test_old_rogue_delays_poison_and_hunter_shot_death(self):
        room = self.make_room(['狼人', '老流氓', '平民', '平民', '平民', '平民'])
        rogue = room['players'][1]
        self.assertFalse(game.apply_player_death(room, rogue, 'poison'))
        self.assertTrue(rogue['alive'])
        self.assertIn(rogue['seat_number'], room['delayed_deaths'])
        self.assertFalse(game.apply_player_death(room, rogue, 'hunter_shot'))
        self.assertTrue(rogue['alive'])

    def test_hunter_and_wolf_king_reactions_are_queued_by_death_cause(self):
        room = self.make_room(['狼人', '獵人', '狼王', '平民', '平民', '平民'])
        hunter = room['players'][1]
        wolf_king = room['players'][2]

        game.apply_player_death(room, hunter, 'wolf')
        game.apply_player_death(room, wolf_king, 'poison')

        self.assertEqual(
            room['pending_death_actions'],
            [{'seat_number': hunter['seat_number'], 'role': '獵人'}]
        )
        self.assertFalse(wolf_king['alive'])

    def test_wolf_king_can_react_to_hunter_shot_but_not_lover_death(self):
        room = self.make_room(['狼人', '狼王', '平民', '平民', '平民', '平民'])
        wolf_king = room['players'][1]

        game.apply_player_death(room, wolf_king, 'hunter_shot')
        self.assertEqual(
            room['pending_death_actions'],
            [{'seat_number': wolf_king['seat_number'], 'role': '狼王'}]
        )

        room = self.make_room(['狼人', '狼王', '平民', '平民', '平民', '平民'])
        wolf_king = room['players'][1]
        game.apply_player_death(room, wolf_king, 'lover')
        self.assertEqual(room['pending_death_actions'], [])

    def test_idiot_survives_vote_and_loses_future_voting(self):
        room = self.make_room(['狼人', '白痴', '平民', '平民', '平民', '平民'])
        idiot = room['players'][1]

        self.assertFalse(game.apply_player_death(room, idiot, 'vote'))

        self.assertTrue(idiot['alive'])
        self.assertTrue(idiot['revealed_idiot'])
        self.assertFalse(idiot['can_vote'])

    def test_sheriff_weight_and_raven_curse_change_vote_result(self):
        room = self.make_room([
            '狼人', '狼人', '預言家', '女巫', '平民', '平民'
        ])
        room['phase'] = 'day_vote'
        sheriff = room['players'][0]
        sheriff['is_sheriff'] = True
        room['night_actions']['cursed_target'] = 2
        room['votes'] = {
            sheriff['sid']: 2,
            room['players'][2]['sid']: 3,
            room['players'][3]['sid']: 3
        }

        game.resolve_formal_vote(room)

        self.assertFalse(room['players'][1]['alive'])
        self.assertTrue(room['players'][2]['alive'])

    def test_bomber_only_triggers_on_vote_and_can_win_by_killing_all_voters(self):
        room = self.make_room([
            '狼人', '炸彈人', '平民', '平民', '平民', '平民'
        ])
        bomber = room['players'][1]
        room['votes'] = {
            f'player-{number}': bomber['number']
            for number in (1, 3, 4, 5, 6)
        }

        game.apply_player_death(room, bomber, 'vote')

        self.assertTrue(all(not player['alive'] for player in room['players']))
        self.assertEqual(room['winner_override'], '炸彈人')

    def test_main_factions_cannot_win_while_third_party_is_alive(self):
        room = self.make_room([
            '狼人', '炸彈人', '預言家', '平民', '平民', '平民'
        ])
        room['players'][0]['alive'] = False

        self.assertIsNone(game.winner(room))

        room['players'][1]['alive'] = False
        self.assertEqual(game.winner(room), '好人陣營')

    def test_mixed_cupid_team_wins_when_only_its_members_remain(self):
        room = self.make_room([
            '丘比特', '狼人', '預言家', '平民', '平民', '平民'
        ])
        room['cupid_faction'] = 'third_party'
        room['couple'] = [1, 2]
        for player in room['players'][2:]:
            player['alive'] = False

        self.assertEqual(game.winner(room), '第三方情侶')


if __name__ == '__main__':
    unittest.main()
