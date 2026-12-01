#!/usr/bin/env bash
# Ce rulare zilnică (daily.yml, pe main) a publicat site-ul de acum, pentru publica.yml, care construiește din
# arhiva brută a acelei rulări și nu publică peste un site cu date mai noi.
#
#   scripts/ultima_publicare.sh asteapta   așteaptă să se termine rulările zilnice pornite sau la coadă
#   scripts/ultima_publicare.sh alege      scrie run=<id> și deploy_job=<id>: rularea al cărei job „Publică
#                                          site-ul” s-a terminat cu succes cel mai recent (după momentul
#                                          publicării, nu după pornirea rulării)
#   scripts/ultima_publicare.sh arhiva     ca `alege`, plus state=<sha>: commit-ul de pe ramura `data` scris
#                                          de jobul save-state al acelei rulări; eșuează dacă starea nu s-a
#                                          salvat sau dacă arhiva brută (artefactul `raw`) a expirat
#
# Ieșirea lui `alege` și `arhiva` are forma lui $GITHUB_OUTPUT. Numele joburilor din daily.yml (DEPLOY_JOB,
# SAVE_JOB) sunt un contract cu acel fișier, verificat de tests/test_workflows.py. Cere GH_TOKEN (cu
# actions: read și contents: read) și GH_REPO. Orice eroare a API-ului oprește scriptul cu un cod nenul: nu se
# presupune niciodată că nu rulează nimic.
set -euo pipefail

: "${GH_REPO:?GH_REPO lipsește}"
mode=${1:?asteapta, alege sau arhiva}
DEPLOY_JOB="Publică site-ul"
SAVE_JOB="Salvează starea pe ramura data"
BOT="github-actions[bot]"
WAIT_MINUTES=${WAIT_MINUTES:-75}  # o rulare zilnică durează circa 26 de minute (2026-12-01); încape și una la coadă după ea
RETRY_SECONDS=${RETRY_SECONDS:-10}

api() {  # gh api cu până la 3 încercări; eșuează dacă toate eșuează
  local i
  for i in 1 2 3; do
    if gh api "$@" < /dev/null; then return 0; fi
    echo "gh api a eșuat (încercarea $i): $*" >&2
    [ "$i" -eq 3 ] || sleep $((i * RETRY_SECONDS))
  done
  return 1
}

number() {  # verifică că $1 este un număr; altfel oprește
  [[ "$1" =~ ^[0-9]+$ ]] || { echo "răspuns neașteptat de la API: $1" >&2; exit 1; }
}

# Rulările zilnice neterminate, de pe orice ramură: cele mai noi 100 dintr-o singură listare, plus cererile pe
# fiecare stare, care prind și o rulare veche repornită. O rulare care trece dintr-o stare în alta între
# cereri apare oricum în listare.
busy() {
  local n s
  n=$(api "repos/$GH_REPO/actions/workflows/daily.yml/runs?per_page=100" \
    --jq '[.workflow_runs[] | select(.status != "completed")] | length')
  number "$n"
  for s in queued in_progress waiting pending requested; do
    m=$(api "repos/$GH_REPO/actions/workflows/daily.yml/runs?status=$s&per_page=1" --jq .total_count)
    number "$m"
    n=$((n + m))
  done
  echo "$n"
}

if [ "$mode" = asteapta ]; then
  # O rulare zilnică pornită înaintea unui merge publică șabloanele vechi; dacă ar termina după noi, ar
  # acoperi designul nou. De aceea o așteptăm și construim după ea, cu datele ei.
  deadline=$(( $(date +%s) + WAIT_MINUTES * 60 ))
  while :; do
    n=$(busy)
    [ "$n" -gt 0 ] || exit 0
    if [ "$(date +%s)" -ge "$deadline" ]; then
      echo "rularea zilnică încă nu s-a terminat după $WAIT_MINUTES de minute; după ce se termină, pornește" \
        "din nou publica.yml (Actions > publica > Run workflow)" >&2
      exit 1
    fi
    echo "aștept să se termine rularea zilnică în curs ($(date -u +%H:%M) UTC)" >&2
    sleep 60
  done
fi
[ "$mode" = alege ] || [ "$mode" = arhiva ] || { echo "mod necunoscut: $mode" >&2; exit 2; }

# O rulare publică după una mai nouă numai dacă a fost repornită (run_attempt > 1). Deci, de la cele mai noi
# la cele vechi: prima rulare care a publicat, apoi numai rulările repornite.
listing=$(api "repos/$GH_REPO/actions/workflows/daily.yml/runs?branch=main&per_page=100" \
  --jq '.workflow_runs[] | "\(.id) \(.run_attempt)"')
best_run="" best_job="" best_time=""
while read -r run attempt; do
  [ -n "$run" ] || continue
  if [ -n "$best_run" ] && [ "$attempt" -le 1 ]; then continue; fi
  found=$(api "repos/$GH_REPO/actions/runs/$run/jobs?filter=latest&per_page=100" \
    --jq "[.jobs[] | select(.name == \"$DEPLOY_JOB\" and .conclusion == \"success\")] | max_by(.completed_at) // empty | \"\(.id) \(.completed_at)\"")
  [ -n "$found" ] || continue
  read -r job done_at <<< "$found"
  if [[ "$done_at" > "$best_time" ]]; then
    best_run=$run best_job=$job best_time=$done_at
  fi
done <<< "$listing"
if [ -z "$best_run" ]; then
  echo "nicio rulare zilnică recentă pe main nu a publicat site-ul" >&2
  exit 1
fi

if [ "$mode" = arhiva ]; then
  saved=$(api "repos/$GH_REPO/actions/runs/$best_run/jobs?filter=latest&per_page=100" \
    --jq "[.jobs[] | select(.name == \"$SAVE_JOB\")] | max_by(.completed_at) // empty | \"\(.conclusion) \(.completed_at)\"")
  read -r conclusion saved_at <<< "${saved:-none -}"
  if [ "$conclusion" != success ]; then
    echo "rularea $best_run a publicat site-ul, dar starea ei nu s-a salvat (încă) pe ramura data ($conclusion);" \
      "dacă rularea e încă în curs, pornește din nou după ce se termină" >&2
    exit 1
  fi
  # Commit-ul stării: cel mai nou commit al botului pe `data` până la sfârșitul jobului save-state (dacă starea
  # nu s-a schimbat, save-state nu face commit, iar starea este cea din commit-ul anterior, identică).
  # Commit-urile ulterioare (scripts/legislatie_local.sh, rulări mai noi) nu intră.
  state=$(api "repos/$GH_REPO/commits?sha=data&until=$saved_at&per_page=100" \
    --jq "[.[] | select(.author.login == \"$BOT\")][0].sha // empty")
  [[ "$state" =~ ^[0-9a-f]{40}$ ]] || { echo "nu găsesc commit-ul stării rulării $best_run pe data" >&2; exit 1; }
  raw=$(api "repos/$GH_REPO/actions/runs/$best_run/artifacts?name=raw" --jq '[.artifacts[] | select(.expired | not)] | length')
  number "$raw"
  if [ "$raw" -eq 0 ]; then
    echo "rularea $best_run a publicat site-ul, dar arhiva ei brută a expirat (se păstrează 7 zile)" >&2
    exit 1
  fi
fi
echo "run=$best_run"
echo "deploy_job=$best_job"
if [ "$mode" = arhiva ]; then echo "state=$state"; fi
