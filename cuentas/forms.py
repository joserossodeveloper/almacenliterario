from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm

from catalogo.forms import Trampa, separar
from catalogo.models import Genero, Grupo, Novela

from .models import Entrada, Usuario


class RegistroForm(Trampa, UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = Usuario
        fields = ["username", "email"]

    def clean_username(self):
        if "@" in self.cleaned_data["username"]:  # se confundiría con el correo de otra persona
            raise forms.ValidationError("El nombre de usuario no puede llevar @.")
        return super().clean_username()

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if Usuario.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Ya hay una cuenta con ese correo.")
        return email


class EntrarForm(AuthenticationForm):
    error_messages = {**AuthenticationForm.error_messages,
                      "invalid_login": "El usuario o la contraseña no coinciden."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "Usuario o correo"
        self.fields["username"].max_length = 254
        self.fields["username"].widget.attrs["maxlength"] = 254
        self.fields["username"].validators = []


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


class FiltrosForm(forms.ModelForm):
    ocultar_origenes = forms.MultipleChoiceField(
        label="No mostrar novelas de", choices=Novela.Origen.choices, required=False,
        widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = Usuario
        fields = ["ocultar_leidos", "ocultar_origenes", "ocultar_generos", "ocultar_grupos",
                  "ocultar_novelas"]
        labels = {"ocultar_generos": "No mostrar estos géneros",
                  "ocultar_grupos": "No mostrar capítulos de estos grupos",
                  "ocultar_novelas": "Novelas que ocultaste"}
        help_texts = {"ocultar_novelas": "Desmarca una para volver a verla. "
                      "Para ocultar otras, usa «No me interesa» en su ficha."}
        widgets = {c: forms.CheckboxSelectMultiple
                   for c in ("ocultar_generos", "ocultar_grupos", "ocultar_novelas")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["ocultar_generos"].queryset = Genero.objects.all()
        self.fields["ocultar_grupos"].queryset = Grupo.objects.filter(revision="publicado")
        if Grupo.objects.count() > 60:
            self.fields["ocultar_grupos"].widget = forms.SelectMultiple(
                attrs={"size": 10}, choices=self.fields["ocultar_grupos"].choices)
        self.fields["ocultar_novelas"].queryset = self.instance.ocultar_novelas.all()
        if not self.fields["ocultar_novelas"].queryset.exists():
            del self.fields["ocultar_novelas"]


class ApuntesForm(forms.ModelForm):
    class Meta:
        model = Entrada
        fields = ["etiquetas", "apuntes"]
        widgets = {"apuntes": forms.Textarea(attrs={"rows": 5})}

    def clean_etiquetas(self):
        return ", ".join(separar(self.cleaned_data["etiquetas"], 10, 40))
