"""Trae capítulos nuevos leyendo el feed (RSS o Atom) de la web de cada grupo."""
import ipaddress
import re
import socket
import urllib.request
from datetime import datetime, timedelta, timezone as tz
from decimal import Decimal
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit

from defusedxml.ElementTree import fromstring
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import Lanzamiento, Novela, normalizar, solo_web

MAXIMO = 3 * 1024 * 1024
CAPITULO = re.compile(r"\b(?:capitulos?|caps?|chapters?|ch|c|episodio|ep)[\s.:#-]*(\d{1,5}(?:[.,]\d)?)\b")
VOLUMEN = re.compile(r"\b(?:volumen|volume|vol|v|tomo)[\s.:#-]*(\d{1,3})(?=\b|c)")


def comprobar_destino(url):
    """Solo webs públicas: que nadie use el servidor para curiosear en su red interna."""
    partes = urlsplit(url)
    if partes.scheme not in ("http", "https") or not partes.hostname:
        raise ValueError("La dirección del feed no es válida.")
    puerto = partes.port or (443 if partes.scheme == "https" else 80)
    for *_, destino in socket.getaddrinfo(partes.hostname, puerto, type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(destino[0].split("%")[0]).is_global:
            raise ValueError("La dirección del feed no es pública.")


class _Redireccion(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        comprobar_destino(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def descargar(url):
    comprobar_destino(url)
    pedido = urllib.request.Request(url, headers={
        "User-Agent": f"{settings.NOMBRE_SITIO}/1.0 (+https://{settings.DOMINIO})",
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"})
    with urllib.request.build_opener(_Redireccion).open(pedido, timeout=20) as r:
        datos = r.read(MAXIMO + 1)
    if len(datos) > MAXIMO:
        raise ValueError("El feed es demasiado grande.")
    return datos


def _fecha(texto):
    if not texto:
        return None
    try:
        f = parsedate_to_datetime(texto)
    except (ValueError, TypeError):
        try:
            f = datetime.fromisoformat(texto.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return f if f.tzinfo else f.replace(tzinfo=tz.utc)


def entradas(datos, base=""):
    """[(título, enlace, fecha)] de un feed RSS o Atom."""
    salida = []
    for nodo in fromstring(datos).iter():
        if nodo.tag.rsplit("}", 1)[-1] not in ("item", "entry"):
            continue
        campos, enlace = {}, ""
        for hijo in nodo:
            nombre = hijo.tag.rsplit("}", 1)[-1]
            if nombre == "link":
                if hijo.get("href"):
                    if hijo.get("rel", "alternate") == "alternate":
                        enlace = hijo.get("href")
                else:
                    enlace = enlace or (hijo.text or "").strip()
            else:
                campos.setdefault(nombre, "".join(hijo.itertext()).strip())
        fecha = campos.get("pubDate") or campos.get("published") or campos.get("updated")
        salida.append((" ".join(campos.get("title", "").split()), urljoin(base, enlace), _fecha(fecha)))
    return salida


def _limpio(texto):
    return " ".join(re.sub(r"[^\w\s.,#]", " ", normalizar(texto)).split())


def indice_titulos():
    """Todos los títulos conocidos, de más largo a más corto: gana el más concreto."""
    pares = set()
    for n in Novela.objects.filter(revision="publicado").only("pk", "titulo", "otros_titulos"):
        for t in [n.titulo, *n.lista_otros_titulos]:
            limpio = _limpio(t)
            if len(limpio) >= 3:
                pares.add((limpio, n.pk))
    return sorted(pares, key=lambda p: -len(p[0]))


def reconocer(titulo, indice):
    """«Mi novela – Vol. 2 Capítulo 15» → (id de la novela, volumen, capítulo), o None."""
    texto = _limpio(titulo)
    for nombre, pk in indice:
        resto, n = re.subn(rf"(?<!\w){re.escape(nombre)}(?!\w)", " ", texto, count=1)
        if not n:
            continue
        vol, cap = VOLUMEN.search(resto), CAPITULO.search(resto)
        numero = cap.group(1) if cap else None
        if not numero:  # «Mi novela 15»: solo si queda un único número
            sueltos = re.findall(r"\d+(?:[.,]\d)?", VOLUMEN.sub(" ", resto))
            numero = sueltos[0] if len(sueltos) == 1 and len(sueltos[0]) <= 5 else None
        if not numero:
            return None
        return pk, int(vol.group(1)) if vol else None, Decimal(numero.replace(",", "."))
    return None


def traer(grupo, indice, datos=None):
    """Añade los capítulos nuevos de un grupo. Devuelve (añadidos, títulos sin reconocer)."""
    ahora, nuevos, dudosos = timezone.now(), 0, []
    lista = entradas(datos if datos is not None else descargar(grupo.feed), grupo.feed)
    for titulo, enlace, fecha in reversed(lista[:200]):
        try:
            solo_web(enlace)
        except ValidationError:
            continue
        # Incluye los rechazados: lo que ya descartaste no vuelve a proponerse.
        if len(enlace) > 500 or Lanzamiento.objects.filter(url=enlace).exists():
            continue
        visto = reconocer(titulo, indice)
        if not visto:
            dudosos.append(titulo)
            continue
        novela, volumen, capitulo = visto
        if Lanzamiento.objects.filter(novela=novela, grupo=grupo, capitulo=capitulo, detalle="").exists():
            continue
        fecha = min(fecha or ahora, ahora)
        Lanzamiento.objects.create(
            novela_id=novela, grupo=grupo, volumen=volumen, capitulo=capitulo, url=enlace, fecha=fecha,
            revision="publicado" if grupo.feed_directo else "pendiente",
            en_novedades=ahora - fecha < timedelta(days=3))
        nuevos += 1
    return nuevos, dudosos


def traer_todos(aviso=lambda *_: None):
    from .models import Grupo
    indice = indice_titulos()
    for g in Grupo.objects.filter(revision="publicado").exclude(feed=""):
        try:
            nuevos, dudosos = traer(g, indice)
            estado = f"Sin reconocer ({len(dudosos)}): " + " · ".join(dudosos[:5]) if dudosos else ""
        except Exception as e:  # un feed roto no debe parar a los demás
            nuevos, estado = 0, f"No se pudo leer: {e}"
        Grupo.objects.filter(pk=g.pk).update(feed_leido=timezone.now(), feed_estado=estado[:500])
        aviso(g, nuevos, estado)
