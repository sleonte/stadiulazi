"""Ultimul răspuns al registrului Comisiei, pentru o rulare în care registrul nu răspunde (cererea proprietarului din
2026-12-25: „când registrul nu răspunde, publicăm datele noi din Cellar și păstrăm procedurile din ultima rulare
reușită, cu data lor afișată”).

La 2026-12-25 două rulări s-au oprit fiindcă registrul nu mai răspundea, iar site-ul a rămas și fără datele noi din
Cellar. De atunci, când o cerere către registru eșuează definitiv (themis.RegisterDown), run.fetch_raw reia preluarea
fără nicio cerere către registru: toate răspunsurile lui (verificarea săptămânală, procedurile pe act, ale României,
numărul celor deschise pe stat) vin dintr-o singură arhivă brută anterioară, deci din aceeași zi, și sunt puse în arhiva
rulării împreună cu MARK, care spune din ce zi sunt. O rulare --offline (publica.yml) citește deci aceleași date și
aceeași zi. Paginile, exporturile și raportul rulării arată acea zi, niciodată ziua rulării.

Sursa este cea mai nouă arhivă cu toate răspunsurile registrului, din două foldere:
    data/raw-anterior/<zi>/   arhiva ultimei rulări salvate, adusă de jobul `anterior` din daily.yml (runner-ul pornește
                              fără arhive întregi; un folder separat, ca o arhivă a aceleiași zile să nu se amestece
                              cu cea pe care o scrie rularea)
    data/raw/<zi>/            arhivele rulărilor locale
Arhiva unei rulări fără registru poate fi și ea sursă: ziua este cea din MARK, deci la mai multe rulări la rând rămâne
cea a ultimei preluări reale. Peste MAX_DAYS, fără nicio arhivă sau cu una mai veche decât procedurile pe care le
arată deja paginile, rularea se oprește, ca înainte.
"""

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import themis

MARK = "themis_previous"  # _registry/themis_previous.json: numai în arhiva unei rulări fără registru
# _registry/themis_carried.json: răspunsurile arhivate pe care o rulare fără registru nu le-a pus la niciun act al ei. Un
# act pe care Cellar îl pierde o zi și-ar pierde altfel procedurile din toate rulările fără registru de după ea.
CARRIED = "themis_carried"
CARRIED_SCAN = "themis_carried_scan"  # la fel, verificarea săptămânală întreagă: themis_open_scan are numai actele din listele zilei
MAX_DAYS = 14  # vechimea maximă, în zile, a procedurilor cu care se mai publică o ediție
REGISTRY = "_registry"
_FILES = ("themis_open_scan", "themis_regulations", "themis_delegated", "themis_state")


@dataclass
class Previous:
    """Răspunsurile registrului din arhiva din care se construiește o rulare fără registru."""

    retrieved: date  # ziua în care registrul a dat aceste răspunsuri
    error: str  # de ce nu a răspuns azi
    scan: dict
    state: dict
    answers: dict[str, dict]  # {celex: {"themis_ro": ..., "themis_en": ...}}, directive, regulamente, delegate
    kept_scan: dict[str, list] = field(default_factory=dict)  # themis_kept_scan
    kept_asked: dict[str, str] = field(default_factory=dict)  # {celex: ziua}, regulamentele întrebate prin el

    def open_scan(self, celexes: list[str]) -> dict:
        """Verificarea săptămânală, numai cu actele din listele Cellar de azi (ca run._open_case_scan)."""
        wanted = set(celexes)
        out = {k: v for k, v in self.scan.items() if k != "fallback"}
        out["asked"] = sorted(c for c in self.scan["asked"] if c in wanted)
        for key in ("cases", "asked_on"):
            if key in self.scan:
                out[key] = {c: v for c, v in self.scan[key].items() if c in wanted}
        return out

    def kept(self, celexes: list[str]) -> tuple[dict[str, list], dict[str, str]]:
        """(themis_kept_scan, ziua întrebării) pentru regulamentele pierdute azi de Cellar: din răspunsul propriu al
        arhivei sau din verificarea ei săptămânală. Unul despre care registrul nu a fost întrebat nu are nicio zi."""
        scan: dict[str, list] = {}
        asked: dict[str, str] = {}
        for c in celexes:
            if c in self.kept_asked:
                asked[c], cases = self.kept_asked[c], self.kept_scan.get(c)
            elif c in set(self.scan["asked"]):
                asked[c] = self.scan.get("asked_on", {}).get(c, self.scan["scanned"])
                cases = self.scan["cases"].get(c)
            else:
                continue
            if cases:
                scan[c] = cases
        return scan, asked

    def mark(self, day: date, kept_asked: dict[str, str], listed: list[str]) -> dict:
        """`listed`: actele despre care ar fi întrebat verificarea săptămânală de azi; `unasked` sunt cele intrate în
        listele Cellar după ea, despre care registrul nu a fost întrebat niciodată."""
        return {"unasked": sorted(set(listed) - set(self.scan["asked"]) - set(self.answers) - set(kept_asked)), "retrieved": self.retrieved.isoformat(), "on": day.isoformat(), "error": self.error, "kept_asked": kept_asked}


def _json(path: Path) -> dict:
    return json.loads(path.read_text())


def _retrieved(folder: Path) -> date:
    """Ziua în care registrul a dat răspunsurile dintr-o arhivă: cea din MARK, altfel ziua arhivei."""
    mark = folder / REGISTRY / f"{MARK}.json"
    return date.fromisoformat(_json(mark)["retrieved"] if mark.exists() else folder.name)


def _is_day(name: str) -> bool:
    try:
        return date.fromisoformat(name).isoformat() == name
    except ValueError:
        return False


def _folders(raw: Path) -> list[Path]:
    """Arhivele cu toate răspunsurile registrului, cele cu răspunsurile cele mai noi întâi."""
    found = []
    for root in (raw.parent / "raw-anterior", raw):
        for folder in (sorted(root.iterdir()) if root.exists() else []):
            if _is_day(folder.name) and all((folder / REGISTRY / f"{name}.json").exists() for name in _FILES):
                try:
                    found.append((_retrieved(folder), folder.name, folder))
                except (OSError, ValueError, KeyError, TypeError) as e:
                    print(f"{folder}: arhiva registrului nu se poate citi ({type(e).__name__}: {e}); se sare")
    return [folder for _, _, folder in sorted(found, key=lambda x: x[:2], reverse=True)]


def shown_day(processed: Path) -> date | None:
    """Cea mai nouă zi a procedurilor arătate acum de paginile directivelor (rapoartele de dinainte de 2026-12-25 au
    numai `retrieved`)."""
    days = []
    for path in processed.glob("3*.json"):
        report = _json(path)
        days.append(date.fromisoformat(report.get("register_retrieved") or report["retrieved"]))
    return max(days, default=None)


def load(raw: Path, processed: Path, day: date, error: Exception, scan_rule: str, scan_max_days: int) -> Previous:
    """Răspunsurile din cea mai nouă arhivă. Ridică themis.RegisterDown, cu motivul, când nu se pot folosi."""
    def stop(why: str) -> themis.RegisterDown:
        return themis.RegisterDown(f"registrul Comisiei nu răspunde ({error}), iar {why}")

    folders = _folders(raw)
    if not folders:
        raise stop("nicio arhivă brută nu are răspunsurile lui anterioare") from error
    folder = folders[0]
    retrieved = _retrieved(folder)
    if not 0 <= (age := (day - retrieved).days) <= MAX_DAYS:
        raise stop(f"ultimele lui răspunsuri arhivate sunt din {retrieved} (vechime în zile: {age}; cel mult "
                   f"{MAX_DAYS})") from error
    if (shown := shown_day(processed)) and retrieved < shown:
        raise stop(f"ultimele lui răspunsuri arhivate ({retrieved}) sunt mai vechi decât procedurile de pe paginile "
                   f"de acum ({shown})") from error
    bulk = {name: _json(folder / REGISTRY / f"{name}.json") for name in _FILES}
    carried_scan = folder / REGISTRY / f"{CARRIED_SCAN}.json"
    scan = _json(carried_scan) if carried_scan.exists() else bulk["themis_open_scan"]
    if scan.get("rule") != scan_rule or (day - date.fromisoformat(scan["scanned"])).days > scan_max_days:
        raise stop(f"verificarea săptămânală arhivată (din {scan.get('scanned')}) e prea veche sau făcută după altă "
                   "regulă") from error
    carried = folder / REGISTRY / f"{CARRIED}.json"
    answers = (_json(carried) if carried.exists() else {}) | bulk["themis_delegated"] | bulk["themis_regulations"]
    for act in folder.iterdir():
        if act.is_dir() and act.name != REGISTRY:
            answers[act.name] = {lang: _json(act / f"{lang}.json") for lang in ("themis_ro", "themis_en")}
    kept_file, mark = folder / REGISTRY / "themis_kept_scan.json", folder / REGISTRY / f"{MARK}.json"
    kept_scan = _json(kept_file) if kept_file.exists() else {}
    if mark.exists():
        kept_asked = _json(mark).get("kept_asked", {})
    else:  # o rulare cu registrul: toate regulamentele pierdute atunci de Cellar au fost întrebate în acea zi
        kept_path = folder / REGISTRY / "cellar_kept.json"
        kept = _json(kept_path) if kept_path.exists() and kept_file.exists() else {}
        kept_asked = {c: retrieved.isoformat() for c in kept if c[5] != "L"}
    return Previous(retrieved, str(error), with_kept(scan, kept_scan, kept_asked), bulk["themis_state"], answers, kept_scan, kept_asked)


def with_kept(scan: dict, kept_scan: dict[str, list], kept_asked: dict[str, str]) -> dict:
    """Verificarea săptămânală, cu răspunsurile despre regulamentele pierdute de Cellar (themis_kept_scan), întrebate
    separat, fiecare cu ziua lui (`kept_asked`): ele nu sunt în listele Cellar din acea zi. La revenirea unuia,
    verificarea refolosită știe astfel că registrul a fost întrebat despre el și ce a răspuns; altfel, cu registrul
    căzut sau numai cu verificarea săptămânală eșuată, regulamentul ar trece drept neîntrebat, iar pagina i s-ar
    șterge."""
    if not kept_asked:
        return scan
    out = scan | {
        "asked": sorted({*scan["asked"], *kept_asked}),
        "asked_on": scan.get("asked_on", {}) | kept_asked,
        "cases": {c: v for c, v in scan["cases"].items() if c not in kept_asked}
                 | {c: kept_scan[c] for c in kept_asked if kept_scan.get(c)},
    }
    if "fallback" in scan:
        out["fallback"] = scan["fallback"] | {"unasked": [c for c in scan["fallback"].get("unasked", []) if c not in kept_asked]}
    return out


def marked(bulk: dict) -> dict | None:
    """MARK din arhiva rulării; None pentru o rulare cu registrul."""
    return bulk.get(MARK)


def register_day(bulk: dict, day: date) -> date:
    """Ziua în care au fost preluate din registru procedurile acestei rulări."""
    mark = marked(bulk)
    return date.fromisoformat(mark["retrieved"]) if mark else day


def lagging(bulk: dict, day: date) -> bool:
    """Procedurile rulării sunt dintr-o zi anterioară (la o a doua rulare din zi, pot fi cele preluate în aceeași zi)."""
    return register_day(bulk, day) < day
