"""Foaia de tipar a fișei pachetului, într-un browser adevărat (Playwright, Chromium headless): ce se tipărește, ce nu,
culorile din tema întunecată și butonul. Fișa este randată din șablonul real. Fără executabilul Chromium al lui
Playwright (`uv run playwright install --only-shell chromium`), testele se sar.
"""

from pathlib import Path

import pytest

from pipeline import build
from pipeline.models import Stage
from test_infografice_datate import DAY, _decision

sync_api = pytest.importorskip("playwright.sync_api")

STATIC = Path(__file__).parent.parent / "static"
HIDDEN = (".primary-nav", ".theme-picker", ".infog-back", ".infog-aside", ".infog-print", ".infog-table", ".infog-screen", ".dec-link", ".footer-nav")


@pytest.fixture(scope="module")
def page():
    sheet = build.package_sheet(build.package_context([_decision("INFR(2026)2175", DAY, Stage.reasoned_opinion, "Aviz motivat")], DAY),
                                build._register_sources(DAY))
    html = build.external_links_in_new_tab(
        build._env().get_template("infografic-fisa.html").render(root="../../../", s=sheet, retrieved=DAY, edition=DAY))

    def serve(route):
        path = route.request.url.split("?")[0].removeprefix("https://exemplu.test/")
        file = STATIC.parent / path
        if path.startswith("static/") and file.is_file():
            route.fulfill(path=file)
        elif path == "infografice/pachet/zi/":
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
        pg = browser.new_page(color_scheme="dark")
        pg.route("**/*", serve)
        pg.add_init_script("window.print = () => { window.printed = (window.printed || 0) + 1; }")
        pg.goto("https://exemplu.test/infografice/pachet/zi/")
        yield pg
        browser.close()


def test_print_button_opens_the_print_dialog(page):
    page.emulate_media(media="screen", color_scheme="dark")
    button = page.get_by_role("button", name="Tipărește sau salvează PDF")
    assert button.is_visible()
    button.click()
    assert page.evaluate("window.printed") == 1


def test_print_sheet_keeps_only_the_content(page):
    shown = lambda s: page.locator(s).first.is_visible()
    page.emulate_media(media="screen", color_scheme="dark")
    assert all(shown(s) for s in HIDDEN)
    page.emulate_media(media="print", color_scheme="dark")
    assert [s for s in (*HIDDEN, ".update-status") if shown(s)] == []
    assert all(shown(s) for s in (".wordmark", "h1", ".infog-claim", ".infog-decisions dd", ".infog-scope", ".infog-src"))
    style = lambda s, prop, pseudo=None: page.evaluate(
        "([s, p, q]) => getComputedStyle(document.querySelector(s), q)[p]", [s, prop, pseudo])
    # Adresa paginii și ale surselor se văd pe hârtie; textul e negru și când tema e întunecată.
    assert "/infografice/pachet/" in style(".infog-layout", "content", "::after")
    assert "https://" in style(".infog-src a", "content", "::after")
    assert style(".infog-claim", "color") == "rgb(0, 0, 0)" and style("body", "backgroundColor") == "rgb(255, 255, 255)"
    assert "refId=INFR(2026)2175" in page.locator(".infog-decisions dd > a").first.get_attribute("href")
    assert "refId" in style(".infog-decisions dd > a", "content", "::after")  # fiecare decizie, cu fișa ei din registru
    assert style(".stage[data-stage=reasoned_opinion]", "backgroundColor") == "rgb(255, 255, 255)"
    for width in (673, 438):  # A4 și A5, fără margini: rândul rămâne în pagină
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate("document.querySelector('.infog-decisions dd').getBoundingClientRect().right") <= width
    # Titlul unei liste lungi se repetă pe paginile pe care continuă lista.
    assert style(".infog-repeat > .infog-h", "display") == "table-header-group"
    for theme in ("dark", "light"):  # și tema aleasă din antet
        page.evaluate("t => document.documentElement.dataset.theme = t", theme)
        assert style(".infog-claim", "color") == "rgb(0, 0, 0)"


def test_css_string_escapes_what_could_end_the_string_or_the_style():
    assert build.css_string('Anul „2026”: a\\b "c" </style>') == '"Anul \\201e 2026\\201d : a\\5c b \\22 c\\22  \\3c \\2f style\\3e "'
