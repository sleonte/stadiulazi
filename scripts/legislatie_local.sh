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
# înlocuiește; dacă între timp arhiva s-a schimbat, pune în ea numai rezultatele noi (pipeline/legislatie.py:merge).
# Se pornește numai de mână (decizia proprietarului din 2026-12-01: nimic din afară nu pornește cod pe calculatorul
# lui); cât timp nu este rulat, site-ul păstrează ultimele rezultate.
#
# Lucrează într-un worktree temporar al ramurii `data`, deci nu atinge arborele de lucru. Commit-ul poartă
# mesajul "Datele din <zi>" al zilei arhivei; nu încheie ziua pentru verificarea `due` din daily.yml, care caută
# în istoricul ramurii commit-ul lui save-state (scripts/completa_zilei.py).
set -euo pipefail

dry_run=false
case "${1:-}" in
  "") ;;
  --dry-run) dry_run=true ;;
  *) echo "folosire: $0 [--dry-run]" >&2; exit 2 ;;
esac

root=$(git rev-parse --show-toplevel)
cd "$root"
# Progresul stă în afara directorului temporar (șters la ieșire): o execuție întreruptă (Ctrl-C, o eroare) nu pierde
# interogările făcute; execuția următoare le folosește și nu mai întreabă azi aceleași directive. Se șterge numai după
# ce rezultatul a ajuns pe ramura data (sau acolo era deja același, verificat).
progress="$(cd "$(git rev-parse --git-common-dir)" && pwd)/legislatie-progres.json"
# O singură execuție pe repo, de la citirea progresului până la ștergerea lui: blocarea (flock) ține cât e deschis
# descriptorul 9, deci dispare singură și dacă scriptul e oprit brusc.
exec 9>"${progress%.json}.lock"
lock_status=0
uv run python -c 'import fcntl, sys
try:
    fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(75)' || lock_status=$?
if [ "$lock_status" -eq 75 ]; then
  echo "o altă execuție a scriptului rulează pentru acest repo; ies" >&2
  exit 1
elif [ "$lock_status" -ne 0 ]; then
  echo "nu pot lua blocarea ${progress%.json}.lock (uv run python a ieșit cu $lock_status); ies" >&2
  exit 1
fi
# Un proces lăsat de git în fundal (git gc --auto, credential-cache) ar moșteni descriptorul și ar ține blocarea
# după ieșirea scriptului: git nu îl primește.
git() { command git "$@" 9>&-; }
work=$(mktemp -d)
fresh="$work/legislatie_ro.json"
tree="$work/data"
# Anunțul MAE, strict informativ: după ce rezultatul portalului a fost salvat (sau scriptul a decis că nu are ce
# salva), o descoperire rapidă a edițiilor noi ale Anexei 2 (pipeline/mae_auto.py anunta). Nu importă nimic și nu
# atinge ramura data; orice eșec dă un avertisment pe o linie, iar codul de ieșire al scriptului rămâne cel al
# căutării în Monitorul Oficial. Rulează după eliberarea lacătului (o a doua pornire a scriptului nu mai e
# refuzată cât durează anunțul), într-un subshell fără `set -e` și fără rețea pentru uv (--offline: un mediu de
# refăcut face pasul să eșueze repede). Termenul (MAE_ANUNT_SECUNDE, implicit 30) cuprinde tot pasul, cu
# pornirea lui uv și a lui Python: la capăt, grupul de procese al anunțului e oprit (`set -m` îi dă grupul lui),
# iar după ieșirea lui uv orice proces rămas în grup e oprit cu KILL.
# Python are un termen al lui, cu 5 secunde mai scurt, ca să spună singur ce a rămas nefăcut.
announce_mae() {
  (
    set +e -m
    cd "$root" || exit 1
    limit=${MAE_ANUNT_SECUNDE:-30}
    [[ "$limit" =~ ^[0-9]+$ ]] && [ "$limit" -ge 2 ] || limit=30
    inner=$((limit > 6 ? limit - 5 : 1))
    uv run --offline python -m pipeline.mae_auto anunta --content content/mae --raw data/raw/mae \
      --ledger data/raw/mae/vazute.json --timeout "$inner" < /dev/null &
    pid=$!
    ( sleep "$limit"; kill -TERM -- "-$pid"; sleep 2; kill -KILL -- "-$pid" ) < /dev/null > /dev/null 2>&1 &
    watchdog=$!
    { wait "$pid"; } 2> /dev/null  # fără raportul de job al lui bash („Terminated”)
    rc=$?
    # Ce a mai rămas din grupul anunțului (un copil care ignoră TERM sau care a supraviețuit lui uv) se oprește
    # oricum, apoi paznicul.
    kill -KILL -- "-$pid" 2> /dev/null
    kill -- "-$watchdog" 2> /dev/null
    if [ "$rc" -ge 128 ]; then
      echo "avertisment: anunțul MAE a depășit $limit s și a fost oprit; rulează scripts/rezumate_local.sh --mae" >&2
      exit 0
    fi
    exit "$rc"
  ) 9>&- || echo "avertisment: anunțul MAE nu s-a putut face (mae.ro, PDF-ul sau mediul Python); rulează scripts/rezumate_local.sh --mae" >&2
}
cleanup() {
  local rc=$?
  git worktree remove --force "$tree" 2>/dev/null || true
  rm -rf "$work"
  exec 9>&-  # lacătul scriptului se eliberează înaintea anunțului
  if [ "$rc" -eq 0 ]; then announce_mae || true; fi
  exit "$rc"
}
trap cleanup EXIT

latest_in() {  # cea mai nouă arhivă a portalului dintr-un checkout al ramurii data; gol dacă nu există
  [ -d "$1/data/raw" ] || return 0
  find "$1/data/raw" -path '*/_registry/legislatie_ro.json' | sort | tail -1
}

# O rulare zilnică în curs ar suprascrie push-ul la salvarea stării; save-state o oprește atunci (daily.yml), dar
# ziua trebuie reluată. Înainte de push, scriptul așteaptă ca rulările daily.yml pornite sau în coadă să se
# termine. Folosește `gh` (contul care vede repo-ul: GH_CONFIG_DIR, dacă e altul decât cel implicit); fără el,
# doar avertizează. Reduce riscul, nu îl elimină: o rulare poate porni chiar după verificare.
# Repo-ul întrebat e cel în care se face push (origin), nu cel ales de gh (GH_REPO, GH_HOST sau alt remote ar
# putea arăta un fork sau altă instanță). Aliasurile SSH (git@github-personal:o/r) se rezolvă cu `ssh -G`. Dacă
# origin are mai multe destinații de push sau una care nu e pe github.com, verificarea nu se face.
ssh_hostname() {  # gazdă [utilizator]: numele real al gazdei, după ~/.ssh/config; gol pentru un nume suspect
  [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || return 0
  $custom_ssh && return 0  # git folosește altă comandă SSH (alt fișier de configurare, de ex.): nu o putem reproduce
  local opt=()  # utilizatorul din adresă contează pentru regulile Match din ~/.ssh/config
  if [ -n "${2:-}" ]; then
    [[ "$2" =~ ^[A-Za-z0-9_][A-Za-z0-9._-]*$ ]] || return 0
    opt=(-l "$2")
  fi
  ssh -G "${opt[@]+"${opt[@]}"}" "$1" 2>/dev/null | awk '$1 == "hostname" { print $2; exit }' || true
}
github_repo_of() {  # o/r pentru o adresă de push pe github.com; gol altfel
  local url=$1 rest auth host path user
  case "$url" in
    https://* | ssh://*)  # [user@]gazdă[:port]/cale; utilizatorul se caută numai înaintea primului /
      rest=${url#*://}; auth=${rest%%/*}; path=${rest#*/}; [ "$path" != "$rest" ] || return 0
      host=${auth##*@}; host=${host%%:*}; user=""; [ "$auth" = "${auth#*@}" ] || user=${auth%@*}
      if [[ "$url" == ssh://* ]]; then host=$(ssh_hostname "$host" "$user"); fi ;;
    *)  # user@gazdă:cale, cu un singur @ și fără / înaintea primului :
      auth=${url%%:*}; [ "$auth" != "$url" ] || return 0
      [[ "$auth" =~ ^[^@/]+@[^@/]+$ ]] || return 0
      path=${url#*:}; host=$(ssh_hostname "${auth#*@}" "${auth%@*}") ;;
  esac
  host=$(printf '%s' "$host" | LC_ALL=C tr '[:upper:]' '[:lower:]')  # numele de gazdă nu țin cont de majuscule
  [ "$host" = github.com ] || return 0
  path=${path%/}; path=${path%.git}
  if [[ "$path" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]; then echo "$path"; fi
}
gh_repo=""  # se află după crearea worktree-ului din care se face push
custom_ssh=false
daily_active() {  # numărul de rulări daily.yml neterminate pe main; gol dacă gh nu poate răspunde
  local n status failed=false
  # Filtrul de stare se aplică pe server, înaintea limitei: o rulare veche reluată nu se pierde printre cele încheiate.
  # Ordinea urmează ciclul de viață, cu in_progress la urmă: o rulare care avansează între cereri e văzută măcar o dată.
  # Prima stare cu o rulare răspunde; „necunoscut” (gol) numai dacă o cerere a eșuat și nicio rulare n-a fost găsită.
  for status in requested pending waiting queued in_progress; do
    # După termen nu mai pornește nicio interogare; „expirat” ajunge la wait_daily, care oprește scriptul.
    if [ -n "$wait_deadline" ] && [ "$SECONDS" -ge "$wait_deadline" ]; then echo expirat; return 0; fi
    if [ -z "$gh_repo" ]; then return 0; fi
    if n=$(gh run list --repo "github.com/$gh_repo" --workflow daily.yml --branch main --status "$status" --limit 100 --json databaseId \
      --jq length 2>/dev/null) && [[ "$n" =~ ^[0-9]+$ ]]; then
      if [ "$n" -gt 0 ]; then echo "$n"; return 0; fi
    else
      failed=true
    fi
  done
  $failed || echo 0
}
GH_WARN="rularea zilnică în curs, dacă există, va eșua la save-state și va trebui pornită una nouă (verifică gh auth status)"
wait_deadline=""  # un singur termen pentru toate așteptările dinaintea unei etape; se golește între etape
gh_gave_up=false
deadline_hit() {
  echo "termenul de 75 de minute de așteptare a trecut, iar daily.yml poate rula încă; reia scriptul după ce se termină" >&2
  exit 1
}
wait_daily() {  # iese cu 0 numai dacă a așteptat o rulare
  local n misses=0 left
  $gh_gave_up && return 1
  [ -n "$wait_deadline" ] || wait_deadline=$((SECONDS + 4500))  # build are timeout 60 de minute, plus deploy și save-state
  n=$(daily_active)
  [ "$n" = expirat ] && deadline_hit
  if ! [[ "$n" =~ ^[0-9]+$ ]]; then
    echo "avertisment: nu pot verifica rulările daily.yml cu gh; $GH_WARN" >&2
    return 1
  fi
  [ "$n" -eq 0 ] && return 1
  echo "daily.yml rulează (cel puțin $n rulări neterminate); aștept să se termine"
  while [ "$n" != 0 ]; do
    left=$((wait_deadline - SECONDS))
    [ "$left" -le 0 ] && deadline_hit
    sleep $((left < 30 ? left : 30))
    # Termenul se verifică și după somn, înainte de o nouă interogare; o interogare deja pornită (câteva secunde) se termină.
    [ "$SECONDS" -ge "$wait_deadline" ] && deadline_hit
    n=$(daily_active)
    [ "$n" = expirat ] && deadline_hit
    if [[ "$n" =~ ^[0-9]+$ ]]; then
      misses=0
    else
      misses=$((misses + 1))
      if [ "$misses" -ge 5 ]; then  # o rulare era activă: se renunță numai după mai multe eșecuri la rând
        echo "avertisment: gh nu mai răspunde de 5 ori la rând; continui fără să mai aștept; $GH_WARN" >&2
        gh_gave_up=true  # până la sfârșit scriptul nu mai așteaptă, deci nu mai poate depăși termenul
        break
      fi
      n=1
    fi
  done
}

data_unverified=false  # data_current nu a putut întreba remote-ul: progresul nu se șterge
data_current() {  # ramura data de pe remote e încă cea din worktree; dacă nu se poate afla, se presupune că da
  if ! git -C "$tree" fetch -q origin data; then
    echo "avertisment: nu pot verifica dacă ramura data s-a schimbat; rezultatul e același cu arhiva citită ultima dată, nu știu dacă și cu cea de acum" >&2
    data_unverified=true
    return 0
  fi
  [ "$(git -C "$tree" rev-parse FETCH_HEAD)" = "$(git -C "$tree" rev-parse HEAD)" ]
}
reload_data() {  # aduce ramura data din nou și găsește cea mai nouă arhivă; oprește scriptul dacă nu mai există
  git -C "$tree" fetch -q origin data
  git -C "$tree" reset -q --hard FETCH_HEAD
  latest=$(latest_in "$tree")
  if [ -z "$latest" ]; then
    echo "pe ramura data nu mai există nicio arhivă a Portalului legislativ; nu salvez nimic" >&2
    exit 1
  fi
}

git fetch -q origin data
git worktree add -q --detach "$tree" FETCH_HEAD
# Destinația se citește din worktree-ul care face push: configurația (de ex. includeIf "onbranch:") poate da alt
# pushurl pe ramura curentă a folderului de lucru decât pe HEAD-ul detașat al worktree-ului.
push_urls=$(git -C "$tree" remote get-url --push --all origin 2>/dev/null) || push_urls=""
custom_ssh=false
if [ -n "${GIT_SSH_COMMAND:-}${GIT_SSH:-}" ] || [ -n "$(git -C "$tree" config core.sshCommand 2>/dev/null || true)" ]; then
  custom_ssh=true
fi
if [ -n "$push_urls" ] && [ "$(printf '%s\n' "$push_urls" | wc -l)" -eq 1 ]; then
  gh_repo=$(github_repo_of "$push_urls") || gh_repo=""
fi
[ -n "$gh_repo" ] || echo "avertisment: origin nu are o singură destinație de push recunoscută pe github.com; nu pot verifica rulările daily.yml" >&2
latest=$(latest_in "$tree")
if [ -z "$latest" ]; then
  echo "pe ramura data nu există nicio arhivă a Portalului legislativ; rulează întâi rularea zilnică" >&2
  exit 1
fi
# Rezultatul portalului stă în directorul temporar: o rulare zilnică deja pornită se așteaptă dinainte, nu după 20 de minute.
if ! $dry_run && wait_daily; then
  reload_data
fi
wait_deadline=""  # termenul de dinaintea portalului nu se aplică și așteptărilor dinaintea push-ului
echo "arhiva rulării zilnice: ${latest#"$tree"/}"
base_rel=${latest#"$tree"/}
base_blob=$(git hash-object "$latest")
base="$work/interogata.json"  # arhiva interogată, pentru îmbinarea cu una schimbată între timp
cp "$latest" "$base"
accepted="$work/intrebate.json"  # directivele care au primit un rezultat nou
uv run python -m pipeline.legislatie "$latest" "$fresh" "$accepted" "$progress"

pushes=0  # numai push-urile refuzate consumă încercări; așteptarea unei rulări zilnice nu
while [ "$pushes" -lt 3 ]; do
  rel=${latest#"$tree"/}
  [[ "$rel" =~ ^data/raw/([0-9]{4}-[0-9]{2}-[0-9]{2})/_registry/legislatie_ro\.json$ ]]
  day=${BASH_REMATCH[1]}
  # Rezultatul e calculat pe lista de directive din arhiva interogată. Dacă între timp ramura are altă arhivă (o zi nouă)
  # sau altă versiune a ei, copierea ar înlocui lista nouă cu cea veche: în arhiva nouă intră numai rezultatele
  # proaspete, pentru directivele pe care le urmărește încă, fără să le înlocuiască pe cele mai noi (legislatie.merge).
  if [ "$rel" = "$base_rel" ] && [ "$(git hash-object "$latest")" = "$base_blob" ]; then
    cp "$fresh" "$latest"
  else
    echo "arhiva de pe ramura data s-a schimbat de la interogare ($base_rel -> $rel); pun în ea numai rezultatele proaspete"
    if ! uv run python -m pipeline.legislatie merge "$base" "$fresh" "$accepted" "$latest" "$work/imbinata.json" "$progress"; then
      echo "nu pot îmbina rezultatul cu arhiva nouă; nu o suprascriu. Rulează scriptul din nou." >&2
      exit 1
    fi
    cp "$work/imbinata.json" "$latest"
  fi
  # `add -u`: fișierul este urmărit pe `data`, dar `data/` este exclus local (.git/info/exclude), iar `add` simplu
  # iese atunci cu codul 1 („paths are ignored”), deși îl pune în index, și set -e oprea scriptul.
  git -C "$tree" add -u -- "$rel"
  if git -C "$tree" diff --cached --quiet; then
    # Un rezultat primit acum poate fi identic cu cel de pe ramura citită, dar o rulare zilnică poate publica între
    # timp o arhivă nouă, care l-ar amâna din nou: înainte de ieșire, se așteaptă rularea și se verifică ramura.
    # `accepted` cuprinde și rezultatele păstrate în progres (chiar identice cu cele din arhivă): dacă ramura s-a
    # schimbat, toate se reevaluează față de arhiva nouă (`merge`), fără cereri noi, înainte ca progresul să fie șters.
    if ! $dry_run && [ "$(cat "$accepted" 2>/dev/null || echo '[]')" != "[]" ] && { wait_daily || ! data_current; }; then
      reload_data
      continue
    fi
    echo "nimic nou față de ramura data"
    if $data_unverified; then
      echo "progresul rămâne în $progress: execuția următoare verifică din nou ramura data" >&2
    else
      $dry_run || rm -f "$progress"
    fi
    exit 0
  fi
  if $dry_run; then
    git -C "$tree" diff --cached --stat
    echo "--dry-run: fără commit și push"
    exit 0
  fi
  if wait_daily; then
    # Rularea poate să fi salvat între timp: se reia de la ramura nouă; dacă arhiva s-a schimbat, rezultatul se
    # îmbină cu ea, altfel se copiază același rezultat.
    reload_data
    continue
  fi
  # --no-verify: hook-ul pre-commit (scripts/check_public.sh) păzește fișierele publice de pe `main`; pe `data`
  # scriptul lui nu există, deci hook-ul cade la orice commit acolo.
  git -C "$tree" commit --no-verify -qm "Datele din $day" -m "Portalul legislativ, întrebat din România (scripts/legislatie_local.sh)."
  if git -C "$tree" push -q origin HEAD:data; then
    echo "salvat pe ramura data, în $rel; rularea zilnică următoare îl pune pe site"
    rm -f "$progress"
    exit 0
  fi
  pushes=$((pushes + 1))
  # O rulare zilnică a salvat între timp: se reia de la ramura nouă (îmbinată, dacă arhiva s-a schimbat).
  echo "push refuzat (ramura data s-a schimbat între timp); reîncerc"
  reload_data
done
echo "push-ul pe ramura data a eșuat de trei ori" >&2
exit 1
