import importlib
import json
import os
import tempfile
from datetime import date, datetime, time, timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from config.settings import (
    env_bool,
    env_list,
    proxy_ssl_header,
    require_secret_key,
)

from boards.forms import CreateTableForm
from boards.management.commands import fetch_demo_bgg as fetch_demo_bgg_module
from boards.management.commands import seed_demo as seed_demo_module
from boards.models import (
    Event,
    EventSession,
    Game,
    GameTable,
    Player,
    _local,
    ensure_spontaneous_tables,
    promote_reserve_after_player_delete,
)
from boards.services.bgg import BggError
from boards.services.rate_limit import get_client_ip, rate_limit_exceeded
from boards.views import SIGNUP_RATE_LIMIT, TABLE_RATE_LIMIT

from .helpers import DAY_ONE, DAY_TWO, aware, local_input

class RateLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        self.event = Event.objects.create(name='Limity')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        table = GameTable.objects.create(
            session=self.session, table_number=3,
        )
        self.game = Game.objects.create(
            table=table,
            name='Gra',
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=60,
            max_players=10,
        )
        self.join_url = reverse('boards:join', args=[self.game.pk])
        self.create_url = reverse(
            'boards:create_table', args=[self.event.pk, self.session.pk],
        )

    def tearDown(self):
        cache.clear()

    @override_settings(TRUSTED_PROXY_IPS=set())
    def test_client_ip_ignores_forwarded_header_without_trusted_proxy(self):
        request = RequestFactory().post('/')
        request.META['REMOTE_ADDR'] = '198.51.100.7'
        request.META['HTTP_X_FORWARDED_FOR'] = '203.0.113.9'

        self.assertEqual(get_client_ip(request), '198.51.100.7')

    @override_settings(TRUSTED_PROXY_IPS={'10.0.0.5', '10.0.0.6'})
    def test_client_ip_uses_forwarded_chain_behind_trusted_proxy(self):
        request = RequestFactory().post('/')
        request.META['REMOTE_ADDR'] = '10.0.0.5'
        request.META['HTTP_X_FORWARDED_FOR'] = '203.0.113.9, 10.0.0.6'

        self.assertEqual(get_client_ip(request), '203.0.113.9')

    @override_settings(TRUSTED_PROXY_IPS={'10.0.0.5'})
    def test_client_ip_trusted_proxy_without_forwarded_header(self):
        request = RequestFactory().post('/')
        request.META['REMOTE_ADDR'] = '10.0.0.5'

        self.assertEqual(get_client_ip(request), '10.0.0.5')

    @override_settings(TRUSTED_PROXY_IPS={'10.0.0.5', '10.0.0.6'})
    def test_client_ip_all_forwarded_entries_trusted(self):
        request = RequestFactory().post('/')
        request.META['REMOTE_ADDR'] = '10.0.0.5'
        request.META['HTTP_X_FORWARDED_FOR'] = '10.0.0.6'

        self.assertEqual(get_client_ip(request), '10.0.0.5')

    @override_settings(PROXY_HOPS=1)
    def test_client_ip_uses_single_proxy_hop(self):
        request = RequestFactory().post('/')
        request.META['REMOTE_ADDR'] = '10.0.0.5'
        request.META['HTTP_X_FORWARDED_FOR'] = '203.0.113.9'

        self.assertEqual(get_client_ip(request), '203.0.113.9')

    @override_settings(PROXY_HOPS=2)
    def test_client_ip_uses_two_proxy_hops(self):
        request = RequestFactory().post('/')
        request.META['REMOTE_ADDR'] = '10.0.0.5'
        request.META['HTTP_X_FORWARDED_FOR'] = '203.0.113.9, 10.0.0.6'

        self.assertEqual(get_client_ip(request), '203.0.113.9')

    @override_settings(PROXY_HOPS=1)
    def test_client_ip_hops_without_header_uses_remote_address(self):
        request = RequestFactory().post('/')
        request.META['REMOTE_ADDR'] = '10.0.0.5'

        self.assertEqual(get_client_ip(request), '10.0.0.5')

    @override_settings(PROXY_HOPS=1)
    def test_client_ip_hops_ignore_spoofed_left_entries(self):
        request = RequestFactory().post('/')
        request.META['REMOTE_ADDR'] = '10.0.0.5'
        request.META['HTTP_X_FORWARDED_FOR'] = '198.51.100.7, 203.0.113.9'

        self.assertEqual(get_client_ip(request), '203.0.113.9')

    @override_settings(PROXY_HOPS=2)
    def test_client_ip_hops_with_too_few_entries_uses_remote_address(self):
        request = RequestFactory().post('/')
        request.META['REMOTE_ADDR'] = '10.0.0.5'
        request.META['HTTP_X_FORWARDED_FOR'] = '203.0.113.9'

        self.assertEqual(get_client_ip(request), '10.0.0.5')

    @patch('boards.services.rate_limit._get_cache')
    def test_cache_failure_logs_warning_and_allows_request(self, get_cache):
        get_cache.return_value.add.side_effect = Exception('boom')
        request = RequestFactory().post('/')
        request.META['REMOTE_ADDR'] = '198.51.100.7'

        with self.assertLogs('boards.services.rate_limit', level='WARNING') as logs:
            self.assertFalse(rate_limit_exceeded(request, 'test_', 1, 60))

        self.assertIn('Rate limit cache failure', logs.output[0])

    @override_settings(RATE_LIMIT_CACHE_ALIAS='alt')
    @patch('boards.services.rate_limit.caches')
    def test_uses_configured_cache_alias(self, caches):
        caches.__getitem__.return_value.add.return_value = True
        request = RequestFactory().post('/')
        request.META['REMOTE_ADDR'] = '198.51.100.7'

        self.assertFalse(rate_limit_exceeded(request, 'test_', 1, 60))
        caches.__getitem__.assert_called_once_with('alt')

    @patch('boards.views.SIGNUP_RATE_LIMIT', SIGNUP_RATE_LIMIT._replace(max=2))
    def test_signup_rate_limit(self):
        for name in ('Ala', 'Bob'):
            self.client.post(self.join_url, {'name': name})

        response = self.client.post(self.join_url, {'name': 'Cela'}, follow=True)

        self.assertEqual(self.game.players.count(), 2)
        self.assertContains(response, 'Zbyt wiele zapisów')

    @patch('boards.views.TABLE_RATE_LIMIT', TABLE_RATE_LIMIT._replace(max=1))
    def test_table_creation_rate_limit(self):
        payload = {
            'session': self.session.pk,
            'host_name': 'Marcin',
            'auto_join': '',
            'name': 'Nowa gra',
            'start_datetime': local_input(aware(DAY_ONE, 18)),
            'length_minutes': '60',
            'weight': '2.0',
            'max_players': '4',
            'reservation_threshold': '2',
            'comment': '',
            'link': '',
        }
        self.client.post(self.create_url, payload)
        response = self.client.post(
            self.create_url, {**payload, 'name': 'Druga gra'}, follow=True,
        )

        self.assertEqual(Game.objects.filter(name__in=['Nowa gra', 'Druga gra']).count(), 1)
        self.assertContains(response, 'Zbyt wiele nowych stolików')

class SecurityConfigurationTests(TestCase):
    def test_security_flags_are_configured(self):
        self.assertEqual(
            settings.SESSION_COOKIE_SECURE, settings.CSRF_COOKIE_SECURE,
        )
        self.assertIsInstance(settings.SECURE_SSL_REDIRECT, bool)
        self.assertGreaterEqual(settings.SECURE_HSTS_SECONDS, 0)
        self.assertIn('localhost', settings.ALLOWED_HOSTS)

    @override_settings(
        SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO', 'https'),
    )
    def test_forwarded_proto_header_marks_request_secure(self):
        secure = RequestFactory().get('/', HTTP_X_FORWARDED_PROTO='https')
        insecure = RequestFactory().get('/', HTTP_X_FORWARDED_PROTO='http')

        self.assertTrue(secure.is_secure())
        self.assertFalse(insecure.is_secure())

    def test_env_bool_reads_environment_and_default(self):
        with patch.dict(os.environ, {'TEST_FLAG': 'yes'}):
            self.assertTrue(env_bool('TEST_FLAG'))
        with patch.dict(os.environ, {'TEST_FLAG': '0'}):
            self.assertFalse(env_bool('TEST_FLAG'))
        with patch.dict(os.environ, {}, clear=True):
            self.assertTrue(env_bool('TEST_FLAG', True))

    def test_env_list_parses_comma_separated_values(self):
        with patch.dict(os.environ, {'TEST_LIST': 'a, b, ,c'}):
            self.assertEqual(env_list('TEST_LIST'), ['a', 'b', 'c'])
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(env_list('TEST_LIST', ['fallback']), ['fallback'])

    def test_require_secret_key_returns_value_or_raises(self):
        with patch.dict(os.environ, {'DJANGO_SECRET_KEY': 'secret'}):
            self.assertEqual(require_secret_key(), 'secret')
        with patch.dict(os.environ, {'DJANGO_SECRET_KEY': ''}):
            with self.assertRaises(ImproperlyConfigured):
                require_secret_key()

    def test_proxy_ssl_header_depends_on_flag(self):
        with patch.dict(os.environ, {'DJANGO_SECURE_PROXY_SSL_HEADER': 'True'}):
            self.assertEqual(
                proxy_ssl_header(), ('HTTP_X_FORWARDED_PROTO', 'https'),
            )
        with patch.dict(os.environ, {'DJANGO_SECURE_PROXY_SSL_HEADER': 'False'}):
            self.assertIsNone(proxy_ssl_header())

    def test_asgi_and_wsgi_applications_exist(self):
        from config import asgi, wsgi

        self.assertIsNotNone(asgi.application)
        self.assertIsNotNone(wsgi.application)

    def test_logging_configures_errors_and_failed_logins(self):
        self.assertIn('django.request', settings.LOGGING['loggers'])
        self.assertIn('django.security', settings.LOGGING['loggers'])
        self.assertIn('axes', settings.LOGGING['loggers'])

    def test_csp_header_is_sent(self):
        response = self.client.get(reverse('boards:index'))

        csp = response.headers.get('Content-Security-Policy', '')
        self.assertIn("default-src 'self'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)

    def test_create_table_script_is_external(self):
        event = Event.objects.create(name='CSP')
        session = EventSession.objects.create(
            event=event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )

        response = self.client.get(
            reverse('boards:create_table', args=[event.pk, session.pk]),
        )

        self.assertContains(response, 'boards/create_table.js')
        self.assertNotContains(response, '<script>')

class EmailPrivacyTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='E-mail')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        table = GameTable.objects.create(
            session=self.session, table_number=3,
        )
        self.game = Game.objects.create(
            table=table,
            name='Gra',
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=60,
            max_players=4,
        )

    def test_email_is_not_exposed_on_public_pages(self):
        email = 'ala@example.com'
        self.client.post(
            reverse('boards:join', args=[self.game.pk]),
            {'name': 'Ala', 'email': email},
        )

        board_response = self.client.get(
            reverse('boards:board', args=[self.event.pk]),
        )
        detail_response = self.client.get(
            reverse('boards:game_detail', args=[self.game.pk]),
        )

        self.assertNotContains(board_response, email)
        self.assertNotContains(detail_response, email)
        self.assertContains(
            board_response, 'Opcjonalnie. Adres widzi tylko organizator.',
        )
        self.assertContains(
            detail_response, 'Opcjonalnie. Adres widzi tylko organizator.',
        )
