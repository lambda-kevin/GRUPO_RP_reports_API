from django.urls import path

from .views import (
    CustomTokenObtainPairView,
    CookieTokenRefreshView,
    LogoutView,
    MeView,
)

urlpatterns = [
    path("auth/login/", CustomTokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("auth/refresh/", CookieTokenRefreshView.as_view(), name="token_refresh"),
    path("auth/logout/", LogoutView.as_view(), name="logout-api"),
    path("auth/me/", MeView.as_view(), name="me"),
]
