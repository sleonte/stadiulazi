"""A doua citire a anexei MAE, numai cu PDFium (pipeline/mae_pdfium.py).

PDF-urile MAE nu sunt în git (și mae.ro nu răspunde runner-elor GitHub), deci proba pe cele reale se face local
(`uv run python -m pipeline.mae_pdfium`). Aici, un PDF sintetic cu forma anexei, tipărit de Chromium cu fontul
Inter din static/ (aceeași geometrie pe Mac și în CI): 5 coloane cu linii, antetul numai pe prima pagină, un rând
continuat pe pagina următoare și unul complet după el, două directive într-un rând, cratime la capăt de rând,
diacritice."""

import base64
import subprocess
import sys
from datetime import date
from html import escape
from pathlib import Path

import pytest
import yaml

from pipeline import mae, mae_pdfium
from pipeline.models import Source, Stage

ROOT = Path(__file__).parent.parent
STAGE_1 = "Etapa I a fazei precontencioase – punere în întârziere"
DONE = "Transpunere totală Toate măsurile naționale de transpunere au fost comunicate Comisiei."
PART = "Transpunere parțială Măsurile naționale de transpunere vor fi adoptate până la sfârșitul anului."
SUBJECT = "Cauza {} Neîndeplinirea obligației de comunicare a măsurilor naționale de transpunere a Directivei (UE) {}"
# Celule în HTML: <br> rupe rândul de text acolo unde anexa îl rupe (cratima de la capăt de rând).
ROWS = [
    ("1.", SUBJECT.format("2024/0127", "2023/959") + " de modificare a Directivei 2003/87/CE – pentru termenul "
           "31.12.2023", "Etapa a II-<br>a a fazei pre-<br>contencioase – aviz motivat suplimentar",
     "Politici climatice", DONE),
    ("2.", SUBJECT.format("2025/0169", "2024/1711") + " de modificare a Directivelor (UE) 2018/2001 și (UE) 2019/944",
     STAGE_1, "Energie", PART),
    ("3.", SUBJECT.format("2025/0170", "2023/2413") + " privind promovarea", "Etapa I a fazei", "Energie",
     "Transpunere totală Toate"),
]
# Rândul 3 continuă pe pagina a doua, ca în anexă: acolo, un rând fără număr și fără antet deasupra; apoi rândul 4.
PAGE_2 = [
    ("", "energiei din surse regenerabile – pentru termenul 21.05.2025", "precontencioase – punere în întârziere",
     "", "măsurile naționale de transpunere au fost comunicate Comisiei."),
    ("4.", SUBJECT.format("2025/0171", "2022/2557") + " privind reziliența entităților critice", STAGE_1,
     "Afaceri interne", DONE),
]


def _html() -> str:
    font = base64.b64encode((ROOT / "static" / "inter.woff2").read_bytes()).decode()
    cell = "border:0.75pt solid #000;padding:3pt;vertical-align:top"

    def tr(cells, colspan=False):
        if colspan:
            return f"<tr><td style={cell!r} colspan=5>{escape(cells)}</td></tr>"
        return "<tr>" + "".join(f"<td style={cell!r}>{escape(c).replace('&lt;br&gt;', '<br>')}</td>"
                                for c in cells) + "</tr>"

    head = ("Nr. crt.", "Numărul și obiectul acțiunii", "Stadiul acțiunii", "Domeniul",
            "Stadiul transpunerii și notificării")
    first = tr(head) + tr("2024", colspan=True) + "".join(tr(r) for r in ROWS)
    return f"""<!doctype html><meta charset=utf-8>
<style>@font-face{{font-family:T;src:url(data:font/woff2;base64,{font}) format("woff2")}}
body{{font:10pt T;margin:0;font-feature-settings:"calt" 0,"case" 0;font-variant-ligatures:none}} table{{border-collapse:collapse;width:100%}}
td:nth-child(1){{width:6%}} td:nth-child(2){{width:44%}} td:nth-child(3){{width:14%}} td:nth-child(4){{width:11%}}
.next{{break-before:page}}</style>
<p>Anexa nr. 2 la Raportul privind reprezentarea – 30 septembrie 2026</p>
<p>4 acțiuni în constatarea neîndeplinirii obligațiilor, care privesc necomunicarea măsurilor de transpunere</p>
<table>{first}</table><table class=next>{''.join(tr(r) for r in PAGE_2)}</table>"""


@pytest.fixture(scope="module")
def synthetic(tmp_path_factory):
    sync_api = pytest.importorskip("playwright.sync_api")  # numai testele cu PDF-ul sintetic au nevoie de Chromium
    path = tmp_path_factory.mktemp("mae") / "anexa.pdf"
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat: uv run playwright install chromium")
        page = browser.new_page()
        page.set_content(_html())
        page.evaluate("document.fonts.ready")
        page.pdf(path=str(path), format="A4", landscape=True, margin={"top": "20mm", "bottom": "20mm",
                                                                       "left": "10mm", "right": "10mm"})
        browser.close()
    return path


def _first(path: Path) -> mae.MaeEdition:
    return mae.read_pdf(path, "https://www.mae.ro/x.pdf", date(2026, 12, 3))


def test_the_synthetic_annex_has_the_hard_cases(synthetic):
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(synthetic)
    pages = [" ".join(pdf[i].get_textpage().get_text_range().split()) for i in range(len(pdf))]
    pdf.close()
    assert len(pages) == 2
    assert "Nr. crt." in pages[0] and "Nr. crt." not in pages[1]  # antetul numai pe prima pagină
    _, rows = mae_pdfium.read_rows(synthetic)
    assert [r[0] for r in rows if r[0] or r[1]] == ["Nr. crt.", "2024", "1.", "2.", "3.", "", "4."]


def test_the_pdfium_reading_matches_pdfplumber_on_the_synthetic_annex(synthetic):
    second = mae_pdfium.read_pdf(synthetic)
    assert second.edition == date(2026, 9, 30) and second.declared == 4
    assert [(r.row, r.case, r.directive, r.deadline, r.claim, r.stage) for r in second.rows] == [
        (1, "INFR(2024)0127", "2023/959", date(2023, 12, 31), "Transpunere totală", Stage.reasoned_opinion),
        (2, "INFR(2025)0169", "2024/1711", None, "Transpunere parțială", Stage.formal_notice),
        (3, "INFR(2025)0170", "2023/2413", date(2025, 5, 21), "Transpunere totală", Stage.formal_notice),
        (4, "INFR(2025)0171", "2022/2557", None, "Transpunere totală", Stage.formal_notice),
    ]
    assert second.rows[0].stage_ro == "Etapa a II- a a fazei pre- contencioase – aviz motivat suplimentar"
    assert second.rows[1].note_ro == PART.removeprefix("Transpunere parțială ")
    assert second.rows[2].stage_ro == STAGE_1 and second.rows[2].note_ro == DONE.removeprefix("Transpunere totală ")
    assert mae_pdfium.compare(_first(synthetic), second) == []


def _without(monkeypatch, which):
    """Scoate liniile cerute (`which(pagina, xs, ys)`) din citirea PDFium."""
    rulings, pages = mae_pdfium._rulings, []

    def patched(page):
        pages.append(page)
        return which(len(pages), *rulings(page))

    monkeypatch.setattr(mae_pdfium, "_rulings", patched)
    return pages


def test_a_page_without_lines_borrows_the_first_page_columns(synthetic, monkeypatch):
    pages = _without(monkeypatch, lambda n, xs, ys: (xs, ys) if n == 1 else ([], []))
    second = mae_pdfium.read_pdf(synthetic)
    assert len(pages) == 2
    assert mae_pdfium.compare(_first(synthetic), second) == []


def test_a_first_page_without_horizontal_lines_takes_its_rows_from_the_first_column(synthetic, monkeypatch):
    _without(monkeypatch, lambda n, xs, ys: (xs, []) if n == 1 else (xs, ys))
    assert mae_pdfium.compare(_first(synthetic), mae_pdfium.read_pdf(synthetic)) == []


XS = [0.0, 50.0, 100.0, 150.0, 200.0, 250.0]


def test_a_character_cut_by_a_limit_of_a_page_without_lines_is_incomplete():
    one = ("1", 10, 100, 15, 110)
    for cut in [("A", 48, 100, 53, 110), ("A", 248, 100, 254, 110)]:  # o limită interioară, marginea dreaptă
        with pytest.raises(mae_pdfium.Incomplete):
            mae_pdfium._cells([one, cut], XS, mae_pdfium._bands([one, cut], XS, 200.0), strict=True)
    assert mae_pdfium._cells([one], XS, mae_pdfium._bands([one], XS, 200.0), strict=True)[1][0] == "1"


def test_spaces_follow_the_pdf_and_the_geometry():
    def chars(*items):
        return [(ch, left, 100, left + 5, 110) if ch else ("", left, 100, left, 110) for ch, left in items]

    assert mae_pdfium._text(chars(("a", 0), (" ", 5), ("b", 8))) == "a b"  # spațiu scris în PDF
    assert mae_pdfium._text(chars(("a", 0), ("", 5), ("b", 5))) == "ab"  # adăugat de PDFium între litere lipite
    assert mae_pdfium._text(chars(("a", 0), ("", 5), ("b", 8))) == "a b"  # adăugat, cu gol între litere
    assert mae_pdfium._text([("a", 80, 100, 85, 110), ("b", 0, 85, 5, 95)]) == "a b"  # alt rând de text


def test_the_pdfium_reading_never_loads_pdfplumber(synthetic):
    code = ("import sys; sys.modules['pdfplumber'] = sys.modules['pdfminer'] = None\n"
            "from pathlib import Path; from pipeline import mae_pdfium\n"
            f"print(len(mae_pdfium.read_pdf(Path({str(synthetic)!r})).rows))")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,  # noqa: S603
                          check=False)  # codul de mai sus, cu interpretorul testelor
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "4"


def _store(edition: mae.MaeEdition, folder: Path) -> None:
    folder.mkdir(exist_ok=True)
    (folder / f"{edition.edition}.yaml").write_text(yaml.safe_dump(edition.model_dump(mode="json"), allow_unicode=True))


def test_main_compares_every_pdf_and_every_edition(synthetic, tmp_path, capsys):
    raw, content = tmp_path / "raw", tmp_path / "content"
    raw.mkdir()
    (raw / "b.pdf").write_bytes(synthetic.read_bytes())
    _store(_first(synthetic), content)
    assert mae_pdfium.main([str(raw), str(content)]) == 0
    assert "total: rânduri identice: 4/4" in capsys.readouterr().out
    (raw / "a.pdf").write_bytes(b"%PDF-1.4 stricat")  # primul, alfabetic: nu oprește verificarea celorlalte
    assert mae_pdfium.main([str(raw), str(content)]) == 1
    out = capsys.readouterr().out
    assert "a.pdf: niciun YAML" in out and "2026-09-30 (b.pdf): rânduri identice: 4/4" in out
    (raw / "a.pdf").unlink()
    (raw / "b.pdf").unlink()  # o ediție fără PDF nu trece în tăcere
    assert mae_pdfium.main([str(raw), str(content)]) == 1
    assert "PDF-ul ediției" in capsys.readouterr().out
    assert mae_pdfium.main([str(raw), str(tmp_path / "gol")]) == 1


def test_a_broken_pdf_known_to_an_edition_is_incomplete_not_a_crash(synthetic, tmp_path, capsys):
    raw, content = tmp_path / "raw", tmp_path / "content"
    raw.mkdir()
    broken = b"%PDF-1.4 stricat"
    (raw / "a.pdf").write_bytes(broken)
    (raw / "b.pdf").write_bytes(synthetic.read_bytes())
    edition = _first(synthetic)
    _store(edition, content)
    _store(edition.model_copy(update={"edition": date(2026, 8, 31), "sha256": mae_pdfium.hashlib.sha256(broken)
                                      .hexdigest()}), content)
    assert mae_pdfium.main([str(raw), str(content)]) == 1
    out = capsys.readouterr().out
    assert "2026-08-31 (a.pdf): citire neîncheiată" in out and "(b.pdf): rânduri identice: 4/4" in out
    assert "total: rânduri identice: 4/8" in out


def test_editions_sharing_a_pdf_are_all_compared_and_a_copy_is_counted_once(synthetic, tmp_path, capsys):
    raw, content = tmp_path / "raw", tmp_path / "content"
    raw.mkdir()
    (raw / "a.pdf").write_bytes(synthetic.read_bytes())
    (raw / "b.pdf").write_bytes(synthetic.read_bytes())
    edition = _first(synthetic)
    _store(edition, content)
    _store(edition.model_copy(update={"edition": date(2026, 8, 31)}), content)  # alt YAML, același PDF
    assert mae_pdfium.main([str(raw), str(content)]) == 1
    out = capsys.readouterr().out
    assert "2026-08-31 (a.pdf): rânduri identice: 4/4" in out and "2026-09-30 (a.pdf): rânduri identice: 4/4" in out
    assert "b.pdf: același conținut ca a.pdf" in out and "total: rânduri identice: 8/8" in out


def test_a_pdf_that_disappears_while_read_does_not_stop_the_others(synthetic, tmp_path, monkeypatch, capsys):
    raw, content = tmp_path / "raw", tmp_path / "content"
    raw.mkdir()
    first = (raw / "a.pdf")
    first.write_bytes(synthetic.read_bytes() + b"\n%")  # alt SHA-256, același conținut citit
    (raw / "b.pdf").write_bytes(synthetic.read_bytes())
    edition = _first(synthetic)
    _store(edition, content)
    _store(edition.model_copy(update={"edition": date(2026, 8, 31), "sha256": mae_pdfium.hashlib.sha256(
        first.read_bytes()).hexdigest()}), content)
    read = mae_pdfium.read_pdf

    def vanishing(path):
        if path.name == "a.pdf":
            raise FileNotFoundError(path)
        return read(path)

    monkeypatch.setattr(mae_pdfium, "read_pdf", vanishing)
    assert mae_pdfium.main([str(raw), str(content)]) == 1
    out = capsys.readouterr().out
    assert "2026-08-31 (a.pdf): citire neîncheiată" in out and "(b.pdf): rânduri identice: 4/4" in out
    assert "total: rânduri identice: 4/8" in out


def _edition(**row) -> mae.MaeEdition:
    base = dict(row=1, case="INFR(2024)0127", directive="2023/959", celex="32023L0959", deadline=None,
                stage_ro="Etapa a II-a a fazei precontencioase – aviz motivat", stage=Stage.reasoned_opinion,
                claim="Transpunere totală", note_ro="Toate măsurile naționale de transpunere au fost comunicate.")
    source = Source(label="MAE", url="https://www.mae.ro/", retrieved=date(2026, 12, 3))
    return mae.MaeEdition(edition=date(2026, 9, 30), title="t", declared=1, source=source, sha256="0",
                          rows=[mae.MaeRow(**(base | row))])


def test_compare_ignores_only_the_normalized_forms():
    a = _edition()
    b = _edition(stage_ro="Etapa a II‑a a  fazei precontencioase — aviz motivat",
                 note_ro="Toate măsurile naţionale de transpunere au fost comunicate.")
    assert mae_pdfium.compare(a, b) == []
    c = _edition(note_ro="Toate măsurile naționale de transpunere au fost comunicaté.")
    assert mae_pdfium.compare(a, c) == [("2026-09-30", 1, "note_ro", a.rows[0].note_ro, c.rows[0].note_ro)]
    assert mae_pdfium.compare(a, _edition(deadline=date(2023, 12, 31)))[0][2] == "deadline"
    assert mae_pdfium.compare(a, _edition(note_ro="Toate măsurile naționale de transpunere au fostcomunicate."))
    assert [d[2] for d in mae_pdfium.compare(a, _edition(stage=Stage.formal_notice))] == ["stage"]
    assert [d[2] for d in mae_pdfium.compare(a, a.model_copy(update={"title": "Titlu greșit"}))] == ["title"]
    label = a.model_copy(update={"source": a.source.model_copy(update={"label": "Alt raport"})})
    assert [d[2] for d in mae_pdfium.compare(a, label)] == ["source.label"]


def test_identical_counts_rows_even_when_the_edition_differs():
    a, b = _edition(), _edition()
    b = b.model_copy(update={"edition": date(2026, 8, 31)})
    assert [d[2] for d in mae_pdfium.compare(a, b)] == ["edition"] and mae_pdfium.identical(a, b) == 1


def test_a_wrong_row_number_spoils_only_its_own_pair():
    a = _edition()
    a = a.model_copy(update={"rows": [a.rows[0], a.rows[0].model_copy(update={"row": 2, "case": "INFR(2024)0128"})]})
    b = a.model_copy(update={"rows": [a.rows[0], a.rows[1].model_copy(update={"row": 1})]})
    assert [(d[1], d[2]) for d in mae_pdfium.compare(a, b)] == [(2, "row")]
    assert mae_pdfium.identical(a, b) == 1
