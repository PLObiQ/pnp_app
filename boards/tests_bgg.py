from datetime import datetime
from io import BytesIO
from urllib.error import HTTPError, URLError
from unittest.mock import patch

from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from boards.models import Event, EventSession, Game, GameTable
from boards.services import bgg


BGG_XML = b'''<?xml version="1.0" encoding="utf-8"?>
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
'''

MINIMAL_XML = b'''<?xml version="1.0" encoding="utf-8"?>
<items>
  <item type="boardgame" id="1">
    <name type="primary" value="Bez danych"/>
  </item>
</items>
'''

NO_BEST_XML = b'''<?xml version="1.0" encoding="utf-8"?>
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
'''


class FakeResponse:
    def __init__(self, body=b'', status=200):
        self.body = body
        self.status = status

    def read(self):
        return self.body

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
            bgg.parse_bgg_id(
                'https://bgg.cc/boardgame/459928/dungeon-crawler-carl-unstoppable'
            ),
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


class FetchGameTests(SimpleTestCase):
    def test_missing_token_raises_configuration_error(self):
        with patch.dict('os.environ', {'BGG_API_TOKEN': ''}):
            with self.assertRaises(bgg.BggConfigurationError):
                bgg.fetch_game('459928')

    @patch('boards.services.bgg.time.sleep')
    @patch('boards.services.bgg.urlopen')
    def test_fetches_and_maps_game_data(self, mock_urlopen, mock_sleep):
        mock_urlopen.return_value = FakeResponse(BGG_XML)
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

    @patch('boards.services.bgg.urlopen')
    def test_rounds_weight_to_two_decimal_places(self, mock_urlopen):
        xml = BGG_XML.replace(b'value="3.25"', b'value="1.1673"')
        mock_urlopen.return_value = FakeResponse(xml)
        game = bgg.fetch_game('459928', token='test-token')
        self.assertEqual(game['weight'], 1.17)

    @patch('boards.services.bgg.time.sleep')
    @patch('boards.services.bgg.urlopen')
    def test_retries_http_202(self, mock_urlopen, mock_sleep):
        mock_urlopen.side_effect = [
            FakeResponse(status=202),
            FakeResponse(BGG_XML),
        ]
        game = bgg.fetch_game('459928', token='test-token')
        self.assertEqual(game['bgg_id'], 459928)
        self.assertEqual(mock_urlopen.call_count, 2)
        mock_sleep.assert_called_once()

    @patch('boards.services.bgg.time.sleep')
    @patch('boards.services.bgg.urlopen')
    def test_retries_http_503(self, mock_urlopen, mock_sleep):
        mock_urlopen.side_effect = [
            http_error(503),
            FakeResponse(BGG_XML),
        ]
        game = bgg.fetch_game('459928', token='test-token')
        self.assertEqual(game['bgg_id'], 459928)
        self.assertEqual(mock_urlopen.call_count, 2)

    @patch('boards.services.bgg.time.sleep')
    @patch('boards.services.bgg.urlopen')
    def test_gives_up_after_repeated_202(self, mock_urlopen, mock_sleep):
        mock_urlopen.return_value = FakeResponse(status=202)
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 503)
        self.assertEqual(mock_urlopen.call_count, bgg.MAX_ATTEMPTS)

    @patch('boards.services.bgg.urlopen')
    def test_http_401_is_reported(self, mock_urlopen):
        mock_urlopen.side_effect = http_error(401)
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 502)

    @patch('boards.services.bgg.urlopen')
    def test_http_403_is_reported(self, mock_urlopen):
        mock_urlopen.side_effect = http_error(403)
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 502)

    @patch('boards.services.bgg.urlopen')
    def test_http_404_is_reported(self, mock_urlopen):
        mock_urlopen.side_effect = http_error(404)
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 404)

    @patch('boards.services.bgg.time.sleep')
    @patch('boards.services.bgg.urlopen')
    def test_http_500_is_reported_after_retries(self, mock_urlopen, mock_sleep):
        mock_urlopen.side_effect = http_error(500)
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 503)
        self.assertEqual(mock_urlopen.call_count, bgg.MAX_ATTEMPTS)

    @patch('boards.services.bgg.time.sleep')
    @patch('boards.services.bgg.urlopen')
    def test_timeout_is_reported_after_retries(self, mock_urlopen, mock_sleep):
        mock_urlopen.side_effect = URLError('timed out')
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 503)
        self.assertEqual(mock_urlopen.call_count, bgg.MAX_ATTEMPTS)

    @patch('boards.services.bgg.urlopen')
    def test_invalid_xml_is_reported(self, mock_urlopen):
        mock_urlopen.return_value = FakeResponse(b'<not-xml')
        with self.assertRaises(bgg.BggError) as context:
            bgg.fetch_game('459928', token='test-token')
        self.assertEqual(context.exception.status, 502)

    @patch('boards.services.bgg.urlopen')
    def test_missing_optional_data_does_not_raise(self, mock_urlopen):
        mock_urlopen.return_value = FakeResponse(MINIMAL_XML)
        game = bgg.fetch_game('1', token='test-token')
        self.assertEqual(game['name'], 'Bez danych')
        self.assertEqual(game['image'], '')
        self.assertEqual(game['thumbnail'], '')
        self.assertIsNone(game['min_players'])
        self.assertIsNone(game['max_players'])
        self.assertIsNone(game['best_players'])
        self.assertIsNone(game['playing_time'])
        self.assertIsNone(game['weight'])

    @patch('boards.services.bgg.urlopen')
    def test_missing_best_returns_none(self, mock_urlopen):
        mock_urlopen.return_value = FakeResponse(NO_BEST_XML)
        game = bgg.fetch_game('2', token='test-token')
        self.assertIsNone(game['best_players'])


class FetchBggEndpointTests(TestCase):
    def setUp(self):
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
        response = self.client.post(self.url, {'bgg_query': '999999'})

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()['error'], 'Nie znaleziono gry.')

    @patch('boards.views.fetch_game')
    def test_validation_error_is_returned_as_json(self, mock_fetch):
        mock_fetch.side_effect = bgg.BggValidationError('Podaj poprawne ID.')
        response = self.client.post(self.url, {'bgg_query': 'zle'})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['error'], 'Podaj poprawne ID.')

    def test_get_is_not_allowed(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 405)

    def test_csrf_is_required(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(self.url, {'bgg_query': '459928'})
        self.assertEqual(response.status_code, 403)

    @patch('boards.services.bgg.urlopen')
    def test_endpoint_uses_env_token_without_leaking_it(self, mock_urlopen):
        mock_urlopen.return_value = FakeResponse(BGG_XML)
        with patch.dict('os.environ', {'BGG_API_TOKEN': 'super-secret-token'}):
            response = self.client.post(self.url, {'bgg_query': '459928'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['bgg_id'], 459928)
        self.assertNotIn('super-secret-token', response.content.decode())
        request = mock_urlopen.call_args.args[0]
        self.assertEqual(request.get_header('Authorization'), 'Bearer super-secret-token')
        self.assertEqual(Game.objects.count(), 0)

    @patch('boards.services.bgg.urlopen')
    def test_missing_token_returns_configuration_error(self, mock_urlopen):
        with patch.dict('os.environ', {'BGG_API_TOKEN': ''}):
            response = self.client.post(self.url, {'bgg_query': '459928'})

        self.assertEqual(response.status_code, 503)
        self.assertIn('BGG_API_TOKEN', response.json()['error'])
        mock_urlopen.assert_not_called()


class CreateTableBggTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='BGG')
        self.start = timezone.make_aware(datetime(2026, 12, 5, 17, 0))
        self.end = timezone.make_aware(datetime(2026, 12, 5, 23, 0))
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=self.start,
            end_datetime=self.end,
        )
        GameTable.objects.create(
            event=self.event,
            session=self.session,
            table_number=1,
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

    def test_weight_is_rounded_to_two_decimal_places(self):
        response = self.client.post(self.url, self.payload(weight='1.1673'))

        self.assertEqual(response.status_code, 302)
        game = Game.objects.get(name='Gra z BGG')
        self.assertEqual(game.weight, 1.17)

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
        self.assertContains(response, 'powered_by_bgg.png')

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
