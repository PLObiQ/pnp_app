from datetime import datetime, timedelta

from django.db import migrations
from django.utils import timezone


def _aware(value):
    if timezone.is_naive(value):
        return timezone.make_aware(value, timezone.get_current_timezone())
    return value


def forwards(apps, schema_editor):
    EventSession = apps.get_model('boards', 'EventSession')
    Game = apps.get_model('boards', 'Game')

    sessions = list(EventSession.objects.all())
    missing_dates = [session.pk for session in sessions if session.day_date is None]
    if missing_dates:
        raise RuntimeError(
            'Nie można automatycznie wyznaczyć dat sesji bez day_date. '
            f'Ręcznie uzupełnij rekordy EventSession o pk: {missing_dates}.'
        )

    ambiguous = []
    for session in sessions:
        start = datetime.combine(session.day_date, session.start_time)
        end = datetime.combine(session.day_date, session.end_time)
        if end <= start:
            end += timedelta(days=1)
            ambiguous.append(session.pk)
        session.start_datetime = _aware(start)
        session.end_datetime = _aware(end)
        session.save(update_fields=['start_datetime', 'end_datetime'])

    if ambiguous:
        print(
            'UWAGA: sesje o pk '
            f'{ambiguous} miały end_time <= start_time i zostały zapisane '
            'jako sesje przechodzące przez północ. Zweryfikuj je ręcznie.'
        )

    for game in Game.objects.select_related('table__session').all():
        session = game.table.session
        if session.start_datetime is None or session.end_datetime is None:
            raise RuntimeError(
                f'Gra pk={game.pk} nie ma sesji z poprawnymi datami.'
            )
        session_start = timezone.localtime(session.start_datetime)
        session_end = timezone.localtime(session.end_datetime)
        start_date = session_start.date()
        crosses_midnight = session_end.date() > session_start.date()
        if (
            crosses_midnight
            and game.start_time < session.start_time
            and game.start_time <= session.end_time
        ):
            start_date += timedelta(days=1)
        game.start_datetime = _aware(datetime.combine(start_date, game.start_time))
        game.save(update_fields=['start_datetime'])


def backwards(apps, schema_editor):
    EventSession = apps.get_model('boards', 'EventSession')
    Game = apps.get_model('boards', 'Game')

    for session in EventSession.objects.all():
        start = timezone.localtime(session.start_datetime)
        end = timezone.localtime(session.end_datetime)
        session.day_date = start.date()
        session.start_time = start.time()
        session.end_time = end.time()
        session.save(update_fields=['day_date', 'start_time', 'end_time'])

    for game in Game.objects.all():
        game.start_time = timezone.localtime(game.start_datetime).time()
        game.save(update_fields=['start_time'])


class Migration(migrations.Migration):

    dependencies = [
        ('boards', '0003_eventsession_start_datetime'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
