"""Edițiile noi ale Anexei 2 a MAE, găsite, importate și verificate automat, pe calculatorul proprietarului.

Pagina MAE (mae.ro/node/68149) nu răspunde runner-elor GitHub, iar fără User-Agent nu răspunde nici de pe Mac,
deci totul de aici rulează local, pornit de mână:

    uv run python -m pipeline.mae_auto anunta ...    descoperirea rapidă, numai informativă
                                                     (scripts/legislatie_local.sh, după salvare)
    uv run python -m pipeline.mae_auto ruleaza ...   descoperirea, revalidarea, importul și verificările A, B, C
                                                     (scripts/rezumate_local.sh --mae)
    uv run python -m pipeline.mae_auto prs ...       PR-urile edițiilor MAE, din JSON-ul API-ului GitHub
                                                     (scripts/mae_publica.sh)

Cererile: numai https://www.mae.ro, verificat înaintea fiecărei cereri și a fiecărei redirecționări (cel mult
`MAX_REDIRECTS`). Adresa de pe pagină se cere neschimbată; forma decodificată (`same_url`) servește numai la
comparație și drept cheie în evidență.

Descoperirea citește pagina, păstrează legăturile https://www.mae.ro/…pdf și sare peste adresele deja
cunoscute: cele din `source.url` ale edițiilor importate și cele din evidența locală a adreselor văzute
(`data/raw/mae/vazute.json`). O adresă nouă se descarcă: dacă titlul ei e „Anexa nr. 2 …” cu data ediției în
intervalul urmărit (de la 1 ianuarie a anului trecut, dar nu înaintea primei ediții importate, până azi), PDF-ul
rămâne în `data/raw/mae/<data>-<sha256>.pdf`; altfel (rapoartele 2 și 3, o anexă mai veche, alte documente)
numai evidența îl ține minte, cu motivul și titlul citit. Un PDF al cărui titlu nu se citește deloc (fără text,
de exemplu scanat) sau care pare Anexa 2 după nume e „neparsabil” și e semnalat la fiecare `ruleaza`. Ce nu se
poate judeca acum (un răspuns care nu e PDF, o eroare de rețea, un PDF pe care biblioteca nu îl deschide, un
mediu Python incomplet) nu intră în evidență: adresa se reîncearcă data viitoare.

Evidența e scrisă de ambele scripturi, deci fiecare actualizare stă sub un lacăt comun scurt (`vazute.lock`):
recitire, adăugare, înlocuire atomică. Cererile HTTP se fac în afara lacătului. PDF-urile se scriu atomic, cu
numele dat de conținut.

Reviziile: o adresă cunoscută nu se redescarcă la descoperire, deci `ruleaza` revalidează săptămânal fiecare
adresă cu un PDF de ediție din interval (validatorul HTTP, ETag/Last-Modified, dacă serverul îl dă; altfel
redescărcare și SHA-256); evidența ține SHA-256-ul conținutului de acum al adresei. O revizie e o adresă al cărei
conținut de acum diferă de referința ediției (cea importată sau cea din PR): se păstrează în
`data/raw/mae/revizii/` și rămâne deschisă (`open_revisions`, la fiecare rulare) până când adresa dă iar
referința, ediția e reimportată din ea sau omul îi pune SHA-256-ul în `ignorate`; nimic nu se importă automat.
Candidații unei ediții fără referință se revalidează la fiecare rulare, înainte de import, iar candidații se
calculează după revalidare: se importă ce dă adresa acum (o ediție cu o adresă nerevalidată nu se importă în
acea rulare). Un conținut nou se citește din nou: o adresă poate trece la altă ediție. Două PDF-uri diferite pentru aceeași ediție nouă sunt
o ambiguitate: amândouă rămân, niciunul nu se importă.

Verificările (pipeline/mae.py, `auto_problems`): A, încrucișarea cu registrul din starea publicată a site-ului
(`--processed`, cu rularea, arhiva, commitul de pe `data` și ziua ei; fără ea, A e neîncheiată); B, a doua
citire cu PDFium; C, numai dacă A și B au trecut, transcrierea oarbă a fiecărui rând de recenzenții din
agenti.toml. `auto_checked` și `auto_checks` se scriu numai dacă toate trei au trecut; altfel ediția rămâne un
draft, neverificat. Dovezile rămân în `--evidence/<data ediției>/<momentul rulării>-<sha256>/` (privat), cu
diagnosticul complet; textul pentru descrierea PR-ului (`pr.md`) are numai o formă limitată și inertă a lor.
"""

import argparse
import fcntl
import hashlib
import json
import os
import re
import signal
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from html import unescape
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import yaml

from . import mae, registru_anterior

USER_AGENT = "Mozilla/5.0"  # mae.ro nu răspunde fără User-Agent
REVALIDATE_DAYS = 7
LOCK_WAIT = 30  # secunde: lacătul ține cât o citire și o scriere de fișier, deci nu se așteaptă mult
MAX_REDIRECTS = 5
PAGE_LIMIT = 5 * 1024 * 1024  # octeți: pagina MAE
PDF_LIMIT = 50 * 1024 * 1024  # octeți: un PDF (o anexă are sub 1 MB)
OVERSIZE = "PREA MARE"  # începutul motivului unui răspuns peste limită, în raport
PUBLIC_LINE = 300  # caractere dintr-o linie de dovadă care ajung în descrierea PR-ului
HREF = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.I)
ANNEX_NAME = re.compile(r"anexa[\s._-]*(nr[\s._-]*)?2(?!\d)", re.I)
SHA = re.compile(r"[0-9a-f]{64}")
BRANCH = re.compile(r"continut/mae-(\d{4}-\d{2}-\d{2})")
# Stările unei adrese care dă un PDF al unei ediții din interval: candidat, alt PDF decât referința, aceeași.
EDITION_STATES = ("anexa", "revizie", "copie")

# Ce întoarce o cerere: codul HTTP, antetele (cu nume mici) și conținutul.
Response = tuple[int, dict[str, str], bytes]
Get = Callable[[str, dict[str, str]], Response]


class TooLarge(Exception):
    """Un răspuns peste limita lui: nu se citește mai departe, nu se păstrează, nu se importă."""


class Oversize(str):
    """Un motiv sau o linie de raport pentru un răspuns peste limită: marcajul e tipul, nu textul (o adresă de
    pe pagină poate conține orice), iar `run` iese cu 1 pentru oricare astfel de linie."""


class Expired(BaseException):
    """Termenul anunțului a trecut (SIGALRM, SIGTERM). Nu e o `Exception`, deci nu e prinsă ca o eroare a unei
    adrese: oprește pasul, fără să lase în evidență o clasificare făcută pe jumătate."""


def allowed(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return (parts.scheme == "https" and parts.hostname == "www.mae.ro" and parts.port in (None, 443)
                and parts.username is None and parts.password is None)
    except ValueError:  # un port nevalid, de exemplu: adresa nu e permisă, celelalte merg mai departe
        return False


def http_get(url: str, headers: dict[str, str], timeout: float = 60) -> Response:
    """O cerere GET cu redirecționările urmate de mână: fiecare adresă, și cea dintâi, trebuie să fie pe
    https://www.mae.ro. Corpul se citește în bucăți și se oprește peste limită (`TooLarge`): 5 MB pentru pagina
    MAE, 50 MB pentru orice altă adresă (un PDF)."""
    import httpx

    limit = PAGE_LIMIT if url == mae.PAGE else PDF_LIMIT
    for _ in range(MAX_REDIRECTS + 1):
        if not allowed(url):
            raise ValueError(f"adresă în afara https://www.mae.ro: {url}")
        with httpx.stream("GET", url, headers={"User-Agent": USER_AGENT, **headers}, follow_redirects=False,
                          timeout=timeout) as r:
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                url = urljoin(url, r.headers["location"])
                continue
            body = bytearray()
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > limit:
                    raise TooLarge(f"{url}: răspunsul depășește {limit // (1024 * 1024)} MB")
            return r.status_code, {k.lower(): v for k, v in r.headers.items()}, bytes(body)
    raise ValueError(f"mai mult de {MAX_REDIRECTS} redirecționări")


def fetch(get: Get, url: str, headers: dict[str, str]) -> Response | str:
    """O cerere care nu oprește pasul: o adresă nepermisă sau o eroare de rețea dă motivul, ca text."""
    if not allowed(url):
        return f"adresă în afara https://www.mae.ro: {url}"
    try:
        return get(url, headers)
    except TooLarge as e:  # semnalată, nu păstrată; rularea iese cu 1
        return Oversize(f"{OVERSIZE}: {e}")
    except Exception as e:  # noqa: BLE001  # o adresă care cade nu le oprește pe celelalte; se reîncearcă
        return f"{type(e).__name__}: {e}"


def same_url(url: str) -> str:
    """Forma după care se compară adresele: fără codificarea procentuală (pagina scrie „împlinit”, alte
    surse „%C3%AEmplinit”). Numai pentru comparație: cererea folosește adresa de pe pagină."""
    return unquote(url)


def links(html: str, base: str = mae.PAGE) -> list[str]:
    """Legăturile spre PDF-uri de pe www.mae.ro, cu https, absolute, neschimbate, fiecare o dată (după
    `same_url`), în ordinea paginii."""
    out: list[str] = []
    keys: set[str] = set()
    for href in HREF.findall(html):
        try:
            url = urljoin(base, unescape(href).strip()).split("#", 1)[0]
            if not allowed(url) or not urlsplit(url).path.lower().endswith(".pdf"):
                continue
        except ValueError:  # o legătură malformată (o paranteză IPv6 neînchisă): sărită, nu oprește pagina
            continue
        if same_url(url) not in keys:
            keys.add(same_url(url))
            out.append(url)
    return out


# Evidența adreselor văzute

def entry_day(entry: dict) -> date | None:
    """Data ediției dintr-o intrare a evidenței (fișier editat și de mână, pentru `ignorate`): None dacă lipsește
    sau e stricată, ca intrarea să fie sărită, nu să oprească rularea."""
    try:
        return date.fromisoformat(entry["editia"]) if entry.get("editia") else None
    except (TypeError, ValueError):
        return None


def read_ledger(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except ValueError as e:
        raise ValueError(f"{path}: evidența nu e JSON valid ({e}); repar-o de mână") from e
    if not isinstance(data, dict) or not isinstance(data.get("adrese"), dict):
        raise ValueError(f"{path}: evidența nu are forma {{'adrese': {{...}}}}")
    return data["adrese"]


@contextmanager
def locked(path: Path) -> Iterator[None]:
    """Lacătul comun al evidenței, ținut numai cât o recitire și o scriere."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "a") as lock:
        deadline = time.monotonic() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"lacătul {path.with_suffix('.lock')} e ținut de mai mult de {LOCK_WAIT} s")
                time.sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def atomic_write(path: Path, data: bytes) -> None:
    """Scrie într-un fișier temporar din același director și îl mută peste țintă: o întrerupere nu lasă un
    fișier trunchiat cu numele bun (cel mult un .tmp)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as tmp:
        tmp.write(data)
    os.replace(tmp.name, path)


def modify_ledger(path: Path, change: Callable[[dict[str, dict]], bool]) -> None:
    """Schimbă evidența sub lacăt: recitire, `change` (care o modifică pe loc și spune dacă a schimbat ceva),
    înlocuire atomică. O schimbare calculată din evidență se face așa, ca să nu se aplice peste o intrare pe
    care altă rulare a schimbat-o între timp."""
    with locked(path):
        entries = read_ledger(path)
        if change(entries):
            atomic_write(path, json.dumps({"adrese": entries}, ensure_ascii=False, indent=1, sort_keys=True).encode())


def replace_entry(path: Path, key: str, expected: dict | None, change: dict) -> dict | None:
    """Pune `change` peste intrarea `key` numai dacă ea e încă `expected` (cea citită înaintea cererii HTTP):
    altfel altă rulare a scris-o între timp, cu un răspuns posibil mai nou, și scrierea de aici, poate
    învechită, nu se face. Întoarce intrarea scrisă sau None."""
    out: list[dict] = []

    def put(entries: dict[str, dict]) -> bool:
        if entries.get(key) != expected:
            return False
        merged = {**(expected or {}), **change}
        entries[key] = {k: v for k, v in merged.items() if v is not None}
        out.append(entries[key])
        return True

    modify_ledger(path, put)
    return out[0] if out else None


# Edițiile importate și intervalul

def imported(content: Path) -> list[mae.MaeEdition]:
    return [mae.MaeEdition(**yaml.safe_load(p.read_text())) for p in sorted(content.glob("*.yaml"))]


def window(today: date, editions: list[mae.MaeEdition]) -> date:
    """Prima dată de ediție urmărită: 1 ianuarie a anului trecut, dar nu înaintea primei ediții importate."""
    start = date(today.year - 1, 1, 1)
    return max(start, min(e.edition for e in editions)) if editions else start


def first_page_text(pdf: Path) -> str:
    import pdfplumber  # dependență de dezvoltare, ca la import

    with pdfplumber.open(pdf) as doc:
        return doc.pages[0].extract_text() or ""


@dataclass
class Found:
    url: str
    pdf: Path  # unde stă PDF-ul candidat (în raw/)
    edition: date
    sha256: str


def classify(url: str, body: bytes, text: str, since: date, today: date, known: dict[date, str]) -> dict:
    """Intrarea din evidență pentru un PDF descărcat și citit: `stare` e „anexa” (de importat), „revizie”
    (aceeași ediție ca una importată sau în PR, alt PDF), „copie” (același PDF, la altă adresă), „respins” sau
    „neparsabil” (fără text sau, după nume, Anexa 2 cu un titlu care nu se citește)."""
    digest = hashlib.sha256(body).hexdigest()
    entry: dict = {"sha256": digest, "adresa": url}
    first = " ".join(text.split())[:200]
    try:
        day, title, declared = mae.parse_title(text)
    except ValueError as e:
        entry["titlu"] = first
        name = same_url(urlsplit(url).path.rsplit("/", 1)[-1])
        if not first or ANNEX_NAME.search(name):
            why = "fără text pe prima pagină" if not first else f"pare Anexa 2 după nume, dar titlul nu se citește: {e}"
            return {**entry, "stare": "neparsabil", "motiv": why}
        return {**entry, "stare": "respins", "motiv": "nu este Anexa 2 (titlul)"}
    entry |= {"titlu": title, "editia": day.isoformat(), "declarate": declared}
    if day < since:
        return {**entry, "stare": "respins", "motiv": f"ediție din {day}, înaintea intervalului urmărit ({since})"}
    if day > today:
        return {**entry, "stare": "respins", "motiv": f"ediție din {day}, după ziua de azi ({today})"}
    state, why = placement(day, digest, known)
    return {**entry, "stare": state} | ({"motiv": why} if why else {})


def placement(day: date, digest: str, ref: dict[date, str]) -> tuple[str, str | None]:
    """Starea unui PDF de ediție față de referința ei (importată sau în PR): „anexa” când ediția nu are
    referință, „copie” când e chiar PDF-ul de referință, „revizie” când e altul."""
    if day not in ref:
        return "anexa", None
    if ref[day] == digest:
        return "copie", f"același PDF ca ediția din {day} (importată sau în PR)"
    return "revizie", f"alt PDF pentru ediția din {day} (importată sau în PR)"


def unreadable_revision(change: dict, day: date | None, ref: dict[date, str]) -> dict:
    """Un document care nu e o ediție, citit la o adresă a ediției `day`: cu referință (importată sau în PR), tot o
    schimbare a acelei ediții, deci o revizie; fără, rămâne starea citită, dar cu ziua ținută minte. `citit`
    ține ce s-a citit: `refile` face din intrare o revizie când ziua are referință și o întoarce când n-o are."""
    if day is None or change["stare"] in EDITION_STATES:
        return change
    if day not in ref:  # încă fără referință: starea citită, cu ziua ținută minte, ca `refile` s-o redeschidă
        return change | {"editia": day.isoformat(), "declarate": None, "citit": change["stare"]}
    read = f"{change['stare']}: {change['motiv']}"
    return change | {"editia": day.isoformat(), "stare": "revizie", "declarate": None, "citit": change["stare"],
                     "motiv": f"alt PDF pentru ediția din {day}, citit acum ca {read}"}


def pdf_path(raw: Path, day: str, digest: str, revision: bool) -> Path:
    """Numele local al unui PDF, dat numai de data validată a ediției și de SHA-256: nimic din adresă."""
    date.fromisoformat(day)
    if not SHA.fullmatch(digest):
        raise ValueError(f"SHA-256 nevalid: {digest!r}")
    return (raw / "revizii" if revision else raw) / f"{day}-{digest}.pdf"


def keep_pdf(raw: Path, body: bytes, entry: dict) -> Path:
    """Păstrează un candidat (în raw/) sau o revizie (în raw/revizii/), atomic; același nume are același
    conținut, deci o scriere concurentă nu poate amesteca două PDF-uri."""
    path = pdf_path(raw, entry["editia"], entry["sha256"], entry["stare"] == "revizie")
    if not path.exists():
        atomic_write(path, body)
    return path


def kept(raw: Path, entry: dict) -> Path | None:
    """PDF-ul păstrat al unei intrări din evidență, dacă există încă și e sub raw/."""
    name = entry.get("fisier")
    if not name:
        return None
    path = (raw / name).resolve()
    if not path.is_relative_to(raw.resolve()) or not path.is_file():
        return None
    return path


def validators(h: dict[str, str], today: date) -> dict:
    """Validatorii unui răspuns 200, scriși mereu împreună cu SHA-256-ul conținutului lui: un validator lipsă
    se golește, ca un 304 ulterior să nu confirme alt conținut decât cel din intrare."""
    return {"etag": h.get("etag", ""), "last_modified": h.get("last-modified", ""), "revalidat": today.isoformat()}


def discover(get: Get, content: Path, raw: Path, ledger: Path, today: date,
             text_of: Callable[[Path], str] = first_page_text, deadline: float | None = None,
             pending: dict[date, str | None] | None = None) -> tuple[list[Found], list[str], bool]:
    """Adresele noi de pe pagina MAE, descărcate și ținute minte în evidență. Întoarce candidații de importat
    (`candidates`, din evidența de acum), liniile de raport și dacă descoperirea s-a încheiat (False: termenul
    `deadline`, în secunde monotone, a trecut înainte de capăt). O adresă nouă a unei ediții cu referință
    (importată sau în PR, `pending`) e o „revizie” sau o „copie”; reviziile deschise le citește
    `open_revisions` din evidență."""
    editions = imported(content)
    since = window(today, editions)
    known_urls = {same_url(str(e.source.url)) for e in editions}
    ref = reference(content, pending or {})
    got = fetch(get, mae.PAGE, {})
    if isinstance(got, str) or got[0] != 200:
        raise RuntimeError(f"pagina MAE nu a răspuns: {got if isinstance(got, str) else got[0]}")
    seen = read_ledger(ledger)
    lines: list[str] = []
    complete = True
    for url in links(got[2].decode("utf-8", "replace")):
        key = same_url(url)
        if key in known_urls:
            continue
        if key in seen and seen[key].get("stare") != "disparut":
            continue  # numai o adresă dispărută care reapare se descarcă din nou; un PDF pierdut îl reia revalidarea
        if deadline is not None and time.monotonic() > deadline:
            complete = False
            break
        got = fetch(get, url, {})
        if isinstance(got, str) or got[0] != 200:
            line = f"{url}: {got if isinstance(got, str) else f'răspuns {got[0]}'}; se reîncearcă data viitoare"
            lines.append(Oversize(line) if isinstance(got, Oversize) else line)
            continue
        _, h, body = got
        if not body.startswith(b"%PDF-"):
            lines.append(f"{url}: răspunsul nu e un PDF; se reîncearcă data viitoare")
            continue
        with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp:
            tmp.write(body)
            tmp.flush()
            try:
                text = text_of(Path(tmp.name))
            except Exception as e:  # noqa: BLE001  # biblioteca sau mediul: nu e o judecată despre document
                lines.append(f"{url}: PDF-ul nu s-a putut citi acum ({type(e).__name__}); se reîncearcă data viitoare")
                continue
        entry = classify(url, body, text, since, today, ref) | {"vazut": today.isoformat(), "citit": None}
        for name in ("motiv", "editia", "declarate"):  # o adresă dispărută care reapare nu păstrează nimic vechi
            entry.setdefault(name, None)
        entry = unreadable_revision(entry, entry_day(seen.get(key, {})), ref) | validators(h, today)
        if entry["stare"] in EDITION_STATES:
            entry["fisier"] = str(keep_pdf(raw, body, entry).relative_to(raw))
            if entry["stare"] != "copie":
                lines.append(f"{url}: {entry['stare']} ({entry['editia']})" + (f": {entry['motiv']}" if entry["motiv"] else ""))
        # După fiecare adresă (o întrerupere nu pierde ce s-a descărcat), numai dacă altă rulare n-a scris-o între timp.
        written = replace_entry(ledger, key, seen.get(key), entry)
        if written is None:
            lines.append(f"{url}: altă rulare a scris adresa între timp; rămâne cum a scris-o aceea")
            seen[key] = read_ledger(ledger).get(key, {})
        else:
            seen[key] = written
    for key, entry in seen.items():
        if entry.get("stare") == "neparsabil":
            lines.append(f"{entry.get('adresa', key)}: neparsabil: {entry.get('motiv', '')}; de verificat de mână")
    return candidates(content, raw, ledger, today), lines, complete


def candidates(content: Path, raw: Path, ledger: Path, today: date) -> list[Found]:
    """Candidații de importat, din evidența de acum: adresele cu un PDF păstrat al unei ediții din interval care
    nu e importată (de la nicio adresă; și adresa unei ediții importate, dacă dă acum altă ediție). O ediție în
    PR are și ea candidați; `run` o sare."""
    editions = imported(content)
    since = window(today, editions)
    known_days = {e.edition for e in editions}
    found = []
    for key, entry in read_ledger(ledger).items():
        day = entry_day(entry)
        if entry.get("stare") not in EDITION_STATES or day is None:
            continue
        if day < since or day in known_days or not SHA.fullmatch(str(entry.get("sha256", ""))):
            continue
        path = kept(raw, entry)
        if path is not None:
            found.append(Found(entry.get("adresa", key), path, day, entry["sha256"]))
    return sorted(found, key=lambda f: (f.edition, f.url))


def reference(content: Path, pending: dict[date, str | None]) -> dict[date, str]:
    """SHA-256-ul de referință al fiecărei ediții: cel importat sau, pentru o ediție în așteptare, cel din PR."""
    out = {day: digest for day, digest in pending.items() if digest}
    out.update({e.edition: e.sha256 for e in imported(content)})
    return out


def refile(raw: Path, ledger: Path, ref: dict[date, str]) -> None:
    """Pune starea și locul PDF-ului fiecărei adrese de ediție în acord cu referința de acum, fără rețea, sub
    lacăt (din intrarea de acum, nu dintr-o citire mai veche): un PDF diferit de referință stă în revizii/,
    celelalte în raw/. O ediție al cărei PR s-a închis își pierde referința, deci PDF-urile ei redevin
    candidați, cu excepția celor care, citite, nu erau o ediție (`citit`: „respins”/„neparsabil”), care revin
    la acea stare; unul care a intrat în PR devine copie sau revizie. Fișierul se copiază, nu se mută."""
    def align(entries: dict[str, dict]) -> bool:
        changed = False
        for entry in entries.values():
            day, digest = entry_day(entry), str(entry.get("sha256", ""))
            # O revizie întoarsă la ce s-a citit (`citit`) redevine revizie când ziua își recapătă referința.
            returned = entry.get("citit") in ("respins", "neparsabil") and entry.get("stare") == entry.get("citit")
            if (entry.get("stare") not in EDITION_STATES and not returned) or day is None or not SHA.fullmatch(digest):
                continue
            state, why = placement(day, digest, ref)
            if entry.get("citit") in ("respins", "neparsabil") and state != "revizie":
                state, why = entry["citit"], entry.get("motiv")  # fără referință, redevine ce s-a citit: nu un candidat
            if state != entry.get("stare"):
                entry["stare"] = state
                if not entry.get("citit"):  # motivul unei intrări citite spune ce s-a citit: rămâne
                    entry.pop("motiv", None)
                    entry |= {"motiv": why} if why else {}
                changed = True
            if state not in EDITION_STATES:  # PDF-ul rămâne unde e, ca dovadă
                continue
            path = kept(raw, entry)
            want = pdf_path(raw, day.isoformat(), digest, state == "revizie")
            if path is not None and path != want.resolve():
                if not want.exists():
                    atomic_write(want, path.read_bytes())
                entry["fisier"] = str(want.relative_to(raw))
                changed = True
        return changed

    modify_ledger(ledger, align)


def due(entry: dict, raw: Path, today: date) -> bool:
    """Dacă o adresă cu referință trebuie revalidată: o dată pe săptămână, dacă intrarea e completă (ediție,
    fișier păstrat, o dată de revalidare care se citește); altfel acum."""
    try:
        last = date.fromisoformat(entry["revalidat"])
    except (KeyError, TypeError, ValueError):  # lipsă sau scrisă greșit de mână: de revalidat
        return True
    if not entry.get("editia") or kept(raw, entry) is None:
        return True
    return last <= today - timedelta(days=REVALIDATE_DAYS)


def revalidate(get: Get, content: Path, raw: Path, ledger: Path, today: date,
               pending: dict[date, str | None] | None = None, text_of: Callable[[Path], str] | None = None
               ) -> tuple[list[str], set[date], dict[str, str]]:
    """Revalidarea adreselor din interval: cele ale edițiilor importate și cele din evidență cu un PDF de ediție
    („anexa”, „revizie”, „copie”). Săptămânal (`due`), cu excepția candidaților unei ediții fără referință,
    întrebați la fiecare rulare: se importă numai ce dă adresa acum. Intrarea ține SHA-256-ul conținutului de
    acum al adresei, cu validatorul lui (ETag/Last-Modified), deci un 304 înseamnă „același conținut”; o intrare
    fără ediție sau fără fișier (din formatul vechi) se cere fără validator, ca să se completeze. Un conținut nou
    se citește din nou (titlul poate fi al altei ediții) și se scrie împreună cu validatorii, starea și fișierul
    (în revizii/ dacă diferă de referință); nimic nu se importă aici. Un eșec (rețea, un răspuns care nu e PDF, un
    PDF care nu se citește acum) e temporar: adresa se reîncearcă data viitoare. Un 404 sau 410 la candidatul
    unei ediții fără referință e definitiv: adresa devine „disparut” și iese dintre candidați (descoperirea o
    descarcă din nou dacă reapare pe pagină). Adresa unei ediții cu referință care dă acum altceva decât o ediție
    rămâne o revizie a acelei ediții. Fiecare scriere se face numai dacă intrarea e încă cea citită înaintea
    cererii (`replace_entry`). Întoarce liniile de raport, zilele fără referință cu o adresă nerevalidată (`run`
    nu le importă în această rulare) și SHA-256-ul confirmat acum pentru fiecare adresă revalidată."""
    text_of = text_of or first_page_text
    editions = imported(content)
    since = window(today, editions)
    ref = reference(content, pending or {})
    refile(raw, ledger, ref)
    seen = read_ledger(ledger)
    targets: dict[str, tuple[date, str]] = {}
    for e in editions:
        if e.edition >= since:
            targets[same_url(str(e.source.url))] = (e.edition, str(e.source.url))
    for key, entry in seen.items():
        day = entry_day(entry)
        if entry.get("stare") in EDITION_STATES and day is not None and day >= since:
            targets[key] = (day, entry.get("adresa", key))
    lines: list[str] = []
    failed: set[date] = set()
    confirmed: dict[str, str] = {}
    for key, (day, url) in targets.items():
        expected = seen.get(key)
        entry = expected or {}
        if day in ref and not due(entry, raw, today):
            continue
        previous = entry.get("sha256") or ref.get(day)
        headers = {}
        local = kept(raw, entry)
        # Validatorul ține pentru conținutul din intrare; un fișier local peste limită (păstrat înainte de ea) se
        # cere fără validator, ca să fie descărcat și măsurat din nou.
        if entry.get("sha256") and entry.get("editia") and local and local.stat().st_size <= PDF_LIMIT:
            if entry.get("etag"):
                headers["If-None-Match"] = entry["etag"]
            if entry.get("last_modified"):
                headers["If-Modified-Since"] = entry["last_modified"]

        def fail(why: str) -> None:
            line = (f"{day}: revalidarea lui {url} {why}; rămâne de revalidat"
                    + ("" if day in ref else ", iar ediția nu se importă în această rulare"))
            lines.append(Oversize(line) if isinstance(why, Oversize) else line)
            if day not in ref:
                failed.add(day)

        got = fetch(get, url, headers)
        if not isinstance(got, str) and got[0] in (404, 410) and day not in ref and expected:
            if replace_entry(ledger, key, expected, {"stare": "disparut", "fisier": None,
                                                     "motiv": f"răspuns {got[0]} la {today}"}) is None:
                fail("a fost scrisă între timp de altă rulare")
            else:
                lines.append(f"{day}: candidatul de la {url} a dispărut ({got[0]}); iese dintre candidați")
            continue
        if isinstance(got, str) or got[0] not in (200, 304) or (got[0] == 304 and not headers):
            why = f"nu s-a putut face ({got if isinstance(got, str) else got[0]})"
            fail(Oversize(why) if isinstance(got, Oversize) else why)
            continue
        status, h, body = got
        if status == 304:
            if replace_entry(ledger, key, expected, {"revalidat": today.isoformat()}) is None:
                fail("a fost scrisă între timp de altă rulare")
            else:
                confirmed[key] = entry["sha256"]
            continue
        if not body.startswith(b"%PDF-"):
            fail("a primit un răspuns care nu e PDF")
            continue
        new = hashlib.sha256(body).hexdigest()
        if new == previous and entry.get("editia") == day.isoformat():
            state, why = placement(day, new, ref)
            change = {"editia": day.isoformat(), "adresa": url, "sha256": new, "stare": state}
            if state != entry.get("stare"):  # motivul rămâne cât starea rămâne (poate spune ce s-a citit)
                change["motiv"] = why
        else:  # alt conținut: se citește din nou, ca prima dată
            with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp:
                tmp.write(body)
                tmp.flush()
                try:
                    text = text_of(Path(tmp.name))
                except Exception as e:  # noqa: BLE001  # biblioteca sau mediul: nu e o judecată despre document
                    fail(f"a primit un PDF care nu s-a putut citi acum ({type(e).__name__})")
                    continue
            change = classify(url, body, text, since, today, ref) | {"citit": None}
            change.setdefault("motiv", None)
            for name in ("editia", "declarate"):
                change.setdefault(name, None)
            change = unreadable_revision(change, day, ref)
        if change["stare"] in EDITION_STATES:
            path = keep_pdf(raw, body, change)
            change["fisier"] = str(path.relative_to(raw))
        else:
            change["fisier"] = None
        if replace_entry(ledger, key, expected, change | validators(h, today)) is None:
            fail("a fost scrisă între timp de altă rulare")
            continue
        if change["stare"] in EDITION_STATES:
            confirmed[key] = new
        if new == previous and change.get("editia") == day.isoformat():
            continue
        if change.get("editia") != day.isoformat():
            lines.append(f"{day}: adresa {url} nu mai dă această ediție: acum {change['stare']}"
                         + (f" ({change['editia']})" if change.get("editia") else "")
                         + (f": {change['motiv']}" if change.get("motiv") else ""))
        elif change["stare"] not in EDITION_STATES:
            lines.append(f"{day}: adresa {url} dă acum un document care nu e o ediție ({change['stare']}: "
                         f"{change.get('motiv')}); nu e candidat, iar dacă ediția capătă referință devine revizie")
        elif change["stare"] == "revizie":
            lines.append(f"{day}: REVIZIE la aceeași adresă ({url}): SHA-256 {new}, păstrată în {path}; "
                         "ediția rămâne neschimbată, nimic nu se importă automat")
        elif change["stare"] == "copie":
            lines.append(f"{day}: adresa {url} dă iar PDF-ul ediției (SHA-256 {new})")
        else:
            lines.append(f"{day}: candidatul de la {url} s-a schimbat (SHA-256 {new}); se importă cel nou")
    return lines, failed, confirmed


def open_revisions(content: Path, ledger: Path, pending: dict[date, str | None], since: date
                   ) -> dict[date, set[str]]:
    """Reviziile deschise, calculate din evidență la fiecare rulare: o adresă cu o ediție din interval al cărei
    conținut de acum (SHA-256) diferă de referința ediției (importată sau în PR) și nu e în lista `ignorate` a
    intrării. Se închid singure când adresa dă iar PDF-ul de referință sau când ediția e reimportată din
    revizie; omul închide una punând SHA-256-ul ei în `"ignorate": [...]` (un alt PDF ulterior e iar deschis)."""
    ref = reference(content, pending)
    out: dict[date, set[str]] = {}  # `ignorate` poate fi scris greșit de mână: numai o listă contează
    for entry in read_ledger(ledger).values():
        day = entry_day(entry)
        if entry.get("stare") not in EDITION_STATES or day is None or not entry.get("sha256"):
            continue
        if day < since or day not in ref:
            continue
        ignored = entry.get("ignorate") if isinstance(entry.get("ignorate"), list) else []
        if entry["sha256"] != ref[day] and entry["sha256"] not in ignored:
            out.setdefault(day, set()).add(entry["sha256"])
    return out


# Importul și verificările

def import_edition(found: Found, content: Path, today: date) -> mae.MaeEdition:
    """Citește PDF-ul candidat și scrie content/mae/<data>.yaml, neverificat; refuză un fișier existent."""
    if hashlib.sha256(found.pdf.read_bytes()).hexdigest() != found.sha256:
        raise ValueError(f"{found.pdf}: conținutul nu mai e cel din evidență")
    edition = mae.read_pdf(found.pdf, found.url, today)
    if edition.edition != found.edition:
        raise ValueError(f"{found.pdf}: data ediției, {edition.edition}, nu e cea din evidență, {found.edition}")
    out = content / f"{edition.edition}.yaml"
    if out.exists():
        raise ValueError(f"{out} există deja; nu îl înlocuiesc")
    write(edition, out)
    return edition


def write(edition: mae.MaeEdition, out: Path) -> None:
    out.write_text(yaml.safe_dump(edition.model_dump(mode="json"), allow_unicode=True, sort_keys=False, width=110))


@dataclass
class State:
    """Starea publicată din care vine verificarea A; `missing` spune de ce nu există."""

    processed: Path | None
    day: date | None
    run: int | None
    archive: str
    commit: str
    missing: str = ""


def check_a(edition: mae.MaeEdition, state: State) -> tuple[mae.RegisterCheck | None, list[str], list[str]]:
    """(A): rezultatul, liniile complete (locale) și cele publice."""
    if state.missing or state.processed is None or state.day is None:
        why = f"neîncheiată: {state.missing or 'starea publicată lipsește'}"
        return None, [why], [why]
    try:  # când registrul nu a răspuns, procedurile stării sunt dintr-o zi anterioară (pipeline/registru_anterior.py)
        register = min(state.day, registru_anterior.shown_day(state.processed) or state.day)
    except Exception as e:  # noqa: BLE001  # datele stării nu se citesc: A neîncheiată, nu o oprire
        return None, [f"neîncheiată: {type(e).__name__}: {e}"], [f"neîncheiată: datele stării nu se citesc ({type(e).__name__})"]
    reg = {"register_day": register, "data_commit": state.commit, "data_run": state.run, "archive": state.archive}
    if register < edition.edition:
        why = f"neîncheiată: starea publicată are procedurile din {register}, înaintea ediției ({edition.edition})"
        return mae.RegisterCheck(passed=False, **reg), [why], [why]
    try:
        lines = mae._join_report(edition, state.processed)
    except Exception as e:  # noqa: BLE001  # datele stării nu se citesc: A neîncheiată, nu o oprire
        return None, [f"neîncheiată: {type(e).__name__}: {e}"], [f"neîncheiată: datele stării nu se citesc ({type(e).__name__})"]
    return mae.RegisterCheck(passed=not lines, **reg), lines, lines


def check_b(edition: mae.MaeEdition, pdf: Path) -> tuple[mae.ReadingCheck, list[str], list[str]]:
    try:
        from . import mae_pdfium

        second = mae_pdfium.read_pdf(pdf)
    except Exception as e:  # noqa: BLE001  # PDFium lipsă sau o citire care nu se încheie: B neîncheiată
        return mae.ReadingCheck(passed=False), [f"citire neîncheiată: {type(e).__name__}: {e}"], \
            [f"citire neîncheiată ({type(e).__name__})"]
    diffs = mae_pdfium.compare(edition, second)
    lines = [f"rândul {row if row is not None else '-'}, {field}: import {a!r}, PDFium {b!r}"
             for _, row, field, a, b in diffs]
    return mae.ReadingCheck(passed=not diffs), lines, lines


COUNT_LINE = re.compile(r"(\S.*, \S+|total, \S+): trecute \d+/\d+(, [^,:]+: \d+)*")


def check_c(edition: mae.MaeEdition, pdf: Path, out: Path, dpi: int, jobs: int
            ) -> tuple[mae.TranscriptionCheck, list[str], list[str]]:
    """(C): liniile complete rămân în dovezile locale; cele publice sunt numai numărătorile pe recenzent (fără
    textul transcris sau ieșirea programelor)."""
    from . import mae_recenzie
    from .summarize import PROMPTS, load_agents

    _, agents = load_agents(PROMPTS / "agenti.toml")
    for agent in agents:
        mae_recenzie.kind(agent)
    out.mkdir(parents=True, exist_ok=True)
    results, problems, _ = mae_recenzie.run([(edition, pdf)], agents, dpi, jobs, out)
    lines, ok = mae_recenzie.report(results, problems)
    public = [line for line in lines if COUNT_LINE.fullmatch(line)]
    if problems:
        public.append(f"neîncheiată pentru {len(problems)} ediție (detaliile în dovezile locale)")
    return mae.TranscriptionCheck(passed=ok, reviewers=[a.name for a in agents]), lines, public


def verify(edition: mae.MaeEdition, pdf: Path, state: State, evidence: Path, today: date, dpi: int = 150,
           jobs: int = 2, c: Callable | None = None) -> tuple[mae.MaeEdition, dict]:
    """A și B, apoi C numai dacă amândouă au trecut. Întoarce ediția (cu `auto_checked` și `auto_checks` numai
    când toate trei au trecut) și dovezile (`linii`, complete; `public`, pentru PR)."""
    reg, a_lines, a_public = check_a(edition, state)
    read, b_lines, b_public = check_b(edition, pdf)
    a_ok, b_ok = bool(reg and reg.passed), read.passed
    proof: dict = {"a": {"trecut": a_ok, "linii": a_lines, "public": a_public},
                   "b": {"trecut": b_ok, "linii": b_lines, "public": b_public}}
    trans = None
    if a_ok and b_ok:
        try:
            trans, c_lines, c_public = (c or check_c)(edition, pdf, evidence / "c", dpi, jobs)
        except Exception as e:  # noqa: BLE001  # un recenzent care nu poate porni lasă C neîncheiată
            c_lines, c_public = [f"neîncheiată: {type(e).__name__}: {e}"], [f"neîncheiată ({type(e).__name__})"]
        proof["c"] = {"trecut": bool(trans and trans.passed), "recenzenti": trans.reviewers if trans else [],
                      "linii": c_lines, "public": c_public}
    else:
        proof["c"] = {"trecut": False, "linii": ["nepornită: A și B trebuie să treacă întâi"],
                      "public": ["nepornită: A și B trebuie să treacă întâi"]}
    if a_ok and b_ok and trans and trans.passed:
        checks = mae.AutoChecks(sha256=edition.sha256, fingerprint=mae.fingerprint(edition), registry=reg,
                                reading=read, transcription=trans)
        candidate = edition.model_copy(update={"auto_checked": today,
                                               "auto_checks": checks.model_dump(mode="json")})
        problems = mae.auto_problems(candidate)
        if not problems:
            return candidate, proof
        proof["probleme"] = problems
    return edition, proof


def fenced(lines: list[str], limit: int | None = PUBLIC_LINE) -> list[str]:
    """Un bloc de cod Markdown, inert: GitHub nu interpretează acolo mențiuni, legături sau HTML. Fiecare linie
    e pe un singur rând și scurtată; gardul e mai lung decât orice șir de accente grave din conținut."""
    body = [" ".join(line.split())[:limit] for line in lines] or ["-"]
    longest = max((len(m) for line in body for m in re.findall(r"`+", line)), default=0)
    fence = "`" * max(3, longest + 1)
    return [fence + "text", *body, fence]


def pr_text(edition: mae.MaeEdition, proof: dict, state: State) -> str:
    """Descrierea PR-ului: dovada, în forma ei publică, cu avertismentul pentru un draft."""
    auto = edition.auto_checked is not None
    out = [f"Ediția MAE (Anexa 2) din {edition.edition}, importată de `scripts/rezumate_local.sh --mae`.", ""]
    if not auto:
        out += ["> **Draft: ediția NU e verificată.** Nu se integrează până când un om o verifică (`checked`) sau "
                "până când verificările automate trec pe toate rândurile: un YAML neverificat pe `main` ascunde "
                "de pe site și edițiile mai vechi.", ""]
    where = (f"starea publicată din {state.day}, rularea {state.run}, arhiva {state.archive}, commitul "
             f"`{state.commit}` de pe `data`." if not state.missing and state.day else "fără starea publicată.")
    out += [f"- SHA-256: {edition.sha256}", f"- Rânduri: {len(edition.rows)} (declarate în anexă: {edition.declared})",
            f"- Verificată automat: {'da, ' + str(edition.auto_checked) if auto else 'nu'}",
            "- Diagnosticul complet e în dovezile locale (data/review/mae/). Adresa PDF-ului:", "",
            *fenced([str(edition.source.url)], limit=None), "",
            f"**A, registrul** ({'trecută' if proof['a']['trecut'] else 'NETRECUTĂ'}): {where}", ""]
    out += fenced(proof["a"]["public"])
    out += ["", f"**B, a doua citire** ({'trecută' if proof['b']['trecut'] else 'NETRECUTĂ'}).", ""]
    out += fenced(proof["b"]["public"])
    c = proof["c"]
    who = f", recenzenți: {', '.join(c['recenzenti'])}" if c.get("recenzenti") else ""
    out += ["", f"**C, transcrierea oarbă** ({'trecută' if c['trecut'] else 'NETRECUTĂ'}{who}).", ""]
    out += fenced(c["public"])
    if proof.get("probleme"):
        out += ["", "**Dovezile nu țin:**", ""] + fenced(proof["probleme"])
    return "\n".join(out) + "\n"


def save_evidence(edition: mae.MaeEdition, proof: dict, state: State, evidence: Path, yaml_path: Path) -> Path:
    """Dovezile, textul PR-ului și o copie a YAML-ului, în directorul acestei verificări."""
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "dovezi.json").write_text(json.dumps(proof, ensure_ascii=False, indent=1))
    (evidence / "pr.md").write_text(pr_text(edition, proof, state))
    (evidence / yaml_path.name).write_text(yaml_path.read_text())
    (evidence / "rezumat.env").write_text(
        f"sha256={edition.sha256}\nverificata={'auto' if edition.auto_checked else 'draft'}\n")
    return evidence


def run_folder(evidence: Path, day: date, digest: str) -> Path:
    """Directorul dovezilor unei verificări: unul pe ediție, rulare și PDF, deci nicio rulare nu îl
    suprascrie pe al alteia."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return evidence / str(day) / f"{stamp}-{os.getpid()}-{digest}"


# Comenzile

def announce(args: argparse.Namespace, get: Get = http_get) -> list[str]:
    started = time.monotonic()
    found, lines, complete = discover(get, args.content, args.raw, args.ledger, date.today(),
                                      deadline=started + args.timeout / 2)
    out = [f"MAE: {line}" for line in lines]
    for day in sorted({f.edition for f in found}):
        out.append(f"a apărut ediția MAE din {day}; rulează scripts/rezumate_local.sh --mae")
    if not complete:
        out.append("MAE: descoperirea nu s-a încheiat în timpul dat (la prima rulare, PDF-urile necunoscute pot "
                   "depăși timpul); rulează scripts/rezumate_local.sh --mae")
    out.append(f"MAE: descoperirea a durat {time.monotonic() - started:.0f} s")
    return out


def parse_pending(values: list[str] | None) -> tuple[dict[date, str | None], list[str]]:
    """`--deja <data>=<sha256>` (sau `=-`, când PDF-ul ediției în așteptare nu se știe). O valoare cu o dată
    imposibilă (o ramură numită de mână) nu oprește celelalte ediții: e întoarsă separat."""
    out: dict[date, str | None] = {}
    bad: list[str] = []
    for value in values or []:
        day, _, digest = value.partition("=")
        try:
            out[date.fromisoformat(day)] = digest if SHA.fullmatch(digest) else None
        except ValueError:
            bad.append(value)
    return out, bad


def run(args: argparse.Namespace, get: Get = http_get) -> int:
    """0: totul s-a încheiat (cu ediții noi sau fără); 1: cel puțin o ediție nu s-a putut importa sau cere
    atenție (o ambiguitate, o revizie a unei ediții în așteptare). Celelalte ediții se procesează oricum."""
    today = date.today()
    if args.fara_stare:
        state = State(None, None, None, "", "", args.fara_stare)
    else:
        state = State(args.processed, args.register_day, args.data_run, args.archive, args.data_commit)
    pending, bad = parse_pending(args.deja)
    status = 0
    for value in bad:
        print(f"ediție în așteptare cu o dată imposibilă ({value}): de rezolvat de mână ramura sau PR-ul ei")
        status = 1
    _, lines, _ = discover(get, args.content, args.raw, args.ledger, today, pending=pending)
    checked, unchecked, confirmed = revalidate(get, args.content, args.raw, args.ledger, today, pending)
    for line in lines + checked:
        print(line)
        if isinstance(line, Oversize):  # semnalată, nu importată
            status = 1
    # Candidații vin din evidența de după revalidare: se importă PDF-ul pe care adresa îl dă acum, confirmat în
    # această rulare (altfel l-a scris între timp altă rulare, iar ediția așteaptă rularea următoare).
    found = candidates(args.content, args.raw, args.ledger, today)
    ref = reference(args.content, pending)
    unchecked |= {f.edition for f in found if f.edition not in ref and confirmed.get(same_url(f.url)) != f.sha256}
    # Statutul vine din evidența actualizată, deci e același la fiecare rulare cât timp nimic nu se schimbă.
    revised = open_revisions(args.content, args.ledger, pending, window(today, imported(args.content)))
    for day, digests in sorted(revised.items()):
        print(f"{day}: REVIZIE DESCHISĂ: {', '.join(sorted(digests))}; nimic nu se importă automat. Ca să o închizi "
              "fără reimport, pune SHA-256-ul în `\"ignorate\"` la adresa ei din data/raw/mae/vazute.json")
        status = 1
    imported_now = 0
    if args.manifest:
        args.manifest.write_text("")
    blocked = {day for day, digest in pending.items() if digest is None}
    for day in sorted({f.edition for f in found} | (set(pending) & set(revised)) | unchecked | blocked):
        group = [f for f in found if f.edition == day]
        digests = sorted({f.sha256 for f in group})
        if day in pending:
            if pending[day] is None:
                print(f"{day}: ediția e blocată de un PR sau de o ramură cu PDF necunoscut; nu importez nimic")
                status = 1
            elif day in revised:
                print(f"{day}: REVIZIE a unei ediții în așteptare (PR sau ramură); nu importez nimic")
            else:  # alte PDF-uri ale ediției fie sunt revizii deschise (mai sus), fie au fost ignorate
                print(f"{day}: ediția are deja un PR deschis; o sar")
            continue
        if day in unchecked:
            print(f"{day}: o adresă a ediției nu s-a putut revalida acum; nu importez nimic în această rulare")
            status = 1
            continue
        if day in revised:  # (o ediție neimportată și fără PR nu are referință; paza rămâne pentru orice caz)
            print(f"{day}: are o revizie deschisă; nu importez nimic")
            status = 1
            continue
        if len(digests) > 1:
            print(f"{day}: AMBIGUITATE: {len(digests)} PDF-uri diferite pentru aceeași ediție nouă; nu importez "
                  "niciunul, amândouă rămân:")
            for f in group:
                print(f"    {f.url}: SHA-256 {f.sha256}, în {f.pdf}")
            status = 1
            continue
        f = group[0]
        try:
            edition = import_edition(f, args.content, today)
        except Exception as e:  # noqa: BLE001  # o ediție care nu se importă nu le oprește pe celelalte
            print(f"{day}: IMPORTUL A EȘUAT: {type(e).__name__}: {e}")
            status = 1
            continue
        out = args.content / f"{edition.edition}.yaml"
        folder = run_folder(args.evidence, edition.edition, edition.sha256)
        try:
            edition, proof = verify(edition, f.pdf, state, folder, today, args.dpi, args.jobs)
            write(edition, out)
            save_evidence(edition, proof, state, folder, out)
        except Exception as e:  # noqa: BLE001  # fără dovezi întregi, ediția nu intră în manifest: nu se publică
            print(f"{day}: VERIFICAREA A EȘUAT: {type(e).__name__}: {e}; ediția nu se publică")
            status = 1
            continue
        if args.manifest:  # după fiecare ediție: o oprire ulterioară nu le pierde pe cele încheiate
            with args.manifest.open("a") as m:
                m.write(f"{out.name}\t{folder}\n")
        imported_now += 1
        kind = "verificată automat" if edition.auto_checked else "DRAFT, neverificată"
        print(f"{edition.edition}: importată, {kind}; dovezile: {folder}")
    if not imported_now:
        print("nicio ediție MAE importată" + (" (vezi erorile de mai sus)" if status else "; nimic nou"))
    return status


def prs(data: list, repo: str) -> list[str]:
    """PR-urile edițiilor MAE ale repo-ului (nu din fork-uri), spre main, deschise sau închise fără merge:
    „<număr> <open|closed> <data ediției> <sha256 sau -> <commitul ramurii sau ->”, după
    `gh api --paginate --slurp .../pulls?state=all`."""
    out = []
    for page in data:
        for pr in page:
            head, base = pr.get("head") or {}, pr.get("base") or {}
            m = BRANCH.fullmatch(head.get("ref") or "")
            if not m or (head.get("repo") or {}).get("full_name") != repo or base.get("ref") != "main":
                continue
            if pr.get("state") == "closed" and pr.get("merged_at"):
                continue
            found = re.search(r"SHA-256: ([0-9a-f]{64})\b", pr.get("body") or "")
            head_sha = head.get("sha") or ""
            out.append(f"{int(pr['number'])} {'open' if pr.get('state') == 'open' else 'closed'} {m.group(1)} "
                       f"{found.group(1) if found else '-'} {head_sha if re.fullmatch(r'[0-9a-f]{40}', head_sha) else '-'}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("anunta", "ruleaza"):
        p = sub.add_parser(name)
        p.add_argument("--content", type=Path, required=True)
        p.add_argument("--raw", type=Path, required=True)
        p.add_argument("--ledger", type=Path, required=True)
    a = sub.choices["anunta"]
    a.add_argument("--timeout", type=int, default=25, help="secunde pentru Python, după pornire (implicit 25)")
    r = sub.choices["ruleaza"]
    r.add_argument("--processed", type=Path, help="data/processed din starea publicată")
    r.add_argument("--register-day", type=date.fromisoformat)
    r.add_argument("--data-run", type=int)
    r.add_argument("--archive", default="")
    r.add_argument("--data-commit", default="")
    r.add_argument("--fara-stare", default="", help="de ce starea publicată lipsește: A e neîncheiată")
    r.add_argument("--evidence", type=Path, required=True)
    r.add_argument("--manifest", type=Path, help="unde se scrie „<yaml>\\t<dovezi>” pentru fiecare ediție importată")
    r.add_argument("--deja", action="append", help="<data>=<sha256|->: o ediție cu PR deschis sau ramură")
    r.add_argument("--dpi", type=int, default=150)
    r.add_argument("--jobs", type=int, default=2)
    p = sub.add_parser("prs")
    p.add_argument("--repo", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "prs":
        for line in prs(json.load(sys.stdin), args.repo):
            print(line)
        return 0
    if args.cmd == "anunta":
        def expired(*_):
            raise Expired

        signal.signal(signal.SIGALRM, expired)
        signal.signal(signal.SIGTERM, expired)
        signal.alarm(args.timeout)  # scripts/legislatie_local.sh oprește oricum tot procesul la termen
        quick = args.timeout / 2
        try:
            for line in announce(args, lambda url, h: http_get(url, h, timeout=quick)):
                print(line)
        except Expired:
            print(f"MAE: anunțul a depășit {args.timeout} s; rulează scripts/rezumate_local.sh --mae", file=sys.stderr)
            return 1
        return 0
    if not args.fara_stare and not (args.processed and args.register_day and args.data_commit):
        ap.error("ruleaza cere --processed, --register-day și --data-commit, sau --fara-stare")
    return run(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
