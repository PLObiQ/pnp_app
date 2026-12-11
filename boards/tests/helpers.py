from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.test import override_settings
from django.utils import timezone


class StaticFilesStorageMixin:
    """Używa storage bez manifestu, żeby testy działały bez collectstatic."""

    @classmethod
    def setUpClass(cls):
        cls._static_storage_override = override_settings(
            STORAGES={
                **settings.STORAGES,
                'staticfiles': {
                    'BACKEND': ('django.contrib.staticfiles.storage.StaticFilesStorage'),
                },
            },
        )
        cls._static_storage_override.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._static_storage_override.disable()


DAY_ONE = date(2030, 11, 20)
DAY_TWO = DAY_ONE + timedelta(days=1)


def aware(day, hour, minute=0):
    return timezone.make_aware(
        datetime.combine(day, time(hour, minute)),
        timezone.get_current_timezone(),
    )


def local_input(value):
    return timezone.localtime(value).strftime('%Y-%m-%dT%H:%M')
