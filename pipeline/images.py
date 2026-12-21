"""Imaginile de distribuit, ca PNG: fiecare pagină de infografic scrisă de construire (site/**/infografic.html,
cele din site/infografice/, planșele edițiilor datate, site/infografice/*/*/plansa.html, a seriei pe ani, site/infografice/*/plansa.html, și previzualizările
lor, og.html) se deschide în Chromium headless, iar planșa ei se salvează alături, cu același
nume, .png. Paginile directivelor și ale regulamentelor îndreaptă og:image spre cardul lor, ca o legătură
distribuită pe o rețea socială să-l arate.

    uv run playwright install --only-shell chromium   # o dată, și din nou când uv.lock schimbă versiunea playwright
"""

import re
from html import escape
from pathlib import Path

from playwright.sync_api import sync_playwright

FIXED = ["infografice/scurt.html", "infografice/stadii.html", "infografice/intarziere.html",
         "infografice/proceduri.html", "infografice/termene.html",
         "infografice/te-privesc.html", "infografice/domenii.html", "infografice/intervale.html",
         "infografice/ue27.html", "sanctiuni/infografic.html"]
# Planșe care se fac numai când există datele lor: așteptate atunci când există fișa (D-029, registrul României).
WITH_SHEET = {"infografice/matrice.html": "infografice/proceduri-deschise-pe-tip-si-stadiu"}


def render(site: Path) -> int:
    """Scrie câte un PNG pentru fiecare pagină de infografic; întoarce câte a scris. O pagină care lipsește
    sau nu are planșă oprește rularea: site-ul are legături spre fiecare PNG (galeria și og:image al
    fiecărei pagini de directivă și de regulament)."""
    site = site.resolve()
    fixed = FIXED + [p for p, sheet in WITH_SHEET.items() if (site / sheet).is_dir()]
    missing = [p for p in fixed if not (site / p).is_file()]
    missing += [str(d.relative_to(site)) for d in sorted([*site.glob("directiva/*/"), *site.glob("regulament/*/")])
                if not (d / "infografic.html").is_file()]
    if missing:
        raise ValueError(f"lipsesc pagini ale imaginilor de distribuit: {missing}")
    pages = [site / p for p in fixed] + sorted(site.glob("infografice/*/*/plansa.html"))  # edițiile datate (D-016)
    pages += sorted(site.glob("infografice/*/plansa.html"))  # seria pe ani (D-025)
    pages += sorted(site.glob("infografice/*/*/og.html"))  # previzualizările lor 1200×630 (D-017)
    pages += sorted(site.glob("directiva/*/infografic.html")) + sorted(site.glob("regulament/*/infografic.html"))
    pages += sorted(site.glob("proceduri/*/infografic.html"))  # cardurile procedurilor alese (D-024)
    inside = site.as_uri() + "/"
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1200, "height": 630})
        # Paginile citesc numai foaia lor de stil: se refuză orice din afara folderului site-ului. Ruta nu
        # vede fiecare încărcare file:// (imaginile și cadrele trec de ea), așa că autoescaparea din șabloane
        # rămâne cea care împiedică textul venit din surse să adauge marcaj.
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(inside) else route.abort())
        overflowing = []
        for path in pages:
            page.goto(path.resolve().as_uri())
            # Numai pentru PNG: CSS-ul scoate sublinierea legăturilor, care într-o imagine nu duc nicăieri. Se pune înaintea
            # măsurării, ca ce se măsoară să fie ce se salvează; atributul nu ajunge în pagina HTML.
            page.evaluate("document.documentElement.dataset.export = 'png'")
            fit = page.evaluate(FIT_JS)
            if lost := page.evaluate(FONTS_JS):
                raise ValueError(f"imaginea {path.relative_to(site)}: fonturi care nu s-au încărcat: {lost}")
            rows = page.evaluate(ROWS_JS)
            shrink = page.evaluate(SHRINK_JS)
            if page.evaluate(OVERFLOW_JS):  # nu se scrie nimic: pagina își păstrează atributele de așezare
                overflowing.append(str(path.relative_to(site)))
                continue
            # Ce s-a ales la randare ajunge și în pagina HTML, ca planșa și PNG-ul să fie aceleași.
            if rows:
                _keep_board(path, rows["html"])
                if rows["sheet"]:
                    _keep_height(site / rows["sheet"] / "index.html", path.with_suffix(".png").name, rows["height"])
            if shrink:
                path.write_text(_keep_shrink(path.read_text(), shrink))
                print(f"imagine micșorată la {shrink:.0%}, ca textul să încapă: {path.relative_to(site)}")
            page.locator(".board").screenshot(path=path.with_suffix(".png"), animations="disabled")
            if fit:
                _keep_fit(path, fit)
        browser.close()
    if overflowing:
        raise ValueError(f"imagini de distribuit al căror text depășește planșa: {overflowing}")
    return len(pages)


# Planșele al căror conținut crește cu datele (termenele, pachetul lunar, domeniile, intervalele; D-027), cu fontul încărcat. Întâi se
# alege înălțimea: cea mai mică din data-heights în care încape tot, cu numele pe cel mult două linii. Dacă nu încape nici
# în cea mai mare, se află acolo câte rânduri încap cu numele pe câte o linie, în ordinea data-rank; restul se scot, iar
# „Și încă N … în fișă” le numără. Apoi fiecare nume tăiat primește, în ordinea rândurilor, a doua linie și, după ce trec
# toate, a treia (data-max), cât timp planșa nu depășește. Se întoarce planșa așa cum a rămas, fără rândurile scoase și
# fără atributele de așezare: pagina HTML și PNG-ul sunt aceleași, iar o a doua randare nu mai schimbă nimic.
_ROWS_JS = """async () => {
  await document.fonts.ready;
  const board = document.querySelector('.board[data-heights]');
  if (!board) return null;
  const overflow = %s;
  const heights = board.dataset.heights.split(' ');
  const total = Number(board.dataset.rows || 0);
  const rows = [...board.querySelectorAll('[data-rank]')];
  const names = rows.map((r) => r.querySelector('.fit-name'));
  const more = board.querySelector('[data-more]');
  const visible = () => rows.filter((r) => !r.hidden);
  // Ca filtrul „cate” din build.py: 1 decizie, 3 decizii, 20 de decizii, 101 decizii.
  const count = (n, one, many) => n === 1 ? `1 ${one}` : `${n} ${n %% 100 > 0 && n %% 100 < 20 ? '' : 'de '}${many}`;
  const show = (k) => {
    for (const r of rows) r.hidden = Number(r.dataset.rank) >= k;
    for (const g of board.querySelectorAll('[data-group]')) g.hidden = !g.querySelector('[data-rank]:not([hidden])');
    if (more) {
      more.hidden = k >= total;
      more.textContent = `Și încă ${count(total - k, ...more.dataset.more.split('|'))} în fișă.`;
    }
    // Nota despre titluri privește numai rândurile rămase.
    const titles = ['ro', 'raw'].filter((t) => visible().some((r) => r.dataset.title === t)).join('');
    for (const s of board.querySelectorAll('[data-titles]')) s.hidden = s.dataset.titles !== titles;
  };
  const lines = (n) => { for (const x of names) x.style.setProperty('--lines', n); };
  show(rows.length);
  lines(2);
  for (const h of heights) {
    board.style.height = `${h}px`;
    if (!await overflow()) break;
  }
  lines(1);
  let k = rows.length;
  for (show(k); k > 1 && await overflow(); show(k)) k -= 1;
  for (const n of [2, 3]) {
    for (const r of visible()) {
      const name = r.querySelector('.fit-name');
      if (n > Number(name.dataset.max) || name.scrollHeight <= name.clientHeight + 1) continue;
      const before = name.style.getPropertyValue('--lines');  // o linie, dacă a doua nu a încăput
      name.style.setProperty('--lines', n);
      if (await overflow()) name.style.setProperty('--lines', before);
    }
  }
  for (const e of board.querySelectorAll('[hidden]')) e.remove();
  const out = { sheet: board.dataset.sheet, height: parseInt(board.style.height) };
  for (const x of ['heights', 'rows', 'sheet']) delete board.dataset[x];
  return { ...out, html: board.outerHTML };
}"""


def _keep_board(path: Path, board: str) -> None:
    """Scrie în pagina HTML planșa așezată la randare, în locul celei scrise de șablon."""
    html, n = re.subn(r'<div class="board.*(?=\n</body>)', lambda _: board, path.read_text(), count=1, flags=re.S)
    if n != 1:
        raise ValueError(f"planșa nu are forma scrisă de șablon: {path}")
    path.write_text(html)


def _keep_height(page: Path, png: str, height: int) -> None:
    """Înălțimea aleasă la randare, în atributele imaginii din fișă, ca browserul să-i păstreze locul. Textul paginii
    nu spune înălțimea (build._sheet, `fitted`), deci amprenta ei rămâne cea scrisă la construire."""
    if page.is_file():
        html = re.sub(rf'({re.escape(png)}" style="aspect-ratio:\d+/)\d+', rf"\g<1>{height}", page.read_text())
        html = re.sub(rf'({re.escape(png)}" width="\d+" height=")\d+', rf"\g<1>{height}", html)
        if re.search(rf'property="og:image" content="[^"]*/{re.escape(png)}"', html):
            html = re.sub(r'(property="og:image:height" content=")\d+', rf"\g<1>{height}", html)
        page.write_text(html)


def _keep_shrink(html: str, shrink: float) -> str:
    """Micșorarea, în stilul planșei (o etichetă are un singur atribut style)."""
    def style(m: re.Match) -> str:
        old = re.sub(r";?--shrink:[^;]*", "", m[1] or "")
        return f' style="{old + ";" if old else ""}--shrink:{shrink:g}" data-shrink'

    return re.sub(r'(?: style="([^"]*)")? data-shrink(?:="")?(?=[ >])', style, html, count=1)


# Cardul unei proceduri (D-024) este opțional, iar deciziile lui vin din registru: dacă o formulare nouă, mai lungă, nu
# încape, conținutul se micșorează puțin câte puțin, ca un card să nu oprească rularea zilnică. La fel planșa
# sancțiunilor. Pentru planșele din _infografic.html e numai ultima plasă, fiindcă pe Linux un rând se poate rupe altfel
# decât pe Mac: cel mult cu a zecea parte, ca textul să rămână lizibil pe telefon; peste atât, depășirea oprește rularea.
_SHRINK_JS = """async () => {
  await document.fonts.ready;
  const board = document.querySelector('.board[data-shrink]');
  if (!board) return null;
  const overflow = %s;
  const least = Number(board.dataset.least || 50);
  let pct = 100;
  while (pct > least && await overflow()) board.style.setProperty('--shrink', (pct -= 2) / 100);
  return pct < 100 ? pct / 100 : null;
}"""


# Cardul, cu fontul încărcat (D-009 B). Construirea scrie o mărime de pornire după o estimare a rândurilor
# (build.card_title_px); aici se măsoară și se păstrează prima așezare care nu depășește:
#   1. titlul în coloana din stânga, la mărimile din data-sizes, de la cea mai mare; gata dacă ajunge la 36 px;
#   2. altfel, titlul pe toată lățimea (.wide), la 40-24 px, dacă iese mai mare decât în coloană;
#   3. dacă nicio așezare nu încape sau titlul ar rămâne la 20 px ori mai puțin, aceleași încercări cu grupele
#      mai strânse (.dense, apoi .denser; build.card_dense alege .dense de la început când grupele sunt înalte);
#   4. altfel, titlul tăiat la un cuvânt, cu „…”: cel mai lung început care încape într-una dintre așezări.
# Rezultatul (clasele planșei, mărimea și textul titlului) se scrie înapoi în pagina HTML (_keep_fit), ca planșa
# arătată pe site să fie aceeași cu PNG-ul. O planșă care tot depășește oprește construirea (OVERFLOW_JS).
WIDE_SIZES = (40, 36, 32, 28, 24)
_FIT_JS = """async () => {
  await document.fonts.ready;
  const board = document.querySelector('.board.card');
  const h = document.querySelector('h1[data-sizes]');
  if (!board || !h) return null;
  const overflow = %s;
  const set = (px) => { h.style.fontSize = px + 'px'; };
  const sizes = h.dataset.sizes.split(' ').map(Number);
  const first = async (list) => { for (const px of list) { set(px); if (!(await overflow())) return px; } return null; };
  const place = async () => {
    board.classList.remove('wide');
    const col = await first(sizes);
    if (col !== null && col >= 36) return true;
    board.classList.add('wide');
    if ((await first(%s.filter((px) => px > (col ?? 0)))) !== null) return true;
    board.classList.remove('wide');
    if (col === null) return false;
    set(col);
    return true;
  };
  const done = () => ({ board: board.className, px: parseFloat(h.style.fontSize), text: h.textContent });
  // Grupele întâi așa cum le-a ales construirea; când titlul n-ar trece de 20 px, și mai strânse (.dense, apoi
  // .denser), dacă așa titlul iese mai mare.
  const variants = board.classList.contains('dense') ? [['dense'], ['dense', 'denser']] : [[], ['dense'], ['dense', 'denser']];
  const use = (v) => { board.classList.remove('dense', 'denser'); board.classList.add(...v); };
  let pick = null;
  for (const v of variants) {
    use(v);
    if (!(await place())) continue;
    const px = parseFloat(h.style.fontSize);
    if (!pick || px > pick.px) pick = { v, px, wide: board.classList.contains('wide') };
    if (px > 20) break;
  }
  if (pick) {
    use(pick.v);
    board.classList.toggle('wide', pick.wide);
    set(pick.px);
    return done();
  }
  use(variants[0]);  // tăiat, titlul lasă grupele așa cum le-a ales construirea
  // Cuvintele cu spațiile de după ele, oricare ar fi acestea (titlurile din Cellar au și spații inseparabile).
  const words = h.textContent.trim().match(/\\S+\\s*/gu) || [];
  const cut = (k) => k ? words.slice(0, k).join('').trimEnd().replace(/[,;:]$/, '') + ' …' : '…';
  let lo = 0, hi = words.length - 1;
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2);
    h.textContent = cut(mid);
    if (await place()) lo = mid; else hi = mid - 1;
  }
  h.textContent = cut(lo);
  await place();
  return done();
}"""


def _keep_fit(path: Path, fit: dict) -> None:
    """Scrie în pagina cardului așezarea aleasă la randare: clasele planșei, mărimea titlului și, dacă a fost
    tăiat, textul lui. Se înlocuiesc numai atributele și textul pe care le-a scris șablonul."""
    html = path.read_text()
    board = re.subn(r'<div class="board card[^"]*"', f'<div class="{escape(fit["board"])}"', html, count=1)
    title = re.subn(r'(<h1 style="font-size:)\d+(?:\.\d+)?(px" data-sizes="[^"]*"[^>]*>)(.*?)(</h1>)',
                    lambda m: m[1] + f"{fit['px']:g}" + m[2] + escape(fit["text"], quote=False) + m[4],
                    board[0], count=1, flags=re.S)
    if board[1] != 1 or title[1] != 1:
        raise ValueError(f"cardul nu are forma scrisă de șablon: {path}")
    path.write_text(title[0])


# True când ceva de pe planșă iese din corpul ei (sub antet sau în subsol) sau conținutul unei coloane a cardului
# (un titlu lung, un cuvânt lung) trece de marginea coloanei, măsurat după ce s-a încărcat fontul web. Numele
# regulamentelor ajung la peste 1.000 de caractere (32023R0605).
OVERFLOW_JS = """async () => {
  // Măsurat cu fontul web: până se încarcă, fontul de rezervă rupe rândurile în alte locuri.
  await document.fonts.ready;
  const foot = document.querySelector('.ib-foot');
  if (!foot) return false;
  // Subsolul însuși nu iese din planșă (planșa taie ce depășește: sursele ar lipsi din PNG).
  if (foot.getBoundingClientRect().bottom > document.querySelector('.board').getBoundingClientRect().bottom + 1) return true;
  // Nimic nu iese lateral din planșă (planșa taie: o etichetă a cronologiei ar lipsi pe jumătate din PNG).
  const edge = document.querySelector('.board').getBoundingClientRect();
  for (const e of document.querySelectorAll('.board *')) {
    const r = e.getBoundingClientRect();
    if (r.width && (r.right > edge.right + 1 || r.left < edge.left - 1)) return true;
  }
  const limit = foot.getBoundingClientRect().top + 1;
  const head = document.querySelector('.masthead');
  const top = head ? head.getBoundingClientRect().bottom - 1 : -Infinity;
  // Tot ce nu este antet sau subsol: corpul planșelor din _infografic.html, elementele planșei sancțiunilor.
  for (const e of document.querySelectorAll('.board > :not(.ib-foot):not(.masthead), .board > :not(.ib-foot):not(.masthead) *')) {
    const r = e.getBoundingClientRect();
    if (r.height && (r.bottom > limit || r.top < top)) return true;
  }
  // Coloanele cardului; în varianta pe toată lățimea, coloana din stânga nu are casetă (display: contents),
  // deci se verifică fiecare element al ei.
  const cols = [];
  for (const c of document.querySelectorAll('.card-grid > *')) {
    if (getComputedStyle(c).display === 'contents') cols.push(...c.children); else cols.push(c);
  }
  for (const col of cols) {
    const right = col.getBoundingClientRect().right + 1;
    for (const e of col.querySelectorAll('*')) {
      const r = e.getBoundingClientRect();
      if (r.width && r.right > right) return true;
      if (e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== 'inline') return true;
    }
    // Textul însuși, nu numai casetele: un cuvânt care nu se rupe poate trece de un titlu cu lățime fixă.
    const walker = document.createTreeWalker(col, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    while (walker.nextNode()) {
      range.selectNodeContents(walker.currentNode);
      for (const r of range.getClientRects()) if (r.width && r.right > right) return true;
    }
  }
  // Planșele cu tabele (data-strict, D-029): textul fiecărei celule, nu numai caseta ei, rămâne în lățimea celulei.
  for (const cell of document.querySelectorAll('.board[data-strict] :is(td, th, dt, dd, h1, .lead)')) {
    const box = cell.getBoundingClientRect();
    const range = document.createRange();
    range.selectNodeContents(cell);
    for (const r of range.getClientRects()) if (r.width && (r.right > box.right + 1 || r.left < box.left - 1)) return true;
  }
  return false;
}"""


# Fonturile planșei (static/infografic.css) care nu s-au încărcat ori nu mai sunt declarate: fără ele, măsurătorile și
# PNG-ul ar fi ale altui font.
FONTS_JS = """async () => {
  await document.fonts.ready;
  const have = [...document.fonts].map((f) => [f.family.replace(/["']/g, ''), f.status]);
  return ['Stadiu Titluri', 'Inter'].filter((n) => !have.some(([f, s]) => f === n && s === 'loaded'));
}"""


FIT_JS = _FIT_JS % (OVERFLOW_JS, list(WIDE_SIZES))
SHRINK_JS = _SHRINK_JS % OVERFLOW_JS
ROWS_JS = _ROWS_JS % OVERFLOW_JS
