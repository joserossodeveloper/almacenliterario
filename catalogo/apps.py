from django.apps import AppConfig


class Config(AppConfig):
    name = "catalogo"
    verbose_name = "Catálogo"

    def ready(self):
        from django.db.models.signals import post_migrate

        from . import signals  # noqa: F401
        from .permisos import grupo_moderadores
        post_migrate.connect(grupo_moderadores, sender=self)
