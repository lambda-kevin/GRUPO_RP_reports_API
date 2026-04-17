from django.contrib import admin
from django.conf import settings
from datetime import timedelta
from django.db.models import Subquery
from django.utils import timezone

from apps.core.admin import BaseModelAdmin

from .models import (
    ConfigUmbral,
    ConfigVentanas,
    DestinatarioReporte,
    LogEnvio,
    MetaSincronizacion,
    SnapBancos,
    SnapCartera,
)
from .tasks import distribuir_reporte


class SoloLecturaAdminMixin:
    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        base_fields = [field.name for field in self.model._meta.fields]
        return tuple(sorted(set(super().get_readonly_fields(request, obj) + tuple(base_fields))))


class FallidosBancosUltimas24hFilter(admin.SimpleListFilter):
    title = "Fallas en bancos (últimas 24h)"
    parameter_name = "bancos_fallidos_24h"

    def lookups(self, request, model_admin):
        return (("si", "Sí"),)

    def queryset(self, request, queryset):
        if self.value() == "si":
            desde = timezone.now() - timedelta(hours=24)
            return queryset.filter(tipo_reporte="bancos_diario", estado="error", created_at__gte=desde)
        return queryset


class DestinatarioConErroresFilter(admin.SimpleListFilter):
    title = "Destinatario con historial de fallas"
    parameter_name = "destinatario_con_errores"

    def lookups(self, request, model_admin):
        return (("si", "Con historial de errores"), ("no", "Sin historial de errores"))

    def queryset(self, request, queryset):
        destinatarios_error = LogEnvio.objects.filter(estado="error").values("destinatario").distinct()
        if self.value() == "si":
            return queryset.filter(destinatario__in=Subquery(destinatarios_error))
        if self.value() == "no":
            return queryset.exclude(destinatario__in=Subquery(destinatarios_error))
        return queryset


@admin.register(SnapBancos)
class SnapBancosAdmin(SoloLecturaAdminMixin, BaseModelAdmin):
    list_display = ("fecha_corte", "banco", "ingresos_fmt", "identificados_fmt", "no_identificados_fmt", "flag_cuadre")
    list_filter = ("fecha_corte", "banco", "flag_cuadre")
    search_fields = ("banco",)

    @admin.display(description="Total Ingresos")
    def ingresos_fmt(self, obj):
        return f"${obj.total_ingresos:,.0f}" if obj.total_ingresos else "$0"

    @admin.display(description="Identificados")
    def identificados_fmt(self, obj):
        return f"${obj.identificados:,.0f}" if obj.identificados else "$0"

    @admin.display(description="No identificados")
    def no_identificados_fmt(self, obj):
        return f"${obj.no_identificados:,.0f}" if obj.no_identificados else "$0"


@admin.register(SnapCartera)
class SnapCarteraAdmin(SoloLecturaAdminMixin, BaseModelAdmin):
    list_display = ("fecha_corte", "cliente_nit", "cliente_nombre", "deuda_fmt")
    list_filter = ("fecha_corte",)
    search_fields = ("cliente_nit", "cliente_nombre")

    @admin.display(description="Total Deuda")
    def deuda_fmt(self, obj):
        return f"${obj.total_deuda:,.0f}" if obj.total_deuda else "$0"


@admin.register(LogEnvio)
class LogEnvioAdmin(SoloLecturaAdminMixin, BaseModelAdmin):
    list_display = ("tipo_reporte", "canal", "destinatario", "estado", "created_at")
    list_filter = (
        "tipo_reporte",
        "canal",
        "estado",
        "created_at",
        FallidosBancosUltimas24hFilter,
        DestinatarioConErroresFilter,
    )
    search_fields = ("destinatario", "detalle")
    search_help_text = "Busca por correo/número de destinatario o por detalle del envío"

    actions = ["reenviar_reporte"]

    @admin.action(description="Reenviar reporte seleccionado")
    def reenviar_reporte(self, request, queryset):
        for log in queryset:
            if log.archivo:
                distribuir_reporte.delay(log.tipo_reporte, log.archivo, "Reenvío manual desde admin")


@admin.register(MetaSincronizacion)
class MetaSincronizacionAdmin(SoloLecturaAdminMixin, admin.ModelAdmin):
    list_display = ("pipeline_nombre", "estado", "ultima_ejecucion_ok", "registros_procesados")
    list_filter = ("estado",)


@admin.register(DestinatarioReporte)
class DestinatarioReporteAdmin(BaseModelAdmin):
    list_display = ("tipo_reporte", "rol", "canal", "destinatario", "formato", "activo")
    list_filter = ("tipo_reporte", "canal", "formato", "activo")
    search_fields = ("rol", "destinatario")
    search_help_text = "Busca por rol o por correo/número del destinatario"

    def formfield_for_choice_field(self, db_field, request, **kwargs):
        if db_field.name == "canal" and (settings.NOTIFICATIONS_EMAIL_ONLY or not settings.AGENTE_ENABLE_WHATSAPP):
            kwargs["choices"] = [("email", "Email")]
        return super().formfield_for_choice_field(db_field, request, **kwargs)


@admin.register(ConfigUmbral)
class ConfigUmbralAdmin(BaseModelAdmin):
    list_display = ("nombre", "valor", "activo")


@admin.register(ConfigVentanas)
class ConfigVentanasAdmin(BaseModelAdmin):
    list_display = ("nombre", "hora_inicio", "hora_fin", "activo")