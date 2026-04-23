from django.apps import AppConfig


class PedidosConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.operativo.pedidos"
    label = "pedidos"
    verbose_name = "Pedidos"
