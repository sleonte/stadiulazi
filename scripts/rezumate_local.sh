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
#   scripts/rezumate_local.sh --tine CELEX… [--dry-run]
#                                            numai secțiunea „Ce înseamnă pentru tine” (pipeline/personal_round.py)
#                                            pentru aceste acte: cele rezumate înainte de 2026-12-04, alese de
#                                            proprietar, și cele pentru care runda obișnuită (care o scrie singură
#                                            pentru actele al căror rezumat îl aprobă) n-a aprobat-o; raportul le spune
#   scripts/rezumate_local.sh --mae [--dry-run]
#                                            edițiile noi ale Anexei 2 a MAE: descoperire, revalidarea reviziilor,
#                                            import și verificările A, B, C (pipeline/mae_auto.py); fiecare ediție
#                                            nouă pe ramura continut/mae-<data ediției>, cu PR (draft dacă nu e
#                                            verificată). Cere `gh` autentificat în contul repo-ului (GH_CONFIG_DIR)
#
# Se pornește numai de mână (decizia proprietarului din 2026-12-01: nimic din afară nu pornește cod pe
# calculatorul lui), la fel ca scripts/legislatie_local.sh. Lucrează în două worktree-uri temporare (`main`
# pentru conținut, `data` pentru actele urmărite și textele lor), deci nu atinge arborele de lucru și nici
# ramura pe care ești.
set -euo pipefail

usage() {
  echo "folosire: $0 [--tine CELEX… | --check | --list | --dry-run] [--limit N] [--max-source N] [--timeout S] [--only CELEX…] [--redo CELEX… [--amended-by CELEX…]]" >&2
  exit 2
}
dry_run=false
mae=false
tine=()  # --tine: numai secțiunea „Ce înseamnă pentru tine”, pentru aceste acte
limits=()  # --max-source, --timeout: și pentru pasul „Ce înseamnă pentru tine”
only_ask=false  # --check sau --list: fără raport, fără commit
args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry_run=true ;;
    --mae) mae=true ;;
    --tine) while [ $# -gt 1 ] && [[ "$2" != --* ]]; do tine+=("$2"); shift; done
            [ ${#tine[@]} -gt 0 ] || { echo "--tine cere cel puțin un CELEX" >&2; usage; } ;;
    --check|--list) args+=("$1"); only_ask=true ;;
    --limit|--max-source|--timeout)
      if [ $# -lt 2 ] || [[ "$2" == --* ]]; then echo "$1 cere un număr" >&2; usage; fi
      if [ "$1" = --limit ]; then args+=("$1" "$2"); else limits+=("$1" "$2"); fi
      shift ;;
    --only|--redo|--amended-by) args+=("$1"); while [ $# -gt 1 ] && [[ "$2" != --* ]]; do args+=("$2"); shift; done ;;
    *) usage ;;
  esac
  shift
done
if [ ${#tine[@]} -gt 0 ] && { $mae || [ ${#args[@]} -gt 0 ]; }; then
  echo "--tine se folosește singur (cel mult cu --dry-run, --max-source, --timeout)" >&2
  usage
fi
if $mae && [ $((${#args[@]} + ${#limits[@]})) -gt 0 ]; then
  echo "--mae se folosește singur (cel mult cu --dry-run)" >&2
  usage
fi

root=$(git rev-parse --show-toplevel)
cd "$root"
work=$(mktemp -d)
cleanup() {
  cd "$root"
  git worktree remove --force "$work/main" 2>/dev/null || true
  git worktree remove --force "$work/data" 2>/dev/null || true
  git worktree remove --force "$work/stare" 2>/dev/null || true
  rm -rf "$work"
  git worktree prune
}
trap cleanup EXIT

day=$(date +%Y-%m-%d)

if $mae; then
  # Ediții MAE: totul local (mae.ro nu răspunde runner-elor GitHub). Verificarea A folosește starea publicată a
  # site-ului: versiune.json dă rularea și arhiva, ramura data dă commitul ei, adus într-un worktree separat.
  # Fără ea, A e neîncheiată, iar edițiile noi devin drafturi (pipeline/mae_auto.py). Ramurile și PR-urile:
  # scripts/mae_publica.sh.
  : "${SITE:=https://stadiulazi.ro}"
  git fetch -q origin main data
  git worktree add -q --detach "$work/main" origin/main
  cd "$work/main"
  repo=${GH_REPO:-$(gh repo view --json nameWithOwner -q .nameWithOwner)}
  resolve_state() {  # pune run_id, archive, state și register_day; eșuează cu un motiv pe stderr
    local published subject
    published=$(SITE="$SITE" scripts/ultima_publicare.sh publicat) || return 1
    run_id=$(sed -n 's/^rulare_date=//p' <<< "$published")
    archive=$(sed -n 's/^arhiva=//p' <<< "$published")
    state=$(GH_REPO="$repo" scripts/ultima_publicare.sh stare "$archive" | sed -n 's/^state=//p') || return 1
    [ -n "$state" ] || { echo "nu găsesc pe data commitul arhivei $archive" >&2; return 1; }
    git worktree add -q --detach "$work/stare" "$state" || return 1
    subject=$(git log -1 --format=%s "$state") || return 1
    if ! [[ "$subject" =~ ^Datele\ din\ ([0-9]{4}-[0-9]{2}-[0-9]{2})$ ]]; then
      echo "commitul stării publicate ($state) nu are mesajul „Datele din <zi>”: $subject" >&2
      return 1
    fi
    register_day=${BASH_REMATCH[1]}
  }
  if resolve_state; then
    echo "starea publicată: rularea $run_id, arhiva $archive, commitul $state din $register_day"
    state_args=(--processed "$work/stare/data/processed" --register-day "$register_day" --data-run "$run_id"
                --archive "$archive" --data-commit "$state")
  else
    echo "avertisment: starea publicată nu s-a putut afla; A rămâne neîncheiată, edițiile noi vor fi drafturi" >&2
    state_args=(--fara-stare "starea publicată a site-ului nu s-a putut afla la rulare")
  fi
  evidence="$root/data/review/mae"
  status=0
  # Edițiile în așteptare (PR deschis sau închis, ramură rămasă de la o rulare întreruptă, care se și reia aici):
  # nu se reimportă. Fără lista întreagă (rândul final „gata”) nu se importă nimic.
  dry=()
  $dry_run && dry=(--dry-run)
  pending_status=0
  pending=$(scripts/mae_publica.sh pregateste "$repo" "$evidence" "${dry[@]+"${dry[@]}"}") || pending_status=$?
  if [ "$(tail -1 <<< "$pending")" != gata ]; then
    echo "lista edițiilor MAE în așteptare nu s-a putut afla (ieșirea $pending_status); nu import nimic" >&2
    exit 1
  fi
  [ "$pending_status" -eq 0 ] || status=1
  deja=()
  while read -r line; do
    [[ "$line" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}=([0-9a-f]{64}|-)$ ]] && deja+=(--deja "$line")
  done <<< "$pending"
  manifest="$work/mae-manifest.tsv"
  uv run python -m pipeline.mae_auto ruleaza --content content/mae --raw "$root/data/raw/mae" \
    --ledger "$root/data/raw/mae/vazute.json" "${state_args[@]}" --evidence "$evidence" --manifest "$manifest" \
    "${deja[@]+"${deja[@]}"}" || status=1
  # YAML-urile noi sunt neurmărite: `git diff` nu le vede. Fiecare are dovezile ei, numite în manifest.
  new=$(git status --porcelain --untracked-files=all -- content/mae | sed -n 's/^?? //p')
  for file in $new; do
    folder=$(awk -F '\t' -v f="$(basename "$file")" '$1 == f { print $2; exit }' "$manifest" 2>/dev/null || true)
    if [ -z "$folder" ]; then
      echo "$file: nu e în manifestul acestei rulări; nu îl public" >&2
      status=1
      continue
    fi
    scripts/mae_publica.sh publica "$repo" "$file" "$folder" "${dry[@]+"${dry[@]}"}" || status=1
  done
  [ -n "$new" ] || echo "nicio ediție MAE nouă de publicat; dovezile, dacă există, sunt în $evidence"
  exit "$status"
fi
# A doua rundă din aceeași zi primește rezumate/<zi>-2 și așa mai departe, la fel și raportul. Sufixul sare
# și peste rapoartele care există deja local, ca să nu fie suprascris raportul unei runde fără ramură.
suffix=""
n=1
while git ls-remote --exit-code -q origin "refs/heads/rezumate/$day$suffix" >/dev/null 2>&1 \
    || [ -e "$root/data/review/rezumate-$day$suffix.md" ] || [ -e "$root/data/review/rezumate-$day$suffix-pentru-tine.md" ]; do
  n=$((n + 1)); suffix="-$n"
done
branch="rezumate/$day$suffix"
report="$root/data/review/rezumate-$day$suffix.md"
report_tine="$root/data/review/rezumate-$day$suffix-pentru-tine.md"
mkdir -p "$root/data/review"

git fetch -q origin main data
git worktree add -q --detach "$work/main" origin/main
git worktree add -q --detach "$work/data" origin/data
cd "$work/main"
if [ ${#tine[@]} -gt 0 ]; then
  uv run python -m pipeline.personal_round --data "$work/data/data" --report "$report_tine" --write \
    "${limits[@]+"${limits[@]}"}" "${tine[@]}"
  reports="$report_tine"
else
  mkdir "$work/inainte"
  cp content/summaries.yaml content/regulation_summaries.yaml "$work/inainte/"
  uv run python -m pipeline.summarize --data "$work/data/data" --report "$report" "${args[@]+"${args[@]}"}" \
    "${limits[@]+"${limits[@]}"}"
  if $only_ask; then
    exit 0
  fi
  reports=""
  [ -e "$report" ] && reports="$report"
  # Secțiunea „Ce înseamnă pentru tine”, numai pentru actele al căror rezumat tocmai a fost aprobat (nou sau rescris);
  # o eroare aici nu pierde rezumatele aprobate mai sus.
  if uv run python -m pipeline.personal_round --data "$work/data/data" --report "$report_tine" --write \
      "${limits[@]+"${limits[@]}"}" --fresh-from "$work/inainte"; then
    [ -e "$report_tine" ] && reports="${reports:+$reports, }$report_tine"
  else
    echo "avertisment: secțiunile „Ce înseamnă pentru tine” nu s-au scris; rezumatele merg mai departe;" \
      "reia actele noi cu --tine CELEX…" >&2
    git checkout -q -- content/personal.yaml content/cetateni.yaml
  fi
fi

if [ -z "$(git status --porcelain -- content/summaries.yaml content/regulation_summaries.yaml content/personal.yaml \
    content/cetateni.yaml)" ]; then
  echo "nimic nou aprobat; raportul: $reports"
  exit 0
fi
git diff --stat -- content
if $dry_run; then
  git diff -- content
  echo "--dry-run: fără commit și push; raportul: $reports"
  exit 0
fi
git switch -q -c "$branch"
git add content/summaries.yaml content/regulation_summaries.yaml content/personal.yaml content/cetateni.yaml
subject="Rezumate verificate de modelele-recenzent ($day$suffix)"
[ ${#tine[@]} -eq 0 ] || subject="„Ce înseamnă pentru tine”, verificat de modelele-recenzent ($day$suffix)"
git commit -qm "$subject" \
  -m "Runda de rezumate (scripts/rezumate_local.sh). Raportul a rămas local, în data/review/."
git push -q -u origin "$branch"
echo "ramura $branch este pe GitHub; deschide PR-ul și pune raportul în descriere: $reports"
