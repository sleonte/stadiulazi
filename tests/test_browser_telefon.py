"""Citirea pe telefon, într-un browser adevărat (Playwright, Chromium headless): ordinea de pe Acasă (D-033), datele de sub
stadiul României pe fișa unui act cu termenul în viitor (D-034) și banda registrului întârziat (D-035), cu și fără scripturi.

Paginile sunt randate din șabloanele reale. Fără executabilul Chromium al lui Playwright
(`uv run playwright install --only-shell chromium`), testele se sar.
"""

import json
from datetime import date
from pathlib import Path

import pytest

from pipeline import build, cellar, content, themis
from pipeline.models import DirectiveReport, Source, Summary
from pipeline.run import all_statuses, make_directive
from test_pipeline import CONTENT, DAY, ENTRY, FIX, future_report

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).parent.parent
REGISTER = date(2026, 10, 2)
VISIBLE = "const vis = e => e.getClientRects().length > 0;"


@pytest.fixture(scope="module")
def open_page():
    raw = {p.stem: json.loads(p.read_text()) for p in FIX.glob("*.json")}
    d = make_directive(ENTRY, raw, DAY)
    source = Source(label="EUR-Lex, sinteza oficială", url="https://eur-lex.europa.eu/legal-content/RO/LSU/?uri=x", retrieved=DAY)
    d = d.model_copy(update={"summary": Summary(text="Prima frază a rezumatului. A doua.", checked=DAY, reviewed="auto", sources=[source])})
    statuses = all_statuses(d, cellar.parse_measures(raw["cellar_measures"]), themis.parse_cases(raw["themis_ro"], raw["themis_en"]), DAY)
    report = DirectiveReport(directive=d, retrieved=DAY, statuses=statuses)
    env = build._env()
    env.globals["edition"] = DAY
    pages = {"zi": build.render_home(env, [report], {})}
    same = '<p class="briefing-empty">În articolul principal</p>'
    assert same in pages["zi"]
    pages["lung"] = pages["zi"].replace(same, '<a href="/">' + "Un titlu foarte lung de directivă " * 9 + "</a>", 1).replace(
        "</head>", "<style>html, body { font-size: 32px !important }</style></head>", 1)
    env.globals["late_register"] = REGISTER
    pages["tarziu"] = build.render_home(env, [report], {})
    pages["fisa"] = build.external_links_in_new_tab(env.get_template("directive.html").render(
        root="", **build._context(future_report(report), content.load_glossary(CONTENT / "glossary.yaml"), {})))

    def serve(route):
        path = route.request.url.split("?")[0].removeprefix("https://exemplu.test/")
        if path.startswith("static/") and (ROOT / path).is_file():
            route.fulfill(path=ROOT / path)
        elif path in pages:
            route.fulfill(body=pages[path], content_type="text/html; charset=utf-8")
        else:
            route.fulfill(status=404, body="")

    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat: uv run playwright install --only-shell chromium")

        def start(name, width, now="2026-10-04T18:00:00Z", script=True, hash=""):
            pg = browser.new_page(viewport={"width": width, "height": 844}, java_script_enabled=script)
            pg.route("**/*", serve)
            if script:
                pg.clock.set_fixed_time(now)
            pg.goto(f"https://exemplu.test/{name}{hash}")
            assert pg.evaluate("document.documentElement.classList.contains('js')") is script
            return pg
        yield start
        browser.close()


@pytest.mark.parametrize("script", [True, False])
@pytest.mark.parametrize("name", ["zi", "tarziu"])
def test_home_reads_in_the_order_it_is_seen(open_page, name, script):
    order = "() => {" + VISIBLE + """
      const seen = ['.lead-links', '.snapshot', '.lead-abstract', '.lead-note', '.mobile-briefing', '#decizii']
        .flatMap(s => Array.from(document.querySelectorAll(s)).filter(vis).map(e => [s, e]));
      const dom = seen.slice().sort((a, b) => a[1].compareDocumentPosition(b[1]) & 4 ? -1 : 1).map(x => x[0]);
      const eye = seen.slice().sort((a, b) => a[1].getBoundingClientRect().top - b[1].getBoundingClientRect().top).map(x => x[0]);
      return [dom, eye];
    }"""
    phone = open_page(name, 390, script=script)
    dom, eye = phone.evaluate(order)
    assert dom == eye == [".lead-links", ".snapshot", ".lead-abstract", ".lead-note", ".mobile-briefing", "#decizii"]
    sources = "Registrul Comisiei la 2 octombrie 2026\nEUR-Lex la 4 octombrie 2026" if name == "tarziu" else "Registrul Comisiei și EUR-Lex la 04.10.2026"
    assert phone.locator(".snapshot-sources").inner_text() == sources
    assert phone.locator(".snapshot-top :is(time, .snapshot-dates):visible").count() == 0
    assert phone.locator("#rezumat-title:visible").count() == 1
    phone.close()
    # La 646 px, așezarea de dinainte: rezumatul în articol, zilele lângă titlul panoului, fără repere.
    wide = open_page(name, 646, script=script)
    assert wide.locator(".lead-story .lead-abstract:visible").count() == wide.locator(".lead-abstract:visible").count() == 1
    assert wide.locator(":is(.lead-resume, .snapshot-sources, .mobile-briefing):visible").count() == 0
    assert wide.locator(".snapshot-top :is(p, time):visible").count() > 0
    wide.close()


@pytest.mark.parametrize("anchor", ["#termene", "#h-next", "#decizii"])
def test_a_jump_to_a_tab_shows_it_under_the_phone_briefing(open_page, anchor):
    # Un titlu lung în repere și textul la 200%: fila cerută rămâne sus în ecran, la încărcarea adresei, și cea veche.
    page = open_page("lung", 320, hash=anchor)
    assert page.locator(".mobile-briefing").bounding_box()["height"] > 500
    tab = page.locator('.feed-tabs [aria-selected="true"]')
    assert tab.get_attribute("id") == ("tab-decizii" if anchor == "#decizii" else "tab-termene")
    top = page.evaluate("document.querySelector('.feed-tabs').getBoundingClientRect().top")
    box = tab.bounding_box()  # cu textul mărit, filele pot sta pe două rânduri
    assert 0 <= top <= 60 and box["y"] + box["height"] < 300, (top, box)
    page.close()


SHORT = ["Registrul Comisiei nu a răspuns. Proceduri preluate la 2 octombrie 2026. Date EUR-Lex din 4 octombrie 2026."]


def _band(page):
    """Textele și legăturile vizibile ale benzii."""
    return page.evaluate("() => {" + VISIBLE + """
      const band = document.querySelector('[data-register-late]');
      const text = s => Array.from(band.querySelectorAll(s)).filter(vis).map(e => e.innerText.replace(/\\s+/g, ' ').trim());
      return [text('p'), text('a')];
    }""")


@pytest.mark.parametrize("script", [True, False])
def test_late_register_band_is_short_on_a_phone(open_page, script):
    page = open_page("tarziu", 390, script=script)
    assert _band(page) == [SHORT, ["Programul verificărilor"]]
    link = page.locator("[data-register-late] a:visible")
    assert link.get_attribute("href") == "cum-se-actualizeaza/#o-zi-obisnuita" and link.bounding_box()["height"] >= 44
    page.close()
    page = open_page("tarziu", 646, script=script)
    texts, links = _band(page)
    assert len(texts) == 2 and texts[0].startswith("Registrul Comisiei nu a răspuns la actualizare.") and texts[1].startswith("Verificări automate")
    assert links == ["Când ceva nu merge"]
    page.close()


def test_late_register_band_keeps_the_computed_message_on_a_phone(open_page):
    page = open_page("tarziu", 390, now="2026-10-05T12:00:00Z")
    texts, links = _band(page)
    assert texts[:1] == SHORT and links == ["Programul verificărilor"]
    assert texts[1].startswith("Cea mai recentă ediție publicată este din 4 octombrie 2026. Următoarea verificare automată, azi la ")
    page.close()


@pytest.mark.parametrize("width", [320, 390, 820])
def test_future_deadline_rows_fit_and_name_their_sources(open_page, width):
    page = open_page("fisa", width)
    lines = page.evaluate("""Array.from(document.querySelectorAll('.quick-line')).map(l => {
      const [value, source] = l.children, read = e => { const c = e.cloneNode(true); c.querySelectorAll('.sr-only').forEach(x => x.remove()); return c.textContent.replace(/\\s+/g, ' ').trim(); };
      return [read(value), read(source), source.href];
    })""")
    celex = "32023L2225"
    assert lines == [
        ["Stadiul României Termen neîmplinit", "Registrul Comisiei la 04.10.2026", themis.PUBLIC_SEARCH.format(celex=celex)],
        ["Adoptarea legilor naționale până la 20 noiembrie 2026", "EUR-Lex", f"https://eur-lex.europa.eu/legal-content/RO/ALL/?uri=CELEX:{celex}"],
        ["Aplicarea legilor naționale de la 20 noiembrie 2027", "EUR-Lex", build.eurlex_text(celex)]]
    boxes = page.evaluate("Array.from(document.querySelectorAll('.quick-line a')).map(a => a.getBoundingClientRect()).map(r => [r.width, r.height, r.right])")
    assert len(boxes) == 4 and all(w >= 44 and h >= 44 and right <= width for w, h, right in boxes), boxes
    page.emulate_media(media="print")  # la tipar rămâne numai panoul
    assert page.locator(".ro-quick:visible").count() == 0
    page.close()
    desktop = open_page("fisa", 821)
    assert desktop.locator(".ro-quick:visible").count() == 0
    desktop.close()

