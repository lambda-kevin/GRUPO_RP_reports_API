from decimal import Decimal

from django.conf import settings
from django.db.models import Q, Sum
from django.utils import timezone

from apps.operativo.pedidos.models import EstadoPedido, Pedido
from apps.reporteria.models import LogEnvio, MetaSincronizacion, SnapBancos, SnapCartera
from apps.usuarios.models import CustomUser


def _monto_corto(valor):
    monto = float(valor or 0)
    abs_monto = abs(monto)
    if abs_monto >= 1_000_000_000:
        return f"${monto / 1_000_000_000:.1f}B"
    if abs_monto >= 1_000_000:
        return f"${monto / 1_000_000:.1f}M"
    if abs_monto >= 1_000:
        return f"${monto / 1_000:.1f}K"
    return f"${monto:,.0f}".replace(",", ".")


def _formato_hora(valor_dt):
    if not valor_dt:
        return "Sin dato"
    return timezone.localtime(valor_dt).strftime("%I:%M %p").lstrip("0")


def _estado_pipeline(nombre, palabras_clave):
    consulta = Q()
    for palabra in palabras_clave:
        consulta |= Q(pipeline_nombre__icontains=palabra)

    meta = MetaSincronizacion.objects.filter(consulta).order_by("-ultima_ejecucion_ok", "-estado").first()
    if not meta:
        return {"nombre": nombre, "estado": "sin dato", "hora": "Sin dato", "nivel": "warn"}

    estado = (meta.estado or "").lower()
    nivel = "ok" if estado == "ok" else "error" if estado == "error" else "warn"
    return {
        "nombre": nombre,
        "estado": estado,
        "hora": _formato_hora(meta.ultima_ejecucion_ok),
        "nivel": nivel,
    }


def admin_dashboard_context(request):
    if not request.path.startswith("/admin"):
        return {}

    fecha_corte = SnapBancos.objects.order_by("-fecha_corte").values_list("fecha_corte", flat=True).first()
    resumen = {
        "fecha_corte": fecha_corte,
        "total_ingresos": Decimal("0"),
        "identificados": Decimal("0"),
        "no_identificados": Decimal("0"),
        "transacciones": 0,
        "bancos_con_diferencia": 0,
    }

    if fecha_corte:
        agregados = (
            SnapBancos.objects.filter(fecha_corte=fecha_corte).aggregate(
                total_ingresos=Sum("total_ingresos"),
                identificados=Sum("identificados"),
                no_identificados=Sum("no_identificados"),
                transacciones=Sum("cant_transacciones"),
            )
            or {}
        )

        resumen.update(
            {
                "total_ingresos": agregados.get("total_ingresos") or Decimal("0"),
                "identificados": agregados.get("identificados") or Decimal("0"),
                "no_identificados": agregados.get("no_identificados") or Decimal("0"),
                "transacciones": agregados.get("transacciones") or 0,
                "bancos_con_diferencia": SnapBancos.objects.filter(fecha_corte=fecha_corte, flag_cuadre=True).count(),
            }
        )

    estado_sistema = [
        _estado_pipeline("ETL bancos", ["bancos"]),
        _estado_pipeline("ETL cartera", ["cartera"]),
    ]

    ultimo_envio = (
        LogEnvio.objects.filter(tipo_reporte="bancos_diario", canal="email")
        .order_by("-created_at")
        .values("estado", "created_at")
        .first()
    )
    if ultimo_envio:
        estado = (ultimo_envio.get("estado") or "").lower()
        estado_sistema.append(
            {
                "nombre": "Envio correo",
                "estado": "entregado" if estado == "ok" else "rebotado",
                "hora": _formato_hora(ultimo_envio.get("created_at")),
                "nivel": "ok" if estado == "ok" else "error",
            }
        )

    hoy = timezone.localdate()
    errores_hoy = LogEnvio.objects.filter(
        tipo_reporte="bancos_diario",
        canal="email",
        estado="error",
        created_at__date=hoy,
    ).count()

    # 2. CARTERA METRICS
    fecha_cartera = SnapCartera.objects.order_by("-fecha_corte").values_list("fecha_corte", flat=True).first()
    frescas = 0
    atencion = 0
    riesgo = 0
    top_criticos = []
    
    if fecha_cartera:
        agregados_cartera = SnapCartera.objects.filter(fecha_corte=fecha_cartera).aggregate(
            frescas=Sum("dias_1_30") + Sum("vigente"),
            atencion=Sum("dias_31_60"),
            riesgo=Sum("dias_61_90") + Sum("dias_91_180") + Sum("mas_180_dias"),
        )
        frescas = agregados_cartera.get("frescas") or 0
        atencion = agregados_cartera.get("atencion") or 0
        riesgo = agregados_cartera.get("riesgo") or 0
        
        # Obtener diccionario en vez de objeto para usar en template sin error
        top_criticos = list(
            SnapCartera.objects.filter(fecha_corte=fecha_cartera, total_deuda__gte=settings.UMBRAL_CARTERA_CRITICA_PESOS)
            .order_by("-total_deuda")[:5]
            .values("cliente_nombre", "total_deuda")
        )

    # 3. OPERACION METRICS
    # Cirugias en el limbo (fecha_cirugia < hoy, estado no final)
    limbo_count = Pedido.objects.filter(
        fecha_cirugia__lt=hoy,
    ).exclude(estado__in=[EstadoPedido.FACTURADO, EstadoPedido.CANCELADO, EstadoPedido.NEGADO, EstadoPedido.BORRADOR]).count()
    
    # Novedades (Ingresos sin identificar)
    alertas = []
    if resumen["no_identificados"] > 0:
        alertas.append(f"Hay {_monto_corto(resumen['no_identificados'])} transferidos a bancos sin cliente asignado.")
    if riesgo > settings.UMBRAL_CARTERA_CRITICA_PESOS:
        alertas.append(f"Alerta de liquidez: La cartera en riesgo critico supera los {_monto_corto(riesgo)}.")

    dashboard = {
        "fecha_corte": fecha_corte,
        "fecha_cartera": fecha_cartera,
        "ingresos_raw": resumen["total_ingresos"],
        "ingresos_fmt": _monto_corto(resumen["total_ingresos"]),
        "identificados_pct": int((resumen["identificados"] / resumen["total_ingresos"] * 100) if resumen["total_ingresos"] else 0),
        "identificados_fmt": _monto_corto(resumen["identificados"]),
        "no_identificados_fmt": _monto_corto(resumen["no_identificados"]),
        "bancos_con_diferencia": resumen["bancos_con_diferencia"],
        "transacciones": resumen["transacciones"],
        "estado_sistema": estado_sistema,
        "errores_correo_hoy": errores_hoy,
        "pedidos_confirmados_hoy": Pedido.objects.filter(
            estado=EstadoPedido.CONFIRMADO,
            created_at__date=hoy,
        ).count(),
        "usuarios_activos": CustomUser.objects.filter(is_active=True).count(),

        # Data BI Cartera e Inyecciones
        "cartera_frescas": _monto_corto(frescas),
        "cartera_atencion": _monto_corto(atencion),
        "cartera_riesgo": _monto_corto(riesgo),
        "cartera_criticos": top_criticos,
        "cartera_pct_frescas": int(frescas / (frescas + atencion + riesgo) * 100) if (frescas + atencion + riesgo) else 50,
        "cartera_pct_atencion": int(atencion / (frescas + atencion + riesgo) * 100) if (frescas + atencion + riesgo) else 25,
        "cartera_pct_riesgo": int(riesgo / (frescas + atencion + riesgo) * 100) if (frescas + atencion + riesgo) else 25,
        "operacion_limbo": limbo_count,
        "alertas": alertas,
    }

    return {"dashboard": dashboard}
