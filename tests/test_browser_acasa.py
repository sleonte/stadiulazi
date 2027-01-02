"""Comparația de pe Acasă, într-un browser adevărat (Playwright, Chromium headless): barele și nota lor păstrează ordinea
tabelului (România, apoi ordinea protocolară) oricare ar fi statul ales (D-031).

Secțiunea vine din șablonul real (templates/index.html), cu cifre de probă. Fără executabilul Chromium al lui
Playwright (`uv run playwright install --only-shell chromium`), testele se sar.
"""

import re
from pathlib import Path

import pytest

from pipeline import build
from pipeline.countries import EU27

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).parent.parent
NAMES = {c.code: c.name_ro for c in EU27}


@pytest.fixture(scope="module")
def html():
    # Valori cu egalități și cu zerouri, fără legătură cu ordinea; maximul 88 dă axa publicată, 0–100.
    states = [{"code": c, "name": NAMES[c], "open": i * 7 % 5 * 22, "summary": "", "stages": []} for i, c in enumerate(build.MATRIX_ORDER)]
    source = (ROOT / "templates" / "index.html").read_text()
    section = re.search(r'<section class="eu-compare".*?</section>', source, re.S).group(0)
    body = build._env().from_string(section).render(
        root="", states=states, chart=build.compare_chart(states), ro_state=states[0], n_past=257, compared="257 de directive cu termenul trecut",
        compared_inline="257 de directive cu termenul trecut",
        n_more=1, n_fewer=1, n_same=0, edition=None, late_register=False, sanctions=None)
    return f'<!doctype html><html lang="ro"><body><main class="wrap home">{body}</main></body></html>'


@pytest.fixture
def page(html):
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat: uv run playwright install --only-shell chromium")
        g = b.new_page()
        g.route("http://proba/**", lambda r: r.fulfill(body=html, content_type="text/html; charset=utf-8"))
        g.goto("http://proba/")
        g.add_style_tag(path=ROOT / "static" / "buletin.css")
        yield g
        b.close()


def _note(codes, peer):
    return build._si([NAMES[c] + (" (statul ales)" if c == peer else "") for c in codes]) + ". Toate cele 27, mai jos."


def _shown(page):
    return page.evaluate("[...document.querySelectorAll('.eu-bars > li')].filter(l => l.offsetParent).map(l => l.dataset.code)")


def test_bars_and_note_keep_the_table_order_for_every_choice(page):
    def expected(peer):
        return [c for c in build.MATRIX_ORDER if c in build.CHART_BASE or c == peer]
    assert page.inner_text("[data-chart-note]") == _note(expected("BG"), "BG")  # fără script
    page.add_script_tag(path=ROOT / "static" / "acasa.js")
    peers = page.evaluate("[...document.querySelector('#eu-peer select').options].map(o => o.value)")
    assert len(peers) == 26
    for peer in peers:
        page.select_option("#eu-peer select", peer)
        assert _shown(page) == expected(peer)
        assert page.inner_text("[data-chart-note]") == _note(expected(peer), peer)
        assert page.locator(".eu-bars [data-peer-mark]:visible").count() == 1
    page.select_option("#eu-peer select", "IT")
    page.select_option("#eu-peer select", "DE")
    page.go_back()
    assert _shown(page) == expected("IT") and page.inner_text("[data-chart-note]") == _note(expected("IT"), "IT")
    page.go_forward()
    assert _shown(page) == expected("DE") and page.inner_text("[data-chart-note]") == _note(expected("DE"), "DE")


@pytest.mark.parametrize("width", [320, 390, 900, 960, 1008, 1440])
@pytest.mark.parametrize("size", [16, 32])
def test_axis_labels_never_overlap(page, width, size):
    page.set_viewport_size({"width": width, "height": 800})
    page.add_style_tag(content=f"html, body {{ font-size: {size}px !important }}")
    gaps = page.evaluate("""() => { const b = [...document.querySelectorAll('.eu-scale span')].map(x => x.getBoundingClientRect());
        return b.slice(1).map((x, i) => x.left - b[i].right) }""")
    assert len(gaps) == 4 and min(gaps) > 2
    # axa și barele au același început și aceeași lățime
    a, t = (page.locator(s).first.bounding_box() for s in (".eu-scale", ".eu-track"))
    assert abs(a["x"] - t["x"]) < 1 and abs(a["width"] - t["width"]) < 1


FONTS = """s => { const t = document.querySelector(s), st = e => { const c = getComputedStyle(e);
    return {font: c.fontFamily, size: c.fontSize, align: c.textAlign, digits: c.fontVariantNumeric} }, all = q => [...t.querySelectorAll(q)].map(st);
    return {body: getComputedStyle(document.body).fontFamily, root: parseFloat(getComputedStyle(document.documentElement).fontSize),
            heads: all('thead th'), num_heads: all('thead th.num'), cells: all('tbody td.num'), sums: all('tbody td.sum')} }"""


@pytest.mark.parametrize("template, cls, n_num, mono", [
    ("index.html", "eu-table", 1, True), ("proceduri.html", "bc-table", 2, True), ("proceduri.html", "states", 1, False)])
def test_column_heads_are_sans_and_only_the_figures_are_monospace(page, template, cls, n_num, mono):
    # Tabelul întreg vine din șablonul real, cu un singur rând de probă.
    source = (ROOT / "templates" / template).read_text()
    table = re.search(rf'<table class="{cls}".*?</table>', source, re.S).group(0)
    states = [{"code": "RO", "name": "România", "open": 63, "summary": "Aviz motivat 20"}]
    rendered = build._env().from_string(table).render(
        root="", eu_caption="", states=states, chart={"peer": {"code": "BG"}}, bars=[{"year": 2026, "n": 39, "open": 34}],
        compare={"states": [("RO", "România", 75)]}, state_url=lambda code: "#")
    page.evaluate("h => { document.querySelector('main').innerHTML = h }", rendered)
    got = page.evaluate(FONTS, f"table.{cls}")
    assert len(got["num_heads"]) == len(got["cells"]) == n_num
    assert {h["font"] for h in got["heads"]} == {got["body"]} and "monospace" not in got["body"]
    assert len({h["size"] for h in got["heads"]}) == 1
    assert {h["align"] for h in got["num_heads"] + got["cells"]} == {"right"}
    assert {c["digits"] for c in got["cells"]} == {"tabular-nums"}
    assert all(("monospace" in c["font"]) is mono for c in got["cells"])
    assert len(got["sums"]) == (cls == "eu-table")
    for c in got["sums"]:  # stadiile rămân text de citit, mai mic decât cifrele
        assert c["font"] == got["body"] and float(c["size"][:-2]) == pytest.approx(.8 * got["root"], abs=.01)
