"""Imaginile de distribuit, ca PNG: fiecare pagină de infografic scrisă de construire (site/**/infografic.html și
cele patru din site/infografice/) se deschide în Chromium headless, iar planșa ei se salvează alături, cu același
nume, .png. Paginile directivelor și ale regulamentelor îndreaptă og:image spre cardul lor, ca o legătură
distribuită pe o rețea socială să-l arate.

    uv run playwright install --only-shell chromium   # o dată, și din nou când uv.lock schimbă versiunea playwright
"""

from pathlib import Path

from playwright.sync_api import sync_playwright

FIXED = ["infografice/scurt.html", "infografice/stadii.html", "infografice/intarziere.html",
         "infografice/proceduri.html", "sanctiuni/infografic.html"]


def render(site: Path) -> int:
    """Scrie câte un PNG pentru fiecare pagină de infografic; întoarce câte a scris. O pagină care lipsește
    sau nu are planșă oprește rularea: site-ul are legături spre fiecare PNG (galeria și og:image al
    fiecărei pagini de directivă și de regulament)."""
    site = site.resolve()
    missing = [p for p in FIXED if not (site / p).is_file()]
    missing += [str(d.relative_to(site)) for d in sorted([*site.glob("directiva/*/"), *site.glob("regulament/*/")])
                if not (d / "infografic.html").is_file()]
    if missing:
        raise ValueError(f"lipsesc pagini ale imaginilor de distribuit: {missing}")
    pages = [site / p for p in FIXED] + sorted(site.glob("directiva/*/infografic.html")) + sorted(site.glob("regulament/*/infografic.html"))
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
            if page.evaluate(OVERFLOW_JS):
                overflowing.append(str(path.relative_to(site)))
            page.locator(".board").screenshot(path=path.with_suffix(".png"), animations="disabled")
        browser.close()
    if overflowing:
        raise ValueError(f"imagini de distribuit al căror text depășește planșa: {overflowing}")
    return len(pages)


# True când ceva de pe planșă ajunge în subsol sau conținutul unei coloane a cardului (un titlu lung, un
# cuvânt lung) trece de marginea coloanei, măsurat după ce s-a încărcat fontul web. Numele regulamentelor
# ajung la peste 1.000 de caractere (32023R0605).
OVERFLOW_JS = """async () => {
  // Măsurat cu fontul web: până se încarcă, fontul de rezervă rupe rândurile în alte locuri.
  await document.fonts.ready;
  const foot = document.querySelector('.ib-foot');
  if (!foot) return false;
  const limit = foot.getBoundingClientRect().top + 1;
  // Tot ce nu este antet sau subsol: corpul planșelor din _infografic.html, elementele planșei sancțiunilor.
  for (const e of document.querySelectorAll('.board > :not(.ib-foot):not(.masthead), .board > :not(.ib-foot):not(.masthead) *')) {
    const r = e.getBoundingClientRect();
    if (r.height && r.bottom > limit) return true;
  }
  for (const col of document.querySelectorAll('.card-grid > *')) {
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
  return false;
}"""
