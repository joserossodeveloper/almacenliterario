from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import Usuario


@admin.register(Usuario)
class UsuarioAdmin(UserAdmin):
    list_display = ["username", "email", "confiable", "sin_anuncios", "is_staff", "date_joined"]
    list_filter = ["confiable", "sin_anuncios", "is_staff", "is_active"]
    fieldsets = UserAdmin.fieldsets + (
        ("almacenliterario", {"fields": [
            "correo_verificado", "confiable", "sin_anuncios", "presentacion", "estante_publico", "ver_adulto"]}),
    )
    add_fieldsets = (
        (None, {"classes": ["wide"], "fields": ["username", "email", "password1", "password2"]}),
    )
