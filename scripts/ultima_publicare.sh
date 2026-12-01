#!/usr/bin/env bash
# Rularea zilnică (daily.yml, pe main) al cărei site este cel publicat acum: cea al cărei job „Publică
# site-ul” s-a terminat cu succes cel mai recent (după momentul publicării, nu după pornirea rulării: un
# „Re-run failed jobs” pe o rulare mai veche poate publica după una mai nouă). O folosește publica.yml:
# construiește din arhiva brută a acelei rulări și nu publică peste un site cu date mai noi.
#
#   scripts/ultima_publicare.sh            id-ul rulării
#   scripts/ultima_publicare.sh --arhiva   la fel, dar cere ca starea ei să fie salvată pe `data` și
#                                          arhiva ei brută (artefactul `raw`) să nu fi expirat
#   scripts/ultima_publicare.sh --asteapta așteaptă întâi să se termine rulările zilnice pornite sau la
#                                          coadă, apoi ca fără argument
#
# Numele joburilor din daily.yml (DEPLOY_JOB, SAVE_JOB) sunt un contract cu acel fișier, verificat de
# tests/test_workflows.py. Cere GH_TOKEN (cu actions: read) și GH_REPO. Orice eroare a API-ului oprește
# scriptul cu un cod nenul: nu se presupune niciodată că nu rulează nimic.
set -euo pipefail

: "${GH_REPO:?GH_REPO lipsește}"
mode=${1:-}
DEPLOY_JOB="Publică site-ul"
SAVE_JOB="Salvează starea pe ramura data"
WAIT_MINUTES=75  # o rulare zilnică durează circa 26 de minute (2026-12-01); încape și una pusă la coadă după ea
MAX_AGE_DAYS=8   # artefactul `raw` se păstrează 7 zile (daily.yml)

api() {  # gh api cu până la 3 încercări; eșuează dacă toate eșuează
  local i
  for i in 1 2 3; do
    if gh api "$@"; then return 0; fi
    echo "gh api a eșuat (încercarea $i): $*" >&2
    sleep $((i * 10))
  done
  return 1
}

# Rulările zilnice neterminate, de pe orice ramură, dintr-o singură listare (nu o cerere pe stare: o rulare
# poate trece dintr-o stare în alta între cereri).
busy() {
  local n
  n=$(api "repos/$GH_REPO/actions/workflows/daily.yml/runs?per_page=50" \
    --jq '[.workflow_runs[] | select(.status != "completed")] | length')
  [[ "$n" =~ ^[0-9]+$ ]] || { echo "răspuns neașteptat de la API: $n" >&2; return 1; }
  echo "$n"
}

if [ "$mode" = --asteapta ]; then
  # O rulare zilnică pornită înaintea unui merge publică șabloanele vechi; dacă ar termina după noi, ar
  # acoperi designul nou. De aceea o așteptăm și construim după ea, cu datele ei.
  deadline=$(( $(date +%s) + WAIT_MINUTES * 60 ))
  while n=$(busy) && [ "$n" -gt 0 ]; do
    if [ "$(date +%s)" -ge "$deadline" ]; then
      echo "rularea zilnică încă nu s-a terminat după $WAIT_MINUTES de minute; după ce se termină, pornește" \
        "din nou publica.yml (Actions > publica > Run workflow)" >&2
      exit 1
    fi
    echo "aștept să se termine rularea zilnică în curs ($(date -u +%H:%M) UTC)" >&2
    sleep 60
  done
  [[ "${n:-}" =~ ^[0-9]+$ ]]  # busy a eșuat (n gol): oprește, nu continua
  mode=
fi

since=$(date -u -d "$MAX_AGE_DAYS days ago" +%Y-%m-%d)
runs=$(api "repos/$GH_REPO/actions/workflows/daily.yml/runs?branch=main&per_page=100&created=%3E%3D$since" \
  --jq '.workflow_runs[].id')
best_run="" best_time=""
for run in $runs; do
  done_at=$(api "repos/$GH_REPO/actions/runs/$run/jobs?filter=latest&per_page=100" \
    --jq "[.jobs[] | select(.name == \"$DEPLOY_JOB\" and .conclusion == \"success\") | .completed_at] | max // empty")
  if [ -n "$done_at" ] && [[ "$done_at" > "$best_time" ]]; then
    best_run=$run best_time=$done_at
  fi
done
if [ -z "$best_run" ]; then
  echo "nicio rulare zilnică pe main nu a publicat site-ul în ultimele $MAX_AGE_DAYS zile" >&2
  exit 1
fi

if [ "$mode" = --arhiva ]; then
  saved=$(api "repos/$GH_REPO/actions/runs/$best_run/jobs?filter=latest&per_page=100" \
    --jq "[.jobs[] | select(.name == \"$SAVE_JOB\" and .conclusion == \"success\")] | length")
  if [ "$saved" -eq 0 ]; then
    echo "rularea $best_run a publicat site-ul, dar starea ei nu s-a salvat pe ramura data:" \
      "nu se poate reconstrui același site" >&2
    exit 1
  fi
  raw=$(api "repos/$GH_REPO/actions/runs/$best_run/artifacts?name=raw" --jq '[.artifacts[] | select(.expired | not)] | length')
  if [ "$raw" -eq 0 ]; then
    echo "rularea $best_run a publicat site-ul, dar arhiva ei brută a expirat" >&2
    exit 1
  fi
fi
echo "$best_run"
