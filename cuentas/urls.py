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
    path("ajustes/", v.ajustes, name="ajustes"),
    path("borrar/", v.borrar_cuenta, name="borrar_cuenta"),
    path("lector/<str:username>/", v.perfil, name="perfil"),
]
