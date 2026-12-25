#!/bin/bash
# Pone al día el sitio, Django, la base de datos y el servidor web, con copia antes.
# Úsalo una vez al mes, o cuando haya cambios:  sudo bash /opt/almacenliterario/actualizar.sh
set -euo pipefail

actualizar() {
  cd "$(dirname "$(readlink -f "$0")")"
  echo "== Copia de seguridad"
  docker compose exec -T copias bash /copia.sh
  echo "== Descargo la versión nueva"
  git pull --ff-only
  # Sin --no-cache, Docker reutilizaría el Django de la última vez y no llegarían los parches.
  docker compose build --pull --no-cache
  docker compose pull --quiet --ignore-buildable
  echo "== Arranco"
  if ! docker compose up -d --wait --wait-timeout 300; then
    docker compose logs --tail 30 web
    echo "No arrancó. Tus datos están a salvo en la carpeta copias/." >&2
    exit 1
  fi
  docker image prune -f --filter "label=com.docker.compose.project=$(docker compose config --format json |
    sed -n 's/^  "name": "\(.*\)",$/\1/p')" >/dev/null
  echo "Listo. Django $(docker compose exec -T web python -c 'import django; print(django.__version__)')"
}

actualizar; exit  # en una función: así «git pull» puede cambiar este archivo mientras corre
