from unittest.mock import patch

from django.contrib.messages import get_messages
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from boards.models import (
    NAME_CONFLICT_JOIN_MESSAGE,
    RESERVATION_BLOCK_LIMIT,
    RESERVATION_BLOCK_MESSAGES,
    RESERVATION_BLOCK_NAME,
    Event,
    EventSession,
    Game,
    GameTable,
    Player,
    promote_reserve_after_player_delete,
    recompute_after_game_delete,
    recompute_after_player_save,
)
from boards.services.reservations import peak_overlap, recompute_session_reservations

from .helpers import DAY_ONE, StaticFilesStorageMixin, aware


class ReservationTestMixin:
    def make_session(self, limit=None):
        self.event = Event.objects.create(name='Rezerwacje', physical_table_limit=limit)
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table = GameTable.objects.create(session=self.session, table_number=3)

    def make_game(
        self,
        name='Gra',
        start_hour=18,
        length=120,
        threshold=1,
        max_players=4,
        table=None,
    ):
        return Game.objects.create(
            table=table or self.table,
            name=name,
            start_datetime=aware(DAY_ONE, start_hour),
            length_minutes=length,
            max_players=max_players,
            reservation_threshold=threshold,
        )


class ReservationEngineTests(ReservationTestMixin, StaticFilesStorageMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.make_session()

    def test_without_limit_reaching_threshold_reserves_game(self):
        game = self.make_game(threshold=2)

        game.add_player('Ala')
        self.assertFalse(game.is_reserved)
        game.add_player('Bob')

        self.assertTrue(game.is_reserved)
        self.assertIsNotNone(game.threshold_reached_at)

    def test_limit_blocks_second_overlapping_game(self):
        self.event.physical_table_limit = 3
        self.event.save()
        first = self.make_game(name='Pierwsza')
        second = self.make_game(name='Druga')

        first.add_player('Ala')
        second.add_player('Bob')

        self.assertTrue(first.is_reserved)
        self.assertFalse(second.is_reserved)
        self.assertEqual(second.reservation_block, RESERVATION_BLOCK_LIMIT)
        self.assertEqual(second.status_label, 'Wirtualny · czeka na stolik')
        self.assertEqual(
            second.reservation_hint, RESERVATION_BLOCK_MESSAGES[RESERVATION_BLOCK_LIMIT]
        )

    def test_touching_games_both_reserved(self):
        self.event.physical_table_limit = 3
        self.event.save()
        first = self.make_game(name='Pierwsza', start_hour=18, length=120)
        second = self.make_game(name='Druga', start_hour=20, length=120)

        first.add_player('Ala')
        second.add_player('Bob')

        self.assertTrue(first.is_reserved)
        self.assertTrue(second.is_reserved)

    def test_release_promotes_waiting_game_and_clears_state(self):
        self.event.physical_table_limit = 3
        self.event.save()
        first = self.make_game(name='Pierwsza', threshold=2)
        second = self.make_game(name='Druga')
        ala = first.add_player('Ala')
        first.add_player('Bob')
        second.add_player('Cela')
        self.assertEqual(second.reservation_block, RESERVATION_BLOCK_LIMIT)

        first.remove_player(ala)

        second.refresh_from_db()
        self.assertTrue(second.is_reserved)
        self.assertEqual(second.reservation_block, '')
        self.assertIsNone(first.threshold_reached_at)

    def test_queue_advances_in_order_of_reaching_threshold(self):
        self.event.physical_table_limit = 3
        self.event.save()
        first = self.make_game(name='Pierwsza')
        second = self.make_game(name='Druga')
        third = self.make_game(name='Trzecia')
        ala = first.add_player('Ala')
        second.add_player('Bob')
        third.add_player('Cela')

        first.remove_player(ala)
        second.refresh_from_db()
        third.refresh_from_db()
        self.assertTrue(second.is_reserved)
        self.assertFalse(third.is_reserved)

        bob = second.active_players.get()
        second.remove_player(bob)
        third.refresh_from_db()
        self.assertTrue(third.is_reserved)

    def test_stability_keeps_earlier_later_reserved_game_on_limit(self):
        self.event.physical_table_limit = 4
        self.event.save()
        first = self.make_game(name='Pierwsza')
        second = self.make_game(name='Druga')
        third = self.make_game(name='Trzecia')
        first.add_player('Ania')
        first.add_player('Bob')
        second.add_player('Ania')
        third.add_player('Cela')
        second.refresh_from_db()
        self.assertEqual(second.reservation_block, RESERVATION_BLOCK_NAME)
        self.assertTrue(third.is_reserved)

        ania = first.players.get(name='Ania')
        first.remove_player(ania)

        first.refresh_from_db()
        second.refresh_from_db()
        third.refresh_from_db()
        self.assertTrue(first.is_reserved)
        self.assertTrue(third.is_reserved)
        self.assertFalse(second.is_reserved)
        self.assertEqual(second.reservation_block, RESERVATION_BLOCK_LIMIT)

    def test_name_conflict_blocks_overlapping_game_with_detail(self):
        first = self.make_game(name='Pierwsza')
        second = self.make_game(name='Druga')
        first.add_player('Ania')
        second.add_player('ANIA ')

        second.refresh_from_db()
        self.assertFalse(second.is_reserved)
        self.assertEqual(second.reservation_block, RESERVATION_BLOCK_NAME)
        self.assertEqual(second.status_label, 'Wirtualny · konflikt zapisów')
        self.assertEqual(
            second.reservation_block_detail,
            f'Ania ({first.table.label} · Pierwsza)',
        )
        self.assertIn('Ania', second.reservation_hint)
        self.assertIn('Pierwsza', second.reservation_hint)

    def test_name_conflict_ignores_non_overlapping_games(self):
        first = self.make_game(name='Pierwsza', start_hour=18, length=60)
        second = self.make_game(name='Druga', start_hour=19, length=60)
        first.add_player('Ania')
        second.add_player('Ania')

        self.assertTrue(first.is_reserved)
        self.assertTrue(second.is_reserved)

    def test_leaving_blocking_game_promotes_conflicted_game(self):
        first = self.make_game(name='Pierwsza')
        second = self.make_game(name='Druga')
        ania = first.add_player('Ania')
        second.add_player('Ania')
        second.refresh_from_db()
        self.assertEqual(second.reservation_block, RESERVATION_BLOCK_NAME)

        first.remove_player(ania)

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_reserved)
        self.assertTrue(second.is_reserved)

    def test_leaving_conflicted_game_after_conflict_clears_reserves_it(self):
        first = self.make_game(name='Pierwsza')
        second = self.make_game(name='Druga')
        first.add_player('Ania')
        ania = second.add_player('Ania')
        second.add_player('Darek')
        second.refresh_from_db()
        self.assertEqual(second.reservation_block, RESERVATION_BLOCK_NAME)

        second.remove_player(ania)

        second.refresh_from_db()
        self.assertTrue(first.is_reserved)
        self.assertTrue(second.is_reserved)

    def test_reserve_player_name_also_blocks_other_game(self):
        first = self.make_game(name='Pierwsza', max_players=1)
        second = self.make_game(name='Druga')
        first.add_player('Bob')
        first.add_player('Ania')
        second.add_player('Ania')

        second.refresh_from_db()
        self.assertFalse(second.is_reserved)
        self.assertEqual(second.reservation_block, RESERVATION_BLOCK_NAME)

    def test_game_without_threshold_is_never_candidate(self):
        game = self.make_game(name='Bez progu', threshold=None)
        game.add_player('Ala')
        game.add_player('Bob')

        self.assertFalse(game.is_reserved)
        self.assertEqual(
            game.reservation_hint, 'Ten stolik nie ma progu rezerwacji, więc pozostaje wirtualny.'
        )
        self.assertEqual(game.status_label, 'Wirtualny')

    def test_missing_players_hint(self):
        game = self.make_game(threshold=2)
        game.add_player('Ala')

        self.assertEqual(
            game.reservation_hint,
            'Do rezerwacji brakuje 1 os. (zapisanych 1/2).',
        )

    def test_reserved_and_spontaneous_games_have_empty_hint(self):
        game = self.make_game()
        game.add_player('Ala')
        spontaneous = Game.objects.filter(table__is_spontaneous=True).first()

        self.assertTrue(game.is_reserved)
        self.assertEqual(game.reservation_hint, '')
        self.assertEqual(spontaneous.reservation_hint, '')

    def test_delete_game_or_table_promotes_waiting_game(self):
        self.event.physical_table_limit = 3
        self.event.save()
        first = self.make_game(name='Pierwsza')
        second = self.make_game(name='Druga')
        first.add_player('Ala')
        second.add_player('Bob')
        self.assertEqual(second.reservation_block, RESERVATION_BLOCK_LIMIT)

        first.delete()

        second.refresh_from_db()
        self.assertTrue(second.is_reserved)

    def test_delete_table_promotes_waiting_game(self):
        self.event.physical_table_limit = 3
        self.event.save()
        first_table = GameTable.objects.create(session=self.session, table_number=4)
        first = self.make_game(name='Pierwsza', table=first_table)
        second = self.make_game(name='Druga')
        first.add_player('Ala')
        second.add_player('Bob')
        self.assertEqual(second.reservation_block, RESERVATION_BLOCK_LIMIT)

        first_table.delete()

        second.refresh_from_db()
        self.assertTrue(second.is_reserved)

    def test_event_limit_validation_and_advance_after_increase(self):
        self.event.physical_table_limit = 1
        with self.assertRaisesMessage(
            ValidationError,
            'Limit stolików fizycznych nie może być mniejszy niż liczba '
            'stolików spontanicznych (2).',
        ):
            self.event.full_clean()

        self.event.physical_table_limit = None
        self.event.full_clean()
        self.event.physical_table_limit = 3
        self.event.save()
        first = self.make_game(name='Pierwsza')
        second = self.make_game(name='Druga')
        first.add_player('Ala')
        second.add_player('Bob')
        self.assertFalse(second.is_reserved)

        self.event.physical_table_limit = 2
        with self.assertRaisesMessage(
            ValidationError,
            'zarezerwowanych stolików naraz i 2 spontanicznych to więcej niż limit 2',
        ):
            self.event.full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Event.objects.filter(pk=self.event.pk).update(physical_table_limit=1)

        self.event.physical_table_limit = 4
        self.event.save()

        second.refresh_from_db()
        self.assertTrue(second.is_reserved)

    def test_peak_overlap_and_missing_session(self):
        self.assertEqual(peak_overlap([]), 0)
        self.assertIsNone(recompute_session_reservations(999999))

    def test_raw_player_save_and_fallback_hint(self):
        game = self.make_game()
        player = Player(game=game, name='Ala', created_at=timezone.now())
        player.save_base(raw=True, using='default')

        player.refresh_from_db()
        self.assertFalse(player.is_reserve)
        game.refresh_from_db()
        game.reservation_block = RESERVATION_BLOCK_NAME
        game.reservation_block_detail = ''
        game.save(update_fields=['reservation_block', 'reservation_block_detail'])
        self.assertEqual(game.reservation_hint, '')

    def test_event_clean_without_limit_returns_early(self):
        self.assertIsNone(self.event.full_clean())
        empty = Event.objects.create(name='Pusty limit', physical_table_limit=4)
        self.assertIsNone(empty.full_clean())
        empty_session = EventSession.objects.create(
            event=empty,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.assertIsNone(empty.full_clean())
        self.assertTrue(empty_session.pk)

    def test_signal_edge_cases(self):
        orphan = Player(game_id=999999, name='Ala')
        recompute_after_player_save(Player, orphan)
        promote_reserve_after_player_delete(Player, Player(name='Bez gry'))
        with patch(
            'boards.services.reservations.session_id_for_game',
            return_value=self.session.pk,
        ):
            promote_reserve_after_player_delete(Player, orphan)
        recompute_after_game_delete(Game, Game(table_id=999999))


class JoinConflictTests(ReservationTestMixin, StaticFilesStorageMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.make_session()

    def _post_join(self, game, name):
        return self.client.post(
            reverse('boards:join', args=[game.pk]),
            {'name': name, 'email': ''},
        )

    def test_join_reserved_game_rejects_conflicting_name(self):
        first = self.make_game(name='Pierwsza')
        second = self.make_game(name='Druga')
        first.add_player('Ania')
        second.add_player('Bob')

        response = self._post_join(second, 'Ania')

        self.assertRedirects(response, second.get_absolute_url())
        self.assertFalse(second.players.filter(normalized_name='ania').exists())
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertIn(NAME_CONFLICT_JOIN_MESSAGE, messages)

    def test_join_full_reserved_game_rejects_conflicting_name(self):
        first = self.make_game(name='Pierwsza')
        second = self.make_game(name='Druga', max_players=1)
        first.add_player('Ania')
        second.add_player('Bob')

        response = self._post_join(second, 'Ania')

        self.assertFalse(second.players.filter(normalized_name='ania').exists())
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertIn(NAME_CONFLICT_JOIN_MESSAGE, messages)

    def test_join_virtual_game_then_shows_conflict_message(self):
        first = self.make_game(name='Pierwsza')
        second = self.make_game(name='Druga', threshold=2)
        first.add_player('Ania')
        second.add_player('Bob')

        response = self._post_join(second, 'Ania')

        second.refresh_from_db()
        self.assertTrue(second.players.filter(normalized_name='ania').exists())
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertIn(second.reservation_hint, messages)

    def test_join_reaching_threshold_at_limit_shows_limit_message(self):
        self.event.physical_table_limit = 3
        self.event.save()
        first = self.make_game(name='Pierwsza')
        second = self.make_game(name='Druga')
        first.add_player('Ania')

        response = self._post_join(second, 'Bob')

        second.refresh_from_db()
        self.assertEqual(second.reservation_block, RESERVATION_BLOCK_LIMIT)
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertIn(second.reservation_hint, messages)
