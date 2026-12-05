#!/usr/bin/env bash
# Pașii de indexare din jobul `deploy` (daily.yml, publica.yml): lastmod în sitemap, dateModified în JSON-LD,
# indexare.json pe site și cheia IndexNow. Rulează din rădăcina jobului, unde stă site/; scriptul și
# pipeline/indexare.py vin dintr-un checkout restrâns în seo-tools/ (fără mediul proiectului: numai bash, curl,
# jq și python3 al runner-ului, cu biblioteca standard).
#
# Niciun pas de aici nu oprește publicarea: în workflow au `continue-on-error`, iar un eșec lasă site-ul
# build-ului, fără lastmod, publicabil. Regulile și ordinea pașilor: docs/operare.md, „Indexare”.
#
#   indexare_deploy.sh citeste <fișier>   starea servită (SITE/indexare.json) în <fișier>; scrie stare=valid,
#                                         absent (404) sau necunoscut (rețea, alt cod) în $GITHUB_OUTPUT
#   indexare_deploy.sh aplica             pune site-seo/ (scris de finalizare) în locul lui site/, cu paza
#                                         fișierelor; scrie mutat=da numai la reușită; site/ al build-ului rămâne
#                                         ca site-build/ (plasa din workflow îl readuce dacă site/ lipsește)
#   indexare_deploy.sh pastreaza <servit> <stare> <rezervă>
#                                         numai fără mutat=da (finalizarea sau mutarea au eșuat): scoate din
#                                         site/ manifestul și amprentele venite cu build-ul și pune starea cea
#                                         mai nouă validă, ca publicarea următoare să compare cu ea
#   indexare_deploy.sh cheie              site/<INDEXNOW_KEY>.txt, dacă cheia are forma cerută de IndexNow
#   indexare_deploy.sh domeniu            așteaptă ca DOMENIU să servească site/versiune.json (și cheia)
#
# Variabile: SITE (pages.dev, pentru citeste), DOMENIU (adresa publică, pentru domeniu), AZI și BAZA (pentru
# validare), INDEXNOW_KEY (cheie și domeniu; poate lipsi), TRIES, PAUSE și WAIT (doar pentru teste).
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
indexare="$here/../pipeline/indexare.py"
KEY_RE='^[A-Za-z0-9-]{8,128}$'

output() { if [ -n "${GITHUB_OUTPUT:-}" ]; then echo "$1" >> "$GITHUB_OUTPUT"; fi; }

install_state() {  # copie într-un temporar nou (mktemp), apoi redenumire: site/indexare.json e întreg sau lipsește
  local tmp
  tmp=$(mktemp site/.indexare.XXXXXX) || return 1
  if ! cp "$1" "$tmp" || ! chmod 644 "$tmp" || ! mv -f "$tmp" site/indexare.json; then  # 644, ca la finalizare
    rm -f "$tmp"
    rm -rf site/indexare.json
    return 1
  fi
}

valid() {  # fișierul e un indexare.json valid (aceleași reguli ca la finalizare)
  [ -f "$1" ] && python3 -I "$indexare" valideaza "$1" --azi "${AZI:?}" --baza "${BAZA:?}" > /dev/null
}

case "${1:-}" in
  citeste)
    dest=${2:?fișierul de scris}
    mkdir -p "$(dirname "$dest")"
    # Buget: 3 încercări de cel mult 12 s, cu 2 s între ele, sub limita de 1 minut a pasului.
    for i in $(seq 1 "${TRIES:-3}"); do
      # Cu --max-filesize și fără || pe cod: un transfer întrerupt sau prea mare iese nenul, deci „necunoscut”.
      if ! code=$(curl -sS --max-time 12 --max-filesize 2000000 -o "$dest" -w '%{http_code}' "${SITE:?}/indexare.json?t=$(date +%s%N)"); then
        code="eroare ${code:-}"
      fi
      case "$code" in
        200) output stare=valid; echo "starea servită: citită"; exit 0 ;;
        404) rm -f "$dest"; output stare=absent; echo "starea servită: absentă (404)"; exit 0 ;;
      esac
      echo "încercarea $i: cod ${code:-fără răspuns}"
      if [ "$i" -lt "${TRIES:-3}" ]; then sleep "${PAUSE:-2}"; fi
    done
    rm -f "$dest"
    output stare=necunoscut
    echo "::warning::starea servită nu a putut fi citită; finalizarea folosește rezerva build-ului"
    ;;
  aplica)
    # Paza: candidatul are aceleași fișiere și același versiune.json; în plus indexare.json, fără amprente.
    test -f site-seo/indexare.json
    cmp site/versiune.json site-seo/versiune.json
    diff <(cd site && find . \( -type f -o -type l \) ! -path ./indexare.json ! -path ./indexare-amprente.json | sort) \
         <(cd site-seo && find . \( -type f -o -type l \) ! -path ./indexare.json ! -path ./indexare-amprente.json | sort)
    if ! mv -T site site-build; then
      echo "::warning::mutarea nu a pornit; se publică site-ul build-ului"
      exit 1
    fi
    if ! mv -T site-seo site; then
      mv -T site-build site || echo "::error::site/ nu a putut fi refăcut (îl reface pasul următor)"
      echo "::warning::candidatul nu a putut fi pus în loc; se publică site-ul build-ului"
      exit 1
    fi
    output mutat=da
    echo "indexarea e pusă în site/"
    ;;
  pastreaza)
    # Numai când indexarea NU s-a aplicat (workflow-ul o cheamă doar fără mutat=da): ce e în site/ vine din
    # artefactul build-ului, deci nu e o stare finalizată și nu se publică, oricare ar fi conținutul lui.
    servit=${2:?} stare=${3:?} rezerva=${4:?}
    # rm -rf: un nume venit din artefact poate fi și director; după ștergere, mv nu are unde să intre.
    rm -rf site/indexare.json site/indexare-amprente.json
    if [ "$stare" = valid ] && valid "$servit" && install_state "$servit"; then
      echo "::notice::indexarea nu s-a aplicat; se păstrează starea servită"
    elif valid "$rezerva" && install_state "$rezerva"; then
      echo "::notice::indexarea nu s-a aplicat; se păstrează starea citită de build"
    else
      echo "::warning::indexarea nu s-a aplicat și nu există o stare validă de păstrat; istoricul lastmod se pierde"
    fi
    ;;
  cheie)
    if ! [[ "${INDEXNOW_KEY:-}" =~ $KEY_RE ]]; then
      echo "::warning::INDEXNOW_KEY lipsește sau nu are forma cerută; IndexNow se sare"
      exit 0
    fi
    printf '%s' "$INDEXNOW_KEY" > "site/$INDEXNOW_KEY.txt"
    echo "cheia IndexNow e în site/"
    ;;
  domeniu)
    want=$(jq -cS . site/versiune.json)
    key=""
    if [[ "${INDEXNOW_KEY:-}" =~ $KEY_RE ]]; then key=$INDEXNOW_KEY; fi
    deadline=$((SECONDS + ${WAIT:-90}))  # sub limita de 2 minute a pasului, cu ultima încercare
    while [ "$SECONDS" -lt "$deadline" ]; do
      # Fiecare răspuns trebuie să fi venit întreg (curl reușit) și să fie egal cu ce așteptăm: un transfer
      # întrerupt nu confirmă nimic, chiar dacă partea sosită arată corect.
      if got=$(curl -fsS --max-time 10 "${DOMENIU:?}/versiune.json?t=$(date +%s%N)") \
          && got=$(printf '%s' "$got" | jq -cS .) && [ "$got" = "$want" ]; then
        if [ -z "$key" ] || { got_key=$(curl -fsS --max-time 10 "$DOMENIU/$key.txt?t=$(date +%s%N)") \
            && [ "$got_key" = "$key" ]; }; then
          echo "domeniul servește această publicare"
          exit 0
        fi
      fi
      sleep "${PAUSE:-5}"
    done
    echo "::warning::domeniul nu servește această publicare; IndexNow se sare"
    exit 1
    ;;
  *)
    echo "folosire: $0 citeste|aplica|pastreaza|cheie|domeniu" >&2
    exit 2
    ;;
esac
