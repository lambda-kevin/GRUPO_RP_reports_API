from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import CustomUser


@admin.register(CustomUser)
class CustomUserAdmin(UserAdmin):
    list_display = ("username", "first_name", "last_name", "email", "rol", "sede", "is_active")
    list_filter = ("rol", "sede", "is_active", "is_staff")
    search_fields = ("username", "first_name", "last_name", "email")
    search_help_text = "Busca por usuario, nombre, apellido o correo"
    list_per_page = 30
    fieldsets = UserAdmin.fieldsets + (("RP Dental", {"fields": ("rol", "sede")}),)