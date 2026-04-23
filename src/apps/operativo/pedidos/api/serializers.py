from rest_framework import serializers

from ..models import AsignacionSoporte, HistorialEstado, ItemPedido, MotivoCancelacion, Pedido


class ItemPedidoSerializer(serializers.ModelSerializer):
    class Meta:
        model = ItemPedido
        fields = "__all__"


class AsignacionSoporteSerializer(serializers.ModelSerializer):
    class Meta:
        model = AsignacionSoporte
        fields = "__all__"


class HistorialEstadoSerializer(serializers.ModelSerializer):
    class Meta:
        model = HistorialEstado
        fields = "__all__"


class PedidoSerializer(serializers.ModelSerializer):
    items = ItemPedidoSerializer(many=True, read_only=True)
    asignaciones_soporte = AsignacionSoporteSerializer(many=True, read_only=True)

    class Meta:
        model = Pedido
        fields = "__all__"


class CambiarEstadoSerializer(serializers.Serializer):
    motivo_id = serializers.UUIDField(required=False)
    observacion = serializers.CharField(required=False, allow_blank=True)
    productos_faltantes = serializers.ListField(child=serializers.UUIDField(), required=False)

    def get_motivo(self):
        motivo_id = self.validated_data.get("motivo_id")
        if not motivo_id:
            return None
        return MotivoCancelacion.objects.filter(id=motivo_id).first()
