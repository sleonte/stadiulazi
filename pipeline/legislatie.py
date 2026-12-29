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
este primul act al Uniunii numit după verb, după o liniuță sau după un punct și virgulă al unei liste, ori este
coordonată cu actul dinainte, după data Jurnalului Oficial al acestuia („…, precum și Directiva (UE) 2024/884”). O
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

import bisect
import json
import os
import re
import signal
import sys
import time
import xml.etree.ElementTree as ET  # numai tipurile; textul se citește cu defusedxml
from datetime import date

import httpx
from defusedxml.ElementTree import fromstring as safe_fromstring

from .models import Measure, NationalAct, Source
from .ro import MONTHS_RO

ENDPOINT = "https://legislatie.just.ro/apiws/FreeWebService.svc/SOAP"
SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"
SERVICE_NS = "http://tempuri.org/"
DATA_NS = "http://schemas.datacontract.org/2004/07/FreeWebService"
PAGE_SIZE = 10  # serviciul nu întoarce mai mult de 10 pe pagină, oricât s-ar cere (verificat la 2026-11-30)
MAX_PAGES = 100  # 1.000 de acte pentru o singură formă a numărului: peste, rezultatul este raportat ca incomplet
RULE = "transpune-v1"  # o arhivă după altă regulă de extragere nu se refolosește
PASSES = 3  # de câte ori se caută cel mult o directivă când paginile portalului nu se potrivesc între ele (`fetch_one`)
PASS_PAUSE = 2  # secunde între două treceri
BUDGET_SECONDS = 20 * 60  # cât poate lua portalul dintr-o rulare; ce rămâne neîntrebat se întreabă la rularea următoare
REFRESH_DAYS = 7  # o directivă urmărită numai printr-o procedură deschisă (veche, multe rezultate) se reîntreabă săptămânal
WINDOW_BEFORE, WINDOW_AFTER = 1500, 3000  # fereastra de text păstrată în jurul fiecărei apariții a numărului
# Felul în care se taie ferestrele, scris în fiecare rezultat. 2 (2026-12-29): fereastra ajunge la începutul frazei
# care are „transpune” înaintea directivei (HG nr. 907/2025: 2.300 de caractere de la verb la a șaptea directivă). Un rezultat cu
# ferestre mai vechi poate să nu aibă acte: se arată în continuare, dar se reîntreabă (`due`) și cedează unuia nou.
WINDOWS = 2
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
LIST = re.compile(r"\btranspune?\b[^.;:]{0,80}:\s*\(1\)\s", re.IGNORECASE)  # „Prezentul ordin transpune: (1) …”
NEXT_ITEM = re.compile(r"\s+\(\d{1,2}\)\s")
BREAK = re.compile(r"\s\.\.\.\s|\+\s*(?:Articolul|Capitolul|Titlul|Anexa|Secțiunea|Partea|Art\.)(?:\s+[\w^.]+)?\s")  # paragraf nou
STARS = re.compile(r"(?:^|\s)\*(?:\s*\*){0,2}\s")  # nota de la sfârșitul actului: „* * * Prezenta lege transpune …”
ITEM = re.compile(r"\s[—–]\s|;\s|:\s")  # elementele unei liste: liniuțe, punct și virgulă, două puncte
# Directiva coordonată cu actul dinainte în același element: „Directiva 2012/19/UE …, publicată în Jurnalul Oficial …
# din 24 iulie 2012, precum și Directiva (UE) 2024/884” (Legea nr. 220/2026). Data Jurnalului Oficial încheie trimiterea
# la actul dinainte; după „precum și”, „și” sau virgulă urmează direct „Directiva” (nu genitivul „a Directivei”, care
# ține de „de modificare a …”) ori „prevederile”, „art. N …”.
JOINED = re.compile(r"\b(?:Jurnalul\s+Oficial|JOUE|JOCE|JO)\b(?:(?!Directiv|Decizi|Regulament|vigoare)[^;:]){0,120}?"
                    r"\bdin\s+(?:data\s+de\s+)?\d{1,2}(?:\s+[a-zăâîșț]+\s+|\.\d{1,2}\.)\d{4}"
                    r"(?:\s*,?\s+cu\s+(?:modificările|completările)(?:\s+și\s+completările)?\s+ulterioare)?"
                    r"(?P<link>\s*,?\s+(?:precum\s+)?și\s+|\s*,\s+)"
                    r"(?=(?:parțial\s+)?(?:Directiva\b|prevederile\b|dispozițiile\b|art\.|articol(?:ul|ele)\b))", re.IGNORECASE)
# „modificată prin (de, cu) Directiva A, publicată în …, și Directiva B”, „care abrogă Directiva A, …, și Directiva B”: B
# poate fi tot un act modificator sau abrogat, nu cel transpus. De aici încolo, elementul nu mai dă nimic (pierdere acceptată).
THROUGH = re.compile(r"\b(?:(?:prin|de|către|cu)(?:\s+(?:prevederile|dispozițiile))?|care\s+(?:\w+\s+){1,4})\s*"
                     r"\b(?:Directiv|Decizi|Regulament)|"
                     # „modificată (ultima dată) prin art. 1 din Directiva A, …, și art. 70 din Directiva B”
                     r"\b(?:modificat|completat|amendat|înlocuit|abrogat|rectificat|introdus)\w*\b[^;:]{0,80}?"
                     r"\b(?:prin|de|către|cu)\b|\bprin\s+(?:art\.|articol|anex|pct\.|punct)", re.IGNORECASE)
# „Directiva 92/43/CEE …, amendată de: Directiva 97/62/CE …; Directiva 2006/105/CE …” (OUG nr. 57/2007): ce urmează după
# „:” sunt actele modificatoare, până la următorul element numerotat al listei mari („... c) Directiva …”). Când și ele
# sunt numerotate la fel (litere, cifre, cifre romane sau liniuțe), listele nu se pot deosebi: restul frazei nu dă nimic (pierdere acceptată).
AMENDED_BY = re.compile(r"\b(?:modific[aă]|complet[aă]|amend[aă]|înlocui|abrog[aă]|rectific[aă])(?:t|r)\w*\b[^;:]{0,80}?"
                        r"\b(?:prin\b[^;:\d]{0,60}|(?:prin|de|către|cu)(?:\s+următo(?:arele|rii|area)\b[^;:]{0,60})?)\s*:\s*$", re.IGNORECASE)
DASHED = re.compile(r"(?:[;,:]|\.\.\.)\s*[—–]\s$")
NUMBERED = re.compile(r"\s*(?:\.\.\.\s*)?(?:(?P<dash>[-–—])|(?P<open>\(?)(?:(?P<roman>[ivx]+)|(?P<letter>[a-z])|(?P<digit>\d{1,2}))[.)])\s", re.IGNORECASE)
# După o coordonare, până la directivă pot sta numai trimiteri la părți ale ei („prevederile art. 2 pct. 30-39 și anexele
# I, II ale Directivei …”), nu alte cuvinte: „art. 5 din Legea nr. 1/2000 …”, „prevederile necesare aplicării Directivei …”,
# „art. 1 pct. 25 referitor la modificarea art. 91 din Directiva …”. Posesiv („*+”) și fără alternative suprapuse: nu revine.
BEFORE_JOINED = re.compile(r"(?:(?:parțial|integral|prevederile|dispozițiile|art|articol(?:ul|ele|ului|elor)|alin|alineat\w*|lit|litera|literele|"
                           r"pct|punct(?:ul|ele)|par|paragraf\w*|tez[aăe]\w*|anex\w*|partea|părțile|prim(?:ul|a)|doilea|doua|treilea|treia|"
                           r"patrulea|patra|cincea|și|din|al|ale|la|[ivxl]{2,}|[a-z]|\d+(?:\^\d+)?[a-z]?)(?!\w)|[\s.,()\-–])*+",
                           re.IGNORECASE)
# „…, prevederile Directivei B urmând să fie transpuse printr-un act distinct”, „Directiva B nu se aplică”: un verb propriu,
# la gerunziu (altul decât „privind” și „având în vedere”, din titluri) sau dintre acestea. Caută și în titlul directivei: pierdere acceptată.
NOT_OBJECT = re.compile(r"\b(?:(?!privind\b|având\s+în\s+vedere\b)\w+(?:ând|ind)|urmeaz[ăa]|nu|va|vor|a\s+fost|au\s+fost|este|sunt|transpus\w*|se\s+transpun\w*)\b", re.IGNORECASE)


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

class OutOfTime(Exception):
    """Bugetul rulării s-a epuizat în mijlocul unei directive: ea își păstrează rezultatul anterior."""


def _left(deadline: float | None, what: str) -> float:
    """Secundele rămase până la termen (60 fără termen); OutOfTime dacă a trecut."""
    if deadline is None:
        return 60
    left = deadline - time.monotonic()
    if left <= 0:
        raise OutOfTime(what)
    return min(60, left)


class _Alarm:
    """Termenul absolut al unei cereri: httpx aplică `timeout` fiecărei operații (conectare, așteptarea antetelor,
    fiecare citire), nu cererii întregi, așa că o cerere poate trece de buget cu aproape un timeout întreg. În firul
    principal, pe Unix, un SIGALRM la termen întrerupe și o citire blocată (OutOfTime); în alt fir, termenul se
    verifică numai după fiecare bucată a corpului."""

    def __init__(self, left: float | None, what: str):
        self.left, self.what, self.previous, self.armed = left, what, None, False

    def _fire(self, signum, frame):
        raise OutOfTime(self.what)

    def __enter__(self):
        if self.left is not None and hasattr(signal, "setitimer"):
            try:
                self.previous = signal.signal(signal.SIGALRM, self._fire)
            except ValueError:  # nu din firul principal
                return self
            self.armed = True
            try:  # ultimul pas: o alarmă care sună aici lasă totuși handler-ul vechi repus
                signal.setitimer(signal.ITIMER_REAL, max(self.left, 0.001))
            except BaseException:
                self.__exit__()
                raise
        return self

    def __exit__(self, *exc):
        if self.armed:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, self.previous if self.previous is not None else signal.SIG_DFL)
        return False


def _post(client: httpx.Client, envelope: bytes, action: str, deadline: float | None) -> tuple[int, bytes]:
    """Starea și corpul unui răspuns, cel târziu la termen (`_Alarm`; în plus, termenul se verifică după fiecare
    bucată a corpului)."""
    left = None if deadline is None else deadline - time.monotonic()
    if left is not None and left <= 0:
        raise OutOfTime(action)
    with _Alarm(left, action):
        with client.stream("POST", ENDPOINT, content=envelope, timeout=60 if left is None else min(60, left), headers={
                "Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"{SERVICE_NS}IFreeWebService/{action}"'}) as r:
            chunks = []
            for chunk in r.iter_bytes():
                chunks.append(chunk)
                _left(deadline, action)
            return r.status_code, b"".join(chunks)


def _soap(client: httpx.Client, action: str, body: str, deadline: float | None = None) -> ET.Element:
    """O cerere, cu cel mult două reîncercări. `deadline` (time.monotonic()) limitează cererile (inclusiv citirea
    răspunsului) și pauzele."""
    envelope = f'<s:Envelope xmlns:s="{SOAP_NS}"><s:Body>{body}</s:Body></s:Envelope>'.encode()
    for attempt in range(3):
        try:
            status, content = _post(client, envelope, action, deadline)
            if status < 500:
                break
        except httpx.TransportError:
            if attempt == 2:
                raise
            status = None
        if attempt < 2:
            pause = 5 * 2**attempt
            if _left(deadline, action) < pause:  # pauza ar trece de termen
                raise OutOfTime(action)
            time.sleep(pause)
    if not 200 <= status < 300:  # ca raise_for_status: și o redirecționare e o eroare aici
        raise httpx.HTTPStatusError(f"Portalul legislativ a răspuns {status} la {action}",
                                    request=httpx.Request("POST", ENDPOINT), response=httpx.Response(status))
    if b"<!DOCTYPE" in content or b"<!ENTITY" in content:  # un răspuns SOAP nu are niciuna
        raise ValueError("răspuns al Portalului legislativ cu DOCTYPE sau ENTITY; refuzat")
    return safe_fromstring(content)


def token(client: httpx.Client, deadline: float | None = None) -> str:
    root = _soap(client, "GetToken", f'<GetToken xmlns="{SERVICE_NS}"/>', deadline)
    tok = root.findtext(f".//{{{SERVICE_NS}}}GetTokenResult")
    if not tok:
        raise ValueError("Portalul legislativ nu a dat un token")
    return tok


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def search(client: httpx.Client, tok: str, text: str, page: int, deadline: float | None = None) -> list[dict]:
    """O pagină de rezultate (paginile încep de la 1; 0 întoarce aceeași pagină ca 1)."""
    nil = 'i:nil="true" xmlns:i="http://www.w3.org/2001/XMLSchema-instance"'
    body = (f'<Search xmlns="{SERVICE_NS}"><SearchModel xmlns:a="{DATA_NS}">'
            f"<a:NumarPagina>{page}</a:NumarPagina><a:RezultatePagina>{PAGE_SIZE}</a:RezultatePagina>"
            f"<a:SearchAn {nil}/><a:SearchNumar {nil}/><a:SearchText>{_escape(text)}</a:SearchText><a:SearchTitlu {nil}/>"
            f"</SearchModel><tokenKey>{_escape(tok)}</tokenKey></Search>")
    root = _soap(client, "Search", body, deadline)
    if root.find(f".//{{{SERVICE_NS}}}SearchResult") is None:
        raise ValueError(f"răspuns neașteptat al Portalului legislativ pentru {text!r}")
    return [{child.tag.split("}")[1]: (child.text or "") for child in leg}
            for leg in root.iter(f"{{{DATA_NS}}}Legi")]


def _id(item: dict) -> str | None:
    """Id-ul documentului din legătura lui; None pentru un rezultat fără legătură (sărit și numărat)."""
    m = re.search(r"/DetaliiDocument/(\d+)$", (item.get("LinkHtml") or "").strip())
    return m.group(1) if m else None


def _windows(text: str, celex: str) -> list[list]:
    """Ferestrele de text din jurul fiecărei trimiteri la directivă, unite unde se suprapun: [poziția în text, textul].
    `text` este curățat (`_clean`), ca granițele frazelor să fie aceleași pe care le vede apoi `declarations`.
    Când în fraza trimiterii (`_ends`), înaintea ei, este un „transpune”, fereastra începe cu WINDOW_BEFORE caractere
    înaintea frazei, oricât de lungă ar fi; altfel, înaintea trimiterii. După trimitere, WINDOW_AFTER caractere."""
    refs = [m for m in DIRECTIVE_REF.finditer(text) if _same(celex, m.group(1), m.group(2))]
    verbs = [v.start() for v in VERB.finditer(text)] if refs else []
    ends = _ends(text) if verbs else []  # o singură dată pe tot textul
    spans = []
    for m in refs:
        start = m.start()
        k = bisect.bisect_right(ends, start)
        sentence = ends[k - 1] if k else 0
        v = bisect.bisect_left(verbs, sentence)
        if v < len(verbs) and verbs[v] < start:
            start = sentence
        spans.append([max(0, start - WINDOW_BEFORE), min(len(text), m.end() + WINDOW_AFTER)])
    merged: list[list[int]] = []
    for s in sorted(spans):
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
    # Curățat întâi: textele vechi scriu „şi” cu sedilă („Directiva Parlamentului European şi a Consiliului
    # 2006/12/CE”), pe care DIRECTIVE_REF nu îl recunoaște.
    text = _clean(item.get("Text", ""))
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


def fetch_one(client: httpx.Client, tok: str, celex: str, deadline: float | None = None,
              shown: frozenset[str] = frozenset(), state: dict | None = None) -> dict:
    """Actele în care apare numărul directivei, fiecare o dată: păstrate numai cele în care, lângă număr, apare
    verbul „transpune” (`found`: câte erau în total). O căutare care trece de MAX_PAGES, a cărei pagină repetă
    pagina dinainte (paginarea ignorată) sau care dă rezultate fără legătura documentului (`skipped`, sărite)
    este „incompletă”.
    Portalul nu ține aceeași ordine între paginile unei căutări (văzut la 2026-12-29, la 92/13 și 2014/17): un act
    apare pe două pagini, iar altul pe niciuna. De aceea o căutare cu un act pe două pagini se reia, iar când lipsește
    un act din `shown` (cele arătate acum pe site) se reiau toate, de cel mult PASSES ori în total; rezultatele se
    adună. Un act din `shown` care tot lipsește este în `missing`: dacă și ultima trecere a avut pagini amestecate
    sau l-a dat fără text, căutarea este „incompletă”; altfel actul nu mai este pe portal. `mixed`: ultima trecere tot
    a avut pagini amestecate. `state` ține actele găsite și trecerile încheiate, pentru o reluare după o eroare
    (tokenul expirat, `fetch`): ce s-a găsit nu se pierde, iar numărul de treceri nu se ia de la capăt. O reluare care
    cade, e incompletă sau nu mai încape în buget lasă rezultatul trecerii dinainte, dacă nu îi lipsește niciun act arătat.
    `deadline` (time.monotonic()) se verifică înaintea fiecărei pagini și limitează cererile și pauzele lor."""
    state = {} if state is None else state
    docs: dict[str, dict] = state.setdefault("docs", {})
    skipped: dict[str, int] = {}  # căutare -> câte rezultate fără legătură, în ultima ei trecere
    incomplete: set[str] = set()
    blank: dict[str, set[str]] = {}  # căutare -> actele arătate pe care ultima ei trecere le-a dat fără text

    def search_all(q: str) -> bool:
        """O trecere prin toate paginile unei căutări; True dacă un act a apărut pe două pagini."""
        before: set[str] = set()
        last: list[str] = []
        mixed = False
        skipped[q] = 0
        incomplete.discard(q)
        blank[q] = set()
        for page in range(1, MAX_PAGES + 1):
            if deadline is not None and time.monotonic() > deadline:
                raise OutOfTime(celex)
            items = search(client, tok, q, page, deadline)
            slimmed = [slim(item, celex) for item in items]
            if any(d is None for d in slimmed):  # un act fără legătură ar părea „dispărut”: căutarea nu e completă
                skipped[q] += sum(d is None for d in slimmed)
                incomplete.add(q)
            ids = [d["id"] for d in slimmed if d]
            if page > 1 and ids and ids == last:
                incomplete.add(q)
                return mixed
            mixed = mixed or not before.isdisjoint(ids)
            before.update(ids)
            last = ids
            for d in slimmed:
                if d and d["id"] in shown and not d["lungime"]:  # fără text nu se poate spune că nu mai declară nimic
                    blank[q].add(d["id"])
                elif d and (d["id"] not in docs or (d["ferestre"] and not docs[d["id"]]["ferestre"])):
                    docs[d["id"]] = d
            if len(items) < PAGE_SIZE:
                return mixed
        incomplete.add(q)
        return mixed

    def result() -> dict:
        # Se păstrează numai actele cu o fereastră în care apare verbul; celelalte sunt doar numărate.
        kept = [d for d in docs.values() if d["ferestre"]]
        return {"docs": sorted(kept, key=lambda d: int(d["id"])), "found": len(docs),
                "incomplete": [q for q in queries(celex) if q in incomplete], "skipped": sum(skipped.values()),
                "windows": WINDOWS, "missing": sorted(missing, key=int), "mixed": bool(mixed)}

    todo = queries(celex)
    ready = None  # rezultatul unei treceri încheiate din care nu lipsește niciun act arătat
    for n in range(state.get("passes", 0), PASSES):
        try:
            if n:
                if _left(deadline, celex) < PASS_PAUSE:
                    raise OutOfTime(celex)
                time.sleep(PASS_PAUSE)
            mixed = [q for q in todo if search_all(q)]
        except Exception as e:  # noqa: BLE001 - o reluare neîncheiată nu aruncă ce s-a găsit deja
            if ready is None:
                raise
            print(f"{celex}: căutarea reluată pe Portalul legislativ nu s-a încheiat ({type(e).__name__}: {e}); "
                  "rămâne rezultatul celei dinainte")
            return ready
        state["passes"] = n + 1
        missing = shown - docs.keys()
        todo = queries(celex) if missing else mixed
        if not todo:
            break
        if not missing and (ready is None or not incomplete):  # și unul incomplet: `fetch` hotărăște dacă intră
            ready = result()
    if missing:
        incomplete.update(mixed, (q for q, ids in blank.items() if ids & missing))
    # Nici o reluare incompletă nu aruncă un rezultat complet.
    return ready if incomplete and ready is not None and not ready["incomplete"] else result()


def _stale(entry: dict) -> bool:
    """Un rezultat cu ferestrele tăiate după o regulă mai veche (WINDOWS): poate să nu aibă toate actele."""
    return entry.get("windows") != WINDOWS


def due(previous: dict | None, celexes: dict[str, str], day: date) -> list[str]:
    """Ce se întreabă azi: orice directivă nouă în listă, zilnic cele urmărite printr-un termen, săptămânal cele
    urmărite numai printr-o procedură deschisă (directive vechi, cu multe rezultate), dar și pe acestea oricând
    rezultatul lor are ferestre mai vechi (`_stale`). `celexes`: CELEX -> motivul
    urmăririi (run.select). Ordinea: întâi cele neîntrebate niciodată, apoi cele cu răspunsul cel mai vechi (la
    aceeași zi, întâi cele urmărite printr-un termen, mai rapide), ca un buget de timp epuizat să nu amâne mereu
    aceleași directive."""
    known = (previous or {}).get("results", {}) if (previous or {}).get("rule") == RULE else {}
    out = []
    for celex, reason in celexes.items():
        last = known.get(celex, {}).get("day")
        if last is None or reason != "open_case" or _stale(known[celex]) or (day - date.fromisoformat(last)).days >= REFRESH_DAYS:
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


def _newer(entry: dict, other: dict | None) -> bool:
    """Un rezultat păstrat de o execuție întreruptă se folosește numai dacă e mai nou decât cel al arhivei și nu
    înlocuiește un rezultat complet cu unul incomplet; din aceeași zi, numai unul complet peste unul incomplet. Unul cu
    ferestre vechi (`_stale`) cedează unuia cu ferestrele de acum, oricare ar fi zilele lor."""
    if other is None:
        return True
    if entry.get("incomplete") and not other.get("incomplete"):
        return False
    if _stale(entry) != _stale(other):
        return _stale(other)
    mine, theirs = date.fromisoformat(entry["day"]), date.fromisoformat(other["day"])
    return mine > theirs or (mine == theirs and not entry.get("incomplete") and bool(other.get("incomplete")))


def fetch(client: httpx.Client, celexes: dict[str, str], day: date, previous: dict | None,
          budget: float = BUDGET_SECONDS, accepted: list[str] | None = None, saved: dict | None = None,
          on_result=None, todo_out: list[str] | None = None, saved_asked: dict | None = None,
          on_asked=None) -> dict:
    """Arhiva zilei: rezultatele proaspete pentru `due`, ale arhivei anterioare pentru celelalte și pentru
    orice directivă care nu a putut fi preluată acum (cu ziua lor). Nu ridică niciodată o excepție (afară de o
    întrerupere, Ctrl-C). În `accepted`, dacă e dată, se adaugă directivele care au primit un rezultat nou sau au unul
    păstrat în `saved` (pentru `merge`). `saved`: rezultatele unei execuții întrerupte (scripts/legislatie_local.sh le păstrează); cele mai noi
    decât arhiva se folosesc, iar directivele întrebate deja azi nu se mai întreabă. `on_result(celex, rezultat)` se
    cheamă după fiecare rezultat nou, ca progresul să poată fi păstrat; un răspuns care nu se publică (incomplet,
    peste un rezultat complet) nu trece pe acolo, ci prin `on_asked(celex, zi)`, iar `saved_asked` (directivă -> zi)
    sunt cele păstrate astfel: progresul nu pierde niciodată un rezultat publicabil din cauza lui. Bugetul de timp pornește înaintea cererii
    de token și limitează și cererile, și pauzele dintre reîncercări."""
    deadline = time.monotonic() + budget
    known = _known(previous)
    kept = {c: r for c, r in _known({"rule": RULE, "results": saved or {}}).items()
            if c in celexes and _newer(r, known.get(c))}
    known = {**known, **kept}
    results = {c: known[c] for c in celexes if c in known}
    today = day.isoformat()
    # Ce s-a întrebat deja azi (rezultat păstrat valid, de azi) nu se mai întreabă, chiar dacă arhiva are deja același
    # rezultat sau unul pe care cel păstrat nu îl înlocuiește (`_newer`): înlocuirea și reinterogarea sunt decizii
    # separate.
    mine = _known({"rule": RULE, "results": saved or {}})
    tried = {c: d for c, d in (saved_asked or {}).items() if isinstance(c, str) and d == today}
    asked_today = {c for c, r in mine.items() if r.get("day") == today and not _stale(r)} | set(tried)
    due_now = due({"rule": RULE, "results": known}, celexes, day)
    todo = [c for c in due_now if c not in asked_today]
    if accepted is not None:
        # Toate rezultatele păstrate valide, pentru directive urmărite, nu doar cele mai noi decât arhiva citită acum:
        # dacă arhiva se schimbă până la push (o zi nouă, un push refuzat), `merge` le reevaluează pe toate față de ea.
        # Și directivele pe care arhiva citită acum nu le urmărește: ținta de la push le poate urmări.
        accepted.extend(sorted(set(mine) | set(tried)))
    if todo_out is not None:
        todo_out.extend(todo)
    # Aceeași regulă ca la un răspuns primit acum: un rezultat incomplet de azi, care nu înlocuiește unul complet,
    # face directiva „eșuată”.
    failed: list[str] = [c for c in due_now if c in tried or (
        c in asked_today and c not in kept and mine[c].get("incomplete") and c in known
        and not known[c].get("incomplete"))]
    if kept:
        print(f"Portalul legislativ: {len(kept)} rezultate păstrate de o execuție întreruptă; "
              f"{len(todo)} directive rămân de întrebat")
    base = {"rule": RULE, "celexes": dict(sorted(celexes.items()))}
    if not todo:  # totul e deja întrebat (de exemplu după un --dry-run): nicio cerere, nici măcar tokenul
        return {**base, "results": results, "failed": failed, "postponed": []}
    try:
        tok = token(client, deadline)
    except OutOfTime:
        print(f"Portalul legislativ: bugetul de {budget / 60:.0f} minute s-a epuizat înaintea primului răspuns; "
              f"{_kept(len(results))}")
        return {**base, "results": results, "failed": failed, "postponed": todo}
    except Exception as e:  # noqa: BLE001 - o sursă suplimentară: nu oprește niciodată rularea
        print(f"Portalul legislativ nu răspunde ({type(e).__name__}: {e}); {_kept(len(results))}")
        return {**base, "results": results, "failed": sorted(failed + todo), "postponed": []}
    for i, celex in enumerate(todo):
        shown = frozenset(a.doc_id for a in acts({"rule": RULE, "results": known}, celex)[0])
        state: dict = {}
        try:
            try:
                fresh = fetch_one(client, tok, celex, deadline, shown, state)
            except OutOfTime:
                raise
            except Exception:  # noqa: BLE001
                # Un token expirat primește tot 500 (verificat la 2026-11-30: după vreo 20 de minute, fiecare cerere a
                # eșuat): se cere unul nou și se încearcă o dată din nou, dacă bugetul nu s-a epuizat.
                if time.monotonic() > deadline:
                    raise OutOfTime(celex) from None
                tok = token(client, deadline)
                fresh = fetch_one(client, tok, celex, deadline, shown, state)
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
        missing, mixed = fresh.pop("missing", []), fresh.pop("mixed", False)
        if missing:
            print(f"{celex}: {len(missing)} acte arătate pe site nu mai apar pe Portalul legislativ după {PASSES} "
                  f"căutări ({', '.join(missing)}); " + ("nici ultima nu a fost întreagă, deci pot exista încă"
                                                          if fresh["incomplete"] else "se scot din rezultat"))
        elif mixed:
            print(f"{celex}: Portalul legislativ a amestecat paginile și la ultima căutare încheiată; un act nou "
                  "poate lipsi până când se întreabă iar directiva")
        if fresh["incomplete"] and celex in known and (missing or not known[celex].get("incomplete")):
            # Un rezultat incomplet nu înlocuiește unul complet (altfel actele lipsă ar apărea ca „dispărute”), nici
            # unul care are un act arătat pe site, negăsit acum.
            failed.append(celex)
            print(f"{celex}: căutarea pe Portalul legislativ este incompletă azi ({', '.join(fresh['incomplete'])}); "
                  f"se păstrează rezultatul din {known[celex]['day']}")
            if on_asked is not None:  # în progres, ca o reluare de azi să nu o mai întrebe (rămâne „eșuată”)
                on_asked(celex, today)
            # Numai cu progres (`saved_asked`), ca scriptul să verifice remote-ul înainte de a șterge progresul care
            # ține marcajul; fără progres, `accepted` are numai rezultatele primite efectiv.
            if saved_asked is not None and accepted is not None and celex not in accepted:
                accepted.append(celex)
            continue
        results[celex] = {"day": today, **fresh}
        if accepted is not None and celex not in accepted:
            accepted.append(celex)
        if on_result is not None:
            on_result(celex, results[celex])
    return {**base, "results": results, "failed": failed, "postponed": []}


class Progress:
    """Rezultatele noi ale unei execuții a scriptului local, scrise atomic (implicit după fiecare rezultat și la
    sfârșit, inclusiv la Ctrl-C) într-un fișier din afara directoarelor temporare ale scriptului. Execuția
    următoare le citește (`fetch`, `saved`), ca o întrerupere să nu piardă interogările făcute. Scriptul ține o
    blocare pe fișier, așa că o singură execuție îl folosește odată."""

    def __init__(self, path: str, every: float = 0):
        self.path, self.every, self.last = path, every, time.monotonic()
        self.results: dict[str, dict] = {}
        self.asked: dict[str, str] = {}  # răspunsuri care nu se publică: directivă -> ziua întrebării
        try:
            data = json.loads(open(path, encoding="utf-8").read())
            if isinstance(data, dict) and data.get("rule") == RULE and isinstance(data.get("results"), dict):
                self.results = dict(data["results"])
                asked = data.get("asked")
                # Un marcaj pus când ferestrele se tăiau altfel nu oprește reinterogarea (`_stale`).
                if isinstance(asked, dict) and data.get("windows") == WINDOWS:
                    self.asked = {c: d for c, d in asked.items() if isinstance(c, str) and isinstance(d, str)}
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            print(f"progresul păstrat ({path}) nu poate fi citit ({type(e).__name__}: {e}); se ignoră")

    def add(self, celex: str, entry: dict) -> None:
        self.results[celex] = entry
        if time.monotonic() - self.last >= self.every:
            self.write()

    def mark(self, celex: str, day: str) -> None:
        self.asked[celex] = day
        if time.monotonic() - self.last >= self.every:
            self.write()

    def write(self) -> None:
        """Un Ctrl-C primit în timpul scrierii se amână până după `os.replace`: fișierul rămâne întreg."""
        tmp = f"{self.path}.{os.getpid()}.tmp"
        caught: list[int] = []
        installed = False
        try:
            previous = signal.signal(signal.SIGINT, lambda signum, frame: caught.append(signum))
            installed = True
        except ValueError:  # nu din firul principal: semnalele nu se pot amâna, scrierea rămâne atomică
            previous = None
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"rule": RULE, "windows": WINDOWS, "results": self.results, "asked": self.asked}, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        finally:
            if installed:  # `previous` poate fi None (un handler instalat din afara Python): se repune oricum
                signal.signal(signal.SIGINT, previous if previous is not None else signal.SIG_DFL)
            if os.path.exists(tmp):
                os.remove(tmp)
        self.last = time.monotonic()
        if caught:
            raise KeyboardInterrupt


def main(argv: list[str]) -> int:
    """`python -m pipeline.legislatie <arhiva rulării zilnice> <ieșire> [<lista întrebate> [<progres>]]`, din România
    (scripts/legislatie_local.sh): întreabă portalul pentru directivele din `celexes` ale arhivei (scrise de `carry`)
    și scrie noua arhivă; în al treilea fișier, dacă e dat, lista JSON a directivelor care au primit un rezultat nou
    (pentru `merge`); în al patrulea, progresul păstrat între execuții (`Progress`). Codul de ieșire este 1 numai
    când arhiva de intrare nu poate fi folosită sau portalul nu a răspuns acum la nimic, deși avea ce întreba (un
    rezultat păstrat de o execuție întreruptă nu înseamnă că portalul răspunde)."""
    from .run import USER_AGENT  # aici, nu sus: run importă acest modul

    src, out = argv[:2]
    progress = Progress(argv[3]) if len(argv) > 3 else None
    archive = json.loads(open(src, encoding="utf-8").read())
    celexes = archive.get("celexes") if isinstance(archive, dict) else None
    if not isinstance(celexes, dict) or not celexes or not all(isinstance(v, str) for v in celexes.values()):
        print(f"{src}: arhiva nu are lista directivelor urmărite (`celexes`); nimic de întrebat")
        return 1
    with httpx.Client(headers={"User-Agent": USER_AGENT}) as client:
        accepted: list[str] = []
        now: list[str] = []
        todo: list[str] = []

        def received(celex: str, entry: dict) -> None:
            now.append(celex)
            if progress is not None:
                progress.add(celex, entry)

        def tried(celex: str, day: str) -> None:
            now.append(celex)
            if progress is not None:
                progress.mark(celex, day)

        try:
            fresh = fetch(client, celexes, date.today(), archive, accepted=accepted, todo_out=todo,
                          saved=progress.results if progress else None, on_result=received,
                          saved_asked=progress.asked if progress else None, on_asked=tried)
        finally:  # și la Ctrl-C: ce s-a primit rămâne pentru execuția următoare
            if progress is not None:
                progress.write()
    with open(out, "w", encoding="utf-8") as f:
        json.dump(fresh, f, ensure_ascii=False, indent=1)
    if len(argv) > 2:
        with open(argv[2], "w", encoding="utf-8") as f:
            json.dump(sorted(accepted), f)
    carried = len(set(accepted) - set(now))  # nu după ziua rezultatelor: o interogare poate trece de miezul nopții
    print(f"Portalul legislativ: {len(now)} directive întrebate acum, {carried} păstrate de o execuție "
          f"întreruptă, {len(fresh['failed'])} eșuate, "
          f"{len(fresh['postponed'])} amânate; {len(fresh['results'])} din {len(celexes)} au un rezultat")
    # Contează numai ce trebuia întrebat acum: o directivă întrebată deja azi (în progres) nu a fost întrebată acum.
    pending = [c for c in fresh["failed"] + fresh["postponed"] if c in todo]
    return 0 if now or not pending else 1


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


def merge(base: dict, fresh: dict, accepted: list[str], target: dict, saved: dict | None = None,
          target_day: date | None = None) -> dict | None:
    """Rezultatele proaspete ale scriptului local, puse într-o arhivă care s-a schimbat pe ramura `data` de la
    interogare (o zi nouă sau alt push): `base` este arhiva interogată, `fresh` ieșirea lui `main`, `accepted`
    directivele cu rezultat nou sau păstrat (`fetch`), `target` arhiva de acum. Se păstrează
    lista (`celexes`), regula și starea țintei (`failed`, `postponed`; o directivă eșuată sau amânată în `fresh`
    rămâne acolo chiar dacă primește un rezultat păstrat de o execuție întreruptă); se importă numai rezultatele din `accepted` și din
    progres (`saved`: valorile primite efectiv, cu prioritate față de `fresh`), pentru directive pe care ținta le
    urmărește. Un rezultat identic cu al țintei nu schimbă nimic; unul mai vechi decât `target_day` nu scoate
    directiva din `failed`/`postponed` ale țintei. Un rezultat complet al țintei nu este înlocuit de unul
    incomplet. Unul pe care l-a schimbat altcineva după interogare rămâne, afară de cazul în care cel local e dintr-o
    zi mai nouă; dacă ziua lui nu se poate citi, ordinea nu se poate stabili și rămâne tot el. None când regulile
    rezultatului și ale țintei diferă sau ținta nu e întreagă (`_whole`): nu se poate îmbina."""
    if not (isinstance(fresh, dict) and fresh.get("rule") == RULE and _whole(target)):
        return None
    celexes, results = target["celexes"], target["results"]
    before = base.get("results", {}) if isinstance(base, dict) and isinstance(base.get("results"), dict) else {}
    # Rezultatul local al unei directive: cel din progres (`saved`, valorile primite efectiv de la portal), altfel cel
    # din `fresh`. Se iau în calcul și directivele din progres pe care ținta le urmărește, chiar dacă arhiva
    # interogată nu le urmărea.
    progress = _known({"rule": RULE, "results": saved}) if isinstance(saved, dict) else {}
    merged, imported = dict(results), []
    local = _known(fresh)
    for celex in sorted({c for c in accepted if isinstance(c, str)} | set(progress)):
        if celex not in celexes:
            continue  # nu mai e urmărită
        # Întâi rezultatul din progres, apoi cel din `fresh` (de exemplu cel complet, păstrat de `fetch`). Cu progres,
        # cel din `fresh` contează numai dacă `fetch` l-a schimbat: altfel e rezultatul arhivei interogate, nu unul
        # primit sau păstrat local (cele primite sunt oricum în progres). Fără progres, `accepted` are numai
        # rezultatele primite acum, deci intră și unul identic cu baza.
        ours = local.get(celex)
        if saved is not None and ours == before.get(celex):
            ours = None
        for entry in (progress.get(celex), ours):
            if entry is not None and _wins(entry, celex, results, before):
                merged[celex] = entry
                imported.append(celex)
                break
    print(f"Portalul legislativ: {len(imported)} rezultate proaspete puse în arhiva nouă; "
          f"{len(merged)} din {len(celexes)} directive au un rezultat")
    pending = {c for k in ("failed", "postponed") if isinstance(fresh.get(k), list) for c in fresh[k] if isinstance(c, str)}
    # Un rezultat importat scoate directiva din `failed`/`postponed` ale țintei numai dacă nu e mai vechi decât ziua
    # țintei (`target_day`): starea ei de atunci e mai nouă decât un rezultat păstrat de dinainte.
    done = {c for c in imported if c not in pending
            and (target_day is None or (_day(merged[c]) is not None and _day(merged[c]) >= target_day))}
    return {**target, "results": merged,
            "failed": [c for c in target["failed"] if c not in done],
            "postponed": [c for c in target["postponed"] if c not in done]}


def _wins(entry: dict, celex: str, results: dict, before: dict) -> bool:
    """Dacă rezultatul local `entry` intră în țintă (`merge`)."""
    if celex not in results:
        return True
    other = results[celex]
    if entry == other:
        return False  # nimic de schimbat: nu se socotește importat și nu schimbă `failed`/`postponed`
    if _valid(other) and entry.get("incomplete") and not other.get("incomplete"):
        return False
    if _valid(other) and _stale(entry) != _stale(other):
        return _stale(other)
    theirs, ours = _day(other), _day(entry)
    if celex not in before or other != before[celex]:  # schimbată de altcineva după interogare
        return theirs is not None and ours is not None and theirs < ours
    if theirs is None or ours is None or not _valid(other):
        return True  # ținta are tot rezultatul interogat, dar ilizibil: cel local îl înlocuiește
    return _newer(entry, other)  # din aceeași zi, numai unul complet peste unul incomplet


def merge_main(argv: list[str]) -> int:
    """`python -m pipeline.legislatie merge <arhiva interogată> <rezultat> <lista întrebate> <arhiva de acum>
    <ieșire> [<progres>]` (scripts/legislatie_local.sh). Codul de ieșire este 1 când arhivele nu se pot citi sau
    îmbina; un progres dat care lipsește, e stricat sau nu e după regula de acum contează ca progres gol."""
    try:
        base, fresh, accepted, target = (json.loads(open(p, encoding="utf-8").read()) for p in argv[:4])
        saved = None
        if len(argv) > 5:
            # Progres dat, dar nefolosibil: gol, nu None, ca un marcaj din listă să nu republice rezultatul bazei.
            saved = {}
            try:
                data = json.loads(open(argv[5], encoding="utf-8").read())
                if isinstance(data, dict) and data.get("rule") == RULE and isinstance(data.get("results"), dict):
                    saved = data["results"]
            except FileNotFoundError:
                pass
            except (OSError, ValueError) as e:  # ca `Progress`: un progres stricat se ignoră
                print(f"progresul ({argv[5]}) nu poate fi citit ({type(e).__name__}: {e}); se ignoră")
        folder = os.path.basename(os.path.dirname(os.path.dirname(argv[3])))  # data/raw/<zi>/_registry/…
        target_day = date.fromisoformat(folder) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", folder) else None
        merged = (merge(base, fresh, accepted, target, saved, target_day) if isinstance(accepted, list) else None)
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
    rulări (changes.py), ca o căutare incompletă, o arhivă după altă regulă sau un rezultat cu ferestre vechi (`_stale`)
    să nu dea acte „noi” sau „dispărute”."""
    if not archive or archive.get("rule") != RULE:
        return []
    return sorted(c for c, r in archive.get("results", {}).items() if _valid(r) and not r.get("incomplete") and not _stale(r))


# --- Extragerea ---------------------------------------------------------------------------------------

def _clean(text: str) -> str:
    """Spațiile comasate; ş/ţ cu sedilă scrise ș/ț (ca titlurile din Cellar)."""
    return " ".join(text.replace("\ufeff", "").replace("ş", "ș").replace("ţ", "ț").replace("Ş", "Ș").replace("Ţ", "Ț").split())


def _ends(text: str) -> list[int]:
    """Pozițiile de după sfârșitul fiecărei fraze. Portalul desparte paragrafele cu „ ... ”, marchează articolele cu
    „+ Articolul N” și notele cu „*”/„* * *” (verificat la 2026-11-30): și acestea încheie o frază."""
    out = []

    def before(at: int) -> str:  # ajunge pentru cuvântul dinainte; tot textul dinainte ar costa pătratul lungimii
        return text[max(0, at - 100):at]

    breaks: list[int] = []
    for m in BREAK.finditer(text):
        if m.group(0).strip() == "..." and re.search(r"[:;,]\s*$", before(m.start())):
            continue  # „transpune: – Directiva …; ... – Directiva …”: elementele aceleiași liste
        breaks += [m.start(), m.end()]  # fraza dinainte se încheie înainte de marcaj, următoarea începe după el
    lists = [m.start() for m in LIST.finditer(text)]
    for m in END.finditer(text):
        if NEXT_ITEM.match(text, m.end()) and re.search(r";\s*\.\.$", before(m.start())):
            # „transpune: (1) Directiva …; ... (2) Directiva …” (Ordinul nr. 1.252/2014): elementele aceleiași liste, numai
            # când lista este deschisă chiar de „transpune:”, în aceeași frază.
            opened = bisect.bisect_left(lists, m.start())
            broken = bisect.bisect_left(breaks, m.start())
            last = max(out[-1] if out else 0, breaks[broken - 1] if broken else 0)
            if opened and lists[opened - 1] >= last:
                continue
        raw = re.search(r"([\wăâîșțĂÂÎȘȚ.]+)$", before(m.start()))
        word = re.search(r"([\wăâîșț.]+)$", before(m.start()).lower())
        prev = re.search(r"([\wăâîșț]+)\.?\s+[ivxlc]+$", before(m.start()).lower())
        if word and (word.group(1).rstrip(".") in ABBREVIATIONS or re.fullmatch(r"[a-z]", raw.group(1))):
            continue  # „art.”, „nr.”, „alin.”, o literă de enumerare („lit. a.”; nu „Partea I.”)
        if word and re.fullmatch(r"[ivxlc]+", word.group(1)) and prev and prev.group(1) in ROMAN_AFTER:
            continue  # „art. I.”, dar nu „Partea I.” la sfârșitul unei fraze
        out.append(m.end())
    out += breaks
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
    verb în elementul ei sau primul după o coordonare cu el (JOINED; „transpune Decizia Consiliului 2003/33/CE … la Directiva 1999/31/CE” nu o transpune pe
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
        amending, nested = False, None  # în lista actelor modificatoare; felul în care este numerotată ea
        letter = ""  # ultima literă a acelei liste
        for k, cut in enumerate(cuts):
            mark = NUMBERED.match(tail, cut)
            numbered = (mark.lastgroup, mark["open"]) if mark else None
            if not mark and DASHED.search(tail, max(0, cut - 12), cut):
                numbered = ("dash", None)  # „…; ... – Directiva …”: liniuța a fost deja consumată de ITEM
            if amending and mark and mark["roman"]:
                roman = mark["roman"].lower()
                if len(roman) == 1 and letter and ord(roman) == ord(letter) + 1:
                    numbered = ("letter", mark["open"])  # „h) …; i) …”
                elif roman == "i" and nested == ("roman", mark["open"]):
                    numbered = ("letter", mark["open"])  # al doilea „i)”: al listei mari, după „h)”
            if AMENDED_BY.search(tail, max(0, cut - 200), cut):
                amending, nested = True, numbered
            elif amending and numbered and numbered != nested:
                amending = False
            letter = (mark["letter"] or mark["roman"] or "").lower() if mark and numbered[0] == "letter" else letter
            if amending:
                continue
            piece = tail[cut:cuts[k + 1] if k + 1 < len(cuts) else len(tail)]
            named = _named(piece, celex)
            if not named:
                continue  # directiva nu este actul transpus din acest element (cea doar pomenită după alt act nu contează)
            piece, ref, joined = named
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
                if joined and not item.endswith("[…]") and not tail.endswith(piece):
                    item += " […]"  # fraza continuă cu alt act coordonat
                elif piece.rstrip().endswith(":") and not item.endswith("[…]"):
                    item += " […]"  # „Directiva 92/43/CEE …, amendată de:”: lista care urmează nu se citează (OUG nr. 57/2007)
                gap = " " if (k == 0 and not joined) or item.startswith("[…]") else " […] "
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
            if truncated or (stop == len(text) and cut_after and not sentence.endswith("[…]")):
                sentence = f"{sentence} […]"
            out.append((sentence, inserted))
            break
    return out


def _named(piece: str, celex: str) -> tuple[str, re.Match, bool] | None:
    """Directiva, dacă elementul spune că ea este cea transpusă: primul act al Uniunii numit în element sau primul de
    după o coordonare (JOINED). Întoarce partea de element, trimiterea din ea și dacă partea vine după o coordonare."""
    joins = list(JOINED.finditer(piece))
    seen = 0  # până aici THROUGH nu apare; o potrivire nouă începe cel mult cu 400 de caractere mai devreme
    for i, cut in enumerate([0, *(m.end() for m in joins)]):
        if cut and THROUGH.search(piece, max(0, seen - 400), cut):
            return None
        seen = cut
        part = piece[cut:joins[i].start("link") if cut and i < len(joins) else len(piece)]
        ref = EU_ACT.search(part)
        if ref and ref.group(1).lower().startswith("directiv") and _same(celex, ref.group(2), ref.group(3)):
            if cut and (not BEFORE_JOINED.fullmatch(part, 0, ref.start()) or NOT_OBJECT.search(part, ref.end())):
                continue
            return part, ref, cut > 0
    return None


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


def _number(n) -> str:
    """„1.198” = „1198”; Cellar scrie uneori „966/2023”; „517 bis” = „517”."""
    m = re.search(r"\d[\d.]*", str(n))
    return (m.group(0) if m else str(n)).replace(".", "")


def same_journal(number, day, other_number, other_day) -> bool:
    """Același număr al Monitorului Oficial și aceeași dată, cu două toleranțe văzute la 2026-11-30: portalul nu
    scrie „bis” („nr. 517” pentru ordinul pe care Cellar îl dă în „517 bis”), iar Cellar dă uneori data cu o zi
    mai devreme (346 din 4.04.2021 pentru MO nr. 346 din 5.04.2021). Datele pot fi date sau șiruri ISO."""
    if not number or not other_number or not day or not other_day:
        return False
    a, b = date.fromisoformat(str(day)), date.fromisoformat(str(other_day))
    return _number(number) == _number(other_number) and abs((a - b).days) <= 1


def _same_undated(act: NationalAct, m: Measure) -> bool:
    """O măsură pentru care Cellar nu dă data Monitorului Oficial (HG nr. 907/2025 la 2023/959: „991”, fără dată).
    Numerele MO se repetă în fiecare an, deci se cer și numărul actului, și anul: cel scris în titlul măsurii după
    număr („nr. 60/2022”, „nr. 907 din 23 octombrie 2025”) trebuie să fie al actului; când titlul nu îl are, notificarea trebuie să vină în cel mult
    un an de la publicare (după el, aceleași numere pot fi ale altui an). O măsură fără data notificării sau notificată înainte de publicare nu contează."""
    if m.journal_date or not m.journal_number or not m.local_id or not m.notified or m.notified < act.journal_date:
        return False
    number = _number(act.number)
    if _number(act.journal_number) != _number(m.journal_number) or number != _number(m.local_id):
        return False
    issue = re.search(r"/\s*(\d{4})\b", m.journal_number)  # „991/2024”
    if issue and int(issue.group(1)) != act.journal_date.year:
        return False
    title = re.sub(r"(?<=\d)\.(?=\d{3}\b)", "", m.title)  # „nr. 1.198/2016”
    # Numai după prima apariție a numărului: „nr. 907 pentru modificarea Hotărârii nr. 907/2016” nu își spune anul.
    first = re.search(rf"(?<!\d){re.escape(number)}(?!\d)", title)
    year = first and re.match(r"\s*(?:/|/\s*\d{1,2}[./]\d{1,2}[./]|din\s+(?:data\s+de\s+)?\d{1,2}[\s./]+\w+[\s./]+)\s*(\d{4})\b",
                              title[first.end():], re.IGNORECASE)
    if year:  # al actului, nu al Monitorului Oficial: un act din decembrie poate fi publicat în ianuarie
        own = re.search(r"\bdin\s+\d{1,2}\s+\w+\s+(\d{4})\b", act.title)
        return int(year.group(1)) == (int(own.group(1)) if own else act.journal_date.year)
    day = act.journal_date
    return m.notified <= date(day.year + 1, day.month, min(day.day, 28) if day.month == 2 else day.day)


def notified(act: NationalAct, measures: list[Measure]) -> bool:
    """O măsură a României din Cellar pentru directivă este în același număr al Monitorului Oficial (same_journal; fără
    data lui, _same_undated)."""
    return any(same_journal(act.journal_number, act.journal_date, m.journal_number, m.journal_date)
               or _same_undated(act, m) for m in measures)


if __name__ == "__main__":
    sys.exit(merge_main(sys.argv[2:]) if sys.argv[1:2] == ["merge"] else main(sys.argv[1:]))
