import pathlib
import xml.etree.ElementTree as ET
from datetime import datetime
from io import BytesIO
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.templatetags.static import static
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from boards.models import Event, EventSession, Game, GameTable
from boards.services import bgg
from boards.views import BGG_RATE_LIMIT

from .helpers import StaticFilesStorageMixin


def trusted_xml(value):
    return ET.XML(value)


BGG_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<items termsofuse="https://boardgamegeek.com/xmlapi/termsofuse">
  <item type="boardgame" id="459928">
    <thumbnail value="https://cf.geekdo-images.com/thumb.jpg"/>
    <image value="https://cf.geekdo-images.com/image.jpg"/>
    <name type="primary" sortindex="1" value="Dungeon Crawler Carl: Unstoppable"/>
    <name type="alternate" sortindex="1" value="DCC"/>
    <minplayers value="1"/>
    <maxplayers value="6"/>
    <playingtime value="90"/>
    <minplaytime value="60"/>
    <maxplaytime value="120"/>
    <statistics>
      <ratings>
        <averageweight value="3.25"/>
      </ratings>
    </statistics>
    <poll name="suggested_numplayers" title="Suggested Player Count">
      <results numplayers="1">
        <result value="Best" numvotes="2"/>
        <result value="Recommended" numvotes="10"/>
      </results>
      <results numplayers="4">
        <result value="Best" numvotes="9"/>
      </results>
      <results numplayers="5">
        <result value="Best" numvotes="9"/>
      </results>
    </poll>
  </item>
</items>
"""

MINIMAL_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<items>
  <item type="boardgame" id="1">
    <name type="primary" value="Bez danych"/>
  </item>
</items>
"""

NO_BEST_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<items>
  <item type="boardgame" id="2">
    <name type="primary" value="Bez Best"/>
    <poll name="suggested_numplayers">
      <results numplayers="2">
        <result value="Recommended" numvotes="20"/>
      </results>
    </poll>
  </item>
</items>
"""


class FakeResponse:
    def __init__(self, body=b'', status=200, headers=None):
        self.body = body
        self.status = status
        self.headers = headers or {}

    def read(self, size=-1):
        if size is None or size < 0:
            data = self.body
            self.body = b''
            return data
        data = self.body[:size]
        self.body = self.body[size:]
        return data

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def http_error(code):
    return HTTPError(
        'https://boardgamegeek.com/xmlapi2/thing?id=1&stats=1',
        code,
        'error',
        {},
        BytesIO(b''),
    )


class ParseBggIdTests(SimpleTestCase):
    def test_accepts_numeric_id(self):
        self.assertEqual(bgg.parse_bgg_id('459928'), 459928)
        self.assertEqual(bgg.parse_bgg_id(' 459928 '), 459928)

    def test_accepts_boardgamegeek_url(self):
        self.assertEqual(
            bgg.parse_bgg_id('https://boardgamegeek.com/boardgame/459928/'),
            459928,
        )

    def test_accepts_bgg_cc_url(self):
        self.assertEqual(
            bgg.parse_bgg_id('https://bgg.cc/boardgame/459928/'),
            459928,
        )

    def test_accepts_url_with_game_slug(self):
        self.assertEqual(
            bgg.parse_bgg_id('https://bgg.cc/boardgame/459928/dungeon-crawler-carl-unstoppable'),
            459928,
        )

    def test_accepts_url_with_game_slug_and_trailing_slash(self):
        self.assertEqual(
            bgg.parse_bgg_id(
                'https://boardgamegeek.com/boardgame/459928/dungeon-crawler-carl-unstoppable/'
            ),
            459928,
        )

    def test_rejects_empty_value(self):
        with self.assertRaises(bgg.BggValidationError):
            bgg.parse_bgg_id('')

    def test_rejects_non_bgg_url(self):
        with self.assertRaises(bgg.BggValidationError):
            bgg.parse_bgg_id('https://example.com/boardgame/459928/')

    def test_rejects_invalid_path(self):
        with self.assertRaises(bgg.BggValidationError):
            bgg.parse_bgg_id('https://boardgamegeek.com/user/459928')

    def test_rejects_invalid_numeric_id(self):
        with self.assertRaises(bgg.BggValidationError):
            bgg.parse_bgg_id('0')
        with self.assertRaises(bgg.BggValidationError):
            bgg.parse_bgg_id('-5')

    def test_rejects_url_with_zero_id(self):
        with self.assertRaises(bgg.BggValidationError):
            bgg.parse_bgg_id('https://boardgamegeek.com/boardgame/0/')

    def test_rejects_non_http_scheme(self):
        with self.assertRaises(bgg.BggValidationError):
            bgg.parse_bgg_id('file:///etc/passwd')
        with self.assertRaises(bgg.BggValidationError):
            bgg.parse_bgg_id('file://boardgamegeek.com/boardgame/1/')


class BggImageUrlTests(SimpleTestCase):
    def test_accepts_official_https_hosts(self):
        self.assertEqual(
            bgg.sanitize_bgg_image_url('https://cf.geekdo-images.com/thumb.jpg'),
            'https://cf.geekdo-images.com/thumb.jpg',
        )
        self.assertEqual(
            bgg.sanitize_bgg_image_url('https://boardgamegeek.com/image.jpg'),
            'https://boardgamegeek.com/image.jpg',
        )

    def test_rejects_non_https_or_foreign_hosts(self):
        self.assertEqual(
            bgg.sanitize_bgg_image_url('http://cf.geekdo-images.com/a.jpg'),
            '',
        )
        self.assertEqual(
            bgg.sanitize_bgg_image_url('https://evil.example/a.jpg'),
            '',
        )
        self.assertEqual(
            bgg.sanitize_bgg_image_url(
                'https://cf.geekdo-images.com.evil.example/a.jpg',
            ),
            '',
        )

    def test_rejects_credentials_and_empty_values(self):
        self.assertEqual(
            bgg.sanitize_bgg_image_url(
                'https://user:pass@cf.geekdo-images.com/a.jpg',
            ),
            '',
        )
        self.assertEqual(bgg.sanitize_bgg_image_url(''), '')
        self.assertEqual(bgg.sanitize_bgg_image_url(None), '')


class BggRedirectHandlerTests(SimpleTestCase):
    def test_rejects_redirect_to_foreign_host(self):
        handler = bgg._BggRedirectHandler()
        with self.assertRaises(bgg.BggError):
            handler.redirect_request(None, None, 302, 'Found', {}, 'https://evil.example/')

    def test_rejects_insecure_redirect(self):
        handler = bgg._BggRedirectHandler()
        with self.assertRaises(bgg.BggError):
            handler.redirect_request(
                None,
                None,
                302,
                'Found',
                {},
                'http://boardgamegeek.com/',
            )

    @patch.object(bgg.HTTPRedirectHandler, 'redirect_request', return_value='ok')
    def test_allows_redirect_to_bgg_api_host(self, mock_redirect):
        handler = bgg._BggRedirectHandler()

        result = handler.redirect_request(
            None,
            None,
            302,
            'Found',
            {},
            'https://boardgamegeek.com/xmlapi2/thing?id=1',
        )

        self.assertEqual(result, 'ok')
        mock_redirect.assert_called_once()


class BggHelpersTests(SimpleTestCase):
    @patch.object(bgg._bgg_opener, 'open', return_value='response')
    def test_open_url_uses_configured_timeout(self, mock_open):
        request = object()

        self.assertEqual(bgg._open_url(request), 'response')
        mock_open.assert_called_once_with(request, timeout=bgg.REQUEST_TIMEOUT)

    def test_node_value_reads_text_and_handles_missing_value(self):
        self.assertEqual(bgg._node_value(trusted_xml('<x>abc</x>')), 'abc')
        self.assertIsNone(bgg._node_value(trusted_xml('<x></x>')))
        self.assertIsNone(bgg._node_value(None))

    def test_numeric_nodes_return_none_for_invalid_values(self):
        item = trusted_xml(
            '<item><minplayers value="abc"/><averageweight value="abc"/></item>',
        )

        self.assertIsNone(bgg._int_node(item, 'minplayers'))
        self.assertIsNone(bgg._float_node(item, 'averageweight'))

    def test_primary_name_skips_non_primary_and_falls_back(self):
        mixed = trusted_xml(
            '<item><name type="alternate" value="Alt"/>'
            '<name type="primary" value="Główna"/></item>',
        )
        fallback = trusted_xml(
            '<item><name type="alternate" value="Alt"/></item>',
        )
        second_value = trusted_xml(
            '<item><name type="alternate"/><name type="alternate" value="Alt"/></item>',
        )
        empty = trusted_xml('<item><name type="alternate"/></item>')

        self.assertEqual(bgg._primary_name(mixed), 'Główna')
        self.assertEqual(bgg._primary_name(fallback), 'Alt')
        self.assertEqual(bgg._primary_name(second_value), 'Alt')
        self.assertEqual(bgg._primary_name(empty), '')

    def test_best_players_skips_invalid_counts_and_votes(self):
        item = trusted_xml(
            '<item><poll name="suggested_numplayers">'
            '<results numplayers="all"><result value="Best" numvotes="1"/></results>'
            '<results numplayers="2"><result value="Best" numvotes="abc"/></results>'
            '<results numplayers="3"><result value="Best" numvotes="2"/></results>'
            '</poll></item>',
        )

        self.assertEqual(bgg._best_players(item), 3)

    def test_parse_game_requires_item_and_falls_back_on_invalid_id(self):
        with self.assertRaises(bgg.BggError) as context:
            bgg._parse_game(b'<items></items>', 1)
        self.assertEqual(context.exception.status, 404)

        data = bgg._parse_game(
            b'<items><item id="abc"><name type="primary" value="Gra"/></item></items>',
            77,
        )
        self.assertEqual(data['bgg_id'], 77)

    def test_parse_game_rejects_billion_laughs_payload(self):
        payload = (
            b'<?xml version="1.0"?>'
            b'<!DOCTYPE lolz [<!ENTITY lol "lol">]>'
            b'<item id="1"><name type="primary" value="&lol;"/></item>'
        )

        with self.assertRaises(bgg.BggError) as context:
            bgg._parse_game(payload, 1)

        self.assertEqual(context.exception.status, 502)

    def test_parse_game_rejects_external_entity_payload(self):
        payload = (
            b'<?xml version="1.0"?>'
            b'<!DOCTYPE data [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            b'<item id="1"><name type="primary" value="&xxe;"/></item>'
        )

        with self.assertRaises(bgg.BggError) as context:
            bgg._parse_game(payload, 1)

        self.assertEqual(context.exception.status, 502)


class FetchGameTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_missing_token_raises_configuration_error(self):
        with (
            patch.dict('os.environ', {'BGG_API_TOKEN': ''}),
            self.assertRaises(
                bgg.BggConfigurationError,
            ),
        ):
            bgg.fetch_game('459928')

    @patch('boards.services.bgg.time.sleep')
    @patch('boards.services.bgg._open_url')
    def test_fetches_and_maps_game_data(self, mock_open, mock_sleep):
        mock_open.return_value = FakeResponse(BGG_XML)
        game = bgg.fetch_game('459928', token='test-token')

        self.assertEqual(game['bgg_id'], 459928)
        self.assertEqual(game['name'], 'Dungeon Crawler Carl: Unstoppable')
        self.assertEqual(game['thumbnail'], 'https://cf.geekdo-images.com/thumb.jpg')
        self.assertEqual(game['image'], 'https://cf.geekdo-images.com/image.jpg')
        self.assertEqual(game['min_players'], 1)
        self.assertEqual(game['max_players'], 6)
        self.assertEqual(game['best_players'], 4)
        self.assertEqual(game['playing_time'], 90)
        self.assertEqual(game['min_playtime'], 60)
        self.assertEqual(game['max_playtime'], 120)
        self.assertEqual(game['weight'], 3.25)
        self.assertEqual(game['bgg_url'], 'https://boardgamegeek.com/boardgame/459928/')
        mock_sleep.assert_not_called()

    @patch('boards.services.bgg._open_url')
    def test_caches_successful_response(self, mock_open):
        mock_open.return_value = FakeResponse(BGG_XML)
        first = bgg.fetch_game('459928', token='test-token')
        second = bgg.fetch_game('459928', token='test-token')

        self.assertEqual(first, second)
        self.assertEqual(mock_open.call_count, 1)
        self.assertEqual(bgg.get_cached_game(459928), first)

    @patch('boards.services.bgg._open_url')
    def test_cached_game_does_not_require_token(self, mock_open):
        mock_open.return_value = FakeResponse(BGG_XML)
        bgg.fetch_game('459928', token='test-token')

        with patch.dict('os.environ', {'BGG_API_TOKEN': ''}):
            game = bgg.fetch_game('459928')

        self.assertEqual(game['bgg_id'], 459928)
        self.assertEqual(mock_open.call_count, 1)

    @patch('boards.services.bgg._open_url')
    def test_expired_cache_refetches_game(self, mock_open):
        mock_open.side_effect = [FakeResponse(BGG_XML), FakeResponse(BGG_XML)]
        bgg.fetch_game('459928', token='test-token')
        cache.delete(f'{bgg.BGG_CACHE_KEY_PREFIX}459928')
        bgg.fetch_game('459928', token='test-token')

        self.assertEqual(mock_open.call_count, 2)

    @patch('boards.services.bgg._open_url')
    def test_errors_are_not_cached(self, mock_open):
        mock_open.side_effect = [http_error(404), FakeResponse(BGG_XML)]
        with self.assertRaises(bgg.BggError):
            bgg.fetch_game('459928', token='test-token')
        game = bgg.fetch_game('459928', token='test-token')

        self.assertEqual(game['bgg_id'], 459928)
        self.assertEqual(mock_open.call_count, 2)
        self.assertIsNotNone(bgg.get_cached_game(459928))

    @patch('boards.services.bgg._open_url')
    def test_request_uses_fixed_https_bgg_host(self, mock_open):
        mock_open.return_value = FakeResponse(MINIMAL_XML)

        bgg.fetch_game('1', token='test-token')

        request = mock_open.call_args.args[0]
        self.assertEqual(request.full_url, bgg.BGG_API_URL.format(bgg_id=1))
        self.assertTrue(request.full_url.startswith('https://boardgamegeek.com/'))

    @patch('boards.services.bgg._open_url')
    def test_cache_backend_failure_falls_back_to_live_fetch(self, mock_open):
        mock_open.return_value = FakeResponse(BGG_XML)
        with (
            patch('boards.services.bgg.cache.get', side_effect=RuntimeError),
            patch('boards.services.bgg.cache.set', side_effect=RuntimeError),
            self.assertLogs('boards.services.bgg', level='WARNING') as logs,
        ):
            game = bgg.fetch_game('459928', token='test-token')

        self.assertEqual(game['bgg_id'], 459928)
        self.assertEqual(mock_open.call_count, 1)
        self.assertIn('Failed to read BGG game data from cache.', logs.output[0])
        self.assertIn('Failed to store BGG game data in cache.', logs.output[1])

    @patch('boards.services.bgg._open_url')
    def test_rounds_weight_to_two_decimal_places(self, mock_open):
        xml = BGG_XML.replace(b'value="3.25"', b'value="1.1673"')
        mock_open.return_value = FakeResponse(xml)
        game = bgg.fetch_game('459928', token='test-token')
        self.assertEqual(game['weight'], 1.17)

    @patch('boards.services.bgg.time.sleep')
    @patch('boards.services.bgg._open_url')
    def test_retries_http_202(self, mock_open, mock_sleep):
        mock_open.side_effect = [
            FakeResponse(status=202),
            FakeResponse(BGG_XML),
        ]
        game = bgg.fetch_game('459928', token='test-token')
        self.assertEqual(game['bgg_id'], 459928)
        self.assertEqual(mock_open.call_count, 2)
        mock_sleep.assert_called_once()

    @patch('boards.services.bgg.time.sleep')
    @patch('boards.services.bgg._open_url')
    def test_retries_http_503(self, mock_open, mock_sleep):
        mock_open.side_effect = [
            http_error(503),
            FakeResponse(BGG_XML),
        ]
        game = bgg.fetch_game('459928', token='test-token')
        self.assertEqual(game['bgg_id'], 459928)
        self.assertEqual(mock_open.call_count, 2)

    @patch('boards.services.bgg.time.sleep')
    @patch('boards.services.bgg._open_url')
    def test_gives_up_after_repeated_202(self, mock_open, mock_sleep):
        mock_open.return_value = FakeResponse(status=202)
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 503)
        self.assertEqual(mock_open.call_count, bgg.MAX_ATTEMPTS)

    @patch('boards.services.bgg._open_url')
    def test_http_401_is_reported(self, mock_open):
        mock_open.side_effect = http_error(401)
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 502)

    @patch('boards.services.bgg._open_url')
    def test_http_403_is_reported(self, mock_open):
        mock_open.side_effect = http_error(403)
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 502)

    @patch('boards.services.bgg._open_url')
    def test_http_404_is_reported(self, mock_open):
        mock_open.side_effect = http_error(404)
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 404)

    @patch('boards.services.bgg.time.sleep')
    @patch('boards.services.bgg._open_url')
    def test_http_500_is_reported_after_retries(self, mock_open, mock_sleep):
        mock_open.side_effect = http_error(500)
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 503)
        self.assertEqual(mock_open.call_count, bgg.MAX_ATTEMPTS)

    @patch('boards.services.bgg.time.sleep')
    @patch('boards.services.bgg._open_url')
    def test_timeout_is_reported_after_retries(self, mock_open, mock_sleep):
        mock_open.side_effect = URLError('timed out')
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 503)
        self.assertEqual(mock_open.call_count, bgg.MAX_ATTEMPTS)

    @patch('boards.services.bgg._open_url')
    def test_invalid_xml_is_reported(self, mock_open):
        mock_open.return_value = FakeResponse(b'<not-xml')
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 502)

    @patch('boards.services.bgg._open_url')
    def test_empty_xml_is_rejected(self, mock_open):
        mock_open.return_value = FakeResponse(b'')
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 502)

    @patch('boards.services.bgg._open_url')
    def test_doctype_is_rejected(self, mock_open):
        unsafe_xml = (
            b'<?xml version="1.0"?><!DOCTYPE items [<!ENTITY x "boom">]>'
            b'<items><item id="1"><name type="primary" value="&x;"/></item></items>'
        )
        mock_open.return_value = FakeResponse(unsafe_xml)
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('1', token='test-token')
        self.assertEqual(context.exception.status, 502)

    @patch('boards.services.bgg._open_url')
    def test_oversized_content_length_is_rejected(self, mock_open):
        mock_open.return_value = FakeResponse(
            BGG_XML,
            headers={'Content-Length': str(bgg.MAX_XML_BYTES + 1)},
        )
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 502)

    @patch('boards.services.bgg._open_url')
    def test_valid_content_length_is_accepted(self, mock_open):
        mock_open.return_value = FakeResponse(
            MINIMAL_XML,
            headers={'Content-Length': str(len(MINIMAL_XML))},
        )

        game = bgg.fetch_game('1', token='test-token')

        self.assertEqual(game['name'], 'Bez danych')

    @patch('boards.services.bgg._open_url')
    def test_invalid_content_length_is_ignored(self, mock_open):
        mock_open.return_value = FakeResponse(
            MINIMAL_XML,
            headers={'Content-Length': 'nie-liczba'},
        )

        with self.assertLogs('boards.services.bgg', level='WARNING') as logs:
            game = bgg.fetch_game('1', token='test-token')

        self.assertEqual(game['name'], 'Bez danych')
        self.assertIn('invalid Content-Length header', logs.output[0])

    @patch('boards.services.bgg.MAX_ATTEMPTS', 0)
    def test_zero_attempts_is_reported(self):
        with self.assertRaises(bgg.BggError) as context:
            bgg._request_xml(1, 'token')

        self.assertEqual(context.exception.status, 503)

    @patch('boards.services.bgg.MAX_ATTEMPTS', 1)
    @patch('boards.services.bgg._open_url')
    def test_http_error_close_failure_is_ignored(self, mock_open):
        error = http_error(418)
        error.close = Mock(side_effect=RuntimeError('close failed'))
        mock_open.side_effect = error

        with (
            self.assertLogs(
                'boards.services.bgg',
                level='WARNING',
            ) as logs,
            self.assertRaises(bgg.BggError) as context,
        ):
            bgg.fetch_game('1', token='test-token')

        self.assertEqual(context.exception.status, 502)
        self.assertIn('418', str(context.exception))
        self.assertIn('Failed to close BoardGameGeek HTTP error response.', logs.output[0])

    @patch('boards.services.bgg.MAX_XML_BYTES', 10)
    @patch('boards.services.bgg._open_url')
    def test_oversized_stream_is_rejected(self, mock_open):
        mock_open.return_value = FakeResponse(b'x' * 11)
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 502)

    @patch('boards.services.bgg._open_url')
    def test_untrusted_thumbnail_is_discarded(self, mock_open):
        xml = BGG_XML.replace(
            b'https://cf.geekdo-images.com/thumb.jpg',
            b'https://evil.example/thumb.jpg',
        )
        mock_open.return_value = FakeResponse(xml)
        game = bgg.fetch_game('459928', token='test-token')

        self.assertEqual(game['thumbnail'], '')
        self.assertEqual(game['image'], 'https://cf.geekdo-images.com/image.jpg')

    @patch('boards.services.bgg._open_url')
    def test_missing_optional_data_does_not_raise(self, mock_open):
        mock_open.return_value = FakeResponse(MINIMAL_XML)
        game = bgg.fetch_game('1', token='test-token')
        self.assertEqual(game['name'], 'Bez danych')
        self.assertEqual(game['image'], '')
        self.assertEqual(game['thumbnail'], '')
        self.assertIsNone(game['min_players'])
        self.assertIsNone(game['max_players'])
        self.assertIsNone(game['best_players'])
        self.assertIsNone(game['playing_time'])
        self.assertIsNone(game['weight'])

    @patch('boards.services.bgg._open_url')
    def test_missing_best_returns_none(self, mock_open):
        mock_open.return_value = FakeResponse(NO_BEST_XML)
        game = bgg.fetch_game('2', token='test-token')
        self.assertIsNone(game['best_players'])


class FetchBggEndpointTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.url = reverse('boards:fetch_bgg_game')

    @patch('boards.views.fetch_game')
    def test_success_returns_json_without_saving_game(self, mock_fetch):
        mock_fetch.return_value = {
            'bgg_id': 459928,
            'name': 'Dungeon Crawler Carl',
            'min_players': 1,
            'max_players': 6,
            'best_players': 4,
        }
        response = self.client.post(self.url, {'bgg_query': '459928'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['bgg_id'], 459928)
        self.assertEqual(Game.objects.count(), 0)
        mock_fetch.assert_called_once_with('459928')

    @patch('boards.views.fetch_game')
    def test_service_error_is_returned_as_json(self, mock_fetch):
        mock_fetch.side_effect = bgg.BggError('Nie znaleziono gry.', status=404)
        with self.assertLogs('boards.views', level='WARNING') as logs:
            response = self.client.post(self.url, {'bgg_query': '999999'})

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()['error'], 'Nie znaleziono gry.')
        self.assertIn('bgg_request_failed status=404', logs.output[0])

    def test_validation_error_is_returned_as_json(self):
        response = self.client.post(self.url, {'bgg_query': 'zle'})

        self.assertEqual(response.status_code, 400)
        self.assertIn('Podaj poprawne ID', response.json()['error'])

    def test_get_is_not_allowed(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 405)

    def test_csrf_is_required(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(self.url, {'bgg_query': '459928'})
        self.assertEqual(response.status_code, 403)

    @patch('boards.services.bgg._open_url')
    def test_endpoint_uses_env_token_without_leaking_it(self, mock_open):
        mock_open.return_value = FakeResponse(BGG_XML)
        with patch.dict('os.environ', {'BGG_API_TOKEN': 'super-secret-token'}):
            response = self.client.post(self.url, {'bgg_query': '459928'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['bgg_id'], 459928)
        self.assertNotIn('super-secret-token', response.content.decode())
        request = mock_open.call_args.args[0]
        self.assertEqual(request.get_header('Authorization'), 'Bearer super-secret-token')
        self.assertEqual(Game.objects.count(), 0)

    @patch('boards.services.bgg._open_url')
    def test_missing_token_returns_configuration_error(self, mock_open):
        with patch.dict('os.environ', {'BGG_API_TOKEN': ''}):
            response = self.client.post(self.url, {'bgg_query': '459928'})

        self.assertEqual(response.status_code, 503)
        self.assertIn('BGG_API_TOKEN', response.json()['error'])
        mock_open.assert_not_called()

    @patch('boards.views.fetch_game')
    def test_rate_limit_returns_429_after_limit(self, mock_fetch):
        mock_fetch.return_value = {'bgg_id': 459928, 'name': 'Gra'}
        with patch('boards.views.BGG_RATE_LIMIT', BGG_RATE_LIMIT._replace(max=1)):
            first = self.client.post(self.url, {'bgg_query': '459928'})
            second = self.client.post(self.url, {'bgg_query': '459928'})

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)
        self.assertIn('Zbyt wiele zapytań', second.json()['error'])
        self.assertEqual(mock_fetch.call_count, 1)

    @patch('boards.views.fetch_game')
    def test_rate_limit_is_per_client_address(self, mock_fetch):
        mock_fetch.return_value = {'bgg_id': 459928, 'name': 'Gra'}
        with patch('boards.views.BGG_RATE_LIMIT', BGG_RATE_LIMIT._replace(max=1)):
            first = self.client.post(
                self.url,
                {'bgg_query': '459928'},
                REMOTE_ADDR='10.0.0.1',
            )
            second = self.client.post(
                self.url,
                {'bgg_query': '459928'},
                REMOTE_ADDR='10.0.0.2',
            )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(mock_fetch.call_count, 2)

    @override_settings(TRUSTED_PROXY_IPS={'10.0.0.5'})
    @patch('boards.views.fetch_game')
    def test_rate_limit_uses_forwarded_client_address(self, mock_fetch):
        mock_fetch.return_value = {'bgg_id': 459928, 'name': 'Gra'}
        with patch('boards.views.BGG_RATE_LIMIT', BGG_RATE_LIMIT._replace(max=1)):
            first = self.client.post(
                self.url,
                {'bgg_query': '459928'},
                REMOTE_ADDR='10.0.0.5',
                HTTP_X_FORWARDED_FOR='203.0.113.1',
            )
            second = self.client.post(
                self.url,
                {'bgg_query': '459928'},
                REMOTE_ADDR='10.0.0.5',
                HTTP_X_FORWARDED_FOR='203.0.113.2',
            )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(mock_fetch.call_count, 2)

    @patch('boards.views.fetch_game')
    def test_cached_game_bypasses_rate_limit(self, mock_fetch):
        cached = {'bgg_id': 459928, 'name': 'Gra z cache'}
        mock_fetch.return_value = cached
        with (
            patch('boards.views.get_cached_game', return_value=cached),
            patch('boards.views._bgg_rate_limit_exceeded') as mock_rate_limit,
        ):
            response = self.client.post(self.url, {'bgg_query': '459928'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['name'], 'Gra z cache')
        mock_rate_limit.assert_not_called()


class CreateTableBggTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.event = Event.objects.create(name='BGG')
        self.start = timezone.make_aware(datetime(2030, 12, 5, 17, 0))
        self.end = timezone.make_aware(datetime(2030, 12, 5, 23, 0))
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=self.start,
            end_datetime=self.end,
        )
        GameTable.objects.create(
            session=self.session,
            table_number=3,
        )
        self.url = reverse(
            'boards:create_table',
            args=[self.event.pk, self.session.pk],
        )

    def payload(self, **overrides):
        data = {
            'session': self.session.pk,
            'host_name': 'Marcin',
            'auto_join': '',
            'name': 'Gra z BGG',
            'start_datetime': self.start.strftime('%Y-%m-%dT%H:%M'),
            'length_minutes': '90',
            'weight': '3.25',
            'min_players': '1',
            'max_players': '4',
            'best_players': '4',
            'reservation_threshold': '3',
            'comment': '',
            'link': 'https://boardgamegeek.com/boardgame/459928/',
            'bgg_id': '459928',
            'bgg_thumbnail': 'https://cf.geekdo-images.com/thumb.jpg',
            'bgg_query': '459928',
        }
        data.update(overrides)
        return data

    def test_create_saves_bgg_fields_and_thumbnail(self):
        response = self.client.post(self.url, self.payload())

        self.assertEqual(response.status_code, 302)
        game = Game.objects.get(name='Gra z BGG')
        self.assertEqual(game.bgg_id, 459928)
        self.assertEqual(game.min_players, 1)
        self.assertEqual(game.best_players, 4)
        self.assertEqual(game.thumbnail, 'https://cf.geekdo-images.com/thumb.jpg')
        self.assertEqual(game.link, 'https://boardgamegeek.com/boardgame/459928/')

    def test_create_discards_untrusted_bgg_thumbnail(self):
        response = self.client.post(
            self.url,
            self.payload(bgg_thumbnail='https://evil.example/thumb.jpg'),
        )

        self.assertEqual(response.status_code, 302)
        game = Game.objects.get(name='Gra z BGG')
        self.assertEqual(game.thumbnail, '')

    def test_weight_is_rounded_to_two_decimal_places(self):
        response = self.client.post(self.url, self.payload(weight='1.1673'))

        self.assertEqual(response.status_code, 302)
        game = Game.objects.get(name='Gra z BGG')
        self.assertEqual(game.weight, 1.17)

    def test_link_without_scheme_is_saved_with_https(self):
        response = self.client.post(
            self.url,
            self.payload(link='boardgamegeek.com/boardgame/1'),
        )

        self.assertEqual(response.status_code, 302)
        game = Game.objects.get(name='Gra z BGG')
        self.assertEqual(game.link, 'https://boardgamegeek.com/boardgame/1')

    def test_create_uses_bgg_url_when_link_is_empty(self):
        response = self.client.post(self.url, self.payload(link=''))

        self.assertEqual(response.status_code, 302)
        game = Game.objects.get(name='Gra z BGG')
        self.assertEqual(game.link, 'https://boardgamegeek.com/boardgame/459928/')

    def test_threshold_falls_back_to_best_capped_by_max_players(self):
        response = self.client.post(
            self.url,
            self.payload(best_players='5', max_players='4', reservation_threshold=''),
        )

        self.assertEqual(response.status_code, 302)
        game = Game.objects.get(name='Gra z BGG')
        self.assertEqual(game.reservation_threshold, 4)

    def test_threshold_falls_back_to_best_when_below_max_players(self):
        response = self.client.post(
            self.url,
            self.payload(best_players='3', max_players='6', reservation_threshold=''),
        )

        self.assertEqual(response.status_code, 302)
        game = Game.objects.get(name='Gra z BGG')
        self.assertEqual(game.reservation_threshold, 3)

    def test_missing_best_and_threshold_requires_manual_threshold(self):
        response = self.client.post(
            self.url,
            self.payload(best_players='', reservation_threshold=''),
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn('reservation_threshold', response.context['form'].errors)
        self.assertFalse(Game.objects.filter(name='Gra z BGG').exists())

    def test_min_players_above_max_players_is_rejected(self):
        response = self.client.post(
            self.url,
            self.payload(min_players='6', max_players='4'),
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn('min_players', response.context['form'].errors)
        self.assertFalse(Game.objects.filter(name='Gra z BGG').exists())

    def test_form_renders_bgg_controls_and_attribution(self):
        response = self.client.get(self.url)

        self.assertContains(response, 'id_bgg_query')
        self.assertContains(response, 'id="bgg-fetch"')
        self.assertContains(response, static('boards/powered_by_bgg.png'))
        self.assertContains(response, static('boards/create_table.js'))

        script_path = finders.find('boards/create_table.js')
        self.assertIsNotNone(script_path)
        script = pathlib.Path(script_path).read_text()
        self.assertIn("setField('name', data.name)", script)
        self.assertIn("setField('bgg_thumbnail'", script)

    def test_board_card_shows_thumbnail(self):
        self.client.post(self.url, self.payload())
        response = self.client.get(reverse('boards:board', args=[self.event.pk]))

        self.assertContains(response, 'https://cf.geekdo-images.com/thumb.jpg')
        self.assertContains(response, 'Okładka gry Gra z BGG')

    def test_game_detail_shows_thumbnail_and_bgg_id(self):
        self.client.post(self.url, self.payload())
        game = Game.objects.get(name='Gra z BGG')
        response = self.client.get(reverse('boards:game_detail', args=[game.pk]))

        self.assertContains(response, 'https://cf.geekdo-images.com/thumb.jpg')
        self.assertContains(response, 'ID BGG: 459928')
        self.assertContains(response, 'Zobacz w BoardGameGeek')
