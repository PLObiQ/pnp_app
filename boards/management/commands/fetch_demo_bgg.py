import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from boards.services.bgg import BggError, fetch_game

SEED_BGG_GAMES_PATH = (
    Path(settings.BASE_DIR) / 'boards' / 'management' / 'commands' / 'seed_bgg_games.json'
)


def _optional(value):
    if value in (None, ''):
        return None
    return value


def _reservation_threshold(best_players, max_players):
    if best_players is None or max_players is None:
        return None
    return min(best_players, max_players)


def _demo_entry(data):
    return {
        'bgg_id': data.get('bgg_id'),
        'name': data.get('name') or '',
        'length_minutes': _optional(
            data.get('playing_time')
            or data.get('max_playtime')
            or data.get('min_playtime')
        ),
        'min_players': _optional(data.get('min_players')),
        'max_players': _optional(data.get('max_players')),
        'best_players': _optional(data.get('best_players')),
        'weight': _optional(data.get('weight')),
        'thumbnail': data.get('thumbnail') or '',
        'link': data.get('bgg_url') or '',
        'reservation_threshold': _reservation_threshold(
            data.get('best_players'),
            data.get('max_players'),
        ),
    }


def _load_existing_entries(path):
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        raise CommandError(
            'Nie można odczytać pliku seed_bgg_games.json. '
            'Popraw lub usuń plik przed ponownym uruchomieniem.'
        ) from exc
    if not isinstance(payload, list):
        raise CommandError('Plik seed_bgg_games.json musi zawierać listę gier.')
    return [entry for entry in payload if isinstance(entry, dict)]


class Command(BaseCommand):
    help = 'Pobiera dane gier z BGG do lokalnego pliku seed_bgg_games.json.'

    def add_arguments(self, parser):
        parser.add_argument(
            'bgg_ids',
            nargs='+',
            help='ID lub adresy gier z BoardGameGeek.',
        )

    def handle(self, *args, **options):
        entries = _load_existing_entries(SEED_BGG_GAMES_PATH)
        by_id = {}
        for entry in entries:
            bgg_id = entry.get('bgg_id')
            if isinstance(bgg_id, int) and not isinstance(bgg_id, bool):
                by_id[bgg_id] = entry

        for raw_value in options['bgg_ids']:
            try:
                data = fetch_game(raw_value)
            except BggError as exc:
                raise CommandError(str(exc)) from exc

            entry = _demo_entry(data)
            if entry['bgg_id'] is not None:
                by_id[entry['bgg_id']] = entry
            else:
                entries.append(entry)

        entries = list(by_id.values())
        SEED_BGG_GAMES_PATH.parent.mkdir(parents=True, exist_ok=True)
        SEED_BGG_GAMES_PATH.write_text(
            json.dumps(entries, ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8',
        )
        self.stdout.write(
            self.style.SUCCESS(
                f'Zapisano {len(entries)} gier do pliku seed_bgg_games.json.'
            )
        )
