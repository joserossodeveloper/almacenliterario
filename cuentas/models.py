from django.contrib.auth.models import AbstractUser
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.urls import reverse


class Usuario(AbstractUser):
    email = models.EmailField("correo", unique=True)
    presentacion = models.TextField("sobre ti", blank=True, max_length=600)
    estante_publico = models.BooleanField("mi estante es público", default=True)
    ver_adulto = models.BooleanField("mostrar novelas para adultos (soy mayor de 18)", default=False)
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
    def nuevos(self):
        """Capítulos publicados por delante del lector."""
        if self.estado == self.Estado.DEJADA or self.novela.ultimo_capitulo is None:
            return 0
        return max(0, int(self.novela.ultimo_capitulo - self.capitulo))
