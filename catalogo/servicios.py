"""Contadores, popularidad y recomendaciones."""
from collections import Counter
from datetime import timedelta
from urllib.parse import urlsplit, urlunsplit

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, Exists, F, IntegerField, Max, Min, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone

from cuentas.models import Entrada, Notificacion, Seguimiento

from .models import (
    BusquedaFallida, ClicDia, Genero, Grupo, Lanzamiento, Miembro, Moderado, Novela, Peticion,
    SolicitudGrupo, Traduccion,
    Visita, anfitrion, normalizar,
)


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
    if _primera_vez_hoy(request, "vistas", novela.pk):
        _sumar_uno(Visita, novela=novela)


def contar_clic(request, lan):
    """Un lector mandado a la web del grupo: uno por navegador, capítulo y día."""
    if _primera_vez_hoy(request, "clics", lan.pk):
        Lanzamiento.objects.filter(pk=lan.pk).update(clics=F("clics") + 1)
        if lan.grupo_id:
            _sumar_uno(ClicDia, grupo_id=lan.grupo_id, novela_id=lan.novela_id)


def _primera_vez_hoy(request, que, pk):
    if es_robot(request):
        return False
    hoy = timezone.localdate().isoformat()
    vistas = request.session.get(que, {})
    if vistas.get("dia") != hoy:
        vistas = {"dia": hoy, "ids": []}
    if pk in vistas["ids"] or len(vistas["ids"]) >= 500:
        return False
    vistas["ids"].append(pk)
    request.session[que] = vistas
    return True


def _sumar_uno(modelo, **cual):
    cual["dia"] = timezone.localdate()
    if not modelo.objects.filter(**cual).update(total=F("total") + 1):
        try:
            with transaction.atomic():
                modelo.objects.create(**cual, total=1)
        except IntegrityError:
            modelo.objects.filter(**cual).update(total=F("total") + 1)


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


def parecidas(novela, usuario, cuantas=6, sin=()):
    """Las que comparten más géneros y etiquetas; una etiqueta en común vale el doble."""
    generos = list(novela.generos.values_list("pk", flat=True))
    etiquetas = list(novela.etiquetas.values_list("pk", flat=True))
    if not generos and not etiquetas:
        return Novela.objects.none()
    return (
        Novela.objects.visibles(usuario).exclude(pk__in=[novela.pk, *(n.pk for n in sin)])
        .annotate(afinidad=Count("generos", filter=Q(generos__in=generos), distinct=True)
                  + 2 * Count("etiquetas", filter=Q(etiquetas__in=etiquetas), distinct=True))
        .filter(afinidad__gt=0).order_by("-afinidad", "-lectores", "titulo")[:cuantas]
    )


def tambien_leen(novela, usuario, cuantas=6):
    """Lo que tienen en su estante quienes tienen esta. Desde 3 lectores en común."""
    lectores = Entrada.objects.filter(novela=novela).exclude(estado="dejada").order_by(
        "-actualizado").values_list("usuario", flat=True)[:500]
    comunes = Entrada.objects.filter(usuario__in=list(lectores)).exclude(
        estado="dejada").exclude(novela=novela)
    return Novela.objects.visibles(usuario).filter(entradas__in=comunes).annotate(
        comunes=Count("entradas")).filter(comunes__gte=3).order_by(
        "-comunes", "-nota_media", "titulo")[:cuantas]


def para_ti(usuario, cuantas=24):
    """(novelas, géneros que más pesan) según el estante: lo que gustó suma, lo abandonado resta."""
    pesos = {}
    for pk, estado, nota in usuario.entradas.values_list("novela", "estado", "nota"):
        pesos[pk] = {5: 3, 4: 2, 3: 1, 2: -1, 1: -2}[nota] if nota else {
            "terminada": 2, "leyendo": 1, "pendiente": 1, "dejada": -1}.get(estado, 0)

    def sumar(modelo, campo):
        suma = Counter()
        for n, x in modelo.objects.filter(novela__in=pesos).values_list("novela", campo):
            suma[x] += pesos[n]
        return {k: v for k, v in suma.most_common(12) if v > 0}

    generos, etiquetas = (sumar(Novela.generos.through, "genero"), sumar(Novela.etiquetas.through, "etiqueta"))
    if not generos and not etiquetas:
        return [], []
    base = sin_lo_oculto(Novela.objects.visibles(usuario), usuario).exclude(pk__in=pesos)
    puntos = Counter()
    # Los gustos cuentan en proporción, para que un género muy común no lo decida todo.
    for modelo, campo, gustos, valor in ((Novela.generos.through, "genero", generos, 1),
                                         (Novela.etiquetas.through, "etiqueta", etiquetas, 1.5)):
        maximo = max(gustos.values(), default=1)
        for n, x in modelo.objects.filter(**{f"{campo}__in": gustos}).values_list("novela", campo):
            puntos[n] += valor * gustos[x] / maximo
    candidatas = {n.pk: n for n in base.filter(pk__in=[k for k, _ in puntos.most_common(cuantas * 8)])
                  .prefetch_related("generos")}
    orden = sorted(candidatas.values(), key=lambda n: (
        -puntos[n.pk] - (n.nota_media - 3) * min(n.notas, 10) / 10, -n.lectores, n.titulo))
    nombres = Genero.objects.in_bulk(generos)
    return orden[:cuantas], [nombres[k].nombre.lower() for k in list(generos)[:3]]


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


def recien_publicado(*lanzamientos, anunciar=True):
    """Capítulos de una misma novela que acaban de salir: peticiones cumplidas y aviso en Discord."""
    from .discord import encolar
    if lanzamientos and lanzamientos[0].novela.revision == "publicado":
        for lan in {x.grupo_id: x for x in lanzamientos}.values():
            _cumplir_peticiones(lan)
        if anunciar:
            encolar(*lanzamientos)


def _cumplir_peticiones(lan):
    """Salió algo que los lectores pedían: se les avisa y deja de pedirse."""
    if lan.grupo_id:
        vuelve = ["prevista", "dejada"] if lan.en_novedades else ["prevista"]
        Traduccion.objects.filter(grupo=lan.grupo_id, novela=lan.novela_id, estado__in=vuelve).update(
            estado="activa", actualizado=timezone.now())
    pendientes = Peticion.objects.filter(novela=lan.novela_id, cumplida=None)
    quienes = list(pendientes.values_list("usuario", flat=True))
    if quienes:
        pendientes.update(cumplida=timezone.now())
        recalcular_pedidos(lan.novela_id)
        _contar_a(quienes, lan.novela, f"cumplida:{lan.novela_id}:{lan.pk}",
                  f"Ya se traduce «{lan.novela}», que pedías: "
                  + (f"{lan.grupo} publicó {lan.codigo}." if lan.grupo else f"salió {lan.codigo}."))


def reabrir_peticiones(novela_id):
    """Se retiró lo único que había (un enlace falso, un error): los votos vuelven a contar."""
    cumplidas = Peticion.objects.filter(novela=novela_id, cumplida__isnull=False)
    if cumplidas.exists() and not Lanzamiento.objects.filter(novela=novela_id, revision="publicado").exists():
        cumplidas.update(cumplida=None)
        recalcular_pedidos(novela_id)


def _contar_a(usuarios, novela, clave, texto):
    Notificacion.objects.bulk_create([
        Notificacion(usuario_id=u, clave=clave, texto=texto[:500], url=novela.get_absolute_url())
        for u in usuarios], ignore_conflicts=True)


def recalcular_pedidos(novela_id):
    Novela.objects.filter(pk=novela_id).update(
        pedidos=Peticion.objects.filter(novela=novela_id, cumplida=None).count())


def avisar_prevista(traduccion):
    """Un grupo dice que la va a traducir. Se cuenta una sola vez, aunque lo quite y lo ponga."""
    n = traduccion.novela
    _contar_a(n.peticiones.filter(cumplida=None).values_list("usuario", flat=True), n,
              f"prevista:{traduccion.grupo_id}:{n.pk}",
              f"{traduccion.grupo} va a traducir «{n}», que pedías.")


def avisar_autores(novela):
    if novela.revision != "publicado" or not novela.publicada_en:
        return
    for autor in novela.autores.all():
        _notificar(Seguimiento.objects.filter(persona=autor, creado__lt=novela.publicada_en), novela,
                   f"autor:{autor.pk}:{novela.pk}", f"Nueva novela de {autor}: «{novela}».")


def avisar_envio(obj, que, url):
    """Cuenta al lector qué pasó con lo que envió, cuando deja de estar pendiente."""
    quien = obj.enviado_por
    if not quien or obj.revision_anterior != "pendiente" or obj.revision == "pendiente":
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


# ---------- grupos con cuenta ----------

def notificar(usuario, clave, texto, url):
    Notificacion.objects.get_or_create(
        usuario=usuario, clave=clave, defaults={"texto": texto[:500], "url": url})


def capitulos_para_equipo():
    """Pendientes que tiene que mirar el equipo. Los de un grupo con cuenta los revisa antes el
    grupo: aquí solo llegan si pasan tres días, o si los envió él mismo hacia otra web."""
    con_cuenta = Miembro.objects.filter(grupo=OuterRef("grupo"), responsable=True)
    propio = Miembro.objects.filter(grupo=OuterRef("grupo"), usuario=OuterRef("enviado_por"))
    return Lanzamiento.objects.filter(revision="pendiente").filter(
        Q(creado__lt=timezone.now() - timedelta(days=3)) | ~Exists(con_cuenta) | Exists(propio))


def historial_envios(ids=None):
    """Cuántos envíos de cada lector se publicaron y cuántos se rechazaron."""
    cuenta = {}
    for modelo in (Novela, Grupo, Lanzamiento):
        qs = modelo.objects.exclude(enviado_por=None).exclude(revision="pendiente")
        if ids is not None:
            qs = qs.filter(enviado_por__in=ids)
        if modelo is Lanzamiento:
            qs = qs.exclude(retirado_grupo=True)  # lo quitó su grupo: no es un fallo de quien lo envió
        for quien, revision, n in qs.order_by().values_list("enviado_por", "revision").annotate(Count("pk")):
            cuenta.setdefault(quien, {"publicados": 0, "rechazados": 0})[revision + "s"] += n
    return cuenta


def enlaces_caidos():
    """Los que tiene que mirar el equipo. Un grupo con cuenta ve antes los suyos: si un mes después
    siguen caídos (tercer fallo), llegan también aquí."""
    con_cuenta = Miembro.objects.filter(grupo=OuterRef("grupo"), responsable=True)
    return Lanzamiento.objects.filter(revision="publicado", fallos__gte=2).filter(
        Q(fallos__gte=3) | ~Exists(con_cuenta))


def resolver_solicitud(solicitud, aceptar):
    """Da (o niega) a alguien la cuenta de su grupo."""
    grupo, Estado = solicitud.grupo, SolicitudGrupo.Estado
    solicitud.estado = Estado.ACEPTADA if aceptar else Estado.RECHAZADA
    solicitud.save(update_fields=["estado"])
    if not aceptar:
        return notificar(
            solicitud.usuario, f"solicitud:{solicitud.pk}",
            f"No hemos podido comprobar que lleves {grupo}. Puedes volver a pedirlo con más datos.",
            grupo.get_absolute_url() if grupo.revision == "publicado" else reverse("grupos"))
    if grupo.revision == "pendiente":
        grupo.revision = "publicado"
        grupo.save()
    Miembro.objects.update_or_create(
        grupo=grupo, usuario=solicitud.usuario, defaults={"responsable": True})
    notificar(solicitud.usuario, f"solicitud:{solicitud.pk}",
              f"Ya puedes llevar la página de {grupo}.", reverse("gestionar", args=[grupo.slug]))


def cambiar_dominio(url, vieja, nueva):
    """La misma página en el dominio nuevo, si estaba en el viejo. Si no, igual."""
    if anfitrion(url) != anfitrion(vieja):
        return url
    n = urlsplit(nueva)
    return urlunsplit(urlsplit(url)._replace(scheme=n.scheme, netloc=n.netloc))


@transaction.atomic
def resolver_web(grupo, aceptar):
    """Aprueba el cambio de web y, si lo pidieron, muda los enlaces. Devuelve cuántos."""
    vieja, nueva, mudados = grupo.web, grupo.web_nueva, []
    if aceptar:
        if grupo.web_mudar and vieja:
            for lan in grupo.lanzamientos.only("pk", "url"):
                url = cambiar_dominio(lan.url, vieja, nueva)
                if url != lan.url and len(url) <= 500:
                    lan.url, lan.fallos, lan.comprobado = url, 0, None
                    mudados.append(lan)
            Lanzamiento.objects.bulk_update(mudados, ["url", "fallos", "comprobado"], batch_size=500)
        if grupo.feed:
            grupo.feed = cambiar_dominio(grupo.feed, vieja, nueva)
        grupo.web = nueva
    grupo.web_nueva, grupo.web_mudar = "", False
    grupo.save()
    for m in grupo.miembros.filter(responsable=True).select_related("usuario"):
        notificar(m.usuario, f"web:{grupo.pk}:{timezone.now():%Y%m%d%H%M%S}",
                  f"{grupo}: tu web ahora es {nueva}." if aceptar
                  else f"{grupo}: no hemos aceptado el cambio de web a {nueva}.",
                  reverse("gestionar", args=[grupo.slug]))
    return len(mudados)


def poner_estado(traduccion, antes):
    """Guarda cómo va la traducción y mantiene al día el «completa» de la ficha."""
    traduccion.save()
    if (traduccion.estado == "completa") != (antes == "completa"):
        completa = Traduccion.objects.filter(novela=traduccion.novela_id, estado="completa").exists()
        Novela.objects.filter(pk=traduccion.novela_id).update(traduccion_completa=completa)


def estrenar(novela):
    """Una novela recién aprobada: sus capítulos ya enviados entran hoy en Novedades."""
    Lanzamiento.objects.filter(
        novela=novela, revision="publicado", en_novedades=True, fecha__lt=timezone.now(),
    ).update(fecha=timezone.now())
    recalcular_lanzamientos(novela.pk)
    uno_por_grupo = {lan.grupo_id: lan for lan in Lanzamiento.objects.filter(
        novela=novela, revision="publicado").select_related("novela", "grupo")}
    for lan in uno_por_grupo.values():
        avisar_grupo(lan)
    recien_publicado(*Lanzamiento.objects.filter(
        novela=novela, revision="publicado").select_related("novela", "grupo").order_by("capitulo"))
