from django.db import models


class ConsolidacionBancos(models.Model):
    fecha_descarga = models.DateTimeField()
    fecha_reporte = models.DateField(null=True, blank=True)
    archivo_excel = models.TextField(null=True, blank=True)
    fue_modificado = models.BooleanField(default=False)
    total_bancos = models.IntegerField(default=0)
    total_transacciones = models.IntegerField(default=0)

    class Meta:
        managed = False
        db_table = "consolidaciones_bancos"
        ordering = ["-fecha_descarga"]
        verbose_name = "Consolidación de bancos"
        verbose_name_plural = "Consolidaciones de bancos"

    def __str__(self):
        return f"Consolidación {self.id} — {self.fecha_reporte}"


class TransaccionBancos(models.Model):
    consolidacion = models.ForeignKey(
        ConsolidacionBancos,
        on_delete=models.CASCADE,
        related_name="transacciones",
        db_column="consolidacion_id",
    )
    nombre_hoja = models.TextField(null=True, blank=True)
    banco = models.TextField()
    cuenta = models.TextField(null=True, blank=True)
    tipo_cuenta = models.TextField(null=True, blank=True)
    saldo_banco = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    fecha = models.DateField(null=True, blank=True)
    sin_cobrar = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    cobrado = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    documento = models.TextField(null=True, blank=True)
    fecha_vencimiento = models.DateField(null=True, blank=True)
    concepto = models.TextField(null=True, blank=True)
    detalle = models.TextField(null=True, blank=True)
    frecuencia = models.TextField(null=True, blank=True)
    debito = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    credito = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    es_credito = models.BooleanField()

    class Meta:
        managed = False
        db_table = "transacciones_bancos"
        ordering = ["banco", "fecha"]
        verbose_name = "Transacción de banco"
        verbose_name_plural = "Transacciones de bancos"

    def __str__(self):
        return f"{self.banco} | {self.fecha} | {'Crédito' if self.es_credito else 'Débito'}"