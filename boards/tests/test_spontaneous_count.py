from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from boards.models import (
    Event,
    EventSession,
    Game,
    GameTable,
    plural_pl,
)
from boards.services.reservations import recompute_session_reservations

from .helpers import StaticFilesStorageMixin


class PluralAndFieldTests(TestCase):
    def test_plural_pl_forms(self):
        forms = {
            0: 'wiele',
            1: 'jeden',
            2: 'kilka',
            4: 'kilka',
            5: 'wiele',
            12: 'wiele',
            14: 'wiele',
            22: 'kilka',
            25: 'wiele',
        }
        for count, expected in forms.items():
            self.assertEqual(plural_pl(count, 'jeden', 'kilka', 'wiele'), expected)

    def test_event_defaults_and_validation(self):
        event = Event.objects.create(name='Domyślne')

        self.assertEqual(event.spontaneous_table_count, 2)
        event.spontaneous_table_count = 21
        with self.assertRaisesMessage(
            ValidationError,
            'Upewnij się, że ta wartość jest mniejsza lub równa 20.',
        ):
            event.full_clean()
        event.spontaneous_table_count = 2

    def test_database_constraints(self):
        event = Event.objects.create(name='Ograniczenia')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Event.objects.filter(pk=event.pk).update(spontaneous_table_count=21)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Event.objects.filter(pk=event.pk).update(
                physical_table_limit=1,
                spontaneous_table_count=2,
            )

    def test_unsaved_event_full_clean_returns_after_limit_check(self):
        event = Event(
            name='Niezapisane',
            physical_table_limit=4,
            spontaneous_table_count=2,
        )
        self.assertIsNone(event.full_clean())


class SpontaneousSessionTests(StaticFilesStorageMixin, TestCase):
    def make_session(self, event, start_delta, end_delta):
        now = timezone.now()
        return EventSession.objects.create(
            event=event,
            start_datetime=now + start_delta,
            end_datetime=now + end_delta,
        )

    def make_finished_session(self, event):
        session = self.make_session(event, timedelta(hours=1), timedelta(hours=2))
        now = timezone.now()
        EventSession.objects.filter(pk=session.pk).update(
            start_datetime=now - timedelta(hours=3),
            end_datetime=now - timedelta(hours=2),
        )
        session.refresh_from_db()
        return session

    def make_game(self, table, name, start):
        return Game.objects.create(
            table=table,
            name=name,
            start_datetime=start,
            length_minutes=60,
            max_players=4,
            reservation_threshold=1,
        )

    def spontaneous_tables(self, session):
        return list(
            GameTable.objects.filter(session=session, is_spontaneous=True).order_by('table_number')
        )

    def test_new_session_uses_event_spontaneous_count(self):
        event = Event.objects.create(name='Trzy', spontaneous_table_count=3)
        session = self.make_session(event, timedelta(hours=1), timedelta(hours=2))
        tables = self.spontaneous_tables(session)

        self.assertEqual(len(tables), 3)
        for table in tables:
            self.assertTrue(table.games.exists())

    def test_zero_spontaneous_event_renders_board_and_session_page(self):
        event = Event.objects.create(name='Zero', spontaneous_table_count=0)
        session = self.make_session(event, timedelta(hours=1), timedelta(hours=2))

        self.assertFalse(self.spontaneous_tables(session))
        response = self.client.get(reverse('boards:board', args=[event.pk]))
        self.assertEqual(response.status_code, 200)
        create_response = self.client.get(
            reverse('boards:create_table', args=[event.pk, session.pk])
        )
        self.assertEqual(create_response.status_code, 200)

    def test_increase_adds_tables_to_future_and_ongoing_but_not_finished(self):
        event = Event.objects.create(name='Zmiana', spontaneous_table_count=2)
        future = self.make_session(event, timedelta(hours=1), timedelta(hours=2))
        ongoing = self.make_session(event, timedelta(hours=-1), timedelta(hours=1))
        finished = self.make_finished_session(event)

        event.spontaneous_table_count = 4
        event.save()

        self.assertEqual(len(self.spontaneous_tables(future)), 4)
        self.assertEqual(len(self.spontaneous_tables(ongoing)), 4)
        self.assertEqual(len(self.spontaneous_tables(finished)), 2)

    def test_decrease_removes_highest_spontaneous_number_and_keeps_user_tables(self):
        event = Event.objects.create(name='Zmniejszenie', spontaneous_table_count=2)
        future = self.make_session(event, timedelta(hours=1), timedelta(hours=2))
        ongoing = self.make_session(event, timedelta(hours=-1), timedelta(hours=1))
        user_table = GameTable.objects.create(session=future, table_number=7)
        future_spontaneous = self.spontaneous_tables(future)
        ongoing_spontaneous = self.spontaneous_tables(ongoing)

        event.spontaneous_table_count = 1
        event.save()

        self.assertEqual(
            [table.pk for table in self.spontaneous_tables(future)],
            [future_spontaneous[0].pk],
        )
        self.assertEqual(
            [table.pk for table in self.spontaneous_tables(ongoing)],
            [ongoing_spontaneous[0].pk],
        )
        self.assertTrue(GameTable.objects.filter(pk=user_table.pk).exists())
        self.assertEqual(
            GameTable.objects.get(pk=user_table.pk).table_number,
            7,
        )

    def test_extra_spontaneous_table_validation_uses_event_count(self):
        event = Event.objects.create(name='Walidacja', spontaneous_table_count=3)
        session = self.make_session(event, timedelta(hours=1), timedelta(hours=2))
        extra = GameTable(
            session=session,
            table_number=99,
            is_spontaneous=True,
        )

        with self.assertRaisesMessage(
            ValidationError,
            'Ta sesja ma 3 stoliki spontaniczne — tyle ustawiono w wydarzeniu.',
        ):
            extra.full_clean()

    def test_finished_session_keeps_reservations_after_event_increase(self):
        event = Event.objects.create(
            name='Zakończona',
            physical_table_limit=4,
            spontaneous_table_count=2,
        )
        session = self.make_finished_session(event)
        start = session.start_datetime + timedelta(minutes=10)
        first_table = GameTable.objects.create(session=session, table_number=10)
        second_table = GameTable.objects.create(session=session, table_number=11)
        first = self.make_game(first_table, 'Pierwsza', start)
        second = self.make_game(second_table, 'Druga', start)
        first.add_player('Ala')
        second.add_player('Bob')
        self.assertTrue(Game.objects.get(pk=first.pk).is_reserved)
        self.assertTrue(Game.objects.get(pk=second.pk).is_reserved)

        event.spontaneous_table_count = 3
        event.save()
        recompute_session_reservations(session.pk)

        self.assertEqual(len(self.spontaneous_tables(session)), 2)
        self.assertTrue(Game.objects.get(pk=first.pk).is_reserved)
        self.assertTrue(Game.objects.get(pk=second.pk).is_reserved)


class EventAdminValidationTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            'admin',
            'admin@example.com',
            'password',
        )
        self.client.force_login(self.user)

    def make_event_with_peak(self, limit, spontaneous, peak, start_delta, end_delta):
        event = Event.objects.create(
            name='Admin',
            physical_table_limit=limit,
            spontaneous_table_count=spontaneous,
        )
        now = timezone.now()
        session = EventSession.objects.create(
            event=event,
            start_datetime=now + start_delta,
            end_datetime=now + end_delta,
        )
        start = session.start_datetime + timedelta(minutes=10)
        for index in range(peak):
            table = GameTable.objects.create(session=session, table_number=10 + index)
            game = Game.objects.create(
                table=table,
                name=f'Gra {index}',
                start_datetime=start,
                length_minutes=60,
                max_players=4,
                reservation_threshold=1,
            )
            game.add_player(f'Gracz{index}')
        return event, session

    def test_event_clean_rejects_too_many_spontaneous_in_open_sessions(self):
        for index, deltas in enumerate(
            [(timedelta(hours=1), timedelta(hours=2)), (timedelta(hours=-1), timedelta(hours=1))]
        ):
            with self.subTest(index=index):
                event, _ = self.make_event_with_peak(
                    limit=3,
                    spontaneous=2,
                    peak=1,
                    start_delta=deltas[0],
                    end_delta=deltas[1],
                )
                event.spontaneous_table_count = 3
                with self.assertRaisesMessage(
                    ValidationError,
                    'zarezerwowanych stolików naraz i 3 spontanicznych to więcej niż limit 3',
                ):
                    event.full_clean()

    def test_event_clean_ignores_finished_session(self):
        event, _ = self.make_event_with_peak(
            limit=3,
            spontaneous=2,
            peak=2,
            start_delta=timedelta(hours=-3),
            end_delta=timedelta(hours=-2),
        )
        event.spontaneous_table_count = 3
        self.assertIsNone(event.full_clean())
        event.save()
        self.assertEqual(event.spontaneous_table_count, 3)

    def test_event_clean_allows_reaching_limit_exactly(self):
        event, session = self.make_event_with_peak(
            limit=4,
            spontaneous=2,
            peak=1,
            start_delta=timedelta(hours=1),
            end_delta=timedelta(hours=2),
        )
        event.spontaneous_table_count = 3
        event.full_clean()
        event.save()

        self.assertEqual(
            GameTable.objects.filter(session=session, is_spontaneous=True).count(),
            3,
        )

    def test_event_clean_rejects_limit_below_spontaneous(self):
        event = Event.objects.create(name='Limit', physical_table_limit=4)
        event.physical_table_limit = 1
        with self.assertRaisesMessage(
            ValidationError,
            'Limit stolików fizycznych nie może być mniejszy niż liczba '
            'stolików spontanicznych (2).',
        ):
            event.full_clean()

    def test_decreasing_spontaneous_promotes_waiting_game(self):
        event = Event.objects.create(
            name='Awans',
            physical_table_limit=3,
            spontaneous_table_count=2,
        )
        now = timezone.now()
        session = EventSession.objects.create(
            event=event,
            start_datetime=now + timedelta(hours=1),
            end_datetime=now + timedelta(hours=2),
        )
        start = session.start_datetime + timedelta(minutes=10)
        table = GameTable.objects.create(session=session, table_number=10)
        first = Game.objects.create(
            table=table,
            name='Pierwsza',
            start_datetime=start,
            length_minutes=60,
            max_players=4,
            reservation_threshold=1,
        )
        second = Game.objects.create(
            table=table,
            name='Druga',
            start_datetime=start,
            length_minutes=60,
            max_players=4,
            reservation_threshold=1,
        )
        first.add_player('Ala')
        second.add_player('Bob')
        self.assertFalse(Game.objects.get(pk=second.pk).is_reserved)

        event.spontaneous_table_count = 1
        event.save()

        self.assertTrue(Game.objects.get(pk=second.pk).is_reserved)

    def test_admin_form_shows_validation_message(self):
        event, session = self.make_event_with_peak(
            limit=3,
            spontaneous=2,
            peak=1,
            start_delta=timedelta(hours=1),
            end_delta=timedelta(hours=2),
        )
        url = reverse('admin:boards_event_change', args=[event.pk])
        local_start = timezone.localtime(session.start_datetime)
        local_end = timezone.localtime(session.end_datetime)
        payload = {
            'name': event.name,
            'is_archived': '',
            'physical_table_limit': '3',
            'spontaneous_table_count': '3',
            'sessions-TOTAL_FORMS': '1',
            'sessions-INITIAL_FORMS': '1',
            'sessions-MIN_NUM_FORMS': '0',
            'sessions-MAX_NUM_FORMS': '1000',
            'sessions-0-id': str(session.pk),
            'sessions-0-name': session.name,
            'sessions-0-start_datetime_0': local_start.date().isoformat(),
            'sessions-0-start_datetime_1': local_start.strftime('%H:%M:%S'),
            'sessions-0-end_datetime_0': local_end.date().isoformat(),
            'sessions-0-end_datetime_1': local_end.strftime('%H:%M:%S'),
            '_save': 'Zapisz',
        }

        response = self.client.post(url, payload)

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            'zarezerwowanych stolików naraz i 3 spontanicznych to więcej niż limit 3',
        )
        event.refresh_from_db()
        self.assertEqual(event.spontaneous_table_count, 2)
