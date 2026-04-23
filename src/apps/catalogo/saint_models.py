from django.db import models


class SaintCliente(models.Model):
    codigo = models.CharField(max_length=20, primary_key=True)
    nombre = models.CharField(max_length=255)
    nit = models.CharField(max_length=30)

    class Meta:
        managed = False
        app_label = "catalogo_saint"
        db_table = "saint_clientes"


class SaintMovimientoBanco(models.Model):
    id = models.BigAutoField(primary_key=True)
    fecha = models.DateField()
    banco = models.CharField(max_length=100)
    monto = models.DecimalField(max_digits=18, decimal_places=2)
    cliente_nit = models.CharField(max_length=30, null=True)

    class Meta:
        managed = False
        app_label = "catalogo_saint"
        db_table = "saint_movimientos_banco"


class SaintCartera(models.Model):
    id = models.BigAutoField(primary_key=True)
    fecha_corte = models.DateField()
    cliente_nit = models.CharField(max_length=30)
    cliente_nombre = models.CharField(max_length=255)
    vigente = models.DecimalField(max_digits=18, decimal_places=2)
    dias_1_30 = models.DecimalField(max_digits=18, decimal_places=2)
    dias_31_60 = models.DecimalField(max_digits=18, decimal_places=2)
    dias_61_90 = models.DecimalField(max_digits=18, decimal_places=2)
    dias_91_180 = models.DecimalField(max_digits=18, decimal_places=2)
    mas_180_dias = models.DecimalField(max_digits=18, decimal_places=2)
    total_deuda = models.DecimalField(max_digits=18, decimal_places=2)
    ultima_factura = models.DateField(null=True)

    class Meta:
        managed = False
        app_label = "catalogo_saint"
        db_table = "saint_cartera"