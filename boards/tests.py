import json
import tempfile
from datetime import date, datetime, time, timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .forms import CreateTableForm
from .management.commands import fetch_demo_bgg as fetch_demo_bgg_module
from .management.commands import seed_demo as seed_demo_module
from .models import Event, EventSession, Game, GameTable, Player
from .services.rate_limit import get_client_ip

DAY_ONE = date(2030, 11, 20)
DAY_TWO = DAY_ONE + timedelta(days=1)


def aware(day, hour, minute=0):
    return timezone.make_aware(
        datetime.combine(day, time(hour, minute)),
        timezone.get_current_timezone(),
    )


def local_input(value):
    return timezone.localtime(value).strftime('%Y-%m-%dT%H:%M')


class GameSignupTests(TestCase):
    def setUp(self):
        cache.clear()
        self.event = Event.objects.create(name='Testowe granie')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table = GameTable.objects.create(
            event=self.event, session=self.session, table_number=3,
        )
        self.game = Game.objects.create(
            table=self.table,
            name='Testowa gra',
            start_datetime=aware(DAY_ONE, 18),
            max_players=2,
        )

    def test_signups_fill_seats_then_waitlist(self):
        first = self.game.add_player('Ala')
        second = self.game.add_player('Bob')
        third = self.game.add_player('Cela')

        self.assertFalse(first.is_reserve)
        self.assertFalse(second.is_reserve)
        self.assertTrue(third.is_reserve)
        self.assertTrue(self.game.is_full)
        self.assertEqual(self.game.seats_taken, 2)
        self.assertEqual(self.game.reserve_players.count(), 1)

    def test_leaving_promotes_earliest_reserve(self):
        first = self.game.add_player('Ala')
        self.game.add_player('Bob')
        reserve_one = self.game.add_player('Cela')
        reserve_two = self.game.add_player('Dawid')

        self.game.remove_player(first)

        reserve_one.refresh_from_db()
        reserve_two.refresh_from_db()
        self.assertFalse(reserve_one.is_reserve)
        self.assertTrue(reserve_two.is_reserve)
        self.assertEqual(self.game.seats_taken, 2)

    def test_leave_active_without_reserves_keeps_seat_free(self):
        player = self.game.add_player('Ala')
        self.game.remove_player(player)
        self.assertEqual(self.game.seats_taken, 0)
        self.assertFalse(self.game.is_full)

    def test_double_remove_does_not_promote_two_reserves(self):
        self.game.max_players = 1
        self.game.save(update_fields=['max_players'])
        active = self.game.add_player('Ala')
        reserve_one = self.game.add_player('Bob')
        reserve_two = self.game.add_player('Cela')
        stale_active = Player.objects.get(pk=active.pk)

        self.game.remove_player(active)
        self.game.remove_player(stale_active)

        reserve_one.refresh_from_db()
        reserve_two.refresh_from_db()
        self.assertFalse(reserve_one.is_reserve)
        self.assertTrue(reserve_two.is_reserve)
        self.assertEqual(self.game.seats_taken, 1)

    def test_remove_with_stale_reserve_flag_promotes_next(self):
        self.game.max_players = 1
        self.game.save(update_fields=['max_players'])
        active = self.game.add_player('Ala')
        reserve_one = self.game.add_player('Bob')
        reserve_two = self.game.add_player('Cela')
        stale_reserve = Player.objects.get(pk=reserve_one.pk)

        self.game.remove_player(active)
        self.game.remove_player(stale_reserve)

        self.assertFalse(Player.objects.filter(pk=reserve_one.pk).exists())
        reserve_two.refresh_from_db()
        self.assertFalse(reserve_two.is_reserve)
        self.assertEqual(self.game.seats_taken, 1)

    def test_join_view_adds_player_to_session(self):
        response = self.client.post(
            reverse('boards:join', args=[self.game.pk]),
            {'name': 'Ala', 'email': ''},
        )
        self.assertRedirects(response, self.game.get_absolute_url())
        self.assertEqual(self.game.players.count(), 1)
        self.assertIn(self.game.players.first().pk, self.client.session['player_ids'])

    def test_join_view_requires_name(self):
        response = self.client.post(reverse('boards:join', args=[self.game.pk]), {'name': ''})
        self.assertRedirects(response, self.game.get_absolute_url())
        self.assertEqual(self.game.players.count(), 0)

    def test_leave_view_only_allows_own_signup(self):
        player = self.game.add_player('Ala')
        response = self.client.post(reverse('boards:leave', args=[player.pk]))
        self.assertRedirects(response, self.game.get_absolute_url())
        self.assertTrue(Player.objects.filter(pk=player.pk).exists())

    def test_duplicate_name_is_rejected_ignoring_case_and_edges(self):
        self.game.add_player('Ala')
        with self.assertRaises(ValidationError):
            self.game.add_player('  aLA  ')
        self.assertEqual(self.game.players.count(), 1)

    def test_duplicate_name_is_rejected_for_reserve(self):
        self.game.max_players = 1
        self.game.save(update_fields=['max_players'])
        self.game.add_player('Ala')
        with self.assertRaises(ValidationError):
            self.game.add_player('ala')
        self.assertEqual(self.game.players.count(), 1)

    def test_same_name_is_allowed_in_different_games(self):
        other_table = GameTable.objects.create(
            event=self.event, session=self.session, table_number=4,
        )
        other_game = Game.objects.create(
            table=other_table,
            name='Inna gra',
            start_datetime=aware(DAY_ONE, 19),
            max_players=4,
        )
        self.game.add_player('Ala')
        other_game.add_player('Ala')
        self.assertEqual(self.game.players.count(), 1)
        self.assertEqual(other_game.players.count(), 1)

    def test_duplicate_name_is_rejected_by_database_constraint(self):
        Player.objects.create(game=self.game, name='Ala')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Player.objects.create(game=self.game, name='aLA')

    def test_join_view_rejects_duplicate_name(self):
        self.game.add_player('Ala')
        response = self.client.post(
            reverse('boards:join', args=[self.game.pk]),
            {'name': ' ala '},
            follow=True,
        )
        self.assertEqual(self.game.players.count(), 1)
        self.assertContains(response, 'już zapisana')

    def test_leave_view_removes_own_signup(self):
        self.client.post(
            reverse('boards:join', args=[self.game.pk]),
            {'name': 'Ala', 'email': ''},
        )
        player = self.game.players.get()
        response = self.client.post(reverse('boards:leave', args=[player.pk]))
        self.assertRedirects(response, self.game.get_absolute_url())
        self.assertFalse(Player.objects.filter(pk=player.pk).exists())
        self.assertEqual(self.client.session.get('player_ids'), [])

    def test_board_view_lists_games_and_seats(self):
        self.game.add_player('Ala')
        response = self.client.get(reverse('boards:board', args=[self.event.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Testowa gra')
        self.assertContains(response, 'Ala')
        self.assertContains(response, 'wolne')
        self.assertContains(response, f'id="session-{self.session.pk}"')

    def test_index_lists_events_to_choose_from(self):
        Event.objects.create(name='Archiwalne granie', is_archived=True)
        response = self.client.get(reverse('boards:index'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Testowe granie')
        self.assertContains(response, 'Archiwalne granie')
        self.assertContains(response, self.event.get_absolute_url())

    def test_index_orders_events_by_first_session_date(self):
        late = Event.objects.create(name='Późne granie')
        EventSession.objects.create(
            event=late,
            start_datetime=aware(DAY_TWO, 17),
            end_datetime=aware(DAY_TWO, 23),
        )
        early = Event.objects.create(name='Wczesne granie')
        EventSession.objects.create(
            event=early,
            start_datetime=aware(DAY_ONE, 9),
            end_datetime=aware(DAY_ONE, 15),
        )

        response = self.client.get(reverse('boards:index'))

        events = list(response.context['events'])
        self.assertLess(events.index(early), events.index(late))
        self.assertLess(events.index(self.event), events.index(late))


class SeedDemoCommandTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bgg_path = Path(self.tmp.name) / 'seed_bgg_games.json'
        self.path_patcher = patch.object(
            seed_demo_module, 'SEED_BGG_GAMES_PATH', self.bgg_path,
        )
        self.path_patcher.start()
        self.addCleanup(self.path_patcher.stop)

    def write_bgg_file(self, payload):
        self.bgg_path.write_text(json.dumps(payload), encoding='utf-8')

    def seed(self):
        output = StringIO()
        errors = StringIO()
        call_command('seed_demo', stdout=output, stderr=errors)
        return output, errors

    def test_seed_without_bgg_file_creates_only_fictional_games(self):
        output, errors = self.seed()

        event = Event.objects.get(name=seed_demo_module.DEMO_EVENT_NAME)
        self.assertIn('seed_bgg_games.json', output.getvalue())
        self.assertEqual(errors.getvalue(), '')
        self.assertEqual(event.tables.filter(is_spontaneous=False).count(), 3)
        self.assertFalse(Game.objects.filter(bgg_id__isnull=False).exists())
        self.assertTrue(
            Game.objects.filter(bgg_id__isnull=True, thumbnail='', link='').exists()
        )
        for session in event.sessions.all():
            self.assertGreater(session.start_datetime, timezone.now())
            self.assertEqual(session.tables.filter(is_spontaneous=True).count(), 2)
            numbers = list(session.tables.values_list('table_number', flat=True))
            self.assertEqual(len(numbers), len(set(numbers)))

        for table in event.tables.filter(is_spontaneous=False):
            games = list(table.games.all())
            self.assertEqual(len(games), 1)
            self.assertEqual(games[0].brings_name, table.host_name)

        self.assertEqual(Player.objects.filter(is_reserve=True).count(), 1)
        self.assertTrue(Player.objects.get(name='Bartek').is_reserve)

        for obj in (
            [event]
            + list(event.sessions.all())
            + list(event.tables.all())
            + list(Game.objects.all())
            + list(Player.objects.all())
        ):
            obj.full_clean()

    def test_seed_with_bgg_file_imports_full_games_and_is_idempotent(self):
        self.write_bgg_file([
            {
                'bgg_id': 101,
                'name': 'Gra z BGG',
                'length_minutes': 90,
                'min_players': 2,
                'max_players': 4,
                'best_players': 5,
                'weight': 2.5,
                'thumbnail': 'https://cf.geekdo-images.com/thumb.jpg',
                'link': 'https://boardgamegeek.com/boardgame/101/',
                'reservation_threshold': 4,
            },
            {
                'bgg_id': 102,
                'name': 'Gra bez opcjonalnych pól',
                'length_minutes': 60,
                'max_players': 3,
                'best_players': None,
                'weight': None,
                'thumbnail': '',
                'link': '',
                'reservation_threshold': None,
            },
        ])

        output, errors = self.seed()

        event = Event.objects.get(name=seed_demo_module.DEMO_EVENT_NAME)
        self.assertEqual(errors.getvalue(), '')
        self.assertEqual(event.tables.filter(is_spontaneous=False).count(), 5)
        bgg_game = Game.objects.get(bgg_id=101)
        self.assertEqual(bgg_game.name, 'Gra z BGG')
        self.assertEqual(bgg_game.reservation_threshold, 4)
        self.assertEqual(
            bgg_game.thumbnail, 'https://cf.geekdo-images.com/thumb.jpg',
        )
        self.assertEqual(
            bgg_game.link, 'https://boardgamegeek.com/boardgame/101/',
        )
        sparse_game = Game.objects.get(bgg_id=102)
        self.assertIsNone(sparse_game.best_players)
        self.assertIsNone(sparse_game.reservation_threshold)
        self.assertEqual(sparse_game.weight, 1)

        counts = (event.tables.count(), Game.objects.count())
        second_output, _ = self.seed()
        self.assertIn('Wydarzenia już istnieją', second_output.getvalue())
        self.assertEqual((event.tables.count(), Game.objects.count()), counts)

    def test_seed_reports_invalid_bgg_entry_without_values(self):
        self.write_bgg_file([
            {
                'bgg_id': 201,
                'name': 'Tajna Gra',
                'length_minutes': 'SEKRETNA_WARTOSC',
                'max_players': 4,
            },
        ])

        _, errors = self.seed()

        message = errors.getvalue()
        self.assertIn('wpis 1', message)
        self.assertIn('length_minutes', message)
        self.assertNotIn('SEKRETNA_WARTOSC', message)
        self.assertNotIn('Tajna Gra', message)
        self.assertFalse(Game.objects.filter(bgg_id=201).exists())
        self.assertEqual(Event.objects.filter(name=seed_demo_module.DEMO_EVENT_NAME).count(), 1)

    def test_seed_handles_malformed_bgg_file(self):
        self.bgg_path.write_text('{niepoprawny json', encoding='utf-8')

        output, errors = self.seed()

        self.assertIn('seed_bgg_games.json', errors.getvalue())
        self.assertEqual(Event.objects.count(), 1)
        self.assertFalse(Game.objects.filter(bgg_id__isnull=False).exists())


class FetchDemoBggCommandTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bgg_path = Path(self.tmp.name) / 'seed_bgg_games.json'
        self.path_patcher = patch.object(
            fetch_demo_bgg_module, 'SEED_BGG_GAMES_PATH', self.bgg_path,
        )
        self.path_patcher.start()
        self.addCleanup(self.path_patcher.stop)

    def test_fetch_writes_entry_with_clamped_reservation_threshold(self):
        fetched = {
            'bgg_id': 301,
            'name': 'Tajna Gra',
            'thumbnail': 'https://cf.geekdo-images.com/thumb.jpg',
            'min_players': 2,
            'max_players': 3,
            'best_players': 5,
            'playing_time': 90,
            'weight': 2.25,
            'bgg_url': 'https://boardgamegeek.com/boardgame/301/',
        }
        output = StringIO()

        with patch.object(
            fetch_demo_bgg_module, 'fetch_game', return_value=fetched,
        ) as mocked:
            call_command('fetch_demo_bgg', '301', stdout=output)

        mocked.assert_called_once_with('301')
        entries = json.loads(self.bgg_path.read_text(encoding='utf-8'))
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['bgg_id'], 301)
        self.assertEqual(entries[0]['length_minutes'], 90)
        self.assertEqual(entries[0]['reservation_threshold'], 3)
        self.assertEqual(entries[0]['thumbnail'], fetched['thumbnail'])
        self.assertEqual(entries[0]['link'], fetched['bgg_url'])
        self.assertNotIn('Tajna Gra', output.getvalue())

    def test_fetch_merges_existing_entries_by_bgg_id(self):
        self.bgg_path.write_text(json.dumps([
            {'bgg_id': 401, 'name': 'Stara gra'},
        ]), encoding='utf-8')
        fetched = {
            'bgg_id': 402,
            'name': 'Nowa gra',
            'playing_time': 60,
            'max_players': 4,
            'best_players': None,
            'min_players': None,
            'weight': None,
            'thumbnail': '',
            'bgg_url': '',
        }

        with patch.object(fetch_demo_bgg_module, 'fetch_game', return_value=fetched):
            call_command('fetch_demo_bgg', '402', stdout=StringIO())

        entries = json.loads(self.bgg_path.read_text(encoding='utf-8'))
        self.assertEqual([entry['bgg_id'] for entry in entries], [401, 402])
        self.assertIsNone(entries[1]['reservation_threshold'])
        self.assertEqual(entries[1]['length_minutes'], 60)


class ReservationStatusTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Statusy')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table = GameTable.objects.create(
            event=self.event, session=self.session, table_number=3,
        )
        self.game = Game.objects.create(
            table=self.table,
            name='Gra z progiem',
            start_datetime=aware(DAY_ONE, 18),
            max_players=4,
            reservation_threshold=2,
        )

    def test_virtual_below_threshold(self):
        self.game.add_player('Ala')
        self.assertTrue(self.game.is_virtual)
        self.assertFalse(self.game.is_reserved)

    def test_reserved_at_threshold(self):
        self.game.add_player('Ala')
        self.game.add_player('Bob')
        self.assertTrue(self.game.is_reserved)
        self.assertEqual(self.game.display_group, 'reserved')

    def test_reserve_does_not_count_towards_threshold(self):
        self.game.max_players = 1
        self.game.save(update_fields=['max_players'])
        self.game.add_player('Ala')
        self.game.add_player('Bob')
        self.assertEqual(self.game.seats_taken, 1)
        self.assertEqual(self.game.reserve_players.count(), 1)
        self.assertTrue(self.game.is_virtual)

    def test_drop_below_threshold_returns_to_virtual(self):
        ala = self.game.add_player('Ala')
        self.game.add_player('Bob')
        self.assertTrue(self.game.is_reserved)
        self.game.remove_player(ala)
        self.assertTrue(self.game.is_virtual)

    def test_players_to_reservation_counts_missing_players(self):
        self.game.add_player('Ala')
        self.assertEqual(self.game.players_to_reservation, 1)
        self.game.add_player('Bob')
        self.assertEqual(self.game.players_to_reservation, 0)

    def test_missing_threshold_is_always_virtual(self):
        game = Game.objects.create(
            table=self.table,
            name='Bez progu',
            start_datetime=aware(DAY_ONE, 19),
            max_players=4,
        )
        game.add_player('Ala')
        game.add_player('Bob')
        self.assertTrue(game.is_virtual)
        self.assertEqual(game.status_label, 'Wirtualny')

    def test_clean_rejects_zero_and_threshold_above_max_players(self):
        self.game.reservation_threshold = 0
        with self.assertRaises(ValidationError):
            self.game.full_clean()
        self.game.reservation_threshold = 5
        with self.assertRaises(ValidationError):
            self.game.full_clean()


class SessionValidationTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Sesje')

    def test_day_session_is_valid(self):
        session = EventSession(
            event=self.event,
            start_datetime=aware(DAY_ONE, 10),
            end_datetime=aware(DAY_ONE, 22),
        )
        session.full_clean()

    def test_overnight_session_is_valid(self):
        session = EventSession(
            event=self.event,
            start_datetime=aware(DAY_ONE, 20),
            end_datetime=aware(DAY_TWO, 6),
        )
        session.full_clean()

    def test_multi_day_session_is_valid(self):
        session = EventSession(
            event=self.event,
            start_datetime=aware(DAY_ONE, 8),
            end_datetime=aware(DAY_ONE + timedelta(days=2), 15),
        )
        session.full_clean()

    def test_end_must_be_after_start(self):
        session = EventSession(
            event=self.event,
            start_datetime=aware(DAY_ONE, 10),
            end_datetime=aware(DAY_ONE, 10),
        )
        with self.assertRaises(ValidationError):
            session.full_clean()

    def test_overlapping_sessions_are_rejected(self):
        EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 10),
            end_datetime=aware(DAY_ONE, 14),
        )
        overlapping = EventSession(
            event=self.event,
            start_datetime=aware(DAY_ONE, 13),
            end_datetime=aware(DAY_ONE, 16),
        )
        with self.assertRaises(ValidationError):
            overlapping.full_clean()

    def test_touching_session_boundaries_are_allowed(self):
        EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 10),
            end_datetime=aware(DAY_ONE, 14),
        )
        touching = EventSession(
            event=self.event,
            start_datetime=aware(DAY_ONE, 14),
            end_datetime=aware(DAY_ONE, 16),
        )
        touching.full_clean()

    def test_sessions_from_different_events_may_overlap(self):
        other_event = Event.objects.create(name='Inne')
        EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 10),
            end_datetime=aware(DAY_ONE, 14),
        )
        other = EventSession(
            event=other_event,
            start_datetime=aware(DAY_ONE, 10),
            end_datetime=aware(DAY_ONE, 14),
        )
        other.full_clean()


class GameValidationTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Walidacja gier')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 20),
            end_datetime=aware(DAY_TWO, 6),
        )
        self.table = GameTable.objects.create(
            event=self.event, session=self.session, table_number=3,
        )

    def _game(self, start, length=120):
        return Game(
            table=self.table,
            name='Gra',
            start_datetime=start,
            length_minutes=length,
            max_players=4,
        )

    def test_game_fully_inside_overnight_session_is_valid(self):
        game = self._game(aware(DAY_ONE, 23), 180)
        game.full_clean()

    def test_game_crossing_midnight_is_valid(self):
        game = self._game(aware(DAY_ONE, 23), 240)
        game.full_clean()
        self.assertEqual(game.end_datetime, aware(DAY_TWO, 3))

    def test_game_before_session_is_rejected(self):
        game = self._game(aware(DAY_ONE, 19), 120)
        with self.assertRaises(ValidationError):
            game.full_clean()

    def test_game_after_session_is_rejected(self):
        game = self._game(aware(DAY_TWO, 5), 120)
        with self.assertRaises(ValidationError):
            game.full_clean()

    def test_game_ending_exactly_at_session_boundary_is_valid(self):
        game = self._game(aware(DAY_TWO, 4), 120)
        game.full_clean()

    def test_game_in_gap_between_sessions_is_rejected(self):
        session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE + timedelta(days=2), 8),
            end_datetime=aware(DAY_ONE + timedelta(days=2), 15),
        )
        table = GameTable.objects.create(
            event=self.event, session=session, table_number=3,
        )
        game = Game(
            table=table,
            name='Gra w przerwie',
            start_datetime=aware(DAY_TWO, 10),
            length_minutes=60,
            max_players=4,
        )
        with self.assertRaises(ValidationError):
            game.full_clean()

    def test_zero_length_game_is_rejected(self):
        game = self._game(aware(DAY_ONE, 22), 0)
        with self.assertRaises(ValidationError):
            game.full_clean()

    def test_negative_length_game_is_rejected(self):
        game = self._game(aware(DAY_ONE, 22), -10)
        with self.assertRaises(ValidationError):
            game.full_clean()

    def test_length_below_minimum_is_rejected(self):
        game = self._game(aware(DAY_ONE, 20), 4)
        with self.assertRaises(ValidationError):
            game.clean_fields()

    def test_minimum_length_is_accepted(self):
        game = self._game(aware(DAY_ONE, 20), 5)
        game.clean_fields()

    def test_maximum_length_is_accepted(self):
        game = self._game(aware(DAY_ONE, 20), 1440)
        game.clean_fields()

    def test_length_above_maximum_is_rejected(self):
        game = self._game(aware(DAY_ONE, 20), 1441)
        with self.assertRaises(ValidationError):
            game.clean_fields()

    def test_player_limits_are_enforced(self):
        for field, value in (
            ('max_players', 0),
            ('max_players', 100),
            ('min_players', 0),
            ('min_players', 100),
            ('best_players', 0),
            ('best_players', 100),
            ('reservation_threshold', 0),
            ('reservation_threshold', 100),
        ):
            with self.subTest(field=field, value=value):
                game = self._game(aware(DAY_ONE, 20), 60)
                setattr(game, field, value)
                with self.assertRaises(ValidationError):
                    game.clean_fields()

    def test_comment_above_max_length_is_rejected(self):
        game = self._game(aware(DAY_ONE, 20), 60)
        game.comment = 'x' * 2001
        with self.assertRaises(ValidationError):
            game.clean_fields()

    def test_comment_at_max_length_is_accepted(self):
        game = self._game(aware(DAY_ONE, 20), 60)
        game.comment = 'x' * 2000
        game.clean_fields()


class SpontaneousTableTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Spontaniczne')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 10),
            end_datetime=aware(DAY_ONE, 22),
        )

    def test_session_save_creates_exactly_two_idempotent_spontaneous_tables(self):
        self.session.save()
        self.session.save()
        tables = GameTable.objects.filter(session=self.session, is_spontaneous=True)
        self.assertEqual(tables.count(), 2)
        for table in tables:
            self.assertEqual(table.games.count(), 1)
            game = table.games.first()
            self.assertTrue(game.is_reserved)
            self.assertEqual(game.status_label, 'Spontaniczny · bez zapisów')
            self.assertEqual(game.start_datetime, self.session.start_datetime)

    def test_board_get_does_not_create_spontaneous_tables(self):
        GameTable.objects.filter(session=self.session, is_spontaneous=True).delete()

        self.client.get(reverse('boards:board', args=[self.event.pk]))

        self.assertFalse(
            GameTable.objects.filter(
                session=self.session, is_spontaneous=True,
            ).exists()
        )

    def test_join_view_rejects_spontaneous_game(self):
        self.client.get(reverse('boards:board', args=[self.event.pk]))
        game = Game.objects.filter(
            table__session=self.session, table__is_spontaneous=True,
        ).first()
        response = self.client.post(
            reverse('boards:join', args=[game.pk]),
            {'name': 'Ala', 'email': ''},
        )
        self.assertRedirects(response, game.get_absolute_url())
        self.assertEqual(game.players.count(), 0)

    def test_third_spontaneous_table_is_rejected_by_validation(self):
        GameTable.objects.create(
            event=self.event, session=self.session, table_number=3, is_spontaneous=True,
        )
        GameTable.objects.create(
            event=self.event, session=self.session, table_number=4, is_spontaneous=True,
        )
        third = GameTable(
            event=self.event, session=self.session, table_number=5, is_spontaneous=True,
        )
        with self.assertRaises(ValidationError):
            third.full_clean()


class CreateTableTests(TestCase):
    def setUp(self):
        cache.clear()
        self.event = Event.objects.create(name='Tworzenie')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        GameTable.objects.create(
            event=self.event, session=self.session, table_number=3,
        )

    def _payload(self, **overrides):
        payload = {
            'session': self.session.pk,
            'host_name': 'Marcin',
            'auto_join': 'on',
            'name': 'Nowa gra',
            'start_datetime': local_input(aware(DAY_ONE, 18)),
            'length_minutes': '60',
            'weight': '2.0',
            'max_players': '4',
            'reservation_threshold': '3',
            'comment': 'Opis gry',
            'link': '',
        }
        payload.update(overrides)
        return payload

    def test_host_creates_virtual_table_with_next_number(self):
        response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
            self._payload(),
        )
        expected = reverse('boards:board', args=[self.event.pk]) + f'#session-{self.session.pk}'
        self.assertRedirects(response, expected, fetch_redirect_response=False)
        table = GameTable.objects.get(games__name='Nowa gra')
        self.assertEqual(table.table_number, 4)
        self.assertEqual(table.session, self.session)
        self.assertEqual(table.host_name, 'Marcin')
        self.assertFalse(table.is_spontaneous)
        game = table.games.get()
        self.assertEqual(game.reservation_threshold, 3)
        self.assertEqual(game.brings_name, 'Marcin')
        self.assertEqual(game.start_datetime, aware(DAY_ONE, 18))
        self.assertTrue(game.is_virtual)
        self.assertEqual(game.players.count(), 1)
        self.assertEqual(game.players.get().name, 'Marcin')
        self.assertFalse(game.players.get().is_reserve)

    def test_auto_join_is_checked_by_default_on_get(self):
        response = self.client.get(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
        )
        self.assertTrue(response.context['form'].fields['auto_join'].initial)
        self.assertContains(response, 'Automatycznie wpisz mnie na listę graczy')
        self.assertContains(response, 'type="datetime-local"')

    def test_session_is_selected_by_default_on_get(self):
        response = self.client.get(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
        )
        self.assertEqual(
            response.context['form'].initial['session'],
            self.session.pk,
        )

    def test_host_can_skip_auto_join(self):
        response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
            self._payload(auto_join=''),
        )
        expected = reverse('boards:board', args=[self.event.pk]) + f'#session-{self.session.pk}'
        self.assertRedirects(response, expected, fetch_redirect_response=False)
        game = Game.objects.get(name='Nowa gra')
        self.assertEqual(game.players.count(), 0)
        self.assertTrue(game.is_virtual)

    def test_auto_join_can_immediately_reserve_table(self):
        response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
            self._payload(reservation_threshold='1'),
        )
        expected = reverse('boards:board', args=[self.event.pk]) + f'#session-{self.session.pk}'
        self.assertRedirects(response, expected, fetch_redirect_response=False)
        game = Game.objects.get(name='Nowa gra')
        self.assertTrue(game.is_reserved)
        self.assertEqual(game.players.count(), 1)

    def test_threshold_above_max_players_is_rejected(self):
        response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
            self._payload(max_players='3', reservation_threshold='4'),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Game.objects.filter(name='Nowa gra').exists())

    def test_threshold_zero_is_rejected(self):
        response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
            self._payload(reservation_threshold='0'),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Game.objects.filter(name='Nowa gra').exists())

    def test_session_from_other_event_is_rejected(self):
        other_event = Event.objects.create(name='Inne wydarzenie')
        other_session = EventSession.objects.create(
            event=other_event,
            start_datetime=aware(DAY_ONE, 10),
            end_datetime=aware(DAY_ONE, 12),
        )
        response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
            self._payload(session=other_session.pk),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Game.objects.filter(name='Nowa gra').exists())
        self.assertIn('session', response.context['form'].errors)

    def test_game_must_fit_inside_session(self):
        response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
            self._payload(start_datetime=local_input(aware(DAY_ONE, 22, 30))),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Game.objects.filter(name='Nowa gra').exists())
        self.assertIn('start_datetime', response.context['form'].errors)

    def test_length_outside_limits_is_rejected(self):
        for value in ('4', '1441'):
            with self.subTest(value=value):
                response = self.client.post(
                    reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
                    self._payload(length_minutes=value),
                )
                self.assertEqual(response.status_code, 200)
                self.assertFalse(Game.objects.filter(name='Nowa gra').exists())
                self.assertIn('length_minutes', response.context['form'].errors)

    def test_player_count_outside_limits_is_rejected(self):
        for field, value in (
            ('max_players', '0'),
            ('max_players', '100'),
            ('min_players', '100'),
            ('best_players', '100'),
        ):
            with self.subTest(field=field, value=value):
                response = self.client.post(
                    reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
                    self._payload(**{field: value}),
                )
                self.assertEqual(response.status_code, 200)
                self.assertFalse(Game.objects.filter(name='Nowa gra').exists())
                self.assertIn(field, response.context['form'].errors)

    def test_comment_above_max_length_is_rejected(self):
        response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
            self._payload(comment='x' * 2001),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Game.objects.filter(name='Nowa gra').exists())
        self.assertIn('comment', response.context['form'].errors)


class BoardGroupingTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Grupowanie')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.reserved_table = GameTable.objects.create(
            event=self.event, session=self.session, table_number=3,
        )
        self.virtual_table = GameTable.objects.create(
            event=self.event, session=self.session, table_number=4,
        )
        self.reserved_game = Game.objects.create(
            table=self.reserved_table,
            name='Rezerwowana gra',
            start_datetime=aware(DAY_ONE, 18),
            max_players=4,
            reservation_threshold=1,
        )
        self.reserved_game.add_player('Ala')
        self.virtual_game = Game.objects.create(
            table=self.virtual_table,
            name='Wirtualna gra',
            start_datetime=aware(DAY_ONE, 17),
            max_players=4,
            reservation_threshold=2,
        )
        self.virtual_game.add_player('Bob')

    def test_board_splits_reserved_and_virtual_and_puts_spontaneous_last(self):
        response = self.client.get(
            reverse('boards:board', args=[self.event.pk]),
        )
        self.assertEqual(response.status_code, 200)

        block = response.context['session_blocks'][0]

        def names(schedule):
            return [game.name for slot in schedule for game in slot['games']]

        self.assertEqual(names(block['reserved_schedule']), ['Rezerwowana gra'])
        self.assertEqual(names(block['virtual_schedule']), ['Wirtualna gra'])
        self.assertTrue(block['spontaneous_schedule'])
        self.assertTrue(
            all(
                game.is_spontaneous
                for slot in block['spontaneous_schedule']
                for game in slot['games']
            )
        )

        html = response.content.decode()
        self.assertLess(html.index('Zarezerwowane'), html.index('Wirtualne'))
        self.assertLess(html.index('Rezerwowana gra'), html.index('Wirtualna gra'))
        self.assertGreater(html.index('Spontaniczne'), html.index('Rezerwowana gra'))
        self.assertIn('Próg rezerwacji stolika: 2 os. (1/2)', html)
        self.assertIn('Próg rezerwacji stolika 1 os. osiągnięty', html)

    def test_board_query_count_is_constant(self):
        self.client.get(reverse('boards:board', args=[self.event.pk]))

        with self.assertNumQueries(5):
            self.client.get(reverse('boards:board', args=[self.event.pk]))

    def test_board_displays_all_sessions_on_one_page(self):
        second = EventSession.objects.create(
            event=self.event,
            name='Druga sesja',
            start_datetime=aware(DAY_TWO, 10),
            end_datetime=aware(DAY_TWO, 14),
        )
        response = self.client.get(reverse('boards:board', args=[self.event.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['session_blocks']), 2)
        self.assertContains(response, f'id="session-{self.session.pk}"')
        self.assertContains(response, f'id="session-{second.pk}"')
        self.assertContains(response, f'href="#session-{second.pk}"')


class ClosedEventTests(TestCase):
    def _session(self, event, *, archived=False, finished=False):
        if archived:
            event.is_archived = True
            event.save(update_fields=['is_archived'])
        if finished:
            end = timezone.now() - timedelta(minutes=30)
            start = end - timedelta(hours=2)
        else:
            start = aware(DAY_ONE, 17)
            end = aware(DAY_ONE, 23)
        return EventSession.objects.create(
            event=event, start_datetime=start, end_datetime=end,
        )

    def _game(self, event, session):
        table = GameTable.objects.create(
            event=event, session=session, table_number=3,
        )
        return Game.objects.create(
            table=table,
            name='Gra',
            start_datetime=session.start_datetime,
            length_minutes=30,
            max_players=4,
        )

    def _create_payload(self, session):
        return {
            'session': session.pk,
            'host_name': 'Marcin',
            'auto_join': 'on',
            'name': 'Nowa gra',
            'start_datetime': local_input(session.start_datetime),
            'length_minutes': '30',
            'weight': '2.0',
            'max_players': '4',
            'reservation_threshold': '2',
            'comment': '',
            'link': '',
        }

    def test_join_rejects_finished_session(self):
        event = Event.objects.create(name='Zakończone')
        game = self._game(event, self._session(event, finished=True))

        response = self.client.post(
            reverse('boards:join', args=[game.pk]), {'name': 'Ala'},
        )

        self.assertRedirects(response, game.get_absolute_url(), fetch_redirect_response=False)
        self.assertFalse(Player.objects.filter(game=game).exists())

    def test_join_rejects_archived_event(self):
        event = Event.objects.create(name='Archiwum')
        game = self._game(event, self._session(event, archived=True))

        response = self.client.post(
            reverse('boards:join', args=[game.pk]), {'name': 'Ala'},
        )

        self.assertRedirects(response, game.get_absolute_url(), fetch_redirect_response=False)
        self.assertFalse(Player.objects.filter(game=game).exists())

    def test_leave_rejects_finished_session(self):
        event = Event.objects.create(name='Zakończone')
        player = Player.objects.create(
            game=self._game(event, self._session(event, finished=True)),
            name='Ala',
        )
        session = self.client.session
        session['player_ids'] = [player.pk]
        session.save()

        response = self.client.post(reverse('boards:leave', args=[player.pk]))

        self.assertRedirects(
            response, player.game.get_absolute_url(), fetch_redirect_response=False,
        )
        self.assertTrue(Player.objects.filter(pk=player.pk).exists())

    def test_leave_rejects_archived_event(self):
        event = Event.objects.create(name='Archiwum')
        player = Player.objects.create(
            game=self._game(event, self._session(event, archived=True)),
            name='Ala',
        )
        session = self.client.session
        session['player_ids'] = [player.pk]
        session.save()

        response = self.client.post(reverse('boards:leave', args=[player.pk]))

        self.assertRedirects(
            response, player.game.get_absolute_url(), fetch_redirect_response=False,
        )
        self.assertTrue(Player.objects.filter(pk=player.pk).exists())

    def test_create_table_rejects_finished_session(self):
        event = Event.objects.create(name='Zakończone')
        session = self._session(event, finished=True)

        response = self.client.post(
            reverse('boards:create_table', args=[event.pk, session.pk]),
            self._create_payload(session),
        )

        self.assertRedirects(response, event.get_absolute_url(), fetch_redirect_response=False)
        self.assertFalse(Game.objects.filter(name='Nowa gra').exists())

    def test_create_table_rejects_archived_event(self):
        event = Event.objects.create(name='Archiwum')
        session = self._session(event, archived=True)

        response = self.client.post(
            reverse('boards:create_table', args=[event.pk, session.pk]),
            self._create_payload(session),
        )

        self.assertRedirects(response, event.get_absolute_url(), fetch_redirect_response=False)
        self.assertFalse(Game.objects.filter(name='Nowa gra').exists())

    def test_board_hides_actions_for_closed_session(self):
        event = Event.objects.create(name='Zakończone')
        self._game(event, self._session(event, finished=True))

        response = self.client.get(reverse('boards:board', args=[event.pk]))

        self.assertNotContains(response, 'Załóż stolik')
        self.assertNotContains(response, 'Potwierdź zapis')
        self.assertContains(response, 'Zapisy na tę sesję są już zamknięte.')


class PlayerDeduplicationMigrationTests(TransactionTestCase):
    migrate_from = [
        ('boards', '0007_alter_game_best_players_alter_game_comment_and_more'),
    ]
    migrate_to = [
        ('boards', '0008_player_normalized_name_and_more'),
    ]

    def test_migration_renames_existing_duplicates(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        old_apps = executor.loader.project_state(self.migrate_from).apps
        Event = old_apps.get_model('boards', 'Event')
        EventSession = old_apps.get_model('boards', 'EventSession')
        GameTable = old_apps.get_model('boards', 'GameTable')
        Game = old_apps.get_model('boards', 'Game')
        Player = old_apps.get_model('boards', 'Player')

        event = Event.objects.create(name='Migracja')
        session = EventSession.objects.create(
            event=event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        table = GameTable.objects.create(
            event=event, session=session, table_number=3,
        )
        game = Game.objects.create(
            table=table,
            name='Gra',
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=60,
            max_players=4,
        )
        for name in ['Ala', ' ala ', 'ALA', 'Ala (2)']:
            Player.objects.create(game=game, name=name)

        try:
            executor = MigrationExecutor(connection)
            executor.migrate(self.migrate_to)
            new_apps = executor.loader.project_state(self.migrate_to).apps
            NewPlayer = new_apps.get_model('boards', 'Player')

            players = list(NewPlayer.objects.order_by('pk'))
            self.assertEqual(
                [player.name for player in players],
                ['Ala', 'ala (2)', 'ALA (3)', 'Ala (2) (2)'],
            )
            self.assertEqual(
                [player.normalized_name for player in players],
                ['ala', 'ala (2)', 'ala (3)', 'ala (2) (2)'],
            )
            self.assertEqual(
                len({player.normalized_name for player in players}), 4,
            )
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())


class RateLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        self.event = Event.objects.create(name='Limity')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        table = GameTable.objects.create(
            event=self.event, session=self.session, table_number=3,
        )
        self.game = Game.objects.create(
            table=table,
            name='Gra',
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=60,
            max_players=10,
        )
        self.join_url = reverse('boards:join', args=[self.game.pk])
        self.create_url = reverse(
            'boards:create_table', args=[self.event.pk, self.session.pk],
        )

    def tearDown(self):
        cache.clear()

    @override_settings(TRUSTED_PROXY_IPS=set())
    def test_client_ip_ignores_forwarded_header_without_trusted_proxy(self):
        request = RequestFactory().post('/')
        request.META['REMOTE_ADDR'] = '198.51.100.7'
        request.META['HTTP_X_FORWARDED_FOR'] = '203.0.113.9'

        self.assertEqual(get_client_ip(request), '198.51.100.7')

    @override_settings(TRUSTED_PROXY_IPS={'10.0.0.5', '10.0.0.6'})
    def test_client_ip_uses_forwarded_chain_behind_trusted_proxy(self):
        request = RequestFactory().post('/')
        request.META['REMOTE_ADDR'] = '10.0.0.5'
        request.META['HTTP_X_FORWARDED_FOR'] = '203.0.113.9, 10.0.0.6'

        self.assertEqual(get_client_ip(request), '203.0.113.9')

    @patch('boards.views.SIGNUP_RATE_LIMIT_MAX', 2)
    def test_signup_rate_limit(self):
        for name in ('Ala', 'Bob'):
            self.client.post(self.join_url, {'name': name})

        response = self.client.post(self.join_url, {'name': 'Cela'}, follow=True)

        self.assertEqual(self.game.players.count(), 2)
        self.assertContains(response, 'Zbyt wiele zapisów')

    @patch('boards.views.TABLE_RATE_LIMIT_MAX', 1)
    def test_table_creation_rate_limit(self):
        payload = {
            'session': self.session.pk,
            'host_name': 'Marcin',
            'auto_join': '',
            'name': 'Nowa gra',
            'start_datetime': local_input(aware(DAY_ONE, 18)),
            'length_minutes': '60',
            'weight': '2.0',
            'max_players': '4',
            'reservation_threshold': '2',
            'comment': '',
            'link': '',
        }
        self.client.post(self.create_url, payload)
        response = self.client.post(
            self.create_url, {**payload, 'name': 'Druga gra'}, follow=True,
        )

        self.assertEqual(Game.objects.filter(name__in=['Nowa gra', 'Druga gra']).count(), 1)
        self.assertContains(response, 'Zbyt wiele nowych stolików')


class AdminLoginLockoutTests(TestCase):
    def setUp(self):
        cache.clear()
        get_user_model().objects.create_superuser(
            'admin', 'admin@example.com', 'correct-password',
        )

    def _login(self, password):
        return self.client.post(
            reverse('admin:login'),
            {'username': 'admin', 'password': password, 'next': reverse('admin:index')},
        )

    def test_lockout_after_five_failed_attempts(self):
        for _ in range(5):
            self._login('wrong-password')

        response = self._login('correct-password')

        self.assertNotEqual(response.status_code, 302)
        self.assertNotIn('_auth_user_id', self.client.session)


class SpontaneousTablesMigrationTests(TransactionTestCase):
    migrate_from = [
        ('boards', '0008_player_normalized_name_and_more'),
    ]
    migrate_to = [
        ('boards', '0009_create_spontaneous_tables_for_existing_sessions'),
    ]

    def test_migration_creates_tables_for_existing_sessions(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        old_apps = executor.loader.project_state(self.migrate_from).apps
        Event = old_apps.get_model('boards', 'Event')
        EventSession = old_apps.get_model('boards', 'EventSession')
        GameTable = old_apps.get_model('boards', 'GameTable')

        event = Event.objects.create(name='Migracja stołów')
        empty_session = EventSession.objects.create(
            event=event,
            start_datetime=aware(DAY_ONE, 10),
            end_datetime=aware(DAY_ONE, 12),
        )
        partial_session = EventSession.objects.create(
            event=event,
            start_datetime=aware(DAY_ONE, 13),
            end_datetime=aware(DAY_ONE, 15),
        )
        GameTable.objects.create(
            event=event,
            session=partial_session,
            table_number=1,
            is_spontaneous=True,
        )

        try:
            executor = MigrationExecutor(connection)
            executor.migrate(self.migrate_to)
            new_apps = executor.loader.project_state(self.migrate_to).apps
            NewGameTable = new_apps.get_model('boards', 'GameTable')

            for session in (empty_session, partial_session):
                tables = NewGameTable.objects.filter(
                    session_id=session.pk, is_spontaneous=True,
                )
                self.assertEqual(tables.count(), 2)
                for table in tables:
                    self.assertEqual(table.games.count(), 1)
                    self.assertEqual(table.event_id, event.pk)
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())


class DataConsistencyTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Spójność')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table = GameTable.objects.create(
            event=self.event, session=self.session, table_number=3,
        )
        self.game = Game.objects.create(
            table=self.table,
            name='Gra',
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=120,
            max_players=4,
        )

    def test_table_session_must_belong_to_event(self):
        other_event = Event.objects.create(name='Inne')
        other_session = EventSession.objects.create(
            event=other_event,
            start_datetime=aware(DAY_ONE, 10),
            end_datetime=aware(DAY_ONE, 12),
        )
        table = GameTable(
            event=self.event, session=other_session, table_number=9,
        )

        with self.assertRaises(ValidationError) as caught:
            table.full_clean()

        self.assertIn('session', caught.exception.message_dict)

    def test_session_shortening_below_game_end_is_rejected(self):
        self.session.end_datetime = aware(DAY_ONE, 19, 30)

        with self.assertRaises(ValidationError) as caught:
            self.session.full_clean()

        self.assertIn('Gra', str(caught.exception))

    def test_session_shifting_after_game_start_is_rejected(self):
        self.session.start_datetime = aware(DAY_ONE, 18, 30)

        with self.assertRaises(ValidationError):
            self.session.full_clean()

    def test_session_shortening_is_allowed_when_games_still_fit(self):
        self.session.end_datetime = aware(DAY_ONE, 20)

        self.session.full_clean()


class SeatManagementTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Miejsca')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table = GameTable.objects.create(
            event=self.event, session=self.session, table_number=3,
        )
        self.game = Game.objects.create(
            table=self.table,
            name='Gra',
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=60,
            max_players=1,
        )

    def test_increasing_limit_promotes_reserve(self):
        self.game.add_player('Ala')
        reserve = self.game.add_player('Bob')

        self.game.max_players = 2
        self.game.save()

        reserve.refresh_from_db()
        self.assertFalse(reserve.is_reserve)
        self.assertEqual(self.game.seats_taken, 2)

    def test_removing_active_player_promotes_reserve(self):
        active = self.game.add_player('Ala')
        reserve = self.game.add_player('Bob')

        self.game.remove_player(active)

        reserve.refresh_from_db()
        self.assertFalse(reserve.is_reserve)
        self.assertEqual(self.game.seats_taken, 1)

    def test_bulk_delete_promotes_reserves(self):
        self.game.max_players = 2
        self.game.save()
        active_one = self.game.add_player('Ala')
        active_two = self.game.add_player('Bob')
        reserve_one = self.game.add_player('Cela')
        reserve_two = self.game.add_player('Dawid')

        Player.objects.filter(pk__in=[active_one.pk, active_two.pk]).delete()

        reserve_one.refresh_from_db()
        reserve_two.refresh_from_db()
        self.assertFalse(reserve_one.is_reserve)
        self.assertFalse(reserve_two.is_reserve)
        self.assertEqual(self.game.seats_taken, 2)

    def test_reducing_limit_below_active_is_rejected(self):
        self.game.max_players = 2
        self.game.save()
        self.game.add_player('Ala')
        self.game.add_player('Bob')

        self.game.max_players = 1
        with self.assertRaises(ValidationError) as caught:
            self.game.full_clean()

        self.assertIn('max_players', caught.exception.message_dict)

    def test_adding_active_player_beyond_limit_is_rejected(self):
        self.game.add_player('Ala')
        extra = Player(game=self.game, name='Bob')

        with self.assertRaises(ValidationError) as caught:
            extra.full_clean()

        self.assertIn('is_reserve', caught.exception.message_dict)


class EmailPrivacyTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='E-mail')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        table = GameTable.objects.create(
            event=self.event, session=self.session, table_number=3,
        )
        self.game = Game.objects.create(
            table=table,
            name='Gra',
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=60,
            max_players=4,
        )

    def test_email_is_not_exposed_on_public_pages(self):
        email = 'ala@example.com'
        self.client.post(
            reverse('boards:join', args=[self.game.pk]),
            {'name': 'Ala', 'email': email},
        )

        board_response = self.client.get(
            reverse('boards:board', args=[self.event.pk]),
        )
        detail_response = self.client.get(
            reverse('boards:game_detail', args=[self.game.pk]),
        )

        self.assertNotContains(board_response, email)
        self.assertNotContains(detail_response, email)
        self.assertContains(
            board_response, 'Opcjonalnie. Adres widzi tylko organizator.',
        )
        self.assertContains(
            detail_response, 'Opcjonalnie. Adres widzi tylko organizator.',
        )


class SecurityConfigurationTests(TestCase):
    def test_security_flags_are_configured(self):
        self.assertEqual(
            settings.SESSION_COOKIE_SECURE, settings.CSRF_COOKIE_SECURE,
        )
        self.assertIsInstance(settings.SECURE_SSL_REDIRECT, bool)
        self.assertGreaterEqual(settings.SECURE_HSTS_SECONDS, 0)
        self.assertIn('localhost', settings.ALLOWED_HOSTS)

    def test_logging_configures_errors_and_failed_logins(self):
        self.assertIn('django.request', settings.LOGGING['loggers'])
        self.assertIn('django.security', settings.LOGGING['loggers'])
        self.assertIn('axes', settings.LOGGING['loggers'])

    def test_csp_header_is_sent(self):
        response = self.client.get(reverse('boards:index'))

        csp = response.headers.get('Content-Security-Policy', '')
        self.assertIn("default-src 'self'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)

    def test_create_table_script_is_external(self):
        event = Event.objects.create(name='CSP')
        session = EventSession.objects.create(
            event=event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )

        response = self.client.get(
            reverse('boards:create_table', args=[event.pk, session.pk]),
        )

        self.assertContains(response, 'boards/create_table.js')
        self.assertNotContains(response, '<script>')
