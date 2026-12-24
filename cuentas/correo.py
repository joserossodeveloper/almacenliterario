"""Confirmación del correo. Solo se exige si el sitio tiene un servidor de correo."""
import functools
import logging

from django.conf import settings
from django.contrib import messages
from django.core import signing
from django.core.mail import send_mail
from django.shortcuts import redirect
from django.urls import reverse

from .models import Usuario


def _firma(usuario):
    # El correo entra en la firma: si cambia, los enlaces anteriores dejan de valer.
    return signing.TimestampSigner(salt=f"correo:{usuario.email}")


def enviar_confirmacion(usuario):
    if not settings.VERIFICAR_CORREO or usuario.correo_verificado:
        return
    enlace = (f"{settings.ESQUEMA}://{settings.DOMINIO}"
              f"{reverse('confirmar_correo', args=[_firma(usuario).sign(str(usuario.pk))])}")
    try:
        send_mail(
            f"Confirma tu correo en {settings.NOMBRE_SITIO}",
            f"Hola, {usuario.username}:\n\nAbre este enlace para confirmar tu correo:\n{enlace}\n\n"
            "Vale durante 3 días. Si no creaste esta cuenta, ignora el mensaje.\n",
            None, [usuario.email])
    except OSError:  # un fallo del correo no debe impedir crear la cuenta
        logging.getLogger(__name__).exception("No se pudo enviar la confirmación")


def confirmar(ficha):
    usuario = Usuario.objects.filter(pk=ficha.split(":")[0]).first() if ficha[:1].isdigit() else None
    if not usuario:
        return None
    try:
        _firma(usuario).unsign(ficha, max_age=3 * 86400)
    except signing.BadSignature:
        return None
    Usuario.objects.filter(pk=usuario.pk).update(correo_verificado=True)
    return usuario


def falta_confirmar(usuario):
    return (settings.VERIFICAR_CORREO and usuario.is_authenticated
            and not usuario.correo_verificado and not usuario.publica_directo)


def con_correo(vista):
    """Para publicar algo hay que haber confirmado el correo."""
    @functools.wraps(vista)
    def dentro(request, *args, **kwargs):
        if falta_confirmar(request.user):
            messages.error(request, "Antes de publicar, confirma tu correo con el enlace que te enviamos.")
            return redirect("ajustes")
        return vista(request, *args, **kwargs)
    return dentro
