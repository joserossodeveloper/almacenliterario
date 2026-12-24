from django.contrib import admin

from .models import Anuncio


@admin.register(Anuncio)
class AnuncioAdmin(admin.ModelAdmin):
    list_display = ["nombre", "espacio", "activo", "peso", "desde", "hasta"]
    list_editable = ["activo", "peso"]
    list_filter = ["espacio", "activo"]

    # El código se inserta sin filtrar, así que solo lo toca un superusuario.
    def has_module_permission(self, request):
        return request.user.is_superuser

    has_view_permission = has_add_permission = lambda self, request, obj=None: request.user.is_superuser
    has_change_permission = has_delete_permission = has_view_permission
