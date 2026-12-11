from django.db import IntegrityError, transaction

from ..models import EventSession, Game, GameTable, next_table_number

TABLE_NUMBER_RETRIES = 3


class SessionClosed(Exception):
    """Raised when the selected session no longer accepts new tables."""


class TableCreationFailed(Exception):
    """Raised when a unique table number could not be assigned."""


def _create_table(session, host_name):
    for _ in range(TABLE_NUMBER_RETRIES):
        try:
            with transaction.atomic():
                return GameTable.objects.create(
                    session=session,
                    table_number=next_table_number(session),
                    host_name=host_name,
                )
        except IntegrityError:
            continue
    raise TableCreationFailed


def create_table_with_game(session: EventSession, data: dict) -> EventSession:
    """Utwórz stół z grą i opcjonalnie zapisz gospodarza jako gracza.

    Sesja jest blokowana na czas operacji, a zamknięta sesja kończy się
    SessionClosed, więc stół nie powstanie po zakończeniu zapisów.
    """
    with transaction.atomic():
        locked_session = (
            EventSession.objects.select_for_update()
            .select_related(
                'event',
            )
            .get(pk=session.pk)
        )
        if locked_session.is_closed:
            raise SessionClosed
        table = _create_table(locked_session, data['host_name'])
        bgg_id = data.get('bgg_id')
        link = data.get('link')
        if not link and bgg_id:
            link = f'https://boardgamegeek.com/boardgame/{bgg_id}/'
        game = Game.objects.create(
            table=table,
            name=data['name'],
            start_datetime=data['start_datetime'],
            length_minutes=data['length_minutes'],
            weight=data['weight'],
            min_players=data.get('min_players'),
            max_players=data['max_players'],
            best_players=data.get('best_players'),
            bgg_id=bgg_id,
            reservation_threshold=data['reservation_threshold'],
            thumbnail=data.get('bgg_thumbnail') or '',
            brings_name=data['host_name'],
            comment=data['comment'],
            link=link or '',
        )
        if data.get('auto_join'):
            game.add_player(data['host_name'])
        return locked_session
