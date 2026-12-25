from decimal import Decimal
from urllib.parse import urlsplit

from django import forms
from django.core.exceptions import ValidationError
from django.utils.html import format_html

from .models import (
    Aviso, EnLista, Etiqueta, Genero, Grupo, Lanzamiento, Lista, Moderado, Novela, Persona,
    Peticion, Resena, SolicitudGrupo, Traduccion, anfitrion, normalizar,
)

from .servicios import avisar_grupo, recalcular_lanzamientos, recien_publicado


class Trampa(forms.Form):
    """Campo invisible: una persona no lo ve, un robot lo rellena."""

    sitio = forms.CharField(required=False, widget=forms.TextInput(
        attrs={"tabindex": "-1", "autocomplete": "off", "aria-hidden": "true", "class": "trampa"}
    ), label="")

    def clean_sitio(self):
        if self.cleaned_data["sitio"]:
            raise ValidationError("No se pudo enviar el formulario.")
        return ""


def separar(texto, maximo, largo):
    nombres = list(dict.fromkeys(" ".join(n.split()) for n in texto.split(",") if n.strip()))
    if len(nombres) > maximo:
        raise ValidationError(f"Como máximo {maximo}, separados por comas.")
    if any(len(n) > largo for n in nombres):
        raise ValidationError("Uno de los nombres es demasiado largo. ¿Falta alguna coma?")
    return nombres


class NovelaForm(Trampa, forms.ModelForm):
    nombres_autores = forms.CharField(label="Autores", help_text="Separados por comas.", max_length=400)
    nombres_etiquetas = forms.CharField(
        label="Etiquetas", required=False, max_length=600,
        help_text="Detalles que los géneros no cubren, separados por comas: reencarnación, academia…",
    )
    pido = forms.BooleanField(
        label="Quiero que la traduzcan", required=False,
        help_text="Si todavía no está en español, sale en Peticiones con tu voto.")

    class Meta:
        model = Novela
        fields = ["titulo", "otros_titulos", "portada", "sinopsis", "tipo", "origen", "anio",
                  "estado", "capitulos_origen", "traduccion_completa", "adulta", "generos"]
        widgets = {
            "generos": forms.CheckboxSelectMultiple,
            "otros_titulos": forms.Textarea(attrs={"rows": 2}),
            "sinopsis": forms.Textarea(attrs={"rows": 7}),
        }

    field_order = ["titulo", "otros_titulos", "nombres_autores", "sinopsis", "portada"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["generos"].required = True

    def clean_titulo(self):
        titulo = " ".join(self.cleaned_data["titulo"].split())
        igual = Novela.objects.filter(titulo__iexact=titulo).exclude(
            revision=Moderado.Revision.RECHAZADO).order_by("-revision").first()
        if igual and igual.revision == Moderado.Revision.PUBLICADO:
            raise ValidationError(format_html(
                'Ya la tenemos: <a href="{}">{}</a>. Si nadie la traduce, puedes pedirla ahí.',
                igual.get_absolute_url(), igual))
        if igual:
            raise ValidationError("Alguien ya envió esta novela y está esperando revisión.")
        return titulo

    def clean_nombres_autores(self):
        return separar(self.cleaned_data["nombres_autores"], 6, 120)

    def clean_nombres_etiquetas(self):
        return separar(self.cleaned_data["nombres_etiquetas"], 15, 80)

    def save(self, commit=True):
        novela = super().save(commit)
        if self.cleaned_data["pido"] and novela.origen != Novela.Origen.ESPANOL:
            Peticion.objects.get_or_create(usuario=novela.enviado_por, novela=novela)
        return novela

    def _save_m2m(self):
        super()._save_m2m()
        autores = [
            Persona.objects.filter(nombre__iexact=n).first() or Persona.objects.create(nombre=n)
            for n in self.cleaned_data["nombres_autores"]
        ]
        existentes = {normalizar(e.nombre): e for e in Etiqueta.objects.all()}
        etiquetas = []
        for n in self.cleaned_data["nombres_etiquetas"]:
            clave = normalizar(n)
            if clave not in existentes:
                existentes[clave] = Etiqueta.objects.create(nombre=n)
            etiquetas.append(existentes[clave])
        self.instance.autores.set(autores)
        self.instance.etiquetas.set(etiquetas)


def _pagina(url):
    """Dirección sin adornos, para comparar: ni protocolo, ni «www.», ni barra final."""
    return anfitrion(url) + urlsplit(url).path.rstrip("/").lower()


class GrupoForm(Trampa, forms.ModelForm):
    soy = forms.BooleanField(
        label="Formo parte de este grupo y quiero llevar su página", required=False)
    prueba = forms.CharField(
        label="Cómo podemos comprobarlo", required=False, max_length=1000,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Solo si formas parte. Por ejemplo, tu nombre en su Discord o en su web. Lo ve solo el equipo.")

    class Meta:
        model = Grupo
        fields = ["nombre", "web", "descripcion"]
        error_messages = {"nombre": {
            "unique": "Ese grupo ya está o espera revisión. Si es el tuyo, entra en su página y pulsa "
                      "«Este es mi grupo»."}}

    def clean_web(self):
        web = self.cleaned_data["web"]
        otro = web and next((g for g in Grupo.objects.exclude(web="").exclude(revision="rechazado")
                             if _pagina(g.web) == _pagina(web)), None)
        if otro:
            raise ValidationError(f"Esa web ya es la de {otro}. Si es tu grupo, entra en su página y "
                                  "pulsa «Este es mi grupo».")
        return web

    def clean(self):
        d = super().clean()
        if d.get("soy") and "web" in d and not d["web"]:
            self.add_error("web", "Hace falta para comprobar que el grupo es tuyo.")
        if d.get("soy") and not d.get("prueba"):
            self.add_error("prueba", "Cuéntanos cómo comprobar que formas parte.")
        return d

    def save(self, commit=True):
        grupo = super().save(commit)
        if self.cleaned_data["soy"]:
            SolicitudGrupo.objects.create(
                grupo=grupo, usuario=grupo.enviado_por, prueba=self.cleaned_data["prueba"])
        return grupo


class SolicitudForm(forms.ModelForm):
    class Meta:
        model = SolicitudGrupo
        fields = ["prueba"]
        labels = {"prueba": "Cómo podemos comprobarlo"}
        help_texts = {"prueba": "Por ejemplo, tu nombre en el Discord del grupo o en su web. "
                                "Lo ve solo el equipo."}
        widgets = {"prueba": forms.Textarea(attrs={"rows": 4})}


class AjustesGrupoForm(forms.ModelForm):
    class Meta:
        model = Grupo
        fields = ["descripcion", "discord", "apoyo", "feed", "feed_directo", "solo_miembros"]
        labels = {"feed": "Feed de tu web", "discord": "Invitación a Discord",
                  "apoyo": "Página para que te apoyen",
                  "feed_directo": "Publicar sin que yo los confirme",
                  "solo_miembros": "Solo nosotros añadimos capítulos de este grupo"}
        help_texts = {
            "feed": "De aquí llegan solos tus capítulos nuevos. Si no sabes cuál es, déjalo vacío y "
                    "pulsa «Encontrar mi feed».",
            "feed_directo": "Actívalo cuando veas que tus capítulos se reconocen bien.",
            "solo_miembros": "Si no, un lector puede avisar de un capítulo que falte y tú lo confirmas."}
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 5})}

    def clean_discord(self):
        url = self.cleaned_data["discord"]
        if url and anfitrion(url) not in ("discord.gg", "discord.com"):
            raise ValidationError("Tiene que ser una invitación de discord.gg o discord.com.")
        return url

    def clean_feed(self):
        feed = self.cleaned_data["feed"]
        if feed and feed != self.initial.get("feed"):
            web = anfitrion(self.instance.web)
            if not web:
                raise ValidationError("Primero dinos cuál es la web del grupo, más abajo.")
            if anfitrion(feed) != web and not anfitrion(feed).endswith("." + web):
                raise ValidationError(f"Tiene que estar en la web del grupo ({web}).")
        return feed


class WebNuevaForm(forms.ModelForm):
    class Meta:
        model = Grupo
        fields = ["web_nueva", "web_mudar"]
        labels = {"web_nueva": "Dirección nueva",
                  "web_mudar": "Cambiar también el dominio en los capítulos que ya están"}
        help_texts = {"web_mudar": "Márcalo solo si cada capítulo sigue en la misma ruta y lo único que "
                                   "cambia es el dominio."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["web_nueva"].required = True
        if not self.instance.web:
            del self.fields["web_mudar"]

    def clean_web_nueva(self):
        url = self.cleaned_data["web_nueva"]
        if not anfitrion(url):
            raise ValidationError("Esa dirección no es válida.")
        if url == self.instance.web:
            raise ValidationError("Es la misma que ya tienes.")
        return url


class TraduccionForm(forms.ModelForm):
    class Meta:
        model = Traduccion
        fields = ["estado", "alias"]
        labels = {"estado": "Cómo va la traducción"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["estado"].choices = [c for c in Traduccion.Estado.choices if c[0] != "prevista"]

    def clean_alias(self):
        return ", ".join(separar(self.cleaned_data["alias"], 8, 80))


def ya_esta(lan, **cual):
    """¿Hay otro capítulo igual, publicado o esperando revisión?"""
    return Lanzamiento.objects.filter(novela=lan.novela, **cual).exclude(
        revision=Moderado.Revision.RECHAZADO).exclude(pk=lan.pk).exists()


class EditarCapituloForm(forms.ModelForm):
    """Para el grupo: corregir un capítulo suyo."""

    class Meta:
        model = Lanzamiento
        fields = ["volumen", "capitulo", "detalle", "url"]

    def clean_url(self):
        url = self.cleaned_data["url"]
        if url != self.initial["url"] and not self.instance.grupo.es_suyo(url):
            raise ValidationError(f"Tiene que ser un enlace a la web del grupo ({anfitrion(self.instance.grupo.web) or 'sin web'}).")
        return url

    def clean(self):
        d = super().clean()
        if "capitulo" in d and ya_esta(
                self.instance, grupo=self.instance.grupo, volumen=d.get("volumen"),
                capitulo=d["capitulo"], detalle__iexact=d.get("detalle", "")):
            raise ValidationError("Ya tienes otro capítulo con ese número.")
        return d

    def save(self, commit=True):
        if "url" in self.changed_data:
            self.instance.fallos, self.instance.comprobado = 0, None
        return super().save(commit)


class LanzamientoForm(Trampa, forms.ModelForm):
    class Meta:
        model = Lanzamiento
        fields = ["grupo", "volumen", "capitulo", "detalle", "url"]
        help_texts = {"capitulo": "Numeración seguida, sin volver a 1 en cada volumen."}

    MAXIMO = 500
    hasta = forms.IntegerField(
        label="Hasta el capítulo", required=False, min_value=1,
        help_text="Para añadir varios de golpe: del capítulo de arriba hasta este. En el enlace, "
        "escribe {n} donde va el número: https://ejemplo.com/novela/capitulo-{n}. "
        "En Novedades solo saldrá el último.")

    def __init__(self, *args, novela, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.novela, self.usuario = novela, usuario
        self.mis_grupos = set(usuario.membresias.values_list("grupo", flat=True))
        if not (usuario.publica_directo or self.mis_grupos):
            del self.fields["hasta"]
        self.fields["grupo"].queryset = Grupo.objects.filter(revision="publicado")
        self.fields["grupo"].empty_label = "Sin grupo"

    def directo(self):
        """¿Se publica sin revisión? Los miembros, si enlazan a la web de su grupo."""
        if self.usuario.publica_directo:
            return True
        d = self.cleaned_data
        grupo, url = d.get("grupo"), d.get("url", "")
        if not grupo or grupo.pk not in self.mis_grupos:
            return False
        if d.get("hasta"):  # de los retirados se ocupa save(), uno por uno
            return grupo.es_suyo(url.replace("{n}", "1"))
        return bool(grupo.publica_solo((self.instance.novela.pk, d.get("capitulo"), url)))

    def clean(self):
        d = super().clean()
        grupo = d.get("grupo")
        if (grupo and grupo.solo_miembros and grupo.pk not in self.mis_grupos
                and not self.usuario.is_staff):
            self.add_error("grupo", f"{grupo} añade sus propios capítulos. Si falta alguno, avísales a ellos.")
        if d.get("hasta") and "url" in d and not self.directo():
            self.add_error("hasta", "Varios de golpe solo se puede con enlaces a la web de tu grupo.")
        if d.get("hasta") and "capitulo" in d:
            desde = d["capitulo"]
            if desde != int(desde) or not 0 < d["hasta"] - desde < self.MAXIMO:
                self.add_error("hasta", f"Tiene que ser mayor que el capítulo inicial, sin "
                                        f"decimales y con {self.MAXIMO} capítulos como máximo.")
            if "{n}" not in d.get("url", "{n}"):
                self.add_error("url", "Falta {n} en el lugar del número de capítulo.")
            return d
        if "capitulo" in d and ya_esta(
                self.instance, grupo=grupo, volumen=d.get("volumen"), capitulo=d["capitulo"],
                detalle__iexact=d.get("detalle", "")):
            raise ValidationError("Ese capítulo de ese grupo ya está añadido o esperando revisión.")
        return d

    def save(self, commit=True):
        hasta = self.cleaned_data.get("hasta")
        if not hasta:
            return super().save(commit)
        base = self.instance
        misma = {"novela": base.novela, "grupo": base.grupo, "volumen": base.volumen}
        ya = set(Lanzamiento.objects.filter(**misma, detalle=base.detalle).exclude(
            revision=Moderado.Revision.RECHAZADO).values_list("capitulo", flat=True))
        nuevos = [(base.novela_id, n, base.url.replace("{n}", str(n)))
                  for n in range(int(base.capitulo), hasta + 1) if n not in ya]
        if not self.usuario.publica_directo:
            nuevos = base.grupo.publica_solo(*nuevos)
        creados = Lanzamiento.objects.bulk_create([
            Lanzamiento(**misma, capitulo=n, detalle=base.detalle, url=url,
                        fecha=base.fecha, revision=base.revision, enviado_por=base.enviado_por,
                        en_novedades=n == hasta)
            for _, n, url in nuevos])
        recalcular_lanzamientos(base.novela_id)  # bulk_create no avisa a las señales
        if creados:
            avisar_grupo(creados[-1])
            recien_publicado(*creados)
        return base


class ResenaForm(forms.ModelForm):
    nota = forms.TypedChoiceField(
        label="Tu nota", coerce=int,
        choices=[(5, "5 · Imprescindible"), (4, "4 · Muy buena"), (3, "3 · Está bien"),
                 (2, "2 · Floja"), (1, "1 · No la recomiendo")],
    )

    class Meta:
        model = Resena
        fields = ["nota", "capitulo", "texto", "spoiler"]
        widgets = {"texto": forms.Textarea(attrs={"rows": 6})}

    def clean_texto(self):
        texto = self.cleaned_data["texto"].strip()
        if len(texto) < 40:
            raise ValidationError("Cuenta un poco más: al menos 40 caracteres.")
        return texto


class ListaForm(forms.ModelForm):
    class Meta:
        model = Lista
        fields = ["titulo", "descripcion", "publica"]
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 3})}


class EnListaForm(forms.ModelForm):
    class Meta:
        model = EnLista
        fields = ["lista", "comentario"]

    def __init__(self, *args, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["lista"].queryset = usuario.listas.all()


class AvisoForm(Trampa, forms.ModelForm):
    class Meta:
        model = Aviso
        fields = ["motivo", "mensaje", "correo", "pagina"]
        widgets = {"mensaje": forms.Textarea(attrs={"rows": 6}), "pagina": forms.HiddenInput}
        help_texts = {"correo": "Opcional, por si necesitamos responderte."}


class ExplorarForm(forms.Form):
    ORDENES = {
        "lectores": ("Más lectores", ["-lectores", "titulo"]),
        "nota": ("Mejor nota", ["-nota_media", "-notas", "titulo"]),
        "reciente": ("Actualizadas hace poco", ["-ultima_fecha", "titulo"]),
        "nuevas": ("Recién añadidas", ["-publicada_en", "titulo"]),
        "capitulos": ("Más capítulos", ["-num_lanzamientos", "titulo"]),
        "titulo": ("Título, de la A a la Z", ["titulo"]),
    }
    q = forms.CharField(label="Título o autor", required=False, max_length=100)
    tipo = forms.ChoiceField(required=False, choices=[("", "Cualquiera"), *Novela.Tipo.choices])
    origen = forms.ChoiceField(required=False, choices=[("", "Cualquiera"), *Novela.Origen.choices])
    estado = forms.ChoiceField(
        label="Estado en origen", required=False,
        choices=[("", "Cualquiera"), *Novela.EstadoOrigen.choices],
    )
    caps = forms.IntegerField(label="Mínimo de capítulos", required=False, min_value=0)
    nota = forms.TypedChoiceField(
        label="Nota mínima", required=False, coerce=Decimal, empty_value=None,
        choices=[("", "Cualquiera"), ("3", "3 o más"), ("3.5", "3,5 o más"),
                 ("4", "4 o más"), ("4.5", "4,5 o más")],
    )
    etiqueta = forms.ModelMultipleChoiceField(
        Etiqueta.objects.all(), to_field_name="slug", required=False
    )
    g = forms.ModelMultipleChoiceField(Genero.objects.all(), to_field_name="slug", required=False)
    gx = forms.ModelMultipleChoiceField(Genero.objects.all(), to_field_name="slug", required=False)
    modo = forms.ChoiceField(
        label="Géneros elegidos", required=False, choices=[("y", "Todos"), ("o", "Alguno")]
    )
    completa = forms.BooleanField(label="Solo traducción completa", required=False)
    fuera = forms.BooleanField(label="Ocultar las de mi estante", required=False)
    orden = forms.ChoiceField(
        label="Ordenar por", required=False, choices=[(k, v[0]) for k, v in ORDENES.items()]
    )
