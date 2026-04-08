from datetime import timedelta

from django.conf import settings
from django.contrib import admin
from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Sum
from django.template.response import TemplateResponse
from django.utils import timezone

from apps.operativo.pedidos.models import EstadoPedido, Pedido
from apps.reporteria.models import LogEnvio, SnapCartera, SnapBancos


def _admin_context(request, title, extra=None):
    ctx = {**admin.site.each_context(request), "title": title}
    if extra:
        ctx.update(extra)
    return ctx


@staff_member_required
def panel_cartera_view(request):
    fecha_corte = SnapCartera.objects.order_by("-fecha_corte").values_list("fecha_corte", flat=True).first()

    if fecha_corte:
        resumen = SnapCartera.objects.filter(fecha_corte=fecha_corte).aggregate(
            frescas=Sum("dias_1_30") + Sum("vigente"),
            atencion=Sum("dias_31_60"),
            riesgo=Sum("dias_61_90") + Sum("dias_91_180") + Sum("mas_180_dias"),
            proyeccion=Sum("vigente") + Sum("dias_1_30"),
        )
        criticos = (
            SnapCartera.objects.filter(fecha_corte=fecha_corte, total_deuda__gte=settings.UMBRAL_CARTERA_CRITICA_PESOS)
            .order_by("-total_deuda")[:10]
        )
    else:
        resumen = {"frescas": 0, "atencion": 0, "riesgo": 0, "proyeccion": 0}
        criticos = []

    ultimo_reporte = (
        LogEnvio.objects.filter(tipo_reporte="cartera_vencimiento", estado="ok")
        .order_by("-created_at")
        .values("created_at", "destinatario")
        .first()
    )

    context = _admin_context(
        request,
        "Gestión de cartera",
        {
            "fecha_corte": fecha_corte,
            "frescas": resumen.get("frescas") or 0,
            "atencion": resumen.get("atencion") or 0,
            "riesgo": resumen.get("riesgo") or 0,
            "proyeccion": resumen.get("proyeccion") or 0,
            "criticos": criticos,
            "ultimo_reporte": ultimo_reporte,
        },
    )
    return TemplateResponse(request, "admin/panel/cartera.html", context)


@staff_member_required
def panel_operacion_view(request):
    hoy = timezone.localdate()
    hoy_dt = timezone.now()
    hace_7 = hoy - timedelta(days=7)
    hace_14 = hoy - timedelta(days=14)

    limbo = (
        Pedido.objects.filter(fecha_cirugia__lt=hoy_dt)
        .exclude(estado__in=[EstadoPedido.FACTURADO, EstadoPedido.CANCELADO, EstadoPedido.NEGADO, EstadoPedido.BORRADOR])
        .order_by("fecha_cirugia")[:15]
    )

    facturados_recientes = Pedido.objects.filter(
        estado=EstadoPedido.FACTURADO,
        fecha_cirugia__date__gte=hace_7,
    ).count()
    facturados_anteriores = Pedido.objects.filter(
        estado=EstadoPedido.FACTURADO,
        fecha_cirugia__date__gte=hace_14,
        fecha_cirugia__date__lt=hace_7,
    ).count()

    if facturados_anteriores:
        tendencia_pct = round((facturados_recientes - facturados_anteriores) / facturados_anteriores * 100)
    elif facturados_recientes:
        tendencia_pct = 100
    else:
        tendencia_pct = 0

    context = _admin_context(
        request,
        "Cirugías y productividad",
        {
            "limbo": limbo,
            "tendencia_pct": tendencia_pct,
            "facturados_recientes": facturados_recientes,
        },
    )
    return TemplateResponse(request, "admin/panel/operacion.html", context)


@staff_member_required
def panel_bancos_view(request):
    """
    Vista del panel ejecutivo para Dashboard de Bancos - Ventas Netas vs Recaudo
    """
    # Obtener fecha de corte más reciente
    fecha_corte = SnapBancos.objects.order_by("-fecha_corte").values_list("fecha_corte", flat=True).first()
    
    if fecha_corte:
        # Calcular totales
        resumen = SnapBancos.objects.filter(fecha_corte=fecha_corte).aggregate(
            total_ingresos=Sum("total_ingresos"),
            total_identificados=Sum("identificados"),
            total_no_identificados=Sum("no_identificados"),
            total_transacciones=Sum("cant_transacciones"),
        )
        
        # Top bancos por ingresos
        top_bancos = (
            SnapBancos.objects.filter(fecha_corte=fecha_corte)
            .order_by("-total_ingresos")[:5]
        )
    else:
        resumen = {
            "total_ingresos": 0,
            "total_identificados": 0,
            "total_no_identificados": 0,
            "total_transacciones": 0,
        }
        top_bancos = []
    
    context = _admin_context(
        request,
        "Dashboard de Bancos - Ventas Netas vs Recaudo",
        {
            "fecha_corte": fecha_corte,
            "total_ingresos": resumen.get("total_ingresos") or 0,
            "total_identificados": resumen.get("total_identificados") or 0,
            "total_no_identificados": resumen.get("total_no_identificados") or 0,
            "total_transacciones": resumen.get("total_transacciones") or 0,
            "top_bancos": top_bancos,
        },
    )
    return TemplateResponse(request, "dashboard_bancos.html", context)
