"""Procedurile României deschise la 31 decembrie în fiecare an (D-025), refăcute din istoricul deciziilor fiecărei
proceduri din registru, nu din stadiul ei de azi.

O procedură este deschisă din ziua primei decizii (inclusiv) până în ziua clasării (exclusiv). Câteva proceduri sunt
închise în registru fără o decizie de clasare: ele se încheie în ziua ultimei decizii, retragerea acțiunii de la Curte.
O decizie de după clasare redeschide procedura; nu s-a întâmplat niciodată la 2026-12-17, deci ajunge și în raportul
rulării. Anul în curs stă separat, la ziua preluării, și nu intră în serie până nu se încheie."""

from dataclasses import dataclass
from datetime import date

from .models import Case, CaseKind, SeriesCheck, SeriesNote, Stage, StateRecord
from .themis import PUBLIC_CASE, PUBLIC_STATE

WITHDRAWN = "Withdrawal from the Court"


@dataclass(frozen=True)
class Span:
    """Un interval în care procedura este deschisă: [start, end)."""
    start: date
    end: date | None


def is_withdrawal(case: Case) -> bool:
    """Închisă în registru fără decizie de clasare, după o retragere de la Curte."""
    return (not case.active and case.decisions[-1].type_en.startswith(WITHDRAWN)
            and all(d.stage != Stage.case_closed for d in case.decisions))


def spans(case: Case, day: date) -> tuple[list[Span], list[str]]:
    """Intervalele unei proceduri până la `day` și ce trebuie verificat de un om în istoricul ei."""
    # În aceeași zi, clasarea vine ultima: registrul dă numai ziua. Când istoricul continuă însă după ea, ordinea
    # schimbă rezultatul: procedura se numără ca redeschisă din ziua aceea, iar raportul rulării o spune.
    decisions = sorted(case.decisions, key=lambda d: (d.date, d.stage == Stage.case_closed))
    out: list[Span] = []
    problems = []
    start = None
    for d in decisions:
        if d.date > day:  # intervalul rămâne deschis la zilele de dinaintea ei, deci și la cea a preluării
            problems.append(f"{case.number}: decizie cu o dată de după preluare, {d.date}")
        if d.stage == Stage.case_closed:
            if start is None and out:
                problems.append(f"{case.number}: încă o clasare, din {d.date}, după cea din {out[-1].end}")
                continue
            out.append(Span(start or d.date, d.date))
            start = None
            goes_on = case.active or any(x.date > d.date for x in decisions)
            if goes_on and any(x.date == d.date and x.stage != Stage.case_closed for x in decisions):
                problems.append(f"{case.number}: clasare și altă decizie în aceeași zi, {d.date}; procedura se numără ca redeschisă atunci")
                start = d.date
        elif start is None:
            if out:
                problems.append(f"{case.number}: decizie din {d.date} după clasarea din {out[-1].end}; procedura se numără ca redeschisă")
            start = d.date
    if start is not None and not case.active:
        last = decisions[-1]
        if not last.type_en.startswith(WITHDRAWN):
            problems.append(f"{case.number}: închisă în registru, fără clasare sau retragere; se numără ca închisă la ultima "
                            f"decizie, {last.date}")
        out.append(Span(start, last.date))
    elif start is not None:
        out.append(Span(start, None))
    elif case.active and decisions:
        problems.append(f"{case.number}: deschisă în registru, dar ultima decizie este o clasare; se numără ca deschisă numai la {day}")
        out.append(Span(day, None))
    return out, problems


def _open(items: list[Span], day: date) -> bool:
    return any(s.start <= day and (s.end is None or s.end > day) for s in items)


def _as_described(note: SeriesNote, case: Case, items: list[Span]) -> bool:
    """Explicația ține numai cât timp istoricul procedurii numite este cel pe care îl descrie: zilele și felul deciziilor."""
    return (items == [Span(note.first, note.closed)]
            and {d.stage for d in case.decisions if d.date == note.first} == {note.first_stage}
            and any(d.date == note.closed and d.stage == Stage.case_closed for d in case.decisions))


def series(record: StateRecord, check: SeriesCheck | None = None) -> dict | None:
    """Seria, sau None când registrul nu are nicio procedură cu prima decizie într-un an încheiat. `years`: câte un reper
    pentru fiecare an încheiat; `now`: anul în curs, la ziua preluării. `diffs`: anii în care graficul Comisiei arată alt
    număr; `unchecked`: anii încheiați pe care comparația nu îi are încă."""
    day = record.retrieved
    problems: list[str] = []
    by_case: list[tuple[Case, list[Span]]] = []
    for x in record.cases:
        items, odd = spans(x.case, day)
        problems += odd
        if items:
            by_case.append((x.case, items))
    first = min((items[0].start.year for _, items in by_case), default=day.year)
    histories = {c.number: (c, items) for c, items in by_case}

    def point(year: int) -> dict:
        at = min(date(year, 12, 31), day)
        live = [c for c, items in by_case if _open(items, at)]
        return {
            "year": year, "day": at, "n": len(live),
            "opened": sum(items[0].start.year == year and items[0].start <= day for _, items in by_case),
            "closed": sum(s.end is not None and s.end.year == year and s.end <= day for _, items in by_case for s in items),
            "non_communication": sum(c.kind == CaseKind.non_communication for c in live),
            "eu": check.years.get(year) if check else None,
        }

    # Preluat chiar la 31 decembrie, anul nu s-a încheiat încă: rămâne provizoriu până a doua zi.
    years = [point(y) for y in range(first, day.year)]
    if not years:
        return None
    now = point(day.year)
    now["eu"] = None  # comparația se face numai pe ani încheiați
    diffs = [p for p in years if p["eu"] and p["eu"][0] != p["n"]]
    notes = []
    for p in diffs:
        e = check.explained.get(p["year"])
        holds = e and p["n"] - p["eu"][0] == e.extra and e.case in histories and _as_described(e, *histories[e.case])
        p["explained"] = e if holds else None
        notes += [e] if holds else []
    # Inițiate și închise în an, acolo unde graficul Comisiei are alt număr.
    flows = [{"year": p["year"], "kind": key, "n": p[key], "eu": p["eu"][i],
              "explained": p[key] - p["eu"][i] == sum(e.extra for e in notes if getattr(e, at).year == p["year"])}
             for p in years if p["eu"] for i, key, at in ((1, "opened", "first"), (2, "closed", "closed")) if p[key] != p["eu"][i]]
    withdrawn = [c for c, _ in by_case if is_withdrawal(c)]
    unclosed = [c for c, _ in by_case if not c.active and all(d.stage != Stage.case_closed for d in c.decisions)]
    accession = None
    if first == 2007:
        mine = [(c, items) for c, items in by_case if items[0].start.year == 2007]
        accession = {"n": len(mine), "non_communication": sum(c.kind == CaseKind.non_communication for c, _ in mine),
                     "closed": sum(not _open(items, date(2007, 12, 31)) for _, items in mine)}
        if min(accession.values()) < 2:  # textul e scris la plural, pentru un an încheiat de mult (195, 186, 161)
            accession = None
    return {
        "retrieved": day, "first": first, "last": years[-1]["year"], "years": years, "now": now, "problems": problems,
        "diffs": diffs, "flows": flows, "check": check, "unchecked": [p["year"] for p in years if not p["eu"]] if check else [],
        "state_url": PUBLIC_STATE.format(code=record.country), "case_url": lambda number: PUBLIC_CASE.format(number=number),
        "n_unclosed": len(unclosed), "all_withdrawn": len(withdrawn) == len(unclosed), "accession": accession,
    }


def report_lines(s: dict | None) -> list[str]:
    """Ce spune raportul rulării despre serie: istoricul neobișnuit și diferențele neexplicate față de Comisie."""
    if not s:
        return []
    out = [f"seria pe ani: {p}" for p in s["problems"]]
    out += [f"seria pe ani: la 31 decembrie {p['year']}, {p['n']} din registru, {p['eu'][0]} în graficul Comisiei; diferență "
            "nouă, de verificat (content/serie_comisie.yaml)" for p in s["diffs"] if not p["explained"]]
    out += [f"seria pe ani: {'inițiate' if f['kind'] == 'opened' else 'închise'} în {f['year']}, {f['n']} din registru, {f['eu']} în "
            "graficul Comisiei; diferență nouă, de verificat (content/serie_comisie.yaml)" for f in s["flows"] if not f["explained"]]
    out += [f"seria pe ani: {y} nu este încă în content/serie_comisie.yaml" for y in s["unchecked"]]
    return out


# --- Graficul ---------------------------------------------------------------------------------------------------------

STEPS = (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000)


def chart(s: dict, w: int, h: int, left: int, right: int, top: int, bottom: int, gap: int, fill: int, values: bool = False) -> dict:
    """Geometria barelor, pentru un SVG fără script. Axa pornește de la zero. `gap`: lățimea minimă dintre două etichete
    obligatorii (primul an, ultimul, cei cu o diferență, cel mai mare), `fill`: dintre ele și celelalte, în unitățile SVG. `values`: și celelalte etichete au valoarea
    (planșa). O bară fără etichetă își păstrează semnul diferenței, iar un an cu zero, cifra, fiindcă nu are bară."""
    pts = s["years"]
    peak = max(p["n"] for p in pts)
    step = next((x for x in STEPS if peak <= 4 * x), STEPS[-1])
    limit = step * max(1, -(-peak // step))
    width, height = w - left - right, h - top - bottom
    col = width / len(pts)
    y = lambda n: round(h - bottom - height * n / limit, 2)
    marked = {p["year"] for p in s["diffs"]}
    must = [s["last"], s["first"], *sorted(marked), next(p["year"] for p in pts if p["n"] == peak)]
    chosen: list[int] = []
    for group, distance in ((must, gap), ([p["year"] for p in pts], fill)):
        for year in group:
            if year not in chosen and all(abs(year - c) * col >= distance for c in chosen):
                chosen.append(year)
    every = values or len(chosen) == len(pts)

    def text(p: dict) -> str:
        shown = p["year"] in chosen and (every or p["year"] in must[:1] + must[2:])
        return (str(p["n"]) if shown or p["n"] == 0 else "") + ("†" if p["year"] in marked else "")

    bars = [{"x": round(left + col * i + col * .15, 2), "w": round(col * .7, 2), "y": y(p["n"]), "h": round(h - bottom - y(p["n"]), 2),
             "mid": round(left + col * (i + .5), 2), "year": p["year"], "n": p["n"], "mark": p["year"] in marked,
             "label": p["year"] in chosen, "text": text(p)} for i, p in enumerate(pts)]
    return {"w": w, "h": h, "left": left, "end": w - right, "top": top, "base": h - bottom, "bars": bars,
            "ticks": [{"n": n, "y": y(n)} for n in range(0, limit + 1, step)]}
