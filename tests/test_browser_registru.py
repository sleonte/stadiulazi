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
        ro_open=sum(r["ro"].stage in build.OPEN_STAGES for r in rows), sources=[]))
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


# --- D-030: câte potriviri ascunde „Stadiul României” ---------------------------------------------------------------

def hidden_note(page):
    """Textul de sub căutare și al butonului; None când nu se arată nimic."""
    box = page.locator("[data-hidden]")
    return (box.locator("p").inner_text(), box.locator("button").inner_text()) if box.is_visible() else None


def search(page, text, count):
    page.fill('input[name="q"]', text)
    page.wait_for_function("([q, n]) => document.querySelector('[data-count]').textContent === n && "
                           "document.querySelector('[data-active]').textContent.includes('„' + q + '”')", arg=[text, str(count)])


def test_partial_results_say_how_many_the_stage_hides(page):
    page.goto("/registru/?termen=past&ro=reasoned_opinion")
    assert hidden_note(page) is None  # fără căutare, nimic sub câmp
    search(page, "32019", 2)
    assert hidden_note(page) == ("2 directive afișate. Filtrul „Stadiul României” ascunde încă 3.", "Arată toate cele 5")
    status = page.locator(".reg-count")
    assert status.text_content() == "2 din 6 directive. Filtrul „Stadiul României” ascunde 3 directive."
    assert page.locator("[role=status], [aria-live]").filter(has_text="ascunde").count() == 1
    page.focus('input[name="q"]')
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.hasAttribute('data-all')")
    page.keyboard.press("Enter")
    # Se schimbă numai stadiul: căutarea și termenul rămân, adresa o spune, iar focusul trece la stadiu.
    assert page.locator("[data-count]").inner_text() == "5" and hidden_note(page) is None
    assert page.url.endswith("/registru/?q=32019&ro=toate&termen=past")
    assert page.evaluate("document.activeElement.name") == "ro"
    page.reload()
    assert page.locator("[data-count]").inner_text() == "5" and hidden_note(page) is None


def test_the_status_is_written_once_per_result(page):
    """Enter în pauza de tastare nu scrie a doua oară același rezultat, iar un H schimbat singur se anunță o dată."""
    page.goto("/registru/?ro=fines")
    page.evaluate("""() => { window.writes = 0;
        new MutationObserver(() => window.writes++).observe(document.querySelector('.reg-count'), {childList: true, subtree: true, characterData: true}); }""")
    page.locator('input[name="q"]').press_sequentially("pasagerilor")
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    assert page.evaluate("window.writes") == 1
    page.fill('input[name="q"]', "32019")  # tot 0 rezultate, dar 6 ascunse în loc de 1
    page.wait_for_timeout(300)
    assert page.evaluate("window.writes") == 2
    assert page.locator(".reg-count").text_content() == "0 din 6 directive. Filtrul „Stadiul României” ascunde 6 directive."


def test_a_single_hidden_match_is_offered_once(page):
    page.goto("/registru/")
    search(page, "pasagerilor", 0)
    assert hidden_note(page) == ("Am găsit 1 directivă. Filtrul „Stadiul României” o ascunde.", "Arată directiva")
    empty = page.locator("[data-empty]")
    assert empty.is_visible() and "Nicio directivă" not in empty.inner_text() and "Lista arată doar" not in empty.inner_text()
    assert page.locator("[data-all]").count() == 1 and empty.locator("[data-all]").count() == 0
    page.click("[data-all]")
    assert page.locator("[data-count]").inner_text() == "1" and not empty.is_visible()


def test_nothing_is_offered_when_the_stage_hides_nothing(page):
    page.goto("/registru/")
    search(page, "apa", 1)
    assert hidden_note(page) is None
    search(page, "inexistent", 0)
    assert hidden_note(page) is None and not page.locator("[data-all]").is_visible()
    assert "Nicio directivă nu corespunde căutării." in page.locator("[data-empty]").inner_text()
    page.fill('input[name="q"]', "   ")
    page.wait_for_function("document.querySelector('[data-count]').textContent === '5'")
    assert hidden_note(page) is None


def test_without_a_search_the_stage_is_widened_from_the_empty_block(page):
    page.goto("/registru/?ro=referred&direct=1")
    empty = page.locator("[data-empty]")
    assert hidden_note(page) is None and "Nicio directivă" not in empty.inner_text()
    assert empty.locator("[data-all]").inner_text() == "Afișează orice stadiu al României"
    assert "Lista arată doar directivele cu stadiul ales pentru România." in empty.inner_text()
    # Butonul se mută sub căutare și înapoi, cu textul lui.
    search(page, "pasagerilor", 0)
    assert hidden_note(page)[1] == "Arată directiva"
    page.fill('input[name="q"]', "")
    page.wait_for_function("document.querySelector('[data-hidden]').hidden")
    assert empty.locator("[data-all]").inner_text() == "Afișează orice stadiu al României"


@pytest.mark.parametrize("n, text", [(2, "2 directive"), (19, "19 directive"), (20, "20 de directive"), (100, "100 de directive"),
                                     (101, "101 directive"), (119, "119 directive"), (120, "120 de directive")])
def test_hidden_counts_agree_in_romanian(page, n, text):
    """Lista are `n` rânduri în plus, toate fără procedură deschisă: numeralul urmează build.cate."""
    def clone(route):
        body = route.fetch().text()
        row = '<li class="ledger-row" data-q="multe" data-ro="not_due" data-year="2027" data-due="future" data-areas="" data-fata="same"></li>'
        route.fulfill(body=body.replace('<li class="ledger-row"', row * n + '<li class="ledger-row"', 1), content_type="text/html; charset=utf-8")
    page.route("**/registru/", clone)
    page.goto("/registru/")
    search(page, "multe", 0)
    assert build.cate(n, "directivă", "directive") == text
    assert hidden_note(page) == (f"Am găsit {text}. Filtrul „Stadiul României” le ascunde pe toate.", f"Arată toate cele {n}")
