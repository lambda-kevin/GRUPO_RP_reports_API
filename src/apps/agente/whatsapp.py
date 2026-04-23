import httpx
from django.conf import settings

from apps.agente.engine import procesar_mensaje


class WebhookWhatsApp:
    @staticmethod
    def verificar_webhook(request):
        mode = request.GET.get("hub.mode")
        token = request.GET.get("hub.verify_token")
        challenge = request.GET.get("hub.challenge")
        if mode == "subscribe" and token == settings.WHATSAPP_VERIFY_TOKEN:
            return challenge
        return None

    @staticmethod
    def procesar_mensaje(payload):
        entries = payload.get("entry", [])
        for entry in entries:
            changes = entry.get("changes", [])
            for change in changes:
                value = change.get("value", {})
                messages = value.get("messages", [])
                for msg in messages:
                    numero = msg.get("from")
                    if numero != settings.JUAN_CARLOS_WHATSAPP:
                        return None
                    texto = msg.get("text", {}).get("body", "")
                    respuesta = procesar_mensaje(usuario_id=numero, canal="whatsapp", texto=texto)
                    WebhookWhatsApp.enviar_respuesta(numero, respuesta)
        return True

    @staticmethod
    def enviar_respuesta(numero, mensaje):
        url = f"https://graph.facebook.com/v20.0/{settings.WHATSAPP_PHONE_ID}/messages"
        headers = {
            "Authorization": f"Bearer {settings.WHATSAPP_TOKEN}",
            "Content-Type": "application/json",
        }
        payload = {
            "messaging_product": "whatsapp",
            "to": numero,
            "type": "text",
            "text": {"body": mensaje},
        }
        with httpx.Client(timeout=30) as client:
            client.post(url, headers=headers, json=payload).raise_for_status()