from django.contrib.auth.backends import ModelBackend
from django.db.models import Q

from .models import Usuario


class UsuarioOCorreo(ModelBackend):
    """Entra con el usuario o el correo, sin importar las mayúsculas (los móviles las ponen solos)."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or password is None:
            return None
        candidatos = list(Usuario.objects.filter(
            Q(username__iexact=username) | Q(email__iexact=username))[:5])
        candidatos.sort(key=lambda u: u.username != username)  # el usuario exacto, primero
        for u in candidatos:
            if u.check_password(password) and self.user_can_authenticate(u):
                return u
        if not candidatos:
            Usuario().set_password(password)  # tarda lo mismo: no delata qué cuentas existen
        return None
