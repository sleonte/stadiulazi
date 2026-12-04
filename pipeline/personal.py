"""Secțiunea „Ce înseamnă pentru tine” a unui act: scrisă de pipeline/personal_round.py din aceeași sursă EUR-Lex ca
rezumatul (sinteza oficială sau textul actului), păstrată în content/personal.yaml și arătată pe pagina actului numai cât
timp rezumatul de pe pagină este cel lângă care a fost scrisă (decizia proprietarului din 2026-12-04).

Apare numai unde actul atinge direct oamenii (credite de consum, salarii, produse, călătorii): cel mult 5 propoziții la persoana
a doua, despre drepturile pe care le capeți și ce trebuie să-ți facă firma sau statul. Unde nu e cazul, scriitorul spune
asta, intrarea are `applies: false` și pagina nu arată secțiunea.

Fiecare intrare poartă amprenta rezumatului de pe pagină (textul și sursele lui, `summary`): când rezumatul e rescris,
de exemplu după o modificare a actului, secțiunea nu mai apare până nu e scrisă din nou.
"""

import hashlib
import json
import re
import unicodedata
from datetime import date, datetime
from pathlib import Path

import yaml

from .models import sentences_ok

CONTENT = Path(__file__).resolve().parent.parent / "content"
FILE = CONTENT / "personal.yaml"

FINGERPRINT = re.compile(r"[0-9a-f]{16}")
CELEX = re.compile(r"[0-9A-Z()]+")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def summary_key(summary: dict) -> str:
    """Amprenta rezumatului de pe pagină: textul lui și sursele (eticheta și adresa), nu datele verificării."""
    blob = json.dumps([" ".join(summary["text"].split()), [[s["label"], str(s["url"])] for s in summary["sources"]]],
                      ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def well_formed(text: str) -> bool:
    """Forma cerută și la randare, nu doar la scriere: un text editat de mână peste limite nu apare."""
    return sentences_ok(text)


def _date(value, where: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date | str) or (
            isinstance(value, str) and not ISO_DATE.fullmatch(value)):
        raise ValueError(f"{where}: checked nu este o dată: {value!r}")
    try:
        return value if isinstance(value, date) else date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{where}: checked nu este o dată: {value!r}") from None


def load(path: Path = FILE) -> dict[str, dict]:
    """Intrările, după CELEX. Una cu text are recenzenții (cel puțin doi, diferiți) și sursele; una cu
    `applies: false` are motivul scriitorului și nu apare pe pagină."""
    if not path.exists():
        return {}
    entries = yaml.safe_load(path.read_text())
    if entries is None:
        return {}
    return load_entries(entries, path.name)


def load_entries(entries, name: str) -> dict[str, dict]:
    if not isinstance(entries, list):
        raise ValueError(f"{name}: nu este o listă de intrări")
    out: dict[str, dict] = {}
    for i, e in enumerate(entries, 1):
        where = f"{name}, intrarea {i}" + (f" ({e.get('celex')})" if isinstance(e, dict) else "")
        if not isinstance(e, dict):
            raise ValueError(f"{where}: nu este o intrare")
        e = dict(e)
        applies = e.get("applies", True)
        if not isinstance(applies, bool):
            raise ValueError(f"{where}: applies este true sau false, nu {applies!r}")
        needed = ("celex", "checked", "summary") + (("text", "reviewers", "sources") if applies else ("reason",))
        if missing := [k for k in needed if not e.get(k) or (isinstance(e[k], str) and not e[k].strip())]:
            raise ValueError(f"{where}: lipsește {', '.join(missing)}")
        if not applies and not isinstance(e["reason"], str):
            raise ValueError(f"{where}: reason nu este un text")
        if not applies and "text" in e:
            raise ValueError(f"{where}: o intrare cu applies: false nu are text")
        if not isinstance(e["celex"], str) or not CELEX.fullmatch(e["celex"]):
            raise ValueError(f"{where}: celex nu este un număr CELEX: {e['celex']!r}")
        if e["celex"] in out:
            raise ValueError(f"{where}: apare de două ori")
        if not isinstance(e["summary"], str) or not FINGERPRINT.fullmatch(e["summary"]):
            raise ValueError(f"{where}: summary are 16 caractere hexazecimale, între ghilimele")
        e["checked"] = _date(e["checked"], where)
        if applies:
            if not isinstance(e["text"], str):
                raise ValueError(f"{where}: text nu este un text")
            if not isinstance(e["reviewers"], list) or not all(isinstance(r, str) and r.strip() for r in e["reviewers"]):
                raise ValueError(f"{where}: reviewers este o listă de nume")
            names = {unicodedata.normalize("NFC", r.strip()).casefold() for r in e["reviewers"]}
            if len(names) < 2 or len(names) != len(e["reviewers"]):
                raise ValueError(f"{where}: textul intră numai cu acordul a cel puțin doi recenzenți diferiți")
            if not isinstance(e["sources"], list) or not all(
                    isinstance(s, dict) and isinstance(s.get("label"), str) and s["label"].strip()
                    and isinstance(s.get("url"), str) and s["url"].startswith("https://eur-lex.europa.eu/")
                    for s in e["sources"]):
                raise ValueError(f"{where}: sources este o listă de surse EUR-Lex, cu label și url")
        out[e["celex"]] = e
    return out


def current(celex: str, summary: dict | None, entries: dict[str, dict]) -> dict | None:
    """Secțiunea actului, dacă există, se aplică, are forma cerută, actul are rezumat pe pagină și rezumatul este cel
    lângă care a fost scrisă; altfel None (pagina nu o arată)."""
    e = entries.get(celex)
    if not e or e.get("applies", True) is False or summary is None:
        return None
    if not well_formed(e["text"]) or e["summary"] != summary_key(summary):
        return None
    return {"text": e["text"], "checked": e["checked"], "sources": e["sources"], "reviewers": len(e["reviewers"])}
