"""Paragraful „Ce înseamnă pentru România” al unui act: scris de pipeline/impact.py din datele oficiale, păstrat în
content/romania.yaml și arătat pe pagina actului numai cât timp datele din care a fost scris sunt aceleași.

Fiecare paragraf poartă amprenta faptelor din care a fost scris (rezumatul de pe pagină, termenele, stadiul României,
măsurile notificate, procedurile cu deciziile, hotărârile Curții și raportarea MAE din raport). Când se schimbă oricare dintre ele, de exemplu Comisia trece o
procedură la etapa următoare, amprenta nu mai corespunde, paragraful nu mai apare pe pagină și
`python -m pipeline.impact --todo` îl listează pentru rescriere.
"""

import hashlib
import json
import unicodedata
from datetime import date
from pathlib import Path

import yaml

from .models import sentence_count

CONTENT = Path(__file__).resolve().parent.parent / "content"
FILE = CONTENT / "romania.yaml"
MAX_WORDS = 79  # regula aprobată: sub 80 de cuvinte; verificată la scriere și la randare


def act_of(kind: str, d: dict) -> dict:
    return d["directive"] if kind == "directive" else d["regulation"]


def summary_of(kind: str, d: dict) -> tuple[str, str] | None:
    """Rezumatul pe care îl arată pagina (din raport, nu din content/: pagina și paragraful au același rezumat)."""
    s = act_of(kind, d).get("summary")
    return (s["text"], s["sources"][0]["label"]) if s else None


def ro_status(d: dict) -> dict:
    return next(s for s in d["statuses"] if s["country"] == "RO")


def plain(text: str | None) -> str:
    """Pentru comparații: fără diacritice, fără majuscule, cu spațiile comasate."""
    t = unicodedata.normalize("NFKD", text or "")
    return " ".join("".join(ch for ch in t if not unicodedata.combining(ch)).lower().split())


def measures(ro: dict) -> list[dict]:
    """Măsurile notificate, fiecare o singură dată (aceeași lege notificată de două ori sau scrisă o dată cu
    diacritice și o dată fără)."""
    seen, out = set(), []
    for m in ro["measures"]:
        if (key := (plain(m.get("local_id")), plain(m.get("title")))) not in seen:
            seen.add(key)
            out.append(m)
    return out


def ruling(r: dict | None) -> list | None:
    return [r.get("date"), r.get("outcome_ro"), r.get("sanctions_ro") or []] if r else None


def facts(kind: str, d: dict) -> dict:
    """Tot ce primește scriitorul din date, fără formulări: o schimbare de text în glosar sau în material nu
    invalidează paragraful, o schimbare în date da. Nu intră aici ce se schimbă fără ca faptele să se schimbe
    (data preluării, data verificării săptămânale a registrului)."""
    ro, act = ro_status(d), act_of(kind, d)
    undated = act.get("undated_reference")
    return {
        "summary": (summary_of(kind, d) or ("", ""))[0],
        "deadline": [act.get("main_deadline"), (act.get("main_deadline_note") or {}).get("date"),
                     (undated or {}).get("quote")],
        "other_dates": sorted(([o["date"], o.get("label_ro")] for o in act.get("other_dates") or []), key=str),
        "deadlines": sorted(str(t["date"]) for t in act.get("deadlines") or []),
        "stage": [ro["stage"], ro.get("stage_label_ro"), ro.get("stage_date")],
        "measures": sorted(([m.get("act_type"), m.get("local_id"), plain(m.get("title")), m.get("journal_number"),
                            m.get("journal_date"), m.get("notified")] for m in measures(ro)), key=str),
        "cases": [[c["number"], c["active"], c.get("kind"), c.get("kind_ro"), c.get("title"),
                   [[x["date"], x["stage"], x.get("label_ro"), x.get("court_case"), ruling(x.get("court_ruling")),
                     x.get("memo_url")] for x in c["decisions"]],
                   [c["mae"].get("edition"), c["mae"].get("stage_ro"), c["mae"].get("claim"), c["mae"].get("note_ro")]
                   if c.get("mae") else None] for c in ro["cases"]],
        # acoperirea registrului: „nicio procedură” înseamnă altceva după o preluare completă, după o verificare
        # săptămânală sau fără nicio verificare; data verificării nu contează
        "coverage": [bool(d.get("cases_fetched")), d.get("scanned") is not None],
    }


def fingerprint(kind: str, d: dict) -> str:
    blob = json.dumps(facts(kind, d), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def load(path: Path = FILE) -> dict[str, dict]:
    if not path.exists():
        return {}
    out: dict[str, dict] = {}
    for e in yaml.safe_load(path.read_text()) or []:
        where = f"{path.name}, {e.get('celex')}"
        if e["celex"] in out:
            raise ValueError(f"{where}: apare de două ori")
        if missing := [k for k in ("text", "checked", "fingerprint", "reviewers") if not e.get(k)]:
            raise ValueError(f"{where}: lipsește {', '.join(missing)}")
        if not isinstance(e["text"], str) or not isinstance(e["fingerprint"], str):
            raise ValueError(f"{where}: text și fingerprint sunt texte (fingerprint între ghilimele)")
        try:
            e["checked"] = e["checked"] if isinstance(e["checked"], date) else date.fromisoformat(e["checked"])
        except (TypeError, ValueError):
            raise ValueError(f"{where}: checked nu este o dată: {e['checked']!r}") from None
        out[e["celex"]] = e
    return out


def well_formed(text: str) -> bool:
    """Forma cerută și la randare, nu doar la scriere: un paragraf editat de mână peste limite nu apare."""
    return len(text.split()) <= MAX_WORDS and 2 <= sentence_count(text) <= 3


def current(celex: str, kind: str, d: dict, paragraphs: dict[str, dict]) -> dict | None:
    """Paragraful actului, dacă există, are forma cerută, actul are rezumat pe pagină și paragraful a fost scris
    din datele de acum; altfel None (pagina nu îl arată)."""
    e = paragraphs.get(celex)
    if not e or not well_formed(e["text"]) or summary_of(kind, d) is None:
        return None
    if e["fingerprint"] != fingerprint(kind, d):
        return None
    return {"text": e["text"], "checked": e["checked"]}
