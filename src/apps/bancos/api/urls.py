from django.urls import path

from .views import (
    ConsolidacionListView,
    ConsolidacionRecienteView,
    ConsolidacionDetalleView,
    TransaccionListView,
)

urlpatterns = [
    path("bancos/consolidaciones/", ConsolidacionListView.as_view(), name="bancos-consolidaciones"),
    path("bancos/consolidaciones/reciente/", ConsolidacionRecienteView.as_view(), name="bancos-consolidaciones-reciente"),
    path("bancos/consolidaciones/<int:consolidacion_id>/", ConsolidacionDetalleView.as_view(), name="bancos-consolidaciones-detalle"),
    path("bancos/transacciones/", TransaccionListView.as_view(), name="bancos-transacciones"),
]