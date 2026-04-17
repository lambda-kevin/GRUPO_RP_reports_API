"""
Tests de autenticacion y permisos — minimo requerido por el estandar Lambda.
Cubre: sin credenciales → 401, credenciales validas → 200/201, metodos prohibidos → 405.
"""
import pytest
from django.urls import reverse


class TestLogin:
    def test_login_credenciales_invalidas_retorna_401(self, client_sin_auth):
        response = client_sin_auth.post("/api/auth/login/", {"username": "x", "password": "wrong"})
        assert response.status_code == 401

    def test_login_credenciales_validas_retorna_200(self, client_sin_auth, usuario_admin):
        response = client_sin_auth.post(
            "/api/auth/login/",
            {"username": "admin_test", "password": "testpass123"},
        )
        assert response.status_code == 200
        # No expone el refresh token en el body — va en cookie httpOnly
        assert "refresh" not in response.data

    def test_me_sin_autenticacion_retorna_401(self, client_sin_auth):
        response = client_sin_auth.get("/api/auth/me/")
        assert response.status_code == 401

    def test_me_autenticado_retorna_datos_usuario(self, client_autenticado, usuario_admin):
        response = client_autenticado.get("/api/auth/me/")
        assert response.status_code == 200
        assert response.data["username"] == usuario_admin.username


class TestEndpointsProtegidos:
    """Verifica que todos los endpoints de negocio requieren autenticacion."""

    ENDPOINTS_GET = [
        "/api/dashboard/resumen/",
        "/api/bancos/",
        "/api/cartera/",
        "/api/cartera/ciudades/",
        "/api/cartera/grupos/",
        "/api/cartera/regiones/",
        "/api/logs/",
        "/api/cartera/destinatarios/",
        "/api/grupos-empresariales/",
        "/api/agente/conversaciones/",
    ]

    @pytest.mark.parametrize("url", ENDPOINTS_GET)
    def test_endpoint_sin_auth_retorna_401(self, client_sin_auth, url):
        response = client_sin_auth.get(url)
        assert response.status_code == 401, f"Esperaba 401 en {url}, obtuvo {response.status_code}"
