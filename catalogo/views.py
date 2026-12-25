import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Exists, F, Max, OuterRef, Prefetch, Q, Subquery
from django.http import Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_POST

from cuentas.correo import con_correo
from cuentas.models import Entrada, Historial, Seguimiento

from . import servicios
from .forms import (
    AvisoForm, EnListaForm, ExplorarForm, GrupoForm, LanzamientoForm, ListaForm, NovelaForm,
    ResenaForm,
)
from .models import (
    EnLista, Etiqueta, Genero, Grupo, Lanzamiento, Lista, Miembro, Moderado, Novela, Persona, Resena,
    Traduccion,
)


# ---------- utilidades ----------

def paginar(request, qs, por_pagina):
    return Paginator(qs, por_pagina).get_page(request.GET.get("p"))


def volver(request, defecto):
    destino = request.POST.get("volver", "")
    if url_has_allowed_host_and_scheme(destino, {request.get_host()}, request.is_secure()):
        return redirect(destino)
    return redirect(defecto)


def ip(request):
    return request.META.get(settings.CABECERA_IP or "REMOTE_ADDR") or request.META["REMOTE_ADDR"]


def limite_envios(request, form, maximo=30):
    """Frena el envío masivo. Devuelve True si hay que rechazarlo."""
    quien = request.user.pk if request.user.is_authenticated else ip(request)
    if getattr(request.user, "publica_directo", False):
        return False
    if servicios.supera_limite(f"envio:{quien}", maximo, 3600):
        form.add_error(None, "Has enviado muchas cosas en poco tiempo. Prueba dentro de una hora.")
        return True
    return False


def novela_o_404(request, slug):
    """Las pendientes solo las ven quien las envió y el equipo."""
    novela = get_object_or_404(Novela, slug=slug)
    if novela.revision != Moderado.Revision.PUBLICADO:
        u = request.user
        if not (u.is_authenticated and (u.is_staff or novela.enviado_por_id == u.pk)):
            raise Http404
    return novela


def publicada_o_404(slug):
    return get_object_or_404(Novela, slug=slug, revision=Moderado.Revision.PUBLICADO)


# ---------- portada y listados ----------

def inicio(request):
    solo_mias = request.GET.get("mias") == "1" and request.user.is_authenticated
    qs = Lanzamiento.objects.visibles(request.user).filter(
        en_novedades=True).select_related("novela", "grupo")
    if solo_mias:
        qs = qs.filter(novela__in=request.user.entradas.exclude(estado="dejada").values("novela"))
    base = servicios.sin_lo_oculto(Novela.objects.visibles(request.user), request.user)
    if request.user.is_authenticated:
        mia = Entrada.objects.filter(usuario=request.user, novela=OuterRef("novela"))
        qs = qs.filter(novela__in=base).exclude(
            grupo__in=request.user.ocultar_grupos.values("pk")
        ).annotate(mi_capitulo=Subquery(mia.values("capitulo")[:1]))
        if request.user.ocultar_leidos:
            qs = qs.exclude(Exists(mia.filter(capitulo__gte=OuterRef("capitulo"))))
    return render(request, "catalogo/inicio.html", {
        "pagina": paginar(request, qs, 40),
        "solo_mias": solo_mias, "con_acciones": request.user.is_authenticated,
        "con_filtros": servicios.hay_filtros(request.user),
        "populares": servicios.con_popularidad(base, 7).order_by("-popularidad", "-lectores")[:8],
        "nuevas": base.order_by("-publicada_en")[:6],
    })


def _mas_filtros(d):
    """¿Hay más filtros además del texto? Entonces no encontrar nada no dice que falte la novela."""
    return any(v for k, v in d.items() if k not in ("q", "orden", "modo"))


def explorar(request):
    form = ExplorarForm(request.GET)
    form.is_valid()
    d = form.cleaned_data
    qs = Novela.objects.visibles(request.user)
    if d.get("q"):
        qs = servicios.buscar(qs, d["q"])
    for campo in ("tipo", "origen", "estado"):
        if d.get(campo):
            qs = qs.filter(**{campo: d[campo]})
    if d.get("caps"):
        qs = qs.filter(num_lanzamientos__gte=d["caps"])
    if d.get("nota"):
        qs = qs.filter(nota_media__gte=d["nota"])
    if d.get("completa"):
        qs = qs.filter(traduccion_completa=True)
    if d.get("g"):
        if d.get("modo") == "o":
            qs = qs.filter(generos__in=d["g"]).distinct()
        else:
            for genero in d["g"]:
                qs = qs.filter(generos=genero)
    if d.get("gx"):
        qs = qs.exclude(generos__in=d["gx"])
    for etiqueta in d.get("etiqueta") or []:
        qs = qs.filter(etiquetas=etiqueta)
    if d.get("fuera") and request.user.is_authenticated:
        qs = qs.exclude(entradas__usuario=request.user)
    orden = d.get("orden") or "lectores"
    qs = qs.order_by(*ExplorarForm.ORDENES[orden][1]).prefetch_related("generos")
    pagina = paginar(request, qs, 24)
    falta = "" if pagina.paginator.count or _mas_filtros(d) else d.get("q", "")
    if falta:
        servicios.anotar_busqueda(request, d["q"])
    mas = {g.slug for g in d.get("g") or []}
    menos = {g.slug for g in d.get("gx") or []}
    return render(request, "catalogo/explorar.html", {
        "form": form, "pagina": pagina, "falta": falta,
        "generos": [
            (g, "si" if g.slug in mas else "no" if g.slug in menos else "")
            for g in Genero.objects.all()
        ],
        "etiquetas_elegidas": d.get("etiqueta") or [],
        "etiquetas": Etiqueta.objects.annotate(
            n=Count("novelas", filter=Q(novelas__revision="publicado"))
        ).filter(n__gt=0).order_by("-n", "nombre")[:200],
        "filtrado": any(v for k, v in d.items() if k not in ("orden", "modo")),
    })


def sugerencias(request):
    q = request.GET.get("q", "").strip()
    if len(q) < 2:
        return JsonResponse({"novelas": []})
    qs = servicios.buscar(Novela.objects.visibles(request.user), q).order_by("-lectores")[:7]
    return JsonResponse({"novelas": [
        {"titulo": n.titulo, "url": n.get_absolute_url(), "origen": n.get_origen_display()}
        for n in qs
    ]})


PERIODOS = {"semana": ("Esta semana", 7), "mes": ("Este mes", 30), "siempre": ("De siempre", 0),
            "nota": ("Mejor nota", 0)}


def clasificacion(request, periodo="semana"):
    if periodo not in PERIODOS:
        raise Http404
    qs = Novela.objects.visibles(request.user).prefetch_related("generos")
    if periodo == "siempre":
        qs = qs.order_by("-lectores", "-nota_media", "titulo")
    elif periodo == "nota":
        # Con pocas notas la media engaña: se acerca a 3 hasta reunir suficientes (peso 5).
        qs = qs.filter(notas__gt=0).annotate(
            ajustada=(F("nota_media") * F("notas") + 15.0) / (F("notas") + 5.0)
        ).order_by("-ajustada", "-notas", "titulo")
    else:
        qs = servicios.con_popularidad(qs, PERIODOS[periodo][1]).order_by(
            "-popularidad", "-lectores", "titulo")
    return render(request, "catalogo/clasificacion.html", {
        "pagina": paginar(request, qs, 25), "periodo": periodo,
        "periodos": [(k, v[0]) for k, v in PERIODOS.items()],
    })


def generos(request):
    visibles = Count("novelas", filter=Q(novelas__in=Novela.objects.visibles(request.user)))
    return render(request, "catalogo/generos.html", {
        "generos": Genero.objects.annotate(n=visibles),
        "etiquetas": Etiqueta.objects.annotate(n=visibles).filter(n__gt=0).order_by("nombre"),
    })


def _coleccion(request, qs, **extra):
    qs = qs.order_by("-lectores", "titulo").prefetch_related("generos")
    return render(request, "catalogo/coleccion.html", {"pagina": paginar(request, qs, 24), **extra})


def genero(request, slug):
    g = get_object_or_404(Genero, slug=slug)
    return _coleccion(request, Novela.objects.visibles(request.user).filter(generos=g),
                      titulo=f"Novelas de {g.nombre.lower()}", texto=g.descripcion)


def etiqueta(request, slug):
    e = get_object_or_404(Etiqueta, slug=slug)
    return _coleccion(request, Novela.objects.visibles(request.user).filter(etiquetas=e),
                      titulo=f"Etiqueta: {e.nombre}")


def _sigue(request, **que):
    return request.user.is_authenticated and request.user.seguimientos.filter(**que).exists()


@login_required
@require_POST
def seguir(request, slug, que):
    """Empieza o deja de seguir a un grupo o a un autor."""
    if que == "grupo":
        obj = get_object_or_404(Grupo, slug=slug, revision="publicado")
    else:
        obj = get_object_or_404(Persona, slug=slug)
    s, nuevo = Seguimiento.objects.get_or_create(usuario=request.user, **{que: obj})
    if nuevo:
        messages.success(request, f"Sigues a {obj}. Te avisaremos cuando empiece otra novela.")
    else:
        s.delete()
        messages.success(request, f"Ya no sigues a {obj}.")
    return volver(request, obj)


@login_required
@require_POST
def ocultar_novela(request, slug):
    n = publicada_o_404(slug)
    if request.user.ocultar_novelas.filter(pk=n.pk).exists():
        request.user.ocultar_novelas.remove(n)
        messages.success(request, f"«{n}» vuelve a salir en tus novedades.")
    else:
        request.user.ocultar_novelas.add(n)
        messages.success(request, f"«{n}» ya no saldrá en tus novedades.")
    return volver(request, n)


def persona(request, slug):
    p = get_object_or_404(Persona, slug=slug)
    qs = Novela.objects.visibles(request.user).filter(Q(autores=p) | Q(artistas=p)).distinct()
    return _coleccion(request, qs, titulo=p.nombre, texto="Novelas que escribe o ilustra.",
                      seguir=reverse("seguir_autor", args=[p.slug]), siguiendo=_sigue(request, persona=p))


# ---------- ficha ----------

def _datos_buscadores(n):
    """Datos estructurados (schema.org) para que Google muestre autor y nota."""
    raiz = f"{settings.ESQUEMA}://{settings.DOMINIO}"
    d = {"@context": "https://schema.org", "@type": "Book", "name": n.titulo,
         "url": raiz + n.get_absolute_url(), "description": n.sinopsis[:300],
         "genre": [g.nombre for g in n.generos.all()],
         "author": [{"@type": "Person", "name": a.nombre} for a in n.autores.all()]}
    if n.lista_otros_titulos:
        d["alternateName"] = n.lista_otros_titulos
    if n.portada:
        d["image"] = raiz + n.portada.url
    if n.notas:
        d["aggregateRating"] = {"@type": "AggregateRating", "ratingValue": round(n.nota_media, 1),
                                "ratingCount": n.notas, "bestRating": 5, "worstRating": 1}
    # «<» escapado: una sinopsis no puede cerrar la etiqueta <script>.
    return mark_safe(json.dumps(d, ensure_ascii=False).replace("<", "\\u003c"))


def _ritmo(n, estados, preparan):
    """Cómo va la traducción en conjunto: basta un grupo activo para que siga en marcha."""
    if n.traduccion_completa:
        return "Completa"
    if not n.num_lanzamientos:
        return "En preparación" if preparan else "Sin empezar"
    if not estados or "activa" in estados:
        return "En marcha"
    return "En pausa" if "pausa" in estados else "Parada"


def novela(request, slug):
    n = novela_o_404(request, slug)
    if n.adulta and not getattr(request.user, "ver_adulto", False) and not request.session.get("adulto"):
        if request.method == "POST":
            request.session["adulto"] = True
            return redirect(n)
        return render(request, "catalogo/adulto.html", {"novela": n, "sin_anuncios": True})
    if n.revision == Moderado.Revision.PUBLICADO:
        servicios.contar_visita(request, n)

    lanzamientos = n.lanzamientos.filter(
        revision="publicado", fecha__lte=timezone.now()
    ).select_related("grupo")
    grupos = list(Grupo.objects.filter(
        pk__in=lanzamientos.order_by().values("grupo"), revision="publicado"))
    grupo_elegido = request.GET.get("grupo", "")
    como_va = dict(n.traducciones.values_list("grupo", "estado"))
    for g in grupos:
        g.como_va = Traduccion.Estado(como_va.get(g.pk, "activa"))
    preparan = [t.grupo for t in Traduccion.en_preparacion().filter(novela=n)]
    se_busca = Novela.objects.se_buscan().filter(pk=n.pk).exists()
    if grupo_elegido:
        lanzamientos = lanzamientos.filter(grupo__slug=grupo_elegido)

    entrada = mia = None
    resenas = n.resenas.filter(oculta=False).select_related("usuario").annotate(
        num_utiles=Count("utiles")).order_by("-num_utiles", "-creado")
    if request.user.is_authenticated:
        entrada = n.entradas.filter(usuario=request.user).first()
        mia = n.resenas.filter(usuario=request.user).first()
        resenas = resenas.annotate(me_sirvio=Exists(
            Resena.utiles.through.objects.filter(resena=OuterRef("pk"), usuario=request.user)))
    total = n.entradas.exclude(nota=None).count()
    tambien = list(servicios.tambien_leen(n, request.user))
    cuenta = dict(n.entradas.exclude(nota=None).order_by().values_list("nota").annotate(Count("id")))
    return render(request, "catalogo/novela.html", {
        "novela": n, "datos": _datos_buscadores(n),
        "pagina": paginar(request, lanzamientos.order_by("-capitulo", "-fecha"), 30),
        "primero": lanzamientos.order_by("capitulo", "fecha").first(),
        "ritmo": _ritmo(n, [g.como_va for g in grupos], preparan),
        "se_busca": se_busca, "preparan": preparan, "la_pido": se_busca and request.user.is_authenticated
        and n.peticiones.filter(usuario=request.user, cumplida=None).exists(),
        "grupos": grupos, "grupo_elegido": grupo_elegido,
        "entrada": entrada, "estados": Entrada.Estado.choices, "notas": [5, 4, 3, 2, 1],
        "resenas": resenas[:30], "mi_resena": mia,
        "reparto": [(i, cuenta.get(i, 0), round(100 * cuenta.get(i, 0) / total) if total else 0)
                    for i in range(5, 0, -1)],
        "relaciones": n.relaciones.filter(
            destino__in=Novela.objects.visibles(request.user)).select_related("destino"),
        "parecidas": servicios.parecidas(n, request.user, sin=tambien), "tambien": tambien,
        "listas": n.listas.filter(publica=True).select_related("usuario")[:5],
        "form_lista": EnListaForm(usuario=request.user) if request.user.is_authenticated else None,
        "sin_anuncios": n.adulta,
        "oculta": request.user.is_authenticated
        and request.user.ocultar_novelas.filter(pk=n.pk).exists(),
    })


# ---------- peticiones de traducción ----------

def peticiones(request):
    """Lo que los lectores quieren en español y nadie traduce."""
    ver = request.GET.get("ver") if request.GET.get("ver") in ("nuevas", "conseguidas") else "pedidas"
    visibles = Novela.objects.visibles(request.user).prefetch_related("generos")
    if ver == "conseguidas":
        qs = visibles.filter(peticiones__cumplida__isnull=False).annotate(
            pidieron=Count("peticiones", filter=Q(peticiones__cumplida__isnull=False)),
            lograda=Max("peticiones__cumplida")).order_by("-lograda")
    elif ver == "nuevas":
        qs = visibles.se_buscan().order_by("-publicada_en")
    else:
        qs = visibles.se_buscan().filter(pedidos__gt=0).order_by("-pedidos", "-publicada_en")
    pagina = paginar(request, qs, 20)
    ids = [n.pk for n in pagina]
    preparan = {}
    for t in Traduccion.en_preparacion().filter(novela__in=ids):
        preparan.setdefault(t.novela_id, []).append(t.grupo)
    pido = set(request.user.peticiones.filter(novela__in=ids, cumplida=None).values_list(
        "novela", flat=True)) if request.user.is_authenticated else ()
    for n in pagina:
        n.preparan, n.la_pido = preparan.get(n.pk, []), n.pk in pido
    return render(request, "catalogo/peticiones.html", {"pagina": pagina, "ver": ver})


@login_required
@require_POST
@con_correo
def pedir(request, slug):
    n = publicada_o_404(slug)
    mia = n.peticiones.filter(usuario=request.user, cumplida=None).first()
    if mia:
        mia.delete()
        messages.info(request, f"Has quitado tu voto a «{n}».")
    elif not Novela.objects.se_buscan().filter(pk=n.pk).exists():
        messages.info(request, f"No hace falta pedirla: «{n}» ya está en español o alguien la traduce.")
    elif servicios.supera_limite(f"pedir:{request.user.pk}", 60, 3600):
        messages.error(request, "Has votado muchas seguidas. Espera un rato.")
    else:
        n.peticiones.update_or_create(
            usuario=request.user, defaults={"cumplida": None, "creado": timezone.now()})
        messages.success(request, f"Has pedido «{n}». Te avisaremos en cuanto salga un capítulo.")
    return volver(request, n)


def ir(request, pk):
    """Cuenta el clic y manda al lector a la web del grupo."""
    lan = get_object_or_404(
        Lanzamiento, pk=pk, revision="publicado", novela__revision="publicado")
    servicios.contar_clic(request, lan)
    respuesta = HttpResponseRedirect(lan.url)
    respuesta["X-Robots-Tag"] = "noindex, nofollow"
    return respuesta


def al_azar(request):
    n = Novela.objects.visibles(request.user).filter(num_lanzamientos__gt=0).order_by("?").first()
    return redirect(n or "explorar")


# ---------- estante ----------

def _capitulo(valor):
    try:
        c = Decimal(str(valor).replace(",", ".")).quantize(Decimal("0.1"))
    except (InvalidOperation, ValueError):
        return None
    return c if c.is_finite() and 0 <= c < 100000 else None


@login_required
@require_POST
def estante_guardar(request, slug):
    n = publicada_o_404(slug)
    if request.POST.get("quitar"):
        n_borradas, _ = Entrada.objects.filter(usuario=request.user, novela=n).delete()
        if n_borradas:
            messages.success(request, f"«{n}» ya no está en tu estante.")
        return volver(request, n)
    entrada = Entrada.objects.filter(usuario=request.user, novela=n).first() or Entrada(
        usuario=request.user, novela=n)
    antes = entrada.capitulo
    if request.POST.get("estado") in Entrada.Estado.values:
        entrada.estado = request.POST["estado"]
    if "capitulo" in request.POST:
        c = _capitulo(request.POST["capitulo"] or 0)
        if c is None:
            messages.error(request, "El capítulo tiene que ser un número.")
            return volver(request, n)
        entrada.capitulo = c
    if "nota" in request.POST:
        nota = request.POST["nota"]
        entrada.nota = int(nota) if nota in ("1", "2", "3", "4", "5") else None
    entrada.save()
    if entrada.capitulo != antes:
        Historial.objects.create(
            usuario=request.user, novela=n, desde=antes, hasta=entrada.capitulo)
    # La reseña muestra la misma nota: que no se contradigan.
    if entrada.nota:
        Resena.objects.filter(usuario=request.user, novela=n).update(nota=entrada.nota)
    messages.success(request, f"Guardado: «{n}», {entrada.get_estado_display().lower()}.")
    return volver(request, n)


@login_required
def seguir_leyendo(request, slug):
    """Abre el primer capítulo que al lector le falta."""
    entrada = get_object_or_404(Entrada, usuario=request.user, novela__slug=slug)
    lan = entrada.novela.lanzamientos.filter(
        revision="publicado", novela__revision="publicado", fecha__lte=timezone.now(),
        capitulo__gt=entrada.capitulo,
    ).order_by("capitulo", "fecha").first()
    if lan:
        return redirect("ir", pk=lan.pk)
    messages.info(request, "Vas al día: no hay capítulos después del tuyo.")
    return redirect(entrada.novela)


# ---------- reseñas ----------

@login_required
@con_correo
def resena_editar(request, slug):
    n = publicada_o_404(slug)
    actual = Resena.objects.filter(novela=n, usuario=request.user).first()
    if request.method == "POST" and request.POST.get("borrar"):
        if actual:
            actual.delete()
            messages.success(request, "Reseña borrada.")
        return redirect(n)
    entrada = Entrada.objects.filter(novela=n, usuario=request.user).first()
    inicial = {} if actual or not entrada else {"nota": entrada.nota, "capitulo": entrada.capitulo}
    form = ResenaForm(request.POST or None, instance=actual, initial=inicial)
    if request.method == "POST" and form.is_valid() and not limite_envios(request, form):
        form.instance.novela, form.instance.usuario = n, request.user
        r = form.save()
        if entrada:
            entrada.nota = r.nota
            entrada.save()
        else:
            Entrada.objects.create(
                usuario=request.user, novela=n, nota=r.nota, capitulo=r.capitulo)
        messages.success(request, "Reseña publicada.")
        return redirect(r)
    return render(request, "catalogo/formulario.html", {
        "form": form, "titulo": f"Reseña de {n}", "boton": "Publicar reseña", "volver_a": n,
        "borrable": actual, "texto": "Si cuentas algo importante de la trama, marca los spoilers.",
    })


@login_required
@require_POST
def resena_util(request, pk):
    r = get_object_or_404(Resena, pk=pk, oculta=False, novela__revision="publicado")
    if r.usuario_id != request.user.pk:
        if r.utiles.filter(pk=request.user.pk).exists():
            r.utiles.remove(request.user)
        else:
            r.utiles.add(request.user)
    return redirect(r)


# ---------- grupos ----------

def grupos(request):
    desde = timezone.now() - timedelta(days=30)
    qs = Grupo.objects.filter(revision="publicado").annotate(
        caps=Count("lanzamientos", filter=Q(lanzamientos__revision="publicado")),
        caps_mes=Count("lanzamientos", filter=Q(
            lanzamientos__revision="publicado", lanzamientos__fecha__gte=desde)),
        verificado=Exists(Miembro.objects.filter(grupo=OuterRef("pk"), responsable=True)),
    ).order_by("-caps_mes", "nombre")
    return render(request, "catalogo/grupos.html", {"pagina": paginar(request, qs, 50)})


def grupo(request, slug):
    g = get_object_or_404(Grupo, slug=slug, revision="publicado")
    propios = Lanzamiento.objects.visibles(request.user).filter(grupo=g)
    novelas = list(Novela.objects.visibles(request.user).filter(
        pk__in=propios.order_by().values("novela")).order_by("-ultima_fecha")[:60])
    como_va = {t.novela_id: t for t in g.traducciones.exclude(estado="activa")}
    for n in novelas:
        n.como_va = como_va[n.pk].get_estado_display() if n.pk in como_va else ""
    return render(request, "catalogo/grupo.html", {
        "grupo": g, "siguiendo": _sigue(request, grupo=g), "novelas": novelas,
        "prepara": Novela.objects.visibles(request.user).filter(
            pk__in=Traduccion.en_preparacion().filter(grupo=g).values("novela")),
        "verificado": g.miembros.filter(responsable=True).exists(),
        "lo_llevo": request.user.is_authenticated and g.miembros.filter(usuario=request.user).exists(),
        "pagina": paginar(request, propios.select_related("novela", "grupo"), 30),
    })


# ---------- listas ----------

def listas(request):
    qs = Lista.objects.filter(publica=True).select_related("usuario").annotate(
        n=Count("items")).filter(n__gt=0).order_by("-actualizado").prefetch_related(
        Prefetch("novelas", Novela.objects.visibles(request.user)))
    return render(request, "catalogo/listas.html", {"pagina": paginar(request, qs, 20)})


def lista(request, slug):
    l = get_object_or_404(Lista.objects.select_related("usuario"), slug=slug)
    if not l.publica and l.usuario != request.user:
        raise Http404
    items = l.items.filter(
        novela__in=Novela.objects.visibles(request.user)
    ).select_related("novela").prefetch_related("novela__generos")
    return render(request, "catalogo/lista.html", {"lista": l, "items": items})


@login_required
@con_correo
def lista_editar(request, slug=None):
    actual = get_object_or_404(Lista, slug=slug, usuario=request.user) if slug else None
    if actual and request.method == "POST" and request.POST.get("borrar"):
        actual.delete()
        messages.success(request, "Lista borrada.")
        return redirect("perfil", request.user.username)
    form = ListaForm(request.POST or None, instance=actual)
    if request.method == "POST" and form.is_valid() and not limite_envios(request, form):
        form.instance.usuario = request.user
        l = form.save()
        messages.success(request, "Lista guardada.")
        return redirect(l)
    return render(request, "catalogo/formulario.html", {
        "form": form, "titulo": "Editar lista" if actual else "Nueva lista",
        "boton": "Guardar lista", "volver_a": actual or "/listas/", "borrable": actual,
        "texto": "" if actual else "Después, añade novelas desde la ficha de cada una.",
    })


@login_required
@require_POST
def lista_anadir(request, slug):
    n = publicada_o_404(slug)
    form = EnListaForm(request.POST, usuario=request.user)
    if form.is_valid():
        l = form.cleaned_data["lista"]
        EnLista.objects.update_or_create(
            lista=l, novela=n, defaults={"comentario": form.cleaned_data["comentario"]})
        l.save(update_fields=["actualizado"])
        messages.success(request, f"Añadida a «{l}».")
    else:
        messages.error(request, "Elige una de tus listas.")
    return redirect(n)


@login_required
@require_POST
def lista_quitar(request, pk):
    item = get_object_or_404(EnLista, pk=pk, lista__usuario=request.user)
    l = item.lista
    item.delete()
    return redirect(l)


# ---------- envíos de los lectores ----------

def _enviar(request, form, titulo, texto, boton, volver_a, al_publicar=None, maximo=30):
    if request.method == "POST" and form.is_valid() and not limite_envios(request, form, maximo):
        directo = form.directo() if hasattr(form, "directo") else request.user.publica_directo
        form.instance.enviado_por = request.user
        form.instance.revision = "publicado" if directo else "pendiente"
        obj = form.save()
        if directo:
            messages.success(request, "Publicado.")
            return redirect(al_publicar or obj)
        messages.success(request, "Recibido. Aparecerá en cuanto alguien del equipo lo revise.")
        return redirect(volver_a)
    return render(request, "catalogo/formulario.html", {
        "form": form, "titulo": titulo, "texto": texto, "boton": boton, "volver_a": volver_a})


@login_required
@con_correo
def proponer_novela(request):
    pide = "pedir" in request.GET
    form = NovelaForm(request.POST or None, request.FILES or None,
                      initial={"pido": pide, "titulo": request.GET.get("titulo", "")[:250]})
    return _enviar(
        request, form, "Pedir una traducción" if pide else "Añadir una novela",
        "Cuanto mejor la cuentes, más votos tendrá. En «otros títulos» pon el original: así la encuentran "
        "los grupos." if pide else "Busca antes si ya está. Escribe la sinopsis con tus palabras.",
        "Enviar petición" if pide else "Enviar novela", "/peticiones/" if pide else "/explorar/")


@login_required
@con_correo
def proponer_grupo(request):
    return _enviar(
        request, GrupoForm(request.POST or None, initial={"soy": "soy" in request.GET}),
        "Añadir un grupo de traducción", "", "Enviar grupo", "/grupos/")


@login_required
@con_correo
def proponer_capitulo(request, slug):
    n = novela_o_404(request, slug)
    mis_grupos = Grupo.objects.filter(revision="publicado", miembros__usuario=request.user)
    if n.revision != "publicado" and not mis_grupos.exists():
        raise Http404  # solo un grupo prepara capítulos de una novela que aún se revisa
    # El grupo que pide el enlace, el que ya la traduce o, si solo tiene uno, ese.
    mio = (mis_grupos.filter(slug=request.GET.get("grupo", "")).first()
           or mis_grupos.filter(lanzamientos__novela=n).first()
           or (mis_grupos.first() if mis_grupos.count() == 1 else None))
    inicial, texto = {}, "Enlaza a la página del grupo o a la publicación oficial, nunca a copias."
    if mio:
        ultimo = mio.lanzamientos.filter(novela=n).exclude(revision="rechazado").order_by("-capitulo").first()
        inicial = {"grupo": mio, "capitulo": int(ultimo.capitulo) + 1 if ultimo else 1,
                   "volumen": ultimo.volumen if ultimo else None}
        texto = "Si enlaza a la web de tu grupo, se publica al momento."
    return _enviar(
        request, LanzamientoForm(request.POST or None, novela=n, usuario=request.user, initial=inicial),
        f"Añadir capítulo de {n}", texto, "Enviar capítulo", n.get_absolute_url(), al_publicar=n,
        maximo=200 if mio else 30)


def aviso(request):
    form = AvisoForm(request.POST or None, initial={
        "pagina": request.GET.get("pagina", "")[:300], "motivo": request.GET.get("motivo")})
    if request.method == "POST" and form.is_valid() and not limite_envios(request, form):
        if request.user.is_authenticated:
            form.instance.usuario = request.user
        form.save()
        messages.success(request, "Gracias. Lo revisaremos.")
        return redirect("inicio")
    return render(request, "catalogo/formulario.html", {
        "form": form, "titulo": "Avisar al equipo", "boton": "Enviar aviso", "volver_a": "/",
        "texto": "Datos equivocados, enlaces caídos, reseñas fuera de lugar o derechos de autor."})


# ---------- fijas ----------

def pagina_fija(request, nombre):
    return render(request, f"paginas/{nombre}.html", {"sin_anuncios": True})


def manifiesto(request):
    """Permite instalar el sitio en el móvil como una aplicación."""
    return JsonResponse({
        "name": settings.NOMBRE_SITIO, "short_name": "almacén", "lang": "es", "start_url": "/",
        "display": "standalone", "background_color": "#0d5743", "theme_color": "#0d5743",
        "icons": [{"src": static(f"icono-{t}.png"), "sizes": f"{t}x{t}", "type": "image/png",
                   "purpose": "any maskable"} for t in (192, 512)],
    }, content_type="application/manifest+json")


def salud(request):
    Genero.objects.exists()  # falla si la base de datos no responde
    return HttpResponse("ok", content_type="text/plain")


def robots(request):
    lineas = ["User-agent: *", "Disallow: /ir/", "Disallow: /trastienda/", "Disallow: /panel/", "Disallow: /cuenta/",
              "Disallow: /al-azar/", "Disallow: /explorar/?", "",
              f"Sitemap: {settings.ESQUEMA}://{settings.DOMINIO}/sitemap.xml"]
    return HttpResponse("\n".join(lineas) + "\n", content_type="text/plain")
