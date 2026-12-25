from django.core.management.base import BaseCommand

from catalogo.discord import enviar_todo


class Command(BaseCommand):
    help = "Anuncia en Discord los capítulos que están en cola."

    def handle(self, **_):
        enviar_todo(lambda canal, n: self.stdout.write(f"{canal}: anunciados {n}."))
