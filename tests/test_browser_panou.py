"""Foaia statului de pe fișa directivei, pe telefon (D-030): „Închide” se vede întreg pentru fiecare dintre cele 27 de
state, la 320 și 390 px, cu textul la 100% și 200%. Fișa este randată din șablonul real. Fără executabilul Chromium al
lui Playwright (`uv run playwright install --only-shell chromium`), testele se sar.
"""

import json
from pathlib import Path

import pytest

from pipeline import build, cellar, content, themis
from pipeline.models import DirectiveReport
from pipeline.run import all_statuses, make_directive
from test_pipeline import CONTENT, DAY, ENTRY, FIX

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).parent.parent

# Alege fiecare stat, pe rând: marginile butoanelor, la început și după derulare, apoi unde ajunge focusul la închidere.
CHECK = """() => Array.from(document.querySelectorAll('#dmap .tile')).map(tile => {
  tile.click();
  const wrap = document.getElementById('panels'), panel = wrap.querySelector('.spanel.is-shown');
  const close = panel.querySelector('.sp-close'), bad = [];
  const inside = (b, what) => {
    const r = b.getBoundingClientRect();
    if (r.left < 0 || r.top < 0 || r.right > innerWidth || r.bottom > innerHeight) bad.push(what + ' iese din ecran');
    if (r.width < 44 || r.height < 44) bad.push(what + ' sub 44 px');
  };
  inside(close, 'Închide');
  panel.querySelectorAll('.sp-nav .btn').forEach(b => inside(b, b.textContent));
  if (wrap.scrollWidth > wrap.clientWidth) bad.push('derulare laterală');
  if (document.activeElement !== panel.querySelector('h3')) bad.push('focusul nu e pe titlu');
  wrap.scrollTop = wrap.scrollHeight;
  inside(close, 'Închide, după derulare');
  const r = close.getBoundingClientRect();
  if (document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) !== close) bad.push('Închide e acoperit');
  close.click();
  if (document.activeElement !== tile) bad.push('focusul nu revine la stat');
  return [tile.dataset.c, bad];
})"""


@pytest.fixture(scope="module")
def open_page():
    raw = {p.stem: json.loads(p.read_text()) for p in FIX.glob("*.json")}
    d = make_directive(ENTRY, raw, DAY)
    statuses = all_statuses(d, cellar.parse_measures(raw["cellar_measures"]), themis.parse_cases(raw["themis_ro"], raw["themis_en"]), DAY)
    report = DirectiveReport(directive=d, retrieved=DAY, statuses=statuses)
    html = build._env().get_template("directive.html").render(
        root="../../", **build._context(report, content.load_glossary(CONTENT / "glossary.yaml"), {}))

    def serve(route):
        path = route.request.url.split("?")[0].removeprefix("https://exemplu.test/")
        if path.startswith("static/") and (ROOT / path).is_file():
            route.fulfill(path=ROOT / path)
        elif path == "directiva/32023L2225/":
            route.fulfill(body=html, content_type="text/html; charset=utf-8")
        else:
            route.fulfill(status=404, body="")

    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat: uv run playwright install --only-shell chromium")

        def start(width, height=844, **options):
            pg = browser.new_page(viewport={"width": width, "height": height}, **options)
            pg.route("**/*", serve)
            pg.goto("https://exemplu.test/directiva/32023L2225/")
            return pg
        yield start
        browser.close()


@pytest.mark.parametrize("width, height", [(320, 568), (390, 844)])
@pytest.mark.parametrize("text", [100, 200])
def test_close_is_fully_visible_for_every_state(open_page, width, height, text):
    page = open_page(width, height)
    if text == 200:
        page.add_style_tag(content="html, body { font-size: 32px !important }")
    checked = page.evaluate(CHECK)
    assert len(checked) == 27 and [x for x in checked if x[1]] == []
    page.close()


def test_close_is_the_first_command_after_the_title(open_page):
    page = open_page(390)
    page.click("#dmap .tile[data-c=AT]")
    names = []
    for _ in range(3):
        page.keyboard.press("Tab")
        names.append(page.evaluate("document.activeElement.getAttribute('aria-label') || document.activeElement.textContent"))
    assert names == ["Închide", "Statul anterior, România", "Statul următor, Belgia"]
    page.keyboard.press("Enter")  # vecinul se deschide de sus, cu focusul pe titlul lui
    assert page.evaluate("[document.activeElement.textContent, document.getElementById('panels').scrollTop]") == ["Belgia", 0]
    page.keyboard.press("Escape")
    assert page.evaluate("document.activeElement.dataset.c") == "AT"  # pătratul care a deschis foaia
    page.close()


def test_a_jump_inside_the_sheet_stops_below_the_close_row(open_page):
    page = open_page(390, 500)
    code = page.evaluate("document.querySelector('.spanel details[id^=masuri-]').id.slice(-2)")
    page.evaluate("c => { location.hash = '#masuri-' + c; }", code)
    page.wait_for_function("document.getElementById('panels').classList.contains('is-sheet')")
    below = page.evaluate("""c => document.getElementById('masuri-' + c).getBoundingClientRect().top
        - document.querySelector('.spanel.is-shown .sp-close-row').getBoundingClientRect().bottom""", code)
    assert below >= 0
    page.close()


def test_no_close_outside_the_sheet_or_without_script(open_page):
    for width in (761, 1440):
        page = open_page(width)
        page.click("#dmap .tile[data-c=CZ]")
        assert not page.locator(".spanel.is-shown .sp-close").is_visible() and page.locator(".spanel.is-shown .sp-next").is_visible()
        assert page.locator("[role=dialog]").count() == 0
        for name in (".sp-prev", ".sp-next"):  # și cu mouse-ul
            box = page.locator(f".spanel.is-shown {name}").bounding_box()
            assert box["width"] >= 44 and box["height"] >= 44
        page.close()
    page = open_page(390, java_script_enabled=False)
    assert page.locator(".spanel:visible").count() == 27 and page.locator(".sp-close").count() == 0
    page.close()
