from django.contrib import admin
from django.conf import settings
from django.conf.urls.static import static
from django.views.generic import RedirectView
from django.urls import include, path

from apps.agente.views import AgenteChatAdminView, ConversacionAgenteDeletarView, ConversacionAgenteRenombrarView
from apps.core.unfold_views import panel_cartera_view, panel_operacion_view, panel_bancos_view
from apps.usuarios.token_views import CustomTokenObtainPairView
from apps.usuarios.api_views import MeView, CookieTokenRefreshView, LogoutView
from apps.reporteria.api_views import (
    DashboardResumenView, BancosListView, CarteraListView, LogEnvioListView,
    CarteraFacturasView, CarteraCiudadesView, CarteraProximosVencimientosView, CarteraAnalisisIAView,
    CarteraComercialView, CarteraGruposView, CarteraRegionesView, DashboardBancosView, DashboardTesoreriaView,
)
from apps.agente.api_views import ConversacionListCreateView, ConversacionDetailView, MensajeListCreateView

admin.site.site_header = "Administración Grupo RP"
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

    # Auth REST API
    path("api/auth/login/", CustomTokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("api/auth/refresh/", CookieTokenRefreshView.as_view(), name="token_refresh"),
    path("api/auth/logout/", LogoutView.as_view(), name="logout-api"),
    path("api/auth/me/", MeView.as_view(), name="me"),

    # Dashboard & Reports REST API
    path("api/dashboard/resumen/", DashboardResumenView.as_view(), name="dashboard-resumen"),
    path("api/dashboard/bancos/", DashboardBancosView.as_view(), name="dashboard-bancos"),
    path("api/dashboard/tesoreria/", DashboardTesoreriaView.as_view(), name="dashboard-tesoreria"),
    path("api/bancos/", BancosListView.as_view(), name="bancos-list"),
    path("api/cartera/", CarteraListView.as_view(), name="cartera-list"),
    path("api/cartera/facturas/", CarteraFacturasView.as_view(), name="cartera-facturas"),
    path("api/cartera/ciudades/", CarteraCiudadesView.as_view(), name="cartera-ciudades"),
    path("api/cartera/proximos-vencimientos/", CarteraProximosVencimientosView.as_view(), name="cartera-proximos"),
    path("api/cartera/analisis-ia/", CarteraAnalisisIAView.as_view(), name="cartera-analisis-ia"),
    path("api/cartera/comerciales/", CarteraComercialView.as_view(), name="cartera-comerciales"),
    path("api/cartera/grupos/", CarteraGruposView.as_view(), name="cartera-grupos"),
    path("api/cartera/regiones/", CarteraRegionesView.as_view(), name="cartera-regiones"),
    path("api/logs/", LogEnvioListView.as_view(), name="logs-list"),

    # Agente IA REST API
    path("api/agente/conversaciones/", ConversacionListCreateView.as_view(), name="conversaciones-list"),
    path("api/agente/conversaciones/<uuid:conv_id>/", ConversacionDetailView.as_view(), name="conversacion-detail"),
    path("api/agente/conversaciones/<uuid:conv_id>/mensajes/", MensajeListCreateView.as_view(), name="mensajes-list"),
]

if settings.AGENTE_ENABLE_WHATSAPP:
    urlpatterns.append(path("webhooks/wa/", include("apps.agente.urls")))

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
