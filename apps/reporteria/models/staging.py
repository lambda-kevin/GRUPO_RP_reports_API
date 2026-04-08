"""
Modelos de Staging para Saint (SQL Server → PostgreSQL)
Tablas temporales para extracción ETL desde EnterpriseAdmin_RP
"""
from django.db import models


class StagingCliente(models.Model):
    """
    Staging de clientes desde Saint (SACLIE)
    Extracción diaria vía sync_saint.py
    """
    codigo_cliente = models.CharField(max_length=15, unique=True, help_text="CodClie de Saint")
    nit = models.CharField(max_length=25, db_index=True, help_text="ID3 - NIT del cliente")
    nombre = models.CharField(max_length=60, help_text="Descrip - Razón social")
    direccion = models.CharField(max_length=60, blank=True)
    telefono = models.CharField(max_length=30, blank=True)
    email = models.CharField(max_length=60, blank=True)
    
    # Comercial
    vendedor = models.CharField(max_length=10, blank=True)
    convenio = models.CharField(max_length=10, blank=True)
    activo = models.BooleanField(default=True)
    
    # Crédito
    es_credito = models.BooleanField(default=False)
    limite_credito = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    dias_credito = models.IntegerField(default=0)
    saldo_total = models.DecimalField(max_digits=15, decimal_places=2, default=0, help_text="Saldo acumulado del cliente")
    
    # Control
    fecha_sync = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'staging_clientes'
        verbose_name = 'Staging Cliente'
        verbose_name_plural = 'Staging Clientes'
        ordering = ['nombre']
    
    def __str__(self):
        return f"{self.nombre} ({self.nit})"


class StagingFactura(models.Model):
    """
    Staging de facturas desde Saint (SAFACT)
    Solo facturas con saldo pendiente (SaldoAct > 0)
    """
    numero_factura = models.CharField(max_length=20, db_index=True, help_text="NumeroD")
    id_interno = models.IntegerField(unique=True, help_text="NroUnico - PK en Saint")
    tipo_factura = models.CharField(max_length=1, default='A')
    
    # Relación cliente
    codigo_cliente = models.CharField(max_length=15, db_index=True)
    cliente_nit = models.CharField(max_length=25)
    cliente_nombre = models.CharField(max_length=60)
    
    # Fechas
    fecha_emision = models.DateField()
    fecha_vencimiento = models.DateField(db_index=True)
    
    # Montos
    valor_total = models.DecimalField(max_digits=15, decimal_places=2)
    valor_credito = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    pagos_aplicados = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    notas_credito = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    notas_debito = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    saldo_pendiente = models.DecimalField(max_digits=15, decimal_places=2, help_text="SaldoAct")
    
    # Comercial
    vendedor = models.CharField(max_length=10, blank=True)
    convenio = models.CharField(max_length=10, blank=True)
    orden_compra = models.CharField(max_length=30, blank=True)
    
    # Control
    fecha_sync = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'staging_facturas'
        verbose_name = 'Staging Factura'
        verbose_name_plural = 'Staging Facturas'
        ordering = ['-fecha_vencimiento']
        indexes = [
            models.Index(fields=['codigo_cliente', 'fecha_vencimiento']),
            models.Index(fields=['saldo_pendiente']),
            models.Index(fields=['-fecha_emision']),
        ]
    
    def __str__(self):
        return f"{self.numero_factura} - {self.cliente_nombre}"
    
    @property
    def dias_mora(self):
        """Calcula días de mora desde fecha de vencimiento"""
        from datetime import date
        if self.fecha_vencimiento:
            delta = date.today() - self.fecha_vencimiento
            return max(0, delta.days)
        return 0
    
    @property
    def bucket_antiguedad(self):
        """Categoriza la factura por antigüedad"""
        dias = self.dias_mora
        if dias <= 0:
            return 'VIGENTE'
        elif dias <= 30:
            return '1-30'
        elif dias <= 60:
            return '31-60'
        elif dias <= 90:
            return '61-90'
        elif dias <= 180:
            return '91-180'
        else:
            return '+180'
