"""Busca capítulos cuyo enlace ya no existe. Poco a poco y sin molestar a las webs de los grupos."""
import urllib.error
import urllib.request
from collections import Counter
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db.models import F, Q
from django.utils import timezone

from .feeds import _Redireccion, comprobar_destino
from .models import Lanzamiento


def existe(url):
    """False solo si la web dice claramente que esa página no está (404 o 410)."""
    try:
        comprobar_destino(url)
        pedido = urllib.request.Request(url, headers={
            "User-Agent": f"{settings.NOMBRE_SITIO}/1.0 (+https://{settings.DOMINIO})"})
        with urllib.request.build_opener(_Redireccion).open(pedido, timeout=10):
            return True
    except urllib.error.HTTPError as e:
        return e.code not in (404, 410)
    except (OSError, ValueError):  # caída pasajera, bloqueo o certificado: no es prueba de nada
        return True


def comprobar(cuantos=25, por_web=4):
    """Repasa los que llevan más tiempo sin mirarse. Un 404 se confirma otro día antes de avisar."""
    ahora = timezone.now()
    toca = Lanzamiento.objects.filter(revision="publicado").filter(
        Q(comprobado=None) | Q(comprobado__lt=ahora - timedelta(days=30))
        | Q(fallos=1, comprobado__lt=ahora - timedelta(days=1))
    ).order_by("-fallos", F("comprobado").asc(nulls_first=True), "id")
    webs, hechos = Counter(), 0
    for lan in toca[:cuantos * 20]:
        web = urlsplit(lan.url).hostname
        if webs[web] >= por_web:
            continue
        webs[web] += 1
        hechos += 1
        fallos = 0 if existe(lan.url) else min(lan.fallos + 1, 9)
        Lanzamiento.objects.filter(pk=lan.pk).update(comprobado=timezone.now(), fallos=fallos)
        if hechos >= cuantos:
            break
    return hechos
