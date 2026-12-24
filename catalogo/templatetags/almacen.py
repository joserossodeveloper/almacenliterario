import zlib

from django import template
from django.utils import timezone

register = template.Library()


@register.inclusion_tag("inc/portada.html")
def portada(novela, ansiosa=False):
    """Portada subida o, si no hay, una etiqueta de cajón con el título."""
    return {"novela": novela, "tono": zlib.crc32(novela.slug.encode()) % 6, "ansiosa": ansiosa}


@register.filter
def dia(fecha):
    f = timezone.localtime(fecha).date()
    dif = (timezone.localdate() - f).days
    if dif == 0:
        return "Hoy"
    if dif == 1:
        return "Ayer"
    meses = ("enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre "
             "diciembre").split()
    nombre = ("lunes martes miércoles jueves viernes sábado domingo").split()[f.weekday()]
    anio = "" if f.year == timezone.localdate().year else f" de {f.year}"
    return f"{nombre.capitalize()} {f.day} de {meses[f.month - 1]}{anio}"


@register.filter
def num(valor):
    """12.0 → 12; 12.5 → 12,5"""
    if valor is None:
        return ""
    texto = f"{valor:.1f}"
    return texto.removesuffix(".0").replace(".", ",")


@register.filter
def crudo(valor):
    """Número con punto, como lo exige <input type=number>."""
    return f"{valor or 0:.1f}".removesuffix(".0")
