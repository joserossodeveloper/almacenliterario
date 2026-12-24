"""Contadores, popularidad y recomendaciones."""
from datetime import timedelta

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, F, IntegerField, Max, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from cuentas.models import Entrada

from .models import Lanzamiento, Moderado, Novela, Visita, normalizar


def recalcular_lanzamientos(novela_id):
    d = Lanzamiento.objects.filter(
        novela_id=novela_id, revision=Moderado.Revision.PUBLICADO
    ).aggregate(n=Count("id"), cap=Max("capitulo"), fecha=Max("fecha"))
    Novela.objects.filter(pk=novela_id).update(
        num_lanzamientos=d["n"], ultimo_capitulo=d["cap"], ultima_fecha=d["fecha"]
    )


def recalcular_lectores(novela_id):
    d = Entrada.objects.filter(novela_id=novela_id).aggregate(
        n=Count("id"), notas=Count("nota"), media=Avg("nota")
    )
    Novela.objects.filter(pk=novela_id).update(
        lectores=d["n"], notas=d["notas"], nota_media=d["media"] or 0
    )


def reindexar(novela):
    nombres = [novela.titulo, novela.otros_titulos, *novela.autores.values_list("nombre", flat=True)]
    Novela.objects.filter(pk=novela.pk).update(busqueda=normalizar(" ".join(nombres)))


def buscar(qs, texto):
    for palabra in normalizar(texto)[:100].split():
        qs = qs.filter(busqueda__contains=palabra)
    return qs


def contar_visita(request, novela):
    """Una visita por navegador, novela y día. Ignora a los robots que se identifican."""
    agente = request.META.get("HTTP_USER_AGENT", "").lower()
    if not agente or any(r in agente for r in ("bot", "crawl", "spider", "slurp", "preview")):
        return
    hoy = timezone.localdate()
    vistas = request.session.get("vistas", {})
    if vistas.get("dia") != hoy.isoformat():
        vistas = {"dia": hoy.isoformat(), "ids": []}
    if novela.pk in vistas["ids"]:
        return
    vistas["ids"].append(novela.pk)
    request.session["vistas"] = vistas
    if not Visita.objects.filter(novela=novela, dia=hoy).update(total=F("total") + 1):
        try:
            with transaction.atomic():
                Visita.objects.create(novela=novela, dia=hoy, total=1)
        except IntegrityError:
            Visita.objects.filter(novela=novela, dia=hoy).update(total=F("total") + 1)


def con_popularidad(qs, dias):
    """Añadir una novela al estante pesa como diez visitas: cuesta más y se finge peor."""
    desde = timezone.now() - timedelta(days=dias)

    def sub(consulta, valor):
        return Coalesce(
            Subquery(
                consulta.filter(novela=OuterRef("pk")).order_by().values("novela")
                .annotate(v=valor).values("v"),
                output_field=IntegerField(),
            ), 0,
        )

    return qs.annotate(
        vistas=sub(Visita.objects.filter(dia__gte=desde.date()), Sum("total")),
        nuevos_lectores=sub(Entrada.objects.filter(creado__gte=desde), Count("id")),
    ).annotate(popularidad=F("vistas") + F("nuevos_lectores") * 10)


def parecidas(novela, usuario, cuantas=6):
    """Las que comparten más géneros y etiquetas; una etiqueta en común vale el doble."""
    generos = list(novela.generos.values_list("pk", flat=True))
    etiquetas = list(novela.etiquetas.values_list("pk", flat=True))
    if not generos and not etiquetas:
        return Novela.objects.none()
    return (
        Novela.objects.visibles(usuario).exclude(pk=novela.pk)
        .annotate(afinidad=Count("generos", filter=Q(generos__in=generos), distinct=True)
                  + 2 * Count("etiquetas", filter=Q(etiquetas__in=etiquetas), distinct=True))
        .filter(afinidad__gt=0).order_by("-afinidad", "-lectores", "titulo")[:cuantas]
    )


def supera_limite(clave, maximo, segundos):
    """True si `clave` ya gastó sus `maximo` intentos dentro de la ventana."""
    clave = f"limite:{clave}"
    if cache.add(clave, 1, segundos):
        return False
    try:
        return cache.incr(clave) > maximo
    except ValueError:  # caducó entre medias
        cache.set(clave, 1, segundos)
        return False
