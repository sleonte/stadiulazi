"""Revenirea din fișa unui regulament pe lista Regulamentelor, într-un browser adevărat (Playwright, Chromium headless).

static/regulamente.js mută focusul pe rândul fișei de unde vine cititorul, iar static/js.js pune colecția în legătura
„Înapoi la regulamente” (#inapoi-<colecție>). Lista este randată din șablonul real (templates/regulamente.html), cu
rânduri de probă; fișele au antetul real (base.html) și legătura „Înapoi” copiată din templates/regulament.html.
Fără executabilul Chromium al lui Playwright (`uv run playwright install --only-shell chromium`), testele se sar; orice
altă eroare la pornirea browserului le face să cadă. CI-ul instalează Chromium în jobul de teste.

Playwright pornește Chromium cu `--disable-back-forward-cache`, deci Înapoi reîncarcă pagina din istoric (ramura
`back_forward` din focusOrigin). Ramura `pageshow` cu `event.persisted` (pagina restaurată din bfcache) are un scenariu
al ei, într-un Chromium pornit fără acel argument. Headless shell refuză însă bfcache oricum, deci scenariul cere
Chromium-ul complet (`uv run playwright install chromium`; CI-ul îl instalează) și se sare acolo unde
există numai shell-ul.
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
from test_browser_registru import pending_search_writes

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).parent.parent
DAY = date(2026, 11, 21)

# (CELEX, număr, nume, colecțiile în care apare). 32023R1114 este în două colecții (scenariul 6), 32022R2065 la fel
# (scenariile 1 și 9: rândul din „termene” vine după cel din „masuri”, deci focusul trebuie să țină seama de colecție).
DIRECT = "32022R2065"  # singurul încadrat „te privește direct” în proba filtrului D-015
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
        "next": date(2027, 1, 1), "last": date(2027, 1, 1), "tracked": [], "direct": celex == DIRECT,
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


def _launch(pw, install, **kw):
    try:
        return pw.chromium.launch(**kw)
    except sync_api.Error as e:
        # Numai executabilul lipsă înseamnă „fără browser”; orice altă eroare cade cu diagnosticul ei.
        if "Executable doesn't exist" not in str(e):
            raise
        pytest.skip(f"Chromium pentru Playwright nu este instalat: {install}")


# Un singur Playwright pe modul: API-ul sincron nu poate porni a doua oară cât timp rulează primul.
@pytest.fixture(scope="module")
def pw():
    with sync_api.sync_playwright() as p:
        yield p


@pytest.fixture(scope="module")
def browser(pw):
    b = _launch(pw, "uv run playwright install --only-shell chromium")
    yield b
    b.close()


# bfcache cere Chromium-ul complet (channel="chromium", noul headless): headless shell îl refuză mereu
# (BackForwardCacheDisabledForDelegate, văzut la 2026-12-01 prin CDP, Page.backForwardCacheNotUsed).
@pytest.fixture(scope="module")
def bfcache_browser(pw):
    b = _launch(pw, "uv run playwright install chromium (bfcache nu merge în headless shell)",
                channel="chromium", ignore_default_args=["--disable-back-forward-cache"])
    yield b
    b.close()


@pytest.fixture
def page(browser, base):
    context = browser.new_context(base_url=base)
    p = context.new_page()
    yield p
    context.close()


def row_link(page, celex, group):
    return page.locator(f'.reg-group[data-group="{group}"] .ledger-row[data-celex="{celex}"] .ledger-name a')


def expect_focus(page, celex, group):
    """Focusul este chiar pe legătura spre fișă din rândul și colecția așteptate (Enter o redeschide)."""
    sync_api.expect(row_link(page, celex, group)).to_be_focused()


def expect_no_focus(page):
    assert page.evaluate("document.activeElement === document.body")


# Nu expect_navigation: clicul pe un rând face întâi history.replaceState, pe care Playwright îl socotește navigare.
def open_sheet(page, group, celex):
    row_link(page, celex, group).click()
    page.wait_for_url(f"**/regulament/{celex}/")


def back_link(page):
    page.click("a.back-link")
    page.wait_for_url(re.compile(r"/regulamente/"))


def test_direct_filter_keeps_only_the_acts_that_concern_you(page):
    page.goto("/regulamente/?direct=1")
    box = page.locator('input[name="direct"]')
    assert box.is_checked()
    # Rândul încadrat apare în fiecare colecție în care este; colecția fără niciunul dispare, celelalte spun câte
    # rânduri rămân din totalul lor, iar numărătoarea generală numără regulamentul o singură dată.
    for group, total in (("masuri", 2), ("termene", 3)):
        rows = page.locator(f'.reg-group[data-group="{group}"] .ledger-row:visible')
        assert [rows.nth(i).get_attribute("data-celex") for i in range(rows.count())] == [DIRECT], group
        assert page.locator(f'.reg-group[data-group="{group}"] .reg-group-n').inner_text() == f"(1 din {total})"
    assert page.locator('.reg-group[data-group="proceduri"]').is_hidden()
    assert page.locator("[data-count]").inner_text() == "1"
    assert "Te privesc direct" in page.locator("body").inner_text()
    box.uncheck()
    assert page.locator(".ledger-row:visible").count() == sum(len(r[3]) for r in REGS)
    assert page.locator('.reg-group[data-group="termene"] .reg-group-n').inner_text() == "(3)"
    assert "direct=1" not in page.url


def test_collection_counts_follow_the_search_and_the_direct_filter(page):
    def texts():
        return page.evaluate("Array.from(document.querySelector('select[name=colectie]').options, o => o.textContent)")
    page.goto("/regulamente/")
    assert texts() == ["Toate colecțiile", "Cu proceduri deschise (2)", "Cu măsuri notificate (2)",
                       "Cu termene în EUR-Lex (3)"]
    page.check('input[name="direct"]')
    assert texts() == ["Toate colecțiile", "Cu proceduri deschise (0)", "Cu măsuri notificate (1)",
                       "Cu termene în EUR-Lex (1)"]
    page.uncheck('input[name="direct"]')
    # Cu o colecție aleasă, celelalte își păstrează numărul de rânduri potrivite (rândurile ascunse se numără).
    page.select_option('select[name="colectie"]', "proceduri")
    page.fill('input[name="q"]', "criptoactive")
    page.wait_for_function("document.querySelector('[data-count]').textContent === '1'")
    assert texts() == ["Toate colecțiile", "Cu proceduri deschise (1)", "Cu măsuri notificate (1)",
                       "Cu termene în EUR-Lex (0)"]
    assert page.locator(".reg-chip-text").all_inner_texts() == ["Căutare: „criptoactive”", "Colecția: Cu proceduri deschise"]


def test_direct_filter_can_be_removed_from_zero_results(page):
    page.goto("/regulamente/?direct=1&q=criptoactive")
    assert page.locator(".ledger-row:visible").count() == 0
    assert page.locator("[data-empty-direct]").is_visible() and page.locator("[data-empty-where]").is_visible()
    assert page.locator("[data-empty] button").count() == 0  # o singură comandă pentru fiecare filtru (D-032)
    page.click("[data-chip=direct]")
    # Jetonul scoate numai filtrul: căutarea rămâne, în câmp și în adresă.
    assert not page.locator('input[name="direct"]').is_checked()
    assert page.locator('input[name="q"]').input_value() == "criptoactive"
    assert "q=criptoactive" in page.url and "direct" not in page.url
    rows = page.locator(".ledger-row:visible")
    assert {rows.nth(i).get_attribute("data-celex") for i in range(rows.count())} == {"32023R1114"}
    assert rows.count() == 2  # MiCA, în colecțiile „proceduri” și „măsuri”
    assert page.evaluate("document.activeElement.dataset.chip") == "q"


def test_removing_the_collection_searches_everywhere(page):
    page.goto("/regulamente/?q=criptoactive&colectie=termene")
    assert page.locator(".ledger-row:visible").count() == 0 and page.locator("[data-clear]").is_visible()
    page.click("[data-chip=colectie]")
    assert page.url.endswith("/regulamente/?q=criptoactive") and page.locator("[data-count]").inner_text() == "1"
    assert page.evaluate("document.activeElement.dataset.chip") == "q" and not page.locator("[data-clear]").is_visible()
    page.keyboard.press("Enter")
    assert page.url.endswith("/regulamente/") and page.evaluate("document.activeElement.name") == "q"


def test_back_link_focuses_the_row_in_its_collection(page):
    # (1) Din lista nefiltrată, un rând din „termene” → „Înapoi la regulamente” → același rând, tot din „termene”.
    page.goto("/regulamente/")
    open_sheet(page, "termene", "32022R2065")
    assert page.get_attribute("a.back-link", "href").endswith("/regulamente/#inapoi-termene")
    back_link(page)
    expect_focus(page, "32022R2065", "termene")
    assert page.url.endswith("/regulamente/")  # fragmentul „#inapoi” nu rămâne în adresă


def test_collection_travels_in_the_link_without_browser_storage(page):
    # Colecția ajunge la fișă în fragmentul legăturii („#din-<colecție>”), nu în stocarea browserului (nota de
    # confidențialitate declară numai tema): cu stocarea blocată, revenirea merge la fel, iar fișa scoate fragmentul.
    # Atingerile sessionStorage se numără în Python, ca să le prindă din ambele documente (lista și fișa).
    touched = []
    page.expose_function("__sessionTouched", lambda where: touched.append(where))
    page.add_init_script("""
      for (const k of ["getItem", "setItem", "removeItem"])
        Storage.prototype[k] = function () {
          if (this === window.sessionStorage) window.__sessionTouched(location.pathname);
          throw new Error("blocat");
        };
    """)
    page.goto("/regulamente/")
    # „termene” e al doilea rând al acestui CELEX: fără colecție, revenirea ar nimeri rândul din „masuri”.
    open_sheet(page, "termene", "32022R2065")
    page.wait_for_function("location.hash === ''")
    assert page.url.endswith("/regulament/32022R2065/")
    assert page.evaluate("history.state && history.state.din") == "termene"
    assert page.get_attribute("a.back-link", "href").endswith("/regulamente/#inapoi-termene")
    back_link(page)
    expect_focus(page, "32022R2065", "termene")
    assert touched == []  # tema citește localStorage; sessionStorage nu se mai atinge, nici pe listă, nici pe fișă


def test_fragment_is_only_read_on_a_regulation_sheet(page):
    # Deschisă direct cu „#din-…” (adresă distribuită), fișa scoate fragmentul, iar fără proveniență legătura „Înapoi”
    # rămâne cea din șablon; pe altă pagină, fragmentul nu e atins.
    page.goto("/regulament/32022R2065/#din-masuri")
    page.wait_for_function("location.hash === ''")
    assert page.get_attribute("a.back-link", "href").endswith("regulamente/")
    page.goto("/metodologie/#din-masuri")
    assert page.evaluate("location.hash") == "#din-masuri"


def test_browser_back_keeps_the_search_and_focuses_the_row(page):
    # (2) ?q=cripto → rând → Înapoi din browser → focus pe rând, căutarea păstrată.
    page.goto("/regulamente/?q=cripto")
    open_sheet(page, "proceduri", "32023R1114")
    page.go_back()
    expect_focus(page, "32023R1114", "proceduri")
    assert page.input_value('input[name="q"]') == "cripto"
    assert page.url.endswith("/regulamente/?q=cripto")


def test_reload_does_not_move_focus(page):
    # (3) Reîncărcarea listei, după o revenire: focusul rămâne la începutul paginii.
    page.goto("/regulamente/")
    open_sheet(page, "proceduri", "32017R0625")
    page.go_back()
    expect_focus(page, "32017R0625", "proceduri")
    page.reload()
    expect_no_focus(page)


def test_return_from_another_page_does_not_move_focus(page):
    # (4) Revenire, apoi Metodologie din antet, apoi Înapoi: focusul nu mai sare pe rând.
    page.goto("/regulamente/")
    open_sheet(page, "proceduri", "32017R0625")
    page.go_back()
    expect_focus(page, "32017R0625", "proceduri")
    page.click(".masthead details.resources summary")
    page.click('.masthead details.resources a[href$="metodologie/"]')
    page.wait_for_url("**/metodologie/")
    page.go_back()
    assert page.url.endswith("/regulamente/")
    expect_no_focus(page)


def test_each_list_entry_remembers_its_own_sheet(page):
    # (5) Lista 1 → fișa A → „Înapoi” → lista 2 → fișa B → Înapoi → focus B; încă două Înapoi → lista 1 → focus A.
    page.goto("/regulamente/")
    open_sheet(page, "proceduri", "32017R0625")
    back_link(page)
    open_sheet(page, "termene", "32024R1689")
    page.go_back()
    expect_focus(page, "32024R1689", "termene")
    page.go_back()
    assert page.url.endswith("/regulament/32017R0625/")
    page.go_back()
    assert page.url.endswith("/regulamente/")
    expect_focus(page, "32017R0625", "proceduri")


def test_sheet_keeps_the_collection_it_was_opened_from(page):
    # (6) 32023R1114 din „proceduri” → „Înapoi” → același CELEX din „masuri” → Înapoi de două ori → pe prima fișă
    # legătura este tot #inapoi-proceduri → „Înapoi” → focus în „proceduri”.
    page.goto("/regulamente/")
    open_sheet(page, "proceduri", "32023R1114")
    back_link(page)
    expect_focus(page, "32023R1114", "proceduri")
    open_sheet(page, "masuri", "32023R1114")
    page.go_back()
    expect_focus(page, "32023R1114", "masuri")
    page.go_back()
    assert page.url.endswith("/regulament/32023R1114/")
    assert page.get_attribute("a.back-link", "href").endswith("/regulamente/#inapoi-proceduri")
    back_link(page)
    expect_focus(page, "32023R1114", "proceduri")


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
    expect_focus(page, "32023R1115", "termene")
    page.go_forward()
    assert page.url.endswith("/regulament/32023R1115/")
    page.go_back()
    expect_focus(page, "32023R1115", "termene")


def test_changing_the_collection_keeps_the_opened_sheet(page):
    # (9) După revenire, colecția schimbată la „Termene” → Înainte → Înapoi: focus pe rând, cu filtrul păstrat.
    page.goto("/regulamente/")
    open_sheet(page, "termene", "32022R2065")
    page.go_back()
    expect_focus(page, "32022R2065", "termene")
    page.select_option('select[name="colectie"]', "termene")
    assert page.url.endswith("/regulamente/?colectie=termene")
    page.go_forward()
    assert page.url.endswith("/regulament/32022R2065/")
    page.go_back()
    assert page.url.endswith("/regulamente/?colectie=termene")
    expect_focus(page, "32022R2065", "termene")
    assert page.input_value('select[name="colectie"]') == "termene"


def test_return_from_bfcache_focuses_the_row(bfcache_browser, base):
    # Lista restaurată din bfcache (pageshow cu persisted): scriptul nu mai rulează, deci focusul vine numai din
    # ascultătorul pageshow. Fișa se deschide cu un clic din script, ca focusul să nu fie deja pe legătură.
    context = bfcache_browser.new_context(base_url=base)
    context.add_init_script("addEventListener('pageshow', e => { window.__persisted = e.persisted; });")
    page = context.new_page()
    try:
        page.goto("/regulamente/?q=cripto")
        expect_no_focus(page)
        # Golit înainte de plecare: după Înapoi, valoarea vine din pageshow-ul revenirii (true din bfcache, false dintr-o
        # încărcare nouă), nu din cel al primei încărcări.
        page.evaluate("window.__persisted = undefined")
        row_link(page, "32023R1114", "masuri").evaluate("a => a.click()")
        page.wait_for_url("**/regulament/32023R1114/")
        page.go_back(wait_until="commit")  # o pagină restaurată din bfcache nu mai dă evenimentul load
        page.wait_for_function("window.__persisted !== undefined")
        assert page.evaluate("window.__persisted") is True, "lista nu a fost restaurată din bfcache"
        expect_focus(page, "32023R1114", "masuri")
        assert page.input_value('input[name="q"]') == "cripto"
        # Legătura pe care s-a dat clic nu mai poartă „#din-masuri” (adresa copiată sau deschisă în altă filă e curată).
        assert "#" not in row_link(page, "32023R1114", "masuri").get_attribute("href")
    finally:
        context.close()


def test_an_immediate_change_cancels_the_pending_search(page):
    page.goto("/regulamente/?direct=1")
    assert pending_search_writes(page, "direct") == 1 and page.url.endswith("?q=20")
