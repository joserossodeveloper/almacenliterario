from django.apps import AppConfig


class Config(AppConfig):
    name = "catalogo"
    verbose_name = "Catálogo"

    def ready(self):
        from . import signals  # noqa: F401
