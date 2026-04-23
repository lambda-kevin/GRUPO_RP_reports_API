"""
Uso:
    python manage.py etl_tesoreria
    python manage.py etl_tesoreria --anio 2026
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.reporteria.etl.tesoreria import ETLTesoreria


class Command(BaseCommand):
    help = "Sincroniza tesorería (SAACXP + SAFACT) de Saint → SnapTesoreria (PostgreSQL)"

    def add_arguments(self, parser):
        parser.add_argument(
            "--anio", type=int, default=None,
            help="Año a sincronizar (default: año actual)",
        )

    def handle(self, *args, **options):
        anio = options["anio"] or timezone.localdate().year
        self.stdout.write(f"ETLTesoreria iniciando para año {anio}...")
        ok = ETLTesoreria().ejecutar(anio=anio)
        if ok:
            self.stdout.write(self.style.SUCCESS("ETLTesoreria completado."))
        else:
            self.stdout.write(self.style.ERROR("ETLTesoreria fallo — revisar MetaSincronizacion."))
