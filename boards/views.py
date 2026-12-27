import logging
from collections import namedtuple
from itertools import groupby

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db.models import Case, Count, F, IntegerField, Max, Min, Prefetch, Q, Value, When
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .forms import JOIN_NAME_MAX_LENGTH, CreateTableForm, JoinForm
from .models import SPONTANEOUS_TABLE_COUNT, Event, EventSession, Game, GameTable, Player
from .services.bgg import BggError, fetch_game, get_cached_game, parse_bgg_id
from .services.rate_limit import rate_limit_exceeded
from .services.tables import SessionClosed, TableCreationFailed, create_table_with_game
from .services.tables import delete_table as delete_table_service

logger = logging.getLogger(__name__)

RateLimit = namedtuple('RateLimit', 'key_prefix max window_seconds')

BGG_RATE_LIMIT = RateLimit('bgg_rate_limit_', 30, 10 * 60)
SIGNUP_RATE_LIMIT = RateLimit('signup_rate_limit_', 30, 10 * 60)
TABLE_RATE_LIMIT = RateLimit('table_rate_limit_', 10, 10 * 60)

SESSION_CLOSED_MESSAGE = 'Zapisy na tę sesję są już zamknięte.'


def _rate_limit_exceeded(request, limit):
    return rate_limit_exceeded(
        request,
        limit.key_prefix,
        limit.max,
        limit.window_seconds,
    )


def _bgg_rate_limit_exceeded(request):
    return _rate_limit_exceeded(request, BGG_RATE_LIMIT)


def _session_closed_redirect(request, is_closed, next_url):
    if not is_closed:
        return None
    logger.info('write_attempt_closed_session path=%s', request.path)
    messages.error(request, SESSION_CLOSED_MESSAGE)
    return redirect(next_url)


def _remember(request, key, pk):
    ids = request.session.get(key, [])
    if pk not in ids:
        ids.append(pk)
    request.session[key] = ids


def _safe_next(request, fallback):
    candidate = request.POST.get('next', '')
    if candidate and url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return fallback


def _build_schedule(games):
    schedule = []
    for start_datetime, group in groupby(games, key=lambda game: game.start_datetime):
        schedule.append({'time': start_datetime, 'games': list(group)})
    return schedule


def index(request):
    events = (
        Event.objects.annotate(
            game_count=Count('sessions__tables__games', distinct=True),
            first_session=Min('sessions__start_datetime'),
            last_session_end=Max('sessions__end_datetime'),
            archive_rank=Case(
                When(
                    Q(is_archived=True) | Q(last_session_end__lte=timezone.now()),
                    then=Value(1),
                ),
                default=Value(0),
                output_field=IntegerField(),
            ),
        )
        .prefetch_related('sessions')
        .order_by(
            'archive_rank',
            F('first_session').asc(nulls_last=True),
            '-created_at',
        )
    )
    return render(request, 'boards/event_list.html', {'events': events})


def board(request, event_id):
    game_queryset = (
        Game.objects.select_related('table__session__event')
        .prefetch_related('players')
        .order_by('start_datetime', 'table__table_number', 'pk')
    )
    session_queryset = (
        EventSession.objects.select_related('event')
        .prefetch_related(
            Prefetch('tables', queryset=GameTable.objects.order_by('table_number')),
            Prefetch('tables__games', queryset=game_queryset),
        )
        .order_by('start_datetime', 'pk')
    )
    event = get_object_or_404(
        Event.objects.prefetch_related(
            Prefetch('sessions', queryset=session_queryset),
        ),
        pk=event_id,
    )
    sessions = list(event.sessions.all())
    session_blocks = []
    for session in sessions:
        tables = list(session.tables.all())
        games = [game for table in tables for game in table.games.all()]
        games.sort(
            key=lambda game: (
                game.start_datetime,
                game.table.table_number,
                game.pk,
            )
        )
        spontaneous_games = [game for game in games if game.is_spontaneous]
        reserved_games = [game for game in games if not game.is_spontaneous and game.is_reserved]
        virtual_games = [game for game in games if not game.is_spontaneous and not game.is_reserved]
        session_blocks.append(
            {
                'session': session,
                'tables': tables,
                'reserved_schedule': _build_schedule(reserved_games),
                'spontaneous_schedule': _build_schedule(spontaneous_games),
                'virtual_schedule': _build_schedule(virtual_games),
            }
        )
    return render(
        request,
        'boards/board.html',
        {
            'event': event,
            'sessions': sessions,
            'session_blocks': session_blocks,
            'join_name_max_length': JOIN_NAME_MAX_LENGTH,
            'my_player_ids': set(request.session.get('player_ids', [])),
            'my_table_ids': set(request.session.get('table_ids', [])),
            'spontaneous_table_count': SPONTANEOUS_TABLE_COUNT,
            'names_hidden': event.in_archive,
        },
    )


def create_table(request, event_id, session_id):
    """Obsłuż formularz nowego stołu i przekieruj na właściwą sesję.

    Limit dotyczy tylko POST, a zamknięta sesja jest odrzucana zarówno przed
    formularzem, jak i przy wyścigu w ``create_table_with_game``.
    """
    event = get_object_or_404(Event, pk=event_id)
    session = get_object_or_404(
        EventSession.objects.select_related('event'),
        event=event,
        pk=session_id,
    )
    closed_response = _session_closed_redirect(
        request,
        session.is_closed,
        event.get_absolute_url(),
    )
    if closed_response:
        return closed_response
    if request.method == 'POST':
        if _rate_limit_exceeded(request, TABLE_RATE_LIMIT):
            messages.error(request, 'Zbyt wiele nowych stolików. Spróbuj ponownie później.')
            return redirect(event.get_absolute_url())
        form = CreateTableForm(request.POST, event=event)
        if form.is_valid():
            data = form.cleaned_data
            try:
                table, host_player = create_table_with_game(data['session'], data)
            except SessionClosed:
                return _session_closed_redirect(
                    request,
                    True,
                    event.get_absolute_url(),
                )
            except TableCreationFailed:
                messages.error(
                    request,
                    'Nie udało się utworzyć stolika. Spróbuj ponownie.',
                )
                return redirect(event.get_absolute_url())
            _remember(request, 'table_ids', table.pk)
            if host_player:
                _remember(request, 'player_ids', host_player.pk)
            messages.success(request, f'Stolik „{data["name"]}” został utworzony.')
            board_url = reverse('boards:board', args=[event.pk])
            return redirect(f'{board_url}#session-{table.session_id}')
    else:
        initial_start = timezone.localtime(session.start_datetime).strftime('%Y-%m-%dT%H:%M')
        form = CreateTableForm(
            event=event,
            initial={'session': session.pk, 'start_datetime': initial_start},
        )
    return render(
        request,
        'boards/create_table.html',
        {
            'event': event,
            'session': session,
            'form': form,
        },
    )


@require_POST
def fetch_bgg_game(request):
    raw_query = request.POST.get('bgg_query', '')
    try:
        bgg_id = parse_bgg_id(raw_query)
        if get_cached_game(bgg_id) is None and _bgg_rate_limit_exceeded(request):
            return JsonResponse(
                {'error': 'Zbyt wiele zapytań do BoardGameGeek. Spróbuj ponownie później.'},
                status=429,
            )
        data = fetch_game(raw_query)
    except BggError as exc:
        logger.warning('bgg_request_failed status=%s', exc.status)
        return JsonResponse({'error': exc.message}, status=exc.status)
    return JsonResponse(data)


def game_detail(request, game_id):
    game = get_object_or_404(
        Game.objects.select_related('table__session__event').prefetch_related('players'),
        pk=game_id,
    )
    return render(
        request,
        'boards/game_detail.html',
        {
            'game': game,
            'event': game.table.session.event,
            'session': game.table.session,
            'join_name_max_length': JOIN_NAME_MAX_LENGTH,
            'my_player_ids': set(request.session.get('player_ids', [])),
            'my_table_ids': set(request.session.get('table_ids', [])),
            'names_hidden': game.table.session.event.in_archive,
        },
    )


@require_POST
def join(request, game_id):
    """Zapisz gracza i zapamiętaj jego ID w sesji użytkownika.

    Spontaniczne i zamknięte gry są odrzucane, a pierwszy błąd formularza
    wraca jako komunikat; ``next`` jest zawsze walidowany.
    """
    game = get_object_or_404(
        Game.objects.select_related('table__session__event'),
        pk=game_id,
    )
    fallback = game.get_absolute_url()
    next_url = _safe_next(request, fallback)
    if game.table.is_spontaneous:
        messages.error(
            request,
            'Ten stolik jest przeznaczony na granie spontaniczne — nie ma zapisów.',
        )
        return redirect(next_url)
    if game.is_closed:
        return _session_closed_redirect(request, True, next_url)
    if _rate_limit_exceeded(request, SIGNUP_RATE_LIMIT):
        messages.error(request, 'Zbyt wiele zapisów. Spróbuj ponownie później.')
        return redirect(next_url)
    form = JoinForm(request.POST)
    if form.is_valid():
        try:
            player = game.add_player(form.cleaned_data['name'], form.cleaned_data['email'])
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
            return redirect(next_url)
        except IntegrityError:
            messages.error(request, 'Osoba o tym imieniu jest już zapisana na tę grę.')
            return redirect(next_url)
        _remember(request, 'player_ids', player.pk)
        if player.is_reserve:
            messages.info(request, f'{player.name} trafia na listę rezerwową gry {game.name}.')
        else:
            messages.success(request, f'{player.name} zapisany na grę {game.name}.')
        if game.reservation_block:
            messages.info(request, game.reservation_hint)
    else:
        messages.error(request, next(iter(form.errors.values()))[0])
    return redirect(next_url)


@require_POST
def delete_table(request, table_id):
    """Usuń własny stolik; autor rozpoznawany po sesji przeglądarki."""
    table = get_object_or_404(
        GameTable.objects.select_related('session__event'),
        pk=table_id,
        is_spontaneous=False,
    )
    next_url = _safe_next(request, table.session.event.get_absolute_url())
    table_ids = request.session.get('table_ids', [])
    if table.pk not in table_ids:
        messages.error(request, 'Możesz usunąć tylko stolik, który sam założyłeś.')
        return redirect(next_url)
    names = ', '.join(game.name for game in table.games.all()) or table.label
    try:
        delete_table_service(table)
    except SessionClosed:
        return _session_closed_redirect(request, True, next_url)
    table_ids.remove(table.pk)
    request.session['table_ids'] = table_ids
    messages.success(request, f'Stolik „{names}” został usunięty.')
    return redirect(next_url)


@require_POST
def leave(request, player_id):
    """Anuluj własny zapis i usuń gracza z listy w sesji.

    Cudzy zapis oraz gra w zamkniętej sesji nie są modyfikowane.
    """
    player = get_object_or_404(
        Player.objects.select_related('game__table__session__event'),
        pk=player_id,
    )
    game = player.game
    next_url = _safe_next(request, game.get_absolute_url())
    player_ids = request.session.get('player_ids', [])
    if player.pk not in player_ids:
        messages.error(request, 'Możesz anulować tylko własny zapis.')
        return redirect(next_url)
    if game.is_closed:
        return _session_closed_redirect(request, True, next_url)
    name = player.name
    player_pk = player.pk
    game.remove_player(player)
    player_ids.remove(player_pk)
    request.session['player_ids'] = player_ids
    messages.success(request, f'Zapis {name} został anulowany.')
    return redirect(next_url)
