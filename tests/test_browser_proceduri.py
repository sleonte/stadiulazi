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
from test_browser_registru import pending_search_writes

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


def _chips(page):
    return page.locator("[data-active]:not([hidden]) .reg-chip-text").all_inner_texts()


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
    # Numărul din opțiune nu intră în textul jetonului.
    assert _chips(page) == ["Stadiu: Orice procedură deschisă"]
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


def _focus(page):
    return page.evaluate("document.activeElement.id")


def _at(page, address):
    page.wait_for_function("a => location.pathname + location.search + location.hash === a", arg="/proceduri/" + address)


def test_jump_to_the_years_and_back_keeps_the_filters(page):
    """D-031: saltul la tabelul pe ani și întoarcerea păstrează filtrele; Înapoi/Înainte refac destinația și focusul."""
    page.goto("/proceduri/?an=2025")
    page.click("text=Proceduri inițiate pe ani")
    _at(page, "?an=2025#h-ani")
    assert _focus(page) == "h-ani"
    assert page.inner_text("#ani-toate") == ("Tabelul cuprinde toate procedurile, indiferent de filtre. Dacă alegi un an care "
                                             "lipsește din lista filtrată, ștergem filtrele.")
    length = page.evaluate("history.length")
    page.click("text=Înapoi la filtre")
    _at(page, "?an=2025#filtre-proceduri")
    assert _focus(page) == "filtre-proceduri" and page.input_value("[name=an]") == "2025"
    assert page.evaluate("history.length") == length + 1
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.name") == "q"
    page.go_back()
    _at(page, "?an=2025#h-ani")
    page.wait_for_function("document.activeElement.id === 'h-ani'")
    assert page.inner_text("[data-count]") == "3"
    # același salt din nou: fără altă intrare în istoric
    page.click("text=Proceduri inițiate pe ani")
    assert page.evaluate("history.length") == length + 1 and _focus(page) == "h-ani"
    page.go_forward()
    _at(page, "?an=2025#filtre-proceduri")
    page.wait_for_function("document.activeElement.id === 'filtre-proceduri'")


def test_hidden_year_clears_the_filters_and_back_restores_them(page):
    page.goto("/proceduri/?an=2025#h-ani")
    page.wait_for_function("document.activeElement.id === 'h-ani'")  # și la deschiderea directă
    page.click("[data-year-link='2016']")
    _at(page, "#an-2016")
    assert _focus(page) == "an-2016" and page.inner_text("[data-count]") == "5" and not page.is_visible("#ani-toate")
    page.go_back()
    _at(page, "?an=2025#h-ani")
    page.wait_for_function("document.activeElement.id === 'h-ani'")
    assert page.inner_text("[data-count]") == "3" and page.is_visible("#ani-toate")


def test_years_note_with_no_result_and_with_every_year_shown(page):
    page.goto("/proceduri/")
    assert page.is_visible("text=Înapoi la filtre") and not page.is_visible("#ani-toate")
    page.select_option("[name=dg]", "Mediu", force=True)  # ambii ani rămân la vedere
    assert page.inner_text("#ani-toate") == "Tabelul cuprinde toate procedurile, indiferent de filtre."
    page.fill("[name=q]", "nimic")
    _at(page, "?q=nimic&dg=Mediu")
    page.click("text=Proceduri inițiate pe ani")
    assert page.inner_text("[data-count]") == "0" and "ștergem filtrele" in page.inner_text("#ani-toate")
    assert page.locator(".years-table tbody tr").count() == 2


# Tastarea și saltul în aceeași execuție: pauza căutării (120 ms) nu poate trece între ele.
TYPE = """q => { const f = document.querySelector('[name=q]'); f.value = q; f.dispatchEvent(new Event('input', { bubbles: true })); """


def test_jump_keeps_a_pending_search_the_other_parameters_and_the_place_left(page):
    page.goto("/proceduri/?an=2025&ref=buletin#filtre-proceduri")
    page.evaluate(TYPE + "document.querySelector('a[href=\"#h-ani\"]').click() }", "water")
    _at(page, "?q=water&an=2025&ref=buletin#h-ani")
    page.go_back()
    _at(page, "?q=water&an=2025&ref=buletin#filtre-proceduri")
    page.wait_for_function("document.activeElement.id === 'filtre-proceduri'")
    assert page.input_value("[name=q]") == "water" and page.inner_text("[data-count]") == "1"


def test_jump_to_the_states_keeps_a_pending_search(page):
    page.goto("/proceduri/")
    page.evaluate(TYPE + "document.querySelector('a[href=\"#h-state\"]').click() }", "water")
    _at(page, "?q=water#h-state")
    assert page.input_value("[name=q]") == "water" and page.inner_text("[data-count]") == "2"


def test_back_drops_a_pending_search(page):
    page.goto("/proceduri/?an=2025")
    page.click("text=Proceduri inițiate pe ani")
    page.click("text=Înapoi la filtre")
    page.evaluate(TYPE + "history.back() }", "water")
    _at(page, "?an=2025#h-ani")
    page.wait_for_timeout(250)  # peste pauza căutării
    _at(page, "?an=2025#h-ani")
    assert page.input_value("[name=q]") == "" and page.inner_text("[data-count]") == "3"


def test_years_table_is_described_only_by_the_visible_note(page):
    described = "document.querySelector('.years-table table').getAttribute('aria-describedby')"
    page.goto("/proceduri/")
    assert page.evaluate(described) is None
    page.select_option("[name=an]", "2025")
    assert page.evaluate(described) == "ani-toate"
    page.click("[data-chip=an]")
    assert page.evaluate(described) is None


def test_year_reached_by_keyboard_shows_its_outline(page):
    page.goto("/proceduri/")
    page.focus("[data-year-link='2016']")
    page.keyboard.press("Enter")
    assert _focus(page) == "an-2016"
    assert page.evaluate("getComputedStyle(document.activeElement).outlineStyle") == "solid"


def test_years_without_script(browser, base):
    context = browser.new_context(base_url=base, java_script_enabled=False)
    p = context.new_page()
    p.goto("/proceduri/")
    p.click("text=Proceduri inițiate pe ani")
    assert p.url.endswith("#h-ani") and p.is_visible(".years-table table")
    assert not p.is_visible("text=Înapoi la filtre") and not p.is_visible("#ani-toate")
    assert p.get_attribute(".years-table table", "aria-describedby") is None
    context.close()


# --- D-032: fiecare filtru activ se scoate singur -------------------------------------------------------------------

def test_each_chip_removes_only_its_filter(page):
    page.goto("/proceduri/?stadiu=open&an=2025&tip=non_communication&dg=Mediu&art260_3=da&x=1&x=2#filtre-proceduri")
    assert _chips(page) == ["Stadiu: Orice procedură deschisă", "Anul primei decizii: 2025", "Tip de procedură: " + page.evaluate(
        "document.querySelector('[name=tip]').selectedOptions[0].text.replace(/ \\(\\d+\\)$/, '')"), "Departamentul Comisiei: Mediu",
        "Marcaj art. 260 alin. (3)"]
    assert page.get_attribute("[data-chip=art260_3]", "aria-label") == "Scoate filtrul Marcaj art. 260 alin. (3)"
    for field, after in (("an", "tip"), ("art260_3", "dg"), ("stadiu", "tip"), ("tip", "dg")):
        page.click(f"[data-chip={field}]")
        assert page.evaluate("document.activeElement.dataset.chip") == after, field
        assert f"{field}=" not in page.url and "x=1&x=2" in page.url and "#" not in page.url
    assert page.url.endswith("?dg=Mediu&x=1&x=2") and total(page) == 3 and not page.locator("[data-clear]").is_visible()
    page.click("[data-chip=dg]")
    assert page.url.endswith("/proceduri/?x=1&x=2") and total(page) == 5
    assert page.evaluate("document.activeElement.name") == "q" and not page.locator("[data-active]").is_visible()


def test_links_that_clear_the_filters_keep_the_other_parameters(page):
    for frag in ("infr-2016-0004", "card-infr-2016-0004"):
        page.goto("/proceduri/?stadiu=reasoned_opinion&x=1&x=2#" + frag)
        page.wait_for_function("document.getElementById('infr-2016-0004').open")
        assert page.url.endswith("/proceduri/?x=1&x=2#" + frag)
    page.goto("/proceduri/?x=1&an=2025&x=2")
    page.click("[data-year-link='2016']")
    _at(page, "?x=1&x=2#an-2016")
    page.go_back()
    _at(page, "?x=1&an=2025&x=2")


def test_the_same_count_is_not_announced_again(page):
    page.goto("/proceduri/?q=INFR&stadiu=open")
    n = total(page)
    page.evaluate("""() => { window.writes = 0;
        new MutationObserver(() => window.writes++).observe(document.querySelector('.reg-count'), {childList: true, subtree: true, characterData: true}); }""")
    page.click("[data-chip=q]")
    page.wait_for_timeout(200)
    assert total(page) == n and page.evaluate("window.writes") == 0


def test_an_immediate_change_cancels_the_pending_search(page):
    page.goto("/proceduri/?stadiu=open")
    assert pending_search_writes(page, "stadiu") == 1 and page.url.endswith("?q=20")
