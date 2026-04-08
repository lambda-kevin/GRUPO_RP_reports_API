from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenRefreshView
from django.conf import settings

from .serializers import CustomUserSerializer


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(CustomUserSerializer(request.user).data)


class CookieTokenRefreshView(TokenRefreshView):
    """Lee el refresh token desde cookie httpOnly en lugar del body."""

    def post(self, request, *args, **kwargs):
        cookie_name = settings.SIMPLE_JWT.get("AUTH_COOKIE", "refresh_token")
        refresh_token = request.COOKIES.get(cookie_name)

        if not refresh_token:
            return Response(
                {"detail": "No hay token de sesión. Inicia sesión nuevamente."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        # Construimos el data directamente para evitar mutar request.data (inmutable en DRF)
        serializer = self.get_serializer(data={"refresh": refresh_token})
        try:
            serializer.is_valid(raise_exception=True)
        except Exception:
            return Response(
                {"detail": "Sesión expirada. Inicia sesión nuevamente."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        return Response(serializer.validated_data, status=status.HTTP_200_OK)


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        cookie_name = settings.SIMPLE_JWT.get("AUTH_COOKIE", "refresh_token")
        response = Response({"detail": "Sesión cerrada correctamente."})
        response.delete_cookie(
            cookie_name,
            path="/",
            samesite="Lax",
        )
        return response
