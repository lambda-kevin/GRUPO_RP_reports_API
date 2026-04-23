from django.contrib import admin

from apps.core.admin import BaseModelAdmin

from .models import ConfiguracionAgente, ConversacionAgente, MensajeAgente


class MensajeInline(admin.TabularInline):
    model = MensajeAgente
    extra = 0
    readonly_fields = (
        "rol",
        "contenido",
        "dominio_detectado",
        "tokens_usados",
        "latencia_ms",
        "created_at",
    )


@admin.register(ConversacionAgente)
class ConversacionAgenteAdmin(BaseModelAdmin):
    list_display = ("canal", "usuario_id", "created_at", "total_mensajes")
    inlines = [MensajeInline]

    def total_mensajes(self, obj):
        return obj.mensajes.filter(deleted_at__isnull=True).count()

    actions = ["limpiar_historial"]

    @admin.action(description="Limpiar historial")
    def limpiar_historial(self, request, queryset):
        for conv in queryset:
            for msg in conv.mensajes.filter(deleted_at__isnull=True):
                msg.soft_delete(user=request.user)


@admin.register(MensajeAgente)
class MensajeAgenteAdmin(BaseModelAdmin):
    list_display = ("conversacion", "rol", "dominio_detectado", "tokens_usados", "latencia_ms", "created_at")
    list_filter = ("rol", "dominio_detectado")
    search_fields = ("contenido",)


@admin.register(ConfiguracionAgente)
class ConfiguracionAgenteAdmin(BaseModelAdmin):
    list_display = ("destinatario_principal_ia", "activo", "updated_at")
    fields = ("destinatario_principal_ia", "activo")

    def has_add_permission(self, request):
        if ConfiguracionAgente.objects.exists():
            return False
        return super().has_add_permission(request)