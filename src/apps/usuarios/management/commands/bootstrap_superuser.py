from decouple import config
from django.contrib.auth import get_user_model
from django.db import OperationalError, ProgrammingError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Crea o actualiza el superusuario inicial usando variables de entorno"

    def handle(self, *args, **options):
        username = config("SUPERUSER_USERNAME", default="admin_rp").strip()
        email = config("SUPERUSER_EMAIL", default="admin@gruporp.com").strip()
        password = config("SUPERUSER_PASSWORD", default="").strip()

        if not username:
            raise CommandError("SUPERUSER_USERNAME no puede estar vacio")
        if not email:
            raise CommandError("SUPERUSER_EMAIL no puede estar vacio")

        User = get_user_model()
        try:
            user = User.objects.filter(username=username).first()
        except (ProgrammingError, OperationalError) as exc:
            raise CommandError(
                "La tabla de usuarios no existe en la base actual. Ejecuta primero: python manage.py migrate"
            ) from exc

        if user:
            cambios = []
            if user.email != email:
                user.email = email
                cambios.append("email")
            if not user.is_staff:
                user.is_staff = True
                cambios.append("is_staff")
            if not user.is_superuser:
                user.is_superuser = True
                cambios.append("is_superuser")
            if password:
                user.set_password(password)
                cambios.append("password")

            if cambios:
                user.save()
                self.stdout.write(self.style.SUCCESS(f"Superusuario actualizado ({', '.join(cambios)}): {username}"))
            else:
                self.stdout.write(self.style.SUCCESS(f"Superusuario ya existente y sin cambios: {username}"))
            return

        if not password:
            raise CommandError("Para crear el superusuario por primera vez define SUPERUSER_PASSWORD")

        user = User.objects.create_superuser(username=username, email=email, password=password)
        self.stdout.write(self.style.SUCCESS(f"Superusuario creado: {user.username} ({user.email})"))
