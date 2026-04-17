# Backwards-compat shim — implementation moved to reporteria/api/serializers.py
from .api.serializers import (  # noqa: F401
    SnapBancosSerializer,
    SnapCarteraSerializer,
    LogEnvioSerializer,
    MetaSincronizacionSerializer,
)
