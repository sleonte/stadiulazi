#!/usr/bin/env bash
# Verifică dacă un folder ține numai ce poate fi public.
#
#   scripts/check_public.sh [folder]   (implicit: rădăcina repo-ului)
#
# Într-un repo git verifică fișierele urmărite (git ls-files), deci fișierele private excluse local nu contează;
# într-un folder fără git verifică toate fișierele. Eșuează la un fișier care nu este în scripts/public_files.txt
# și la nume personale, căi absolute, trimiteri la fișiere private și orice seamănă cu date de autentificare.
# Rulează în CI (ci.yml, jobul `public`).
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
dir=${1:-$here/..}
allow_file="$here/public_files.txt"
cd "$dir"

allow=()
while IFS= read -r line; do
  [ -z "$line" ] || [ "${line:0:1}" = "#" ] || allow+=("$line")
done < "$allow_file"

files=()
if git rev-parse --is-inside-work-tree >/dev/null 2>&1 && [ "$(git rev-parse --show-toplevel)" = "$(pwd -P)" ]; then
  while IFS= read -r -d '' f; do files+=("$f"); done < <(git ls-files -z)
else
  while IFS= read -r -d '' f; do files+=("${f#./}"); done < <(find . -type f -print0)
fi

fail=0
for f in "${files[@]}"; do
  ok=0
  for a in "${allow[@]}"; do
    if [ "$f" = "$a" ] || [ "${f#"$a"/}" != "$f" ]; then ok=1; break; fi
  done
  if [ "$ok" -eq 0 ]; then
    echo "EȘEC: fișier în afara listei permise (scripts/public_files.txt): $f" >&2
    fail=1
  fi
done

# Textele licențelor, uv.lock și acest script (care ține tiparele) nu se caută.
scan=()
for f in "${files[@]}"; do
  case "$f" in LICENSE|LICENSE-content|uv.lock|scripts/check_public.sh) ;; *) scan+=("$f") ;; esac
done

check() {  # check <descriere> <tipar grep -E> [text permis, scos din fiecare potrivire înainte de retestare] [expresie sed aplicată întâi]
  local hits
  hits=$(printf '%s\0' "${scan[@]}" | xargs -0 grep -nIHE "$2" -- \
    | sed -E -e "${4:-}" -e "s#${3:-^\$}##g" | grep -E "$2" || true)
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
# cu octet și prinde și alte litere care se termină cu același octet. Contul `@sleonte` este permis numai ca
# proprietar la capătul unui rând din .github/CODEOWNERS: se scoate doar el, iar restul rândului se retestează.
# Numele proprietarului este permis numai ca operator, la începutul rândului „Cine răspunde” din nota de
# confidențialitate (templates/confidentialitate.html, hotărârea lui din 2026-12-05), în propoziția aprobată, o
# singură dată în fișier: se scoate doar el, la fel, iar o a doua asemenea propoziție face verificarea să eșueze.
check "nume personale" $'[Ss]tefan|\xc8\x98tefan|\xc8\x99tefan|\xc5\x9etefan|\xc5\x9ftefan|[Ll]eonte' 'github\.com/sleonte/stadiulazi' \
  's#^(\.github/CODEOWNERS:[0-9]+:[^#[:space:]][^[:space:]]*[[:space:]]+)@sleonte$#\1#; s#^(templates/confidentialitate\.html:[0-9]+:[[:space:]]*<p>)Stefan Leonte(, persoană fizică, care face acest site\.)#\1\2#'
note=0
for f in "${files[@]}"; do if [ "$f" = templates/confidentialitate.html ]; then note=1; fi; done
if [ "$note" -eq 1 ] \
  && [ "$(grep -cE '^[[:space:]]*<p>Stefan Leonte, ' templates/confidentialitate.html)" -gt 1 ]; then
  echo "EȘEC: nume personale (excepția notei de confidențialitate se aplică unei singure propoziții)" >&2
  fail=1
fi
# Portalul Comisiei are „/home/ro” în adresă: se scoate numai adresa întreagă, fără sufix, iar restul rândului se retestează.
check "căi locale absolute" '/Users/|/private/tmp|/home/[a-z]' '' \
  's#https://ec\.europa\.eu/implementing-eu-law/home/ro("|[[:space:]]|$)#\1#g'
check "adrese de e-mail personale" '[A-Za-z0-9._%+-]+@(gmail|yahoo|outlook|hotmail|icloud|proton)\.'
check "trimiteri la fișiere private" '(PLAN|CLAUDE)\.md|research/0|research/raw|design/prima-pagina/prototip|\.impeccable/questions'
check "date de autentificare" '(api[_-]?key|secret|token|passw(or)?d)[[:space:]]*[:=][[:space:]]*["'"'"'][^"'"'"'${}]{8,}|ghp_[A-Za-z0-9]{20,}|github_pat_|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY'
check "date de contact în teste sau în conținut" 'mcesr\.etat\.lu'

if [ "$fail" -ne 0 ]; then
  echo "verificările au eșuat ($dir)" >&2
  exit 1
fi
echo "fișiere verificate: ${#files[@]}; verificările au trecut"
