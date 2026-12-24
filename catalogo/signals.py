from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver

from cuentas.models import Entrada

from . import servicios
from .models import Lanzamiento, Novela


@receiver([post_save, post_delete], sender=Lanzamiento)
def _lanzamiento(instance, **kw):
    servicios.recalcular_lanzamientos(instance.novela_id)


@receiver([post_save, post_delete], sender=Entrada)
def _entrada(instance, **kw):
    servicios.recalcular_lectores(instance.novela_id)


@receiver(post_save, sender=Novela)
def _novela(instance, raw=False, **kw):
    if not raw:
        servicios.reindexar(instance)


@receiver(m2m_changed, sender=Novela.autores.through)
def _autores(instance, action, reverse, **kw):
    if action.startswith("post_") and not reverse:
        servicios.reindexar(instance)
