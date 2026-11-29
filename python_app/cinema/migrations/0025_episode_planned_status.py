from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('cinema', '0024_order_vip_periods'),
    ]

    operations = [
        migrations.AlterField(
            model_name='episode',
            name='status',
            field=models.CharField(
                choices=[('planned', 'Chờ video'), ('pending', 'Chờ xử lý'), ('processing', 'Đang xử lý'), ('ready', 'Sẵn sàng'), ('failed', 'Lỗi')],
                default='pending',
                max_length=20,
            ),
        ),
    ]
