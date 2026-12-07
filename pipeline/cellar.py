"""Datele EUR-Lex prin endpoint-ul SPARQL Cellar: metadatele directivelor și măsurile naționale notificate.

HTML-ul EUR-Lex stă în spatele unei verificări anti-bot, așa că nu îl extragem niciodată automat; Cellar sunt
datele deschise din spatele lui.
"""

import re
import time
from datetime import date
from urllib.parse import urlencode

import httpx

from .countries import BY_ISO3
from .models import Measure

ENDPOINT = "https://publications.europa.eu/webapi/rdf/sparql"
# Măsurile notificate de Regatul Unit înainte de ieșire (directive mai vechi, modificate ulterior).
FORMER_MEMBERS = {"GBR"}
PREFIX = "PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>\n"
XSD_STRING = "<http://www.w3.org/2001/XMLSchema#string>"

# Proprietățile directivelor pe care le citim, după numele local.
DIRECTIVE_PROPS = [
    "resource_legal_eli",
    "resource_legal_date_signature",
    "resource_legal_date_entry-into-force",
    "resource_legal_date_end-of-validity",
    "resource_legal_in-force",
    "official-journal-act_date_publication",
    "directive_date_transposition",
]


def _work(celex: str) -> str:
    return f'?w cdm:resource_legal_id_celex "{celex}"^^{XSD_STRING} .'


def directive_query(celex: str) -> str:
    values = " ".join(f"cdm:{p}" for p in DIRECTIVE_PROPS)
    return PREFIX + f"""SELECT ?p ?o WHERE {{
  {_work(celex)}
  VALUES ?p {{ {values} }}
  ?w ?p ?o .
}}"""


def title_query(celex: str) -> str:
    return PREFIX + f"""SELECT ?title WHERE {{
  {_work(celex)}
  ?e cdm:expression_belongs_to_work ?w ;
     cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/RON> ;
     cdm:expression_title ?title .
}}"""


def measures_query(celex: str) -> str:
    # O măsură poate pune în aplicare mai multe directive și are atunci câte un CELEX din sectorul 7
    # pentru fiecare directivă; se păstrează cel al acestei directive.
    return PREFIX + f"""SELECT ?m ?country ?celex7 ?title ?type ?local ?notified ?journal ?journal_no ?journal_date ?journal_pages WHERE {{
  {_work(celex)}
  ?m cdm:measure_national_implementing_implements_resource_legal ?w ;
     cdm:measure_national_implementing_implemented_by_country ?country ;
     cdm:resource_legal_id_celex ?celex7 .
  FILTER(STRSTARTS(STR(?celex7), "7{celex[1:]}"))
  OPTIONAL {{ ?m cdm:work_title ?title }}
  OPTIONAL {{ ?m cdm:measure_national_implementing_type_act ?type }}
  OPTIONAL {{ ?m cdm:resource_legal_id_local ?local }}
  OPTIONAL {{ ?m cdm:measure_national_implementing_date_notification ?notified }}
  OPTIONAL {{ ?m cdm:measure_national_implementing_name_official_journal ?journal }}
  OPTIONAL {{ ?m cdm:measure_national_implementing_number_official_journal ?journal_no }}
  OPTIONAL {{ ?m cdm:measure_national_implementing_date_official_journal ?journal_date }}
  OPTIONAL {{ ?m cdm:measure_national_implementing_page_official_journal ?journal_pages }}
}}"""


# Load balancer-ul endpoint-ului răspunde cu un 403 simplu la un corp POST de circa 8 KB sau mai mult
# (constatat la 2026-11-12: corpul este interogarea codificată ca formular; 8.187 octeți au trecut,
# 8.196 au eșuat). Se păstrează o marjă.
MAX_BODY = 8000


def body_size(query: str) -> int:
    return len(urlencode({"query": query}))


def chunks(make_query, celexes: list[str], size: int = 150) -> list[list[str]]:
    """Împarte `celexes`, în ordine, astfel încât fiecare interogare să aibă cel mult `size` dintre ele și
    corpul ei POST să încapă în MAX_BODY (la interogările în bloc, limita corpului se atinge prima: circa
    85-95 CELEX)."""
    if size < 1:
        raise ValueError(f"mărimea bucății trebuie să fie cel puțin 1, nu {size}")
    out: list[list[str]] = []
    for celex in celexes:
        if out and len(out[-1]) < size and body_size(make_query(out[-1] + [celex])) <= MAX_BODY:
            out[-1].append(celex)
        elif body_size(make_query([celex])) > MAX_BODY:
            raise ValueError(f"interogarea Cellar numai pentru {celex} depășește limita endpoint-ului (octeți: {MAX_BODY})")
        else:
            out.append([celex])
    return out


def run_chunked(client: httpx.Client, make_query, celexes: list[str], size: int = 150) -> dict:
    """Rulează o interogare în bloc pe `celexes`, pe bucăți (vezi `chunks`), și reunește rândurile."""
    rows, head = [], {}
    for chunk in chunks(make_query, celexes, size):
        r = run_query(client, make_query(chunk))
        rows += r["results"]["bindings"]
        head = r.get("head", head)
    return {"head": head, "results": {"bindings": rows}}


# Cellar e uneori lent câteva minute: la 2026-11-13, o interogare a măsurilor care durează cam 35 s
# a depășit timpul de 180 s și a oprit rularea zilnică. Fiecare cerere către Cellar din rularea zilnică
# (interogări, texte de directive, decizii ale Curții) trece prin `request`: implicit, se reîncearcă la
# timeout, la conexiuni întrerupte și la 429, 500, 502, 503 și 504; orice alt răspuns se întoarce imediat.
RETRIES = 4
RETRY_STATUS = {429, 500, 502, 503, 504}
# O interogare SPARQL se reîncearcă și la 403 și 406. `run_query` refuză un corp prea mare înainte de
# trimitere, deci un 403 acolo nu este limita corpului: endpoint-ul a dat un 403 simplu micii interogări
# a listei de directive la 2026-11-17 și un 406 unei interogări pentru Curte (Accept: sparql-results+json,
# ca întotdeauna) la 2026-11-19; amândouă interogările au mers data următoare când au fost trimise. Nu și
# pentru texte: acolo un 406 poate însemna „nu există acest format” (court.fetch_missing cere atunci HTML).
QUERY_RETRY_STATUS = RETRY_STATUS | {403, 406}


def request(client: httpx.Client, method: str, url: str, retry_status: set[int] = RETRY_STATUS,
            **kwargs) -> httpx.Response:
    """Trimite o cerere, reîncercată ca mai sus. După ultima încercare, o eroare de transport se ridică,
    iar un cod HTTP care s-ar reîncerca se întoarce ca oricare altul: apelantul decide ce înseamnă."""
    for attempt in range(RETRIES):
        try:
            r = {"GET": client.get, "POST": client.post}[method](url, **kwargs)
        except httpx.TransportError:
            if attempt == RETRIES - 1:
                raise
        else:
            if r.status_code not in retry_status or attempt == RETRIES - 1:
                return r
        time.sleep(15 * 2**attempt)
    raise AssertionError("punct de execuție inaccesibil")


def run_query(client: httpx.Client, query: str) -> dict:
    # POST: interogările în bloc enumeră fiecare CELEX urmărit și sunt prea lungi pentru o adresă.
    if body_size(query) > MAX_BODY:
        raise ValueError(f"corpul interogării Cellar depășește limita endpoint-ului (octeți: {body_size(query)}; limita: {MAX_BODY})")
    r = request(
        client, "POST", ENDPOINT, QUERY_RETRY_STATUS,
        data={"query": query},
        headers={"Accept": "application/sparql-results+json"},
        timeout=180,
    )
    r.raise_for_status()
    return r.json()


# --- Lista directivelor: fiecare directivă cu o dată de transpunere în perioada urmărită -----

# O directivă este urmărită când oricare dintre datele ei de transpunere cade în perioada urmărită: din
# 2024 până la sfârșitul celui de-al cincilea an de după data rulării, ca directivele adoptate de curând să
# tot intre. Termenul ei principal este, implicit, cea mai veche dată din perioadă (content/directives.yaml
# îl poate corecta).
# Verificat la 2026-10-05: 143 de directive, 33/34/37/21/15/3 cu termenul în 2024-2029.
WINDOW_START = date(2024, 1, 1)
WINDOW_YEARS_AHEAD = 5


def window(day: date) -> tuple[date, date]:
    """Perioada urmărită pentru o rulare din `day` (data preluării, ca rulările arhivate să se reconstruiască
    la fel)."""
    return WINDOW_START, date(day.year + WINDOW_YEARS_AHEAD, 12, 31)

DIRECTIVE_CELEX = "^3[0-9]{4}L[0-9]{4}$"  # directivele propriu-zise; fără rectificări și texte consolidate


def registry_query() -> str:
    # Agregarea în SPARQL (MIN/HAVING) a întors date care nu se potrivesc cu rândurile brute, așa că
    # preluăm fiecare pereche (celex, dată) și alegem în Python.
    return PREFIX + f"""SELECT DISTINCT ?celex ?d WHERE {{
  ?w cdm:directive_date_transposition ?d ;
     cdm:resource_legal_id_celex ?celex .
  FILTER(REGEX(STR(?celex), "{DIRECTIVE_CELEX}"))
}}"""


# Tipurile de resursă ale directivelor. Verificat la 2026-12-03: fiecare operă cu un CELEX de directivă are
# unul dintre ele (DIR 4.199, DIR_DEL 129, DIR_IMPL 84).
DIRECTIVE_TYPES = ("DIR", "DIR_IMPL", "DIR_DEL")


def directives_query() -> str:
    """Toate directivele propriu-zise din Cellar, cu sau fără dată de transpunere: la verificarea
    săptămânală, registrul este întrebat și despre cele 694 fără dată (2026-11-21: codificări precum
    2009/147 și 2003/88, reformări precum 2008/106 și directive mai vechi precum 2002/49, al căror termen
    Cellar îl înregistrează numai ca "deadline").

    Restrânsă întâi la tipurile de resursă ale directivelor: filtrul CELEX aplicat peste toate operele din
    Cellar a durat 135-181 s la 2026-12-03 (limita cererii este de 180 s; rularea zilnică a căzut atunci
    după patru încercări), iar cu tipul de resursă 4-5 s, cu același rezultat (4.412 CELEX). Nu după sector
    și tipul actului (resource_legal_id_sector "3", resource_legal_type "L"): Cellar le scrie uneori ca
    literali fără tip de date, nu ca xsd:string, iar o potrivire exactă le ratează (la regulamente,
    32011R0582, 32017R0654 și 32019R0816). Riscul rămas, o directivă fără unul dintre aceste tipuri, îl verifică
    run.check_directive_list numai în parte: oprește rularea dacă lipsește o directivă cu date de transpunere sau
    dacă lista scade cu peste 10%; o directivă fără dată care lipsește este numai tipărită în jurnal, și numai dacă
    ultima verificare săptămânală arhivată a întrebat despre ea (una nouă, neîntrebată încă, poate lipsi fără semn)."""
    types = " ".join(f"<{RESOURCE_TYPE}{t}>" for t in DIRECTIVE_TYPES)
    return PREFIX + f"""SELECT DISTINCT ?celex WHERE {{
  VALUES ?t {{ {types} }}
  ?w cdm:work_has_resource-type ?t ;
     cdm:resource_legal_id_celex ?celex .
  FILTER(REGEX(STR(?celex), "{DIRECTIVE_CELEX}"))
}}"""


def all_dates(raw: dict) -> dict[str, list[date]]:
    """{celex: toate datele de transpunere reale} din răspunsul interogării listei de directive."""
    dates: dict[str, set[date]] = {}
    for row in _rows(raw):
        if d := _real_date(row["d"]):
            dates.setdefault(row["celex"], set()).add(d)
    return {c: sorted(v) for c, v in sorted(dates.items())}


# Directivele cu termenul înainte de perioada urmărită rămân urmărite cât timp Comisia are o procedură
# deschisă de orice tip în privința lor, în orice stat (deciziile proprietarului din 2026-10-05, pentru
# necomunicare, și din 2026-10-07, pentru orice tip): la verificarea săptămânală
# (themis.scan_open_cases), registrul este întrebat despre fiecare dintre celelalte directive.


def in_window(raw: dict, day: date) -> list[str]:
    """Directivele cu oricare dată de transpunere în window(day): cele ale căror note de dată decid dacă
    sunt urmărite după termen."""
    lo, hi = window(day)
    return [c for c, ds in all_dates(raw).items() if any(lo <= d <= hi for d in ds)]


def parse_registry(raw: dict, day: date) -> dict[str, list[date]]:
    """Întoarce {celex: toate datele de transpunere} pentru fiecare directivă cu o dată în window(day)."""
    dates: dict[str, set[date]] = {}
    for row in _rows(raw):
        if d := _real_date(row["d"]):
            dates.setdefault(row["celex"], set()).add(d)
    lo, hi = window(day)
    return {c: sorted(v) for c, v in sorted(dates.items()) if any(lo <= d <= hi for d in v)}


def tracked(registry: dict[str, list[date]], notes_by_celex: dict[str, dict[date, dict]], day: date) -> list[str]:
    """Directivele cu un termen de adoptare a legilor naționale în perioada urmărită. O dată pe care
    EUR-Lex o marchează numai ca dată de aplicare ("aplică … de la") nu aduce o directivă în listă:
    9 directive erau urmărite printr-o asemenea dată la 2026-10-05 (de ex. 2019/879, cu termenul
    28.12.2020, printr-o dispoziție care se aplică de la 1.1.2024)."""
    lo, hi = window(day)
    return [
        celex for celex, dates in registry.items()
        if any(lo <= d <= hi and notes_by_celex.get(celex, {}).get(d, {}).get("kinds") != ["application"] for d in dates)
    ]


def default_deadline(dates: list[date], day: date, notes: dict[date, dict] | None = None) -> date:
    """Cea mai veche dată din perioada urmărită care nu este numai dată de aplicare ("aplică … de la"):
    Comisia urmărește respectarea termenului de adoptare a legilor. Pentru o directivă urmărită printr-o
    procedură deschisă (fără termen de adoptare a legilor în perioadă), cel mai vechi termen de adoptare
    al ei: termenul inițial. Altfel, varianta de rezervă: cea mai veche dată din perioadă."""
    lo, hi = window(day)
    notes = notes or {}
    adopt = lambda d: notes.get(d, {}).get("kinds") != ["application"]  # noqa: E731
    inside = [d for d in dates if lo <= d <= hi]
    if any(adopt(d) for d in inside):
        return min(d for d in inside if adopt(d))
    # Numai date de aplicare în perioadă (de ex. 2019/882, care se aplică din 2025) sau niciuna (2011/7,
    # urmărită printr-o procedură deschisă): cel mai vechi termen de adoptare a legilor.
    earlier = [d for d in dates if d < lo and adopt(d)]
    return min(earlier) if earlier else min(inside or dates)


def _values(celexes: list[str]) -> str:
    return "VALUES ?celex { " + " ".join(f'"{c}"^^{XSD_STRING}' for c in celexes) + " }"


def bulk_directive_query(celexes: list[str]) -> str:
    props = " ".join(f"cdm:{p}" for p in [*DIRECTIVE_PROPS, "resource_legal_is_about_concept_directory-code"])
    return PREFIX + f"""SELECT ?celex ?p ?o WHERE {{
  {_values(celexes)}
  ?w cdm:resource_legal_id_celex ?celex .
  VALUES ?p {{ {props} }}
  ?w ?p ?o .
}}"""


def bulk_title_query(celexes: list[str], lang: str = "RON") -> str:
    return PREFIX + f"""SELECT ?celex ?title WHERE {{
  {_values(celexes)}
  ?w cdm:resource_legal_id_celex ?celex .
  ?e cdm:expression_belongs_to_work ?w ;
     cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/{lang}> ;
     cdm:expression_title ?title .
}}"""


# EUR-Lex adnotează fiecare dată de transpunere: dacă este data până la care se ADOPTĂ legile naționale
# sau data de la care se APLICĂ (ori amândouă), dacă este "AU TARD" (cel târziu) și articolul care o
# stabilește ("{ADOPTION|…} {V|…} {ART|…} 5.1" = adoptare, vezi art. 5 alin. (1)). Verificat la
# 2026-10-05: 264 de date ale directivelor urmărite au o notă; 15 sunt atât termene de adoptare a legilor
# naționale, cât și date de aplicare.
def bulk_date_notes_query(celexes: list[str], prop: str = "directive_date_transposition") -> str:
    return PREFIX + f"""PREFIX owl: <http://www.w3.org/2002/07/owl#>
PREFIX annot: <http://publications.europa.eu/ontology/annotation#>
SELECT ?celex ?d ?note WHERE {{
  {_values(celexes)}
  ?w cdm:resource_legal_id_celex ?celex .
  ?a owl:annotatedSource ?w ;
     owl:annotatedProperty cdm:{prop} ;
     owl:annotatedTarget ?d ;
     annot:comment_on_date ?note .
}}"""


# O notă este un șir de coduri ({ART|…}, {ET|…}, {PT|…}) și trimiteri. Verificat la 2026-11-15 pe fiecare
# notă a directivelor și regulamentelor urmărite: ART (și ARTX, ARTUNIQUE) deschide trimiteri la articole,
# ET („și”) adaugă încă una de același fel, PT („punct”) o restrânge pe cea dinainte ("16.1 {PT} (a)" =
# art. 16 alin. (1) lit. (a)), CONSID deschide considerente ("{CONSID} {PT} 13" = considerentul 13). Un
# CELEX este actul de modificare care a stabilit data ("520a {ET} 32025R1496"), niciodată un articol.
# AU+TARD = cel târziu, AU+TOT = cel mai devreme. V („vezi”), B-19.12, CAMP și MA/PART nu sunt explicate
# în Cellar: ignorate.
NOTE_CODES = {"ADOPTION", "APPLICATION", "AU+TARD", "AU+TOT", "ART", "ARTX", "ARTUNIQUE", "CONSID", "PT", "ET",
              "V", "B-19.12", "CAMP", "MA/PART"}
NOTE_TOKEN = re.compile(r"\{([^|}]+)\|[^}]*\}|(\S+)")
NOTE_CELEX = re.compile(r"3\d{4}[A-Z]\d{4}(?:R\(\d+\))?")
# "5.1", "520a", "34.1a", "16.1(a)", "11.a" (păstrat cum îl scrie EUR-Lex: texts.article_ro), "18.4.i",
# "2.1(a)-(d)" (literele (a)-(d))
NOTE_REF = re.compile(r"\d+[a-z]*(?:\.\d+[a-z]*)?(?:\.[a-z]+)?(?:\([a-z0-9]+\)(?:-\([a-z0-9]+\))?)*")
NOTE_POINT = re.compile(r"\(?([a-z0-9]+)\)?")


def placeholder_articles(raw: dict) -> list[str]:
    """Articolele citate de notele de dată a căror dată este fictivă (1001-01-01): înregistrarea de
    transpunere din Cellar fără o dată calendaristică (2019/997: "{ART} 19.1"). Citite după aceleași
    reguli ca în parse_date_notes."""
    rows = [{**b, "d": {"value": PLACEHOLDER_BEFORE.isoformat()}} for b in raw["results"]["bindings"]
            if _real_date(b["d"]["value"]) is None]
    note = parse_date_notes({"results": {"bindings": rows}}).get(PLACEHOLDER_BEFORE, {})
    return note.get("articles", [])


def parse_date_notes(raw: dict) -> dict[date, dict]:
    """{date: {"kinds": ["adoption", "application"], "at_latest": bool, "at_earliest": bool,
    "articles": ["5.1", "16.1(a)", "34.1a"], "recitals": ["13"], "amended_by": ["32025R1496"],
    "latest_refs": [], "earliest_refs": [], "unparsed": [cuvinte nerecunoscute, pentru raportul rulării]}}.

    O dată poate avea mai multe rânduri. „Cel târziu” / „cel mai devreme” sunt valabile pentru toată data
    numai când fiecare rând cu o trimitere are mențiunea; altfel se păstrează cu trimiterile rândurilor care
    o au (`latest_refs`, `earliest_refs`; 32016R1011 la 2022-01-01: 48n.3 cel târziu, 48n.1 fără mențiune)."""
    out: dict[date, dict] = {}
    flags: dict[date, list[tuple[bool, bool, list[str]]]] = {}
    for row in _rows(raw):
        d = _real_date(row["d"])
        if d is None:
            continue
        note = out.setdefault(d, {"kinds": [], "at_latest": False, "at_earliest": False,
                                  "articles": [], "recitals": [], "amended_by": [], "latest_refs": [],
                                  "earliest_refs": [], "unparsed": []})
        target, point, last = "articles", False, None
        row_latest = row_earliest = False
        row_refs: dict[str, list[str]] = {"articles": [], "recitals": []}
        for code, word in NOTE_TOKEN.findall(row["note"]):
            word = word.rstrip(",;")  # "{ART} 58, 59"
            if code:
                if code in ("ADOPTION", "APPLICATION"):
                    kind = code.lower()
                    if kind not in note["kinds"]:
                        note["kinds"].append(kind)
                row_latest |= code == "AU+TARD"
                row_earliest |= code == "AU+TOT"
                if code in ("ART", "ARTX", "ARTUNIQUE"):
                    target, point = "articles", False
                elif code == "CONSID":
                    target, point = "recitals", False
                elif code == "PT":
                    point = True
                elif code == "ET":
                    point = False
                elif NOTE_CELEX.fullmatch(code):
                    if code not in note["amended_by"]:
                        note["amended_by"].append(code)  # "{V} {32013L0058|…}" (32009L0138)
                elif code not in NOTE_CODES:
                    # Un cod nemaiîntâlnit: raportul rulării îl listează, iar cuvintele de după el, până la
                    # următorul ART sau CONSID, nu se citesc drept trimiteri.
                    note["unparsed"].append("{" + code + "}")
                    target, point = "unknown", False
                continue
            if not word:
                continue
            if target == "unknown":
                note["unparsed"].append(word)
                continue
            if word == "AND":
                point = False
                continue
            if word == "PT":  # scris ca simplu cuvânt în câteva note ale directivelor: "71.1 PT (a)"
                point = True
                continue
            if NOTE_CELEX.fullmatch(word):
                if word not in note["amended_by"]:
                    note["amended_by"].append(word)
                continue
            refs = row_refs[target]
            if point and target == "articles" and last in refs and re.fullmatch(r"\d+[a-z]*", last) and word.isdigit():
                # "{ART} 16 {PT} 1": alin. (1) al art. 16, cum îl numerotează textul (32020R1056)
                refs[refs.index(last)] = last = f"{last}.{word}"
                point = False
                continue
            if point and last is not None and last in refs and (m := NOTE_POINT.fullmatch(word)):
                refs[refs.index(last)] = last = f"{last}({m.group(1)})"
                point = False
                continue
            point = False
            if NOTE_REF.fullmatch(word):
                if word not in refs:
                    refs.append(word)
                last = word
            else:
                note["unparsed"].append(word)
        # Reunite pe dată numai după ce fiecare rând a fost citit, ca un punct să restrângă trimiterea
        # propriului rând.
        for key, refs in row_refs.items():
            for r in refs:
                if r not in note[key]:
                    note[key].append(r)
        flags.setdefault(d, []).append((row_latest, row_earliest, row_refs["articles"] + row_refs["recitals"]))
    for d, note in out.items():
        note["kinds"].sort()
        rows = [r for r in flags[d] if r[2]] or flags[d]  # decid rândurile cu o trimitere
        for i, whole, part in ((0, "at_latest", "latest_refs"), (1, "at_earliest", "earliest_refs")):
            if all(r[i] for r in rows):
                note[whole] = True
            else:  # o trimitere care e și într-un rând fără mențiune (rândurile de adoptare și de aplicare
                # ale unui articol, 32019L0879 art. 3 alin. (1)) nu păstrează niciuna
                plain = {x for r in rows if not r[i] for x in r[2]}
                note[part] = list(dict.fromkeys(x for r in rows if r[i] for x in r[2] if x not in plain))
            # Un rând cu mențiunea, dar fără trimitere, când alte rânduri au trimiteri: mențiunea se pierde,
            # dacă nu este oricum valabilă pentru toată data. Listat în raportul rulării.
            if rows is not flags[d] and not note[whole] and any(r[i] and not r[2] for r in flags[d]):
                note["unparsed"].append("{o mențiune pe un rând fără trimitere}")
        if note["at_latest"] and note["at_earliest"]:  # un rând care le spune pe amândouă: niciuna
            note["at_latest"] = note["at_earliest"] = False
    return out


def bulk_measures_query(celexes: list[str]) -> str:
    return PREFIX + f"""SELECT ?celex ?m ?country ?celex7 ?title ?type ?local ?notified ?journal ?journal_no ?journal_date ?journal_pages WHERE {{
  {_values(celexes)}
  ?w cdm:resource_legal_id_celex ?celex .
  ?m cdm:measure_national_implementing_implements_resource_legal ?w ;
     cdm:measure_national_implementing_implemented_by_country ?country ;
     cdm:resource_legal_id_celex ?celex7 .
  FILTER(STRSTARTS(STR(?celex7), CONCAT("7", SUBSTR(STR(?celex), 2))))
  OPTIONAL {{ ?m cdm:work_title ?title }}
  OPTIONAL {{ ?m cdm:measure_national_implementing_type_act ?type }}
  OPTIONAL {{ ?m cdm:resource_legal_id_local ?local }}
  OPTIONAL {{ ?m cdm:measure_national_implementing_date_notification ?notified }}
  OPTIONAL {{ ?m cdm:measure_national_implementing_name_official_journal ?journal }}
  OPTIONAL {{ ?m cdm:measure_national_implementing_number_official_journal ?journal_no }}
  OPTIONAL {{ ?m cdm:measure_national_implementing_date_official_journal ?journal_date }}
  OPTIONAL {{ ?m cdm:measure_national_implementing_page_official_journal ?journal_pages }}
}}"""


AREA_AUTHORITY = "http://publications.europa.eu/resource/authority/dir-eu-legal-act/"


def area_labels_query() -> str:
    chapters = " ".join(f"<{AREA_AUTHORITY}{i:02d}>" for i in range(1, 21))
    return f"""PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
SELECT ?c ?l WHERE {{ VALUES ?c {{ {chapters} }} ?c skos:prefLabel ?l FILTER(LANG(?l) = "ro") }}"""


def parse_area_labels(raw: dict) -> dict[str, str]:
    """Capitolele de prim nivel din Repertoriul legislației UE, în română. Cellar scrie ş/ţ cu sedilă;
    româna folosește virgula de dedesubt."""
    fix = str.maketrans("şţŞŢ", "șțȘȚ")
    return {r["c"].rsplit("/", 1)[-1]: r["l"].translate(fix) for r in _rows(raw)}


def split_by_celex(raw: dict) -> dict[str, dict]:
    """Transformă un răspuns în bloc în răspunsuri pe directivă, cu forma interogărilor pentru o singură
    directivă."""
    out: dict[str, list] = {}
    for b in raw["results"]["bindings"]:
        celex = b["celex"]["value"]
        out.setdefault(celex, []).append({k: v for k, v in b.items() if k != "celex"})
    return {c: {"results": {"bindings": rows}} for c, rows in out.items()}


def parse_areas(raw: dict) -> list[str]:
    """Capitolele de prim nivel ale Repertoriului ("15") în care este clasificată directiva."""
    codes = {
        r["o"].rsplit("/", 1)[-1][:2]
        for r in _rows(raw)
        if r["p"].endswith("directory-code") and r["o"].startswith(AREA_AUTHORITY)
    }
    return sorted(codes)


# --- Nume scurte ------------------------------------------------------------------------------

_DATE_CLAUSE = re.compile(r"\bdin \d{1,2} \w+ \d{4} ")
_CUT = re.compile(
    # "de modificare a", "de modificare și de abrogare a", "de modificare și ulterior de abrogare a"
    r"(?:,| și)? de (?:modificare|abrogare|completare|înlocuire|rectificare)\b"
    r"| și a (?:Regulamentului|Regulamentelor|Directivei|Directivelor|Deciziei)"
    r"|\s*\(?Text cu relevanță|,? precum și (?:de|a) | \(reformare\)"  # Text lipit de cuvântul dinainte: "portuareText cu …"
)
# Un act de modificare numește ce modifică: acolo, "și a Directivei …" este unul dintre actele pe care le
# schimbă (2024/1438 modifică patru), deci se taie numai ce abrogă sau înlocuiește și partea de la final.
_CUT_AMENDING = re.compile(r"(?:,| și)?(?: precum și)? de (?:abrogare|înlocuire)\b|\s*\(?Text cu relevanță| \(reformare\)")
# Un act de modificare care schimbă un al doilea act sau o altă parte
# ("… și a anexei III la Directiva 2002/56/CE", 2026/2250) ori care și rectifică, clarifică sau simplifică
# unul ("și de rectificare", 2025/145; "și de clarificare și simplificare a anumitor dispoziții", 2026/2610)
# își păstrează tot obiectul: un "în ceea ce privește" ar numi numai prima schimbare.
_SECOND_CHANGE = re.compile(r" și (?:a (?:anexei|anexelor|Directivei|Directivelor|Regulamentului|Deciziei)"
                            r"|de (?:rectificare|modificare|clarificare|simplificare))\b")
_ABOUT = "în ceea ce privește "


_DATE_CLAUSE_EN = re.compile(r"\bof \d{1,2} \w+ \d{4},? (?:on |concerning |relating to )?")


def short_name_en(title: str) -> str:
    """Același lucru pentru un titlu englezesc: "Council Directive 75/442/EEC of 15 July 1975 on waste" -> "Waste"."""
    title = " ".join(title.split())
    m = _DATE_CLAUSE_EN.search(title)
    subject = (title[m.end():] if m else title).strip(" ,;.")
    return subject[:1].upper() + subject[1:]


def short_name(title: str) -> str:
    """Un nume scurt românesc, extras mecanic din titlul oficial (niciodată inventat) și niciodată tăiat:
    un obiect lung rămâne întreg (decizia proprietarului din 2026-11-01), până la 437 de caractere (2017/159).

    "… din 18 octombrie 2023 privind contractele de credit de consum și de abrogare …"
      -> "Contractele de credit de consum"
    "… de modificare a Directivei 2003/25/CE în ceea ce privește includerea unor cerințe …"
      -> "Includerea unor cerințe …"
    """
    title = " ".join(title.split())  # titlurile din Cellar conțin spații neîntreruptibile
    m = _DATE_CLAUSE.search(title)
    subject = title[m.end():] if m else title
    amending = subject.startswith("de modificare")
    if amending and _ABOUT in subject and not _SECOND_CHANGE.search(subject.split(_ABOUT, 1)[1]):
        # Un act de modificare se numește după ce schimbă; în rest, "în ceea ce privește" face parte din
        # obiect (2024/1499) sau dintr-o propoziție pe care tăietura o scoate oricum (2020/1057).
        subject = subject.split(_ABOUT, 1)[1]
        amending = False
    elif subject.startswith("privind "):
        subject = subject[len("privind "):]
    elif subject.startswith("de "):
        # "de instituire a unui cadru" -> "Instituirea unui cadru"
        word, _, rest = subject[3:].partition(" ")
        rest = rest.removeprefix("a ")
        subject = f"{word}a {rest}" if word.endswith("e") else subject[3:]
    subject = (_CUT_AMENDING if amending else _CUT).split(subject, maxsplit=1)[0].strip(" ,;.")
    return subject[:1].upper() + subject[1:]


def _rows(raw: dict) -> list[dict[str, str]]:
    return [{k: v["value"] for k, v in b.items()} for b in raw["results"]["bindings"]]


# Cellar completează unele date necunoscute cu 1001-01-01 (verificat la 2026-10-05: o dată de
# transpunere a 32019L0879 și a 32025L0872 și circa 3.200 de date din jurnalul oficial ale măsurilor
# altor state). UE nu are niciun act atât de vechi, deci orice dată dinainte de aceasta este fictivă.
PLACEHOLDER_BEFORE = date(1950, 1, 1)


def _real_date(value: str) -> date | None:
    d = date.fromisoformat(value)
    return d if d >= PLACEHOLDER_BEFORE else None


def _in_force_flag(value: str) -> bool:
    if value not in ("0", "1", "true", "false"):
        raise ValueError(f"valoare neașteptată a marcajului „în vigoare”: {value!r}")
    return value in ("1", "true")


def _valid_until(untils: set[date]) -> date | None:
    """Cea mai târzie dată de sfârșit; None când Cellar nu are niciuna sau una dintre ele este 9999-12-31 (celelalte
    sunt atunci sfârșituri parțiale)."""
    return max(untils) if untils and NO_END not in untils else None


def parse_directive(raw: dict) -> dict:
    """Întoarce {eli, signed, published_oj, in_force, valid_until, in_force_flag, transposition_dates}."""
    out: dict = {"transposition_dates": []}
    untils: set[date] = set()
    for row in _rows(raw):
        prop, value = row["p"].split("#")[-1], row["o"]
        match prop:
            case "resource_legal_eli":
                out["eli"] = value
            case "resource_legal_date_signature":
                out["signed"] = date.fromisoformat(value)
            case "resource_legal_date_entry-into-force":
                # Mai multe valori: intrarea în vigoare, apoi datele de aplicare parțială (2023/1791 are
                # 10.10.2023, 30.06.2024 și 12.10.2025). Intrarea în vigoare este cea mai veche.
                d = date.fromisoformat(value)
                out["in_force"] = min(out.get("in_force", d), d)
            case "resource_legal_date_end-of-validity":
                if d := _real_date(value):
                    untils.add(d)
            case "resource_legal_in-force":
                out["in_force_flag"] = _in_force_flag(value)
            case "official-journal-act_date_publication":
                out["published_oj"] = date.fromisoformat(value)
            case "directive_date_transposition":
                out["transposition_dates"].append(_real_date(value))
    out["valid_until"] = _valid_until(untils)
    out["transposition_dates"] = sorted(set(out["transposition_dates"]) - {None})
    return out


ENGLISH_TITLE = re.compile(
    r"(?:(?:First|Second|Third|Fourth|Fifth|Sixth|Seventh|Eighth|Ninth|Tenth|Eleventh|Twelfth|Thirteenth) )?"
    r"(?:Council |Commission |European Parliament and Council )?(?:Implementing |Delegated )?(?:Directive|Regulation)\b")


def parse_title(raw: dict, en: dict | None = None) -> tuple[str, bool]:
    """(titlu, True dacă este cel englezesc). Unele directive abrogate înainte de 2007 nu au fost traduse
    niciodată în română (75/442, 91/31, 91/156, verificat la 2026-10-07): se afișează titlul lor englezesc."""
    titles = [r["title"] for r in _rows(raw)]
    if titles:
        # Cellar înregistrează un titlu englezesc drept cel românesc pentru 92/13 (verificat la 2026-11-01).
        return titles[0], bool(ENGLISH_TITLE.match(titles[0]))
    titles = [r["title"] for r in _rows(en)] if en else []
    if not titles:
        raise ValueError("Cellar nu are niciun titlu românesc sau englezesc")
    return titles[0], True


# Unele „măsuri” din Cellar nu sunt acte, ci declarația unui stat că nu e nevoie de o măsură nouă
# ("EM estime MNE non nécessaire - MS does not consider NEM necessary."). Verificat la 2026-10-05: circa 40
# în Cellar, toate pe directive din afara perioadei urmărite. Nu se numără niciodată ca măsuri notificate.
NO_NEW_MEASURE = re.compile(r"NEM necessary|MNE non nécessaire", re.I)


def no_new_measure_declarations(raw: dict) -> list[tuple[str, str]]:
    """(codul țării, CELEX din sectorul 7) pentru fiecare înregistrare „nu e nevoie de o măsură nouă”, pentru
    raportul rulării."""
    return sorted({
        (row["country"].rsplit("/", 1)[-1], row["celex7"])
        for row in _rows(raw)
        if NO_NEW_MEASURE.search(row.get("title", ""))
    })


# Câteva titluri de măsuri conțin date de contact în locul numelui actului (sau lângă el). Verificat la
# 2026-10-31 pe toate măsurile din Cellar: 2 titluri, fișa de contact a unui funcționar luxemburghez
# (nume, adresă, telefon, fax, e-mail; 2005/36) și o notă estoniană care citează o căsuță de e-mail a
# Comisiei (2010/63). Site-ul nu publică date personale: o fișă de contact se înlocuiește în întregime,
# alte adrese de e-mail se omit. Înregistrarea însăși rămâne în EUR-Lex, spre care trimite măsura.
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
CONTACT_LINE = re.compile(r"^\s*(?:tel|t[ée]l[ée]phone|phone|fax|e-?mail)\b\.?\s*:", re.I | re.M)
CONTACT_CARD = "Date de contact ale unei persoane, nepublicate aici (textul complet este în EUR-Lex)"
EMAIL_OMITTED = "[adresă de e-mail omisă]"


def redact_contact_data(title: str) -> str:
    if CONTACT_LINE.search(title):
        return CONTACT_CARD
    return EMAIL.sub(EMAIL_OMITTED, title)


def contact_data_redactions(raw: dict) -> list[tuple[str, str]]:
    """(codul țării, CELEX din sectorul 7) pentru fiecare titlu de măsură din care s-au scos date de contact,
    pentru raportul rulării."""
    return sorted({
        (row["country"].rsplit("/", 1)[-1], row["celex7"])
        for row in _rows(raw)
        if redact_contact_data(row.get("title", "")) != row.get("title", "")
    })


def parse_measures(raw: dict) -> list[Measure]:
    seen: dict[str, Measure] = {}
    for row in _rows(raw):
        if row["m"] in seen or NO_NEW_MEASURE.search(row.get("title", "")):
            continue
        iso3 = row["country"].rsplit("/", 1)[-1]
        if iso3 in FORMER_MEMBERS:
            continue
        if iso3 not in BY_ISO3:
            raise ValueError(f"țară necunoscută într-o măsură din Cellar: {iso3}")
        notified, journal_date = row.get("notified"), row.get("journal_date")
        seen[row["m"]] = Measure(
            country=BY_ISO3[iso3].code,
            celex=row["celex7"],
            title=redact_contact_data(row.get("title", "").strip()) or row["celex7"],
            act_type=row.get("type"),
            local_id=row.get("local"),
            notified=date.fromisoformat(notified) if notified else None,
            journal=row.get("journal"),
            journal_number=row.get("journal_no"),
            journal_date=_real_date(journal_date) if journal_date else None,
            journal_pages=row.get("journal_pages"),
        )
    return sorted(seen.values(), key=lambda m: (m.country, m.notified or date.min, m.celex))


# --- Regulamentele delegate ale Comisiei (decizia proprietarului din 2026-11-15) ---------------------

# Fiecare regulament delegat din Cellar, cu actele pe care se întemeiază, data lui și dacă este în
# vigoare. Verificat la 2026-11-15: 1.886 (1.617 în vigoare); 303 se întemeiază pe o directivă, 179 pe una
# pe care o urmărim; niciunul nu avea o procedură deschisă în registrul Comisiei, în vigoare sau nu. Tipul
# de resursă REG_DEL ratează cel puțin un act intitulat delegat (32019R0979, întemeiat pe un regulament).
# La verificarea săptămânală, registrul este întrebat despre toate; pagina directivei le listează pe cele
# întemeiate pe ea, cu procedurile lor, dacă au.
DELEGATED_REGULATION = "http://publications.europa.eu/resource/authority/resource-type/REG_DEL"
REGULATION_CELEX = "^3[0-9]{4}R[0-9]{4}$"  # regulamentele propriu-zise; fără rectificări și texte consolidate
_DIRECTIVE = re.compile(DIRECTIVE_CELEX)


def delegated_query() -> str:
    return PREFIX + f"""SELECT DISTINCT ?celex ?base ?date ?force ?from ?until WHERE {{
  ?w cdm:work_has_resource-type <{DELEGATED_REGULATION}> ;
     cdm:resource_legal_id_celex ?celex .
  FILTER(REGEX(STR(?celex), "{REGULATION_CELEX}"))
  OPTIONAL {{ ?w cdm:resource_legal_based_on_resource_legal ?b . ?b cdm:resource_legal_id_celex ?base . }}
  OPTIONAL {{ ?w cdm:work_date_document ?date }}
  OPTIONAL {{ ?w cdm:resource_legal_in-force ?force }}
  OPTIONAL {{ ?w cdm:resource_legal_date_entry-into-force ?from }}
  OPTIONAL {{ ?w cdm:resource_legal_date_end-of-validity ?until }}
}}"""


# Marcajul „în vigoare” din Cellar este fals atât pentru un act care nu mai este în vigoare, cât și pentru
# unul care nu este încă (verificat la 2026-11-15: 32026R1436 intră în vigoare la 2.12.2026). Pagina citește
# în schimb datele: intrarea în vigoare (cea mai veche dintre mai multe, ca la directive) și sfârșitul
# valabilității (9999-12-31 = fără sfârșit).
NO_END = date(9999, 12, 31)


def parse_delegated(raw: dict) -> dict[str, dict]:
    """{celex: {"directives": [directivele pe care se întemeiază], "adopted", "in_force_from", "valid_until":
    date | None, "in_force": bool | None}} pentru fiecare regulament delegat. Temeiurile care sunt regulamente
    sau articole din tratate rămân pe dinafară: numai o directivă dă o pagină pe care să fie arătat."""
    out: dict[str, dict] = {}
    for row in _rows(raw):
        act = out.setdefault(row["celex"], {"directives": set(), "adopted": None, "in_force": None,
                                            "in_force_from": None, "valid_until": None})
        if _DIRECTIVE.match(row.get("base", "")):
            act["directives"].add(row["base"])
        if "date" in row:
            act["adopted"] = _real_date(row["date"])
        if "force" in row:
            if row["force"] not in ("0", "1", "true", "false"):
                raise ValueError(f"{row['celex']}: valoare neașteptată a marcajului „în vigoare” în Cellar: {row['force']!r}")
            act["in_force"] = row["force"] in ("1", "true")
        if "from" in row and (d := _real_date(row["from"])):
            act["in_force_from"] = min(act["in_force_from"] or d, d)
        if "until" in row and (d := _real_date(row["until"])):
            act.setdefault("untils", set()).add(d)
    for act in out.values():
        act["directives"] = sorted(act["directives"])
        # Mai multe date de sfârșit: sfârșituri parțiale (32016R0861: art. 2 s-a încheiat la 26.06.2021,
        # restul nu are sfârșit). Actul s-a încheiat numai când nicio valoare nu este 9999-12-31; atunci
        # sfârșitul lui este cea mai târzie dintre ele.
        untils = act.pop("untils", set())
        act["valid_until"] = _valid_until(untils)
    return out



# --- Regulamente (decizia proprietarului din 2026-11-15) -------------------------------------------

# Regulamentele se aplică direct: nu este nimic de transpus. Se urmăresc trei feluri, fiecare pe pagina lui:
#   "open_case": orice regulament la care verificarea săptămânală găsește o procedură deschisă (registrul
#                e întrebat despre fiecare regulament în vigoare și fiecare regulament delegat); stadiul
#                Comisiei pe stat, ca la directive.
#   "measures":  orice regulament cu măsuri naționale notificate în Cellar (statele trebuie să notifice
#                legile privind sancțiunile și autoritățile de supraveghere pentru unele recente: MiCA
#                2023/1114, plățile instant 2024/886); arătate ca detaliu, niciodată ca situație.
#   "deadline":  orice regulament în vigoare cu un termen Cellar (resource_legal_date_deadline) în perioada
#                urmărită; datele, articolul și fraza care o stabilește pe fiecare. Termenele Cellar
#                amestecă obligații ale statelor, ale Comisiei și ale altora: pagina o spune.
# Verificat la 2026-11-15: 16.327 de regulamente în vigoare; 71 cu o procedură deschisă, niciunul delegat;
# 7 cu măsuri (3 și cu o procedură); 829 în vigoare cu un termen în 2024-2031 (AFIR 2023/1804 are 14 termene).
RESOURCE_TYPE = "http://publications.europa.eu/resource/authority/resource-type/"
# REG acoperă deopotrivă regulamentele Parlamentului și Consiliului și pe cele obișnuite ale Comisiei
# (32015R0340), deci nu este o etichetă de „act de bază”; se deosebesc numai cele delegate și cele de
# punere în aplicare.
REGULATION_KINDS = {"REG": "regulation", "REG_DEL": "delegated", "REG_IMPL": "implementing"}


def regulations_in_force_query() -> str:
    return PREFIX + f"""SELECT DISTINCT ?celex WHERE {{
  ?w cdm:resource_legal_id_celex ?celex ;
     cdm:resource_legal_in-force ?f .
  FILTER(REGEX(STR(?celex), "{REGULATION_CELEX}") && STR(?f) IN ("1", "true"))
}}"""


def regulation_deadlines_query(start: date, end: date) -> str:
    """Fiecare pereche (regulament în vigoare, termen) cu termenul în [start, end]; alegerea se face în Python."""
    return PREFIX + f"""SELECT DISTINCT ?celex ?d WHERE {{
  ?w cdm:resource_legal_id_celex ?celex ;
     cdm:resource_legal_in-force ?f ;
     cdm:resource_legal_date_deadline ?d .
  FILTER(REGEX(STR(?celex), "{REGULATION_CELEX}") && STR(?f) IN ("1", "true"))
  FILTER(?d >= "{start.isoformat()}"^^<http://www.w3.org/2001/XMLSchema#date> && ?d <= "{end.isoformat()}"^^<http://www.w3.org/2001/XMLSchema#date>)
}}"""


def regulations_with_measures_query() -> str:
    return PREFIX + f"""SELECT DISTINCT ?celex WHERE {{
  ?m cdm:measure_national_implementing_implements_resource_legal ?w .
  ?w cdm:resource_legal_id_celex ?celex .
  FILTER(REGEX(STR(?celex), "{REGULATION_CELEX}"))
}}"""


def celexes(raw: dict) -> list[str]:
    return sorted({r["celex"] for r in _rows(raw)})


def bulk_regulation_query(celexes: list[str]) -> str:
    props = " ".join(f"cdm:{p}" for p in [
        "resource_legal_eli", "resource_legal_date_signature", "resource_legal_date_entry-into-force",
        "official-journal-act_date_publication", "work_date_document", "resource_legal_in-force",
        "resource_legal_date_end-of-validity", "resource_legal_is_about_concept_directory-code",
        "work_has_resource-type", "resource_legal_date_deadline",
    ])
    return PREFIX + f"""SELECT ?celex ?p ?o WHERE {{
  {_values(celexes)}
  ?w cdm:resource_legal_id_celex ?celex .
  VALUES ?p {{ {props} }}
  ?w ?p ?o .
}}"""


def parse_regulation(raw: dict) -> dict:
    """{eli, kind, signed, adopted, published_oj, in_force, valid_until, in_force_flag, deadlines}."""
    out: dict = {"deadlines": set(), "kind": "regulation", "untils": set()}
    for row in _rows(raw):
        prop, value = row["p"].split("#")[-1], row["o"]
        match prop:
            case "resource_legal_eli":
                out["eli"] = value
            case "resource_legal_date_signature":
                out["signed"] = _real_date(value)
            case "work_date_document":
                out["adopted"] = _real_date(value)
            case "official-journal-act_date_publication":
                out["published_oj"] = _real_date(value)
            case "resource_legal_date_entry-into-force":
                if d := _real_date(value):
                    out["in_force"] = min(out.get("in_force", d), d)
            case "resource_legal_date_end-of-validity":
                if d := _real_date(value):
                    out["untils"].add(d)
            case "resource_legal_in-force":
                out["in_force_flag"] = _in_force_flag(value)
            case "work_has_resource-type":
                if value.startswith(RESOURCE_TYPE):
                    kind = REGULATION_KINDS.get(value.removeprefix(RESOURCE_TYPE))
                    if kind:
                        out["kind"] = kind
            case "resource_legal_date_deadline":
                if d := _real_date(value):
                    out["deadlines"].add(d)
    out["valid_until"] = _valid_until(out.pop("untils"))
    out["deadlines"] = sorted(out["deadlines"])
    return out


def bulk_deadline_notes_query(celexes: list[str]) -> str:
    return bulk_date_notes_query(celexes, "resource_legal_date_deadline")


# --- Monitorizare: acte ulterioare și propuneri în curs pe actele urmărite (adăugat la 2026-11-21) ----

# Ce înregistrează Cellar ca acționând asupra unui act după adoptarea lui. Verificat la 2026-11-21 pe cele
# 1.187 de directive și regulamente urmărite: 4.417 relații din primele nouă feluri (2.444 de rectificări,
# 1.411 modificări, 291 de derogări, 134 de înlocuiri, 57 de abrogări implicite și 46 explicite, 27 de
# prelungiri ale valabilității, 7 suspendări, nicio suspendare parțială), plus `extends_application` (18,
# de ex. 32024D2087 privind 32024L1346), `interpretes_authoritatively` (9, recomandări ale Comisiei privind
# 32023L1791) și `does_deletion_of` (31, dintre care una, 32016L0097 privind 32014L0065, nu este legată
# în niciun alt fel): 4.475 în total. Trei dintre relațiile `extends_application` sunt comunicări ale unor
# cauze de la Curte (62008CN0406 privind 31989L0665), așa că raportul o formulează "potrivit Cellar". Lăsate pe
# dinafară:
# `completes` (acte de completare: regulamentele delegate sunt deja listate sub directiva lor),
# `does_insertion_of` (43; toate în afară de unul sunt și `amends`, iar acela, 32013R1303R(10), este și
# `corrects`), `implements` (7 acte pe setul urmărit), `related_to` și avizele PE și CoR (câte 2). Directiva
# „stop-the-clock” 2025/794 este un `amends` al CSRD (32022L2464); o rectificare este `corrects`
# (32022L2464R(09)). Interogarea cere numai aceste relații, deci o relație pe care Cellar o adaugă nu se
# vede; raportul rulării listează fiecare relație nouă de la rularea anterioară (pipeline/changes.py),
# printr-un fel de relație despre care a întrebat și rularea anterioară.
LINK_RELATIONS = {  # relația Cellar: cum o formulează raportul rulării ("<act>: modificat prin <act ulterior>")
    "amends": "modificat prin",
    "corrects": "rectificat prin",
    "repeals": "abrogat prin",
    "implicitly_repeals": "abrogat implicit prin",
    "does_replacement_of": "înlocuit prin",
    "suspends": "suspendat prin",
    "partially_suspends": "suspendat parțial prin",
    "derogates": "derogare prin",
    "extends_validity_of": "valabilitate prelungită prin",
    "extends_application": "aplicare extinsă, potrivit Cellar, prin",
    "interpretes_authoritatively": "interpretat prin",
    "does_deletion_of": "eliminat parțial prin",
}
_LINK_PREFIX = "http://publications.europa.eu/ontology/cdm#resource_legal_"


def bulk_links_query(celexes: list[str]) -> str:
    rels = " ".join(f"cdm:resource_legal_{r}_resource_legal" for r in LINK_RELATIONS)
    return PREFIX + f"""SELECT DISTINCT ?celex ?rel ?act ?date WHERE {{
  {_values(celexes)}
  ?w cdm:resource_legal_id_celex ?celex .
  VALUES ?rel {{ {rels} }}
  ?a ?rel ?w ;
     cdm:resource_legal_id_celex ?act .
  OPTIONAL {{ ?a cdm:work_date_document ?date }}
}}"""


def parse_links(raw: dict) -> list[dict]:
    """[{target, relation, act, date}] sortate, câte una pe (target, relation, act); `relation` este o cheie
    din LINK_RELATIONS. Un act cu mai multe date ale documentului o păstrează pe cea mai veche reală."""
    out: dict[tuple[str, str, str], date | None] = {}
    for row in _rows(raw):
        rel = row["rel"].removeprefix(_LINK_PREFIX).removesuffix("_resource_legal")
        if rel not in LINK_RELATIONS:
            raise ValueError(f"relație Cellar neașteptată: {row['rel']!r}")
        key = (row["celex"], rel, row["act"])
        d = _real_date(row["date"][:10]) if "date" in row else None
        if key not in out or (d and (out[key] is None or d < out[key])):
            out[key] = d
    return [{"target": t, "relation": r, "act": a, "date": d.isoformat() if d else None}
            for (t, r, a), d in sorted(out.items())]


# Propunerile de modificare a unui act urmărit (mai ales ale Comisiei; 6 din 594, la 2026-11-21, sunt
# poziții ale Consiliului, 5xxxxAG, 2009-2013), cu fiecare procedură (dosarul din Cellar) și
# marcajele ei de situație (`dossier_pending-proposal`, `dossier_adopted-proposal`,
# `dossier_withdrawn-proposal`, "0"/"1") și referința ei ("2025/0045/COD"). Verificat la 2026-11-21:
# COM(2025) 81 propune modificarea CSRD și este marcată adoptată (ca 2026/470, relația ei
# `resource_legal_adopts_resource_legal`); interogarea a dat circa 1.090 de rânduri, 594 de propuneri,
# 99 marcate în curs (52024PC0100 și în curs, și retrasă). O propunere poate sta în două proceduri:
# 52025PC0101 în 2018/0329/COD (retrasă) și în 2025/0059/COD (adoptată); fiecare își păstrează
# marcajele, arătate cum le pune Cellar, niciodată reconciliate de noi. Un al doilea dosar fără referință
# și fără marcaj (o resursă `intproc`, 118 propuneri) este ignorat. Cellar nu are o relație „propune
# abrogarea”. O propunere este doar un avertisment timpuriu: nu schimbă niciodată o situație sau o dată
# pe site.
def bulk_proposals_query(celexes: list[str]) -> str:
    return PREFIX + f"""SELECT DISTINCT ?celex ?prop ?date ?ref ?pending ?adopted ?withdrawn WHERE {{
  {_values(celexes)}
  ?w cdm:resource_legal_id_celex ?celex .
  ?p cdm:resource_legal_proposes_to_amend_resource_legal ?w ;
     cdm:resource_legal_id_celex ?prop .
  OPTIONAL {{ ?p cdm:work_date_document ?date }}
  OPTIONAL {{
    ?p cdm:work_part_of_dossier ?d .
    OPTIONAL {{ ?d cdm:dossier_pending-proposal ?pending }}
    OPTIONAL {{ ?d cdm:dossier_adopted-proposal ?adopted }}
    OPTIONAL {{ ?d cdm:dossier_withdrawn-proposal ?withdrawn }}
    OPTIONAL {{ ?d cdm:procedure_code_interinstitutional_reference_procedure ?ref }}
  }}
}}"""


PROPOSAL_FLAGS = ("pending", "adopted", "withdrawn")


def parse_proposals(raw: dict) -> dict[str, dict]:
    """{CELEX-ul propunerii: {date, procedures: {referința ("" când lipsește): marcajele puse pe 1, sortate},
    targets: actele urmărite pe care propune să le modifice}}. Un dosar fără referință și fără vreun
    marcaj pus rămâne pe dinafară; o propunere fără nicio procedură rămasă are o situație necunoscută."""
    out: dict[str, dict] = {}
    for row in _rows(raw):
        p = out.setdefault(row["prop"], {"date": None, "procedures": {}, "targets": set()})
        p["targets"].add(row["celex"])
        if "date" in row and (d := _real_date(row["date"][:10])):
            p["date"] = min(p["date"] or d.isoformat(), d.isoformat())
        flags = set()
        for flag in PROPOSAL_FLAGS:
            value = row.get(flag)
            if value not in (None, "0", "1", "true", "false"):
                raise ValueError(f"{row['prop']}: valoare neașteptată a marcajului {flag} în Cellar: {value!r}")
            if value in ("1", "true"):
                flags.add(flag)
        ref = row.get("ref", "")
        if ref or flags:
            p["procedures"].setdefault(ref, set()).update(flags)
    return {c: {"date": p["date"], "procedures": {r: sorted(f) for r, f in sorted(p["procedures"].items())},
                "targets": sorted(p["targets"])} for c, p in sorted(out.items())}


def is_pending(proposal: dict) -> bool:
    return any("pending" in f for f in proposal["procedures"].values())


def main_procedure(proposal: dict) -> str | None:
    """Procedura spre care se pune legătura: una marcată în curs, altfel cea mai nouă referință."""
    refs = [r for r in proposal["procedures"] if r]
    pending = [r for r in refs if "pending" in proposal["procedures"][r]]
    return max(pending or refs) if refs else None
