from django.db import models

from apps.core.models import BaseModel, SoftDeleteModel


class CanalConversacion(models.TextChoices):
    WHATSAPP = "whatsapp", "WhatsApp"
    WEB = "web", "Web"


class RolMensaje(models.TextChoices):
    USER = "user", "Usuario"
    ASSISTANT = "assistant", "Asistente"


class ConversacionAgente(BaseModel):
    canal = models.CharField(max_length=20, choices=CanalConversacion.choices)
    usuario_id = models.CharField(max_length=100)
    nombre = models.CharField(max_length=100, blank=True, default="")
    activa = models.BooleanField(default=True)

    def __str__(self):
        nombre_display = self.nombre or f"{self.usuario_id} ({self.canal})"
        return nombre_display


class MensajeAgente(SoftDeleteModel):
    conversacion = models.ForeignKey(ConversacionAgente, on_delete=models.CASCADE, related_name="mensajes")
    rol = models.CharField(max_length=20, choices=RolMensaje.choices)
    contenido = models.TextField()
    dominio_detectado = models.CharField(max_length=50, blank=True)
    tokens_usados = models.IntegerField(null=True, blank=True)
    latencia_ms = models.IntegerField(null=True, blank=True)


class ConfiguracionAgente(BaseModel):
    destinatario_principal_ia = models.EmailField(
        blank=True,
        help_text="Correo principal para recibir consultas/respuestas del chat IA del admin.",
    )
    activo = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Destinatario principal IA"
        verbose_name_plural = "Destinatario principal IA"

    def __str__(self):
        return self.destinatario_principal_ia or "Sin definir"
