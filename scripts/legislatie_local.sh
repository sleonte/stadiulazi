#!/usr/bin/env bash
# Întreabă Portalul legislativ (legislatie.just.ro) de pe calculatorul proprietarului și pune rezultatul pe
# ramura `data`, de unde îl ia rularea zilnică următoare.
#
#   scripts/legislatie_local.sh            întreabă portalul și face push pe `data`
#   scripts/legislatie_local.sh --dry-run  întreabă portalul și arată ce s-ar schimba, fără commit și push
#
# De ce: portalul refuză runner-ele GitHub (IP-uri Microsoft din SUA, verificat la 2026-12-01), dar răspunde
# din România. Rularea zilnică nu îl mai întreabă (LEGISLATIE=remote): păstrează rezultatele anterioare și
# scrie în arhivă lista directivelor urmărite azi (`celexes`). Scriptul acesta ia cea mai nouă arhivă de pe
# `data`, întreabă portalul pentru acele directive (pipeline/legislatie.py:main, cel mult 20 de minute) și o
# înlocuiește. Se pornește numai de mână (decizia proprietarului din 2026-12-01: nimic din afară nu
# pornește cod pe calculatorul lui); cât timp nu este rulat, site-ul păstrează ultimele rezultate.
#
# Lucrează într-un worktree temporar al ramurii `data`, deci nu atinge arborele de lucru. Commit-ul păstrează
# mesajul "Datele din <zi>" al zilei arhivei: verificarea `due` din daily.yml se uită la mesajul ultimului
# commit de pe `data`.
set -euo pipefail

dry_run=false
case "${1:-}" in
  "") ;;
  --dry-run) dry_run=true ;;
  *) echo "folosire: $0 [--dry-run]" >&2; exit 2 ;;
esac

root=$(git rev-parse --show-toplevel)
cd "$root"
work=$(mktemp -d)
fresh="$work/legislatie_ro.json"
tree="$work/data"
cleanup() {
  git worktree remove --force "$tree" 2>/dev/null || true
  rm -rf "$work"
}
trap cleanup EXIT

latest_in() {  # cea mai nouă arhivă a portalului dintr-un checkout al ramurii data
  find "$1/data/raw" -path '*/_registry/legislatie_ro.json' | sort | tail -1
}

git fetch -q origin data
git worktree add -q --detach "$tree" FETCH_HEAD
latest=$(latest_in "$tree")
if [ -z "$latest" ]; then
  echo "pe ramura data nu există nicio arhivă a Portalului legislativ; rulează întâi rularea zilnică" >&2
  exit 1
fi
echo "arhiva rulării zilnice: ${latest#"$tree"/}"
uv run python -m pipeline.legislatie "$latest" "$fresh"

for attempt in 1 2 3; do
  latest=$(latest_in "$tree")
  rel=${latest#"$tree"/}
  [[ "$rel" =~ ^data/raw/([0-9]{4}-[0-9]{2}-[0-9]{2})/_registry/legislatie_ro\.json$ ]]
  day=${BASH_REMATCH[1]}
  cp "$fresh" "$latest"
  # `add -u`: fișierul este urmărit pe `data`, dar `data/` este exclus local (.git/info/exclude), iar `add` simplu
  # iese atunci cu codul 1 („paths are ignored”), deși îl pune în index, și set -e oprea scriptul.
  git -C "$tree" add -u -- "$rel"
  if git -C "$tree" diff --cached --quiet; then
    echo "nimic nou față de ramura data"
    exit 0
  fi
  if $dry_run; then
    git -C "$tree" diff --cached --stat
    echo "--dry-run: fără commit și push"
    exit 0
  fi
  # --no-verify: hook-ul pre-commit (scripts/check_public.sh) păzește fișierele publice de pe `main`; pe `data`
  # scriptul lui nu există, deci hook-ul cade la orice commit acolo.
  git -C "$tree" commit --no-verify -qm "Datele din $day" -m "Portalul legislativ, întrebat din România (scripts/legislatie_local.sh)."
  if git -C "$tree" push -q origin HEAD:data; then
    echo "salvat pe ramura data, în $rel; rularea zilnică următoare îl pune pe site"
    exit 0
  fi
  # O rulare zilnică a salvat între timp: se reia de la ramura nouă, cu același rezultat.
  echo "push refuzat (ramura data s-a schimbat între timp); reîncerc"
  git -C "$tree" fetch -q origin data
  git -C "$tree" reset -q --hard FETCH_HEAD
done
echo "push-ul pe ramura data a eșuat de trei ori" >&2
exit 1
