import importlib
from datetime import time

from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

from .helpers import DAY_ONE, DAY_TWO, aware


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
                [table.is_spontaneous for table in tables],
                [False, True, True],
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
                NewGame.objects.filter(table_id=tables[2].pk).count(),
                1,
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
            event=event,
            session=normal,
            table_number=1,
        )
        crossing_table = GameTable.objects.create(
            event=event,
            session=crossing,
            table_number=2,
        )
        normal_game = Game.objects.create(
            table=normal_table,
            name='Normalna',
            start_time=time(18),
        )
        night_game = Game.objects.create(
            table=crossing_table,
            name='Nocna',
            start_time=time(0, 30),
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
                BackGame.objects.get(pk=normal_game.pk).start_time,
                time(18),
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
            event=event,
            session=session,
            table_number=3,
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
                len({player.normalized_name for player in players}),
                4,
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
                    session_id=session.pk,
                    is_spontaneous=True,
                )
                self.assertEqual(tables.count(), 2)
                for table in tables:
                    self.assertEqual(table.games.count(), 1)
                    self.assertEqual(table.event_id, event.pk)
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())


class GameConstraintsMigrationTests(TransactionTestCase):
    migrate_from = [('boards', '0012_alter_game_length_minutes')]
    migrate_to = [('boards', '0013_game_constraints')]

    def _create_game(self, apps, **overrides):
        Event = apps.get_model('boards', 'Event')
        EventSession = apps.get_model('boards', 'EventSession')
        GameTable = apps.get_model('boards', 'GameTable')
        Game = apps.get_model('boards', 'Game')
        event = Event.objects.create(name='Ograniczenia migracji')
        session = EventSession.objects.create(
            event=event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        table = GameTable.objects.create(session=session, table_number=1)
        data = {
            'table': table,
            'name': 'Gra',
            'start_datetime': aware(DAY_ONE, 18),
            'length_minutes': 60,
            'max_players': 4,
            'comment': '',
        }
        data.update(overrides)
        return Game.objects.create(**data)

    def test_migration_rejects_invalid_existing_data(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        old_apps = executor.loader.project_state(self.migrate_from).apps
        games = [
            self._create_game(old_apps, length_minutes=4),
            self._create_game(
                old_apps,
                max_players=100,
                min_players=100,
                best_players=100,
                reservation_threshold=100,
                comment='x' * 2001,
            ),
            self._create_game(
                old_apps,
                max_players=4,
                min_players=5,
                reservation_threshold=5,
            ),
        ]

        try:
            with self.assertRaises(RuntimeError) as caught:
                executor = MigrationExecutor(connection)
                executor.migrate(self.migrate_to)
            message = str(caught.exception)
            for game in games:
                self.assertIn(f'pk={game.pk}', message)
            for reason in (
                'czas gry poza 5-1440 min',
                'max_players poza 1-99',
                'min_players poza 1-99',
                'best_players poza 1-99',
                'reservation_threshold poza 1-99',
                'min_players > max_players',
                'reservation_threshold > max_players',
                'comment dłuższy niż 2000 znaków',
            ):
                self.assertIn(reason, message)
        finally:
            old_apps.get_model('boards', 'Game').objects.filter(
                pk__in=[game.pk for game in games],
            ).delete()
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())

    def test_migration_accepts_valid_data_and_enables_constraints(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        old_apps = executor.loader.project_state(self.migrate_from).apps
        game = self._create_game(
            old_apps,
            length_minutes=1440,
            min_players=1,
            max_players=99,
            best_players=99,
            reservation_threshold=99,
            comment='x' * 2000,
        )

        try:
            executor = MigrationExecutor(connection)
            executor.migrate(self.migrate_to)
            new_apps = executor.loader.project_state(self.migrate_to).apps
            NewGame = new_apps.get_model('boards', 'Game')

            with self.assertRaises(IntegrityError), transaction.atomic():
                NewGame.objects.filter(pk=game.pk).update(length_minutes=4)
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())


class ReservationStateMigrationTests(TransactionTestCase):
    migrate_from = [('boards', '0013_game_constraints')]
    migrate_to = [('boards', '0014_table_limit_and_reservation_state')]

    def _create_game(self, apps, name, players):
        Event = apps.get_model('boards', 'Event')
        EventSession = apps.get_model('boards', 'EventSession')
        GameTable = apps.get_model('boards', 'GameTable')
        Game = apps.get_model('boards', 'Game')
        Player = apps.get_model('boards', 'Player')
        event = Event.objects.create(name='Rezerwacje migracji')
        session = EventSession.objects.create(
            event=event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        table = GameTable.objects.create(session=session, table_number=1)
        game = Game.objects.create(
            table=table,
            name=name,
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=60,
            max_players=4,
            reservation_threshold=2,
        )
        for index, is_reserve in enumerate(players):
            name = f'Gracz {name} {index}'
            Player.objects.create(
                game=game,
                name=name,
                normalized_name=name.casefold(),
                is_reserve=is_reserve,
            )
        return game

    def test_migration_marks_games_reaching_threshold(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        old_apps = executor.loader.project_state(self.migrate_from).apps
        reached = self._create_game(old_apps, 'Osiągnięta', [False, False])
        below = self._create_game(old_apps, 'Poniżej', [False, True])

        try:
            executor = MigrationExecutor(connection)
            executor.migrate(self.migrate_to)
            new_apps = executor.loader.project_state(self.migrate_to).apps
            NewGame = new_apps.get_model('boards', 'Game')

            migrated_reached = NewGame.objects.get(pk=reached.pk)
            self.assertTrue(migrated_reached.reserved)
            self.assertIsNotNone(migrated_reached.threshold_reached_at)
            migrated_below = NewGame.objects.get(pk=below.pk)
            self.assertFalse(migrated_below.reserved)
            self.assertIsNone(migrated_below.threshold_reached_at)
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
