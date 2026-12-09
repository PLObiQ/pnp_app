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
            session=self.session, table_number=3,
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
            session=session, table_number=3,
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
        with self.assertRaises(ValidationError) as caught:
            game.clean_fields()
        self.assertIn(
            'Czas trwania gry musi wynosić co najmniej 5 min.',
            str(caught.exception),
        )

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

    def test_start_datetime_overflow_is_rejected(self):
        game = self._game(
            timezone.make_aware(datetime(9999, 12, 31, 23, 59)), 60,
        )
        with self.assertRaises(ValidationError):
            game.full_clean()

    def test_comment_above_max_length_is_rejected(self):
        game = self._game(aware(DAY_ONE, 20), 60)
        game.comment = 'x' * 2001
        with self.assertRaises(ValidationError):
            game.clean_fields()
    def test_comment_at_max_length_is_accepted(self):
        game = self._game(aware(DAY_ONE, 20), 60)
        game.comment = 'x' * 2000
        game.clean_fields()

class DataConsistencyTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Spójność')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table = GameTable.objects.create(
            session=self.session, table_number=3,
        )
        self.game = Game.objects.create(
            table=self.table,
            name='Gra',
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=120,
            max_players=4,
        )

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

class ReservationStatusTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Statusy')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table = GameTable.objects.create(
            session=self.session, table_number=3,
        )
        self.game = Game.objects.create(
            table=self.table,
            name='Gra z progiem',
            start_datetime=aware(DAY_ONE, 18),
            max_players=4,
            reservation_threshold=2,
        )

    def test_bringer_name_prefers_table_host(self):
        self.game.brings_name = 'Rezerwowy'
        self.assertEqual(self.game.bringer_name, 'Rezerwowy')
        self.table.host_name = 'Stolikowy'
        self.table.save(update_fields=['host_name'])
        self.game.refresh_from_db()
        self.assertEqual(self.game.bringer_name, 'Stolikowy')

    def test_badge_classes_reflect_status_and_capacity(self):
        self.assertEqual(self.game.status_badge_class, 'badge-ghost')
        self.game.reservation_threshold = 1
        self.game.add_player('Ala')
        self.assertEqual(self.game.status_badge_class, 'badge-success')
        self.assertEqual(self.game.capacity_badge_class, 'badge-secondary')
        self.game.max_players = 1
        self.game.save(update_fields=['max_players'])
        self.assertEqual(self.game.capacity_badge_class, 'badge-error')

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
        self.assertEqual(self.game.active_count, 1)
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

class ModelEdgeCaseTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Krawędzie modeli')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table = GameTable.objects.create(
            session=self.session, table_number=3,
        )
        self.game = Game.objects.create(
            table=self.table,
            name='Gra krawędziowa',
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=60,
            max_players=4,
        )

    def test_local_handles_none_and_naive_datetimes(self):
        naive = datetime(2030, 11, 20, 18, 0)

        self.assertIsNone(_local(None))
        self.assertEqual(_local(naive), naive)
        self.assertEqual(_local(aware(DAY_ONE, 18)).hour, 18)

    def test_event_date_label_spans_multiple_days(self):
        EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 23),
            end_datetime=aware(DAY_TWO, 1),
        )

        self.assertIn('–', self.event.date_label)
        self.assertIn('21', self.event.date_label)

    def test_session_clean_skips_incomplete_instances(self):
        EventSession().clean()
        EventSession(
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        ).clean()

    def test_session_label_and_finished_handle_missing_dates(self):
        self.assertEqual(EventSession().label, 'Sesja')
        self.assertFalse(EventSession().is_finished)

        spanning = EventSession(
            start_datetime=aware(DAY_ONE, 23),
            end_datetime=aware(DAY_TWO, 1),
        )
        self.assertIn('–', spanning.label)
        self.assertIn('21', spanning.label)

    def test_game_end_datetime_is_none_without_start(self):
        self.assertIsNone(Game(start_datetime=None).end_datetime)

    def test_player_lists_query_when_not_prefetched(self):
        Player.objects.create(game=self.game, name='Ala')
        Player.objects.create(game=self.game, name='Bob', is_reserve=True)
        game = Game.objects.get(pk=self.game.pk)

        self.assertEqual([player.name for player in game.active_player_list], ['Ala'])
        self.assertEqual([player.name for player in game.reserve_player_list], ['Bob'])

    def test_players_to_reservation_without_threshold(self):
        self.game.reservation_threshold = None
        self.game.save(update_fields=['reservation_threshold'])

        self.assertEqual(self.game.players_to_reservation, 0)

    def test_display_group_for_spontaneous_game(self):
        self.table.is_spontaneous = True
        self.table.save(update_fields=['is_spontaneous'])
        self.game.refresh_from_db()

        self.assertEqual(self.game.display_group, 'spontaneous')

    def test_ensure_spontaneous_tables_recreates_missing_games(self):
        Game.objects.filter(
            table__session=self.session, table__is_spontaneous=True,
        ).delete()

        tables = ensure_spontaneous_tables(self.session)

        self.assertEqual(len(tables), 2)
        for table in tables:
            self.assertTrue(table.games.exists())

    def test_deleting_reserve_player_does_not_promote(self):
        Player.objects.create(game=self.game, name='Ala')
        reserve = Player.objects.create(
            game=self.game, name='Bob', is_reserve=True,
        )

        reserve.delete()

        self.assertFalse(Player.objects.filter(game=self.game, is_reserve=False).exclude(name='Ala').exists())
        self.assertFalse(Player.objects.filter(game=self.game, name='Bob').exists())

    def test_deleting_game_cascades_players_without_promotion_errors(self):
        player = Player.objects.create(game=self.game, name='Ala')

        self.game.delete()

        self.assertFalse(Player.objects.filter(pk=player.pk).exists())

    def test_delete_signal_ignores_player_without_existing_game(self):
        orphan = Player(game_id=999999, name='Ala', is_reserve=False)

        promote_reserve_after_player_delete(Player, orphan)
