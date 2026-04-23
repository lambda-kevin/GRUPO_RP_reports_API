from apps.agente.anthropic_client import AgenteAnthropicClient
from apps.agente.clasificador import clasificar
from apps.agente.contexto import construir_contexto
from apps.agente.models import ConversacionAgente, MensajeAgente


def procesar_mensaje(usuario_id, canal, texto, conversacion_id=None):
    dominios = clasificar(texto)
    dominio_principal = dominios[0]
    contexto = construir_contexto(dominios)

    # Usar la conversación específica si se provee su ID
    if conversacion_id:
        conversacion = ConversacionAgente.objects.get(id=conversacion_id)
    else:
        # Fallback: tomar la más reciente activa del usuario en ese canal
        conversacion = (
            ConversacionAgente.objects
            .filter(usuario_id=usuario_id, canal=canal, activa=True)
            .order_by("-created_at")
            .first()
        )
        if not conversacion:
            conversacion = ConversacionAgente.objects.create(
                usuario_id=usuario_id, canal=canal, activa=True,
            )

    historial = list(
        conversacion.mensajes.filter(deleted_at__isnull=True)
        .order_by("-created_at")
        .values("rol", "contenido")[:5]
    )
    historial.reverse()

    MensajeAgente.objects.create(
        conversacion=conversacion,
        rol="user",
        contenido=texto,
        dominio_detectado=dominio_principal,
    )

    respuesta = AgenteAnthropicClient().responder(texto, contexto, historial)

    MensajeAgente.objects.create(
        conversacion=conversacion,
        rol="assistant",
        contenido=respuesta["respuesta"],
        dominio_detectado=dominio_principal,
        tokens_usados=respuesta["tokens"],
        latencia_ms=respuesta["latencia_ms"],
    )
    return respuesta["respuesta"]