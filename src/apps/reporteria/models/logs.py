from django.db import models

from apps.core.models import BaseModel


class EstadoEnvio(models.TextChoices):
    OK = "ok", "OK"
    ERROR = "error", "Error"


class LogEnvio(BaseModel):
    tipo_reporte = models.CharField(max_length=50)
    canal = models.CharField(max_length=20)
    destinatario = models.CharField(max_length=200)
    estado = models.CharField(max_length=20, choices=EstadoEnvio.choices)
    detalle = models.TextField(blank=True)
    archivo = models.CharField(max_length=500, blank=True)

    class Meta:
        verbose_name = "Log de envío"
        verbose_name_plural = "Logs de envíos"