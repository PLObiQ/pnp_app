from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

SPONTANEOUS_TABLE_COUNT = 2
SPONTANEOUS_TABLE_NAME = 'Gry spontaniczne'
SPONTANEOUS_GAME_NAME = 'Gry spontaniczne'


def _local(value):
    if value is None:
        return None
    if timezone.is_aware(value):
        return timezone.localtime(value)
    return value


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
        dates = []
        for session in self.sessions.all():
            start = _local(session.start_datetime)
            end = _local(session.end_datetime)
            if start:
                dates.append(start.date())
            if end:
                dates.append(end.date())
        if not dates:
            return ''
        first = min(dates)
        last = max(dates)
        if first == last:
            return date_format(first, 'j E Y')
        return f'{date_format(first, "j E")} – {date_format(last, "j E Y")}'


class EventSession(models.Model):
    event = models.ForeignKey(Event, related_name='sessions', on_delete=models.CASCADE)
    name = models.CharField(max_length=120, blank=True)
    start_datetime = models.DateTimeField()
    end_datetime = models.DateTimeField()

    class Meta:
        ordering = ['start_datetime', 'pk']

    def __str__(self):
        return self.label

    def clean(self):
        super().clean()
        if not self.start_datetime or not self.end_datetime:
            return
        if self.end_datetime <= self.start_datetime:
            raise ValidationError({
                'end_datetime': 'Koniec sesji musi być późniejszy niż początek.'
            })
        if not self.event_id:
            return
        overlapping = EventSession.objects.filter(
            event_id=self.event_id,
            start_datetime__lt=self.end_datetime,
            end_datetime__gt=self.start_datetime,
        )
        if self.pk:
            overlapping = overlapping.exclude(pk=self.pk)
        if overlapping.exists():
            raise ValidationError(
                'Sesje tego wydarzenia nie mogą się nakładać czasowo.'
            )

    @property
    def label(self):
        start = _local(self.start_datetime)
        end = _local(self.end_datetime)
        if not start or not end:
            return 'Sesja'
        if start.date() == end.date():
            return f'{date_format(start, "l j E, H:i")} – {date_format(end, "H:i")}'
        return f'{date_format(start, "l j E, H:i")} – {date_format(end, "l j E, H:i")}'


class GameTable(models.Model):
    event = models.ForeignKey(Event, related_name='tables', on_delete=models.CASCADE)
    session = models.ForeignKey(EventSession, related_name='tables', on_delete=models.CASCADE)
    table_number = models.PositiveIntegerField()
    table_name = models.CharField(max_length=120, blank=True)
    host_name = models.CharField(max_length=120, blank=True)
    is_spontaneous = models.BooleanField(default=False)

    class Meta:
        ordering = ['table_number']
        constraints = [
            models.UniqueConstraint(
                fields=['session', 'table_number'],
                name='unique_table_number_per_session',
            )
        ]

    def __str__(self):
        return self.label

    def clean(self):
        super().clean()
        if not self.is_spontaneous or not self.session_id:
            return
        other_spontaneous = GameTable.objects.filter(
            session_id=self.session_id, is_spontaneous=True,
        )
        if self.pk:
            other_spontaneous = other_spontaneous.exclude(pk=self.pk)
        if other_spontaneous.count() >= SPONTANEOUS_TABLE_COUNT:
            raise ValidationError({
                'is_spontaneous': f'Na jedną sesję przypadają dokładnie {SPONTANEOUS_TABLE_COUNT} stoły spontaniczne.'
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
    min_players = models.PositiveIntegerField(null=True, blank=True)
    max_players = models.PositiveIntegerField(default=4)
    best_players = models.PositiveIntegerField(null=True, blank=True)
    bgg_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    reservation_threshold = models.PositiveIntegerField(null=True, blank=True)
    start_datetime = models.DateTimeField()
    thumbnail = models.URLField(blank=True)
    link = models.URLField(blank=True)
    brings_name = models.CharField(max_length=120, blank=True)
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['start_datetime', 'created_at']

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        errors = {}
        if self.length_minutes is not None and self.length_minutes <= 0:
            errors['length_minutes'] = 'Czas trwania gry musi być większy od zera.'
        if self.reservation_threshold is not None:
            if self.reservation_threshold < 1:
                errors['reservation_threshold'] = 'Próg rezerwacji musi wynosić co najmniej 1.'
            elif self.max_players and self.reservation_threshold > self.max_players:
                errors['reservation_threshold'] = 'Próg rezerwacji nie może przekraczać maksymalnej liczby graczy.'
        if (
            self.start_datetime
            and self.length_minutes
            and self.length_minutes > 0
            and self.table_id
        ):
            session = self.table.session
            game_end = self.start_datetime + timedelta(minutes=self.length_minutes)
            if self.start_datetime < session.start_datetime:
                errors['start_datetime'] = 'Gra nie może rozpocząć się przed sesją.'
            elif game_end > session.end_datetime:
                errors['start_datetime'] = 'Gra musi zakończyć się najpóźniej wraz z sesją.'
        if errors:
            raise ValidationError(errors)

    def get_absolute_url(self):
        return reverse('boards:game_detail', args=[self.pk])

    @property
    def end_datetime(self):
        if not self.start_datetime:
            return None
        return self.start_datetime + timedelta(minutes=self.length_minutes)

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


def next_table_number(session):
    used = set(session.tables.values_list('table_number', flat=True))
    number = 1
    while number in used:
        number += 1
    return number


def ensure_spontaneous_tables(session):
    with transaction.atomic():
        tables = list(
            session.tables.select_for_update()
            .filter(is_spontaneous=True)
            .order_by('table_number')
        )
        total_minutes = int(
            (session.end_datetime - session.start_datetime).total_seconds() // 60
        )
        game_length = min(60, total_minutes) if total_minutes > 0 else 1
        for table in tables:
            if not table.games.exists():
                Game.objects.create(
                    table=table,
                    name=SPONTANEOUS_GAME_NAME,
                    start_datetime=session.start_datetime,
                    length_minutes=game_length,
                    max_players=8,
                )
        missing = SPONTANEOUS_TABLE_COUNT - len(tables)
        for _ in range(max(missing, 0)):
            table = GameTable.objects.create(
                event=session.event,
                session=session,
                table_number=next_table_number(session),
                table_name=SPONTANEOUS_TABLE_NAME,
                is_spontaneous=True,
            )
            Game.objects.create(
                table=table,
                name=SPONTANEOUS_GAME_NAME,
                start_datetime=session.start_datetime,
                length_minutes=game_length,
                max_players=8,
            )
    return list(session.tables.filter(is_spontaneous=True).order_by('table_number'))
