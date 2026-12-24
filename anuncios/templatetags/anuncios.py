import random

from django import template
from django.conf import settings

from ..models import Anuncio

register = template.Library()


def se_muestran(context):
    """Sin anuncios para donantes ni en páginas para adultos (las redes lo prohíben)."""
    usuario = getattr(context.get("request"), "user", None)
    return (
        settings.ANUNCIOS_ACTIVOS
        and not getattr(usuario, "sin_anuncios", False)
        and not getattr(usuario, "ver_adulto", False)
        and not context.get("sin_anuncios")
    )


@register.inclusion_tag("anuncios/espacio.html", takes_context=True)
def anuncio(context, espacio):
    if not se_muestran(context):
        return {}
    opciones = list(Anuncio.objects.vigentes().filter(espacio=espacio, peso__gt=0))
    elegido = random.choices(opciones, [a.peso for a in opciones])[0] if opciones else None
    return {"espacio": espacio, "anuncio": elegido, "hueco": settings.DEBUG and not elegido}


@register.inclusion_tag("anuncios/adsense.html", takes_context=True)
def adsense(context):
    return {"cliente": settings.ADSENSE_CLIENTE if se_muestran(context) else ""}
