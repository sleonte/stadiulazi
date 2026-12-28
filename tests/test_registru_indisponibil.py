"""O rulare în care registrul Comisiei nu răspunde (pipeline/registru_anterior.py): când se oprește întrebarea lui, din
ce arhivă se iau procedurile, ce zi poartă ele și ce spun paginile, exporturile și raportul schimbărilor."""

import csv
import hashlib
import io
import json
import re
import subprocess
import tarfile
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
import yaml

from pipeline import build, changes, content, registru_anterior, run, themis
from pipeline.models import DirectiveReport
from pipeline.status import all_statuses
from test_pipeline import CONTENT, DAY, _reg_bulk, _sanctions, _sanctions_report, _sparql, _state_bulk, raw, statuses  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
D0 = DAY - timedelta(days=2)  # ultima zi în care registrul a răspuns


@pytest.fixture(autouse=True)
def _breaker(monkeypatch):
    themis.start()
    monkeypatch.setattr(themis._DOWN, "wait", lambda _: None)
    yield
    themis.start()


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


ONE = {"pageNumber": 0, "pageSize": 1, "totalRows": 74, "records": [{"memberState": "România", "activeInfringementCase": "Da"}]}


# --- Când e socotit căzut ------------------------------------------------------------------------------------------

def test_the_first_request_given_up_stops_all_the_others():
    calls = []

    def refuse(request):
        calls.append(request)
        raise httpx.ConnectTimeout("fără răspuns")

    with _client(refuse) as client:
        with pytest.raises(themis.RegisterDown, match="ConnectTimeout"):
            themis._post(client, {})
        assert len(calls) == themis.RETRIES
        with pytest.raises(themis.RegisterDown, match="ConnectTimeout: fără răspuns"):  # nicio cerere în plus: lanțul de reîncercări nu se reia
            themis._post(client, {})
        assert len(calls) == themis.RETRIES
        assert themis.responds(client) is False and len(calls) == themis.RETRIES + 1


def test_a_passing_error_is_retried_and_responds_clears_the_breaker():
    answers = [httpx.Response(503), httpx.Response(200, json={"ok": 1}), httpx.Response(200, json=ONE), httpx.Response(200, json={"ok": 2})]
    with _client(lambda _: answers.pop(0)) as client:
        assert themis._post(client, {}) == {"ok": 1}
        themis._DOWN.set()
        assert themis.responds(client) is True and not themis._DOWN.is_set()
        with pytest.raises(ValueError, match="chei neașteptate"):  # un răspuns neașteptat nu e nici căzut, nici în regulă
            themis.responds(client)


def test_the_time_given_to_the_registry_is_limited(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(themis.time, "monotonic", lambda: clock[0])
    with _client(lambda _: httpx.Response(200, json={})) as client:
        themis._post(client, {})
        clock[0] = themis.BUDGET_SECONDS + 1
        with pytest.raises(themis.RegisterDown, match="25 de minute"):
            themis._post(client, {})


def test_an_unexpected_answer_is_not_a_registry_that_is_down():
    with _client(lambda _: httpx.Response(200, text="<html>")) as client:
        with pytest.raises(ValueError):
            themis._post(client, {})
    assert not themis._DOWN.is_set()


# --- Reluarea preluării --------------------------------------------------------------------------------------------

def _archive(root: Path, day: date, retrieved: date | None = None, scanned: date | None = None, answers=("32023L2225",), **files):
    registry = root / day.isoformat() / "_registry"
    registry.mkdir(parents=True)
    scanned = (scanned or day).isoformat()
    bulk = {"themis_open_scan": {"rule": run.SCAN_RULE, "scanned": scanned, "asked": ["32011R1178", "32023L2225", "32024R0001"],
                                 "asked_on": {"32011R1178": scanned, "32023L2225": scanned, "32024R0001": scanned},
                                 "cases": {"32023L2225": [{"n": 1}], "32011R1178": [{"n": 2}]}},
            "themis_regulations": {"32011R1178": {"themis_ro": "r", "themis_en": "r"}},
            "themis_delegated": {}, "themis_state": {"code": "RO", "marca": day.isoformat()}} | files
    if retrieved:
        bulk[registru_anterior.MARK] = {"retrieved": retrieved.isoformat(), "on": day.isoformat(), "error": "x", "kept_asked": {}}
    for name, data in bulk.items():
        (registry / f"{name}.json").write_text(json.dumps(data))
    for celex in answers:
        (registry.parent / celex).mkdir()
        for lang in ("themis_ro", "themis_en"):
            (registry.parent / celex / f"{lang}.json").write_text(json.dumps({"celex": celex, "zi": day.isoformat()}))


@pytest.fixture
def folders(tmp_path, monkeypatch):
    raw_, processed = tmp_path / "raw", tmp_path / "processed"
    raw_.mkdir()
    processed.mkdir()
    monkeypatch.setattr(run, "RAW", raw_)
    monkeypatch.setattr(run, "PROCESSED", processed)
    return raw_, processed


def _load(folders, day=DAY):
    return registru_anterior.load(*folders, day, themis.RegisterDown("ConnectTimeout"), run.SCAN_RULE, run.SCAN_FALLBACK_MAX_DAYS)


def test_fetch_starts_again_without_the_registry(folders, monkeypatch, capsys):
    _archive(folders[0], D0)
    calls = []

    def fetch(day, previous=None):
        calls.append(previous)
        if previous is None:
            raise themis.RegisterDown("ConnectTimeout")
        return {}, {}

    monkeypatch.setattr(run, "_fetch", fetch)
    assert run.fetch_raw(DAY) == ({}, {})
    assert calls[0] is None and calls[1].retrieved == D0 and calls[1].answers["32023L2225"]["themis_ro"]["zi"] == D0.isoformat()
    assert f"NU RĂSPUNDE (ConnectTimeout): preluarea se reia fără el, cu procedurile preluate la {D0}" in capsys.readouterr().out


def test_an_unexpected_answer_still_stops_the_run(folders, monkeypatch):
    _archive(folders[0], D0)

    def fetch(day, previous=None):
        assert previous is None
        raise ValueError("răspuns neașteptat al registrului")

    monkeypatch.setattr(run, "_fetch", fetch)
    with pytest.raises(ValueError, match="neașteptat"):
        run.fetch_raw(DAY)


def test_without_an_archive_the_run_stops(folders):
    with pytest.raises(themis.RegisterDown, match="nicio arhivă brută"):
        _load(folders)


def test_the_day_of_the_last_real_answer_is_kept_from_run_to_run(folders):
    """Arhiva unei rulări fără registru poate fi sursă, dar poartă ziua răspunsurilor, nu ziua ei; vechimea se socotește
    de la ele."""
    last = D0 - timedelta(days=registru_anterior.MAX_DAYS - 2)
    _archive(folders[0].parent / "raw-anterior", D0, retrieved=last)
    previous = _load(folders)
    assert previous.retrieved == last and (DAY - last).days == registru_anterior.MAX_DAYS
    assert previous.mark(DAY, {}, ["32023L2225", "32026R0009"]) == {
        "retrieved": last.isoformat(), "on": DAY.isoformat(), "error": "ConnectTimeout", "kept_asked": {}, "unasked": ["32026R0009"]}
    with pytest.raises(themis.RegisterDown, match="vechime în zile: 15; cel mult 14"):
        _load(folders, DAY + timedelta(days=1))


def test_the_newest_answers_win_over_the_newest_archive(folders):
    _archive(folders[0], D0)
    _archive(folders[0], D0 + timedelta(days=1), retrieved=D0 - timedelta(days=3))
    assert _load(folders).retrieved == D0


def test_answers_older_than_the_pages_or_an_old_weekly_scan_stop_the_run(folders):
    _archive(folders[0], D0)
    page = folders[1] / "32023L2225.json"
    page.write_text(json.dumps({"retrieved": DAY.isoformat(), "register_retrieved": D0.isoformat()}))
    assert _load(folders).retrieved == D0
    page.write_text(json.dumps({"retrieved": (D0 + timedelta(days=1)).isoformat()}))  # un raport de dinainte de register_retrieved
    with pytest.raises(themis.RegisterDown, match="mai vechi decât procedurile de pe paginile"):
        _load(folders)


def test_an_old_weekly_scan_stops_the_run(folders):
    _archive(folders[0], D0, scanned=DAY - timedelta(days=run.SCAN_FALLBACK_MAX_DAYS + 1))
    with pytest.raises(themis.RegisterDown, match="verificarea săptămânală arhivată"):
        _load(folders)


def test_the_weekly_scan_keeps_only_the_acts_listed_today(folders):
    _archive(folders[0], D0)
    previous = _load(folders)
    scan = previous.open_scan(["32023L2225", "32026L0001"])
    assert scan["asked"] == ["32023L2225"] and list(scan["cases"]) == ["32023L2225"] == list(scan["asked_on"])
    # Un regulament pierdut azi de Cellar: ce știa verificarea; despre unul neîntrebat nu se spune nimic.
    assert previous.kept(["32011R1178", "32024R0001", "32026R0009"]) == (
        {"32011R1178": [{"n": 2}]}, {"32011R1178": D0.isoformat(), "32024R0001": D0.isoformat()})


# --- Actele despre care registrul nu a fost întrebat ----------------------------------------------------------------

def _mark(register: date = D0, day: date = DAY) -> dict:
    return {registru_anterior.MARK: {"retrieved": register.isoformat(), "on": day.isoformat(), "error": "ConnectTimeout", "kept_asked": {}, "unasked": []}}


def test_a_new_directive_the_registry_was_not_asked_about_is_left_out(monkeypatch, capsys):
    monkeypatch.setattr(run, "select", lambda bulk, day: {"32023L2225": "deadline", "32026L0001": "deadline"})
    answers = {"32023L2225": {"themis_ro": {"records": []}, "themis_en": {"records": []}}}
    empty = {"results": {"bindings": []}}
    names = ("cellar_deadline_notes", "cellar_metadata", "cellar_titles", "cellar_titles_en", "cellar_measures", "cellar_date_notes",
             "cellar_registry", "cellar_eli")
    bulk = {name: empty for name in names}
    with pytest.raises(ValueError, match="32026L0001: fără răspuns Themis arhivat"):
        run.per_directive_raw(bulk, answers, DAY, {})
    try:
        out = run.per_directive_raw(bulk | _mark(), answers, DAY, {})
    except KeyError as missing:  # numele unui răspuns Cellar nou
        pytest.fail(f"lipsește {missing} din arhiva de probă")
    assert list(out) == ["32023L2225"]
    assert "lipsesc din această rulare: 32026L0001" in capsys.readouterr().out


def test_a_regulation_without_answers_is_not_shown_as_without_cases(raw, capsys):
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    bulk = _reg_bulk(raw, {"32019R0317": brief, "32023R1114": brief})
    before = {r.regulation.celex: r for r in run.regulation_reports(bulk, DAY, {})}
    late = {r.regulation.celex: r for r in run.regulation_reports(bulk | _mark(), DAY, {})}
    assert set(late) == set(before)
    for r in late.values():
        assert (r.retrieved, r.register_day) == (DAY, D0)
        register = [s.retrieved for st in r.statuses for s in st.sources if "infringement" in str(s.url)]
        assert register and max(register) <= D0
    gone = next(c for c, r in before.items() if r.cases_fetched)
    answers = {c: v for c, v in bulk["themis_regulations"].items() if c != gone}
    with pytest.raises(ValueError, match="fără răspuns Themis arhivat"):
        run.regulation_reports(bulk | {"themis_regulations": answers}, DAY, {})
    rest = {r.regulation.celex: r for r in run.regulation_reports(bulk | _mark() | {"themis_regulations": answers}, DAY, {})}
    assert gone not in rest or not rest[gone].cases_fetched  # lipsește, sau arată numai verificarea săptămânală
    assert gone in capsys.readouterr().out
    # Intrat în liste după ultima întrebare a registrului (numai cu măsuri, sau numai cu un termen): lipsește și el.
    def shown(mark, themis_raw, cases):
        scan = bulk["themis_open_scan"] | {"cases": cases}
        reports = run.regulation_reports(bulk | mark | {"themis_regulations": themis_raw, "themis_open_scan": scan}, DAY, {})
        return {r.regulation.celex: r for r in reports}

    assert set(shown(_mark(), {}, {})) == {"32023R1804"}  # cel cu termen, cu răspunsul verificării săptămânale
    new = _mark()
    new[registru_anterior.MARK]["unasked"] = ["32023R1804"]
    assert shown(new, {}, {}) == {}
    # Numai verificarea săptămânală a eșuat: același regulament nou lipsește, fără marcajul întregii rulări.
    scan = bulk["themis_open_scan"] | {"fallback": {"on": "2026-10-04", "error": "x", "unasked": ["32023R1804"]}}
    assert "32023R1804" not in {r.regulation.celex for r in run.regulation_reports(bulk | {"themis_open_scan": scan}, DAY, {})}
    # Cu termen, cu răspunsul verificării și cu măsuri apărute azi: măsurile rămân, cardul dă termenele și ziua verificării.
    both = {"cellar_regulations_measures": _sparql([{"celex": "32023R1804"}]), "reg_measures": _measures("32023R1804")}
    fresh = shown(_mark() | both, {}, {})["32023R1804"]
    assert not fresh.cases_fetched and any(s.measures for s in fresh.statuses)
    context = build.regulation_card_context(fresh, {})
    assert context["any_status"] is False and context["scanned"] == date(2026, 10, 1) and context["shown_deadlines"]
    # Un regulament rămas numai cu termenul își păstrează procedurile arhivate.
    kept = shown(_mark(), {"32023R1804": bulk["themis_regulations"]["32023R1114"]}, {})["32023R1804"]
    assert kept.cases_fetched and any(s.cases for s in kept.statuses) and kept.register_day == D0


def _measures(celex):
    return _sparql([{"celex": celex, "m": "72023R1804ROU_1", "celex7": "72023R1804ROU_1", "title": "Lege", "country":
                     "http://publications.europa.eu/resource/authority/country/ROU"}])


def test_answers_of_an_act_lost_for_a_day_are_carried(folders):
    """Cellar pierde un act chiar în ziua fără registru: procedurile lui rămân pentru rularea de după."""
    last = D0.isoformat()
    _archive(folders[0], DAY - timedelta(days=1), retrieved=D0, answers=(),
             themis_carried={"32023L2225": {"themis_ro": last, "themis_en": last}})
    assert _load(folders).answers["32023L2225"]["themis_ro"] == last
    # La fel ce a răspuns verificarea săptămânală despre el: revenit în liste, nu trece drept neîntrebat.
    whole = _load(folders)
    registry = folders[0] / (DAY - timedelta(days=1)).isoformat() / "_registry"
    (registry / "themis_open_scan.json").write_text(json.dumps(whole.open_scan(["32023L2225"])))
    assert _load(folders).mark(DAY, {}, ["32024R0001"])["unasked"] == ["32024R0001"]
    (registry / f"{registru_anterior.CARRIED_SCAN}.json").write_text(json.dumps(whole.scan))
    assert _load(folders).mark(DAY, {}, ["32024R0001"])["unasked"] == []


def test_the_answer_about_a_regulation_lost_yesterday_survives_its_return(folders, monkeypatch, capsys):
    """Ieri, pierdut de Cellar și întrebat separat (themis_kept_scan); azi e din nou în liste, iar registrul a căzut, cu
    totul sau numai pentru verificarea săptămânală: nu trece drept neîntrebat, deci pagina nu i se șterge."""
    before, lost = DAY - timedelta(days=1), "32026R1030"
    case = [{"number": "INFR(2026)1", "state": "Romania", "type": "LFN"}]
    base = {"rule": run.SCAN_RULE, "scanned": D0.isoformat(), "asked": ["32024R0001", lost], "cases": {lost: [{"vechi": 1}]}}
    for found in ({}, {lost: case}):  # ce a spus ieri registrul are întâietate față de verificarea mai veche
        merged = registru_anterior.with_kept(base, found, {lost: before.isoformat()})
        assert merged["asked"] == ["32024R0001", lost] and merged["asked_on"] == {lost: before.isoformat()} and merged["cases"] == found
    assert registru_anterior.with_kept(base, {}, {}) == base and base["cases"] == {lost: [{"vechi": 1}]}
    failed = base | {"asked": ["32024R0001"], "cases": {}, "fallback": {"on": "x", "error": "x", "unasked": [lost, "32024R0002"]}}
    assert registru_anterior.with_kept(failed, {}, {lost: "x"})["fallback"]["unasked"] == ["32024R0002"]
    # Registrul căzut cu totul: și dintr-o arhivă în care răspunsul e numai în themis_kept_scan.
    _archive(folders[0], before, themis_kept_scan={lost: case}, cellar_kept={lost: ["deadline"]})
    previous = _load(folders)
    assert previous.mark(DAY, {}, [lost])["unasked"] == []
    today = previous.open_scan([lost])
    assert today["asked"] == [lost] and today["cases"] == {lost: case} and today["asked_on"] == {lost: before.isoformat()}
    # Numai verificarea săptămânală eșuează, cu cea arhivată ieri (în care run._fetch a pus răspunsul).
    path = folders[0] / before.isoformat() / "_registry" / "themis_open_scan.json"
    path.write_text(json.dumps(merged | {"scanned": (DAY - timedelta(days=10)).isoformat()}))

    def down(client, celexes):
        raise httpx.ConnectTimeout("fără răspuns")
    monkeypatch.setattr(run.themis, "scan_open_cases", down)
    scan = run._open_case_scan(None, ["32024R0001", lost], DAY)
    assert scan["fallback"]["unasked"] == [] and scan["asked_on"] == {lost: before.isoformat()} and scan["cases"] == {lost: case}
    import inspect
    fetch = inspect.getsource(run._fetch)
    assert fetch.index("previous.kept(") < fetch.index("registru_anterior.with_kept(") < fetch.index("regs = select_regulations(bulk, day)")


@pytest.mark.parametrize("bad", ["alt stat", "tip necunoscut"])
def test_a_bad_answer_is_remembered_when_the_next_request_fails(raw, bad):
    """Răspunsul RO al României e greșit, iar cererea EN nu mai primește răspuns: greșeala nu se pierde."""
    state = _state_bulk(raw)["themis_state"]
    answer = json.loads(json.dumps(state["themis_ro"]))
    if bad == "alt stat":
        answer["records"][0]["memberState"] = "Bulgaria"
    else:
        answer.pop("pageSize")

    def reply(request):
        if json.loads(request.content)["langCode"] == "EN":
            raise httpx.ConnectTimeout("fără răspuns")
        return httpx.Response(200, json=answer)

    with _client(reply) as client:
        with pytest.raises(ValueError):
            themis.fetch_state(client, "RO", "RO")
        with pytest.raises(themis.RegisterDown):
            themis.fetch_state(client, "RO", "EN")
    assert isinstance(themis.invalid(), ValueError)


def test_an_unexpected_answer_wins_over_a_registry_that_goes_down_after_it(folders, monkeypatch):
    _archive(folders[0], D0)

    def fetch(day, previous=None):
        assert previous is None
        with pytest.raises(ValueError):
            themis.checked(themis.check_response, {"altceva": 1}, "32023L2225")
        raise themis.RegisterDown("ConnectTimeout")

    monkeypatch.setattr(run, "_fetch", fetch)
    with pytest.raises(ValueError, match="chei neașteptate"):
        run.fetch_raw(DAY)


def test_a_later_run_with_the_registry_drops_the_mark(folders):
    """În aceeași zi: arhiva ei e rescrisă, iar --offline și o rezervă nu mai trebuie să o ia drept una fără registru."""
    run.archive(DAY, _mark(), {"32011L0007": {}, "32023L2225": {}})
    assert run.load_latest_raw()[0][registru_anterior.MARK]
    run.archive(DAY, {"themis_state": {}}, {"32023L2225": {}})
    bulk, per_celex, _ = run.load_latest_raw()
    assert registru_anterior.MARK not in bulk and list(per_celex) == ["32023L2225"]  # nici răspunsurile vechi ale altui act


# --- Raportul schimbărilor și verificările dispecerului --------------------------------------------------------------

def test_registry_counts_say_that_the_registry_did_not_answer(raw):
    bulk = _state_bulk(raw)
    assert "open" in run.registry_counts(bulk, DAY)
    assert run.registry_counts(bulk | _mark(), DAY) == {"unavailable": True, "retrieved": D0.isoformat()}
    # A doua rulare a unei zile în care registrul a răspuns: numerele sunt ale zilei.
    same = run.registry_counts(bulk | _mark(DAY), DAY)
    assert same == run.registry_counts(bulk, DAY) | {"down": True, "retrieved": DAY.isoformat()}
    empty = changes.snapshot(DAY, [], [], None, None, None, registry=run.registry_counts(bulk, DAY))
    assert [c["kind"] for c in changes.diff(empty, empty | {"registry": same})] == ["register_down"]


def test_the_day_report_says_it_and_real_changes_wait_for_the_registry(raw, statuses):
    from pipeline import cellar
    from pipeline.run import make_directive
    from test_pipeline import ENTRY
    d = make_directive(ENTRY, raw, DAY)
    cases = themis.parse_cases(raw["themis_ro"], raw["themis_en"])
    measures = cellar.parse_measures(raw["cellar_measures"])

    def snap(day, register, cases, registry=None):
        r = DirectiveReport(directive=d, retrieved=day, register_retrieved=register, statuses=all_statuses(d, measures, cases, day, register))
        return changes.snapshot(day, [r.model_dump(mode="json")], [], None, None, None, registry=registry)

    down = {"unavailable": True, "retrieved": D0.isoformat()}
    before, late = snap(D0, D0, cases[1:]), snap(DAY, D0, cases[1:], down)
    found = changes.diff(before, late)
    assert [c["kind"] for c in found] == ["register_down"]  # nicio schimbare falsă
    assert f"preluate la {D0}" in changes.line(found[0]) and changes.alerting(found[0])
    back = changes.diff(late, snap(DAY + timedelta(days=1), DAY + timedelta(days=1), cases))
    assert "case_new" in {c["kind"] for c in back} and "register_down" not in {c["kind"] for c in back}


# --- Paginile, imaginile și exporturile -----------------------------------------------------------------------------

@pytest.fixture
def make_site(raw, statuses, tmp_path, monkeypatch):
    from pipeline import cellar

    def make(register: date) -> Path:
        out = tmp_path / register.isoformat()
        monkeypatch.setattr(build, "SITE", out)
        monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
        monkeypatch.setattr(run, "TEXTS", tmp_path)
        report, case = _sanctions_report(raw, statuses)
        measures = cellar.parse_measures(raw["cellar_measures"])
        cases = [c for s in report.statuses for c in s.cases]
        report = report.model_copy(update={"register_retrieved": register,
                                           "statuses": all_statuses(report.directive, measures, cases, DAY, register)})
        late = _mark(register) if register != DAY else {}
        brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
        regulations = run.regulation_reports(_reg_bulk(raw, {"32019R0317": brief, "32023R1114": brief}) | late, DAY, {})
        record = run.state_record(_state_bulk(raw) | late, DAY, [report], regulations)
        glossary = content.load_glossary(CONTENT / "glossary.yaml")
        return build.build_site([report], glossary, {}, _sanctions(case), regulations=regulations, state=record)
    return make


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html))


BOTH = "Datele EUR-Lex sunt din 4 octombrie 2026. Datele din registrul Comisiei sunt din 2 octombrie 2026."
BAND = "Registrul Comisiei nu a răspuns la actualizare. Afișăm procedurile preluate la 2 octombrie 2026. Datele EUR-Lex sunt din 4 octombrie 2026."


def test_every_page_gives_each_source_its_own_day(make_site):
    site = make_site(D0)
    pages = [p for p in site.rglob("*.html") if 'class="masthead shell' in p.read_text()]
    assert len(pages) > 15
    for page in pages:
        text = _text(page.read_text())
        # Un regulament cunoscut numai din verificarea săptămânală dă ziua ei, peste tot pe pagină și pe card.
        weekly = page.parent.name == "32023R1804"
        assert (BAND.replace("la 2 octombrie", "la 1 octombrie") if weekly else BAND) in text and "Când ceva nu merge" in text, page
        if weekly:
            card = _text((page.parent / "infografic.html").read_text())
            assert "2 octombrie" not in text + card and card.count("1 octombrie 2026") == 2 and "registrul Comisiei sunt din 1 octombrie" in text
        assert "Date la 4 octombrie 2026" not in text and "la 4 oct. 2026EUR-Lex" not in text, page
    for path in ("index.html", "registru/index.html", "regulamente/index.html", "presa/index.html", "metodologie/index.html",
                 "infografice/index.html", "sanctiuni/index.html", "directiva/32023L2225/index.html", "regulament/32019R0317/index.html",
                 "infografice/romania-pe-scurt/index.html", "infografice/directive-in-ue27/index.html"):
        assert BOTH in _text((site / path).read_text()), path
    file = (site / "directiva/32023L2225/index.html").read_text()
    assert 'Stadiul României</h2> <span data-volatil>la <time datetime="2026-10-02">' in file
    assert re.search(r'og:image:alt" content="[^"]*' + re.escape(BOTH), file) and re.search(r'aria-label="Cardul de distribuit[^"]*' + re.escape(BOTH), file)
    assert "În ediția din 4 octombrie 2026, procedurile afișate sunt cele preluate la 2 octombrie 2026." in _text(
        (site / "cum-se-actualizeaza/index.html").read_text())


def test_the_card_and_its_alternative_text_agree_for_a_regulation_never_asked_about(raw, tmp_path, monkeypatch):
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    report = next(r for r in run.regulation_reports(_reg_bulk(raw, {}), DAY, {}) if r.regulation.celex == "32023R1804")
    report = report.model_copy(update={"scanned": None})
    env = build._env()
    env.globals.update(late_register=D0, edition=DAY)
    build.write_regulations(env, [report], {}, DAY, content.load_glossary(CONTENT / "glossary.yaml"))
    folder, said = tmp_path / "site" / "regulament" / "32023R1804", build.dates_said(DAY, D0)
    assert (folder / "index.html").read_text().count(said) == 2
    assert said.replace(". Datele", ".Datele") in _text((folder / "infografic.html").read_text())


def test_images_and_quotes_give_each_source_its_own_day(make_site):
    site = make_site(D0)
    for path in ("infografice/scurt.html", "infografice/ue27.html", "infografice/stadii.html", "directiva/32023L2225/infografic.html"):
        assert BOTH in _text((site / path).read_text()).replace("2026.Datele", "2026. Datele"), path
    assert "deciziile merg până la 2 octombrie 2026" in (site / "flux.xml").read_text()
    procedures = _text((site / "infografice/proceduri.html").read_text())  # numai din registru
    assert "Date la 2 octombrie 2026." in procedures and "4 octombrie" not in procedures and "data ediției" not in procedures
    page = _text((site / "infografice/romania-pe-scurt/index.html").read_text())
    assert "La 4 octombrie 2026 (registrul Comisiei: 2 octombrie 2026), " in page
    press = (site / "presa/index.html").read_text()
    assert "date preluate la 4 octombrie 2026; registrul Comisiei, la 2 octombrie 2026 (Stadiu la zi" in press
    assert "consultat la 2 octombrie 2026" in _text(press)


def test_exports_carry_the_day_of_the_registry(make_site):
    site = make_site(D0)
    data = json.loads((site / "date/32023L2225.json").read_text())
    assert (data["preluat_la"], data["registru_preluat_la"]) == ("2026-10-04", "2026-10-02")
    for path in ("date/toate.csv", "date/32023L2225.csv"):
        rows = list(csv.DictReader(io.StringIO((site / path).read_text())))
        assert {(r["preluat_la"], r["registru_preluat_la"]) for r in rows} == {("2026-10-04", "2026-10-02")}, path
    rows = list(csv.DictReader(io.StringIO((site / "date/regulamente.csv").read_text())))
    assert all(r["registru_verificat_la"] <= "2026-10-02" for r in rows if r["proceduri_inchise_preluate"] == "da")


def test_an_ordinary_edition_says_nothing_about_it_and_keeps_its_fingerprints(make_site):
    late, usual = make_site(D0), make_site(DAY)
    for page in usual.rglob("*.html"):
        html = page.read_text()
        assert "data-register-late" not in html and "Datele din registrul Comisiei sunt din" not in html, page
    assert "2 octombrie 2026" not in _text((usual / "index.html").read_text())
    # Lipsa registrului nu dă paginilor directivelor o dată nouă a ultimei schimbări: zilele preluării sunt volatile.
    prints = [json.loads((s / "indexare-amprente.json").read_text())["pagini"] for s in (late, usual)]
    differ = {u.removeprefix(build.SITE_URL) for u in prints[1] if prints[0][u]["h"] != prints[1][u]["h"]}
    assert not [u for u in differ if u.startswith(("/directiva/", "/registru/", "/regulament"))], differ


# --- Rezerva adusă de daily.yml ---------------------------------------------------------------------------------------

def _tar(path: Path, names: dict[str, str], link: str | None = None) -> str:
    with tarfile.open(path, "w:gz") as tar:
        for name, text in names.items():
            info = tarfile.TarInfo(name)
            info.size = len(text)
            tar.addfile(info, io.BytesIO(text.encode()))
        if link:
            info = tarfile.TarInfo(link)
            info.type, info.linkname = tarfile.SYMTYPE, "/etc"
            tar.addfile(info)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _unpack(folder, sha, dest):
    return subprocess.run([ROOT / "scripts/arhiva_anterioara.sh", folder, sha, dest], capture_output=True, text=True)  # noqa: S603


def test_the_previous_archive_is_checked_before_it_is_unpacked(tmp_path):
    good = {"2026-10-02/_registry/themis_state.json": "{}", "2026-10-02/32023L2225/themis_ro.json": "{}"}
    folder, dest = tmp_path / "in", tmp_path / "raw-anterior"
    folder.mkdir()
    archive = folder / "raw-2026-10-02.tar.gz"
    sha = _tar(archive, good)
    r = _unpack(folder, sha, dest)
    assert r.returncode == 0, r.stderr
    assert (dest / "2026-10-02/_registry/themis_state.json").read_text() == "{}"
    assert _unpack(folder, "0" * 64, dest).returncode == 1
    for names, link in ((good | {"altundeva/x": ""}, None), (good | {"2026-10-02/../x": ""}, None), (good, "2026-10-02/leg")):
        r = _unpack(folder, _tar(archive, names, link), dest)
        assert r.returncode == 1 and "intrare neașteptată" in r.stderr, (names, link)
    assert (dest / "2026-10-02/_registry/themis_state.json").exists()  # un refuz nu atinge rezerva de dinainte
    (folder / "raw-2026-10-01.tar.gz").write_bytes(b"")
    assert _unpack(folder, sha, dest).returncode == 1


def test_daily_brings_the_previous_archive_without_ever_stopping_on_it():
    jobs = yaml.safe_load((ROOT / ".github/workflows/daily.yml").read_text())["jobs"]
    job, build_job = jobs["anterior"], jobs["build"]
    assert job["permissions"] == {"contents": "read", "actions": "read"} and "secrets." not in yaml.safe_dump(job)
    assert all(s.get("continue-on-error") for s in job["steps"] if "uses" in s or "ultima_publicare" in s["run"])
    assert job["continue-on-error"] is True and "!cancelled()" in build_job["if"] and "needs.due.result == 'success'" in build_job["if"]
    assert "anterior" in build_job["needs"] and "actions" not in build_job.get("permissions", {})
    steps = {s.get("name"): s for s in build_job["steps"]}
    for name in ("Descarcă arhiva brută anterioară", "Pregătește rezerva registrului"):
        assert steps[name]["continue-on-error"] is True
    assert steps["Pregătește rezerva registrului"]["run"].endswith("data/raw-anterior")
    assert registru_anterior._folders(ROOT / "nicaieri" / "raw") == []


def test_the_card_with_two_days_keeps_the_height_of_its_header(make_site):
    """Al treilea rând din antet nu ia loc grupelor de state: altfel un card plin ar depăși planșa și ar opri rularea
    (directiva 91/676, 2026-12-25)."""
    sync_api = pytest.importorskip("playwright.sync_api")
    sites = {"late": make_site(D0), "usual": make_site(DAY)}
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync_api.Error as e:  # publica.yml și daily.yml rulează testele înainte să instaleze Chromium
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat")
        page = browser.new_page(viewport={"width": 1200, "height": 630})
        heights = {}
        for name, site in sites.items():
            page.goto((site / "directiva/32023L2225/infografic.html").as_uri())
            heights[name] = page.evaluate("document.fonts.ready.then(() => document.querySelector('.masthead').offsetHeight)")
        browser.close()
    assert heights["late"] == heights["usual"], heights
