"""Sintezele oficiale EUR-Lex ("Sinteze ale legislației UE") ale directivelor urmărite, în română.

Rezumatele în limbaj simplu din content/summaries.yaml sunt scrise pornind de la acestea, acolo unde
există una în română, altfel de la textul directivei înseși (data/raw/texts/). Cellar leagă o sinteză
de actul pe care îl rezumă (cdm:summary_summarizes_work) și îi servește XHTML-ul românesc (144 din cele
168 cu o sinteză, la 2026-11-01; celelalte nu au niciuna în română, deci sursa este textul lor); o sinteză
se arhivează o singură dată, comprimată, în data/raw/summaries/<celex>.<n>.ron.xhtml.gz (o directivă poate
avea mai multe).

    uv run python -m pipeline.lsu          # arhivează sintezele care nu sunt încă arhivate
"""

import gzip
import html
import json
import re
from pathlib import Path

import httpx

from . import cellar

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "data" / "raw" / "summaries"
QUERY = """PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
SELECT DISTINCT ?c ?i WHERE {{
  VALUES ?c {{ {values} }}
  ?w cdm:resource_legal_id_celex ?c . ?s cdm:summary_summarizes_work ?w .
  ?e cdm:expression_belongs_to_work ?s ; cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/RON> .
  ?m cdm:manifestation_manifests_expression ?e ; cdm:manifestation_type "xhtml5"^^<http://www.w3.org/2001/XMLSchema#string> .
  ?i cdm:item_belongs_to_manifestation ?m .
}}"""


def url(celex: str) -> str:
    """Pagina sintezei pe EUR-Lex, legătura pe care o citează site-ul."""
    return f"https://eur-lex.europa.eu/legal-content/RO/LSU/?uri=CELEX:{celex}"


def archived(celex: str) -> list[Path]:
    """Sintezele arhivate ale unei directive; niciuna până nu există prima, care se scrie ultima."""
    if not (FOLDER / f"{celex}.1.ron.xhtml.gz").exists():
        return []
    return sorted(FOLDER.glob(f"{celex}.*.ron.xhtml.gz"))


def fetch_missing(client: httpx.Client, celexes: list[str]) -> list[str]:
    """Arhivează sintezele românești ale directivelor care nu au niciuna arhivată; întoarce directivele
    preluate."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    todo = sorted({c for c in celexes if not archived(c)})
    if not todo:
        return []
    def query(celexes: list[str]) -> str:
        return QUERY.format(values=" ".join(f'"{c}"^^<http://www.w3.org/2001/XMLSchema#string>' for c in celexes))

    found: dict[str, list[str]] = {}
    for b in cellar.run_chunked(client, query, todo)["results"]["bindings"]:
        found.setdefault(b["c"]["value"], []).append(b["i"]["value"])  # fișierul: DOC_1, uneori DOC_2
    fetched = []
    # Numai directivele din întrebare: CELEX-ul propriu al unui răspuns nu ajunge niciodată la curățarea
    # de mai jos.
    for celex in todo:
        items = found.get(celex)
        if not items:
            continue
        docs = []
        for item in sorted(set(items)):
            doc = client.get(item, follow_redirects=True, timeout=180)
            if doc.status_code != 200 or b"<html" not in doc.content[:2000]:
                raise ValueError(f"{celex}: sinteza {item} a întors HTTP {doc.status_code}")
            docs.append(doc.content)
        # primul fișier marchează directiva ca terminată: fiecare fișier se scrie întâi integral, iar primul se
        # redenumește ultimul; ce a lăsat o rulare întreruptă (părți, sau fișiere ulterioare fără un prim fișier)
        # se șterge înainte
        for old in FOLDER.glob(f"{celex}.*.ron.xhtml.gz*"):
            old.unlink()
        parts = []
        for n, content in enumerate(docs, 1):
            part = FOLDER / f"{celex}.{n}.ron.xhtml.gz.part"
            part.write_bytes(gzip.compress(content))
            parts.append(part)
        for part in reversed(parts):
            part.rename(part.with_suffix(""))
        fetched.append(celex)
    return fetched


def text(path: Path) -> str:
    """O sinteză ca text simplu, cu fiecare titlu pe rândul lui."""
    page = gzip.decompress(path.read_bytes()).decode("utf-8")
    page = re.sub(r"<(script|style)\b.*?</\1>", "", page, flags=re.S)
    page = re.sub(r"</?(p|h\d|li|div|tr|br)\b[^>]*>", "\n", page)
    page = html.unescape(re.sub(r"<[^>]+>", " ", page))
    return "\n".join(" ".join(line.split()) for line in page.splitlines() if line.strip())


if __name__ == "__main__":
    celexes = sorted(json.loads(p.read_text())["directive"]["celex"] for p in (ROOT / "data" / "processed").glob("3*.json"))
    with httpx.Client() as client:
        got = fetch_missing(client, celexes)
    print(f"directive ale căror sinteze au fost arhivate: {len(got)}; "
          f"{sum(1 for c in celexes if archived(c))} din {len(celexes)} au una")
