"""
Migración de datos: reactiva elisa.velasquez@lambdaanalytics.co
como destinataria del reporte cartera_vencimiento.
"""

from django.db import migrations


def reactivar(apps, schema_editor):
    apps.get_model("reporteria", "DestinatarioReporte").objects.filter(
        tipo_reporte="cartera_vencimiento",
        destinatario="elisa.velasquez@lambdaanalytics.co",
    ).update(activo=True)


def desactivar(apps, schema_editor):
    apps.get_model("reporteria", "DestinatarioReporte").objects.filter(
        tipo_reporte="cartera_vencimiento",
        destinatario="elisa.velasquez@lambdaanalytics.co",
    ).update(activo=False)


class Migration(migrations.Migration):

    dependencies = [
        ("reporteria", "0009_seed_destinatario_esteban"),
    ]

    operations = [
        migrations.RunPython(reactivar, reverse_code=desactivar),
    ]
