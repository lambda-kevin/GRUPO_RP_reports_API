from celery import shared_task
from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from apps.saint_sync.client import SaintSyncClient

from .models import AsignacionSoporte, Pedido


@shared_task(bind=True, max_retries=3)
def notificar_soporte_asignado(self, asignacion_id):
    try:
        asignacion = AsignacionSoporte.objects.select_related(
            "pedido",
            "pedido__institucion",
            "pedido__ciudad_destino",
            "pedido__comercial",
            "instrumentador",
        ).get(id=asignacion_id)
        pedido = asignacion.pedido
        instrumentador = asignacion.instrumentador
        if not instrumentador.correo:
            return
        send_mail(
            subject=f"Asignacion de soporte - Pedido #{pedido.consecutivo}",
            message=(
                f"Paciente: {pedido.paciente_nombre}\n"
                f"Institucion: {pedido.institucion.nombre}\n"
                f"Ciudad: {pedido.ciudad_destino.nombre}\n"
                f"Fecha cirugia: {pedido.fecha_cirugia}\n"
                f"Comercial: {pedido.comercial.get_full_name()}"
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[instrumentador.correo],
            fail_silently=False,
        )
        asignacion.notificacion_enviada = True
        asignacion.notificacion_enviada_at = timezone.now()
        asignacion.save(update_fields=["notificacion_enviada", "notificacion_enviada_at", "updated_at"])
    except Exception as exc:
        raise self.retry(exc=exc)


@shared_task(bind=True, max_retries=5, default_retry_delay=120)
def sync_pedido_a_saint(self, pedido_id):
    try:
        pedido = Pedido.objects.get(id=pedido_id)
        client = SaintSyncClient()
        resultado = client.sincronizar_pedido(pedido)
        pedido.saint_pedido_id = resultado.get("saint_pedido_id")
        pedido.saint_sync_at = timezone.now()
        pedido.saint_sync_error = ""
        pedido.save(update_fields=["saint_pedido_id", "saint_sync_at", "saint_sync_error", "updated_at"])
    except Exception as exc:
        pedido = Pedido.objects.filter(id=pedido_id).first()
        if pedido:
            pedido.saint_sync_error = str(exc)
            pedido.save(update_fields=["saint_sync_error", "updated_at"])
        if self.request.retries >= self.max_retries:
            send_mail(
                subject="Fallo definitivo de sync SAINT",
                message=f"No fue posible sincronizar pedido {pedido_id}: {exc}",
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[settings.ADMIN_EMAIL],
                fail_silently=True,
            )
            return
        raise self.retry(exc=exc)


@shared_task
def alerta_pedidos_sin_planeacion():
    total = Pedido.objects.filter(estado="borrador").count()
    if total > 0:
        send_mail(
            subject="Alerta pedidos sin planeacion",
            message=f"Hay {total} pedidos en borrador pendientes por planeacion.",
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[settings.ADMIN_EMAIL],
            fail_silently=True,
        )