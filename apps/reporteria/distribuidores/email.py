import logging
from pathlib import Path

from django.conf import settings
from django.core.mail import EmailMessage

logger = logging.getLogger(__name__)


def enviar_email_con_adjunto(destinatario, asunto, mensaje, archivos=None):
    email = EmailMessage(
        subject=asunto,
        body=mensaje,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[destinatario],
    )
    for archivo in archivos or []:
        ruta = Path(archivo)
        if not ruta.exists():
            logger.error("Adjunto no encontrado para envio SMTP: %s", ruta)
            raise FileNotFoundError(f"Adjunto no encontrado: {ruta}")
        email.attach_file(ruta)
    enviados = email.send(fail_silently=False)
    logger.info("SMTP envio completado a=%s asunto=%s enviados=%s", destinatario, asunto, enviados)