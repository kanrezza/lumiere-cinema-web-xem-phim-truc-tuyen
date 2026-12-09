from django.db import migrations, models


def fill_search_titles(apps, schema_editor):
    from cinema.search import normalize_search

    MovieRequest = apps.get_model('cinema', 'MovieRequest')
    pending = []
    for entry in MovieRequest.objects.only('pk', 'title').iterator(chunk_size=500):
        entry.search_title = normalize_search(entry.title)
        pending.append(entry)
        if len(pending) >= 500:
            MovieRequest.objects.bulk_update(pending, ['search_title'])
            pending = []
    if pending:
        MovieRequest.objects.bulk_update(pending, ['search_title'])


class Migration(migrations.Migration):

    dependencies = [
        ('cinema', '0035_intro_suggestions'),
    ]

    operations = [
        migrations.AddField(
            model_name='movierequest',
            name='search_title',
            field=models.CharField(blank=True, editable=False, max_length=200),
        ),
        migrations.RunPython(fill_search_titles, migrations.RunPython.noop),
    ]
