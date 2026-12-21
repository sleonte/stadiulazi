"""Seria pe ani (D-025): câte proceduri împotriva României erau deschise la fiecare 31 decembrie."""

import csv
import re
from datetime import date
from pathlib import Path

import pytest

from pipeline import build, content, serie
from pipeline.models import Case, CaseKind, Decision, SeriesCheck, SeriesNote, Source, Stage, StateCase, StateRecord

CONTENT = Path(__file__).parent.parent / "content"
FN, RO, REF, END = Stage.formal_notice, Stage.reasoned_opinion, Stage.referred, Stage.case_closed
SRC = Source(label="Registrul", url="https://ec.europa.eu/x", retrieved=date(2026, 12, 17))


def _case(number, *decisions, active=False, kind=CaseKind.non_communication):
    ds = [Decision(date=date.fromisoformat(d), stage=st, label_ro="x", type_en=t[0] if t else "") for d, st, *t in decisions]
    return Case(number=number, country="RO", kind=kind, kind_ro="x", title="t", active=active, stage=ds[-1].stage, decisions=ds)


def _record(*cases, day=date(2026, 12, 17)):
    return StateRecord(country="RO", retrieved=day, sources=[SRC], open_by_state={c: 1 for c in build.PROTOCOL_ORDER},
                       cases=[StateCase(case=c, opened=c.decisions[0].date, sources=[SRC]) for c in cases])


def _check(years, explained=None):
    return SeriesCheck(source=SRC, years={y: (n, 0, 0) for y, n in years.items()}, explained=explained or {})


def _n(s):
    return {p["year"]: p["n"] for p in s["years"]}


def test_counts_from_first_decision_to_closing():
    s = serie.series(_record(
        _case("INFR(2023)0001", ("2023-05-01", FN), ("2024-12-31", END)),   # închisă chiar la 31 decembrie: nu se mai numără
        _case("INFR(2023)0002", ("2023-12-31", FN), ("2025-01-01", END)),   # deschisă chiar la 31 decembrie: se numără
        _case("INFR(2009)4343", ("2024-10-16", RO), ("2025-11-19", END)),   # începe cu un aviz motivat
        _case("INFR(2025)0001", ("2025-02-01", FN), active=True, kind=CaseKind.bad_application)))
    assert _n(s) == {2023: 2, 2024: 2, 2025: 1} and s["now"]["n"] == 1 and s["now"]["day"] == date(2026, 12, 17)
    assert [(p["opened"], p["closed"], p["non_communication"]) for p in s["years"]] == [(2, 0, 2), (1, 1, 2), (1, 2, 0)]
    assert not s["problems"] and s["n_unclosed"] == 0
    before = 0
    for p in [*s["years"], s["now"]]:
        assert p["n"] == before + p["opened"] - p["closed"]
        before = p["n"]


def test_closed_without_a_closing_decision_ends_at_the_withdrawal():
    withdrawn = _case("INFR(2022)0001", ("2022-03-01", FN), ("2023-03-01", REF), ("2024-03-01", RO, "Withdrawal from the Court"))
    s = serie.series(_record(withdrawn))
    assert _n(s) == {2022: 1, 2023: 1, 2024: 0, 2025: 0} and s["n_unclosed"] == 1 and s["all_withdrawn"] and not s["problems"]
    odd = serie.series(_record(_case("INFR(2022)0002", ("2022-03-01", FN), ("2023-03-01", RO, "Reasoned opinion"))))
    assert _n(odd)[2023] == 0 and not odd["all_withdrawn"] and "fără clasare sau retragere" in odd["problems"][0]


def test_reopened_case_counts_once_a_day_and_is_reported():
    s = serie.series(_record(_case("INFR(2020)0001", ("2020-03-01", FN), ("2021-03-01", END), ("2023-03-01", RO), ("2025-03-01", END))))
    assert _n(s) == {2020: 1, 2021: 0, 2022: 0, 2023: 1, 2024: 1, 2025: 0}
    assert "redeschisă" in s["problems"][0] and serie.report_lines(s)[0].startswith("seria pe ani: INFR(2020)0001")
    # Clasarea din aceeași zi cu altă decizie vine ultima, oricum le-ar lista registrul.
    same = serie.series(_record(_case("INFR(2020)0002", ("2020-03-01", FN), ("2021-03-01", END), ("2021-03-01", RO))))
    assert _n(same)[2021] == 0 and not same["problems"]
    # Dar când istoricul continuă după ea, ziua aceea a fost o redeschidere, nu o clasare definitivă.
    again = _case("INFR(2020)0003", ("2020-01-01", FN), ("2021-12-31", END), ("2021-12-31", FN), ("2024-01-01", END))
    s = serie.series(_record(again))
    assert _n(s) == {2020: 1, 2021: 1, 2022: 1, 2023: 1, 2024: 0, 2025: 0} and "în aceeași zi" in s["problems"][0]
    more = _case("INFR(2020)0003", ("2020-01-01", FN), ("2021-12-31", END), ("2021-12-31", FN), ("2023-01-01", RO), ("2024-01-01", END))
    assert _n(serie.series(_record(more))) == _n(s)
    live = _case("INFR(2020)0004", ("2020-01-01", FN), ("2021-12-31", END), ("2021-12-31", RO), active=True)
    s = serie.series(_record(live))
    assert s["now"]["n"] == 1 and _n(s)[2023] == 1 and s["problems"]


def test_a_decision_dated_after_the_retrieval_does_not_rewrite_the_past():
    s = serie.series(_record(_case("INFR(2020)0001", ("2020-01-01", FN), ("2027-01-01", END))))
    assert _n(s) == {y: 1 for y in range(2020, 2026)} and (s["now"]["n"], s["now"]["closed"]) == (1, 0)
    assert "de după preluare" in s["problems"][0]


def test_the_year_enters_the_series_only_after_it_ends():
    case = _case("INFR(2025)0001", ("2025-02-01", FN), active=True)
    for day, last, now in ((date(2026, 12, 31), 2025, 2026), (date(2027, 1, 1), 2026, 2027)):
        s = serie.series(_record(case, day=day))
        assert (s["last"], s["now"]["year"], s["now"]["n"], s["now"]["opened"]) == (last, now, 1, 0)
    # Nicio procedură cu prima decizie într-un an încheiat: nicio serie.
    assert serie.series(_record(_case("INFR(2026)0001", ("2026-02-01", FN), active=True))) is None


def test_difference_from_the_commission_chart():
    case = _case("INFR(2009)4343", ("2024-10-16", RO), ("2025-11-19", END))
    note = {2024: SeriesNote(case="INFR(2009)4343", extra=1, first_stage=RO, first=date(2024, 10, 16), closed=date(2025, 11, 19), text="De ce.")}
    s = serie.series(_record(case), _check({2024: 0}, note))
    assert s["flows"] == [{"year": 2024, "kind": "opened", "n": 1, "eu": 0, "explained": True}]
    assert [p["year"] for p in s["diffs"]] == [2024] and s["diffs"][0]["explained"].text == "De ce." and s["unchecked"] == [2025]
    assert serie.report_lines(s) == ["seria pe ani: 2025 nu este încă în content/serie_comisie.yaml"]
    # La altă diferență decât cea explicată, explicația nu se mai arată, iar raportul rulării o cere verificată.
    other = serie.series(_record(case), _check({2024: 3, 2025: 0}, note))
    assert other["diffs"][0]["explained"] is None and "diferență nouă" in serie.report_lines(other)[0]
    # Nici dacă registrul corectează istoricul procedurii numite.
    moved = serie.series(_record(_case("INFR(2009)4343", ("2024-10-17", RO), ("2025-11-19", END))), _check({2024: 0}, note))
    assert moved["diffs"][0]["explained"] is None
    for first, last in ((FN, (END,)), (RO, (RO, "Withdrawal from the Court"))):
        other_kind = _case("INFR(2009)4343", ("2024-10-16", first), ("2025-11-19", *last))
        changed = serie.series(_record(other_kind), _check({2024: 0}, note))
        assert changed["diffs"][0]["explained"] is None and len(serie.report_lines(changed)) == 3
    assert serie.series(_record(case), _check({2024: 1, 2025: 0}, note))["diffs"] == []
    # O procedură inițiată și închisă în același an nu schimbă totalul de la 31 decembrie, dar diferența se vede.
    quick = _case("INFR(2024)0002", ("2024-02-01", FN), ("2024-05-01", END))
    flows = serie.series(_record(quick), SeriesCheck(source=SRC, years={2024: (0, 0, 0), 2025: (0, 0, 0)}))
    assert not flows["diffs"] and len(serie.report_lines(flows)) == 2 and "inițiate în 2024" in serie.report_lines(flows)[0]
    assert build.series_context(flows)["flows"] == ("Diferă procedurile inițiate în 2024, 1 în registru și 0 în grafic; "
                                                    "închise în 2024, 1 în registru și 0 în grafic.")
    assert build.series_context(other)["diff_board"] == "2024: 1 din registru, 3 în graficul Comisiei."


def test_chart_starts_at_zero_and_labels_do_not_collide():
    cases = [_case(f"INFR(2007){i:04}", (f"{2007 + i % 19}-02-01", FN), active=True) for i in range(1, 60)]
    ctx = build.series_context(serie.series(_record(*cases)))
    for name, distance in (("wide", 42), ("narrow", 34), ("board", 74)):
        c = ctx[name][0] if name == "board" else ctx[name]
        assert c["ticks"][0] == {"n": 0, "y": c["base"]} and c["ticks"][-1]["n"] >= max(b["n"] for b in c["bars"])
        ratios = [b["h"] / b["n"] for b in c["bars"]]
        assert max(ratios) - min(ratios) < .02
        mids = [b["mid"] for b in c["bars"] if b["label"]]
        assert all(b - a >= distance for a, b in zip(mids, mids[1:], strict=False))
        if name != "board":
            assert c["bars"][0]["label"] and c["bars"][-1]["label"] and c["bars"][-1]["text"]
    # Planșa (D-027): valoarea pe fiecare bară, anii pari sub ea.
    assert all(b["text"] for b in ctx["board"][0]["bars"])
    assert [b["year"] for b in ctx["board"][0]["bars"] if b["label"]] == [b["year"] for b in ctx["board"][0]["bars"] if b["year"] % 2 == 0]


def test_board_keeps_every_value_and_splits_a_long_series():
    """Un an impar cu o diferență are eticheta lui; când barele nu mai au loc de cifre, seria trece pe două rânduri cu
    aceeași scară. Nicio valoare nu dispare."""
    def charts(n_years, value, diffs=()):
        pts = [{"year": 2007 + i, "n": value - (i < 5)} for i in range(n_years)]
        return serie.board_charts({"years": pts, "diffs": [{"year": y} for y in diffs]}, 984, 350, 48, 12, 29, 45)

    (c,) = charts(19, 60, [2013])
    labels = [b["year"] for b in c["bars"] if b["label"]]
    assert 2013 in labels and 2012 not in labels and 2014 not in labels
    for n_years, value, parts in ((24, 99, 1), (25, 99, 2), (19, 120, 2), (30, 120, 2)):
        got = charts(n_years, value)
        assert len(got) == parts and [b["year"] for c in got for b in c["bars"]] == list(range(2007, 2007 + n_years))
        assert all(b["text"] for c in got for b in c["bars"]) and len({c["ticks"][-1]["n"] for c in got}) == 1


def test_chart_keeps_marks_and_zeros_that_have_no_room_for_a_label():
    cases = [_case(f"INFR(2007){i:04}", ("2007-02-01", FN), ("2007-05-01", END)) for i in (1, 2)]
    s = serie.series(_record(*cases), _check({2014: 2, 2015: 3}))
    assert len(s["diffs"]) == 2
    ctx = build.series_context(s)
    for name in ("wide", "narrow", "board"):
        texts = {b["year"]: b["text"] for b in (ctx[name][0] if name == "board" else ctx[name])["bars"]}
        assert texts[2014] == texts[2015] == "0†" and texts[2011] == "0"


def test_commission_file_is_complete_and_explains_2014():
    check = content.load_series_check(CONTENT / "serie_comisie.yaml")
    assert list(check.years) == list(range(2007, max(check.years) + 1))
    before = 0
    for year, (n, opened, closed) in check.years.items():  # transcrierea se leagă: deschise = cele dinainte + inițiate − închise
        assert n == before + opened - closed, year
        before = n
    assert check.explained[2014].case == "INFR(2009)4343"


@pytest.mark.parametrize(("n", "text"), [(0, "nu avea deschisă nicio procedură"), (1, "avea deschisă o procedură"),
                                         (3, "avea deschise 3 proceduri"), (54, "avea deschise 54 de proceduri")])
def test_claim(n, text):
    assert build.series_claim({"day": date(2025, 12, 31), "n": n}) == f"La 31 decembrie 2025, Comisia Europeană {text} împotriva României."


def _page(s):
    env = build._env()
    env.globals.update(regs=None, state_page=True, edition=s["retrieved"], series_path=f"infografice/{build.SERIES_SLUG}/")
    ctx = build.series_context(s)
    sheet = build.series_sheet(ctx, [SRC])
    html = env.get_template("infografic-fisa.html").render(root="../../", s=sheet, retrieved=s["retrieved"])
    return sheet, html, env.get_template("infografic-serie.html").render(root="../../", page_path="x/", **ctx)


def test_sheet_board_and_csv_agree(tmp_path):
    cases = [_case(f"INFR(2023)000{i}", (f"{2022 + i}-02-01", FN), active=True) for i in (1, 3, 4)]
    cases += [_case("INFR(2009)4343", ("2024-10-16", RO), ("2025-11-19", END)), _case("INFR(2025)0009", ("2025-02-01", FN), active=True)]
    note = {2024: SeriesNote(case="INFR(2009)4343", extra=1, first_stage=RO, first=date(2024, 10, 16), closed=date(2025, 11, 19), text="De ce.")}
    s = serie.series(_record(*cases), _check({2023: 1, 2024: 1, 2025: 3}, note))
    sheet, html, board = _page(s)
    table = dict(re.findall(r'<th scope="row">(\d{4})</th><td>(\d+)', html))
    assert table == {"2023": "1", "2024": "2", "2025": "3"}
    bars = re.findall(r'text-anchor="middle">(\d+†?)</text>', board.split('class="serie-mark"')[1])
    assert bars == ["1", "2†", "3"]
    assert sheet["claim"] == "La 31 decembrie 2025, Comisia Europeană avea deschise 3 proceduri împotriva României."
    assert sheet["to_copy"].startswith(sheet["claim"]) and f"stadiulazi.ro/infografice/{build.SERIES_SLUG}" in sheet["to_copy"]
    # Anul în curs nu e în tabel sau în grafic, ci în casetă, cu ziua lui (marcată volatilă).
    assert 'La <span data-volatil>17 decembrie 2026</span>, Comisia Europeană avea deschise 4 proceduri' in html
    assert "<strong>4</strong>" in board and "2026" not in table
    assert 'id="diferenta-2024"' in html and html.count('href="#diferenta-2024"') == 2 and "De ce." in html and "neconfirmată" in html
    assert "Celelalte valori la 31 decembrie din 2023–2025 coincid." in html
    assert html.index('class="serie-table"') < html.index('class="infog-aside"') < html.index('id="h-metoda"')
    assert html.count('class="infog-aside"') == 1 and "ultimul an: 3. La 17 decembrie 2026" in html
    assert "transpus" not in html and "clasament" not in html
    build.write_series_data(s, tmp_path)
    rows = list(csv.DictReader((tmp_path / build.SERIES_CSV).open()))
    assert [(r["an"], r["data_reper"], r["stare_perioada"], r["deschise"], r["deschise_comisia"]) for r in rows] == [
        ("2023", "2023-12-31", "an_incheiat", "1", "1"), ("2024", "2024-12-31", "an_incheiat", "2", "1"),
        ("2025", "2025-12-31", "an_incheiat", "3", "3"), ("2026", "2026-12-17", "provizoriu", "4", "")]


def test_sheet_without_differences_or_chart():
    s = serie.series(_record(_case("INFR(2025)0001", ("2025-02-01", FN), active=True)))
    _, html, board = _page(s)
    assert "†" not in html and "†" not in board and "Graficul Comisiei" not in html
    assert "Sursa: registrul Comisiei Europene" in board
