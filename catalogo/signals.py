from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver
from django.urls import reverse

from cuentas.models import Entrada

from . import servicios
from .models import Grupo, Lanzamiento, Novela, Peticion


@receiver([post_save, post_delete], sender=Lanzamiento)
def _lanzamiento(instance, **kw):
    servicios.recalcular_lanzamientos(instance.novela_id)
    if instance.revision != "publicado" or "created" not in kw:  # retirado o borrado
        servicios.reabrir_peticiones(instance.novela_id)


@receiver(post_save, sender=Lanzamiento)
def _avisar_lanzamiento(instance, raw=False, **kw):
    if raw:
        return
    if instance.revision == "publicado":
        servicios.avisar_grupo(instance)
        if instance.revision_anterior != "publicado":
            # Lo que se recupera tras un rechazo no es una novedad que anunciar otra vez.
            servicios.recien_publicado(instance, anunciar=instance.revision_anterior != "rechazado")
    servicios.avisar_envio(instance, str(instance), instance.get_absolute_url())


@receiver([post_save, post_delete], sender=Entrada)
def _entrada(instance, **kw):
    servicios.recalcular_lectores(instance.novela_id)


@receiver([post_save, post_delete], sender=Peticion)
def _peticion(instance, **kw):
    servicios.recalcular_pedidos(instance.novela_id)


@receiver(post_save, sender=Novela)
def _novela(instance, raw=False, **kw):
    if raw:
        return
    if instance.revision == "publicado" and instance.revision_anterior == "pendiente":
        servicios.estrenar(instance)
    servicios.reindexar(instance)
    servicios.avisar_autores(instance)
    servicios.avisar_envio(instance, instance.titulo, instance.get_absolute_url())


@receiver(post_save, sender=Grupo)
def _grupo(instance, raw=False, **kw):
    if not raw:
        if instance.revision == "rechazado":
            instance.solicitudes.filter(estado="pendiente").update(estado="rechazada")
        url = instance.get_absolute_url() if instance.revision == "publicado" else reverse("grupos")
        servicios.avisar_envio(instance, instance.nombre, url)


@receiver(m2m_changed, sender=Novela.autores.through)
def _autores(instance, action, reverse, **kw):
    if action.startswith("post_") and not reverse:
        servicios.reindexar(instance)
        servicios.avisar_autores(instance)
