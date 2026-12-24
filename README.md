# almacenliterario

Índice de novelas traducidas al español: fichas, capítulos enlazados a la web de cada grupo,
estante personal, reseñas, listas, clasificación y publicidad. Hecho con Django.

## Probarlo en tu PC

Con [Python](https://www.python.org/downloads/) 3.10 o posterior instalado, desde esta carpeta:

```bash
python probar.py
```

Instala todo, crea novelas de ejemplo y te pide un usuario administrador. O paso a paso:

```bash
python -m venv .venv
source .venv/bin/activate        # en Windows: .venv\Scripts\activate
pip install -r requirements.txt
export DEBUG=1                   # en Windows (PowerShell): $env:DEBUG=1
python manage.py migrate
python manage.py datos_demo      # opcional: novelas inventadas
python manage.py createsuperuser
python manage.py runserver
```

Abre <http://localhost:8000>. El panel de administración está en `/trastienda/`.
Pruebas: `DEBUG=1 python manage.py test --parallel`.

## Publicarlo

En un servidor con Docker y el dominio apuntando a él:

```bash
cp .env.ejemplo .env             # y rellénalo
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```

Caddy saca el certificado HTTPS. Haz copias de los volúmenes `base` y `datos` (portadas).
Cuando HTTPS lleve unos días bien, sube `HSTS_SEGUNDOS` a `31536000`.

## Día a día

- **Panel** (`/panel/`): publica o rechaza lo pendiente con un toque, atiende avisos, mira cómo va
  el sitio y qué novelas busca la gente que aún no tienes.
- **Capítulos automáticos:** en Trastienda → Grupos, pon el feed de la web del grupo (en WordPress,
  su dirección más `/feed/`), con su permiso. Los capítulos llegan como pendientes; cuando veas que
  se reconocen bien, marca «publicar sin revisar». Si un título no se reconoce, añade a la novela
  ese nombre en «otros títulos». Con Docker se lee cada media hora; en tu PC, desde el panel o con
  `python manage.py traer_capitulos`.
- **Cargar una novela con muchos capítulos:** en «Añadir capítulo», rellena «Hasta el capítulo» y
  pon `{n}` en el enlace donde va el número. Se crean todos y en Novedades solo sale el último.
  La opción aparece para el equipo y los colaboradores de confianza.
- **Colaboradores:** marca «colaborador de confianza» en un usuario y lo que envíe se publica solo.
- **Anuncios:** Trastienda → Anuncios (solo superusuarios). Espacios: cabecera, lateral, listado
  y ficha. No salen en fichas para adultos, ni a quien tiene activado el contenido adulto o
  «sin anuncios».

## Actualizar a una versión nueva

Copia los archivos nuevos encima (tu `db.sqlite3`, `media/` y `.env` no se tocan) y arranca como
siempre: la base de datos se pone al día sola.

## Antes de activar la publicidad

- Si tienes visitas de Europa, activa en AdSense el mensaje de consentimiento (CMP certificada).
- Revisa los textos de privacidad, condiciones y derechos en `templates/paginas/`: son una base,
  no asesoría legal.

## Estructura

| Carpeta | Qué hay |
|---|---|
| `catalogo/` | Novelas, capítulos, grupos, reseñas, listas, búsqueda, clasificación |
| `cuentas/` | Usuarios, estante, perfil |
| `anuncios/` | Espacios publicitarios |
| `templates/`, `static/` | Diseño |
