import os
import re
import socket
import time
import xml.etree.ElementTree as ET
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

BGG_API_URL = 'https://boardgamegeek.com/xmlapi2/thing?id={bgg_id}&stats=1'
BGG_GAME_URL = 'https://boardgamegeek.com/boardgame/{bgg_id}/'
BGG_HOSTS = {
    'boardgamegeek.com',
    'www.boardgamegeek.com',
    'bgg.cc',
    'www.bgg.cc',
}
REQUEST_TIMEOUT = 10
MAX_ATTEMPTS = 4
RETRY_DELAY_SECONDS = 1.0
BGG_GAME_PATH = re.compile(r'^/boardgame/(\d+)(?:/[^/]+)?/?$')


class BggError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.message = message
        self.status = status


class BggValidationError(BggError):
    def __init__(self, message):
        super().__init__(message, status=400)


class BggConfigurationError(BggError):
    def __init__(self):
        super().__init__(
            'Integracja BGG nie jest skonfigurowana. Ustaw zmienną BGG_API_TOKEN.',
            status=503,
        )


def parse_bgg_id(raw_value):
    value = (raw_value or '').strip()
    if not value:
        raise BggValidationError('Podaj ID lub URL gry z BoardGameGeek.')
    if value.isdigit():
        bgg_id = int(value)
        if bgg_id <= 0:
            raise BggValidationError('ID gry BGG musi być liczbą większą od zera.')
        return bgg_id

    parsed = urlparse(value)
    if parsed.scheme not in ('http', 'https'):
        raise BggValidationError('Podaj poprawne ID lub URL gry z BoardGameGeek.')
    if parsed.hostname not in BGG_HOSTS:
        raise BggValidationError('Dozwolone są wyłącznie adresy BoardGameGeek (bgg.cc).')
    match = BGG_GAME_PATH.match(parsed.path)
    if not match:
        raise BggValidationError('URL musi wskazywać stronę gry w formacie /boardgame/<ID>/.')
    bgg_id = int(match.group(1))
    if bgg_id <= 0:
        raise BggValidationError('ID gry BGG musi być liczbą większą od zera.')
    return bgg_id


def _get_token(token=None):
    value = token if token is not None else os.getenv('BGG_API_TOKEN', '')
    value = (value or '').strip()
    if not value:
        raise BggConfigurationError()
    return value


def _request_xml(bgg_id, token):
    request_url = BGG_API_URL.format(bgg_id=bgg_id)
    headers = {
        'Authorization': f'Bearer {token}',
        'Accept': 'application/xml',
        'User-Agent': 'pnp_app/1.0',
    }
    last_attempt = MAX_ATTEMPTS - 1
    for attempt in range(MAX_ATTEMPTS):
        request = Request(request_url, headers=headers)
        try:
            with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                status = getattr(response, 'status', 200)
                body = response.read()
        except HTTPError as exc:
            status = exc.code
            body = exc.read()
        except (URLError, TimeoutError, socket.timeout):
            if attempt < last_attempt:
                time.sleep(RETRY_DELAY_SECONDS * (attempt + 1))
                continue
            raise BggError('Nie udało się połączyć z BoardGameGeek. Spróbuj ponownie później.', status=503)

        if status == 200:
            return body
        if status == 202:
            if attempt < last_attempt:
                time.sleep(RETRY_DELAY_SECONDS * (attempt + 1))
                continue
            raise BggError('BoardGameGeek nadal przetwarza zapytanie. Spróbuj ponownie później.', status=503)
        if status in (401, 403):
            raise BggError('BoardGameGeek odrzuciło autoryzację. Sprawdź konfigurację BGG_API_TOKEN.', status=502)
        if status == 404:
            raise BggError('Nie znaleziono gry o podanym ID w BoardGameGeek.', status=404)
        if status in (500, 503):
            if attempt < last_attempt:
                time.sleep(RETRY_DELAY_SECONDS * (attempt + 1))
                continue
            raise BggError('BoardGameGeek jest chwilowo niedostępne. Spróbuj ponownie później.', status=503)
        raise BggError(f'BoardGameGeek zwróciło nieoczekiwany status HTTP {status}.', status=502)

    raise BggError('Nie udało się pobrać danych z BoardGameGeek.', status=503)


def _node_value(node):
    if node is None:
        return None
    value = node.get('value')
    if value is None:
        value = node.text
    if value is None:
        return None
    value = value.strip()
    return value or None


def _int_node(item, path):
    value = _node_value(item.find(path))
    if value is None:
        return None
    try:
        return int(float(value))
    except ValueError:
        return None


def _float_node(item, path):
    value = _node_value(item.find(path))
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _primary_name(item):
    names = item.findall('name')
    for name in names:
        if name.get('type') == 'primary' and name.get('value'):
            return name.get('value').strip()
    for name in names:
        if name.get('value'):
            return name.get('value').strip()
    return ''


def _best_players(item):
    poll = next(
        (poll for poll in item.findall('poll') if poll.get('name') == 'suggested_numplayers'),
        None,
    )
    if poll is None:
        return None
    best_values = []
    for results in poll.findall('results'):
        match = re.match(r'\d+', results.get('numplayers', ''))
        if not match:
            continue
        players = int(match.group())
        for result in results.findall('result'):
            if result.get('value') != 'Best':
                continue
            try:
                votes = int(result.get('numvotes', '0'))
            except ValueError:
                votes = 0
            best_values.append((players, votes))
    if not best_values:
        return None
    max_votes = max(votes for _, votes in best_values)
    return min(players for players, votes in best_values if votes == max_votes)


def _parse_game(xml_body, requested_id):
    try:
        root = ET.fromstring(xml_body)
    except ET.ParseError as exc:
        raise BggError('BoardGameGeek zwróciło niepoprawne dane XML.', status=502) from exc

    item = root if root.tag == 'item' else root.find('item')
    if item is None:
        raise BggError('BoardGameGeek nie zwróciło danych gry.', status=404)

    try:
        bgg_id = int(item.get('id') or requested_id)
    except ValueError:
        bgg_id = requested_id

    weight = _float_node(item, 'statistics/ratings/averageweight')
    if weight is not None:
        weight = round(weight, 2)

    return {
        'bgg_id': bgg_id,
        'name': _primary_name(item),
        'image': _node_value(item.find('image')) or '',
        'thumbnail': _node_value(item.find('thumbnail')) or '',
        'min_players': _int_node(item, 'minplayers'),
        'max_players': _int_node(item, 'maxplayers'),
        'best_players': _best_players(item),
        'playing_time': _int_node(item, 'playingtime'),
        'min_playtime': _int_node(item, 'minplaytime'),
        'max_playtime': _int_node(item, 'maxplaytime'),
        'weight': weight,
        'bgg_url': BGG_GAME_URL.format(bgg_id=bgg_id),
    }


def fetch_game(raw_value, token=None):
    bgg_id = parse_bgg_id(raw_value)
    token = _get_token(token)
    xml_body = _request_xml(bgg_id, token)
    return _parse_game(xml_body, bgg_id)
