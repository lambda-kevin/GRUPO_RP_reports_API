"""
Migración de datos: siembra los ConfigUmbral que controlan la clasificación
de riesgo en el reporte de cartera.

Estos valores son editables desde el admin de Unfold (Configuración → Umbrales)
sin necesidad de deploy.  Si se borran o desactivan, el código usa los mismos
valores como fallback, de modo que el ETL nunca falla por ausencia de config.

Umbrales:
  cartera_riesgo_critico_dias  → 180  (bucket mas_180_dias → Crítico)
  cartera_riesgo_alto_dias     →  90  (bucket dias_91_180  → Alto)
  cartera_riesgo_medio_dias    →  60  (bucket dias_61_90   → Medio)
"""

import uuid
from django.db import migrations


_UMBRALES = [
    (
        "cartera_riesgo_critico_dias",
        180,
        "Días de vencimiento a partir de los cuales la cartera se clasifica como Crítico "
        "(semáforo rojo oscuro). Aplica al bucket >180 días de Saint.",
    ),
    (
        "cartera_riesgo_alto_dias",
        90,
        "Días de vencimiento a partir de los cuales la cartera se clasifica como Alto "
        "(semáforo naranja). Aplica al bucket 91–180 días de Saint.",
    ),
    (
        "cartera_riesgo_medio_dias",
        60,
        "Días de vencimiento a partir de los cuales la cartera se clasifica como Medio "
        "(semáforo amarillo). Aplica al bucket 61–90 días de Saint.",
    ),
]


def seed_umbrales(apps, schema_editor):
    ConfigUmbral = apps.get_model("reporteria", "ConfigUmbral")
    for nombre, valor, _ in _UMBRALES:
        ConfigUmbral.objects.get_or_create(
            nombre=nombre,
            defaults={
                "id": uuid.uuid4(),
                "valor": valor,
                "activo": True,
            },
        )


def remove_umbrales(apps, schema_editor):
    ConfigUmbral = apps.get_model("reporteria", "ConfigUmbral")
    ConfigUmbral.objects.filter(
        nombre__in=[nombre for nombre, _, _ in _UMBRALES]
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("reporteria", "0003_alter_logenvio_options"),
    ]

    operations = [
        migrations.RunPython(seed_umbrales, reverse_code=remove_umbrales),
    ]
