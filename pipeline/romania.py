"""Paragraful „Ce înseamnă pentru România” al unui act: scris de pipeline/impact.py din datele oficiale, păstrat în
content/romania.yaml și arătat pe pagina actului numai cât timp datele din care a fost scris sunt aceleași.

Fiecare paragraf poartă amprenta faptelor din care a fost scris (rezumatul actului, termenele, stadiul României,
măsurile notificate, procedurile, rândul MAE). Când se schimbă oricare dintre ele, de exemplu Comisia trece o
procedură la etapa următoare, amprenta nu mai corespunde, paragraful nu mai apare pe pagină și
`python -m pipeline.impact --todo` îl listează pentru rescriere.
"""

import hashlib
import json
from datetime import date
from functools import cache
from pathlib import Path

import yaml

from . import content

CONTENT = Path(__file__).resolve().parent.parent / "content"
FILE = CONTENT / "romania.yaml"
MAX_WORDS = 79  # regula aprobată: sub 80 de cuvinte; verificată la scriere și la randare
SUMMARIES = {"directive": CONTENT / "summaries.yaml", "regulation": CONTENT / "regulation_summaries.yaml"}


@cache
def _summaries(kind: str) -> dict[str, tuple[str, str]]:
    out = {c: (s.text, s.sources[0].label) for c, s in content.load_auto_summaries(SUMMARIES[kind]).items()}
    if kind == "directive":  # cel scris de mână are întâietate
        for e in yaml.safe_load((CONTENT / "directives.yaml").read_text()):
            if s := e.get("summary"):
                out[e["celex"]] = (s["text"], s["sources"][0]["label"])
    return out


def summary_of(celex: str, kind: str) -> tuple[str, str] | None:
    """Rezumatul de pe site (textul și sursa lui)."""
    return _summaries(kind).get(celex)


@cache
def _mae() -> tuple[str, list[dict]]:
    path = sorted((CONTENT / "mae").glob("*.yaml"))[-1]
    edition = yaml.safe_load(path.read_text())
    return edition["title"], edition["rows"]


def mae_rows(celex: str) -> tuple[str, list[dict]]:
    """Rândurile actului din cea mai nouă ediție a Anexei 2 MAE."""
    title, rows = _mae()
    return title, [r for r in rows if r.get("celex") == celex]


def ro_status(d: dict) -> dict:
    return next(s for s in d["statuses"] if s["country"] == "RO")


def facts(celex: str, kind: str, d: dict) -> dict:
    """Faptele din care se scrie paragraful, fără formulări: o schimbare de text în glosar sau în material nu
    îl invalidează, o schimbare în date da."""
    ro = ro_status(d)
    act = d["directive"] if kind == "directive" else d["regulation"]
    return {
        "summary": (summary_of(celex, kind) or ("", ""))[0],
        "deadline": act.get("main_deadline"),
        "other_dates": sorted(o["date"] for o in act.get("other_dates") or []),
        "stage": [ro["stage"], ro.get("stage_date")],
        "measures": sorted({f"{m.get('act_type')} {m.get('local_id')} {m.get('journal_number')}" for m in ro["measures"]}),
        "cases": [[c["number"], c["active"], [[x["date"], x["stage"]] for x in c["decisions"]]] for c in ro["cases"]],
        "deadlines": sorted(str(t["date"]) for t in act.get("deadlines") or []),
        # acoperirea registrului: „nicio procedură” înseamnă altceva după o preluare completă, după verificarea
        # săptămânală sau fără nicio verificare
        "coverage": [d.get("cases_fetched"), d.get("scanned")],
        "mae": [[r["case"], r.get("stage_ro"), r.get("claim"), r.get("note_ro")] for r in mae_rows(celex)[1]],
    }


def fingerprint(celex: str, kind: str, d: dict) -> str:
    blob = json.dumps(facts(celex, kind, d), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def load(path: Path = FILE) -> dict[str, dict]:
    if not path.exists():
        return {}
    out: dict[str, dict] = {}
    for e in yaml.safe_load(path.read_text()) or []:
        if e["celex"] in out:
            raise ValueError(f"{e['celex']}: apare de două ori în {path.name}")
        if missing := [k for k in ("text", "checked", "fingerprint", "reviewers") if not e.get(k)]:
            raise ValueError(f"{e['celex']}: un paragraf din {path.name} nu are {', '.join(missing)}")
        out[e["celex"]] = e
    return out


def current(celex: str, kind: str, d: dict, paragraphs: dict[str, dict]) -> dict | None:
    """Paragraful actului, dacă există și a fost scris din datele de acum; altfel None (pagina nu îl arată)."""
    e = paragraphs.get(celex)
    if not e or len(e["text"].split()) > MAX_WORDS or summary_of(celex, kind) is None:
        return None
    if e["fingerprint"] != fingerprint(celex, kind, d):
        return None
    checked = e["checked"] if isinstance(e["checked"], date) else date.fromisoformat(e["checked"])
    return {"text": e["text"], "checked": checked}
