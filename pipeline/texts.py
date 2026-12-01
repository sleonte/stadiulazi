"""Textul românesc oficial al fiecărui act urmărit (directivă sau regulament), din Cellar, și fraza care
stabilește fiecare dată.

HTML-ul EUR-Lex stă în spatele unei verificări anti-bot; Cellar servește deschis același XHTML derivat din
Formex. Textul unui act nu se schimbă după publicare, deci se preia o singură dată și se arhivează
comprimat în data/raw/texts/. Articolele și alineatele au id-uri stabile: id="art_5" și id="005.001"
(art. 5 alin. (1)).
"""

import gzip
import json
import re
import xml.etree.ElementTree as ET  # numai tipurile și ParseError; textul se citește cu defusedxml
from datetime import date
from pathlib import Path

import httpx
from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring as safe_fromstring

from . import cellar

TEXT_URL = "https://publications.europa.eu/resource/celex/{celex}"
MONTHS_RO = [
    "ianuarie", "februarie", "martie", "aprilie", "mai", "iunie",
    "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie",
]
# O frază se termină la . ; sau : înaintea unei majuscule sau a unui număr de alineat precum "(2)".
SENTENCE_END = re.compile(r"(?<=[.;:])\s+(?=[A-ZĂÂÎȘȚŞŢ(])")


def path(folder: Path, celex: str) -> Path:
    return folder / f"{celex}.ron.xhtml.gz"


UNAVAILABLE = "unavailable.json"  # {celex: data la care Cellar nu a avut ultima oară XHTML românesc}, păstrat cu textele
RETRY_UNAVAILABLE_DAYS = 30


def unavailable(folder: Path) -> dict[str, date]:
    f = folder / UNAVAILABLE
    return {c: date.fromisoformat(d) for c, d in json.loads(f.read_text()).items()} if f.exists() else {}


def too_large(folder: Path) -> dict[str, date]:
    f = folder / TOO_LARGE
    return {c: date.fromisoformat(d) for c, d in json.loads(f.read_text()).items()} if f.exists() else {}


def due(folder: Path, celexes: list[str], today: date) -> list[str]:
    """Cele nearhivate încă, fără cele pentru care Cellar nu a avut text în ultimele 30 de zile (31962R0031
    nu are: întrebarea la fiecare rulare ar ocupa degeaba un loc din cota zilnică)."""
    missing = unavailable(folder) | too_large(folder)
    return [c for c in celexes if not path(folder, c).exists()
            and not (c in missing and (today - missing[c]).days < RETRY_UNAVAILABLE_DAYS)]


# Unele texte își au imaginile în text, în base64 în src-ul lui <img>: 237 din cei 238 MB ai 32024R0351
# (2026-11-19), 156 MB comprimat, peste limita GitHub de 100 MB pe fișier, așa că ramura data a refuzat
# starea zilei. Aici se citesc numai textul și id-urile (citate, titluri), deci datele unei imagini se
# elimină înainte de arhivare (src=""). La 2026-11-19, fiecare URI de date din cele 1.166 de texte
# arhivate era un <img src>, și niciun text nu avea CDATA; unul care are este lăsat cum este (un <img>
# scris în CDATA este text), supus în continuare limitei MAX_ARCHIVE. Se caută o etichetă <img> întreagă,
# cu fiecare atribut citit ca o singură valoare între ghilimele, astfel că o potrivire nu poate începe în
# interiorul unei valori (un "<" brut nu poate sta acolo în XML) și se golește numai atributul src însuși.
_QUOTED = rb"""(?:"[^"]*"|'[^']*')"""
IMG_TAG = re.compile(rb"<img(?:\s+[^\s=<>/\"']+\s*=\s*" + _QUOTED + rb")*\s*/?>", re.IGNORECASE)
# (?<!\s): un atribut începe la începutul unui șir de spații albe, așa că un șir lung dinaintea lui "/>"
# este parcurs o singură dată, nu din fiecare poziție a lui (pătratic: 16K spații au durat 1.3 s).
_ATTR = re.compile(rb"(?<!\s)(\s+)([^\s=<>/\"']+)(\s*=\s*)(" + _QUOTED + rb")")
# Mărimea comprimată peste care un text nu se arhivează, după strip_images (care poate păstra imaginile);
# GitHub avertizează peste 50 MB și refuză 100 MB: scris în raport și înregistrat în TOO_LARGE, cerut din
# nou după 30 de zile.
MAX_ARCHIVE = 50_000_000
TOO_LARGE = "too_large.json"  # {celex: data la care un text a fost refuzat pentru mărime}; nu "unavailable": Cellar îl avea


def _drop_data_src(tag: re.Match) -> bytes:
    def attr(m: re.Match) -> bytes:
        name, value = m.group(2), m.group(4)
        if name.lower() == b"src" and value[1:6].lower() == b"data:":
            return m.group(1) + m.group(2) + m.group(3) + value[:1] * 2
        return m.group(0)
    return _ATTR.sub(attr, tag.group(0))


def strip_images(content: bytes) -> bytes:
    """`content` fără datele imaginilor din text. Neschimbat când are CDATA sau când rezultatul nu poate
    fi citit ca XML (inclusiv un text care nu putea fi citit nici înainte)."""
    if b"<![CDATA[" in content:
        return content
    thin = IMG_TAG.sub(_drop_data_src, content)
    if thin == content:
        return content
    try:
        safe_fromstring(thin)
    except (ET.ParseError, DefusedXmlException):
        return content
    return thin


def _write(target: Path, data: bytes) -> None:
    """Scrie printr-un fișier temporar, ca o rulare întreruptă să nu lase niciodată o arhivă trunchiată."""
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(target)


def slim(folder: Path) -> list[str]:
    """Elimină datele imaginilor din textele arhivate înainte de strip_images; întoarce textele rescrise.
    Citește fiecare text arhivat (cam 2 s pentru 1.166 la 2026-11-19)."""
    out = []
    for f in sorted(folder.glob("*.ron.xhtml.gz")):
        raw = gzip.decompress(f.read_bytes())
        if (thin := strip_images(raw)) != raw:
            _write(f, gzip.compress(thin))
            out.append(f.name.removesuffix(".ron.xhtml.gz"))
    return out


def fetch_missing(client: httpx.Client, folder: Path, celexes: list[str], today: date | None = None) -> list[str]:
    """Descarcă textul românesc al fiecărui act nearhivat încă; întoarce actele preluate. Un act pentru
    care Cellar nu are text se înregistrează în unavailable.json, unul peste MAX_ARCHIVE după strip_images
    în too_large.json (cu `today`); oricare dintre ele se cere din nou după 30 de zile."""
    folder.mkdir(parents=True, exist_ok=True)
    today = today or date.today()
    missing = unavailable(folder)
    refused = too_large(folder)
    fetched = []
    for celex in due(folder, celexes, today):
        target = path(folder, celex)
        r = cellar.request(
            client, "GET", TEXT_URL.format(celex=celex),
            headers={"Accept": "application/xhtml+xml", "Accept-Language": "ron"},
            follow_redirects=True,
            timeout=180,
        )
        if r.status_code != 200 or b"<html" not in r.content[:2000]:
            print(f"{celex}: niciun text românesc XHTML de la Cellar (HTTP {r.status_code}); datele rămân fără citat")
            if r.status_code in (200, 404):  # un răspuns, nu o pană: nu se mai cere 30 de zile
                missing[celex] = today
                refused.pop(celex, None)  # câte un singur motiv: o dată de refuz mai veche nu trebuie să scurteze așteptarea
            continue
        packed = gzip.compress(strip_images(r.content))
        if len(packed) > MAX_ARCHIVE:
            print(f"{celex}: textul românesc comprimat are {len(packed) / 1e6:.0f} MB (datele imaginilor din text "
                  f"eliminate unde s-a putut), peste {MAX_ARCHIVE / 1e6:.0f} MB; nu se arhivează, datele rămân fără citat")
            refused[celex] = today
            missing.pop(celex, None)
            continue
        _write(target, packed)
        missing.pop(celex, None)
        refused.pop(celex, None)
        fetched.append(celex)
    (folder / UNAVAILABLE).write_text(json.dumps({c: d.isoformat() for c, d in sorted(missing.items())}, indent=1))
    if refused or (folder / TOO_LARGE).exists():
        (folder / TOO_LARGE).write_text(json.dumps({c: d.isoformat() for c, d in sorted(refused.items())}, indent=1))
    return fetched


def load(folder: Path, celex: str) -> ET.Element | None:
    target = path(folder, celex)
    if not target.exists():
        return None
    try:
        return safe_fromstring(gzip.decompress(target.read_bytes()))
    except (ET.ParseError, DefusedXmlException):
        return None


# Numărul și titlul unui articol ("Articolul 12", "Transpunere") nu fac parte din ce spune el.
TITLE_CLASSES = {"oj-ti-art", "oj-sti-art", "ti-art", "sti-art"}  # marcajul actual și cel dinainte de 2016 al JO


def _text(el: ET.Element) -> str:
    def walk(e: ET.Element):
        if e.get("class") in TITLE_CLASSES:
            if e.tail:
                yield e.tail
            return
        if e.text:
            yield e.text
        for child in e:
            yield from walk(child)
        if e is not el and e.tail:
            yield e.tail
    return " ".join("".join(walk(el)).split())


def _by_id(root: ET.Element, wanted: str) -> ET.Element | None:
    return next((el for el in root.iter() if el.get("id") == wanted), None)


def date_ro(d: date) -> str:
    return f"{d.day} {MONTHS_RO[d.month - 1]} {d.year}"


PARAGRAPH_ID = re.compile(r"^(\d{3})\.(\d{3})$")


# Frazele unui citat care nu se succedă în text sunt unite cu acest semn.
GAP = " […] "


def _sentences_with(text: str, d: date) -> str | None:
    """Frazele din `text` care scriu explicit `d`, cuvânt cu cuvânt; un gol între două dintre ele este marcat."""
    when = date_ro(d)
    # "1 iulie 2024", nu "11 iulie 2024"
    hits = [(i, s) for i, s in enumerate(SENTENCE_END.split(text)) if re.search(rf"(?<!\d){re.escape(when)}", s)]
    if not hits:
        return None
    out = hits[0][1]
    for (prev, _), (i, sentence) in zip(hits, hits[1:]):
        out += (" " if i == prev + 1 else GAP) + sentence
    return out


def _ref(el_id: str) -> str:
    """"012.001" -> "12.1"; "art_26" -> "26"."""
    m = PARAGRAPH_ID.match(el_id)
    return f"{int(m.group(1))}.{int(m.group(2))}" if m else el_id.removeprefix("art_")


def quote(root: ET.Element | None, article: str | None, d: date, follow: bool = True) -> tuple[str, str] | None:
    """(fraza sau frazele care stabilesc data, cuvânt cu cuvânt; articolul în care se află), sau None.

    `article` este trimiterea EUR-Lex: "5.1" (art. 5 alin. (1)) sau "26" (art. 26). Când data nu e scrisă
    acolo, alineatul citat trimite de obicei mai departe ("până la datele menționate la articolele
    respective", 2023/1791 art. 36 alin. (1)): atunci data se caută în alineatele articolelor pe care le
    numește și se citează numai dacă exact unul dintre ele o scrie explicit. Niciodată o presupunere.
    """
    if root is None or not article:
        return None
    # "16.1(a)": litera (a) din art. 16 alin. (1) se citează din art. 16 alin. (1). "34.1a", "520a": alineate
    # și articole inserate printr-o modificare, absente din textul original pe care îl ține arhiva (niciunul
    # dintre id-urile lui nu are literă, verificat la 2026-11-15): căutate așa cum sunt scrise, deci nu găsesc
    # nimic.
    m = re.fullmatch(r"(\d+)([a-z]*)(?:\.(\d+)([a-z]*))?(?:\.[a-z]+)?(?:\([a-z0-9]+\)(?:-\([a-z0-9]+\))?)*", article.strip())
    if not m:
        return None
    art, art_letter, par, par_letter = m.groups()
    # Un element fără copii este fals ca valoare booleană, deci se testează cu None, niciodată cu `or`.
    scope = _by_id(root, f"{int(art):03d}{art_letter}.{int(par):03d}{par_letter}") if par else None
    # Strict (follow=False): un alineat citat care nu se găsește nu este înlocuit de întregul lui articol,
    # ale cărui alte alineate ar putea scrie data.
    if scope is None and not par_letter and (follow or not par):
        scope = _by_id(root, f"art_{art}{art_letter}")
    if scope is None:
        return None
    cited = _text(scope)
    if hits := _sentences_with(cited, d):
        return hits, article
    if not follow:  # numai alineatul sau articolul citat însuși (run.deadline_field_transposition)
        return None
    named = {int(n) for n in re.findall(r"\barticol\w*\s+(\d+)", cited)} - {int(art)}
    found = []
    for el in root.iter():
        pid = PARAGRAPH_ID.match(el.get("id") or "")
        if pid and int(pid.group(1)) in named and (hits := _sentences_with(_text(el), d)):
            found.append((hits, _ref(el.get("id"))))
    return found[0] if len(found) == 1 else None


def paragraph(root: ET.Element | None, article: str | None) -> str | None:
    """Textul alineatului ("19.1") sau al articolului ("19") citat, întreg, cuvânt cu cuvânt; None când nu
    se găsește așa cum e citat (niciodată întregul articol în locul unui alineat care lipsește)."""
    if root is None or not article:
        return None
    m = re.fullmatch(r"(\d+)(?:\.(\d+))?", article.strip())
    if not m:
        return None
    art, par = m.groups()
    scope = _by_id(root, f"{int(art):03d}.{int(par):03d}") if par else _by_id(root, f"art_{art}")
    return " ".join(_text(scope).split()) if scope is not None else None


# Fraza prin care o directivă își stabilește termenul de transpunere: "Statele membre adoptă [și publică]
# actele cu putere de lege și actele administrative necesare pentru a se conforma prezentei directive
# până la ..." (2001/42 art. 13 alin. (1), 2002/49 art. 14 alin. (1)); 2001/29 art. 13 alin. (1) scrie
# "necesare aducerii la îndeplinire a prezentei directive". Verificat pe textele românești la 2026-11-21.
# Întreaga directivă, nu o parte din ea: niciun articol, alineat sau anexă nu poate sta între "necesare" și
# "prezentei directive" ("necesare pentru a se conforma articolului 5 al prezentei directive" nu trece).
TRANSPOSITION_SENTENCE = re.compile(r"actele cu putere de lege și actele administrative necesare\b(?:(?!articol|alineat|anex)[^.]){0,80}?\bprezentei directive\b", re.IGNORECASE)


def quote_flat(root: ET.Element | None, article: str | None, d: date) -> tuple[str, str] | None:
    """`quote` pentru un text mai vechi ale cărui articole și alineate nu au id-uri (2001/42, 2002/49):
    articolul începe la titlul lui ("Articolul 14", clasa ti-art) și ține până la titlul următor; un
    alineat începe la rândul care se deschide cu "(1)", "(2)" și ține până la următorul rând de acest fel.
    Se citesc numai trimiterile "14" și "14.1"; data trebuie scrisă explicit acolo, într-un singur loc.
    Niciodată o presupunere."""
    if root is None or not article:
        return None
    m = re.fullmatch(r"(\d+)(?:\.(\d+))?", article.strip())
    if not m:
        return None
    art, par = m.groups()
    heads = [el for el in root.iter() if el.get("class") in TITLE_CLASSES and "".join(el.itertext()).split() == ["Articolul", art]]
    if len(heads) != 1:
        return None
    lines, inside, current = [], False, None
    for el in root.iter():
        if el is heads[0]:
            inside = True
            continue
        if not inside or el.tag.split("}")[-1] != "p":
            continue
        if el.get("class") == "ti-art" or el.get("class") == "oj-ti-art":
            break
        if el.get("class") in TITLE_CLASSES:
            continue
        line = " ".join("".join(el.itertext()).split())
        if number := re.match(r"\((\d+)\)\s", line):
            current, line = number.group(1), line[number.end():]
        if par is None or current == par:
            lines.append(line)
    hits = _sentences_with(" ".join(lines), d)
    return (hits, article) if hits else None


def article_ro(article: str | None) -> str:
    """"5.1" -> "art. 5 alin. (1)"; "26" -> "art. 26"; "34.1a" -> "art. 34 alin. (1a)";
    "16.1(a)" -> "art. 16 alin. (1) lit. (a)"; "16(1)" -> "art. 16 pct. 1" (un punct scris între paranteze;
    "{ART} 16 {PT} 1" este alineatul 16.1); "11.a" -> "art. 11.a" (cum îl scrie EUR-Lex)."""
    if not article:
        return ""
    m = re.fullmatch(r"(\d+[a-z]*)(?:\.(\d+[a-z]*|[a-z]+))?(?:\.([a-z]+))?((?:\([a-z0-9]+\)(?:-\([a-z0-9]+\))?)*)", article.strip())
    if not m:
        return f"art. {article}"
    art, par, letter, points = m.groups()
    out = f"art. {art}"
    if par and par.isalpha():  # "11.a" (32014R0165): nu e limpede dacă e un punct sau un paragraf; cum e scris
        return f"art. {article}"
    if par:
        out += f" alin. ({par})"
    if letter:  # "18.4.i": litera (i) din art. 18 alin. (4)
        out += f" lit. ({letter})"
    if rng := re.fullmatch(r"\(([a-z])\)-\(([a-z])\)", points):  # "2.1(a)-(d)"
        return out + f" lit. ({rng.group(1)})-({rng.group(2)})"
    for i, p in enumerate(re.findall(r"\(([a-z0-9]+)\)", points)):
        if p.isdigit():
            out += f" pct. {p}"
        elif i and re.fullmatch(r"[ivx]+", p):  # "3.1(g)(vii)": un subpunct cu cifre romane al literei (g)
            out += f" pct. ({p})"
        else:
            out += f" lit. ({p})"
    return out


def recital_ro(recital: str) -> str:
    return f"considerentul ({recital})"


def title(root: ET.Element | None) -> str | None:
    """Titlul așa cum îl tipărește textul românesc, pentru o directivă al cărei titlu românesc Cellar îl
    înregistrează în engleză (92/13): "DIRECTIVA 92/13/CEE A CONSILIULUI", "din 25 februarie 1992",
    "privind …" -> "Directiva 92/13/CEE a Consiliului din 25 februarie 1992 privind …"."""
    if root is None:
        return None
    paras = [" ".join("".join(p.itertext()).split()) for p in root.iter() if p.tag.split("}")[-1] == "p"]
    start = next((i for i, p in enumerate(paras) if re.match(r"DIRECTIVA \S+ A ", p)), None)
    if start is None or start + 2 >= len(paras) or not paras[start + 1].startswith("din "):
        return None
    head = re.match(r"^DIRECTIVA (\S+) A (\w+)$", paras[start])  # un singur autor: "A CONSILIULUI", "A COMISIEI"
    if not head or not re.match(r"(privind|de |referitoare|cu privire)", paras[start + 2]):
        return None  # un titlu sau un obiect așezat altfel: mai bine niciun titlu decât unul greșit
    return f"Directiva {head.group(1)} a {head.group(2).capitalize()} {paras[start + 1]} {paras[start + 2]}"

