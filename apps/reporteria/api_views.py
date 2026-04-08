import logging
import os
import hashlib
import time
import threading
from decimal import Decimal
from datetime import datetime, date
from collections import defaultdict

from django.db.models import Count, Q, Sum
from django.core.cache import cache
from django.conf import settings
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.generics import ListAPIView
import pyodbc

from apps.reporteria.models import LogEnvio, MetaSincronizacion, SnapBancos, AnalisisCarteraIA
from .serializers import LogEnvioSerializer, MetaSincronizacionSerializer, SnapBancosSerializer

logger = logging.getLogger(__name__)


def _monto_corto(valor):
    """
    Formato abreviado en pesos colombianos (COP).
    Convenciones:
      Separador de miles : punto  (.)   → $1.234.567
      Separador decimal  : coma   (,)   → $1,2M
      MM = miles de millones (10^9)
      B  = billón colombiano (10^12)
    """
    monto = float(valor or 0)
    abs_monto = abs(monto)
    signo = "-" if monto < 0 else ""

    def _abr(val, decimals=1):
        # Python usa punto como decimal; lo reemplazamos por coma (convención colombiana)
        return f"{val:.{decimals}f}".replace(".", ",")

    if abs_monto >= 1_000_000_000_000:
        return f"{signo}${_abr(abs_monto / 1_000_000_000_000)}B"   # billón colombiano
    if abs_monto >= 1_000_000_000:
        return f"{signo}${_abr(abs_monto / 1_000_000_000)}MM"      # miles de millones
    if abs_monto >= 1_000_000:
        return f"{signo}${_abr(abs_monto / 1_000_000)}M"           # millones
    if abs_monto >= 1_000:
        return f"{signo}${abs_monto / 1_000:,.0f}K".replace(",", ".")  # miles sin decimal
    return f"{signo}${abs_monto:,.0f}".replace(",", ".")            # formato completo


SAINT_HOST = os.getenv("SAINT_HOST", "192.168.0.1")
SAINT_USER = os.getenv("SAINT_USER", "sa")
SAINT_PASSWORD = os.getenv("SAINT_PASSWORD", "")
SAINT_DRIVER = os.getenv("SAINT_ODBC_DRIVER", "ODBC Driver 18 for SQL Server")
CARTERA_CACHE_TTL = 600
BANCOS_CACHE_TTL = 300
_MEM_CACHE = {}

# Per-key locks to prevent thundering herd: only one thread queries Saint per cache key
_KEY_LOCKS: dict[str, threading.Lock] = {}
_KEY_LOCKS_MUTEX = threading.Lock()


def _key_lock(key: str) -> threading.Lock:
    with _KEY_LOCKS_MUTEX:
        if key not in _KEY_LOCKS:
            _KEY_LOCKS[key] = threading.Lock()
        return _KEY_LOCKS[key]


def _saint_connect(database="Cierremes"):
    saint_db = settings.DATABASES.get("saint", {}) if hasattr(settings, "DATABASES") else {}
    host = os.getenv("SAINT_HOST") or saint_db.get("HOST") or SAINT_HOST
    port = os.getenv("SAINT_PORT") or saint_db.get("PORT") or "1433"
    user = os.getenv("SAINT_USER") or saint_db.get("USER") or SAINT_USER
    password = (
        os.getenv("SAINT_PASSWORD")
        or os.getenv("SAINT_PASS")
        or saint_db.get("PASSWORD")
        or SAINT_PASSWORD
    )
    driver = os.getenv("SAINT_ODBC_DRIVER") or SAINT_DRIVER

    if not password:
        raise RuntimeError("SAINT_PASSWORD no configurada en entorno")
    # tcp: prefix forces TCP/IP (avoids Named Pipes fallback); port included explicitly
    conn_str = (
        f"DRIVER={{{driver}}};SERVER=tcp:{host},{port};DATABASE={database};"
        f"UID={user};PWD={password};TrustServerCertificate=yes;Connection Timeout=15;"
    )
    return pyodbc.connect(conn_str, timeout=15)


def _to_date(value, default_value):
    if not value or (isinstance(value, str) and not value.strip()):
        return default_value
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except ValueError:
        return default_value


def _safe_db_name(db_name):
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
    if not db_name or any(ch not in allowed for ch in db_name):
        raise ValueError(f"Nombre de base de datos inválido: {db_name}")
    return db_name


def _safe_ident(name):
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
    if not name or any(ch not in allowed for ch in name):
        raise ValueError(f"Identificador inválido: {name}")
    return name


def _cache_get_safe(key):
    now = time.time()
    mem_entry = _MEM_CACHE.get(key)
    if mem_entry and mem_entry["exp"] > now:
        return mem_entry["val"]
    try:
        return cache.get(key)
    except Exception as exc:
        logger.warning(f"Cache GET no disponible ({key}): {exc}")
        return None


def _cache_set_safe(key, value, timeout):
    _MEM_CACHE[key] = {"val": value, "exp": time.time() + max(int(timeout or 0), 1)}
    try:
        cache.set(key, value, timeout)
    except Exception as exc:
        logger.warning(f"Cache SET no disponible ({key}): {exc}")


def _db_exists_with_table(cursor, db_name, table_name):
    db = _safe_db_name(db_name)
    sql = f"SELECT 1 FROM [{db}].sys.tables WHERE name = ?"
    cursor.execute(sql, [table_name])
    return cursor.fetchone() is not None


def _descubrir_db(tabla_objetivo, candidatas, probe_sql=None, probe_params=None):
    cache_key = f"saint:db:{tabla_objetivo}:{hashlib.md5('|'.join(candidatas).encode()).hexdigest()}"
    cached = _cache_get_safe(cache_key)
    if cached:
        return cached

    conn = _saint_connect("master")
    try:
        cursor = conn.cursor()
        for db_name in candidatas:
            try:
                if not _db_exists_with_table(cursor, db_name, tabla_objetivo):
                    continue
                if probe_sql:
                    db = _safe_db_name(db_name)
                    cursor.execute(probe_sql.format(db=db), probe_params or [])
                    row = cursor.fetchone()
                    if row and int(row[0] or 0) > 0:
                        _cache_set_safe(cache_key, db_name, 600)
                        return db_name
                    continue
                _cache_set_safe(cache_key, db_name, 600)
                return db_name
            except Exception:
                continue
    finally:
        conn.close()
    raise RuntimeError(f"No se encontró base de datos válida para tabla {tabla_objetivo}")


def _db_cartera(fecha_hasta):
    candidatas_env = os.getenv("SAINT_CARTERA_DB_CANDIDATES", "")
    candidatas = [x.strip() for x in candidatas_env.split(",") if x.strip()]
    if not candidatas:
        candidatas = ["Cierremes", "EnterpriseAdmin_RP", "EnterpriseAdminDb", "Cirugias"]
    probe_sql = "SELECT COUNT(1) FROM [{db}].dbo.SAACXC WHERE Saldo > 0 AND FechaE <= ?"
    return _descubrir_db("SAACXC", candidatas, probe_sql=probe_sql, probe_params=[fecha_hasta])


def _db_bancos(anio):
    candidatas_env = os.getenv("SAINT_BANKS_DB_CANDIDATES", "")
    candidatas = [x.strip() for x in candidatas_env.split(",") if x.strip()]
    if not candidatas:
        candidatas = ["EnterpriseAdmin_RP", "EnterpriseAdminDb", "Cierremes"]
    probe_sql = "SELECT COUNT(1) FROM [{db}].dbo.SAFACT WHERE YEAR(FechaE) = ?"
    return _descubrir_db("SAFACT", candidatas, probe_sql=probe_sql, probe_params=[anio])


def _doc_column_saacxc(db_name):
    cache_key = f"saint:saacxc:doc-col:{db_name}"
    cached = _cache_get_safe(cache_key)
    if cached:
        return cached

    db_safe = _safe_db_name(db_name)
    conn = _saint_connect(db_name)
    try:
        cursor = conn.cursor()
        for col in ("NumeroD", "NumDoc"):
            sql = """
            SELECT 1
            FROM [{db}].sys.columns
            WHERE object_id = OBJECT_ID('dbo.SAACXC')
              AND name = ?
            """.format(db=db_safe)
            cursor.execute(sql, [col])
            if cursor.fetchone():
                _cache_set_safe(cache_key, col, 3600)
                return col
    finally:
        conn.close()
    raise RuntimeError(f"No se encontró columna de documento en {db_name}.dbo.SAACXC (NumeroD/NumDoc)")


def _consultar_cartera_saint(fecha_hasta, fecha_desde=date(2000, 1, 1)):
    db = _db_cartera(fecha_hasta)
    db_safe = _safe_db_name(db)
    sql = """
    SELECT
        ISNULL(CL.ID3, '') AS nit,
        ISNULL(CL.Descrip, '') AS cliente,
        ISNULL(CID.Descrip, 'Sin Ciudad') AS ciudad,
        ISNULL(VD.Descrip, 'Sin Vendedor') AS vendedor,
        ISNULL(VD.Clase, 'Sin Línea') AS linea,
        SUM(CASE WHEN DATEDIFF(day, TR.FechaV, ?) <= 0 THEN TR.Saldo ELSE 0 END) AS vigente,
        SUM(CASE WHEN DATEDIFF(day, TR.FechaV, ?) BETWEEN 1 AND 30 THEN TR.Saldo ELSE 0 END) AS v_1_30,
        SUM(CASE WHEN DATEDIFF(day, TR.FechaV, ?) BETWEEN 31 AND 60 THEN TR.Saldo ELSE 0 END) AS v_31_60,
        SUM(CASE WHEN DATEDIFF(day, TR.FechaV, ?) BETWEEN 61 AND 90 THEN TR.Saldo ELSE 0 END) AS v_61_90,
        SUM(CASE WHEN DATEDIFF(day, TR.FechaV, ?) BETWEEN 91 AND 180 THEN TR.Saldo ELSE 0 END) AS v_91_180,
        SUM(CASE WHEN DATEDIFF(day, TR.FechaV, ?) > 180 THEN TR.Saldo ELSE 0 END) AS v_mas_180,
        SUM(TR.Saldo) AS total,
        MAX(TR.FechaE) AS ultima_factura,
        MIN(CASE WHEN TR.FechaV >= ? THEN TR.FechaV END) AS proxima_fecha_vencimiento,
        MAX(CASE WHEN DATEDIFF(day, TR.FechaV, ?) > 0 THEN DATEDIFF(day, TR.FechaV, ?) ELSE 0 END) AS dias_mora_max
    FROM [{db}].dbo.SAACXC TR
    JOIN [{db}].dbo.SACLIE CL ON TR.CodClie = CL.CodClie
    LEFT JOIN [{db}].dbo.SACIUDAD CID ON CL.Ciudad = CID.Ciudad
    LEFT JOIN [{db}].dbo.SAVEND VD ON CL.CodVend = VD.CodVend
    WHERE TR.FechaE <= ?
      AND TR.FechaE >= ?
      AND TR.Saldo > 0
      AND SUBSTRING(TR.TipoCxc,1,1) IN ('1','2','6','7')
    GROUP BY CL.ID3, CL.Descrip, CID.Descrip, VD.Descrip, VD.Clase
    ORDER BY SUM(TR.Saldo) DESC
    """.format(db=db_safe)
    params = (
        fecha_hasta, fecha_hasta, fecha_hasta, fecha_hasta, fecha_hasta, fecha_hasta,
        fecha_hasta, fecha_hasta, fecha_hasta, fecha_hasta, fecha_desde,
    )
    conn = _saint_connect(db)
    try:
        cursor = conn.cursor()
        cursor.execute(sql, params)
        data = []
        for row in cursor.fetchall():
            vigente = float(row.vigente or 0)
            d1 = float(row.v_1_30 or 0)
            d31 = float(row.v_31_60 or 0)
            d61 = float(row.v_61_90 or 0)
            d91 = float(row.v_91_180 or 0)
            d180 = float(row.v_mas_180 or 0)
            total = float(row.total or 0)
            data.append(
                {
                    "fecha_corte": str(fecha_hasta),
                    "cliente_nit": (row.nit or "").strip(),
                    "cliente_nombre": (row.cliente or "").strip(),
                    "ciudad": (row.ciudad or "Sin Ciudad").strip() or "Sin Ciudad",
                    "vendedor": (row.vendedor or "Sin Vendedor").strip() or "Sin Vendedor",
                    "linea": (row.linea or "").strip(),
                    "vigente": vigente,
                    "dias_1_30": d1,
                    "dias_31_60": d31,
                    "dias_61_90": d61,
                    "dias_91_180": d91,
                    "mas_180_dias": d180,
                    "total_deuda": total,
                    "ultima_factura": row.ultima_factura.strftime("%Y-%m-%d") if row.ultima_factura else None,
                    "proxima_fecha_vencimiento": row.proxima_fecha_vencimiento.strftime("%Y-%m-%d") if row.proxima_fecha_vencimiento else None,
                    "responsable_cobro": "Cartera",
                    "dias_mora_max": int(row.dias_mora_max or 0),
                    "fuente_db": db,
                }
            )
        return data
    finally:
        conn.close()


def _cartera_cacheada(fecha_hasta, fecha_desde):
    key_raw = f"{fecha_hasta.isoformat()}|{fecha_desde.isoformat()}"
    key = f"cartera:lista:{hashlib.md5(key_raw.encode()).hexdigest()}"
    resultado = _cache_get_safe(key)
    if resultado is not None:
        return resultado
    # Acquire per-key lock so only one thread queries Saint for the same key
    with _key_lock(key):
        resultado = _cache_get_safe(key)  # double-check after lock
        if resultado is None:
            resultado = _consultar_cartera_saint(fecha_hasta, fecha_desde)
            _cache_set_safe(key, resultado, CARTERA_CACHE_TTL)
    return resultado


def _mes_nombre(mes_num):
    nombres = {
        1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril",
        5: "Mayo", 6: "Junio", 7: "Julio", 8: "Agosto",
        9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre",
    }
    return nombres.get(mes_num, f"Mes {mes_num}")


def _consultar_bancos_dashboard(anio, mes_filtro=None, ciudad_filtro=None, vendedor_filtro=None):
    db = _db_bancos(anio)
    db_safe = _safe_db_name(db)
    where = ["YEAR(f.FechaE) = ?"]
    params = [anio]
    if mes_filtro:
        where.append("MONTH(f.FechaE) = ?")
        params.append(mes_filtro)
    if ciudad_filtro:
        where.append("ISNULL(cid.Descrip, 'Sin Identificar') = ?")
        params.append(ciudad_filtro)
    if vendedor_filtro:
        where.append("ISNULL(vd.Descrip, 'Sin Vendedor') = ?")
        params.append(vendedor_filtro)
    where_sql = " AND ".join(where)

    conn = _saint_connect(db)
    try:
        cursor = conn.cursor()

        sql_mes = """
        SELECT
            MONTH(f.FechaE) AS mes_num,
            SUM(CASE WHEN f.TipoFac = 'A' THEN ISNULL(f.MtoTotal, 0) ELSE 0 END) AS ventas_netas,
            SUM(
                CASE
                    WHEN ISNULL(f.MtoPagos, 0) > 0 THEN ISNULL(f.MtoPagos, 0)
                    WHEN (ISNULL(f.MtoTotal, 0) - ISNULL(f.SaldoAct, 0)) > 0 THEN (ISNULL(f.MtoTotal, 0) - ISNULL(f.SaldoAct, 0))
                    ELSE 0
                END
            ) AS recaudo
        FROM [{db}].dbo.SAFACT f
        LEFT JOIN [{db}].dbo.SACLIE cl ON f.CodClie = cl.CodClie
        LEFT JOIN [{db}].dbo.SACIUDAD cid ON cl.Ciudad = cid.Ciudad
        LEFT JOIN [{db}].dbo.SAVEND vd ON cl.CodVend = vd.CodVend
        WHERE {where_sql}
        GROUP BY MONTH(f.FechaE)
        ORDER BY MONTH(f.FechaE)
        """.format(db=db_safe, where_sql=where_sql)
        cursor.execute(sql_mes, params)
        ventas_por_mes = []
        for r in cursor.fetchall():
            ventas_por_mes.append(
                {
                    "mes": _mes_nombre(int(r.mes_num)),
                    "mes_num": int(r.mes_num),
                    "ventas_netas": float(r.ventas_netas or 0),
                    "recaudo": float(r.recaudo or 0),
                }
            )

        sql_ciudad = """
        SELECT
            ISNULL(cid.Descrip, 'Sin Identificar') AS ciudad,
            SUM(CASE WHEN f.TipoFac = 'A' THEN ISNULL(f.MtoTotal, 0) ELSE 0 END) AS ventas,
            SUM(
                CASE
                    WHEN ISNULL(f.MtoPagos, 0) > 0 THEN ISNULL(f.MtoPagos, 0)
                    WHEN (ISNULL(f.MtoTotal, 0) - ISNULL(f.SaldoAct, 0)) > 0 THEN (ISNULL(f.MtoTotal, 0) - ISNULL(f.SaldoAct, 0))
                    ELSE 0
                END
            ) AS recaudo
        FROM [{db}].dbo.SAFACT f
        LEFT JOIN [{db}].dbo.SACLIE cl ON f.CodClie = cl.CodClie
        LEFT JOIN [{db}].dbo.SACIUDAD cid ON cl.Ciudad = cid.Ciudad
        LEFT JOIN [{db}].dbo.SAVEND vd ON cl.CodVend = vd.CodVend
        WHERE {where_sql}
        GROUP BY ISNULL(cid.Descrip, 'Sin Identificar')
        ORDER BY ventas DESC
        """.format(db=db_safe, where_sql=where_sql)
        cursor.execute(sql_ciudad, params)
        ventas_por_ciudad = [
            {"ciudad": r.ciudad, "ventas": float(r.ventas or 0), "recaudo": float(r.recaudo or 0)}
            for r in cursor.fetchall()
        ]

        sql_ciudades = """
        SELECT DISTINCT ISNULL(cid.Descrip, 'Sin Identificar') AS ciudad
        FROM [{db}].dbo.SAFACT f
        LEFT JOIN [{db}].dbo.SACLIE cl ON f.CodClie = cl.CodClie
        LEFT JOIN [{db}].dbo.SACIUDAD cid ON cl.Ciudad = cid.Ciudad
        WHERE YEAR(f.FechaE) = ?
        ORDER BY ciudad
        """.format(db=db_safe)
        cursor.execute(sql_ciudades, [anio])
        ciudades = [r.ciudad for r in cursor.fetchall()]

        sql_vendedores = """
        SELECT DISTINCT ISNULL(vd.Descrip, 'Sin Vendedor') AS vendedor
        FROM [{db}].dbo.SAFACT f
        LEFT JOIN [{db}].dbo.SACLIE cl ON f.CodClie = cl.CodClie
        LEFT JOIN [{db}].dbo.SAVEND vd ON cl.CodVend = vd.CodVend
        WHERE YEAR(f.FechaE) = ?
        ORDER BY vendedor
        """.format(db=db_safe)
        cursor.execute(sql_vendedores, [anio])
        vendedores = [r.vendedor for r in cursor.fetchall()]

        sql_anios = """
        SELECT DISTINCT YEAR(FechaE) AS anio
        FROM [{db}].dbo.SAFACT
        WHERE FechaE IS NOT NULL
        ORDER BY anio DESC
        """.format(db=db_safe)
        cursor.execute(sql_anios)
        anios = [int(r.anio) for r in cursor.fetchall() if r.anio]
        if not anios:
            anios = [anio]

        total_ventas = sum(x["ventas_netas"] for x in ventas_por_mes)
        total_recaudo = sum(x["recaudo"] for x in ventas_por_mes)
        porcentaje = round((total_recaudo / total_ventas) * 100, 2) if total_ventas > 0 else 0

        return {
            "año": int(anio),
            "filtros_aplicados": {
                "mes": str(mes_filtro) if mes_filtro else None,
                "ciudad": ciudad_filtro or None,
                "vendedor": vendedor_filtro or None,
            },
            "kpis": {
                "ventas_netas": round(total_ventas, 2),
                "ventas_netas_fmt": _monto_corto(total_ventas),
                "recaudo": round(total_recaudo, 2),
                "recaudo_fmt": _monto_corto(total_recaudo),
                "porcentaje_recaudo": porcentaje,
            },
            "ventas_por_mes": ventas_por_mes,
            "ventas_por_ciudad": ventas_por_ciudad,
            "opciones_filtros": {
                "ciudades": ciudades,
                "meses": [{"value": i, "label": _mes_nombre(i)} for i in range(1, 13)],
                "vendedores": vendedores,
                "años": anios,
            },
            "fuente_db": db,
            "ultima_actualizacion": timezone.now().isoformat(),
        }
    finally:
        conn.close()


def _bancos_cacheada(anio, mes_filtro=None, ciudad_filtro=None, vendedor_filtro=None):
    key_raw = f"{anio}|{mes_filtro or ''}|{ciudad_filtro or ''}|{vendedor_filtro or ''}"
    key = f"bancos:dashboard:{hashlib.md5(key_raw.encode()).hexdigest()}"
    cached = _cache_get_safe(key)
    if cached is not None:
        return cached
    with _key_lock(key):
        cached = _cache_get_safe(key)  # double-check after lock
        if cached is None:
            cached = _consultar_bancos_dashboard(anio, mes_filtro, ciudad_filtro, vendedor_filtro)
            _cache_set_safe(key, cached, BANCOS_CACHE_TTL)
    return cached


class DashboardResumenView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        # Fecha de corte configurable — default: hoy
        fecha_param = request.query_params.get("fecha")
        fecha_cartera = _to_date(fecha_param, timezone.localdate())

        # ── Bancos (último snapshot disponible, no depende de fecha_cartera) ──
        fecha_corte_bancos = (
            SnapBancos.objects.order_by("-fecha_corte")
            .values_list("fecha_corte", flat=True)
            .first()
        )
        bancos_data = {}
        if fecha_corte_bancos:
            agregados = SnapBancos.objects.filter(fecha_corte=fecha_corte_bancos).aggregate(
                total_ingresos=Sum("total_ingresos"),
                total_identificados=Sum("identificados"),
                total_no_identificados=Sum("no_identificados"),
                total_transacciones=Sum("cant_transacciones"),
                bancos_con_diferencia=Count("id", filter=Q(flag_cuadre=True)),
            )
            total_ingresos = agregados.get("total_ingresos") or Decimal("0")
            total_identificados = agregados.get("total_identificados") or Decimal("0")
            total_no_identificados = agregados.get("total_no_identificados") or Decimal("0")
            bancos_data = {
                "fecha_corte": fecha_corte_bancos,
                "total_ingresos": float(total_ingresos),
                "total_identificados": float(total_identificados),
                "total_no_identificados": float(total_no_identificados),
                "total_transacciones": agregados.get("total_transacciones") or 0,
                "bancos_con_diferencia": agregados.get("bancos_con_diferencia") or 0,
                "ingresos_fmt": _monto_corto(total_ingresos),
                "identificados_fmt": _monto_corto(total_identificados),
                "no_identificados_fmt": _monto_corto(total_no_identificados),
            }

        # ── Cartera desde Saint con fecha de corte ──
        cartera_data = {}
        try:
            cartera = _cartera_cacheada(fecha_cartera, date(2000, 1, 1))
            if cartera:
                def _f(key, row): return float(row.get(key) or 0)

                total_cartera = sum(_f("total_deuda", c) for c in cartera)
                vigente       = sum(_f("vigente", c) for c in cartera)
                d_1_30        = sum(_f("dias_1_30", c) for c in cartera)
                d_31_60       = sum(_f("dias_31_60", c) for c in cartera)
                d_61_90       = sum(_f("dias_61_90", c) for c in cartera)
                d_91_180      = sum(_f("dias_91_180", c) for c in cartera)
                d_mas_180     = sum(_f("mas_180_dias", c) for c in cartera)

                total_vencida = d_1_30 + d_31_60 + d_61_90 + d_91_180 + d_mas_180
                mora_90       = d_91_180 + d_mas_180

                clientes_criticos = [
                    c for c in cartera
                    if _f("dias_91_180", c) + _f("mas_180_dias", c) > 0
                ]
                top_criticos = sorted(
                    clientes_criticos,
                    key=lambda x: _f("dias_91_180", x) + _f("mas_180_dias", x),
                    reverse=True,
                )[:8]

                pct_vencida = round((total_vencida / total_cartera) * 100, 1) if total_cartera else 0
                pct_mora_90 = round((mora_90 / total_cartera) * 100, 1) if total_cartera else 0

                cartera_data = {
                    "fecha_corte": str(fecha_cartera),
                    # Totales
                    "total_cartera": round(total_cartera, 2),
                    "total_cartera_fmt": _monto_corto(total_cartera),
                    "total_vencida": round(total_vencida, 2),
                    "total_vencida_fmt": _monto_corto(total_vencida),
                    "mora_90": round(mora_90, 2),
                    "mora_90_fmt": _monto_corto(mora_90),
                    "pct_vencida": pct_vencida,
                    "pct_mora_90": pct_mora_90,
                    # Legado (compatibilidad)
                    "frescas": round(vigente + d_1_30, 2),
                    "atencion": round(d_31_60, 2),
                    "riesgo": round(d_61_90 + d_91_180 + d_mas_180, 2),
                    "frescas_fmt": _monto_corto(vigente + d_1_30),
                    "atencion_fmt": _monto_corto(d_31_60),
                    "riesgo_fmt": _monto_corto(d_61_90 + d_91_180 + d_mas_180),
                    # Conteos
                    "clientes_count": len(cartera),
                    "clientes_criticos_count": len(clientes_criticos),
                    # Distribución por tramo
                    "distribucion": [
                        {"tramo": "Vigente",   "monto": round(vigente, 2)},
                        {"tramo": "1-30 d",    "monto": round(d_1_30, 2)},
                        {"tramo": "31-60 d",   "monto": round(d_31_60, 2)},
                        {"tramo": "61-90 d",   "monto": round(d_61_90, 2)},
                        {"tramo": "91-180 d",  "monto": round(d_91_180, 2)},
                        {"tramo": "+180 d",    "monto": round(d_mas_180, 2)},
                    ],
                    # Top críticos (mora >90 días)
                    "top_criticos": [
                        {
                            "nombre": c.get("cliente_nombre", ""),
                            "ciudad": c.get("ciudad", ""),
                            "vendedor": c.get("vendedor", ""),
                            "deuda": round(_f("total_deuda", c), 2),
                            "mora_90": round(_f("dias_91_180", c) + _f("mas_180_dias", c), 2),
                            "mora_90_fmt": _monto_corto(_f("dias_91_180", c) + _f("mas_180_dias", c)),
                        }
                        for c in top_criticos
                    ],
                }
        except Exception as exc:
            logger.warning(f"No se pudo cargar cartera en DashboardResumen: {exc}")

        # ── Saint DB connectivity (cached 30 s to avoid blocking the dashboard) ──
        saint_ping_key = "saint:ping:30s"
        saint_ok = _cache_get_safe(saint_ping_key)
        if saint_ok is None:
            try:
                _conn = _saint_connect()
                _conn.close()
                saint_ok = True
            except Exception:
                saint_ok = False
            _cache_set_safe(saint_ping_key, saint_ok, 30)

        # ── Pipelines ──
        pipelines = [
            {
                "nombre": "Saint SQL Server",
                "estado": "ok" if saint_ok else "error",
                "nivel": "ok" if saint_ok else "error",
                "ultima_ejecucion": None,
            }
        ]
        for nombre, palabras in [("ETL Bancos", ["bancos"]), ("ETL Cartera", ["cartera"])]:
            q = Q()
            for p in palabras:
                q |= Q(pipeline_nombre__icontains=p)
            meta = MetaSincronizacion.objects.filter(q).order_by("-ultima_ejecucion_ok").first()
            if meta:
                estado = (meta.estado or "").lower()
                pipelines.append({
                    "nombre": nombre,
                    "estado": estado or "sin dato",
                    "nivel": "ok" if estado == "ok" else "error" if estado == "error" else "warn",
                    "ultima_ejecucion": meta.ultima_ejecucion_ok,
                })
            else:
                pipelines.append({
                    "nombre": nombre,
                    "estado": "sin dato",
                    "nivel": "warn",
                    "ultima_ejecucion": None,
                })

        # ── Alertas ejecutivas ──
        alertas = []
        if bancos_data.get("bancos_con_diferencia", 0) > 0:
            alertas.append({
                "titulo": "Diferencia de cuadre",
                "nivel": "error",
                "descripcion": f"{bancos_data['bancos_con_diferencia']} bancos con diferencia bancaria",
            })
        if bancos_data.get("total_no_identificados", 0) > 0:
            alertas.append({
                "titulo": "Ingresos sin identificar",
                "nivel": "warn",
                "descripcion": f"{bancos_data.get('no_identificados_fmt', '')} pendientes de identificar",
            })
        mora_90_val = cartera_data.get("mora_90", 0)
        if mora_90_val > 0:
            n_criticos = cartera_data.get("clientes_criticos_count", 0)
            alertas.append({
                "titulo": "Mora crítica +90 días",
                "nivel": "error" if cartera_data.get("pct_mora_90", 0) > 20 else "warn",
                "descripcion": (
                    f"{_monto_corto(mora_90_val)} en mora crítica · "
                    f"{n_criticos} cliente{'s' if n_criticos != 1 else ''}"
                ),
            })
        if not alertas:
            alertas.append({
                "titulo": "Sistema normal",
                "nivel": "ok",
                "descripcion": "Todos los indicadores en rango esperado",
            })

        response = Response({
            "bancos": bancos_data,
            "cartera": cartera_data,
            "pipelines": pipelines,
            "alertas": alertas[:4],
            "fecha_consulta": str(fecha_cartera),
        })
        response["Cache-Control"] = "private, max-age=60"
        return response


class BancosListView(ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = SnapBancosSerializer

    def get_queryset(self):
        qs = SnapBancos.objects.order_by("-fecha_corte", "banco")
        fecha = self.request.query_params.get("fecha")
        if fecha:
            qs = qs.filter(fecha_corte=fecha)
        else:
            ultima = SnapBancos.objects.order_by("-fecha_corte").values_list("fecha_corte", flat=True).first()
            if ultima:
                qs = qs.filter(fecha_corte=ultima)
        return qs


class CarteraListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        fecha = request.query_params.get("fecha")
        fecha_desde = request.query_params.get("fecha_desde")
        fecha_hasta = request.query_params.get("fecha_hasta")
        try:
            fh = _to_date(fecha or fecha_hasta, timezone.localdate())
            fd = _to_date(fecha_desde, date(2000, 1, 1))
            data = _cartera_cacheada(fh, fd)
            resp = Response(data)
            resp["Cache-Control"] = "private, max-age=60"
            return resp
        except Exception as e:
            logger.error(f"Error consultando cartera directa Saint: {str(e)}")
            return Response({"error": "Saint no disponible", "message": str(e)}, status=503)


class LogEnvioListView(ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = LogEnvioSerializer

    def get_queryset(self):
        return LogEnvio.objects.order_by("-created_at")[:50]


class CarteraFacturasView(APIView):
    """
    GET /api/cartera/facturas/?cliente_nit=XXX
    Retorna facturas de un cliente desde SQL Server en tiempo real
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        cliente_nit = request.query_params.get('cliente_nit')
        if not cliente_nit:
            return Response({'error': 'cliente_nit es requerido'}, status=400)

        try:
            fecha_hasta = _to_date(
                request.query_params.get("fecha_hasta") or request.query_params.get("fecha"),
                date.today(),
            )
            fecha_desde = _to_date(
                request.query_params.get("fecha_desde"),
                date(2000, 1, 1),
            )
            db = _db_cartera(fecha_hasta)
            db_safe = _safe_db_name(db)
            doc_col = _safe_ident(_doc_column_saacxc(db))
            conn = _saint_connect(db)
            cursor = conn.cursor()

            sql = """
            SELECT
                TR.{doc_col} AS num_doc,
                CONVERT(varchar, TR.FechaE, 23) AS fecha_emision,
                CONVERT(varchar, TR.FechaV, 23) AS fecha_vencimiento,
                DATEDIFF(day, TR.FechaV, ?)     AS dias_vencida,
                TR.Saldo   AS saldo
            FROM [{db}].dbo.SAACXC TR
            JOIN [{db}].dbo.SACLIE CL ON TR.CodClie = CL.CodClie
            WHERE CL.ID3 = ?
              AND TR.FechaE <= ?
              AND TR.FechaE >= ?
              AND TR.Saldo > 0
              AND SUBSTRING(TR.TipoCxc,1,1) IN ('1','2','6','7')
            ORDER BY TR.FechaV ASC
            """.format(db=db_safe, doc_col=doc_col)

            cursor.execute(sql, (fecha_hasta, cliente_nit, fecha_hasta, fecha_desde))

            facturas = []
            for row in cursor.fetchall():
                facturas.append({
                    'num_doc': row.num_doc,
                    'fecha_emision': row.fecha_emision,
                    'fecha_vencimiento': row.fecha_vencimiento,
                    'dias_vencida': row.dias_vencida,
                    'saldo': float(row.saldo)
                })

            conn.close()

            return Response({
                'cliente_nit': cliente_nit,
                'facturas': facturas,
                'total': len(facturas)
            })

        except Exception as e:
            logger.error(f"Error consultando facturas: {str(e)}")
            return Response({'error': "Saint no disponible", "message": str(e)}, status=503)


class CarteraCiudadesView(APIView):
    """
    GET /api/cartera/ciudades/
    Retorna agregación por ciudad con clientes
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        fecha = request.query_params.get('fecha')
        fecha_desde = request.query_params.get('fecha_desde')
        fecha_hasta = request.query_params.get('fecha_hasta')
        try:
            fh = _to_date(fecha or fecha_hasta, timezone.localdate())
            fd = _to_date(fecha_desde, date(2000, 1, 1))
            cartera = _cartera_cacheada(fh, fd)

            by_city = defaultdict(list)
            for c in cartera:
                by_city[c.get("ciudad") or "Sin Ciudad"].append(c)

            total_general = sum(float(c.get("total_deuda") or 0) for c in cartera)
            result = []
            for ciudad, clientes in sorted(
                by_city.items(),
                key=lambda kv: sum(float(x.get("total_deuda") or 0) for x in kv[1]),
                reverse=True,
            ):
                total_deuda = sum(float(x.get("total_deuda") or 0) for x in clientes)
                vigente = sum(float(x.get("vigente") or 0) for x in clientes)
                d1 = sum(float(x.get("dias_1_30") or 0) for x in clientes)
                d31 = sum(float(x.get("dias_31_60") or 0) for x in clientes)
                d61 = sum(float(x.get("dias_61_90") or 0) for x in clientes)
                d91 = sum(float(x.get("dias_91_180") or 0) for x in clientes)
                d180 = sum(float(x.get("mas_180_dias") or 0) for x in clientes)
                total_vencida = d1 + d31 + d61 + d91 + d180
                clientes_out = [
                    {
                        "cliente_nit": x.get("cliente_nit"),
                        "cliente_nombre": x.get("cliente_nombre"),
                        "total_deuda": float(x.get("total_deuda") or 0),
                        "vigente": float(x.get("vigente") or 0),
                        "dias_91_180": float(x.get("dias_91_180") or 0),
                        "mas_180_dias": float(x.get("mas_180_dias") or 0),
                        "dias_mora_max": int(x.get("dias_mora_max") or 0),
                    }
                    for x in sorted(clientes, key=lambda r: float(r.get("total_deuda") or 0), reverse=True)
                ]
                result.append(
                    {
                        "ciudad": ciudad,
                        "clientes_count": len(clientes),
                        "total_deuda": total_deuda,
                        "vigente": vigente,
                        "dias_1_30": d1,
                        "dias_31_60": d31,
                        "dias_61_90": d61,
                        "dias_91_mas": d91 + d180,
                        "total_vencida": total_vencida,
                        "porcentaje": round((total_deuda / total_general * 100), 2) if total_general > 0 else 0,
                        "clientes": clientes_out,
                    }
                )

            resp = Response({"fecha_corte": fh, "ciudades": result, "total_general": total_general})
            resp["Cache-Control"] = "private, max-age=60"
            return resp
        except Exception as e:
            logger.error(f"Error consultando cartera por ciudad (Saint): {str(e)}")
            return Response({"error": "Saint no disponible", "message": str(e)}, status=503)


class CarteraProximosVencimientosView(APIView):
    """
    GET /api/cartera/proximos-vencimientos/
    Retorna facturas que vencen en los próximos 20 días
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            db = _db_cartera(date.today())
            db_safe = _safe_db_name(db)
            doc_col = _safe_ident(_doc_column_saacxc(db))
            conn = _saint_connect(db)
            cursor = conn.cursor()

            fecha_hasta = date.today()

            sql = """
            SELECT TOP 50
                CL.Descrip  AS cliente,
                CL.ID3      AS cliente_nit,
                TR.{doc_col} AS num_doc,
                CONVERT(varchar, TR.FechaV, 23)   AS fecha_vencimiento,
                TR.Saldo    AS saldo,
                DATEDIFF(day, ?, TR.FechaV)       AS dias_para_vencer,
                ISNULL(VD.Descrip, 'Sin Vendedor') AS vendedor
            FROM [{db}].dbo.SAACXC TR
            JOIN  [{db}].dbo.SACLIE CL ON TR.CodClie  = CL.CodClie
            LEFT JOIN [{db}].dbo.SAVEND VD ON CL.CodVend = VD.CodVend
            WHERE TR.Saldo > 0
              AND TR.FechaV > ?
              AND TR.FechaV <= DATEADD(day, 20, ?)
              AND SUBSTRING(TR.TipoCxc,1,1) IN ('1','2','6','7')
            ORDER BY TR.FechaV ASC
            """.format(db=db_safe, doc_col=doc_col)

            cursor.execute(sql, (fecha_hasta, fecha_hasta, fecha_hasta))

            proximos = []
            for row in cursor.fetchall():
                proximos.append({
                    'cliente': row.cliente,
                    'cliente_nit': row.cliente_nit,
                    'num_doc': row.num_doc,
                    'fecha_vencimiento': row.fecha_vencimiento,
                    'saldo': float(row.saldo),
                    'dias_para_vencer': row.dias_para_vencer,
                    'vendedor': row.vendedor
                })

            conn.close()

            return Response({
                'fecha_consulta': fecha_hasta,
                'proximos_vencimientos': proximos,
                'total': len(proximos)
            })

        except Exception as e:
            logger.error(f"Error consultando próximos vencimientos: {str(e)}")
            return Response({'error': "Saint no disponible", "message": str(e)}, status=503)


class CarteraAnalisisIAView(APIView):
    """
    POST /api/cartera/analisis-ia/
    Genera análisis IA con Claude Opus sobre el estado de la cartera
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        import os
        from datetime import date
        import time
        
        # Verificar API key
        api_key = os.getenv('ANTHROPIC_API_KEY')
        if not api_key:
            return Response({
                'error': 'ANTHROPIC_API_KEY no configurada',
                'message': 'Configure la variable de entorno ANTHROPIC_API_KEY en .env'
            }, status=400)
        
        try:
            from anthropic import Anthropic
        except ImportError:
            return Response({
                'error': 'Librería anthropic no instalada',
                'message': 'Ejecute: pip install anthropic'
            }, status=500)
        
        # Obtener datos de cartera directos Saint (cacheados)
        fecha_corte = timezone.localdate()
        cartera_full = _cartera_cacheada(fecha_corte, date(2000, 1, 1))
        if not cartera_full:
            return Response({'error': 'No hay datos de cartera para analizar'}, status=404)
        cartera_data = cartera_full[:20]
        total_val = sum(float(c.get("total_deuda") or 0) for c in cartera_full)
        vencida_val = sum(
            float(c.get("dias_1_30") or 0) + float(c.get("dias_31_60") or 0) +
            float(c.get("dias_61_90") or 0) + float(c.get("dias_91_180") or 0) +
            float(c.get("mas_180_dias") or 0)
            for c in cartera_full
        )
        vigente_val = sum(float(c.get("vigente") or 0) for c in cartera_full)
        criticos = sum(1 for c in cartera_full if float(c.get("total_deuda") or 0) > 20_000_000)

        # Construir prompt
        pct_vencida = (vencida_val / total_val * 100) if total_val > 0 else 0

        prompt = f"""Eres un analista financiero experto. Analiza el siguiente estado de cartera de Grupo RP (empresa de implantes ortopédicos y osteosíntesis) al {fecha_corte}:

**Estadísticas Generales:**
- Cartera total: ${total_val:,.2f}
- Cartera vencida: ${vencida_val:,.2f} ({pct_vencida:.1f}%)
- Cartera vigente: ${vigente_val:,.2f}
- Clientes con deuda >$20M: {criticos}

**Top 20 Deudores:**
"""
        for c in cartera_data:
            total_cliente = float(c.get("total_deuda") or 0)
            vencida_cliente = (
                float(c.get("dias_1_30") or 0) + float(c.get("dias_31_60") or 0) +
                float(c.get("dias_61_90") or 0) + float(c.get("dias_91_180") or 0) +
                float(c.get("mas_180_dias") or 0)
            )
            prompt += f"\n- {c.get('cliente_nombre')} ({c.get('ciudad')}): ${total_cliente:,.2f} - Vencida: ${vencida_cliente:,.2f}"
        
        prompt += """

Genera un análisis ejecutivo en HTML con:
1. **Diagnóstico**: Estado actual de la cartera (2-3 párrafos)
2. **Clientes Prioritarios**: Top 5 clientes para gestión inmediata de cobro con justificación
3. **Riesgos Identificados**: 3-4 riesgos principales
4. **Plan de Acción**: 3 acciones concretas para ejecutar en las próximas 2 semanas

Usa formato HTML limpio con <h3>, <p>, <ul>, <li>. Usa colores: #c0392b (crítico), #e67e22 (alerta), #27ae60 (positivo)."""
        
        try:
            client = Anthropic(api_key=api_key)
            start_time = time.time()
            
            message = client.messages.create(
                model="claude-opus-4-6",
                max_tokens=2000,
                thinking={"type": "adaptive"},
                messages=[{"role": "user", "content": prompt}]
            )
            
            tiempo_generacion = time.time() - start_time
            
            # Extraer contenido (omitir thinking blocks)
            contenido_html = ""
            for block in message.content:
                if block.type == "text":
                    contenido_html += block.text
            
            # Guardar análisis
            analisis = AnalisisCarteraIA.objects.create(
                fecha_corte=fecha_corte,
                contenido_html=contenido_html,
                prompt_usado=prompt,
                modelo="claude-opus-4",
                tokens_usados=message.usage.input_tokens + message.usage.output_tokens,
                tiempo_generacion=tiempo_generacion
            )
            
            return Response({
                'success': True,
                'fecha_corte': fecha_corte,
                'contenido_html': contenido_html,
                'tokens_usados': analisis.tokens_usados,
                'tiempo_generacion': round(tiempo_generacion, 2)
            })
            
        except Exception as e:
            logger.error(f"Error generando análisis IA: {str(e)}")
            return Response({
                'error': f'Error al generar análisis: {str(e)}'
            }, status=500)
    
    def get(self, request):
        """
        GET para obtener último análisis generado
        """
        fecha = request.query_params.get('fecha')

        if fecha:
            from datetime import datetime
            fecha_corte = datetime.strptime(fecha, '%Y-%m-%d').date()
            analisis = AnalisisCarteraIA.objects.filter(fecha_corte=fecha_corte).first()
        else:
            analisis = AnalisisCarteraIA.objects.first()

        if not analisis:
            return Response({'error': 'No hay análisis disponible'}, status=404)

        return Response({
            'fecha_corte': analisis.fecha_corte,
            'contenido_html': analisis.contenido_html,
            'modelo': analisis.modelo,
            'tokens_usados': analisis.tokens_usados,
            'tiempo_generacion': analisis.tiempo_generacion,
            'generado_at': analisis.generado_at
        })


class CarteraComercialView(APIView):
    """
    GET /api/cartera/comerciales/
    Retorna cartera agrupada por vendedor/comercial con detalle de clientes
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        fecha = request.query_params.get('fecha')
        fecha_desde = request.query_params.get('fecha_desde')
        fecha_hasta = request.query_params.get('fecha_hasta')
        try:
            fh = _to_date(fecha or fecha_hasta, timezone.localdate())
            fd = _to_date(fecha_desde, date(2000, 1, 1))
            cartera = _cartera_cacheada(fh, fd)

            by_vendor = defaultdict(list)
            for c in cartera:
                by_vendor[c.get("vendedor") or "Sin Comercial"].append(c)

            total_general = sum(float(c.get("total_deuda") or 0) for c in cartera)
            result = []
            for vendedor, clientes in sorted(
                by_vendor.items(),
                key=lambda kv: sum(float(x.get("total_deuda") or 0) for x in kv[1]),
                reverse=True,
            ):
                total_deuda = sum(float(x.get("total_deuda") or 0) for x in clientes)
                vigente = sum(float(x.get("vigente") or 0) for x in clientes)
                d1 = sum(float(x.get("dias_1_30") or 0) for x in clientes)
                d31 = sum(float(x.get("dias_31_60") or 0) for x in clientes)
                d61 = sum(float(x.get("dias_61_90") or 0) for x in clientes)
                d91 = sum(float(x.get("dias_91_180") or 0) for x in clientes)
                d180 = sum(float(x.get("mas_180_dias") or 0) for x in clientes)
                total_vencida = d1 + d31 + d61 + d91 + d180
                clientes_out = [
                    {
                        "cliente_nit": x.get("cliente_nit"),
                        "cliente_nombre": x.get("cliente_nombre"),
                        "total_deuda": float(x.get("total_deuda") or 0),
                        "vigente": float(x.get("vigente") or 0),
                        "dias_91_180": float(x.get("dias_91_180") or 0),
                        "mas_180_dias": float(x.get("mas_180_dias") or 0),
                        "dias_mora_max": int(x.get("dias_mora_max") or 0),
                        "ciudad": x.get("ciudad") or "",
                    }
                    for x in sorted(clientes, key=lambda r: float(r.get("total_deuda") or 0), reverse=True)
                ]
                result.append(
                    {
                        "vendedor": vendedor,
                        "clientes_count": len(clientes),
                        "total_deuda": total_deuda,
                        "vigente": vigente,
                        "dias_1_30": d1,
                        "dias_31_60": d31,
                        "dias_61_90": d61,
                        "dias_91_mas": d91 + d180,
                        "total_vencida": total_vencida,
                        "porcentaje": round((total_deuda / total_general * 100), 2) if total_general > 0 else 0,
                        "clientes": clientes_out,
                    }
                )

            resp = Response({"fecha_corte": fh, "comerciales": result, "total_general": total_general})
            resp["Cache-Control"] = "private, max-age=60"
            return resp
        except Exception as e:
            logger.error(f"Error consultando cartera por comercial (Saint): {str(e)}")
            return Response({"error": "Saint no disponible", "message": str(e)}, status=503)


class DashboardBancosView(APIView):
    """Dashboard de bancos directo a SQL Server (EnterpriseAdmin_RP)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        año = int(request.query_params.get("año") or request.query_params.get("anio") or datetime.now().year)
        mes = request.query_params.get("mes")
        ciudad_filtro = (request.query_params.get("ciudad") or "").strip()
        vendedor_filtro = (request.query_params.get("vendedor") or "").strip()
        mes_filtro = int(mes) if str(mes).isdigit() else None
        try:
            resp = Response(_bancos_cacheada(año, mes_filtro, ciudad_filtro, vendedor_filtro))
            resp["Cache-Control"] = "private, max-age=60"
            return resp
        except Exception as e:
            logger.error(f"Error consultando dashboard bancos en Saint: {str(e)}")
            return Response({"error": "Saint no disponible", "message": str(e)}, status=503)
