#!/usr/bin/env python3
"""S-a schimbat registrul Comisiei față de instantaneul ultimei rulări? Hotărăște dacă o verificare a
dispecerului (o rulare `mod: actualizare` cu `scheduled: true`) continuă cu o rulare întreagă.

    python3 scripts/registru_schimbat.py --snapshot <snapshot.json> [--day AAAA-LL-ZZ]

Pachetele lunare de decizii privind încălcarea dreptului UE apar în registru după prima rulare a zilei: cel
din 2026-12-16 (de exemplu INFR(2026)2286, o punere în întârziere a României) nu era acolo la 10:25 UTC, când
a pornit rularea. După completa zilei, dispecerul (worker/dispecer.mjs) cere din oră în oră o rulare
`actualizare` (numele ei: `daily actualizare [<identificator>]`); jobul ei `due` o lasă să continue numai dacă:

- instantaneul (data/processed/changes/snapshot.json de pe ramura `data`) e al zilei și are numerele registrului
  (`registry`, scrise de pipeline.run, run.registry_counts), iar registrul de acum diferă de ele: numărul
  procedurilor deschise ale unui stat (o procedură nouă sau una închisă), ori amprenta procedurilor
  statului urmărit (themis.state_fingerprint: fiecare procedură a României cu deciziile ei, deci și o decizie
  care doar mută stadiul, ca un aviz motivat). O decizie care doar mută stadiul unei proceduri a altui stat,
  fără nicio procedură nouă sau închisă la vreun stat, nu se vede: rămâne pentru rularea de a doua zi;
  Când ultima rulare nu a primit niciun răspuns de la registru (`registry` are `unavailable`: a publicat procedurile
  unei zile anterioare, pipeline/registru_anterior.py), nu este nimic de comparat: rularea continuă dacă registrul
  răspunde acum la toate întrebările de mai sus;
- ziua are mai puțin de MAX_ATTEMPTS rulări `actualizare` care au trecut de `due` (jobul de construire nu e
  omis), oricum s-ar fi încheiat, ca o nepotrivire care nu se stinge sau o actualizare care eșuează să nu
  pornească o rulare întreagă la fiecare verificare.

Codul de ieșire: 0, registrul s-a schimbat sau răspunde din nou (rulează); 11, neschimbat; 12, instantaneul nu e al zilei sau nu
are numerele registrului; 13, pragul de actualizări al zilei e atins; orice alt cod (1), starea nu s-a putut
citi. Fiecare cerere către registru are un termen (TIMEOUT, RETRIES), iar pasul din daily.yml are și el unul,
sub cel al jobului (și pentru apelurile `gh`, care n-au termen propriu). Numai biblioteca standard și `gh` (cu
GH_TOKEN și GH_REPO din mediu; GITHUB_RUN_ID, rularea curentă, nu se numără), ca scripts/completa_zilei.py.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import completa_zilei as cz  # noqa: E402

# Ca în pipeline/themis.py (ENDPOINT, plafoanele); API-ul e nedocumentat: fiecare răspuns se verifică.
ENDPOINT = "https://ec.europa.eu/implementing-eu-law/search-infringement-decisions/api/infringements"
KEYS = {"pageNumber", "pageSize", "totalRows", "records"}
MAX_OPEN_PER_STATE = 500
MAX_CASES_PER_STATE = 5000
PAGE_SIZE = 500
# Numele statelor în răspunsul cu langCode=RO, ca pipeline/countries.py (themis_ro), și numele României în cel cu
# langCode=EN (tests/test_registru_schimbat.py le compară).
THEMIS_RO = {
    "AT": ("Austria",), "BE": ("Belgia",), "BG": ("Bulgaria",), "CY": ("Cipru",), "CZ": ("Republica Cehă", "Cehia"),
    "DE": ("Germania",), "DK": ("Danemarca",), "EE": ("Estonia",), "EL": ("Grecia",), "ES": ("Spania",),
    "FI": ("Finlanda",), "FR": ("Franța",), "HR": ("Croația",), "HU": ("Ungaria",), "IE": ("Irlanda",),
    "IT": ("Italia",), "LT": ("Lituania",), "LU": ("Luxemburg",), "LV": ("Letonia",), "MT": ("Malta",),
    "NL": ("Țările de Jos",), "PL": ("Polonia",), "PT": ("Portugalia",), "RO": ("România",), "SE": ("Suedia",),
    "SI": ("Slovenia",), "SK": ("Slovacia",),
}
THEMIS_EN = {"RO": "Romania"}
TIMEOUT = 20  # secunde pe cerere; un răspuns obișnuit vine într-o secundă
RETRIES = 2
WORKERS = 4  # din politețe, ca pipeline/themis.py: API-ul e nedocumentat și folosit în comun
CHANGED, SAME, NO_BASE, LIMIT = 0, 11, 12, 13
MAX_ATTEMPTS = 2
BUILD_JOB = "Preia, validează, construiește"  # numele jobului `build` din daily.yml
UPDATE_RUN = re.compile(r"^daily actualizare \[\d{4}-\d{2}-\d{2}T\d{4}Z-[0-9a-f]{8}\]$")


def _post(body: dict) -> dict:
    data = json.dumps(body).encode()
    for attempt in range(RETRIES):
        try:
            request = urllib.request.Request(  # noqa: S310 - adresa e fixă, https
                ENDPOINT, data=data, method="POST",
                headers={"Content-Type": "application/json", "Accept": "application/json"})
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
                return json.load(response)
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError):
            if attempt == RETRIES - 1:
                raise
            time.sleep(5)
    raise AssertionError("punct de execuție inaccesibil")


def _checked(raw: object, what: str, cap: int) -> dict:
    if not isinstance(raw, dict) or set(raw) != KEYS or not isinstance(raw["totalRows"], int) \
            or not isinstance(raw["records"], list):
        raise ValueError(f"{what}: răspuns neașteptat al registrului")
    if not 0 <= raw["totalRows"] <= cap:
        raise ValueError(f"{what}: {raw['totalRows']} proceduri; un filtru a fost probabil ignorat")
    return raw


def count_open(code: str) -> int:
    """Numărul de proceduri deschise împotriva statului `code`, cu aceleași verificări ca themis.count_open."""
    raw = _checked(_post({"memberState": code, "activeCase": True, "langCode": "RO", "page": 0, "size": 1}),
                   f"{code}, proceduri deschise", MAX_OPEN_PER_STATE)
    if raw["totalRows"]:
        if not raw["records"]:
            raise ValueError(f"{code}: proceduri deschise fără nicio înregistrare")
        rec = raw["records"][0]
        if rec.get("memberState") not in THEMIS_RO[code]:
            raise ValueError(f"{code}: registrul a întors o procedură împotriva statului {rec.get('memberState')!r}")
        if rec.get("activeInfringementCase") != "Da":
            raise ValueError(f"{code}: registrul a întors o procedură închisă (activeCase ignorat?)")
    return raw["totalRows"]


def fingerprint(records: list[dict]) -> str:
    """Aceeași amprentă ca themis.state_fingerprint (tests/test_registru_schimbat.py le compară)."""
    rows = sorted(
        [r["infringementNumber"], r["activeInfringementCase"],
         sorted([d["decisionDate"] or "", d["decisionType"] or "", d.get("normalCuriaReference") or ""]
                for d in r["decisions"])]
        for r in records)
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def state_fingerprint(code: str) -> str:
    """Amprenta tuturor procedurilor împotriva statului `code` (răspunsul cu langCode=EN, toate paginile)."""
    body = {"memberState": code, "langCode": "EN", "page": 0, "size": PAGE_SIZE}
    raw = _checked(_post(body), f"{code}, toate procedurile", MAX_CASES_PER_STATE)
    records = list(raw["records"])
    while len(records) < raw["totalRows"]:
        more = _checked(_post(body | {"page": len(records) // PAGE_SIZE}), f"{code}, toate procedurile",
                        MAX_CASES_PER_STATE)["records"]
        if not more:
            break
        records += more
    if len(records) != raw["totalRows"]:
        raise ValueError(f"{code}: paginare: înregistrări primite: {len(records)} din {raw['totalRows']}")
    if any(r.get("memberState") != THEMIS_EN[code] for r in records):
        raise ValueError(f"{code}: registrul a întors și proceduri ale altor state")
    if len({r["infringementNumber"] for r in records}) != len(records):
        raise ValueError(f"{code}: un număr de cauză apare de două ori")
    return fingerprint(records)


def base(snapshot: Path, day: str) -> dict | None:
    """Numerele registrului din instantaneu, {"open": {stat: n}, "state": {"code": stat, "fingerprint": sha256}};
    {"unavailable": True, ...} dacă registrul nu a răspuns la acea rulare; None dacă instantaneul nu e al zilei sau nu
    le are."""
    snap = json.loads(snapshot.read_text())
    registry = snap.get("registry")
    if snap.get("day") != day or not registry:
        return None
    if registry.get("unavailable") is True:
        return registry
    numbers = registry.get("open")
    if not isinstance(numbers, dict) or set(numbers) != set(THEMIS_RO) or not all(
            isinstance(v, int) and not isinstance(v, bool) for v in numbers.values()):
        raise ValueError("numerele registrului din instantaneu: `open` neașteptat")
    state = registry.get("state")
    if not isinstance(state, dict) or state.get("code") not in THEMIS_EN \
            or not re.fullmatch(r"[0-9a-f]{64}", str(state.get("fingerprint"))):
        raise ValueError("numerele registrului din instantaneu: `state` neașteptat")
    return registry


def attempts_today(repo: str, day: str, current: str | None) -> int:
    """Rulările `actualizare` ale zilei cerute de dispecer care au trecut de `due` (afară de cea curentă)."""
    runs = cz.gh(f"repos/{repo}/actions/workflows/daily.yml/runs?branch=main&event=workflow_dispatch"
                 f"&created=%3E%3D{day}&per_page=100")
    if not isinstance(runs, dict) or not isinstance(runs.get("workflow_runs"), list):
        raise ValueError("listă de rulări neașteptată")
    if runs.get("total_count", 0) > 100:
        raise ValueError(f"peste 100 de rulări manuale ale lui daily.yml din {day}")
    n = 0
    for run in runs["workflow_runs"]:
        if str(run["id"]) == current or not run["created_at"].startswith(day) \
                or not UPDATE_RUN.match(run.get("display_title") or ""):
            continue
        jobs = cz.gh(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100")["jobs"]
        if any(j["name"] == BUILD_JOB and j.get("conclusion") != "skipped" for j in jobs):
            n += 1
    return n


def differences(registry: dict, now_open: dict[str, int], now_print: str) -> list[str]:
    out = [f"{c}: proceduri deschise {n} → {now_open[c]}" for c, n in sorted(registry["open"].items()) if now_open[c] != n]
    if now_print != registry["state"]["fingerprint"]:
        out.append(f"{registry['state']['code']}: procedurile sau deciziile lor s-au schimbat")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--day", default=datetime.now(timezone.utc).date().isoformat())
    args = parser.parse_args(argv)
    day = date.fromisoformat(args.day).isoformat()
    try:
        registry = base(args.snapshot, day)
        if registry is None:
            print(f"registrul {day}: instantaneul nu e al zilei sau nu are numerele registrului; nimic de comparat")
            return NO_BASE
        done = attempts_today(os.environ["GH_REPO"], day, os.environ.get("GITHUB_RUN_ID"))
        if done >= MAX_ATTEMPTS:
            print(f"registrul {day}: ziua are deja {done} actualizări pornite (cel mult {MAX_ATTEMPTS}); nu mai rulez")
            return LIMIT
        down = registry.get("unavailable") is True
        code, states = ("RO", list(THEMIS_RO)) if down else (registry["state"]["code"], list(registry["open"]))
        with ThreadPoolExecutor(WORKERS) as pool:
            fp = pool.submit(state_fingerprint, code)
            now_open = dict(zip(states, pool.map(count_open, states)))
            now_print = fp.result()
    except (OSError, http.client.HTTPException, subprocess.CalledProcessError, ValueError, KeyError, TypeError) as e:
        detail = f"; {e.stderr.strip()}" if isinstance(e, subprocess.CalledProcessError) and e.stderr else ""
        print(f"registrul {day}: starea nu s-a putut citi ({type(e).__name__}: {e}{detail})", file=sys.stderr)
        return 1
    if down:
        print(f"registrul {day}: ultima rulare nu a primit răspunsuri (procedurile publicate sunt din "
              f"{registry.get('retrieved')}); acum răspunde")
        return CHANGED
    found = differences(registry, now_open, now_print)
    if not found:
        print(f"registrul {day}: neschimbat față de instantaneul ultimei rulări")
        return SAME
    print(f"registrul {day}: schimbat față de instantaneul ultimei rulări ({'; '.join(found)})")
    return CHANGED


if __name__ == "__main__":
    sys.exit(main())
