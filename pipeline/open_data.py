"""Numele românești ale câmpurilor din JSON-urile publicate ca date deschise (`date/<celex>.json`,
`date/regulamente/<celex>.json`; lotul L7).

Codul și starea din `data/processed/` păstrează numele englezești ale modelelor; numai fișierele publicate
le primesc pe cele de aici. Traducerea merge după clasă, nu după cheie: `kind` este `tip_procedura` la
`Case` și `tip` în rest, iar `in_force` este o dată la `Directive` și `Regulation`, dar indicatorul Cellar
la `DelegatedAct`.

Tot aici, valorile-cod românești (lotul L7b): un câmp al cărui tip este un enum (`Stage`, `CaseKind`) sau un
`Literal` primește în fișierele publicate, JSON și CSV, codul din CODE_RO (`formal_notice` ->
`punere_in_intarziere`). Ce e cod se hotărăște după tipul câmpului din model, niciodată după cheie sau după
cum arată șirul: un titlu care ar fi „order” rămâne „order”. Celelalte valori rămân exact cele din
`model_dump(mode="json")`. Booleenii din CSV se scriu `da`/`nu` (`yes_no`); în JSON rămân `true`/`false`."""

import json
import typing
from enum import Enum
from functools import cache

from pydantic import BaseModel

from .models import (
    Acronym,
    Case, CaseKind, CountryStatus, CourtRuling, Decision, DelegatedAct, Directive, DirectiveReport, LabelledDate, MaeClaim,
    Measure, NationalAct, Milestone, Regulation, RegulationDeadline, RegulationReport, RegulationStatus, Sanction, Source, Stage,
    Summary, TranspositionDate, UndatedReference,
)

# (clasa modelului, câmpul din cod) -> numele publicat. Ordinea din fiecare grupă este cea a câmpurilor din
# model; JSON-ul publicat urmează însă ordinea din `model_fields`, nu pe aceasta.
FIELD_RO: dict[tuple[type[BaseModel], str], str] = {
    (DirectiveReport, "directive"): "directiva",
    (DirectiveReport, "retrieved"): "preluat_la",
    (DirectiveReport, "register_retrieved"): "registru_preluat_la",
    (DirectiveReport, "statuses"): "state",
    (DirectiveReport, "delegated"): "regulamente_delegate",

    (Directive, "celex"): "celex",
    (Directive, "number"): "numar",
    (Directive, "title_ro"): "titlu",
    (Directive, "short_name_ro"): "nume_scurt",
    (Directive, "eli"): "eli",
    (Directive, "signed"): "data_semnarii",
    (Directive, "published_oj"): "data_publicarii_jo",
    (Directive, "in_force"): "data_intrarii_in_vigoare",
    (Directive, "valid_until"): "valabil_pana_la",
    (Directive, "in_force_flag"): "in_vigoare",
    (Directive, "title_in_english"): "titlu_in_engleza",
    (Directive, "short_name_derived"): "nume_scurt_din_titlu",
    (Directive, "summary"): "rezumat",
    (Directive, "acronym"): "acronim",
    (Acronym, "text"): "text",
    (Acronym, "checked"): "verificat_la",
    (Acronym, "reviewers"): "recenzenti",
    (Acronym, "quote"): "citat",
    (Acronym, "sources"): "surse",
    (Directive, "areas"): "domenii",
    (Directive, "transposition_dates"): "date_transpunere",
    (Directive, "main_deadline"): "termen_principal",
    (Directive, "other_dates"): "alte_date_transpunere",
    (Directive, "transposition_notes"): "note_transpunere",
    (Directive, "main_deadline_note"): "nota_termen_principal",
    (Directive, "tracked_reason"): "motiv_urmarire",
    (Directive, "deadline_from_field"): "termen_din_campul_deadline",
    (Directive, "undated_reference"): "trimitere_fara_data",
    (Directive, "milestones"): "repere",
    (Directive, "sources"): "surse",

    (Summary, "text"): "text",
    (Summary, "checked"): "verificat_la",
    (Summary, "sources"): "surse",
    (Summary, "reviewed"): "mod_redactare",
    (Summary, "basis"): "scris_dupa",
    (Summary, "reviewers"): "recenzenti",

    (Source, "label"): "eticheta",
    (Source, "url"): "url",
    (Source, "retrieved"): "preluat_la",

    (LabelledDate, "date"): "data",
    (LabelledDate, "label_ro"): "eticheta",
    (LabelledDate, "sources"): "surse",

    (TranspositionDate, "date"): "data",
    (TranspositionDate, "kinds"): "tipuri",
    (TranspositionDate, "at_latest"): "cel_tarziu",
    (TranspositionDate, "latest_refs"): "cel_tarziu_doar_pentru",
    (TranspositionDate, "articles"): "articole",
    (TranspositionDate, "amended_by"): "trimite_la",
    (TranspositionDate, "quote"): "citat",
    (TranspositionDate, "quote_article"): "citat_prin_trimitere_la",
    (TranspositionDate, "quote_ref_ro"): "referinta_citat_corectata",
    (TranspositionDate, "sources"): "surse",

    (UndatedReference, "article"): "articol",
    (UndatedReference, "quote"): "citat",
    (UndatedReference, "sources"): "surse",

    (Milestone, "date"): "data",
    (Milestone, "label_ro"): "eticheta",
    (Milestone, "sources"): "surse",

    (CountryStatus, "country"): "stat",
    (CountryStatus, "name_ro"): "nume_stat",
    (CountryStatus, "stage"): "stadiu",
    (CountryStatus, "stage_label_ro"): "stadiu_ro",
    (CountryStatus, "stage_date"): "data_deciziei",
    (CountryStatus, "stage_kind"): "tip_procedura",
    (CountryStatus, "days_from_deadline"): "zile_fata_de_termen",
    (CountryStatus, "measures"): "masuri",
    (CountryStatus, "measures_after_directive"): "masuri_publicate_de_la_data_reper",
    (CountryStatus, "measures_undated"): "masuri_fara_data_publicarii",
    (CountryStatus, "cases"): "proceduri",
    (CountryStatus, "national_acts"): "acte_care_declara_transpunerea",
    (CountryStatus, "sources"): "surse",

    (Measure, "country"): "stat",
    (Measure, "celex"): "celex",
    (Measure, "title"): "titlu",
    (Measure, "act_type"): "tip_act",
    (Measure, "local_id"): "id_national",
    (Measure, "notified"): "data_notificarii",
    (Measure, "journal"): "jurnal_oficial",
    (Measure, "journal_number"): "numar_jurnal_oficial",
    (Measure, "journal_date"): "data_publicarii",
    (Measure, "journal_pages"): "pagini_jurnal_oficial",

    (Case, "number"): "numar",
    (Case, "country"): "stat",
    (Case, "title"): "titlu_registru",
    (Case, "active"): "deschisa",
    (Case, "kind"): "tip_procedura",
    (Case, "kind_ro"): "tip_procedura_ro",
    (Case, "lead_dg_ro"): "departament_ro",
    (Case, "decisions"): "decizii",
    (Case, "filed_under"): "celex_in_registru",
    (Case, "mae"): "mae",

    (Decision, "date"): "data",
    (Decision, "stage"): "stadiu",
    (Decision, "label_ro"): "eticheta",
    (Decision, "type_en"): "tip_en",
    (Decision, "memo_url"): "url_comunicat",
    (Decision, "court_case"): "cauza_curte",
    (Decision, "court_url"): "url_cauza_curte",
    (Decision, "court_ruling"): "decizie_curte",
    (Decision, "withdraws_referral"): "retrage_sesizarea",

    (CourtRuling, "celex"): "celex",
    (CourtRuling, "kind"): "tip",
    (CourtRuling, "date"): "data",
    (CourtRuling, "ecli"): "ecli",
    (CourtRuling, "outcome_ro"): "rezultat",
    (CourtRuling, "operative_ro"): "dispozitiv",
    (CourtRuling, "sanctions_ro"): "dispozitiv_sanctiuni",
    (CourtRuling, "sanctions"): "sanctiuni",
    (CourtRuling, "sources"): "surse",

    (Sanction, "kind"): "tip",
    (Sanction, "amount_eur"): "suma_eur",
    (Sanction, "per"): "pe",
    (Sanction, "unit_ro"): "unitate",
    (Sanction, "from_date"): "de_la",
    (Sanction, "until_ro"): "pana_la",
    (Sanction, "text_ro"): "text",

    (MaeClaim, "edition"): "editia",
    (MaeClaim, "row"): "rand",
    (MaeClaim, "claim"): "raportare",
    (MaeClaim, "note_ro"): "nota",
    (MaeClaim, "stage_ro"): "stadiu_dupa_mae",
    (MaeClaim, "deadline"): "termen",
    (MaeClaim, "decided_after"): "decizie_ce_dupa_editie",
    (MaeClaim, "latest_edition"): "ultima_editie",
    (MaeClaim, "sources"): "surse",
    (MaeClaim, "auto"): "citire_verificata_automat",
    (MaeClaim, "absence_auto"): "absenta_verificata_automat",

    (NationalAct, "doc_id"): "id_portal_legislativ",
    (NationalAct, "kind_ro"): "tip_act",
    (NationalAct, "number"): "numar",
    (NationalAct, "title"): "titlu",
    (NationalAct, "journal_number"): "numar_monitor_oficial",
    (NationalAct, "journal_date"): "data_monitor_oficial",
    (NationalAct, "quote"): "fraza",
    (NationalAct, "inserted"): "fraza_altui_act",
    (NationalAct, "notified"): "acelasi_monitor_ca_o_masura_notificata",
    (NationalAct, "sources"): "surse",

    (DelegatedAct, "celex"): "celex",
    (DelegatedAct, "title_ro"): "titlu",
    (DelegatedAct, "title_in_english"): "titlu_in_engleza",
    (DelegatedAct, "adopted"): "data_adoptarii",
    (DelegatedAct, "in_force"): "in_vigoare",  # indicatorul Cellar, ca Regulation.in_force_flag
    (DelegatedAct, "in_force_from"): "data_intrarii_in_vigoare",
    (DelegatedAct, "valid_until"): "valabil_pana_la",
    (DelegatedAct, "scanned"): "registru_scanat_la",
    (DelegatedAct, "cases"): "proceduri",
    (DelegatedAct, "sources"): "surse",

    (RegulationReport, "regulation"): "regulament",
    (RegulationReport, "retrieved"): "preluat_la",
    (RegulationReport, "register_retrieved"): "registru_preluat_la",
    (RegulationReport, "measures_retrieved"): "masuri_preluate_la",
    (RegulationReport, "scanned"): "registru_scanat_la",
    (RegulationReport, "cases_fetched"): "proceduri_inchise_preluate",
    (RegulationReport, "statuses"): "state",

    (Regulation, "celex"): "celex",
    (Regulation, "number"): "numar",
    (Regulation, "official_ro"): "denumire_oficiala",
    (Regulation, "title_ro"): "titlu",
    (Regulation, "short_name_ro"): "nume_scurt",
    (Regulation, "title_in_english"): "titlu_in_engleza",
    (Regulation, "kind"): "tip",
    (Regulation, "eli"): "eli",
    (Regulation, "adopted"): "data_adoptarii",
    (Regulation, "published_oj"): "data_publicarii_jo",
    (Regulation, "in_force"): "data_intrarii_in_vigoare",  # o dată, nu indicatorul
    (Regulation, "valid_until"): "valabil_pana_la",
    (Regulation, "in_force_flag"): "in_vigoare",
    (Regulation, "areas"): "domenii",
    (Regulation, "tracked"): "motive_urmarire",
    (Regulation, "text_unavailable"): "text_indisponibil_la",
    (Regulation, "text_too_large"): "text_prea_mare_la",
    (Regulation, "summary"): "rezumat",
    (Regulation, "deadlines"): "termene",
    (Regulation, "sources"): "surse",

    (RegulationDeadline, "date"): "data",
    (RegulationDeadline, "at_latest"): "cel_tarziu",
    (RegulationDeadline, "at_earliest"): "cel_mai_devreme",
    (RegulationDeadline, "articles"): "articole",
    (RegulationDeadline, "recitals"): "considerente",
    (RegulationDeadline, "latest_refs"): "cel_tarziu_doar_pentru",
    (RegulationDeadline, "earliest_refs"): "cel_mai_devreme_doar_pentru",
    (RegulationDeadline, "quote_from"): "citat_din",
    (RegulationDeadline, "amended_by"): "trimite_la",
    (RegulationDeadline, "quote"): "citat",
    (RegulationDeadline, "quote_article"): "citat_prin_trimitere_la",
    (RegulationDeadline, "sources"): "surse",

    (RegulationStatus, "country"): "stat",
    (RegulationStatus, "name_ro"): "nume_stat",
    (RegulationStatus, "stage"): "stadiu",
    (RegulationStatus, "stage_label_ro"): "stadiu_ro",
    (RegulationStatus, "stage_date"): "data_deciziei",
    (RegulationStatus, "stage_kind"): "tip_procedura",
    (RegulationStatus, "measures"): "masuri",
    (RegulationStatus, "cases"): "proceduri",
    (RegulationStatus, "sources"): "surse",
}


# Familia -> (codul din cod -> codul publicat). Codurile sunt cele propuse în inventarul trecerii la română.
CODE_RO: dict[str, dict[str, str]] = {
    "stadiu": {
        "not_due": "termen_neimplinit",
        "due_no_action": "fara_procedura_deschisa",
        "case_closed": "clasarea_cauzei",
        "formal_notice": "punere_in_intarziere",
        "reasoned_opinion": "aviz_motivat",
        "referred": "sesizarea_curtii",
        "fines": "procedura_de_sanctionare",
    },
    "tip_procedura": {
        "non_communication": "necomunicare",
        "non_conformity": "transpunere_neconforma",
        "bad_application": "aplicare_gresita",
        "other_law": "aplicare_gresita_drept_ue",
    },
    "tip_decizie_curte": {"judgment": "hotarare", "order": "ordonanta"},
    "tip_sanctiune": {"lump_sum": "suma_forfetara", "penalty": "penalitate"},
    "unitate_timp": {"day": "zi"},
    "tip_data": {"adoption": "adoptare", "application": "aplicare"},
    "motiv_urmarire_directiva": {"deadline": "termen", "partial": "termen_partial", "open_case": "procedura_deschisa"},
    "motiv_urmarire_regulament": {"open_case": "procedura_deschisa", "measures": "masuri_notificate", "deadline": "termen"},
    "tip_regulament": {"regulation": "regulament", "delegated": "delegat", "implementing": "de_punere_in_aplicare"},
    "mod_redactare": {"human": "manual", "auto": "automat"},
    "scris_dupa": {"sinteza": "sinteza", "text": "text"},  # deja românești: rămân
}

# Familia fiecărui enum publicat.
ENUM_FAMILY: dict[type[Enum], str] = {Stage: "stadiu", CaseKind: "tip_procedura"}

# Familia fiecărui câmp `Literal` publicat (clasa modelului, câmpul din cod); în `kinds` și `tracked`, a
# fiecărui element al listei.
LITERAL_FAMILY: dict[tuple[type[BaseModel], str], str] = {
    (CourtRuling, "kind"): "tip_decizie_curte",
    (Sanction, "kind"): "tip_sanctiune",
    (Sanction, "per"): "unitate_timp",
    (TranspositionDate, "kinds"): "tip_data",
    (Directive, "tracked_reason"): "motiv_urmarire_directiva",
    (Regulation, "tracked"): "motiv_urmarire_regulament",
    (Regulation, "kind"): "tip_regulament",
    (Summary, "reviewed"): "mod_redactare",
    (Summary, "basis"): "scris_dupa",
}

YES_NO = {True: "da", False: "nu"}


class UnnamedField(Exception):
    """Un câmp al unui model publicat nu are nume românesc în FIELD_RO."""


class UncodedValue(Exception):
    """O valoare a unui enum sau a unui `Literal` publicat nu are cod românesc în CODE_RO."""


def code(family: str, value: str) -> str:
    """Codul publicat al unei valori din familie. O valoare fără cod oprește rularea."""
    try:
        return CODE_RO[family][value]
    except KeyError:
        raise UncodedValue(
            f"familia {family}: valoarea „{value}” nu are cod românesc pentru datele deschise în "
            f"pipeline/open_data.py (CODE_RO)") from None


def enum_code(value: Enum) -> str:
    """Codul publicat al unei valori de enum (`Stage.formal_notice` -> `punere_in_intarziere`)."""
    family = ENUM_FAMILY.get(type(value))
    if family is None:
        raise UncodedValue(
            f"{type(value).__name__}: enum fără familie de coduri românești pentru datele deschise în "
            f"pipeline/open_data.py (ENUM_FAMILY și CODE_RO)")
    return code(family, value.value)


def field_code(obj: BaseModel, name: str) -> str | None:
    """Codul publicat al valorii câmpului `name` al instanței, după tipul câmpului (enum sau `Literal`),
    pentru CSV-uri. None rămâne None. Un câmp care nu e cod oprește rularea: nu se traduce nimic după formă."""
    family = _family(type(obj), name)
    if family is None:
        raise UncodedValue(f"{type(obj).__name__}.{name}: câmpul nu poartă o valoare-cod (nu este nici enum, nici Literal)")
    value = getattr(obj, name)
    if value is None:
        return None
    return code(family, value.value if isinstance(value, Enum) else value)


def yes_no(value: bool) -> str:
    """Un boolean într-un CSV publicat: `da` sau `nu`."""
    return YES_NO[bool(value)]


def _code_types(annotation) -> tuple[list[type[Enum]], bool]:
    """Enumurile din adnotare și dacă ea are un `Literal` (prin listă, `| None` și Annotated; nu în modele)."""
    if typing.get_origin(annotation) is typing.Literal:
        return [], True
    if isinstance(annotation, type):
        return ([annotation] if issubclass(annotation, Enum) else []), False
    enums, literal = [], False
    for arg in typing.get_args(annotation):
        e, lit = _code_types(arg)
        enums += e
        literal = literal or lit
    return enums, literal


@cache
def _family(cls: type[BaseModel], name: str) -> str | None:
    """Familia de coduri a câmpului, după tipul lui; None pentru un câmp care nu poartă coduri."""
    enums, literal = _code_types(cls.model_fields[name].annotation)
    if literal:
        family = LITERAL_FAMILY.get((cls, name))
        if family is None:
            raise UncodedValue(
                f"{cls.__name__}.{name}: câmp cu valori-cod (Literal) fără familie de coduri românești pentru datele "
                f"deschise în pipeline/open_data.py (LITERAL_FAMILY și CODE_RO)")
        return family
    if enums:
        if len(set(enums)) > 1 or enums[0] not in ENUM_FAMILY:
            raise UncodedValue(
                f"{cls.__name__}.{name}: câmp cu valori-cod ({', '.join(e.__name__ for e in enums)}) fără familie de "
                f"coduri românești pentru datele deschise în pipeline/open_data.py (ENUM_FAMILY și CODE_RO)")
        return ENUM_FAMILY[enums[0]]
    return None


def _coded(family: str, dumped):
    if dumped is None:
        return None
    if isinstance(dumped, list):
        return [code(family, v) for v in dumped]
    return code(family, dumped)


def published(obj: BaseModel) -> dict:
    """Instanța, cu numele românești ale câmpurilor, în ordinea din `model_fields`, cu valorile-cod românești
    (CODE_RO) și cu celelalte valori din `model_dump(mode="json")`. Un câmp fără nume în FIELD_RO sau o valoare-cod
    fără cod românesc oprește rularea."""
    return _walk(obj, obj.model_dump(mode="json"))


def dumps(obj: BaseModel) -> str:
    """Textul fișierului publicat: ca `model_dump_json(indent=1)`, dar cu numele și codurile românești. Aceeași
    scriere este dovedită pentru tipurile din modelele de azi (șiruri, întregi, booleeni, date, liste); un număr cu
    virgulă se poate scrie altfel (`1e-07`, nu `1e-7`), iar unul nefinit oprește rularea (`model_dump_json` l-ar scrie
    `null`, iar `json.dumps` fără `allow_nan=False`, `NaN`, `Infinity` sau `-Infinity`, după valoare)."""
    return json.dumps(published(obj), ensure_ascii=False, indent=1, allow_nan=False)


def _walk(value, dumped):
    if isinstance(value, BaseModel):
        cls = type(value)
        if list(dumped) != list(cls.model_fields):
            # Un câmp calculat (scris, dar nedeclarat), unul exclus sau scris sub alt nume, ori o subclasă într-un
            # câmp al clasei de bază: tabelul nu mai corespunde cu ce scrie modelul, deci nu se publică tăcut.
            raise UnnamedField(
                f"{cls.__name__}: modelul scrie câmpurile {list(dumped)}, dar declară {list(cls.model_fields)}; "
                f"pipeline/open_data.py (FIELD_RO) numește numai câmpurile declarate, în ordinea lor")
        out = {}
        for name in cls.model_fields:
            key = FIELD_RO.get((cls, name))
            if key is None:
                raise UnnamedField(
                    f"{cls.__name__}.{name}: câmp fără nume românesc pentru datele deschise în "
                    f"pipeline/open_data.py (FIELD_RO)")
            family = _family(cls, name)
            out[key] = _coded(family, dumped[name]) if family else _walk(getattr(value, name), dumped[name])
        return out
    if isinstance(value, (list, tuple)):
        return [_walk(v, d) for v, d in zip(value, dumped, strict=True)]
    if isinstance(value, dict):
        # Cheile unui dicționar sunt date (nu nume de câmpuri) și rămân; în rapoartele publicate nu există niciunul.
        return {k: _walk(value[k0], dumped[k]) for k0, k in zip(value, dumped, strict=True)}
    return dumped


def _check_siblings() -> None:
    """Două câmpuri ale aceleiași clase nu pot primi același nume: tabelul trebuie să se poată inversa."""
    seen: dict[tuple[type[BaseModel], str], str] = {}
    for (cls, name), ro in FIELD_RO.items():
        if (cls, ro) in seen:
            raise ValueError(f"{cls.__name__}: {seen[(cls, ro)]} și {name} au același nume publicat, {ro}")
        seen[(cls, ro)] = name


def _check_codes() -> None:
    """Fiecare familie acoperă exact valorile tipului ei, iar codurile ei sunt distincte (tabelul se inversează)."""
    expected = {family: {v.value for v in enum} for enum, family in ENUM_FAMILY.items()}
    for (cls, name), family in LITERAL_FAMILY.items():
        annotation = cls.model_fields[name].annotation
        while typing.get_origin(annotation) is not typing.Literal:
            annotation = next(a for a in typing.get_args(annotation) if a is not type(None))
        expected.setdefault(family, set()).update(typing.get_args(annotation))
    if set(CODE_RO) != set(expected):
        raise ValueError(f"CODE_RO: familii fără tip ({sorted(set(CODE_RO) - set(expected))}) sau tipuri fără "
                         f"familie ({sorted(set(expected) - set(CODE_RO))})")
    for family, values in expected.items():
        have = CODE_RO.get(family, {})
        if set(have) != values:
            raise UncodedValue(
                f"familia {family}: CODE_RO are {sorted(have)}, iar tipul are {sorted(values)} "
                f"(pipeline/open_data.py)")
        if len(set(have.values())) != len(have):
            raise ValueError(f"familia {family}: două valori au același cod publicat")


_check_siblings()
_check_codes()
