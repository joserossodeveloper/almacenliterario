"""Panel del equipo: revisar envíos con un toque y ver cómo va el sitio."""
import csv
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from cuentas.models import Entrada, Usuario

from . import importar
from .discord import atender
from .models import (
    Aviso, BusquedaFallida, Genero, Grupo, Lanzamiento, Novela, Resena, SolicitudGrupo, Visita,
)
from .permisos import apuntar, equipo, solo_dueno
from .servicios import (
    capitulos_para_equipo, enlaces_caidos, historial_envios, resolver_solicitud, resolver_web,
)

MODELOS = {"novela": Novela, "grupo": Grupo, "capitulo": Lanzamiento, "aviso": Aviso}
LLEGASTE_TARDE = "Alguien del equipo ya lo había revisado."


@equipo
def panel(request):
    hoy, ahora = timezone.localdate(), timezone.now()
    cifras = []
    for nombre, dias in (("Hoy", 1), ("7 días", 7), ("30 días", 30)):
        desde = ahora - timedelta(days=dias)
        cifras.append((
            nombre,
            Visita.objects.filter(dia__gt=hoy - timedelta(days=dias)).aggregate(t=Sum("total"))["t"] or 0,
            Usuario.objects.filter(date_joined__gte=desde).count(),
            Entrada.objects.filter(creado__gte=desde).count(),
            Resena.objects.filter(creado__gte=desde).count(),
            Lanzamiento.objects.filter(creado__gte=desde, revision="publicado").count(),
        ))
    novelas = list(Novela.objects.filter(revision="pendiente").select_related(
        "enviado_por").prefetch_related("autores", "generos").order_by("creado")[:20])
    grupos = list(Grupo.objects.filter(revision="pendiente").select_related(
        "enviado_por").order_by("creado")[:20])
    capitulos = list(capitulos_para_equipo().select_related(
        "novela", "grupo", "enviado_por").order_by("novela__titulo", "capitulo")[:100])
    envios = [*novelas, *grupos, *capitulos]
    historial = historial_envios({e.enviado_por_id for e in envios if e.enviado_por_id})
    for e in envios:
        e.antes = historial.get(e.enviado_por_id)
    for c in capitulos:
        c.suyo = bool(c.grupo and c.grupo.es_suyo(c.url))
        # Marcado de entrada solo lo que casi seguro está bien; el resto pide mirarlo.
        c.fiable = c.suyo and (not c.enviado_por_id or bool(
            c.antes and c.antes["publicados"] >= 3 and c.antes["rechazados"] * 10 <= c.antes["publicados"]))
    capitulos.sort(key=lambda c: not c.fiable)
    return render(request, "catalogo/panel.html", {
        "novelas": novelas, "grupos": grupos, "capitulos": capitulos,
        "solicitudes": SolicitudGrupo.objects.filter(estado="pendiente").exclude(
            grupo__revision="rechazado").select_related("grupo", "usuario").order_by("creado")[:30],
        "webs": Grupo.objects.exclude(web_nueva="").annotate(caps=Count("lanzamientos"))[:30],
        "avisos": Aviso.objects.filter(resuelto=False).select_related("usuario").order_by("creado")[:30],
        "caidos": enlaces_caidos().select_related(
            "novela", "grupo").order_by("novela__titulo", "capitulo")[:100],
        "cifras": cifras, "feeds": Grupo.objects.exclude(feed="").order_by("nombre"),
        "busquedas": BusquedaFallida.objects.order_by("-veces", "-ultima")[:15],
        "mas_clics": Novela.objects.annotate(clics=Sum("lanzamientos__clics")).filter(
            clics__gt=0).order_by("-clics")[:10],
        "sin_anuncios": True,
    })


@solo_dueno
def discord(request):
    canal, form, hecho = atender(request)
    if hecho:
        return redirect("discord")
    return render(request, "catalogo/discord.html", {
        "canal": canal, "form": form, "privado": settings.CLAVE_PRIVADA, "sin_anuncios": True})


@equipo
@require_POST
@transaction.atomic
def revisar(request, tipo):
    if tipo not in MODELOS:
        raise Http404
    ids = [i for i in request.POST.getlist("id") if i.isdigit()]
    accion = request.POST.get("accion")
    # Bloqueados mientras tanto: si dos personas pulsan a la vez, solo cuenta la primera.
    objetos = MODELOS[tipo].objects.select_for_update().filter(pk__in=ids)
    if tipo == "aviso":
        hechos, hizo, dicho = list(objetos.filter(resuelto=False)), "resolvió el aviso", "Avisos resueltos"
        objetos.update(resuelto=True)
    elif tipo == "capitulo" and accion == "funciona":
        hechos, hizo, dicho = list(objetos.filter(fallos__gt=0)), "dio por bueno el enlace de", "Marcados como buenos"
        objetos.update(fallos=0, comprobado=timezone.now())
    else:
        de, a, hizo, dicho = {
            "publicado": ("pendiente", "publicado", "publicó", "Publicados"),
            "rechazado": ("pendiente", "rechazado", "rechazó", "Rechazados"),
            "retirar": ("publicado", "rechazado", "retiró", "Retirados"),
        }.get(accion, (None,) * 4)
        if not de or accion == "retirar" and tipo != "capitulo":
            raise Http404
        hechos = list(objetos.filter(revision=de))
        # Uno a uno: así se recalculan contadores y salen los avisos a los lectores.
        for obj in hechos:
            obj.revision = a
            obj.save()
    if hechos:
        apuntar(request.user, hizo, *hechos)
        messages.success(request, f"{dicho}: {len(hechos)}.")
    else:
        messages.info(request, LLEGASTE_TARDE if ids else "No has marcado nada.")
    return redirect("panel")


@equipo
@require_POST
@transaction.atomic
def solicitud(request, pk):
    s = SolicitudGrupo.objects.select_for_update(of=["self"]).select_related("grupo", "usuario").filter(
        pk=pk, estado="pendiente").first()
    if not s:
        messages.info(request, LLEGASTE_TARDE)
        return redirect("panel")
    aceptar = request.POST.get("accion") == "aceptar"
    resolver_solicitud(s, aceptar)
    apuntar(request.user, f"{'dio' if aceptar else 'negó'} a {s.usuario.username} la cuenta de", s.grupo)
    messages.success(request, f"{s.usuario.username} ya lleva {s.grupo}." if aceptar else "Petición rechazada.")
    return redirect("panel")


@equipo
@require_POST
@transaction.atomic
def web(request, pk):
    g = Grupo.objects.select_for_update().exclude(web_nueva="").filter(pk=pk).first()
    if not g:
        messages.info(request, LLEGASTE_TARDE)
        return redirect("panel")
    aceptar = request.POST.get("accion") == "aceptar"
    nueva, n = g.web_nueva, resolver_web(g, aceptar)
    apuntar(request.user, f"{'aprobó' if aceptar else 'rechazó'} la web {nueva} de", g)
    messages.success(request, f"{g}: web cambiada. Capítulos pasados al dominio nuevo: {n}." if aceptar
                     else f"{g}: cambio rechazado.")
    return redirect("panel")


@equipo
@require_POST
def leer_feed(request, pk):
    from .feeds import leer
    g = get_object_or_404(Grupo.objects.exclude(feed=""), pk=pk)
    nuevos, _, bien = leer(g)
    if bien:
        messages.success(request, f"{g}: {nuevos} capítulos nuevos.")
    else:
        messages.error(request, f"{g}: no se pudo leer el feed.")
    return redirect("panel")


@equipo
def importar_novelas(request):
    datos = {"generos": Genero.objects.values_list("nombre", flat=True)}
    archivo = request.FILES.get("archivo")
    if request.method == "POST" and archivo:
        if archivo.size > 3 * 1024 * 1024:
            messages.error(request, "El archivo no puede pesar más de 3 MB.")
        else:
            datos["creadas"], datos["errores"] = importar.importar_novelas(
                importar.texto_de(archivo), request.user)
            if datos["creadas"]:
                apuntar(request.user, "importó novelas desde un archivo")
    return render(request, "catalogo/importar.html", datos)


@equipo
def plantilla_novelas(request):
    r = HttpResponse("\ufeff", content_type="text/csv; charset=utf-8")
    r["Content-Disposition"] = 'attachment; filename="plantilla-novelas.csv"'
    csv.writer(r).writerows([importar.COLUMNAS, importar.EJEMPLO])
    return r
