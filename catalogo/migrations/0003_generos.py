from django.db import migrations
from django.utils.text import slugify

GENEROS = {
    "Acción": "Combates, persecuciones y peligro constante.",
    "Artes marciales": "Escuelas, técnicas y maestros.",
    "Aventura": "Viajes y descubrimientos lejos de casa.",
    "Ciencia ficción": "Futuros, máquinas y mundos posibles.",
    "Comedia": "Para reírse.",
    "Cultivo": "Xianxia y xuanhuan: ascender hasta la inmortalidad.",
    "Deportes": "Entrenamiento, rivales y competiciones.",
    "Drama": "Conflictos que dejan huella.",
    "Fantasía": "Magia, criaturas y reinos inventados.",
    "Harén": "Un protagonista y varios intereses amorosos.",
    "Histórico": "Ambientadas en el pasado o en cortes imperiales.",
    "Horror": "Miedo, monstruos y cosas que no deberían moverse.",
    "Mechas": "Robots gigantes y quienes los pilotan.",
    "Misterio": "Crímenes, secretos y pistas.",
    "Psicológico": "Lo que ocurre dentro de la cabeza.",
    "Recuentos de la vida": "Lo cotidiano, contado despacio.",
    "Romance": "Historias de amor.",
    "Sistema y videojuegos": "Niveles, misiones y mundos con reglas de juego.",
    "Sobrenatural": "Fantasmas, espíritus y poderes.",
    "Tragedia": "No todas acaban bien.",
    "Vida escolar": "Aulas, clubes y exámenes.",
    "BL": "Romance entre hombres.",
    "GL": "Romance entre mujeres.",
}


def crear(apps, _):
    Genero = apps.get_model("catalogo", "Genero")
    for nombre, texto in GENEROS.items():
        Genero.objects.get_or_create(
            slug=slugify(nombre), defaults={"nombre": nombre, "descripcion": texto})


class Migration(migrations.Migration):
    dependencies = [("catalogo", "0002_initial")]
    operations = [migrations.RunPython(crear, migrations.RunPython.noop)]
