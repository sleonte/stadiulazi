"""Fișa de verificare a edițiilor MAE importate (pipeline/mae.py), pentru omul care le verifică.

Imaginea fiecărui rând, decupată din PDF, deasupra a ce a citit importul, cu procedura Comisiei și
stadiul ei la data ediției, ca reper. Cea mai nouă ediție prima, fiindcă edițiile se verifică de la cea
mai nouă. Bifele se păstrează numai în browserul celui care citește. Se rulează după un import (are
nevoie de dependențele de dezvoltare):

    uv run python -m pipeline.mae_sheet            # scrie data/review/mae.html (privat, nepublicat)

Pagina conține decupaje din PDF-ul MAE, deci rămâne în afara site-ului și a repo-ului public.
"""

import argparse
import base64
import hashlib
import html
import io
import json
import re
from datetime import date
from pathlib import Path

import yaml

from . import mae
from .models import STAGE_LABEL_RO, Stage

ROOT = mae.ROOT
OUT = ROOT / "data" / "review" / "mae.html"
HEADER = ("Nr. crt.", "Numărul și obiectul acțiunii", "Stadiul acțiunii", "Domeniul",
          "Stadiul transpunerii și notificării")  # antetul tabelului din anexe, cuvânt cu cuvânt
AXIS = 0.5  # pt: cât se poate abate axa unui chenar de latura celulei pe care o formează
RULE = 1.5  # pt: un chenar de tabel e o linie mai subțire de atât (și mai lungă decât LONG)
LONG = 5.0


def esc(x) -> str:
    return html.escape("" if x is None else str(x))


class Png(bytes):
    """Un decupaj PNG, cu pagina din care vine (`page`, de la 1)."""

    page: int = 0


def row_pngs(pdf_path: Path, resolution: int = 150) -> list[list[bytes]]:
    """Decupajele PNG ale fiecărui rând al tabelului, la rezoluția dată (dpi), reunite cum le reunește
    mae.parse_table (un rând tăiat de un sfârșit de pagină primește două decupaje).

    Fiecare pagină e rasterizată o singură dată; decupajele sunt bucăți din aceeași imagine, cu limite întregi
    în pixeli. Apoi tot ce e tipărit pe pagină trebuie să fie într-un decupaj, în literele antetului sau ale
    rândului anului (fiecare literă albită numai în celula ei), pe un chenar (_on_cell_side) care se vede
    în raster pe toată lungimea lui (_continuous) sau, pe prima pagină cu tabel, deasupra tabelului
    (titlul anexei); altfel (o continuare pe care importul n-a citit-o: o imagine, text gri sau desenat,
    o celulă fără chenar, o linie lângă un chenar, un semn la mai mult de un pixel de chenar), ValueError.
    Tot ValueError pentru o pagină cu un CropBox diferit de MediaBox, pentru un rând care începe cu „Nr.” fără
    să fie antetul știut (HEADER) și pentru un rând care nu urmează regulile lui mae.parse_table. Limită: un
    semn în pixelul de antialiasing al unui chenar vizibil nu se poate deosebi de chenar în raster."""
    import pdfplumber  # dependență de dezvoltare
    from PIL import ImageDraw

    out: list[list[bytes]] = []
    started = False
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            if tuple(page.cropbox) != tuple(page.mediabox):  # cu un CropBox (și o rotație), to_image poate decupa în altă parte
                raise ValueError(f"pagina {page.page_number}: CropBox diferit de MediaBox; decupajele nu ar fi sigur aliniate")
            tables = page.find_tables()
            if not started and not tables:
                continue  # înaintea anexei propriu-zise
            image = page.to_image(resolution=resolution).original.convert("RGB")
            rest = image.copy()  # ce n-a fost încă pus într-un decupaj sau recunoscut
            draw = ImageDraw.Draw(rest)
            px = _pixels(page, image, resolution)

            def blank(box):
                if box[2] >= box[0] and box[3] >= box[1]:  # o casetă în afara imaginii n-are ce albi
                    draw.rectangle(box, fill="white")
            if not started:
                blank(px((page.bbox[0], page.bbox[1], page.bbox[2], min(t.bbox[1] for t in tables))))
            started = True
            rules = page.rects + page.lines  # nu și muchiile curbelor: acolo pdfplumber pierde trasarea și întreruperea
            if _close_parallels(rules, tables):
                raise ValueError(f"pagina {page.page_number}: linii paralele foarte apropiate, de nedeosebit de un chenar")
            masks = []
            for obj in rules:
                if _on_cell_side(obj, tables) and _inked(obj):  # un chenar: grosimea trasării, plus un pixel de antialiasing
                    half = (obj.get("linewidth") or 0) / 2 if obj.get("stroke") else 0  # o umplere n-are grosime de trasare
                    box = (obj["x0"] - half, obj["top"] - half, obj["x1"] + half, obj["bottom"] + half)
                    if _continuous(image, px(box), horizontal=box[2] - box[0] >= box[3] - box[1]):
                        masks.append(px(box, grow=1))
            for box in masks:  # după ce s-a văzut fiecare chenar în imaginea neatinsă
                blank(box)
            for table in tables:
                for trow, cells in zip(table.rows, table.extract()):
                    cells = [mae._cell(c) for c in cells]
                    if len(cells) != 5:  # aceleași reguli ca mae.parse_table, și pentru rândurile goale
                        raise ValueError(f"pagina {page.page_number}: rând cu {len(cells)} celule, nu 5: {cells}")
                    first = cells[0]
                    if not any(cells):
                        continue  # un rând gol: ce e tipărit în el, în afara chenarelor, rămâne în `rest`
                    if first.startswith("Nr.") and tuple(cells) != HEADER:  # un rând sărit și de import: numai antetul știut
                        raise ValueError(f"pagina {page.page_number}: un rând care începe cu „Nr.” și nu e antetul: {cells}")
                    if first.startswith("Nr.") or (re.fullmatch(r"20\d\d", first) and not any(cells[1:])):
                        for cell, text in zip(trow.cells, cells):  # antetul, anul: numai literele celulelor cu text,
                            if not (cell and text):
                                continue
                            cl, ct, cr, cb = px(cell)  # masca unei litere nu iese din celula ei
                            for ch in page.within_bbox(_clip(cell, page)).chars:
                                if not ch["text"].strip():
                                    continue  # un spațiu n-are cerneală; mascat, ar putea acoperi un semn
                                pad = 0.35 * (ch.get("size") or 0)  # cu semnele de sub și de deasupra (virgula lui ș)
                                l, t, r, b = px((ch["x0"], ch["top"] - pad, ch["x1"], ch["bottom"] + pad), grow=1)
                                if max(l, cl) <= min(r, cr) and max(t, ct) <= min(b, cb):
                                    blank((max(l, cl), max(t, ct), min(r, cr), min(b, cb)))
                        continue
                    b = page.bbox
                    if trow.bbox[0] < b[0] or trow.bbox[1] < b[1] or trow.bbox[2] > b[2] or trow.bbox[3] > b[3]:
                        raise ValueError(f"pagina {page.page_number}: un rând citit iese din pagină")
                    box = px(trow.bbox)
                    blank(box)
                    buf = io.BytesIO()
                    image.crop((box[0], box[1], box[2] + 1, box[3] + 1)).save(buf, format="PNG", optimize=True)
                    png = Png(buf.getvalue())
                    png.page = page.page_number
                    if mae.ROW_NO.fullmatch(first) and cells[1].startswith("Cauza"):
                        out.append([png])
                    elif not first and out:  # continuarea rândului de dinainte
                        out[-1].append(png)
                    else:
                        raise ValueError(f"pagina {page.page_number}: rând neînțeles: {cells}")
            if _ink(rest):
                raise ValueError(f"pagina {page.page_number}: ceva tipărit în afara rândurilor citite")
    return out


def _clip(box, page) -> tuple:
    """Caseta, tăiată la pagină."""
    b = page.bbox
    return (max(box[0], b[0]), max(box[1], b[1]), min(box[2], b[2]), min(box[3], b[3]))


def _on_cell_side(obj, tables, tol: float = RULE) -> bool:
    """O linie subțire și lungă (RULE, LONG; la o linie trasată, cu grosimea trasării), neîntreruptă, cu axa pe
    latura unei celule găsite (AXIS) și cu toată lungimea pe astfel de laturi: un chenar. Laturile coliniare ale
    celulelor vecine se unesc (un chenar care trece pe sub mai multe celule); o liniuță din interiorul unei
    celule, chiar pe dreapta unei laturi din altă parte a tabelului, sau una paralelă cu un chenar, la o
    distanță vizibilă de el, nu e."""
    w, h = obj["x1"] - obj["x0"], obj["bottom"] - obj["top"]
    stroke = (obj.get("linewidth") or 0) if obj.get("stroke") else 0
    if not (min(w, h) + stroke <= RULE and max(w, h) >= LONG):  # cu grosimea trasării
        return False
    if obj.get("stroke") and obj.get("dash") and any(obj["dash"][0]):  # întrerupt: masca ar acoperi și pauzele
        return False
    if w >= h:  # orizontală: laturile de sus și de jos ale celulelor, pe x
        mid, start, end = (obj["top"] + obj["bottom"]) / 2, obj["x0"], obj["x1"]
        sides = [(c[0], c[2]) for t in tables for c in t.cells for y in (c[1], c[3]) if abs(mid - y) <= AXIS]
    else:  # verticală: laturile din stânga și din dreapta, pe y
        mid, start, end = (obj["x0"] + obj["x1"]) / 2, obj["top"], obj["bottom"]
        sides = [(c[1], c[3]) for t in tables for c in t.cells for x in (c[0], c[2]) if abs(mid - x) <= AXIS]
    for lo, hi in _merge(sides, tol):
        if lo - tol <= start and end <= hi + tol:
            return True
    return False


def _continuous(image, box, horizontal: bool) -> bool:
    """Chenarul se vede pe toată lungimea lui în imagine: fiecare coloană (la o linie orizontală) sau rând de
    pixeli (la una verticală) din caseta lui are cerneală. Un chenar invizibil (alb, fără nuanță, transparent)
    sau acoperit pe o porțiune nu se maschează, deci ce e pe dreapta lui rămâne de verificat."""
    from PIL import Image

    left, top, right, bottom = box
    if right < left or bottom < top:
        return False
    # `right`/`bottom` vin din ceil: prima coloană/primul rând de după casetă. Pe grosime se ia și câte un
    # pixel de fiecare parte (o linie subțire poate cădea, cu antialiasingul, în pixelul vecin); pe lungime
    # se lasă câte un pixel la capete (acoperit numai în parte, poate ieși alb).
    if horizontal:
        left, right = (left + 1, right - 1) if right - left > 2 else (left, max(right, left + 1))
        top, bottom = max(0, top - 1), min(image.height, max(bottom, top + 1) + 1)
    else:
        top, bottom = (top + 1, bottom - 1) if bottom - top > 2 else (top, max(bottom, top + 1))
        left, right = max(0, left - 1), min(image.width, max(right, left + 1) + 1)
    ink = image.crop((left, top, right, bottom)).convert("L").point(lambda v: 255 if v < 255 else 0)
    size = (ink.width, 1) if horizontal else (1, ink.height)
    return ink.resize(size, Image.Resampling.BOX).getextrema()[0] > 0


def _inked(obj) -> bool:
    """Chenarul lasă cerneală: culoarea cu care e trasat sau umplut nu e albă (un chenar alb n-are ce albi;
    mascat, ar putea acoperi un semn negru pe aceeași dreaptă). O culoare necunoscută se socotește cerneală."""
    color = obj.get("stroking_color") if obj.get("stroke") else obj.get("non_stroking_color")
    if isinstance(color, (int, float)):  # pdfplumber dă griul și ca număr singur
        color = (color,)
    if color is None or not isinstance(color, (tuple, list)) or not all(isinstance(c, (int, float)) for c in color):
        return True
    if len(color) == 4:  # CMYK: alb = fără niciun pigment
        return any(c > 0.01 for c in color)
    return any(c < 0.99 for c in color)  # gri sau RGB


def _close_parallels(objs, tables, gap: float = 3.0, same: float = 0.05) -> bool:
    """Lângă un chenar (_on_cell_side), o linie subțire paralelă cu el, de orice lungime, care i se suprapune pe
    lungime și are axa la mai puțin de `gap` pt (dar nu pe aceeași dreaptă): pdfplumber le-ar putea contopi,
    iar masca chenarului ar putea-o acoperi. Pe anexele de până acum nu apar. Liniile din interiorul unei
    celule, departe de chenare, nu contează: ajung în decupaj sau rămân de verificat. Prinde numai linii paralele
    care se suprapun pe lungime, nu puncte și nu liniuțe perpendiculare (limita din docstringul lui row_pngs)."""
    def axis(o):
        w, h = o["x1"] - o["x0"], o["bottom"] - o["top"]
        if min(w, h) > RULE:
            return None
        if w >= h:
            return "h", (o["top"] + o["bottom"]) / 2, o["x0"], o["x1"]
        return "v", (o["x0"] + o["x1"]) / 2, o["top"], o["bottom"]
    thin = [a for a in map(axis, objs) if a]
    borders = [axis(o) for o in objs if _on_cell_side(o, tables)]
    for kind, mid, lo, hi in borders:
        for other in thin:
            if (other[0] == kind and same < abs(other[1] - mid) < gap
                    and min(hi, other[3]) > max(lo, other[2])):
                return True
    return False


def _merge(spans: list[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    """Intervalele unite acolo unde se ating (cu toleranța dată)."""
    merged: list[list[float]] = []
    for lo, hi in sorted(spans):
        if merged and lo <= merged[-1][1] + tol:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    return [(lo, hi) for lo, hi in merged]


def _pixels(page, image, resolution: int):
    """Funcția care duce o casetă din pagină (pt) în pixelii imaginii: limite întregi, care cuprind caseta
    (în jos și în sus), tăiate la imagine; `grow` lărgește cu atâția pixeli (antialiasingul chenarelor)."""
    import math

    scale = resolution / 72
    x0, y0 = page.bbox[0], page.bbox[1]

    def px(box, grow: int = 0) -> tuple[int, int, int, int]:
        left = max(0, math.floor((box[0] - x0) * scale) - grow)
        top = max(0, math.floor((box[1] - y0) * scale) - grow)
        right = min(image.width - 1, math.ceil((box[2] - x0) * scale) + grow)
        bottom = min(image.height - 1, math.ceil((box[3] - y0) * scale) + grow)
        return left, top, right, bottom
    return px


def _ink(image) -> bool:
    """Rămâne ceva care nu e alb pur: orice pixel, oricât de deschis (pagina anexei e albă)."""
    return bool(image.width and image.height) and any(lo < 255 for lo, _ in image.getextrema())


def unsafe_output(out: Path, file: bool = False) -> bool:
    """Ieșirea (cu decupaje din PDF-urile MAE) ar ajunge în repo, în afara lui data/review/, singurul folder
    exclus și din git, și din starea salvată (data/processed/ intră pe ramura data). Un fișier (file=True)
    trebuie să fie strict sub data/review/, ca să nu ia el numele folderului. Comparat fără majuscule; o grafie
    diferită de data/review e acceptată numai dacă discul confirmă că e același folder. Repo-ul este cel din
    care rulează codul (mae.ROOT): dintr-un worktree, checkout-ul principal e „în afară”."""
    target = out.resolve()
    root = mae.ROOT.resolve()
    private = root / "data" / "review"
    for p in (target, *target.parents):
        if str(p).casefold() == str(root).casefold() or (p.exists() and root.exists() and p.samefile(root)):
            rest = target.relative_to(p).parts
            if file and len(rest) < 3:
                return True
            if tuple(rest[:2]) == ("data", "review"):
                return False
            if len(rest) >= 2 and private.exists():
                given = p.joinpath(*rest[:2])
                return not (given.exists() and given.samefile(private))
            return True
    return False


def row_images(pdf_path: Path) -> list[list[str]]:
    """Decupajele din row_pngs, ca data URI."""
    return [["data:image/png;base64," + base64.b64encode(png).decode() for png in pngs]
            for pngs in row_pngs(pdf_path)]


def ro_cases(processed: Path) -> dict[str, tuple[list[str], dict]]:
    """Procedurile României din datele prelucrate, după numărul cauzei: (fiecare CELEX la care este
    încadrată, procedura). Registrul încadrează unele proceduri la mai multe directive; un rând se
    potrivește când directiva lui este oricare dintre ele."""
    cases: dict[str, tuple[list[str], dict]] = {}
    for path in sorted(processed.glob("3*.json")):
        for status in json.loads(path.read_text())["statuses"]:
            for c in status["cases"]:
                if c["country"] == "RO":
                    under = cases.setdefault(c["number"], ([], c))[0]
                    under += [x for x in (path.stem, c.get("filed_under")) if x and x not in under]
    return cases


def register_note(r: mae.MaeRow, e: mae.MaeEdition, cases: dict[str, tuple[list[str], dict]]) -> str:
    """Procedura Comisiei pentru un rând: directiva ei și stadiul ei la data ediției, semnalate acolo unde
    diferă de ce dă MAE."""
    under, c = cases.get(r.case, ([], None))
    if not c:
        return '<span class="bad">nu e printre cauzele urmărite</span>'
    before = [d for d in c["decisions"] if date.fromisoformat(d["date"]) <= e.edition]
    stage = before[-1]["stage"] if before else None
    label = STAGE_LABEL_RO[Stage(stage)] if stage else "nicio decizie"
    return (f'<b>{esc(c["number"])}</b> · CELEX {esc(", ".join(under))}'
            f', la {e.edition:%d.%m.%Y}: {esc(label)}'
            f'{"" if r.celex in under else " <span class=bad>directivă diferită</span>"}'
            f'{"" if stage == r.stage.value else " <span class=bad>stadiu diferit</span>"}')


def render(editions: list[tuple[str, mae.MaeEdition, list[list[str]], str]],
           cases: dict[str, tuple[list[str], dict]]) -> str:
    """editions: (calea YAML, ediția, imaginile rândurilor, calea PDF), cele mai noi primele."""
    nav, body = [], []
    for path, e, images, pdf in editions:
        if len(images) != len(e.rows):
            raise ValueError(f"{path}: imagini de rânduri: {len(images)}; rânduri: {len(e.rows)}")
        eid = f"e{e.edition}"
        status = f"verificat la {e.checked}" if e.checked else "neverificat"
        nav.append(f'<a href="#{eid}">{e.edition:%d.%m.%Y}</a> <span class="cnt" data-ed="{eid}"></span>')
        rows_html = []
        for r, imgs in zip(e.rows, images):
            ce = register_note(r, e, cases)
            crops = "".join(f'<img src="{u}" alt="rândul {r.row} din PDF">' for u in imgs)
            # Bifa e legată de ce s-a citit: un reimport care schimbă rândul o șterge.
            read = hashlib.sha256(f"{e.sha256}|{r.model_dump_json()}".encode()).hexdigest()[:12]
            rid = f"{eid}-r{r.row}-{read}"
            rows_html.append(f'''
<article class="row" id="{rid}">
  <div class="rowhead">
    <label><input type="checkbox" data-id="{rid}" data-ed="{eid}"> Rândul {r.row}</label>
    <span class="ce">Registrul Comisiei: {ce}</span>
  </div>
  <div class="pdf">{crops}</div>
  <div class="read">
    <div><span class="k">Cauza</span> {esc(r.case)}<br><span class="k">Directiva</span> {esc(r.directive)} <span class="muted">({esc(r.celex)})</span><br><span class="k">Termen</span> {esc(f"{r.deadline:%d.%m.%Y}") if r.deadline else "—"}</div>
    <div><span class="k">Stadiu MAE</span> {esc(r.stage_ro)}</div>
    <div><span class="k">Afirmația</span> <b>{esc(r.claim)}</b><br><span class="k">Propoziția</span> {esc(r.note_ro) or "—"}</div>
  </div>
</article>''')
        body.append(f'''
<section id="{eid}">
  <h2>{esc(e.title)}</h2>
  <p class="meta">{len(e.rows)} rânduri (anexa anunță {e.declared}) · <b>{status}</b> ·
    <a href="{esc(e.source.url)}">PDF pe mae.ro</a> · local: <code>{esc(pdf)}</code> ·
    fișier: <code>{esc(path)}</code></p>
  <p class="meta">După verificare, în <code>{esc(path)}</code>: <code>checked: AAAA-LL-ZZ</code> (ziua verificării)
    <span class="done" data-ed="{eid}"></span></p>
  {"".join(rows_html)}
</section>''')

    page = f'''<!doctype html>
<html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Verificare MAE</title>
<style>
:root {{ --bg:#fff; --ink:#1b1f24; --ink2:#5b6470; --rule:#d9dde3; --wash:#f4f6f8; --bad:#b42318; --good:#1a7f37; --link:#0b5cad; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#11151b; --ink:#e6e9ee; --ink2:#9aa3ad; --rule:#2b323c; --wash:#1a2029; --bad:#ff7b72; --good:#56d364; --link:#79b8ff; }} }}
body {{ margin:0; background:var(--bg); color:var(--ink); font:14px/1.45 system-ui, sans-serif; }}
header {{ position:sticky; top:0; z-index:2; background:var(--bg); border-bottom:1px solid var(--rule); padding:10px 16px; }}
header h1 {{ font-size:16px; margin:0 0 4px; }}
header nav a {{ margin-right:4px; }}
.cnt {{ color:var(--ink2); margin-right:12px; font-size:12px; }}
main {{ padding:0 16px 40px; }}
h2 {{ font-size:16px; margin:28px 0 4px; scroll-margin-top:80px; }}
.meta {{ color:var(--ink2); margin:2px 0; font-size:13px; }}
code {{ font-size:12px; }}
a {{ color:var(--link); }}
.row {{ border:1px solid var(--rule); border-radius:8px; margin:14px 0; overflow:hidden; max-width:1100px; }}
.rowhead {{ display:flex; flex-wrap:wrap; gap:6px 16px; align-items:baseline; padding:8px 12px; background:var(--wash); }}
.rowhead label {{ font-weight:600; cursor:pointer; }}
.ce {{ font-size:13px; color:var(--ink2); }}
.pdf {{ background:#fff; padding:6px; }}
.pdf img {{ display:block; width:100%; height:auto; }}
.pdf img + img {{ border-top:2px dashed #999; margin-top:4px; padding-top:4px; }}
.read {{ display:grid; grid-template-columns:47% 18% 1fr; gap:10px; padding:10px 12px; font-size:13.5px; }}
.k {{ color:var(--ink2); font-size:12px; margin-right:4px; }}
.bad {{ color:var(--bad); font-weight:600; }}
.done {{ color:var(--good); font-weight:600; }}
.muted {{ color:var(--ink2); }}
.row.checked {{ opacity:.5; }}
@media (max-width:700px) {{ .read {{ grid-template-columns:1fr; }} }}
</style></head>
<body>
<header>
  <h1>Verificare: anexele MAE importate (cea mai nouă întâi)</h1>
  <nav>{"".join(nav)}</nav>
</header>
<main>
<p class="meta">Compară fiecare rând din PDF (imaginea) cu ce a citit importul, dedesubt. Un rând tăiat de schimbarea paginii are două imagini, despărțite de o linie punctată.
În antetul rândului: cauza din registrul Comisiei și stadiul ei la data raportului, doar ca reper. Bifele se păstrează numai în acest browser și se șterg dacă rândul se schimbă la un nou import.
Verifică edițiile de la cea mai nouă spre cea mai veche: o ediție apare pe site doar dacă toate cele mai noi sunt verificate.</p>
{"".join(body)}
</main>
<script>
const KEY = "mae-sheet";
let state = {{}};
try {{ state = JSON.parse(localStorage.getItem(KEY) || "{{}}"); }} catch (e) {{}}
function save() {{ try {{ localStorage.setItem(KEY, JSON.stringify(state)); }} catch (e) {{}} }}
function update() {{
  const per = {{}};
  document.querySelectorAll("input[data-id]").forEach(cb => {{
    const ed = cb.dataset.ed; per[ed] = per[ed] || [0, 0]; per[ed][1]++;
    if (cb.checked) per[ed][0]++;
    cb.closest(".row").classList.toggle("checked", cb.checked);
  }});
  for (const [ed, [n, t]] of Object.entries(per)) {{
    document.querySelectorAll(`[data-ed="${{ed}}"].cnt`).forEach(el => el.textContent = `${{n}}/${{t}}`);
    document.querySelectorAll(`[data-ed="${{ed}}"].done`).forEach(el => el.textContent = n === t ? "— toate rândurile bifate" : "");
  }}
}}
document.querySelectorAll("input[data-id]").forEach(cb => {{
  cb.checked = !!state[cb.dataset.id];
  cb.addEventListener("change", () => {{ state[cb.dataset.id] = cb.checked; save(); update(); }});
}});
update();
</script>
</body></html>'''
    return page


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=OUT, help=f"implicit {OUT.relative_to(ROOT)}")
    args = parser.parse_args()
    pdfs = {hashlib.sha256(p.read_bytes()).hexdigest(): p for p in mae.RAW.glob("*.pdf")}
    editions = []
    for path in sorted(mae.CONTENT.glob("*.yaml"), reverse=True):
        e = mae.MaeEdition(**yaml.safe_load(path.read_text()))
        if e.sha256 not in pdfs:
            raise SystemExit(f"{path.relative_to(ROOT)}: niciun PDF cu suma SHA-256 a ediției în {mae.RAW.relative_to(ROOT)}")
        pdf = pdfs[e.sha256]
        try:
            images = row_images(pdf)
        except Exception as err:  # noqa: BLE001  # un PDF pe care decupajele nu ar fi sigure oprește fișa, cu numele ediției
            raise SystemExit(f"{path.relative_to(ROOT)}: {err}") from None
        editions.append((str(path.relative_to(ROOT)), e, images, str(pdf.relative_to(ROOT))))
    if unsafe_output(args.out, file=True):
        raise SystemExit("refuz: fișa conține decupaje din PDF-urile MAE; în repo, numai sub data/review/ (privat)")
    page = render(editions, ro_cases(ROOT / "data" / "processed"))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(page)
    print(f"{args.out}: rânduri: {sum(len(e.rows) for _, e, _, _ in editions)}, ediții: {len(editions)}, "
          f"{args.out.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
