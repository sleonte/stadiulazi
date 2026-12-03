"""A doua citire a unei ediții MAE (Anexa 2), numai cu PDFium, și comparația ei cu prima.

Importul (pipeline/mae.py) citește tabelul cu pdfplumber, construit pe pdfminer.six. Citirea de aici nu
folosește nimic din ele, nici pentru text, nici pentru geometrie: caracterele, cu pozițiile lor, și liniile
tabelului vin din PDFium (pypdfium2). Celulele se formează din liniile tabelului: coloanele din liniile
verticale, rândurile tabelului din cele orizontale, de pe fiecare pagină. Antetul tabelului apare numai pe
prima pagină; acolo se verifică și că el stă în coloanele găsite. O pagină fără linii verticale primește
coloanele primei pagini; o pagină fără linii orizontale își ia rândurile din prima coloană (un număr de rând,
un an sau antetul încep un rând al tabelului). În ambele cazuri, niciun caracter nu are voie să fie tăiat de o
limită, altfel citirea e neîncheiată (`Incomplete`). Anul stă, ca în anexele de până acum, în prima coloană;
un an centrat pe toată lățimea tabelului ar da o citire neîncheiată sau o diferență, nu o citire greșită.
Celulele merg apoi la aceleași reguli ca la import (`mae.parse_table`): independența e în extragere și
geometrie, nu în interpretarea textului.

    uv run python -m pipeline.mae_pdfium

compară fiecare PDF din data/raw/mae/ cu ediția lui din content/mae/ și iese cu 1 la orice diferență, citire
neîncheiată, PDF fără ediție sau ediție fără PDF.
"""

import hashlib
import re
import sys
import unicodedata
from pathlib import Path

import yaml

from . import mae

LINE = 3.0  # cât de subțire e o linie a tabelului, în puncte
SAME = 1.5  # două linii mai apropiate decât atât sunt una singură
COLUMNS = 5
HEADER = ("Nr.", "Numărul și obiectul acțiunii", "Stadiul acțiunii", "Domeniul", "Stadiul transpunerii")
# Ce poate sta la începutul unui rând al tabelului, în prima coloană: numărul rândului, anul, antetul.
ROW_START = re.compile(r"\d+\.?|20\d\d|Nr\..*")
HYPHEN = "￾"  # PDFium pune acest caracter în locul cratimei de la capăt de rând


class Incomplete(Exception):
    """Citirea PDFium nu s-a putut încheia (o pagină fără geometrie sigură); nu înseamnă o diferență."""


def _merge(values: list[float]) -> list[float]:
    out: list[float] = []
    for v in sorted(values):
        if not out or v - out[-1] > SAME:
            out.append(v)
    return out


def _rulings(page) -> tuple[list[float], list[float]]:
    """Pozițiile liniilor verticale (x) și orizontale (y) ale tabelului de pe o pagină."""
    import pypdfium2.raw as raw

    xs, ys = [], []
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_PATH]):
        left, bottom, right, top = obj.get_bounds()
        if right - left < LINE and top - bottom > LINE:
            xs.append((left + right) / 2)
        elif top - bottom < LINE and right - left > LINE:
            ys.append((bottom + top) / 2)
    return _merge(xs), _merge(ys)


def _chars(page) -> list[tuple[str, float, float, float, float]]:
    """Caracterele paginii, în ordinea textului, cu dreptunghiul lor larg (stânga, jos, dreapta, sus; după lățimea
    de avans a literei, nu după cerneală). Spațiile și sfârșiturile de rând pe care PDFium le adaugă singur
    (`FPDFText_IsGenerated`) vin ca șir gol: `_text` decide după geometrie dacă despart cuvinte. Cratima de la
    capăt de rând, pe care PDFium o dă ca U+FFFE, rămâne cratimă, cum o citește și importul."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    text = page.get_textpage()
    out: list[tuple[str, float, float, float, float]] = []
    for i in range(text.count_chars()):
        ch = text.get_text_range(i, 1)
        generated = raw.FPDFText_IsGenerated(text.raw, i) == 1
        if ch == HYPHEN or raw.FPDFText_IsHyphen(text.raw, i) == 1:
            ch, generated = "-", False
        elif generated:
            ch = ""
        try:
            box = text.get_charbox(i, loose=True)
        except pdfium.PdfiumError:  # unele caractere adăugate de PDFium nu au dreptunghi: stau unde a fost cel dinainte
            if not generated or not out:
                raise
            box = out[-1][1:]
        out.append((ch, *box))
    return out


def _text(chars) -> str:
    """Textul unei celule. Un spațiu scris în PDF desparte mereu; unul adăugat de PDFium desparte numai dacă literele
    din jur nu stau lipite pe același rând de text; fără niciunul, desparte trecerea la alt rând sau un gol mai
    mare decât un sfert din înălțimea literelor."""
    out: list[str] = []
    prev = None
    pending = None  # "scris" sau "adăugat": spațiul dintre litera de dinainte și următoarea
    for ch, left, bottom, right, top in chars:
        if not ch.strip():
            pending = "scris" if ch else (pending or "adăugat")
            continue
        if prev is not None:
            p_bottom, p_right, p_top = prev
            height = max(top - bottom, p_top - p_bottom, 1.0)
            # Alt rând de text: mijlocul literei mai jos sau mai sus cu peste 0,6 din înălțime, sau înapoi spre
            # stânga cu mai mult decât o literă (o pereche ca „fi” se poate suprapune puțin).
            other_line = left < p_right - height or abs((bottom + top) - (p_bottom + p_top)) / 2 > 0.6 * height
            gap = left - p_right
            if (pending == "scris" or (pending == "adăugat" and (other_line or gap > 0.15 * height))
                    or other_line or gap > 0.25 * height):
                out.append(" ")
        out.append(ch)
        prev, pending = (bottom, right, top), None
    return mae._cell("".join(out))


def _index(bounds: list[float], v: float) -> int | None:
    for i in range(len(bounds) - 1):
        if bounds[i] <= v < bounds[i + 1]:
            return i
    return None


def _cells(chars, xs: list[float], ys: list[float], strict: bool) -> list[list[str]]:
    """Textul fiecărei celule, rând cu rând de sus în jos. `strict` (pentru o pagină fără linii) cere ca niciun
    caracter vizibil să nu fie tăiat de o limită de coloană sau de rând, inclusiv de marginile tabelului."""
    bands = sorted(ys)
    grid: dict[tuple[int, int], list] = {}
    for ch, left, bottom, right, top in chars:
        if strict and ch.strip():
            inside = bands[0] < top and bottom < bands[-1] and xs[0] < right and left < xs[-1]
            if inside and (any(left + 0.2 < x < right - 0.2 for x in xs)
                           or any(bottom + 0.2 < y < top - 0.2 for y in bands)):
                raise Incomplete(f"caracterul {ch!r} de la x={left:.1f}, y={bottom:.1f} e tăiat de o limită "
                                 f"a tabelului")
        col, band = _index(xs, (left + right) / 2), _index(bands, (bottom + top) / 2)
        if col is None or band is None:
            continue
        grid.setdefault((band, col), []).append((ch, left, bottom, right, top))
    rows = []
    for band in reversed(range(len(bands) - 1)):  # de sus în jos: y crește în sus
        rows.append([_text(grid.get((band, col), [])) for col in range(COLUMNS)])
    return rows


def _bands(chars, xs: list[float], height: float, first: bool = False) -> list[float]:
    """Limitele rândurilor pe o pagină fără linii orizontale. Fiecare rând de text din prima coloană care începe
    cu un număr de rând, un an sau antetul începe un rând al tabelului; deasupra primului stă continuarea
    rândului de pe pagina dinainte. Pe prima pagină, tabelul începe la antet: titlul de deasupra rămâne afară."""
    lines: list[list] = []  # [mijlocul primului caracter, cel mai înalt vârf, textul] pentru fiecare rând de text
    for ch, left, bottom, right, top in chars:
        if ch.strip() and _index(xs, (left + right) / 2) == 0:
            middle = (bottom + top) / 2
            line = next((x for x in lines if abs(middle - x[0]) < 4), None)
            if line is None:
                lines.append([middle, top, ch])
            else:
                line[1], line[2] = max(line[1], top), line[2] + ch
    starts = [top + 1 for _, top, text in lines if ROW_START.fullmatch(text)]
    if first:
        header = [top + 1 for _, top, text in lines if text.startswith("Nr.")]
        if not header:
            raise Incomplete("antetul tabelului nu e în prima coloană")
        height = header[0]
        starts = [y for y in starts if y <= height]
    return sorted({0.0, height, *starts})


def read_rows(path: Path) -> tuple[str, list[list[str]]]:
    """Textul primei pagini și rândurile tabelului (câte 5 celule), citite numai cu PDFium."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(path)
    try:
        first_text = pdf[0].get_textpage().get_text_range()
        first_xs: list[float] | None = None
        rows: list[list[str]] = []
        for number in range(len(pdf)):
            page = pdf[number]
            chars = _chars(page)
            xs, ys = _rulings(page)
            strict = False
            if not xs and first_xs is not None:  # pagină fără linii verticale: coloanele primei pagini
                xs, strict = first_xs, True
            if len(xs) != COLUMNS + 1:
                raise Incomplete(f"{path.name}, pagina {number + 1}: linii verticale: {len(xs)}, "
                                 f"așteptate: {COLUMNS + 1}")
            try:
                if len(ys) < 2:  # pagină fără linii orizontale: rândurile din prima coloană
                    ys, strict = _bands(chars, xs, page.get_size()[1], first=first_xs is None), True
                page_rows = _cells(chars, xs, ys, strict)
            except Incomplete as e:
                raise Incomplete(f"{path.name}, pagina {number + 1}: {e}") from None
            if first_xs is None:
                first_xs = xs
                header = next((r for r in page_rows if r[0].startswith("Nr.")), None)
                if header is None or any(not normalize(c).startswith(h) for c, h in zip(header, HEADER)):
                    raise Incomplete(f"{path.name}: antetul tabelului nu stă în coloanele găsite: {header!r}")
            rows.extend(page_rows)
        return first_text, rows
    finally:
        pdf.close()


def read_pdf(path: Path) -> mae.MaeEdition:
    """Ediția citită numai cu PDFium; sursa și data preluării nu țin de PDF și se iau de la import."""
    from datetime import date

    from .models import Source

    text, rows = read_rows(path)
    day, title, declared = mae.parse_title(text)
    return mae.MaeEdition(
        edition=day, title=title, declared=declared,
        source=Source(label=f"MAE, {title}", url="https://www.mae.ro/", retrieved=date(2000, 1, 1)),
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(), rows=mae.parse_table(rows),
    )


DASHES = str.maketrans({"‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "−": "-",
                        "ş": "ș", "Ş": "Ș", "ţ": "ț", "Ţ": "Ț"})
FIELDS = ("row", "case", "directive", "celex", "deadline", "stage_ro", "stage", "claim", "note_ro")


def normalize(value) -> str:
    """Forma comparată (un enum, ca `stage`, după valoarea lui): NFKC, ș/ț cu virgulă, toate cratimele și liniuțele ca „-”, spațiile comprimate."""
    value = getattr(value, "value", value)
    text = unicodedata.normalize("NFKC", "" if value is None else str(value)).translate(DASHES)
    return " ".join(text.split())


def compare(a: mae.MaeEdition, b: mae.MaeEdition) -> list[tuple[str, int | None, str, str, str]]:
    """Diferențele dintre două citiri ale aceleiași ediții: (ediția, rândul sau None, câmpul, a, b)."""
    out = []
    name = str(a.edition)
    for field, va, vb in [("edition", a.edition, b.edition), ("title", a.title, b.title),
                          ("declared", a.declared, b.declared), ("source.label", a.source.label, b.source.label)]:
        if normalize(va) != normalize(vb):
            out.append((name, None, field, str(va), str(vb)))
    if len(a.rows) != len(b.rows):
        out.append((name, None, "rânduri", str(len(a.rows)), str(len(b.rows))))
    for ra, rb in zip(a.rows, b.rows):
        for field in FIELDS:
            va, vb = getattr(ra, field), getattr(rb, field)
            if normalize(va) != normalize(vb):
                out.append((name, ra.row, field, "" if va is None else str(va), "" if vb is None else str(vb)))
    return out


def identical(a: mae.MaeEdition, b: mae.MaeEdition) -> int:
    """Câte perechi de rânduri, luate după poziție, nu diferă în niciun câmp (un număr de rând greșit strică
    numai perechea lui)."""
    return sum(all(normalize(getattr(ra, f)) == normalize(getattr(rb, f)) for f in FIELDS)
               for ra, rb in zip(a.rows, b.rows))


def main(argv: list[str] | None = None) -> int:
    raw_dir = Path(argv[0]) if argv else mae.RAW
    content = Path(argv[1]) if argv and len(argv) > 1 else mae.CONTENT
    imported: dict[str, list[mae.MaeEdition]] = {}  # SHA-256 -> edițiile care spun că vin din acel PDF
    for path in sorted(content.glob("*.yaml")):
        edition = mae.MaeEdition(**yaml.safe_load(path.read_text()))
        imported.setdefault(edition.sha256, []).append(edition)
    failed = False
    same = total = 0
    seen: dict[str, str] = {}  # SHA-256 -> primul PDF cu acest conținut
    for pdf in sorted(raw_dir.glob("*.pdf")):
        try:
            digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
        except OSError as e:
            print(f"{pdf.name}: nu se poate citi: {e}")
            failed = True
            continue
        if digest not in imported:
            print(f"{pdf.name}: niciun YAML din {content} nu are SHA-256-ul acestui PDF")
            failed = True
            continue
        if digest in seen:  # o copie: edițiile ei sunt deja numărate
            print(f"{pdf.name}: același conținut ca {seen[digest]}; nu se mai compară")
            continue
        seen[digest] = pdf.name
        editions = imported[digest]
        total += sum(len(e.rows) for e in editions)
        try:
            second = read_pdf(pdf)
        except (Incomplete, ValueError, OSError, RuntimeError) as e:  # RuntimeError: și PdfiumError
            for first in editions:
                print(f"{first.edition} ({pdf.name}): citire neîncheiată: {type(e).__name__}: {e}")
            failed = True
            continue
        for first in editions:
            diffs = compare(first, second)
            ok = identical(first, second)
            same += ok
            print(f"{first.edition} ({pdf.name}): rânduri identice: {ok}/{len(first.rows)}")
            for _, row, field, va, vb in diffs:
                print(f"  rândul {row if row is not None else '-'}, {field}:\n    import: {va!r}\n    PDFium: {vb!r}")
            failed = failed or bool(diffs)
    for digest, editions in imported.items():
        if digest not in seen:
            for edition in editions:
                print(f"{edition.edition}: PDF-ul ediției (SHA-256 {digest[:12]}…) nu e în {raw_dir}")
                total += len(edition.rows)
            failed = True
    if not imported:
        print(f"nicio ediție în {content}")
        failed = True
    print(f"total: rânduri identice: {same}/{total}")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
