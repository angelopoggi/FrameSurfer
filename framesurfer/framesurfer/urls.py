from django.contrib.auth.views import LoginView, LogoutView
from django.contrib.admin.forms import AdminAuthenticationForm
from surfer.operations import health
from django.urls import include, path
from django.views.generic import RedirectView


urlpatterns = [
    path("", RedirectView.as_view(pattern_name="tv_list")),
    path("health/", health),
    path("login/", LoginView.as_view(authentication_form=AdminAuthenticationForm)),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("surfer/", include("surfer.urls")),
]
