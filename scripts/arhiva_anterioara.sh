#!/usr/bin/env bash
# Despachetează arhiva brută a rulării anterioare, rezerva pentru o rulare în care registrul Comisiei nu răspunde
# (pipeline/registru_anterior.py). Folosit de daily.yml; un eșec de aici nu oprește rularea, ci numai o lasă fără
# rezervă.
#
#   scripts/arhiva_anterioara.sh <folderul cu raw-<zi>.tar.gz> <sha256> <destinația, de ex. data/raw-anterior>
#
# Arhiva trebuie să aibă exact acel sha256 și un singur folder, <zi>/, numai cu fișiere și foldere obișnuite. Destinația
# se înlocuiește în întregime și apare numai la sfârșit: niciodată o arhivă pe jumătate.
set -euo pipefail
shopt -s nullglob

incoming=${1:?folderul cu arhiva}
want=${2:?sha256-ul arhivei}
dest=${3:?destinația}

archives=("$incoming"/raw-*.tar.gz)
[ "${#archives[@]}" -eq 1 ] || { echo "arhive găsite în $incoming: ${#archives[@]}, nu una" >&2; exit 1; }
archive=${archives[0]}
day=$(basename "$archive" .tar.gz)
day=${day#raw-}
[[ "$day" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || { echo "nume neașteptat: $archive" >&2; exit 1; }
[[ "$want" =~ ^[0-9a-f]{64}$ ]] || { echo "sha256 greșit: $want" >&2; exit 1; }
got=$(shasum -a 256 "$archive" | cut -d' ' -f1)
[ "$got" = "$want" ] || { echo "arhiva are sha256 $got, nu $want" >&2; exit 1; }

listing=$(tar tvzf "$archive")
names=$(tar tzf "$archive")
odd=$(awk '$1 !~ /^[-d]/' <<< "$listing")
outside=$(grep -Ev "^$day(/|$)" <<< "$names" || true)
dots=$(grep -E '(^|/)\.\.(/|$)' <<< "$names" || true)
if [ -n "$odd$outside$dots" ]; then
  echo "intrare neașteptată în arhiva brută: $(head -1 <<< "$odd$outside$dots")" >&2
  exit 1
fi

rm -rf "$dest" "$dest.tmp"
mkdir -p "$dest.tmp"
tar xzf "$archive" --no-same-owner -C "$dest.tmp"
test -d "$dest.tmp/$day/_registry"
mv "$dest.tmp" "$dest"
echo "arhiva brută din $day, pregătită ca rezervă pentru registrul Comisiei"
