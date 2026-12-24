from django import forms
from django.contrib.auth.forms import UserCreationForm

from catalogo.forms import Trampa

from .models import Usuario


class RegistroForm(Trampa, UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = Usuario
        fields = ["username", "email"]

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if Usuario.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Ya hay una cuenta con ese correo.")
        return email


class AjustesForm(forms.ModelForm):
    class Meta:
        model = Usuario
        fields = ["email", "presentacion", "estante_publico", "ver_adulto"]
        widgets = {"presentacion": forms.Textarea(attrs={"rows": 4})}

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if Usuario.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Ya hay una cuenta con ese correo.")
        return email


class BorrarCuentaForm(forms.Form):
    clave = forms.CharField(label="Tu contraseña", widget=forms.PasswordInput)

    def __init__(self, *args, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario

    def clean_clave(self):
        if not self.usuario.check_password(self.cleaned_data["clave"]):
            raise forms.ValidationError("Esa no es tu contraseña.")
        return ""
