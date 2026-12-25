import io
import re
import unicodedata
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.exceptions import ValidationError
from django.core.validators import (
    FileExtensionValidator, MaxValueValidator, MinValueValidator, URLValidator,
)
from django.db import models
from django.db.models import Exists, OuterRef, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.text import slugify
from PIL import Image, ImageOps

solo_web = URLValidator(schemes=["http", "https"])


def normalizar(texto):
    """minúsculas y sin acentos, para que «corazon» encuentre «Corazón»."""
    plano = unicodedata.normalize("NFKD", texto or "")
    return re.sub(r"\s+", " ", "".join(c for c in plano if not unicodedata.combining(c)).lower()).strip()


def anfitrion(url):
    """Dominio de una dirección, sin «www.». Vacío si la dirección intenta despistar."""
    try:
        partes = urlsplit(url or "")
        if "\\" in url or "@" in partes.netloc:  # «https://otra.com\\@web.com» se abre en otra.com
            return ""
        return (partes.hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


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

    # Cómo estaba en la base de datos: para avisar solo cuando algo deja de estar pendiente.
    revision_anterior = None

    class Meta:
        abstract = True

    @classmethod
    def from_db(cls, db, field_names, values):
        obj = super().from_db(db, field_names, values)
        obj.revision_anterior = obj.__dict__.get("revision")
        return obj

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self.revision_anterior = self.revision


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
    discord = models.URLField(blank=True, validators=[solo_web])
    apoyo = models.URLField(
        "página para apoyar al grupo", blank=True, validators=[solo_web], help_text="Ko-fi, Patreon, PayPal…")
    solo_miembros = models.BooleanField(
        "solo el grupo añade sus capítulos", default=False,
        help_text="Los demás lectores no podrán enviar capítulos en su nombre.")
    # Un cambio de web lo aprueba el equipo: de ella depende qué enlaces se publican sin revisar.
    web_nueva = models.URLField("web nueva, por aprobar", blank=True, validators=[solo_web])
    web_mudar = models.BooleanField("pasar los capítulos al dominio nuevo", default=False)

    class Meta:
        verbose_name = "grupo de traducción"
        verbose_name_plural = "grupos de traducción"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def get_absolute_url(self):
        return reverse("grupo", args=[self.slug])

    def es_suyo(self, url):
        """¿El enlace va a la web del propio grupo?"""
        destino = anfitrion(url)
        return bool(destino) and any(
            destino == a or destino.endswith("." + a) for a in map(anfitrion, (self.web, self.feed)) if a)

    def publica_solo(self, *capitulos):
        """De esos (novela, capítulo, enlace), cuáles puede publicar el grupo sin que los mire el equipo.

        Tienen que ir a su web y no ser algo que el equipo retiró: ni ese enlace ni, con otro
        enlace, ese capítulo. Si se retiró por enlace caído, poner uno nuevo es justo lo que toca."""
        enlaces, numeros = set(), set()
        for novela, capitulo, url, fallos in self.lanzamientos.filter(
                revision="rechazado", retirado_grupo=False).values_list("novela", "capitulo", "url", "fallos"):
            enlaces.add(url)
            if fallos < 2 and self.es_suyo(url):
                numeros.add((novela, capitulo))
        return [(n, c, url) for n, c, url in capitulos
                if self.es_suyo(url) and url not in enlaces and (n, c) not in numeros]


class Miembro(models.Model):
    """Alguien del grupo de traducción que lleva su página."""

    grupo = models.ForeignKey(Grupo, models.CASCADE, related_name="miembros")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, related_name="membresias")
    responsable = models.BooleanField(
        default=False, help_text="Además de los capítulos, lleva los ajustes y los miembros.")
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "miembro del grupo"
        verbose_name_plural = "miembros del grupo"
        ordering = ["-responsable", "creado"]
        constraints = [models.UniqueConstraint(fields=["grupo", "usuario"], name="miembro_una_vez")]

    def __str__(self):
        return f"{self.usuario} en {self.grupo}"


class SolicitudGrupo(models.Model):
    """«Este es mi grupo». Siempre lo decide una persona del equipo."""

    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente"
        ACEPTADA = "aceptada", "Aceptada"
        RECHAZADA = "rechazada", "Rechazada"

    grupo = models.ForeignKey(Grupo, models.CASCADE, related_name="solicitudes")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, related_name="+")
    prueba = models.TextField("cómo comprobarlo", max_length=1000, blank=True)
    codigo_visto = models.DateTimeField("código visto en su web", null=True, blank=True)
    estado = models.CharField(max_length=10, choices=Estado, default=Estado.PENDIENTE, db_index=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "solicitud de grupo"
        verbose_name_plural = "solicitudes de grupo"
        ordering = ["-creado"]
        constraints = [models.UniqueConstraint(
            fields=["grupo", "usuario"], condition=models.Q(estado="pendiente"),
            name="una_solicitud_pendiente")]

    def __str__(self):
        return f"{self.usuario} pide llevar {self.grupo}"

    @property
    def codigo(self):
        """Distinto para cada persona y grupo; no hace falta guardarlo."""
        return "almacen-" + salted_hmac("solicitud-grupo", f"{self.grupo_id}:{self.usuario_id}").hexdigest()[:12]


class NovelaQuerySet(models.QuerySet):
    def visibles(self, usuario=None):
        qs = self.filter(revision=Moderado.Revision.PUBLICADO)
        if not getattr(usuario, "ver_adulto", False):
            qs = qs.filter(adulta=False)
        return qs

    def se_buscan(self):
        """Las que ahora mismo nadie traduce: sin capítulos, o abandonadas por todos sus grupos."""
        dejada = Traduccion.objects.filter(
            grupo=OuterRef("grupo"), novela=OuterRef("novela"), estado=Traduccion.Estado.DEJADA)
        vivos = Lanzamiento.objects.filter(
            ~Exists(dejada), novela=OuterRef("pk"), revision=Moderado.Revision.PUBLICADO)
        return self.filter(revision=Moderado.Revision.PUBLICADO, traduccion_completa=False).exclude(
            origen=Novela.Origen.ESPANOL).filter(Q(num_lanzamientos=0) | ~Exists(vivos))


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
    pedidos = models.PositiveIntegerField(editable=False, default=0, db_index=True)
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


class Traduccion(models.Model):
    """Cómo lleva un grupo una novela. Sin fila, se entiende que está en marcha."""

    class Estado(models.TextChoices):
        ACTIVA = "activa", "En marcha"
        PAUSA = "pausa", "En pausa"
        COMPLETA = "completa", "Completa"
        DEJADA = "dejada", "Abandonada"
        LICENCIADA = "licenciada", "Retirada por licencia"
        PREVISTA = "prevista", "En preparación"  # aún sin capítulos: el grupo dice que la va a traducir

    grupo = models.ForeignKey(Grupo, models.CASCADE, related_name="traducciones")
    novela = models.ForeignKey(Novela, models.CASCADE, related_name="traducciones")
    estado = models.CharField(max_length=10, choices=Estado, default=Estado.ACTIVA)
    alias = models.CharField(
        "cómo la llamas en tu web", max_length=200, blank=True,
        help_text="Si en los títulos de tus entradas usas otro nombre o unas siglas, ponlos aquí "
        "separados por comas. Sirve para reconocer los capítulos automáticos.")
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "traducción"
        verbose_name_plural = "traducciones"
        constraints = [models.UniqueConstraint(fields=["grupo", "novela"], name="una_por_grupo_y_novela")]

    def __str__(self):
        return f"{self.novela} por {self.grupo}: {self.get_estado_display()}"


    @classmethod
    def en_preparacion(cls):
        """Un anuncio de hace dos meses sin ningún capítulo ya no cuenta."""
        return cls.objects.filter(
            estado=cls.Estado.PREVISTA, grupo__revision=Moderado.Revision.PUBLICADO,
            actualizado__gte=timezone.now() - timedelta(days=60)).select_related("grupo")


class Peticion(models.Model):
    """Un lector quiere que alguien traduzca esta novela."""

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, related_name="peticiones")
    novela = models.ForeignKey(Novela, models.CASCADE, related_name="peticiones")
    creado = models.DateTimeField(default=timezone.now)
    cumplida = models.DateTimeField(null=True, db_index=True)

    class Meta:
        verbose_name = "petición"
        verbose_name_plural = "peticiones"
        constraints = [models.UniqueConstraint(fields=["usuario", "novela"], name="una_peticion_por_novela")]

    def __str__(self):
        return f"{self.usuario} pide {self.novela}"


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
    # Lo retiró el propio grupo y puede recuperarlo. Lo que retira el equipo, no.
    retirado_grupo = models.BooleanField(editable=False, default=False)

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


class ClicDia(models.Model):
    """Lectores que se mandaron a la web de un grupo, por novela y día."""

    grupo = models.ForeignKey(Grupo, models.CASCADE, related_name="clics_dia")
    novela = models.ForeignKey(Novela, models.CASCADE, related_name="+")
    dia = models.DateField(db_index=True)
    total = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["grupo", "novela", "dia"], name="clics_una_fila_por_dia")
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


class Canal(models.Model):
    """Un canal de Discord donde se anuncian capítulos: el del sitio (sin grupo) o el de un grupo.

    Quien tenga la dirección puede escribir en el canal: no se vuelve a mostrar ni está en la trastienda."""

    grupo = models.OneToOneField(Grupo, models.CASCADE, null=True, blank=True, related_name="canal")
    url = models.URLField(max_length=300)
    adultas = models.BooleanField(default=False)
    activo = models.BooleanField(default=True)
    fallo = models.CharField(max_length=200, blank=True)
    ultimo = models.DateTimeField(null=True)

    class Meta:
        verbose_name = "canal de Discord"
        verbose_name_plural = "canales de Discord"

    def __str__(self):
        return f"Discord de {self.grupo or settings.NOMBRE_SITIO}"


class PorAnunciar(models.Model):
    canal = models.ForeignKey(Canal, models.CASCADE, related_name="cola")
    lanzamiento = models.ForeignKey(Lanzamiento, models.CASCADE, related_name="+")
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["canal", "lanzamiento"], name="un_anuncio_por_canal")]
