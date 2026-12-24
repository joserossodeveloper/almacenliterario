"""Configuración. Todo lo que cambia entre tu PC y el servidor sale de variables de entorno."""
import os
import sys
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def si(nombre, defecto=False):
    return os.environ.get(nombre, str(defecto)).strip().lower() in ("1", "true", "si", "sí", "yes")


DEBUG = si("DEBUG", False)
SECRET_KEY = os.environ.get("SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("Falta SECRET_KEY (o usa DEBUG=1 para trabajar en tu PC).")
    SECRET_KEY = "solo-para-desarrollo"

# Dominio público, sin https://. Se usa en enlaces canónicos, correos y sitemap.
DOMINIO = os.environ.get("DOMINIO", "localhost:8000")
ESQUEMA = "http" if DEBUG else "https"
ALLOWED_HOSTS = ["*"] if DEBUG else [
    h.strip() for h in os.environ.get("ALLOWED_HOSTS", DOMINIO).split(",") if h.strip()
]
# Las webs de los grupos ven que la visita viene de aquí (solo el dominio, nunca la página).
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
CSRF_TRUSTED_ORIGINS = [] if DEBUG else [f"https://{h.lstrip('.')}" for h in ALLOWED_HOSTS]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "whitenoise.runserver_nostatic",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    "django.contrib.humanize",
    "cuentas",
    "catalogo",
    "anuncios",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "config.privado.ModoPrivado",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "catalogo.contexto.sitio",
            ],
        },
    },
]

DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}", conn_max_age=60
    )
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Los contadores de límite de uso viven aquí. En base de datos los comparten todos
# los procesos del servidor; en memoria cada proceso llevaría su propia cuenta.
CACHES = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
    if DEBUG
    else {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "cache_sitio"}
}

AUTHENTICATION_BACKENDS = ["cuentas.acceso.UsuarioOCorreo"]
AUTH_USER_MODEL = "cuentas.Usuario"
LOGIN_URL = "entrar"
LOGIN_REDIRECT_URL = "mi_estante"
LOGOUT_REDIRECT_URL = "inicio"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{v}"}
    for v in (
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
]

LANGUAGE_CODE = "es"
TIME_ZONE = os.environ.get("TIME_ZONE", "UTC")
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", BASE_DIR / "media"))
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if DEBUG
        else "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}

# Correo (recuperar contraseña). Sin servidor configurado, se imprime en la consola.
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
EMAIL_BACKEND = (
    "django.core.mail.backends.smtp.EmailBackend"
    if EMAIL_HOST
    else "django.core.mail.backends.console.EmailBackend"
)
VERIFICAR_CORREO = bool(EMAIL_HOST)  # sin correo no se puede pedir confirmación
EMAIL_TIMEOUT = 10
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", 587))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_SSL = EMAIL_PORT == 465  # ese puerto cifra desde el principio; el 587, después
EMAIL_USE_TLS = not EMAIL_USE_SSL and si("EMAIL_USE_TLS", True)
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", f"no-responder@{DOMINIO.split(':')[0]}")

# Sitio
NOMBRE_SITIO = "almacenliterario"
CORREO_CONTACTO = os.environ.get("CORREO_CONTACTO", "")

# Con una clave aquí, el sitio queda cerrado al público y fuera de Google.
CLAVE_PRIVADA = os.environ.get("CLAVE_PRIVADA", "").strip()

# Publicidad
ANUNCIOS_ACTIVOS = si("ANUNCIOS_ACTIVOS", True)
ADSENSE_CLIENTE = os.environ.get("ADSENSE_CLIENTE", "")  # ca-pub-XXXXXXXXXXXXXXXX
ADS_TXT = os.environ.get("ADS_TXT", "")  # líneas separadas por "|"

# Dirección real del visitante: solo se confía en la cabecera si hay un proxy delante.
CABECERA_IP = os.environ.get("CABECERA_IP", "")  # p. ej. HTTP_CF_CONNECTING_IP

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = si("SSL_REDIRECT", True)
    SECURE_REDIRECT_EXEMPT = [r"^salud/$"]  # la consulta Docker por dentro, sin HTTPS
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(os.environ.get("HSTS_SEGUNDOS", 3600))

if "test" in sys.argv:  # cifrado rápido y sitio abierto: solo para las pruebas
    CLAVE_PRIVADA = ""
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
