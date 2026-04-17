from django.contrib import admin
from django.http import HttpResponse
from django.utils.html import format_html
from openpyxl import Workbook

from apps.core.admin import BaseModelAdmin

from .models import AsignacionSoporte, HistorialEstado, ItemPedido, MotivoCancelacion, Pedido
from .tasks import sync_pedido_a_saint


@admin.register(MotivoCancelacion)
class MotivoCancelacionAdmin(BaseModelAdmin):
    list_display = ("descripcion", "aplica_para", "activo")
    list_filter = ("aplica_para", "activo")
    search_fields = ("descripcion",)


class ItemPedidoInline(admin.TabularInline):
    model = ItemPedido
    extra = 0


class AsignacionSoporteInline(admin.TabularInline):
    model = AsignacionSoporte
    extra = 0


class HistorialEstadoInline(admin.TabularInline):
    model = HistorialEstado
    extra = 0
    readonly_fields = ("estado_anterior", "estado_nuevo", "motivo", "observacion", "usuario")


@admin.register(Pedido)
class PedidoAdmin(BaseModelAdmin):
    list_display = (
        "consecutivo_badge",
        "institucion",
        "fecha_cirugia",
        "sede_origen",
        "ciudad_destino",
        "estado_badge",
        "comercial",
        "soportes_count",
        "saint_sync_icon",
    )
    list_filter = ("estado", "sede_origen", "ciudad_destino", "fecha_cirugia", "canal_entrada")
    search_fields = ("consecutivo", "paciente_nombre", "paciente_documento", "institucion__nombre")
    search_help_text = "Busca por consecutivo, paciente o institucion"
    date_hierarchy = "fecha_cirugia"
    list_per_page = 30
    inlines = [ItemPedidoInline, AsignacionSoporteInline, HistorialEstadoInline]
    actions = ["exportar_excel", "reenviar_sync_saint"]

    fieldsets = (
        ("General", {"fields": ("consecutivo", "sede_origen", "ciudad_destino", "institucion", "canal_entrada")}),
        ("Datos del paciente", {"fields": ("fecha_cirugia", "paciente_nombre", "paciente_documento", "eps_pagador", "diagnostico", "comentarios")}),
        ("Gestion del pedido", {"fields": ("estado", "comercial", "marca_definida")}),
        ("Sincronizacion SAINT", {"fields": ("saint_pedido_id", "saint_sync_at", "saint_sync_error")}),
    )

    @admin.display(description="Consecutivo")
    def consecutivo_badge(self, obj):
        return format_html("<strong>#{:05d}</strong>", obj.consecutivo)

    @admin.display(description="Estado")
    def estado_badge(self, obj):
        colores = {
            "confirmado": "#2e7d32",
            "en_planeacion": "#f9a825",
            "negado": "#c62828",
            "cancelado": "#6d4c41",
            "borrador": "#455a64",
        }
        color = colores.get(obj.estado, "#455a64")
        return format_html(
            '<span style="background:{};color:white;padding:2px 8px;border-radius:12px;">{}</span>',
            color,
            obj.get_estado_display(),
        )

    @admin.display(description="Soportes")
    def soportes_count(self, obj):
        return obj.asignaciones_soporte.count()

    @admin.display(description="SAINT")
    def saint_sync_icon(self, obj):
        if obj.saint_sync_at and not obj.saint_sync_error:
            return "OK"
        if obj.saint_sync_error:
            return "ERROR"
        return "PENDIENTE"

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        rol = getattr(request.user, "rol", "")
        if request.user.is_superuser or rol in {"admin", "gerente"}:
            return qs
        if rol == "comercial":
            return qs.filter(comercial=request.user)
        if rol == "almacen":
            return qs.filter(estado__in=["confirmado", "remisionado"])
        if rol == "servicio_cliente":
            return qs.exclude(estado="facturado")
        return qs.none()

    @admin.action(description="Exportar pedidos a Excel")
    def exportar_excel(self, request, queryset):
        workbook = Workbook()
        hoja = workbook.active
        hoja.title = "Pedidos"
        hoja.append(["Consecutivo", "Estado", "Institucion", "Paciente", "Fecha cirugia"])
        for pedido in queryset:
            hoja.append(
                [
                    pedido.consecutivo,
                    pedido.get_estado_display(),
                    pedido.institucion.nombre,
                    pedido.paciente_nombre,
                    str(pedido.fecha_cirugia),
                ]
            )
        response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response["Content-Disposition"] = "attachment; filename=pedidos.xlsx"
        workbook.save(response)
        return response

    @admin.action(description="Reintentar sincronizacion con SAINT")
    def reenviar_sync_saint(self, request, queryset):
        for pedido in queryset:
            sync_pedido_a_saint.delay(str(pedido.id))