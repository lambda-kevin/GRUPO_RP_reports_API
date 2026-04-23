from django.db import connection, models, transaction
from django_fsm import FSMField

from apps.catalogo.models import Ciudad, Institucion, Instrumentador, Marca, Producto, Sede
from apps.core.models import BaseModel, SoftDeleteModel

from .states import PedidoStateMachine


class AplicaMotivo(models.TextChoices):
    CANCELACION = "cancelacion", "Cancelación"
    NEGACION = "negacion", "Negación"
    AMBOS = "ambos", "Ambos"


class MotivoCancelacion(BaseModel):
    descripcion = models.CharField(max_length=255)
    aplica_para = models.CharField(max_length=20, choices=AplicaMotivo.choices, default=AplicaMotivo.AMBOS)
    activo = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Motivo de cancelación"
        verbose_name_plural = "Motivos de cancelación"

    def __str__(self):
        return self.descripcion


class CanalEntrada(models.TextChoices):
    CORREO = "correo", "Correo"
    CHAT = "chat", "Chat"
    LLAMADA = "llamada", "Llamada"
    COMERCIAL_DIRECTA = "comercial_directa", "Comercial directa"
    APLICATIVO = "aplicativo", "Aplicativo"


class EstadoPedido(models.TextChoices):
    BORRADOR = "borrador", "Borrador"
    EN_PLANEACION = "en_planeacion", "En planeación"
    CONFIRMADO = "confirmado", "Confirmado"
    REMISIONADO = "remisionado", "Remisionado"
    FACTURADO = "facturado", "Facturado"
    CANCELADO = "cancelado", "Cancelado"
    NEGADO = "negado", "Negado"


class Pedido(PedidoStateMachine, SoftDeleteModel):
    consecutivo = models.BigIntegerField(unique=True, editable=False)
    sede_origen = models.ForeignKey(Sede, on_delete=models.PROTECT, related_name="pedidos")
    ciudad_destino = models.ForeignKey(Ciudad, on_delete=models.PROTECT, related_name="pedidos")
    institucion = models.ForeignKey(Institucion, on_delete=models.PROTECT, related_name="pedidos")
    canal_entrada = models.CharField(max_length=30, choices=CanalEntrada.choices)
    fecha_cirugia = models.DateTimeField()
    paciente_nombre = models.CharField(max_length=500)
    paciente_documento = models.CharField(max_length=50, null=True, blank=True)
    eps_pagador = models.CharField(max_length=300, null=True, blank=True)
    diagnostico = models.TextField()
    comentarios = models.TextField(blank=True)
    estado = FSMField(default=EstadoPedido.BORRADOR, protected=True)
    comercial = models.ForeignKey(
        "usuarios.CustomUser",
        on_delete=models.PROTECT,
        related_name="pedidos_comerciales",
        limit_choices_to={"rol": "comercial"},
    )
    marca_definida = models.ForeignKey(Marca, null=True, blank=True, on_delete=models.PROTECT, related_name="pedidos")
    saint_pedido_id = models.CharField(max_length=50, null=True, blank=True)
    saint_sync_at = models.DateTimeField(null=True, blank=True)
    saint_sync_error = models.TextField(blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["estado", "sede_origen"]),
            models.Index(fields=["fecha_cirugia"]),
            models.Index(fields=["institucion", "estado"]),
        ]
        verbose_name = "Pedido"
        verbose_name_plural = "Pedidos"

    def __str__(self):
        return f"Pedido #{self.consecutivo}"

    @staticmethod
    def _next_consecutivo():
        with connection.cursor() as cursor:
            cursor.execute("CREATE SEQUENCE IF NOT EXISTS pedido_consecutivo_seq START 1")
            cursor.execute("SELECT nextval('pedido_consecutivo_seq')")
            return cursor.fetchone()[0]

    def save(self, *args, **kwargs):
        if not self.consecutivo:
            with transaction.atomic():
                self.consecutivo = self._next_consecutivo()
                return super().save(*args, **kwargs)
        return super().save(*args, **kwargs)


class ItemPedido(BaseModel):
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name="items")
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="items_pedido")
    cantidad = models.PositiveIntegerField()
    marca_alternativa = models.ForeignKey(Marca, null=True, blank=True, on_delete=models.SET_NULL)
    observacion = models.TextField(blank=True)

    class Meta:
        verbose_name = "Item de pedido"
        verbose_name_plural = "Items de pedido"

    def __str__(self):
        return f"{self.producto} x {self.cantidad}"


class AsignacionSoporte(BaseModel):
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name="asignaciones_soporte")
    instrumentador = models.ForeignKey(Instrumentador, on_delete=models.PROTECT, related_name="asignaciones")
    notificacion_enviada = models.BooleanField(default=False)
    notificacion_enviada_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ("pedido", "instrumentador")
        verbose_name = "Asignacion de soporte"
        verbose_name_plural = "Asignaciones de soporte"

    def __str__(self):
        return f"{self.pedido} - {self.instrumentador}"


class HistorialEstado(BaseModel):
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name="historial_estados")
    estado_anterior = models.CharField(max_length=40)
    estado_nuevo = models.CharField(max_length=40)
    motivo = models.ForeignKey(MotivoCancelacion, null=True, blank=True, on_delete=models.PROTECT)
    observacion = models.TextField(blank=True)
    usuario = models.ForeignKey("usuarios.CustomUser", null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        verbose_name = "Historial de estado"
        verbose_name_plural = "Historial de estados"


class NegacionPedido(BaseModel):
    pedido = models.OneToOneField(Pedido, on_delete=models.CASCADE, related_name="negacion")
    motivo = models.ForeignKey(MotivoCancelacion, on_delete=models.PROTECT, related_name="negaciones")
    observacion = models.TextField()
    productos_faltantes = models.ManyToManyField(Producto, related_name="negaciones")

    class Meta:
        verbose_name = "Negacion de pedido"
        verbose_name_plural = "Negaciones de pedidos"
