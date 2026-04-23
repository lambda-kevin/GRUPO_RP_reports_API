"""
Uso:
    python manage.py etl_asesor
    python manage.py etl_asesor --fecha 2026-04-21
"""
from datetime import datetime

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.reporteria.etl.asesor import ETLAsesor


class Command(BaseCommand):
    help = "Sincroniza SACLIE_01 (asesores por cliente) → SnapAsesor (PostgreSQL)"

    def add_arguments(self, parser):
        parser.add_argument("--fecha", type=str, default=None,
                            help="Fecha de corte YYYY-MM-DD (default: hoy)")

    def handle(self, *args, **options):
        fecha_hasta = (
            datetime.strptime(options["fecha"], "%Y-%m-%d").date()
            if options["fecha"] else timezone.localdate()
        )
        self.stdout.write(f"ETLAsesor: {fecha_hasta}")
        ok = ETLAsesor().ejecutar(fecha_hasta=fecha_hasta)
        if ok:
            self.stdout.write(self.style.SUCCESS("Completado."))
        else:
            self.stdout.write(self.style.ERROR("Fallo — revisar MetaSincronizacion."))
