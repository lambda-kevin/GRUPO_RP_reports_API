from django.conf import settings
from rest_framework_simplejwt.authentication import JWTAuthentication


class CookieJWTAuthentication(JWTAuthentication):
    """
    Permite autenticar con access token en cookie httpOnly
    sin romper el flujo Bearer estándar.
    """

    def authenticate(self, request):
        header = self.get_header(request)
        if header is not None:
            return super().authenticate(request)

        access_cookie_name = settings.SIMPLE_JWT.get("AUTH_ACCESS_COOKIE", "access_token")
        raw_token = request.COOKIES.get(access_cookie_name)
        if not raw_token:
            return None

        validated_token = self.get_validated_token(raw_token)
        return self.get_user(validated_token), validated_token
