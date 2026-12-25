"""Cuenta de grupo: lo que un grupo de traducción hace con su página y sus capítulos."""
import functools
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, F, IntegerField, Max, OuterRef, Subquery, Sum
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from cuentas.correo import con_correo
from cuentas.models import Entrada, Usuario

from . import feeds, servicios
from .discord import atender
from .forms import AjustesGrupoForm, EditarCapituloForm, SolicitudForm, TraduccionForm, WebNuevaForm
from .models import Canal, ClicDia, Grupo, Lanzamiento, Miembro, Novela, SolicitudGrupo, Traduccion
from .permisos import apuntar, es_equipo
from .views import limite_envios, paginar, volver


def gestiona(solo_responsable=False):
    """Deja pasar a los miembros del grupo y al equipo del sitio. Al resto, 404."""
    def decorador(vista):
        @functools.wraps(vista)
        @login_required
        def dentro(request, slug, *args, **kwargs):
            grupo = get_object_or_404(Grupo, slug=slug, revision="publicado")
            miembro = grupo.miembros.filter(usuario=request.user).first()
            equipo = es_equipo(request.user)
            request.manda = equipo or bool(miembro and miembro.responsable)
            if not (request.manda or miembro and not solo_responsable):
                raise Http404
            respuesta = vista(request, grupo, *args, **kwargs)
            if equipo and not miembro and request.method == "POST":
                apuntar(request.user, "hizo cambios en la cuenta de", grupo)
            return respuesta
        return dentro
    return decorador


def _pintar(request, grupo, pestana, **datos):
    return render(request, f"gestion/{pestana}.html", {
        "grupo": grupo, "pestana": pestana, "manda": request.manda, "sin_anuncios": True, **datos})


def _desde(dias):
    return timezone.localdate() - timedelta(days=dias - 1)


def _clics(grupo, dias):
    """Subconsulta: lectores enviados por novela en los últimos días."""
    return Coalesce(Subquery(
        ClicDia.objects.filter(grupo=grupo, novela=OuterRef("pk"), dia__gte=_desde(dias))
        .order_by().values("novela").annotate(t=Sum("total")).values("t"),
        output_field=IntegerField()), 0)


def _sus_novelas(grupo):
    publicados = Lanzamiento.objects.filter(
        grupo=grupo, novela=OuterRef("pk"), revision="publicado").order_by().values("novela")
    return Novela.objects.exclude(revision="rechazado").filter(
        pk__in=grupo.lanzamientos.filter(revision="publicado").order_by().values("novela")
    ).annotate(
        hasta=Subquery(publicados.annotate(m=Max("capitulo")).values("m")),
        ultima=Subquery(publicados.annotate(m=Max("fecha")).values("m")),
        clics30=_clics(grupo, 30),
    )


# ---------- pedir la página ----------

@login_required
@con_correo
def reclamar(request, slug):
    """«Este es mi grupo». El código es una prueba más; quien decide es el equipo."""
    grupo = get_object_or_404(Grupo, slug=slug, revision="publicado")
    if grupo.miembros.filter(usuario=request.user).exists():
        return redirect("gestionar", grupo.slug)
    llevado = grupo.miembros.filter(responsable=True).exists()
    actual = grupo.solicitudes.filter(usuario=request.user, estado="pendiente").first()
    solicitud = actual or SolicitudGrupo(grupo=grupo, usuario=request.user)
    form = SolicitudForm(request.POST or None, instance=solicitud)
    if request.method == "POST" and not llevado and form.is_valid() and not limite_envios(request, form):
        solicitud = form.save(commit=False)
        if grupo.web and not solicitud.codigo_visto:
            _mirar_codigo(request, solicitud)
        if solicitud.prueba or solicitud.codigo_visto:
            solicitud.save()
            if not actual:
                messages.success(request, "Petición enviada. Te avisaremos aquí en cuanto la revisemos.")
            return redirect("reclamar_grupo", grupo.slug)
        form.add_error("prueba", "Pon el código en tu web o cuéntanos cómo comprobar que eres del grupo.")
    return render(request, "gestion/reclamar.html", {
        "grupo": grupo, "form": form, "llevado": llevado, "actual": actual,
        "codigo": solicitud.codigo, "sin_anuncios": True})


def _mirar_codigo(request, solicitud):
    if servicios.supera_limite(f"codigo:{request.user.pk}", 10, 3600):
        return messages.error(request, "Has probado muchas veces. Espera un rato.")
    try:
        visto = solicitud.codigo.encode() in feeds.descargar(solicitud.grupo.web, 10)
    except (OSError, ValueError):
        return messages.info(request, "No hemos podido abrir la web del grupo desde aquí. No pasa nada: "
                                      "el equipo lo comprobará a mano.")
    if visto:
        solicitud.codigo_visto = timezone.now()
        messages.success(request, "Hemos visto el código en la web. Ya puedes quitarlo.")
    else:
        messages.info(request, "Todavía no vemos el código en la web. Si lo pones después, vuelve y pulsa "
                               "«Guardar y volver a mirar».")


# ---------- resumen ----------

@gestiona()
def resumen(request, grupo):
    pagina = paginar(request, _sus_novelas(grupo).order_by(F("ultima").desc(nulls_last=True)), 30)
    estados = {t.novela_id: t for t in grupo.traducciones.filter(novela__in=[n.pk for n in pagina])}
    for n in pagina:
        n.trad = estados.get(n.pk) or Traduccion(grupo=grupo, novela=n)
    pendientes = list(grupo.lanzamientos.filter(revision="pendiente").select_related(
        "novela", "enviado_por").order_by("novela__titulo", "capitulo")[:200])
    solos = set(grupo.publica_solo(*((lan.novela_id, lan.capitulo, lan.url) for lan in pendientes)))
    for lan in pendientes:
        lan.suyo = (lan.novela_id, lan.capitulo, lan.url) in solos
    return _pintar(
        request, grupo, "resumen", pagina=pagina,
        por_confirmar=[lan for lan in pendientes if lan.suyo],
        ajenos=[lan for lan in pendientes if not lan.suyo],
        caidos=grupo.lanzamientos.filter(revision="publicado", fallos__gte=2).select_related(
            "novela").order_by("novela__titulo", "capitulo")[:100],
        prepara=Traduccion.en_preparacion().filter(grupo=grupo).select_related("novela").order_by("-actualizado"),
        piden=_piden(grupo),
        clics30=grupo.clics_dia.filter(dia__gte=_desde(30)).aggregate(t=Sum("total"))["t"] or 0,
        seguidores=grupo.seguidores.count())


def _piden(grupo):
    """Lo más pedido que aún no prepara nadie."""
    return Novela.objects.se_buscan().filter(pedidos__gt=0).exclude(
        pk__in=Traduccion.en_preparacion().values("novela")).order_by("-pedidos", "-publicada_en")[:5]


@gestiona()
@require_POST
def preparar(request, grupo, novela):
    """El grupo dice que va a traducir algo (o que al final no)."""
    n = get_object_or_404(Novela, slug=novela, revision="publicado")
    if request.POST.get("accion") == "dejar":
        grupo.traducciones.filter(novela=n, estado="prevista").delete()
        messages.info(request, f"Ya no aparece que prepares «{n}».")
    elif not Novela.objects.se_buscan().filter(pk=n.pk).exists():
        messages.info(request, f"«{n}» ya se traduce. Si también la vas a traducir, añade tu primer capítulo.")
    elif Traduccion.en_preparacion().filter(grupo=grupo).exclude(novela=n).count() >= 5:
        messages.error(request, "Ya preparas cinco novelas. Empieza alguna antes de anunciar otra.")
    else:
        t, _ = Traduccion.objects.update_or_create(grupo=grupo, novela=n, defaults={"estado": "prevista"})
        servicios.avisar_prevista(t)
        messages.success(request, f"Anunciado: {grupo} prepara «{n}». Quienes la pedían ya lo saben.")
    return volver(request, _a(grupo))


@gestiona()
@require_POST
def revisar(request, grupo):
    """Publicar, rechazar, retirar o recuperar capítulos del grupo."""
    ids = [i for i in request.POST.getlist("id") if i.isdigit()]
    accion, n = request.POST.get("accion"), 0
    desde, hacia, retirado = {
        "publicar": ({"revision": "pendiente"}, "publicado", False),
        "rechazar": ({"revision": "pendiente"}, "rechazado", True),
        "retirar": ({"revision": "publicado"}, "rechazado", True),
        # Lo que retiró el equipo del sitio no lo puede recuperar el grupo.
        "recuperar": ({"revision": "rechazado", "retirado_grupo": True}, "publicado", False),
    }.get(accion, (None, "", False))
    if accion == "funciona":
        n = grupo.lanzamientos.filter(pk__in=ids).update(fallos=0, comprobado=timezone.now())
    elif desde:
        elegidos = list(grupo.lanzamientos.filter(pk__in=ids, **desde).select_related("novela", "grupo"))
        solos = set(grupo.publica_solo(*((lan.novela_id, lan.capitulo, lan.url) for lan in elegidos)))
        for lan in elegidos:
            if hacia == "publicado" and (lan.novela_id, lan.capitulo, lan.url) not in solos:
                continue
            lan.revision, lan.retirado_grupo = hacia, retirado
            lan.save()
            n += 1
    messages.success(request, {
        "publicar": "Publicados", "rechazar": "Descartados", "retirar": "Retirados",
        "recuperar": "Publicados de nuevo", "funciona": "Marcados como buenos"}.get(accion, "Cambiados")
        + f": {n}.")
    return volver(request, _a(grupo))


def _a(grupo, nombre="gestionar"):
    return reverse(nombre, args=[grupo.slug])


# ---------- capítulos ----------

@gestiona()
def capitulos(request, grupo):
    ver = "retirados" if request.GET.get("ver") == "retirados" else "publicados"
    qs = grupo.lanzamientos.exclude(novela__revision="rechazado").select_related("novela")
    qs = qs.filter(revision="publicado") if ver == "publicados" else qs.filter(
        revision="rechazado", retirado_grupo=True)
    novela = request.GET.get("novela", "")
    if novela:
        qs = qs.filter(novela__slug=novela)
    return _pintar(
        request, grupo, "capitulos", ver=ver, novela=novela,
        novelas=Novela.objects.filter(pk__in=grupo.lanzamientos.order_by().values("novela")).exclude(
            revision="rechazado").order_by("titulo").values_list("slug", "titulo"),
        pagina=paginar(request, qs.order_by("-fecha", "-capitulo"), 50))


@gestiona()
def capitulo(request, grupo, pk):
    lan = get_object_or_404(
        grupo.lanzamientos.select_related("novela", "grupo"), pk=pk, revision__in=["publicado", "pendiente"])
    form = EditarCapituloForm(request.POST or None, instance=lan)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Guardado: {lan}.")
        return redirect(_a(grupo, "gestionar_capitulos"))
    return render(request, "catalogo/formulario.html", {
        "form": form, "titulo": f"Corregir {lan}", "boton": "Guardar capítulo",
        "volver_a": _a(grupo, "gestionar_capitulos"), "sin_anuncios": True})


@gestiona()
def traduccion(request, grupo, novela):
    n = get_object_or_404(_sus_novelas(grupo), slug=novela)
    actual = grupo.traducciones.filter(novela=n).first() or Traduccion(grupo=grupo, novela=n)
    antes = actual.estado
    form = TraduccionForm(request.POST or None, instance=actual)
    if request.method == "POST" and form.is_valid():
        servicios.poner_estado(form.save(commit=False), antes)
        messages.success(request, f"Guardado: «{n}», {actual.get_estado_display().lower()}.")
        return redirect(_a(grupo))
    return render(request, "catalogo/formulario.html", {
        "form": form, "titulo": f"{n}", "boton": "Guardar", "volver_a": _a(grupo),
        "texto": "Los lectores lo ven en la ficha de la novela, junto al nombre del grupo.",
        "sin_anuncios": True})


# ---------- estadísticas ----------

SEMANAS = 12


@gestiona()
def cifras(request, grupo):
    lunes = timezone.localdate() - timedelta(days=timezone.localdate().weekday())
    inicio = lunes - timedelta(weeks=SEMANAS - 1)
    semanas = [0] * SEMANAS
    for dia, total in grupo.clics_dia.filter(dia__gte=inicio).values_list("dia").annotate(Sum("total")):
        semanas[min((dia - inicio).days // 7, SEMANAS - 1)] += total
    total = grupo.lanzamientos.filter(revision="publicado")
    en_estante = Entrada.objects.filter(novela=OuterRef("pk")).exclude(estado="dejada").order_by()
    return _pintar(
        request, grupo, "cifras",
        semanas=[(inicio + timedelta(weeks=i), c, round(100 * c / (max(semanas) or 1)))
                 for i, c in enumerate(semanas)],
        hoy=grupo.clics_dia.filter(dia=timezone.localdate()).aggregate(t=Sum("total"))["t"] or 0,
        dias7=grupo.clics_dia.filter(dia__gte=_desde(7)).aggregate(t=Sum("total"))["t"] or 0,
        dias30=grupo.clics_dia.filter(dia__gte=_desde(30)).aggregate(t=Sum("total"))["t"] or 0,
        siempre=total.aggregate(t=Sum("clics"))["t"] or 0,
        seguidores=grupo.seguidores.count(),
        pagina=paginar(request, _sus_novelas(grupo).annotate(
            clics7=_clics(grupo, 7),
            clics=Coalesce(Subquery(Lanzamiento.objects.filter(
                grupo=grupo, novela=OuterRef("pk"), revision="publicado").order_by().values("novela")
                .annotate(t=Sum("clics")).values("t"), output_field=IntegerField()), 0),
            estantes=Coalesce(Subquery(en_estante.values("novela").annotate(c=Count("id")).values("c"),
                                       output_field=IntegerField()), 0),
        ).order_by("-clics30", "-clics", "titulo"), 30),
        mejores=total.filter(clics__gt=0).select_related("novela").order_by("-clics")[:10])


# ---------- miembros ----------

@gestiona()
def miembros(request, grupo):
    return _pintar(request, grupo, "miembros", yo=request.user,
                   miembros=grupo.miembros.select_related("usuario"))


@gestiona(solo_responsable=True)
@require_POST
def miembro_nuevo(request, grupo):
    nombre = request.POST.get("usuario", "").strip()
    u = Usuario.objects.filter(username__iexact=nombre, is_active=True).first() if nombre else None
    if not u:
        messages.error(request, "No hay ningún lector con ese nombre de usuario. Tiene que crear su cuenta antes.")
    elif grupo.miembros.count() >= 40:
        messages.error(request, "El grupo ya tiene 40 miembros, el máximo.")
    else:
        m, nuevo = Miembro.objects.get_or_create(grupo=grupo, usuario=u)
        if nuevo:
            servicios.notificar(
                u, f"miembro:{m.pk}", f"{request.user.username} te ha añadido al equipo de {grupo}. "
                "Si es un error, puedes salir desde «Miembros».", _a(grupo, "gestionar_miembros"))
            messages.success(request, f"{u.username} ya puede publicar capítulos de {grupo}.")
        else:
            messages.info(request, f"{u.username} ya está en el grupo.")
    return redirect(_a(grupo, "gestionar_miembros"))


@gestiona()
@require_POST
def miembro_cambiar(request, grupo, pk):
    """Hacer responsable, dejar de serlo, quitar a alguien o salir."""
    m = get_object_or_404(grupo.miembros.select_related("usuario"), pk=pk)
    accion, propio = request.POST.get("accion"), m.usuario_id == request.user.pk
    if not (request.manda or propio and accion == "quitar"):
        raise Http404
    otros = grupo.miembros.exclude(pk=m.pk)
    ultimo = m.responsable and not otros.filter(responsable=True).exists()
    if accion == "responsable":
        grupo.miembros.filter(pk=m.pk).update(responsable=True)
        messages.success(request, f"{m.usuario.username} ahora también es responsable.")
    elif ultimo and (otros.exists() or accion == "normal"):
        messages.error(request, "Nombra antes a otra persona responsable: el grupo no puede quedarse sin nadie.")
    elif accion == "normal":
        grupo.miembros.filter(pk=m.pk).update(responsable=False)
        messages.success(request, f"{m.usuario.username} ya no es responsable.")
    elif accion == "quitar":
        m.delete()
        messages.success(request, f"Has salido de {grupo}." if propio else f"{m.usuario.username} ya no está en el grupo.")
        if propio:
            return redirect(grupo)
    return redirect(_a(grupo, "gestionar_miembros"))


# ---------- ajustes ----------

@gestiona(solo_responsable=True)
def ajustes(request, grupo):
    que = request.POST.get("que")
    antes = grupo.feed
    form = AjustesGrupoForm(request.POST if que == "ajustes" else None, instance=grupo)
    web = WebNuevaForm(request.POST if que == "web" else None, instance=Grupo.objects.get(pk=grupo.pk))
    if que == "ajustes" and form.is_valid():
        g = form.save()
        messages.success(request, "Ajustes guardados.")
        if g.feed and g.feed != antes:
            return _leer(request, g)
        return redirect(_a(grupo, "gestionar_ajustes"))
    if que == "web" and web.is_valid():
        web.save()
        messages.success(request, "Recibido. El equipo lo revisará y te avisaremos.")
        return redirect(_a(grupo, "gestionar_ajustes"))
    return _pintar(request, grupo, "ajustes", form=form, web=web, canal=Canal.objects.filter(grupo=grupo).first())


@gestiona(solo_responsable=True)
def discord(request, grupo):
    canal, form, hecho = atender(request, grupo)
    if hecho:
        return redirect(_a(grupo, "gestionar_discord"))
    return _pintar(request, grupo, "discord", canal=canal, form=form)


def _leer(request, grupo):
    if servicios.supera_limite(f"feed:{grupo.pk}", 10, 3600):
        messages.error(request, "Se ha leído muchas veces seguidas. De todos modos se revisa solo cada media hora.")
        return redirect(_a(grupo))
    nuevos, estado, bien = feeds.leer(grupo)
    if not bien:
        messages.error(request, "No hemos podido leer el feed de tu web. Comprueba la dirección o prueba más tarde.")
        return redirect(_a(grupo, "gestionar_ajustes"))
    donde = "" if grupo.feed_directo or not nuevos else " Míralos abajo y confírmalos."
    messages.success(request, f"Feed leído. Capítulos nuevos: {nuevos}.{donde}")
    return redirect(_a(grupo))


@gestiona()
@require_POST
def leer_feed(request, grupo):
    return _leer(request, grupo) if grupo.feed else redirect(_a(grupo))


@gestiona(solo_responsable=True)
@require_POST
def buscar_feed(request, grupo):
    if not grupo.web:
        messages.error(request, "Primero dinos cuál es la web del grupo.")
    elif servicios.supera_limite(f"buscar-feed:{grupo.pk}", 6, 3600):
        messages.error(request, "Ya lo hemos buscado varias veces. Prueba dentro de una hora.")
    elif url := feeds.descubrir(grupo.web):
        Grupo.objects.filter(pk=grupo.pk).update(feed=url)
        grupo.feed = url
        messages.success(request, f"Encontrado: {url}")
        return _leer(request, grupo)
    else:
        messages.info(request, "No hemos encontrado ningún feed. Puedes añadir los capítulos a mano, o "
                               "preguntar en la ayuda de tu web por su «feed RSS».")
    return redirect(_a(grupo, "gestionar_ajustes"))
