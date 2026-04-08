import random

from .mapper import mapear_pedido_a_saint


class SaintSyncClient:
    def sincronizar_pedido(self, pedido):
        payload = mapear_pedido_a_saint(pedido)
        if not payload["items"]:
            raise ValueError("No se puede sincronizar un pedido sin items")
        saint_id = f"SAINT-{pedido.consecutivo}-{random.randint(1000, 9999)}"
        return {"saint_pedido_id": saint_id, "payload": payload}