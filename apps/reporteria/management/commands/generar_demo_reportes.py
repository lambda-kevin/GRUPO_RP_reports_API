from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pandas as pd
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.reporteria.generadores.excel import generar_excel
from apps.reporteria.generadores.pdf import generar_pdf
from apps.reporteria.models import MetaSincronizacion, SnapBancos, SnapCartera
from apps.reporteria.models.config import EstadoSync
from apps.reporteria.tasks import construir_context_cartera, construir_rows_reporte_bancos


class Command(BaseCommand):
    help = "Genera reportes demo (PDF y Excel) con datos ficticios de bancos y cartera."

    def add_arguments(self, parser):
        parser.add_argument(
            "--fecha",
            type=str,
            help="Fecha de corte en formato YYYY-MM-DD. Por defecto usa ayer.",
        )

    def handle(self, *args, **options):
        fecha_corte = self._resolver_fecha(options.get("fecha"))
        self._cargar_snapshots_demo(fecha_corte)
        self._actualizar_meta_sync_demo()

        output_dir = Path("reportes") / str(fecha_corte) / "demo"

        bancos_rows = construir_rows_reporte_bancos(fecha_corte)
        if not bancos_rows:
            raise CommandError("No fue posible construir datos demo para bancos.")

        bancos_pdf = generar_pdf(
            "reportes/bancos.html",
            {
                "rows": bancos_rows,
                "fecha_corte": fecha_corte,
                "periodo_texto": f"Demo cliente ({fecha_corte})",
                "generado_at": timezone.localtime(timezone.now()),
                "ultima_sincronizacion": timezone.localtime(timezone.now()),
            },
            output_dir / "bancos_demo.pdf",
        )

        bancos_excel = generar_excel(
            pd.DataFrame(bancos_rows),
            output_dir / "bancos_demo.xlsx",
        )

        cartera_rows, cartera_totales = construir_context_cartera(fecha_corte)
        if not cartera_rows:
            raise CommandError("No fue posible construir datos demo para cartera.")

        cartera_pdf = generar_pdf(
            "reportes/cartera.html",
            {
                "rows": cartera_rows,
                "totales": cartera_totales,
                "fecha_corte": fecha_corte,
                "ultima_sincronizacion": timezone.localtime(timezone.now()),
            },
            output_dir / "cartera_demo.pdf",
        )

        cartera_excel = generar_excel(
            pd.DataFrame(cartera_rows),
            output_dir / "cartera_demo.xlsx",
        )

        self.stdout.write(self.style.SUCCESS("Reportes demo generados correctamente:"))
        self.stdout.write(f"- {bancos_pdf}")
        self.stdout.write(f"- {bancos_excel}")
        self.stdout.write(f"- {cartera_pdf}")
        self.stdout.write(f"- {cartera_excel}")

    def _resolver_fecha(self, fecha_arg):
        if not fecha_arg:
            return timezone.localdate() - timedelta(days=1)

        try:
            return datetime.strptime(fecha_arg, "%Y-%m-%d").date()
        except ValueError as exc:
            raise CommandError("La fecha debe tener formato YYYY-MM-DD.") from exc

    def _actualizar_meta_sync_demo(self):
        ahora = timezone.now()
        MetaSincronizacion.objects.update_or_create(
            pipeline_nombre="etl_bancos",
            defaults={
                "estado": EstadoSync.OK,
                "ultima_ejecucion_ok": ahora,
                "registros_procesados": SnapBancos.objects.count(),
                "error_detalle": "",
            },
        )
        MetaSincronizacion.objects.update_or_create(
            pipeline_nombre="etl_cartera",
            defaults={
                "estado": EstadoSync.OK,
                "ultima_ejecucion_ok": ahora,
                "registros_procesados": SnapCartera.objects.count(),
                "error_detalle": "",
            },
        )

    def _cargar_snapshots_demo(self, fecha_corte):
        bancos_demo = [
            {
                "banco": "BANCOLOMBIA",
                "total_ingresos": Decimal("18450000.00"),
                "identificados": Decimal("14200000.00"),
                "no_identificados": Decimal("4250000.00"),
                "cant_transacciones": 24,
                "detalle_json": [
                    {"cliente_nit": "900123456", "cliente_nombre": "Clínica Central", "monto": "5200000.00"},
                    {"cliente_nit": "900654321", "cliente_nombre": "Oral Plus IPS", "monto": "4200000.00"},
                    {"cliente_nit": "901111222", "cliente_nombre": "Dentisalud SAS", "monto": "4800000.00"},
                ],
            },
            {
                "banco": "DAVIVIENDA",
                "total_ingresos": Decimal("9720000.00"),
                "identificados": Decimal("8120000.00"),
                "no_identificados": Decimal("1600000.00"),
                "cant_transacciones": 15,
                "detalle_json": [
                    {"cliente_nit": "901333444", "cliente_nombre": "Salud Integral", "monto": "3500000.00"},
                    {"cliente_nit": "901222333", "cliente_nombre": "Sonrisa Feliz", "monto": "4620000.00"},
                ],
            },
            {
                "banco": "BBVA",
                "total_ingresos": Decimal("6580000.00"),
                "identificados": Decimal("6580000.00"),
                "no_identificados": Decimal("0.00"),
                "cant_transacciones": 11,
                "detalle_json": [
                    {"cliente_nit": "900999888", "cliente_nombre": "Hospital del Norte", "monto": "6580000.00"},
                ],
            },
        ]

        for item in bancos_demo:
            SnapBancos.objects.update_or_create(
                fecha_corte=fecha_corte,
                banco=item["banco"],
                defaults={
                    "total_ingresos": item["total_ingresos"],
                    "identificados": item["identificados"],
                    "no_identificados": item["no_identificados"],
                    "cant_transacciones": item["cant_transacciones"],
                    "detalle_json": item["detalle_json"],
                    "flag_cuadre": False,
                },
            )

        cartera_demo = [
            {
                "cliente_nit": "900123456",
                "cliente_nombre": "Clínica Central",
                "vigente": Decimal("8500000.00"),
                "dias_1_30": Decimal("2200000.00"),
                "dias_31_60": Decimal("900000.00"),
                "dias_61_90": Decimal("450000.00"),
                "dias_91_180": Decimal("0.00"),
                "mas_180_dias": Decimal("0.00"),
                "total_deuda": Decimal("12050000.00"),
                "ultima_factura": fecha_corte - timedelta(days=8),
            },
            {
                "cliente_nit": "900654321",
                "cliente_nombre": "Oral Plus IPS",
                "vigente": Decimal("3200000.00"),
                "dias_1_30": Decimal("1800000.00"),
                "dias_31_60": Decimal("1400000.00"),
                "dias_61_90": Decimal("600000.00"),
                "dias_91_180": Decimal("0.00"),
                "mas_180_dias": Decimal("0.00"),
                "total_deuda": Decimal("7000000.00"),
                "ultima_factura": fecha_corte - timedelta(days=18),
            },
            {
                "cliente_nit": "901222333",
                "cliente_nombre": "Sonrisa Feliz",
                "vigente": Decimal("1400000.00"),
                "dias_1_30": Decimal("900000.00"),
                "dias_31_60": Decimal("700000.00"),
                "dias_61_90": Decimal("500000.00"),
                "dias_91_180": Decimal("250000.00"),
                "mas_180_dias": Decimal("150000.00"),
                "total_deuda": Decimal("3900000.00"),
                "ultima_factura": fecha_corte - timedelta(days=42),
            },
            {
                "cliente_nit": "901333444",
                "cliente_nombre": "Salud Integral",
                "vigente": Decimal("2650000.00"),
                "dias_1_30": Decimal("1200000.00"),
                "dias_31_60": Decimal("980000.00"),
                "dias_61_90": Decimal("420000.00"),
                "dias_91_180": Decimal("380000.00"),
                "mas_180_dias": Decimal("310000.00"),
                "total_deuda": Decimal("5940000.00"),
                "ultima_factura": fecha_corte - timedelta(days=63),
            },
        ]

        for item in cartera_demo:
            SnapCartera.objects.update_or_create(
                fecha_corte=fecha_corte,
                cliente_nit=item["cliente_nit"],
                defaults={
                    "cliente_nombre": item["cliente_nombre"],
                    "vigente": item["vigente"],
                    "dias_1_30": item["dias_1_30"],
                    "dias_31_60": item["dias_31_60"],
                    "dias_61_90": item["dias_61_90"],
                    "dias_91_180": item["dias_91_180"],
                    "mas_180_dias": item["mas_180_dias"],
                    "total_deuda": item["total_deuda"],
                    "ultima_factura": item["ultima_factura"],
                },
            )
