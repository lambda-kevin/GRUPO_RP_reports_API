from django.db import models
from django.db.models import Sum


class EstadoIdentificacion(models.TextChoices):
    IDENTIFICADO = "IDENTIFICADO", "Identificado"
    NO_IDENTIFICADO = "NO_IDENTIFICADO", "No identificado"


class VentanaVencimiento(models.TextChoices):
    V_0_30 = "0-30", "0 a 30 dias"
    V_31_60 = "31-60", "31 a 60 dias"
    V_61_90 = "61-90", "61 a 90 dias"
    V_91_180 = "91-180", "91 a 180 dias"
    V_MAS_180 = ">180", "Mas de 180 dias"

class StagingCliente(models.Model):
    cod_cliente = models.CharField(db_column="CodClie", max_length=20, primary_key=True)
    nombre = models.CharField(db_column="Descrip", max_length=255)
    nit = models.CharField(db_column="ID3", max_length=30, blank=True, null=True)
    last_synced = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "staging_clientes"

class StagingFactura(models.Model):
    numerod = models.CharField(db_column="NumeroD", max_length=20, primary_key=True)
    cod_cliente = models.CharField(db_column="CodClie", max_length=20)
    monto = models.DecimalField(db_column="Monto", max_digits=28, decimal_places=2)
    saldo = models.DecimalField(db_column="Saldo", max_digits=28, decimal_places=2, default=0)
    fecha = models.DateField(db_column="FechaE")
    fecha_vencimiento = models.DateField(db_column="FechaV", null=True, blank=True)
    tipofac = models.CharField(db_column="TipoFac", max_length=1)
    last_synced = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "staging_facturas"
        indexes = [
            models.Index(fields=["fecha"]),
            models.Index(fields=["cod_cliente"]),
        ]

class StagingMovimiento(models.Model):
    cod_banco = models.CharField(db_column="CodBanc", max_length=10)
    cod_cliente = models.CharField(db_column="CodBene", max_length=20, null=True, blank=True)
    monto = models.DecimalField(db_column="Monto", max_digits=28, decimal_places=2)
    fecha = models.DateField(db_column="Fecha")
    referencia = models.CharField(db_column="Documento", max_length=50, primary_key=True)
    estado_identificacion = models.CharField(
        max_length=20,
        choices=EstadoIdentificacion.choices,
        default=EstadoIdentificacion.NO_IDENTIFICADO,
    )
    last_synced = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "staging_movimientos"
        indexes = [
            models.Index(fields=["fecha"]),
            models.Index(fields=["cod_cliente"]),
            models.Index(fields=["estado_identificacion"]),
        ]

    @classmethod
    def obtener_reporte_diario(cls):
        return (
            cls.objects.values("cod_banco", "estado_identificacion")
            .annotate(total=Sum("monto"))
            .order_by("cod_banco", "estado_identificacion")
        )

class StagingCirugia(models.Model):
    """HU-13: Datos crudos de cirugías desde Saint."""
    numero_d = models.CharField(max_length=50, primary_key=True)
    cod_cliente = models.CharField(max_length=20)
    fecha = models.DateField()
    monto = models.DecimalField(max_digits=28, decimal_places=2, default=0)
    last_synced = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "staging_cirugias"

class CarteraPareto(models.Model):
    fecha_corte = models.DateField(db_index=True)
    cod_cliente = models.CharField(max_length=20, db_index=True)
    cliente = models.CharField(max_length=255)
    deuda_total = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        db_table = "saint_cartera_pareto"
        unique_together = ("fecha_corte", "cod_cliente")


class GastoNoFacturado(models.Model):
    fecha_corte = models.DateField(db_index=True)
    pedido_id = models.CharField(max_length=50) # Cambiado a CharField para mayor flexibilidad
    referencia = models.CharField(max_length=50)
    fecha_cirugia = models.DateField()
    dias_sin_factura = models.IntegerField()

    class Meta:
        db_table = "saint_gastos_no_facturados"
        unique_together = ("fecha_corte", "pedido_id")

class AuditLogSync(models.Model):
    start_time = models.DateTimeField()
    end_time = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=50)
    records_processed = models.IntegerField(default=0)
    error_message = models.TextField(null=True, blank=True)
    discarded_records = models.IntegerField(default=0)
    quality_report = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "saint_sync_audit_log"
