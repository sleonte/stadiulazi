"""Încarcă conținutul scris de mână (content/*.yaml) în modele validate.

Sursele scrise de mână nu au o dată de preluare proprie; primesc data la care un om le-a verificat.
"""

from datetime import date
import re
import unicodedata
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .models import Acronym, CaseCard, CaseTitle, Glossary, LabelledDate, SeriesCheck, Source, Summary


def _sources(items: list[dict], checked: date) -> list[dict]:
    return [{**s, "retrieved": s.get("retrieved", checked)} for s in items or []]


def load_glossary(path: Path) -> Glossary:
    raw = yaml.safe_load(path.read_text())
    checked = raw["checked"]

    def with_dates(section: dict) -> dict:
        return {k: {**v, "sources": _sources(v.get("sources"), checked)} for k, v in section.items()}

    reg_checked = raw["regulation_checked"]
    reg = {k: {**v, "sources": _sources(v.get("sources"), reg_checked)} for k, v in raw["regulation_stages"].items()}
    return Glossary(stages=with_dates(raw["stages"]), terms=with_dates(raw["terms"]), regulation_stages=reg)


# Ce poate face o intrare din content/directives.yaml; una care nu face nimic dintre acestea este o greșeală.
ENTRY_KEYS = ("short_name_ro", "main_deadline_reason", "other_dates", "quotes", "cases_from")


def check_entry(entry: dict | None) -> None:
    """Rezumatele stau toate în content/summaries.yaml (cele citite de un om, cu `reviewed: om`), niciunul în
    content/directives.yaml; o intrare de acolo corectează sau completează ceva (ENTRY_KEYS)."""
    if entry is None:
        return
    if "summary" in entry:
        raise ValueError(f"{entry['celex']}: rezumatul stă în content/summaries.yaml (cu `reviewed: om` dacă l-a citit "
                         "un om), nu în content/directives.yaml")
    if "main_deadline_reason" in entry and "main_deadline" not in entry:
        raise ValueError(f"{entry['celex']}: main_deadline_reason fără main_deadline în content/directives.yaml")
    if not any(entry.get(k) for k in ENTRY_KEYS):
        raise ValueError(f"{entry['celex']}: o intrare din content/directives.yaml nu corectează nimic "
                         f"(niciuna dintre {', '.join(ENTRY_KEYS)})")


def _joins(ch: str) -> bool:
    """Un caracter lipit de acronim îl continuă: literă, cifră, semn combinant, orice cratimă, un caracter
    invizibil de formatare (cratima moale, U+200D) sau „_”."""
    return ch == "_" or unicodedata.category(ch)[0] in "LNM" or unicodedata.category(ch) in ("Pd", "Cf")


def _whole_word_in(word: str, text: str) -> bool:
    """`word` apare în `text` ca formă întreagă, după NFC: „(DAC7)” da; „DAC70”, „anti-SLAPP” pentru „SLAPP”
    sau „DAC7” urmat de un semn combinant, nu."""
    word, text = unicodedata.normalize("NFC", word), unicodedata.normalize("NFC", text)
    if not word:
        return False
    i = text.find(word)
    while i >= 0:  # și aparițiile care se suprapun: „A/A” în „anti-A/A/A”
        before, after = text[i - 1 : i], text[i + len(word) : i + len(word) + 1]
        if not (before and _joins(before)) and not (after and _joins(after)):
            return True
        i = text.find(word, i + 1)
    return False


def load_acronyms(path: Path) -> dict[str, Acronym]:
    """content/acronyms.yaml: acronimele verificate, după CELEX; o directivă apare o singură dată."""
    out: dict[str, Acronym] = {}
    for a in yaml.safe_load(path.read_text()) or []:
        if a["celex"] in out:
            raise ValueError(f"{a['celex']}: apare de două ori în {path.name}")
        reviewers = a.get("reviewers") or []
        if not isinstance(reviewers, list) or not all(isinstance(r, str) and r.strip() for r in reviewers):
            raise ValueError(f"{a['celex']}: reviewers este o listă de nume, nu {reviewers!r}")
        reviewers = [r.strip() for r in reviewers]
        names = {unicodedata.normalize("NFC", r).casefold() for r in reviewers}  # „Astra” și „astra” sunt unul
        if len(names) < 2 or len(names) != len(reviewers):
            raise ValueError(f"{a['celex']}: un acronim din {path.name} intră numai cu acordul a cel puțin doi recenzenți diferiți")
        # acronimul apare în citat ca formă întreagă: „(DAC7)” da, „DAC70” sau „anti-SLAPP” pentru „SLAPP” nu
        if not _whole_word_in(a["acronym"], a["quote"]):
            raise ValueError(f"{a['celex']}: acronimul {a['acronym']!r} nu apare în citatul din sursă")
        out[a["celex"]] = Acronym(text=a["acronym"], checked=a["checked"], reviewers=reviewers, quote=a["quote"],
                                  sources=_sources(a.get("sources"), a["checked"]))
    return out


# Adresa unui comunicat al Comisiei în română: https://ec.europa.eu/commission/presscorner/detail/ro/inf_26_2491
PRESS_RO = re.compile(r"https://ec\.europa\.eu/commission/presscorner/detail/ro/[a-z]+_\d{2}_\d+", re.I)


def load_case_titles(path: Path) -> dict[str, CaseTitle]:
    """content/titluri_proceduri.yaml: titlurile românești verificate, după numărul procedurii."""
    out: dict[str, CaseTitle] = {}
    for t in yaml.safe_load(path.read_text()) or []:
        number = t["case"]
        if number in out:
            raise ValueError(f"{number}: apare de două ori în {path.name}")
        reviewers = [r.strip() for r in t.get("reviewers") or []]
        if len({r.casefold() for r in reviewers if r}) < 2:
            raise ValueError(f"{number}: un titlu din {path.name} intră numai cu acordul a cel puțin doi recenzenți diferiți")
        if not t["title"].strip() or not t["original"].strip():
            raise ValueError(f"{number}: un titlu din {path.name} este gol")
        if (t["basis"] == "comunicat") != bool((t.get("quote") or "").strip()):
            raise ValueError(f"{number}: un titlu după comunicat are citatul din el, iar o traducere nu are citat")
        if t["basis"] == "comunicat" and not PRESS_RO.fullmatch((t.get("sources") or [{}])[0].get("url", "")):
            raise ValueError(f"{number}: prima sursă a unui titlu după comunicat este comunicatul Comisiei în română")
        out[number] = CaseTitle(text=t["title"], basis=t["basis"], original=t["original"], quote=t.get("quote") or "",
                                checked=t["checked"], reviewers=reviewers, sources=_sources(t.get("sources"), t["checked"]))
    return out


def load_case_cards(path: Path) -> dict[str, CaseCard]:
    """content/carduri_proceduri.yaml: procedurile cu card de distribuit, după numărul procedurii (D-024)."""
    out: dict[str, CaseCard] = {}
    for c in yaml.safe_load(path.read_text()) or []:
        number = c["case"]
        if number in out:
            raise ValueError(f"{number}: apare de două ori în {path.name}")
        reviewers = [r.strip() for r in c.get("reviewers") or []]
        if len({r.casefold() for r in reviewers if r}) < 2:
            raise ValueError(f"{number}: un card din {path.name} intră numai cu acordul a cel puțin doi recenzenți diferiți")
        if not PRESS_RO.fullmatch((c.get("sources") or [{}])[0].get("url", "")):
            raise ValueError(f"{number}: prima sursă a unui card este comunicatul Comisiei în română")
        court = c.get("court")
        if court:
            court = {**court, "source": _sources([court["source"]], c["checked"])[0]}
        out[number] = CaseCard(title=c["title"].strip(), summary=c["summary"].strip(), quote=c["quote"].strip(), checked=c["checked"],
                               reviewers=reviewers, sources=_sources(c["sources"], c["checked"]), registry_lang=c.get("registry_lang"), court=court)
    return out


def load_series_check(path: Path) -> SeriesCheck:
    """content/serie_comisie.yaml: graficul anual al Comisiei, cu ziua în care a fost transcris (D-025)."""
    raw = yaml.safe_load(path.read_text())
    return SeriesCheck(source=_sources([raw["source"]], raw["checked"])[0], years=raw["years"], explained=raw.get("explained") or {})


def load_auto_summaries(path: Path) -> dict[str, Summary]:
    """content/summaries.yaml: rezumatele scrise și verificate afirmație cu afirmație de modele, după CELEX.
    O intrare cu `reviewed: om` a fost scrisă sau citită de un om față de sursă; `checked` este data acelei citiri.
    Fiecare are nevoie de sursa lui și de data la care recenzenții au căzut de acord asupra lui; o
    directivă apare o singură dată."""
    out: dict[str, Summary] = {}
    for s in yaml.safe_load(path.read_text()) or []:
        if s["celex"] in out:
            raise ValueError(f"{s['celex']}: apare de două ori în {path.name}")
        if not s.get("sources"):
            raise ValueError(f"{s['celex']}: un rezumat din {path.name} nu are sursă")
        if missing := [k for k in ("text", "checked", "basis") if k not in s]:
            raise ValueError(f"{s['celex']}: un rezumat din {path.name} nu are {', '.join(missing)}")
        if s.get("reviewed", "auto") not in ("auto", "om"):
            raise ValueError(f"{s['celex']}: reviewed este „om” sau lipsește, nu {s['reviewed']!r}")
        reviewed = "human" if s.get("reviewed") == "om" else "auto"
        reviewers = s.get("reviewers", [])
        if not isinstance(reviewers, list) or not all(isinstance(r, str) and r.strip() for r in reviewers):
            raise ValueError(f"{s['celex']}: reviewers este o listă de nume, nu {reviewers!r}")
        reviewers = [r.strip() for r in reviewers]
        if len(set(reviewers)) != len(reviewers):
            raise ValueError(f"{s['celex']}: un recenzent apare de două ori în {reviewers}")
        if reviewed == "human" and reviewers:
            raise ValueError(f"{s['celex']}: un rezumat citit de un om nu are recenzenți-model")
        if reviewed == "auto" and "reviewers" in s and len(reviewers) < 2:
            raise ValueError(f"{s['celex']}: un rezumat automat are cel puțin doi recenzenți, nu {len(reviewers)}")
        out[s["celex"]] = Summary(text=s["text"], checked=s["checked"], reviewed=reviewed, basis=s["basis"],
                                  reviewers=reviewers, sources=_sources(s["sources"], s["checked"]))
    return out


# Eticheta unei date de transpunere înregistrate pe care nimeni nu a explicat-o încă de mână. Nu
# afirmă decât ce înregistrează EUR-Lex: că data există.
UNEXPLAINED_DATE = "Altă dată de transpunere (EUR-Lex)"


def other_dates(entry: dict | None, recorded: list[date], main: date, record: dict) -> list[LabelledDate]:
    """Toate datele de transpunere înregistrate, în afară de cea principală, fiecare cu eticheta ei.

    O intrare din content/directives.yaml care etichetează date fără să corecteze termenul principal trebuie să le
    explice pe fiecare, cu o sursă. Celelalte primesc UNEXPLAINED_DATE, cu sursa în înregistrarea EUR-Lex care
    listează data.
    """
    strict = entry is not None and "other_dates" in entry and not entry.get("main_deadline_reason")
    out = []
    labels = (entry or {}).get("other_dates") or {}
    if strict and (gone := sorted(set(labels) - set(recorded))):
        raise ValueError(f"{entry['celex']}: content/directives.yaml etichetează date pe care EUR-Lex nu le mai înregistrează: "
                         f"{', '.join(map(str, gone))}")
    if strict and main in labels:  # de exemplu, Cellar nu mai are termenul de adoptare și ar rămâne data aplicării
        raise ValueError(f"{entry['celex']}: termenul principal {main} este etichetat în content/directives.yaml ca altă dată")
    for d in recorded:
        if d == main:
            continue
        if d in labels:
            item = labels[d]
            checked = entry.get("checked")
            if checked is None:
                raise ValueError(f"{entry['celex']}: datele etichetate din content/directives.yaml au nevoie de `checked`")
            out.append(LabelledDate(date=d, label_ro=item["label"], sources=_sources([item["source"]], checked)))
        elif strict:
            raise ValueError(f"{entry['celex']}: EUR-Lex înregistrează data {d}, dar content/directives.yaml nu o explică")
        else:
            out.append(LabelledDate(date=d, label_ro=UNEXPLAINED_DATE, sources=[record]))
    return out


def main_deadline_note(entry: dict | None) -> LabelledDate | None:
    """De ce un termen principal fixat de mână diferă de regula implicită, cu sursa lui (articolul)."""
    if not entry or "main_deadline" not in entry:
        return None
    missing = [k for k in ("main_deadline_reason", "main_deadline_source", "checked") if k not in entry]
    if missing:
        raise ValueError(f"{entry['celex']}: o corectură pentru main_deadline are nevoie de {', '.join(missing)} "
                         "în content/directives.yaml")
    return LabelledDate(
        date=entry["main_deadline"], label_ro=entry["main_deadline_reason"],
        sources=_sources([entry["main_deadline_source"]], entry["checked"]),
    )


# --- Pagina Sancțiuni: fapte consemnate și actualizate de mână, alături de cifrele Curții -------

class Payment(BaseModel):
    """O plată, sau o cerere de plată a Comisiei, privind o hotărâre; numai cu o sursă: un document oficial
    sau chiar răspunsul autorității care plătește, așa cum l-a publicat un ziar (C-549/18)."""

    case: str  # numărul cauzei de la Curte, C-549/18
    date: date
    amount_eur: int
    # Cine a plătit și ce, ca început de propoziție: „Ministerul Finanțelor a plătit suma forfetară” (urmează suma).
    what_ro: str = Field(min_length=1)
    # Natura sumei, numai când sursa o spune; o cerere de plată a Comisiei nu este o plată. Fără ea, nu se ghicește.
    kind: Literal["lump_sum", "penalty", "request"] | None = None
    basis_ro: str = ""  # pe ce se sprijină sursa: „potrivit extrasului de cont citat în răspunsul ministerului”
    published: date | None = None  # ziua publicării sursei (articolul), alta decât ziua verificării
    source: Source
    checked: date


Day = date  # numele câmpului `date` de mai jos acoperă tipul, iar adnotările se evaluează la nevoie


class RoadNote(BaseModel):
    """O notă pe un rând al cronologiei unei cauze, sau un reper propriu (`facts`): textul și, când îl are, punctul
    hotărârii care îl susține (`ruling` = numărul cauzei de la Curte, una dintre hotărârile fișei)."""

    model_config = ConfigDict(extra="forbid")
    date: Day | None = None  # numai la `facts` și `deadline`
    title: str | None = None
    meta: str = ""
    ruling: str | None = None
    points: str | None = None  # „punctul 16”, „dispozitivul, punctul 1”
    short_ro: str | None = None  # eticheta pe planșă


def _note(value):
    """Nota scrisă ca un simplu șir este textul ei."""
    return {"meta": value} if isinstance(value, str) else value


class SanctionCase(BaseModel):
    court_case: str
    celex: str
    case: str  # numărul cauzei la Comisie
    lead_ro: str
    short_ro: str
    about: str
    name_ro: str = ""  # titlul tematic scurt al fișei, când numele scurt al directivei e prea lung (D-022)
    # Primul rând al cronologiei, când nu este data de transpunere: {date, title, meta, ruling, points}.
    deadline: RoadNote | None = None
    road: dict[date, RoadNote] = {}  # note pe rândurile datate (decizii ale Comisiei, hotărâri)
    facts: list[RoadNote] = []  # repere care nu sunt decizii: fiecare cu data și punctul hotărârii
    # Ziua introducerii acțiunii la Curte, după numărul cauzei, așa cum o scrie partea introductivă a hotărârii.
    filed: dict[str, date] = {}
    running: dict | None = None
    payments: list[Payment] = []
    payment_note: str
    # Ziua în care un om a căutat ultima oară o plată pentru această cauză; implicit, `checked` al fișierului
    # (îl pune Sanctions), niciodată ziua rulării.
    checked: date | None = None

    @field_validator("deadline", mode="before")
    @classmethod
    def _deadline(cls, v):
        return _note(v)

    @field_validator("road", mode="before")
    @classmethod
    def _road(cls, v):
        return {k: _note(x) for k, x in (v or {}).items()}


class SanctionParameters(BaseModel):
    checked: date
    penalty_rate_eur_per_day: int
    lump_sum_rate_eur_per_day: int
    n_factor_ro: str
    minimum_lump_sum_eur: int
    values_source: Source
    method_source: Source
    overview_source: Source
    note: str = ""


class Sanctions(BaseModel):
    checked: date
    register_source: Source
    parameters: SanctionParameters
    cases: list[SanctionCase]
    pending: dict[str, dict] = {}
    pending_note: str = ""

    @model_validator(mode="after")
    def _case_checked(self):
        for case in self.cases:
            if case.checked is None:
                case.checked = self.checked
        return self


def load_sanctions(path: Path) -> Sanctions:
    raw = yaml.safe_load(path.read_text())
    checked = raw["checked"]
    params = raw["parameters"]
    for key in ("values_source", "method_source", "overview_source"):
        params[key] = _sources([params[key]], params.get("checked", checked))[0]
    raw["register_source"] = _sources([raw.pop("register")], checked)[0]
    for c in raw["cases"]:
        for pay in c.get("payments") or []:
            if "source" not in pay:
                raise ValueError(f"{c['court_case']}: o plată din content/sanctiuni.yaml are nevoie de o sursă")
            pay["source"] = _sources([pay["source"]], pay["checked"])[0]
    return Sanctions(**raw)
