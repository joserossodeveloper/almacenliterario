#!/bin/bash
# Copia de la base de datos y las portadas. La usa el servicio «copias».
set -euo pipefail
umask 077
f=$(date +%Y-%m-%d_%H%M)
pg_dump -h db -U almacen -Fc almacen > "/copias/.base_$f"
mv "/copias/.base_$f" "/copias/base_$f.dump"   # solo cuenta si terminó entera
tar czf "/copias/.portadas_$f" -C /datos media
mv "/copias/.portadas_$f" "/copias/portadas_$f.tar.gz"
for t in base portadas; do
  ls -1t /copias/${t}_* | tail -n +15 | xargs -r rm --
done
echo "Copia $f hecha"
