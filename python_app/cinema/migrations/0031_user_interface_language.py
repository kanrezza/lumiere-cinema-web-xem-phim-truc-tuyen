from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('cinema', '0030_original_voice_cast')]

    operations = [
        migrations.AddField(
            model_name='user',
            name='interface_language',
            field=models.CharField(
                choices=[('vi', 'Tiếng Việt'), ('en', 'English')],
                default='vi', max_length=2, verbose_name='Ngôn ngữ giao diện',
            ),
        ),
    ]
