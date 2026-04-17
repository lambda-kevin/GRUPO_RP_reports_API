from django.urls import path

from .views import ConversacionListCreateView, ConversacionDetailView, MensajeListCreateView

urlpatterns = [
    path("agente/conversaciones/", ConversacionListCreateView.as_view(), name="conversaciones-list"),
    path("agente/conversaciones/<uuid:conv_id>/", ConversacionDetailView.as_view(), name="conversacion-detail"),
    path("agente/conversaciones/<uuid:conv_id>/mensajes/", MensajeListCreateView.as_view(), name="mensajes-list"),
]
