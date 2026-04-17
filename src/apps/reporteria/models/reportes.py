import uuid
from django.db import models
from django.contrib.auth import get_user_model

from apps.core.models import BaseModel

User = get_user_model()


class ReporteTemplate(BaseModel):
    """
    Plantillas reutilizables de reportes de cartera.
    Define la estructura y parámetros por defecto de cada tipo de reporte.
    """
    TIPO_REPORTE_CHOICES = [
        ('cartera', 'Cartera'),
        ('bancos', 'Bancos'),
        ('mixto', 'Mixto'),
    ]
    
    FORMATO_CHOICES = [
        ('pdf', 'PDF'),
        ('excel', 'Excel'),
        ('ambos', 'PDF y Excel'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    nombre = models.CharField(max_length=100, unique=True, help_text="Nombre del template (ej: Reporte Mensual)")
    descripcion = models.TextField(blank=True, help_text="Descripción detallada del reporte")
    tipo_reporte = models.CharField(max_length=50, choices=TIPO_REPORTE_CHOICES, default='cartera')
    formato_salida = models.CharField(max_length=20, choices=FORMATO_CHOICES, default='ambos')
    
    # Configuración de filtros por defecto (JSON)
    parametros_json = models.JSONField(
        default=dict,
        blank=True,
        help_text="Parámetros por defecto: rango_dias, nivel_riesgo, incluir_graficos, nivel_detalle, etc."
    )
    
    # Configuración visual
    incluir_graficos = models.BooleanField(default=True, help_text="Incluir gráficos visuales en el reporte")
    nivel_detalle = models.CharField(
        max_length=20,
        choices=[('ejecutivo', 'Ejecutivo'), ('detallado', 'Detallado'), ('completo', 'Completo')],
        default='detallado'
    )
    
    # Estado
    activo = models.BooleanField(default=True)
    orden = models.IntegerField(default=0, help_text="Orden de visualización")
    
    class Meta:
        ordering = ['orden', 'nombre']
        verbose_name = 'Template de Reporte'
        verbose_name_plural = 'Templates de Reportes'
    
    def __str__(self):
        return self.nombre


class ReporteGenerado(BaseModel):
    """
    Registro de reportes generados por los usuarios.
    Almacena los archivos PDF/Excel y los parámetros usados.
    """
    ESTADO_CHOICES = [
        ('generando', 'Generando'),
        ('completado', 'Completado'),
        ('error', 'Error'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    template = models.ForeignKey(
        ReporteTemplate, 
        on_delete=models.SET_NULL, 
        null=True, 
        related_name='reportes_generados'
    )
    usuario = models.ForeignKey(
        User, 
        on_delete=models.CASCADE, 
        related_name='reportes_generados'
    )
    
    # Metadata
    fecha_generacion = models.DateTimeField(auto_now_add=True)
    parametros_json = models.JSONField(
        default=dict,
        help_text="Parámetros específicos usados en esta generación"
    )
    
    # Archivos generados
    archivo_pdf = models.FileField(
        upload_to='reportes/pdf/%Y/%m/',
        blank=True,
        null=True,
        help_text="Archivo PDF generado"
    )
    archivo_excel = models.FileField(
        upload_to='reportes/excel/%Y/%m/',
        blank=True,
        null=True,
        help_text="Archivo Excel generado"
    )
    
    # Estado y métricas
    estado = models.CharField(max_length=20, choices=ESTADO_CHOICES, default='generando')
    tiempo_generacion = models.FloatField(
        null=True, 
        blank=True, 
        help_text="Tiempo en segundos que tomó generar el reporte"
    )
    mensaje_error = models.TextField(blank=True, help_text="Mensaje de error si falla la generación")
    
    # Datos calculados del reporte
    total_cartera = models.DecimalField(
        max_digits=18, 
        decimal_places=2, 
        null=True, 
        blank=True,
        help_text="Total de cartera incluido en el reporte"
    )
    total_clientes = models.IntegerField(
        null=True,
        blank=True,
        help_text="Cantidad de clientes en el reporte"
    )
    fecha_corte_datos = models.DateField(
        null=True,
        blank=True,
        help_text="Fecha de corte de los datos usados"
    )
    
    class Meta:
        ordering = ['-fecha_generacion']
        verbose_name = 'Reporte Generado'
        verbose_name_plural = 'Reportes Generados'
        indexes = [
            models.Index(fields=['-fecha_generacion']),
            models.Index(fields=['usuario', '-fecha_generacion']),
            models.Index(fields=['estado']),
        ]
    
    def __str__(self):
        template_name = self.template.nombre if self.template else 'Sin template'
        return f"{template_name} - {self.fecha_generacion.strftime('%d/%m/%Y %H:%M')}"
    
    @property
    def nombre_archivo_pdf(self):
        """Genera nombre descriptivo para el archivo PDF"""
        if self.template:
            fecha = self.fecha_generacion.strftime('%Y%m%d_%H%M')
            return f"Reporte_{self.template.nombre.replace(' ', '_')}_{fecha}.pdf"
        return f"Reporte_{self.id}.pdf"
    
    @property
    def nombre_archivo_excel(self):
        """Genera nombre descriptivo para el archivo Excel"""
        if self.template:
            fecha = self.fecha_generacion.strftime('%Y%m%d_%H%M')
            return f"Reporte_{self.template.nombre.replace(' ', '_')}_{fecha}.xlsx"
        return f"Reporte_{self.id}.xlsx"


class ReporteConfiguracion(BaseModel):
    """
    Configuración personal de reportes para cada usuario.
    Guarda templates favoritos y preferencias por defecto.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    usuario = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='configuracion_reportes'
    )
    
    # Templates favoritos (array de UUIDs)
    templates_favoritos = models.JSONField(
        default=list,
        blank=True,
        help_text="Lista de IDs de templates marcados como favoritos"
    )
    
    # Preferencias por defecto
    preferencias_json = models.JSONField(
        default=dict,
        blank=True,
        help_text="Configuración por defecto del usuario: formato preferido, filtros habituales, etc."
    )
    
    # Notificaciones
    notificar_por_email = models.BooleanField(
        default=False,
        help_text="Enviar reporte por email cuando se genere"
    )
    email_destino = models.EmailField(
        blank=True,
        help_text="Email alternativo para envío (si está vacío usa el email del usuario)"
    )
    
    class Meta:
        verbose_name = 'Configuración de Reportes'
        verbose_name_plural = 'Configuraciones de Reportes'
    
    def __str__(self):
        return f"Config de {self.usuario.username}"
    
    def agregar_favorito(self, template_id):
        """Agrega un template a favoritos"""
        if str(template_id) not in self.templates_favoritos:
            self.templates_favoritos.append(str(template_id))
            self.save()
    
    def quitar_favorito(self, template_id):
        """Quita un template de favoritos"""
        if str(template_id) in self.templates_favoritos:
            self.templates_favoritos.remove(str(template_id))
            self.save()
    
    def es_favorito(self, template_id):
        """Verifica si un template es favorito"""
        return str(template_id) in self.templates_favoritos
