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
from apps.reporteria.etl.bancos import ETLBancos
from apps.reporteria.etl.cartera import ETLCartera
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
    resumen = construir_resumen_bancos(fecha)
    distribuir_reporte.delay("bancos_diario", pdf_path, resumen)


@shared_task(queue="default")
def generar_reporte_cartera():
    fecha = timezone.localdate() - timedelta(days=1)
    rows, totales = construir_context_cartera(fecha)
    if not rows:
        logger.info("No hay datos de cartera para fecha_corte=%s", fecha)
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


@shared_task(queue="notificaciones")
def distribuir_reporte(tipo_reporte, pdf_path, resumen, excel_path=None):
    destinatarios = DestinatarioReporte.objects.filter(tipo_reporte=tipo_reporte, activo=True)
    total_destinatarios = destinatarios.count()
    if total_destinatarios == 0:
        logger.warning("No hay destinatarios activos para tipo_reporte=%s", tipo_reporte)
        return

    logger.info(
        "Distribuyendo reporte tipo=%s a %s destinatarios",
        tipo_reporte,
        total_destinatarios,
    )
    for d in destinatarios:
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
    """Construye el texto de resumen a partir de rows/totales ya computados (sin re-query)."""
    lines = [
        f"Reporte de Cartera por Vencimiento — Fecha de corte: {fecha}",
        "",
        f"  Total cartera:    {totales['total_deuda_fmt']}  ({totales['num_clientes']} clientes)",
        f"  Vigente:          {totales['vigente_fmt']} ({totales['pct_vigente']}%)",
        f"  Cartera vencida:  {totales['vencida_fmt']} ({totales['pct_vencida']}%)",
        f"  Vencida +90 días: {totales['critica_fmt']}  ({totales['num_criticos']} clientes en riesgo)",
        "",
        "Clientes en riesgo crítico o alto:",
    ]
    criticos = [r for r in rows if r["riesgo"] in ("critico", "alto")]
    if criticos:
        for r in criticos[:10]:
            lines.append(f"  - {r['cliente_nombre']}: {r['total_deuda_fmt']}  [{r['riesgo'].upper()}]")
    else:
        lines.append("  Ninguno.")
    return "\n".join(lines)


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
            enviar_email_con_adjunto(
                correo_destino,
                f"Reporte {tipo_reporte}",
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