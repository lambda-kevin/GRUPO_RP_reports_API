import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("reporteria", "0013_snap_tesoreria"),
    ]

    operations = [
        migrations.CreateModel(
            name="SnapCarteraLinea",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("fecha_corte",    models.DateField()),
                ("cliente_nit",    models.CharField(max_length=20)),
                ("cliente_nombre", models.CharField(max_length=200)),
                ("cod_vend",       models.CharField(blank=True, default="", max_length=20)),
                ("vendedor",       models.CharField(blank=True, default="", max_length=100)),
                ("linea",          models.CharField(blank=True, default="", max_length=100)),
                ("ciudad",         models.CharField(blank=True, default="", max_length=100)),
                ("convenio",       models.CharField(blank=True, default="", max_length=100)),
                ("vigente",        models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("dias_1_30",      models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("dias_31_60",     models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("dias_61_90",     models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("dias_91_180",    models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("mas_180_dias",   models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("total_deuda",    models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("dias_mora_max",  models.IntegerField(default=0)),
            ],
            options={
                "verbose_name": "Snapshot cartera por línea",
                "verbose_name_plural": "Snapshots cartera por línea",
                "unique_together": {("fecha_corte", "cliente_nit", "cod_vend")},
            },
        ),
    ]
