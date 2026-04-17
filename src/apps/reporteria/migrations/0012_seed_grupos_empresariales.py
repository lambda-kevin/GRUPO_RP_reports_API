from django.db import migrations

GRUPOS = [
    {
        "nombre": "Grupo Zentria",
        "peso": 1,
        "miembros": [
            "AVIDANTI S.A.S",
            "ANGIOGRAFIA DE COLOMBIA S.A.S",
            "CLINICA AVIDANTI ARMENIA S.A.S",
            "CLINICA BLAS DE LEZO S.A.S",
            "CLINICA CHIA SAS",
            "CLINICA LA MILAGROSA S.A.",
            "CLINICA MEDIESP S.A.S",
            "DIACOR SOACHA ZONA FRANCA SAS",
            "INVERCLINICAS S.A.S",
            "ONCOLOGOS DEL OCCIDENTE S.A.S",
            "ORGANIZACION CLINICA GENERAL DEL NORTE S.A",
            "SOCIEDAD SAN JOSE DE TORICES S.A.S",
        ],
    },
    {
        "nombre": "Grupo SURA",
        "peso": 2,
        "miembros": [
            "EPS SURAMERICANA S. A",
            "SEGUROS DE RIESGOS LABORALES SURAMERICANA S.A.",
            "SEGUROS DE VIDA SURAMERICANA S.A.",
            "SEGUROS GENERALES SURAMERICANA S.A.",
            "SERVICIOS DE SALUD IPS SURAMERICANA S.A.",
        ],
    },
    {
        "nombre": "Grupo Quirónsalud",
        "peso": 3,
        "miembros": [
            "CLINICA IMBANACO SAS",
            "CLINICA MEDELLIN S.A.S",
            "INVERSIONES MEDICAS DE ANTIOQUIA S.A",
            "CENTRO ONCOLOGICO DE ANTIOQUIA S.A",
            "CLINICA OFTALMOLOGICA DE ANTIOQUIA S.A",
            "FUNDACION COLOMBIANA DE CANCEROLOGIA CLINICA VIDA",
        ],
    },
    {
        "nombre": "Grupo AUNA",
        "peso": 4,
        "miembros": [
            "PROMOTORA MEDICA LAS AMERICAS S.A",
            "CLINICA PORTO AZUL S.A",
            "ONCOMEDICA S.A.S",
        ],
    },
]


def seed_grupos(apps, schema_editor):
    GrupoEmpresarial = apps.get_model("reporteria", "GrupoEmpresarial")
    MiembroGrupoEmpresarial = apps.get_model("reporteria", "MiembroGrupoEmpresarial")

    for g in GRUPOS:
        grupo, _ = GrupoEmpresarial.objects.get_or_create(
            nombre=g["nombre"],
            defaults={"peso": g["peso"], "activo": True},
        )
        grupo.peso = g["peso"]
        grupo.save(update_fields=["peso"])

        for nombre in g["miembros"]:
            MiembroGrupoEmpresarial.objects.get_or_create(
                grupo=grupo,
                nombre_cliente=nombre,
                defaults={"activo": True},
            )


def unseed_grupos(apps, schema_editor):
    GrupoEmpresarial = apps.get_model("reporteria", "GrupoEmpresarial")
    GrupoEmpresarial.objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ("reporteria", "0011_grupo_empresarial"),
    ]

    operations = [
        migrations.RunPython(seed_grupos, unseed_grupos),
    ]
