import httpx
from celery import shared_task
from django.conf import settings
from django.core.mail import send_mail

from apps.reporteria.models import DestinatarioReporte, LogEnvio


class WhatsAppDistribuidor:
    def _headers(self):
        return {
            "Authorization": f"Bearer {settings.WHATSAPP_TOKEN}",
            "Content-Type": "application/json",
        }

    def _url(self):
        return f"https://graph.facebook.com/v20.0/{settings.WHATSAPP_PHONE_ID}/messages"

    def _numero_autorizado(self, numero):
        return DestinatarioReporte.objects.filter(destinatario=numero, canal="whatsapp", activo=True).exists()

    def enviar_texto(self, numero, mensaje):
        if not self._numero_autorizado(numero):
            return False
        payload = {
            "messaging_product": "whatsapp",
            "to": numero,
            "type": "text",
            "text": {"body": mensaje},
        }
        with httpx.Client(timeout=30) as client:
            response = client.post(self._url(), headers=self._headers(), json=payload)
            response.raise_for_status()
        return True

    def enviar_documento(self, numero, file_path, filename):
        if not self._numero_autorizado(numero):
            return False
        payload = {
            "messaging_product": "whatsapp",
            "to": numero,
            "type": "document",
            "document": {"link": file_path, "filename": filename},
        }
        with httpx.Client(timeout=30) as client:
            response = client.post(self._url(), headers=self._headers(), json=payload)
            response.raise_for_status()
        return True


@shared_task(bind=True, max_retries=2, default_retry_delay=300)
def enviar_whatsapp_con_retry(self, numero, mensaje=None, file_path=None, filename=None, tipo_reporte=""):
    distribuidor = WhatsAppDistribuidor()
    try:
        if file_path:
            distribuidor.enviar_documento(numero=numero, file_path=file_path, filename=filename or "reporte.pdf")
        else:
            distribuidor.enviar_texto(numero=numero, mensaje=mensaje or "")
        LogEnvio.objects.create(
            tipo_reporte=tipo_reporte,
            canal="whatsapp",
            destinatario=numero,
            estado="ok",
            archivo=file_path or "",
        )
    except Exception as exc:
        LogEnvio.objects.create(
            tipo_reporte=tipo_reporte,
            canal="whatsapp",
            destinatario=numero,
            estado="error",
            detalle=str(exc),
            archivo=file_path or "",
        )
        send_mail(
            subject="Error enviando WhatsApp",
            message=f"Fallo envio a {numero}: {exc}",
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[settings.ADMIN_EMAIL],
            fail_silently=True,
        )
        raise self.retry(exc=exc)