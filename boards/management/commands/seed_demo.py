from datetime import time, timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from boards.models import Event, EventDay, Game, GameTable, Player, ensure_spontaneous_tables


class Command(BaseCommand):
    help = 'Tworzy przykładowe wydarzenie z dniami, stołami, grami i zapisami.'

    def add_arguments(self, parser):
        parser.add_argument('--reset', action='store_true', help='Usuwa istniejące wydarzenia przed seedowaniem.')

    def handle(self, *args, **options):
        if options['reset']:
            Event.objects.all().delete()

        if Event.objects.exists():
            self.stdout.write(self.style.WARNING('Wydarzenia już istnieją. Użyj --reset, aby je nadpisać.'))
            return

        today = timezone.localdate()
        event = Event.objects.create(name='Klubowy wieczór planszowy')
        day_one = EventDay.objects.create(
            event=event,
            day_index=1,
            day_date=today,
            day_name='Piątek',
            start_time=time(17, 0),
            end_time=time(23, 0),
        )
        day_two = EventDay.objects.create(
            event=event,
            day_index=2,
            day_date=today + timedelta(days=1),
            day_name='Sobota',
            start_time=time(11, 0),
            end_time=time(23, 0),
        )

        table_one = GameTable.objects.create(event=event, day=day_one, table_number=1, table_name='Strefa euro', host_name='Marcin')
        table_two = GameTable.objects.create(event=event, day=day_one, table_number=2, host_name='Kuba')
        GameTable.objects.create(event=event, day=day_two, table_number=1, table_name='Ciężkie tytuły')

        carcassonne = Game.objects.create(
            table=table_one,
            name='Carcassonne',
            start_time=time(17, 30),
            length_minutes=45,
            weight=1.9,
            max_players=5,
            reservation_threshold=3,
            brings_name='Marcin',
            comment='Spokojna rozgrywka na start wieczoru.',
        )
        for name in ['Ania', 'Piotr', 'Kasia']:
            Player.objects.create(game=carcassonne, name=name)

        azul = Game.objects.create(
            table=table_one,
            name='Azul',
            start_time=time(18, 30),
            length_minutes=40,
            weight=2.0,
            max_players=4,
            reservation_threshold=4,
            brings_name='Ola',
        )
        for name in ['Marek', 'Zosia', 'Tomek', 'Ewa']:
            Player.objects.create(game=azul, name=name)
        Player.objects.create(game=azul, name='Bartek', is_reserve=True)

        brass = Game.objects.create(
            table=table_two,
            name='Brass: Birmingham',
            start_time=time(19, 0),
            length_minutes=150,
            weight=4.0,
            max_players=4,
            reservation_threshold=3,
            brings_name='Kuba',
            comment='Gramy z pełnymi zasadami. Warto znać podstawy.',
        )
        for name in ['Kuba', 'Ala']:
            Player.objects.create(game=brass, name=name)

        ensure_spontaneous_tables(day_one)
        ensure_spontaneous_tables(day_two)

        self.stdout.write(self.style.SUCCESS(f'Utworzono wydarzenie „{event.name}” z 2 dniami i stołami.'))
