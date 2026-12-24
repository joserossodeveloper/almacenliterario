from django.core.management.base import BaseCommand

from catalogo.enlaces import comprobar


class Command(BaseCommand):
    help = "Comprueba unos cuantos enlaces de capítulos y apunta los que ya no existen."

    def handle(self, **_):
        self.stdout.write(f"Enlaces comprobados: {comprobar()}")
