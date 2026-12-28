from datetime import timedelta
from unittest.mock import patch

from django.contrib.messages import get_messages
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from boards.forms import CreateTableForm
from boards.models import (
    Event,
    EventSession,
    Game,
    GameTable,
    Player,
)
from boards.services.tables import SessionClosed, delete_table

from .helpers import DAY_ONE, DAY_TWO, StaticFilesStorageMixin, aware, local_input


class SpontaneousTableTests(StaticFilesStorageMixin, TestCase):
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
                session=self.session,
                is_spontaneous=True,
            ).exists()
        )

    def test_join_view_rejects_spontaneous_game(self):
        self.client.get(reverse('boards:board', args=[self.event.pk]))
        game = Game.objects.filter(
            table__session=self.session,
            table__is_spontaneous=True,
        ).first()
        response = self.client.post(
            reverse('boards:join', args=[game.pk]),
            {'name': 'Ala', 'email': ''},
        )
        self.assertRedirects(response, game.get_absolute_url())
        self.assertEqual(game.players.count(), 0)

    def test_third_spontaneous_table_is_rejected_by_validation(self):
        GameTable.objects.create(
            session=self.session,
            table_number=3,
            is_spontaneous=True,
        )
        GameTable.objects.create(
            session=self.session,
            table_number=4,
            is_spontaneous=True,
        )
        third = GameTable(
            session=self.session,
            table_number=5,
            is_spontaneous=True,
        )
        with self.assertRaises(ValidationError):
            third.full_clean()


class CreateTableTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.event = Event.objects.create(name='Tworzenie')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        GameTable.objects.create(
            session=self.session,
            table_number=3,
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
            session=self.session,
            table_number=4,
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
            session=self.session,
            table_number=4,
        )

        response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
            self._payload(),
        )

        self.assertRedirects(
            response,
            self.event.get_absolute_url(),
            fetch_redirect_response=False,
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

    def test_created_table_and_host_are_remembered_for_session(self):
        response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
            self._payload(),
        )
        table = GameTable.objects.get(games__name='Nowa gra')
        host = table.games.get().players.get()
        self.assertIn(table.pk, self.client.session['table_ids'])
        self.assertIn(host.pk, self.client.session['player_ids'])

        response = self.client.post(
            reverse('boards:leave', args=[host.pk]),
            {'next': self.event.get_absolute_url()},
        )

        self.assertRedirects(
            response,
            self.event.get_absolute_url(),
            fetch_redirect_response=False,
        )
        self.assertFalse(Player.objects.filter(pk=host.pk).exists())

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
            data=self._payload(session=other_session.pk),
            event=self.event,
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


class BoardGroupingTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Grupowanie')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.reserved_table = GameTable.objects.create(
            session=self.session,
            table_number=3,
        )
        self.virtual_table = GameTable.objects.create(
            session=self.session,
            table_number=4,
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
        self.assertIn('Do rezerwacji brakuje 1 os. (zapisanych 1/2).', html)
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


class ClosedEventTests(StaticFilesStorageMixin, TestCase):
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
            event=event,
            start_datetime=start,
            end_datetime=end,
        )

    def _game(self, event, session):
        table = GameTable.objects.create(
            session=session,
            table_number=3,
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
            reverse('boards:join', args=[game.pk]),
            {'name': 'Ala'},
        )

        self.assertRedirects(response, game.get_absolute_url(), fetch_redirect_response=False)
        self.assertFalse(Player.objects.filter(game=game).exists())

    def test_join_rejects_archived_event(self):
        event = Event.objects.create(name='Archiwum')
        game = self._game(event, self._session(event, archived=True))

        response = self.client.post(
            reverse('boards:join', args=[game.pk]),
            {'name': 'Ala'},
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
            response,
            player.game.get_absolute_url(),
            fetch_redirect_response=False,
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
            response,
            player.game.get_absolute_url(),
            fetch_redirect_response=False,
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
        with self.assertNoLogs('boards.views', level='INFO'):
            response = self.client.post(
                reverse('boards:create_table', args=[event.pk, open_session.pk]),
                payload,
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn('session', response.context['form'].errors)
        self.assertFalse(
            GameTable.objects.filter(session=closed_session, is_spontaneous=False).exists()
        )
        self.assertFalse(Game.objects.filter(name='Nowa gra').exists())
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertNotIn('Zapisy na tę sesję są już zamknięte.', messages)

    def test_board_hides_actions_for_closed_session(self):
        event = Event.objects.create(name='Zakończone')
        self._game(event, self._session(event, finished=True))

        response = self.client.get(reverse('boards:board', args=[event.pk]))

        self.assertNotContains(response, 'Załóż stolik')
        self.assertNotContains(response, 'Potwierdź zapis')
        self.assertContains(response, 'Zapisy na tę sesję są już zamknięte.')


class DeleteTableTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.event = Event.objects.create(name='Usuwanie')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table = GameTable.objects.create(session=self.session, table_number=3)
        self.game = Game.objects.create(
            table=self.table,
            name='Gra do usunięcia',
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=60,
            max_players=4,
            reservation_threshold=1,
        )
        self.player = self.game.add_player('Ala')
        session = self.client.session
        session['table_ids'] = [self.table.pk]
        session.save()

    def _delete(self, table=None, **extra):
        payload = {'next': self.event.get_absolute_url()}
        payload.update(extra)
        return self.client.post(
            reverse('boards:delete_table', args=[(table or self.table).pk]),
            payload,
        )

    def test_owner_deletes_table_with_games_and_players(self):
        response = self._delete()

        self.assertRedirects(
            response,
            self.event.get_absolute_url(),
            fetch_redirect_response=False,
        )
        self.assertFalse(GameTable.objects.filter(pk=self.table.pk).exists())
        self.assertFalse(Game.objects.filter(pk=self.game.pk).exists())
        self.assertFalse(Player.objects.filter(pk=self.player.pk).exists())
        self.assertNotIn(self.table.pk, self.client.session['table_ids'])
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertIn('Stolik „Gra do usunięcia” został usunięty.', messages)

    def test_foreign_table_is_not_deleted(self):
        session = self.client.session
        session['table_ids'] = []
        session.save()

        response = self._delete()

        self.assertEqual(response.status_code, 302)
        self.assertTrue(GameTable.objects.filter(pk=self.table.pk).exists())
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertIn('Możesz usunąć tylko stolik, który sam założyłeś.', messages)

    def test_spontaneous_table_returns_404(self):
        spontaneous = GameTable.objects.filter(
            session=self.session,
            is_spontaneous=True,
        ).first()

        response = self.client.post(reverse('boards:delete_table', args=[spontaneous.pk]))

        self.assertEqual(response.status_code, 404)
        self.assertTrue(GameTable.objects.filter(pk=spontaneous.pk).exists())

    def test_closed_session_keeps_table(self):
        self.event.is_archived = True
        self.event.save(update_fields=['is_archived'])

        response = self._delete()

        self.assertEqual(response.status_code, 302)
        self.assertTrue(GameTable.objects.filter(pk=self.table.pk).exists())
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertIn('Zapisy na tę sesję są już zamknięte.', messages)

    def test_get_is_not_allowed(self):
        response = self.client.get(reverse('boards:delete_table', args=[self.table.pk]))

        self.assertEqual(response.status_code, 405)
        self.assertTrue(GameTable.objects.filter(pk=self.table.pk).exists())

    def test_next_outside_service_falls_back_to_board(self):
        response = self._delete(next='https://evil.example/')

        self.assertRedirects(
            response,
            self.event.get_absolute_url(),
            fetch_redirect_response=False,
        )

    def test_deleting_reserved_table_promotes_waiting_game(self):
        self.event.physical_table_limit = 3
        self.event.save()
        self.assertTrue(self.game.is_reserved)
        waiting_table = GameTable.objects.create(session=self.session, table_number=4)
        waiting = Game.objects.create(
            table=waiting_table,
            name='Czekająca gra',
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=60,
            max_players=4,
            reservation_threshold=1,
        )
        waiting.add_player('Bob')
        self.assertFalse(waiting.is_reserved)

        self._delete()

        waiting.refresh_from_db()
        self.assertTrue(waiting.is_reserved)

    def test_delete_service_handles_missing_session(self):
        with self.assertRaises(SessionClosed):
            delete_table(GameTable(pk=999999, session_id=999999))


class BoardDialogAndHintTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.event = Event.objects.create(name='Podpowiedzi')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table_number = 3

    def _make_game(self, name='Gra', threshold=2, players=(), start_hour=18, max_players=4):
        table = GameTable.objects.create(
            session=self.session,
            table_number=self.table_number,
        )
        self.table_number += 1
        game = Game.objects.create(
            table=table,
            name=name,
            start_datetime=aware(DAY_ONE, start_hour),
            length_minutes=120,
            max_players=max_players,
            reservation_threshold=threshold,
        )
        for player in players:
            game.add_player(player)
        return game

    def _board(self):
        return self.client.get(reverse('boards:board', args=[self.event.pk]))

    def test_dialog_only_for_owner_in_open_session(self):
        game = self._make_game(players=['Ala'])
        session = self.client.session
        session['table_ids'] = [game.table_id]
        session.save()

        board = self._board()
        self.assertContains(board, f'data-dialog-open="delete-table-{game.table_id}"')
        self.assertContains(board, f'<dialog id="delete-table-{game.table_id}"')
        detail = self.client.get(reverse('boards:game_detail', args=[game.pk]))
        self.assertContains(detail, f'<dialog id="delete-table-{game.table_id}"')

        session = self.client.session
        session['table_ids'] = []
        session.save()
        self.assertNotContains(self._board(), 'Usuń stolik')

        session = self.client.session
        session['table_ids'] = [game.table_id]
        session.save()
        self.event.is_archived = True
        self.event.save(update_fields=['is_archived'])
        self.assertNotContains(self._board(), 'Usuń stolik')

    def test_spontaneous_game_has_no_delete_dialog(self):
        spontaneous = Game.objects.filter(table__is_spontaneous=True).first()
        session = self.client.session
        session['table_ids'] = [spontaneous.table_id]
        session.save()

        self.assertNotContains(self._board(), 'Usuń stolik')
        detail = self.client.get(reverse('boards:game_detail', args=[spontaneous.pk]))
        self.assertNotContains(detail, 'Usuń stolik')

    def test_board_and_detail_show_hints(self):
        no_threshold = self._make_game(name='Bez progu', threshold=None, players=['Ala'])
        missing = self._make_game(name='Brakuje', threshold=2, players=['Bob'])
        self.assertIsNone(no_threshold.reservation_threshold)
        self.assertFalse(missing.is_reserved)
        board = self._board()
        self.assertContains(
            board,
            'Ten stolik nie ma progu rezerwacji, więc pozostaje wirtualny.',
        )
        self.assertContains(board, 'Do rezerwacji brakuje 1 os. (zapisanych 1/2).')
        detail = self.client.get(reverse('boards:game_detail', args=[no_threshold.pk]))
        self.assertContains(
            detail,
            'Ten stolik nie ma progu rezerwacji, więc pozostaje wirtualny.',
        )
        detail = self.client.get(reverse('boards:game_detail', args=[missing.pk]))
        self.assertContains(detail, 'Do rezerwacji brakuje 1 os. (zapisanych 1/2).')

    def test_hints_for_limit_and_name_conflict(self):
        self.event.physical_table_limit = 3
        self.event.save()
        first = self._make_game(name='Pierwsza', threshold=1, players=['Ania'])
        blocked_limit = self._make_game(name='Druga', threshold=1, players=['Bob'])
        board = self._board()
        self.assertContains(board, blocked_limit.reservation_hint)
        self.assertContains(board, 'text-warning')
        detail = self.client.get(reverse('boards:game_detail', args=[blocked_limit.pk]))
        self.assertContains(detail, blocked_limit.reservation_hint)

        self.event.physical_table_limit = None
        self.event.save()
        blocked_limit.refresh_from_db()
        self.assertTrue(blocked_limit.is_reserved)
        first.refresh_from_db()
        self.assertTrue(first.is_reserved)

        self.event.refresh_from_db()
        another = self._make_game(name='Konflikt', threshold=1, players=['Ania'])
        board = self._board()
        self.assertContains(board, another.reservation_hint)
        self.assertEqual(another.reservation_block_detail, f'Ania ({first.table.label} · Pierwsza)')
        detail = self.client.get(reverse('boards:game_detail', args=[another.pk]))
        self.assertContains(detail, another.reservation_hint)

    def test_spontaneous_table_labels_vary_by_count(self):
        self.event.physical_table_limit = 10
        for count, expected in (
            (2, 'w tym 2 stoliki spontaniczne'),
            (1, 'w tym 1 stolik spontaniczny'),
            (5, 'w tym 5 stolików spontanicznych'),
        ):
            with self.subTest(count=count):
                self.event.spontaneous_table_count = count
                self.event.save()
                board = self._board()
                self.assertContains(board, expected)

        self.event.spontaneous_table_count = 0
        self.event.save()
        board = self._board()
        self.assertNotContains(board, '(w tym')
        self.assertNotContains(board, ', w tym')

    def test_delete_button_position_and_attributes_for_owner(self):
        game = self._make_game(players=['Ala'])
        session = self.client.session
        session['table_ids'] = [game.table_id]
        session.save()

        board = self._board()
        html = board.content.decode()
        button_at = html.index(f'data-dialog-open="delete-table-{game.table_id}"')
        signup_at = html.index('Zapisz się')
        self.assertLess(button_at, signup_at)
        self.assertContains(board, 'btn-ghost btn-xs text-error')
        self.assertContains(
            board,
            f'data-dialog-open="delete-table-{game.table_id}" aria-haspopup="dialog"',
        )

        detail = self.client.get(reverse('boards:game_detail', args=[game.pk]))
        html = detail.content.decode()
        button_at = html.index(f'data-dialog-open="delete-table-{game.table_id}"')
        players_at = html.index('Zapisani na grę')
        self.assertGreater(button_at, players_at)
        self.assertContains(detail, 'To Twój stolik.')
        self.assertContains(
            detail,
            f'data-dialog-open="delete-table-{game.table_id}" aria-haspopup="dialog"',
        )

    def test_reserved_and_spontaneous_have_no_hint_but_legend_is_present(self):
        reserved = self._make_game(name='Zarezerwowana', threshold=1, players=['Ala'])
        self.assertTrue(reserved.is_reserved)
        board = self._board()
        self.assertContains(board, 'Próg rezerwacji stolika 1 os. osiągnięty')
        self.assertContains(board, 'Kiedy stolik staje się zarezerwowany?')
        self.assertNotContains(board, 'W godzinach gry jest wolny stolik fizyczny')
        self.assertNotContains(board, 'Stolików fizycznych:')

        self.event.physical_table_limit = 5
        self.event.save()
        board = self._board()
        self.assertContains(board, 'Stolików fizycznych: 5 (w tym 2 stoliki spontaniczne)')
        self.assertContains(board, 'W godzinach gry jest wolny stolik fizyczny')
        detail = self.client.get(reverse('boards:game_detail', args=[reserved.pk]))
        self.assertContains(detail, 'Próg rezerwacji stolika: 1 zapisanych osób')


class ViewQueryCountTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Zapytania')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 10),
            end_datetime=aware(DAY_ONE, 22),
        )
        self.table_number = 50

    def _make_game(self, name, player_names=()):
        table = GameTable.objects.create(
            session=self.session,
            table_number=self.table_number,
        )
        self.table_number += 1
        game = Game.objects.create(
            table=table,
            name=name,
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=60,
            max_players=10,
        )
        for player_name in player_names:
            game.add_player(player_name)
        return game

    def _query_count(self, url):
        with CaptureQueriesContext(connection) as context:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return len(context)

    def test_board_query_count_does_not_grow_with_data(self):
        self._make_game('Pierwsza', ['Ala'])
        url = reverse('boards:board', args=[self.event.pk])
        baseline = self._query_count(url)

        for index in range(3):
            self._make_game(f'Gra {index}', ['Ala', 'Bob', 'Cela'])

        self.assertEqual(self._query_count(url), baseline)
        self.assertLessEqual(baseline, 10)

    def test_game_detail_query_count_does_not_grow_with_players(self):
        game = self._make_game('Detal', ['Ala'])
        url = reverse('boards:game_detail', args=[game.pk])
        baseline = self._query_count(url)

        for name in ('Bob', 'Cela', 'Dana', 'Ewa'):
            game.add_player(name)

        self.assertEqual(self._query_count(url), baseline)
        self.assertLessEqual(baseline, 6)

    def test_create_table_query_count_does_not_grow_with_data(self):
        url = reverse(
            'boards:create_table',
            args=[self.event.pk, self.session.pk],
        )
        baseline = self._query_count(url)

        self._make_game('Pierwsza', ['Ala', 'Bob'])
        self._make_game('Druga', ['Cela', 'Dana', 'Ewa'])

        self.assertEqual(self._query_count(url), baseline)
        self.assertLessEqual(baseline, 10)


class AccessibilityTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Dostępność')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 10),
            end_datetime=aware(DAY_ONE, 22),
        )
        table = GameTable.objects.create(session=self.session, table_number=10)
        self.game = Game.objects.create(
            table=table,
            name='Dostępna gra',
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=60,
            max_players=10,
        )

    def test_create_table_form_fields_have_labels(self):
        response = self.client.get(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
        )

        for field in (
            'bgg_query',
            'session',
            'host_name',
            'auto_join',
            'name',
            'start_datetime',
            'length_minutes',
            'weight',
            'min_players',
            'max_players',
            'best_players',
            'reservation_threshold',
            'comment',
            'link',
        ):
            with self.subTest(field=field):
                self.assertContains(response, f'for="id_{field}"')

    def test_join_forms_have_labels(self):
        detail = self.client.get(
            reverse('boards:game_detail', args=[self.game.pk]),
        )
        board = self.client.get(reverse('boards:board', args=[self.event.pk]))

        self.assertContains(detail, 'for="join-name"')
        self.assertContains(detail, 'for="join-email"')
        self.assertContains(board, f'for="join-name-{self.game.pk}"')
        self.assertContains(board, f'for="join-email-{self.game.pk}"')

    def test_invalid_create_table_shows_alert_role(self):
        response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
            {},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'role="alert"')

    def test_pages_have_single_h1(self):
        urls = (
            reverse('boards:index'),
            reverse('boards:board', args=[self.event.pk]),
            reverse('boards:game_detail', args=[self.game.pk]),
            reverse('boards:create_table', args=[self.event.pk, self.session.pk]),
        )

        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.content.decode().count('<h1'), 1)
