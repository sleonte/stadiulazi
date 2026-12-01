#!/usr/bin/env bash
# Copiază fișierele destinate repo-ului public într-un folder gol, apoi verifică copia.
#
#   scripts/export_public.sh <folder-gol-sau-nou>
#
# Listă de fișiere permise, nu de fișiere interzise (scripts/public_files.txt): tot ce nu e numit acolo
# rămâne privat. Verificările sunt cele din scripts/check_public.sh, care rulează și în CI.
# Fiecare fișier exportat se citește totuși o dată, înainte de primul push.
set -euo pipefail

dest=${1:?folderul de destinație}
src=$(cd "$(dirname "$0")/.." && pwd)

if [ -e "$dest" ] && [ -n "$(ls -A "$dest")" ]; then
  echo "refuz: $dest nu este gol" >&2
  exit 1
fi
mkdir -p "$dest"

allow=()
while IFS= read -r line; do
  [ -z "$line" ] || [ "${line:0:1}" = "#" ] || allow+=("$line")
done < "$src/scripts/public_files.txt"

cd "$src"
for path in "${allow[@]}"; do
  mkdir -p "$dest/$(dirname "$path")"
  cp -R "$path" "$dest/$path"
done
find "$dest" \( -name __pycache__ -o -name .DS_Store -o -name '*.pyc' \) -prune -exec rm -rf {} +

if ! "$src/scripts/check_public.sh" "$dest"; then
  echo "export scris în $dest, dar verificările au eșuat" >&2
  exit 1
fi
cd "$dest"
echo "fișiere exportate în $dest: $(find . -type f | wc -l | tr -d ' '); verificările au trecut"
