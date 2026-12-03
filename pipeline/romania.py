"""Paragraful „Ce înseamnă pentru România” al unui act: scris de pipeline/impact.py din datele oficiale, păstrat în
content/romania.yaml și arătat pe pagina actului numai cât timp datele din care a fost scris sunt aceleași.

Fiecare paragraf poartă amprenta faptelor din care a fost scris (rezumatul de pe pagină, termenele, stadiul României,
măsurile notificate, procedurile cu deciziile, hotărârile Curții și raportarea MAE din raport). Când se schimbă oricare dintre ele, de exemplu Comisia trece o
procedură la etapa următoare, amprenta nu mai corespunde, paragraful nu mai apare pe pagină și
`python -m pipeline.impact --todo` îl listează pentru rescriere.
"""

import hashlib
import json
import re
import unicodedata
from datetime import date, datetime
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
    return [r.get("kind"), r.get("date"), r.get("outcome_ro"), r.get("sanctions_ro") or []] if r else None


def mae_claim(c: dict) -> dict | None:
    """Raportarea MAE a procedurii, legată ca pe pagină (pipeline/mae.py), fără data ediției: o ediție nouă cu
    aceeași raportare nu schimbă nimic din ce spune paragraful. `listed`: cel mai nou raport verificat o mai listează."""
    m = c.get("mae")
    if not m:
        return None
    return {"stage_ro": m.get("stage_ro"), "claim": m.get("claim"), "note_ro": m.get("note_ro") or "",
            "listed": m.get("latest_edition") in (None, m.get("edition"))}


PRESS_REF = re.compile(r"(?<![a-z])((?:inf|memo|ip|mex)_\d+_\d+)/?$", re.I)


def press_ref(url: str | None) -> str | None:
    """Referința comunicatului din adresa lui („inf_26_1834”), oricum ar fi scrisă adresa; aceeași pentru material
    (pipeline/impact.py, care îl preia după referință) și pentru amprentă."""
    m = PRESS_REF.search(url or "")
    return m.group(1).lower() if m else None


def press_key(url: str | None) -> str | None:
    """Comunicatul citat de material (numai cel al ultimei decizii), după referința lui, nu după forma adresei."""
    return press_ref(url) or (url.lower() if url else None)


def facts(kind: str, d: dict) -> dict:
    """Tot ce primește scriitorul din date, fără formulări: o schimbare de text în glosar sau în material nu
    invalidează paragraful, o schimbare în date da. Nu intră aici ce se schimbă fără ca faptele să se schimbe
    (data preluării, data verificării săptămânale a registrului)."""
    ro, act = ro_status(d), act_of(kind, d)
    undated = act.get("undated_reference")
    return {
        "summary": list(summary_of(kind, d) or ["", ""]),
        "title": act.get("title_ro"),
        "deadline": [act.get("main_deadline"), (undated or {}).get("article"), (undated or {}).get("quote")],
        "other_dates": sorted(([o["date"], o.get("label_ro")] for o in act.get("other_dates") or []), key=str),
        "deadlines": sorted({str(t["date"]) for t in act.get("deadlines") or []}),
        "stage": [ro["stage"], ro.get("stage_label_ro"), ro.get("stage_date")],
        "measures": sorted(([m.get("act_type"), m.get("local_id"), plain(m.get("title")), m.get("journal_number"),
                            m.get("journal_date"), m.get("notified")] for m in measures(ro)), key=str),
        "cases": [[c["number"], c["active"], c.get("kind"), c.get("kind_ro"), c.get("title"),
                   [[x["date"], x["stage"], x.get("label_ro"), x.get("court_case"), ruling(x.get("court_ruling"))]
                    for x in c["decisions"]],
                   press_key(c["decisions"][-1].get("memo_url")) if c["decisions"] else None,
                   mae_claim(c)] for c in ro["cases"]],
        # acoperirea registrului: „nicio procedură” înseamnă altceva după o preluare completă, după o verificare
        # săptămânală sau fără nicio verificare; data verificării nu contează. Cu procedurile preluate complet,
        # verificarea săptămânală nu mai adaugă nimic.
        "coverage": [bool(d.get("cases_fetched")), bool(d.get("cases_fetched")) or d.get("scanned") is not None],
    }


def fingerprint(kind: str, d: dict) -> str:
    blob = json.dumps(facts(kind, d), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


FINGERPRINT = re.compile(r"[0-9a-f]{16}")
CELEX = re.compile(r"[0-9A-Z()]+")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def load(path: Path = FILE) -> dict[str, dict]:
    if not path.exists():
        return {}
    out: dict[str, dict] = {}
    entries = yaml.safe_load(path.read_text())
    if entries is None:
        return out
    if not isinstance(entries, list):
        raise ValueError(f"{path.name}: nu este o listă de intrări celex/text/checked/fingerprint/reviewers")
    for i, e in enumerate(entries, 1):
        where = f"{path.name}, intrarea {i}" + (f" ({e.get('celex')})" if isinstance(e, dict) else "")
        if not isinstance(e, dict):
            raise ValueError(f"{where}: nu este o intrare celex/text/checked/fingerprint/reviewers")
        if missing := [k for k in ("celex", "text", "checked", "fingerprint", "reviewers")
                       if not e.get(k) or (isinstance(e[k], str) and not e[k].strip())]:
            raise ValueError(f"{where}: lipsește {', '.join(missing)}")
        if not isinstance(e["celex"], str) or not CELEX.fullmatch(e["celex"]):
            raise ValueError(f"{where}: celex nu este un număr CELEX: {e['celex']!r}")
        if e["celex"] in out:
            raise ValueError(f"{where}: apare de două ori")
        if not isinstance(e["text"], str):
            raise ValueError(f"{where}: text nu este un text")
        if not isinstance(e["fingerprint"], str) or not FINGERPRINT.fullmatch(e["fingerprint"]):
            raise ValueError(f"{where}: fingerprint are 16 caractere hexazecimale, între ghilimele")
        if not isinstance(e["reviewers"], list) or not all(isinstance(r, str) and r.strip() for r in e["reviewers"]):
            raise ValueError(f"{where}: reviewers este o listă de nume")
        # Fișa spune „cel puțin două modele AI”: un paragraf intră numai cu doi recenzenți diferiți (ca acronimele).
        names = {unicodedata.normalize("NFC", r.strip()).casefold() for r in e["reviewers"]}
        if len(names) < 2 or len(names) != len(e["reviewers"]):
            raise ValueError(f"{where}: un paragraf intră numai cu acordul a cel puțin doi recenzenți diferiți")
        if isinstance(e["checked"], datetime) or not isinstance(e["checked"], date | str) or (
                isinstance(e["checked"], str) and not ISO_DATE.fullmatch(e["checked"])):
            raise ValueError(f"{where}: checked nu este o dată: {e['checked']!r}")
        try:
            e["checked"] = e["checked"] if isinstance(e["checked"], date) else date.fromisoformat(e["checked"])
        except ValueError:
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
