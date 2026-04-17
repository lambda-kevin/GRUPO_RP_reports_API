# Generated migration for adding ciudad, vendedor, linea to SnapCartera

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reporteria', '0002_alter_configumbral_options_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='snapcartera',
            name='ciudad',
            field=models.CharField(blank=True, default='', max_length=100),
        ),
        migrations.AddField(
            model_name='snapcartera',
            name='vendedor',
            field=models.CharField(blank=True, default='', max_length=100),
        ),
        migrations.AddField(
            model_name='snapcartera',
            name='linea',
            field=models.CharField(blank=True, default='', max_length=100),
        ),
    ]
