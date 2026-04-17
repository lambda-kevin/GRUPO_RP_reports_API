# Backwards-compat shim — implementation moved to agente/api/views.py
from .api.views import (  # noqa: F401
    ConversacionListCreateView,
    ConversacionDetailView,
    MensajeListCreateView,
)
