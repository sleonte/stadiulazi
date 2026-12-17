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


# --- Legătura permanentă a unei proceduri (D-024) ---

def _row(page, anchor):
    return page.evaluate("""(id) => { const e = document.getElementById(id); return {open: e.open, hidden: e.closest("li").hidden,
        focus: document.activeElement === e.querySelector("summary")}; }""", anchor)


def test_permanent_link_opens_the_row_and_keeps_compatible_filters(page):
    page.goto("/proceduri/?stadiu=reasoned_opinion#infr-2025-0002")
    page.wait_for_function("document.getElementById('infr-2025-0002').open && document.activeElement.tagName === 'SUMMARY'")
    assert _row(page, "infr-2025-0002") == {"open": True, "hidden": False, "focus": True}
    assert page.url.endswith("?stadiu=reasoned_opinion#infr-2025-0002")
    assert page.locator("[data-count]").inner_text() == "2" and not page.locator("[data-case-note]").is_visible()
    # un filtru nou scoate procedura din adresă: filtrele hotărăsc ce se vede
    page.select_option("select[name=stadiu]", "")
    assert page.url.endswith("/proceduri/")


def test_permanent_link_clears_filters_that_hide_the_row(page):
    page.goto("/proceduri/?stadiu=reasoned_opinion#infr-2016-0004")
    page.wait_for_function("document.getElementById('infr-2016-0004').open")
    assert page.url.endswith("/proceduri/#infr-2016-0004")
    page.wait_for_function("document.querySelector('[data-case-note]').textContent")
    assert page.locator("[data-case-note]").inner_text() == "Filtrele au fost șterse pentru a afișa procedura din legătură."
    assert page.locator("[data-count]").inner_text() == str(len(CASES))
    page.fill("input[name=q]", "State")  # filtrul nou ia și nota
    page.wait_for_function("document.querySelector('[data-case-note]').hidden")


def test_permanent_link_followed_from_a_filtered_view_and_back(page):
    page.goto("/proceduri/?stadiu=reasoned_opinion")
    page.locator("#infr-2025-0003 > summary").click()
    # adresa de copiat: canonică și fără filtre, de oriunde se citește pagina; aici se deschide pe serverul testului
    href = page.locator("#infr-2025-0003 .case-perma").get_attribute("href")
    assert href == build.SITE_URL + "/proceduri/#infr-2025-0003"
    page.goto("/proceduri/#infr-2025-0003")
    page.wait_for_url("**/proceduri/#infr-2025-0003")
    page.wait_for_function("document.getElementById('infr-2025-0003').open")
    assert page.locator("[data-count]").inner_text() == str(len(CASES))
    page.go_back()
    page.wait_for_function("document.querySelector('[data-count]').textContent === '2'")
    assert page.url.endswith("?stadiu=reasoned_opinion")


def test_permanent_link_to_a_case_missing_from_the_edition(page):
    page.goto("/proceduri/#infr-2031-0001")
    note = page.locator("[data-case-note]")
    note.wait_for(state="visible")
    page.wait_for_function("document.activeElement === document.querySelector('[data-case-note]')")
    assert "Procedura INFR(2031)0001 nu figurează în această ediție." in note.inner_text()
    assert note.locator("a").get_attribute("href").endswith("refId=INFR(2031)0001")


def test_link_to_a_card_opens_its_row(page):
    """#card-infr-… (saltul de pe telefon) deschide rândul și când un filtru îl ascunde; fără card, focusul ia rândul."""
    page.goto("/proceduri/?stadiu=reasoned_opinion#card-infr-2016-0004")
    page.wait_for_function("document.getElementById('infr-2016-0004').open && document.activeElement.tagName === 'SUMMARY'")
    assert page.url.endswith("/proceduri/#card-infr-2016-0004") and _row(page, "infr-2016-0004")["hidden"] is False
