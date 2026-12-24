"""Modo privado: con CLAVE_PRIVADA en el .env, solo entra quien conoce la clave."""
from django.conf import settings
from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.http import url_has_allowed_host_and_scheme


def _sello():
    # Cambiar la clave en el .env deja fuera a quien entró con la anterior.
    return salted_hmac("modo-privado", settings.CLAVE_PRIVADA).hexdigest()


class ModoPrivado:
    def __init__(self, siguiente):
        self.siguiente = siguiente

    def __call__(self, request):
        if not settings.CLAVE_PRIVADA:
            return self.siguiente(request)
        r = self._responder(request)
        r["X-Robots-Tag"] = "noindex, nofollow"
        r["Referrer-Policy"] = "same-origin"  # que las webs enlazadas no descubran el sitio
        return r

    def _responder(self, request):
        if request.path == "/robots.txt":
            return HttpResponse("User-agent: *\nDisallow: /\n", content_type="text/plain")
        libre = request.path in ("/salud/", "/manifiesto.json")
        dentro = constant_time_compare(request.session.get("privado", ""), _sello())
        if request.path != "/acceso/":
            if libre or dentro:
                return self.siguiente(request)
            if request.method == "GET" and request.path != "/":
                from urllib.parse import urlencode
                return redirect(f"/acceso/?{urlencode({'a': request.get_full_path()})}")
            return redirect("/acceso/")
        return self.siguiente(request)


def acceso(request):
    from catalogo.servicios import supera_limite
    from catalogo.views import ip
    destino = request.GET.get("a", "/")
    if not url_has_allowed_host_and_scheme(destino, {request.get_host()}, request.is_secure()):
        destino = "/"
    if not settings.CLAVE_PRIVADA:
        return redirect("/")
    if request.method == "POST":
        if supera_limite(f"acceso:{ip(request)}", 15, 900):
            messages.error(request, "Demasiados intentos. Espera unos minutos.")
        elif constant_time_compare(request.POST.get("clave", "").strip(), settings.CLAVE_PRIVADA):
            request.session["privado"] = _sello()
            return redirect(destino)
        else:
            messages.error(request, "Esa no es la clave.")
    return render(request, "acceso.html", status=200)
