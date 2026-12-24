from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.urls import include, path

from anuncios.views import ads_txt
from catalogo.sitemaps import MAPAS
from catalogo.views import robots, salud
from config.privado import acceso

admin.site.site_header = "almacenliterario · trastienda"
admin.site.site_title = "Trastienda"
admin.site.index_title = "Administración"

urlpatterns = [
    path("trastienda/", admin.site.urls),
    path("cuenta/", include("cuentas.urls")),
    path("sitemap.xml", sitemap, {"sitemaps": MAPAS}, name="sitemap"),
    path("acceso/", acceso),
    path("salud/", salud),
    path("robots.txt", robots, name="robots"),
    path("ads.txt", ads_txt, name="ads_txt"),
    path("", include("catalogo.urls")),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
