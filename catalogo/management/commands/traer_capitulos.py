from django.core.management.base import BaseCommand

from catalogo.feeds import traer_todos


class Command(BaseCommand):
    help = "Lee los feeds de los grupos y añade los capítulos nuevos."

    def handle(self, **_):
        traer_todos(lambda g, n, e: self.stdout.write(f"{g}: {n} nuevos. {e}".strip()))
