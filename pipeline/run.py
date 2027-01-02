"""Rularea zilnică: preluare -> arhivare brută -> citire/validare -> situație -> JSON prelucrat -> site.

    uv run python -m pipeline.run              # preia datele curente, apoi construiește
    uv run python -m pipeline.run --offline    # reconstruiește din cele mai noi date brute arhivate
    uv run python -m pipeline.run --offline --no-images   # la fel, fără imaginile de distribuit (PNG)

Structura datelor brute pentru fiecare zi de rulare:
    data/raw/<zi>/_registry/cellar_*.json    răspunsurile Cellar în bloc pentru toate directivele urmărite
    data/raw/<zi>/<celex>/themis_{ro,en}.json  procedurile Comisiei privind încălcarea dreptului UE, pe directivă
    data/raw/<zi>/_registry/themis_state.json  toate procedurile împotriva României și numărul de proceduri
                                                deschise al fiecărui stat
"""

import argparse
import json
import os
import re
import shutil
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import httpx
import yaml

from . import build, cellar, changes, content, court, images, legislatie, mae, registru_anterior, serie, texts, themis
from .countries import EU27
from .models import (Case, CaseTitle, DelegatedAct, Directive, DirectiveReport, LabelledDate, Measure, Milestone, PageLink, UndatedReference, RegulationDeadline,
                     Regulation, RegulationReport, Source, StateCase, StateRecord, Summary, TranspositionDate)
from .status import all_statuses, regulation_statuses, text_url as status_text_url

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
CONTENT = ROOT / "content"
CHANGES = PROCESSED / "changes"  # instantaneele și schimbările fiecărei zile (pipeline/changes.py)

# Permite Oficiului pentru Publicații și Comisiei să identifice proiectul; niciodată o adresă de e-mail personală.
PROJECT_URL = "https://stadiulazi.ro/metodologie/"  # pagina care spune ce face proiectul și de unde ia datele
USER_AGENT = f"stadiulazi/0.1 (+{PROJECT_URL})"
REGISTRY = "_registry"
TEXTS = RAW / "texts"  # textul românesc al fiecărui act urmărit și al actelor de modificare citate, preluat o singură dată (texts.py)
COURT_TEXTS = RAW / "court_texts"  # textul românesc al deciziilor Curții în cauzele României (court.py)
COURT_TEXT_STATES = {"Romania"}  # ale cui decizii ale Curții se citează; ale oricărui stat primesc data și legătura spre rezultat
THEMIS_WORKERS = 4  # politicos: API-ul nu este documentat și îl folosesc și alții
MIN_SHARE_OF_PREVIOUS = 0.9  # oprește rularea dacă lista de directive scade cu peste 10% de la o rulare la alta
# Câte directive cu dată de transpunere sau cu o procedură deschisă la verificarea săptămânală anterioară pot lipsi,
# împreună, din lista tuturor directivelor (check_directive_list); peste atât, lista pare incompletă și rularea se
# oprește. Același prag ca MAX_WITHOUT_METADATA.
MAX_MISSING_FROM_LIST = 3
SCAN_MAX_AGE_DAYS = 7  # verificarea săptămânală (themis.scan_open_cases) se reface săptămânal; între timp se refolosește
SCAN_FALLBACK_MAX_DAYS = 28  # când verificarea săptămânală nu se poate face, se refolosește una mai veche, cel mult de această vechime
SCAN_RULE = "open-case-any-type"  # verificările săptămânale după regula din 2026-10-06 (numai necomunicare) nu se refolosesc
REG_TEXTS_PER_RUN = 100  # texte de regulamente preluate la o rulare (fiecare o singură dată; primele rulări recuperează)
MIN_REGULATIONS_SHARE = 0.9  # oprește rularea dacă lista de regulamente scade cu peste 10% de la o rulare la alta
EMPTY = {"results": {"bindings": []}}
# Marcajul că raportul schimbărilor s-a încheiat la această rulare: instantaneul ei este scris și toți pașii
# raportului (fișierul zilei, rezumatul jobului, alert.md) au reușit. daily.yml îl trece în commit-ul stării
# („Raportul schimbărilor: scris”), iar scripts/completa_zilei.py numai cu el socotește ziua încheiată.
REPORT_MARK = "raport-scris"
STATE = "RO"  # statul ale cărui proceduri, oricare le-ar fi temeiul juridic, sunt toate pe pagina lor (proceduri/; de la 2026-11-21)

# Durata fiecărei faze a preluării (A4): tipărită în jurnalul rulării pe măsură ce se încheie și, la sfârșit, ca
# tabel în rezumatul jobului GitHub. O fază oprită de o excepție apare și ea, marcată, la fel ca una în care o
# eroare a fost tratată și rularea a continuat. Fiecare interogare globală Cellar este măsurată singură (`phase`);
# blocurile mai mari primesc numele la început (`step`) și se încheie la începutul fazei următoare.
STOPPED = "oprită de o eroare"
HANDLED = "eroare tratată; rularea a continuat"
PHASES: list[tuple[str, float, str]] = []  # (faza, secunde, nota: "", STOPPED sau HANDLED)
_OPEN: list = []  # faza începută cu step și neîncheiată încă: [nume, început, notă]
_PHASE_NOTE = [""]  # nota fazei măsurate acum cu phase (handled o pune)
_PHASE_END = [0.0]  # momentul (time.monotonic) în care s-a încheiat ultima fază


def format_duration(seconds: float) -> str:
    """„4,8 s” sub un minut, „2 min 05 s” de la un minut în sus."""
    if round(seconds, 1) < 60:
        return f"{seconds:.1f} s".replace(".", ",")
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest:02d} s"


def _shown(seconds: float, note: str) -> str:
    return format_duration(seconds) + (f" ({note})" if note else "")


def _record(name: str, seconds: float, note: str) -> None:
    PHASES.append((name, seconds, note))
    _PHASE_END[0] = time.monotonic()
    print(f"durata: {name}: {_shown(seconds, note)}")


def start_phases() -> None:
    PHASES.clear()
    _OPEN.clear()
    _PHASE_NOTE[0] = ""
    _PHASE_END[0] = time.monotonic()


def _close(note: str = "") -> None:
    if _OPEN:
        name, start, marked = _OPEN
        _OPEN.clear()
        _record(name, time.monotonic() - start, note or marked)


def step(name: str) -> None:
    """Începe o fază mare; ea se încheie la începutul fazei următoare sau la end_phases."""
    _close()
    _PHASE_NOTE[0] = ""
    _OPEN[:] = [name, time.monotonic(), ""]


def handled() -> None:
    """Marchează faza în curs (a lui step sau a lui phase): o eroare a fost tratată, iar rularea continuă."""
    if _OPEN:
        _OPEN[2] = HANDLED
    _PHASE_NOTE[0] = HANDLED


@contextmanager
def phase(name: str):
    """Măsoară o singură fază (o interogare globală Cellar)."""
    _close()
    _PHASE_NOTE[0] = ""
    start = time.monotonic()
    try:
        yield
    except BaseException:
        _record(name, time.monotonic() - start, STOPPED)
        raise
    _record(name, time.monotonic() - start, _PHASE_NOTE[0])


def end_phases(failed: bool) -> None:
    """Încheie faza în curs. La o eroare apărută între faze, înregistrează și timpul de până la ea, cu
    numele fazei de dinainte; nu de două ori pentru o fază care s-a înregistrat deja ca oprită."""
    if _OPEN:
        _close(STOPPED if failed else "")
    elif failed and (not PHASES or PHASES[-1][2] != STOPPED):
        name = f"după „{PHASES[-1][0]}”" if PHASES else "de la început"
        _record(f"{name}, până la eroare", time.monotonic() - _PHASE_END[0], STOPPED)


def phase_summary(phases: list[tuple[str, float, str]], path: str | None = None) -> None:
    """Duratele fazelor, ca tabel Markdown, în rezumatul jobului GitHub (GITHUB_STEP_SUMMARY). Numai pentru
    întreținere: o eroare la scriere se tipărește și nu oprește rularea."""
    path = path or os.environ.get("GITHUB_STEP_SUMMARY")
    if not path or not phases:
        return
    out = ["## Durata fazelor preluării", "", "| Faza | Durata |", "|---|---|"]
    out += [f"| {name} | {_shown(s, note)} |" for name, s, note in phases]
    out += ["", f"Total: {format_duration(sum(s for _, s, _ in phases))}.", ""]
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
    except OSError as e:
        print(f"durata fazelor nu a fost scrisă în rezumatul jobului ({type(e).__name__}: {e})")


def fetch_raw(day: date) -> tuple[dict[str, dict], dict[str, dict[str, dict]]]:
    """Preia și arhivează tot ce îi trebuie unei rulări. Întoarce (răspunsurile Cellar în bloc, Themis pe CELEX).

    Când registrul Comisiei nu răspunde (themis.RegisterDown: o eroare de conexiune sau HTTP și după reîncercări),
    preluarea se reia de la început fără nicio cerere către el, cu toate răspunsurile lui dintr-o singură arhivă
    anterioară (pipeline/registru_anterior.py). De la început, ca procedurile să fie toate din aceeași zi, chiar dacă
    registrul a căzut la jumătatea rulării. Un răspuns neașteptat al registrului (ValueError) oprește rularea."""
    start_phases()
    themis.start()
    try:
        return _fetch(day)
    except themis.RegisterDown as error:
        _close(STOPPED)
        if unexpected := themis.invalid():  # a și răspuns, dar altfel decât știm să citim
            raise unexpected from error
        previous = registru_anterior.load(RAW, PROCESSED, day, error, SCAN_RULE, SCAN_FALLBACK_MAX_DAYS)
        print(f"REGISTRUL COMISIEI NU RĂSPUNDE ({error}): preluarea se reia fără el, cu procedurile preluate la "
              f"{previous.retrieved}")
        return _fetch(day, previous)


def _fetch(day: date, previous: registru_anterior.Previous | None = None) -> tuple[dict[str, dict], dict[str, dict[str, dict]]]:
    """Preluarea propriu-zisă. `previous`: răspunsurile anterioare ale registrului, când el nu răspunde azi; atunci
    nu i se face nicio cerere."""
    with httpx.Client(headers={"User-Agent": USER_AGENT}) as client:
        with phase("Cellar: lista directivelor cu date de transpunere (registry_query)"):
            registry = cellar.run_query(client, cellar.registry_query())
        noted = cellar.in_window(registry, day)
        with phase("Cellar: notele datelor de transpunere"):
            date_notes = cellar.run_chunked(client, cellar.bulk_date_notes_query, noted)
        notes = _notes_by_celex(date_notes)
        by_deadline = set(cellar.tracked(cellar.parse_registry(registry, day), notes, day))
        # Toate celelalte directive, cu sau fără dată de transpunere în Cellar (de la 2026-11-21, o directivă
        # pentru care Cellar nu înregistrează nicio dată este și ea urmărită printr-o procedură deschisă, fără termen).
        with phase("Cellar: toate directivele (directives_query)"):
            everything = cellar.celexes(cellar.run_query(client, cellar.directives_query()))
        everything = check_directive_list(registry, everything, _previous_scan())
        to_scan = directives_to_scan(registry, everything, by_deadline)
        # Și toate regulamentele delegate: apar pe pagina directivei pe care se întemeiază (2026-11-15).
        with phase("Cellar: regulamentele delegate (delegated_query)"):
            delegated = cellar.run_query(client, cellar.delegated_query())
        # Și toate regulamentele în vigoare (2026-11-15): urmărite pe pagina lor cât timp au o procedură deschisă.
        with phase("Cellar: regulamentele în vigoare (regulations_in_force_query)"):
            in_force = cellar.run_query(client, cellar.regulations_in_force_query())
        to_scan += sorted(set(cellar.parse_delegated(delegated)) | set(cellar.celexes(in_force)))
        start, end = cellar.window(day)
        with phase("Cellar: termenele regulamentelor (regulation_deadlines_query)"):
            reg_deadlines = cellar.run_query(client, cellar.regulation_deadlines_query(start, end))
        with phase("Cellar: regulamentele cu măsuri (regulations_with_measures_query)"):
            reg_measures = cellar.run_query(client, cellar.regulations_with_measures_query())
        with phase("Themis: verificarea săptămânală"):
            open_scan = previous.open_scan(to_scan) if previous else _open_case_scan(client, to_scan, day)
            if "fallback" in open_scan:  # verificarea a eșuat azi; s-a refolosit una mai veche
                handled()
                if unexpected := themis.invalid():  # pe alt fir: registrul a și răspuns, altfel decât știm să citim
                    raise unexpected
                if not themis.responds(client):  # nu numai verificarea: registrul întreg
                    raise themis.RegisterDown(open_scan["fallback"]["error"])
        step("Cellar: directivele urmărite (note, metadate, titluri, măsuri)")
        bulk = {
            "cellar_registry": registry,
            "cellar_date_notes": date_notes,
            "cellar_delegated": delegated,
            "cellar_regulations_in_force": in_force,
            "cellar_regulation_deadlines": reg_deadlines,
            "cellar_regulations_measures": reg_measures,
            "themis_open_scan": open_scan,
        }
        # Actele cu pagină la rularea anterioară care nu mai sunt urmărite azi: metadatele lor, ca să se vadă dacă au
        # ieșit cu adevărat din listă sau numai Cellar nu le mai întoarce azi (kept_in_listing). Cele pierdute de
        # Cellar rămân în listă (select, select_regulations), prin termenul de pe pagina lor.
        dropped = dropped_today(bulk, day)
        bulk["cellar_dropped"] = {"asked": dropped, "meta": cellar.run_chunked(
            client, cellar.bulk_regulation_query, dropped) if dropped else EMPTY}
        bulk["cellar_kept"] = kept_in_listing(bulk, day)
        bulk["cellar_delegated_kept"] = kept_delegated(bulk)
        # Verificarea săptămânală refolosită întreabă numai despre actele din listele Cellar de azi: un regulament
        # pierdut de Cellar și-ar pierde procedurile deschise. Registrul este întrebat despre el la fiecare rulare.
        kept_regs = [c for c in bulk["cellar_kept"] if c[5] != "L"]
        with phase("Themis: regulamentele pierdute de Cellar (themis_kept_scan)"):
            if previous:
                bulk["themis_kept_scan"], kept_asked = previous.kept(kept_regs)
                bulk[registru_anterior.MARK] = previous.mark(day, kept_asked, to_scan)
            else:
                bulk["themis_kept_scan"] = themis.scan_open_cases(client, kept_regs) if kept_regs else {}
                kept_asked = {c: day.isoformat() for c in kept_regs}
        # Și în verificarea săptămânală arhivată, ca rularea de la revenirea regulamentului să știe răspunsul.
        bulk["themis_open_scan"] = registru_anterior.with_kept(bulk["themis_open_scan"], bulk["themis_kept_scan"], kept_asked)
        celexes = list(select(bulk, day))
        # Directivele urmărite printr-o procedură deschisă pot avea termenul cu mult înaintea perioadei urmărite:
        # și notele datelor lor.
        older = [c for c in celexes if c not in set(noted)]
        if older:
            extra = cellar.run_chunked(client, cellar.bulk_date_notes_query, older)
            date_notes["results"]["bindings"] += extra["results"]["bindings"]
        # O directivă fără dată de transpunere în Cellar: datele ei "deadline", dintre care una poate fi
        # termenul de transpunere (2002/49 art. 14 alin. (1)); make_directive o verifică după text.
        undated = [c for c in celexes if c not in cellar.all_dates(registry)]
        bulk["cellar_deadline_notes"] = cellar.run_chunked(
            client, lambda cs: cellar.bulk_date_notes_query(cs, prop="resource_legal_date_deadline"), undated
        ) if undated else EMPTY
        bulk |= {
            "cellar_directives": cellar.run_chunked(client, cellar.bulk_directive_query, celexes),
            "cellar_titles": cellar.run_chunked(client, cellar.bulk_title_query, celexes),
            "cellar_measures": cellar.run_chunked(client, cellar.bulk_measures_query, celexes),
        }
        with phase("Cellar: denumirile domeniilor (area_labels_query)"):
            bulk["cellar_areas"] = cellar.run_query(client, cellar.area_labels_query())
        step("Cellar: titlurile în engleză ale directivelor urmărite")
        titled = set(cellar.split_by_celex(bulk["cellar_titles"]))
        untitled = [c for c in celexes if c not in titled]
        bulk["cellar_titles_en"] = cellar.run_chunked(
            client, lambda cs: cellar.bulk_title_query(cs, "ENG"), untitled
        ) if untitled else EMPTY
        step("regulamentele delegate arătate (titluri Cellar, Themis)")

        def cases(celex: str) -> tuple[str, dict]:
            if previous:
                return celex, previous.answers.get(celex)
            raw = {"themis_ro": themis.fetch(client, celex, "RO"), "themis_en": themis.fetch(client, celex, "EN")}
            themis.checked(themis.check_cases, raw["themis_ro"], raw["themis_en"], celex)
            return celex, raw

        # Regulamentele delegate de arătat: cele întemeiate pe o directivă urmărită și cele cu o procedură deschisă.
        acts = delegated_listing(bulk)
        with_case = delegated_with_open_case(bulk)
        shown = sorted({c for c, a in acts.items() if set(a["directives"]) & set(celexes)} | set(with_case))
        bulk["cellar_delegated_titles"] = cellar.run_chunked(client, cellar.bulk_title_query, shown) if shown else EMPTY
        titled = set(cellar.split_by_celex(bulk["cellar_delegated_titles"]))
        untitled = [c for c in shown if c not in titled]
        bulk["cellar_delegated_titles_en"] = cellar.run_chunked(
            client, lambda cs: cellar.bulk_title_query(cs, "ENG"), untitled
        ) if untitled else EMPTY
        with ThreadPoolExecutor(THEMIS_WORKERS) as pool:
            bulk["themis_delegated"] = answered(pool.map(cases, with_case))
        step("regulamentele cu pagina lor (Cellar, Themis)")

        # Regulamentele cu pagina lor: metadate, titluri, notele termenelor pentru toate; măsurile și toate
        # procedurile numai pentru cele cu o procedură deschisă sau cu măsuri notificate (pentru celelalte:
        # răspunsul verificării săptămânale).
        regs = select_regulations(bulk, day)
        reg_list = sorted(regs)
        detailed = [c for c in reg_list if {"open_case", "measures"} & set(regs[c])]
        bulk["reg_meta"] = cellar.run_chunked(client, cellar.bulk_regulation_query, reg_list) if reg_list else EMPTY
        # Ce regulamente își iau datele de pe pagina anterioară (după paginile de acum): o rulare --offline fără
        # pagina lor locală le lasă afară, în loc să le construiască din metadatele parțiale.
        bulk["reg_reused"] = regulations_without_cellar_metadata(bulk, day)
        bulk["reg_titles"] = cellar.run_chunked(client, cellar.bulk_title_query, reg_list) if reg_list else EMPTY
        titled = set(cellar.split_by_celex(bulk["reg_titles"]))
        untitled = [c for c in reg_list if c not in titled]
        bulk["reg_titles_en"] = cellar.run_chunked(
            client, lambda cs: cellar.bulk_title_query(cs, "ENG"), untitled) if untitled else EMPTY
        bulk["reg_deadline_notes"] = cellar.run_chunked(client, cellar.bulk_deadline_notes_query, reg_list) if reg_list else EMPTY
        bulk["reg_measures"] = cellar.run_chunked(client, cellar.bulk_measures_query, detailed) if detailed else EMPTY
        # Fără registru: toate răspunsurile arhivate, și ale unui regulament care azi nu mai e în lista celor cu măsuri,
        # ca procedurile lui să nu dispară.
        with ThreadPoolExecutor(THEMIS_WORKERS) as pool:
            bulk["themis_regulations"] = answered(pool.map(cases, reg_list if previous else detailed))
        step("Cellar: monitorizarea (acte legate, propuneri)")
        # Monitorizarea (pipeline/changes.py): actele ulterioare pe care Cellar le leagă de fiecare act urmărit,
        # propunerile de modificare a unuia dintre ele și titlurile actelor recente și ale propunerilor în curs
        # dintre acestea. Doar pentru întreținere: un eșec aici se tipărește și nu oprește rularea (se păstrează
        # monitorizarea din ultimul instantaneu).
        watched = sorted(set(celexes) | set(reg_list))
        try:
            links = cellar.run_chunked(client, cellar.bulk_links_query, watched)
            proposals = cellar.run_chunked(client, cellar.bulk_proposals_query, watched)
            bulk["cellar_watch_titles"], bulk["cellar_watch_titles_en"] = _watch_titles(client, links, proposals, day)
            bulk["cellar_links"], bulk["cellar_proposals"] = links, proposals
            bulk["cellar_watch_relations"] = {"relations": sorted(cellar.LINK_RELATIONS)}  # ce s-a întrebat
        except Exception as e:  # noqa: BLE001 - doar pentru întreținere: nu oprește niciodată rularea
            print(f"monitorizarea Cellar nu a fost preluată ({type(e).__name__}: {e}); se păstrează cea din ultimul instantaneu")
            handled()
        step("Cellar: textele actelor")
        if slimmed := texts.slim(TEXTS):
            print(f"texte arhivate din care s-au eliminat imaginile din text: {len(slimmed)} ({', '.join(slimmed)})")
        # Textele lor, pentru fraza care stabilește fiecare termen: preluate o singură dată, cel mult
        # REG_TEXTS_PER_RUN la o rulare (circa 900 de regulamente la 2026-11-15), întâi cele cu o procedură
        # sau cu măsuri, apoi cele mai noi.
        order = detailed + sorted((c for c in reg_list if c not in set(detailed)), reverse=True)
        todo = texts.due(TEXTS, order, day)[:REG_TEXTS_PER_RUN]
        if todo:
            print(f"texte de regulamente arhivate pentru prima dată: {len(texts.fetch_missing(client, TEXTS, todo, day))}")

        # Plus actele de modificare din care content/directives.yaml citează o dată mutată.
        entries = yaml.safe_load((CONTENT / "directives.yaml").read_text())
        amending = {q["celex"] for e in entries for q in (e.get("quotes") or {}).values() if "celex" in q}
        new_texts = texts.fetch_missing(client, TEXTS, [*celexes, *sorted(amending - set(celexes))], day)
        if new_texts:
            print(f"texte de directive arhivate pentru prima dată: {len(new_texts)}")
        step("Themis: procedurile pe act și pe stat")

        with ThreadPoolExecutor(THEMIS_WORKERS) as pool:
            # (Fără registru: aceleași răspunsuri, din arhiva anterioară.)
            # Toate procedurile împotriva României, oricare ar fi actul la care sunt încadrate, și procedurile
            # deschise ale fiecărui stat, înaintea procedurilor pe act: din ele se scrie ce a văzut rularea în
            # registru (registry_counts), cu care scripts/registru_schimbat.py compară registrul de mai târziu. O
            # decizie intrată în registru în timpul rulării schimbă atunci registrul față de ce s-a scris, deci o
            # verificare a dispecerului reface ziua, chiar dacă rularea a văzut-o numai la o parte dintre acte.
            if previous:
                bulk["themis_state"] = previous.state
            else:
                state = {"code": STATE, "themis_ro": themis.fetch_state(client, STATE, "RO"),
                         "themis_en": themis.fetch_state(client, STATE, "EN")}
                themis.checked(themis.check_state_response, state["themis_ro"], state["themis_en"], STATE)
                themis.checked(themis.parse_cases, state["themis_ro"], state["themis_en"])
                counts = pool.map(lambda c: (c.code, themis.checked(themis.count_open, client, c.code)["open"]), EU27)
                bulk["themis_state"] = state | {"open_by_state": dict(counts)}
            per_celex = answered(pool.map(cases, celexes))
        step("Curtea: deciziile (Cellar)")

        # Deciziile Curții în procedurile cu sesizarea Curții: metadatele pentru toate statele, textul pentru
        # COURT_TEXT_STATES.
        refs = {
            (d["normalCuriaReference"], rec["memberState"])
            for data in [*per_celex.values(), *bulk["themis_regulations"].values()] for rec in data["themis_en"]["records"]
            for d in rec["decisions"] if d.get("normalCuriaReference")
        }
        wanted = sorted({c for ref, _ in refs for c in court.candidates(ref)})
        bulk["cellar_court"] = cellar.run_chunked(client, court.query, wanted) if wanted else EMPTY
        found = court.parse(bulk["cellar_court"])
        quoted = sorted({c for ref, state in refs if state in COURT_TEXT_STATES if (c := court.decision_for(ref, found))})
        new_rulings = court.fetch_missing(client, COURT_TEXTS, quoted)
        if new_rulings:
            print(f"decizii ale Curții arhivate pentru prima dată: {len(new_rulings)}")
        step("Portalul legislativ")

        # Actele din Monitorul Oficial care spun că transpun o directivă urmărită (decizia proprietarului din
        # 2026-11-30): Portalul legislativ. Nu oprește niciodată rularea; ce nu se poate întreba azi își
        # păstrează rezultatul din arhiva anterioară.
        asked_ro = select(bulk, day)
        try:
            # Pe GitHub (LEGISLATIE=remote), portalul refuză conexiunea: îl întreabă proprietarul, din România
            # (scripts/legislatie_local.sh), iar aici se păstrează rezultatele lui anterioare.
            if os.environ.get("LEGISLATIE") == "remote":
                bulk["legislatie_ro"] = legislatie.carry(asked_ro, day, _previous_legislatie())
            else:
                bulk["legislatie_ro"] = legislatie.fetch(client, asked_ro, day, _previous_legislatie())
                if bulk["legislatie_ro"]["failed"]:  # fetch nu ridică: eșecurile lui sunt în `failed`
                    handled()
        except Exception:  # noqa: BLE001 - fetch nu ridică; aceasta e numai plasa de siguranță
            print("Portalul legislativ: preluarea a eșuat; actele lui lipsesc din această rulare:")
            traceback.print_exc(file=sys.stdout)
            handled()

    step("arhivarea datelor brute")
    if previous:  # răspunsurile de care rularea de azi nu are nevoie, pentru următoarea (un act pierdut azi de Cellar)
        used = {*bulk["themis_regulations"], *bulk["themis_delegated"], *per_celex}
        bulk[registru_anterior.CARRIED] = {c: a for c, a in previous.answers.items() if c not in used}
        bulk[registru_anterior.CARRIED_SCAN] = previous.scan
    archive(day, bulk, per_celex)
    end_phases(failed=False)
    return bulk, per_celex


def archive(day: date, bulk: dict[str, dict], per_celex: dict[str, dict]) -> None:
    folder = RAW / day.isoformat()
    mark = folder / REGISTRY / f"{registru_anterior.MARK}.json"
    if mark.exists():
        # O rulare anterioară din aceeași zi, fără registru: răspunsurile copiate de ea sunt dintr-o zi mai veche. Cele
        # ale actelor care nu mai sunt în rularea de acum ar trece altfel drept ale zilei.
        for old in folder.iterdir():
            if old.is_dir() and old.name != REGISTRY and old.name not in per_celex:
                shutil.rmtree(old)
        mark.unlink()
        for name in (registru_anterior.CARRIED, registru_anterior.CARRIED_SCAN):
            (folder / REGISTRY / f"{name}.json").unlink(missing_ok=True)
    _write(folder / REGISTRY, bulk)
    for celex, data in per_celex.items():
        _write(folder / celex, data)


def answered(answers) -> dict[str, dict]:
    """{celex: răspunsurile registrului}, fără actele pentru care arhiva anterioară nu are niciunul (o rulare fără
    registru; per_directive_raw, regulation_reports și delegated_acts spun ce se întâmplă cu ele)."""
    return {celex: data for celex, data in answers if data is not None}


def _previous_legislatie() -> dict | None:
    """Cea mai nouă arhivă a Portalului legislativ (legislatie.py), oricât de veche."""
    days = sorted(p for p in RAW.iterdir() if (p / REGISTRY / "legislatie_ro.json").exists()) if RAW.exists() else []
    for day_dir in reversed(days):  # o arhivă care nu se poate citi se sare: se folosește cea dinaintea ei
        try:
            archive = json.loads((day_dir / REGISTRY / "legislatie_ro.json").read_text())
        except (OSError, ValueError) as e:
            print(f"{day_dir.name}: arhiva Portalului legislativ nu se poate citi ({type(e).__name__}); se sare")
            continue
        if isinstance(archive, dict):
            return archive
    return None


def _watch_titles(client: httpx.Client, links: dict, proposals: dict, day: date) -> tuple[dict, dict]:
    """Titlurile actelor legate datate în ultimele changes.RECENT_DAYS zile și ale propunerilor marcate
    în curs: cele pe care raportul rulării le poate numi ca noi. În română, altfel în engleză (cele mai noi
    propuneri nu sunt încă traduse: 11 dintre cele în curs la 2026-11-21); rectificările de obicei nu au
    niciunul."""
    recent = {x["act"] for x in cellar.parse_links(links)
              if x["date"] and (day - date.fromisoformat(x["date"])).days <= changes.RECENT_DAYS}
    pending = {c for c, p in cellar.parse_proposals(proposals).items() if cellar.is_pending(p)}
    wanted = sorted(recent | pending)
    ro = cellar.run_chunked(client, cellar.bulk_title_query, wanted) if wanted else EMPTY
    titled = set(cellar.split_by_celex(ro))
    untitled = [c for c in wanted if c not in titled]
    en = cellar.run_chunked(client, lambda cs: cellar.bulk_title_query(cs, "ENG"), untitled) if untitled else EMPTY
    return ro, en


def watch(bulk: dict) -> tuple[list[dict] | None, dict | None, dict[str, str], list[str] | None]:
    """(relațiile, propunerile, titlurile, felurile de relație despre care s-a întrebat) din arhiva rulării;
    None pentru o arhivă făcută înaintea monitorizării (2026-11-21). Despre o arhivă care nu își înregistrează
    felurile de relație (primele arhive ale monitorizării, din 2026-11-21) se consideră că a întrebat despre
    felurile de relație pe care le arată relațiile ei."""
    if "cellar_links" not in bulk:
        print("monitorizarea Cellar lipsește din această arhivă (făcută înaintea monitorizării, sau monitorizarea nu a fost "
              "preluată): actele ulterioare și propunerile nu se compară")
        return None, None, {}, None
    titles: dict[str, str] = {}
    for key, mark in (("cellar_watch_titles", ""), ("cellar_watch_titles_en", "[EN] ")):
        for row in bulk.get(key, EMPTY)["results"]["bindings"]:
            titles.setdefault(row["celex"]["value"], mark + " ".join(row["title"]["value"].split()))
    links = cellar.parse_links(bulk["cellar_links"])
    recorded = bulk.get("cellar_watch_relations")
    asked = recorded["relations"] if recorded is not None else sorted({x["relation"] for x in links})
    return links, cellar.parse_proposals(bulk["cellar_proposals"]), titles, asked


def _previous_scan() -> dict:
    """Cea mai nouă verificare săptămânală arhivată (themis_open_scan.json), sau {} dacă nu există niciuna."""
    days = sorted(p for p in RAW.iterdir() if (p / REGISTRY / "themis_open_scan.json").exists()) if RAW.exists() else []
    return json.loads((days[-1] / REGISTRY / "themis_open_scan.json").read_text()) if days else {}


def check_directive_list(registry: dict, everything: list[str], previous_scan: dict) -> list[str]:
    """Oprește rularea dacă lista tuturor directivelor (cellar.directives_query) pare incompletă, fără o stare
    nouă: (1) cel mult MAX_MISSING_FROM_LIST directive pot lipsi din listă, numărate împreună: cele din interogarea
    datelor de transpunere (cellar.registry_query, care nu depinde de tipul de resursă) și cele care aveau o
    procedură deschisă la ultima verificare săptămânală arhivată, dacă a fost făcută după regula de acum
    (SCAN_RULE); (2) lista primită, înainte de completare, nu poate fi mai mică decât MIN_SHARE_OF_PREVIOUS din
    directivele despre care a întrebat ultima verificare săptămânală arhivată (o margine de jos: verificarea nu
    întreabă despre cele urmărite după termen). Fără o verificare arhivată, numai prima parte a lui (1) se aplică.
    Lipsa altor directive nu oprește rularea: cele întrebate atunci care lipsesc acum din listă se tipăresc în jurnal.

    Întoarce lista completată cu directivele lipsă de la (1), tipărite și ele în jurnal. Lista hotărăște numai
    despre ce directive întreabă verificarea săptămânală; cele urmărite după termen vin din interogarea datelor de
    transpunere (select). La 2026-12-24, lipsa lui 32026L2824 din listă a oprit două rulări. Completarea schimbă
    ceva pentru două feluri de directive (despre celelalte cu o dată reală verificarea întreabă oricum, dacă nu sunt
    urmărite după termen: directives_to_scan):
    - cele care au exclusiv date fictive, precum 1001-01-01;
    - cele care lipsesc din amândouă interogările, dar aveau o procedură deschisă (de obicei directive fără dată de
      transpunere; procedurile Regatului Unit nu contează). Lipsa din listă le-ar scoate din verificarea săptămânală
      (_open_case_scan păstrează numai actele despre care se întreabă azi), deci și de pe site. Adăugate, rămân în
      verificare cât timp aceasta le găsește o procedură deschisă; de pe site ies mai devreme, când registrul,
      întrebat zilnic, nu mai arată niciuna (per_directive_raw). Una care lipsea deja din verificarea arhivată nu
      este recuperată. Dacă lipsesc și metadatele lor: drop_without_cellar_metadata."""
    listed = set(everything)
    dated = set(cellar.celexes(registry)) - listed
    cases = previous_scan.get("cases", {}) if previous_scan.get("rule") == SCAN_RULE else {}
    with_case = {c for c, found in cases.items()
                 if re.fullmatch(cellar.DIRECTIVE_CELEX, c) and themis.has_open_case(found)} - listed - dated
    missing = sorted(dated | with_case)
    if len(missing) > MAX_MISSING_FROM_LIST:
        shown = ", ".join(missing[:20]) + (" …" if len(missing) > 20 else "")
        raise ValueError(f"directive cu date de transpunere sau cu o procedură deschisă la verificarea săptămânală "
                         f"anterioară care lipsesc din lista tuturor directivelor din Cellar: "
                         f"{len(missing)} ({shown}); probabil interogarea pe tipul de resursă le ratează sau răspunsul "
                         f"Cellar este incomplet")
    asked = {c for c in previous_scan.get("asked", []) if re.fullmatch(cellar.DIRECTIVE_CELEX, c)}
    if len(listed) < len(asked) * MIN_SHARE_OF_PREVIOUS:
        raise ValueError(f"directive în lista din Cellar: {len(listed)}; verificarea săptămânală anterioară a întrebat despre "
                         f"{len(asked)}; datele Cellar par incomplete")
    if gone := sorted(asked - listed - set(missing)):
        shown = ", ".join(gone[:20]) + (" …" if len(gone) > 20 else "")
        print(f"directive întrebate de verificarea săptămânală anterioară care lipsesc din lista din Cellar: {len(gone)} ({shown})")
    for kind, added in (("cu date de transpunere", dated),
                        ("fără date de transpunere în răspunsul de azi, dar cu o procedură deschisă la verificarea "
                         "săptămânală anterioară,", with_case)):
        if added:
            print(f"directive {kind} care lipsesc din lista tuturor directivelor din Cellar, adăugate în ea: "
                  f"{len(added)} ({', '.join(sorted(added))})")
    return sorted(listed | set(missing))


def directives_to_scan(registry: dict, everything: list[str], by_deadline: set[str]) -> list[str]:
    """Directivele despre care verificarea săptămânală întreabă registrul: toate directivele din Cellar, cu
    sau fără dată de transpunere (`everything`, cellar.directives_query; de la 2026-11-21), și oricare
    apare în interogarea listei de directive din Cellar, în afară de cele urmărite deja după termen
    (despre ele registrul este întrebat zilnic)."""
    return sorted((set(cellar.all_dates(registry)) | set(everything)) - by_deadline)


def _write(folder: Path, files: dict[str, dict]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (folder / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))


def _read(folder: Path) -> dict[str, dict]:
    return {p.stem: json.loads(p.read_text()) for p in folder.glob("*.json")}


def load_latest_raw() -> tuple[dict[str, dict], dict[str, dict[str, dict]], date]:
    days = sorted(p for p in RAW.iterdir() if (p / REGISTRY).is_dir()) if RAW.exists() else []
    if not days:
        sys.exit("nu există date arhivate în folderul _registry; întâi o rulare fără --offline")
    folder = days[-1]
    bulk = _read(folder / REGISTRY)
    per_celex = {p.name: _read(p) for p in folder.iterdir() if p.is_dir() and p.name != REGISTRY}
    return bulk, per_celex, date.fromisoformat(folder.name)


def _notes_by_celex(raw: dict) -> dict[str, dict]:
    return {c: cellar.parse_date_notes(r) for c, r in cellar.split_by_celex(raw).items()}


def _open_case_scan(client: httpx.Client, celexes: list[str], day: date) -> dict:
    """Verificarea săptămânală: {"scanned": dată, "rule": SCAN_RULE, "asked": [celex], "cases":
    {celex: [procedura deschisă, pe scurt]}}, cu numai actele care au o procedură deschisă sub "cases".
    O verificare săptămânală mai nouă de SCAN_MAX_AGE_DAYS se refolosește, iar registrul este întrebat numai
    despre actele despre care ea nu a întrebat.

    Când verificarea săptămânală eșuează cu o eroare de conexiune sau HTTP (registrul nu a mai răspuns la 7
    și 8 noiembrie 2026 și a întors HTTP 500 la 9 noiembrie), se refolosește ultima verificare săptămânală
    arhivată, dacă a fost făcută după aceeași regulă și are cel mult SCAN_FALLBACK_MAX_DAYS zile; raportul
    rulării o spune, iar pagina Directive îi arată data. Actele despre care ea nu a întrebat rămân
    neurmărite sau neverificate până când o verificare săptămânală reușește. Celelalte erori (un răspuns neașteptat) opresc în
    continuare rularea, la fel ca o întrerupere care oprește și cererile pe act de după verificarea
    săptămânală.

    Verificarea săptămânală întreabă și despre toate regulamentele în vigoare și toate regulamentele delegate
    (2026-11-15). Când se refolosește o verificare săptămânală încă nouă, actele despre care se întreabă
    pentru prima dată poartă acea zi sub "asked_on"; despre celelalte s-a întrebat la "scanned"."""
    previous = _previous_scan()
    fresh = (
        previous.get("rule") == SCAN_RULE
        and (day - date.fromisoformat(previous["scanned"])).days < SCAN_MAX_AGE_DAYS
    )
    wanted = set(celexes)
    asked = [c for c in previous["asked"] if c in wanted] if fresh else []
    cases = {c: v for c, v in previous["cases"].items() if c in wanted} if fresh else {}
    missing = [c for c in celexes if c not in set(asked)]
    if missing:
        print(f"verificarea săptămânală: acte despre care este întrebat registrul: {len(missing)} (directive neurmărite după "
              "termen, regulamente în vigoare, regulamente delegate)")
    try:
        cases |= themis.scan_open_cases(client, missing)
    except httpx.HTTPError as error:
        age = (day - date.fromisoformat(previous["scanned"])).days if previous.get("rule") == SCAN_RULE else None
        if age is None or age > SCAN_FALLBACK_MAX_DAYS:
            raise
        never = [c for c in missing if c not in set(previous["asked"])]
        print(
            f"verificarea săptămânală A EȘUAT ({type(error).__name__}: {error}); se refolosește verificarea din "
            f"{previous['scanned']} (vechime în zile: {age}; acte neverificate azi: {len(missing)}); "
            f"acte despre care verificarea refolosită nu a întrebat niciodată și care rămân neurmărite sau neverificate: {len(never)}"
        )
        return {
            "scanned": previous["scanned"],
            "rule": SCAN_RULE,
            "asked": sorted(c for c in previous["asked"] if c in wanted),
            "cases": {c: v for c, v in previous["cases"].items() if c in wanted},
            "asked_on": {c: d for c, d in previous.get("asked_on", {}).items() if c in wanted},
            "fallback": {"on": day.isoformat(), "error": f"{type(error).__name__}: {error}", "unasked": never},
        }
    # Când se refolosește o verificare săptămânală încă nouă, actele despre care s-a întrebat numai azi poartă
    # data de azi (`asked_on`); despre celelalte s-a întrebat la `scanned`.
    asked_on = {c: d for c, d in previous.get("asked_on", {}).items() if c in wanted} if fresh else {}
    if fresh:
        asked_on |= {c: day.isoformat() for c in missing}
    return {
        "scanned": previous["scanned"] if fresh else day.isoformat(),
        "rule": SCAN_RULE,
        "asked": sorted([*asked, *missing]),
        "cases": cases,
        **({"asked_on": asked_on} if asked_on else {}),
    }


def select(bulk: dict[str, dict], day: date) -> dict[str, str]:
    """{celex: de ce este urmărită}. "deadline": un termen de adoptare a legilor în perioada urmărită.
    "open_case": orice altă directivă, din orice an, cu o procedură deschisă de orice tip în orice stat
    (deciziile proprietarului din 2026-10-06 și din 2026-10-07)."""
    notes = _notes_by_celex(bulk.get("cellar_date_notes", EMPTY))
    out = {c: "deadline" for c in cellar.tracked(cellar.parse_registry(bulk["cellar_registry"], day), notes, day)}
    scan = bulk.get("themis_open_scan", {})
    for celex, cases in scan.get("cases", {}).items():
        if celex[5] != "L":  # un regulament (în vigoare sau delegat): îl alege select_regulations, pentru pagina lui
            continue
        if scan.get("rule") != SCAN_RULE:  # arhivele de dinainte de 2026-10-07 listează și procedurile închise
            cases = [c for c in cases if c.get("open")]
        if celex not in out and themis.has_open_case(cases):
            out[celex] = "open_case"
    # Și cele pe care Cellar le-a pierdut azi (kept_in_listing), prin termenul de pe pagina lor anterioară.
    for celex, reason in bulk.get("cellar_kept", {}).items():
        if celex[5] == "L" and out.get(celex, "open_case") == "open_case":
            out[celex] = reason
    return out


REASONS = ("open_case", "measures", "deadline")  # ordinea motivelor din select_regulations


def select_regulations(bulk: dict[str, dict], day: date) -> dict[str, list[str]]:
    """{celex: de ce este urmărit} pentru regulamente (decizia proprietarului din 2026-11-15): "open_case"
    (verificarea săptămânală a găsit o procedură deschisă, în afara Regatului Unit), "measures" (măsuri
    naționale notificate în Cellar), "deadline" (în vigoare, cu un termen Cellar în perioada urmărită)."""
    out: dict[str, list[str]] = {}
    scan = bulk.get("themis_open_scan", {})
    if scan.get("rule") == SCAN_RULE:
        for celex, cases in scan.get("cases", {}).items():
            if celex[5] == "R" and themis.has_open_case(cases):
                out.setdefault(celex, []).append("open_case")
    for celex in cellar.celexes(bulk.get("cellar_regulations_measures", EMPTY)):
        out.setdefault(celex, []).append("measures")
    start, end = cellar.window(day)
    for row in bulk.get("cellar_regulation_deadlines", EMPTY)["results"]["bindings"]:
        celex, d = row["celex"]["value"], date.fromisoformat(row["d"]["value"])
        if start <= d <= end and "deadline" not in out.get(celex, []):
            out.setdefault(celex, []).append("deadline")
    kept_scan = bulk.get("themis_kept_scan")
    for celex, reasons in bulk.get("cellar_kept", {}).items():  # pierdute azi de Cellar (kept_in_listing)
        if celex[5] != "L":
            before = out.get(celex, [])
            if kept_scan is not None:  # registrul, întrebat azi despre el (themis_kept_scan), are ultimul cuvânt
                before = [r for r in before if r != "open_case"]
                before += ["open_case"] if themis.has_open_case(kept_scan.get(celex, [])) else []
            out[celex] = [r for r in REASONS if r in {*before, *reasons}]  # în ordinea obișnuită: intră în amprenta paginii
    return out


# "Regulamentul de Punere în Aplicare (UE) 2019/1780", "Regulamentul (CEE, Euratom) nr. 1553/89",
# "Regulamentul (EURATOM) 2021/100": numărul oficial așa cum îl scrie titlul (verificat la 2026-11-15 pe
# cele 880 urmărite; numai 31962R0031, cu titlul în engleză, nu are niciunul).
OFFICIAL_REG = re.compile(
    r"^Regulamentul(?: delegat| de punere în aplicare)? (?:\((?:UE|CE|CEE|CECA|Euratom)(?:, (?:UE|CE|CEE|CECA|Euratom))*\) )?(?:nr\. )?(\d+/\d+)",
    re.IGNORECASE,
)


_UNAVAILABLE: dict[Path, dict[str, date]] = {}


def unavailable_texts() -> dict[str, date]:
    """texts.unavailable, citit o dată la fiecare rulare (circa 780 de regulamente nu au încă text)."""
    if TEXTS not in _UNAVAILABLE:
        _UNAVAILABLE[TEXTS] = texts.unavailable(TEXTS)
    return _UNAVAILABLE[TEXTS]


_TOO_LARGE: dict[Path, dict[str, date]] = {}


def too_large_texts() -> dict[str, date]:
    """texts.too_large, citit o dată la fiecare rulare."""
    if TEXTS not in _TOO_LARGE:
        _TOO_LARGE[TEXTS] = texts.too_large(TEXTS)
    return _TOO_LARGE[TEXTS]


def report_unparsed(celex: str, notes: dict) -> None:
    """Un cuvânt dintr-o notă a datei din EUR-Lex pe care citirea notelor nu îl poate încadra este listat în
    raportul rulării, niciodată aruncat fără urmă (niciunul la 2026-11-15)."""
    for d, note in sorted(notes.items()):
        if note["unparsed"]:
            print(f"{celex}: nota datei {d} are cuvinte care nu se citesc ca trimitere: {note['unparsed']}")


# Un titlu în engleză (Cellar nu are unul românesc): "Regulation No 31 (EEC), 11 (EAEC)" (31962R0031), păstrat
# în engleză, fiindcă pagina marchează titlul ca fiind în engleză.
OFFICIAL_REG_EN = re.compile(r"\bRegulation No (\d+) \((?:EEC|EAEC|ECSC)\)(?:, \d+ \((?:EEC|EAEC|ECSC)\))?")


def make_regulation(celex: str, reasons: list[str], raw: dict[str, dict], day: date) -> Regulation:
    meta = cellar.parse_regulation(raw["meta"])
    title, english = cellar.parse_title(raw["title"], raw.get("title_en"))
    year, num = celex[1:5], celex[6:].lstrip("0")
    flat = " ".join(title.split())
    m = OFFICIAL_REG.match(flat)
    en = OFFICIAL_REG_EN.search(flat) if english and not m else None
    # Numărul așa cum îl scrie titlul ("2027/97" înainte de 1999); din CELEX numai când titlul nu are unul.
    number = m.group(1) if m else en.group(0).removeprefix("Regulation No ") if en else f"{year}/{num}" if int(year) >= 2015 else f"{num}/{year}"
    record = Source(label=f"EUR-Lex, informații despre document {celex}",
                    url=f"https://eur-lex.europa.eu/legal-content/RO/ALL/?uri=CELEX:{celex}", retrieved=day)
    notes = cellar.parse_date_notes(raw["deadline_notes"])
    report_unparsed(celex, notes)
    root = texts.load(TEXTS, celex)
    # Textul este sursă numai când este arhivat (citit din arhivă la această rulare).
    text_source = Source(label=f"EUR-Lex, textul regulamentului {celex}", url=status_text_url(celex), retrieved=day)
    deadlines = []
    for d in meta["deadlines"]:
        note = notes.get(d, {"at_latest": False, "at_earliest": False, "articles": [], "recitals": [], "amended_by": [],
                             "latest_refs": [], "earliest_refs": []})
        found = next((q for a in note["articles"] if (q := texts.quote(root, a, d))), None)
        quote, where = found if found else (None, None)
        deadlines.append(RegulationDeadline(
            date=d, at_latest=note["at_latest"], at_earliest=note["at_earliest"], articles=note["articles"],
            recitals=note["recitals"], amended_by=note["amended_by"], latest_refs=note["latest_refs"],
            earliest_refs=note["earliest_refs"], quote=quote, quote_from=where,
            quote_article=where if where not in note["articles"] else None,
            sources=[record, text_source] if quote else [record],
        ))
    return Regulation(
        celex=celex, number=number, official_ro=m.group(0) if m else en.group(0) if en else f"Regulamentul {number}",
        title_ro=title, title_in_english=english,
        short_name_ro=cellar.short_name_en(title) if english else cellar.short_name(title),
        kind=meta["kind"], eli=meta.get("eli"), adopted=meta.get("signed") or meta.get("adopted"),
        published_oj=meta.get("published_oj"), in_force=meta.get("in_force"), valid_until=meta["valid_until"],
        in_force_flag=meta.get("in_force_flag"), areas=cellar.parse_areas(raw["meta"]),
        tracked=reasons, deadlines=deadlines, sources=[record, text_source] if root is not None else [record],
        text_unavailable=None if root is not None else unavailable_texts().get(celex),
        text_too_large=None if root is not None else too_large_texts().get(celex),
    )


def regulation_reports(bulk: dict[str, dict], day: date, rulings: dict,
                       summaries: dict[str, Summary] | None = None,
                       previous: dict[str, Regulation] | None = None, skip: set[str] = frozenset(),
                       old_measures: dict[str, tuple[list[Measure], date]] | None = None) -> list[RegulationReport]:
    """Toate regulamentele urmărite, cu situațiile lor și rezumatul lor automat (content/regulation_summaries.yaml).
    Procedurile vin din registru numai pentru cele cu o procedură deschisă sau cu măsuri; pentru celelalte
    pagina dă răspunsul verificării săptămânale și o legătură spre registru. `previous`: regulamentele pentru care
    Cellar nu întoarce azi metadatele (regulations_without_cellar_metadata), cu datele de pe pagina lor anterioară;
    `skip`: cele fără metadate și fără pagină anterioară, care lipsesc din rulare; `old_measures`: măsurile celor
    despre care Cellar nu întoarce azi nimic (unlinked_today), de pe pagina anterioară, cu ziua lor."""
    regs = select_regulations(bulk, day)
    previous = previous or {}
    if summaries:
        report_untracked(summaries, regs, "content/regulation_summaries.yaml")
    split = {k: cellar.split_by_celex(bulk.get(k, EMPTY)) for k in ("reg_meta", "reg_titles", "reg_titles_en", "reg_deadline_notes", "reg_measures")}
    themis_raw = bulk.get("themis_regulations", {})
    scan = bulk.get("themis_open_scan", {})
    asked = set(scan.get("asked", [])) if scan.get("rule") == SCAN_RULE else set()
    asked_on = scan.get("asked_on", {})
    # Regulamentele pierdute de Cellar despre care registrul a fost întrebat azi (themis_kept_scan), cu sau fără rezultat.
    # Fără registru: cele despre care fusese întrebat, cu ziua de atunci.
    register = registru_anterior.register_day(bulk, day)
    mark = registru_anterior.marked(bulk)
    if mark:
        kept_asked = {c: date.fromisoformat(d) for c, d in mark["kept_asked"].items()}
    else:
        kept_asked = {c: day for c in bulk.get("cellar_kept", {}) if c[5] != "L"} if "themis_kept_scan" in bulk else {}
    # Intrate în listele Cellar după ultima întrebare a registrului, fără ca el să fi răspuns azi: la toată rularea sau
    # numai la verificarea săptămânală.
    unasked = set(mark["unasked"] if mark else scan.get("fallback", {}).get("unasked", []))
    out = []
    for celex, reasons in sorted(regs.items()):
        if celex in skip:
            continue
        if celex not in split["reg_meta"] and celex not in previous:
            raise ValueError(f"{celex}: regulament urmărit, fără metadate Cellar")
        detailed = bool({"open_case", "measures"} & set(reasons))
        if mark and celex in themis_raw:
            detailed = True
        elif mark or (celex in unasked and not detailed):
            # Registrul nu a răspuns azi, iar arhiva anterioară nu are procedurile acestui regulament. Cu o procedură
            # deschisă la verificarea săptămânală, pagina nu poate spune care este; intrat în listă de atunci, ar spune
            # fără dovadă că nu are niciuna: lipsește din rulare. Unul urmărit și printr-un termen, cu răspunsul
            # verificării săptămânale, apare cu ziua acelei verificări; cardul lui dă termenele (regulation_card_context).
            if "open_case" in reasons or set(reasons) == {"measures"} or celex in unasked:
                print(f"{celex}: regulament fără procedurile lui în arhiva registrului din {register}; lipsește din această rulare")
                continue
            detailed = False
        if detailed and celex not in themis_raw:
            raise ValueError(f"{celex}: regulament cu o procedură deschisă sau cu măsuri, dar fără răspuns Themis arhivat")
        if celex in previous:  # datele regulamentului de pe pagina anterioară; situațiile, din procedurile de azi
            reg = previous[celex].model_copy(deep=True, update={"tracked": reasons})
        else:
            reg = make_regulation(celex, reasons, {
                "meta": split["reg_meta"][celex], "title": split["reg_titles"].get(celex, EMPTY),
                "title_en": split["reg_titles_en"].get(celex), "deadline_notes": split["reg_deadline_notes"].get(celex, EMPTY),
            }, day)
        reg.summary = (summaries or {}).get(celex)
        cases = []
        if detailed:
            themis.check_response(themis_raw[celex]["themis_ro"], celex)
            themis.check_response(themis_raw[celex]["themis_en"], celex)
            cases = themis.parse_cases(themis_raw[celex]["themis_ro"], themis_raw[celex]["themis_en"])
            for case in cases:
                for d in case.decisions:
                    if d.court_case:
                        d.court_ruling = court.ruling(d.court_case, rulings, COURT_TEXTS, day)
        measures, measured = cellar.parse_measures(split["reg_measures"].get(celex, EMPTY)), day
        if celex in (old_measures or {}):
            measures, measured = old_measures[celex]
        scanned = kept_asked[celex] if celex in kept_asked else (
            date.fromisoformat(asked_on.get(celex, scan["scanned"])) if celex in asked else None)
        out.append(RegulationReport(
            regulation=reg, retrieved=day, register_retrieved=register, measures_retrieved=measured,
            cases_fetched=detailed, scanned=scanned,
            statuses=regulation_statuses(reg, measures, cases, day, register if detailed else scanned, measured),
        ))
    return out


def delegated_with_open_case(bulk: dict[str, dict]) -> list[str]:
    """Regulamentele delegate pentru care verificarea săptămânală a găsit o procedură deschisă (în afara
    Regatului Unit). Verificarea săptămânală întreabă și despre toate regulamentele în vigoare: aici contează
    numai cele din lista Cellar a regulamentelor delegate."""
    scan = bulk.get("themis_open_scan", {})
    if scan.get("rule") != SCAN_RULE:
        return []
    delegated = set(cellar.parse_delegated(bulk.get("cellar_delegated", EMPTY)))
    return sorted(c for c, cases in scan.get("cases", {}).items() if c in delegated and themis.has_open_case(cases))


def directive_cases(celex: str, raw: dict, rulings: dict, day: date, mae_link: tuple) -> list[Case]:
    """Procedurile directivei însăși (registrul, după temeiul ei juridic), cu hotărârile Curții și raportarea MAE.
    Numai ele primesc raportarea MAE: procedurile unui regulament delegat (`delegated_acts`) nu trec pe aici.
    `mae_link`: argumentele lui `mae.attach` de după `celex` (indexul, cele văzute, ultima ediție, nepotrivirile,
    edițiile automate)."""
    index, seen, latest, mismatched, auto = mae_link
    cases = themis.parse_cases(raw["themis_ro"], raw["themis_en"])
    for case in cases:
        case.filed_under = raw["refiled"].get(case.number)
        for d in case.decisions:
            if d.court_case:
                d.court_ruling = court.ruling(d.court_case, rulings, COURT_TEXTS, day)
    mae.attach(cases, celex, index, seen, latest, mismatched, auto)
    return cases


def delegated_acts(bulk: dict[str, dict], tracked: set[str], day: date) -> dict[str, list[DelegatedAct]]:
    """{celex-ul directivei: regulamentele delegate întemeiate pe ea, cele mai noi primele}. Un regulament
    delegat cu o procedură deschisă, dar fără o directivă urmărită sub care să fie arătat, are numai pagina
    lui de regulament; raportul rulării îl listează."""
    acts = delegated_listing(bulk)
    # Un temei pe care Cellar îl întoarce și azi are ziua de azi, chiar dacă directiva e păstrată.
    linked_today = {c: set(a["directives"]) for c, a in cellar.parse_delegated(bulk.get("cellar_delegated", EMPTY)).items()}
    kept_bases = bulk.get("cellar_delegated_kept", {})
    titles = cellar.split_by_celex(bulk.get("cellar_delegated_titles", EMPTY))
    titles_en = cellar.split_by_celex(bulk.get("cellar_delegated_titles_en", EMPTY))
    themis_raw = bulk.get("themis_delegated", {})
    scan = bulk.get("themis_open_scan", {})
    asked = set(scan.get("asked", [])) if scan.get("rule") == SCAN_RULE else set()
    asked_on = scan.get("asked_on", {})

    def scanned(celex: str) -> date | None:
        return date.fromisoformat(asked_on.get(celex, scan["scanned"])) if celex in asked else None
    register = registru_anterior.register_day(bulk, day)
    unanswered: set[str] = set()
    out: dict[str, list[DelegatedAct]] = {}
    for celex in delegated_with_open_case(bulk):
        if celex not in acts:
            raise ValueError(f"{celex}: procedură deschisă pe un regulament delegat pe care Cellar nu îl listează")
        if celex not in themis_raw and registru_anterior.marked(bulk):
            print(f"{celex}: regulament delegat cu o procedură deschisă la verificarea săptămânală, fără procedurile lui în "
                  f"arhiva registrului din {register}; nu se arată sub directivă")
            unanswered.add(celex)
        elif celex not in themis_raw:
            raise ValueError(f"{celex}: procedură deschisă pe un regulament delegat, dar fără răspuns Themis arhivat")
        if not set(acts[celex]["directives"]) & tracked:
            bases = ", ".join(acts[celex]["directives"]) or "nicio directivă"
            print(f"{celex}: regulament delegat cu o procedură deschisă (temei: {bases}); nicio directivă urmărită sub care "
                  "să fie arătat (numai pagina lui de regulament)")
    for celex, act in sorted(acts.items()):
        under = [d for d in act["directives"] if d in tracked]
        if not under or celex in unanswered:
            continue
        cases = []
        if celex in themis_raw:
            themis.check_response(themis_raw[celex]["themis_ro"], celex)
            themis.check_response(themis_raw[celex]["themis_en"], celex)
            cases = themis.parse_cases(themis_raw[celex]["themis_ro"], themis_raw[celex]["themis_en"])
        title, english = cellar.parse_title(titles.get(celex, EMPTY), titles_en.get(celex))
        text = Source(label=f"EUR-Lex, textul regulamentului delegat {celex}", url=status_text_url(celex), retrieved=day)
        # Registrul, pentru procedurile lui sau pentru afirmația că nu are niciuna deschisă.
        registry = Source(label=f"Registrul Comisiei Europene, procedurile cu temei juridic {celex}",
                          url=themis.PUBLIC_SEARCH.format(celex=celex),
                          retrieved=register if celex in themis_raw else scanned(celex) or register)
        for directive in under:
            linked = day if directive in linked_today[celex] else date.fromisoformat(kept_bases[directive][celex])
            basis = Source(label=f"EUR-Lex, informații despre document {celex} (temeiul juridic)",
                           url=f"https://eur-lex.europa.eu/legal-content/RO/ALL/?uri=CELEX:{celex}", retrieved=linked)
            out.setdefault(directive, []).append(DelegatedAct(
                celex=celex, title_ro=title, title_in_english=english, adopted=act["adopted"],
                in_force=act["in_force"], in_force_from=act["in_force_from"], valid_until=act["valid_until"],
                scanned=scanned(celex),
                cases=cases, sources=[text, basis, registry],
            ))
    for lst in out.values():
        lst.sort(key=lambda a: (a.adopted or date.min, a.celex), reverse=True)
    return out


def refile_cases(themis_raw: dict[str, dict[str, dict]], entries: dict[str, dict]) -> dict[str, dict[str, str]]:
    """Mută procedurile pe care registrul le încadrează la directiva greșită (content/directives.yaml
    `cases_from`) la cea corectă. Întoarce {celex-ul corect: {numărul cauzei: celex-ul la care o încadrează
    registrul}}. Eșuează când o procedură din listă nu este în niciuna: registrul s-a schimbat, iar intrarea
    trebuie revăzută."""
    moved: dict[str, dict[str, str]] = {}
    for dst, entry in entries.items():
        if entry.get("cases_from") and dst not in themis_raw:
            raise ValueError(f"{dst}: content/directives.yaml mută proceduri la această directivă, dar ea nu mai este urmărită")
        for src, numbers in (entry.get("cases_from") or {}).items():
            for number in numbers:
                if src in themis_raw and any(r["infringementNumber"] == number for r in themis_raw[src]["themis_en"]["records"]):
                    for lang in ("themis_ro", "themis_en"):
                        records = themis_raw[src][lang]["records"]
                        themis_raw[dst][lang]["records"] += [r for r in records if r["infringementNumber"] == number]
                        themis_raw[src][lang]["records"] = [r for r in records if r["infringementNumber"] != number]
                        for raw in (themis_raw[src][lang], themis_raw[dst][lang]):
                            raw["totalRows"] = len(raw["records"])
                    moved.setdefault(dst, {})[number] = src
                elif not any(r["infringementNumber"] == number for r in themis_raw[dst]["themis_en"]["records"]):
                    raise ValueError(f"{dst}: content/directives.yaml mută cauza {number} de la {src}, dar registrul nu o încadrează "
                                     f"la niciuna dintre cele două")
    return moved


def _has_open_case(raw: dict) -> bool:
    return any(themis._yes(r["activeInfringementCase"]) and r["memberState"] not in themis.FORMER_MEMBERS for r in raw["themis_ro"]["records"])


def per_directive_raw(bulk: dict[str, dict], themis_raw: dict[str, dict[str, dict]], day: date, entries: dict[str, dict] | None = None) -> dict[str, dict[str, dict]]:
    """Împarte răspunsurile Cellar în bloc în răspunsuri pe directivă (forma pe care o citește make_directive)."""
    empty = {"results": {"bindings": []}}
    # cellar_date_notes lipsește din arhivele făcute înainte de 2026-10-05.
    split = {
        k: cellar.split_by_celex(bulk.get(k, empty))
        for k in ("cellar_directives", "cellar_titles", "cellar_titles_en", "cellar_measures", "cellar_date_notes",
                  "cellar_deadline_notes")
    }
    selected = select(bulk, day)
    missing = [c for c in selected if c not in themis_raw]
    if missing and registru_anterior.marked(bulk):
        # Registrul nu a răspuns azi, iar despre aceste directive (intrate în listă de atunci) nu a fost întrebat: pagina
        # lor ar spune fără dovadă că nu au nicio procedură. Lipsesc până la prima rulare cu registrul.
        print(f"directive intrate în listă după ultimul răspuns al registrului ({registru_anterior.register_day(bulk, day)}), "
              f"despre care el nu a fost întrebat; lipsesc din această rulare: {', '.join(missing)}")
        selected = {c: reason for c, reason in selected.items() if c in themis_raw}
        missing = []
    if missing:
        raise ValueError(f"{missing[0]}: fără răspuns Themis arhivat")
    themis_raw = {c: json.loads(json.dumps(themis_raw[c])) for c in selected}  # procedurile mutate rămân în afara arhivei
    moved = refile_cases(themis_raw, entries or {})
    sources = {src for e in (entries or {}).values() for src in (e.get("cases_from") or {})}
    out = {}
    for celex, reason in selected.items():
        if reason == "open_case" and not _has_open_case(themis_raw[celex]):
            why = "urmărită numai prin proceduri încadrate greșit la ea" if celex in sources else "ultima ei procedură deschisă s-a închis după verificarea săptămânală"
            print(f"{celex}: {why}; nu se urmărește")
            continue
        out[celex] = {
            "cellar_directive": split["cellar_directives"].get(celex, empty),
            "cellar_title": split["cellar_titles"].get(celex, empty),
            "cellar_title_en": split["cellar_titles_en"].get(celex, empty),
            "cellar_measures": split["cellar_measures"].get(celex, empty),
            "cellar_date_notes": split["cellar_date_notes"].get(celex, empty),
            "cellar_deadline_notes": split["cellar_deadline_notes"].get(celex, empty),
            "tracked_reason": reason,
            "refiled": moved.get(celex, {}),
            **themis_raw[celex],
        }
    return out


def report_untracked(summaries: dict, tracked, file: str = "content/summaries.yaml") -> list[str]:
    """Directivele (sau regulamentele) cu un rezumat automat care nu mai sunt urmărite (ultima lor procedură
    deschisă s-a închis). Rezumatele lor se păstrează, pentru cazul în care revin; raportul rulării le listează,
    iar rularea continuă."""
    out = sorted(set(summaries) - set(tracked))
    for celex in out:
        print(f"{celex}: rezumat în {file}; actul nu mai este urmărit")
    return out


def undated_reference(main: date | None, raw: dict, root, record: Source, text_source: Source) -> UndatedReference | None:
    """Pentru o directivă fără termen principal a cărei singură înregistrare de transpunere din Cellar nu are
    o dată calendaristică (2019/997): primul articol indicat de ea, citat, ca pagina să poată spune cum
    stabilește acel articol termenul."""
    if main is not None:
        return None
    articles = cellar.placeholder_articles(raw.get("cellar_date_notes", EMPTY))
    if not articles:
        return None
    quote = texts.paragraph(root, articles[0])
    return UndatedReference(article=articles[0], quote=quote, sources=[record, text_source] if quote else [record])


def deadline_field_transposition(celex: str, raw: dict) -> tuple[date, dict, tuple[str, str]] | None:
    """Pentru o directivă fără dată de transpunere în Cellar: o dată "deadline" (resource_legal_date_deadline)
    care este termenul de transpunere. Termenele Cellar sunt mai ales rapoarte și reexaminări (2010/13 art. 33);
    unul contează numai când nota lui spune „cel târziu” și articolul pe care îl indică, în textul românesc,
    scrie acea dată în fraza care cere legile naționale (texts.TRANSPOSITION_SENTENCE).
    2002/49 art. 14 alin. (1) trece; 2001/42 nu: Cellar are 20.07.2004, art. 13 alin. (1) scrie 21 iulie 2004
    (verificat la 2026-11-21). Cea mai veche care trece; (dată, nota ei, (citat, articol)) sau None."""
    notes = cellar.parse_date_notes(raw)
    root = texts.load(TEXTS, celex)
    for d, note in sorted(notes.items()):
        if not note["at_latest"] or note["kinds"] == ["application"]:
            continue
        for article in note["articles"]:
            # Numai articolul citat: niciodată articolele la care trimite mai departe.
            found = texts.quote(root, article, d, follow=False) or texts.quote_flat(root, article, d)
            if found and texts.TRANSPOSITION_SENTENCE.search(found[0]):
                return d, note, found
    return None


def make_directive(entry: dict | None, raw: dict[str, dict], day: date, celex: str | None = None,
                   auto_summary: Summary | None = None) -> Directive:
    """Construiește o directivă din datele ei din Cellar. `entry` este intrarea ei scrisă de mână din
    content/directives.yaml, sau None pentru o directivă la care nu a lucrat încă nimeni de mână;
    `auto_summary` este rezumatul ei din content/summaries.yaml (automat sau citit de un om)."""
    celex = entry["celex"] if entry else celex
    content.check_entry(entry)
    meta = cellar.parse_directive(raw["cellar_directive"])
    dates = meta["transposition_dates"]
    notes = cellar.parse_date_notes(raw.get("cellar_date_notes", {"results": {"bindings": []}}))
    report_unparsed(celex, notes)
    deadline_quote = None  # setat când termenul principal vine din câmpul "deadline" al Cellar
    if dates:
        main = (entry or {}).get("main_deadline") or cellar.default_deadline(dates, day, notes)
        if main not in dates:
            raise ValueError(f"{celex}: main_deadline {main} nu este una dintre datele înregistrate: {dates}")
    elif (entry or {}).get("main_deadline"):
        raise ValueError(f"{celex}: main_deadline în content/directives.yaml, dar Cellar nu înregistrează nicio dată de transpunere")
    elif found := deadline_field_transposition(celex, raw.get("cellar_deadline_notes", EMPTY)):
        # Cellar înregistrează termenul de transpunere numai ca "deadline" (decizia proprietarului din 2026-11-21).
        main, note, deadline_quote = found
        dates, notes = [main], {main: note}
        print(f"{celex}: nicio dată de transpunere în Cellar; termenul din Cellar {main} ({texts.article_ro(deadline_quote[1])}) "
              "stabilește termenul de transpunere, cum scrie în text")
    else:
        # Nicio dată de transpunere în Cellar (codificări, reformări, unele directive mai vechi): urmărită prin
        # procedura ei deschisă și arătată ca un regulament, fără termen (decizia proprietarului din 2026-11-21).
        main = None
        print(f"{celex}: nicio dată de transpunere în Cellar; urmărită printr-o procedură deschisă, fără termen")
        if placeholder := cellar.placeholder_articles(raw.get("cellar_date_notes", EMPTY)):
            print(f"{celex}: Cellar înregistrează o intrare de transpunere fără dată calendaristică, cu trimitere la "
                  f"{', '.join(placeholder)}")
        for d, note in sorted(cellar.parse_date_notes(raw.get("cellar_deadline_notes", EMPTY)).items()):
            if note["at_latest"] and note["articles"]:
                print(f"{celex}: termenul din Cellar {d} („cel târziu”, {', '.join(note['articles'])}) nu este folosit: "
                      "acel articol nu scrie această dată în fraza care cere legile naționale")

    record = Source(
        label=f"EUR-Lex, informații despre document {celex}",
        url=f"https://eur-lex.europa.eu/legal-content/RO/ALL/?uri=CELEX:{celex}",
        retrieved=day,
    )
    milestones = []
    for d, label in [
        (meta.get("signed"), "Adoptare (semnare)"),
        (meta.get("published_oj"), "Publicare în Jurnalul Oficial al UE"),
        (meta.get("in_force"), "Intrare în vigoare"),
    ]:
        if d:
            milestones.append(Milestone(date=d, label_ro=label, sources=[record]))
    # Datele din calendar se opresc la termenul principal de transpunere; datele eșalonate anterioare se păstrează.
    if not dates and (entry or {}).get("other_dates"):
        raise ValueError(f"{celex}: content/directives.yaml etichetează date de transpunere, dar Cellar nu mai înregistrează niciuna")
    later = content.other_dates(entry, dates, main, record.model_dump()) if dates else []
    for d in later:
        if d.date < main:
            milestones.append(Milestone(date=d.date, label_ro=d.label_ro, sources=d.sources))
    if main:
        milestones.append(Milestone(date=main, label_ro="Termen de transpunere", sources=[record]))
    milestones.sort(key=lambda m: m.date)

    text_source = Source(label=f"EUR-Lex, textul directivei {celex}", url=status_text_url(celex), retrieved=day)
    root = texts.load(TEXTS, celex)
    transposition_notes = []
    corrected = (entry or {}).get("quotes") or {}
    for d in dates:
        note = notes.get(d, {"kinds": [], "at_latest": False, "articles": []})
        if fix := corrected.get(d):
            # EUR-Lex indică articolul greșit sau un act de modificare a mutat data: se citează locul unde
            # este stabilită. Într-un act de modificare se ia primul element cu id-ul alineatului; un act
            # omnibus care înlocuiește același alineat din două directive ar avea nevoie de mai mult
            # (verificarea datei previne asta).
            where = fix.get("celex", celex)
            found = texts.quote(texts.load(TEXTS, where), fix["article"], d)
            if found is None:
                raise ValueError(f"{celex}: content/directives.yaml citează data {d} din {where} {fix['article']}, dar textul de "
                                 "acolo nu o scrie")
            transposition_notes.append(TranspositionDate(
                date=d, **note, quote=found[0].strip("„”"), quote_ref_ro=fix["ref_ro"],
                sources=[record, Source(label=f"EUR-Lex, textul {'regulamentului' if where[5] == 'R' else 'directivei'} {where}", url=status_text_url(where), retrieved=day)],
            ))
            continue
        found = next((q for a in note["articles"] if (q := texts.quote(root, a, d))), None)
        if deadline_quote and d == main:
            found = deadline_quote  # citit când a fost acceptat, poate dintr-un text fără id-uri
        quote, quote_article = found if found else (None, None)
        transposition_notes.append(TranspositionDate(
            date=d, **note, quote=quote, sources=[record, text_source] if quote else [record],
            quote_article=quote_article if quote_article not in note["articles"] else None,
        ))

    title, english = cellar.parse_title(raw["cellar_title"], raw.get("cellar_title_en"))
    if english and (printed := texts.title(texts.load(TEXTS, celex))):
        title, english = printed, False  # titlul românesc din Cellar este în engleză, textul românesc nu (92/13)
    year, num = celex[1:5], celex[6:].lstrip("0")
    return Directive(
        celex=celex,
        number=f"{year}/{num}",
        title_ro=title,
        short_name_ro=(entry or {}).get("short_name_ro") or (cellar.short_name_en(title) if english else cellar.short_name(title)),
        title_in_english=english,
        short_name_derived=not (entry or {}).get("short_name_ro"),
        eli=meta["eli"],
        signed=meta.get("signed"),
        published_oj=meta.get("published_oj"),
        in_force=meta.get("in_force"),
        valid_until=meta.get("valid_until"),
        in_force_flag=meta.get("in_force_flag"),
        summary=auto_summary,
        areas=cellar.parse_areas(raw["cellar_directive"]),
        transposition_dates=dates,
        main_deadline=main,
        other_dates=later,
        transposition_notes=transposition_notes,
        main_deadline_note=content.main_deadline_note(entry) or (LabelledDate(
            date=main, sources=[record, text_source],
            label_ro=f"EUR-Lex nu o înregistrează ca dată de transpunere, ci printre termenele directivei, "
                     f"cu trimitere la {texts.article_ro(deadline_quote[1])}, care o stabilește ca termen pentru legile naționale",
        ) if deadline_quote else None),
        tracked_reason=raw.get("tracked_reason", "deadline"),
        deadline_from_field=deadline_quote is not None,
        undated_reference=undated_reference(main, raw, root, record, text_source),
        milestones=milestones,
        sources=[
            Source(label=f"EUR-Lex, textul directivei {celex}", url=f"https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:{celex}", retrieved=day),
            record,
        ],
    )


def write_regulations(reports: list[RegulationReport]) -> None:
    """data/processed/regulations/<celex>.json; cele noi sau scoase ajung în raportul rulării (schimbările de
    stadiu: pipeline/changes.py)."""
    folder = PROCESSED / "regulations"
    previous = {p.stem: p for p in folder.glob("3*.json")} if folder.exists() else {}
    if len(previous) > 1 and len(reports) < len(previous) * MIN_REGULATIONS_SHARE:
        raise ValueError(f"regulamente la această rulare: {len(reports)}, la cea anterioară: {len(previous)}; "
                         "datele Cellar par incomplete")
    folder.mkdir(parents=True, exist_ok=True)
    current = {r.regulation.celex for r in reports}
    for celex, path in sorted(previous.items()):
        if celex not in current:
            print(f"{celex}: regulamentul nu mai este urmărit; fișierul prelucrat a fost șters")
            path.unlink()
    new = 0
    for r in reports:
        path = folder / f"{r.regulation.celex}.json"
        new += not path.exists()
        path.write_text(r.model_dump_json(indent=1))
    by = {k: sum(k in r.regulation.tracked for r in reports) for k in ("open_case", "measures", "deadline")}
    print(f"regulamente: {len(reports)} (cu o procedură deschisă: {by['open_case']}, cu măsuri: {by['measures']}, "
          f"cu un termen în perioada urmărită: {by['deadline']}); prelucrate pentru prima dată: {new}")


def state_record(bulk: dict[str, dict], day: date, reports: list[DirectiveReport],
                 regulations: list[RegulationReport], titles: dict[str, CaseTitle] | None = None) -> StateRecord | None:
    """Toate procedurile pe care registrul le listează împotriva lui STATE, cele mai noi primele, fiecare cu
    legătura spre paginile noastre care o arată (după numărul cauzei, din legarea acelor pagini prin
    legalBasis; niciodată după titlu). `titles` (content/titluri_proceduri.yaml) dă titlul românesc al unei
    proceduri fără pagină, cât timp registrul îi păstrează titlul tradus. None pentru o arhivă făcută înainte de 2026-11-21, care nu are un
    răspuns pentru tot statul."""
    raw = bulk.get("themis_state")
    if raw is None:
        print("niciun răspuns al registrului pentru tot statul în această arhivă (făcută înainte de 2026-11-21): "
              "proceduri/ nu se construiește")
        return None
    if raw.get("code") != STATE:
        raise ValueError(f"răspunsul registrului pentru tot statul: așteptat {STATE}, primit {raw.get('code')!r}")
    register = registru_anterior.register_day(bulk, day)
    themis.check_state_response(raw["themis_ro"], raw["themis_en"], STATE)
    counts = raw["open_by_state"]
    if set(counts) != {c.code for c in EU27} or not all(isinstance(n, int) and n >= 0 for n in counts.values()):
        raise ValueError(f"proceduri deschise pe stat: așteptat câte un număr pentru fiecare dintre cele 27, primit {counts}")
    cases = themis.parse_cases(raw["themis_ro"], raw["themis_en"])

    pages: dict[str, list[PageLink]] = {}
    def link(case_number: str, page: PageLink) -> None:
        if all(x.path != page.path for x in pages.setdefault(case_number, [])):
            pages[case_number].append(page)
    def link_statuses(statuses, page: PageLink) -> None:
        for c in (c for s in statuses if s.country == STATE for c in s.cases):
            link(c.number, page)
    for r in reports:
        d = r.directive
        here = PageLink(path=f"directiva/{d.celex}/", number=d.number, official=build.official_short(d),
                        name=d.short_name_ro, english=d.title_in_english)
        link_statuses(r.statuses, here)
        for act in r.delegated:  # arătat pe pagina directivei
            for c in act.cases:
                if c.country == STATE:
                    link(c.number, here)
    for r in regulations:
        g = r.regulation
        here = PageLink(path=f"regulament/{g.celex}/", number=g.number, name=g.short_name_ro, english=g.title_in_english)
        link_statuses(r.statuses, here)
    numbers = {c.number for c in cases}
    if missing := sorted(set(pages) - numbers):
        print(f"proceduri împotriva statului {STATE} de pe paginile noastre care lipsesc din răspunsul registrului pentru "
              f"tot statul: {len(missing)} ({', '.join(missing)})")

    undated = [c.number for c in cases if not c.decisions]
    if undated:
        raise ValueError(f"proceduri împotriva statului {STATE} fără nicio decizie, deci fără dată de deschidere: {undated}")
    n_open = sum(c.active for c in cases)
    if counts[STATE] != n_open:  # cele două răspunsuri au venit la câteva secunde unul de altul; se arată lista completă
        print(f"proceduri deschise împotriva statului {STATE}: în lista completă: {n_open}, în numărătoare: {counts[STATE]}; "
              "se folosește cifra din lista completă")
        counts = {**counts, STATE: n_open}
    titles = titles or {}
    for number in sorted(set(titles) - numbers):
        print(f"{number}: titlu în content/titluri_proceduri.yaml; procedura lipsește din registru")
    for c in cases:
        if c.number in titles and titles[c.number].original != c.title:
            print(f"{c.number}: registrul are alt titlu decât cel tradus în content/titluri_proceduri.yaml; se arată cel din "
                  f"registru: {c.title!r}")
        if c.number in titles and pages.get(c.number):
            print(f"{c.number}: titlu în content/titluri_proceduri.yaml; procedura are acum o pagină la noi, deci se arată numele actului")
    shown = {c.number: titles[c.number] for c in cases
             if c.number in titles and titles[c.number].original == c.title and not pages.get(c.number)}
    rows = [
        StateCase(
            case=c, opened=c.decisions[0].date, pages=pages.get(c.number, []), title_ro=shown.get(c.number),
            sources=[Source(label=f"Comisia Europeană, registrul deciziilor privind încălcarea dreptului UE (cauza {c.number})",
                            url=themis.PUBLIC_CASE.format(number=c.number), retrieved=register)],
        )
        for c in cases
    ]
    rows.sort(key=lambda x: (x.opened, x.case.number), reverse=True)
    return StateRecord(
        country=STATE, retrieved=register, cases=rows, open_by_state=counts,
        sources=[Source(label="Comisia Europeană, registrul deciziilor privind încălcarea dreptului UE (toate procedurile împotriva României)",
                        url=themis.PUBLIC_STATE.format(code=STATE), retrieved=register)],
    )


def registry_counts(bulk: dict, day: date) -> dict | None:
    """Ce a văzut această rulare în registrul Comisiei, cum îl întreabă și scripts/registru_schimbat.py:
    procedurile deschise ale fiecărui stat (themis.count_open) și amprenta tuturor procedurilor lui STATE, cu
    deciziile lor (themis.state_fingerprint). None pentru o arhivă fără răspunsul pentru tot statul (făcută
    înainte de 2026-11-21). O rulare fără registru nu are numere ale zilei: {"unavailable": true, "retrieved": ziua
    procedurilor arătate}, iar prima verificare care primește răspunsuri reface ziua."""
    if registru_anterior.lagging(bulk, day):
        return {"unavailable": True, "retrieved": registru_anterior.register_day(bulk, day).isoformat()}
    raw = bulk.get("themis_state")
    if raw is None:
        return None
    # O altă rulare a zilei a primit răspunsurile, aceasta nu: numerele sunt ale zilei, deci verificările compară cu ele,
    # iar raportul spune că registrul nu a răspuns.
    down = {"down": True, "retrieved": day.isoformat()} if registru_anterior.marked(bulk) else {}
    return {"open": dict(sorted(raw["open_by_state"].items())),
            "state": {"code": raw["code"], "fingerprint": themis.state_fingerprint(raw["themis_en"]["records"])}} | down


def report_day_changes(day: date, base: dict | None, since: str, latest: dict | None, reports: list[DirectiveReport],
                       regulations: list[RegulationReport], record: StateRecord | None, bulk: dict) -> bool:
    """Compară această rulare cu cea anterioară (pipeline/changes.py): raportul rulării, fișierul zilei,
    rezumatul jobului. Un raport pentru cel care întreține proiectul: o eroare aici se tipărește cu
    traceback-ul ei, iar rularea continuă. Când toți pașii au reușit și instantaneul acestei rulări este
    scris, scrie REPORT_MARK și întoarce True; altfel (o eroare, sau un instantaneu mai nou decât rularea)
    marcajul lipsește, iar ziua nu e socotită încheiată (scripts/completa_zilei.py)."""
    (ROOT / REPORT_MARK).unlink(missing_ok=True)  # niciodată marcajul unei rulări mai vechi (o eroare aici oprește rularea)
    try:
        (ROOT / changes.ALERT).unlink(missing_ok=True)  # nici alerta ei
        links, proposals, titles, relations = watch(bulk)
        unlinked = unlinked_today(bulk)
        links, proposals = changes.carry_unlinked(latest, links, proposals, unlinked)
        new = changes.snapshot(
            day, [r.model_dump(mode="json") for r in reports], [r.model_dump(mode="json") for r in regulations],
            record.model_dump(mode="json") if record else None, links, proposals, titles, relations,
            national_asked=legislatie.complete(bulk.get("legislatie_ro")) if bulk.get("legislatie_ro") else None,
            registry=registry_counts(bulk, day), unwatched=changes.never_watched(latest, unlinked), unlinked=unlinked)
        # Întâi se păstrează ce lipsește: la a doua rulare din aceeași zi, a cărei monitorizare a eșuat,
        # monitorizarea zilei (de la prima ei rulare) se compară totuși cu ziua precedentă.
        changes.carry_over(latest, new)
        changes.remember_final(base, latest, new)  # situațiile finale văzute vreodată la propuneri
        found = changes.diff(base, new)
        lines = changes.report(found, new, since)  # înainte de salvare: un raport care eșuează nu avansează instantaneul
        if changes.save(CHANGES, base, new, found, since) is None:
            print(f"schimbări: {since}")
            return False
        for line in lines:
            print(line)
        changes.step_summary(found, since)
        # Alerta pe care workflow-ul zilnic o deschide ca issue GitHub (numai când ceva merită unul).
        if body := changes.alert(found, since, day.isoformat()):
            (ROOT / changes.ALERT).write_text(body)
            print(f"alertă: schimbări care merită o alertă: {sum(map(changes.alerting, found))}; scrise în {changes.ALERT}")
        tmp = ROOT / f"{REPORT_MARK}.tmp"  # scris întreg, apoi redenumit: niciodată un marcaj pe jumătate
        tmp.write_text(day.isoformat())
        tmp.replace(ROOT / REPORT_MARK)
        return True
    except Exception:  # noqa: BLE001 - nu oprește niciodată rularea: nimic de pe site nu depinde de el
        print("raportul schimbărilor a eșuat; site-ul se construiește fără el (ziua nu va fi socotită încheiată):")
        traceback.print_exc(file=sys.stdout)
        return False


# Cât de multe directive urmărite (MAX_WITHOUT_METADATA) și regulamente urmărite (MAX_REGULATIONS_WITHOUT_METADATA) pot
# avea la o rulare metadatele lipsă în Cellar (drop_without_cellar_metadata, regulations_without_cellar_metadata); peste atât, Cellar pare să
# aibă o problemă generală și rularea se oprește.
MAX_WITHOUT_METADATA = 3
MAX_REGULATIONS_WITHOUT_METADATA = 10
# Câte zile se păstrează pagina unui act pe care Cellar l-a pierdut (keep_previous_pages); după aceea rularea se
# oprește: actul trebuie verificat de mână în EUR-Lex (decizia proprietarului din 2026-12-04).
MAX_DAYS_KEPT = 3


def _previous_page(celex: str) -> Path:
    """Fișierul prelucrat al actului la rularea anterioară: al unei directive sau al unui regulament cu pagina lui."""
    return PROCESSED / f"{celex}.json" if celex[5] == "L" else PROCESSED / "regulations" / f"{celex}.json"


def previous_pages() -> set[str]:
    """CELEX-urile actelor (directive și regulamente) cu o pagină la rularea anterioară."""
    return {p.stem for p in PROCESSED.glob("3*.json")} | {p.stem for p in (PROCESSED / "regulations").glob("3*.json")}


def drop_without_cellar_metadata(raws: dict[str, dict[str, dict]], required: set[str] = frozenset(),
                                 kept: set[str] = frozenset()) -> list[str]:
    """Directivele urmărite pentru care interogarea SPARQL a Cellar nu întoarce azi metadatele (nici ELI-ul, pe care
    fiecare directivă urmărită îl avea la 2026-12-03). La 2026-12-04, 32026L1472 a avut în endpoint numai tipurile de
    resursă, după o modificare a notiței ei în Cellar din 3.12, ora 20:28: notița REST avea în continuare ELI-ul,
    CELEX-ul și datele de transpunere, dar SPARQL nu le mai întorcea, deci directiva ar fi apărut fără nicio dată de
    transpunere. O asemenea directivă nu se construiește din date parțiale: cu o pagină din rularea anterioară, își
    păstrează datele directivei de acolo (keep_previous_pages), iar situațiile pe state se calculează din măsurile și
    procedurile de azi; fără una, iese din `raws` și lipsește din rulare. Rularea se oprește, înainte să se rescrie
    vreo stare, peste MAX_WITHOUT_METADATA asemenea directive sau când una dintre ele e cerută de alt conținut
    (`required`: cele din content/sanctiuni.yaml, fără de care pagina Sancțiuni nu se poate construi) și nu are o
    pagină din rularea anterioară.

    Se oprește și când Cellar nu întoarce azi niciun rând cu metadate, titlu (în română sau în engleză) sau măsuri
    despre o directivă cu o pagină anterioară, afară de cele ale căror măsuri se păstrează (`kept`: unlinked_today). O notă de dată,
    singură, nu ajunge ca dovadă. Atunci poate lipsi chiar legătura CELEX-ului cu actul, de care depind și măsurile, iar
    pagina ar spune, cu data de azi, că niciun stat nu a comunicat vreo măsură; site-ul publicat rămâne cel de la
    rularea anterioară (docs/operare.md). O directivă urmărită numai printr-o procedură deschisă ajunge aici fiindcă
    registrul este întrebat despre ea și când lipsește din listele Cellar (check_directive_list); una urmărită după
    termen, când Cellar o pierde abia în timpul rulării, după registry_query. La rularea următoare, cea din urmă
    lipsește de obicei de la început și rămâne în listă, cu datele de pe pagina anterioară. Dacă lista o cuprinde în
    continuare, iar interogările după CELEX tot nu întorc nimic, oprirea se repetă: Cellar se contrazice, deci actul
    trebuie verificat de mână."""
    gone = sorted(c for c, raw in raws.items() if not cellar.parse_directive(raw["cellar_directive"]).get("eli"))
    if len(gone) > MAX_WITHOUT_METADATA:
        shown = ", ".join(gone[:20]) + (" …" if len(gone) > 20 else "")
        raise ValueError(f"directive urmărite fără metadate în Cellar (nici ELI-ul): {len(gone)} ({shown}); datele "
                         f"Cellar par incomplete")
    if needed := [c for c in gone if c in required and not _previous_page(c).exists()]:
        raise ValueError(f"directive fără metadate în Cellar (nici ELI-ul) și fără o pagină anterioară, cerute de "
                         f"content/sanctiuni.yaml: {', '.join(needed)}; fără ele pagina Sancțiuni nu se poate construi")
    answers = ("cellar_directive", "cellar_title", "cellar_title_en", "cellar_measures")
    if silent := [c for c in gone if c not in kept and _previous_page(c).exists()
                  and not any(cellar._rows(raws[c].get(k, EMPTY)) for k in answers)]:
        raise ValueError(f"directive urmărite pentru care Cellar nu întoarce azi nimic (nici metadate, nici titlu, nici "
                         f"măsuri): {', '.join(silent)}; paginile lor ar spune că nu există măsuri notificate "
                         f"(docs/operare.md)")
    for celex in gone:
        if not _previous_page(celex).exists():
            del raws[celex]
    return gone


def _page_eli(celex: str) -> str | None:
    """ELI-ul de pe pagina actului de la rularea anterioară; None fără pagină sau fără ELI (31962R0031 nu are)."""
    path = _previous_page(celex)
    if not path.exists():
        return None
    page = json.loads(path.read_text())
    return (page.get("directive") or page.get("regulation") or {}).get("eli")


# Ce întorcea SPARQL la 2026-12-04 pentru un act pierdut: numai tipurile de resursă.
_TYPE_ONLY = ("#work_has_resource-type",)


def dropped_today(bulk: dict[str, dict], day: date) -> list[str]:
    """Actele urmărite ieri printr-un termen (pagina lor) pe care selecția de azi nu le mai cuprinde printr-un termen:
    au ieșit din listă, au rămas numai printr-o procedură deschisă sau prin măsuri (și și-ar pierde pagina când
    acestea se închid sau se retrag). De întrebat în Cellar dacă le-a pierdut termenul odată cu metadatele
    (kept_in_listing)."""
    directives, regulations = select(bulk, day), select_regulations(bulk, day)
    out = []
    for celex in sorted(previous_pages()):
        page = json.loads(_previous_page(celex).read_text())
        if "directive" in page:
            if page["directive"].get("tracked_reason") in ("deadline", "partial") and directives.get(celex) != "deadline":
                out.append(celex)
        elif "deadline" in (page["regulation"].get("tracked") or []) and "deadline" not in regulations.get(celex, []):
            out.append(celex)
    return out


def kept_in_listing(bulk: dict[str, dict], day: date) -> dict[str, str | list[str]]:
    """Actele cu pagină la rularea anterioară care ar ieși azi din listă (run.fetch_raw le întreabă metadatele în
    `cellar_dropped`) numai pentru că Cellar nu le mai întoarce: pagina lor are un ELI, iar SPARQL nu mai întoarce
    azi pentru ele nimic în afara tipurilor de resursă sau niciun rând (unlinked_today). La 2026-12-04, regulamentele
    32026R1030, 32026R1184 și 32026R1384 au ieșit așa din listă, iar paginile lor au fost șterse; la 2026-12-28 a
    ieșit și 32026L2824, pe care Cellar o avea din nou, întreagă, după câteva ore. Ele rămân în listă (select,
    select_regulations) numai prin termen ({celex: "deadline"} pentru o directivă, {celex: ["deadline"]} pentru un
    regulament), deci registrul, măsurile, monitorizarea și Portalul legislativ le întreabă în continuare;
    datele actului vin de pe pagina anterioară (keep_previous_pages). Un regulament fără niciun rând își păstrează și
    motivul „measures”: măsurile lui, căutate tot după CELEX, nu se pot lua azi. Nu rămân:
    - un act ieșit cu metadatele încă în Cellar (termenul a ieșit din perioada urmărită, nu mai este în vigoare);
    - un act urmărit numai printr-o procedură deschisă: ieșirea lui poate veni din închiderea procedurii;
    - un regulament a cărui valabilitate (valid_until de pe pagină) s-a încheiat.
    O arhivă fără `cellar_dropped` (o rulare --offline mai veche) nu păstrează nimic."""
    dropped = bulk.get("cellar_dropped")
    if not dropped:
        return {}
    meta = cellar.split_by_celex(dropped["meta"])
    out: dict[str, str | list[str]] = {}
    for celex in dropped["asked"]:
        rows = cellar._rows(meta.get(celex, EMPTY))
        if not _page_eli(celex) or not all(row["p"].endswith(_TYPE_ONLY) for row in rows):
            continue
        page = json.loads(_previous_page(celex).read_text())
        if "directive" in page:
            if page["directive"].get("tracked_reason") in ("deadline", "partial"):
                out[celex] = "deadline"  # „partial” îl pune din nou main, după termen
        else:
            # Procedurile se iau azi din registru; măsurile, din Cellar, numai dacă încă leagă CELEX-ul de act.
            lost = {"deadline"} if rows else {"deadline", "measures"}
            reasons = [r for r in page["regulation"].get("tracked") or [] if r in lost]
            until = page["regulation"].get("valid_until")
            if "deadline" in reasons and not (until and date.fromisoformat(until) < day):
                out[celex] = reasons
    return out


def unlinked_today(bulk: dict[str, dict]) -> set[str]:
    """Actele ținute în listă (kept_in_listing) pentru care Cellar nu întoarce azi niciun rând: nu mai leagă CELEX-ul
    de act. Măsurile naționale se caută tot după CELEX, deci lipsa lor de azi nu spune că niciun stat nu a notificat
    vreuna: rămân cele de pe pagina anterioară (previous_measures)."""
    kept = set(bulk.get("cellar_kept", {}))
    return kept and kept - set(cellar.split_by_celex(bulk["cellar_dropped"]["meta"]))


def previous_measures(report: DirectiveReport | RegulationReport) -> tuple[list[Measure], date]:
    """Măsurile naționale de pe pagina anterioară și ziua în care au fost preluate din Cellar (sursa lor; într-o a doua
    zi fără act, tot ziua inițială)."""
    return [m for s in report.statuses for m in s.measures], report.measures_day


def kept_delegated(bulk: dict[str, dict]) -> dict[str, dict[str, str]]:
    """{directiva: {regulamentul delegat de pe pagina ei anterioară: ziua preluării temeiului}} pentru directivele din
    unlinked_today: temeiul unui regulament delegat se caută după CELEX-ul directivei. Numai legătura vine de pe pagină; datele, titlurile și
    procedurile lor sunt cele de azi."""
    return {c: {a["celex"]: a["sources"][1]["retrieved"] for a in json.loads(_previous_page(c).read_text()).get("delegated") or []}
            for c in sorted(unlinked_today(bulk)) if c[5] == "L"}


def delegated_listing(bulk: dict[str, dict]) -> dict[str, dict]:
    """Regulamentele delegate din Cellar (cellar.parse_delegated), cu legăturile păstrate din kept_delegated."""
    acts = cellar.parse_delegated(bulk.get("cellar_delegated", EMPTY))
    for directive, celexes in bulk.get("cellar_delegated_kept", {}).items():
        for celex in celexes:
            if celex in acts:
                acts[celex]["directives"] = sorted({*acts[celex]["directives"], directive})
    return acts


def regulations_without_cellar_metadata(bulk: dict[str, dict], day: date) -> list[str]:
    """Regulamentele încă urmărite (select_regulations: o procedură deschisă, măsuri, un termen) pentru care Cellar
    nu întoarce azi ELI-ul, deși pagina lor îl are (sau azi întoarce numai tipul de resursă, ori arhiva le ține în
    listă): ca la directive (drop_without_cellar_metadata), nu se construiesc din date parțiale, ci își păstrează
    datele regulamentului de pe pagina anterioară (keep_previous_pages); fără una, lipsesc din rulare."""
    meta = cellar.split_by_celex(bulk.get("reg_meta", EMPTY))
    kept = bulk.get("cellar_kept", {})

    def types_only(c: str) -> bool:
        rows = cellar._rows(meta.get(c, EMPTY))
        return bool(rows) and all(row["p"].endswith(_TYPE_ONLY) for row in rows)

    return sorted(c for c in select_regulations(bulk, day)
                  if not (c in meta and cellar.parse_regulation(meta[c]).get("eli"))
                  and (_page_eli(c) or c in kept or types_only(c)))


def check_regulations_lost_midway(bulk: dict[str, dict], day: date) -> None:
    """Oprește rularea, ca la directive (drop_without_cellar_metadata), când Cellar nu întoarce niciun rând cu metadate,
    titlu sau măsuri despre un regulament cu o pagină anterioară, deși la început îl găsea în liste sau îi mai întorcea
    tipul de resursă (nu e în unlinked_today, deci măsurile lui nu se păstrează; unul pierdut mai devreme, înaintea interogării
    termenelor, e în el și își păstrează pagina, cu zilele ei): l-a pierdut în timpul rulării, iar pagina ar spune, cu data de azi, că niciun stat nu a notificat măsuri. La fel unul urmărit fără termen
    (o procedură deschisă, măsuri), rămas în vreuna dintre listele de azi: ca la directive, oprirea se repetă cât timp
    lista îl cuprinde, iar interogările după CELEX nu."""
    answers = [cellar.split_by_celex(bulk.get(k, EMPTY)) for k in ("reg_meta", "reg_titles", "reg_titles_en", "reg_measures")]
    # Unul din lista de azi a celor cu măsuri nu își poate păstra măsurile de ieri: poate le are abia de azi.
    unlinked = unlinked_today(bulk) - set(cellar.celexes(bulk.get("cellar_regulations_measures", EMPTY)))
    if silent := sorted(c for c in select_regulations(bulk, day) if c not in unlinked and _previous_page(c).exists()
                        and not any(cellar._rows(a.get(c, EMPTY)) for a in answers)):
        raise ValueError(f"regulamente urmărite pentru care Cellar nu întoarce azi nimic (nici metadate, nici titlu, nici "
                         f"măsuri): {', '.join(silent)}; paginile lor ar spune că nu există măsuri notificate "
                         f"(docs/operare.md)")


def act_data_day(report: DirectiveReport | RegulationReport) -> date:
    """Ziua în care datele actului (nu situațiile pe state) au fost construite ultima dată din Cellar: cea mai nouă
    dată a surselor actului. Un act încă urmărit, fără metadate în Cellar, se reconstruiește zilnic cu datele de pe
    pagina anterioară (sursele lor rămân cele vechi), deci raportul are data de azi, dar datele actului nu."""
    return report.act_day


def check_lost(gone: list[str], reg_gone: list[str]) -> None:
    """Oprește rularea peste MAX_WITHOUT_METADATA directive sau peste MAX_REGULATIONS_WITHOUT_METADATA regulamente fără
    metadate în Cellar (urmărite sau ieșite din listă din acest motiv): atunci Cellar pare să aibă o problemă generală."""
    directives, regulations = sorted(gone), sorted(reg_gone)
    if len(directives) > MAX_WITHOUT_METADATA:
        raise ValueError(f"directive fără metadate în Cellar (nici ELI-ul): {len(directives)} ({', '.join(directives[:20])}); "
                         "datele Cellar par incomplete")
    if len(regulations) > MAX_REGULATIONS_WITHOUT_METADATA:
        raise ValueError(f"regulamente fără metadate în Cellar (nici ELI-ul): {len(regulations)} "
                         f"({', '.join(regulations[:20])}); datele Cellar par incomplete")


def keep_previous_pages(celexes: list[str], day: date) -> tuple[dict[str, DirectiveReport], dict[str, RegulationReport]]:
    """Paginile anterioare ale actelor urmărite pentru care Cellar nu întoarce azi metadatele
    (drop_without_cellar_metadata, regulations_without_cellar_metadata; printre ele, cele ținute în listă de
    kept_in_listing): de pe ele se iau datele actului (titlu, termene, date), iar situațiile pe state se calculează
    din datele de azi, în afară de măsurile actelor din unlinked_today (previous_measures) (decizia
    proprietarului din 2026-12-04: pagina rămâne, fără alertă). Un act fără o pagină
    anterioară lipsește din rulare. Rularea se oprește când datele actului sunt mai vechi de MAX_DAYS_KEPT zile
    (act_data_day): actul lipsește din Cellar de atâta vreme (sau rulările au eșuat de atâta vreme) și trebuie
    verificat de mână (docs/operare.md); la fel pentru o pagină mai nouă decât ziua rulării (o rulare --offline pe o
    arhivă mai veche), înainte să fie ștearsă."""
    directives, regulations = {}, {}
    for celex in sorted(set(celexes)):
        path = _previous_page(celex)
        if not path.exists():
            print(f"{celex}: Cellar nu întoarce azi metadatele actului (nici ELI-ul) și nu are o pagină dintr-o rulare "
                  "anterioară; lipsește din această rulare")
            continue
        model = DirectiveReport if celex[5] == "L" else RegulationReport
        report = model.model_validate_json(path.read_text())
        built = act_data_day(report)
        if report.retrieved > day:  # o rulare --offline pe o arhivă mai veche: nicio pagină mai nouă nu se șterge
            raise ValueError(f"{celex}: Cellar nu întoarce metadatele actului, iar pagina lui e din {report.retrieved}, "
                             f"după ziua rulării ({day}); rularea se oprește înainte să o șteargă")
        if (day - built).days > MAX_DAYS_KEPT:
            raise ValueError(f"{celex}: Cellar nu întoarce metadatele actului (nici ELI-ul), iar datele lui sunt din "
                             f"{built}, de peste {MAX_DAYS_KEPT} zile; de verificat în EUR-Lex dacă mai trebuie "
                             "urmărit (docs/operare.md)")
        print(f"{celex}: Cellar nu întoarce azi metadatele actului (nici ELI-ul); se păstrează datele lui din rularea "
              f"din {built}")
        (directives if model is DirectiveReport else regulations)[celex] = report
    return directives, regulations


def check_directive_count(n: int) -> None:
    previous = len(list(PROCESSED.glob("3*.json"))) if PROCESSED.exists() else 0
    if previous > 1 and n < previous * MIN_SHARE_OF_PREVIOUS:
        raise ValueError(f"directive la această rulare: {n}, la cea anterioară: {previous}; datele Cellar par incomplete")


def attach_national_acts(celex: str, statuses: list, archive: dict | None) -> None:
    """Pune pe situația României actele din Monitorul Oficial care spun că transpun directiva (legislatie.py) și
    tipărește, pentru cel care întreține proiectul, unul publicat într-un număr al Monitorului Oficial în care Cellar nu
    are nicio măsură notificată pentru directivă."""
    acts, notes = legislatie.acts(archive, celex)
    for note in notes:
        print(note)
    for status in statuses:
        if status.country != "RO":
            continue
        status.national_acts = acts
        for act in acts:
            act.notified = legislatie.notified(act, status.measures)
            if not act.notified:
                print(f"{celex}: publicat, fără măsură notificată în același MO: {act.kind_ro} {act.number} (MO nr. "
                      f"{act.journal_number} din {act.journal_date}) spune că transpune directiva, dar EUR-Lex nu listează "
                      "pentru ea nicio măsură notificată în acest număr al Monitorului Oficial")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true", help="folosește cele mai noi date brute arhivate")
    parser.add_argument("--no-images", action="store_true", help="fără imaginile de distribuit (PNG): construire locală mai rapidă")
    args = parser.parse_args()

    entries = {e["celex"]: e for e in yaml.safe_load((CONTENT / "directives.yaml").read_text())}
    if args.offline:
        bulk, themis_raw, day = load_latest_raw()
    else:
        day = date.today()
        try:
            bulk, themis_raw = fetch_raw(day)
        except BaseException:
            end_phases(failed=True)
            raise
        finally:
            phase_summary(PHASES)
    raws = per_directive_raw(bulk, themis_raw, day, entries)
    missing = set(entries) - set(raws)
    if missing and registru_anterior.marked(bulk):  # numai cele cu adevărat neurmărite; restul sunt numite mai sus
        missing -= set(select(bulk, day)) - set(themis_raw)
    if missing:
        raise ValueError(f"content/directives.yaml listează directive din afara perioadei urmărite: {sorted(missing)}")
    gone = drop_without_cellar_metadata(raws, {c.celex for c in content.load_sanctions(CONTENT / "sanctiuni.yaml").cases},
                                        unlinked_today(bulk))
    reg_gone = sorted({*regulations_without_cellar_metadata(bulk, day), *bulk.get("reg_reused", [])})
    check_lost(gone, reg_gone)
    check_regulations_lost_midway(bulk, day)
    # O rulare --offline pe o arhivă care ține în listă un act fără pagina lui locală l-ar construi din date parțiale.
    if without := [c for c in bulk.get("cellar_kept", {}) if not _previous_page(c).exists()]:
        raise ValueError(f"arhiva ține în listă acte pierdute de Cellar fără pagina lor anterioară: "
                         f"{', '.join(f'{c} ({_previous_page(c).relative_to(ROOT)})' for c in sorted(without))}")
    previous, previous_regs = keep_previous_pages([*gone, *reg_gone], day)
    # Un act pe care Cellar îl întoarce din nou la o interogare mai târzie a aceleiași rulări se ia de acolo.
    unlinked = unlinked_today(bulk) & set(previous)
    for celex in sorted(unlinked):
        print(f"{celex}: Cellar nu întoarce azi nimic despre directivă; și măsurile naționale rămân cele preluate la "
              f"{previous[celex].measures_day}")
    old_measures = {c: previous_measures(previous_regs[c]) for c in sorted(unlinked_today(bulk) & set(previous_regs))}
    for celex, (_, measured) in old_measures.items():
        print(f"{celex}: Cellar nu întoarce azi nimic despre regulament; și măsurile naționale rămân cele preluate la {measured}")
    for celex in gone:  # fără o pagină anterioară: lipsește din rulare
        if celex not in previous:
            raws.pop(celex, None)
    check_directive_count(len(raws))
    auto_summaries = content.load_auto_summaries(CONTENT / "summaries.yaml")
    report_untracked(auto_summaries, raws)
    acronyms = content.load_acronyms(CONTENT / "acronyms.yaml")
    for celex in sorted(set(acronyms) - set(raws)):
        print(f"{celex}: acronim în content/acronyms.yaml; directiva nu mai este urmărită")

    # Cu ce se compară această rulare: citit înainte ca fișierele prelucrate să fie rescrise.
    base, since, latest = changes.load_base(CHANGES, PROCESSED, day)
    reports = []
    register = registru_anterior.register_day(bulk, day)
    if registru_anterior.marked(bulk):
        print(f"registrul Comisiei nu a răspuns la această preluare; procedurile, stadiile și numerele lor sunt cele "
              f"preluate la {register}")
    delegated = delegated_acts(bulk, set(raws), day)
    print(f"regulamente delegate arătate sub directive: {sum(map(len, delegated.values()))}; directive: {len(delegated)}")
    if "cellar_court" not in bulk:  # fără el, „nicio hotărâre publicată la <data>” ar fi o afirmație neverificată
        raise ValueError("lipsește cellar_court.json: deciziile Curții nu au fost căutate în Cellar la această preluare")
    rulings = court.parse(bulk["cellar_court"])
    # Raportările MAE despre procedurile României: din edițiile verificate din content/mae/, niciodată preluate aici.
    mae_editions = mae.load_editions(CONTENT / "mae")
    mae_index, mae_seen, mae_mismatched = mae.claims(mae_editions), set(), {}
    mae_latest = mae_editions[0].edition if mae_editions else None
    mae_auto = mae.auto_dates(mae_editions)
    for celex, raw in raws.items():
        themis.check_response(raw["themis_ro"], celex)
        themis.check_response(raw["themis_en"], celex)
        if celex in gone:  # datele directivei de pe pagina anterioară; situațiile, din măsurile și procedurile de azi
            directive = previous[celex].directive.model_copy(deep=True, update={"tracked_reason": raw.get("tracked_reason", "deadline")})
        else:
            directive = make_directive(entries.get(celex), raw, day, celex, auto_summaries.get(celex))
        directive.acronym = acronyms.get(celex)
        if directive.tracked_reason == "deadline" and directive.main_deadline and directive.main_deadline < cellar.window(day)[0]:
            # Un termen general înaintea perioadei urmărite (corectat în content/directives.yaml): urmărită pentru
            # că o dată ulterioară pentru o parte a directivei cade în perioada urmărită (decizia proprietarului
            # din 2026-11-01).
            directive.tracked_reason = "partial"
        measures, measured = cellar.parse_measures(raw["cellar_measures"]), day
        if celex in unlinked:
            measures, measured = previous_measures(previous[celex])
        for iso3, celex7 in cellar.no_new_measure_declarations(raw["cellar_measures"]):
            print(f"{celex}: {iso3} a declarat că nu e nevoie de o măsură nouă ({celex7}); nu se numără ca măsură")
        for m in measures:
            if m.journal_date and m.journal_date > day:
                print(f"{celex}: măsura {m.country} {m.celex} are data publicării în jurnalul oficial după azi ({m.journal_date}); "
                      "nu se numără ca publicată după directivă")
        for iso3, celex7 in cellar.contact_data_redactions(raw["cellar_measures"]):
            print(f"{celex}: titlul unei măsuri {iso3} conține date de contact ({celex7}); eliminate de pe site")
        cases = directive_cases(celex, raw, rulings, day,
                                (mae_index, mae_seen, mae_latest, mae_mismatched, mae_auto))
        statuses = all_statuses(directive, measures, cases, day, register, measured)
        attach_national_acts(celex, statuses, bulk.get("legislatie_ro"))
        reports.append(
            DirectiveReport(directive=directive, retrieved=day, register_retrieved=register, statuses=statuses,
                            delegated=delegated.get(celex, []))
        )

    for line in mae.report_lines(mae_index, mae_seen, mae_mismatched):
        print(line)

    PROCESSED.mkdir(parents=True, exist_ok=True)
    current = {r.directive.celex for r in reports}
    for stale in sorted(p for p in PROCESSED.glob("3*.json") if p.stem not in current):
        print(f"{stale.stem}: directiva nu mai este urmărită; fișierul prelucrat a fost șters")
        stale.unlink()
    first = 0
    for report in reports:
        path = PROCESSED / f"{report.directive.celex}.json"
        first += not path.exists()
        path.write_text(report.model_dump_json(indent=1))
    if first:
        print(f"directive prelucrate pentru prima dată: {first}")
    print(f"directive: {len(reports)}, preluate la {day}")

    reg_reports = regulation_reports(bulk, day, rulings, content.load_auto_summaries(CONTENT / "regulation_summaries.yaml"),
                                     {c: r.regulation for c, r in previous_regs.items()}, set(reg_gone) - set(previous_regs), old_measures)
    write_regulations(reg_reports)

    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    sanctions = content.load_sanctions(CONTENT / "sanctiuni.yaml")
    areas = cellar.parse_area_labels(bulk["cellar_areas"])
    scan = bulk.get("themis_open_scan", {})
    # Numai o verificare săptămânală după regula actuală (orice tip de procedură) dă data afirmației de pe
    # pagina Directive.
    scanned = date.fromisoformat(scan["scanned"]) if scan.get("rule") == SCAN_RULE else None
    record = state_record(bulk, day, reports, reg_reports, content.load_case_titles(CONTENT / "titluri_proceduri.yaml"))
    if record:
        print(f"proceduri împotriva statului {STATE} în registru: {len(record.cases)}, deschise: "
              f"{sum(x.case.active for x in record.cases)}, arătate pe paginile noastre de directivă sau de regulament: "
              f"{sum(bool(x.pages) for x in record.cases)}")
    case_cards = content.load_case_cards(CONTENT / "carduri_proceduri.yaml")
    if record:
        for number in sorted(set(case_cards) - {x.case.number for x in record.cases}):
            print(f"{number}: card în content/carduri_proceduri.yaml; procedura lipsește din registru")
    series_check = content.load_series_check(CONTENT / "serie_comisie.yaml")
    if record:
        for line in serie.report_lines(serie.series(record, series_check)):
            print(line)
    report_day_changes(day, base, since, latest, reports, reg_reports, record, bulk)
    out = build.build_site(reports, glossary, areas, sanctions, scanned, reg_reports, record,
                           mae.counts(mae_editions), package_keys_file=PROCESSED / "infografice" / "pachete.json",
                           cards=case_cards, series_check=series_check)
    print(f"site scris în {out}")
    if not args.no_images:
        print(f"imagini de distribuit scrise: {images.render(out)}")


if __name__ == "__main__":
    main()
