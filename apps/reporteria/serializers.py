from rest_framework import serializers
from apps.reporteria.models import SnapBancos, SnapCartera, LogEnvio, MetaSincronizacion


class SnapBancosSerializer(serializers.ModelSerializer):
    class Meta:
        model = SnapBancos
        fields = "__all__"


class SnapCarteraSerializer(serializers.ModelSerializer):
    class Meta:
        model = SnapCartera
        fields = "__all__"


class LogEnvioSerializer(serializers.ModelSerializer):
    class Meta:
        model = LogEnvio
        fields = "__all__"


class MetaSincronizacionSerializer(serializers.ModelSerializer):
    class Meta:
        model = MetaSincronizacion
        fields = "__all__"
