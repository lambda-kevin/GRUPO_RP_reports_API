"""
Migración de datos: añade esteban.quintero@lambdaanalytics.co como
destinatario principal de email para el reporte cartera_vencimiento.
"""

import uuid
from django.db import migrations


_DESTINATARIO = {
    "tipo_reporte": "cartera_vencimiento",
    "rol": "Gerencia Lambda Analytics",
    "canal": "email",
    "destinatario": "esteban.quintero@lambdaanalytics.co",
    "formato": "ambos",
    "activo": True,
}


def seed(apps, schema_editor):
    DestinatarioReporte = apps.get_model("reporteria", "DestinatarioReporte")
    DestinatarioReporte.objects.get_or_create(
        tipo_reporte=_DESTINATARIO["tipo_reporte"],
        destinatario=_DESTINATARIO["destinatario"],
        defaults={
            "id": uuid.uuid4(),
            **{k: v for k, v in _DESTINATARIO.items()
               if k not in ("tipo_reporte", "destinatario")},
        },
    )


def rollback(apps, schema_editor):
    apps.get_model("reporteria", "DestinatarioReporte").objects.filter(
        destinatario=_DESTINATARIO["destinatario"],
        tipo_reporte=_DESTINATARIO["tipo_reporte"],
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("reporteria", "0008_seed_destinatario_lambda"),
    ]

    operations = [
        migrations.RunPython(seed, reverse_code=rollback),
    ]
