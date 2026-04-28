from django.contrib import admin
from django.conf import settings
from django.conf.urls.static import static
from django.views.generic import RedirectView
from django.urls import include, path
from django.http import JsonResponse

from apps.agente.views import AgenteChatAdminView, ConversacionAgenteDeletarView, ConversacionAgenteRenombrarView
from apps.core.unfold_views import panel_cartera_view, panel_operacion_view, panel_bancos_view

admin.site.site_header = "Administracion Grupo RP"
admin.site.site_title = "Panel Grupo RP"
admin.site.index_title = "Panel operativo RP"

urlpatterns = [
    # Redirects legacy routes
    path("", RedirectView.as_view(url="/admin/", permanent=False), name="home"),
    path("inicio/", RedirectView.as_view(url="/admin/", permanent=False), name="inicio"),
    path("cartera/", RedirectView.as_view(url="/admin/", permanent=False), name="cartera"),
    path("operacion/", RedirectView.as_view(url="/admin/", permanent=False), name="operacion"),
    path("estado/", RedirectView.as_view(url="/admin/", permanent=False), name="estado-operativo"),
    path("ayuda/", RedirectView.as_view(url="/admin/", permanent=False), name="ayuda"),
    path("login/", RedirectView.as_view(url="/admin/login/", permanent=False), name="login"),
    path("logout/", RedirectView.as_view(url="/admin/logout/", permanent=False), name="logout"),
    path("password_reset/", RedirectView.as_view(url="/admin/login/", permanent=False), name="password_reset"),
    path("password_reset/done/", RedirectView.as_view(url="/admin/login/", permanent=False), name="password_reset_done"),
    path("reset/<uidb64>/<token>/", RedirectView.as_view(url="/admin/login/", permanent=False), name="password_reset_confirm"),
    path("reset/done/", RedirectView.as_view(url="/admin/login/", permanent=False), name="password_reset_complete"),
    path("password_change/", RedirectView.as_view(url="/admin/password_change/", permanent=False), name="password_change"),
    path("password_change/done/", RedirectView.as_view(url="/admin/", permanent=False), name="password_change_done"),

    # Django admin panel views
    path("admin/panel/cartera/", panel_cartera_view, name="admin-panel-cartera"),
    path("admin/panel/operacion/", panel_operacion_view, name="admin-panel-operacion"),
    path("admin/panel/bancos/", panel_bancos_view, name="admin-panel-bancos"),
    path("admin/panel/estado/", RedirectView.as_view(url="/admin/", permanent=False), name="admin-panel-estado"),
    path("admin/panel/ayuda/", RedirectView.as_view(url="/admin/", permanent=False), name="admin-panel-ayuda"),
    path("admin/agente/chat/", AgenteChatAdminView.as_view(), name="agente-chat-admin"),
    path("admin/agente/conversacion/<uuid:conv_id>/delete/", ConversacionAgenteDeletarView.as_view(), name="agente-conv-delete"),
    path("admin/agente/conversacion/<uuid:conv_id>/rename/", ConversacionAgenteRenombrarView.as_view(), name="agente-conv-rename"),
    path("admin/", admin.site.urls),

    # REST API — enrutado por app
    path("api/", include("apps.usuarios.api.urls")),
    path("api/", include("apps.reporteria.api.urls")),
    path("api/", include("apps.agente.api.urls")),
    path("api/", include("apps.bancos.api.urls")),
    path("healthz/", lambda request: JsonResponse({"ok": True}), name="healthz"),
]

if settings.AGENTE_ENABLE_WHATSAPP:
    urlpatterns.append(path("webhooks/wa/", include("apps.agente.urls")))

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
