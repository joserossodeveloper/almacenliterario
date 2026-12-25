"""Avisa de los capítulos nuevos en un canal de Discord, el del sitio o el de cada grupo.

Al publicarse un capítulo se pone en cola y el servicio de tareas la envía cada pocos minutos. Así
publicar no espera a Discord, y diez capítulos seguidos salen en un solo mensaje."""
import json
import re
import urllib.error
import urllib.request
from datetime import timedelta
from itertools import groupby

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.templatetags.static import static
from django.utils import timezone

from .models import Canal, PorAnunciar

DIRECCION = re.compile(
    r"https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/(\d{15,22})/([\w-]{40,120})/?",
    re.ASCII)
MARCAS = re.compile(r"[\\\[\]()*_~`|<>\n]")
POR_AVISO, POR_MENSAJE, LETRAS, POR_RONDA = 8, 10, 5500, 3  # Discord admite 10 fichas y 6000 letras


class SinRedireccion(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _enviar(url, mensaje):
    """Manda un mensaje. Devuelve el código de respuesta, o 0 si no se pudo conectar."""
    if settings.ESQUEMA == "https":
        mensaje["avatar_url"] = f"{raiz()}{static('icono-512.png')}"
    pedido = urllib.request.Request(url, method="POST", data=json.dumps({
        **mensaje, "username": settings.NOMBRE_SITIO,
        "allowed_mentions": {"parse": []},  # un título con «@everyone» no debe avisar a nadie
    }).encode(), headers={
        "Content-Type": "application/json",
        "User-Agent": f"DiscordBot ({raiz()}, 1.0)"})  # con otro formato, Discord lo bloquea
    try:
        with urllib.request.build_opener(SinRedireccion).open(pedido, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (OSError, ValueError):
        return 0


def raiz():
    return f"{settings.ESQUEMA}://{settings.DOMINIO}"


# ---------- la cola ----------

def encolar(*lanzamientos):
    """Capítulos recién publicados: a la cola de cada canal que los anuncia."""
    if settings.CLAVE_PRIVADA:
        return
    hace_poco = timezone.now() - timedelta(days=3)
    nuevos = [lan for lan in lanzamientos if lan.en_novedades and lan.fecha > hace_poco
              and lan.revision == lan.novela.revision == "publicado"]
    if nuevos:
        PorAnunciar.objects.bulk_create([
            PorAnunciar(canal=canal, lanzamiento=lan)
            for canal in Canal.objects.filter(activo=True) for lan in nuevos
            if canal.grupo_id in (None, lan.grupo_id) and (canal.adultas or not lan.novela.adulta)
        ], ignore_conflicts=True)


def enviar_todo(aviso=lambda *_: None):
    if settings.CLAVE_PRIVADA:
        return
    PorAnunciar.objects.filter(  # Discord o el sitio estuvieron caídos: ya no es noticia
        creado__lt=timezone.now() - timedelta(days=1), lanzamiento__fecha__lt=timezone.now() - timedelta(days=1),
    ).delete()
    for canal in Canal.objects.filter(activo=True, cola__isnull=False).distinct().select_related("grupo"):
        enviados, responde = _vaciar(canal)
        aviso(canal, enviados)
        if not responde:  # Discord está caído o nos pide calma: lo demás espera a la próxima ronda
            break


def _vaciar(canal):
    """Envía lo que haya en cola. Devuelve cuántos capítulos se anunciaron y si Discord responde."""
    cola, avisos, enviados = [], [], 0
    for p in canal.cola.select_related("lanzamiento__novela", "lanzamiento__grupo").order_by(
            "lanzamiento__novela", "lanzamiento__grupo", "lanzamiento__capitulo"):
        lan = p.lanzamiento
        if not lan.revision == lan.novela.revision == "publicado":
            p.delete()  # lo retiraron antes de anunciarlo
        elif lan.fecha <= timezone.now():
            cola.append(p)
    for _, juntos in groupby(cola, lambda p: (p.lanzamiento.novela_id, p.lanzamiento.grupo_id)):
        juntos = list(juntos)
        avisos.append((_ficha([p.lanzamiento for p in juntos]), [p.pk for p in juntos]))
    for _ in range(POR_RONDA):
        if not avisos:
            break
        fichas, claves, letras = [], [], 0
        while avisos and len(fichas) < POR_MENSAJE:
            letras += sum(len(avisos[0][0][c]) for c in ("title", "description")) + 100
            if letras > LETRAS:
                break
            ficha, pks = avisos.pop(0)
            fichas.append(ficha)
            claves += pks
        codigo = _enviar(canal.url, {"embeds": fichas})
        if codigo in (401, 403, 404):  # borraron el webhook: insistir haría que Discord nos bloquee
            canal.activo, canal.fallo = False, "Discord dice que esa dirección ya no existe. Crea otra y ponla aquí."
            canal.save()
            canal.cola.all().delete()
            break
        if codigo not in (200, 204, 400):
            return enviados, False
        PorAnunciar.objects.filter(pk__in=claves).delete()
        if codigo == 400:
            canal.fallo = "Discord no aceptó el último aviso."
        else:
            canal.ultimo, canal.fallo = timezone.now(), ""
            enviados += len(claves)
        canal.save()
    return enviados, True


def _ficha(lans):
    """Una novela y sus capítulos nuevos. El enlace lleva el grupo: Discord esconde los repetidos."""
    novela, grupo = lans[0].novela, lans[0].grupo
    caps = " · ".join(
        f"[{MARCAS.sub(' ', lan.codigo)[:40].strip()}]({raiz()}/ir/{lan.pk}/)" for lan in lans[-POR_AVISO:])
    if len(lans) > POR_AVISO:
        caps = f"{len(lans)} capítulos nuevos. Los últimos: {caps}"
    ficha = {"title": novela.titulo[:200], "description": caps, "color": 0x0D5743,
             "url": raiz() + novela.get_absolute_url() + (f"?grupo={grupo.slug}" if grupo else "")}
    if grupo:
        ficha["author"] = {"name": grupo.nombre[:90], "url": raiz() + grupo.get_absolute_url()}
    if novela.portada:
        ficha["thumbnail"] = {"url": raiz() + novela.portada.url}
    return ficha


# ---------- conectar un canal ----------

class CanalForm(forms.ModelForm):
    class Meta:
        model = Canal
        fields = ["url", "adultas"]
        labels = {"url": "Dirección del webhook", "adultas": "Anunciar también las novelas para adultos"}
        help_texts = {"adultas": "Solo si el canal está marcado en Discord para mayores de 18."}
        widgets = {"url": forms.URLInput(attrs={
            "placeholder": "https://discord.com/api/webhooks/…", "autocomplete": "off"})}

    def clean_url(self):
        m = DIRECCION.fullmatch(self.cleaned_data["url"].strip())
        if not m:
            raise ValidationError("No es la dirección de un webhook. Empieza por https://discord.com/api/webhooks/")
        return f"https://discord.com/api/webhooks/{m[1]}/{m[2]}"


def atender(request, grupo=None):
    """Lo que hace el formulario de Discord, del sitio o de un grupo. Devuelve (canal, form, hecho)."""
    from .servicios import supera_limite
    canal = Canal.objects.filter(grupo=grupo).first()
    form = CanalForm(request.POST if request.POST.get("discord") == "conectar" else None,
                     initial={"adultas": canal and canal.adultas})
    if request.method != "POST":
        return canal, form, False
    if request.POST.get("discord") == "quitar":
        Canal.objects.filter(grupo=grupo).delete()
        messages.success(request, "Ya no se avisará en Discord.")
        return None, form, True
    if form.is_valid():
        if supera_limite(f"discord:{request.user.pk}", 10, 3600):
            messages.error(request, "Has probado muchas veces. Espera un rato.")
            return canal, form, False
        codigo = _enviar(form.cleaned_data["url"], {
            "content": f"Conectado. Aquí saldrán los capítulos nuevos de {MARCAS.sub(' ', str(grupo or settings.NOMBRE_SITIO))}."})
        if codigo in (200, 204):
            Canal.objects.filter(grupo=grupo).delete()
            form.instance.grupo = grupo
            messages.success(request, "Conectado. Mira tu canal: acabamos de dejar un mensaje de prueba.")
            return form.save(), form, True
        form.add_error("url", "Discord no la reconoce. Cópiala otra vez, entera." if 400 <= codigo < 429 else
                       "Discord no responde ahora mismo. Prueba dentro de unos minutos.")
    return canal, form, False
