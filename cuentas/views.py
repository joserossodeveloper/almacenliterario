from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, PasswordResetView
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from catalogo.models import Novela
from catalogo.servicios import supera_limite
from catalogo.views import ip, paginar

from .forms import AjustesForm, BorrarCuentaForm, RegistroForm
from .models import Entrada, Usuario


class Entrar(LoginView):
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        form = self.get_form()
        if supera_limite(f"entrar:{ip(request)}", 20, 900):
            form.is_valid()
            form.errors.clear()
            form.add_error(None, "Demasiados intentos. Espera unos minutos.")
            return self.form_invalid(form)
        return super().post(request, *args, **kwargs)


class Recuperar(PasswordResetView):
    """El enlace del correo usa el dominio configurado, no el que diga la petición."""

    def form_valid(self, form):
        from django.conf import settings
        if not supera_limite(f"recuperar:{ip(self.request)}", 5, 3600):
            form.save(
                domain_override=settings.DOMINIO, use_https=settings.ESQUEMA == "https",
                email_template_name=self.email_template_name,
                subject_template_name=self.subject_template_name, request=self.request,
                extra_email_context={"site_name": settings.NOMBRE_SITIO},
            )
        return redirect(self.get_success_url())


def registro(request):
    if request.user.is_authenticated:
        return redirect("mi_estante")
    form = RegistroForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if supera_limite(f"registro:{ip(request)}", 5, 3600):
            form.add_error(None, "Demasiadas cuentas nuevas desde esta conexión. Prueba más tarde.")
        else:
            login(request, form.save())
            messages.success(request, "Cuenta creada. Busca una novela y ponla en tu estante.")
            return redirect("explorar")
    return render(request, "registration/registro.html", {"form": form})


ORDENES = {
    "actualizado": ("Tocadas hace poco", ["-actualizado"]),
    "novedades": ("Con capítulos nuevos", ["-novela__ultima_fecha"]),
    "titulo": ("Título", ["novela__titulo"]),
    "nota": ("Mi nota", ["-nota", "novela__titulo"]),
}


def _estante(request, dueno, plantilla, visibles_para):
    entradas = dueno.entradas.filter(
        novela__in=Novela.objects.visibles(visibles_para)
    ).select_related("novela")
    cuenta = dict(entradas.order_by().values_list("estado").annotate(Count("id")))
    estado = request.GET.get("estado", "leyendo")
    if estado not in Entrada.Estado.values:
        estado = "todo"
    orden = request.GET.get("orden") if request.GET.get("orden") in ORDENES else "actualizado"
    if estado != "todo":
        entradas = entradas.filter(estado=estado)
    return render(request, plantilla, {
        "dueno": dueno, "pagina": paginar(request, entradas.order_by(*ORDENES[orden][1]), 40),
        "estado": estado, "orden": orden, "ordenes": [(k, v[0]) for k, v in ORDENES.items()],
        "pestanas": [(k, n, cuenta.get(k, 0)) for k, n in Entrada.Estado.choices]
        + [("todo", "Todo", sum(cuenta.values()))],
        "listas": dueno.listas.filter(**({} if dueno == request.user else {"publica": True})),
        "resenas": dueno.resenas.filter(
            oculta=False, novela__in=Novela.objects.visibles(visibles_para)
        ).select_related("novela")[:10],
    })


@login_required
def mi_estante(request):
    return _estante(request, request.user, "cuentas/estante.html", request.user)


def perfil(request, username):
    dueno = get_object_or_404(Usuario, username=username, is_active=True)
    return _estante(request, dueno, "cuentas/perfil.html", request.user)


@login_required
def ajustes(request):
    form = AjustesForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Ajustes guardados.")
        return redirect("ajustes")
    return render(request, "cuentas/ajustes.html", {"form": form})


@login_required
def borrar_cuenta(request):
    if request.user.is_superuser:
        raise Http404  # evita quedarse sin administrador por accidente
    form = BorrarCuentaForm(request.POST or None, usuario=request.user)
    if request.method == "POST" and form.is_valid():
        from catalogo.servicios import recalcular_lectores
        usuario = request.user
        novelas = list(usuario.entradas.values_list("novela_id", flat=True))
        logout(request)
        usuario.delete()
        for pk in novelas:
            recalcular_lectores(pk)
        messages.success(request, "Tu cuenta y todo tu estante se han borrado.")
        return redirect("inicio")
    return render(request, "catalogo/formulario.html", {
        "form": form, "titulo": "Borrar mi cuenta", "boton": "Borrar para siempre",
        "volver_a": "/cuenta/ajustes/", "peligro": True,
        "texto": "Se borran tu estante, tus notas, tus reseñas y tus listas. No se puede deshacer."})
