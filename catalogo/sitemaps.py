from django.conf import settings
from django.contrib.sitemaps import Sitemap
from django.urls import reverse

from .models import Genero, Grupo, Lista, Novela


class _Sitio:
    domain = name = settings.DOMINIO


class Base(Sitemap):
    protocol = settings.ESQUEMA
    limit = 5000

    def get_urls(self, page=1, site=None, protocol=None):
        return super().get_urls(page, _Sitio, protocol)


class Novelas(Base):
    def items(self):
        return Novela.objects.visibles().order_by("pk")

    def lastmod(self, n):
        return n.ultima_fecha or n.creado


class Grupos(Base):
    def items(self):
        return Grupo.objects.filter(revision="publicado").order_by("pk")


class Generos(Base):
    def items(self):
        return Genero.objects.order_by("pk")


class Listas(Base):
    def items(self):
        return Lista.objects.filter(publica=True, items__isnull=False).distinct().order_by("pk")


class Fijas(Base):
    def items(self):
        return ["inicio", "explorar", "generos", "clasificacion", "grupos", "listas", "peticiones", "para_grupos"]

    def location(self, nombre):
        return reverse(nombre)


MAPAS = {"fijas": Fijas, "novelas": Novelas, "grupos": Grupos, "generos": Generos, "listas": Listas}
