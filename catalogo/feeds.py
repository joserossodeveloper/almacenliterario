"""Trae capítulos nuevos leyendo el feed (RSS o Atom) de la web de cada grupo."""
import ipaddress
import re
import socket
import time
import urllib.request
from datetime import datetime, timedelta, timezone as tz
from decimal import Decimal
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from defusedxml.ElementTree import fromstring
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import Grupo, Lanzamiento, Novela, anfitrion, normalizar, solo_web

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


def descargar(url, espera=20):
    comprobar_destino(url)
    pedido = urllib.request.Request(url, headers={
        "User-Agent": f"{settings.NOMBRE_SITIO}/1.0 (+https://{settings.DOMINIO})",
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, text/html, */*"})
    fin, datos = time.monotonic() + espera, b""
    with urllib.request.build_opener(_Redireccion).open(pedido, timeout=min(espera, 10)) as r:
        while trozo := r.read1(65536):
            datos += trozo
            if len(datos) > MAXIMO:
                raise ValueError("La página es demasiado grande.")
            if time.monotonic() > fin:  # una web que gotea no puede retener al servidor
                raise ValueError("La web tarda demasiado en responder.")
    return datos


class _Enlaces(HTMLParser):
    def __init__(self):
        super().__init__()
        self.feeds = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if (tag == "link" and "alternate" in (a.get("rel") or "").lower() and a.get("href")
                and (a.get("type") or "").lower() in ("application/rss+xml", "application/atom+xml")):
            self.feeds.append(a["href"])


def descubrir(web):
    """Busca el feed de una web: el que anuncia su portada o los sitios de costumbre."""
    candidatos = []
    try:
        portada = _Enlaces()
        portada.feed(descargar(web, 8).decode("utf-8", errors="replace"))
        # Los de comentarios no traen capítulos.
        candidatos = [urljoin(web, f) for f in portada.feeds if "comment" not in f.lower()]
    except (OSError, ValueError):
        pass
    raiz = web if web.endswith("/") else web + "/"
    for url in [*candidatos[:2], urljoin(raiz, "feed/"), urljoin(raiz, "/feeds/posts/default")][:3]:
        if anfitrion(url) != anfitrion(web) or len(url) > 200:
            continue
        try:
            if entradas(descargar(url, 6), url):
                return url
        except Exception:  # no existe o no es un feed: se prueba el siguiente
            continue
    return ""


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


def con_alias(grupo, indice):
    """Añade los nombres que el grupo usa en su web para cada novela."""
    propios = {(_limpio(a), t.novela_id) for t in grupo.traducciones.exclude(alias="")
               for a in t.alias.split(",") if len(_limpio(a)) >= 2}
    return sorted(propios | set(indice), key=lambda p: -len(p[0])) if propios else indice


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
    ahora, nuevos, dudosos, indice = timezone.now(), 0, [], con_alias(grupo, indice)
    lista = entradas(datos if datos is not None else descargar(grupo.feed), grupo.feed)
    for titulo, enlace, fecha in reversed(lista[:200]):
        try:
            solo_web(enlace)
        except ValidationError:
            continue
        # Incluye los rechazados: un enlace ya descartado no vuelve a proponerse.
        if len(enlace) > 500 or Lanzamiento.objects.filter(url=enlace).exists():
            continue
        visto = reconocer(titulo, indice)
        if not visto:
            dudosos.append(titulo)
            continue
        novela, volumen, capitulo = visto
        if Lanzamiento.objects.filter(novela=novela, grupo=grupo, capitulo=capitulo, detalle="").exclude(
                revision="rechazado").exists():
            continue
        fecha = min(fecha or ahora, ahora)
        Lanzamiento.objects.create(
            novela_id=novela, grupo=grupo, volumen=volumen, capitulo=capitulo, url=enlace, fecha=fecha,
            revision="publicado" if grupo.feed_directo and grupo.publica_solo((novela, capitulo, enlace)) else "pendiente",
            en_novedades=ahora - fecha < timedelta(days=3))
        nuevos += 1
    return nuevos, dudosos


def leer(grupo, indice=None):
    """Lee el feed de un grupo y apunta cómo fue. Devuelve (nuevos, estado, si se pudo leer)."""
    try:
        nuevos, dudosos = traer(grupo, indice_titulos() if indice is None else indice)
        estado, bien = "", True
        if dudosos:
            estado = f"Sin reconocer ({len(dudosos)}): " + " · ".join(dudosos[:5])
    except Exception as e:  # un feed roto no debe parar a los demás
        nuevos, estado, bien = 0, f"No se pudo leer: {e}", False
    Grupo.objects.filter(pk=grupo.pk).update(feed_leido=timezone.now(), feed_estado=estado[:500])
    return nuevos, estado, bien


def traer_todos(aviso=lambda *_: None):
    indice = indice_titulos()
    for g in Grupo.objects.filter(revision="publicado").exclude(feed=""):
        nuevos, estado, _ = leer(g, indice)
        aviso(g, nuevos, estado)
