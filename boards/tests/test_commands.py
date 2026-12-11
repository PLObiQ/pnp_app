import json
import tempfile
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from boards.management.commands import fetch_demo_bgg as fetch_demo_bgg_module
from boards.management.commands import seed_demo as seed_demo_module
from boards.models import (
    Event,
    EventSession,
    Game,
    GameTable,
    Player,
)
from boards.services.bgg import BggError

from .helpers import DAY_ONE, StaticFilesStorageMixin, aware


class SeedDemoCommandTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bgg_path = Path(self.tmp.name) / 'seed_bgg_games.json'
        self.path_patcher = patch.object(
            seed_demo_module,
            'SEED_BGG_GAMES_PATH',
            self.bgg_path,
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
        self.assertEqual(
            GameTable.objects.filter(
                session__event=event,
            )
            .filter(is_spontaneous=False)
            .count(),
            3,
        )
        self.assertFalse(Game.objects.filter(bgg_id__isnull=False).exists())
        self.assertTrue(Game.objects.filter(bgg_id__isnull=True, thumbnail='', link='').exists())
        for session in event.sessions.all():
            self.assertGreater(session.start_datetime, timezone.now())
            self.assertEqual(session.tables.filter(is_spontaneous=True).count(), 2)
            numbers = list(session.tables.values_list('table_number', flat=True))
            self.assertEqual(len(numbers), len(set(numbers)))

        for table in GameTable.objects.filter(session__event=event).filter(is_spontaneous=False):
            games = list(table.games.all())
            self.assertEqual(len(games), 1)
            self.assertEqual(games[0].brings_name, table.host_name)

        self.assertEqual(Player.objects.filter(is_reserve=True).count(), 1)
        self.assertTrue(Player.objects.get(name='Bartek').is_reserve)

        for obj in (
            [event]
            + list(event.sessions.all())
            + list(GameTable.objects.filter(session__event=event))
            + list(Game.objects.all())
            + list(Player.objects.all())
        ):
            obj.full_clean()

    def test_seed_with_bgg_file_imports_full_games_and_is_idempotent(self):
        self.write_bgg_file(
            [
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
            ]
        )

        output, errors = self.seed()

        event = Event.objects.get(name=seed_demo_module.DEMO_EVENT_NAME)
        self.assertEqual(errors.getvalue(), '')
        self.assertEqual(
            GameTable.objects.filter(
                session__event=event,
            )
            .filter(is_spontaneous=False)
            .count(),
            5,
        )
        bgg_game = Game.objects.get(bgg_id=101)
        self.assertEqual(bgg_game.name, 'Gra z BGG')
        self.assertEqual(bgg_game.reservation_threshold, 4)
        self.assertEqual(
            bgg_game.thumbnail,
            'https://cf.geekdo-images.com/thumb.jpg',
        )
        self.assertEqual(
            bgg_game.link,
            'https://boardgamegeek.com/boardgame/101/',
        )
        sparse_game = Game.objects.get(bgg_id=102)
        self.assertIsNone(sparse_game.best_players)
        self.assertIsNone(sparse_game.reservation_threshold)
        self.assertEqual(sparse_game.weight, 1)

        counts = (
            GameTable.objects.filter(session__event=event).count(),
            Game.objects.count(),
        )
        second_output, _ = self.seed()
        self.assertIn('Wydarzenia już istnieją', second_output.getvalue())
        self.assertEqual(
            (
                GameTable.objects.filter(session__event=event).count(),
                Game.objects.count(),
            ),
            counts,
        )

    def test_seed_reports_invalid_bgg_entry_without_values(self):
        self.write_bgg_file(
            [
                {
                    'bgg_id': 201,
                    'name': 'Tajna Gra',
                    'length_minutes': 'SEKRETNA_WARTOSC',
                    'max_players': 4,
                },
            ]
        )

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

    def test_seed_rejects_entries_without_name(self):
        self.write_bgg_file([123, {'name': '   '}])

        _, errors = self.seed()

        message = errors.getvalue()
        self.assertIn('wpis 1: pole wpis', message)
        self.assertIn('wpis 2: pole name', message)

    def test_seed_rejects_payload_that_is_not_a_list(self):
        self.write_bgg_file({'name': 'Nie lista'})

        _, errors = self.seed()

        self.assertIn('musi zawierać listę gier', errors.getvalue())
        self.assertFalse(Game.objects.filter(bgg_id__isnull=False).exists())

    def test_seed_reset_replaces_existing_events(self):
        Event.objects.create(name='Stare wydarzenie')

        output = StringIO()
        call_command('seed_demo', '--reset', stdout=output)

        self.assertFalse(Event.objects.filter(name='Stare wydarzenie').exists())
        self.assertTrue(
            Event.objects.filter(name=seed_demo_module.DEMO_EVENT_NAME).exists(),
        )

    def test_create_game_reports_non_field_validation_error(self):
        event = Event.objects.create(name='Sesja z błędem')
        session = EventSession.objects.create(
            event=event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        data = dict(seed_demo_module.FICTIONAL_GAMES[0])
        errors = StringIO()
        command = seed_demo_module.Command(stderr=errors)

        with patch.object(Game, 'full_clean', side_effect=ValidationError('Błąd')):
            game = command._create_game(session, data, data['players'])

        self.assertIsNone(game)
        self.assertIn('pole gra', errors.getvalue())

    def test_create_game_reports_validation_error_and_removes_table(self):
        event = Event.objects.create(name='Krótka sesja')
        session = EventSession.objects.create(
            event=event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 17) + timedelta(minutes=30),
        )
        data = dict(seed_demo_module.FICTIONAL_GAMES[0])
        tables_before = session.tables.count()
        errors = StringIO()
        command = seed_demo_module.Command(stderr=errors)

        game = command._create_game(session, data, data['players'])

        self.assertIsNone(game)
        self.assertIn('pole start_datetime', errors.getvalue())
        self.assertEqual(session.tables.count(), tables_before)
        self.assertFalse(Game.objects.filter(name=data['name']).exists())


class FetchDemoBggCommandTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bgg_path = Path(self.tmp.name) / 'seed_bgg_games.json'
        self.path_patcher = patch.object(
            fetch_demo_bgg_module,
            'SEED_BGG_GAMES_PATH',
            self.bgg_path,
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
            fetch_demo_bgg_module,
            'fetch_game',
            return_value=fetched,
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
        self.bgg_path.write_text(
            json.dumps(
                [
                    {'bgg_id': 401, 'name': 'Stara gra'},
                ]
            ),
            encoding='utf-8',
        )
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

    def test_fetch_rejects_malformed_existing_file(self):
        self.bgg_path.write_text('{niepoprawny json', encoding='utf-8')

        with self.assertRaisesMessage(CommandError, 'Nie można odczytać'):
            call_command('fetch_demo_bgg', '301', stdout=StringIO())

    def test_fetch_rejects_existing_payload_that_is_not_a_list(self):
        self.bgg_path.write_text(json.dumps({'name': 'Nie lista'}), encoding='utf-8')

        with self.assertRaisesMessage(CommandError, 'musi zawierać listę gier'):
            call_command('fetch_demo_bgg', '301', stdout=StringIO())

    def test_fetch_skips_existing_entries_without_integer_bgg_id(self):
        self.bgg_path.write_text(
            json.dumps(
                [
                    {'bgg_id': True, 'name': 'Bool'},
                    {'bgg_id': '403', 'name': 'Tekst'},
                ]
            ),
            encoding='utf-8',
        )
        fetched = {'bgg_id': 404, 'name': 'Nowa gra'}

        with patch.object(fetch_demo_bgg_module, 'fetch_game', return_value=fetched):
            call_command('fetch_demo_bgg', '404', stdout=StringIO())

        entries = json.loads(self.bgg_path.read_text(encoding='utf-8'))
        self.assertEqual([entry['bgg_id'] for entry in entries], [404])

    def test_fetch_reports_bgg_error(self):
        with (
            patch.object(
                fetch_demo_bgg_module,
                'fetch_game',
                side_effect=BggError('Nie znaleziono gry.'),
            ),
            self.assertRaisesMessage(CommandError, 'Nie znaleziono gry.'),
        ):
            call_command('fetch_demo_bgg', '301', stdout=StringIO())

    def test_fetch_drops_entry_without_bgg_id(self):
        fetched = {'bgg_id': None, 'name': 'Gra bez ID'}

        with patch.object(fetch_demo_bgg_module, 'fetch_game', return_value=fetched):
            call_command('fetch_demo_bgg', '301', stdout=StringIO())

        self.assertEqual(
            json.loads(self.bgg_path.read_text(encoding='utf-8')),
            [],
        )
