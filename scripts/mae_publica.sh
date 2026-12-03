#!/usr/bin/env bash
# Ramurile și PR-urile edițiilor MAE, pentru scripts/rezumate_local.sh --mae. Rulează din worktree-ul lui
# (origin/main adus), cu `gh` autentificat în contul repo-ului.
#
#   scripts/mae_publica.sh pregateste <repo> <dovezi> [--dry-run]
#       Edițiile în așteptare, înaintea importului: scrie pe stdout câte un rând `<data>=<sha256|->` pentru
#       fiecare ediție care nu e pe origin/main și are un PR deschis sau o ramură `continut/mae-<data>` (local sau
#       pe GitHub); pipeline/mae_auto.py nu le reimportă. Un PR închis fără merge blochează ediția numai cât
#       ramura lui există: ștergerea ramurii permite reimportul. O ramură rămasă fără PR de la o rulare
#       întreruptă se reia (push, apoi PR-ul, cu descrierea din dovezi) numai dacă e exact ce ar fi făcut
#       scriptul: un singur commit semnat peste main, care adaugă numai YAML-ul ediției, identic cu cel din
#       directorul de dovezi numit în commit („Dovezile: data/review/mae/<data>/<nume>, SHA-256 <sha>”, numai căi
#       relative din repo). Orice altceva (ramuri locală și de pe GitHub
#       diferite, alt conținut, un PR închis) se semnalează și rămâne neatins. O ramură locală rămasă după
#       merge (ediția e pe main) e numai amintită. Ultimul rând e `gata`: fără el, lista nu e întreagă.
#   scripts/mae_publica.sh publica <repo> <yaml> <dovezi ale ediției> [--dry-run]
#       O ediție nouă: commit semnat într-un worktree detașat (indexul celorlalte nu e atins), apoi ramura, push,
#       PR (draft dacă ediția nu e verificată automat). Până la commitul semnat și verificat nu există ramură;
#       după el, ramura rămâne și rularea următoare o reia (`pregateste`).
#
# Codul de ieșire: 0 dacă totul s-a încheiat, 1 dacă ceva cere atenție (mesajul e pe stderr).
set -euo pipefail

mae_py() {  # MAE_PYTHON: interpretorul, pentru teste; altfel cel al proiectului
  if [ -n "${MAE_PYTHON:-}" ]; then "$MAE_PYTHON" "$@"; else uv run python "$@"; fi
}
say() { echo "$*" >&2; }

mode=${1:?pregateste sau publica}
repo=${2:?repo-ul, proprietar/nume}
[[ "$repo" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || { say "repo nevalid: $repo"; exit 2; }

file_of() { echo "content/mae/$1.yaml"; }

single_commit() {  # <ref> <data>: un singur commit semnat (G) peste main, care adaugă numai YAML-ul ediției
  local ref=$1 file base
  file=$(file_of "$2")
  base=$(git merge-base origin/main "$ref") || return 1
  [ "$(git rev-list --count "$base..$ref")" = 1 ] || return 1
  [ "$(git diff --name-only "$base" "$ref")" = "$file" ] || return 1
  [ "$(git diff --name-only --diff-filter=A "$base" "$ref")" = "$file" ] || return 1
  [ "$(git log -1 --format=%G? "$ref")" = G ]
}

evidence_for() {  # <dovezi> <data> <ref>: directorul de dovezi numit în commit („Dovezile: data/review/mae/<data>/
  local root=$1 day=$2 ref=$3 line name sha dir  # <nume>, SHA-256 <sha>”), dacă YAML-ul și PDF-ul lui sunt cele de pe ramură
  line=$(git log -1 --format=%B "$ref" | grep -E "^Dovezile: data/review/mae/$day/[0-9A-Za-z-]+, SHA-256 [0-9a-f]{64}\$" | head -1 || true)
  [ -n "$line" ] || return 1
  name=${line#"Dovezile: data/review/mae/$day/"}
  name=${name%%,*}
  sha=${line##* }
  dir="$root/$day/$name"
  [ -f "$dir/pr.md" ] && [ -f "$dir/rezumat.env" ] && [ -f "$dir/$day.yaml" ] || return 1
  [ "$(sed -n 's/^sha256=//p' "$dir/rezumat.env")" = "$sha" ] || return 1
  git show "$ref:$(file_of "$day")" | cmp -s - "$dir/$day.yaml" || return 1
  echo "$dir"
}

open_pr() {  # <data> <dovezi>: PR-ul unei ramuri împinse (draft dacă ediția nu e verificată automat)
  local day=$1 evidence=$2 kind draft=()
  kind=$(sed -n 's/^verificata=//p' "$evidence/rezumat.env")
  [ "$kind" = auto ] || draft=(--draft)
  gh pr create --repo "$repo" --base main --head "continut/mae-$day" "${draft[@]+"${draft[@]}"}" --assignee @me \
    --title "Ediția MAE din $day" --body-file "$evidence/pr.md"
}

case "$mode" in
  pregateste)
    evroot=${3:?directorul dovezilor}
    dry_run=${4:-}
    status=0
    git fetch -q --prune origin '+refs/heads/continut/mae-*:refs/remotes/origin/continut/mae-*'
    prs=$(gh api --paginate --slurp "repos/$repo/pulls?state=all&base=main&per_page=100" | mae_py -m pipeline.mae_auto prs --repo "$repo")
    days=$( { awk '{ print $3 }' <<< "$prs"
              git for-each-ref --format='%(refname:short)' 'refs/heads/continut/mae-*' 'refs/remotes/origin/continut/mae-*' \
                | sed -n 's#^\(origin/\)\{0,1\}continut/mae-\([0-9]\{4\}-[0-9]\{2\}-[0-9]\{2\}\)$#\2#p'
            } | sort -u)
    for day in $days; do
      [[ "$day" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || continue
      branch="continut/mae-$day"
      if git cat-file -e "origin/main:$(file_of "$day")" 2>/dev/null; then  # ediția e deja pe main
        if git show-ref -q --verify "refs/heads/$branch"; then
          say "$day: ediția e deja pe main; ramura locală $branch a rămas după merge (git curata o șterge)"
        fi
        continue
      fi
      open=$(awk -v d="$day" '$2 == "open" && $3 == d { print $1 " " $4; exit }' <<< "$prs")
      if [ -n "$open" ]; then
        echo "$day=${open#* }"
        continue
      fi
      local_ref="" remote_ref=""
      git show-ref -q --verify "refs/heads/$branch" && local_ref="refs/heads/$branch"
      git show-ref -q --verify "refs/remotes/origin/$branch" && remote_ref="refs/remotes/origin/$branch"
      if [ -z "$local_ref" ] && [ -z "$remote_ref" ]; then
        continue  # numai un PR închis, fără ramură: ediția se poate importa din nou
      fi
      # Un PR închis blochează numai ramura lui (același commit, sau orice ramură dacă API-ul nu dă commitul); o
      # publicare nouă după reimport e altă ramură.
      tip=$(git rev-parse "${local_ref:-$remote_ref}")
      closed=$(awk -v d="$day" -v t="$tip" '$2 == "closed" && $3 == d && ($5 == t || $5 == "-") { print $1; exit }' <<< "$prs")
      if [ -n "$closed" ]; then
        say "$day: PR-ul #$closed a fost închis fără merge, iar ramura $branch există încă; nu reimportez ediția. Ca să fie reimportată, șterge ramura (local și pe GitHub); ca să continue PR-ul, redeschide-l"
        echo "$day=-"
        status=1
        continue
      fi
      if [ -n "$local_ref" ] && [ -n "$remote_ref" ] && [ "$(git rev-parse "$local_ref")" != "$(git rev-parse "$remote_ref")" ]; then
        say "$day: ramura $branch diferă între local și GitHub; o las neatinsă, de rezolvat de mână"
        echo "$day=-"
        status=1
        continue
      fi
      ref=${local_ref:-$remote_ref}
      if ! single_commit "$ref" "$day"; then
        say "$day: ramura $branch nu e un singur commit semnat care adaugă numai $(file_of "$day"); o las neatinsă"
        echo "$day=-"
        status=1
        continue
      fi
      sha=$(git show "$ref:$(file_of "$day")" | sed -n 's/^sha256: *//p' | head -1)
      [[ "$sha" =~ ^[0-9a-f]{64}$ ]] || sha=-
      echo "$day=$sha"
      if ! evidence=$(evidence_for "$evroot" "$day" "$ref"); then
        say "$day: ramura $branch nu are PR, iar dovezile cu același YAML lipsesc din $evroot/$day; deschide PR-ul de mână"
        status=1
        continue
      fi
      if [ "$dry_run" = --dry-run ]; then
        say "--dry-run: $day: aș relua ramura $branch (push, dacă lipsește de pe GitHub, și PR-ul cu $evidence/pr.md)"
        continue
      fi
      if [ -z "$remote_ref" ] && ! git push -q -u origin "$local_ref:refs/heads/$branch"; then
        say "$day: push-ul ramurii $branch a eșuat din nou; rămâne pentru rularea următoare"
        status=1
        continue
      fi
      if ! open_pr "$day" "$evidence" >&2; then
        say "$day: ramura $branch e pe GitHub, PR-ul nu s-a putut deschide; rularea următoare reîncearcă"
        status=1
        continue
      fi
      say "$day: reluată: ramura $branch are acum PR"
    done
    echo gata  # rezumate_local.sh importă numai dacă lista edițiilor în așteptare e întreagă
    exit "$status"
    ;;
  publica)
    yaml=${3:?YAML-ul ediției}
    evidence=${4:?dovezile ediției}
    dry_run=${5:-}
    day=$(basename "$yaml" .yaml)
    [[ "$day" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || { say "nume de ediție neașteptat: $yaml"; exit 1; }
    file=$(file_of "$day")
    branch="continut/mae-$day"
    sha=$(sed -n 's/^sha256=//p' "$evidence/rezumat.env")
    kind=$(sed -n 's/^verificata=//p' "$evidence/rezumat.env")
    if ! [[ "$sha" =~ ^[0-9a-f]{64}$ && "$kind" =~ ^(auto|draft)$ ]] || ! cmp -s "$yaml" "$evidence/$day.yaml"; then
      say "$day: dovezile din $evidence nu se potrivesc cu $yaml; nu public"
      exit 1
    fi
    if git show-ref -q --verify "refs/heads/$branch" || git show-ref -q --verify "refs/remotes/origin/$branch"; then
      say "$day: ramura $branch există deja; nu o suprascriu"
      exit 1
    fi
    if [ "$dry_run" = --dry-run ]; then
      say "--dry-run: $day ($kind) ar merge pe $branch; YAML-ul și dovezile: $evidence"
      exit 0
    fi
    name=$(basename "$evidence")
    [[ "$name" =~ ^[0-9A-Za-z-]+$ ]] || { say "$day: nume de director de dovezi neașteptat: $name"; exit 1; }
    # Commitul se face într-un worktree detașat, iar ramura se creează numai după ce semnătura e verificată: o
    # oprire înainte (o eroare, Ctrl-C) nu lasă nicio ramură, iar `trap` șterge worktree-ul.
    tmp=$(mktemp -d)
    tree="$tmp/ramura"
    trap 'git worktree remove --force "$tree" 2>/dev/null || true; rm -rf "$tmp"' EXIT
    git worktree add -q --detach "$tree" origin/main
    cp "$yaml" "$tree/$file"
    git -C "$tree" add -- "$file"
    subject="Ediția MAE din $day ($([ "$kind" = auto ] && echo "verificată automat" || echo "draft, neverificată"))"
    if ! git -C "$tree" commit -S -q -m "$subject" \
        -m "Importată de scripts/rezumate_local.sh --mae. SHA-256: $sha. Dovezile au rămas local, în data/review/mae/$day/." \
        -m "Dovezile: data/review/mae/$day/$name, SHA-256 $sha"; then
      say "$day: commitul semnat a eșuat; nu fac push. YAML-ul și dovezile rămân în $evidence"
      exit 1
    fi
    if [ "$(git -C "$tree" log -1 --format=%G?)" != G ]; then
      say "$day: commitul nu are o semnătură bună; nu fac push. YAML-ul și dovezile rămân în $evidence"
      exit 1
    fi
    git branch "$branch" "$(git -C "$tree" rev-parse HEAD)"
    # De aici, ramura locală e bună și rămâne: un eșec se reia la rularea următoare (`pregateste`).
    if ! git push -q -u origin "$branch"; then
      say "$day: push-ul a eșuat; ramura locală $branch rămâne, iar rularea următoare o reia"
      exit 1
    fi
    if ! open_pr "$day" "$evidence"; then
      say "$day: ramura $branch e pe GitHub, PR-ul nu s-a putut deschide; rularea următoare reîncearcă"
      exit 1
    fi
    ;;
  *) say "mod necunoscut: $mode"; exit 2 ;;
esac
