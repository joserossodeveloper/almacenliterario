from django.contrib import admin
from django.utils.html import format_html

from .models import (
    Aviso, Etiqueta, Genero, Grupo, Lanzamiento, Lista, Miembro, Novela, Persona, Relacion, Resena,
    SolicitudGrupo, Traduccion,
)
from .permisos import apuntar


@admin.action(description="Publicar lo seleccionado")
def publicar(modeladmin, request, queryset):
    _revisar(modeladmin, request, queryset, "publicado")


@admin.action(description="Rechazar lo seleccionado")
def rechazar(modeladmin, request, queryset):
    _revisar(modeladmin, request, queryset, "rechazado")


def _revisar(modeladmin, request, queryset, revision):
    # Uno a uno y no con update(), para que se recalculen los contadores.
    cambian = [obj for obj in queryset if obj.revision != revision]
    for obj in cambian:
        obj.revision = revision
        obj.save()
    if cambian:
        apuntar(request.user, "publicó" if revision == "publicado" else "rechazó", *cambian)
    modeladmin.message_user(request, f"{len(cambian)} marcados como {revision}.")


publicar.allowed_permissions = rechazar.allowed_permissions = ("change",)


class ModeradoAdmin(admin.ModelAdmin):
    actions = [publicar, rechazar]
    raw_id_fields = ["enviado_por"]
    date_hierarchy = "creado"


class RelacionEnLinea(admin.TabularInline):
    model = Relacion
    fk_name = "origen"
    extra = 0
    autocomplete_fields = ["destino"]


@admin.register(Novela)
class NovelaAdmin(ModeradoAdmin):
    list_display = ["titulo", "revision", "origen", "tipo", "num_lanzamientos", "lectores", "creado"]
    list_filter = ["revision", "origen", "tipo", "estado", "adulta", "generos"]
    search_fields = ["titulo", "otros_titulos", "busqueda"]
    autocomplete_fields = ["autores", "artistas", "etiquetas"]
    filter_horizontal = ["generos"]
    inlines = [RelacionEnLinea]


@admin.register(Lanzamiento)
class LanzamientoAdmin(ModeradoAdmin):
    list_display = ["__str__", "grupo", "revision", "enlace", "fecha", "clics", "enviado_por"]
    list_filter = ["revision", "en_novedades", "grupo"]
    list_select_related = ["novela", "grupo", "enviado_por"]
    search_fields = ["novela__titulo", "grupo__nombre", "url"]
    autocomplete_fields = ["novela", "grupo"]

    @admin.display(description="enlace")
    def enlace(self, obj):
        return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">{}</a>',
                           obj.url, obj.url[:50])


class MiembroEnLinea(admin.TabularInline):
    model = Miembro
    extra = 0
    raw_id_fields = ["usuario"]


@admin.register(Traduccion)
class TraduccionAdmin(admin.ModelAdmin):
    list_display = ["novela", "grupo", "estado", "actualizado"]
    list_filter = ["estado"]
    search_fields = ["novela__titulo", "grupo__nombre"]
    autocomplete_fields = ["novela", "grupo"]


@admin.register(SolicitudGrupo)
class SolicitudGrupoAdmin(admin.ModelAdmin):
    """Solo para consultar: aceptar o rechazar se hace en el panel, que avisa y da la cuenta."""

    list_display = ["grupo", "usuario", "estado", "codigo_visto", "creado"]
    list_filter = ["estado"]
    readonly_fields = ["grupo", "usuario", "prueba", "codigo_visto", "estado", "creado"]

    def has_add_permission(self, request):
        return False


@admin.register(Grupo)
class GrupoAdmin(ModeradoAdmin):
    list_display = ["nombre", "web", "revision", "feed", "feed_directo", "creado"]
    readonly_fields = ["feed_leido", "feed_estado"]
    inlines = [MiembroEnLinea]
    list_filter = ["revision"]
    search_fields = ["nombre"]


@admin.register(Genero, Etiqueta, Persona)
class NombreAdmin(admin.ModelAdmin):
    search_fields = ["nombre"]
    list_display = ["nombre", "slug"]


@admin.register(Resena)
class ResenaAdmin(admin.ModelAdmin):
    list_display = ["novela", "usuario", "nota", "spoiler", "oculta", "creado"]
    list_editable = ["oculta"]
    list_filter = ["oculta", "nota"]
    list_select_related = ["novela", "usuario"]
    search_fields = ["texto", "usuario__username", "novela__titulo"]
    raw_id_fields = ["novela", "usuario"]


@admin.register(Lista)
class ListaAdmin(admin.ModelAdmin):
    list_display = ["titulo", "usuario", "publica", "actualizado"]
    search_fields = ["titulo", "usuario__username"]
    raw_id_fields = ["usuario"]


@admin.register(Aviso)
class AvisoAdmin(admin.ModelAdmin):
    list_display = ["motivo", "pagina", "usuario", "resuelto", "creado"]
    list_editable = ["resuelto"]
    list_filter = ["resuelto", "motivo"]
    raw_id_fields = ["usuario"]
