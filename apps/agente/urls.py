from django.urls import path

from .views import AgenteChatAdminView, WhatsAppWebhookView

urlpatterns = [
    path("", WhatsAppWebhookView.as_view(), name="webhook-whatsapp"),
    path("chat/", AgenteChatAdminView.as_view(), name="agente-chat-admin"),
]