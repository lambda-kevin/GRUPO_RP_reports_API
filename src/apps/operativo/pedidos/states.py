from django.core.exceptions import ValidationError
from django.db import transaction
from django_fsm import transition

from .validators import validar_lista_no_vacia, validar_observacion_minima


class PedidoStateMachine:
    @transition(field="estado", source="borrador", target="en_planeacion")
    def pasar_a_planeacion(self, usuario=None):
        if not self.fecha_cirugia:
            raise ValidationError("El pedido requiere fecha de cirugia.")
        if not self.institucion_id:
            raise ValidationError("El pedido requiere institucion.")
        if not self.comercial_id:
            raise ValidationError("Debe asignarse un comercial.")
        if self.institucion.requiere_correo_formal and self.canal_entrada != "correo":
            raise ValidationError("La institucion exige canal de entrada por correo.")
        if self.items.count() == 0:
            raise ValidationError("Debe existir al menos un item en el pedido.")
        self.registrar_historial("borrador", "en_planeacion", usuario=usuario)

    @transition(field="estado", source="en_planeacion", target="confirmado")
    def confirmar(self, usuario=None):
        if not self.marca_definida_id:
            raise ValidationError("Debe definir la marca para confirmar el pedido.")
        if self.asignaciones_soporte.count() == 0:
            raise ValidationError("Debe existir al menos un soporte tecnico asignado.")
        self.registrar_historial("en_planeacion", "confirmado", usuario=usuario)

    @transition(field="estado", source=["borrador", "en_planeacion", "confirmado"], target="cancelado")
    def cancelar(self, motivo, observacion, usuario=None):
        if motivo is None:
            raise ValidationError("Debe seleccionar motivo de cancelacion.")
        validar_observacion_minima(observacion)
        self.registrar_historial(self.estado, "cancelado", motivo=motivo, observacion=observacion, usuario=usuario)

    @transition(field="estado", source="confirmado", target="negado")
    def negar(self, motivo, observacion, productos_faltantes, usuario=None):
        from .models import NegacionPedido

        if motivo is None:
            raise ValidationError("Debe seleccionar motivo de negacion.")
        validar_observacion_minima(observacion)
        validar_lista_no_vacia(productos_faltantes, "Debe seleccionar productos faltantes.")
        self.registrar_historial(self.estado, "negado", motivo=motivo, observacion=observacion, usuario=usuario)
        with transaction.atomic():
            negacion = getattr(self, "negacion", None)
            if negacion is None:
                negacion = NegacionPedido.objects.create(
                    pedido=self,
                    motivo=motivo,
                    observacion=observacion,
                )
            else:
                negacion.motivo = motivo
                negacion.observacion = observacion
                negacion.save(update_fields=["motivo", "observacion", "updated_at"])
                negacion.productos_faltantes.clear()
            negacion.productos_faltantes.add(*productos_faltantes)

    def registrar_historial(self, estado_anterior, estado_nuevo, motivo=None, observacion="", usuario=None):
        historial_model = self.historial_estados.model
        historial_model.objects.create(
            pedido=self,
            estado_anterior=estado_anterior,
            estado_nuevo=estado_nuevo,
            motivo=motivo,
            observacion=observacion,
            usuario=usuario,
        )