"""Teste pe răspunsurile brute CCD2 arhivate la 2026-10-04."""

import copy
import csv
import json
import re
import unicodedata
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urljoin

import httpx
import pytest
import yaml
from markupsafe import escape
from pydantic import ValidationError

from pipeline import build, cellar, content, court, themis
from pipeline.models import Case, CaseKind, Decision, Measure, Source, Stage, Summary
from pipeline.run import make_directive
from pipeline.status import all_statuses

FIX = Path(__file__).parent / "fixtures"
DAY = date(2026, 10, 4)
CONTENT = Path(__file__).parent.parent / "content"
ENTRY = next(e for e in yaml.safe_load((CONTENT / "directives.yaml").read_text()) if e["celex"] == "32023L2225")


@pytest.fixture
def raw():
    return {p.stem: json.loads(p.read_text()) for p in FIX.glob("*.json")}


@pytest.fixture
def statuses(raw):
    d = make_directive(ENTRY, raw, DAY)
    return {
        s.country: s
        for s in all_statuses(
            d, cellar.parse_measures(raw["cellar_measures"]), themis.parse_cases(raw["themis_ro"], raw["themis_en"]), DAY
        )
    }


def test_directive_keeps_every_transposition_date(raw):
    d = make_directive(ENTRY, raw, DAY)
    assert d.transposition_dates == [date(2025, 11, 20), date(2026, 11, 20)]
    assert d.main_deadline == date(2025, 11, 20)
    assert d.title_ro.startswith("Directiva (UE) 2023/2225")


def test_milestones_stop_at_main_deadline(raw):
    d = make_directive(ENTRY, raw, DAY)
    assert d.milestones[-1].date == d.main_deadline
    assert all(m.date <= d.main_deadline for m in d.milestones)


def test_main_deadline_must_be_a_recorded_date(raw):
    with pytest.raises(ValueError, match="nu este una dintre datele înregistrate"):
        make_directive({**ENTRY, "main_deadline": date(2028, 11, 26)}, raw, DAY)


def test_ccd2_stages(statuses):
    assert len(statuses) == 27
    counts = {st: sum(1 for s in statuses.values() if s.stage == st) for st in Stage}
    assert counts[Stage.reasoned_opinion] == 16
    assert counts[Stage.formal_notice] == 7
    assert {c for c, s in statuses.items() if s.stage == Stage.due_no_action} == {"DK", "HU", "IT", "SK"}
    ro = statuses["RO"]
    assert ro.stage == Stage.reasoned_opinion
    assert ro.stage_date == date(2026, 10, 1)
    assert [c.number for c in ro.cases] == ["INFR(2026)0131"]


def test_measure_counts_do_not_decide_status(statuses):
    # Cehia a notificat 25 de măsuri și este la aviz motivat; Ungaria, 32, și nu are nicio procedură.
    assert len(statuses["CZ"].measures) == 25
    assert statuses["CZ"].stage == Stage.reasoned_opinion
    assert len(statuses["HU"].measures) == 32
    assert statuses["HU"].stage == Stage.due_no_action


def test_every_status_has_sources(statuses):
    for s in statuses.values():
        assert s.sources
        assert all(x.retrieved == DAY for x in s.sources)
    assert any("presscorner" in str(x.url) for x in statuses["RO"].sources)


def test_source_is_required():
    with pytest.raises(ValidationError):
        Source(label="", url="https://example.org", retrieved=DAY)


def test_ignored_filter_is_detected(raw):
    bad = copy.deepcopy(raw["themis_ro"])
    bad["totalRows"] = 25837
    with pytest.raises(ValueError, match="filtrul legalBasis a fost probabil ignorat"):
        themis.check_response(bad, "32023L2225")


def test_short_page_is_detected(raw):
    bad = copy.deepcopy(raw["themis_ro"])
    bad["records"] = bad["records"][:5]
    with pytest.raises(ValueError, match="paginare"):
        themis.check_response(bad, "32023L2225")


@pytest.mark.parametrize(
    "text, stage",
    [
        ("Formal notice Art. 258-260(3) TFEU", Stage.formal_notice),
        ("Reasoned opinion Art. 258-260(3) TFEU", Stage.reasoned_opinion),
        ("Referral to Court Art. 258-260(3) TFEU", Stage.referred),
        ("Formal notice Art. 260 TFEU", Stage.fines),
        ("Closing", Stage.case_closed),
        # Formularea pre-Lisabona pentru procedura de sancționare și cele două decizii care lasă stadiul neschimbat.
        ("Reasoned opinion ex Art. 228 EC", Stage.fines),
        ("Additional reasoned opinion ex Art. 228 EC", Stage.fines),
        ("Reasoned opinion ex226 + contact authorisation", Stage.reasoned_opinion),
        ("Referral to Court Art. 258 TFEU  - 260(3) TFEU", Stage.referred),
        ("Partial withdrawal", themis.KEEP),
        ("Modified financial sanction", themis.KEEP),
        ("Withdrawal from the Court", themis.BACK),
        ("Referral to Court 258(ex226) - Deferral", themis.BACK),
    ],
)
def test_classify(text, stage):
    assert themis.classify(text) == stage


def test_unknown_decision_type_fails():
    with pytest.raises(ValueError, match="tip de decizie a Comisiei necunoscut"):
        themis.classify("Something new")


def test_not_due_before_deadline(raw):
    d = make_directive(ENTRY, raw, DAY)
    early = all_statuses(d, [], [], date(2025, 1, 1))
    assert {s.stage for s in early} == {Stage.not_due}
    late = all_statuses(d, [], [], date(2026, 1, 1))
    assert {s.stage for s in late} == {Stage.due_no_action}


def test_most_advanced_active_case_wins(raw):
    d = make_directive(ENTRY, raw, DAY)

    def case(n, active, stage, day):
        return Case(number=n, country="RO", title="t", active=active, kind=CaseKind.non_communication,
                    kind_ro="x", decisions=[Decision(date=day, stage=stage, label_ro="x")])

    cases = [
        case("A", True, Stage.formal_notice, date(2026, 9, 1)),
        case("B", True, Stage.reasoned_opinion, date(2026, 5, 1)),
        case("C", False, Stage.case_closed, date(2026, 9, 2)),
    ]
    ro = next(s for s in all_statuses(d, [], cases, DAY) if s.country == "RO")
    assert ro.stage == Stage.reasoned_opinion


def test_eurlex_link_format():
    assert build.EURLEX_URL.match("https://eur-lex.europa.eu/legal-content/RO/NIM/?uri=CELEX:32023L2225")
    assert not build.EURLEX_URL.match("https://eur-lex.europa.eu/legal-content/RO/NIM/?uri=32023L2225")


def test_summary_must_have_two_to_five_sentences():
    # cel mult 5 fraze (2026-12-04), mai puține când actul nu are atât de spus
    src = [{"label": "x", "url": "https://example.org", "retrieved": DAY}]
    Summary(text="Prima frază. A doua frază.", checked=DAY, sources=src)
    Summary(text="Unu. Doi. Trei. Patru. Cinci.", checked=DAY, sources=src)
    with pytest.raises(ValidationError, match="2-5 fraze"):
        Summary(text="O singură frază despre 100.000 de euro.", checked=DAY, sources=src)
    with pytest.raises(ValidationError, match="2-5 fraze"):
        Summary(text="Unu. Doi. Trei. Patru. Cinci. Șase.", checked=DAY, sources=src)


def test_a_summary_in_directives_yaml_fails(raw):
    """Rezumatele stau toate în content/summaries.yaml (cele citite de un om, cu `reviewed: om`)."""
    entry = {**ENTRY, "summary": {"checked": DAY, "text": "Unu. Doi.", "sources": []}}
    with pytest.raises(ValueError, match="rezumatul stă în content/summaries\\.yaml"):
        make_directive(entry, raw, DAY)


def test_an_entry_that_corrects_nothing_fails(raw):
    with pytest.raises(ValueError, match="nu corectează nimic"):
        make_directive({"celex": "32023L2225", "checked": DAY}, raw, DAY)
    with pytest.raises(ValueError, match="main_deadline_reason fără main_deadline"):
        make_directive({**ENTRY, "main_deadline_reason": None}, raw, DAY)


def test_a_labelled_date_cannot_become_the_main_deadline(raw, monkeypatch):
    """Fără termenul de adoptare în Cellar, data aplicării etichetată ar deveni termen principal: rularea se oprește.
    Fără nicio dată, etichetele ar dispărea în tăcere: rularea se oprește la fel."""
    parse = cellar.parse_directive

    def keeping(kept):
        def parse_directive(r):
            meta = parse(r)
            return {**meta, "transposition_dates": [d for d in meta["transposition_dates"] if d in kept]}
        return parse_directive

    monkeypatch.setattr(cellar, "parse_directive", keeping({date(2026, 11, 20)}))
    with pytest.raises(ValueError, match="este etichetat în content/directives.yaml ca altă dată"):
        make_directive(ENTRY, raw, DAY)
    monkeypatch.setattr(cellar, "parse_directive", keeping({date(2025, 11, 20)}))
    with pytest.raises(ValueError, match="pe care EUR-Lex nu le mai înregistrează: 2026-11-20"):
        make_directive(ENTRY, raw, DAY)
    monkeypatch.setattr(cellar, "parse_directive", keeping(set()))
    with pytest.raises(ValueError, match="Cellar nu mai înregistrează niciuna"):
        make_directive(ENTRY, raw, DAY)


def test_ccd2_summary_is_read_by_a_person_and_its_main_deadline_is_the_default(raw):
    """Rezumatul CCD2, mutat din content/directives.yaml la 2026-12-04 și rescris în aceeași zi la persoana a treia
    (textul nou, verificat de modele, citit și aprobat de proprietar), rămâne citit de un om, cu aceeași sursă;
    termenul principal implicit este cel pe care îl fixa intrarea de mână."""
    human = content.load_auto_summaries(CONTENT / "summaries.yaml")["32023L2225"]
    assert human.reviewed == "human" and human.basis == "sinteza" and not human.reviewers
    assert human.checked == date(2026, 12, 4) and [(s.label, str(s.url)) for s in human.sources] == [
        ("EUR-Lex, sinteza oficială a Directivei (UE) 2023/2225",
         "https://eur-lex.europa.eu/legal-content/RO/LSU/?uri=CELEX:32023L2225")]
    assert "main_deadline" not in ENTRY and "summary" not in ENTRY
    d = make_directive(ENTRY, raw, DAY, auto_summary=human)
    assert d.main_deadline == date(2025, 11, 20) and d.main_deadline_note is None and d.summary == human
    assert d.other_dates[0].sources[0].retrieved == date(2026, 11, 12)


def test_every_recorded_date_must_be_explained(raw):
    """O intrare care etichetează date fără să corecteze termenul principal le explică pe toate."""
    entry = {**ENTRY, "other_dates": {}}
    with pytest.raises(ValueError, match="nu o explică"):
        make_directive(entry, raw, DAY)
    d = make_directive(ENTRY, raw, DAY)
    assert [o.date for o in d.other_dates] == [date(2026, 11, 20)]


def test_glossary_explains_every_stage():
    g = content.load_glossary(CONTENT / "glossary.yaml")
    assert set(g.stages) == set(Stage)
    for entry in g.stages.values():
        assert entry.sources
        assert "{stat}" in entry.headline


@pytest.mark.parametrize("n, text", [(0, "0 zile"), (1, "1 zi"), (5, "5 zile"), (19, "19 zile"), (20, "20 de zile"), (318, "318 zile"), (325, "325 de zile"), (101, "101 zile")])
def test_zile(n, text):
    assert build.zile(n) == text


# --- Toate directivele (lista directivelor din Cellar, nume scurte, pagini fără intrare scrisă de mână, tabelul paginii Directive) ---

def _sparql(rows: list[dict]) -> dict:
    return {"results": {"bindings": [{k: {"value": v} for k, v in r.items()} for r in rows]}}


def test_registry_selects_any_date_in_window():
    raw = _sparql([
        {"celex": "31986L0524", "d": "1986-12-31"},  # veche, nicio dată în perioada urmărită
        {"celex": "32003L0109", "d": "2006-01-23"},  # directivă veche, modificată, cu o dată mai târzie
        {"celex": "32003L0109", "d": "2025-05-21"},
        {"celex": "32023L2225", "d": "2025-11-20"},
        {"celex": "32023L2225", "d": "2026-11-20"},
    ])
    reg = cellar.parse_registry(raw, DAY)
    assert list(reg) == ["32003L0109", "32023L2225"]
    assert cellar.default_deadline(reg["32003L0109"], DAY) == date(2025, 5, 21)
    assert cellar.default_deadline(reg["32023L2225"], DAY) == date(2025, 11, 20)


def test_window_reaches_end_of_fifth_year_after_the_run():
    assert cellar.window(date(2026, 10, 5)) == (date(2024, 1, 1), date(2031, 12, 31))
    assert cellar.window(date(2027, 1, 1)) == (date(2024, 1, 1), date(2032, 12, 31))
    raw = _sparql([{"celex": "32026L0001", "d": "2031-12-31"}, {"celex": "32026L0002", "d": "2032-01-01"}])
    assert list(cellar.parse_registry(raw, date(2026, 12, 31))) == ["32026L0001"]
    assert list(cellar.parse_registry(raw, date(2027, 1, 1))) == ["32026L0001", "32026L0002"]


@pytest.mark.parametrize(
    "title, short",
    [
        ("Directiva (UE) 2023/2225 a Parlamentului European și a Consiliului din 18\xa0octombrie 2023 "
         "privind contractele de credit de consum și de abrogare a Directivei 2008/48/CE", "Contractele de credit de consum"),
        ("Directiva (UE) 2025/2206 a Parlamentului European și a Consiliului din 22 octombrie 2025 de modificare "
         "a Directivei (UE) 2025/2205 în ceea ce privește anumite decăderi din dreptul de a conduce autovehicule",
         "Anumite decăderi din dreptul de a conduce autovehicule"),
        ("Directiva (UE) 2024/1265 a Consiliului din 29 aprilie 2024 de modificare a Directivei 2011/85/UE privind "
         "cerințele referitoare la cadrele bugetare ale statelor membre",
         "Modificarea Directivei 2011/85/UE privind cerințele referitoare la cadrele bugetare ale statelor membre"),
        ("Directiva (UE) 2025/2205 a Parlamentului European și a Consiliului din 22 octombrie 2025 privind permisele "
         "de conducere, de modificare a Regulamentului (UE) 2018/1724", "Permisele de conducere"),
        # Nu se taie niciodată, oricât ar fi de lung; "Text cu relevanță" se scoate cu sau fără paranteza lui.
        ("Directiva 2009/125/CE a Parlamentului European și a Consiliului din 21 octombrie 2009 de instituire a unui "
         "cadru pentru stabilirea cerințelor în materie de proiectare ecologică aplicabile produselor cu impact "
         "energetic (reformare) (Text cu relevanță pentru SEE)",
         "Instituirea unui cadru pentru stabilirea cerințelor în materie de proiectare ecologică aplicabile "
         "produselor cu impact energetic"),
        ("Directiva 2014/26/UE a Parlamentului European și a Consiliului din 26 februarie 2014 privind gestiunea "
         "colectivă a drepturilor de autor și a drepturilor conexe și acordarea de licențe multiteritoriale pentru "
         "drepturile asupra operelor muzicale pentru utilizare online pe piața internă Text cu relevanță pentru SEE",
         "Gestiunea colectivă a drepturilor de autor și a drepturilor conexe și acordarea de licențe multiteritoriale "
         "pentru drepturile asupra operelor muzicale pentru utilizare online pe piața internă"),
        ("Directiva 2005/65/CE a Parlamentului European și a Consiliului din 26 octombrie 2005 privind consolidarea "
         "securității portuareText cu relevanță pentru SEE.", "Consolidarea securității portuare"),
        # Conectorii compuși se scot întregi, fără să lase niciodată în urmă "de modificare" sau ", precum".
        ("Directiva 2008/105/CE a Parlamentului European și a Consiliului din 16 decembrie 2008 privind standardele de "
         "calitate a mediului în domeniul apei, de modificare și de abrogare a Directivelor 82/176/CEE",
         "Standardele de calitate a mediului în domeniul apei"),
        ("Directiva (UE) 2025/2647 a Parlamentului European și a Consiliului din 16 decembrie 2025 de modificare a "
         "Directivei 2013/11/UE privind soluționarea alternativă a litigiilor în materie de consum, precum și a "
         "Directivelor (UE) 2015/2302", "Modificarea Directivei 2013/11/UE privind soluționarea alternativă a litigiilor "
         "în materie de consum, precum și a Directivelor (UE) 2015/2302"),
        # Un act de modificare păstrează fiecare act pe care îl modifică (2024/1438 modifică patru) și tot obiectul lui când
        # schimbă un al doilea act (2026/2250); ce abrogă se scoate.
        ("Directiva (UE) 2024/1438 a Parlamentului European și a Consiliului din 14 mai 2024 de modificare a Directivei "
         "2001/110/CE a Consiliului privind mierea și a Directivei 2001/114/CE a Consiliului privind anumite tipuri de lapte",
         "Modificarea Directivei 2001/110/CE a Consiliului privind mierea și a Directivei 2001/114/CE a Consiliului privind "
         "anumite tipuri de lapte"),
        ("Directiva de punere în aplicare (UE) 2026/2250 a Comisiei din 12 octombrie 2026 de modificare a Directivei de "
         "punere în aplicare 2014/21/UE a Comisiei în ceea ce privește producția de cartofi și a anexei III la Directiva "
         "2002/56/CE a Consiliului în ceea ce privește cerințele de etichetare",
         "Modificarea Directivei de punere în aplicare 2014/21/UE a Comisiei în ceea ce privește producția de cartofi și "
         "a anexei III la Directiva 2002/56/CE a Consiliului în ceea ce privește cerințele de etichetare"),
        # ... și când clarifică sau simplifică și alte dispoziții (2026/2610).
        ("Directiva (UE) 2026/2610 a Parlamentului European și a Consiliului din 25 noiembrie 2026 de modificare a "
         "Directivei 1999/62/CE în ceea ce privește variația taxelor pentru vehiculele grele în funcție de emisiile lor "
         "de CO2 și de clarificare și simplificare a anumitor dispoziții (Text cu relevanță pentru SEE)",
         "Modificarea Directivei 1999/62/CE în ceea ce privește variația taxelor pentru vehiculele grele în funcție de "
         "emisiile lor de CO2 și de clarificare și simplificare a anumitor dispoziții"),
        ("Directiva (UE) 2030/1 a Parlamentului European și a Consiliului din 1 ianuarie 2030 de modificare a Directivei "
         "2000/1/CE în ceea ce privește taxele și de simplificare a procedurilor",
         "Modificarea Directivei 2000/1/CE în ceea ce privește taxele și de simplificare a procedurilor"),
        ("Directiva (UE) 2023/2673 a Parlamentului European și a Consiliului din 22 noiembrie 2023 de modificare a "
         "Directivei 2011/83/UE în ceea ce privește contractele de servicii financiare încheiate la distanță și de "
         "abrogare a Directivei 2002/65/CE", "Contractele de servicii financiare încheiate la distanță"),
        # "în ceea ce privește" numește numai un act de modificare; în rest ține de obiect.
        ("Directiva 2000/78/CE a Consiliului din 27 noiembrie 2000 de creare a unui cadru general în favoarea egalității "
         "de tratament în ceea ce privește încadrarea în muncă și ocuparea forței de muncă",
         "Crearea unui cadru general în favoarea egalității de tratament în ceea ce privește încadrarea în muncă și "
         "ocuparea forței de muncă"),
    ],
)
def test_short_name_from_official_title(title, short):
    assert cellar.short_name(title) == short


def test_uncurated_directive_has_no_summary_and_labels_extra_dates(raw):
    d = make_directive(None, raw, DAY, "32023L2225")
    assert d.summary is None
    assert d.short_name_derived
    assert d.short_name_ro == "Contractele de credit de consum"
    assert d.main_deadline == date(2025, 11, 20)
    assert [o.label_ro for o in d.other_dates] == [content.UNEXPLAINED_DATE]
    assert d.other_dates[0].sources


def _themis_records(number, lang, types):
    return {"records": [{
        "infringementNumber": number, "memberState": "România" if lang == "ro" else "Romania",
        "title": "t", "activeInfringementCase": "Da", "nonCommunicationCase": "Da",
        "caseType": "Necomunicarea măsurilor de transpunere a directivelor" if lang == "ro"
        else "Non-communication of transposition measures for directives",
        "decisions": [{"decisionDate": f"{i + 1:02d}/01/2021", "decisionType": t} for i, t in enumerate(types)],
    }]}


def test_withdrawn_referral_returns_to_previous_stage():
    en = ["Formal notice Art. 258 TFEU", "Reasoned opinion Art. 258 TFEU", "Referral to Court Art. 258 TFEU",
          "Withdrawal from the Court"]
    ro = ["Punere în întârziere", "Aviz motivat", "Sesizarea Curții", "Retragere"]
    # O retragere fără o sesizare înaintea ei (FI INFR(1998)4811) nu retrage nicio sesizare.
    early = themis.parse_cases(_themis_records("INFR(2020)0003", "ro", ro[:2] + ro[3:]),
                               _themis_records("INFR(2020)0003", "en", en[:2] + en[3:]))[0]
    assert [d.withdraws_referral for d in early.decisions] == [False, False, False]
    assert early.stage == Stage.reasoned_opinion
    case = themis.parse_cases(_themis_records("INFR(2020)0001", "ro", ro), _themis_records("INFR(2020)0001", "en", en))[0]
    assert [d.stage for d in case.decisions][-2:] == [Stage.referred, Stage.reasoned_opinion]
    assert case.stage == Stage.reasoned_opinion
    assert [d.withdraws_referral for d in case.decisions] == [False, False, False, True]
    assert [d.type_en for d in case.decisions] == en  # tipul englezesc, cuvânt cu cuvânt (id-ul din flux.xml)


def test_withdrawn_art_260_referral_stays_at_fines_and_is_not_pending(raw, statuses):
    # Nu apare în registru la 2026-11-01 (fiecare sesizare după art. 260 de acolo s-a încheiat cu clasarea), dar e posibil:
    # retragerea lasă procedura la stadiul scrisorii după art. 260, iar sesizarea nu mai este în curs.
    en = ["Formal notice Art. 258 TFEU", "Referral to Court Art. 258 TFEU", "Formal notice Art. 260 TFEU",
          "Referral to Court Art. 260 TFEU", "Withdrawal from the Court"]
    ro = ["Punere în întârziere", "Sesizarea Curții", "Punere în întârziere, art. 260", "Sesizarea Curții, art. 260",
          "Retragere"]
    parsed = themis.parse_cases(_themis_records("INFR(2020)0002", "ro", ro), _themis_records("INFR(2020)0002", "en", en))[0]
    assert [d.stage for d in parsed.decisions][-3:] == [Stage.fines] * 3
    assert parsed.decisions[-1].withdraws_referral

    report, case = _sanctions_report(raw, statuses)
    ro_status = next(s for s in report.statuses if s.country == "RO")
    for decisions, pending in [(parsed.decisions[:-1], ["INFR(2020)0002"]), (parsed.decisions, [])]:
        other = case.model_copy(deep=True, update={"number": "INFR(2020)0002", "decisions": decisions})
        st = ro_status.model_copy(update={"cases": [case, other]})
        rep = report.model_copy(update={"statuses": [st if s.country == "RO" else s for s in report.statuses]})
        ctx = build.sanctions_context([rep], {}, _sanctions(case))
        assert [p["date"] for p in ctx["pending"]] == [date(2021, 1, 4)] * len(pending)


def test_closed_case_opened_before_main_deadline_does_not_set_stage(raw):
    d = make_directive(ENTRY, raw, DAY)
    old = Case(number="OLD", country="RO", title="t", active=False, kind=CaseKind.non_communication, kind_ro="x",
               decisions=[Decision(date=date(2006, 3, 1), stage=Stage.case_closed, label_ro="x")])
    ro = next(s for s in all_statuses(d, [], [old], DAY) if s.country == "RO")
    assert ro.stage == Stage.due_no_action and ro.stage_kind is None
    assert [c.number for c in ro.cases] == ["OLD"]  # încă în istoric


def test_open_case_of_any_type_or_age_sets_stage(raw):
    # Recenzia din 2026-10-07: 2019/1158 arăta BE și IE „fără procedură”, deși Comisia sesizase Curtea,
    # fiindcă procedura lor e anterioară termenului principal. Iar o directivă transpusă la timp poate fi vizată
    # ani mai târziu de o procedură pentru transpunere neconformă (decizia proprietarului din 2026-10-07).
    d = make_directive(ENTRY, raw, DAY)

    def case(n, kind, active, stage, day):
        return Case(number=n, country="RO", title="t", active=active, kind=kind, kind_ro="x",
                    decisions=[Decision(date=day, stage=stage, label_ro="x")])

    early = case("EARLY", CaseKind.non_communication, True, Stage.referred, date(2006, 3, 1))
    ro = next(s for s in all_statuses(d, [], [early], DAY) if s.country == "RO")
    assert ro.stage == Stage.referred
    cases = [
        case("NC", CaseKind.non_communication, False, Stage.case_closed, date(2026, 1, 20)),
        case("CONF", CaseKind.non_conformity, True, Stage.reasoned_opinion, date(2026, 7, 1)),
    ]
    ro = next(s for s in all_statuses(d, [], cases, DAY) if s.country == "RO")
    assert (ro.stage, ro.stage_kind, ro.stage_date) == (Stage.reasoned_opinion, CaseKind.non_conformity, date(2026, 7, 1))
    assert [c.number for c in ro.cases] == ["NC", "CONF"]


def test_case_type_and_court_reference_are_kept():
    # INFR(2024)4004: Directiva privind întârzierea plăților, aplicare greșită, Curtea sesizată la 8.07.2026, cauza C-1018/26.
    def rec(lang):
        en = lang == "en"
        return {"records": [{
            "infringementNumber": "INFR(2024)4004", "memberState": "Romania" if en else "România",
            "title": "t", "activeInfringementCase": "Yes" if en else "Da", "nonCommunicationCase": "No" if en else "Nu",
            "caseType": "Bad application of directives" if en else "Aplicarea greșită a directivelor",
            "decisions": [
                {"decisionDate": "24/04/2024", "decisionType": "Formal notice Art. 258 TFEU" if en else "Punere în întârziere"},
                {"decisionDate": "8/07/2026", "decisionType": "Referral to Court Art. 258 TFEU" if en else "Sesizarea Curții",
                 "normalCuriaReference": "C-1018/26",
                 "normalCuriaReferenceURL": "https://curia.europa.eu/juris/liste.jsf?num=C-1018/26"},
            ],
        }]}
    rec_ro = rec("ro")
    rec_ro["records"][0]["activeInfringementCase"] = "Da"
    case = themis.parse_cases(rec_ro, rec("en"))[0]
    assert (case.kind, case.kind_ro, case.stage) == (CaseKind.bad_application, "Aplicarea greșită a directivelor", Stage.referred)
    assert case.decisions[-1].court_case == "C-1018/26"


def test_unknown_case_type_fails():
    with pytest.raises(ValueError, match="tip de procedură a Comisiei necunoscut"):
        themis.case_kind("Something new")


def test_compare_with_majority(raw, statuses):
    from pipeline.models import DirectiveReport
    d = make_directive(ENTRY, raw, DAY)
    report = DirectiveReport(directive=d, retrieved=DAY, statuses=list(statuses.values()))
    # CCD2: 16 din 27 la aviz motivat, România de asemenea.
    assert build.compare_with_majority(report) == "same"
    ahead = [s.model_copy(update={"stage": Stage.due_no_action}) if s.country == "RO" else s for s in statuses.values()]
    assert build.compare_with_majority(report.model_copy(update={"statuses": ahead})) == "ahead"



@pytest.mark.parametrize("n, text", [(0, "0 state"), (1, "1 stat"), (7, "7 state"), (26, "26 de state"), (143, "143 de directive")])
def test_cate(n, text):
    noun = ("directivă", "directive") if "directive" in text else ("stat", "state")
    assert build.cate(n, *noun) == text


def test_no_new_measure_declaration_is_not_a_measure():
    row = {"m": "m1", "country": "http://publications.europa.eu/resource/authority/country/ROU",
           "celex7": "72013L0044ROU_1", "title": "EM estime MNE non nécessaire - MS does not consider NEM necessary."}
    act = {**row, "m": "m2", "celex7": "72013L0044ROU_2", "title": "Legea nr. 1/2020 privind ceva"}
    raw = _sparql([row, act])
    assert [m.celex for m in cellar.parse_measures(raw)] == ["72013L0044ROU_2"]
    assert cellar.no_new_measure_declarations(raw) == [("ROU", "72013L0044ROU_1")]


def test_contact_data_is_not_published():
    # Cum le înregistrează Cellar (verificat la 2026-10-31): o fișă de contact la 2005/36, o căsuță de e-mail la 2010/63. Date fictive.
    card = {"m": "m1", "country": "http://publications.europa.eu/resource/authority/country/LUX",
            "celex7": "72005L0036LUX_1",
            "title": "Monsieur Jean Exemple\nMinistère de l'Exemple\n1, rue X\nL-1000 Luxembourg\nTel. : 00352 1234\nE-mail : jean.exemple@example.lu"}
    note = {**card, "m": "m2", "country": "http://publications.europa.eu/resource/authority/country/EST",
            "celex7": "72010L0063EST_1", "title": "Information on penalties. Also sent by e-mail: env-x@ec.europa.eu"}
    act = {**card, "m": "m3", "celex7": "72005L0036LUX_2", "title": "Loi du 28 octobre 2016"}
    raw = _sparql([card, note, act])
    titles = {m.celex: m.title for m in cellar.parse_measures(raw)}
    assert titles == {
        "72005L0036LUX_1": cellar.CONTACT_CARD,
        "72010L0063EST_1": "Information on penalties. Also sent by e-mail: [adresă de e-mail omisă]",
        "72005L0036LUX_2": "Loi du 28 octobre 2016"}
    assert cellar.contact_data_redactions(raw) == [("EST", "72010L0063EST_1"), ("LUX", "72005L0036LUX_1")]


def test_placeholder_dates_are_dropped():
    # Cellar înregistrează 1001-01-01 ca dată de transpunere a DAC9 (32025L0872), verificat la 2026-10-05.
    p = "http://publications.europa.eu/ontology/cdm#directive_date_transposition"
    raw = _sparql([{"p": p, "o": "1001-01-01"}, {"p": p, "o": "2025-12-31"}])
    assert cellar.parse_directive(raw)["transposition_dates"] == [date(2025, 12, 31)]
    assert cellar.parse_registry(_sparql([{"celex": "32025L0872", "d": "1001-01-01"}, {"celex": "32025L0872", "d": "2025-12-31"}]), DAY) == {
        "32025L0872": [date(2025, 12, 31)]}


def test_act_recorded_twice_is_listed_once():
    one = Measure(country="RO", celex="72025L0872ROU_202600923", title="Ordonanța Guvernului nr.1/ 2026",
                  journal_number="75", journal_date=date(2026, 1, 30))
    two = one.model_copy(update={"celex": "72025L0872ROU_202600924"})
    other = one.model_copy(update={"celex": "72025L0872ROU_202601394", "title": "Ordinul ANAF nr. 218/2026", "journal_number": "141"})
    assert [(m.celex, n) for m, n in build.distinct_acts([one, two, other])] == [
        ("72025L0872ROU_202600923", 2), ("72025L0872ROU_202601394", 1)]


def test_measure_keeps_official_journal_reference():
    # Cum înregistrează Cellar Legea 232/2022 pentru Actul european privind accesibilitatea (verificat la 2026-10-05).
    row = {"m": "m1", "country": "http://publications.europa.eu/resource/authority/country/ROU",
           "celex7": "72019L0882ROU_202205041", "title": "Legea nr. 232/2022 privind cerințele de accesibilitate",
           "journal": "Monitorul Oficial al României", "journal_no": "743", "journal_date": "2022-07-25",
           "journal_pages": "2 - 16"}
    m = cellar.parse_measures(_sparql([row]))[0]
    assert (m.journal, m.journal_number, m.journal_date, m.journal_pages) == (
        "Monitorul Oficial al României", "743", date(2022, 7, 25), "2 - 16")


def test_only_external_links_open_in_new_tab():
    page = ('<a href="https://eur-lex.europa.eu/x">EUR-Lex</a> <a href="../../directiva/32023L2225/">pagina</a> '
            '<a href="#eu-h">sus</a> <a class="pill" href="http://ec.europa.eu/y">CE</a>')
    assert build.external_links_in_new_tab(page) == (
        '<a target="_blank" rel="noopener" href="https://eur-lex.europa.eu/x">EUR-Lex</a> <a href="../../directiva/32023L2225/">pagina</a> '
        '<a href="#eu-h">sus</a> <a target="_blank" rel="noopener" class="pill" href="http://ec.europa.eu/y">CE</a>')


def test_calendar_wording():
    assert build.durata(45) == "45 de zile" and build.durata(92) == "3 luni" and build.durata(430) == "1 an și 2 luni"
    dl = date(2025, 12, 31)
    assert build.relative_to_deadline(date(2026, 1, 30), dl) == "la 30 de zile după termen"
    assert build.relative_to_deadline(date(2016, 2, 26), dl) == "cu 9 ani și 10 luni înainte de termen"
    assert build.pages("00014-00016") == "14–16" and build.pages("2 - 16") == "2–16" and build.pages("110") == "110"
    assert build.split_act_title("Ordin nr. 426/2024/115/7700/2025 al ministrului agriculturii") == (
        "Ordin nr. 426/2024/115/7700/2025", "al ministrului agriculturii")
    assert build.split_act_title("Hotărâre privind ceva") == ("", "Hotărâre privind ceva")


def test_calendar_puts_romania_on_the_same_axis(raw, statuses):
    from pipeline.models import DirectiveReport
    d = make_directive(ENTRY, raw, DAY)
    ro = statuses["RO"]
    rows = build.calendar_rows(DirectiveReport(directive=d, retrieved=DAY, statuses=list(statuses.values())), ro)
    assert [r["date"] for r in rows] == sorted(r["date"] for r in rows)
    assert [r["kind"] for r in rows].count("deadline") == 1
    assert any(r["kind"] == "today" and r["date"] == DAY for r in rows)
    decisions = [x for c in ro.cases for x in c.decisions]
    assert len([r for r in rows if r["kind"] == "ce"]) == len(decisions)
    # Fiecare act românesc apare o dată: pe rândul lui, într-un grup sau numărat în rândul actelor mai vechi.
    shown = sum(1 for r in rows if r["kind"] == "ro-act" and not r["acts"]) + sum(len(r["acts"]) for r in rows if r["acts"])
    older = next((int(r["title"].split()[0]) for r in rows if r["kind"] == "ro-old"), 0)
    assert shown + older == len(build.distinct_acts(ro.measures))


def test_case_deadline_comes_from_the_commission_title():
    def case(title):
        return Case(number="INFR(2024)0201", country="RO", title=title, active=True, kind=CaseKind.non_communication,
                    kind_ro="x", decisions=[])
    assert build.case_deadline(case("Lack of transposition of Directive (EU) 2023/959 (ETS) – second transposition deadline, by Romania")) == (
        "privind al doilea termen de transpunere")
    assert build.case_deadline(case("Lack of transposition of Council Directive (EU) 2023/2226 - first deadline")) == (
        "privind primul termen de transpunere")
    assert build.case_deadline(case("Non-transposition of the Listing Act Directive by Romania")) == ""


def test_date_notes_give_type_and_article():
    # Cum adnotează Cellar 2019/1023 și 2023/2413 (verificat la 2026-10-05).
    fd = "http://publications.europa.eu/resource/authority/fd_361"
    raw = _sparql([
        {"d": "2024-07-17", "note": f"{{ADOPTION|{fd}/ADOPTION}} {{V|{fd}/V}} {{ART|{fd}/ART}} 34.1"},
        {"d": "2024-07-17", "note": f"{{APPLICATION|{fd}/APPLICATION}} {{V|{fd}/V}} {{ART|{fd}/ART}} 34.1"},
        {"d": "2025-05-21", "note": f"{{V|{fd}/V}} {{ART|{fd}/ART}} 5.1"},
        {"d": "2026-01-01", "note": f"{{APPLICATION|{fd}/APPLICATION}} {{AU+TARD|{fd}/AU%20TARD}} {{V|{fd}/V}} {{ART|{fd}/ART}} 2.1 {{ET|{fd}/ET}} 2.2"},
        {"d": "1001-01-01", "note": f"{{V|{fd}/V}} {{ART|{fd}/ART}} 2.1"},
    ])
    notes = cellar.parse_date_notes(raw)
    none = {"at_earliest": False, "recitals": [], "amended_by": [], "unparsed": [], "latest_refs": [], "earliest_refs": []}
    assert notes[date(2024, 7, 17)] == {"kinds": ["adoption", "application"], "at_latest": False, "articles": ["34.1"], **none}
    assert notes[date(2025, 5, 21)] == {"kinds": [], "at_latest": False, "articles": ["5.1"], **none}
    assert notes[date(2026, 1, 1)] == {"kinds": ["application"], "at_latest": True, "articles": ["2.1", "2.2"], **none}
    assert date(1001, 1, 1) not in notes


def test_date_notes_keep_letters_points_recitals_and_amending_acts_apart():
    # Forme din notele Cellar ale regulamentelor și ale directivelor (verificat la 2026-11-15).
    fd = "http://publications.europa.eu/resource/authority/fd_335"
    def n(code):
        return f"{{{code}|{fd}/{code}}}"
    raw = _sparql([
        {"d": "2027-01-01", "note": f"{n('V')} {n('ART')} 520a {n('ET')} 32025R1496"},  # 32013R0575
        {"d": "2026-04-30", "note": f"{n('V')} {n('ART')} 34.1a"},  # 32023R1115
        {"d": "2023-05-15", "note": f"{n('V')} {n('CONSID')} {n('PT')} 13"},  # 32022R0612
        {"d": "2024-06-30", "note": f"{n('V')} {n('ART')} 16.1 {n('PT')} (a) {n('ET')} 27.5"},
        {"d": "2022-02-02", "note": f"{n('AU+TOT')} {n('V')} {n('ART')} 7 {n('ET')} 32020R1054"},  # 32014R0165
        {"d": "2019-05-05", "note": f"{n('V')} {n('ART')} 12 {n('ET')} 32016L1919R(01)"},
        {"d": "2019-12-31", "note": f"{n('V')} {n('ART')} 71.1 PT (a)"},  # 32019L0944
        {"d": "2028-06-17", "note": f"{n('B-19.12')}"},
        {"d": "2026-08-31", "note": f"{n('V')} {n('ART')} 18.4.i {n('ET')} 20.5.d"},  # 32021R0241
        {"d": "2026-06-26", "note": f"{n('V')} {n('ART')} 58, 59"},  # 32019R2033
        {"d": "2026-01-01", "note": f"{n('V')} {n('ART')} 2.1(a)-(d)"},  # 32025R1564
        {"d": "2021-08-21", "note": f"{n('V')} {n('ART')} 11.a"},  # 32014R0165
        {"d": "2029-02-21", "note": f"{n('AU+TARD')} {n('V')} {n('ART')} 16 {n('PT')} 1"},  # 32020R1056: art. 16(1)
        {"d": "2022-01-28", "note": f"{n('AU+TOT')} {n('V')} {n('ART')} 153.4"},  # 32019R0006: rândurile nu concordă
        {"d": "2022-01-28", "note": f"{n('AU+TARD')} {n('V')} {n('ART')} 154"},
        {"d": "2030-01-01", "note": f"{n('V')} {n('ART')} 9 {n('ET')} zz-9"},
        {"d": "2030-02-01", "note": f"{n('CONSID')} 13 {n('ART')} {n('PT')} 1 {n('ANN')} 2"},  # fără oprire cu eroare; codul nou apare în raport
        {"d": "2030-03-01", "note": f"{n('ANN')} 2 AND PT 32020R1054 {n('ART')} 3"},  # nimic citit până la ART
    ])
    notes = cellar.parse_date_notes(raw)
    assert notes[date(2027, 1, 1)]["articles"] == ["520a"] and notes[date(2027, 1, 1)]["amended_by"] == ["32025R1496"]
    assert notes[date(2026, 4, 30)]["articles"] == ["34.1a"]
    assert notes[date(2023, 5, 15)]["articles"] == [] and notes[date(2023, 5, 15)]["recitals"] == ["13"]
    assert notes[date(2024, 6, 30)]["articles"] == ["16.1(a)", "27.5"]
    assert notes[date(2022, 2, 2)]["at_earliest"] and not notes[date(2022, 2, 2)]["at_latest"]
    assert notes[date(2019, 5, 5)]["articles"] == ["12"] and notes[date(2019, 5, 5)]["amended_by"] == ["32016L1919R(01)"]
    assert notes[date(2019, 12, 31)]["articles"] == ["71.1(a)"]
    assert notes[date(2028, 6, 17)]["articles"] == [] and notes[date(2028, 6, 17)]["recitals"] == []
    assert notes[date(2026, 8, 31)]["articles"] == ["18.4.i", "20.5.d"]
    assert notes[date(2026, 6, 26)]["articles"] == ["58", "59"]
    assert notes[date(2026, 1, 1)]["articles"] == ["2.1(a)-(d)"]
    assert notes[date(2021, 8, 21)]["articles"] == ["11.a"]
    assert notes[date(2029, 2, 21)]["articles"] == ["16.1"] and notes[date(2029, 2, 21)]["at_latest"]
    assert not notes[date(2022, 1, 28)]["at_latest"] and not notes[date(2022, 1, 28)]["at_earliest"]
    # rândurile care nu concordă își păstrează mențiunea, cu propriile trimiteri
    assert notes[date(2022, 1, 28)]["latest_refs"] == ["154"] and notes[date(2022, 1, 28)]["earliest_refs"] == ["153.4"]
    assert notes[date(2030, 1, 1)]["articles"] == ["9"] and notes[date(2030, 1, 1)]["unparsed"] == ["zz-9"]
    # un cod necunoscut: apare în raport, iar cuvintele de după el nu sunt citite ca trimiteri
    assert notes[date(2030, 2, 1)]["unparsed"] == ["{ANN}", "2"] and notes[date(2030, 2, 1)]["articles"] == ["1"]
    assert notes[date(2030, 2, 1)]["recitals"] == ["13"]
    assert notes[date(2030, 3, 1)]["unparsed"] == ["{ANN}", "2", "AND", "PT", "32020R1054"]
    assert notes[date(2030, 3, 1)]["articles"] == ["3"] and notes[date(2030, 3, 1)]["amended_by"] == []
    from pipeline import texts
    assert texts.article_ro("34.1a") == "art. 34 alin. (1a)"
    assert texts.article_ro("16.1(a)") == "art. 16 alin. (1) lit. (a)"
    assert texts.article_ro("3.1(g)(vii)") == "art. 3 alin. (1) lit. (g) pct. (vii)"
    assert texts.article_ro("16(1)") == "art. 16 pct. 1"  # un punct scris între paranteze
    assert texts.article_ro("11.a") == "art. 11.a"
    assert texts.article_ro("18.4.i") == "art. 18 alin. (4) lit. (i)"
    assert texts.article_ro("2.1(a)-(d)") == "art. 2 alin. (1) lit. (a)-(d)"


def test_quote_is_the_sentence_that_sets_the_date():
    import xml.etree.ElementTree as ET
    from pipeline import texts
    root = ET.fromstring(
        '<html><body><div id="art_5"><div id="005.001"><p>(1) Statele membre asigură intrarea în vigoare a actelor '
        'necesare pentru a se conforma prezentei directive până la 21 mai 2025. Prin derogare de la primul paragraf, '
        'statele membre asigură până la 1 iulie 2024 intrarea în vigoare a actelor necesare pentru articolul 15e.</p>'
        '</div></div></body></html>'
    )
    assert texts.quote(root, "5.1", date(2024, 7, 1)) == (
        "Prin derogare de la primul paragraf, statele membre asigură până la 1 iulie 2024 intrarea în vigoare "
        "a actelor necesare pentru articolul 15e.", "5.1")
    assert texts.quote(root, "5.1", date(2025, 5, 21))[0].startswith("(1) Statele membre")
    assert texts.quote(root, "5.1", date(2024, 1, 1)) is None  # nu e scrisă acolo: niciun citat, niciodată o presupunere
    assert texts.quote(root, "7", date(2024, 7, 1)) is None
    # un punct se citează din alineatul lui; un alineat inserat ("5.1a") nu este în textul original
    assert texts.quote(root, "5.1(b)", date(2024, 7, 1))[0].startswith("Prin derogare")
    assert texts.quote(root, "5.1a", date(2024, 7, 1)) is None
    assert texts.article_ro("5.1") == "art. 5 alin. (1)" and texts.article_ro("26") == "art. 26"


def test_default_deadline_skips_application_only_dates():
    dates = [date(2023, 12, 31), date(2024, 1, 1), date(2024, 6, 30)]
    notes = {date(2024, 1, 1): {"kinds": ["application"]}, date(2024, 6, 30): {"kinds": ["adoption"]}}
    assert cellar.default_deadline(dates, DAY) == date(2024, 1, 1)
    assert cellar.default_deadline(dates, DAY, notes) == date(2024, 6, 30)
    only_application = {date(2024, 1, 1): {"kinds": ["application"]}}
    assert cellar.default_deadline([date(2024, 1, 1)], DAY, only_application) == date(2024, 1, 1)  # varianta de rezervă


def test_main_deadline_override_needs_reason_and_source():
    entry = {"celex": "32019L0882", "main_deadline": date(2022, 6, 28)}
    with pytest.raises(ValueError, match="nu corectează nimic"):
        content.check_entry(entry)
    entry["main_deadline_reason"] = "termenul de adoptare (art. 31 alin. (1))"
    content.check_entry(entry)
    with pytest.raises(ValueError, match="main_deadline_source, checked"):
        content.main_deadline_note(entry)
    entry |= {"main_deadline_source": {"label": "EUR-Lex", "url": "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32019L0882"},
              "checked": date(2026, 10, 5)}
    note = content.main_deadline_note(entry)
    assert note.date == date(2022, 6, 28) and note.sources[0].retrieved == date(2026, 10, 5)


def test_application_dates_alone_do_not_bring_a_directive_in():
    # 2019/879: adoptare până la 28.12.2020; o dispoziție se aplică de la 1.1.2024. 2023/959 are un termen de adoptare a legilor naționale în 2024.
    registry = {"32019L0879": [date(2020, 12, 28), date(2024, 1, 1)],
                "32023L0959": [date(2023, 12, 31), date(2024, 1, 1), date(2024, 6, 30)],
                "32023L2225": [date(2025, 11, 20)]}
    notes = {"32019L0879": {date(2024, 1, 1): {"kinds": ["application"]}},
             "32023L0959": {date(2024, 1, 1): {"kinds": ["application"]}, date(2024, 6, 30): {"kinds": ["adoption"]}}}
    assert cellar.tracked(registry, notes, DAY) == ["32023L0959", "32023L2225"]


def test_quote_drops_the_heading_and_marks_skipped_sentences():
    # 2011/7 art. 12: data este la alin. (1) și (4); titlul și alin. (2)-(3) nu se citează.
    import xml.etree.ElementTree as ET
    from pipeline import texts
    root = ET.fromstring(
        '<html><body><div id="art_12"><p class="oj-ti-art">Articolul 12</p><div><p class="oj-sti-art">Transpunere</p></div>'
        '<div id="012.001"><p>(1) Statele membre adoptă actele până la 16 martie 2013. Ele comunică textele Comisiei.</p></div>\n'
        '<div id="012.004"><p>(4) Statele membre decid dacă exclud contractele încheiate înainte de 16 martie 2013.</p></div>'
        '</div></body></html>'
    )
    assert texts.quote(root, "12", date(2013, 3, 16)) == (
        "(1) Statele membre adoptă actele până la 16 martie 2013. […] (4) Statele membre decid dacă exclud "
        "contractele încheiate înainte de 16 martie 2013.", "12")


def test_partial_dates_are_labelled_next_to_a_deadline_correction():
    entry = {"celex": "32024L1275", "main_deadline": date(2026, 5, 29), "checked": date(2026, 11, 1),
             "main_deadline_reason": "termenul de adoptare",
             "other_dates": {date(2025, 1, 1): {"label": "termen pentru art. 17 alin. (15)",
                                                 "source": {"label": "EUR-Lex", "url": "https://eur-lex.europa.eu/"}}}}
    record = {"label": "EUR-Lex", "url": "https://eur-lex.europa.eu/", "retrieved": date(2026, 10, 31)}
    out = content.other_dates(entry, [date(2025, 1, 1), date(2026, 5, 29), date(2027, 1, 1)], date(2026, 5, 29), record)
    assert [(o.date, o.label_ro) for o in out] == [
        (date(2025, 1, 1), "termen pentru art. 17 alin. (15)"), (date(2027, 1, 1), content.UNEXPLAINED_DATE)]
    assert out[0].sources[0].retrieved == date(2026, 11, 1)


def test_cases_filed_under_the_wrong_directive_move():
    from pipeline.run import refile_cases
    rec = lambda n: {"infringementNumber": n}  # noqa: E731
    raw = {
        "31991L0031": {lang: {"totalRows": 2, "records": [rec("A"), rec("B")]} for lang in ("themis_ro", "themis_en")},
        "31999L0031": {lang: {"totalRows": 1, "records": [rec("C")]} for lang in ("themis_ro", "themis_en")},
    }
    entries = {"31999L0031": {"cases_from": {"31991L0031": ["A"]}}}
    assert refile_cases(raw, entries) == {"31999L0031": {"A": "31991L0031"}}
    assert [r["infringementNumber"] for r in raw["31999L0031"]["themis_ro"]["records"]] == ["C", "A"]
    assert raw["31991L0031"]["themis_en"]["totalRows"] == 1
    assert refile_cases(raw, entries) == {}  # deja unde îi e locul: nimic de mutat
    with pytest.raises(ValueError, match="la niciuna dintre cele două"):
        refile_cases(raw, {"31999L0031": {"cases_from": {"31991L0031": ["Z"]}}})


def test_cases_filed_under_one_wrong_directive_move_to_two():
    from pipeline.run import refile_cases
    rec = lambda n: {"infringementNumber": n}  # noqa: E731
    raw = {
        celex: {lang: {"totalRows": len(ns), "records": [rec(n) for n in ns]} for lang in ("themis_ro", "themis_en")}
        for celex, ns in {"31991L0031": ["A", "B"], "31999L0031": ["C"], "32015L2193": ["D"]}.items()
    }
    entries = {"31999L0031": {"cases_from": {"31991L0031": ["A"]}}, "32015L2193": {"cases_from": {"31991L0031": ["B"]}}}
    assert refile_cases(raw, entries) == {"31999L0031": {"A": "31991L0031"}, "32015L2193": {"B": "31991L0031"}}
    for lang in ("themis_ro", "themis_en"):
        assert raw["31991L0031"][lang] == {"totalRows": 0, "records": []}
        assert [r["infringementNumber"] for r in raw["32015L2193"][lang]["records"]] == ["D", "B"]
    del raw["32015L2193"]
    with pytest.raises(ValueError, match="nu mai este urmărită"):
        refile_cases(raw, entries)


def test_quote_follows_the_cited_paragraph_to_the_named_article():
    # 2023/1791: art. 36 alin. (1) trimite la „datele menționate la” art. 12 alin. (1); 15 mai 2024 e scris acolo.
    import xml.etree.ElementTree as ET
    from pipeline import texts
    root = ET.fromstring(
        '<html><body>'
        '<div id="art_12"><div id="012.001"><p>(1) Până la 15 mai 2024 și ulterior în fiecare an, statele membre '
        'solicită operatorilor centrelor de date să publice informațiile.</p></div></div>'
        '<div id="art_20"><div id="020.002"><p>(2) Până la 15 mai 2024, Comisia publică orientări.</p></div></div>'
        '<div id="art_36"><div id="036.001"><p>(1) Statele membre asigură intrarea în vigoare a actelor necesare '
        'pentru a se conforma articolului 12 alineatul (1) până la datele menționate la articolele respective.</p></div></div>'
        '</body></html>'
    )
    q = texts.quote(root, "36.1", date(2024, 5, 15))
    assert q == ("(1) Până la 15 mai 2024 și ulterior în fiecare an, statele membre solicită operatorilor centrelor "
                 "de date să publice informațiile.", "12.1")  # art. 20 nu este numit în art. 36 alin. (1)


def _home_report(raw, statuses):
    from pipeline.models import DirectiveReport
    d = make_directive(ENTRY, raw, DAY)
    return DirectiveReport(directive=d, retrieved=DAY, statuses=list(statuses.values()))


def future_report(report, kinds=(("adoption",), ("application",)), quotes=None, days=(date(2026, 11, 20), date(2027, 11, 20)), retrieved=DAY):
    """O fișă cu termenul principal în viitor și fără proceduri, cu notele EUR-Lex date (D-034)."""
    from pipeline.models import Source, TranspositionDate
    d = report.directive
    quotes = quotes or ("(1) Statele membre adoptă și publică, până la 20 noiembrie 2026, actele necesare.",
                        "Statele membre aplică dispozițiile respective de la 20 noiembrie 2027.")
    record = Source(label="EUR-Lex, nota datei", url=f"https://eur-lex.europa.eu/legal-content/RO/ALL/?uri=CELEX:{d.celex}", retrieved=retrieved)
    text = Source(label="EUR-Lex, textul directivei", url=build.eurlex_text(d.celex), retrieved=retrieved)
    notes = [TranspositionDate(date=x, kinds=list(k), articles=["48.1"], quote=q, sources=[record, *([text] if q else [])])
             for x, k, q in zip(days, kinds, quotes, strict=True)]
    d = d.model_copy(update={"main_deadline": days[0], "main_deadline_note": None, "transposition_dates": list(days),
                             "transposition_notes": notes, "other_dates": [], "milestones": []})
    return report.model_copy(update={"directive": d, "retrieved": retrieved, "statuses": all_statuses(d, [], [], retrieved)})


def test_quick_dates_name_adoption_and_application_only_when_the_directive_does(raw, statuses):
    """D-034: sub stadiul României, numai cât termenul principal e în viitor. Adoptarea și aplicarea apar separat numai cu
    exact două date, de feluri explicite, și cu fraza care spune că toate legile se aplică de atunci; altfel, termenul."""
    report = _home_report(raw, statuses)

    def rows(**kw):
        r = future_report(report, **kw)
        return [(x["label"], x["prefix"], x["date"]) for x in build.quick_dates(r, next(s for s in r.statuses if s.country == "RO"))]
    first, later = date(2026, 11, 20), date(2027, 11, 20)
    both = [("Adoptarea legilor naționale", "până la", first), ("Aplicarea legilor naționale", "de la", later)]
    one = [("Termen pentru legile naționale", "", first)]
    assert rows() == both
    adopted = "Statele membre adoptă și publică, până la 20 noiembrie 2026, actele necesare."
    for said in ("(2) Statele membre aplică aceste acte începând cu 20 noiembrie 2027.",
                 "Statele membre aplică respectivele dispoziții\u00a0începând cu 20 noiembrie 2027."):
        assert rows(quotes=(adopted, said)) == both, said
    for said in ("Statele membre aplică dispozițiile respective până la 20 noiembrie 2027.",  # 2026/2383
                 "Statele membre aplică dispozițiile respective de la 20 noiembrie 2027, cu excepția dispozițiilor necesare pentru articolul 16.",  # 2024/1760
                 "Începând cu 20 noiembrie 2027, statele membre aplică măsurile necesare pentru a se conforma:",  # 2026/2610
                 "Statele membre aplică dispozițiile respective de la 21 noiembrie 2027.", None):
        assert rows(quotes=(adopted, said)) == one, said
    assert rows(quotes=(adopted[:-1] + ", cu excepția articolului 3.", "Statele membre aplică dispozițiile respective de la 20 noiembrie 2027.")) == one
    for kinds in [((), ("application",)), (("adoption", "application"), ("application",)), (("adoption",), ("adoption",)),
                  (("adoption",), ()), (("adoption",), ("adoption", "application"))]:
        assert rows(kinds=kinds) == one, kinds
    # Trei date (termene pe etape) și o aplicare dinaintea termenului principal: numai termenul.
    fine = "Statele membre aplică dispozițiile respective de la 20 noiembrie 2027."
    assert rows(days=(first, later, date(2028, 11, 20)), kinds=(("adoption",), ("application",), ("application",)), quotes=(adopted, fine, fine)) == one
    assert rows(days=(first, date(2026, 10, 20)), quotes=(adopted, "Statele membre aplică dispozițiile respective de la 20 octombrie 2026.")) == one
    assert rows(days=(first,), kinds=(("adoption",),), quotes=(None,)) == one
    # În ziua termenului și după ea, și cu orice procedură: nimic.
    assert rows(retrieved=first) == rows(retrieved=later) == []
    assert build.quick_dates(report, statuses["RO"]) == []


def test_quick_rows_carry_the_source_of_each_date(raw, statuses):
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    report = future_report(_home_report(raw, statuses))
    d = report.directive
    render = lambda r: build._env().get_template("directive.html").render(root="../../", **build._context(r, glossary, {}))
    html = render(report)
    quick = html.split('<div class="ro-quick is-dated">', 1)[1].split('<div class="file-layout">', 1)[0]
    adoption, application = quick.split('<div class="quick-line"><div>')[1:]
    fact = html.split("<dt>Termen principal</dt>", 1)[1].split("</div>", 1)[0]
    proof = re.search(r'<a href="([^"]+)"', fact)[1]  # aceeași sursă ca în lista de fapte
    assert f'href="{proof}"' in adoption and '<span class="sr-only"> · Adoptarea legilor naționale</span>' in adoption
    assert f'href="{build.eurlex_text(d.celex)}"' in application and '<span class="sr-only"> · Aplicarea legilor naționale</span>' in application
    assert '<time datetime="2027-11-20">20 noiembrie 2027</time>' in application and "data-volatil" not in adoption + application
    assert 'Registrul Comisiei<span data-volatil> la <time datetime="2026-10-04">04.10.2026</time></span>' in quick
    # Cu o procedură deschisă, reperul scurt de până acum.
    assert "is-dated" not in render(_home_report(raw, statuses))


def test_home_keeps_one_summary_for_each_layout(raw, statuses):
    # D-033: pe telefon rezumatul vine după panou, iar reperele la „Actualizări”; fără rezumat nu rămâne niciun titlu gol.
    ctx = build.home_context([_home_report(raw, statuses)], {})
    env = build._env()
    render = lambda **kw: env.get_template("index.html").render(root="", sanctions=None, **{**ctx, **kw})
    for auto, note in ((True, "Rezumat automat după"), (False, "Rezumat după")):
        html = render(lead_kind="deadline", lead=_deadline_lead(summary_auto=auto))
        assert _in_order(html.split('class="snapshot"', 1)[1], ['<h2 id="rezumat-title" class="kicker">Rezumat · Directiva (UE) 2024/1260</h2>',
                                '<p class="lead-abstract">Prima frază.</p>', f'<p class="lead-note">{note}', 'id="actualizari-title"',
                                'class="mobile-briefing"', 'class="feed-tabs"'])
        assert html.count('class="lead-abstract"') == html.count(f'<p class="lead-note">{note}') == 2
    assert "lead-resume" not in render(lead_kind="deadline", lead=_deadline_lead(summary=""))
    assert "lead-resume" not in render(lead_kind="overview", lead=None)


def test_home_band_counts_sum_to_the_directive_count(raw, statuses):
    ctx = build.home_context([_home_report(raw, statuses)], {})
    assert [st for st, _, _ in ctx["band"]] == build.WAFFLE_ORDER  # stadiile goale rămân: "0 la Curte" este un fapt
    assert ctx["rows"][0]["ro_peers"] == 15  # România la aviz motivat, ca alte 15 state (registru.html)
    assert sum(n for _, _, n in ctx["band"]) == ctx["n"] == 1
    assert [s["code"] for s in ctx["states"]] == build.MATRIX_ORDER and ctx["states"][0]["name"] == "România"
    assert ctx["n_more"] + ctx["n_fewer"] + ctx["n_same"] == 26


def test_json_data_cannot_close_its_script_block():
    text = str(build.json_data({"x": "<ș>&"}))
    assert text == '{"x":"\\u003cș\\u003e\\u0026"}'  # UTF-8 păstrat, blocul nu se poate închide înainte de vreme


def test_home_lead_follows_the_four_step_rule():
    """Articolul principal (redesignul Buletin civic, SPECIFICATIE.md): o decizie din ziua ediției; altfel primul termen
    din ziua ediției sau de după; altfel cea mai recentă decizie; altfel prezentarea scurtă."""
    today = date(2026, 11, 30)
    dec = lambda d: {"date": d, "case": "INFR(2026)0001"}
    dl = lambda d: {"date": d, "celex": "32024L2831"}
    assert build.home_lead([dec(today), dec(date(2026, 11, 19))], [dl(today)], today) == ("decision-today", dec(today))
    assert build.home_lead([dec(date(2026, 11, 19))], [dl(today), dl(date(2026, 12, 2))], today) == ("deadline", dl(today))
    assert build.home_lead([dec(date(2026, 11, 19))], [], today) == ("decision", dec(date(2026, 11, 19)))
    assert build.home_lead([], [], today) == ("overview", None)


def test_first_sentence_does_not_stop_at_abbreviations():
    assert build.first_sentence("Directiva stabilește reguli (art. 5). Restul.") == "Directiva stabilește reguli (art. 5)."
    assert build.first_sentence("Conform nr. 1 din anexă, statele aplică regula. Apoi altceva.") == "Conform nr. 1 din anexă, statele aplică regula."
    assert build.first_sentence("O singură frază") == "O singură frază"
    # Ramura prescurtărilor: punct urmat de literă mare, care nu încheie fraza.
    assert build.first_sentence("Se aplică lit. A din anexă. Restul.") == "Se aplică lit. A din anexă."
    assert build.first_sentence("Vezi cf. Directivei 2019/1. Restul.") == "Vezi cf. Directivei 2019/1."
    # Ghilimelele de după punct rămân în frază; „etc.” încheie fraza.
    assert build.first_sentence("Definește „serviciul.” Urmează alta.") == "Definește „serviciul.”"
    assert build.first_sentence("Include taxe, amenzi etc. Restul.") == "Include taxe, amenzi etc."
    # Un punct dintr-un citat încă deschis nu încheie fraza; o frază poate începe cu o cifră.
    assert build.first_sentence("Definește „serviciul. Public”. Urmează alta.") == "Definește „serviciul. Public”."
    assert build.first_sentence("Se aplică în 2026. 2027 este an de referință.") == "Se aplică în 2026."
    assert build.first_sentence("Limita este de max. 5 tone, de la 1 ian. 2027. Restul.") == "Limita este de max. 5 tone, de la 1 ian. 2027."
    assert build.first_sentence("Definește „serviciul. Public“. Urmează alta.") == "Definește „serviciul. Public“."
    assert build.first_sentence("Definește „serviciul.“ Urmează alta.") == "Definește „serviciul.“"
    assert build.first_sentence("Anexa citează «Legea nr. 5, cu titlul “Servicii. Condiții de acces”». Urmează alta.") == \
        "Anexa citează «Legea nr. 5, cu titlul “Servicii. Condiții de acces”»."
    # Ghilimele drepte, citat englezesc în citat românesc, inițiale, prescurtări de sume (rundele 4–5).
    assert build.first_sentence('Anexa citează "Servicii. Condiții de acces". Urmează alta.') == \
        'Anexa citează "Servicii. Condiții de acces".'
    assert build.first_sentence("Anexa citează „Titlul “Servicii. Condiții de acces” din registru”. Urmează alta.") == \
        "Anexa citează „Titlul “Servicii. Condiții de acces” din registru”."
    assert build.first_sentence("Anexa menționează un contract cu S.C. “Exemplu” S.A. din București. Urmează alta.") == \
        "Anexa menționează un contract cu S.C. “Exemplu” S.A. din București."
    assert build.first_sentence("A zis “da. Nu”. Urmează.") == "A zis “da. Nu”."
    assert build.first_sentence("Alocă 500 mil. EUR statelor. Restul.") == "Alocă 500 mil. EUR statelor."
    assert build.first_sentence("Vezi cap. III din directivă. Restul.") == "Vezi cap. III din directivă."
    # Limita cunoscută (docstring): o frază terminată chiar cu o prescurtare se unește cu următoarea, nu se taie.
    assert build.first_sentence("Termen până la 1 dec. Urmează o evaluare.") == "Termen până la 1 dec. Urmează o evaluare."


def test_home_decisions_dedupe_filter_and_sources(raw, statuses):
    from pipeline.themis import PUBLIC_CASE
    report = _home_report(raw, statuses)
    # Aceeași procedură încadrată și la o a doua directivă (CELEX mai mic, pusă a doua): fiecare decizie apare o dată,
    # sub directiva cu CELEX-ul cel mai mic, oricare ar fi ordinea rapoartelor.
    twin = report.model_copy(update={"directive": report.directive.model_copy(update={"celex": "32000L0001"})})
    ro = next(s for s in report.statuses if s.country == "RO")
    all_dates = sorted(d.date for c in ro.cases for d in c.decisions)
    until = all_dates[-1]
    out = build.home_decisions([report, twin], until)
    assert len(out) == len({(c.number, d.date, d.label_ro) for c in ro.cases for d in c.decisions})
    assert {x["celex"] for x in out} == {"32000L0001"}
    assert [x["date"] for x in out] == sorted((x["date"] for x in out), reverse=True)
    assert all(x["case_url"] == PUBLIC_CASE.format(number=x["case"]) for x in out)
    memo = {(c.number, d.date, d.label_ro): d.memo_url for c in ro.cases for d in c.decisions}
    for x in out:
        m = memo[(x["case"], x["date"], x["stage"])]
        assert (x["source"], x["source_label"]) == ((str(m), "Comunicatul Comisiei") if m else (x["case_url"], "Registrul Comisiei"))
    # În aceeași zi: stadiul cel mai avansat întâi, apoi numărul cauzei, apoi (în aceeași cauză) decizia de după.
    # Două cauze; în fiecare, avizul motivat stă înaintea a două puneri în întârziere cu etichete diferite, ca
    # severitatea să fie în ordinea inversă poziției, iar cauza și poziția să departajeze ce rămâne.
    from pipeline.models import Stage
    same_day = all_dates[0]
    base = ro.cases[0].decisions[0]
    decs = [base.model_copy(update={"date": same_day, "stage": st, "label_ro": label, "memo_url": None})
            for st, label in [(Stage.reasoned_opinion, "Aviz motivat"), (Stage.formal_notice, "Punere în întârziere"),
                              (Stage.formal_notice, "Punere în întârziere suplimentară")]]
    cases = [ro.cases[0].model_copy(update={"number": n, "decisions": decs}) for n in ("INFR(2026)0001", "INFR(2026)0002")]
    flat = report.model_copy(update={"statuses": [s.model_copy(update={"cases": cases}) if s.country == "RO" else s for s in report.statuses]})
    assert [(x["case"], x["stage"]) for x in build.home_decisions([flat], same_day)] == [
        ("INFR(2026)0002", "Aviz motivat"), ("INFR(2026)0001", "Aviz motivat"),
        ("INFR(2026)0002", "Punere în întârziere suplimentară"), ("INFR(2026)0002", "Punere în întârziere"),
        ("INFR(2026)0001", "Punere în întârziere suplimentară"), ("INFR(2026)0001", "Punere în întârziere"),
    ]
    # O decizie de după ziua datelor nu apare.
    assert all(x["date"] < until for x in build.home_decisions([report], until - timedelta(days=1)))


def test_home_deadlines_start_on_the_edition_day():
    edition = date(2026, 11, 21)
    row = lambda celex, d: {"celex": celex, "deadline": d, "number": celex[1:], "official": celex[1:], "name": celex, "area_names": ["Energie"], "relative": "x"}
    rows = [row("3b", date(2026, 12, 2)), row("3a", edition), row("3c", date(2026, 11, 20)), {**row("3d", None)}]
    out = build.home_deadlines(rows, [], edition)
    assert [x["celex"] for x in out] == ["3a", "3b"]
    assert out[0]["source"] == build.eurlex_text("3a") and out[0]["topic"] == "Energie" and not out[0]["summary_auto"]


def test_home_deadline_source_is_the_act_that_set_the_date(raw, statuses):
    # 32024L1760: termenul vine din art. 37 alin. (1), înlocuit prin Directiva (UE) 2026/470: sursa este acel text.
    from pipeline.models import Source, TranspositionDate
    report = _home_report(raw, statuses)
    day = date(2028, 7, 26)
    src = lambda url: Source(label="EUR-Lex", url=url, retrieved=DAY)
    own = report.directive.celex
    note = TranspositionDate(date=day, sources=[src(f"https://eur-lex.europa.eu/legal-content/RO/ALL/?uri=CELEX:{own}"),
                                                src("https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32026L0470")])
    amended = report.model_copy(update={"directive": report.directive.model_copy(update={"transposition_notes": [note]})})
    row = {"celex": own, "deadline": day, "number": "n", "official": "n", "name": "n", "area_names": [], "relative": "x"}
    out = build.home_deadlines([row], [amended], DAY)
    assert (out[0]["source"], out[0]["source_label"]) == (
        "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32026L0470", "Textul care stabilește data, pe EUR-Lex")
    # O notă care citează numai textul directivei înseși păstrează sursa obișnuită.
    note_own = note.model_copy(update={"sources": [src(build.eurlex_text(own))]})
    plain = report.model_copy(update={"directive": report.directive.model_copy(update={"transposition_notes": [note_own]})})
    assert build.home_deadlines([row], [plain], DAY)[0]["source"] == build.eurlex_text(own)


def test_home_deadlines_reached_are_the_past_ones_newest_first():
    edition = date(2026, 11, 21)
    row = lambda celex, d: {"celex": celex, "deadline": d, "number": celex[1:], "official": celex[1:], "name": celex, "area_names": [], "relative": "x"}
    rows = [row("3b", date(2026, 12, 2)), row("3a", edition), row("3c", date(2026, 11, 20)), row("3e", date(2025, 1, 1)), row("3d", None)]
    assert [x["celex"] for x in build.home_deadlines(rows, [], edition, reached=True)] == ["3a", "3c", "3e"]


def test_feed_is_valid_atom_with_sources_and_stable_ids(raw, statuses, monkeypatch):
    """flux.xml: Atom valid, cele mai noi intrări primele, fiecare cu pagina directivei, sursa oficială și un id care
    nu depinde de SITE_URL și nici de formularea românească; `updated` al fluxului este ziua datelor."""
    import xml.etree.ElementTree as ET
    from pipeline.models import Stage
    from pipeline.themis import PUBLIC_CASE
    A = "{http://www.w3.org/2005/Atom}"
    report = _home_report(raw, statuses)
    decisions = build.home_decisions([report], report.retrieved)
    assert decisions  # fixture-ul are decizii ale României
    monkeypatch.setattr(build, "SITE_URL", "https://exemplu.test/sub")
    entries = build.feed_entries([report], {})
    root = ET.fromstring(build.render_feed(entries, report.retrieved))
    assert root.tag == f"{A}feed" and root.get("{http://www.w3.org/XML/1998/namespace}lang") == "ro"
    assert root.find(f"{A}link[@rel='self']").get("href") == "https://exemplu.test/sub/flux.xml"
    assert root.find(f"{A}updated").text == f"{report.retrieved.isoformat()}T00:00:00Z"
    items = root.findall(f"{A}entry")
    assert 0 < len(items) <= build.FEED_ENTRIES and len(items) == len(entries)
    days = [e.find(f"{A}updated").text for e in items]
    assert days == sorted(days, reverse=True) and days == [e.find(f"{A}published").text for e in items]
    ids = [e.find(f"{A}id").text for e in items]
    assert len(set(ids)) == len(ids) and all(i.startswith("tag:stadiulazi.ro,2026-12:") for i in ids)
    for e in items:
        assert e.find(f"{A}title").text and e.find(f"{A}link").get("href") == f"https://exemplu.test/sub/directiva/{report.directive.celex}/"
        assert e.find(f"{A}content").get("type") == "html" and "<p>Sursa " in e.find(f"{A}content").text
    # Cea mai nouă decizie: fraza de citat, apoi sursa (comunicatul, dacă există, și fișa cauzei din registru).
    d = decisions[0]
    first = next(e for e in entries if ":decizie/" in e["id"])
    assert first["title"] == f"{build.decision_title(d['stage'])}: {d['name']}"
    assert build.decision_title("Referral to Court Art. 258-260(3) TFEU Deferral (formularea Comisiei, în engleză)") == \
        "Referral to Court Art. 258-260(3) TFEU Deferral (formularea Comisiei, în engleză)"
    assert build.decision_title("Aviz motivat, art. 258-260 alineatul (3) din TFUE") == "Aviz motivat"
    assert f"Comisia Europeană a adoptat următoarea decizie în procedura {d['case']} împotriva României: {build.escape(d['stage'])}." in first["html"]
    assert f"Directiva urmărită: Directiva {build.escape(d['official'])}." in first["html"]
    assert f'href="{build.escape(PUBLIC_CASE.format(number=d["case"]))}"' in first["html"]
    assert "Sursa deciziei" in first["html"] and ("Rezumat" not in first["html"] or first["html"].index("Sursa deciziei") < first["html"].index("Rezumat"))
    # O decizie care nu e trecerea într-un stadiu (desistarea lasă stadiul la „Aviz motivat”) își păstrează formularea.
    # Id-ul vine din tipul englezesc al deciziei: nu se schimbă când se completează traducerea sau când stadiul se
    # recalculează (o decizie mai veche adăugată târziu).
    ro = next(s for s in report.statuses if s.country == "RO")
    base = ro.cases[0].decisions[0].model_copy(update={"date": report.retrieved, "stage": Stage.reasoned_opinion, "memo_url": None})
    desist = base.model_copy(update={"label_ro": "Desistare, art. 258 TFUE", "type_en": "Withdrawal, art. 258 TFEU"})
    opinion = base.model_copy(update={"label_ro": "Aviz motivat, art. 258 TFUE", "type_en": "Reasoned opinion, art. 258 TFEU"})

    def feed_for(*decs):
        case = ro.cases[0].model_copy(update={"decisions": [*ro.cases[0].decisions, *decs]})
        r = report.model_copy(update={"statuses": [s.model_copy(update={"cases": [case]}) if s.country == "RO" else s for s in report.statuses]})
        return {x["title"].split(":")[0]: x["id"] for x in build.feed_entries([r], {}) if x["date"] == report.retrieved}

    both = feed_for(desist, opinion)
    assert set(both) == {"Desistare", "Aviz motivat"} and both["Desistare"].endswith("/withdrawal-art-258-tfeu")
    untranslated = desist.model_copy(update={"stage": Stage.formal_notice, "label_ro": "Withdrawal (formularea Comisiei, în engleză)"})
    assert feed_for(untranslated, opinion)["Withdrawal (formularea Comisiei, în engleză)"] == both["Desistare"]
    # Același tip englezesc, altă formulare, în aceeași cauză și zi: o singură intrare, cu id-ul de dinainte, oricare ar
    # fi locul în care registrul pune decizia nouă; mențiunea „+ Press release” nu schimbă id-ul.
    extra = opinion.model_copy(update={"label_ro": "Aviz motivat suplimentar", "type_en": "Reasoned opinion, art. 258 TFEU + Press release"})
    for order in ((opinion, extra), (extra, opinion)):
        merged = feed_for(*order)
        assert list(merged.values()) == [both["Aviz motivat"]]
    one = build.feed_entries([report.model_copy(update={"statuses": [
        s.model_copy(update={"cases": [ro.cases[0].model_copy(update={"decisions": [*ro.cases[0].decisions, opinion, extra]})]})
        if s.country == "RO" else s for s in report.statuses]})], {})[0]
    assert "următoarele decizii" in one["html"] and "Aviz motivat, art. 258 TFUE; Aviz motivat suplimentar" in one["html"]
    assert one["title"].startswith("Decizii ale Comisiei: ") and "Sursele deciziilor: " in one["html"]
    assert build.decision_type("Additional reasoned opinion Article 258 + 260(3) TFEU + Press release") == \
        "Additional reasoned opinion Article 258 + 260(3) TFEU"
    # O decizie fără tipul englezesc (raport vechi) nu primește un id de rezervă: nu intră în flux.
    assert feed_for(opinion.model_copy(update={"type_en": ""})) == {}
    # Același flux, construit pentru altă adresă, are aceleași id-uri.
    monkeypatch.setattr(build, "SITE_URL", "https://stadiulazi.ro")
    assert [e["id"] for e in build.feed_entries([report], {})] == ids
    # Un text cu „<” și „&” rămâne text, escapat de două ori (o dată în HTML, o dată în XML).
    odd = [{**entries[0], "title": "A & B <i>", "html": "<p>x &amp; y</p>"}]
    back = ET.fromstring(build.render_feed(odd, report.retrieved)).find(f"{A}entry")
    assert back.find(f"{A}title").text == "A & B <i>" and back.find(f"{A}content").text == "<p>x &amp; y</p>"


def _lead_story(env, ctx, **kw):
    html = env.get_template("index.html").render(root="", sanctions=None, **{**ctx, **kw})
    return html.split('class="lead-story', 1)[1].split("</article>", 1)[0]


def _in_order(text, parts):
    pos = [text.index(x) for x in parts]
    return pos == sorted(pos)


LSU = "https://eur-lex.europa.eu/legal-content/RO/LSU/?uri=CELEX:32024L1260"


def _deadline_lead(**kw):
    return {"date": DAY, "celex": "32024L1260", "number": "2024/1260", "official": "(UE) 2024/1260", "name": "Confiscarea activelor", "topic": "Justiție",
            "relative": "azi", "summary": "Prima frază.", "summary_auto": True, "summary_source": LSU,
            "summary_source_label": "sinteza EUR-Lex", "source": build.eurlex_text("32024L1260"),
            "source_label": "Textul pe EUR-Lex", **kw}


def test_home_page_renders_every_lead_branch(raw, statuses):
    report = _home_report(raw, statuses)
    ctx = build.home_context([report], {})
    env = build._env()
    deadline = _deadline_lead()
    for kind, lead, expect in [("deadline", deadline, '<span class="lead-type kicker">Următorul termen</span>'),
                               ("decision-today", ctx["decisions"][0], '<span class="lead-type kicker">Decizie nouă</span>'),
                               ("decision", ctx["decisions"][0], '<span class="lead-type kicker">Cea mai recentă decizie</span>'),
                               ("overview", None, '<h2 id="titlu">Unde este România în raport cu directivele UE?</h2>')]:
        html = env.get_template("index.html").render(root="", sanctions=None, **{**ctx, "lead_kind": kind, "lead": lead})
        story = html.split('class="lead-story', 1)[1].split("</article>", 1)[0] if kind != "overview" else html
        assert expect in story, kind
    # D-003 (varianta B): faptul pe scurt, fișa și dovada, apoi prima frază a rezumatului cu sursa ei și nota.
    story = _lead_story(env, ctx, lead_kind="deadline", lead=deadline)
    assert _in_order(story, ['class="lead-summary">Termen principal de transpunere · Directiva (UE) 2024/1260</p>',
                             '<a class="lead-main-link" href="directiva/32024L1260/">Fișa directivei</a>',
                             f'<a class="lead-source" href="{build.eurlex_text("32024L1260")}"><span class="lead-source-text">Textul pe EUR-Lex</span></a>',
                             '<p class="lead-abstract">Prima frază.</p>',
                             f'<p class="lead-note">Rezumat automat după <a href="{LSU}">sinteza EUR-Lex</a>, '
                             'verificat de modele AI. Rezumatul nu a fost încă citit de un om.</p>'])
    # Rezumat scris de om: aceeași ordine, numai sursa, fără nota rezumatului automat.
    story = _lead_story(env, ctx, lead_kind="deadline", lead=_deadline_lead(summary_auto=False))
    assert _in_order(story, ['class="lead-source"', '<p class="lead-abstract">Prima frază.</p>',
                             f'<p class="lead-note">Rezumat după <a href="{LSU}">sinteza EUR-Lex</a>.</p>'])
    assert "verificat de modele AI" not in story
    # Fără rezumat, articolul se încheie după legături.
    story = _lead_story(env, ctx, lead_kind="deadline", lead=_deadline_lead(summary=""))
    assert "lead-abstract" not in story and "lead-note" not in story
    # Decizia: stadiul oficial, tipul procedurii, România legată de procedură, directiva; dovada este cauza din registru.
    dec = ctx["decisions"][0]
    for kind in ("decision-today", "decision"):
        story = _lead_story(env, ctx, lead_kind=kind, lead=dec)
        fact = (f'class="lead-summary">Comisia: „{dec["stage"]}”, în procedura împotriva României ({dec["kind_ro"].lower()}) · '
                f'Directiva {dec["official"]}</p>')
        assert _in_order(story, [fact, f'<a class="lead-main-link" href="directiva/{dec["celex"]}/">Fișa directivei</a>',
                                 f'<a class="lead-source" href="{escape(dec["case_url"])}"><span class="lead-source-text">Registrul Comisiei · <span class="lead-case">{dec["case"]}</span></span></a>']), kind
        assert dec["case_url"] == themis.PUBLIC_CASE.format(number=dec["case"])


def _briefing_items(env, ctx, **kw):
    html = env.get_template("index.html").render(root="", sanctions=None, **{**ctx, **kw})
    b = html.split('<section class="mobile-briefing"', 1)[1].split("</section>", 1)[0]
    assert '<ul role="list">' in b
    return re.findall(r"<li>(.*?)</li>", b, re.S)


def test_home_briefing_does_not_repeat_the_lead(raw, statuses):
    # D-003: reperul care este chiar evenimentul articolului principal păstrează eticheta și data și spune „În articolul
    # principal”, fără titlu și legătură; un reper lipsă are starea lui; identitatea e a evenimentului, nu a directivei.
    report = _home_report(raw, statuses)
    ctx = build.home_context([report], {})
    env = build._env()
    dec = ctx["decisions"][0]
    day = lambda d: f'<time datetime="{d.isoformat()}" title="{build.date_ro(d)}">'
    same = '<p class="briefing-empty">În articolul principal</p>'
    link = f'<a href="directiva/{dec["celex"]}/">{dec["name"]}</a>'
    # Contextul fixturii, construit de home_context: articolul este decizia, fără termene.
    assert ctx["lead_kind"] == "decision"
    first, second = _briefing_items(env, ctx)
    assert "<span>Ultima decizie</span> " + day(dec["date"]) in first and same in first and link not in first
    assert "<span>Următorul termen</span> </div>" in second and "Niciun termen principal de la data ediției" in second
    # Același act, două evenimente: termenul este în articol, decizia rămâne reper, cu legătura ei.
    deadline = _deadline_lead(celex=dec["celex"], number=dec["number"], name=dec["name"])
    first, second = _briefing_items(env, ctx, lead_kind="deadline", lead=deadline, deadlines=[dict(deadline)])
    assert day(dec["date"]) in first and link in first and same not in first
    assert "<span>Următorul termen</span> " + day(DAY) in second and same in second and link not in second
    # Același eveniment în alt obiect (o copie): tot „În articolul principal”.
    _, second = _briefing_items(env, ctx, lead_kind="deadline", lead=deadline, deadlines=[{**deadline}])
    assert same in second
    first, _ = _briefing_items(env, ctx, lead_kind="deadline", lead=deadline, deadlines=[deadline], decisions=[])
    assert "<span>Ultima decizie</span> </div>" in first and "Nicio decizie disponibilă până la data ediției" in first
    assert 'class="mobile-briefing"' not in env.get_template("index.html").render(
        root="", sanctions=None, **{**ctx, "lead_kind": "overview", "lead": None, "decisions": [], "deadlines": []})


def test_home_lead_end_to_end_from_the_data(raw, statuses):
    # Ramurile articolului principal construite din date (home_context și render_home), nu injectate: dovada, faptul
    # și sursa rezumatului vin din raport. Prioritatea deciziei din ziua ediției față de un termen: test_home_lead_*.
    from pipeline.models import Source, Summary
    report = _home_report(raw, statuses)
    summ = Summary(text="Prima frază a rezumatului. A doua frază.", checked=DAY, reviewed="auto",
                   sources=[Source(label="EUR-Lex, sinteza oficială", url=LSU, retrieved=DAY)])
    d = report.directive.model_copy(update={"summary": summ})
    env = build._env()
    latest = build.home_context([report.model_copy(update={"directive": d})], {})["decisions"][0]["date"]
    r = report.model_copy(update={"directive": d, "retrieved": latest})
    ctx = build.home_context([r], {})
    assert ctx["lead_kind"] == "decision-today"
    dec = ctx["lead"]
    story = build.render_home(env, [r], {}).split('class="lead-story', 1)[1].split("</article>", 1)[0]
    assert _in_order(story, [f'Comisia: „{dec["stage"]}”, în procedura împotriva României ({dec["kind_ro"].lower()}) · {build.official_number(d)}',
                             f'href="{escape(themis.PUBLIC_CASE.format(number=dec["case"]))}"><span class="lead-source-text">Registrul Comisiei · <span class="lead-case">{dec["case"]}</span></span></a>',
                             '<p class="lead-abstract">Prima frază a rezumatului.</p>', f'href="{LSU}">sinteza EUR-Lex</a>'])
    # Termen: o ediție de dinaintea termenului principal; dovada e actul care a stabilit data, când nota EUR-Lex îl citează.
    from pipeline.models import TranspositionDate
    other = "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32026L0470"
    note = TranspositionDate(date=d.main_deadline, sources=[Source(label="EUR-Lex", url=other, retrieved=DAY)])
    d2 = d.model_copy(update={"transposition_notes": [note]})
    r = report.model_copy(update={"directive": d2, "retrieved": d.main_deadline - timedelta(days=10)})
    ctx = build.home_context([r], {})
    assert ctx["lead_kind"] == "deadline"
    story = build.render_home(env, [r], {}).split('class="lead-story', 1)[1].split("</article>", 1)[0]
    assert _in_order(story, [f'Termen principal de transpunere · {build.official_number(d)}', f'href="directiva/{d.celex}/">Fișa directivei</a>',
                             f'href="{escape(other)}"><span class="lead-source-text">Textul care stabilește data, pe EUR-Lex</span></a>',
                             '<p class="lead-abstract">Prima frază a rezumatului.</p>', f'href="{LSU}">sinteza EUR-Lex</a>'])


def _render_parts(html):
    story = html.split('<article class="lead-story', 1)[1].split("</article>", 1)[0]
    b = html.split('<section class="mobile-briefing"', 1)[1].split("</section>", 1)[0]
    return story, re.findall(r"<li>(.*?)</li>", b, re.S)


def test_home_decision_lead_cases_from_the_data(raw, statuses):
    # D-004: cazurile de acceptare construite din date (home_context și render_home). Cu o decizie în frunte, articolul
    # are clasa is-decision (titlul pe toată lățimea, legăturile alăturate pe telefon) și numărul cauzei într-un span
    # care nu se rupe; data apare în articol și în fiecare reper al buletinului.
    report = _home_report(raw, statuses)
    env = build._env()
    stamp = lambda d: f'<time datetime="{d.isoformat()}"'
    latest = build.home_context([report], {})["decisions"][0]["date"]
    # Decizie din ziua ediției și termen principal în aceeași zi, la același act: articolul este decizia, iar
    # termenul rămâne reper distinct în buletin, cu legătura la fișă.
    d = report.directive.model_copy(update={"main_deadline": latest})
    r = report.model_copy(update={"directive": d, "retrieved": latest})
    ctx = build.home_context([r], {})
    assert ctx["lead_kind"] == "decision-today" and ctx["deadlines"][0]["date"] == latest
    story, (first, second) = _render_parts(build.render_home(env, [r], {}))
    assert story.startswith(' is-decision"') and "Decizie nouă" in story and stamp(latest) in story
    assert (f'href="{escape(ctx["lead"]["case_url"])}"><span class="lead-source-text">Registrul Comisiei · '
            f'<span class="lead-case">{ctx["lead"]["case"]}</span></span></a>') in story
    assert "Ultima decizie" in first and stamp(latest) in first and "În articolul principal" in first and "href=" not in first
    assert "Următorul termen" in second and stamp(latest) in second and "În articolul principal" not in second
    # La același act, reperul numește actul numai prin număr: titlul articolului îi dă deja numele.
    assert f'href="directiva/{d.celex}/">Directiva {ctx["deadlines"][0]["official"]}</a>' in second
    assert d.short_name_ro not in second
    # La fel cu un termen ulterior, la același act; cu alt act, numele întreg.
    d = report.directive.model_copy(update={"main_deadline": latest + timedelta(days=2)})
    r = report.model_copy(update={"directive": d, "retrieved": latest})
    ctx = build.home_context([r], {})
    assert ctx["deadlines"][0]["celex"] == ctx["lead"]["celex"]
    second = _render_parts(build.render_home(env, [r], {}))[1][1]
    assert f'href="directiva/{d.celex}/">Directiva {ctx["deadlines"][0]["official"]}</a>' in second
    assert stamp(latest + timedelta(days=2)) in second and stamp(latest) not in second  # data termenului, nu a deciziei
    other = {**ctx["deadlines"][0], "celex": "32099L0001", "name": "Alt act, numele întreg"}
    html = env.get_template("index.html").render(root="", sanctions=None, **{**ctx, "deadlines": [other]})
    assert 'href="directiva/32099L0001/">Alt act, numele întreg</a>' in _render_parts(html)[1][1]
    # Decizie anterioară, într-o ediție fără termene (contextul fixturii): „Cea mai recentă decizie”.
    ctx = build.home_context([report], {})
    assert ctx["lead_kind"] == "decision" and ctx["deadlines"] == []
    story, (first, second) = _render_parts(build.render_home(env, [report], {}))
    assert story.startswith(' is-decision"') and "Cea mai recentă decizie" in story and stamp(ctx["lead"]["date"]) in story
    assert stamp(ctx["lead"]["date"]) in first and "În articolul principal" in first
    assert "Niciun termen principal de la data ediției" in second and "<time" not in second
    # Un termen în frunte și prezentarea păstrează aspectul D-003.
    r = report.model_copy(update={"retrieved": report.directive.main_deadline - timedelta(days=10)})
    assert build.home_context([r], {})["lead_kind"] == "deadline"
    html = build.render_home(env, [r], {})
    assert '<article class="lead-story" aria-labelledby="titlu">' in html and "lead-case" not in html.split("</article>", 1)[0]
    overview = env.get_template("index.html").render(root="", sanctions=None, **{
        **build.home_context([report], {}), "lead_kind": "overview", "lead": None})
    assert '<article class="lead-story" aria-labelledby="titlu">' in overview


def test_home_decision_layout_stays_on_phones():
    # D-004: regulile is-decision stau numai în blocul de până la 645 px (peste el, aspectul D-003).
    css = (Path(build.__file__).parent.parent / "static" / "buletin.css").read_text()
    block = next(b for b in (x.split("\n}\n", 1)[0] for x in css.split("@media (max-width: 645px) {")[1:]) if ".home .lead-story h2 {" in b)
    outside = css.replace(block, "")
    for rule in (".home .lead-story.is-decision h2", ".lead-story.is-decision .lead-links",
                 ".home .lead-story.is-decision .lead-source", ".lead-case"):
        assert rule in block and rule not in outside, rule
    # D-011: săgeata ↗ stă în span la orice lățime, pentru orice dovadă a articolului (legătura este flex peste tot).
    for rule in ('.home .lead-story .lead-source[target="_blank"]::after { content: none; }',
                 '.home .lead-story .lead-source[target="_blank"] .lead-source-text::after {'):
        assert rule in outside and rule not in block, rule


def test_home_lead_summary_source_is_the_summary_s_own():
    s = type("S", (), {})()
    s.sources = [type("Src", (), {"url": LSU, "label": "EUR-Lex, sinteza oficială"})()]
    assert build.summary_source(s) == (LSU, "sinteza EUR-Lex")
    s.sources = [type("Src", (), {"url": build.eurlex_text("32024L1260"), "label": "x"})()]
    assert build.summary_source(s) == (build.eurlex_text("32024L1260"), "textul de pe EUR-Lex")
    assert build.summary_source(None) == ("", "")


def test_home_source_link_names_the_number_only_when_the_registry_shows_it(raw, statuses):
    report = _home_report(raw, statuses)
    ctx = build.home_context([report], {})
    env = build._env()
    render = lambda **kw: env.get_template("index.html").render(root="", sanctions=None, **{**ctx, "lead_kind": "overview", "lead": None, **kw})
    ro = {**ctx["ro_state"], "open": 5}
    assert '<a href="registru/">Vezi cele 5 directive în registru</a>' in render(ro_state=ro, ro_open=5)
    # O directivă cu termenul neîmplinit și procedură deschisă: registrul ar arăta 6, cifra panoului 5.
    html = render(ro_state=ro, ro_open=6)
    assert "Vezi cele 5 directive" not in html and '<a href="registru/?ro=toate">Vezi toate directivele în registru</a>' in html
    assert "Vezi cele 1 " not in render(ro_state={**ro, "open": 1}, ro_open=1)


def test_home_state_list_repeats_the_table_with_every_stage(raw, statuses):
    # D-002 (varianta B): lista de pe telefon are aceleași state, aceleași totaluri și toate stadiile din tabel.
    report = _home_report(raw, statuses)
    ctx = build.home_context([report], {})
    html = build._env().get_template("index.html").render(root="", sanctions=None, **{**ctx, "lead_kind": "overview", "lead": None})
    table, lst = html.split('<table class="eu-table">', 1)[1].split("</table>", 1)
    lst = lst.split('<div class="eu-list">', 1)[1].split("</div>", 1)[0]
    assert table.count('<th scope="row">') == lst.count('<p class="eu-list-state">') == 27
    # Din HTML-ul randat: fiecare rând de tabel și fiecare intrare din listă, cu numele, totalul și stadiile.
    rows = re.findall(r'<th scope="row">(.*?)</th><td class="num">(\d+)</td><td class="sum">(.*?)</td>', table)
    items = re.findall(r'<strong>(.*?)</strong> <span><span class="num">(\d+)</span> cu procedură deschisă</span></p>\s*'
                       r'<ul class="eu-list-stages" role="list">(.*?)</ul>', lst)
    assert len(rows) == len(items) == 27
    for (name, total, summary), (lname, ltotal, stages) in zip(rows, items):
        pairs = re.findall(r'<li><span>(.*?)</span> <span class="num">(\d+)</span></li>', stages)
        assert len(re.findall(r"<li\b", stages, re.I)) == len(pairs)  # niciun alt rând în listă, cu altă formă
        assert (lname, ltotal) == (name, total)
        assert "; ".join(f"{label} {n}" for label, n in pairs) == summary
        assert sum(int(n) for _, n in pairs) == ctx["n_past"]


def test_home_page_leads_with_the_latest_decision_and_never_says_transpus(raw, statuses):
    report = _home_report(raw, statuses)
    ctx = build.home_context([report], {})
    # Termenul fixturii (20.11.2025) a trecut la DAY: articolul este cea mai recentă decizie a Comisiei pentru România.
    assert ctx["lead_kind"] == "decision" and ctx["deadlines"] == []
    ro = next(s for s in report.statuses if s.country == "RO")
    latest = max((d for c in ro.cases for d in c.decisions), key=lambda d: d.date)
    assert ctx["lead"]["date"] == latest.date and ctx["decisions"][0] is ctx["lead"]
    assert [d["date"] for d in ctx["decisions"]] == sorted((d["date"] for d in ctx["decisions"]), reverse=True)
    html = build.render_home(build._env(), [report], {})
    assert '<h2 id="titlu" data-length="short">Creditele de consum</h2>' in html
    assert f'href="directiva/{report.directive.celex}/"' in html
    # Ancorele pe care le citează alte pagini și adresele distribuite rămân: #h-next, #h-eu, #explorer, #decizii.
    for anchor in ("h-next", "h-eu", "explorer", "decizii"):
        assert f'id="{anchor}"' in html, anchor
    assert 'static/acasa.js' in html and 'static/frontpage.js' not in html
    assert html.count('<tr') == 28  # antetul tabelului și cele 27 de state
    assert "transpus" not in html.replace("este „transpusă”", "")  # metoda spune că nu o spunem niciodată
    # Selectorul de temă (D-001): butonul-icoană numește modul curent, iar panoul are cele trei opțiuni, cu „Sistem”
    # bifat în HTML (js.js îl corectează după alegerea păstrată; fără script, pagina pornește în Sistem).
    assert '<details class="theme-picker" data-theme-picker>' in html and 'aria-labelledby="tema-control"' in html
    assert re.findall(r'<input type="radio" name="tema" id="tema-(\w+)" value="\1"', html) == ["system", "light", "dark"]
    assert html.count(" checked>") == 1 and 'id="tema-system" value="system" autocomplete="off" checked>' in html


def test_directive_due_before_the_window_is_tracked_while_a_case_is_open():
    from pipeline import run
    # 2023/958 (ETS aviație): singura dată, 31.12.2023, procedură deschisă de necomunicare. 2011/7 (întârzierea plăților,
    # termen 16.03.2013): procedură deschisă de aplicare greșită INFR(2024)4004. 2016/1: nicio procedură deschisă.
    bulk = {
        "cellar_registry": _sparql([{"celex": "32023L0958", "d": "2023-12-31"},
                                    {"celex": "32023L2225", "d": "2025-11-20"},
                                    {"celex": "32011L0007", "d": "2013-03-16"},
                                    {"celex": "32016L0001", "d": "2016-06-01"}]),
        "cellar_date_notes": _sparql([]),
        "themis_open_scan": {"scanned": "2026-10-07", "rule": run.SCAN_RULE, "asked": ["32011L0007", "32016L0001", "32023L0958"], "cases": {
            "32023L0958": [{"number": "INFR(2024)0126", "state": "Romania", "type": "Non-communication of transposition measures for directives"}],
            "32011L0007": [{"number": "INFR(2024)4004", "state": "Romania", "type": "Bad application of directives"}],
        }},
    }
    assert run.select(bulk, DAY) == {"32023L2225": "deadline", "32023L0958": "open_case", "32011L0007": "open_case"}
    uk = [{"number": "INFR(2024)0099", "state": "United Kingdom", "type": "Bad application of directives"}]
    assert not themis.has_open_case(uk)
    # O verificare săptămânală arhivată după regula din 2026-10-06 lista și procedurile închise.
    bulk["themis_open_scan"] = {"scanned": "2026-10-06", "cases": {"32023L0958": [
        {"number": "INFR(2024)0126", "state": "Romania", "open": False, "first": "2024-01-24"}]}}
    assert run.select(bulk, DAY) == {"32023L2225": "deadline"}


def test_scan_halves_batches_until_each_directive_stands_alone(monkeypatch):
    has_case = {"32011L0007", "32019L1158"}
    asked = []

    def count(client, group):
        asked.append(len(group))
        return sum(c in has_case for c in group)

    def fetch(client, celex, lang, **filters):
        return {"pageNumber": 0, "pageSize": 500, "totalRows": 1, "records": [{
            "infringementNumber": f"INFR-{celex}", "memberState": "Romania", "caseType": "Bad application of directives",
            "activeInfringementCase": "Yes"}]}

    monkeypatch.setattr(themis, "_count_open", count)
    monkeypatch.setattr(themis, "fetch", fetch)
    celexes = [f"3{2000 + i}L0001" for i in range(10)] + sorted(has_case) + [f"3{1990 + i}L0002" for i in range(100)]
    out = themis.scan_open_cases(None, celexes)
    assert set(out) == has_case
    assert len(asked) < len(celexes) / 2


def _archive_scan(raw: Path, day: str, scan: dict) -> None:
    folder = raw / day / "_registry"
    folder.mkdir(parents=True)
    (folder / "themis_open_scan.json").write_text(json.dumps(scan))


def test_failed_enforcement_scan_reuses_the_last_one(monkeypatch, tmp_path, capsys):
    import httpx
    from pipeline import run

    def down(client, celexes):
        raise httpx.HTTPStatusError("500", request=httpx.Request("POST", themis.ENDPOINT), response=httpx.Response(500))

    monkeypatch.setattr(run, "RAW", tmp_path)
    monkeypatch.setattr(themis, "scan_open_cases", down)
    case = [{"number": "INFR(2024)4004", "state": "Romania", "type": "Bad application of directives"}]
    _archive_scan(tmp_path, "2026-11-01", {"scanned": "2026-11-01", "rule": run.SCAN_RULE,
        "asked": ["32011L0007", "31975L0442", "32000L0001"], "cases": {"32011L0007": case, "31975L0442": case}})
    out = run._open_case_scan(None, ["32011L0007", "32000L0001", "32020L0001"], date(2026, 11, 9))
    assert out["scanned"] == "2026-11-01"  # încă învechită: următoarea rulare verifică din nou
    assert out["asked"] == ["32000L0001", "32011L0007"]  # despre 32020L0001 registrul n-a fost întrebat niciodată; rămâne așa
    assert out["cases"] == {"32011L0007": case}  # numai directivele încă dorite
    assert out["fallback"]["on"] == "2026-11-09"
    assert "verificarea săptămânală A EȘUAT" in capsys.readouterr().out

    # Prea veche sau nicio verificare anterioară: rularea se oprește ca înainte.
    with pytest.raises(httpx.HTTPStatusError):
        run._open_case_scan(None, ["32011L0007"], date(2026, 11, 1 + run.SCAN_FALLBACK_MAX_DAYS + 1))
    monkeypatch.setattr(run, "RAW", tmp_path / "empty")
    with pytest.raises(httpx.HTTPStatusError):
        run._open_case_scan(None, ["32011L0007"], date(2026, 11, 9))


def test_failed_enforcement_scan_boundaries(monkeypatch, tmp_path):
    import httpx
    from pipeline import run

    def down(client, celexes):
        raise httpx.ReadTimeout("The read operation timed out")  # 7 și 8 noiembrie 2026

    monkeypatch.setattr(run, "RAW", tmp_path)
    monkeypatch.setattr(themis, "scan_open_cases", down)
    case = [{"number": "INFR(2024)4004", "state": "Romania", "type": "Bad application of directives"}]
    _archive_scan(tmp_path, "2026-11-01", {"scanned": "2026-11-01", "rule": run.SCAN_RULE,
        "asked": ["32011L0007"], "cases": {"32011L0007": case}})
    # Veche de exact SCAN_FALLBACK_MAX_DAYS: încă refolosită.
    out = run._open_case_scan(None, ["32011L0007"], date(2026, 11, 1 + run.SCAN_FALLBACK_MAX_DAYS))
    assert out["cases"] == {"32011L0007": case} and out["scanned"] == "2026-11-01"
    # O verificare recentă, completată pentru o directivă nouă: eșecul păstrează verificarea recentă, iar despre cea nouă registrul rămâne neîntrebat.
    out = run._open_case_scan(None, ["32011L0007", "32020L0001"], date(2026, 11, 3))
    assert out["scanned"] == "2026-11-01" and out["asked"] == ["32011L0007"] and "fallback" in out
    # Arhivată ca verificarea zilei următoare, varianta de rezervă nu-i reînnoiește vechimea: când are 7 zile,
    # următoarea rulare întreabă din nou despre fiecare directivă.
    _archive_scan(tmp_path, "2026-11-09", run._open_case_scan(None, ["32011L0007"], date(2026, 11, 9)))
    asked = []
    monkeypatch.setattr(themis, "scan_open_cases", lambda client, celexes: asked.extend(celexes) or {})
    out = run._open_case_scan(None, ["32011L0007", "32020L0001"], date(2026, 11, 10))
    assert asked == ["32011L0007", "32020L0001"] and out["scanned"] == "2026-11-10" and "fallback" not in out


def test_failed_enforcement_scan_does_not_reuse_a_scan_under_the_old_rule(monkeypatch, tmp_path):
    import httpx
    from pipeline import run

    def down(client, celexes):
        raise httpx.ReadTimeout("The read operation timed out")

    monkeypatch.setattr(run, "RAW", tmp_path)
    monkeypatch.setattr(themis, "scan_open_cases", down)
    _archive_scan(tmp_path, "2026-11-01", {"scanned": "2026-11-01", "asked": [], "cases": {}})
    with pytest.raises(httpx.ReadTimeout):
        run._open_case_scan(None, ["32011L0007"], date(2026, 11, 9))


def test_default_deadline_for_a_directive_with_only_application_dates_in_the_window():
    # 2019/882: adoptare până la 28.06.2022; se aplică de la 28.06.2025 și 28.06.2027.
    dates = [date(2022, 6, 28), date(2025, 6, 28), date(2027, 6, 28)]
    notes = {date(2022, 6, 28): {"kinds": ["adoption"]}, date(2025, 6, 28): {"kinds": ["application"]},
             date(2027, 6, 28): {"kinds": ["application"]}}
    assert cellar.default_deadline(dates, DAY, notes) == date(2022, 6, 28)
    assert cellar.default_deadline([date(2023, 12, 31)], DAY) == date(2023, 12, 31)  # nimic în perioada urmărită


def test_court_decision_celex_from_case_number():
    assert court.candidates("C-109/22") == ["62022CJ0109", "62022CO0109", "62022CB0109"]
    assert court.candidates("C-103/00")[0] == "62000CJ0103"
    assert court.candidates("C-26/99")[0] == "61999CJ0026"
    found = {"62022CJ0109": {}, "62022CB0109": {}}
    assert court.decision_for("C-109/22", found) == "62022CJ0109"  # o hotărâre înaintea unei ordonanțe
    assert court.decision_for("C-389/26", found) is None


def test_operative_part_is_quoted_and_labelled():
    # C-109/22 (hotărârea din 14.12.2023, textul românesc din Cellar), scurtat.
    plain = court.re.sub(r"\\s+", " ", (
        "... Pentru aceste motive, Curtea (Camera a șasea) declară și hotărăște: "
        "1) Prin neluarea măsurilor pe care le presupune executarea Hotărârii din 18 octombrie 2018, "
        "România nu și-a îndeplinit obligațiile care îi revin în temeiul articolului 260 alineatul (1) TFUE. "
        "2) Obligă România la plata către Comisia Europeană a unei penalități cu titlu cominatoriu în cuantum "
        "de 600 de euro pe depozit de deșeuri și pe zi de întârziere. "
        "3) Obligă România la plata către Comisia Europeană a unei sume forfetare în cuantum de 1500000 de euro. "
        "4) Obligă România la plata cheltuielilor de judecată. von Danwitz Xuereb Ziemele "
        "Pronunțată astfel în ședință publică la Luxemburg, la 14 decembrie 2023."
    ))
    points = court.operative_part(plain)
    assert len(points) == 4 and points[0].startswith("Prin neluarea") and "(1) TFUE." in points[0]
    assert points[3] == "Obligă România la plata cheltuielilor de judecată."
    assert court.outcome(points) == "Curtea a constatat că statul nu și-a îndeplinit obligațiile"
    assert [p[:40] for p in court.sanctions(points)] == [points[1][:40], points[2][:40]]


def test_sanction_sums_are_parsed_from_the_operative_part():
    aml = ["Obligă România la plata către Comisia Europeană a unei sume forfetare de 3000000 de euro.",
           "Obligă România la plata cheltuielilor de judecată."]
    (lump,) = court.parse_sanctions(aml, date(2020, 7, 16))
    assert (lump.kind, lump.amount_eur, lump.per, lump.from_date) == ("lump_sum", 3_000_000, None, None)
    landfills = [
        "Obligă România la plata către Comisia Europeană a unei penalități cu titlu cominatoriu în cuantum de 600 de euro "
        "pe depozit de deșeuri și pe zi de întârziere în aplicarea măsurilor necesare pentru a se conforma Hotărârii din "
        "18 octombrie 2018, Comisia/România (C-301/17, EU:C:2018:846), începând de la data pronunțării prezentei hotărâri "
        "și până la cea a executării complete a Hotărârii din 18 octombrie 2018, Comisia/România (C-301/17, EU:C:2018:846).",
        "Obligă România la plata către Comisia Europeană a unei sume forfetare în cuantum de 1500000 de euro.",
    ]
    pen, lump = court.parse_sanctions(landfills, date(2023, 12, 14))
    assert (pen.kind, pen.amount_eur, pen.per, pen.unit_ro, pen.from_date) == ("penalty", 600, "day", "depozit de deșeuri", date(2023, 12, 14))
    assert pen.until_ro.startswith("executarea completă a Hotărârii din 18 octombrie 2018")
    assert (lump.kind, lump.amount_eur) == ("lump_sum", 1_500_000) and lump.text_ro == landfills[1]
    # Unitatea de calcul, cu cuvintele dispozitivului (nu „pe depozit rămas deschis”, pe care nu îl spune).
    assert build.penalty_per(pen) == "pe depozit de deșeuri și pe zi de întârziere"
    with pytest.raises(ValueError, match="nicio sumă"):
        court.parse_sanctions(["Obligă România la plata unei sume forfetare."], date(2023, 12, 14))
    assert build.eur(1_500_000) == "1\u00a0500\u00a0000\u00a0€" and build.zile_nr(1045) == "1\u00a0045 de zile"


def _sanctions_report(raw, statuses):
    """CCD2, cu avizul motivat al României transformat într-o sesizare pe care Curtea a soluționat-o: o sumă forfetară."""
    from pipeline.models import CourtRuling, DirectiveReport
    d = make_directive(ENTRY, raw, DAY)
    ro = statuses["RO"]
    case = ro.cases[0].model_copy(deep=True)
    # Deciziile Comisiei înaintea sesizării, ca în registru (cronologia fișei le ordonează după dată).
    case.decisions = [d.model_copy(update={"date": date(2025, 12, 1 + 7 * i)}) for i, d in enumerate(case.decisions)]
    points = ["Prin neadoptarea actelor necesare, România nu și-a îndeplinit obligațiile.",
              "Obligă România la plata către Comisia Europeană a unei sume forfetare de 3000000 de euro.",
              "Obligă România la plata cheltuielilor de judecată."]
    referral = Decision(date=date(2026, 1, 15), stage=Stage.referred, label_ro="Sesizarea Curții, art. 258/260(3) TFUE",
                        court_case="C-1/26", court_ruling=CourtRuling(
                            celex="62026CJ0001", kind="judgment", date=date(2026, 9, 1), ecli="ECLI:EU:C:2026:1",
                            outcome_ro=court.outcome(points), operative_ro=points, sanctions_ro=court.sanctions(points),
                            sanctions=court.parse_sanctions(points, date(2026, 9, 1)),
                            sources=[Source(label="EUR-Lex, hotărârea Curții de Justiție în cauza C-1/26",
                                            url="https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:62026CJ0001", retrieved=DAY)]))
    case.decisions.append(referral)
    ro = ro.model_copy(update={"cases": [case], "stage": Stage.referred})
    report = DirectiveReport(directive=d, retrieved=DAY, statuses=[ro if s.country == "RO" else s for s in statuses.values()])
    return report, case


def _sanctions(case):
    from pipeline.content import Sanctions
    return Sanctions(**{
        "checked": DAY,
        "register_source": {"label": "Comisia Europeană, registrul deciziilor", "url": "https://ec.europa.eu/implementing-eu-law/", "retrieved": DAY},
        "parameters": {"checked": DAY, "penalty_rate_eur_per_day": 3560, "lump_sum_rate_eur_per_day": 1190, "n_factor_ro": "0,53",
                       "minimum_lump_sum_eur": 1761000,
                       "values_source": {"label": "C/2026/1653", "url": "https://eur-lex.europa.eu/x", "retrieved": DAY},
                       "method_source": {"label": "Comunicarea din 2023", "url": "https://eur-lex.europa.eu/y", "retrieved": DAY},
                       "overview_source": {"label": "Comisia, sancțiuni", "url": "https://commission.europa.eu/z", "retrieved": DAY}},
        "cases": [{"court_case": "C-1/26", "celex": "32023L2225", "case": case.number, "lead_ro": "3 milioane de euro în 2026",
                   "short_ro": "creditele de consum", "about": "Despre ce a fost cauza.", "payment_note": "Intră aici, cu legătură."}],
    })


def test_sanctions_page(raw, statuses, tmp_path):
    import html as htmllib
    report, case = _sanctions_report(raw, statuses)
    sanctions = _sanctions(case)
    ctx = build.sanctions_context([report], {}, sanctions)
    assert ctx["lump_total"] == 3_000_000 and ctx["judgments"] == [date(2026, 9, 1)] and ctx["penalties"] == []
    assert [s["code"] for s in ctx["strip"]] == build.MATRIX_ORDER and len(ctx["strip"]) == 27 and ctx["n_with"] == 0
    (sheet,) = ctx["sheets"]
    # Cronologia (R7): termenul, fiecare decizie din registru, hotărârea; fără plată, niciun rând „plata”.
    assert [r["kind"] for r in sheet["road"]] == ["term", "ce", "ce", "ce", "judgment"]
    assert sheet["road"][0]["date"] == date(2025, 11, 20) and sheet["road"][-1]["title"] == "Curtea a pronunțat hotărârea · C-1/26"
    assert sheet["points"] == [2] and sheet["number"] == "Directiva (UE) 2023/2225" and sheet["anchor"] == "c-1-26"
    # Fiecare rând își are dovezile, cu ziua lor (R8): hotărârea, preluată; registrul, preluat la ziua raportului.
    assert sheet["road"][-1]["proofs"] == [{"label": "Hotărârea C-1/26, dispozitivul, punctul 2",
                                            "url": "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:62026CJ0001",
                                            "when": f"Preluată la {build.date_short(DAY)}"}]
    assert sheet["road"][1]["proofs"][-1]["when"] == f"Preluat la {build.date_short(report.retrieved)}"
    # Fără nicio plată, fișa spune ziua ultimei căutări consemnate (a fișierului), nu ziua rulării.
    assert sheet["checked"] == sanctions.checked
    later = build.sanctions_context([report.model_copy(update={"retrieved": date(2027, 3, 1)})], {}, sanctions)
    assert later["sheets"][0]["checked"] == sanctions.checked
    own = sanctions.model_copy(deep=True)
    own.cases[0].checked = date(2026, 12, 12)
    assert build.sanctions_context([report], {}, own)["sheets"][0]["checked"] == date(2026, 12, 12)
    # Textul de citat: din cifrele dispozitivului, cu sursa, ziua ei și adresa fișei.
    assert sheet["cite"]["text"] == ("În hotărârea din 1 septembrie 2026, în cauza C-1/26, Curtea de Justiție a Uniunii Europene "
                                     f"a obligat România să plătească Comisiei Europene o sumă forfetară de {build.eur(3_000_000)}.")
    assert sheet["cite"]["to_copy"].split("\n")[1:] == [
        f"Sursa este EUR-Lex, hotărârea C-1/26, dispozitivul, punctul 2, preluată la {build.date_short(DAY)}. "
        "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:62026CJ0001",
        f"Fișa hotărârii la {build.SITE_URL}/sanctiuni/#c-1-26"]
    html = build._env().get_template("sanctiuni.html").render(root="../", **ctx)
    assert 'class="cal-pay"' not in html and "Nu am găsit o sursă oficială publicată care să ateste o plată" in html
    assert f"Ultima verificare consemnată la {build.date_ro(sanctions.checked)}." in html
    assert "amendă" not in html and "transpus" not in html
    assert 'class="states tilemap"' in html and html.count('<abbr title=') == 27 and '<abbr title="România" class="is-ro">RO</abbr>' in html
    # Ancorele: fișa, citatul și titlurile publicate înainte; butonul copiază același text.
    for anchor in ('id="c-1-26"', 'id="citeaza-c-1-26"', 'href="#citeaza-c-1-26"', 'href="#c-1-26"', 'id="citeaza"',
                   'id="h-32023L2225"', 'id="h-ce"', 'id="h-pend"', 'id="h-eu"', 'id="h-calc"'):
        assert anchor in html, anchor
    assert html.count("data-text=") == 1 and htmllib.unescape(html).count(sheet["cite"]["to_copy"]) == 1
    # Fiecare bloc cu cifre are sursa lui: fișa, harta, lista celor în curs, parametrii.
    for marker, source in (('<article class="ruling"', 'class="source-date"'), ('class="states tilemap"', 'class="src-line"'),
                           ('<ol class="pend">', 'class="src-line"'), ('class="keyfacts params"', 'class="source-items"')):
        block = html.split(marker, 1)[1].split("</section>", 1)[0]
        assert source in block, marker
    # Fără nicio penalitate, primul ecran are numai sumele forfetare, la singular.
    assert "Penalitate" not in html.split('class="overview"', 1)[1].split("</div>\n\n", 1)[0]
    assert "Sumă forfetară stabilită de Curte" in html and "Penalitatea se adaugă separat" not in html
    # O penalitate stabilită într-o procedură închisă între timp: fișa păstrează rata, primul ecran spune că procedura e închisă.
    landfill = ["Obligă România la plata către Comisia Europeană a unei penalități cu titlu cominatoriu în cuantum de 600 de euro "
                "pe depozit de deșeuri și pe zi de întârziere, începând de la data pronunțării prezentei hotărâri."]
    (pen,) = court.parse_sanctions(landfill, date(2023, 12, 14))
    applies = build.penalty_applies(pen, sheet["ruling"])
    closed = build._env().get_template("sanctiuni.html").render(
        root="../", **{**ctx, "sheets": [{**sheet, "penalties": [pen], "running": None, "applies": applies}]})
    assert "Procedura în care Curtea a stabilit penalitatea figurează închisă în registru la data preluării." in closed
    assert "pe depozit de deșeuri și pe zi de întârziere" in closed and "curge" not in closed
    # Cronologia: o plată datată stă la data ei, înaintea clasării de după ea.
    from pipeline.content import Payment
    closure = Decision(date=date(2026, 12, 1), stage=Stage.case_closed, label_ro="Clasarea cauzei")
    paid = case.model_copy(deep=True, update={"active": False})
    paid.decisions.append(closure)
    pay = Payment(case="C-1/26", date=date(2026, 10, 15), amount_eur=3_000_000, what_ro="Ministerul Finanțelor a plătit suma forfetară",
                  kind="lump_sum", published=date(2026, 10, 20),
                  source=Source(label="Ministerul Finanțelor", url="https://mfinante.gov.ro/x", retrieved=DAY), checked=DAY)
    entry = sanctions.cases[0].model_copy(update={"payments": [pay]})
    rulings = {"C-1/26": paid.decisions[-2].court_ruling}
    road = build._road(paid, entry, report.directive, rulings, sheet["register"], [2])
    assert [r["kind"] for r in road][-3:] == ["judgment", "pay", "ce"] and [r["date"] for r in road] == sorted(r["date"] for r in road)
    assert road[-2]["title"] == f"Ministerul Finanțelor a plătit suma forfetară de {build.eur(3_000_000)}"
    assert road[-2]["proofs"][0] | {} == {"label": "Ministerul Finanțelor", "url": "https://mfinante.gov.ro/x",
                                         "fixed": "Articol din 20.10.2026", "when": f"Verificat la {build.date_short(DAY)}"}
    # O notă scrisă de mână trebuie să stea pe o decizie sau pe o hotărâre a fișei, iar punctul ei pe o hotărâre a fișei.
    from pipeline.content import RoadNote
    stray = sanctions.model_copy(deep=True)
    stray.cases[0].road = {date(2026, 2, 2): RoadNote(meta="x")}
    with pytest.raises(ValueError, match="nu este ziua unei decizii"):
        build.sanctions_context([report], {}, stray)
    stray.cases[0].road = {date(2026, 9, 1): RoadNote(meta="x", ruling="C-9/99", points="punctul 1")}
    with pytest.raises(ValueError, match="nu este o hotărâre a acestei fișe"):
        build.sanctions_context([report], {}, stray)
    stray.cases[0].road = {}
    stray.cases[0].filed = {"C-1/26": date(2026, 1, 20)}
    filed = build.sanctions_context([report], {}, stray)["sheets"][0]["road"]
    assert [r["title"] for r in filed if r["kind"] == "action"] == ["Acțiunea a fost introdusă la Curte · C-1/26"]
    info = build._env().get_template("infografic-sanctiuni.html").render(root="../", **build.infographic_context(ctx))
    assert info.split('class="square-grid"', 1)[1].split("</div>", 1)[0].count("<i></i>") == 30 and "amendă" not in info
    assert f"Un pătrat reprezintă {build.eur(100_000)}." in info and "Penalitate" not in info
    # Subsolul planșei este cel pe care îl măsoară garda de depășire (images.OVERFLOW_JS).
    assert 'class="board-foot ib-foot"' in info
    # D-026: adresa duce la fișă numai când fișa există; ziua preluării, o singură dată când sursele au aceeași zi.
    board = build.infographic_context(ctx)
    assert board["page_path"] == "infografice/sanctiunile-curtii/"
    assert build.infographic_context({**ctx, "sheets": []})["page_path"] == "sanctiuni/"
    assert board["refs"][-1]["detail"] == "sesizare și clasare" and board["refs_day"] == DAY
    assert info.count("Surse preluate la") == 1 and "preluată la" not in info
    later = build.infographic_context({**ctx, "register_day": date(2027, 1, 5)})
    html2 = build._env().get_template("infografic-sanctiuni.html").render(root="../", **later)
    assert later["refs_day"] is None and "Surse preluate la" not in html2
    assert f"preluată la {build.date_ro(DAY)}" in html2 and "preluat la 5 ianuarie 2027" in html2
    # Încape cu surse din zile diferite, iar când cauzele se înmulțesc, conținutul se micșorează în loc să depășească.
    from test_infografice_datate import _render_fits
    for sheets in ([sheet], [sheet] * 3):
        many = build.infographic_context({**ctx, "register_day": date(2027, 1, 5), "sheets": sheets})
        assert _render_fits(tmp_path, build._env().get_template("infografic-sanctiuni.html").render(root="../../../", **many))
    # Recenzie D-022: o cerere de plată nu atestă o plată; reperele scrise de mână au hotărârea și punctul lor,
    # iar hotărârea nu poate fi mai veche decât reperul; procedura închisă fără decizie de clasare nu e „deschisă”.
    asked = sanctions.model_copy(deep=True)
    asked.cases[0].payments = [Payment(case="C-1/26", date=date(2026, 10, 1), amount_eur=3_000_000, kind="request",
                                       what_ro="Comisia a cerut plata sumei forfetare",
                                       source=Source(label="Comisia", url="https://ec.europa.eu/x", retrieved=DAY), checked=DAY)]
    actx = build.sanctions_context([report], {}, asked)
    page = build._env().get_template("sanctiuni.html").render(root="../", **actx)
    assert "Comisia a cerut plata sumei forfetare" in page and "Nu am găsit o sursă oficială publicată care să ateste o plată" in page
    plansa = build._env().get_template("infografic-sanctiuni.html").render(root="../", **build.infographic_context(actx))
    assert "nu am găsit o plată atestată oficial" in plansa
    for bad, msg in (({"date": date(2026, 2, 1), "title": "Un reper"}, "trebuie ruling și points"),
                     ({"date": date(2026, 9, 2), "title": "Un reper", "ruling": "C-1/26", "points": "punctul 1"}, "mai veche decât reperul")):
        wrong = sanctions.model_copy(deep=True)
        wrong.cases[0].facts = [RoadNote(**bad)]
        with pytest.raises(ValueError, match=msg):
            build.sanctions_context([report], {}, wrong)
    inactive = report.model_copy(update={"statuses": [
        s.model_copy(update={"cases": [s.cases[0].model_copy(update={"active": False})]}) if s.country == "RO" else s
        for s in report.statuses]})
    page = build._env().get_template("sanctiuni.html").render(root="../", **build.sanctions_context([inactive], {}, sanctions))
    assert "Procedura figurează închisă în registru la data preluării." in page and "figurează deschisă" not in page
    # O hotărâre numai cu penalitate: descrierea din galerie nu are sume forfetare goale.
    only_pen = {"sheets": [{**sheet, "lumps": [], "penalties": [pen]}]}
    assert build.sanctions_about(only_pen) == (f"Penalitatea de {build.eur(600)} pe depozit de deșeuri și pe zi de întârziere în cauza "
                                               "C-1/26, al cărei total nu l-am găsit în sursele consultate.")
    assert build.sanctions_about(ctx) == f"Suma forfetară stabilită de Curtea de Justiție: {build.eur(3_000_000)} în cauza C-1/26."
    # Fără limită în dispozitiv, pagina nu inventează una.
    assert build.penalty_applies(pen, sheet["ruling"])["short"] == "De la 14 decembrie 2023." and "până la" not in build.penalty_applies(pen, sheet["ruling"])["cite"]
    # O sumă care nu este un multiplu de 100 000 €: fără pătrate, ca să nu deseneze altă sumă.
    odd = build.infographic_context({**ctx, "sheets": [{**sheet, "lumps": [sheet["lumps"][0].model_copy(update={"amount_eur": 1_643_000})]}]})
    assert odd["squares"][0][1] is None
    assert build.official_number(type("D", (), {"title_ro": "Directiva Consiliului din 21 mai 1991 privind apele", "celex": "31991L0271", "number": "1991/271", "title_in_english": False})()) == "Directiva 91/271/CEE"


def test_infographics_render_from_the_data(raw, statuses):
    report, case = _sanctions_report(raw, statuses)
    env = build._env()
    card = env.get_template("infografic-card.html").render(root="../../", **build.card_context(report))
    assert card.count('class="tile ') == 27 and card.count("is-ro") == 1 and "România:" in card
    timing = build.timing_context([report], DAY)
    assert sum(len(b["rows"]) for b in timing["buckets"]) == timing["total"]
    assert [b["key"] for b in timing["buckets"]][-1] == "none"
    late = env.get_template("infografic-intarziere.html").render(root="../", **timing)
    assert "Singura <b>directivă urmărită</b>" in late and (build.NO_FLOOR_RO in late) == timing["no_floor"]
    assert build.NO_FLOOR_RO in env.get_template("infografic-intarziere.html").render(root="../", **{**timing, "no_floor": True})
    none = env.get_template("infografic-intarziere.html").render(root="../", **build.timing_context([], DAY))
    assert "Nicio directivă în sfera ediției." in none and 'class="bucket"' not in none
    procs = build.procedures_context([report], DAY)
    assert len(procs["cases"]) == 1 and procs["n_closed"] + procs["n_open"] == 1
    assert procs["first_year"] == case.decisions[0].date.year
    lines = env.get_template("infografic-proceduri.html").render(root="../", **procs)
    assert "1 procedură a Comisiei împotriva României, privind singura directivă urmărită." in lines
    assert "Nicio procedură închisă până la data ediției." in lines and "<h2>Procedura deschisă</h2>" in lines and "du-bins" not in lines
    assert "În această ediție, stadiul" not in procs["unit_note"]  # aceeași cifră pe ambele numărători: niciun exemplu
    none = env.get_template("infografic-proceduri.html").render(root="../", **build.procedures_context([], DAY))
    assert "nu arată proceduri împotriva României pentru directivele urmărite la data ediției." in none
    assert "du-panels" not in none and "du-oldest" not in none and "prima decizie" not in none
    glossary = content.load_glossary(Path(__file__).resolve().parent.parent / "content" / "glossary.yaml")
    overview = build.overview_context([report], {}, glossary)
    assert [z[2] for z in overview["zones"]] and sum(z[2] for z in overview["zones"]) == overview["n"]
    for name, h in (("infografic-scurt.html", 1080), ("infografic-stadii.html", 1440)):
        html = env.get_template(name).render(root="../", w=1080, h=h, **build.squares_grid(1),
                                            board_band=[(st, build.DIRECT_SHORT[st], k) for st, _, k in overview["band"]], **overview)
        assert "transpus" not in html
    assert html.count('class="step"') == 7


def test_infographic_sheets_and_gallery(raw, statuses, tmp_path, monkeypatch):
    """Etapa 4c: galeria are o legătură descriptivă spre fiecare fișă; fiecare fișă are afirmația, valorile, sfera,
    ziua, sursele, butonul „Copiază cu sursa” cu afirmația și sursele în text, apoi PNG-ul publicat cu dimensiunile și
    licența. Planșele rămân la adresele lor, iar cifrele fișelor sunt cele ale planșelor."""
    from pipeline import run

    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    report, case = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    site = build.build_site([report], glossary, {}, _sanctions(case))
    gallery = (site / "infografice" / "index.html").read_text()
    assert (site / "_headers").read_text().endswith(build.markdown_headers(build.SITE_URL))  # canonicalul pe index.md
    slugs = ["romania-pe-scurt", "cele-sapte-stadii", "legile-fata-de-termen", "durata-procedurilor", "sanctiunile-curtii",
             "cardul-directivei", "termenele-din-lunile-urmatoare", "te-privesc-direct", "romania-pe-domenii",
             "intervalele-dintre-etape", "directive-in-ue27"]
    links = re.findall(r'<h3><a href="([^"]+)/">', gallery)
    # Galeria pe grupe (D-028), în ordine fixă; edițiile datate (D-016), cele mai noi, la sfârșit: pachetul și anul.
    assert re.findall(r'<h2 id="h-grupa-\d">([^<]+)</h2>', gallery) == ["Situația la zi", "Proceduri și sancțiuni", "Ediții periodice"]
    assert links[:11] == ["romania-pe-scurt", "directive-in-ue27", "cele-sapte-stadii", "legile-fata-de-termen", "termenele-din-lunile-urmatoare",
                          "te-privesc-direct", "romania-pe-domenii", "cardul-directivei", "durata-procedurilor",
                          "intervalele-dintre-etape", "sanctiunile-curtii"] and sorted(links[:11]) == sorted(slugs)
    assert gallery.count('class="infog-cover" aria-hidden="true"') == 13 and gallery.count("is-open") == 1  # accentul, numai pe „pe scurt”
    durata = (site / "infografice" / "durata-procedurilor" / "index.html").read_text()
    assert durata.count('href="#cronologia"') == 1 and durata.count('id="cronologia"') == 1 and "Cronologia procedurii" in durata
    assert "Nu este nicio procedură închisă. La data ediției este 1 procedură deschisă." in durata and "Procedura deschisă este la „" in durata
    assert "Nu confirmă aplicarea corectă a directivei." in durata and "Datele cronologiei" in durata
    # Markdown-ul păstrează lista cronologiei, nu și tabelul de lipit al pachetului.
    from pipeline.markdown import to_markdown
    text = to_markdown(durata, "https://x/")
    assert f"[{case.number}](" in text.split("Datele cronologiei", 1)[1]
    assert re.search(r"\b1 · 1 la „", text) and "11 la „" not in text  # cifra și lămurirea ei nu se lipesc
    assert re.fullmatch(r"pachet/\d{4}-\d\d-\d\d", links[11]) and re.fullmatch(r"anul/\d{4}", links[12]) and len(links) == 13
    assert "<iframe" not in gallery and 'aria-current="page"' in gallery
    boards = {"romania-pe-scurt": "infografice/scurt", "cele-sapte-stadii": "infografice/stadii",
              "legile-fata-de-termen": "infografice/intarziere", "durata-procedurilor": "infografice/proceduri",
              "sanctiunile-curtii": "sanctiuni/infografic", "cardul-directivei": f"directiva/{report.directive.celex}/infografic",
              "termenele-din-lunile-urmatoare": "infografice/termene", "te-privesc-direct": "infografice/te-privesc",
              "romania-pe-domenii": "infografice/domenii",
              "intervalele-dintre-etape": "infografice/intervale", "directive-in-ue27": "infografice/ue27"}
    assert not (site / "infografice/matrice.html").exists() and "pe-tip-si-stadiu" not in (site / "infografice/directive-in-ue27/index.html").read_text()
    for slug in slugs:
        html = (site / "infografice" / slug / "index.html").read_text()
        assert (site / f"{boards[slug]}.html").is_file(), slug  # planșa rămâne la adresa ei
        assert f'href="../../{boards[slug]}.png" download' in html and f'src="../../{boards[slug]}.png"' in html, slug
        assert re.search(r"PNG · (?:\d+ × \d+ px|lățime \d+ px) · Imagine de Stadiu la zi · <a [^>]*>CC BY 4.0</a>", html), slug
        assert 'id="afirmatia"' in html and "<b>Sfera.</b>" in html and 'class="infog-src"' in html, slug
        assert 'aria-current="true"' in html and 'href="../">Înapoi la infografice</a>' in html, slug
        assert 'src="../../static/presa.js' in html and 'id="copy-status"' in html, slug
        claim = re.sub(r"</?span[^>]*>", "", html.split('id="afirmatia">', 1)[1].split("</p>", 1)[0])  # fără marcajul datei
        button = html.split("data-text=\"", 1)[1].split('"', 1)[0]
        assert button.startswith(claim) and "Sursa: " in button and "https://" in button, slug
        assert "transpus" not in html, slug
        assert not re.search(r'href="/(?!/)', html), slug  # legăturile rămân relative
    stadii = (site / "infografice" / "cele-sapte-stadii" / "index.html").read_text()
    assert 'href="../../metodologie/#stadiu"' in stadii and stadii.count('class="infog-track"') == len(Stage)
    assert 'id="stadiu"' in (site / "metodologie" / "index.html").read_text()
    # Sursele definițiilor se adaugă, dar registrul își păstrează ziua ediției: glosarul are și el adresa registrului.
    sheets = {s["slug"]: s for s in build.infographic_sheets(
        [report], build.overview_context([report], {}, glossary), build.timing_context([report], report.retrieved),
        build.procedures_context([report], report.retrieved), build.sanctions_context([report], {}, _sanctions(case)))}
    def register(slug):
        return next(build._get(s, "retrieved") for s in sheets[slug]["sources"] if "implementing-eu-law" in str(build._get(s, "url")))
    assert register("cele-sapte-stadii") == register("romania-pe-scurt") == report.retrieved
    assert any("glossary" in str(build._get(s, "url")) for s in sheets["cele-sapte-stadii"]["sources"])
    # Cifrele: aceleași ca pe planșe.
    overview = build.overview_context([report], {}, glossary)
    scurt = (site / "infografice" / "romania-pe-scurt" / "index.html").read_text()
    assert f'{overview["ro_open"]} <span>din {overview["n"]}</span>' in scurt
    assert scurt.count('class="is-on"') == overview["ro_open"]
    assert "din 1 directivă urmărită cu termenul trecut. <a" in scurt  # fără directive nedatate, fără enumerare
    sanc = (site / "infografice" / "sanctiunile-curtii" / "index.html").read_text()
    lump = sum(x.amount_eur for x in build.sanctions_context([report], {}, _sanctions(case))["sheets"][0]["lumps"])
    assert build.eur(lump) in sanc
    card = (site / "infografice" / "cardul-directivei" / "index.html").read_text()
    assert card.count("<b>România</b>") == 1 and build.official_number(report.directive) in card


def test_procedure_duration_bins():
    """D-028: tranșe de 365 de zile întregi, capetele lor, coada separată și scara până la cea mai plină tranșă."""
    b = build.duration_bins([0, 364, 365, 729, 730, 1094, 1459, 1460, 1824, 1825, 6239])
    assert [r["n"] for r in b["rows"]] == [2, 2, 2, 1, 2] and b["tail"] == 2 and b["tail_from"] == 1825
    assert [(r["from"], r["to"]) for r in b["rows"]][-1] == (1460, 1824) and [r["pct"] for r in b["rows"]] == [100, 100, 100, 50, 100]
    assert all(r["pct"] == 0 for r in build.duration_bins([5000])["rows"])  # numai coadă: nicio bară, nicio împărțire la zero


def test_timeline_axis_keeps_labels_apart():
    axis = build.timeline_axis(date(2007, 1, 1), date(2026, 12, 20))
    assert [m["year"] for m in axis] == [2007, 2010, 2015, 2020] and [m["year"] for m in axis if m["narrow"]] == [2007, 2015]
    assert build.timeline_axis(date(2026, 1, 1), date(2026, 1, 1)) == [{"year": 2026, "x": 0, "narrow": True}]
    for start in range(1995, 2027):  # niciun reper sub eticheta primului an sau sub data ediției
        for end in range(start, 2050):
            marks = build.timeline_axis(date(start, 1, 1), date(end, 6, 30))[1:]
            assert sum(m["narrow"] for m in marks) <= 1


def test_timeline_labels_do_not_touch_in_the_browser(tmp_path):
    """Etichetele axei, măsurate în Chromium la 320 px (telefon) și la 646 px, imediat peste prag, pentru orice an de sfârșit."""
    sync_api = pytest.importorskip("playwright.sync_api")
    axes = []
    for start in (2007, 2009, 2024):
        for end in range(max(start, 2026), 2048):
            day = date(end, 11, 30)
            spans = "".join(f'<span class="{"" if m["narrow"] else "is-wide"}" style="left:{m["x"]}%">{m["year"]}</span>'
                            for m in build.timeline_axis(date(start, 1, 1), day))
            axes.append(f'<div class="infog-timeline"><div class="infog-tl-axis">{spans}<span class="is-end">{build.day_month_abbr(day)} {end}</span></div></div>')
    css = (Path(__file__).resolve().parent.parent / "static" / "buletin.css").read_text()
    page = tmp_path / "axe.html"
    page.write_text(f'<meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>{css}</style><body style="margin:0 16px">{"".join(axes)}')
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat")
        for width in (320, 646, 1280):
            p = browser.new_page(viewport={"width": width, "height": 600})
            p.goto(page.as_uri())
            gap = p.evaluate("""() => Math.min(...[...document.querySelectorAll('.infog-tl-axis')].map((a) => {
              const r = [...a.children].map((s) => s.getBoundingClientRect()).filter((x) => x.width);
              return Math.min(...r.slice(1).map((x, i) => x.left - r[i].right));
            }))""")
            assert gap >= 4, (width, gap)
        browser.close()


def test_timeline_lines_and_oldest_case(raw, statuses):
    """Linia unei proceduri: de la prima decizie la ultima sau la data ediției; cea mai veche deschisă, prima ca număr
    la aceeași zi."""
    report, case = _sanctions_report(raw, statuses)
    ro = next(s for s in report.statuses if s.country == "RO")
    cases = [case.model_copy(update={"number": f"INFR(2025)000{i}", "active": i != 3}) for i in (2, 1, 3)]
    rep = report.model_copy(update={"statuses": [ro.model_copy(update={"cases": cases}) if s.country == "RO" else s for s in report.statuses]})
    p = build.procedures_context([rep], DAY)
    assert [c["number"][-1] for c in p["cases"]] == ["1", "2", "3"] and p["longest"]["number"] == "INFR(2025)0001"
    assert all(abs(c["x"] + c["w"] - 100) < .01 for c in p["cases"][:2]) and p["cases"][2]["last"] == case.decisions[-1].date
    assert (p["n_open"], p["n_closed"], p["median_closed"]) == (2, 1, p["cases"][2]["days"])
    html = build._env().get_template("infografic-proceduri.html").render(root="../", **p)
    assert "Durată observată" in html and "Mediană" not in html and "Cea mai veche procedură deschisă" in html


def test_procedure_durations_do_not_depend_on_directive_order(raw, statuses):
    """Aceeași procedură la două directive, cu istorice parțiale: prima și ultima decizie sunt ale tuturor copiilor."""
    report, case = _sanctions_report(raw, statuses)
    first, last = case.decisions[0], case.decisions[-1]
    early = first.model_copy(update={"date": first.date - timedelta(days=400)})
    late = last.model_copy(update={"date": last.date + timedelta(days=30)})

    def rep(celex, decisions):
        ro = next(s for s in report.statuses if s.country == "RO")
        ro = ro.model_copy(update={"cases": [case.model_copy(update={"decisions": decisions, "active": False})]})
        return report.model_copy(update={"directive": report.directive.model_copy(update={"celex": celex}),
                                         "statuses": [ro if s.country == "RO" else s for s in report.statuses]})

    a, b = rep("32001L0001", [early, first]), rep("32001L0002", [first, late])
    one, two = build.procedures_context([a, b], DAY), build.procedures_context([b, a], DAY)
    assert one == two and one["cases"][0]["days"] == (late.date - early.date).days and one["cases"][0]["celex"] == "32001L0002"


def test_gallery_refuses_a_sheet_without_a_place():
    assert build.gallery_groups([{"kind": "an"}, {"kind": "scurt"}]) == [
        ("Situația la zi", [{"kind": "scurt"}]), ("Proceduri și sancțiuni", []), ("Ediții periodice", [{"kind": "an"}])]
    with pytest.raises(ValueError, match="fără loc în galerie"):
        build.gallery_groups([{"kind": "alta"}])


def test_sanctions_gallery_text():
    lump, pen, only_pen = {"lumps": [1], "penalties": []}, {"lumps": [1], "penalties": [1]}, {"lumps": [], "penalties": [1]}
    # Coperta, descrierea și fișa numără aceleași hotărâri, fără cele numai cu penalități.
    assert build.lump_line({"sheets": [lump, pen, only_pen]}) == "sume forfetare stabilite în două hotărâri"
    assert build.lump_line({"sheets": [lump, only_pen]}) == "sumă forfetară stabilită într-o hotărâre"
    two = {"sheets": [{"lumps": [1, 2], "penalties": []}, only_pen]}  # o hotărâre cu două sume
    assert build.lump_line(two) == "sume forfetare stabilite într-o hotărâre" and build.lump_counts(two) == (2, 1)
    assert build.sanctions_short({**two, "sheets": two["sheets"][:1]}) == "O hotărâre stabilește două sume forfetare."
    assert build.sanctions_short({"sheets": [lump], "judgments_ro": "o hotărâre"}) == "O hotărâre stabilește o sumă forfetară."
    assert build.sanctions_short({"sheets": [lump, pen], "judgments_ro": "două hotărâri"}) == (
        "Două hotărâri stabilesc sume forfetare. Penalitatea se adaugă separat. Totalul penalității nu apare în sursele consultate.")


def test_infographic_sheet_examples(raw, statuses, tmp_path, monkeypatch):
    """Exemplele fișelor „Legile față de termen” și „Cât durează procedurile”, după reguli fixe: cel mai recent
    prim act publicat după termen (la aceeași zi, după CELEX) și procedura închisă cel mai recent."""
    from pipeline import run
    from pipeline.models import Measure
    report, case = _sanctions_report(raw, statuses)
    d = report.directive
    ro = next(s for s in report.statuses if s.country == "RO")
    after = d.main_deadline + timedelta(days=40)

    def with_ro(rep, celex, measures, cases):
        ro2 = ro.model_copy(update={"measures": measures, "cases": cases})
        return rep.model_copy(update={"directive": rep.directive.model_copy(update={"celex": celex}),
                                      "statuses": [ro2 if s.country == "RO" else s for s in rep.statuses]})

    def act(title, day):
        return Measure(country="RO", celex=f"7{d.celex[1:]}ROU_{title[:3]}", title=title, journal_date=day)

    old, first, later = act("Legea veche", d.main_deadline - timedelta(days=4000)), act("Legea de probă", after), \
        act("Ordinul ulterior", after + timedelta(days=30))
    closed = case.model_copy(update={"number": "INFR(2025)9999", "active": False})
    rep = with_ro(report, d.celex, [old, later, first], [case, closed])
    today = after + timedelta(days=100)
    ex = build.timing_context([rep], today)["example"]
    assert (ex["act"], ex["published"], ex["deadline"], ex["days"]) == ("Legea de probă", after, d.main_deadline, 40)
    rc = build.procedures_context([rep], today)["recent_closed"]
    assert rc["number"] == "INFR(2025)9999"
    assert rc["days"] == (closed.decisions[-1].date - closed.decisions[0].date).days
    # La aceeași zi, CELEX-ul mai mare, în orice ordine a listei.
    twin = with_ro(report, d.celex[:-1] + "9", [act("Legea geamănă", after)], [case])
    assert build.timing_context([rep, twin], today)["example"]["act"] == "Legea geamănă"
    assert build.timing_context([twin, rep], today)["example"]["act"] == "Legea geamănă"
    # Un act publicat chiar la termen nu e un exemplu; nicio procedură închisă, niciun exemplu.
    on_time = with_ro(report, d.celex, [act("Legea la termen", d.main_deadline)], [case])
    assert build.timing_context([on_time], today)["example"] is None
    assert build.procedures_context([on_time], today)["recent_closed"] is None
    # Fișele construite arată exemplele.
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    site = build.build_site([rep.model_copy(update={"retrieved": today})], glossary, {}, _sanctions(case))
    timing = (site / "infografice" / "legile-fata-de-termen" / "index.html").read_text()
    assert "Legea de probă" in timing and "40 de zile după termen" in timing
    assert "INFR(2025)9999" in (site / "infografice" / "durata-procedurilor" / "index.html").read_text()


def test_methodology_page_states_the_rules_from_the_data(raw, statuses):
    report, _ = _sanctions_report(raw, statuses)
    human = content.load_auto_summaries(CONTENT / "summaries.yaml")["32023L2225"]  # citit de un om
    report = report.model_copy(update={"directive": report.directive.model_copy(update={"summary": human})})
    glossary = content.load_glossary(Path(__file__).resolve().parent.parent / "content" / "glossary.yaml")
    ctx = build.methodology_context([report], glossary, date(2026, 10, 1))
    assert ctx["n"] == 1 and sum(ctx["by_reason"].values()) == 1 and ctx["window"][0] == date(2024, 1, 1)
    assert [st for st, _, _ in ctx["stages"]] == build.WAFFLE_ORDER and len(ctx["stages"]) == len(Stage)
    html = build._env().get_template("metodologie.html").render(root="../", **ctx)
    # Fiecare stadiu cu eticheta lui oficială și textul din glosar, fiecare tip de procedură, data ultimei verificări săptămânale.
    for st, label, g in ctx["stages"]:
        assert f'<span class="pill st-{st.value}">{label}</span>' in html and str(escape(g.explain)) in html
    assert all(kind in html for kind in ctx["kinds_ro"]) and "ultima verificare: 1 octombrie 2026" in html
    # Fiecare intrare din cuprins duce la o secțiune; secțiunile care spun fapte din registre
    # au un rând de sursă (celelalte descriu site-ul însuși).
    toc = html.split('<nav class="met-toc"', 1)[1].split("</nav>", 1)[0]
    anchors = re.findall(r'<li><a href="#([a-z-]+)">', toc)
    assert len(anchors) == 16 and all(f'<h2 id="{a}" tabindex="-1">' in html for a in anchors)
    for a in ("directive", "surse", "stadiu", "termene", "masuri", "curte", "comparatie"):
        section = html.split(f'<h2 id="{a}" tabindex="-1">', 1)[1].split("</section>", 1)[0]
        assert re.search(r'class="src-line">Surse: <a href="https://[^"]+">[^<]+</a> <span data-volatil>\((preluat|verificat) la \d\d\.\d\d\.\d{4}\)</span>', section), a
    assert ctx["sources"]["glossary"] and "(verificat la " in html.split('<h2 id="stadiu" tabindex="-1">', 1)[1].split("<h3>Regulile</h3>", 1)[0]
    # Termenul din presă e explicat o dată, aici; Proceduri, Presă și fișele directivelor trimit la ancora lui.
    term = glossary.terms["infringement"]
    assert f'<h3 id="infringement" tabindex="-1">{term.title}</h3>' in html and str(escape(term.explain)) in html
    assert all((build.ROOT / "templates" / f"{page}.html").read_text().count('metodologie/#infringement"') == 1
               for page in ("proceduri", "presa", "directive"))
    portal = next(s for s in ctx["sources"]["glossary"]
                  if str(s.url) == "https://ec.europa.eu/implementing-eu-law/home/ro")
    assert portal.retrieved == date(2027, 1, 2)
    assert f'href="{portal.url}">{portal.label}</a> <span data-volatil>(verificat la 02.01.2027)</span>' in html
    # România față de majoritate: cele trei numere ale primei pagini într-o propoziție care se citește fără script.
    cmp = build.home_context([report], {})["compare_counts"]
    assert ctx["compare_counts"] == cmp and sum(cmp.values()) == 1
    assert (f"La <span data-volatil>4 octombrie 2026</span>, din 1 directivă urmărită, România este „înainte” la {cmp['ahead']}, „la fel” la {cmp['same']} "
            f"și „în urmă” la {cmp['behind']}.") in html
    # Singurul "transpus" de pe pagină este propoziția care spune că site-ul nu îl spune niciodată.
    assert html.count("transpus") == html.count("„transpusă”") + html.count("transpusă complet și corect") == 2
    assert 'href="../metodologie/" aria-current="page"' in html
    # Singura directivă din datele de test: rezumat verificat de un om, titlu românesc, nicio procedură mutată, urmărită după termen.
    assert (ctx["n_human"], ctx["n_auto"], ctx["n_none"], ctx["n_english"], ctx["n_refiled"]) == (1, 0, 0, 0, 0)
    assert "1 rezumat este verificat de un om, față de sursă" in html and "automat, de un model AI" not in html
    assert "titlu în română" not in html and "Excepția de la regulă" not in html and "rămân în listă printr-un termen" not in html

    # Nicio dată a verificării săptămânale, o directivă încă fără rezumat, una cu titlu englezesc, o procedură mutată de mână.
    bare = report.model_copy(deep=True)
    bare.directive.summary, bare.directive.title_in_english, bare.directive.tracked_reason = None, True, "open_case"
    next(c for s in bare.statuses for c in s.cases).filed_under = "31991L0031"
    ctx = build.methodology_context([report, bare], glossary, None)
    assert (ctx["n"], ctx["n_human"], ctx["n_none"], ctx["n_english"], ctx["n_refiled"]) == (2, 1, 1, 1, 1)
    assert ctx["by_reason"]["deadline"] == ctx["by_reason"]["open_case"] == 1 and ctx["by_reason"]["partial"] == 0
    html = build._env().get_template("metodologie.html").render(root="../", **ctx)
    assert "(ultima verificare:" not in html and "1 directivă nu are încă rezumat" in html
    assert "1 directivă veche nu are titlu în română" in html and "Excepția de la regulă" in html and "1 cauză trecută în registru la o altă directivă" in html


def test_struck_off_case_is_labelled():
    # C-455/22: ordonanța din 17.01.2024, publicată numai ca anunț (CB).
    plain = ("Ordonanța președintelui Camerei a șaptea din 17 ianuarie 2024 – Comisia Europeană/România "
             "(Cauza C-455/22) Limba de procedură: româna Președintele Camerei a șaptea a dispus radierea cauzei. ( 1 ) JO C 318")
    points = court.operative_part(plain)
    assert points == ["Președintele Camerei a șaptea a dispus radierea cauzei."]
    assert court.outcome(points) == "Cauza a fost radiată din registrul Curții, fără hotărâre"
    assert court.sanctions(points) == []




@pytest.mark.parametrize("labels, first_only", [
    (["Sesizarea Curții, art. 258 TFUE"], True),  # numai art. 258: nicio sumă la o primă sesizare
    (["Sesizarea Curții, art. 258/260(3) TFUE"], False),  # necomunicare: sume cerute deja
    # O decizie ulterioară care păstrează stadiul nu numește articolul; sesizarea a cerut totuși sume.
    (["Sesizarea Curții, art. 258/260(3) TFUE", "Adaptarea sancțiunilor financiare"], False),
])
def test_pending_first_referral_with_or_without_sums(raw, statuses, labels, first_only):
    report, case = _sanctions_report(raw, statuses)
    ro = next(s for s in report.statuses if s.country == "RO")
    other = case.model_copy(deep=True, update={"number": "INFR(2026)9999"})
    # Numai sesizarea are numărul de la Curte, ca în registru (BG INFR(2024)0150, verificat la 2026-10-31).
    other.decisions[-1:] = [Decision(date=date(2026, 3, 2 + i), stage=Stage.referred, label_ro=label,
                                     court_case="C-2/26" if label.startswith("Sesizarea") else None)
                            for i, label in enumerate(labels)]
    ro = ro.model_copy(update={"cases": [case, other]})
    report = report.model_copy(update={"statuses": [ro if s.country == "RO" else s for s in report.statuses]})
    ctx = build.sanctions_context([report], {}, _sanctions(case))
    assert [(p["court_case"], p["date"]) for p in ctx["pending"]] == [("C-2/26", date(2026, 3, 2))]
    assert ctx["pending_first_only"] is first_only and [p["sums_first"] for p in ctx["pending"]] == [not first_only]
    # Data rândului este decizia Comisiei de sesizare; numărul cauzei poartă legătura din registru, când o are.
    env = build._env()
    assert ctx["pending"][0]["court_url"] is None
    html = env.get_template("sanctiuni.html").render(root="../", **ctx)
    assert "<span>Comisia a decis sesizarea Curții</span>" in html and 'cauza <span class="code">C-2/26</span>' in html
    linked = {**ctx, "pending": [{**ctx["pending"][0], "court_url": "https://curia.europa.eu/juris/liste.jsf?num=C-2/26"}]}
    assert ('cauza <a class="ext-nw" href="https://curia.europa.eu/juris/liste.jsf?num=C-2/26"><span class="nw code">C-2/26</span></a>'
            in env.get_template("sanctiuni.html").render(root="../", **linked))


def test_pending_counts_add_up():
    """Nota listei sesizărilor fără hotărâre împarte cauzele după temei (fosta casetă „Decizii de sesizare”)."""
    text = open(build.ROOT / "templates" / "sanctiuni.html").read()
    note = build._env().from_string(text.split('<p class="note">{% set np')[1].split("</p>")[0].join(["{% set np", ""]))
    pending = [{"second": True, "sums_first": False}, {"second": False, "sums_first": True},
               {"second": False, "sums_first": False}, {"second": False, "sums_first": False}]
    assert note.render(pending=pending, pending_numbered=4, pending_first_only=False).endswith(
        ". 1 la a doua sesizare (art. 260 alin. (2) TFUE), 1 la prima sesizare cu cerere de sancțiuni pecuniare (art. 260 alin. (3) TFUE), "
        "2 la prima sesizare în temeiul art. 258 TFUE.")


def test_pending_note_says_referral_not_at_court():
    """„Comisia a decis sesizarea Curții” (niciodată „la Curte”), la singular și la plural, cu câte au număr de cauză,
    și procedurile încă în stadiul sesizării în care Curtea s-a pronunțat deja."""
    text = open(build.ROOT / "templates" / "sanctiuni.html").read()
    note = build._env().from_string(text.split('<p class="note">{% set np')[1].split("</p>")[0].join(["{% set np", ""]))
    src = text.split("{% if ruled_open.n %}")[1].split("{% if pending_note %}")[0]
    ruled = build._env().from_string("{% if ruled_open.n %}" + src)
    p = {"second": False, "sums_first": False}
    assert note.render(pending=[], pending_numbered=0, pending_first_only=True) == (
        "Comisia nu a decis sesizarea Curții de Justiție în nicio cauză împotriva României care să nu aibă încă o hotărâre.")
    one = note.render(pending=[p], pending_numbered=0, pending_first_only=True)
    assert one.startswith("Comisia a decis sesizarea Curții de Justiție într-o cauză împotriva României care nu are încă o hotărâre;")
    assert "registrul nu dă încă numărul de la Curte al cauzei. Este la prima sesizare, în temeiul art. 258 TFUE:" in one and "Toate" not in one
    four = note.render(pending=[p] * 4, pending_numbered=3, pending_first_only=True)
    assert four.startswith("Comisia a decis sesizarea Curții de Justiție în patru cauze împotriva României care nu au încă o hotărâre; "
                           "pentru trei, registrul dă numărul cauzei de la Curte. Toate sunt la prima sesizare, în temeiul art. 258 TFUE: în astfel de cauze Curtea poate constata")
    assert "pentru una, registrul" in note.render(pending=[p] * 2, pending_numbered=1, pending_first_only=False)
    assert "; pentru toate, registrul dă numărul cauzei de la Curte." in note.render(pending=[p] * 2, pending_numbered=2, pending_first_only=False)
    assert "hotărâre; registrul dă numărul cauzei de la Curte. Este la prima" in note.render(pending=[p], pending_numbered=1, pending_first_only=True)
    assert "la Curte acum" not in text and "sunt la Curtea de Justiție" not in text
    assert ruled.render(ruled_open={"n": 0, "judgments": True}) == ""
    assert ruled.render(ruled_open={"n": 1, "judgments": True}) == (
        " Pentru directivele urmărite, registrul mai arată o procedură deschisă în stadiul sesizării Curții în care Curtea "
        "s-a pronunțat deja (o hotărâre), deci nu este listată aici.")
    assert "(decizii publicate în EUR-Lex), deci nu sunt listate" in ruled.render(ruled_open={"n": 2, "judgments": False})


def test_directive_page_says_romanias_stage_once_under_the_title(raw, statuses):
    """Reperul scurt stă sub titlu, iar panoul complet după texte (D-018), cu o propoziție: stadiul României și câte state îl au. D-005 o reia, la fel,
    la începutul secțiunii celor 27 de state (cronologia o desparte acum de antet), cu legătura spre tabel."""
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    report = _home_report(raw, statuses)
    human = content.load_auto_summaries(CONTENT / "summaries.yaml")["32023L2225"]  # citit de un om
    report = report.model_copy(update={"directive": report.directive.model_copy(update={"summary": human})})
    html = build._env().get_template("directive.html").render(root="../../", **build._context(report, glossary, {}))
    assert html.count('class="ro-now"') == 1
    assert f'<p class="lead">{human.text}</p>' in html
    assert html.index("</h1>") < html.index('class="ro-quick"') < html.index('class="lead"') < html.index('class="ro-now"') < html.index('id="eu-h"')
    assert "Verificat de un om" in html and "despre-textele-automate" not in html
    sentence = re.sub(r"<[^>]+>", "", re.search(r'<p class="ro-now">(.*?)</p>', html, re.S)[1])
    ro = statuses["RO"]
    peers = sum(s.stage == ro.stage for s in statuses.values()) - 1
    assert peers > 0 and sentence == f"România: {ro.stage_label_ro}, împreună cu încă {build.cate(peers, 'stat', 'state')}."
    eu = html[html.index('id="eu-h"'):html.index('<section', html.index('id="eu-h"'))]
    prose = re.sub(r"<[^>]+>", "", re.search(r'<p class="prose">(.*?)</p>', eu, re.S)[1])
    assert prose.startswith(sentence[:-1] + ". Apasă un stat pe hartă") and 'href="#tabel-state"' in eu
    assert 'id="tabel-state"' in eu  # tabelul pe state stă în secțiunea celor 27, nu în „Despre date”
    # Singură la stadiul ei: cealaltă formulare, tot o propoziție.
    alone = report.model_copy(update={"statuses": [s if s.country == "RO" else s.model_copy(update={"stage": Stage.not_due})
                                                    for s in report.statuses]})
    assert ro.stage != Stage.not_due  # datele de test: România are o procedură deschisă, celelalte sunt mutate în altă parte
    html = build._env().get_template("directive.html").render(root="../../", **build._context(alone, glossary, {}))
    sentence = re.sub(r"<[^>]+>", "", re.search(r'<p class="ro-now">(.*?)</p>', html, re.S)[1])
    assert sentence == f"România: {ro.stage_label_ro}, singurul stat în acest stadiu."
    assert "singurul stat în acest stadiu. Apasă" in re.sub(r"<[^>]+>", "", html)


def test_lead_case_is_the_case_that_gives_the_stage():
    """status.lead_case: aceeași procedură pentru stadiu (country_status) și pentru dovada din panoul României."""
    from pipeline.status import lead_case
    deadline = date(2020, 1, 1)

    def case(n, active, *decs, stage=Stage.formal_notice):
        return Case(number=f"INFR(20{n:02d})0001", country="RO", title="t", active=active, kind=CaseKind.non_communication,
                    kind_ro="x", stage=stage, decisions=[Decision(date=d, stage=st, label_ro=label) for d, st, label in decs])
    fn = (Stage.formal_notice, "Punere în întârziere, art. 258 TFUE")
    closed = (Stage.case_closed, "Clasarea cauzei")
    # Două proceduri închise în aceeași zi: contează numai cea deschisă după termenul principal.
    before = case(18, False, (date(2018, 1, 1), *fn), (date(2021, 5, 1), *closed), stage=Stage.case_closed)
    after = case(20, False, (date(2020, 3, 1), *fn), (date(2021, 5, 1), *closed), stage=Stage.case_closed)
    assert lead_case([before, after], deadline) is after and lead_case([after, before], deadline) is after
    assert lead_case([before], deadline) is None and lead_case([after], None) is None
    # O procedură deschisă fără decizii stabilește stadiul și o arată și panoul.
    bare = case(21, True)
    assert lead_case([after, bare], deadline) is bare
    # Mai multe deschise: cea mai avansată.
    ro_ = case(22, True, (date(2022, 1, 1), *fn), (date(2022, 6, 1), Stage.reasoned_opinion, "Aviz motivat, art. 258 TFUE"),
               stage=Stage.reasoned_opinion)
    assert lead_case([bare, ro_, case(23, True, (date(2023, 1, 1), *fn))], deadline) is ro_


def test_directive_file_panel_timeline_and_drawers(raw, statuses):
    """D-005 B: panoul spune eticheta reală a ultimei decizii (o retragere nu e o clasare), fiecare decizie de pe axă
    trimite la fișa cauzei, iar o procedură închisă care nu dă stadiul stă în sertarul ei, nu pe axă."""
    from pipeline.models import DirectiveReport
    from pipeline.status import country_status
    from pipeline.themis import PUBLIC_CASE
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    d = make_directive(ENTRY, raw, DAY)
    assert d.main_deadline == date(2025, 11, 20)

    def case(number, *decs):
        return Case(number=number, country="RO", title="t", active=False, kind=CaseKind.non_communication, kind_ro="x",
                    stage=Stage.case_closed, decisions=[Decision(date=dd, stage=st, label_ro=label) for dd, st, label in decs])
    lead = case("INFR(2025)0101", (date(2026, 1, 28), Stage.formal_notice, "Punere în întârziere, art. 258 TFUE"),
                (date(2026, 6, 1), Stage.reasoned_opinion, "Desistare"))
    other = case("INFR(2025)0102", (date(2026, 1, 29), Stage.formal_notice, "Punere în întârziere, art. 258 TFUE"),
                 (date(2026, 3, 1), Stage.case_closed, "Clasarea cauzei"))
    ro = country_status(d, "RO", [], [lead, other], DAY)
    assert ro.stage == Stage.case_closed and ro.stage_date == date(2026, 6, 1)
    rep = DirectiveReport(directive=d, retrieved=DAY, statuses=[ro if s.country == "RO" else s for s in statuses.values()])
    ctx = build._context(rep, glossary, {})
    assert ctx["ro_lead"] is not None and ctx["ro_lead"].number == lead.number
    assert [c.number for c, _, _ in ctx["closed_cases"]] == [other.number]
    html = build._env().get_template("directive.html").render(root="../../", **ctx)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html))
    assert "Clasarea din" not in text
    assert "Procedură închisă. Ultima decizie în registrul Comisiei: Desistare, 1 iunie 2026" in text
    assert f'href="{escape(PUBLIC_CASE.format(number=lead.number))}">{lead.number} în registrul Comisiei' in html
    # Axa: deciziile procedurii care dă stadiul, fiecare cu legătura spre fișa cauzei; retragerea nu e o etichetă de stadiu.
    axis = _timeline_axis(html)
    assert axis.count(f'href="{escape(PUBLIC_CASE.format(number=lead.number))}">{lead.number}</a>') == 2
    assert other.number not in axis
    assert '<span class="cal-dec">Desistare</span>' in axis and "procedura s-a închis" in axis
    # Sertarul: cealaltă procedură, cu toate deciziile ei și fișa din registru.
    drawer = html[html.index('class="closed-cases"'):html.index('</section>', html.index('class="closed-cases"'))]
    assert "Altă procedură, închisă" in drawer and "Proceduri anterioare" not in html
    assert drawer.count("Punere în întârziere, art. 258 TFUE") == 1 and "Clasarea cauzei" in drawer
    assert f"Fișa cauzei {other.number} în registrul Comisiei" in drawer
    # Ordinea fișei (D-005 B).
    order = ['class="back-link"', 'id="h-title"', 'id="h-ro-status"', 'class="file-facts"', 'class="file-nav"',
             'id="tl-h"', 'id="eu-h"', 'id="tabel-state"', 'id="share-h"', 'id="about-h"']
    assert [html.index(x) for x in order] == sorted(html.index(x) for x in order)


def test_decision_and_court_labels_on_the_timeline():
    """Eticheta trimite la definiția stadiului numai când decizia este trecerea în el; o ordonanță e numită ordonanță."""
    from pipeline.models import CourtRuling
    lab = lambda label, st=Stage.reasoned_opinion: build.stage_decision(Decision(date=DAY, stage=st, label_ro=label))  # noqa: E731
    assert lab("Aviz motivat, art. 258 TFUE") and lab("A doua punere în întârziere suplimentară, art. 258 TFUE")
    assert lab("Punere în întârziere, art. 260 TFUE", Stage.fines) and lab("Clasarea cauzei", Stage.case_closed)
    assert not lab("Desistare") and not lab("Referral to Court Art. 258-260(3) TFEU Deferral (formularea Comisiei, în engleză)")
    assert not lab("Adaptarea sancțiunilor financiare", Stage.referred) and not lab("Partial withdrawal", Stage.referred)
    src = [Source(label="x", url="https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:62022CO0069", retrieved=DAY)]
    order = CourtRuling(celex="62022CO0069", kind="order", date=DAY, ecli=None, outcome_ro=None, operative_ro=[],
                        sanctions_ro=[], sources=src)
    assert build.court_title(order, "C-69/22") == "Ordonanța Curții de Justiție, cauza C-69/22"
    assert build.court_title(order.model_copy(update={"kind": "judgment"}), "C-69/22").startswith("Hotărârea")


def _timeline_axis(html):
    """Axa cronologiei, fără sertarele procedurilor închise: de la lista ei până la sertare sau la sfârșitul secțiunii
    (listele imbricate, ca dispozitivul unei hotărâri, rămân înăuntru)."""
    start = html.index('<ol class="cal')
    ends = [html.index(x, start) for x in ('class="closed-cases"', '</section>') if x in html[start:]]
    return html[start:min(ends)]


def test_court_ruling_appears_once_on_the_timeline(raw, statuses):
    """Hotărârea Curții dintr-o procedură a României stă o singură dată pe axă, cu legătura spre fișa cauzei Comisiei."""
    report, case = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    html = build._env().get_template("directive.html").render(root="../../", **build._context(report, glossary, {}))
    axis = _timeline_axis(html)
    assert axis.count("Hotărârea Curții de Justiție, cauza C-1/26") == 1
    row = axis[axis.index("Hotărârea Curții de Justiție, cauza C-1/26"):]
    assert f">{case.number}</a>" in row[:row.index("</li>")]


def test_withdrawn_referral_reads_as_withdrawn_on_the_directive_page(raw, statuses):
    # Retragerea din registru ("Desistare") nu are număr de la Curte; încheie sesizarea dinaintea ei.
    # Forma lui SI C-357/15 (2012/19): retrasă, nicio ordonanță publicată în EUR-Lex (verificat la 2026-11-01).
    report, case = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    referral = Decision(date=date(2026, 2, 1), stage=Stage.referred, label_ro="Sesizarea Curții, art. 258 TFUE",
                        court_case="C-9/26")
    desist = Decision(date=date(2026, 3, 1), stage=Stage.reasoned_opinion, label_ro="Desistare", withdraws_referral=True)
    for decisions, withdrawn in [([referral], False), ([referral, desist], True)]:
        other = case.model_copy(deep=True, update={"number": "INFR(2026)0009", "decisions": case.decisions[:2] + decisions})
        assert (build.withdrawal(other, other.decisions[2]) is not None) is withdrawn
        ro = next(s for s in report.statuses if s.country == "RO").model_copy(update={"cases": [other]})
        rep = report.model_copy(update={"statuses": [ro if s.country == "RO" else s for s in report.statuses]})
        html = build._env().get_template("directive.html").render(root="../../", **build._context(rep, glossary, {}))
        assert ("Comisia și-a retras acțiunea de la Curte la 01.03.2026" in html) is withdrawn
        assert ("Nicio hotărâre sau ordonanță a Curții în cauza C-9/26" in html) is not withdrawn
        # Lista cauzelor României de la Curte spune la fel; o cauză retrasă nu este o anomalie de tipul „deschisă după Curte”.
        assert ("Comisia și-a retras acțiunea de la Curte la 01.03.2026 („Desistare”, în registrul Comisiei); "
                "nicio ordonanță publicată" in html) is withdrawn
        assert ("nicio hotărâre sau ordonanță publicată în EUR-Lex" in html) is not withdrawn
        assert "figurează în continuare ca deschisă" not in html
    # Retrasă după ordonanța Curții: se arată ordonanța, nu retragerea.
    ruled = referral.model_copy(update={"court_ruling": case.decisions[-1].court_ruling})
    other = case.model_copy(deep=True, update={"number": "INFR(2026)0009", "decisions": case.decisions[:2] + [ruled, desist]})
    ro = next(s for s in report.statuses if s.country == "RO").model_copy(update={"cases": [other]})
    rep = report.model_copy(update={"statuses": [ro if s.country == "RO" else s for s in report.statuses]})
    html = build._env().get_template("directive.html").render(root="../../", **build._context(rep, glossary, {}))
    assert "și-a retras" not in html and "Cauza C-9/26 s-a încheiat prin hotărârea Curții" in html


def test_withdrawal_stops_at_the_next_referral():
    first = Decision(date=date(2020, 1, 1), stage=Stage.referred, label_ro="Sesizarea Curții", court_case="C-1/20")
    letter = Decision(date=date(2021, 1, 1), stage=Stage.fines, label_ro="Punere în întârziere, art. 260")
    second = Decision(date=date(2022, 1, 1), stage=Stage.fines, label_ro="Sesizarea Curții, art. 260", court_case="C-2/22")
    desist = Decision(date=date(2023, 1, 1), stage=Stage.fines, label_ro="Desistare", withdraws_referral=True)
    case = Case(number="INFR(2019)0001", country="RO", title="t", active=True, kind=CaseKind.non_communication,
                kind_ro="x", decisions=[first, letter, second, desist])
    assert build.withdrawal(case, first) is None and build.withdrawal(case, second) is desist
    with pytest.raises(ValueError):
        build.withdrawal(case, first.model_copy())


def test_english_title_filed_as_romanian_is_marked_english():
    # Cellar întoarce titlul englezesc al 92/13 drept titlul ei românesc.
    raw = {"results": {"bindings": [{"title": {"value": "Council Directive 92/13/EEC of 25 February 1992 coordinating the laws"}}]}}
    assert cellar.parse_title(raw) == ("Council Directive 92/13/EEC of 25 February 1992 coordinating the laws", True)


def test_card_title_size_steps_down_with_length():
    from pipeline.build import CARD_TITLE_SIZES, card_title_px
    sizes = [card_title_px(" ".join(["cuvânt"] * n), 160) for n in range(2, 80, 2)]  # cuvinte, așa cum le rupe browserul pe rânduri
    assert sizes[0] == CARD_TITLE_SIZES[0]
    assert sizes == sorted(sizes, reverse=True)
    assert sizes[-1] == CARD_TITLE_SIZES[-1]  # cam 550 de caractere: cea mai mică mărime


def test_card_title_budget_follows_the_lines_under_the_title():
    # Bugetul titlului este ce lasă rândurile de sub el pe acel card: o etichetă de stadiu sau o notă mai
    # lungă îl micșorează, un subsol pe un singur rând îl mărește.
    from pipeline.build import card_title_budget
    from pipeline.models import STAGE_LABEL_RO
    act, peer = "Directiva 2023/2225 · termen 20 noiembrie 2025", "încă 15 state în aceeași situație"
    referred = card_title_budget(2, act, f"România: {STAGE_LABEL_RO[Stage.referred]}", peer)
    assert card_title_budget(2, act, f"România: {STAGE_LABEL_RO[Stage.fines]}", peer) < referred
    assert card_title_budget(2, act, f"România: {STAGE_LABEL_RO[Stage.referred]}", "decizia Comisiei din 1 octombrie 2026 · " + peer) < referred
    assert card_title_budget(1, act, f"România: {STAGE_LABEL_RO[Stage.referred]}", peer) > referred


def test_qualifier_without_reference_reported_only_when_lost():
    fd = "http://publications.europa.eu/resource/authority/fd_361"
    kept = cellar.parse_date_notes(_sparql([
        {"d": "2020-12-28", "note": f"{{AU+TARD|{fd}/AU}}"},
        {"d": "2020-12-28", "note": f"{{AU+TARD|{fd}/AU}} {{ART|{fd}/ART}} 5"},
    ]))[date(2020, 12, 28)]
    assert kept["at_latest"] and not kept["unparsed"]
    lost = cellar.parse_date_notes(_sparql([
        {"d": "2020-12-28", "note": f"{{AU+TARD|{fd}/AU}}"},
        {"d": "2020-12-28", "note": f"{{V|{fd}/V}} {{ART|{fd}/ART}} 5"},
    ]))[date(2020, 12, 28)]
    assert not lost["at_latest"] and lost["unparsed"] == ["{o mențiune pe un rând fără trimitere}"]


def test_english_title_variants_are_recognised():
    for t in ("First Council Directive 68/151/EEC", "Commission Implementing Directive (EU) 2020/177",
              "European Parliament and Council Directive 94/62/EC", "Commission Delegated Directive (EU) 2023/1"):
        assert cellar.ENGLISH_TITLE.match(t), t
    assert not cellar.ENGLISH_TITLE.match("Directiva (UE) 2023/2225 a Parlamentului European")


def test_title_from_romanian_text():
    import xml.etree.ElementTree as ET
    from pipeline import texts
    page = lambda *ps: ET.fromstring("<body>" + "".join(f"<p>{p}</p>" for p in ps) + "</body>")
    root = page("DIRECTIVA 92/13/CEE A CONSILIULUI", "din 25 februarie 1992", "privind coordonarea actelor")
    assert texts.title(root) == "Directiva 92/13/CEE a Consiliului din 25 februarie 1992 privind coordonarea actelor"
    # așezat altfel (doi autori sau niciun rând de subiect după dată): mai bine niciun titlu decât unul greșit
    assert texts.title(page("DIRECTIVA 2000/1/CE A PARLAMENTULUI EUROPEAN ȘI A CONSILIULUI", "din 1 ianuarie 2000", "privind x")) is None
    assert texts.title(page("DIRECTIVA 92/13/CEE A CONSILIULUI", "din 25 februarie 1992", "CONSILIUL COMUNITĂȚILOR")) is None
    assert texts.title(None) is None


def test_english_directive_text_link_passes_the_format_check():
    assert build.EURLEX_URL.match("https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:31975L0442")
    assert not build.EURLEX_URL.match("https://eur-lex.europa.eu/legal-content/EN/LSU/?uri=CELEX:31975L0442")


AUTO = {"celex": "32023L2225", "basis": "sinteza", "checked": "2026-11-01",
        "text": "Prima propoziție. A doua propoziție.",
        "sources": [{"label": "EUR-Lex, sinteza oficială", "url": "https://eur-lex.europa.eu/legal-content/RO/LSU/?uri=CELEX:32023L2225"}]}


def test_auto_summaries_load_and_reject_bad_entries(tmp_path):
    f = tmp_path / "summaries.yaml"
    f.write_text(yaml.safe_dump([AUTO]))
    s = content.load_auto_summaries(f)["32023L2225"]
    assert s.reviewed == "auto" and s.basis == "sinteza" and s.checked == date(2026, 11, 1)
    for bad, why in (([AUTO, AUTO], "de două ori"), ([{**AUTO, "sources": []}], "nu are sursă"),
                     ([{k: v for k, v in AUTO.items() if k != "basis"}], "nu are basis"),
                     ([{**AUTO, "reviewers": ["Fable 5.2"]}], "cel puțin doi recenzenți"),
                     ([{**AUTO, "reviewers": ["Fable 5.2", "Fable 5.2"]}], "de două ori"),
                     ([{**AUTO, "reviewers": ["Fable 5.2", " Fable 5.2 "]}], "de două ori"),
                     ([{**AUTO, "reviewers": False}], "listă de nume"),
                     ([{**AUTO, "reviewers": []}], "cel puțin doi recenzenți"),
                     ([{**AUTO, "reviewers": ["Fable 5.2", ""]}], "listă de nume"),
                     ([{**AUTO, "reviewed": "om", "reviewers": ["Fable 5.2", "GPT-6.2 Astra"]}], "citit de un om")):
        f.write_text(yaml.safe_dump(bad))
        with pytest.raises(ValueError, match=why):
            content.load_auto_summaries(f)


def test_summary_note_shows_the_reviewer_threshold(tmp_path):
    """Recenzenții fiecărui rezumat (cele mai vechi, fără listă, au avut doi); nota arată numai pragul (D-021)."""
    f = tmp_path / "summaries.yaml"
    f.write_text(yaml.safe_dump([AUTO]))
    assert content.load_auto_summaries(f)["32023L2225"].reviewers == []
    f.write_text(yaml.safe_dump([{**AUTO, "reviewers": ["Fable 5.2", "GPT-6.2 Astra", "Gemini 4 Carbon"]}]))
    three = content.load_auto_summaries(f)["32023L2225"]
    assert len(three.reviewers) == 3 and three.reviewers[0] == "Fable 5.2"
    assert [build.number_word_f(n) for n in (2, 3, 7)] == ["două", "trei", "7"]
    assert "de cel puțin două modele AI independente" in build.text_note(three, None, None)["lines"][0]  # D-021: pragul, nu numărul


def test_the_content_files_no_other_test_opens_load():
    """Fiecare rulare le citește pe aceste două așa cum sunt, iar unul care nu se poate citi o oprește. Niciun alt test nu le deschidea:
    rezumatul pentru 2026/2610 avea două puncte într-un text fără ghilimele (2026-11-27) și numai rularea zilnică ar fi semnalat."""
    assert content.load_auto_summaries(CONTENT / "summaries.yaml")
    assert content.load_sanctions(CONTENT / "sanctiuni.yaml").cases


def test_a_directive_gets_its_summary_from_summaries_yaml(raw, tmp_path):
    f = tmp_path / "summaries.yaml"
    f.write_text(yaml.safe_dump([AUTO]))
    auto = content.load_auto_summaries(f)["32023L2225"]
    assert make_directive(ENTRY, raw, DAY, auto_summary=auto).summary.reviewed == "auto"
    d = make_directive(None, raw, DAY, "32023L2225", auto_summary=auto)
    assert d.summary.reviewed == "auto"
    assert make_directive(ENTRY, raw, DAY).summary is None


def test_summary_of_a_directive_no_longer_tracked_is_reported_not_fatal(capsys):
    from pipeline.run import report_untracked
    assert report_untracked({"31975L0442": 1, "32023L2225": 2}, {"32023L2225": 0}) == ["31975L0442"]
    assert capsys.readouterr().out == "31975L0442: rezumat în content/summaries.yaml; actul nu mai este urmărit\n"


def test_name_from_the_printed_92_13_title():
    title = ("Directiva 92/13/CEE a Consiliului din 25 februarie 1992 privind coordonarea actelor cu putere de lege și "
             "actelor administrative referitoare la aplicarea normelor comunitare cu privire la procedurile de achiziții "
             "publice ale entităților care desfășoară activități în sectoarele apei, energiei, transporturilor și "
             "telecomunicațiilor")
    name = cellar.short_name(title)
    assert name.startswith("Coordonarea actelor cu putere de lege") and name.endswith("transporturilor și telecomunicațiilor")


def test_summary_archive_appears_only_when_complete(tmp_path, monkeypatch):
    from pipeline import lsu
    monkeypatch.setattr(lsu, "FOLDER", tmp_path)

    class Resp:
        def __init__(self, content, status=200): self.content, self.status_code = content, status
        def raise_for_status(self): pass
        def json(self): return {"results": {"bindings": [{"c": {"value": c}, "i": {"value": u}}
                                                         for c, u in (("32019L2161", "a"), ("32019L2161", "b"), ("*", "c"))]}}

    class Client:
        def post(self, *a, **k): return Resp(b"")
        def get(self, url, **k): return Resp(b"<html>" + url.encode())

    kept = tmp_path / "32023L2225.1.ron.xhtml.gz"
    kept.write_bytes(b"arhivat mai devreme")  # arhiva altei directive: un CELEX ciudat din răspuns nu o atinge niciodată
    write, written = Path.write_bytes, []

    def disk_fails_on_the_second_file(self, data):
        written.append(self)
        if len(written) == 2:
            raise OSError("disc plin")
        return write(self, data)

    monkeypatch.setattr(Path, "write_bytes", disk_fails_on_the_second_file)
    with pytest.raises(OSError):
        lsu.fetch_missing(Client(), ["32019L2161"])
    assert not lsu.archived("32019L2161")  # primul fișier a fost scris, dar nu sub un nume care îl marchează ca terminat
    monkeypatch.setattr(Path, "write_bytes", write)
    rename, renamed = Path.rename, []

    def rename_fails_after_the_first(self, target):
        renamed.append(self)
        if len(renamed) == 2:
            raise OSError("întrerupt")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", rename_fails_after_the_first)
    with pytest.raises(OSError):
        lsu.fetch_missing(Client(), ["32019L2161"])
    assert not lsu.archived("32019L2161")  # un fișier redenumit, dar nu primul: încă neterminat
    monkeypatch.setattr(Path, "rename", rename)
    (tmp_path / "32019L2161.3.ron.xhtml.gz").write_bytes(b"dintr-o rulare mai veche")  # un fișier ulterior fără primul
    assert lsu.fetch_missing(Client(), ["32019L2161", "32019L2161"]) == ["32019L2161"]  # listat de două ori, făcut o dată
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "32019L2161.1.ron.xhtml.gz", "32019L2161.2.ron.xhtml.gz", kept.name]  # nimic învechit păstrat, nimic altceva pierdut


def test_mae_claims_render_under_romanias_cases(raw, statuses):
    """Raportarea MAE este citată cu raportul, rândul și data preluării; notele spun când procedura a ieșit din
    anexă, când a decis Comisia după raport și când a clasat cauza."""
    from pipeline.models import DirectiveReport, MaeClaim
    d = make_directive(ENTRY, raw, DAY)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    src = Source(label="MAE, Anexa nr. 2 la Raportul privind reprezentarea – 31 martie 2026",
                 url="https://www.mae.ro/node/68149", retrieved=date(2026, 11, 11))
    base = statuses["RO"].cases[0]

    def claim(edition, **kw):
        return MaeClaim(edition=edition, row=4, claim="Transpunere totală",
                        note_ro="Toate măsurile naționale de transpunere au fost comunicate Comisiei.",
                        stage_ro="Etapa I", latest_edition=date(2026, 9, 30), sources=[src], **kw)

    closed = Decision(date=date(2026, 10, 1), stage=Stage.case_closed, label_ro="Clasarea cauzei")
    cases = [
        base.model_copy(deep=True, update={"number": "INFR(2026)0001", "mae": claim(date(2026, 9, 30))}),
        base.model_copy(deep=True, update={"number": "INFR(2026)0002", "mae": claim(date(2026, 3, 31), decided_after=True)}),
        base.model_copy(deep=True, update={"number": "INFR(2026)0003", "active": False, "decisions": [*base.decisions, closed],
                                           "mae": claim(date(2026, 9, 30), decided_after=True)}),
    ]
    ro = statuses["RO"].model_copy(update={"cases": cases})
    report = DirectiveReport(directive=d, retrieved=DAY, statuses=[ro if s.country == "RO" else s for s in statuses.values()])
    html = build._env().get_template("directive.html").render(root="../../", **build._context(report, glossary, {}))
    blocks = re.findall(r'<div class="mae-claim">(.*?)</div>', html, re.S)
    assert len(blocks) == 3
    assert all("„Transpunere totală” — „Toate măsurile naționale de transpunere au fost comunicate Comisiei.”" in b
               and "rândul 4<span data-volatil>, preluat la 11.11.2026</span>" in b for b in blocks)
    assert "nu mai figurează" not in blocks[0] and "după data raportului" not in blocks[0]
    assert "Cauza nu mai figurează în edițiile MAE ulterioare luate în calcul pe site (cea mai recentă: 30 septembrie 2026)." in blocks[1]
    assert "verificat automat" not in html  # nicio ediție automată, niciun marcaj
    assert "Comisia a luat o decizie în această procedură după data raportului" in blocks[1]
    assert "Comisia a clasat cauza după data raportului" in blocks[2]
    assert "Este raportarea MAE, citată" in html and "Guvern" not in " ".join(blocks)
    # Celelalte state nu primesc niciodată o raportare MAE.
    assert html.count('class="mae-claim"') == 3



def _mae_page(raw, statuses, claims_by_case):
    from pipeline.models import DirectiveReport
    d = make_directive(ENTRY, raw, DAY)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    base = statuses["RO"].cases[0]
    cases = [base.model_copy(deep=True, update={"number": n, "mae": m}) for n, m in claims_by_case]
    ro = statuses["RO"].model_copy(update={"cases": cases})
    report = DirectiveReport(directive=d, retrieved=DAY, statuses=[ro if s.country == "RO" else s for s in statuses.values()])
    return build._env().get_template("directive.html").render(root="../../", **build._context(report, glossary, {}))


def test_mae_automatic_markers_render_under_the_claim_and_in_the_sources(raw, statuses):
    """T1 sub raportarea dintr-o ediție automată și în dreptul ei în lista surselor; T2 sub „nu mai figurează” când
    o ediție ulterioară e automată. Două ediții citate la aceeași adresă: două intrări, fiecare cu marcajul ei."""
    from pipeline.models import MaeClaim
    src = Source(label="MAE, Anexa nr. 2", url="https://www.mae.ro/node/68149", retrieved=date(2026, 11, 11))

    def claim(edition, **kw):
        return MaeClaim(edition=edition, row=4, claim="Transpunere totală", stage_ro="Etapa I",
                        latest_edition=date(2026, 9, 30), sources=[src], **kw)

    html = _mae_page(raw, statuses, [("INFR(2026)0001", claim(date(2026, 9, 30), auto=True)),
                                     ("INFR(2026)0002", claim(date(2026, 3, 31), absence_auto=True))])
    blocks = re.findall(r'<div class="mae-claim">(.*?)</div>', html, re.S)
    t1, t2 = build.MAE_AUTO_TEXT, build.MAE_ABSENCE_AUTO_TEXT
    assert t1 in blocks[0] and t2 not in blocks[0] and "nu mai figurează" not in blocks[0]
    assert t2 in blocks[1] and t1 not in blocks[1]
    assert blocks[1].index("nu mai figurează") < blocks[1].index(t2)
    assert html.count('href="../../metodologie/#mae-verificare">Cum verificăm citirea</a>') == 3
    sources = re.findall(r'<li><a href="https://www.mae.ro/node/68149">.*?</li>', html, re.S)
    assert len(sources) == 2  # o intrare pentru fiecare ediție citată, deși adresa e aceeași
    assert "situația la 30 septembrie 2026" in sources[0] and t1 in sources[0]
    assert "situația la 31 martie 2026" in sources[1] and t1 not in sources[1]


def test_mae_markers_do_not_change_the_romania_paragraph_material(raw, statuses):
    """Condiția 4: paragraful „Ce înseamnă pentru România” poate reda și o ediție automată, fără mențiune; numai
    `auto` și `absence_auto` schimbate nu schimbă nici materialul, nici amprenta."""
    from pipeline import romania
    from pipeline.models import DirectiveReport, MaeClaim
    d = make_directive(ENTRY, raw, DAY)
    src = Source(label="MAE", url="https://www.mae.ro/node/68149", retrieved=date(2026, 11, 11))

    def dump(**kw):
        m = MaeClaim(edition=date(2026, 3, 31), row=1, claim="c", stage_ro="x", latest_edition=date(2026, 9, 30),
                     sources=[src], **kw)
        cases = [statuses["RO"].cases[0].model_copy(deep=True, update={"mae": m})]
        ro = statuses["RO"].model_copy(update={"cases": cases})
        report = DirectiveReport(directive=d, retrieved=DAY, statuses=[ro if s.country == "RO" else s for s in statuses.values()])
        return report.model_dump(mode="json")

    plain, marked = dump(), dump(auto=True, absence_auto=True)
    case = romania.ro_status(marked)["cases"][0]
    assert romania.mae_claim(case) == romania.mae_claim(romania.ro_status(plain)["cases"][0]) is not None
    assert romania.facts("directive", plain) == romania.facts("directive", marked)
    assert romania.fingerprint("directive", plain) == romania.fingerprint("directive", marked)


@pytest.mark.parametrize(("counts", "line"), [
    ({"human": 2, "auto": 1}, "Ediții luate în calcul pentru raportarea MAE: 2 ediții verificate de un om, 1 ediție verificată automat."),
    ({"human": 1, "auto": 0}, "Ediții luate în calcul pentru raportarea MAE: 1 ediție verificată de un om."),
    ({"human": 0, "auto": 20}, "Ediții luate în calcul pentru raportarea MAE: 20 de ediții verificate automat."),
    ({"human": 0, "auto": 0}, None),
])
def test_methodology_counts_the_mae_editions_it_takes(raw, statuses, counts, line):
    report, _ = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    html = build._env().get_template("metodologie.html").render(
        root="../", **build.methodology_context([report], glossary, None, [], counts))
    text = re.sub(r"\s+", " ", html)
    if line:
        assert line in text
    else:
        assert "Ediții luate în calcul pentru raportarea MAE" not in text
    assert '<h3 id="mae-verificare" tabindex="-1">Cum verificăm citirea rapoartelor MAE</h3>' in html
    assert f"„{build.MAE_AUTO_TEXT}”" in html and f"„{build.MAE_ABSENCE_AUTO_TEXT}”" in html


def test_a_newer_unchecked_edition_empties_the_mae_quotes_and_the_count(raw, statuses, tmp_path):
    """Două construiri: (a) o singură ediție, verificată, listează cauza sub directiva paginii: citat, fără absență;
    (b) se adaugă o ediție mai nouă, neverificată, fără cauză: prefixul e gol, citatul și rândul T3 dispar."""
    import yaml as _yaml
    from pipeline import mae
    from pipeline.models import DirectiveReport
    d = make_directive(ENTRY, raw, DAY)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    base = statuses["RO"].cases[0]
    row = mae.MaeRow(row=1, case=base.number, directive="2023/2225", celex=d.celex, stage_ro="Etapa I",
                     stage=Stage.formal_notice, claim="Transpunere parțială", note_ro="")
    src = Source(label="MAE, Anexa nr. 2", url="https://www.mae.ro/node/68149", retrieved=date(2026, 11, 11))

    def write(day, rows, checked):
        e = mae.MaeEdition(edition=day, title="Anexa nr. 2", declared=len(rows), source=src, sha256="0" * 64,
                           checked=checked, rows=rows)
        (tmp_path / f"{day}.yaml").write_text(_yaml.safe_dump(e.model_dump(mode="json"), allow_unicode=True))

    def build_once():
        editions = mae.load_editions(tmp_path, date(2026, 11, 20))
        cases = [base.model_copy(deep=True)]
        mae.attach(cases, d.celex, mae.claims(editions), set(), editions[0].edition if editions else None, {},
                   mae.auto_dates(editions))
        ro = statuses["RO"].model_copy(update={"cases": cases})
        report = DirectiveReport(directive=d, retrieved=DAY, statuses=[ro if s.country == "RO" else s for s in statuses.values()])
        env = build._env()
        page = env.get_template("directive.html").render(root="../../", **build._context(report, glossary, {}))
        method = env.get_template("metodologie.html").render(
            root="../", **build.methodology_context([report], glossary, None, [], mae.counts(editions)))
        return page, re.sub(r"\s+", " ", method)

    write(date(2026, 9, 30), [row], date(2026, 11, 12))
    page, method = build_once()
    assert page.count('class="mae-claim"') == 1 and "nu mai figurează" not in page
    assert "Ediții luate în calcul pentru raportarea MAE: 1 ediție verificată de un om." in method
    write(date(2026, 10, 31), [row.model_copy(update={"case": "INFR(2099)0001"})], None)
    page, method = build_once()
    assert 'class="mae-claim"' not in page and "Ediții luate în calcul pentru raportarea MAE" not in method


def test_a_case_only_about_a_delegated_regulation_gets_no_mae_report(raw, statuses):
    """Raportarea MAE se leagă numai de procedurile directivei (`run.directive_cases`, folosită de run.main); o
    procedură a României care privește numai regulamentul delegat nu o primește, deși o ediție din prefix îi
    listează numărul sub directivă, și nici pagina nu o arată."""
    from pipeline import mae, run
    from pipeline.models import DirectiveReport, MaeClaim
    brief = [{"number": "INFR(2026)0001", "state": "Romania", "type": "Bad application of regulations, Treaties and decisions"}]
    bulk = _delegated_bulk(raw, {"32024R0001": brief}, ["32024R0001"])
    acts = run.delegated_acts(bulk, {"32023L2225"}, DAY)["32023L2225"]
    ro = [c for a in acts for c in a.cases if c.country == "RO"]
    assert ro  # testul are o procedură a României sub regulament
    d = make_directive(ENTRY, raw, DAY)
    src = Source(label="MAE", url="https://www.mae.ro/node/68149", retrieved=date(2026, 11, 11))
    row = mae.MaeRow(row=1, case=ro[0].number, directive="2023/2225", celex=d.celex, stage_ro="Etapa I",
                     stage=Stage.formal_notice, claim="Netranspunere", note_ro="")
    editions = [mae.MaeEdition(edition=date(2026, 9, 30), title="Anexa nr. 2", declared=1, source=src, sha256="0" * 64,
                               checked=date(2026, 11, 12), rows=[row])]
    # Datele directivei însăși, fără procedura regulamentului, trecute prin funcția pe care o folosește run.main.
    number = ro[0].number
    only = {k: {**raw[k], "records": [r for r in raw[k]["records"] if r["infringementNumber"] != number]}
            for k in ("themis_ro", "themis_en")}
    mae_link = (mae.claims(editions), set(), date(2026, 9, 30), {}, mae.auto_dates(editions))
    cases = run.directive_cases(d.celex, {**only, "refiled": {}}, {}, DAY, mae_link)
    assert cases and number not in {c.number for c in cases} and all(c.mae is None for c in cases)
    assert all(c.mae is None for c in ro) and number not in mae_link[1]  # nimic legat, nimic „văzut”
    # Contraprobă: aceeași funcție, cu procedura printre ale directivei, o leagă (testul ar prinde o schimbare de cale).
    both = run.directive_cases(d.celex, {**{k: raw[k] for k in ("themis_ro", "themis_en")}, "refiled": {}}, {}, DAY,
                               (mae.claims(editions), set(), date(2026, 9, 30), {}, frozenset()))
    assert next(c for c in both if c.number == number).mae is not None
    g = content.load_glossary(CONTENT / "glossary.yaml")

    def page(delegated):
        sts = [s.model_copy(update={"cases": []}) for s in statuses.values()]
        report = DirectiveReport(directive=d, retrieved=DAY, statuses=sts, delegated=delegated)
        return build._env().get_template("directive.html").render(root="../../", site_url="https://x", v="1",
                                                                  **build._context(report, g, {}))

    for html in (page(acts),
                 # și dacă cineva ar pune totuși o raportare pe procedura regulamentului, pagina nu o arată
                 page([a.model_copy(update={"cases": [c.model_copy(update={"mae": MaeClaim(
                     edition=date(2026, 9, 30), row=1, claim="Netranspunere", stage_ro="x",
                     latest_edition=date(2026, 9, 30), sources=[src])}) for c in a.cases]}) for a in acts])):
        assert ro[0].number in html
        assert 'class="mae-claim"' not in html and "Raportarea MAE, situația la" not in html and "Netranspunere" not in html


def test_cellar_chunks_fit_the_body_limit():
    # Load balancer-ul Cellar răspunde cu 403 la un corp POST de aproximativ 8 KB (2026-11-12).
    celexes = [f"3202{i % 10}L{i:04d}" for i in range(400)]
    parts = cellar.chunks(cellar.bulk_date_notes_query, celexes)
    assert [c for part in parts for c in part] == celexes  # nimic pierdut, ordinea păstrată
    assert all(cellar.body_size(cellar.bulk_date_notes_query(p)) <= cellar.MAX_BODY for p in parts)
    assert max(len(p) for p in parts) < 150  # vechea bucată fixă de 150 este acum prea lungă
    assert all(len(p) <= 10 for p in cellar.chunks(cellar.bulk_date_notes_query, celexes, size=10))


def test_cellar_refuses_an_oversized_query():
    with pytest.raises(ValueError, match="depășește limita endpoint-ului"):
        cellar.run_query(None, "#" + "x" * cellar.MAX_BODY)


def _cellar_client(answers):
    """Un client ale cărui POST-uri primesc, pe rând, `answers`: o excepție de ridicat sau un cod HTTP."""
    calls = []

    def handler(request):
        calls.append(request)
        a = answers[len(calls) - 1]
        if isinstance(a, Exception):
            raise a
        return httpx.Response(a, json={"head": {}, "results": {"bindings": []}})

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_cellar_retries_a_slow_or_failing_endpoint(monkeypatch):
    # 2026-11-13: o interogare a măsurilor a depășit timpul după 180 s și a oprit rularea zilnică.
    waits = []
    monkeypatch.setattr(cellar.time, "sleep", waits.append)
    assert cellar.RETRY_STATUS == {429, 500, 502, 503, 504}
    client, calls = _cellar_client([httpx.ReadTimeout("slow"), 503, httpx.ConnectError("reset"), 200])
    assert cellar.run_query(client, "SELECT 1") == {"head": {}, "results": {"bindings": []}}
    assert len(calls) == 4 and waits == [15, 30, 60]


@pytest.mark.parametrize("status", sorted(cellar.QUERY_RETRY_STATUS))
def test_cellar_retries_each_transient_status(monkeypatch, status):
    monkeypatch.setattr(cellar.time, "sleep", lambda s: None)
    client, calls = _cellar_client([status, 200])
    cellar.run_query(client, "SELECT 1")
    assert len(calls) == 2


def test_cellar_gives_up_after_the_last_retry(monkeypatch):
    monkeypatch.setattr(cellar.time, "sleep", lambda s: None)
    client, calls = _cellar_client([httpx.ReadTimeout("slow")] * cellar.RETRIES)
    with pytest.raises(httpx.ReadTimeout):
        cellar.run_query(client, "SELECT 1")
    assert len(calls) == cellar.RETRIES


def test_cellar_query_fails_on_a_status_that_stays_retryable(monkeypatch):
    waits = []
    monkeypatch.setattr(cellar.time, "sleep", waits.append)
    client, calls = _cellar_client([503] * cellar.RETRIES)
    with pytest.raises(httpx.HTTPStatusError):
        cellar.run_query(client, "SELECT 1")
    assert len(calls) == cellar.RETRIES and waits == [15, 30, 60]


def test_cellar_query_retries_a_stray_403_or_406(monkeypatch):
    # 2026-11-17: un 403 simplu la interogarea listei directivelor; 2026-11-19: un 406 la o interogare pentru Curte. Amândouă au trecut la
    # următoarea rulare. Un corp prea mare nu ajunge niciodată la endpoint (test_cellar_refuses_an_oversized_query).
    assert cellar.QUERY_RETRY_STATUS == cellar.RETRY_STATUS | {403, 406}
    waits = []
    monkeypatch.setattr(cellar.time, "sleep", waits.append)
    client, calls = _cellar_client([403, 406, 200])
    cellar.run_query(client, "SELECT 1")
    assert len(calls) == 3 and waits == [15, 30]
    client, calls = _cellar_client([406] * cellar.RETRIES)
    with pytest.raises(httpx.HTTPStatusError):
        cellar.run_query(client, "SELECT 1")
    assert len(calls) == cellar.RETRIES


def test_cellar_text_requests_do_not_retry_403_or_406(monkeypatch):
    # Textele și deciziile Curții păstrează setul simplu: acolo un 406 poate însemna „nu există acest format”.
    monkeypatch.setattr(cellar.time, "sleep", lambda s: pytest.fail("nu se așteaptă nicio reîncercare"))
    for status in (403, 406):
        client, calls = _get_client([status])
        assert cellar.request(client, "GET", "https://example.org/x").status_code == status
        assert len(calls) == 1


def test_court_text_falls_back_to_html_on_406_without_waiting(monkeypatch, tmp_path):
    # court.fetch_missing păstrează setul simplu de reîncercări: un 406 la XHTML trece direct la HTML.
    monkeypatch.setattr(cellar.time, "sleep", lambda s: pytest.fail("nu se așteaptă nicio reîncercare"))
    client, calls = _get_client([406, (200, b"<html><body>Hotarare</body></html>")])
    assert court.fetch_missing(client, tmp_path, ["62017CJ0301"]) == ["62017CJ0301"]
    assert [c.headers["Accept"] for c in calls] == ["application/xhtml+xml", "text/html"]


def test_cellar_does_not_retry_a_refused_query(monkeypatch):
    # Orice alt 4xx și un 5xx din afara setului de reîncercări eșuează imediat.
    monkeypatch.setattr(cellar.time, "sleep", lambda s: pytest.fail("nu se așteaptă nicio reîncercare"))
    for status in (400, 404, 501):
        client, calls = _cellar_client([status])
        with pytest.raises(httpx.HTTPStatusError):
            cellar.run_query(client, "SELECT 1")
        assert len(calls) == 1


def _get_client(answers):
    """Un client ale cărui GET-uri primesc, pe rând, `answers`: o excepție de ridicat, un cod HTTP sau (status, body)."""
    calls = []

    def handler(request):
        calls.append(request)
        a = answers[len(calls) - 1]
        if isinstance(a, Exception):
            raise a
        status, body = a if isinstance(a, tuple) else (a, b"")
        return httpx.Response(status, content=body)

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_text_and_court_fetches_retry(tmp_path, monkeypatch):
    from pipeline import texts
    monkeypatch.setattr(cellar.time, "sleep", lambda s: None)
    page = (200, b"<html>text</html>")
    client, calls = _get_client([httpx.ReadTimeout("slow"), 503, page])
    assert texts.fetch_missing(client, tmp_path / "t", ["32023L2225"]) == ["32023L2225"]
    assert len(calls) == 3
    client, calls = _get_client([httpx.ConnectError("reset"), page])
    assert court.fetch_missing(client, tmp_path / "c", ["62022CJ0109"]) == ["62022CJ0109"]
    assert len(calls) == 2


_IMG = b"data:image/png;base64," + b"A" * 5000
_PAGE_WITH_IMAGES = (
    b'<html xmlns="http://www.w3.org/1999/xhtml"><body><p id="005.001">Pana la 1 ianuarie 2026'
    b' <img src="' + _IMG + b'" alt="formula"/> se aplica.</p>'
    b"<p id='p2'><img class='x' src='" + _IMG + b"'/><img src=\"logo.png\"/>"
    b'<IMG alt="a"\n SRC = "data:image/svg+xml,%3Csvg width=\'1\'/%3E"/></p>'
    b'<p id="p3" title=\' src="data:keep"\'> src="data:text kept" <a href="data:x">l</a>'
    b'<img alt=\' src="data:in-alt"\' src="real.png"/><img alt="a > b" src="data:after-gt"/></p></body></html>'
)


def _ids_and_text(root):
    from pipeline import texts
    return [e.get("id") for e in root.iter()], texts._text(root)


def test_text_archive_drops_inline_images(tmp_path):
    # 2026-11-19: 32024R0351 avea 156 MB comprimat, aproape numai imagini base64, și GitHub l-a refuzat.
    import xml.etree.ElementTree as ET
    from pipeline import texts
    client, _ = _get_client([(200, _PAGE_WITH_IMAGES)])
    assert texts.fetch_missing(client, tmp_path, ["32024R0351"], DAY) == ["32024R0351"]
    root = texts.load(tmp_path, "32024R0351")
    imgs = [e for e in root.iter() if e.tag.lower().endswith("img")]
    # Datele inline dispar în orice formă (rând nou înainte, majuscule, spații, celălalt fel de ghilimele înăuntru);
    # o legătură simplă și celelalte atribute rămân; elementele rămân.
    assert [e.get("src", e.get("SRC")) for e in imgs] == ["", "", "logo.png", "", "real.png", ""]
    assert [e.get("alt") for e in imgs] == ["formula", None, None, "a", ' src="data:in-alt"', "a > b"]
    assert b"base64" not in texts.strip_images(_PAGE_WITH_IMAGES)
    # Textul, id-urile, celelalte atribute și legăturile rămân neatinse, chiar când scriu src="data:...".
    assert _ids_and_text(root) == _ids_and_text(ET.fromstring(_PAGE_WITH_IMAGES))
    p3 = next(e for e in root.iter() if e.get("id") == "p3")
    assert p3.get("title") == ' src="data:keep"' and p3[0].get("href") == "data:x"


def test_text_archive_refuses_a_text_too_large_even_without_images(tmp_path, monkeypatch, capsys):
    from pipeline import texts
    import os
    monkeypatch.setattr(texts, "MAX_ARCHIVE", 1000)
    client, _ = _get_client([(200, b"<html>" + os.urandom(5000).hex().encode() + b"</html>")])
    assert texts.fetch_missing(client, tmp_path, ["32024R0351"], DAY) == []
    assert not texts.path(tmp_path, "32024R0351").exists()
    # Nu "unavailable": pagina ar spune că Cellar nu avea textul. Se întreabă din nou după 30 de zile.
    assert texts.unavailable(tmp_path) == {} and texts.too_large(tmp_path) == {"32024R0351": DAY}
    assert texts.due(tmp_path, ["32024R0351"], DAY + timedelta(days=29)) == []
    assert texts.due(tmp_path, ["32024R0351"], DAY + timedelta(days=30)) == ["32024R0351"]
    assert "nu se arhivează" in capsys.readouterr().out
    # Întrebat din nou, cu răspunsul 404: indisponibil numai de la acea dată, din nou cu 30 de zile întregi de așteptat.
    client, _ = _get_client([404])
    assert texts.fetch_missing(client, tmp_path, ["32024R0351"], DAY + timedelta(days=30)) == []
    assert texts.too_large(tmp_path) == {} and texts.unavailable(tmp_path) == {"32024R0351": DAY + timedelta(days=30)}
    assert texts.due(tmp_path, ["32024R0351"], DAY + timedelta(days=31)) == []


def test_strip_images_keeps_a_text_it_would_break():
    from pipeline import texts
    # Nu e bine format de la început: curățarea nu se poate verifica, deci octeții rămân cum sunt.
    broken = b'<html><p><img src="data:x"/></html>'
    assert texts.strip_images(broken) == broken
    # Un <img> scris în CDATA este text: un text cu CDATA rămâne cum este.
    cdata = b'<html><p><![CDATA[<img src="data:literal"/>]]></p><img src="data:x"/></html>'
    assert texts.strip_images(cdata) == cdata


def test_strip_images_is_linear_on_long_whitespace():
    # Recenzia din 2026-11-19: 16K spații înainte de "/>" durau 1.3 s (fiecare poziție reîncercată); acum o singură trecere.
    import time
    from pipeline import texts
    page = b'<html><img alt="a" src="data:x"' + b" " * 200_000 + b"/></html>"
    t = time.perf_counter()
    assert texts.strip_images(page) == page.replace(b"data:x", b"")
    assert time.perf_counter() - t < 1


def test_slim_rewrites_old_archives_and_keeps_their_text(tmp_path):
    import gzip
    from pipeline import texts
    texts.path(tmp_path, "32024R0351").write_bytes(gzip.compress(_PAGE_WITH_IMAGES))
    clean = texts.path(tmp_path, "32023L2225")
    clean.write_bytes(gzip.compress(b"<html>text</html>"))
    stamp = clean.stat().st_mtime_ns
    before = _ids_and_text(texts.load(tmp_path, "32024R0351"))
    assert texts.slim(tmp_path) == ["32024R0351"]  # numai cel cu imagini inline este rescris
    assert clean.stat().st_mtime_ns == stamp
    assert _ids_and_text(texts.load(tmp_path, "32024R0351")) == before
    assert texts.slim(tmp_path) == []  # nimic de făcut la următoarea rulare
    assert not list(tmp_path.glob("*.tmp"))


def test_text_and_court_fetches_keep_a_missing_text_missing(tmp_path, monkeypatch, capsys):
    # Un 404 (niciun text românesc) nu se reîncearcă și nu oprește rularea. Se înregistrează: rulările din
    # următoarele 30 de zile nu mai întreabă, cea de după întreabă.
    from pipeline import texts
    monkeypatch.setattr(cellar.time, "sleep", lambda s: pytest.fail("nu se așteaptă nicio reîncercare"))
    client, calls = _get_client([404])
    assert texts.fetch_missing(client, tmp_path / "t", ["32023L2225"], DAY) == [] and len(calls) == 1
    assert texts.unavailable(tmp_path / "t") == {"32023L2225": DAY}
    client, calls = _get_client([])
    assert texts.fetch_missing(client, tmp_path / "t", ["32023L2225"], DAY + timedelta(days=29)) == [] and not calls
    client, calls = _get_client([(200, b"<html>text</html>")])
    assert texts.fetch_missing(client, tmp_path / "t", ["32023L2225"], DAY + timedelta(days=30)) == ["32023L2225"]
    assert texts.unavailable(tmp_path / "t") == {}
    client, calls = _get_client([404, 404])  # XHTML, apoi HTML-ul mai vechi
    assert court.fetch_missing(client, tmp_path / "c", ["62022CJ0109"]) == [] and len(calls) == 2
    assert "nu are textul românesc al deciziei Curții" in capsys.readouterr().out


def test_text_and_court_fetches_skip_a_status_that_stays_retryable(tmp_path, monkeypatch, capsys):
    # Un 503 persistent apare în raport și se sare peste el, ca înainte de reîncercare: următoarea rulare întreabă din nou.
    from pipeline import texts
    monkeypatch.setattr(cellar.time, "sleep", lambda s: None)
    client, calls = _get_client([503] * cellar.RETRIES)
    assert texts.fetch_missing(client, tmp_path / "t", ["32023L2225"]) == [] and len(calls) == cellar.RETRIES
    client, calls = _get_client([503] * (2 * cellar.RETRIES))  # XHTML, apoi HTML-ul mai vechi
    assert court.fetch_missing(client, tmp_path / "c", ["62022CJ0109"]) == [] and len(calls) == 2 * cellar.RETRIES
    out = capsys.readouterr().out
    assert "HTTP 503" in out and "nu are textul românesc al deciziei Curții" in out


def test_text_fetch_fails_the_run_when_cellar_stays_down(tmp_path, monkeypatch):
    from pipeline import texts
    monkeypatch.setattr(cellar.time, "sleep", lambda s: None)
    client, calls = _get_client([httpx.ReadTimeout("slow")] * cellar.RETRIES)
    with pytest.raises(httpx.ReadTimeout):
        texts.fetch_missing(client, tmp_path, ["32023L2225"])
    assert len(calls) == cellar.RETRIES and not list(tmp_path.iterdir())


def test_cellar_chunks_reject_bad_input():
    with pytest.raises(ValueError, match="cel puțin 1"):
        cellar.chunks(cellar.bulk_date_notes_query, ["32023L2225"], size=0)
    with pytest.raises(ValueError, match="numai pentru 32023L2225 depășește"):
        cellar.chunks(lambda cs: "#" + "x" * cellar.MAX_BODY + " ".join(cs), ["32023L2225"])
    assert cellar.chunks(cellar.bulk_date_notes_query, []) == []


def test_case_branches_lanes():
    """Fiecare procedură se desparte pe culoarul ei; una închisă se termină la ultimul ei rând, una deschisă la "Azi";
    un culoar se refolosește după ce procedura lui s-a încheiat; rândurile de gol poartă ramurile care le traversează."""
    rows = [{"kind": "deadline"}, {"kind": "ce", "case": "A"}, {"kind": "ce", "case": "B"}, {"kind": "ce", "case": "A"}, {"kind": "ro-act"},
            {"kind": "ce", "case": "C"}, {"kind": "today"}, {"kind": "td"}]
    build.case_branches(rows, {"A": False, "B": True, "C": False})
    assert [r["lane"] for r in rows] == [0, 1, 2, 1, 0, 1, 0, 0]
    lanes = lambda i: {(b["x"], b["top"], b["bottom"], b["fork"]) for b in rows[i]["lanes"]}  # noqa: E731
    assert lanes(1) == {(1, False, True, True)}
    assert lanes(3) == {(1, True, False, False), (2, True, True, False)}
    assert lanes(5) == {(1, False, False, True), (2, True, True, False)}  # culoarul lui A, refolosit de C
    assert lanes(6) == {(2, True, False, False)}  # procedura deschisă B merge până azi
    assert lanes(7) == set()
    assert rows[3]["gap_lanes"] == [1, 2] and rows[4]["gap_lanes"] == [2] and rows[7]["gap_lanes"] == []


# --- Regulamentele delegate (decizia proprietarului din 2026-11-15) --------------------------------

def test_parse_delegated_keeps_only_directive_bases():
    raw = _sparql([
        {"celex": "32017R0565", "base": "32014L0065", "date": "2016-04-25", "force": "1", "from": "2018-01-03", "until": "9999-12-31"},
        {"celex": "32017R0565", "base": "32014R0600", "date": "2016-04-25", "force": "1", "from": "2017-04-20", "until": "9999-12-31"},
        {"celex": "32026R1436", "base": "32024L2841", "date": "2026-07-01", "force": "0", "from": "2026-12-02", "until": "9999-12-31"},
        {"celex": "32025R1511", "base": "32024L1275", "date": "2025-07-01", "force": "0", "from": "2025-11-20", "until": "2025-10-31"},
        {"celex": "32016R0861", "base": "32013L0036", "force": "1", "until": "2021-06-26"},  # art. 2 s-a încheiat
        {"celex": "32016R0861", "base": "32013L0036", "force": "1", "until": "9999-12-31"},
        {"celex": "32014R0604", "base": "32013L0036", "force": "0", "until": "2021-06-26"},
        {"celex": "32014R0604", "base": "32013L0036", "force": "0", "until": "2021-06-13"},
        {"celex": "32025R0671", "base": "32023R1804", "date": "2025-04-02", "force": "1"},
        {"celex": "32014R0001", "base": "12016E207", "date": "1001-01-01", "force": "0"},
        {"celex": "32014R0002"},
    ])
    acts = cellar.parse_delegated(raw)
    assert acts["32017R0565"] == {"directives": ["32014L0065"], "adopted": date(2016, 4, 25), "in_force": True,
                                  "in_force_from": date(2017, 4, 20), "valid_until": None}  # cea mai veche; 9999 = fără sfârșit
    # Marcajul Cellar e fals și înainte de intrarea în vigoare, și după sfârșitul valabilității: datele arată care e cazul.
    assert (acts["32026R1436"]["in_force"], acts["32026R1436"]["in_force_from"], acts["32026R1436"]["valid_until"]) == (False, date(2026, 12, 2), None)
    assert acts["32025R1511"]["valid_until"] == date(2025, 10, 31)
    assert acts["32016R0861"]["valid_until"] is None  # un sfârșit parțial; actul însuși nu are niciunul
    assert acts["32014R0604"]["valid_until"] == date(2021, 6, 26)  # cea mai recentă, oricare ar fi ordinea rândurilor
    assert acts["32025R0671"]["directives"] == []  # bazat pe un regulament (AFIR): nicio pagină de directivă
    assert acts["32014R0001"]["adopted"] is None and acts["32014R0001"]["in_force"] is False
    assert acts["32014R0002"] == {"directives": [], "adopted": None, "in_force": None, "in_force_from": None, "valid_until": None}
    with pytest.raises(ValueError, match="marcajului „în vigoare” în Cellar"):
        cellar.parse_delegated(_sparql([{"celex": "32014R0003", "force": "maybe"}]))
    assert cellar.body_size(cellar.delegated_query()) <= cellar.MAX_BODY


def _delegated_bulk(raw: dict, cases: dict, asked: list[str]) -> dict:
    from pipeline import run
    return {
        "cellar_registry": _sparql([{"celex": "32023L2225", "d": "2025-11-20"}]),
        "cellar_date_notes": _sparql([]),
        "cellar_delegated": _sparql([
            {"celex": "32024R0001", "base": "32023L2225", "date": "2024-01-10", "force": "1"},
            {"celex": "32025R0002", "base": "32023L2225", "date": "2025-02-20", "force": "0", "from": "2025-03-12", "until": "2026-01-31"},
            {"celex": "32026R0005", "base": "32023L2225", "date": "2026-07-01", "force": "0", "from": "2026-12-02", "until": "9999-12-31"},
            {"celex": "32025R0003", "base": "32019L0001", "date": "2025-03-01", "force": "1"},  # directivă neurmărită
            {"celex": "32025R0004", "base": "32023R1804", "date": "2025-04-02", "force": "1"},  # un regulament
        ]),
        "cellar_delegated_titles": _sparql([
            {"celex": "32024R0001", "title": "Regulamentul delegat (UE) 2024/1 al Comisiei de completare a Directivei (UE) 2023/2225"},
            {"celex": "32025R0002", "title": "Regulamentul delegat (UE) 2025/2 al Comisiei de modificare a anexei I la Directiva (UE) 2023/2225"},
            {"celex": "32026R0005", "title": "Regulamentul delegat (UE) 2026/5 al Comisiei de completare a Directivei (UE) 2023/2225"},
        ]),
        "themis_open_scan": {"scanned": "2026-10-01", "rule": run.SCAN_RULE, "asked": asked, "cases": cases},
        "themis_delegated": {"32024R0001": {"themis_ro": raw["themis_ro"], "themis_en": raw["themis_en"]}},
    }


def test_delegated_regulation_is_shown_under_its_directive_never_tracked_itself(raw, capsys):
    from pipeline import run
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    asked = ["32024R0001", "32025R0002", "32025R0003", "32025R0004"]
    bulk = _delegated_bulk(raw, {"32024R0001": brief, "32025R0003": brief}, asked)
    assert run.select(bulk, DAY) == {"32023L2225": "deadline"}  # niciun regulament nu devine act urmărit
    assert run.delegated_with_open_case(bulk) == ["32024R0001", "32025R0003"]
    # Verificarea săptămânală întreabă și despre fiecare regulament în vigoare: unul care nu e delegat nu se numără aici.
    other = {**bulk, "themis_open_scan": {**bulk["themis_open_scan"], "cases": {**bulk["themis_open_scan"]["cases"], "31962R0031": brief}}}
    assert run.delegated_with_open_case(other) == ["32024R0001", "32025R0003"]
    with pytest.raises(ValueError, match="fără răspuns Themis arhivat"):
        run.delegated_acts(bulk, {"32023L2225"}, DAY)  # 32025R0003 are o procedură deschisă, dar nicio procedură preluată
    bulk["themis_delegated"]["32025R0003"] = {"themis_ro": raw["themis_ro"], "themis_en": raw["themis_en"]}
    acts = run.delegated_acts(bulk, {"32023L2225"}, DAY)
    assert "32025R0003: regulament delegat cu o procedură deschisă (temei: 32019L0001); nicio directivă urmărită" in capsys.readouterr().out
    assert list(acts) == ["32023L2225"]
    newest, middle, older = acts["32023L2225"]
    assert newest.celex == "32026R0005" and newest.in_force_from == date(2026, 12, 2)
    assert (middle.celex, middle.valid_until, middle.cases) == ("32025R0002", date(2026, 1, 31), [])
    assert older.celex == "32024R0001" and older.cases and older.scanned == date(2026, 10, 1)
    assert [str(s.url) for s in older.sources][-1] == themis.PUBLIC_SEARCH.format(celex="32024R0001")
    # Sursa registrului: ziua preluării pe act sau, fără ea, cea a verificării săptămânale.
    assert older.sources[2].retrieved == DAY and middle.sources[2].retrieved == (middle.scanned or DAY)
    # Fără întrebare la verificarea săptămânală (una refolosită, de dinainte de schimbare): nicio afirmație „nicio procedură deschisă”.
    bulk = _delegated_bulk(raw, {}, [])
    bulk["themis_delegated"] = {}
    assert all(a.scanned is None for a in run.delegated_acts(bulk, {"32023L2225"}, DAY)["32023L2225"])


def test_directive_page_lists_delegated_regulations_and_their_cases(raw, statuses):
    from pipeline import run
    from pipeline.models import DirectiveReport
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    bulk = _delegated_bulk(raw, {"32024R0001": brief}, ["32024R0001", "32025R0002", "32026R0005"])
    acts = run.delegated_acts(bulk, {"32023L2225"}, DAY)["32023L2225"]
    d = make_directive(ENTRY, raw, DAY)
    g = content.load_glossary(CONTENT / "glossary.yaml")

    def page(delegated, cases_on_directive=True):
        sts = list(statuses.values()) if cases_on_directive else [s.model_copy(update={"cases": []}) for s in statuses.values()]
        report = DirectiveReport(directive=d, retrieved=DAY, statuses=sts, delegated=delegated)
        build.validate_links(report, g)
        return build._env().get_template("directive.html").render(root="../../", site_url="https://x", v="1", **build._context(report, g, {}))

    html = page(acts, cases_on_directive=False)
    assert "Regulamente delegate ale Comisiei" in html and "3 regulamente delegate" in html
    assert "nu mai este în vigoare (valabil până la 31.01.2026)" in html  # DAY este 4.10.2026
    assert "intră în vigoare la 02.12.2026" in html and html.count("nu mai este în vigoare") == 1
    # Încheiat înainte să intre în vigoare (32025R1511): nu „nu mai”; un sfârșit parțial trecut, cu marcajul pus: nimic.
    odd = [acts[1].model_copy(update={"in_force_from": date(2026, 2, 1)}),
           acts[1].model_copy(update={"celex": "32025R0009", "in_force": True})]
    odd_html = page(odd)
    assert "nu este în vigoare (după EUR-Lex, valabil până la 31.01.2026, înainte de data intrării în vigoare, 01.02.2026)" in odd_html
    assert odd_html.count("în vigoare (") == 1
    assert "procedura INFR(2026)0001 privește regulamentul delegat (UE) 2024/1," in html  # în panoul Austriei
    assert html.count("procedura INFR(2026)0001 privește") == 1
    assert "registrul Comisiei</a>" in html and "temeiul juridic</a>" in html
    assert "nu avea nicio procedură deschisă" not in html  # s-a găsit o procedură: nicio afirmație „niciuna deschisă”
    assert "Nu intră în stadiul de mai sus" in html
    # Aceeași procedură, încadrată și la directivă: nu se repetă în panou ca „separat”.
    html = page(acts)
    assert "procedura INFR(2026)0001 privește" not in html and "Registrul o leagă și de directivă" in html
    # Nicio procedură pe niciunul dintre ele, toate întrebate la verificarea săptămânală: pagina o spune, cu data verificării.
    quiet = [a.model_copy(update={"cases": []}) for a in acts]
    assert "nu avea nicio procedură deschisă pentru vreunul dintre ele<span data-volatil> la 1 octombrie 2026</span>" in page(quiet)
    mixed = [quiet[0].model_copy(update={"scanned": date(2026, 10, 3)}), *quiet[1:]]
    assert "la verificările din 1 octombrie 2026 – 3 octombrie 2026" in page(mixed)
    assert "nicio procedură deschisă" not in page([a.model_copy(update={"scanned": None}) for a in quiet])
    # O procedură găsită la verificare și închisă între timp: nicio afirmație „niciuna deschisă” cu data verificării.
    closed = [a.model_copy(update={"cases": [c.model_copy(update={"active": False}) for c in a.cases]}) for a in acts]
    html = page(closed, cases_on_directive=False)
    assert "nicio procedură deschisă" not in html and "Procedurile Comisiei pentru ele sunt arătate sub regulament" in html
    assert "Regulamente delegate ale Comisiei" not in page([])


def test_reused_scan_dates_the_acts_it_asks_about_today(monkeypatch, tmp_path):
    from pipeline import run
    monkeypatch.setattr(run, "RAW", tmp_path)
    monkeypatch.setattr(themis, "scan_open_cases", lambda client, celexes: {})
    _archive_scan(tmp_path, "2026-11-12", {"scanned": "2026-11-12", "rule": run.SCAN_RULE, "asked": ["32011L0007"], "cases": {}})
    out = run._open_case_scan(None, ["32011L0007", "32024R0001"], date(2026, 11, 15))
    assert out["scanned"] == "2026-11-12" and out["asked_on"] == {"32024R0001": "2026-11-15"}
    bulk = {"cellar_delegated": _sparql([{"celex": "32024R0001", "base": "32011L0007"}]),
            "cellar_delegated_titles": _sparql([{"celex": "32024R0001", "title": "Regulamentul delegat (UE) 2024/1 al Comisiei"}]),
            "themis_open_scan": out}
    assert run.delegated_acts(bulk, {"32011L0007"}, date(2026, 11, 15))["32011L0007"][0].scanned == date(2026, 11, 15)
    # Refolosită din nou în aceeași săptămână: datele rămân. La o săptămână după `scanned`, o verificare completă le datează pe toate.
    _archive_scan(tmp_path, "2026-11-15", out)
    assert run._open_case_scan(None, ["32011L0007", "32024R0001"], date(2026, 11, 18))["asked_on"] == {"32024R0001": "2026-11-15"}
    full = run._open_case_scan(None, ["32011L0007", "32024R0001"], date(2026, 11, 12 + run.SCAN_MAX_AGE_DAYS))
    assert full["scanned"] == "2026-11-19" and "asked_on" not in full


# --- Regulamentele (decizia proprietarului din 2026-11-15) -----------------------------------------

def _reg_bulk(raw: dict, scan_cases: dict) -> dict:
    from pipeline import run
    return {
        "themis_open_scan": {"scanned": "2026-10-01", "rule": run.SCAN_RULE,
                             "asked": ["32023R1114", "32023R1804", "32019R0317"], "cases": scan_cases},
        "cellar_regulations_measures": _sparql([{"celex": "32023R1114"}]),
        "cellar_regulation_deadlines": _sparql([
            {"celex": "32023R1804", "d": "2025-12-31"}, {"celex": "32023R1804", "d": "2027-01-01"},
            {"celex": "32010R0001", "d": "2023-12-31"},  # înainte de perioada urmărită: neurmărit
        ]),
        "reg_meta": _sparql([
            {"celex": "32023R1804", "p": "x#work_has_resource-type", "o": cellar.RESOURCE_TYPE + "REG"},
            {"celex": "32023R1804", "p": "x#resource_legal_date_signature", "o": "2023-09-13"},
            {"celex": "32023R1804", "p": "x#resource_legal_date_entry-into-force", "o": "2023-10-12"},
            {"celex": "32023R1804", "p": "x#resource_legal_date_entry-into-force", "o": "2024-04-13"},
            {"celex": "32023R1804", "p": "x#resource_legal_date_deadline", "o": "2025-12-31"},
            {"celex": "32023R1804", "p": "x#resource_legal_date_deadline", "o": "2027-01-01"},
            {"celex": "32023R1804", "p": "x#resource_legal_date_end-of-validity", "o": "9999-12-31"},
            {"celex": "32023R1114", "p": "x#work_has_resource-type", "o": cellar.RESOURCE_TYPE + "REG"},
            {"celex": "32019R0317", "p": "x#work_has_resource-type", "o": cellar.RESOURCE_TYPE + "REG_IMPL"},
        ]),
        "reg_titles": _sparql([
            {"celex": "32023R1804", "title": "Regulamentul (UE) 2023/1804 al Parlamentului European și al Consiliului din 13 septembrie 2023 privind instalarea infrastructurii pentru combustibili alternativi și de abrogare a Directivei 2014/94/UE"},
            {"celex": "32023R1114", "title": "Regulamentul (UE) 2023/1114 al Parlamentului European și al Consiliului din 31 mai 2023 privind piețele criptoactivelor"},
            {"celex": "32019R0317", "title": "Regulamentul de punere în aplicare (UE) 2019/317 al Comisiei din 11 februarie 2019 de stabilire a unui sistem de performanță"},
        ]),
        "reg_deadline_notes": _sparql([
            {"celex": "32023R1804", "d": "2025-12-31", "note": "{V|x} {ART|x} 3 {ET|x} 4"},
            {"celex": "32023R1804", "d": "2027-01-01", "note": "{V|x} {ART|x} 5.1"},
        ]),
        "reg_measures": _sparql([]),
        "themis_regulations": {c: {"themis_ro": raw["themis_ro"], "themis_en": raw["themis_en"]} for c in ("32023R1114", "32019R0317")},
    }


def test_regulations_are_selected_three_ways_and_never_as_directives(raw):
    from pipeline import run
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    uk = [{"number": "INFR(2019)0001", "state": "United Kingdom", "type": "Bad application of regulations, Treaties and decisions"}]
    bulk = _reg_bulk(raw, {"32019R0317": brief, "32023R1114": brief, "32005R0001": uk})
    assert run.select_regulations(bulk, DAY) == {
        "32019R0317": ["open_case"], "32023R1114": ["open_case", "measures"], "32023R1804": ["deadline"]}
    assert all(c[5] == "L" for c in run.select({**bulk, "cellar_registry": _sparql([]), "cellar_date_notes": _sparql([])}, DAY))
    q = cellar.regulation_deadlines_query(date(2024, 1, 1), date(2031, 12, 31))
    assert cellar.body_size(q) <= cellar.MAX_BODY and cellar.body_size(cellar.regulations_in_force_query()) <= cellar.MAX_BODY


def test_regulation_reports_and_pages(raw, tmp_path, monkeypatch):
    from pipeline import run
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    bulk = _reg_bulk(raw, {"32019R0317": brief, "32023R1114": brief})
    monkeypatch.setattr(run, "TEXTS", tmp_path)  # niciun text arhivat: termenele rămân fără citat
    reports = {r.regulation.celex: r for r in run.regulation_reports(bulk, DAY, {})}
    afir = reports["32023R1804"]
    g = afir.regulation
    assert (g.kind, g.number, g.official_ro, g.short_name_ro) == ("regulation", "2023/1804", "Regulamentul (UE) 2023/1804", "Instalarea infrastructurii pentru combustibili alternativi")
    assert (g.in_force, g.valid_until, g.adopted) == (date(2023, 10, 12), None, date(2023, 9, 13))
    assert [(t.date, t.articles, t.quote) for t in g.deadlines] == [(date(2025, 12, 31), ["3", "4"], None), (date(2027, 1, 1), ["5.1"], None)]
    assert not afir.cases_fetched and afir.scanned == date(2026, 10, 1)
    assert {s.stage for s in afir.statuses} == {Stage.due_no_action}
    impl = reports["32019R0317"]
    assert impl.regulation.kind == "implementing" and impl.cases_fetched
    assert impl.regulation.official_ro == "Regulamentul de punere în aplicare (UE) 2019/317"
    at = next(s for s in impl.statuses if s.country == "AT")
    assert at.stage != Stage.due_no_action and at.cases  # procedura austriacă din datele de test este deschisă
    # Lipsa datelor din registru pentru unul detaliat oprește rularea.
    bad = {**bulk, "themis_regulations": {}}
    with pytest.raises(ValueError, match="fără răspuns Themis arhivat"):
        run.regulation_reports(bad, DAY, {})

    env = build._env()
    html = env.get_template("regulament.html").render(root="../../", **build.regulation_context(afir, {}))
    assert "nu avea nicio procedură deschisă pentru acest regulament, împotriva vreunui stat membru, la <span data-volatil>1 octombrie 2026</span>" in html
    assert "art. 5 alin. (1)" in html and "nu se transpune" in html and "Procedurile închise nu sunt preluate" in html
    assert "Stadiu CE" not in html  # niciun tabel al statelor fără o procedură sau măsuri
    assert "Nicio procedură deschisă împotriva României." in html and "la verificarea din 04.10.2026" not in html
    # Antetul panoului poartă ziua în care registrul a fost întrebat, nu ziua ediției.
    assert 'verificat la <time datetime="2026-10-01">01.10.2026</time>' in html and '<time datetime="2026-10-04">04.10.2026</time></span></div>' not in html
    html = env.get_template("regulament.html").render(root="../../", **build.regulation_context(impl, {}))
    assert "Stadiu CE" in html and "Regulamentul de punere în aplicare (UE) 2019/317" in html and "INFR(2026)0001" in html
    # Fișa urmează fișa directivei (etapa 3): întoarcerea la listă, panoul României cu dovada, cifrele, cuprinsul.
    assert "Înapoi la regulamente" in html and 'class="ro-status"' in html and 'class="file-facts"' in html and 'class="file-nav"' in html
    assert "România: <span class=\"stage\" data-stage=\"reasoned_opinion\">Aviz motivat</span>" in html and "#caz-INFR-2026-0131" in html and 'id="caz-INFR-2026-0131"' in html
    # Explicația stadiului, scrisă pentru regulamente, cu sursele ei; nu cea pentru directive (transpunere). Pagina
    # scrisă de rulare o are; procedurile României pe regulamente sunt de aplicare greșită (datele de test le dau
    # tipul unei directive, necomunicare, pentru care explicația nu se arată).
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    notes = glossary.regulation_stages
    misapplied = impl.model_copy(deep=True)
    for c in next(x for x in misapplied.statuses if x.country == "RO").cases:
        c.kind = CaseKind.other_law
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    build.write_regulations(env, [misapplied], {}, DAY, glossary)
    html = (tmp_path / "site" / "regulament" / impl.regulation.celex / "index.html").read_text()
    assert notes[Stage.reasoned_opinion].explain in html
    assert re.search(r'Sursă: <a [^>]*href="https://commission\.europa\.eu/law/application-eu-law/implementing-eu-law/'
                     r'infringement-procedure_en">[^<]+</a> <span data-volatil>\(verificat la \d\d\.\d\d\.\d{4}\)</span>', html)
    # O reverificare a glosarului doar de dată (regulation_checked) nu schimbă amprenta fișei (docs/operare.md).
    from pipeline import amprenta
    later = glossary.model_copy(update={"regulation_stages": {
        k: v.model_copy(update={"sources": [s.model_copy(update={"retrieved": s.retrieved + timedelta(days=1)})
                                            for s in v.sources]}) for k, v in notes.items()}})
    monkeypatch.setattr(build, "SITE", tmp_path / "site-later")
    build.write_regulations(env, [misapplied], {}, DAY, later)
    html_later = (tmp_path / "site-later" / "regulament" / impl.regulation.celex / "index.html").read_text()
    assert html_later != html
    assert amprenta.fingerprint(html_later, tmp_path / "site-later", build.SITE_URL)[0] == \
        amprenta.fingerprint(html, tmp_path / "site", build.SITE_URL)[0]
    assert all("transpun" not in n.explain and "transpus" not in n.explain for n in notes.values())
    # Sesizarea: afirmația despre art. 260, cu sursa ei; nu pentru o procedură de necomunicare (aceea privește directivele).
    ref = misapplied.model_copy(deep=True)
    ro_ref = next(x for x in ref.statuses if x.country == "RO")
    ro_ref.stage = Stage.referred
    html = env.get_template("regulament.html").render(root="../../", stage_notes=notes, **build.regulation_context(ref, {}))
    assert notes[Stage.referred].explain in html and "articolul 260" in html and "CELEX:12016E260" in html
    for c in ro_ref.cases:
        c.kind = CaseKind.non_communication
    html = env.get_template("regulament.html").render(root="../../", stage_notes=notes, **build.regulation_context(ref, {}))
    assert notes[Stage.referred].explain not in html
    bare = impl.model_copy(deep=True)
    lead = next(c for c in next(x for x in bare.statuses if x.country == "RO").cases if c.active)
    lead.decisions = []  # o procedură deschisă fără nicio decizie în registru nu oprește construirea fișei
    page = env.get_template("regulament.html").render(root="../../", **build.regulation_context(bare, {}))
    assert "registrul Comisiei nu listează nicio decizie" in page and "România: procedură deschisă." in page
    assert "Procedură deschisă, fără decizii în registru" in page and "deschisă, fără decizii în registru</p>" in page
    # descrierea scurtă spune la fel: fără etapă, când procedura nu are decizii (și fără termen viitor)
    bare.regulation.deadlines = [t for t in bare.regulation.deadlines if t.date < bare.retrieved]
    desc = build.regulation_description(bare)
    assert desc.endswith(" România: procedură deschisă.") and len(desc) <= build.DESCRIPTION_MAX
    assert "State cu procedură deschisă</dt><dd>23 din 27" in html and "legal-content/RO/NIM/?uri=CELEX:32019R0317\">EUR-Lex" in html
    build.validate_regulation_links(impl)
    rows = build.regulation_rows(list(reports.values()), DAY)
    assert [x["celex"] for x in rows["deadline_rows"]] == ["32023R1804"] and rows["deadline_rows"][0]["next"] == date(2027, 1, 1)  # DAY este 4.10.2026
    assert {x["celex"] for x in rows["open_rows"]} == {"32019R0317", "32023R1114"} and [x["celex"] for x in rows["measure_rows"]] == ["32023R1114"]
    listing = env.get_template("regulamente.html").render(root="../", retrieved=DAY, window=cellar.window(DAY), **rows)
    assert 'Cu proceduri deschise ale Comisiei <span class="reg-group-n" data-total="2">(2)</span>' in listing and 'Cu termene în EUR-Lex <span class="reg-group-n" data-total="1">(1)</span>' in listing
    # Filtrul paginii: fiecare rând poartă CELEX-ul (un regulament din mai multe colecții se numără o dată) și textul căutat.
    assert listing.count('data-celex="32023R1114"') == 2 and 'id="regfinder"' in listing and "data-active" in listing and "static/jetoane.js" in listing
    # Sursa registrului poartă data la care a fost întrebat: a verificării săptămânale pentru AFIR, a zilei pentru procedurile preluate.
    assert {s.sources[-1].retrieved for s in afir.statuses} == {date(2026, 10, 1)}
    assert next(x for x in at.sources if "registrul" in x.label).retrieved == DAY
    assert [str(x.url) for x in g.sources] == [f"https://eur-lex.europa.eu/legal-content/RO/ALL/?uri=CELEX:32023R1804"]  # niciun text arhivat
    # O procedură închisă după verificarea săptămânală: pagina și lista o spun, din răspunsul de azi al registrului.
    for s in impl.statuses:
        for c in s.cases:
            c.active = False
    assert "între timp s-a închis" in build.regulation_why(impl)[0]
    rows = build.regulation_rows(list(reports.values()), DAY)
    assert {x["celex"] for x in rows["open_rows"]} == {"32023R1114"} and [x["celex"] for x in rows["closed_rows"]] == ["32019R0317"]
    assert rows["listed"] == rows["total"] - 1  # numai în nota „închise între timp”: nu intră în numitorul căutării


def test_regulation_cards_and_open_data(raw, tmp_path, monkeypatch):
    from pipeline import run
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    monkeypatch.setattr(run, "TEXTS", tmp_path / "t")
    reports = {r.regulation.celex: r for r in run.regulation_reports(_reg_bulk(raw, {"32019R0317": brief, "32023R1114": brief}), DAY, {})}
    env = build._env()
    afir = build.regulation_card_context(reports["32023R1804"], {})
    card = env.get_template("infografic-regulament.html").render(root="../../", **afir)
    assert "01.01.2027" in card and "art. 5 alin. (1)" in card and "Termenele și regulamentul pe EUR-Lex" in card
    assert afir["next_deadline"] == date(2027, 1, 1)  # DAY este 4.10.2026: 31.12.2025 a trecut
    impl = build.regulation_card_context(reports["32019R0317"], {})
    card = env.get_template("infografic-regulament.html").render(root="../../", **impl)
    assert 'class="tile' in card and "registrul Comisiei Europene" in card
    page = env.get_template("regulament.html").render(root="../../", **build.regulation_context(reports["32019R0317"], {}))
    assert "/regulament/32019R0317/infografic.png" in page and "date/regulamente/32019R0317.csv" in page
    build.write_regulation_open_data(list(reports.values()), tmp_path / "date" / "regulamente")
    assert (tmp_path / "date" / "regulamente" / "32023R1804.json").exists()
    rows = (tmp_path / "date" / "regulamente.csv").read_text().splitlines()
    assert len(rows) == 1 + 27 * len(reports)
    terms = (tmp_path / "date" / "regulamente-termene.csv").read_text().splitlines()
    assert len(terms) == 1 + sum(len(r.regulation.deadlines) for r in reports.values())
    assert "cel_tarziu_doar_pentru" in terms[0] and "citat_din" in terms[0]
    # Codurile și booleenii publicați sunt românești (open_data.CODE_RO, da/nu).
    cells = {c for line in (*rows[1:], *terms[1:]) for c in next(csv.reader([line]))}
    assert {"True", "False", "regulation", "implementing", "due_no_action"}.isdisjoint(cells) and "fara_procedura_deschisa" in cells


def test_regulation_deadline_details_on_page_and_links(raw, tmp_path, monkeypatch):
    from pipeline import run
    from pipeline.models import RegulationDeadline
    fd = "http://publications.europa.eu/resource/authority/fd_361"
    # O trimitere aflată și într-un rând cu „cel târziu”, și într-un rând simplu (adoptarea și aplicarea art. 3 alin. (1),
    # 32019L0879) nu păstrează nicio mențiune; una aflată numai într-un rând cu mențiune o păstrează.
    notes = cellar.parse_date_notes(_sparql([
        {"d": "2020-12-28", "note": f"{{ADOPTION|{fd}/ADOPTION}} {{AU+TARD|{fd}/AU}} {{V|{fd}/V}} {{ART|{fd}/ART}} 3.1"},
        {"d": "2020-12-28", "note": f"{{APPLICATION|{fd}/APPLICATION}} {{V|{fd}/V}} {{ART|{fd}/ART}} 3.1 {{ET|{fd}/ET}} 4"},
        {"d": "2020-12-28", "note": f"{{AU+TARD|{fd}/AU}} {{V|{fd}/V}} {{ART|{fd}/ART}} 5"},
    ]))
    assert notes[date(2020, 12, 28)]["latest_refs"] == ["5"] and not notes[date(2020, 12, 28)]["at_latest"]
    src = [Source(label="x", url="https://eur-lex.europa.eu/legal-content/RO/ALL/?uri=CELEX:32019R0006", retrieved=DAY)]
    t = RegulationDeadline(date=date(2022, 1, 28), articles=["153.4", "154"], latest_refs=["154"], earliest_refs=["153.4"],
                           amended_by=["32018R0605R(01)"], quote="Până la 28 ianuarie 2022 …", quote_from="154",
                           sources=src + [Source(label="t", url="https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32019R0006", retrieved=DAY)])
    assert build.deadline_refs(t) == ["art. 153 alin. (4) (cel mai devreme)", "art. 154 (cel târziu)"]
    monkeypatch.setattr(run, "TEXTS", tmp_path / "t")
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path / "t")  # pagina întreabă arhiva dacă textul este acolo
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    report = run.regulation_reports(_reg_bulk(raw, {"32019R0317": brief}), DAY, {})[-1]  # AFIR, niciun text arhivat
    report.regulation.deadlines = [t, RegulationDeadline(date=date(2027, 1, 1), articles=["5.1"], sources=src)]  # una fără citat
    report.regulation.text_unavailable = DAY
    build.validate_regulation_links(report)  # legătura rectificării trece verificarea formatului EUR-Lex
    page = build._env().get_template("regulament.html").render(root="../../", **build.regulation_context(report, {}))
    assert "Ce spune regulamentul (art. 154)" in page and "uri=CELEX:32018R0605R(01)" in page
    assert "Cellar nu avea textul regulamentului în română<span data-volatil> la 4 octombrie 2026</span>" in page
    report.regulation.text_unavailable, report.regulation.text_too_large = None, DAY  # Cellar îl avea: pagina o spune
    page = build._env().get_template("regulament.html").render(root="../../", **build.regulation_context(report, {}))
    assert "Cellar nu avea" not in page and "depășea<span data-volatil> la 4 octombrie 2026</span> limita arhivei noastre" in page
    report.regulation.deadlines[0].amended_by = ["32018R0605R(1)"]
    with pytest.raises(ValueError, match="legătură EUR-Lex cu format greșit"):
        build.validate_regulation_links(report)


def test_regulation_summary_on_page(raw):
    from pipeline import content, run
    auto = content.load_auto_summaries(Path(__file__).parent.parent / "content" / "regulation_summaries.yaml")
    assert all(s.reviewed in ("auto", "human") and s.sources for s in auto.values())  # fișierul real se încarcă și se validează
    summary = Summary(text="Stabilește reguli pentru stațiile de încărcare. Se aplică în toată Uniunea.", checked=DAY,
                      reviewed="auto", basis="text",
                      sources=[Source(label="EUR-Lex, textul Regulamentului (UE) 2023/1804",
                                      url="https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32023R1804", retrieved=DAY)])
    reports = run.regulation_reports(_reg_bulk(raw, {}), DAY, {}, {"32023R1804": summary, "32099R0001": summary})
    report = next(r for r in reports if r.regulation.celex == "32023R1804")
    assert report.regulation.summary == summary
    page = build._env().get_template("regulament.html").render(root="../../", **build.regulation_context(report, {}))
    lead = page.split('<p class="lead">')[1].split("</p>")[0]
    assert lead == summary.text and "Nu a fost citit încă de un om" in page and "Titlul oficial" in page
    # og:description și meta description sunt descrierea scurtă (numărul, subiectul, termenul); rezumatul e pe pagină
    assert f'<meta property="og:description" content="{escape(build.regulation_description(report))}">' in page
    assert f'<meta property="og:title" content="{escape(build.regulation_title(report.regulation))}">' in page
    assert summary.sources[0] in build.regulation_context(report, {})["all_sources"]  # listat la "Toate sursele"
    build.validate_regulation_links(report)
    report.regulation.summary = summary.model_copy(update={"sources": [Source(
        label="x", url="https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=32023R1804", retrieved=DAY)]})
    with pytest.raises(ValueError, match="legătură EUR-Lex cu format greșit"):
        build.validate_regulation_links(report)


def test_home_page_mentions_regulations(raw, statuses):
    env = build._env()
    assert "regulamente/" not in build.render_home(env, [_home_report(raw, statuses)], {}).split("<footer")[0].split("<main")[-1]
    env.globals["regs"] = {"total": 880, "open": 71, "ro_open": 12}
    html = build.render_home(env, [_home_report(raw, statuses)], {})
    assert "Urmărim separat 880 de regulamente; 71 au proceduri deschise, 12 cu România printre state" in html
    assert 'href="regulamente/"' in html and 'href="date/regulamente.csv"' in html


def test_official_regulation_number_as_the_title_writes_it():
    from pipeline import run
    m = run.OFFICIAL_REG_EN.search("EEC/EAEC Council: Regulation No 31 (EEC), 11 (EAEC), laying down the Staff Regulations")
    assert m.group(0) == "Regulation No 31 (EEC), 11 (EAEC)"
    for title, official in [
        ("Regulamentul (UE, Euratom) nr. 609/2014 al Consiliului din 26 mai 2014", "609/2014"),
        ("Regulamentul de Punere în Aplicare (UE) 2019/1780 al Comisiei", "2019/1780"),
        ("Regulamentul (CE) nr. 2027/97 al Consiliului din 9 octombrie 1997", "2027/97"),
        ("Regulamentul (EURATOM) 2021/100 al Consiliului", "2021/100"),
        ("Regulamentul (CEE, Euratom) nr. 1553/89 al Consiliului", "1553/89"),
    ]:
        assert run.OFFICIAL_REG.match(title).group(1) == official
    with pytest.raises(ValueError, match="marcajului „în vigoare”: "):
        cellar.parse_regulation(_sparql([{"celex": "32023R1804", "p": "x#resource_legal_in-force", "o": "maybe"}]))


def test_write_regulations_counts_and_guards_the_count(raw, tmp_path, monkeypatch, capsys):
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    monkeypatch.setattr(run, "TEXTS", tmp_path / "texts")
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    reports = run.regulation_reports(_reg_bulk(raw, {"32019R0317": brief, "32023R1114": brief}), DAY, {})
    run.write_regulations(reports)
    assert sorted(p.stem for p in (tmp_path / "regulations").glob("*.json")) == ["32019R0317", "32023R1114", "32023R1804"]
    assert "regulamente: 3 (cu o procedură deschisă: 2, cu măsuri: 1, cu un termen în perioada urmărită: 1); prelucrate pentru prima dată: 3" in capsys.readouterr().out
    for n in range(20):
        (tmp_path / "regulations" / f"3202{n % 10}R{n:04d}.json").write_text("{}")
    with pytest.raises(ValueError, match="datele Cellar par incomplete"):
        run.write_regulations(reports)


def test_methodology_counts_only_the_listed_acts_classified_yes(raw, statuses, monkeypatch):
    """Filtrul „Te privesc direct” (D-015): metodologia numără numai actele cu rând pe pagina Directive sau în cele trei
    liste ale paginii Regulamente, încadrate „da”; un „nu” și un CELEX care nu e pe site nu intră."""
    from pipeline import cetateni, run
    report, _ = _sanctions_report(raw, statuses)
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    regs = run.regulation_reports(_reg_bulk(raw, {"32019R0317": brief, "32023R1114": brief}), DAY, {})
    listed = [r.regulation.celex for r in regs if build._listed(r)]
    assert len(listed) >= 2
    monkeypatch.setattr(cetateni, "load", lambda path=None: {
        report.directive.celex: True, listed[0]: True, listed[1]: False, "32099R0001": True, "32099L0001": True})
    glossary = content.load_glossary(Path(__file__).resolve().parent.parent / "content" / "glossary.yaml")
    ctx = build.methodology_context([report], glossary, None, regs)
    assert (ctx["n_direct_dir"], ctx["n_direct_reg"]) == (1, 1)
    html = build._env().get_template("metodologie.html").render(root="../", **ctx)
    section = html.split('<h2 id="te-privesc-direct" tabindex="-1">', 1)[1].split("</section>", 1)[0]
    assert "Azi sunt în filtru 1 directivă și 1 regulament." in section
    # Fără nicio încadrare, nimic nu intră în filtru.
    monkeypatch.setattr(cetateni, "load", lambda path=None: {})
    ctx = build.methodology_context([report], glossary, None, regs)
    assert (ctx["n_direct_dir"], ctx["n_direct_reg"]) == (0, 0)


def test_direct_filter_leaves_out_acts_no_longer_in_force(raw, statuses, monkeypatch):
    """Decizia proprietarului din 2026-12-07: un act al cărui sfârșit de valabilitate a trecut și pe care Cellar nu îl
    mai marchează „în vigoare” nu apare în filtru, deși încadrarea lui rămâne „da”."""
    from pipeline import cetateni, run
    report, _ = _sanctions_report(raw, statuses)
    reg = run.regulation_reports(_reg_bulk(raw, {}), DAY, {})[0]
    monkeypatch.setattr(cetateni, "load", lambda path=None: {report.directive.celex: True, reg.regulation.celex: True})
    before = timedelta(days=1)
    for r, field in ((report, "directive"), (reg, "regulation")):
        def ended(until, flag):
            act = getattr(r, field).model_copy(update={"valid_until": until, "in_force_flag": flag})
            return r.model_copy(update={field: act})
        celex = getattr(r, field).celex
        for until, flag, shown in ((None, None, True), (None, False, True), (r.retrieved, False, True),
                                   (r.retrieved - before, True, True), (r.retrieved - before, False, False),
                                   (r.retrieved - before, None, False)):
            assert (celex in build.direct_acts([ended(until, flag)])) == shown, (field, until, flag)
    gone = report.model_copy(update={"directive": report.directive.model_copy(
        update={"valid_until": report.retrieved - before, "in_force_flag": False})})
    assert [row["direct"] for row in build.register_rows([report], {})] == [True]
    assert [row["direct"] for row in build.register_rows([gone], {})] == [False]
    assert (build.direct_context([report], [], DAY)["n"], build.direct_context([gone], [], DAY)["n"]) == (1, 0)


def test_parse_directive_reads_the_end_of_validity():
    p = "http://publications.europa.eu/ontology/cdm#resource_legal_"
    def parsed(flag, *untils):
        out = cellar.parse_directive(_sparql([{"p": p + "in-force", "o": flag},
                                              *({"p": p + "date_end-of-validity", "o": u} for u in untils)]))
        return out["valid_until"], out["in_force_flag"]
    assert parsed("0", "2025-10-11", "2024-07-17") == (date(2025, 10, 11), False)  # 2012/27
    assert parsed("1", "2024-07-17", "9999-12-31") == (None, True)  # un sfârșit parțial
    assert parsed("1") == (None, True)
    with pytest.raises(ValueError, match="în vigoare"):
        parsed("poate")


def test_register_page_carries_the_direct_filter(raw, statuses, monkeypatch):
    """Elementele pe care static/filter.js le caută pentru filtrul „Te privesc direct”: fără unul dintre ele,
    scriptul se oprește înainte să arate formularul."""
    from pipeline import cetateni
    report, _ = _sanctions_report(raw, statuses)
    monkeypatch.setattr(cetateni, "load", lambda path=None: {report.directive.celex: True})
    rows = build.register_rows([report], {})
    assert [r["direct"] for r in rows] == [True]
    html = (CONTENT.parent / "templates" / "registru.html").read_text()
    for marker in ('name="direct"', "data-apart", "data-empty-plain", "data-empty-direct", "data-empty-search",
                   'data-direct="da"', 'href="{{ root }}metodologie/#te-privesc-direct"'):
        assert marker in html, marker
    js = (CONTENT.parent / "static" / "filter.js").read_text()
    for selector in ("[data-apart]", "[data-empty-plain]", "[data-empty-direct]", "[data-empty-search]"):
        assert selector in js, selector


def _undated_raw(raw):
    """Răspunsurile CCD2 cu toate datele de transpunere scoase: forma unei codificări precum
    2009/147, pentru care Cellar nu înregistrează nicio dată (2026-11-21)."""
    out = copy.deepcopy(raw)
    rows = out["cellar_directive"]["results"]["bindings"]
    out["cellar_directive"]["results"]["bindings"] = [r for r in rows if not r["p"]["value"].endswith("directive_date_transposition")]
    out["cellar_date_notes"] = {"results": {"bindings": []}}
    out["tracked_reason"] = "open_case"
    return out


def test_directive_without_a_transposition_date_is_shown_like_a_regulation(raw, capsys):
    # Decizia proprietarului din 2026-11-21: 17 directive cu proceduri deschise (2009/147 Păsări, 2003/88 Timpul de lucru,
    # 2021/555 Arme de foc, ...) nu au dată de transpunere în Cellar și registrul nu fusese întrebat niciodată despre ele.
    d = make_directive(None, _undated_raw(raw), DAY, "32023L2225")
    assert d.main_deadline is None and d.transposition_dates == [] and d.tracked_reason == "open_case"
    assert "nicio dată de transpunere în Cellar" in capsys.readouterr().out
    assert all(m.label_ro != "Termen de transpunere" for m in d.milestones)

    def case(n, active, stage, day):
        return Case(number=n, country="RO", title="t", active=active, kind=CaseKind.bad_application, kind_ro="x",
                    decisions=[Decision(date=day, stage=stage, label_ro="x")])

    # O procedură închisă este numai istoric, oricând ar fi fost deschisă; fără termen, nu există „termen neîmplinit”.
    closed = case("CLOSED", False, Stage.case_closed, date(2026, 1, 20))
    ro = next(s for s in all_statuses(d, [], [closed], DAY) if s.country == "RO")
    assert (ro.stage, ro.days_from_deadline, [c.number for c in ro.cases]) == (Stage.due_no_action, None, ["CLOSED"])
    opened = case("OPEN", True, Stage.formal_notice, date(2026, 7, 1))
    statuses = all_statuses(d, [], [closed, opened], DAY)
    ro = next(s for s in statuses if s.country == "RO")
    assert (ro.stage, ro.stage_date) == (Stage.formal_notice, date(2026, 7, 1))
    assert all(s.stage == Stage.due_no_action for s in statuses if s.country != "RO")

    from pipeline.models import DirectiveReport
    report = DirectiveReport(directive=d, retrieved=DAY, statuses=statuses)
    dated = _home_report(raw, {s.country: s for s in all_statuses(make_directive(ENTRY, raw, DAY), [], [], DAY)})
    ctx = build.home_context([dated, report], {})
    undated = next(r for r in ctx["rows"] if r["deadline"] is None)
    assert ctx["rows"][0] is undated and (undated["due"], undated["year"], undated["days"]) == ("none", None, None)
    assert (ctx["n_past"], ctx["n_future"], ctx["n_undated"]) == (2, 0, 1)  # cea fără dată se numără cu cele cu termenul trecut
    build.render_home(build._env(), [dated, report], {})

    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    html = build._env().get_template("directive.html").render(root="../../", **build._context(report, glossary, {}))
    assert "EUR-Lex nu înregistrează nicio dată de transpunere pentru această directivă" in html
    assert 'class="validity"' not in html and "Termenul a trecut" not in html
    assert glossary.terms["no_deadline"].explain.split(",")[0] in html  # celelalte state, fără procedură
    card = build._env().get_template("infografic-card.html").render(root="../../", **build.card_context(report))
    assert "fără dată de transpunere în EUR-Lex" in card


def test_undated_directive_cannot_take_a_hand_set_deadline_or_track_by_deadline(raw):
    with pytest.raises(ValueError, match="Cellar nu înregistrează nicio dată de transpunere"):
        make_directive({**ENTRY, "main_deadline": date(2025, 11, 20)}, _undated_raw(raw), DAY)
    with pytest.raises(ValidationError, match="urmărită numai printr-o procedură deschisă"):
        make_directive(None, {**_undated_raw(raw), "tracked_reason": "deadline"}, DAY, "32023L2225")


def test_weekly_scan_asks_about_directives_without_a_transposition_date():
    from pipeline.run import directives_to_scan
    row = lambda c, d: {"celex": {"type": "literal", "value": c}, "d": {"type": "literal", "value": d}}  # noqa: E731
    registry = {"results": {"bindings": [row("32011L0007", "2013-03-16"), row("32023L2225", "2025-11-20")]}}
    # 2009/147 este numai în interogarea tuturor directivelor (Cellar nu are dată de transpunere pentru ea).
    out = directives_to_scan(registry, ["32009L0147", "32011L0007", "32023L2225"], {"32023L2225"})
    assert out == ["32009L0147", "32011L0007"]


def test_all_directives_query_is_restricted_by_resource_type():
    # Filtrul CELEX peste toate operele din Cellar a durat 135-181 s la 2026-12-03 (limita: 180 s); restrânsă întâi
    # la tipurile de resursă ale directivelor, interogarea a durat 4-5 s, cu același rezultat.
    q = cellar.directives_query()
    types = [f"<http://publications.europa.eu/resource/authority/resource-type/{t}>" for t in ("DIR", "DIR_IMPL", "DIR_DEL")]
    assert all(t in q for t in types)
    assert "?w cdm:work_has_resource-type ?t ;" in q and f'FILTER(REGEX(STR(?celex), "{cellar.DIRECTIVE_CELEX}"))' in q
    # Nu mai este scanarea generală (un singur tipar pe ?w, fără restrângere) și nici sectorul sau tipul actului
    # (literali al căror tip de date diferă de la un act la altul în Cellar).
    assert "?w cdm:resource_legal_id_celex ?celex .\n  FILTER" not in q
    assert "resource_legal_id_sector" not in q and "resource_legal_type" not in q
    assert cellar.body_size(q) <= cellar.MAX_BODY


def test_directive_list_guard(capsys):
    from pipeline.run import MAX_MISSING_FROM_LIST, check_directive_list, directives_to_scan
    row = lambda c, d: {"celex": {"type": "literal", "value": c}, "d": {"type": "literal", "value": d}}  # noqa: E731
    registry = {"results": {"bindings": [row("32011L0007", "2013-03-16"), row("32019L0997", "1001-01-01")]}}
    listed = [f"3{2000 + i:04d}L{i:04d}" for i in range(1, 91)] + ["32011L0007", "32019L0997"]
    asked = [f"3{2000 + i:04d}L{i:04d}" for i in range(1, 101)] + ["32023R1114"]  # regulamentele nu se numără
    # 92 față de 100: o scădere mică trece
    assert check_directive_list(registry, listed, {"asked": asked}) == sorted(listed)
    assert capsys.readouterr().out == ("directive întrebate de verificarea săptămânală anterioară care lipsesc din lista "
                                       "din Cellar: 10 (32091L0091, 32092L0092, 32093L0093, 32094L0094, 32095L0095, "
                                       "32096L0096, 32097L0097, 32098L0098, 32099L0099, 32100L0100)\n")
    check_directive_list(registry, listed[2:], {"asked": asked})  # exact 90 față de 100 (plus un regulament) trece
    check_directive_list(registry, listed, {})  # fără o verificare săptămânală arhivată
    # Câteva directive din interogarea datelor de transpunere (inclusiv cu data fictivă 1001-01-01) pot lipsi din listă:
    # se adaugă și se tipăresc (32026L2824, la 2026-12-24).
    capsys.readouterr()
    assert check_directive_list(registry, listed[:-1], {}) == sorted(listed)
    assert capsys.readouterr().out == ("directive cu date de transpunere care lipsesc din lista tuturor directivelor din "
                                       "Cellar, adăugate în ea: 1 (32019L0997)\n")
    # Numai prin lista completată ajunge la verificarea săptămânală o directivă care are doar data fictivă.
    assert "32019L0997" not in directives_to_scan(registry, listed[:-1], set())
    assert "32019L0997" in directives_to_scan(registry, check_directive_list(registry, listed[:-1], {}), set())
    # Exact pragul trece; una peste el oprește rularea.
    extra = [f"32018L{i:04d}" for i in range(1, MAX_MISSING_FROM_LIST + 2)]
    wide = {"results": {"bindings": [row(c, "2020-01-01") for c in extra]}}
    assert check_directive_list(wide, listed + extra[:1], {}) == sorted(listed + extra)
    with pytest.raises(ValueError, match="lipsesc din lista tuturor directivelor din Cellar: 4 \\(32018L0001, "):
        check_directive_list(wide, listed, {})
    # Completarea nu ascunde o scădere de peste 10%: se compară lista primită, nu cea completată.
    with pytest.raises(ValueError, match="directive în lista din Cellar: 90; "):
        check_directive_list(wide, listed[3:] + extra[:1], {"asked": asked + extra[:1]})
    # O scădere de peste 10% față de directivele despre care a întrebat verificarea săptămânală anterioară oprește rularea,
    # oricât de mică ar fi verificarea.
    with pytest.raises(ValueError, match="directive în lista din Cellar: 89; verificarea săptămânală anterioară a întrebat despre 100"):
        check_directive_list(registry, listed[3:], {"asked": asked})
    with pytest.raises(ValueError, match="directive în lista din Cellar: 0; verificarea săptămânală anterioară a întrebat despre 1"):
        check_directive_list({"results": {"bindings": []}}, [], {"asked": ["32011L0007"]})


def test_directive_with_an_open_case_missing_from_the_list_stays_tracked(monkeypatch, tmp_path, capsys):
    """O directivă fără dată de transpunere, urmărită numai printr-o procedură deschisă, nu iese de pe site pentru că
    lipsește din lista tuturor directivelor din Cellar; iese când registrul nu-i mai arată nicio procedură deschisă."""
    import httpx
    from pipeline import run
    row = lambda c: {"celex": {"type": "literal", "value": c}, "d": {"type": "literal", "value": "2013-03-16"}}  # noqa: E731
    registry = {"results": {"bindings": [row("32011L0007")]}}
    case = [{"number": "INFR(2024)4004", "state": "Romania", "type": "Bad application of directives"}]
    uk = [{"number": "INFR(2015)0001", "state": "United Kingdom", "type": "Bad application of directives"}]
    listed = ["32011L0007", "32003L0088"]
    previous = {"scanned": "2026-12-20", "rule": run.SCAN_RULE,
                "asked": ["32003L0088", "32009L0147", "32011L0007", "32023R1114"],
                "cases": {"32009L0147": case, "32023R1114": case}}
    monkeypatch.setattr(run, "RAW", tmp_path)
    _archive_scan(tmp_path, "2026-12-23", previous)
    # Pragul de 90% privește lista primită; aici lista întrebată anterior are numai trei directive.
    monkeypatch.setattr(run, "MIN_SHARE_OF_PREVIOUS", 0.5)

    def scan(day):
        everything = run.check_directive_list(registry, listed, run._previous_scan())
        return run._open_case_scan(None, run.directives_to_scan(registry, everything, set()), day)

    def tracked(open_scan):
        return run.select({"cellar_registry": registry, "themis_open_scan": open_scan}, date(2026, 12, 24))

    # Verificarea refolosită: registrul nu este întrebat din nou, procedura rămâne.
    asked = []
    monkeypatch.setattr(themis, "scan_open_cases", lambda client, celexes: asked.extend(celexes) or {})
    out = scan(date(2026, 12, 24))
    assert asked == [] and out["cases"] == {"32009L0147": case} and tracked(out) == {"32009L0147": "open_case"}
    assert ("directive fără date de transpunere în răspunsul de azi, dar cu o procedură deschisă la verificarea săptămânală "
            "anterioară, care lipsesc din lista tuturor directivelor din Cellar, adăugate în ea: 1 (32009L0147)\n") in capsys.readouterr().out

    # Verificarea nouă întreabă și despre ea: procedura încă deschisă o ține, una închisă o lasă să iasă.
    monkeypatch.setattr(themis, "scan_open_cases", lambda client, celexes: {c: case for c in celexes if c == "32009L0147"})
    assert tracked(scan(date(2026, 12, 27))) == {"32009L0147": "open_case"}
    monkeypatch.setattr(themis, "scan_open_cases", lambda client, celexes: asked.extend(celexes) or {})
    closed = scan(date(2026, 12, 27))
    assert "32009L0147" in asked and tracked(closed) == {}
    assert run.check_directive_list(registry, listed, closed) == sorted(listed)  # nu mai este adăugată

    # Registrul nu răspunde: verificarea de rezervă păstrează procedura.
    def down(client, celexes):
        raise httpx.ReadTimeout("The read operation timed out")
    monkeypatch.setattr(themis, "scan_open_cases", down)
    fallback = scan(date(2026, 12, 28))
    assert "fallback" in fallback and tracked(fallback) == {"32009L0147": "open_case"}

    # Nu se adaugă: numai o procedură a Regatului Unit; o verificare după altă regulă; un regulament.
    assert run.check_directive_list(registry, listed, {**previous, "cases": {"32009L0147": uk}}) == sorted(listed)
    assert run.check_directive_list(registry, listed, {**previous, "rule": "alta"}) == sorted(listed)
    # Cele două feluri de lipsă se numără împreună, fiecare directivă o singură dată.
    cases = {f"32001L{i:04d}": case for i in range(1, run.MAX_MISSING_FROM_LIST + 1)}
    full = {"rule": run.SCAN_RULE, "cases": cases}
    assert run.check_directive_list(registry, listed, full) == sorted([*listed, *cases])
    both = {"rule": run.SCAN_RULE, "cases": {**dict(list(cases.items())[1:]), "32011L0007": case}}
    assert run.check_directive_list(registry, listed[1:], both) == sorted([*listed, *list(cases)[1:]])
    with pytest.raises(ValueError, match="lipsesc din lista tuturor directivelor din Cellar: 4 \\(32001L0001, "):
        run.check_directive_list(registry, listed[1:], full)


def test_phase_durations(tmp_path, capsys):
    from pipeline import run
    assert [run.format_duration(s) for s in (0.04, 4.84, 59.94, 59.96, 135.1, 3600)] == [
        "0,0 s", "4,8 s", "59,9 s", "1 min 00 s", "2 min 15 s", "60 min 00 s"]
    run.start_phases()
    with run.phase("Cellar: toate directivele (directives_query)"):
        pass
    run.step("Cellar: monitorizarea (acte legate, propuneri)")
    run.handled()  # o eroare tratată: rularea continuă, faza este marcată
    run.step("Themis: procedurile pe act și pe stat")
    with pytest.raises(RuntimeError), run.phase("Cellar: regulamentele în vigoare (regulations_in_force_query)"):
        raise RuntimeError("timeout")
    run.end_phases(failed=True)  # faza oprită s-a înregistrat deja: nu încă o dată
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("durata: Cellar: toate directivele (directives_query): ") and out[0].endswith(" s")
    assert out[1].endswith(" s (eroare tratată; rularea a continuat)")
    assert out[3].endswith(" s (oprită de o eroare)")
    assert [(name, note) for name, _, note in run.PHASES] == [
        ("Cellar: toate directivele (directives_query)", ""),
        ("Cellar: monitorizarea (acte legate, propuneri)", run.HANDLED),
        ("Themis: procedurile pe act și pe stat", ""),
        ("Cellar: regulamentele în vigoare (regulations_in_force_query)", run.STOPPED)]
    # O eroare tratată într-o fază măsurată cu phase (verificarea săptămânală refolosită): marcată; nota nu trece
    # la faza următoare.
    run.start_phases()
    with run.phase("Themis: verificarea săptămânală"):
        run.handled()
    with run.phase("Cellar: denumirile domeniilor (area_labels_query)"):
        pass
    run.step("Portalul legislativ")
    run.end_phases(failed=False)
    assert [note for _, _, note in run.PHASES] == [run.HANDLED, "", ""]
    # O eroare într-o fază începută cu step: faza își păstrează numele.
    run.start_phases()
    run.step("arhivarea datelor brute")
    run.end_phases(failed=True)
    assert [(name, note) for name, _, note in run.PHASES] == [("arhivarea datelor brute", run.STOPPED)]
    # O eroare între faze: timpul de după ultima fază, cu numele ei.
    run.start_phases()
    with run.phase("Cellar: toate directivele (directives_query)"):
        pass
    run.end_phases(failed=True)
    assert run.PHASES[-1][0] == "după „Cellar: toate directivele (directives_query)”, până la eroare"
    assert run.PHASES[-1][2] == run.STOPPED
    # Fără eroare, faza în curs se încheie normal.
    run.start_phases()
    run.step("arhivarea datelor brute")
    run.end_phases(failed=False)
    assert [(name, note) for name, _, note in run.PHASES] == [("arhivarea datelor brute", "")]
    capsys.readouterr()
    summary = tmp_path / "summary.md"
    run.phase_summary([("Cellar: toate directivele (directives_query)", 135.1, ""), ("Portalul legislativ", 4.84, run.STOPPED)],
                      str(summary))
    assert summary.read_text() == (
        "## Durata fazelor preluării\n\n| Faza | Durata |\n|---|---|\n"
        "| Cellar: toate directivele (directives_query) | 2 min 15 s |\n"
        "| Portalul legislativ | 4,8 s (oprită de o eroare) |\n\nTotal: 2 min 20 s.\n\n")
    run.phase_summary([], str(tmp_path / "gol.md"))
    assert not (tmp_path / "gol.md").exists()
    # Rezumatul jobului este numai pentru întreținere: o eroare la scriere nu oprește rularea.
    run.phase_summary([("Portalul legislativ", 1.0, "")], str(tmp_path / "lipsa" / "summary.md"))
    assert "durata fazelor nu a fost scrisă în rezumatul jobului (FileNotFoundError" in capsys.readouterr().out


# Un text mai vechi: articole și alineate fără id-uri, ca al 2002/49 (verificat la 2026-11-21).
FLAT_TEXT = """<html xmlns="http://www.w3.org/1999/xhtml"><body>
<p class="ti-art">Articolul 13</p><p class="normal">(1) Comisia prezintă un raport până la 18 iulie 2009.</p>
<p class="ti-art">Articolul 14</p><p class="sti-art">Transpunerea</p>
<p class="normal">(1)   Statele membre pun în aplicare actele cu putere de lege și actele administrative necesare pentru a se conforma prezentei directive, până la 18 iulie 2004. Statele membre informează de îndată Comisia cu privire la aceasta.</p>
<p class="normal">Atunci când statele membre adoptă aceste acte, ele cuprind o trimitere la prezenta directivă.</p>
<p class="normal">(2)   Statele membre comunică textul până la 18 iulie 2005.</p>
<p class="ti-art">Articolul 15</p><p class="normal">Prezenta directivă intră în vigoare.</p>
</body></html>"""


def _deadline_notes(celex, *rows):
    return {"results": {"bindings": [
        {"celex": {"type": "literal", "value": celex}, "d": {"type": "literal", "value": d},
         "note": {"type": "literal", "value": note}} for d, note in rows]}}


LATEST = "{AU+TARD|http://publications.europa.eu/resource/authority/fd_335/AU%2BTARD} {ART|http://publications.europa.eu/resource/authority/fd_335/ART} "


def test_quote_flat_reads_an_article_and_paragraph_without_ids():
    import xml.etree.ElementTree as ET
    from pipeline import texts
    root = ET.fromstring(FLAT_TEXT)
    quote, article = texts.quote_flat(root, "14.1", date(2004, 7, 18))
    assert article == "14.1" and quote.startswith("Statele membre pun în aplicare") and "18 iulie 2004" in quote
    assert texts.quote_flat(root, "14.1", date(2005, 7, 18)) is None  # la alineatul 2, nu la 1
    assert texts.quote_flat(root, "14", date(2005, 7, 18))[0].startswith("Statele membre comunică")
    assert texts.quote_flat(root, "14.1", date(2004, 7, 19)) is None and texts.quote_flat(root, "16", date(2004, 7, 18)) is None


def test_a_cellar_deadline_sets_the_main_deadline_only_when_the_text_writes_it(raw, tmp_path, monkeypatch, capsys):
    import gzip
    from pipeline import run
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    (tmp_path / "32023L2225.ron.xhtml.gz").write_bytes(gzip.compress(FLAT_TEXT.encode()))
    report_row = ("2009-07-18", LATEST + "13.1")  # „cel târziu”, dar un raport, nu legile naționale
    ok = _deadline_notes("32023L2225", report_row, ("2004-07-18", LATEST + "14.1"))
    d = make_directive(None, {**_undated_raw(raw), "cellar_deadline_notes": ok}, DAY, "32023L2225")
    assert (d.main_deadline, d.transposition_dates, d.tracked_reason) == (date(2004, 7, 18), [date(2004, 7, 18)], "open_case")
    note = d.transposition_notes[0]
    assert note.quote.startswith("Statele membre pun în aplicare") and note.articles == ["14.1"]
    assert d.deadline_from_field and d.main_deadline_note and "nu o înregistrează ca dată de transpunere" in d.main_deadline_note.label_ro
    assert "art. 14 alin. (1)" in d.main_deadline_note.label_ro
    assert "stabilește termenul de transpunere" in capsys.readouterr().out
    # 2001/42: data Cellar diferă cu o zi de cea scrisă în articol -> nu se folosește, iar raportul rulării o spune.
    off = _deadline_notes("32023L2225", ("2004-07-17", LATEST + "14.1"))
    d = make_directive(None, {**_undated_raw(raw), "cellar_deadline_notes": off}, DAY, "32023L2225")
    assert d.main_deadline is None and "termenul din Cellar 2004-07-17 („cel târziu”" in capsys.readouterr().out
    # Fără mențiunea „cel târziu”: nu se folosește nici ea.
    loose = _deadline_notes("32023L2225", ("2004-07-18", "{ART|http://publications.europa.eu/resource/authority/fd_335/ART} 14.1"))
    assert make_directive(None, {**_undated_raw(raw), "cellar_deadline_notes": loose}, DAY, "32023L2225").main_deadline is None


@pytest.mark.parametrize(("n_past", "n_undated", "said", "inline"), [
    (257, 13, "257 de directive: 244 cu termenul trecut și 13 fără dată de transpunere în EUR-Lex",
     "257 de directive (244 cu termenul trecut și 13 fără dată de transpunere în EUR-Lex)"),
    (257, 1, "257 de directive: 256 cu termenul trecut și una fără dată de transpunere în EUR-Lex",
     "257 de directive (256 cu termenul trecut și una fără dată de transpunere în EUR-Lex)"),
    (21, 1, "21 de directive: 20 cu termenul trecut și una fără dată de transpunere în EUR-Lex",
     "21 de directive (20 cu termenul trecut și una fără dată de transpunere în EUR-Lex)"),
    (19, 0, "19 directive cu termenul trecut", "19 directive cu termenul trecut")])
def test_compared_directives_split(n_past, n_undated, said, inline):
    assert build.compared_directives(n_past, n_undated) == said
    assert build.compared_directives(n_past, n_undated, inline=True) == inline


def test_undated_directive_in_the_register_open_data_and_state_comparison(raw, tmp_path):
    from pipeline.models import DirectiveReport
    d = make_directive(None, _undated_raw(raw), DAY, "32023L2225").model_copy(update={"celex": "32009L0147", "number": "2009/147"})
    case = Case(number="INFR(2026)0001", country="RO", title="t", active=True, kind=CaseKind.bad_application, kind_ro="x",
                decisions=[Decision(date=date(2026, 7, 1), stage=Stage.formal_notice, label_ro="x")])
    undated = DirectiveReport(directive=d, retrieved=DAY, statuses=all_statuses(d, [], [case], DAY))
    dated = _home_report(raw, {s.country: s for s in all_statuses(make_directive(ENTRY, raw, DAY), [], [], DAY)})
    ctx = build.home_context([dated, undated], {})
    assert ctx["n_past"] == 2 and ctx["n_undated"] == 1 and ctx["compared"] == "2 directive: una cu termenul trecut și una fără dată de transpunere în EUR-Lex"
    assert ctx["states"][0]["open"] == 1  # procedura deschisă a României pe directiva fără dată se numără
    html = build.render_home(build._env(), [dated, undated], {})
    assert "Comparația include 2 directive: una cu termenul trecut și una fără dată de transpunere în EUR-Lex." in html
    assert "pe stat, din 2 directive (una cu termenul trecut și una fără dată de transpunere în EUR-Lex)." in html
    overview = build.overview_context([dated, undated], {}, content.load_glossary(CONTENT / "glossary.yaml"))
    sheet = build.infographic_sheets([dated, undated], overview, build.timing_context([dated, undated], DAY),
                                     build.procedures_context([dated, undated], DAY), {"sheets": []})[0]
    fisa = build._env().get_template("infografic-fisa.html").render(root="../../", s=sheet, retrieved=DAY)
    assert "la 1 din 2 directive (una cu termenul trecut și una fără dată de transpunere în EUR-Lex). <a" in fisa
    build.write_register_data([dated, undated], tmp_path)
    rows = [r for r in (tmp_path / "toate.csv").read_text().splitlines() if r.startswith("32009L0147,")]
    assert len(rows) == 27 and all(r.split(",")[3] == "" for r in rows)
    build.write_open_data(undated, tmp_path)
    ro = next(r for r in (tmp_path / "32009L0147.csv").read_text().splitlines() if ",RO," in r)
    assert ",punere_in_intarziere," in ro and ",formal_notice," not in ro  # codul publicat (open_data.CODE_RO)
    assert json.loads((tmp_path / "32009L0147.json").read_text())["directiva"]["termen_principal"] is None
    register = build._env().get_template("registru.html").render(
        root="../", rows=build.register_rows([dated, undated], {}), retrieved=DAY, scanned=DAY, window=build.window(DAY),
        n_past=1, years=[2025], n_undated=1, areas=[], ro_stages=[], ro_open=1, sources=[])
    assert '<option value="none">Fără dată de transpunere în EUR-Lex</option>' in register
    assert 'data-year=""' in register and "None" not in register.split('<ul class="ledger register"')[1].split("</ul>")[0]
    # Vederea implicită: procedurile deschise ale României; rândul spune câte alte state sunt în același stadiu.
    assert '<option value="open" selected>' in register and '<option value="toate">Orice stadiu</option>' in register
    row = register.split('data-q=', 1)[1].split("</li>", 1)[0]
    assert "în acest stadiu</small>" in row and "/27" in row


def test_a_cellar_deadline_needs_the_cited_article_and_the_whole_directive(raw, tmp_path, monkeypatch):
    import gzip
    from pipeline import run, texts
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    # Un termen pentru o parte a directivei: fraza numește un articol, nu "prezentei directive".
    partial = FLAT_TEXT.replace("pentru a se conforma prezentei directive, până la 18 iulie 2004",
                                "pentru a se conforma articolului 5, până la 18 iulie 2004")
    (tmp_path / "32023L2225.ron.xhtml.gz").write_bytes(gzip.compress(partial.encode()))
    notes = _deadline_notes("32023L2225", ("2004-07-18", LATEST + "14.1"))
    assert make_directive(None, {**_undated_raw(raw), "cellar_deadline_notes": notes}, DAY, "32023L2225").main_deadline is None
    assert texts.TRANSPOSITION_SENTENCE.search("actele cu putere de lege și actele administrative necesare pentru a se conforma prezentei directive")
    # quote(follow=False) nu citește niciodată articolele la care trimite mai departe un alineat citat.
    import xml.etree.ElementTree as ET
    root = ET.fromstring('<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                         '<div id="art_13"><p id="013.001">(1) Se aplică articolul 14.</p></div>'
                         '<div id="art_14"><p id="014.001">(1) Statele membre adoptă până la 18 iulie 2004.</p></div></body></html>')
    assert texts.quote(root, "13.1", date(2004, 7, 18)) is not None
    assert texts.quote(root, "13.1", date(2004, 7, 18), follow=False) is None
    # Forma de genitiv numește și ea o parte a directivei (recenzia din runda 3).
    assert not texts.TRANSPOSITION_SENTENCE.search("actele cu putere de lege și actele administrative necesare pentru a se conforma "
                                                   "articolelor 3 și 4 ale prezentei directive până la 18 iulie 2004")
    assert not texts.TRANSPOSITION_SENTENCE.search("actele cu putere de lege și actele administrative necesare pentru a se conforma "
                                                   "articolului 5 al prezentei directive până la 18 iulie 2004")
    # În modul strict, un alineat citat care lipsește nu e înlocuit cu articolul lui: art. 14 alin. (2) scrie data, art. 14 alin. (1) este citat.
    root = ET.fromstring('<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                         '<div id="art_14"><p id="014.002">(2) Statele membre adoptă până la 18 iulie 2004.</p></div></body></html>')
    assert texts.quote(root, "14.1", date(2004, 7, 18)) is not None
    assert texts.quote(root, "14.1", date(2004, 7, 18), follow=False) is None


def test_a_transposition_entry_with_no_calendar_date_is_quoted_on_the_page(raw, tmp_path, monkeypatch):
    # 2019/997: singura intrare de transpunere din Cellar este data fictivă 1001-01-01, cu trimitere la art. 19 alin. (1), care
    # stabilește termenul la 24 de luni după un act ulterior (recenzia din runda 3, ambii recenzenți, 2026-11-21).
    import gzip
    from pipeline import run
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    text = ('<html xmlns="http://www.w3.org/1999/xhtml"><body><div id="art_19"><p id="019.001">(1) Statele membre adoptă '
            'și publică în termen de 24 de luni de la adoptarea specificațiilor tehnice suplimentare menționate la '
            'articolul 9, actele cu putere de lege și actele administrative necesare pentru a se conforma prezentei '
            'directive.</p><p id="019.002">(2) Altceva.</p></div></body></html>')
    (tmp_path / "32023L2225.ron.xhtml.gz").write_bytes(gzip.compress(text.encode()))
    undated = {**_undated_raw(raw), "cellar_date_notes": _deadline_notes(
        "32023L2225", ("1001-01-01", "{V|x} {ART|http://publications.europa.eu/resource/authority/fd_361/ART} 19.1"))}
    d = make_directive(None, undated, DAY, "32023L2225")
    assert d.main_deadline is None and d.transposition_dates == []
    assert d.undated_reference.article == "19.1"
    assert d.undated_reference.quote.startswith("(1) Statele membre adoptă și publică în termen de 24 de luni")
    assert "Altceva" not in d.undated_reference.quote
    from pipeline.models import DirectiveReport
    report = DirectiveReport(directive=d, retrieved=DAY, statuses=all_statuses(d, [], [], DAY))
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    html = build._env().get_template("directive.html").render(root="../../", **build._context(report, glossary, {}))
    assert "nicio dată calendaristică de transpunere" in html and "trimite la art. 19 alin. (1), care spune: „(1) Statele" in html
    assert "nicio dată de transpunere" not in html
    # Fără data fictivă, pagina păstrează fraza simplă.
    plain = make_directive(None, _undated_raw(raw), DAY, "32023L2225")
    assert plain.undated_reference is None


def test_measures_after_directive_count_by_publication_date_not_notification(raw):
    # 2022/362: România a notificat OG 43/1997 în 2024. Datele notificării nu spun nimic despre când a fost adoptat
    # un act, deci se numără după data publicării în jurnalul oficial național; un act fără ea sau
    # cu o dată de după azi nu se numără.
    from pipeline.status import country_status
    d = make_directive(ENTRY, raw, DAY)
    signed = d.signed or d.in_force

    def act(n, published):
        return Measure(country="RO", celex=f"72023L2225ROU_{n}", title=f"act {n}",
                       notified=signed.replace(year=signed.year + 1), journal_date=published)

    ms = [act(1, date(1998, 6, 29)), act(2, signed), act(3, signed.replace(year=signed.year + 1)), act(4, None),
          act(5, date(2049, 5, 23))]
    s = country_status(d, "RO", ms, [], DAY)
    assert (len(s.measures), s.measures_after_directive, s.measures_undated) == (5, 2, 1)
    # Niciun termen principal: nicio comparație, dar actele fără dată se numără totuși.
    s = country_status(d.model_copy(update={"main_deadline": None}), "RO", ms, [], DAY)
    assert (s.measures_after_directive, s.measures_undated) == (None, 1)


def test_timing_infographic_ignores_acts_with_no_publication_date(raw, statuses):
    # 2023/1791: o OUG din 2021 fără dată în jurnalul oficial, notificată în 2026, nu trebuie să plaseze pătratul.
    report, _ = _sanctions_report(raw, statuses)
    d = report.directive
    anchor = d.signed or d.in_force
    undated = Measure(country="RO", celex="72023L2225ROU_1", title="OUG", notified=d.main_deadline + timedelta(days=30))
    assert anchor < undated.notified < DAY  # ar fi fost numărat după vechea variantă de rezervă
    old = Measure(country="RO", celex="72023L2225ROU_2", title="lege veche", notified=anchor, journal_date=date(2004, 1, 1))
    future = Measure(country="RO", celex="72023L2225ROU_3", title="dată greșită", notified=anchor, journal_date=date(2049, 1, 1))
    ro = next(s for s in report.statuses if s.country == "RO").model_copy(update={"measures": [undated, old, future]})
    report = report.model_copy(update={"statuses": [ro if s.country == "RO" else s for s in report.statuses]})
    timing = build.timing_context([report], DAY)
    assert [len(b["rows"]) for b in timing["buckets"] if b["key"] == "none"] == [1]


# --- Toate procedurile împotriva României (proceduri/) --------------------------------------------

def _treaty_case(lang: str) -> dict:
    """O procedură închisă, încadrată la un articol din tratat: numerotată 2015, prima decizie în 2016."""
    return {
        "infringementNumber": "INFR(2015)2001", "memberState": "România" if lang == "RO" else "Romania",
        "leadDg": "Concurență" if lang == "RO" else "Competition",
        "caseType": "Aplicarea greșită a regulamentelor, tratatelor și deciziilor" if lang == "RO" else "Bad application of regulations, Treaties and decisions",
        "title": "Failure to comply with Article 49 TFEU", "activeInfringementCase": "Nu" if lang == "RO" else "No",
        "nonCommunicationCase": "Nu" if lang == "RO" else "No", "policyAreas": None,
        "decisions": [
            {"decisionDate": "10/03/2016", "decisionType": "Punere în întârziere, art. 258 TFUE" if lang == "RO" else "Letter of formal notice Art. 258 TFEU",
             "pressRelease": None, "pressReleaseURL": None, "memo": None, "memoURL": None, "normalCuriaReference": None, "normalCuriaReferenceURL": None},
            {"decisionDate": "02/05/2018", "decisionType": "Clasarea cauzei" if lang == "RO" else "Closing",
             "pressRelease": None, "pressReleaseURL": None, "memo": None, "memoURL": None, "normalCuriaReference": None, "normalCuriaReferenceURL": None},
        ],
    }


def _state_bulk(raw: dict) -> dict:
    def only_ro(resp: dict, name: str, lang: str) -> dict:
        records = [r for r in resp["records"] if r["memberState"] == name] + [_treaty_case(lang)]
        return {**resp, "records": records, "totalRows": len(records)}
    counts = {c: 50 for c in build.PROTOCOL_ORDER} | {"RO": 1, "BG": 1, "DK": 90}
    return {"themis_state": {"code": "RO", "themis_ro": only_ro(raw["themis_ro"], "România", "RO"),
                             "themis_en": only_ro(raw["themis_en"], "Romania", "EN"), "open_by_state": counts}}


def test_case_titles_in_romanian(raw, statuses, tmp_path, capsys):
    """content/titluri_proceduri.yaml: cel puțin doi recenzenți, citat numai la formularea după comunicat; titlul apare
    numai la o procedură fără pagină și numai cât timp registrul îi păstrează titlul tradus."""
    from pipeline import run
    from pipeline.models import DirectiveReport
    titles = content.load_case_titles(CONTENT / "titluri_proceduri.yaml")
    assert "INFR(2026)2286" in titles and all(len(t.text) <= 100 for t in titles.values())
    for t in titles.values():
        assert ("/presscorner/detail/ro/" in str(t.sources[0].url)) == (t.basis == "comunicat")
    entry = {"case": "INFR(2015)2001", "title": "Nerespectarea articolului 49 din TFUE", "basis": "traducere",
             "original": "Failure to comply with Article 49 TFEU", "checked": date(2026, 12, 16), "reviewers": ["Ana", "Bogdan"],
             "sources": [{"label": "registrul", "url": "https://x/ro"}]}
    f = tmp_path / "t.yaml"
    for bad, why in (({"reviewers": ["Ana", "ana"]}, "doi recenzenți"), ({"basis": "comunicat"}, "citatul din el"), ({"quote": "x"}, "citat"), ({"title": "  "}, "gol"),
                     ({"basis": "comunicat", "quote": "  "}, "citatul din el"), ({"basis": "comunicat", "quote": "x"}, "în română"),
                     ({"basis": "comunicat", "quote": "x", "sources": []}, "în română"),
                     ({"basis": "comunicat", "quote": "x", "sources": [{"label": "x", "url": "https://example.org/commission/presscorner/detail/ro/inf_26_2491"}]}, "în română")):
        f.write_text(yaml.safe_dump([entry | bad]))
        with pytest.raises(ValueError, match=why):
            content.load_case_titles(f)
    f.write_text(yaml.safe_dump([entry, entry]))
    with pytest.raises(ValueError, match="de două ori"):
        content.load_case_titles(f)

    report = DirectiveReport(directive=make_directive(ENTRY, raw, DAY), retrieved=DAY, statuses=list(statuses.values()))
    f.write_text(yaml.safe_dump([entry, entry | {"case": "INFR(2026)0131"}, entry | {"case": "INFR(1999)0001"}]))
    ours = content.load_case_titles(f)
    ccd2_title = next(x.case.title for x in run.state_record(_state_bulk(raw), DAY, [report], []).cases if x.pages)
    ours["INFR(2026)0131"].original = ccd2_title
    ccd2, treaty = run.state_record(_state_bulk(raw), DAY, [report], [], ours).cases
    old = treaty.model_dump(mode="json", exclude={"title_ro"})  # o stare de dinaintea titlurilor
    assert type(treaty).model_validate(old).title_ro is None
    assert ccd2.title_ro is None and treaty.title_ro.text == entry["title"]  # una cu pagină își păstrează numele actului
    report_out = capsys.readouterr().out
    assert "INFR(1999)0001: titlu în content/titluri_proceduri.yaml; procedura lipsește din registru" in report_out
    assert "INFR(2026)0131: titlu în content/titluri_proceduri.yaml; procedura are acum o pagină" in report_out
    html = build._env().get_template("proceduri.html").render(
        root="../", **build.state_context(run.state_record(_state_bulk(raw), DAY, [report], [], ours)))
    assert "<strong>Nerespectarea articolului 49 din TFUE</strong>" in html
    assert ('În registru: <span lang="">Failure to comply with Article 49 TFEU</span> <span class="muted">(titlul în română: '
            'traducerea noastră)</span>') in html
    assert "nerespectarea articolului 49" in html  # și în căutare
    # Metodologia numără titlurile arătate și tace fără ele.
    for rec, n in ((run.state_record(_state_bulk(raw), DAY, [report], [], ours), 1), (None, 0)):
        page = build._env().get_template("metodologie.html").render(
            root="../", state_page=True, **build.methodology_context([report], content.load_glossary(CONTENT / "glossary.yaml"), DAY, [], None, rec))
        assert ("1 procedură are și un titlu în română" in page, "sunt scrise tot cu AI" in page) == (bool(n), bool(n))
    ours["INFR(2015)2001"].text = "Titlu <b>&"
    html = build._env().get_template("proceduri.html").render(
        root="../", **build.state_context(run.state_record(_state_bulk(raw), DAY, [report], [], ours)))
    assert "<strong>Titlu &lt;b&gt;&amp;</strong>" in html
    ours["INFR(2015)2001"].original += " "  # comparația este exactă: și un spațiu în plus înseamnă alt titlu
    assert run.state_record(_state_bulk(raw), DAY, [report], [], ours).cases[1].title_ro is None
    assert "INFR(2015)2001: registrul are alt titlu" in capsys.readouterr().out


def test_every_case_against_romania_is_listed_newest_first_and_linked_by_number(raw, statuses, tmp_path):
    from pipeline import run
    from pipeline.models import DirectiveReport
    report = DirectiveReport(directive=make_directive(ENTRY, raw, DAY), retrieved=DAY, statuses=list(statuses.values()))
    record = run.state_record(_state_bulk(raw), DAY, [report], [])
    assert [x.case.number for x in record.cases] == ["INFR(2026)0131", "INFR(2015)2001"]
    ccd2, treaty = record.cases
    # Datată după prima decizie, nu după anul din număr.
    assert (ccd2.opened, treaty.opened) == (date(2026, 1, 29), date(2016, 3, 10))
    assert [p.path for p in ccd2.pages] == ["directiva/32023L2225/"] and treaty.pages == []
    assert treaty.case.stage == Stage.case_closed and treaty.case.lead_dg_ro == "Concurență"
    assert str(treaty.sources[0].url).endswith("refId=INFR(2015)2001")

    ctx = build.state_context(record)
    assert ctx["compare"]["more"] == 25 and ctx["compare"]["fewer"] == 0 and ctx["compare"]["same"] == ["Bulgaria"]
    assert [b["year"] for b in ctx["bars"]] == [2026, 2016]
    html = build._env().get_template("proceduri.html").render(root="../", **ctx)
    # Cifrele stau o singură dată, în rândul de totaluri; introducerea spune ce intră în listă și perioada (D-031).
    assert "<dt>2</dt><dd>proceduri în registru</dd>" in html and "<dt>1</dt><dd>deschisă</dd>" in html and "<dt>1</dt><dd>închisă</dd>" in html
    lead = html.split('<p class="lead">')[1].split("</p>")[0]
    assert "INFR" not in lead and " 2 " not in lead and f"de la {build.date_ro(ctx['newest'])} la {build.date_ro(ctx['first'])}" in lead
    assert '<span lang="">Failure to comply with Article 49 TFEU</span> <span class="muted">(titlul din registru, netradus)</span>' in html
    assert 'href="../directiva/32023L2225/"' in html and "iar Bulgaria are tot 1" in html
    assert html.index("INFR(2026)0131") < html.index("INFR(2015)2001")
    # Structura de care depind scriptul, ancorele citate din alte pagini (presa/ trimite la #h-state) și sursa fiecărui rând.
    for anchor in ("an-2026", "an-2016", "h-ani", "h-state"):
        assert f'id="{anchor}"' in html
    assert '<details open>\n      <summary id="h-state">' in html  # legătura „Cifrele fiecărui stat” ajunge la tabel deschis
    assert html.count("data-year-link=") == 2 and 'href="../proceduri/#an-2016"' in html and '<section class="case-year" data-year="2016"' in html
    assert f'<a class="ext-nw" href="{escape(str(treaty.sources[0].url))}">Fișa cauzei INFR(2015)2001 în registrul <span class="nw">Comisiei</span></a>' in html
    assert '<a class="case-action" href="../directiva/32023L2225/"><span>Deschide directiva <span>(UE) 2023/2225</span></span></a>' in html
    # căutarea găsește procedura și după numărul vechi, și după forma oficială
    from pipeline.models import PageLink
    old = record.model_copy(deep=True)
    x = next(x for x in old.cases if x.pages)
    x.pages = [PageLink(path="directiva/31992L0043/", number="1992/43", official="92/43/CEE", name="Habitatele")]
    linked = next(r for r in build.state_rows(old) if r["pages"])
    assert "1992/43" in linked["search"] and "92/43/cee" in linked["search"]
    assert "Numărul fiecărei proceduri duce" not in html  # instrucțiunea rândului vechi
    single = build._env().get_template("proceduri.html").render(root="../", **{**ctx, "total": 1, "n_open": 1})
    for n, said in ((1, "procedură în registru"), (1, "deschisă"), (0, "închise")):
        assert f"<dt>{n}</dt><dd>{said}</dd>" in single
    build.write_state_data(record, tmp_path)
    rows = list(csv.reader((tmp_path / "proceduri-romania.csv").open()))
    assert rows[0][:3] == ["numar", "prima_decizie", "tip"] and [r[0] for r in rows[1:]] == ["INFR(2026)0131", "INFR(2015)2001"]
    assert rows[2][1] == "2016-03-10" and rows[2][4] == "nu" and rows[2][11] == ""


def _mark_case(stage_types, *, active=True, kind=None):
    """O procedură de probă cu deciziile date ca (stadiu, eticheta englezească)."""
    from pipeline.models import Case, CaseKind, Decision
    decs = [Decision(date=date(2025, 1, 1 + i), stage=st, label_ro=st.value, type_en=en)
            for i, (st, en) in enumerate(stage_types)]
    return Case(number="INFR(2025)0001", country="RO", title="t", kind=kind or CaseKind.non_communication, kind_ro="k",
                active=active, decisions=decs)


def test_art_260_3_mark_follows_the_label_of_the_stage_decision():
    """D-023: marcajul urmează eticheta registrului din decizia care dă stadiul curent, nu tipul procedurii; o
    procedură care a avut vreodată o decizie de sesizare nu mai este „înainte de sesizare”."""
    from pipeline.models import CaseKind
    FN, RO_, REF = Stage.formal_notice, Stage.reasoned_opinion, Stage.referred
    marked = _mark_case([(FN, "Formal notice Art. 258-260(3) TFEU"), (RO_, "Reasoned opinion Art. 258-260(3) TFEU")])
    assert build.marked_260_3(marked) and build.stage_decision_label(marked) == "Reasoned opinion Art. 258-260(3) TFEU"
    # INFR(2025)0360: punerea în întârziere marcată, avizul nu; contează avizul.
    plain = _mark_case([(FN, "Formal notice Art. 258-260(3) TFEU"), (RO_, "Reasoned opinion Art. 258 TFEU")])
    assert not build.marked_260_3(plain) and build.stage_decision_label(plain) == "Reasoned opinion Art. 258 TFEU"
    # Fișa cere eticheta exactă „Art. 258-260(3) TFEU”; altă formulare (INFR(2021)0333) nu intră.
    assert not build.marked_260_3(_mark_case([(FN, "Formal notice Art. 258-260(3) TFEU"), (RO_, "Additional reasoned opinion Article 258 + 260(3) TFEU")]))
    assert build.marked_260_3(_mark_case([(FN, "Formal notice Art. 258 - 260 (3) TFEU")]))
    # O amânare care readuce avizul nu este decizia de stadiu: eticheta e a avizului.
    deferred = _mark_case([(RO_, "Reasoned opinion Art. 258 TFEU"), (REF, "Referral to Court Art. 258-260(3) TFEU"),
                           (RO_, "Referral to Court Art. 258-260(3) TFEU Deferral")])
    assert build.stage_decision_label(deferred) == "Reasoned opinion Art. 258 TFEU" and not build.marked_260_3(deferred)
    # Sesizată, apoi readusă la aviz (retragere, amânare): nu mai este înainte de prima sesizare.
    back = _mark_case([(RO_, "Reasoned opinion Art. 258-260(3) TFEU"), (REF, "Referral to Court Art. 258-260(3) TFEU"),
                       (RO_, "Reasoned opinion Art. 258-260(3) TFEU")])
    assert back.stage == RO_ and not build.marked_260_3(back)
    assert not build.marked_260_3(_mark_case([(FN, "Formal notice Art. 258-260(3) TFEU")], active=False))
    assert not build.marked_260_3(_mark_case([(FN, "Formal notice Art. 258-260(3) TFEU")], kind=CaseKind.non_conformity))
    # Fără eticheta englezească: necunoscută, deci nemarcată.
    unknown = _mark_case([(FN, "")])
    assert not build.marked_260_3(unknown) and build.stage_decision_label(unknown) is None


def test_procedures_page_shows_the_art_260_3_filter_mark_and_csv(raw, statuses, tmp_path):
    from pipeline import run
    from pipeline.models import DirectiveReport
    report = DirectiveReport(directive=make_directive(ENTRY, raw, DAY), retrieved=DAY, statuses=list(statuses.values()))
    record = run.state_record(_state_bulk(raw), DAY, [report], [])
    ccd2 = record.cases[0].case
    ccd2.decisions[-1].type_en = f"{ccd2.decisions[-1].type_en or 'Formal notice'} Art. 258-260(3) TFEU"
    is_marked = build.marked_260_3(ccd2)
    assert is_marked, [(d.stage, d.type_en) for d in ccd2.decisions]
    ctx = build.state_context(record)
    html = build._env().get_template("proceduri.html").render(root="../", **ctx)
    assert 'name="art260_3" value="da"' in html and 'id="filtre-proceduri"' in html
    assert "poate cere o sumă forfetară sau o penalitate încă de la prima sesizare" in html
    assert html.count('data-art260="da"') == int(is_marked) == html.count('class="case-mark"')
    assert ctx["marked"]["n"] == int(is_marked)
    build.write_state_data(record, tmp_path)
    rows = list(csv.reader((tmp_path / "proceduri-romania.csv").open()))
    assert rows[0][-2:] == ["marcaj_art_260_3_inainte_de_sesizare", "eticheta_deciziei_de_stadiu_en"]
    assert rows[1][-2] == ("da" if is_marked else "nu")
    assert rows[2][-2] == "nu"


def test_press_page_restates_the_other_pages_figures_with_their_sources(raw, statuses):
    """presa/: propoziții de citat, făcute din contextele din care se generează prima pagină, proceduri/ și sancțiuni/,
    ca o cifră să nu poată diferi de pagina care o arată întreagă; fiecare cu sursele ei și un text de copiat."""
    import html as htmllib
    from types import SimpleNamespace
    from pipeline import run
    report, case = _sanctions_report(raw, statuses)
    sanc = build.sanctions_context([report], {}, _sanctions(case))
    record = run.state_record(_state_bulk(raw), DAY, [report], [])
    ctx = build.press_context([report], {}, sanc, record, {"total": 884, "open": 73, "ro_open": 14})
    assert [g for g, _ in ctx["groups"]] == ["Directive", "Toate procedurile împotriva României", "Sancțiuni", "Regulamente"]
    assert [f["id"] for f in ctx["facts"]] == [f"cifra-{i}" for i in range(1, len(ctx["facts"]) + 1)]
    for f in ctx["facts"]:
        assert f["sources"] and all((s["label"] if isinstance(s, dict) else s.label) for s in f["sources"])
        # Propoziția, nota de sub ea, sursa cu pagina care arată cifra și adresele oficiale, fără punctul de interogare Cellar.
        public = build._public(f["sources"])
        assert f["to_copy"] == "\n".join([f["text"], *([f["note"]] if f["note"] else []),
                                         f"Sursa: {f['cite']}, date preluate la 4 octombrie 2026 (Stadiu la zi, {build.page_address(f['page'][1])}).",
                                         *([build._links(public)] if public else [])])
        assert "sparql" not in f["to_copy"] and "/presa)" not in f["to_copy"]
        for s in public:
            assert f"{s['label'] if isinstance(s, dict) else s.label} ({s['url'] if isinstance(s, dict) else s.url})" in f["to_copy"]
    by_group = dict(ctx["groups"])
    env = build._env()
    env.globals["state_page"] = True

    # Propoziția primei pagini: aceleași numere; Acasă adaugă „astfel de directive” după „mai multe”. O singură directivă: la singular.
    home = build.home_context([report], {})
    scope, ro_line, stages, majority = (f["text"] for f in by_group["Directive"])
    home_html = htmllib.unescape(build.render_home(env, [report], {}))
    assert scope == ("Site-ul urmărește 1 directivă a Uniunii Europene: toate cele cu termen de transpunere între 1 ianuarie 2024 și "
                     "31 decembrie 2031, plus orice altă directivă pentru care Comisia Europeană are încă o procedură deschisă împotriva "
                     "cel puțin unui stat.")
    assert ro_line.startswith(f"România are cel puțin o procedură deschisă a Comisiei Europene la {home['ro_state']['open']} din "
                              "singura directivă urmărită cu termenul trecut; ")
    assert by_group["Directive"][1]["note"].startswith("Cifrele numără directive, nu proceduri")
    assert ro_line.split("; ", 1)[1].replace(" mai multe,", " mai multe astfel de directive,", 1) in home_html
    # Stadiu cu stadiu, sub denumirile oficiale, cum le numără banda primei pagini; fără "în viitor", fără "transpus".
    assert stages == "La singura directivă urmărită, stadiul României este: „Sesizarea Curții de Justiție” la 1."
    cmp = home["compare_counts"]
    # Propoziția de citat e scurtă, cu ce se compară și după ce; regula întreagă e în nota de sub ea și se copiază cu ea.
    assert majority == (f"După stadiul procedurilor Comisiei Europene, față de cele mai multe state România este „înainte” la {cmp['ahead']} "
                        f"din singura directivă urmărită, „la fel” la {cmp['same']} și „în urmă” la {cmp['behind']}.")
    rule = by_group["Directive"][3]["note"]
    # Se compară cu nivelul cel mai des întâlnit, care poate fi al unui grup sub jumătate din state: nu „majoritatea”.
    assert "majorit" not in majority + rule and rule in by_group["Directive"][3]["to_copy"]
    assert "pe scara: nicio procedură deschisă, punere în întârziere, aviz motivat, sesizarea Curții, procedură de sancționare." in rule
    assert "sunt la egalitate pe primul loc și România este pe unul dintre ele sau între ele, rezultatul este „la fel”." in rule
    assert "„la fel”, " not in rule  # aici nimic nu are termenul mai târziu: niciun număr al celor cu termen neîmplinit
    # Cele trei numere sunt și într-o propoziție de pe pagina Metodologie, unde duce legătura "Pe site" a acestui fapt.
    assert by_group["Directive"][3]["page"][1] == "metodologie/#comparatie"

    # proceduri/ și sancțiuni/: cifrele și propozițiile paginilor înseși.
    listed, open_now, at_stage, this_year, referred = (f["text"] for f in by_group["Toate procedurile împotriva României"])
    state_html = htmllib.unescape(env.get_template("proceduri.html").render(root="../", **build.state_context(record)))
    # Totalurile sunt în rândul de cifre al paginii Proceduri, perioada în introducerea ei (D-031).
    assert listed.startswith("Registrul Comisiei Europene listează 2 proceduri") and "<dt>2</dt><dd>proceduri în registru</dd>" in state_html
    latest = max(r["last"] for r in build.state_context(record)["rows"])
    assert open_now == (f"După registrul Comisiei Europene, consultat la 4 octombrie 2026 (ultima decizie privind România: {build.date_ro(latest)}), "
                        "Comisia are 1 procedură deschisă împotriva României, de orice tip; "
                        "25 de state au mai multe, 0 state mai puține, iar Bulgaria are tot 1.")
    assert "nu se adună" in by_group["Toate procedurile împotriva României"][1]["note"]
    # La sesizare: o singură procedură, la singular, cu sau fără numărul cauzei.
    referred_ctx = build.state_context(record)
    for court, said in (("C-1/26", "registrul dă numărul"), ("", "registrul nu dă numărul")):
        one_row = [{**referred_ctx["rows"][0], "active": True, "stage": Stage.referred, "court": court}]
        rows_ctx = {**referred_ctx, "rows": one_row}
        import unittest.mock as _m
        with _m.patch.object(build, "state_context", return_value=rows_ctx):
            note = dict(build.press_context([report], {}, sanc, record)["groups"])["Toate procedurile împotriva României"][2]["note"]
        assert note.endswith(f"{said} cauzei de la Curte pentru singura procedură aflată în acest stadiu.")
    # Celelalte 26 de numere sunt ale fiecărui stat: registrul însuși stă lângă lista României.
    assert len(by_group["Toate procedurile împotriva României"][1]["sources"]) == len(record.sources) + 1
    assert at_stage == "Procedura deschisă împotriva României este la „Aviz motivat”."
    assert this_year.startswith("De la începutul anului 2026 până la 4 octombrie 2026, Comisia a inițiat 1 procedură împotriva României")
    assert "inițiate împotriva României" in listed
    assert "în 0 proceduri împotriva României; pentru 0 dintre ele" in referred and ctx["court_note"] is None
    ruling, sums = (f["text"] for f in by_group["Sancțiuni"])
    sanc_html = htmllib.unescape(env.get_template("sanctiuni.html").render(root="../", **sanc))
    assert ruling in sanc_html and [f["from_court"] for f in ctx["facts"]].count(True) == 2 and ctx["has_court"]
    # Niciun stat la stadiul de sancționare în datele de test: pagina Sancțiuni o spune, iar pagina Pentru presă nu are o asemenea propoziție.
    assert sanc["n_with"] == 0 and sanc["states_line"] == build.sanction_states_sentence(0, 0) and sanc["states_line"] in sanc_html
    assert sums == ("Sume forfetare stabilite de Curtea de Justiție a UE pentru România, la directivele urmărite: 3 milioane de euro "
                    "(hotărârea din 1 septembrie 2026, cauza C-1/26). Fiecare sumă este cea din dispozitivul hotărârii.")
    assert by_group["Regulamente"][0]["text"] == ("Site-ul urmărește separat 884 de regulamente ale Uniunii Europene; 73 au proceduri "
                                                  "deschise ale Comisiei. Pentru 14 dintre aceste regulamente există cel puțin o "
                                                  "procedură deschisă împotriva României.")

    page = env.get_template("presa.html").render(root="../", **ctx)
    # „Ultimul pachet” are și el o propoziție și o sursă, înaintea cifrelor.
    pk = ctx["package"]
    assert pk["text"].endswith("Comisia Europeană a luat 1 decizie privind România în procedurile de constatare a neîndeplinirii obligațiilor: 1 aviz motivat.")
    assert page.count('<p class="fact"') - 1 == len(ctx["facts"]) == page.count('class="src-line">Sur') - 2  # plus rezumatul și pachetul
    assert page.count(' data-text="') == len(ctx["facts"]) + 2 == page.count(" hidden>") - 1  # rezumatul, pachetul; și propoziția despre buton
    for f in ctx["facts"]:  # fiecare buton e descris de propoziția lui și poartă textul de copiat neatins
        assert f'id="{f["id"]}"' in page and f'aria-describedby="{f["id"]}"' in page
        assert f'data-text="{escape(f["to_copy"])}"' in page
    assert 'aria-describedby="rezumat-titlu"' in page and '<nav aria-label="Cuprins">' in page
    assert "<built-in" not in page and "transpus" not in page and "amendă" not in page and "în viitor" not in page
    assert '<a href="../presa/" aria-current="page">Pentru presă</a>' in page
    assert [f["text"] for f in ctx["brief"]] == [scope, ro_line, open_now, at_stage, sums]
    assert ctx["summary_text"].split("\n")[0] == "România și legile Uniunii Europene, la 4 octombrie 2026"
    assert ctx["summary_text"].count("\n• ") == 5
    *lines, links = ctx["summary_text"].split("\n")
    assert lines[-1] == ("Surse: registrul Comisiei Europene, EUR-Lex și hotărârile Curții de Justiție a UE. "
                         "Date preluate la 4 octombrie 2026 (Stadiu la zi, stadiulazi.ro/presa). Stadiul procedurilor, nu un verdict juridic.")
    assert links == build._links(build._public(ctx["brief_sources"])) and links.startswith("Legătur") and "sparql" not in ctx["summary_text"]
    assert page.count('class="fact-note"') == sum(bool(f["note"]) for f in ctx["facts"]) and 'href="mailto:contact@stadiulazi.ro"' in page

    # O propoziție fără nimic care s-o susțină oprește construirea.
    with pytest.raises(ValueError, match="nicio sursă pentru"):
        build.check_facts([{**ctx["facts"][0], "sources": []}])
    with pytest.raises(ValueError, match="fără denumire, legătură sau dată"):
        build.check_facts([{**ctx["facts"][0], "sources": [{"label": "x", "url": "https://x", "retrieved": None}]}])
    # Rândul copiat numește zilele în care i-au fost preluate sursele, fiecare o dată, nu ziua rulării.
    assert build.retrieved_days([{"retrieved": date(2026, 10, 4)}, Source(label="x", url="https://x", retrieved=date(2026, 9, 2)),
                                 {"retrieved": date(2026, 10, 4)}]) == "2 septembrie 2026 și 4 octombrie 2026"
    # Textul cu caractere de markup ajunge în atribut escapat și se întoarce întreg.
    odd = {**ctx, "groups": [("Directive", [{**ctx["facts"][0], "to_copy": 'a "b" <c> & d\ne'}])]}
    assert 'data-text="a &#34;b&#34; &lt;c&gt; &amp; d\ne"' in env.get_template("presa.html").render(root="../", **odd)

    # O penalitate care curge: spusă cu registrul care arată procedura încă deschisă; statele cu o procedură de sancționare:
    # România cu celelalte. O sesizare fără număr de la Curte: pagina spune cum să se scrie despre ea.
    penalty = {"rate": SimpleNamespace(amount_eur=600), "unit_short_ro": "depozit", "per_ro": "pe depozit de deșeuri și pe zi de întârziere", "from": date(2026, 9, 1), "days": 33}
    running = {**sanc, "penalties": [penalty], "n_with": 15, "states_line": build.sanction_states_sentence(15, 1)}
    bare_referral = Decision(date=date(2026, 9, 20), stage=Stage.referred, label_ro="Sesizarea Curții, art. 258 TFUE")
    first = record.cases[0]
    referred_record = record.model_copy(update={"cases": [
        first.model_copy(update={"case": first.case.model_copy(update={"decisions": [*first.case.decisions, bare_referral]})}),
        *record.cases[1:]]})
    more = build.press_context([report], {}, running, referred_record)
    _, sums, strip = (f for f in dict(more["groups"])["Sancțiuni"])
    assert ("Penalitate care curge: 600 de euro pe depozit de deșeuri și pe zi de întârziere, din 1 septembrie 2026; procedura Comisiei figurează încă "
            "deschisă în registru. Fiecare sumă") in sums["text"]
    assert sums["cite"].endswith("și registrul Comisiei Europene") and len(sums["sources"]) == len(sanc["sheets"]) + 1
    # Propoziția paginii Sancțiuni, din funcția care o scrie acolo; numai registrul o susține.
    kind = "procedură de sancționare deschisă (art. 260 alin. (2) TFUE) la directivele urmărite"
    assert strip["text"] == f"România și încă 14 state au cel puțin câte o {kind}. Pentru România, registrul arată o procedură."
    assert strip["text"] in htmllib.unescape(env.get_template("sanctiuni.html").render(root="../", **running))
    assert not strip["from_court"] and strip["cite"] == "registrul Comisiei Europene" and strip["page"][1] == "sanctiuni/#h-eu"
    assert build.sanction_states_sentence(22, 3) == f"România și încă 21 de state au cel puțin câte o {kind}. Pentru România, registrul arată 3 proceduri."
    assert build.sanction_states_sentence(2, 1) == f"România și încă un stat au cel puțin câte o {kind}. Pentru România, registrul arată o procedură."
    assert build.sanction_states_sentence(1, 1) == f"Numai România are cel puțin o {kind}. Pentru România, registrul arată o procedură."
    assert build.sanction_states_sentence(3, 0) == f"3 state au cel puțin câte o {kind}; România nu are niciuna."
    assert build.sanction_states_sentence(1, 0) == f"Un singur stat are cel puțin o {kind}; România nu are niciuna."
    assert build.sanction_states_sentence(0, 0) == f"Niciunul dintre cele 27 de state nu are o {kind}."
    assert more["court_note"] == ("registrul dă numărul cauzei de la Curte pentru 0 din singura procedură împotriva României în care "
                                  "Comisia a decis sesizarea")
    assert "nu „cauza a ajuns la Curte”: registrul dă numărul" in env.get_template("presa.html").render(root="../", **more)

    # Fără înregistrarea statului, sume sau regulamente: numai directivele. Înainte de termen: următorul termen
    # principal, cu fiecare directivă cu termen în acea zi numită; chiar în ziua aceea este "astăzi" și încă nu a trecut.
    twin = report.directive.model_copy(update={"celex": "32024L9999", "number": "2024/9999", "short_name_ro": "A doua directivă",
                                               "title_ro": "Directiva (UE) 2024/9999 a Parlamentului European și a Consiliului"})
    for day, when in [(date(2025, 11, 1), "20 noiembrie 2025"), (date(2025, 11, 20), "astăzi, 20 noiembrie 2025")]:
        early = [report.model_copy(update={"retrieved": day}), report.model_copy(update={"retrieved": day, "directive": twin})]
        alone = build.press_context(early, {}, {"sheets": [], "penalties": []})
        assert [g for g, _ in alone["groups"]] == ["Directive", "Termene"] and alone["court_note"] is None and not alone["has_court"]
        assert dict(alone["groups"])["Termene"][0]["text"] == (
            f"Următorul termen principal de transpunere dintre directivele urmărite este {when}: Directiva (UE) 2023/2225 "
            "(Creditele de consum); Directiva (UE) 2024/9999 (A doua directivă). 2 directive urmărite au termenul principal neîmplinit.")
    bare = env.get_template("presa.html").render(root="../", **alone)
    assert "proceduri-romania.csv" not in bare and "Sesizarea Curții.</strong>" not in bare and "Curtea de Justiție a UE</span>" not in bare

    # Curtea e numită ca sursă numai unde o hotărâre susține o propoziție. O procedură de sancționare în registru
    # și nicio hotărâre: nici ștampila paginii, nici rezumatul nu numesc Curtea.
    register_only = build.press_context([report], {}, {"sheets": [], "penalties": [], "n_with": 3,
                                                       "states_line": build.sanction_states_sentence(3, 0)})
    assert [f["text"] for f in dict(register_only["groups"])["Sancțiuni"]] == [build.sanction_states_sentence(3, 0)]
    assert not register_only["has_court"] and register_only["summary_text"].count("\n• ") == 3
    assert "Surse: registrul Comisiei Europene și EUR-Lex. Date preluate" in register_only["summary_text"]
    assert "Curtea de Justiție a UE</span>" not in env.get_template("presa.html").render(root="../", **register_only)
    # O hotărâre fără sumă de citat: propoziția ei e pe pagină, deci ștampila numește Curtea; rezumatul,
    # care nu are niciuna dintre propozițiile Curții, nu.
    no_sums = build.press_context([report], {}, {**sanc, "sheets": [{**sanc["sheets"][0], "lumps": []}]})
    assert [f["from_court"] for f in dict(no_sums["groups"])["Sancțiuni"]] == [True] and no_sums["has_court"]
    assert "Surse: registrul Comisiei Europene și EUR-Lex. Date preluate" in no_sums["summary_text"]
    assert "Curtea de Justiție a UE</span>" in env.get_template("presa.html").render(root="../", **no_sums)
    # Penalități și nicio sumă forfetară: fiecare penalitate în propoziția ei și niciun total.
    second = {"rate": SimpleNamespace(amount_eur=100), "unit_short_ro": "instalație", "per_ro": "pe instalație și pe zi", "from": date(2026, 9, 2)}
    pens = build.press_context([report], {}, {**sanc, "sheets": [{**sanc["sheets"][0], "lumps": []}], "penalties": [penalty, second]})
    assert dict(pens["groups"])["Sancțiuni"][1]["text"] == (
        "Penalitate care curge: 600 de euro pe depozit de deșeuri și pe zi de întârziere, din 1 septembrie 2026; procedura Comisiei figurează încă deschisă "
        "în registru. Penalitate care curge: 100 de euro pe instalație și pe zi, din 2 septembrie 2026; procedura Comisiei figurează "
        "încă deschisă în registru. Fiecare sumă este cea din dispozitivul hotărârii.")
    assert "hotărârile Curții de Justiție a UE. Date preluate" in pens["summary_text"]

    # Surse preluate în zile diferite: rândul copiat și rezumatul numesc fiecare zi, nu ziua rulării.
    later = build.press_context([report.model_copy(update={"retrieved": date(2026, 10, 6)})], {}, sanc, record)
    counted = dict(later["groups"])["Toate procedurile împotriva României"][1]
    assert ("\nSursa: registrul Comisiei Europene, date preluate la 4 octombrie 2026 și 6 octombrie 2026 "
            "(Stadiu la zi, stadiulazi.ro/proceduri).\nLegături: ") in counted["to_copy"]
    assert "Date preluate la 4 octombrie 2026 și 6 octombrie 2026 (Stadiu la zi, stadiulazi.ro/presa)." in later["summary_text"]

    # „La fel” înainte de termen spune puțin (niciun stat nu are încă o procedură): propoziția le numără pe acestea, una sau mai multe.
    calm = [s.model_copy(update={"stage": Stage.not_due, "cases": []}) for s in report.statuses]
    quiet = report.model_copy(update={"retrieved": date(2025, 11, 1), "statuses": calm})
    one_fact = dict(build.press_context([quiet], {}, {"sheets": [], "penalties": []})["groups"])["Directive"][3]
    one = one_fact["note"]
    assert "„la fel” la 1 și „în urmă” la 0." in one_fact["text"] and one.endswith("rezultatul este „la fel”. Directiva „la fel” are termenul principal neîmplinit.")
    two = dict(build.press_context([quiet, quiet.model_copy(update={"directive": twin})], {}, {"sheets": [], "penalties": []})["groups"])
    assert two["Directive"][3]["note"].endswith("Dintre directivele „la fel”, 2 au termenul principal neîmplinit.")
    # Propoziția despre sancționare numără procedurile României, harta numără directive: o procedură încadrată la două directive
    # urmărite este o singură procedură, pe directivele a două pătrate.
    at_fines = case.model_copy(update={"decisions": [*case.decisions, Decision(
        date=date(2026, 9, 20), stage=Stage.fines, label_ro="Punere în întârziere, art. 260 alin. (2) TFUE")]})
    ro_fines = build._ro(report).model_copy(update={"cases": [at_fines], "stage": Stage.fines})
    first_dir = report.model_copy(update={"statuses": [ro_fines if s.country == "RO" else s for s in report.statuses]})
    spanning = build.sanctions_context([first_dir, first_dir.model_copy(update={"directive": twin})], {}, _sanctions(case))
    assert spanning["strip"][0] == {"code": "RO", "name": "România", "n": 2} and spanning["n_with"] == 1
    assert spanning["states_line"] == build.sanction_states_sentence(1, 1)
    assert "ro_n" not in spanning and "n_others" not in spanning
    # Un singur regulament: la singular.
    single = build.press_context([report], {}, {"sheets": [], "penalties": []}, None, {"total": 1, "open": 1, "ro_open": 0})
    assert dict(single["groups"])["Regulamente"][0]["text"] == (
        "Site-ul urmărește separat 1 regulament al Uniunii Europene; 1 are proceduri deschise ale Comisiei. Pentru 0 dintre aceste "
        "regulamente există cel puțin o procedură deschisă împotriva României.")
    # Sumele în cuvinte, ca în presă; penalitatea, cu limita din dispozitiv.
    assert [build.eur_words(x) for x in (3_000_000, 1_500_000, 1_000_000, 600, 1_234_567)] == [
        "3 milioane de euro", "1,5 milioane de euro", "1 milion de euro", "600 de euro", f"{build.nr(1_234_567)} de euro"]
    assert [build.eur_words(x) for x in (20_000_000, 25_500_000, 101_000_000)] == [
        "20 de milioane de euro", "25,5 milioane de euro", "101 milioane de euro"]
    limited = {**penalty, "rate": SimpleNamespace(amount_eur=600, until_ro="executarea completă a Hotărârii din 18 octombrie 2018")}
    assert ("din 1 septembrie 2026, până la executarea completă a Hotărârii din 18 octombrie 2018; procedura" in
            dict(build.press_context([report], {}, {**sanc, "penalties": [limited]})["groups"])["Sancțiuni"][1]["text"])
    assert [build.page_address(p) for p in ("index.html#h-eu", "registru/?ro=toate", "proceduri/#h-state")] == [
        "stadiulazi.ro", "stadiulazi.ro/registru", "stadiulazi.ro/proceduri"]


def test_state_record_fails_on_a_bad_register_answer(raw, capsys):
    from pipeline import run
    assert run.state_record({}, DAY, [], []) is None  # o arhivă de dinainte de 2026-11-21
    assert "proceduri/ nu se construiește" in capsys.readouterr().out
    bulk = _state_bulk(raw)
    other = copy.deepcopy(bulk)
    other["themis_state"]["themis_ro"]["records"][0]["memberState"] = "Bulgaria"
    with pytest.raises(ValueError, match="proceduri ale altor state"):
        run.state_record(other, DAY, [], [])
    short = copy.deepcopy(bulk)
    short["themis_state"]["themis_en"]["records"].pop()
    short["themis_state"]["themis_en"]["totalRows"] -= 1
    with pytest.raises(ValueError, match="proceduri diferite"):
        run.state_record(short, DAY, [], [])
    twice = copy.deepcopy(bulk)
    twice["themis_state"]["themis_en"]["records"].append(twice["themis_state"]["themis_en"]["records"][0])
    twice["themis_state"]["themis_en"]["totalRows"] += 1
    with pytest.raises(ValueError, match="un număr de cauză apare de două ori"):
        run.state_record(twice, DAY, [], [])
    paged = copy.deepcopy(bulk)
    paged["themis_state"]["themis_ro"]["totalRows"] += 1
    with pytest.raises(ValueError, match="paginare"):
        run.state_record(paged, DAY, [], [])
    counts = copy.deepcopy(bulk)
    del counts["themis_state"]["open_by_state"]["SE"]
    with pytest.raises(ValueError, match="fiecare dintre cele 27"):
        run.state_record(counts, DAY, [], [])
    bare = copy.deepcopy(bulk)
    for lang in ("themis_ro", "themis_en"):
        bare["themis_state"][lang]["records"][-1]["decisions"] = []
    with pytest.raises(ValueError, match="fără nicio decizie"):
        run.state_record(bare, DAY, [], [])
    # Numărul și lista întreagă nu concordă (o decizie între cele două cereri): lista are întâietate.
    racing = copy.deepcopy(bulk)
    racing["themis_state"]["open_by_state"]["RO"] = 2
    assert run.state_record(racing, DAY, [], []).open_by_state["RO"] == 1
    assert "se folosește cifra din lista completă" in capsys.readouterr().out


def test_open_case_count_checks_the_filter_held():
    def client(total, state, active="Da"):
        def handler(request):
            body = json.loads(request.content)
            assert body["memberState"] == "RO" and body["activeCase"] is True and body["size"] == 1
            records = [{"memberState": state, "activeInfringementCase": active}] if total else []
            return httpx.Response(200, json={"pageNumber": 0, "pageSize": 1, "totalRows": total, "records": records})
        return httpx.Client(transport=httpx.MockTransport(handler))
    assert themis.count_open(client(75, "România"), "RO") == {"open": 75}
    assert themis.count_open(client(0, None), "RO") == {"open": 0}
    with pytest.raises(ValueError, match="filtrul memberState a fost probabil ignorat"):
        themis.count_open(client(1950, "România"), "RO")
    with pytest.raises(ValueError, match="o procedură împotriva statului 'Bulgaria'"):
        themis.count_open(client(75, "Bulgaria"), "RO")
    with pytest.raises(ValueError, match="o procedură închisă"):  # activeCase ignorat, totalul sub plafon
        themis.count_open(client(100, "România", "Nu"), "RO")


def test_not_found_page_is_built_and_every_link_starts_at_the_sites_root(raw, statuses, tmp_path, monkeypatch):
    """404.html. Fără una în vârful site-ului, Cloudflare Pages răspunde la o adresă necunoscută cu prima pagină
    și codul 200. Pagina se servește la orice adâncime, deci nicio legătură din ea nu poate fi relativă (legătura de salt rămâne pe
    pagină), și fiecare trebuie să ducă la ceva scris de aceeași construire. Ce răspunde Cloudflare nu se testează aici."""
    from html.parser import HTMLParser
    from urllib.parse import urlsplit
    from pipeline import run

    class Addresses(HTMLParser):
        """Fiecare adresă dintr-o etichetă, oricum ar fi pus atributul între ghilimele."""
        def __init__(self):
            super().__init__()
            self.found = []

        def handle_starttag(self, tag, attrs):
            for k, v in attrs:
                if k == "srcset":  # "a.png 1x, b.png 2x": câte o adresă pentru fiecare variantă
                    self.found += [c.split()[0] for c in (v or "").split(",") if c.strip()]
                elif k in ("href", "src", "action", "poster") and v is not None:
                    self.found.append(v)

    def addresses(html: str) -> list[str]:
        parser = Addresses()
        parser.feed(html)
        return parser.found

    def check(site: Path, expected: set[str]) -> str:
        html = (site / "404.html").read_text()
        found = addresses(html)
        assert set(found) >= expected, expected - set(found)
        for link in found:
            if link == "#main":  # legătura de salt rămâne pe pagină
                assert ' id="main"' in html
                continue
            parts = urlsplit(link)
            assert not parts.scheme and not parts.netloc and parts.path.startswith("/"), link
            target = site / parts.path[1:] / "index.html" if parts.path.endswith("/") else site / parts.path[1:]
            assert target.is_file(), link
            assert not parts.fragment or f' id="{parts.fragment}"' in target.read_text(), link
        return html

    monkeypatch.setattr(build, "SITE_URL", "https://stadiulazi.ro")  # orice ar seta mediul
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)  # nicio arhivă de texte: paginile nu depind de una
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    report, case = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    regulations = run.regulation_reports(_reg_bulk(raw, {"32019R0317": brief, "32023R1114": brief}), DAY, {})
    record = run.state_record(_state_bulk(raw), DAY, [report], regulations)

    # Tot site-ul, cum îl construiește rularea zilnică: paginile directivelor și ale regulamentelor și pagina procedurilor României.
    site = build.build_site([report], glossary, {}, _sanctions(case), regulations=regulations, state=record)
    from pipeline import images
    # D-029: matricea procedurilor există numai cu registrul României; planșa nu poartă numele unei fișe, altfel Pages ar
    # servi planșa la adresa fișei scrisă fără „/” la sfârșit (cea tipărită pe imagine).
    slug = "proceduri-deschise-pe-tip-si-stadiu"
    assert (site / "infografice" / slug / "index.html").is_file() and (site / "infografice/matrice.html").is_file()
    assert set(images.WITH_SHEET) == {"infografice/matrice.html"} and (site / images.WITH_SHEET["infografice/matrice.html"]).is_dir()
    groups = (site / "infografice/index.html").read_text().split("Proceduri și sancțiuni</h2>")
    assert groups[1].index(f'href="{slug}/"') < groups[1].index('href="durata-procedurilor/"') and f'"{slug}/"' not in groups[0]
    assert f'href="../infografice/{slug}/"' in (site / "proceduri/index.html").read_text()
    assert f'infografice/{slug}/' in (site / "infografice/directive-in-ue27/index.html").read_text()
    assert not [p for p in site.rglob("*.html") if p.name != "index.html" and p.with_suffix("").is_dir()]
    v = build._env().globals["v"]
    html = check(site, {f"/static/buletin.css?v={v}", f"/static/js.js?v={v}", "/index.html", "/registru/", "/regulamente/",
                        "/proceduri/", "/presa/", "/metodologie/#directive", "/metodologie/#regulamente"})
    assert "<h1>Pagina nu a fost găsită</h1>" in html and '<meta name="robots" content="noindex">' in html
    assert "aria-current" not in html  # nicio legătură din antet nu este această pagină
    assert "doar pentru directivele și regulamentele urmărite la ultima actualizare" in html

    # Fără paginile regulamentelor sau pagina procedurilor României, nu trimite la niciuna. Legătura din antet spre lista
    # regulamentelor duce totuși undeva: pagina aceea se scrie mereu.
    site = build.build_site([report], glossary, {}, _sanctions(case))
    bare = check(site, {"/index.html", "/registru/", "/regulamente/", "/presa/", "/metodologie/#directive"})
    assert "/proceduri/" not in bare and "#regulamente" not in bare and bare.count("/regulamente/") == 1
    assert "doar pentru directivele urmărite la ultima actualizare" in bare and "ce directive urmărim</a>." in bare

    # Un site publicat într-un folder: legăturile încep de la acel folder, niciodată de la rădăcina domeniului.
    monkeypatch.setattr(build, "SITE_URL", "https://example.org/ro/legi")
    env = build._env()
    env.globals["regs"], env.globals["state_page"] = {"total": 2, "open": 1, "ro_open": 0}, True  # fiecare legătură pe care o poate avea pagina
    env.globals["edition"] = DAY  # cu ediție, antetul are și legătura din banda stării actualizării (D-014)
    under = addresses(build.render_not_found(env))
    assert len(under) == len(addresses(html)) and all(u == "#main" or u.startswith("/ro/legi/") for u in under), under


def test_every_page_carries_the_site_name(raw, statuses, tmp_path, monkeypatch):
    """Numele site-ului și descriptorul lui se scriu o singură dată (build.SITE_NAME, build.SITE_DESCRIPTOR): construit cu
    alte valori în ele, site-ul le poartă pe acelea, iar cele adevărate nu apar în nicio pagină. Fiecare pagină are numele
    la sfârșitul lui <title> și numele cu descriptorul în antet; fiecare planșă de imagine le are pe bandă. Numele de
    lucru de dinainte nu apare în nicio pagină construită aici."""
    from pipeline import run

    assert (build.SITE_NAME, build.SITE_DESCRIPTOR) == ("Stadiu la zi", "Directive și proceduri UE, stat cu stat")
    name, descriptor = "Nume de probă", "Un descriptor de probă, altul decât cel adevărat"
    monkeypatch.setattr(build, "SITE_NAME", name)
    monkeypatch.setattr(build, "SITE_DESCRIPTOR", descriptor)
    monkeypatch.setattr(build, "SITE_URL", "https://stadiulazi.ro")  # orice ar seta mediul
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    report, case = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    regulations = run.regulation_reports(_reg_bulk(raw, {"32019R0317": brief, "32023R1114": brief}), DAY, {})
    record = run.state_record(_state_bulk(raw), DAY, [report], regulations)
    site = build.build_site([report], glossary, {}, _sanctions(case), regulations=regulations, state=record)

    header = re.compile(rf'<a class="wordmark" href="[^"]*">{name}<span aria-hidden="true">.</span></a>\s*<(p|h1) class="descriptor">{descriptor}</\1>')
    band = f"<b>{name}</b><span>{descriptor}</span>"
    feed = (site / "flux.xml").read_text()
    assert f"<title>{name}: decizii și termene</title>" in feed and "Stadiu la zi" not in feed  # fluxul: tot din SITE_NAME
    ics = (site / "termene.ics").read_bytes().decode()
    assert f"X-WR-CALNAME:{name}: termene de transpunere\r\n" in ics and "Stadiu la zi" not in ics
    assert 'href="webcal://stadiulazi.ro/termene.ics"' in (site / "presa" / "index.html").read_text()
    pages = sorted(site.rglob("*.html"))
    boards = [p for p in pages if band in p.read_text()]
    assert len(pages) >= 15 and len(boards) >= 7, (len(pages), len(boards))  # paginile și planșele: cardurile, cele șase infografice
    for page in pages:
        html = page.read_text()
        title = re.search(r"<title>(.*?)</title>", html, re.S).group(1)
        assert title.endswith(f" – {name}") and len(title) > len(name) + 3, (page, title)
        assert (header.search(html) is not None) != (band in html), page  # antetul site-ului sau banda unei planșe, nu amândouă
        assert html.count(descriptor) == 1, page
        assert "Stadiu la zi" not in html and "Directive și proceduri UE, stat cu stat" not in html, page  # niciun șablon nu le scrie de mână
        assert "România în UE: la zi" not in html and "România și legile europene" not in html, page
    # Niciun titlu nu conține etichete (în 4a, închiderile unui bloc au ajuns în <title>).
    for page in site.rglob("*.html"):
        title = re.search(r"<title>(.*?)</title>", page.read_text(), re.S)
        assert title is None or "<" not in title.group(1), page
    # Formula de citare numește site-ul, apoi adresa lui.
    for page in ("presa/index.html", "metodologie/index.html"):
        assert f"({name}, stadiulazi.ro)”" in (site / page).read_text(), page
    assert f"({name}, stadiulazi.ro/presa)." in (site / "presa" / "index.html").read_text()  # textele de copiat
    # Pictogramele: faviconul și la rădăcină, manifestul cu numele din SITE_NAME, legăturile din antet relative la root.
    assert (site / "favicon.ico").read_bytes() == (build.ROOT / "static" / "favicon.ico").read_bytes()
    assert json.loads((site / "static" / "manifest.webmanifest").read_text())["name"] == name
    for page, root in (("index.html", ""), ("registru/index.html", "../"), ("404.html", "/")):
        html = (site / page).read_text()
        for asset in ("favicon.ico", "favicon.svg", "apple-touch-icon.png", "manifest.webmanifest"):
            assert f'href="{root}static/{asset}?v=' in html, (page, asset)


def test_drawn_logo_carries_the_name_and_the_icons(tmp_path):
    """Logotipul desenat (D-006 B): numele accesibil este textul legăturii, desenele sunt ascunse cititoarelor de ecran,
    Acasă are completul și compactul, paginile interioare numai compactul, banda planșelor compactul. Manifestul ia
    numele din SITE_NAME, iar pictogramele lui există în static/."""
    env = build._env()
    t = env.from_string('{% import "_logo.html" as logo %}{{ logo.wordmark("", name, home) }}|{{ logo.band(name) }}')
    home, band = t.render(name=build.LOGO_NAME, home=True).split("|")
    interior = t.render(name=build.LOGO_NAME, home=False).split("|")[0]
    assert f'<span class="sr-only">{build.LOGO_NAME}</span>' in home and f'<span class="ib-sr">{build.LOGO_NAME}</span>' in band
    assert home.count("<svg") == 2 and home.index("logo-full") < home.index("logo-compact")
    assert interior.count("<svg") == 1 and "logo-compact" in interior and "logo-full" not in interior
    assert band.count("<svg") == 1 and "logo-compact" in band
    for html in (home, interior, band):
        assert html.count('aria-hidden="true" focusable="false"') == html.count("<svg") and html.count('class="logo-dot"') == html.count("<svg")
    other = t.render(name="Alt nume", home=True)
    assert "<svg" not in other and '<a class="wordmark" href="index.html">Alt nume<span aria-hidden="true">.</span></a>' in other
    manifest = build.web_manifest()
    assert manifest["name"] == build.SITE_NAME and manifest["start_url"] == "../"
    for icon in manifest["icons"]:
        assert (build.ROOT / "static" / icon["src"]).exists(), icon
    for asset in ("favicon.ico", "favicon.svg", "apple-touch-icon.png"):
        assert (build.ROOT / "static" / asset).exists(), asset


def test_directive_page_quotes_romanian_acts_that_say_they_transpose(raw, statuses):
    """Actele din Monitorul Oficial (legislatie.py): numai în panoul României, cu fraza citată, sursa, comparația cu
    EUR-Lex și nota că nu decid stadiul; fără acte, blocul lipsește."""
    from pipeline.models import NationalAct, Source
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    report = _home_report(raw, statuses)
    render = lambda r: build._env().get_template("directive.html").render(root="../../", **build._context(r, glossary, {}))
    assert 'id="acte-mo"' not in render(report)
    ro = next(s for s in report.statuses if s.country == "RO")
    ro.national_acts = [NationalAct(
        doc_id="300001", kind_ro="LEGE", number="1", title="LEGE nr. 1 din 2 ianuarie 2026", journal_number="845",
        journal_date=date(2026, 10, 7), quote="Prezenta lege transpune Directiva (UE) 2023/2225.", inserted=True,
        sources=[Source(label="Portalul legislativ", url="https://legislatie.just.ro/Public/DetaliiDocument/300001",
                        retrieved=date(2026, 11, 30))])]
    html = render(report)
    block = html.split('id="acte-mo"', 1)[1].split("</article>", 1)[0]
    assert html.count('id="acte-mo"') == 1 and 'id="stat-RO"' in html.split('id="acte-mo"', 1)[0].rsplit("<article", 1)[1]
    assert "„Prezenta lege transpune Directiva (UE) 2023/2225.”" in block and "nr. 845" in block
    assert "EUR-Lex nu listează, pentru această directivă, o măsură notificată publicată în acest număr" in block and "Fraza este a altui act: actul o introduce în textul aceluia sau o reproduce din el." in block
    assert 'href="https://legislatie.just.ro/Public/DetaliiDocument/300001"' in block and "preluat la 30.11.2026" in block
    assert "registrul Comisiei" in block and "transpus" not in block


def _ro_report(raw):
    from pipeline import run
    summary = Summary(text="Stabilește reguli pentru stațiile de încărcare. Se aplică în toată Uniunea.", checked=DAY,
                      reviewed="auto", basis="text",
                      sources=[Source(label="EUR-Lex, textul Regulamentului (UE) 2023/1804",
                                      url="https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32023R1804", retrieved=DAY)])
    return next(r for r in run.regulation_reports(_reg_bulk(raw, {}), DAY, {}, {"32023R1804": summary})
                if r.regulation.celex == "32023R1804")


RO_TEXT = "Regulamentul se aplică direct și în România. Comisia nu are nicio procedură împotriva României."


def _ro_paragraphs(report, text=RO_TEXT):
    from pipeline import romania
    return {"32023R1804": {"celex": "32023R1804", "text": text, "checked": date(2026, 12, 1), "reviewers": ["x", "y"],
                           "fingerprint": romania.fingerprint("regulation", report.model_dump(mode="json"))}}


def test_romania_paragraph_on_page_only_while_facts_match(raw):
    report = _ro_report(raw)
    paragraphs = _ro_paragraphs(report)
    para = build.ro_paragraph(report, "regulation", paragraphs)
    assert para == {"text": RO_TEXT, "checked": date(2026, 12, 1)}
    page = build._env().get_template("regulament.html").render(root="../../", romania=para, **build.regulation_context(report, {}))
    assert f'<p class="ro-impact-text">{RO_TEXT}</p>' in page and 'datetime="2026-12-01"' in page
    assert page.index("ce-inseamna-pentru-romania") < page.index('id="eu-h"')
    assert "Ce înseamnă pentru România" not in build._env().get_template("regulament.html").render(
        root="../../", **build.regulation_context(report, {}))
    # Comisia deschide o procedură: amprenta paragrafului nu mai corespunde, iar pagina nu îl mai arată
    ro = next(s for s in report.statuses if s.country == "RO")
    ro.stage = Stage.formal_notice
    assert build.ro_paragraph(report, "regulation", paragraphs) is None
    # alt rezumat pe pagină decât cel din care a fost scris: nimic; fără rezumat: nimic
    report = _ro_report(raw)
    report.regulation.summary = report.regulation.summary.model_copy(update={"text": "Alt rezumat. Cu două fraze."})
    assert build.ro_paragraph(report, "regulation", paragraphs) is None
    report.regulation.summary = None
    assert build.ro_paragraph(report, "regulation", paragraphs) is None


def test_romania_paragraph_shape_checked_on_render(raw):
    report = _ro_report(raw)
    # fără limită de cuvinte (de la 2026-12-04), 2-5 fraze
    long = " ".join(["cuvânt"] * 200) + ". Încă trei cuvinte."
    assert build.ro_paragraph(report, "regulation", _ro_paragraphs(report, long))
    assert build.ro_paragraph(report, "regulation", _ro_paragraphs(report, "Una. Două. Trei. Patru. Cinci."))
    assert build.ro_paragraph(report, "regulation", _ro_paragraphs(report, "Una. Două. Trei. Patru. Cinci. Șase.")) is None
    assert build.ro_paragraph(report, "regulation", _ro_paragraphs(report, "Una singură.")) is None
    # „nr.” și „art.” nu încheie o frază
    assert build.ro_paragraph(report, "regulation", _ro_paragraphs(
        report, "România a comunicat Legea nr. 72/2013. Comisia citează art. 5 alin. (2). Atât."))


def test_romania_fingerprint_follows_facts_not_dates(raw):
    from pipeline import romania
    d = _ro_report(raw).model_dump(mode="json")
    base = romania.fingerprint("regulation", d)
    same = copy.deepcopy(d)
    same["retrieved"], same["scanned"] = "2026-12-24", "2026-12-20"  # o preluare nouă, aceleași fapte
    d_scanned = {**copy.deepcopy(d), "scanned": "2026-11-26"}
    assert romania.fingerprint("regulation", {**same, "scanned": None}) == romania.fingerprint("regulation", {**d, "scanned": None})
    assert romania.fingerprint("regulation", d_scanned) == romania.fingerprint("regulation", {**d_scanned, "scanned": "2026-12-03"})
    assert romania.fingerprint("regulation", {**d, "cases_fetched": not d.get("cases_fetched")}) != base
    moved = copy.deepcopy(d)
    moved["regulation"]["deadlines"] = [{"date": "2027-01-01"}]
    assert romania.fingerprint("regulation", moved) != base
    # o procedură: hotărârea Curții, tipul, comunicatul și raportarea MAE schimbă faptele
    case = {"number": "INFR(2024)2001", "active": True, "kind": "bad_application", "kind_ro": "Aplicare greșită",
            "title": "x", "mae": None,
            "decisions": [{"date": "2025-01-01", "stage": "referred", "label_ro": "Sesizarea Curții", "court_case": "C-1/25",
                           "court_ruling": None, "memo_url": None}]}
    with_case = copy.deepcopy(d)
    romania.ro_status(with_case)["cases"] = [case]
    prints = {romania.fingerprint("regulation", with_case)}
    changes = ((("decisions", 0, "court_ruling"), {"kind": "judgment", "date": "2026-06-01", "outcome_ro": "Curtea constată",
                                                   "sanctions_ro": []}),
               (("kind",), "non_conformity"), (("kind_ro",), "Neconformitate"), (("title",), "y"),
               (("decisions", 0, "label_ro"), "Aviz"), (("decisions", 0, "court_case"), "C-2/25"),
               (("decisions", 0, "memo_url"), "https://ec.europa.eu/commission/presscorner/detail/ro/inf_25_1"),
               (("mae",), {"edition": "2026-09-30", "latest_edition": "2026-09-30", "stage_ro": "x",
                           "claim": "Transpunere parțială", "note_ro": ""}))
    for path, value in changes:
        changed = copy.deepcopy(with_case)
        target = romania.ro_status(changed)["cases"][0]
        for k in path[:-1]:
            target = target[k]
        target[path[-1]] = value
        prints.add(romania.fingerprint("regulation", changed))
    assert len(prints) == len(changes) + 1
    # aceeași adresă de comunicat scrisă altfel, o ediție MAE nouă cu aceeași raportare: aceleași fapte
    a, b = copy.deepcopy(with_case), copy.deepcopy(with_case)
    romania.ro_status(a)["cases"][0]["decisions"][0]["memo_url"] = "https://ec.europa.eu/commission/presscorner/detail/ro/inf_25_1"
    romania.ro_status(b)["cases"][0]["decisions"][0]["memo_url"] = "https://ec.europa.eu/commission/presscorner/detail/RO/INF_25_1"
    for x, edition in ((a, "2026-09-30"), (b, "2026-10-31")):
        romania.ro_status(x)["cases"][0]["mae"] = {"edition": edition, "latest_edition": edition, "stage_ro": "x", "claim": "c", "note_ro": ""}
    assert romania.fingerprint("regulation", a) == romania.fingerprint("regulation", b)
    # procedura dispare din cel mai nou raport MAE: alt fapt
    romania.ro_status(b)["cases"][0]["mae"]["latest_edition"] = "2026-11-30"
    assert romania.fingerprint("regulation", a) != romania.fingerprint("regulation", b)
    # cu procedurile preluate complet, prima verificare săptămânală nu schimbă nimic
    fetched = {**copy.deepcopy(d), "cases_fetched": True, "scanned": None}
    assert romania.fingerprint("regulation", fetched) == romania.fingerprint("regulation", {**fetched, "scanned": "2026-11-26"})
    # o măsură nouă
    more = copy.deepcopy(d)
    romania.ro_status(more)["measures"].append({"act_type": "Lege", "local_id": "1", "title": "Legea 1"})
    assert romania.fingerprint("regulation", more) != base


def test_romania_measures_deduplicated_without_diacritics():
    from pipeline import romania
    ro = {"measures": [{"local_id": "907", "title": "Hotărârea   Guvernului"}, {"local_id": "907", "title": "Hotararea Guvernului"},
                       {"local_id": "908", "title": "Hotărârea Guvernului"}]}
    assert [m["local_id"] for m in romania.measures(ro)] == ["907", "908"]


def test_romania_material_for_regulations(raw):
    from pipeline import impact, romania, summarize
    report = _ro_report(raw)
    d = report.model_dump(mode="json")
    act = summarize.Act("32023R1804", "regulation", "Regulamentul (UE) 2023/1804", "x")
    unchecked = impact.romania_material(act, {**d, "cases_fetched": False, "scanned": None}, None).text
    assert "Situația României pe site" not in unchecked and "nu a fost încă verificat" in unchecked
    assert "transpus" not in unchecked and "### Explicațiile" not in unchecked
    fetched = impact.romania_material(act, {**d, "cases_fetched": True}, None).text
    assert "Situația României pe site" in fetched and "ultima preluare completă" in fetched
    # cu o procedură: glosarul (scris pentru directive) nu intră, iar o ordonanță a Curții nu e numită hotărâre
    with_case = copy.deepcopy({**d, "cases_fetched": True})
    romania.ro_status(with_case)["cases"] = [{
        "number": "INFR(2020)2001", "active": False, "kind": "bad_application", "kind_ro": "Aplicare greșită", "title": "x",
        "decisions": [{"date": "2020-01-01", "stage": "referred", "label_ro": "Sesizarea Curții", "court_case": "C-1/20",
                       "court_ruling": {"kind": "order", "date": "2021-01-01", "outcome_ro": "Cauza a fost radiată",
                                        "sanctions_ro": []}}]}]
    text = impact.romania_material(act, with_case, None).text
    assert "### Explicațiile" not in text and "transpu" not in text.lower() and "directiv" not in text.lower()
    assert "ordonanța Curții din 1 ianuarie 2021: Cauza a fost radiată" in text and "hotărârea" not in text
    # corectura are instrucțiunile ei, nu pe cele ale rezumatului
    src = impact.romania_material(act, with_case, None)
    assert (src.writer, src.reviewer, src.reviser) == ("impact_scriitor.md", "impact_recenzent.md", "impact_revizie.md")
    revision = summarize.revision_prompt(act, src, "Text.", [{"recenzent": 1, "obiectie_de_ansamblu": "x"}])
    assert revision.endswith(summarize.prompt("impact_revizie.md")) and "Ce înseamnă pentru România" in revision
    assert summarize.prompt("scriitor_revizie.md") not in revision


def test_romania_no_case_line_cites_no_retrieval_date():
    from pipeline import impact
    for kind, d in (("directive", {"retrieved": "2026-11-21"}), ("regulation", {"retrieved": "2026-11-21", "cases_fetched": True}),
                    ("regulation", {"retrieved": "2026-11-21", "scanned": "2026-11-19"})):
        assert impact.no_case_line(kind, d) == impact.no_case_line(kind, {**d, "retrieved": "2026-11-22", "scanned": d.get("scanned") and "2026-11-26"})


def test_romania_press_without_body():
    import httpx
    from pipeline import impact
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"docuLanguageResource": {"htmlContent": None}})))
    assert impact.press_passages(client, "https://ec.europa.eu/commission/presscorner/detail/ro/inf_24_5223", "INFR(2024)1") is None


def test_romania_write_replaces_entries_in_one_move(tmp_path, monkeypatch, raw):
    from pipeline import impact, romania, summarize
    monkeypatch.setattr(romania, "FILE", tmp_path / "romania.yaml")
    romania.FILE.write_text("# antet\n")
    report = _ro_report(raw)
    d = report.model_dump(mode="json")
    act = summarize.Act("32023R1804", "regulation", "x", "x")
    reviewers = [summarize.Agent("Fable", []), summarize.Agent("Astra", [])]
    for text in (RO_TEXT, RO_TEXT.replace("direct", "direct, fără legi naționale,")):
        res = summarize.Result(act, text=text, accepted=True)
        impact.write([res], {"32023R1804": d}, date(2026, 12, 1), reviewers)
    loaded = romania.load(romania.FILE)
    assert list(loaded) == ["32023R1804"] and "fără legi naționale" in loaded["32023R1804"]["text"]
    assert romania.FILE.read_text().startswith("# antet") and list(tmp_path.iterdir()) == [romania.FILE]
    assert romania.FILE.stat().st_mode & 0o777 == 0o644
    assert build.ro_paragraph(report, "regulation", loaded)
    # o copie care nu s-ar încărca nu înlocuiește fișierul și nu rămâne pe disc
    before = romania.FILE.read_text()
    monkeypatch.setattr(romania, "load", lambda path=None: (_ for _ in ()).throw(ValueError("stricat")))
    with pytest.raises(ValueError, match="stricat"):
        impact.write([summarize.Result(act, text=RO_TEXT, accepted=True)], {"32023R1804": d}, date(2026, 12, 2), reviewers)
    assert romania.FILE.read_text() == before and list(tmp_path.iterdir()) == [romania.FILE]


def test_report_survives_malformed_verdicts():
    from pipeline import summarize
    res = summarize.Result(summarize.Act("X", "directive", "Directiva X", "x"), text="a",
                           rounds=[{"text": "a", "verdicts": {"Astra": "nu știu", "Fable": {"claims": ["ok"], "pass": True}}}])
    rep = summarize.report([res], [], date(2026, 12, 1))
    assert "- Astra: răspuns cu formă neașteptată: nu știu" in rep
    assert "- Fable: răspuns cu formă neașteptată\n  - ?: ok ()" in rep


def test_sentence_count():
    from pipeline.models import sentence_count
    assert sentence_count("Firma S.A. depune raportul. Statul îl verifică. Comisia decide.") == 3
    assert sentence_count("România a comunicat Legea nr. 72/2013. Comisia citează art. 5 alin. (2). Atât.") == 3
    assert sentence_count("A zis „nu.” Apoi a plecat.") == 2
    assert sentence_count("Sistemul e unic. eCall transmite date.") == 2
    # sigle și prescurtări urmate de număr sau de siglă nu încheie fraza; urmate de un cuvânt cu majusculă, da
    assert sentence_count("România a adoptat O.U.G. nr. 57/2019. Comisia a decis.") == 2
    assert sentence_count("O.U.G. 12/2020 a fost adoptată. Atât.") == 2
    assert sentence_count("Costă 5 mil. EUR. Atât.") == 2
    assert sentence_count("Doar o frază cu H.G. 5/2020.") == 1
    assert sentence_count("Legea are 5 art. Comisia a decis. Atât.") == 3
    # o frază care începe cu linie de dialog sau cu o majusculă din altă limbă
    assert sentence_count("Prima. – A doua.") == 2
    assert sentence_count("Prima. Übung e aici.") == 2
    # zecimalele nu sunt sigle; după o siglă sau prescurtare, „A”/„O” încep fraza
    for text in ("Versiunea este 2.5. UE o acceptă.", "Crește cu 2.5. A doua zi scade.",
                 "Termenul a fost la 1.1. A urmat procedura.", "Durata este de 5 min. A început votul.",
                 "Actul este o O.U.G. A fost adoptată în 2019.", "Firma este o S.A. O decizie urmează.",
                 "A ezitat… A plecat."):
        assert sentence_count(text) == 2, text


def test_press_reference_same_for_material_and_fingerprint():
    from pipeline import impact, romania, themis
    mangled = "https://ec.europa.eu/commission/presscorner/detail/RO/https:__ec.europa.eu_commission_presscorner_detail_EN_inf_26_1834"
    for url in ("https://ec.europa.eu/commission/presscorner/detail/ro/inf_26_1834",
                "https://ec.europa.eu/commission/presscorner/detail/RO/INF_26_1834/", mangled):
        assert impact.press_reference(url) == "INF/26/1834" and romania.press_key(url) == "inf_26_1834"
    assert themis.press_url(mangled) == "https://ec.europa.eu/commission/presscorner/detail/RO/inf_26_1834"
    assert themis.press_url("https://ec.europa.eu/commission/presscorner/detail/ro/ip_24_1") == \
        "https://ec.europa.eu/commission/presscorner/detail/ro/ip_24_1"
    assert themis.press_url("") is None and romania.press_key("https://x.eu/altceva") == "https://x.eu/altceva"


def test_romania_file_loads(tmp_path):
    from pipeline import romania
    assert romania.load() and all(e["fingerprint"] and e["text"] for e in romania.load().values())
    bad = tmp_path / "r.yaml"
    good = "- celex: X\n  text: a\n  checked: 2026-12-01\n  fingerprint: '0123456789abcdef'\n  reviewers: [Fable, Astra]\n"
    bad.write_text(good)
    assert romania.load(bad)["X"]["checked"] == date(2026, 12, 1)
    for old, new, message in (("2026-12-01", "ieri", "checked nu este o dată"),
                              ("2026-12-01", "2026-12-01 10:00:00", "checked nu este o dată"),
                              ("'0123456789abcdef'", "1234", "între ghilimele"), ("'0123456789abcdef'", "'ab'", "16 caractere"),
                              ("2026-12-01", "'20261201'", "checked nu este o dată"),
                              ("celex: X", "celex: 32023", "celex nu este"), ("celex: X", "celex: [X]", "celex nu este"),
                              ("text: a", "text: '  '", "lipsește text"),
                              ("[Fable, Astra]", "Fable", "listă de nume"), ("[Fable, Astra]", "[Fable]", "doi recenzenți diferiți"), ("- celex: X\n", "- \n", "lipsește celex")):
        bad.write_text(good.replace(old, new))
        with pytest.raises(ValueError, match=message):
            romania.load(bad)
    for top in ("false\n", "celex: X\n", "un text\n"):
        bad.write_text(top)
        with pytest.raises(ValueError, match="r.yaml: nu este o listă"):
            romania.load(bad)
    bad.write_text("- doar un text\n")
    with pytest.raises(ValueError, match="r.yaml, intrarea 1: nu este o intrare"):
        romania.load(bad)

def _with_deadlines(report, deadlines):
    """Copii ale directivei de probă, fiecare cu alt CELEX și cu termenul ei principal."""
    return [report.model_copy(update={"directive": report.directive.model_copy(update={
        "celex": f"32025L{i:04d}", "number": f"2025/{i}", "title_ro": f"Directiva (UE) 2025/{i} a Parlamentului European",
        "short_name_ro": f"Actul {i}", "main_deadline": d, "transposition_deadlines": [d]})}) for i, d in deadlines]


@pytest.mark.parametrize("k, total, today", [(1, 1, False), (1, 20, False), (2, 2, False), (3, 19, True), (6, 50, False)])
def test_press_next_deadline_links_every_act_of_that_day(raw, statuses, k, total, today):
    """D-031: citatul despre următorul termen poartă textul EUR-Lex al fiecărui act din acea zi (și când sunt mai multe
    decât lista primei pagini) și, separat de surse, selecția din pagina Directive."""
    import html as htmllib
    report, case = _sanctions_report(raw, statuses)
    first = DAY if today else DAY + timedelta(days=10)
    # Ordinea rapoartelor e inversă: actele se scriu în ordinea CELEX.
    days = [(i, first if i <= k else first + timedelta(days=30)) for i in range(total, 0, -1)]
    reports = _with_deadlines(report, days)
    ctx = build.press_context(reports, {}, build.sanctions_context([report], {}, _sanctions(case)))
    fact = dict(ctx["groups"])["Termene"][0]
    day = build.date_ro(DAY)
    acts = [f"Directiva (UE) 2025/{i} (Actul {i})" for i in range(1, k + 1)]
    links = [f"EUR-Lex, Directiva (UE) 2025/{i} (https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32025L{i:04d})"
             for i in range(1, k + 1)]
    count = {1: "1 directivă urmărită are", 2: "2 directive urmărite au", 19: "19 directive urmărite au"}.get(
        total, f"{total} de directive urmărite au")
    selection = (f"Registrul Stadiu la zi · Termen principal neîmplinit ({build.SITE_URL}/registru/?ro=toate&termen=future). "
                 f"Date EUR-Lex din {day}. Selecția se actualizează.")
    assert fact["to_copy"].split("\n") == [
        f"Următorul termen principal de transpunere dintre directivele urmărite este {'astăzi, ' if today else ''}"
        f"{build.date_ro(first)}: {'; '.join(acts)}. {count} termenul principal neîmplinit.",
        f"Sursa: EUR-Lex, date preluate la {day} (Stadiu la zi, stadiulazi.ro).",
        *([f"Legătura: {links[0]}"] if k == 1 else ["Legături: " + " · ".join(links)] if k < 4
          else ["Legături:", *(f"• {x}" for x in links)]),
        selection]
    # Rezumatul: fiecare act o dată, selecția pe ultimul rând, în afara surselor.
    assert all(ctx["summary_text"].count(x) == 1 for x in links) and ctx["summary_text"].split("\n")[-1] == selection
    assert "sparql" not in fact["to_copy"] + ctx["summary_text"]
    assert not any("registru/?ro=" in str(build._get(s, "url")) for s in ctx["brief_sources"])
    env = build._env()
    page = env.get_template("presa.html").render(root="../", **ctx)
    assert page.count('<p class="press-selection"><a href="../registru/?ro=toate&amp;termen=future">') == 2
    assert htmllib.unescape(page).count(f'data-text="{fact["to_copy"]}"') == 1
    assert page.count('<span class="src-item">') == k + 1 + len(ctx["brief_sources"])  # citatul, apoi rezumatul


def test_press_without_a_future_deadline_has_no_selection(raw, statuses):
    report, case = _sanctions_report(raw, statuses)
    ctx = build.press_context(_with_deadlines(report, [(1, DAY - timedelta(days=1))]), {}, build.sanctions_context([report], {}, _sanctions(case)))
    assert "Termene" not in dict(ctx["groups"]) and ctx["selections"] == [] and "termen=future" not in ctx["summary_text"]
    assert "press-selection" not in build._env().get_template("presa.html").render(root="../", **ctx)


def test_compare_chart_starts_from_the_base_states_and_keeps_all_27():
    names = {c: c for c in build.MATRIX_ORDER}
    states = [{"code": c, "name": names[c], "open": i} for i, c in enumerate(build.MATRIX_ORDER)]
    chart = build.compare_chart(states)
    assert len(chart["bars"]) == 27 and chart["axis"] == 50 and chart["ticks"] == [0, 25, 50]
    # România, apoi ordinea protocolară, oricare ar fi valorile (D-031); nota numește barele arătate, în aceeași ordine.
    assert [b["code"] for b in chart["bars"]] == build.MATRIX_ORDER
    assert [b["code"] for b in build.compare_chart([{**s, "open": 27 - s["open"]} for s in states])["bars"]] == build.MATRIX_ORDER
    assert chart["names"] == "RO, BG (statul ales), DK, DE, ES și PL"
    assert {b["code"] for b in chart["bars"] if b["base"]} == set(build.CHART_BASE)
    assert chart["peer"]["code"] == build.PEER_DEFAULT and "RO" not in {s["code"] for s in chart["peers"]}
    assert build.compare_chart([{**s, "open": 0} for s in states])["axis"] == build.CHART_STEP  # niciodată o axă de lungime zero


def test_validity_band_separates_near_deadline_and_today():
    """D-008 B: la cel mult 6 puncte procentuale pe axă, termenul și azi se despart pe verticală; în aceeași zi,
    un singur reper. Pragul se compară înainte de rotunjire, în ambele sensuri."""
    from datetime import date, timedelta
    today = date(2026, 11, 21)
    day = lambda n: today + timedelta(days=n)  # noqa: E731
    mode = lambda signed, deadline: build.validity_band(signed, deadline, today)["mode"]  # noqa: E731
    assert mode(day(-500), today) == "same"
    # termen viitor: axa ține 940 + 60 = 1000 de zile, deci 60 de zile = exact 6 puncte
    assert mode(day(-940), day(2)) == "near"
    assert mode(day(-940), day(60)) == "near"
    assert mode(day(-940), day(61)) == "apart"
    # termen trecut: axa ține 1000 de zile până azi, deci 60 de zile în urmă = exact 6 puncte
    assert mode(day(-1000), day(-3)) == "near"
    assert mode(day(-1000), day(-60)) == "near"
    assert mode(day(-1000), day(-61)) == "apart"
    # fără dată de adoptare: originea convențională, cu un an înainte
    assert mode(None, day(3)) == "near"
    assert mode(None, day(400)) == "apart"


def test_validity_band_renders_near_and_same_day(raw):
    """D-008 B pe fișă: în `near`, două linii scurte și ambele repere; în aceeași zi, un singur reper „termen și azi”,
    cu ambele roluri în numele accesibil."""
    from pipeline.models import DirectiveReport
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    d = make_directive(ENTRY, raw, DAY)

    def render(deadline, signed=d.signed):
        dd = d.model_copy(update={"main_deadline": deadline, "signed": signed})
        report = DirectiveReport(directive=dd, retrieved=DAY, statuses=all_statuses(dd, [], [], DAY))
        return build._env().get_template("directive.html").render(root="../../", **build._context(report, glossary, {}))

    near = render(date(2026, 10, 6))
    assert 'class="validity is-near"' in near and near.count('class="v-stem') == 2
    assert 'v-dot is-today' in near and "termen 06.10.2026" in near and "Până la termen mai sunt <span data-volatil>2 zile</span>." in near
    same = render(DAY)
    assert 'class="validity is-same"' in same and "v-stem" not in same and 'v-dot is-today' not in same
    assert "termen și azi 04.10.2026" in same and "Termenul este azi." in same
    assert "termen pentru legile naționale 4 octombrie 2026; azi 4 octombrie 2026" in same
    assert near.count('v-dot is-deadline') == 1 and same.count('v-dot is-deadline') == 1
    # adoptată, termen și azi în aceeași zi: axa are o singură zi, iar eticheta adoptării rămâne
    one = render(DAY, signed=DAY)
    assert 'class="validity is-same"' in one and "adoptată 04.10.2026" in one
    # azi la începutul axei, cu termenul departe: o singură etichetă de jos, de la adoptare, pe toată lățimea
    both = render(date(2030, 1, 1), signed=date(2026, 9, 1))
    assert 'is-both" style="left:0">adoptată 01.09.2026, azi 04.10.2026' in both


def test_search_engines_get_a_sitemap_and_one_address_per_page(raw, statuses, tmp_path, monkeypatch):
    """Pentru indexare: fiecare pagină (index.html) are un singur canonical, spre adresa ei din SITE_URL, și este în
    sitemap.xml; planșele de imagine au noindex și lipsesc din sitemap; 404.html nu primește canonical; robots.txt
    arată sitemap-ul și Content Signals. Adresele de previzualizare (stadiulazi.pages.dev) trimit astfel la stadiulazi.ro."""
    from xml.etree import ElementTree

    from pipeline import run

    monkeypatch.setattr(build, "SITE_URL", "https://stadiulazi.ro")
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    report, case = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    regulations = run.regulation_reports(_reg_bulk(raw, {"32019R0317": brief, "32023R1114": brief}), DAY, {})
    record = run.state_record(_state_bulk(raw), DAY, [report], regulations)
    site = build.build_site([report], glossary, {}, _sanctions(case), regulations=regulations, state=record)

    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    listed = [e.text for e in ElementTree.parse(site / "sitemap.xml").getroot().findall("s:url/s:loc", ns)]
    assert len(listed) == len(set(listed)) and listed[0] == "https://stadiulazi.ro/"
    celex = report.directive.celex
    for path in ("registru/", "regulamente/", "proceduri/", "sanctiuni/", "infografice/", "metodologie/", "presa/",
                 f"directiva/{celex}/", "regulament/32019R0317/"):
        assert f"https://stadiulazi.ro/{path}" in listed, path

    pages = sorted(site.rglob("*.html"))
    assert len(pages) >= 15
    for page in pages:
        html = page.read_text()
        canonical = re.findall(r'<link rel="canonical" href="([^"]*)">', html)
        if page.name == "index.html":
            assert canonical == [build.page_url(site, page)] and canonical[0] in listed, page
            assert '<meta name="robots"' not in html, page
        else:  # planșele de imagine și 404.html
            assert canonical == [] and html.count('<meta name="robots" content="noindex">') == 1, page
    assert len(listed) == sum(p.name == "index.html" for p in pages)

    robots = (site / "robots.txt").read_text()
    assert robots.splitlines()[-1] == "Sitemap: https://stadiulazi.ro/sitemap.xml"
    assert "Disallow" not in robots
    assert robots.splitlines()[:3] == ["User-agent: *", "Content-Signal: search=yes, ai-input=yes, ai-train=yes", "Allow: /"]


def test_structured_data(raw, statuses, tmp_path, monkeypatch):
    """JSON-LD: un singur bloc, JSON valid, pe prima pagină (WebSite) și pe fiecare pagină cu date deschise (Dataset);
    fiecare Dataset are numele și descrierea paginii (cu fraza despre fișiere), licența și fișiere care există;
    fișele au calea din meniu spre pagini din sitemap. Planșele și celelalte pagini nu au bloc."""
    from html import unescape

    from pipeline import run

    monkeypatch.setattr(build, "SITE_URL", "https://stadiulazi.ro")
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    report, case = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    regulations = run.regulation_reports(_reg_bulk(raw, {"32019R0317": brief, "32023R1114": brief}), DAY, {})
    record = run.state_record(_state_bulk(raw), DAY, [report], regulations)
    site = build.build_site([report], glossary, {}, _sanctions(case), regulations=regulations, state=record)
    listed = set(re.findall(r"<loc>([^<]*)</loc>", (site / "sitemap.xml").read_text()))
    celex = report.directive.celex

    def graph(path: str) -> tuple[list[dict], str]:
        html = (site / path).read_text()
        blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        if not blocks:
            return [], html
        assert len(blocks) == 1 and "</" not in blocks[0], path
        data = json.loads(blocks[0])
        assert data["@context"] == "https://schema.org"
        return data["@graph"], html

    with_data = {"registru/index.html": 1, "regulamente/index.html": 2, "proceduri/index.html": 1,
                 f"directiva/{celex}/index.html": 2, "regulament/32019R0317/index.html": 2}
    for path, n_files in with_data.items():
        nodes, html = graph(path)
        (ds,) = [n for n in nodes if n["@type"] == "Dataset"]
        title = unescape(re.search(r"<title>(.*) – Stadiu la zi</title>", html).group(1))
        description = unescape(re.search(r'<meta name="description" content="([^"]*)">', html).group(1))
        if path.startswith(("directiva/", "regulament/")):
            # pe fișe, Dataset-ul păstrează rezumatul întreg; meta description e forma scurtă
            assert ds["name"] == title and ". Date deschise:" in ds["description"], path
            assert not ds["description"].startswith(description.rstrip(".")) and len(description) <= build.DESCRIPTION_MAX, path
        else:
            assert ds["name"] == title and ds["description"].startswith(" ".join(description.split()).rstrip(".") + ". Date deschise:"), path
        assert 50 <= len(ds["description"]) <= 5000 and ds["url"] in listed, path
        assert ds["license"] == "https://creativecommons.org/licenses/by/4.0/" and ds["isAccessibleForFree"] is True
        assert ds["creator"]["name"] == "Stadiu la zi" and "dateModified" not in ds  # îl pune finalizarea din deploy (indexare.py)
        assert len(ds["distribution"]) == n_files, path
        if n_files == 2 and path.count("/") == 2:  # fișele: CSV-ul și JSON-ul actului, fiecare cu tipul lui
            base = ds["url"].replace("https://stadiulazi.ro/", "https://stadiulazi.ro/date/").replace("directiva/", "")
            base = base.replace("regulament/", "regulamente/").rstrip("/")
            assert {(f["contentUrl"], f["encodingFormat"]) for f in ds["distribution"]} == {
                (f"{base}.csv", "text/csv"), (f"{base}.json", "application/json")}, path
        for f in ds["distribution"]:
            assert f["contentUrl"].startswith("https://stadiulazi.ro/date/"), path
            assert (site / f["contentUrl"].removeprefix("https://stadiulazi.ro/")).is_file(), f
            assert f["encodingFormat"] in ("text/csv", "application/json")
        if path.count("/") == 2:  # fișele
            (crumbs,) = [n for n in nodes if n["@type"] == "BreadcrumbList"]
            items = crumbs["itemListElement"]
            assert [i["position"] for i in items] == [1, 2, 3] and items[0]["item"] == "https://stadiulazi.ro/"
            assert all(i["item"] in listed for i in items) and items[-1]["item"] == ds["url"]
            assert ds["about"]["@type"] == "Legislation" and ds["about"]["url"].startswith("http")

    reg = next(r for r in regulations if r.regulation.celex == "32019R0317")
    no_eli = reg.model_copy(update={"regulation": reg.regulation.model_copy(update={"eli": None, "adopted": None})})
    law = build.regulation_ld(no_eli)[1]["about"]
    assert law["url"] == "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32019R0317"
    assert law["legislationIdentifier"] == "CELEX:32019R0317" and "legislationDate" not in law
    assert "regulamente UE" in build.regulation_ld(reg)[1]["keywords"]

    # fișa păstrează în Dataset rezumatul întreg, cu „&” și ghilimele, urmat de fraza despre fișiere
    whole = 'Prima frază, despre „piețe” & "servicii". A doua frază, cea de la sfârșit.'
    src = [Source(label="EUR-Lex", url="https://eur-lex.europa.eu/x", retrieved=DAY)]
    report.directive.summary = Summary(text=whole, checked=DAY, sources=src)
    page = build._env().get_template("directive.html").render(
        root="../../", ld=build.directive_ld(report), romania=None, personal=None, **build._context(report, glossary, {}))
    (block,) = re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)
    (ds,) = [n for n in json.loads(block)["@graph"] if n["@type"] == "Dataset"]
    assert ds["description"] == whole + " Date deschise: pentru fiecare dintre cele 27 de state, stadiul procedurii " \
        "Comisiei, măsurile naționale notificate și sursele, în CSV și JSON."
    assert "A doua frază" not in page.split('<meta name="description" content="', 1)[1].split('">', 1)[0]

    nodes, _ = graph("index.html")
    assert {n["@type"] for n in nodes} == {"WebSite", "Organization"}
    assert next(n for n in nodes if n["@type"] == "WebSite")["name"] == "Stadiu la zi"
    for path in ("metodologie/index.html", "presa/index.html", "sanctiuni/index.html", "404.html",
                 f"directiva/{celex}/infografic.html"):
        assert graph(path)[0] == [], path


def test_structured_data_survives_hostile_titles():
    """Un titlu cu „&”, ghilimele și „</script>” nu poate închide blocul JSON-LD și ajunge exact în JSON; descrierea
    primește punct numai dacă nu se termină cu unul (și după ghilimele), iar o descriere goală doar fraza fixă."""
    from markupsafe import escape as html_escape

    env = build._env()
    page = env.from_string(
        '{% extends "base.html" %}{% block title %}{{ t }}{% endblock %}{% block description %}{{ d }}{% endblock %}')
    hostile = 'A & „B” "C" </script><b>x</b> <!--'
    graph = build.register_ld()
    html = page.render(root="", t=hostile, d="Text.”", ld=graph)
    assert html.count('<script type="application/ld+json">') == 1 and html.count("</head>") == 1
    block = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1)
    (ds,) = json.loads(block)["@graph"]
    assert ds["name"] == hostile and ds["description"].startswith("Text.” Date deschise:")
    assert json.loads(str(build.ld_json(graph, html_escape("T"), "")))["@graph"][0]["description"].startswith("Date deschise:")
    assert "@graph" not in page.render(root="", t="T", d="D", ld=[])
    for end in ("!", "?", "…", "»", ")"):
        desc = json.loads(str(build.ld_json(graph, "T", "Text" + end)))["@graph"][0]["description"]
        assert desc.startswith("Text" + end + ("." if end in "»)" else "") + " Date deschise:"), end
    long = json.loads(str(build.ld_json(graph, "T", "cuvânt " * 1000)))["@graph"][0]["description"]
    assert len(long) <= 5000 and "… Date deschise:" in long and long.endswith("în CSV.")

    law = build._ld_legislation("Directive X", "31990L0001", "directive", "https://e", None, True)
    assert law["inLanguage"] == "en" and "legislationDate" not in law
    assert build.state_ld()[0]["spatialCoverage"]["name"] == "România"


def test_indexing_escapes_addresses(tmp_path, monkeypatch):
    """Un SITE_URL cu „&” (valid într-o cale) dă tot un sitemap.xml corect și un canonical citit exact ca adresa."""
    from html.parser import HTMLParser
    from xml.etree import ElementTree

    base = "https://example.org/legi&copy;"
    monkeypatch.setattr(build, "SITE_URL", base)
    (tmp_path / "directiva" / "X").mkdir(parents=True)
    (tmp_path / "index.html").write_text("<html><head></head></html>")
    (tmp_path / "directiva" / "X" / "index.html").write_text("<html><head></head></html>")
    assert build.write_indexing(tmp_path) == [f"{base}/", f"{base}/directiva/X/"]

    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    listed = [e.text for e in ElementTree.parse(tmp_path / "sitemap.xml").getroot().findall("s:url/s:loc", ns)]
    assert listed == [f"{base}/", f"{base}/directiva/X/"]

    class Canonical(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag == "link" and ("rel", "canonical") in attrs:
                self.href = dict(attrs)["href"]

    parser = Canonical()
    parser.feed((tmp_path / "directiva" / "X" / "index.html").read_text())
    assert parser.href == f"{base}/directiva/X/"


def test_acronyms_file_is_valid_and_sourced():
    """content/acronyms.yaml: fiecare acronim apare în citatul din sursa lui, are cel puțin doi recenzenți și o
    sursă cu adresă; o directivă apare o singură dată."""
    acronyms = content.load_acronyms(CONTENT / "acronyms.yaml")
    assert len(acronyms) >= 9 and acronyms["32022L2555"].text == "NIS 2"
    for celex, a in acronyms.items():
        assert re.fullmatch(r"3\d{4}L\d{4}", celex) and content._whole_word_in(a.text, a.quote), celex
        assert len({unicodedata.normalize("NFC", r).casefold() for r in a.reviewers}) >= 2, celex


def test_whole_acronym_accepts_equivalent_unicode_forms_and_edges():
    assert content._whole_word_in("\u0218A", "(S\u0326A)") and content._whole_word_in("DAC7", "DAC7")
    assert content._whole_word_in("anti-SLAPP", "Directiva anti-SLAPP adoptată") and content._whole_word_in("DAC7", "DAC70 și DAC7")
    assert not content._whole_word_in("DAC7", "漢DAC7") and not content._whole_word_in("DAC7", "DAC7٣")
    assert content._whole_word_in("A/A", "anti-A/A/A")  # a doua apariție, suprapusă, e întreagă
    assert not content._whole_word_in("DAC7", "anti\u00adDAC7") and not content._whole_word_in("DAC7", "DAC7\u200d")
    assert not content._whole_word_in("", "( )")


@pytest.mark.parametrize("reviewers, quote", [
    (["Ana", "Ana"], "(DAC7)"), (["Ana", " "], "(DAC7)"), (["Ana"], "(DAC7)"), (["Ana", "Bogdan"], "Directiva DAC70"),
    (["GPT-6.2 Astra", "gpt-6.2 astra"], "(DAC7)"), ("Ana, Bogdan", "(DAC7)"),
    (["Ștefănescu", "ȘTEFĂNESCU"], "(DAC7)"), (["\u0218erban", "S\u0326erban"], "(DAC7)"),
    (["Ana", "Bogdan"], "anti-DAC7"), (["Ana", "Bogdan"], "anti\u2011DAC7"), (["Ana", "Bogdan"], "anti\u2010DAC7"),
    (["Ana", "Bogdan"], "\u0219DAC7"), (["Ana", "Bogdan"], "s\u0326DAC7"),
    (["Ana", "Bogdan"], "DAC7\u0301"), (["Ana", "Bogdan"], "DAC7\u1ab0"),
])
def test_acronym_needs_two_distinct_reviewers_and_the_whole_acronym_in_the_quote(tmp_path, reviewers, quote):
    entry = {"celex": "32021L0514", "acronym": "DAC7", "checked": DAY, "reviewers": reviewers, "quote": quote,
             "sources": [{"label": "ANAF", "url": "https://www.anaf.ro/"}]}
    (tmp_path / "a.yaml").write_text(yaml.safe_dump([entry]))
    with pytest.raises(ValueError):
        content.load_acronyms(tmp_path / "a.yaml")
    entry.update(reviewers=["Ana", "Bogdan"], quote="(DAC7)")
    (tmp_path / "a.yaml").write_text(yaml.safe_dump([entry]))
    assert content.load_acronyms(tmp_path / "a.yaml")["32021L0514"].reviewers == ["Ana", "Bogdan"]


def test_directive_title_puts_number_acronym_and_romania_first():
    """<title>-ul fișei: numărul, acronimul verificat sau numele scurt și România; un nume scurt prea lung cade."""
    from pipeline.models import Acronym

    class D:
        number, short_name_ro, acronym, title_in_english = "2023/2225", "Creditele de consum", None, False
        celex, title_ro = "32023L2225", "Directiva (UE) 2023/2225 a Parlamentului European și a Consiliului din 18 octombrie 2023"

    assert build.directive_title(D()) == "Directiva (UE) 2023/2225 în România – Creditele de consum"
    D.title_in_english = True  # numele scurt vine din titlul englezesc; nu intră într-un titlu românesc
    assert build.directive_title(D()) == "Directiva (UE) 2023/2225 – transpunere în România"
    D.title_in_english = False
    D.short_name_ro = "Cerințele de raportare în domeniul produselor și ingredientelor alimentare"
    assert build.directive_title(D()) == "Directiva (UE) 2023/2225 – transpunere în România"
    D.number, D.acronym = "2022/2555", Acronym(text="NIS 2", checked=DAY, reviewers=["a", "b"], quote="(Directiva NIS 2)",
                                              sources=[{"label": "EUR-Lex", "url": "https://eur-lex.europa.eu/", "retrieved": DAY}])
    D.celex, D.title_ro = "32022L2555", "Directiva (UE) 2022/2555 a Parlamentului European și a Consiliului din 14 decembrie 2022"
    assert build.directive_title(D()) == "Directiva (UE) 2022/2555 (NIS 2) – transpunere în România"
    # ce nu încape în TITLE_MAX cade pe rând: „transpunere”, apoi „în România”; niciun titlu peste plafon
    D.title_ro = "Directiva de punere în aplicare (UE) 2022/2555 a Comisiei"
    assert build.directive_title(D()) == "Directiva de punere în aplicare (UE) 2022/2555 (NIS 2)"
    D.acronym = D.acronym.model_copy(update={"text": "ACRONIM FOARTE LUNG"})  # ultima variantă: numărul singur
    assert build.directive_title(D()) == "Directiva de punere în aplicare (UE) 2022/2555"
    D.acronym = None
    assert build.directive_title(D()) == "Directiva de punere în aplicare (UE) 2022/2555 în România"


def test_official_number_takes_only_attested_forms():
    """Numărul oficial: din titlul românesc (și pentru actele delegate și de punere în aplicare), din titlul englezesc
    cu sufixul românesc, CEE pentru directivele de până în 1992 fără număr în titlu, altfel numărul neutru."""
    def d(celex, number, title, english=False):
        return type("D", (), {"celex": celex, "number": number, "title_ro": title, "title_in_english": english})()

    assert build.official_number(d("31992L0043", "1992/43", "Directiva 92/43/CEE a Consiliului din 21 mai 1992")) == "Directiva 92/43/CEE"
    assert build.official_number(d("32004L0038", "2004/38", "Directiva 2004/38/CE a Parlamentului European")) == "Directiva 2004/38/CE"
    assert build.official_number(d("32023L1437", "2023/1437", "Directiva delegată (UE)\u00a02023/1437 a Comisiei")) == "Directiva delegată (UE) 2023/1437"
    assert build.official_number(d("32024L2963", "2024/2963", "Directiva de punere în aplicare (UE) 2024/2963 a Comisiei")) == \
        "Directiva de punere în aplicare (UE) 2024/2963"
    # titlul numai în engleză: EEC devine CEE, iar o directivă din iunie 1993 rămâne CEE (nu CE, cum ar fi ghicit anul)
    assert build.official_number(d("31993L0037", "1993/37", "Council Directive 93/37/EEC of 14 June 1993", True)) == "Directiva 93/37/CEE"
    assert build.official_number(d("31977L0249", "1977/249", "Directiva Consiliului din 22 martie 1977 de facilitare")) == "Directiva 77/249/CEE"
    # titlul englezesc al unui act care modifică altul: numai propriul număr, nu al actului modificat
    assert build.official_number(d("32023L1437", "2023/1437", "Commission Delegated Directive (EU) 2023/1437 amending "
                                   "Directive 2000/53/EC", True)) == "Directiva 2023/1437"
    # o directivă veche fără număr în titlu și neverificată (aici una Euratom) nu primește un sufix ghicit
    assert build.official_number(d("31989L0618", "1989/618", "Directiva Consiliului din 27 noiembrie 1989")) == "Directiva 1989/618"
    # fără formă atestată: numărul neutru, fără sufix ghicit
    assert build.official_number(d("31995L0046", "1995/46", "Directiva Consiliului din 24 octombrie 1995")) == "Directiva 1995/46"
    assert build.official_short(d("32023L1437", "2023/1437", "Directiva delegată (UE) 2023/1437 a Comisiei")) == "delegată (UE) 2023/1437"


def test_regulation_title_and_short_descriptions():
    """Fișa regulamentului: numărul oficial în română și subiectul tăiat la REG_TITLE_MAX."""
    g = type("G", (), {"official_ro": "Regulation No 31 (EEC), 11 (EAEC)", "title_in_english": True,
                       "short_name_ro": "EEC/EAEC Council: Regulation No 31 (EEC)"})()
    assert build.regulation_title(g) == "Regulamentul nr. 31 (CEE), 11 (CEEA)"
    g.official_ro, g.title_in_english = "Regulamentul de Punere în Aplicare (UE) 2023/605", False
    g.short_name_ro = "Autorizarea oleatului de etil, a nona-2,6-dien-1-olului și a altor substanțe ca aditivi în furaje"
    title = build.regulation_title(g)
    assert title.startswith("Regulamentul de punere în aplicare (UE) 2023/605 – Autorizarea") and title.endswith("…")
    assert len(title) <= build.REG_TITLE_MAX
    assert build.shorten("Creditele de consum", 40) == "Creditele de consum" and build.shorten("unu doi trei", 9) == "unu doi…"
    assert build._sentence("Creditele de consum", 5) == "" and build._sentence("Creditele de consum", 40) == "Creditele de consum."
    assert build.genitive_lower("Directiva delegată (UE) 2023/1437") == "directivei delegate (UE) 2023/1437"
    assert build.genitive_lower("Directiva 92/43/CEE") == "directivei 92/43/CEE"


def test_acronym_shows_on_the_directive_page_and_in_the_register(raw, statuses, tmp_path, monkeypatch):
    """Acronimul apare după număr pe fișă și în pagina Directive, în <title>, cu sursa lui printre surse, și intră în
    căutarea Registrului și în forma lipită („nis2”)."""
    from pipeline import run
    from pipeline.models import Acronym

    monkeypatch.setattr(build, "SITE_URL", "https://stadiulazi.ro")
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    report, case = _sanctions_report(raw, statuses)
    report.directive.acronym = Acronym(
        text="NIS 2", checked=DAY, reviewers=["Fable 5.2", "GPT-6.2 Astra"], quote="(Directiva NIS 2)",
        sources=[{"label": "EUR-Lex, titlul oficial", "url": "https://eur-lex.europa.eu/acronim", "retrieved": DAY}])
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    site = build.build_site([report], glossary, {}, _sanctions(case))
    d = report.directive
    page = (site / "directiva" / d.celex / "index.html").read_text()
    assert f"<title>{build.official_number(d)} (NIS 2) – transpunere în România – Stadiu la zi</title>" in page
    assert f'<p class="num-line">{build.official_number(d)} (NIS 2)' in page
    desc = build.directive_description(report)
    assert f'<meta name="description" content="{escape(desc)}">' in page and len(desc) <= build.DESCRIPTION_MAX
    assert desc.startswith(f"{build.official_number(d)} (NIS 2) – ") and "Stadiul României: „" in desc
    # numărul lung, un acronim lung și stadiul cel mai lung: acronimul cade, descrierea rămâne sub plafon
    from pipeline.models import Stage as St
    long = report.model_copy(deep=True)
    long.directive.title_ro = "Directiva de punere în aplicare (UE) 2022/2555 a Comisiei"
    long.directive.acronym = long.directive.acronym.model_copy(update={"text": "ACRONIM FOARTE LUNG"})
    ro_long = next(s for s in long.statuses if s.country == "RO")
    ro_long.stage, ro_long.stage_label_ro = St.fines, "Procedură de sancționare (art. 260 alin. (2) TFUE)"
    assert len(build.directive_description(long)) <= build.DESCRIPTION_MAX
    assert 'href="https://eur-lex.europa.eu/acronim">EUR-Lex, titlul oficial</a><small>Sursa acronimului NIS 2' in page
    register = (site / "registru" / "index.html").read_text()
    assert f'<span class="code">{build.official_short(d)}</span> (NIS 2)' in register
    q = re.search(r'data-q="([^"]*)"', register).group(1)
    assert "nis 2" in q and "nis2" in q
    assert "<title>Transpunerea directivelor UE în România – Stadiu la zi</title>" in register


def test_card_page_keeps_the_layout_chosen_at_render(tmp_path):
    # Pagina cardului (arătată pe site într-un cadru) primește așezarea măsurată la randare, ca PNG-ul.
    from pipeline.images import _keep_fit
    page = tmp_path / "infografic.html"
    page.write_text('<div class="board card dense" role="img"><h1 style="font-size:16px" data-sizes="54 46" lang="en">A &amp; B</h1></div>')
    _keep_fit(page, {"board": "board card dense wide", "px": 28, "text": "A & B <x> …"})
    assert page.read_text() == ('<div class="board card dense wide" role="img"><h1 style="font-size:28px" data-sizes="54 46" lang="en">'
                                "A &amp; B &lt;x&gt; …</h1></div>")
    page.write_text("<div class=\"board\"></div>")
    with pytest.raises(ValueError):
        _keep_fit(page, {"board": "board card", "px": 28, "text": "x"})


def test_the_update_page_and_the_links_to_it(raw, statuses, tmp_path, monkeypatch):
    """Pagina „Cum se actualizează” (D-010): tabelele și forma lor îngustă au aceleași rânduri; legătura din subsol
    este pe fiecare pagină, cu aria-current numai pe pagina ei; ancorele spre care trimit Metodologia și Presa
    există; pagina nu numește modele, declanșatorul sau orele rezervelor."""
    from pipeline import run

    monkeypatch.setattr(build, "SITE_URL", "https://stadiulazi.ro")
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    report, case = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    site = build.build_site([report], glossary, {}, _sanctions(case))

    page = (site / "cum-se-actualizeaza" / "index.html").read_text()
    for cls, n in (("update-schedule", 4), ("update-sources", 7)):
        table = re.search(rf'<div class="table-wrap update-wide {cls}">(.*?)</table>', page, re.S).group(1)
        narrow = re.search(rf'<ul class="update-records update-narrow {cls}"[^>]*>(.*?)</ul>', page, re.S).group(1)
        rows = re.findall(r'<th scope="row">(.*?)</th>', table)
        assert len(rows) == n and rows == re.findall(r"<h3>(.*?)</h3>", narrow), cls
        assert re.findall(r"<td>(.*?)</td>", table, re.S) == re.findall(r"<dd>(.*?)</dd>", narrow, re.S)
    ids = set(re.findall(r'<h2 id="([^"]+)" tabindex="-1"', page))
    assert {"pe-scurt", "o-zi-obisnuita", "surse", "drumul-datelor", "manual", "verificari", "cand-ceva-nu-merge"} <= ids
    for anchor in re.findall(r'cum-se-actualizeaza/#([\w-]+)', (site / "metodologie" / "index.html").read_text()):
        assert anchor in ids, anchor
    text = re.sub(r"<[^>]+>", " ", page).lower()
    for word in ("fable", "astra", "codex", "gemini", "claude", "gpt", "declanșator", "worker", "11:47", "12:47", "14:47 utc", "10:25 utc"):
        assert word not in text, word

    link = re.compile(r'<p class="footer-update"><a href="([^"]*)cum-se-actualizeaza/"( aria-current="page")?>')
    for html in sorted(site.rglob("*.html")):
        found = link.findall(html.read_text())
        if '<footer class="site-footer">' not in html.read_text():
            continue  # planșele imaginilor de distribuit nu au subsol
        assert len(found) == 1, html
        assert bool(found[0][1]) == (html.parent.name == "cum-se-actualizeaza"), html
    assert link.search((site / "404.html").read_text()).group(1) == "/"


def test_a_paragraph_about_romania_needs_two_different_reviewers(tmp_path):
    from pipeline import romania

    entry = {"celex": "32024L0825", "text": "Unu. Doi.", "fingerprint": "0123456789abcdef", "checked": "2026-12-01"}
    for reviewers in (["Fable 5.2"], ["Fable 5.2", "fable 5.2"]):
        (tmp_path / "ro.yaml").write_text(yaml.safe_dump([{**entry, "reviewers": reviewers}], allow_unicode=True))
        with pytest.raises(ValueError, match="doi recenzenți diferiți"):
            romania.load(tmp_path / "ro.yaml")
    (tmp_path / "ro.yaml").write_text(yaml.safe_dump([{**entry, "reviewers": ["Fable 5.2", "GPT-6.2 Astra"]}]))
    assert romania.load(tmp_path / "ro.yaml")["32024L0825"]["reviewers"] == ["Fable 5.2", "GPT-6.2 Astra"]


def test_the_privacy_page_and_the_links_to_it(raw, statuses, tmp_path, monkeypatch):
    """Nota de confidențialitate (2026-12-05): pagina există, cu titlul și adresa de contact, iar fiecare pagină cu
    subsol (inclusiv prima pagină și 404) trimite o dată la ea, cu aria-current numai pe pagina ei."""
    from pipeline import run

    monkeypatch.setattr(build, "SITE_URL", "https://stadiulazi.ro")
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    report, case = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    site = build.build_site([report], glossary, {}, _sanctions(case))

    page = (site / "confidentialitate" / "index.html").read_text()
    assert "<title>Confidențialitate: ce date ajung la noi și ce facem cu ele – Stadiu la zi</title>" in page
    assert '<h1>Confidențialitate</h1>' in page and 'href="mailto:contact@stadiulazi.ro"' in page
    assert (site / "confidentialitate" / "index.md").exists()
    assert "https://stadiulazi.ro/confidentialitate/" in (site / "sitemap.xml").read_text()

    # Fiecare subsol are exact o legătură spre nota, care duce chiar la /confidentialitate/ de la adresa paginii.
    link = re.compile(r'<a href="([^"]*)"( aria-current="page")?>Confidențialitate</a>')
    for html in sorted(site.rglob("*.html")):
        text = html.read_text()
        if '<footer class="site-footer">' not in text:
            continue  # planșele imaginilor de distribuit nu au subsol
        footer = text.split('<footer class="site-footer">', 1)[1].split("</footer>", 1)[0]
        found = link.findall(footer)
        assert len(found) == 1, html
        href, current = found[0]
        page_url = "https://stadiulazi.ro/" + html.relative_to(site).as_posix()
        assert urljoin(page_url, href) == "https://stadiulazi.ro/confidentialitate/", (html, href)
        assert bool(current) == (html.parent.name == "confidentialitate"), html
    not_found = (site / "404.html").read_text().split('<footer class="site-footer">', 1)[1].split("</footer>", 1)[0]
    assert link.findall(not_found) == [("/confidentialitate/", "")]  # servită la orice adâncime


def test_every_footer_has_one_note_about_ai(raw, statuses, tmp_path, monkeypatch):
    """Fișa D-019 (varianta A): fiecare subsol, inclusiv al primei pagini și al paginii 404, are o singură notă
    generală despre AI, în afara <nav>, cu legătura spre /metodologie/#ai, iar nota ajunge și în varianta Markdown."""
    from pipeline import run

    monkeypatch.setattr(build, "SITE_URL", "https://stadiulazi.ro")
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    report, case = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    site = build.build_site([report], glossary, {}, _sanctions(case))

    note = re.compile(r'<p class="footer-ai footer-ai--rind"><span>Scriem unele texte cu ajutorul AI\. Ele și datele '
                      r'preluate automat pot avea erori\. Verifică întotdeauna textele oficiale\.</span> '
                      r'<a class="footer-ai-link" href="([^"]*)">Cum folosim AI și unde verifici</a></p>')
    pages = 0
    for html in sorted(site.rglob("*.html")):
        text = html.read_text()
        if '<footer class="site-footer">' not in text:
            assert "footer-ai" not in text, html  # planșele imaginilor de distribuit nu au subsol, deci nici notă
            continue
        footer = text.split('<footer class="site-footer">', 1)[1].split("</footer>", 1)[0]
        found = note.findall(footer)
        assert len(found) == 1 and len(note.findall(text)) == 1, html
        assert "footer-ai" not in "".join(re.findall(r"<nav.*?</nav>", footer, re.S)), html
        page_url = "https://stadiulazi.ro/" + html.relative_to(site).as_posix()
        assert urljoin(page_url, found[0]) == "https://stadiulazi.ro/metodologie/#ai", (html, found[0])
        pages += 1
    assert pages > 5
    assert note.search((site / "404.html").read_text()).group(1) == "/metodologie/#ai"  # servită la orice adâncime
    method = (site / "metodologie" / "index.html").read_text()
    assert method.count('<h2 id="ai" tabindex="-1">Cum folosim AI și unde verifici</h2>') == 1
    assert '<li><a href="#ai">Cum folosim AI și unde verifici</a></li>' in method
    assert "Ce fac modelele AI pe acest site" not in method  # mutat în secțiunea #ai, fără dublură
    for md in ((site / "index.md"), (site / "metodologie" / "index.md")):
        assert "[Cum folosim AI și unde verifici](https://stadiulazi.ro/metodologie/#ai)" in md.read_text(), md


def test_home_page_renders_without_an_edition(raw, statuses):
    """Fișa D-010: fără ediție (`edition` None), prima pagină se randează întreagă, cu legătura din subsol."""
    report, _ = _sanctions_report(raw, statuses)
    env = build._env()
    context = {**build.home_context([report], {}), "edition": None}
    html = env.get_template("index.html").render(root="", sanctions=None, ld=build.home_ld(), **context)
    assert 'cum-se-actualizeaza/">Cum se actualizează</a>' in html and "Date la" not in html.split('class="site-footer"')[1]


def test_lead_title_length_steps_at_the_boundaries():
    # D-011 (varianta A): cinci trepte, 1–64, 65–100, 101–150, 151–220 și 221+ caractere.
    for n, step in [(1, "short"), (39, "short"), (64, "short"), (65, "medium"), (100, "medium"), (101, "long"),
                    (150, "long"), (151, "extra-long"), (176, "extra-long"), (220, "extra-long"), (221, "very-long"),
                    (350, "very-long")]:
        assert build.lead_title_length("a" * n) == step, n
    # Numărat în NFC: „ș” scris descompus (s + virgulă dedesubt) este un singur caracter.
    decomposed = "ș" * 64
    assert len(decomposed) == 128 and build.lead_title_length(decomposed) == "short"
    assert build.lead_title_length("ș" * 65) == "medium"
    # Spațiile de la capete nu se numără; o secvență internă de spații (și spațiul neîntreruptibil) contează ca unul.
    assert build.lead_title_length("  " + "a" * 64 + "\n ") == "short"
    assert build.lead_title_length("a" * 32 + "  \t " + "a" * 31) == "short"
    assert build.lead_title_length("a" * 32 + "   " + "a" * 32) == "medium"


def test_home_lead_title_is_whole_with_its_length_step(raw, statuses):
    # D-011: H1 poartă treapta (data-length) și titlul întreg, neschimbat; de la 101 caractere articolul are
    # has-long-title. Treapta este a titlului ales, calculată în home_context.
    report = _home_report(raw, statuses)
    ctx = build.home_context([report], {})
    assert ctx["lead_length"] == build.lead_title_length(ctx["lead"]["name"])
    env = build._env()
    for n, step in [(64, "short"), (65, "medium"), (100, "medium"), (101, "long"), (150, "long"), (151, "extra-long"),
                    (220, "extra-long"), (221, "very-long"), (350, "very-long")]:
        name = ("Structurile de acțiuni cu drepturi de vot multiple și tranzacționare " * 6)[:n - 1] + "ș"
        assert len(name) == n and build.lead_title_length(name) == step
        lead = _deadline_lead(name=name)
        story = _lead_story(env, {**ctx, "lead_length": build.lead_title_length(name)}, lead_kind="deadline", lead=lead)
        assert f'<h2 id="titlu" data-length="{step}">{name}</h2>' in story, n
        assert ("has-long-title" in story.split(">", 1)[0]) == (n >= 101), n
    # Titlul se scrie neschimbat, escapat: „&”, „<” și spațiile duble rămân, deși numărătoarea le comprimă.
    odd = "Taxe & accize <test>  pe  " + "a" * 40
    story = _lead_story(env, {**ctx, "lead_length": build.lead_title_length(odd)}, lead_kind="deadline", lead=_deadline_lead(name=odd))
    assert f'<h2 id="titlu" data-length="short">{escape(odd)}</h2>' in story and len(odd) == 66
    # Prezentarea (fără articol ales) nu are treaptă.
    overview = env.get_template("index.html").render(root="", sanctions=None, **{
        **ctx, "lead_kind": "overview", "lead": None, "lead_length": None})
    assert '<h2 id="titlu">Unde este România în raport cu directivele UE?</h2>' in overview
    assert "data-length" not in overview and "has-long-title" not in overview


def test_home_lead_title_steps_in_every_width_block():
    # D-011: fiecare treaptă de la 65 de caractere are corpul ei la 1200+ (regula de bază), la 821–1199, la 646–820 și
    # până la 645 px; excepția D-004 a deciziei ține pe telefon numai până la 100 de caractere.
    css = (Path(build.__file__).parent.parent / "static" / "buletin.css").read_text()
    sizes = {"medium": ["3.125rem", "2.625rem", "1.875rem", "1.75rem"], "long": ["2.75rem", "2.25rem", "1.5625rem", "1.5rem"],
             "extra-long": ["2.375rem", "2rem", "1.5rem", "1.3125rem"], "very-long": ["1.875rem", "1.5625rem", "1.3125rem", "1.25rem"]}
    measures = {"medium": "27ch", "long": "33ch", "extra-long": "40ch", "very-long": "52ch"}
    blocks = [css.split("@media (max-width: 1199px) {", 1)[1].split("\n}\n", 1)[0]]
    for q in ("@media (max-width: 820px) {", "@media (max-width: 645px) {"):
        # Blocul din secțiunea primei pagini: cel care conține regulile titlului.
        blocks.append(next(b.split("\n}\n", 1)[0] for b in css.split(q)[1:] if ".home .lead-story h2 {" in b.split("\n}\n", 1)[0]))
    base = css.split("@media (max-width: 1199px) {", 1)[0]
    for step, (big, *rest) in sizes.items():
        assert f'.home .lead-story h2[data-length="{step}"] {{ font-size: {big}; max-width: {measures[step]}; }}' in base, step
        for block, size in zip(blocks, rest):
            assert f'.home .lead-story h2[data-length="{step}"] {{ font-size: {size}; }}' in block, (step, size)
    # Ordinea contează (specificitate egală): 1199, apoi 820, apoi 645 px, ca fiecare interval mai îngust să câștige.
    assert css.index(blocks[0]) < css.index(blocks[1]) < css.index(blocks[2])
    assert ('.home .lead-story h2:is([data-length="medium"], [data-length="long"], [data-length="extra-long"], '
            '[data-length="very-long"]) { line-height: 1.08; letter-spacing: -.025em; }') in base
    phone = blocks[2]
    assert '.home .lead-story.is-decision h2:is([data-length="short"], [data-length="medium"])' in phone
    assert ".home .lead-story.is-decision h2 {" not in css
    for rule in (".lead-summary { margin-top: .375rem; line-height: 1.35; }", ".lead-links { margin-top: .4rem; }"):
        assert f".home .lead-story.has-long-title {rule}" in phone, rule


def test_home_long_lead_title_end_to_end_from_the_data(raw, statuses):
    # D-011: treapta se calculează din numele articolului ales, în home_context, și ajunge în H1 prin render_home,
    # atât pentru un termen, cât și pentru o decizie (care de la 101 caractere urmează treptele și pe telefon).
    report = _home_report(raw, statuses)
    env = build._env()
    name = ("Structurile de acțiuni cu drepturi de vot multiple și tranzacționare " * 3)[:150] + "ș"
    d = report.directive.model_copy(update={"short_name_ro": name})
    r = report.model_copy(update={"directive": d, "retrieved": d.main_deadline - timedelta(days=10)})
    ctx = build.home_context([r], {})
    assert ctx["lead_kind"] == "deadline" and ctx["lead"]["name"] == name and ctx["lead_length"] == "extra-long"
    story = build.render_home(env, [r], {}).split('<article class="lead-story', 1)[1].split("</article>", 1)[0]
    assert story.startswith(' has-long-title"') and f'<h2 id="titlu" data-length="extra-long">{name}</h2>' in story
    r = report.model_copy(update={"directive": d})
    ctx = build.home_context([r], {})
    assert ctx["lead_kind"] == "decision" and ctx["lead_length"] == "extra-long"
    story = build.render_home(env, [r], {}).split('<article class="lead-story', 1)[1].split("</article>", 1)[0]
    assert story.startswith(' is-decision has-long-title"') and f'data-length="extra-long">{name}</h2>' in story


def _meta(celex: str, eli: bool = True) -> dict:
    cdm = "http://publications.europa.eu/ontology/cdm#"
    rows = [{"p": cdm + "directive_date_transposition", "o": "2028-07-02"}]
    if eli:
        rows.append({"p": cdm + "resource_legal_eli", "o": f"http://data.europa.eu/eli/dir/{celex[1:5]}/{int(celex[6:])}/oj"})
    return {"cellar_directive": _sparql(rows)}


def test_directive_without_cellar_metadata_is_not_built_from_partial_data(tmp_path, monkeypatch):
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    # 2026-12-04: SPARQL nu mai întorcea metadatele lui 32026L1472 (numai tipurile de resursă); trei fără ELI sunt
    # încă sub prag: ies din `raws` (keep_previous_pages le păstrează pagina), iar ce rămâne ajunge la make_directive.
    raws = {"32026L1472": {"cellar_directive": _sparql([])}, "32023L2225": _meta("32023L2225"),
            "32024L1275": _meta("32024L1275", eli=False), "32025L0001": _meta("32025L0001", eli=False)}
    assert run.drop_without_cellar_metadata(raws) == ["32024L1275", "32025L0001", "32026L1472"]
    assert list(raws) == ["32023L2225"]


def test_main_keeps_the_previous_data_of_acts_lost_in_cellar_before_building_them():
    import inspect
    from pipeline import run
    src = inspect.getsource(run.main)
    assert src.index("drop_without_cellar_metadata(raws") < src.index("keep_previous_pages(") < src.index("make_directive(")
    assert src.index("previous[celex].directive") < src.index("make_directive(")  # o directivă din `gone`: datele anterioare
    assert src.index("keep_previous_pages(") < src.index("stale.unlink()") and src.index("previous_regs") < src.index("write_regulations(")
    # --offline: un act ținut în listă de arhivă, fără pagina lui locală, oprește rularea înaintea oricărei scrieri.
    assert src.index("fără pagina lor anterioară") < src.index("stale.unlink()")
    # Actele ieșite din listă numai din cauza Cellar se hotărăsc înaintea selecției, care le cuprinde apoi.
    fetch = inspect.getsource(run._fetch)
    assert fetch.index('bulk["cellar_kept"] = kept_in_listing(bulk, day)') < fetch.index("celexes = list(select(bulk, day))")


def test_a_directive_with_an_open_case_unknown_to_cellar_stops_the_run(tmp_path, monkeypatch):
    """Fără legătura CELEX–act, și interogarea măsurilor întoarce zero rânduri: pagina păstrată ar spune fals că niciun
    stat nu a comunicat vreo măsură."""
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    nothing = {"tracked_reason": "open_case", "cellar_directive": _sparql([]), "cellar_title": _sparql([]),
               "cellar_title_en": _sparql([]), "cellar_measures": _sparql([])}
    # Fără o pagină anterioară lipsește din rulare, ca înainte.
    raws = {"32009L0147": dict(nothing)}
    assert run.drop_without_cellar_metadata(raws) == ["32009L0147"] and raws == {}
    (tmp_path / "32009L0147.json").write_text("{}")
    raws = {"32009L0147": dict(nothing)}
    with pytest.raises(ValueError, match="nu întoarce azi nimic .*: 32009L0147; "):
        run.drop_without_cellar_metadata(raws)
    assert "32009L0147" in raws  # nicio stare schimbată înainte de oprire
    # Un titlu sau o măsură dovedește legătura: directiva rămâne, iar datele ei vin de pe pagina anterioară
    # (keep_previous_pages, testată separat).
    title = {"title": "Directiva 2009/147/CE"}
    measure = {"m": "http://publications.europa.eu/resource/cellar/1", "celex7": "72009L0147ROU_1", "title": "Legea nr. 1",
               "country": "http://publications.europa.eu/resource/authority/country/ROU"}
    for key, row in (("cellar_title", title), ("cellar_title_en", title), ("cellar_measures", measure)):
        raws = {"32009L0147": {**nothing, key: _sparql([row])}}
        assert run.drop_without_cellar_metadata(raws) == ["32009L0147"] and "32009L0147" in raws


def test_a_directive_cellar_loses_during_the_run_stops_it(tmp_path, monkeypatch):
    """Găsită la registry_query, apoi fără niciun rând: nu e în cellar_kept, deci măsurile ei n-ar fi păstrate."""
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    nothing = {"tracked_reason": "deadline", "cellar_directive": _sparql([]), "cellar_title": _sparql([]),
               "cellar_title_en": _sparql([]), "cellar_measures": _sparql([])}
    (tmp_path / "32026L2824.json").write_text("{}")
    with pytest.raises(ValueError, match="nu întoarce azi nimic .*: 32026L2824; "):
        run.drop_without_cellar_metadata({"32026L2824": dict(nothing)})
    # Pierdută dinaintea rulării: ținută în listă, cu tot ce avea pe pagina anterioară.
    assert run.drop_without_cellar_metadata({"32026L2824": dict(nothing)}, kept={"32026L2824"}) == ["32026L2824"]


def test_the_next_run_keeps_a_directive_lost_during_the_previous_one(tmp_path, monkeypatch):
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    _page(tmp_path, "32026L2824")
    bulk = {"cellar_registry": _sparql([])}  # la reluare lipsește și din listă
    assert run.dropped_today(bulk, DAY) == ["32026L2824"]
    bulk["cellar_dropped"] = {"asked": ["32026L2824"], "meta": _sparql([])}
    bulk["cellar_kept"] = run.kept_in_listing(bulk, DAY)
    assert run.select(bulk, DAY) == {"32026L2824": "deadline"}
    raws = {"32026L2824": {"cellar_directive": _sparql([])}}
    assert run.drop_without_cellar_metadata(raws, kept=set(bulk["cellar_kept"])) == ["32026L2824"]


def test_a_directive_with_an_open_case_leaves_when_todays_registry_answer_has_none(capsys):
    """Verificarea săptămânală refolosită o mai are, dar registrul, întrebat azi, nu mai arată nicio procedură deschisă."""
    from pipeline import run
    case = [{"number": "INFR(2024)4004", "state": "Romania", "type": "Bad application of directives"}]
    bulk = {"cellar_registry": _sparql([]), "themis_open_scan": {"rule": run.SCAN_RULE, "cases": {"32009L0147": case}}}

    def answer(active):
        records = [{"activeInfringementCase": active, "memberState": "Romania"}]
        return {"32009L0147": {"themis_ro": {"records": records}, "themis_en": {"records": records}}}

    assert list(run.per_directive_raw(bulk, answer("Da"), date(2026, 12, 24))) == ["32009L0147"]
    assert run.per_directive_raw(bulk, answer("Nu"), date(2026, 12, 24)) == {}
    assert "s-a închis după verificarea săptămânală" in capsys.readouterr().out


def test_a_directive_needed_by_the_sanctions_page_without_cellar_metadata_stops_the_run(tmp_path, monkeypatch):
    import pytest
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    raws = {"32015L0849": {"cellar_directive": _sparql([])}, "32023L2225": _meta("32023L2225")}
    with pytest.raises(ValueError, match="cerute de content/sanctiuni.yaml: 32015L0849"):
        run.drop_without_cellar_metadata(raws, {"32015L0849", "31999L0031"})
    assert "32015L0849" in raws  # nicio stare schimbată înainte de oprire
    # Cu o pagină din rularea anterioară, pagina Sancțiuni o are în continuare: rularea merge mai departe.
    (tmp_path / "32015L0849.json").write_text("{}")
    raws["32015L0849"]["cellar_title"] = _sparql([{"title": "Directiva (UE) 2015/849"}])
    assert run.drop_without_cellar_metadata(raws, {"32015L0849"}) == ["32015L0849"]


def _page(folder, celex, eli=True, reason="deadline", until=None):
    act = {"celex": celex, "eli": f"http://data.europa.eu/eli/x/{celex}" if eli else None}
    act |= {"tracked_reason": reason} if celex[5] == "L" else {"tracked": [reason], "valid_until": until}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{celex}.json").write_text(json.dumps({"directive" if celex[5] == "L" else "regulation": act}))


def _dropped(asked, with_meta):
    cdm = "http://publications.europa.eu/ontology/cdm#"
    rows = [{"celex": {"value": c}, "p": {"value": cdm + p}, "o": {"value": o}}
            for c in asked for p, o in [("work_has_resource-type", "REG")] + with_meta.get(c, [])]
    return {"cellar_dropped": {"asked": asked, "meta": {"results": {"bindings": rows}}}}


def test_acts_lost_in_cellar_stay_in_the_listing_and_acts_that_really_left_do_not(tmp_path, monkeypatch):
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    # 2026-12-04: 32026R1030 a ieșit din listă fiindcă SPARQL nu-i mai întorcea decât tipul de resursă; 32019R0001
    # iese cu ELI-ul încă în Cellar (termenul a ieșit din perioada urmărită); 32018R0002 nu mai e în vigoare (are
    # metadate, fără ELI); 31962R0031 nu avea ELI nici pe pagina lui; 32016R0005 nu mai e valabil după pagina lui.
    for celex in ("32026R1030", "32019R0001", "32018R0002"):
        _page(tmp_path / "regulations", celex)
    _page(tmp_path / "regulations", "31962R0031", eli=False)
    _page(tmp_path / "regulations", "32016R0005", until="2026-10-01")
    _page(tmp_path, "32026L1472")
    # Urmărite numai printr-o procedură deschisă: ies poate chiar pentru că procedura s-a închis.
    _page(tmp_path / "regulations", "32017R0003", reason="open_case")
    _page(tmp_path, "32020L0004", reason="open_case")
    assert run.previous_pages() == {"32026R1030", "32019R0001", "32018R0002", "31962R0031", "32016R0005", "32026L1472",
                                    "32017R0003", "32020L0004"}
    asked = sorted(run.previous_pages())
    bulk = _dropped(asked, {"32019R0001": [("resource_legal_eli", "eli")], "32018R0002": [("resource_legal_in-force", "0")]})
    kept = run.kept_in_listing(bulk, DAY)
    assert kept == {"32026L1472": "deadline", "32026R1030": ["deadline"]}
    assert run.kept_in_listing({}, DAY) == {}  # o arhivă fără întrebare: nimic păstrat, ca înainte
    # Un regulament urmărit numai prin măsuri: măsurile se iau azi (cea retrasă îl scoate din listă), nu de pe pagină.
    _page(tmp_path / "regulations", "32015R0006", reason="measures")
    assert run.kept_in_listing(_dropped(["32015R0006"], {}), DAY) == {}
    # Fără niciun rând (nici tipul), ca 32026L2824 la 2026-12-28: rămâne orice act urmărit prin termen, cu ELI și încă valabil.
    empty = {"cellar_dropped": {"asked": sorted(run.previous_pages()), "meta": {"results": {"bindings": []}}}}
    empty["cellar_kept"] = run.kept_in_listing(empty, DAY)
    lost = {"32026R1030", "32019R0001", "32018R0002", "32026L1472"}
    assert empty["cellar_kept"] == {c: "deadline" if c[5] == "L" else ["deadline"] for c in lost} and run.unlinked_today(empty) == lost
    assert set(run.kept_delegated(empty)) == {"32026L1472"}  # numai o directivă are regulamente delegate
    assert run.unlinked_today(bulk | {"cellar_kept": kept}) == set() == run.unlinked_today({})  # cu tipul, măsurile se caută azi
    # Rămân în listă, cu motivul de pe pagina lor.
    bulk |= {"cellar_kept": kept, "cellar_registry": _sparql([]), "themis_open_scan": {}}
    assert run.select(bulk, DAY) == {"32026L1472": "deadline"}
    assert run.select_regulations(bulk, DAY) == {"32026R1030": ["deadline"]}


def test_an_act_left_only_with_an_open_case_is_asked_about_too(tmp_path, monkeypatch):
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    # 32026L1472 urmărită ieri printr-un termen, azi numai printr-o procedură deschisă: dacă Cellar i-a pierdut
    # termenul, rămâne urmărită prin termen (altfel pagina s-ar șterge la închiderea procedurii).
    _page(tmp_path, "32026L1472")
    _page(tmp_path, "32023L2225")
    scan = {"rule": run.SCAN_RULE, "cases": {"32026L1472": [{"open": True, "country": "RO", "number": "INFR(2026)1"}]}}
    bulk = {"cellar_registry": _sparql([]), "themis_open_scan": scan}
    monkeypatch.setattr(run.themis, "has_open_case", lambda cases: bool(cases))
    assert run.dropped_today(bulk, DAY) == ["32023L2225", "32026L1472"]
    bulk |= {"cellar_kept": {"32026L1472": "deadline"}}
    assert run.select(bulk, DAY)["32026L1472"] == "deadline"


def test_a_regulation_left_only_with_measures_keeps_its_lost_deadline(tmp_path, monkeypatch):
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    # 32023R1113, urmărit prin termen și prin măsuri: Cellar îi pierde termenul, măsurile rămân. Altfel pagina s-ar
    # rescrie numai cu „measures” și s-ar șterge la retragerea măsurii.
    (tmp_path / "regulations").mkdir()
    (tmp_path / "regulations" / "32023R1113.json").write_text(json.dumps(
        {"regulation": {"celex": "32023R1113", "eli": "eli", "tracked": ["deadline", "measures"], "valid_until": None}}))
    bulk = {"cellar_registry": _sparql([]), "themis_open_scan": {},
            "cellar_regulations_measures": _sparql([{"celex": "32023R1113"}])}
    assert run.dropped_today(bulk, DAY) == ["32023R1113"]
    bulk |= _dropped(["32023R1113"], {})
    bulk["cellar_kept"] = run.kept_in_listing(bulk, DAY)
    assert run.select_regulations(bulk, DAY) == {"32023R1113": ["measures", "deadline"]}


def test_a_regulation_with_only_its_resource_type_in_cellar_is_never_built_from_it(tmp_path, monkeypatch):
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    # Urmărit prin măsuri, fără pagină anterioară (o rulare --offline fără fișierul local, sau unul nou): lipsește
    # din rulare, în loc să fie construit fără ELI și fără termene.
    cdm = "http://publications.europa.eu/ontology/cdm#"
    bulk = {"cellar_regulations_measures": _sparql([{"celex": "32024R0007"}]),
            "reg_meta": {"results": {"bindings": [
                {"celex": {"value": "32024R0007"}, "p": {"value": cdm + "work_has_resource-type"}, "o": {"value": "REG"}}]}}}
    assert run.regulations_without_cellar_metadata(bulk, DAY) == ["32024R0007"]
    assert run.keep_previous_pages(["32024R0007"], DAY) == ({}, {})


def test_a_tracked_regulation_without_cellar_metadata_keeps_its_previous_data(tmp_path, monkeypatch):
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    _page(tmp_path / "regulations", "32026R1384")
    _page(tmp_path / "regulations", "31962R0031", eli=False)
    cdm = "http://publications.europa.eu/ontology/cdm#"
    bulk = {"cellar_regulations_measures": _sparql([{"celex": c} for c in ("32026R1384", "31962R0031", "32020R0001")]),
            "reg_meta": {"results": {"bindings": [
                {"celex": {"value": "32020R0001"}, "p": {"value": cdm + "resource_legal_eli"}, "o": {"value": "eli"}},
                {"celex": {"value": "32026R1384"}, "p": {"value": cdm + "work_has_resource-type"}, "o": {"value": "REG"}}]}}}
    assert run.regulations_without_cellar_metadata(bulk, DAY) == ["32026R1384"]  # 31962R0031 nu a avut niciodată ELI


def test_too_many_acts_without_cellar_metadata_stop_the_run():
    import pytest
    from pipeline import run
    regs = [f"32026R{i:04d}" for i in range(run.MAX_REGULATIONS_WITHOUT_METADATA + 1)]
    with pytest.raises(ValueError, match="regulamente fără metadate în Cellar"):
        run.check_lost([], regs)
    gone = [f"3202{i}L000{i}" for i in range(run.MAX_WITHOUT_METADATA)]
    with pytest.raises(ValueError, match="directive fără metadate în Cellar"):
        run.check_lost([*gone, "32026L1472"], [])
    run.check_lost(gone, regs[:-1])  # la prag: rularea merge mai departe


def test_the_previous_page_of_an_act_lost_in_cellar_is_kept_for_a_few_days(raw, statuses, tmp_path, monkeypatch, capsys):
    import pytest
    from pipeline import run
    from test_open_data import _full
    from pipeline.models import RegulationReport
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    directive = _home_report(raw, statuses)
    (tmp_path / f"{directive.directive.celex}.json").write_text(directive.model_dump_json(indent=1))
    regulation = RegulationReport.model_validate(_full(RegulationReport))
    sources = [x.model_copy(update={"retrieved": DAY}) for x in regulation.regulation.sources]
    regulation = regulation.model_copy(update={"retrieved": DAY, "regulation": regulation.regulation.model_copy(
        update={"celex": "32026R1030", "sources": sources})})
    (tmp_path / "regulations").mkdir()
    (tmp_path / "regulations" / "32026R1030.json").write_text(regulation.model_dump_json(indent=1))
    later = DAY + timedelta(days=run.MAX_DAYS_KEPT)
    kept, kept_regs = run.keep_previous_pages([directive.directive.celex, "32026R1030", "32026L1472"], later)
    assert kept == {directive.directive.celex: directive} and kept_regs == {"32026R1030": regulation}  # neschimbate
    out = capsys.readouterr().out
    assert f"{directive.directive.celex}: Cellar nu întoarce azi metadatele actului (nici ELI-ul); se păstrează datele lui din rularea din {DAY}" in out
    assert "32026L1472: Cellar nu întoarce azi metadatele actului (nici ELI-ul) și nu are o pagină" in out
    with pytest.raises(ValueError, match=f"de peste {run.MAX_DAYS_KEPT} zile"):
        run.keep_previous_pages([directive.directive.celex], later + timedelta(days=1))
    # Un act încă urmărit, reconstruit zilnic din datele anterioare: raportul are data rulării, dar vechimea se
    # măsoară de la sursele actului, deci rularea se oprește tot după MAX_DAYS_KEPT zile.
    rebuilt = directive.model_copy(update={"retrieved": later})
    (tmp_path / f"{directive.directive.celex}.json").write_text(rebuilt.model_dump_json(indent=1))
    assert run.act_data_day(rebuilt) == DAY
    with pytest.raises(ValueError, match=f"datele lui sunt din {DAY}, de peste {run.MAX_DAYS_KEPT} zile"):
        run.keep_previous_pages([directive.directive.celex], later + timedelta(days=1))
    # O rulare --offline pe o arhivă mai veche decât pagina: se oprește înainte să o șteargă.
    with pytest.raises(ValueError, match="rularea se oprește înainte să o șteargă"):
        run.keep_previous_pages(["32026R1030"], DAY - timedelta(days=1))


def test_an_act_cellar_no_longer_links_keeps_its_measures_and_their_day(raw, statuses, tmp_path, monkeypatch):
    from pipeline import run
    from pipeline.status import all_statuses
    # Măsurile se caută după CELEX: fără act în Cellar, lipsa lor de azi ar arăta că niciun stat nu a notificat nimic.
    report = _home_report(raw, statuses)
    d = report.directive
    expected = [m for s in report.statuses for m in s.measures]
    assert expected
    measures, day = run.previous_measures(report)
    assert (measures, day) == (expected, DAY)
    for offset in (1, 2):  # a doua zi la rând: tot ziua inițială
        today = DAY + timedelta(days=offset)
        again = report.model_copy(update={"retrieved": today, "statuses": all_statuses(d, measures, [], today, today, day)})
        assert run.previous_measures(again) == (expected, DAY)
        assert {s.sources[1].retrieved for s in again.statuses} == {today}  # registrul, întrebat azi
    # main folosește paginile anterioare, citite înainte să fie rescrise; un act revenit între timp se ia de azi.
    import inspect
    src = inspect.getsource(run.main)
    assert src.index("unlinked = unlinked_today(bulk) & set(previous)") < src.index(
        "previous_measures(previous[celex])") < src.index("path.write_text(")


def test_old_measures_carry_their_day_on_the_page_and_in_the_csv(raw, statuses, tmp_path, monkeypatch):
    import csv
    from pipeline import run
    from pipeline.status import all_statuses
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    report, case = _sanctions_report(raw, statuses)
    today = DAY + timedelta(days=1)
    d = report.directive.model_copy(update={"sources": [s.model_copy(update={"retrieved": today}) for s in report.directive.sources]})
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    cases = [c for s in report.statuses for c in s.cases]
    pages = {}
    for name, measured in (("azi", today), ("ieri", DAY)):
        monkeypatch.setattr(build, "SITE", tmp_path / name)
        late = report.model_copy(update={"directive": d, "retrieved": today, "register_retrieved": today, "statuses": all_statuses(
            d, [m for s in report.statuses for m in s.measures], cases, today, today, measured)})
        assert late.measures_day == measured
        site = build.build_site([late], glossary, {}, _sanctions(case))
        pages[name] = (site / "directiva" / d.celex / "index.html").read_text()
        for path in (f"date/{d.celex}.csv", "date/toate.csv"):
            rows = list(csv.DictReader((site / path).open()))
            assert {(r["preluat_la"], r["registru_preluat_la"]) for r in rows} == {(measured.isoformat(), today.isoformat())}, path
    assert "măsurile naționale, la" not in pages["azi"]
    assert "datele directivei, la" not in pages["ieri"] and "temeiul juridic, la" not in pages["ieri"]
    old = report.directive.model_copy(update={"sources": [s.model_copy(update={"retrieved": DAY}) for s in d.sources]})
    lost = late.model_copy(update={"directive": old})
    # Directiva întreagă de pe pagina anterioară, cu registrul întrebat azi: fiecare sursă cu ziua ei, și în antet și pe card.
    monkeypatch.setattr(build, "SITE", tmp_path / "pierduta")
    folder = build.build_site([lost], glossary, {}, _sanctions(case)) / "directiva" / d.celex
    page, card = (folder / "index.html").read_text(), (folder / "infografic.html").read_text()
    assert f"reluate la {build.date_short(today)}; datele directivei și măsurile naționale, la {build.date_short(DAY)}" in page
    said = build.dates_said(DAY, today)
    assert page.count(said) == 2  # descrierea imaginii și eticheta cardului
    text = re.sub(r"<[^>]+>", "", page[page.index('<p class="stamp">'):][:900])
    assert said in text and said.replace(". Datele", ".Datele") in re.sub(r"<[^>]+>", "", card)
    assert build.dates_said(DAY, today) not in pages["azi"]
    # Și registrul din aceeași zi veche: niciun rând de surse nu spune că ceva din el a fost preluat azi.
    monkeypatch.setattr(build, "SITE", tmp_path / "amandoua")
    both = lost.model_copy(update={"register_retrieved": DAY, "statuses": all_statuses(
        lost.directive, [m for s in report.statuses for m in s.measures], cases, today, DAY, DAY)})
    site = build.build_site([both], glossary, {}, _sanctions(case))
    page, home = (site / "directiva" / d.celex / "index.html").read_text(), (site / "index.html").read_text()
    old = build.date_short(DAY)
    band = "Datele EUR-Lex sunt din "  # banda de sus: pe pagina directivei, ziua datelor ei; pe celelalte, ziua ediției
    assert [band + build.date_ro(x) in re.sub(r"<[^>]+>", "", p) for p in (page, home) for x in (DAY, today)] == [True, False, False, True]
    assert f"Preluate: registrul Comisiei, la {old}; datele directivei și măsurile naționale, la {old}." in page
    assert f"(preluate: registrul Comisiei, la {old}; măsurile naționale, la {old})" in page
    assert pages["ieri"].count(f"reluate la {build.date_short(today)}; măsurile naționale, la {build.date_short(DAY)}") == 28


REG = "32023R1804"
AUSTRIA = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]


def _lost_regulation(raw, monkeypatch, tmp_path, measures=True):
    """Pagina de ieri a lui 32023R1804 (cu sau fără măsuri) și arhiva de azi, în care Cellar nu întoarce nimic despre el."""
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path / "processed")
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    full = _reg_bulk(raw, {})
    full["reg_meta"]["results"]["bindings"] += _sparql([
        {"celex": REG, "p": "x#resource_legal_eli", "o": "http://data.europa.eu/eli/reg/2023/1804/oj"}])["results"]["bindings"]
    if measures:
        full["cellar_regulations_measures"] = _sparql([{"celex": "32023R1114"}, {"celex": REG}])
        full["reg_measures"] = _sparql([{"celex": REG, "m": "72023R1804ROU_1", "celex7": "72023R1804ROU_1", "title": "Lege",
                                         "country": "http://publications.europa.eu/resource/authority/country/ROU"}])
        full["themis_regulations"][REG] = full["themis_regulations"]["32023R1114"]
    before = {r.regulation.celex: r for r in run.regulation_reports(full, DAY, {})}
    folder = tmp_path / "processed" / "regulations"
    folder.mkdir(parents=True)
    (folder / f"{REG}.json").write_text(before[REG].model_dump_json())
    today = full | {"cellar_registry": _sparql([]), "cellar_regulation_deadlines": _sparql([]), "reg_measures": _sparql([]),
                    "cellar_regulations_measures": _sparql([{"celex": "32023R1114"}]),
                    "cellar_dropped": {"asked": [REG], "meta": _sparql([])}, "themis_kept_scan": {}}
    for key in ("reg_meta", "reg_titles", "reg_deadline_notes"):
        today[key] = {"results": {"bindings": [b for b in full[key]["results"]["bindings"] if b["celex"]["value"] != REG]}}
    return before[REG], today


def _run_lost(today, day):
    """Pașii din run.main pentru regulamente, pe arhiva unei zile."""
    from pipeline import run
    assert run.dropped_today(today, day) == [REG]
    bulk = today | {"cellar_kept": run.kept_in_listing(today, day)}
    gone = run.regulations_without_cellar_metadata(bulk, day)
    run.check_regulations_lost_midway(bulk, day)
    _, pages = run.keep_previous_pages(gone, day)
    old = {c: run.previous_measures(pages[c]) for c in run.unlinked_today(bulk) & set(pages)}
    return next(r for r in run.regulation_reports(bulk, day, {}, None, {c: r.regulation for c, r in pages.items()}, set(gone) - set(pages), old)
                if r.regulation.celex == REG)


@pytest.mark.parametrize("measures", [True, False])
def test_a_regulation_cellar_returns_nothing_about_keeps_its_page_and_the_days_of_its_data(raw, tmp_path, monkeypatch, measures):
    from pipeline import run
    before, today = _lost_regulation(raw, monkeypatch, tmp_path, measures)
    assert before.measures_day == before.act_day == DAY
    for offset in range(1, run.MAX_DAYS_KEPT + 1):  # zile la rând: datele rămân cele din DAY
        day = DAY + timedelta(days=offset)
        report = _run_lost(today, day)
        assert (report.retrieved, report.act_day, report.measures_day) == (day, DAY, DAY)
        assert report.regulation.tracked == (["measures", "deadline"] if measures else ["deadline"]) == before.regulation.tracked
        assert report.regulation.deadlines == before.regulation.deadlines and report.scanned == day
        assert [s.measures for s in report.statuses] == [s.measures for s in before.statuses]
        assert {s.retrieved for st in report.statuses for s in st.sources if "/NIM/" in str(s.url)} == ({DAY} if measures else set())
        (run.PROCESSED / "regulations" / f"{REG}.json").write_text(report.model_dump_json())
    with pytest.raises(ValueError, match=f"de peste {run.MAX_DAYS_KEPT} zile"):
        _run_lost(today, day + timedelta(days=1))


def test_measures_confirmed_after_the_metadata_were_lost_keep_that_later_day(raw, tmp_path, monkeypatch):
    """Întâi numai tipul de resursă (măsurile, căutate și găsite zero în acea zi), apoi nimic: două zile diferite."""
    from pipeline import run
    _, today = _lost_regulation(raw, monkeypatch, tmp_path, measures=False)
    typed = _sparql([{"celex": REG, "p": "x#work_has_resource-type", "o": cellar.RESOURCE_TYPE + "REG"}])
    meta = {"results": {"bindings": today["reg_meta"]["results"]["bindings"] + typed["results"]["bindings"]}}
    first = _run_lost(today | {"cellar_dropped": {"asked": [REG], "meta": typed}, "reg_meta": meta}, DAY + timedelta(days=1))
    assert (first.act_day, first.measures_day) == (DAY, DAY + timedelta(days=1))
    page = build._env().get_template("regulament.html").render(root="../../", **build.regulation_context(first, {}))
    assert f"Datele EUR-Lex sunt din <time datetime=\"{DAY}\">" in page  # datele actului; măsurile, căutate azi
    assert f"Măsurile naționale au fost căutate în EUR-Lex la {build.date_ro(DAY + timedelta(days=1))}." in page
    (run.PROCESSED / "regulations" / f"{REG}.json").write_text(first.model_dump_json())
    second = _run_lost(today, DAY + timedelta(days=2))
    assert (second.act_day, second.measures_day) == (DAY, DAY + timedelta(days=1))


def test_a_regulation_cellar_loses_during_the_run_stops_it(raw, tmp_path, monkeypatch):
    from pipeline import run
    _, today = _lost_regulation(raw, monkeypatch, tmp_path)
    found = today | {"cellar_regulation_deadlines": _sparql([{"celex": REG, "d": "2027-01-01"}])}  # în listă, apoi niciun rând
    with pytest.raises(ValueError, match=f"regulamente urmărite pentru care Cellar nu întoarce azi nimic .*: {REG}; "):
        run.check_regulations_lost_midway(found, DAY)
    typed = _sparql([{"celex": REG, "p": "x#work_has_resource-type", "o": cellar.RESOURCE_TYPE + "REG"}])
    run.check_regulations_lost_midway(found | {"reg_meta": typed}, DAY)  # numai tipul: măsurile se caută ca de obicei
    run.check_regulations_lost_midway(today | {"cellar_kept": {REG: ["deadline"]}}, DAY)
    # Pierdut în doi pași: întâi numai tipul (ținut în listă), apoi nimic. Nu e în unlinked_today, deci ar apărea fără măsuri.
    # Urmărit numai printr-o procedură deschisă, rămas în liste: oprire, ca la o directivă.
    scan = today["themis_open_scan"] | {"cases": {REG: AUSTRIA}}
    with pytest.raises(ValueError, match=REG):
        run.check_regulations_lost_midway(today | {"themis_open_scan": scan, "cellar_kept": {}}, DAY)
    # Ținut în listă prin termen, dar găsit azi printre cele cu măsuri: măsurile de ieri (poate niciuna) nu ajung.
    listed = {"cellar_kept": {REG: ["deadline"]}, "cellar_regulations_measures": _sparql([{"celex": REG}])}
    assert run.unlinked_today(today | listed) == {REG}
    with pytest.raises(ValueError, match=REG):
        run.check_regulations_lost_midway(today | listed, DAY)
    half = today | {"cellar_dropped": {"asked": [REG], "meta": typed}, "cellar_kept": {REG: ["deadline"]}}
    with pytest.raises(ValueError, match=REG):
        run.check_regulations_lost_midway(half, DAY)
    import inspect
    src = inspect.getsource(run.main)
    assert src.index("check_regulations_lost_midway(") < src.index("path.write_text(")


@pytest.mark.parametrize("measures", [True, False])
@pytest.mark.parametrize("register", ["azi", "ieri"])
def test_the_page_card_and_csv_of_a_lost_regulation_never_give_todays_day_to_old_data(raw, statuses, tmp_path, monkeypatch, measures, register):
    import csv
    before, today = _lost_regulation(raw, monkeypatch, tmp_path, measures)
    day = DAY + timedelta(days=1)
    asked = day if register == "azi" else DAY
    if register == "ieri":
        from pipeline import registru_anterior
        today[registru_anterior.MARK] = {"retrieved": DAY.isoformat(), "on": day.isoformat(), "error": "x", "unasked": [],
                                         "kept_asked": {REG: DAY.isoformat()}}
    report = _run_lost(today, day)
    directive, case = _sanctions_report(raw, statuses)
    directive = directive.model_copy(update={"retrieved": day, "register_retrieved": asked})
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    site = build.build_site([directive], content.load_glossary(CONTENT / "glossary.yaml"), {}, _sanctions(case), regulations=[report])
    folder = site / "regulament" / REG
    html, card = (folder / "index.html").read_text(), re.sub(r"<[^>]+>", "", (folder / "infografic.html").read_text())
    text = re.sub(r"<[^>]+>", "", html)
    old, new = build.date_ro(DAY), build.date_ro(day)
    assert f"Preluate la {build.date_short(DAY)}." in text and f"Măsurile naționale au fost căutate în EUR-Lex la {old}." in text
    assert f"Datele EUR-Lex sunt din {new}" not in html + text + card
    if register == "azi":
        said = build.dates_said(DAY, day)
        assert html.count(said) == 2 and said in text and said.replace(". Datele", ".Datele") in card
    else:  # nimic de azi pe pagină, în afara zilei ediției din antet
        assert f"Date la {old}" in text and f"Date la {old}." in card and f"Datele EUR-Lex sunt din {old}." in text
        text = re.sub(f"[Ee]diția din {new}", "", text)
        assert new not in text + card and build.date_short(day) not in text + card
    if register == "ieri":  # verificarea lui, mai veche decât ultima preluare generală a registrului: banda dă ziua lui
        earlier = DAY - timedelta(days=4)
        monkeypatch.setattr(build, "SITE", tmp_path / "alta-zi")
        other = build.build_site([directive], content.load_glossary(CONTENT / "glossary.yaml"), {}, _sanctions(case), regulations=[
            report.model_copy(update={"cases_fetched": False, "scanned": earlier})])
        band = re.sub(r"<[^>]+>", "", (other / "regulament" / REG / "index.html").read_text())
        assert f"Afișăm procedurile preluate la {build.date_ro(earlier)}. Datele EUR-Lex sunt din {old}." in band
        assert f"Afișăm procedurile preluate la {old}." in re.sub(r"<[^>]+>", "", (other / "index.html").read_text())
    for name in (f"date/regulamente/{REG}.csv", "date/regulamente.csv", "date/regulamente-termene.csv"):
        assert {r["preluat_la"] for r in csv.DictReader((site / name).open())} == {DAY.isoformat()}, name
    data = json.loads((site / "date" / "regulamente" / f"{REG}.json").read_text())
    assert (data["preluat_la"], data["masuri_preluate_la"]) == (day.isoformat(), DAY.isoformat())


def test_a_lost_regulation_gives_no_alert_when_it_leaves_or_returns(raw, tmp_path, monkeypatch):
    from pipeline import changes
    before, today = _lost_regulation(raw, monkeypatch, tmp_path)
    links = [{"target": REG, "relation": "amends", "act": "32026R0002", "date": "2026-09-20"}]

    def snap(day, report, links, **kw):
        return changes.snapshot(day, [], [report.model_dump(mode="json")], None, links, {}, **kw)
    first = snap(DAY, before, links)
    kept, proposals = changes.carry_unlinked(first, [], {}, {REG})
    second = snap(DAY + timedelta(days=1), _run_lost(today, DAY + timedelta(days=1)), kept, unlinked={REG},
                  unwatched=changes.never_watched(first, {REG}))
    third = snap(DAY + timedelta(days=2), before, links)
    assert changes.diff(first, second) == [] == changes.diff(second, third)


def test_the_delegated_acts_of_a_directive_cellar_no_longer_links_stay_with_todays_data(tmp_path, monkeypatch):
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    _page(tmp_path, "32026L1472")
    page = json.loads((tmp_path / "32026L1472.json").read_text())
    before = DAY - timedelta(days=1)
    page["delegated"] = [{"celex": c, "sources": [{}, {"retrieved": before.isoformat()}, {}]} for c in ("32026R0671", "32026R0672")]
    (tmp_path / "32026L1472.json").write_text(json.dumps(page))
    bulk = {"cellar_dropped": {"asked": ["32026L1472"], "meta": _sparql([])},
            "cellar_delegated": _sparql([{"celex": "32026R0671", "date": "2026-02-01"}]),
            "cellar_delegated_titles": _sparql([{"celex": "32026R0671", "title": "Regulamentul delegat (UE) 2026/671 al Comisiei"}])}
    bulk["cellar_kept"] = run.kept_in_listing(bulk, DAY)
    assert run.delegated_acts(bulk, {"32026L1472"}, DAY) == {}
    bulk["cellar_delegated_kept"] = run.kept_delegated(bulk)
    shown = run.delegated_acts(bulk, {"32026L1472"}, DAY)["32026L1472"]
    assert [a.celex for a in shown] == ["32026R0671"]  # 32026R0672 nu mai este în lista de azi a Cellar
    assert [s.retrieved for s in shown[0].sources] == [DAY, before, DAY]  # numai temeiul juridic e de pe pagina anterioară
    # Un temei confirmat azi, lângă unul păstrat: ziua lui e cea de azi, iar pagina spune câte sunt vechi.
    more = bulk | {"cellar_delegated": _sparql([{"celex": "32026R0671"}, {"celex": "32026R0672", "base": "32026L1472"}]),
                   "cellar_delegated_titles": _sparql([{"celex": c, "title": "Regulamentul delegat"} for c in ("32026R0671", "32026R0672")])}
    both = run.delegated_acts(more, {"32026L1472"}, DAY)["32026L1472"]
    assert {a.celex: a.sources[1].retrieved for a in both} == {"32026R0671": before, "32026R0672": DAY}
    from types import SimpleNamespace
    said = [build.temei_vechi(SimpleNamespace(delegated=x, retrieved=DAY)) for x in (both, shown, both[:1] if both[0].celex == "32026R0672" else both[1:])]
    assert said == [f"; temeiul juridic pentru 1 din 2, la {build.date_short(before)}", f"; temeiul juridic, la {build.date_short(before)}", ""]
    later = SimpleNamespace(delegated=both, retrieved=DAY + timedelta(days=1))  # a doua zi, fără niciun temei confirmat
    assert build.temei_vechi(later) == f"; temeiul juridic, la {build.date_short(before)} și {build.date_short(DAY)}"
    import inspect
    fetch = inspect.getsource(run._fetch)
    assert fetch.index('bulk["cellar_delegated_kept"]') < fetch.index("acts = delegated_listing(bulk)")


def test_check_schedule_comes_from_the_dispatcher(tmp_path):
    """Programul verificărilor din antet (D-014) se citește din worker/dispecer.mjs; o formă necunoscută sau un
    program care nu e o serie din 30 în 30 de minute oprește construirea, în loc să publice alt program."""
    s = build.check_schedule()
    assert (s["first"], s["last"], s["step"], s["starts"], s["pause"]) == (10 * 60 + 25, 19 * 60 + 55, 30, 3, "55 de minute")
    assert (build.minute_ro(1), build.minute_ro(5), build.minute_ro(19), build.minute_ro(20), build.minute_ro(90)) == (
        "1 minut", "5 minute", "19 minute", "20 de minute", "90 de minute")
    assert s["text"] == ("Verificări automate zilnice la fiecare 30 de minute, între 12:25 și 21:55 iarna "
                         "și între 13:25 și 22:55 vara (ora României).")
    bad = tmp_path / "dispecer.mjs"
    bad.write_text("export const FIRST_MINUTE = 707;\nexport const LAST_MINUTE = 19 * 60 + 47;\nexport const START_LIMIT = 3;\n")
    with pytest.raises(ValueError, match="FIRST_MINUTE"):
        build.check_schedule(bad)
    bad.write_text("export const FIRST_MINUTE = 11 * 60 + 47;\nexport const LAST_MINUTE = 19 * 60 + 50;\nexport const START_LIMIT = 3;\nexport const PAUSE_MS = 60 * 60 * 1000;\n")
    with pytest.raises(ValueError, match="serie"):
        build.check_schedule(bad)
    bad.write_text("export const FIRST_MINUTE = 11 * 60 + 47;\nexport const LAST_MINUTE = 19 * 60 + 47;\nexport const START_LIMIT = 3;\nexport const PAUSE_MS = 0 * 60 * 1000;\n")
    with pytest.raises(ValueError, match="PAUSE_MS"):
        build.check_schedule(bad)
    bad.write_text("export const FIRST_MINUTE = 11 * 60 + 47;\nexport const LAST_MINUTE = 19 * 60 + 47;\nexport const START_LIMIT = 3;\nexport const PAUSE_MS = 55 * 60_000;\n")
    with pytest.raises(ValueError, match="PAUSE_MS"):
        build.check_schedule(bad)


def test_every_page_carries_the_update_status(raw, statuses, tmp_path, monkeypatch):
    """Fiecare pagină cu antet are banda stării actualizării (D-014): ediția, programul din dispecer, textul static
    pentru cititorii fără JavaScript, legătura spre „Când ceva nu merge” și scriptul static/stare.js."""
    from pipeline import run

    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    report, case = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    site = build.build_site([report], glossary, {}, _sanctions(case))
    s = build.check_schedule()
    pages = [p for p in sorted(site.rglob("*.html")) if '<header class="masthead shell' in p.read_text()]
    assert len(pages) >= 8
    for page in pages:
        html = page.read_text()
        band = re.search(r'<div class="update-status" data-update-status ([^>]*)>\s*<p class="update-schedule">([^<]*)</p>', html)
        assert band, page
        attrs = dict(re.findall(r'data-([a-z]+)="([^"]*)"', band[1]))
        assert attrs["edition"] == report.retrieved.isoformat(), page
        assert (int(attrs["first"]), int(attrs["last"]), int(attrs["step"]), int(attrs["grace"])) == (s["first"], s["last"], s["step"], s["grace"])
        assert re.match(r'\s*<a href="[^"]*cum-se-actualizeaza/#cand-ceva-nu-merge" data-update-link hidden>Cum se actualizează</a>\s*</div>', html[band.end():]), page
        assert band[2] == s["text"]
        assert "data-update-note hidden" in html and "static/stare.js?v=" in html, page
    update = (site / "cum-se-actualizeaza" / "index.html").read_text()
    assert 'id="cand-ceva-nu-merge"' in update and "12:25 ora României (13:25 pe ora de vară)" in update


def test_a_regulation_lost_in_cellar_keeps_its_open_cases_until_they_close(tmp_path, monkeypatch):
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    # 32011R1178, urmărit prin termen și printr-o procedură deschisă: Cellar îl scoate din regulamentele în vigoare,
    # deci verificarea săptămânală refolosită nu-l mai cuprinde. Registrul este întrebat despre el (themis_kept_scan).
    (tmp_path / "regulations").mkdir()
    (tmp_path / "regulations" / "32011R1178.json").write_text(json.dumps(
        {"regulation": {"celex": "32011R1178", "eli": "eli", "tracked": ["deadline", "open_case"], "valid_until": None}}))
    bulk = {"cellar_registry": _sparql([]), "themis_open_scan": {}} | _dropped(["32011R1178"], {})
    bulk["cellar_kept"] = run.kept_in_listing(bulk, DAY)
    still_open = {"32011R1178": [{"number": "INFR(2024)1", "state": "Romania", "type": "LFN"}]}
    assert run.select_regulations(bulk | {"themis_kept_scan": still_open}, DAY) == {"32011R1178": ["open_case", "deadline"]}
    # După închiderea ultimei proceduri (sau numai cu una împotriva Regatului Unit): numai prin termen.
    uk = {"32011R1178": [{"number": "INFR(2019)1", "state": "United Kingdom", "type": "LFN"}]}
    for scan in ({}, uk):
        assert run.select_regulations(bulk | {"themis_kept_scan": scan}, DAY) == {"32011R1178": ["deadline"]}
    # Verificarea săptămânală refolosită îl arată cu o procedură deschisă (un regulament delegat rămâne în ea), dar
    # registrul, întrebat azi, nu: are ultimul cuvânt. O arhivă fără themis_kept_scan păstrează ce dă verificarea.
    weekly = {"rule": run.SCAN_RULE, "cases": still_open}
    assert run.select_regulations(bulk | {"themis_open_scan": weekly, "themis_kept_scan": {}}, DAY) == {"32011R1178": ["deadline"]}
    assert run.select_regulations(bulk | {"themis_open_scan": weekly}, DAY) == {"32011R1178": ["open_case", "deadline"]}
    import inspect
    fetch = inspect.getsource(run._fetch)
    assert fetch.index('bulk["themis_kept_scan"]') < fetch.index("regs = select_regulations(bulk, day)")


def test_offline_follows_the_online_decision_to_reuse_a_regulation_page(tmp_path, monkeypatch):
    import inspect
    from pipeline import run
    monkeypatch.setattr(run, "PROCESSED", tmp_path)
    # 32022R2036: online avea pagină și Cellar îi întorcea numai tipul și data (fără ELI, fără termene). La --offline,
    # fără pagina locală, nu se mai vede că trebuia păstrată; arhiva o spune (reg_reused).
    cdm = "http://publications.europa.eu/ontology/cdm#"
    bulk = {"cellar_regulations_measures": _sparql([{"celex": "32022R2036"}]),
            "reg_meta": {"results": {"bindings": [
                {"celex": {"value": "32022R2036"}, "p": {"value": cdm + p}, "o": {"value": o}}
                for p, o in (("work_has_resource-type", "REG"), ("work_date_document", "2022-10-20"))]}}}
    _page(tmp_path / "regulations", "32022R2036")
    assert run.regulations_without_cellar_metadata(bulk, DAY) == ["32022R2036"]
    (tmp_path / "regulations" / "32022R2036.json").unlink()
    assert run.regulations_without_cellar_metadata(bulk, DAY) == []
    assert run.keep_previous_pages(["32022R2036"], DAY) == ({}, {})  # fără pagină: lipsește din rulare (skip)
    src, fetch = inspect.getsource(run.main), inspect.getsource(run._fetch)
    assert 'bulk.get("reg_reused", [])' in src and src.index("reg_gone =") < src.index("keep_previous_pages(")
    assert fetch.index('bulk["reg_meta"] =') < fetch.index('bulk["reg_reused"] = regulations_without_cellar_metadata')


def test_a_regulation_lost_in_cellar_shows_todays_registry_check(raw, tmp_path, monkeypatch):
    from pipeline import run
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    # 32023R1804 ținut în listă (cellar_kept): verificarea săptămânală refolosită (2026-10-01) îl arată cu o procedură
    # deschisă, registrul întrebat azi nu. Pagina: fără proceduri preluate, verificat azi (nu „neverificat încă”).
    bulk = _reg_bulk(raw, {"32023R1804": brief}) | {"cellar_kept": {"32023R1804": ["deadline"]}, "themis_kept_scan": {}}
    report = {r.regulation.celex: r for r in run.regulation_reports(bulk, DAY, {})}["32023R1804"]
    assert report.regulation.tracked == ["deadline"]
    assert (report.cases_fetched, report.scanned) == (False, DAY)
    # O arhivă fără themis_kept_scan: data verificării săptămânale, ca înainte.
    old = _reg_bulk(raw, {}) | {"cellar_kept": {"32023R1804": ["deadline"]}}
    report = {r.regulation.celex: r for r in run.regulation_reports(old, DAY, {})}["32023R1804"]
    assert (report.cases_fetched, report.scanned) == (False, date(2026, 10, 1))


def test_the_final_proposal_statuses_are_remembered_before_the_comparison():
    import inspect
    from pipeline import run
    src = inspect.getsource(run.report_day_changes)
    assert src.index("changes.carry_over(latest, new)") < src.index("changes.remember_final(base, latest, new)") < src.index(
        "changes.diff(base, new)")


def test_home_has_a_stable_h1_and_sections_have_open_graph(raw, statuses, tmp_path, monkeypatch):
    """SEO 4 (varianta A a lui Sol): pe Acasă singurul h1 e descriptorul site-ului, iar articolul zilei
    e h2; pe celelalte pagini descriptorul rămâne paragraf. SEO 5: Acasă, Presă, galeria și fișele infograficelor au
    Open Graph cu adresa canonică, o imagine publicată la o adresă absolută și cardul Twitter potrivit formei ei."""
    import html as htmllib

    from pipeline import run

    monkeypatch.setattr(build, "SITE_URL", "https://stadiulazi.ro")
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    report, case = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    site = build.build_site([report], glossary, {}, _sanctions(case))

    home = (site / "index.html").read_text()
    assert re.findall(r"<h1\b[^>]*>.*?</h1>", home, re.S) == [f'<h1 class="descriptor">{build.SITE_DESCRIPTOR}</h1>']
    assert '<h2 id="titlu"' in home
    # Varianta Markdown a paginii Acasă începe tot cu titlul ei stabil; celelalte pagini își păstrează propriul „# ”.
    md = (site / "index.md").read_text().split("---\n", 2)[2].lstrip()
    assert md.startswith(f"# {build.SITE_DESCRIPTOR}\n") and md.count("\n# ") == 0
    presa_md = (site / "presa" / "index.md").read_text()
    assert build.SITE_DESCRIPTOR not in presa_md and presa_md.count("\n# ") == 1
    for page in ("registru/index.html", "presa/index.html", f"directiva/{report.directive.celex}/index.html"):
        html = (site / page).read_text()
        assert f'<p class="descriptor">{build.SITE_DESCRIPTOR}</p>' in html and html.count("<h1") == 1, page

    def og(html: str) -> dict:
        tags = dict(re.findall(r'<meta (?:property|name)="((?:og|twitter):[^"]+)" content="([^"]*)">', html))
        return {k: htmllib.unescape(v) for k, v in tags.items()}

    sheets = sorted(p.parent.name for p in (site / "infografice").glob("*/index.html"))
    assert {"romania-pe-scurt", "cardul-directivei", "cele-sapte-stadii"} <= set(sheets)
    pages = ["index.html", "presa/index.html", "infografice/index.html", *(f"infografice/{s}/index.html" for s in sheets)]
    for page in pages:
        html = (site / page).read_text()
        tags = og(html)
        canonical = re.search(r'<link rel="canonical" href="([^"]+)">', html)[1]
        assert tags["og:url"] == canonical and tags["og:type"] == "website" and tags["og:locale"] == "ro_RO", page
        assert tags["og:site_name"] == build.SITE_NAME and tags["og:title"] and tags["og:image:alt"], page
        assert html.count('property="og:type"') == 1 and html.count('name="twitter:card"') == 1, page
        assert 0 < len(tags["og:description"]) <= 160, page
        image = tags["og:image"].removeprefix("https://stadiulazi.ro/")
        assert image != tags["og:image"] and image.endswith(".png"), page
        # Imaginea e publicată: marca din static/ sau PNG-ul unei planșe construite aici (images.py îl face din ea).
        assert (site / image).exists() or (site / image.removesuffix(".png")).with_suffix(".html").exists(), (page, image)
        w, h = int(tags["og:image:width"]), int(tags["og:image:height"])
        assert tags["twitter:card"] == ("summary_large_image" if w > h else "summary"), page
        if image == "static/icon-512.png":
            assert (w, h) == (512, 512) and tags["og:image:alt"] == f"Simbolul {build.SITE_NAME}", page
        else:
            assert tags["og:image:alt"].startswith("Infografic: "), page
    # Planșele înalte nu se decupează în previzualizări: fișele lor folosesc marca; cele pătrate sau late, planșa lor.
    assert og((site / "infografice/romania-pe-scurt/index.html").read_text())["og:image"].endswith("/infografice/scurt.png")
    card = og((site / "infografice/cardul-directivei/index.html").read_text())
    assert card["og:image"].endswith("/infografic.png") and (card["og:image:width"], card["og:image:height"]) == ("1200", "630")
    assert og((site / "infografice/index.html").read_text())["og:image"] == card["og:image"]
    assert og((site / "infografice/cele-sapte-stadii/index.html").read_text())["og:image"].endswith("/static/icon-512.png")
    # Fișele de directivă își păstrează Open Graph-ul lor (articol, cardul directivei), fără blocul comun.
    directive = (site / "directiva" / report.directive.celex / "index.html").read_text()
    assert directive.count('property="og:type"') == 1 and og(directive)["og:type"] == "article"


def _decision_row(day: str, case: str, group=Stage.formal_notice, memo: str = "", extra: bool = False) -> dict:
    return {"date": date.fromisoformat(day), "case": case, "group": group, "memo": memo, "extra": extra,
            "acts": [{"celex": "32023L2225", "name": "Creditele de consum", "official": "Directiva (UE) 2023/2225",
                      "path": "directiva/32023L2225/"}]}


def test_packages_group_by_month_week_and_press_release():
    """D-016: o zi nouă începe un pachet în altă lună, la peste 7 zile de prima zi a pachetului sau cu alt comunicat;
    zilele fără comunicat rămân cu pachetul lor."""
    rows = [_decision_row("2026-01-29", "A"), _decision_row("2026-01-30", "B", memo="https://x/inf_26_115"),
            _decision_row("2026-03-11", "C", memo="https://x/inf_26_431"), _decision_row("2026-03-26", "D"),
            _decision_row("2026-07-08", "E", memo="https://x/inf_26_1376"), _decision_row("2026-07-14", "F"),
            _decision_row("2026-09-24", "G", memo="https://x/inf_26_1834"), _decision_row("2026-09-30", "H", memo="https://x/inf_26_9")]
    keys = [[r["case"] for r in p] for p in build.group_packages(rows)]
    assert keys == [["A", "B"], ["C"], ["D"], ["E", "F"], ["G"], ["H"]]


def test_package_context_boxes_format_and_overflow():
    """D-016 A: patru casete mereu (clasarea la fel ca celelalte), și, peste 15, câte
    un rând din fiecare casetă prezentă întâi, plus rândul „Și încă N” (câte încap alege randarea, images.ROWS_JS). „Altă decizie” nu are casetă."""
    day = date(2026, 11, 19)
    rows = [_decision_row("2026-11-19", "B", extra=True), _decision_row("2026-11-19", "A", Stage.case_closed)]
    ed = build.package_context(rows, day)
    assert [(st, k) for st, _, k in ed["boxes"]] == [(Stage.formal_notice, 1), (Stage.reasoned_opinion, 0),
                                                    (Stage.referred, 0), (Stage.case_closed, 1)]
    assert [r["case"] for r in ed["shown"]] == ["B", "A"] and ed["n_extra"] == 1
    assert ed["when"] == "19 noiembrie 2026" and ed["key"] == "2026-11-19"
    many = [_decision_row("2026-07-08", f"F{i:02}") for i in range(20)] + [_decision_row("2026-07-14", "Z", Stage.referred)]
    ed = build.package_context(many, day)
    assert len(ed["shown"]) == build.PACKAGE_ROWS and ed["more"] == 21 - len(ed["shown"])
    assert next(r["rank"] for r in ed["shown"] if r["case"] == "Z") == 1  # un rând din fiecare casetă, înaintea celorlalte
    assert "Z" in [r["case"] for r in ed["shown"]] and ed["when"] == "8–14 iulie 2026" and ed["multi_day"]


def test_every_page_has_the_same_main_menu(raw, statuses, tmp_path, monkeypatch):
    """D-020 A, D-036: Acasă are meniul celorlalte pagini, cu aceleași intrări în aceeași ordine; „România în UE” e acolo o
    ancoră locală, iar „Acasă” singura intrare curentă. „Proceduri” lipsește peste tot când pagina nu e construită."""
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    report, case = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    site = build.build_site([report], glossary, {}, _sanctions(case))

    def menu(html: str) -> list[tuple[str, str, str]]:
        navs = re.findall(r'<nav class="primary-nav" aria-label="Navigare principală">(.*?)</nav>', html, re.S)
        assert len(navs) == 1
        # „Resurse” e un <details> nativ, cu declanșatorul lui și cele patru legături în listă.
        assert len(re.findall(r"<details\b[^>]*>\s*<summary>Resurse.*?</summary>\s*<ul>(?:\s*<li><a [^>]*>[^<]*</a></li>){4}\s*</ul>", navs[0])) == 1
        return re.findall(r'<a href="([^"]*)"(?: aria-current="(\w+)")?>([^<]*)</a>', navs[0])

    labels = ["Acasă", "Directive", "Regulamente", "România în UE", "Sancțiuni", "Infografice", "Pentru presă", "Metodologie"]
    home = menu((site / "index.html").read_text())
    assert [label for _, _, label in home] == labels
    assert [(label, cur) for _, cur, label in home if cur] == [("Acasă", "page")]
    assert next(href for href, _, label in home if label == "România în UE") == "#h-eu"
    directive = f"directiva/{report.directive.celex}"
    for page, root, current in (("registru", "../", [("Directive", "page")]), (directive, "../../", [("Directive", "true")]),
                                ("presa", "../", [("Pentru presă", "page")]), ("confidentialitate", "../", [])):
        got = menu((site / page / "index.html").read_text())
        assert [label for _, _, label in got] == labels, page
        assert [(label, cur) for _, cur, label in got if cur] == current, page
        assert next(href for href, _, label in got if label == "România în UE") == f"{root}index.html#h-eu", page
    missing = (site / "404.html").read_text()
    assert [(label, cur) for _, cur, label in menu(missing)] == [(label, "") for label in labels]
    assert '<li><a href="/registru/">Directive</a>' in missing
    # Numele paginii e același și în breadcrumb-ul din JSON-LD al fișei (D-036).
    crumbs = build.directive_ld(report)[0]["itemListElement"]
    assert [(c["name"], c["item"]) for c in crumbs[:2]] == [("Acasă", f"{build.SITE_URL}/"), ("Directive", f"{build.SITE_URL}/registru/")]
    env = build._env()
    env.globals["state_page"] = True
    assert [label for _, _, label in menu(build.render_home(env, [report], {}))] == labels[:3] + ["Proceduri"] + labels[3:]


def test_decision_keys_join_an_untyped_copy_only_to_a_single_type():
    """build.decision_keys: o copie fără tipul englezesc ia cheia copiei tipizate din aceeași zi cu aceeași formulare,
    numai dacă formularea duce la un singur tip; altfel (alt tip în aceeași zi, altă formulare sau altă zi) cheia ei
    rămâne formularea românească. Ordinea cheilor e ordinea deciziilor."""
    day, other = date(2026, 10, 1), date(2026, 10, 2)

    def dec(when, label, type_en=""):
        return Decision(date=when, stage=Stage.formal_notice, label_ro=label, type_en=type_en)

    decisions = [
        dec(day, "Scrisoare de punere în întârziere", "Letter of formal notice"),
        dec(day, "Scrisoare de punere în întârziere"),  # aceeași decizie, copie veche
        dec(day, "Alt text"),  # altă formulare: decizie separată
        dec(other, "Scrisoare de punere în întârziere"),  # altă zi: decizie separată
        dec(day, "Comun", "Type A"), dec(day, "Comun", "Type B"), dec(day, "Comun"),  # formulare cu două tipuri
        dec(other, "Aviz"), dec(other, "Aviz", "Reasoned opinion"),  # copia fără tip înaintea celei tipizate
        dec(other, "Aviz", "Reasoned opinion"),  # două copii tipizate de același tip: tot un singur tip
    ]
    assert build.decision_keys(decisions) == [
        (day, "Letter of formal notice"), (day, "Letter of formal notice"), (day, "Alt text"),
        (other, "Scrisoare de punere în întârziere"), (day, "Type A"), (day, "Type B"), (day, "Comun"),
        (other, "Reasoned opinion"), (other, "Reasoned opinion"), (other, "Reasoned opinion"),
    ]
    assert build.decision_keys([]) == []
