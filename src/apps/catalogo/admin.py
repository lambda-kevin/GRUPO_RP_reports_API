from django.contrib import admin

from apps.core.admin import BaseModelAdmin

from .models import Ciudad, Institucion, Instrumentador, ListaPrecio, Marca, PrecioProducto, Producto, Sede


@admin.register(Ciudad)
class CiudadAdmin(BaseModelAdmin):
    list_display = ("nombre", "departamento", "activa")
    list_filter = ("departamento", "activa")
    search_fields = ("nombre", "departamento")


@admin.register(Sede)
class SedeAdmin(BaseModelAdmin):
    list_display = ("nombre", "ciudad", "activa")
    list_filter = ("ciudad", "activa")
    search_fields = ("nombre",)


@admin.register(Institucion)
class InstitucionAdmin(BaseModelAdmin):
    list_display = ("nombre", "nit", "ciudad", "requiere_correo_formal", "activa")
    list_filter = ("ciudad", "requiere_correo_formal", "activa")
    search_fields = ("nombre", "nit")


@admin.register(Marca)
class MarcaAdmin(BaseModelAdmin):
    list_display = ("nombre", "activa")
    list_filter = ("activa",)
    search_fields = ("nombre",)


@admin.register(Producto)
class ProductoAdmin(BaseModelAdmin):
    list_display = ("sku", "nombre", "marca", "requiere_trazabilidad_lote", "activo")
    list_filter = ("marca", "requiere_trazabilidad_lote", "activo")
    search_fields = ("sku", "nombre")


@admin.register(ListaPrecio)
class ListaPrecioAdmin(BaseModelAdmin):
    list_display = ("nombre", "moneda", "activa")
    list_filter = ("moneda", "activa")


@admin.register(PrecioProducto)
class PrecioProductoAdmin(BaseModelAdmin):
    list_display = ("lista", "producto", "precio")
    list_filter = ("lista",)


@admin.register(Instrumentador)
class InstrumentadorAdmin(BaseModelAdmin):
    list_display = ("nombre", "tipo", "sede", "correo", "activo")
    list_filter = ("tipo", "sede", "activo")
    search_fields = ("nombre", "correo")