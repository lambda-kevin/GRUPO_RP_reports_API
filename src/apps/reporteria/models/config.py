from django.db import models

from apps.core.models import BaseModel


class TipoReporte(models.TextChoices):
    BANCOS_DIARIO = "bancos_diario", "Bancos diario"
    CARTERA_VENCIMIENTO = "cartera_vencimiento", "Cartera vencimiento"
    CARTERA_PARETO = "cartera_pareto", "Cartera pareto"
    VENTAS = "ventas", "Ventas"


class CanalDestino(models.TextChoices):
    EMAIL = "email", "Email"
    WHATSAPP = "whatsapp", "WhatsApp"


class FormatoDestino(models.TextChoices):
    PDF = "pdf", "PDF"
    EXCEL = "excel", "Excel"
    AMBOS = "ambos", "Ambos"


class DestinatarioReporte(BaseModel):
    tipo_reporte = models.CharField(max_length=40, choices=TipoReporte.choices)
    rol = models.CharField(max_length=50)
    canal = models.CharField(max_length=20, choices=CanalDestino.choices)
    destinatario = models.CharField(max_length=200)
    formato = models.CharField(max_length=20, choices=FormatoDestino.choices, default=FormatoDestino.PDF)
    activo = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Destinatario de reporte"
        verbose_name_plural = "Destinatarios de reportes"


class EstadoSync(models.TextChoices):
    PENDIENTE = "pendiente", "Pendiente"
    CORRIENDO = "corriendo", "Corriendo"
    OK = "ok", "OK"
    ERROR = "error", "Error"


class MetaSincronizacion(models.Model):
    pipeline_nombre = models.CharField(max_length=100, primary_key=True)
    ultima_ejecucion_ok = models.DateTimeField(null=True, blank=True)
    ultimo_checksum = models.CharField(max_length=64, blank=True)
    registros_procesados = models.IntegerField(default=0)
    estado = models.CharField(max_length=20, choices=EstadoSync.choices, default=EstadoSync.PENDIENTE)
    error_detalle = models.TextField(blank=True)

    class Meta:
        verbose_name = "Meta de sincronizacion"
        verbose_name_plural = "Metas de sincronizacion"


class ConfigUmbral(BaseModel):
    nombre = models.CharField(max_length=100, unique=True)
    valor = models.DecimalField(max_digits=18, decimal_places=2)
    activo = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Configuracion de umbral"
        verbose_name_plural = "Configuraciones de umbrales"


class ConfigVentanas(BaseModel):
    nombre = models.CharField(max_length=100, unique=True)
    hora_inicio = models.TimeField()
    hora_fin = models.TimeField()
    activo = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Configuracion de ventana"
        verbose_name_plural = "Configuraciones de ventanas"


class GrupoEmpresarial(BaseModel):
    nombre = models.CharField(max_length=100, unique=True)
    peso = models.PositiveSmallIntegerField(
        default=99, help_text="Orden de visualización (menor = primero)"
    )
    activo = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Grupo empresarial"
        verbose_name_plural = "Grupos empresariales"
        ordering = ["peso", "nombre"]

    def __str__(self):
        return self.nombre


class MiembroGrupoEmpresarial(BaseModel):
    grupo = models.ForeignKey(
        GrupoEmpresarial,
        on_delete=models.CASCADE,
        related_name="miembros",
        verbose_name="Grupo",
    )
    nombre_cliente = models.CharField(
        max_length=300,
        help_text="Nombre del cliente tal como aparece en Saint",
    )
    activo = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Miembro de grupo"
        verbose_name_plural = "Miembros de grupos"
        unique_together = [["grupo", "nombre_cliente"]]

    def __str__(self):
        return f"{self.nombre_cliente} → {self.grupo.nombre}"