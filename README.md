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

En un servidor Ubuntu o Debian, con el dominio (o subdominio) apuntando a su IP:

```bash
curl -fsSLO https://raw.githubusercontent.com/joserossodeveloper/almacenliterario/main/instalar.sh
sudo bash instalar.sh
```

Pregunta el dominio, instala Docker si falta, crea las claves y te pide un usuario administrador.
Si el servidor ya tiene webs con nginx, añade esta al lado sin tocar las demás. Se puede repetir
sin perder nada. Queda en `/opt/almacenliterario`; los comandos `docker compose` van desde ahí.

Cuando HTTPS lleve unos días bien, añade `HSTS_SEGUNDOS=31536000` al `.env`.

**Modo privado:** con `CLAVE_PRIVADA` en el `.env` solo entra quien sepa la clave, y Google no ve
el sitio. Para abrirlo, déjala vacía y ejecuta `sudo docker compose up -d`.

**Cambiar de dominio:** apunta el nuevo a la IP y ejecuta
`sudo bash instalar.sh nuevo-dominio.com`.

### Copias de seguridad

Cada día se guarda una en la carpeta `copias/` (las 14 últimas). Descárgalas de vez en cuando:
si se pierde el servidor, se pierden con él. Para volver a una copia:

```bash
docker compose stop web tareas
docker compose exec -T db pg_restore -U almacen -d almacen --clean --if-exists < copias/base_FECHA.dump
docker compose run --rm -T --no-deps web tar xz -C /datos < copias/portadas_FECHA.tar.gz
docker compose start web tareas
```

## Día a día

- **Panel** (`/panel/`): publica o rechaza lo pendiente con un toque, atiende avisos, mira cómo va
  el sitio y qué novelas busca la gente que aún no tienes.
- **Importar novelas:** en el panel, descarga la plantilla, rellénala en Excel y súbela.
- **Capítulos automáticos:** en Trastienda → Grupos, pon el feed de la web del grupo (en WordPress,
  su dirección más `/feed/`), con su permiso. Los capítulos llegan como pendientes; cuando veas que
  se reconocen bien, marca «publicar sin revisar». Si un título no se reconoce, añade a la novela
  ese nombre en «otros títulos». Con Docker se lee cada media hora; en tu PC, desde el panel o con
  `python manage.py traer_capitulos`.
- **Peticiones:** en `/peticiones/` los lectores votan qué novelas quieren en español. Salen solas las
  que no tienen capítulos o quedaron abandonadas. Los grupos ven lo más pedido en su cuenta y pueden
  anunciar que preparan una. Con el primer capítulo se avisa a quienes la pidieron.
- **Discord:** en Panel → Discord pegas la dirección de un webhook y los capítulos nuevos salen en tu
  canal, juntos cada cinco minutos. Cada grupo puede conectar también el suyo en Ajustes. En modo
  privado no se anuncia nada. Sin Docker, programa `python manage.py avisar_discord`.
- **Cuentas de grupo:** quien traduce pulsa «Este es mi grupo» en su página (o lo añade nuevo) y la
  petición te sale en el panel. Asegúrate de que es del grupo antes de aceptar: el código en su web
  es buena señal, pero podría estar en un comentario. Desde entonces publica sin revisión los
  capítulos que enlacen **a su propia web**; los que vayan a otra te siguen llegando a ti. También
  confirma lo que envían los lectores en su nombre (a ti te llega si pasan 3 días), conecta su feed,
  dice cómo va cada novela y ve las visitas que le mandas. Un cambio de web lo apruebas tú. Lo que
  retires tú solo vuelve si lo apruebas tú. Para quitar a alguien: Trastienda → Grupos.
  Enseña `/para-grupos/` a los grupos que quieras invitar.
- **Cargar una novela con muchos capítulos:** en «Añadir capítulo», rellena «Hasta el capítulo» y
  pon `{n}` en el enlace donde va el número. Se crean todos y en Novedades solo sale el último.
  La opción aparece para el equipo, los colaboradores de confianza y los grupos con cuenta.
- **Enlaces caídos:** el sitio repasa los capítulos poco a poco; los que ya no existen salen en el panel.
- **Correo:** si configuras `EMAIL_HOST`, los lectores confirman su correo antes de publicar.
- **Equipo:** en Panel → Equipo nombras moderadores con su nombre de usuario. Revisan el panel,
  corrigen fichas y bloquean cuentas; no ven los anuncios ni los usuarios de la Trastienda, no
  nombran a nadie y no pueden borrar novelas ni grupos. Ahí mismo está el registro de quién hizo qué,
  y los lectores que ya envían bien, para darles confianza y dejar de revisarlos. No des a nadie
  «superusuario» en la Trastienda: podría quitarte a ti.
- **Colaboradores:** lo que envía un «colaborador de confianza» se publica solo.
- **Anuncios:** Trastienda → Anuncios (solo superusuarios). Espacios: cabecera, lateral, listado
  y ficha. No salen en fichas para adultos, ni a quien tiene activado el contenido adulto o
  «sin anuncios».

## Actualizar a una versión nueva

En el servidor: `sudo bash /opt/almacenliterario/actualizar.sh`. Hace una copia, trae los cambios y
los parches de seguridad de Django y del resto, y arranca. Úsalo una vez al mes aunque no haya
cambios en el sitio. En tu PC sin Git, copia los archivos
nuevos encima (tu `db.sqlite3`, `media/` y `.env` no se tocan) y arranca como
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
