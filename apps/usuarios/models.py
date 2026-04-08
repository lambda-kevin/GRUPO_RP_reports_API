from django.contrib.auth.models import AbstractUser
from django.db import models


class Rol(models.TextChoices):
    GERENTE = "gerente", "Gerente"
    COMERCIAL = "comercial", "Comercial"
    SERVICIO_CLIENTE = "servicio_cliente", "Servicio al Cliente"
    ALMACEN = "almacen", "Almacen"
    INSTRUMENTADOR = "instrumentador", "Instrumentador"
    ADMIN = "admin", "Administrador"


class CustomUser(AbstractUser):
    rol = models.CharField(max_length=30, choices=Rol.choices, default=Rol.SERVICIO_CLIENTE)
    sede = models.ForeignKey(
        "catalogo.Sede",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="usuarios",
    )

    class Meta:
        verbose_name = "Usuario"
        verbose_name_plural = "Usuarios"

    def __str__(self):
        return f"{self.get_full_name()} ({self.get_rol_display()})"

    @property
    def es_gerente(self):
        return self.rol == Rol.GERENTE

    @property
    def es_admin(self):
        return self.rol == Rol.ADMIN or self.is_superuser