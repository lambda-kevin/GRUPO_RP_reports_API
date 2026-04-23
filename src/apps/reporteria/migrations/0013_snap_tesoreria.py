import uuid
import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("reporteria", "0012_seed_grupos_empresariales"),
    ]

    operations = [
        migrations.CreateModel(
            name="SnapTesoreria",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("año", models.PositiveSmallIntegerField()),
                ("mes", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("tipo_proveedor", models.CharField(default="todos", max_length=20)),
                ("datos_json", models.JSONField()),
                ("generado_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "verbose_name": "Snapshot de tesorería",
                "verbose_name_plural": "Snapshots de tesorería",
                "unique_together": {("año", "mes", "tipo_proveedor")},
            },
        ),
    ]
