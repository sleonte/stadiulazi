"""Ce raportează Ministerul Afacerilor Externe (MAE) despre procedurile de necomunicare deschise ale României.

În fiecare lună, MAE publică "Anexa nr. 2 la Raportul privind reprezentarea": procedurile de necomunicare
ale Comisiei împotriva României aflate încă înaintea oricărei sesizări a Curții, fiecare cu situația dată
de MAE însuși ("Transpunere totală", "Transpunere parțială", "Netranspunere") și o frază despre notificare.
Este raportarea Guvernului, nu evaluarea Comisiei; site-ul o citează, atribuită și datată, lângă stadiul
Comisiei, iar ea nu influențează niciodată stadiul (decizia proprietarului din 2026-11-11: un pilot cu
importuri verificate).

Importul, rulat de mână o dată pentru fiecare ediție (are nevoie de dependențele de dezvoltare):

    uv run python -m pipeline.mae <adresa PDF-ului Anexei 2>

Descarcă PDF-ul, îi citește tabelul, îl verifică, păstrează PDF-ul în data/raw/mae/ (numai local: nici în
git, nici în arhiva R2; YAML-ul îi înregistrează adresa și SHA-256) și scrie content/mae/<data ediției>.yaml
cu `checked: null`. Un om compară fiecare rând cu PDF-ul și pune în `checked` data aceea. Site-ul arată o
ediție verificată numai când fiecare ediție importată mai nouă este și ea verificată, ca o raportare să nu
fie niciodată mai veche decât un raport pe care îl avem, iar „nu mai figurează” să fie adevărat pentru
fiecare raport de după ea. Se importă fiecare ediție pe care o publică MAE, de la cea mai nouă. Rularea
zilnică nu preia niciodată nimic de la MAE.
"""

import argparse
import hashlib
import re
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from .models import MaeClaim, Source, Stage

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "mae"
CONTENT = ROOT / "content" / "mae"
PAGE = "https://www.mae.ro/node/68149"

CLAIMS = ("Transpunere totală", "Transpunere parțială", "Netranspunere")
MONTHS_RO = {m: i for i, m in enumerate(
    ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie",
     "octombrie", "noiembrie", "decembrie"], start=1)}
TITLE = re.compile(r"Anexa nr\.\s*2 la Raportul privind reprezentarea\s*[–-]\s*(\d{1,2})\s+([a-zăâîșțş]+)\s+(\d{4})")
DECLARED = re.compile(r"(\d+)\s+(?:de\s+)?acțiuni în constatarea neîndeplinirii obligațiilor")
CASE = re.compile(r"Cauza\s+(\d{4})/(\d{4})\b")
ROW_NO = re.compile(r"(\d+)\.?")
# Directiva la care se referă o procedură: prima pe care o numește obiectul procedurii, citită acolo unde
# stă primul cuvânt "Directiv..."; orice altă formă în acel loc eșuează, în loc să citească mai departe
# până la actul pe care îl modifică. "Directivei (UE) 2023/959", "Directiva delegată (UE) 2025/1801",
# "Directivei 2012/19/UE", "Directivei 2013/59/Euratom"; apare și o paranteză rătăcită ("(UE) ) 2024/1203").
FIRST_DIRECTIVE = re.compile(r"\bDirectiv\w*")
DIRECTIVE = re.compile(
    r"Directiv(?:ei|a)\s+(?:delegat[ăe]\s+|de punere în aplicare\s+)?"
    r"(?:\(UE\)[\s)]*(\d{4})/(\d+)|(\d{2,4})/(\d+)/(?:UE|CE|CEE|Euratom))")
DEADLINE = re.compile(r"pentru termenul\s+(\d{2})\.(\d{2})\.(\d{4})")


class MaeRow(BaseModel):
    row: int
    case: str  # numărul cauzei dat de Comisie, INFR(2024)0127
    directive: str  # 2023/959
    celex: str  # 32023L0959
    deadline: date | None = None  # "pentru termenul 31.12.2023", când procedura privește unul dintre mai multe
    stage_ro: str = Field(min_length=1)  # formularea MAE pentru stadiul Comisiei
    stage: Stage  # același, convertit; numai pentru verificarea față de registru
    claim: str  # una dintre CLAIMS
    note_ro: str = ""  # fraza de după raportare


class MaeEdition(BaseModel):
    edition: date  # data de referință a raportului ("30 septembrie 2026")
    title: str
    declared: int  # "39 de acțiuni": numărul declarat în anexă
    source: Source
    page: str = PAGE
    sha256: str
    checked: date | None = None  # când un om a comparat fiecare rând cu PDF-ul
    rows: list[MaeRow]


def _cell(x: str | None) -> str:
    return " ".join((x or "").split())


def _celex(m: re.Match) -> tuple[str, str]:
    year, num = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
    if len(year) == 2:
        year = "19" + year
    return f"{year}/{int(num)}", f"3{year}L{int(num):04d}"


def _stage(text: str) -> Stage:
    t = text.lower()
    if "aviz motivat" in t:
        return Stage.reasoned_opinion
    if "punere în întârziere" in t:
        return Stage.formal_notice
    raise ValueError(f"stadiu MAE nerecunoscut: {text!r}")


def parse_table(rows: list[list[str | None]]) -> list[MaeRow]:
    """Rândurile tabelului din anexă (așa cum le citește pdfplumber), transformate în rânduri verificate.

    Un rând tăiat de un sfârșit de pagină vine ca două: al doilea nu are număr de rând și îl continuă
    pe primul, celulă cu celulă. Titlurile de an ("2024") și rândul de antet sunt sărite.
    """
    merged: list[list[str]] = []
    for raw in rows:
        if len(raw) != 5:
            raise ValueError(f"rând din tabelul MAE (celule așteptate: 5, primite: {len(raw)}): {raw!r}")
        cells = [_cell(c) for c in raw]
        first = cells[0]
        if first.startswith("Nr.") or (re.fullmatch(r"20\d\d", first) and not any(cells[1:])):
            continue
        if ROW_NO.fullmatch(first) and cells[1].startswith("Cauza"):
            merged.append(cells)
        elif not first and merged:
            merged[-1] = [_cell(f"{a} {b}") for a, b in zip(merged[-1], cells)]
        elif not any(cells):
            continue
        else:
            raise ValueError(f"rând din tabelul MAE neînțeles: {cells!r}")

    out = []
    for cells in merged:
        no, subject, stage_ro, _area, status = cells
        case = CASE.match(subject)
        if not case:
            raise ValueError(f"MAE, rândul {no}: niciun număr de cauză: {subject[:80]!r}")
        first = FIRST_DIRECTIVE.search(subject)
        directive = DIRECTIVE.match(subject, first.start()) if first else None
        if not directive:
            raise ValueError(f"MAE, rândul {no}: nicio directivă într-o formă cunoscută în {subject[:120]!r}")
        claim = next((c for c in CLAIMS if status.startswith(c)), None)
        if claim is None or sum(c in status for c in CLAIMS) != 1:
            raise ValueError(f"MAE, rândul {no}: situația nu este exact una dintre {CLAIMS}: {status!r}")
        deadline = DEADLINE.search(subject)
        number, celex = _celex(directive)
        out.append(MaeRow(
            row=int(no.rstrip(".")), case=f"INFR({case.group(1)}){case.group(2)}", directive=number, celex=celex,
            deadline=date(int(deadline.group(3)), int(deadline.group(2)), int(deadline.group(1))) if deadline else None,
            stage_ro=stage_ro, stage=_stage(stage_ro), claim=claim, note_ro=status[len(claim):].strip(),
        ))
    return out


def check(edition: MaeEdition) -> None:
    """Ce declară anexa despre ea însăși trebuie să fie adevărat: numărul ei de proceduri, rânduri
    numerotate 1..N, un rând pe procedură."""
    numbers = [r.row for r in edition.rows]
    if numbers != list(range(1, len(numbers) + 1)):
        raise ValueError(f"MAE {edition.edition}: rândurile nu sunt numerotate 1..{len(numbers)}: {numbers}")
    if len(edition.rows) != edition.declared:
        raise ValueError(f"MAE {edition.edition}: proceduri declarate în anexă: {edition.declared}, în tabel: {len(edition.rows)}")
    cases = [r.case for r in edition.rows]
    if len(set(cases)) != len(cases):
        raise ValueError(f"MAE {edition.edition}: o procedură apare de două ori")


def parse_title(text: str) -> tuple[date, str, int]:
    """Data ediției, titlul și numărul de proceduri declarat în anexă, extrase din textul primei pagini."""
    text = " ".join(text.split())
    title, declared = TITLE.search(text), DECLARED.search(text)
    if not title or not declared or title.group(2) not in MONTHS_RO:
        raise ValueError("nu este Anexa 2 a MAE: nu s-a găsit titlul, luna sau numărul declarat")
    day = date(int(title.group(3)), MONTHS_RO[title.group(2)], int(title.group(1)))
    return day, title.group(0), int(declared.group(1))


def read_pdf(path: Path, url: str, retrieved: date) -> MaeEdition:
    import pdfplumber  # dependență de dezvoltare: numai importul are nevoie de ea

    with pdfplumber.open(path) as pdf:
        text = pdf.pages[0].extract_text() or ""
        rows = [r for page in pdf.pages for table in page.extract_tables() for r in table]
    day, title, declared = parse_title(text)
    edition = MaeEdition(
        edition=day, title=title, declared=declared,
        source=Source(label=f"MAE, {title}", url=url, retrieved=retrieved),
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(), rows=parse_table(rows),
    )
    check(edition)
    return edition


def load_editions(folder: Path, today: date | None = None) -> list[MaeEdition]:
    """Edițiile pe care le arată site-ul, cele mai noi primele: cele verificate care sunt mai noi decât
    orice ediție neverificată.

    O ediție verificată mai veche decât una neverificată așteaptă (raportul rulării o spune): altfel o
    procedură ar putea arăta o raportare mai veche decât un raport pe care îl avem, sau „nu mai
    figurează” peste un raport pe care nu l-a citit nimeni.
    """
    today = today or date.today()
    editions = []
    for path in sorted(folder.glob("*.yaml")):
        edition = MaeEdition(**yaml.safe_load(path.read_text()))
        if path.stem != edition.edition.isoformat():
            raise ValueError(f"{path}: numele fișierului trebuie să fie data ediției, {edition.edition}")
        check(edition)
        # O zi de toleranță: proprietarul datează `checked` după ora României, ceasul runner-ului e în UTC.
        if edition.checked and not edition.source.retrieved <= edition.checked <= today + timedelta(days=1):
            raise ValueError(f"{path}: `checked` ({edition.checked}) trebuie să fie între import "
                             f"({edition.source.retrieved}) și mâine ({today + timedelta(days=1)})")
        editions.append(edition)
    out = []
    for edition in sorted(editions, key=lambda e: e.edition, reverse=True):
        if edition.checked is None:
            print(f"MAE {edition.edition}: neverificată încă; nici ea, nici vreo ediție mai veche nu se arată")
            break
        out.append(edition)
    for edition in editions:
        if edition.checked and edition not in out:
            print(f"MAE {edition.edition}: verificată, dar așteaptă verificarea unei ediții mai noi")
    return out


def claims(editions: list[MaeEdition]) -> dict[str, tuple[MaeEdition, MaeRow]]:
    """Rândul fiecărei proceduri în cea mai nouă ediție verificată care o listează."""
    out: dict[str, tuple[MaeEdition, MaeRow]] = {}
    for edition in editions:  # cele mai noi primele
        for row in edition.rows:
            out.setdefault(row.case, (edition, row))
    return out


def attach(cases, celex: str, index: dict[str, tuple[MaeEdition, MaeRow]], seen: set[str], latest: date | None,
           mismatched: dict[str, str]) -> None:
    """Pune raportarea MAE pe procedurile României pentru o directivă.

    `seen` adună procedurile care și-au primit raportarea. Un rând despre altă directivă decât aceasta
    nu se pune aici; `mismatched` păstrează motivul, pentru raportul rulării, care îl listează numai
    când procedura nu și-a primit raportarea sub nicio directivă (o procedură pe care registrul o
    încadrează la mai multe). Legarea nu oprește niciodată rularea zilnică (un fișier malformat din
    content/mae/ o oprește, ca orice conținut).
    """
    for case in cases:
        if case.country != "RO" or case.number not in index:
            continue
        edition, row = index[case.number]
        if row.celex not in (celex, case.filed_under):
            mismatched.setdefault(case.number, f"MAE {edition.edition}, rândul {row.row}: procedura {case.number} privește "
                                               f"{row.directive} la MAE, iar aici este încadrată la {celex}; nu se arată")
            continue
        seen.add(case.number)
        last = case.decisions[-1].date if case.decisions else None
        case.mae = MaeClaim(
            edition=edition.edition, row=row.row, claim=row.claim, note_ro=row.note_ro, stage_ro=row.stage_ro,
            deadline=row.deadline, decided_after=bool(last and last > edition.edition), latest_edition=latest,
            sources=[edition.source],
        )


def report_lines(index: dict[str, tuple[MaeEdition, MaeRow]], seen: set[str], mismatched: dict[str, str]) -> list[str]:
    """Raportul rulării: rândurile care nu se arată și de ce."""
    lines = []
    for number in sorted(set(index) - seen):
        edition, row = index[number]
        lines.append(mismatched.get(number) or
                     f"MAE {edition.edition}, rândul {row.row}: {number} ({row.directive}) "
                     f"nu este printre procedurile directivelor urmărite")
    return lines


def _join_report(edition: MaeEdition) -> list[str]:
    """Fiecare rând comparat cu datele prelucrate: procedura este a României, sub aceeași directivă, iar
    stadiul dat de MAE este stadiul din registru la data ediției."""
    import json

    cases = {}
    for path in (ROOT / "data" / "processed").glob("3*.json"):
        data = json.loads(path.read_text())
        for status in data["statuses"]:
            for c in status["cases"]:
                if c["country"] == "RO":
                    cases[c["number"]] = (path.stem, c)
    lines = []
    for row in edition.rows:
        if row.case not in cases:
            lines.append(f"rândul {row.row}: {row.case} ({row.directive}) nu este printre procedurile directivelor urmărite")
            continue
        celex, c = cases[row.case]
        if row.celex not in (celex, c.get("filed_under")):
            lines.append(f"rândul {row.row}: procedura {row.case} privește {row.directive} la MAE, "
                         f"iar aici este încadrată la {celex}")
        before = [d for d in c["decisions"] if date.fromisoformat(d["date"]) <= edition.edition]
        stage = before[-1]["stage"] if before else None
        if stage != row.stage:
            lines.append(f"rândul {row.row}: {row.case}: MAE spune {row.stage.value}, registrul avea {stage} la {edition.edition}")
    return lines


def main() -> None:
    import httpx

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url", help="PDF-ul Anexei 2 de pe mae.ro")
    args = parser.parse_args()
    if not args.url.startswith("https://www.mae.ro/"):
        sys.exit("refuz: adresa trebuie să fie pe https://www.mae.ro/")
    response = httpx.get(args.url, headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=True, timeout=60)
    response.raise_for_status()
    RAW.mkdir(parents=True, exist_ok=True)
    pdf = RAW / Path(args.url).name
    # Citește și verifică descărcarea înainte să înlocuiască ceva: PDF-ul unei ediții verificate se păstrează.
    with tempfile.NamedTemporaryFile(dir=RAW, suffix=".pdf", delete=False) as tmp:
        tmp.write(response.content)
    try:
        edition = read_pdf(Path(tmp.name), args.url, date.today())
        out = CONTENT / f"{edition.edition}.yaml"
        if out.exists() and yaml.safe_load(out.read_text()).get("checked"):
            sys.exit(f"refuz: fișierul {out} este deja verificat; pentru un nou import, trebuie șters întâi")
        if pdf.exists() and hashlib.sha256(pdf.read_bytes()).hexdigest() != edition.sha256:
            sys.exit(f"refuz: fișierul {pdf} există cu alt conținut (MAE l-a schimbat); trebuie mutat întâi în altă parte")
        Path(tmp.name).replace(pdf)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    CONTENT.mkdir(parents=True, exist_ok=True)
    data = edition.model_dump(mode="json")
    out.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=110))
    print(f"{out.relative_to(ROOT)}: rânduri: {len(edition.rows)}, cât declară anexa")
    for line in _join_report(edition):
        print(line)
    print("urmează: un om compară fiecare rând cu PDF-ul (uv run python -m pipeline.mae_sheet scrie o fișă de "
          "verificare rând cu rând în data/review/mae.html), apoi pune în `checked` data acelei zile")


if __name__ == "__main__":
    main()
