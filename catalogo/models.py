import io
import re
import unicodedata

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.exceptions import ValidationError
from django.core.validators import (
    FileExtensionValidator, MaxValueValidator, MinValueValidator, URLValidator,
)
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from PIL import Image, ImageOps

solo_web = URLValidator(schemes=["http", "https"])


def normalizar(texto):
    """minúsculas y sin acentos, para que «corazon» encuentre «Corazón»."""
    plano = unicodedata.normalize("NFKD", texto or "")
    return re.sub(r"\s+", " ", "".join(c for c in plano if not unicodedata.combining(c)).lower()).strip()


def slug_libre(modelo, texto, pk=None):
    base = slugify(texto)[:180] or modelo._meta.model_name
    slug, n = base, 2
    while modelo.objects.filter(slug=slug).exclude(pk=pk).exists():
        slug, n = f"{base}-{n}", n + 1
    return slug


def peso_portada(archivo):
    if archivo.size > 3 * 1024 * 1024:
        raise ValidationError("La portada no puede pesar más de 3 MB.")
    # Un archivo pequeño puede ocupar gigas al abrirlo: se mira el tamaño antes de decodificar.
    imagen = getattr(archivo, "image", None) or getattr(getattr(archivo, "file", None), "image", None)
    if imagen and imagen.width * imagen.height > 30_000_000:
        raise ValidationError("La portada tiene demasiados píxeles. Redúcela a unos 1000 × 1500.")


def reducir_portada(archivo):
    """WebP de 600 px de ancho como mucho: una foto de 3 MB queda en unos 60 KB."""
    archivo.seek(0)
    imagen = ImageOps.exif_transpose(Image.open(archivo)).convert("RGB")
    imagen.thumbnail((600, 1200))
    salida = io.BytesIO()
    imagen.save(salida, "WEBP", quality=82)
    return ContentFile(salida.getvalue())


class ConSlug(models.Model):
    slug = models.SlugField(max_length=200, unique=True, blank=True)
    campo_slug = "nombre"

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slug_libre(type(self), getattr(self, self.campo_slug), self.pk)
        super().save(*args, **kwargs)


class Moderado(models.Model):
    """Todo lo que envían los lectores espera revisión antes de aparecer."""

    class Revision(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente"
        PUBLICADO = "publicado", "Publicado"
        RECHAZADO = "rechazado", "Rechazado"

    revision = models.CharField(
        "revisión", max_length=10, choices=Revision, default=Revision.PUBLICADO, db_index=True
    )
    enviado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True,
        related_name="+", verbose_name="enviado por",
    )
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True


class Genero(ConSlug):
    nombre = models.CharField(max_length=60, unique=True)
    descripcion = models.CharField("descripción", max_length=240, blank=True)

    class Meta:
        verbose_name = "género"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def get_absolute_url(self):
        return reverse("genero", args=[self.slug])


class Etiqueta(ConSlug):
    nombre = models.CharField(max_length=80, unique=True)

    class Meta:
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def get_absolute_url(self):
        return reverse("etiqueta", args=[self.slug])


class Persona(ConSlug):
    nombre = models.CharField(max_length=120)

    class Meta:
        verbose_name = "autor o artista"
        verbose_name_plural = "autores y artistas"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def get_absolute_url(self):
        return reverse("persona", args=[self.slug])


class Grupo(ConSlug, Moderado):
    nombre = models.CharField(max_length=120, unique=True)
    web = models.URLField(blank=True, validators=[solo_web])
    descripcion = models.TextField("descripción", blank=True, max_length=1500)
    feed = models.URLField(
        "feed de su web", blank=True, validators=[solo_web],
        help_text="RSS o Atom. De aquí llegan solos los capítulos nuevos. Pide permiso al grupo.")
    feed_directo = models.BooleanField(
        "publicar sin revisar", default=False,
        help_text="Actívalo cuando hayas visto que sus capítulos se reconocen bien.")
    feed_leido = models.DateTimeField(null=True, editable=False)
    feed_estado = models.CharField(max_length=500, blank=True, editable=False)

    class Meta:
        verbose_name = "grupo de traducción"
        verbose_name_plural = "grupos de traducción"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def get_absolute_url(self):
        return reverse("grupo", args=[self.slug])


class NovelaQuerySet(models.QuerySet):
    def visibles(self, usuario=None):
        qs = self.filter(revision=Moderado.Revision.PUBLICADO)
        if not getattr(usuario, "ver_adulto", False):
            qs = qs.filter(adulta=False)
        return qs


class Novela(ConSlug, Moderado):
    campo_slug = "titulo"

    class Tipo(models.TextChoices):
        WEB = "web", "Novela web"
        LIGERA = "ligera", "Novela ligera"
        PUBLICADA = "publicada", "Novela publicada"

    class Origen(models.TextChoices):
        CHINO = "zh", "China"
        COREANO = "ko", "Corea"
        JAPONES = "ja", "Japón"
        ESPANOL = "es", "En español"
        INGLES = "en", "En inglés"
        OTRO = "xx", "Otro"

    class EstadoOrigen(models.TextChoices):
        CURSO = "curso", "En curso"
        COMPLETA = "completa", "Completa"
        PAUSA = "pausa", "En pausa"
        CANCELADA = "cancelada", "Cancelada"

    titulo = models.CharField("título", max_length=250)
    otros_titulos = models.TextField("otros títulos", blank=True, help_text="Uno por línea.")
    portada = models.ImageField(
        upload_to="portadas/%Y/", blank=True,
        validators=[FileExtensionValidator(["jpg", "jpeg", "png", "webp"]), peso_portada],
    )
    sinopsis = models.TextField(max_length=5000)
    tipo = models.CharField(max_length=10, choices=Tipo, default=Tipo.WEB)
    origen = models.CharField(max_length=2, choices=Origen, default=Origen.CHINO)
    anio = models.PositiveSmallIntegerField(
        "año", null=True, blank=True, validators=[MinValueValidator(1800), MaxValueValidator(2100)]
    )
    estado = models.CharField("estado en origen", max_length=10, choices=EstadoOrigen, default="curso")
    capitulos_origen = models.PositiveIntegerField("capítulos en origen", null=True, blank=True)
    traduccion_completa = models.BooleanField("traducción completa", default=False)
    adulta = models.BooleanField("contenido para adultos", default=False)
    autores = models.ManyToManyField(Persona, blank=True, related_name="escritas")
    artistas = models.ManyToManyField(Persona, blank=True, related_name="ilustradas")
    generos = models.ManyToManyField(Genero, blank=True, related_name="novelas", verbose_name="géneros")
    etiquetas = models.ManyToManyField(Etiqueta, blank=True, related_name="novelas")

    publicada_en = models.DateTimeField(editable=False, null=True, db_index=True)

    # Contadores calculados (ver servicios.py): evitan sumar todo en cada visita.
    busqueda = models.TextField(editable=False, default="")
    nota_media = models.FloatField(editable=False, default=0, db_index=True)
    notas = models.PositiveIntegerField(editable=False, default=0)
    lectores = models.PositiveIntegerField(editable=False, default=0, db_index=True)
    num_lanzamientos = models.PositiveIntegerField(editable=False, default=0)
    ultimo_capitulo = models.DecimalField(
        editable=False, null=True, max_digits=7, decimal_places=1
    )
    ultima_fecha = models.DateTimeField(editable=False, null=True, db_index=True)

    objects = NovelaQuerySet.as_manager()

    class Meta:
        ordering = ["titulo"]

    def __str__(self):
        return self.titulo

    def get_absolute_url(self):
        return reverse("novela", args=[self.slug])

    def save(self, *args, **kwargs):
        if self.revision == self.Revision.PUBLICADO and not self.publicada_en:
            self.publicada_en = timezone.now()
        if self.portada and not self.portada._committed:  # recién subida
            self.slug = self.slug or slug_libre(Novela, self.titulo, self.pk)
            self.portada.save(f"{self.slug[:80]}.webp", reducir_portada(self.portada), save=False)
        super().save(*args, **kwargs)

    @property
    def lista_otros_titulos(self):
        return [t.strip() for t in self.otros_titulos.splitlines() if t.strip()]


class Relacion(models.Model):
    class Tipo(models.TextChoices):
        PRECUELA = "precuela", "Precuela"
        SECUELA = "secuela", "Secuela"
        DERIVADA = "derivada", "Historia derivada"
        UNIVERSO = "universo", "Mismo universo"

    origen = models.ForeignKey(Novela, models.CASCADE, related_name="relaciones")
    destino = models.ForeignKey(Novela, models.CASCADE, related_name="+", verbose_name="novela")
    tipo = models.CharField(max_length=10, choices=Tipo)

    class Meta:
        verbose_name = "novela relacionada"
        verbose_name_plural = "novelas relacionadas"
        constraints = [
            models.UniqueConstraint(fields=["origen", "destino"], name="una_relacion_por_par")
        ]

    def __str__(self):
        return f"{self.get_tipo_display()}: {self.destino}"


class LanzamientoQuerySet(models.QuerySet):
    def visibles(self, usuario=None):
        qs = self.filter(
            revision=Moderado.Revision.PUBLICADO,
            novela__revision=Moderado.Revision.PUBLICADO,
            fecha__lte=timezone.now(),
        )
        if not getattr(usuario, "ver_adulto", False):
            qs = qs.filter(novela__adulta=False)
        return qs


class Lanzamiento(Moderado):
    """Un capítulo traducido. El texto vive en la web del grupo; aquí solo el enlace."""

    novela = models.ForeignKey(Novela, models.CASCADE, related_name="lanzamientos")
    grupo = models.ForeignKey(
        Grupo, models.SET_NULL, null=True, blank=True, related_name="lanzamientos"
    )
    volumen = models.PositiveSmallIntegerField(null=True, blank=True)
    capitulo = models.DecimalField(
        "capítulo", max_digits=7, decimal_places=1, validators=[MinValueValidator(0)]
    )
    detalle = models.CharField(
        max_length=80, blank=True, help_text="Opcional: «parte 2», «extra», «epílogo»…"
    )
    url = models.URLField("enlace", max_length=500, validators=[solo_web])
    fecha = models.DateTimeField(default=timezone.now, db_index=True)
    en_novedades = models.BooleanField(
        "mostrar en Novedades", default=True, help_text="Desmárcalo en capítulos antiguos.")
    comprobado = models.DateTimeField(editable=False, null=True, db_index=True)
    fallos = models.PositiveSmallIntegerField(editable=False, default=0, db_index=True)
    clics = models.PositiveIntegerField(editable=False, default=0)

    objects = LanzamientoQuerySet.as_manager()

    class Meta:
        verbose_name = "capítulo"
        ordering = ["-fecha", "-id"]
        indexes = [models.Index(fields=["novela", "-capitulo"])]

    def __str__(self):
        return f"{self.novela} {self.codigo}"

    def get_absolute_url(self):
        return self.novela.get_absolute_url()

    @property
    def codigo(self):
        num = f"{self.capitulo:f}"
        if "." in num:
            num = num.rstrip("0").rstrip(".")
        partes = ([f"v{self.volumen}"] if self.volumen else []) + [f"c{num}"]
        return " ".join(partes + ([self.detalle] if self.detalle else []))


class Resena(models.Model):
    novela = models.ForeignKey(Novela, models.CASCADE, related_name="resenas")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, related_name="resenas")
    texto = models.TextField(max_length=6000)
    nota = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    capitulo = models.DecimalField("leído hasta", max_digits=7, decimal_places=1, default=0)
    spoiler = models.BooleanField("contiene spoilers", default=False)
    oculta = models.BooleanField(default=False)
    utiles = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="resenas_utiles", editable=False
    )
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "reseña"
        ordering = ["-creado"]
        constraints = [
            models.UniqueConstraint(fields=["novela", "usuario"], name="una_resena_por_lector")
        ]

    def __str__(self):
        return f"{self.usuario} sobre {self.novela}"

    def get_absolute_url(self):
        return f"{self.novela.get_absolute_url()}#resena-{self.pk}"


class Lista(ConSlug):
    """Selección temática hecha por un lector: «Para empezar con el xianxia»."""

    campo_slug = "titulo"
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, related_name="listas")
    titulo = models.CharField("título", max_length=120)
    descripcion = models.TextField("descripción", blank=True, max_length=1500)
    publica = models.BooleanField("pública", default=True)
    novelas = models.ManyToManyField(Novela, through="EnLista", related_name="listas")
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-actualizado"]

    def __str__(self):
        return self.titulo

    def get_absolute_url(self):
        return reverse("lista", args=[self.slug])


class EnLista(models.Model):
    lista = models.ForeignKey(Lista, models.CASCADE, related_name="items")
    novela = models.ForeignKey(Novela, models.CASCADE, related_name="+")
    comentario = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["lista", "novela"], name="una_vez_por_lista")
        ]


class Visita(models.Model):
    """Visitas por novela y día; de aquí sale la clasificación semanal y mensual."""

    novela = models.ForeignKey(Novela, models.CASCADE, related_name="visitas")
    dia = models.DateField(db_index=True)
    total = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["novela", "dia"], name="una_fila_por_dia")
        ]


class Aviso(models.Model):
    """Correcciones, enlaces caídos y denuncias que llegan de los lectores."""

    class Motivo(models.TextChoices):
        CORRECCION = "correccion", "Corregir o completar datos"
        ENLACE = "enlace", "Enlace caído o equivocado"
        RESENA = "resena", "Reseña ofensiva o con spoilers"
        DERECHOS = "derechos", "Derechos de autor"
        OTRO = "otro", "Otro"

    motivo = models.CharField(max_length=10, choices=Motivo)
    mensaje = models.TextField(max_length=2000)
    pagina = models.CharField("página", max_length=300, blank=True)
    correo = models.EmailField(blank=True)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+"
    )
    resuelto = models.BooleanField(default=False, db_index=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["resuelto", "-creado"]

    def __str__(self):
        return f"{self.get_motivo_display()} · {self.pagina or 'general'}"


class BusquedaFallida(models.Model):
    """Lo que los lectores buscan y no está: la mejor pista de qué añadir."""

    texto = models.CharField(max_length=100, unique=True)
    veces = models.PositiveIntegerField(default=1)
    ultima = models.DateTimeField(auto_now=True)
