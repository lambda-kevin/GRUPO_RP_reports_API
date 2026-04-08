from django.core.exceptions import ValidationError


def validar_observacion_minima(observacion, minimo=20):
    if not observacion or len(observacion.strip()) < minimo:
        raise ValidationError(f"La observacion debe tener al menos {minimo} caracteres.")


def validar_lista_no_vacia(valores, mensaje):
    if not valores:
        raise ValidationError(mensaje)