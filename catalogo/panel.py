"""Panel del equipo: revisar envíos con un toque y ver cómo va el sitio."""
import csv
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from cuentas.models import Entrada, Usuario

from . import importar
from .models import (
    Aviso, BusquedaFallida, Genero, Grupo, Lanzamiento, Novela, Resena, SolicitudGrupo, Visita,
)
from .servicios import capitulos_para_equipo, enlaces_caidos, resolver_solicitud, resolver_web

MODELOS = {"novela": Novela, "grupo": Grupo, "capitulo": Lanzamiento, "aviso": Aviso}


def equipo(vista):
    @login_required
    def dentro(request, *args, **kwargs):
        u = request.user
        if not (u.is_staff and u.has_perms([
                f"catalogo.change_{m._meta.model_name}" for m in MODELOS.values()])):
            raise PermissionDenied
        return vista(request, *args, **kwargs)
    return dentro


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
    pendientes = {"revision": "pendiente"}
    return render(request, "catalogo/panel.html", {
        "novelas": Novela.objects.filter(**pendientes).select_related("enviado_por").prefetch_related(
            "autores", "generos").order_by("creado")[:20],
        "grupos": Grupo.objects.filter(**pendientes).select_related("enviado_por").order_by("creado")[:20],
        "solicitudes": SolicitudGrupo.objects.filter(estado="pendiente").exclude(
            grupo__revision="rechazado").select_related("grupo", "usuario").order_by("creado")[:30],
        "webs": Grupo.objects.exclude(web_nueva="").annotate(caps=Count("lanzamientos"))[:30],
        "capitulos": capitulos_para_equipo().select_related(
            "novela", "grupo", "enviado_por").order_by("novela__titulo", "capitulo")[:100],
        "avisos": Aviso.objects.filter(resuelto=False).select_related("usuario").order_by("creado")[:30],
        "caidos": enlaces_caidos().select_related(
            "novela", "grupo").order_by("novela__titulo", "capitulo")[:100],
        "cifras": cifras, "feeds": Grupo.objects.exclude(feed="").order_by("nombre"),
        "busquedas": BusquedaFallida.objects.order_by("-veces", "-ultima")[:15],
        "mas_clics": Novela.objects.annotate(clics=Sum("lanzamientos__clics")).filter(
            clics__gt=0).order_by("-clics")[:10],
        "sin_anuncios": True,
    })


@equipo
@require_POST
def revisar(request, tipo):
    if tipo not in MODELOS:
        raise Http404
    ids = [i for i in request.POST.getlist("id") if i.isdigit()]
    accion = request.POST.get("accion")
    if tipo == "aviso":
        Aviso.objects.filter(pk__in=ids).update(resuelto=True)
        messages.success(request, "Aviso resuelto.")
    elif tipo == "capitulo" and accion == "funciona":
        n = Lanzamiento.objects.filter(pk__in=ids).update(fallos=0, comprobado=timezone.now())
        messages.success(request, f"Marcados como buenos: {n}.")
    elif tipo == "capitulo" and accion == "retirar":
        n = 0
        for obj in Lanzamiento.objects.filter(pk__in=ids, revision="publicado"):
            obj.revision = "rechazado"
            obj.save()
            n += 1
        messages.success(request, f"Retirados: {n}.")
    elif accion in ("publicado", "rechazado"):
        n = 0
        # Uno a uno: así se recalculan contadores y salen los avisos a los lectores.
        for obj in MODELOS[tipo].objects.filter(pk__in=ids, revision="pendiente"):
            obj.revision = accion
            obj.save()
            n += 1
        messages.success(request, f"{'Publicados' if accion == 'publicado' else 'Rechazados'}: {n}.")
    return redirect("panel")


@equipo
@require_POST
def solicitud(request, pk):
    s = get_object_or_404(SolicitudGrupo.objects.select_related("grupo", "usuario"), pk=pk, estado="pendiente")
    aceptar = request.POST.get("accion") == "aceptar"
    resolver_solicitud(s, aceptar)
    messages.success(request, f"{s.usuario.username} ya lleva {s.grupo}." if aceptar else "Petición rechazada.")
    return redirect("panel")


@equipo
@require_POST
def web(request, pk):
    g = get_object_or_404(Grupo.objects.exclude(web_nueva=""), pk=pk)
    aceptar = request.POST.get("accion") == "aceptar"
    n = resolver_web(g, aceptar)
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
    return render(request, "catalogo/importar.html", datos)


@equipo
def plantilla_novelas(request):
    r = HttpResponse("\ufeff", content_type="text/csv; charset=utf-8")
    r["Content-Disposition"] = 'attachment; filename="plantilla-novelas.csv"'
    csv.writer(r).writerows([importar.COLUMNAS, importar.EJEMPLO])
    return r
