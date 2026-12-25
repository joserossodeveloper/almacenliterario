import csv
from collections import Counter

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, PasswordResetView
from django.db.models import Count, F, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from catalogo.models import Genero, Novela
from catalogo import importar as lector
from catalogo.equipo import puede_bloquear
from catalogo.servicios import anotar_busqueda, buscar, para_ti as sugeridas, recalcular_lectores, supera_limite
from catalogo.views import ip, paginar, volver

from .correo import confirmar, enviar_confirmacion, falta_confirmar
from .forms import AjustesForm, ApuntesForm, BorrarCuentaForm, EntrarForm, FiltrosForm, RegistroForm
from .models import Entrada, Historial, Usuario


class Entrar(LoginView):
    authentication_form = EntrarForm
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
            usuario = form.save()
            login(request, usuario)
            enviar_confirmacion(usuario)
            messages.success(request, "Cuenta creada. Busca una novela y ponla en tu estante.")
            return redirect("explorar")
    return render(request, "registration/registro.html", {"form": form})


ORDENES = {
    "actualizado": ("Tocadas hace poco", ["-actualizado"]),
    "novedades": ("Capítulo más reciente", [F("novela__ultima_fecha").desc(nulls_last=True)]),
    "faltan": ("Más por leer", [F("faltan").desc(nulls_last=True), "novela__titulo"]),
    "titulo": ("Título", ["novela__titulo"]),
    "nota": ("Mi nota", [F("nota").desc(nulls_last=True), "novela__titulo"]),
}


def _buscar_en_estante(request, entradas):
    q, genero = request.GET.get("q", "").strip(), request.GET.get("genero", "")
    etiqueta = request.GET.get("etiqueta", "").strip()
    propias = sorted({e for x in request.user.entradas.exclude(etiquetas="") for e in x.lista_etiquetas},
                     key=str.lower)
    if q:
        entradas = entradas.filter(
            Q(novela__in=buscar(Novela.objects.all(), q)) | Q(apuntes__icontains=q))
    if genero:
        entradas = entradas.filter(novela__generos__slug=genero)
    if etiqueta:
        # Coincidencia exacta: «té» no debe traer «té verde».
        entradas = entradas.filter(pk__in=[
            e.pk for e in request.user.entradas.filter(etiquetas__icontains=etiqueta)
            if etiqueta in e.lista_etiquetas])
    return entradas, {
        "q": q, "genero": genero, "etiqueta": etiqueta, "mis_etiquetas": propias,
        "generos": Genero.objects.filter(novelas__entradas__usuario=request.user).distinct(),
        "buscando": bool(q or genero or etiqueta), "estados": Entrada.Estado.choices,
    }


def _estante(request, dueno, plantilla, visibles_para, **mas):
    entradas = dueno.entradas.filter(
        novela__in=Novela.objects.visibles(visibles_para)
    ).select_related("novela").annotate(faltan=F("novela__ultimo_capitulo") - F("capitulo"))
    extra = {}
    if dueno == request.user:
        entradas, extra = _buscar_en_estante(request, entradas)
    cuenta = dict(entradas.order_by().values_list("estado").annotate(Count("id")))
    estado = request.GET.get("estado", "leyendo")
    if estado not in Entrada.Estado.values:
        estado = "todo"
    orden = request.GET.get("orden") if request.GET.get("orden") in ORDENES else "actualizado"
    if estado != "todo":
        entradas = entradas.filter(estado=estado)
    return render(request, plantilla, {
        **extra, **mas, "dueno": dueno, "pagina": paginar(request, entradas.order_by(*ORDENES[orden][1]), 40),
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
    return _estante(request, dueno, "cuentas/perfil.html", request.user,
                    puede_bloquear=puede_bloquear(request.user, dueno))


@login_required
def ajustes(request):
    correo = request.user.email
    form = AjustesForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["email"] != correo.lower():
            form.instance.correo_verificado = False
        usuario = form.save()
        if usuario.email != correo:
            enviar_confirmacion(usuario)
        messages.success(request, "Ajustes guardados.")
        return redirect("ajustes")
    return render(request, "cuentas/ajustes.html", {
        "form": form, "falta_confirmar": falta_confirmar(request.user)})


@login_required
def borrar_cuenta(request):
    if request.user.is_superuser:
        raise Http404  # evita quedarse sin administrador por accidente
    if request.user.is_staff:  # con la cuenta se iría también lo apuntado en el registro
        messages.info(request, "Eres del equipo. Pide antes que te quiten y podrás borrar tu cuenta.")
        return redirect("ajustes")
    form = BorrarCuentaForm(request.POST or None, usuario=request.user)
    if request.method == "POST" and form.is_valid():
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


@login_required
@require_POST
def estante_lote(request):
    """Mueve o quita varias novelas a la vez."""
    elegidas = request.user.entradas.filter(
        pk__in=[p for p in request.POST.getlist("e") if p.isdigit()])
    accion, n = request.POST.get("accion"), elegidas.count()
    if not n:
        messages.error(request, "Marca al menos una novela.")
    elif accion == "quitar":
        elegidas.delete()
        messages.success(request, f"Quitadas de tu estante: {n}.")
    elif accion in Entrada.Estado.values:
        elegidas.update(estado=accion, actualizado=timezone.now())
        messages.success(request, f"Movidas a «{Entrada.Estado(accion).label}»: {n}.")
    else:
        messages.error(request, "Elige qué hacer con las marcadas.")
    return volver(request, "mi_estante")


@login_required
def apuntes(request, pk):
    entrada = get_object_or_404(Entrada.objects.select_related("novela"), pk=pk, usuario=request.user)
    form = ApuntesForm(request.POST or None, instance=entrada)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Apuntes guardados.")
        return redirect(entrada.novela)
    return render(request, "catalogo/formulario.html", {
        "form": form, "titulo": f"Mis apuntes de {entrada.novela}", "boton": "Guardar apuntes",
        "volver_a": entrada.novela})


@login_required
def historial(request):
    qs = request.user.historial.select_related("novela")
    return render(request, "cuentas/historial.html", {"pagina": paginar(request, qs, 50)})


@login_required
def exportar(request):
    respuesta = HttpResponse(content_type="text/csv; charset=utf-8")
    respuesta["Content-Disposition"] = 'attachment; filename="mi-estante.csv"'
    respuesta.write("\ufeff")  # para que Excel reconozca los acentos
    salida = csv.writer(respuesta)
    salida.writerow(["Novela", "Estado", "Capítulo", "Último capítulo", "Nota", "Etiquetas",
                     "Apuntes", "Enlace"])

    def seguro(texto):  # Excel ejecutaría como fórmula un texto que empiece así
        return f"'{texto}" if texto[:1] in ("=", "+", "-", "@", "\t", "\r") else texto

    for e in request.user.entradas.select_related("novela").order_by("estado", "novela__titulo"):
        salida.writerow([
            seguro(e.novela.titulo), e.get_estado_display(), e.capitulo, e.novela.ultimo_capitulo,
            e.nota, seguro(e.etiquetas), seguro(e.apuntes),
            request.build_absolute_uri(e.novela.get_absolute_url())])
    return respuesta


@login_required
def notificaciones(request):
    pagina = paginar(request, request.user.notificaciones.all(), 40)
    pagina.object_list = list(pagina.object_list)  # se leen antes de marcarlas
    request.user.notificaciones.filter(
        pk__in=[n.pk for n in pagina.object_list], leida=False).update(leida=True)
    return render(request, "cuentas/notificaciones.html", {"pagina": pagina})


@login_required
def siguiendo(request):
    todos = request.user.seguimientos.select_related("grupo", "persona")
    return render(request, "cuentas/siguiendo.html", {
        "grupos": [s.grupo for s in todos if s.grupo],
        "autores": [s.persona for s in todos if s.persona]})


@login_required
def filtros(request):
    form = FiltrosForm(request.POST if request.method == "POST" else None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Filtros guardados.")
        return redirect("inicio")
    return render(request, "catalogo/formulario.html", {
        "form": form, "titulo": "Filtrar mis novedades", "boton": "Guardar filtros", "volver_a": "/",
        "texto": "Lo que marques deja de salir en Novedades. En Explorar seguirás encontrándolo todo."})


@login_required
@require_POST
def reenviar_correo(request):
    if supera_limite(f"confirmar:{request.user.pk}", 3, 3600):
        messages.error(request, "Ya te enviamos varios. Mira también en el correo no deseado.")
    else:
        enviar_confirmacion(request.user)
        messages.success(request, f"Enlace enviado a {request.user.email}.")
    return redirect("ajustes")


def confirmar_correo(request, ficha):
    if confirmar(ficha):
        messages.success(request, "Correo confirmado. Ya puedes publicar reseñas, listas y novelas.")
        return redirect("inicio")
    messages.error(request, "Ese enlace ya no vale. Pide otro desde Ajustes.")
    return redirect("ajustes")


@login_required
def importar(request):
    """Trae al estante una lista pegada o un archivo."""
    datos = {}
    if request.method == "POST":
        archivo = request.FILES.get("archivo")
        texto = request.POST.get("texto", "")[:100_000]
        if archivo and archivo.size > 1024 * 1024:
            messages.error(request, "El archivo no puede pesar más de 1 MB.")
        elif supera_limite(f"importar:{request.user.pk}", 10, 3600):
            messages.error(request, "Has importado muchas veces seguidas. Prueba dentro de una hora.")
        elif archivo or texto.strip():
            filas = lector.leer_estante(lector.texto_de(archivo) if archivo else texto)[:1000]
            halladas, perdidas = lector.casar_estante(filas, Novela.objects.visibles(request.user))
            _guardar_importadas(request.user, halladas)
            for titulo in perdidas[:20]:
                anotar_busqueda(request, titulo)
            datos = {"hechas": len(halladas), "perdidas": perdidas}
        else:
            messages.error(request, "Pega tu lista o elige un archivo.")
    return render(request, "cuentas/importar.html", datos)


def _guardar_importadas(usuario, halladas):
    nombres = {nombre.lower(): clave for clave, nombre in Entrada.Estado.choices}
    actuales = {e.novela_id: e for e in usuario.entradas.all()}
    for novela, capitulo, f in halladas:
        e = actuales.get(novela.pk)
        if e and capitulo <= e.capitulo:
            continue
        if not e:
            nota = f.get("nota", "")
            e = Entrada(usuario=usuario, novela=novela,
                        estado=nombres.get(f.get("estado", "").lower(), "leyendo"),
                        nota=int(nota) if nota in ("1", "2", "3", "4", "5") else None,
                        etiquetas=f.get("etiquetas", "").removeprefix("'")[:200],
                        apuntes=f.get("apuntes", "").removeprefix("'")[:1000])
        else:
            Historial.objects.create(usuario=usuario, novela=novela, desde=e.capitulo, hasta=capitulo)
        e.capitulo = capitulo
        e.save()


@login_required
def para_ti(request):
    novelas, gustos = sugeridas(request.user)
    return render(request, "cuentas/para_ti.html", {"novelas": novelas, "gustos": gustos})


MESES = "Ene Feb Mar Abr May Jun Jul Ago Sep Oct Nov Dic".split()


@login_required
def resumen(request):
    """Qué leyó en el año, sacado del historial."""
    este = timezone.localdate().year
    primero = request.user.historial.order_by("creado").values_list("creado", flat=True).first()
    anios = list(range(este, (timezone.localtime(primero).year if primero else este) - 1, -1))
    pedido = request.GET.get("anio", "")
    anio = int(pedido) if pedido in map(str, anios) else este
    meses, dias, por_novela = [0] * 12, set(), Counter()
    for novela, desde, hasta, creado in request.user.historial.filter(
            creado__year=anio, hasta__gt=F("desde")).values_list("novela", "desde", "hasta", "creado"):
        if not desde and hasta > 30:  # añadió una que ya llevaba avanzada: no lo leyó hoy
            continue
        f, n = timezone.localtime(creado), max(1, int(hasta - desde))
        meses[f.month - 1] += n
        dias.add(f.date())
        por_novela[novela] += n
    fichas = Novela.objects.in_bulk(por_novela)
    return render(request, "cuentas/resumen.html", {
        "anio": anio, "anios": anios, "total": sum(meses), "novelas": len(por_novela), "dias": len(dias),
        "meses": [(MESES[i], c, round(100 * c / (max(meses) or 1))) for i, c in enumerate(meses)],
        "top": [(fichas[k].titulo, fichas[k].get_absolute_url(), c) for k, c in por_novela.most_common(5)],
        "generos": Genero.objects.filter(novelas__in=list(por_novela)).annotate(
            n=Count("novelas")).order_by("-n", "nombre")[:6]})
