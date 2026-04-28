from django.contrib import admin

from .models import ConsolidacionBancos, TransaccionBancos


@admin.register(ConsolidacionBancos)
class ConsolidacionBancosAdmin(admin.ModelAdmin):
    list_display = ("id", "fecha_reporte", "fecha_descarga", "total_bancos", "total_transacciones", "fue_modificado")
    list_filter = ("fue_modificado", "fecha_reporte")
    ordering = ("-fecha_descarga",)
    readonly_fields = ("id", "fecha_descarga")


@admin.register(TransaccionBancos)
class TransaccionBancosAdmin(admin.ModelAdmin):
    list_display = ("id", "banco", "tipo_cuenta", "fecha", "debito", "credito", "es_credito")
    list_filter = ("banco", "tipo_cuenta", "es_credito")
    search_fields = ("banco", "concepto", "detalle", "documento")
    ordering = ("-fecha",)
    readonly_fields = ("id",)