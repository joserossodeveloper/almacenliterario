from django.db import models
from django.db.models import Q
from django.utils import timezone


class AnuncioQuerySet(models.QuerySet):
    def vigentes(self):
        ahora = timezone.now()
        return self.filter(activo=True).filter(
            Q(desde=None) | Q(desde__lte=ahora), Q(hasta=None) | Q(hasta__gt=ahora)
        )


class Anuncio(models.Model):
    class Espacio(models.TextChoices):
        CABECERA = "cabecera", "Cabecera (horizontal, todas las páginas)"
        LATERAL = "lateral", "Lateral (300×250)"
        LISTADO = "listado", "Entre resultados (horizontal)"
        FICHA = "ficha", "Ficha de novela, bajo la sinopsis"

    nombre = models.CharField(max_length=100, help_text="Solo para ti; no se muestra.")
    espacio = models.CharField(max_length=10, choices=Espacio)
    codigo = models.TextField(
        "código", help_text="HTML del anuncio, tal cual lo da AdSense u otra red. "
        "Se inserta sin filtrar: pega solo código de fuentes en las que confíes.",
    )
    activo = models.BooleanField(default=True)
    peso = models.PositiveSmallIntegerField(
        default=1, help_text="Si varios comparten espacio, los de más peso salen más."
    )
    desde = models.DateTimeField(null=True, blank=True)
    hasta = models.DateTimeField(null=True, blank=True)

    objects = AnuncioQuerySet.as_manager()

    class Meta:
        ordering = ["espacio", "nombre"]

    def __str__(self):
        return f"{self.nombre} ({self.espacio})"
