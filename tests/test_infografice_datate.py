"""D-016: pachetul lunar al Comisiei și anul într-o imagine (build.ro_decisions, group_packages, package_keys,
package_context, year_context) și cazul cel mai rău al planșei pachetului, randat în Chromium (sărit fără el)."""

import shutil
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from pipeline import build
from pipeline.models import CaseKind, Stage

ROOT = Path(__file__).parent.parent
DAY = date(2026, 12, 6)


def _dec(day: str, stage: Stage, type_en: str, label: str, memo: str | None = None, withdraws: bool = False):
    return NS(date=date.fromisoformat(day), stage=stage, type_en=type_en, label_ro=label, memo_url=memo,
              withdraws_referral=withdraws)


def _case(number: str, decisions: list, kind=CaseKind.non_communication):
    return NS(number=number, kind=kind, kind_ro="Necomunicarea măsurilor de transpunere a directivelor", decisions=decisions)


def _statuses(cases: list) -> list:
    return [NS(country="RO", cases=cases), NS(country="BG", cases=[_case("INFR(2026)9999", [
        _dec("2026-11-19", Stage.formal_notice, "Formal notice Art. 258 TFEU", "Punere în întârziere, art. 258 TFUE")])])]


def _directive(celex: str, number: str, name: str, cases: list, deadline: date | None = None):
    d = NS(celex=celex, number=number, short_name_ro=name, title_ro=f"Directiva (UE) {number} a Parlamentului European",
           title_in_english=False, main_deadline=deadline)
    return NS(directive=d, statuses=_statuses(cases))


def _regulation(celex: str, official: str, name: str, cases: list):
    return NS(regulation=NS(celex=celex, official_ro=official, short_name_ro=name), statuses=_statuses(cases))


FN = ("Formal notice Art. 258 TFEU", "Punere în întârziere, art. 258 TFUE")
AFN = ("Additional formal notice Art. 258 TFEU", "Punere în întârziere suplimentară, art. 258 TFUE")
CLOSE = ("Closing of the case", "Clasarea cauzei")
WITHDRAW = ("Withdrawal from the Court", "Desistare")


def _world():
    shared = _case("INFR(2026)2252", [_dec("2026-11-19", Stage.formal_notice, *FN)], CaseKind.bad_application)
    reports = [
        _directive("32024L0790", "2024/790", "Piețele instrumentelor financiare", [
            _case("INFR(2025)0359", [_dec("2025-03-12", Stage.formal_notice, *FN), _dec("2026-11-19", Stage.formal_notice, *AFN, memo="https://x/inf_26_2269")])],
            date(2026, 3, 29)),
        _directive("32005L0065", "2005/65", "Securitatea porturilor", [shared], date(2007, 6, 15)),
        _directive("32023L2225", "2023/2225", "Creditele de consum", [
            _case("INFR(2026)0131", [_dec("2026-01-29", Stage.formal_notice, *FN), _dec("2026-10-01", Stage.referred, *WITHDRAW, withdraws=True)]),
            _case("INFR(2024)0124", [_dec("2024-01-25", Stage.formal_notice, *FN), _dec("2026-04-29", Stage.case_closed, *CLOSE)])],
            date(2026, 11, 20)),
    ]
    regulations = [_regulation("32004R0725", "Regulamentul (CE) nr. 725/2004", "Securitatea navelor", [shared])]
    return reports, regulations


def test_ro_decisions_one_row_per_decision_with_all_its_acts():
    reports, regulations = _world()
    rows = build.ro_decisions(reports, regulations, date(2025, 1, 1), DAY)
    by = {(r["case"], r["date"].isoformat()): r for r in rows}
    assert len(rows) == 6  # fără decizia din 2024 și fără cea bulgară
    shared = by["INFR(2026)2252", "2026-11-19"]  # o cauză pe o directivă și un regulament: un singur rând
    assert [a["celex"] for a in shared["acts"]] == ["32004R0725", "32005L0065"]
    assert [a["short"] for a in shared["acts"]] == ["Reg. (CE) nr. 725/2004", "Dir. (UE) 2005/65"]
    extra = by["INFR(2025)0359", "2026-11-19"]
    assert extra["extra"] and extra["group"] == Stage.formal_notice and extra["short"] == "Punere în întârziere suplimentară"
    assert extra["memo"] == "https://x/inf_26_2269"
    assert by["INFR(2026)0131", "2026-10-01"]["group"] == "other"  # desistarea nu e o sesizare nouă
    assert by["INFR(2024)0124", "2026-04-29"]["group"] == Stage.case_closed


@pytest.mark.parametrize("type_en", ["Partial withdrawal from the Court", "Referral to Court Art. 258-260(3) TFEU Deferral",
                                     "Modified financial sanction"])
def test_decisions_that_do_not_move_the_case_forward_are_other(type_en):
    dec = _dec("2026-10-01", Stage.referred, type_en, "x")
    assert build._decision_group(dec) == "other"


@pytest.mark.parametrize("label", ["Partial withdrawal", "Desistare", "Adaptarea sancțiunilor financiare",
                                   "Referral to Court 258(ex226) - Deferral"])
def test_old_copies_without_the_english_type_are_recognised_by_their_label(label):
    """Astra r5: o copie veche, fără tipul englezesc, a unei retrageri parțiale nu e o sesizare nouă."""
    assert build._decision_group(_dec("2019-10-10", Stage.referred, "", label)) == "other"
    assert build._decision_group(_dec("2019-10-10", Stage.referred, "", "Sesizarea Curții, art. 258 TFUE")) == Stage.referred


def test_article_260_rows_keep_the_article():
    dec = _dec("2026-10-01", Stage.fines, "Formal notice Art. 260 TFEU", "Punere în întârziere, art. 260 TFUE")
    assert build._decision_group(dec) == Stage.fines
    assert build._short_label(dec.label_ro, Stage.fines) == "Punere în întârziere, art. 260"


def test_year_context_counts_and_months():
    reports, regulations = _world()
    rows = build.ro_decisions(reports, regulations, date(2025, 1, 1), DAY)
    y = build.year_context(rows, reports, regulations, 2026, DAY)
    # inițiate în 2026: 0131 (ian) și 2252 (nov); 0359 a început în 2025, 0124 în 2024
    assert (y["opened"], y["closed"], y["deadlines"], y["final"]) == (2, 1, 2, False)
    assert [m["k"] for m in y["months"]] == [1, 0, 0, 1, 0, 0, 0, 0, 0, 1, 2, 0]
    assert [m["state"] for m in y["months"]][10:] == ["done", "now"]
    y25 = build.year_context(rows, reports, regulations, 2025, DAY)
    assert y25["final"] and y25["opened"] == 1 and all(m["state"] == "done" for m in y25["months"])
    # un act fără starea României nu oprește numărătoarea
    lonely = NS(directive=reports[0].directive, statuses=[NS(country="BG", cases=[])])
    assert build.year_context(rows, [*reports, lonely], regulations, 2026, DAY)["opened"] == 2


def _row(day: str, case: str) -> dict:
    return {"date": date.fromisoformat(day), "case": case, "memo": "", "group": Stage.formal_notice}


def test_package_keys_stay_where_they_were_published():
    packages = build.group_packages([_row("2026-07-08", "A"), _row("2026-07-14", "B"), _row("2026-03-11", "C")])
    assert build.package_keys(packages, {}) == (["2026-03-11", "2026-07-08"], [])
    # o decizie mai veche apare în registru: ediția din iulie își păstrează adresa
    packages = build.group_packages([_row("2026-07-07", "Z"), _row("2026-07-08", "A"), _row("2026-07-14", "B")])
    known = {"2026-07-08": ["2026-07-08", "2026-07-14"], "2026-01-29": ["2026-01-29"]}
    assert build.package_keys(packages, known) == (["2026-07-08"], ["2026-01-29"])


def test_package_keys_follow_the_kept_days_when_the_key_day_disappears():
    """Ziua-cheie dispare din registru (sau i se corectează data): ediția își păstrează adresa prin celelalte zile ale ei."""
    known = {"2026-07-08": ["2026-07-08", "2026-07-14"], "2026-03-11": ["2026-03-11"]}
    packages = build.group_packages([_row("2026-03-11", "C"), _row("2026-07-14", "B")])
    assert build.package_keys(packages, known) == (["2026-03-11", "2026-07-08"], [])


def test_a_key_published_alone_is_not_given_twice():
    """Ediția din 14 iulie publicată singură, apoi o decizie din 8 iulie (din alt pachet, cu alt comunicat): fiecare
    ediție are adresa ei, iar /2026-07-14/ rămâne a zilei de 14."""
    known = {"2026-07-14": ["2026-07-08", "2026-07-14"]}
    rows = [_row("2026-07-01", "A"), {**_row("2026-07-08", "B"), "memo": "https://x/1"}, {**_row("2026-07-14", "C"), "memo": "https://x/2"}]
    packages = build.group_packages(rows)
    assert [[r["case"] for r in p] for p in packages] == [["A", "B"], ["C"]]
    assert build.package_keys(packages, known) == (["2026-07-01", "2026-07-14"], [])


def test_a_published_key_is_kept_when_its_edition_is_split():
    """Ediția publicată la 8 iulie cuprindea 7–8 iulie; două comunicate o despart: ziua de 8 își păstrează adresa, iar
    7 iulie primește una nouă (nu aceeași)."""
    known = {"2026-07-08": ["2026-07-07", "2026-07-08"]}
    rows = [{**_row("2026-07-07", "A"), "memo": "https://x/RO/inf_26_1"}, {**_row("2026-07-08", "B"), "memo": "https://x/RO/inf_26_2"}]
    packages = build.group_packages(rows)
    assert len(packages) == 2 and build.package_keys(packages, known) == (["2026-07-07", "2026-07-08"], [])


def test_the_same_press_release_in_two_languages_is_one_package():
    rows = [{**_row("2026-01-29", "A"), "memo": "https://ec.europa.eu/commission/presscorner/detail/RO/inf_26_115"},
            {**_row("2026-01-30", "B"), "memo": "https://ec.europa.eu/commission/presscorner/detail/EN/INF_26_115"}]
    assert len(build.group_packages(rows)) == 1


def test_no_editions_still_writes_both_archives(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    gallery = build.write_dated_infographics(build._env(), [], [], date(2025, 3, 1))
    assert (tmp_path / "site/infografice/pachet/index.html").is_file() and (tmp_path / "site/infografice/anul/index.html").is_file()
    assert [s["slug"] for s in gallery] == ["anul/2025"]


def test_first_decision_is_the_earliest_over_every_copy_of_a_case():
    """Aceeași cauză pe o directivă (istoric din 2026) și pe un regulament (și o decizie din 2025): inițiată în 2025,
    oricare ar fi ordinea actelor."""
    late = _case("INFR(2025)0001", [_dec("2026-02-01", Stage.reasoned_opinion, "Reasoned opinion Art. 258 TFEU", "Aviz motivat")])
    early = _case("INFR(2025)0001", [_dec("2025-11-01", Stage.formal_notice, *FN), *late.decisions])
    reports = [_directive("32024L0001", "2024/1", "A", [late])]
    regulations = [_regulation("32024R0001", "Regulamentul (UE) 2024/1", "B", [early])]
    rows = build.ro_decisions(reports, regulations, date(2025, 1, 1), DAY)
    assert build.year_context(rows, reports, regulations, 2026, DAY)["opened"] == 0
    assert build.year_context(rows, reports, regulations, 2025, DAY)["opened"] == 1


def test_a_decision_copied_without_its_english_type_is_counted_once():
    """Aceeași decizie pe două acte, una dintre copii fără tipul englezesc (date vechi): un singur rând, cu ambele acte."""
    full = _case("INFR(2026)2252", [_dec("2026-11-19", Stage.formal_notice, *FN)])
    old = _case("INFR(2026)2252", [_dec("2026-11-19", Stage.formal_notice, "", FN[1])])
    reports = [_directive("32005L0065", "2005/65", "Porturi", [full])]
    regulations = [_regulation("32004R0725", "Regulamentul (CE) nr. 725/2004", "Nave", [old])]
    rows = build.ro_decisions(reports, regulations, date(2025, 1, 1), DAY)
    assert len(rows) == 1 and [a["celex"] for a in rows[0]["acts"]] == ["32004R0725", "32005L0065"]
    y = build.year_context(rows, reports, regulations, 2026, DAY)
    assert y["n_decisions"] == 1 and y["months"][10]["k"] == 1


def test_an_older_decision_keeps_every_act_of_its_case():
    """Istorice parțiale: decizia din 2025 e numai pe copia regulamentului, dar rândul ei are și directiva."""
    late = _case("INFR(2025)0001", [_dec("2026-02-01", Stage.reasoned_opinion, "Reasoned opinion Art. 258 TFEU", "Aviz motivat")])
    early = _case("INFR(2025)0001", [_dec("2025-11-01", Stage.formal_notice, *FN), *late.decisions])
    reports = [_directive("32024L0001", "2024/1", "A", [late])]
    regulations = [_regulation("32024R0001", "Regulamentul (UE) 2024/1", "B", [early])]
    rows = build.ro_decisions(reports, regulations, date(2025, 1, 1), DAY)
    assert len(rows) == 2 and all([a["celex"] for a in r["acts"]] == ["32024L0001", "32024R0001"] for r in rows)


def test_additional_decisions_are_read_from_the_english_type():
    reports = [_directive("32024L0001", "2024/1", "A", [_case("INFR(2026)0001", [
        _dec("2026-11-19", Stage.formal_notice, "Additional formal notice Art. 258 TFEU", "Punere în întârziere, art. 258 TFUE")])])]
    assert build.ro_decisions(reports, [], date(2025, 1, 1), DAY)[0]["extra"]


def test_the_keys_file_is_not_read_as_an_act(tmp_path):
    """Fișierul cheilor stă într-un subfolder al datelor prelucrate: uneltele care citesc data/processed/*.json sau
    3*.json ca acte (pipeline.impact --todo, run) nu-l văd."""
    from pipeline import run
    keys = tmp_path / run.PROCESSED.relative_to(run.ROOT) / "infografice" / "pachete.json"
    keys.parent.mkdir(parents=True)
    keys.write_text("{}")
    processed = keys.parent.parent
    assert not list(processed.glob("*.json")) and not list(processed.glob("3*.json"))
    assert "package_keys_file=PROCESSED / \"infografice\" / \"pachete.json\"" in (ROOT / "pipeline" / "run.py").read_text()


def test_package_keys_file_is_kept_between_runs(tmp_path, monkeypatch):
    reports, regulations = _world()
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    keys = tmp_path / "pachete.json"
    env = build._env()
    build.write_dated_infographics(env, reports, regulations, DAY, keys)
    first = keys.read_text()
    assert '"2026-11-19"' in first and (tmp_path / "site/infografice/pachet/2026-11-19/plansa.html").is_file()
    shutil.rmtree(tmp_path / "site")
    build.write_dated_infographics(env, reports, regulations, DAY, keys)
    assert keys.read_text() == first
    page = (tmp_path / "site/infografice/pachet/2026-11-19/index.html").read_text()
    assert "Pachetul Comisiei din 19 noiembrie 2026" in page and "transpus" not in page
    assert "Una dintre decizii este suplimentară" in page
    year = (tmp_path / "site/infografice/anul/2026/index.html").read_text()
    assert "Bilanț provizoriu" in year and "lună în curs, parțială" in year


# --- Cazul cel mai rău al planșei, în Chromium -------------------------------------------------------------------

sync_api = pytest.importorskip("playwright.sync_api")


def _worst(n: int, start: int = 0) -> list[dict]:
    labels = [("A doua punere în întârziere suplimentară, art. 258 TFUE", Stage.formal_notice),
              ("Referral to Court Art. 258-260(3) TFEU Deferral (formularea Comisiei, în engleză)", "other"),
              ("Punere în întârziere, art. 260 TFUE", Stage.fines), ("Aviz motivat suplimentar articolul 258 din TFUE", Stage.reasoned_opinion),
              ("Sesizarea Curții, art. 258/260(3) TFUE", Stage.referred), ("Clasarea cauzei", Stage.case_closed)]
    act = {"celex": "32019R0317", "name": "Instituirea unui sistem de performanță și de tarifare în cadrul cerului unic european " * 2,
           "official": "Regulamentul de punere în aplicare (UE) 2019/317", "path": "regulament/32019R0317/",
           "short": "Reg. (UE) 2019/317"}
    out = []
    for i in range(n):
        label, group = labels[(start + i) % len(labels)]
        out.append({"date": date(2026, 7, 8 + i % 7), "case": f"INFR(2026){2000 + i}", "case_url": "",
                    "memo": "https://ec.europa.eu/commission/presscorner/detail/RO/inf_26_1376",  # titlul lung, „Pachetul lunar…”
                    "kind": CaseKind.other_law, "kind_ro": "aplicare greșită a dreptului UE", "kind_full": "", "label": label,
                    "short": build._short_label(label, group), "group": group, "extra": True, "acts": [act, act, act]})
    return out


@pytest.mark.parametrize("n, start, other", [(1, 1, True), (2, 0, True), (3, 0, True), (4, 0, True), (6, 0, True), (7, 0, True),
                                             (10, 0, True), (11, 0, True), (15, 0, True), (16, 0, True), (17, 0, True), (40, 0, True),
                                             (3, 0, False), (6, 0, False), (10, 0, False), (16, 0, False), (17, 0, False)])
def test_package_worst_case_fits(tmp_path, n, start, other):
    """Etichete și nume cât mai lungi, cinci casete, mai multe zile și acte: planșa nu depășește (images.OVERFLOW_JS)
    și niciun text al unui rând nu iese din coloana lui."""
    from pipeline import images
    env = build._env()
    rows = _worst(n, start) if other else [r for r in _worst(2 * n) if r["group"] != "other"][:n]
    ed = build.package_context(rows, DAY)  # (1, 1): o ediție numai cu o amânare; fără „altă decizie”: pragurile goale
    assert other or (not ed["n_other"] and ed["n"] == n)
    shutil.copytree(ROOT / "static", tmp_path / "static")
    page = tmp_path / "infografice" / "pachet" / ed["key"] / "plansa.html"
    page.parent.mkdir(parents=True)
    assert ed["title"] == "Pachetul lunar al Comisiei pentru România"
    page.write_text(env.get_template("infografic-pachet.html").render(
        root="../../../", page_path=f"infografice/pachet/{ed['key']}/", **ed))
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat")
        p = browser.new_page(viewport={"width": 1200, "height": 630})
        p.goto(page.as_uri())
        assert not p.evaluate(images.OVERFLOW_JS)
        spill = p.evaluate("""() => [...document.querySelectorAll('.pk-rows li > p')].some(col => {
          const r = col.getBoundingClientRect();
          return [...col.querySelectorAll('*')].some(e => e.getBoundingClientRect().right > r.right + 1);
        })""")
        browser.close()
    assert not spill


def test_a_day_bringing_a_new_press_release_starts_a_new_package():
    """Astra r5: comunicatele A, A+B, B în zile la rând sunt două ediții: A | A+B, B."""
    m = "https://ec.europa.eu/commission/presscorner/detail/RO/"
    rows = [{**_row("2026-05-05", "A"), "memo": m + "inf_26_1"},
            {**_row("2026-05-06", "B"), "memo": m + "inf_26_1"}, {**_row("2026-05-06", "C"), "memo": m + "inf_26_2"},
            {**_row("2026-05-07", "D"), "memo": m + "inf_26_2"}]
    assert [[r["case"] for r in p] for p in build.group_packages(rows)] == [["A"], ["B", "C", "D"]]


def _render_fits(tmp_path, html: str) -> bool:
    """True când planșa scrisă în tmp_path/infografice/x/y/og.html nu depășește în Chromium (sare fără Chromium)."""
    from pipeline import images
    shutil.copytree(ROOT / "static", tmp_path / "static", dirs_exist_ok=True)
    page = tmp_path / "infografice" / "x" / "y" / "og.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(html)
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat")
        p = browser.new_page(viewport={"width": 1200, "height": 630})
        p.goto(page.as_uri())
        # Astra (PR 2): planșa se măsoară numai cu CSS-ul real încărcat (root="../../../" față de infografice/x/y/).
        assert p.evaluate("getComputedStyle(document.querySelector('.board')).display") == "flex"
        bad = p.evaluate(images.OVERFLOW_JS)
        browser.close()
    return not bad


@pytest.mark.parametrize("memo, big, extras", [(True, False, False), (False, True, True), (True, True, True)])
def test_package_preview_fits(tmp_path, memo, big, extras):
    """D-017 (5): previzualizarea 1200×630 a pachetului, cu titlul fără comunicat (mai lung), cifre de trei cifre și
    rândul cu sancționarea și celelalte decizii, încape."""
    k = 888 if big else 1
    ed = {"memos": ["https://x/inf_26_1"] if memo else [], "when": "28 septembrie–4 octombrie 2026", "n": 5 * k,
          "boxes": [(st, "", k) for st in (*build.PACKAGE_BOXES, Stage.fines)] if extras else [(st, "", k) for st in build.PACKAGE_BOXES],
          "n_other": k if extras else 0, "retrieved": DAY}
    ctx = build.og_package(ed)
    assert [b[1] for b in ctx["og_boxes"]] == list(build.OG_BOX_LABEL.values()) and ctx["n_fines"] == (k if extras else 0)
    html = build._env().get_template("infografic-og.html").render(root="../../../", page_path="infografice/pachet/2026-09-28/", **ctx)
    assert ("Procedura de sancționare" in html) == extras
    assert _render_fits(tmp_path, html)


@pytest.mark.parametrize("final, big", [(False, False), (True, True)])
def test_year_preview_fits(tmp_path, final, big):
    v = 999 if big else 1
    months = [{"abbr": a, "k": v, "pct": 100, "state": "done" if final or i < 11 else "now"}
              for i, a in enumerate(("ian", "feb", "mar", "apr", "mai", "iun", "iul", "aug", "sept", "oct", "nov", "dec"))]
    y = {"year": 2026, "final": final, "until": DAY, "opened": v, "closed": v, "deadlines": v, "months": months, "retrieved": DAY}
    html = build._env().get_template("infografic-og.html").render(root="../../../", page_path="infografice/anul/2026/", **build.og_year(y))
    assert ("Bilanț provizoriu" in html) != final
    assert _render_fits(tmp_path, html)


def test_dated_sheets_point_og_image_to_their_preview(tmp_path, monkeypatch):
    """Fișele pachetului și ale anului au og:image 1200×630 spre og.png, cu un text alternativ cu valorile."""
    monkeypatch.setattr(build, "SITE", tmp_path)
    reports, regulations = _world()
    build.write_dated_infographics(build._env(), reports, regulations, DAY)
    for page in ("pachet/2026-11-19", "anul/2026"):
        html = (tmp_path / "infografice" / page / "index.html").read_text()
        assert (tmp_path / "infografice" / page / "og.html").is_file()
        assert f'og:image" content="{build.SITE_URL}/infografice/{page}/og.png"' in html
        assert 'og:image:width" content="1200"' in html and 'og:image:height" content="630"' in html
    assert "2 puneri în întârziere" in (tmp_path / "infografice/pachet/2026-11-19/index.html").read_text().split('og:image:alt" content="')[1].split('"')[0]


def test_year_preview_alt_tells_a_month_without_decisions_from_a_future_month(tmp_path, monkeypatch):
    """Textul alternativ al anului: o lună trecută fără decizii are 0, o lună încă nevenită are „fără date”."""
    monkeypatch.setattr(build, "SITE", tmp_path)
    reports, regulations = _world()
    build.write_dated_infographics(build._env(), reports, regulations, date(2026, 11, 25))
    html = (tmp_path / "infografice" / "anul" / "2026" / "index.html").read_text()
    alt = html.split('og:image:alt" content="')[1].split('"')[0]
    assert "Decizii ale Comisiei pe lună: ian 1; feb 0;" in alt and alt.endswith("nov 2; dec fără date.")


def _measure(i: int, country: str = "RO"):
    return NS(country=country, title=f"Legea nr. {i}/2026", journal_number=str(i), journal_date=None, notified=None)


def _term_report(celex: str, deadline: date, name: str, n_ro: int = 0, n_states: int = 0, dup: bool = False):
    m = _measure(0)
    acts = [_measure(i) for i in range(n_ro)] + ([_measure(0)] if dup else [])
    statuses = [NS(country="RO", measures=acts, stage=Stage.not_due, stage_label_ro="Termen neîmplinit")]
    statuses += [NS(country=f"S{i}", measures=[m] if i < n_states else [], stage=Stage.not_due) for i in range(26)]
    d = NS(celex=celex, short_name_ro=name, main_deadline=deadline, transposition_notes=[], number="2026/1",
           official_number="", signed=None, in_force=None)
    return NS(directive=d, statuses=statuses)


def test_terms_window_months_recent_and_formats(monkeypatch):
    """D-017 (1): fereastra de șase luni (inclusiv ziua datelor și aceeași zi peste șase luni), lunile, termenele din
    ultimele 30 de zile separat, actele României și formatul planșei."""
    monkeypatch.setattr(build, "official_number", lambda d: "Directiva (UE) 2026/1")
    reports = [_term_report("A", date(2026, 12, 6), "Azi", 1, 3), _term_report("B", date(2027, 6, 6), "Peste șase luni"),
               _term_report("C", date(2027, 6, 7), "Prea târziu"), _term_report("D", date(2026, 11, 6), "Acum 30 de zile"),
               _term_report("E", date(2026, 11, 5), "Prea devreme"), _term_report("F", date(2026, 12, 5), "Ieri"),
               _term_report("G", date(2026, 12, 6), "Tot azi")]
    t = build.terms_context(reports, DAY)
    assert [r["celex"] for r in t["rows"]] == ["A", "G", "B"] and [r["celex"] for r in t["recent"]] == ["D", "F"]
    assert [m["label"] for m in t["months"]] == ["Decembrie 2026", "Iunie 2027"] and t["h"] == 1080
    assert t["rows"][0]["n_ro"] == 1 and t["rows"][0]["n_states"] == 4 and t["rows"][0]["states"] == 27
    # Astra r1: un act înregistrat pentru două termene (Ordonanța 1/2026 la DAC9) se numără o dată
    dup = build.terms_context([_term_report("H", date(2027, 1, 1), "Dublură", 2, dup=True)], DAY)
    assert dup["rows"][0]["n_ro"] == 2
    many = [_term_report(f"X{i:02}", date(2026, 12, 6) + timedelta(days=13 * i), "x") for i in range(14)]
    t = build.terms_context(many, DAY)
    shown = sum(len(m["rows"]) for m in t["months"])
    assert t["h"] == 1620 and shown <= build.TERMS_ROWS - 1 and shown + t["more"] == 14
    assert build.terms_context(many[:8], DAY)["h"] == 1350 and build.terms_context(many[:9], DAY)["h"] == 1620
    assert build.terms_context([], DAY)["months"] == []


@pytest.mark.parametrize("n, spread, recent, day", [
    (0, 1, 0, date(2026, 12, 30)), (4, 4, 30, date(2026, 12, 30)), (5, 1, 0, date(2026, 12, 30)),
    (7, 7, 0, date(2026, 12, 30)), (8, 7, 8, date(2026, 12, 30)), (9, 7, 1, date(2026, 12, 30)),
    (12, 7, 0, date(2026, 12, 30)), (12, 7, 30, date(2026, 12, 30)), (14, 7, 15, date(2026, 12, 30)),
    (20, 1, 30, date(2026, 12, 30)), (20, 7, 30, date(2026, 12, 30)),
    # Astra (PR 2): în ianuarie zilele recente trec peste capătul anului și fiecare are anul alături
    (4, 4, 30, date(2027, 1, 15)), (8, 7, 30, date(2027, 1, 15)), (20, 7, 30, date(2027, 1, 15))])
def test_terms_worst_case_fits(tmp_path, monkeypatch, n, spread, recent, day):
    """Fable r1: nume pe două rânduri, câte o lună nouă la fiecare rând (șapte luni în fereastră), sute de acte și
    până la 30 de zile recente, peste capătul anului: formatul și rândurile ies din buget, planșa nu depășește."""
    monkeypatch.setattr(build, "official_number", lambda d: "Directiva (UE) 2026/1")
    long = "Modificarea Directivei 2009/138/CE în ceea ce privește proporționalitatea, calitatea supravegherii " * 2
    months = [day, *(build._months_later(day.replace(day=1), m) for m in range(1, 7))]
    reports = [_term_report(f"X{i:02}", months[i % spread], long, 288 if i % 2 else 0) for i in range(n)]
    reports += [_term_report(f"R{i:02}", day - timedelta(days=30 - i), long) for i in range(recent)]
    t = build.terms_context(reports, day)
    assert sum(len(m["rows"]) for m in t["months"]) + t["more"] == n
    html = build._env().get_template("infografic-termene.html").render(root="../../../", page_path="", recent_n=30, **t)
    assert _render_fits(tmp_path, html)


def _direct_reg(celex: str, name: str, stage=Stage.due_no_action, scanned=True):
    ro = NS(country="RO", stage=stage)
    return NS(regulation=NS(celex=celex, short_name_ro=name), statuses=[ro], scanned=DAY if scanned else None,
              cases_fetched=False)


def _direct_dir(celex: str, name: str, stage: Stage, deadline: date):
    return NS(directive=NS(celex=celex, short_name_ro=name, main_deadline=deadline),
              statuses=[NS(country="RO", stage=stage)])


def test_direct_counts_stages_regulations_and_examples():
    """D-017 (2): numai actele încadrate; stadiile directivelor; regulamentele cu procedură, fără, neverificate;
    exemplele fixe care există, completate cu directivele cu termenul cel mai recent."""
    reports = [_direct_dir("32024L2853", "Produsele cu defecte", Stage.not_due, date(2026, 12, 9)),
               _direct_dir("32020L0001", "A", Stage.formal_notice, date(2022, 1, 1)),
               _direct_dir("32021L0001", "B", Stage.case_closed, date(2023, 1, 1)),
               _direct_dir("32019L0001", "Neîncadrată", Stage.referred, date(2021, 1, 1))]
    regs = [_direct_reg("32024R0886", "Plățile instant", Stage.formal_notice), _direct_reg("32020R0001", "R"),
            _direct_reg("32021R0001", "Neverificat", scanned=False)]
    chosen = {"32024L2853", "32020L0001", "32021L0001", "32024R0886", "32020R0001", "32021R0001"}
    t = build.direct_context(reports, regs, DAY, chosen)
    assert (t["n"], t["n_dir"], t["n_reg"]) == (6, 3, 3)
    assert dict((st, k) for st, _, k in t["stages"]) == {Stage.not_due: 1, Stage.due_no_action: 0, Stage.case_closed: 1,
                                                          Stage.formal_notice: 1, Stage.reasoned_opinion: 0,
                                                          Stage.referred: 0, Stage.fines: 0}
    assert (t["reg_open"], t["reg_none"], t["reg_unchecked"]) == (1, 1, 1)
    assert [a["celex"] for a in t["examples"]] == ["32024L2853", "32024R0886", "32021L0001"]
    assert t["examples"][1]["stage_label"] == "Punere în întârziere"
    unchecked = next(a for a in build.direct_context(reports, regs, DAY, {"32021R0001"})["examples"] if a)
    assert unchecked["stage_label"] == "Situație neverificată în registru"
    assert build.direct_context([], [], DAY, set())["n"] == 0


@pytest.mark.parametrize("empty", [False, True])
def test_direct_worst_case_fits(tmp_path, empty):
    long = "Instituirea cardului european pentru dizabilitate și a cardului european de parcare pentru persoanele " * 2
    reports = [] if empty else [_direct_dir(f"3202{i}L000{i}", long, st, date(2026, 1, 1 + i))
                                for i, st in enumerate(build.DIRECT_STAGES)]
    regs = [] if empty else [_direct_reg(f"3202{i}R0001", long, Stage.fines if i else Stage.due_no_action, scanned=i != 2)
                             for i in range(3)]
    chosen = {r.directive.celex for r in reports} | {r.regulation.celex for r in regs}
    t = build.direct_context(reports, regs, DAY, chosen)
    t["stages"] = [(st, label, 888) for st, label, _ in t["stages"]]
    html = build._env().get_template("infografic-direct.html").render(root="../../../", page_path="", **t)
    assert ("Niciun act urmărit" in html) == empty
    assert _render_fits(tmp_path, html)
