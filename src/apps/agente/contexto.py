from collections import defaultdict
from datetime import date

from django.utils import timezone

from apps.operativo.pedidos.models import Pedido
from apps.reporteria.models import MetaSincronizacion, SnapAsesor, SnapCarteraLinea, SnapSaldoFavor
from apps.reporteria.api.views import _cartera_cacheada, _bancos_cacheada
from apps.reporteria.api_views import _asesor_para_linea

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


def _bloque_anticipos():
    """Saldos a favor (anticipos) desde SnapSaldoFavor."""
    hoy = timezone.localdate()
    try:
        snap_fecha = (
            SnapSaldoFavor.objects
            .filter(fecha_corte__lte=hoy)
            .order_by('-fecha_corte')
            .values_list('fecha_corte', flat=True)
            .first()
        )
        if not snap_fecha:
            return "ANTICIPOS: Sin datos disponibles.", None
        rows = list(
            SnapSaldoFavor.objects
            .filter(fecha_corte=snap_fecha)
            .order_by('-total_saldo_favor')
            .values('cliente_nit', 'cliente_nombre', 'total_saldo_favor', 'num_documentos')
        )
        if not rows:
            return "ANTICIPOS: Sin registros.", None
    except Exception as exc:
        return f"ANTICIPOS: No disponible ({exc})", None

    total = sum(float(r['total_saldo_favor'] or 0) for r in rows)
    lineas = [f"Fecha de corte: {snap_fecha}"]
    lineas.append(f"Resumen: {len(rows)} clientes con saldo a favor, total={_fmt(total)}")
    top5 = rows[:5]
    lineas.append("Top clientes por anticipo:")
    for r in top5:
        lineas.append(
            f"  - {r['cliente_nombre']} | NIT {r['cliente_nit']} | "
            f"anticipo={_fmt(float(r['total_saldo_favor'] or 0))} | docs={r['num_documentos']}"
        )
    return "ANTICIPOS (SALDO A FAVOR):\n" + "\n".join(lineas), str(snap_fecha)


def _bloque_asesores():
    """Cartera agrupada por asesor desde SnapAsesor + SnapCarteraLinea."""
    hoy = timezone.localdate()
    try:
        snap_fecha = (
            SnapCarteraLinea.objects
            .filter(fecha_corte__lte=hoy)
            .order_by('-fecha_corte')
            .values_list('fecha_corte', flat=True)
            .first()
        )
        if not snap_fecha:
            return "ASESORES: Sin datos de cartera disponibles.", None

        lineas_qs = SnapCarteraLinea.objects.filter(fecha_corte=snap_fecha)

        asesores_qs = SnapAsesor.objects.filter(fecha_corte=snap_fecha)
        if not asesores_qs.exists():
            ultima_a = (
                SnapAsesor.objects.order_by('-fecha_corte')
                .values_list('fecha_corte', flat=True).first()
            )
            if ultima_a:
                asesores_qs = SnapAsesor.objects.filter(fecha_corte=ultima_a)

        asesor_map = {
            a.cliente_nit: {'maxilo': a.asesor_maxilo, 'ortopedia': a.asesor_ortopedia}
            for a in asesores_qs
        }

        buckets: dict = defaultdict(lambda: {
            'clientes': set(), 'total_deuda': 0.0, 'mora_90': 0.0,
        })
        total_general = 0.0
        for row in lineas_qs:
            info = asesor_map.get(row.cliente_nit, {})
            nombre = _asesor_para_linea(
                info.get('maxilo', ''), info.get('ortopedia', ''), row.linea or ''
            ) or 'Sin asesor asignado'
            td   = float(row.total_deuda or 0)
            m90  = float(row.dias_91_180 or 0) + float(row.mas_180_dias or 0)
            buckets[nombre]['clientes'].add(row.cliente_nit)
            buckets[nombre]['total_deuda'] += td
            buckets[nombre]['mora_90']     += m90
            total_general += td

    except Exception as exc:
        return f"ASESORES: No disponible ({exc})", None

    lineas = [f"Fecha de corte: {snap_fecha}"]
    top = sorted(buckets.items(), key=lambda x: -x[1]['total_deuda'])
    for nombre, b in top:
        if nombre == 'Sin asesor asignado':
            continue
        pct = b['total_deuda'] / total_general * 100 if total_general else 0
        lineas.append(
            f"  - {nombre}: clientes={len(b['clientes'])}, "
            f"cartera={_fmt(b['total_deuda'])}, mora_+90d={_fmt(b['mora_90'])}, "
            f"%total={pct:.1f}%"
        )
    sin_asesor = buckets.get('Sin asesor asignado')
    if sin_asesor:
        lineas.append(
            f"  - Sin asesor asignado: clientes={len(sin_asesor['clientes'])}, "
            f"cartera={_fmt(sin_asesor['total_deuda'])}"
        )
    return "CARTERA POR ASESOR:\n" + "\n".join(lineas), str(snap_fecha)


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
        bloque_a, fecha_a = _bloque_anticipos()
        bloques.append(bloque_a)
        if fecha_a:
            fechas["anticipos"] = fecha_a
        bloque_as, fecha_as = _bloque_asesores()
        bloques.append(bloque_as)
        if fecha_as:
            fechas["asesores"] = fecha_as

    if "anticipos" in dominios and "cartera" not in dominios:
        bloque_a, fecha_a = _bloque_anticipos()
        bloques.append(bloque_a)
        if fecha_a:
            fechas["anticipos"] = fecha_a

    if "asesores" in dominios and "cartera" not in dominios:
        bloque_as, fecha_as = _bloque_asesores()
        bloques.append(bloque_as)
        if fecha_as:
            fechas["asesores"] = fecha_as

    if "pedidos" in dominios:
        bloque, fecha = _bloque_pedidos()
        bloques.append(bloque)
        if fecha:
            fechas["pedidos"] = fecha

    if "general" in dominios or not bloques:
        bloque_b, fecha_b = _bloque_bancos()
        bloque_c, fecha_c = _bloque_cartera()
        bloque_a, fecha_a = _bloque_anticipos()
        bloque_as, fecha_as = _bloque_asesores()
        for bloque, key, fecha in [
            (bloque_b, "bancos", fecha_b),
            (bloque_c, "cartera", fecha_c),
            (bloque_a, "anticipos", fecha_a),
            (bloque_as, "asesores", fecha_as),
        ]:
            if bloque not in bloques:
                bloques.append(bloque)
            if fecha:
                fechas[key] = fecha

    fechas_texto = ", ".join([f"{k}={v}" for k, v in fechas.items()]) if fechas else "sin_dato"
    return "\n\n".join(bloques) + f"\n\nfecha_actualizacion_datos: {fechas_texto}"
