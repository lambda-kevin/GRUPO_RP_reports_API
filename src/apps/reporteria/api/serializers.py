from rest_framework import serializers

from ..models import SnapBancos, SnapCartera, SnapSaldoFavor, LogEnvio, MetaSincronizacion


class SnapBancosSerializer(serializers.ModelSerializer):
    class Meta:
        model = SnapBancos
        fields = "__all__"


class SnapCarteraSerializer(serializers.ModelSerializer):
    class Meta:
        model = SnapCartera
        fields = "__all__"


class SnapSaldoFavorSerializer(serializers.ModelSerializer):
    saldo_neto = serializers.SerializerMethodField()

    class Meta:
        model = SnapSaldoFavor
        fields = [
            "id", "fecha_corte", "cliente_nit", "cliente_nombre",
            "num_documentos", "total_saldo_favor", "saldo_neto",
        ]

    def get_saldo_neto(self, obj):
        """
        Retorna total_cartera - total_saldo_favor si el contexto incluye
        el mapa de cartera {nit: total_deuda}. Si no, devuelve None para que
        el frontend lo calcule o lo ignore.
        """
        cartera_map = self.context.get("cartera_map", {})
        nit = obj.cliente_nit
        if nit in cartera_map:
            return float(cartera_map[nit]) - float(obj.total_saldo_favor)
        return None


class LogEnvioSerializer(serializers.ModelSerializer):
    class Meta:
        model = LogEnvio
        fields = "__all__"


class MetaSincronizacionSerializer(serializers.ModelSerializer):
    class Meta:
        model = MetaSincronizacion
        fields = "__all__"
