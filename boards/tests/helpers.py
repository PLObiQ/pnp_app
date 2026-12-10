from datetime import date, datetime, time, timedelta

from django.utils import timezone

DAY_ONE = date(2030, 11, 20)
DAY_TWO = DAY_ONE + timedelta(days=1)


def aware(day, hour, minute=0):
    return timezone.make_aware(
        datetime.combine(day, time(hour, minute)),
        timezone.get_current_timezone(),
    )


def local_input(value):
    return timezone.localtime(value).strftime('%Y-%m-%dT%H:%M')
