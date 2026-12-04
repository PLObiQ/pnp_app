from datetime import date, datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .forms import CreateTableForm
from .models import Event, EventSession, Game, GameTable, Player

DAY_ONE = date(2026, 11, 20)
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
        self.event = Event.objects.create(name='Testowe granie')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table = GameTable.objects.create(
            event=self.event, session=self.session, table_number=1,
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


class ReservationStatusTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Statusy')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table = GameTable.objects.create(
            event=self.event, session=self.session, table_number=1,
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
            event=self.event, session=self.session, table_number=1,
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
            event=self.event, session=session, table_number=2,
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


class SpontaneousTableTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Spontaniczne')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 10),
            end_datetime=aware(DAY_ONE, 22),
        )

    def test_board_ensures_exactly_two_idempotent_spontaneous_tables(self):
        url = reverse('boards:board', args=[self.event.pk])
        self.client.get(url)
        self.client.get(url)
        tables = GameTable.objects.filter(session=self.session, is_spontaneous=True)
        self.assertEqual(tables.count(), 2)
        for table in tables:
            self.assertEqual(table.games.count(), 1)
            game = table.games.first()
            self.assertTrue(game.is_reserved)
            self.assertEqual(game.status_label, 'Spontaniczny · bez zapisów')
            self.assertEqual(game.start_datetime, self.session.start_datetime)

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
            event=self.event, session=self.session, table_number=1, is_spontaneous=True,
        )
        GameTable.objects.create(
            event=self.event, session=self.session, table_number=2, is_spontaneous=True,
        )
        third = GameTable(
            event=self.event, session=self.session, table_number=3, is_spontaneous=True,
        )
        with self.assertRaises(ValidationError):
            third.full_clean()


class CreateTableTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Tworzenie')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        GameTable.objects.create(
            event=self.event, session=self.session, table_number=1,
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
        self.assertEqual(table.table_number, 2)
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


class BoardGroupingTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Grupowanie')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.reserved_table = GameTable.objects.create(
            event=self.event, session=self.session, table_number=1,
        )
        self.virtual_table = GameTable.objects.create(
            event=self.event, session=self.session, table_number=2,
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
