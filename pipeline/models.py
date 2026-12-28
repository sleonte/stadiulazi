"""Modelul datelor. Fiecare situație publicată și fiecare fapt publicat are cel puțin o sursă."""

import re
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator


class Source(BaseModel):
    label: str = Field(min_length=1)
    url: HttpUrl
    retrieved: date


Sources = Annotated[list[Source], Field(min_length=1)]


class Stage(StrEnum):
    """Stadiul pentru (directivă, stat). Ordinea este ordinea escaladării."""

    not_due = "not_due"
    due_no_action = "due_no_action"
    case_closed = "case_closed"
    formal_notice = "formal_notice"
    reasoned_opinion = "reasoned_opinion"
    referred = "referred"
    fines = "fines"


# Etichetele românești. Stadiile Comisiei folosesc termenii românești ai Comisiei înseși.
STAGE_LABEL_RO = {
    Stage.not_due: "Termen neîmplinit",
    Stage.due_no_action: "Fără procedură CE deschisă",
    Stage.case_closed: "Clasarea cauzei",
    Stage.formal_notice: "Punere în întârziere",
    Stage.reasoned_opinion: "Aviz motivat",
    Stage.referred: "Sesizarea Curții de Justiție",
    Stage.fines: "Procedură de sancționare (art. 260 alin. (2) TFUE)",
}


class CaseKind(StrEnum):
    """Tipul procedurii Comisiei. Fiecare tip contează pentru situație (decizia proprietarului din 2026-10-07):
    o directivă transpusă la timp poate face și după ani obiectul unei proceduri pentru transpunere greșită
    sau incompletă."""

    non_communication = "non_communication"
    non_conformity = "non_conformity"
    bad_application = "bad_application"
    other_law = "other_law"  # aplicarea greșită a regulamentelor, a tratatelor și a deciziilor


# Nume scurte românești, după tipurile de procedură ale registrului ("Neconformitatea transpunerii directivelor").
CASE_KIND_RO = {
    CaseKind.non_communication: "necomunicare",
    CaseKind.non_conformity: "transpunere neconformă",
    CaseKind.bad_application: "aplicare greșită",
    CaseKind.other_law: "aplicare greșită a dreptului UE",
}


class Measure(BaseModel):
    """O măsură națională pe care un stat membru a notificat-o pentru directivă (EUR-Lex NIM)."""

    country: str
    celex: str  # CELEX din sectorul 7, de ex. 72023L2225HUN_224445
    title: str
    act_type: str | None = None
    local_id: str | None = None
    notified: date | None = None
    # Unde a fost publicat actul, de ex. "Monitorul Oficial al României", nr. 743, 2022-07-25, "2 - 16".
    journal: str | None = None
    journal_number: str | None = None
    journal_date: date | None = None
    journal_pages: str | None = None


class Sanction(BaseModel):
    """O plată dispusă de Curte, extrasă dintr-un punct al dispozitivului (court.parse_sanctions).
    Punctul însuși rămâne lângă cifre; pagina îl citează și arată cifrele."""

    kind: Literal["lump_sum", "penalty"]
    amount_eur: int
    per: Literal["day"] | None = None  # o penalitate: pe zi
    unit_ro: str | None = None  # o penalitate pe unitate și pe zi: "depozit de deșeuri"
    from_date: date | None = None  # o penalitate: curge de la hotărâre
    until_ro: str | None = None  # o penalitate: "executarea completă a Hotărârii din ..."
    text_ro: str  # punctul, cuvânt cu cuvânt


class CourtRuling(BaseModel):
    """Decizia Curții de Justiție într-o cauză în care Curtea a fost sesizată, din Cellar (pipeline/court.py)."""

    celex: str  # 62022CJ0109
    kind: Literal["judgment", "order"]
    date: date
    ecli: str | None = None
    outcome_ro: str | None = None  # numai unde o formulă fixă din dispozitiv îl susține
    operative_ro: list[str] = []  # punctele numerotate ale dispozitivului, cuvânt cu cuvânt
    sanctions_ro: list[str] = []  # punctele care dispun o sumă forfetară sau o penalitate cu titlu cominatoriu
    sanctions: list[Sanction] = []  # aceleași puncte, cu cifrele extrase
    sources: Sources


class Decision(BaseModel):
    date: date
    stage: Stage  # stadiul în care această decizie duce procedura
    label_ro: str  # tipul deciziei, așa cum îl formulează Comisia în română
    # Tipul deciziei în răspunsul englezesc al registrului, cuvânt cu cuvânt: nu depinde de traducere și nici de
    # istoricul cauzei (stadiul se recalculează din el), deci identifică decizia în fluxul Atom. Gol în datele vechi.
    type_en: str = ""
    memo_url: HttpUrl | None = None
    court_case: str | None = None  # numărul cauzei la Curtea de Justiție pentru o sesizare, de ex. C-1018/26
    court_url: HttpUrl | None = None
    # None: nicio hotărâre sau ordonanță publicată în Cellar (încă), sau necăutată.
    court_ruling: CourtRuling | None = None
    # O retragere de la Curte sau o sesizare amânată: cea mai recentă sesizare dinaintea ei nu este pendinte.
    # Necesar pentru o sesizare în temeiul art. 260 alin. (2), a cărei retragere lasă stadiul la `fines`.
    withdraws_referral: bool = False


class MaeClaim(BaseModel):
    """Ce raportează Ministerul Afacerilor Externe al României despre una dintre procedurile României (pipeline/mae.py).
    Raportarea Guvernului însuși, citată și datată; nu stabilește niciodată stadiul."""

    edition: date  # data de referință a raportului
    row: int
    claim: str  # "Transpunere totală", "Transpunere parțială" sau "Netranspunere", cuvânt cu cuvânt
    note_ro: str = ""  # fraza de după ea, cuvânt cu cuvânt
    stage_ro: str  # formularea MAE pentru stadiu
    deadline: date | None = None
    decided_after: bool = False  # Comisia a decis în procedură după data raportului
    latest_edition: date  # cel mai nou raport MAE verificat; după `edition` când nu mai listează procedura
    sources: Sources
    auto: bool = False  # ediția citată e verificată automat, nu de un om (pipeline/mae.py, `verification`)
    absence_auto: bool = False  # „nu mai figurează” se sprijină pe cel puțin o ediție ulterioară verificată automat


class NationalAct(BaseModel):
    """Un act publicat în Monitorul Oficial care spune, în textul lui, că transpune directiva (pipeline/legislatie.py,
    Portalul legislativ al Ministerului Justiției). Fraza actului, citată; nu stabilește niciodată stadiul și nu
    spune că directiva este transpusă."""

    doc_id: str  # numărul documentului pe Portalul legislativ (legislatie.just.ro/Public/DetaliiDocument/<doc_id>)
    kind_ro: str  # tipul actului, cum îl dă portalul: "LEGE", "ORDONANȚĂ DE URGENȚĂ"
    number: str
    title: str  # titlul complet, cum îl dă portalul
    journal_number: str  # numărul Monitorului Oficial, Partea I: "845", "163 bis"
    journal_date: date
    quote: str  # fraza actului, cuvânt cu cuvânt (spațiile comasate; „[…]” unde e scurtată)
    inserted: bool = False  # fraza este a altui act: actul o introduce în textul aceluia sau o reproduce (legislatie.declarations)
    notified: bool = False  # o măsură notificată (Cellar) este în același număr al Monitorului Oficial (legislatie.same_journal)
    sources: Sources


class Case(BaseModel):
    number: str  # INFR(2026)0131
    country: str
    title: str
    active: bool
    kind: CaseKind
    kind_ro: str  # tipul românesc al procedurii din registru, de ex. "Neconformitatea transpunerii directivelor"
    lead_dg_ro: str | None = None  # departamentul Comisiei care conduce procedura, cum îl numește registrul
    decisions: list[Decision]
    filed_under: str | None = None  # CELEX-ul la care o încadrează registrul, când content/directives.yaml o mută
    mae: MaeClaim | None = None  # numai România: raportarea MAE din cel mai nou raport verificat care o listează

    @property
    def non_communication(self) -> bool:
        return self.kind == CaseKind.non_communication

    @property
    def stage(self) -> Stage:
        if not self.active:
            return Stage.case_closed
        return self.decisions[-1].stage if self.decisions else Stage.formal_notice


class Milestone(BaseModel):
    date: date
    label_ro: str
    sources: Sources


class Explainer(BaseModel):
    """Text în limbaj simplu, cu sursa lui și data la care a fost verificat (de un om, dacă un Summary nu
    spune că a fost scris și verificat de modele)."""

    text: str = Field(min_length=1)
    checked: date
    sources: Sources


# Prescurtări după care punctul nu încheie fraza când urmează un număr, o paranteză sau o siglă: „Legea nr. 45/2023”,
# „art. 5 alin. (2)”, „O.U.G. 57/2019”, „5 mil. EUR”. Urmate de un cuvânt cu majusculă („are 5 art. Comisia”), o încheie.
ABBREVIATION = re.compile(r"(?:\b(?:nr|art|alin|lit|pct|mil|mld|ex|cf|resp|aprox|max|min)|(?:\b[^\W\d_]\.)+[^\W\d_])$", re.IGNORECASE)
# Punct, semn de întrebare sau de exclamare, puncte de suspensie, eventual urmate de ghilimele sau paranteză.
SENTENCE_MARK = re.compile(r"[.!?…][\"”»)]*")
# Ce poate deschide fraza următoare înaintea primei litere: ghilimele, paranteză, linie de dialog.
OPENING = re.compile(r"\s+[„\"«(–—-]*\s*")


# Lungimea textelor scrise de modele (rezumatele, „Ce înseamnă pentru România”, „Ce înseamnă pentru tine”), în fraze, nu în
# cuvinte (decizia proprietarului din 2026-12-04): cel mult 5 fraze, mai puține când actul nu are atât de spus; nimic
# adăugat ca să umple. Verificat la scriere (summarize.shape_problem) și la afișare.
SENTENCES = (2, 5)


def sentences_ok(text: str) -> bool:
    return SENTENCES[0] <= sentence_count(text) <= SENTENCES[1]


ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def checked_date(value, where: str) -> date:
    """Data `checked` a unei intrări din content/personal.yaml sau content/romania.yaml: o dată YAML sau un șir
    AAAA-LL-ZZ, niciodată o dată cu oră."""
    if isinstance(value, datetime) or not isinstance(value, date | str) or (
            isinstance(value, str) and not ISO_DATE.fullmatch(value)):
        raise ValueError(f"{where}: checked nu este o dată: {value!r}")
    try:
        return value if isinstance(value, date) else date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{where}: checked nu este o dată: {value!r}") from None


def sentence_count(text: str) -> int:
    """Frazele unui text: un semn de sfârșit urmat de sfârșitul textului sau, după spațiu, de o frază nouă (literă
    mare, cifră sau un nume ca „eCall”). Literă mică după punct („S.A. depune”, „O.U.G. nr. 5”) nu începe frază."""
    text, n = text.strip(), 0
    for m in SENTENCE_MARK.finditer(text):
        rest = text[m.end():]
        if not rest:
            n += 1
            continue
        if not (o := OPENING.match(rest)) or o.end() == len(rest):
            continue
        word = re.match(r"\w+", rest[o.end():])
        if not word:
            continue
        w = word.group()
        starts = w[0].isupper() or w[0].isdigit() or any(c.isupper() for c in w[1:])
        if starts and text[m.start()] == "." and ABBREVIATION.search(text[:m.start()]):
            # după prescurtare: un număr o continuă („nr. 5”), o siglă la fel („mil. EUR”); „A”, „O” sau un cuvânt
            # obișnuit cu majusculă încep fraza următoare
            starts = w[0].isupper() and (len(w) == 1 or not w.isupper())
        n += starts
    return n


class Summary(Explainer):
    # "human": scris sau citit de un om față de sursă (`reviewed: om` în content/summaries.yaml). "auto": scris de un model
    # din sinteza oficială EUR-Lex sau din textul directivei și verificat afirmație cu afirmație de două
    # modele-recenzent independente, de acord între ele (content/summaries.yaml, decizia proprietarului
    # din 2026-11-01; de la 2026-12-01, recenzenții activi din pipeline/summarize.py, numiți în `reviewers`); pagina spune în care dintre
    # cele două feluri a fost scris rezumatul.
    reviewed: Literal["human", "auto"] = "auto"  # „human” numai când un om a citit rezumatul (content.load_auto_summaries)
    basis: Literal["sinteza", "text"] = "sinteza"  # din ce a fost scris
    # Modelele-recenzent care au aprobat un rezumat "auto" (summarize.py le scrie de la 2026-12-01). Lipsesc la cele
    # mai vechi, verificate de două modele. Pagina arată numai pragul de cel puțin două (D-021).
    reviewers: list[str] = []

    @field_validator("text")
    @classmethod
    def sentence_bounds(cls, v: str) -> str:
        if not sentences_ok(v):
            lo, hi = SENTENCES
            raise ValueError(f"textul are {lo}-{hi} fraze, acesta are {sentence_count(v)}")
        return v


class TranspositionDate(BaseModel):
    """Ce înregistrează EUR-Lex despre o dată de transpunere și fraza directivei care o stabilește."""

    date: date
    kinds: list[Literal["adoption", "application"]] = []  # adoptarea legilor naționale până la / aplicarea lor de la
    at_latest: bool = False  # pentru toată data: fiecare rând cu trimitere din nota EUR-Lex spune așa
    latest_refs: list[str] = []  # altfel, trimiterile al căror rând spune „cel târziu”
    articles: list[str] = []  # trimiterea EUR-Lex: "5.1" = art. 5 alin. (1)
    amended_by: list[str] = []  # un CELEX citat și el de nota EUR-Lex, de obicei actul de modificare
    quote: str | None = None  # cuvânt cu cuvânt din textul românesc; None dacă data nu e scrisă acolo
    quote_article: str | None = None  # de unde e citatul, când articolul citat trimite mai departe ("12.1")
    quote_ref_ro: str | None = None  # trimitere scrisă de mână, când content/directives.yaml corectează sursa citatului
    sources: Sources


class LabelledDate(BaseModel):
    date: date
    label_ro: str
    sources: Sources


class GlossaryStage(BaseModel):
    headline: str = Field(min_length=1)
    explain: str = Field(min_length=1)
    board: str = Field(min_length=1, max_length=100)  # explicația scurtă de pe planșa „Cele șapte stadii” (D-027)
    sources: Sources


class GlossaryTerm(BaseModel):
    title: str = Field(min_length=1)
    explain: str = Field(min_length=1)
    sources: Sources


class RegulationStage(BaseModel):
    explain: str = Field(min_length=1)
    sources: Sources


class Glossary(BaseModel):
    stages: dict[Stage, GlossaryStage]
    terms: dict[str, GlossaryTerm]
    # Pe pagina unui regulament: numai stadiile unei proceduri deschise (un regulament nu are transpunere).
    regulation_stages: dict[Stage, RegulationStage]

    @model_validator(mode="after")
    def every_stage_explained(self) -> "Glossary":
        missing = set(Stage) - set(self.stages)
        if missing:
            raise ValueError(f"glosarul nu are explicație pentru: {sorted(missing)}")
        open_stages = {Stage.formal_notice, Stage.reasoned_opinion, Stage.referred, Stage.fines}
        if set(self.regulation_stages) != open_stages:
            raise ValueError(f"glosarul pentru regulamente trebuie să aibă exact stadiile deschise: {sorted(open_stages)}")
        return self


class Acronym(BaseModel):
    """Acronimul unei directive (content/acronyms.yaml), în forma unei surse oficiale în limba română, cu citatul
    din ea și recenzenții care au căzut de acord asupra lui."""
    text: str = Field(min_length=2)
    checked: date
    reviewers: list[str] = Field(min_length=1)
    quote: str = Field(min_length=1)
    sources: Sources


class Directive(BaseModel):
    celex: str
    number: str  # 2023/2225
    title_ro: str
    short_name_ro: str
    eli: HttpUrl
    signed: date | None
    published_oj: date | None
    in_force: date | None
    # Ca la Regulation: sfârșitul valabilității (None: niciun sfârșit înregistrat) și marcajul „în vigoare” din Cellar.
    # Lipsesc din datele prelucrate înainte de 2026-12-07. Folosite numai de filtrul „Te privesc direct”.
    valid_until: date | None = None
    in_force_flag: bool | None = None
    title_in_english: bool = False  # nicio versiune românească în Cellar (directive abrogate înainte de 2007)
    short_name_derived: bool = False  # True: derivat din titlul oficial, nu scris de mână
    summary: Summary | None  # din content/summaries.yaml, citit de un om sau automat: `reviewed`
    acronym: Acronym | None = None  # content/acronyms.yaml; cele mai multe directive nu au
    areas: list[str] = []  # capitolele de prim nivel din Repertoriul EUR-Lex ("15")
    # Gol, cu main_deadline None, pentru o directivă pentru care Cellar nu înregistrează nicio dată de
    # transpunere (o codificare precum 2009/147, o reformare precum 2008/106): urmărită numai printr-o
    # procedură deschisă și arătată ca un regulament (decizia proprietarului din 2026-11-21). Una al cărei
    # termen de transpunere Cellar îl înregistrează numai ca "deadline" (2002/49) are aici, în schimb,
    # acea dată (run.deadline_field_transposition).
    transposition_dates: list[date] = []
    main_deadline: date | None
    other_dates: list[LabelledDate] = []  # celelalte date de transpunere înregistrate, explicate
    transposition_notes: list[TranspositionDate] = []  # câte una pe dată de transpunere: tip, articol, citat
    main_deadline_note: LabelledDate | None = None  # de ce un termen principal stabilit de mână, cu sursa lui
    # "deadline": un termen de adoptare a legilor naționale în perioada urmărită; "partial": termenul general
    # este înaintea perioadei, dar o dată ulterioară pentru o parte a directivei cade în ea (run.main);
    # "open_case": cu termenul trecut mai devreme, urmărită cât timp Comisia are o procedură deschisă, de
    # orice tip, pentru ea.
    tracked_reason: Literal["deadline", "partial", "open_case"] = "deadline"
    # True: Cellar nu are nicio dată de transpunere; termenul principal este un "deadline" din Cellar pe
    # care textul îl confirmă (run.deadline_field_transposition, decizia proprietarului din 2026-11-21).
    deadline_from_field: bool = False
    # Intrarea de transpunere din Cellar fără dată calendaristică (numai data fictivă 1001-01-01, 2019/997):
    # articolul pe care îl citează, cu acel alineat citat, fiindcă stabilește termenul în alt mod (art. 19
    # alin. (1): 24 de luni după un act ulterior). Arătat pe pagină; nu stabilește niciodată un termen sau un
    # stadiu.
    undated_reference: "UndatedReference | None" = None
    milestones: list[Milestone]
    sources: Sources

    @model_validator(mode="after")
    def deadline_or_none(self) -> "Directive":
        if self.transposition_dates and self.main_deadline is None:
            raise ValueError(f"{self.celex}: date de transpunere, dar niciun termen principal")
        if not self.transposition_dates and (self.main_deadline is not None or self.tracked_reason != "open_case"):
            raise ValueError(f"{self.celex}: nicio dată de transpunere în Cellar; directiva poate fi urmărită numai "
                             f"printr-o procedură deschisă, fără termen")
        return self


class UndatedReference(BaseModel):
    article: str  # trimiterea EUR-Lex: "19.1"
    quote: str | None  # alineatul citat, cuvânt cu cuvânt; None când textul nu poate fi citit acolo
    sources: Sources


class CountryStatus(BaseModel):
    country: str
    name_ro: str
    stage: Stage
    stage_label_ro: str
    stage_date: date | None  # data deciziei care a stabilit stadiul
    stage_kind: CaseKind | None = None  # tipul procedurii care stabilește stadiul; None fără una
    days_from_deadline: int | None  # negativ = zile rămase, pozitiv = zile trecute; None: niciun termen în Cellar
    measures: list[Measure]
    # Publicate în jurnalul național la data semnării directivei sau după ea (altfel, a intrării ei în
    # vigoare), niciodată numărate după data notificării. Actele fără dată în jurnal nu se numără. None când
    # data de reper lipsește, nu există termen principal sau data de reper cade după el (status.country_status).
    measures_after_directive: int | None = None
    measures_undated: int = 0  # acte pentru care EUR-Lex nu dă nicio dată a publicării
    cases: list[Case]  # toate procedurile statului pentru această directivă, de orice tip, de la cea mai veche
    # Numai România: actele din Monitorul Oficial care spun că transpun directiva (legislatie.py), după data
    # Monitorului Oficial. Separate de măsurile notificate; nu decid niciodată stadiul.
    national_acts: list[NationalAct] = []
    sources: Sources


class DelegatedAct(BaseModel):
    """Un regulament delegat al Comisiei întemeiat pe directivă (relația based-on din Cellar; decizia
    proprietarului din 2026-11-15). Se aplică direct, fără nimic de transpus, deci nu stabilește niciodată
    stadiul unui stat. Procedurile lui sunt procedurile din registru care îl au ca temei juridic; preluate
    numai când avea o procedură deschisă la verificarea săptămânală, și atunci toate, inclusiv cele închise."""

    celex: str  # 32025R0671
    title_ro: str
    title_in_english: bool = False
    adopted: date | None
    in_force: bool | None  # marcajul Cellar: false și înainte de intrarea în vigoare; pagina citește datele
    in_force_from: date | None = None  # intrarea în vigoare
    valid_until: date | None = None  # sfârșitul valabilității; None: niciun sfârșit înregistrat
    scanned: date | None  # verificarea săptămânală care a întrebat registrul despre el; None: nu a fost întrebat încă
    cases: list[Case] = []
    sources: Sources


class DirectiveReport(BaseModel):
    directive: Directive
    retrieved: date
    # Ziua în care au fost preluate procedurile din registrul Comisiei: cea a rulării, sau una anterioară când
    # registrul nu a răspuns (pipeline/registru_anterior.py). None numai în rapoartele de dinainte de 2026-12-25.
    register_retrieved: date | None = None
    statuses: list[CountryStatus] = Field(min_length=27, max_length=27)
    delegated: list[DelegatedAct] = []  # cele mai noi primele

    @property
    def register_day(self) -> date:
        return self.register_retrieved or self.retrieved

    @property
    def act_day(self) -> date:
        """Ziua în care au fost preluate datele actului din Cellar: cea a rulării, sau una anterioară când Cellar nu a
        întors metadatele lui (run.keep_previous_pages)."""
        return max(s.retrieved for s in self.directive.sources)

    @property
    def measures_day(self) -> date:
        """Ziua în care au fost preluate măsurile naționale: cea a rulării, sau una anterioară când Cellar nu a întors
        nimic despre act (run.unlinked_today)."""
        return max((src.retrieved for s in self.statuses for src in s.sources if "/NIM/" in str(src.url)), default=self.retrieved)


# --- Regulamente (decizia proprietarului din 2026-11-15) -------------------------------------------

class RegulationDeadline(BaseModel):
    """Un termen pe care Cellar îl înregistrează pentru un regulament (resource_legal_date_deadline), cu
    articolul citat de EUR-Lex și fraza din textul românesc care scrie explicit data. Cine trebuie să
    acționeze nu este înregistrat: pot fi statele membre, Comisia sau un alt organism."""

    date: date
    at_latest: bool = False
    at_earliest: bool = False  # "AU TOT" din EUR-Lex: de la această dată încolo, nu până la ea
    articles: list[str] = []  # "5.1", "16.1(a)", "34.1a"
    recitals: list[str] = []
    latest_refs: list[str] = []  # când numai unele dintre trimiterile datei sunt „cel târziu”
    earliest_refs: list[str] = []
    quote_from: str | None = None  # trimiterea din care e citatul (pot fi citate mai multe)
    amended_by: list[str] = []  # CELEX-uri pe care EUR-Lex le citează lângă articol: de obicei actul de modificare
    quote: str | None = None
    quote_article: str | None = None  # de unde e citatul, când articolul citat trimite mai departe
    sources: Sources


class Regulation(BaseModel):
    celex: str
    number: str  # "2023/1804" de la 2015, "847/2004" înainte
    official_ro: str  # "Regulamentul (UE) 2023/1804", din titlu, acolo unde îl scrie
    title_ro: str
    short_name_ro: str
    title_in_english: bool = False
    kind: Literal["regulation", "delegated", "implementing"]  # tipul de resursă din Cellar
    eli: HttpUrl | None = None
    adopted: date | None = None
    published_oj: date | None = None
    in_force: date | None = None  # intrarea în vigoare (cea mai veche dintre datele Cellar)
    valid_until: date | None = None  # None: niciun sfârșit înregistrat
    in_force_flag: bool | None = None
    areas: list[str] = []
    # De ce e urmărit: o procedură deschisă la verificarea săptămânală, măsuri naționale în Cellar, un termen
    # în perioada urmărită.
    tracked: list[Literal["open_case", "measures", "deadline"]] = Field(min_length=1)
    text_unavailable: date | None = None  # Cellar nu avea textul românesc la ultima întrebare, la această dată
    text_too_large: date | None = None  # Cellar îl avea, dar peste texts.MAX_ARCHIVE: nearhivat, la această dată
    # Scris de un model și verificat afirmație cu afirmație de două modele-recenzent independente
    # (content/regulation_summaries.yaml).
    summary: Summary | None = None
    deadlines: list[RegulationDeadline] = []
    sources: Sources


class RegulationStatus(BaseModel):
    """Situația unui stat pentru un regulament: stadiul celei mai avansate proceduri deschise a Comisiei,
    de orice tip, sau nicio procedură deschisă. Procedurile închise sunt numai istoric (un regulament nu
    are un termen față de care să se dateze o procedură închisă). Măsurile notificate sunt detaliu,
    niciodată situație."""

    country: str
    name_ro: str
    stage: Stage  # due_no_action înseamnă aici numai „nicio procedură deschisă”
    stage_label_ro: str
    stage_date: date | None
    stage_kind: CaseKind | None = None
    measures: list[Measure] = []
    cases: list[Case] = []
    sources: Sources


class RegulationReport(BaseModel):
    regulation: Regulation
    retrieved: date
    # Ca la DirectiveReport: ziua datelor din registru ale ediției. Când `cases_fetched` este fals, despre acest regulament
    # registrul a fost întrebat numai la `scanned`.
    register_retrieved: date | None = None
    # Ziua în care au fost căutate în Cellar măsurile naționale: cea a rulării, sau una anterioară când Cellar nu a întors
    # nimic despre act (run.unlinked_today). Scrisă explicit, fiindcă sursa măsurilor lipsește când niciun stat nu are
    # vreuna. None numai în rapoartele de dinainte de 2026-12-28, când era mereu ziua rulării.
    measures_retrieved: date | None = None
    # Verificarea săptămânală care a întrebat registrul despre el; None: nu a fost întrebat încă.
    scanned: date | None = None
    # Dacă toate procedurile au fost preluate din registru (procedură deschisă sau măsuri) sau numai
    # răspunsul verificării săptămânale.
    cases_fetched: bool = False
    statuses: list[RegulationStatus] = Field(min_length=27, max_length=27)

    @property
    def register_day(self) -> date:
        return self.register_retrieved or self.retrieved

    @property
    def checked_day(self) -> date | None:
        """Ziua în care registrul a fost întrebat despre acest regulament; None: niciodată."""
        return self.register_day if self.cases_fetched else self.scanned

    @property
    def act_day(self) -> date:
        """Ca la DirectiveReport: ziua în care au fost preluate datele actului din Cellar."""
        return max(s.retrieved for s in self.regulation.sources)

    @property
    def measures_day(self) -> date:
        return self.measures_retrieved or self.retrieved


class PageLink(BaseModel):
    """Una dintre paginile noastre care arată o procedură: a unei directive sau a unui regulament."""

    path: str  # "directiva/32011L0007/", relativ la rădăcina site-ului
    number: str  # "2011/7"
    # forma oficială, fără „Directiva”, cea afișată ("2011/7/UE"; build.official_short); goală la regulamente
    official: str = ""
    name: str  # numele scurt al paginii
    english: bool = False  # numele este titlul englezesc (niciunul românesc în Cellar)


class CaseTitle(BaseModel):
    """Titlul românesc al unei proceduri fără act urmărit (content/titluri_proceduri.yaml): după comunicatul Comisiei
    în română sau tradus de noi din titlul din registru (`original`)."""

    text: str = Field(min_length=1)
    basis: Literal["comunicat", "traducere"]
    original: str = Field(min_length=1)
    quote: str = ""
    checked: date
    reviewers: list[str] = Field(min_length=2)
    sources: Sources


class CaseFiling(BaseModel):
    """Introducerea acțiunii la Curte într-o procedură cu card: ziua o dă anunțul din Jurnalul Oficial, nu registrul."""

    case: str = Field(pattern=r"^C-\d+/\d{2}$")
    filed: date
    source: Source


class CaseCard(BaseModel):
    """Subiectul unei proceduri cu card de distribuit (content/carduri_proceduri.yaml, D-024)."""

    title: str = Field(min_length=1, max_length=60)
    summary: str = Field(min_length=1)
    quote: str = Field(min_length=1)
    checked: date
    reviewers: list[str] = Field(min_length=2)
    sources: Sources
    registry_lang: Literal["en", "fr"] | None = None  # limba titlului din registru, când a fost citită
    court: CaseFiling | None = None


class SeriesNote(BaseModel):
    """O explicație posibilă, neconfirmată, a diferenței dintre registru și graficul Comisiei într-un an."""

    case: str = Field(pattern=r"^INFR\(\d{4}\)\d{4}$")
    extra: int  # cu cât este mai mare numărul din registru; la altă diferență explicația nu se mai potrivește
    first_stage: Stage
    first: date  # prima decizie și clasarea pe care le descrie textul; dacă registrul le schimbă, explicația dispare
    closed: date
    text: str = Field(min_length=1)


class SeriesCheck(BaseModel):
    """Seria pe ani publicată de Comisie, transcrisă de mână (content/serie_comisie.yaml, D-025)."""

    source: Source
    years: dict[int, tuple[int, int, int]]  # deschise la 31 decembrie, inițiate, închise
    explained: dict[int, SeriesNote] = {}


class StateCase(BaseModel):
    """O procedură de pe pagina cu toate procedurile împotriva României (proceduri/)."""

    case: Case
    opened: date  # data primei ei decizii, de obicei scrisoarea de punere în întârziere
    pages: list[PageLink] = []  # paginile noastre care o arată; niciuna la cele mai multe proceduri închise și pe tratate
    title_ro: CaseTitle | None = None  # numai pentru o procedură fără pagină la noi
    sources: Sources


class StateRecord(BaseModel):
    """Toate procedurile pe care registrul Comisiei le listează împotriva unui stat, cele mai noi primele."""

    country: str
    retrieved: date
    cases: list[StateCase]
    open_by_state: dict[str, int] = Field(min_length=27, max_length=27)  # proceduri deschise pe stat, aceeași zi
    sources: Sources


Directive.model_rebuild()
