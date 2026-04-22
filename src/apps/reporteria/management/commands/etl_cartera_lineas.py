"""
Uso:
    python manage.py etl_cartera_lineas
    python manage.py etl_cartera_lineas --fecha 2026-04-17
    python manage.py etl_cartera_lineas --desde 2025-01-01
"""
from datetime import date, datetime
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.reporteria.etl.cartera_lineas import ETLCarteraLineas


class Command(BaseCommand):
    help = "Sincroniza SAACXC (por línea/CodVend) → SnapCarteraLinea (PostgreSQL)"

    def add_arguments(self, parser):
        parser.add_argument("--fecha", type=str, default=None,
                            help="Fecha de corte YYYY-MM-DD (default: hoy)")
        parser.add_argument("--desde", type=str, default=None,
                            help="Fecha desde YYYY-MM-DD (default: 2000-01-01)")

    def handle(self, *args, **options):
        fecha_hasta = (
            datetime.strptime(options["fecha"], "%Y-%m-%d").date()
            if options["fecha"] else timezone.localdate()
        )
        fecha_desde = (
            datetime.strptime(options["desde"], "%Y-%m-%d").date()
            if options["desde"] else date(2000, 1, 1)
        )
        self.stdout.write(f"ETLCarteraLineas: {fecha_desde} -> {fecha_hasta}")
        ok = ETLCarteraLineas().ejecutar(fecha_hasta=fecha_hasta, fecha_desde=fecha_desde)
        if ok:
            self.stdout.write(self.style.SUCCESS("Completado."))
        else:
            self.stdout.write(self.style.ERROR("Fallo — revisar MetaSincronizacion."))
