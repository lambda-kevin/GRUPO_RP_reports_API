from rest_framework import serializers

from ..models import ConversacionAgente, MensajeAgente


class MensajeAgenteSerializer(serializers.ModelSerializer):
    # Expose as 'role' for frontend compatibility (model field is 'rol')
    role = serializers.CharField(source="rol", read_only=True)

    class Meta:
        model = MensajeAgente
        fields = ["id", "role", "contenido", "dominio_detectado", "tokens_usados", "latencia_ms", "created_at"]


class ConversacionAgenteSerializer(serializers.ModelSerializer):
    mensajes = MensajeAgenteSerializer(many=True, read_only=True)
    ultimo_mensaje = serializers.SerializerMethodField()

    class Meta:
        model = ConversacionAgente
        fields = ["id", "nombre", "canal", "activa", "created_at", "updated_at", "mensajes", "ultimo_mensaje"]

    def get_ultimo_mensaje(self, obj):
        msg = obj.mensajes.filter(deleted_at__isnull=True).order_by("-created_at").first()
        if msg:
            return {"contenido": msg.contenido[:80], "created_at": msg.created_at}
        return None
