from django.db import models

from apps.core.models import BaseModel


class SnapBancos(BaseModel):
    fecha_corte = models.DateField()
    banco = models.CharField(max_length=100)
    total_ingresos = models.DecimalField(max_digits=18, decimal_places=4)
    identificados = models.DecimalField(max_digits=18, decimal_places=4)
    no_identificados = models.DecimalField(max_digits=18, decimal_places=4)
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
    vigente = models.DecimalField(max_digits=18, decimal_places=4)
    dias_1_30 = models.DecimalField(max_digits=18, decimal_places=4)
    dias_31_60 = models.DecimalField(max_digits=18, decimal_places=4)
    dias_61_90 = models.DecimalField(max_digits=18, decimal_places=4)
    dias_91_180 = models.DecimalField(max_digits=18, decimal_places=4)
    mas_180_dias = models.DecimalField(max_digits=18, decimal_places=4)
    total_deuda = models.DecimalField(max_digits=18, decimal_places=4)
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


class SnapCarteraLinea(BaseModel):
    """
    Cartera por (cliente, línea/CodVend) desde SAACXC vía TR.CodVend.
    Un cliente puede tener múltiples filas (una por línea con saldo).
    Fuente: _consultar_cartera_saint → ETLCarteraLineas.
    """
    fecha_corte    = models.DateField()
    cliente_nit    = models.CharField(max_length=20)
    cliente_nombre = models.CharField(max_length=200)
    cod_vend       = models.CharField(max_length=20, blank=True, default='')
    vendedor       = models.CharField(max_length=100, blank=True, default='')
    linea          = models.CharField(max_length=100, blank=True, default='')
    ciudad         = models.CharField(max_length=100, blank=True, default='')
    convenio       = models.CharField(max_length=100, blank=True, default='')
    vigente        = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    dias_1_30      = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    dias_31_60     = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    dias_61_90     = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    dias_91_180    = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    mas_180_dias   = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    total_deuda    = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    dias_mora_max  = models.IntegerField(default=0)

    class Meta:
        unique_together = ('fecha_corte', 'cliente_nit', 'cod_vend')
        verbose_name = 'Snapshot cartera por línea'
        verbose_name_plural = 'Snapshots cartera por línea'


class SnapTesoreria(BaseModel):
    """
    Snapshot del dashboard de tesorería (SAACXP + SAFACT → Postgres).
    Se regenera nightly vía ETLTesoreria para eliminar dependencia de VPN en lectura.
    """
    año = models.PositiveSmallIntegerField()
    mes = models.PositiveSmallIntegerField(null=True, blank=True)
    tipo_proveedor = models.CharField(max_length=20, default="todos")
    datos_json = models.JSONField()
    generado_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("año", "mes", "tipo_proveedor")
        verbose_name = "Snapshot de tesorería"
        verbose_name_plural = "Snapshots de tesorería"

    def __str__(self):
        mes_str = f"mes={self.mes}" if self.mes else "año_completo"
        return f"SnapTesoreria {self.año} {mes_str} [{self.tipo_proveedor}]"


class SnapFactura(BaseModel):
    """
    Facturas abiertas (Saldo > 0) desde SAACXC → Postgres.
    Un registro por factura. ETLFacturas carga nightly con VPN.
    """
    fecha_corte      = models.DateField()
    cliente_nit      = models.CharField(max_length=20)
    cliente_nombre   = models.CharField(max_length=200)
    num_doc          = models.CharField(max_length=50)
    fecha_emision    = models.DateField(null=True, blank=True)
    fecha_vencimiento = models.DateField(null=True, blank=True)
    saldo            = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    vendedor         = models.CharField(max_length=100, blank=True, default='')

    class Meta:
        unique_together = ('fecha_corte', 'cliente_nit', 'num_doc')
        verbose_name = 'Snapshot de facturas'
        verbose_name_plural = 'Snapshots de facturas'
        indexes = [
            models.Index(fields=['fecha_corte', 'cliente_nit']),
            models.Index(fields=['fecha_corte', 'fecha_vencimiento']),
        ]


class SnapSaldoFavor(BaseModel):
    """
    Adelantos / saldo a favor por cliente (TipoCxc='41', Saldo>0 en SAACXC).
    Un registro por (fecha_corte, cliente_nit) — ya agregado a nivel de BD por el ETL.
    Permite mostrar el neto real del cliente sin requerir VPN en lectura.
    """
    fecha_corte        = models.DateField(db_index=True)
    cliente_nit        = models.CharField(max_length=20, db_index=True)
    cliente_nombre     = models.CharField(max_length=200, blank=True, default='')
    num_documentos     = models.PositiveIntegerField(default=0)
    total_saldo_favor  = models.DecimalField(max_digits=18, decimal_places=4, default=0)

    class Meta:
        unique_together = ('fecha_corte', 'cliente_nit')
        indexes = [
            models.Index(fields=['fecha_corte', 'total_saldo_favor']),
        ]
        verbose_name        = 'Snapshot saldo a favor'
        verbose_name_plural = 'Snapshots saldo a favor'

    def __str__(self):
        return f"{self.cliente_nit} | {self.fecha_corte} | ${self.total_saldo_favor:,.0f}"


class SnapAsesor(BaseModel):
    """
    Asesor comercial asignado a cada cliente por línea, desde SACLIE_01.
    Un registro por (fecha_corte, cliente_nit).
    asesor_maxilo/asesor_ortopedia = nombre normalizado del asesor para cada línea.
    """
    fecha_corte      = models.DateField(db_index=True)
    cliente_nit      = models.CharField(max_length=20, db_index=True)
    cliente_nombre   = models.CharField(max_length=200, blank=True, default='')
    asesor_maxilo    = models.CharField(max_length=100, blank=True, default='')
    asesor_ortopedia = models.CharField(max_length=100, blank=True, default='')

    class Meta:
        unique_together = ('fecha_corte', 'cliente_nit')
        verbose_name        = 'Snapshot asesor'
        verbose_name_plural = 'Snapshots asesores'

    def __str__(self):
        return f"{self.cliente_nit} | {self.asesor_maxilo or self.asesor_ortopedia} | {self.fecha_corte}"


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