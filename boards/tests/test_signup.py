from unittest.mock import patch

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from boards.models import (
    Event,
    EventSession,
    Game,
    GameTable,
    Player,
)

from .helpers import DAY_ONE, DAY_TWO, StaticFilesStorageMixin, aware


class GameSignupTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.event = Event.objects.create(name='Testowe granie')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table = GameTable.objects.create(
            session=self.session,
            table_number=3,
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
        self.assertEqual(self.game.active_count, 2)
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
        self.assertEqual(self.game.active_count, 2)

    def test_increasing_max_players_promotes_reserve(self):
        self.game.max_players = 1
        self.game.save(update_fields=['max_players'])
        self.game.add_player('Ala')
        reserve = self.game.add_player('Bob')

        self.game.max_players = 2
        self.game.save(update_fields=['max_players'])

        reserve.refresh_from_db()
        self.assertFalse(reserve.is_reserve)
        self.assertEqual(self.game.active_count, 2)

    def test_leave_active_without_reserves_keeps_seat_free(self):
        player = self.game.add_player('Ala')
        self.game.remove_player(player)
        self.assertEqual(self.game.active_count, 0)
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
        self.assertEqual(self.game.active_count, 1)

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
        self.assertEqual(self.game.active_count, 1)

    def test_join_view_adds_player_to_session(self):
        response = self.client.post(
            reverse('boards:join', args=[self.game.pk]),
            {'name': 'Ala', 'email': ''},
        )
        self.assertRedirects(response, self.game.get_absolute_url())
        self.assertEqual(self.game.players.count(), 1)
        self.assertIn(self.game.players.first().pk, self.client.session['player_ids'])

    def test_join_view_requires_name(self):
        response = self.client.post(
            reverse('boards:join', args=[self.game.pk]),
            {'name': ''},
            follow=True,
        )
        self.assertRedirects(response, self.game.get_absolute_url())
        self.assertEqual(self.game.players.count(), 0)
        self.assertContains(response, 'Podaj imię, żeby się zapisać.')

    def test_join_view_reports_invalid_email(self):
        response = self.client.post(
            reverse('boards:join', args=[self.game.pk]),
            {'name': 'Ala', 'email': 'zly-adres'},
            follow=True,
        )

        self.assertEqual(self.game.players.count(), 0)
        self.assertContains(response, 'Podaj poprawny adres e-mail.')

    def test_join_view_reports_too_long_name(self):
        response = self.client.post(
            reverse('boards:join', args=[self.game.pk]),
            {'name': 'x' * 121},
            follow=True,
        )

        self.assertEqual(self.game.players.count(), 0)
        self.assertContains(response, 'Imię może mieć maksymalnie 120 znaków.')

    def test_join_form_partial_is_used_on_board_and_detail(self):
        board_response = self.client.get(
            reverse('boards:board', args=[self.event.pk]),
        )
        detail_response = self.client.get(
            reverse('boards:game_detail', args=[self.game.pk]),
        )

        for response in (board_response, detail_response):
            self.assertTemplateUsed(response, 'boards/_join_form.html')
            self.assertContains(response, 'maxlength="120"')

    def test_join_view_redirects_to_safe_next_url(self):
        response = self.client.post(
            reverse('boards:join', args=[self.game.pk]),
            {'name': 'Ala', 'next': '/bezpieczny/'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/bezpieczny/')

    def test_join_view_reports_reserve_placement(self):
        self.game.max_players = 1
        self.game.save(update_fields=['max_players'])
        self.game.add_player('Ala')

        response = self.client.post(
            reverse('boards:join', args=[self.game.pk]),
            {'name': 'Bob'},
            follow=True,
        )

        self.assertContains(response, 'trafia na listę rezerwową')

    def test_join_view_keeps_existing_player_id_in_session(self):
        player = Player(pk=123, game=self.game, name='Ala')
        session = self.client.session
        session['player_ids'] = [123]
        session.save()

        with patch.object(Game, 'add_player', return_value=player):
            self.client.post(
                reverse('boards:join', args=[self.game.pk]),
                {'name': 'Ala'},
            )

        self.assertEqual(self.client.session['player_ids'], [123])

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
            session=self.session,
            table_number=4,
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
        with self.assertRaises(IntegrityError), transaction.atomic():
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

    def test_join_view_handles_duplicate_name_database_race(self):
        self.game.add_player('Ala')
        with patch.object(Game, '_player_name_exists', return_value=False):
            response = self.client.post(
                reverse('boards:join', args=[self.game.pk]),
                {'name': ' ala '},
                follow=True,
            )
        self.assertEqual(self.game.players.count(), 1)
        self.assertContains(
            response,
            'Osoba o tym imieniu jest już zapisana na tę grę.',
        )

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

    def test_index_query_count_is_constant(self):
        self.client.get(reverse('boards:index'))

        with self.assertNumQueries(2):
            self.client.get(reverse('boards:index'))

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


class SeatManagementTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='Miejsca')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table = GameTable.objects.create(
            session=self.session,
            table_number=3,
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
        self.assertEqual(self.game.active_count, 2)

    def test_removing_active_player_promotes_reserve(self):
        active = self.game.add_player('Ala')
        reserve = self.game.add_player('Bob')

        self.game.remove_player(active)

        reserve.refresh_from_db()
        self.assertFalse(reserve.is_reserve)
        self.assertEqual(self.game.active_count, 1)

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
        self.assertEqual(self.game.active_count, 2)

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
