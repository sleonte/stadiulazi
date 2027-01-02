"""Numerele din opțiunile filtrului „Stadiul României” de pe pagina Directive, într-un browser adevărat (Playwright, Chromium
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


def chips(page):
    """Jetoanele vizibile din „Filtre active”: textul afișat și numele accesibil, în ordine."""
    return page.evaluate("""Array.from(document.querySelectorAll('[data-active]:not([hidden]) [data-chip]'),
        b => [b.querySelector('.reg-chip-text').textContent, b.getAttribute('aria-label')])""")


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
    # Numărul din opțiune nu intră în textul jetonului.
    assert chips(page)[1][0] == "Stadiul României: Orice procedură deschisă"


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
    assert page.evaluate("document.activeElement.name") == "q" and chips(page) == [] and not page.locator("[data-clear]").is_visible()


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


# --- D-032: fiecare filtru activ se scoate singur -------------------------------------------------------------------

def focus(page):
    return page.evaluate("document.activeElement.dataset.chip || document.activeElement.name || ''")


def pending_search_writes(page, field):
    """De câte ori se scrie adresa când un jeton se scoate în pauza de tastare: o dată, cu tot cu textul căutat."""
    return page.evaluate("""async field => {
        let n = 0; const set = history.replaceState.bind(history); history.replaceState = (...a) => { n++; set(...a); };
        const q = document.querySelector('[name=q]'); q.value = '20'; q.dispatchEvent(new Event('input'));
        document.querySelector(`[data-chip=${field}]`).click();
        await new Promise(r => setTimeout(r, 300)); return n; }""", field)


def count(page):
    return int(page.locator("[data-count]").inner_text())


def test_each_chip_removes_only_its_filter(page):
    page.goto("/registru/?q=32019&ro=formal_notice&termen=2025&fata=same&direct=1")
    assert chips(page) == [[t, "Scoate filtrul " + t] for t in (
        "Căutare: „32019”", "Stadiul României: Punere în întârziere", "Termen: În 2025", "La fel ca cele mai multe state", "Te privesc direct")]
    steps = [("termen", "fata", "?q=32019&ro=formal_notice&fata=same&direct=1"), ("direct", "fata", "?q=32019&ro=formal_notice&fata=same"),
             ("fata", None, "?q=32019&ro=formal_notice")]
    for field, after, address in steps:
        page.click(f"[data-chip={field}]")
        assert page.url.endswith("/registru/" + address), field
        if after:
            assert focus(page) == after
    page.reload()
    assert page.input_value("[name=q]") == "32019" and count(page) == 2


def test_the_default_stage_is_a_chip(page):
    page.goto("/registru/")
    assert chips(page) == [["Stadiul României: Orice procedură deschisă", "Scoate filtrul Stadiul României: Orice procedură deschisă"]]
    assert not page.locator("[data-clear]").is_visible()  # un singur filtru: jetonul ajunge
    page.click("[data-chip=ro]")
    assert count(page) == 6 and page.url.endswith("?ro=toate") and focus(page) == "q"
    assert not page.locator("[data-active]").is_visible()
    page.reload()
    assert count(page) == 6


def test_the_stage_has_one_command_at_a_time(page):
    """Cât timp D-030 oferă „Orice stadiu”, stadiul e text lângă contor, nu jeton."""
    apart = page.locator("[data-apart]")
    page.goto("/registru/")
    search(page, "32019", 5)
    assert apart.inner_text() == "Stadiul României: Orice procedură deschisă" and [c[0] for c in chips(page)] == ["Căutare: „32019”"]
    assert page.locator("[data-all]").is_visible() and page.locator("[data-clear]").is_visible()
    page.click("[data-chip=q]")
    assert count(page) == 5 and focus(page) == "ro" and not apart.is_visible() and not page.locator("[data-all]").is_visible()
    # Fără text și cu zero rezultate: numai butonul din blocul gol.
    page.goto("/registru/?termen=future")
    assert apart.is_visible() and [c[0] for c in chips(page)] == ["Termen: Termen viitor"]
    page.evaluate("window.seen = []; document.addEventListener('focusin', e => seen.push(e.target.name || ''))")
    page.click("[data-empty] [data-all]")
    assert page.evaluate("seen.filter(Boolean)") == ["ro"]  # direct pe selector, fără ocol prin căutare
    assert count(page) == 1 and page.url.endswith("?ro=toate&termen=future") and not apart.is_visible()
    # Zero și în orice stadiu: butonul nu ar aduce nimic, deci stadiul e jeton.
    page.goto("/registru/?q=inexistent")
    assert not apart.is_visible() and [c[0][:7] for c in chips(page)] == ["Căutare", "Stadiul"]


def test_a_chip_includes_the_pending_search_and_the_keyboard_works(page):
    page.goto("/registru/?direct=1")
    page.evaluate("""() => { const q = document.querySelector('[name=q]'); q.value = 'apa'; q.dispatchEvent(new Event('input'));
        document.querySelector('[data-chip=direct]').click(); }""")
    assert page.url.endswith("?q=apa") and [c[0] for c in chips(page)][0] == "Căutare: „apa”"
    assert focus(page) == "ro"
    page.evaluate("""() => { const q = document.querySelector('[name=q]'); q.value = 'apa pot'; q.dispatchEvent(new Event('input')); }""")
    page.focus("[data-chip=q]")
    page.keyboard.press("Enter")  # căutarea aflată în pauză se golește, nu revine
    page.wait_for_timeout(200)
    assert page.input_value("[name=q]") == "" and page.url.endswith("/registru/") and focus(page) == "ro"
    page.keyboard.press("Space")
    page.wait_for_function("location.search === '?ro=toate'")  # clicul vine la ridicarea tastei, după ce răspunde press()
    assert focus(page) == "q"


def test_a_short_stage_sits_under_the_count_on_phones(page):
    def boxes():
        return page.evaluate("['.reg-count', '[data-apart]'].map(s => document.querySelector(s).getBoundingClientRect()).map(r => [r.left, r.top, r.bottom])")
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/registru/?q=pasagerilor&ro=referred&direct=1")
    page.wait_for_selector("[data-apart]")
    (left, _, bottom), (left2, top2, _) = boxes()
    assert left == left2 and top2 >= bottom
    page.set_viewport_size({"width": 1440, "height": 900})
    (_, _, bottom), (_, top2, _) = boxes()
    assert top2 < bottom


def test_a_double_click_or_a_held_key_removes_one_filter(page):
    address = "/registru/?q=32019&ro=toate&termen=2025&fata=same&direct=1"
    page.goto(address)
    page.dblclick("[data-chip=q]")
    assert page.url.endswith("?ro=toate&termen=2025&fata=same&direct=1") and focus(page) == "termen"
    page.goto(address)
    page.focus("[data-chip=q]")
    for _ in range(3):
        page.keyboard.down("Enter")  # fără keyup: al doilea și al treilea au repeat
    page.keyboard.up("Enter")
    assert page.url.endswith("?ro=toate&termen=2025&fata=same&direct=1") and focus(page) == "termen"


def test_a_held_enter_does_not_widen_the_stage(page):
    """Focusul trece de pe ultimul jeton pe butonul D-030 din blocul gol: stadiul rămâne."""
    page.goto("/registru/?ro=fines&q=32019")
    page.focus("[data-chip=q]")
    for _ in range(3):
        page.keyboard.down("Enter")
    page.keyboard.up("Enter")
    page.wait_for_timeout(50)
    assert page.url.endswith("/registru/?ro=fines") and page.evaluate("document.activeElement.matches('[data-all]')")
    page.keyboard.press("Enter")  # o apăsare nouă merge
    page.wait_for_function("location.search === '?ro=toate'")


def test_a_held_enter_on_the_last_chip_applies_once(page):
    """Focusul trece în căutare, unde Enter repetat ar trimite iar formularul."""
    page.goto("/registru/")
    page.evaluate("() => { window.n = 0; const set = history.replaceState.bind(history); history.replaceState = (...a) => { n++; set(...a); }; }")
    page.focus("[data-chip=ro]")
    for _ in range(3):
        page.keyboard.down("Enter")
    page.keyboard.up("Enter")
    page.wait_for_timeout(50)
    assert page.evaluate("n") == 1 and focus(page) == "q"
    page.keyboard.press("Enter")  # o apăsare nouă în căutare merge
    page.wait_for_function("n === 2")


def test_the_second_click_does_nothing_wherever_it_lands(page):
    """Pe telefon, după primul clic, „Șterge filtrele” urcă în locul ultimului jeton."""
    page.set_viewport_size({"width": 320, "height": 800})
    page.goto("/registru/?q=32019&ro=toate&termen=2025&domeniu=10&fata=same&direct=1")
    page.locator("[data-chip=direct]").scroll_into_view_if_needed()
    box = page.locator("[data-chip=direct]").bounding_box()
    x, y = box["x"] + 20, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down(); page.mouse.up()
    under = page.evaluate("([x, y]) => { const e = document.elementFromPoint(x, y); return e.matches('[data-clear]'); }", [x, y])
    page.mouse.down(click_count=2); page.mouse.up(click_count=2)
    assert under and page.input_value("[name=q]") == "32019" and "termen=2025" in page.url and "direct" not in page.url
    assert focus(page) == "fata"


def test_the_focus_is_not_lost_when_the_search_hides_its_button(page):
    """Cititorul golește căutarea și trece cu Tab pe un buton care dispare la sfârșitul pauzei de tastare."""
    def clear_then_focus(sel):
        page.evaluate("""sel => { const q = document.querySelector('[name=q]'); q.value = ''; q.dispatchEvent(new Event('input'));
            document.querySelector(sel).focus(); }""", sel)
        page.wait_for_function("!location.search.includes('q=')")
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    page.goto("/registru/?q=32019")
    clear_then_focus("[data-all]")  # butonul D-030 dispare
    assert focus(page) == "q"
    page.goto("/registru/?q=32019")
    clear_then_focus("[data-chip=q]")
    assert focus(page) == "ro"
    page.goto("/registru/?q=32019")
    clear_then_focus("[data-clear]")
    assert focus(page) == "ro"
    page.goto("/registru/?q=pasagerilor&ro=referred&direct=1")
    clear_then_focus("[data-all]")  # butonul se mută în blocul gol și păstrează focusul
    assert page.evaluate("document.activeElement.matches('[data-empty] [data-all]')")


def test_an_immediate_change_cancels_the_pending_search(page):
    page.goto("/registru/?direct=1")
    assert pending_search_writes(page, "direct") == 1 and page.url.endswith("?q=20")


def test_a_long_search_is_shortened_only_in_the_chip(page):
    text = "x" * 60
    page.goto("/registru/?q=" + text)
    assert chips(page)[0] == ["Căutare: „" + "x" * 48 + "…”", "Scoate filtrul Căutare: „" + "x" * 48 + "…”"]
    assert page.input_value("[name=q]") == text and text in page.url
    page.emulate_media(media="print")
    assert text in page.evaluate("getComputedStyle(document.querySelector('[data-chip=q]'), '::before').content")


def test_print_keeps_the_selection_without_commands(page):
    for address, kept in (("?q=32019&direct=1", ["[data-chip=q]", "[data-chip=direct]", "[data-apart]", "[data-hidden-text]"]),
                          ("?termen=future", ["[data-chip=termen]", "[data-apart]", ".no-results-ro"])):
        page.goto("/registru/" + address)
        page.emulate_media(media="print")
        for sel in [".reg-count", *kept]:
            assert page.locator(sel).is_visible(), sel
        for sel in ("[name=q]", "[name=ro]", "[name=direct]", ".reg-more", "[data-all]", "[data-clear]", ".reg-actions", ".reg-chip-x >> nth=0",
                    ".reg-chip-text >> nth=0"):
            assert not page.locator(sel).is_visible(), sel
        assert page.evaluate("getComputedStyle(document.querySelector('.reg-chip')).borderTopWidth") == "0px"
        page.keyboard.press("Tab")  # focusul de la tastatură nu lasă contur pe hârtie
        page.focus(".reg-chip")
        assert page.evaluate("getComputedStyle(document.querySelector('.reg-chip')).outlineStyle") == "none"
        page.emulate_media(media="screen")


def test_back_restores_the_chips(page):
    page.goto("/registru/?termen=2024")
    page.evaluate("history.pushState(null, '', '?ro=toate')")
    page.evaluate("dispatchEvent(new PopStateEvent('popstate'))")
    assert chips(page) == []
    page.go_back()
    page.wait_for_function("document.querySelectorAll('[data-chip]').length === 2")
    assert [c[0] for c in chips(page)] == ["Stadiul României: Orice procedură deschisă", "Termen: În 2024"]
