import logging
import os
import hashlib
from decouple import config as _env
import time
import threading
import copy
import unicodedata
import re
from decimal import Decimal
from datetime import datetime, date, timedelta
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

from apps.reporteria.models import (
    LogEnvio, MetaSincronizacion, SnapAsesor, SnapBancos, SnapCartera, SnapCarteraLinea,
    SnapFactura, SnapSaldoFavor, SnapTesoreria,
    AnalisisCarteraIA, DestinatarioReporte, GrupoEmpresarial, MiembroGrupoEmpresarial,
)
from .serializers import LogEnvioSerializer, MetaSincronizacionSerializer, SnapBancosSerializer

logger = logging.getLogger(__name__)


_DEMO_TRUE_VALUES = {"1", "true", "yes", "on", "si", "sí"}
_CARTERA_MONTO_KEYS = {
    "vigente", "dias_1_30", "dias_31_60", "dias_61_90", "dias_91_180", "mas_180_dias",
    "total_deuda", "dias_91_mas", "total_vencida", "mora_90", "saldo",
}
_TESORERIA_MONTO_KEYS = {
    "cxp_total", "pagos_7_dias", "pagos_30_dias", "ingresos_periodo", "egresos_periodo",
    "flujo_neto_periodo", "saldo", "ingresos", "egresos", "flujo_neto",
}


def _demo_mode_enabled() -> bool:
    return bool(getattr(settings, "DEMO_MODE", False))


def _mask_index(seed: str, modulo: int = 900) -> int:
    h = hashlib.md5(seed.encode()).hexdigest()
    return (int(h[:8], 16) % modulo) + 1


def _mask_money(value, seed: str):
    try:
        n = float(value or 0)
    except (TypeError, ValueError):
        return value
    sign = -1 if n < 0 else 1
    idx = _mask_index(f"money:{seed}:{abs(n):.2f}", modulo=9500)
    masked = sign * (100_000 + idx * 1_000)
    return round(masked, 2)


def _mask_cliente_nombre(cliente_nit: str, fallback: str = "") -> str:
    idx = _mask_index(f"cliente:{cliente_nit or fallback}")
    return f"Cliente {idx:03d}"


def _mask_nit(cliente_nit: str) -> str:
    idx = _mask_index(f"nit:{cliente_nit or ''}", modulo=9999)
    return f"NIT-{idx:04d}"


def _mask_proveedor_nombre(nombre: str, tipo: str = "") -> str:
    idx = _mask_index(f"proveedor:{nombre or ''}:{tipo or ''}")
    if (tipo or "").strip().lower() == "bancario":
        return f"Entidad Bancaria {idx:03d}"
    return f"EPS Anonimizada {idx:03d}"


def _aplicar_demo_mask_cartera_items(items):
    if not _demo_mode_enabled():
        return items
    masked = copy.deepcopy(items)
    for r in masked:
        nit_real = str(r.get("cliente_nit") or "")
        nombre_real = str(r.get("cliente_nombre") or "")
        r["cliente_nit"] = _mask_nit(nit_real)
        r["cliente_nombre"] = _mask_cliente_nombre(nit_real, nombre_real)
        for key in _CARTERA_MONTO_KEYS:
            if key in r:
                r[key] = _mask_money(r.get(key), f"{nit_real}:{key}")
        lineas = r.get("lineas")
        if isinstance(lineas, list):
            for ln in lineas:
                for key in _CARTERA_MONTO_KEYS:
                    if key in ln:
                        ln[key] = _mask_money(ln.get(key), f"{nit_real}:linea:{ln.get('cod_vend', '')}:{key}")
    return masked


def _aplicar_demo_mask_proximos_vencimientos(payload):
    if not _demo_mode_enabled():
        return payload
    masked = copy.deepcopy(payload)
    proximos = masked.get("proximos_vencimientos", [])
    for row in proximos:
        nit_real = str(row.get("cliente_nit") or "")
        row["cliente_nit"] = _mask_nit(nit_real)
        row["cliente"] = _mask_cliente_nombre(nit_real, str(row.get("cliente") or ""))
        row["saldo"] = _mask_money(row.get("saldo"), f"{nit_real}:saldo:venc")
        if row.get("num_doc"):
            row["num_doc"] = f"DOC-{_mask_index(str(row.get('num_doc')), modulo=999999):06d}"
    return masked


def _aplicar_demo_mask_tesoreria(payload):
    if not _demo_mode_enabled():
        return payload
    masked = copy.deepcopy(payload)
    proximos = masked.get("proximos_pagos", [])
    for p in proximos:
        prov_real = str(p.get("proveedor") or "")
        tipo = str(p.get("tipo_proveedor") or "")
        p["proveedor"] = _mask_proveedor_nombre(prov_real, tipo)
        if p.get("documento"):
            p["documento"] = f"CXP-{_mask_index(str(p.get('documento')), modulo=999999):06d}"
        p["saldo"] = _mask_money(p.get("saldo"), f"{prov_real}:saldo")

    cxp_edad = masked.get("cxp_por_edad", [])
    for item in cxp_edad:
        item["saldo"] = _mask_money(item.get("saldo"), f"cxp_edad:{item.get('tramo')}")

    ingresos = masked.get("ingresos_bancarios", [])
    for item in ingresos:
        item["ingresos"] = _mask_money(item.get("ingresos"), f"ingreso:{item.get('mes_num')}")

    flujo = masked.get("flujo", [])
    for item in flujo:
        item["ingresos"] = _mask_money(item.get("ingresos"), f"flujo:i:{item.get('mes_num')}")
        item["egresos"] = _mask_money(item.get("egresos"), f"flujo:e:{item.get('mes_num')}")
        item["flujo_neto"] = round(float(item.get("ingresos") or 0) - float(item.get("egresos") or 0), 2)

    pagos_7 = sum(float(x.get("saldo") or 0) for x in proximos if 0 <= int(x.get("dias_para_vencer") or 0) <= 7)
    pagos_30 = sum(float(x.get("saldo") or 0) for x in proximos if 0 <= int(x.get("dias_para_vencer") or 0) <= 30)
    cxp_total = sum(float(x.get("saldo") or 0) for x in cxp_edad)
    ingresos_total = sum(float(x.get("ingresos") or 0) for x in ingresos)
    egresos_total = sum(float(x.get("egresos") or 0) for x in flujo)
    flujo_neto = ingresos_total - egresos_total

    kpis = masked.get("kpis", {})
    kpis["cxp_total"] = round(cxp_total, 2)
    kpis["pagos_7_dias"] = round(pagos_7, 2)
    kpis["pagos_30_dias"] = round(pagos_30, 2)
    kpis["ingresos_periodo"] = round(ingresos_total, 2)
    kpis["egresos_periodo"] = round(egresos_total, 2)
    kpis["flujo_neto_periodo"] = round(flujo_neto, 2)
    for key in _TESORERIA_MONTO_KEYS:
        if key in kpis:
            kpis[f"{key}_fmt"] = _monto_corto(kpis[key])
    masked["kpis"] = kpis
    return masked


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
TESORERIA_CACHE_TTL = 300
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
    candidatas_env = _env("SAINT_CARTERA_DB_CANDIDATES", default="")
    candidatas = [x.strip() for x in candidatas_env.split(",") if x.strip()]
    if not candidatas:
        candidatas = ["EnterpriseAdmin_RP", "Cierremes"]
    probe_sql = "SELECT COUNT(1) FROM [{db}].dbo.SAACXC WHERE Saldo > 0 AND FechaE <= ?"
    return _descubrir_db("SAACXC", candidatas, probe_sql=probe_sql, probe_params=[fecha_hasta])


def _db_bancos(anio):
    candidatas_env = _env("SAINT_BANKS_DB_CANDIDATES", default="")
    candidatas = [x.strip() for x in candidatas_env.split(",") if x.strip()]
    if not candidatas:
        candidatas = ["EnterpriseAdmin_RP", "Cierremes"]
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


def _mapa_ciudad_departamento_db(db_name: str) -> dict[str, str]:
    cache_key = f"saint:city-dept-map:{db_name}"
    cached = _cache_get_safe(cache_key)
    if cached is not None:
        return cached

    db_safe = _safe_db_name(db_name)
    conn = _saint_connect(db_name)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name FROM [{db}].sys.columns WHERE object_id = OBJECT_ID('dbo.SACIUDAD')".format(db=db_safe)
        )
        ciudad_cols = {str(r[0]) for r in cursor.fetchall()}
        if "Descrip" not in ciudad_cols:
            _cache_set_safe(cache_key, {}, 1800)
            return {}

        mapa: dict[str, str] = {}

        # Caso 1: departamento explícito en SACIUDAD
        for col in ("Departamento", "Depto", "Dpto", "Region", "Provincia"):
            if col not in ciudad_cols:
                continue
            sql = """
            SELECT ISNULL(LTRIM(RTRIM(Descrip)), '') AS ciudad, ISNULL(LTRIM(RTRIM({col})), '') AS depto
            FROM [{db}].dbo.SACIUDAD
            """.format(db=db_safe, col=_safe_ident(col))
            cursor.execute(sql)
            for r in cursor.fetchall():
                c_norm = _normalizar_ciudad(r.ciudad)
                d = (r.depto or "").strip()
                if c_norm and d:
                    mapa[c_norm] = d
            if mapa:
                _cache_set_safe(cache_key, mapa, 1800)
                return mapa

        # Caso 2: SACIUDAD.Estado -> SAESTADO
        if "Estado" in ciudad_cols and _db_exists_with_table(cursor, db_name, "SAESTADO"):
            cursor.execute(
                "SELECT name FROM [{db}].sys.columns WHERE object_id = OBJECT_ID('dbo.SAESTADO')".format(db=db_safe)
            )
            estado_cols = {str(r[0]) for r in cursor.fetchall()}
            col_desc = next((c for c in ("Descrip", "Descripcion", "Nombre") if c in estado_cols), None)
            col_key = next((c for c in ("Estado", "CodEsta", "CodEstado", "Codigo") if c in estado_cols), None)
            if col_desc and col_key:
                sql = """
                SELECT
                    ISNULL(LTRIM(RTRIM(c.Descrip)), '') AS ciudad,
                    ISNULL(LTRIM(RTRIM(e.{col_desc})), '') AS depto
                FROM [{db}].dbo.SACIUDAD c
                LEFT JOIN [{db}].dbo.SAESTADO e
                    ON LTRIM(RTRIM(CONVERT(varchar(50), c.Estado))) = LTRIM(RTRIM(CONVERT(varchar(50), e.{col_key})))
                """.format(db=db_safe, col_desc=_safe_ident(col_desc), col_key=_safe_ident(col_key))
                cursor.execute(sql)
                for r in cursor.fetchall():
                    c_norm = _normalizar_ciudad(r.ciudad)
                    d = (r.depto or "").strip()
                    if c_norm and d:
                        mapa[c_norm] = d

        _cache_set_safe(cache_key, mapa, 1800)
        return mapa
    except Exception as exc:
        logger.warning(f"No se pudo construir mapa ciudad/departamento desde {db_name}: {exc}")
        _cache_set_safe(cache_key, {}, 300)
        return {}
    finally:
        conn.close()


# ─── Grupos Empresariales ─────────────────────────────────────────────────────
# ── Grupos empresariales ──────────────────────────────────────────────────────
# Fallback hardcoded (usado si la DB no está disponible al importar el módulo)
_GRUPOS_EMPRESARIALES_FALLBACK: dict[str, str] = {
    'AVIDANTI SAS': 'Grupo Zentria',
    'ANGIOGRAFIA DE COLOMBIA SAS': 'Grupo Zentria',
    'CLINICA AVIDANTI ARMENIA SAS': 'Grupo Zentria',
    'CLINICA BLAS DE LEZO SAS': 'Grupo Zentria',
    'CLINICA CHIA SAS': 'Grupo Zentria',
    'CLINICA LA MILAGROSA SA': 'Grupo Zentria',
    'CLINICA MEDIESP SAS': 'Grupo Zentria',
    'DIACOR SOACHA ZONA FRANCA SAS': 'Grupo Zentria',
    'INVERCLINICAS SAS': 'Grupo Zentria',
    'ONCOLOGOS DEL OCCIDENTE SAS': 'Grupo Zentria',
    'ORGANIZACION CLINICA GENERAL DEL NORTE SA': 'Grupo Zentria',
    'SOCIEDAD SAN JOSE DE TORICES SAS': 'Grupo Zentria',
    'EPS SURAMERICANA SA': 'Grupo SURA',
    'SEGUROS DE RIESGOS LABORALES SURAMERICANA SA': 'Grupo SURA',
    'SEGUROS DE VIDA SURAMERICANA SA': 'Grupo SURA',
    'SEGUROS GENERALES SURAMERICANA SA': 'Grupo SURA',
    'SERVICIOS DE SALUD IPS SURAMERICANA SA': 'Grupo SURA',
    'CLINICA IMBANACO SAS': 'Grupo Quirónsalud',
    'CLINICA MEDELLIN SAS': 'Grupo Quirónsalud',
    'INVERSIONES MEDICAS DE ANTIOQUIA SA': 'Grupo Quirónsalud',
    'CENTRO ONCOLOGICO DE ANTIOQUIA SA': 'Grupo Quirónsalud',
    'CLINICA OFTALMOLOGICA DE ANTIOQUIA SA': 'Grupo Quirónsalud',
    'FUNDACION COLOMBIANA DE CANCEROLOGIA CLINICA VIDA': 'Grupo Quirónsalud',
    'PROMOTORA MEDICA LAS AMERICAS SA': 'Grupo AUNA',
    'CLINICA PORTO AZUL SA': 'Grupo AUNA',
    'ONCOMEDICA SAS': 'Grupo AUNA',
}

_GRUPO_PESO_FALLBACK = {
    'Grupo Zentria': 1,
    'Grupo SURA': 2,
    'Grupo Quirónsalud': 3,
    'Grupo AUNA': 4,
    'Otros': 99,
}

_GRUPOS_CACHE_KEY = "grupos_empresariales:mapa_v1"
_GRUPOS_CACHE_TTL = 3600  # 1 hora


def _normalizar_nombre_grupo(nombre: str) -> str:
    """Normaliza nombre de cliente para lookup en grupos empresariales."""
    s = unicodedata.normalize('NFKD', (nombre or '').upper().strip())
    s = ''.join(c for c in s if not unicodedata.combining(c))
    s = s.replace('. ', '').replace('.', '')
    return re.sub(r'\s+', ' ', s).strip()


def _grupos_empresariales_desde_db() -> tuple[dict[str, str], dict[str, int]]:
    """
    Devuelve (mapa_nombre→grupo, mapa_grupo→peso) leyendo de PostgreSQL.
    Cache Redis 1 hora. Fallback al dict hardcoded si la DB falla.
    """
    cached = _cache_get_safe(_GRUPOS_CACHE_KEY)
    if cached is not None:
        return cached["mapa"], cached["pesos"]
    try:
        mapa: dict[str, str] = {}
        pesos: dict[str, int] = {'Otros': 99}
        qs = (
            MiembroGrupoEmpresarial.objects
            .filter(grupo__activo=True)
            .select_related('grupo')
            .values('nombre_cliente', 'grupo__nombre', 'grupo__peso')
        )
        for row in qs:
            key = _normalizar_nombre_grupo(row['nombre_cliente'])
            mapa[key] = row['grupo__nombre']
            pesos[row['grupo__nombre']] = row['grupo__peso']
        _cache_set_safe(_GRUPOS_CACHE_KEY, {"mapa": mapa, "pesos": pesos}, _GRUPOS_CACHE_TTL)
        return mapa, pesos
    except Exception as exc:
        logger.warning("No se pudo leer grupos empresariales de DB: %s — usando fallback", exc)
        return _GRUPOS_EMPRESARIALES_FALLBACK, _GRUPO_PESO_FALLBACK


def _invalidar_cache_grupos():
    try:
        from django.core.cache import cache
        cache.delete(_GRUPOS_CACHE_KEY)
    except Exception:
        pass


def _asignar_grupo_empresarial(nombre: str) -> str:
    mapa, _ = _grupos_empresariales_desde_db()
    return mapa.get(_normalizar_nombre_grupo(nombre), 'Otros')


def _grupo_peso(nombre_grupo: str) -> int:
    _, pesos = _grupos_empresariales_desde_db()
    return pesos.get(nombre_grupo, 99)



def _ventas_por_nit_cacheado(anio: int) -> dict[str, float]:
    """
    Ventas netas (TipoFac='A', MtoTotal) por NIT desde SAFACT para el año dado.
    Cacheado en Redis 1 hora. Fuente: Saint SQL Server exclusivamente.
    """
    key = f"ventas:por_nit:{anio}"
    resultado = _cache_get_safe(key)
    if resultado is not None:
        return resultado
    try:
        db = _db_bancos(anio)
        db_safe = _safe_db_name(db)
        sql = """
        SELECT
            ISNULL(RTRIM(CL.ID3), '') AS nit,
            SUM(ISNULL(f.MtoTotal, 0))  AS ventas_netas
        FROM [{db}].dbo.SAFACT f
        JOIN [{db}].dbo.SACLIE CL ON f.CodClie = CL.CodClie
        WHERE YEAR(f.FechaE) = ?
          AND f.TipoFac = 'A'
          AND ISNULL(RTRIM(CL.ID3), '') != ''
        GROUP BY CL.ID3
        """.format(db=db_safe)
        conn = _saint_connect(db)
        try:
            cursor = conn.cursor()
            cursor.execute(sql, [anio])
            resultado = {(r.nit or '').strip(): float(r.ventas_netas or 0) for r in cursor.fetchall()}
        finally:
            conn.close()
        logger.info("_ventas_por_nit_cacheado(%d): %d NITs desde Saint/%s", anio, len(resultado), db)
    except Exception as exc:
        logger.warning("_ventas_por_nit_cacheado(%d) fallo: %s", anio, exc)
        resultado = {}
    _cache_set_safe(key, resultado, 3600)
    return resultado


# ─── Clasificación de clientes por perfil ────────────────────────────────────
_DISTRIBUIDORES_CONVENIO = {'IN05', 'I029', 'I032', 'I035'}
_PERFIL_PESO = {
    'Distribuidor': 1,
    'Cliente Institucional': 2,
    'Cliente General': 3,
    'Consumidor Final': 4,
}

def _asignar_perfil(convenio: str, vendedor: str, es_credito) -> str:
    conv = (convenio or "").strip()
    vend = (vendedor or "").strip()
    if conv in _DISTRIBUIDORES_CONVENIO:
        return 'Distribuidor'
    if vend == 'APP':
        return 'Consumidor Final'
    if conv == 'P001' and es_credito:
        return 'Cliente Institucional'
    return 'Cliente General'


def _consultar_cartera_saint(fecha_hasta, fecha_desde=date(2000, 1, 1)):
    db = _db_cartera(fecha_hasta)
    db_safe = _safe_db_name(db)
    sql = """
    SELECT
        ISNULL(CL.ID3, '') AS nit,
        ISNULL(CL.Descrip, '') AS cliente,
        ISNULL(CID.Descrip, 'Sin Ciudad') AS ciudad,
        ISNULL(VD.Descrip, 'Sin Línea') AS vendedor,
        ISNULL(RTRIM(TR.CodVend), '') AS cod_vend,
        ISNULL(VD.Clase, 'Sin Línea') AS linea,
        ISNULL(RTRIM(CL.CodConv), '') AS convenio,
        ISNULL(CL.EsCredito, 0) AS es_credito,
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
    LEFT JOIN [{db}].dbo.SAVEND VD ON TR.CodVend = VD.CodVend
    WHERE TR.FechaE <= ?
      AND TR.FechaE >= ?
      AND TR.Saldo > 0
      AND SUBSTRING(TR.TipoCxc,1,1) IN ('1','2','6','7')
    GROUP BY CL.ID3, CL.Descrip, CID.Descrip, VD.Descrip, TR.CodVend, VD.Clase, CL.CodConv, CL.EsCredito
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
            convenio = (row.convenio or "").strip()
            cod_vend = (row.cod_vend or "").strip()
            vendedor_raw = (row.vendedor or "Sin Línea").strip()
            perfil = _asignar_perfil(convenio, cod_vend, row.es_credito)
            data.append(
                {
                    "fecha_corte": str(fecha_hasta),
                    "cliente_nit": (row.nit or "").strip(),
                    "cliente_nombre": (row.cliente or "").strip(),
                    "ciudad": (row.ciudad or "Sin Ciudad").strip() or "Sin Ciudad",
                    "departamento": _ciudad_a_departamento((row.ciudad or "Sin Ciudad").strip() or "Sin Ciudad", db),
                    "cod_vend": cod_vend,
                    "vendedor": vendedor_raw or "Sin Línea",
                    "linea": (row.linea or "").strip(),
                    "convenio": convenio,
                    "perfil_cliente": perfil,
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


def _cartera_desde_snapshot(fecha_hasta):
    """
    Agrega SnapCarteraLinea por NIT para obtener la cartera por cliente.
    SnapCarteraLinea tiene datos correctos (fecha_desde=2000, bucket 91-180 y +180
    separados, vendedor por TR.CodVend). SnapCartera (sync_directo) tenía solo 1 año
    y mas_180_dias=0 siempre — no se usa más como fuente.
    """
    try:
        snap_fecha = (
            SnapCarteraLinea.objects
            .filter(fecha_corte__lte=fecha_hasta)
            .order_by('-fecha_corte')
            .values_list('fecha_corte', flat=True)
            .first()
        )
        if not snap_fecha:
            return None

        lineas = list(
            SnapCarteraLinea.objects
            .filter(fecha_corte=snap_fecha)
            .values(
                'cliente_nit', 'cliente_nombre', 'ciudad', 'vendedor',
                'vigente', 'dias_1_30', 'dias_31_60', 'dias_61_90',
                'dias_91_180', 'mas_180_dias', 'total_deuda', 'dias_mora_max',
            )
        )
        if not lineas:
            return None

        # Agrupar por NIT: sumar montos, vendedor = línea con mayor deuda
        by_nit: dict = {}
        for lin in lineas:
            nit = lin['cliente_nit']
            if nit not in by_nit:
                by_nit[nit] = {
                    'cliente_nombre': lin['cliente_nombre'],
                    'ciudad': (lin['ciudad'] or 'Sin Ciudad').strip() or 'Sin Ciudad',
                    'vendedor_max': (lin['vendedor'] or 'Sin Línea').strip(),
                    'vendedor_max_td': float(lin['total_deuda'] or 0),
                    'vigente': 0.0, 'dias_1_30': 0.0, 'dias_31_60': 0.0,
                    'dias_61_90': 0.0, 'dias_91_180': 0.0, 'mas_180_dias': 0.0,
                    'total_deuda': 0.0, 'dias_mora_max': 0,
                }
            agg = by_nit[nit]
            agg['vigente']      += float(lin['vigente']      or 0)
            agg['dias_1_30']    += float(lin['dias_1_30']    or 0)
            agg['dias_31_60']   += float(lin['dias_31_60']   or 0)
            agg['dias_61_90']   += float(lin['dias_61_90']   or 0)
            agg['dias_91_180']  += float(lin['dias_91_180']  or 0)
            agg['mas_180_dias'] += float(lin['mas_180_dias'] or 0)
            agg['total_deuda']  += float(lin['total_deuda']  or 0)
            agg['dias_mora_max'] = max(agg['dias_mora_max'], int(lin['dias_mora_max'] or 0))
            td = float(lin['total_deuda'] or 0)
            if td > agg['vendedor_max_td']:
                agg['vendedor_max'] = (lin['vendedor'] or 'Sin Línea').strip()
                agg['vendedor_max_td'] = td

        result = []
        for nit, agg in sorted(by_nit.items(), key=lambda x: -x[1]['total_deuda']):
            ciudad = agg['ciudad']
            result.append({
                'fecha_corte': str(snap_fecha),
                'cliente_nit': nit,
                'cliente_nombre': agg['cliente_nombre'],
                'ciudad': ciudad,
                'departamento': _ciudad_a_departamento(ciudad),
                'cod_vend': '',
                'vendedor': agg['vendedor_max'] or 'Sin Línea',
                'linea': agg['vendedor_max'] or 'Sin Línea',
                'convenio': '',
                'perfil_cliente': 'Cliente General',
                'vigente': round(agg['vigente'], 2),
                'dias_1_30': round(agg['dias_1_30'], 2),
                'dias_31_60': round(agg['dias_31_60'], 2),
                'dias_61_90': round(agg['dias_61_90'], 2),
                'dias_91_180': round(agg['dias_91_180'], 2),
                'mas_180_dias': round(agg['mas_180_dias'], 2),
                'total_deuda': round(agg['total_deuda'], 2),
                'ultima_factura': None,
                'proxima_fecha_vencimiento': None,
                'responsable_cobro': 'Cartera',
                'dias_mora_max': agg['dias_mora_max'],
                'fuente_db': 'snapshot',
            })
        logger.info("Cartera desde SnapCarteraLinea (PostgreSQL): %d clientes, corte %s", len(result), snap_fecha)
        return result
    except Exception as exc:
        logger.warning("_cartera_desde_snapshot falló, fallback a Saint: %s", exc)
        return None


def _cartera_cacheada(fecha_hasta, fecha_desde):
    key_raw = f"{fecha_hasta.isoformat()}|{fecha_desde.isoformat()}"
    key = f"cartera:lista:{hashlib.md5(key_raw.encode()).hexdigest()}"
    resultado = _cache_get_safe(key)
    if resultado is not None:
        return resultado
    with _key_lock(key):
        resultado = _cache_get_safe(key)
        if resultado is None:
            resultado = _cartera_desde_snapshot(fecha_hasta) or _consultar_cartera_saint(fecha_hasta, fecha_desde)
            _cache_set_safe(key, resultado, CARTERA_CACHE_TTL)
    return resultado


def _consolidar_por_cliente(cartera_raw):
    """
    Colapsa los datos por-línea (un registro por cliente+CodVend) en datos
    por-cliente (un registro por NIT), sumando todos los tramos de mora y
    embebiendo un array 'lineas' con el desglose original.
    Usar en todas las vistas que presentan cartera a nivel de cliente.
    """
    by_nit: dict = defaultdict(list)
    for row in cartera_raw:
        by_nit[row["cliente_nit"]].append(row)

    result = []
    for nit, lineas in by_nit.items():
        base = lineas[0]
        total_deuda = sum(float(l.get("total_deuda") or 0) for l in lineas)
        vigente  = sum(float(l.get("vigente")     or 0) for l in lineas)
        d1       = sum(float(l.get("dias_1_30")   or 0) for l in lineas)
        d31      = sum(float(l.get("dias_31_60")  or 0) for l in lineas)
        d61      = sum(float(l.get("dias_61_90")  or 0) for l in lineas)
        d91      = sum(float(l.get("dias_91_180") or 0) for l in lineas)
        d180     = sum(float(l.get("mas_180_dias") or 0) for l in lineas)
        dias_mora_max = max(int(l.get("dias_mora_max") or 0) for l in lineas)

        fechas_venc = [l["proxima_fecha_vencimiento"] for l in lineas if l.get("proxima_fecha_vencimiento")]
        proxima_fecha_vencimiento = min(fechas_venc) if fechas_venc else None
        fechas_fac = [l["ultima_factura"] for l in lineas if l.get("ultima_factura")]
        ultima_factura = max(fechas_fac) if fechas_fac else None

        # Deduplica líneas manteniendo el orden de aparición
        nombres_linea = list(dict.fromkeys(l.get("vendedor", "") for l in lineas if l.get("vendedor") and l.get("vendedor") != "Sin Línea"))
        cod_vends     = list(dict.fromkeys(l.get("cod_vend", "") for l in lineas if l.get("cod_vend")))

        result.append({
            "fecha_corte": base["fecha_corte"],
            "cliente_nit": nit,
            "cliente_nombre": base["cliente_nombre"],
            "ciudad": base["ciudad"],
            "departamento": base["departamento"],
            "convenio": base["convenio"],
            "perfil_cliente": base["perfil_cliente"],
            "responsable_cobro": base["responsable_cobro"],
            "fuente_db": base.get("fuente_db", ""),
            "vigente": vigente,
            "dias_1_30": d1,
            "dias_31_60": d31,
            "dias_61_90": d61,
            "dias_91_180": d91,
            "mas_180_dias": d180,
            "total_deuda": total_deuda,
            "dias_mora_max": dias_mora_max,
            "proxima_fecha_vencimiento": proxima_fecha_vencimiento,
            "ultima_factura": ultima_factura,
            # Dimensiones consolidadas (compatibilidad con frontend)
            "vendedor": ", ".join(nombres_linea) if nombres_linea else "Sin Línea",
            "linea": ", ".join(dict.fromkeys(l.get("linea", "") for l in lineas if l.get("linea"))),
            "cod_vend": ", ".join(cod_vends),
            # Desglose por línea para vista detalle
            "lineas": sorted(
                [
                    {
                        "cod_vend": l.get("cod_vend", ""),
                        "linea_nombre": l.get("vendedor") or "Sin Línea",
                        "total_deuda": float(l.get("total_deuda") or 0),
                        "vigente": float(l.get("vigente") or 0),
                        "dias_1_30": float(l.get("dias_1_30") or 0),
                        "dias_31_60": float(l.get("dias_31_60") or 0),
                        "dias_61_90": float(l.get("dias_61_90") or 0),
                        "dias_91_180": float(l.get("dias_91_180") or 0),
                        "mas_180_dias": float(l.get("mas_180_dias") or 0),
                    }
                    for l in lineas
                ],
                key=lambda x: x["total_deuda"],
                reverse=True,
            ),
        })

    return sorted(result, key=lambda x: float(x.get("total_deuda") or 0), reverse=True)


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
        where.append("ISNULL(vd.Descrip, 'Sin Línea') = ?")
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
        ventas_por_ciudad = []
        for r in cursor.fetchall():
            ciudad = (r.ciudad or "Sin Identificar").strip() or "Sin Identificar"
            ventas_por_ciudad.append(
                {
                    "ciudad": ciudad,
                    "departamento": _ciudad_a_departamento(ciudad, db),
                    "ventas": float(r.ventas or 0),
                    "recaudo": float(r.recaudo or 0),
                }
            )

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
        SELECT DISTINCT ISNULL(vd.Descrip, 'Sin Línea') AS vendedor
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

        # Macro vista: agregación por región (departamento) usando el mismo criterio de Cartera
        by_region = defaultdict(lambda: {"ventas": 0.0, "recaudo": 0.0, "ciudades": []})
        for c in ventas_por_ciudad:
            depto = c["departamento"] or "Sin Departamento"
            by_region[depto]["ventas"] += float(c["ventas"] or 0)
            by_region[depto]["recaudo"] += float(c["recaudo"] or 0)
            by_region[depto]["ciudades"].append(
                {
                    "ciudad": c["ciudad"],
                    "ventas": float(c["ventas"] or 0),
                    "recaudo": float(c["recaudo"] or 0),
                }
            )

        ventas_por_region = []
        for depto, agg in sorted(by_region.items(), key=lambda kv: kv[1]["ventas"], reverse=True):
            ciudades_ordenadas = sorted(agg["ciudades"], key=lambda x: x["ventas"], reverse=True)
            ventas_region = float(agg["ventas"] or 0)
            recaudo_region = float(agg["recaudo"] or 0)
            ventas_por_region.append(
                {
                    "departamento": depto,
                    "ventas": round(ventas_region, 2),
                    "recaudo": round(recaudo_region, 2),
                    "ciudades_count": len(ciudades_ordenadas),
                    "porcentaje_ventas": round((ventas_region / total_ventas) * 100, 2) if total_ventas > 0 else 0,
                    "porcentaje_recaudo": round((recaudo_region / total_recaudo) * 100, 2) if total_recaudo > 0 else 0,
                    "ciudades": ciudades_ordenadas,
                }
            )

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
            "ventas_por_region": ventas_por_region,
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


def _db_tesoreria(anio):
    candidatas_env = _env("SAINT_TESORERIA_DB_CANDIDATES", default="")
    candidatas = [x.strip() for x in candidatas_env.split(",") if x.strip()]
    if not candidatas:
        candidatas = ["EnterpriseAdmin_RP", "Cierremes"]
    probe_sql = "SELECT COUNT(1) FROM [{db}].dbo.SAACXP WHERE YEAR(FechaE) = ?"
    return _descubrir_db("SAACXP", candidatas, probe_sql=probe_sql, probe_params=[anio])


def _table_columns(cursor, db_name, table_name):
    db_safe = _safe_db_name(db_name)
    table_safe = _safe_ident(table_name)
    sql = "SELECT name FROM [{db}].sys.columns WHERE object_id = OBJECT_ID('dbo.{table}')".format(
        db=db_safe,
        table=table_safe,
    )
    cursor.execute(sql)
    return {str(r[0]) for r in cursor.fetchall()}


def _pick_column(columns: set[str], candidates: tuple[str, ...], label: str):
    for col in candidates:
        if col in columns:
            return col
    raise RuntimeError(f"No se encontró columna requerida '{label}'. Candidatas: {', '.join(candidates)}")


def _clasificar_tipo_proveedor(nombre_proveedor: str) -> str:
    n = (nombre_proveedor or "").strip()
    if not n:
        return "proveedores"
    n_norm = unicodedata.normalize("NFKD", n).encode("ascii", "ignore").decode("ascii").lower()
    n_norm = re.sub(r"\s+", " ", n_norm).strip()
    bancario_keywords = (
        "banco",
        "bancolombia",
        "davivienda",
        "bbva",
        "occidente",
        "bogota",
        "popular",
        "colpatria",
        "av villas",
        "sudameris",
        "itau",
        "pichincha",
        "leasing",
        "credicorp",
        "fiduciaria",
    )
    return "bancario" if any(k in n_norm for k in bancario_keywords) else "proveedores"


def _consultar_tesoreria_dashboard(anio, mes_filtro=None, tipo_proveedor="todos"):
    tipo = (tipo_proveedor or "todos").strip().lower()
    if tipo not in ("todos", "bancario", "proveedores"):
        tipo = "todos"
    db = _db_tesoreria(anio)
    db_safe = _safe_db_name(db)
    conn = _saint_connect(db)
    try:
        cursor = conn.cursor()
        cols_cxp = _table_columns(cursor, db, "SAACXP")

        fecha_col = _pick_column(cols_cxp, ("FechaE", "Fecha", "FechaI"), "fecha emisión CxP")
        fecha_v_col = _pick_column(cols_cxp, ("FechaV", "FechaVen"), "fecha vencimiento CxP")
        total_col = _pick_column(cols_cxp, ("MtoTotal", "Monto", "Total"), "monto total CxP")
        saldo_col = _pick_column(cols_cxp, ("Saldo", "SaldoAct", "MtoSaldo"), "saldo CxP")
        _pagos_col_name = next((c for c in ("MtoPagos", "MtoPago") if c in cols_cxp), None)
        pagos_sql_expr = f"ISNULL(cx.{_safe_ident(_pagos_col_name)}, 0)" if _pagos_col_name else "0"
        prov_col = _pick_column(cols_cxp, ("CodProv", "CodProve", "CodTer"), "código proveedor")
        doc_col = _pick_column(cols_cxp, ("NumeroD", "NumDoc"), "documento CxP")

        where_cxp = [f"YEAR(cx.{_safe_ident(fecha_col)}) = ?"]
        params_cxp = [anio]
        if mes_filtro:
            where_cxp.append(f"MONTH(cx.{_safe_ident(fecha_col)}) = ?")
            params_cxp.append(mes_filtro)
        where_cxp_sql = " AND ".join(where_cxp)

        prov_join = ""
        prov_name_sql = "ISNULL(CONVERT(varchar(100), cx.{prov_col}), 'Sin Proveedor')".format(
            prov_col=_safe_ident(prov_col),
        )
        if _db_exists_with_table(cursor, db, "SAPROV"):
            cols_prov = _table_columns(cursor, db, "SAPROV")
            if "CodProv" in cols_prov:
                prov_desc_col = _pick_column(cols_prov, ("Descrip", "Descripcion", "Nombre"), "nombre proveedor")
                prov_join = "LEFT JOIN [{db}].dbo.SAPROV pr ON cx.{cxp_prov} = pr.CodProv".format(
                    db=db_safe,
                    cxp_prov=_safe_ident(prov_col),
                )
                prov_name_sql = "ISNULL(pr.{prov_desc}, ISNULL(CONVERT(varchar(100), cx.{cxp_prov}), 'Sin Proveedor'))".format(
                    prov_desc=_safe_ident(prov_desc_col),
                    cxp_prov=_safe_ident(prov_col),
                )

        sql_cxp_detalle = """
        SELECT
            {prov_name} AS proveedor,
            ISNULL(CONVERT(varchar(100), cx.{doc_col}), '') AS documento,
            cx.{fecha_col} AS fecha_emision,
            cx.{fecha_v} AS fecha_vencimiento,
            ISNULL(cx.{saldo}, 0) AS saldo,
            {pagos_expr} AS pagos,
            ISNULL(cx.{total_col}, 0) AS monto_total
        FROM [{db}].dbo.SAACXP cx
        {prov_join}
        WHERE {where_sql}
          AND ISNULL(cx.{saldo}, 0) > 0
        """.format(
            db=db_safe,
            prov_name=prov_name_sql,
            prov_join=prov_join,
            where_sql=where_cxp_sql,
            doc_col=_safe_ident(doc_col),
            fecha_col=_safe_ident(fecha_col),
            fecha_v=_safe_ident(fecha_v_col),
            saldo=_safe_ident(saldo_col),
            pagos_expr=pagos_sql_expr,
            total_col=_safe_ident(total_col),
        )
        cursor.execute(sql_cxp_detalle, params_cxp)

        hoy = timezone.localdate()
        detalle_cxp = []
        for r in cursor.fetchall():
            proveedor = (r.proveedor or "Sin Proveedor").strip() or "Sin Proveedor"
            tipo_r = _clasificar_tipo_proveedor(proveedor)
            if tipo != "todos" and tipo_r != tipo:
                continue
            fecha_venc = r.fecha_vencimiento
            if isinstance(fecha_venc, datetime):
                fecha_venc = fecha_venc.date()
            fecha_emi = r.fecha_emision
            if isinstance(fecha_emi, datetime):
                fecha_emi = fecha_emi.date()
            saldo_val = float(r.saldo or 0)
            pagos_val = float(r.pagos or 0)
            total_val = float(r.monto_total or 0)
            egreso_real = pagos_val if pagos_val > 0 else max(total_val - saldo_val, 0)
            dias_venc = (hoy - fecha_venc).days if isinstance(fecha_venc, date) else 0
            dias_para_vencer = (fecha_venc - hoy).days if isinstance(fecha_venc, date) else 0
            detalle_cxp.append(
                {
                    "proveedor": proveedor,
                    "tipo_proveedor": tipo_r,
                    "documento": r.documento or "",
                    "fecha_emision": str(fecha_emi) if fecha_emi else None,
                    "mes_emision": int(fecha_emi.month) if isinstance(fecha_emi, date) else None,
                    "fecha_vencimiento": str(fecha_venc) if fecha_venc else None,
                    "saldo": saldo_val,
                    "egreso_real": egreso_real,
                    "dias_vencido": dias_venc,
                    "dias_para_vencer": dias_para_vencer,
                }
            )

        bucket_edad = {
            "Por vencer": 0.0,
            "1-30 días": 0.0,
            "31-60 días": 0.0,
            "61-90 días": 0.0,
            "+90 días": 0.0,
        }
        for item in detalle_cxp:
            dv = int(item["dias_vencido"] or 0)
            if dv <= 0:
                tramo = "Por vencer"
            elif dv <= 30:
                tramo = "1-30 días"
            elif dv <= 60:
                tramo = "31-60 días"
            elif dv <= 90:
                tramo = "61-90 días"
            else:
                tramo = "+90 días"
            bucket_edad[tramo] += float(item["saldo"] or 0)
        cxp_por_edad = [{"tramo": k, "saldo": round(v, 2)} for k, v in bucket_edad.items()]

        proximos_pagos = [
            {
                "proveedor": x["proveedor"],
                "tipo_proveedor": x["tipo_proveedor"],
                "documento": x["documento"],
                "fecha_vencimiento": x["fecha_vencimiento"],
                "saldo": round(float(x["saldo"] or 0), 2),
                "dias_para_vencer": int(x["dias_para_vencer"] or 0),
            }
            for x in sorted(
                [d for d in detalle_cxp if 0 <= int(d.get("dias_para_vencer") or 0) <= 60],
                key=lambda z: int(z.get("dias_para_vencer") or 99999),
            )[:100]
        ]

        sql_ingresos = """
        SELECT
            MONTH(f.FechaE) AS mes_num,
            SUM(
                CASE
                    WHEN ISNULL(f.MtoPagos, 0) > 0 THEN ISNULL(f.MtoPagos, 0)
                    WHEN (ISNULL(f.MtoTotal, 0) - ISNULL(f.SaldoAct, 0)) > 0 THEN (ISNULL(f.MtoTotal, 0) - ISNULL(f.SaldoAct, 0))
                    ELSE 0
                END
            ) AS ingresos
        FROM [{db}].dbo.SAFACT f
        WHERE YEAR(f.FechaE) = ?
        {mes_clause}
        GROUP BY MONTH(f.FechaE)
        ORDER BY MONTH(f.FechaE)
        """.format(
            db=db_safe,
            mes_clause="AND MONTH(f.FechaE) = ?" if mes_filtro else "",
        )
        params_ingresos = [anio] + ([mes_filtro] if mes_filtro else [])
        cursor.execute(sql_ingresos, params_ingresos)
        ingresos_por_mes = [{"mes": _mes_nombre(int(r.mes_num)), "mes_num": int(r.mes_num), "ingresos": float(r.ingresos or 0)} for r in cursor.fetchall()]

        egresos_por_mes: dict[int, float] = defaultdict(float)
        for item in detalle_cxp:
            mes_num = item.get("mes_emision")
            if not isinstance(mes_num, int):
                continue
            egresos_por_mes[mes_num] += float(item.get("egreso_real") or 0)

        flujo_por_mes = []
        for item in ingresos_por_mes:
            mes_num = int(item["mes_num"])
            ingresos = float(item["ingresos"] or 0)
            egresos = float(egresos_por_mes.get(mes_num, 0) or 0)
            flujo_por_mes.append(
                {
                    "mes": item["mes"],
                    "mes_num": mes_num,
                    "ingresos": ingresos,
                    "egresos": egresos,
                    "flujo_neto": ingresos - egresos,
                }
            )

        total_cxp = sum(float(x.get("saldo") or 0) for x in detalle_cxp)
        pagos_7 = sum(float(x.get("saldo") or 0) for x in proximos_pagos if 0 <= int(x.get("dias_para_vencer") or 0) <= 7)
        pagos_30 = sum(float(x.get("saldo") or 0) for x in proximos_pagos if 0 <= int(x.get("dias_para_vencer") or 0) <= 30)
        total_ingresos = sum(x["ingresos"] for x in ingresos_por_mes)
        total_egresos = sum(x["egresos"] for x in flujo_por_mes)

        return {
            "año": int(anio),
            "mes": int(mes_filtro) if mes_filtro else None,
            "tipo_proveedor": tipo,
            "kpis": {
                "cxp_total": round(total_cxp, 2),
                "cxp_total_fmt": _monto_corto(total_cxp),
                "pagos_7_dias": round(pagos_7, 2),
                "pagos_7_dias_fmt": _monto_corto(pagos_7),
                "pagos_30_dias": round(pagos_30, 2),
                "pagos_30_dias_fmt": _monto_corto(pagos_30),
                "ingresos_periodo": round(total_ingresos, 2),
                "ingresos_periodo_fmt": _monto_corto(total_ingresos),
                "egresos_periodo": round(total_egresos, 2),
                "egresos_periodo_fmt": _monto_corto(total_egresos),
                "flujo_neto_periodo": round(total_ingresos - total_egresos, 2),
                "flujo_neto_periodo_fmt": _monto_corto(total_ingresos - total_egresos),
            },
            "cxp_por_edad": cxp_por_edad,
            "proximos_pagos": proximos_pagos,
            "ingresos_bancarios": ingresos_por_mes,
            "flujo": flujo_por_mes,
            "fuente_db": db,
            "ultima_actualizacion": timezone.now().isoformat(),
        }
    finally:
        conn.close()


def _tesoreria_desde_snapshot(anio, mes_filtro, tipo_proveedor):
    """
    Lee SnapTesoreria de PostgreSQL. Recalcula dias_para_vencer en proximos_pagos
    con la fecha actual para no servir datos obsoletos en ese campo.
    Retorna None si no hay snapshot disponible.
    """
    try:
        snap = SnapTesoreria.objects.filter(
            año=anio,
            mes=mes_filtro,
            tipo_proveedor=tipo_proveedor or "todos",
        ).order_by("-generado_at").first()
        if not snap:
            return None
        datos = dict(snap.datos_json)
        hoy = date.today()
        proximos = datos.get("proximos_pagos", [])
        for pago in proximos:
            fv = pago.get("fecha_vencimiento")
            if fv:
                try:
                    dias = (date.fromisoformat(str(fv)) - hoy).days
                    pago["dias_para_vencer"] = dias
                except (ValueError, TypeError):
                    pass
        datos["proximos_pagos"] = proximos
        datos["fuente_db"] = "snapshot"
        datos["ultima_actualizacion"] = snap.generado_at.isoformat()
        logger.info("Tesorería servida desde SnapTesoreria: año=%s mes=%s tipo=%s", anio, mes_filtro, tipo_proveedor)
        return datos
    except Exception as exc:
        logger.warning("SnapTesoreria no disponible, fallback a Saint: %s", exc)
        return None


def _tesoreria_cacheada(anio, mes_filtro=None, tipo_proveedor="todos"):
    key_raw = f"{anio}|{mes_filtro or ''}|{tipo_proveedor or 'todos'}"
    key = f"tesoreria:dashboard:{hashlib.md5(key_raw.encode()).hexdigest()}"
    cached = _cache_get_safe(key)
    if cached is not None:
        return cached
    with _key_lock(key):
        cached = _cache_get_safe(key)
        if cached is None:
            cached = (
                _tesoreria_desde_snapshot(anio, mes_filtro, tipo_proveedor)
                or _consultar_tesoreria_dashboard(anio, mes_filtro, tipo_proveedor)
            )
            _cache_set_safe(key, cached, TESORERIA_CACHE_TTL)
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
            # Si Saint está disponible, enriquecemos el panel ejecutivo con top regiones de Bancos
            try:
                anio_bancos = int(fecha_corte_bancos.year)
                bancos_detalle = _bancos_cacheada(anio_bancos, None, None, None)
                top_regiones = (bancos_detalle.get("ventas_por_region") or [])[:5]
                bancos_data["top_regiones"] = [
                    {
                        "departamento": r.get("departamento", "Sin Departamento"),
                        "ventas": float(r.get("ventas") or 0),
                        "recaudo": float(r.get("recaudo") or 0),
                    }
                    for r in top_regiones
                ]
            except Exception as exc:
                logger.warning(f"No se pudo enriquecer top_regiones en DashboardResumen: {exc}")

        # ── Cartera desde Saint con fecha de corte ──
        cartera_data = {}
        try:
            cartera = _consolidar_por_cliente(_cartera_cacheada(fecha_cartera, date(2000, 1, 1)))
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
                # ── Grupos empresariales (concentración por grupo) ──
                try:
                    by_grupo_dash: dict = defaultdict(list)
                    for c in cartera:
                        g = _asignar_grupo_empresarial(c.get("cliente_nombre", ""))
                        by_grupo_dash[g].append(c)
                    grupos_dash = []
                    for g, cs in by_grupo_dash.items():
                        td = sum(_f("total_deuda", c) for c in cs)
                        m90 = sum(_f("dias_91_180", c) + _f("mas_180_dias", c) for c in cs)
                        grupos_dash.append({
                            "grupo": g,
                            "peso": _grupo_peso(g),
                            "clientes_count": len(cs),
                            "total_deuda": round(td, 2),
                            "mora_90": round(m90, 2),
                            "porcentaje": round(td / total_cartera * 100, 1) if total_cartera > 0 else 0,
                        })
                    cartera_data["grupos_cartera"] = sorted(grupos_dash, key=lambda x: x["total_deuda"], reverse=True)
                except Exception:
                    cartera_data["grupos_cartera"] = []
        except Exception as exc:
            logger.warning(f"No se pudo cargar cartera en DashboardResumen: {exc}")

        # ── Saint DB connectivity (cached 30 s to avoid blocking the dashboard) ──
        saint_ping_key = "saint:ping:30s"
        if _demo_mode_enabled():
            saint_ok = False  # Sin VPN en demo — no intentar conexión
        else:
            saint_ok = _cache_get_safe(saint_ping_key)
            if saint_ok is None:
                try:
                    _conn = _saint_connect()
                    _conn.close()
                    saint_ok = True
                except Exception:
                    saint_ok = False
                _cache_set_safe(saint_ping_key, saint_ok, 30)

        # ── Redis connectivity ──
        redis_ok = False
        try:
            from django_redis import get_redis_connection
            _rc = get_redis_connection("default")
            _rc.ping()
            redis_ok = True
        except Exception:
            pass

        # ── Pipelines ──
        pipelines = [
            {
                "nombre": "Saint SQL Server",
                "estado": "ok" if saint_ok else "error",
                "nivel": "ok" if saint_ok else "error",
                "ultima_ejecucion": None,
            },
            {
                "nombre": "Caché Redis",
                "estado": "ok" if redis_ok else "error",
                "nivel": "ok" if redis_ok else "error",
                "ultima_ejecucion": None,
            },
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
            raw = _cartera_cacheada(fh, fd)
            data = _consolidar_por_cliente(raw)
            data = _aplicar_demo_mask_cartera_items(data)
            resp = Response(data)
            resp["Cache-Control"] = "private, max-age=60"
            return resp
        except Exception as e:
            logger.warning("CarteraListView sin datos: %s", str(e))
            return Response([])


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

        fecha_hasta = _to_date(
            request.query_params.get("fecha_hasta") or request.query_params.get("fecha"),
            date.today(),
        )
        fecha_desde = _to_date(request.query_params.get("fecha_desde"), date(2000, 1, 1))
        hoy = date.today()

        # ── 1. SnapFactura (PostgreSQL) ───────────────────────────────────────
        try:
            snap_fecha = (
                SnapFactura.objects
                .filter(fecha_corte__lte=fecha_hasta)
                .order_by('-fecha_corte')
                .values_list('fecha_corte', flat=True)
                .first()
            )
            if snap_fecha:
                qs = (
                    SnapFactura.objects
                    .filter(
                        fecha_corte=snap_fecha,
                        cliente_nit=cliente_nit,
                        fecha_emision__lte=fecha_hasta,
                        fecha_emision__gte=fecha_desde,
                    )
                    .order_by('fecha_vencimiento')
                )
                facturas = [
                    {
                        'num_doc': r.num_doc,
                        'fecha_emision': str(r.fecha_emision) if r.fecha_emision else None,
                        'fecha_vencimiento': str(r.fecha_vencimiento) if r.fecha_vencimiento else None,
                        'dias_vencida': (hoy - r.fecha_vencimiento).days if r.fecha_vencimiento else 0,
                        'saldo': float(r.saldo),
                    }
                    for r in qs
                ]
                if _demo_mode_enabled():
                    for f in facturas:
                        f["num_doc"] = f"DOC-{_mask_index(str(f.get('num_doc') or ''), modulo=999999):06d}"
                        f["saldo"] = _mask_money(f.get("saldo"), f"{cliente_nit}:factura:{f.get('num_doc')}")
                cliente_nit_out = _mask_nit(cliente_nit) if _demo_mode_enabled() else cliente_nit
                return Response({'cliente_nit': cliente_nit_out, 'facturas': facturas, 'total': len(facturas)})
        except Exception as exc:
            logger.warning("SnapFactura no disponible para facturas, fallback Saint: %s", exc)

        if _demo_mode_enabled():
            return Response({"cliente_nit": cliente_nit, "facturas": [], "total": 0})

        # ── 2. Fallback: Saint SQL Server directo ─────────────────────────────
        try:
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
            facturas = [
                {
                    'num_doc': row.num_doc,
                    'fecha_emision': row.fecha_emision,
                    'fecha_vencimiento': row.fecha_vencimiento,
                    'dias_vencida': row.dias_vencida,
                    'saldo': float(row.saldo),
                }
                for row in cursor.fetchall()
            ]
            if _demo_mode_enabled():
                for f in facturas:
                    f["num_doc"] = f"DOC-{_mask_index(str(f.get('num_doc') or ''), modulo=999999):06d}"
                    f["saldo"] = _mask_money(f.get("saldo"), f"{cliente_nit}:factura:{f.get('num_doc')}")
            conn.close()
            cliente_nit_out = _mask_nit(cliente_nit) if _demo_mode_enabled() else cliente_nit
            return Response({'cliente_nit': cliente_nit_out, 'facturas': facturas, 'total': len(facturas)})

        except Exception as e:
            logger.error("Error consultando facturas: %s", str(e))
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
            cartera = _consolidar_por_cliente(_cartera_cacheada(fh, fd))
            cartera = _aplicar_demo_mask_cartera_items(cartera)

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
            logger.warning("CarteraCiudadesView sin datos: %s", str(e))
            return Response({"fecha_corte": None, "ciudades": [], "total_general": 0})


class CarteraProximosVencimientosView(APIView):
    """
    GET /api/cartera/proximos-vencimientos/
    Retorna facturas que vencen en los próximos 20 días
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        hoy = date.today()
        hasta = hoy + timedelta(days=20)

        # ── 1. SnapFactura (PostgreSQL) ───────────────────────────────────────
        try:
            snap_fecha = (
                SnapFactura.objects
                .filter(fecha_corte__lte=hoy)
                .order_by("-fecha_corte")
                .values_list("fecha_corte", flat=True)
                .first()
            )
            if snap_fecha:
                qs = (
                    SnapFactura.objects
                    .filter(
                        fecha_corte=snap_fecha,
                        fecha_vencimiento__gt=hoy,
                        fecha_vencimiento__lte=hasta,
                    )
                    .order_by("fecha_vencimiento")[:50]
                )
                proximos = [
                    {
                        "cliente": r.cliente_nombre,
                        "cliente_nit": r.cliente_nit,
                        "num_doc": r.num_doc,
                        "fecha_vencimiento": str(r.fecha_vencimiento),
                        "saldo": float(r.saldo),
                        "dias_para_vencer": (r.fecha_vencimiento - hoy).days,
                        "linea": r.vendedor or "Sin Linea",
                        "vendedor": r.vendedor or "Sin Linea",
                        "fuente": "snapshot",
                    }
                    for r in qs
                ]
                payload = {
                    "fecha_consulta": hoy,
                    "proximos_vencimientos": proximos,
                    "total": len(proximos),
                }
                return Response(_aplicar_demo_mask_proximos_vencimientos(payload))
        except Exception as exc:
            logger.warning("SnapFactura no disponible para vencimientos, fallback Saint: %s", exc)

        # En DEMO_MODE no hay VPN → devolver vacío en lugar de 503
        if _demo_mode_enabled():
            return Response({"fecha_consulta": hoy, "proximos_vencimientos": [], "total": 0})

        # ── 2. Fallback: Saint SQL Server directo ─────────────────────────────
        try:
            db = _db_cartera(hoy)
            db_safe = _safe_db_name(db)
            doc_col = _safe_ident(_doc_column_saacxc(db))
            conn = _saint_connect(db)
            cursor = conn.cursor()

            sql = """
            SELECT TOP 50
                CL.Descrip  AS cliente,
                CL.ID3      AS cliente_nit,
                TR.{doc_col} AS num_doc,
                CONVERT(varchar, TR.FechaV, 23)   AS fecha_vencimiento,
                TR.Saldo    AS saldo,
                DATEDIFF(day, ?, TR.FechaV)       AS dias_para_vencer,
                ISNULL(VD.Descrip, 'Sin Linea') AS vendedor
            FROM [{db}].dbo.SAACXC TR
            JOIN  [{db}].dbo.SACLIE CL ON TR.CodClie  = CL.CodClie
            LEFT JOIN [{db}].dbo.SAVEND VD ON TR.CodVend = VD.CodVend
            WHERE TR.Saldo > 0
              AND TR.FechaV > ?
              AND TR.FechaV <= DATEADD(day, 20, ?)
              AND SUBSTRING(TR.TipoCxc,1,1) IN ('1','2','6','7')
            ORDER BY TR.FechaV ASC
            """.format(db=db_safe, doc_col=doc_col)

            cursor.execute(sql, (hoy, hoy, hoy))
            proximos = [
                {
                    "cliente": row.cliente,
                    "cliente_nit": row.cliente_nit,
                    "num_doc": row.num_doc,
                    "fecha_vencimiento": row.fecha_vencimiento,
                    "saldo": float(row.saldo),
                    "dias_para_vencer": row.dias_para_vencer,
                    "linea": row.vendedor,
                    "vendedor": row.vendedor,
                    "fuente": "saint",
                }
                for row in cursor.fetchall()
            ]
            conn.close()
            payload = {
                "fecha_consulta": hoy,
                "proximos_vencimientos": proximos,
                "total": len(proximos),
            }
            return Response(_aplicar_demo_mask_proximos_vencimientos(payload))
        except Exception as e:
            logger.warning("Saint no disponible para proximos-vencimientos: %s", str(e))
            return Response({"fecha_consulta": hoy, "proximos_vencimientos": [], "total": 0})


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


class CarteraGruposView(APIView):
    """
    GET /api/cartera/grupos/?fecha=YYYY-MM-DD&anio_ventas=YYYY
    Cartera por Grupo Empresarial (Zentria, SURA, Quirónsalud, AUNA, Otros)
    con Pareto de concentración y métricas de rentabilidad (cartera/ventas).
    Fuente exclusiva: Saint SQL Server (192.168.0.1).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        fecha      = request.query_params.get('fecha')
        fecha_desde = request.query_params.get('fecha_desde')
        fecha_hasta = request.query_params.get('fecha_hasta')
        anio_ventas = int(request.query_params.get('anio_ventas', timezone.localdate().year))
        try:
            fh = _to_date(fecha or fecha_hasta, timezone.localdate())
            fd = _to_date(fecha_desde, date(2000, 1, 1))

            # ── 1. Cartera desde Saint (vía caché Redis) ──────────────────────
            cartera = _consolidar_por_cliente(_cartera_cacheada(fh, fd))

            # ── 2. Ventas netas por NIT desde SAFACT (Saint, cacheado) ────────
            ventas_por_nit: dict[str, float] = _ventas_por_nit_cacheado(anio_ventas)
            total_ventas = sum(ventas_por_nit.values())

            # ── 3. Asignar grupo y agrupar ────────────────────────────────────
            by_grupo: dict = defaultdict(list)
            for c in cartera:
                grupo = _asignar_grupo_empresarial(c.get("cliente_nombre", ""))
                by_grupo[grupo].append(c)

            # Grupos activos en DB sin cartera aparecen con valores cero
            try:
                for g_nombre in GrupoEmpresarial.objects.filter(activo=True).values_list('nombre', flat=True):
                    if g_nombre not in by_grupo:
                        by_grupo[g_nombre] = []
            except Exception:
                pass

            total_general = sum(float(c.get("total_deuda") or 0) for c in cartera)

            # ── 4. Construir grupos ordenados por deuda desc (para Pareto) ────
            grupos_por_deuda = sorted(
                by_grupo.keys(),
                key=lambda g: sum(float(x.get("total_deuda") or 0) for x in by_grupo[g]),
                reverse=True,
            )

            result = []
            acum_global = 0.0
            for grupo in grupos_por_deuda:
                clientes = by_grupo[grupo]
                total_deuda = sum(float(x.get("total_deuda") or 0) for x in clientes)
                vigente = sum(float(x.get("vigente")      or 0) for x in clientes)
                d1   = sum(float(x.get("dias_1_30")   or 0) for x in clientes)
                d31  = sum(float(x.get("dias_31_60")  or 0) for x in clientes)
                d61  = sum(float(x.get("dias_61_90")  or 0) for x in clientes)
                d91  = sum(float(x.get("dias_91_180") or 0) for x in clientes)
                d180 = sum(float(x.get("mas_180_dias") or 0) for x in clientes)
                total_vencida = d1 + d31 + d61 + d91 + d180
                mora_90 = d91 + d180

                ventas_grupo = sum(
                    ventas_por_nit.get((x.get("cliente_nit") or "").strip(), 0.0)
                    for x in clientes
                )
                pct_grupo = round(total_deuda / total_general * 100, 2) if total_general > 0 else 0.0
                acum_global += pct_grupo
                ratio_cv = round(total_deuda / ventas_grupo * 100, 1) if ventas_grupo > 0 else None
                dias_cartera = round(total_deuda / ventas_grupo * 365) if ventas_grupo > 0 else None

                # Clientes del grupo con Pareto interno (ordenados por deuda desc)
                clientes_sorted = sorted(clientes, key=lambda r: float(r.get("total_deuda") or 0), reverse=True)
                acum_en_grupo = 0.0
                clientes_out = []
                for x in clientes_sorted:
                    nit = (x.get("cliente_nit") or "").strip()
                    td_cli  = float(x.get("total_deuda") or 0)
                    tv_cli  = sum(float(x.get(k) or 0) for k in ("dias_1_30", "dias_31_60", "dias_61_90", "dias_91_180", "mas_180_dias"))
                    m90_cli = float(x.get("dias_91_180") or 0) + float(x.get("mas_180_dias") or 0)
                    ventas_cli = ventas_por_nit.get(nit, 0.0)
                    pct_cli_grupo = round(td_cli / total_deuda * 100, 2) if total_deuda > 0 else 0.0
                    acum_en_grupo += pct_cli_grupo
                    clientes_out.append({
                        "cliente_nit":    nit,
                        "cliente_nombre": x.get("cliente_nombre"),
                        "ciudad":         x.get("ciudad") or "",
                        "vendedor":       x.get("vendedor") or "",
                        "convenio":       x.get("convenio") or "",
                        "total_deuda":    td_cli,
                        "vigente":        float(x.get("vigente")      or 0),
                        "dias_1_30":      float(x.get("dias_1_30")   or 0),
                        "dias_31_60":     float(x.get("dias_31_60")  or 0),
                        "dias_61_90":     float(x.get("dias_61_90")  or 0),
                        "dias_91_180":    float(x.get("dias_91_180") or 0),
                        "mas_180_dias":   float(x.get("mas_180_dias") or 0),
                        "total_vencida":  tv_cli,
                        "mora_90":        m90_cli,
                        "dias_mora_max":  int(x.get("dias_mora_max") or 0),
                        # Rentabilidad cliente
                        "ventas_anio":          ventas_cli,
                        "ratio_cartera_ventas": round(td_cli / ventas_cli * 100, 1) if ventas_cli > 0 else None,
                        "dias_cartera":         int(round(td_cli / ventas_cli * 365)) if ventas_cli > 0 else None,
                        # Pareto interno al grupo
                        "porcentaje_en_grupo":          pct_cli_grupo,
                        "porcentaje_acumulado_en_grupo": round(acum_en_grupo, 2),
                    })

                result.append({
                    "grupo":             grupo,
                    "peso":              _grupo_peso(grupo),
                    "clientes_count":    len(clientes),
                    "total_deuda":       total_deuda,
                    "vigente":           vigente,
                    "dias_1_30":         d1,
                    "dias_31_60":        d31,
                    "dias_61_90":        d61,
                    "dias_91_mas":       d91 + d180,
                    "total_vencida":     total_vencida,
                    "mora_90":           mora_90,
                    "porcentaje":        pct_grupo,
                    "porcentaje_acumulado": round(acum_global, 2),
                    # Rentabilidad grupo
                    "ventas_anio":          ventas_grupo,
                    "ratio_cartera_ventas": ratio_cv,
                    "dias_cartera":         int(dias_cartera) if dias_cartera is not None else None,
                    "clientes":            clientes_out,
                })

            # ── 5. Pareto plano de clientes (vista micro) ─────────────────────
            all_flat: list[dict] = []
            for g in result:
                for cli in g["clientes"]:
                    all_flat.append({
                        "grupo":               g["grupo"],
                        "peso":                g["peso"],
                        "cliente_nit":         cli["cliente_nit"],
                        "cliente_nombre":      cli["cliente_nombre"],
                        "ciudad":              cli["ciudad"],
                        "total_deuda":         cli["total_deuda"],
                        "mora_90":             cli["mora_90"],
                        "total_vencida":       cli["total_vencida"],
                        "ventas_anio":         cli["ventas_anio"],
                        "ratio_cartera_ventas": cli["ratio_cartera_ventas"],
                        "dias_cartera":        cli["dias_cartera"],
                    })
            all_flat.sort(key=lambda c: c["total_deuda"], reverse=True)
            acum_cli = 0.0
            for cli in all_flat:
                pct = round(cli["total_deuda"] / total_general * 100, 2) if total_general > 0 else 0.0
                acum_cli += pct
                cli["porcentaje"] = pct
                cli["porcentaje_acumulado"] = round(acum_cli, 2)

            resp = Response({
                "fecha_corte":   fh,
                "anio_ventas":   anio_ventas,
                "grupos":        result,            # ordenados por deuda desc (Pareto)
                "total_general": total_general,
                "total_ventas":  total_ventas,
                "pareto_clientes": all_flat,        # vista micro: todos los clientes desc
            })
            resp["Cache-Control"] = "private, max-age=60"
            return resp
        except Exception as e:
            logger.warning("CarteraGruposView sin datos: %s", str(e))
            return Response({"fecha_corte": None, "grupos": [], "total_general": 0, "total_ventas": 0, "pareto_clientes": []})


# ─── Mapa ciudad → departamento (Colombia) ────────────────────────────────────
_CIUDAD_DEPARTAMENTO: dict[str, str] = {
    # Antioquia
    'Medellín': 'Antioquia', 'Medellin': 'Antioquia',
    'Bello': 'Antioquia', 'Itagüí': 'Antioquia', 'Itagui': 'Antioquia',
    'Envigado': 'Antioquia', 'Sabaneta': 'Antioquia',
    'La Estrella': 'Antioquia', 'Copacabana': 'Antioquia',
    'Girardota': 'Antioquia', 'Rionegro': 'Antioquia',
    'Apartadó': 'Antioquia', 'Apartado': 'Antioquia',
    'Turbo': 'Antioquia', 'Caucasia': 'Antioquia',
    'Carepa': 'Antioquia', 'Marinilla': 'Antioquia',
    'El Carmen de Viboral': 'Antioquia',
    'Abejorral': 'Antioquia', 'Amagá': 'Antioquia', 'Amaga': 'Antioquia',
    'Andes': 'Antioquia', 'Anorí': 'Antioquia', 'Anori': 'Antioquia',
    'Arboletes': 'Antioquia', 'Argelia': 'Antioquia',
    'Barbosa': 'Antioquia', 'Betania': 'Antioquia', 'Betulia': 'Antioquia',
    'Caldas': 'Antioquia', 'Chigorodó': 'Antioquia', 'Chigorodo': 'Antioquia',
    'Cisneros': 'Antioquia', 'Ciudad Bolívar': 'Antioquia',
    'Cocorná': 'Antioquia', 'Cocorna': 'Antioquia',
    'Concordia': 'Antioquia', 'Dabeiba': 'Antioquia',
    'Don Matías': 'Antioquia', 'Don Matias': 'Antioquia',
    'El Bagre': 'Antioquia', 'El Peñol': 'Antioquia', 'El Penol': 'Antioquia',
    'El Retiro': 'Antioquia', 'El Santuario': 'Antioquia',
    'Frontino': 'Antioquia', 'Guarne': 'Antioquia', 'Guatapé': 'Antioquia',
    'Ituango': 'Antioquia', 'Jardín': 'Antioquia', 'Jardin': 'Antioquia',
    'Jericó': 'Antioquia', 'Jerico': 'Antioquia',
    'La Ceja': 'Antioquia', 'La Unión': 'Antioquia', 'La Union': 'Antioquia',
    'Montebello': 'Antioquia', 'Mutatá': 'Antioquia', 'Mutata': 'Antioquia',
    'Nechí': 'Antioquia', 'Nechi': 'Antioquia',
    'Puerto Berrío': 'Antioquia', 'Puerto Berrio': 'Antioquia',
    'Puerto Nare': 'Antioquia', 'Puerto Triunfo': 'Antioquia',
    'Remedios': 'Antioquia', 'Sabanalarga': 'Antioquia',
    'Salgar': 'Antioquia', 'San Carlos': 'Antioquia',
    'San Jerónimo': 'Antioquia', 'San Jeronimo': 'Antioquia',
    'San Juan de Urabá': 'Antioquia',
    'San Luis': 'Antioquia', 'San Pedro de los Milagros': 'Antioquia',
    'San Pedro de Urabá': 'Antioquia',
    'San Rafael': 'Antioquia', 'San Roque': 'Antioquia',
    'San Vicente': 'Antioquia', 'Santa Bárbara': 'Antioquia', 'Santa Barbara': 'Antioquia',
    'Santa Fe de Antioquia': 'Antioquia', 'Santa Rosa de Osos': 'Antioquia',
    'Segovia': 'Antioquia', 'Sonsón': 'Antioquia', 'Sonson': 'Antioquia',
    'Sopetrán': 'Antioquia', 'Sopetran': 'Antioquia',
    'Tarazá': 'Antioquia', 'Taraza': 'Antioquia',
    'Titiribí': 'Antioquia', 'Titiribi': 'Antioquia',
    'Urrao': 'Antioquia', 'Valdivia': 'Antioquia',
    'Vegachí': 'Antioquia', 'Vegachi': 'Antioquia',
    'Yarumal': 'Antioquia', 'Yolombó': 'Antioquia', 'Yolombo': 'Antioquia',
    'Yondó': 'Antioquia', 'Yondo': 'Antioquia', 'Zaragoza': 'Antioquia',
    # Bogotá D.C.
    'Bogotá': 'Bogotá D.C.', 'Bogota': 'Bogotá D.C.',
    'Bogotá D.C.': 'Bogotá D.C.',
    # Valle del Cauca
    'Cali': 'Valle del Cauca', 'Palmira': 'Valle del Cauca',
    'Buenaventura': 'Valle del Cauca', 'Tuluá': 'Valle del Cauca',
    'Tulua': 'Valle del Cauca', 'Buga': 'Valle del Cauca',
    'Yumbo': 'Valle del Cauca', 'Cartago': 'Valle del Cauca',
    'Candelaria': 'Valle del Cauca', 'Florida': 'Valle del Cauca',
    'Alcalá': 'Valle del Cauca', 'Alcala': 'Valle del Cauca',
    'El Cerrito': 'Valle del Cauca', 'Jamundí': 'Valle del Cauca', 'Jamundi': 'Valle del Cauca',
    'Pradera': 'Valle del Cauca', 'Roldanillo': 'Valle del Cauca',
    'Sevilla': 'Valle del Cauca', 'Zarzal': 'Valle del Cauca',
    'Dagua': 'Valle del Cauca',
    # Atlántico
    'Barranquilla': 'Atlántico', 'Soledad': 'Atlántico',
    'Malambo': 'Atlántico', 'Galapa': 'Atlántico',
    'Baranoa': 'Atlántico', 'Puerto Colombia': 'Atlántico',
    'Sabanalarga': 'Atlántico', 'Santo Tomás': 'Atlántico',
    'Palmar de Varela': 'Atlántico', 'Ponedera': 'Atlántico',
    # Bolívar
    'Cartagena': 'Bolívar', 'Cartagena de Indias': 'Bolívar',
    'Magangué': 'Bolívar', 'Magangue': 'Bolívar',
    'El Carmen de Bolívar': 'Bolívar', 'Mompós': 'Bolívar',
    # Santander
    'Bucaramanga': 'Santander', 'Floridablanca': 'Santander',
    'Girón': 'Santander', 'Giron': 'Santander',
    'Barrancabermeja': 'Santander', 'Piedecuesta': 'Santander',
    'Lebrija': 'Santander', 'San Gil': 'Santander',
    # Cundinamarca
    'Soacha': 'Cundinamarca', 'Zipaquirá': 'Cundinamarca', 'Zipaquira': 'Cundinamarca',
    'Facatativá': 'Cundinamarca', 'Facatativa': 'Cundinamarca',
    'Chía': 'Cundinamarca', 'Chia': 'Cundinamarca',
    'Fusagasugá': 'Cundinamarca', 'Fusagasuga': 'Cundinamarca',
    'Mosquera': 'Cundinamarca', 'Madrid': 'Cundinamarca',
    'Girardot': 'Cundinamarca', 'La Mesa': 'Cundinamarca',
    'Tenjo': 'Cundinamarca', 'Cajicá': 'Cundinamarca', 'Cajica': 'Cundinamarca',
    'Tabio': 'Cundinamarca', 'Tocancipá': 'Cundinamarca', 'Tocancipa': 'Cundinamarca',
    'Sopó': 'Cundinamarca', 'Sopo': 'Cundinamarca',
    'Sibaté': 'Cundinamarca', 'Sibate': 'Cundinamarca',
    'La Calera': 'Cundinamarca', 'Cota': 'Cundinamarca',
    'Funza': 'Cundinamarca', 'Bojacá': 'Cundinamarca',
    # Risaralda
    'Pereira': 'Risaralda', 'Dosquebradas': 'Risaralda',
    'La Virginia': 'Risaralda', 'Santa Rosa de Cabal': 'Risaralda',
    # Caldas
    'Manizales': 'Caldas', 'La Dorada': 'Caldas', 'Chinchiná': 'Caldas',
    'Aguadas': 'Caldas', 'Anserma': 'Caldas', 'Manzanares': 'Caldas',
    'Neira': 'Caldas', 'Palestina': 'Caldas', 'Riosucio': 'Caldas',
    'Salamina': 'Caldas', 'Supía': 'Caldas', 'Supia': 'Caldas',
    'Villamaría': 'Caldas', 'Villamaria': 'Caldas',
    # Tolima
    'Ibagué': 'Tolima', 'Ibague': 'Tolima', 'Espinal': 'Tolima',
    'El Espinal': 'Tolima', 'Melgar': 'Tolima',
    'Alpujarra': 'Tolima', 'Ataco': 'Tolima', 'Chaparral': 'Tolima',
    'Flandes': 'Tolima', 'Honda': 'Tolima', 'Mariquita': 'Tolima',
    'Líbano': 'Tolima', 'Libano': 'Tolima', 'Purificación': 'Tolima',
    # Huila
    'Neiva': 'Huila', 'Pitalito': 'Huila', 'Garzón': 'Huila',
    'Garzon': 'Huila', 'La Plata': 'Huila',
    # Norte de Santander
    'Cúcuta': 'Norte de Santander', 'Cucuta': 'Norte de Santander',
    'Villa del Rosario': 'Norte de Santander', 'Ocaña': 'Norte de Santander',
    'Los Patios': 'Norte de Santander',
    # Nariño
    'Pasto': 'Nariño', 'Tumaco': 'Nariño', 'Ipiales': 'Nariño',
    'Túquerres': 'Nariño',
    # Meta
    'Villavicencio': 'Meta', 'Acacías': 'Meta', 'Acacias': 'Meta',
    # Córdoba
    'Montería': 'Córdoba', 'Monteria': 'Córdoba',
    'Cereté': 'Córdoba', 'Cerete': 'Córdoba', 'Lorica': 'Córdoba',
    'Ayapel': 'Córdoba', 'Sahagún': 'Córdoba', 'Sahagun': 'Córdoba',
    'Montelíbano': 'Córdoba', 'Montelibano': 'Córdoba',
    'Puerto Libertador': 'Córdoba', 'Tierralta': 'Córdoba',
    # Cesar
    'Valledupar': 'Cesar', 'Aguachica': 'Cesar',
    # Magdalena
    'Santa Marta': 'Magdalena', 'Ciénaga': 'Magdalena', 'Cienaga': 'Magdalena',
    # Quindío
    'Armenia': 'Quindío', 'Calarcá': 'Quindío', 'Calarca': 'Quindío',
    'Montenegro': 'Quindío',
    # Cauca
    'Popayán': 'Cauca', 'Popayan': 'Cauca',
    'Santander de Quilichao': 'Cauca',
    # La Guajira
    'Riohacha': 'La Guajira', 'Maicao': 'La Guajira',
    # Sucre
    'Sincelejo': 'Sucre', 'Corozal': 'Sucre',
    # Boyacá
    'Tunja': 'Boyacá', 'Duitama': 'Boyacá', 'Sogamoso': 'Boyacá',
    # Chocó
    'Quibdó': 'Chocó', 'Quibdo': 'Chocó',
    # Casanare
    'Yopal': 'Casanare',
    # Arauca
    'Arauca': 'Arauca',
    # Caquetá
    'Florencia': 'Caquetá',
    # Putumayo
    'Mocoa': 'Putumayo',
    # Amazonas
    'Leticia': 'Amazonas',
    # Vichada
    'Puerto Carreño': 'Vichada',
    # Guainía
    'Inírida': 'Guainía',
    # Guaviare
    'San José del Guaviare': 'Guaviare',
}


def _normalizar_ciudad(valor: str) -> str:
    if not valor:
        return ""
    v = str(valor).strip()
    v = unicodedata.normalize('NFKD', v).encode('ascii', 'ignore').decode('ascii').lower()
    v = v.replace(".", " ").replace("-", " ").replace("_", " ").replace(",", " ")
    v = re.sub(r"\s+", " ", v).strip()

    # Prefijos frecuentes en fuentes de datos
    for pref in ("municipio de ", "ciudad de ", "distrito de "):
        if v.startswith(pref):
            v = v[len(pref):].strip()

    # Equivalencias conocidas para evitar fragmentación
    if v in ("bogota d c", "bogota dc", "bogota distrito capital", "santa fe de bogota"):
        return "bogota"
    if v in ("medellin antioquia",):
        return "medellin"
    return v


_CIUDAD_DEPARTAMENTO_NORM: dict[str, str] = {
    _normalizar_ciudad(ciudad): depto
    for ciudad, depto in _CIUDAD_DEPARTAMENTO.items()
}


# Overrides para ciudades que Saint mapea incorrectamente en SACIUDAD.
# Se aplican ANTES del lookup en DB para corregir errores en la fuente.
_CIUDAD_DEPARTAMENTO_OVERRIDE: dict[str, str] = {
    'rionegro': 'Antioquia',  # SACIUDAD mapea Rionegro a Santander; la clínica es Rionegro ANT
}


def _ciudad_a_departamento(ciudad: str, db_name: str | None = None) -> str:
    if not ciudad:
        return 'Sin Departamento'
    c = ciudad.strip()
    if c in ('Sin Ciudad', 'Sin Identificar', ''):
        return 'Sin Departamento'

    # Overrides explícitos — mayor prioridad que la DB y el dict
    c_norm = _normalizar_ciudad(c)
    override = _CIUDAD_DEPARTAMENTO_OVERRIDE.get(c_norm)
    if override:
        return override

    if db_name:
        mapa_db = _mapa_ciudad_departamento_db(db_name)
        depto_db = mapa_db.get(c_norm)
        if depto_db:
            return depto_db

    if c in _CIUDAD_DEPARTAMENTO:
        return _CIUDAD_DEPARTAMENTO[c]

    if c_norm in ('sin ciudad', 'sin identificar', ''):
        return 'Sin Departamento'

    depto = _CIUDAD_DEPARTAMENTO_NORM.get(c_norm)
    if depto:
        return depto

    # Evita "regiones huérfanas": ciudades no mapeadas van al bucket común.
    return 'Sin Departamento'


class CarteraRegionesView(APIView):
    """
    GET /api/cartera/regiones/
    Cartera agrupada por departamento, con ranking por deuda total.
    Cada región desglosa sus ciudades y clientes.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        fecha = request.query_params.get('fecha')
        fecha_desde = request.query_params.get('fecha_desde')
        fecha_hasta = request.query_params.get('fecha_hasta')
        try:
            fh = _to_date(fecha or fecha_hasta, timezone.localdate())
            fd = _to_date(fecha_desde, date(2000, 1, 1))
            cartera = _consolidar_por_cliente(_cartera_cacheada(fh, fd))
            cartera = _aplicar_demo_mask_cartera_items(cartera)

            total_general = sum(float(c.get("total_deuda") or 0) for c in cartera)
            fh_str = cartera[0].get("fecha_corte", str(fh)) if cartera else str(fh)

            # Group by depto → ciudad → clientes
            # Keys are normalized (lowercase, no accents) to merge ortographic duplicates.
            # We track canonical display names separately (first seen wins).
            by_depto: dict = defaultdict(lambda: defaultdict(list))     # norm_depto → norm_ciudad → clients
            depto_display: dict[str, str] = {}   # norm_depto → display name
            ciudad_display: dict[str, str] = {}  # norm_ciudad → display name

            for c in cartera:
                ciudad_raw = (c.get("ciudad") or "Sin Ciudad").strip() or "Sin Ciudad"
                depto_raw  = (c.get("departamento") or _ciudad_a_departamento(ciudad_raw)).strip() or "Sin Departamento"

                norm_d = _normalizar_ciudad(depto_raw)
                norm_c = _normalizar_ciudad(ciudad_raw)

                depto_display.setdefault(norm_d, depto_raw)
                ciudad_display.setdefault(norm_c, ciudad_raw)

                by_depto[norm_d][norm_c].append(c)

            # Build result sorted by total_deuda desc
            result = []
            for norm_depto, ciudades_map in sorted(
                by_depto.items(),
                key=lambda kv: sum(
                    float(c.get("total_deuda") or 0)
                    for clientes in kv[1].values()
                    for c in clientes
                ),
                reverse=True,
            ):
                all_clientes = [c for cl in ciudades_map.values() for c in cl]
                total_deuda = sum(float(x.get("total_deuda") or 0) for x in all_clientes)
                vigente  = sum(float(x.get("vigente") or 0) for x in all_clientes)
                d1   = sum(float(x.get("dias_1_30")   or 0) for x in all_clientes)
                d31  = sum(float(x.get("dias_31_60")  or 0) for x in all_clientes)
                d61  = sum(float(x.get("dias_61_90")  or 0) for x in all_clientes)
                d91  = sum(float(x.get("dias_91_180") or 0) for x in all_clientes)
                d180 = sum(float(x.get("mas_180_dias") or 0) for x in all_clientes)
                mora_90 = d91 + d180

                # Cities sorted by deuda desc
                ciudades_out = []
                for norm_ciudad, clientes in sorted(
                    ciudades_map.items(),
                    key=lambda kv: sum(float(c.get("total_deuda") or 0) for c in kv[1]),
                    reverse=True,
                ):
                    ct   = sum(float(x.get("total_deuda") or 0) for x in clientes)
                    cv   = sum(float(x.get("vigente") or 0) for x in clientes)
                    c1   = sum(float(x.get("dias_1_30")   or 0) for x in clientes)
                    c31  = sum(float(x.get("dias_31_60")  or 0) for x in clientes)
                    c61  = sum(float(x.get("dias_61_90")  or 0) for x in clientes)
                    c91  = sum(float(x.get("dias_91_180") or 0) for x in clientes)
                    c180 = sum(float(x.get("mas_180_dias") or 0) for x in clientes)
                    ciudades_out.append({
                        "ciudad": ciudad_display.get(norm_ciudad, norm_ciudad),
                        "clientes_count": len(clientes),
                        "total_deuda": ct,
                        "vigente": cv,
                        "dias_1_30": c1,
                        "dias_31_60": c31,
                        "dias_61_90": c61,
                        "dias_91_mas": c91 + c180,
                        "total_vencida": c1 + c31 + c61 + c91 + c180,
                        "porcentaje": round(ct / total_general * 100, 2) if total_general > 0 else 0,
                        "clientes": [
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
                        ],
                    })

                result.append({
                    "departamento": depto_display.get(norm_depto, norm_depto),
                    "clientes_count": len(all_clientes),
                    "ciudades_count": len(ciudades_map),
                    "total_deuda": total_deuda,
                    "vigente": vigente,
                    "dias_1_30": d1,
                    "dias_31_60": d31,
                    "dias_61_90": d61,
                    "dias_91_mas": d91 + d180,
                    "total_vencida": d1 + d31 + d61 + d91 + d180,
                    "mora_90": mora_90,
                    "porcentaje": round(total_deuda / total_general * 100, 2) if total_general > 0 else 0,
                    "ciudades": ciudades_out,
                })

            for i, r in enumerate(result):
                r["ranking"] = i + 1

            resp = Response({"fecha_corte": fh_str, "regiones": result, "total_general": total_general})
            resp["Cache-Control"] = "private, max-age=60"
            return resp
        except Exception as e:
            logger.warning("CarteraRegionesView sin datos: %s", str(e))
            return Response({"fecha_corte": None, "regiones": [], "total_general": 0})


def _comercial_desde_snapshot(fecha_hasta):
    """
    Lee SnapCarteraLinea (PostgreSQL) y devuelve lista con el mismo formato
    que _consultar_cartera_saint. Retorna None si no hay snapshot reciente.
    """
    try:
        snap_fecha = (
            SnapCarteraLinea.objects
            .filter(fecha_corte__lte=fecha_hasta)
            .order_by('-fecha_corte')
            .values_list('fecha_corte', flat=True)
            .first()
        )
        if not snap_fecha:
            return None
        rows = list(
            SnapCarteraLinea.objects
            .filter(fecha_corte=snap_fecha)
            .order_by('-total_deuda')
            .values(
                'cliente_nit', 'cliente_nombre', 'cod_vend', 'vendedor', 'linea',
                'ciudad', 'convenio', 'vigente', 'dias_1_30', 'dias_31_60',
                'dias_61_90', 'dias_91_180', 'mas_180_dias', 'total_deuda', 'dias_mora_max',
            )
        )
        if not rows:
            return None
        result = []
        for r in rows:
            result.append({
                'fecha_corte':    str(snap_fecha),
                'cliente_nit':    r['cliente_nit'],
                'cliente_nombre': r['cliente_nombre'],
                'cod_vend':       r['cod_vend'] or '',
                'vendedor':       r['vendedor'] or 'Sin Línea',
                'linea':          r['linea'] or '',
                'ciudad':         r['ciudad'] or 'Sin Ciudad',
                'convenio':       r['convenio'] or '',
                'vigente':        float(r['vigente'] or 0),
                'dias_1_30':      float(r['dias_1_30'] or 0),
                'dias_31_60':     float(r['dias_31_60'] or 0),
                'dias_61_90':     float(r['dias_61_90'] or 0),
                'dias_91_180':    float(r['dias_91_180'] or 0),
                'mas_180_dias':   float(r['mas_180_dias'] or 0),
                'total_deuda':    float(r['total_deuda'] or 0),
                'dias_mora_max':  int(r['dias_mora_max'] or 0),
                'fuente_db':      'snapshot',
            })
        logger.info("Cartera líneas desde SnapCarteraLinea: %d registros, corte %s", len(result), snap_fecha)
        return result
    except Exception as exc:
        logger.warning("SnapCarteraLinea no disponible, fallback Saint: %s", exc)
        return None


class CarteraComercialView(APIView):
    """
    GET /api/cartera/comerciales/
    Retorna cartera agrupada por Línea de Producto (CodVend/SAVEND).
    Fuente primaria: SnapCarteraLinea (PostgreSQL). Fallback: Saint directo.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        fecha = request.query_params.get('fecha')
        fecha_desde = request.query_params.get('fecha_desde')
        fecha_hasta = request.query_params.get('fecha_hasta')
        try:
            fh = _to_date(fecha or fecha_hasta, timezone.localdate())
            fd = _to_date(fecha_desde, date(2000, 1, 1))
            cartera_raw = _comercial_desde_snapshot(fh) or _cartera_cacheada(fh, fd)
            cartera_raw = _aplicar_demo_mask_cartera_items(cartera_raw)

            # Agrupar por cod_vend (código de línea)
            by_linea: dict = defaultdict(list)
            for c in cartera_raw:
                clave = (c.get("cod_vend") or "00", c.get("vendedor") or "Sin Línea")
                by_linea[clave].append(c)

            total_general = sum(float(c.get("total_deuda") or 0) for c in cartera_raw)
            result = []
            for (cod_vend, linea_nombre), registros in sorted(
                by_linea.items(),
                key=lambda kv: sum(float(x.get("total_deuda") or 0) for x in kv[1]),
                reverse=True,
            ):
                total_deuda = sum(float(x.get("total_deuda") or 0) for x in registros)
                vigente = sum(float(x.get("vigente") or 0) for x in registros)
                d1   = sum(float(x.get("dias_1_30")   or 0) for x in registros)
                d31  = sum(float(x.get("dias_31_60")  or 0) for x in registros)
                d61  = sum(float(x.get("dias_61_90")  or 0) for x in registros)
                d91  = sum(float(x.get("dias_91_180") or 0) for x in registros)
                d180 = sum(float(x.get("mas_180_dias") or 0) for x in registros)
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
                    for x in sorted(registros, key=lambda r: float(r.get("total_deuda") or 0), reverse=True)
                ]
                result.append({
                    "vendedor": linea_nombre,   # campo heredado — contiene nombre de línea
                    "linea": linea_nombre,
                    "cod_vend": cod_vend,
                    "clientes_count": len(registros),
                    "total_deuda": total_deuda,
                    "vigente": vigente,
                    "dias_1_30": d1,
                    "dias_31_60": d31,
                    "dias_61_90": d61,
                    "dias_91_mas": d91 + d180,
                    "total_vencida": total_vencida,
                    "porcentaje": round((total_deuda / total_general * 100), 2) if total_general > 0 else 0,
                    "clientes": clientes_out,
                })

            resp = Response({"fecha_corte": fh, "comerciales": result, "lineas": result, "total_general": total_general})
            resp["Cache-Control"] = "private, max-age=60"
            return resp
        except Exception as e:
            logger.warning("CarteraComercialView sin datos: %s", str(e))
            return Response([])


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


class EnviarReporteCarteraView(APIView):
    """Dispara manualmente la generación y distribución del reporte de cartera."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from apps.reporteria.tasks import generar_reporte_cartera
        generar_reporte_cartera.delay()
        logger.info("Reporte cartera disparado manualmente por usuario=%s", request.user)
        return Response({"ok": True, "mensaje": "Generación de reporte iniciada. Llegará por correo en unos minutos."})


class DestinatariosCarteraView(APIView):
    """
    GET  /api/cartera/destinatarios/         → lista todos los destinatarios de cartera_vencimiento
    POST /api/cartera/destinatarios/         → crea un nuevo destinatario
    PATCH /api/cartera/destinatarios/<id>/   → activa o desactiva un destinatario existente
    DELETE /api/cartera/destinatarios/<id>/  → elimina un destinatario
    """
    permission_classes = [IsAuthenticated]

    _TIPO = "cartera_vencimiento"

    def get(self, request):
        qs = DestinatarioReporte.objects.filter(tipo_reporte=self._TIPO).order_by("destinatario")
        data = [
            {
                "id": str(d.id),
                "destinatario": d.destinatario,
                "rol": d.rol,
                "formato": d.formato,
                "activo": d.activo,
            }
            for d in qs
        ]
        return Response(data)

    def post(self, request):
        email = (request.data.get("destinatario") or "").strip().lower()
        rol   = (request.data.get("rol") or "").strip()
        if not email or "@" not in email:
            return Response({"error": "Correo inválido."}, status=400)
        if DestinatarioReporte.objects.filter(tipo_reporte=self._TIPO, destinatario=email).exists():
            return Response({"error": "Este correo ya está registrado."}, status=400)
        d = DestinatarioReporte.objects.create(
            tipo_reporte=self._TIPO,
            destinatario=email,
            rol=rol or "Sin rol",
            canal="email",
            formato="ambos",
            activo=True,
        )
        logger.info("Destinatario creado: %s por usuario=%s", email, request.user)
        return Response({"id": str(d.id), "destinatario": d.destinatario, "rol": d.rol, "activo": d.activo}, status=201)


class DestinatarioCarteraDetailView(APIView):
    permission_classes = [IsAuthenticated]

    _TIPO = "cartera_vencimiento"

    def _get(self, pk):
        try:
            return DestinatarioReporte.objects.get(id=pk, tipo_reporte=self._TIPO)
        except DestinatarioReporte.DoesNotExist:
            return None

    def patch(self, request, pk):
        d = self._get(pk)
        if not d:
            return Response({"error": "No encontrado."}, status=404)
        d.activo = not d.activo
        d.save(update_fields=["activo"])
        logger.info("Destinatario %s activo=%s por usuario=%s", d.destinatario, d.activo, request.user)
        return Response({"id": str(d.id), "destinatario": d.destinatario, "activo": d.activo})

    def delete(self, request, pk):
        d = self._get(pk)
        if not d:
            return Response({"error": "No encontrado."}, status=404)
        email = d.destinatario
        d.delete()
        logger.info("Destinatario eliminado: %s por usuario=%s", email, request.user)
        return Response(status=204)


class DashboardTesoreriaView(APIView):
    """Dashboard de tesorería directo a SQL Server (SAACXP + SAFACT)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        año = int(request.query_params.get("año") or request.query_params.get("anio") or datetime.now().year)
        mes = request.query_params.get("mes")
        tipo_proveedor = (request.query_params.get("tipo_proveedor") or "todos").strip().lower()
        mes_filtro = int(mes) if str(mes).isdigit() else None
        try:
            data = _tesoreria_cacheada(año, mes_filtro, tipo_proveedor)
            data = _aplicar_demo_mask_tesoreria(data)
            resp = Response(data)
            resp["Cache-Control"] = "private, max-age=60"
            return resp
        except Exception as e:
            logger.warning("DashboardTesoreriaView sin datos: %s", str(e))
            return Response({"error": "Sin datos disponibles", "message": str(e)}, status=200)


# ─── Grupos empresariales CRUD ────────────────────────────────────────────────

class GruposEmpresarialesView(APIView):
    """
    GET  /api/grupos-empresariales/      → lista todos los grupos con sus miembros
    POST /api/grupos-empresariales/      → crea un nuevo grupo
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        grupos = (
            GrupoEmpresarial.objects
            .prefetch_related('miembros')
            .order_by('peso', 'nombre')
        )
        data = []
        for g in grupos:
            data.append({
                "id": str(g.id),
                "nombre": g.nombre,
                "peso": g.peso,
                "activo": g.activo,
                "miembros": [
                    {
                        "id": str(m.id),
                        "nombre_cliente": m.nombre_cliente,
                        "activo": m.activo,
                    }
                    for m in g.miembros.order_by('nombre_cliente')
                ],
            })
        return Response(data)

    def post(self, request):
        nombre = (request.data.get("nombre") or "").strip()
        peso = request.data.get("peso", 99)
        if not nombre:
            return Response({"error": "El campo 'nombre' es requerido."}, status=400)
        if GrupoEmpresarial.objects.filter(nombre=nombre).exists():
            return Response({"error": "Ya existe un grupo con ese nombre."}, status=400)
        try:
            peso = int(peso)
        except (TypeError, ValueError):
            peso = 99
        g = GrupoEmpresarial.objects.create(nombre=nombre, peso=peso, activo=True)
        _invalidar_cache_grupos()
        logger.info("Grupo empresarial creado: %s por usuario=%s", nombre, request.user)
        return Response({
            "id": str(g.id),
            "nombre": g.nombre,
            "peso": g.peso,
            "activo": g.activo,
            "miembros": [],
        }, status=201)


class GrupoEmpresarialDetailView(APIView):
    """
    PATCH  /api/grupos-empresariales/<id>/   → actualiza nombre/peso/activo
    DELETE /api/grupos-empresariales/<id>/   → elimina grupo (y sus miembros en cascade)
    """
    permission_classes = [IsAuthenticated]

    def _get(self, pk):
        try:
            return GrupoEmpresarial.objects.get(pk=pk)
        except GrupoEmpresarial.DoesNotExist:
            return None

    def patch(self, request, pk):
        g = self._get(pk)
        if not g:
            return Response({"error": "No encontrado."}, status=404)
        fields = []
        if "nombre" in request.data:
            nuevo = request.data["nombre"].strip()
            if not nuevo:
                return Response({"error": "El nombre no puede estar vacío."}, status=400)
            if GrupoEmpresarial.objects.filter(nombre=nuevo).exclude(pk=pk).exists():
                return Response({"error": "Ya existe un grupo con ese nombre."}, status=400)
            g.nombre = nuevo
            fields.append("nombre")
        if "peso" in request.data:
            try:
                g.peso = int(request.data["peso"])
                fields.append("peso")
            except (TypeError, ValueError):
                pass
        if "activo" in request.data:
            g.activo = bool(request.data["activo"])
            fields.append("activo")
        if fields:
            g.save(update_fields=fields)
            _invalidar_cache_grupos()
        return Response({"id": str(g.id), "nombre": g.nombre, "peso": g.peso, "activo": g.activo})

    def delete(self, request, pk):
        g = self._get(pk)
        if not g:
            return Response({"error": "No encontrado."}, status=404)
        nombre = g.nombre
        g.delete()
        _invalidar_cache_grupos()
        logger.info("Grupo empresarial eliminado: %s por usuario=%s", nombre, request.user)
        return Response(status=204)


class MiembrosGrupoView(APIView):
    """
    POST   /api/grupos-empresariales/<id>/miembros/             → agrega un miembro
    DELETE /api/grupos-empresariales/<id>/miembros/<miembro_id>/ → elimina un miembro
    """
    permission_classes = [IsAuthenticated]

    def _get_grupo(self, pk):
        try:
            return GrupoEmpresarial.objects.get(pk=pk)
        except GrupoEmpresarial.DoesNotExist:
            return None

    def post(self, request, pk):
        g = self._get_grupo(pk)
        if not g:
            return Response({"error": "Grupo no encontrado."}, status=404)
        nombre_cliente = (request.data.get("nombre_cliente") or "").strip()
        if not nombre_cliente:
            return Response({"error": "El campo 'nombre_cliente' es requerido."}, status=400)
        m, created = MiembroGrupoEmpresarial.objects.get_or_create(
            grupo=g,
            nombre_cliente=nombre_cliente,
            defaults={"activo": True},
        )
        if not created:
            m.activo = True
            m.save(update_fields=["activo"])
        _invalidar_cache_grupos()
        logger.info("Miembro '%s' agregado a grupo '%s' por usuario=%s", nombre_cliente, g.nombre, request.user)
        return Response({"id": str(m.id), "nombre_cliente": m.nombre_cliente, "activo": m.activo}, status=201)

    def delete(self, request, pk, miembro_id):
        g = self._get_grupo(pk)
        if not g:
            return Response({"error": "Grupo no encontrado."}, status=404)
        try:
            m = MiembroGrupoEmpresarial.objects.get(pk=miembro_id, grupo=g)
        except MiembroGrupoEmpresarial.DoesNotExist:
            return Response({"error": "Miembro no encontrado."}, status=404)
        nombre = m.nombre_cliente
        m.delete()
        _invalidar_cache_grupos()
        logger.info("Miembro '%s' eliminado de grupo '%s' por usuario=%s", nombre, g.nombre, request.user)
        return Response(status=204)


# ── Saldo a favor ────────────────────────────────────────────────────────────


def _saldo_favor_desde_snapshot(fecha_hasta=None):
    """
    Devuelve la lista de saldos a favor para la fecha de corte más reciente
    disponible en SnapSaldoFavor. Agrega ORM-level: sin loops sobre filas.
    Retorna (fecha_corte, queryset) o (None, None) si no hay datos.
    """
    from django.utils import timezone as _tz
    fecha_hasta = fecha_hasta or _tz.localdate()
    snap_fecha = (
        SnapSaldoFavor.objects
        .filter(fecha_corte__lte=fecha_hasta)
        .order_by("-fecha_corte")
        .values_list("fecha_corte", flat=True)
        .first()
    )
    if not snap_fecha:
        return None, None
    qs = (
        SnapSaldoFavor.objects
        .filter(fecha_corte=snap_fecha)
        .order_by("-total_saldo_favor")
    )
    return snap_fecha, qs


def _saldo_favor_por_nit(nit: str, fecha_hasta=None):
    """
    Retorna el registro SnapSaldoFavor del NIT para la fecha más reciente, o None.
    """
    from django.utils import timezone as _tz
    fecha_hasta = fecha_hasta or _tz.localdate()
    return (
        SnapSaldoFavor.objects
        .filter(cliente_nit=nit, fecha_corte__lte=fecha_hasta)
        .order_by("-fecha_corte")
        .first()
    )


class SaldoFavorListView(APIView):
    """
    GET /api/cartera/saldo-favor/
    Devuelve todos los clientes con saldo a favor para la fecha de corte más reciente.

    Query params:
        fecha_hasta  YYYY-MM-DD (opcional, default: hoy)
        nit          filtrar por NIT específico

    Response:
        {
            "fecha_corte": "2026-04-20",
            "total_clientes": 12,
            "total_saldo_favor": 15000000.00,
            "clientes": [
                {
                    "cliente_nit": "...",
                    "cliente_nombre": "...",
                    "num_documentos": 3,
                    "total_saldo_favor": 1200000.00,
                    "saldo_neto": null
                },
                ...
            ]
        }
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.reporteria.api.serializers import SnapSaldoFavorSerializer
        from django.db.models import Sum

        fecha_hasta_str = request.query_params.get("fecha_hasta")
        nit_filtro = request.query_params.get("nit", "").strip()

        fecha_hasta = None
        if fecha_hasta_str:
            try:
                from datetime import date as _date
                fecha_hasta = _date.fromisoformat(fecha_hasta_str)
            except ValueError:
                return Response({"error": "fecha_hasta inválida, use YYYY-MM-DD."}, status=400)

        snap_fecha, qs = _saldo_favor_desde_snapshot(fecha_hasta)
        if not snap_fecha:
            return Response({
                "fecha_corte": None,
                "total_clientes": 0,
                "total_saldo_favor": 0,
                "clientes": [],
            })

        if nit_filtro:
            qs = qs.filter(cliente_nit=nit_filtro)

        # Sumar totales a nivel ORM (no traer filas a Python)
        agg = qs.aggregate(
            total_sf=Sum("total_saldo_favor"),
            total_docs=Sum("num_documentos"),
        )

        # Construir cartera_map para saldo_neto: {nit: total_deuda}
        cartera_map = {}
        try:
            from apps.reporteria.models import SnapCarteraLinea as _SCL
            from django.db.models import Sum as _Sum
            snap_cartera_fecha = (
                SnapCarteraLinea.objects
                .filter(fecha_corte__lte=snap_fecha)
                .order_by("-fecha_corte")
                .values_list("fecha_corte", flat=True)
                .first()
            )
            if snap_cartera_fecha:
                cartera_map = dict(
                    SnapCarteraLinea.objects
                    .filter(fecha_corte=snap_cartera_fecha)
                    .values("cliente_nit")
                    .annotate(td=_Sum("total_deuda"))
                    .values_list("cliente_nit", "td")
                )
        except Exception:
            pass

        serializer = SnapSaldoFavorSerializer(
            qs, many=True, context={"cartera_map": cartera_map}
        )
        return Response({
            "fecha_corte": str(snap_fecha),
            "total_clientes": qs.count(),
            "total_saldo_favor": float(agg["total_sf"] or 0),
            "clientes": serializer.data,
        })


class SaldoFavorClienteView(APIView):
    """
    GET /api/cartera/saldo-favor/<nit>/
    Retorna el saldo a favor del NIT especificado para la fecha más reciente.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, nit):
        from apps.reporteria.api.serializers import SnapSaldoFavorSerializer

        fecha_hasta_str = request.query_params.get("fecha_hasta")
        fecha_hasta = None
        if fecha_hasta_str:
            try:
                from datetime import date as _date
                fecha_hasta = _date.fromisoformat(fecha_hasta_str)
            except ValueError:
                return Response({"error": "fecha_hasta inválida, use YYYY-MM-DD."}, status=400)

        obj = _saldo_favor_por_nit(nit, fecha_hasta)
        if not obj:
            return Response({
                "cliente_nit": nit,
                "fecha_corte": None,
                "total_saldo_favor": 0,
                "num_documentos": 0,
                "saldo_neto": None,
            })

        serializer = SnapSaldoFavorSerializer(obj)
        return Response(serializer.data)


# ──────────────────────────────────────────────────────────────────────────────
# TABLERO POR COMERCIAL / ASESOR
# ──────────────────────────────────────────────────────────────────────────────

def _asesor_para_linea(asesor_maxilo: str, asesor_ortopedia: str, linea: str) -> str:
    """Devuelve el asesor que corresponde a la línea según nombre de línea."""
    if 'ortoped' in linea.lower() and asesor_ortopedia:
        return asesor_ortopedia
    return asesor_maxilo or asesor_ortopedia or ''


class CarteraPorAsesorView(APIView):
    """
    GET /api/cartera/asesores/
    Retorna cartera agrupada por asesor comercial (desde SnapAsesor + SnapCarteraLinea).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from collections import defaultdict

        fecha = (
            request.query_params.get('fecha')
            or request.query_params.get('fecha_hasta')
        )
        fh = _to_date(fecha, timezone.localdate())

        # ─── Cargar SnapCarteraLinea ────────────────────────────────────────
        lineas_qs = SnapCarteraLinea.objects.filter(fecha_corte=fh)
        if not lineas_qs.exists():
            ultima = (
                SnapCarteraLinea.objects
                .order_by('-fecha_corte')
                .values_list('fecha_corte', flat=True)
                .first()
            )
            if ultima:
                lineas_qs = SnapCarteraLinea.objects.filter(fecha_corte=ultima)
                fh = ultima

        # ─── Cargar SnapAsesor ──────────────────────────────────────────────
        asesores_qs = SnapAsesor.objects.filter(fecha_corte=fh)
        if not asesores_qs.exists():
            ultima_a = (
                SnapAsesor.objects
                .order_by('-fecha_corte')
                .values_list('fecha_corte', flat=True)
                .first()
            )
            if ultima_a:
                asesores_qs = SnapAsesor.objects.filter(fecha_corte=ultima_a)

        asesor_map = {
            a.cliente_nit: {'maxilo': a.asesor_maxilo, 'ortopedia': a.asesor_ortopedia}
            for a in asesores_qs
        }

        # ─── Agregar por asesor ─────────────────────────────────────────────
        buckets: dict = defaultdict(lambda: {
            'lineas': set(),
            'clientes': {},
            'total_deuda': 0.0, 'vigente': 0.0,
            'dias_1_30': 0.0, 'dias_31_60': 0.0, 'dias_61_90': 0.0,
            'dias_91_180': 0.0, 'mas_180_dias': 0.0,
            'total_vencida': 0.0, 'mora_90': 0.0,
        })

        total_general = 0.0

        for row in lineas_qs:
            nit  = row.cliente_nit
            info = asesor_map.get(nit, {})
            nombre = _asesor_para_linea(
                info.get('maxilo', ''), info.get('ortopedia', ''), row.linea or ''
            ) or 'Sin asesor asignado'

            b = buckets[nombre]
            b['lineas'].add(row.linea or 'Sin línea')

            td      = float(row.total_deuda   or 0)
            vig     = float(row.vigente        or 0)
            d130    = float(row.dias_1_30      or 0)
            d3160   = float(row.dias_31_60     or 0)
            d6190   = float(row.dias_61_90     or 0)
            d91180  = float(row.dias_91_180    or 0)
            d180    = float(row.mas_180_dias   or 0)

            b['total_deuda']  += td
            b['vigente']      += vig
            b['dias_1_30']    += d130
            b['dias_31_60']   += d3160
            b['dias_61_90']   += d6190
            b['dias_91_180']  += d91180
            b['mas_180_dias'] += d180
            b['total_vencida']+= d130 + d3160 + d6190 + d91180 + d180
            b['mora_90']      += d91180 + d180
            total_general     += td

            if nit not in b['clientes']:
                b['clientes'][nit] = {
                    'cliente_nit':    nit,
                    'cliente_nombre': row.cliente_nombre,
                    'ciudad':         row.ciudad or '',
                    'total_deuda': 0.0, 'vigente': 0.0,
                    'dias_91_180': 0.0, 'mas_180_dias': 0.0,
                    'dias_mora_max': 0,
                }
            c = b['clientes'][nit]
            c['total_deuda']  += td
            c['vigente']      += vig
            c['dias_91_180']  += d91180
            c['mas_180_dias'] += d180
            c['dias_mora_max'] = max(c['dias_mora_max'], row.dias_mora_max or 0)

        # ─── Construir resultado ordenado por cartera desc ──────────────────
        result = []
        for nombre, b in sorted(buckets.items(), key=lambda x: -x[1]['total_deuda']):
            pct = round(b['total_deuda'] / total_general * 100, 2) if total_general else 0
            clientes_list = sorted(b['clientes'].values(), key=lambda c: -c['total_deuda'])
            result.append({
                'asesor':          nombre,
                'clientes_count':  len(b['clientes']),
                'lineas':          sorted(b['lineas']),
                'total_deuda':     round(b['total_deuda'],   2),
                'vigente':         round(b['vigente'],        2),
                'total_vencida':   round(b['total_vencida'],  2),
                'mora_90':         round(b['mora_90'],         2),
                'porcentaje':      pct,
                'clientes':        clientes_list,
            })

        resp = Response({
            'fecha_corte':   str(fh),
            'asesores':      result,
            'total_general': round(total_general, 2),
        })
        resp['Cache-Control'] = 'private, max-age=60'
        return resp
