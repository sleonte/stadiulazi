"""Numerele din opțiunile filtrului „Stadiul României” de pe Registru, într-un browser adevărat (Playwright, Chromium
headless): urmează celelalte filtre active (căutarea, Termen, „Te privesc direct”), nu totalul din ediție.

Lista este randată din șablonul real (templates/registru.html), cu rânduri de probă. Fără executabilul Chromium al lui
Playwright (`uv run playwright install --only-shell chromium`), testele se sar.
"""

import shutil
import threading
from datetime import date
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from pipeline import build
from pipeline.models import STAGE_LABEL_RO, Stage

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).parent.parent
DAY = date(2026, 11, 21)

# (CELEX, nume, stadiul României, anul termenului, te privește direct)
DIRS = [
    ("32019L0001", "Concurența", Stage.formal_notice, 2025, True),
    ("32019L0002", "Energia", Stage.formal_notice, 2025, False),
    ("32019L0003", "Apa potabilă", Stage.reasoned_opinion, 2024, True),
    ("32019L0004", "Deșeurile", Stage.reasoned_opinion, 2025, False),
    ("32019L0005", "Accesibilitatea", Stage.referred, 2024, False),
    ("32019L0006", "Drepturile pasagerilor", Stage.not_due, 2027, True),
]


def _row(celex, name, stage, year, direct):
    return {
        "celex": celex, "name": name, "title": name, "english": False, "official": celex, "acronym": "",
        "area_names": [], "areas": [], "search": build._fold(f"{name} {celex}"), "year": year,
        "due": "future" if year > DAY.year else "past", "compare": "same", "direct": direct,
        "ro": SimpleNamespace(stage=stage, stage_label_ro=STAGE_LABEL_RO[stage], stage_kind=None),
        "ro_peers": 0, "deadline": date(year, 1, 1), "relative": "", "n_open": 1, "eu_summary": "",
    }


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    out = tmp_path_factory.mktemp("site")
    shutil.copytree(ROOT / "static", out / "static")
    rows = [_row(*d) for d in DIRS]
    (out / "registru").mkdir()
    (out / "registru" / "index.html").write_text(build._env().get_template("registru.html").render(
        root="../", rows=rows, retrieved=DAY, scanned=DAY, window=build.window(DAY),
        n_past=sum(r["due"] == "past" for r in rows), years=sorted({r["year"] for r in rows}), n_undated=0, areas=[],
        ro_stages=[(st, STAGE_LABEL_RO[st], sum(r["ro"].stage == st for r in rows)) for st in build.STAGE_ORDER],
        ro_open=sum(r["ro"].stage in build.OPEN_STAGES for r in rows), legend=[], matrix_order=build.MATRIX_ORDER,
        names={}, sources=[]))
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


def options(page):
    """Textul și starea fiecărei opțiuni a filtrului „Stadiul României”, după valoare."""
    return page.evaluate("""Array.from(document.querySelector('select[name=ro]').options,
        o => [o.value, o.textContent, o.disabled])""")


def option(page, value):
    return next((text, disabled) for v, text, disabled in options(page) if v == value)


def test_stage_counts_follow_the_direct_filter(page):
    page.goto("/registru/")
    assert option(page, "open") == ("Orice procedură deschisă (5)", False)
    assert option(page, "reasoned_opinion") == ("Aviz motivat (2)", False)
    assert page.locator("[data-count]").inner_text() == "5"
    page.check('input[name="direct"]')
    # Numărul opțiunii alese este numărul de rezultate de deasupra listei.
    assert page.locator("[data-count]").inner_text() == "2"
    assert option(page, "open") == ("Orice procedură deschisă (2)", False)
    assert option(page, "formal_notice") == ("Punere în întârziere (1)", False)
    assert option(page, "reasoned_opinion") == ("Aviz motivat (1)", False)
    assert option(page, "not_due") == ("Termen neîmplinit (1)", False)
    # Un stadiu fără nicio directivă sub celelalte filtre se dezactivează, ca în șablon.
    assert option(page, "referred") == ("Sesizarea Curții de Justiție (0)", True)
    assert option(page, "toate") == ("Orice stadiu", False)
    page.uncheck('input[name="direct"]')
    assert option(page, "open") == ("Orice procedură deschisă (5)", False)
    assert option(page, "referred") == ("Sesizarea Curții de Justiție (1)", False)


def test_stage_counts_follow_the_search_and_the_deadline(page):
    page.goto("/registru/?termen=2024")
    assert option(page, "open") == ("Orice procedură deschisă (2)", False)
    assert option(page, "formal_notice") == ("Punere în întârziere (0)", True)
    page.fill('input[name="q"]', "apa")
    page.wait_for_function("document.querySelector('[data-count]').textContent === '1'")
    assert option(page, "open") == ("Orice procedură deschisă (1)", False)
    assert option(page, "referred") == ("Sesizarea Curții de Justiție (0)", True)
    # Numărul nu intră în descrierea filtrelor active.
    assert "Stadiul României: Orice procedură deschisă ·" in page.locator("[data-active]").inner_text()


def test_chosen_stage_with_zero_stays_enabled(page):
    page.goto("/registru/?ro=referred&direct=1")
    assert page.locator("[data-count]").inner_text() == "0"
    assert option(page, "referred") == ("Sesizarea Curții de Justiție (0)", False)


def test_shared_address_with_a_stage_absent_from_this_edition_shows_zero(page):
    page.goto("/registru/?ro=fines")  # dezactivată din șablon
    assert page.input_value('select[name="ro"]') == "fines"
    assert page.locator("[data-count]").inner_text() == "0"
    assert option(page, "fines")[0].endswith(" (0)") and not option(page, "fines")[1]


def test_default_stage_disabled_meanwhile_is_restored(page):
    page.goto("/registru/")
    page.evaluate("history.pushState(null, '', '?ro=not_due&q=pasagerilor')")
    page.evaluate("dispatchEvent(new PopStateEvent('popstate'))")
    assert option(page, "open") == ("Orice procedură deschisă (0)", True)
    page.go_back()
    page.wait_for_function("document.querySelector('[data-count]').textContent === '5'")
    assert page.input_value('select[name="ro"]') == "open"
    assert option(page, "open") == ("Orice procedură deschisă (5)", False)
    page.goto("/registru/?ro=referred&direct=1&q=pasagerilor")
    page.click("[data-all]")
    assert page.input_value('select[name="ro"]') == "toate" and page.locator("[data-count]").inner_text() == "1"
    page.click("[data-clear]")
    page.wait_for_function("document.querySelector('[data-count]').textContent === '6'")
    assert option(page, "open") == ("Orice procedură deschisă (5)", False)
