"""Data ultimei schimbări a fiecărei pagini (lastmod, dateModified) și lista pentru IndexNow.

Rulează în două locuri:
- La construire (pipeline/build.py), care importă de aici `json_text`, constantele și `write_fingerprints`. Build-ul
  scrie site/indexare-amprente.json (amprenta fiecărei pagini din sitemap, pipeline/amprenta.py), un sitemap fără
  <lastmod> și JSON-LD fără `dateModified`.
- În jobul `deploy` (daily.yml, publica.yml), sub blocarea grupului `pages`, ca script: `python3 -I indexare.py
  finalizeaza …`. Acolo nu există mediul proiectului (fără uv, fără PyPI), deci fișierul folosește numai biblioteca
  standard și nu are importuri relative. Starea de comparat este chiar cea servită atunci de site (indexare.json),
  deci o publicare intercalată (publica.yml între build-ul și deploy-ul rulării zilnice) nu strică datele.

Finalizarea scrie un director candidat (copie a lui site/) și nu atinge site/: workflow-ul îl pune în locul lui
site/ numai dacă finalizarea a reușit întreagă. Orice eșec lasă site-ul build-ului, fără date, publicabil.

Reguli (docs/operare.md, „Indexare”):
- starea servită validă: aceeași amprentă → lastmod-ul servit (null rămâne null); amprentă nouă sau pagină nouă →
  ziua publicării (Europe/Bucharest);
- absentă (404, prima publicare): lastmod null peste tot; datele apar odată cu primele schimbări reale;
- necunoscută (rețea, JSON invalid, versiune necunoscută): baza e rezerva citită de build, dacă e validă; altfel ca
  la absentă. IndexNow nu primește nimic;
- AMPRENTA_V diferit („migrare”): lastmod se păstrează pe fiecare adresă, amprentele se înlocuiesc, IndexNow nu
  primește nimic.
"""

import argparse
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

VERSIUNE = 1  # formatul fișierelor indexare.json / indexare-amprente.json
AMPRENTA_V = 2  # regulile amprentei (pipeline/amprenta.py, marcajele data-volatil din șabloane) și meniul comun (D-036)
MANIFEST = "indexare.json"
FINGERPRINTS = "indexare-amprente.json"
MAX_BYTES = 2_000_000
# Câmpurile datelor deschise care se schimbă la simpla reverificare (scoase din amprenta fișierelor de date).
VOLATILE_KEYS = frozenset({"preluat_la", "verificat_la", "registru_scanat_la", "registru_verificat_la",
                           "registru_preluat_la", "masuri_preluate_la",
                           "zile_fata_de_termen"})
# Datele unei reverificări lunare (Cellar tot fără text): în amprentă contează doar dacă sunt, nu ziua.
PRESENCE_KEYS = frozenset({"text_indisponibil_la", "text_prea_mare_la"})
HASH = re.compile(r"[0-9a-f]{16}")
# Calea unei pagini, după adresa site-ului: „/” sau segmente simple terminate cu „/” (fără „.”, „..”, „//”).
PATH = re.compile(r"/(?:[A-Za-z0-9_-][A-Za-z0-9._-]*/)*")
LD_BLOCK = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
SITEMAP_URL = re.compile(r"  <url><loc>([^<]*)</loc></url>\n")
INDEXNOW = "https://api.indexnow.org/indexnow"
INDEXNOW_BATCH = 10_000  # limita unei cereri IndexNow
KEY = re.compile(r"[A-Za-z0-9-]{8,128}")


def json_text(value) -> str:
    """JSON pentru un bloc <script>: UTF-8 ca atare, compact, cu <, > și & scăpate (nu poate închide blocul)."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


class Invalid(ValueError):
    pass


def _date(value: str, today: date) -> date:
    d = date.fromisoformat(value)
    if d.isoformat() != value or d > today:
        raise Invalid(f"dată invalidă: {value!r}")
    return d


def validate(data, base: str, today: date, *, manifest: bool = True) -> dict:
    """Manifestul (indexare.json) sau amprentele (indexare-amprente.json), verificate strict; Invalid altfel."""
    if not isinstance(data, dict) or not isinstance(data.get("pagini"), dict):
        raise Invalid("formă necunoscută")
    for key in ("versiune", "amprenta_v"):
        if type(data.get(key)) is not int:  # nu bool: True == 1
            raise Invalid(f"{key} lipsește sau nu e un întreg")
    if data["versiune"] != VERSIUNE:
        raise Invalid(f"versiune necunoscută: {data['versiune']}")
    if base + "/" not in data["pagini"]:  # Acasă e mereu în sitemap: un manifest fără ea nu e al site-ului
        raise Invalid("lipsește prima pagină")
    for url, entry in data["pagini"].items():
        if not isinstance(url, str) or not url.startswith(base + "/") or not PATH.fullmatch(url[len(base):]) \
                or any(seg in (".", "..") for seg in url[len(base):].split("/")):
            raise Invalid(f"adresă invalidă: {url!r}")
        if not isinstance(entry, dict) or not isinstance(entry.get("h"), str) or not HASH.fullmatch(entry["h"]):
            raise Invalid(f"amprentă invalidă la {url}")
        if manifest:
            if set(entry) != {"h", "lastmod"}:
                raise Invalid(f"câmpuri neașteptate la {url}")
            if entry["lastmod"] is not None:
                if not isinstance(entry["lastmod"], str):
                    raise Invalid(f"lastmod invalid la {url}")
                _date(entry["lastmod"], today)
        elif set(entry) != {"h", "dataset"} or not isinstance(entry["dataset"], bool):
            raise Invalid(f"câmpuri neașteptate la {url}")
    return data


def load(path: Path | None, base: str, today: date, *, manifest: bool = True) -> dict | None:
    """Fișierul de la `path`, validat; None dacă lipsește sau nu e valid."""
    if path is None or not path.is_file() or path.stat().st_size > MAX_BYTES:
        return None
    try:
        return validate(json.loads(path.read_text(encoding="utf-8")), base, today, manifest=manifest)
    except (Invalid, ValueError, TypeError):
        return None


def lastmods(current: dict, previous: dict | None, today: date) -> tuple[dict, str]:
    """Manifestul nou din amprentele build-ului și starea anterioară; al doilea element: valid, absent sau migrare."""
    pages = current["pagini"]
    if previous is None:
        return {u: {"h": e["h"], "lastmod": None} for u, e in pages.items()}, "absent"
    old = previous["pagini"]
    if previous["amprenta_v"] != current["amprenta_v"]:
        return {u: {"h": e["h"], "lastmod": old[u]["lastmod"] if u in old else today.isoformat()}
                for u, e in pages.items()}, "migrare"
    return {u: {"h": e["h"], "lastmod": old[u]["lastmod"] if u in old and old[u]["h"] == e["h"] else today.isoformat()}
            for u, e in pages.items()}, "valid"


def changed(new: dict, previous: dict) -> list[str]:
    """Adresele noi, schimbate sau dispărute față de starea anterioară (pentru IndexNow), sortate."""
    old = previous["pagini"]
    urls = {u for u, e in new.items() if u not in old or old[u]["h"] != e["h"]} | (old.keys() - new.keys())
    return sorted(urls)


def _sitemap(text: str, entries: dict) -> str:
    seen: set[str] = set()

    def one(m: re.Match) -> str:
        url = m.group(1).replace("&amp;", "&")
        if url not in entries or url in seen:
            raise Invalid(f"adresă din sitemap fără amprentă sau repetată: {url}")
        seen.add(url)
        lm = entries[url]["lastmod"]
        return f"  <url><loc>{m.group(1)}</loc><lastmod>{lm}</lastmod></url>\n" if lm else m.group(0)

    out = SITEMAP_URL.sub(one, text)
    if seen != entries.keys():
        raise Invalid(f"sitemap-ul are {len(seen)} adrese, amprentele {len(entries)}")
    # Fiecare <url> trebuie să fi trecut prin înlocuire: unul scris altfel (alt rând, alt spațiu) ar rămâne fără
    # lastmod fără să se vadă. Sitemap-ul e scris de build-ul nostru, deci parserul standard ajunge.
    try:
        root = ET.fromstring(out.encode("utf-8"))  # noqa: S314 (fișierul build-ului, nu intrare din afară)
    except ET.ParseError as e:
        raise Invalid(f"sitemap-ul nu e XML bine format: {e}") from None
    if root.tag != f"{{{SITEMAP_NS}}}urlset":
        raise Invalid(f"sitemap-ul nu e un urlset: {root.tag}")
    urls = root.findall(f"{{{SITEMAP_NS}}}url")
    locs = [u.findtext(f"{{{SITEMAP_NS}}}loc") for u in urls]
    if len(urls) != len(seen) or set(locs) != seen:
        raise Invalid(f"sitemap-ul are {len(urls)} elemente <url>, recunoscute {len(seen)}")
    for u in urls:  # plasă: după înlocuire, fiecare <url> recunoscut are lastmod-ul lui
        lm = u.findtext(f"{{{SITEMAP_NS}}}lastmod")
        if lm != entries[u.findtext(f"{{{SITEMAP_NS}}}loc")]["lastmod"]:
            raise Invalid(f"lastmod nepus la {u.findtext(f'{{{SITEMAP_NS}}}loc')}")
    return out


def _with_modified(node: dict, value: str) -> dict:
    """Nodul Dataset cu `dateModified`, pus după `publisher` (locul lui de la randare)."""
    out = {}
    for k, v in node.items():
        if k != "dateModified":
            out[k] = v
        if k == "publisher":
            out["dateModified"] = value
    if "dateModified" not in out:
        out["dateModified"] = value
    return out


def _dataset_page(html: str, lastmod: str | None) -> str:
    """Pagina cu `dateModified` pus pe nodul Dataset; numai acel câmp se schimbă. Exact un bloc, exact un Dataset."""
    blocks = LD_BLOCK.findall(html)
    if len(blocks) != 1:
        raise Invalid(f"{len(blocks)} blocuri ld+json pe o pagină cu Dataset")
    data = json.loads(blocks[0])
    graph = data.get("@graph") if isinstance(data, dict) else None
    if not isinstance(graph, list):
        raise Invalid("JSON-LD fără @graph")
    datasets = [i for i, n in enumerate(graph) if isinstance(n, dict) and n.get("@type") == "Dataset"]
    if len(datasets) != 1:
        raise Invalid(f"{len(datasets)} noduri Dataset")
    i = datasets[0]
    node = dict(graph[i])
    node.pop("dateModified", None)
    graph = [*graph[:i], _with_modified(node, lastmod) if lastmod else node, *graph[i + 1:]]
    text = json_text({**data, "@graph": graph})
    start = html.index('<script type="application/ld+json">') + len('<script type="application/ld+json">')
    return html[:start] + text + html[start + len(blocks[0]):]


def page_file(site: Path, url: str, base: str) -> Path:
    rel = url.removeprefix(base + "/")
    return site / rel / "index.html"


def _inside(candidate: Path, path: Path) -> Path:
    """`path`, numai dacă e un fișier obișnuit (nu o legătură) aflat chiar în `candidate`; Invalid altfel."""
    if not path.is_symlink() and not path.exists():
        raise Invalid(f"fișierul lipsește: {path}")
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(candidate.resolve()):
        raise Invalid(f"fișier în afara candidatului sau legătură: {path}")
    return path


def finalize(site: Path, candidate: Path, previous: dict | None, today: date, base: str) -> tuple[dict, str, list[str]]:
    """Scrie candidatul (copie a lui `site` cu lastmod, dateModified și indexare.json); întoarce manifestul, starea
    finală și lista IndexNow. `site` nu se atinge; la orice eroare candidatul se șterge."""
    current = load(site / FINGERPRINTS, base, today, manifest=False)
    if current is None:
        raise Invalid(f"{FINGERPRINTS} lipsește sau e invalid")
    if candidate.exists():
        raise Invalid(f"{candidate} există deja")
    pages, state = lastmods(current, previous, today)
    try:
        shutil.copytree(site, candidate, symlinks=True)
        (candidate / FINGERPRINTS).unlink()
        sitemap = _inside(candidate, candidate / "sitemap.xml")
        sitemap.write_text(_sitemap(sitemap.read_text(encoding="utf-8"), pages), encoding="utf-8")
        for url, entry in current["pagini"].items():
            # Fiecare pagină cu lastmod trebuie să existe, ca fișier obișnuit al candidatului: altfel s-ar anunța o
            # pagină absentă (paza din `aplica` nu o vede, fiindcă lipsește din ambele dosare).
            f = _inside(candidate, page_file(candidate, url, base))
            if entry["dataset"]:
                f.write_text(_dataset_page(f.read_text(encoding="utf-8"), pages[url]["lastmod"]), encoding="utf-8")
        manifest = {"versiune": VERSIUNE, "amprenta_v": current["amprenta_v"], "pagini": pages}
        validate(manifest, base, today)
        # Creare exclusivă: o legătură sau un fișier cu acest nume, deja în candidat, oprește finalizarea.
        text = json.dumps(manifest, ensure_ascii=False, separators=(",", ":"))
        size = len(text.encode("utf-8"))
        if size > MAX_BYTES:  # aceeași limită ca la citire: altfel rularea următoare îl refuză
            raise Invalid(f"{MANIFEST} ar fi prea mare ({size} octeți, limita {MAX_BYTES})")
        try:
            with open(candidate / MANIFEST, "x", encoding="utf-8") as f:
                f.write(text)
        except FileExistsError:
            raise Invalid(f"{MANIFEST} există deja în candidat (fișier sau legătură)") from None
    except BaseException:
        shutil.rmtree(candidate, ignore_errors=True)
        raise
    urls = changed(pages, previous) if state == "valid" else []
    return manifest, state, urls


def submit(urls: list[str], key: str, base: str, *, endpoint: str = INDEXNOW, timeout: float = 20,
           opener=urllib.request.urlopen) -> list[int]:
    """Trimite adresele la IndexNow, în loturi; întoarce codul HTTP al fiecărui lot (0: fără răspuns).
    200 și 202 înseamnă primit; 403: cheia nu se potrivește cu fișierul de pe site; 422: adrese din alt domeniu;
    429: prea multe cereri. Nu reîncearcă: lista se pierde, iar paginile rămân în sitemap cu lastmod."""
    if not KEY.fullmatch(key):
        raise Invalid("cheia IndexNow nu are forma cerută")
    host = urlsplit(base).hostname
    codes = []
    for i in range(0, len(urls), INDEXNOW_BATCH):
        body = json.dumps({"host": host, "key": key, "keyLocation": f"{base}/{key}.txt",
                           "urlList": urls[i:i + INDEXNOW_BATCH]}).encode()
        req = urllib.request.Request(endpoint, data=body, method="POST",  # noqa: S310 (adresă fixă, https)
                                     headers={"Content-Type": "application/json; charset=utf-8"})
        try:
            with opener(req, timeout=timeout) as resp:
                codes.append(resp.status)
        except urllib.error.HTTPError as e:
            codes.append(e.code)
        except (urllib.error.URLError, TimeoutError, OSError):
            codes.append(0)
    return codes


def _output(**values: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            f.writelines(f"{k}={v}\n" for k, v in values.items())


def _send(path: Path, base: str) -> int:
    key = os.environ.get("INDEXNOW_KEY", "")
    if not KEY.fullmatch(key):
        print("::warning::INDEXNOW_KEY lipsește sau nu are forma cerută; nu se trimite nimic")
        return 0
    urls = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(urls, list) or not all(isinstance(u, str) and u.startswith(base + "/") for u in urls):
        raise Invalid("lista IndexNow nu e o listă de adrese ale site-ului")
    if not urls:
        print("IndexNow: nicio pagină schimbată")
        return 0
    codes = submit(urls, key, base)
    print(f"IndexNow: {len(urls)} adrese, răspunsuri {codes}")
    if any(c not in (200, 202) for c in codes):
        print(f"::warning::IndexNow a răspuns {codes} (403: cheia; 422: adresele; 429: prea des)")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="indexare.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("finalizeaza", help="lastmod, dateModified și indexare.json într-un director candidat")
    f.add_argument("--site", type=Path, required=True)
    f.add_argument("--candidat", type=Path, required=True)
    f.add_argument("--stare", choices=["valid", "absent", "necunoscut"], required=True)
    f.add_argument("--anterior", type=Path)
    f.add_argument("--rezerva", type=Path)
    f.add_argument("--azi", type=date.fromisoformat, required=True)
    f.add_argument("--baza", required=True, help="adresa site-ului, fără „/” la sfârșit")
    f.add_argument("--lista", type=Path, required=True, help="unde se scrie lista IndexNow (JSON)")
    v = sub.add_parser("valideaza", help="iese cu 0 numai dacă fișierul e un indexare.json valid")
    v.add_argument("fisier", type=Path)
    v.add_argument("--azi", type=date.fromisoformat, required=True)
    v.add_argument("--baza", required=True)
    t = sub.add_parser("trimite", help="trimite lista finalizării la IndexNow (cheia din INDEXNOW_KEY)")
    t.add_argument("--lista", type=Path, required=True)
    t.add_argument("--baza", required=True)
    a = p.parse_args(argv)
    if a.cmd == "valideaza":
        return 0 if load(a.fisier, a.baza, a.azi) is not None else 1
    if a.cmd == "trimite":
        return _send(a.lista, a.baza)
    previous, note = None, ""
    if a.stare == "valid":
        previous = load(a.anterior, a.baza, a.azi)
        if previous is None:
            note = "starea servită nu a trecut validarea; se folosește rezerva"
    if a.stare == "necunoscut" or (a.stare == "valid" and previous is None):
        previous = load(a.rezerva, a.baza, a.azi)
        degraded = True
    else:
        degraded = False
    a.lista.write_text("[]", encoding="utf-8")
    _, state, urls = finalize(a.site, a.candidat, previous, a.azi, a.baza)
    if degraded:
        state, urls = "degradat", []
    a.lista.write_text(json.dumps(urls), encoding="utf-8")
    _output(stare_finala=state, adrese=str(len(urls)))
    print(f"indexare: {state}, {len(urls)} adrese pentru IndexNow" + (f" ({note})" if note else ""))
    if state != "valid":
        print(f"::notice::indexare: stare {state}; IndexNow nu primește nimic")
    return 0


if __name__ == "__main__":
    sys.exit(main())
