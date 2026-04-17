from rest_framework.permissions import BasePermission


class PuedeVerPedido(BasePermission):
    def has_object_permission(self, request, view, obj):
        rol = getattr(request.user, "rol", "")
        if request.user.is_superuser or rol in {"admin", "gerente"}:
            return True
        if rol == "comercial":
            return obj.comercial_id == request.user.id
        if rol == "almacen":
            return obj.estado in {"confirmado", "remisionado"}
        if rol == "servicio_cliente":
            return obj.estado != "facturado"
        return False