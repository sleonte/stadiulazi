"""Un fișier static din altă versiune decât pagina nu rămâne în browser (docs/operare.md, „Cache-ul fișierelor statice”).

Câteva minute după o publicare, Cloudflare poate servi pagina dintr-o versiune și CSS-ul sau JS-ul din alta. Serverul nu
verifică `?v=`: la orice versiune cerută dă fișierul pe care îl are. Testul reproduce cele trei combinații cu un server de
probă, sub antetul pe care îl pune Pages (corect) și sub cel pe care îl punea zona Cloudflare până la 2027-01-01 (greșit).
Antetele de pe stadiulazi.ro nu se pot verifica aici: depind de o regulă din contul Cloudflare.
"""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from pipeline import build

PAGES = "public, max-age=0, must-revalidate"  # antetul implicit al Cloudflare Pages
ZONE = "public, max-age=14400, must-revalidate"  # „Browser Cache TTL” al zonei, fără regula de cache


def test_our_headers_leave_cache_control_to_pages():
    """Regula Cloudflare lasă să treacă antetul site-ului, deci o durată pusă în _headers ar ajunge în browsere."""
    assert "cache-control" not in build.HEADERS.lower()
    assert "cache-control" not in build.markdown_headers(build.SITE_URL).lower()


class _Server(ThreadingHTTPServer):
    page = script = "v1"  # versiunea din care vine pagina, respectiv fișierul static
    cache = PAGES
    not_modified = 0


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        static = self.path.startswith("/static/")
        etag = f'"{self.server.script}"'
        if static and self.headers.get("If-None-Match") == etag:
            self.server.not_modified += 1
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", self.server.cache)
            self.end_headers()
            return
        if static:
            body, kind = f'window.versiune = "{self.server.script}";', "text/javascript"
        else:
            body, kind = f'<!doctype html><script src="/static/a.js?v={self.server.page}" defer></script>', "text/html"
        self.send_response(200)
        if static:
            self.send_header("ETag", etag)
        self.send_header("Cache-Control", self.server.cache if static else PAGES)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    s = _Server(("127.0.0.1", 0), _Handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s
    s.shutdown()
    s.server_close()


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat: uv run playwright install --only-shell chromium")
        yield b
        b.close()


def _loads(browser, server, steps):
    """Versiunea scriptului la fiecare încărcare, în același browser; un pas = (versiunea paginii, a fișierului)."""
    context = browser.new_context()
    page = context.new_page()
    out = []
    for server.page, server.script in steps:
        page.goto(f"http://127.0.0.1:{server.server_address[1]}/")
        out.append(page.evaluate("window.versiune"))
    context.close()
    return out


@pytest.mark.parametrize("steps, healed, stuck", [
    pytest.param([("v2", "v1"), ("v2", "v2")], ["v1", "v2"], ["v1", "v1"], id="pagina nouă, fișierul vechi"),
    pytest.param([("v1", "v2"), ("v1", "v1")], ["v2", "v1"], ["v2", "v2"], id="pagina veche, fișierul nou"),
    # a doua încărcare primește un 304, a treia fișierul nou
    pytest.param([("v2", "v1"), ("v2", "v1"), ("v2", "v2")], ["v1", "v1", "v2"], ["v1", "v1", "v1"],
                 id="fișierul vechi, deja în browser la aceeași adresă"),
])
def test_a_mixed_load_heals_when_the_server_catches_up(browser, server, steps, healed, stuck):
    assert _loads(browser, server, steps) == healed
    assert server.not_modified == len(steps) - len(set(steps))
    server.cache = ZONE  # proba că testul vede problema: cu cele 4 ore, fișierul greșit rămâne la aceeași adresă
    assert _loads(browser, server, steps) == stuck
