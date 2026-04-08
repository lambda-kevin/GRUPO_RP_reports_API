# Generated migration for AnalisisCarteraIA model

from django.db import migrations, models
import apps.core.models


class Migration(migrations.Migration):

    dependencies = [
        ('reporteria', '0003_snapcartera_add_dimensions'),
    ]

    operations = [
        migrations.CreateModel(
            name='AnalisisCarteraIA',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('fecha_corte', models.DateField()),
                ('contenido_html', models.TextField(help_text='Análisis narrativo en HTML generado por Claude')),
                ('prompt_usado', models.TextField(blank=True, help_text='Prompt enviado a la IA')),
                ('modelo', models.CharField(default='claude-opus-4', help_text='Modelo de IA usado', max_length=50)),
                ('tokens_usados', models.IntegerField(blank=True, null=True)),
                ('tiempo_generacion', models.FloatField(blank=True, help_text='Segundos', null=True)),
                ('generado_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'verbose_name': 'Análisis IA de Cartera',
                'verbose_name_plural': 'Análisis IA de Cartera',
                'ordering': ['-fecha_corte', '-generado_at'],
            },
            bases=(models.Model,),
        ),
    ]
