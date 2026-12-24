from django.conf import settings
from django.db.models import Count, F, Q

from .models import Aviso, Grupo, Novela, SolicitudGrupo
from .servicios import capitulos_para_equipo


def sitio(request):
    datos = {
        "NOMBRE_SITIO": settings.NOMBRE_SITIO,
        "RAIZ": f"{settings.ESQUEMA}://{settings.DOMINIO}",
        "CORREO_CONTACTO": settings.CORREO_CONTACTO,
    }
    usuario = getattr(request, "user", None)
    if usuario and usuario.is_authenticated:
        datos["con_novedades"] = usuario.entradas.filter(
            estado="leyendo", novela__ultimo_capitulo__gte=F("capitulo") + 1
        ).count()
        datos["sin_leer"] = usuario.notificaciones.filter(leida=False).count()
        datos["mis_grupos"] = Grupo.objects.filter(
            revision="publicado", miembros__usuario=usuario).annotate(por_confirmar=Count(
                "lanzamientos", filter=Q(lanzamientos__revision="pendiente"), distinct=True))
        if usuario.is_staff:
            datos["por_revisar"] = (
                sum(m.objects.filter(revision="pendiente").count() for m in (Novela, Grupo))
                + capitulos_para_equipo().count() + Aviso.objects.filter(resuelto=False).count()
                + SolicitudGrupo.objects.filter(estado="pendiente").exclude(grupo__revision="rechazado").count()
                + Grupo.objects.exclude(web_nueva="").count())
    return datos
