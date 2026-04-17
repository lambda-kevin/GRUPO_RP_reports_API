"""
Migración de datos: añade elisa.velasquez@lambdaanalytics.co como segundo
destinatario de email para el reporte cartera_vencimiento.

El correo existente (ya cargado por admin) no se toca.
Se usa get_or_create para que sea idempotente si se ejecuta más de una vez.
"""

import uuid
from django.db import migrations


_NUEVO_DESTINATARIO = {
    "tipo_reporte": "cartera_vencimiento",
    "rol": "Analista Lambda Analytics",
    "canal": "email",
    "destinatario": "esteban.quintero@lambdaanalytics.co",
##    "destinatario": "elisa.velasquez@lambdaanalytics.co",
    "formato": "ambos",
    "activo": True,
}


def seed_destinatario(apps, schema_editor):
    DestinatarioReporte = apps.get_model("reporteria", "DestinatarioReporte")
    DestinatarioReporte.objects.get_or_create(
        tipo_reporte=_NUEVO_DESTINATARIO["tipo_reporte"],
        destinatario=_NUEVO_DESTINATARIO["destinatario"],
        defaults={
            "id": uuid.uuid4(),
            **{k: v for k, v in _NUEVO_DESTINATARIO.items() if k not in ("tipo_reporte", "destinatario")},
        },
    )


def remove_destinatario(apps, schema_editor):
    DestinatarioReporte = apps.get_model("reporteria", "DestinatarioReporte")
    DestinatarioReporte.objects.filter(
        destinatario=_NUEVO_DESTINATARIO["destinatario"],
        tipo_reporte=_NUEVO_DESTINATARIO["tipo_reporte"],
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("reporteria", "0007_remove_reportegenerado_template_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_destinatario, reverse_code=remove_destinatario),
    ]
