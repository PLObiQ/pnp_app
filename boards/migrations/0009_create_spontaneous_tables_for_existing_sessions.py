from django.db import migrations

SPONTANEOUS_TABLE_COUNT = 2
SPONTANEOUS_TABLE_NAME = 'Gry spontaniczne'
SPONTANEOUS_GAME_NAME = 'Gry spontaniczne'


def create_spontaneous_tables(apps, schema_editor):
    EventSession = apps.get_model('boards', 'EventSession')
    GameTable = apps.get_model('boards', 'GameTable')
    Game = apps.get_model('boards', 'Game')

    for session in EventSession.objects.all().iterator():
        tables = list(
            GameTable.objects.filter(
                session_id=session.pk,
                is_spontaneous=True,
            ).order_by('table_number')
        )
        total_minutes = int((session.end_datetime - session.start_datetime).total_seconds() // 60)
        game_length = min(60, total_minutes) if total_minutes > 0 else 1
        for table in tables:
            if not Game.objects.filter(table_id=table.pk).exists():
                Game.objects.create(
                    table_id=table.pk,
                    name=SPONTANEOUS_GAME_NAME,
                    start_datetime=session.start_datetime,
                    length_minutes=game_length,
                    max_players=8,
                )

        used = set(
            GameTable.objects.filter(session_id=session.pk).values_list(
                'table_number',
                flat=True,
            )
        )
        missing = SPONTANEOUS_TABLE_COUNT - len(tables)
        for _ in range(max(missing, 0)):
            number = 1
            while number in used:
                number += 1
            table = GameTable.objects.create(
                event_id=session.event_id,
                session_id=session.pk,
                table_number=number,
                table_name=SPONTANEOUS_TABLE_NAME,
                is_spontaneous=True,
            )
            used.add(number)
            Game.objects.create(
                table_id=table.pk,
                name=SPONTANEOUS_GAME_NAME,
                start_datetime=session.start_datetime,
                length_minutes=game_length,
                max_players=8,
            )


class Migration(migrations.Migration):
    dependencies = [
        ('boards', '0008_player_normalized_name_and_more'),
    ]

    operations = [
        migrations.RunPython(create_spontaneous_tables, migrations.RunPython.noop),
    ]
