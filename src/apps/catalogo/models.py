from django.db import models

from apps.core.models import BaseModel


class Ciudad(BaseModel):
    nombre = models.CharField(max_length=120, unique=True)
    departamento = models.CharField(max_length=120)
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name = "Ciudad"
        verbose_name_plural = "Ciudades"

    def __str__(self):
        return self.nombre


class Sede(BaseModel):
    nombre = models.CharField(max_length=120, unique=True)
    ciudad = models.ForeignKey(Ciudad, on_delete=models.PROTECT, related_name="sedes")
    direccion = models.CharField(max_length=255, blank=True)
    telefono = models.CharField(max_length=30, blank=True)
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name = "Sede"
        verbose_name_plural = "Sedes"

    def __str__(self):
        return self.nombre


class Institucion(BaseModel):
    nombre = models.CharField(max_length=255)
    nit = models.CharField(max_length=30, unique=True)
    ciudad = models.ForeignKey(Ciudad, on_delete=models.PROTECT, related_name="instituciones")
    requiere_correo_formal = models.BooleanField(default=False)
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name = "Institucion"
        verbose_name_plural = "Instituciones"

    def __str__(self):
        return self.nombre


class Marca(BaseModel):
    nombre = models.CharField(max_length=120, unique=True)
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name = "Marca"
        verbose_name_plural = "Marcas"

    def __str__(self):
        return self.nombre


class Producto(BaseModel):
    sku = models.CharField(max_length=60, unique=True)
    nombre = models.CharField(max_length=255)
    marca = models.ForeignKey(Marca, on_delete=models.PROTECT, related_name="productos")
    requiere_trazabilidad_lote = models.BooleanField(default=False)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name = "Producto"
        verbose_name_plural = "Productos"

    def __str__(self):
        return f"{self.sku} - {self.nombre}"


class ListaPrecio(BaseModel):
    nombre = models.CharField(max_length=120)
    moneda = models.CharField(max_length=10, default="COP")
    activa = models.BooleanField(default=True)

    class Meta:
        unique_together = ("nombre", "moneda")
        verbose_name = "Lista de precio"
        verbose_name_plural = "Listas de precios"

    def __str__(self):
        return self.nombre


class PrecioProducto(BaseModel):
    lista = models.ForeignKey(ListaPrecio, on_delete=models.CASCADE, related_name="precios")
    producto = models.ForeignKey(Producto, on_delete=models.CASCADE, related_name="precios")
    precio = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        unique_together = ("lista", "producto")
        verbose_name = "Precio por producto"
        verbose_name_plural = "Precios por producto"

    def __str__(self):
        return f"{self.lista} - {self.producto}"


class TipoInstrumentador(models.TextChoices):
    INTERNO = "interno", "Interno"
    EXTERNO = "externo", "Externo"


class Instrumentador(BaseModel):
    nombre = models.CharField(max_length=180)
    tipo = models.CharField(max_length=20, choices=TipoInstrumentador.choices)
    correo = models.EmailField(blank=True)
    telefono = models.CharField(max_length=50, blank=True)
    sede = models.ForeignKey(Sede, on_delete=models.PROTECT, related_name="instrumentadores")
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name = "Instrumentador"
        verbose_name_plural = "Instrumentadores"

    def __str__(self):
        return self.nombre