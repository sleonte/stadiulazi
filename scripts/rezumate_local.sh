#!/usr/bin/env bash
# Runda de rezumate (pipeline/summarize.py), pornită de mână pe calculatorul proprietarului: scrie rezumatele
# actelor urmărite care nu au încă unul, le verifică cu modelele-recenzent active din agenti.toml și pune ce au aprobat toate
# pe o ramură nouă, `rezumate/<zi>`, pentru un PR. Raportul (și ce nu a trecut) ajunge în data/review/.
#
#   scripts/rezumate_local.sh --check        o cerere de probă către fiecare agent (pipeline/prompts/agenti.toml)
#   scripts/rezumate_local.sh --list         arată doar ce este de rezumat
#   scripts/rezumate_local.sh [--limit N]    runda: commit și push pe ramura rezumate/<zi>
#   scripts/rezumate_local.sh --dry-run      runda, fără commit și push (diferența rămâne în worktree, afișată)
#   scripts/rezumate_local.sh --only CELEX…  numai aceste acte (de exemplu, reluarea celor care au dat eroare)
#   scripts/rezumate_local.sh --redo CELEX… [--amended-by CELEX…]
#                                            rescrie un rezumat automat existent, de exemplu după o modificare a actului
#   scripts/rezumate_local.sh --only CELEX… --max-source N [--timeout S]
#                                            un act cu sursa peste limita implicită (400.000 de caractere); ridică și
#                                            timpul unei cereri (implicit 900 s)
#
# Se pornește numai de mână (decizia proprietarului din 2026-12-01: nimic din afară nu pornește cod pe
# calculatorul lui), la fel ca scripts/legislatie_local.sh. Lucrează în două worktree-uri temporare (`main`
# pentru conținut, `data` pentru actele urmărite și textele lor), deci nu atinge arborele de lucru și nici
# ramura pe care ești.
set -euo pipefail

usage() {
  echo "folosire: $0 [--check | --list | --dry-run] [--limit N] [--max-source N] [--timeout S] [--only CELEX…] [--redo CELEX… [--amended-by CELEX…]]" >&2
  exit 2
}
dry_run=false
only_ask=false  # --check sau --list: fără raport, fără commit
args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry_run=true ;;
    --check|--list) args+=("$1"); only_ask=true ;;
    --limit|--max-source|--timeout)
      if [ $# -lt 2 ] || [[ "$2" == --* ]]; then echo "$1 cere un număr" >&2; usage; fi
      args+=("$1" "$2"); shift ;;
    --only|--redo|--amended-by) args+=("$1"); while [ $# -gt 1 ] && [[ "$2" != --* ]]; do args+=("$2"); shift; done ;;
    *) usage ;;
  esac
  shift
done

root=$(git rev-parse --show-toplevel)
cd "$root"
work=$(mktemp -d)
cleanup() {
  cd "$root"
  git worktree remove --force "$work/main" 2>/dev/null || true
  git worktree remove --force "$work/data" 2>/dev/null || true
  rm -rf "$work"
  git worktree prune
}
trap cleanup EXIT

day=$(date +%Y-%m-%d)
# A doua rundă din aceeași zi primește rezumate/<zi>-2 și așa mai departe, la fel și raportul. Sufixul sare
# și peste rapoartele care există deja local, ca să nu fie suprascris raportul unei runde fără ramură.
suffix=""
n=1
while git ls-remote --exit-code -q origin "refs/heads/rezumate/$day$suffix" >/dev/null 2>&1 \
    || [ -e "$root/data/review/rezumate-$day$suffix.md" ]; do
  n=$((n + 1)); suffix="-$n"
done
branch="rezumate/$day$suffix"
report="$root/data/review/rezumate-$day$suffix.md"
mkdir -p "$root/data/review"

git fetch -q origin main data
git worktree add -q --detach "$work/main" origin/main
git worktree add -q --detach "$work/data" origin/data
cd "$work/main"
uv run python -m pipeline.summarize --data "$work/data/data" --report "$report" "${args[@]+"${args[@]}"}"
if $only_ask; then
  exit 0
fi

if git diff --quiet -- content; then
  echo "niciun rezumat nou aprobat; raportul: $report"
  exit 0
fi
git diff --stat -- content
if $dry_run; then
  git diff -- content
  echo "--dry-run: fără commit și push; raportul: $report"
  exit 0
fi
git switch -q -c "$branch"
git add content
git commit -qm "Rezumate verificate de modelele-recenzent ($day$suffix)" \
  -m "Runda de rezumate (scripts/rezumate_local.sh). Raportul a rămas local, în data/review/." \
  --trailer "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push -q -u origin "$branch"
echo "ramura $branch este pe GitHub; deschide PR-ul și pune raportul în descriere: $report"
