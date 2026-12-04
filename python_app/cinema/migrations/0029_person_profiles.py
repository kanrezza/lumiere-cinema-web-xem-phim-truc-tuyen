from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('cinema', '0028_director_metadata')]

    operations = [
        migrations.AddField(model_name=model, name=name, field=field)
        for model in ('actor', 'director')
        for name, field in (
            ('bio_source', models.URLField(blank=True, max_length=1000)),
            ('photo', models.ImageField(blank=True, upload_to='people/')),
            ('photo_source', models.URLField(blank=True, max_length=1000)),
            ('photo_credit', models.TextField(blank=True)),
        )
    ]
