#!/usr/bin/env bash
# Ce este publicat acum pe site și din ce date se poate reconstrui, pentru publica.yml.
#
# Fiecare publicare scrie în site `versiune.json`: rularea zilnică ale cărei date le are (`date`), commit-ul
# de cod din care s-a construit (`cod`) și cine a publicat (`publicare`: daily sau publica). Fișierul de pe
# site e deci singura sursă pentru „ce e publicat acum”, oricâte rulări ar fi fost repornite între timp.
#
#   scripts/ultima_publicare.sh publicat     scrie date=<id-ul rulării zilnice> și cod=<sha>, citite de pe site
#   scripts/ultima_publicare.sh arhiva <id>  scrie state=<sha>: commit-ul de pe ramura `data` scris de jobul
#                                            save-state al acelei rulări (marcat „Rularea: <id>”); eșuează
#                                            dacă nu există sau dacă arhiva brută a rulării (artefactul
#                                            `raw`, păstrat 7 zile) a expirat
#
# Ieșirea are forma lui $GITHUB_OUTPUT. Cere SITE (adresa site-ului publicat, fără / la sfârșit), iar pentru
# `arhiva` și GH_TOKEN (cu actions: read și contents: read) și GH_REPO. Orice eroare oprește scriptul cu un
# cod nenul.
set -euo pipefail

mode=${1:?publicat sau arhiva}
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
    date=$(jq -r '.date | select(type == "number") | tostring' <<< "$json")
    cod=$(jq -r '.cod | select(type == "string")' <<< "$json")
    [[ "$date" =~ ^[0-9]+$ ]] || { echo "versiune.json de pe site nu are .date: $json" >&2; exit 1; }
    [[ "$cod" =~ ^[0-9a-f]{40}$ ]] || { echo "versiune.json de pe site nu are .cod: $json" >&2; exit 1; }
    echo "date=$date"
    echo "cod=$cod"
    ;;
  arhiva)
    : "${GH_REPO:?GH_REPO lipsește}"
    run=${2:?id-ul rulării}
    [[ "$run" =~ ^[0-9]+$ ]] || { echo "id de rulare greșit: $run" >&2; exit 1; }
    # Cel mai nou commit de pe `data` marcat cu această rulare (o rulare repornită poate avea mai multe).
    state=$(retry gh api "repos/$GH_REPO/commits?sha=data&per_page=100" \
      --jq "[.[] | select(.commit.message | split(\"\n\") | any(. == \"Rularea: $run\"))][0].sha // empty")
    if ! [[ "$state" =~ ^[0-9a-f]{40}$ ]]; then
      echo "nu găsesc pe ramura data starea salvată de rularea $run (commit-ul marcat Rularea: $run)" >&2
      exit 1
    fi
    raw=$(retry gh api "repos/$GH_REPO/actions/runs/$run/artifacts?name=raw" \
      --jq '[.artifacts[] | select(.expired | not)] | length')
    [[ "$raw" =~ ^[0-9]+$ ]] || { echo "răspuns neașteptat de la API: $raw" >&2; exit 1; }
    if [ "$raw" -eq 0 ]; then
      echo "arhiva brută a rulării $run a expirat (se păstrează 7 zile)" >&2
      exit 1
    fi
    echo "state=$state"
    ;;
  *)
    echo "mod necunoscut: $mode" >&2
    exit 2
    ;;
esac
