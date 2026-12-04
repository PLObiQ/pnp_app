from datetime import time

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.urls import reverse
from django.utils.formats import date_format

SPONTANEOUS_TABLE_COUNT = 2
SPONTANEOUS_TABLE_NAME = 'Gry spontaniczne'
SPONTANEOUS_GAME_NAME = 'Gry spontaniczne'


class Event(models.Model):
    name = models.CharField(max_length=200)
    is_archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('boards:board', args=[self.pk])

    @property
    def date_label(self):
        dates = [day.day_date for day in self.days.all() if day.day_date]
        if not dates:
            return ''
        first = min(dates)
        last = max(dates)
        if first == last:
            return date_format(first, 'j E Y')
        return f'{date_format(first, "j E")} – {date_format(last, "j E Y")}'


class EventDay(models.Model):
    event = models.ForeignKey(Event, related_name='days', on_delete=models.CASCADE)
    day_index = models.PositiveIntegerField()
    day_date = models.DateField(null=True, blank=True)
    day_name = models.CharField(max_length=120, blank=True)
    start_time = models.TimeField(default=time(10, 0))
    end_time = models.TimeField(default=time(22, 0))

    class Meta:
        ordering = ['day_index']
        constraints = [
            models.UniqueConstraint(fields=['event', 'day_index'], name='unique_day_index_per_event')
        ]

    def __str__(self):
        return self.label

    @property
    def label(self):
        if self.day_name:
            return self.day_name
        if self.day_date:
            return self.day_date.strftime('%d.%m')
        return f'Dzień {self.day_index}'


class GameTable(models.Model):
    event = models.ForeignKey(Event, related_name='tables', on_delete=models.CASCADE)
    day = models.ForeignKey(EventDay, related_name='tables', on_delete=models.CASCADE)
    table_number = models.PositiveIntegerField()
    table_name = models.CharField(max_length=120, blank=True)
    host_name = models.CharField(max_length=120, blank=True)
    is_spontaneous = models.BooleanField(default=False)

    class Meta:
        ordering = ['table_number']
        constraints = [
            models.UniqueConstraint(fields=['day', 'table_number'], name='unique_table_number_per_day')
        ]

    def __str__(self):
        return self.label

    def clean(self):
        super().clean()
        if not self.is_spontaneous or not self.day_id:
            return
        other_spontaneous = GameTable.objects.filter(day_id=self.day_id, is_spontaneous=True)
        if self.pk:
            other_spontaneous = other_spontaneous.exclude(pk=self.pk)
        if other_spontaneous.count() >= SPONTANEOUS_TABLE_COUNT:
            raise ValidationError({
                'is_spontaneous': f'Na jeden dzień przypadają dokładnie {SPONTANEOUS_TABLE_COUNT} stoły spontaniczne.'
            })

    @property
    def label(self):
        if self.table_name:
            return f'Stół {self.table_number} · {self.table_name}'
        return f'Stół {self.table_number}'


class Game(models.Model):
    table = models.ForeignKey(GameTable, related_name='games', on_delete=models.CASCADE)
    name = models.CharField(max_length=200)
    length_minutes = models.PositiveIntegerField(default=60)
    weight = models.FloatField(default=1)
    max_players = models.PositiveIntegerField(default=4)
    reservation_threshold = models.PositiveIntegerField(null=True, blank=True)
    start_time = models.TimeField()
    thumbnail = models.URLField(blank=True)
    link = models.URLField(blank=True)
    brings_name = models.CharField(max_length=120, blank=True)
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['start_time', 'created_at']

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if self.reservation_threshold is None:
            return
        if self.reservation_threshold < 1:
            raise ValidationError({
                'reservation_threshold': 'Próg rezerwacji musi wynosić co najmniej 1.'
            })
        if self.max_players and self.reservation_threshold > self.max_players:
            raise ValidationError({
                'reservation_threshold': 'Próg rezerwacji nie może przekraczać maksymalnej liczby graczy.'
            })

    def get_absolute_url(self):
        return reverse('boards:game_detail', args=[self.pk])

    @property
    def active_players(self):
        return self.players.filter(is_reserve=False)

    @property
    def reserve_players(self):
        return self.players.filter(is_reserve=True)

    @property
    def active_count(self):
        annotated = getattr(self, 'active_count_annotated', None)
        if annotated is not None:
            return annotated
        return self.active_players.count()

    @property
    def seats_taken(self):
        return self.active_count

    @property
    def is_spontaneous(self):
        return self.table.is_spontaneous

    @property
    def is_reserved(self):
        if self.is_spontaneous:
            return True
        if self.reservation_threshold is None:
            return False
        return self.active_count >= self.reservation_threshold

    @property
    def is_virtual(self):
        return not self.is_reserved

    @property
    def players_to_reservation(self):
        if self.reservation_threshold is None:
            return 0
        return max(self.reservation_threshold - self.active_count, 0)

    @property
    def display_group(self):
        if self.is_spontaneous:
            return 'spontaneous'
        return 'reserved' if self.is_reserved else 'virtual'

    @property
    def status_label(self):
        if self.is_spontaneous:
            return 'Spontaniczny · bez zapisów'
        return 'Zarezerwowany' if self.is_reserved else 'Wirtualny'

    @property
    def free_seats(self):
        return max(self.max_players - self.seats_taken, 0)

    @property
    def is_full(self):
        return self.seats_taken >= self.max_players

    @property
    def free_seats_range(self):
        return range(self.free_seats)

    def add_player(self, name, email=''):
        with transaction.atomic():
            game = Game.objects.select_for_update().get(pk=self.pk)
            is_reserve = game.active_players.count() >= game.max_players
            return Player.objects.create(
                game=game,
                name=name,
                email=email,
                is_reserve=is_reserve,
            )

    def remove_player(self, player):
        with transaction.atomic():
            game = Game.objects.select_for_update().get(pk=self.pk)
            was_active = not player.is_reserve
            player.delete()
            if was_active:
                next_player = game.reserve_players.order_by('created_at', 'pk').first()
                if next_player:
                    next_player.is_reserve = False
                    next_player.save(update_fields=['is_reserve'])


class Player(models.Model):
    game = models.ForeignKey(Game, related_name='players', on_delete=models.CASCADE)
    name = models.CharField(max_length=120)
    email = models.EmailField(blank=True)
    is_reserve = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'pk']

    def __str__(self):
        return self.name


def next_table_number(day):
    used = set(day.tables.values_list('table_number', flat=True))
    number = 1
    while number in used:
        number += 1
    return number


def ensure_spontaneous_tables(day):
    with transaction.atomic():
        tables = list(day.tables.select_for_update().filter(is_spontaneous=True).order_by('table_number'))
        for table in tables:
            if not table.games.exists():
                Game.objects.create(
                    table=table,
                    name=SPONTANEOUS_GAME_NAME,
                    start_time=day.start_time,
                    length_minutes=60,
                    max_players=8,
                )
        missing = SPONTANEOUS_TABLE_COUNT - len(tables)
        for _ in range(max(missing, 0)):
            table = GameTable.objects.create(
                event=day.event,
                day=day,
                table_number=next_table_number(day),
                table_name=SPONTANEOUS_TABLE_NAME,
                is_spontaneous=True,
            )
            Game.objects.create(
                table=table,
                name=SPONTANEOUS_GAME_NAME,
                start_time=day.start_time,
                length_minutes=60,
                max_players=8,
            )
    return list(day.tables.filter(is_spontaneous=True).order_by('table_number'))
