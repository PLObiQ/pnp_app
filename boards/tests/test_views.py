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
            self.assertEqual(game.status_badge_class, 'badge-accent')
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
            session=self.session, table_number=3, is_spontaneous=True,
        )
        GameTable.objects.create(
            session=self.session, table_number=4, is_spontaneous=True,
        )
        third = GameTable(
            session=self.session, table_number=5, is_spontaneous=True,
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
            session=self.session, table_number=3,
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

    @patch('boards.services.tables.next_table_number')
    def test_table_number_collision_is_retried(self, next_number):
        GameTable.objects.create(
            session=self.session, table_number=4,
        )
        next_number.side_effect = [4, 5]

        response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
            self._payload(),
        )

        expected = reverse('boards:board', args=[self.event.pk]) + f'#session-{self.session.pk}'
        self.assertRedirects(response, expected, fetch_redirect_response=False)
        table = GameTable.objects.get(games__name='Nowa gra')
        self.assertEqual(table.table_number, 5)
        self.assertEqual(next_number.call_count, 2)

    @patch('boards.services.tables.next_table_number', return_value=4)
    def test_table_number_collision_gives_up_after_retries(self, next_number):
        GameTable.objects.create(
            session=self.session, table_number=4,
        )

        response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
            self._payload(),
        )

        self.assertRedirects(
            response, self.event.get_absolute_url(), fetch_redirect_response=False,
        )
        self.assertEqual(next_number.call_count, 3)
        self.assertFalse(Game.objects.filter(name='Nowa gra').exists())
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertIn('Nie udało się utworzyć stolika. Spróbuj ponownie.', messages)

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

    def test_form_without_event_keeps_empty_session_queryset(self):
        form = CreateTableForm()

        self.assertEqual(form.fields['session'].queryset.count(), 0)

    def test_clean_weight_handles_missing_value(self):
        form = CreateTableForm()
        form.cleaned_data = {'weight': None}

        self.assertIsNone(form.clean_weight())

    def test_form_rejects_foreign_session_when_queryset_allows_it(self):
        other_event = Event.objects.create(name='Inne wydarzenie')
        other_session = EventSession.objects.create(
            event=other_event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        form = CreateTableForm(
            data=self._payload(session=other_session.pk), event=self.event,
        )
        form.fields['session'].queryset = EventSession.objects.all()

        self.assertFalse(form.is_valid())
        self.assertIn(
            'Wybrana sesja nie należy do tego wydarzenia.',
            form.errors['session'],
        )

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

    def test_extreme_start_date_shows_validation_error(self):
        response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
            self._payload(start_datetime='9999-12-31T23:59'),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Game.objects.filter(name='Nowa gra').exists())
        self.assertIn('start_datetime', response.context['form'].errors)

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
            session=self.session, table_number=3,
        )
        self.virtual_table = GameTable.objects.create(
            session=self.session, table_number=4,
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
            session=session, table_number=3,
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

    def test_create_table_rejects_closed_session_selected_in_form(self):
        cache.clear()
        event = Event.objects.create(name='Zakończone')
        open_session = self._session(event)
        closed_session = self._session(event, finished=True)

        payload = self._create_payload(closed_session)
        payload['start_datetime'] = local_input(
            closed_session.start_datetime + timedelta(minutes=1)
        )
        response = self.client.post(
            reverse('boards:create_table', args=[event.pk, open_session.pk]),
            payload,
        )

        self.assertRedirects(
            response, event.get_absolute_url(), fetch_redirect_response=False,
        )
        self.assertFalse(
            GameTable.objects.filter(session=closed_session, is_spontaneous=False).exists()
        )
        self.assertFalse(Game.objects.filter(name='Nowa gra').exists())
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertIn('Zapisy na tę sesję są już zamknięte.', messages)

    def test_board_hides_actions_for_closed_session(self):
        event = Event.objects.create(name='Zakończone')
        self._game(event, self._session(event, finished=True))

        response = self.client.get(reverse('boards:board', args=[event.pk]))

        self.assertNotContains(response, 'Załóż stolik')
        self.assertNotContains(response, 'Potwierdź zapis')
        self.assertContains(response, 'Zapisy na tę sesję są już zamknięte.')
