import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from http import HTTPStatus
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings
from django.core.cache import caches

BGG_API_URL = 'https://boardgamegeek.com/xmlapi2/thing?id={bgg_id}&stats=1'
BGG_GAME_URL = 'https://boardgamegeek.com/boardgame/{bgg_id}/'
BGG_HOSTS = {
    'boardgamegeek.com',
    'www.boardgamegeek.com',
    'bgg.cc',
    'www.bgg.cc',
}
BGG_API_HOSTS = {'boardgamegeek.com', 'www.boardgamegeek.com'}
BGG_IMAGE_DOMAINS = ('geekdo-images.com', 'boardgamegeek.com')
REQUEST_TIMEOUT = 5
MAX_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 0.5
MAX_XML_BYTES = 2 * 1024 * 1024
READ_CHUNK_SIZE = 64 * 1024
BGG_GAME_PATH = re.compile(r'^/boardgame/(\d+)(?:/[^/]+)?/?$')
BGG_CACHE_KEY_PREFIX = 'bgg_game_'
BGG_CACHE_TTL_SECONDS = 24 * 60 * 60

logger = logging.getLogger(__name__)
cache = caches[settings.BGG_CACHE_ALIAS]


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


class _BggRedirectHandler(HTTPRedirectHandler):
    max_repeats = 5
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlparse(newurl)
        if parsed.scheme != 'https' or parsed.hostname not in BGG_API_HOSTS:
            raise BggError(
                'BoardGameGeek przekierowało zapytanie na niedozwolony adres.',
                status=502,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_bgg_opener = build_opener(_BggRedirectHandler())


def _open_url(request):
    return _bgg_opener.open(request, timeout=REQUEST_TIMEOUT)


def _host_matches(hostname, domains):
    hostname = (hostname or '').lower()
    return any(hostname == domain or hostname.endswith(f'.{domain}') for domain in domains)


def sanitize_bgg_image_url(value: str) -> str:
    """Przepuść tylko bezpieczny URL obrazu z dozwolonych hostów BGG.

    Wymagany jest HTTPS bez danych logowania; inne adresy zamieniane są na
    pusty string, żeby nie trafiały do szablonów.
    """
    if not value:
        return ''
    value = value.strip()
    parsed = urlparse(value)
    if parsed.scheme != 'https' or not parsed.hostname:
        return ''
    if parsed.username or parsed.password:
        return ''
    if not _host_matches(parsed.hostname, BGG_IMAGE_DOMAINS):
        return ''
    return value


def _read_limited(response):
    headers = getattr(response, 'headers', None)
    content_length = headers.get('Content-Length') if headers is not None else None
    if content_length:
        try:
            if int(content_length) > MAX_XML_BYTES:
                raise BggError('Odpowiedź BoardGameGeek jest zbyt duża.', status=502)
        except ValueError:
            logger.warning(
                'BoardGameGeek returned an invalid Content-Length header.',
                exc_info=True,
            )

    chunks = []
    total = 0
    while True:
        chunk = response.read(READ_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_XML_BYTES:
            raise BggError('Odpowiedź BoardGameGeek jest zbyt duża.', status=502)
        chunks.append(chunk)
    return b''.join(chunks)


def parse_bgg_id(raw_value: str) -> int:
    """Wyciągnij dodatnie ID gry z liczby albo adresu strony BGG.

    Akceptowane są wyłącznie hosty i ścieżki BGG w formacie
    /boardgame/<ID>/; reszta kończy się BggValidationError.
    """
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
        request = Request(request_url, headers=headers)  # noqa: S310 - fixed https URL
        try:
            with _open_url(request) as response:
                status = getattr(response, 'status', 200)
                body = _read_limited(response) if status == HTTPStatus.OK else b''
        except HTTPError as exc:
            status = exc.code
            body = b''
            try:
                exc.close()
            except Exception:
                logger.warning(
                    'Failed to close BoardGameGeek HTTP error response.',
                    exc_info=True,
                )
        except (URLError, TimeoutError) as exc:
            if attempt < last_attempt:
                time.sleep(RETRY_DELAY_SECONDS * (attempt + 1))
                continue
            raise BggError(
                'Nie udało się połączyć z BoardGameGeek. Spróbuj ponownie później.',
                status=503,
            ) from exc

        if status == HTTPStatus.OK:
            return body
        if status == HTTPStatus.ACCEPTED:
            if attempt < last_attempt:
                time.sleep(RETRY_DELAY_SECONDS * (attempt + 1))
                continue
            raise BggError(
                'BoardGameGeek nadal przetwarza zapytanie. Spróbuj ponownie później.',
                status=503,
            )
        if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
            raise BggError(
                'BoardGameGeek odrzuciło autoryzację. Sprawdź konfigurację BGG_API_TOKEN.',
                status=502,
            )
        if status == HTTPStatus.NOT_FOUND:
            raise BggError(
                'Nie znaleziono gry o podanym ID w BoardGameGeek.',
                status=404,
            )
        if status in (
            HTTPStatus.INTERNAL_SERVER_ERROR,
            HTTPStatus.SERVICE_UNAVAILABLE,
        ):
            if attempt < last_attempt:
                time.sleep(RETRY_DELAY_SECONDS * (attempt + 1))
                continue
            raise BggError(
                'BoardGameGeek jest chwilowo niedostępne. Spróbuj ponownie później.',
                status=503,
            )
        raise BggError(
            f'BoardGameGeek zwróciło nieoczekiwany status HTTP {status}.',
            status=502,
        )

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
    upper_body = xml_body.upper()
    if b'<!DOCTYPE' in upper_body or b'<!ENTITY' in upper_body:
        raise BggError('BoardGameGeek zwróciło niedozwoloną strukturę XML.', status=502)

    try:
        root = ET.fromstring(xml_body)  # noqa: S314 - DOCTYPE/ENTITY rejected, size limited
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
        'image': sanitize_bgg_image_url(_node_value(item.find('image')) or ''),
        'thumbnail': sanitize_bgg_image_url(_node_value(item.find('thumbnail')) or ''),
        'min_players': _int_node(item, 'minplayers'),
        'max_players': _int_node(item, 'maxplayers'),
        'best_players': _best_players(item),
        'playing_time': _int_node(item, 'playingtime'),
        'min_playtime': _int_node(item, 'minplaytime'),
        'max_playtime': _int_node(item, 'maxplaytime'),
        'weight': weight,
        'bgg_url': BGG_GAME_URL.format(bgg_id=bgg_id),
    }


def _cache_key(bgg_id):
    return f'{BGG_CACHE_KEY_PREFIX}{bgg_id}'


def get_cached_game(bgg_id: int) -> dict | None:
    """Odczytaj grę z cache lub zwróć None, gdy wpis jest niedostępny."""
    try:
        value = cache.get(_cache_key(bgg_id))
    except Exception:
        logger.warning('Failed to read BGG game data from cache.', exc_info=True)
        return None
    return value if isinstance(value, dict) else None


def _cache_game(bgg_id, data):
    try:
        cache.set(_cache_key(bgg_id), data, BGG_CACHE_TTL_SECONDS)
    except Exception:
        logger.warning('Failed to store BGG game data in cache.', exc_info=True)


def fetch_game(raw_value: str, token: str | None = None) -> dict:
    """Pobierz grę z BGG, korzystając najpierw z cache."""
    bgg_id = parse_bgg_id(raw_value)
    cached = get_cached_game(bgg_id)
    if cached is not None:
        return cached

    token = _get_token(token)
    xml_body = _request_xml(bgg_id, token)
    data = _parse_game(xml_body, bgg_id)
    _cache_game(bgg_id, data)
    return data
