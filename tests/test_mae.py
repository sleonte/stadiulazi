"""Anexa lunară a MAE cu procedurile de necomunicare împotriva României (pipeline/mae.py).

Rândurile de tabel de mai jos au forma în care pdfplumber citește anexa; PDF-urile înseși nu sunt copiate aici."""

import json
import re
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from pipeline import build, mae
from pipeline.models import Case, CaseKind, Decision, Source, Stage

CONTENT = Path(__file__).parent.parent / "content" / "mae"
SOURCE = Source(label="MAE, Anexa nr. 2", url="https://www.mae.ro/node/68149", retrieved=date(2026, 11, 11))
HEADER = ["Nr.\ncrt.", "Numărul și obiectul acțiunii", "Stadiul acțiunii", "Domeniul", "Stadiul transpunerii și notificării"]


def row(no, subject, stage="Etapa I a fazei\nprecontencioase\n– punere în\nîntârziere",
        status="Transpunere totală\nToate măsurile naționale de transpunere\nau fost comunicate Comisiei."):
    return [no, subject, stage, "Energie", status]


TABLE = [
    HEADER,
    ["2024", "", "", "", ""],
    row("1.", "Cauza 2024/0127\nNeîndeplinirea obligației de comunicare a măsurilor naționale de\ntransp"
              "unere a Directivei (UE) 2023/959 de modificare a Directivei\n2003/87/CE – pentru termenul 31.12.2023",
        stage="Etapa a II-a a\nfazei"),
    # același rând, continuat pe pagina următoare
    ["", "privind ETS", "precontencioase\n– aviz motivat", "", ""],
    row("2.", "Cauza 2026/0489\nNeîndeplinirea obligației de comunicare a măsurilor naționale de transpunere a "
              "Directivei (UE) ) 2024/1203 privind protecția mediului prin intermediul dreptului penal",
        status="Transpunere parțială\nMăsurile naționale de transpunere vor fi\nadoptate."),
    row("3.", "Cauza 2026/0497\nDirectiva delegată (UE) 2025/1801 de adaptare la progresul științific și\ntehnic "
              "a anexelor I și II la Directiva (UE) 2022/1999", status="Netranspunere\nMăsurile vor fi adoptate."),
    row("4", "Cauza 2026/0655\nNeîndeplinirea obligației de comunicare a Directivei 2012/19/UE privind deșeurile"),
]


def test_parse_table_merges_page_breaks_and_reads_each_cell():
    rows = mae.parse_table(TABLE)
    assert [r.row for r in rows] == [1, 2, 3, 4]
    first = rows[0]
    assert (first.case, first.directive, first.celex) == ("INFR(2024)0127", "2023/959", "32023L0959")
    assert first.deadline == date(2023, 12, 31)
    assert first.stage_ro == "Etapa a II-a a fazei precontencioase – aviz motivat"
    assert first.stage == Stage.reasoned_opinion
    assert first.claim == "Transpunere totală"
    assert first.note_ro == "Toate măsurile naționale de transpunere au fost comunicate Comisiei."
    assert rows[1].celex == "32024L1203"  # paranteză rătăcită în "(UE) ) 2024/1203"
    assert rows[1].stage == Stage.formal_notice
    assert rows[2].directive == "2025/1801"  # "Directiva delegată": actul de modificare, nu 2022/1999
    assert rows[2].claim == "Netranspunere"
    assert rows[3].celex == "32012L0019"


@pytest.mark.parametrize("status", ["Transpunere integrală\nToate", "Transpunere totală / Transpunere parțială", ""])
def test_parse_table_rejects_a_status_outside_the_three(status):
    with pytest.raises(ValueError, match="situația nu este exact una dintre"):
        mae.parse_table([row("1.", "Cauza 2024/0127 a Directivei (UE) 2023/959", status=status)])


def test_parse_table_rejects_rows_it_cannot_read():
    with pytest.raises(ValueError, match="nicio directivă într-o formă"):
        mae.parse_table([row("1.", "Cauza 2024/0127 privind Regulamentul (UE) 2023/1")])
    with pytest.raises(ValueError, match="stadiu MAE nerecunoscut"):
        mae.parse_table([row("1.", "Cauza 2024/0127 a Directivei (UE) 2023/959", stage="Sesizarea Curții")])
    with pytest.raises(ValueError, match="rând din tabelul MAE neînțeles"):
        mae.parse_table([["Notă", "text", "", "", ""]])
    with pytest.raises(ValueError, match="celule așteptate: 5"):
        mae.parse_table([["1.", "Cauza"]])


def edition(rows, declared=None, checked=date(2026, 11, 11), day=date(2026, 9, 30)):
    return mae.MaeEdition(edition=day, title="Anexa nr. 2", declared=len(rows) if declared is None else declared,
                          source=SOURCE, sha256="0" * 64, checked=checked, rows=rows)


def test_check_holds_the_annex_to_its_own_count_and_numbering():
    rows = mae.parse_table(TABLE)
    mae.check(edition(rows))
    with pytest.raises(ValueError, match="proceduri declarate în anexă: 5,"):
        mae.check(edition(rows, declared=5))
    with pytest.raises(ValueError, match="nu sunt numerotate"):
        mae.check(edition(rows[1:]))
    twice = [rows[0], rows[1].model_copy(update={"case": rows[0].case})]
    with pytest.raises(ValueError, match="o procedură apare de două ori"):
        mae.check(edition(twice))


def case(number, decided, active=True, country="RO"):
    return Case(number=number, country=country, title="t", active=active, kind=CaseKind.non_communication,
                kind_ro="Necomunicare", decisions=[Decision(date=decided, stage=Stage.formal_notice, label_ro="PÎ")])


def test_claims_take_the_newest_edition_that_lists_the_case():
    rows = mae.parse_table(TABLE)
    old = edition(rows, day=date(2026, 7, 31))
    new = edition(rows[:1] + [rows[1].model_copy(update={"row": 2, "claim": "Transpunere totală"})], declared=2)
    index = mae.claims([new, old])
    assert index["INFR(2026)0489"][0].edition == date(2026, 9, 30)
    assert index["INFR(2026)0489"][1].claim == "Transpunere totală"
    assert index["INFR(2026)0497"][0].edition == date(2026, 7, 31)


def test_attach_quotes_the_claim_and_flags_later_decisions():
    rows = mae.parse_table(TABLE)
    index = mae.claims([edition(rows)])
    later, earlier, other = case("INFR(2024)0127", date(2026, 10, 1)), case("INFR(2026)0489", date(2026, 7, 14)), \
        case("INFR(2024)0127", date(2026, 1, 1), country="BG")
    seen: set[str] = set()
    mismatched: dict[str, str] = {}
    mae.attach([later, other], "32023L0959", index, seen, date(2026, 9, 30), mismatched)
    assert later.mae.claim == "Transpunere totală" and later.mae.decided_after
    assert later.mae.sources[0].url == SOURCE.url
    assert other.mae is None  # numai România
    mae.attach([earlier], "32024L1203", index, seen, date(2026, 9, 30), mismatched)
    assert not earlier.mae.decided_after
    assert seen == {"INFR(2024)0127", "INFR(2026)0489"} and not mismatched


def test_attach_skips_a_row_about_another_directive_and_reports_it_once():
    index = mae.claims([edition(mae.parse_table(TABLE))])
    seen: set[str] = set()
    mismatched: dict[str, str] = {}
    wrong = case("INFR(2024)0127", date(2026, 1, 1))
    mae.attach([wrong], "32099L0001", index, seen, date(2026, 9, 30), mismatched)
    assert wrong.mae is None
    lines = mae.report_lines(index, seen, mismatched)
    assert any("INFR(2024)0127 privește 2023/959" in x and "nu se arată" in x for x in lines)
    assert any("INFR(2026)0489" in x and "nu este printre procedurile directivelor urmărite" in x for x in lines)
    # Registrul încadrează aceeași procedură și la directiva corectă: atunci nu se raportează nimic despre ea.
    right = case("INFR(2024)0127", date(2026, 1, 1))
    mae.attach([right], "32023L0959", index, seen, date(2026, 9, 30), mismatched)
    assert right.mae is not None
    assert not any("INFR(2024)0127" in x for x in mae.report_lines(index, seen, mismatched))


def test_attach_accepts_the_directive_a_case_is_moved_from():
    index = mae.claims([edition(mae.parse_table(TABLE))])
    c = case("INFR(2024)0127", date(2026, 1, 1)).model_copy(update={"filed_under": "32023L0959"})
    mae.attach([c], "31999L0031", index, set(), date(2026, 9, 30), {})
    assert c.mae is not None


@pytest.mark.parametrize("subject, number", [
    ("Cauza 2026/0001 a Directivei 2013/59/Euratom de abrogare a Directivei 2003/122/CE", "2013/59"),
    ("Cauza 2026/0001 a Directivei 91/676/CEE privind nitrații", "1991/676"),
    ("Cauza 2026/0001 a Directivei de punere în aplicare (UE) 2024/5 de modificare a Directivei 2009/1/CE", "2024/5"),
])
def test_the_directive_is_the_first_one_named(subject, number):
    assert mae.parse_table([row("1.", subject)])[0].directive == number


@pytest.mark.parametrize("subject", [
    "Cauza 2026/0001 a Directivei delegate (EU) 2025/1801 de modificare a Directivei (UE) 2022/1999",
    "Cauza 2026/0001 a Directivelor (UE) 2024/1 și (UE) 2024/2",
])
def test_an_unknown_form_fails_rather_than_read_the_amended_directive(subject):
    with pytest.raises(ValueError, match="într-o formă cunoscută"):
        mae.parse_table([row("1.", subject)])


def test_parse_title_reads_the_date_title_and_stated_count():
    text = ("Anexa nr. 2 la Raportul privind reprezentarea – 30 septembrie 2026\n\n 39 de acțiuni în constatarea\n"
            "neîndeplinirii obligațiilor, care privesc necomunicarea")
    day, title, declared = mae.parse_title(text)
    assert day == date(2026, 9, 30) and declared == 39
    assert title == "Anexa nr. 2 la Raportul privind reprezentarea – 30 septembrie 2026"
    assert mae.parse_title(text.replace("39 de", "9"))[2] == 9
    with pytest.raises(ValueError):
        mae.parse_title(text.replace("septembrie", "brumărel"))
    with pytest.raises(ValueError):
        mae.parse_title("Anexa nr. 3 la Raportul privind reprezentarea – 30 septembrie 2026")


def _write(folder, day, checked, retrieved=date(2026, 11, 11)):
    e = edition(mae.parse_table(TABLE), day=day, checked=checked)
    e = e.model_copy(update={"source": SOURCE.model_copy(update={"retrieved": retrieved})})
    (folder / f"{day}.yaml").write_text(yaml.safe_dump(e.model_dump(mode="json"), allow_unicode=True))


def test_only_checked_editions_newer_than_every_unchecked_one_are_shown(tmp_path):
    today = date(2026, 11, 20)
    _write(tmp_path, date(2026, 7, 31), date(2026, 11, 12))
    _write(tmp_path, date(2026, 8, 31), None)
    _write(tmp_path, date(2026, 9, 30), date(2026, 11, 12))
    assert [e.edition for e in mae.load_editions(tmp_path, today)] == [date(2026, 9, 30)]
    _write(tmp_path, date(2026, 8, 31), date(2026, 11, 13))
    assert [e.edition for e in mae.load_editions(tmp_path, today)] == [date(2026, 9, 30), date(2026, 8, 31), date(2026, 7, 31)]
    _write(tmp_path, date(2026, 10, 31), None)  # o ediție mai nouă importată, încă neverificată: nu se arată nimic
    assert mae.load_editions(tmp_path, today) == []


@pytest.mark.parametrize("checked", [date(2026, 11, 10), date(2026, 11, 22)])
def test_checked_must_fall_between_the_import_and_today(tmp_path, checked):
    _write(tmp_path, date(2026, 9, 30), checked)
    with pytest.raises(ValueError, match="`checked` .* trebuie să fie între import"):
        mae.load_editions(tmp_path, date(2026, 11, 20))


def test_mae_summary_takes_the_newest_shown_report():
    assert build._mae_summary([]) is None
    index = mae.claims([edition(mae.parse_table(TABLE), day=date(2026, 7, 31))])
    c = case("INFR(2024)0127", date(2026, 1, 1))
    # Cea mai nouă ediție verificată (30.09) nu a atașat nimic; rezumatul nu eșuează.
    mae.attach([c], "32023L0959", index, set(), date(2026, 9, 30), {})
    report = SimpleNamespace(statuses=[SimpleNamespace(cases=[c])])
    summary = build._mae_summary([report])
    assert summary["latest"] == summary["first"] == date(2026, 7, 31)


def test_content_editions_load_and_hold(tmp_path):
    """Fiecare ediție importată se citește, își păstrează propriul număr și propria numerotare și are ca nume data ei."""
    for path in sorted(CONTENT.glob("*.yaml")):
        (tmp_path / path.name).write_text(path.read_text())
    mae.load_editions(tmp_path, date(2026, 11, 20))  # ridică o excepție la un fișier greșit
    bad = tmp_path / "2026-01-01.yaml"
    bad.write_text((CONTENT / "2026-09-30.yaml").read_text())
    with pytest.raises(ValueError, match="numele fișierului trebuie să fie"):
        mae.load_editions(tmp_path, date(2026, 11, 20))


def test_unchecked_editions_are_not_shown(tmp_path):
    text = (CONTENT / "2026-09-30.yaml").read_text()
    (tmp_path / "2026-09-30.yaml").write_text(
        "\n".join("checked: null" if line.startswith("checked:") else line for line in text.splitlines()))
    assert mae.load_editions(tmp_path, date(2026, 11, 20)) == []


def test_checked_may_be_a_day_ahead_of_the_runner(tmp_path):
    """Verificat la 21.11, ora României, cât timp runner-ul în UTC este încă la 20.11."""
    _write(tmp_path, date(2026, 9, 30), date(2026, 11, 21))
    assert len(mae.load_editions(tmp_path, date(2026, 11, 20))) == 1


def test_review_sheet_puts_each_row_next_to_its_crops_and_flags_differences():
    from pipeline import mae_sheet
    rows = mae.parse_table(TABLE)
    e = edition(rows, checked=None)
    cases = {
        "INFR(2024)0127": (["32023L0959"], {"number": "INFR(2024)0127", "decisions": [
            {"date": "2024-01-24", "stage": "formal_notice"}, {"date": "2025-05-07", "stage": "reasoned_opinion"}]}),
        "INFR(2026)0489": (["32024L1203"], {"number": "INFR(2026)0489", "decisions": [
            {"date": "2026-07-14", "stage": "reasoned_opinion"}]}),  # MAE spune punere în întârziere
        "INFR(2026)0497": (["32099L0001"], {"number": "INFR(2026)0497", "decisions": [
            {"date": "2026-07-14", "stage": "formal_notice"}]}),  # altă directivă
    }
    images = [["data:image/png;base64,AA=="], ["data:image/png;base64,AA==", "data:image/png;base64,AB=="],
              ["data:image/png;base64,AA=="], ["data:image/png;base64,AA=="]]
    page = mae_sheet.render([("content/mae/2026-09-30.yaml", e, images, "data/raw/mae/a.pdf")], cases)
    assert page.count('<article class="row"') == 4 and page.count("<img ") == 5
    assert "neverificat" in page and "checked: AAAA-LL-ZZ" in page
    assert page.count("stadiu diferit") == 1 and page.count("directivă diferită") == 1
    assert page.count("nu e printre cauzele urmărite") == 1  # INFR(2026)0655
    with pytest.raises(ValueError, match="imagini de rânduri"):
        mae_sheet.render([("x.yaml", e, images[:3], "a.pdf")], cases)


def test_review_sheet_escapes_pdf_text_and_ties_ticks_to_the_content():
    from pipeline import mae_sheet
    rows = mae.parse_table(TABLE)
    hostile = [rows[0].model_copy(update={"note_ro": '<script>alert(1)</script> "x"'})]
    page = mae_sheet.render([("a.yaml", edition(hostile, declared=1), [["data:image/png;base64,AA=="]], "a.pdf")], {})
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    other = mae_sheet.render([("a.yaml", edition(rows[:1], declared=1), [["data:image/png;base64,AA=="]], "a.pdf")], {})
    tick = re.compile(r'data-id="([^"]+)"')
    assert tick.findall(page) != tick.findall(other)  # rândul s-a schimbat: bifa lui nu se păstrează


def test_register_lookup_keeps_every_directive_a_case_is_under(tmp_path):
    from pipeline import mae_sheet
    for celex in ("32012L0019", "31994L0062"):
        (tmp_path / f"{celex}.json").write_text(json.dumps({"statuses": [{"cases": [
            {"number": "INFR(2024)2136", "country": "RO", "decisions": []}]}]}))
    assert mae_sheet.ro_cases(tmp_path)["INFR(2024)2136"][0] == ["31994L0062", "32012L0019"]


# Verificarea automată (A, B, C): `auto_checked` cu dovezile din `auto_checks`.

def proven(e, *, sha256=None, fingerprint=None, register_day=None, register=True, reading=True, transcription=True,
           reviewers=("a", "b"), auto_checked=date(2026, 11, 12)):
    """Ediția `e` cu dovezi automate; implicit valide, pentru PDF-ul și rândurile ei."""
    proof = mae.AutoChecks(
        sha256=sha256 or e.sha256, fingerprint=fingerprint or mae.fingerprint(e),
        registry=mae.RegisterCheck(passed=register, register_day=register_day or e.edition),
        reading=mae.ReadingCheck(passed=reading),
        transcription=mae.TranscriptionCheck(passed=transcription, reviewers=list(reviewers)))
    return e.model_copy(update={"auto_checked": auto_checked, "auto_checks": proof.model_dump(mode="json")})


def test_valid_automatic_proof_makes_an_edition_automatic_and_checked_wins():
    e = edition(mae.parse_table(TABLE), checked=None)
    assert mae.verification(e) is None
    assert mae.verification(proven(e)) == "auto" and mae.auto_problems(proven(e)) == []
    both = proven(e).model_copy(update={"checked": date(2026, 11, 12)})
    assert mae.verification(both) == "human"  # fără marcaj; numărată la „de un om”
    assert mae.verification(proven(e, reading=False).model_copy(update={"checked": date(2026, 11, 12)})) == "human"


@pytest.mark.parametrize(("change", "problem"), [
    ({"sha256": "1" * 64}, "alt PDF"),
    ({"fingerprint": "f" * 64}, "amprenta"),
    ({"register": False}, "(A)"),
    ({"register_day": date(2026, 9, 29)}, "mai vechi decât ediția"),
    ({"reading": False}, "(B)"),
    ({"transcription": False}, "(C) transcrierea: netrecută"),
    ({"reviewers": ("a",)}, "mai puțin de doi"),
    ({"reviewers": ("a", "a")}, "mai puțin de doi"),
    ({"reviewers": ("a", " A ")}, "mai puțin de doi"),
    ({"reviewers": ("a", "")}, "mai puțin de doi"),
    ({"register_day": date(2099, 1, 1)}, "după verificarea din 2026-11-12"),
])
def test_automatic_proof_that_does_not_hold_is_not_a_verification(change, problem):
    e = proven(edition(mae.parse_table(TABLE), checked=None), **change)
    assert mae.verification(e) is None
    assert any(problem in p for p in mae.auto_problems(e))


def test_a_row_changed_after_the_automatic_check_voids_it():
    e = proven(edition(mae.parse_table(TABLE), checked=None))
    rows = [e.rows[0].model_copy(update={"note_ro": "Altă frază."}), *e.rows[1:]]
    assert mae.verification(e.model_copy(update={"rows": rows})) is None
    assert mae.verification(e.model_copy(update={"auto_checks": None})) is None


def _write_edition(folder, e, retrieved=date(2026, 11, 11)):
    e = e.model_copy(update={"source": e.source.model_copy(update={"retrieved": retrieved})})
    (folder / f"{e.edition}.yaml").write_text(yaml.safe_dump(e.model_dump(mode="json"), allow_unicode=True))


def test_the_prefix_takes_human_and_automatic_editions_and_stops_at_neither(tmp_path, capsys):
    today, rows = date(2026, 11, 20), mae.parse_table(TABLE)
    _write_edition(tmp_path, proven(edition(rows, day=date(2026, 9, 30), checked=None)))  # automată, cea mai nouă
    _write_edition(tmp_path, edition(rows, day=date(2026, 8, 31), checked=None))  # neverificată
    _write_edition(tmp_path, edition(rows, day=date(2026, 7, 31)))  # de un om, veche
    _write_edition(tmp_path, proven(edition(rows, day=date(2026, 6, 30), checked=None)))  # automată, veche
    shown = mae.load_editions(tmp_path, today)
    assert [e.edition for e in shown] == [date(2026, 9, 30)]
    out = capsys.readouterr().out
    assert "MAE 2026-08-31: neverificată încă" in out
    assert "MAE 2026-07-31: verificată, dar așteaptă" in out and "MAE 2026-06-30: verificată, dar așteaptă" in out
    assert mae.counts(shown) == {"human": 0, "auto": 1} and mae.auto_dates(shown) == {date(2026, 9, 30)}
    # Dovezi automate care nu mai țin: cu `checked`, ediția rămâne a omului și prefixul continuă; fără, îl oprește.
    _write_edition(tmp_path, proven(edition(rows, day=date(2026, 8, 31)), reading=False))
    shown = mae.load_editions(tmp_path, today)
    assert [e.edition for e in shown] == [date(2026, 9, 30), date(2026, 8, 31), date(2026, 7, 31), date(2026, 6, 30)]
    assert mae.counts(shown) == {"human": 2, "auto": 2}
    assert "MAE 2026-08-31: verificarea automată nu mai ține ((B) a doua citire: netrecută); rămâne verificată de un om" \
        in capsys.readouterr().out
    _write_edition(tmp_path, proven(edition(rows, day=date(2026, 8, 31), checked=None), reading=False))
    assert [e.edition for e in mae.load_editions(tmp_path, today)] == [date(2026, 9, 30)]
    assert "nu mai ține ((B) a doua citire: netrecută); nu e verificată" in capsys.readouterr().out


@pytest.mark.parametrize("day", [date(2026, 11, 10), date(2026, 11, 22)])
def test_auto_checked_must_fall_between_the_import_and_today(tmp_path, day):
    _write_edition(tmp_path, proven(edition(mae.parse_table(TABLE), checked=None), auto_checked=day))
    with pytest.raises(ValueError, match="`auto_checked` .* trebuie să fie între import"):
        mae.load_editions(tmp_path, date(2026, 11, 20))


def test_an_edition_with_no_quote_still_counts():
    rows = mae.parse_table(TABLE)
    empty = proven(edition(rows[:1], declared=1, day=date(2026, 10, 31), checked=None))  # nicio cauză urmărită
    assert mae.counts([empty, edition(rows)]) == {"human": 1, "auto": 1}
    assert mae.counts([]) == {"human": 0, "auto": 0}


def _attach(editions, number="INFR(2026)0489", celex="32024L1203"):
    c = case(number, date(2026, 7, 14))
    mae.attach([c], celex, mae.claims(editions), set(), editions[0].edition, {}, mae.auto_dates(editions))
    return c.mae


def test_the_markers_follow_the_cited_edition_and_the_newer_ones():
    rows = mae.parse_table(TABLE)
    without = [r.model_copy(update={"row": i}) for i, r in enumerate((rows[0], rows[2], rows[3]), 1)]
    old_human, old_auto = edition(rows, day=date(2026, 7, 31)), proven(edition(rows, day=date(2026, 7, 31), checked=None))
    new_auto = proven(edition(without, day=date(2026, 9, 30), checked=None))
    new_human = edition(without, day=date(2026, 9, 30))
    m = _attach([new_auto, old_human])  # citat de un om, absența sprijinită pe o ediție automată: T2, nu T1
    assert (m.edition, m.auto, m.absence_auto) == (date(2026, 7, 31), False, True)
    m = _attach([new_human, old_human])  # o ediție ulterioară de un om nu aprinde T2
    assert (m.auto, m.absence_auto) == (False, False)
    m = _attach([new_human, old_auto])
    assert (m.auto, m.absence_auto) == (True, False)
    m = _attach([proven(edition(rows, checked=None))])  # citat automat din cea mai nouă ediție: T1, fără absență
    assert (m.auto, m.absence_auto, m.latest_edition) == (True, False, date(2026, 9, 30))
    both = proven(edition(rows)).model_copy(update={"checked": date(2026, 11, 12)})
    assert _attach([both]).auto is False  # `checked` are prioritate


def test_the_newest_listing_with_another_directive_quotes_nothing():
    """Cea mai nouă ediție din prefix care listează cauza o pune sub altă directivă: nu se coboară la una mai veche."""
    rows = mae.parse_table(TABLE)
    moved = [rows[0], rows[1].model_copy(update={"celex": "32099L0001", "directive": "2099/1"}), *rows[2:]]
    c = case("INFR(2026)0489", date(2026, 7, 14))
    editions = [edition(moved), edition(rows, day=date(2026, 7, 31))]
    mae.attach([c], "32024L1203", mae.claims(editions), set(), date(2026, 9, 30), {}, mae.auto_dates(editions))
    assert c.mae is None


def test_an_edition_past_the_stop_is_never_quoted(tmp_path):
    rows = mae.parse_table(TABLE)
    _write_edition(tmp_path, edition(rows[:1], declared=1, day=date(2026, 9, 30), checked=None))
    _write_edition(tmp_path, edition(rows, day=date(2026, 7, 31)))
    shown = mae.load_editions(tmp_path, date(2026, 11, 20))
    assert shown == [] and mae.claims(shown) == {}


def test_reimport_is_refused_for_an_edition_verified_either_way(tmp_path, monkeypatch):
    rows = mae.parse_table(TABLE)
    e = proven(edition(rows, checked=None))
    monkeypatch.setattr(mae, "CONTENT", tmp_path)
    monkeypatch.setattr(mae, "RAW", tmp_path / "raw")
    _write_edition(tmp_path, e)
    monkeypatch.setattr(mae, "read_pdf", lambda *a: e)
    import httpx
    monkeypatch.setattr(httpx, "get", lambda *a, **k: SimpleNamespace(content=b"%PDF", raise_for_status=lambda: None))
    monkeypatch.setattr(sys, "argv", ["mae", "https://www.mae.ro/x.pdf"])
    with pytest.raises(SystemExit, match="este deja verificat"):
        mae.main()


def test_automatically_checked_content_editions_still_hold():
    """CI: fiecare ediție din content/mae/ cu `auto_checked` are încă dovezi valide (amprenta recalculată)."""
    for path in sorted(CONTENT.glob("*.yaml")):
        e = mae.MaeEdition.model_validate(yaml.safe_load(path.read_text()))
        if e.auto_checked:
            assert mae.auto_problems(e) == [], path.name


def test_register_check_accepts_any_directive_the_case_is_under_and_no_other(tmp_path):
    """(A): rândul trece când directiva lui e una dintre încadrările cauzei (registrul sau site-ul, `filed_under`)."""
    rows = mae.parse_table(TABLE)
    decisions = [{"date": "2024-01-24", "stage": "formal_notice"}, {"date": "2025-05-07", "stage": "reasoned_opinion"}]
    (tmp_path / "32003L0087.json").write_text(json.dumps({"statuses": [{"cases": [
        {"number": "INFR(2024)0127", "country": "RO", "decisions": decisions, "filed_under": "32023L0959"}]}]}))
    e = edition(rows[:1], declared=1)
    assert mae._join_report(e, tmp_path) == []
    other = edition([rows[0].model_copy(update={"celex": "32099L0001", "directive": "2099/1"})], declared=1)
    assert any("este încadrată la 32003L0087, 32023L0959" in line for line in mae._join_report(other, tmp_path))


def test_a_digest_that_is_not_one_is_not_a_proof():
    e = edition(mae.parse_table(TABLE), checked=None).model_copy(update={"sha256": ""})
    proof = proven(e, sha256="")
    assert mae.verification(proof) is None
    assert mae.auto_problems(proof) == ["SHA-256-ul PDF-ului din ediție nu are forma unui digest"]


@pytest.mark.parametrize("missing", ["registry", "reading", "transcription"])
def test_a_missing_check_is_an_incomplete_proof_and_does_not_stop_the_run(tmp_path, capsys, missing):
    rows, today = mae.parse_table(TABLE), date(2026, 11, 20)

    def write(e):
        data = e.model_dump(mode="json")
        del data["auto_checks"][missing]
        (tmp_path / f"{e.edition}.yaml").write_text(yaml.safe_dump(data, allow_unicode=True))

    write(proven(edition(rows, day=date(2026, 9, 30))))  # cu `checked`: rămâne a omului
    write(proven(edition(rows, day=date(2026, 8, 31), checked=None)))  # fără: oprește prefixul
    _write_edition(tmp_path, edition(rows, day=date(2026, 7, 31)))
    shown = mae.load_editions(tmp_path, today)
    assert [e.edition for e in shown] == [date(2026, 9, 30)] and mae.counts(shown) == {"human": 1, "auto": 0}
    out = capsys.readouterr().out
    assert "MAE 2026-09-30: verificarea automată nu mai ține" in out and "lipsește" in out
    assert "MAE 2026-08-31: neverificată încă" in out


@pytest.mark.parametrize("damage", [
    lambda p: p["registry"].pop("register_day"),
    lambda p: p["transcription"].pop("reviewers"),
    lambda p: p.pop("fingerprint"),
    lambda p: p.update(reading="da"),
    lambda p: p.clear() or p.update(x=1),
])
def test_a_malformed_proof_only_loses_the_automatic_path(tmp_path, capsys, damage):
    """Condiția 1: o dovadă cu forma greșită nu oprește rularea; cu `checked`, ediția rămâne a omului, fără, oprește prefixul."""
    rows, today = mae.parse_table(TABLE), date(2026, 11, 20)

    def write(e):
        data = e.model_dump(mode="json")
        damage(data["auto_checks"])
        (tmp_path / f"{e.edition}.yaml").write_text(yaml.safe_dump(data, allow_unicode=True))

    write(proven(edition(rows, day=date(2026, 9, 30))))
    write(proven(edition(rows, day=date(2026, 8, 31), checked=None)))
    _write_edition(tmp_path, edition(rows, day=date(2026, 7, 31)))
    shown = mae.load_editions(tmp_path, today)
    assert [e.edition for e in shown] == [date(2026, 9, 30)] and mae.counts(shown) == {"human": 1, "auto": 0}
    out = capsys.readouterr().out
    assert "MAE 2026-09-30: verificarea automată nu mai ține (dovezile nu au forma cerută" in out
    assert "MAE 2026-08-31: neverificată încă" in out
