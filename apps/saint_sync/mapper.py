from typing import Any


def mapear_pedido_a_saint(pedido) -> dict[str, Any]:
    return {
        "consecutivo": pedido.consecutivo,
        "fecha_cirugia": pedido.fecha_cirugia.isoformat(),
        "institucion": pedido.institucion.nombre,
        "ciudad": pedido.ciudad_destino.nombre,
        "paciente": {
            "nombre": pedido.paciente_nombre,
            "documento": pedido.paciente_documento,
            "eps": pedido.eps_pagador,
        },
        "comercial": pedido.comercial.username,
        "marca": pedido.marca_definida.nombre if pedido.marca_definida else None,
        "items": [
            {
                "sku": item.producto.sku,
                "nombre": item.producto.nombre,
                "cantidad": item.cantidad,
            }
            for item in pedido.items.select_related("producto")
        ],
    }