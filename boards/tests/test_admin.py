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

class AdminLoginLockoutTests(TestCase):
    def setUp(self):
        cache.clear()
        get_user_model().objects.create_superuser(
            'admin', 'admin@example.com', 'correct-password',
        )

    def _login(self, password):
        return self.client.post(
            reverse('admin:login'),
            {'username': 'admin', 'password': password, 'next': reverse('admin:index')},
        )

    def test_lockout_after_five_failed_attempts(self):
        for _ in range(5):
            self._login('wrong-password')

        response = self._login('correct-password')

        self.assertNotEqual(response.status_code, 302)
        self.assertNotIn('_auth_user_id', self.client.session)

class AdminQueryCountTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            'admin', 'admin@example.com', 'password',
        )
        self.client.force_login(self.user)
        event = Event.objects.create(name='Admin')
        session = EventSession.objects.create(
            event=event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        table = GameTable.objects.create(
            session=session, table_number=3,
        )
        for index in range(3):
            game = Game.objects.create(
                table=table,
                name=f'Gra {index}',
                start_datetime=aware(DAY_ONE, 18),
                max_players=4,
            )
            game.add_player('Ala')

    def test_game_changelist_query_count_is_constant(self):
        url = reverse('admin:boards_game_changelist')
        self.client.get(url)

        with self.assertNumQueries(7):
            self.client.get(url)

class AdminGameFormTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            'admin', 'admin@example.com', 'password',
        )
        self.client.force_login(self.user)
        self.event = Event.objects.create(name='Admin gry')
        self.session = EventSession.objects.create(
            event=self.event,
            start_datetime=aware(DAY_ONE, 17),
            end_datetime=aware(DAY_ONE, 23),
        )
        self.table = GameTable.objects.create(
            session=self.session, table_number=3,
        )
        self.game = Game.objects.create(
            table=self.table,
            name='Gra admina',
            start_datetime=aware(DAY_ONE, 18),
            length_minutes=60,
            max_players=2,
        )
        self.url = reverse('admin:boards_game_change', args=[self.game.pk])

    def _payload(self, players, max_players=2):
        payload = {
            'table': self.table.pk,
            'name': self.game.name,
            'length_minutes': '60',
            'weight': '1',
            'min_players': '',
            'max_players': str(max_players),
            'best_players': '',
            'bgg_id': '',
            'reservation_threshold': '',
            'start_datetime_0': timezone.localtime(self.game.start_datetime).date().isoformat(),
            'start_datetime_1': timezone.localtime(self.game.start_datetime).strftime('%H:%M:%S'),
            'thumbnail': '',
            'link': '',
            'brings_name': '',
            'comment': '',
            'players-TOTAL_FORMS': str(len(players)),
            'players-INITIAL_FORMS': str(
                sum(1 for player in players if player.get('pk')),
            ),
            'players-MIN_NUM_FORMS': '0',
            'players-MAX_NUM_FORMS': '1000',
        }
        for index, player in enumerate(players):
            prefix = f'players-{index}-'
            payload[f'{prefix}id'] = player.get('pk', '')
            payload[f'{prefix}name'] = player.get('name', '')
            payload[f'{prefix}email'] = player.get('email', '')
            payload[f'{prefix}is_reserve'] = 'on' if player.get('is_reserve') else ''
            payload[f'{prefix}DELETE'] = 'on' if player.get('DELETE') else ''
        return payload

    def test_formset_rejects_more_active_players_than_limit(self):
        players = [{'name': name} for name in ('Ala', 'Bob', 'Cela')]

        response = self.client.post(self.url, self._payload(players))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'przekracza limit miejsc')
        self.assertFalse(Player.objects.filter(game=self.game).exists())

    def test_formset_allows_reserve_players_above_limit(self):
        players = [
            {'name': 'Ala'},
            {'name': 'Bob', 'is_reserve': True},
        ]

        response = self.client.post(
            self.url, self._payload(players, max_players=1),
        )

        self.assertRedirects(response, reverse('admin:boards_game_changelist'))
        self.assertEqual(Player.objects.filter(game=self.game).count(), 2)
        self.assertTrue(Player.objects.get(name='Bob').is_reserve)

    def test_formset_does_not_count_deleted_rows(self):
        ala = Player.objects.create(game=self.game, name='Ala')
        bob = Player.objects.create(game=self.game, name='Bob')
        players = [
            {'pk': ala.pk, 'name': 'Ala', 'DELETE': True},
            {'pk': bob.pk, 'name': 'Bob'},
        ]

        response = self.client.post(self.url, self._payload(players))

        self.assertRedirects(response, reverse('admin:boards_game_changelist'))
        self.assertFalse(Player.objects.filter(pk=ala.pk).exists())
        self.assertTrue(Player.objects.filter(pk=bob.pk).exists())

    def test_formset_skips_counting_when_inline_form_is_invalid(self):
        ala = Player.objects.create(game=self.game, name='Ala')
        players = [{'pk': ala.pk, 'name': ''}]

        response = self.client.post(self.url, self._payload(players))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(Player.objects.filter(pk=ala.pk).exists())

    def test_formset_allows_players_when_adding_new_game(self):
        add_url = reverse('admin:boards_game_add')

        response = self.client.post(
            add_url, self._payload([{'name': 'Ala'}]),
        )

        self.assertRedirects(response, reverse('admin:boards_game_changelist'))
        game = Game.objects.filter(name='Gra admina').exclude(pk=self.game.pk).get()
        self.assertTrue(game.players.filter(name='Ala').exists())

    def test_admin_status_column_uses_model_label(self):
        from django.contrib import admin

        from boards.admin import GameAdmin

        self.assertEqual(
            GameAdmin(Game, admin.site).status(self.game),
            self.game.status_label,
        )
