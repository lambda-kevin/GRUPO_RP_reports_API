from django.db import models

from apps.core.models import BaseModel


class SnapBancos(BaseModel):
    fecha_corte = models.DateField()
    banco = models.CharField(max_length=100)
    total_ingresos = models.DecimalField(max_digits=18, decimal_places=2)
    identificados = models.DecimalField(max_digits=18, decimal_places=2)
    no_identificados = models.DecimalField(max_digits=18, decimal_places=2)
    cant_transacciones = models.IntegerField()
    detalle_json = models.JSONField(default=list)
    flag_cuadre = models.BooleanField(default=False)
    generado_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("fecha_corte", "banco")
        verbose_name = "Snapshot de bancos"
        verbose_name_plural = "Snapshots de bancos"


class SnapCartera(BaseModel):
    fecha_corte = models.DateField()
    cliente_nit = models.CharField(max_length=20)
    cliente_nombre = models.CharField(max_length=200)
    vigente = models.DecimalField(max_digits=18, decimal_places=2)
    dias_1_30 = models.DecimalField(max_digits=18, decimal_places=2)
    dias_31_60 = models.DecimalField(max_digits=18, decimal_places=2)
    dias_61_90 = models.DecimalField(max_digits=18, decimal_places=2)
    dias_91_180 = models.DecimalField(max_digits=18, decimal_places=2)
    mas_180_dias = models.DecimalField(max_digits=18, decimal_places=2)
    total_deuda = models.DecimalField(max_digits=18, decimal_places=2)
    ultima_factura = models.DateField(null=True, blank=True)
    # Campos adicionales para reporte ejecutivo
    proxima_fecha_vencimiento = models.DateField(null=True, blank=True)
    responsable_cobro = models.CharField(max_length=100, blank=True, default="")
    dias_mora_max = models.IntegerField(default=0)
    # Campos de dimensiones de negocio
    ciudad = models.CharField(max_length=100, blank=True, default="")
    vendedor = models.CharField(max_length=100, blank=True, default="")
    linea = models.CharField(max_length=100, blank=True, default="")

    class Meta:
        unique_together = ("fecha_corte", "cliente_nit")
        verbose_name = "Snapshot de cartera"
        verbose_name_plural = "Snapshots de cartera"

    def save(self, *args, **kwargs):
        # Calcular días de mora máximo automáticamente
        if self.mas_180_dias > 0:
            self.dias_mora_max = 180
        elif self.dias_91_180 > 0:
            self.dias_mora_max = 91
        elif self.dias_61_90 > 0:
            self.dias_mora_max = 61
        elif self.dias_31_60 > 0:
            self.dias_mora_max = 31
        elif self.dias_1_30 > 0:
            self.dias_mora_max = 1
        else:
            self.dias_mora_max = 0
        super().save(*args, **kwargs)


class AnalisisCarteraIA(BaseModel):
    """
    Almacena análisis generados por IA (Claude) sobre el estado de la cartera
    """
    fecha_corte = models.DateField()
    contenido_html = models.TextField(help_text="Análisis narrativo en HTML generado por Claude")
    prompt_usado = models.TextField(blank=True, help_text="Prompt enviado a la IA")
    modelo = models.CharField(max_length=50, default="claude-opus-4", help_text="Modelo de IA usado")
    tokens_usados = models.IntegerField(null=True, blank=True)
    tiempo_generacion = models.FloatField(null=True, blank=True, help_text="Segundos")
    generado_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        verbose_name = "Análisis IA de Cartera"
        verbose_name_plural = "Análisis IA de Cartera"
        ordering = ['-fecha_corte', '-generado_at']
        
    def __str__(self):
        return f"Análisis IA {self.fecha_corte}"