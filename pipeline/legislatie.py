"""Actele publicate în Monitorul Oficial care spun, în textul lor, că transpun o directivă urmărită: serviciul
web al Portalului legislativ al Ministerului Justiției (legislatie.just.ro). Decizia proprietarului din
2026-11-30: prima sursă românească preluată automat (până atunci, sursele românești erau căutate și legate de
mână, cu excepția anexei MAE, importată și verificată de mână).

Ce se preia: pentru fiecare directivă urmărită, toate rezultatele căutării în textul actelor după numărul ei,
în fiecare formă în care îl scrie Monitorul Oficial ("2024/825"; "2024/1.069", cu punct la mii: căutarea după
"2024/1069" nu găsește "2024/1.069", verificat la 2026-11-30). Din fiecare act, arhiva păstrează câmpurile
portalului, antetul (până la numărul și data Monitorului Oficial) și numai ferestrele de text din jurul numărului
în care apare verbul „transpune”, nu textul întreg; actele fără o asemenea fereastră sunt doar numărate. O
directivă veche este pomenită în peste o sută de acte (2008/48/CE: 142 la 2026-11-30); prima trecere peste toate
cele 303 directive (2026-11-30): 9.348 de acte găsite, 877 păstrate, 5,9 MB (cu textul ferestrelor tuturor: 57 MB).

Ce ajunge pe site: numai un act care spune el însuși că transpune directiva, într-o frază cu „prezenta”,
„prezentul” (lege, ordonanță, hotărâre, ordin...) urmată de verbul „transpune”/„transpun”, în care directiva
este primul act al Uniunii numit după verb, după o liniuță sau după un punct și virgulă al unei liste. O
directivă numită după alt act în același element („Directiva 2011/90/UE ... de modificare a ... Directivei
2008/48/CE”, „Decizia Consiliului 2003/33/CE ... la Directiva 1999/31/CE”) nu este cea transpusă. Fraza se citează cuvânt cu cuvânt (cu spațiile comasate). Deciziile (Curtea Constituțională,
Înalta Curte, prim-ministrul) sunt lăsate deoparte: citează legi, nu transpun. O căutare fără rezultat nu
spune nimic pe site: numărul unei directive se scrie în mai multe feluri, deci lipsa unui rezultat nu
dovedește lipsa unui act.

Nu oprește niciodată rularea: o directivă care nu poate fi preluată își păstrează rezultatul anterior, cu
ziua lui (pe site, în sursă).

Unde se întreabă: portalul refuză runner-ele GitHub (IP-uri Microsoft din SUA: conexiunea se închide imediat
după TLS, fără niciun răspuns HTTP, cu orice User-Agent; verificat la 2026-12-01), dar răspunde din România.
Rularea zilnică (LEGISLATIE=remote) nu îl mai întreabă: `carry` păstrează arhiva anterioară pentru directivele
urmărite azi și le notează în `celexes`. Portalul îl întreabă proprietarul, de pe calculatorul lui, când
vrea (decizia din 2026-12-01: nimic din afară nu pornește cod pe calculatorul lui): scripts/legislatie_local.sh
ia cea mai nouă arhivă de pe ramura `data`, rulează `python -m pipeline.legislatie <arhivă> <ieșire>` pentru
acele directive și face push cu rezultatul pe ramura `data`, de unde îl ia rularea zilnică următoare. Dacă
între timp arhiva de pe `data` s-a schimbat (o zi nouă sau alt push), `merge` pune în ea numai rezultatele noi.
"""

import json
import re
import sys
import time
import xml.etree.ElementTree as ET  # numai tipurile; textul se citește cu defusedxml
from datetime import date

import httpx
from defusedxml.ElementTree import fromstring as safe_fromstring

from .models import Measure, NationalAct, Source
from .texts import MONTHS_RO

ENDPOINT = "https://legislatie.just.ro/apiws/FreeWebService.svc/SOAP"
SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"
SERVICE_NS = "http://tempuri.org/"
DATA_NS = "http://schemas.datacontract.org/2004/07/FreeWebService"
PAGE_SIZE = 10  # serviciul nu întoarce mai mult de 10 pe pagină, oricât s-ar cere (verificat la 2026-11-30)
MAX_PAGES = 100  # 1.000 de acte pentru o singură formă a numărului: peste, rezultatul este raportat ca incomplet
RULE = "transpune-v1"  # o arhivă după altă regulă de extragere nu se refolosește
BUDGET_SECONDS = 20 * 60  # cât poate lua portalul dintr-o rulare; ce rămâne neîntrebat se întreabă la rularea următoare
REFRESH_DAYS = 7  # o directivă urmărită numai printr-o procedură deschisă (veche, multe rezultate) se reîntreabă săptămânal
WINDOW_BEFORE, WINDOW_AFTER = 1500, 3000  # fereastra de text păstrată în jurul fiecărei apariții a numărului
HEADER_CHARS = 1200  # începutul textului: titlul, emitentul, „Publicat în Monitorul Oficial nr. ... din ...”
QUOTE_MAX = 1200  # o frază mai lungă (o listă de directive) se citează de la început până la verb, apoi elementul
# Tipurile de act care citează legi fără să transpună (verificat la 2026-11-30: deciziile Curții Constituționale
# repetă „ordonanța ... transpune Directiva 2008/48/CE”).
NOT_TRANSPOSING = {"DECIZIE", "SENTINȚĂ", "ÎNCHEIERE", "RECTIFICARE", "COMUNICAT", "AVIZ", "RAPORT", "PROIECT DE LEGE",
                   "DIRECTIVĂ"}
PUBLIC_DOC = "https://legislatie.just.ro/Public/DetaliiDocument/{id}"

# „Publicat în” sau „Publicată în” (legi, ordonanțe, hotărâri); numărul cu punct la mii: „nr. 1.198”.
MO = re.compile(r"Publicat[ăa]?\s+în\s+MONITORUL\s+OFICIAL\s+(?:I\s+)?nr\.\s*(\d+(?:\.\d{3})*(?:\s*bis)?)\s+din\s+(\d{1,2})\s+"
                r"([a-zăâîșț]+)\s+(\d{4})", re.IGNORECASE)
# Orice trimitere la o directivă: „Directiva (UE) 2024/1.069”, „Directivei 2008/48/CE”, „Directiva de punere în
# aplicare 2014/98/UE”, „Directiva delegată (UE) 2025/1.801”, „Directivelor 2005/29/CE”, „Directiva UE 2019/692”,
# „Directivei Consiliului 85/337/CEE”, „Directivei Parlamentului European și a Consiliului 2004/35/CE”.
_QUALIFIERS = (r"(?:(?:de\s+punere\s+în\s+aplicare|delegat\w*|a\s+Consiliului|a\s+Comisiei|Consiliului|Comisiei|"
               r"Parlamentului\s+European\s+și\s+a\s+Consiliului|\((?:UE|CE|CEE|Euratom)\)|UE|CE|CEE|nr\.)\s*)*")
_NUMBER = r"(\d{2,4})\s*/\s*(\d{1,2}\.\d{3}|\d{1,4})(?![\d.]\d)"
DIRECTIVE_REF = re.compile(r"Directiv\w*\s+" + _QUALIFIERS + _NUMBER, re.IGNORECASE)
# Orice act al Uniunii cu număr: primul numit după verb trebuie să fie directiva („Prezentul ordin transpune Decizia
# Consiliului 2003/33/CE … ca urmare a art. 16 … la Directiva 1999/31/CE” nu o transpune pe aceasta din urmă).
EU_ACT = re.compile(r"(Directiv|Decizi|Regulament)\w*(?:-cadru)?\s+" + _QUALIFIERS + _NUMBER, re.IGNORECASE)
VERB = re.compile(r"\btranspun(?:e)?\b", re.IGNORECASE)
SELF = re.compile(r"\bprezent(?:a|ul|ei|ului)\b", re.IGNORECASE)
# Sfârșitul unei fraze: . ! ? urmate de spațiu și de o majusculă, de ghilimele sau de „*)”, dar nu după o
# abreviere („art. I”, „nr. 18”, „alin. (2)”).
ABBREVIATIONS = {"art", "nr", "alin", "lit", "pct", "par", "cap", "secț", "sect", "ord", "hot", "dir", "reg", "pag", "p", "ș.a",
                 "str", "bl", "sc", "ap", "jud", "mun", "dl", "dna", "prof", "dr", "ing", "ec", "lt", "col", "gen", "pr", "sf"}
END = re.compile(r"[.!?](?=\s+[A-ZĂÂÎȘȚŞŢ„\"*(+])")  # și „. + Prezentul ordin” (Ordinul nr. 209/2022)
SELF_GAP = 100  # „prezenta ordonanță de urgență a Guvernului” încape; o propoziție întreagă, nu
SUBJECT_AT = 40  # „Art. 1. - Prezenta lege”, „(2) Prezentul ordin”: subiectul stă la începutul propoziției
GAP_BREAK = re.compile(r"[,;:()]|\bcare\b|\bnu\b", re.IGNORECASE)  # „Prezenta lege nu transpune …” nu este o declarație
CLAUSE = re.compile(r":\s|[\"„«]|\+\s*Articolul\s+\d+\w*\s|(?:^|\s)\+\s")  # unde poate începe citatul, înainte de „prezent…”
# Formulele cu care un act introduce sau modifică text în alt act (verificat la 2026-11-30 pe toate actele găsite).
# Formula trebuie să stea chiar înaintea frazei (după ea pot veni numai „:”, „*”, „ ... ”, ghilimele și „+ Articolul N”,
# pe care portalul îl pune și în textul introdus: Norma ASF nr. 41/2023, pct. 14): „se modifică
# după cum urmează: 1. … se abrogă. Prezenta lege transpune …” (Legea nr. 157/2011) este nota actului însuși.
INSERTED = re.compile(r"(?:(?:va|vor)\s+avea\s+următorul\s+cuprins|cu\s+următorul\s+cuprins|următoarea\s+mențiune|"
                      r"următorul\s+conținut|după\s+cum\s+urmează)\s*:?(?:\s*\*)*(?:\s*\.\.\.)*\s*[\"„«]?"
                      r"(?:\s*\+\s*Articolul\s+[\w^]+)?\s*$",
                      re.IGNORECASE)
# Sfârșitul semnăturilor și al despărțitoarelor de după ultima frază a actului: nu intră niciodată în citat (numele
# semnatarilor nu se publică).
SIGNATURE = re.compile(r"\s(?:p\.\s+(?:Ministr|Președint|Viceprim|Prim-ministr|Guvernator|Secretar)\w*|PRIM-MINISTRU|"
                       r"PREȘEDINTELE|Contrasemnează|București,\s+\d|[-_─━=]{3,}|\+(?=\s))")
QUOTE_END = re.compile(r"[.!?;][\"”“»]+(?=\s|$)")  # și închideri imbricate: „… 2006.»" 19.” (Legea nr. 27/2007)  # „… 2008.” sau „… 2008."”: fraza introdusă se încheie la ghilimele
ROMAN_AFTER = {"art", "articolul", "cap", "capitolul", "titlul", "secț", "secțiunea", "pct", "anexa"}
BREAK = re.compile(r"\s\.\.\.\s|\+\s*(?:Articolul|Capitolul|Titlul|Anexa|Secțiunea|Partea|Art\.)(?:\s+[\w^.]+)?\s")  # paragraf nou
STARS = re.compile(r"(?:^|\s)\*(?:\s*\*){0,2}\s")  # nota de la sfârșitul actului: „* * * Prezenta lege transpune …”
ITEM = re.compile(r"\s[—–]\s|;\s|:\s")  # elementele unei liste: liniuțe, punct și virgulă, două puncte


def number(celex: str) -> tuple[str, int]:
    """32024L1069 -> ("2024", 1069); 31991L0271 -> ("91", 271): înainte de 1999, Monitorul Oficial scrie anul
    din două cifre („Directiva 91/271/CEE”), ca Jurnalul Oficial."""
    year, num = int(celex[1:5]), int(celex[6:10])
    return (str(year)[2:] if year < 1999 else str(year)), num


def queries(celex: str) -> list[str]:
    """Formele numărului de căutat: cu și fără punctul de la mii."""
    year, num = number(celex)
    out = [f"{year}/{num}"]
    if num >= 1000:
        out.append(f"{year}/{num // 1000}.{num % 1000:03d}")
    return out


def _same(celex: str, year: str, num: str) -> bool:
    y, n = number(celex)
    return year in (y, str(int(celex[1:5]))) and int(num.replace(".", "")) == n


# --- Serviciul ----------------------------------------------------------------------------------------

def _soap(client: httpx.Client, action: str, body: str) -> ET.Element:
    envelope = f'<s:Envelope xmlns:s="{SOAP_NS}"><s:Body>{body}</s:Body></s:Envelope>'
    for attempt in range(3):
        try:
            r = client.post(ENDPOINT, content=envelope.encode(), timeout=60, headers={
                "Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"{SERVICE_NS}IFreeWebService/{action}"'})
            if r.status_code < 500:
                break
        except httpx.TransportError:
            if attempt == 2:
                raise
        if attempt < 2:
            time.sleep(5 * 2**attempt)
    r.raise_for_status()
    if b"<!DOCTYPE" in r.content or b"<!ENTITY" in r.content:  # un răspuns SOAP nu are niciuna
        raise ValueError("răspuns al Portalului legislativ cu DOCTYPE sau ENTITY; refuzat")
    return safe_fromstring(r.content)


def token(client: httpx.Client) -> str:
    root = _soap(client, "GetToken", f'<GetToken xmlns="{SERVICE_NS}"/>')
    tok = root.findtext(f".//{{{SERVICE_NS}}}GetTokenResult")
    if not tok:
        raise ValueError("Portalul legislativ nu a dat un token")
    return tok


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def search(client: httpx.Client, tok: str, text: str, page: int) -> list[dict]:
    """O pagină de rezultate (paginile încep de la 1; 0 întoarce aceeași pagină ca 1)."""
    nil = 'i:nil="true" xmlns:i="http://www.w3.org/2001/XMLSchema-instance"'
    body = (f'<Search xmlns="{SERVICE_NS}"><SearchModel xmlns:a="{DATA_NS}">'
            f"<a:NumarPagina>{page}</a:NumarPagina><a:RezultatePagina>{PAGE_SIZE}</a:RezultatePagina>"
            f"<a:SearchAn {nil}/><a:SearchNumar {nil}/><a:SearchText>{_escape(text)}</a:SearchText><a:SearchTitlu {nil}/>"
            f"</SearchModel><tokenKey>{_escape(tok)}</tokenKey></Search>")
    root = _soap(client, "Search", body)
    if root.find(f".//{{{SERVICE_NS}}}SearchResult") is None:
        raise ValueError(f"răspuns neașteptat al Portalului legislativ pentru {text!r}")
    return [{child.tag.split("}")[1]: (child.text or "") for child in leg}
            for leg in root.iter(f"{{{DATA_NS}}}Legi")]


def _id(item: dict) -> str | None:
    """Id-ul documentului din legătura lui; None pentru un rezultat fără legătură (sărit și numărat)."""
    m = re.search(r"/DetaliiDocument/(\d+)$", (item.get("LinkHtml") or "").strip())
    return m.group(1) if m else None


def _windows(text: str, celex: str) -> list[list]:
    """Ferestrele de text din jurul fiecărei trimiteri la directivă, unite unde se suprapun: [poziția în text, textul]."""
    spans = []
    for m in DIRECTIVE_REF.finditer(text):
        if _same(celex, m.group(1), m.group(2)):
            spans.append([max(0, m.start() - WINDOW_BEFORE), min(len(text), m.end() + WINDOW_AFTER)])
    merged: list[list[int]] = []
    for s in spans:
        if merged and s[0] <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], s[1])
        else:
            merged.append(s)
    return [[a, text[a:b]] for a, b in merged]


def _header(text: str) -> str:
    """Antetul: până la sfârșitul rândului „Publicat(ă) în MONITORUL OFICIAL nr. ... din ...”, altfel începutul textului."""
    m = MO.search(text[:HEADER_CHARS])
    return text[:m.end()] if m else text[:HEADER_CHARS]


def slim(item: dict, celex: str) -> dict | None:
    """Ce păstrează arhiva dintr-un rezultat: câmpurile portalului, antetul și numai ferestrele în care apare verbul
    „transpune” (regula nu găsește o declarație nicăieri altundeva; prima trecere peste toate directivele, cu toate
    ferestrele, avea 57 MB la 2026-11-30)."""
    text = item.get("Text", "")
    doc_id = _id(item)
    if doc_id is None:
        return None
    return {
        "id": doc_id,
        "tip": item.get("TipAct", "").strip(),
        "numar": item.get("Numar", "").strip(),
        "titlu": item.get("Titlu", ""),
        "emitent": item.get("Emitent", "").strip(),
        "publicatie": item.get("Publicatie", "").strip(),
        "vigoare": item.get("DataVigoare", "").strip(),
        "antet": _header(text),
        "lungime": len(text),
        "ferestre": [w for w in _windows(text, celex) if VERB.search(w[1])],
    }


class OutOfTime(Exception):
    """Bugetul rulării s-a epuizat în mijlocul unei directive: ea își păstrează rezultatul anterior."""


def fetch_one(client: httpx.Client, tok: str, celex: str, deadline: float | None = None) -> dict:
    """Actele în care apare numărul directivei, fiecare o dată: păstrate numai cele în care, lângă număr, apare
    verbul „transpune” (`found`: câte erau în total). O căutare care trece de MAX_PAGES, a cărei pagină repetă
    pagina dinainte (paginarea ignorată) sau care dă rezultate fără legătura documentului (`skipped`, sărite)
    este „incompletă”.
    `deadline` (time.monotonic()) se verifică înaintea fiecărei pagini."""
    docs: dict[str, dict] = {}
    incomplete, skipped = [], 0
    for q in queries(celex):
        seen: list[str] = []
        for page in range(1, MAX_PAGES + 1):
            if deadline is not None and time.monotonic() > deadline:
                raise OutOfTime(celex)
            items = search(client, tok, q, page)
            slimmed = [slim(item, celex) for item in items]
            if any(d is None for d in slimmed):  # un act fără legătură ar părea „dispărut”: căutarea nu e completă
                skipped += sum(d is None for d in slimmed)
                if q not in incomplete:
                    incomplete.append(q)
            ids = [d["id"] for d in slimmed if d]
            if page > 1 and ids and ids == seen:
                if q not in incomplete:
                    incomplete.append(q)
                break
            seen = ids
            for d in slimmed:
                if d and (d["id"] not in docs or (d["ferestre"] and not docs[d["id"]]["ferestre"])):
                    docs[d["id"]] = d
            if len(items) < PAGE_SIZE:
                break
        else:
            if q not in incomplete:
                incomplete.append(q)
    # Se păstrează numai actele cu o fereastră în care apare verbul; celelalte sunt doar numărate.
    kept = [d for d in docs.values() if d["ferestre"]]
    return {"docs": sorted(kept, key=lambda d: int(d["id"])), "found": len(docs), "incomplete": incomplete,
            "skipped": skipped}


def due(previous: dict | None, celexes: dict[str, str], day: date) -> list[str]:
    """Ce se întreabă azi: orice directivă nouă în listă, zilnic cele urmărite printr-un termen, săptămânal cele
    urmărite numai printr-o procedură deschisă (directive vechi, cu multe rezultate). `celexes`: CELEX -> motivul
    urmăririi (run.select). Ordinea: întâi cele neîntrebate niciodată, apoi cele cu răspunsul cel mai vechi (la
    aceeași zi, întâi cele urmărite printr-un termen, mai rapide), ca un buget de timp epuizat să nu amâne mereu
    aceleași directive."""
    known = (previous or {}).get("results", {}) if (previous or {}).get("rule") == RULE else {}
    out = []
    for celex, reason in celexes.items():
        last = known.get(celex, {}).get("day")
        if last is None or reason != "open_case" or (day - date.fromisoformat(last)).days >= REFRESH_DAYS:
            out.append(celex)
    return sorted(out, key=lambda c: (c in known, known.get(c, {}).get("day", ""), celexes[c] == "open_case", c))


def _kept(n: int) -> str:
    return f"se păstrează rezultatele anterioare pentru {n} directive" if n else "nu există încă rezultate anterioare de păstrat"


def _known(previous: dict | None) -> dict:
    """Intrările folosibile ale arhivei anterioare după regula de acum; {} pentru o arhivă care nu se poate citi."""
    try:
        known = (previous or {}).get("results", {}) if (previous or {}).get("rule") == RULE else {}
        return {c: r for c, r in known.items() if _valid(r)}  # o intrare stricată nu se păstrează
    except Exception as e:  # noqa: BLE001 - o arhivă anterioară cu alt format: se pornește de la zero
        print(f"arhiva anterioară a Portalului legislativ nu poate fi citită ({type(e).__name__}: {e}); se ignoră")
        return {}


def carry(celexes: dict[str, str], day: date, previous: dict | None) -> dict:
    """Arhiva zilei fără să fie întrebat portalul (rularea zilnică de pe GitHub, pe care portalul o refuză):
    rezultatele anterioare ale directivelor urmărite azi, iar în `celexes` lista lor, pe care o întreabă apoi
    proprietarul de pe calculatorul lui (`main`, prin scripts/legislatie_local.sh)."""
    known = _known(previous)
    results = {c: known[c] for c in celexes if c in known}
    todo = due({"rule": RULE, "results": known}, celexes, day)
    print(f"Portalul legislativ nu se întreabă de aici (îl întreabă scripts/legislatie_local.sh, din România); "
          f"{_kept(len(results))} ({len(todo)} din {len(celexes)} directive sunt de întrebat)")
    return {"rule": RULE, "celexes": dict(sorted(celexes.items())), "results": results, "failed": [], "postponed": todo}


def fetch(client: httpx.Client, celexes: dict[str, str], day: date, previous: dict | None,
          budget: float = BUDGET_SECONDS, accepted: list[str] | None = None) -> dict:
    """Arhiva zilei: rezultatele proaspete pentru `due`, ale arhivei anterioare pentru celelalte și pentru
    orice directivă care nu a putut fi preluată acum (cu ziua lor). Nu ridică niciodată o excepție. În
    `accepted`, dacă e dată, se adaugă directivele care au primit acum un rezultat nou (pentru `merge`)."""
    known = _known(previous)
    results = {c: known[c] for c in celexes if c in known}
    todo = due({"rule": RULE, "results": known}, celexes, day)
    base = {"rule": RULE, "celexes": dict(sorted(celexes.items()))}
    failed: list[str] = []
    try:
        tok = token(client)
    except Exception as e:  # noqa: BLE001 - o sursă suplimentară: nu oprește niciodată rularea
        print(f"Portalul legislativ nu răspunde ({type(e).__name__}: {e}); {_kept(len(results))}")
        return {**base, "results": results, "failed": sorted(todo), "postponed": []}
    deadline = time.monotonic() + budget
    for i, celex in enumerate(todo):
        try:
            try:
                fresh = fetch_one(client, tok, celex, deadline)
            except OutOfTime:
                raise
            except Exception:  # noqa: BLE001
                # Un token expirat primește tot 500 (verificat la 2026-11-30: după vreo 20 de minute, fiecare cerere a
                # eșuat): se cere unul nou și se încearcă o dată din nou, dacă bugetul nu s-a epuizat.
                if time.monotonic() > deadline:
                    raise OutOfTime(celex) from None
                tok = token(client)
                fresh = fetch_one(client, tok, celex, deadline)
        except OutOfTime:
            later = todo[i:]
            print(f"Portalul legislativ: bugetul de {budget / 60:.0f} minute s-a epuizat; {len(later)} directive se întreabă "
                  "la rularea următoare (își păstrează rezultatul anterior, unde există)")
            return {**base, "results": results, "failed": failed, "postponed": later}
        except Exception as e:  # noqa: BLE001
            failed.append(celex)
            print(f"{celex}: Portalul legislativ nu a putut fi întrebat ({type(e).__name__}: {e}); "
                  f"se păstrează rezultatul din {known.get(celex, {}).get('day', 'nicio zi anterioară')}")
            continue
        if fresh["skipped"]:
            print(f"{celex}: Portalul legislativ a dat {fresh['skipped']} rezultate fără legătura documentului; sărite")
        if fresh["incomplete"] and celex in known and not known[celex].get("incomplete"):
            # Un rezultat incomplet nu înlocuiește unul complet (altfel actele lipsă ar apărea ca „dispărute”).
            failed.append(celex)
            print(f"{celex}: căutarea pe Portalul legislativ este incompletă azi ({', '.join(fresh['incomplete'])}); "
                  f"se păstrează rezultatul complet din {known[celex]['day']}")
            continue
        results[celex] = {"day": day.isoformat(), **fresh}
        if accepted is not None:
            accepted.append(celex)
    return {**base, "results": results, "failed": failed, "postponed": []}


def main(argv: list[str]) -> int:
    """`python -m pipeline.legislatie <arhiva rulării zilnice> <ieșire> [<lista întrebate>]`, din România
    (scripts/legislatie_local.sh): întreabă portalul pentru directivele din `celexes` ale arhivei (scrise de `carry`)
    și scrie noua arhivă; în al treilea fișier, dacă e dat, lista JSON a directivelor care au primit acum un rezultat
    nou (pentru `merge`). Codul de ieșire este 1 numai când arhiva de intrare nu poate fi folosită sau portalul nu a
    răspuns la nimic."""
    from .run import USER_AGENT  # aici, nu sus: run importă acest modul

    src, out = argv[:2]
    archive = json.loads(open(src, encoding="utf-8").read())
    celexes = archive.get("celexes") if isinstance(archive, dict) else None
    if not isinstance(celexes, dict) or not celexes or not all(isinstance(v, str) for v in celexes.values()):
        print(f"{src}: arhiva nu are lista directivelor urmărite (`celexes`); nimic de întrebat")
        return 1
    with httpx.Client(headers={"User-Agent": USER_AGENT}) as client:
        accepted: list[str] = []
        fresh = fetch(client, celexes, date.today(), archive, accepted=accepted)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(fresh, f, ensure_ascii=False, indent=1)
    if len(argv) > 2:
        with open(argv[2], "w", encoding="utf-8") as f:
            json.dump(sorted(accepted), f)
    asked = len(accepted)  # nu după ziua rezultatelor: o interogare poate trece de miezul nopții
    print(f"Portalul legislativ: {asked} directive cu rezultat nou acum, {len(fresh['failed'])} eșuate, "
          f"{len(fresh['postponed'])} amânate; {len(fresh['results'])} din {len(celexes)} au un rezultat")
    return 0 if asked or not (fresh["failed"] or fresh["postponed"]) else 1


def _day(entry) -> date | None:
    try:
        return date.fromisoformat(entry["day"])
    except (KeyError, TypeError, ValueError):
        return None


def _whole(archive) -> bool:
    """O arhivă scrisă de `carry` sau `fetch` după regula de acum, cu toată structura pe care o citesc `main` și
    `merge`: o arhivă stricată nu se rescrie cu o stare inventată și nu se publică una pe care `main` ar refuza-o."""
    if not isinstance(archive, dict) or archive.get("rule") != RULE:
        return False
    celexes = archive.get("celexes")
    return (isinstance(celexes, dict) and bool(celexes)
            and all(isinstance(c, str) and isinstance(v, str) for c, v in celexes.items())
            and isinstance(archive.get("results"), dict)
            and all(isinstance(archive.get(k), list) and all(isinstance(c, str) for c in archive[k])
                    for k in ("failed", "postponed")))


def merge(base: dict, fresh: dict, accepted: list[str], target: dict) -> dict | None:
    """Rezultatele proaspete ale scriptului local, puse într-o arhivă care s-a schimbat pe ramura `data` de la
    interogare (o zi nouă sau alt push): `base` este arhiva interogată, `fresh` ieșirea lui `main`, `accepted`
    directivele care au primit în execuția aceasta un rezultat nou (`fetch`), `target` arhiva de acum. Se păstrează
    lista (`celexes`), regula și starea țintei (`failed`, `postponed`); se importă numai rezultatele din `accepted`,
    pentru directive pe care ținta le urmărește încă. Un rezultat complet al țintei nu este înlocuit de unul
    incomplet. Unul pe care l-a schimbat altcineva după interogare rămâne, afară de cazul în care cel local e dintr-o
    zi mai nouă; dacă ziua lui nu se poate citi, ordinea nu se poate stabili și rămâne tot el. None când regulile
    rezultatului și ale țintei diferă sau ținta nu e întreagă (`_whole`): nu se poate îmbina."""
    if not (isinstance(fresh, dict) and fresh.get("rule") == RULE and _whole(target)):
        return None
    celexes, results = target["celexes"], target["results"]
    before = base.get("results", {}) if isinstance(base, dict) and isinstance(base.get("results"), dict) else {}
    mine = _known(fresh)
    merged, imported = dict(results), []
    for celex in sorted({c for c in accepted if isinstance(c, str)}):
        entry = mine.get(celex)
        if entry is None or celex not in celexes:
            continue  # fără rezultat folosibil, sau nu mai e urmărită
        if celex in results:
            other = results[celex]
            if celex not in before or other != before[celex]:  # schimbată de altcineva după interogare
                theirs, ours = _day(other), _day(entry)
                if theirs is None or ours is None or theirs >= ours:
                    continue
            if _valid(other) and entry.get("incomplete") and not other.get("incomplete"):
                continue
        merged[celex] = entry
        imported.append(celex)
    print(f"Portalul legislativ: {len(imported)} rezultate proaspete puse în arhiva nouă; "
          f"{len(merged)} din {len(celexes)} directive au un rezultat")
    return {**target, "results": merged,
            "failed": [c for c in target["failed"] if c not in imported],
            "postponed": [c for c in target["postponed"] if c not in imported]}


def merge_main(argv: list[str]) -> int:
    """`python -m pipeline.legislatie merge <arhiva interogată> <rezultat> <lista întrebate> <arhiva de acum>
    <ieșire>` (scripts/legislatie_local.sh). Codul de ieșire este 1 când arhivele nu se pot citi sau îmbina."""
    try:
        base, fresh, accepted, target = (json.loads(open(p, encoding="utf-8").read()) for p in argv[:4])
        merged = merge(base, fresh, accepted, target) if isinstance(accepted, list) else None
    except (OSError, ValueError) as e:
        print(f"arhivele nu se pot citi ({type(e).__name__}: {e})")
        return 1
    if merged is None:
        print("arhivele nu se pot îmbina (altă regulă de extragere, fără lista directivelor urmărite sau stricate)")
        return 1
    with open(argv[4], "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=1)
    return 0


def _valid(entry) -> bool:
    """O intrare a arhivei care se poate folosi: zi ISO, listă de acte cu fiecare câmp pe care îl citește `acts`
    (șiruri, lungimea întreagă, ferestre [poziție întreagă, text]) și lista căutărilor incomplete."""
    try:
        date.fromisoformat(entry["day"])
        return (isinstance(entry["docs"], list) and isinstance(entry.get("incomplete", []), list)
                and all(_valid_doc(d) for d in entry["docs"]))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def _valid_doc(d) -> bool:
    return (all(isinstance(d[k], str) for k in ("id", "tip", "numar", "titlu", "antet"))
            and isinstance(d["lungime"], int) and isinstance(d["ferestre"], list)
            and all(isinstance(w, list) and len(w) == 2 and isinstance(w[0], int) and isinstance(w[1], str)
                    for w in d["ferestre"]))


def complete(archive: dict | None) -> list[str]:
    """Directivele pentru care arhiva are un rezultat complet după regula de acum: numai acestea se compară între
    rulări (changes.py), ca o căutare incompletă sau o arhivă după altă regulă să nu dea acte „noi” sau „dispărute”."""
    if not archive or archive.get("rule") != RULE:
        return []
    return sorted(c for c, r in archive.get("results", {}).items() if _valid(r) and not r.get("incomplete"))


# --- Extragerea ---------------------------------------------------------------------------------------

def _clean(text: str) -> str:
    """Spațiile comasate; ş/ţ cu sedilă scrise ș/ț (ca titlurile din Cellar)."""
    return " ".join(text.replace("\ufeff", "").replace("ş", "ș").replace("ţ", "ț").replace("Ş", "Ș").replace("Ţ", "Ț").split())


def _ends(text: str) -> list[int]:
    """Pozițiile de după sfârșitul fiecărei fraze. Portalul desparte paragrafele cu „ ... ”, marchează articolele cu
    „+ Articolul N” și notele cu „*”/„* * *” (verificat la 2026-11-30): și acestea încheie o frază."""
    out = []
    for m in END.finditer(text):
        raw = re.search(r"([\wăâîșțĂÂÎȘȚ.]+)$", text[:m.start()])
        word = re.search(r"([\wăâîșț.]+)$", text[:m.start()].lower())
        prev = re.search(r"([\wăâîșț]+)\.?\s+[ivxlc]+$", text[:m.start()].lower())
        if word and (word.group(1).rstrip(".") in ABBREVIATIONS or re.fullmatch(r"[a-z]", raw.group(1))):
            continue  # „art.”, „nr.”, „alin.”, o literă de enumerare („lit. a.”; nu „Partea I.”)
        if word and re.fullmatch(r"[ivxlc]+", word.group(1)) and prev and prev.group(1) in ROMAN_AFTER:
            continue  # „art. I.”, dar nu „Partea I.” la sfârșitul unei fraze
        out.append(m.end())
    for m in BREAK.finditer(text):
        if m.group(0).strip() == "..." and re.search(r"[:;,]\s*$", text[:m.start()]):
            continue  # „transpune: – Directiva …; ... – Directiva …”: elementele aceleiași liste
        out += [m.start(), m.end()]  # fraza dinainte se încheie înainte de marcaj, următoarea începe după el
    out += [m.end() for m in STARS.finditer(text)]
    return sorted(set(out))


# Felul actului din „prezenta/prezentul …”: când diferă de tipul actului din portal („Prezenta ordonanță” într-o
# lege de aprobare), fraza este a actului aprobat sau modificat, introdusă în text.
KIND_AFTER = re.compile(r"\s+(ordonanț[ăae]\s+de\s+urgenț[ăae]|ordonanț[ăae]|leg[ei]|hotăr[âa]r[ei]|ordin(?:ul)?)\b", re.IGNORECASE)
# „+ Articolul 40^10”: un articol introdus între articolele altui act (Codul fiscal, în OG nr. 6/2020). Contează
# numai când subiectul numește o parte a unui act („prezentului capitol/titlu/articol”), nu un act: un act de modificare introduce
# articole „N^M” în altul și se încheie cu nota lui („Prezenta hotărâre transpune”, HG nr. 645/2021).
INSERTED_ARTICLE = re.compile(r"\+\s*Articolul\s+\d+\^\d+\s")
PART_AFTER = re.compile(r"\s+(?:capitol|titlu|articol|secțiun|anex|părți|parte|cod)\w*\b", re.IGNORECASE)


def _kind(text: str, at: int) -> str | None:
    m = KIND_AFTER.match(text, at)
    if not m:
        return None
    word = " ".join(m.group(1).lower().replace("ţ", "ț").split())
    for stem, kind in (("ordonanț", None), ("leg", "LEGE"), ("hotăr", "HOTĂRÂRE"), ("ordin", "ORDIN")):
        if word.startswith(stem):
            if stem == "ordonanț":
                return "ORDONANȚĂ DE URGENȚĂ" if "urgen" in word else "ORDONANȚĂ"
            return kind
    return None


ARTICLE = re.compile(r"\+\s*(?:Articolul|Capitolul|Titlul|Anexa|Secțiunea|Partea)\b")  # marcajele actului însuși
KNOWN_KINDS = {"LEGE", "ORDONANȚĂ", "ORDONANȚĂ DE URGENȚĂ", "HOTĂRÂRE", "ORDIN"}


def _open_quote(text: str, at: int) -> bool:
    """Ghilimele deschise și neînchise înainte de `at`, de la ultimul marcaj de articol al actului („+ Articolul N”;
    textul introdus într-un act scrie „Art. 5.”). Portalul închide „ cu “ sau cu ” (verificat la 2026-11-30); "
    deschide când e lipit de cuvântul următor („cuprins: "Art. 294.”) și închide când e lipit de cel dinainte."""
    begin = max([m.end() for m in ARTICLE.finditer(text, 0, at)], default=0)
    part = text[begin:at]
    if part.count("„") > part.count("“") + part.count("”") or part.count("«") > part.count("»"):
        return True
    open_ = False
    for m in re.finditer('"', part):
        after = part[m.end():m.end() + 1]
        before = part[m.start() - 1:m.start()] if m.start() else " "
        if before.isspace() and after and not after.isspace():
            open_ = True
        elif not before.isspace():
            open_ = False
    return open_ or (text[at - 1:at] == '"' and not text[at:at + 1].isspace())


def declarations(window: str, celex: str, cut_before: bool = False, cut_after: bool = False,
                 kind: str | None = None) -> list[tuple[str, bool]]:
    """Frazele din fereastră în care actul spune că transpune directiva: (citatul, frază a altui act).
    `cut_before`/`cut_after`: fereastra începe/se termină în interiorul textului actului; o frază tăiată de
    marginea ei se citează cu „[…]” la capătul tăiat.

    „prezenta/prezentul …” trebuie să stea cel mult SELF_GAP caractere înaintea verbului, fără virgulă, „;”, „:”,
    paranteză, „care” sau „nu” între ele („Prezenta strategie … vizează conformarea cu Legea … care transpune Directiva …”
    nu spune nimic despre ea însăși; verificat la 2026-11-30). Citatul începe la ultima graniță dinaintea lui:
    începutul frazei, „:”, ghilimele, „+ Articolul N”. Directiva trebuie să fie primul act al Uniunii numit după
    verb în elementul ei („transpune Decizia Consiliului 2003/33/CE … la Directiva 1999/31/CE” nu o transpune pe
    aceasta din urmă). O frază dintre ghilimele deschise, precedată de o formulă de modificare („cu următorul
    cuprins”, „va avea următorul cuprins”, „după cum urmează”...) sau al cărei „prezent…” numește alt fel de act
    decât `kind` („Prezenta ordonanță” într-o lege), sau care stă într-un articol „N^M” și are ca subiect o parte
    de act („prezentului capitol”) este a altui act: actul o
    introduce în textul aceluia sau o reproduce. O frază din același paragraf cu una dintre acestea, fără
    ghilimele închise între ele, este și ea a altui act (Legea nr. 190/2022, pct. 59: două fraze). „prin
    prezenta …” nu este subiectul („OUG nr. 99/2006, cu modificările aduse prin prezenta ordonanță de urgență,
    transpune …” spune ceva despre OUG nr. 99/2006). Semnăturile și despărțitoarele de după ultima frază nu intră
    în citat."""
    text = _clean(window)
    ends = _ends(text)
    paragraphs = sorted({0, *(m.end() for m in BREAK.finditer(text)), *(m.end() for m in STARS.finditer(text))})
    other_paragraphs: set[int] = set()  # paragrafele cu o frază a altui act
    out = []
    for verb in VERB.finditer(text):
        sentence_start = max([e for e in ends if e <= verb.start()], default=0)
        stop = min([e for e in ends if e > verb.end()], default=len(text))
        selves = [m for m in SELF.finditer(text, max(sentence_start, verb.start() - SELF_GAP), verb.start())
                  if not re.search(r"\bprin\s+$", text[:m.start()], re.IGNORECASE)]
        if selves and not GAP_BREAK.search(text[selves[-1].end():verb.start()]):
            subject = selves[-1]
        else:
            # „Prezenta lege asigură …, și transpune Directiva …” (Legea nr. 51/2025, Legea nr. 181/2026): verbul
            # coordonat cu „și”, propoziția începe cu „prezenta/prezentul”, fără „care” între ele.
            clause = max([m.end() for m in CLAUSE.finditer(text, sentence_start, verb.start())], default=sentence_start)
            subject = SELF.search(text, clause, min(verb.start(), clause + SUBJECT_AT))
            if not (subject and re.search(r"\bși\s+$", text[:verb.start()])
                    and not re.search(r"\b(?:care|nu)\b", text[subject.end():verb.start()], re.IGNORECASE)):
                continue
        start = max([m.end() for m in CLAUSE.finditer(text, sentence_start, subject.start())], default=sentence_start)
        before = text[max(0, start - 200):start]
        opened = _open_quote(text, start)
        said = _kind(text, subject.end())
        other_kind = bool(kind and kind.upper() in KNOWN_KINDS and said and said != kind.upper())
        article = max(ARTICLE.finditer(text, 0, start), key=lambda m: m.start(), default=None)
        paragraph = max(p for p in paragraphs if p <= start)
        same_paragraph = paragraph in other_paragraphs and not QUOTE_END.search(text, paragraph, start)
        inserted = bool(opened or INSERTED.search(before) or other_kind or same_paragraph
                        or (article and PART_AFTER.match(text, subject.end()) and INSERTED_ARTICLE.match(text, article.start())))
        if inserted:
            other_paragraphs.add(paragraph)
        signature = SIGNATURE.search(text, verb.end(), stop)
        if signature:
            stop = signature.start()
        if opened:  # se termină la închiderea ghilimelelor, dacă vine înaintea sfârșitului frazei
            close = QUOTE_END.search(text, verb.end(), stop)
            stop = close.start() + 1 if close else stop
        tail = text[verb.end():stop]
        cuts = [0] + [m.end() for m in ITEM.finditer(tail)]
        for k, cut in enumerate(cuts):
            piece = tail[cut:cuts[k + 1] if k + 1 < len(cuts) else len(tail)]
            ref = EU_ACT.search(piece)
            if not ref:
                continue
            if not (ref.group(1).lower().startswith("directiv") and _same(celex, ref.group(2), ref.group(3))):
                continue  # primul act numit în acest element nu este directiva (cea pomenită după el nu contează)
            sentence = text[start:stop].strip()
            truncated = False
            if len(sentence) > QUOTE_MAX:
                head = text[start:verb.end()].strip()
                if len(head) > 400:  # „Prezenta lege asigură … [o listă lungă] … și transpune”
                    first = head.rfind(" ", 0, 120)
                    first = first if first > 0 else 120
                    near = head.find(" ", len(head) - 40)
                    near = near + 1 if near != -1 else len(head) - 40
                    head = f"{head[:first]} […] {head[near:]}"
                item = _around(piece, ref).strip(" ;:—–")
                gap = " " if k == 0 or item.startswith("[…]") else " […] "
                sentence = f"{head}{gap}{item}"
            # Un capăt rupt de un marcaj al portalului („(”, „Capitolul 19 -”): se taie și se marchează.
            ragged = re.search(r"\s*(?:\(|[-–—]|\b(?:Capitolul|Anexa|Articolul|Titlul)\s+\w+\s*[-–—]?)\s*$", sentence)
            if ragged and not sentence.endswith("[…]"):
                sentence, truncated = sentence[:ragged.start()].rstrip(), True
            # Ghilimele de închidere fără pereche în citat (ale textului introdus) se lasă deoparte.
            if sentence.endswith(("”", "“", "»")):
                opening = "«" if sentence[-1] == "»" else "„"
                closing = sentence.count("»") if opening == "«" else sentence.count("”") + sentence.count("“")
                if closing > sentence.count(opening):
                    sentence = sentence[:-1].rstrip()
            if start == 0 and cut_before:
                sentence = f"[…] {sentence}"
            if truncated or (stop == len(text) and cut_after):
                sentence = f"{sentence} […]"
            out.append((sentence, inserted))
            break
    return out


def _around(piece: str, ref: re.Match) -> str:
    """Dintr-un element prea lung al unei liste: textul din jurul trimiterii la directivă, tăiat la cuvinte, cu „[…]"."""
    a, b = max(0, ref.start() - 400), min(len(piece), ref.end() + 250)
    if a > 0:
        a = piece.find(" ", a) + 1 or a
    if b < len(piece):
        b = piece.rfind(" ", ref.end(), b) if piece.rfind(" ", ref.end(), b) > 0 else b
    return ("[…] " if a > 0 else "") + piece[a:b].strip() + (" […]" if b < len(piece) else "")


def _journal(header: str) -> tuple[str, date] | None:
    m = MO.search(_clean(header))
    if not m or m.group(3).lower() not in MONTHS_RO:
        return None
    try:
        day = date(int(m.group(4)), MONTHS_RO.index(m.group(3).lower()) + 1, int(m.group(2)))
    except ValueError:  # „31 iunie”: antetul nu dă o dată, ca un antet fără Monitorul Oficial
        return None
    return " ".join(m.group(1).split()), day


def acts(archive: dict | None, celex: str) -> tuple[list[NationalAct], list[str]]:
    """Actele de arătat pentru o directivă și rândurile pentru raportul rulării."""
    if not archive or archive.get("rule") != RULE or celex not in archive.get("results", {}):
        return [], []
    entry = archive["results"][celex]
    if not _valid(entry):
        return [], [f"{celex}: rezultatul Portalului legislativ din arhivă nu se poate citi; nu este arătat"]
    retrieved = date.fromisoformat(entry["day"])
    out, notes = [], []
    for q in entry.get("incomplete", []):
        notes.append(f"{celex}: căutarea „{q}” pe Portalul legislativ este incompletă (peste {MAX_PAGES} de pagini, o "
                     "pagină repetată sau rezultate fără legătura documentului)")
    for d in entry["docs"]:
        if d["tip"].upper() in NOT_TRANSPOSING:
            continue
        found = [x for at, w in d["ferestre"]
                 for x in declarations(w, celex, cut_before=at > 0, cut_after=at + len(w) < d["lungime"], kind=d["tip"])]
        if not found:
            continue
        found.sort(key=lambda x: x[1])  # fraza actului însuși, dacă are una, înaintea frazei altui act (OG nr. 6/2020)
        journal = _journal(d["antet"])
        if journal is None:
            notes.append(f"{celex}: actul {d['id']} ({_clean(d['titlu'])[:80]}) spune că transpune directiva, dar antetul "
                         "lui nu dă numărul și data Monitorului Oficial; nu este arătat")
            continue
        # Câmpul „Titlu” al portalului continuă cu „EMITENT … PUBLICAT ÎN …”: titlul se oprește acolo.
        title = re.split(r"\s+EMITENT\b", _clean(d["titlu"]), maxsplit=1)[0].strip()
        out.append(NationalAct(
            doc_id=d["id"], kind_ro=d["tip"], number=d["numar"], title=title,
            journal_number=journal[0], journal_date=journal[1],
            quote=found[0][0], inserted=found[0][1],
            sources=[Source(label=f"Portalul legislativ (legislatie.just.ro), {title[:120]}",
                            url=PUBLIC_DOC.format(id=d["id"]), retrieved=retrieved)],
        ))
    out.sort(key=lambda a: (a.journal_date, a.doc_id))
    return out, notes


def same_journal(number, day, other_number, other_day) -> bool:
    """Același număr al Monitorului Oficial și aceeași dată, cu două toleranțe văzute la 2026-11-30: portalul nu
    scrie „bis” („nr. 517” pentru ordinul pe care Cellar îl dă în „517 bis”), iar Cellar dă uneori data cu o zi
    mai devreme (346 din 4.04.2021 pentru MO nr. 346 din 5.04.2021). Datele pot fi date sau șiruri ISO."""
    if not number or not other_number or not day or not other_day:
        return False

    def norm(n) -> str:  # „1.198” = „1198”; Cellar scrie uneori „966/2023”; „517 bis” = „517”
        m = re.search(r"\d[\d.]*", str(n))
        return (m.group(0) if m else str(n)).replace(".", "")

    a, b = date.fromisoformat(str(day)), date.fromisoformat(str(other_day))
    return norm(number) == norm(other_number) and abs((a - b).days) <= 1


def notified(act: NationalAct, measures: list[Measure]) -> bool:
    """O măsură a României din Cellar pentru directivă este în același număr al Monitorului Oficial (same_journal)."""
    return any(same_journal(act.journal_number, act.journal_date, m.journal_number, m.journal_date) for m in measures)


if __name__ == "__main__":
    sys.exit(merge_main(sys.argv[2:]) if sys.argv[1:2] == ["merge"] else main(sys.argv[1:]))
