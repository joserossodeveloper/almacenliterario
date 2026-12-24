from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError

from .models import (
    Aviso, EnLista, Etiqueta, Genero, Grupo, Lanzamiento, Lista, Moderado, Novela, Persona,
    Resena, normalizar,
)

from .servicios import avisar_grupo, recalcular_lanzamientos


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
        if Novela.objects.filter(titulo__iexact=titulo).exclude(
            revision=Moderado.Revision.RECHAZADO
        ).exists():
            raise ValidationError("Ya hay una novela con este título, publicada o esperando revisión.")
        return titulo

    def clean_nombres_autores(self):
        return separar(self.cleaned_data["nombres_autores"], 6, 120)

    def clean_nombres_etiquetas(self):
        return separar(self.cleaned_data["nombres_etiquetas"], 15, 80)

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


class GrupoForm(Trampa, forms.ModelForm):
    class Meta:
        model = Grupo
        fields = ["nombre", "web", "descripcion"]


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

    def __init__(self, *args, novela, en_bloque=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.novela = novela
        if not en_bloque:
            del self.fields["hasta"]
        self.fields["grupo"].queryset = Grupo.objects.filter(revision="publicado")
        self.fields["grupo"].empty_label = "Sin grupo"

    def clean(self):
        d = super().clean()
        if d.get("hasta") and "capitulo" in d:
            desde = d["capitulo"]
            if desde != int(desde) or not 0 < d["hasta"] - desde < self.MAXIMO:
                self.add_error("hasta", f"Tiene que ser mayor que el capítulo inicial, sin "
                                        f"decimales y con {self.MAXIMO} capítulos como máximo.")
            if "{n}" not in d.get("url", "{n}"):
                self.add_error("url", "Falta {n} en el lugar del número de capítulo.")
            return d
        if "capitulo" in d and Lanzamiento.objects.filter(
            novela=self.instance.novela, grupo=d.get("grupo"), volumen=d.get("volumen"),
            capitulo=d["capitulo"], detalle__iexact=d.get("detalle", ""),
        ).exclude(revision=Moderado.Revision.RECHAZADO).exists():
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
        Lanzamiento.objects.bulk_create([
            Lanzamiento(**misma, capitulo=n, detalle=base.detalle, url=base.url.replace("{n}", str(n)),
                        fecha=base.fecha, revision=base.revision, enviado_por=base.enviado_por,
                        en_novedades=n == hasta)
            for n in range(int(base.capitulo), hasta + 1) if n not in ya])
        recalcular_lanzamientos(base.novela_id)  # bulk_create no avisa a las señales
        avisar_grupo(base)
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
