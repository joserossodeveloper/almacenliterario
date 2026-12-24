#!/bin/bash
# Instala o actualiza almacenliterario en un servidor Ubuntu o Debian.
#   sudo bash instalar.sh [dominio]
set -euo pipefail
REPO=${REPO:-https://github.com/joserossodeveloper/almacenliterario}
DIR=${DIR:-/opt/almacenliterario}

di() { printf '\n\033[1;32m%s\033[0m\n' "$*"; }
ojo() { printf '\033[1;33m%s\033[0m\n' "$*"; }
fin() { printf '\033[1;31m%s\033[0m\n' "$*" >&2; exit 1; }
sigo() { local r; read -rp "$1 [s/N] " r; [[ ${r,,} == s || ${r,,} == si || ${r,,} == sí ]]; }
poner() { # poner CLAVE valor: la cambia o la añade en .env
  if grep -q "^$1=" .env; then sed -i "s|^$1=.*|$1=$2|" .env; else echo "$1=$2" >> .env; fi
}

[[ $EUID -eq 0 ]] || fin "Ejecútalo con sudo: sudo bash instalar.sh"
command -v apt-get >/dev/null || fin "Este instalador es para Ubuntu o Debian."

# --- dominio ---
actual=$(sed -n 's/^DOMINIO=//p' "$DIR/.env" 2>/dev/null || true)
dominio=${1:-}
[[ -n $dominio ]] || read -rp "Dominio o subdominio${actual:+ [$actual]}: " dominio
dominio=${dominio:-$actual}
dominio=${dominio#http*://}; dominio=${dominio%%/*}; dominio=${dominio,,}
[[ $dominio =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$ ]] ||
  fin "«$dominio» no es un dominio válido. Hace falta uno: con la IP sola no hay HTTPS."

mia=$(curl -4fsS --max-time 8 https://api.ipify.org || true)
suya=$(getent ahostsv4 "$dominio" | awk 'NR==1{print $1}' || true)
[[ -n $suya ]] || fin "$dominio todavía no apunta a ningún sitio. Crea en tu proveedor de dominio un registro A hacia ${mia:-la IP de este servidor} y vuelve en unos minutos."
if [[ -n $mia && $suya != "$mia" ]]; then
  ojo "$dominio apunta a $suya y este servidor es $mia. Es normal si usas la nube naranja de Cloudflare; si no, corrige el registro A."
  sigo "¿Continuar de todos modos?" || exit 1
fi

# --- ¿hay ya otra web? ---
ocupa() { ss -Hltnp "( sport = :80 or sport = :443 )" | grep -oP '\(\("\K[^"]+' | sort -u | paste -sd' '; }
propio() { [[ -f $DIR/compose.yaml ]] && (cd "$DIR" && docker compose ps --status running -q caddy 2>/dev/null | grep . >/dev/null); }
modo=directo
if [[ -f $DIR/.env ]] && grep -q '^COMPOSE_FILE=.*proxy' "$DIR/.env"; then
  modo=nginx
elif quien=$(ocupa); [[ -n $quien ]] && ! propio; then
  [[ $quien == nginx ]] || fin "Los puertos 80/443 los usa otro programa ($quien). No he tocado nada. Pasa este mensaje a quien te ayuda con la instalación."
  modo=nginx
fi
if [[ $modo == nginx ]]; then
  conf=/etc/nginx/conf.d/almacenliterario.conf
  todo=$(nginx -T 2>/dev/null) || fin "La configuración de nginx ya tiene errores (mira: nginx -t). No he tocado nada."
  usados=$(awk -v propio="$conf" '/^# configuration file /{f=$4; sub(/:$/,"",f)} f!=propio' <<<"$todo" |
    sed 's/#.*//' | tr '\n' ' ' | grep -oE '\bserver_name\s+[^;]+' | tr -s ' \t' '\n' || true)
  if grep -qxF -- "$dominio" <<<"$usados"; then
    fin "$dominio ya muestra otra web en este servidor. No he tocado nada. Usa un subdominio libre, por ejemplo libros.$dominio, con su registro A."
  fi
  di "Este servidor ya tiene webs con nginx: añado esta al lado, sin tocar las demás."
fi

# --- programas ---
apt-get update -qq
apt-get install -y -qq git curl ca-certificates openssl >/dev/null
if ! docker compose version >/dev/null 2>&1; then
  di "Instalo Docker desde su web oficial (get.docker.com)"
  curl -fsSL https://get.docker.com -o /tmp/instalar-docker.sh
  sh /tmp/instalar-docker.sh >/dev/null
fi

# --- código y claves ---
if [[ -d $DIR/.git ]]; then
  di "Actualizo $DIR"; git -C "$DIR" pull --ff-only -q
else
  di "Descargo el sitio en $DIR"; git clone -q "$REPO" "$DIR"
fi
cd "$DIR"
if [[ ! -f .env ]]; then
  (umask 077; cp .env.ejemplo .env)
  poner SECRET_KEY "$(openssl rand -hex 50)"
  poner POSTGRES_PASSWORD "$(openssl rand -hex 24)"
  if sigo "¿Dejar el sitio privado, solo con clave, mientras lo pruebas?"; then
    poner CLAVE_PRIVADA "$(openssl rand -hex 4)"
  fi
fi
chmod 600 .env
poner DOMINIO "$dominio"
if [[ $modo == nginx ]]; then
  poner COMPOSE_FILE compose.yaml:compose.proxy.yaml
  PUERTO=$(sed -n 's/^PUERTO_INTERNO=//p' .env)
  if [[ -z $PUERTO ]]; then
    PUERTO=8090
    while [[ -n $(ss -Hltn "( sport = :$PUERTO )") ]]; do PUERTO=$((PUERTO + 1)); done
    poner PUERTO_INTERNO "$PUERTO"
  fi
fi

di "Preparo y arranco el sitio (la primera vez, unos minutos)"
if ! docker compose up -d --build --wait --wait-timeout 300; then
  docker compose logs --tail 30 web
  fin "El sitio no arrancó. Copia lo de arriba para ver qué pasó."
fi

if [[ $modo == nginx ]]; then
  if [[ ! -f $conf ]] || ! grep -q "server_name $dominio;" "$conf"; then
    [[ -f $conf ]] && cp "$conf" "$conf.anterior"
    ipv6=; [[ -s /proc/net/if_inet6 ]] && ipv6="    listen [::]:80;"
    cat > "$conf" <<N
server {
    listen 80;
$ipv6
    server_name $dominio;
    client_max_body_size 5m;
    location / {
        proxy_pass http://127.0.0.1:$PUERTO;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$remote_addr;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }
}
N
    if ! nginx -t 2>/tmp/nginx-prueba; then
      rm "$conf"; [[ -f $conf.anterior ]] && mv "$conf.anterior" "$conf"
      cat /tmp/nginx-prueba; fin "nginx no aceptó la configuración y la he retirado. Tus otras webs siguen igual."
    fi
    nginx -s reload
  fi
  if ! grep -q ssl_certificate "$conf"; then
    di "Pido el certificado HTTPS para $dominio"
    command -v certbot >/dev/null || apt-get install -y -qq certbot python3-certbot-nginx >/dev/null
    certbot --nginx -d "$dominio" --redirect ||
      fin "No se pudo sacar el certificado. Cuando el dominio apunte aquí, repite: sudo bash instalar.sh $dominio"
  fi
elif command -v ufw >/dev/null && ufw status | grep '^Status: active' >/dev/null; then
  ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null
fi

if ! docker compose exec -T web python manage.py shell -v0 -c \
  "import sys; from cuentas.models import Usuario as U; sys.exit(not U.objects.filter(is_superuser=True).exists())"; then
  di "Crea tu usuario administrador"
  docker compose exec web python manage.py createsuperuser
fi

di "Listo: https://$dominio"
clave=$(sed -n 's/^CLAVE_PRIVADA=//p' .env)
if [[ -n $clave ]]; then
  echo "Clave para entrar: $clave"
  echo "Para abrirlo al público: borra esa clave en $DIR/.env y ejecuta: cd $DIR && sudo docker compose up -d"
fi
echo "Panel: https://$dominio/panel/ · Copias diarias: $DIR/copias"
curl -fsS -o /dev/null --max-time 20 "https://$dominio/" 2>/dev/null ||
  ojo "Aún no responde por HTTPS. El certificado puede tardar un minuto; si sigue así, revisa que el proveedor del VPS tenga abiertos los puertos 80 y 443."
