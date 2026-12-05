"""Încărcarea paginilor fără cereri care blochează desenarea (Speed Insights, 5 dec 2026).

Foile de stiluri se minifică la construire (build.minify_css); clasa .js și tema aleasă se aplică dintr-un script inline
(templates/_tema.js), permis de CSP prin hash-ul lui; static/js.js se încarcă cu defer. Testele din browser (Playwright,
Chromium headless) se sar fără executabilul Chromium al lui Playwright, ca în test_browser_regulamente.py.
"""

import base64
import hashlib
import re
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from pipeline import build

ROOT = Path(__file__).parent.parent
CSS = sorted((ROOT / "static").glob("*.css"))


def test_minify_css_keeps_strings_and_the_meaning_of_selectors_and_values():
    css = ('/* antet */\na  :hover , b > c { color : red ; content: "a  /* b */ ;" ; width: calc(100% - 2rem) ; }\n'
           '@media (min-width: 40em) { .x{grid-template-areas: "a b"  "c d";} }\n.y/*z*/.w{margin:0}\n'
           '.f{font-family:Times/**/New;margin:1px/**/2px;content:"url(foo)";src:URL( "a.woff2" )}\n.n\xa0.m{color:red}\n'
           '.i{background:image-set(url("a.png") 1x)}\n@supports selector(: hover) { a { --x: ; --y:{a;} } }')
    assert build.minify_css(css) == (
        'a :hover,b > c{color : red;content: "a  /* b */ ;";width: calc(100% - 2rem);}'
        '@media (min-width: 40em){.x{grid-template-areas: "a b" "c d";}}.y/**/.w{margin:0}'
        '.f{font-family:Times/**/New;margin:1px/**/2px;content:"url(foo)";src:URL( "a.woff2" )}.n\xa0.m{color:red}'
        '.i{background:image-set(url("a.png") 1x)}@supports selector(: hover){a{--x: ;--y:{a;}}}')
    # Ce n-ar putea fi strâns fără risc oprește construirea.
    for bad in (".a{background:url(data:image/svg+xml;utf8,<svg/>)}", ".a{background:URL(a.png)}",
                ".a{background:image-set(url(a.png) 1x)}", '.a{background:url( /*c*/ "a.png")}', '.a{content:"x}', ".a\\ {color:red}",
                ".a{color:red}/* neînchis"):
        with pytest.raises(ValueError):
            build.minify_css(bad)


def test_every_stylesheet_gets_smaller():
    for f in CSS:
        text = f.read_text(encoding="utf-8")
        assert len(build.minify_css(text)) < len(text), f.name


def test_the_inline_theme_script_is_the_one_whose_hash_csp_allows():
    html = build._env().from_string('{% extends "base.html" %}{% block title %}T{% endblock %}').render(root="")
    inline = re.findall(r"<script>(.*?)</script\b[^>]*>", html, re.S | re.I | re.ASCII)
    assert inline == [build.TEMA_JS]
    digest = "sha256-" + base64.b64encode(hashlib.sha256(inline[0].encode()).digest()).decode()
    assert f"script-src 'self' '{digest}';" in build.security_headers()["Content-Security-Policy"]
    # Ordinea din <head>: cele două meta theme-color, imediat scriptul inline care le schimbă, apoi icoanele și manifestul,
    # apoi foile de stiluri și scripturile cu defer.
    head = html.split("</head>", 1)[0]
    order = ["<" + re.match(r"<(\w+)", t)[1].lower() + (re.search(r'(rel|name)="([^"]+)"', t) or ["", "", ""])[2]
             for t in re.findall(r"<(?:meta|link|script)\b[^>]*>", head, re.I | re.ASCII)]
    assert order[order.index("<metatheme-color"):][:9] == [
        "<metatheme-color", "<metatheme-color", "<script", "<linkicon", "<linkicon", "<linkapple-touch-icon",
        "<linkmanifest", "<linkstylesheet", "<linkstylesheet"]
    assert order.count("<linkstylesheet") == 2 and order.index("<script") == order.index("<metatheme-color") + 2


def test_no_external_script_blocks_rendering_on_any_template():
    for f in sorted((ROOT / "templates").glob("*.html")):
        for tag in re.findall(r"<script\b[^>]*\bsrc=[^>]*>", f.read_text(encoding="utf-8"), re.I | re.ASCII):
            assert re.search(r"\s(defer|async)[\s>]", tag, re.I | re.ASCII), f"{f.name}: {tag}"


# --- În browser --------------------------------------------------------------------------------------------------

class _WithCsp(SimpleHTTPRequestHandler):  # serverul de probă, cu antetele reale ale site-ului
    def end_headers(self):
        for name, value in build.security_headers().items():
            self.send_header(name, value)
        super().end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    out = tmp_path_factory.mktemp("site")
    (out / "static").mkdir()
    for f in (ROOT / "static").iterdir():
        (out / "static" / f.name).write_bytes(f.read_bytes())
    (out / "index.html").write_text(build._env().from_string(
        '{% extends "base.html" %}{% block title %}Probă{% endblock %}{% block content %}<h1>Probă</h1>{% endblock %}'
    ).render(root=""), encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_WithCsp, directory=str(out)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")  # aici, nu la nivelul modulului: testele de mai sus rulează oricum
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat: uv run playwright install --only-shell chromium")
        yield b
        b.close()


def test_minified_stylesheets_have_the_same_rules_in_chromium(browser):
    page = browser.new_page()
    # Chromium păstrează așa cum e scris textul proprietăților personalizate (--serif: a, b), cu spațiile de după virgule;
    # în rest, serializează regulile în forma lor canonică. Spațiul de după o virgulă nu schimbă nicio valoare, deci se
    # scoate din ambele părți înainte de comparare, numai în afara șirurilor.
    rules = r"""(css) => { const s = new CSSStyleSheet(); s.replaceSync(css);
        return Array.from(s.cssRules, (r) => r.cssText.replace(/("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(,)\s+/g,
                                                               (m, str, p) => str || p)); }"""
    tricky = ['@supports selector(: hover) { a { color: red } }', 'a { --x: ; --y:{a;} }', '.y/*z*/.w { margin: 0 }',
              '.f { font-family: Times/**/New; margin: 1px/**/2px }', 'a  :hover , b > c { content: "a, b" }']
    sheets = [(f.name, f.read_text(encoding="utf-8")) for f in CSS] + [(t, t) for t in tricky]
    for name, text in sheets:
        assert page.evaluate(rules, build.minify_css(text)) == page.evaluate(rules, text), name
    # @supports selector(: hover) e o condiție falsă: regula din ea nu se aplică nici după minificare.
    page.set_content("<style>" + build.minify_css(tricky[0]) + "</style><a>x</a>")
    assert page.evaluate("getComputedStyle(document.querySelector('a')).color") != "rgb(255, 0, 0)"
    page.close()


@pytest.mark.parametrize("chosen, color", [(None, "#f7f2e8"), ("dark", "#211a17"), ("light", "#f7f2e8")])
def test_the_chosen_theme_is_applied_before_the_deferred_scripts_under_csp(browser, base, chosen, color):
    context = browser.new_context(base_url=base, color_scheme="light")
    page = context.new_page()
    errors = []
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    if chosen:
        page.add_init_script(f'localStorage.setItem("tema", "{chosen}")')
    # La primul element din <body>, scripturile cu defer n-au rulat încă: ce se vede aici e opera scriptului inline.
    page.add_init_script("""new MutationObserver((_, o) => { if (document.body) { o.disconnect();
        window.__first = [document.documentElement.className, document.documentElement.getAttribute("data-theme"),
                          document.querySelector('meta[name="theme-color"]').content]; } })
        .observe(document, {childList: true, subtree: true});""")
    page.goto("/")
    assert page.evaluate("window.__first") == ["js", chosen, color]
    assert not errors  # CSP n-a blocat nimic
    # Selectorul de temă (js.js, cu defer) bifează alegerea păstrată și o schimbă la clic.
    assert page.locator(f'#tema-{chosen or "system"}').is_checked()
    page.locator("summary.theme-trigger").click()
    page.locator('label:has(#tema-dark)').click()
    assert page.evaluate('[document.documentElement.dataset.theme, localStorage.getItem("tema")]') == ["dark", "dark"]
    context.close()
