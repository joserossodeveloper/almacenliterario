from django.conf import settings
from django.db.models import F

from .models import Aviso, Grupo, Lanzamiento, Novela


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
        if usuario.is_staff:
            datos["por_revisar"] = sum(
                m.objects.filter(revision="pendiente").count() for m in (Novela, Grupo, Lanzamiento)
            ) + Aviso.objects.filter(resuelto=False).count()
    return datos
