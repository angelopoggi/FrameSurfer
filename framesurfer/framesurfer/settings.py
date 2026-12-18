import os
import re
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
DEBUG = False
SECRET_KEY = Path(os.environ["SECRET_KEY_FILE"]).read_text().strip()
if len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 5:
    raise ImproperlyConfigured("Provide a randomly generated Django key.")
host = os.environ["FRAME_HOST"].lower()
if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", host):
    raise ImproperlyConfigured("Set FRAME_HOST to one hostname or IPv4 address.")
port = int(os.environ.get("HTTPS_PORT", "8443"))
ALLOWED_HOSTS = [host]
CSRF_TRUSTED_ORIGINS = [f"https://{host}:{port}"]
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
SECURE_HSTS_SECONDS = 3600
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/surfer/tv/"
LOGOUT_REDIRECT_URL = LOGIN_URL
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 1
AXES_LOCKOUT_PARAMETERS = ["username", "ip_address"]
AXES_CLIENT_IP_CALLABLE = "framesurfer.settings.proxy_client_ip"


def proxy_client_ip(request):
    return request.META.get("HTTP_X_REAL_IP", request.META.get("REMOTE_ADDR"))


# A household host cannot impose HTTPS on sibling services or join public preload lists.
SILENCED_SYSTEM_CHECKS = ["security.W005", "security.W021"]
AXES_RESET_ON_SUCCESS = True

INSTALLED_APPS = [
    'axes',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'surfer',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'axes.middleware.AxesMiddleware',
]

ROOT_URLCONF = 'framesurfer.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'framesurfer.wsgi.application'


# Database
# https://docs.djangoproject.com/en/5.0/ref/settings/#databases

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': Path(os.environ.get('DATA_DIR', BASE_DIR)) / 'db.sqlite3',
        'OPTIONS': {'timeout': 10, 'transaction_mode': 'IMMEDIATE'},
    }
}


# Password validation
# https://docs.djangoproject.com/en/5.0/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/5.0/topics/i18n/

LANGUAGE_CODE = 'en-us'


USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/5.0/howto/static-files/

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

# Default primary key field type
# https://docs.djangoproject.com/en/5.0/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR))
MEDIA_ROOT = DATA_DIR / "media"
TV_NETWORKS = os.environ.get("TV_NETWORKS", "192.168.1.0/24").split(",")
PHOTO_MAX_BYTES = int(os.environ.get("PHOTO_MAX_BYTES", 1_073_741_824))
PHOTO_MAX_DAYS = int(os.environ.get("PHOTO_MAX_DAYS", 30))
TIME_ZONE = os.environ.get("FRAME_TIME_ZONE", "America/New_York")
if PHOTO_MAX_BYTES <= 0 or PHOTO_MAX_DAYS <= 0:
    raise ImproperlyConfigured("Photo storage limits must be positive.")
