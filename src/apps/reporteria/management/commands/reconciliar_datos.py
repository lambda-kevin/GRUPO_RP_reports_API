"""
Auditoría y reconciliación Saint SQL Server → SnapCartera (PostgreSQL).

Uso:
    python manage.py reconciliar_datos
    python manage.py reconciliar_datos --fecha 2026-04-16
    python manage.py reconciliar_datos --tabla cartera
    python manage.py reconciliar_datos --tabla bancos --anio 2026
"""
import os
import pyodbc
from datetime import date, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db.models import Count, Sum
from django.utils import timezone

from apps.reporteria.models import SnapCartera, SnapBancos

SERVER   = os.getenv("SAINT_HOST", "192.168.0.1")
DATABASE = os.getenv("SAINT_DATABASE", "Cierremes")
USER     = os.getenv("SAINT_USER", "sa")
PASSWORD = os.getenv("SAINT_PASSWORD", "Saint123*")
DRIVER   = os.getenv("SAINT_DRIVER", "ODBC Driver 18 for SQL Server")


def _saint_conn():
    cs = (
        f"DRIVER={{{DRIVER}}};SERVER={SERVER};DATABASE={DATABASE};"
        f"UID={USER};PWD={PASSWORD};TrustServerCertificate=yes;"
        "Connection Timeout=10;"
    )
    return pyodbc.connect(cs)


def _ok(msg): return f"[OK]  {msg}"
def _warn(msg): return f"[!!]  {msg}"
def _fail(msg): return f"[XX]  {msg}"


class Command(BaseCommand):
    help = "Reconcilia datos Saint SQL Server vs PostgreSQL (SnapCartera / SnapBancos)"

    def add_arguments(self, parser):
        parser.add_argument(
            "--tabla", choices=["cartera", "bancos", "todas"], default="todas",
            help="Tabla a auditar (default: todas)",
        )
        parser.add_argument(
            "--fecha", type=str, default=None,
            help="Fecha de corte YYYY-MM-DD (default: ayer)",
        )
        parser.add_argument(
            "--anio", type=int, default=None,
            help="Año para auditoría de bancos (default: año actual)",
        )
        parser.add_argument(
            "--tolerancia", type=float, default=1.0,
            help="Diferencia monetaria máxima aceptable en COP (default: 1.0)",
        )

    def handle(self, *args, **options):
        tabla     = options["tabla"]
        tolerancia = options["tolerancia"]

        if options["fecha"]:
            fecha_corte = date.fromisoformat(options["fecha"])
        else:
            fecha_corte = timezone.localdate() - timedelta(days=1)

        anio = options["anio"] or timezone.localdate().year

        self.stdout.write(f"\n{'='*60}")
        self.stdout.write(f"  RECONCILIACION SAINT -> POSTGRESQL")
        self.stdout.write(f"  Fecha corte : {fecha_corte}")
        self.stdout.write(f"  Año bancos  : {anio}")
        self.stdout.write(f"  Tolerancia  : ${tolerancia:,.2f} COP")
        self.stdout.write(f"{'='*60}\n")

        try:
            conn = _saint_conn()
            self.stdout.write(_ok("Conexión Saint establecida"))
        except Exception as exc:
            self.stdout.write(_fail(f"Sin conexión a Saint: {exc}"))
            self.stdout.write("  Ejecutando solo auditoría PostgreSQL...\n")
            conn = None

        resultados = []

        if tabla in ("cartera", "todas"):
            resultados.extend(self._auditar_cartera(conn, fecha_corte, tolerancia))

        if tabla in ("bancos", "todas"):
            resultados.extend(self._auditar_bancos(conn, anio, tolerancia))

        if conn:
            conn.close()

        self.stdout.write(f"\n{'='*60}")
        self.stdout.write(f"  RESUMEN ({len(resultados)} pruebas)")
        self.stdout.write(f"{'='*60}")
        ok   = sum(1 for r in resultados if r["estado"] == "ok")
        warn = sum(1 for r in resultados if r["estado"] == "warn")
        fail = sum(1 for r in resultados if r["estado"] == "fail")
        self.stdout.write(f"  OK   : {ok}")
        self.stdout.write(f"  WARN : {warn}")
        self.stdout.write(f"  FAIL : {fail}\n")

    # ─── Cartera ──────────────────────────────────────────────────────────────

    def _auditar_cartera(self, conn, fecha_corte, tolerancia):
        self.stdout.write("--- CARTERA ---")
        resultados = []

        # PostgreSQL
        pg_agg = (
            SnapCartera.objects
            .filter(fecha_corte=fecha_corte)
            .aggregate(clientes=Count("cliente_nit"), total=Sum("total_deuda"))
        )
        pg_clientes = pg_agg["clientes"] or 0
        pg_total    = float(pg_agg["total"] or 0)

        self.stdout.write(f"  PostgreSQL  | clientes={pg_clientes:,} | total=${pg_total:,.2f}")

        if pg_clientes == 0:
            # Buscar último snapshot disponible
            ultimo = (
                SnapCartera.objects
                .order_by("-fecha_corte")
                .values_list("fecha_corte", flat=True)
                .first()
            )
            if ultimo:
                self.stdout.write(_warn(f"Sin snapshot para {fecha_corte}. Último disponible: {ultimo}"))
                resultados.append({"prueba": "cartera_snapshot_fecha", "estado": "warn"})
            else:
                self.stdout.write(_fail("SnapCartera vacío — ejecutar ETL primero"))
                resultados.append({"prueba": "cartera_snapshot_existe", "estado": "fail"})
            return resultados

        if not conn:
            self.stdout.write(_warn("Sin Saint — omitiendo comparación cruzada"))
            resultados.append({"prueba": "cartera_saint_conn", "estado": "warn"})
            return resultados

        # Saint
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT COUNT(DISTINCT CL.CodClie) AS clientes, SUM(TR.Saldo) AS total
                FROM SAACXC TR
                JOIN SACLIE CL ON TR.CodClie = CL.CodClie
                WHERE TR.FechaE <= ?
                  AND TR.Saldo > 0
                  AND SUBSTRING(TR.TipoCxc,1,1) IN ('1','2','6','7')
                """,
                fecha_corte,
            )
            row = cursor.fetchone()
            saint_clientes = int(row.clientes or 0)
            saint_total    = float(row.total or 0)
            self.stdout.write(f"  Saint       | clientes={saint_clientes:,} | total=${saint_total:,.2f}")
        except Exception as exc:
            self.stdout.write(_warn(f"Error consultando Saint cartera: {exc}"))
            resultados.append({"prueba": "cartera_saint_query", "estado": "warn"})
            return resultados

        # Prueba 1: Volumetría
        diff_cli = abs(pg_clientes - saint_clientes)
        if diff_cli == 0:
            self.stdout.write(_ok(f"Volumetría clientes: {pg_clientes:,} == {saint_clientes:,}"))
            resultados.append({"prueba": "cartera_volumetria", "estado": "ok"})
        else:
            self.stdout.write(_fail(f"Volumetría clientes: PG={pg_clientes:,} vs Saint={saint_clientes:,} (diff={diff_cli:,})"))
            resultados.append({"prueba": "cartera_volumetria", "estado": "fail"})

        # Prueba 2: Sumatoria financiera
        diff_cop = abs(pg_total - saint_total)
        pct_diff = diff_cop / saint_total * 100 if saint_total else 0
        if diff_cop <= tolerancia:
            self.stdout.write(_ok(f"Saldo cuadra: diff=${diff_cop:,.2f} COP (dentro de tolerancia)"))
            resultados.append({"prueba": "cartera_checksum_financiero", "estado": "ok"})
        elif pct_diff < 1.0:
            self.stdout.write(_warn(f"Saldo leve descuadre: diff=${diff_cop:,.2f} ({pct_diff:.3f}%)"))
            resultados.append({"prueba": "cartera_checksum_financiero", "estado": "warn"})
        else:
            self.stdout.write(_fail(f"Saldo DESCUADRADO: diff=${diff_cop:,.2f} ({pct_diff:.2f}%)"))
            resultados.append({"prueba": "cartera_checksum_financiero", "estado": "fail"})

        # Prueba 3: Spot check (3 NITs aleatorios)
        self._spot_check_cartera(conn, fecha_corte, resultados)

        return resultados

    def _spot_check_cartera(self, conn, fecha_corte, resultados):
        muestra = list(
            SnapCartera.objects
            .filter(fecha_corte=fecha_corte, total_deuda__gt=0)
            .order_by("?")[:3]
            .values("cliente_nit", "cliente_nombre", "total_deuda")
        )
        if not muestra:
            return

        self.stdout.write("  Spot check (3 NITs aleatorios):")
        cursor = conn.cursor()
        errores = 0
        for r in muestra:
            nit = r["cliente_nit"]
            pg_td = float(r["total_deuda"])
            try:
                cursor.execute(
                    """
                    SELECT SUM(TR.Saldo)
                    FROM SAACXC TR
                    JOIN SACLIE CL ON TR.CodClie = CL.CodClie
                    WHERE CL.ID3 = ? AND TR.FechaE <= ? AND TR.Saldo > 0
                      AND SUBSTRING(TR.TipoCxc,1,1) IN ('1','2','6','7')
                    """,
                    nit, fecha_corte,
                )
                saint_td = float(cursor.fetchone()[0] or 0)
                diff = abs(pg_td - saint_td)
                if diff < 1.0:
                    self.stdout.write(f"    {_ok(f'{nit} | PG=${pg_td:,.0f} Saint=${saint_td:,.0f}')}")
                else:
                    self.stdout.write(f"    {_warn(f'{nit} | PG=${pg_td:,.0f} Saint=${saint_td:,.0f} diff=${diff:,.0f}')}")
                    errores += 1
            except Exception as exc:
                self.stdout.write(f"    {_warn(f'{nit} error: {exc}')}")
                errores += 1

        estado = "ok" if errores == 0 else ("warn" if errores < 2 else "fail")
        resultados.append({"prueba": "cartera_spot_check", "estado": estado})

    # ─── Bancos ───────────────────────────────────────────────────────────────

    def _auditar_bancos(self, conn, anio, tolerancia):
        self.stdout.write("\n--- BANCOS (SnapBancos) ---")
        resultados = []

        pg_agg = (
            SnapBancos.objects
            .filter(fecha_corte__year=anio)
            .aggregate(
                registros=Count("id"),
                total_ingresos=Sum("total_ingresos"),
            )
        )
        pg_reg    = pg_agg["registros"] or 0
        pg_total  = float(pg_agg["total_ingresos"] or 0)

        self.stdout.write(f"  PostgreSQL  | registros={pg_reg:,} | total_ingresos=${pg_total:,.2f}")

        if pg_reg == 0:
            self.stdout.write(_fail(f"SnapBancos vacío para {anio} — ejecutar ETL bancos"))
            resultados.append({"prueba": "bancos_snapshot_existe", "estado": "fail"})
            return resultados

        if not conn:
            self.stdout.write(_warn("Sin Saint — omitiendo comparación cruzada"))
            resultados.append({"prueba": "bancos_saint_conn", "estado": "warn"})
            return resultados

        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) AS reg FROM SaintMovimientoBanco WHERE YEAR(fecha) = ?",
                anio,
            )
            saint_reg = int(cursor.fetchone()[0] or 0)
            self.stdout.write(f"  Saint       | registros={saint_reg:,}")

            diff = abs(pg_reg - saint_reg)
            if diff == 0:
                self.stdout.write(_ok(f"Volumetría movimientos: {pg_reg:,} == {saint_reg:,}"))
                resultados.append({"prueba": "bancos_volumetria", "estado": "ok"})
            else:
                pct = diff / saint_reg * 100 if saint_reg else 0
                nivel = "warn" if pct < 5 else "fail"
                self.stdout.write(
                    (lambda m: _warn(m) if nivel == "warn" else _fail(m))(
                        f"Volumetría movimientos: PG={pg_reg:,} vs Saint={saint_reg:,} diff={diff:,} ({pct:.1f}%)"
                    )
                )
                resultados.append({"prueba": "bancos_volumetria", "estado": nivel})
        except Exception as exc:
            self.stdout.write(_warn(f"SaintMovimientoBanco no disponible: {exc}"))
            resultados.append({"prueba": "bancos_saint_query", "estado": "warn"})

        return resultados
