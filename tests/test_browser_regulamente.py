"""Revenirea din fișa unui regulament pe lista Regulamentelor, într-un browser adevărat (Playwright, Chromium headless).

static/regulamente.js mută focusul pe rândul fișei de unde vine cititorul, iar static/js.js pune colecția în legătura
„Înapoi la regulamente” (#inapoi-<colecție>). Lista este randată din șablonul real (templates/regulamente.html), cu
rânduri de probă; fișele au antetul real (base.html) și legătura „Înapoi” copiată din templates/regulament.html.
Fără Chromium pentru Playwright (de ex. în CI, unde jobul de teste nu îl instalează), testele se sar.
"""

import re
import shutil
import threading
from datetime import date
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from pipeline import build

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).parent.parent
DAY = date(2026, 11, 21)

# (CELEX, număr, nume, colecțiile în care apare). 32023R1114 este în două colecții (scenariul 6), 32022R2065 la fel
# (scenariile 1 și 9: rândul din „termene” vine după cel din „masuri”, deci focusul trebuie să țină seama de colecție).
REGS = [
    ("32023R1114", "2023/1114", "Piețele de criptoactive (MiCA)", ("proceduri", "masuri")),
    ("32017R0625", "2017/625", "Controalele oficiale", ("proceduri",)),
    ("32022R2065", "2022/2065", "Serviciile digitale", ("masuri", "termene")),
    ("32024R1689", "2024/1689", "Inteligența artificială", ("termene",)),
    ("32023R1115", "2023/1115", "Produsele fără defrișări", ("termene",)),
]


def _row(celex, number, name, groups):
    return {
        "celex": celex, "number": number, "kind": "", "name": name, "english": False,
        "ro": SimpleNamespace(stage=SimpleNamespace(value="formal_notice"), stage_label_ro="Punere în întârziere",
                              measures=[]),
        "ro_open": "proceduri" in groups, "ro_undecided": False, "n_open": 3, "n_measures": 5, "n_deadlines": 2,
        "next": date(2027, 1, 1), "last": date(2027, 1, 1), "tracked": [],
        "search": build._fold(f"{name} {number} {celex}"),
    }


def _write_site(out: Path) -> None:
    shutil.copytree(ROOT / "static", out / "static")
    env = build._env()
    rows = {g: [_row(*r) for r in REGS if g in r[3]] for g in ("proceduri", "masuri", "termene")}
    (out / "regulamente").mkdir()
    (out / "regulamente" / "index.html").write_text(env.get_template("regulamente.html").render(
        root="../", retrieved=DAY, window=(date(2024, 1, 1), date(2031, 12, 31)), open_rows=rows["proceduri"],
        closed_rows=[], measure_rows=rows["masuri"], deadline_rows=rows["termene"], total=len(REGS), listed=len(REGS)))
    # Legătura „Înapoi” a fișei, așa cum o scrie șablonul real; dacă se schimbă acolo, testul o urmează.
    back = re.search(r'<a class="back-link"[^>]*>[^<]*</a>', (ROOT / "templates" / "regulament.html").read_text())
    assert back, "templates/regulament.html nu mai are legătura a.back-link"
    page = env.from_string('{% extends "base.html" %}{% block title %}{{ celex }}{% endblock %}'
                           '{% set section = "regulamente" %}{% block content %}' + back.group(0)
                           + '<h1>{{ celex }}</h1>{% endblock %}')
    for celex, *_ in REGS:
        (out / "regulament" / celex).mkdir(parents=True)
        (out / "regulament" / celex / "index.html").write_text(page.render(root="../../", celex=celex))
    (out / "metodologie").mkdir()
    (out / "metodologie" / "index.html").write_text(env.from_string(
        '{% extends "base.html" %}{% block title %}Metodologie{% endblock %}{% set active = "metodologie" %}'
        '{% block content %}<h1>Metodologie</h1>{% endblock %}').render(root="../"))


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    out = tmp_path_factory.mktemp("site")
    _write_site(out)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(out)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except Exception as e:  # orice eșec la pornire înseamnă „fără browser”
            pytest.skip(f"Chromium pentru Playwright nu este instalat ({type(e).__name__}); "
                        "îl instalează: uv run playwright install --only-shell chromium")
        yield b
        b.close()


@pytest.fixture
def page(browser, base):
    context = browser.new_context(base_url=base)
    p = context.new_page()
    yield p
    context.close()


def focused(page):
    """Rândul (CELEX și colecția) care are focusul, sau eticheta elementului cu focus când nu e un rând."""
    return page.evaluate("""() => {
      const a = document.activeElement, li = a && a.closest('.ledger-row');
      return li ? [li.dataset.celex, li.closest('.reg-group').dataset.group] : a.tagName.toLowerCase();
    }""")


# Nu expect_navigation: clicul pe un rând face întâi history.replaceState, pe care Playwright îl socotește navigare.
def open_sheet(page, group, celex):
    page.click(f'.reg-group[data-group="{group}"] .ledger-row[data-celex="{celex}"] .ledger-name a')
    page.wait_for_url(f"**/regulament/{celex}/")


def back_link(page):
    page.click("a.back-link")
    page.wait_for_url(re.compile(r"/regulamente/"))


def test_back_link_focuses_the_row_in_its_collection(page):
    # (1) Din lista nefiltrată, un rând din „termene” → „Înapoi la regulamente” → același rând, tot din „termene”.
    page.goto("/regulamente/")
    open_sheet(page, "termene", "32022R2065")
    assert page.get_attribute("a.back-link", "href").endswith("/regulamente/#inapoi-termene")
    back_link(page)
    assert focused(page) == ["32022R2065", "termene"]
    assert page.url.endswith("/regulamente/")  # fragmentul „#inapoi” nu rămâne în adresă


def test_browser_back_keeps_the_search_and_focuses_the_row(page):
    # (2) ?q=cripto → rând → Înapoi din browser → focus pe rând, căutarea păstrată.
    page.goto("/regulamente/?q=cripto")
    open_sheet(page, "proceduri", "32023R1114")
    page.go_back()
    assert focused(page) == ["32023R1114", "proceduri"]
    assert page.input_value('input[name="q"]') == "cripto"
    assert page.url.endswith("/regulamente/?q=cripto")


def test_reload_does_not_move_focus(page):
    # (3) Reîncărcarea listei, după o revenire: focusul rămâne la începutul paginii.
    page.goto("/regulamente/")
    open_sheet(page, "proceduri", "32017R0625")
    page.go_back()
    assert focused(page) == ["32017R0625", "proceduri"]
    page.reload()
    assert focused(page) == "body"


def test_return_from_another_page_does_not_move_focus(page):
    # (4) Revenire, apoi Metodologie din antet, apoi Înapoi: focusul nu mai sare pe rând.
    page.goto("/regulamente/")
    open_sheet(page, "proceduri", "32017R0625")
    page.go_back()
    assert focused(page) == ["32017R0625", "proceduri"]
    page.click(".masthead details.resources summary")
    page.click('.masthead details.resources a[href$="metodologie/"]')
    page.wait_for_url("**/metodologie/")
    page.go_back()
    assert page.url.endswith("/regulamente/")
    assert focused(page) == "body"


def test_each_list_entry_remembers_its_own_sheet(page):
    # (5) Lista 1 → fișa A → „Înapoi” → lista 2 → fișa B → Înapoi → focus B; încă două Înapoi → lista 1 → focus A.
    page.goto("/regulamente/")
    open_sheet(page, "proceduri", "32017R0625")
    back_link(page)
    open_sheet(page, "termene", "32024R1689")
    page.go_back()
    assert focused(page) == ["32024R1689", "termene"]
    page.go_back()
    assert page.url.endswith("/regulament/32017R0625/")
    page.go_back()
    assert page.url.endswith("/regulamente/")
    assert focused(page) == ["32017R0625", "proceduri"]


def test_sheet_keeps_the_collection_it_was_opened_from(page):
    # (6) 32023R1114 din „proceduri” → „Înapoi” → același CELEX din „masuri” → Înapoi de două ori → pe prima fișă
    # legătura este tot #inapoi-proceduri → „Înapoi” → focus în „proceduri”.
    page.goto("/regulamente/")
    open_sheet(page, "proceduri", "32023R1114")
    back_link(page)
    assert focused(page) == ["32023R1114", "proceduri"]
    open_sheet(page, "masuri", "32023R1114")
    page.go_back()
    assert focused(page) == ["32023R1114", "masuri"]
    page.go_back()
    assert page.url.endswith("/regulament/32023R1114/")
    assert page.get_attribute("a.back-link", "href").endswith("/regulamente/#inapoi-proceduri")
    back_link(page)
    assert focused(page) == ["32023R1114", "proceduri"]


def test_modified_click_leaves_history_alone(page):
    # (7) Ctrl+clic (Cmd+clic pe Mac) pe un rând: fișa se deschide în altă filă, lista nu își schimbă starea.
    page.goto("/regulamente/")
    with page.context.expect_page() as popup:
        page.click('.reg-group[data-group="proceduri"] .ledger-row[data-celex="32017R0625"] .ledger-name a',
                   modifiers=["ControlOrMeta"])
    popup.value.close()
    assert page.url.endswith("/regulamente/")
    assert page.evaluate("history.state") is None


def test_enter_then_back_and_forward_keeps_focusing_the_row(page):
    # (8) Enter pe un rând → Înapoi → Înainte → Înapoi: focus pe rând de fiecare dată.
    page.goto("/regulamente/")
    page.focus('.reg-group[data-group="termene"] .ledger-row[data-celex="32023R1115"] .ledger-name a')
    page.keyboard.press("Enter")
    page.wait_for_url("**/regulament/32023R1115/")
    page.go_back()
    assert focused(page) == ["32023R1115", "termene"]
    page.go_forward()
    assert page.url.endswith("/regulament/32023R1115/")
    page.go_back()
    assert focused(page) == ["32023R1115", "termene"]


def test_changing_the_collection_keeps_the_opened_sheet(page):
    # (9) După revenire, colecția schimbată la „Termene” → Înainte → Înapoi: focus pe rând, cu filtrul păstrat.
    page.goto("/regulamente/")
    open_sheet(page, "termene", "32022R2065")
    page.go_back()
    assert focused(page) == ["32022R2065", "termene"]
    page.select_option('select[name="colectie"]', "termene")
    assert page.url.endswith("/regulamente/?colectie=termene")
    page.go_forward()
    assert page.url.endswith("/regulament/32022R2065/")
    page.go_back()
    assert page.url.endswith("/regulamente/?colectie=termene")
    assert focused(page) == ["32022R2065", "termene"]
    assert page.input_value('select[name="colectie"]') == "termene"
