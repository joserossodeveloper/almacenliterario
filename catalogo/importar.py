"""Lectura de listas y hojas de cálculo que suben los lectores y el equipo."""
import csv
import io
import re
from decimal import Decimal

from .feeds import _limpio
from .models import Genero, Novela, normalizar

LINEA = re.compile(r"^(.*?)[\s,;|:–-]*(?:\b(?:c|ch|cap|capitulo|capítulo|chapter)\.?\s*)?(\d{1,5}(?:[.,]\d)?)\s*$", re.I)


def texto_de(archivo):
    datos = archivo.read()
    try:
        return datos.decode("utf-8-sig")
    except UnicodeDecodeError:
        return datos.decode("cp1252", errors="replace")  # Excel en Windows


def filas_csv(texto):
    """Lista de diccionarios, con las cabeceras sin acentos ni mayúsculas."""
    cabecera = texto.split("\n", 1)[0]
    separador = max(",;\t", key=cabecera.count)
    filas = csv.reader(io.StringIO(texto, newline=""), delimiter=separador)
    nombres = [normalizar(c).replace(" ", "_") for c in next(filas, [])]
    return [dict(zip(nombres, (v.strip() for v in f))) for f in filas if any(v.strip() for v in f)]


def capitulo(valor):
    m = re.fullmatch(r"\s*(\d{1,5}(?:[.,]\d)?)\s*", str(valor or ""))
    return Decimal(m[1].replace(",", ".")) if m else Decimal(0)


def leer_estante(texto):
    """[(título, capítulo, datos)] desde el CSV que exportamos o desde líneas sueltas."""
    if re.match(r'\ufeff?"?novela"?[,;\t]', texto, re.I):
        return [(f.get("novela", "").removeprefix("'"), capitulo(f.get("capitulo")), f)
                for f in filas_csv(texto.lstrip("\ufeff"))]
    return [(l.strip(), None, {}) for l in texto.splitlines() if l.strip()]


def casar_estante(filas, novelas):
    """Une cada fila con una novela por título exacto (sin acentos ni signos)."""
    indice = {}
    for n in novelas.only("pk", "titulo", "otros_titulos"):
        for t in [*n.lista_otros_titulos, n.titulo]:
            indice[_limpio(t)] = n
    halladas, perdidas = {}, []
    for titulo, cap, datos in filas:
        n = indice.get(_limpio(titulo))
        if not n and cap is None and (m := LINEA.match(titulo)):
            titulo, cap = m[1], capitulo(m[2])
            n = indice.get(_limpio(titulo))
        if n:
            halladas[n.pk] = (n, cap or Decimal(0), datos)
        elif titulo:
            perdidas.append(titulo[:120])
    return list(halladas.values()), perdidas


COLUMNAS = ["titulo", "otros_titulos", "autores", "sinopsis", "tipo", "origen", "anio", "estado",
            "capitulos_origen", "traduccion_completa", "adulta", "generos", "etiquetas"]
EJEMPLO = ["Título de ejemplo", "Example Title | Otro nombre", "Nombre del autor",
           "La sinopsis, con tus palabras.", "Novela web", "China", "2021", "En curso", "350", "no", "no",
           "Acción, Fantasía", "reencarnación, academia"]


def _opcion(valor, opciones, defecto):
    v = normalizar(valor)
    return next((k for k, nombre in opciones if v in (normalizar(k), normalizar(nombre))),
                valor or defecto)


def importar_novelas(texto, usuario):
    """Crea una novela por fila con las mismas comprobaciones que el formulario."""
    from .forms import NovelaForm
    generos = {normalizar(g.nombre): g.pk for g in Genero.objects.all()}
    creadas, errores = 0, []
    for i, f in enumerate(filas_csv(texto), start=2):
        nombre = f.get("titulo") or "sin título"
        pedidos = [g.strip() for g in f.get("generos", "").split(",") if g.strip()]
        raros = [g for g in pedidos if normalizar(g) not in generos]
        if raros:
            errores.append((i, nombre, f"Género desconocido: {', '.join(raros)}"))
            continue
        form = NovelaForm({
            "titulo": f.get("titulo", ""), "sinopsis": f.get("sinopsis", ""),
            "otros_titulos": "\n".join(t.strip() for t in f.get("otros_titulos", "").split("|")),
            "nombres_autores": f.get("autores", ""), "nombres_etiquetas": f.get("etiquetas", ""),
            "tipo": _opcion(f.get("tipo", ""), Novela.Tipo.choices, "web"),
            "origen": _opcion(f.get("origen", ""), Novela.Origen.choices, "zh"),
            "estado": _opcion(f.get("estado", ""), Novela.EstadoOrigen.choices, "curso"),
            "anio": f.get("anio") or f.get("ano", ""), "capitulos_origen": f.get("capitulos_origen", ""),
            "traduccion_completa": normalizar(f.get("traduccion_completa", "")) in ("si", "1", "true"),
            "adulta": normalizar(f.get("adulta", "")) in ("si", "1", "true"),
            "generos": [generos[normalizar(g)] for g in pedidos],
        })
        if form.is_valid():
            form.instance.enviado_por = usuario
            form.save()
            creadas += 1
        else:
            detalle = "; ".join(
                f"{form.fields[c].label if c in form.fields else ''}: {e[0]}" for c, e in form.errors.items())
            errores.append((i, nombre, detalle))
    return creadas, errores
