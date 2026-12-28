from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from boards.forms import CreateTableForm
from boards.models import Event, EventSession, Game, GameTable, Player, mask_name
from boards.services.tables import SessionClosed, create_table_with_game
from boards.templatetags.boards_extras import hide_name
from boards.views import SESSION_CLOSED_MESSAGE

from .helpers import StaticFilesStorageMixin, local_input


class EventLifecycleModelTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Wydarzenie')

    def _session(self, start_delta, end_delta):
        now = timezone.now()
        return EventSession.objects.create(
            event=self.event,
            start_datetime=now + start_delta,
            end_datetime=now + end_delta,
        )

    def test_future_session_is_open(self):
        session = self._session(timedelta(hours=1), timedelta(hours=2))

        self.assertFalse(session.is_started)
        self.assertFalse(session.is_finished)
        self.assertFalse(session.is_closed)

    def test_ongoing_session_is_closed_but_not_finished(self):
        session = self._session(timedelta(hours=-1), timedelta(hours=2))

        self.assertTrue(session.is_started)
        self.assertFalse(session.is_finished)
        self.assertTrue(session.is_closed)

    def test_finished_session_is_closed(self):
        session = self._session(timedelta(hours=-2), timedelta(hours=-1))

        self.assertTrue(session.is_finished)
        self.assertTrue(session.is_closed)

    def test_archived_event_is_in_archive(self):
        self.event.is_archived = True

        self.assertTrue(self.event.in_archive)

    def test_event_not_in_archive_when_last_session_in_past_but_another_ongoing(self):
        self._session(timedelta(hours=-3), timedelta(hours=-2))
        self._session(timedelta(hours=-1), timedelta(hours=2))

        self.assertFalse(self.event.in_archive)

    def test_event_in_archive_when_all_sessions_finished(self):
        self._session(timedelta(hours=-2), timedelta(hours=-1))

        self.assertTrue(self.event.in_archive)

    def test_event_without_sessions_is_not_in_archive(self):
        self.assertFalse(self.event.in_archive)

    def test_last_session_end_annotation_takes_precedence(self):
        self.event.last_session_end = timezone.now() - timedelta(minutes=1)

        with self.assertNumQueries(0):
            self.assertTrue(self.event.in_archive)


class EventLifecycleViewTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Wydarzenie')

    def _session(self, start_delta, end_delta):
        now = timezone.now()
        return EventSession.objects.create(
            event=self.event,
            start_datetime=now + start_delta,
            end_datetime=now + end_delta,
        )

    def _game(self, session, name='Gra', with_player=False):
        table = GameTable.objects.create(session=session, table_number=3)
        game = Game.objects.create(
            table=table,
            name=name,
            start_datetime=session.start_datetime,
            length_minutes=30,
            max_players=4,
        )
        if with_player:
            return table, game, game.add_player('Ala')
        return table, game

    def _create_payload(self, session):
        return {
            'session': session.pk,
            'host_name': 'Marcin',
            'auto_join': 'on',
            'name': 'Nowa gra',
            'start_datetime': local_input(session.start_datetime + timedelta(minutes=1)),
            'length_minutes': '30',
            'weight': '2.0',
            'max_players': '4',
            'reservation_threshold': '2',
            'comment': '',
            'link': '',
        }

    def _assert_closed_response(self, response, expected_redirect):
        self.assertRedirects(response, expected_redirect, fetch_redirect_response=False)
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertIn(SESSION_CLOSED_MESSAGE, messages)

    def test_ongoing_session_rejects_join(self):
        session = self._session(timedelta(hours=-1), timedelta(hours=2))
        _, game = self._game(session)

        response = self.client.post(reverse('boards:join', args=[game.pk]), {'name': 'Ala'})

        self._assert_closed_response(response, game.get_absolute_url())
        self.assertFalse(Player.objects.filter(game=game).exists())

    def test_ongoing_session_rejects_leave(self):
        session = self._session(timedelta(hours=-1), timedelta(hours=2))
        _, game, player = self._game(session, with_player=True)
        client_session = self.client.session
        client_session['player_ids'] = [player.pk]
        client_session.save()

        response = self.client.post(reverse('boards:leave', args=[player.pk]))

        self._assert_closed_response(response, game.get_absolute_url())
        self.assertTrue(Player.objects.filter(pk=player.pk).exists())

    def test_ongoing_session_rejects_create_table_get_and_post(self):
        session = self._session(timedelta(hours=-1), timedelta(hours=2))
        url = reverse('boards:create_table', args=[self.event.pk, session.pk])

        for method in ('get', 'post'):
            with self.subTest(method=method):
                if method == 'get':
                    response = self.client.get(url)
                else:
                    response = self.client.post(url, self._create_payload(session))
                self._assert_closed_response(response, self.event.get_absolute_url())
                self.assertFalse(
                    GameTable.objects.filter(session=session, is_spontaneous=False).exists()
                )
                self.assertFalse(Game.objects.filter(name='Nowa gra').exists())

    def test_ongoing_session_rejects_delete_table(self):
        session = self._session(timedelta(hours=-1), timedelta(hours=2))
        table, _ = self._game(session)
        client_session = self.client.session
        client_session['table_ids'] = [table.pk]
        client_session.save()

        response = self.client.post(
            reverse('boards:delete_table', args=[table.pk]),
            {'next': self.event.get_absolute_url()},
        )

        self._assert_closed_response(response, self.event.get_absolute_url())
        self.assertTrue(GameTable.objects.filter(pk=table.pk).exists())

    def test_create_table_service_rejects_closed_session(self):
        session = self._session(timedelta(minutes=-10), timedelta(hours=2))

        with self.assertRaises(SessionClosed):
            create_table_with_game(session, {})

    def test_create_table_view_handles_service_session_closed(self):
        session = self._session(timedelta(hours=1), timedelta(hours=3))
        with patch(
            'boards.views.create_table_with_game',
            side_effect=SessionClosed,
        ):
            response = self.client.post(
                reverse('boards:create_table', args=[self.event.pk, session.pk]),
                self._create_payload(session),
            )

        self._assert_closed_response(response, self.event.get_absolute_url())
        self.assertFalse(Game.objects.filter(name='Nowa gra').exists())

    def test_session_before_start_accepts_all_writes(self):
        session = self._session(timedelta(minutes=1), timedelta(hours=2))
        _, game, player = self._game(session, with_player=True)
        client_session = self.client.session
        client_session['player_ids'] = [player.pk]
        client_session['table_ids'] = [game.table_id]
        client_session.save()

        join_response = self.client.post(reverse('boards:join', args=[game.pk]), {'name': 'Bob'})
        self.assertEqual(join_response.status_code, 302)
        self.assertTrue(Player.objects.filter(game=game, name='Bob').exists())

        leave_response = self.client.post(reverse('boards:leave', args=[player.pk]))
        self.assertEqual(leave_response.status_code, 302)
        self.assertFalse(Player.objects.filter(pk=player.pk).exists())

        create_response = self.client.post(
            reverse('boards:create_table', args=[self.event.pk, session.pk]),
            self._create_payload(session),
        )
        self.assertEqual(create_response.status_code, 302)
        self.assertTrue(Game.objects.filter(name='Nowa gra').exists())

        delete_response = self.client.post(
            reverse('boards:delete_table', args=[game.table_id]),
            {'next': self.event.get_absolute_url()},
        )
        self.assertEqual(delete_response.status_code, 302)
        self.assertFalse(GameTable.objects.filter(pk=game.table_id).exists())

    def test_future_session_of_same_event_still_accepts_signups(self):
        self._session(timedelta(hours=-1), timedelta(hours=2))
        future = self._session(timedelta(days=1), timedelta(days=1, hours=2))
        _, game = self._game(future)

        response = self.client.post(reverse('boards:join', args=[game.pk]), {'name': 'Ala'})

        self.assertEqual(response.status_code, 302)
        self.assertTrue(Player.objects.filter(game=game, name='Ala').exists())

    def test_create_table_form_does_not_offer_ongoing_session(self):
        ongoing = self._session(timedelta(hours=-1), timedelta(hours=2))
        future = self._session(timedelta(days=1), timedelta(days=1, hours=2))

        form = CreateTableForm(event=self.event)

        self.assertIn(future, form.fields['session'].queryset)
        self.assertNotIn(ongoing, form.fields['session'].queryset)

    def test_board_shows_ongoing_session_as_closed(self):
        session = self._session(timedelta(hours=-1), timedelta(hours=2))
        table, game, player = self._game(session, with_player=True)
        client_session = self.client.session
        client_session['player_ids'] = [player.pk]
        client_session['table_ids'] = [table.pk]
        client_session.save()

        response = self.client.get(reverse('boards:board', args=[self.event.pk]))

        self.assertContains(response, 'Sesja trwa · zapisy zamknięte')
        self.assertNotContains(response, 'Zapisy zakończone')
        self.assertNotContains(response, 'Załóż stolik')
        self.assertNotContains(response, 'Usuń stolik')
        self.assertNotContains(response, 'title="Anuluj zapis"')
        self.assertNotContains(response, 'Zapisz się')
        self.assertNotContains(response, 'Dołącz do rezerwy')

    def test_game_detail_shows_new_closed_message(self):
        session = self._session(timedelta(hours=-1), timedelta(hours=2))
        _, game = self._game(session)

        response = self.client.get(reverse('boards:game_detail', args=[game.pk]))

        self.assertContains(
            response,
            'Sesja już się rozpoczęła lub wydarzenie trafiło do archiwum. '
            'Zmiany w zapisach może wprowadzić tylko organizator.',
        )
        self.assertContains(response, 'Zapisy zamknięte')
        self.assertNotContains(response, 'Zapisy zakończone')

    def test_game_detail_shows_finished_heading_for_finished_session(self):
        session = self._session(timedelta(hours=-2), timedelta(hours=-1))
        _, game = self._game(session)

        response = self.client.get(reverse('boards:game_detail', args=[game.pk]))

        self.assertContains(response, 'Zapisy zakończone')
        self.assertNotContains(response, 'Zapisy zamknięte')

    def test_game_detail_shows_finished_heading_for_archived_event(self):
        session = self._session(timedelta(hours=1), timedelta(hours=2))
        _, game = self._game(session)
        self.event.is_archived = True
        self.event.save(update_fields=['is_archived'])

        response = self.client.get(reverse('boards:game_detail', args=[game.pk]))

        self.assertContains(response, 'Zapisy zakończone')
        self.assertNotContains(response, 'Zapisy zamknięte')

    def test_ongoing_session_hides_empty_threshold_frame(self):
        session = self._session(timedelta(hours=-1), timedelta(hours=2))
        table, virtual = self._game(session)
        virtual.reservation_threshold = 2
        virtual.save(update_fields=['reservation_threshold'])
        virtual.add_player('Ania')
        reserved_table = GameTable.objects.create(session=session, table_number=4)
        reserved = Game.objects.create(
            table=reserved_table,
            name='Zarezerwowana',
            start_datetime=session.start_datetime,
            length_minutes=30,
            max_players=4,
            reservation_threshold=1,
        )
        reserved.add_player('Bartek')

        board = self.client.get(reverse('boards:board', args=[self.event.pk]))
        detail = self.client.get(reverse('boards:game_detail', args=[virtual.pk]))
        for response in (board, detail):
            self.assertNotContains(response, 'Do rezerwacji brakuje')
            self.assertNotContains(response, '<span class="text-base-content/70"></span>')
            self.assertNotContains(
                response,
                'rounded-box space-y-1 border border-base-300 bg-base-200/60',
            )
        self.assertContains(board, 'Próg rezerwacji stolika 1 os. osiągnięty')
        reserved_detail = self.client.get(reverse('boards:game_detail', args=[reserved.pk]))
        self.assertContains(
            reserved_detail,
            'Próg rezerwacji stolika: 1 zapisanych osób',
        )

    def test_future_session_still_shows_threshold_hint(self):
        session = self._session(timedelta(hours=1), timedelta(hours=2))
        _, game = self._game(session)
        game.reservation_threshold = 2
        game.save(update_fields=['reservation_threshold'])
        game.add_player('Ania')

        board = self.client.get(reverse('boards:board', args=[self.event.pk]))
        detail = self.client.get(reverse('boards:game_detail', args=[game.pk]))

        self.assertContains(board, 'Do rezerwacji brakuje 1 os. (zapisanych 1/2).')
        self.assertContains(detail, 'Do rezerwacji brakuje 1 os. (zapisanych 1/2).')

    def test_board_shows_finished_badge_for_finished_session(self):
        session = self._session(timedelta(hours=-2), timedelta(hours=-1))
        self._game(session)

        response = self.client.get(reverse('boards:board', args=[self.event.pk]))

        self.assertContains(response, 'Zapisy zakończone')

    def test_event_list_marks_ended_event_as_archive_and_sorts_after_current(self):
        ended = Event.objects.create(name='Po terminie')
        EventSession.objects.create(
            event=ended,
            start_datetime=timezone.now() - timedelta(hours=2),
            end_datetime=timezone.now() - timedelta(hours=1),
        )
        current = Event.objects.create(name='Aktualne')
        EventSession.objects.create(
            event=current,
            start_datetime=timezone.now() + timedelta(hours=1),
            end_datetime=timezone.now() + timedelta(hours=2),
        )

        response = self.client.get(reverse('boards:index'))

        names = [event.name for event in response.context['events']]
        self.assertLess(names.index(current.name), names.index(ended.name))
        self.assertContains(response, '<span class="badge badge-ghost">archiwum</span>', count=1)

    def test_admin_event_list_shows_in_archive_column(self):
        user = get_user_model().objects.create_superuser('admin', 'a@example.com', 'password')
        self.client.force_login(user)
        session = self._session(timedelta(hours=-2), timedelta(hours=-1))
        self._game(session)

        response = self.client.get(reverse('admin:boards_event_changelist'))

        self.assertContains(response, 'W archiwum')
        self.assertContains(response, 'icon-yes.svg')


class NameHidingTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Imiona')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=timezone.now() + timedelta(hours=1),
            end_datetime=timezone.now() + timedelta(hours=3),
        )
        self.table = GameTable.objects.create(
            session=self.session,
            table_number=3,
            host_name='Celina',
        )
        self.game = Game.objects.create(
            table=self.table,
            name='Gra',
            start_datetime=self.session.start_datetime,
            length_minutes=30,
            max_players=1,
            reservation_threshold=1,
            brings_name='Celina',
        )
        self.active = self.game.add_player('Ania')
        self.reserve = self.game.add_player('Bartek')
        self.assertTrue(self.reserve.is_reserve)

    def _board(self):
        return self.client.get(reverse('boards:board', args=[self.event.pk]))

    def _detail(self):
        return self.client.get(reverse('boards:game_detail', args=[self.game.pk]))

    def _assert_hidden(self, response):
        for name in ('Ania', 'Bartek', 'Celina'):
            self.assertNotContains(response, name)
        for masked in ('A***', 'B***', 'C***'):
            self.assertContains(response, masked)

    def test_mask_name(self):
        self.assertEqual(mask_name('Ania'), 'A***')
        self.assertEqual(mask_name('  ola '), 'o***')
        self.assertEqual(mask_name('Łukasz'), 'Ł***')
        self.assertEqual(mask_name(''), '')
        self.assertEqual(mask_name(None), '')

    def test_hide_name_filter(self):
        self.assertEqual(hide_name('Ania', True), 'A***')
        self.assertEqual(hide_name('Ania', False), 'Ania')

    def test_archived_event_hides_names_on_board_and_detail(self):
        self.event.is_archived = True
        self.event.save(update_fields=['is_archived'])

        self._assert_hidden(self._board())
        self._assert_hidden(self._detail())
        self.assertTrue(Player.objects.filter(name='Ania').exists())
        self.assertTrue(Player.objects.filter(name='Bartek').exists())

    def test_event_ended_by_last_session_hides_names(self):
        ended = Event.objects.create(name='Po terminie')
        session = EventSession.objects.create(
            event=ended,
            start_datetime=timezone.now() - timedelta(hours=2),
            end_datetime=timezone.now() - timedelta(hours=1),
        )
        table = GameTable.objects.create(session=session, table_number=3, host_name='Celina')
        game = Game.objects.create(
            table=table,
            name='Gra',
            start_datetime=session.start_datetime,
            length_minutes=30,
            max_players=1,
            brings_name='Celina',
        )
        game.add_player('Ania')
        game.add_player('Bartek')

        self._assert_hidden(self.client.get(reverse('boards:board', args=[ended.pk])))
        self._assert_hidden(self.client.get(reverse('boards:game_detail', args=[game.pk])))

    def test_open_event_shows_full_names(self):
        for response in (self._board(), self._detail()):
            self.assertContains(response, 'Ania')
            self.assertContains(response, 'Bartek')
            self.assertContains(response, 'Celina')
            self.assertNotContains(response, 'A***')

    def test_reservation_hint_with_name_disappears_when_closed(self):
        event = Event.objects.create(name='Konflikt')
        session = EventSession.objects.create(
            event=event,
            start_datetime=timezone.now() + timedelta(hours=1),
            end_datetime=timezone.now() + timedelta(hours=3),
        )
        first_table = GameTable.objects.create(session=session, table_number=3)
        first = Game.objects.create(
            table=first_table,
            name='Pierwsza',
            start_datetime=session.start_datetime,
            length_minutes=60,
            max_players=4,
            reservation_threshold=1,
        )
        first.add_player('Ania')
        second_table = GameTable.objects.create(session=session, table_number=4)
        second = Game.objects.create(
            table=second_table,
            name='Druga',
            start_datetime=session.start_datetime,
            length_minutes=60,
            max_players=4,
            reservation_threshold=1,
        )
        second.add_player('Ania')
        second.refresh_from_db()
        self.assertIn('Ania', second.reservation_hint)

        event.is_archived = True
        event.save(update_fields=['is_archived'])
        second = Game.objects.get(pk=second.pk)

        self.assertEqual(second.reservation_hint, '')
        self.assertNotContains(self.client.get(reverse('boards:board', args=[event.pk])), 'Ania')

    def test_admin_player_list_shows_full_names(self):
        self.event.is_archived = True
        self.event.save(update_fields=['is_archived'])
        user = get_user_model().objects.create_superuser('admin', 'a@example.com', 'password')
        self.client.force_login(user)

        response = self.client.get(reverse('admin:boards_player_changelist'))

        self.assertContains(response, 'Ania')
        self.assertContains(response, 'Bartek')
        self.assertNotContains(response, 'A***')

    def test_board_query_count_with_hidden_names_unchanged(self):
        self.event.is_archived = True
        self.event.save(update_fields=['is_archived'])
        self.client.get(reverse('boards:board', args=[self.event.pk]))

        with self.assertNumQueries(5):
            self.client.get(reverse('boards:board', args=[self.event.pk]))
