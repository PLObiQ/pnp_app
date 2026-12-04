from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('boards', '0004_migrate_session_and_game_datetimes'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='eventsession',
            name='day_index',
        ),
        migrations.RemoveField(
            model_name='eventsession',
            name='day_date',
        ),
        migrations.RemoveField(
            model_name='eventsession',
            name='start_time',
        ),
        migrations.RemoveField(
            model_name='eventsession',
            name='end_time',
        ),
        migrations.RemoveField(
            model_name='game',
            name='start_time',
        ),
        migrations.AlterField(
            model_name='eventsession',
            name='start_datetime',
            field=models.DateTimeField(),
        ),
        migrations.AlterField(
            model_name='eventsession',
            name='end_datetime',
            field=models.DateTimeField(),
        ),
        migrations.AlterField(
            model_name='game',
            name='start_datetime',
            field=models.DateTimeField(),
        ),
        migrations.AlterModelOptions(
            name='eventsession',
            options={'ordering': ['start_datetime', 'pk']},
        ),
        migrations.AlterModelOptions(
            name='game',
            options={'ordering': ['start_datetime', 'created_at']},
        ),
    ]
