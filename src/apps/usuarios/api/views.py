from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from django.conf import settings

from .serializers import CustomUserSerializer


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["username"] = user.username
        token["rol"] = getattr(user, "rol", "")
        token["is_superuser"] = user.is_superuser
        return token


class CustomTokenObtainPairView(TokenObtainPairView):
    serializer_class = CustomTokenObtainPairSerializer

    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        if response.status_code == 200:
            refresh = response.data.get("refresh")
            access = response.data.get("access")
            if refresh:
                jwt_settings = settings.SIMPLE_JWT
                cookie_name = jwt_settings.get("AUTH_COOKIE", "refresh_token")
                cookie_secure = jwt_settings.get("AUTH_COOKIE_SECURE", not settings.DEBUG)
                cookie_httponly = jwt_settings.get("AUTH_COOKIE_HTTP_ONLY", True)
                cookie_samesite = jwt_settings.get("AUTH_COOKIE_SAMESITE", "Lax")
                response.set_cookie(
                    cookie_name,
                    refresh,
                    max_age=int(settings.SIMPLE_JWT["REFRESH_TOKEN_LIFETIME"].total_seconds()),
                    httponly=cookie_httponly,
                    secure=cookie_secure,
                    samesite=cookie_samesite,
                    path="/",
                )
                del response.data["refresh"]
            if access:
                jwt_settings = settings.SIMPLE_JWT
                access_cookie_name = jwt_settings.get("AUTH_ACCESS_COOKIE", "access_token")
                cookie_secure = jwt_settings.get("AUTH_COOKIE_SECURE", not settings.DEBUG)
                cookie_httponly = jwt_settings.get("AUTH_COOKIE_HTTP_ONLY", True)
                cookie_samesite = jwt_settings.get("AUTH_COOKIE_SAMESITE", "Lax")
                response.set_cookie(
                    access_cookie_name,
                    access,
                    max_age=int(settings.SIMPLE_JWT["ACCESS_TOKEN_LIFETIME"].total_seconds()),
                    httponly=cookie_httponly,
                    secure=cookie_secure,
                    samesite=cookie_samesite,
                    path="/",
                )
        return response


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(CustomUserSerializer(request.user).data)


class CookieTokenRefreshView(TokenRefreshView):
    """Lee el refresh token desde cookie httpOnly en lugar del body."""

    def post(self, request, *args, **kwargs):
        cookie_name = settings.SIMPLE_JWT.get("AUTH_COOKIE", "refresh_token")
        access_cookie_name = settings.SIMPLE_JWT.get("AUTH_ACCESS_COOKIE", "access_token")
        refresh_token = request.COOKIES.get(cookie_name)

        if not refresh_token:
            return Response(
                {"detail": "No hay token de sesion. Inicia sesion nuevamente."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        serializer = self.get_serializer(data={"refresh": refresh_token})
        try:
            serializer.is_valid(raise_exception=True)
        except Exception:
            return Response(
                {"detail": "Sesion expirada. Inicia sesion nuevamente."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        response = Response(serializer.validated_data, status=status.HTTP_200_OK)
        access = serializer.validated_data.get("access")
        if access:
            cookie_secure = settings.SIMPLE_JWT.get("AUTH_COOKIE_SECURE", not settings.DEBUG)
            cookie_httponly = settings.SIMPLE_JWT.get("AUTH_COOKIE_HTTP_ONLY", True)
            cookie_samesite = settings.SIMPLE_JWT.get("AUTH_COOKIE_SAMESITE", "Lax")
            response.set_cookie(
                access_cookie_name,
                access,
                max_age=int(settings.SIMPLE_JWT["ACCESS_TOKEN_LIFETIME"].total_seconds()),
                httponly=cookie_httponly,
                secure=cookie_secure,
                samesite=cookie_samesite,
                path="/",
            )
        return response


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        cookie_name = settings.SIMPLE_JWT.get("AUTH_COOKIE", "refresh_token")
        access_cookie_name = settings.SIMPLE_JWT.get("AUTH_ACCESS_COOKIE", "access_token")
        response = Response({"detail": "Sesion cerrada correctamente."})
        response.delete_cookie(cookie_name, path="/", samesite="Lax")
        response.delete_cookie(access_cookie_name, path="/", samesite="Lax")
        return response
