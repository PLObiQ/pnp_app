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

DAY_ONE = date(2030, 11, 20)
DAY_TWO = DAY_ONE + timedelta(days=1)


def aware(day, hour, minute=0):
    return timezone.make_aware(
        datetime.combine(day, time(hour, minute)),
        timezone.get_current_timezone(),
    )


def local_input(value):
    return timezone.localtime(value).strftime('%Y-%m-%dT%H:%M')
