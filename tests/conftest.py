"""
Fixtures compartidas para toda la suite de tests.
pytest-django gestiona el setup de Django automaticamente via pytest.ini.
"""
import pytest
from rest_framework.test import APIClient
from django.contrib.auth import get_user_model

User = get_user_model()


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def usuario_admin(db):
    return User.objects.create_superuser(
        username="admin_test",
        email="admin@test.com",
        password="testpass123",
    )


@pytest.fixture
def usuario_comercial(db):
    return User.objects.create_user(
        username="comercial_test",
        email="comercial@test.com",
        password="testpass123",
        rol="comercial",
    )


@pytest.fixture
def client_autenticado(api_client, usuario_admin):
    """APIClient con sesion de admin activa."""
    api_client.force_authenticate(user=usuario_admin)
    return api_client


@pytest.fixture
def client_sin_auth(api_client):
    """APIClient sin autenticacion."""
    return api_client
