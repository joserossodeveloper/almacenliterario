"""Contadores, popularidad y recomendaciones."""
from datetime import timedelta

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, F, IntegerField, Max, Min, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from cuentas.models import Entrada, Notificacion, Seguimiento

from .models import BusquedaFallida, Lanzamiento, Moderado, Novela, Visita, normalizar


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


def es_robot(request):
    agente = request.META.get("HTTP_USER_AGENT", "").lower()
    return not agente or any(r in agente for r in ("bot", "crawl", "spider", "slurp", "preview"))


def contar_visita(request, novela):
    """Una visita por navegador, novela y día. Ignora a los robots que se identifican."""
    if es_robot(request):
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


def sin_lo_oculto(novelas, usuario):
    """Quita de un listado de novelas lo que el lector decidió no ver."""
    if not usuario.is_authenticated:
        return novelas
    return novelas.exclude(origen__in=usuario.ocultar_origenes).exclude(
        pk__in=usuario.ocultar_novelas.values("pk")
    ).exclude(pk__in=Novela.generos.through.objects.filter(
        genero__in=usuario.ocultar_generos.values("pk")).values("novela"))


def hay_filtros(usuario):
    return usuario.is_authenticated and bool(
        usuario.ocultar_leidos or usuario.ocultar_origenes or usuario.ocultar_generos.exists()
        or usuario.ocultar_grupos.exists() or usuario.ocultar_novelas.exists())


def _notificar(seguidores, novela, clave, texto):
    if novela.adulta:
        seguidores = seguidores.filter(usuario__ver_adulto=True)
    Notificacion.objects.bulk_create([
        Notificacion(usuario_id=u, clave=clave, texto=texto[:500], url=novela.get_absolute_url())
        for u in seguidores.values_list("usuario", flat=True)], ignore_conflicts=True)


def avisar_grupo(lan):
    """Avisa a quien sigue al grupo cuando este empieza una novela nueva."""
    if not lan.grupo_id or lan.novela.revision != "publicado":
        return
    primero = Lanzamiento.objects.filter(
        novela=lan.novela_id, grupo=lan.grupo_id, revision="publicado").aggregate(m=Min("creado"))["m"]
    if primero:
        _notificar(Seguimiento.objects.filter(grupo=lan.grupo_id, creado__lt=primero), lan.novela,
                   f"grupo:{lan.grupo_id}:{lan.novela_id}",
                   f"{lan.grupo} empezó a traducir «{lan.novela}».")


def avisar_autores(novela):
    if novela.revision != "publicado" or not novela.publicada_en:
        return
    for autor in novela.autores.all():
        _notificar(Seguimiento.objects.filter(persona=autor, creado__lt=novela.publicada_en), novela,
                   f"autor:{autor.pk}:{novela.pk}", f"Nueva novela de {autor}: «{novela}».")


def avisar_envio(obj, que, url):
    """Cuenta al lector qué pasó con lo que envió."""
    quien = obj.enviado_por
    if not quien or quien.publica_directo or obj.revision == "pendiente":
        return
    fin = "ya está publicado" if obj.revision == "publicado" else "no se ha aceptado"
    Notificacion.objects.get_or_create(
        usuario=quien, clave=f"envio:{obj._meta.model_name}:{obj.pk}:{obj.revision}",
        defaults={"texto": f"Tu envío «{que}» {fin}."[:500], "url": url})


def anotar_busqueda(request, texto):
    """Recuerda una búsqueda sin resultados (una vez por visitante)."""
    texto = normalizar(texto)[:100]
    if len(texto) < 3 or es_robot(request) or "@" in texto:
        return
    hechas = request.session.get("buscadas", [])
    if texto in hechas or len(hechas) >= 20:
        return
    request.session["buscadas"] = [*hechas, texto]
    fila, nueva = BusquedaFallida.objects.get_or_create(texto=texto)
    if not nueva:
        BusquedaFallida.objects.filter(pk=fila.pk).update(veces=F("veces") + 1, ultima=timezone.now())
