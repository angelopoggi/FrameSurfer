"""Offline diagnostic settings, with no HTTP application or persistent database."""
import secrets

SECRET_KEY = secrets.token_urlsafe(64)
INSTALLED_APPS = ["surfer"]
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
