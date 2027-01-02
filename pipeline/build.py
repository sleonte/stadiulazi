"""Generează site-ul static din rapoartele prelucrate: șabloane Jinja2, SVG generat pe server, date deschise."""

import base64
import calendar
import copy
import csv
import hashlib
import json
import os
import re
import shutil
import unicodedata
from collections.abc import Sequence
from collections import Counter
from collections.abc import Iterable
from html import escape, unescape
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit

from jinja2 import Environment, FileSystemLoader, StrictUndefined, pass_environment
from markupsafe import Markup

from . import amprenta, cellar, cetateni, court, indexare, markdown, open_data, personal, registru_anterior, romania, serie, texts
from .themis import BACK, KEEP, PUBLIC_CASE, PUBLIC_STATE_OPEN, classify
from .cellar import window
from .countries import BY_CODE
from .ro import MONTHS_RO, date_ro
from .status import lead_case, nim_url, text_url
from .content import UNEXPLAINED_DATE, Sanctions
from .models import CASE_KIND_RO, STAGE_LABEL_RO, Case, CaseCard, CaseKind, Decision, DirectiveReport, Glossary, RegulationReport, SeriesCheck, Source, Stage, StateRecord, Summary

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
TEXTS_DIR = ROOT / "data" / "raw" / "texts"
# Unde este publicat site-ul: tipărit pe fiecare imagine de distribuit, ca cine o vede să găsească sursa.
# SITE_URL din mediu o înlocuiește.
SITE_URL = os.environ.get("SITE_URL", "https://stadiulazi.ro").rstrip("/")
# Numele site-ului și descriptorul de lângă el, scrise o singură dată: antetul, benzile imaginilor de
# distribuit, <title> și formula de citare le iau de aici.
SITE_NAME = "Stadiu la zi"
SITE_DESCRIPTOR = "Directive și proceduri UE, stat cu stat"
# Numele pe care îl desenează logotipul (templates/_logo-*.svg, D-006 B). Când SITE_NAME este altul, antetul scrie
# numele ca text, ca desenul să nu spună un nume pe care site-ul nu îl mai poartă.
LOGO_NAME = "Stadiu la zi"

# Programul verificărilor automate ale zilei (D-014): îl citește antetul fiecărei pagini, ca un script mic
# (static/stare.js) să spună cititorului dacă datele zilei au apărut și când e următoarea verificare. Orele le
# ține dispecerul (worker/dispecer.mjs, FIRST_MINUTE și LAST_MINUTE, în UTC); cronul lui verifică la :25 și :55,
# deci din 30 în 30 de minute. Se citesc de acolo, ca site-ul să nu poată spune alt program decât cel care rulează.
DISPATCHER = ROOT / "worker" / "dispecer.mjs"
CHECK_STEP = 30  # minute între două verificări
# Cât se mai așteaptă după ultima verificare până când pagina spune că datele zilei nu au fost publicate: o
# actualizare pornită la ultima verificare durează de obicei 15-50 de minute.
CHECK_GRACE = 60


def check_schedule(source: Path = DISPATCHER) -> dict:
    """Prima și ultima verificare a zilei (minute UTC de la miezul nopții), câte porniri automate are o zi și
    textul static al programului,
    în ora României (UTC+2 iarna, UTC+3 vara), pentru cititorii fără JavaScript."""
    text = source.read_text()
    minutes = {}
    for name in ("FIRST_MINUTE", "LAST_MINUTE"):
        m = re.search(rf"^export const {name} = (\d+) \* 60 \+ (\d+);$", text, re.M)
        if not m:
            raise ValueError(f"{source.name}: nu găsesc {name} în forma „H * 60 + M”")
        minutes[name] = int(m[1]) * 60 + int(m[2])
    first, last = minutes["FIRST_MINUTE"], minutes["LAST_MINUTE"]
    limit = re.search(r"^export const START_LIMIT = (\d+);$", text, re.M)
    if not limit:
        raise ValueError(f"{source.name}: nu găsesc START_LIMIT")
    # Pauza minimă dintre două porniri automate, în minute întregi: o spune pagina „Cum se actualizează”.
    pause = re.search(r"^export const PAUSE_MS = (\d+) \* 60 \* 1000;$", text, re.M)
    if not pause or not 0 < int(pause[1]) < 24 * 60:
        raise ValueError(f"{source.name}: nu găsesc PAUSE_MS în forma „M * 60 * 1000”, cu M minute între 1 și 1439")
    if not 0 <= first <= last < 24 * 60 or (last - first) % CHECK_STEP:
        raise ValueError(f"{source.name}: programul {first}-{last} nu e o serie de verificări din {CHECK_STEP} în {CHECK_STEP} de minute")

    def hhmm(minute: int) -> str:
        minute %= 24 * 60
        return f"{minute // 60:02d}:{minute % 60:02d}"

    winter = f"între {hhmm(first + 120)} și {hhmm(last + 120)} iarna"
    summer = f"între {hhmm(first + 180)} și {hhmm(last + 180)} vara"
    return {
        "first": first, "last": last, "step": CHECK_STEP, "grace": CHECK_GRACE, "starts": int(limit[1]),
        "pause": minute_ro(int(pause[1])),
        "text": f"Verificări automate zilnice la fiecare {CHECK_STEP} de minute, {winter} și {summer} (ora României).",
        "winter_first": hhmm(first + 120), "summer_first": hhmm(first + 180),
        "winter_last": hhmm(last + 120), "summer_last": hhmm(last + 180),
    }


# Ordinea de afișare în grafice și liste: întâi stadiul Comisiei cel mai avansat.
STAGE_ORDER = [
    Stage.fines, Stage.referred, Stage.reasoned_opinion, Stage.formal_notice,
    Stage.case_closed, Stage.due_no_action, Stage.not_due,
]

EURLEX_URL = re.compile(
    r"^https://eur-lex\.europa\.eu/("
    r"legal-content/RO/(TXT|ALL|NIM|LSU)/\?uri=CELEX:[0-9A-Z]+(R\([0-9]{2}\))?"  # R(01): o rectificare
    r"|legal-content/EN/TXT/\?uri=CELEX:3[0-9]{4}L[0-9]{4}"  # textul englez al unei directive fără versiune românească
    r"|RO/legal-content/glossary/[a-z-]+\.html"
    r")$"
)

# Pașii procedurii Comisiei, în ordine, pentru scara „unde este procedura”.
LADDER = [Stage.formal_notice, Stage.reasoned_opinion, Stage.referred, Stage.fines]


def stage_groups(items: list) -> list[tuple[str, list]]:
    """Stadiile (primul element al fiecărui rând) în cele două grupe ale legendelor și ale scării (D-027)."""
    return [("Situații fără procedură deschisă", [x for x in items if x[0] not in LADDER]),
            ("Stadii ale unei proceduri deschise", [x for x in items if x[0] in LADDER])]


def minute_ro(n: int) -> str:
    """'1 minut', '5 minute', '55 de minute' (aceeași regulă ca la zile)."""
    if n == 1:
        return "1 minut"
    return f"{n} minute" if 0 < n % 100 < 20 else f"{n} de minute"


def zile(n: int) -> str:
    """Numărarea în română: '1 zi', '5 zile', '20 de zile' (numerele terminate în 01-19 nu iau "de")."""
    return cate(n, "zi", "zile")


def cate(n: int, singular: str, plural: str) -> str:
    """Numărarea în română: '1 stat', '5 state', '20 de state' (numerele terminate în 01-19 nu iau "de")."""
    if n == 1:
        return f"1 {singular}"
    return f"{n} {plural}" if n == 0 or 0 < n % 100 < 20 else f"{n} de {plural}"


FEMININE_NUMBERS_RO = {2: "două", 3: "trei", 4: "patru", 5: "cinci"}


def compared_directives(n_past: int, n_undated: int, *, inline: bool = False) -> str:
    """Directivele din comparația UE27, cu cele fără dată numărate separat: „257 de directive: 244 cu termenul trecut și 13 fără dată…”.

    `inline`: enumerarea între paranteze, când fraza continuă. Fără directive nedatate: „257 de directive cu termenul trecut”.
    """
    total = cate(n_past, "directivă", "directive")
    if not n_undated:
        return f"{total} cu termenul trecut"
    dated, undated = ("una" if k == 1 else str(k) for k in (n_past - n_undated, n_undated))
    split = f"{dated} cu termenul trecut și {undated} fără dată de transpunere în EUR-Lex"
    return f"{total} ({split})" if inline else f"{total}: {split}"


def cate_nr(n: int, singular: str, plural: str) -> str:
    """cate() cu miile despărțite: '1 776 de acte'."""
    return cate(n, singular, plural).replace(str(n), nr(n), 1)


def unitate(n: int, singular: str, plural: str) -> str:
    """Ce urmează după număr în cate(), când cifra stă singură, mai mare: 61 „de directive”, 5 „directive”, 1 „directivă”."""
    return cate(n, singular, plural).split(" ", 1)[1]


def number_word_f(n: int) -> str:
    """Un număr mic în litere, la feminin („două modele”, „trei modele”); altfel cifra."""
    return FEMININE_NUMBERS_RO.get(n, str(n))


def date_short(d: date | None) -> str:
    return f"{d:%d.%m.%Y}" if d else "—"


MONTHS_ABBR_RO = ["ian", "feb", "mar", "apr", "mai", "iun", "iul", "aug", "sept", "oct", "nov", "dec"]


def date_abbr(d: date) -> str:
    """'14 dec 2023', pentru etichetele unei benzi."""
    return f"{d.day} {MONTHS_ABBR_RO[d.month - 1]} {d.year}"


def nr(n: int) -> str:
    """Miile despărțite printr-un spațiu fix, cum scrie Jurnalul Oficial sumele: '1 500 000'."""
    return f"{n:,}".replace(",", "\u00a0")


def eur(n: int) -> str:
    return f"{nr(n)}\u00a0€"


def zile_nr(n: int) -> str:
    """zile() cu miile despărțite: '1 045 de zile'."""
    return zile(n).replace(str(n), nr(n), 1)


NUMBER_WORDS_RO = ["nicio", "o", "două", "trei", "patru", "cinci", "șase", "șapte", "opt", "nouă", "zece"]


def relative_days(days: int) -> str:
    """days = azi - termenul. 'acum 12 zile', 'peste 40 de zile', 'azi'; peste un an, ani și luni."""
    if days == 0:
        return "azi"
    span = zile(abs(days)) if abs(days) <= 365 else durata(abs(days))
    return f"acum {span}" if days > 0 else f"peste {span}"


def validate_links(report: DirectiveReport, glossary: Glossary) -> None:
    """EUR-Lex blochează cererile automate, deci legăturile lui nu se pot verifica pe viu; se verifică forma lor."""
    d = report.directive
    summary_sources = d.summary.sources if d.summary else []
    note_sources = d.main_deadline_note.sources if d.main_deadline_note else []
    urls = [str(s.url) for s in [*d.sources, *summary_sources, *note_sources, *(x for o in d.other_dates for x in o.sources)]]
    urls += [str(s.url) for e in [*glossary.stages.values(), *glossary.terms.values()] for s in e.sources]
    urls += [str(s.url) for m in report.directive.milestones for s in m.sources]
    urls += [str(s.url) for st in report.statuses for s in st.sources]
    urls += [str(s.url) for a in report.delegated for s in a.sources]
    for u in urls:
        if "eur-lex.europa.eu" in u and not EURLEX_URL.match(u):
            raise ValueError(f"legătură EUR-Lex cu format greșit: {u}")


EXTERNAL_LINK = re.compile(r'<a (?=[^>]*href="https?://)(?![^>]*target=)')


def css_string(text: str) -> Markup:
    """Un șir CSS între ghilimele, sigur și într-un <style> din pagină: orice caracter special devine „\\hex ”."""
    return Markup('"' + re.sub(r"[^\w .,:;()·–-]", lambda m: f"\\{ord(m.group()):x} ", str(text)) + '"')  # noqa: S704 (numai caractere sigure și coduri hex)


def external_links_in_new_tab(page: str) -> str:
    """Legăturile care ies din site se deschid într-o filă nouă; cele din interiorul site-ului rămân în aceeași filă."""
    return EXTERNAL_LINK.sub('<a target="_blank" rel="noopener" ', page)


def distinct_acts(measures: list) -> list[tuple]:
    """(măsura, de câte ori e înregistrată) pe act, după data publicării. EUR-Lex înregistrează un act o dată
    pentru fiecare termen căruia îi servește (de ex. Ordonanța 1/2026 pentru ambele date DAC9), uneori scris
    diferit ("Hotararea" / "Hotărârea" nr. 907 pentru 2023/959); numerele păstrează fiecare înregistrare,
    lista arată actul o singură dată."""
    seen: dict[tuple, list] = {}
    for m in measures:
        key = (m.country, " ".join(_fold(m.title).split()), m.journal_number, m.journal_date)
        seen.setdefault(key, []).append(m)
    acts = [(group[0], len(group)) for group in seen.values()]
    return sorted(acts, key=lambda a: (a[0].country, a[0].journal_date or a[0].notified or date.min))


# --- Calendar: o listă datată a datelor directivei și a ce a făcut România ------------------------

ACT_DATES_SHOWN_ONE_BY_ONE = 8  # peste atâtea date de publicare, se grupează pe ani
GAP_NOTE_DAYS = 90  # rândurile mai depărtate de atât primesc între ele un "1 an și 2 luni" discret
_ROW_ORDER = {"ro-old": 0, "eu": 1, "deadline": 2, "td": 2, "ro-act": 3, "ce": 4, "court": 4, "today": 5}
DATE_KIND_RO = {
    ("adoption",): "Termen de adoptare a legilor naționale",
    ("application",): "Data de aplicare a legilor naționale",
    ("adoption", "application"): "Termen de adoptare și de aplicare a legilor naționale",
    (): "Termen de transpunere",  # EUR-Lex nu indică felul: "Date of transposition"
}


def durata(days: int) -> str:
    """Durata aproximativă, în română, a golurilor dintre rândurile calendarului: '45 de zile', '3 luni', '1 an și 2 luni'."""
    if days < 60:
        return zile(days)
    months = round(days / 30.44)
    years, months = divmod(months, 12)
    parts = ([cate(years, "an", "ani")] if years else []) + ([cate(months, "lună", "luni")] if months else [])
    return " și ".join(parts)


def relative_to_deadline(d: date, deadline: date | None) -> str:
    """Zilele exacte până la un an ('la 30 de zile după termen'); dincolo de atât, ani și luni. '' fără
    termen (o directivă pentru care Cellar nu înregistrează nicio dată de transpunere)."""
    if deadline is None:
        return ""
    n = (d - deadline).days
    if n == 0:
        return "în ziua termenului"
    span = zile(abs(n)) if abs(n) <= 365 else durata(abs(n))
    return f"la {span} după termen" if n > 0 else f"cu {span} înainte de termen"


def pages(p: str) -> str:
    """'00014-00016' -> '14–16'."""
    return re.sub(r"\s*-\s*", "–", re.sub(r"\b0+(\d)", r"\1", p))


def journal_ref(m, with_date: bool = False) -> str:
    """'Monitorul Oficial nr. 743, p. 2–16'. Numele întreg al jurnalului numai când nu este al României."""
    if not m.journal:
        return ""
    name = "Monitorul Oficial" if m.journal.startswith("Monitorul Oficial") else m.journal
    out = name
    if m.journal_number:
        out += f" nr. {m.journal_number}" if m.journal_number[:1].isdigit() else f" {m.journal_number}"
    if with_date and m.journal_date:
        out += f" din {date_ro(m.journal_date)}"
    if m.journal_pages:
        out += f", p. {pages(m.journal_pages)}"
    return out


# "Ordin nr. 426/2024/115/7700/2025 al ministrului ..." -> numele "Ordin nr. 426/2024/115/7700/2025"
ACT_NAME = re.compile(r"^(.{0,80}?\bnr\.?\s*[\d.]+(?:\s*/\s*[\d.]+)*)\s*(.*)$", re.S)


def split_act_title(title: str) -> tuple[str, str]:
    """(numele și numărul actului, restul titlului oficial); ("", title) când nu există număr."""
    m = ACT_NAME.match(" ".join(title.split()))
    return (m.group(1).rstrip(" ,"), m.group(2)) if m else ("", title)


def _act_item(m, deadline: date | None) -> dict:
    meta = [journal_ref(m)] if m.journal else []
    if not m.journal_date:
        meta.append("EUR-Lex nu indică data publicării")
    if m.notified:
        meta.append(f"notificat Comisiei la {date_short(m.notified)}")
    if deadline and m.journal_date:
        meta.append(relative_to_deadline(m.journal_date, deadline))
    elif deadline and m.notified:
        meta.append(f"notificarea {relative_to_deadline(m.notified, deadline)}")
    name, rest = split_act_title(m.title)
    return {"title": name or rest, "rest": rest if name else "", "meta": [x for x in meta if x], "when": None}


# Termenele eșalonate primesc fiecare câte o procedură, iar Comisia spune care în titlul procedurii
# ("…ETS – second transposition deadline, by Romania"). Verificat la 2026-10-05: 2023/959 și 2023/2226.
CASE_DEADLINE = re.compile(r"\b(first|second|third)\s+(?:transposition\s+)?deadline", re.I)
ORDINAL_RO = {"first": "primul", "second": "al doilea", "third": "al treilea"}


def case_deadline(case) -> str:
    """'privind al doilea termen de transpunere' când titlul procedurii spune care termen; altfel ''."""
    m = CASE_DEADLINE.search(case.title)
    return f"privind {ORDINAL_RO[m.group(1).lower()]} termen de transpunere" if m else ""


def earlier_closed_cases(ro, deadline) -> list:
    """Procedurile închise ale României care nu dau stadiul arătat (status.lead_case): în cronologie, fiecare
    stă într-un sertar al ei, la sfârșit (D-005); o clasare care dă stadiul rămâne pe axa principală."""
    lead = lead_case(ro.cases, deadline)
    return [c for c in ro.cases if not c.active and c is not lead and c.decisions]


def court_title(cr, court_case) -> str:
    """„Hotărârea …” pentru o hotărâre (CJ), „Ordonanța …” pentru o ordonanță (CO) sau comunicarea unei decizii
    nepublicate (CB, de obicei radierea), ca pe pagina regulamentului."""
    return f"{'Hotărârea' if cr.kind == 'judgment' else 'Ordonanța'} Curții de Justiție, cauza {court_case}"


def stage_decision(dec) -> bool:
    """Decizia este chiar trecerea în stadiul ei (punere în întârziere, aviz motivat, sesizare, clasare), deci eticheta
    ei poate trimite la definiția stadiului. Nu și o retragere a acțiunii, o amânare sau o ajustare a sancțiunilor:
    acolo stadiul este cel în care rămâne sau revine procedura și se arată separat."""
    return dec.label_ro.split()[0] in {"Punere", "Aviz", "Sesizarea", "Clasarea", "A", "Scrisoare"}


def case_events(case) -> list[dict]:
    """Deciziile unei proceduri și deciziile Curții din ea, în ordinea datelor, pentru sertarul ei."""
    out = []
    for dec in case.decisions:
        out.append({"date": dec.date, "kind": "ce", "stage": dec.stage, "title": dec.label_ro, "stage_decision": stage_decision(dec), "stage_label": STAGE_LABEL_RO[dec.stage],
                    "closed_end": not case.active and dec is case.decisions[-1],
                    "court_case": dec.court_case, "court_url": dec.court_url,
                    "link": (str(dec.memo_url), "comunicatul Comisiei") if dec.memo_url else None})
        if dec.court_ruling:
            cr = dec.court_ruling
            out.append({"date": cr.date, "kind": "court", "stage": None,
                        "title": court_title(cr, dec.court_case),
                        "meta": [x for x in [cr.outcome_ro, cr.ecli] if x], "points": cr.operative_ro,
                        "sanctions": cr.sanctions_ro, "link": (str(cr.sources[0].url), "textul pe EUR-Lex")})
    for e in out:
        for key, default in (("meta", []), ("points", []), ("sanctions", []), ("court_case", None), ("court_url", None),
                             ("stage_decision", False), ("stage_label", ""), ("closed_end", False)):
            e.setdefault(key, default)
    out.sort(key=lambda e: e["date"])
    return out


def note_ref(note) -> str:
    """Dispoziția care stabilește o dată, ca în cronologia directivei: trimiterea corectată când EUR-Lex induce
    în eroare, altfel articolele EUR-Lex și, când citatul vine din articolul la care ele trimit, și acela."""
    if note is None:
        return ""
    if note.quote_ref_ro:
        return note.quote_ref_ro
    cited = " și ".join(texts.article_ro(a) for a in note.articles)
    return f"{cited}, care trimite la {texts.article_ro(note.quote_article)}" if note.quote_article else cited


# Fraza care spune, fără excepții și fără etape, de când se aplică legile naționale. Data și felul ei vin din nota
# EUR-Lex; fraza doar confirmă că data privește toate legile („până la”, „cu excepția” sau o listă nu trec).
APPLIES_FROM = re.compile(
    r"(?:\(\d+\) )?Statele membre aplică (?:dispozițiile respective|respectivele dispoziții|măsurile respective"
    r"|respectivele măsuri|actele respective|respectivele acte|aceste (?:dispoziții|măsuri|acte)) "
    r"(?:de la|începând (?:cu|de la)) (\d{1,2} \w+ \d{4})\.")


def quick_dates(report: DirectiveReport, ro) -> list[dict]:
    """Datele de sub stadiul României, până la 820 px (D-034), numai cât termenul principal e în viitor: adoptarea și
    aplicarea, când directiva are exact aceste două date și fraza aplicării o confirmă; altfel, numai termenul.
    Fraza adoptării poate numi numai unele articole (2025/1, „articolelor 1-91, 96 și 97”): fraza aplicării trimite la
    aceleași legi („respective”), deci cele două date privesc același lucru.
    `source` None înseamnă sursa termenului principal din lista de fapte (deadline_src, în șablon)."""
    d = report.directive
    deadline = d.main_deadline
    if ro.stage != Stage.not_due or not deadline or deadline <= report.retrieved:
        return []
    notes = {n.date: n for n in d.transposition_notes}
    main = notes.get(deadline)
    others = [day for day in d.transposition_dates if day != deadline]
    if main and main.kinds == ["adoption"] and "cu excepția" not in (main.quote or "") and len(others) == 1 and others[0] > deadline:
        applies = notes.get(others[0])
        said = APPLIES_FROM.fullmatch(" ".join(applies.quote.split())) if applies and applies.quote else None
        if said and applies.kinds == ["application"] and said[1] == date_ro(others[0]):
            return [{"label": "Adoptarea legilor naționale", "prefix": "până la", "date": deadline, "source": None},
                    {"label": "Aplicarea legilor naționale", "prefix": "de la", "date": others[0],
                     # Sursa citatului, ca în cronologie: textul actului, a doua a notei când există.
                     "source": applies.sources[1] if len(applies.sources) > 1 else d.sources[0]}]
    return [{"label": "Termen pentru legile naționale", "prefix": "", "date": deadline, "source": None}]


def calendar_rows(report: DirectiveReport, ro) -> list[dict]:
    """Datele directivei (se opresc la termenul principal), actele notificate de România după data la
    care le-a publicat Monitorul Oficial, deciziile Comisiei în procedurile României privind directiva, de
    orice tip, și ziua de azi, în ordinea datelor. Procedurile închise care nu dau stadiul nu sunt pe axă:
    fiecare are sertarul ei sub cronologie (earlier_closed_cases)."""
    d, today, deadline = report.directive, report.retrieved, report.directive.main_deadline
    rows: list[dict] = []
    # Fiecare dată de transpunere înregistrată de EUR-Lex are rândul ei (nu se taie la termenul
    # principal), așa că datele directivei adaugă numai adoptarea, publicarea și intrarea în vigoare.
    transposition_labels = {"Termen de transpunere", UNEXPLAINED_DATE, *(o.label_ro for o in d.other_dates)}
    for m in d.milestones:
        if m.label_ro not in transposition_labels:
            rows.append({"date": m.date, "kind": "eu", "title": m.label_ro})
    curated = {o.date: o.label_ro for o in d.other_dates if o.label_ro != UNEXPLAINED_DATE}
    notes = {n.date: n for n in d.transposition_notes}
    for td in d.transposition_dates:
        note = notes.get(td)
        kind_label = DATE_KIND_RO[tuple(note.kinds) if note else ()]
        main = td == deadline
        title = "Termen de transpunere" if main else (curated.get(td, kind_label))
        meta = ["termenul principal" if main else "", kind_label.lower() if main and note and note.kinds else ""]
        if main and d.main_deadline_note:
            meta.append(d.main_deadline_note.label_ro)
        if note and note.quote_ref_ro:  # trimiterea EUR-Lex induce în eroare: cea corectată
            meta.append(note.quote_ref_ro)
        elif note and note.articles:
            meta.append(" și ".join(texts.article_ro(a) for a in note.articles))
        rows.append({
            "date": td, "kind": "deadline" if main else "td", "title": title[:1].upper() + title[1:],
            "meta": [x for x in meta if x],
            "quote": note.quote if note else None,
            # Citatul poate fi din actul de modificare (2024/1760, din 2026/470): sursa lui e a doua a notei.
            "quote_src": note.sources[1] if note and note.quote and len(note.sources) > 1 else None,
            "record": note.sources[0] if note else (d.sources[1] if len(d.sources) > 1 else d.sources[0]),
            "quote_ref": note_ref(note),
        })

    # Adoptarea, altfel publicarea, altfel intrarea în vigoare (Cellar nu are data semnării pentru cele
    # mai multe directive vechi urmărite printr-o procedură deschisă, de ex. 2009/147): rândul spune
    # atunci care dintre ele.
    adopted = d.signed or d.published_oj or d.in_force
    adopted_word = "adoptarea" if d.signed else "publicarea" if d.published_oj else "intrarea în vigoare a"
    acts = [(m.journal_date or m.notified, m) for m, _ in distinct_acts(ro.measures)]
    # Așezate după data publicării; un act pentru care EUR-Lex nu dă data publicării stă la data notificării.
    old_acts = [m for when, m in acts if m.journal_date and adopted and when < adopted]
    if old_acts:
        old = sorted(m.journal_date for m in old_acts)
        span = lambda a, b: f"în {a}" if a == b else f"între {a} și {b}"  # noqa: E731
        notified = sorted(m.notified.year for m in old_acts if m.notified)
        years = f"{old[0].year}–{old[-1].year}" if old[0].year != old[-1].year else str(old[0].year)
        meta = f"Publicate în Monitorul Oficial {span(old[0].year, old[-1].year)}, înainte de {adopted_word} directivei"
        if notified:
            meta += f"; România le-a notificat Comisiei pentru această directivă {span(notified[0], notified[-1])}"
        rows.append({
            "date": old[0], "date_text": years, "kind": "ro-old",
            "title": f"{cate(len(old_acts), 'act mai vechi', 'acte mai vechi')} decât directiva",
            "meta": [meta], "link": ("#masuri-RO", "Vezi lista"),
        })
    # Actele cu dată de publicare și cele pentru care EUR-Lex nu dă niciuna nu împart niciodată un rând:
    # cele din al doilea fel stau la data notificării și sunt etichetate ca notificate, nu ca publicate.
    def group_title(ms: list) -> str:
        if all(m.journal_date for m in ms):
            return f"{cate(len(ms), 'act publicat', 'acte publicate')} în Monitorul Oficial"
        if not any(m.journal_date for m in ms):
            return f"{cate(len(ms), 'act notificat', 'acte notificate')} Comisiei, fără dată de publicare în EUR-Lex"
        return f"{cate(len(ms), 'act publicat', 'acte publicate')} în Monitorul Oficial sau notificate Comisiei"

    by_date: dict[tuple[date, bool], list] = {}
    for when, m in sorted(((w, m) for w, m in acts if w and not (m.journal_date and adopted and w < adopted)), key=lambda x: x[0]):
        by_date.setdefault((when, bool(m.journal_date)), []).append(m)
    if len(by_date) > ACT_DATES_SHOWN_ONE_BY_ONE:
        by_year: dict[int, list] = {}
        for (when, _), ms in by_date.items():
            by_year.setdefault(when.year, []).extend(ms)
        for year, ms in by_year.items():
            first = min(m.journal_date or m.notified for m in ms)
            if len(ms) == 1:
                rows.append({"date": first, "kind": "ro-act", **_act_item(ms[0], deadline)})
                continue
            rows.append({
                "date": first, "date_text": str(year), "kind": "ro-act", "collapsed": True, "title": group_title(ms),
                "acts": [dict(_act_item(m, deadline), when=m.journal_date or m.notified) for m in ms],
            })
    else:
        for (when, published), ms in by_date.items():
            if len(ms) == 1:
                rows.append({"date": when, "kind": "ro-act", **_act_item(ms[0], deadline)})
                continue
            relative = relative_to_deadline(when, deadline)
            rows.append({
                "date": when, "kind": "ro-act", "title": group_title(ms),
                "meta": [relative if published else f"notificate {relative}"] if deadline else [],
                # Rândul grupului spune cât de departe e de termen; meta fiecărui act renunță atunci la asta.
                "acts": [(item := _act_item(m, deadline)) | ({"meta": item["meta"][:-1]} if deadline else {}) for m in ms],
            })

    drawn = {c.number for c in earlier_closed_cases(ro, report.directive.main_deadline)}
    for case in (c for c in ro.cases if c.number not in drawn):
        for i, dec in enumerate(case.decisions):
            # Prima decizie a procedurii îi deschide ramura și spune ce procedură este; cele următoare stau
            # pe aceeași ramură și numesc doar procedura și, când titlul Comisiei numește unul, termenul.
            about = [f"procedură pentru {CASE_KIND_RO[case.kind]}"] if i == 0 else []
            about += filter(None, [case_deadline(case)])
            rows.append({
                "date": dec.date, "kind": "ce", "stage": dec.stage, "title": dec.label_ro,
                "stage_decision": stage_decision(dec), "stage_label": STAGE_LABEL_RO[dec.stage],
                "closed_end": not case.active and i == len(case.decisions) - 1,
                "case": case.number, "case_first": i == 0, "case_url": PUBLIC_CASE.format(number=case.number),
                "case_label": "Comisia Europeană, cauza" if i == 0 else "cauza",
                "meta": [*about, *([f"Curtea de Justiție, cauza {dec.court_case}"] if dec.court_case else [])],
                "link": (str(dec.memo_url), "comunicatul Comisiei") if dec.memo_url else None,
            })
            if dec.court_ruling:
                cr = dec.court_ruling
                rows.append({
                    "date": cr.date, "kind": "court", "case": case.number,
                    "title": court_title(cr, dec.court_case),
                    "case_url": PUBLIC_CASE.format(number=case.number), "case_label": "cauza Comisiei",
                    "meta": [x for x in [cr.outcome_ro, cr.ecli] if x],
                    "points": cr.operative_ro, "sanctions": cr.sanctions_ro,
                    "link": (str(cr.sources[0].url), "textul pe EUR-Lex"),
                })

    rows.append({"date": today, "kind": "today", "title": "Azi",
                 "meta": [f"date actualizate; {relative_to_deadline(today, deadline)}" if deadline else "date actualizate"]})
    rows.sort(key=lambda r: (r["date"], _ROW_ORDER[r["kind"]]))
    for prev, row in zip([None, *rows], rows):
        for key, default in (("date_text", date_short(row["date"])), ("meta", []), ("stage", None),
                             ("acts", None), ("collapsed", False), ("link", None), ("rest", ""),
                             ("quote", None), ("quote_ref", ""), ("points", []), ("sanctions", []),
                             ("quote_src", None), ("record", None), ("case_url", None), ("case_label", ""),
                             ("stage_decision", False), ("stage_label", ""), ("closed_end", False)):
            row.setdefault(key, default)
        row["future"] = row["date"] > today
        gap = (row["date"] - prev["date"]).days if prev and prev["kind"] != "ro-old" else 0
        row["gap"] = durata(gap) if gap >= GAP_NOTE_DAYS else None
    case_branches(rows, {c.number: c.active for c in ro.cases})
    return rows


def case_branches(rows: list[dict], active: dict[str, bool]) -> None:
    """Desenează calendarul ca un arbore: datele proprii ale directivei sunt linia (culoarul 0), iar
    fiecare procedură a României se desparte din ea la prima ei decizie, pe un culoar propriu, cu
    deciziile ei și deciziile Curții. Ramura unei proceduri închise se termină la ultimul ei rând, a
    uneia deschise continuă până la "Azi". Un culoar se refolosește după ce procedura lui s-a încheiat.
    Pune pe fiecare rând `lane` (culoarul marcajului său), `lanes` (bucățile de ramură desenate în
    rând: x, jumătatea de sus, jumătatea de jos, despărțirea din linie) și `gap_lanes` (ramurile care
    trec prin nota de gol de deasupra rândului)."""
    today = next(i for i, r in enumerate(rows) if r["kind"] == "today")
    spans: dict[str, list[int]] = {}
    for i, r in enumerate(rows):
        if r.get("case"):
            spans.setdefault(r["case"], []).append(i)
    branches, lane_end = [], []  # (procedura, x, primul rând, ultimul rând); rândul până la care e ocupat fiecare culoar
    for case, idx in sorted(spans.items(), key=lambda kv: (kv[1][0], kv[0])):
        start, end = idx[0], max(idx[-1], today) if active.get(case) else idx[-1]
        x = next((k for k, e in enumerate(lane_end) if e < start), None)
        if x is None:
            x = len(lane_end)
            lane_end.append(end)
        lane_end[x] = end
        branches.append((case, x + 1, start, end))
    for i, r in enumerate(rows):
        r["lane"] = 0
        r["lanes"], r["gap_lanes"] = [], []
        for case, x, start, end in branches:
            if start <= i <= end:
                r["lanes"].append({"x": x, "top": i > start, "bottom": i < end, "fork": i == start})
            if start < i <= end:
                r["gap_lanes"].append(x)
            if r.get("case") == case:
                r["lane"] = x


def is_referral(d: Decision) -> bool:
    """O decizie de sesizare a Curții, și când registrul nu-i dă numărul cauzei; nu o amânare sau o retragere."""
    if d.withdraws_referral or (d.type_en and classify(d.type_en) == BACK):  # o amânare, și fără o sesizare înaintea ei
        return False
    return bool(d.court_case) or (
        d.label_ro.startswith("Sesizarea Curții") or d.type_en.lower().startswith("referral to"))


def withdrawal(case, referral):
    """Decizia care retrage această sesizare de la Curte ("Desistare"), dacă una îi urmează înainte de
    sesizarea următoare. Registrul nu dă retragerii un număr al Curții; numărul cauzei rămâne pe sesizare."""
    i = next((i for i, d in enumerate(case.decisions) if d is referral), None)
    if i is None:
        raise ValueError(f"withdrawal(): sesizarea nu este o decizie a cauzei {case.number}")
    after = case.decisions[i + 1:]
    for d in after:
        if d.withdraws_referral:
            return d
        if is_referral(d):  # și una fără număr: retragerea de după ea nu e a acestei cauze
            return None
    return None


def court_cell(status) -> str:
    """'C-109/22:2023-12-14:hotarare C-389/26::' (nicio decizie publicată) pentru CSV-uri, cu felul deciziei
    în codul publicat (open_data.CODE_RO)."""
    out = []
    for c in status.cases:
        for d in c.decisions:
            if d.court_case:
                r = d.court_ruling
                out.append(f"{d.court_case}:{r.date.isoformat() if r else ''}:{open_data.field_code(r, 'kind') if r else ''}")
    return " ".join(out)


def write_open_data(report: DirectiveReport, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    celex = report.directive.celex
    (out / f"{celex}.json").write_text(open_data.dumps(report))  # numele câmpurilor și codurile, românești (open_data.py)
    with (out / f"{celex}.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "celex", "stat", "stadiu", "stadiu_ro", "tip_procedura", "data_deciziei", "cauze", "cauze_deschise",
            "zile_fata_de_termen", "masuri_notificate", "data_reper", "masuri_publicate_de_la_data_reper",
            "masuri_fara_data_publicarii", "decizii_curte", "surse",
            "preluat_la", "registru_preluat_la",
        ])
        for s in report.statuses:
            w.writerow([
                celex, s.country, open_data.field_code(s, "stage"), s.stage_label_ro, open_data.field_code(s, "stage_kind") or "",
                s.stage_date.isoformat() if s.stage_date else "",
                " ".join(c.number for c in s.cases), " ".join(c.number for c in s.cases if c.active),
                "" if s.days_from_deadline is None else s.days_from_deadline,
                len(s.measures),
                (report.directive.signed or report.directive.in_force or "") if s.measures_after_directive is not None else "",
                "" if s.measures_after_directive is None else s.measures_after_directive, s.measures_undated, court_cell(s),
                " ".join(str(x.url) for x in s.sources), min(report.act_day, report.measures_day).isoformat(), report.register_day.isoformat(),
            ])


# Coloanele matricei: întâi România, fixată, apoi ordinea protocolară oficială a UE.
PROTOCOL_ORDER = [
    "BE", "BG", "CZ", "DK", "DE", "EE", "IE", "EL", "ES", "FR", "HR", "IT", "CY", "LV",
    "LT", "LU", "HU", "MT", "NL", "AT", "PL", "PT", "RO", "SI", "SK", "FI", "SE",
]
MATRIX_ORDER = ["RO", *(c for c in PROTOCOL_ORDER if c != "RO")]

# Harta cu pătrate a celor 27 de state (coloană, rând): o cartogramă pe grilă, cam acolo unde este
# fiecare stat, ca un cititor să găsească România și vecinii ei fără o listă. Fiecare stat are un
# pătrat; niciun stat nu e mai mare.
TILE_MAP = {
    "SE": (4, 0), "FI": (5, 0),
    "IE": (0, 1), "DK": (3, 1), "EE": (5, 1),
    "NL": (2, 2), "DE": (3, 2), "PL": (4, 2), "LV": (5, 2),
    "BE": (2, 3), "CZ": (3, 3), "SK": (4, 3), "LT": (5, 3),
    "FR": (1, 4), "LU": (2, 4), "AT": (3, 4), "HU": (4, 4), "RO": (5, 4),
    "PT": (0, 5), "ES": (1, 5), "IT": (2, 5), "SI": (3, 5), "HR": (4, 5), "BG": (5, 5),
    "MT": (2, 6), "EL": (5, 6), "CY": (6, 6),
}
if sorted(TILE_MAP) != sorted(PROTOCOL_ORDER):  # nu assert: python -O l-ar sări
    raise AssertionError("TILE_MAP și PROTOCOL_ORDER nu au aceleași state")

# O decizie a Comisiei atât de recentă păstrează un semn "nou" pe pătratul directivei și pe cel al hărții.
RECENT_DAYS = 30

OPEN_STAGES = {Stage.formal_notice, Stage.reasoned_opinion, Stage.referred, Stage.fines}

# Cât de departe a ajuns procedura Comisiei pentru un stat, pentru „România față de cele mai multe state”.
# Lipsa unei proceduri deschise (termen netrecut, trecut fără procedură sau procedură închisă) contează ca 0.
SEVERITY = {
    Stage.not_due: 0, Stage.due_no_action: 0, Stage.case_closed: 0,
    Stage.formal_notice: 1, Stage.reasoned_opinion: 2, Stage.referred: 3, Stage.fines: 4,
}


# --- Prima pagină: banda stadiilor și cele 27 de state -----------------------------------------------
# Numerele României pe stadii (banda, folosită și de /presa/ și de infografice) și comparația cu
# celelalte state („România în UE”).

# Ordinea procedurală, de la termen neîmplinit până la Curte: cum parcurge cititorul banda și barele statelor.
WAFFLE_ORDER = [
    Stage.not_due, Stage.due_no_action, Stage.case_closed,
    Stage.formal_notice, Stage.reasoned_opinion, Stage.referred, Stage.fines,
]

NEXT_DEADLINES = 5
NO_AREA = "Fără domeniu înregistrat"


def _ro(report: DirectiveReport):
    return next(s for s in report.statuses if s.country == "RO")


def state_bars(rows: list[dict], names: dict[str, str]) -> list[dict]:
    """Cele 27 de state în MATRIX_ORDER (întâi România): numerele pe stadii pentru directivele al căror
    termen a trecut sau care nu au dată de transpunere în Cellar (decizia proprietarului din 2026-11-21),
    procedurile deschise dintre ele și stadiile, în ordinea procedurală. Directivele cu termenul
    încă netrecut sunt lăsate deoparte: sunt aceleași pentru fiecare stat."""
    past = [r for r in rows if r["due"] != "future"]
    out = []
    for i, code in enumerate(MATRIX_ORDER):
        counts = Counter(r["cells"][i].stage for r in past)
        out.append({
            "code": code, "name": names[code],
            "open": sum(counts[st] for st in OPEN_STAGES),
            "summary": "; ".join(f"{STAGE_LABEL_RO[st]} {counts[st]}" for st in WAFFLE_ORDER if counts[st]),
            "stages": [(STAGE_LABEL_RO[st], counts[st]) for st in WAFFLE_ORDER if counts[st]],  # lista de pe telefon (D-002)
        })
    return out


# „România în UE” (etapa 3, SPECIFICAȚIE, „Comparație și semantică”): graficul pornește de la aceste state,
# plus statul ales; statul comparat implicit este Bulgaria. Toate cele 27 rămân în tabelul de sub grafic.
CHART_BASE = ("RO", "DE", "PL", "ES", "DK")
PEER_DEFAULT = "BG"
CHART_STEP = 25


def axis_end(top: int) -> int:
    """Capătul axei: primul multiplu de CHART_STEP care cuprinde cea mai mare valoare (cel puțin CHART_STEP)."""
    return max(CHART_STEP, -(-top // CHART_STEP) * CHART_STEP)


def compare_chart(states: list[dict]) -> dict:
    """Barele celor 27 de state (directive cu procedură deschisă, aceeași măsură ca tabelul), în ordinea tabelului:
    România, apoi ordinea protocolară, nu după valoare (D-031). Statul ales apare la locul lui, iar numele din nota
    graficului se iau din barele vizibile, în aceeași ordine. Axa merge până la primul multiplu de CHART_STEP care
    cuprinde cea mai mare valoare."""
    axis = axis_end(max(s["open"] for s in states))
    return {
        "axis": axis, "ticks": list(range(0, axis + 1, CHART_STEP)),
        "bars": [{"code": s["code"], "name": s["name"], "open": s["open"], "width": round(100 * s["open"] / axis, 2),
                  "base": s["code"] in CHART_BASE} for s in states],
        # Numele barelor arătate la construire; static/acasa.js reface aceeași frază pentru alt stat ales.
        "names": _si([s["name"] + (" (statul ales)" if s["code"] == PEER_DEFAULT else "")
                      for s in states if s["code"] in (*CHART_BASE, PEER_DEFAULT)]),
        "peers": sorted((s for s in states if s["code"] != "RO"), key=lambda s: _fold(s["name"])),
        "peer": next(s for s in states if s["code"] == PEER_DEFAULT),
    }


# --- Pagina Sancțiuni: ce a decis Curtea că trebuie să plătească România ---------------------------
# Fiecare cifră vine din dispozitivul unei hotărâri (court.parse_sanctions) sau din
# content/sanctiuni.yaml, cu sursa ei; aici nu se înmulțește nimic.

OFFICIAL_NUMBER = re.compile(
    r"^Directiva(?: delegată| de punere în aplicare)?\s+(?:\((?:UE|UE, Euratom)\)\s+)?\d{2,4}/\d+(?:/(?:CEE|CE|UE|Euratom))?")
# Directivele fără versiune românească (abrogate înainte de 2007) au titlul în engleză: „Council Directive 75/442/EEC”.
EN_SUFFIX = {"EEC": "CEE", "EC": "CE", "EU": "UE", "Euratom": "Euratom"}
# Directivele dinainte de 1993 al căror titlu românesc din Cellar nu are numărul („Directiva Consiliului din 21 mai
# 1991 …”), cu sufixul verificat în titlul lor oficial din EUR-Lex („91/271/EEC”), la 5 decembrie 2026. Sufixul nu se
# deduce din an (o directivă Euratom din aceeași perioadă are /Euratom): una nouă rămâne cu numărul neutru până
# când e verificată și adăugată aici.
VERIFIED_CEE = {"31977L0249", "31985L0337", "31989L0665", "31991L0271", "31991L0628", "31991L0676", "31991L0689"}


def official_number(d) -> str:
    """Numărul directivei în forma oficială românească, cea din Jurnalul Oficial, din legislația română și din
    căutările oamenilor: „Directiva 92/43/CEE”, „Directiva 2004/38/CE”, „Directiva (UE) 2022/2555”, „Directiva
    delegată (UE) 2023/1437”. Numai forme atestate: din titlul oficial românesc; din titlul englezesc, cu sufixul în
    română (EEC devine CEE), când doar acela există; pentru o directivă veche al cărei titlu românesc nu are numărul,
    sufixul verificat în VERIFIED_CEE. Altfel numărul neutru („Directiva 2009/103”), fără sufix ghicit."""
    title = d.title_ro.replace("\u00a0", " ")
    m = OFFICIAL_NUMBER.match(title)
    if m:
        return m.group(0)
    year = int(d.celex[1:5])
    own = d.number[2:] if year < 1999 else d.number  # numărul actului însuși, cum îl scrie titlul: 75/442, 2004/38
    if d.title_in_english:
        # numai citarea propriului număr, la începutul titlului („Council Directive 75/442/EEC of …”), nu a actului
        # modificat („… amending Directive 2000/53/EC”)
        en = re.match(rf"^(?:\w+ )*?Directive\s+{re.escape(own)}/(EEC|EC|EU|Euratom)\b", title)
        if en:
            return f"Directiva {own}/{EN_SUFFIX[en.group(1)]}"
    elif d.celex in VERIFIED_CEE:
        return f"Directiva {own}/CEE"  # 91/271/CEE, nu 1991/271
    return f"Directiva {d.number}"


def genitive_lower(official: str) -> str:
    """„Directiva 92/43/CEE” -> „directivei 92/43/CEE”, „Directiva delegată (UE) 2023/1437” -> „directivei delegate
    (UE) 2023/1437”: forma oficială după un substantiv („Pagina …”)."""
    out = official.replace("Directiva delegată", "directivei delegate", 1)
    out = out.replace("Directiva de punere în aplicare", "directivei de punere în aplicare", 1)
    return out.replace("Directiva", "directivei", 1)


def official_short(d) -> str:
    """Forma oficială fără cuvântul „Directiva”, pentru textele care îl scriu deja: „92/43/CEE”, „(UE) 2022/2555”,
    „delegată (UE) 2023/1437” (deci „Directiva {official_short}” reface forma întreagă)."""
    return official_number(d).removeprefix("Directiva ")


# Titlul unui rând al cronologiei pentru o decizie a Comisiei: denumirea ei oficială, ca acțiune a Comisiei
# („Aviz motivat suplimentar” -> „Comisia a decis emiterea avizului motivat suplimentar”). O denumire necunoscută
# rămâne cum o scrie registrul.
DECISION_ACT_RO = {
    "Punere în întârziere": "punerea în întârziere",
    "Punere în întârziere suplimentară": "punerea în întârziere suplimentară",
    "A doua punere în întârziere suplimentară": "a doua punere în întârziere suplimentară",
    "A treia punere în întârziere suplimentară": "a treia punere în întârziere suplimentară",
    "Aviz motivat": "emiterea avizului motivat",
    "Aviz motivat suplimentar": "emiterea avizului motivat suplimentar",
    "Sesizarea Curții": "sesizarea Curții",
    "Clasarea cauzei": "clasarea cauzei",
}
ORDINAL_TIME_RO = {2: "a doua oară", 3: "a treia oară"}
ORDINAL_RULING_RO = {1: "prima", 2: "a doua", 3: "a treia"}


def road_decision_title(dec, referrals_before: int) -> str:
    base, _, art = dec.label_ro.removesuffix(" + Comunicat de presă").partition(", ")
    act = DECISION_ACT_RO.get(base)
    if act is None:
        return f"Decizia Comisiei: {dec.label_ro}"
    if base == "Sesizarea Curții" and referrals_before:
        act += " " + ORDINAL_TIME_RO.get(referrals_before + 1, "din nou")
    elif "260 TFUE" in art and "punere" in base.lower():
        act += " în temeiul art. 260 TFUE"
    return f"Comisia a decis {act}"


def _proof(label: str, url, retrieved: date, feminine: bool = True) -> dict:
    """O dovadă pe un rând: legătura și ziua ei; „Preluată” pentru o hotărâre, „Preluat” pentru registru."""
    return {"label": label, "url": str(url), "when": f"{'Preluată' if feminine else 'Preluat'} la {date_short(retrieved)}"}


def ruling_proof(cc: str, cr, points: str | None = None) -> dict:
    src = cr.sources[0]
    return _proof(f"Hotărârea {cc}" + (f", {points}" if points else ""), src.url, src.retrieved)


def dispositive_points(points: list[int]) -> str:
    """„dispozitivul, punctul 2”, „dispozitivul, punctele 2 și 3”."""
    if not points:
        return "dispozitivul"
    return f"dispozitivul, {'punctul' if len(points) == 1 else 'punctele'} " + " și ".join(map(str, points))


def _road(case, entry, directive, rulings: dict, register: dict, points: list[int]) -> list[dict]:
    """Cronologia cauzei (R7): termenul, fiecare decizie a Comisiei din registru (și cele suplimentare), ziua
    introducerii fiecărei acțiuni la Curte, hotărârile, reperele consemnate în hotărâri și plățile cu sursă.
    Fiecare rând își are dovezile, fiecare cu ziua ei (R8); `rulings` sunt hotărârile fișei, după numărul cauzei."""

    def cited(note, where: str, required: bool = False) -> list[dict]:
        # Un reper scris de mână are sursa lui: hotărârea fișei și punctul care îl consemnează.
        if note is None or (note.ruling is None and not note.points and not required):
            return []
        if note.ruling is None or not note.points:
            raise ValueError(f"content/sanctiuni.yaml: {entry.court_case}, {where}: trebuie ruling și points")
        if note.ruling not in rulings:
            raise ValueError(f"content/sanctiuni.yaml: {entry.court_case}, {where}: {note.ruling} nu este o hotărâre a acestei fișe")
        day = date.fromisoformat(where) if re.fullmatch(r"\d{4}-\d\d-\d\d", where) else note.date
        if day and rulings[note.ruling].date < day:
            raise ValueError(f"content/sanctiuni.yaml: {entry.court_case}, {where}: hotărârea {note.ruling} este mai veche decât reperul")
        return [ruling_proof(note.ruling, rulings[note.ruling], note.points)]

    rows = []
    if entry.deadline:
        dl = entry.deadline
        if dl.date is None or not dl.title:
            raise ValueError(f"content/sanctiuni.yaml: {entry.court_case}: termenul are nevoie de date și title")
        rows.append({"date": dl.date, "kind": "term", "title": dl.title, "meta": dl.meta, "proofs": cited(dl, "termenul", required=True)})
    elif directive.main_deadline:
        note = next((n for n in directive.transposition_notes if n.date == directive.main_deadline), None)
        proofs = []
        if note and note.articles:
            src = note.sources[-1]
            proofs = [_proof(f"{official_number(directive)}, {texts.article_ro(note.articles[0])}", src.url, src.retrieved)]
        rows.append({"date": directive.main_deadline, "kind": "term", "title": "Termenul de transpunere", "meta": "", "proofs": proofs})
    referrals = 0
    for dec in case.decisions:
        note = entry.road.get(dec.date)
        rows.append({"date": dec.date, "kind": "ce", "stage": dec.stage, "title": road_decision_title(dec, referrals),
                     "meta": note.meta if note else "", "proofs": [*cited(note, str(dec.date)), register]})
        if "Sesizarea" in dec.label_ro:
            referrals += 1
    judged = [(cc, cr) for cc, cr in rulings.items()]
    for i, (cc, cr) in enumerate(sorted(judged, key=lambda x: x[1].date), start=1):
        note = entry.road.get(cr.date)
        if note and note.ruling and note.ruling != cc:
            cited(note, str(cr.date))  # o hotărâre care nu este a fișei oprește construirea
            raise ValueError(f"content/sanctiuni.yaml: {entry.court_case}, {cr.date}: rândul hotărârii {cc} trimite la {note.ruling}")
        nth = f"{ORDINAL_RULING_RO.get(i, '')} hotărâre" if len(judged) > 1 else "hotărârea"
        title = (f"Curtea a pronunțat {nth} · {cc}" if cr.kind == "judgment"
                 else f"Curtea a emis o ordonanță · {cc}")
        where = note.points if note and note.points else dispositive_points(points if cr.sanctions else [])
        rows.append({"date": cr.date, "kind": "judgment", "heavy": bool(cr.sanctions), "title": title,
                     "meta": note.meta if note else "", "proofs": [ruling_proof(cc, cr, where)], "court_case": cc,
                     "short_ro": note.short_ro if note else None})
    for cc, day in entry.filed.items():
        if cc not in rulings:
            raise ValueError(f"content/sanctiuni.yaml: {entry.court_case}, filed: {cc} nu este o hotărâre a acestei fișe")
        rows.append({"date": day, "kind": "action", "title": f"Acțiunea a fost introdusă la Curte · {cc}", "meta": "",
                     "proofs": [ruling_proof(cc, rulings[cc], "partea introductivă")], "court_case": cc})
    for fact in entry.facts:
        if fact.date is None or not fact.title:
            raise ValueError(f"content/sanctiuni.yaml: {entry.court_case}: un reper are nevoie de date și title")
        rows.append({"date": fact.date, "kind": "fact", "title": fact.title, "meta": fact.meta,
                     "proofs": cited(fact, str(fact.date), required=True), "short_ro": fact.short_ro})
    for pay in entry.payments:
        rows.append({"date": pay.date, "kind": "pay", "title": f"{pay.what_ro} de {eur(pay.amount_eur)}", "meta": "",
                     "proofs": [payment_proof(pay)]})
    # În ordine cronologică (o plată poate veni înaintea clasării: C-549/18, plătită la 10.12.2020, clasată la
    # 9.06.2021). Sortarea e stabilă: la aceeași dată rămâne ordinea de mai sus, deci rânduri distincte.
    rows.sort(key=lambda r: r["date"])
    return rows


def sanctions_about(sanc: dict) -> str:
    """Descrierea planșei Sancțiuni (galeria, distribuirea; D-022, F6): sumele forfetare și penalitățile din fișe,
    deschise sau nu, fiecare cu cauza ei, iar pentru penalitate, totalul negăsit."""
    lumps = [f"{eur(x.amount_eur)} în cauza {sh['court_case']}" for sh in sanc["sheets"] for x in sh["lumps"]]
    pens = [f"{eur(x.amount_eur)} {penalty_per(x)} în cauza {sh['court_case']}" for sh in sanc["sheets"] for x in sh["penalties"]]
    said = []
    if lumps:
        said.append(f"{'Suma forfetară' if len(lumps) == 1 else 'Sumele forfetare'} stabilite de Curtea de Justiție: {_si(lumps)}")
    if pens:
        said.append(f"{'penalitatea' if lumps else 'Penalitatea'} de {_si(pens)}, al cărei total nu l-am găsit în sursele consultate")
    return "; ".join(said).replace("Suma forfetară stabilite", "Suma forfetară stabilită") + "." if said else (
        "Hotărârile Curții de Justiție în cauzele privind directivele urmărite.")


def judgments_text(n: int) -> str:
    return "o hotărâre" if n == 1 else f"{NUMBER_WORDS_RO[n] if n <= 10 else n} hotărâri"


def lump_counts(sanc: dict) -> tuple[int, int]:
    """(sume forfetare, hotărârile care le stabilesc): o hotărâre poate avea mai multe sume, iar alta, numai penalități."""
    lumps = [len(sh["lumps"]) for sh in sanc["sheets"] if sh["lumps"]]
    return sum(lumps), len(lumps)


def lump_line(sanc: dict) -> str:
    k, n = lump_counts(sanc)
    where = "într-o hotărâre" if n == 1 else f"în {judgments_text(n)}"
    return "" if not k else f"sumă forfetară stabilită {where}" if k == 1 else f"sume forfetare stabilite {where}"


def sanctions_short(sanc: dict) -> str:
    """Descrierea din galerie (D-028), fără sume; cele pe cauză rămân în fișă. Numai cu penalități: rata și unitatea ei."""
    k, lumps = lump_counts(sanc)
    pens = sum(len(sh["penalties"]) for sh in sanc["sheets"])
    if not lumps:
        return sanctions_about(sanc)
    said = (f"O hotărâre stabilește {'o sumă forfetară' if k == 1 else (NUMBER_WORDS_RO[k] if k <= 10 else cate(k, '', '').strip()) + ' sume forfetare'}." if lumps == 1 else
            f"{judgments_text(lumps).capitalize()} stabilesc sume forfetare.")
    if pens:
        said += (" Penalitatea se adaugă separat. Totalul penalității nu apare" if pens == 1 else
                 " Penalitățile se adaugă separat. Totalul lor nu apare") + " în sursele consultate."
    return said


def payment_proof(pay) -> dict:
    """Sursa unei plăți: legătura, ziua publicării sursei, când o are (fixă, deci în amprentă), și ziua verificării."""
    proof = {"label": pay.source.label, "url": str(pay.source.url), "when": f"Verificat la {date_short(pay.checked)}"}
    if pay.published:
        proof["fixed"] = f"Articol din {date_short(pay.published)}"
    return proof


def entry_checked(entry) -> date:
    """Ziua ultimei căutări consemnate a unei plăți: niciodată ziua rulării, care s-ar muta singură."""
    if entry.checked is None:
        raise ValueError(f"content/sanctiuni.yaml: {entry.court_case} nu are ziua verificării (checked)")
    return max([entry.checked, *(p.checked for p in entry.payments if p.kind != "request")])


def _links(sources: list, rows_from: int | None = None) -> str:
    """'Legături: <denumire> (<url>) · ...', o dată fiecare adresă, în ordinea surselor; denumirea spune ce
    este adresa (prima, a Cellar, duce la punctul de interogare, nu la o pagină cu cifra). De la `rows_from` adrese
    în sus, fiecare stă pe rândul ei."""
    seen = dict.fromkeys(str(_get(s, "url")) for s in sources)
    named = {str(_get(s, "url")): _get(s, "label") for s in reversed(sources)}
    if rows_from and len(seen) >= rows_from:
        return "\n".join(["Legături:", *(f"• {named[u]} ({u})" for u in seen)])
    return f"{'Legături' if len(seen) > 1 else 'Legătura'}: {' · '.join(f'{named[u]} ({u})' for u in seen)}"


def penalty_per(x) -> str:
    """Unitatea de calcul a penalității, cu cuvintele dispozitivului: 'pe depozit de deșeuri și pe zi de întârziere'
    (C-109/22, punctul 2). Nu „pe depozit rămas deschis”: dispozitivul nu o spune; motivarea (punctul 70) leagă
    unitatea de progresele în închiderea depozitelor, iar fișa o explică separat, din `content/sanctiuni.yaml`."""
    day = "pe zi de întârziere" if re.search(r"\bpe zi de întârziere\b", x.text_ro) else "pe zi"
    return f"pe {x.unit_ro} și {day}" if x.unit_ro else day


def unit_short(x, running: dict | None) -> str:
    return (running or {}).get("unit_short_ro") or (x.unit_ro or "").split(" ")[0] or "unitate"


def sanction_states_sentence(n_with: int, ro_n: int) -> str:
    """Câte dintre cele 27 de state au o procedură de sancționare deschisă privind o directivă urmărită,
    România alături de celelalte.

    Propoziția paginii Sancțiuni, pe care pagina Pentru presă o citează din contextul acelei pagini. `n_with`
    numără statele cu cel puțin una, România printre ele când `ro_n` nu este zero. `ro_n` este numărul
    procedurilor României, nu al directivelor ei aflate în acest stadiu: o procedură poate fi încadrată la
    mai multe directive urmărite.
    """
    kind = "procedură de sancționare deschisă (art. 260 alin. (2) TFUE) la directivele urmărite"
    if not n_with:
        return f"Niciunul dintre cele 27 de state nu are o {kind}."
    if not ro_n:
        many = "Un singur stat are cel puțin o" if n_with == 1 else f"{cate(n_with, 'stat', 'state')} au cel puțin câte o"
        return f"{many} {kind}; România nu are niciuna."
    ro = "o procedură" if ro_n == 1 else f"{cate(ro_n, 'procedură', 'proceduri')}"
    others = n_with - 1
    if not others:
        said = f"Numai România are cel puțin o {kind}."
    else:
        said = f"România și încă {'un stat' if others == 1 else cate(others, 'stat', 'state')} au cel puțin câte o {kind}."
    return f"{said} Pentru România, registrul arată {ro}."


# Limita penalității, cu cuvintele dispozitivului: „executarea completă a Hotărârii din 18 octombrie 2018,
# Comisia/România (C-301/17, EU:C:2018:846)”. Pe pagină, fără numele părților și ECLI, cu numărul cauzei.
UNTIL_RULING = re.compile(r"^executarea (?P<full>completă )?a Hotărârii din (?P<day>\d{1,2} \w+ \d{4}),[^()]*\((?P<cc>C-\d+/\d+)")
UNKNOWN_TOTAL_RO = "Totalul penalității nu l-am găsit în sursele consultate."


def penalty_applies(pen, cr) -> dict:
    """Perioada unei penalități, din dispozitiv: de la ce dată și până la ce, în trei forme (fișa, primul ecran,
    textul de citat). Nimic nu se deduce: o limită pe care tiparul nu o recunoaște se arată cuvânt cu cuvânt."""
    start = pen.from_date or cr.date
    m = UNTIL_RULING.match(pen.until_ro or "")
    # Numărul cauzei nu se rupe pe două rânduri (C-301/17): pe pagină, într-un <span class="nw">.
    nw = Markup('<span class="nw">{}</span>').format
    if m:
        act = f"executarea {m['full'] or ''}a hotărârii"
        until, short = Markup("{} din {}, cauza {}").format(act, m["day"], nw(m["cc"])), Markup("{} {}").format(act, nw(m["cc"]))
        cite = f"{act} din {m['day']}, în cauza {m['cc']}"
    else:
        until = short = cite = pen.until_ro
    since = "de la pronunțare" if start == cr.date else f"de la {date_ro(start)}"
    if not until:  # dispozitivul nu spune o limită: nici pagina
        return {"from": start, "until": None, "board": f"Din {date_ro(start)}.", "box": f"Din {date_ro(start)}.", "short": f"De la {date_ro(start)}.", "cite": since}
    board = (f"Din {date_ro(start)}, până la {act} {m['cc']} din {m['day']}." if m else
             Markup("Din {}, până la {}.").format(date_ro(start), until))
    return {"from": start, "until": until, "board": board, "box": Markup("Din {}, până la {}.").format(date_ro(start), until),
            "short": Markup("De la {}, până la {}.").format(date_ro(start), short), "cite": f"{since} până la {cite}"}


def cite_ruling(entry, cr, dispositive: list[dict], anchor: str) -> dict:
    """Textul de citat al unei hotărâri (secțiunea „Citează”): o propoziție din cifrele dispozitivului, sursa cu
    ziua preluării și adresa fișei. Același text pe pagină și în butonul de copiere."""
    parts = []
    for d in sorted(dispositive, key=lambda d: d["sanction"].kind != "lump_sum"):
        x = d["sanction"]
        if x.kind == "lump_sum":
            parts.append(f"o sumă forfetară de {eur(x.amount_eur)}")
        else:
            parts.append(f"o penalitate de {eur(x.amount_eur)} {penalty_per(x)}, {penalty_applies(x, cr)['cite']}")
    pens = any(d["sanction"].kind == "penalty" for d in dispositive)
    text = (f"În hotărârea din {date_ro(cr.date)}, în cauza {entry.court_case}, Curtea de Justiție a Uniunii Europene "
            f"a obligat România să plătească Comisiei Europene {' și '.join(parts)}." + (f" {UNKNOWN_TOTAL_RO}" if pens else ""))
    src = cr.sources[0]
    where = dispositive_points([d["point"] for d in dispositive])
    source_line = f"Sursa este EUR-Lex, hotărârea {entry.court_case}, {where}, preluată la {date_short(src.retrieved)}. {src.url}"
    link_line = f"Fișa hotărârii la {SITE_URL}/sanctiuni/#{anchor}"
    return {"text": text, "where": where, "url": str(src.url), "retrieved": src.retrieved,
            "to_copy": "\n".join([text, source_line, link_line])}


def sanctions_context(reports: list[DirectiveReport], areas: dict[str, str], sanctions: Sanctions) -> dict:
    today = max(r.retrieved for r in reports)
    by_celex = {r.directive.celex: r for r in reports}
    register_url = str(sanctions.register_source.url)
    sheets, lump_total, judgments, penalties = [], 0, [], []
    for entry in sanctions.cases:
        report = by_celex.get(entry.celex)
        if report is None:
            raise ValueError(f"content/sanctiuni.yaml: {entry.celex} nu este o directivă urmărită")
        ro = _ro(report)
        case = next((c for c in ro.cases if c.number == entry.case), None)
        if case is None:
            raise ValueError(f"content/sanctiuni.yaml: {entry.case} nu este printre procedurile României privind {entry.celex}")
        dec = next((d for d in case.decisions if d.court_case == entry.court_case), None)
        if dec is None or dec.court_ruling is None or not dec.court_ruling.sanctions:
            raise ValueError(f"content/sanctiuni.yaml: nicio hotărâre cu sume pentru {entry.court_case} în datele rulării")
        cr = dec.court_ruling
        lumps = [x for x in cr.sanctions if x.kind == "lump_sum"]
        pens = [x for x in cr.sanctions if x.kind == "penalty"]
        lump_total += sum(x.amount_eur for x in lumps)
        running = None
        if pens and case.active:
            running = {**(entry.running or {}), "rate": pens[0], "from": pens[0].from_date or cr.date,
                       "unit_short_ro": unit_short(pens[0], entry.running), "per_ro": penalty_per(pens[0])}
            penalties.append(running)
        judgments.append(cr.date)
        earlier = [(d.court_case, d.court_ruling) for d in case.decisions if d.court_ruling and d.court_ruling.date < cr.date]
        # Fiecare sumă cu punctul dispozitivului care o stabilește, în ordinea punctelor; un punct pe care
        # dispozitivul nu îl are oprește construirea (sumele vin numai din dispozitiv).
        dispositive = []
        for x in cr.sanctions:
            if x.text_ro not in cr.operative_ro:
                raise ValueError(f"{entry.court_case}: o sumă nu este, cuvânt cu cuvânt, un punct al dispozitivului")
            dispositive.append({"point": cr.operative_ro.index(x.text_ro) + 1, "sanction": x})
        dispositive.sort(key=lambda d: d["point"])
        points = [d["point"] for d in dispositive]
        closed = None if case.active else next((d.date for d in reversed(case.decisions) if d.stage == Stage.case_closed), None)
        rulings = {d.court_case: d.court_ruling for d in case.decisions if d.court_case and d.court_ruling}
        for day in entry.road:
            if day not in {d.date for d in case.decisions} | {r.date for r in rulings.values()}:
                raise ValueError(f"content/sanctiuni.yaml: {entry.court_case}, road: {day} nu este ziua unei decizii sau a unei hotărâri")
        # Registrul așa cum l-a citit rularea pentru această directivă (R8): ziua instantaneului, nu a paginii.
        register = _proof(f"Registrul Comisiei, {case.number}", register_url, report.register_day, feminine=False)
        anchor = entry.court_case.lower().replace("/", "-")
        payments = [{**pay.model_dump(), "proof": payment_proof(pay),
                     "text": f"{pay.what_ro} de {eur(pay.amount_eur)} la {date_ro(pay.date)}"
                             f"{', ' + pay.basis_ro if pay.basis_ro else ''}."} for pay in entry.payments]
        sheets.append({
            "entry": entry, "directive": report.directive, "case": case, "ruling": cr, "court_case": entry.court_case,
            "lumps": lumps, "penalties": pens, "running": running, "stage": case.stage,
            "stage_label": STAGE_LABEL_RO[case.stage], "closed": closed,
            "number": official_number(report.directive),
            "earlier": earlier,
            "road": _road(case, entry, report.directive, rulings, register, points),
            "points": points,
            "dispositive": dispositive,
            "where": dispositive_points(points),
            "register_url": register_url,
            "register": register,
            "anchor": anchor,
            "cite": cite_ruling(entry, cr, dispositive, anchor),
            "payments": payments,
            # O cerere de plată (kind: request) nu atestă o plată: fișa și planșa spun atunci că nu am găsit una.
            "paid": [pay for pay in payments if pay["kind"] != "request"],
            "active": case.active,
            "checked": entry_checked(entry),
            "applies": penalty_applies(pens[0], cr) if pens else None,
        })
    # Cele 27 de state: directivele urmărite cu o procedură în stadiul de sancționare, pe stat.
    strip = []
    for i, code in enumerate(MATRIX_ORDER):
        n = sum(1 for r in reports if r.statuses[[s.country for s in r.statuses].index(code)].stage == Stage.fines)
        name = next(s.name_ro for s in reports[0].statuses if s.country == code)
        strip.append({"code": code, "name": name, "n": n})
    # Sesizările Curții împotriva României încă fără hotărâre.
    pending, seen, ruled = [], set(), set()
    for r in sorted(reports, key=lambda r: r.directive.celex):
        for case in _ro(r).cases:
            if not case.active or not case.decisions or case.number in seen:
                continue
            words = sanctions.pending.get(case.number, {})
            if words.get("directive") and words["directive"] != r.directive.celex:
                continue  # aceeași procedură numește ca temei juridic mai multe directive: listată la cea aleasă
            # Ultima sesizare, cu procedura încă în acel stadiu: deciziile de după ea care păstrează stadiul
            # ("Adaptarea sancțiunilor financiare", "Partial withdrawal") nu au un număr al Curții propriu,
            # deci data, numărul Curții și hotărârea vin de la sesizare. O retragere sau o amânare de după ea
            # o încheie: o sesizare în temeiul art. 260 alin. (2), retrasă, lasă procedura în același stadiu.
            i = next((i for i in range(len(case.decisions) - 1, -1, -1)
                      if case.decisions[i].stage in (Stage.referred, Stage.fines)
                      and "Sesizarea" in case.decisions[i].label_ro), None)
            ref = None if i is None else case.decisions[i]
            standing = (ref and case.decisions[-1].stage == ref.stage
                        and not any(d.withdraws_referral for d in case.decisions[i + 1:]))
            if standing and ref.court_ruling is not None and ref.stage == Stage.referred:
                # Încă în stadiul sesizării, dar cu o hotărâre (C-638/18): nu e în listă, iar nota o spune, pentru că
                # alte pagini o numără printre procedurile la care Comisia a decis sesizarea Curții.
                ruled.add((case.number, ref.court_ruling.kind))
            elif standing and ref.court_ruling is None:
                seen.add(case.number)
                pending.append({
                    "date": ref.date, "directive": r.directive, "number": official_number(r.directive),
                    "name": r.directive.short_name_ro + words.get("name_suffix", ""),
                    "court_case": ref.court_case, "court_url": str(ref.court_url) if ref.court_url else None,
                    "note": words.get("note", ""), "kind": CASE_KIND_RO[case.kind],
                    "second": ref.stage == Stage.fines,
                    # O primă sesizare care cere deja sume (necomunicare, art. 258 + art. 260 alin. (3)).
                    "sums_first": ref.stage == Stage.referred and "260" in ref.label_ro,
                })
    pending.sort(key=lambda x: x["date"])
    ruled_open = {"n": len(ruled), "judgments": all(kind == "judgment" for _, kind in ruled)}
    n_with = sum(1 for s in strip if s["n"])
    # Propoziția de deasupra hărții numără procedurile României, harta numără directive: o procedură poate fi
    # încadrată la mai multe directive urmărite (la 2026-11-21, Spania avea 4 astfel de proceduri pe 6 directive,
    # Slovacia 3 pe 6; România 1 pe 1). O directivă este în acest stadiu exact atunci când o procedură deschisă
    # privind-o este în el, deci România este printre cele `n_with` sau nu are niciuna.
    ro_n = len({c.number for r in reports for c in _ro(r).cases if c.active and c.stage == Stage.fines})
    parts = [e.lead_ro for e in sanctions.cases]
    return {
        "retrieved": today,
        "register_day": register_day(reports),  # stadiile și sesizările; hotărârile au ziua lor, a Cellar
        "checked": sanctions.checked,
        "sheets": sheets,
        "n_cases_ro": "într-o cauză" if len(sheets) == 1 else f"în {NUMBER_WORDS_RO[len(sheets)] if len(sheets) <= 10 else len(sheets)} cauze",
        "lead": parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + ", și, " + parts[-1],
        "judgments_ro": judgments_text(len(judgments)),
        "court_cases": [cc for sh in sheets for cc in [*(c for c, _ in sh["earlier"]), sh["court_case"]]],
        "lump_total": lump_total,
        "lump_links": [(x.amount_eur, sh["court_case"], str(sh["ruling"].sources[0].url)) for sh in sheets for x in sh["lumps"]],
        "judgments": sorted(judgments),
        "penalties": penalties,
        "lead_parts": [e.lead_ro for e in sanctions.cases],
        "strip": strip,
        "n_with": n_with,
        "states_line": sanction_states_sentence(n_with, ro_n),
        "pending": pending,
        # Primele sesizări numai în temeiul art. 258: în ele Curtea nu poate stabili sancțiuni pecuniare, ci numai
        # la o a doua sesizare.
        "pending_first_only": all(not p["second"] and not p["sums_first"] for p in pending),
        "ruled_open": ruled_open,
        "pending_numbered": sum(1 for p in pending if p["court_case"]),
        "pending_note": sanctions.pending_note,
        "params": sanctions.parameters,
        "register": sanctions.register_source,
        "payments_unknown": [e.court_case for e in sanctions.cases if not e.payments],
    }


def sanctions_summary(ctx: dict) -> dict:
    """Ce spune caseta de pe prima pagină: sumele forfetare și penalitatea care curge."""
    pen = ctx["penalties"][0] if ctx["penalties"] else None
    return {
        "total": ctx["lump_total"],
        "penalty": f"și {eur(pen['rate'].amount_eur)} {pen['per_ro']}, din {pen['from'].year}" if pen else "",
    }


def _ruling_points(points: list[int]) -> str:
    return f"pct. {_si([str(n) for n in points])}" if points else ""


def infographic_context(ctx: dict) -> dict:
    """Planșa de distribuit (F6): câte un pătrat pentru fiecare 100 000 € de sumă forfetară, penalitatea separat,
    cu perioada ei din dispozitiv, și reperele fiecărei cauze ca rânduri datate, fără axă proporțională."""
    boards, squares = [], []
    for sh in ctx["sheets"]:
        lump = sum(x.amount_eur for x in sh["lumps"])
        # O sumă care nu este un multiplu exact al unității nu primește pătrate: rotunjirea ar desena altă sumă.
        squares.append((sh, lump // 100_000 if lump and lump % 100_000 == 0 else None))
        start = min((r.date for _, r in sh["earlier"]), default=None)
        n_rulings = len(sh["earlier"]) + 1
        events, history = [], []
        for row in sh["road"]:
            if start and row["date"] < start:
                continue
            if row["kind"] == "ce" and row["title"].startswith("Comisia a decis sesizarea Curții"):
                events.append((row["date"], "Decizia de sesizare"))
            elif row["kind"] == "action":
                events.append((row["date"], "Acțiunea introdusă"))
            elif row["kind"] == "judgment":
                nth = ORDINAL_RULING_RO.get(sum(1 for r in sh["road"] if r["kind"] == "judgment" and r["date"] <= row["date"]), "")
                label = f"{nth.capitalize()} hotărâre" if n_rulings > 1 else "Hotărârea Curții"
                events.append((row["date"], label + (f" · {row['short_ro']}" if row.get("short_ro") else "")))
            elif row["kind"] == "fact" and row.get("short_ro") and row["date"] < sh["ruling"].date:
                history.append(f"La {date_ro(row['date'])}, {row['short_ro']}.")
        boards.append({"heading": " și ".join([*(cc for cc, _ in sh["earlier"]), sh["court_case"]]),
                       "events": events, "history": history})
    # Sursele din subsol: hotărârile, apoi registrul. Când toate au aceeași zi a preluării, ea se scrie o singură dată.
    refs = []
    for sh in ctx["sheets"]:
        for cc, cr, points in [*((cc, cr, []) for cc, cr in sh["earlier"]), (sh["court_case"], sh["ruling"], sh["points"])]:
            refs.append({"url": str(cr.sources[0].url), "label": f"EUR-Lex, {cc}", "detail": _ruling_points(points),
                         "retrieved": cr.sources[0].retrieved, "taken": "preluată"})
    refs.append({"url": str(ctx["register"].url), "label": "Registrul Comisiei Europene", "detail": "sesizare și clasare",
                 "retrieved": ctx["register_day"], "taken": "preluat"})
    days = {x["retrieved"] for x in refs}
    return {**ctx, "boards": boards, "squares": squares, "refs": refs, "refs_day": days.pop() if len(days) == 1 else None,
            # Fișa infograficului există numai când există o hotărâre cu sume (infographic_sheets).
            "page_path": f"infografice/{BOARD_SLUGS['sanctiuni']}/" if ctx["sheets"] else "sanctiuni/"}


# --- Imagini de distribuit (infograficele 1-5; 6 este mai sus): pagini de mărime fixă exportate ca PNG,
# completate din aceleași date ca paginile, ca cifrele lor să nu se depărteze niciodată de cele ale site-ului.

# Fișa fiecărei planșe fără dată: adresa din antetul imaginii duce la ea (D-026).
BOARD_SLUGS = {
    "scurt": "romania-pe-scurt", "stadii": "cele-sapte-stadii", "intarziere": "legile-fata-de-termen",
    "proceduri": "durata-procedurilor", "sanctiuni": "sanctiunile-curtii", "termene": "termenele-din-lunile-urmatoare",
    "te-privesc": "te-privesc-direct", "domenii": "romania-pe-domenii", "intervale": "intervalele-dintre-etape",
    "ue27": "directive-in-ue27", "matrice": "proceduri-deschise-pe-tip-si-stadiu",
}


# Titlul cardului: numele întreg al actului, deci mărimea urmează lungimea lui. Aici se alege numai mărimea de
# pornire, după rânduri estimate; randarea măsoară, alege așezarea și, dacă nu încape în niciuna, taie la un
# cuvânt (pipeline/images.py, FIT_JS). Construirea eșuează dacă vreo planșă tot depășește marginile.
CARD_TITLE_SIZES = (54, 46, 40, 36, 32, 28, 24, 20, 18, 16)
CARD_TITLE_WIDTH = 430  # px: coloana din stânga (D-009 B)
# Înălțimea coloanei: 630 px minus antetul (100), marginile corpului (28) și subsolul, cu sursele pe un rând (60) sau
# pe două (91; cardul unei directive și al unui regulament cu tabel pe state). Licența stă pe ultimul rând al surselor
# când încape, altfel pe al ei (35): e doar o estimare de pornire, așezarea se măsoară la randare.
CARD_COLUMN = {1: 407, 2: 376}
CARD_TITLE_SLACK = 6  # px lăsați liberi sub estimare


def _text_lines(text: str, px: float, em: float = 0.56, width: int = CARD_TITLE_WIDTH) -> int:
    """Rândurile pe care le ocupă un text în coloana cardului, cu em lățimea medie a unui caracter; un cuvânt
    mai lat decât coloana se rupe pe mai multe (ambele carduri au overflow-wrap: anywhere)."""
    char = em * px
    lines, used = 1, 0.0
    for word in text.split():
        w = len(word) * char
        if w > width:
            lines += (1 if used else 0) + int(w // width)
            used = w % width
        elif used and used + char + w > width:
            lines, used = lines + 1, w
        else:
            used += (char if used else 0) + w
    return lines


def _card_lines(name: str, px: int) -> int:
    # Stadiu Titluri (Libre Baskerville Bold), cu spațierea -0.035em: 0.44-0.59 em pe caracter la numele
    # directivelor, mediana 0.49, măsurat; se socotește 0.56 pentru literele late.
    return _text_lines(name, px)


def card_title_budget(foot_lines: int, act: str, status: str, peer: str, status_px: int = 28, status_line: float = 33) -> int:
    """Înălțimea care rămâne titlului pe un card anume: coloana minus rândurile de sub titlu, estimate din
    textul lor (Inter: 0.52 em pe caracter, 0.6 la textul gros al stadiului), cu marginile lor din
    static/infografic.css (.act 13 + 24px x 1.22, .ro-status 20 + rândurile etichetei cu chenarul ei,
    .peer 10 + 26px x 1.32). Verificarea de depășire de la randare rămâne plasa de siguranță."""
    other = (13 + _text_lines(act, 24, 0.52) * 29.3
             + 20 + 10 + _text_lines(status, status_px, 0.6) * status_line
             + 10 + _text_lines(peer, 26, 0.52) * 34.3)
    return int(CARD_COLUMN[foot_lines] - other - CARD_TITLE_SLACK)


def card_peer_text(ro, peers: int) -> str:
    """Nota de sub stadiul României, cum o scriu infografic-card.html și infografic-regulament.html."""
    return ((f"decizia Comisiei din {date_ro(ro.stage_date)} · " if ro.stage_date else "")
            + (f"încă {cate(peers, 'stat', 'state')} în aceeași situație" if peers > 0 else "singurul stat în această situație"))


def card_title_px(name: str, height: int) -> int:
    for px in CARD_TITLE_SIZES:
        if _card_lines(name, px) * 1.06 * px <= height:
            return px
    return CARD_TITLE_SIZES[-1]


# Coloana din dreapta a cardului (cele 27 pe grupe, D-009 B): un rând de grupă are eticheta în 176 px (cam 13
# caractere pe rând, la 24px) și pătratele de 40x34 px, câte 8 pe rând. Când grupele estimate nu încap în înălțimea
# corpului, cardul trece la varianta densă (rânduri și pătrate mai scunde; la randare, dacă tot nu încap, la cea
# mai strânsă: static/infografic.css, .dense și .denser).
CARD_GROUPS_HEIGHT = 360


def card_dense(groups: list) -> bool:
    height = 0
    for _, label, members in groups:
        label_lines = -(-len(label) // 13)
        tile_rows = -(-len(members) // 8)
        height += max(label_lines * 28, tile_rows * 42 + 2) + 17
    return height > CARD_GROUPS_HEIGHT


def card_context(report: DirectiveReport) -> dict:
    """Infograficul 2, câte unul pe directivă: stadiul României și cele 27 grupate pe stadii, ca cardul să
    spună dintr-o privire „România și încă N state”. Grupate, nu pe cartogramă: nimeni nu alege un stat pe o
    imagine, iar pagina directivei păstrează harta fixă pentru asta. România este prima în grupa ei, celelalte
    urmează ordinea protocolară."""
    ro = _ro(report)
    by_stage: dict[Stage, list] = {}
    for s in sorted(report.statuses, key=lambda s: (s.country != "RO", PROTOCOL_ORDER.index(s.country))):
        by_stage.setdefault(s.stage, []).append(s)
    d, peers = report.directive, len(by_stage[ro.stage]) - 1
    height = card_title_budget(
        2, f"{official_number(d)} · " + (f"termen {date_ro(d.main_deadline)}" if d.main_deadline else "fără dată de transpunere în EUR-Lex"),
        f"România: {ro.stage_label_ro}", card_peer_text(ro, peers))
    return {
        "w": 1200, "h": 630, "retrieved": report.act_day, "d": d, "ro": ro,
        # O directivă păstrată (Cellar nu a întors-o azi): cardul dă ziua fiecărei surse, ca pagina.
        **({"late_register": report.register_day} if report.act_day < report.retrieved else {}),
        "card_title": (title := d.short_name_ro),
        "title_px": card_title_px(title, height), "title_sizes": CARD_TITLE_SIZES,
        "page_path": f"directiva/{d.celex}/",
        "peers": peers,
        "groups": (groups := [(st, STAGE_LABEL_RO[st], by_stage[st]) for st in WAFFLE_ORDER if st in by_stage]),
        "dense": card_dense(groups),
    }


# Infograficul 4: primul act românesc notificat, publicat de la adoptarea directivei până la ziua datelor, față de
# termen. (cheie, etichetă, notă, limita de sus în zile după termen; None = fără limită.)
TIMING_BUCKETS = [
    ("ontime", "Până la termen", "înainte sau chiar în ziua termenului", 0),
    ("late3", "1–91 de zile după termen", "", 91),
    ("late6", "92–182 de zile după termen", "", 182),
    ("late12", "183–365 de zile după termen", "", 365),
    ("late24", "366–730 de zile după termen", "", 730),
    ("later", "Peste 730 de zile după termen", "", None),
]


# Când lipsesc și data semnării, și cea a intrării în vigoare, niciun act nu e lăsat deoparte ca prea vechi.
NO_FLOOR_RO = "Când lipsesc ambele date ale directivei, folosim numai limita dată de ediție."


def timing_grid(sizes: list[int]) -> dict:
    """Pătratele planșei 3: câte 15 pe rând cât au loc, apoi 20, mai mici; apoi numai totalurile intervalelor (D-027)."""
    rows = {k: sum(max(1, -(-n // k)) for n in sizes) for k in (15, 20)}
    return {"dense": rows[15] > 12, "show_squares": rows[20] <= 15}


def timing_context(reports: list[DirectiveReport], today: date) -> dict:
    """Directivele urmărite după termen al căror termen a trecut (nu cele cu termenul general înainte de
    2024, urmărite printr-o dată parțială sau printr-o procedură deschisă), după momentul în care primul act
    al României de după adoptarea directivei a fost publicat în Monitorul Oficial, față de termen; actele
    fără dată de publicare în EUR-Lex sunt lăsate deoparte.
    Primul, nu cel mai recent: o modificare ulterioară nu trebuie să facă o lege la timp să pară
    întârziată. Arată numai momentul: culoarea este stadiul Comisiei, niciodată dedusă din acte."""
    buckets = {k: {"key": k, "label": lb, "sub": sub, "rows": []} for k, lb, sub, _ in TIMING_BUCKETS}
    buckets["none"] = {"key": "none", "label": "Fără act notificat cu dată de publicare în interval", "sub": "", "rows": []}
    latest_late, example = 0, None
    chosen = [r for r in reports if r.directive.tracked_reason == "deadline" and r.directive.main_deadline < today]
    for report in chosen:
        d, ro = report.directive, _ro(report)
        anchor = d.signed or d.in_force or date.min
        # Numai după data publicării, ca pe pagina directivei: o dată de notificare nu spune nimic despre
        # momentul adoptării unui act (o OUG nedatată din 2021 a fost notificată pentru 2023/1791 în 2026),
        # iar o dată din jurnal de după ziua de azi este imposibilă.
        dates = [m.journal_date for m in ro.measures if m.journal_date and anchor <= m.journal_date <= today]
        row = {"name": d.short_name_ro, "ro": ro}
        if not dates:
            buckets["none"]["rows"].append(row)
            continue
        late = (min(dates) - d.main_deadline).days
        # Exemplul fișei: cel mai recent prim act publicat după termen (o regulă fixă, nu o alegere de mână).
        if late > 0 and (example is None or (min(dates), d.celex) > (example["published"], example["celex"])):
            act = min((m for m in ro.measures if m.journal_date == min(dates)), key=lambda m: m.title)
            # Dispoziția care stabilește termenul și sursa ei, ca în cronologia directivei (calendar_rows).
            note = next((n for n in d.transposition_notes if n.date == d.main_deadline), None)
            ref = note_ref(note)
            src = (note.sources[1] if note.quote and len(note.sources) > 1 else note.sources[0]) if note else (
                d.sources[1] if len(d.sources) > 1 else d.sources[0])
            example = {"name": d.short_name_ro, "celex": d.celex, "number": d.number, "official": official_short(d), "act": act.title,
                       "journal": journal_ref(act), "measures_url": nim_url(d.celex),
                       "published": min(dates), "deadline": d.main_deadline, "deadline_ref": ref,
                       "deadline_source": src, "days": late}
        key = next(k for k, _, _, bound in TIMING_BUCKETS if bound is None or late <= bound)
        buckets[key]["rows"].append(row)
        latest_late = max(latest_late, late)
    if buckets["later"]["rows"]:
        buckets["later"]["sub"] = f"cel mai târziu: la {zile(latest_late)} după termen"  # noqa: E501
    for b in buckets.values():
        b["rows"].sort(key=lambda r: WAFFLE_ORDER.index(r["ro"].stage))
        by = Counter(r["ro"].stage for r in b["rows"])
        b["by_stage"] = [(STAGE_LABEL_RO[st], by[st]) for st in WAFFLE_ORDER if by[st]]  # pătratele, ca text
    present = {r["ro"].stage for b in buckets.values() for r in b["rows"]}
    return {
        "w": 1080, "h": 1440, "retrieved": today, "total": len(chosen), "example": example, "no_floor_ro": NO_FLOOR_RO,
        "first_year": min((r.directive.main_deadline.year for r in chosen), default=today.year),
        "no_floor": any(not (r.directive.signed or r.directive.in_force) for r in chosen),
        "buckets": list(buckets.values()),
        **timing_grid([len(b["rows"]) for b in buckets.values()]),
        "legend": [(st, STAGE_LABEL_RO[st]) for st in WAFFLE_ORDER if st in present],
    }


# Planșa duratelor (D-028): tranșe de câte 365 de zile întregi, și în anii bisecți; ultima strânge toată coada.
DURATION_STEP = 365
DURATION_BINS = 5


def duration_bins(days: list[int]) -> dict:
    """Câte proceduri închise cad în fiecare tranșă. Barele au același zero și aceeași scară, până la cea mai plină
    dintre primele cinci; ultima tranșă, fără capăt, este numai text."""
    counts = [sum(1 for d in days if i * DURATION_STEP <= d < (i + 1) * DURATION_STEP) for i in range(DURATION_BINS)]
    top = max(counts) or 1
    tail_from = DURATION_BINS * DURATION_STEP
    rows = [{"n": k, "pct": round(100 * k / top, 2), "from": i * DURATION_STEP, "to": (i + 1) * DURATION_STEP - 1}
            for i, k in enumerate(counts)]
    return {"rows": rows, "tail": sum(1 for d in days if d >= tail_from), "tail_from": tail_from}


def timeline_axis(start: date, end: date) -> list[dict]:
    """Reperele de sus ale cronologiei: primul an, apoi anii multipli de 5 care încap între el și data ediției, scrisă
    la dreapta. Pe telefon rămâne numai reperul cel mai apropiat de mijloc. Pragurile lasă loc etichetelor vecine."""
    span = max((end - start).days, 1)
    marks = [{"year": y, "x": round(100 * (date(y, 1, 1) - start).days / span, 3)} for y in range(start.year + 1, end.year + 1) if y % 5 == 0]
    marks = [m for m in marks if 10 <= m["x"] <= 80]
    middle = min((m for m in marks if 22 <= m["x"] <= 58), key=lambda m: abs(m["x"] - 50), default=None)
    return [{"year": start.year, "x": 0, "narrow": True}, *({**m, "narrow": m is middle} for m in marks)]


def procedures_context(reports: list[DirectiveReport], today: date) -> dict:
    """Infograficul 5: procedurile Comisiei împotriva României privind o directivă urmărită, câte o singură dată:
    duratele celor închise, pe tranșe, și stadiile celor deschise. Fișa are și cronologia lor, linie cu linie."""
    copies: dict[str, list[tuple]] = {}
    for report in reports:
        for c in _ro(report).cases:
            if c.decisions:
                copies.setdefault(c.number, []).append((c, report.directive))
    # O procedură stă la fiecare directivă a ei, iar copiile pot avea istorice parțiale: prima și ultima decizie sunt ale
    # tuturor copiilor, iar stadiul și directiva, ale copiei cu decizia cea mai nouă (apoi cea mai lungă, apoi CELEX-ul
    # cel mai mic), deci rezultatul nu depinde de ordinea directivelor.
    items = []
    for found in copies.values():
        c, d = min(found, key=lambda x: (-x[0].decisions[-1].date.toordinal(), -len(x[0].decisions), x[1].celex))
        items.append((min(x.decisions[0].date for x, _ in found), c, d))
    items.sort(key=lambda x: (x[0], x[1].number))
    start = date(min((first.year for first, *_ in items), default=today.year), 1, 1)
    span = max((today - start).days, 1)
    x = lambda d: round(100 * (d - start).days / span, 3)  # noqa: E731
    cases, closed_days, open_stages, longest, recent = [], [], Counter(), None, None
    for first, c, d in items:
        last = today if c.active else c.decisions[-1].date
        stage = c.stage if c.active else Stage.case_closed
        days = (last - first).days
        if c.active:
            open_stages[stage] += 1
            if longest is None:  # în ordinea primei decizii, apoi a numărului: prima deschisă este cea mai veche
                longest = {"first": first, "days": days, "name": d.short_name_ro, "number": c.number}
        else:
            closed_days.append(days)
            # Exemplul fișei: procedura închisă cel mai recent.
            if recent is None or (last, c.number) > (recent["last"], recent["number"]):
                recent = {"first": first, "last": last, "days": days, "name": d.short_name_ro,
                          "number": c.number, "celex": d.celex}
        cases.append({"stage": stage, "label": STAGE_LABEL_RO[stage], "active": c.active, "number": c.number,
                      "url": PUBLIC_CASE.format(number=c.number), "name": d.short_name_ro, "celex": d.celex,
                      "first": first, "last": last, "days": days, "x": x(first), "w": round(x(last) - x(first), 3)})
    closed_days.sort()
    # Planșele care numără directive dau altă cifră la același stadiu: o directivă are un singur stadiu, al procedurii
    # celei mai avansate. Exemplul din sfera fișei apare numai când cele două numărători diferă.
    referred = (sum(1 for r in reports if _ro(r).stage == Stage.referred), open_stages[Stage.referred])
    present = {c["stage"] for c in cases}
    return {
        "w": 1080, "h": 1350, "retrieved": today, "n": len(reports), "cases": cases, "first_year": start.year,
        "axis": timeline_axis(start, today), "n_closed": len(closed_days), "n_open": sum(open_stages.values()),
        "median_closed": _median(closed_days) if closed_days else None, "bins": duration_bins(closed_days),
        "open_rows": [(st, STAGE_LABEL_RO[st], open_stages[st]) for st in LADDER if open_stages[st]],
        "open_parts": [f"{open_stages[st]} la „{STAGE_LABEL_RO[st]}”" for st in LADDER if open_stages[st]],
        "longest": longest,
        "unit_note": ("O directivă poate avea mai multe proceduri. O procedură poate privi mai multe directive și se numără o "
                      "singură dată. În planșele care numără directive, fiecare directivă cu proceduri deschise preia stadiul "
                      "celei mai avansate." + (
                          f" În această ediție, stadiul „{STAGE_LABEL_RO[Stage.referred]}” apare la "
                          f"{cate(referred[0], 'directivă', 'directive')} și la {cate(referred[1], 'procedură', 'proceduri')}."
                          if all(referred) and referred[0] != referred[1] else "")),
        "recent_closed": recent,
        "legend": [(st, STAGE_LABEL_RO[st]) for st in (Stage.case_closed, *LADDER) if st in present],
    }


def overview_context(reports: list[DirectiveReport], areas: dict[str, str], glossary: Glossary,
                     home: dict | None = None) -> dict:
    """Infograficele 1 și 3: cifrele primei pagini, plus glosarul pentru stadii. `home`: home_context, dacă e deja calculat."""
    ctx = home or home_context(reports, areas)
    return {
        **ctx, "g": glossary.stages,
        # (cheie, ce urmează după numele „directivă”/„directive”, numărul)
        "zones": [("future", "cu termen neîmplinit", ctx["ro_counts"]["not_due"]),
                  ("none", "fără procedură deschisă, cu termen trecut sau fără termen principal", ctx["ro_none"]),
                  ("open", "cu cel puțin o procedură deschisă", ctx["ro_open"])],
    }


# --- Prima pagină: articolul principal și actualizările (redesignul „Buletin civic”, etapa 1) ---------------
# Deciziile vin din registrul Comisiei (procedurile României la directivele urmărite), termenele din EUR-Lex.
# Textul articolului principal nu este scris de mână: titlul este numele scurt al directivei, rezumatul este
# prima frază a rezumatului ei verificat (content/summaries.yaml).

HOME_DECISIONS = 6  # rândurile din „Decizii recente”
# Punctul final poate fi urmat de ghilimelele care închid un citat („… «serviciul.» Urmează…”), păstrate în frază.
_SENTENCE_END = re.compile(r"[.!?][”“\"»]?\s+(?=[„“\"«A-ZĂÂÎȘȚ0-9])")
# „etc.” lipsește: încheie de obicei o frază. O singură literă (nu cifră) urmată de punct este o inițială („S.A.”, „lit. a.”).
_ABBREVIATIONS = {"art", "alin", "lit", "pct", "nr", "pag", "p", "ex", "cf", "resp", "aprox", "dl", "dna", "max", "min", "cca",
                  "mil", "mld", "cap", "ian", "feb", "mar", "apr", "iun", "iul", "aug", "sept", "oct", "nov", "dec"}


def _quotes_open(text: str) -> bool:
    """Dacă la sfârșitul lui `text` un citat a rămas deschis. Perechile se urmăresc în ordine: „…” sau „…“
    (românesc), «…», “…” (englezesc), "…". “ și " deschid după un spațiu, o paranteză sau la început; altfel
    închid citatul deschis cel mai recent („serviciul.“, “Servicii”)."""
    stack = []
    for i, ch in enumerate(text):
        after_space = i == 0 or text[i - 1] in " ([«„“"
        if ch in "„«":
            stack.append(ch)
        elif ch in "“\"":
            if after_space:
                stack.append(ch)
            elif stack and stack[-1] in ("„“" if ch == "“" else "\""):
                stack.pop()
        elif ch == "”":
            if stack and stack[-1] in "„“":
                stack.pop()
        elif ch == "»":
            if stack and stack[-1] == "«":
                stack.pop()
    return bool(stack)


def first_sentence(text: str) -> str:
    """Prima frază a unui rezumat: până la primul punct (sau ! ?), cu ghilimelele care îl urmează, urmat de spațiu
    și de o literă mare, o cifră sau ghilimele, afară de punctul unei prescurtări din listă („lit. A”, „art. 5”),
    al unei inițiale („S.C. ”) și de cel dintr-un citat încă deschis („„serviciul. Public”.”).

    Este o euristică pentru rezumatele noastre, nu un analizor de fraze, și are limite în ambele sensuri:
    - dă mai mult text când o frază se termină chiar cu o prescurtare din listă sau cu o inițială („… până la
      1 dec.”, „… anexa B.”) ori are ghilimele desperecheate: se unește cu următoarea;
    - taie fraza oriunde un „.”, „!” sau „?” urmat de spațiu și de majusculă, cifră sau ghilimele nu încheie
      fraza și nu intră în excepțiile de mai sus: o prescurtare care nu e în listă, un număr de enumerare
      („Lista cuprinde: 1. Energie”), un „!”/„?” dintr-un nume sau dintr-un titlu citat („„Cine plătește?”
      Comisia…”), o paranteză care conține un sfârșit de frază (parantezele nu sunt urmărite), un citat ale
      cărui ghilimele nu urmează regula din `_quotes_open`.
    Pe rezumatele de azi (1.188 la 2026-12-01) niciun caz din a doua categorie nu apare."""
    text = " ".join(text.split())
    for m in _SENTENCE_END.finditer(text):
        word = re.search(r"(\w+)$", text[:m.start()])
        if text[m.start()] == "." and word and ((len(word.group(1)) == 1 and word.group(1).isalpha()) or word.group(1).lower() in _ABBREVIATIONS):
            continue
        if _quotes_open(text[:m.end()]):
            continue
        return text[:m.end()].rstrip()
    return text


def eurlex_text(celex: str) -> str:
    return f"https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:{celex}"


def home_decisions(reports: list[DirectiveReport], until: date) -> list[dict]:
    """Deciziile Comisiei din procedurile României la directivele urmărite, cele mai noi primele, până la ziua
    datelor. O procedură încadrată la mai multe directive apare o singură dată pentru fiecare decizie, sub prima
    directivă după CELEX. În aceeași zi, decizia din stadiul cel mai avansat vine întâi. `source` este comunicatul
    Comisiei când registrul îl dă (în listă); `case_url` este procedura în registru (sursa articolului principal)."""
    from .themis import PUBLIC_CASE
    seen, out = set(), []
    for r in sorted(reports, key=lambda r: r.directive.celex):
        d = r.directive
        for s in r.statuses:
            if s.country != "RO":
                continue
            for c in s.cases:
                for pos, dec in enumerate(c.decisions):
                    key = (c.number, dec.date, dec.label_ro)
                    if dec.date > until or key in seen:
                        continue
                    seen.add(key)
                    case_url = PUBLIC_CASE.format(number=c.number)
                    out.append({
                        "date": dec.date, "celex": d.celex, "number": d.number, "official": official_short(d), "name": d.short_name_ro,
                        "stage": dec.label_ro, "type_en": dec.type_en, "position": pos, "case": c.number, "kind_ro": c.kind_ro,
                        "summary": first_sentence(d.summary.text) if d.summary else "",
                        "summary_auto": bool(d.summary and d.summary.reviewed == "auto"),
                        "summary_source": summary_source(d.summary)[0], "summary_source_label": summary_source(d.summary)[1],
                        "source": str(dec.memo_url) if dec.memo_url else case_url, "case_url": case_url,
                        "source_label": "Comunicatul Comisiei" if dec.memo_url else "Registrul Comisiei",
                        "_rank": (SEVERITY[dec.stage], c.number, pos),  # pos: în aceeași cauză și zi, cea de după întâi
                    })
    out.sort(key=lambda x: (x["date"], x["_rank"]), reverse=True)
    for x in out:
        del x["_rank"]
    return out


def summary_source(s) -> tuple[str, str]:
    """Sursa rezumatului, la un clic de articolul principal: adresa și un nume scurt (fiecare rezumat are una)."""
    if not s:
        return "", ""
    url = str(s.sources[0].url)
    label = ("sinteza EUR-Lex" if "/LSU/" in url else "textul de pe EUR-Lex" if "eur-lex.europa.eu" in url
             else s.sources[0].label)
    return url, label


def deadline_source(celex: str, d, deadline: date) -> tuple[str, str]:
    """Sursa termenului principal: textul directivei, afară de cazul în care nota EUR-Lex a datei citează textul altui
    act, care a stabilit data (32024L1760: art. 37 alin. (1), înlocuit prin Directiva (UE) 2026/470)."""
    note = next((n for n in d.transposition_notes if n.date == deadline), None) if d else None
    other = [x for x in (note.sources if note else []) if "/TXT/" in str(x.url) and not str(x.url).endswith(celex)]
    return (str(other[0].url), "Textul care stabilește data, pe EUR-Lex") if other else (eurlex_text(celex), "Textul pe EUR-Lex")


def home_deadlines(rows: list[dict], reports: list[DirectiveReport], edition: date, reached: bool = False) -> list[dict]:
    """Termenele principale din ziua datelor sau de după, cele mai apropiate primele; cu `reached`, cele împlinite (din
    ziua datelor sau de dinainte), cele mai noi primele (fluxul Atom). Sursa: deadline_source."""
    directives = {r.directive.celex: r.directive for r in reports}
    out = []
    keep = (lambda d: d <= edition) if reached else (lambda d: d >= edition)
    for r in sorted((r for r in rows if r["deadline"] and keep(r["deadline"])), key=lambda r: (r["deadline"], r["celex"]),
                    reverse=reached):
        d = directives.get(r["celex"])
        s = d.summary if d else None
        source, label = deadline_source(r["celex"], d, r["deadline"])
        out.append({
            "date": r["deadline"], "celex": r["celex"], "number": r["number"], "official": r["official"], "name": r["name"],
            "topic": r["area_names"][0] if r["area_names"] else "", "relative": r["relative"],
            "summary": first_sentence(s.text) if s else "", "summary_auto": bool(s and s.reviewed == "auto"),
            "summary_source": summary_source(s)[0], "summary_source_label": summary_source(s)[1],
            "source": source, "source_label": label,
        })
    return out


def home_lead(decisions: list[dict], deadlines: list[dict], edition: date) -> tuple[str, dict | None]:
    """Articolul principal, după regula din specificația redesignului: o decizie din ziua ediției; altfel primul
    termen din ziua ediției sau de după; altfel cea mai recentă decizie; altfel prezentarea scurtă (None)."""
    if decisions and decisions[0]["date"] == edition:
        return "decision-today", decisions[0]
    if deadlines:
        return "deadline", deadlines[0]
    if decisions:
        return "decision", decisions[0]
    return "overview", None


# D-011 (varianta A): treapta titlului articolului principal după lungime. Pragurile sunt limitele de sus ale fiecărei
# trepte, în caractere; peste ultimul prag, "very-long". CSS-ul (static/buletin.css) dă corpul și măsura fiecărei trepte.
LEAD_LENGTH_STEPS = ((64, "short"), (100, "medium"), (150, "long"), (220, "extra-long"))
# De la aceste trepte, pe telefon, spațiile din articol se strâng (clasa has-long-title).
LEAD_LONG_STEPS = ("long", "extra-long", "very-long")


def lead_title_length(name: str) -> str:
    """Treapta de lungime a titlului: numărat în NFC, fără spațiile de la capete, cu fiecare secvență internă de spații
    numărată ca un singur spațiu. Titlul afișat rămâne cel original."""
    n = len(re.sub(r"\s+", " ", unicodedata.normalize("NFC", name).strip()))
    return next((step for limit, step in LEAD_LENGTH_STEPS if n <= limit), "very-long")


def home_context(reports: list[DirectiveReport], areas: dict[str, str]) -> dict:
    rows = register_rows(reports, areas)
    retrieved = max(r.retrieved for r in reports)
    names = {s.country: s.name_ro for s in reports[0].statuses}
    ro_counts = Counter(r["ro"].stage for r in rows)
    n_past = sum(r["due"] != "future" for r in rows)  # ca la state_bars: și cele fără dată
    states = state_bars(rows, names)
    ro_state = states[0]
    decisions = home_decisions(reports, retrieved)
    deadlines = home_deadlines(rows, reports, retrieved)
    lead_kind, lead = home_lead(decisions, deadlines, retrieved)
    return {
        "edition": retrieved,
        "lead_kind": lead_kind,
        "lead": lead,
        "lead_length": lead_title_length(lead["name"]) if lead else None,
        "lead_long_steps": LEAD_LONG_STEPS,
        "decisions": decisions[:HOME_DECISIONS],
        "all_decisions": decisions,  # lista întreagă, pentru fluxul Atom
        "deadlines": deadlines[:NEXT_DEADLINES],
        "rows": rows,
        "retrieved": retrieved,
        "window": window(retrieved),
        "n": len(rows),
        "n_past": n_past,
        "n_future": sum(r["due"] == "future" for r in rows),
        "n_undated": (n_undated := sum(r["due"] == "none" for r in rows)),
        # Spus lângă comparație: n_past numără și directivele fără nicio dată în EUR-Lex.
        "compared": compared_directives(n_past, n_undated),
        "compared_inline": compared_directives(n_past, n_undated, inline=True),
        "ro_counts": {st.value: ro_counts[st] for st in WAFFLE_ORDER},
        "ro_open": sum(ro_counts[st] for st in OPEN_STAGES),
        "ro_none": ro_counts[Stage.due_no_action] + ro_counts[Stage.case_closed],
        "band": [(st, STAGE_LABEL_RO[st], ro_counts[st]) for st in WAFFLE_ORDER],
        "compare_counts": Counter(r["compare"] for r in rows),
        "states": states,
        "ro_state": ro_state,
        "n_more": sum(s["open"] > ro_state["open"] for s in states),
        "n_fewer": sum(s["open"] < ro_state["open"] for s in states),
        "n_same": sum(s["open"] == ro_state["open"] for s in states) - 1,
        "chart": compare_chart(states),
        "sources": _register_sources(retrieved, register_day(reports)),
    }


def compare_with_majority(report: DirectiveReport) -> str:
    """'ahead' / 'same' / 'behind': procedura României față de cea mai frecventă dintre cele 27.

    „Cele mai multe state” = nivelul de gravitate cel mai frecvent (nu neapărat o majoritate). La egalitate pe primul loc, România
    este 'ahead' sub cel mai mic dintre nivelurile la egalitate, 'behind' peste cel mai mare și 'same' pe oricare dintre ele sau între ele.
    """
    levels = Counter(SEVERITY[s.stage] for s in report.statuses)
    top = max(levels.values())
    modes = [lvl for lvl, n in levels.items() if n == top]
    ro = SEVERITY[next(s.stage for s in report.statuses if s.country == "RO")]
    if ro < min(modes):
        return "ahead"
    if ro > max(modes):
        return "behind"
    return "same"


def _fold(text: str) -> str:
    """Litere mici, fără diacritice, pentru căutare. Scriptul filtrului normalizează interogarea la fel."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")


def direct_acts(reports: Iterable[DirectiveReport | RegulationReport]) -> set[str]:
    """Dintre actele date, cele din filtrul „Te privesc direct” (D-015): încadrate „da” cu acordul recenzenților
    (content/cetateni.yaml) și neieșite din vigoare la ziua datelor lor (decizia proprietarului din 2026-12-07). Un act nu
    mai este în vigoare după aceeași regulă ca pe pagina regulamentului: sfârșitul valabilității a trecut, iar Cellar
    nu îl mai marchează „în vigoare”. Fără un sfârșit înregistrat, actul rămâne."""
    yes = {c for c, answer in cetateni.load().items() if answer}
    out = set()
    for r in reports:
        act = r.directive if isinstance(r, DirectiveReport) else r.regulation
        ended = act.valid_until is not None and act.valid_until < r.retrieved and act.in_force_flag is not True
        if act.celex in yes and not ended:
            out.add(act.celex)
    return out


def register_rows(reports: list[DirectiveReport], areas: dict[str, str]) -> list[dict]:
    """Câte un rând pe directivă, pentru tabelul cu toate directivele, după termen, de la cel mai vechi."""
    rows = []
    direct = direct_acts(reports)
    for r in reports:
        d = r.directive
        by_code = {s.country: s for s in r.statuses}
        ro = by_code["RO"]
        counts = Counter(s.stage for s in r.statuses)
        # Fără termen în Cellar: fără zile, fără an și nici trecut, nici viitor ("none").
        days = (r.retrieved - d.main_deadline).days if d.main_deadline else None
        n_open = sum(counts[st] for st in OPEN_STAGES)
        summary = "; ".join(
            f"{STAGE_LABEL_RO[st]}: {counts[st]}" for st in STAGE_ORDER if counts[st]
        )
        rows.append({
            "celex": d.celex,
            "number": d.number,
            "official": official_short(d),
            "name": d.short_name_ro,
            "title": d.title_ro,
            "english": d.title_in_english,
            "deadline": d.main_deadline,
            "days": days,
            "relative": relative_days(days) if days is not None else "",
            "year": d.main_deadline.year if d.main_deadline else None,
            "due": "none" if days is None else "past" if days > 0 else "future",
            "ro": ro,
            "ro_peers": counts[ro.stage] - 1,
            "cells": [by_code[c] for c in MATRIX_ORDER],
            "n_open": n_open,
            "eu_summary": f"Cele 27 de state. {summary}.",
            "areas": d.areas,
            "area_names": [areas.get(a, a) for a in d.areas],
            "compare": compare_with_majority(r),
            "direct": d.celex in direct,
            "acronym": d.acronym.text if d.acronym else None,
            # Acronimul și forma lui lipită („NIS 2” și „NIS2”), ca oricare să găsească directiva.
            "search": _fold(" ".join([d.short_name_ro, d.number, official_number(d), d.celex, d.title_ro, *(areas.get(a, "") for a in d.areas),
                                      *((d.acronym.text, re.sub(r"[\s-]", "", d.acronym.text)) if d.acronym else ())])),
        })
    rows.sort(key=lambda x: (x["deadline"] or date.min, x["celex"]))  # cele fără termen primele
    return rows


def write_register_data(reports: list[DirectiveReport], out: Path) -> None:
    """Toate directivele într-un singur CSV: câte un rând pe (directivă, stat), cu tot cu surse."""
    out.mkdir(parents=True, exist_ok=True)
    with (out / "toate.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "celex", "numar", "nume_scurt", "termen", "stat", "stadiu", "stadiu_ro", "tip_procedura",
            "data_deciziei", "cauze", "cauze_deschise", "masuri_notificate", "surse", "preluat_la", "registru_preluat_la",
        ])
        for r in reports:
            d = r.directive
            for s in r.statuses:
                w.writerow([
                    d.celex, d.number, d.short_name_ro, d.main_deadline.isoformat() if d.main_deadline else "",
                    s.country, open_data.field_code(s, "stage"),
                    s.stage_label_ro, open_data.field_code(s, "stage_kind") or "",
                    s.stage_date.isoformat() if s.stage_date else "",
                    " ".join(c.number for c in s.cases), " ".join(c.number for c in s.cases if c.active),
                    len(s.measures),
                    " ".join(str(x.url) for x in s.sources), min(r.act_day, r.measures_day).isoformat(), r.register_day.isoformat(),
                ])


def json_data(value) -> Markup:
    """JSON pentru blocul JSON-LD al unei pagini: UTF-8 ca atare (jumătate din mărimea textului
    scăpat), cu cele trei caractere care ar putea încheia blocul scăpate (indexare.json_text, aceeași funcție
    cu care finalizarea din deploy rescrie JSON-LD-ul)."""
    # Sigur: JSON-ul nu poate ieși din blocul <script>, fiindcă <, > și & sunt scăpate.
    return Markup(indexare.json_text(value))  # noqa: S704


def volatile_in(text: str, *values: str) -> Markup:
    """`text` escapat, cu prima apariție a fiecărei valori din `values` (o dată scrisă în frază, de exemplu)
    marcată `data-volatil`: amprenta paginii (pipeline/amprenta.py) o ignoră, iar restul frazei rămâne în ea.
    Limită: o dată reală egală cu ziua preluării și scrisă înaintea ei în frază ar fi marcată în locul ei."""
    out = str(Markup.escape(text))
    for value in values:
        v = str(Markup.escape(value))
        if v:  # numai o dată întreagă: „5 decembrie” nu se potrivește în „15 decembrie”
            out = re.sub(rf"(?<!\d){re.escape(v)}(?!\d)", lambda m: f"<span data-volatil>{m.group(0)}</span>", out, count=1)
    return Markup(out)  # noqa: S704


def register_day(reports: Sequence[DirectiveReport | RegulationReport]) -> date:
    """Ziua din care sunt procedurile: cea a rulării, sau a ultimei preluări reușite când registrul nu a răspuns
    (pipeline/registru_anterior.py). Toate paginile unei ediții au aceeași zi a registrului."""
    return min(r.register_day for r in reports)


# Ediția cu registrul Comisiei întârziat (decizia de design din 2026-12-25): antetul păstrează ziua ediției, iar oriunde
# apar date din ambele surse, fiecare sursă își poartă propria zi. Filtrele de mai jos o scriu; `late_register` (None într-o
# ediție obișnuită) este setat de build_site. Cu o zi egală cu a registrului (o pagină numai din registru) rămâne o dată.
@pass_environment
def date_la(env: Environment, day: date, register: date | None = None) -> Markup:
    """„Date la <zi>” sau, când registrul este mai vechi, câte o propoziție pentru fiecare sursă. `register`: ziua
    registrului pe pagina unei directive păstrate (act_day), care poate fi și mai nouă decât a datelor EUR-Lex."""
    def tag(d: date) -> str:
        return f'<time datetime="{d.isoformat()}">{date_ro(d)}</time>'
    late = register or env.globals["late_register"]
    if late is None or day == late:
        return Markup(f"Date la {tag(day)}")  # noqa: S704 — numai date formatate de noi
    return Markup(f"<span>Datele EUR-Lex sunt din {tag(day)}.</span> <span>Datele din registrul Comisiei sunt din {tag(late)}.</span>")  # noqa: S704


@pass_environment
def date_alt(env: Environment, day: date, register: date | None = None) -> str:
    """Aceleași două propoziții ca text, după descrierea unei imagini; gol când imaginea are o singură zi. `register`:
    ziua registrului pentru actul din imagine, când e alta decât a ediției (verificarea săptămânală)."""
    late = register or env.globals["late_register"]
    return "" if late is None or day == late else " " + dates_said(day, late)


@pass_environment
def zile_date(env: Environment, day: date) -> str:
    """Ziua ediției într-o frază, cu a registrului alături când diferă (day_said)."""
    return day_said(day, env.globals["late_register"] or day)


@pass_environment
def cu_registrul(env: Environment, text: str, short: bool = True) -> str:
    """„preluate la <text>”, unde sursele sunt și din registru: ziua lui se adaugă când diferă."""
    late = env.globals["late_register"]
    return text if late is None else f"{text}; registrul Comisiei, la {(date_short if short else date_ro)(late)}"


def zile_vechi(report: DirectiveReport, act: bool = True) -> str:
    """Ziua datelor păstrate de pe pagina anterioară, când Cellar nu a întors azi actul: „; datele directivei și măsurile
    naționale, la 27.12.2026”. Gol într-o rulare obișnuită. `act`: și datele directivei, nu numai măsurile."""
    old: dict[date, list[str]] = {}
    for name, day in ([("datele directivei", report.act_day)] if act else []) + [("măsurile naționale", report.measures_day)]:
        if day < report.retrieved:
            old.setdefault(day, []).append(name)
    return "".join(f"; {' și '.join(names)}, la {date_short(day)}" for day, names in sorted(old.items()))


@pass_environment
def preluate_la(env: Environment, report: DirectiveReport, sources: list[Source], act: bool = True) -> str:
    """Ce urmează după „preluate”: „ la 28.12.2026”, cu ziua registrului și a datelor păstrate (zile_vechi) când diferă. Când nicio sursă din
    rând nu e din ziua rulării, numai zilele adevărate: „: registrul Comisiei, la 27.12.2026; …”."""
    said = cu_registrul(env, date_short(report.retrieved)) + zile_vechi(report, act)
    if zile_vechi(report, act) and all(s.retrieved < report.retrieved for s in sources):
        return ": " + said.partition("; ")[2]
    return f" la {said}"


def temei_vechi(report: DirectiveReport) -> str:
    """Ziua temeiurilor juridice păstrate de pe pagina anterioară (run.kept_delegated): „; temeiul juridic, la 27.12.2026”,
    cu numărul lor când celelalte au fost confirmate azi."""
    old = [a.sources[1].retrieved for a in report.delegated if a.sources[1].retrieved < report.retrieved]
    if not old:
        return ""
    some = f" pentru {len(old)} din {len(report.delegated)}" if len(old) < len(report.delegated) else ""
    return f"; temeiul juridic{some}, la {_si([date_short(d) for d in sorted(set(old))])}"


def dates_said(day: date, register: date) -> str:
    return f"Datele EUR-Lex sunt din {date_ro(day)}. Datele din registrul Comisiei sunt din {date_ro(register)}."


def day_said(day: date, register: date) -> str:
    """'25 decembrie 2026', sau '25 decembrie 2026 (registrul Comisiei: 23 decembrie 2026)' când registrul e mai vechi."""
    return date_ro(day) if register == day else f"{date_ro(day)} (registrul Comisiei: {date_ro(register)})"


def volatile_count(text: str) -> Markup:
    """O distanță față de azi („peste 12 zile”, „acum 3 zile”, „azi”) cu numărătoarea marcată `data-volatil`:
    în amprentă rămâne starea (viitor, azi, trecut), nu numărul zilelor."""
    m = re.fullmatch(r"(peste|acum) (.+)", text)
    if not m:
        return Markup.escape(text)
    return Markup(f"{m.group(1)} <span data-volatil>{Markup.escape(m.group(2))}</span>")  # noqa: S704


def site_address(path: str = "") -> str:
    """Adresa pe care o tipărește o imagine de distribuit, fără schemă: 'stadiulazi.ro/directiva/32023L2225'."""
    return f"{SITE_URL}/{path}".split("//", 1)[1].rstrip("/")


def _env() -> Environment:
    env = Environment(
        loader=FileSystemLoader(ROOT / "templates"),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["date_ro"] = date_ro
    env.filters["volatile_in"] = volatile_in
    env.filters["volatile_count"] = volatile_count
    env.filters["date_la"] = date_la
    env.filters["date_alt"] = date_alt
    env.filters["zile_date"] = zile_date
    env.filters["cu_registrul"] = cu_registrul
    env.filters["zile_vechi"] = zile_vechi
    env.filters["preluate_la"] = preluate_la
    env.filters["temei_vechi"] = temei_vechi
    env.globals["late_register"] = None  # ziua registrului, numai când e mai veche decât ediția; build_site o setează
    env.globals["text_note"] = text_note
    env.globals["series_path"] = None  # legăturile spre seria pe ani (D-025) apar numai când build_site o scrie
    env.globals["matrix_path"] = None  # la fel, spre procedurile deschise după tip și stadiu (D-029)
    env.globals["text_source_label"] = text_source_label
    env.globals["mae_auto_text"] = MAE_AUTO_TEXT
    env.globals["mae_absence_auto_text"] = MAE_ABSENCE_AUTO_TEXT
    env.filters["date_short"] = date_short
    env.filters["css_string"] = css_string
    env.filters["distinct_acts"] = distinct_acts
    env.filters["zile"] = zile
    env.filters["pages"] = pages
    env.filters["case_deadline"] = case_deadline
    env.filters["cate"] = cate
    env.filters["unitate"] = unitate
    env.filters["in_litere"] = number_word_f
    env.filters["country_name"] = lambda code: BY_CODE[code].name_ro
    env.filters["act_number"] = act_number
    env.filters["article_ro"] = texts.article_ro
    env.filters["eur"] = eur
    env.filters["nr"] = nr
    env.globals["withdrawal"] = withdrawal
    env.filters["zile_nr"] = zile_nr
    env.filters["cate_nr"] = cate_nr
    env.filters["date_abbr"] = date_abbr
    env.filters["day_month_abbr"] = day_month_abbr
    env.filters["penalty_per"] = penalty_per
    env.globals["kinds"] = CASE_KIND_RO
    env.globals["stage_groups"] = stage_groups
    env.globals["no_act"] = NO_ACT
    env.filters["board_title"] = board_title
    env.globals["tile_map"] = TILE_MAP
    # Adresele resurselor poartă un hash al fișierelor statice, ca o foaie de stiluri sau un script nou să nu
    # fie servit niciodată în varianta învechită.
    env.globals["v"] = hashlib.sha256(b"".join(f.read_bytes() for f in sorted((ROOT / "static").iterdir()))).hexdigest()[:10]
    env.globals["tema_js"] = Markup(TEMA_JS)  # noqa: S704 — textul fix din templates/_tema.js, al cărui hash e în CSP
    env.globals["recent_days"] = RECENT_DAYS
    env.globals["months_text"] = months_text
    env.globals["site_url"] = SITE_URL
    env.globals["calendar_webcal"] = re.sub(r"^https?://", "webcal://", f"{SITE_URL}/{CALENDAR_PATH}")
    env.globals["site_name"] = SITE_NAME
    env.globals["feed_title"] = FEED_TITLE
    env.globals["site_descriptor"] = SITE_DESCRIPTOR
    env.globals["logo_name"] = LOGO_NAME
    env.globals["regs"] = None  # build_site îl setează când există pagini de regulament
    env.globals["state_page"] = False
    env.globals["edition"] = None  # ziua datelor, în antet; build_site o setează
    env.globals["register_until"] = "data ediției"  # până când merg procedurile, pe planșa și în fișa numai din registru
    env.globals["checks"] = check_schedule()
    env.filters["site_address"] = site_address
    env.filters["directive_title"] = directive_title
    env.filters["regulation_title"] = regulation_title
    env.filters["official_number"] = official_number
    env.filters["genitive_lower"] = genitive_lower
    env.filters["regulation_number"] = regulation_number
    env.filters["directive_description"] = directive_description
    env.filters["regulation_description"] = regulation_description
    env.filters["ld_json"] = ld_json
    return env


TITLE_MAX = 60  # caracterele dinaintea „ – Stadiu la zi” din <title>; Google taie titlurile mai lungi


def directive_title(d) -> str:
    """<title>-ul fișei unei directive, fără numele site-ului (decizia de design din 2026-12-02): numărul în forma
    oficială întâi (official_number), apoi acronimul verificat sau numele scurt, și România; ce nu încape în
    TITLE_MAX cade, în ordinea: numele scurt, „transpunere”, „în România”, acronimul."""
    number = official_number(d)
    named = f"{number} ({d.acronym.text})" if d.acronym else number
    options = [f"{named} – transpunere în România", f"{named} în România", named, number]
    # numele scurt al unei directive fără versiune românească vine din titlul englezesc
    if not d.acronym and not d.title_in_english:
        options.insert(0, f"{number} în România – {d.short_name_ro}")
    return next((t for t in options if len(t) <= TITLE_MAX), options[-1])


REG_TITLE_MAX = 75  # regulamentele nu au nume scurte scrise de mână: numărul și începutul subiectului
EN_REGULATION = (("Regulation No", "Regulamentul nr."), ("(EEC)", "(CEE)"), ("(EAEC)", "(CEEA)"))


def regulation_number(g) -> str:
    """Numărul oficial al regulamentului, în română: cel din titlu (Regulation.official_ro); pentru un regulament
    fără versiune românească („Regulation No 31 (EEC), 11 (EAEC)”), cu termenii din citarea românească a
    Jurnalului Oficial („Regulamentul nr. 31 (CEE), 11 (CEEA)”)."""
    out = g.official_ro.replace("Regulamentul de Punere în Aplicare", "Regulamentul de punere în aplicare")
    for en, ro in EN_REGULATION:
        out = out.replace(en, ro)
    return out


def shorten(text: str, room: int) -> str:
    """Textul întreg dacă încape în `room` caractere, altfel tăiat la ultimul cuvânt întreg, cu „…”."""
    if len(text) <= room:
        return text
    return text[:room - 1].rsplit(" ", 1)[0].rstrip(" ,;:–-") + "…"


def regulation_title(g) -> str:
    """<title>-ul fișei unui regulament, fără numele site-ului: numărul oficial, apoi subiectul (numele scurt, tăiat
    dacă nu încape în REG_TITLE_MAX); fără subiect pentru un regulament cu titlul numai în engleză."""
    number = regulation_number(g)
    if g.title_in_english:
        return number
    return f"{number} – {shorten(g.short_name_ro, REG_TITLE_MAX - len(number) - 3)}"


DESCRIPTION_MAX = 160  # <meta name="description">: Google arată în jur de 155 de caractere
SUBJECT_MIN = 20  # sub atâtea caractere libere, descrierea rămâne fără subiect, nu cu un cuvânt tăiat


def _sentence(text: str, room: int) -> str:
    """Numele scurt ca frază în `room` caractere: cu punct la sfârșit, afară de cazul în care a fost tăiat („…”)."""
    if room < SUBJECT_MIN:
        return ""
    out = shorten(text.rstrip("."), room - 1)
    return out if out.endswith("…") else out + "."


def directive_description(report: DirectiveReport) -> str:
    """Descrierea scurtă a fișei (meta description, og:description): actul și un fapt verificabil de pe pagină,
    stadiul României așa cum îl arată fișa, după registrul Comisiei. Rezumatul întreg rămâne în JSON-LD."""
    d = report.directive
    ro = next(s for s in report.statuses if s.country == "RO")
    head = official_number(d) + (f" ({d.acronym.text})" if d.acronym else "")
    # „Termen neîmplinit” vine din termenul înregistrat în EUR-Lex; celelalte stadii, din registrul Comisiei
    source = "după termenul din EUR-Lex" if ro.stage == Stage.not_due else "după registrul Comisiei"
    tail = f" Stadiul României: „{ro.stage_label_ro}”, {source}."
    if len(head) + 1 + len(tail) > DESCRIPTION_MAX:
        head = official_number(d)  # fără loc nici pentru acronim: numărul și stadiul
    subject = "" if d.title_in_english else _sentence(d.short_name_ro, DESCRIPTION_MAX - len(head) - len(tail) - 3)
    return (f"{head} – {subject}" if subject else head + ".") + tail


def regulation_description(report: RegulationReport) -> str:
    """Descrierea scurtă a fișei unui regulament: numărul, subiectul și următorul termen înregistrat în EUR-Lex; fără
    termen viitor, stadiul României când are o procedură deschisă, altfel cele 27 de state."""
    g = report.regulation
    ro = next(s for s in report.statuses if s.country == "RO")
    upcoming = [t.date for t in g.deadlines if t.date >= report.retrieved]
    lead = lead_case(ro.cases, None) if ro.stage in OPEN_STAGES else None
    # ca pe fișă: etapa numai când procedura are decizii în registru, altfel „procedură deschisă”
    tail = (f" Următorul termen: {date_ro(upcoming[0])}." if upcoming
            else f" Stadiul României: „{ro.stage_label_ro}”." if lead and lead.decisions
            else " România: procedură deschisă." if ro.stage in OPEN_STAGES
            else " Cele 27 de state, cu sursele oficiale.")
    head = regulation_number(g)
    subject = "" if g.title_in_english else _sentence(g.short_name_ro, DESCRIPTION_MAX - len(head) - len(tail) - 3)
    return (f"{head} – {subject}" if subject else head + ".") + tail


def render_home(env: Environment, reports: list[DirectiveReport], areas: dict[str, str], sanctions: dict | None = None,
                home: dict | None = None) -> str:
    return external_links_in_new_tab(env.get_template("index.html").render(
        root="", sanctions=sanctions, ld=home_ld(), **(home or home_context(reports, areas))))


def render_not_found(env: Environment) -> str:
    """`404.html`, pagina pentru o adresă pe care site-ul nu o are. Cloudflare Pages răspunde la o astfel de
    adresă cu cel mai apropiat `404.html` urcând în arbore și cu codul HTTP 404; fără niciunul în vârf, ia site-ul
    drept o aplicație cu o singură pagină și răspunde cu prima pagină și codul HTTP 200 (văzut la 2026-11-28:
    prima pagină a venit fără stiluri, cu legăturile ei relative ducând nicăieri, iar un fișier de date lipsă a
    venit înapoi ca HTML). Pagina este servită la orice adâncime, deci legăturile ei nu pot fi relative ca ale
    oricărei alte pagini: pornesc de la rădăcina site-ului, care este calea din SITE_URL ("/" dacă site-ul nu
    este publicat într-un folder)."""
    root = urlsplit(SITE_URL).path.rstrip("/") + "/"
    return external_links_in_new_tab(env.get_template("404.html").render(root=root))


def web_manifest() -> dict:
    """Manifestul aplicației web, pentru pictogramele de pe ecranul de start (Android). Adresele sunt relative la
    manifest (static/), deci site-ul poate sta și într-un folder. Nu face din site o aplicație: se deschide în browser."""
    return {
        "name": SITE_NAME,
        "short_name": SITE_NAME,
        "description": SITE_DESCRIPTOR,
        "lang": "ro",
        "start_url": "../",
        "scope": "../",
        "display": "browser",
        "background_color": "#f7f2e8",
        "theme_color": "#f7f2e8",
        "icons": [
            {"src": "icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
    }


# Minificarea foilor de stiluri la construire, fără dependențe: comentariile ies, spațiile se strâng, iar cele de lângă
# { } ; , dispar (în afară de cel de după un token terminat în „:”). Șirurile ("…", '…') rămân neatinse. Spațiile din jurul lui : rămân (în selectori, „a :hover” nu e
# „a:hover”, iar în @supports selector(: hover) spațiul face condiția falsă), la fel cele din jurul lui + - > ~ (calc(),
# combinatori), „;” de dinaintea lui „}” (poate fi în valoarea unei proprietăți personalizate) și spațiul unei valori
# goale („--x: ;”). Un comentariu lipit de doi tokeni („1px/**/2px”) rămâne „/**/”, ca tokenii să nu se unească.
# Spațiile sunt numai cele ale CSS (spațiu, tab, rânduri noi): U+00A0 nu e unul. Ce minificatorul n-ar ști să strângă
# fără risc oprește construirea: un url( neurmat (peste spații, fără comentarii) de un șir, un „\” în afara șirurilor, un șir sau un comentariu
# neînchis. tests/test_viteza.py verifică în Chromium că regulile foilor minificate sunt aceleași.
_CSS_SPACE = " \t\n\r\f"
_CSS_TOKEN = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|/\*.*?\*/|[ \t\n\r\f]+|[{};,]'
                        r'|[^"\'/ \t\n\r\f{};,]+|/', re.S)
_CSS_URL = re.compile(r"(?<![\w-])url\(", re.I)
_CSS_TIGHT = frozenset("{};,")


def minify_css(css: str) -> str:
    tokens = _CSS_TOKEN.findall(css)
    if "".join(tokens) != css:
        raise ValueError("minify_css: șir sau comentariu neînchis")
    out: list[str] = []
    after_comment = False
    for i, tok in enumerate(tokens):
        if tok[0] in "\"'":
            pass
        elif tok.startswith("/*"):
            after_comment = True
            continue
        elif tok == "/" and tokens[i + 1:i + 2] and tokens[i + 1].startswith("*"):
            raise ValueError("minify_css: comentariu neînchis")
        elif "\\" in tok:
            raise ValueError(f"minify_css: „\\” în afara unui șir: {tok!r}")
        else:
            for url in _CSS_URL.finditer(tok):
                following = next((t for t in tokens[i + 1:] if t.strip(_CSS_SPACE)), "")  # numai spațiile CSS; un comentariu nu
                if url.end() != len(tok) or not following or following[0] not in "\"'":
                    raise ValueError(f"minify_css: url( trebuie urmat direct de o adresă între ghilimele: {tok!r}")
        if not tok.strip(_CSS_SPACE):
            if out and out[-1] != " " and out[-1] not in _CSS_TIGHT:
                out.append(" ")
            after_comment = False
            continue
        if after_comment and out and out[-1] != " " and out[-1] not in _CSS_TIGHT and tok not in _CSS_TIGHT:
            out.append("/**/")  # fără el, „1px/**/2px” ar deveni „1px2px”
        after_comment = False
        if tok in _CSS_TIGHT and out and out[-1] == " " and not (len(out) > 1 and out[-2].endswith(":")):
            out.pop()
        out.append(tok)
    return "".join(out).strip(_CSS_SPACE)


# Scriptul inline din <head> (templates/_tema.js): clasa `js`, `data-clic` și tema aleasă, înainte de desenare, fără o cerere care
# blochează afișarea. CSP-ul îl permite numai prin hash-ul lui, deci textul se pune în pagină octet cu octet.
TEMA_JS = (ROOT / "templates" / "_tema.js").read_text(encoding="utf-8").strip()
TEMA_JS_HASH = "sha256-" + base64.b64encode(hashlib.sha256(TEMA_JS.encode()).digest()).decode()

# Antetele HTTP de securitate pentru Cloudflare Pages (`_headers`; GitHub Pages ignoră fișierul). Rulează
# numai scripturile de pe aceeași origine și scriptul inline al temei (prin hash); stilurile au nevoie de 'unsafe-inline' pentru atributele style de
# pe prima pagină și pentru elementul <style> inline al infograficului. Cloudflare Web Analytics, odată
# activat, are nevoie de static.cloudflareinsights.com în script-src și de cloudflareinsights.com în connect-src.
HEADERS = f"""/*
  Content-Security-Policy: default-src 'self'; script-src 'self' '{TEMA_JS_HASH}'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'
  Strict-Transport-Security: max-age=31536000; includeSubDomains
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin
  Permissions-Policy: camera=(), microphone=(), geolocation=(), interest-cohort=()
"""

# RFC 9116. Raportările merg la raportarea privată a vulnerabilităților din repo; reînnoit la fiecare construire.
SECURITY_TXT = """Contact: https://github.com/sleonte/stadiulazi/security/advisories/new
Expires: {expires}T00:00:00Z
Policy: https://github.com/sleonte/stadiulazi/blob/main/SECURITY.md
Preferred-Languages: ro, en
"""


# --- Toate procedurile împotriva României (proceduri/) ----------------------------------------------
# Câte un rând pentru fiecare procedură din registrul Comisiei, oricare ar fi actul la care este încadrată,
# cele mai noi primele, după data primei ei decizii (anul din număr poate fi altul: 59 din 843, 2026-11-21).
# Stadiul este al procedurii înseși: ultima ei decizie sau, după închidere, "Clasarea cauzei".

CASE_STAGES = [Stage.fines, Stage.referred, Stage.reasoned_opinion, Stage.formal_notice, Stage.case_closed]
KIND_ORDER = [CaseKind.non_communication, CaseKind.non_conformity, CaseKind.bad_application, CaseKind.other_law]


# D-023: procedurile de necomunicare în care, dacă decide sesizarea Curții, Comisia poate cere o sumă forfetară sau o
# penalitate încă de la prima sesizare (art. 260 alin. (3) TFUE). Alegem după ce scrie registrul în decizia care dă
# stadiul curent, exact „Art. 258-260(3) TFEU” (cu spațiile și liniuța normalizate; fișa D-023), nu
# după tipul procedurii: unele avize de necomunicare sunt etichetate „Art. 258 TFEU” simplu (INFR(2025)0360).
MARK_260_3 = re.compile(r"Art\.\s*258\s*[-‐‑–]\s*260\s*\(\s*3\s*\)\s*TFEU")
PRE_REFERRAL = (Stage.formal_notice, Stage.reasoned_opinion)


def stage_decision_label(c) -> str | None:
    """Eticheta englezească a deciziei care dă stadiul curent (ultima decizie explicită în acel stadiu: o amânare sau
    o retragere a sesizării, care readuce stadiul, și deciziile care îl păstrează nu contează); None când registrul
    nu o dă (un raport vechi, fără răspunsul englezesc)."""
    def explicit(d) -> bool:
        if not d.type_en:
            return True
        try:
            return classify(d.type_en) not in (BACK, KEEP)
        except ValueError:  # registrul oprește rularea la un tip necunoscut (parse_cases); aici e o probă de test
            return True
    dec = next((d for d in reversed(c.decisions) if d.stage == c.stage and explicit(d)), None)
    return dec.type_en if dec and dec.type_en else None


def marked_260_3(c) -> bool:
    """Deschisă, de necomunicare, la punere în întârziere sau la aviz motivat, fără nicio decizie de sesizare a
    Curții în istoric, iar decizia care dă stadiul curent trimite la art. 260 alin. (3)."""
    if not c.active or c.kind != CaseKind.non_communication or c.stage not in PRE_REFERRAL:
        return False
    if any(d.stage in (Stage.referred, Stage.fines) for d in c.decisions):
        return False
    return bool(MARK_260_3.search(stage_decision_label(c) or ""))


def case_anchor(number: str) -> str:
    """Ancora rândului unei proceduri pe proceduri/: INFR(2024)4004 -> infr-2024-4004 (D-024). Vine numai din numărul
    oficial, deci nu se schimbă când se schimbă titlul, stadiul sau anul sub care e grupată procedura."""
    return re.sub(r"[^a-z0-9]+", "-", number.lower()).strip("-")


CARD_STEPS = 4


ART_258 = re.compile(r", art\. 258 TFUE$")


def case_card(number: str, row: dict, card: CaseCard, case: Case, retrieved: date, ours: tuple[Case, date] | None) -> dict:
    """Cardul unei proceduri (D-024, varianta A), din istoricul registrului (`case`). `ours`: aceeași procedură de pe
    pagina unui act de la noi, cu ziua ei; de acolo vine numai ce s-a găsit în Cellar pentru exact același număr de
    cauză. Pentru o cauză care nu e acolo nu se spune nimic despre o hotărâre."""
    def label(d: Decision) -> str:
        # Temeiul obișnuit (art. 258) se spune o dată; altul rămâne lângă decizie: deosebește procedura de sancționare.
        text = ART_258.sub("", re.sub(r"\s*\+ Comunicat de presă$", "", d.label_ro))
        return re.sub(r"^Sesizarea Curții", "Comisia a decis sesizarea Curții", text) if is_referral(d) else text

    steps = [{"date": d.date, "label": label(d), "memo_url": d.memo_url} for d in case.decisions]
    courts: dict[str, dict] = {}
    for ref in case.decisions:
        if not ref.court_case:
            continue
        seen = [d for d in ours[0].decisions if d.court_case == ref.court_case] if ours and court.candidates(ref.court_case) else []
        gone = withdrawal(case, ref)
        courts[ref.court_case] = {
            "case": ref.court_case, "referred": ref.date, "url": str(ref.court_url) if ref.court_url else None,
            "docs": f"https://eur-lex.europa.eu/search.html?text={quote(ref.court_case, safe='')}&scope=EURLEX&type=quick&lang=ro",
            "filing": card.court if card.court and card.court.case == ref.court_case else None,
            "checked": ours[1] if seen else None, "ruling": next((d.court_ruling for d in seen if d.court_ruling), None),
            # O amânare nu e o retragere: numai formularea registrului hotărăște ce se spune.
            "gone": gone, "withdrawn": bool(gone) and gone.type_en.lower().startswith("withdrawal"),
        }
    act = row["pages"][0] if len(row["pages"]) == 1 else None
    if act:
        regulation = act.path.startswith("regulament/")
        act = {"name": f"{'Regulamentul' if regulation else 'Directiva'} {act.official or act.number}", "path": act.path} if act.official or regulation else None
    few = len(steps) <= CARD_STEPS
    # Sesizările cărora registrul nu le dă numărul cauzei; dacă ultima e una dintre ele, cardul nu arată o cauză mai veche.
    referrals = [d for d in case.decisions if is_referral(d)]
    return {
        "card": card, "number": number, "anchor": row["anchor"], "act": act, "courts": list(courts.values()), "retrieved": retrieved,
        "steps": steps, "art_258": any(ART_258.search(re.sub(r"\s*\+ Comunicat de presă$", "", d.label_ro)) for d in case.decisions),
        # Cel mult patru repere pe card: primul și ultimele trei; toate rămân în rândul procedurii.
        "marks": steps if few else [steps[0], *steps[-(CARD_STEPS - 1):]], "all_steps": few,
        "unnumbered": [d.date for d in referrals if not d.court_case],
        "shown": courts[referrals[-1].court_case] if referrals and referrals[-1].court_case else None,
        "source": row["source"],
    }


def state_rows(record: StateRecord) -> list[dict]:
    rows = []
    for x in record.cases:
        c = x.case
        last = c.decisions[-1].date
        court = []
        for d in c.decisions:
            if d.court_case and all(d.court_case != k for k, _ in court):
                court.append((d.court_case, str(d.court_url) if d.court_url else None))
        rows.append({
            "number": c.number, "anchor": case_anchor(c.number), "card": None, "opened": x.opened, "year": x.opened.year, "active": c.active,
            "kind": c.kind, "kind_ro": c.kind_ro, "stage": c.stage, "stage_label": STAGE_LABEL_RO[c.stage],
            "last": last, "recent": (record.retrieved - last).days <= RECENT_DAYS, "court": court,
            "dg": c.lead_dg_ro or "", "title": c.title, "title_ro": x.title_ro, "pages": x.pages, "decisions": c.decisions,
            "source": x.sources[0],
            "mark_260_3": marked_260_3(c), "stage_label_en": stage_decision_label(c),
            "search": _fold(" ".join([c.number, c.title, x.title_ro.text if x.title_ro else "", c.lead_dg_ro or "", *(f"{p.number} {p.official} {p.name}" for p in x.pages),
                                      *(k for k, _ in court)])),
        })
    return rows


def year_bars(rows: list[dict]) -> list[dict]:
    """Procedurile după anul în care au fost deschise, cele mai noi primele, împărțite după stadiul în care
    este fiecare azi."""
    years = sorted({r["year"] for r in rows}, reverse=True)
    top = max((sum(r["year"] == y for r in rows) for y in years), default=1)
    bars = []
    for y in years:
        mine = [r for r in rows if r["year"] == y]
        counts = Counter(r["stage"] for r in mine)
        # Întâi stadiile deschise (cel mai avansat în stânga), apoi procedurile închise.
        parts = [(st, counts[st]) for st in CASE_STAGES if counts[st]]
        bars.append({
            "year": y, "n": len(mine), "open": sum(r["active"] for r in mine),
            "parts": [(st, STAGE_LABEL_RO[st], n, round(100 * n / top, 2)) for st, n in parts],
            "said": "; ".join(f"{STAGE_LABEL_RO[st]}: {n}" for st, n in parts),
        })
    return bars


def state_context(record: StateRecord, cards: dict[str, CaseCard] | None = None,
                  reports: Sequence[DirectiveReport | RegulationReport] = ()) -> dict:
    rows = state_rows(record)
    if len({r["anchor"] for r in rows}) != len(rows):
        raise ValueError("două proceduri din registru au aceeași ancoră pe proceduri/")
    cases = {x.case.number: x.case for x in record.cases}
    for r in rows:
        if card := (cards or {}).get(r["number"]):
            if len(r["decisions"]) < 2:
                print(f"{r['number']}: fără card de distribuit, registrul dă o singură decizie")
                continue
            ours = next(((c, report.retrieved) for report in reports for s in report.statuses if s.country == record.country
                         for c in s.cases if c.number == r["number"]), None)
            r["card"] = case_card(r["number"], r, card, cases[r["number"]], record.retrieved, ours)
            r["search"] += " " + _fold(f"{card.title} {card.summary}")
    by_year: dict[int, list[dict]] = {}
    for r in rows:
        by_year.setdefault(r["year"], []).append(r)
    counts = record.open_by_state
    me = counts[record.country]
    others = {c: n for c, n in counts.items() if c != record.country}
    same = sorted((BY_CODE[c].name_ro for c, n in others.items() if n == me))
    dgs = Counter(r["dg"] for r in rows if r["dg"])
    stage_n = Counter(r["stage"] for r in rows)
    kind_n = Counter(r["kind"] for r in rows)
    first = min(r["opened"] for r in rows)
    newest = max(r["opened"] for r in rows)
    marked = Counter(r["stage"] for r in rows if r["mark_260_3"])
    # Exemplul din sertar: o procedură de necomunicare deschisă, încă înainte de sesizare, a cărei decizie de stadiu
    # nu poartă marcajul (azi INFR(2025)0360); întâi avizele motivate, cele mai noi primele. Niciunul: fără exemplu.
    unmarked = sorted((r for r in rows if r["active"] and r["kind"] == CaseKind.non_communication and r["stage"] in PRE_REFERRAL
                       and not r["mark_260_3"] and r["stage_label_en"] and "260" not in r["stage_label_en"] and not any(d.stage in (Stage.referred, Stage.fines) for d in r["decisions"])),
                      key=lambda r: (r["stage"] != Stage.reasoned_opinion, -r["last"].toordinal()))
    return {
        "marked": {"n": sum(marked.values()), "reasoned_opinion": marked[Stage.reasoned_opinion],
                   "formal_notice": marked[Stage.formal_notice],
                   "example": unmarked[0] if unmarked else None},
        "retrieved": record.retrieved, "rows": rows, "groups": sorted(by_year.items(), reverse=True),
        "bars": year_bars(rows), "total": len(rows), "n_open": sum(r["active"] for r in rows),
        "first": first, "newest": newest, "this_year": sum(r["year"] == record.retrieved.year for r in rows),
        "n_referred_ever": sum(any(d.stage in (Stage.referred, Stage.fines) for d in r["decisions"]) for r in rows),
        "n_court_case": sum(bool(r["court"]) for r in rows),
        "n_on_pages": sum(bool(r["pages"]) for r in rows),
        "stages": [(st, STAGE_LABEL_RO[st], stage_n[st]) for st in CASE_STAGES],
        "kinds": [(k, next(r["kind_ro"] for r in rows if r["kind"] == k), kind_n[k]) for k in KIND_ORDER if kind_n[k]],
        "dgs": sorted(dgs.items(), key=lambda x: _fold(x[0])),
        "years": sorted(by_year, reverse=True),
        "compare": {
            "me": me, "more": sum(n > me for n in others.values()), "fewer": sum(n < me for n in others.values()),
            "same": same, "median": sorted(counts.values())[len(counts) // 2],
            "states": [(c, BY_CODE[c].name_ro, counts[c]) for c in PROTOCOL_ORDER],
        },
        "state_url": lambda code: PUBLIC_STATE_OPEN.format(code=code),
        "sources": record.sources,
    }


def write_state_data(record: StateRecord, out: Path) -> None:
    """Toate procedurile împotriva statului într-un singur CSV, cele mai noi primele, fiecare cu sursa ei."""
    out.mkdir(parents=True, exist_ok=True)
    with (out / "proceduri-romania.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "numar", "prima_decizie", "tip", "tip_ro", "deschisa", "stadiu", "stadiu_ro", "data_ultimei_decizii",
            "cauze_curte", "departament_ro", "titlu_registru", "pagini", "sursa", "preluat_la",
            "marcaj_art_260_3_inainte_de_sesizare", "eticheta_deciziei_de_stadiu_en",
        ])
        for x in record.cases:
            c = x.case
            w.writerow([
                c.number, x.opened.isoformat(), open_data.field_code(c, "kind"), c.kind_ro, open_data.yes_no(c.active),
                open_data.enum_code(c.stage),
                STAGE_LABEL_RO[c.stage], c.decisions[-1].date.isoformat(),
                " ".join(dict.fromkeys(d.court_case for d in c.decisions if d.court_case)),
                c.lead_dg_ro or "", c.title, " ".join(f"{SITE_URL}/{p.path}" for p in x.pages),
                str(x.sources[0].url), record.retrieved.isoformat(),
                open_data.yes_no(marked_260_3(c)), stage_decision_label(c) or "",
            ])


def write_series_data(s: dict, out: Path) -> None:
    """Seria pe ani (D-025): câte un rând pentru fiecare 31 decembrie și unul provizoriu, la ziua preluării. Coloanele
    Comisiei sunt goale unde graficul ei nu a fost verificat."""
    check = s["check"]
    with (out / SERIES_CSV).open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["an", "data_reper", "stare_perioada", "deschise", "initiate_in_perioada", "inchise_in_perioada",
                    "din_deschise_necomunicare", "sursa_registru", "preluat_la", "deschise_comisia", "initiate_comisia",
                    "inchise_comisia", "sursa_comisia", "verificat_la"])
        for p in [*s["years"], s["now"]]:
            w.writerow([p["year"], p["day"].isoformat(), "provizoriu" if p is s["now"] else "an_incheiat", p["n"], p["opened"],
                        p["closed"], p["non_communication"], s["state_url"], s["retrieved"].isoformat(),
                        *([*p["eu"], str(check.source.url), check.source.retrieved.isoformat()] if p["eu"] else [""] * 5)])


# --- Seria pe ani (D-025, infografice/proceduri-deschise-la-sfarsitul-anului/) ---------------------------------------
# Câte proceduri împotriva României erau deschise la 31 decembrie în fiecare an încheiat (pipeline/serie.py). Anul în
# curs stă separat, ca cifră provizorie, la ziua preluării; intră în serie la prima ediție de după 31 decembrie. Unde
# graficul publicat de Comisie arată alt număr (content/serie_comisie.yaml), se spun amândouă, lângă grafic.
SERIES_SLUG = "proceduri-deschise-la-sfarsitul-anului"
SERIES_CSV = "proceduri-deschise-pe-ani.csv"


def _had_open(n: int) -> str:
    return ("nu avea deschisă nicio procedură" if n == 0 else "avea deschisă o procedură" if n == 1
            else f"avea deschise {cate(n, 'procedură', 'proceduri')}")


def series_claim(p: dict) -> str:
    return f"La {date_ro(p['day'])}, Comisia Europeană {_had_open(p['n'])} împotriva României."


def _series_span(s: dict) -> str:
    return f"{s['first']}–{s['last']}" if s["first"] != s["last"] else str(s["last"])


def series_context(s: dict) -> dict:
    """Ce arată planșa și fișa: graficul la trei mărimi, textul lui alternativ și rândul diferenței."""
    years, diffs = s["years"], s["diffs"]
    peak = max(years, key=lambda p: p["n"])  # la egalitate, primul an
    span = _series_span(s)
    alt = f"Grafic cu bare pentru {span}, la 31 decembrie. În {years[-1]['year']}: {years[-1]['n']}."
    if len(years) > 1:
        alt = (f"Grafic cu bare pentru {span}, la 31 decembrie. Primul an: {years[0]['n']}; cel mai mare număr: {peak['n']}, în "
               f"{peak['year']}; ultimul an: {years[-1]['n']}.")
    one = diffs[0] if len(diffs) == 1 else None
    board = (f"{one['year']}: {one['n']} din registru, {one['eu'][0]} în graficul Comisiei." if one else
             f"Graficul Comisiei arată alt număr: {_si([f'{p['eu'][0]} în {p['year']}' for p in diffs[:4]])}"
             f"{'; toate diferențele sunt în fișă' if len(diffs) > 4 else ''}." if diffs else "")
    flows = [f"{'inițiate' if f['kind'] == 'opened' else 'închise'} în {f['year']}, {f['n']} în registru și {f['eu']} în grafic" for f in s["flows"]]
    return {
        "w": 1080, "h": 1080, "retrieved": s["retrieved"], "s": s, "flows": f"{'La fel diferă și' if diffs else 'Diferă'} procedurile {'; '.join(flows)}." if flows else "", "span": span, "title": "Proceduri deschise la sfârșitul anului",
        "chart_alt": alt, "diff_board": board,
        "wide": serie.chart(s, 850, 318, 38, 6, 25, 30, gap=60, fill=120),
        "narrow": serie.chart(s, 358, 220, 27, 4, 23, 30, gap=48, fill=110),
        "board": serie.board_charts(s, 984, 350, 48, 12, 29, 45),
    }


def series_sheet(ctx: dict, sources: list) -> dict:
    s = ctx["s"]
    return _sheet(
        SERIES_SLUG, ctx["title"],
        "Toate procedurile Comisiei Europene împotriva României" + (", de la aderarea la UE în 2007." if s["first"] == 2007 else f", din {s['first']}."),
        series_claim(s["years"][-1]), "registrul Comisiei Europene", sources, f"infografice/{SERIES_SLUG}/plansa.html", ctx["w"], ctx["h"],
        "Toate procedurile împotriva României din registrul Comisiei, de orice tip, inclusiv cele care nu privesc un act urmărit de site.",
        {"value": ctx["span"], "line": "proceduri deschise la fiecare 31 decembrie", "source": "Registrul Comisiei"},
        kind="serie", c=ctx, now_claim=series_claim(s["now"]),
        png_alt=f"{ctx['chart_alt']} {series_claim(s['now'])} Valorile sunt în Tabelul pe ani, pe această pagină.", csv=f"date/{SERIES_CSV}")


# --- Pagina Pentru presă (presa/) -------------------------------------------------------------------
# Cifrele pe care le arată celelalte pagini, ca propoziții de citat. Fiecare vine din contextul din care
# este generată o altă pagină (prima pagină, proceduri/, sancțiuni/), deci un număr de aici nu poate diferi
# de pagina care îl arată integral; fiecare are lângă ea sursele oficiale, zilele în care au fost preluate
# și acea pagină. Un singur număr se face aici și nu apare nicăieri altundeva: câte dintre directivele
# "la fel" au termenul încă neîmplinit.

def _si(items: list[str]) -> str:
    """'a', 'a și b', 'a, b și c'."""
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} și {items[-1]}"


def _cele(n: int, singular: str, plural: str) -> str:
    """'cele 254 de directive urmărite'; una singură este 'singura directivă urmărită' (substantive feminine)."""
    return f"singura {singular}" if n == 1 else f"cele {cate(n, singular, plural)}"


def _get(source, key: str):
    return source.get(key) if isinstance(source, dict) else getattr(source, key, None)


def retrieved_days(sources: list) -> str:
    """Zilele în care au fost preluate sursele, fiecare o dată: un rând copiat le numește pe ele, nu ziua rulării. Când
    registrul Comisiei este mai vechi decât EUR-Lex (nu a răspuns la rulare), ziua lui este numită ca a lui."""
    days = {url: {_get(s, "retrieved") for s in sources if str(_get(s, "url")).startswith(url)} for url in (CELLAR_URL, REGISTER_URL)}
    if all(len(d) == 1 for d in days.values()) and (register := min(days[REGISTER_URL])) < min(days[CELLAR_URL]):
        rest = sorted({_get(s, "retrieved") for s in sources if not str(_get(s, "url")).startswith(REGISTER_URL)})
        return f"{_si([date_ro(d) for d in rest])}; registrul Comisiei, la {date_ro(register)}"
    return _si([date_ro(d) for d in sorted({_get(s, "retrieved") for s in sources})])


def _fact(group: str, text: str, cite: str, sources: list, page: tuple[str, str], summary: bool = False,
          from_court: bool = False, volatile: tuple[str, ...] = (), note: str = "", selection: dict | None = None) -> dict:
    """O propoziție de citat. `from_court`: printre sursele ei este o hotărâre a Curții (numai atunci pagina și
    rezumatul numesc Curtea ca sursă). `volatile`: ziua preluării, scrisă în propoziție, pe care pagina o marchează
    `data-volatil` (filtrul volatile_in); celelalte date din text rămân în amprentă. `note`: ce trebuie știut ca să
    fie citită corect (regula, ce numără), arătat imediat sub propoziție și copiat cu ea, nu în rezumat.
    `selection`: lista din Registrul nostru din spatele cifrei (`{label, path, day}`), arătată și copiată separat de
    surse, fiindcă nu este una oficială și se schimbă cu fiecare ediție (D-031)."""
    return {"group": group, "text": text, "cite": cite, "sources": list(sources), "page": page, "summary": summary,
            "from_court": from_court, "volatile": volatile, "note": note, "selection": selection}


def _selection_line(x: dict) -> str:
    """Rândul copiat al unei selecții din pagina Directive; adresa întreagă, cu filtrele ei (page_address le-ar scoate)."""
    return f"{x['label']} ({SITE_URL}/{x['path']}). Date EUR-Lex din {date_ro(x['day'])}. Selecția se actualizează."


# Punctul de interogare Cellar nu arată nimic unui om: rămâne sursa numită pe pagină, dar textul copiat trimite,
# în locul lui, la pagina site-ului care arată cifra și sursele ei.
QUERY_ENDPOINTS = ("https://publications.europa.eu/webapi/rdf/sparql",)


def _public(sources: list) -> list:
    return [s for s in sources if str(_get(s, "url")) not in QUERY_ENDPOINTS]


def page_address(path: str) -> str:
    """Adresa de citat a paginii care arată o cifră, fără ancoră, filtru sau „index.html”: 'stadiulazi.ro/proceduri'."""
    path = re.split(r"[#?]", path, maxsplit=1)[0].removesuffix("index.html")
    return site_address(path)


def eur_words(n: int) -> str:
    """O sumă în euro, scrisă cum o scrie presa: '3 milioane de euro', '1,5 milioane de euro', '600 de euro'."""
    if n >= 1_000_000 and n % 100_000 == 0:
        if n == 1_000_000:
            return "1 milion de euro"
        if n % 1_000_000:
            return f"{n / 1_000_000:g}".replace(".", ",") + " milioane de euro"
        return f"{cate(n // 1_000_000, 'milioane', 'milioane')} de euro"
    return cate(n, "euro", "euro").replace(str(n), nr(n), 1)


def check_facts(facts: list[dict]) -> None:
    """Surse pentru tot: dacă o propoziție oferită spre citare nu are niciuna, construirea eșuează."""
    for f in facts:
        if not f["text"].strip() or not f["cite"].strip():
            raise ValueError(f"pagina Pentru presă: o propoziție din „{f['group']}” nu are text sau nu numește nicio sursă")
        if not f["sources"]:
            raise ValueError(f"pagina Pentru presă: nicio sursă pentru „{f['text'][:60]}…”")
        for s in f["sources"]:
            if not (_get(s, "label") and _get(s, "url") and _get(s, "retrieved")):
                raise ValueError(f"pagina Pentru presă: o sursă fără denumire, legătură sau dată pentru „{f['text'][:60]}…”")


# Deciziile „suplimentare” (Additional formal notice / reasoned opinion), spuse în propoziția „Ultimului pachet”, cu
# acordul substantivului: „una suplimentară” la puneri, „unul suplimentar” la avize.
PACKAGE_EXTRA = {
    Stage.formal_notice: ("una suplimentară", "punere în întârziere suplimentară"),
    Stage.reasoned_opinion: ("unul suplimentar", "aviz motivat suplimentar"),
}


def latest_package_context(state: StateRecord | None, editions: list[dict]) -> dict | None:
    """„Ultimul pachet” de pe /presa/: cea mai nouă ediție, aleasă din toate deciziile privind România din registru
    (nu numai cele ale actelor urmărite), cu aceeași regulă de grupare ca planșele (group_packages), toate deciziile ei
    și o propoziție de citat. Fișa datată a ediției (D-016) e legată când are o zi comună cu ea."""
    if state is None:
        return None
    rows = package_all_decisions(state, PACKAGE_FROM, state.retrieved)
    if not rows:
        return None
    rows = sorted(group_packages(rows)[-1], key=_package_order)
    days = sorted({r["date"] for r in rows})
    counts = Counter(r["group"] for r in rows)
    parts = []
    for g in PACKAGE_ORDER:
        if counts[g]:
            part = cate(counts[g], *PACKAGE_COUNT[g])
            extra = sum(r["extra"] for r in rows if r["group"] == g)
            if extra and g in PACKAGE_EXTRA:
                one, single = PACKAGE_EXTRA[g]
                if counts[g] > 1:
                    part += f" (dintre care {one if extra == 1 else f'{extra} suplimentare'})"
                else:
                    part = cate(1, single, single)
            parts.append(part)
    when = _days_ro(days)
    said_when = f"Între {when.replace('–', ' și ', 1)}" if len(days) > 1 else f"La {when}"
    text = (f"{said_when}, Comisia Europeană a luat {cate(len(rows), 'decizie', 'decizii')} privind România în procedurile "
            f"de constatare a neîndeplinirii obligațiilor: {_si(parts)}.")
    memos = list({romania.press_key(r["memo"]): r["memo"] for r in sorted(rows, key=lambda r: r["date"]) if r["memo"]}.values())
    register = list(state.sources)
    sources = [*register, *({"label": "Comisia Europeană, comunicatul pachetului de proceduri", "url": m,
                             "retrieved": state.retrieved} for m in memos)]
    check_facts([_fact("Ultimul pachet", text, "registrul Comisiei Europene", sources, ("", "presa/"))])
    edition = next((ed for ed in reversed(editions) if set(ed["days"]) & set(days)), None)
    sheet = f"infografice/pachet/{edition['key']}/" if edition else None
    return {
        "title": "Ultimul pachet" if memos else "Ultimele decizii", "when": when, "days": days, "text": text,
        "register": register, "memos": memos, "rows": rows, "n": len(rows),
        "sheet": {"page": sheet, "n": edition["n"]} if edition else None,
        # Citarea trimite la fișa datată a ediției, care arată aceleași decizii și rămâne la adresa ei; la /presa/
        # numai când ediția nu are fișă.
        # Lista deciziilor merge cu citatul: după ce secțiunea trece la pachetul următor, fiecare număr se verifică în
        # registru (căutarea după număr e o adresă publică verificată; cea după dată nu este).
        "to_copy": "\n".join([text, "Deciziile: " + "; ".join(
            f"{r['case']} ({r['short'][:1].lower() + r['short'][1:]}{', ' + date_short(r['date']) if len(days) > 1 else ''})"
            for r in rows) + ".", f"Sursa: registrul Comisiei Europene, date preluate la {retrieved_days(sources)} "
                               f"({SITE_NAME}, {page_address(sheet or 'presa/')}).", _links(_public(sources))]),
    }


def press_context(reports: list[DirectiveReport], areas: dict[str, str], sanc: dict,
                  state: StateRecord | None = None, regs: dict | None = None, editions: list[dict] | None = None,
                  home: dict | None = None, series: dict | None = None) -> dict:
    home = home or home_context(reports, areas)
    day = home["retrieved"]
    registers = home["sources"]  # EUR-Lex (Cellar), apoi registrul Comisiei
    by_celex = {r.directive.celex: r.directive for r in reports}
    n, n_past, ro = home["n"], home["n_past"], home["ro_state"]
    w0, w1 = home["window"]
    both = "registrul Comisiei Europene și EUR-Lex"
    labels = {st.value: label for st, label in STAGE_LABEL_RO.items()}
    # Ce sunt "directive urmărite": spus întâi și din nou în rezumat, ca niciun număr de mai jos să nu fie
    # citit ca parte din toate directivele UE.
    facts = [_fact(
        "Directive",
        f"Site-ul urmărește {cate(n, 'directivă', 'directive')} {'a' if n == 1 else 'ale'} Uniunii Europene: toate cele cu termen de "
        f"transpunere între {date_ro(w0)} și {date_ro(w1)}, plus orice altă directivă pentru care Comisia Europeană are încă o "
        "procedură deschisă împotriva cel puțin unui stat.",
        both, registers, ("Metodologie: ce directive urmărim", "metodologie/#directive"), summary=True)]

    # Propoziția primei pagini, cu "urmărite" spus în ea: un citat stă singur.
    others = f"{cate(home['n_more'], 'stat are', 'state au')} mai multe, {cate(home['n_fewer'], 'stat are', 'state au')} mai puține"
    if home["n_same"]:
        others += f", {cate(home['n_same'], 'stat are', 'state au')} tot {ro['open']}"
    # Fără paranteza primei pagini, care nu se poate cita: câte n-au nicio dată în EUR-Lex spune nota.
    n_undated = home["n_undated"]
    facts.append(_fact(
        "Directive",
        f"România are cel puțin o procedură deschisă a Comisiei Europene la {ro['open']} din "
        f"{_cele(n_past, 'directivă urmărită', 'directive urmărite')} cu termenul trecut"
        f"{' sau fără termen principal' if n_undated else ''}; {others}.",
        both, registers, ("Unde este România: cele 27 de state", "index.html#h-eu"), summary=True,
        note=("Cifrele numără directive, nu proceduri: o procedură poate privi mai multe directive, iar o directivă poate "
              "avea mai multe proceduri."
              + (f" {cate(n_undated, 'directivă nu are', 'directive nu au')} termen principal: EUR-Lex nu "
                 f"{'îi' if n_undated == 1 else 'le'} înregistrează nicio dată de transpunere." if n_undated else ""))))

    # Banda primei pagini, stadiu cu stadiu, sub denumirile oficiale.
    at_stage = [f"„{label}” la {k}" for _, label, k in home["band"] if k]
    quiet = [f"„{labels[st.value]}”" for st in (Stage.due_no_action, Stage.case_closed) if home["ro_counts"][st.value]]
    facts.append(_fact(
        "Directive",
        f"La {_cele(n, 'directivă urmărită', 'directive urmărite')}, stadiul României este: {_si(at_stage)}."
        + (f" {_si(quiet)} înseamnă doar că în registrul Comisiei nu figurează o procedură deschisă."
           if quiet else ""),
        both, registers, ("Directive după stadiul României", "registru/?ro=toate")))

    # Regula este cea a metodologiei ("România față de celelalte state"), întreagă: fără scară și fără
    # egalitate, cele trei numere nu pot fi citite.
    cmp = home["compare_counts"]
    same_future = sum(r["due"] == "future" and r["compare"] == "same" for r in home["rows"])
    # Propoziția de citat spune ce se compară și după ce; regula întreagă a metodologiei („România față de
    # celelalte state”) stă imediat sub ea și se copiază cu ea (decizia proprietarului, 2026-12-12).
    facts.append(_fact(
        "Directive",
        f"După stadiul procedurilor Comisiei Europene, față de cele mai multe state România este „înainte” la {cmp['ahead']} din "
        f"{_cele(n, 'directivă urmărită', 'directive urmărite')}, „la fel” la {cmp['same']} și „în urmă” la {cmp['behind']}.",
        both, registers, ("Metodologie: România față de celelalte state", "metodologie/#comparatie"),
        note=("Regula: se compară nivelul României cu cel mai des întâlnit printre cele 27 de state, pe scara: nicio procedură "
              "deschisă, punere în întârziere, aviz motivat, sesizarea Curții, procedură de sancționare. „Înainte” înseamnă sub acest "
              "nivel, iar „în urmă”, peste el. Când mai multe niveluri sunt la egalitate pe primul loc și România este pe unul dintre "
              "ele sau între ele, rezultatul este „la fel”."
              + ("" if not same_future else " Directiva „la fel” are termenul principal neîmplinit." if cmp["same"] == 1
                 else f" Dintre directivele „la fel”, {same_future} {'are' if same_future == 1 else 'au'} termenul principal neîmplinit."))))

    sc = None
    if state is not None:
        sc = state_context(state)
        total, n_open, c = sc["total"], sc["n_open"], sc["compare"]
        closed = total - n_open
        register = "registrul Comisiei Europene"
        page = ("Proceduri", "proceduri/")
        facts.append(_fact(
            "Toate procedurile împotriva României",
            f"Registrul Comisiei Europene listează {cate(total, 'procedură', 'proceduri')} de constatare a neîndeplinirii obligațiilor "
            f"{'inițiată' if total == 1 else 'inițiate'} împotriva României, cu prima decizie între {date_ro(sc['first'])} și "
            f"{date_ro(sc['newest'])}. {cate(n_open, 'procedură', 'proceduri')} {'este încă deschisă' if n_open == 1 else 'sunt încă deschise'}, "
            f"{cate(closed, 'procedură', 'proceduri')} {'este închisă' if closed == 1 else 'sunt închise'}.",
            register, sc["sources"], page))
        same = c["same"]
        # Ziua consultării nu este ziua ultimei decizii: în săptămâna unui pachet, cifra s-ar putea citi ca fiind
        # de după el.
        latest = max(r["last"] for r in sc["rows"])
        facts.append(_fact(
            "Toate procedurile împotriva României",
            f"După registrul Comisiei Europene, consultat la {date_ro(sc['retrieved'])} (ultima decizie privind România: {date_ro(latest)}), "
            f"Comisia are {cate(c['me'], 'procedură deschisă', 'proceduri deschise')} împotriva "
            f"României, de orice tip; {cate(c['more'], 'stat are', 'state au')} mai multe, {cate(c['fewer'], 'stat', 'state')} mai puține"
            + (f", iar {_si(same)} {'are' if len(same) == 1 else 'au'} tot {c['me']}" if same else "") + ".",
            # Procedurile României și registrul însuși: celelalte 26 de numere sunt ale fiecărui stat.
            register, [*sc["sources"], registers[1]], ("Proceduri: cifrele fiecărui stat", "proceduri/#h-state"), summary=True,
            volatile=(date_ro(sc["retrieved"]),),
            note="Cifrele numără proceduri, nu directive, și nu se adună cu cele despre directive sau regulamente: o procedură "
                 "poate privi mai multe acte, iar unele proceduri nu privesc niciun act urmărit de site."))
        at = [f"{k} la „{label}”" for st, label, k in reversed(sc["stages"]) if st != Stage.case_closed and k]
        at_court = [r for r in sc["rows"] if r["active"] and r["stage"] == Stage.referred]
        if at:
            facts.append(_fact(
                "Toate procedurile împotriva României",
                f"Stadiul celor {cate(n_open, 'procedură deschisă', 'proceduri deschise')} împotriva României: {_si(at)}."
                if n_open > 1 else f"Procedura deschisă împotriva României este {at[0].split(' ', 1)[1]}.",
                register, sc["sources"], page, summary=True,
                note=(f"La „{STAGE_LABEL_RO[Stage.referred]}”, scrie „Comisia a decis sesizarea Curții”, nu „cauza a ajuns la Curte”: "
                      + (f"registrul {'dă' if at_court[0]['court'] else 'nu dă'} numărul cauzei de la Curte pentru singura procedură "
                         "aflată în acest stadiu." if len(at_court) == 1 else
                         f"registrul dă numărul cauzei de la Curte pentru {sum(bool(r['court']) for r in at_court)} din "
                         f"cele {cate(len(at_court), 'procedură', 'proceduri')} aflate în acest stadiu.")) if at_court else ""))
        if series:
            p = series["years"][-1]
            facts.append(_fact(
                "Toate procedurile împotriva României", series_claim(p), register, sc["sources"],
                (f"Seria la 31 decembrie, {_series_span(series)}", f"infografice/{SERIES_SLUG}/"),
                note=(f"Graficul Comisiei arată {p['eu'][0]}, la verificarea din {date_ro(series['check'].source.retrieved)}."
                      if p in series["diffs"] else "")))
        facts.append(_fact(
            "Toate procedurile împotriva României",
            f"De la începutul anului {sc['retrieved'].year} până la {date_ro(sc['retrieved'])}, Comisia a inițiat "
            f"{cate(sc['this_year'], 'procedură', 'proceduri')} împotriva României (după data primei decizii din fiecare procedură, de "
            "regulă punerea în întârziere).",
            register, sc["sources"], page, volatile=(date_ro(sc["retrieved"]),)))
        facts.append(_fact(
            "Toate procedurile împotriva României",
            f"De la aderare, Comisia a decis sesizarea Curții de Justiție în {cate(sc['n_referred_ever'], 'procedură', 'proceduri')} "
            f"împotriva României; pentru {sc['n_court_case']} dintre ele, registrul dă și numărul cauzei la Curte.",
            register, sc["sources"], page))

    court = "hotărârile Curții de Justiție a UE, pe EUR-Lex"
    page = ("Sancțiuni", "sanctiuni/")
    if sanc["sheets"]:
        rulings = [s for sh in sanc["sheets"] for s in sh["ruling"].sources[:1]]
        facts.append(_fact(
            "Sancțiuni",
            # Propozițiile de citat ale paginii Sancțiuni (D-022, „Citează”), câte una pentru fiecare hotărâre.
            " ".join(sh["cite"]["text"] for sh in sanc["sheets"]),
            court, rulings, page, from_court=True))
        # Fiecare sumă lângă hotărârea care o stabilește; totalul este al nostru și se spune că este un total.
        # O penalitate care curge curge pentru că registrul arată încă procedura deschisă: acea sursă stă alături
        # de hotărâri.
        lumps = [f"{eur_words(x.amount_eur)} (hotărârea din {date_ro(sh['ruling'].date)}, cauza {sh['court_case']})"
                 for sh in sanc["sheets"] for x in sh["lumps"]]
        said = []
        if lumps:
            said.append("Sume forfetare stabilite de Curtea de Justiție a UE pentru România, la directivele urmărite: "
                        f"{_si(lumps)}{f', în total {eur_words(sanc['lump_total'])}' if len(lumps) > 1 else ''}.")
        for pen in sanc["penalties"]:
            # Limita penalității, cu cuvintele dispozitivului („până la executarea completă a Hotărârii din ...”).
            until = getattr(pen["rate"], "until_ro", None)
            said.append(f"Penalitate care curge: {eur_words(pen['rate'].amount_eur)} {pen['per_ro']}, din "
                        f"{date_ro(pen['from'])}{f', până la {until}' if until else ''}; procedura Comisiei figurează încă "
                        "deschisă în registru.")
        if said:
            facts.append(_fact(
                "Sancțiuni", " ".join([*said, "Fiecare sumă este cea din dispozitivul hotărârii."]),
                court + (" și registrul Comisiei Europene" if sanc["penalties"] else ""),
                # Registrul așa cum l-a citit această rulare (nu legătura proprie a paginii, verificată de mână):
                # el este cel care spune „deschisă”.
                [*rulings, *(registers[1:] if sanc["penalties"] else [])], page, summary=True, from_court=True))
    if sanc.get("n_with"):
        # Propoziția proprie a paginii Sancțiuni (sanction_states_sentence): România cu celelalte state aflate
        # în acest stadiu. Numai registrul o susține, oricum s-ar numi grupa.
        facts.append(_fact(
            "Sancțiuni", sanc["states_line"],
            "registrul Comisiei Europene", registers[1:], ("Sancțiuni: România și celelalte state", "sanctiuni/#h-eu"), summary=True))

    # Termenul principal al fiecărei directive (celelalte date de transpunere ale ei sunt pe pagina ei): toate actele
    # cu prima dată, și când lista primei pagini, care se oprește la NEXT_DEADLINES, nu le-ar cuprinde. Fiecare act are
    # textul lui din EUR-Lex printre surse, iar totalul, selecția din pagina Directive (D-031).
    ahead = [r for r in home["rows"] if r["due"] == "future"]
    if ahead:
        first = min(r["deadline"] for r in ahead)
        acts = sorted((r for r in ahead if r["deadline"] == first), key=lambda r: r["celex"])
        named = "; ".join(f"{official_number(by_celex[r['celex']])} ({r['name']})" for r in acts)
        eurlex_day = _get(registers[0], "retrieved")
        facts.append(_fact(
            "Termene",
            "Următorul termen principal de transpunere dintre directivele urmărite este "
            f"{'astăzi, ' if first == day else ''}{date_ro(first)}: {named}. "
            f"{cate(home['n_future'], 'directivă urmărită are', 'directive urmărite au')} termenul principal neîmplinit.",
            "EUR-Lex",
            [*({"label": f"EUR-Lex, {official_number(by_celex[r['celex']])}", "url": eurlex_text(r["celex"]), "retrieved": eurlex_day}
               for r in acts), *registers[:1]],
            ("Unde este România: ce urmează", "index.html#h-next"), summary=True,
            selection={"label": f"Registrul {SITE_NAME} · Termen principal neîmplinit",
                       "path": "registru/?ro=toate&termen=future", "day": eurlex_day}))

    if regs:
        facts.append(_fact(
            "Regulamente",
            f"Site-ul urmărește separat {cate(regs['total'], 'regulament', 'regulamente')} {'al' if regs['total'] == 1 else 'ale'} Uniunii "
            f"Europene; {regs['open']} {'are' if regs['open'] == 1 else 'au'} proceduri deschise ale Comisiei. Pentru "
            f"{regs['ro_open']} dintre aceste regulamente există cel puțin o procedură deschisă împotriva României.",
            both, registers, ("Regulamente", "regulamente/")))

    check_facts(facts)
    # Spus numai cât timp registrul dă un număr al Curții pentru mai puține proceduri decât cele în care
    # Comisia a decis sesizarea Curții.
    court_note = None
    if sc is not None and sc["n_court_case"] < sc["n_referred_ever"]:
        court_note = (f"registrul dă numărul cauzei de la Curte pentru {sc['n_court_case']} din "
                      f"{_cele(sc['n_referred_ever'], 'procedură', 'proceduri')} împotriva României în care Comisia a decis sesizarea")
    address = site_address("presa")
    groups: dict[str, list[dict]] = {}
    for f in facts:
        groups.setdefault(f["group"], []).append(f)
    for i, f in enumerate((f for items in groups.values() for f in items), 1):
        f["id"] = f"cifra-{i}"  # în ordinea de pe pagină
        # Adresele surselor oficiale merg cu propoziția: cine o lipește poate trimite direct la registru. Citarea
        # numește pagina care arată cifra; punctul de interogare Cellar nu intră (nu arată nimic unui om).
        f["address"] = page_address(f["page"][1])
        f["to_copy"] = "\n".join([
            f["text"], *([f["note"]] if f["note"] else []),
            f"Sursa: {f['cite']}, date preluate la {retrieved_days(f['sources'])} ({SITE_NAME}, {f['address']}).",
            *([_links(public, rows_from=4 if f["selection"] else None)] if (public := _public(f["sources"])) else []),
            *([_selection_line(f["selection"])] if f["selection"] else [])])
    brief = [f for items in groups.values() for f in items if f["summary"]]
    brief_sources = list({str(_get(s, "url")): s for f in brief for s in f["sources"]}.values())
    selections = [f["selection"] for f in brief if f["selection"]]
    # Curtea este numită ca sursă numai unde o hotărâre susține o propoziție: pe pagină, când o are vreo
    # propoziție, în rezumat, când o are una dintre propozițiile lui (o propoziție care se sprijină numai pe
    # registru poate sta în aceeași grupă).
    has_court = any(f["from_court"] for f in facts)
    named = ["registrul Comisiei Europene", "EUR-Lex"] + (
        ["hotărârile Curții de Justiție a UE"] if any(f["from_court"] for f in brief) else [])
    summary_text = "\n".join([
        f"România și legile Uniunii Europene, la {day_said(day, _register_day_of(registers, day))}",
        *(f"• {f['text']}" for f in brief),
        f"Surse: {_si(named)}. Date preluate la {retrieved_days(brief_sources)} ({SITE_NAME}, {address}). "
        "Stadiul procedurilor, nu un verdict juridic.",
        *([_links(public)] if (public := _public(brief_sources)) else []),
        *(_selection_line(x) for x in selections),
    ])
    return {
        "package": latest_package_context(state, editions or []),
        "retrieved": day, "n": n, "groups": list(groups.items()), "facts": [f for items in groups.values() for f in items],
        "brief": brief, "summary_text": summary_text, "brief_sources": brief_sources, "selections": selections, "court_note": court_note,
        "address": address, "has_state": state is not None, "series_csv": SERIES_CSV if series else None, "has_court": has_court, "labels": labels,
        "sources": registers,
    }


def build_site(
    reports: list[DirectiveReport], glossary: Glossary, areas: dict[str, str], sanctions: Sanctions,
    scanned: date | None = None, regulations: list[RegulationReport] | None = None,
    state: StateRecord | None = None, mae_editions: dict[str, int] | None = None, package_keys_file: Path | None = None,
    cards: dict[str, CaseCard] | None = None, series_check: SeriesCheck | None = None,
) -> Path:
    """`scanned`: data ultimei verificări săptămânale complete a registrului Comisiei pentru procedurile
    deschise (arătată pe pagina Directive, ca o verificare săptămânală refolosită după un eșec să se vadă).
    `mae_editions`: câte ediții MAE ia în calcul site-ul, verificate de un om (`human`) și automat (`auto`).
    `package_keys_file`: adresele publicate ale edițiilor pachetului lunar (write_dated_infographics).
    `cards`: procedurile cu card de distribuit (content/carduri_proceduri.yaml).
    `series_check`: graficul anual al Comisiei, cu care se compară seria pe ani (content/serie_comisie.yaml)."""
    env = _env()
    series = serie.series(state, series_check) if state else None
    env.globals["series_path"] = f"infografice/{SERIES_SLUG}/" if series else None
    # Pentru singurul rând pe care prima pagină și pagina Directive îl dau regulamentelor (paginile lor
    # proprii, regulamente/).
    env.globals["regs"] = {
        "total": len(regulations),
        "open": sum(any(any(c.active for c in s.cases) for s in r.statuses) for r in regulations),
        "ro_open": sum(any(c.active for s in r.statuses if s.country == "RO" for c in s.cases) for r in regulations),
    } if regulations else None
    env.globals["state_page"] = state is not None  # meniul are legătura spre proceduri/ numai când pagina e construită
    env.globals["edition"] = max(r.retrieved for r in reports)
    if (from_register := register_day(reports)) < env.globals["edition"]:
        env.globals["late_register"] = from_register
        env.globals["register_until"] = "data preluării registrului"
    sanc = sanctions_context(reports, areas, sanctions)
    # Prima pagină, infograficele, /presa/, pagina Directive și fluxul Atom pornesc de la aceleași rânduri și decizii:
    # calculate o singură dată.
    home = home_context(reports, areas)
    # Rândurile din registrul României, o singură dată: pagina Proceduri și planșa după tip și stadiu (D-029).
    procs = state_context(state, cards, [*reports, *(regulations or [])]) if state else None
    matrix = matrix_context(procs, series) if procs else None
    env.globals["matrix_path"] = f"infografice/{BOARD_SLUGS['matrice']}/" if matrix else None
    if SITE.exists():
        shutil.rmtree(SITE)
    (SITE / "static").mkdir(parents=True)
    for asset in (ROOT / "static").iterdir():
        if asset.suffix == ".css":  # foile de stiluri blochează desenarea: fără comentarii și spații, ca să sosească mai repede
            (SITE / "static" / asset.name).write_text(minify_css(asset.read_text(encoding="utf-8")), encoding="utf-8")
        else:
            shutil.copy(asset, SITE / "static" / asset.name)
    shutil.copy(ROOT / "static" / "favicon.ico", SITE / "favicon.ico")  # browserele o cer de la rădăcină
    (SITE / "static" / "manifest.webmanifest").write_text(json.dumps(web_manifest(), ensure_ascii=False, indent=2))
    (SITE / "_headers").write_text(HEADERS)
    (SITE / ".well-known").mkdir()
    (SITE / ".well-known" / "security.txt").write_text(SECURITY_TXT.format(expires=date.today() + timedelta(days=180)))

    template = env.get_template("directive.html")
    paragraphs, for_you = romania.load(), personal.load()
    for report in reports:
        validate_links(report, glossary)
        page = SITE / "directiva" / report.directive.celex
        page.mkdir(parents=True)
        (page / "index.html").write_text(external_links_in_new_tab(template.render(
            root="../../", romania=ro_paragraph(report, "directive", paragraphs), eurlex_day=report.act_day,
            personal=personal_section(report, "directive", for_you), ld=directive_ld(report),
            **_context(report, glossary, areas))))
        write_open_data(report, SITE / "date")
    write_register_data(reports, SITE / "date")

    (SITE / "index.html").write_text(render_home(env, reports, areas, sanctions_summary(sanc), home))
    (SITE / "404.html").write_text(render_not_found(env))
    (SITE / "sanctiuni").mkdir(parents=True, exist_ok=True)
    (SITE / "sanctiuni" / "index.html").write_text(external_links_in_new_tab(
        env.get_template("sanctiuni.html").render(root="../", **sanc)))
    (SITE / "sanctiuni" / "infografic.html").write_text(
        env.get_template("infografic-sanctiuni.html").render(root="../", **infographic_context(sanc)))
    write_infographics(env, reports, glossary, areas, sanc, regulations, package_keys_file, state, home, series, matrix)

    rows = home["rows"]
    retrieved = max(r.retrieved for r in reports)
    present = {a for r in rows for a in r["areas"]}
    register = env.get_template("registru.html").render(
        root="../",
        ld=register_ld(),
        rows=rows,
        retrieved=retrieved,
        scanned=scanned,
        window=window(retrieved),
        n_past=sum(1 for r in rows if r["due"] == "past"),
        years=sorted({r["year"] for r in rows if r["year"]}),
        n_undated=sum(1 for r in rows if r["due"] == "none"),
        areas=sorted(((code, areas.get(code, code)) for code in present), key=lambda a: a[1]),
        # Fiecare stadiu este oferit, cu numărul de directive la care România este în el; stadiile cu zero
        # rămân vizibile (dezactivate), pentru că „nicio procedură la Curte” este în sine un fapt care merită văzut.
        ro_stages=[(st, STAGE_LABEL_RO[st], sum(r["ro"].stage == st for r in rows)) for st in STAGE_ORDER],
        ro_open=sum(r["ro"].stage in OPEN_STAGES for r in rows),
        sources=_register_sources(retrieved, register_day(reports)),
    )
    (SITE / "registru").mkdir(parents=True, exist_ok=True)
    (SITE / "registru" / "index.html").write_text(external_links_in_new_tab(register))
    write_regulations(env, regulations or [], areas, retrieved, glossary)
    if state:
        (SITE / "proceduri").mkdir(parents=True, exist_ok=True)
        (SITE / "proceduri" / "index.html").write_text(external_links_in_new_tab(
            env.get_template("proceduri.html").render(root="../", ld=state_ld(), **procs)))
        for r in procs["rows"]:
            if r["card"]:
                (SITE / "proceduri" / r["anchor"]).mkdir()
                (SITE / "proceduri" / r["anchor"] / "infografic.html").write_text(
                    env.get_template("infografic-card-procedura.html").render(root="../../", **r["card"]))
        write_state_data(state, SITE / "date")
        if series:
            write_series_data(series, SITE / "date")
    (SITE / "metodologie").mkdir(parents=True, exist_ok=True)
    (SITE / "metodologie" / "index.html").write_text(external_links_in_new_tab(
        env.get_template("metodologie.html").render(root="../", **methodology_context(
            reports, glossary, scanned, regulations or [], mae_editions, state))))
    (SITE / "cum-se-actualizeaza").mkdir(parents=True, exist_ok=True)
    (SITE / "cum-se-actualizeaza" / "index.html").write_text(external_links_in_new_tab(
        env.get_template("cum-se-actualizeaza.html").render(root="../", register_max_days=registru_anterior.MAX_DAYS)))
    (SITE / "confidentialitate").mkdir(parents=True, exist_ok=True)
    (SITE / "confidentialitate" / "index.html").write_text(external_links_in_new_tab(
        env.get_template("confidentialitate.html").render(root="../")))
    (SITE / "presa").mkdir(parents=True, exist_ok=True)
    (SITE / "presa" / "index.html").write_text(external_links_in_new_tab(
        env.get_template("presa.html").render(root="../", **press_context(reports, areas, sanc, state, env.globals["regs"],
                                                                env.globals.get("package_editions", []), home, series))))
    write_feed(SITE, reports, areas, home)
    write_calendar(SITE, reports)
    markdown.write_markdown(SITE, SITE_URL)
    write_markdown_headers(SITE, SITE_URL)
    urls = write_indexing(SITE)
    amprenta.write_fingerprints(SITE, urls, SITE_URL)
    write_worker(SITE)
    return SITE


# --- Indexarea în motoarele de căutare --------------------------------------------------------------
# Pasul de la sfârșitul construirii, după ce toate paginile sunt scrise, ca o pagină nouă să intre singură în
# sitemap fără să fie trecută într-o listă. Paginile site-ului sunt fișierele index.html (adresele cu „/” la
# sfârșit); celelalte fișiere HTML sunt planșele din care se fac imaginile de distribuit (images.py) și 404.html.
# - Fiecare pagină primește <link rel="canonical"> spre adresa ei din SITE_URL: același site este servit și la
#   stadiulazi.pages.dev și la adresele de previzualizare, pe care nu le putem redirecționa (publica.yml citește
#   versiune.json de acolo), iar Google trebuie să știe care este adresa de indexat.
# - Planșele au noindex: sunt surse pentru PNG-uri, nu pagini de citit. Cele din _infografic.html și 404.html îl
#   au deja în șablon; aici îl primește orice altă planșă (infografic-sanctiuni.html nu are șablonul comun).
# - sitemap.xml le listează pe toate paginile, fără <lastmod>: antetul fiecărei pagini se schimbă zilnic (ediția),
#   deci o dată comună n-ar spune nimic despre conținut, iar Google ignoră datele care nu deosebesc paginile.
# - Adresele se escapează în HTML și în XML: un „&” în SITE_URL ar strica altfel sitemap-ul sau canonicalul.
# - robots.txt permite tot, arată sitemap-ul și declară Content Signals (contentsignals.org): căutare, folosirea în
#   răspunsurile asistenților AI și antrenarea sunt toate permise, în spiritul licenței CC BY 4.0 a datelor. Sunt
#   preferințe declarate, nu blocaje. robots.txt gestionat de Cloudflare trebuie să rămână oprit: altfel își adaugă
#   în față propriul bloc, cu alte semnale (de regulă ai-train=no).

NOINDEX = '<meta name="robots" content="noindex">'
CONTENT_SIGNAL = "Content-Signal: search=yes, ai-input=yes, ai-train=yes"


def page_url(site: Path, page: Path) -> str:
    """Adresa publică a unei pagini index.html: 'https://stadiulazi.ro/directiva/32023L2225/'."""
    folder = page.parent.relative_to(site).as_posix()
    return f"{SITE_URL}/" if folder == "." else f"{SITE_URL}/{folder}/"


def write_indexing(site: Path) -> list[str]:
    """Pune canonical pe pagini și noindex pe planșele care nu-l au, scrie sitemap.xml și robots.txt; întoarce adresele din sitemap."""
    urls = []
    for page in sorted(site.rglob("*.html")):
        if page.parent == site and page.name == "404.html":
            continue
        html = page.read_text()
        if page.name == "index.html":
            url = page_url(site, page)
            tag = f'<link rel="canonical" href="{escape(url)}">'
            urls.append(url)
        elif NOINDEX in html:
            continue
        else:
            tag = NOINDEX
        if html.count("</head>") != 1:
            raise ValueError(f"{page}: nu are un singur </head>")
        page.write_text(html.replace("</head>", f"{tag}\n</head>"))
    urls.sort(key=lambda u: (u.count("/"), u))  # prima pagină și secțiunile întâi, apoi fișele
    entries = "".join(f"  <url><loc>{escape(u, quote=False)}</loc></url>\n" for u in urls)
    (site / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{entries}</urlset>\n")
    (site / "robots.txt").write_text(f"User-agent: *\n{CONTENT_SIGNAL}\nAllow: /\n\nSitemap: {SITE_URL}/sitemap.xml\n")
    return urls


# --- Fluxul Atom (flux.xml) ------------------------------------------------------------------------------
# Ca jurnaliștii și ONG-urile să urmărească noutățile într-un cititor de fluxuri, fără abonați și fără date
# personale (RFC 4287). Intrările sunt cele două liste ale primei pagini, fără limita ei de rânduri: deciziile
# Comisiei din procedurile României la directivele urmărite (home_decisions) și termenele principale de transpunere
# împlinite până în ziua datelor, inclusiv (home_deadlines cu `reached`), cele mai noi primele, cel mult FEED_ENTRIES.
# Textele sunt cele aprobate la recenzia de design (Sol, 2026-12-06).
# - Fiecare intrare are sursa ei oficială imediat după fapt (comunicatul și fișa cauzei din registrul Comisiei; textul
#   pe EUR-Lex) și duce la pagina directivei. Nota rezumatului stă înaintea lui și spune dacă l-a citit un om.
# - Titlul unei decizii este formularea ei din registru până la prima virgulă („Punere în întârziere suplimentară”,
#   „Desistare”), nu stadiul procedurii: după o desistare, stadiul revine la „Aviz motivat”, care nu e decizia zilei.
# - Datele sunt zile, nu momente: o intrare primește miezul nopții UTC al zilei ei, ca `published` și `updated`; o
#   corectură ulterioară a unei intrări (de ex. comunicatul apărut după fișă) nu-i schimbă data. `updated` al fluxului
#   este ziua datelor: o decizie adăugată târziu în registru, cu o dată mai veche, schimbă și ea fluxul.
# - Id-urile sunt URI-uri „tag:” (RFC 4151) fixe, care nu depind de SITE_URL și nici de formularea românească: o
#   decizie este cauza, ziua și tipul ei din răspunsul englezesc al registrului (`Decision.type_en`, fără mențiunea
#   „+ Press release”), nu stadiul (recalculat din istoricul cauzei: o decizie mai veche adăugată târziu l-ar schimba).
#   Deciziile cu aceeași cheie sunt o singură intrare (n-a apărut niciuna în cele 591 de decizii ale României la
#   2026-11-21). O decizie fără tipul englezesc (un raport vechi) nu intră în flux. Limite, toate fără stare între
#   construiri: o decizie adăugată mai târziu la o cheie existentă schimbă textul intrării, nu și `updated`; id-ul
#   urmează împerecherea răspunsurilor RO și EN din themis.parse_cases (după poziție, cu datele verificate) și
#   deduplicarea din home_decisions (după formularea română), cod de dinaintea fluxului.

FEED_ENTRIES = 50
FEED_PATH = "flux.xml"
FEED_TAG = "tag:stadiulazi.ro,2026-12"  # RFC 4151: domeniul era al proprietarului la 2026-12-01
FEED_TITLE = "decizii și termene"  # după numele site-ului: „Stadiu la zi: decizii și termene”


def _feed_time(d: date) -> str:
    return f"{d.isoformat()}T00:00:00Z"


def _feed_slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _fold(text)).strip("-")


def _a(url: str, label: str) -> str:
    return f'<a href="{escape(url)}">{escape(label)}</a>'


def _feed_summary_html(e: dict) -> str:
    if not e["summary"]:
        return ""
    src = _a(e["summary_source"], e["summary_source_label"])
    note = f"Rezumat automat după {src}. Fără verificare umană." if e["summary_auto"] else f"Rezumat după {src}."
    return f"<p><small>{note}</small></p><p>{escape(e['summary'])}</p>"


def decision_type(type_en: str) -> str:
    """Tipul englezesc fără mențiunea comunicatului („Formal notice Art. 258 TFEU + Press release”), care poate apărea
    mai târziu la aceeași decizie. Restul rămâne: „+ 260(3) TFEU” face parte din tipul juridic."""
    return type_en.strip().removesuffix("+ Press release").strip()


def decision_title(label: str) -> str:
    """Formularea unei decizii până la prima virgulă din afara parantezelor: „Punere în întârziere, art. 258 TFUE”
    → „Punere în întârziere”; „Referral to Court … Deferral (formularea Comisiei, în engleză)” rămâne întreagă."""
    depth = 0
    for i, ch in enumerate(label):
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            return label[:i]
    return label


def feed_entries(reports: list[DirectiveReport], areas: dict[str, str], home: dict | None = None) -> list[dict]:
    """Intrările fluxului, cele mai noi primele: `id`, `date`, `title`, `celex` (pagina directivei), `html`.
    `home`: home_context, dacă e deja calculat (rândurile Registrului și toate deciziile)."""
    retrieved = max(r.retrieved for r in reports)
    decisions = home["all_decisions"] if home else home_decisions(reports, retrieved)
    rows = home["rows"] if home else register_rows(reports, areas)
    # O intrare pentru fiecare cheie (cauză, zi, tip englezesc): două formulări românești ale aceluiași tip, în aceeași
    # cauză și zi, devin o singură intrare („Decizii ale Comisiei”, cu toate formulările și comunicatele), ca niciun id
    # să nu treacă la altă decizie.
    groups: dict[str, list[dict]] = {}
    for e in decisions:
        if not e["type_en"]:  # un raport vechi, fără tipul englezesc: fără id stabil, decizia nu intră în flux
            continue
        groups.setdefault(f"{e['case']}/{e['date'].isoformat()}/{_feed_slug(decision_type(e['type_en']))}", []).append(e)
    out = []
    for key, group in groups.items():
        group.sort(key=lambda e: e["position"])
        e = group[0]
        memos = list(dict.fromkeys(g["source"] for g in group if g["source"] != g["case_url"]))
        sources = [_a(m, "Comunicatul Comisiei Europene") for m in memos] + \
            [_a(e["case_url"], f"Cauza {e['case']} în registrul Comisiei")]
        labels = "; ".join(escape(g["stage"]) for g in group)
        single = len(group) == 1
        out.append({
            "id": f"{FEED_TAG}:decizie/{key}",
            "date": e["date"], "celex": e["celex"], "_rank": 1,
            "title": f"{decision_title(e['stage']) if single else 'Decizii ale Comisiei'}: {e['name']}",
            "html": (f"<p>La {escape(date_ro(e['date']))}, Comisia Europeană a adoptat "
                     f"{'următoarea decizie' if single else 'următoarele decizii'} în procedura "
                     f"{escape(e['case'])} împotriva României: {labels}. Directiva urmărită: "
                     f"Directiva {escape(e['official'])}. Tipul procedurii în registrul Comisiei: {escape(e['kind_ro'])}.</p>"
                     f"<p>{'Sursa deciziei' if single else 'Sursele deciziilor'}: {' · '.join(sources)}</p>"
                     f"{_feed_summary_html(e)}"),
        })
    for e in home_deadlines(rows, reports, retrieved, reached=True):
        own = e["source"] == eurlex_text(e["celex"])
        label = "Textul directivei pe EUR-Lex" if own else "Textul actului care stabilește data, pe EUR-Lex"
        out.append({
            "id": f"{FEED_TAG}:termen/{e['celex']}/{e['date'].isoformat()}",
            "date": e["date"], "celex": e["celex"], "_rank": 0,
            "title": f"Termen de transpunere: {e['name']}",
            "html": (f"<p>Termenul principal de transpunere pentru Directiva {escape(e['official'])} este "
                     f"{escape(date_ro(e['date']))}.</p>"
                     f"<p>Sursa termenului: {_a(e['source'], label)}</p>"
                     f"{_feed_summary_html(e)}"),
        })
    # În aceeași zi, deciziile înaintea termenelor, apoi în ordinea listei lor (sortarea e stabilă).
    out.sort(key=lambda x: (x["date"], x["_rank"]), reverse=True)
    for x in out:
        del x["_rank"]
    return out[:FEED_ENTRIES]


def render_feed(entries: list[dict], edition: date, register: date | None = None) -> str:
    """Documentul Atom: adresele vin din SITE_URL, id-urile nu. `register`: ziua registrului, când e înaintea ediției."""
    until = (f"până la data ediției inclusiv. Registrul Comisiei nu a răspuns la actualizare: deciziile merg până la "
             f"{date_ro(register)}" if register and register < edition else "până la data ediției inclusiv")
    x = lambda text: escape(text, quote=True)
    feed_url = f"{SITE_URL}/{FEED_PATH}"
    items = "".join(
        "  <entry>\n"
        f"    <id>{x(e['id'])}</id>\n"
        f"    <title>{x(e['title'])}</title>\n"
        f"    <published>{_feed_time(e['date'])}</published>\n"
        f"    <updated>{_feed_time(e['date'])}</updated>\n"
        f'    <link rel="alternate" type="text/html" href="{x(f"{SITE_URL}/directiva/{e['celex']}/")}"/>\n'
        f'    <content type="html">{x(e["html"])}</content>\n'
        "  </entry>\n" for e in entries)
    return ('<?xml version="1.0" encoding="utf-8"?>\n'
            '<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="ro">\n'
            f"  <id>{FEED_TAG}:flux</id>\n"
            f"  <title>{x(SITE_NAME)}: {FEED_TITLE}</title>\n"
            "  <subtitle>Pentru directivele urmărite, fluxul cuprinde deciziile Comisiei Europene în procedurile împotriva "
            f"României și termenele principale de transpunere, {until}. Fluxul afișează cel mult "
            f"{FEED_ENTRIES} de intrări, începând cu cele mai recente.</subtitle>\n"
            f"  <updated>{_feed_time(edition)}</updated>\n"
            f"  <author><name>{x(SITE_NAME)}</name><uri>{x(SITE_URL)}/</uri></author>\n"
            f'  <link rel="self" type="application/atom+xml" href="{x(feed_url)}"/>\n'
            f'  <link rel="alternate" type="text/html" href="{x(SITE_URL)}/"/>\n'
            f"  <icon>{x(SITE_URL)}/static/favicon.svg</icon>\n"
            "  <rights>CC BY 4.0</rights>\n"
            f"{items}</feed>\n")


def write_feed(site: Path, reports: list[DirectiveReport], areas: dict[str, str], home: dict | None = None) -> None:
    edition = max(r.retrieved for r in reports)
    (site / FEED_PATH).write_text(render_feed(feed_entries(reports, areas, home), edition, register_day(reports)), encoding="utf-8")


# --- Calendarul termenelor (termene.ics) -----------------------------------------------------------------
# Un calendar iCalendar (RFC 5545) la care o redacție se poate abona: termenele principale din fereastra fișei
# „Termenele din lunile următoare” (terms_context): următoarele TERMS_MONTHS luni și ultimele TERMS_RECENT zile, ca un
# termen să nu dispară din calendar a doua zi. Fiecare eveniment ține o zi întreagă, nu ocupă timpul (TRANSPARENT) și nu
# are alarmă. UID-ul vine numai din CELEX și nu depinde de SITE_URL: un termen corectat sau amânat mută evenimentul,
# nu adaugă altul. DTSTAMP este ziua datelor, deci fișierul depinde numai de date.
CALENDAR_PATH = "termene.ics"
CALENDAR_TITLE = "termene de transpunere"  # după numele site-ului, ca FEED_TITLE


def _ics_line(name: str, value: str) -> str:
    """Un rând de conținut, împăturit la cel mult 75 de octeți UTF-8 fără să taie un caracter (RFC 5545, 3.1)."""
    lines, size = [""], 0
    for ch in f"{name}:{value}":
        width = len(ch.encode())
        if size + width > 75:
            lines.append(" ")
            size = 1
        lines[-1] += ch
        size += width
    return "\r\n".join(lines) + "\r\n"


def _ics_text(text: str) -> str:
    """O valoare TEXT (RFC 5545, 3.3.11)."""
    return text.replace("\r", "").replace("\\", "\\\\").replace(";", r"\;").replace(",", r"\,").replace("\n", r"\n")


def render_calendar(reports: list[DirectiveReport], edition: date) -> str:
    directives = {r.directive.celex: r.directive for r in reports}
    t = terms_context(reports, edition)
    out = [("BEGIN", "VCALENDAR"), ("VERSION", "2.0"), ("PRODID", f"-//{_ics_text(SITE_NAME)}//{CALENDAR_TITLE}//RO"),
           ("CALSCALE", "GREGORIAN"), ("X-WR-CALNAME", _ics_text(f"{SITE_NAME}: {CALENDAR_TITLE}")),
           ("X-WR-CALDESC", _ics_text(f"Termenele principale de transpunere ale directivelor urmărite de {SITE_NAME}, din următoarele "
                                      "șase luni și din ultimele 30 de zile. Licența: CC BY 4.0.")),
           ("REFRESH-INTERVAL;VALUE=DURATION", "P1D"), ("X-PUBLISHED-TTL", "P1D")]
    for r in [*t["recent"], *t["rows"]]:
        page = f"{SITE_URL}/directiva/{r['celex']}/"
        source, label = deadline_source(r["celex"], directives[r["celex"]], r["date"])
        about = (f"Termenul principal de transpunere pentru {r['official']} este {date_ro(r['date'])}.\n"
                 f"{label}: {source}\nStadiul fiecărui stat: {page}\nDate preluate la {date_ro(edition)}.")
        out += [("BEGIN", "VEVENT"), ("UID", f"termen-{r['celex'].lower()}@stadiulazi.ro"),
                ("DTSTAMP", f"{edition:%Y%m%d}T000000Z"), ("DTSTART;VALUE=DATE", f"{r['date']:%Y%m%d}"),
                ("DTEND;VALUE=DATE", f"{r['date'] + timedelta(days=1):%Y%m%d}"),
                ("SUMMARY", _ics_text(f"Termen de transpunere: {r['name']}")), ("DESCRIPTION", _ics_text(about)),
                ("URL", page), ("TRANSP", "TRANSPARENT"), ("END", "VEVENT")]
    if not t["recent"] and not t["rows"]:
        # Un calendar are cel puțin o componentă (RFC 5545, 3.6): fără termene, definiția fusului UTC.
        out += [("BEGIN", "VTIMEZONE"), ("TZID", "Etc/UTC"), ("BEGIN", "STANDARD"), ("DTSTART", "19700101T000000"),
                ("TZOFFSETFROM", "+0000"), ("TZOFFSETTO", "+0000"), ("END", "STANDARD"), ("END", "VTIMEZONE")]
    return "".join(_ics_line(*x) for x in [*out, ("END", "VCALENDAR")])


def write_calendar(site: Path, reports: list[DirectiveReport]) -> None:
    (site / CALENDAR_PATH).write_bytes(render_calendar(reports, max(r.retrieved for r in reports)).encode())


# --- Funcția Pages (Markdown pentru agenții AI) ----------------------------------------------------------
# templates/_worker.mjs devine site/_worker.js (vezi comentariul din fișier și pipeline/markdown.py), cu antetele de
# securitate din HEADERS, ca o funcție să nu le piardă. site/_routes.json o limitează la pagini, adică la adresele
# fără punct (folderele paginilor): fișierele statice, datele deschise, imaginile și planșele din folderele paginilor
# („/*.*”: steluța acoperă oricâte segmente), index.md cerut direct și fișierele tehnice se servesc direct, fără să
# consume din cota zilnică gratuită. Regulile cu prefix rămân și ele, pentru căile cele mai cerute. Planșele se
# cer și fără extensie (Pages trimite „infografic.html” la „infografic”): write_worker adaugă câte o regulă
# „/*/<nume>” pentru fiecare nume de planșă din site.
WORKER_PLACEHOLDER = "export const SECURITY_HEADERS = {}; // completat la construire"
ROUTES = {
    "version": 1,
    "include": ["/*"],
    "exclude": ["/static/*", "/date/*", "/.well-known/*", "/*.*"],
}


# Pe fiecare index.md, un antet HTTP Link spre pagina HTML a lui, ca motoarele de căutare să știe că originalul e
# pagina (Google citește canonicalul din antet și la fișierele care nu sunt HTML). Nu „noindex”: funcția Pages copiază
# antetele lui index.md pe răspunsul negociat de la adresa paginii, iar un noindex ar ajunge acolo; un canonical
# ajunge ca trimitere a paginii spre ea însăși. Regulile folosesc placeholdere („:a” = un segment, valoarea lui
# trece în antet), forma cu exemplu din documentația Pages („Headers”); paginile au cel mult trei segmente (edițiile
# datate ale infograficelor, infografice/pachet/<zi>/), iar write_markdown_headers oprește construirea dacă apare una
# mai adâncă.
MARKDOWN_RULES = ("", "/:a", "/:a/:b", "/:a/:b/:c")


def markdown_headers(base: str) -> str:
    """Regulile _headers pentru index.md: câte una pe adâncime, cu adresa paginii din `base` (SITE_URL)."""
    if re.search(r":[A-Za-z]", base.split("://", 1)[-1]):
        raise ValueError(f"SITE_URL conține un „:” urmat de literă, pe care Pages l-ar lua drept placeholder: {base}")
    return "".join(f'{path}/index.md\n  Link: <{base}{path}/>; rel="canonical"\n' for path in MARKDOWN_RULES)


def write_markdown_headers(site: Path, base: str) -> None:
    deep = [md for md in site.rglob("index.md") if len(md.relative_to(site).parts) > len(MARKDOWN_RULES)]
    if deep:
        raise ValueError(f"index.md mai adânc decât acoperă regulile din _headers (MARKDOWN_RULES): {deep[:3]}")
    headers = site / "_headers"
    headers.write_text(headers.read_text() + "\n" + markdown_headers(base))


def security_headers() -> dict[str, str]:
    """Antetele din HEADERS (regula „/*” din _headers), ca dicționar."""
    lines = HEADERS.splitlines()
    if lines[0] != "/*" or not all(line.startswith("  ") and ": " in line for line in lines[1:]):
        raise ValueError("HEADERS are altă formă decât o singură regulă „/*”")
    return dict(line.strip().split(": ", 1) for line in lines[1:])


def write_worker(site: Path) -> None:
    source = (ROOT / "templates" / "_worker.mjs").read_text()
    if source.count(WORKER_PLACEHOLDER) != 1:
        raise ValueError("templates/_worker.mjs: lipsește rândul SECURITY_HEADERS de completat")
    filled = f"export const SECURITY_HEADERS = {json.dumps(security_headers(), ensure_ascii=False)};"
    dotted = [page for page in site.rglob("index.html")
              if any("." in part for part in page.parent.relative_to(site).parts)]
    if dotted:
        raise ValueError(f"pagini într-un folder cu punct, scoase de regula „/*.*” din _routes.json: {dotted[:3]}")
    # Planșele (orice .html în afară de index.html, sub un folder): adresa lor fără extensie, „/*/infografic”. O
    # asemenea regulă nu atinge paginile, care se termină cu „/”.
    stems = sorted({page.stem for page in site.rglob("*.html") if page.name != "index.html" and page.parent != site})
    routes = {**ROUTES, "exclude": ROUTES["exclude"] + [f"/*/{stem}" for stem in stems]}
    if len(routes["include"]) + len(routes["exclude"]) > 100 or any(len(r) > 100 for r in routes["exclude"]):
        raise ValueError("_routes.json depășește limitele Pages (100 de reguli, 100 de caractere)")
    (site / "_worker.js").write_text(source.replace(WORKER_PLACEHOLDER, filled))
    (site / "_routes.json").write_text(json.dumps(routes, indent=2) + "\n")


# --- Date structurate (JSON-LD, schema.org) ----------------------------------------------------------
# Un singur bloc <script type="application/ld+json"> în <head>, scris de base.html din variabila `ld` a paginii
# (o listă de noduri schema.org), numai pe paginile care o primesc; nimic vizibil nu se schimbă.
# - Prima pagină: WebSite și Organization (numele site-ului și editorul), pentru numele afișat în Google.
# - Paginile cu date deschise (Directive, Regulamente, Proceduri, fișa fiecărei directive și a fiecărui regulament):
#   câte un Dataset cu fișierele CSV/JSON ale paginii și licența CC BY 4.0, ca datele să apară în Google
#   Dataset Search. Fișele mai au BreadcrumbList (calea din meniu) și, în Dataset, actul UE ca Legislation.
# - Numele și descrierea unui Dataset vin din <title> și <meta name="description"> ale aceleiași pagini (base.html
#   i le dă filtrului `ld_json`), ca să nu existe un al doilea text de ținut la zi; la descriere se adaugă o frază
#   fixă despre ce conțin fișierele.
# - Adresele sunt cele din SITE_URL, ca și canonicalul.

LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"
LD_KEYWORDS = ["proceduri de constatare a neîndeplinirii obligațiilor", "România", "state membre UE"]
LD_TOPIC = {"directive": ["transpunere", "directive UE"], "regulation": ["regulamente UE"], "state": ["încălcarea dreptului UE"]}
LD_DESCRIPTION_MAX = 5000  # Google ignoră descrierile mai lungi
LD_LEGISLATION_TYPE = {"directive": "Directivă", "regulation": "Regulament", "delegated": "Regulament delegat",
                       "implementing": "Regulament de punere în aplicare"}
LD_FORMAT = {"csv": "text/csv", "json": "application/json"}


def _ld_editor() -> dict:
    return {"@type": "Organization", "@id": f"{SITE_URL}/#editor", "name": SITE_NAME, "url": f"{SITE_URL}/",
            "logo": f"{SITE_URL}/static/icon-512.png"}


def home_ld() -> list[dict]:
    return [
        {"@type": "WebSite", "@id": f"{SITE_URL}/#site", "url": f"{SITE_URL}/", "name": SITE_NAME,
         "inLanguage": "ro", "publisher": {"@id": f"{SITE_URL}/#editor"}},
        _ld_editor(),
    ]


def _ld_dataset(path: str, about_files: str, files: list[str], about: dict | None = None,
                coverage: str = "Uniunea Europeană", topic: str = "directive") -> dict:
    """Dataset-ul paginii de la `path` ('registru/'); `about_files` este fraza adăugată la descrierea paginii,
    `files` sunt căile de sub date/."""
    url = f"{SITE_URL}/{path}"
    node = {
        "@type": "Dataset", "@id": f"{url}#date", "url": url, "description": about_files, "inLanguage": "ro",
        "keywords": LD_TOPIC[topic] + LD_KEYWORDS, "isAccessibleForFree": True, "license": LICENSE_URL,
        "creator": _ld_editor(), "publisher": _ld_editor(),
        "spatialCoverage": {"@type": "Place", "name": coverage},
        "distribution": [
            {"@type": "DataDownload", "encodingFormat": LD_FORMAT[f.rsplit(".", 1)[1]], "contentUrl": f"{SITE_URL}/date/{f}"}
            for f in files
        ],
    }
    if about:
        node["about"] = about
    return node


def _ld_breadcrumb(*items: tuple[str, str]) -> dict:
    """Calea din meniu până la fișă: (nume, cale) pentru fiecare pas, de la prima pagină."""
    return {"@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i, "name": name, "item": f"{SITE_URL}/{path}"}
        for i, (name, path) in enumerate(items, 1)
    ]}


def _ld_legislation(name: str, celex: str, kind: str, url: str, adopted: date | None, english: bool) -> dict:
    node = {"@type": "Legislation", "name": name, "inLanguage": "en" if english else "ro",
            "legislationIdentifier": f"CELEX:{celex}", "legislationType": LD_LEGISLATION_TYPE[kind],
            "legislationJurisdiction": "Uniunea Europeană", "url": url}
    if adopted:
        node["legislationDate"] = adopted.isoformat()
    return node


def directive_ld(report: DirectiveReport) -> list[dict]:
    d = report.directive
    path = f"directiva/{d.celex}/"
    return [
        _ld_breadcrumb(("Acasă", ""), ("Directive", "registru/"), (official_number(d), path)),
        _ld_dataset(path, "Date deschise: pentru fiecare dintre cele 27 de state, stadiul procedurii Comisiei, "
                    "măsurile naționale notificate și sursele, în CSV și JSON.",
                    [f"{d.celex}.csv", f"{d.celex}.json"],
                    _ld_legislation(d.title_ro, d.celex, "directive", str(d.eli), d.signed, d.title_in_english)),
    ]


def regulation_ld(report: RegulationReport) -> list[dict]:
    g = report.regulation
    path = f"regulament/{g.celex}/"
    return [
        _ld_breadcrumb(("Acasă", ""), ("Regulamente", "regulamente/"), (regulation_number(g), path)),
        _ld_dataset(path, "Date deschise: pentru fiecare dintre cele 27 de state, procedurile Comisiei și măsurile "
                    "naționale notificate, cu sursele, în CSV și JSON.",
                    [f"regulamente/{g.celex}.csv", f"regulamente/{g.celex}.json"],
                    topic="regulation", about=_ld_legislation(
                        g.title_ro, g.celex, g.kind, str(g.eli) if g.eli else eurlex_text(g.celex), g.adopted,
                        g.title_in_english)),
    ]


def register_ld() -> list[dict]:
    return [_ld_dataset("registru/", "Date deschise: câte un rând pentru fiecare directivă și fiecare stat, cu stadiul, "
                        "procedurile Comisiei și sursele, în CSV.", ["toate.csv"])]


def regulations_ld() -> list[dict]:
    return [_ld_dataset("regulamente/", "Date deschise: câte un rând pentru fiecare regulament și fiecare stat, cu "
                        "stadiul și sursele, și termenele fiecărui regulament, în CSV.",
                        ["regulamente.csv", "regulamente-termene.csv"], topic="regulation")]


def state_ld() -> list[dict]:
    return [_ld_dataset("proceduri/", "Date deschise: câte un rând pentru fiecare procedură, cu stadiul, datele "
                        "deciziilor și sursa, în CSV.", ["proceduri-romania.csv"], coverage="România", topic="state")]


def _plain(text) -> str:
    """Textul unui bloc de șablon (<title>, descrierea), fără escapările HTML și cu spațiile strânse."""
    return " ".join(unescape(str(text)).split())


def ld_json(graph: list[dict], title, description) -> Markup:
    """Blocul JSON-LD al unei pagini: fiecare Dataset primește ca nume titlul paginii și ca descriere descrierea ei,
    urmată de fraza lui despre fișiere."""
    title, description = _plain(title), _plain(description)
    if description and not description.rstrip("”\"»)").endswith((".", "!", "?", "…")):
        description += "."  # descrierea fără rezumat este titlul oficial, fără punct
    def full(files_note: str) -> str:
        # fraza despre fișiere rămâne întreagă; un text al paginii prea lung (un titlu oficial lung) se scurtează
        room = LD_DESCRIPTION_MAX - len(files_note) - 1
        text = description if len(description) <= room else description[:room - 1].rsplit(" ", 1)[0] + "…"
        return " ".join(filter(None, (text, files_note)))

    nodes = [{**n, "name": title, "description": full(n["description"])} if n["@type"] == "Dataset" else n for n in graph]
    return json_data({"@context": "https://schema.org", "@graph": nodes})


# Marcajele verificării automate a citirii unei ediții MAE (D-012, varianta A; textele după fact-check,
# data/review/mae-marcaj-factcheck-final.md). Metodologia le citează cuvânt cu cuvânt (#mae-verificare).
MAE_AUTO_TEXT = "Am verificat automat citirea PDF-ului preluat."
MAE_ABSENCE_AUTO_TEXT = "Am verificat automat citirea cel puțin a uneia dintre edițiile ulterioare."


def _mae_summary(reports: list[DirectiveReport]) -> dict | None:
    claims = [c.mae for r in reports for s in r.statuses for c in s.cases if c.mae]
    if not claims:
        return None
    newest = max(claims, key=lambda m: m.edition)  # cel mai nou raport din care vine o raportare afișată
    return {"n_cases": len(claims), "latest": newest.edition, "first": min(m.edition for m in claims),
            "source": newest.sources[0], "page": "https://www.mae.ro/node/68149"}


def methodology_context(reports: list[DirectiveReport], glossary: Glossary, scanned: date | None,
                        regulations: list[RegulationReport] | None = None,
                        mae_editions: dict[str, int] | None = None, state: StateRecord | None = None) -> dict:
    """Pagina Metodologie: regulile în proză, cu numerele, datele și textele stadiilor luate din date."""
    from .run import MIN_REGULATIONS_SHARE, MIN_SHARE_OF_PREVIOUS, REG_TEXTS_PER_RUN  # run importă build
    day = max(r.retrieved for r in reports)
    summaries = Counter(r.directive.summary.reviewed for r in reports if r.directive.summary)
    registers = _register_sources(day, register_day(reports))
    seen: dict = {}  # sursele explicațiilor stadiilor, fiecare o dată
    for st in WAFFLE_ORDER:
        for s in glossary.stages[st].sources:
            seen.setdefault(str(s.url), s)
    for s in glossary.terms["infringement"].sources:
        seen.setdefault(str(s.url), s)
    return {
        "retrieved": day,
        "infringement": glossary.terms["infringement"],
        "n": len(reports),
        "window": window(day),
        "scanned": scanned,
        # România față de cele mai multe dintre cele 27, directivă cu directivă: numerele pe care le poartă filtrul primei
        # pagini (home_context), spuse aici într-o propoziție, unde se citesc fără script.
        "compare_counts": Counter(compare_with_majority(r) for r in reports),
        # Cum a ajuns fiecare directivă să fie urmărită: "deadline", "partial" (o dată ulterioară pentru o parte
        # din ea) sau "open_case".
        "by_reason": Counter(r.directive.tracked_reason for r in reports),
        # Urmărite printr-o procedură deschisă, fără dată de transpunere în Cellar (arătate ca un regulament).
        "n_undated": sum(r.directive.main_deadline is None for r in reports),
        # Dintre directivele fără dată de transpunere în Cellar, cele al căror termen principal este un
        # "deadline" din Cellar pe care textul îl confirmă (run.deadline_field_transposition).
        "n_from_field": sum(r.directive.deadline_from_field for r in reports),
        "stages": [(st, STAGE_LABEL_RO[st], glossary.stages[st]) for st in WAFFLE_ORDER],
        "labels": {st.value: label for st, label in STAGE_LABEL_RO.items()},
        "kinds_ro": list(CASE_KIND_RO.values()),
        # Filtrul „Te privesc direct” (D-015): câte acte de pe site arată (direct_acts).
        "n_direct_dir": len(direct_acts(reports)),
        # Numai regulamentele din cele trei liste ale paginii (ca `listed`), pe care filtrul le poate arăta.
        "n_direct_reg": len(direct_acts(g for g in regulations or () if _listed(g))),
        # Procedurile fără act urmărit arătate cu un titlu în română (content/titluri_proceduri.yaml).
        "n_titles_ro": sum(x.title_ro is not None for x in state.cases) if state else 0,
        "n_human": summaries["human"],
        "n_auto": summaries["auto"],
        "n_none": sum(r.directive.summary is None for r in reports),
        "n_english": sum(r.directive.title_in_english for r in reports),
        # Procedurile pe care content/directives.yaml le mută de la directiva la care le încadrează registrul
        # (`cases_from`).
        "n_refiled": len({c.number for r in reports for s in r.statuses for c in s.cases if c.filed_under}),
        # Raportările MAE despre procedurile României (pipeline/mae.py): câte proceduri au una și cel mai nou raport.
        "mae": _mae_summary(reports),
        # Edițiile MAE luate în calcul (prefixul din mae.load_editions), după felul verificării: fiecare o dată,
        # inclusiv cele din care nu se citează nimic.
        "mae_editions": mae_editions or {"human": 0, "auto": 0},
        # Regulamentele delegate listate pe paginile directivelor (decizia proprietarului din 2026-11-15).
        "n_delegated": len({a.celex for r in reports for a in r.delegated}),
        "n_delegated_dirs": sum(bool(r.delegated) for r in reports),
        # Regulamentele cu pagini proprii (decizia proprietarului din 2026-11-15), după motivul pentru care
        # sunt urmărite.
        "n_regs": len(regulations or []),
        "regs_by": Counter(t for r in (regulations or []) for t in r.regulation.tracked),
        "n_reg_summaries": sum(r.regulation.summary is not None for r in (regulations or [])),
        "n_reg_human": sum(r.regulation.summary is not None and r.regulation.summary.reviewed == "human"
                           for r in (regulations or [])),
        # Acronimele verificate (content/acronyms.yaml) și numele scurte scrise de mână (content/directives.yaml);
        # celelalte nume scurte sunt extrase din titlul oficial (cellar.short_name).
        "n_acronyms": sum(r.directive.acronym is not None for r in reports),
        "n_short_manual": sum(not r.directive.short_name_derived for r in reports),
        # Pragurile și cotele din cod, ca pagina să nu le scrie de mână.
        "min_share": round(MIN_SHARE_OF_PREVIOUS * 100),
        "min_reg_share": round(MIN_REGULATIONS_SHARE * 100),
        "reg_texts_per_run": REG_TEXTS_PER_RUN,
        "retry_days": texts.RETRY_UNAVAILABLE_DAYS,
        "sources": {
            "registers": registers,
            "glossary": list(seen.values()),
            "court": [
                {"label": "EUR-Lex (Cellar): deciziile Curții de Justiție a UE în cauzele sesizate de Comisie",
                 "url": "https://publications.europa.eu/webapi/rdf/sparql", "retrieved": day},
                registers[1],
            ],
        },
    }


def squares_grid(n: int) -> dict:
    """Grila planșei 1, un pătrat pentru fiecare directivă, cel mult 7 rânduri: 45 de coloane cât încap, apoi mai multe.
    Când pătratele ar coborî sub 18 px, planșa arată numai totalurile, iar grila rămâne în fișă (D-027)."""
    cols = max(45, -(-n // 7))
    gap = 3 if cols <= 46 else 2
    return {"square_cols": cols, "square_gap": gap, "show_squares": (984 - (cols - 1) * gap) / cols >= 18}


def write_infographics(env: Environment, reports: list[DirectiveReport], glossary: Glossary, areas: dict[str, str], sanc: dict,
                       regulations: list[RegulationReport] | None = None, package_keys_file: Path | None = None,
                       state: StateRecord | None = None, home: dict | None = None, series: dict | None = None,
                       matrix: dict | None = None) -> None:
    """Imaginile de distribuit: cele ale site-ului, câte un card pe directivă, edițiile datate și pagina de index care le
    listează. `home`: home_context, dacă e deja calculat; `matrix`: matrix_context, când există registrul României."""
    today = max(r.retrieved for r in reports)
    out = SITE / "infografice"
    out.mkdir(parents=True, exist_ok=True)
    overview = overview_context(reports, areas, glossary, home)
    pages = [
        ("scurt", "infografic-scurt.html", {"w": 1080, "h": 1080, **overview, **squares_grid(len(reports)),
                                             "board_band": [(st, DIRECT_SHORT[st], k) for st, _, k in overview["band"]]}),
        ("stadii", "infografic-stadii.html", {"w": 1080, "h": 1440, **overview}),
        ("intarziere", "infografic-intarziere.html", timing_context(reports, today)),
        ("proceduri", "infografic-proceduri.html", procedures_context(reports, register_day(reports))),
        ("termene", "infografic-termene.html", {**terms_context(reports, today), "recent_n": TERMS_RECENT}),
        ("te-privesc", "infografic-direct.html", direct_context(reports, regulations or [], today)),
        ("domenii", "infografic-domenii.html", areas_context(reports, areas, today)),
        ("intervale", "infografic-intervale.html", intervals_context(reports, regulations or [], today)),
        ("ue27", "infografic-ue27.html", ue27_context(overview)),
        *([("matrice", "infografic-matrice.html", matrix)] if matrix else []),
    ]
    for name, template, ctx in pages:
        (out / f"{name}.html").write_text(env.get_template(template).render(
            root="../", page_path=f"infografice/{BOARD_SLUGS[name]}/", **ctx))
    card = env.get_template("infografic-card.html")
    for report in reports:
        (SITE / "directiva" / report.directive.celex / "infografic.html").write_text(card.render(root="../../", **card_context(report)))
    sheets = infographic_sheets(reports, overview, pages[2][2], pages[3][2], sanc)
    sheets.append(terms_sheet(pages[4][2], overview["sources"]))
    sheets.append(direct_sheet(pages[5][2], overview["sources"]))
    sheets.append(areas_sheet(pages[6][2], overview["sources"]))
    sheets.append(intervals_sheet(pages[7][2], overview["sources"]))
    sheets.append(ue27_sheet(ue27 := pages[8][2], overview["sources"]))
    if matrix:
        sheets.append(matrix_sheet(matrix, ue27, pages[3][2], today))
    if series:
        sheets.append(series_sheet(ctx := series_context(series), list(state.sources)))
    fisa = env.get_template("infografic-fisa.html")
    for s in sheets:
        (out / s["slug"]).mkdir()
        if s["kind"] == "serie":
            (out / s["slug"] / "plansa.html").write_text(env.get_template("infografic-serie.html").render(
                root="../../", page_path=f"infografice/{s['slug']}/", **ctx))
        (out / s["slug"] / "index.html").write_text(external_links_in_new_tab(fisa.render(root="../../", s=s, retrieved=s.get("day", today))))
    sheets += write_dated_infographics(env, reports, regulations or [], register_day(reports), package_keys_file, state, today)
    (out / "index.html").write_text(env.get_template("infografice.html").render(
        root="../", retrieved=today, sheets=sheets, groups=gallery_groups(sheets)))


# Galeria (D-028): fișele, grupate după întrebarea cu care vine cititorul; ordinea este fixă, nu după valorile zilei.
GALLERY = (
    ("Situația la zi", ("scurt", "ue27", "stadii", "intarziere", "termene", "direct", "domenii", "card")),
    ("Proceduri și sancțiuni", ("matrice", "proceduri", "intervale", "serie", "sanctiuni")),
    ("Ediții periodice", ("pachet", "an")),
)


def gallery_groups(sheets: list[dict]) -> list[tuple[str, list[dict]]]:
    by_kind = {s["kind"]: s for s in sheets}
    if lost := set(by_kind) - {k for _, kinds in GALLERY for k in kinds}:
        raise ValueError(f"fișe fără loc în galerie (GALLERY): {sorted(lost)}")
    return [(title, [by_kind[k] for k in kinds if k in by_kind]) for title, kinds in GALLERY]


# --- D-017 (1): termenele din lunile următoare ------------------------------------------------------------------
# Directivele urmărite cu termenul principal între ziua datelor și aceeași zi peste șase luni, pe luni, cu actele pe
# care România le-a notificat deja (nu stadiul: înainte de termen el este, de regulă, „Termen neîmplinit”); jos,
# zilele termenelor trecute în ultimele 30 de zile. Câte state au notificat măsuri și stadiul de după termen sunt
# numai în fișă. Planșa: 1080×1080, 1350 sau 1620, cea mai mică în care încap rândurile (images.ROWS_JS); cel mult 12 rânduri,
# iar când nu încap toate, „Și încă N în fișă”.
TERMS_MONTHS = 6
TERMS_RECENT = 30
TERMS_ROWS = 12
def _months_later(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def day_month_abbr(d: date) -> str:
    """„6 dec.”: ziua și luna prescurtată, pentru benzi."""
    return f"{d.day} {MONTHS_ABBR_RO[d.month - 1]}."


def terms_context(reports: list[DirectiveReport], today: date) -> dict:
    until = _months_later(today, TERMS_MONTHS)
    since = today - timedelta(days=TERMS_RECENT)
    rows, recent = [], []
    for report in reports:
        d, ro = report.directive, _ro(report)
        if not d.main_deadline or not since <= d.main_deadline <= until:
            continue
        note = next((n for n in d.transposition_notes if n.date == d.main_deadline), None)
        source, source_label = deadline_source(d.celex, d, d.main_deadline)
        row = {"date": d.main_deadline, "celex": d.celex, "name": d.short_name_ro, "official": official_number(d),
               "n_ro": len(distinct_acts(ro.measures)), "n_states": sum(1 for s in report.statuses if s.measures),
               "states": len(report.statuses), "stage": ro.stage, "stage_label": ro.stage_label_ro,
               "deadline_ref": note_ref(note), "source": source, "source_label": source_label, "measures_url": nim_url(d.celex)}
        (rows if d.main_deadline >= today else recent).append(row)
    rows.sort(key=lambda r: (r["date"], r["celex"]))
    recent.sort(key=lambda r: (r["date"], r["celex"]))
    n = len(rows)
    shown = rows[:TERMS_ROWS]
    months: list[dict] = []
    for r in shown:
        if not months or (months[-1]["y"], months[-1]["m"]) != (r["date"].year, r["date"].month):
            months.append({"y": r["date"].year, "m": r["date"].month,
                           "label": f"{MONTHS_RO[r['date'].month - 1].capitalize()} {r['date'].year}", "rows": []})
        months[-1]["rows"].append(r)
    return {"w": 1080, "h": BOARD_H, "retrieved": today, "until": until, "since": since, "rows": rows, "recent": recent,
            "months": months, "n": n, "more": n - len(shown), "recent_days": [r["date"] for r in recent]}


def terms_sheet(t: dict, registers: list[dict]) -> dict:
    day, n = t["retrieved"], t["n"]
    with_acts = sum(1 for r in t["rows"] if r["n_ro"])
    claim = (f"La {date_ro(day)}, {cate(n, 'directivă urmărită avea', 'directive urmărite aveau')} termenul principal "
             "în următoarele șase luni"
             + ("." if not n else
                "; România notificase deja acte pentru ea." if n == 1 and with_acts else
                "; România nu notificase încă acte pentru ea." if n == 1 else
                f"; România notificase deja acte pentru {with_acts} dintre ele."))
    return _sheet(
        BOARD_SLUGS["termene"], "Termenele din lunile următoare",
        "Directivele urmărite al căror termen principal vine în următoarele șase luni și actele notificate deja de România.",
        claim, "EUR-Lex (termenele și măsurile naționale notificate)", registers, "infografice/termene.html", t["w"], t["h"],
        "Directivele urmărite cu termenul principal între ziua datelor și aceeași zi peste șase luni; termenele trecute "
        "în ultimele 30 de zile apar separat. Se numără actele notificate de România în EUR-Lex până la ziua datelor. "
        "Un act notificat nu arată că directiva este aplicată complet: statele notifică și legi mai vechi sau modificări "
        "ulterioare.",
        {"value": cate(n, "termen", "termene"), "line": "în următoarele șase luni",
         "source": "EUR-Lex · termene"},
        kind="termene", t=t)


# --- D-017 (2): „Te privesc direct” -------------------------------------------------------------------------------
# Actele urmărite, neieșite din vigoare, încadrate „te privesc direct” (direct_acts, criteriul aprobat la 2026-12-06): stadiul
# României la directive, în ordinea celor șapte stadii; la regulamente, care se aplică direct, numai dacă registrul
# Comisiei arată o procedură deschisă (sau că nu au fost încă verificate); trei exemple, o selecție editorială
# fixă (DIRECT_EXAMPLES), din care rămân numai actele încă urmărite și încadrate, completate cu directivele cu termenul
# cel mai recent, apoi cu regulamente.
DIRECT_STAGES = (Stage.not_due, Stage.due_no_action, Stage.case_closed, Stage.formal_notice, Stage.reasoned_opinion,
                 Stage.referred, Stage.fines)
DIRECT_SHORT = {**{st: STAGE_LABEL_RO[st] for st in DIRECT_STAGES}, Stage.fines: "Procedură de sancționare"}
DIRECT_EXAMPLES = ("32024L2853", "32023L2225", "32024R0886")  # produsele cu defecte, creditele de consum, plățile instant


def direct_unchecked_ro(n: int) -> str:
    """Regulamentele despre care registrul nu a fost încă întrebat: nu intră nici la „cu”, nici la „fără” procedură."""
    return f"Pentru {'un regulament' if n == 1 else cate(n, 'regulament', 'regulamente')}, situația nu a fost verificată în registru."


def direct_asked_ro(asked: Counter, today: date) -> str:
    """Când a fost întrebat registrul despre regulamentele fără procedură deschisă, cu câte sunt din fiecare zi; gol
    când toate au ziua ediției."""
    days = sorted(asked)
    if not days or days == [today]:
        return ""
    if len(days) == 1:
        return f"verificare din {date_ro(days[0])}"
    if len(days) == 2:
        first = day_month_abbr(days[0]) if days[0].year == days[1].year else date_abbr(days[0])
        return f"verificate: {nr(asked[days[0]])} la {first}, {nr(asked[days[1]])} la {day_month_abbr(days[1])} {days[1].year}"
    return f"verificate între {date_abbr(days[0])} și {date_abbr(days[-1])}"


def direct_context(reports: list[DirectiveReport], regulations: list[RegulationReport], today: date,
                   chosen: set[str] | None = None) -> dict:
    chosen = direct_acts([*reports, *regulations]) if chosen is None else chosen
    dirs = [r for r in reports if r.directive.celex in chosen]
    regs = [r for r in regulations if r.regulation.celex in chosen]
    stages = Counter(_ro(r).stage for r in dirs)
    reg_ro = [(r, next(s for s in r.statuses if s.country == "RO")) for r in regs]
    unseen = {r.regulation.celex for r, _ in reg_ro if r.scanned is None and not r.cases_fetched}
    unchecked = len(unseen)
    # Deschisă = un stadiu din scara Comisiei; un regulament neverificat nu intră în celelalte două numărători.
    # Cele fără procedură deschisă au ziua în care a fost întrebat registrul despre fiecare: ziua ediției, când
    # procedurile lui au fost preluate, altfel ziua verificării săptămânale (ca în date/regulamente.csv).
    asked = Counter(r.register_day if r.cases_fetched else r.scanned for r, ro in reg_ro
                    if ro.stage not in LADDER and r.regulation.celex not in unseen)
    reg_open = sum(1 for r, ro in reg_ro if ro.stage in LADDER and r.regulation.celex not in unseen)
    acts = {r.directive.celex: {"celex": r.directive.celex, "name": r.directive.short_name_ro, "kind": "Directivă",
                                "path": f"directiva/{r.directive.celex}/", "stage": _ro(r).stage,
                                "stage_label": STAGE_LABEL_RO[_ro(r).stage], "deadline": r.directive.main_deadline}
            for r in dirs}
    for r, ro in reg_ro:
        label = ("Situație neverificată în registru" if r.scanned is None and not r.cases_fetched else
                 STAGE_LABEL_RO[ro.stage] if ro.stage in LADDER else "Fără procedură deschisă")
        acts[r.regulation.celex] = {"celex": r.regulation.celex, "name": r.regulation.short_name_ro, "kind": "Regulament",
                                    "path": f"regulament/{r.regulation.celex}/", "stage": ro.stage, "stage_label": label,
                                    "deadline": None}
    dir_open = sum(stages[st] for st in LADDER)
    examples = [acts[c] for c in DIRECT_EXAMPLES if c in acts]
    rest = sorted((a for a in acts.values() if a not in examples),
                  key=lambda a: (a["kind"] != "Directivă", -(a["deadline"] or date.min).toordinal(), a["celex"]))
    examples += rest[:3 - len(examples)]
    return {"w": 1080, "h": 1350, "retrieved": today, "n": len(acts), "n_dir": len(dirs), "n_reg": len(regs),
            "stages": [(st, STAGE_LABEL_RO[st], stages[st]) for st in DIRECT_STAGES], "reg_open": reg_open,
            "dir_open": dir_open, "open_total": dir_open + reg_open,
            "short": DIRECT_SHORT,
            "reg_none": len(regs) - reg_open - unchecked, "reg_unchecked": unchecked, "examples": examples,
            "reg_asked": direct_asked_ro(asked, today),
            # În afirmația de citat ziua se scrie mereu: așa rămâne aceeași frază, cu paranteza volatilă, în fiecare zi.
            "asked_claim": direct_asked_ro(asked, today) or f"verificare din {date_ro(register_day(regs) if regs else today)}",
            "unchecked_ro": direct_unchecked_ro(unchecked) if unchecked else ""}


def direct_sheet(t: dict, registers: list[dict]) -> dict:
    day = t["retrieved"]
    claim = (f"La {day_said(day, _register_day_of(registers, day))}, {cate_nr(t['n'], 'act urmărit', 'acte urmărite')} de {SITE_NAME} {'care nu ieșise din vigoare privea' if t['n'] == 1 else 'care nu ieșiseră din vigoare priveau'} "
             f"direct oamenii, schimbându-le drepturile, obligațiile, produsele sau serviciile folosite: {cate_nr(t['n_dir'], 'directivă', 'directive')} și "
             f"{cate_nr(t['n_reg'], 'regulament', 'regulamente')}. {cate_nr(t['open_total'], 'act avea', 'acte aveau') if t['open_total'] else 'Niciun act nu avea'} "
             f"{'cel puțin o' if t['open_total'] else 'vreo'} procedură deschisă{' identificată în registru pentru România' if t['reg_unchecked'] else ' împotriva României'}"
             + (f": {cate_nr(t['dir_open'], 'directivă', 'directive')} și {cate_nr(t['reg_open'], 'regulament', 'regulamente')}" if t["open_total"] else "") + "."
             + (f" Regulamente fără procedură deschisă: {nr(t['reg_none'])} ({t['asked_claim']})." if t["reg_none"] else "")
             + (f" {direct_unchecked_ro(t['reg_unchecked'])}" if t["reg_unchecked"] else ""))
    return _sheet(
        BOARD_SLUGS["te-privesc"], "Te privesc direct",
        "Directivele și regulamentele urmărite care îți schimbă drepturile, obligațiile, produsele sau serviciile, cu "
        "stadiul României.",
        claim, f"registrul Comisiei Europene, EUR-Lex și selecția „Te privesc direct” a {SITE_NAME}", registers,
        "infografice/te-privesc.html", t["w"], t["h"],
        "Actele urmărite care nu au ieșit din vigoare, încadrate „te privesc direct”: îți dau drepturi sau obligații ca persoană ori schimbă produsele "
        "și serviciile pe care le folosești (încadrarea fiecărui act a fost verificată de doi recenzenți). "
        "La directive, stadiul României; regulamentele se aplică direct, deci contează numai dacă registrul Comisiei "
        "arată o procedură deschisă. Exemplele sunt o selecție.",
        {"value": cate_nr(t["n"], "act", "acte"), "line": "în selecția „Te privesc direct”",
         "source": "EUR-Lex și registrul Comisiei"},
        kind="direct", t=t)


# --- D-017 (3): România pe domenii ---------------------------------------------------------------------------------
# Directivele urmărite pe capitolele de prim nivel ale Repertoriului legislației UE (câmpul areas din Cellar), cu
# stadiul României: o bară stivuită pe domeniu, toate pe aceeași scară de la zero. O directivă cu mai multe domenii
# se numără în fiecare, cu același stadiu, deci totalurile pe domenii se pot suprapune. Numele scurte de pe planșă
# sunt ale noastre; fișa are codul și numele oficial EUR-Lex.
AREA_SHORT = {
    "01": "Chestiuni generale și instituționale", "02": "Uniunea vamală și mărfurile", "03": "Agricultură",
    "04": "Pescuit", "05": "Muncă și politică socială", "06": "Stabilire și servicii", "07": "Transporturi",
    "08": "Concurență", "09": "Impozitare", "10": "Economie, monedă și capital", "11": "Relații externe",
    "12": "Energie", "13": "Industrie și piață internă", "14": "Politică regională", "15": "Mediu, consumatori, sănătate",
    "16": "Știință, educație și cultură", "17": "Dreptul întreprinderilor", "18": "Politica externă și de securitate",
    "19": "Libertate, securitate și justiție", "20": "Europa cetățenilor",
}


# Lățimea coloanei barelor pe planșă (static/infografic.css, .ar-rows) și segmentul sub care semnul stadiului trece la
# varianta îngustă (.is-narrow).
AREA_BAR_PX = 497
AREA_NARROW_PX = 12


def areas_context(reports: list[DirectiveReport], areas: dict[str, str], today: date) -> dict:
    by: dict[str, Counter] = {}
    for r in reports:
        st = _ro(r).stage
        for code in sorted(set(r.directive.areas)) or [""]:
            by.setdefault(code, Counter())[st] += 1
    rows = []
    for code, c in by.items():
        total = sum(c.values())
        rows.append({"code": code, "short": AREA_SHORT.get(code, areas.get(code, code)) if code else NO_AREA,
                     "official": areas.get(code, "") if code else NO_AREA, "total": total,
                     "open": sum(c[st] for st in LADDER),
                     "parts": [(st, c[st]) for st in DIRECT_STAGES]})
    rows.sort(key=lambda r: (not r["code"], _fold(r["short"])))
    top = max((r["total"] for r in rows), default=0)
    for r in rows:
        r["segs"] = [(st, k, round(100 * k / top, 3)) for st, k in r["parts"] if k] if top else []
    stages = Counter(_ro(r).stage for r in reports)
    return {"w": 1080, "h": BOARD_H, "retrieved": today, "rows": rows, "n": len(reports),
            "n_open": sum(stages[st] for st in LADDER), "n_links": sum(r["total"] for r in rows if r["code"]),
            "n_none": sum(1 for r in reports if not r.directive.areas),
            "legend": [(st, DIRECT_SHORT[st]) for st in DIRECT_STAGES], "narrow": 100 * AREA_NARROW_PX / AREA_BAR_PX,
            "n_areas": sum(1 for r in rows if r["code"]), "short": DIRECT_SHORT, "totals": [(st, STAGE_LABEL_RO[st], stages[st]) for st in DIRECT_STAGES]}


def areas_sheet(t: dict, registers: list[dict]) -> dict:
    day = t["retrieved"]
    named = [r for r in t["rows"] if r["code"]]
    top = max((r["total"] for r in named), default=0)
    big = sorted((r["official"] or r["short"] for r in named if r["total"] == top), key=_fold)  # la egalitate, toate
    domains, said = cate(len(named), "domeniu", "domenii"), day_said(day, _register_day_of(registers, day))
    n, n_none, n_open = t["n"], t["n_none"], t["n_open"]
    n_in = n - n_none

    def una(k: int) -> str:  # „una se încadra”, nu „1 se încadra”
        return "una" if k == 1 else str(k)

    if n == 1:  # o singură directivă: procedura la singular
        procedure = (f"Comisia {'avea cel puțin o' if n_open else 'nu avea nicio'} procedură deschisă împotriva României "
                     f"pentru această directivă.")
    else:
        procedure = (f"la {una(n_open) if n_open else 'niciuna'} dintre "
                     f"{'toate directivele urmărite' if n_none else 'aceste directive'}, "
                     f"Comisia {'avea cel puțin o' if n_open else 'nu avea nicio'} procedură deschisă împotriva României.")
    if not n:
        claim = f"La {said}, {SITE_NAME} nu urmărea nicio directivă."
    elif not n_none:
        claim = (f"La {said}, {cate(n, 'directivă urmărită', 'directive urmărite')} de {SITE_NAME} "
                 f"{'se încadra' if n == 1 else 'se încadrau'} în {domains} EUR-Lex; {procedure}")
    elif not n_in:  # nicio directivă cu domeniu
        claim = (f"La {said}, {SITE_NAME} urmărea {cate(n, 'directivă', 'directive')}, "
                 f"{'fără domeniu EUR-Lex înregistrat' if n == 1 else 'niciuna cu domeniu EUR-Lex înregistrat'}; "
                 f"{procedure}")
    else:  # totalul, câte au cel puțin un domeniu și câte n-au niciunul, separat
        claim = (f"La {said}, {SITE_NAME} urmărea {cate(n, 'directivă', 'directive')}: "
                 f"{una(n_in)} {'se încadra' if n_in == 1 else 'se încadrau'} în {domains} EUR-Lex, iar {una(n_none)} "
                 f"{'nu avea' if n_none == 1 else 'nu aveau'} domeniu înregistrat; {procedure}")
    if top > 1:  # cu cel mult o directivă pe domeniu, „cele mai multe” n-are sens
        names = [f"„{b}”" for b in big]
        claim += (f" Cele mai multe directive urmărite sunt în domeniul {names[0]}: {top}." if len(names) == 1 else
                  f" Cele mai multe directive urmărite, câte {top}, sunt în domeniile {_si(names)}.")
    return _sheet(
        BOARD_SLUGS["domenii"], "România pe domenii",
        "Directivele urmărite pe domeniile Repertoriului legislației UE, cu stadiul României în fiecare.",
        claim, "EUR-Lex (Repertoriul legislației UE) și registrul Comisiei Europene", registers,
        "infografice/domenii.html", t["w"], t["h"],
        "Directivele urmărite, pe capitolele de prim nivel ale Repertoriului legislației UE din EUR-Lex. O directivă "
        "poate apărea în mai multe domenii: se numără în fiecare, cu același stadiu, deci totalurile pe domenii se "
        "pot suprapune. Numele scurte de pe imagine sunt ale noastre.",
        {"value": domains, "line": "ale directivelor urmărite",
         "source": "EUR-Lex · Repertoriu"},
        kind="domenii", t=t)


# --- D-017 (4): intervalele dintre etapele procedurii ----------------------------------------------------------------
# Procedurile Comisiei împotriva României legate de actele urmărite (aceeași sferă ca D-016), fiecare o singură dată
# (după numărul cauzei, cu deciziile din toate copiile). Trei intervale: prima punere în întârziere -> primul aviz
# motivat care nu e suplimentar -> prima sesizare a Curții (art. 258) -> prima hotărâre sau ordonanță a Curții în
# cauză pe acea sesizare ori clasarea, dacă vine prima; o sesizare amânată sau retrasă fără hotărâre ori ordonanță nu
# contează (o retragere privește cea mai recentă sesizare art. 258 ori decizie art. 260 dinaintea ei). Fiecare interval
# numără doar procedurile ajunse la capătul lui, deschise sau nu; sub INTERVAL_MIN de proceduri, planșa dă cel mai scurt
# și cel mai lung interval în locul medianei (interval_text).
# Completează „Cât durează procedurile”, care arată durata întreagă.
INTERVAL_MIN = 10
INTERVALS = (
    ("fn_ro", "De la punerea în întârziere la avizul motivat"),
    ("ro_ref", "De la avizul motivat la sesizarea Curții"),
    ("ref_end", "De la sesizarea Curții la hotărâre, ordonanță sau clasare"),
)
RULING_RO = {"judgment": "hotărârea Curții", "order": "ordonanța Curții"}


def _supplementary(dec) -> bool:
    return "additional" in dec.type_en.lower() if dec.type_en else "suplimentar" in (dec.label_ro or "").lower()


def _median(days: list[int]) -> int:
    """Mediana unei liste ordonate, rotunjită la zi (la număr par, media celor două din mijloc, x,5 în sus)."""
    n = len(days)
    return days[n // 2] if n % 2 else (days[n // 2 - 1] + days[n // 2] + 1) // 2


def nice_axis(value: int) -> dict:
    """Scara comună a intervalelor: patru pași egali, cel mai mic pas din seria 1, 2, 5, 10, 20, 50… care cuprinde
    `value`, cea mai mare valoare desenată."""
    unit = 1
    while True:
        for k in (1, 2, 5):
            if 4 * k * unit >= value:
                step = k * unit
                return {"end": 4 * step, "ticks": [{"x": 25 * i, "label": nr(i * step) if i < 4 else zile_nr(4 * step)} for i in range(5)]}
        unit *= 10


def interval_text(r: dict) -> tuple[str, str]:
    """Valoarea unui rând de pe planșă și lămurirea ei, după câte proceduri au ajuns la capătul intervalului."""
    if r["sign"] == "median":
        between = zile_nr(r["q1"]) if r["q1"] == r["q3"] else f"{nr(r['q1'])}–{zile_nr(r['q3'])}"
        return zile_nr(r["median"]), f"{between} la mijloc"
    if r["sign"] == "range":
        return f"{nr(r['min'])}–{zile_nr(r['max'])}", "cel mai scurt și cel mai lung"
    if r["sign"] == "same":
        return "Aceeași durată", zile_nr(r["min"])
    if r["sign"] == "one":
        return "Singurul interval observat", zile_nr(r["min"])
    return ("Nicio procedură ajunsă la capătul intervalului" if r["n_start"] else "Nicio procedură la etapa de plecare"), ""


def interval_sentence(r: dict) -> str:
    """Aceeași valoare, ca propoziție de citat."""
    cases = f"{r['n']} din {cate(r['n_start'], 'procedură', 'proceduri')}"
    if r["sign"] == "median":
        return f"{r['label']}, mediana a fost de {zile_nr(r['median'])} pentru {cases}."
    if r["sign"] == "range":
        return f"{r['label']}, cel mai scurt interval a fost de {zile_nr(r['min'])}, iar cel mai lung, de {zile_nr(r['max'])}, pentru {cases}."
    if r["sign"] == "same":
        return f"{r['label']}, toate intervalele au fost de {zile_nr(r['min'])}, pentru {cases}."
    if r["sign"] == "one":
        return f"{r['label']}, singurul interval observat a fost de {zile_nr(r['min'])}, pentru {cases}."
    if r["n_start"]:
        return f"{r['label']}, nicio procedură nu a ajuns la capătul intervalului ({cases})."
    return f"{r['label']}, nicio procedură nu a ajuns la etapa de plecare."


def intervals_context(reports: list[DirectiveReport], regulations: list[RegulationReport], today: date) -> dict:
    statuses = [r.statuses for r in reports] + [g.statuses for g in regulations]
    copies: dict[str, dict[date, list]] = {}  # cauză -> zi -> deciziile din toate copiile
    for sts in statuses:
        for s in sts:
            if s.country != "RO":
                continue
            for c in s.cases:
                for dec in c.decisions:
                    copies.setdefault(c.number, {}).setdefault(dec.date, []).append(dec)
    cases: dict[str, dict] = {}
    for number, days in copies.items():
        seen = cases[number] = {}
        for day, found in days.items():
            # Aceeași regulă ca în ro_decisions: o copie fără tipul englezesc e aceeași decizie cu cea tipizată care are
            # aceeași formulare românească, dacă formularea duce la un singur tip. Copia tipizată câștigă, iar
            # hotărârea Curții se păstrează din oricare copie (copiile pot avea istorice parțiale). Limita din
            # ro_decisions rămâne: o copie fără tip, cu altă formulare sau cu o formulare folosită în aceeași zi pentru
            # două tipuri, e decizie separată (aici: o sesizare pe care retragerea n-o atinge). Nu apare azi (6 dec. 2026).
            for dec, key in zip(found, decision_keys(found), strict=True):
                old = seen.get(key)
                if old is None:
                    seen[key] = dec
                    continue
                keep, other = (dec, old) if dec.type_en and not old.type_en else (old, dec)
                if not keep.court_ruling and other.court_ruling:
                    keep = copy.copy(keep)
                    keep.court_ruling = other.court_ruling
                seen[key] = keep
    out = {k: {"rows": [], "n_start": 0} for k, *_ in INTERVALS}

    def add(key, number, start, end, end_label=""):
        out[key]["rows"].append({"case": number, "case_url": PUBLIC_CASE.format(number=number), "start": start,
                                 "end": end, "days": (end - start).days, "end_label": end_label})

    for number, found in sorted(cases.items()):
        decs = sorted(found.values(), key=lambda d: (d.date, d.type_en, d.label_ro))
        first = lambda st, ok=lambda d: True: next((d.date for d in decs if _decision_group(d) == st and ok(d)), None)  # noqa: E731
        fn, ro = first(Stage.formal_notice), first(Stage.reasoned_opinion, lambda d: not _supplementary(d))
        # O retragere sau o amânare privește cea mai recentă sesizare art. 258 ori decizie art. 260 dinaintea ei (una
        # din aceeași zi doar dacă nu e alta înainte: o re-sesizare din ziua retragerii nu e cea retrasă).
        # O sesizare art. 258 amânată sau retrasă fără hotărâre ori ordonanță a Curții nu a ajuns la Curte; una
        # retrasă după ce a ajuns acolo are ordonanța de radiere și se numără, cu ordonanța drept capăt.
        all_refs = [d for d in decs if _decision_group(d) in (Stage.referred, Stage.fines)]
        withdrawn = set()
        for w in decs:
            if w.withdraws_referral:
                target = next((d for d in reversed(all_refs) if d.date < w.date), None) or next(
                    (d for d in reversed(all_refs) if d.date == w.date), None)
                if target is not None:
                    withdrawn.add(id(target))
        ref_dec = next((d for d in all_refs if _decision_group(d) == Stage.referred
                        and (d.court_ruling or id(d) not in withdrawn)), None)
        ref = ref_dec.date if ref_dec else None
        if fn:
            out["fn_ro"]["n_start"] += 1
            if ro and ro >= fn:
                add("fn_ro", number, fn, ro)
        if ro:
            out["ro_ref"]["n_start"] += 1
            if ref and ref >= ro:
                add("ro_ref", number, ro, ref)
        if ref:
            out["ref_end"]["n_start"] += 1
            # Capătul: hotărârea sau ordonanța pe sesizarea aleasă, ori prima clasare de la ea încoace, dacă vine prima.
            cr = ref_dec.court_ruling
            ends = [(cr.date, RULING_RO[cr.kind])] if cr and cr.date >= ref else []
            ends += [(d.date, "clasarea") for d in decs if _decision_group(d) == Stage.case_closed and d.date >= ref]
            if ends:
                add("ref_end", number, ref, *min(ends))
    rows = []
    for key, label in INTERVALS:
        r = out[key]
        r["rows"].sort(key=lambda x: (x["days"], x["case"]))
        days = [x["days"] for x in r["rows"]]
        n = len(days)
        full = n >= INTERVAL_MIN
        row = {"key": key, "label": label, "n": n, "n_start": r["n_start"], "rows": r["rows"],
               "sign": "median" if full else "none" if not n else "one" if n == 1 else "same" if days[0] == days[-1] else "range",
               "median": _median(days) if full else None, "q1": days[n // 4] if full else None,
               "q3": days[(3 * n) // 4] if full else None,
               "min": days[0] if days else None, "max": days[-1] if days else None}
        row["value"], row["note"] = interval_text(row)
        rows.append(row)
    return {"w": 1080, "h": 1080, "retrieved": today, "n_cases": len(cases), "min_cases": INTERVAL_MIN, **interval_marks(rows)}


def interval_marks(rows: list[dict]) -> dict:
    """Unde stau semnele fiecărui rând pe scara comună, în % din lățimea ei; aceleași pe planșă și pe coperta din
    galerie. Un interval de 0 zile este o observație și are semn; un rând fără proceduri nu are."""
    seen = [r for r in rows if r["n"]]
    axis = nice_axis(max(r["q3"] if r["sign"] == "median" else r["max"] for r in seen)) if seen else None
    for r in seen:
        lo, hi = (r["q1"], r["q3"]) if r["sign"] == "median" else (r["min"], r["max"])
        r["lo"], r["hi"] = (round(100 * v / axis["end"], 3) for v in (lo, hi))
        r["mid"] = round(100 * r["median"] / axis["end"], 3) if r["sign"] == "median" else None
    return {"rows": rows, "axis": axis, "signs": {r["sign"] for r in seen},
            "all_median": all(r["sign"] == "median" for r in rows)}


def intervals_sheet(t: dict, registers: list[dict]) -> dict:
    claim = (f"La {day_said(t['retrieved'], _register_day_of(registers, t['retrieved']))}, registrul Comisiei Europene și Cellar arată următoarele intervale în procedurile "
             "împotriva României privind directivele și regulamentele urmărite. " + " ".join(map(interval_sentence, t["rows"])))
    seen = [r for r in t["rows"] if r["n"]]
    if t["all_median"]:
        words = NUMBER_WORDS_RO[len(seen)].capitalize()
        plate = {"value": f"{words} intervale", "line": f"Medianele pe o scară de 0–{zile_nr(t['axis']['end'])}", "intervals": seen,
                 "text": f"Medianele sunt {_si([nr(r['median']) for r in seen[:-1]] + [zile_nr(seen[-1]['median'])])}."}
    elif seen:
        plate = {"value": cate(len(seen), "interval observat", "intervale observate"), "line": "De la o etapă la următoarea"}
    else:
        plate = {"value": "Niciun interval observat", "line": "De la o etapă la următoarea"}
    return _sheet(
        BOARD_SLUGS["intervale"], "Intervalele dintre etapele procedurii",
        "Câte zile trec între etape în procedurile privind directivele și regulamentele urmărite.",
        claim, "registrul Comisiei Europene și Cellar (hotărârile Curții de Justiție)", registers,
        "infografice/intervale.html", t["w"], t["h"],
        "Procedurile Comisiei împotriva României legate de directivele și regulamentele urmărite, fiecare o singură "
        "dată. Primul interval merge de la prima punere în întârziere la primul aviz motivat care nu e suplimentar, al "
        "doilea până la prima sesizare a Curții (art. 258 TFUE), al treilea până la hotărârea sau ordonanța Curții dată "
        "pe acea sesizare ori până la clasare, dacă vine prima; o sesizare amânată sau retrasă fără hotărâre ori ordonanță a "
        "Curții nu se numără, iar o retragere privește sesizarea cea mai recentă dinaintea ei. Intră doar procedurile "
        "care au ajuns la capătul intervalului respectiv, chiar dacă sunt încă deschise.",
        {**plate, "source": "Registrul Comisiei și Cellar"},
        kind="intervale", t=t)


# --- D-029: comparația UE27 și procedurile deschise după tip și stadiu -------------------------------------------

def ue27_context(home: dict) -> dict:
    """Planșa „Directive cu proceduri deschise în UE27”: rândurile tabelului de pe Acasă (state_bars), în ordinea lui.
    Cifrele se refac din perechile (stat, directivă); o nepotrivire oprește construirea."""
    states, n, day = home["states"], home["n_past"], home["retrieved"]
    past = [r for r in home["rows"] if r["due"] != "future"]

    def check(what: str, want, got) -> None:
        if want != got:
            raise ValueError(f"planșa {BOARD_SLUGS['ue27']}, {day}: {what}: așteptat {want}, găsit {got}")

    check("statele", MATRIX_ORDER, [s["code"] for s in states])
    # Eligibilitatea, refăcută din termen: cel din ziua ediției nu a trecut încă.
    for r in home["rows"]:
        check(f"termenul {r['celex']}", "none" if not r["deadline"] else "past" if r["deadline"] < day else "future", r["due"])
    check("numărul directivelor eligibile", n, len(past))
    check("directivele distincte", n, len({r["celex"] for r in past}))
    check("directivele fără termen principal", home["n_undated"], sum(r["due"] == "none" for r in past))
    excluded = False
    for i, s in enumerate(states):
        check(f"{s['code']}, ordinea celulelor", [s["code"]] * n, [r["cells"][i].country for r in past])
        check(f"{s['code']}, suma stadiilor", n, sum(k for _, k in s["stages"]))
        # O procedură activă a cărei ultimă decizie este o clasare nu dă un stadiu deschis nici pe Acasă: fișa o spune.
        for r in past:
            live = [c for c in r["cells"][i].cases if c.active]
            if live and not any(c.stage in OPEN_STAGES for c in live):
                excluded = True
                print(f"avertisment: planșa {BOARD_SLUGS['ue27']}, {day}: {r['celex']}, {s['code']}: nu se numără, toate cauzele active "
                      f"au ca ultimă decizie o clasare: {', '.join(c.number for c in live)}")
        check(f"{s['code']}, directivele cu o procedură deschisă", s["open"],
              sum(any(c.active and c.stage in OPEN_STAGES for c in r["cells"][i].cases) for r in past))
    axis = axis_end(max(s["open"] for s in states))
    # Peste 100, etichetele din 25 în 25 s-ar atinge: rămân capetele.
    ticks = range(0, axis + 1, CHART_STEP if axis <= 100 else axis)
    undated = home["n_undated"]
    return {
        "w": 1080, "h": 1620, "retrieved": day, "n_past": n, "n_undated": undated, "axis": axis,
        "ticks": [{"n": k, "x": round(100 * k / axis, 4)} for k in ticks],
        "states": [{"code": s["code"], "name": s["name"], "open": s["open"], "x": round(100 * s["open"] / axis, 4)} for s in states],
        "median": sorted(s["open"] for s in states)[len(states) // 2],
        "covers": f"Comparația acoperă {'o directivă urmărită' if n == 1 else cate(n, 'directivă urmărită', 'directive urmărite')} "
                  f"cu termenul trecut{f' sau fără termen principal ({undated} fără termen principal)' if undated else ''}."
                  if n else "Setul comparației are 0 directive eligibile.",
        "unit": "O directivă se numără o singură dată pe stat dacă are cel puțin o procedură deschisă.",
        "closed_note": UE27_CLOSED if excluded else "",  # pe planșă și în citat numai când schimbă o cifră
        "sources": home["sources"],
    }


UE27_CLOSED = ("Dacă toate cauzele active ale unei directive într-un stat au ca ultimă decizie o clasare, directiva rămâne în afara "
               "numărătorii pentru statul respectiv.")


def ue27_sheet(t: dict, registers: list[dict]) -> dict:
    n, ro, undated = t["n_past"], t["states"][0]["open"], t["n_undated"]
    if n == 0:
        claim = "comparația UE27 nu are nicio directivă eligibilă."
    elif n == 1:
        claim = f"singura directivă eligibilă {'are cel puțin o' if ro else 'nu are nicio'} procedură deschisă a Comisiei Europene împotriva României."
    else:
        claim = f"în România, {ro} din {cate(n, 'directivă', 'directive')} eligibile {'are' if ro == 1 else 'au'} cel puțin o procedură deschisă a Comisiei Europene."
    past = "termenul trecut sau fără termen principal" if undated else "termenul trecut"
    return _sheet(
        BOARD_SLUGS["ue27"], "Directive cu proceduri deschise în UE27",
        f"În fiecare dintre cele 27 de state, câte directive urmărite cu {past} au cel puțin o procedură deschisă a Comisiei.",
        f"La {day_said(t['retrieved'], _register_day_of(registers, t['retrieved']))}, {claim}",
        "registrul Comisiei Europene și EUR-Lex (Cellar)", [*registers[1:], registers[0]],
        "infografice/ue27.html", t["w"], t["h"],
        " ".join([t["covers"],
                  *([f"{'Aceasta este o directivă' if undated == 1 else f'Cele {undated} sunt directive'} pentru care EUR-Lex nu "
                     "înregistrează nicio dată de transpunere."] if undated else []),
                  "O directivă al cărei termen principal cade în ziua ediției intră în comparație din ziua următoare.", t["unit"],
                  UE27_CLOSED,
                  "O procedură deschisă nu dovedește o încălcare. Clasarea unei cauze nu confirmă aplicarea corectă."]),
        {"value": "27 de state", "line": "România prima, apoi ordinea protocolară a UE.",
         "said": "Comparație între 27 de state. România prima, apoi ordinea protocolară a UE.",
         "source": "EUR-Lex și registrul Comisiei"},
        kind="ue27", t=t, copy_extra=" ".join(filter(None, [t["covers"], t["closed_note"]])), gallery_about=f"Din directivele urmărite cu {past}.",
        csv="date/toate.csv", csv_label="Descarcă datele directivelor (CSV)")


# Ce înseamnă tipurile din registru, în fișa D-029 (numele: YEAR_KIND_RO, și pentru un tip fără nicio procedură deschisă). Un
# tip fără text aici lasă planșa deoparte, cu un avertisment.
KIND_EXPLAIN = {
    CaseKind.non_communication: "Comisia a deschis cauza în legătură cu necomunicarea măsurilor naționale pentru o directivă.",
    CaseKind.non_conformity: "Comisia contestă dacă măsurile naționale corespund cerințelor unei directive.",
    CaseKind.bad_application: "Comisia contestă modul în care este aplicată o directivă.",
    CaseKind.other_law: "Comisia contestă modul în care este aplicat un regulament, un tratat sau o decizie.",
}


def matrix_context(procs: dict, series: dict | None = None) -> dict | None:
    """Procedurile deschise ale României după tip și stadiu, din rândurile paginii Proceduri (state_context). Matricea are
    cele patru stadii ale unei proceduri deschise; o procedură deschisă cu alt stadiu (ultima decizie este o clasare) se
    numără separat, intră în totalul general și ajunge în raport. Totalurile care nu se leagă opresc construirea."""
    day, live = procs["retrieved"], [r for r in procs["rows"] if r["active"]]
    slug = BOARD_SLUGS["matrice"]
    if any(not r["number"].strip() for r in live):
        raise ValueError(f"planșa {slug}, {day}: procedură deschisă fără număr INFR în registru")
    if twice := [k for k, n in Counter(r["number"] for r in live).items() if n > 1]:
        raise ValueError(f"planșa {slug}, {day}: proceduri de două ori în registru: {twice}")
    known = {k for k in KIND_ORDER if k in KIND_EXPLAIN and k in YEAR_KIND_RO}
    if new := ({r["kind"] for r in live} | set(KIND_ORDER)) - known:
        print(f"avertisment: planșa {slug} nu se face: tip de procedură fără text, {sorted(YEAR_KIND_RO.get(k, str(k)) for k in new)}")
        return None
    outside = [r for r in live if r["stage"] not in LADDER]
    for r in outside:
        print(f"avertisment: planșa {slug}, {day}: {r['number']} ({r['kind_ro']}) este deschisă, dar ultima ei decizie o pune la "
              f"„{r['stage_label']}”; intră numai în totalul general")
    cells = Counter((r["kind"], r["stage"]) for r in live)
    rows = [{"kind": k, "label": YEAR_KIND_RO[k], "explain": KIND_EXPLAIN[k], "cells": (c := [cells[k, st] for st in LADDER]), "total": sum(c)}
            for k in KIND_ORDER]
    totals = [sum(cells[k, st] for k in KIND_ORDER) for st in LADDER]
    n = sum(totals) + len(outside)
    for what, got in (("procedurile deschise de pe pagina Proceduri", procs["n_open"]), ("numărul României din registru", procs["compare"]["me"]),
                      ("suma pe tipuri", sum(r["total"] for r in rows) + len(outside))):
        if got != n:
            raise ValueError(f"planșa {slug}, {day}: {what}: așteptat {n}, găsit {got}")
    same_day = bool(series) and series["now"]["day"] == day
    if not same_day:
        print(f"planșa {slug}, {day}: fără comparație cu seria pe ani ({'altă zi' if series else 'seria lipsește'})")
    elif series["now"]["n"] != len(series["now"]["numbers"]):
        raise ValueError(f"planșa {slug}, {day}: seria pe ani: așteptat {len(series['now']['numbers'])}, câte cauze numără, găsit {series['now']['n']}")
    elif differ := series["now"]["numbers"] ^ {r["number"] for r in live}:
        # Se compară cauzele, nu numai totalul. Seria urmează zilele deciziilor, deci numai o decizie datată după preluare
        # poate despărți cele două mulțimi: atunci fișa nu mai trimite la serie. Orice altă diferență oprește construirea.
        later = {r["number"] for r in procs["rows"] if any(d.date > day for d in r["decisions"])}
        if differ - later:
            raise ValueError(f"planșa {slug}, {day}: seria pe ani: așteptat aceleași {n} proceduri deschise, diferă {sorted(differ - later)}")
        print(f"avertisment: planșa {slug}, {day}: fără legătura spre seria pe ani, care numără altfel procedurile cu o decizie datată "
              f"după preluare: {', '.join(sorted(differ))}")
        same_day = False
    k = len(outside)
    return {
        "w": 1080, "h": 1350, "retrieved": day, "n": n, "rows": rows, "totals": totals, "inside": sum(totals),
        "stages": [(st, STAGE_LABEL_RO[st]) for st in LADDER],
        "blocks": [*((r["label"], r["cells"], r["total"]) for r in rows), ("Subtotal pentru cele patru stadii" if k else "Total pe stadii", totals, sum(totals))],
        "outside": f"{cate_nr(k, 'procedură deschisă are', 'proceduri deschise au')} ultima decizie în afara acestor stadii." if k else "",
        "by_kind": "Subtotal pe tip" if k else "Total pe tip",
        "by_stage": "Subtotal pentru cele patru stadii" if k else "Total pe stadii",
        "unit": "O cauză INFR se numără o singură dată" + (" în totalul general." if k else ", la tipul și stadiul curent din registru."),
        "sources": list(procs["sources"]), "series": same_day,
    }


def matrix_sheet(m: dict, ue27: dict, durations: dict, today: date) -> dict:
    n, day = m["n"], m["retrieved"]
    at_stage = [f"{nr(k)} la „{label}”" for (_, label), k in zip(m["stages"], m["totals"]) if k]
    parts = ([f"Procedura este la {at_stage[0].removeprefix('1 la ')}."] if at_stage else []) if n == 1 else [f"Din total, {'; '.join(at_stage)}."] if at_stage else []
    opened = cate_nr(n, "procedură deschisă împotriva României", "proceduri deschise împotriva României")
    return _sheet(
        BOARD_SLUGS["matrice"], "Procedurile deschise împotriva României, după tip și stadiu",
        "Toate procedurile deschise împotriva României din registrul Comisiei Europene, grupate după tipul și stadiul lor curent.",
        f"La {date_ro(day)}, registrul Comisiei Europene " + (f"arată {opened}." if n else "nu arată nicio procedură deschisă împotriva României."),
        "registrul Comisiei Europene pentru România", m["sources"], "infografice/matrice.html", m["w"], m["h"],
        f"{m['unit']} Sunt cuprinse toate procedurile deschise afișate pentru România, indiferent de act, de anul primei decizii "
        f"sau de existența unei fișe de act pe {SITE_NAME}. O procedură deschisă nu dovedește o încălcare. Clasarea unei cauze "
        "nu confirmă aplicarea corectă.",
        {"value": nr(n), "line": opened.split(" ", 1)[1], "said": f"{opened}.", "source": "Registrul Comisiei",
         "day": day if day != today else None},
        kind="matrice", m=m, day=day, copy_extra=" ".join([*parts, *([m["outside"]] if m["outside"] else [])]),
        gallery_about="Câte proceduri deschise sunt în fiecare combinație de tip și stadiu.",
        # Cifrele celorlalte planșe numai când toate au aceeași zi a datelor.
        others={"ue27": ue27["states"][0]["open"], "proceduri": durations["n_open"]} if day == today == ue27["retrieved"] else None,
        csv="date/proceduri-romania.csv", csv_label="Descarcă procedurile României (CSV)")


# --- D-016: pachetul lunar al Comisiei și anul într-o imagine ---------------------------------------------------
# Două imagini datate, fiecare cu fișa ei, din deciziile pe care registrul Comisiei le dă pentru România, în toate
# cauzele: pachetul de la 2026-12-16 (până atunci lipsea, de exemplu, INFR(2026)2286, fără act urmărit), anul de la
# 2026-12-17. Numai termenele din bilanțul anului privesc directivele urmărite. Totul se recalculează la fiecare
# construire din istoricul cauzelor: o ediție veche se schimbă dacă registrul își corectează istoricul. Când un act iese
# din lista celor urmărite, deciziile lui rămân, ca rânduri fără act urmărit. Adresa unei ediții rămâne aceeași
# (package_keys). Fără înregistrarea statului (StateRecord), ambele numără numai cauzele actelor urmărite și o spun.
#   infografice/pachet/<zi>/   o ediție a pachetului (ziua primei decizii), cu plansa.html și plansa.png alături
#   infografice/pachet/        toate edițiile, cea mai nouă prima
#   infografice/anul/<an>/     bilanțul unui an; provizoriu până trece anul
#   infografice/anul/          toți anii
PACKAGE_FROM = date(2025, 1, 1)  # edițiile publicate: de la primul pachet din 2025
PACKAGE_WINDOW = 7  # zile: deciziile din aceeași lună, la cel mult atât de prima zi a grupului, formează un pachet
YEARS_FROM = 2025
# Casetele planșei, în ordinea scării Comisiei; clasarea are aceeași greutate ca celelalte (D-016).
PACKAGE_BOXES = (Stage.formal_notice, Stage.reasoned_opinion, Stage.referred, Stage.case_closed)
PACKAGE_ORDER = (Stage.formal_notice, Stage.reasoned_opinion, Stage.referred, Stage.fines, Stage.case_closed, "other")
PACKAGE_LABEL = {
    Stage.formal_notice: "Punere în întârziere", Stage.reasoned_opinion: "Aviz motivat",
    Stage.referred: "Sesizarea Curții de Justiție", Stage.fines: "Procedura de sancționare (art. 260)",
    Stage.case_closed: "Clasarea cauzei", "other": "Altă decizie",
}
PACKAGE_COUNT = {
    Stage.formal_notice: ("punere în întârziere", "puneri în întârziere"), Stage.reasoned_opinion: ("aviz motivat", "avize motivate"),
    Stage.referred: ("sesizare a Curții de Justiție", "sesizări ale Curții de Justiție"),
    Stage.fines: ("decizie în procedura de sancționare (art. 260)", "decizii în procedura de sancționare (art. 260)"),
    Stage.case_closed: ("clasare", "clasări"),
    "other": ("altă decizie", "alte decizii"),
}


# Formulările deciziilor care nu mută procedura înainte, pentru copiile fără tip englezesc (vezi themis.classify):
# „Desistare”, „Adaptarea sancțiunilor financiare”, „Partial withdrawal”, „… Deferral”.
OTHER_LABEL = re.compile(r"withdrawal|deferral|modified financial sanction|desistare|retrager|amânar|adaptarea sancțiunilor",
                         re.I)


def _decision_group(dec) -> Stage | str:
    """Caseta unei decizii: stadiul în care o mută registrul (themis.classify). O decizie care nu mută procedura
    înainte (retragerea sau amânarea unei sesizări, adaptarea unei sancțiuni) e „altă decizie”: stadiul ei recalculat
    este cel de dinainte, nu o sesizare sau un aviz nou. Datele vechi, fără tipul englezesc, se recunosc după formularea
    românească (care uneori e chiar cea englezească): altfel păstrează stadiul."""
    if dec.withdraws_referral:
        return "other"
    if not dec.type_en:
        return "other" if OTHER_LABEL.search(dec.label_ro or "") else dec.stage
    try:
        group = classify(dec.type_en)
    except ValueError:
        # Un tip pe care themis nu îl cunoaște încă: nu-l punem într-o casetă la noroc, dar îl spunem la rulare.
        print(f"avertisment: tip de decizie necunoscut în infograficul lunar: {dec.type_en!r}")
        return "other"
    return "other" if group in (BACK, KEEP) else group


# Pe planșă, actul prescurtat la tip și număr: „Dir. (UE) 2024/790”, „Reg. (UE) 2019/317” (și pentru actele delegate sau
# de punere în aplicare: numărul le deosebește, iar numele întreg e în fișă).
ACT_PREFIX = re.compile(r"^(Directiva|Regulamentul)(?: delegat[ăa]?| de punere în aplicare)?")


def _short_label(label: str, group) -> str:
    """Eticheta rândului de pe planșă: formularea registrului până la articol; în procedura de sancționare, cu
    „art. 260”, ca o scrisoare în temeiul art. 260 să nu pară una în temeiul art. 258."""
    short = re.split(r",| art(?:icolul|\.) \d| \(formularea", label, maxsplit=1)[0].strip()
    return f"{short}, art. 260" if group == Stage.fines else short


def decision_keys(decisions: list[Decision]) -> list[tuple[date, str]]:
    """Cheia fiecărei decizii, în ordine: (ziua, tipul englezesc). O decizie fără tipul englezesc (date vechi pe o
    copie) e aceeași cu cea tipizată din aceeași zi cu aceeași formulare românească, dacă formularea duce la un
    singur tip; altfel cheia ei e formularea românească. Ce se păstrează dintre copii hotărăște fiecare apelant."""
    types: dict[tuple, set] = {}
    for d in decisions:
        if d.type_en:
            types.setdefault((d.date, d.label_ro), set()).add(d.type_en)
    keys = []
    for d in decisions:
        same = types.get((d.date, d.label_ro), set())
        keys.append((d.date, d.type_en or (next(iter(same)) if len(same) == 1 else d.label_ro)))
    return keys


def ro_decisions(reports: list[DirectiveReport], regulations: list[RegulationReport], since: date, until: date,
                 state: StateRecord | None = None) -> list[dict]:
    """Fiecare decizie a Comisiei pentru România, din `since` până în `until`, în cauzele legate de actele urmărite,
    o singură dată (cauză, zi, tipul deciziei), cu toate actele urmărite ale cauzei, întâi după CELEX: actele se
    adună după numărul cauzei, nu după copia în care apare decizia (copiile pot avea istorice parțiale).
    Cu `state` (toate procedurile împotriva României din registru), și deciziile din celelalte cauze: rândurile lor au
    `acts` gol, `title`, titlul din registru, și `title_ro`, titlul românesc verificat, când există."""
    acts = [(r.directive.celex, r.directive.short_name_ro, official_number(r.directive), f"directiva/{r.directive.celex}/", r.statuses)
            for r in reports]
    acts += [(g.regulation.celex, g.regulation.short_name_ro, g.regulation.official_ro, f"regulament/{g.regulation.celex}/", g.statuses)
             for g in regulations]
    case_acts: dict[str, list[dict]] = {}
    by_path: dict[str, dict] = {}
    copies: dict[tuple, list] = {}  # (cauză, zi) -> (caz, decizie) din toate copiile
    for celex, name, official, path, statuses in sorted(acts, key=lambda a: a[0]):
        act = by_path[path] = {"celex": celex, "name": name, "official": official, "path": path,
                               "short": ACT_PREFIX.sub(lambda m: "Dir." if m[1] == "Directiva" else "Reg.", official, 1)}
        for s in statuses:
            if s.country != "RO":
                continue
            for c in s.cases:
                listed = case_acts.setdefault(c.number, [])
                if celex not in {a["celex"] for a in listed}:
                    listed.append(act)
                for dec in c.decisions:
                    if since <= dec.date <= until:
                        copies.setdefault((c.number, dec.date), []).append((c, dec))
    for x in state.cases if state else []:
        # Paginile care arată cauza numai printr-un act delegat (pe pagina directivei lui), după actele ei directe.
        listed = case_acts.setdefault(x.case.number, [])
        listed += [by_path[p.path] for p in x.pages if p.path in by_path and by_path[p.path] not in listed]
        for dec in x.case.decisions:
            if since <= dec.date <= until:
                copies.setdefault((x.case.number, dec.date), []).append((x.case, dec))
    titles = {x.case.number: (x.case.title, x.title_ro) for x in state.cases} if state else {}
    out = []
    for (number, day), found in copies.items():
        rows: dict[tuple, dict] = {}
        # Copiile aceleiași decizii au aceeași cheie (decision_keys). Limită cunoscută: o copie fără tip, cu altă
        # formulare decât copia tipizată sau cu o formulare folosită în aceeași zi pentru două tipuri, rămâne rând
        # separat. Nu apare în datele de azi (6 dec. 2026).
        for (c, dec), key in zip(found, decision_keys([dec for _, dec in found]), strict=True):
            row = rows.get(key)
            if row is None or (not row["type_en"] and dec.type_en):
                group = _decision_group(dec)
                rows[key] = row = {
                    "date": day, "case": number, "case_url": PUBLIC_CASE.format(number=number),
                    "kind": c.kind, "kind_ro": CASE_KIND_RO[c.kind], "kind_full": c.kind_ro, "label": dec.label_ro,
                    "short": _short_label(dec.label_ro, group), "group": group, "type_en": dec.type_en,
                    "extra": "additional" in dec.type_en.lower() if dec.type_en else "suplimentar" in dec.label_ro.lower(),
                    "memo": (row or {}).get("memo") or (str(dec.memo_url) if dec.memo_url else ""),
                    "acts": case_acts.get(number, []),
                    "title": titles.get(number, ("", None))[0], "title_ro": titles.get(number, ("", None))[1],
                }
            if not row["memo"] and dec.memo_url:
                row["memo"] = str(dec.memo_url)
        for row in rows.values():
            # Fișa: comunicatul din care vine titlul, deja legat lângă el, nu se mai leagă o dată ca document al deciziei.
            t = row["title_ro"]
            row["title_memo"] = "" if row["acts"] or not t or t.basis != "comunicat" else (
                "same" if row["memo"] and romania.press_key(row["memo"]) == romania.press_key(str(t.sources[0].url)) else "other")
        out += rows.values()
    return sorted(out, key=lambda r: (r["date"], r["case"], r["label"]))


def group_packages(rows: list[dict]) -> list[list[dict]]:
    """Deciziile, în pachete: o zi începe un pachet nou când e în altă lună decât prima zi a pachetului, la mai mult de
    PACKAGE_WINDOW zile de ea sau când are un comunicat al Comisiei diferit de al pachetului (deciziile fără comunicat
    rămân cu pachetul lor); o zi cu un comunicat nou alături de cel vechi începe și ea pachet nou. 29 și 30 ianuarie
    2026 sunt un singur pachet; 11 și 26 martie, două."""
    days: dict[date, list[dict]] = {}
    for r in rows:
        days.setdefault(r["date"], []).append(r)
    packages: list[list[dict]] = []
    start, memos = None, set()
    for day in sorted(days):
        # Comunicatul după referința lui (inf_26_115), nu după adresă: /RO/ și /EN/ sunt același comunicat.
        own = {romania.press_key(r["memo"]) for r in days[day] if r["memo"]}
        # O zi care aduce un comunicat nou într-un pachet care are deja unul începe altă ediție (A, A+B, B: A | A+B, B).
        if (start is None or day.month != start.month or (day - start).days > PACKAGE_WINDOW
                or (memos and own - memos)):
            packages.append([])
            start, memos = day, set()
        packages[-1].extend(days[day])
        memos |= own
    return packages


def _package_order(r: dict) -> tuple:
    return (PACKAGE_ORDER.index(r["group"]), r["date"], r["case"])


# Înălțimea scrisă la construire pentru planșele care și-o aleg la randare (images.ROWS_JS), care o corectează și în fișă.
BOARD_H = 1350
# Cel mult atâtea rânduri ajung la randare, care le păstrează pe cele care încap (images.ROWS_JS) și scrie câte rămân în
# fișă. Întâi câte unul din fiecare casetă prezentă, apoi în ordinea listei (`rank`).
PACKAGE_ROWS = 15


# Ancora unei decizii pe fișa ediției ei vine din cauză și din felul deciziei, nu din locul ei în listă: o decizie mai
# veche apărută mai târziu în registru nu mută o legătură deja distribuită.
ANCHOR_KIND = {Stage.formal_notice: "punere", Stage.reasoned_opinion: "aviz", Stage.referred: "sesizare",
               Stage.fines: "sanctiune", Stage.case_closed: "clasare", "other": "alta"}


def decision_anchor(r: dict) -> str:
    """„infr-2026-2286-punere”, „infr-2015-2180-aviz-suplimentar”."""
    case = re.sub(r"[^a-z0-9]+", "-", r["case"].lower()).strip("-")
    return f"{case}-{ANCHOR_KIND[r['group']]}" + (("-suplimentara" if r["group"] == Stage.formal_notice else "-suplimentar") if r["extra"] else "")


# O cauză pe care registrul nu o încadrează la un act de pe site: lipsa ține de seria noastră, nu de temeiul ei juridic.
NO_ACT = "Niciun act asociat în seria Stadiu la zi"
_AMENDS_ABOUT = re.compile(r"Modificarea Directivei (?:\([A-Z]+\) )?(?:nr\. )?\d+/\d+(?:/[A-Za-z]+)? privind (.+)")


def board_title(name: str) -> str:
    """Numele unui act pe planșa pachetului, cu subiectul în față: „Modificarea Directivei 2009/103/CE privind asigurarea
    de răspundere civilă auto …” -> „Asigurarea de răspundere civilă auto …”. Numai pe planșă, unde numărul actului stă
    dedesubt, iar elipsa taie sfârșitul; un act care mai schimbă ceva și fișa păstrează numele întreg."""
    m = _AMENDS_ABOUT.fullmatch(" ".join(name.split()))
    if not m or cellar.SECOND_CHANGE.search(m[1]):
        return name
    return m[1][:1].upper() + m[1][1:]


def decision_subject(r: dict) -> tuple[str, str, str]:
    """Subiectul unei decizii în tabelul de lipit: textul, de unde vine titlul (gol la actele urmărite) și adresa
    comunicatului, când titlul îl urmează."""
    if r["acts"]:
        return "; ".join(f"{a['name']} ({a['official']})" for a in r["acts"]), "", ""
    if r["title_ro"]:
        if r["title_ro"].basis == "comunicat":
            return r["title_ro"].text, "titlu după comunicatul Comisiei", str(_get(r["title_ro"].sources[0], "url"))
        return r["title_ro"].text, "traducerea noastră", ""
    return r["title"], "titlul din registru, netradus", ""


def package_table(ed: dict) -> dict:
    """Tabelul de lipit al unei ediții: aceleași rânduri ca lista deciziilor, cu data numai când ediția are mai multe
    zile. `text`: același tabel cu tabulatori, pentru foi de calcul și pentru browserele care nu copiază HTML."""
    head = ["Procedura", "Decizia", *(["Data"] if ed["multi_day"] else []), "Subiectul"]
    rows, lines = [], []
    for r in ed["rows"]:
        subject, origin, url = decision_subject(r)
        cells = [r["label"], *([date_short(r["date"])] if ed["multi_day"] else [])]
        rows.append({"url": r["case_url"], "case": r["case"], "cells": cells, "subject": subject, "origin": origin,
                     "origin_url": url, "raw": not r["acts"] and not r["title_ro"]})
        note = f" ({origin}{': ' + url if url else ''})" if origin else ""
        lines.append("\t".join([r["case"], *cells, subject + note]))
    caption = (f"Deciziile Comisiei Europene privind România, {ed['when']}"
               + (" (toate cauzele din registru)" if ed["all_cases"] else " (actele urmărite)"))
    total = f"Total: {cate(ed['n'], 'decizie', 'decizii')} ({_si(ed['parts'])})"
    source = ("Surse: registrul Comisiei Europene (deciziile) și EUR-Lex (actele)" if any(r["acts"] for r in ed["rows"])
              else "Sursa: registrul Comisiei Europene") + ", date preluate la"
    where = f"({SITE_NAME}, {page_address('infografice/pachet/' + ed['key'] + '/')})"
    return {"head": head, "rows": rows, "caption": caption, "total": total, "source": source, "where": where,
            "text": "\n".join([caption, "\t".join(head), *lines, total, f"{source} {date_ro(ed['retrieved'])} {where}"])}


def package_context(rows: list[dict], retrieved: date, key: str | None = None, all_cases: bool = False) -> dict:
    """O ediție: totalurile pe casete, rândurile planșei (din care randarea păstrează câte încap) și toate rândurile pentru fișă. `all_cases`: rândurile cuprind toate cauzele României din registru, nu numai
    cele legate de actele urmărite."""
    rows = sorted(rows, key=_package_order)
    days = sorted({r["date"] for r in rows})
    rows = [{**r, "anchor": decision_anchor(r)} for r in rows]
    taken: set[str] = set()
    for r in rows:  # același fel de decizie de două ori în aceeași cauză și ediție: a doua primește un număr
        base, i = r["anchor"], 2
        while r["anchor"] in taken:
            r["anchor"], i = f"{base}-{i}", i + 1
        taken.add(r["anchor"])
    counts = Counter(r["group"] for r in rows)
    boxes = [(st, PACKAGE_LABEL[st], counts[st]) for st in PACKAGE_BOXES]
    if counts[Stage.fines]:  # „altă decizie” rămâne numai în rânduri și în afirmație: cel mult cinci casete
        boxes.append((Stage.fines, PACKAGE_LABEL[Stage.fines], counts[Stage.fines]))
    n = len(rows)
    first = [next(r for r in rows if r["group"] == g) for g in PACKAGE_ORDER if counts[g]]
    ranked = [*first, *(r for r in rows if r not in first)][:PACKAGE_ROWS]
    shown = sorted(({**r, "rank": i} for i, r in enumerate(ranked)), key=_package_order)
    parts = [cate(counts[g], *PACKAGE_COUNT[g]) for g in PACKAGE_ORDER if counts[g]]
    extra = [r for r in rows if r["extra"]]
    return {
        "w": 1080, "h": BOARD_H, "retrieved": retrieved, "key": key or days[0].isoformat(), "days": days,
        "when": _days_ro(days), "n": n, "boxes": boxes, "rows": rows, "shown": shown, "more": n - len(shown),
        "parts": parts, "n_extra": len(extra), "multi_day": len(days) > 1, "n_other": counts["other"],
        # Un comunicat o singură dată (/RO/ și /EN/ sunt același), în ordinea zilelor.
        "memos": list({romania.press_key(r["memo"]): r["memo"] for r in sorted(rows, key=lambda r: r["date"]) if r["memo"]}.values()),
        # Fără comunicat al Comisiei, ediția nu se numește „pachet lunar”: poate fi o zi cu una-două decizii.
        "title": "Pachetul lunar al Comisiei pentru România" if any(r["memo"] for r in rows) else "Deciziile Comisiei pentru România",
        "all_cases": all_cases, "untranslated_shown": any(not r["acts"] and not r["title_ro"] for r in shown),  # un rând al planșei cu titlul din registru
        "translated_shown": any(not r["acts"] and r["title_ro"] for r in shown),  # unul cu titlul nostru românesc
    }


def _days_ro(days: list[date]) -> str:
    """„19 noiembrie 2026”; „29–30 ianuarie 2026” (aceeași lună: pachetele nu trec dintr-o lună în alta)."""
    if len(days) == 1:
        return date_ro(days[0])
    return f"{days[0].day}–{date_ro(days[-1])}"


# Tipurile din bilanțul anului, unul lângă altul: denumirile registrului (ca filtrul de pe /proceduri/), ca aplicarea
# greșită a directivelor să nu pară cuprinsă în cea a celorlalte acte.
YEAR_KIND_RO = {
    CaseKind.non_communication: "Necomunicarea măsurilor de transpunere a directivelor",
    CaseKind.non_conformity: "Neconformitatea transpunerii directivelor",
    CaseKind.bad_application: "Aplicarea greșită a directivelor",
    CaseKind.other_law: "Aplicarea greșită a regulamentelor, tratatelor și deciziilor",
}


def month_state(year: int, month: int, register: date, edition: date) -> dict:
    """Starea unei luni din bilanțul anului (D-030): `state` după ziua registrului (`done`: valoare întreagă; `partial`:
    luna preluării, inclusiv în ultima ei zi; `empty`: fără date), iar `label`, care spune și dacă luna s-a încheiat,
    după ziua ediției. Registrul poate rămâne în urmă (23 decembrie, într-o ediție din 1 ianuarie)."""
    at, last, today = (year, month), (register.year, register.month), (edition.year, edition.month)
    if at < last:
        return {"state": "done", "ended": True, "label": ""}
    when = "lună încheiată" if at < today else "lună în curs" if at == today else "lună viitoare"
    partial = at == last
    return {"state": "partial" if partial else "empty", "ended": at < today,
            "label": f"{when}, {'valoare parțială' if partial else 'fără date'}"}


def year_context(rows: list[dict], reports: list[DirectiveReport], regulations: list[RegulationReport], year: int,
                 retrieved: date, state: StateRecord | None = None, edition: date | None = None) -> dict:
    """Bilanțul unui an (D-016 B): procedurile inițiate (prima decizie a cauzei în an) și clasate în an, directivele
    urmărite cu termenul principal în an și deciziile pe lună. Provizoriu cât timp registrul nu acoperă tot anul.
    `retrieved`: ziua registrului, din care vin deciziile; `edition`: ziua ediției (EUR-Lex), când diferă. Registrul
    spune ce valori sunt întregi, ediția spune dacă luna s-a încheiat (D-030, month_state).
    Cu `state`, în toate cauzele României din registru (`rows` trebuie să vină tot cu el, din ro_decisions); altfel,
    numai în cele legate de actele urmărite."""
    first: dict[str, tuple] = {}
    cases = [c for g in [*reports, *regulations] for s in g.statuses if s.country == "RO" for c in s.cases]
    for c in [*cases, *(x.case for x in (state.cases if state else []))]:
        if c.decisions:  # prima decizie peste toate copiile cauzei (pe acte diferite, istoricul poate diferi)
            day = min(d.date for d in c.decisions)
            if day <= retrieved and (c.number not in first or day < first[c.number][0]):
                first[c.number] = (day, c.kind)
    opened = {n: k for n, (d, k) in first.items() if d.year == year}
    in_year = [r for r in rows if r["date"].year == year]
    closed = {r["case"] for r in in_year if r["group"] == Stage.case_closed}
    deadlines = sum(1 for r in reports if r.directive.main_deadline and r.directive.main_deadline.year == year)
    kinds = Counter(opened.values())
    per_month = Counter(r["date"].month for r in in_year)
    final = retrieved > date(year, 12, 31)
    top = max(per_month.values(), default=0)
    months = []
    for m in range(1, 13):
        months.append({"m": m, "abbr": MONTHS_ABBR_RO[m - 1], "name": MONTHS_RO[m - 1], "k": per_month[m],
                       **month_state(year, m, retrieved, max(edition or retrieved, retrieved)),
                       "pct": round(100 * per_month[m] / top, 2) if top else 0})
    until, first_day = min(retrieved, date(year, 12, 31)), date(year, 1, 1)
    return {
        "w": 1080, "h": 1080, "retrieved": retrieved, "year": year, "final": final, "until": until,
        "period": date_ro(until) if until == first_day else f"1 ianuarie – {date_ro(until)}",
        "opened": len(opened), "closed": len(closed), "deadlines": deadlines, "top": top, "months": months,
        "kinds": [(YEAR_KIND_RO[k], kinds[k]) for k in CaseKind if kinds[k]], "n_decisions": len(in_year),
        "packages": len(group_packages(in_year)), "all_cases": state is not None,
    }


def package_keys(packages: list[list[dict]], known: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    """Cheia (adresa) fiecărui pachet: cheia deja publicată a unei zile a lui, dacă are una (cea mai veche), altfel
    prima lui zi. Așa, o decizie mai veche apărută mai târziu în registru nu mută o ediție distribuită. Întoarce și
    cheile publicate care nu mai au ediție (două ediții unite)."""
    owner = {day: key for key, days in known.items() for day in days}
    days = [sorted({r["date"].isoformat() for r in p}) for p in packages]
    every = {d for ds in days for d in ds}
    keys: list[str | None] = [None] * len(packages)
    # 1. Un pachet care are ca zi o cheie publicată o păstrează (o zi e într-un singur pachet, deci nicio cheie de aici
    #    nu e a altui pachet).
    for i, ds in enumerate(days):
        own = [d for d in ds if d in known]
        if own:
            keys[i] = own[0]
    # 2. Altfel, cheia publicată a uneia dintre zilele lui (ziua-cheie a dispărut din registru), dacă nu e luată și nu
    #    e ziua altui pachet; altfel prima lui zi.
    used = {k for k in keys if k}
    for i, ds in enumerate(days):
        if keys[i] is None:
            free = sorted({owner[d] for d in ds if d in owner} - used - (every - set(ds)))
            keys[i] = free[0] if free else ds[0]
            used.add(keys[i])
    if len(set(keys)) != len(keys):
        raise ValueError(f"două ediții ale pachetului lunar cu aceeași adresă: {keys}")
    return keys, sorted(set(known) - set(keys))


def package_all_decisions(state: StateRecord, since: date, until: date) -> list[dict]:
    """Toate deciziile privind România din `since` până în `until`, în toate cauzele (nu numai cele ale actelor
    urmărite), o dată fiecare cauză, zi și tip de decizie (regula din ro_decisions), în ordinea casetelor planșei.
    Subiectul este pagina noastră a actului, când procedura are una, altfel titlul românesc verificat (`title_ro`), altfel titlul din registru, netradus."""
    out = []
    for x in state.cases:
        c = x.case
        seen: dict[tuple, dict] = {}
        for d, key in zip(c.decisions, decision_keys(c.decisions), strict=True):
            if not since <= d.date <= until:
                continue
            memo = str(d.memo_url) if d.memo_url else ""
            if key in seen and (seen[key]["typed"] or not d.type_en):
                seen[key]["memo"] = seen[key]["memo"] or memo  # comunicatul, oricare copie îl are
                continue
            memo = memo or (seen[key]["memo"] if key in seen else "")
            group = _decision_group(d)
            seen[key] = {"date": d.date, "case": c.number, "case_url": PUBLIC_CASE.format(number=c.number), "group": group,
                         "label": d.label_ro, "short": _short_label(d.label_ro, group), "typed": bool(d.type_en),
                         "pages": x.pages, "title": c.title, "title_ro": x.title_ro, "memo": memo,
                         "extra": "additional" in d.type_en.lower() if d.type_en else "suplimentar" in d.label_ro.lower()}
        out += seen.values()
    return sorted(out, key=_package_order)


def write_dated_infographics(env: Environment, reports: list[DirectiveReport], regulations: list[RegulationReport],
                             retrieved: date, keys_file: Path | None = None, state: StateRecord | None = None,
                             edition: date | None = None) -> list[dict]:
    """Edițiile pachetului și bilanțurile anuale, cu paginile lor de arhivă; întoarce fișele celor mai noi două,
    pentru galerie. `keys_file` (data/processed/infografice/pachete.json, starea rulării zilnice): cheile publicate, cu zilele
    lor, ca adresele edițiilor să rămână aceleași de la o rulare la alta. `retrieved`: ziua registrului, din care vin deciziile;
    `edition`: ziua datelor din EUR-Lex (termenele din bilanțul anului), când diferă."""
    edition = edition or retrieved
    out = SITE / "infografice"
    since = date(YEARS_FROM, 1, 1)
    rows = ro_decisions(reports, regulations, since, retrieved, state)  # toate cauzele, când avem înregistrarea statului
    registers = _register_sources(edition, retrieved)
    fisa, og, gallery = env.get_template("infografic-fisa.html"), env.get_template("infografic-og.html"), []
    packages = group_packages([r for r in rows if r["date"] >= PACKAGE_FROM])
    known = json.loads(keys_file.read_text()) if keys_file and keys_file.is_file() else {}
    keys, lost = package_keys(packages, known)
    if lost:  # o singură dată: cheile pierdute nu se mai scriu în fișier
        print(f"avertisment: edițiile pachetului lunar {', '.join(lost)} nu mai există (adresele lor dau 404)")
    env.globals["package_editions"] = []
    editions = [package_context(p, retrieved, key, state is not None) for p, key in zip(packages, keys)]
    for ed in editions:
        ed["all_sources"] = list(state.sources) if state else []
    env.globals["package_editions"] = editions  # „Ultimul pachet” de pe /presa/ trimite la fișa ediției lui
    if keys_file:
        keys_file.parent.mkdir(parents=True, exist_ok=True)
        keys_file.write_text(json.dumps({ed["key"]: [d.isoformat() for d in ed["days"]] for ed in editions},
                                        indent=1, sort_keys=True) + "\n")
    for i, ed in enumerate(reversed(editions)):
        s = package_sheet(ed, registers)
        page = out / "pachet" / ed["key"]
        page.mkdir(parents=True)
        (page / "plansa.html").write_text(env.get_template("infografic-pachet.html").render(
            root="../../../", page_path=f"infografice/pachet/{ed['key']}/", **ed))
        (page / "og.html").write_text(og.render(root="../../../", page_path=f"infografice/pachet/{ed['key']}/",
                                                **og_package(ed)))
        (page / "index.html").write_text(external_links_in_new_tab(fisa.render(root="../../../", s=s, retrieved=retrieved)))
        ed["sheet"] = s
        if i == 0:
            gallery.append(s)
    years = []
    for year in range(YEARS_FROM, retrieved.year + 1):
        y = year_context(rows, reports, regulations, year, retrieved, state, edition)
        y["packages"] = sum(ed["days"][0].year == year for ed in editions)  # edițiile publicate din anul acela
        y["all_sources"] = list(state.sources) if state else []
        if year == retrieved.year and not y["n_decisions"] and year > YEARS_FROM:
            continue  # anul nou are pagina de la prima lui decizie
        s = year_sheet(y, registers)
        page = out / "anul" / str(year)
        page.mkdir(parents=True)
        (page / "plansa.html").write_text(env.get_template("infografic-an.html").render(
            root="../../../", page_path=f"infografice/anul/{year}/", **{**y, "retrieved": edition}))
        (page / "og.html").write_text(og.render(root="../../../", page_path=f"infografice/anul/{year}/",
                                                **og_year({**y, "retrieved": edition})))
        (page / "index.html").write_text(external_links_in_new_tab(fisa.render(root="../../../", s=s, retrieved=edition)))
        y["sheet"] = s
        years.append(y)
    if years:
        gallery.append(years[-1]["sheet"])  # până la prima decizie a anului nou, anul încheiat
    archive = env.get_template("infografice-arhiva.html")
    for folder in ("pachet", "anul"):  # și fără nicio ediție
        (out / folder).mkdir(parents=True, exist_ok=True)
    (out / "pachet" / "index.html").write_text(archive.render(
        root="../../", retrieved=retrieved, kind="pachet", all_cases=state is not None, items=list(reversed(editions))))
    (out / "anul" / "index.html").write_text(archive.render(
        root="../../", retrieved=edition, kind="an", all_cases=state is not None, items=list(reversed(years))))
    return gallery


# D-017 (5): previzualizarea 1200×630 a fiecărei ediții (og.html, og.png lângă planșă), cu etichetele scurte ale
# casetelor, ca să încapă patru pe un rând la corp mare.
OG_W, OG_H = 1200, 630
OG_BOX_LABEL = {Stage.formal_notice: "Punere în întârziere", Stage.reasoned_opinion: "Aviz motivat",
                Stage.referred: "Sesizarea Curții", Stage.case_closed: "Clasarea cauzei"}


def og_package(ed: dict) -> dict:
    counts = {st: k for st, _, k in ed["boxes"]}
    return {**ed, "w": OG_W, "h": OG_H, "og_kind": "pachet",
            "og_title": "Pachetul Comisiei pentru România" if ed["memos"] else "Deciziile Comisiei pentru România",
            "og_boxes": [(st, OG_BOX_LABEL[st], counts.get(st, 0)) for st in PACKAGE_BOXES],
            "n_fines": counts.get(Stage.fines, 0)}


def months_text(months: list[dict]) -> str:
    """Barele lunare ca text, pentru cititoarele de ecran: planșa, previzualizarea și og:image:alt."""
    return "; ".join(m["name"] + (f" {m['k']}" if m["state"] != "empty" else "") + (f" ({m['label']})" if m["label"] else "")
                     for m in months)


def og_year(y: dict) -> dict:
    return {**y, "w": OG_W, "h": OG_H, "og_kind": "an", "og_title": f"Anul {y['year']} într-o imagine"}


def _og(sheet: dict, alt: str) -> dict:
    """Imaginea og:image a fișei: og.png de lângă planșă."""
    return {**sheet, "og": {"png": sheet["board"].rsplit("/", 1)[0] + "/og.png", "w": OG_W, "h": OG_H, "alt": alt}}


def package_sheet(ed: dict, registers: list[dict]) -> dict:
    n = ed["n"]
    claim = (f"{'Între' if ed['multi_day'] else 'La'} {ed['when'] if not ed['multi_day'] else ed['when'].replace('–', ' și ', 1)}, "
             f"Comisia Europeană a luat {cate(n, 'decizie', 'decizii')} privind România în "
             + ("procedurile de constatare a neîndeplinirii obligațiilor" if ed["all_cases"] else
                f"cauze legate de directivele și regulamentele urmărite de {SITE_NAME}")
             + f": {_si(ed['parts'])}.")
    # EUR-Lex pentru acte (numele și numerele lor), registrul Comisiei pentru decizii, ca în subsolul planșei.
    sources = [*registers, *({"label": "Comisia Europeană, comunicatul pachetului de proceduri", "url": m,
                                  "retrieved": ed["retrieved"]} for m in ed["memos"]), *ed.get("all_sources", [])]
    named = "Pachetul Comisiei" if ed["memos"] else "Deciziile Comisiei"
    sheet = _sheet(
        f"pachet/{ed['key']}", f"{named} din {ed['when']}",
        ("Deciziile Comisiei Europene privind România dintr-un pachet lunar de proceduri" if ed["memos"] else
         "Deciziile Comisiei Europene privind România dintr-o zi sau o săptămână fără comunicat de pachet")
        + (", în toate cauzele din registru." if ed["all_cases"] else ", pe directivele și regulamentele urmărite."),
        claim, "registrul Comisiei Europene și EUR-Lex", sources, f"infografice/pachet/{ed['key']}/plansa.html", ed["w"], ed["h"],
        ("Toate cauzele împotriva României din registrul Comisiei, și cele care nu sunt legate de un act urmărit. "
         if ed["all_cases"] else "Cauzele împotriva României legate de cel puțin o directivă sau un regulament urmărit. ")
        + "Fiecare decizie se numără o singură dată, inclusiv când cauza privește mai multe acte. Deciziile din aceeași lună aflate la cel mult o "
        "săptămână de prima formează o ediție; o zi care aduce un comunicat nou al Comisiei începe o ediție nouă. "
        + ("" if ed["all_cases"] else "Lista actelor urmărite este cea de azi: un act care iese din ea (o directivă "
           "urmărită numai printr-o procedură deschisă, la închiderea ei) iese și de aici. ")
        + ("Pachetul are decizii din mai multe zile, grupate după datele din registru. " if ed["multi_day"] else ""),
        {"value": cate(n, "decizie", "decizii"),
         "line": f"{'în pachetul' if ed['memos'] else 'ale'} Comisiei din {ed['when']}",
         "source": "Registrul Comisiei"},
        kind="pachet", ed=ed, table=package_table(ed))
    alt = (f"Infografic: {named} pentru România, {ed['when']}: " + (_si(ed["parts"]) if n else "nicio decizie")
           + ("" if ed["all_cases"] else ", privind actele urmărite") + ".")
    return _og(sheet, alt)


def year_sheet(y: dict, registers: list[dict]) -> dict:
    year = y["year"]
    until = "" if y["final"] else f", până la {date_ro(y['until'])}"
    months = months_text(y["months"])
    claim = (f"În {year}{until}, Comisia Europeană a inițiat {cate(y['opened'], 'procedură', 'proceduri')}"
             f"{' împotriva României' if y['all_cases'] else ''} și a clasat {y['closed']}"
             + ("" if y["all_cases"] else f" în cauzele împotriva României legate de actele urmărite de {SITE_NAME}")
             + f". Dintre directivele urmărite{f' de {SITE_NAME}' if y['all_cases'] else ''}, {y['deadlines']} {'are' if y['deadlines'] == 1 else 'au'} termenul principal în {year}.")
    sheet = _sheet(
        f"anul/{year}", f"Anul {year} într-o imagine",
        f"{'Toate procedurile Comisiei împotriva României' if y['all_cases'] else 'Procedurile Comisiei împotriva României legate de actele urmărite'}, "
        f"inițiate și clasate în {year}, termenele directivelor urmărite și deciziile pe lună.",
        claim, "registrul Comisiei Europene și EUR-Lex", [*registers, *y.get("all_sources", [])], f"infografice/anul/{year}/plansa.html", y["w"], y["h"],
        ("Toate cauzele împotriva României din registrul Comisiei, și cele care nu sunt legate de un act urmărit. "
         if y["all_cases"] else "Cauzele împotriva României legate de directivele și regulamentele urmărite azi. ")
        + "O procedură inițiată are prima "
        "decizie a Comisiei în an; una clasată are decizia de clasare în an, oricând ar fi început. Termenele sunt "
        "termenele principale de transpunere ale directivelor urmărite."
        + ("" if y["all_cases"] else " O directivă urmărită numai printr-o procedură deschisă iese din listă la "
           "închiderea ei, deci clasarea ei nu se numără aici.")
        + ("" if y["final"] else f" Bilanț provizoriu. Datele din registrul Comisiei nu acoperă încă tot anul {year}."),
        {"value": f"{y['opened']} · {y['closed']}", "line": f"proceduri inițiate și clasate în {year}",
         "said": f"{cate(y['opened'], 'procedură inițiată', 'proceduri inițiate')} și {cate(y['closed'], 'procedură clasată', 'proceduri clasate')} în {year}.",
         "source": "Registrul Comisiei"},
        kind="an", y=y,
        png_alt=f"Anul {year} într-o imagine.{'' if y['final'] else ' Bilanț provizoriu.'} "
                f"Decizii ale Comisiei {'pentru România' if y['all_cases'] else 'în cauzele privind directivele și regulamentele urmărite'} "
                f"pe lună, {nr(y['n_decisions'])} în total: {months}.")
    alt = (f"Infografic: anul {year} într-o imagine{'' if y['final'] else ', bilanț provizoriu'}: "
           f"{cate(y['opened'], 'procedură inițiată', 'proceduri inițiate')}, {cate(y['closed'], 'procedură clasată', 'proceduri clasate')}, "
           f"{'împotriva României' if y['all_cases'] else 'privind actele urmărite'}, "
           f"{cate(y['deadlines'], 'directivă urmărită', 'directive urmărite')} cu termenul principal în {year}. Decizii ale Comisiei pe lună, {nr(y['n_decisions'])} în total: {months}."
           + (f" {dates_said(day, late)}" if (late := _register_day_of(registers, y["retrieved"])) < (day := max([y["retrieved"], *(s["retrieved"] for s in registers)])) else ""))
    return _og(sheet, alt)


# --- Fișele infograficelor (redesignul „Buletin civic”, etapa 4c) ----------------------------------------------
# O pagină HTML pentru fiecare imagine de distribuit, care se înțelege fără imagine: afirmația, valorile ca text,
# sfera, ziua și sursele, apoi PNG-ul publicat. Planșele (paginile de mărime fixă din care se face PNG-ul) rămân
# la adresele lor: pagina directivei le arată într-un cadru, iar adresele au fost deja distribuite. Fiecare cifră
# vine din contextul planșei ei: o fișă nu numără nimic nou.

def _sheet(slug: str, title: str, about: str, claim: str, cite: str, sources: list, board: str, w: int, h: int,
           scope: str, plate: dict, **kind) -> dict:
    """O fișă: `board` este calea planșei față de rădăcina site-ului; PNG-ul stă lângă ea, cu același nume."""
    # La aceeași adresă rămâne prima sursă: registrele ediției vin primele, iar glosarul are și el adresa
    # registrului, cu ziua în care a fost verificat glosarul.
    first: dict = {}
    for s in sources:
        first.setdefault(str(_get(s, "url")), s)
    sources = list(first.values())
    check_facts([_fact(title, claim, cite, sources, ("", ""))])
    address = site_address(f"infografice/{slug}/")
    return {
        "slug": slug, "title": title, "about": about, "claim": claim, "cite": cite, "sources": sources,
        "board": board, "png": board.removesuffix(".html") + ".png", "w": w, "h": h, "scope": scope, "plate": plate,
        # Înălțimea aleasă la randare (images.ROWS_JS), după ce se scriu amprentele: pagina spune numai lățimea.
        "fitted": kind.get("kind") in ("termene", "domenii", "pachet", "intervale", "ue27", "matrice"),
        "to_copy": "\n".join([f"{claim}{' ' + kind['copy_extra'] if kind.get('copy_extra') else ''}\nSursa: {cite}, date preluate la {retrieved_days(sources)} ({SITE_NAME}, {address}).",
                               *([_links(public)] if (public := _public(sources)) else [])]),
        **kind,
    }


def infographic_sheets(reports: list[DirectiveReport], overview: dict, timing: dict, procs: dict, sanc: dict) -> list[dict]:
    """Fișele din galerie, în ordinea ei: România pe scurt, stadiile, legile față de termen, durata procedurilor,
    sancțiunile Curții (când există o hotărâre) și cardul unei directive (exemplul galeriei)."""
    day, n = overview["retrieved"], overview["n"]
    registers = overview["sources"]  # EUR-Lex (Cellar), apoi registrul Comisiei
    said = day_said(day, _register_day_of(registers, day))
    both = "registrul Comisiei Europene și EUR-Lex"
    w0, w1 = overview["window"]
    tracked = _cele(n, "directivă urmărită", "directive urmărite")
    sheets = []

    ro_open = overview["ro_open"]
    sheets.append(_sheet(
        BOARD_SLUGS["scurt"], "România pe scurt",
        "Câte dintre directivele urmărite au cel puțin o procedură deschisă a Comisiei împotriva României.",
        f"La {said}, {ro_open} din {cate(n, 'directivă urmărită', 'directive urmărite')} "
        f"{'are' if ro_open == 1 else 'au'} cel puțin o procedură deschisă împotriva României.",
        both, registers, "infografice/scurt.html", 1080, 1080,
        f"Directivele cu termen de transpunere din {w0.year} până în {w1.year} și cele mai vechi pentru care Comisia "
        "are încă o procedură deschisă împotriva cel puțin unui stat.",
        {"value": f"{ro_open} din {n}", "line": "directive urmărite cu cel puțin o procedură deschisă împotriva României",
         "source": "Registrul Comisiei", "open": True},
        kind="scurt", n=n, ro_open=ro_open, zones=overview["zones"], band=overview["band"], open_stages=OPEN_STAGES,
        ro_state=overview["ro_state"], n_past=overview["n_past"], n_undated=overview["n_undated"],
        compared_inline=overview["compared_inline"]))

    at_stage = [f"„{label}” la {k}" for _, label, k in overview["band"] if k]
    sheets.append(_sheet(
        BOARD_SLUGS["stadii"], "Cele șapte stadii",
        "Ce înseamnă fiecare stadiu și la câte directive se află România.",
        f"La {said}, la {tracked}, stadiul României era: {_si(at_stage)}.",
        # Definițiile stadiilor vin din glosar, cu sursele lui (Comisia Europeană, glosarul EUR-Lex).
        both, [*registers, *(s for st, _, _ in overview["band"] for s in overview["g"][st].sources)],
        "infografice/stadii.html", 1080, 1440,
        f"Fiecare dintre {tracked}, cu un singur stadiu pentru România.",
        {"value": "Șapte stadii", "line": "de la termenul neîmplinit la sancționare",
         "source": "EUR-Lex și registrul Comisiei"},
        kind="stadii", n=n, stages=[(st, label, k, round(100 * k / n, 2) if n else 0, overview["g"][st].explain)
                               for st, label, k in overview["band"]]))

    by_key = {b["key"]: b for b in timing["buckets"]}
    total, ontime, none = timing["total"], len(by_key["ontime"]["rows"]), len(by_key["none"]["rows"])
    sheets.append(_sheet(
        BOARD_SLUGS["intarziere"], "Legile față de termen",
        "Când a fost publicat primul act românesc notificat pentru fiecare directivă, față de termenul ei.",
        f"La {date_ro(day)}, {cate(total, 'directivă urmărită avea', 'directive urmărite aveau')} termenul trecut, cu termen din "
        f"{timing['first_year']} încoace. La {ontime} dintre ele, primul act românesc notificat Comisiei "
        + ("cu dată de publicare în intervalul analizat" if timing["no_floor"] else "și publicat de la adoptarea directivei")
        + " a apărut până la termen"
        + (f"; pentru {cate(none, 'directivă', 'directive')}, EUR-Lex nu indică niciun act românesc notificat cu dată de "
           "publicare în " + ("acest interval" if timing["no_floor"] else "intervalul dintre adoptarea directivei și data ediției")
           if none else "") + "." + (f" {NO_FLOOR_RO}" if timing["no_floor"] else ""),
        "EUR-Lex (măsurile naționale notificate) și registrul Comisiei Europene", registers, "infografice/intarziere.html", 1080, 1440,
        f"Directivele urmărite printr-un termen din {timing['first_year']} încoace, al căror termen principal a trecut. "
        "Se ia primul act notificat, după data publicării. Intervalul de publicare începe la semnarea directivei sau, dacă "
        "data lipsește, la intrarea ei în vigoare și se încheie la data ediției. Sunt luate în calcul doar datele de "
        "publicare din EUR-Lex." + (f" {NO_FLOOR_RO}" if timing["no_floor"] else ""),
        {"value": "Termen și publicare", "line": "primul act notificat, față de termenul directivei",
         "source": "EUR-Lex · măsuri naționale"},
        kind="intarziere", buckets=[(b["label"], b["sub"], len(b["rows"])) for b in timing["buckets"]], total=total,
        example=timing["example"], show_squares=timing["show_squares"]))

    longest, recent = procs["longest"], procs["recent_closed"]
    # Numai din registru: ziua lui, care poate fi mai veche decât ediția.
    from_register = procs["retrieved"]
    until = "data ediției" if from_register == day else "data preluării registrului"
    n_cases, n_closed, n_open = len(procs["cases"]), procs["n_closed"], procs["n_open"]
    if n_closed > 1:
        cover = {"value": zile_nr(procs["median_closed"]), "line": f"mediana pentru {cate(n_closed, 'procedură închisă', 'proceduri închise')}",
                 "bars": procs["bins"]["rows"], "bars_line": f"Primele cinci tranșe de câte {zile(DURATION_STEP)}",
                 "text": f"Numărul procedurilor în primele cinci tranșe de câte {zile(DURATION_STEP)} este, în ordine, {_si([nr(b['n']) for b in procs['bins']['rows']])}."}
    elif n_closed:
        cover = {"value": zile_nr(procs["median_closed"]), "line": "durata observată a singurei proceduri închise"}
    else:
        cover = {"value": "Nicio procedură închisă", "line": f"până la {until}"}
    sheets.append(_sheet(
        BOARD_SLUGS["proceduri"], "Cât durează procedurile",
        "Duratele procedurilor închise și stadiile celor încă deschise, pentru directivele urmărite.",
        (f"La {date_ro(from_register)}, registrul Comisiei Europene arată {cate(n_cases, 'procedură', 'proceduri')} împotriva României "
         f"privind {tracked}, cu prima decizie din {procs['first_year']} până la {until}. "
         + (f"Sunt {cate(n_closed, 'procedură închisă', 'proceduri închise')}, cu o durată mediană de {zile_nr(procs['median_closed'])}, " if n_closed > 1
            else f"Este o procedură închisă, cu o durată de {zile_nr(procs['median_closed'])}, " if n_closed else "Nu este nicio procedură închisă. ")
         + (f"și {cate(n_open, 'procedură deschisă', 'proceduri deschise') if n_open else 'nicio procedură deschisă'} la {until}." if n_closed
            else f"La {until} {'este' if n_open == 1 else 'sunt'} {cate(n_open, 'procedură deschisă', 'proceduri deschise')}."))
        if n_cases else f"La {date_ro(from_register)}, registrul Comisiei Europene nu arată proceduri împotriva României pentru directivele urmărite.",
        "registrul Comisiei Europene", registers[1:], "infografice/proceduri.html", procs["w"], procs["h"],
        f"Procedurile de toate tipurile (necomunicare, neconformitate, aplicare greșită) pentru {tracked}. {procs['unit_note']}",
        {**cover, "source": "Registrul Comisiei", "day": from_register if from_register != day else None},
        kind="proceduri", p=procs, day=from_register, n_cases=n_cases, n_closed=n_closed, n_open=n_open, open_text=_si(procs["open_parts"]) if procs["open_parts"] else "",
        copy_extra=(f"Dintre cele deschise, {_si(procs['open_parts'])}." if n_open > 1 else
                    f"Procedura deschisă este {procs['open_parts'][0].removeprefix('1 ')}.") if procs["open_parts"] else "",
        recent_closed=recent, recent_url=PUBLIC_CASE.format(number=recent["number"]) if recent else None,
        longest=longest, longest_url=PUBLIC_CASE.format(number=longest["number"]) if longest else None))

    if sanc["sheets"]:
        # Aceleași surse ca în subsolul planșei (infographic_context): și hotărârile anterioare ale cauzei, și registrul.
        rulings = [s for sh in sanc["sheets"] for cr in [*(cr for _, cr in sh["earlier"]), sh["ruling"]] for s in cr.sources[:1]]
        pens = sanc["penalties"]
        # Toate penalitățile fișelor, și cele din proceduri închise între timp (planșa le păstrează și ea).
        all_pens = [{"rate": x, "per_ro": penalty_per(x), "from": x.from_date or sh["ruling"].date}
                    for sh in sanc["sheets"] for x in sh["penalties"]]
        lead_fig = ({"value": eur(sanc["lump_total"]), "line": lump_line(sanc)}
                    if sanc["lump_total"] or not all_pens else
                    {"value": eur(all_pens[0]["rate"].amount_eur), "line": f"penalitate {all_pens[0]['per_ro']}"})
        claim = (f"Pentru directivele urmărite, până la {said}, Curtea de Justiție a Uniunii Europene a obligat România "
                 f"să plătească Comisiei Europene {sanc['n_cases_ro']}: {sanc['lead']}.")
        sheets.append(_sheet(
            BOARD_SLUGS["sanctiuni"], "Sancțiunile Curții",
            # Descrierea din galerie și de la distribuire (D-022, F6): ambele sume, rata cu unitatea ei, totalul negăsit.
            sanctions_about(sanc),
            claim, "hotărârile Curții de Justiție a UE, pe EUR-Lex, și registrul Comisiei Europene",
            [*rulings, *registers[1:]], "sanctiuni/infografic.html", 1080, 1440,
            "Hotărârile Curții de Justiție în cauzele privind directivele urmărite. Sumele sunt cele din dispozitivul "
            "hotărârilor; nu calculăm sume pe care Curtea sau Comisia nu le-au stabilit.",
            {**lead_fig, "source": "Curtea de Justiție a UE"}, gallery_about=sanctions_short(sanc),
            kind="sanctiuni", lump_total=sanc["lump_total"], lump_line=lump_line(sanc), n_lumps=lump_counts(sanc)[0],
            lumps=[(x.amount_eur, sh["ruling"].date, sh["court_case"], str(sh["ruling"].sources[0].url),
                    sh["directive"].short_name_ro) for sh in sanc["sheets"] for x in sh["lumps"]],
            penalties=all_pens))

    report = next((r for r in reports if r.directive.celex == _example_card(reports)["celex"]))
    card = card_context(report)
    d, ro, peers = card["d"], card["ro"], card["peers"]
    with_open = sum(len(members) for st, _, members in card["groups"] if st in OPEN_STAGES)
    n_states = sum(len(members) for _, _, members in card["groups"])
    sheets.append(_sheet(
        "cardul-directivei", "Cardul unei directive",
        "Un exemplu: stadiul României și al celorlalte 26 de state pentru o directivă.",
        f"La {said}, stadiul României pentru {official_number(d)} ({d.short_name_ro}) era „{ro.stage_label_ro}”; "
        + (f"încă {cate(peers, 'stat era', 'state erau')} în aceeași situație." if peers > 0
           else "niciun alt stat nu era în această situație.")
        + f" {cate(with_open, 'stat', 'state')} din {n_states} {'avea' if with_open == 1 else 'aveau'} o procedură deschisă a Comisiei.",
        both, [*ro.sources, *registers], f"directiva/{d.celex}/infografic.html", 1200, 630,
        f"Cele 27 de state membre, pentru {official_number(d)}. Fiecare dintre {_cele(n, 'pagină de directivă', 'pagini de directivă')} "
        "are cardul ei, arătat pe pagina directivei.",
        {"value": d.short_name_ro, "line": f"România · {ro.stage_label_ro}", "source": f"{official_number(d)} · registrul Comisiei", "stage": ro.stage},
        kind="card", d=d, ro=ro, peers=peers, with_open=with_open, n_states=n_states, groups=card["groups"],
        open_cases=[(c.number, PUBLIC_CASE.format(number=c.number)) for c in ro.cases if c.active],
        eurlex=eurlex_text(d.celex)))
    return sheets


def _example_card(reports: list[DirectiveReport]) -> dict:
    """Directiva al cărei card îl arată pagina de index: CCD2 când este urmărită, altfel prima după termen."""
    report = next((r for r in reports if r.directive.celex == "32023L2225"), min(reports, key=lambda r: (r.directive.main_deadline or date.max, r.directive.celex)))
    return {"celex": report.directive.celex, "name": report.directive.short_name_ro}


CELLAR_URL = "https://publications.europa.eu/webapi/rdf/sparql"
REGISTER_URL = "https://ec.europa.eu/implementing-eu-law/search-infringement-decisions/"


def _register_sources(day: date, register: date | None = None) -> list[dict]:
    """EUR-Lex, apoi registrul Comisiei, fiecare cu ziua lui (`register`: când registrul este mai vechi)."""
    return [
        {"label": "EUR-Lex (Cellar): directive, termene, titluri, domenii, măsuri naționale notificate",
         "url": CELLAR_URL, "retrieved": day},
        {"label": "Comisia Europeană, registrul deciziilor privind încălcarea dreptului UE",
         "url": f"{REGISTER_URL}index.html?langCode=RO",
         "retrieved": register or day},
    ]


def _register_day_of(sources: list, day: date) -> date:
    """Ziua registrului Comisiei dintre sursele unei fișe; `day` când registrul nu este printre ele."""
    return min((_get(s, "retrieved") for s in sources if str(_get(s, "url")).startswith(REGISTER_URL)), default=day)


NEAR_POINTS = 6  # D-008: pragul, în puncte procentuale ale axei, sub care termenul și azi se despart pe verticală


def validity_band(signed: date | None, deadline: date, today: date) -> dict:
    """Unde stau adoptarea, termenul și ziua de azi pe banda de pe pagina directivei, în % din lățimea ei.
    Fără dată de adoptare, banda începe cu un an înainte de cea mai timpurie dintre termen și ziua de azi."""
    start = signed or min(deadline, today) - timedelta(days=365)
    span = max((max(deadline, today) - start).days, 1)
    x = lambda d: round(100 * (d - start).days / span, 2)  # noqa: E731
    # D-008: când termenul și ziua de azi sunt la cel mult NEAR_POINTS puncte procentuale pe axă, reperele se despart
    # pe verticală (termenul deasupra axei, azi dedesubt); în aceeași zi rămâne un singur reper. Comparația se face
    # înainte de rotunjire.
    delta = (deadline - today).days
    mode = "same" if delta == 0 else "near" if 100 * abs(delta) <= NEAR_POINTS * span else "apart"
    return {"signed": signed, "deadline": x(deadline), "today": x(today), "future": deadline > today, "mode": mode}


def _context(report: DirectiveReport, glossary: Glossary, areas: dict[str, str]) -> dict:
    ro = next(s for s in report.statuses if s.country == "RO")
    others = sorted((s for s in report.statuses if s.country != "RO"), key=lambda s: s.name_ro)
    counts = Counter(s.stage for s in report.statuses)
    return {
        "r": report,
        "d": report.directive,
        "ro": ro,
        "statuses": [ro, *others],
        "same_as_ro": counts[ro.stage] - 1,
        "stage_counts": [(st, STAGE_LABEL_RO[st], counts[st]) for st in WAFFLE_ORDER if counts[st]],
        "counts": counts,
        # O decizie a Comisiei în ultimele RECENT_DAYS zile: pătratul hărții păstrează un punct.
        "recent": {s.country: bool(s.stage_date and (report.retrieved - s.stage_date).days <= RECENT_DAYS) for s in report.statuses},
        "vband": validity_band(report.directive.signed, report.directive.main_deadline, report.retrieved) if report.directive.main_deadline else None,
        "calendar": calendar_rows(report, ro),
        "quick_dates": quick_dates(report, ro),
        # D-005: procedura care dă stadiul României (dovada din panoul de sub titlu) și procedurile ei închise
        # care nu îl dau, fiecare într-un sertar sub cronologie.
        "ro_lead": (lead := lead_case(ro.cases, report.directive.main_deadline)),
        "ro_lead_url": PUBLIC_CASE.format(number=lead.number) if lead else None,
        "closed_cases": [(c, PUBLIC_CASE.format(number=c.number), case_events(c)) for c in earlier_closed_cases(ro, report.directive.main_deadline)],
        # O intrare pentru fiecare ediție citată (după data ei, nu după adresă: MAE poate refolosi o adresă).
        "mae_reports": sorted({c.mae.edition: c.mae for c in ro.cases if c.mae}.values(), key=lambda m: m.edition, reverse=True),
        "ro_open_cases": sum(c.active for c in ro.cases),
        # Spune „câte una pentru fiecare termen” numai când titlurile procedurilor Comisiei o spun pentru fiecare
        # procedură deschisă.
        "ro_cases_per_deadline": all(c.non_communication and case_deadline(c) for c in ro.cases if c.active),
        # Fiecare cauză de la Curte din procedurile deschise ale României, în ordine, decisă sau nu.
        "ro_court": [(c, d) for c in ro.cases if c.active for d in c.decisions if d.court_case],
        # Procedurile deschise ale căror cauze de la Curte s-au încheiat toate: registrul le listează încă drept deschise.
        "ro_open_after_ruling": [
            c for c in ro.cases
            if c.active and (refs := [d for d in c.decisions if d.court_case]) and all(d.court_ruling for d in refs)
        ],
        # Cea mai recentă decizie a Curții în fiecare procedură deschisă a României: ce spune cardul despre Curte.
        "ro_rulings": [
            (c, max(ds, key=lambda d: d.court_ruling.date))
            for c in ro.cases if c.active and (ds := [d for d in c.decisions if d.court_ruling])
        ],
        "days": ro.days_from_deadline,
        "all_sources": _all_sources(report, glossary),
        "g": glossary.stages,
        "labels": STAGE_LABEL_RO,
        "terms": glossary.terms,
        "ladder": [{"stage": st, "label": STAGE_LABEL_RO[st]} for st in LADDER],
        "ro_headline": glossary.stages[ro.stage].headline.format(stat="România"),
        "area_names": [areas.get(a, a) for a in report.directive.areas],
        **delegated_context(report),
    }


def delegated_context(report: DirectiveReport) -> dict:
    """Regulamentele delegate ale Comisiei întemeiate pe directivă și procedurile lor, pe stat. O procedură
    care listează și directiva este deja printre procedurile directivei; pagina o spune."""
    acts = report.delegated
    on_directive = {c.number for s in report.statuses for c in s.cases}
    # {stat: [(procedura, [regulamentele delegate la care este încadrată])]}: câte un rând pe procedură în panou.
    by_case: dict[str, tuple] = {}
    for a in acts:
        for c in a.cases:
            by_case.setdefault(c.number, (c, []))[1].append(a)
    by_state: dict[str, list] = {}
    for c, under in by_case.values():
        by_state.setdefault(c.country, []).append((c, under))
    scans = [a.scanned for a in acts]
    return {
        "delegated": acts,
        "delegated_by_state": by_state,
        "delegated_on_directive": on_directive,
        "delegated_open": sum(any(c.active for c in a.cases) for a in acts),
        "delegated_any_case": any(a.cases for a in acts),
        # „Nicio procedură deschisă” se spune numai când, la verificarea săptămânală, registrul a fost întrebat
        # despre fiecare și niciunul nu avea o procedură de preluat (altfel, o procedură deschisă la verificarea
        # săptămânală și închisă de atunci ar rămâne ascunsă în spatele datei verificării săptămânale).
        "delegated_scanned": (min(scans), max(scans)) if scans and None not in scans and not any(a.cases for a in acts) else None,
    }


def act_number(a) -> str:
    """'(UE) 2024/1' de la 2015, '(UE) nr. 231/2013' înainte: din CELEX (titlul românesc din EUR-Lex al
    lui 32017R0669 spune 2016/669)."""
    year, num = a.celex[1:5], a.celex[6:].lstrip("0")
    return f"(UE) {year}/{num}" if int(year) >= 2015 else f"(UE) nr. {num}/{year}"


def _all_sources(report: DirectiveReport, glossary: Glossary) -> list:
    d = report.directive
    seen, out = set(), []
    for s in [
        *(d.summary.sources if d.summary else []),
        *d.sources,
        *(x for o in d.other_dates for x in o.sources),
        *(d.main_deadline_note.sources if d.main_deadline_note else []),
        *(x for st in report.statuses for x in st.sources),
        *(x for a in report.delegated for x in a.sources),
        *(x for e in [*glossary.stages.values(), *glossary.terms.values()] for x in e.sources),
    ]:
        if str(s.url) not in seen:
            seen.add(str(s.url))
            out.append(s)
    return out



# --- Regulamente (decizia proprietarului din 2026-11-15) -------------------------------------------

REG_KIND_SHORT = {"regulation": "", "delegated": "delegat", "implementing": "de punere în aplicare"}
REG_WHY_RO = {
    "open_case": "Comisia Europeană are o procedură deschisă pentru el împotriva cel puțin unui stat membru",
    # ales de verificarea săptămânală, dar în răspunsul de azi al registrului nu mai e deschisă nicio procedură
    "open_case_closed": "Comisia Europeană avea o procedură deschisă pentru el la verificarea săptămânală din {scanned}; între timp s-a închis",
    "measures": "statele membre au notificat măsuri naționale pentru el în EUR-Lex",
    "deadline": "EUR-Lex înregistrează pentru el un termen în perioada urmărită",
}


def amending_url(celex: str) -> str:
    return f"https://eur-lex.europa.eu/legal-content/RO/ALL/?uri=CELEX:{celex}"


def validate_regulation_links(report: RegulationReport) -> None:
    g = report.regulation
    urls = [str(x.url) for x in [*(g.summary.sources if g.summary else []), *g.sources,
                                 *(y for t in g.deadlines for y in t.sources), *(y for s in report.statuses for y in s.sources)]]
    urls += [amending_url(a) for t in g.deadlines for a in t.amended_by]  # legăturile "EUR-Lex trimite și la"
    for u in urls:
        if "eur-lex.europa.eu" in u and not EURLEX_URL.match(u):
            raise ValueError(f"legătură EUR-Lex cu format greșit: {u}")


def regulation_why(report: RegulationReport) -> list[str]:
    """De ce este urmărit, din datele de azi: "open_case" vine din verificarea săptămânală, iar procedurile
    lui sunt preluate zilnic, așa că pentru o procedură închisă de la verificarea săptămânală încoace se
    spune asta, nu „are o procedură deschisă”."""
    g = report.regulation
    n_open = sum(any(c.active for c in s.cases) for s in report.statuses)
    out = []
    for t in g.tracked:
        if t == "open_case" and report.cases_fetched and not n_open:
            out.append(REG_WHY_RO["open_case_closed"].format(scanned=date_ro(report.scanned) if report.scanned else "?"))
        else:
            out.append(REG_WHY_RO[t])
    return out


def deadline_refs(t) -> list[str]:
    """Trimiterile așa cum sunt afișate, fiecare cu mențiunea ei proprie când numai unele rânduri au una."""
    def one(ref: str, shown: str) -> str:
        return shown + (" (cel târziu)" if ref in t.latest_refs else "") + (" (cel mai devreme)" if ref in t.earliest_refs else "")
    return [*(one(a, texts.article_ro(a)) for a in t.articles), *(one(x, texts.recital_ro(x)) for x in t.recitals)]


def regulation_context(report: RegulationReport, areas: dict[str, str]) -> dict:
    g = report.regulation
    ro = next(s for s in report.statuses if s.country == "RO")
    others = sorted((s for s in report.statuses if s.country != "RO"), key=lambda s: s.name_ro)
    sources, seen = [], set()
    for x in [*(g.summary.sources if g.summary else []), *g.sources, *(y for t in g.deadlines for y in t.sources),
              *(y for s in report.statuses for y in s.sources)]:
        if str(x.url) not in seen:
            seen.add(str(x.url))
            sources.append(x)
    return {
        "r": report, "g": g, "ro": ro, "statuses": [ro, *others],
        "why": regulation_why(report),
        "refs": {t.date: deadline_refs(t) for t in g.deadlines},
        "n_noref": sum(not (t.articles or t.recitals) for t in g.deadlines),
        "n_noart": sum(not t.articles for t in g.deadlines),
        "area_names": [areas.get(a, a) for a in g.areas],
        # Tabelul pe state numai când există ceva pe stat: o procedură, deschisă sau închisă, ori măsuri.
        "any_status": any(s.cases or s.measures for s in report.statuses),
        "n_open": sum(any(c.active for c in s.cases) for s in report.statuses),
        "ro_open": any(c.active for c in ro.cases),
        # Procedura deschisă care dă stadiul României (un regulament nu are termen: niciodată una închisă).
        "ro_lead": (lead := lead_case(ro.cases, None)),
        "ro_lead_url": PUBLIC_CASE.format(number=lead.number) if lead else None,
        "ro_open_cases": sum(c.active for c in ro.cases),
        # Statele a căror procedură care ar da stadiul nu are nicio decizie în registru: stadiul ei nu are dovadă.
        "undecided": {s.country for s in report.statuses if (c := lead_case(s.cases, None)) and not c.decisions},
        "measures_url": nim_url(g.celex),
        "text_url": text_url(g.celex),
        "n_measures": sum(bool(s.measures) for s in report.statuses),
        "n_unquoted": sum(t.quote is None for t in g.deadlines),
        "has_text": texts.path(TEXTS_DIR, g.celex).exists(),
        "register_url": f"https://ec.europa.eu/implementing-eu-law/search-infringement-decisions/index.html?langCode=RO&version=v1&typeOfSearch=byCase&legalBasis={g.celex}",
        "labels": STAGE_LABEL_RO,
        "all_sources": sources,
        "amending_url": amending_url,
    }


def _listed(r: RegulationReport) -> bool:
    """Regulamentul are rând în una dintre cele trei liste ale paginii Regulamente (nu numai în nota „închise")."""
    return (any(c.active for s in r.statuses for c in s.cases)
            or "measures" in r.regulation.tracked or "deadline" in r.regulation.tracked)


def regulation_rows(regulations: list[RegulationReport], today: date) -> dict:
    direct = direct_acts(regulations)

    def row(r: RegulationReport) -> dict:
        g = r.regulation
        ro = next(s for s in r.statuses if s.country == "RO")
        future = [t.date for t in g.deadlines if t.date >= today]
        return {
            "celex": g.celex, "number": g.number, "kind": REG_KIND_SHORT[g.kind], "name": g.short_name_ro,
            "english": g.title_in_english, "ro": ro, "ro_open": any(c.active for c in ro.cases),
            # Procedura care ar da stadiul nu are nicio decizie în registru: stadiul ei nu are dovadă (ca pe fișă).
            "ro_undecided": bool((lead := lead_case(ro.cases, None)) and not lead.decisions),
            "n_open": sum(any(c.active for c in s.cases) for s in r.statuses),
            "n_measures": sum(bool(s.measures) for s in r.statuses),
            "n_deadlines": len(g.deadlines), "next": min(future) if future else None,
            "last": max((t.date for t in g.deadlines), default=None), "tracked": g.tracked,
            "direct": g.celex in direct,
            # Ce caută filtrul paginii: numele, numărul, CELEX și titlul oficial, fără diacritice (ca în pagina Directive).
            "search": _fold(" ".join([g.short_name_ro, g.number, g.celex, g.title_ro, REG_KIND_SHORT[g.kind]])),
        }
    rows = [row(r) for r in regulations]
    return {
        # din răspunsul de azi al registrului, nu din cel al verificării săptămânale
        "open_rows": sorted((x for x in rows if x["n_open"]), key=lambda x: (-x["ro_open"], -x["n_open"], x["number"])),
        "closed_rows": sorted((x for x in rows if "open_case" in x["tracked"] and not x["n_open"]), key=lambda x: x["number"]),
        "measure_rows": sorted((x for x in rows if "measures" in x["tracked"]), key=lambda x: -x["n_measures"]),
        "deadline_rows": sorted((x for x in rows if "deadline" in x["tracked"]), key=lambda x: (x["next"] or date.max, x["number"])),
        "total": len(rows),
        # Numitorul căutării: regulamentele din cele trei liste (unul numai în nota „închise între timp” nu este în ele).
        "listed": len({r.regulation.celex for r in regulations if _listed(r)}),
    }


CARD_DEADLINES = 6


def regulation_card_context(report: RegulationReport, areas: dict[str, str]) -> dict:
    """Cardul de distribuit: stadiul României și cele 27 grupate pe stadii când vreun stat are o procedură
    sau măsuri, ca pe cardul unei directive; altfel, termenele regulamentului, întâi cele următoare."""
    ctx = regulation_context(report, areas)
    # Măsuri apărute cât registrul nu a răspuns: stadiile ar fi din verificarea săptămânală, iar antetul cardului ar da
    # altă zi. Cardul rămâne cel cu termenele, care scrie ziua verificării.
    ctx["any_status"] = ctx["any_status"] and report.cases_fetched
    g, ro = report.regulation, ctx["ro"]
    by_stage: dict[Stage, list] = {}
    for s in sorted(report.statuses, key=lambda s: (s.country != "RO", PROTOCOL_ORDER.index(s.country))):
        by_stage.setdefault(s.stage, []).append(s)
    upcoming = [t for t in g.deadlines if t.date >= report.retrieved]
    shown = (upcoming or g.deadlines[-CARD_DEADLINES:])[:CARD_DEADLINES]
    peers = len(by_stage[ro.stage]) - 1
    act = regulation_number(g) + (f" · următorul termen {date_ro(upcoming[0].date)}" if upcoming else "")
    if ctx["any_status"]:
        height = card_title_budget(2, act, f"România: {ro.stage_label_ro}", card_peer_text(ro, peers))
    else:  # textul gros are aici 30px; nota, în cea mai lungă formă a ei
        height = card_title_budget(1, act, "Regulament: se aplică direct, fără transpunere.",
                                   "Nicio procedură deschisă a Comisiei la 30 septembrie 2026", 30, 35)
    title = g.short_name_ro  # tăiat, dacă e nevoie, la randare, după măsurare (pipeline/images.py, FIT_JS)
    return {
        **ctx, "w": 1200, "h": 630, "retrieved": report.act_day,
        "card_title": title, "title_px": card_title_px(title, height), "title_sizes": CARD_TITLE_SIZES,
        "page_path": f"regulament/{g.celex}/", "peers": peers,
        "groups": (groups := [(st, STAGE_LABEL_RO[st], by_stage[st]) for st in WAFFLE_ORDER if st in by_stage]),
        "dense": card_dense(groups), "next_deadline": upcoming[0].date if upcoming else None, "scanned": report.scanned,
        "shown_deadlines": shown, "more_deadlines": len(g.deadlines) - len(shown),
    }


def write_regulation_open_data(regulations: list[RegulationReport], out: Path) -> None:
    """site/date/regulamente/: câte un JSON și un CSV pe regulament (un rând pe stat), plus două CSV-uri cu
    toate regulamentele: statele (regulamente.csv) și termenele (regulamente-termene.csv)."""
    out.mkdir(parents=True, exist_ok=True)
    head = ["celex", "numar", "tip", "stat", "stadiu", "stadiu_ro", "tip_procedura", "data_deciziei", "cauze",
            "cauze_deschise", "masuri_notificate", "registru_verificat_la", "proceduri_inchise_preluate", "surse",
            "preluat_la"]

    def rows(r: RegulationReport):
        # Când a fost întrebat registrul: ziua preluării procedurilor, când sunt preluate, altfel cea a verificării săptămânale
        # (gol: niciodată).
        checked = r.checked_day
        g = r.regulation
        for s in r.statuses:
            yield [g.celex, g.number, open_data.field_code(g, "kind"), s.country, open_data.field_code(s, "stage"),
                   s.stage_label_ro, open_data.field_code(s, "stage_kind") or "", s.stage_date.isoformat() if s.stage_date else "",
                   " ".join(c.number for c in s.cases), " ".join(c.number for c in s.cases if c.active),
                   len(s.measures), checked.isoformat() if checked else "", open_data.yes_no(r.cases_fetched),
                   " ".join(str(x.url) for x in s.sources), min(r.act_day, r.measures_day).isoformat()]

    with (out.parent / "regulamente.csv").open("w", newline="") as all_states, \
         (out.parent / "regulamente-termene.csv").open("w", newline="") as all_deadlines:
        wa, wd = csv.writer(all_states), csv.writer(all_deadlines)
        wa.writerow(head)
        wd.writerow(["celex", "numar", "data", "cel_tarziu", "cel_mai_devreme", "articole", "considerente",
                     "cel_tarziu_doar_pentru", "cel_mai_devreme_doar_pentru", "trimite_la", "citat", "citat_din",
                     "surse", "preluat_la"])
        for r in regulations:
            g = r.regulation
            (out / f"{g.celex}.json").write_text(open_data.dumps(r))  # numele câmpurilor și codurile, românești (open_data.py)
            with (out / f"{g.celex}.csv").open("w", newline="") as f:
                w = csv.writer(f)
                w.writerow(head)
                w.writerows(rows(r))
            wa.writerows(rows(r))
            for t in g.deadlines:
                wd.writerow([g.celex, g.number, t.date.isoformat(), open_data.yes_no(t.at_latest),
                             open_data.yes_no(t.at_earliest), " ".join(t.articles),
                             " ".join(t.recitals), " ".join(t.latest_refs), " ".join(t.earliest_refs),
                             " ".join(t.amended_by), t.quote or "", t.quote_from or "",
                             " ".join(str(x.url) for x in t.sources), r.act_day.isoformat()])


def ro_paragraph(report: DirectiveReport | RegulationReport, kind: str, paragraphs: dict[str, dict]) -> dict | None:
    """Paragraful „Ce înseamnă pentru România” (content/romania.yaml), numai dacă a fost scris din datele de acum."""
    act = report.directive if kind == "directive" else report.regulation
    if act.celex not in paragraphs or act.summary is None:  # paragraful se sprijină pe rezumatul de pe pagină
        return None
    return romania.current(act.celex, kind, report.model_dump(mode="json"), paragraphs)


def personal_section(report: DirectiveReport | RegulationReport, kind: str, entries: dict[str, dict]) -> dict | None:
    """Secțiunea „Ce înseamnă pentru tine” (content/personal.yaml), numai lângă rezumatul din care a fost scrisă."""
    act = report.directive if kind == "directive" else report.regulation
    summary = act.summary.model_dump(mode="json") if act.summary else None
    return personal.current(act.celex, summary, entries)


def text_source_label(url: str, label: str, primary: bool) -> str:
    """Numele scurt al sursei unui text: sinteza sau textul actului (prima sursă); celelalte, cu numele din date."""
    if not primary:
        return label
    if "/LSU/" in str(url):
        return "Sinteza pe EUR-Lex"
    return "Textul în engleză pe EUR-Lex" if "în limba engleză" in label else "Textul pe EUR-Lex"


def text_note(summary: Summary | None, for_you: dict | None, ro: dict | None) -> dict | None:
    """Nota unică despre textele scrise automat de pe fișa unui act (D-018, D-021): care sunt, când au fost verificate,
    că nu le-a citit încă un om, și sursele lor EUR-Lex, fiecare o dată. Verificarea de către modele AI se spune o
    singură dată, ca prag („cel puțin două”); numărul exact al fiecărui text rămâne în content/ și îl explică
    Metodologia. None când pagina nu are niciun text automat (rezumatul verificat de un om își poartă singur data și sursa)."""
    you, country = "„Ce înseamnă pentru tine”", "„Ce înseamnă pentru România”"
    auto = summary if summary and summary.reviewed == "auto" else None
    every = ([("Rezumatul", auto.checked)] if auto else []) + ([(you, for_you["checked"])] if for_you else []) + (
        [(country, ro["checked"])] if ro else [])
    if not every:
        return None

    def day(d: date) -> Markup:
        # spații inseparabile: ziua, luna și anul nu se despart la capăt de rând (D-021)
        return Markup('<time datetime="{}">{}</time>').format(d.isoformat(), date_ro(d).replace(" ", "\xa0"))

    def bold(s: str) -> Markup:
        return Markup("<strong>{}</strong>").format(s)

    models = "cel puțin două modele AI independente"
    origin = "din datele fișei și, când a fost folosit, dintr-un pasaj al comunicatului Comisiei"
    if len(every) == 1:
        name, checked = every[0]
        name = bold(name if name == "Rezumatul" else f"Textul {name}")
        if ro:
            lines = [Markup("{} a fost scris automat {}. A fost verificat la {} de {}. Nu a fost citit încă de un om.")
                     .format(name, origin, day(checked), models)]
        else:
            lines = [Markup("{} a fost scris automat și verificat la {} de {}. Nu a fost citit încă de un om.")
                     .format(name, day(checked), models)]
    else:
        days = list(dict.fromkeys(d for _, d in every))  # în ordinea primului text verificat în acea zi
        opening = Markup("<strong>Texte scrise automat.</strong> Nu au fost citite încă de un om. Verificate de {}").format(models)
        provenance = Markup("{} · {}.").format(bold(country), origin)
        if len(days) == 1:
            lines = [opening + Markup(" la {}.").format(day(days[0]))] + ([provenance] if ro else [])
        else:
            lines = [opening + "."]
            for d in days:
                names = [n for n, checked in every if checked == d]
                joined = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} și {names[-1]}"
                line = Markup("{} · {}.").format(bold(joined), day(d))
                if names == [country]:
                    line += Markup(" {}.").format(origin[0].upper() + origin[1:])
                lines.append(line)
            if ro and [c for _, c in every].count(ro["checked"]) > 1:  # RO împarte rândul cu alt text
                lines.append(provenance)

    used: dict[str, tuple[str, set[str]]] = {}
    groups = ([("rezumat", [(str(s.url), s.label) for s in auto.sources])] if auto else []) + (
        [("pentru tine", [(s["url"], s["label"]) for s in for_you["sources"]])] if for_you else [])
    for owner, sources in groups:
        for i, (url, label) in enumerate(sources):
            used.setdefault(url, (text_source_label(url, label, i == 0), set()))[1].add(owner)
    return {"lines": lines, "sources": [
        (label if len(owners) == len(groups) else f"{label} · {min(owners)}", url) for url, (label, owners) in used.items()]}


def write_regulations(env: Environment, regulations: list[RegulationReport], areas: dict[str, str], retrieved: date,
                      glossary: Glossary) -> None:
    template = env.get_template("regulament.html")
    card = env.get_template("infografic-regulament.html")
    paragraphs, for_you = romania.load(), personal.load()
    for report in regulations:
        validate_regulation_links(report)
        # Când cele două surse au zile diferite (registrul nu a răspuns, sau Cellar nu a întors azi regulamentul), ziua
        # registrului este cea în care a fost întrebat despre acest regulament: poate fi a verificării săptămânale.
        apart = env.globals["late_register"] or report.act_day < report.retrieved
        page = SITE / "regulament" / report.regulation.celex
        page.mkdir(parents=True)
        (page / "index.html").write_text(external_links_in_new_tab(template.render(
            root="../../", romania=ro_paragraph(report, "regulation", paragraphs),
            personal=personal_section(report, "regulation", for_you), stage_notes=glossary.regulation_stages,
            ld=regulation_ld(report), eurlex_day=report.act_day,
            register_shown=report.checked_day if apart else None,
            **regulation_context(report, areas))))
        (page / "infografic.html").write_text(card.render(
            root="../../", **regulation_card_context(report, areas), **({"late_register": report.checked_day or env.globals["late_register"]} if apart else {})))
    write_regulation_open_data(regulations, SITE / "date" / "regulamente")
    (SITE / "regulamente").mkdir(parents=True, exist_ok=True)
    (SITE / "regulamente" / "index.html").write_text(external_links_in_new_tab(env.get_template("regulamente.html").render(
        root="../", retrieved=retrieved, window=window(retrieved), ld=regulations_ld(),
        **regulation_rows(regulations, retrieved))))
