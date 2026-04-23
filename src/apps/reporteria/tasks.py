import logging
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from pathlib import Path

import pandas as pd
from celery import shared_task
from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from apps.reporteria.distribuidores.email import enviar_email_con_adjunto
from apps.reporteria.distribuidores.whatsapp import enviar_whatsapp_con_retry
from apps.reporteria.etl.asesor import ETLAsesor
from apps.reporteria.etl.bancos import ETLBancos
from apps.reporteria.etl.cartera import ETLCartera
from apps.reporteria.etl.cartera_lineas import ETLCarteraLineas
from apps.reporteria.etl.facturas import ETLFacturas
from apps.reporteria.etl.saldo_favor import ETLSaldoFavor
from apps.reporteria.etl.tesoreria import ETLTesoreria
from apps.reporteria.generadores.excel import generar_excel
from apps.reporteria.generadores.pdf import generar_pdf
from apps.reporteria.models import DestinatarioReporte, LogEnvio, MetaSincronizacion, SnapBancos, SnapCartera

logger = logging.getLogger(__name__)


@shared_task(bind=True, queue="etl")
def etl_bancos(self):
    if ETLBancos().ejecutar():
        generar_reporte_bancos.delay()


@shared_task(bind=True, queue="etl")
def etl_cartera(self):
    if ETLCartera().ejecutar():
        generar_reporte_cartera.delay()


@shared_task(bind=True, queue="etl")
def etl_cartera_lineas(self):
    ETLCarteraLineas().ejecutar()


@shared_task(bind=True, queue="etl")
def etl_tesoreria(self, anio=None):
    ETLTesoreria().ejecutar(anio=anio)


@shared_task(bind=True, queue="etl")
def etl_facturas(self):
    ETLFacturas().ejecutar()


@shared_task(bind=True, queue="etl")
def etl_saldo_favor(self):
    ETLSaldoFavor().ejecutar()


@shared_task(bind=True, queue="etl")
def etl_asesor(self):
    ETLAsesor().ejecutar()


def _totales_bancos(rows):
    """Calcula totales consolidados a partir de las filas ya enriquecidas de bancos."""
    t_ingresos = Decimal("0")
    t_identificados = Decimal("0")
    t_no_identificados = Decimal("0")
    t_tx = 0
    bancos_con_diferencia = 0
    for row in rows:
        t_ingresos += Decimal(str(row.get("total_ingresos") or 0))
        t_identificados += Decimal(str(row.get("identificados") or 0))
        t_no_identificados += Decimal(str(row.get("no_identificados") or 0))
        t_tx += int(row.get("cant_transacciones") or 0)
        if row.get("flag_cuadre"):
            bancos_con_diferencia += 1

    pct_id = int(t_identificados / t_ingresos * 100) if t_ingresos else 0
    return {
        "total_ingresos_fmt": _fmt_moneda(t_ingresos),
        "identificados_fmt": _fmt_moneda(t_identificados),
        "no_identificados_fmt": _fmt_moneda(t_no_identificados),
        "pct_identificados": pct_id,
        "pct_no_identificados": 100 - pct_id,
        "total_transacciones": t_tx,
        "num_bancos": len(rows),
        "bancos_con_diferencia": bancos_con_diferencia,
    }


@shared_task(queue="default")
def generar_reporte_bancos():
    fecha = timezone.localdate() - timedelta(days=1)
    data = construir_rows_reporte_bancos(fecha)
    if not data:
        logger.info("No hay datos de bancos para fecha_corte=%s", fecha)
        return
    # Enriquecer filas con formato de moneda
    rows = []
    for row in data:
        rows.append({
            **row,
            "total_ingresos_fmt": _fmt_moneda(row.get("total_ingresos")),
            "identificados_fmt": _fmt_moneda(row.get("identificados")),
            "no_identificados_fmt": _fmt_moneda(row.get("no_identificados")),
        })
    totales = _totales_bancos(data)
    meta = MetaSincronizacion.objects.filter(pipeline_nombre="etl_bancos").first()
    output = Path("reportes") / str(fecha) / "bancos.pdf"
    pdf_path = generar_pdf(
        "reportes/bancos.html",
        {
            "rows": rows,
            "totales": totales,
            "fecha_corte": fecha,
            "periodo_texto": f"Día anterior ({fecha})",
            "ultima_sincronizacion": meta.ultima_ejecucion_ok if meta else None,
        },
        output,
    )
    # La distribución por correo es exclusiva del reporte de cartera.
    logger.info("Reporte bancos generado en %s (sin distribución por email)", pdf_path)


def _context_desde_saint_directo(fecha):
    """
    Fallback: lee cartera en vivo desde Saint cuando no hay snapshot en BD.
    Devuelve (rows, totales) con el mismo formato que construir_context_cartera.
    """
    from apps.reporteria.api.views import (
        _consultar_cartera_saint,
        _consolidar_por_cliente,
    )
    from datetime import date as _date

    raw = _consultar_cartera_saint(fecha)
    consolidado = _consolidar_por_cliente(raw)
    if not consolidado:
        return [], {}

    umbrales = _umbrales_riesgo_cartera()
    t_total = Decimal("0"); t_vigente = Decimal("0")
    t_1_30  = Decimal("0"); t_31_60  = Decimal("0")
    t_61_90 = Decimal("0"); t_91_180 = Decimal("0"); t_mas_180 = Decimal("0")
    num_criticos = 0
    rows = []
    for r in sorted(consolidado, key=lambda x: -(x.get("total_deuda") or 0)):
        # Normalizar fecha ultima_factura (puede venir como string o date)
        uf_raw = r.get("ultima_factura")
        if isinstance(uf_raw, str):
            try:
                uf = _date.fromisoformat(uf_raw)
            except ValueError:
                uf = None
        else:
            uf = uf_raw
        dias_sin_pago = (fecha - uf).days if uf else None
        riesgo = _clasificar_riesgo(r, **umbrales)
        if riesgo in ("critico", "alto"):
            num_criticos += 1
        t_total   += Decimal(str(r.get("total_deuda", 0) or 0))
        t_vigente += Decimal(str(r.get("vigente", 0) or 0))
        t_1_30    += Decimal(str(r.get("dias_1_30", 0) or 0))
        t_31_60   += Decimal(str(r.get("dias_31_60", 0) or 0))
        t_61_90   += Decimal(str(r.get("dias_61_90", 0) or 0))
        t_91_180  += Decimal(str(r.get("dias_91_180", 0) or 0))
        t_mas_180 += Decimal(str(r.get("mas_180_dias", 0) or 0))
        rows.append({
            **r,
            "riesgo": riesgo,
            "dias_sin_pago": dias_sin_pago,
            "total_deuda_fmt":    _fmt_moneda(r.get("total_deuda")),
            "vigente_fmt":        _fmt_moneda(r.get("vigente")),
            "dias_1_30_fmt":      _fmt_moneda(r.get("dias_1_30")),
            "dias_31_60_fmt":     _fmt_moneda(r.get("dias_31_60")),
            "dias_61_90_fmt":     _fmt_moneda(r.get("dias_61_90")),
            "dias_91_180_fmt":    _fmt_moneda(r.get("dias_91_180")),
            "mas_180_dias_fmt":   _fmt_moneda(r.get("mas_180_dias")),
        })
    t_vencida = t_1_30 + t_31_60 + t_61_90 + t_91_180 + t_mas_180
    t_critica = t_91_180 + t_mas_180
    totales = {
        "num_clientes": len(rows), "num_criticos": num_criticos,
        "total_deuda_fmt": _fmt_moneda(t_total),
        "vigente_fmt":     _fmt_moneda(t_vigente),
        "vencida_fmt":     _fmt_moneda(t_vencida),
        "critica_fmt":     _fmt_moneda(t_critica),
        "dias_1_30_fmt":   _fmt_moneda(t_1_30),
        "dias_31_60_fmt":  _fmt_moneda(t_31_60),
        "dias_61_90_fmt":  _fmt_moneda(t_61_90),
        "dias_91_180_fmt": _fmt_moneda(t_91_180),
        "mas_180_fmt":     _fmt_moneda(t_mas_180),
        "pct_vigente": _pct(t_vigente, t_total), "pct_vencida": _pct(t_vencida, t_total),
        "pct_1_30":    _pct(t_1_30,   t_total),  "pct_31_60":   _pct(t_31_60,  t_total),
        "pct_61_90":   _pct(t_61_90,  t_total),  "pct_91_180":  _pct(t_91_180, t_total),
        "pct_mas_180": _pct(t_mas_180, t_total),
    }
    return rows, totales


@shared_task(queue="default")
def generar_reporte_cartera():
    fecha = timezone.localdate() - timedelta(days=1)

    # 1. Intentar snapshot en BD
    rows, totales = construir_context_cartera(fecha)

    # 2. Si no hay snapshot de ayer, buscar el más reciente
    if not rows:
        fecha_snap = (
            SnapCartera.objects.order_by("-fecha_corte")
            .values_list("fecha_corte", flat=True)
            .first()
        )
        if fecha_snap:
            logger.info("Sin snapshot de ayer (%s), usando fecha_corte=%s", fecha, fecha_snap)
            fecha = fecha_snap
            rows, totales = construir_context_cartera(fecha)

    # 3. Si aún no hay datos, leer directo de Saint
    if not rows:
        logger.info("Sin snapshots en BD, consultando Saint en vivo para fecha=%s", fecha)
        try:
            rows, totales = _context_desde_saint_directo(fecha)
        except Exception as exc:
            logger.error("generar_reporte_cartera: fallo consulta Saint: %s", exc)
            return

    if not rows:
        logger.warning("generar_reporte_cartera: sin datos disponibles, abortando.")
        return
    meta = MetaSincronizacion.objects.filter(pipeline_nombre="etl_cartera").first()
    umbrales = _umbrales_riesgo_cartera()
    output_pdf = Path("reportes") / str(fecha) / "cartera.pdf"
    pdf_path = generar_pdf(
        "reportes/cartera.html",
        {
            "rows": rows,
            "totales": totales,
            "fecha_corte": fecha,
            "ultima_sincronizacion": meta.ultima_ejecucion_ok if meta else None,
            "umbrales": umbrales,
        },
        output_pdf,
    )
    _COLS_EXCEL = [
        "cliente_nit", "cliente_nombre",
        "vigente", "dias_1_30", "dias_31_60", "dias_61_90",
        "dias_91_180", "mas_180_dias", "total_deuda", "ultima_factura",
    ]
    df = pd.DataFrame([{k: r[k] for k in _COLS_EXCEL} for r in rows])
    output_excel = Path("reportes") / str(fecha) / "cartera.xlsx"
    excel_path = generar_excel(df, output_excel)
    resumen = _resumen_cartera_desde_datos(rows, totales, fecha)
    distribuir_reporte.delay("cartera_vencimiento", pdf_path, resumen, excel_path)


_ASUNTO_REPORTE = {
    "cartera_vencimiento": "Reporte de Cartera por Vencimiento \u2014 RP Dental",
    "bancos_diario": "Reporte Diario de Bancos \u2014 RP Dental",
}


@shared_task(queue="notificaciones")
def distribuir_reporte(tipo_reporte, pdf_path, resumen, excel_path=None):
    destinatarios = list(DestinatarioReporte.objects.filter(tipo_reporte=tipo_reporte, activo=True))
    if not destinatarios:
        logger.warning("No hay destinatarios activos para tipo_reporte=%s", tipo_reporte)
        return

    asunto = _ASUNTO_REPORTE.get(tipo_reporte, f"Reporte {tipo_reporte} \u2014 RP Dental")

    # ── Agrupar destinatarios de email en un único envío ────────────────────
    email_dest = [
        d for d in destinatarios
        if d.canal == "email" or getattr(settings, "NOTIFICATIONS_EMAIL_ONLY", False)
    ]
    if email_dest:
        correos = [
            d.destinatario if "@" in d.destinatario else settings.ADMIN_EMAIL
            for d in email_dest
        ]
        archivos = [pdf_path]
        if excel_path and any(d.formato in {"excel", "ambos"} for d in email_dest):
            archivos.append(excel_path)
        try:
            enviar_email_con_adjunto(correos, asunto, resumen, archivos)
            logger.info(
                "Email reporte=%s enviado a %s destinatarios: %s",
                tipo_reporte, len(correos), correos,
            )
            for d in email_dest:
                LogEnvio.objects.create(
                    tipo_reporte=tipo_reporte,
                    canal="email",
                    destinatario=d.destinatario,
                    estado="ok",
                    detalle=f"Envío conjunto a: {', '.join(correos)}",
                    archivo=pdf_path,
                )
        except Exception as exc:
            logger.exception("Error enviando email reporte=%s: %s", tipo_reporte, exc)
            for d in email_dest:
                LogEnvio.objects.create(
                    tipo_reporte=tipo_reporte,
                    canal="email",
                    destinatario=d.destinatario,
                    estado="error",
                    detalle=str(exc),
                    archivo=pdf_path,
                )

    # ── WhatsApp: un envío por destinatario ──────────────────────────────────
    for d in destinatarios:
        if d.canal != "email" and not getattr(settings, "NOTIFICATIONS_EMAIL_ONLY", False):
            enviar_reporte_a_destinatario.delay(
                tipo_reporte=tipo_reporte,
                destinatario_id=str(d.id),
                pdf_path=pdf_path,
                resumen=resumen,
                excel_path=excel_path,
            )


def construir_resumen_bancos(fecha_corte):
    rows = construir_rows_reporte_bancos(fecha_corte)
    if not rows:
        return f"Reporte diario de bancos sin datos para {fecha_corte}."

    total_ingresos = Decimal("0")
    total_identificados = Decimal("0")
    total_no_identificados = Decimal("0")
    total_tx = 0

    lines = [f"Reporte diario de bancos - Fecha corte: {fecha_corte}", "", "Totales por banco:"]
    for row in rows:
        total_ingresos += row["total_ingresos"]
        total_identificados += row["identificados"]
        total_no_identificados += row["no_identificados"]
        total_tx += row["cant_transacciones"]
        lines.append(
            "- "
            f"{row['banco']}: ingresos={row['total_ingresos']}, "
            f"identificados={row['identificados']}, "
            f"no_identificados={row['no_identificados']}, "
            f"tx_no_identificadas={row['no_identificados_transacciones']}, "
            f"transacciones={row['cant_transacciones']}"
        )

    lines.extend(
        [
            "",
            "Resumen consolidado:",
            f"- Total ingresos: {total_ingresos}",
            f"- Total identificados: {total_identificados}",
            f"- Total no identificados: {total_no_identificados}",
            f"- Total transacciones: {total_tx}",
        ]
    )
    return "\n".join(lines)


def _fmt_moneda(value):
    """Formatea un valor decimal como moneda colombiana: $1.200.000"""
    try:
        v = Decimal(str(value or 0))
        return f"${v:,.0f}"
    except Exception:
        return "$0"


def _pct(parte, total):
    """Retorna porcentaje con un decimal como string."""
    try:
        p = Decimal(str(parte or 0))
        t = Decimal(str(total or 0))
        if not t:
            return "0.0"
        return f"{(p / t * 100):.1f}"
    except Exception:
        return "0.0"


# Días representativos de cada bucket (límite inferior del rango).
# mas_180_dias usa 181 para quedar siempre por encima del umbral crítico default=180.
_BUCKET_DIAS = [
    ("mas_180_dias", 181),
    ("dias_91_180",  91),
    ("dias_61_90",   61),
    ("dias_31_60",   31),
    ("dias_1_30",     1),
    ("vigente",       0),
]


def _umbrales_riesgo_cartera():
    """
    Lee los umbrales de riesgo desde ConfigUmbral (admin Unfold → editable sin deploy).
    Fallback a valores seguros si los registros no existen todavía.
    Nombres esperados: cartera_riesgo_critico_dias, cartera_riesgo_alto_dias, cartera_riesgo_medio_dias
    """
    defaults = {"dias_critico": 180, "dias_alto": 90, "dias_medio": 60}
    try:
        from apps.reporteria.models import ConfigUmbral
        configs = {
            c["nombre"]: int(c["valor"])
            for c in ConfigUmbral.objects.filter(
                nombre__in=[
                    "cartera_riesgo_critico_dias",
                    "cartera_riesgo_alto_dias",
                    "cartera_riesgo_medio_dias",
                ],
                activo=True,
            ).values("nombre", "valor")
        }
        defaults["dias_critico"] = configs.get("cartera_riesgo_critico_dias", defaults["dias_critico"])
        defaults["dias_alto"]    = configs.get("cartera_riesgo_alto_dias",    defaults["dias_alto"])
        defaults["dias_medio"]   = configs.get("cartera_riesgo_medio_dias",   defaults["dias_medio"])
    except Exception:
        pass
    return defaults


def _clasificar_riesgo(row, dias_critico, dias_alto, dias_medio):
    """
    Clasifica el riesgo del cliente según el bucket de mayor vencimiento con saldo.
    Los umbrales determinan a partir de cuántos días se escala el riesgo.
    """
    for campo, dias in _BUCKET_DIAS:
        if Decimal(str(row.get(campo, 0) or 0)) > 0:
            if dias >= dias_critico:
                return "critico"
            if dias >= dias_alto:
                return "alto"
            if dias >= dias_medio:
                return "medio"
            return "ok"
    return "ok"


def construir_context_cartera(fecha):
    """Devuelve (rows_enriquecidas, totales) para el reporte de cartera."""
    qs = (
        SnapCartera.objects.filter(fecha_corte=fecha)
        .order_by("-total_deuda")
        .values(
            "cliente_nit", "cliente_nombre",
            "vigente", "dias_1_30", "dias_31_60", "dias_61_90",
            "dias_91_180", "mas_180_dias", "total_deuda", "ultima_factura",
        )
    )
    data = list(qs)
    if not data:
        return [], {}

    umbrales = _umbrales_riesgo_cartera()

    # Acumuladores
    t_total = Decimal("0")
    t_vigente = Decimal("0")
    t_1_30 = Decimal("0")
    t_31_60 = Decimal("0")
    t_61_90 = Decimal("0")
    t_91_180 = Decimal("0")
    t_mas_180 = Decimal("0")
    num_criticos = 0

    rows = []
    for r in data:
        riesgo = _clasificar_riesgo(r, **umbrales)
        if riesgo in ("critico", "alto"):
            num_criticos += 1
        t_total += Decimal(str(r["total_deuda"] or 0))
        t_vigente += Decimal(str(r["vigente"] or 0))
        t_1_30 += Decimal(str(r["dias_1_30"] or 0))
        t_31_60 += Decimal(str(r["dias_31_60"] or 0))
        t_61_90 += Decimal(str(r["dias_61_90"] or 0))
        t_91_180 += Decimal(str(r["dias_91_180"] or 0))
        t_mas_180 += Decimal(str(r["mas_180_dias"] or 0))
        uf = r.get("ultima_factura")
        dias_sin_pago = (fecha - uf).days if uf else None
        rows.append({
            **r,
            "riesgo": riesgo,
            "dias_sin_pago": dias_sin_pago,
            "total_deuda_fmt": _fmt_moneda(r["total_deuda"]),
            "vigente_fmt": _fmt_moneda(r["vigente"]),
            "dias_1_30_fmt": _fmt_moneda(r["dias_1_30"]),
            "dias_31_60_fmt": _fmt_moneda(r["dias_31_60"]),
            "dias_61_90_fmt": _fmt_moneda(r["dias_61_90"]),
            "dias_91_180_fmt": _fmt_moneda(r["dias_91_180"]),
            "mas_180_dias_fmt": _fmt_moneda(r["mas_180_dias"]),
        })

    t_vencida = t_1_30 + t_31_60 + t_61_90 + t_91_180 + t_mas_180
    t_critica = t_91_180 + t_mas_180

    totales = {
        "num_clientes": len(rows),
        "num_criticos": num_criticos,
        "total_deuda_fmt": _fmt_moneda(t_total),
        "vigente_fmt": _fmt_moneda(t_vigente),
        "vencida_fmt": _fmt_moneda(t_vencida),
        "critica_fmt": _fmt_moneda(t_critica),
        "dias_1_30_fmt": _fmt_moneda(t_1_30),
        "dias_31_60_fmt": _fmt_moneda(t_31_60),
        "dias_61_90_fmt": _fmt_moneda(t_61_90),
        "dias_91_180_fmt": _fmt_moneda(t_91_180),
        "mas_180_fmt": _fmt_moneda(t_mas_180),
        "pct_vigente": _pct(t_vigente, t_total),
        "pct_vencida": _pct(t_vencida, t_total),
        "pct_1_30": _pct(t_1_30, t_total),
        "pct_31_60": _pct(t_31_60, t_total),
        "pct_61_90": _pct(t_61_90, t_total),
        "pct_91_180": _pct(t_91_180, t_total),
        "pct_mas_180": _pct(t_mas_180, t_total),
    }
    return rows, totales


def _resumen_cartera_desde_datos(rows, totales, fecha):
    """Construye el cuerpo HTML del correo de cartera."""
    criticos = [r for r in rows if r["riesgo"] in ("critico", "alto")]

    # ── Filas de clientes en riesgo ─────────────────────────────────────────
    risk_rows = ""
    for r in criticos[:20]:
        bg   = "#ef4444" if r["riesgo"] == "critico" else "#f97316"
        lbl  = "CRÍTICO"  if r["riesgo"] == "critico" else "ALTO"
        risk_rows += (
            f'<tr>'
            f'<td style="padding:7px 12px;border-bottom:1px solid #f1f5f9;font-size:12px;">{r["cliente_nombre"]}</td>'
            f'<td style="padding:7px 12px;border-bottom:1px solid #f1f5f9;font-size:12px;text-align:right;font-weight:bold;">{r["total_deuda_fmt"]}</td>'
            f'<td style="padding:7px 12px;border-bottom:1px solid #f1f5f9;text-align:center;">'
            f'<span style="background:{bg};color:white;padding:2px 8px;border-radius:3px;font-size:10px;font-weight:bold;">{lbl}</span>'
            f'</td>'
            f'</tr>'
        )
    if not risk_rows:
        risk_rows = '<tr><td colspan="3" style="padding:12px;color:#64748b;text-align:center;font-size:12px;">Sin clientes en riesgo alto o cr&#237;tico.</td></tr>'

    # ── Filas de aging con barra de progreso ────────────────────────────────
    aging_data = [
        ("Vigente",          totales["vigente_fmt"],     totales["pct_vigente"],  "#22c55e"),
        ("1 &#8211; 30 d",   totales["dias_1_30_fmt"],   totales["pct_1_30"],     "#84cc16"),
        ("31 &#8211; 60 d",  totales["dias_31_60_fmt"],  totales["pct_31_60"],    "#eab308"),
        ("61 &#8211; 90 d",  totales["dias_61_90_fmt"],  totales["pct_61_90"],    "#f97316"),
        ("91 &#8211; 180 d", totales["dias_91_180_fmt"], totales["pct_91_180"],   "#ef4444"),
        ("+180 d",           totales["mas_180_fmt"],     totales["pct_mas_180"],  "#991b1b"),
    ]
    aging_rows = ""
    for label, monto, pct, color in aging_data:
        bar = max(float(pct) if pct else 0, 1)
        aging_rows += (
            f'<tr>'
            f'<td style="padding:6px 12px;border-bottom:1px solid #f8fafc;font-size:12px;white-space:nowrap;color:#374151;">{label}</td>'
            f'<td style="padding:6px 12px;border-bottom:1px solid #f8fafc;font-size:12px;font-weight:bold;text-align:right;color:#172b4d;">{monto}</td>'
            f'<td style="padding:6px 12px;border-bottom:1px solid #f8fafc;width:130px;">'
            f'<div style="background:#e2e8f0;border-radius:4px;height:8px;">'
            f'<div style="background:{color};height:8px;border-radius:4px;width:{bar:.1f}%;"></div>'
            f'</div></td>'
            f'<td style="padding:6px 12px;border-bottom:1px solid #f8fafc;font-size:11px;color:#94a3b8;text-align:right;">{pct}%</td>'
            f'</tr>'
        )

    fecha_fmt = fecha.strftime("%d/%m/%Y") if hasattr(fecha, "strftime") else str(fecha)

    return f"""\
<!DOCTYPE html>
<html lang="es">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Reporte de Cartera</title></head>
<body style="margin:0;padding:0;background:#f1f5f9;font-family:Arial,Helvetica,sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f1f5f9;">
<tr><td align="center" style="padding:28px 16px;">
<table role="presentation" cellpadding="0" cellspacing="0"
  style="width:100%;max-width:620px;background:#ffffff;border-radius:8px;
         box-shadow:0 2px 8px rgba(0,0,0,0.08);overflow:hidden;">

  <!-- HEADER -->
  <tr><td style="background:#0f766e;padding:26px 32px;">
    <div style="color:#ffffff;font-size:20px;font-weight:bold;margin-bottom:4px;">
      Reporte de Cartera por Vencimiento
    </div>
    <div style="color:#a7f3d0;font-size:12px;">
      RP Dental S.A.S. &nbsp;&bull;&nbsp; Fecha de corte:
      <strong style="color:#ffffff;">{fecha_fmt}</strong>
    </div>
  </td></tr>

  <!-- INTRO -->
  <tr><td style="padding:22px 32px 8px;">
    <p style="margin:0 0 8px 0;font-size:13px;color:#1e293b;line-height:1.6;">
      Buen d&#237;a,
    </p>
    <p style="margin:0 0 8px 0;font-size:13px;color:#374151;line-height:1.6;">
      A continuaci&#243;n encontrar&#225; el resumen de cartera por vencimiento con corte al
      <strong>{fecha_fmt}</strong>.
      El reporte incluye la distribuci&#243;n de saldos por antig&#252;edad y los clientes
      que requieren atenci&#243;n prioritaria seg&#250;n nivel de riesgo.
    </p>
    <p style="margin:0;font-size:13px;color:#374151;line-height:1.6;">
      Los archivos adjuntos contienen el detalle completo en formato
      <strong>PDF</strong> y <strong>Excel</strong>.
    </p>
  </td></tr>

  <!-- KPI CARDS -->
  <tr><td style="padding:24px 32px 16px;">
    <table width="100%" cellpadding="0" cellspacing="0">
      <tr>
        <td style="width:48%;background:#eff6ff;border-left:4px solid #3b82f6;
                   padding:14px 16px;border-radius:5px;vertical-align:top;">
          <div style="font-size:10px;color:#64748b;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:5px;">Cartera Total</div>
          <div style="font-size:21px;font-weight:bold;color:#172b4d;">{totales["total_deuda_fmt"]}</div>
          <div style="font-size:11px;color:#64748b;margin-top:4px;">{totales["num_clientes"]} clientes</div>
        </td>
        <td style="width:4%;">&nbsp;</td>
        <td style="width:48%;background:#f0fdf4;border-left:4px solid #22c55e;
                   padding:14px 16px;border-radius:5px;vertical-align:top;">
          <div style="font-size:10px;color:#64748b;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:5px;">Vigente</div>
          <div style="font-size:21px;font-weight:bold;color:#172b4d;">{totales["vigente_fmt"]}</div>
          <div style="font-size:11px;color:#64748b;margin-top:4px;">{totales["pct_vigente"]}% del total</div>
        </td>
      </tr>
      <tr><td colspan="3" style="height:10px;"></td></tr>
      <tr>
        <td style="background:#fff7ed;border-left:4px solid #f97316;
                   padding:14px 16px;border-radius:5px;vertical-align:top;">
          <div style="font-size:10px;color:#64748b;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:5px;">Cartera Vencida</div>
          <div style="font-size:21px;font-weight:bold;color:#172b4d;">{totales["vencida_fmt"]}</div>
          <div style="font-size:11px;color:#64748b;margin-top:4px;">{totales["pct_vencida"]}% del total</div>
        </td>
        <td>&nbsp;</td>
        <td style="background:#fef2f2;border-left:4px solid #ef4444;
                   padding:14px 16px;border-radius:5px;vertical-align:top;">
          <div style="font-size:10px;color:#64748b;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:5px;">Vencida +90 d&#237;as</div>
          <div style="font-size:21px;font-weight:bold;color:#172b4d;">{totales["critica_fmt"]}</div>
          <div style="font-size:11px;color:#64748b;margin-top:4px;">{totales["num_criticos"]} clientes en riesgo</div>
        </td>
      </tr>
    </table>
  </td></tr>

  <!-- AGING -->
  <tr><td style="padding:8px 32px 8px;">
    <div style="font-size:11px;font-weight:bold;color:#0f766e;text-transform:uppercase;
                letter-spacing:0.5px;padding-bottom:6px;border-bottom:2px solid #0f766e;margin-bottom:10px;">
      Distribuci&#243;n por Antig&#252;edad
    </div>
    <table width="100%" cellpadding="0" cellspacing="0">
{aging_rows}
    </table>
  </td></tr>

  <!-- RISK CLIENTS -->
  <tr><td style="padding:16px 32px 28px;">
    <div style="font-size:11px;font-weight:bold;color:#0f766e;text-transform:uppercase;
                letter-spacing:0.5px;padding-bottom:6px;border-bottom:2px solid #0f766e;margin-bottom:10px;">
      Clientes en Riesgo &#8212; {len(criticos)} cliente{'s' if len(criticos) != 1 else ''}
    </div>
    <table width="100%" cellpadding="0" cellspacing="0"
           style="border:1px solid #e2e8f0;border-radius:5px;overflow:hidden;">
      <tr style="background:#f8fafc;">
        <th style="padding:8px 12px;font-size:11px;color:#64748b;font-weight:600;text-align:left;border-bottom:1px solid #e2e8f0;">Cliente</th>
        <th style="padding:8px 12px;font-size:11px;color:#64748b;font-weight:600;text-align:right;border-bottom:1px solid #e2e8f0;">Deuda Total</th>
        <th style="padding:8px 12px;font-size:11px;color:#64748b;font-weight:600;text-align:center;border-bottom:1px solid #e2e8f0;">Riesgo</th>
      </tr>
{risk_rows}
    </table>
  </td></tr>

  <!-- FOOTER -->
  <tr><td style="background:#f8fafc;padding:14px 32px;border-top:1px solid #e2e8f0;">
    <div style="font-size:11px;color:#94a3b8;text-align:center;">
      Lambda Analytics &nbsp;&bull;&nbsp; Generado autom&#225;ticamente &nbsp;&bull;&nbsp; Los adjuntos incluyen PDF y Excel con detalle completo.
    </div>
  </td></tr>

</table>
</td></tr>
</table>
</body>
</html>"""


def construir_resumen_cartera(fecha):
    """Texto de resumen para el cuerpo del email/WhatsApp de cartera (consulta la BD)."""
    rows, totales = construir_context_cartera(fecha)
    if not rows:
        return f"Reporte de cartera sin datos para {fecha}."
    return _resumen_cartera_desde_datos(rows, totales, fecha)


def construir_rows_reporte_bancos(fecha_corte):
    rows = list(
        SnapBancos.objects.filter(fecha_corte=fecha_corte)
        .order_by("banco")
        .values(
            "banco",
            "total_ingresos",
            "identificados",
            "no_identificados",
            "cant_transacciones",
            "detalle_json",
            "flag_cuadre",
        )
    )
    resultado = []
    for row in rows:
        detalle_identificados = row.get("detalle_json") or []
        if isinstance(detalle_identificados, dict):
            detalle_identificados = detalle_identificados.get("identificados", [])

        no_identificados_tx = max(row["cant_transacciones"] - len(detalle_identificados), 0)
        cuadre_aritmetico = row["total_ingresos"] == (row["identificados"] + row["no_identificados"])
        resultado.append(
            {
                **row,
                "detalle_identificados": detalle_identificados,
                "no_identificados_transacciones": no_identificados_tx,
                "flag_cuadre": row.get("flag_cuadre", False) or (not cuadre_aritmetico),
            }
        )
    return resultado


@shared_task(bind=True, queue="notificaciones", max_retries=2, default_retry_delay=300)
def enviar_reporte_a_destinatario(self, tipo_reporte, destinatario_id, pdf_path, resumen, excel_path=None):
    destinatario = DestinatarioReporte.objects.filter(id=destinatario_id, activo=True).first()
    if not destinatario:
        logger.warning("Destinatario no encontrado o inactivo id=%s para reporte=%s", destinatario_id, tipo_reporte)
        return

    try:
        if destinatario.canal == "email" or settings.NOTIFICATIONS_EMAIL_ONLY:
            correo_destino = destinatario.destinatario if "@" in destinatario.destinatario else settings.ADMIN_EMAIL
            archivos = [pdf_path]
            if excel_path and destinatario.formato in {"excel", "ambos"}:
                archivos.append(excel_path)
            extra = ""
            if settings.NOTIFICATIONS_EMAIL_ONLY and destinatario.canal != "email":
                extra = "\n\nNota: envio redirigido a correo por modo solo-email."
            asunto = _ASUNTO_REPORTE.get(tipo_reporte, f"Reporte {tipo_reporte} \u2014 RP Dental")
            enviar_email_con_adjunto(
                correo_destino,
                asunto,
                resumen + extra,
                archivos,
            )
            canal_registrado = "email" if settings.NOTIFICATIONS_EMAIL_ONLY else destinatario.canal
        else:
            enviar_whatsapp_con_retry.delay(
                numero=destinatario.destinatario,
                file_path=pdf_path,
                filename=Path(pdf_path).name,
                tipo_reporte=tipo_reporte,
            )
            canal_registrado = destinatario.canal

        LogEnvio.objects.create(
            tipo_reporte=tipo_reporte,
            canal=canal_registrado,
            destinatario=destinatario.destinatario,
            estado="ok",
            detalle=resumen,
            archivo=pdf_path,
        )
        logger.info(
            "Entrega OK reporte=%s canal=%s destinatario=%s",
            tipo_reporte,
            canal_registrado,
            destinatario.destinatario,
        )
    except Exception as exc:
        logger.exception(
            "Error enviando reporte=%s a destinatario=%s intento=%s",
            tipo_reporte,
            destinatario.destinatario,
            self.request.retries + 1,
        )
        if self.request.retries >= self.max_retries:
            LogEnvio.objects.create(
                tipo_reporte=tipo_reporte,
                canal=destinatario.canal,
                destinatario=destinatario.destinatario,
                estado="error",
                detalle=f"Fallo definitivo tras reintentos: {exc}",
                archivo=pdf_path,
            )
            send_mail(
                subject=f"Fallo definitivo de entrega de reporte: {tipo_reporte}",
                message=(
                    f"No fue posible entregar el reporte {tipo_reporte} a {destinatario.destinatario} "
                    f"por canal {destinatario.canal} luego de 2 reintentos.\n\n"
                    f"Error: {exc}"
                ),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[settings.ADMIN_EMAIL],
                fail_silently=True,
            )
            return

        raise self.retry(exc=exc)


@shared_task(queue="default")
def limpiar_archivos_antiguos():
    limite = timezone.now() - timedelta(days=settings.MEDIA_CLEANUP_DAYS)
    base_path = Path(settings.MEDIA_ROOT)
    for file_path in base_path.rglob("*"):
        if file_path.is_file():
            modified = timezone.localtime(datetime.fromtimestamp(file_path.stat().st_mtime, tz=dt_timezone.utc))
            if modified < limite:
                file_path.unlink(missing_ok=True)


@shared_task(queue="default")
def alerta_etl_no_ejecutado():
    meta = MetaSincronizacion.objects.filter(pipeline_nombre="etl_bancos").first()
    if not meta or meta.estado != "ok":
        send_mail(
            subject="Alerta ETL Bancos no completado",
            message="El ETL de bancos no esta en estado OK.",
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[settings.ADMIN_EMAIL],
            fail_silently=True,
        )