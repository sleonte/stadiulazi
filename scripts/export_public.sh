#!/usr/bin/env bash
# Copiază fișierele destinate repo-ului public într-un folder gol, apoi verifică copia.
#
#   scripts/export_public.sh <folder-gol-sau-nou>
#
# Listă de fișiere permise, nu de fișiere interzise: tot ce nu e numit aici rămâne privat (research/,
# design/, PLAN.md, CLAUDE.md, data/, site/, fișierele editorului și ale uneltelor). Verificările eșuează
# la nume personale, căi absolute, trimiteri la fișiere private și orice seamănă cu date de autentificare.
# Fiecare fișier exportat se citește totuși o dată, înainte de primul push.
set -euo pipefail

dest=${1:?folderul de destinație}
src=$(cd "$(dirname "$0")/.." && pwd)

if [ -e "$dest" ] && [ -n "$(ls -A "$dest")" ]; then
  echo "refuz: $dest nu este gol" >&2
  exit 1
fi
mkdir -p "$dest"

ALLOW=(
  pipeline templates static content tests scripts worker/trigger.js .github
  pyproject.toml uv.lock .python-version .gitignore
  README.md PRODUCT.md DESIGN.md .impeccable/design.json
  LICENSE LICENSE-content NOTICE SECURITY.md CONTRIBUTING.md
)

cd "$src"
for path in "${ALLOW[@]}"; do
  mkdir -p "$dest/$(dirname "$path")"
  cp -R "$path" "$dest/$path"
done
find "$dest" \( -name __pycache__ -o -name .DS_Store -o -name '*.pyc' \) -prune -exec rm -rf {} +

cd "$dest"
fail=0
check() {  # check <descriere> <tipar grep -E> [text permis, scos din fiecare potrivire înainte de retestare]
  local hits
  hits=$(grep -rnIE --exclude=LICENSE --exclude=LICENSE-content --exclude=uv.lock --exclude=export_public.sh "$2" . \
    | sed -E "s#${3:-^\$}##g" | grep -E "$2" || true)
  if [ -n "$hits" ]; then
    echo "EȘEC: $1" >&2
    echo "$hits" | cut -c1-200 >&2
    fail=1
  fi
}
# Prenumele scris cu „Ș”: cele patru forme ale literei, date ca octeți UTF-8 ($'…'), ca tiparul să nu
# depindă de cum e salvat fișierul și ca o normalizare a diacriticelor să nu le poată contopi: cu virgulă,
# U+0218 (c8 98) și U+0219 (c8 99); cu sedilă, U+015E (c5 9e) și U+015F (c5 9f). Sunt alternative între
# șiruri întregi, nu o clasă între paranteze drepte: în localizarea C, grep citește o asemenea clasă octet
# cu octet și prinde și alte litere care se termină cu același octet.
check "nume personale" $'[Ss]tefan|\xc8\x98tefan|\xc8\x99tefan|\xc5\x9etefan|\xc5\x9ftefan|[Ll]eonte' 'github\.com/sleonte/stadiulazi'
check "căi locale absolute" '/Users/|/private/tmp|/home/[a-z]'
check "adrese de e-mail personale" '[A-Za-z0-9._%+-]+@(gmail|yahoo|outlook|hotmail|icloud|proton)\.'
check "trimiteri la fișiere private" '(PLAN|CLAUDE)\.md|research/0|research/raw|design/prima-pagina/prototip|\.impeccable/questions'
check "date de autentificare" '(api[_-]?key|secret|token|passw(or)?d)[[:space:]]*[:=][[:space:]]*["'"'"'][^"'"'"'${}]{8,}|ghp_[A-Za-z0-9]{20,}|github_pat_|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY'
check "date de contact în teste sau în conținut" 'mcesr\.etat\.lu'

if [ "$fail" -ne 0 ]; then
  echo "export scris în $dest, dar verificările au eșuat" >&2
  exit 1
fi
echo "fișiere exportate în $dest: $(find . -type f | wc -l | tr -d ' '); verificările au trecut"
