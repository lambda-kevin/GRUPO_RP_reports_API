DOMINIOS = {
    "bancos": [
        "banco", "plata", "ingreso", "dinero", "tesoreria", "consignacion",
        "recaudo", "recaudó", "recaudó", "pago", "pagó", "pagaron", "cobró",
        "sin identificar", "cuadre", "transferencia", "deposito", "depósito",
        "efectivo", "caja", "flujo", "liquidez", "saldo bancario",
    ],
    "cartera": [
        "cartera", "cobrar", "deuda", "vencido", "factura", "debe",
        "mora", "vencimiento", "pendiente", "cliente debe", "adeuda",
        "antigüedad", "días vencida", "90 días", "180 días", "crédito",
        "cobro", "gestión de cobro", "cliente moroso", "recuperar",
        "concentración", "pareto", "riesgo cartera", "saldo pendiente",
        "anticipo", "anticipos", "saldo a favor", "saldo favor",
        "asesor", "asesores", "comercial asignado",
    ],
    "anticipos": [
        "anticipo", "anticipos", "saldo a favor", "saldo favor", "crédito a favor",
    ],
    "asesores": [
        "asesor", "asesores", "comercial asignado", "gestor", "ejecutivo de cuenta",
    ],
    "pedidos": [
        "pedido", "cirugia", "cirugía", "paciente", "equipo", "remision",
        "remisión", "material", "implante", "dispositivo", "quirófano",
        "procedimiento", "sede", "institución", "hospital", "clínica",
        "próximas cirugías", "programadas",
    ],
    "ventas": [
        "venta", "vendió", "facturó", "facturacion", "facturación",
        "comercial", "vendedor", "meta", "presupuesto", "objetivo",
        "rendimiento", "desempeño", "crecimiento", "mes anterior",
        "comparativo", "línea", "producto", "implante vendido",
    ],
}


def clasificar(texto):
    lower = (texto or "").lower()
    scores = []
    for dominio, keywords in DOMINIOS.items():
        score = sum(1 for kw in keywords if kw in lower)
        if score > 0:
            scores.append((dominio, score))
    if not scores:
        return ["general"]
    scores.sort(key=lambda x: x[1], reverse=True)
    return [dominio for dominio, _ in scores]
