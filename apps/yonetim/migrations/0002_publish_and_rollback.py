from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('yonetim', '0001_tariff_operations'),
    ]

    operations = [
        migrations.AddField(
            model_name='tariffjob',
            name='actor_id',
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name='tariffjob',
            name='kind',
            field=models.CharField(choices=[('tree', 'Tarife ağacı'), ('rates', 'Oranlar'), ('publish', 'Yayınlama'), ('rollback', 'Geri dönüş')], max_length=10),
        ),
    ]
