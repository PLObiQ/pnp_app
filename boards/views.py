from itertools import groupby

from django.contrib import messages
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .forms import CreateTableForm, JoinForm
from .models import Event, EventSession, Game, GameTable, Player, ensure_spontaneous_tables, next_table_number
from .services.bgg import BggError, fetch_game, get_cached_game, parse_bgg_id

BGG_RATE_LIMIT_MAX = 30
BGG_RATE_LIMIT_WINDOW_SECONDS = 10 * 60
BGG_RATE_LIMIT_KEY_PREFIX = 'bgg_rate_limit_'


def _bgg_rate_limit_identifier(request):
    if request.user.is_authenticated:
        return f'user:{request.user.pk}'
    return f'ip:{request.META.get("REMOTE_ADDR", "unknown")}'


def _bgg_rate_limit_exceeded(request):
    key = f'{BGG_RATE_LIMIT_KEY_PREFIX}{_bgg_rate_limit_identifier(request)}'
    try:
        if cache.add(key, 1, BGG_RATE_LIMIT_WINDOW_SECONDS):
            return False
        count = cache.incr(key)
    except Exception:
        return False
    return count > BGG_RATE_LIMIT_MAX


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
        Event.objects.annotate(game_count=Count('tables__games'))
        .prefetch_related('sessions')
        .order_by('is_archived', '-created_at')
    )
    return render(request, 'boards/event_list.html', {'events': events})


def board(request, event_id):
    event = get_object_or_404(Event, pk=event_id)
    sessions = list(event.sessions.all().order_by('start_datetime', 'pk'))
    session_blocks = []
    for session in sessions:
        ensure_spontaneous_tables(session)
        tables = list(session.tables.all())
        games = list(
            Game.objects.filter(table__session=session)
            .select_related('table')
            .prefetch_related('players')
            .annotate(active_count_annotated=Count('players', filter=Q(players__is_reserve=False)))
            .order_by('start_datetime', 'table__table_number', 'pk')
        )
        spontaneous_games = [game for game in games if game.is_spontaneous]
        reserved_games = [game for game in games if not game.is_spontaneous and game.is_reserved]
        virtual_games = [game for game in games if not game.is_spontaneous and not game.is_reserved]
        session_blocks.append({
            'session': session,
            'tables': tables,
            'reserved_schedule': _build_schedule(reserved_games),
            'spontaneous_schedule': _build_schedule(spontaneous_games),
            'virtual_schedule': _build_schedule(virtual_games),
        })
    return render(request, 'boards/board.html', {
        'event': event,
        'sessions': sessions,
        'session_blocks': session_blocks,
        'join_form': JoinForm(),
        'my_player_ids': set(request.session.get('player_ids', [])),
    })


def create_table(request, event_id, session_id):
    event = get_object_or_404(Event, pk=event_id)
    session = get_object_or_404(EventSession, event=event, pk=session_id)
    if request.method == 'POST':
        form = CreateTableForm(request.POST, event=event)
        if form.is_valid():
            data = form.cleaned_data
            selected_session = data['session']
            with transaction.atomic():
                table = GameTable.objects.create(
                    event=event,
                    session=selected_session,
                    table_number=next_table_number(selected_session),
                    host_name=data['host_name'],
                )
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
            messages.success(request, f'Stolik „{data["name"]}” został utworzony.')
            board_url = reverse('boards:board', args=[event.pk])
            return redirect(f'{board_url}#session-{selected_session.pk}')
    else:
        initial_start = timezone.localtime(session.start_datetime).strftime('%Y-%m-%dT%H:%M')
        form = CreateTableForm(
            event=event,
            initial={'session': session.pk, 'start_datetime': initial_start},
        )
    return render(request, 'boards/create_table.html', {
        'event': event,
        'session': session,
        'form': form,
    })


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
        return JsonResponse({'error': exc.message}, status=exc.status)
    return JsonResponse(data)


def game_detail(request, game_id):
    game = get_object_or_404(
        Game.objects.select_related('table__session__event').prefetch_related('players'),
        pk=game_id,
    )
    return render(request, 'boards/game_detail.html', {
        'game': game,
        'event': game.table.session.event,
        'session': game.table.session,
        'join_form': JoinForm(),
        'my_player_ids': set(request.session.get('player_ids', [])),
    })


@require_POST
def join(request, game_id):
    game = get_object_or_404(Game.objects.select_related('table'), pk=game_id)
    fallback = game.get_absolute_url()
    next_url = _safe_next(request, fallback)
    if game.table.is_spontaneous:
        messages.error(request, 'Ten stolik jest przeznaczony na granie spontaniczne — nie ma zapisów.')
        return redirect(next_url)
    form = JoinForm(request.POST)
    if form.is_valid():
        player = game.add_player(form.cleaned_data['name'], form.cleaned_data['email'])
        player_ids = request.session.get('player_ids', [])
        if player.pk not in player_ids:
            player_ids.append(player.pk)
        request.session['player_ids'] = player_ids
        if player.is_reserve:
            messages.info(request, f'{player.name} trafia na listę rezerwową gry {game.name}.')
        else:
            messages.success(request, f'{player.name} zapisany na grę {game.name}.')
    else:
        messages.error(request, 'Podaj imię, żeby się zapisać.')
    return redirect(next_url)


@require_POST
def leave(request, player_id):
    player = get_object_or_404(Player.objects.select_related('game'), pk=player_id)
    game = player.game
    next_url = _safe_next(request, game.get_absolute_url())
    player_ids = request.session.get('player_ids', [])
    if player.pk not in player_ids:
        messages.error(request, 'Możesz anulować tylko własny zapis.')
        return redirect(next_url)
    name = player.name
    player_pk = player.pk
    game.remove_player(player)
    player_ids.remove(player_pk)
    request.session['player_ids'] = player_ids
    messages.success(request, f'Zapis {name} został anulowany.')
    return redirect(next_url)
