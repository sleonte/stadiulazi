#!/usr/bin/env bash
# Ce este publicat acum pe site și din ce date se poate reconstrui, pentru publica.yml.
#
# Fiecare publicare scrie în site `versiune.json`: rularea zilnică ale cărei date le are (`rulare_date`),
# sha256-ul arhivei ei brute (`arhiva`, care deosebește și încercările aceleiași rulări), commit-ul de cod
# (`cod`) și cine a publicat (`publicare`, `rulare`). Fișierul de pe site e deci singura sursă pentru „ce e
# publicat acum”, oricâte rulări ar fi fost repornite între timp.
#
#   scripts/ultima_publicare.sh publicat           scrie rulare_date=, arhiva= și cod=, citite de pe site
#   scripts/ultima_publicare.sh stare <sha256>     scrie state=<sha>: commit-ul de pe ramura `data` marcat
#                                                  „Arhiva: <sha256>” de save-state; eșuează dacă nu există
#
# Ieșirea are forma lui $GITHUB_OUTPUT. Cere SITE (adresa site-ului publicat, fără / la sfârșit) pentru
# `publicat`, GH_TOKEN (contents: read) și GH_REPO pentru `stare`. Orice eroare oprește scriptul cu un cod
# nenul. Site-urile publicate înainte de versiune.json (rulări zilnice din cod mai vechi) dau 404: atunci
# publica.yml eșuează până la următoarea rulare zilnică.
set -euo pipefail

mode=${1:?publicat sau stare}
RETRY_SECONDS=${RETRY_SECONDS:-10}

retry() {  # o comandă cu până la 3 încercări; eșuează dacă toate eșuează
  local i
  for i in 1 2 3; do
    if "$@" < /dev/null; then return 0; fi
    echo "a eșuat (încercarea $i): $*" >&2
    [ "$i" -eq 3 ] || sleep $((i * RETRY_SECONDS))
  done
  return 1
}

case "$mode" in
  publicat)
    : "${SITE:?SITE lipsește}"
    # Parametrul din adresă ocolește o copie din cache a fișierului.
    json=$(retry curl -fsS --max-time 30 "$SITE/versiune.json?t=$(date +%s%N)")
    run=$(jq -r '.rulare_date | select(type == "number") | tostring' <<< "$json")
    arhiva=$(jq -r '.arhiva | select(type == "string")' <<< "$json")
    cod=$(jq -r '.cod | select(type == "string")' <<< "$json")
    [[ "$run" =~ ^[0-9]+$ ]] || { echo "versiune.json de pe site nu are .rulare_date: $json" >&2; exit 1; }
    [[ "$arhiva" =~ ^[0-9a-f]{64}$ ]] || { echo "versiune.json de pe site nu are .arhiva: $json" >&2; exit 1; }
    [[ "$cod" =~ ^[0-9a-f]{40}$ ]] || { echo "versiune.json de pe site nu are .cod: $json" >&2; exit 1; }
    echo "rulare_date=$run"
    echo "arhiva=$arhiva"
    echo "cod=$cod"
    ;;
  stare)
    : "${GH_REPO:?GH_REPO lipsește}"
    arhiva=${2:?sha256-ul arhivei}
    [[ "$arhiva" =~ ^[0-9a-f]{64}$ ]] || { echo "sha256 greșit: $arhiva" >&2; exit 1; }
    # Cel mai nou commit de pe `data` marcat cu această arhivă, din cel mult 5 pagini (500 de commit-uri).
    state=""
    for page in 1 2 3 4 5; do
      body=$(retry gh api "repos/$GH_REPO/commits?sha=data&per_page=100&page=$page")
      state=$(jq -r --arg mark "Arhiva: $arhiva" \
        '[.[] | select(.commit.message | split("\n") | any(. == $mark))][0].sha // empty' <<< "$body")
      count=$(jq length <<< "$body")
      if [ -n "$state" ] || [ "$count" -lt 100 ]; then break; fi
    done
    if ! [[ "$state" =~ ^[0-9a-f]{40}$ ]]; then
      echo "nu găsesc pe ramura data starea arhivei $arhiva (commit-ul marcat Arhiva: $arhiva)" >&2
      exit 1
    fi
    echo "state=$state"
    ;;
  *)
    echo "mod necunoscut: $mode" >&2
    exit 2
    ;;
esac
