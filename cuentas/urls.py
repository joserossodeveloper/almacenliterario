from django.contrib.auth import views as auth
from django.urls import path

from . import views as v

urlpatterns = [
    path("entrar/", v.Entrar.as_view(), name="entrar"),
    path("salir/", auth.LogoutView.as_view(), name="salir"),
    path("registro/", v.registro, name="registro"),
    path("clave/", auth.PasswordChangeView.as_view(success_url="/cuenta/ajustes/"),
         name="password_change"),
    path("recuperar/", v.Recuperar.as_view(), name="password_reset"),
    path("recuperar/enviado/", auth.PasswordResetDoneView.as_view(), name="password_reset_done"),
    path("recuperar/<uidb64>/<token>/", auth.PasswordResetConfirmView.as_view(),
         name="password_reset_confirm"),
    path("recuperar/listo/", auth.PasswordResetCompleteView.as_view(),
         name="password_reset_complete"),
    path("estante/", v.mi_estante, name="mi_estante"),
    path("para-ti/", v.para_ti, name="para_ti"),
    path("resumen/", v.resumen, name="resumen"),
    path("estante/lote/", v.estante_lote, name="estante_lote"),
    path("estante/apuntes/<int:pk>/", v.apuntes, name="apuntes"),
    path("estante/historial/", v.historial, name="historial"),
    path("estante/exportar/", v.exportar, name="exportar"),
    path("estante/importar/", v.importar, name="importar"),
    path("correo/enviar/", v.reenviar_correo, name="reenviar_correo"),
    path("correo/<str:ficha>/", v.confirmar_correo, name="confirmar_correo"),
    path("avisos/", v.notificaciones, name="notificaciones"),
    path("siguiendo/", v.siguiendo, name="siguiendo"),
    path("filtros/", v.filtros, name="filtros"),
    path("ajustes/", v.ajustes, name="ajustes"),
    path("borrar/", v.borrar_cuenta, name="borrar_cuenta"),
    path("lector/<str:username>/", v.perfil, name="perfil"),
]
