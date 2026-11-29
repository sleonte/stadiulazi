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


def esc(x) -> str:
    return html.escape("" if x is None else str(x))


def row_images(pdf_path: Path) -> list[list[str]]:
    """Decupajele PNG pentru fiecare rând al tabelului, ca data URI, reunite cum le reunește
    mae.parse_table (un rând tăiat de un sfârșit de pagină primește două decupaje)."""
    import pdfplumber  # dependență de dezvoltare

    out: list[list[str]] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            for table in page.find_tables():
                for trow, cells in zip(table.rows, table.extract()):
                    cells = [mae._cell(c) for c in cells]
                    first = cells[0]
                    if first.startswith("Nr.") or (re.fullmatch(r"20\d\d", first) and not any(cells[1:])) or not any(cells):
                        continue
                    img = page.crop(trow.bbox).to_image(resolution=150)
                    buf = io.BytesIO()
                    img.original.save(buf, format="PNG", optimize=True)
                    uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
                    if mae.ROW_NO.fullmatch(first) and cells[1].startswith("Cauza"):
                        out.append([uri])
                    else:
                        out[-1].append(uri)
    return out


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
        editions.append((str(path.relative_to(ROOT)), e, row_images(pdf), str(pdf.relative_to(ROOT))))
    out = args.out.resolve()
    if out.is_relative_to(ROOT / "site") or out.is_relative_to(ROOT / "content"):
        raise SystemExit("refuz: fișa conține decupaje din PDF-urile MAE; trebuie să rămână în afara folderelor site/ și content/")
    page = render(editions, ro_cases(ROOT / "data" / "processed"))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(page)
    print(f"{args.out}: rânduri: {sum(len(e.rows) for _, e, _, _ in editions)}, ediții: {len(editions)}, "
          f"{args.out.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
