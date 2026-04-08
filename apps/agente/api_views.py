import logging
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import ConversacionAgente, MensajeAgente
from .serializers import ConversacionAgenteSerializer, MensajeAgenteSerializer

logger = logging.getLogger(__name__)


class ConversacionListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def _qs(self, request):
        qs = ConversacionAgente.objects.prefetch_related("mensajes").order_by("-updated_at")
        if not request.user.is_superuser:
            qs = qs.filter(usuario_id=request.user.username)
        return qs

    def get(self, request):
        convs = self._qs(request)[:20]
        data = ConversacionAgenteSerializer(convs, many=True).data
        return Response(data)

    def post(self, request):
        conv = ConversacionAgente.objects.create(
            usuario_id=request.user.username,
            canal="web",
            activa=True,
        )
        return Response(ConversacionAgenteSerializer(conv).data, status=201)


class ConversacionDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def _get_conv(self, request, conv_id):
        qs = ConversacionAgente.objects.all()
        if not request.user.is_superuser:
            qs = qs.filter(usuario_id=request.user.username)
        return qs.filter(id=conv_id).first()

    def get(self, request, conv_id):
        conv = self._get_conv(request, conv_id)
        if not conv:
            return Response({"error": "No encontrada"}, status=404)
        return Response(ConversacionAgenteSerializer(conv).data)

    def patch(self, request, conv_id):
        conv = self._get_conv(request, conv_id)
        if not conv:
            return Response({"error": "No encontrada"}, status=404)
        nombre = str(request.data.get("nombre", "")).strip()
        if not nombre:
            return Response({"error": "Nombre requerido"}, status=400)
        # Only set nombre if the model supports it
        if hasattr(conv, "nombre"):
            conv.nombre = nombre
            conv.save()
        return Response(ConversacionAgenteSerializer(conv).data)

    def delete(self, request, conv_id):
        conv = self._get_conv(request, conv_id)
        if not conv:
            return Response({"error": "No encontrada"}, status=404)
        conv.delete()
        return Response(status=204)


class MensajeListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def _get_conv(self, request, conv_id):
        qs = ConversacionAgente.objects.all()
        if not request.user.is_superuser:
            qs = qs.filter(usuario_id=request.user.username)
        return qs.filter(id=conv_id).first()

    def get(self, request, conv_id):
        conv = self._get_conv(request, conv_id)
        if not conv:
            return Response({"error": "No encontrada"}, status=404)
        mensajes = conv.mensajes.filter(deleted_at__isnull=True).order_by("created_at")[:80]
        return Response(MensajeAgenteSerializer(mensajes, many=True).data)

    def post(self, request, conv_id):
        conv = self._get_conv(request, conv_id)
        if not conv:
            return Response({"error": "No encontrada"}, status=404)
        pregunta = str(request.data.get("pregunta", "")).strip()
        if not pregunta:
            return Response({"error": "Pregunta requerida"}, status=400)
        try:
            from .engine import procesar_mensaje
            from .anthropic_client import ErrorCreditos, ErrorRateLimit, ErrorConexion
            respuesta = procesar_mensaje(
                usuario_id=request.user.username,
                canal="web",
                texto=pregunta,
                conversacion_id=conv_id,
            )
            mensajes = conv.mensajes.filter(deleted_at__isnull=True).order_by("-created_at")[:2]
            return Response({
                "respuesta": respuesta,
                "mensajes": MensajeAgenteSerializer(list(reversed(list(mensajes))), many=True).data,
            })
        except ErrorCreditos as exc:
            logger.error("Sin créditos Anthropic conv=%s: %s", conv_id, exc)
            return Response({"error": str(exc), "codigo": "sin_creditos"}, status=402)
        except ErrorRateLimit as exc:
            logger.warning("Rate limit Anthropic conv=%s: %s", conv_id, exc)
            return Response({"error": str(exc), "codigo": "rate_limit"}, status=429)
        except ErrorConexion as exc:
            logger.error("Error conexión Anthropic conv=%s: %s", conv_id, exc)
            return Response({"error": str(exc), "codigo": "conexion"}, status=503)
        except Exception as exc:
            logger.exception("Error procesando mensaje agente conv=%s", conv_id)
            return Response({"error": "Error interno al procesar la consulta.", "codigo": "interno"}, status=500)
