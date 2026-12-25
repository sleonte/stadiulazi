"""API-ul Comisiei pentru deciziile privind încălcarea dreptului UE ("Themis"). Nedocumentat: fiecare
răspuns se tratează cu suspiciune.

Capcane cunoscute:
- Întoarce 50 de rânduri dacă nu se dau page/size (500 merge, 30.000 eșuează).
- legalBasis cere formatul CELEX (32023L2225).
- Un filtru necunoscut este ignorat fără niciun semn, iar API-ul întoarce toate cele ~25.000 de proceduri.
"""

import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import httpx

from .countries import BY_THEMIS_RO
from .models import Case, CaseKind, Decision, Stage

ENDPOINT = "https://ec.europa.eu/implementing-eu-law/search-infringement-decisions/api/infringements"
PUBLIC_SEARCH = (
    "https://ec.europa.eu/implementing-eu-law/search-infringement-decisions/index.html"
    "?langCode=RO&version=v1&typeOfSearch=byCase&legalBasis={celex}"
)
# O procedură în căutarea publică (câmpul ei "refId"), procedurile unui stat, procedurile deschise ale unui
# stat (verificat la 2026-11-21: numai INFR(2013)2206; România 843; Spania, deschise 122, cum răspunde API-ul).
PUBLIC_CASE = (
    "https://ec.europa.eu/implementing-eu-law/search-infringement-decisions/index.html"
    "?langCode=RO&version=v1&typeOfSearch=byCase&refId={number}"
)
PUBLIC_STATE = (
    "https://ec.europa.eu/implementing-eu-law/search-infringement-decisions/index.html"
    "?langCode=RO&version=v1&typeOfSearch=byCase&memberState={code}"
)
PUBLIC_STATE_OPEN = PUBLIC_STATE + "&activeCase=true"
PAGE_SIZE = 500
FORMER_MEMBERS = {"Regatul Unit"}  # procedurile de dinainte de Brexit, pe directive mai vechi
# Un filtru ignorat întoarce tot registrul (~25.800 de proceduri). Directivele vechi au multe proceduri:
# Directiva TVA 2006/112 are 244 (2026-10-07).
MAX_CASES_PER_DIRECTIVE = 2000


RETRIES = 4  # serverul închide uneori o conexiune în mijlocul verificării săptămânale (văzut la 2026-10-07)
# Secunde pe cerere (120 până la 2026-12-25): verificarea săptămânală face circa 1.100 de cereri în 5 minute, câte 4
# odată, deci un răspuns obișnuit vine în una-două secunde.
TIMEOUT = 60
# Cât poate dura, de la prima cerere a rulării, tot ce ține de registru: un registru care răspunde foarte încet ar
# duce altfel rularea peste limita jobului (60 de minute, daily.yml). O rulare obișnuită, cu verificarea săptămânală,
# termină cu registrul în circa 15 minute, cu interogările Cellar dintre cereri cu tot.
BUDGET_SECONDS = 25 * 60


class RegisterDown(httpx.HTTPError):
    """Registrul nu răspunde: o cerere a eșuat cu o eroare de conexiune sau HTTP și după reîncercări, sau s-a depășit
    BUDGET_SECONDS. Un răspuns primit, dar neașteptat, nu este niciodată această eroare: oprește rularea (ValueError)."""


# Întrerupătorul: după prima cerere eșuată definitiv, celelalte cereri, și cele în curs pe alte fire, nu își mai
# reiau șirul de reîncercări (la 2026-12-25, două asemenea șiruri au ținut 17 minute numai verificarea săptămânală).
_DOWN = threading.Event()
_DEADLINE: list[float] = []
_INVALID: list[Exception] = []  # răspunsurile neașteptate: opresc rularea și când registrul cade după ele (checked)
_REASON: list[str] = []  # de ce a fost socotit căzut: prima eroare, spusă și de cererile de după ea


def start() -> None:
    """La începutul unei rulări: registrul e socotit în picioare, iar bugetul de timp pornește la prima cerere."""
    _DOWN.clear()
    _DEADLINE.clear()
    _INVALID.clear()
    _REASON.clear()


def responds(client: httpx.Client) -> bool:
    """O singură cerere mică, după ce verificarea săptămânală a eșuat: mai răspunde registrul? Dacă da, întrerupătorul
    se ridică (verificarea poate cădea singură, la cererile ei mari). Un răspuns neașteptat oprește rularea."""
    _DOWN.clear()
    _REASON.clear()
    try:
        count_open(client, "RO", retries=1)
    except RegisterDown:
        return False
    return True


def checked(check, *args):
    """Verifică un răspuns îndată ce a venit și ține minte eșecul: o cerere de pe alt fir, rămasă fără răspuns, ar putea
    ajunge prima la run.fetch_raw, iar trecerea pe răspunsurile anterioare ar ascunde schimbarea registrului."""
    try:
        return check(*args)
    except (ValueError, KeyError, TypeError) as error:
        _INVALID.append(error)
        raise


def invalid() -> Exception | None:
    """Primul răspuns neașteptat al registrului din această rulare."""
    return _INVALID[0] if _INVALID else None


PRESS = "https://ec.europa.eu/commission/presscorner/detail/RO/"
# Registrul dă uneori o adresă lipită de alta, cu „/” înlocuit de „_”:
# „…/detail/RO/https:__ec.europa.eu_commission_presscorner_detail_EN_inf_26_1834”.
MANGLED_PRESS = re.compile(r"https?:__ec\.europa\.eu_commission_presscorner_detail_[A-Za-z]{2}_((?:inf|memo|ip|mex)_\d+_\d+)$", re.I)


def press_url(url: str | None) -> str | None:
    """Adresa comunicatului, refăcută când registrul a lipit două adrese; altfel cum o dă registrul."""
    if url and (m := MANGLED_PRESS.search(url)):
        return PRESS + m.group(1).lower()
    return url or None


def _give_up(reason: str) -> RegisterDown:
    if not _REASON:
        _REASON.append(reason)
    _DOWN.set()
    return RegisterDown(reason)


def _post(client: httpx.Client, body: dict, retries: int = RETRIES) -> dict:
    if not _DEADLINE:
        _DEADLINE.append(time.monotonic() + BUDGET_SECONDS)
    for attempt in range(retries):
        if _DOWN.is_set():
            raise RegisterDown(_REASON[0] if _REASON else "registrul nu a răspuns la o altă cerere a acestei rulări")
        if time.monotonic() > _DEADLINE[0]:
            raise _give_up(f"cererile către registru au depășit {BUDGET_SECONDS // 60} de minute")
        try:
            r = client.post(ENDPOINT, json=body, headers={"Accept": "application/json"}, timeout=TIMEOUT)
            r.raise_for_status()
            return checked(r.json)
        except (httpx.TransportError, httpx.HTTPStatusError) as error:
            if attempt == retries - 1:
                raise _give_up(f"{type(error).__name__}: {error}") from error
            _DOWN.wait(5 * 2**attempt)  # pauza se întrerupe când altă cerere a constatat că registrul nu răspunde
    raise AssertionError("punct de execuție inaccesibil")


def fetch(client: httpx.Client, celex: str, lang: str, **filters) -> dict:
    """Toate procedurile pentru o directivă, cu toate paginile reunite într-un singur răspuns."""
    raw = checked(_fetch_all, client, {"legalBasis": celex, "langCode": lang, **filters}, MAX_CASES_PER_DIRECTIVE)
    checked(check_response, raw, celex)
    return raw


# Toate procedurile împotriva unui stat, oricare le-ar fi temeiul juridic (pagina cu toate procedurile, de la
# 2026-11-21). Cele mai multe la 2026-11-21: Italia, 1.543; România 843. Un filtru ignorat întoarce tot
# registrul (~25.800).
MAX_CASES_PER_STATE = 5000
MAX_OPEN_PER_STATE = 500  # proceduri deschise pe stat: între 33 și 122 la 2026-11-21; toate statele la un loc ~1.950


def fetch_state(client: httpx.Client, code: str, lang: str) -> dict:
    """Toate procedurile împotriva unui stat membru (cod ISO-2, "RO"), cu toate paginile reunite într-un
    singur răspuns."""
    raw = checked(_fetch_all, client, {"memberState": code, "langCode": lang}, MAX_CASES_PER_STATE)
    checked(check_one_state, raw, code, lang)
    return raw


def count_open(client: httpx.Client, code: str, retries: int = RETRIES) -> dict:
    """Numărul de proceduri deschise împotriva unui stat, cu o înregistrare care arată că filtrul a
    fost respectat."""
    raw = _post(client, {"memberState": code, "activeCase": True, "langCode": "RO", "page": 0, "size": 1}, retries)
    if set(raw) != {"pageNumber", "pageSize", "totalRows", "records"}:
        raise ValueError(f"chei neașteptate în răspunsul Themis: {sorted(raw)}")
    total = raw["totalRows"]
    if total > MAX_OPEN_PER_STATE:
        raise ValueError(f"proceduri deschise pentru {code}: {total}; filtrul memberState a fost probabil ignorat")
    state = raw["records"][0]["memberState"] if raw["records"] else None
    if total and (state not in BY_THEMIS_RO or BY_THEMIS_RO[state].code != code):
        raise ValueError(f"proceduri deschise pentru {code}: registrul a întors o procedură împotriva statului {state!r}")
    if total and raw["records"][0].get("activeInfringementCase") != "Da":
        raise ValueError(f"proceduri deschise pentru {code}: registrul a întors o procedură închisă (activeCase ignorat?)")
    return {"open": total}


def check_one_state(raw: dict, code: str, lang: str) -> None:
    """Un singur răspuns, îndată ce a venit: întreg și, în română (numele statelor din countries.py), numai cu
    procedurile lui `code`."""
    if set(raw) != {"pageNumber", "pageSize", "totalRows", "records"}:
        raise ValueError(f"chei neașteptate în răspunsul Themis: {sorted(raw)}")
    total, records = raw["totalRows"], raw["records"]
    if total > MAX_CASES_PER_STATE:
        raise ValueError(f"proceduri pentru {code}: {total}; filtrul memberState a fost probabil ignorat")
    if len(records) != total:
        raise ValueError(f"paginare pentru {code}: înregistrări primite: {len(records)} din {total}")
    if lang == "RO":
        others = {r["memberState"] for r in records if r["memberState"] not in BY_THEMIS_RO
                  or BY_THEMIS_RO[r["memberState"]].code != code}
        if others:
            raise ValueError(f"proceduri pentru {code}: registrul a întors și proceduri ale altor state: {sorted(others)}")


def check_state_response(raw_ro: dict, raw_en: dict, code: str) -> None:
    """Eșuează vizibil dacă cele două răspunsuri nu sunt, amândouă, toate procedurile împotriva lui `code`
    și aceleași proceduri."""
    check_one_state(raw_ro, code, "RO")
    check_one_state(raw_en, code, "EN")
    numbers = [r["infringementNumber"] for r in raw_ro["records"]]
    numbers_en = [r["infringementNumber"] for r in raw_en["records"]]
    if len(set(numbers)) != len(numbers) or len(set(numbers_en)) != len(numbers_en):
        raise ValueError(f"proceduri pentru {code}: un număr de cauză apare de două ori")
    if set(numbers) != set(numbers_en):
        raise ValueError(f"proceduri pentru {code}: răspunsurile RO și EN cuprind proceduri diferite")


def state_fingerprint(records: list[dict]) -> str:
    """Amprenta procedurilor unui stat (înregistrările răspunsului cu langCode=EN): fiecare procedură, dacă e
    deschisă și deciziile ei (data, tipul, cauza la Curte). Se schimbă la orice procedură nouă, închisă sau cu o
    decizie nouă, inclusiv una care doar mută stadiul. Aceeași funcție o aplică scripts/registru_schimbat.py
    (fingerprint) registrului de mai târziu, ca să afle dacă s-a schimbat față de rulare."""
    rows = sorted(
        [r["infringementNumber"], r["activeInfringementCase"],
         sorted([d["decisionDate"] or "", d["decisionType"] or "", d.get("normalCuriaReference") or ""]
                for d in r["decisions"])]
        for r in records)
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _fetch_all(client: httpx.Client, filters: dict, cap: int) -> dict:
    body = {**filters, "page": 0, "size": PAGE_SIZE}
    raw = _post(client, body)
    while len(raw["records"]) < raw["totalRows"] <= cap:
        more = _post(client, body | {"page": len(raw["records"]) // PAGE_SIZE})["records"]
        if not more:
            break
        raw["records"] += more
    return raw


SCAN_BATCH = 64  # acte (directive și regulamente) pe prima cerere a verificării săptămânale
SCAN_WORKERS = 4  # din politețe: API-ul este nedocumentat și folosit în comun


def _count_open(client: httpx.Client, celexes: list[str]) -> int:
    # legalBasis primește o listă separată prin virgule (fără spații: după un spațiu, contează numai primul
    # CELEX) și întoarce reuniunea procedurilor; verificat la 2026-10-07 pe 2011/7 + 2019/1158 (22 + 20 = 42).
    body = {"legalBasis": ",".join(celexes), "activeCase": True, "langCode": "EN", "page": 0, "size": 1}
    return checked(lambda: _post(client, body)["totalRows"])


def scan_open_cases(client: httpx.Client, celexes: list[str]) -> dict[str, list[dict]]:
    """Pentru fiecare act (directivă sau regulament) cu o procedură deschisă de orice tip, procedurile lui
    deschise, pe scurt: număr, stat, tip.

    Înregistrările nu au CELEX, deci un lot spune doar dacă vreun act din el are o procedură deschisă;
    loturile care au una se înjumătățesc până când fiecare act rămâne singur (verificarea săptămânală
    arhivată la 2026-11-21 a întrebat despre 20.889 de acte, dintre care 4.269 de directive)."""
    def open_cases(celex: str) -> list[dict]:
        raw = fetch(client, celex, "EN", activeCase=True)
        return checked(lambda: [
            {"number": rec["infringementNumber"], "state": rec["memberState"], "type": rec["caseType"]}
            for rec in raw["records"]
            if rec["activeInfringementCase"] == "Yes"
        ])

    level = [celexes[i : i + SCAN_BATCH] for i in range(0, len(celexes), SCAN_BATCH)]
    found: list[str] = []
    with ThreadPoolExecutor(SCAN_WORKERS) as pool:
        while level:
            hits = [g for g, n in zip(level, pool.map(lambda g: _count_open(client, g), level)) if n]
            found += [g[0] for g in hits if len(g) == 1]
            print(f"verificarea săptămânală: loturi: {len(level)} (acte pe lot: cel mult {max(map(len, level))}); "
                  f"loturi cu cel puțin o procedură deschisă: {len(hits)}")
            level = [half for g in hits if len(g) > 1 for half in (g[: len(g) // 2], g[len(g) // 2 :])]
        return dict(zip(found, pool.map(open_cases, found)))


def has_open_case(scan: list[dict]) -> bool:
    """O procedură deschisă, de orice tip, împotriva altui stat decât Regatul Unit (procedurile de
    dinainte de Brexit, pe directive vechi, sunt sărite)."""
    return any(c["state"] != "United Kingdom" for c in scan)


def check_response(raw: dict, celex: str) -> None:
    """Eșuează vizibil dacă răspunsul nu este ce ar trebui să întoarcă o interogare filtrată după legalBasis."""
    if set(raw) != {"pageNumber", "pageSize", "totalRows", "records"}:
        raise ValueError(f"chei neașteptate în răspunsul Themis: {sorted(raw)}")
    total, records = raw["totalRows"], raw["records"]
    if total > MAX_CASES_PER_DIRECTIVE:
        raise ValueError(f"proceduri pentru {celex}: {total}; filtrul legalBasis a fost probabil ignorat")
    if len(records) != total:
        raise ValueError(f"paginare: înregistrări primite: {len(records)} din {total}")


# Deciziile se clasifică după formularea engleză, care este stabilă; se afișează cea românească.
# Ordinea contează: câștigă primul tipar care se potrivește. Verificat la 2026-10-07 pe fiecare decizie din
# registru (25.837 de proceduri, 31 de formulări, până la cele de dinainte de Lisabona, "ex Art. 226/228 EC").
BACK = "back"  # o sesizare retrasă sau amânată: înapoi la stadiul de dinaintea Curții
KEEP = "keep"  # nicio schimbare de stadiu
_STAGE_PATTERNS = [
    (re.compile(r"clos", re.I), Stage.case_closed),
    # O parte a acțiunii retrasă, sau Comisia care schimbă sancțiunea pe care o cere Curții: procedura
    # rămâne unde este, în fața Curții (art. 258/260 alin. (3)) sau în procedura de sancționare
    # (art. 260 alin. (2)).
    (re.compile(r"partial withdrawal|modified financial sanction", re.I), KEEP),
    # O sesizare retrasă sau amânată nu a ajuns niciodată la Curte: lasă stadiul unde era.
    (re.compile(r"withdrawal from the court|deferral", re.I), BACK),
    # Art. 260 alin. (2) TFUE, înainte de 2009 art. 228 CE: procedura pentru neexecutarea unei hotărâri.
    (re.compile(r"Art\. 260(\(2\))? TFEU|Art\. 260\(2\)|Art\. 228 EC", re.I), Stage.fines),
    (re.compile(r"referral|court", re.I), Stage.referred),
    (re.compile(r"reasoned opinion", re.I), Stage.reasoned_opinion),
    (re.compile(r"formal notice", re.I), Stage.formal_notice),
]

CASE_KINDS = {
    "Non-communication of transposition measures for directives": CaseKind.non_communication,
    "Non-conformity of transposition for directives": CaseKind.non_conformity,
    "Bad application of directives": CaseKind.bad_application,
    "Bad application of regulations, Treaties and decisions": CaseKind.other_law,
}


def classify(decision_type_en: str) -> Stage | str:
    """Stadiul în care o decizie mută procedura, sau BACK / KEEP."""
    for pattern, stage in _STAGE_PATTERNS:
        if pattern.search(decision_type_en):
            return stage
    raise ValueError(f"tip de decizie a Comisiei necunoscut: {decision_type_en!r}")


def case_kind(case_type_en: str) -> CaseKind:
    if case_type_en not in CASE_KINDS:
        raise ValueError(f"tip de procedură a Comisiei necunoscut: {case_type_en!r}")
    return CASE_KINDS[case_type_en]


def _date(s: str) -> date:
    return datetime.strptime(s, "%d/%m/%Y").date()


def check_cases(raw_ro: dict, raw_en: dict, celex: str) -> None:
    """Tot ce verifică și construirea la procedurile unui act, îndată după preluare."""
    check_response(raw_ro, celex)
    check_response(raw_en, celex)
    parse_cases(raw_ro, raw_en)


def parse_cases(raw_ro: dict, raw_en: dict) -> list[Case]:
    en_by_number = {r["infringementNumber"]: r for r in raw_en["records"]}
    cases = []
    for r in raw_ro["records"]:
        number = r["infringementNumber"]
        en = en_by_number.get(number)
        if en is None or len(en["decisions"]) != len(r["decisions"]):
            raise ValueError(f"cauza {number}: răspunsurile RO și EN nu concordă")
        if r["memberState"] in FORMER_MEMBERS:
            continue
        if r["memberState"] not in BY_THEMIS_RO:
            raise ValueError(f"nume de stat membru necunoscut în Themis: {r['memberState']!r}")

        pairs = list(zip(r["decisions"], en["decisions"], strict=True))
        for d_ro, d_en in pairs:
            if d_ro["decisionDate"] != d_en["decisionDate"]:
                raise ValueError(f"cauza {number}: datele deciziilor diferă între răspunsurile RO și EN")
        pairs.sort(key=lambda p: _date(p[0]["decisionDate"]))  # stabilă: ordinea din aceeași zi rămâne

        decisions, current, before_court = [], Stage.formal_notice, Stage.formal_notice
        for d_ro, d_en in pairs:
            stage = classify(d_en["decisionType"])
            # Unele retrageri încheie o procedură în care Curtea nu a fost niciodată sesizată: nu retrag
            # nicio sesizare.
            back = stage == BACK and current in (Stage.referred, Stage.fines)
            if stage == KEEP:
                stage = current
            elif stage == BACK:  # sesizare retrasă sau amânată: înapoi unde se afla procedura
                # O sesizare în temeiul art. 260 alin. (2), retrasă, rămâne la `fines`, stadiul scrisorii
                # în temeiul art. 260.
                stage = before_court if current == Stage.referred else current
            if stage == Stage.referred and current != Stage.referred:
                before_court = current
            current = stage
            decisions.append(
                Decision(
                    date=_date(d_ro["decisionDate"]),
                    stage=stage,
                    # Comisia nu traduce fiecare tip de decizie; se arată formularea ei în engleză.
                    label_ro=d_ro["decisionType"] or f"{d_en['decisionType']} (formularea Comisiei, în engleză)",
                    type_en=d_en["decisionType"],
                    memo_url=press_url(d_ro.get("memoURL") or d_ro.get("pressReleaseURL")),
                    court_case=d_en.get("normalCuriaReference") or None,
                    court_url=d_en.get("normalCuriaReferenceURL") or None,
                    withdraws_referral=back,
                )
            )
        cases.append(
            Case(
                number=number,
                country=BY_THEMIS_RO[r["memberState"]].code,
                title=r["title"],
                active=_yes(r["activeInfringementCase"]),
                kind=case_kind(en["caseType"]),
                kind_ro=r["caseType"] or en["caseType"],
                lead_dg_ro=r.get("leadDg") or None,
                decisions=decisions,
            )
        )
    return cases


def _yes(value: str) -> bool:
    if value not in ("Da", "Nu"):
        raise ValueError(f"valoare da/nu neașteptată: {value!r}")
    return value == "Da"
