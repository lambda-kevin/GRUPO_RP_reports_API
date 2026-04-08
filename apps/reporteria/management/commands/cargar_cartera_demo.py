"""
Comando para cargar datos demo de cartera con clientes realistas de hospitales/clínicas.
Incluye clientes críticos (>$20M) para probar todas las funcionalidades del reporte ejecutivo.
"""
from datetime import timedelta
from decimal import Decimal
import random

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.reporteria.models import SnapCartera


class Command(BaseCommand):
    help = "Carga datos demo de cartera con hospitales y clínicas realistas."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limpiar",
            action="store_true",
            help="Elimina todos los datos de cartera antes de cargar los nuevos.",
        )

    def handle(self, *args, **options):
        fecha_corte = timezone.localdate()

        if options["limpiar"]:
            deleted, _ = SnapCartera.objects.all().delete()
            self.stdout.write(f"Eliminados {deleted} registros existentes.")

        # Clientes con deudas realistas de hospitales/clínicas colombianas
        # Incluimos varios >$20M para probar funcionalidad de alertas
        clientes_demo = [
            # === CLIENTES CRÍTICOS (>$20M) ===
            {
                "cliente_nit": "890905211",
                "cliente_nombre": "HOSPITAL UNIVERSITARIO SAN IGNACIO",
                "vigente": Decimal("12500000"),
                "dias_1_30": Decimal("8200000"),
                "dias_31_60": Decimal("15800000"),
                "dias_61_90": Decimal("22400000"),
                "dias_91_180": Decimal("18600000"),
                "mas_180_dias": Decimal("9500000"),
                "total_deuda": Decimal("87000000"),
                "ultima_factura": fecha_corte - timedelta(days=5),
                "responsable_cobro": "María Fernanda López",
            },
            {
                "cliente_nit": "860013779",
                "cliente_nombre": "FUNDACIÓN SANTA FE DE BOGOTÁ",
                "vigente": Decimal("18200000"),
                "dias_1_30": Decimal("12400000"),
                "dias_31_60": Decimal("8900000"),
                "dias_61_90": Decimal("6200000"),
                "dias_91_180": Decimal("3800000"),
                "mas_180_dias": Decimal("0"),
                "total_deuda": Decimal("49500000"),
                "ultima_factura": fecha_corte - timedelta(days=3),
                "responsable_cobro": "Carlos Alberto Ramírez",
            },
            {
                "cliente_nit": "890900286",
                "cliente_nombre": "HOSPITAL PABLO TOBÓN URIBE",
                "vigente": Decimal("8900000"),
                "dias_1_30": Decimal("15600000"),
                "dias_31_60": Decimal("12800000"),
                "dias_61_90": Decimal("4500000"),
                "dias_91_180": Decimal("0"),
                "mas_180_dias": Decimal("0"),
                "total_deuda": Decimal("41800000"),
                "ultima_factura": fecha_corte - timedelta(days=12),
                "responsable_cobro": "Andrea Milena Gómez",
            },
            {
                "cliente_nit": "800149384",
                "cliente_nombre": "CLÍNICA DEL COUNTRY",
                "vigente": Decimal("5200000"),
                "dias_1_30": Decimal("4800000"),
                "dias_31_60": Decimal("6200000"),
                "dias_61_90": Decimal("8900000"),
                "dias_91_180": Decimal("12400000"),
                "mas_180_dias": Decimal("6800000"),
                "total_deuda": Decimal("44300000"),
                "ultima_factura": fecha_corte - timedelta(days=8),
                "responsable_cobro": "María Fernanda López",
            },
            {
                "cliente_nit": "891800570",
                "cliente_nombre": "HOSPITAL UNIVERSITARIO DE SANTANDER",
                "vigente": Decimal("3400000"),
                "dias_1_30": Decimal("5200000"),
                "dias_31_60": Decimal("7800000"),
                "dias_61_90": Decimal("4600000"),
                "dias_91_180": Decimal("8200000"),
                "mas_180_dias": Decimal("5800000"),
                "total_deuda": Decimal("35000000"),
                "ultima_factura": fecha_corte - timedelta(days=22),
                "responsable_cobro": "Carlos Alberto Ramírez",
            },
            {
                "cliente_nit": "800197268",
                "cliente_nombre": "CLÍNICA UNIVERSITARIA COLOMBIA",
                "vigente": Decimal("9800000"),
                "dias_1_30": Decimal("7200000"),
                "dias_31_60": Decimal("4500000"),
                "dias_61_90": Decimal("2800000"),
                "dias_91_180": Decimal("1200000"),
                "mas_180_dias": Decimal("0"),
                "total_deuda": Decimal("25500000"),
                "ultima_factura": fecha_corte - timedelta(days=6),
                "responsable_cobro": "Andrea Milena Gómez",
            },
            # === CLIENTES ALTOS ($10M-$20M) ===
            {
                "cliente_nit": "860007336",
                "cliente_nombre": "FUNDACIÓN CARDIOINFANTIL",
                "vigente": Decimal("6800000"),
                "dias_1_30": Decimal("4200000"),
                "dias_31_60": Decimal("3800000"),
                "dias_61_90": Decimal("2400000"),
                "dias_91_180": Decimal("1200000"),
                "mas_180_dias": Decimal("0"),
                "total_deuda": Decimal("18400000"),
                "ultima_factura": fecha_corte - timedelta(days=4),
                "responsable_cobro": "María Fernanda López",
            },
            {
                "cliente_nit": "890985703",
                "cliente_nombre": "CLÍNICA LAS AMÉRICAS",
                "vigente": Decimal("5400000"),
                "dias_1_30": Decimal("3800000"),
                "dias_31_60": Decimal("2200000"),
                "dias_61_90": Decimal("1800000"),
                "dias_91_180": Decimal("2400000"),
                "mas_180_dias": Decimal("0"),
                "total_deuda": Decimal("15600000"),
                "ultima_factura": fecha_corte - timedelta(days=9),
                "responsable_cobro": "Carlos Alberto Ramírez",
            },
            {
                "cliente_nit": "890801130",
                "cliente_nombre": "HOSPITAL DEPARTAMENTAL DE VILLAVICENCIO",
                "vigente": Decimal("2800000"),
                "dias_1_30": Decimal("2400000"),
                "dias_31_60": Decimal("3200000"),
                "dias_61_90": Decimal("2800000"),
                "dias_91_180": Decimal("1800000"),
                "mas_180_dias": Decimal("0"),
                "total_deuda": Decimal("13000000"),
                "ultima_factura": fecha_corte - timedelta(days=15),
                "responsable_cobro": "Andrea Milena Gómez",
            },
            {
                "cliente_nit": "800065396",
                "cliente_nombre": "CLÍNICA REINA SOFÍA",
                "vigente": Decimal("4200000"),
                "dias_1_30": Decimal("2800000"),
                "dias_31_60": Decimal("1600000"),
                "dias_61_90": Decimal("1200000"),
                "dias_91_180": Decimal("800000"),
                "mas_180_dias": Decimal("400000"),
                "total_deuda": Decimal("11000000"),
                "ultima_factura": fecha_corte - timedelta(days=7),
                "responsable_cobro": "María Fernanda López",
            },
            # === CLIENTES MEDIOS ($5M-$10M) ===
            {
                "cliente_nit": "891900361",
                "cliente_nombre": "HOSPITAL UNIVERSITARIO DEL VALLE",
                "vigente": Decimal("3200000"),
                "dias_1_30": Decimal("1800000"),
                "dias_31_60": Decimal("1400000"),
                "dias_61_90": Decimal("900000"),
                "dias_91_180": Decimal("1200000"),
                "mas_180_dias": Decimal("0"),
                "total_deuda": Decimal("8500000"),
                "ultima_factura": fecha_corte - timedelta(days=11),
                "responsable_cobro": "Carlos Alberto Ramírez",
            },
            {
                "cliente_nit": "800099124",
                "cliente_nombre": "CLÍNICA MEDELLÍN",
                "vigente": Decimal("2800000"),
                "dias_1_30": Decimal("1600000"),
                "dias_31_60": Decimal("1200000"),
                "dias_61_90": Decimal("800000"),
                "dias_91_180": Decimal("600000"),
                "mas_180_dias": Decimal("0"),
                "total_deuda": Decimal("7000000"),
                "ultima_factura": fecha_corte - timedelta(days=14),
                "responsable_cobro": "Andrea Milena Gómez",
            },
            {
                "cliente_nit": "890903777",
                "cliente_nombre": "CLÍNICA EL ROSARIO",
                "vigente": Decimal("2400000"),
                "dias_1_30": Decimal("1400000"),
                "dias_31_60": Decimal("900000"),
                "dias_61_90": Decimal("600000"),
                "dias_91_180": Decimal("400000"),
                "mas_180_dias": Decimal("200000"),
                "total_deuda": Decimal("5900000"),
                "ultima_factura": fecha_corte - timedelta(days=20),
                "responsable_cobro": "María Fernanda López",
            },
            # === CLIENTES BAJOS (<$5M) ===
            {
                "cliente_nit": "800234567",
                "cliente_nombre": "IPS SALUD TOTAL",
                "vigente": Decimal("1800000"),
                "dias_1_30": Decimal("900000"),
                "dias_31_60": Decimal("600000"),
                "dias_61_90": Decimal("400000"),
                "dias_91_180": Decimal("200000"),
                "mas_180_dias": Decimal("0"),
                "total_deuda": Decimal("3900000"),
                "ultima_factura": fecha_corte - timedelta(days=10),
                "responsable_cobro": "Carlos Alberto Ramírez",
            },
            {
                "cliente_nit": "800345678",
                "cliente_nombre": "CENTRO MÉDICO IMBANACO",
                "vigente": Decimal("1400000"),
                "dias_1_30": Decimal("800000"),
                "dias_31_60": Decimal("500000"),
                "dias_61_90": Decimal("300000"),
                "dias_91_180": Decimal("0"),
                "mas_180_dias": Decimal("0"),
                "total_deuda": Decimal("3000000"),
                "ultima_factura": fecha_corte - timedelta(days=8),
                "responsable_cobro": "Andrea Milena Gómez",
            },
            {
                "cliente_nit": "800456789",
                "cliente_nombre": "CLÍNICA NUEVA",
                "vigente": Decimal("1200000"),
                "dias_1_30": Decimal("600000"),
                "dias_31_60": Decimal("400000"),
                "dias_61_90": Decimal("0"),
                "dias_91_180": Decimal("0"),
                "mas_180_dias": Decimal("0"),
                "total_deuda": Decimal("2200000"),
                "ultima_factura": fecha_corte - timedelta(days=6),
                "responsable_cobro": "María Fernanda López",
            },
            # === CLIENTES AL DÍA (solo vigente) ===
            {
                "cliente_nit": "800567890",
                "cliente_nombre": "HOSPITAL SAN RAFAEL",
                "vigente": Decimal("4500000"),
                "dias_1_30": Decimal("0"),
                "dias_31_60": Decimal("0"),
                "dias_61_90": Decimal("0"),
                "dias_91_180": Decimal("0"),
                "mas_180_dias": Decimal("0"),
                "total_deuda": Decimal("4500000"),
                "ultima_factura": fecha_corte - timedelta(days=2),
                "responsable_cobro": "Carlos Alberto Ramírez",
            },
            {
                "cliente_nit": "800678901",
                "cliente_nombre": "CLÍNICA PALERMO",
                "vigente": Decimal("2800000"),
                "dias_1_30": Decimal("0"),
                "dias_31_60": Decimal("0"),
                "dias_61_90": Decimal("0"),
                "dias_91_180": Decimal("0"),
                "mas_180_dias": Decimal("0"),
                "total_deuda": Decimal("2800000"),
                "ultima_factura": fecha_corte - timedelta(days=1),
                "responsable_cobro": "Andrea Milena Gómez",
            },
            {
                "cliente_nit": "800789012",
                "cliente_nombre": "IPS SURAMERICANA",
                "vigente": Decimal("1900000"),
                "dias_1_30": Decimal("0"),
                "dias_31_60": Decimal("0"),
                "dias_61_90": Decimal("0"),
                "dias_91_180": Decimal("0"),
                "mas_180_dias": Decimal("0"),
                "total_deuda": Decimal("1900000"),
                "ultima_factura": fecha_corte - timedelta(days=3),
                "responsable_cobro": "María Fernanda López",
            },
        ]

        created_count = 0
        updated_count = 0

        for item in clientes_demo:
            # Calcular próxima fecha de vencimiento (30 días después de última factura)
            proxima_venc = None
            if item["ultima_factura"] and item["vigente"] > 0:
                proxima_venc = item["ultima_factura"] + timedelta(days=30)

            obj, created = SnapCartera.objects.update_or_create(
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
                    "proxima_fecha_vencimiento": proxima_venc,
                    "responsable_cobro": item.get("responsable_cobro", ""),
                },
            )
            if created:
                created_count += 1
            else:
                updated_count += 1

        # Resumen
        total_cartera = sum(c["total_deuda"] for c in clientes_demo)
        criticos = [c for c in clientes_demo if c["total_deuda"] > Decimal("20000000")]
        total_criticos = sum(c["total_deuda"] for c in criticos)

        self.stdout.write(self.style.SUCCESS("\n✓ Datos de cartera cargados exitosamente"))
        self.stdout.write(f"  Fecha de corte: {fecha_corte}")
        self.stdout.write(f"  Registros creados: {created_count}")
        self.stdout.write(f"  Registros actualizados: {updated_count}")
        self.stdout.write(f"  Total clientes: {len(clientes_demo)}")
        self.stdout.write(f"  Cartera total: ${total_cartera:,.0f}")
        self.stdout.write(f"  Clientes críticos (>$20M): {len(criticos)}")
        self.stdout.write(f"  Total cartera crítica: ${total_criticos:,.0f}")
        self.stdout.write("\nPuede ver el reporte en: http://localhost:5173/cartera")
