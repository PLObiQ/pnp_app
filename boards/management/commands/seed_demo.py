import json
from datetime import datetime, time, timedelta
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand
from django.utils import timezone

from boards.models import Event, EventSession, Game, GameTable, next_table_number

SEED_BGG_GAMES_PATH = (
    Path(settings.BASE_DIR) / 'boards' / 'management' / 'commands' / 'seed_bgg_games.json'
)

DEMO_EVENT_NAME = 'Klubowy wieczór planszowy [DEMO]'

FICTIONAL_GAMES = [
    {
        'name': 'Smocza Przystań',
        'length_minutes': 60,
        'weight': 2.1,
        'min_players': 2,
        'max_players': 4,
        'best_players': 4,
        'reservation_threshold': 3,
        'host_name': 'Ania',
        'comment': 'Lekka gra o budowaniu osady w cieniu smoka.',
        'players': ['Ania', 'Piotr', 'Kasia'],
    },
    {
        'name': 'Kosmiczny Wyścig',
        'length_minutes': 90,
        'weight': 2.8,
        'min_players': 2,
        'max_players': 4,
        'best_players': 4,
        'reservation_threshold': 4,
        'host_name': 'Marek',
        'comment': 'Wyścig statków przez kolejne sektory galaktyki.',
        'players': ['Marek', 'Zosia', 'Tomek', 'Ewa', 'Bartek'],
    },
    {
        'name': 'Zaginione Królestwo',
        'length_minutes': 75,
        'weight': 3.1,
        'min_players': 1,
        'max_players': 5,
        'best_players': 3,
        'reservation_threshold': 3,
        'host_name': 'Ola',
        'comment': 'Eksploracja ruin i odbudowa dawnej stolicy.',
        'players': ['Ola', 'Ala'],
    },
]

DEMO_HOSTS = ['Marcin', 'Kuba', 'Ewa', 'Piotr', 'Zosia', 'Tomek']
SESSION_ONE_GAME_COUNT = 2


def _aware(day, value):
    return timezone.make_aware(
        datetime.combine(day, value),
        timezone.get_current_timezone(),
    )


def _clean_bgg_entry(entry):
    if not isinstance(entry, dict):
        return None, 'wpis'
    name = entry.get('name')
    if not isinstance(name, str) or not name.strip():
        return None, 'name'
    cleaned = {
        'name': name.strip(),
        'bgg_id': entry.get('bgg_id'),
        'length_minutes': entry.get('length_minutes'),
        'min_players': entry.get('min_players'),
        'max_players': entry.get('max_players'),
        'best_players': entry.get('best_players'),
        'reservation_threshold': entry.get('reservation_threshold'),
        'weight': entry.get('weight') if entry.get('weight') is not None else 1,
        'thumbnail': entry.get('thumbnail') or '',
        'link': entry.get('link') or '',
    }
    game = Game(**cleaned)
    try:
        game.clean_fields(exclude=['table', 'start_datetime'])
        game.clean()
    except ValidationError as exc:
        field = next(iter(exc.message_dict), 'gra') if exc.message_dict else 'gra'
        return None, field
    return cleaned, None


class Command(BaseCommand):
    help = 'Tworzy przykładowe wydarzenie z sesjami, stołami, grami i zapisami.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--reset',
            action='store_true',
            help='Usuwa istniejące wydarzenia przed seedowaniem.',
        )

    def handle(self, *args, **options):
        if options['reset']:
            Event.objects.all().delete()

        if Event.objects.exists():
            self.stdout.write(
                self.style.WARNING(
                    'Wydarzenia już istnieją. Użyj --reset, aby je nadpisać.',
                )
            )
            return

        today = timezone.localdate() + timedelta(days=1)
        event = Event.objects.create(name=DEMO_EVENT_NAME)
        bgg_games = self._load_bgg_games()
        session_two_start = _aware(today + timedelta(days=1), time(11, 0))
        session_two_minutes = max(
            12 * 60,
            max(
                (data['length_minutes'] for data in bgg_games),
                default=0,
            ),
        )
        session_one = EventSession.objects.create(
            event=event,
            name='Piątek',
            start_datetime=_aware(today, time(17, 0)),
            end_datetime=_aware(today, time(23, 0)),
        )
        session_two = EventSession.objects.create(
            event=event,
            name='Sobota',
            start_datetime=session_two_start,
            end_datetime=session_two_start + timedelta(minutes=session_two_minutes),
        )

        for index, data in enumerate(FICTIONAL_GAMES):
            session = (
                session_one if index < SESSION_ONE_GAME_COUNT else session_two
            )
            self._create_game(session, data, data['players'])

        for index, bgg_game in enumerate(bgg_games):
            data = dict(bgg_game)
            data['host_name'] = DEMO_HOSTS[index % len(DEMO_HOSTS)]
            data['comment'] = 'Gra z importu BoardGameGeek.'
            self._create_game(session_two, data, [data['host_name']])

        if not SEED_BGG_GAMES_PATH.exists():
            self.stdout.write(
                self.style.WARNING(
                    'Nie znaleziono pliku seed_bgg_games.json. '
                    'Utworzono tylko gry fikcyjne. Użyj fetch_demo_bgg <ID>, '
                    'aby wygenerować plik.'
                )
            )

        self.stdout.write(
            self.style.SUCCESS(
                f'Utworzono wydarzenie „{event.name}” z 2 sesjami i stołami.',
            )
        )

    def _create_game(self, session, data, players):
        table = GameTable.objects.create(
            session=session,
            table_number=next_table_number(session),
            host_name=data['host_name'],
        )
        game = Game(
            table=table,
            name=data['name'],
            start_datetime=session.start_datetime,
            length_minutes=data['length_minutes'],
            weight=data['weight'],
            min_players=data['min_players'],
            max_players=data['max_players'],
            best_players=data['best_players'],
            bgg_id=data.get('bgg_id'),
            reservation_threshold=data['reservation_threshold'],
            thumbnail=data.get('thumbnail') or '',
            link=data.get('link') or '',
            brings_name=data['host_name'],
            comment=data['comment'],
        )
        try:
            game.full_clean()
        except ValidationError as exc:
            table.delete()
            field = 'gra'
            if hasattr(exc, 'message_dict') and exc.message_dict:
                field = next(iter(exc.message_dict))
            self.stderr.write(
                self.style.WARNING(f'Pominięto grę: pole {field}.')
            )
            return None
        game.save()
        for player_name in players:
            game.add_player(player_name)
        return game

    def _load_bgg_games(self):
        if not SEED_BGG_GAMES_PATH.exists():
            return []
        try:
            payload = json.loads(SEED_BGG_GAMES_PATH.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            self.stderr.write(
                self.style.WARNING(
                    'Nie można odczytać pliku seed_bgg_games.json. '
                    'Utworzono tylko gry fikcyjne.'
                )
            )
            return []
        if not isinstance(payload, list):
            self.stderr.write(
                self.style.WARNING(
                    'Plik seed_bgg_games.json musi zawierać listę gier. '
                    'Utworzono tylko gry fikcyjne.'
                )
            )
            return []

        games = []
        for index, entry in enumerate(payload, start=1):
            cleaned, field = _clean_bgg_entry(entry)
            if field:
                self.stderr.write(
                    self.style.WARNING(
                        f'Pominięto wpis {index}: pole {field}.'
                    )
                )
                continue
            games.append(cleaned)
        return games
