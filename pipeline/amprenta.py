"""Amprenta conținutului unei pagini, pentru data ultimei schimbări (lastmod în sitemap, dateModified în JSON-LD).

Pagina se schimbă zilnic ca text brut: data ediției, „preluat la …”, „verificat la …” și numărătorile față de azi
(„acum N zile”, „a N-a zi a penalității”). Acestea nu sunt schimbări de conținut, deci nu intră în amprentă:
- Elementele marcate în șabloane cu `data-volatil` se scot cu totul. Marcajul stă pe elementul <time> sau pe un
  strămoș al lui, niciodată înăuntru: atributul `datetime` intră în amprentă (lista albă de mai jos).
- Din <head> intră doar <title>, meta description și JSON-LD (fără `dateModified`, care e chiar rezultatul).
- Din <body> intră textul (cu spațiile normalizate) și, dintre atribute, numai `href`, `src` și `datetime`.
  Clasele, stilurile, aria-label și data-* nu intră: poziția benzii de valabilitate, clasele de prag și textele
  de copiat din butoane se schimbă cu ziua, iar informația lor e și în text.
- Fișierele de date pe care pagina le distribuie (`distribution` din Dataset) intră și ele, fără câmpurile de
  preluare (VOLATILE_KEYS): o schimbare care se vede doar în date schimbă și ea data paginii.

Ce se schimbă doar prin trecerea timpului, dar vede cititorul, rămâne schimbare reală: un termen care trece (stadiul,
„dată trecută / azi / dată viitoare”, următorul termen), o decizie care iese din „recente” (30 de zile), anul nou
(fereastra de pe Acasă), articolul principal de pe Acasă, poziția lui „Azi” între evenimentele cronologiei,
intrarea în vigoare sau expirarea unui act delegat.

AMPRENTA_V (pipeline/indexare.py) crește la orice schimbare a regulilor de aici, a marcajelor din șabloane sau a
meniului comun (textul lui intră în amprenta fiecărei pagini):
o amprentă calculată altfel nu se compară cu cea veche (vezi indexare.finalize).
"""

import csv
import hashlib
import io
import json
import os
import re
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from . import indexare

ATTRS = ("href", "src", "datetime")
DROP = ("script", "style", "template", "noscript")
SPACE = re.compile(r"\s+")


def _ld(head: Tag) -> list:
    """Grafurile JSON-LD ale paginii, fără `dateModified`."""
    out = []
    for tag in head.find_all("script", attrs={"type": "application/ld+json"}):
        data = json.loads(tag.string or "null")
        out.append(_strip_keys(data, {"dateModified"}))
    return out


def _strip_keys(value, keys: set[str], presence: frozenset = frozenset()):
    """Fără cheile `keys`, recursiv; cheile `presence` rămân doar ca „are o valoare” (True/False)."""
    if isinstance(value, dict):
        return {k: (v is not None if k in presence else _strip_keys(v, keys, presence))
                for k, v in value.items() if k not in keys}
    if isinstance(value, list):
        return [_strip_keys(v, keys, presence) for v in value]
    return value


def _body_parts(body: Tag) -> list[str]:
    """Textul și atributele din lista albă, în ordinea documentului, fără elementele volatile."""
    for tag in body.find_all(attrs={"data-volatil": True}):
        tag.decompose()
    for tag in body.find_all(DROP):
        tag.decompose()
    parts: list[str] = []
    for node in body.descendants:
        if isinstance(node, Comment):
            continue
        if isinstance(node, NavigableString):
            text = SPACE.sub(" ", str(node)).strip()
            if text:
                parts.append(text)
        elif isinstance(node, Tag):
            parts.extend(f"@{a}={node[a]}" for a in ATTRS if node.has_attr(a))
    return parts


def _data_file(path: Path) -> str:
    """Conținutul unui fișier de date fără câmpurile de preluare (JSON: recursiv; CSV: coloanele cu acel nume)."""
    if path.suffix == ".json":
        return indexare.json_text(_strip_keys(json.loads(path.read_text(encoding="utf-8")), indexare.VOLATILE_KEYS,
                                              indexare.PRESENCE_KEYS))
    text = path.read_text(encoding="utf-8")
    # Un câmp oricât de lung (de ex. un citat de termen) trebuie citit: limita implicită (128 KiB) ar opri build-ul.
    # Limita urcă numai cât fișierul, apoi revine; amprenta nu depinde de ea.
    limit = csv.field_size_limit()
    csv.field_size_limit(max(limit, len(text)))
    try:
        rows = list(csv.reader(io.StringIO(text, newline="")))
    finally:
        csv.field_size_limit(limit)
    if not rows:
        return ""
    keep = [i for i, name in enumerate(rows[0]) if name not in indexare.VOLATILE_KEYS]
    return "\n".join("\x1f".join(row[i] for i in keep if i < len(row)) for row in rows)


def distribution(ld: list) -> list[str]:
    """Adresele fișierelor de date din nodul Dataset al paginii (în ordinea din JSON-LD)."""
    nodes = [n for graph in ld for n in (graph if isinstance(graph, list) else graph.get("@graph", [graph]))]
    return [d["contentUrl"] for n in nodes if isinstance(n, dict) and n.get("@type") == "Dataset"
            for d in n.get("distribution", [])]


def parts(html: str, site: Path, base: str) -> tuple[list[str], bool]:
    """Bucățile din care se face amprenta și dacă pagina are Dataset."""
    soup = BeautifulSoup(html, "html.parser")
    head, body = soup.head, soup.body
    title = SPACE.sub(" ", head.title.get_text()).strip() if head and head.title else ""
    meta = head.find("meta", attrs={"name": "description"}) if head else None
    ld = _ld(head) if head else []
    out = [f"title={title}", f"description={(meta.get('content') or '').strip() if meta else ''}",
           f"ld={indexare.json_text(ld)}"]
    out += _body_parts(body) if body else []
    files = distribution(ld)
    for url in files:
        if not url.startswith(base + "/"):
            raise ValueError(f"fișier de date în afara site-ului: {url}")
        out.append(f"date:{url}={_data_file(site / url.removeprefix(base + '/'))}")
    return out, bool(files)


def fingerprint(html: str, site: Path, base: str) -> tuple[str, bool]:
    """Amprenta paginii (16 caractere hex) și dacă pagina are Dataset."""
    items, dataset = parts(html, site, base)
    return hashlib.sha256("\x1e".join(items).encode()).hexdigest()[:16], dataset


def _one(args: tuple[str, str, str, str]) -> tuple[str, str, bool]:
    page, url, site, base = args
    h, dataset = fingerprint(Path(page).read_text(encoding="utf-8"), Path(site), base)
    return url, h, dataset


def write_fingerprints(site: Path, urls: list[str], base: str) -> dict:
    """Scrie site/indexare-amprente.json cu amprenta fiecărei pagini din sitemap (`urls`); îl și întoarce."""
    jobs = [(str(indexare.page_file(site, u, base)), u, str(site), base) for u in urls]
    if len(jobs) < 50:
        results = [_one(j) for j in jobs]
    else:
        with ProcessPoolExecutor(max_workers=os.cpu_count() or 1) as pool:
            results = list(pool.map(_one, jobs, chunksize=16))
    data = {"versiune": indexare.VERSIUNE, "amprenta_v": indexare.AMPRENTA_V,
            "pagini": {u: {"h": h, "dataset": ds} for u, h, ds in results}}
    # Aceleași reguli ca la finalizarea din deploy (de ex. forma adreselor): o abatere oprește build-ul, în CI-ul
    # PR-ului, în loc să înghețe lastmod la fiecare publicare.
    indexare.validate(data, base, date.today(), manifest=False)
    (site / indexare.FINGERPRINTS).write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                                              encoding="utf-8")
    return data
