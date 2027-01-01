"""D-016: pachetul lunar al Comisiei și anul într-o imagine (build.ro_decisions, group_packages, package_keys,
package_context, year_context) și cazul cel mai rău al planșei pachetului, randat în Chromium (sărit fără el)."""

import re
import shutil
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from pipeline import build, content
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
    assert [m["state"] for m in y["months"]][10:] == ["done", "partial"]
    y25 = build.year_context(rows, reports, regulations, 2025, DAY)
    assert y25["final"] and y25["opened"] == 1 and all(m["state"] == "done" for m in y25["months"])
    # un act fără starea României nu oprește numărătoarea
    lonely = NS(directive=reports[0].directive, statuses=[NS(country="BG", cases=[])])
    assert build.year_context(rows, [*reports, lonely], regulations, 2026, DAY)["opened"] == 2


def test_year_plate_marks_the_current_and_the_future_months():
    """D-026: luna în curs are asterisc chiar cu zero decizii; lunile viitoare nu au cifră; anul încheiat, niciuna."""
    reports, regulations = _world()
    plate = build._env().get_template("infografic-an.html").render
    def at(day, year=2026):
        y = build.year_context(build.ro_decisions(reports, regulations, date(2025, 1, 1), day), reports, regulations, year, day)
        return y, plate(root="../", page_path="infografice/anul/2026/", **y)
    y, html = at(date(2026, 11, 5))
    assert y["period"] == "1 ianuarie – 5 noiembrie 2026" and y["months"][10] | {"k": 0, "state": "partial"} == y["months"][10]
    assert "nov*</span>" in html and "* Noiembrie este în curs. Valoarea este parțială." in html
    assert "parțială. Contur întrerupt = fără date.</p>" in html and html.count("yr-k") == 11
    assert "decembrie (lună viitoare, fără date)" in html
    y, html = at(date(2026, 1, 1))
    assert y["period"] == "1 ianuarie 2026" and "Contur întrerupt = fără date." in html
    y, html = at(DAY, 2025)
    assert y["period"] == "1 ianuarie – 31 decembrie 2025" and "*" not in html.split("<body", 1)[1] and "Contur întrerupt" not in html


@pytest.mark.parametrize("register, edition, nov, dec, plate, og", [
    # registrul oprit la 23 decembrie, ediția din ianuarie: luna s-a încheiat, datele nu o acoperă
    ("2026-12-23", "2027-01-01", "", "lună încheiată, valoare parțială", "* Decembrie s-a încheiat. Valoarea este parțială.</p>", "* Lună încheiată, date parțiale.</span>"),
    ("2026-11-28", "2027-01-05", "lună încheiată, valoare parțială", "lună încheiată, fără date", "* Noiembrie s-a încheiat. Valoarea este parțială. Contur întrerupt = fără date.</p>", "* Lună încheiată, date parțiale. Contur întrerupt = fără date.</span>"),
    ("2026-11-28", "2026-12-05", "lună încheiată, valoare parțială", "lună în curs, fără date", "* Noiembrie s-a încheiat.", "* Lună încheiată, date parțiale."),
    ("2026-11-28", "2026-11-28", "lună în curs, valoare parțială", "lună viitoare, fără date", "* Noiembrie este în curs. Valoarea este parțială. Contur", "* Lună în curs, date parțiale. Contur"),
    # ziua preluării nu e socotită acoperită, nici când e ultima din lună
    ("2026-12-31", "2026-12-31", "", "lună în curs, valoare parțială", "* Decembrie este în curs.", "* Lună în curs, date parțiale."),
    ("2026-12-31", "2027-01-01", "", "lună încheiată, valoare parțială", "* Decembrie s-a încheiat.", "* Lună încheiată, date parțiale."),
    ("2027-01-01", "2027-01-01", "", "", None, None),
])
def test_month_state_follows_the_register_and_the_edition(tmp_path, monkeypatch, register, edition, nov, dec, plate, og):
    """D-030: registrul spune ce luni au valori întregi, ediția spune dacă luna s-a încheiat; aceleași cuvinte pe planșă,
    în previzualizare, în fișă și în textele alternative."""
    monkeypatch.setattr(build, "SITE", tmp_path)
    reports, regulations = _world()
    env, register, edition = build._env(), date.fromisoformat(register), date.fromisoformat(edition)
    if register < edition:
        env.globals["late_register"] = register  # ca în build_site
    sheet = next(s for s in build.write_dated_infographics(env, reports, regulations, register, edition=edition) if s["slug"] == "anul/2026")
    months = sheet["y"]["months"]
    assert (months[10]["label"], months[11]["label"]) == (nov, dec) and not any(m["label"] for m in months[:10])
    read = lambda name: (tmp_path / "infografice/anul/2026" / name).read_text()
    board, preview, page = read("plansa.html"), read("og.html"), read("index.html")
    if plate is None:
        assert "*" not in board.split("<body", 1)[1] and "Contur întrerupt" not in board + preview and "rovizoriu" not in board + preview + page
        assert sum(m["k"] for m in months) == sheet["y"]["n_decisions"]
    else:
        assert plate in board and og in preview and "Bilanț provizoriu. Se reface la fiecare actualizare a datelor." in page
        assert "Datele din registrul Comisiei nu acoperă încă tot anul 2026." in page and "nu s-a încheiat" not in page
    for name, label, k in (("noiembrie", nov, months[10]["k"]), ("decembrie", dec, months[11]["k"])):
        said = name + ("" if "fără date" in label else f" {k}") + (f" ({label})" if label else "")
        assert all(said in text for text in (board, preview, sheet["og"]["alt"], sheet["png_alt"]))
        assert not label or f"<small data-volatil>{label}</small>" in page
    alts = [page.split('og:image:alt" content="')[1].split('"')[0], page.split('class="infog-png"')[1].split('alt="')[1].split('"')[0]]
    assert [a.count("Datele din registrul Comisiei sunt din") for a in alts] == [int(register < edition)] * 2
    total = sheet["y"]["n_decisions"]
    assert alts[1].startswith(f"Anul 2026 într-o imagine. {'' if plate is None else 'Bilanț provizoriu. '}Decizii ale Comisiei în cauzele "
                              f"privind directivele și regulamentele urmărite pe lună, {total} în total: ianuarie ")
    assert f"Decizii ale Comisiei pe lună, {total} în total: ianuarie " in alts[0]


def test_year_fingerprint_ignores_the_register_falling_behind(tmp_path, monkeypatch):
    """Aceleași cifre, alte zile: un registru care nu a răspuns o zi nu schimbă amprenta bilanțului."""
    from pipeline import amprenta
    monkeypatch.setattr(build, "SITE", tmp_path)
    reports, regulations = _world()
    seen = set()
    for register, edition in ((23, 23), (23, 24), (24, 24)):
        shutil.rmtree(tmp_path / "infografice", ignore_errors=True)
        env = build._env()
        if register < edition:
            env.globals["late_register"] = date(2026, 12, register)
        build.write_dated_infographics(env, reports, regulations, date(2026, 12, register), edition=date(2026, 12, edition))
        seen.add(amprenta.fingerprint((tmp_path / "infografice/anul/2026/index.html").read_text(), tmp_path, build.SITE_URL)[0])
    assert len(seen) == 1


def test_board_addresses_lead_to_their_sheets():
    """D-026: adresa din antet este a fișei, ruptă numai înaintea ultimului segment; licența stă pe rândul ei."""
    html = build._env().get_template("infografic-direct.html").render(
        root="../", page_path=_address("te-privesc"), **build.direct_context([], [], DAY, set()))
    assert f'href="{build.SITE_URL}/infografice/te-privesc-direct/"' in html
    assert '/infografice/<wbr><span class="ib-last">te-privesc-direct</span>' in html
    assert html.count('class="image-license"') == 1 and html.count("CC BY 4.0") == 1


def test_open_total_keeps_the_accent_whatever_its_place():
    """D-026: cărămiziul însoțește totalul cu proceduri deschise, după clasă, nu după locul cifrei."""
    css = (ROOT / "static" / "infografic.css").read_text()
    assert ".tm-band p.is-open" in css and ".du-panels .is-open .du-head b" in css
    for old in (".tm-band p:first-child", ".yr-figs div:first-child", ".iv-rows li:first-child"):
        assert old not in css


def test_year_counts_every_case_against_romania():
    """Cu înregistrarea statului, anul numără și cauzele fără act urmărit, o dată fiecare; nimic de după ziua datelor."""
    reports, regulations = _world()
    tracked = {c.number: c for r in reports for s in r.statuses if s.country == "RO" for c in s.cases}
    alone = _case("INFR(2026)2286", [_dec("2026-11-19", Stage.formal_notice, *FN), _dec("2027-01-05", Stage.case_closed, *CLOSE)], CaseKind.other_law)
    old = _case("INFR(2019)0001", [_dec("2019-01-25", Stage.formal_notice, *FN), _dec("2026-05-07", Stage.case_closed, *CLOSE)], CaseKind.other_law)
    empty = _case("INFR(2026)0000", [])
    late = _case("INFR(2026)9000", [_dec("2026-12-30", Stage.formal_notice, *FN)])
    for c in (*tracked.values(), alone, old, empty, late):
        c.title = "x"
    state = NS(sources=[], cases=[NS(title_ro=None, case=c, pages=[]) for c in (*tracked.values(), alone, old, empty, late)])
    rows = build.ro_decisions(reports, regulations, date(2025, 1, 1), DAY, state)
    y = build.year_context(rows, reports, regulations, 2026, DAY, state)
    assert (y["opened"], y["closed"], y["deadlines"], y["all_cases"]) == (3, 2, 2, True)
    assert f"Decizii ale Comisiei pentru România pe lună, {y['n_decisions']} în total: ianuarie" in build.year_sheet(y, build._register_sources(DAY))["png_alt"]
    assert dict(y["kinds"])["Aplicarea greșită a regulamentelor, tratatelor și deciziilor"] == 1
    assert set(build.YEAR_KIND_RO) == set(CaseKind) and sum(k for _, k in y["kinds"]) == 3 and y["months"][4]["k"] == 1 and y["months"][10]["k"] == 3
    sheet = build.year_sheet(y, [{"label": "Registrul", "url": "https://x/r", "retrieved": DAY}])
    assert "a inițiat 3 proceduri împotriva României și a clasat 2. Dintre directivele urmărite de Stadiu la zi, 2 au termenul" in sheet["claim"]
    assert sheet["plate"]["line"] == "proceduri inițiate și clasate în 2026" and "împotriva României" in sheet["about"]
    # Fără înregistrarea statului: numai actele urmărite, și fiecare text o spune.
    y = build.year_context(build.ro_decisions(reports, regulations, date(2025, 1, 1), DAY), reports, regulations, 2026, DAY)
    sheet = build.year_sheet(y, [{"label": "Registrul", "url": "https://x/r", "retrieved": DAY}])
    assert y["all_cases"] is False and "legate de actele urmărite de Stadiu la zi" in sheet["claim"]
    assert "privind actele urmărite" in sheet["og"]["alt"]
    assert "Toate cauzele" not in str(sheet) and "2 directive urmărite cu termenul" in sheet["og"]["alt"]
    assert "legate de actele urmărite" in sheet["about"]


@pytest.mark.parametrize("all_cases, last", [(True, 999), (False, 999), (True, 0)])
def test_year_plate_fits(tmp_path, all_cases, last):
    # Septembrie este cel mai lung nume din notă, încheiat și parțial: registrul e în urma ediției, deci antetul are două date.
    months = [{"abbr": a, "name": build.MONTHS_RO[i], "k": last if i == 8 else 999, "pct": last and 100 if i == 8 else 100, "m": i + 1,
               **build.month_state(2026, i + 1, date(2026, 9, 30), date(2026, 10, 1))}
              for i, a in enumerate(build.MONTHS_ABBR_RO)]
    y = {"year": 2026, "final": False, "until": date(2026, 9, 30), "opened": 999, "closed": 999, "deadlines": 999, "months": months,
         "retrieved": date(2026, 10, 1), "all_cases": all_cases, "w": 1080, "h": 1080, "n_decisions": 8 * 999 + last, "period": "1 ianuarie – 30 septembrie 2026"}
    env = build._env()
    env.globals["late_register"] = date(2026, 9, 30)
    html = env.get_template("infografic-an.html").render(root="../../../", page_path="infografice/anul/2026/", **y)
    assert "* Septembrie s-a încheiat." in html and "Bilanț provizoriu la 30 septembrie 2026" in html and "Datele din registrul Comisiei sunt din 30" in html
    assert ("Toate cauzele din registrul Comisiei" in html) == all_cases
    assert _render_fits(tmp_path, html, exact=True)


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
    for kind in ("pachet", "anul"):  # arhivele țin de Infografice, dar nu sunt pagina Infografice
        assert '<a href="../../infografice/" aria-current="true">Infografice</a>' in (tmp_path / f"site/infografice/{kind}/index.html").read_text()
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
    assert "Bilanț provizoriu" in year and "lună în curs, valoare parțială" in year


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
                    "short": build._short_label(label, group), "group": group, "extra": True, "acts": [act, act, act] if i % 2 else [],
                    "title": "Failure by Romania to fulfill obligations in relation to the exclusive Union competence " * 3,
                    # o parte din rândurile fără act urmărit au titlul românesc
                    "title_ro": NS(text="Respectarea competenței exclusive a Uniunii în raport cu tratatul " * 3) if i % 4 == 2 else None})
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
    # (1, 1): o ediție numai cu o amânare; fără „altă decizie”: pragurile goale. Jumătate dintre rânduri, din cauze fără act urmărit.
    ed = build.package_context(rows, DAY, all_cases=True)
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
        p.evaluate("document.documentElement.dataset.export = 'png'")
        assert p.evaluate(images.ROWS_JS)
        assert not p.evaluate(images.OVERFLOW_JS)
        spill = p.evaluate("""() => [...document.querySelectorAll('.pk-rows li > *')].some(col => {
          const r = col.getBoundingClientRect();
          return [...col.querySelectorAll('*')].some(e => e.getBoundingClientRect().right > r.right + 1);
        })""")
        # „Niciun act asociat … · netradus” nu se taie cu puncte de suspensie, nici cu ziua înainte.
        cut = p.evaluate("""() => [...document.querySelectorAll('.pk-id')].some(
          e => e.textContent.includes('netradus') && e.scrollWidth > e.clientWidth)""")
        browser.close()
    assert not spill and not cut


@pytest.mark.parametrize("titled", [(), (0,), (0, 1, 2, 3, 4, 5)])
def test_package_foot_fits_with_six_full_rows(tmp_path, titled):
    """Șase rânduri pline și patru casete: randarea urcă la 1620 px în loc să scoată un rând: nota despre titluri (toate din registru,
    amestecate, toate în română) nu scoate planșa din format. O planșă care depășește ar opri construirea."""
    from pipeline import images
    rows = [{**r, "date": date(2026, 11, 19), "acts": [], "group": Stage.formal_notice, "short": "Punere în întârziere suplimentară",
             "title_ro": NS(text="Respectarea competenței exclusive a Uniunii în raport cu tratatul " * 3) if i in titled else None}
            for i, r in enumerate(_worst(6))]
    ed = build.package_context(rows, DAY, all_cases=True)
    html = build._env().get_template("infografic-pachet.html").render(root="../../../", page_path="infografice/pachet/x/", **ed)
    shutil.copytree(ROOT / "static", tmp_path / "static")
    page = tmp_path / "infografice/pachet/x/plansa.html"
    page.parent.mkdir(parents=True)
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
        p.evaluate("document.documentElement.dataset.export = 'png'")
        got = p.evaluate(images.ROWS_JS)
        assert not p.evaluate(images.OVERFLOW_JS) and got["height"] == 1620
        assert p.locator("[data-rank]").count() == 6 and not p.locator("[data-more]").count()
        foot = p.locator(".ib-foot").inner_text()
        assert ("traduse de noi" in foot, "netradus" in foot) == (bool(titled), len(titled) < 6)
        browser.close()


def test_a_day_bringing_a_new_press_release_starts_a_new_package():
    """Astra r5: comunicatele A, A+B, B în zile la rând sunt două ediții: A | A+B, B."""
    m = "https://ec.europa.eu/commission/presscorner/detail/RO/"
    rows = [{**_row("2026-05-05", "A"), "memo": m + "inf_26_1"},
            {**_row("2026-05-06", "B"), "memo": m + "inf_26_1"}, {**_row("2026-05-06", "C"), "memo": m + "inf_26_2"},
            {**_row("2026-05-07", "D"), "memo": m + "inf_26_2"}]
    assert [[r["case"] for r in p] for p in build.group_packages(rows)] == [["A"], ["B", "C", "D"]]


def _address(board: str) -> str:
    """Adresa adevărată din antet: cea lungă ocupă două rânduri, deci intră în bugetul de înălțime al planșei."""
    return f"infografice/{build.BOARD_SLUGS[board]}/"


def _render_fits(tmp_path, html: str, real: bool = False, rows: int | None = None, height: int | None = None,
                 exact: bool = False) -> bool:
    """True când planșa scrisă în tmp_path/infografice/x/y/og.html nu depășește în Chromium (sare fără Chromium).
    `real`: cifre de mărimea celor de azi, deci planșa are și o rezervă și nu se micșorează. `rows`, `height`: câte rânduri
    trebuie să rămână și pe ce înălțime. Un rând se scoate numai pe planșa cea mai înaltă. `exact`: nici cu cifre mari nu se micșorează."""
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
        total = p.locator("[data-rank]").count()
        got = p.evaluate(images.ROWS_JS)  # numai planșele cu data-heights; images.render scrie și în HTML ce a rămas
        kept = p.locator("[data-rank]").count()
        assert kept == total or got["height"] == 1620
        assert not p.locator("section[data-group]:not(:has([data-rank]))").count()
        assert (rows is None or kept == rows) and (height is None or got["height"] == height)
        if real:  # 12 px mai puțin: loc pentru un text așezat puțin altfel pe Linux
            p.evaluate("() => { const b = document.querySelector('.board'); b.dataset.h = b.style.height; b.style.height = `${parseInt(b.style.height) - 12}px`; }")
            assert not p.evaluate(images.OVERFLOW_JS)
            p.evaluate("() => { const b = document.querySelector('.board'); b.style.height = b.dataset.h; }")
        shrink = p.evaluate(images.SHRINK_JS)  # ultima plasă; images.render scrie micșorarea și în HTML
        assert shrink is None or not (real or exact)
        bad = p.evaluate(images.OVERFLOW_JS)  # pagina HTML, apoi starea din care se face PNG-ul
        p.evaluate("document.documentElement.dataset.export = 'png'")
        bad = p.evaluate(images.OVERFLOW_JS) or bad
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
    ed["all_cases"] = True
    ctx = build.og_package(ed)
    assert [b[1] for b in ctx["og_boxes"]] == list(build.OG_BOX_LABEL.values()) and ctx["n_fines"] == (k if extras else 0)
    html = build._env().get_template("infografic-og.html").render(root="../../../", page_path="infografice/pachet/2026-09-28/", **ctx)
    assert ("Procedura de sancționare" in html) == extras
    assert _render_fits(tmp_path, html)


@pytest.mark.parametrize("final, v, last", [(False, 1, 1), (False, 999, 0), (True, 999, 999)])
def test_year_preview_fits(tmp_path, final, v, last):
    # Septembrie încheiată și parțială, cu două date în antet (registrul în urma ediției); un an încheiat are toate lunile și perioada întreagă.
    months = [{"abbr": a, "name": build.MONTHS_RO[i], "k": last if i == 8 else v, "pct": last and 100 if i == 8 else 100, **build.month_state(2026, i + 1, *([date(2027, 1, 1)] * 2 if final else [date(2026, 9, 30), date(2026, 10, 1)]))}
              for i, a in enumerate(build.MONTHS_ABBR_RO)]
    until = date(2027, 1, 1) if final else date(2026, 9, 30)
    period = f"1 ianuarie – {'31 decembrie' if final else '30 septembrie'} 2026"
    y = {"year": 2026, "final": final, "until": until, "opened": v, "closed": v, "deadlines": v, "months": months, "retrieved": until if final else date(2026, 10, 1), "all_cases": True, "n_decisions": 12 * v if final else 8 * v + last, "period": period}
    env = build._env()
    env.globals["late_register"] = None if final else date(2026, 9, 30)
    html = env.get_template("infografic-og.html").render(root="../../../", page_path="infografice/anul/2026/", **build.og_year(y))
    assert ("Bilanț provizoriu" in html) != final and period in html
    assert ("Datele din registrul Comisiei sunt din 30" in html) != final
    assert _render_fits(tmp_path, html, exact=True)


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


def test_package_has_every_decision_against_romania(tmp_path, monkeypatch):
    """Pachetul cuprinde toate cauzele României din registru, și cele fără act urmărit (INFR(2026)2286, 2026-12-16), cu
    titlul din registru; anul, la fel."""
    monkeypatch.setattr(build, "SITE", tmp_path)
    reports, regulations = _world()
    link = NS(path="directiva/32024L0790/", number="2024/790", official="(UE) 2024/790", name="Piețele", english=False)  # ca în run.state_record
    # Cauza 0131 privește direct 2023/2225 și, printr-un act delegat, 2024/790 (cazul mixt): ambele pagini, o dată fiecare.
    mixed = [NS(path="directiva/32023L2225/"), link]
    tracked = [NS(title_ro=None, case=c, pages=mixed if c.number == "INFR(2026)0131" else [])
               for r in reports for s in r.statuses if s.country == "RO" for c in s.cases]
    for x in tracked:
        x.case.title = "Tracked"
    alone = _case("INFR(2026)2286", [_dec("2026-11-19", Stage.formal_notice, *FN), _dec("2026-08-05", Stage.formal_notice, *FN),
                                     _dec("2027-01-05", Stage.case_closed, *CLOSE)], CaseKind.other_law)
    alone.title = "Breach of general principles of EU law by Romania"
    delegated = _case("INFR(2026)3000", [_dec("2026-11-19", Stage.reasoned_opinion, "Reasoned opinion Art. 258 TFEU", "Aviz motivat")])
    delegated.title = "Delegated"
    delegated.decisions.append(_dec("2026-09-02", Stage.formal_notice, *FN))
    state = NS(sources=[{"label": "registrul, România", "url": "https://x/ro", "retrieved": DAY}], retrieved=DAY,
               cases=[*tracked, NS(title_ro=None, case=alone, pages=[]), NS(title_ro=None, case=delegated, pages=[link])])
    rows = build.ro_decisions(reports, regulations, date(2025, 1, 1), DAY, state)
    by = {(r["case"], r["date"].isoformat()): r for r in rows}
    assert len(rows) == 6 + 4  # cele urmărite, o singură dată, plus patru; cea din 2027 e după ziua datelor
    assert by["INFR(2026)2286", "2026-11-19"]["acts"] == [] and by["INFR(2026)2286", "2026-11-19"]["title"].startswith("Breach")
    assert [a["short"] for a in by["INFR(2026)2252", "2026-11-19"]["acts"]] == ["Reg. (CE) nr. 725/2004", "Dir. (UE) 2005/65"]
    assert [a["short"] for a in by["INFR(2026)3000", "2026-11-19"]["acts"]] == ["Dir. (UE) 2024/790"]  # act delegat, pe pagina directivei
    assert [a["celex"] for a in by["INFR(2026)0131", "2026-01-29"]["acts"]] == ["32023L2225", "32024L0790"]
    assert by["INFR(2026)3000", "2026-11-19"]["acts"][0]["official"] == "Directiva (UE) 2024/790"

    gallery = build.write_dated_infographics(build._env(), reports, regulations, DAY, None, state)
    pk = next(s for s in gallery if s["slug"].startswith("pachet/"))
    assert pk["claim"] == ("La 19 noiembrie 2026, Comisia Europeană a luat 4 decizii privind România în procedurile de constatare "
                           "a neîndeplinirii obligațiilor: 3 puneri în întârziere și 1 aviz motivat.")
    assert "https://x/ro" in pk["to_copy"] and "privind România" in pk["about"]
    board, sheet = ((tmp_path / "infografice/pachet/2026-11-19" / f).read_text() for f in ("plansa.html", "index.html"))
    assert "Breach of general principles of EU law by Romania" in board and "INFR(2026)2286 · Niciun act asociat în seria Stadiu la zi · netradus" in board
    assert '<span class="muted">(titlul din registru, netradus)</span> · Niciun act asociat în seria Stadiu la zi' in sheet
    assert '<span data-titles="raw">Titlurile marcate „netradus”' in board and '<span data-titles="ro" hidden>' in board
    # Cu titlul românesc verificat: pe planșă fără „netradus”, în fișă cu felul titlului și cu originalul.
    own = next(x for x in state.cases if x.case is alone)
    for basis, said in (("comunicat", 'titlu după <a target="_blank" rel="noopener" href="https://x/ro/inf">comunicatul Comisiei</a>'), ("traducere", "traducerea noastră")):
        own.title_ro = NS(text="Respectarea principiilor generale", basis=basis, sources=[NS(url="https://x/ro/inf")])
        shutil.rmtree(tmp_path / "infografice")
        build.write_dated_infographics(build._env(), reports, regulations, DAY, None, state)
        board2, sheet2 = ((tmp_path / "infografice/pachet/2026-11-19" / f).read_text() for f in ("plansa.html", "index.html"))
        assert '<span class="pk-name fit-name" data-max="3">Respectarea principiilor generale</span>' in board2
        assert "INFR(2026)2286 · Niciun act asociat în seria Stadiu la zi</span>" in board2 and "· netradus" not in board2
        assert '<span data-titles="ro">' in board2 and '<span data-titles="raw" hidden>' in board2
        assert (f'Respectarea principiilor generale <span class="muted">({said}; în registru: <span lang="">Breach of general '
                'principles of EU law by Romania</span>)</span> · Niciun act asociat în seria Stadiu la zi') in sheet2
    # Comunicatul din care vine titlul nu apare a doua oară în rând; unul diferit se numește „Comunicatul deciziei”.
    press = "https://ec.europa.eu/commission/presscorner/detail/{}"
    own.title_ro = NS(text="Respectarea principiilor generale", basis="comunicat", sources=[NS(url=press.format("ro/inf_26_2491"))])
    for memo, kind in (("RO/inf_26_2491", "same"), ("RO/inf_26_9999", "other")):
        alone.decisions[0].memo_url = press.format(memo)
        row = next(r for r in build.ro_decisions(reports, regulations, date(2026, 11, 1), DAY, state) if r["case"] == alone.number)
        assert row["title_memo"] == kind
        shutil.rmtree(tmp_path / "infografice")
        build.write_dated_infographics(build._env(), reports, regulations, DAY, None, state)
        sheet3 = (tmp_path / "infografice/pachet/2026-11-19/index.html").read_text()
        line = next(x for x in sheet3.split("<dt>") if "INFR(2026)2286" in x and "Niciun act asociat" in x)
        assert line.lower().count("inf_26_2491") == 1 and ("Comunicatul deciziei</a>" in sheet3) == (kind == "other")
    alone.decisions[0].memo_url = None
    own.title_ro = None
    # O zi numai cu decizii fără act urmărit sau numai privind un act delegat este o ediție, iar anul o numără.
    for day in ("2026-08-05", "2026-09-02"):
        assert (tmp_path / "infografice/pachet" / day / "index.html").is_file()
    archive = tmp_path / "infografice/pachet/index.html"
    assert archive.read_text().count("toate deciziile privind România din registrul Comisiei") >= 2
    # /presa/ arată aceleași decizii ca fișa ediției.
    pk_presa, ed = build.latest_package_context(state, [pk["ed"]]), pk["ed"]
    assert pk_presa["sheet"]["n"] == pk_presa["n"] == ed["n"]
    assert {(r["case"], r["date"], r["group"]) for r in pk_presa["rows"]} == {(r["case"], r["date"], r["group"]) for r in ed["rows"]}
    year = next(s for s in gallery if s["slug"] == "anul/2026")
    assert year["y"]["opened"] == 4 and year["y"]["packages"] == 6 == sum(d.year == 2026 for d in [date.fromisoformat(p.name) for p in (tmp_path / "infografice/pachet").iterdir() if p.is_dir()])

    # Fără înregistrarea statului: numai actele urmărite, și textul o spune.
    monkeypatch.setattr(build, "SITE", tmp_path / "fara")
    plain = next(s for s in build.write_dated_infographics(build._env(), reports, regulations, DAY) if s["slug"].startswith("pachet/"))
    assert "2 decizii privind România în cauze legate de directivele și regulamentele urmărite" in plain["claim"]
    html = (tmp_path / "fara/infografice/pachet/index.html").read_text()
    assert "toate deciziile" not in html and "pe directivele și regulamentele urmărite" in html


def test_year_preview_alt_tells_a_month_without_decisions_from_a_future_month(tmp_path, monkeypatch):
    """Textul alternativ al anului: o lună trecută fără decizii are 0, o lună încă nevenită are „fără date”."""
    monkeypatch.setattr(build, "SITE", tmp_path)
    reports, regulations = _world()
    build.write_dated_infographics(build._env(), reports, regulations, date(2026, 11, 25))
    html = (tmp_path / "infografice" / "anul" / "2026" / "index.html").read_text()
    alt = html.split('og:image:alt" content="')[1].split('"')[0]
    assert "Decizii ale Comisiei pe lună, 5 în total: ianuarie 1; februarie 0;" in alt and alt.endswith("noiembrie 2 (lună în curs, valoare parțială); decembrie (lună viitoare, fără date).")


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
    assert [m["label"] for m in t["months"]] == ["Decembrie 2026", "Iunie 2027"]
    assert t["rows"][0]["n_ro"] == 1 and t["rows"][0]["n_states"] == 4 and t["rows"][0]["states"] == 27
    # Astra r1: un act înregistrat pentru două termene (Ordonanța 1/2026 la DAC9) se numără o dată
    dup = build.terms_context([_term_report("H", date(2027, 1, 1), "Dublură", 2, dup=True)], DAY)
    assert dup["rows"][0]["n_ro"] == 2
    many = [_term_report(f"X{i:02}", date(2026, 12, 6) + timedelta(days=13 * i), "Un nume destul de lung ca să treacă sigur pe al doilea rând") for i in range(14)]
    t = build.terms_context(many, DAY)
    shown = sum(len(m["rows"]) for m in t["months"])
    assert shown == build.TERMS_ROWS and shown + t["more"] == 14
    assert build.terms_context([], DAY)["months"] == []


@pytest.mark.parametrize("short", [False, True])
@pytest.mark.parametrize("n, spread, recent, day", [
    (0, 1, 0, date(2026, 12, 30)), (4, 4, 30, date(2026, 12, 30)), (5, 1, 0, date(2026, 12, 30)),
    (7, 7, 0, date(2026, 12, 30)), (8, 7, 8, date(2026, 12, 30)), (9, 7, 1, date(2026, 12, 30)),
    (12, 7, 0, date(2026, 12, 30)), (12, 7, 30, date(2026, 12, 30)), (14, 7, 15, date(2026, 12, 30)),
    (20, 1, 30, date(2026, 12, 30)), (20, 7, 30, date(2026, 12, 30)),
    # Astra (PR 2): în ianuarie zilele recente trec peste capătul anului și fiecare are anul alături
    (4, 4, 30, date(2027, 1, 15)), (8, 7, 30, date(2027, 1, 15)), (20, 7, 30, date(2027, 1, 15))])
def test_terms_worst_case_fits(tmp_path, monkeypatch, n, spread, recent, day, short):
    """Fable r1: nume pe două rânduri, câte o lună nouă la fiecare rând (șapte luni în fereastră), sute de acte și
    până la 30 de zile recente, peste capătul anului: formatul și rândurile ies din buget, planșa nu depășește."""
    monkeypatch.setattr(build, "official_number", lambda d: "Directiva (UE) 2026/1")
    long = "Modificarea Directivei 2009/138/CE în ceea ce privește proporționalitatea, calitatea supravegherii " * 2
    if short:
        long = "Creditele de consum"
    months = [day, *(build._months_later(day.replace(day=1), m) for m in range(1, 7))]
    reports = [_term_report(f"X{i:02}", months[i % spread], long, 288 if i % 2 else 0) for i in range(n)]
    reports += [_term_report(f"R{i:02}", day - timedelta(days=30 - i), long) for i in range(recent)]
    t = build.terms_context(reports, day)
    assert sum(len(m["rows"]) for m in t["months"]) + t["more"] == n
    html = build._env().get_template("infografic-termene.html").render(root="../../../", page_path=_address("termene"), recent_n=30, **t)
    assert _render_fits(tmp_path, html, rows=n if short and n <= 12 and recent <= 8 else None)


def _direct_reg(celex: str, name: str, stage=Stage.due_no_action, scanned=True, fetched=False):
    ro = NS(country="RO", stage=stage)
    return NS(regulation=NS(celex=celex, short_name_ro=name), statuses=[ro], scanned=DAY if scanned else None,
              cases_fetched=fetched, register_day=DAY)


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


def test_direct_tells_when_the_register_was_asked():
    """Regulamentele fără procedură deschisă au ziua verificării săptămânale, când nu este ziua ediției."""
    reg = _direct_reg("32020R0001", "R")
    later = DAY + timedelta(days=3)
    t = build.direct_context([], [reg], later, {"32020R0001"})
    assert t["reg_asked"] == "verificare din 6 decembrie 2026"
    assert "1 fără procedură deschisă (verificare din 6 decembrie 2026)." in build._env().get_template(
        "infografic-direct.html").render(root="../", page_path="", **t)
    sheet = build.direct_sheet(t, [{"label": "Registrul", "url": "https://x/r", "retrieved": later}])
    assert "Niciun act nu avea vreo procedură deschisă" in sheet["claim"]
    assert t["reg_asked"] in sheet["claim"]
    assert build.direct_context([], [reg], DAY, {"32020R0001"})["reg_asked"] == ""
    # Cele cu procedurile preluate au ziua ediției, nu ziua verificării săptămânale: fiecare zi cu numărul ei.
    fetched, opened = _direct_reg("32020R0002", "P", fetched=True), _direct_reg("32020R0003", "D", Stage.formal_notice, fetched=True)
    fetched.register_day = opened.register_day = later
    both = build.direct_context([], [reg, fetched, opened], later, {"32020R0001", "32020R0002", "32020R0003"})
    assert both["reg_asked"] == "verificate: 1 la 6 dec., 1 la 9 dec. 2026" and both["reg_none"] == 2
    days = Counter({date(2026, 12, 28): 1, date(2027, 1, 2): 1, date(2027, 1, 4): 1})
    assert build.direct_asked_ro(days, date(2027, 1, 4)) == "verificate între 28 dec 2026 și 4 ian 2027"


def test_new_year_has_no_edition_before_its_first_decision(tmp_path, monkeypatch):
    """La 31 decembrie anul e provizoriu; la 1 ianuarie, fără decizii, rămâne ultimul an, acum încheiat."""
    reports, regulations = _world()
    for day, final in ((date(2026, 12, 31), False), (date(2027, 1, 1), True)):
        monkeypatch.setattr(build, "SITE", tmp_path / day.isoformat())
        year = build.write_dated_infographics(build._env(), reports, regulations, day)[-1]
        assert year["slug"] == "anul/2026" and year["y"]["final"] is final
        assert not (build.SITE / "infografice/anul/2027").exists()


def test_direct_total_counts_directives_and_regulations():
    """D-026: totalul cu procedură deschisă adună directivele și regulamentele; cele neverificate se spun separat."""
    reports = [_direct_dir("32020L0001", "A", Stage.formal_notice, date(2022, 1, 1)),
               _direct_dir("32021L0001", "B", Stage.case_closed, date(2023, 1, 1))]
    regs = [_direct_reg("32024R0886", "Plățile instant", Stage.formal_notice), _direct_reg("32021R0001", "Neverificat", scanned=False)]
    render = build._env().get_template("infografic-direct.html").render
    t = build.direct_context(reports, regs, DAY, {"32020L0001", "32021L0001", "32024R0886", "32021R0001"})
    assert (t["dir_open"], t["reg_open"], t["open_total"]) == (1, 1, 2)
    html = render(root="../", page_path="", **t)
    assert '<p class="is-open"><b>2</b>acte cu cel puțin o procedură deschisă identificată în registru pentru România' in html
    assert "1 directivă și 1 regulament" in html
    assert "Pentru un regulament, situația nu a fost verificată în registru." in html
    t = build.direct_context(reports, regs[:1], DAY, {"32020L0001", "32021L0001", "32024R0886"})
    html = render(root="../", page_path="", **t)
    assert "cel puțin o procedură deschisă împotriva României" in html and "nu a fost verificată" not in html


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
    if not empty:
        t |= {"n": 1776, "n_dir": 888, "n_reg": 888, "open_total": 1600, "dir_open": 800, "reg_open": 800, "reg_none": 800,
              "reg_unchecked": 88, "unchecked_ro": build.direct_unchecked_ro(88),
              "reg_asked": "verificate între 28 sept 2026 și 30 nov 2026"}
    html = build._env().get_template("infografic-direct.html").render(root="../../../", page_path=_address("te-privesc"), **t)
    assert ("Niciun act urmărit" in html) == empty
    assert empty or ("1\u00a0776 de acte" in html and "1\u00a0600" in html and "1600" not in html)
    assert _render_fits(tmp_path, html)


# --- D-017 (3): România pe domenii ------------------------------------------------------------------------------
def _area_dir(celex: str, areas: list[str], stage: Stage):
    return NS(directive=NS(celex=celex, short_name_ro=celex, areas=areas), statuses=[NS(country="RO", stage=stage)])


def test_areas_counts_each_area_and_no_area_last():
    """O directivă cu două domenii se numără în amândouă; cea fără domeniu are rândul ei, ultimul; ordine alfabetică."""
    reports = [_area_dir("32020L0001", ["15", "05"], Stage.formal_notice),
               _area_dir("32020L0002", ["15"], Stage.not_due),
               _area_dir("32020L0003", ["15", "15"], Stage.case_closed),
               _area_dir("32020L0004", [], Stage.referred)]
    t = build.areas_context(reports, {"15": "Mediu, consumatori și protecția sănătății"}, DAY)
    assert [r["short"] for r in t["rows"]] == ["Mediu, consumatori, sănătate", "Muncă și politică socială", build.NO_AREA]
    env = t["rows"][0]
    assert (env["total"], env["open"], env["official"]) == (3, 1, "Mediu, consumatori și protecția sănătății")
    assert dict(env["parts"])[Stage.not_due] == 1 and dict(env["parts"])[Stage.case_closed] == 1
    assert (t["n"], t["n_open"], t["n_links"], t["n_none"]) == (4, 2, 4, 1)  # rândul fără domeniu nu e o încadrare
    assert round(sum(p for _, _, p in env["segs"])) == 100  # bara cea mai lungă are toată lățimea
    assert build.areas_context([], {}, DAY)["rows"] == []
    sheet = build.areas_sheet(build.areas_context([_area_dir("32020L0009", [], Stage.not_due)] * 3 + reports[:1], {}, DAY),
                              [{"url": "https://eur-lex.europa.eu/", "label": "EUR-Lex", "retrieved": DAY}])
    assert "în 2 domenii" in sheet["claim"] and build.NO_AREA not in sheet["claim"]
    assert "urmărea 4 directive: una se încadra în 2 domenii EUR-Lex, iar 3 nu aveau domeniu înregistrat" in sheet["claim"]
    assert "la una dintre toate directivele urmărite, Comisia avea cel puțin o procedură" in sheet["claim"]


def _areas_claim(reports) -> str:
    src = [{"url": "https://eur-lex.europa.eu/", "label": "EUR-Lex", "retrieved": DAY}]
    return build.areas_sheet(build.areas_context(reports, {}, DAY), src)["claim"]


def test_areas_claim_edge_cases():
    """Fără directive, toate fără domeniu, una singură, una fără domeniu: fără „0 se încadrau” și fără plural pentru una."""
    none = _area_dir("32020L0009", [], Stage.not_due)
    env = _area_dir("32020L0001", ["15"], Stage.formal_notice)
    assert _areas_claim([]).endswith("nu urmărea nicio directivă.")
    claim = _areas_claim([none] * 3)
    assert "urmărea 3 directive, niciuna cu domeniu EUR-Lex înregistrat; la niciuna dintre toate directivele urmărite, Comisia nu avea nicio procedură" in claim
    assert "0 se încadrau" not in claim and "0 domenii" not in claim
    claim = _areas_claim([none])
    assert "urmărea 1 directivă, fără domeniu EUR-Lex înregistrat; Comisia nu avea nicio procedură" in claim
    assert "pentru această directivă" in claim and "dintre" not in claim
    claim = _areas_claim([env])
    assert "1 directivă urmărită de" in claim and "se încadra în 1 domeniu" in claim and "Comisia avea cel puțin o procedură" in claim
    claim = _areas_claim([env, env, none])
    assert "urmărea 3 directive: 2 se încadrau în 1 domeniu EUR-Lex, iar una nu avea domeniu înregistrat" in claim
    full = _areas_claim([env] * 3)
    assert "3 directive urmărite de" in full and "nu avea" not in full and "la 3 dintre aceste directive" in full
    assert "Cele mai multe" not in _areas_claim([env])  # o singură directivă: fără „cele mai multe”
    labour = _area_dir("32020L0002", ["05"], Stage.not_due)
    tie = build.areas_sheet(build.areas_context([labour, env, env, labour], {"05": "Ocuparea forței de muncă", "15": "Mediu"}, DAY),
                            [{"url": "https://eur-lex.europa.eu/", "label": "EUR-Lex", "retrieved": DAY}])["claim"]
    assert tie.endswith("Cele mai multe directive urmărite, câte 2, sunt în domeniile „Mediu” și „Ocuparea forței de muncă”.")
    assert "Cele mai multe" not in _areas_claim([env, none, none])  # una cu domeniu, două fără
    assert "Cele mai multe" not in _areas_claim([_area_dir("32020L0003", ["05", "15"], Stage.not_due), none])
    one = build.areas_sheet(build.areas_context([env, env, labour], {"05": "Ocuparea forței de muncă", "15": "Mediu"}, DAY),
                            [{"url": "https://eur-lex.europa.eu/", "label": "EUR-Lex", "retrieved": DAY}])["claim"]
    assert one.endswith("Cele mai multe directive urmărite sunt în domeniul „Mediu”: 2.")


@pytest.mark.parametrize(("areas", "shown"), [([], True), (["15"], False)])
def test_areas_sheet_names_directives_without_area(areas, shown):
    reports = [_area_dir("32020L0001", ["15"], Stage.not_due), _area_dir("32020L0002", areas, Stage.not_due)]
    src = [{"url": "https://eur-lex.europa.eu/", "label": "EUR-Lex", "retrieved": DAY}]
    s = build.areas_sheet(build.areas_context(reports, {}, DAY), src)
    html = build._env().get_template("infografic-fisa.html").render(root="../../", s=s, retrieved=DAY)
    assert ("1 directivă fără domeniu" in html) is shown
    assert "O directivă poate apărea în mai multe domenii" in html


@pytest.mark.parametrize("n", [0, 17, 19, 20, 21])
def test_areas_worst_case_fits(tmp_path, n):
    codes = [f"{i:02d}" for i in range(1, 21)][:min(n, 20)]
    reports = [_area_dir(f"3202{i:02d}L{j:04d}", [c], st) for i, c in enumerate(codes)
               for j, st in enumerate(build.DIRECT_STAGES)]
    if n > 20:
        reports.append(_area_dir("32029L0001", [], Stage.not_due))
    t = build.areas_context(reports, {}, DAY)
    for i, r in enumerate(t["rows"]):
        r["short"] = "Politica externă și de securitate, varianta lungă" if i < 6 else "Chestiuni generale și instituționale"
        r["total"] = 888
    t["n"], t["n_open"] = 8888, 888
    html = build._env().get_template("infografic-domenii.html").render(root="../../../", page_path=_address("domenii"), **t)
    assert len(t["rows"]) == n
    assert "8888 de directive distincte" in re.sub(r"<[^>]+>", " ", html).replace("  ", " ")
    assert ("Nicio directivă urmărită" in html) == (n == 0)
    assert _render_fits(tmp_path, html)


# --- D-017 (4): intervalele dintre etapele procedurii -----------------------------------------------------------
def _iv_dec(d: date, stage: Stage, label: str = "", ruling: tuple | None = None, withdraws: bool = False):
    return NS(date=d, stage=stage, label_ro=label or stage.value, type_en="", withdraws_referral=withdraws, memo_url=None,
              court_ruling=NS(kind=ruling[0], date=ruling[1]) if ruling else None)


def _iv_rep(number: str, decisions: list, celex: str = "32020L0001"):
    case = NS(number=number, active=True, decisions=decisions)
    return NS(directive=NS(celex=celex), statuses=[NS(country="RO", cases=[case]), NS(country="BG", cases=[])])


def test_intervals_first_dates_supplementary_and_court_end():
    """Primul aviz suplimentar nu deschide intervalul; capătul al treilea e hotărârea sau clasarea, cea mai timpurie;
    o procedură apare o singură dată, oricâte copii are; sub prag, fără mediană, cu intervalul observat."""
    a = [_iv_dec(date(2020, 1, 1), Stage.formal_notice), _iv_dec(date(2020, 3, 1), Stage.formal_notice, "Punere în întârziere suplimentară"),
         _iv_dec(date(2020, 6, 1), Stage.reasoned_opinion, "Aviz motivat suplimentar"),
         _iv_dec(date(2020, 10, 1), Stage.reasoned_opinion), _iv_dec(date(2021, 1, 1), Stage.referred, ruling=("judgment", date(2022, 1, 1))),
         _iv_dec(date(2023, 1, 1), Stage.case_closed)]
    b = [_iv_dec(date(2021, 1, 1), Stage.formal_notice), _iv_dec(date(2021, 2, 1), Stage.case_closed)]
    reports = [_iv_rep("INFR(2020)0001", a), _iv_rep("INFR(2020)0001", a[:3], "32020L0002"), _iv_rep("INFR(2021)0002", b)]
    t = build.intervals_context(reports, [], DAY)
    fn_ro, ro_ref, ref_end = t["rows"]
    assert (t["n_cases"], fn_ro["n_start"], fn_ro["n"]) == (2, 2, 1)
    assert fn_ro["rows"][0]["days"] == (date(2020, 10, 1) - date(2020, 1, 1)).days
    assert (ro_ref["n_start"], ro_ref["rows"][0]["days"]) == (1, (date(2021, 1, 1) - date(2020, 10, 1)).days)
    assert ref_end["rows"][0]["end"] == date(2022, 1, 1) and ref_end["rows"][0]["end_label"] == "hotărârea Curții"
    assert all(r["median"] is None for r in t["rows"]) and not t["all_median"]
    assert (fn_ro["sign"], fn_ro["value"], fn_ro["note"]) == ("one", "Singurul interval observat", "274 de zile")
    claim = build.intervals_sheet(t, [{"label": "Registrul", "url": "https://example.org", "retrieved": DAY}])["claim"]
    assert "De la punerea în întârziere la avizul motivat, singurul interval observat a fost de 274 de zile, pentru 1 din 2 proceduri." in claim


def test_intervals_threshold_and_mixed_claim():
    """9 proceduri: cel mai scurt și cel mai lung interval; 10: mediana. „Afirmația” numește mediana când rândurile diferă."""
    def ctx(n):
        return build.intervals_context([
            _iv_rep(f"INFR(2020){i:04d}", [_iv_dec(date(2020, 1, 1), Stage.formal_notice),
                                           _iv_dec(date(2020, 1, 1) + timedelta(days=100 + i), Stage.reasoned_opinion)])
            for i in range(n)], [], DAY)

    def sheet(t):
        return build.intervals_sheet(t, [{"label": "Registrul", "url": "https://example.org", "retrieved": DAY}])

    nine, ten = ctx(9), ctx(10)
    assert nine["rows"][0]["median"] is None and nine["rows"][0]["value"] == "100–108 zile"
    assert ten["rows"][0]["median"] == 105 and ten["rows"][1]["n"] == 0
    assert "avizul motivat, cel mai scurt interval a fost de 100 de zile, iar cel mai lung, de 108 zile, pentru 9 din 9 proceduri." in sheet(nine)["claim"]
    claim = sheet(ten)["claim"]
    assert "avizul motivat, mediana a fost de 105 zile pentru 10 din 10 proceduri." in claim
    assert "sesizarea Curții, nicio procedură nu a ajuns la capătul intervalului (0 din 10 proceduri)." in claim
    assert (ten["rows"][0]["q1"], ten["rows"][0]["q3"], ten["rows"][0]["note"]) == (102, 107, "102–107 zile la mijloc")
    assert ten["axis"]["end"] == 200 and nine["signs"] == {"range"} and ten["signs"] == {"median"}
    assert sheet(ctx(1))["plate"]["value"] == "1 interval observat"
    assert sheet(ctx(0))["plate"]["value"] == "Niciun interval observat" and ctx(0)["axis"] is None


def test_intervals_common_axis_and_row_texts():
    """D-028: scara cuprinde cea mai mare valoare desenată, în patru pași 1/2/5; fiecare stare a unui rând are textul ei."""
    ends = {0: 4, 1: 4, 4: 4, 5: 8, 9: 20, 723: 800, 800: 800, 801: 2000, 2750: 4000}
    assert {v: build.nice_axis(v)["end"] for v in ends} == ends
    assert [t["label"] for t in build.nice_axis(723)["ticks"]] == ["0", "200", "400", "600", "800 de zile"]
    row = {"n": 12, "n_start": 14, "q1": 5, "q3": 5, "median": 5, "min": 0, "max": 9}
    assert build.interval_text({**row, "sign": "median"}) == ("5 zile", "5 zile la mijloc")
    assert build.interval_text({**row, "sign": "same"}) == ("Aceeași durată", "0 zile")
    assert build.interval_text({**row, "sign": "none"})[0] == "Nicio procedură ajunsă la capătul intervalului"
    assert build.interval_text({**row, "sign": "none", "n_start": 0})[0] == "Nicio procedură la etapa de plecare"


def test_intervals_deferred_referral_order_closure_art260_and_regulations():
    """Sesizarea amânată fără hotărâre nu contează (contează următoarea); ordonanța Curții e un capăt; clasarea
    dinaintea hotărârii câștigă; hotărârea unei sesizări art. 260 nu e capătul; avizul fără punere în întârziere
    deschide doar al doilea interval; procedurile vin și de la regulamente."""
    D = date
    deferred = [_iv_dec(D(2020, 1, 1), Stage.formal_notice), _iv_dec(D(2020, 6, 1), Stage.reasoned_opinion),
                _iv_dec(D(2021, 1, 1), Stage.referred), _iv_dec(D(2021, 3, 1), Stage.reasoned_opinion, "Referral Deferral",
                                                               withdraws=True),
                _iv_dec(D(2022, 1, 1), Stage.referred, ruling=("order", D(2022, 9, 1)))]
    closed_first = [_iv_dec(D(2020, 1, 1), Stage.reasoned_opinion), _iv_dec(D(2020, 5, 1), Stage.referred,
                                                                             ruling=("judgment", D(2023, 1, 1))),
                    _iv_dec(D(2021, 5, 1), Stage.case_closed)]
    art260 = [_iv_dec(D(2019, 1, 1), Stage.formal_notice), _iv_dec(D(2019, 5, 1), Stage.reasoned_opinion),
              _iv_dec(D(2019, 9, 1), Stage.referred, ruling=("judgment", D(2021, 9, 1))),
              _iv_dec(D(2020, 9, 1), Stage.fines, ruling=("judgment", D(2020, 12, 1)))]
    only_withdrawn = [_iv_dec(D(2020, 1, 1), Stage.reasoned_opinion), _iv_dec(D(2020, 4, 1), Stage.referred),
                      _iv_dec(D(2020, 7, 1), Stage.reasoned_opinion, "Withdrawal", withdraws=True)]
    reg = NS(regulation=NS(celex="32020R0001"), statuses=[NS(country="RO", cases=[NS(number="INFR(2020)0004", active=True,
                                                                                     decisions=only_withdrawn)])])
    reports = [_iv_rep("INFR(2020)0001", deferred), _iv_rep("INFR(2020)0002", closed_first),
               _iv_rep("INFR(2019)0003", art260)]
    t = build.intervals_context(reports, [reg], DAY)
    assert t["n_cases"] == 4
    fn_ro, ro_ref, ref_end = t["rows"]
    assert fn_ro["n_start"] == 2 and ro_ref["n_start"] == 4
    assert {r["case"]: r["start"] for r in ro_ref["rows"]} == {"INFR(2020)0001": D(2020, 6, 1), "INFR(2020)0002": D(2020, 1, 1),
                                                               "INFR(2019)0003": D(2019, 5, 1)}
    ends = {r["case"]: (r["start"], r["end"], r["end_label"]) for r in ref_end["rows"]}
    assert ends == {"INFR(2020)0001": (D(2022, 1, 1), D(2022, 9, 1), "ordonanța Curții"),
                    "INFR(2020)0002": (D(2020, 5, 1), D(2021, 5, 1), "clasarea"),
                    "INFR(2019)0003": (D(2019, 9, 1), D(2021, 9, 1), "hotărârea Curții")}
    assert build._median([1, 2]) == 2 and build._median([1, 2, 10]) == 2 and build._median([1, 4]) == 3


def test_intervals_withdrawal_targets_latest_referral_and_end_is_on_chosen_referral():
    """Capătul al treilea e soluția sesizării alese, nu a alteia din aceeași procedură; o retragere privește sesizarea
    cea mai recentă dinaintea ei (și una art. 260); o sesizare retrasă după ce a ajuns la Curte, cu ordonanță de
    radiere, se numără."""
    D = date
    two_refs = [_iv_dec(D(2019, 1, 1), Stage.reasoned_opinion), _iv_dec(D(2020, 1, 1), Stage.referred),
                _iv_dec(D(2021, 1, 1), Stage.referred, ruling=("judgment", D(2022, 6, 1)))]
    after_260 = [_iv_dec(D(2018, 1, 1), Stage.reasoned_opinion), _iv_dec(D(2019, 1, 1), Stage.referred),
                 _iv_dec(D(2021, 1, 1), Stage.fines), _iv_dec(D(2021, 6, 1), Stage.fines, "Withdrawal", withdraws=True)]
    removed = [_iv_dec(D(2019, 1, 1), Stage.reasoned_opinion),
               _iv_dec(D(2020, 1, 1), Stage.referred, ruling=("order", D(2020, 9, 1))),
               _iv_dec(D(2020, 8, 1), Stage.reasoned_opinion, "Withdrawal", withdraws=True)]
    t = build.intervals_context([_iv_rep("INFR(2019)0001", two_refs), _iv_rep("INFR(2018)0002", after_260),
                                 _iv_rep("INFR(2019)0003", removed)], [], DAY)
    _, ro_ref, ref_end = t["rows"]
    assert {r["case"]: r["end"] for r in ro_ref["rows"]} == {"INFR(2019)0001": D(2020, 1, 1), "INFR(2018)0002": D(2019, 1, 1),
                                                             "INFR(2019)0003": D(2020, 1, 1)}
    assert ref_end["n_start"] == 3
    assert {r["case"]: (r["end"], r["end_label"]) for r in ref_end["rows"]} == {
        "INFR(2019)0003": (D(2020, 9, 1), "ordonanța Curții")}  # hotărârea celei de-a doua sesizări nu e capătul


def test_intervals_withdrawal_edge_cases():
    """Retragere în ziua sesizării (o retrage), retragere fără sesizare înainte (ignorată), decizie art. 260 retrasă
    înaintea oricărei sesizări art. 258, retragere și re-sesizare în aceeași zi (retrasă e cea veche)."""
    D = date
    W = lambda d: _iv_dec(d, Stage.reasoned_opinion, "Withdrawal", withdraws=True)  # noqa: E731
    same_day = [_iv_dec(D(2019, 1, 1), Stage.reasoned_opinion), _iv_dec(D(2020, 1, 1), Stage.referred), W(D(2020, 1, 1))]
    orphan = [_iv_dec(D(2019, 1, 1), Stage.reasoned_opinion), W(D(2019, 6, 1)), _iv_dec(D(2020, 1, 1), Stage.referred)]
    fines_first = [_iv_dec(D(2018, 1, 1), Stage.reasoned_opinion), _iv_dec(D(2018, 6, 1), Stage.fines), W(D(2018, 9, 1)),
                   _iv_dec(D(2019, 1, 1), Stage.referred)]
    re_referred = [_iv_dec(D(2018, 1, 1), Stage.reasoned_opinion), _iv_dec(D(2019, 1, 1), Stage.referred), W(D(2020, 1, 1)),
                   _iv_dec(D(2020, 1, 1), Stage.referred, ruling=("judgment", D(2021, 1, 1)))]
    t = build.intervals_context([_iv_rep("INFR(2019)0001", same_day), _iv_rep("INFR(2019)0002", orphan),
                                 _iv_rep("INFR(2018)0003", fines_first), _iv_rep("INFR(2018)0004", re_referred)], [], DAY)
    _, ro_ref, ref_end = t["rows"]
    assert {r["case"]: r["end"] for r in ro_ref["rows"]} == {"INFR(2019)0002": D(2020, 1, 1), "INFR(2018)0003": D(2019, 1, 1),
                                                             "INFR(2018)0004": D(2020, 1, 1)}
    assert {r["case"]: r["end"] for r in ref_end["rows"]} == {"INFR(2018)0004": D(2021, 1, 1)}


def test_intervals_unify_untyped_copy_with_typed_decision():
    """O copie veche, fără tipul englezesc, a aceleiași sesizări e aceeași decizie (regula din ro_decisions): retragerea
    o retrage o singură dată, iar hotărârea Curții se păstrează din oricare copie."""
    D = date

    def typed(d, stage, label, type_en, ruling=None, withdraws=False):
        dec = _iv_dec(d, stage, label, ruling, withdraws)
        dec.type_en = type_en
        return dec

    ro = typed(D(2019, 1, 1), Stage.reasoned_opinion, "Aviz motivat", "Reasoned opinion")
    ref = typed(D(2020, 1, 1), Stage.referred, "Sesizarea Curții", "Referral to the Court (Art. 258 TFEU)")
    withdrawal = typed(D(2020, 6, 1), Stage.reasoned_opinion, "Desistare", "Withdrawal from the Court", withdraws=True)
    old_ref = _iv_dec(D(2020, 1, 1), Stage.referred, "Sesizarea Curții")  # copia veche, fără type_en
    for order in (1, -1):  # copia veche după sau înaintea celei tipizate
        reps = [_iv_rep("INFR(2019)0001", [ro, ref, withdrawal]), _iv_rep("INFR(2019)0001", [old_ref], "32020L0002")]
        _, ro_ref, ref_end = build.intervals_context(reps[::order], [], DAY)["rows"]
        assert ro_ref["rows"] == [] and ref_end["n_start"] == 0  # retrasă fără soluție: nu a ajuns la Curte
    ruled_old = _iv_dec(D(2020, 1, 1), Stage.referred, "Sesizarea Curții", ruling=("order", D(2020, 9, 1)))
    t = build.intervals_context([_iv_rep("INFR(2019)0001", [ro, ref, withdrawal]),
                                 _iv_rep("INFR(2019)0001", [ruled_old], "32020L0002")], [], DAY)
    _, ro_ref, ref_end = t["rows"]
    assert [(r["start"], r["end"], r["end_label"]) for r in ref_end["rows"]] == [(D(2020, 1, 1), D(2020, 9, 1), "ordonanța Curții")]
    assert ref.court_ruling is None  # copia nu e modificată pe loc


@pytest.mark.parametrize("few", [False, True])
def test_intervals_worst_case_fits(tmp_path, few):
    rows = build.intervals_context([], [], DAY)["rows"]
    for i, r in enumerate(rows):
        n = 5 if few else 8888
        r.update(n=n, n_start=88888, sign="range" if few else "median", min=7777, max=8888, median=None if few else 8888,
                 q1=None if few else 7777, q3=None if few else 8888)
        if few and i == 1:
            r.update(n=1, sign="one", min=8888)
        r["value"], r["note"] = build.interval_text(r)
    t = {"w": 1080, "h": 1080, "retrieved": DAY, **build.interval_marks(rows)}
    html = build._env().get_template("infografic-intervale.html").render(root="../../../", page_path=_address("intervale"), **t)
    assert ("7\u202f777–8\u202f888 de zile</b> · cel mai scurt" in html.replace("\xa0", "\u202f")) == few
    assert ("Un singur interval" in html) == few and ("Jumătatea din mijloc" in html) != few
    fisa = (ROOT / "templates" / "infografic-fisa.html").read_text()
    assert "a decis sesizarea Curții" in fisa and "rotunjită la zi" in fisa  # CONTRIBUTING.md; metoda stă în fișă
    assert _render_fits(tmp_path, html)


def test_intervals_mixed_board_grows_instead_of_shrinking(tmp_path):
    """Toate semnele deodată, cu mii de proceduri: planșa trece la 1350, fără micșorare. La Q1 = Q3, filetul se vede în
    spatele punctului; un numitor zero nu are raport."""
    rows = build.intervals_context([], [], DAY)["rows"]
    rows[0].update(n=1250, n_start=1274, sign="median", min=100, max=4567, median=2345, q1=1234, q3=3456)
    rows[1].update(n=3, n_start=1198, sign="range", min=1119, max=2750)
    rows[2].update(n=1, n_start=1018, sign="one", min=2741, max=2741)

    def html():
        for r in rows:
            r["value"], r["note"] = build.interval_text(r)
        t = {"w": 1080, "h": 1080, "retrieved": DAY, **build.interval_marks(rows)}
        return build._env().get_template("infografic-intervale.html").render(root="../../../", page_path=_address("intervale"), **t)

    assert _render_fits(tmp_path, html(), real=True, height=1350)
    rows[0].update(q1=2345, q3=2345)
    rows[1].update(n=0, n_start=0, sign="none")
    rows[2].update(n=4, sign="same")
    out = html()
    assert out.count("is-end is-both") == 1 and "Aceeași durată</li>" in out and "Minim–maxim" not in out and "0 din 0" not in out
    assert _render_fits(tmp_path, out)
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        p = browser.new_page(viewport={"width": 1200, "height": 630})
        p.goto((tmp_path / "infografice" / "x" / "y" / "og.html").as_uri())
        line, dot = (p.locator(f".iv-mark.{c}").bounding_box() for c in ("is-both", "is-dot"))
        browser.close()
    assert line["y"] < dot["y"] and line["y"] + line["height"] > dot["y"] + dot["height"]
    assert abs((line["x"] + line["width"] / 2) - (dot["x"] + dot["width"] / 2)) < 1


def test_press_latest_package_lists_every_decision_against_romania():
    """/presa/, „Ultimul pachet”: cea mai nouă ediție aleasă din toate deciziile privind România (și cele fără act
    urmărit), o dată fiecare cauză, zi și tip, cu o propoziție de citat cu sursa; fișa datată e legată când are o zi comună."""
    from pipeline.models import Decision
    day, later = date(2026, 11, 19), date(2026, 11, 20)
    fn, ro = "Formal notice Art. 258 TFEU", "Reasoned opinion Art. 258 TFEU"
    page = NS(path="directiva/32014L0065/", name="Piețele instrumentelor financiare", english=False)
    memo = "https://ec.europa.eu/commission/presscorner/detail/RO/inf_26_2269"
    state = NS(retrieved=DAY, sources=[{"label": "registrul, România", "url": "https://x/ro", "retrieved": DAY}], cases=[
        NS(title_ro=None, pages=[page], case=NS(number="INFR(2025)0359", title="Markets", decisions=[
            Decision(date=date(2025, 5, 1), stage=Stage.formal_notice, label_ro="Punere în întârziere", type_en=fn),
            Decision(date=day, stage=Stage.reasoned_opinion, label_ro="Aviz motivat", memo_url=memo),  # aceeași decizie, fără tip, cu comunicatul
            Decision(date=day, stage=Stage.reasoned_opinion, label_ro="Aviz motivat", type_en=ro)])),  # câștigă, comunicatul rămâne
        NS(title_ro=None, pages=[], case=NS(number="INFR(2026)2175", title="Discriminatory taxation", decisions=[
            Decision(date=later, stage=Stage.formal_notice, label_ro="Punere în întârziere", type_en=fn)])),
        NS(title_ro=None, pages=[], case=NS(number="INFR(2024)2095", title="Air navigation", decisions=[
            Decision(date=later, stage=Stage.formal_notice, label_ro="Punere în întârziere suplimentară",
                     type_en="Additional formal notice Art. 258 TFEU")])),
    ])
    rows = build.package_all_decisions(state, day, later)
    assert [(r["case"], r["extra"]) for r in rows] == [("INFR(2024)2095", True), ("INFR(2026)2175", False), ("INFR(2025)0359", False)]
    # Ediția are numai ziua actelor urmărite; ziua următoare, numai cu decizii fără act urmărit, intră tot în pachet.
    ed = {"days": [day], "key": "2026-11-19", "n": 1}
    pk = build.latest_package_context(state, [ed])
    assert pk["text"] == ("Între 19 și 20 noiembrie 2026, Comisia Europeană a luat 3 decizii privind România în procedurile "
                          "de constatare a neîndeplinirii obligațiilor: 2 puneri în întârziere (dintre care una suplimentară) "
                          "și 1 aviz motivat.")
    assert pk["title"] == "Ultimul pachet" and pk["memos"] == [memo]
    assert pk["sheet"] == {"page": "infografice/pachet/2026-11-19/", "n": 1}
    assert "stadiulazi.ro/infografice/pachet/2026-11-19)" in pk["to_copy"] and memo in pk["to_copy"]
    assert ("Deciziile: INFR(2024)2095 (punere în întârziere suplimentară, 20.11.2026); INFR(2026)2175 (punere în "
            "întârziere, 20.11.2026); INFR(2025)0359 (aviz motivat, 19.11.2026).") in pk["to_copy"]
    assert build.latest_package_context(state, [])["sheet"] is None
    assert "stadiulazi.ro/presa)" in build.latest_package_context(state, [])["to_copy"]  # fără fișă datată
    flipped = NS(**{**vars(state), "cases": [NS(title_ro=None, pages=[page], case=NS(number="INFR(2025)0359", title="Markets",
                                                                     decisions=state.cases[0].case.decisions[::-1])), *state.cases[1:]]})
    assert build.latest_package_context(flipped, [])["memos"] == [memo]  # în ambele ordini ale copiilor
    # Avizele: „unul suplimentar”; o singură decizie suplimentară își spune felul în nume.
    extra = Decision(date=day, stage=Stage.reasoned_opinion, label_ro="Aviz motivat suplimentar",
                     type_en="Additional reasoned opinion Art. 258 TFEU")
    two = NS(**{**vars(state), "cases": [*state.cases, NS(title_ro=None, pages=[], case=NS(number="INFR(2015)0001", title="x", decisions=[extra]))]})
    assert "2 avize motivate (dintre care unul suplimentar)" in build.latest_package_context(two, [])["text"]
    one = NS(**{**vars(state), "cases": [state.cases[0], two.cases[-1]]})
    one.cases[0] = NS(title_ro=None, pages=[], case=NS(number="INFR(2024)0001", title="y", decisions=[]))
    assert build.latest_package_context(one, [])["text"].endswith(": 1 aviz motivat suplimentar.")
    assert build.latest_package_context(None, [ed]) is None
    html = build._env().get_template("_presa_pachet.html").render(root="../", package=pk)
    assert 'id="ultimul-pachet"' in html and "Vezi cele 3 decizii" in html and "(titlul din registru, netradus)" in html
    state.cases[1].title_ro = NS(text="Impozitarea câștigurilor", basis="traducere", sources=[])
    titled = build._env().get_template("_presa_pachet.html").render(root="../", package=build.latest_package_context(state, [ed]))
    assert 'Impozitarea câștigurilor <span class="muted">(traducerea noastră; în registru: <span lang="">Discriminatory taxation</span>)</span>' in titled
    assert html.count("· 20.11.2026 ·") == 2 and "Fișa ediției: planșa (1 decizie)" in html


def _decision(case: str, day: date, group, label: str, **over) -> dict:
    return {"date": day, "case": case, "case_url": f"https://x/?refId={case}", "kind_full": "Necomunicare", "label": label,
            "short": label, "group": group, "extra": False, "acts": [], "title": "Some title", "title_ro": None,
            "title_memo": "", "memo": "", **over}


def test_package_decisions_have_their_own_address_and_a_table_to_paste():
    """Fișa unei ediții: fiecare decizie are ancora ei (a doua decizie a aceleiași cauze, alta), iar tabelul de lipit
    are aceleași decizii, cu sfera, totalul, sursa și adresa fișei; data pe rând numai la o ediție de mai multe zile."""
    d1, d2 = date(2026, 11, 19), date(2026, 11, 20)
    act = {"name": "Plățile", "official": "Directiva 2011/7/UE", "path": "directiva/32011L0007/", "celex": "32011L0007", "short": "Dir."}
    rows = [
        _decision("INFR(2026)2175", d1, Stage.formal_notice, "Punere în întârziere", title_ro=NS(text="Impozitare", basis="traducere", sources=[])),
        _decision("INFR(2024)4004", d2, Stage.case_closed, "Clasarea cauzei", acts=[act]),
        _decision("INFR(2024)4004", d1, Stage.reasoned_opinion, "Aviz motivat", acts=[act]),
        _decision("INFR(2025)0001", d1, Stage.formal_notice, "Punere în întârziere"),
    ]
    ed = {**build.package_context(rows, DAY, all_cases=True), "all_sources": []}
    assert {(r["case"], r["group"]): r["anchor"] for r in ed["rows"]} == {
        ("INFR(2026)2175", Stage.formal_notice): "infr-2026-2175-punere", ("INFR(2025)0001", Stage.formal_notice): "infr-2025-0001-punere",
        ("INFR(2024)4004", Stage.reasoned_opinion): "infr-2024-4004-aviz", ("INFR(2024)4004", Stage.case_closed): "infr-2024-4004-clasare"}
    # O decizie mai veche apărută mai târziu nu mută ancorele publicate.
    later = build.package_context([*rows, _decision("INFR(2026)2175", d1, Stage.reasoned_opinion, "Aviz motivat"),
                                   _decision("INFR(2026)2175", d1, Stage.formal_notice, "Punere suplimentară", extra=True)], DAY)
    assert {r["anchor"] for r in ed["rows"]} < {r["anchor"] for r in later["rows"]} and len({r["anchor"] for r in later["rows"]}) == 6
    assert "infr-2026-2175-punere-suplimentara" in {r["anchor"] for r in later["rows"]}
    sheet = build.package_sheet(ed, build._register_sources(DAY))
    lines = sheet["table"]["text"].split("\n")
    assert lines[1] == "Procedura\tDecizia\tData\tSubiectul" and len(lines) == 4 + len(rows)
    assert "INFR(2026)2175\tPunere în întârziere\t19.11.2026\tImpozitare (traducerea noastră)" in lines
    assert "INFR(2025)0001\tPunere în întârziere\t19.11.2026\tSome title (titlul din registru, netradus)" in lines
    assert "INFR(2024)4004\tClasarea cauzei\t20.11.2026\tPlățile (Directiva 2011/7/UE)" in lines
    assert lines[0].endswith("(toate cauzele din registru)") and lines[-2].startswith("Total: 4 decizii (")
    assert "stadiulazi.ro/infografice/pachet/2026-11-19)" in lines[-1]
    assert '<td role="cell"><span lang="">Some title</span> (titlul din registru, netradus)</td>' in (
        build._env().get_template("infografic-fisa.html").render(root="../../../", s=sheet, retrieved=DAY))
    memo = _decision("INFR(2026)2173", d1, Stage.formal_notice, "Punere în întârziere", title_ro=NS(text="Impozit", basis="comunicat", sources=[{"url": "https://x/inf_1"}]))
    table = build.package_table(build.package_context([memo], DAY))
    assert "Impozit (titlu după comunicatul Comisiei: https://x/inf_1)" in table["text"] and "Sursa: registrul" in table["text"]
    assert "Surse: registrul Comisiei Europene (deciziile) și EUR-Lex (actele), date preluate la" in lines[-1]
    one = build.package_table(build.package_context([rows[0]], DAY))
    assert one["head"] == ["Procedura", "Decizia", "Subiectul"] and one["caption"].endswith("(actele urmărite)")
    env = build._env()
    html = env.get_template("infografic-fisa.html").render(root="../../../", s=sheet, retrieved=DAY)
    for r in ed["rows"]:
        assert html.count(f'id="{r["anchor"]}"') == 1 and f'href="#{r["anchor"]}"' in html
    assert 'data-table="tabel-decizii"' in html and html.count('<th scope="row" role="rowheader">') == len(rows)


def _ics_events(text: str) -> list[dict]:
    """Evenimentele unui .ics, după despăturire; verifică și rândurile: CRLF, cel mult 75 de octeți."""
    raw = text.encode().split(b"\r\n")
    assert raw[-1] == b"" and all(len(x) <= 75 and b"\n" not in x and x.decode() is not None for x in raw)
    lines = text.replace("\r\n ", "").split("\r\n")[:-1]
    assert lines[0] == "BEGIN:VCALENDAR" and lines[-1] == "END:VCALENDAR" and "VERSION:2.0" in lines
    events = []
    for x in lines:
        if x == "BEGIN:VEVENT":
            events.append({})
        elif events and not x.startswith("END:"):
            name, value = x.split(":", 1)
            events[-1][name] = value
    return events


def test_calendar_has_the_deadlines_of_the_sheet(monkeypatch):
    """termene.ics: termenele fișei (șase luni înainte, 30 de zile înapoi), câte o zi întreagă, cu sursa și pagina lor."""
    monkeypatch.setattr(build, "SITE_URL", "https://exemplu.test/sub")
    monkeypatch.setattr(build, "official_number", lambda d: f"Directiva (UE) {d.number}")
    long = "Țesături; fire, ață și îmbrăcăminte " * 5
    reports = [_term_report("32024L0001", DAY, "Azi"), _term_report("32024L0002", date(2026, 12, 31), long),
               _term_report("32024L0003", date(2026, 11, 20), "Recent"), _term_report("32024L0004", date(2026, 10, 1), "Vechi"),
               _term_report("32024L0005", date(2027, 9, 1), "Departe")]
    text = build.render_calendar(reports, DAY)
    events = _ics_events(text)
    assert [e["UID"] for e in events] == [f"termen-32024l000{i}@stadiulazi.ro" for i in (3, 1, 2)]
    last = events[2]
    assert (last["DTSTART;VALUE=DATE"], last["DTEND;VALUE=DATE"]) == ("20261231", "20270101")  # ziua întreagă, peste an
    assert last["SUMMARY"] == "Termen de transpunere: " + long.replace(";", r"\;").replace(",", r"\,")
    assert last["URL"] == "https://exemplu.test/sub/directiva/32024L0002/" and "eur-lex.europa.eu" in last["DESCRIPTION"]
    assert last["DTSTAMP"] == "20261206T000000Z" and last["TRANSP"] == "TRANSPARENT"
    # Un termen mutat păstrează evenimentul: același UID, altă zi.
    reports[1].directive.main_deadline = date(2027, 1, 15)
    moved = _ics_events(build.render_calendar(reports, DAY))[2]
    assert moved["UID"] == last["UID"] and moved["DTSTART;VALUE=DATE"] == "20270115"
    empty = build.render_calendar([], DAY)  # un calendar fără termene are totuși o componentă (RFC 5545, 3.6)
    assert _ics_events(empty) == [] and "BEGIN:VTIMEZONE\r\n" in empty and "VTIMEZONE" not in text


# --- D-024: cardul unei proceduri ---------------------------------------------------------------------------------

def _state_record(decisions, number="INFR(2024)4004", pages=()):
    from pipeline.models import CASE_KIND_RO, Case, CaseKind, Source, StateCase, StateRecord
    src = Source(label="Registrul Comisiei", url="https://ec.europa.eu/", retrieved=date(2026, 12, 17))
    case = Case(number=number, country="RO", title="Late payments", active=True, kind=CaseKind.bad_application,
                kind_ro=CASE_KIND_RO[CaseKind.bad_application], decisions=decisions)
    return StateRecord(country="RO", retrieved=date(2026, 12, 17), sources=[src], open_by_state={c: 1 for c in build.PROTOCOL_ORDER},
                       cases=[StateCase(case=case, opened=decisions[0].date, sources=[src], pages=list(pages))])


def _case_card(decisions, ours=None, pages=()):
    """Contextul paginii și al cardului; `ours`: deciziile aceleiași proceduri de pe pagina actului, la 16 decembrie."""
    record = _state_record(decisions, pages=pages)
    cards = content.load_case_cards(Path(build.__file__).parent.parent / "content" / "carduri_proceduri.yaml")
    reports = [NS(retrieved=date(2026, 12, 16), statuses=[NS(country="RO", cases=[_state_record(ours).cases[0].case])])] if ours else []
    ctx = build.state_context(record, cards, reports)
    return ctx, ctx["rows"][0]["card"]


def _card_ds(*items):
    """(eticheta, cauza) -> decizii, câte una pe lună; tipul englezesc numai la retragere și la amânare."""
    from pipeline.models import Decision
    out = []
    for i, x in enumerate(items):
        label, case, type_en = (*(x if isinstance(x, tuple) else (x,)), None, None)[:3]
        out.append(Decision(date=date(2024, 1 + i, 1), stage=Stage.referred if case else Stage.formal_notice, label_ro=label, court_case=case,
                            type_en=type_en or "", withdraws_referral=bool(type_en)))
    return out


C_FN, C_RO, C_RO2 = "Punere în întârziere, art. 258 TFUE + Comunicat de presă", "Aviz motivat, art. 258 TFUE", "Aviz motivat suplimentar, art. 258 TFUE"
C_REF = ("Sesizarea Curții, art. 258 TFUE", "C-1018/26")


def _boards(ctx, k):
    env = build._env()
    strip = lambda h: " ".join(re.sub(r"<[^>]+>", "", h).split())  # noqa: E731
    return (strip(env.get_template("infografic-card-procedura.html").render(root="../../", **k).split("</head>")[1]),
            strip(env.get_template("proceduri.html").render(root="../", **ctx)))


def test_case_card_steps_and_court():
    """Cel mult patru repere; cuvintele Comisiei, sesizarea ca decizie a ei; ziua acțiunii numai la aceeași cauză; despre
    hotărâre numai când exact acea cauză a fost căutată, cu ziua căutării."""
    ctx, k = _case_card(_card_ds(C_FN, C_RO, C_RO2, C_REF))
    assert [s["label"] for s in k["marks"]] == ["Punere în întârziere", "Aviz motivat", "Aviz motivat suplimentar", "Comisia a decis sesizarea Curții"]
    board, page = _boards(ctx, k)
    assert "Deciziile Comisiei" in board and "stadiulazi.ro/proceduri/#infr-2024-4004" in board
    assert "Acțiune introdusă la 16 septembrie 2026" in board and "icio hotărâre" not in board and "nicio hotărâre sau ordonanță" not in page.split("Despre listă")[0]
    assert "cnas" in ctx["rows"][0]["search"] and "farmacii" in ctx["rows"][0]["search"]

    ctx, k = _case_card(_card_ds(C_FN, C_RO, C_RO2, "Aviz motivat, art. 260 TFUE", C_REF), ours=_card_ds(C_FN, C_REF))
    assert len(k["marks"]) == 4 and len(k["steps"]) == 5 and k["marks"][0]["label"] == "Punere în întârziere"
    assert k["marks"][2]["label"] == "Aviz motivat, art. 260 TFUE"
    board, page = _boards(ctx, k)
    assert "Repere din deciziile Comisiei" in board and "Nicio hotărâre sau ordonanță publicată în EUR-Lex la 16 decembrie 2026" in board
    assert "nicio hotărâre sau ordonanță publicată în EUR-Lex la 16 decembrie 2026" in page

    # pagina actului are altă cauză decât registrul: nimic despre hotărâre, iar ziua acțiunii nu trece la altă cauză
    ctx, k = _case_card(_card_ds(C_FN, ("Sesizarea Curții, art. 258 TFUE", "C-1/27")), ours=_card_ds(C_FN, C_REF))
    assert k["courts"][0]["case"] == "C-1/27" and k["courts"][0]["checked"] is None and k["courts"][0]["filing"] is None

    ctx, k = _case_card(_card_ds(C_FN, "Sesizarea Curții, art. 258 TFUE"))
    assert "Pentru sesizarea decisă la 1 februarie 2024, registrul nu dă numărul cauzei la Curte la 17 decembrie 2026" in _boards(ctx, k)[1]
    # o sesizare nouă fără număr, după una numerotată: cardul nu arată cauza veche ca și cum ar fi a ei
    ctx, k = _case_card(_card_ds(C_FN, C_REF, "Sesizarea Curții, art. 260 TFUE"), ours=_card_ds(C_FN, C_REF))
    board, page = _boards(ctx, k)
    assert "C-1018/26" not in board and "Cauza C-1018/26 (sesizarea decisă la 1 februarie 2024)" in page
    assert "Pentru sesizarea decisă la 1 martie 2024, registrul nu dă numărul" in page


@pytest.mark.parametrize("kind,word", [("judgment", "Hotărârea"), ("order", "Ordonanța")])
def test_case_card_ruling_and_second_referral(kind, word):
    """O hotărâre se arată cu dispozitivul pe scurt; după o a doua sesizare rămâne lângă cauza nouă."""
    from pipeline.models import CourtRuling, Source
    ours = _card_ds(C_FN, C_REF, "Punere în întârziere, art. 260 TFUE", ("Sesizarea Curții, art. 260 TFUE", "C-7/29"))
    ours[1].court_ruling = CourtRuling(celex="62026CJ1018", kind=kind, date=date(2028, 3, 2), outcome_ro="acțiune admisă",
                                       sources=[Source(label="EUR-Lex", url="https://eur-lex.europa.eu/x", retrieved=date(2028, 3, 3))])
    ctx, k = _case_card(_card_ds(C_FN, C_REF), ours=ours)
    board, page = _boards(ctx, k)
    assert f"{word} Curții din 2 martie 2028: acțiune admisă" in board and f"{word.lower()} din 2 martie 2028: acțiune admisă" in page
    assert "stabilește Curtea" not in page
    ctx, k = _case_card(_card_ds(C_FN, C_REF, "Punere în întârziere, art. 260 TFUE", ("Sesizarea Curții, art. 260 TFUE", "C-7/29")), ours=ours)
    board, page = _boards(ctx, k)
    assert f"{word} anterioară, în C-1018/26: 2 martie 2028" in board and "C-7/29" in board
    assert "Comisia a decis sesizarea Curții, art. 260 TFUE" in board and "Cauza C-1018/26" in page and "Cauza C-7/29" in page


def test_case_card_withdrawal_is_not_a_deferral():
    ctx, k = _case_card(_card_ds(C_FN, C_REF, ("Desistare", None, "Withdrawal from the Court")))
    assert all("retras acțiunea" in x for x in _boards(ctx, k))
    ctx, k = _case_card(_card_ds(C_FN, C_REF, ("Amânare", None, "Referral to Court Art. 258 TFEU Deferral")))
    assert all("retras acțiunea" not in x and "„Amânare”" in x for x in _boards(ctx, k))


def test_withdrawal_after_an_unnumbered_referral_is_not_the_older_case():
    gone = ("Desistare", None, "Withdrawal from the Court")
    for second in ("Sesizarea Curții, art. 260 TFUE", ("Saisine", None, None)):
        ds = _card_ds(C_FN, C_REF, second, gone)
        if second[0] == "Saisine":  # formulare netradusă: tipul englezesc o identifică
            ds[2].type_en = "Referral to Court Art. 260 TFEU"
        ctx, k = _case_card(ds, ours=_card_ds(C_FN, C_REF))
        board, page = _boards(ctx, k)
        assert k["courts"][0]["gone"] is None and k["shown"] is None and "retras acțiunea" not in board + page


def test_deferral_without_an_earlier_referral_is_not_a_referral():
    """Amânarea unei sesizări care nu a avut loc (INFR(2021)0089): withdraws_referral e fals, tipul englezesc o spune."""
    for label in ("Referral to Court Art. 258-260(3) TFEU Deferral", "Sesizarea Curții, art. 258-260 alineatul (3) TFUE, amânare"):
        ds = _card_ds(C_FN, C_RO, label)
        ds[2].type_en = "Referral to Court Art. 258-260(3) TFEU Deferral"
        ctx, k = _case_card(ds)
        board, page = _boards(ctx, k)
        assert k["unnumbered"] == [] and k["shown"] is None and "a decis sesizarea" not in board and "nu dă numărul" not in page


def test_case_card_needs_two_decisions(capsys):
    ctx, k = _case_card(_card_ds(C_FN))
    assert k is None and "o singură decizie" in capsys.readouterr().out
    page = build._env().get_template("proceduri.html").render(root="../", **ctx)
    assert 'id="infr-2024-4004"' in page and f'href="{build.SITE_URL}/proceduri/#infr-2024-4004"' in page and "Card de distribuit" not in page


def test_case_card_page_markup_and_act():
    from pipeline.models import PageLink
    ctx, k = _case_card(_card_ds(C_FN, C_REF), pages=[PageLink(path="regulament/32023R1114/", number="2023/1114", name="MiCA")])
    assert k["act"]["name"] == "Regulamentul 2023/1114"
    page = build._env().get_template("proceduri.html").render(root="../", **ctx)
    assert 'src="infr-2024-4004/infografic.png"' in page and 'id="card-infr-2024-4004"' in page and '<span lang="en">Late payments' in page


def test_case_card_shrinks_instead_of_stopping_the_run(tmp_path, monkeypatch):
    """Titlul cel mai lung îngăduit, cu formulări lungi ale registrului: cardul se micșorează și încape."""
    from playwright.sync_api import Error, sync_playwright
    from pipeline import images
    long = "Aviz motivat suplimentar cu privire la neexecutarea integrală a hotărârii Curții de Justiție, art. 258-260 alineatul (3) TFUE"
    _, k = _case_card(_card_ds(long, long, long, (f"Sesizarea Curții, {long}", "C-1018/26")), ours=_card_ds(C_FN, C_REF))
    k["card"] = k["card"].model_copy(update={"title": "Plățile Casei Naționale de Asigurări de Sănătate la farmacii"})
    (tmp_path / "proceduri" / "x").mkdir(parents=True)
    shutil.copytree(Path(build.__file__).parent.parent / "static", tmp_path / "static")
    f = tmp_path / "proceduri" / "x" / "infografic.html"
    f.write_text(build._env().get_template("infografic-card-procedura.html").render(root="../../", **k))
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat")
        page = browser.new_page(viewport={"width": 1200, "height": 630})
        page.goto(f.as_uri())
        assert page.evaluate(images.OVERFLOW_JS)
        browser.close()
    monkeypatch.setattr(images, "FIXED", [])
    assert images.render(tmp_path) == 1 and f.with_suffix(".png").is_file()  # render oprește rularea la o depășire
    assert re.search(r' style="--shrink:0\.\d+" data-shrink>', f.read_text())


def test_case_card_file_rules(tmp_path):
    import yaml
    entry = {"case": "INFR(2024)4004", "title": "T", "summary": "S.", "quote": "q", "checked": date(2026, 12, 17), "reviewers": ["Ana", "Bogdan"],
             "sources": [{"label": "c", "url": "https://ec.europa.eu/commission/presscorner/detail/ro/inf_26_1376"}]}
    f = tmp_path / "c.yaml"
    for bad, why in (({"reviewers": ["Ana", "ana"]}, "doi recenzenți"), ({"sources": [{"label": "x", "url": "https://x/ro"}]}, "în română"),
                     ({"title": "x" * 61}, "60"), ({"quote": " "}, "quote")):
        f.write_text(yaml.safe_dump([entry | bad]))
        with pytest.raises(ValueError, match=why):
            content.load_case_cards(f)
    f.write_text(yaml.safe_dump([entry, entry]))
    with pytest.raises(ValueError, match="de două ori"):
        content.load_case_cards(f)


# --- D-027: citirea pe telefon ----------------------------------------------------------------------------------
def test_board_title_puts_the_subject_first_only_for_a_single_amendment():
    assert build.board_title("Modificarea Directivei 2009/103/CE privind asigurarea de răspundere civilă auto") == "Asigurarea de răspundere civilă auto"
    assert build.board_title("Modificarea Directivei (UE) 2015/849 privind prevenirea spălării banilor") == "Prevenirea spălării banilor"
    for name in ("Modificarea Directivei 2003/87/CE de stabilire a unui sistem", "Creditele de consum",
                 "Modificarea Directivei 2009/138/CE în ceea ce privește proporționalitatea",
                 "Modificarea Directivelor 2009/102/CE și 2013/34/UE privind raportarea",
                 "Modificarea Directivei 2009/65/CE privind OPCVM și de modificare a Directivei 2011/61/UE"):
        assert build.board_title(name) == name


def test_stage_groups_split_open_procedures_from_the_rest():
    groups = build.stage_groups([(st, st.value) for st in build.DIRECT_STAGES])
    assert [name for name, _ in groups] == ["Situații fără procedură deschisă", "Stadii ale unei proceduri deschise"]
    assert [[x[0] for x in g] for _, g in groups] == [[Stage.not_due, Stage.due_no_action, Stage.case_closed], build.LADDER]


def _lum(hex_: str) -> float:
    c = [int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in c)
    return .2126 * r + .7152 * g + .0722 * b


def test_stage_signs_contrast_with_their_fill():
    """Fiecare stadiu în afara celor fără desen (contur, umplere uniformă) are semnul lui, la cel puțin 3:1 de umplere."""
    css = (ROOT / "static" / "infografic.css").read_text()
    color = dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6});", css))
    signs = {}
    for st in build.DIRECT_STAGES:
        block = re.search(rf"^\.st-{st.value} \{{([^}}]*)\}}", css, re.M)[1]
        sign = re.search(r"--sign: ([^;]+);", block)
        signs[st] = sign and sign[1]
        ink = "mark-light" if sign and "--mark-light" in sign[1] else "mark-ink"
        a, b = sorted((_lum(color[ink]), _lum(color[f"st-{st.value}"])), reverse=True)
        assert (a + .05) / (b + .05) >= 3, st
    drawn = [s for s in signs.values() if s]
    assert [st for st, s in signs.items() if not s] == [Stage.not_due, Stage.due_no_action] and len(set(drawn)) == 5


def test_rows_board_keeps_what_fits_and_counts_the_rest(tmp_path):
    """Rândurile care nu încap se scot, cel mai târziu după rang; „Și încă N” le numără cu pluralul din build.cate; pagina
    HTML primește aceeași planșă ca PNG-ul."""
    from pipeline import images
    rows = [r for r in _worst(40) if r["group"] != "other"]
    ed = build.package_context(rows, DAY, all_cases=True)
    shutil.copytree(ROOT / "static", tmp_path / "static")
    page = tmp_path / "infografice/pachet/x/plansa.html"
    page.parent.mkdir(parents=True)
    page.write_text(build._env().get_template("infografic-pachet.html").render(root="../../../", page_path="infografice/pachet/x/", **ed))
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat")
        p = browser.new_page(viewport={"width": 1200, "height": 630})
        for total in (len(rows), 101 + len(rows)):  # 101 + n: și un rest care trece de o sută
            p.goto(page.as_uri())
            p.evaluate("n => { document.querySelector('.board').dataset.rows = n; }", total)
            board = p.evaluate(images.ROWS_JS)
            ranks = p.evaluate("[...document.querySelectorAll('[data-rank]')].map(r => Number(r.dataset.rank))")
            board = board["html"]
            assert 3 < len(ranks) < build.PACKAGE_ROWS and sorted(ranks) == list(range(len(ranks)))
            assert f"Și încă {build.cate(total - len(ranks), 'decizie', 'decizii')} în fișă." in board and " hidden" not in board
        browser.close()
    images._keep_board(page, board)
    html = page.read_text()
    assert "data-heights" not in html  # o a doua randare nu o mai așază
    assert html.count("data-rank=") == len(ranks) and html.rstrip().endswith("</body>\n</html>")


def test_shrink_is_written_in_the_only_style_attribute():
    from pipeline import images
    assert images._keep_shrink('<div class="board" style="width:1px" data-shrink>', .95) == '<div class="board" style="width:1px;--shrink:0.95" data-shrink>'
    assert images._keep_shrink('<main class="board" data-shrink>', .9) == '<main class="board" style="--shrink:0.9" data-shrink>'
    assert images._keep_shrink('<div style="width:1px;--shrink:0.95" data-shrink="">', .9) == '<div style="width:1px;--shrink:0.9" data-shrink>'


@pytest.mark.parametrize("bare, unit", [(0, ("domeniu", "domenii")), (1, ("rând", "rânduri"))])  # 1: și rândul fără domeniu
def test_areas_beyond_the_tallest_board_continue_in_the_sheet(tmp_path, bare, unit):
    """Mai multe domenii decât are Repertoriul azi: planșa cea mai înaltă, un prefix al listei și „Și încă N domenii în fișă.”."""
    from pipeline import images
    t = build.areas_context([_area_dir(f"32024L{i:04d}", [f"{i % 20 + 1:02d}"], Stage.not_due) for i in range(20)], {}, DAY)
    t["n_areas"] = 40 - bare
    t["rows"] = [{**t["rows"][0], "short": "Politica externă și de securitate, varianta lungă"} for _ in range(40)]
    page = tmp_path / "infografice/x/y/og.html"
    page.parent.mkdir(parents=True)
    shutil.copytree(ROOT / "static", tmp_path / "static")
    page.write_text(build._env().get_template("infografic-domenii.html").render(root="../../../", page_path=_address("domenii"), **t))
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat")
        p = browser.new_page()
        p.goto(page.as_uri())
        got = p.evaluate(images.ROWS_JS)
        kept = p.locator("[data-rank]").count()
        assert got["height"] == 1620 and 20 < kept < 40 and not p.evaluate(images.OVERFLOW_JS)
        assert f"Și încă {build.cate(40 - kept, *unit)} în fișă." in p.locator(".ib-body").inner_text()
        browser.close()


@pytest.mark.parametrize("sizes, squares", [((90, 15, 15, 15, 15, 15, 15), True), ((180, 20, 20, 20, 20, 20, 20), True), ((181, 20, 20, 20, 20, 20, 20), False)])
def test_timing_board_falls_back_to_totals(tmp_path, sizes, squares):
    """Planșa 3: 15 pătrate pe rând, apoi 20, apoi numai totalurile; niciodată pătrate sub 18 px."""
    t = build.timing_context([], DAY)
    row = NS(ro=NS(stage=Stage.reasoned_opinion))
    row = {"ro": row.ro, "name": "Directiva"}
    for b, k in zip(t["buckets"], sizes, strict=True):
        b["rows"], b["by_stage"] = [row] * k, []
    n = [len(b["rows"]) for b in t["buckets"]]
    t |= {"total": sum(n), **build.timing_grid(n), "legend": [(st, build.STAGE_LABEL_RO[st]) for st in build.WAFFLE_ORDER]}
    assert t["show_squares"] == squares
    html = build._env().get_template("infografic-intarziere.html").render(root="../../../", page_path=_address("intarziere"), **t)
    assert ("stadiulazi.ro/registru" in html) != squares
    assert _render_fits(tmp_path, html, real=True)


@pytest.mark.parametrize("values, first, marked", [
    ([99, 98] * 9 + [99], 2012, 1), ([99, 98] * 11, 2012, 2), ([99, 98] * 15, 2012, 4), ([188, 187] * 15, 2012, 2),
    ([188, 187] * 18, 2012, 4), ([188, 40] * 16, 2010, 3), ([99, 98] * 12, 2022, 2),
    ([80] * 9 + [130, 100, 130] + [80] * 10, 2017, 1), ([174, 121, 158] + [80] * 19, 2008, 1), ([0, 99] * 11, 2007, 2),
    ([80] * 12, 2012, 2), ([80] * 12, 2012, 3), ([0] * 72, 2012, 2),
    ([60] * 24 + [101, 102], 2031, 2)])
def test_series_board_labels_never_touch(tmp_path, values, first, marked):
    """Planșa seriei pe ani: nicio etichetă nu atinge alta sau o bară, nici cu † pe ani vecini, trei cifre, valori
    alternante ori două grafice."""
    page = tmp_path / "infografice/x/y/og.html"
    page.parent.mkdir(parents=True)
    shutil.copytree(ROOT / "static", tmp_path / "static")
    years = [{"year": 2007 + i, "n": n, "day": date(2007 + i, 12, 31)} for i, n in enumerate(values)]
    s = {"years": years, "diffs": [{"year": first + i} for i in range(marked)]}
    charts = build.serie.board_charts(s, 984, 350, 48, 12, 29, 45)
    assert len({(c["h"], c["base"], c["top"], c["ticks"][-1]["n"]) for c in charts}) == 1  # aceeași scară, și în pixeli
    if len(values) <= 40:  # fiecare an la care trimite nota este scris pe axă
        assert {p["year"] for p in s["diffs"]} <= {b["year"] for c in charts for b in c["bars"] if b["label"]}
    if len(values) <= 26:  # și fiecare valoare, pe bara ei (până în 2032)
        assert all(b["text"] == f"{b['n']}{'†' if b['mark'] else ''}" for c in charts for b in c["bars"])
    ctx = {"title": "Serie", "chart_alt": "Grafic.", "span": "2007–2042", "board": charts, "diff_board": "Graficul Comisiei arată alt număr: 53 în 2012, 54 în 2013, 55 în 2014 și 56 în 2015.",
           "s": {"now": {"year": 2043, "day": DAY, "n": 188}, "retrieved": DAY, "check": NS(source=NS(retrieved=DAY))}, "retrieved": DAY, "w": 1080, "h": 1080}
    page.write_text(build._env().get_template("infografic-serie.html").render(root="../../../", page_path="infografice/serie/", **ctx))
    from pipeline import images
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat")
        p = browser.new_page(viewport={"width": 1200, "height": 1100})
        p.goto(page.as_uri())
        assert not p.evaluate(images.OVERFLOW_JS)
        touching = p.evaluate("""() => {
          const t = [...document.querySelectorAll('.serie-svg text')].map((e) => [e.textContent, e.getBoundingClientRect(), parseFloat(getComputedStyle(e).fontSize)]);
          const bad = [];
          // Caseta textului are și spațiul de deasupra și de dedesubt: pe înălțime se compară corpul cifrelor (0,73 din mărime).
          for (let i = 0; i < t.length; i++) for (let j = 0; j < i; j++) {
            const [a, r, f] = t[i], [b, q] = t[j];
            const dy = Math.abs((r.top + r.bottom) / 2 - (q.top + q.bottom) / 2);
            if (r.left < q.right && q.left < r.right && dy < f * .73) bad.push([a, b]);
          }
          for (const [a, r, f] of t) for (const e of document.querySelectorAll('.serie-bars rect')) {
            const q = e.getBoundingClientRect(), mid = (r.top + r.bottom) / 2;
            if (q.height && r.left < q.right - 1 && q.left + 1 < r.right && mid + f * .36 > q.top + 1 && mid - f * .36 < q.bottom - 1) bad.push([a, 'bară']);
          }
          return bad;
        }""")
        browser.close()
    assert not touching


def test_squares_grid_gives_way_below_18_px():
    assert build.squares_grid(307) == {"square_cols": 45, "square_gap": 3, "show_squares": True}
    assert build.squares_grid(343)["show_squares"] and not build.squares_grid(344)["show_squares"]


@pytest.mark.parametrize("n", [307, 344])
def test_overview_and_stages_boards_have_room(tmp_path, n):
    """Planșele cu înălțime fixă, cu cifre de mărimea celor de azi, încap cu o rezervă, nemicșorate."""
    from pipeline import content
    glossary = content.load_glossary(ROOT / "content" / "glossary.yaml")
    counts = dict(zip(build.DIRECT_STAGES, (50, 92, 104, 34, 22, 4, n - 306), strict=True))
    band = [(st, build.STAGE_LABEL_RO[st], k) for st, k in counts.items()]
    ctx = {"retrieved": date(2026, 12, 20), "window": (date(2024, 1, 1), date(2031, 12, 31)), "n": n, "ro_open": n - 246, "band": band,
           "g": glossary.stages, "zones": [("future", "cu termen neîmplinit", 50), ("none", "", 196), ("open", "cu cel puțin o procedură deschisă", n - 246)]}
    board_band = [(st, build.DIRECT_SHORT[st], k) for st, k in counts.items()]
    for board, template, h in (("scurt", "infografic-scurt.html", 1080), ("stadii", "infografic-stadii.html", 1440)):
        html = build._env().get_template(template).render(root="../../../", page_path=_address(board), w=1080, h=h, board_band=board_band,
                                                          **build.squares_grid(n), **ctx)
        assert ("Grila directivelor este în fișă" in html) == (board == "scurt" and n == 344)
        assert _render_fits(tmp_path, html, real=True)


def test_render_picks_the_smallest_height_and_tells_the_sheet(tmp_path, monkeypatch):
    """images.render: înălțimea aleasă ajunge în atributele imaginii din fișă, iar o a doua randare a aceluiași folder nu schimbă nimic."""
    from pipeline import images
    ed = build.package_context([{**r, "acts": r["acts"][:1]} for r in _worst(2)], DAY, all_cases=True)
    folder = tmp_path / "infografice/pachet/x"
    folder.mkdir(parents=True)
    shutil.copytree(ROOT / "static", tmp_path / "static")
    (folder / "plansa.html").write_text(build._env().get_template("infografic-pachet.html").render(
        root="../../../", page_path="infografice/pachet/x/", **ed))
    sheet = folder / "index.html"
    sheet.write_text('<a href="plansa.png" style="aspect-ratio:1080/1350"><img src="plansa.png" width="1080" height="1350"></a>PNG · lățime 1080 px')
    monkeypatch.setattr(images, "FIXED", [])
    try:
        images.render(tmp_path)
    except sync_api.Error as e:
        if "Executable doesn't exist" not in str(e):
            raise
        pytest.skip("Chromium pentru Playwright nu este instalat")
    assert sheet.read_text() == '<a href="plansa.png" style="aspect-ratio:1080/1080"><img src="plansa.png" width="1080" height="1080"></a>PNG · lățime 1080 px'
    before = {f: f.read_bytes() for f in (folder / "plansa.html", folder / "plansa.png", sheet)}
    images.render(tmp_path)
    assert before == {f: f.read_bytes() for f in before}


def test_only_the_width_is_printed_where_the_height_is_chosen_at_render():
    """Înălțimea aleasă la randare nu intră în text: amprenta paginii, scrisă înainte, rămâne a paginii publicate."""
    from pipeline import amprenta
    src = [{"label": "EUR-Lex", "url": "https://x", "retrieved": DAY}]
    s = build.areas_sheet(build.areas_context([_area_dir("32024L0001", ["01"], Stage.not_due)], {}, DAY), src)
    html = build._env().get_template("infografic-fisa.html").render(root="../../", s=s, retrieved=DAY)
    assert "PNG · lățime 1080 px" in html
    other = html.replace("1080/1350", "1080/1620").replace('height="1350"', 'height="1620"')
    assert other != html and amprenta.fingerprint(other, ROOT, "https://x/") == amprenta.fingerprint(html, ROOT, "https://x/")


def test_timing_sheet_mentions_squares_only_when_the_board_has_them():
    src = [{"label": "EUR-Lex", "url": "https://x", "retrieved": DAY}]
    for total, show in ((1, True), (300, False), (0, True)):
        s = {**build._sheet("x", "T", "", "Afirmație.", "EUR-Lex", src, "infografice/intarziere.html", 1080, 1440, "", {}, kind="intarziere"),
             "buckets": [("Până la termen", "", 1)], "total": total, "example": None, "show_squares": show}
        html = build._env().get_template("infografic-fisa.html").render(root="../../", s=s, retrieved=DAY)
        assert ("semnul fiecărui pătrat" in html) == (total == 1)
