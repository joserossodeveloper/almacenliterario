from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.urls import reverse


class Usuario(AbstractUser):
    email = models.EmailField("correo", unique=True)
    correo_verificado = models.BooleanField("correo confirmado", default=False)
    presentacion = models.TextField("sobre ti", blank=True, max_length=600)
    estante_publico = models.BooleanField("mi estante es público", default=True)
    ver_adulto = models.BooleanField("mostrar novelas para adultos (soy mayor de 18)", default=False)
    # Filtros de Novedades: lo que este lector no quiere ver.
    ocultar_leidos = models.BooleanField("ocultar los capítulos que ya leí", default=False)
    ocultar_origenes = models.JSONField("orígenes", default=list, blank=True)
    ocultar_generos = models.ManyToManyField(
        "catalogo.Genero", blank=True, related_name="+", verbose_name="géneros")
    ocultar_grupos = models.ManyToManyField(
        "catalogo.Grupo", blank=True, related_name="+", verbose_name="grupos")
    ocultar_novelas = models.ManyToManyField(
        "catalogo.Novela", blank=True, related_name="+", verbose_name="novelas")
    sin_anuncios = models.BooleanField(
        "sin anuncios", default=False, help_text="Para colaboradores o donantes."
    )
    confiable = models.BooleanField(
        "colaborador de confianza", default=False,
        help_text="Lo que envía se publica sin pasar por revisión.",
    )

    class Meta:
        verbose_name = "usuario"

    def get_absolute_url(self):
        return reverse("perfil", args=[self.username])

    @property
    def publica_directo(self):
        return self.is_staff or self.confiable


class Entrada(models.Model):
    """Una novela en el estante de un lector: estado, avance y nota."""

    class Estado(models.TextChoices):
        LEYENDO = "leyendo", "Leyendo"
        PENDIENTE = "pendiente", "Por leer"
        PAUSA = "pausa", "En pausa"
        TERMINADA = "terminada", "Terminada"
        DEJADA = "dejada", "Abandonada"

    usuario = models.ForeignKey(Usuario, models.CASCADE, related_name="entradas")
    novela = models.ForeignKey("catalogo.Novela", models.CASCADE, related_name="entradas")
    estado = models.CharField(max_length=10, choices=Estado, default=Estado.LEYENDO)
    capitulo = models.DecimalField(
        "capítulo", max_digits=7, decimal_places=1, default=0, validators=[MinValueValidator(0)]
    )
    nota = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    etiquetas = models.CharField(
        "mis etiquetas", max_length=200, blank=True, help_text="Separadas por comas. Solo las ves tú.")
    apuntes = models.TextField("mis apuntes", max_length=1000, blank=True, help_text="Solo los ves tú.")
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "entrada del estante"
        verbose_name_plural = "entradas del estante"
        ordering = ["-actualizado"]
        constraints = [
            models.UniqueConstraint(fields=["usuario", "novela"], name="una_entrada_por_novela")
        ]

    def __str__(self):
        return f"{self.usuario} · {self.novela}"

    @property
    def lista_etiquetas(self):
        return [e.strip() for e in self.etiquetas.split(",") if e.strip()]

    @property
    def nuevos(self):
        """Capítulos publicados por delante del lector."""
        if self.estado == self.Estado.DEJADA or self.novela.ultimo_capitulo is None:
            return 0
        return max(0, int(self.novela.ultimo_capitulo - self.capitulo))


class Historial(models.Model):
    """Cada cambio de capítulo, para que el lector vea qué leyó y cuándo."""

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, related_name="historial")
    novela = models.ForeignKey("catalogo.Novela", models.CASCADE, related_name="+")
    desde = models.DecimalField(max_digits=7, decimal_places=1)
    hasta = models.DecimalField(max_digits=7, decimal_places=1)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-creado", "-id"]
        indexes = [models.Index(fields=["usuario", "-creado"])]


class Seguimiento(models.Model):
    """Un lector sigue a un grupo o a un autor (uno de los dos)."""

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, related_name="seguimientos")
    grupo = models.ForeignKey(
        "catalogo.Grupo", models.CASCADE, null=True, blank=True, related_name="seguidores")
    persona = models.ForeignKey(
        "catalogo.Persona", models.CASCADE, null=True, blank=True, related_name="seguidores")
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-creado"]
        constraints = [
            models.UniqueConstraint(fields=["usuario", "grupo"], name="seguir_grupo_una_vez"),
            models.UniqueConstraint(fields=["usuario", "persona"], name="seguir_autor_una_vez"),
            models.CheckConstraint(
                condition=models.Q(grupo=None, persona__isnull=False)
                | models.Q(grupo__isnull=False, persona=None), name="grupo_o_autor"),
        ]


class Notificacion(models.Model):
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.CASCADE, related_name="notificaciones")
    # Identifica el hecho, para no avisar dos veces de lo mismo.
    clave = models.CharField(max_length=120)
    texto = models.CharField(max_length=500)
    url = models.CharField(max_length=300)
    leida = models.BooleanField(default=False)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-creado", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["usuario", "clave"], name="un_aviso_por_hecho")
        ]
