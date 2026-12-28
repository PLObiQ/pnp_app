"""Przydział stolików fizycznych grom sesji.

Niezmienniki: w żadnej chwili liczba zarezerwowanych gier sesji + stoliki
spontaniczne nie przekracza limitu wydarzenia; to samo imię nie występuje
w dwóch nakładających się zarezerwowanych grach; gra raz zarezerwowana
traci rezerwację tylko, gdy sama spadnie poniżej progu.
"""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from ..models import (
    RESERVATION_BLOCK_LIMIT,
    RESERVATION_BLOCK_NAME,
    RESERVATION_FIELDS,
    EventSession,
    Game,
    GameTable,
)


def game_interval(game):
    return game.start_datetime, game.start_datetime + timedelta(minutes=game.length_minutes)


def intervals_overlap(first, second):
    return first[0] < second[1] and second[0] < first[1]


def peak_overlap(intervals):
    """Największa liczba przedziałów otwartych w jednej chwili ([start, koniec))."""
    points = sorted([(start, 1) for start, _ in intervals] + [(end, -1) for _, end in intervals])
    peak = current = 0
    for _, delta in points:
        current += delta
        peak = max(peak, current)
    return peak


def table_capacity(limit, spontaneous_count):
    """Ile niespontanicznych gier może naraz mieć stolik; None = bez limitu."""
    if limit is None:
        return None
    return limit - spontaneous_count


def lock_session(session_id):
    """Zablokuj sesję. Zawsze jako PIERWSZA blokada (sesja -> gra -> gracz)."""
    return (
        EventSession.objects.select_for_update()
        .select_related('event')
        .filter(pk=session_id)
        .first()
    )


def session_id_for_game(game_id):
    return Game.objects.filter(pk=game_id).values_list('table__session_id', flat=True).first()


def has_name_conflict(game, session_id, normalized_name):
    interval = game_interval(game)
    others = (
        Game.objects.filter(
            table__session_id=session_id,
            table__is_spontaneous=False,
            reserved=True,
            players__normalized_name=normalized_name,
        )
        .exclude(pk=game.pk)
        .distinct()
    )
    return any(intervals_overlap(interval, game_interval(other)) for other in others)


def recompute_session_reservations(session_id):
    """Przelicz rezerwacje sesji; zapisuje tylko zmienione wiersze przez update()."""
    with transaction.atomic():
        session = lock_session(session_id)
        if session is None:
            return
        games = list(
            Game.objects.filter(
                table__session_id=session_id,
                table__is_spontaneous=False,
            )
            .select_related('table')
            .prefetch_related('players')
        )
        now = timezone.now()
        spontaneous_count = GameTable.objects.filter(
            session_id=session_id,
            is_spontaneous=True,
        ).count()
        capacity = table_capacity(session.event.physical_table_limit, spontaneous_count)
        state = {}
        candidates = []
        for game in games:
            meets = (
                game.reservation_threshold is not None
                and game.active_count >= game.reservation_threshold
            )
            reached_at = (game.threshold_reached_at or now) if meets else None
            state[game.pk] = [False, reached_at, '', '']
            if meets:
                candidates.append(game)
        # Najpierw obecnie zarezerwowane (stabilność), potem kolejka wg chwili osiągnięcia progu.
        candidates.sort(key=lambda game: (not game.reserved, state[game.pk][1], game.pk))
        accepted = []
        for game in candidates:
            interval = game_interval(game)
            names = {player.normalized_name: player.name for player in game.players.all()}
            conflicts = [
                (other, sorted(other_names[key] for key in names.keys() & other_names.keys()))
                for other_interval, other, other_names in accepted
                if intervals_overlap(interval, other_interval) and names.keys() & other_names.keys()
            ]
            if capacity is not None and (
                peak_overlap([item[0] for item in accepted] + [interval]) > capacity
            ):
                state[game.pk][2] = RESERVATION_BLOCK_LIMIT
            elif conflicts:
                state[game.pk][2] = RESERVATION_BLOCK_NAME
                state[game.pk][3] = '; '.join(
                    f'{", ".join(people)} ({other.table.label} · {other.name})'
                    for other, people in conflicts
                )[:255]
            else:
                state[game.pk][0] = True
                accepted.append((interval, game, names))
        for game in games:
            new = dict(zip(RESERVATION_FIELDS, state[game.pk], strict=True))
            if any(getattr(game, field) != value for field, value in new.items()):
                Game.objects.filter(pk=game.pk).update(**new)
