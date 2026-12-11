from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator, MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models.functions import Length
from django.db.models.lookups import LessThanOrEqual
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

GAME_MIN_LENGTH_MINUTES = 5
GAME_MAX_LENGTH_MINUTES = 1440
GAME_MIN_PLAYERS = 1
GAME_MAX_PLAYERS = 99
GAME_COMMENT_MAX_LENGTH = 2000

SPONTANEOUS_TABLE_COUNT = 2
SPONTANEOUS_TABLE_NAME = 'Gry spontaniczne'
SPONTANEOUS_GAME_NAME = 'Gry spontaniczne'


def _local(value):
    if value is None:
        return None
    if timezone.is_aware(value):
        return timezone.localtime(value)
    return value


def game_schedule_error(start_datetime, length_minutes, session):
    """Zwróć błąd, gdy gra nie mieści się w sesji.

    Niezmiennik: koniec gry nie przekracza końca sesji; przechwytywany jest
    też OverflowError przy skrajnych datach.
    """
    if not start_datetime or not length_minutes or session is None:
        return None
    if start_datetime < session.start_datetime:
        return 'start_datetime', 'Gra nie może rozpocząć się przed sesją.'
    try:
        game_end = start_datetime + timedelta(minutes=length_minutes)
    except OverflowError:
        return 'start_datetime', 'Gra musi zakończyć się najpóźniej wraz z sesją.'
    if game_end > session.end_datetime:
        return 'start_datetime', 'Gra musi zakończyć się najpóźniej wraz z sesją.'
    return None


def game_validation_errors(game, session=None):
    """Return field errors for rules shared by the model and the form."""
    errors = {}
    if game.min_players and game.max_players and game.min_players > game.max_players:
        errors['min_players'] = 'Minimalna liczba graczy nie może przekraczać maksymalnej.'
    if game.reservation_threshold is None and game.best_players and game.max_players:
        game.reservation_threshold = min(game.best_players, game.max_players)
    if game.reservation_threshold is not None:
        if game.reservation_threshold < 1:
            errors['reservation_threshold'] = 'Próg rezerwacji musi wynosić co najmniej 1.'
        elif game.max_players and game.reservation_threshold > game.max_players:
            errors['reservation_threshold'] = (
                'Próg rezerwacji nie może przekraczać maksymalnej liczby graczy.'
            )
    if game.pk and game.max_players is not None:
        active_count = game.active_players.count()
        if active_count > game.max_players:
            errors['max_players'] = (
                'Nie można zmniejszyć limitu miejsc poniżej liczby '
                f'zapisanych graczy ({active_count}).'
            )
    schedule_error = game_schedule_error(
        game.start_datetime,
        game.length_minutes,
        session,
    )
    if schedule_error:
        errors[schedule_error[0]] = schedule_error[1]
    return errors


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
            dates.append(start.date())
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

    def save(self, *args, **kwargs):
        """Save the session and make sure its spontaneous tables exist."""
        super().save(*args, **kwargs)
        ensure_spontaneous_tables(self)

    def clean(self):
        super().clean()
        if not self.start_datetime or not self.end_datetime:
            return
        if self.end_datetime <= self.start_datetime:
            raise ValidationError(
                {'end_datetime': 'Koniec sesji musi być późniejszy niż początek.'}
            )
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
            raise ValidationError('Sesje tego wydarzenia nie mogą się nakładać czasowo.')
        if self.pk:
            invalid_games = [
                game.name
                for game in Game.objects.filter(table__session_id=self.pk)
                if game_schedule_error(
                    game.start_datetime,
                    game.length_minutes,
                    self,
                )
            ]
            if invalid_games:
                names = ', '.join(invalid_games)
                raise ValidationError(
                    'Nie można zapisać sesji: poza jej zakresem czasowym '
                    f'znalazłyby się gry: {names}.'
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

    @property
    def is_finished(self):
        if not self.end_datetime:
            return False
        return self.end_datetime <= timezone.now()

    @property
    def is_closed(self):
        return self.event.is_archived or self.is_finished


class GameTable(models.Model):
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
            session_id=self.session_id,
            is_spontaneous=True,
        )
        if self.pk:
            other_spontaneous = other_spontaneous.exclude(pk=self.pk)
        if other_spontaneous.count() >= SPONTANEOUS_TABLE_COUNT:
            raise ValidationError(
                {
                    'is_spontaneous': (
                        'Na jedną sesję przypadają dokładnie '
                        f'{SPONTANEOUS_TABLE_COUNT} stoły spontaniczne.'
                    )
                }
            )

    @property
    def label(self):
        if self.table_name:
            return f'Stół {self.table_number} · {self.table_name}'
        return f'Stół {self.table_number}'

    @property
    def is_closed(self):
        return self.session.is_closed


class Game(models.Model):
    table = models.ForeignKey(GameTable, related_name='games', on_delete=models.CASCADE)
    name = models.CharField(max_length=200)
    length_minutes = models.PositiveIntegerField(
        default=60,
        validators=[
            MinValueValidator(
                GAME_MIN_LENGTH_MINUTES,
                message=f'Czas trwania gry musi wynosić co najmniej {GAME_MIN_LENGTH_MINUTES} min.',
            ),
            MaxValueValidator(GAME_MAX_LENGTH_MINUTES),
        ],
    )
    weight = models.FloatField(default=1)
    min_players = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(GAME_MIN_PLAYERS), MaxValueValidator(GAME_MAX_PLAYERS)],
    )
    max_players = models.PositiveIntegerField(
        default=4,
        validators=[MinValueValidator(GAME_MIN_PLAYERS), MaxValueValidator(GAME_MAX_PLAYERS)],
    )
    best_players = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(GAME_MIN_PLAYERS), MaxValueValidator(GAME_MAX_PLAYERS)],
    )
    bgg_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    reservation_threshold = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(GAME_MIN_PLAYERS), MaxValueValidator(GAME_MAX_PLAYERS)],
    )
    start_datetime = models.DateTimeField()
    thumbnail = models.URLField(blank=True)
    link = models.URLField(blank=True)
    brings_name = models.CharField(max_length=120, blank=True)
    comment = models.TextField(blank=True, validators=[MaxLengthValidator(GAME_COMMENT_MAX_LENGTH)])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['start_datetime', 'created_at']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    length_minutes__gte=GAME_MIN_LENGTH_MINUTES,
                    length_minutes__lte=GAME_MAX_LENGTH_MINUTES,
                ),
                name='game_length_minutes_range',
            ),
            models.CheckConstraint(
                condition=models.Q(
                    max_players__gte=GAME_MIN_PLAYERS,
                    max_players__lte=GAME_MAX_PLAYERS,
                ),
                name='game_max_players_range',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(min_players__isnull=True)
                    | models.Q(
                        min_players__gte=GAME_MIN_PLAYERS,
                        min_players__lte=GAME_MAX_PLAYERS,
                    )
                ),
                name='game_min_players_range',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(best_players__isnull=True)
                    | models.Q(
                        best_players__gte=GAME_MIN_PLAYERS,
                        best_players__lte=GAME_MAX_PLAYERS,
                    )
                ),
                name='game_best_players_range',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(reservation_threshold__isnull=True)
                    | models.Q(
                        reservation_threshold__gte=GAME_MIN_PLAYERS,
                        reservation_threshold__lte=GAME_MAX_PLAYERS,
                    )
                ),
                name='game_reservation_threshold_range',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(min_players__isnull=True)
                    | models.Q(min_players__lte=models.F('max_players'))
                ),
                name='game_min_players_lte_max_players',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(reservation_threshold__isnull=True)
                    | models.Q(
                        reservation_threshold__lte=models.F('max_players'),
                    )
                ),
                name='game_reservation_threshold_lte_max_players',
            ),
            models.CheckConstraint(
                condition=LessThanOrEqual(Length('comment'), models.Value(GAME_COMMENT_MAX_LENGTH)),
                name='game_comment_max_length',
            ),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        """Save the game and promote waiting reserves into freed seats."""
        super().save(*args, **kwargs)
        self.promote_from_reserve()

    def get_absolute_url(self):
        return reverse('boards:game_detail', args=[self.pk])

    def clean(self):
        super().clean()
        session = self.table.session if self.table_id else None
        errors = game_validation_errors(self, session)
        if errors:
            raise ValidationError(errors)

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

    def _prefetched_players(self):
        cache = getattr(self, '_prefetched_objects_cache', {})
        if 'players' in cache:
            return list(cache['players'])
        return None

    @property
    def active_player_list(self):
        players = self._prefetched_players()
        if players is None:
            return list(self.players.filter(is_reserve=False))
        return [player for player in players if not player.is_reserve]

    @property
    def reserve_player_list(self):
        players = self._prefetched_players()
        if players is None:
            return list(self.players.filter(is_reserve=True))
        return [player for player in players if player.is_reserve]

    @property
    def active_count(self):
        annotated = getattr(self, 'active_count_annotated', None)
        if annotated is not None:
            return annotated
        players = self._prefetched_players()
        if players is not None:
            return sum(1 for player in players if not player.is_reserve)
        return self.active_players.count()

    @property
    def is_spontaneous(self):
        return self.table.is_spontaneous

    @property
    def is_closed(self):
        return self.table.is_closed

    @staticmethod
    def normalize_player_name(name):
        return (name or '').strip().casefold()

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
    def status_badge_class(self):
        if self.is_spontaneous:
            return 'badge-accent'
        return 'badge-success' if self.is_reserved else 'badge-ghost'

    @property
    def capacity_badge_class(self):
        return 'badge-error' if self.is_full else 'badge-secondary'

    @property
    def bringer_name(self):
        return self.table.host_name or self.brings_name

    @property
    def free_seats(self):
        return max(self.max_players - self.active_count, 0)

    @property
    def is_full(self):
        return self.active_count >= self.max_players

    @property
    def free_seats_range(self):
        return range(self.free_seats)

    def promote_from_reserve(self):
        """Awansuj rezerwy w kolejności zgłoszeń, dopóki są wolne miejsca.

        Niezmiennik: liczba aktywnych graczy nie przekracza limitu miejsc.
        """
        while self.active_players.count() < self.max_players:
            next_player = self.reserve_players.order_by('created_at', 'pk').first()
            if next_player is None:
                break
            next_player.is_reserve = False
            next_player.save(update_fields=['is_reserve'])

    def _player_name_exists(self, normalized_name):
        return self.players.filter(normalized_name=normalized_name).exists()

    def add_player(self, name, email=''):
        """Dodaj gracza, blokując wiersz gry i pilnując unikalności imienia.

        Gdy brakuje miejsc, gracz trafia do rezerwy; konflikt imienia
        podnosi ValidationError, a wyścig w bazie łapie IntegrityError.
        """
        normalized_name = self.normalize_player_name(name)
        with transaction.atomic():
            game = Game.objects.select_for_update().get(pk=self.pk)
            if game._player_name_exists(normalized_name):
                raise ValidationError('Osoba o tym imieniu jest już zapisana na tę grę.')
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
            player = game.players.select_for_update().filter(pk=player.pk).first()
            if player is None:
                return False
            player.delete()
            return True


class Player(models.Model):
    game = models.ForeignKey(Game, related_name='players', on_delete=models.CASCADE)
    name = models.CharField(max_length=120)
    normalized_name = models.CharField(max_length=120, editable=False, default='', db_index=True)
    email = models.EmailField(
        blank=True,
        help_text='Opcjonalnie. Adres widzi tylko organizator.',
    )
    is_reserve = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'pk']
        constraints = [
            models.UniqueConstraint(
                fields=['game', 'normalized_name'],
                name='unique_player_name_per_game',
            )
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name = (self.name or '').strip()
        self.normalized_name = Game.normalize_player_name(self.name)
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        self.normalized_name = Game.normalize_player_name(self.name)
        if self.game_id and not self.is_reserve:
            active = Player.objects.filter(game_id=self.game_id, is_reserve=False)
            if self.pk:
                active = active.exclude(pk=self.pk)
            max_players = (
                Game.objects.filter(pk=self.game_id)
                .values_list(
                    'max_players',
                    flat=True,
                )
                .first()
            )
            if max_players is not None and active.count() >= max_players:
                raise ValidationError(
                    {'is_reserve': 'Brak wolnych miejsc. Dodaj gracza na rezerwę.'}
                )


def next_table_number(session):
    used = set(session.tables.values_list('table_number', flat=True))
    number = 1
    while number in used:
        number += 1
    return number


def ensure_spontaneous_tables(session):
    """Odtwórz brakujące stoły i gry spontaniczne sesji.

    Niezmiennik: sesja ma stałą liczbę stołów spontanicznych, a każdy z nich
    ma grę, więc późniejsze zapisy nie trafiają na puste stoły.
    """
    with transaction.atomic():
        session = EventSession.objects.select_for_update().get(pk=session.pk)
        tables = list(
            session.tables.select_for_update().filter(is_spontaneous=True).order_by('table_number')
        )
        total_minutes = int((session.end_datetime - session.start_datetime).total_seconds() // 60)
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
                session_id=session.pk,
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


@receiver(post_delete, sender=Player)
def promote_reserve_after_player_delete(sender, instance, **kwargs):
    """Awansuj rezerwę po usunięciu aktywnego gracza.

    Sygnał ignoruje rezerwy i osierocone wpisy, żeby kasowanie stołu nie
    próbowało promować graczy bez istniejącej gry.
    """
    if instance.is_reserve or not instance.game_id:
        return
    try:
        game = Game.objects.select_for_update().get(pk=instance.game_id)
    except Game.DoesNotExist:
        return
    game.promote_from_reserve()
