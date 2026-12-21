"""D-029: comparația UE27 și procedurile deschise după tip și stadiu."""

import re
import shutil
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from pipeline import build, serie
from pipeline.markdown import to_markdown
from pipeline.models import Case, CaseKind, Decision, Source, Stage, StateCase, StateRecord

ROOT = Path(__file__).parent.parent
DAY = date(2026, 12, 20)
K, FN, RO, REF, FINES, END = CaseKind, Stage.formal_notice, Stage.reasoned_opinion, Stage.referred, Stage.fines, Stage.case_closed


# --- E1: comparația UE27 ------------------------------------------------------------------------------------------

def _home(opened: dict[str, int], n: int = 120, undated: int = 2, default: int = 40) -> dict:
    """Contextul Acasă pentru `n` directive eligibile; fiecare stat are procedură deschisă la primele `opened[cod]`."""
    def cell(code, i):
        live = i < opened.get(code, default)
        return NS(country=code, stage=FN if live else Stage.due_no_action, cases=[NS(active=True, stage=FN)] if live else [])
    rows = [{"celex": f"3{i:04}", "due": "none" if i < undated else "past", "deadline": None if i < undated else DAY - timedelta(days=1), "cells": [cell(c, i) for c in build.MATRIX_ORDER]} for i in range(n)]
    rows.append({"celex": "future", "due": "future", "deadline": DAY, "cells": [cell(c, 0) for c in build.MATRIX_ORDER]})
    states = build.state_bars(rows, {c: build.BY_CODE[c].name_ro for c in build.MATRIX_ORDER})
    return {"rows": rows, "states": states, "ro_state": states[0], "n_past": n, "n_undated": undated, "retrieved": DAY,
            "sources": build._register_sources(DAY)}


def test_ue27_values_axis_and_median():
    t = build.ue27_context(_home({"RO": 61, "ES": 89, "DK": 35}))
    assert [s["code"] for s in t["states"]] == build.MATRIX_ORDER and t["states"][0]["open"] == 61
    assert t["axis"] == 100 and [k["n"] for k in t["ticks"]] == [0, 25, 50, 75, 100] and t["states"][0]["x"] == 61
    assert t["median"] == 40 and "120 de directive urmărite cu termenul trecut sau fără termen principal (2 fără" in t["covers"]
    over = build.ue27_context(_home({"ES": 101}))
    assert over["axis"] == 125 and [k["n"] for k in over["ticks"]] == [0, 125]
    none = build.ue27_context(_home({}, default=0, undated=0))
    assert none["axis"] == 25 and none["median"] == 0 and "fără termen principal" not in none["covers"]
    empty = build.ue27_context(_home({}, n=0, undated=0))
    assert empty["covers"] == "Setul comparației are 0 directive eligibile."


@pytest.mark.parametrize("ro, n, text", [
    (61, 257, "în România, 61 din 257 de directive eligibile au cel puțin o procedură deschisă a Comisiei Europene."),
    (1, 120, "în România, 1 din 120 de directive eligibile are cel puțin o procedură deschisă a Comisiei Europene."),
    (1, 1, "singura directivă eligibilă are cel puțin o procedură deschisă a Comisiei Europene împotriva României."),
    (0, 1, "singura directivă eligibilă nu are nicio procedură deschisă a Comisiei Europene împotriva României."),
    (0, 0, "comparația UE27 nu are nicio directivă eligibilă.")])
def test_ue27_claim(ro, n, text):
    s = build.ue27_sheet(build.ue27_context(_home({"RO": ro}, n=n, undated=0, default=0)), build._register_sources(DAY))
    assert s["claim"] == f"La 20 decembrie 2026, {text}"
    assert s["to_copy"].startswith(f"{s['claim']} {'Comparația acoperă' if n else 'Setul comparației are 0'}")


def test_ue27_stops_on_figures_that_do_not_match():
    def broken(change):
        home = _home({"RO": 61})
        change(home)
        with pytest.raises(ValueError, match="planșa directive-in-ue27, 2026-12-20: .*așteptat .*găsit"):
            build.ue27_context(home)
    broken(lambda h: h["states"].reverse())
    broken(lambda h: h["states"][3].update(open=41))
    broken(lambda h: h.update(n_past=119))
    broken(lambda h: h["rows"][5].update(celex=h["rows"][6]["celex"]))
    broken(lambda h: h.update(n_undated=3))
    broken(lambda h: h["rows"][0]["cells"][1].cases.clear())
    broken(lambda h: h["rows"][5].update(deadline=None))  # tot eligibilă, dar altă cifră „fără termen principal”
    broken(lambda h: h["rows"][5].update(deadline=DAY))  # termenul din ziua ediției nu a trecut încă


def test_ue27_leaves_out_an_active_case_whose_last_decision_closes_it(capsys):
    closed = NS(active=True, stage=END, number="INFR(2024)0009")
    home = _home({"RO": 1})
    home["rows"][0]["cells"][0].cases.append(closed)  # alături de una la punerea în întârziere: directiva se numără
    home["rows"][1]["cells"][0].cases += [closed, NS(active=True, stage=END, number="INFR(2024)0010")]  # toate: nu, ca pe Acasă
    t = build.ue27_context(home)
    assert t["states"][0]["open"] == 1 and build.UE27_CLOSED in build.ue27_sheet(t, build._register_sources(DAY))["to_copy"]
    out = capsys.readouterr().out
    assert "30001, RO: nu se numără" in out and "INFR(2024)0009, INFR(2024)0010" in out and "30000" not in out
    usual = build.ue27_sheet(build.ue27_context(_home({})), build._register_sources(DAY))
    assert build.UE27_CLOSED in usual["scope"] and build.UE27_CLOSED not in usual["to_copy"]


def test_ue27_plate_fits_with_the_closing_note(tmp_path):
    t = build.ue27_context(_home({"RO": 61, "ES": 89}, n=257, undated=13)) | {"closed_note": build.UE27_CLOSED}
    got = _measure(tmp_path, "infografic-ue27.html", t)
    assert got["height"] == 1620 and not got["over"]


# --- E2: tip × stadiu ---------------------------------------------------------------------------------------------

def _case(i: int, kind: CaseKind, *stages: Stage, active: bool = True) -> Case:
    first = date(2024, 1, 10)
    ds = [Decision(date=first + timedelta(days=90 * j), stage=st, label_ro="x", type_en="x") for j, st in enumerate(stages)]
    return Case(number=f"INFR(2024){i:04}", country="RO", kind=kind, kind_ro=build.YEAR_KIND_RO[kind], title="t", active=active,
                stage=ds[-1].stage, decisions=ds)


def _procs(*cases: Case, day: date = DAY, me: int | None = None):
    src = Source(label="Registrul", url="https://ec.europa.eu/x?memberState=RO", retrieved=day)
    n = sum(c.active for c in cases) if me is None else me
    record = StateRecord(country="RO", retrieved=day, sources=[src], open_by_state={c: n if c == "RO" else 1 for c in build.PROTOCOL_ORDER},
                         cases=[StateCase(case=c, opened=c.decisions[0].date, sources=[src]) for c in cases])
    return build.state_context(record), serie.series(record)


CASES = [_case(1, K.non_communication, FN), _case(2, K.non_communication, FN, RO), _case(3, K.bad_application, FN, RO, REF),
         _case(4, K.bad_application, FN, FINES), _case(5, K.non_communication, FN, END, active=False)]
OUT = _case(9, K.other_law, FN, END)


def _sheet(m, today=DAY):
    return build.matrix_sheet(m, {"states": [{"open": 61}], "retrieved": today}, {"n_open": 62}, today)


def test_matrix_counts_open_cases_once():
    m = build.matrix_context(*_procs(*CASES))
    assert [r["cells"] for r in m["rows"]] == [[1, 1, 0, 0], [0, 0, 0, 0], [0, 0, 1, 1], [0, 0, 0, 0]]
    assert m["totals"] == [1, 1, 1, 1] and m["n"] == m["inside"] == 4 and m["series"] and not m["outside"]
    s = _sheet(m)
    assert s["claim"] == "La 20 decembrie 2026, registrul Comisiei Europene arată 4 proceduri deschise împotriva României."
    assert "Din total, 1 la „Punere în întârziere”; 1 la „Aviz motivat”; 1 la" in s["to_copy"]
    assert s["others"] == {"ue27": 61, "proceduri": 62} and s["plate"]["day"] is None


def test_matrix_keeps_an_open_case_outside_the_four_stages(capsys):
    m = build.matrix_context(*_procs(*CASES, OUT))
    assert m["inside"] == 4 and m["n"] == 5 and "INFR(2024)0009" in capsys.readouterr().out
    assert m["outside"] == "1 procedură deschisă are ultima decizie în afara acestor stadii." and m["by_kind"] == "Subtotal pe tip"
    assert m["outside"] in _sheet(m)["to_copy"]
    alone = _sheet(build.matrix_context(*_procs(OUT)))
    assert "arată 1 procedură deschisă" in alone["claim"] and "Din total" not in alone["to_copy"]


def test_matrix_zero_one_and_an_older_register():
    zero = _sheet(build.matrix_context(*_procs(CASES[4])))
    assert "nu arată nicio procedură deschisă împotriva României." in zero["claim"]
    assert zero["plate"]["value"] == "0" and zero["plate"]["line"] == "proceduri deschise împotriva României"
    one = _sheet(build.matrix_context(*_procs(CASES[0])))
    assert "Procedura este la „Punere în întârziere”." in one["to_copy"] and one["plate"]["line"].startswith("procedură deschisă")
    old = _sheet(build.matrix_context(*_procs(*CASES)), DAY + timedelta(days=1))
    assert old["others"] is None and old["day"] == old["plate"]["day"] == DAY


def test_matrix_stops_when_totals_do_not_match(capsys):
    procs, series = _procs(*CASES, me=7)
    with pytest.raises(ValueError, match="numărul României din registru: așteptat 4, găsit 7"):
        build.matrix_context(procs, series)
    procs, series = _procs(*CASES)
    series["now"]["n"] = 5  # totalul arătat de serie, nu numai cauzele ei
    with pytest.raises(ValueError, match="seria pe ani: așteptat 4, câte cauze numără, găsit 5"):
        build.matrix_context(procs, series)
    series["now"]["n"] = 3
    series["now"]["numbers"].discard("INFR(2024)0001")
    series["problems"].append("INFR(2010)0001: decizie după clasare")  # o observație fără legătură nu explică diferența
    with pytest.raises(ValueError, match=r"seria pe ani: .*diferă \['INFR\(2024\)0001'\]"):
        build.matrix_context(procs, series)
    series["now"]["day"] = DAY - timedelta(days=1)  # altă zi: nu se compară
    assert not build.matrix_context(procs, series)["series"] and not build.matrix_context(procs, None)["series"]
    procs["rows"].append(procs["rows"][0])
    with pytest.raises(ValueError, match="de două ori"):
        build.matrix_context(procs)


def _dated(i: int, active: bool, *steps: tuple[Stage, int]) -> Case:
    """O procedură cu deciziile la atâtea zile față de preluare."""
    c = _case(i, K.bad_application, *(st for st, _ in steps), active=active)
    for d, (_, days) in zip(c.decisions, steps):
        d.date = DAY + timedelta(days=days)
    return c


FIRST_LATER = _dated(7, True, (FN, 1))  # numai în registru
CLOSED_LATER = _dated(8, False, (FN, -90), (END, 1))  # numai în serie
REOPENED_LATER = _dated(9, True, (FN, -90), (END, -30), (RO, 1))  # numai în registru


@pytest.mark.parametrize("odd", [[FIRST_LATER], [CLOSED_LATER], [REOPENED_LATER], [FIRST_LATER, CLOSED_LATER],
                                 [FIRST_LATER, CLOSED_LATER, REOPENED_LATER]])
def test_matrix_compares_cases_with_the_series_not_only_totals(odd, capsys):
    """Deciziile datate după preluare despart cele două numărători, și când totalurile sunt egale: fără legătură, fără oprire."""
    m = build.matrix_context(*_procs(*CASES, *odd))
    out = capsys.readouterr().out
    assert m["n"] == 4 + sum(c.active for c in odd) and not m["series"] and all(c.number in out for c in odd)


@pytest.mark.parametrize("texts", ["toate", "un tip fără text"])
@pytest.mark.parametrize("numbers, message", [([" "], "fără număr INFR"), (["INFR(2024)0001"] * 2, "de două ori")])
def test_matrix_checks_the_case_numbers_even_when_it_would_be_left_out(monkeypatch, texts, numbers, message):
    if texts != "toate":
        monkeypatch.delitem(build.KIND_EXPLAIN, K.non_conformity)
    procs, series = _procs(*CASES[:len(numbers)])
    for r, number in zip(procs["rows"], numbers):
        r["number"] = number
    with pytest.raises(ValueError, match=message):
        build.matrix_context(procs, series)


def test_matrix_is_left_out_for_a_kind_without_text(monkeypatch, capsys):
    monkeypatch.delitem(build.KIND_EXPLAIN, K.non_conformity)  # și când nu are nicio procedură deschisă
    assert build.matrix_context(*_procs(*CASES)) is None
    assert "tip de procedură fără text, ['Neconformitatea transpunerii directivelor']" in capsys.readouterr().out


# --- Fișele și randarea -------------------------------------------------------------------------------------------

def _env(day=DAY):
    env = build._env()
    env.globals.update(regs=None, state_page=True, edition=day, series_path="infografice/x/", matrix_path="infografice/y/")
    return env


def test_sheets_show_every_value_and_markdown_keeps_one_form():
    m = build.matrix_context(*_procs(*CASES, OUT))
    html = _env().get_template("infografic-fisa.html").render(root="../../", s=_sheet(m), retrieved=DAY)
    ids = set(re.findall(r'<th id="([^"]+)"', html))
    assert all(set(h.split()) <= ids for h in re.findall(r'<td headers="([^"]+)"', html)) and html.count("<td headers=") == 25
    assert html.count("Total general · 5") == 1 and 'href="../../infografice/x/#h-curent"' in html
    text = to_markdown(html, "https://x/")
    assert text.count("Subtotal pentru cele patru stadii") == 1 and "Text de copiat" not in text and "Total general · 5" in text
    assert "### Valorile" in text and "| ---" not in text and text.count("Aplicarea greșită a directivelor") == 2  # lista și explicația
    t = build.ue27_context(_home({"RO": 61}))
    html = _env().get_template("infografic-fisa.html").render(root="../../", s=build.ue27_sheet(t, build._register_sources(DAY)), retrieved=DAY)
    assert dict(re.findall(r'<th scope="row">([^<]+)</th><td>(\d+)', html)) == {s["name"]: str(s["open"]) for s in t["states"]}
    assert not re.search(r"\bmai (multe|puține)\b", html) and "transpus" not in html


def _measure(tmp_path, template: str, ctx: dict) -> dict:
    sync_api = pytest.importorskip("playwright.sync_api")
    from pipeline import images
    shutil.copytree(ROOT / "static", tmp_path / "static", dirs_exist_ok=True)
    page = tmp_path / "infografice" / "p.html"
    page.parent.mkdir(exist_ok=True)
    slug = template.removeprefix("infografic-").removesuffix(".html")
    page.write_text(_env().get_template(template).render(root="../", page_path=f"infografice/{slug}/", **ctx))
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat")
        p = browser.new_page(viewport={"width": 1200, "height": 630})
        p.goto(page.as_uri())
        got = p.evaluate(images.ROWS_JS)
        out = {"height": got["height"], "over": p.evaluate(images.OVERFLOW_JS), "fonts": p.evaluate(images.FONTS_JS),
               # Capătul fiecărei bare și fiecare etichetă, față de valoarea lor pe axă.
               "off": p.evaluate("""(axis) => {
                 const off = [];
                 for (const r of document.querySelectorAll('.ue-rows > div')) {
                   const t = r.querySelector('.ue-track').getBoundingClientRect(), i = r.querySelector('i').getBoundingClientRect();
                   off.push(Math.abs(i.right - t.left - t.width * Number(r.querySelector('b').textContent) / axis));
                 }
                 const base = document.querySelector('.ue-track')?.getBoundingClientRect();
                 for (const k of document.querySelectorAll('.ue-ticks > span > span')) {
                   // Prima etichetă începe la zero, ultima se termină la capătul axei, celelalte stau centrate.
                   const r = k.getBoundingClientRect(), n = Number(k.textContent);
                   off.push(Math.abs((n === 0 ? r.left : n === axis ? r.right : (r.left + r.right) / 2) - base.left - base.width * Number(k.textContent) / axis));
                 }
                 return [off.length, Math.max(0, ...off)];
               }""", ctx.get("axis", 1))}
        # O valoare care nu încape în celula ei trebuie văzută, chiar dacă nu iese din planșă.
        p.evaluate("() => { const c = document.querySelector('.ue-rows dt, .mx-table td'); c.style.overflowWrap = 'normal'; c.textContent = '8'.repeat(30); }")
        out["caught"] = p.evaluate(images.OVERFLOW_JS)
        browser.close()
    return out


@pytest.mark.parametrize("home", [_home({"RO": 61, "ES": 89}, n=257, undated=13), _home({}, n=1257, undated=113, default=1250),
                                  _home({}, default=0, undated=0), _home({}, n=0, undated=0)])
def test_ue27_plate_fits_and_bars_match_the_axis(tmp_path, home):
    t = build.ue27_context(home)
    got = _measure(tmp_path, "infografic-ue27.html", t)
    assert got["height"] == 1620 and not got["over"] and not got["fonts"] and got["caught"]
    n, off = got["off"]
    assert n == 27 + (2 if t["axis"] > 100 else t["axis"] // 25 + 1) and off < .1


@pytest.mark.parametrize("cases", [CASES, [OUT], [CASES[4]], [CASES[0]],
                                   [_case(i, list(K)[i % len(K)], FN, *([RO] if i % 2 else [])) for i in range(10, 1210)] + [OUT]])
def test_matrix_plate_fits(tmp_path, cases):
    got = _measure(tmp_path, "infografic-matrice.html", build.matrix_context(*_procs(*cases)))
    assert got["height"] == 1350 and not got["over"] and not got["fonts"] and got["caught"]


def test_a_taller_plate_changes_only_what_no_text_says(tmp_path):
    """Randarea poate alege formatul înalt după ce Markdown-ul și amprentele sunt scrise: textele spun numai lățimea."""
    t = build.ue27_context(_home({"RO": 61}))
    html = _env().get_template("infografic-fisa.html").render(root="../../", s=build.ue27_sheet(t, build._register_sources(DAY)), retrieved=DAY)
    assert "PNG · lățime 1080 px" in html and "1080 × 1620" not in to_markdown(html, "https://x/")
    from pipeline import images
    page = tmp_path / "s.html"
    page.write_text(html)
    images._keep_height(page, "ue27.png", 2700)
    assert 'height="2700"' in page.read_text() and 'height="1620"' not in page.read_text()


def test_fonts_that_are_missing_are_named(tmp_path):
    sync_api = pytest.importorskip("playwright.sync_api")
    from pipeline import images
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat")
        p = browser.new_page()
        p.set_content("<p style='font-family: Inter'>fără @font-face</p>")
        assert p.evaluate(images.FONTS_JS) == ["Stadiu Titluri", "Inter"]
        browser.close()
