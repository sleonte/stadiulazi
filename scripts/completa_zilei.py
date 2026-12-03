#!/usr/bin/env python3
"""Completa confirmată a zilei: a avut ziua UTC o rulare zilnică completă, salvată și arhivată?

    python3 scripts/completa_zilei.py [--day AAAA-LL-ZZ]

Răspunsul are trei forme, cu codul de ieșire:

- 0, „reușită”: în istoricul ramurii `data`, nu numai la HEAD (scripts/legislatie_local.sh pune acolo un
  commit cu același titlu), există commit-ul lui save-state (daily.yml) al zilei, cu „Rularea:”, „Arhiva:”,
  „Modul: complet” și „Raportul schimbărilor: scris”, iar rularea numită în el îl confirmă: este o rulare a
  lui daily.yml pe main, creată în acea zi UTC, al cărei job „Salvează starea pe ramura data” a reușit, iar
  jobul de arhivare a reușit pentru exact sha256-ul din commit, la oricare dintre încercările ei (numele
  jobului poartă sha256-ul arhivei încărcate);
- 10, „arhiva de reîncărcat”: totul, în afară de arhivarea acelui sha256. Se reiau joburile eșuate ale
  acelei rulări („Re-run failed jobs”), nu o rulare nouă: arhiva are în R2 o cheie cu sha256-ul ei, deci
  reluarea nu suprascrie arhiva altei rulări din aceeași zi;
- 11, „de relansat”: orice altceva.

Rularea trebuie creată în ziua commit-ului: una pornită înainte de miezul nopții UTC, care preia datele după
el, salvează ziua următoare dimineața, înaintea hotărârilor Curții, iar ziua aceea trebuie refăcută la ora ei.

Orice alt cod (1) înseamnă că starea nu s-a putut citi. Folosit de jobul `due` din daily.yml; aceeași regulă,
cu aceleași cazuri (tests/test_completa_zilei.py), o va aplica dispecerul. Numai biblioteca standard și `gh`
(cu GH_TOKEN și GH_REPO din mediu), ca să ruleze fără mediul proiectului.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone

BOT = "41898282+github-actions[bot]@users.noreply.github.com"  # autorul commit-urilor lui save-state
WORKFLOW = ".github/workflows/daily.yml"
SAVE_JOB = "Salvează starea pe ramura data"  # numele jobului `save-state` din daily.yml
ARCHIVE_JOB = re.compile(r"Arhivează datele brute \(([0-9a-f]{64})\)")  # al jobului `archive`, cu sha256-ul
DONE, ARCHIVE, RELAUNCH = "reușită", "arhiva de reîncărcat", "de relansat"
EXIT = {DONE: 0, ARCHIVE: 10, RELAUNCH: 11}
MAX_PAGES = 10  # câte 100 de commit-uri de la începutul zilei precedente: mult peste ce scrie o zi


def complete_run(message: str, author_email: str, day: str) -> tuple[int, str] | None:
    """(rularea, sha256-ul arhivei) din commit, dacă acesta este commit-ul unei rulări complete a zilei, cu
    raportul schimbărilor încheiat; altfel None."""
    if author_email != BOT:
        return None
    lines = message.splitlines()
    if not lines or lines[0] != f"Datele din {day}":
        return None
    fields = dict(line.split(": ", 1) for line in lines[1:] if ": " in line)
    run, digest = fields.get("Rularea", ""), fields.get("Arhiva", "")
    if not (re.fullmatch(r"[1-9][0-9]*", run) and re.fullmatch(r"[0-9a-f]{64}", digest)):
        return None
    if fields.get("Modul") != "complet" or fields.get("Raportul schimbărilor") != "scris":
        return None
    return int(run), digest


def confirmed(run: dict | None, day: str) -> bool:
    """Rularea numită în commit poate fi a lui: daily.yml pe main, creată în acea zi UTC, cu starea salvată."""
    return bool(run) and run["path"] == WORKFLOW and run["branch"] == "main" and run["created"] == day and run["saved"]


def verdict(day: str, commits: list[dict], evidence: Callable[[int], dict | None]) -> tuple[str, int | None]:
    """(rezultatul, rularea lui). `commits`: commit-urile ramurii `data` din API (commit.message,
    commit.author.email), în ordinea API-ului, cel mai nou primul: pentru „reușită” ordinea nu contează, iar
    pentru „arhiva de reîncărcat” se întoarce rularea celui mai nou commit confirmat; `evidence(rulare)`: ce spune API-ul
    Actions despre rulare (`path`, `branch`, `created` = ziua UTC a creării, `saved` = jobul save-state a
    reușit la o încercare, `archived` = sha256-urile arhivate cu succes), sau None dacă nu există."""
    reupload = None
    for c in commits:
        found = complete_run(c["commit"]["message"], c["commit"]["author"]["email"], day)
        if found is None:
            continue
        run_id, digest = found
        run = evidence(run_id)
        if not confirmed(run, day):
            continue
        if digest in run["archived"]:
            return DONE, run_id
        reupload = reupload or run_id
    return (ARCHIVE, reupload) if reupload else (RELAUNCH, None)


def gh(endpoint: str) -> object:
    out = subprocess.run(["gh", "api", endpoint], check=True, capture_output=True, text=True).stdout  # noqa: S603, S607
    return json.loads(out)


def data_commits(repo: str, day: str) -> list[dict]:
    since = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    commits: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        batch = gh(f"repos/{repo}/commits?sha=data&since={since}T00:00:00Z&per_page=100&page={page}")
        if not isinstance(batch, list):
            raise ValueError(f"răspuns neașteptat pentru commit-urile ramurii data: {type(batch).__name__}")
        commits += batch
        if len(batch) < 100:
            return commits
    raise ValueError(f"peste {MAX_PAGES * 100} commit-uri pe ramura data din {since}")


def run_evidence(repo: str, run_id: int) -> dict | None:
    try:
        run = gh(f"repos/{repo}/actions/runs/{run_id}")
    except subprocess.CalledProcessError as e:
        if "(HTTP 404)" in (e.stderr or ""):  # numai răspunsul 404 al API-ului, nu o eroare de transport
            return None
        raise
    attempts = int(run["run_attempt"])
    if attempts < 1:
        raise ValueError(f"rularea {run_id}: încercări neașteptate: {attempts}")
    saved, archived = False, set()
    for attempt in range(1, attempts + 1):
        for job in gh(f"repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")["jobs"]:
            if job.get("conclusion") != "success":
                continue
            saved = saved or job.get("name") == SAVE_JOB
            if m := ARCHIVE_JOB.fullmatch(job.get("name") or ""):
                archived.add(m.group(1))
    return {"path": run["path"], "branch": run["head_branch"], "created": run["created_at"][:10],
            "saved": saved, "archived": archived}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--day", default=datetime.now(timezone.utc).date().isoformat())
    args = parser.parse_args(argv)
    day = date.fromisoformat(args.day).isoformat()
    repo = os.environ["GH_REPO"]
    try:
        result, run = verdict(day, data_commits(repo, day), lambda r: run_evidence(repo, r))
    except (subprocess.CalledProcessError, ValueError, KeyError, TypeError) as e:
        detail = f"; {e.stderr.strip()}" if isinstance(e, subprocess.CalledProcessError) and e.stderr else ""
        print(f"completa zilei {day}: starea nu s-a putut citi ({type(e).__name__}: {e}{detail})", file=sys.stderr)
        return 1
    print(f"completa zilei {day}: {result}" + (f" (rularea {run})" if run else ""))
    return EXIT[result]


if __name__ == "__main__":
    sys.exit(main())
