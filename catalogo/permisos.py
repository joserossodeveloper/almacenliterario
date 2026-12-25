"""Quién es del equipo, qué puede hacer y el registro de lo que hace."""
import functools

from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied

MODERADORES = "Moderadores"

# Los moderadores no borran nada para siempre: rechazar y ocultar se puede deshacer.
# Fuera a propósito: usuarios, permisos y anuncios.
PERMISOS = {
    "novela": "view add change", "grupo": "view add change", "lanzamiento": "view add change",
    "genero": "view add change", "etiqueta": "view add change", "persona": "view add change",
    "resena": "view change", "lista": "view change", "aviso": "view change",
    "traduccion": "view add change", "solicitudgrupo": "view",
    "relacion": "view add change delete", "miembro": "view add change delete",
}
PARA_EL_PANEL = [f"catalogo.change_{m}" for m in ("novela", "grupo", "lanzamiento", "aviso")]


def grupo_moderadores(**_):
    """El grupo de permisos, al día. Se llama tras cada migración y al nombrar a alguien."""
    grupo, _ = Group.objects.get_or_create(name=MODERADORES)
    codigos = [f"{accion}_{modelo}" for modelo, acciones in PERMISOS.items() for accion in acciones.split()]
    grupo.permissions.set(Permission.objects.filter(
        content_type__app_label="catalogo", codename__in=codigos))
    return grupo


def es_equipo(usuario):
    return usuario.is_active and usuario.is_staff and usuario.has_perms(PARA_EL_PANEL)


def equipo(vista):
    @functools.wraps(vista)
    @login_required
    def dentro(request, *args, **kwargs):
        if not es_equipo(request.user):
            raise PermissionDenied
        return vista(request, *args, **kwargs)
    return dentro


def solo_dueno(vista):
    @functools.wraps(vista)
    @login_required
    def dentro(request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied
        return vista(request, *args, **kwargs)
    return dentro


def apuntar(usuario, hizo, *objetos):
    """Apunta en el registro «usuario hizo objeto», junto a lo que se cambia en la trastienda."""
    LogEntry.objects.bulk_create([LogEntry(
        user=usuario, action_flag=CHANGE, change_message=hizo, object_repr=str(o or "")[:200],
        object_id=o and o.pk, content_type=o and ContentType.objects.get_for_model(o),
    ) for o in objetos or [None]])
