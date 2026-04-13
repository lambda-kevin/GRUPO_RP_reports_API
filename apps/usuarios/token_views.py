from django.conf import settings
from rest_framework_simplejwt.views import TokenObtainPairView
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer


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
                # Remove refresh from response body for security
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
