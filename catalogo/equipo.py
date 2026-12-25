"""La página del equipo: quién modera, en quién se confía y qué ha hecho cada cual."""
from datetime import timedelta
from itertools import groupby

from django.contrib import messages
from django.contrib.admin.models import ADDITION, DELETION, LogEntry
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from cuentas.models import Usuario

from .models import Grupo, Lanzamiento, Novela
from .permisos import apuntar, equipo, es_equipo, grupo_moderadores, solo_dueno
from .servicios import historial_envios, notificar
from .views import paginar


def _hizo(entrada):
    """Lo del panel ya viene escrito; lo de la trastienda se deduce del tipo de cambio."""
    if entrada.change_message and not entrada.change_message.startswith("["):
        return entrada.change_message
    return {ADDITION: "añadió", DELETION: "borró"}.get(entrada.action_flag, "modificó")


def _registro(entradas):
    """Junta lo que alguien hizo de una vez: «publicó 40 capítulos» y no cuarenta líneas."""
    for e in entradas:
        e.hizo = _hizo(e)
        ct = e.content_type
        e.enlace = (reverse(f"admin:{ct.app_label}_{ct.model}_change", args=[e.object_id])
                    if ct and ct.app_label == "catalogo" and e.object_id and e.action_flag != DELETION else "")
    for (quien, hizo, _, cuando), varias in groupby(entradas, lambda e: (
            e.user, e.hizo, e.content_type_id, e.action_time.replace(second=0, microsecond=0))):
        cosas = list(varias)
        modelo = cosas[0].content_type and cosas[0].content_type.model_class()
        yield {"quien": quien, "hizo": hizo, "cuando": cuando, "cosas": cosas,
               "que": modelo._meta.verbose_name_plural if modelo else ""}


@equipo
def pagina(request):
    hace_un_mes = timezone.now() - timedelta(days=30)
    registro = LogEntry.objects.select_related("user", "content_type").order_by("-action_time", "-pk")
    if not request.user.is_superuser:
        registro = registro.exclude(content_type__app_label__in=["anuncios", "auth"])
    de = request.GET.get("de", "")
    if de:
        registro = registro.filter(user__username=de)
    hojas = paginar(request, registro, 100)
    datos = {
        "miembros": Usuario.objects.filter(is_staff=True, is_active=True).annotate(
            hechas=Count("logentry", filter=Q(logentry__action_time__gte=hace_un_mes))
        ).order_by("-is_superuser", "username"),
        "bloqueados": Usuario.objects.filter(is_active=False).order_by("username")[:100],
        "pagina": hojas, "registro": _registro(hojas.object_list), "de": de, "sin_anuncios": True,
    }
    if request.user.is_superuser:
        datos["de_confianza"] = Usuario.objects.filter(
            confiable=True, is_staff=False, is_active=True).order_by("username")
        datos["candidatos"] = _candidatos()
    return render(request, "catalogo/equipo.html", datos)


def _candidatos():
    """Lectores que ya han demostrado que envían bien: con confianza, dejan de dar trabajo."""
    buenos = {pk: h for pk, h in historial_envios().items()
              if h["publicados"] >= 10 and h["rechazados"] * 20 <= h["publicados"]}
    # Quien lleva un grupo ya publica solo lo de su web, que es lo que se ha comprobado.
    gente = Usuario.objects.filter(
        pk__in=buenos, is_active=True, is_staff=False, confiable=False, membresias=None)
    for u in gente:
        u.envios = buenos[u.pk]
    return sorted(gente, key=lambda u: -u.envios["publicados"])[:10]


@solo_dueno
@require_POST
def nombrar(request):
    nombre = request.POST.get("usuario", "").strip()
    papel = request.POST.get("papel")
    u = Usuario.objects.filter(username__iexact=nombre, is_active=True).first() if nombre else None
    if not u:
        messages.error(request, "No hay ninguna cuenta activa con ese nombre. Tiene que registrarse antes.")
    elif u.is_superuser or papel == "confianza" and u.is_staff:
        messages.info(request, f"{u.username} ya es del equipo.")
    elif papel == "moderador":
        u.is_staff = True
        u.save(update_fields=["is_staff"])
        u.groups.add(grupo_moderadores())
        apuntar(request.user, "nombró moderador a", u)
        notificar(u, f"equipo:{timezone.now():%Y%m%d%H%M%S}",
                  "Ya eres del equipo. Aquí tienes cómo revisar lo que llega.", reverse("equipo"))
        messages.success(request, f"{u.username} ya puede entrar en el panel y revisar.")
    elif papel == "confianza":
        u.confiable = True
        u.save(update_fields=["confiable"])
        apuntar(request.user, "dio confianza a", u)
        messages.success(request, f"Lo que envíe {u.username} se publicará sin revisión.")
    return redirect("equipo")


@solo_dueno
@require_POST
def quitar(request, pk):
    u = get_object_or_404(Usuario, pk=pk, is_superuser=False)
    if request.POST.get("papel") == "confianza":
        u.confiable = False
        u.save(update_fields=["confiable"])
        apuntar(request.user, "quitó la confianza a", u)
        messages.success(request, f"Volverás a revisar lo que envíe {u.username}.")
    else:
        u.is_staff = u.confiable = False
        u.save(update_fields=["is_staff", "confiable"])
        u.groups.remove(grupo_moderadores())
        apuntar(request.user, "quitó del equipo a", u)
        messages.success(request, f"{u.username} ya no es del equipo.")
    return redirect("equipo")


@equipo
@require_POST
def bloquear(request, pk):
    """Cierra (o reabre) la cuenta de alguien que molesta. Al equipo solo lo toca el dueño."""
    u = get_object_or_404(Usuario, pk=pk, is_staff=False, is_superuser=False)
    if request.POST.get("accion") == "desbloquear":
        u.is_active = True
        u.save(update_fields=["is_active"])
        apuntar(request.user, "desbloqueó a", u)
        messages.success(request, f"{u.username} puede volver a entrar.")
        return redirect("equipo")
    with transaction.atomic():
        u.is_active = False
        u.save(update_fields=["is_active"])
        pendientes = 0
        for modelo in (Lanzamiento, Novela, Grupo):
            for obj in modelo.objects.filter(enviado_por=u, revision="pendiente"):
                obj.revision = "rechazado"
                obj.save()
                pendientes += 1
        if request.POST.get("resenas"):
            for r in u.resenas.filter(oculta=False):
                r.oculta = True
                r.save()
        apuntar(request.user, "bloqueó a", u)
    messages.success(request, f"{u.username} ya no puede entrar. Envíos pendientes rechazados: {pendientes}.")
    return redirect("equipo")


def puede_bloquear(quien, a_quien):
    return quien.is_authenticated and es_equipo(quien) and not a_quien.is_staff and not a_quien.is_superuser
