import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.templatetags.static import static
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from boards.models import (
    Event,
    EventSession,
    Game,
    GameTable,
)
from boards.services.rate_limit import get_client_ip, rate_limit_exceeded
from boards.views import SIGNUP_RATE_LIMIT, TABLE_RATE_LIMIT
from config import asgi, wsgi
from config.settings import (
    DEFAULT_ALLOWED_HOSTS,
    build_middleware,
    env_bool,
    env_list,
    proxy_ssl_header,
    require_secret_key,
    secret_key_is_strong,
    secure_ssl_redirect,
    staticfiles_storage_backend,
)

from .helpers import DAY_ONE, StaticFilesStorageMixin, aware, local_input


class RateLimitTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.event = Event.objects.create(name='Limity')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        table = GameTable.objects.create(
            session=self.session,
            table_number=3,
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
            'boards:create_table',
            args=[self.event.pk, self.session.pk],
        )

    def tearDown(self):
        cache.clear()

    def test_client_ip_ignores_forwarded_header_without_proxy(self):
        request = RequestFactory().post('/')
        request.META['REMOTE_ADDR'] = '198.51.100.7'
        request.META['HTTP_X_FORWARDED_FOR'] = '203.0.113.9'

        self.assertEqual(get_client_ip(request), '198.51.100.7')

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

        with self.assertLogs('boards.services.rate_limit', level='WARNING') as logs:
            response = self.client.post(self.join_url, {'name': 'Cela'}, follow=True)

        self.assertEqual(self.game.players.count(), 2)
        self.assertContains(response, 'Zbyt wiele zapisów')
        self.assertIn('rate_limit_exceeded', logs.output[0])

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
            self.create_url,
            {**payload, 'name': 'Druga gra'},
            follow=True,
        )

        self.assertEqual(Game.objects.filter(name__in=['Nowa gra', 'Druga gra']).count(), 1)
        self.assertContains(response, 'Zbyt wiele nowych stolików')


class SecurityConfigurationTests(StaticFilesStorageMixin, TestCase):
    def test_security_flags_are_configured(self):
        self.assertEqual(
            settings.SESSION_COOKIE_SECURE,
            settings.CSRF_COOKIE_SECURE,
        )
        self.assertIsInstance(settings.SECURE_SSL_REDIRECT, bool)
        self.assertGreaterEqual(settings.SECURE_HSTS_SECONDS, 0)
        self.assertIn('localhost', DEFAULT_ALLOWED_HOSTS)
        self.assertIn('127.0.0.1', DEFAULT_ALLOWED_HOSTS)

    def test_secure_ssl_redirect_default_depends_on_debug(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertTrue(secure_ssl_redirect(False))
            self.assertFalse(secure_ssl_redirect(True))

    def test_secure_ssl_redirect_env_override(self):
        with patch.dict(os.environ, {'DJANGO_SECURE_SSL_REDIRECT': 'False'}):
            self.assertFalse(secure_ssl_redirect(False))
            self.assertFalse(secure_ssl_redirect(True))
        with patch.dict(os.environ, {'DJANGO_SECURE_SSL_REDIRECT': 'True'}):
            self.assertTrue(secure_ssl_redirect(False))
            self.assertTrue(secure_ssl_redirect(True))

    def test_require_secret_key_rejects_weak_production_keys(self):
        weak_keys = (
            'short',
            'a' * 60,
            'django-insecure-' + 'abcdefghij' * 5,
        )
        for key in weak_keys:
            with (
                self.subTest(key=key),
                patch.dict(
                    os.environ,
                    {'DJANGO_SECRET_KEY': key},
                ),
                self.assertRaises(ImproperlyConfigured),
            ):
                require_secret_key(debug=False)

    def test_require_secret_key_accepts_strong_production_key(self):
        key = 'abcde' * 10
        with patch.dict(os.environ, {'DJANGO_SECRET_KEY': key}):
            self.assertTrue(secret_key_is_strong(key))
            self.assertEqual(require_secret_key(debug=False), key)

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
        with (
            patch.dict(os.environ, {'DJANGO_SECRET_KEY': ''}),
            self.assertRaises(
                ImproperlyConfigured,
            ),
        ):
            require_secret_key()

    def test_proxy_ssl_header_depends_on_flag(self):
        with patch.dict(os.environ, {'DJANGO_SECURE_PROXY_SSL_HEADER': 'True'}):
            self.assertEqual(
                proxy_ssl_header(),
                ('HTTP_X_FORWARDED_PROTO', 'https'),
            )
        with patch.dict(os.environ, {'DJANGO_SECURE_PROXY_SSL_HEADER': 'False'}):
            self.assertIsNone(proxy_ssl_header())

    def test_asgi_and_wsgi_applications_exist(self):
        self.assertIsNotNone(asgi.application)
        self.assertIsNotNone(wsgi.application)

    def test_logging_configures_errors_and_failed_logins(self):
        self.assertIn('django.request', settings.LOGGING['loggers'])
        self.assertIn('django.security', settings.LOGGING['loggers'])
        self.assertIn('axes', settings.LOGGING['loggers'])

    def test_whitenoise_middleware_only_runs_in_production(self):
        production = build_middleware(False)
        development = build_middleware(True)
        security = 'django.middleware.security.SecurityMiddleware'
        whitenoise = 'whitenoise.middleware.WhiteNoiseMiddleware'

        self.assertEqual(production.index(whitenoise), production.index(security) + 1)
        self.assertNotIn(whitenoise, development)

    def test_csp_header_is_sent(self):
        response = self.client.get(reverse('boards:index'))

        csp = response.headers.get('Content-Security-Policy', '')
        self.assertIn("default-src 'self'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertEqual(
            response.headers.get('Permissions-Policy'),
            'camera=(), microphone=(), geolocation=(), payment=(), usb=()',
        )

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

        self.assertContains(response, static('boards/create_table.js'))
        self.assertNotContains(response, '<script>')


class EmailPrivacyTests(StaticFilesStorageMixin, TestCase):
    def setUp(self):
        self.event = Event.objects.create(name='E-mail')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        table = GameTable.objects.create(
            session=self.session,
            table_number=3,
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
            board_response,
            'Opcjonalnie. Adres widzi tylko organizator.',
        )
        self.assertContains(
            detail_response,
            'Opcjonalnie. Adres widzi tylko organizator.',
        )


class StaticFilesProductionTests(TestCase):
    def test_storage_backend_depends_on_debug(self):
        self.assertEqual(
            staticfiles_storage_backend(False),
            'whitenoise.storage.CompressedManifestStaticFilesStorage',
        )
        self.assertEqual(
            staticfiles_storage_backend(True),
            'django.contrib.staticfiles.storage.StaticFilesStorage',
        )

    def test_collected_static_file_is_served_with_debug_false(self):
        with (
            tempfile.TemporaryDirectory() as static_root,
            override_settings(
                DEBUG=False,
                STATIC_ROOT=Path(static_root),
                SECURE_SSL_REDIRECT=False,
                MIDDLEWARE=build_middleware(False),
            ),
        ):
            call_command(
                'collectstatic',
                interactive=False,
                verbosity=0,
                clear=True,
            )
            response = Client().get('/static/boards/tailwind.css')
            self.addCleanup(response.close)

        self.assertEqual(response.status_code, 200)
        self.assertIn('Content-Security-Policy', response.headers)
        self.assertIn("default-src 'self'", response.headers['Content-Security-Policy'])
        self.assertIn("object-src 'none'", response.headers['Content-Security-Policy'])
        self.assertIn('Permissions-Policy', response.headers)


class ErrorPagesTests(StaticFilesStorageMixin, TestCase):
    @override_settings(DEBUG=False, SECURE_SSL_REDIRECT=False)
    def test_404_uses_custom_polish_template(self):
        response = self.client.get('/nie-ma-takiej-strony/')

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, 'Nie znaleziono strony', status_code=404)
        self.assertContains(response, 'Wróć do wydarzeń', status_code=404)

    @override_settings(DEBUG=False, SECURE_SSL_REDIRECT=False)
    def test_500_uses_custom_polish_template_without_database(self):
        client = Client(raise_request_exception=False)
        with (
            patch('boards.views.render', side_effect=RuntimeError('boom')),
            self.assertLogs(
                'django.request',
                level='ERROR',
            ),
        ):
            response = client.get(reverse('boards:index'))

        self.assertEqual(response.status_code, 500)
        self.assertContains(response, 'Coś poszło nie tak', status_code=500)
        self.assertContains(response, 'href="/"', status_code=500)

    @override_settings(DEBUG=False, SECURE_SSL_REDIRECT=False)
    def test_error_page_has_security_headers_and_icon(self):
        response = self.client.get('/nie-ma-takiej-strony/')

        self.assertEqual(response.status_code, 404)
        csp = response.headers.get('Content-Security-Policy', '')
        self.assertIn("object-src 'none'", csp)
        self.assertIn('Permissions-Policy', response.headers)
        self.assertContains(
            response,
            static('boards/logo_biale_tlo.png'),
            status_code=404,
        )

    @override_settings(DEBUG=False, SECURE_SSL_REDIRECT=False)
    def test_html_page_has_icon(self):
        response = self.client.get(reverse('boards:index'))

        self.assertContains(response, static('boards/logo_biale_tlo.png'))


class CsrfFailurePageTests(StaticFilesStorageMixin, TestCase):
    @override_settings(DEBUG=False, SECURE_SSL_REDIRECT=False)
    def test_post_without_token_returns_polish_403(self):
        event = Event.objects.create(name='CSRF')
        session = EventSession.objects.create(
            event=event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        table = GameTable.objects.create(session=session, table_number=3)
        game = Game.objects.create(
            table=table,
            name='Gra',
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=60,
            max_players=4,
        )
        client = Client(enforce_csrf_checks=True)

        response = client.post(
            reverse('boards:join', args=[game.pk]),
            {'name': 'Ala'},
        )

        self.assertEqual(response.status_code, 403)
        self.assertContains(
            response,
            'Sesja formularza wygasła lub formularz został wysłany z innej '
            'strony. Wróć i spróbuj ponownie.',
            status_code=403,
        )
        self.assertContains(response, 'href="/"', status_code=403)


class BadRequestPageTests(StaticFilesStorageMixin, TestCase):
    @override_settings(
        DEBUG=False,
        SECURE_SSL_REDIRECT=False,
        ALLOWED_HOSTS=['example.com'],
    )
    def test_bad_host_returns_polish_400(self):
        response = self.client.get('/', HTTP_HOST='zly.example')

        self.assertEqual(response.status_code, 400)
        self.assertContains(response, 'Nieprawidłowe żądanie', status_code=400)


class HealthAndRobotsTests(SimpleTestCase):
    def test_healthz_returns_ok(self):
        response = self.client.get('/healthz')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b'ok')
        self.assertEqual(response.headers['Content-Type'], 'text/plain')

    @override_settings(SECURE_SSL_REDIRECT=True)
    def test_healthz_is_exempt_from_ssl_redirect(self):
        response = self.client.get('/healthz')

        self.assertEqual(response.status_code, 200)

    def test_healthz_does_not_log(self):
        with self.assertNoLogs(level='INFO'):
            self.client.get('/healthz')

    def test_robots_txt(self):
        response = self.client.get('/robots.txt')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.content,
            b'User-agent: *\nDisallow: /admin/\n',
        )
