from rest_framework import serializers
from apps.usuarios.models import CustomUser


class CustomUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomUser
        fields = ["id", "username", "email", "first_name", "last_name", "rol", "is_superuser", "is_staff"]
