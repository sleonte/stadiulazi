#!/usr/bin/env bash
# Mută starea pipeline-ului între arborele de lucru și un checkout al ramurii `data`.
#
#   scripts/ci_state.sh restore <checkout-al-ramurii-data>   înaintea rulării
#   scripts/ci_state.sh save    <checkout-al-ramurii-data>   după o rulare reușită
#
# Starea este ce citește rularea următoare: data/processed/ (verificarea de 90% a numerelor, și changes/,
# instantaneele cu care se compară raportul schimbărilor), textele directivelor și ale Curții (preluate o
# singură dată) și cea mai recentă verificare săptămânală a procedurilor deschise (refolosită 7 zile).
# Arhiva brută completă a fiecărei rulări nu este stare; ajunge în stocarea de obiecte, ca o singură
# arhivă .tar.gz.
set -euo pipefail

mode=${1:?restore sau save}
state=${2:?calea spre checkout-ul ramurii data}

case "$mode" in
  restore)
    mkdir -p data/raw
    [ -d "$state/data/processed" ] && cp -R "$state/data/processed" data/
    for d in texts court_texts; do
      [ -d "$state/data/raw/$d" ] && cp -R "$state/data/raw/$d" data/raw/
    done
    # data/raw/<zi>/_registry/themis_open_scan.json, unde pipeline.run caută ultima verificare săptămânală
    find "$state/data/raw" -path '*/_registry/themis_open_scan.json' 2>/dev/null | while read -r scan; do
      rel=${scan#"$state/"}
      mkdir -p "$(dirname "$rel")"
      cp "$scan" "$rel"
    done
    ;;
  save)
    rm -rf "$state/data"
    mkdir -p "$state/data/raw"
    cp -R data/processed "$state/data/"
    cp -R data/raw/texts data/raw/court_texts "$state/data/raw/"
    latest=$(find data/raw -path '*/_registry/themis_open_scan.json' | sort | tail -1)
    if [ -n "$latest" ]; then
      mkdir -p "$state/$(dirname "$latest")"
      cp "$latest" "$state/$latest"
    fi
    ;;
  *)
    echo "mod necunoscut: $mode" >&2
    exit 2
    ;;
esac
