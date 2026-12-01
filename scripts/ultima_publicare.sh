#!/usr/bin/env bash
# Rularea zilnică (daily.yml, pe main) al cărei site este cel publicat acum: cea mai nouă rulare al cărei job
# „Publică site-ul” a reușit. O folosește publica.yml: construiește din arhiva brută a acelei rulări și nu
# publică peste un site cu date mai noi.
#
#   scripts/ultima_publicare.sh            id-ul rulării
#   scripts/ultima_publicare.sh --arhiva   la fel, dar eșuează dacă artefactul ei `raw` a expirat
#   scripts/ultima_publicare.sh --asteapta așteaptă întâi să se termine rulările zilnice pornite sau la coadă
#
# Cere GH_TOKEN (cu actions: read) și GH_REPO. Eșuează dacă nu găsește nicio asemenea rulare: artefactul
# `raw` se păstrează 7 zile (daily.yml), deci după o săptămână fără o rulare zilnică reușită nu mai
# avem din ce construi.
set -euo pipefail

: "${GH_REPO:?GH_REPO lipsește}"
mode=${1:-}
DEPLOY_JOB="Publică site-ul"
WAIT_MINUTES=45  # o rulare zilnică durează circa 26 de minute (2026-12-01)

busy() {
  local n=0 s
  for s in queued in_progress waiting requested pending; do
    n=$((n + $(gh api "repos/$GH_REPO/actions/workflows/daily.yml/runs?status=$s&per_page=1" --jq .total_count)))
  done
  echo "$n"
}

if [ "$mode" = --asteapta ]; then
  # O rulare zilnică pornită înaintea unui merge publică șabloanele vechi; dacă ar termina după noi, ar
  # acoperi designul nou. De aceea o așteptăm și construim după ea, cu datele ei.
  deadline=$(( $(date +%s) + WAIT_MINUTES * 60 ))
  while [ "$(busy)" -gt 0 ]; do
    if [ "$(date +%s)" -ge "$deadline" ]; then
      echo "o rulare zilnică încă nu s-a terminat după $WAIT_MINUTES de minute" >&2
      exit 1
    fi
    echo "aștept să se termine rularea zilnică în curs ($(date -u +%H:%M) UTC)" >&2
    sleep 60
  done
  mode=--arhiva
fi

runs=$(gh api "repos/$GH_REPO/actions/workflows/daily.yml/runs?branch=main&per_page=100" --jq '.workflow_runs[].id')
for run in $runs; do  # cele mai noi întâi
  deployed=$(gh api "repos/$GH_REPO/actions/runs/$run/jobs?per_page=100" \
    --jq "[.jobs[] | select(.name == \"$DEPLOY_JOB\" and .conclusion == \"success\")] | length")
  [ "$deployed" -gt 0 ] || continue
  if [ "$mode" = --arhiva ]; then
    raw=$(gh api "repos/$GH_REPO/actions/runs/$run/artifacts?name=raw" --jq '[.artifacts[] | select(.expired | not)] | length')
    if [ "$raw" -eq 0 ]; then
      echo "rularea $run a publicat site-ul, dar arhiva ei brută a expirat" >&2
      exit 1
    fi
  fi
  echo "$run"
  exit 0
done
echo "nicio rulare zilnică recentă pe main nu a publicat site-ul" >&2
exit 1
