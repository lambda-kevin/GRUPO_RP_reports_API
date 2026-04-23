"""
Uso:
    python manage.py etl_saldo_favor
    python manage.py etl_saldo_favor --fecha 2026-04-20
"""
from datetime import datetime
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.reporteria.etl.saldo_favor import ETLSaldoFavor


class Command(BaseCommand):
    help = "Sincroniza SAACXC (TipoCxc='41', Saldo>0) -> SnapSaldoFavor (PostgreSQL)"

    def add_arguments(self, parser):
        parser.add_argument("--fecha", type=str, default=None,
                            help="Fecha de corte YYYY-MM-DD (default: hoy)")

    def handle(self, *args, **options):
        fecha_hasta = (
            datetime.strptime(options["fecha"], "%Y-%m-%d").date()
            if options["fecha"] else timezone.localdate()
        )
        self.stdout.write(f"ETLSaldoFavor: {fecha_hasta}")
        ok = ETLSaldoFavor().ejecutar(fecha_hasta=fecha_hasta)
        if ok:
            self.stdout.write(self.style.SUCCESS("Completado."))
        else:
            self.stdout.write(self.style.ERROR("Fallo - revisar MetaSincronizacion."))
