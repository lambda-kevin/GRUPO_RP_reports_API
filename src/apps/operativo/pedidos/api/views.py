from django.db import transaction

from django_fsm import TransitionNotAllowed
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.catalogo.models import Producto

from ..models import Pedido
from ..permissions import PuedeVerPedido
from .serializers import CambiarEstadoSerializer, PedidoSerializer
from ..tasks import sync_pedido_a_saint


class PedidoViewSet(viewsets.ModelViewSet):
    serializer_class = PedidoSerializer
    permission_classes = [PuedeVerPedido]

    def get_queryset(self):
        user = self.request.user
        qs = Pedido.objects.select_related("institucion", "sede_origen", "ciudad_destino", "comercial")
        if user.is_superuser or user.rol in {"admin", "gerente"}:
            return qs
        if user.rol == "comercial":
            return qs.filter(comercial=user)
        if user.rol == "almacen":
            return qs.filter(estado__in=["confirmado", "remisionado"])
        if user.rol == "servicio_cliente":
            return qs.exclude(estado="facturado")
        return qs.none()

    @action(detail=True, methods=["post"])
    def a_planeacion(self, request, pk=None):
        pedido = self.get_object()
        try:
            with transaction.atomic():
                pedido.pasar_a_planeacion(usuario=request.user)
                pedido.save()
            return Response(self.get_serializer(pedido).data)
        except TransitionNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"])
    def confirmar(self, request, pk=None):
        pedido = self.get_object()
        try:
            with transaction.atomic():
                pedido.confirmar(usuario=request.user)
                pedido.save()
            for asignacion in pedido.asignaciones_soporte.all():
                from ..tasks import notificar_soporte_asignado
                notificar_soporte_asignado.delay(str(asignacion.id))
            sync_pedido_a_saint.delay(str(pedido.id))
            return Response(self.get_serializer(pedido).data)
        except TransitionNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"])
    def cancelar(self, request, pk=None):
        pedido = self.get_object()
        serializer = CambiarEstadoSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                pedido.cancelar(
                    motivo=serializer.get_motivo(),
                    observacion=serializer.validated_data.get("observacion", ""),
                    usuario=request.user,
                )
                pedido.save()
            return Response(self.get_serializer(pedido).data)
        except TransitionNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"])
    def negar(self, request, pk=None):
        pedido = self.get_object()
        serializer = CambiarEstadoSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        productos = list(Producto.objects.filter(id__in=serializer.validated_data.get("productos_faltantes", [])))
        try:
            with transaction.atomic():
                pedido.negar(
                    motivo=serializer.get_motivo(),
                    observacion=serializer.validated_data.get("observacion", ""),
                    productos_faltantes=productos,
                    usuario=request.user,
                )
                pedido.save()
            return Response(self.get_serializer(pedido).data)
        except TransitionNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
