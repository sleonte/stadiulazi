"""Ce s-a schimbat de la rularea anterioară, din sursele oficiale înseși (adăugat la 2026-11-21).

Fiecare rulare scrie un instantaneu compact al celor găsite: pentru fiecare directivă și regulament
urmărit, stadiul fiecărui stat, procedurile (cu deciziile lor și deciziile Curții) și măsurile notificate,
termenele; fiecare procedură pe care registrul o listează împotriva României; actele ulterioare pe care
Cellar le leagă de fiecare act urmărit (modificări, rectificări, abrogări, ...) și propunerile Comisiei de
modificare a unuia dintre ele. Rularea următoare își compară instantaneul cu cel anterior și listează
fiecare diferență, fiecare cu adresa sursei:

    data/processed/changes/snapshot.json         instantaneul ultimei rulări
    data/processed/changes/snapshot-before.json  cel dinaintea lui: a doua rulare din aceeași zi se compară
                                                 cu acesta, ca o reconstruire să raporteze tot schimbările
                                                 zilei
    data/processed/changes/<zi>.json             schimbările zilei

Lista ajunge în raportul rulării și, în GitHub Actions, în rezumatul jobului. Este un raport pentru cel
care întreține proiectul, nu o pagină a site-ului: nimic de aici nu stabilește o situație sau o dată, iar
o eroare din el se afișează fără să oprească rularea (run.report_day_changes). O parte fără nimic cu care
să fie comparată (prima rulare, o arhivă făcută înainte de adăugarea unei surse) înregistrează un punct de
plecare și nu listează nimic; o parte care îi lipsește unei rulări se păstrează din ultimul instantaneu,
ca rularea următoare să compare tot cu ce s-a văzut ultima dată.
"""

import json
import os
import re
from collections import Counter
from datetime import date
from pathlib import Path

from . import cellar, legislatie, themis

SNAPSHOT = "snapshot.json"
BEFORE = "snapshot-before.json"
VERSION = 2
SUMMARY_LINES = 150  # pe grupă, în rezumatul jobului GitHub; fișierul zilei le are pe toate
RECENT_DAYS = 90  # titlurile se preiau pentru actele legate cel mult atât de vechi și pentru propunerile în curs

EURLEX = "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:{celex}"
NIM = "https://eur-lex.europa.eu/legal-content/RO/NIM/?uri=CELEX:{celex}"
OEIL = "https://oeil.europarl.europa.eu/oeil/en/procedure-file?reference={ref}"
PROCEDURE = re.compile(r"^(\d{4})/(\d{4})/([A-Z]{3})$")


def eurlex(celex: str) -> str:
    return EURLEX.format(celex=celex)


def oeil(procedure: str | None) -> str | None:
    """Referința Cellar "2025/0045/COD" este "2025/0045(COD)" la Parlament; None pentru orice altă formă."""
    m = PROCEDURE.match(procedure or "")
    return OEIL.format(ref=f"{m[1]}/{m[2]}({m[3]})") if m else None


# --- Instantaneul ---------------------------------------------------------------------------------

def _case(c: dict) -> dict:
    """O procedură, așa cum o păstrează un fișier prelucrat (Case.model_dump). Stadiul ei este o
    proprietate, nu se păstrează."""
    decisions = c.get("decisions") or []
    stage = "case_closed" if not c["active"] else (decisions[-1]["stage"] if decisions else "formal_notice")
    return {
        "active": c["active"],
        "stage": stage,
        "kind": c.get("kind"),
        "decisions": [[d["date"], d["stage"], d["label_ro"], d.get("court_case")] for d in decisions],
        "rulings": sorted({d["court_ruling"]["celex"] for d in decisions if d.get("court_ruling")}),
    }


def _act(report: dict, kind: str) -> dict:
    """Raportul unei directive sau al unui regulament, așa cum îl păstrează un fișier prelucrat
    (model_dump(mode="json"))."""
    act = report["directive"] if kind == "directive" else report["regulation"]
    if kind == "directive":
        deadlines = act.get("transposition_dates", [])
        reason = act.get("tracked_reason")
    else:
        deadlines = sorted({d["date"] for d in act.get("deadlines", [])})
        reason = sorted(act.get("tracked", []))
    return {
        "kind": kind,
        "number": act["number"],
        "name": act["short_name_ro"],
        "reason": reason,
        "main_deadline": act.get("main_deadline"),
        "deadlines": deadlines,  # datele de transpunere ale unei directive; termenele Cellar ale unui regulament
        "states": {
            s["country"]: {
                "stage": s["stage"],
                "cases": {c["number"]: _case(c) for c in s.get("cases", [])},
                "measures": sorted(m["celex"] for m in s.get("measures", [])),
                # Numai România: actele din Monitorul Oficial care spun că transpun directiva (legislatie.py).
                "national_acts": {
                    a["doc_id"]: {
                        "title": a["title"][:200],
                        "journal": f"{a['journal_number']} din {a['journal_date']}",
                        "notified": a.get("notified", False),
                        "url": a["sources"][0]["url"],
                    }
                    for a in s.get("national_acts", [])
                },
            }
            for s in report["statuses"]
        },
    }


def _delegated(report: dict) -> dict[str, dict]:
    """Regulamentele delegate de sub o directivă, fiecare cu procedurile lui pe state (nu stabilesc
    niciodată un stadiu)."""
    out = {}
    for d in report.get("delegated", []):
        states: dict[str, dict] = {}
        for c in d.get("cases", []):
            states.setdefault(c["country"], {"stage": None, "cases": {}, "measures": []})["cases"][c["number"]] = _case(c)
        out[d["celex"]] = {"kind": "delegated", "number": d["celex"], "name": d["title_ro"], "reason": None,
                           "main_deadline": None, "deadlines": [], "states": states}
    return out


def snapshot(day: date, directives: list[dict], regulations: list[dict], state: dict | None,
             links: list[dict] | None, proposals: dict[str, dict] | None, titles: dict[str, str] | None = None,
             relations: list[str] | None = None, national_asked: list[str] | None = None,
             registry: dict | None = None, unwatched: set[str] = frozenset(),
             unlinked: set[str] = frozenset()) -> dict:
    """Instantaneul rulării. `directives` și `regulations` sunt rapoarte serializate ca JSON
    (model_dump(mode="json")); `state`, înregistrarea tuturor procedurilor împotriva României, serializată
    la fel; None pentru ce îi lipsește acestei rulări. `relations`: relațiile despre care a întrebat
    monitorizarea (implicit: cellar.LINK_RELATIONS). `national_asked`: directivele pentru care există un
    răspuns al Portalului legislativ (legislatie.py); None când arhiva nu îl are. `registry`: numerele
    registrului Comisiei văzute de această rulare (run.registry_counts), cu care scripts/registru_schimbat.py
    compară registrul de mai târziu; None când rularea nu le are. `unwatched`: never_watched. `unlinked`:
    actele despre care Cellar nu întoarce azi nimic (run.unlinked_today). Un regulament delegat care are și pagina
    lui de regulament se păstrează ca regulament."""
    acts = {r["directive"]["celex"]: _act(r, "directive") for r in directives}
    acts |= {r["regulation"]["celex"]: _act(r, "regulation") for r in regulations}
    for r in directives:
        for celex, act in _delegated(r).items():
            acts.setdefault(celex, act)
    return {
        "version": VERSION,
        "day": day.isoformat(),
        "acts": acts,
        "state": None if state is None else {
            "country": state["country"],
            "cases": {x["case"]["number"]: _case(x["case"]) for x in state["cases"]},
        },
        "links": links,
        "proposals": proposals,
        "titles": titles or {},
        # Despre ce a întrebat monitorizarea: un act ulterior sau o propunere este o noutate numai pentru
        # un act despre care s-a întrebat data trecută, printr-o relație despre care s-a întrebat data
        # trecută (un act sau o relație adăugată de atunci își aduce istoricul). Monitorizarea întreabă
        # despre directivele și regulamentele cu pagină (run.fetch_raw), nu despre regulamentele delegate
        # arătate sub o directivă.
        "watch_acts": sorted(c for c, a in acts.items() if a["kind"] != "delegated" and c not in unwatched) if links is not None else None,
        # O relație prin care un asemenea act îl modifică pe altul nu este o noutate la revenirea lui (diff): dacă actul
        # modificat a intrat în listă între timp, ultimul instantaneu nu avea ce relație să păstreze.
        "unlinked": sorted(unlinked) if links is not None else None,
        "relations": sorted(cellar.LINK_RELATIONS if relations is None else relations) if links is not None else None,
        "national_asked": sorted(national_asked) if national_asked is not None else None,
        # Cum s-au tăiat ferestrele acelor răspunsuri: un act găsit numai de ferestrele noi nu este o noutate (diff).
        "national_windows": legislatie.WINDOWS,
        # Nu se păstrează dintr-un instantaneu anterior (carry_over): sunt numerele văzute de această rulare,
        # sau nimic.
        "registry": registry,
    }


WATCH = ("links", "proposals", "titles", "watch_acts", "unlinked", "relations")


# Situațiile finale ale unei proceduri de propunere: numai prima apariție a uneia dintre ele dă o alertă.
FINAL_FLAGS = ("adopted", "withdrawn")


def _final(procedures: dict[str, list[str]]) -> set[str]:
    return {f for flags in procedures.values() for f in flags if f in FINAL_FLAGS}


def _history(snapshot: dict | None) -> dict[str, set[str]]:
    """{celex: situațiile finale văzute vreodată}: `final_seen` din instantaneu, plus cele de pe procedurile
    propunerilor lui (un instantaneu mai vechi nu are `final_seen`)."""
    out: dict[str, set[str]] = {c: set(f) for c, f in ((snapshot or {}).get("final_seen") or {}).items()}
    for celex, p in ((snapshot or {}).get("proposals") or {}).items():
        out.setdefault(celex, set()).update(_final(p["procedures"]))
    return out


def remember_final(base: dict | None, latest: dict | None, new: dict) -> None:
    """La 2026-12-04, Cellar a pierdut la 19 propuneri referința procedurii ("2016/0397/COD adopted" a devenit
    "procedură fără referință adopted") sau procedura întreagă ("pending" a devenit "fără procedură"), fără vreo
    schimbare reală; o potrivire a procedurilor fără referință cu cele cunoscute s-a dovedit nesigură. Situația
    unei propuneri merge numai înainte (în curs, apoi adoptată sau retrasă), deci instantaneul ține, pe CELEX,
    situațiile finale văzute vreodată (`final_seen`), și pentru o propunere care lipsește azi: din baza comparației,
    din ultimul instantaneu (la a doua rulare din aceeași zi, cel al zilei) și din ce se vede azi. Alertă dă numai
    una nouă (diff); orice altă schimbare a procedurilor se listează fără alertă (`proposal_reference`). Istoricul nu
    se curăță (circa 270 de propuneri și 8 KB la 2026-12-04). Nu schimbă nimic din ce se arată pe site."""
    if new.get("proposals") is None:
        return
    seen: dict[str, set[str]] = {}
    for snapshot in (base, latest, {"proposals": new["proposals"]}):
        for celex, flags in _history(snapshot).items():
            seen.setdefault(celex, set()).update(flags)
    new["final_seen"] = {c: sorted(f) for c, f in sorted(seen.items()) if f}
    # O propunere cu o situație finală nouă față de bază, văzută la o rulare anterioară din aceeași zi: actele
    # urmărite pe care le viza la acele rulări, ca raportul zilei (care îl înlocuiește pe cel anterior) să păstreze
    # situația și când propunerea lipsește acum sau nu mai vizează niciunul dintre ele (diff). Numai dintr-un
    # instantaneu al aceleiași zile: cel de ieri are rapoartele lui, nu pe ale zilei.
    new["final_earlier"] = {}
    if not latest or latest.get("day") != new.get("day"):
        return
    old_seen, then_seen, asked = _history(base), _history(latest), _asked(base)
    before = set((base or {}).get("proposals") or {})  # proposal_status nu filtrează actele vizate (diff)
    # {celex: {situație: acte}}: fiecare situație finală rămâne legată de actele pe care propunerea le viza când
    # s-a văzut (vizibilă atunci sau ținută din rulările anterioare, `final_seen`).
    earlier: dict[str, dict[str, set[str]]] = {
        c: {f: set(t) for f, t in by.items()} for c, by in (latest.get("final_earlier") or {}).items()}
    for c, p in (latest.get("proposals") or {}).items():
        for f in then_seen.get(c, set()) - old_seen.get(c, set()):
            earlier.setdefault(c, {}).setdefault(f, set()).update(p["targets"])
    new["final_earlier"] = {}
    for c, by in sorted(earlier.items()):
        fresh = seen.get(c, set()) - old_seen.get(c, set())
        kept = {f: sorted(t if c in before else t & asked) for f, t in sorted(by.items()) if f in fresh}
        kept = {f: t for f, t in kept.items() if t}
        if kept:
            new["final_earlier"][c] = kept


def _asked(base: dict | None) -> set[str]:
    """Actele despre care a întrebat monitorizarea bazei comparației (toate actele ei, dacă e mai veche)."""
    if not base:
        return set()
    return set(base.get("acts") or {} if base.get("watch_acts") is None else base["watch_acts"])


def carry_over(latest: dict | None, new: dict) -> dict:
    """O parte care îi lipsește acestei rulări (sursa ei a eșuat, sau o arhivă fără ea) o păstrează pe
    cea din ultimul instantaneu (la a doua rulare din aceeași zi, pe cea a zilei, nu pe cea cu care se
    compară), ca rularea următoare să compare cu ce s-a văzut ultima dată, în loc să înceapă un nou punct
    de plecare. Monitorizarea se păstrează întreagă, cu actele și relațiile despre care a întrebat."""
    if not latest:
        return new
    if new.get("state") is None and latest.get("state") is not None:
        new["state"] = latest["state"]
        new.setdefault("carried", []).append("state")
    if new.get("links") is None and latest.get("links") is not None:
        for part in WATCH:
            new[part] = latest.get(part)
        new.setdefault("carried", []).append("watch")
    return new


def carry_unlinked(latest: dict | None, links: list[dict] | None, proposals: dict[str, dict] | None,
                   unlinked: set[str]) -> tuple[list[dict] | None, dict[str, dict] | None]:
    """Relațiile și propunerile din ultimul instantaneu ale actelor despre care Cellar nu întoarce azi nimic
    (run.unlinked_today), ca act urmărit sau ca act care îl modifică pe altul. Monitorizarea le caută tot după CELEX: fără ele, raportul le-ar da azi ca dispărute și, la
    revenirea actului, ca noi, cu alertă (decizia proprietarului din 2026-12-04: fără alertă)."""
    if not unlinked or not latest or links is None or proposals is None:
        return links, proposals
    seen = {(x["target"], x["relation"], x["act"]) for x in links}
    links = links + [x for x in latest.get("links") or [] if unlinked & {x["target"], x["act"]}
                     and (x["target"], x["relation"], x["act"]) not in seen]
    proposals = {c: dict(p) for c, p in proposals.items()}
    for celex, old in (latest.get("proposals") or {}).items():
        if kept := set(old["targets"]) & unlinked:
            new = proposals.setdefault(celex, {**old, "targets": []})
            new["targets"] = sorted({*new["targets"], *kept})
    return sorted(links, key=lambda x: (x["target"], x["relation"], x["act"])), dict(sorted(proposals.items()))


def never_watched(latest: dict | None, unlinked: set[str]) -> set[str]:
    """Dintre actele despre care Cellar nu întoarce azi nimic, cele despre care nici monitorizarea ultimului instantaneu
    nu a întrebat (sau nu există una): carry_unlinked nu are ce păstra, deci nu intră în `watch_acts`, iar la
    revenire relațiile lor vechi nu trec drept noi."""
    return unlinked - (_asked(latest) if latest and latest.get("links") is not None else set())


def from_processed(processed: Path) -> dict | None:
    """Un instantaneu construit din fișierele prelucrate, pentru prima rulare a acestui modul (sau după o
    schimbare a formatului lui): numai actele (lista României și monitorizarea Cellar nu sunt în ele).
    None dacă nu există niciunul."""
    directives = [json.loads(p.read_text()) for p in sorted(processed.glob("3*.json"))]
    regulations = [json.loads(p.read_text()) for p in sorted((processed / "regulations").glob("3*.json"))]
    if not directives:
        return None
    day = max(date.fromisoformat(r["retrieved"]) for r in directives)
    return snapshot(day, directives, regulations, None, None, None)


def _usable(path: Path, before: date | None = None) -> dict | None:
    """Un instantaneu în acest format, datat înainte de `before`, dacă e dat; altfel None."""
    if not path.exists():
        return None
    s = json.loads(path.read_text())
    if s.get("version") != VERSION or (before and date.fromisoformat(s["day"]) >= before):
        return None
    return s


def load_base(folder: Path, processed: Path, day: date) -> tuple[dict | None, str, dict | None]:
    """(instantaneul cu care se compară această rulare, de unde provine, ultimul instantaneu din care se
    păstrează o parte lipsă). Citit înainte ca rularea să-și scrie fișierele prelucrate. Un instantaneu
    chiar din `day` înseamnă a doua rulare din acea zi: se compară cu cel dinaintea lui. Nu ridică
    niciodată o excepție: un instantaneu care nu se poate citi devine punct de plecare, scris în raport."""
    latest = None
    try:
        if (folder / SNAPSHOT).exists():
            s = json.loads((folder / SNAPSHOT).read_text())
            day_of = date.fromisoformat(s["day"])
            latest = s if s.get("version") == VERSION else None
            if day_of > day:
                return None, (f"ultimul instantaneu ({day_of}) este mai nou decât datele acestei rulări ({day}): "
                              "nu s-a comparat nimic"), None
            if latest and day_of < day:
                return latest, f"instantaneul din {latest['day']}", latest
            if day_of == day and (b := _usable(folder / BEFORE, before=day)):
                return b, f"instantaneul din {b['day']} (a doua rulare din {day})", latest
        # Niciun instantaneu folosibil: actele din fișierele prelucrate (stadii, proceduri, ...), dacă sunt
        # mai vechi.
        s = from_processed(processed) if processed.exists() else None
        if s and date.fromisoformat(s["day"]) < day:
            return s, f"fișierele prelucrate din {s['day']} (încă niciun instantaneu în acest format)", latest
        return None, "nu există date anterioare: numai punct de plecare", latest
    except Exception as e:  # noqa: BLE001 - un raport pentru cel care întreține proiectul nu oprește niciodată rularea
        # Un snapshot-before.json stricat lasă totuși instantaneul zilei, din care se păstrează o parte
        # lipsă.
        return None, f"instantaneul nu poate fi citit ({type(e).__name__}: {e}): numai punct de plecare", latest


def _write(path: Path, text: str) -> None:
    """Scrie printr-un fișier temporar, ca o rulare oprită în timpul scrierii să nu lase niciodată o
    jumătate de instantaneu."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def save(folder: Path, base: dict | None, new: dict, found: list[dict], since: str) -> Path | None:
    """Scrie instantaneul, pe cel dinaintea lui și schimbările zilei. Nu se scrie nimic când ultimul
    instantaneu este mai nou decât această rulare (o reconstruire fără rețea a unei arhive mai vechi)."""
    folder.mkdir(parents=True, exist_ok=True)
    for tmp in folder.glob("*.tmp"):  # lăsate de o rulare oprită în timpul scrierii
        tmp.unlink()
    latest = folder / SNAPSHOT
    try:
        newer = latest.exists() and json.loads(latest.read_text())["day"] > new["day"]
    except Exception:  # noqa: BLE001 - un instantaneu care nu poate fi citit se înlocuiește
        newer = False  # load_base a făcut deja rularea punct de plecare
    if newer:
        return None
    if base is not None:
        _write(folder / BEFORE, json.dumps(base, ensure_ascii=False))
    elif (folder / BEFORE).exists():
        (folder / BEFORE).unlink()  # punct de plecare: un snapshot-before mai vechi nu trebuie să devină baza unei a doua rulări
    _write(latest, json.dumps(new, ensure_ascii=False))
    out = folder / f"{new['day']}.json"
    _write(out, json.dumps({"day": new["day"], "since": base["day"] if base else None, "compared_with": since,
                            "changes": found}, ensure_ascii=False, indent=1))
    return out


# --- Diferențe ------------------------------------------------------------------------------------

def _change(kind: str, url: str, **fields) -> dict:
    return {"kind": kind, **{k: v for k, v in fields.items() if v is not None}, "url": url}


def _case_changes(act: str | None, country: str, number: str, old: dict | None, new: dict | None) -> list[dict]:
    url = themis.PUBLIC_CASE.format(number=number)
    if new is None:  # a dispărut din răspunsul registrului: nu e o închidere, doar se raportează
        return [_change("case_gone", url, act=act, country=country, case=number)]
    if old is None:
        last = new["decisions"][-1] if new["decisions"] else None
        return [_change("case_new", url, act=act, country=country, case=number, case_kind=new["kind"],
                        after=new["stage"], date=last[0] if last else None, label=last[2] if last else None)]
    out = []
    # Deciziile după (dată, stadiu, etichetă), numărate: una adăugată, scoasă sau reformulată se
    # listează.
    key = lambda d: (d[0], d[1], d[2])  # noqa: E731
    before, after = Counter(map(key, old["decisions"])), Counter(map(key, new["decisions"]))
    for d in sorted((after - before).elements()):
        out.append(_change("decision", url, act=act, country=country, case=number, date=d[0], after=d[1], label=d[2]))
    for d in sorted((before - after).elements()):
        out.append(_change("decision_gone", url, act=act, country=country, case=number, date=d[0], before=d[1], label=d[2]))
    old_refs = {key(d): d[3] for d in old["decisions"]}
    for d in new["decisions"]:
        if key(d) in old_refs and old_refs[key(d)] != d[3]:
            out.append(_change("court_case", url, act=act, country=country, case=number, date=d[0],
                               before=old_refs[key(d)], after=d[3]))
    if old["active"] and not new["active"]:
        out.append(_change("case_closed", url, act=act, country=country, case=number, before=old["stage"]))
    elif not old["active"] and new["active"]:
        out.append(_change("case_reopened", url, act=act, country=country, case=number, after=new["stage"]))
    if old["kind"] != new["kind"]:
        out.append(_change("case_kind", url, act=act, country=country, case=number, before=old["kind"], after=new["kind"]))
    return out + _ruling_changes(act, country, number, old, new)


def _ruling_changes(act: str | None, country: str, number: str, old: dict, new: dict) -> list[dict]:
    if old["rulings"] is None or new["rulings"] is None:  # o înregistrare din lista României: nu păstrează deciziile Curții
        return []
    out = []
    for celex in sorted(set(new["rulings"]) - set(old["rulings"])):
        out.append(_change("court_ruling", eurlex(celex), act=act, country=country, case=number, ruling=celex))
    for celex in sorted(set(old["rulings"]) - set(new["rulings"])):
        out.append(_change("court_ruling_gone", eurlex(celex), act=act, country=country, case=number, ruling=celex))
    return out


EMPTY_STATE = {"stage": None, "cases": {}, "measures": []}


def _act_changes(celex: str, old: dict, new: dict, old_known: dict[str, dict], new_known: dict[str, dict]) -> list[dict]:
    """`old_known`, `new_known`: toate procedurile din oricare instantaneu, după număr (orice act și lista
    României). O procedură care apare sub acest act, dar era cunoscută în altă parte, este raportată ca
    "acum încadrată la" acest act (un temei juridic schimbat sau una mutată prin content/directives.yaml),
    nu ca nouă, și se compară cu înregistrarea ei de acolo; una care iese de sub acest act, dar este încă
    cunoscută, este raportată ca "nu mai este încadrată la" el (schimbările ei se listează acolo unde este
    acum), nu ca dispărută din registru."""
    url = eurlex(celex)
    out = []
    if old["kind"] != new["kind"]:
        # Un regulament delegat care are acum pagina lui (sau a pierdut-o): stadiile lui nu se păstrau
        # înainte.
        out.append(_change("act_kind", url, act=celex, before=old["kind"], after=new["kind"]))
    if old["reason"] != new["reason"] and old["kind"] == new["kind"] != "delegated":
        out.append(_change("tracked_reason", url, act=celex, before=old["reason"], after=new["reason"]))
    if old["main_deadline"] != new["main_deadline"]:
        out.append(_change("deadline", url, act=celex, before=old["main_deadline"], after=new["main_deadline"]))
    if old["deadlines"] != new["deadlines"] and old["kind"] == new["kind"]:
        out.append(_change("deadlines", url, act=celex, act_kind=new["kind"], before=old["deadlines"], after=new["deadlines"]))
    compare_stage = old["kind"] == new["kind"] != "delegated"
    for country in sorted(set(old["states"]) | set(new["states"])):
        o, n = old["states"].get(country, EMPTY_STATE), new["states"].get(country, EMPTY_STATE)
        if compare_stage and o["stage"] != n["stage"]:
            out.append(_change("stage", themis.PUBLIC_SEARCH.format(celex=celex),
                               act=celex, country=country, before=o["stage"], after=n["stage"]))
        for number in sorted(set(o["cases"]) | set(n["cases"])):
            oc, nc = o["cases"].get(number), n["cases"].get(number)
            case_url = themis.PUBLIC_CASE.format(number=number)
            if oc is None and number in old_known:
                out.append(_change("case_listed", case_url, act=celex, country=country, case=number, after=nc["stage"]))
                out += _case_changes(celex, country, number, old_known[number], nc)
            elif nc is None and number in new_known:
                out.append(_change("case_unlisted", case_url, act=celex, country=country, case=number, before=oc["stage"]))
            else:
                out += _case_changes(celex, country, number, oc, nc)
        if old["kind"] != new["kind"]:
            continue  # o intrare de regulament delegat nu păstra măsuri: nu sunt noi
        added, removed = sorted(set(n["measures"]) - set(o["measures"])), sorted(set(o["measures"]) - set(n["measures"]))
        if added:
            out.append(_change("measures_added", NIM.format(celex=celex), act=celex, country=country,
                               count=len(added), measures=added))
        if removed:
            out.append(_change("measures_removed", NIM.format(celex=celex), act=celex, country=country,
                               count=len(removed), measures=removed))
    return out


def _national_changes(celex: str, old: dict, new: dict) -> list[dict]:
    out = []
    for country in sorted(set(old["states"]) | set(new["states"])):
        o = old["states"].get(country, {}).get("national_acts") or {}
        n = new["states"].get(country, {}).get("national_acts") or {}
        for doc in sorted(set(n) - set(o), key=int):
            a = n[doc]
            out.append(_change("national_act_new", a["url"], act=celex, country=country, doc=doc, title=a["title"],
                               journal=a["journal"], notified=a["notified"]))
        for doc in sorted(set(o) - set(n), key=int):
            a = o[doc]
            out.append(_change("national_act_gone", a["url"], act=celex, country=country, doc=doc, title=a["title"],
                               journal=a["journal"]))
        for doc in sorted(set(o) & set(n), key=int):
            if o[doc]["notified"] != n[doc]["notified"]:
                out.append(_change("national_act_notified", n[doc]["url"], act=celex, country=country, doc=doc,
                                   title=n[doc]["title"], journal=n[doc]["journal"], notified=n[doc]["notified"]))
    return out


def _open_cases(act: dict) -> list[str]:
    return sorted(f"{country} {number} {c['stage']}" for country, s in act["states"].items()
                  for number, c in s["cases"].items() if c["active"])


def diff(base: dict | None, new: dict) -> list[dict]:
    """Toate diferențele dintre două instantanee. O parte care îi lipsește bazei este punct de plecare: nu
    se listează nimic."""
    if base is None:
        return []
    out: list[dict] = []
    old_acts, new_acts = base["acts"], new["acts"]

    def known(snap: dict) -> dict[str, dict]:
        """Toate procedurile, după număr; înregistrarea unui act are întâietate față de cea din lista
        României. Înregistrarea din listă nu are nicio decizie a Curții (run.state_record nu atașează
        niciuna), așa că una luată de acolo nu compară niciodată deciziile Curții."""
        out = {n: {**c, "rulings": None} for n, c in (snap.get("state") or {}).get("cases", {}).items()}
        for a in snap["acts"].values():
            for s in a["states"].values():
                out.update(s["cases"])
        return out
    old_known, new_known = known(base), known(new)
    # Un act care intră în listă sau iese din ea: cu procedurile lui deschise (o directivă intră printr-o
    # procedură deschisă nouă și iese când se închide ultima). Un regulament delegat intră sau iese odată
    # cu directiva lui, așa că se listează numai când are o procedură deschisă.
    state_country = (new.get("state") or {}).get("country") if base.get("state") else None
    for celex in sorted(set(new_acts) - set(old_acts)):
        a = new_acts[celex]
        if a["kind"] != "delegated" or _open_cases(a):
            out.append(_change("tracked_added", eurlex(celex), act=celex, act_kind=a["kind"], reason=a["reason"],
                               open_cases=_open_cases(a)))
        # O procedură cunoscută sub un act care intră în listă (mutată de la alt act): comparată cu
        # înregistrarea ei de acolo. Lista României face asta pentru procedurile României.
        for country, st in a["states"].items():
            for number, case in st["cases"].items():
                if number in old_known and country != state_country:
                    out.append(_change("case_listed", themis.PUBLIC_CASE.format(number=number), act=celex,
                                       country=country, case=number, after=case["stage"]))
                    out += _case_changes(celex, country, number, old_known[number], case)
                elif number in old_known:  # ale României: lista compară restul, dar nu păstrează deciziile Curții
                    out += _ruling_changes(celex, country, number, old_known[number], case)
    for celex in sorted(set(old_acts) - set(new_acts)):
        a = old_acts[celex]
        if a["kind"] != "delegated" or _open_cases(a):
            out.append(_change("tracked_removed", eurlex(celex), act=celex, act_kind=a["kind"],
                               open_cases=_open_cases(a)))
    both = set(old_acts) & set(new_acts)
    for celex in sorted(both):
        out += _act_changes(celex, old_acts[celex], new_acts[celex], old_known, new_known)
    # Actele românești care spun că transpun o directivă: numai pentru directivele pentru care ambele rulări au
    # un răspuns al Portalului legislativ (altfel, o arhivă fără el ar arăta toate actele drept dispărute), cu
    # ferestrele tăiate la fel (altfel, un act publicat demult și găsit abia acum ar părea nou).
    asked = set(base.get("national_asked") or []) & set(new.get("national_asked") or [])
    if base.get("national_windows") != new.get("national_windows"):
        asked = set()
    for celex in sorted(asked & both):
        out += _national_changes(celex, old_acts[celex], new_acts[celex])

    # Toate procedurile împotriva României pe care actele de mai sus nu le acoperă: articole din tratate,
    # acte nelegate, procedurile unui act care intră în listă sau iese din ea azi și o procedură mutată la
    # unul dintre acestea. Acoperite: toate procedurile listate azi sub un act urmărit în ambele rulări și
    # toate cele dispărute din acele acte și de peste tot în altă parte.
    if base.get("state") and new.get("state"):
        listed_now = {n for c in both for s in new_acts[c]["states"].values() for n in s["cases"]}
        listed_then = {n for c in both for s in old_acts[c]["states"].values() for n in s["cases"]}
        compared = listed_now | (listed_then - set(new_known))
        country = new["state"]["country"]
        old_cases, new_cases = base["state"]["cases"], new["state"]["cases"]
        for number in sorted((set(old_cases) | set(new_cases)) - compared):
            out += _case_changes(None, country, number, old_cases.get(number), new_cases.get(number))

    # Registrul nu a răspuns: procedurile sunt cele de la ultima lui preluare, deci mai sus nu apare nicio schimbare a
    # lor; ce s-a schimbat între timp apare la prima rulare cu registrul.
    registry = new.get("registry") or {}
    if registry.get("unavailable") or registry.get("down"):
        out.append(_change("register_down", themis.PUBLIC_STATE_OPEN.format(code="RO"), date=new["registry"]["retrieved"]))

    # Actele ulterioare asupra unui act urmărit, pentru actele urmărite în ambele rulări (un act urmărit
    # de curând își aduce istoricul).
    asked = _asked(base)
    # Despre ce a întrebat monitorizarea acestei rulări: numai acolo poate dispărea o relație sau o
    # propunere.
    watched_now = set(new_acts if new.get("watch_acts") is None else new["watch_acts"])
    relations = set(cellar.LINK_RELATIONS if base.get("relations") is None else base["relations"])
    if base.get("links") is not None and new.get("links") is not None:
        old = {(x["target"], x["relation"], x["act"]) for x in base["links"]}
        lost = set(base.get("unlinked") or [])
        for x in new["links"]:
            if x["target"] in asked and x["act"] not in lost and x["relation"] in relations and (x["target"], x["relation"], x["act"]) not in old:
                out.append(_change("link_new", eurlex(x["act"]), act=x["target"], relation=x["relation"],
                                   by=x["act"], date=x["date"], title=new["titles"].get(x["act"])))
        current = {(x["target"], x["relation"], x["act"]) for x in new["links"]}
        asked_now = set(cellar.LINK_RELATIONS if new.get("relations") is None else new["relations"])
        for t, r, a in sorted(old - current):
            if t in watched_now and r in asked_now and r in cellar.LINK_RELATIONS:
                out.append(_change("link_gone", eurlex(a), act=t, relation=r, by=a))

    # Propunerile de modificare a unui act urmărit: cele noi, cele dispărute, actele-țintă, procedurile
    # și schimbările de situație.
    if base.get("proposals") is not None and new.get("proposals") is not None:
        olds, news = base["proposals"], new["proposals"]
        old_seen, new_seen = _history(base), _history(new)
        reported = set()  # propunerile a căror situație finală nouă e deja într-o linie a raportului
        for celex in sorted(set(olds) | set(news)):
            o, p = olds.get(celex), news.get(celex)
            url = oeil(cellar.main_procedure(p or o)) or eurlex(celex)
            # Adoptată sau retrasă pentru prima dată (și văzută numai la o rulare anterioară din aceeași zi).
            final = sorted(new_seen.get(celex, set()) - old_seen.get(celex, set()))
            if p is None:
                if [t for t in o["targets"] if t in watched_now]:
                    out.append(_change("proposal_gone", url, proposal=celex, targets=o["targets"],
                                       **({"final": final} if final else {})))
                    reported.add(celex)
                continue
            if o is None:
                if targets := [t for t in p["targets"] if t in asked]:
                    out.append(_change("proposal_new", url, proposal=celex, procedures=p["procedures"],
                                       date=p["date"], targets=targets, title=new["titles"].get(celex),
                                       **({"final": final} if final else {})))
                    reported.add(celex)
                continue
            if final:
                out.append(_change("proposal_status", url, proposal=celex, before=o["procedures"],
                                   after=p["procedures"], targets=p["targets"], final=final))
                reported.add(celex)
            elif o["procedures"] != p["procedures"]:
                out.append(_change("proposal_reference", url, proposal=celex, before=o["procedures"],
                                   after=p["procedures"], targets=p["targets"]))
            if added := [t for t in p["targets"] if t not in o["targets"] and t in asked]:
                out.append(_change("proposal_targets", url, proposal=celex, targets=added))
            if removed := [t for t in o["targets"] if t not in p["targets"] and t in watched_now]:
                out.append(_change("proposal_targets_gone", url, proposal=celex, targets=removed))
        for celex, by in sorted((new.get("final_earlier") or {}).items()):
            fresh = new_seen.get(celex, set()) - old_seen.get(celex, set())
            by = {f: [t for t in targets if celex in olds or t in asked] for f, targets in by.items() if f in fresh}
            if celex not in reported and (final := sorted(f for f, t in by.items() if t)):
                targets = sorted({t for f in final for t in by[f]})
                out.append(_change("proposal_seen_earlier", eurlex(celex), proposal=celex, targets=targets, final=final))
    return out


# --- Raportul -------------------------------------------------------------------------------------

def _procedures(procs: dict[str, list[str]]) -> str:
    """{"2025/0059/COD": ["adopted"], "2018/0329/COD": ["withdrawn"]} -> "2018/0329/COD withdrawn, 2025/0059/COD adopted"."""
    if not procs:
        return "fără procedură sau situație în Cellar"
    return ", ".join(f"{ref or 'procedură fără referință'} {'+'.join(f) or 'fără situație'}" for ref, f in sorted(procs.items()))


def _earlier(c: dict, procedures: dict[str, list[str]]) -> str:
    """Situațiile finale noi pe care Cellar nu le mai arată acum (văzute la o rulare anterioară din aceeași zi)."""
    hidden = [f for f in c.get("final", []) if not any(f in flags for flags in procedures.values())]
    return f" (situație văzută azi la o rulare anterioară: {', '.join(hidden)})" if hidden else ""


def line(c: dict) -> str:
    """O schimbare, ca un rând al raportului rulării."""
    ro = "  <-- ROMÂNIA" if c.get("country") == "RO" else ""
    where = f"{c['act']} {c['country']}" if c.get("act") and c.get("country") else (c.get("act") or c.get("country") or "")
    when = f" ({c['date']})" if c.get("date") else ""
    match c["kind"]:
        case "register_down":
            return (f"registrul Comisiei nu a răspuns la această rulare: procedurile, stadiile și numerele lor sunt cele "
                    f"preluate la {c['date']}")
        case "tracked_added" | "tracked_removed":
            verb = "acum urmărit" if c["kind"] == "tracked_added" else "nu mai este urmărit"
            reason = f", {c['reason']}" if c.get("reason") else ""
            cases = f"; proceduri deschise: {', '.join(c['open_cases'])}" if c.get("open_cases") else ""
            flag = "  <-- ROMÂNIA" if any(x.startswith("RO ") for x in c.get("open_cases", [])) else ""
            return f"{c['act']}: {verb} ({c['act_kind']}{reason}){cases}{flag}"
        case "act_kind":
            return f"{c['act']}: acum {c['after']} (era {c['before']})"
        case "tracked_reason":
            return f"{c['act']}: motivul urmăririi: {c['after']} (era {c['before']})"
        case "deadline":
            return f"{c['act']}: termen principal {c.get('before')} -> {c.get('after')}"
        case "deadlines":
            what = "date de transpunere" if c["act_kind"] == "directive" else "termene din Cellar"
            return f"{c['act']}: {what} {c['before']} -> {c['after']}"
        case "stage":
            return f"{where}: stadiu {c.get('before')} -> {c.get('after')}{ro}"
        case "case_new":
            label = f", {c['label']}" if c.get("label") else ""
            return f"{where}: procedură nouă {c['case']} ({c.get('case_kind')}){label}{when}{ro}"
        case "case_listed":
            return f"{where}: {c['case']} acum încadrată la {c['act']} ({c['after']}){ro}"
        case "case_unlisted":
            return f"{where}: {c['case']} nu mai este încadrată la {c['act']} (era {c['before']}){ro}"
        case "decision":
            return f"{where}: {c['case']} {c['label']}{when}{ro}"
        case "decision_gone":
            return f"{where}: {c['case']} decizie care nu mai este în registru: {c['label']}{when}{ro}"
        case "court_case":
            return f"{where}: {c['case']} numărul cauzei de la Curte {c.get('before')} -> {c.get('after')}{when}{ro}"
        case "case_closed":
            return f"{where}: {c['case']} închisă (era {c['before']}){ro}"
        case "case_reopened":
            return f"{where}: {c['case']} redeschisă ({c['after']}){ro}"
        case "case_kind":
            return f"{where}: {c['case']} tip {c['before']} -> {c['after']}{ro}"
        case "case_gone":
            return f"{where}: {c['case']} nu mai este în răspunsul registrului{ro}"
        case "court_ruling":
            return f"{where}: {c['case']} decizia Curții {c['ruling']} este în Cellar{ro}"
        case "court_ruling_gone":
            return f"{where}: {c['case']} decizia Curții {c['ruling']} nu se mai găsește în Cellar{ro}"
        case "national_act_new":
            flag = "" if c["notified"] else "; EUR-Lex NU listează nicio măsură notificată în acest număr al MO"
            return f"{where}: act nou în Monitorul Oficial care spune că transpune directiva: {c['title'][:150]} (MO nr. {c['journal']}){flag}{ro}"
        case "national_act_gone":
            return f"{where}: Portalul legislativ nu mai dă actul care spunea că transpune directiva: {c['title'][:150]} (MO nr. {c['journal']}){ro}"
        case "national_act_notified":
            state = "listează acum" if c["notified"] else "nu mai listează"
            return f"{where}: EUR-Lex {state} o măsură notificată în același număr al MO ca actul {c['title'][:150]} (MO nr. {c['journal']}){ro}"
        case "measures_added" | "measures_removed":
            verb = "noi" if c["kind"] == "measures_added" else "eliminate"
            return f"{where}: măsuri notificate {verb}: {c['count']}{ro}"
        case "link_new":
            title = f": {c['title'][:120]}" if c.get("title") else ""
            return f"{c['act']}: {cellar.LINK_RELATIONS[c['relation']]} {c['by']}{when}{title}"
        case "link_gone":
            return f"{c['act']}: Cellar nu mai leagă {c['by']} ({cellar.LINK_RELATIONS[c['relation']]})"
        case "proposal_new":
            title = f": {c['title'][:120]}" if c.get("title") else ""
            return (f"propunerea {c['proposal']}{when} de modificare, acte vizate: {', '.join(c['targets'])} "
                    f"({_procedures(c['procedures'])}{_earlier(c, c['procedures'])}){title}")
        case "proposal_reference":
            return (f"propunerea {c['proposal']}: Cellar îi arată altfel procedura, fără o situație finală nouă: "
                    f"{_procedures(c['before'])} -> {_procedures(c['after'])}; acte vizate: {', '.join(c['targets'])}")
        case "proposal_status":
            return (f"propunerea {c['proposal']}: {_procedures(c['before'])} -> {_procedures(c['after'])}{_earlier(c, c['after'])}; "
                    f"acte vizate: {', '.join(c['targets'])}")
        case "proposal_targets":
            return f"propunerea {c['proposal']} vizează acum și: {', '.join(c['targets'])}"
        case "proposal_targets_gone":
            return f"propunerea {c['proposal']} nu mai este legată de: {', '.join(c['targets'])}"
        case "proposal_seen_earlier":
            return (f"propunerea {c['proposal']}: {', '.join(c['final'])}, situație văzută azi la o rulare anterioară; "
                    f"acte urmărite pe care le viza azi: {', '.join(c['targets'])}")
        case "proposal_gone":
            return (f"propunerea {c['proposal']} nu mai este legată de niciun act urmărit ({', '.join(c['targets'])})"
                    f"{_earlier(c, {})}")
    raise ValueError(f"fel de schimbare necunoscut: {c['kind']!r}")


# Grupele pe care proprietarul le-a cerut primele: actele ulterioare și propunerile sunt mai rare și
# ușor de pierdut printre proceduri.
GROUPS = [
    ("Registrul Comisiei", {"register_down"}),
    ("Acte ulterioare în Cellar", {"link_new", "link_gone"}),
    ("Propuneri de modificare a unui act urmărit", {"proposal_new", "proposal_status", "proposal_reference", "proposal_targets",
                                                    "proposal_targets_gone", "proposal_gone", "proposal_seen_earlier"}),
    ("Termene și acte urmărite", {"deadline", "deadlines", "tracked_added", "tracked_removed", "act_kind", "tracked_reason"}),
    ("Comisia și Curtea", {"stage", "case_new", "case_listed", "case_unlisted", "decision", "decision_gone", "court_case", "case_closed",
                           "case_reopened", "case_kind", "case_gone", "court_ruling", "court_ruling_gone"}),
    ("Măsuri notificate", {"measures_added", "measures_removed"}),
    ("Acte românești care spun că transpun o directivă (Portalul legislativ)",
     {"national_act_new", "national_act_gone", "national_act_notified"}),
]
if len(set().union(*(k for _, k in GROUPS))) != sum(len(k) for _, k in GROUPS):  # nu assert: python -O l-ar sări
    raise AssertionError("un tip de schimbare apare în mai multe grupuri")


def _groups(found: list[dict]):
    for title, kinds in GROUPS:
        group = sorted((c for c in found if c["kind"] in kinds),
                       key=lambda c: (c.get("country") != "RO", c.get("act") or c.get("proposal") or "", c.get("case") or ""))
        if group:
            yield title, group


def report(found: list[dict], new: dict, since: str) -> list[str]:
    """Secțiunea din raportul rulării: pe grupe, cu România prima în fiecare grupă."""
    lines = [f"schimbări de la rularea anterioară ({since}): {len(found)}"]
    if new.get("carried"):
        lines.append(f"  părți nepreluate la această rulare, păstrate din ultimul instantaneu: {', '.join(new['carried'])}")
    for title, group in _groups(found):
        lines.append(f"  {title}: {len(group)}")
        lines += [f"    {line(c)}" for c in group]
    if new.get("proposals") is not None:
        pending = [c for c, p in new["proposals"].items() if cellar.is_pending(p)]
        lines.append(f"  propuneri de modificare a unui act urmărit, marcate în Cellar ca fiind în curs: {len(pending)}")
    return lines


def step_summary(found: list[dict], since: str, path: str | None = None) -> None:
    """Aceeași listă, ca Markdown, în rezumatul jobului GitHub (GITHUB_STEP_SUMMARY), fiecare schimbare
    cu legătura ei, cel mult SUMMARY_LINES pe grupă."""
    path = path or os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    out = ["## Schimbări de la rularea anterioară", "", f"Baza comparației: {since}; schimbări: {len(found)}.", ""]
    for title, group in _groups(found):
        out += [f"### {title} ({len(group)})", ""]
        for c in group[:SUMMARY_LINES]:
            text = line(c).replace("|", "\\|").replace("[", "\\[").replace("]", "\\]")
            url = c["url"].replace("(", "%28").replace(")", "%29")  # rectificări: CELEX:32022L2464R(09)
            out.append(f"- [{text}]({url})")
        if len(group) > SUMMARY_LINES:
            out.append(f"- restul, în fișierul schimbărilor zilei (data/processed/changes/): {len(group) - SUMMARY_LINES}.")
        out.append("")
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


# --- Alerta ---------------------------------------------------------------------------------------

# Ce merită o alertă (un issue GitHub, deschis de workflow-ul zilnic din ALERT): tot ce privește
# România; pentru orice stat, o procedură nouă, o schimbare de stadiu sau o decizie a Curții; un act
# ulterior care schimbă un act urmărit (nu rectificările, despre care Cellar nu spune în ce limbă sunt,
# nici derogările prin acte de punere în aplicare sau interpretările Comisiei, câteva pe săptămână); o
# propunere nouă, dispărută sau adoptată ori retrasă pentru prima dată; un termen principal sau datele de transpunere
# ale unei directive care se schimbă; un act care intră în listă sau iese din ea. Restul rămâne în
# fișierul zilei și în rezumatul jobului.
ALERT = "alert.md"
ALERT_ANY_STATE = {"case_new", "stage", "court_ruling"}
ALERT_RELATIONS = {"amends", "repeals", "implicitly_repeals", "does_replacement_of", "suspends",
                   "partially_suspends", "extends_validity_of", "extends_application", "does_deletion_of"}
ALERT_KINDS = {"register_down", "proposal_new", "proposal_status", "proposal_gone", "proposal_seen_earlier", "deadline", "tracked_added", "tracked_removed"}
ALERT_MAX = 60000  # limita GitHub pentru corpul unui issue este de 65.536 de caractere


def alerting(c: dict) -> bool:
    if c.get("country") == "RO" or any(x.startswith("RO ") for x in c.get("open_cases", [])):
        return True
    if c["kind"] in ALERT_ANY_STATE or c["kind"] in ALERT_KINDS:
        return True
    if c["kind"] == "link_new":
        return c["relation"] in ALERT_RELATIONS
    return c["kind"] == "deadlines" and c.get("act_kind") == "directive"


def _safe(text: str) -> str:
    """Text din Cellar sau din registru, făcut inert într-un issue: fără mențiuni, fără trimiteri la
    issue-uri, fără legături (marcaj sau adresă simplă) sau marcaj de tabel proprii."""
    text = " ".join(text.split())  # un singur rând: un salt de rând ar încheia elementul listei și legătura din jurul lui
    for ch in "\\[]|<>*_`#":
        text = text.replace(ch, "\\" + ch)
    # Nicio mențiune, trimitere la un issue sau entitate (&#64; este @) și nicio adresă simplă sau www.
    # pe care GitHub ar face-o legătură.
    for s, t in (("@", "@\u200b"), ("#", "#\u200b"), ("&", "&\u200b"), ("://", ":/\u200b/"), ("www.", "www\u200b.")):
        text = text.replace(s, t)
    return text


# Singurele legături dintr-o alertă: paginile pe care le construiește acest modul (EUR-Lex, OEIL,
# registrul Comisiei), fără niciun caracter care ar putea încheia legătura Markdown. Orice altceva se
# arată fără legătură.
ALERT_URL = re.compile(r"https://(eur-lex\.europa\.eu|oeil\.europarl\.europa\.eu|ec\.europa\.eu)/[A-Za-z0-9/?=&%:.,_~+-]*"
                       r"|https://legislatie\.just\.ro/Public/DetaliiDocument/\d+")


def _alert_url(url: str | None) -> str | None:
    url = (url or "").replace("(", "%28").replace(")", "%29")
    return url if ALERT_URL.fullmatch(url) else None


def alert(found: list[dict], since: str, day: str) -> str | None:
    """Corpul issue-ului pentru schimbările zilei care merită o alertă, cu România prima în fiecare grupă;
    None când nu există niciuna."""
    items = [c for c in found if alerting(c)]
    if not items:
        return None
    out = [f"Schimbări în datele oficiale la {day} care merită o alertă: {len(items)}, din {len(found)} în total (baza "
           f"comparației: {_safe(since)}; toate sunt în rezumatul jobului rulării și în data/processed/changes/{day}.json "
           "pe ramura data).", ""]
    for title, group in _groups(items):
        out += [f"### {title} ({len(group)})", ""]
        for c in group:
            url = _alert_url(c.get("url"))
            out.append(f"- [{_safe(line(c))}]({url})" if url else f"- {_safe(line(c))}")
        out.append("")
    body = "\n".join(out)
    if len(body) > ALERT_MAX:
        body = body[:ALERT_MAX].rsplit("\n", 1)[0] + "\n\n(tăiat aici: restul este în fișierul zilei)\n"
    return body
