import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("reporteria", "0014_snap_cartera_linea"),
    ]

    operations = [
        migrations.CreateModel(
            name="SnapFactura",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("fecha_corte",       models.DateField()),
                ("cliente_nit",       models.CharField(max_length=20)),
                ("cliente_nombre",    models.CharField(max_length=200)),
                ("num_doc",           models.CharField(max_length=50)),
                ("fecha_emision",     models.DateField(null=True, blank=True)),
                ("fecha_vencimiento", models.DateField(null=True, blank=True)),
                ("saldo",             models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("vendedor",          models.CharField(blank=True, default="", max_length=100)),
            ],
            options={
                "verbose_name": "Snapshot de facturas",
                "verbose_name_plural": "Snapshots de facturas",
                "unique_together": {("fecha_corte", "cliente_nit", "num_doc")},
            },
        ),
        migrations.AddIndex(
            model_name="snapfactura",
            index=models.Index(fields=["fecha_corte", "cliente_nit"], name="rep_snapfac_fec_nit_idx"),
        ),
        migrations.AddIndex(
            model_name="snapfactura",
            index=models.Index(fields=["fecha_corte", "fecha_vencimiento"], name="rep_snapfac_fec_venc_idx"),
        ),
    ]
