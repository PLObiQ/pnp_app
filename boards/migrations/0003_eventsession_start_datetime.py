from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('boards', '0002_table_hosts_and_reservation'),
    ]

    operations = [
        migrations.RenameModel(
            old_name='EventDay',
            new_name='EventSession',
        ),
        migrations.RenameField(
            model_name='eventsession',
            old_name='day_name',
            new_name='name',
        ),
        migrations.RemoveConstraint(
            model_name='eventsession',
            name='unique_day_index_per_event',
        ),
        migrations.RemoveConstraint(
            model_name='gametable',
            name='unique_table_number_per_day',
        ),
        migrations.RenameField(
            model_name='gametable',
            old_name='day',
            new_name='session',
        ),
        migrations.AddField(
            model_name='eventsession',
            name='start_datetime',
            field=models.DateTimeField(null=True),
        ),
        migrations.AddField(
            model_name='eventsession',
            name='end_datetime',
            field=models.DateTimeField(null=True),
        ),
        migrations.AddField(
            model_name='game',
            name='start_datetime',
            field=models.DateTimeField(null=True),
        ),
        migrations.AlterField(
            model_name='eventsession',
            name='event',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name='sessions',
                to='boards.event',
            ),
        ),
        migrations.AddConstraint(
            model_name='gametable',
            constraint=models.UniqueConstraint(
                fields=('session', 'table_number'),
                name='unique_table_number_per_session',
            ),
        ),
    ]
