"""Varianta Markdown a paginilor, pentru agenții AI care cer `Accept: text/markdown`.

Pasul de la sfârșitul construirii (build_site): lângă fiecare pagină index.html se scrie un index.md cu
conținutul din <main> și din subsolul paginii (unde stau sursele și ziua preluării lor), fără antet, meniu, subsol, scripturi, imagini SVG și controale de formular, iar în
<head>-ul paginii intră <link rel="alternate" type="text/markdown" href="index.md"> spre el (relativ, ca o
publicare de previzualizare să trimită la propriul ei fișier). Funcția Pages din
templates/_worker.mjs (copiată ca site/_worker.js) servește index.md când cererea o cere; browserele primesc
HTML-ul ca până acum.

- Antetul YAML are titlul, descrierea și adresa canonică a paginii, ca un agent să știe ce a citit și de unde.
- Legăturile relative devin adrese absolute din SITE_URL (fișierul se citește fără pagina din jur); cele spre
  un loc din aceeași pagină („#…”) rămân doar text, pentru că Markdown-ul nu are ancorele HTML-ului.
- Planșele (infografic*.html) și 404.html nu primesc variantă Markdown: nu sunt pagini de citit.
- Paginile mari (Proceduri, Regulamente, ~1–2 MB) se convertesc în paralel, câte una pe proces.
"""

import os
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from urllib.parse import urljoin

import yaml
from bs4 import BeautifulSoup, NavigableString
from markdownify import MarkdownConverter

# Ce nu se citește: cod, desene, controalele filtrelor și ale temei, cadrele încorporate, navigarea.
DROP = ["script", "style", "svg", "button", "form", "select", "input", "textarea", "label", "iframe", "template",
        "noscript", "nav", "img", "picture", "canvas"]
# Elemente scrise lipite în HTML (aranjate de CSS unul lângă altul) care în text au nevoie de un spațiu între ele;
# „button” e aici ca spațiul să rămână și după ce butonul e scos.
INLINE = {"a", "span", "small", "time", "strong", "b", "em", "i", "abbr", "code", "button"}
MAIN = re.compile(r"<main\b.*?</main>", re.S)
FOOTER = re.compile(r'<footer class="site-footer".*?</footer>', re.S)
HEAD = re.compile(r"<head\b.*?</head>", re.S)
H1 = re.compile(r"<h1\b[^>]*>.*?</h1>", re.S)


def _meta(head: BeautifulSoup) -> tuple[str, str]:
    title = head.title.get_text(" ", strip=True) if head.title else ""
    tag = head.find("meta", attrs={"name": "description"})
    return title, (tag.get("content") or "").strip() if tag else ""


def to_markdown(html: str, url: str) -> str:
    """Markdown-ul paginii `html`, publicată la adresa `url` (cu „/” la sfârșit)."""
    main = MAIN.search(html)
    if main is None:
        raise ValueError(f"{url}: pagina nu are <main>")
    head = BeautifulSoup(HEAD.search(html).group(0) if HEAD.search(html) else "", "html.parser")
    title, description = _meta(head)
    footer = FOOTER.search(html)
    if footer is None:  # pe prima pagină, subsolul poartă sursele cifrelor și ziua preluării lor
        raise ValueError(f"{url}: pagina nu are <footer class=\"site-footer\">")
    # Pe Acasă titlul paginii (h1) e descriptorul din antet, în afara lui <main>: Markdown-ul îl ia ca „# ” în cap.
    h1 = H1.search(html)
    lead = h1.group(0) if h1 and not H1.search(main.group(0)) else ""
    soup = BeautifulSoup(lead + main.group(0) + footer.group(0), "html.parser")
    # Spațiile dintre elementele lipite se pun înainte de a desface legăturile interne și de a scoate butoanele:
    # după aceea vecinul ar fi text, iar cuvintele s-ar lipi („Comisiei EuropeneDistribuie”).
    for tag in soup.find_all(INLINE):
        nxt = tag.next_sibling
        if nxt is not None and not isinstance(nxt, NavigableString) and nxt.name in INLINE:
            tag.insert_after(NavigableString(" "))
    for tag in soup.find_all(DROP):
        tag.decompose()
    # .ro-quick: reperul de pe telefon, care repetă panoul României; .lead-resume și .snapshot-sources: rezumatul și zilele
    # surselor de pe Acasă, repetate pentru telefon (D-033); .press-as-of-narrow: „Date la …” de pe /presa/,
    # repetat sub pachet pentru telefon; .dec-link: legătura unei decizii la ea însăși;
    # .infog-matrix: matricea cu tipul pe rândul lui, pe care un tabel Markdown nu o poate reda (rămâne lista pe tipuri, D-029);
    # .infog-quote: textul de copiat, care repetă pagina;
    # .infog-table: tabelul de lipit, care repetă lista deciziilor (.infog-cases, datele cronologiei, rămâne);
    # .infog-tl*, .infog-to-timeline: graficul cronologiei, legenda lui și saltul la el, fără rost într-un text
    for tag in soup.select('[hidden], [aria-hidden="true"], .ro-quick, .lead-resume, .snapshot-sources, .press-as-of-narrow, '
                           '.dec-link, .infog-table:not(.infog-cases), '
                           '.infog-tl-legend, .infog-tl, .infog-to-timeline, .infog-matrix, .infog-quote'):
        tag.decompose()
    # O lămurire (<small>) lipită de textul dinaintea ei stă în pagină pe rândul ei; în text i-ar continua cifra („62” și
    # „36 la …” ar da „6236 la …”). După scoaterea celor ascunse, iar una care își aduce punctul nu mai primește altul.
    for tag in soup.find_all("small"):
        prev = tag.previous_sibling
        if isinstance(prev, NavigableString) and prev.strip() and not prev[-1].isspace():
            tag.insert_before(NavigableString(" " if tag.get_text(strip=True)[:1] in ("·", "") else " · "))
    for a in soup.find_all("a"):
        href = (a.get("href") or "").strip()
        if not href or href.startswith("#"):
            a.unwrap()
        else:
            a["href"] = urljoin(url, href)
    body = MarkdownConverter(heading_style="ATX", bullets="-").convert_soup(soup)
    body = re.sub(r"[ \t]+\n", "\n", body)
    body = re.sub(r"(?<=\S) {2,}(?=\S)", " ", body)  # spațiile duble rămase după butoanele scoase
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    front = yaml.safe_dump({"title": title, "description": description, "url": url},
                           allow_unicode=True, sort_keys=False, width=10_000)
    return f"---\n{front}---\n\n{body}\n"


def _write_one(args: tuple[str, str, str]) -> None:
    page, url = args
    path = Path(page)
    html = path.read_text()
    (path.parent / "index.md").write_text(to_markdown(html, url))
    if html.count("</head>") != 1:
        raise ValueError(f"{page}: nu are un singur </head>")
    link = '<link rel="alternate" type="text/markdown" href="index.md">'
    path.write_text(html.replace("</head>", f"{link}\n</head>"))


def write_markdown(site: Path, base: str) -> int:
    """Scrie index.md lângă fiecare pagină index.html din `site` (fără 404.html); întoarce câte a scris."""
    jobs = []
    for page in sorted(site.rglob("index.html")):
        folder = page.parent.relative_to(site).as_posix()
        url = f"{base}/" if folder == "." else f"{base}/{folder}/"
        jobs.append((str(page), url))
    if len(jobs) < 50:
        for job in jobs:
            _write_one(job)
    else:
        with ProcessPoolExecutor(max_workers=os.cpu_count() or 1) as pool:
            list(pool.map(_write_one, jobs, chunksize=16))
    return len(jobs)
