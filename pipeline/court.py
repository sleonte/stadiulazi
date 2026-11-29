"""Ce a decis Curtea de Justiție într-o cauză cu care a sesizat-o Comisia: din Cellar, niciodată
din InfoCuria.

Registrul Comisiei se oprește la sesizare ("Sesizarea Curții", cu numărul cauzei de la Curte, de ex.
C-109/22). Cellar ține deciziile Curții ca opere cu un număr CELEX construit din acel număr al cauzei:
6 + an + tip + număr, de ex. 62022CJ0109. Verificat la 2026-10-07 pe cauzele României:
- CJ: o hotărâre (C-301/17, C-549/18, C-109/22). Dispozitivul ei ("Pentru aceste motive, Curtea
  ... declară și hotărăște: 1) ... 2) ...") spune cine a câștigat și ce sume trebuie să plătească
  statul.
- CO: o ordonanță publicată.
- CB: comunicarea unei decizii nepublicate, de obicei o ordonanță de radiere a cauzei din registru
  ("Președintele Curții a dispus radierea cauzei", C-116/18, C-455/22), după ce statul s-a conformat
  și Comisia și-a retras acțiunea.
- încă nimic: nicio decizie publicată (C-389/26, sesizare din 30.01.2026).

InfoCuria (curia.europa.eu) este o aplicație JavaScript peste un API de căutare nedocumentat; filtrul
ei după numărul cauzei n-a întors nimic în nicio formă încercată la 2026-10-07, așa că se trimite la
ea, nu se folosește.

Cităm Curtea cuvânt cu cuvânt și adăugăm doar etichetele pe care le susține o formulă fixă din
dispozitiv ("nu și-a îndeplinit obligațiile", "respinge acțiunea", "radierea cauzei").
"""

import gzip
import re
from datetime import date
from html import unescape
from pathlib import Path

import httpx

from . import cellar
from .models import CourtRuling, Sanction, Source

CASE_NUMBER = re.compile(r"\bC-(\d{1,4})/(\d{2})\b", re.I)
KINDS = {"CJ": "judgment", "CO": "order", "CB": "order"}  # preferate în această ordine


def case_year(yy: str) -> int:
    return (1900 if int(yy) >= 50 else 2000) + int(yy)  # numerele Curții de Justiție încep în 1953


def candidates(case_number: str) -> list[str]:
    """Numerele CELEX pe care le poate avea decizia Curții într-o cauză: 'C-109/22' -> 62022CJ0109, ..."""
    m = CASE_NUMBER.search(case_number.replace("‑", "-"))
    if not m:
        return []
    number, year = int(m.group(1)), case_year(m.group(2))
    return [f"6{year}{t}{number:04d}" for t in KINDS]


def query(celexes: list[str]) -> str:
    values = " ".join(f'"{c}"^^<http://www.w3.org/2001/XMLSchema#string>' for c in celexes)
    return f"""PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
SELECT DISTINCT ?celex ?date ?ecli WHERE {{
  VALUES ?celex {{ {values} }}
  ?w cdm:resource_legal_id_celex ?celex ;
     cdm:work_date_document ?date .
  OPTIONAL {{ ?w cdm:case-law_ecli ?ecli }}
}}"""


def parse(raw: dict) -> dict[str, dict]:
    """{celex: {"date": date, "ecli": str | None}} din răspunsul în bloc."""
    out: dict[str, dict] = {}
    for b in raw["results"]["bindings"]:
        celex = b["celex"]["value"]
        d = date.fromisoformat(b["date"]["value"][:10])
        prev = out.get(celex)
        if prev is None or d > prev["date"]:
            out[celex] = {"date": d, "ecli": b.get("ecli", {}).get("value")}
    return out


def decision_for(case_number: str, found: dict[str, dict]) -> str | None:
    """CELEX-ul deciziei Curții în cauză: o hotărâre, dacă există, altfel o ordonanță."""
    return next((c for c in candidates(case_number) if c in found), None)


TEXT_URL = "https://publications.europa.eu/resource/celex/{celex}"


def fetch_missing(client: httpx.Client, folder: Path, celexes: list[str]) -> list[str]:
    """Arhivează o singură dată textul românesc al fiecărei decizii. Hotărârile de dinainte de circa 2019
    nu au XHTML în Cellar, doar HTML-ul mai vechi al Curții (C-301/17, verificat la 2026-10-07): cerut
    în al doilea rând."""
    folder.mkdir(parents=True, exist_ok=True)
    fetched = []
    for celex in celexes:
        target = folder / f"{celex}.ron.xhtml.gz"
        if target.exists():
            continue
        for accept in ("application/xhtml+xml", "text/html"):
            r = cellar.request(
                client, "GET", TEXT_URL.format(celex=celex), headers={"Accept": accept, "Accept-Language": "ron"},
                follow_redirects=True, timeout=180,
            )
            if r.status_code == 200 and b"<html" in r.content[:3000].lower():
                target.write_bytes(gzip.compress(r.content))
                fetched.append(celex)
                break
        else:
            print(f"{celex}: Cellar nu are textul românesc al deciziei Curții; rezultatul nu este citat")
    return fetched


def text(folder: Path, celex: str) -> str | None:
    """Textul românesc arhivat, ca text simplu, sau None."""
    p = folder / f"{celex}.ron.xhtml.gz"
    if not p.exists():
        return None
    html = gzip.decompress(p.read_bytes()).decode("utf-8", "replace")
    plain = unescape(re.sub(r"<[^>]+>", " ", html)).replace("‑", "-").replace(" ", " ")
    # HTML-ul mai vechi al Curții pune spații în jurul cratimelor ("nu și - a îndeplinit",
    # "valorilor - limită"), iar marcajul scos lasă spații în paranteze și înaintea virgulelor
    # ("( C-301/17 , EU:C:2018:846 )").
    plain = re.sub(r"(?<=\w) - (?=\w)", "-", " ".join(plain.split()))
    return re.sub(r"\s+([,;)])", r"\1", re.sub(r"\(\s+", "(", plain))


_OPERATIVE = re.compile(r"Pentru aceste motive,(.{0,200}?(?:hotărăște|dispune|decide)\s*:)(.*)", re.S)
_END = re.compile(r"\s(?:Semnături|Pronunțată astfel|Luxemburg, \d|\(\s*\*\s*1\s*\)|\[Semnături\])")
_POINT = re.compile(r"(?:^|\s)(\d{1,2})\)\s")
_STRUCK_OFF = re.compile(r"(?:Președintele|Curtea)\b[^.()]*a dispus radierea cauzei\.")


def operative_part(plain: str) -> list[str]:
    """Punctele numerotate ale dispozitivului, cuvânt cu cuvânt: ["Prin neluarea măsurilor ...", ...]."""
    m = _OPERATIVE.search(plain)
    if not m:
        struck = _STRUCK_OFF.search(plain)
        return [struck.group(0).strip()] if struck else []
    body = _END.split(m.group(2), maxsplit=1)[0]
    # Numele judecătorilor urmează după ultimul punct din dispozitiv, fără semne de punctuație: se taie
    # la ultimul punct (semnul de punctuație).
    body = body[: body.rfind(".") + 1] if "." in body else body
    pieces = _POINT.split(body)
    if len(pieces) < 3:
        return [body.strip()] if body.strip() else []
    return [pieces[i + 1].strip() for i in range(1, len(pieces) - 1, 2)]


def outcome(points: list[str]) -> str | None:
    """O etichetă numai acolo unde o susține o formulă fixă din dispozitiv."""
    joined = " ".join(points).lower()
    if "radierea cauzei" in joined:
        return "Cauza a fost radiată din registrul Curții, fără hotărâre"
    if "nu și-a îndeplinit obligațiile" in joined:
        return "Curtea a constatat că statul nu și-a îndeplinit obligațiile"
    if "respinge acțiunea" in joined:
        return "Curtea a respins acțiunea Comisiei"
    return None


def sanctions(points: list[str]) -> list[str]:
    """Punctele care obligă statul să plătească o sumă forfetară sau o penalitate (nu cheltuielile de
    judecată). Suma o extrage parse_sanctions, care oprește rularea când un punct nu numește niciuna."""
    return [p for p in points if re.search(r"\bplat", p, re.I) and re.search(r"forfetar|penalit", p, re.I)]


_AMOUNT = re.compile(r"(\d[\d\s.\u202f\u00a0]*)\s*(?:de\s+)?euro\b")
_UNIT = re.compile(r"euro\s+pe\s+(.+?)\s+și\s+pe\s+zi\b")
_UNTIL = re.compile(r"\bpână la (.+?)\.?$")


def parse_sanctions(points: list[str], judgment: date) -> list[Sanction]:
    """Cifrele din punctele care dispun o plată: felul, suma, pe zi și pe ce, de când și până la ce.
    Un punct care nu numește o sumă oprește rularea: pagina ar arăta o sumă pe care nu o poate arăta."""
    out = []
    for p in sanctions(points):
        m = _AMOUNT.search(p)
        if not m:
            raise ValueError(f"un punct din dispozitiv dispune o plată, dar nu numește nicio sumă: {p[:90]}")
        penalty = re.search(r"penalit", p, re.I) is not None
        unit, until = _UNIT.search(p), _UNTIL.search(p)
        out.append(Sanction(
            kind="penalty" if penalty else "lump_sum",
            amount_eur=int(re.sub(r"\D", "", m.group(1))),
            per="day" if penalty and re.search(r"\bpe zi\b", p) else None,
            unit_ro=unit.group(1) if penalty and unit else None,
            from_date=judgment if penalty else None,
            until_ro=until.group(1).replace("cea a executării complete", "executarea completă") if penalty and until else None,
            text_ro=p,
        ))
    return out


def ruling(case_number: str, found: dict[str, dict], folder: Path, day: date) -> CourtRuling | None:
    celex = decision_for(case_number, found)
    if celex is None:
        return None
    points = operative_part(text(folder, celex) or "")
    meta = found[celex]
    return CourtRuling(
        celex=celex,
        kind=KINDS[celex[5:7]],
        date=meta["date"],
        ecli=meta["ecli"],
        outcome_ro=outcome(points),
        operative_ro=points,
        sanctions_ro=sanctions(points),
        sanctions=parse_sanctions(points, meta["date"]),
        sources=[Source(
            label=f"EUR-Lex, {'hotărârea' if celex[5:7] == 'CJ' else 'decizia'} Curții de Justiție în cauza {case_number}",
            url=f"https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:{celex}",
            retrieved=day,
        )],
    )
