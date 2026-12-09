import importlib
import json
import os
import tempfile
from datetime import date, datetime, time, timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from config.settings import (
    env_bool,
    env_list,
    proxy_ssl_header,
    require_secret_key,
)

from boards.forms import CreateTableForm
from boards.management.commands import fetch_demo_bgg as fetch_demo_bgg_module
from boards.management.commands import seed_demo as seed_demo_module
from boards.models import (
    Event,
    EventSession,
    Game,
    GameTable,
    Player,
    _local,
    ensure_spontaneous_tables,
    promote_reserve_after_player_delete,
)
from boards.services.bgg import BggError
from boards.services.rate_limit import get_client_ip, rate_limit_exceeded
from boards.views import SIGNUP_RATE_LIMIT, TABLE_RATE_LIMIT

from .helpers import DAY_ONE, DAY_TWO, aware, local_input

class EarlyMigrationsTests(TransactionTestCase):
    def _migrate_leaf(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_0002_creates_spontaneous_tables_with_collision(self):
        migrate_from = [('boards', '0001_initial')]
        executor = MigrationExecutor(connection)
        executor.migrate(migrate_from)
        old_apps = executor.loader.project_state(migrate_from).apps
        Event = old_apps.get_model('boards', 'Event')
        EventDay = old_apps.get_model('boards', 'EventDay')
        GameTable = old_apps.get_model('boards', 'GameTable')

        event = Event.objects.create(name='Migracja stołów')
        day = EventDay.objects.create(
            event=event,
            day_index=1,
            day_date=DAY_ONE,
            start_time=time(17),
            end_time=time(23),
        )
        GameTable.objects.create(event=event, day=day, table_number=1)

        try:
            migrate_to = [('boards', '0002_table_hosts_and_reservation')]
            executor = MigrationExecutor(connection)
            executor.migrate(migrate_to)
            new_apps = executor.loader.project_state(migrate_to).apps
            NewGameTable = new_apps.get_model('boards', 'GameTable')
            NewGame = new_apps.get_model('boards', 'Game')

            tables = list(
                NewGameTable.objects.filter(day_id=day.pk).order_by('table_number'),
            )
            self.assertEqual([table.table_number for table in tables], [1, 2, 3])
            self.assertEqual(
                [table.is_spontaneous for table in tables], [False, True, True],
            )
            self.assertFalse(tables[0].games.exists())
            self.assertTrue(tables[1].games.exists())
            self.assertTrue(tables[2].games.exists())

            module = importlib.import_module(
                'boards.migrations.0002_table_hosts_and_reservation',
            )
            tables[0].is_spontaneous = True
            tables[0].save(update_fields=['is_spontaneous'])
            NewGame.objects.filter(table_id=tables[2].pk).delete()
            module.create_spontaneous_tables(new_apps, None)

            self.assertTrue(NewGame.objects.filter(table_id=tables[0].pk).exists())
            self.assertEqual(
                NewGame.objects.filter(table_id=tables[2].pk).count(), 1,
            )
        finally:
            self._migrate_leaf()

    def test_0004_migrates_datetimes_forward_and_backward(self):
        migrate_from = [('boards', '0003_eventsession_start_datetime')]
        executor = MigrationExecutor(connection)
        executor.migrate(migrate_from)
        old_apps = executor.loader.project_state(migrate_from).apps
        Event = old_apps.get_model('boards', 'Event')
        EventSession = old_apps.get_model('boards', 'EventSession')
        GameTable = old_apps.get_model('boards', 'GameTable')
        Game = old_apps.get_model('boards', 'Game')

        event = Event.objects.create(name='Migracja dat')
        normal = EventSession.objects.create(
            event=event,
            day_index=1,
            day_date=DAY_ONE,
            start_time=time(17),
            end_time=time(23),
        )
        crossing = EventSession.objects.create(
            event=event,
            day_index=2,
            day_date=DAY_ONE,
            start_time=time(23),
            end_time=time(1),
        )
        normal_table = GameTable.objects.create(
            event=event, session=normal, table_number=1,
        )
        crossing_table = GameTable.objects.create(
            event=event, session=crossing, table_number=2,
        )
        normal_game = Game.objects.create(
            table=normal_table, name='Normalna', start_time=time(18),
        )
        night_game = Game.objects.create(
            table=crossing_table, name='Nocna', start_time=time(0, 30),
        )

        try:
            migrate_to = [('boards', '0004_migrate_session_and_game_datetimes')]
            executor = MigrationExecutor(connection)
            executor.migrate(migrate_to)
            new_apps = executor.loader.project_state(migrate_to).apps
            NewSession = new_apps.get_model('boards', 'EventSession')
            NewGame = new_apps.get_model('boards', 'Game')

            migrated_normal = NewSession.objects.get(pk=normal.pk)
            migrated_crossing = NewSession.objects.get(pk=crossing.pk)
            self.assertEqual(
                timezone.localtime(migrated_normal.start_datetime),
                aware(DAY_ONE, 17),
            )
            self.assertEqual(
                timezone.localtime(migrated_crossing.end_datetime),
                aware(DAY_TWO, 1),
            )
            self.assertEqual(
                timezone.localtime(NewGame.objects.get(pk=normal_game.pk).start_datetime),
                aware(DAY_ONE, 18),
            )
            self.assertEqual(
                timezone.localtime(NewGame.objects.get(pk=night_game.pk).start_datetime),
                aware(DAY_TWO, 0, 30),
            )

            executor = MigrationExecutor(connection)
            executor.migrate(migrate_from)
            back_apps = executor.loader.project_state(migrate_from).apps
            BackSession = back_apps.get_model('boards', 'EventSession')
            BackGame = back_apps.get_model('boards', 'Game')
            restored = BackSession.objects.get(pk=normal.pk)
            self.assertEqual(restored.day_date, DAY_ONE)
            self.assertEqual(restored.start_time, time(17))
            self.assertEqual(restored.end_time, time(23))
            self.assertEqual(
                BackGame.objects.get(pk=normal_game.pk).start_time, time(18),
            )
        finally:
            self._migrate_leaf()

    def test_aware_helper_keeps_aware_datetimes_unchanged(self):
        module = importlib.import_module(
            'boards.migrations.0004_migrate_session_and_game_datetimes',
        )

        self.assertEqual(module._aware(aware(DAY_ONE, 17)), aware(DAY_ONE, 17))

    def test_0004_rejects_session_without_day_date(self):
        migrate_from = [('boards', '0003_eventsession_start_datetime')]
        executor = MigrationExecutor(connection)
        executor.migrate(migrate_from)
        old_apps = executor.loader.project_state(migrate_from).apps
        Event = old_apps.get_model('boards', 'Event')
        EventSession = old_apps.get_model('boards', 'EventSession')
        event = Event.objects.create(name='Brak daty')
        EventSession.objects.create(
            event=event,
            day_index=1,
            day_date=None,
            start_time=time(17),
            end_time=time(23),
        )

        try:
            with self.assertRaisesMessage(RuntimeError, 'day_date'):
                MigrationExecutor(connection).migrate(
                    [('boards', '0004_migrate_session_and_game_datetimes')],
                )
        finally:
            EventSession.objects.all().delete()
            self._migrate_leaf()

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
        Game = old_apps.get_model('boards', 'Game')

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
        existing_table = GameTable.objects.create(
            event=event,
            session=partial_session,
            table_number=1,
            is_spontaneous=True,
        )
        Game.objects.create(
            table=existing_table,
            name='Istniejąca gra',
            start_datetime=aware(DAY_ONE, 13),
            length_minutes=60,
            max_players=8,
        )
        GameTable.objects.create(
            event=event,
            session=partial_session,
            table_number=2,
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
