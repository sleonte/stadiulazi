"""Numerele din opțiunile filtrelor paginii Proceduri, într-un browser adevărat (Playwright, Chromium headless):
„Stadiu”, „Tip de procedură” și „Departamentul Comisiei” urmează celelalte filtre active, nu totalul din ediție.

Lista este randată din șablonul real (templates/proceduri.html), cu proceduri de probă. Fără executabilul Chromium al
lui Playwright (`uv run playwright install --only-shell chromium`), testele se sar.
"""

import shutil
import threading
from datetime import date
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from pipeline import build
from pipeline.models import CASE_KIND_RO, STAGE_LABEL_RO, Case, CaseKind, Decision, Source, Stage, StateCase, StateRecord

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).parent.parent
DAY = date(2026, 11, 21)
SOURCE = Source(label="Registrul Comisiei", url="https://ec.europa.eu/", retrieved=DAY)

# (număr, titlu, stadiu, tip, departament, anul primei decizii)
CASES = [
    ("INFR(2025)0001", "Energy", Stage.formal_notice, CaseKind.non_communication, "Energie", 2025),
    ("INFR(2025)0002", "Water", Stage.reasoned_opinion, CaseKind.non_communication, "Mediu", 2025),
    ("INFR(2025)0003", "Waste", Stage.reasoned_opinion, CaseKind.bad_application, "Mediu", 2025),
    ("INFR(2016)0004", "Water", Stage.case_closed, CaseKind.non_communication, "Mediu", 2016),
    ("INFR(2016)0005", "State aid", Stage.case_closed, CaseKind.other_law, "Concurență", 2016),
]


def _case(number, title, stage, kind, dg, year):
    opened = date(year, 3, 1)
    return StateCase(opened=opened, sources=[SOURCE], case=Case(
        number=number, country="RO", title=title, active=stage != Stage.case_closed, kind=kind, kind_ro=CASE_KIND_RO[kind],
        lead_dg_ro=dg, decisions=[Decision(date=opened, stage=stage, label_ro=STAGE_LABEL_RO[stage])]))


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    out = tmp_path_factory.mktemp("site")
    shutil.copytree(ROOT / "static", out / "static")
    record = StateRecord(country="RO", retrieved=DAY, cases=[_case(*c) for c in CASES],
                         open_by_state={c: 3 for c in build.PROTOCOL_ORDER}, sources=[SOURCE])
    (out / "proceduri").mkdir()
    (out / "proceduri" / "index.html").write_text(
        build._env().get_template("proceduri.html").render(root="../", **build.state_context(record)))
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(out)))
    server.RequestHandlerClass.log_message = lambda *a: None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat: uv run playwright install --only-shell chromium")
        yield b
        b.close()


@pytest.fixture
def page(browser, base):
    context = browser.new_context(base_url=base)
    p = context.new_page()
    yield p
    context.close()


def numbers(page, name):
    """Numărul din fiecare opțiune a unui filtru, după valoare; None pentru o opțiune dezactivată."""
    return page.evaluate("""name => Object.fromEntries(Array.from(document.querySelector(`select[name=${name}]`).options)
        .filter(o => o.value).map(o => [o.value, o.disabled ? null : Number(/ \\((\\d+)\\)$/.exec(o.textContent)[1])]))""", name)


def total(page):
    return int(page.locator("[data-count]").inner_text())


ALL_STAGES = {"open": 3, "fines": None, "referred": None, "reasoned_opinion": 2, "formal_notice": 1, "case_closed": 2}


def test_counts_follow_the_other_filters(page):
    page.goto("/proceduri/")
    assert numbers(page, "stadiu") == ALL_STAGES
    assert numbers(page, "dg") == {"Concurență": 1, "Energie": 1, "Mediu": 3}
    page.select_option('select[name="stadiu"]', "open")
    # Filtrul ales nu își schimbă propriile numere; celelalte îl urmează.
    assert numbers(page, "stadiu") == ALL_STAGES and total(page) == 3
    assert numbers(page, "tip") == {"non_communication": 2, "bad_application": 1, "other_law": None}
    assert numbers(page, "dg") == {"Concurență": None, "Energie": 1, "Mediu": 2}
    # Numărul nu intră în descrierea filtrelor active.
    assert page.locator("[data-active]").inner_text() == "Filtre active: Stadiu: Orice procedură deschisă"
    page.select_option('select[name="an"]', "2016")
    assert numbers(page, "stadiu") == {"open": 0, "fines": None, "referred": None, "reasoned_opinion": None,
                                       "formal_notice": None, "case_closed": 2}
    assert total(page) == 0
    page.click("[data-clear]")
    page.wait_for_function("document.querySelector('[data-count]').textContent === '5'")
    assert numbers(page, "stadiu") == ALL_STAGES


def test_counts_follow_the_search_and_equal_the_results(page):
    page.goto("/proceduri/?q=water")
    assert numbers(page, "dg") == {"Concurență": None, "Energie": None, "Mediu": 2}
    page.goto("/proceduri/?an=2025&tip=non_communication")
    for name in ("stadiu", "dg"):
        for value, n in numbers(page, name).items():
            if n is not None:
                page.select_option(f'select[name="{name}"]', value)
                assert total(page) == n, (name, value)
        page.select_option(f'select[name="{name}"]', "")


def test_back_restores_a_filter_whose_option_was_disabled_meanwhile(page):
    page.goto("/proceduri/?dg=Concurență")
    page.click('[data-year-link="2025"]')  # an ascuns de filtru: intrare nouă în istoric, fără filtre
    page.select_option('select[name="stadiu"]', "open")
    assert numbers(page, "dg")["Concurență"] is None
    page.go_back()
    page.wait_for_function("document.querySelector('[data-count]').textContent === '1'")
    assert page.input_value('select[name="dg"]') == "Concurență" and numbers(page, "dg")["Concurență"] == 1


def test_shared_address_with_an_empty_stage_shows_zero(page):
    page.goto("/proceduri/?stadiu=fines")
    assert page.input_value('select[name="stadiu"]') == "fines" and total(page) == 0
    assert numbers(page, "stadiu")["fines"] == 0
    page.goto("/proceduri/?stadiu=necunoscut")
    assert page.input_value('select[name="stadiu"]') == "" and total(page) == 5
