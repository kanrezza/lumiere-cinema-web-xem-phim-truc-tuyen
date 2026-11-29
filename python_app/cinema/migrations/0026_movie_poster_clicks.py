from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('cinema', '0025_episode_planned_status')]

    operations = [
        migrations.AddField(
            model_name='movie',
            name='poster_clicks',
            field=models.PositiveBigIntegerField(db_index=True, default=0, editable=False, verbose_name='Lượt bấm poster'),
        ),
    ]
