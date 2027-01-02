"""Clasificarea pentru filtrul „Te privesc direct” de pe paginile Directive și Regulamente (decizia proprietarului din
2026-12-06): pentru fiecare act, dacă îți dă drepturi sau obligații ca persoană ori schimbă produsele și serviciile pe
care le folosești. Scrisă de pipeline/cetateni_round.py din titlul și rezumatul de pe pagină și păstrată în
content/cetateni.yaml numai cu acordul tuturor recenzenților. Un act fără intrare este neclasificat și nu apare în
filtru.
"""

import re
from datetime import date, datetime
from pathlib import Path

import yaml

FILE = Path(__file__).resolve().parent.parent / "content" / "cetateni.yaml"
CELEX = re.compile(r"3\d{4}[LR]\d{4}")
HEADER = """\
# Clasificarea pentru filtrul „Te privesc direct” (pipeline/cetateni.py): la regulamente, scrisă de
# pipeline/cetateni_round.py din titlul și rezumatul de pe pagina actului; la directive, decizia scriitorului din
# runda „Ce înseamnă pentru tine” (pipeline/personal_round.py), verificată de aceiași recenzenți.
# te_priveste: true când actul îți dă drepturi sau obligații ca persoană ori schimbă produsele și serviciile pe care
# le folosești (criteriul aprobat de proprietar la 2026-12-06). O intrare este aici numai cu acordul tuturor
# recenzenților; un act fără intrare nu apare în filtru.
#
# motiv: motivul deciziei, nu se arată pe site (la directive: textul secțiunii aprobate, o frază neutră când
# textul a fost respins, motivul scriitorului la „nu e cazul”; după o revizie, motivul deciziei rejudecate).
# checked: data acordului. writer: cine a luat decizia (modelul sau, pentru deciziile verificate cu
# --din-personal, runda „Ce înseamnă pentru tine”). reviewers: cei care au aprobat decizia.

"""


def load(path: Path | None = None) -> dict[str, bool]:
    """te_priveste, după CELEX. ValueError pentru o intrare greșită (oprește rularea, ca orice conținut greșit)."""
    path = path or FILE
    if not path.exists():
        return {}
    entries = yaml.safe_load(path.read_text())
    if entries is None:
        return {}
    if not isinstance(entries, list):
        raise ValueError(f"{path.name}: nu este o listă de intrări")
    out: dict[str, bool] = {}
    for n, e in enumerate(entries, 1):
        where = f"{path.name}, intrarea {n}"
        if not isinstance(e, dict):
            raise ValueError(f"{where}: nu este o intrare")
        celex = e.get("celex")
        if not isinstance(celex, str) or not CELEX.fullmatch(celex):
            raise ValueError(f"{where}: CELEX greșit: {celex!r}")
        where += f" ({celex})"
        if celex in out:
            raise ValueError(f"{where}: apare de două ori")
        if not isinstance(e.get("te_priveste"), bool):
            raise ValueError(f"{where}: te_priveste este true sau false")
        if not isinstance(e.get("motiv"), str) or not e["motiv"].strip():
            raise ValueError(f"{where}: lipsește motivul")
        if not isinstance(e.get("writer"), str) or not e["writer"].strip():
            raise ValueError(f"{where}: lipsește scriitorul")
        reviewers = e.get("reviewers")
        if (not isinstance(reviewers, list) or not all(isinstance(r, str) and r.strip() for r in reviewers)
                or len(reviewers) < 2 or len({r.strip().casefold() for r in reviewers}) != len(reviewers)):
            raise ValueError(f"{where}: trebuie cel puțin doi recenzenți, diferiți")
        checked = e.get("checked")
        try:
            if isinstance(checked, datetime) or not isinstance(checked, date | str):
                raise ValueError
            if isinstance(checked, str):
                date.fromisoformat(checked)
        except ValueError:
            raise ValueError(f"{where}: checked nu este o dată: {checked!r}") from None
        out[celex] = e["te_priveste"]
    return out


def add(entries: list[dict], path: Path | None = None, remove: set[str] = frozenset()) -> None:
    """Adaugă sau înlocuiește intrările, după CELEX, scoate actele din `remove` și rescrie fișierul ordonat. Copia nouă
    se verifică înainte să ia locul fișierului: una pe care load() ar refuza-o nu strică fișierul bun."""
    path = path or FILE
    if path.exists():
        load(path)  # un fișier vechi greșit (o dublură, o intrare stricată) oprește scrierea, nu e rescris pe tăcute
    old = (yaml.safe_load(path.read_text()) or []) if path.exists() else []
    by = {e["celex"]: e for e in old}
    if not entries and not (remove & set(by)):
        return
    for c in remove:
        by.pop(c, None)
    for e in entries:
        by[e["celex"]] = {**e, "checked": e["checked"].isoformat() if isinstance(e["checked"], date) else e["checked"]}
    # Fiecare intrare cu lista ei de recenzenți: o listă comună ar ieși în YAML ca ancoră (&id001) și alias.
    body = yaml.safe_dump([{**by[c], "reviewers": list(by[c].get("reviewers") or [])} for c in sorted(by)],
                          allow_unicode=True, sort_keys=False, width=120)
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(HEADER + body)
        load(tmp)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
