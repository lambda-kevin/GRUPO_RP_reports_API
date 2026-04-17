from datetime import date

from django.utils import timezone

from apps.operativo.pedidos.models import Pedido
from apps.reporteria.models import MetaSincronizacion
from apps.reporteria.api.views import _cartera_cacheada, _bancos_cacheada

from django.db.models import Count


def _fmt(valor):
    """Formato COP abreviado con convención colombiana (coma decimal)."""
    monto = float(valor or 0)
    abs_monto = abs(monto)
    signo = "-" if monto < 0 else ""

    def _abr(val, dec=1):
        return f"{val:.{dec}f}".replace(".", ",")

    if abs_monto >= 1_000_000_000_000:
        return f"{signo}${_abr(abs_monto / 1_000_000_000_000)}B"
    if abs_monto >= 1_000_000_000:
        return f"{signo}${_abr(abs_monto / 1_000_000_000)}MM"
    if abs_monto >= 1_000_000:
        return f"{signo}${_abr(abs_monto / 1_000_000)}M"
    if abs_monto >= 1_000:
        return f"{signo}${int(round(abs_monto / 1_000))}K"
    return f"{signo}${abs_monto:,.0f}".replace(",", ".")


def _bloque_cartera():
    """Cartera directa desde Saint (misma fuente que el Informe de Cartera)."""
    hoy = timezone.localdate()
    try:
        cartera = _cartera_cacheada(hoy, date(2000, 1, 1))
    except Exception as exc:
        return f"CARTERA: No disponible (Saint sin conexión: {exc})", None

    if not cartera:
        return "CARTERA: Sin datos disponibles en Saint.", None

    def _f(key, row):
        return float(row.get(key) or 0)

    total     = sum(_f("total_deuda", c) for c in cartera)
    vigente   = sum(_f("vigente", c) for c in cartera)
    d1_30     = sum(_f("dias_1_30", c) for c in cartera)
    d31_60    = sum(_f("dias_31_60", c) for c in cartera)
    d61_90    = sum(_f("dias_61_90", c) for c in cartera)
    d91_180   = sum(_f("dias_91_180", c) for c in cartera)
    mas180    = sum(_f("mas_180_dias", c) for c in cartera)
    vencida   = d1_30 + d31_60 + d61_90 + d91_180 + mas180
    critica   = d91_180 + mas180
    pct_venc  = f"{vencida / total * 100:.1f}".replace(".", ",") if total else "0"

    lineas = [f"Fecha de corte: {hoy} (datos en tiempo real desde Saint)"]
    lineas.append(
        f"Resumen: total={_fmt(total)}, vigente={_fmt(vigente)}, "
        f"vencida={_fmt(vencida)} ({pct_venc}% del total), "
        f"mora_critica_+90d={_fmt(critica)}, clientes={len(cartera)}"
    )
    lineas.append(
        f"Edades: 1-30d={_fmt(d1_30)}, 31-60d={_fmt(d31_60)}, "
        f"61-90d={_fmt(d61_90)}, 91-180d={_fmt(d91_180)}, +180d={_fmt(mas180)}"
    )

    # Top 8 por deuda total
    top8 = sorted(cartera, key=lambda c: _f("total_deuda", c), reverse=True)[:8]
    lineas.append("Top clientes por deuda total:")
    for c in top8:
        crit_c = _f("dias_91_180", c) + _f("mas_180_dias", c)
        mora_label = " [MORA CRÍTICA +90d]" if crit_c > 0 else ""
        lineas.append(
            f"  - {c.get('cliente_nombre', '')} | NIT {c.get('cliente_nit', '')} | "
            f"total={_fmt(c.get('total_deuda'))}, +90d={_fmt(crit_c)} | "
            f"ciudad={c.get('ciudad', '')}, comercial={c.get('vendedor', '')}{mora_label}"
        )

    # Resumen por ciudad (top 5)
    ciudades: dict[str, dict] = {}
    for c in cartera:
        ciudad = c.get("ciudad") or "Sin ciudad"
        if ciudad not in ciudades:
            ciudades[ciudad] = {"total": 0.0, "critica": 0.0}
        ciudades[ciudad]["total"]  += _f("total_deuda", c)
        ciudades[ciudad]["critica"] += _f("dias_91_180", c) + _f("mas_180_dias", c)
    top_ciudades = sorted(ciudades.items(), key=lambda x: x[1]["total"], reverse=True)[:5]
    lineas.append("Cartera por ciudad (top 5):")
    for ciudad, vals in top_ciudades:
        lineas.append(f"  - {ciudad}: total={_fmt(vals['total'])}, mora_crítica={_fmt(vals['critica'])}")

    # Resumen por comercial (top 5)
    comerciales: dict[str, dict] = {}
    for c in cartera:
        vend = c.get("vendedor") or "Sin asignar"
        if vend not in comerciales:
            comerciales[vend] = {"total": 0.0, "clientes": 0}
        comerciales[vend]["total"]   += _f("total_deuda", c)
        comerciales[vend]["clientes"] += 1
    top_comerc = sorted(comerciales.items(), key=lambda x: x[1]["total"], reverse=True)[:5]
    lineas.append("Cartera por comercial (top 5):")
    for vend, vals in top_comerc:
        lineas.append(f"  - {vend}: total={_fmt(vals['total'])}, clientes={vals['clientes']}")

    return "CARTERA:\n" + "\n".join(lineas), str(hoy)


def _bloque_bancos():
    """Ventas netas vs Recaudo desde Saint (misma fuente que el Dashboard de Bancos)."""
    anio = timezone.localdate().year
    try:
        datos = _bancos_cacheada(anio)
    except Exception as exc:
        return f"BANCOS/VENTAS: No disponible (Saint sin conexión: {exc})", None

    if not datos:
        return "BANCOS/VENTAS: Sin datos disponibles en Saint.", None

    kpis = datos.get("kpis", {})
    ventas    = float(kpis.get("ventas_netas") or 0)
    recaudo   = float(kpis.get("recaudo") or 0)
    pct_rec   = float(kpis.get("porcentaje_recaudo") or 0)
    brecha    = max(0.0, ventas - recaudo)

    lineas = [f"Año: {datos.get('año')} (datos en tiempo real desde Saint)"]
    lineas.append(
        f"Resumen: ventas_netas={_fmt(ventas)}, recaudo={_fmt(recaudo)}, "
        f"porcentaje_recaudo={pct_rec:.1f}%, brecha={_fmt(brecha)}"
    )

    # Por mes
    meses = sorted(datos.get("ventas_por_mes", []), key=lambda m: m.get("mes_num", 0))
    if meses:
        lineas.append("Ventas vs Recaudo por mes:")
        for m in meses:
            eff = m.get("recaudo", 0) / m.get("ventas_netas", 1) * 100 if m.get("ventas_netas") else 0
            lineas.append(
                f"  - {m.get('mes')}: ventas={_fmt(m.get('ventas_netas'))}, "
                f"recaudo={_fmt(m.get('recaudo'))}, efectividad={eff:.1f}%"
            )

    # Por ciudad (top 5)
    ciudades = sorted(datos.get("ventas_por_ciudad", []), key=lambda c: c.get("ventas", 0), reverse=True)[:5]
    if ciudades:
        lineas.append("Top ciudades por ventas:")
        for c in ciudades:
            eff = c.get("recaudo", 0) / c.get("ventas", 1) * 100 if c.get("ventas") else 0
            lineas.append(
                f"  - {c.get('ciudad')}: ventas={_fmt(c.get('ventas'))}, "
                f"recaudo={_fmt(c.get('recaudo'))}, efectividad={eff:.1f}%"
            )

    return "VENTAS Y RECAUDO:\n" + "\n".join(lineas), str(anio)


def _bloque_pedidos():
    hoy = timezone.now().date()
    rows = (
        Pedido.objects.filter(deleted_at__isnull=True)
        .values("estado")
        .annotate(total=Count("id"))
        .order_by("estado")
    )
    resumen = ", ".join([f"{r['estado']}={r['total']}" for r in rows])

    proximas = (
        Pedido.objects.filter(
            deleted_at__isnull=True,
            fecha_cirugia__gte=hoy,
        )
        .order_by("fecha_cirugia")[:5]
        .values("paciente_nombre", "fecha_cirugia", "institucion", "estado")
    )
    detalle = "\n".join([
        f"  - {p['paciente_nombre']} | {p['fecha_cirugia']} | "
        f"institución={p['institucion']} | estado={p['estado']}"
        for p in proximas
    ])

    texto = f"Estados: {resumen}"
    if detalle:
        texto += f"\nPróximas cirugías:\n{detalle}"
    return "PEDIDOS:\n" + texto, "operativo_tiempo_real"


def construir_contexto(dominios):
    bloques = []
    fechas = {}

    if "bancos" in dominios or "ventas" in dominios:
        bloque, fecha = _bloque_bancos()
        bloques.append(bloque)
        if fecha:
            fechas["bancos"] = fecha

    if "cartera" in dominios:
        bloque, fecha = _bloque_cartera()
        bloques.append(bloque)
        if fecha:
            fechas["cartera"] = fecha

    if "pedidos" in dominios:
        bloque, fecha = _bloque_pedidos()
        bloques.append(bloque)
        if fecha:
            fechas["pedidos"] = fecha

    if "general" in dominios or not bloques:
        bloque_b, fecha_b = _bloque_bancos()
        bloque_c, fecha_c = _bloque_cartera()
        if bloque_b not in bloques:
            bloques.append(bloque_b)
        if bloque_c not in bloques:
            bloques.append(bloque_c)
        if fecha_b:
            fechas["bancos"] = fecha_b
        if fecha_c:
            fechas["cartera"] = fecha_c

    fechas_texto = ", ".join([f"{k}={v}" for k, v in fechas.items()]) if fechas else "sin_dato"
    return "\n\n".join(bloques) + f"\n\nfecha_actualizacion_datos: {fechas_texto}"
