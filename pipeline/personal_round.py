"""Runda secțiunii „Ce înseamnă pentru tine” (pipeline/personal.py): scriitorul din agenti.toml scrie, din aceeași sursă EUR-Lex ca
rezumatul de pe pagină, ce înseamnă actul pentru un om, la persoana a doua, sau răspunde că nu e cazul; recenzenții
activi din agenti.toml verifică fiecare afirmație față de aceeași sursă, ca la rezumate (pipeline/summarize.py).

    uv run python -m pipeline.personal_round --data <ramura data>/data CELEX... [--write]

Actele se dau mereu pe nume. scripts/rezumate_local.sh dă, după runda de rezumate, actele al căror rezumat tocmai a
fost aprobat (deci secțiunea se scrie numai pentru actele rezumate de acum încolo), iar cu `--tine CELEX…` actele
mai vechi alese de proprietar (decizia lui din 2026-12-04: cele existente nu se rescriu în bloc). Rezumatul fiecărui
act se citește din content/ (cel pe care îl va arăta pagina, chiar dacă rularea zilnică nu l-a preluat încă), iar
actul însuși din data/processed/. Se rulează de mână, pe calculatorul proprietarului; rularea zilnică nu cheamă
niciodată un model.

Cu `--write`, decizia scriitorului (e cazul sau nu) merge și la recenzenți, pentru filtrul „Te privesc direct”
(pipeline/cetateni.py, content/cetateni.yaml), chiar dacă textul a fost respins.
"""

import argparse
import json
import os
import re
import tempfile
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import httpx

from pipeline import cetateni_round, content, lsu, personal, summarize
from pipeline.summarize import Act, Agent, Source, SourceError

NOT_APPLICABLE = "nu_e_cazul"
CELEX = r"[0-9A-Z()]+"
FIRST = {"sinteza": re.compile(rf"https://eur-lex\.europa\.eu/legal-content/RO/LSU/\?uri=CELEX:({CELEX})"),
         "text": re.compile(rf"https://eur-lex\.europa\.eu/legal-content/RO/TXT/\?uri=CELEX:({CELEX})")}


def summaries() -> dict[str, dict]:
    """Rezumatele din content/, cum le încarcă rularea (pagina are aceeași amprentă), după CELEX."""
    out = {}
    for path in summarize.FILES.values():
        out |= {c: s.model_dump(mode="json") for c, s in content.load_auto_summaries(path).items()}
    return out


def fresh(before: Path) -> list[str]:
    """Actele al căror rezumat din content/ e nou sau altul (text, surse) față de copiile din `before` (fișierele de
    rezumate de dinaintea rundei, cu aceleași nume)."""
    old = {}
    for path in summarize.FILES.values():
        if not (b := before / path.name).is_file():  # o copie lipsă ar face eligibil orice rezumat
            raise ValueError(f"--fresh-from: lipsește {b}")
        old |= {c: personal.summary_key(s.model_dump(mode="json")) for c, s in content.load_auto_summaries(b).items()}
    return sorted(c for c, s in summaries().items() if old.get(c) != personal.summary_key(s))


def processed(data: Path, written: dict[str, dict] | None = None) -> dict[str, tuple[Act, dict | None]]:
    """Actele urmărite cu rezumatul lor din content/ (sau None), după CELEX."""
    written = summaries() if written is None else written
    out = {}
    for p in sorted((data / "processed").glob("3*.json")):
        d = json.loads(p.read_text())["directive"]
        out[d["celex"]] = (Act(d["celex"], "directive", f"Directiva {d['number']}", d["title_ro"]), written.get(d["celex"]))
    for p in sorted((data / "processed" / "regulations").glob("*.json")):
        r = json.loads(p.read_text())["regulation"]
        out[r["celex"]] = (Act(r["celex"], "regulation", r["official_ro"], r["title_ro"]), written.get(r["celex"]))
    return out


def material(act: Act, summary: dict, data: Path, client: httpx.Client | None) -> Source:
    """Sursa rezumatului de pe pagină: prima lui sursă (sinteza EUR-Lex în română sau textul românesc al actului), cu
    actele de modificare pe care le citează în plus. Orice altă sursă (textul englezesc, alt act, o adresă
    nerecunoscută) face actul neîncercat, ca materialul să fie exact cel citat pe pagină."""
    first, *more = summary["sources"]
    basis = next((b for b, rx in FIRST.items() if (m := rx.fullmatch(str(first["url"]))) and m[1] == act.celex), None)
    if basis is None:
        raise SourceError(f"sursa rezumatului nu este sinteza sau textul românesc al actului: {first['url']}")
    amending = []
    for s in more:
        m = FIRST["text"].fullmatch(str(s["url"]))
        if not m:
            raise SourceError(f"o sursă a rezumatului nu este textul românesc al unui act: {s['url']}")
        amending.append(m[1])
    if basis == "sinteza":
        if client is not None and not lsu.archived(act.celex):
            try:
                lsu.fetch_missing(client, [act.celex])
            except (httpx.HTTPError, ValueError) as e:
                raise SourceError(f"Cellar nu a răspuns pentru sinteză: {e}") from e
        if not (parts := lsu.archived(act.celex)):
            raise SourceError("sinteza din care a fost scris rezumatul nu este arhivată")
        text = "\n\n".join(lsu.text(p) for p in parts)
    else:
        path = data / "raw" / "texts" / f"{act.celex}.ron.xhtml.gz"
        if not path.exists():
            raise SourceError("textul românesc al actului nu este arhivat")
        text = lsu.text(path)
    src = Source(basis, text, first["label"], str(first["url"]), writer="tine_scriitor.md",
                 reviewer="tine_recenzent.md", reviser="tine_revizie.md")
    return summarize.with_amendments(src, data, amending) if amending else src


@dataclass
class Outcome:
    act: Act
    summary: dict
    result: summarize.Result | None = None  # textul, cu verdictele recenzenților
    reason: str | None = None  # „nu e cazul”, cu motivul scriitorului


def run_one(act: Act, summary: dict, src: Source, writer: Agent, reviewers: list[Agent]) -> Outcome:
    out = Outcome(act, summary)
    try:
        draft = summarize.ask(writer, summarize.writer_prompt(act, src))
    except summarize.AgentError as e:
        out.result = summarize.Result(act, src, error=str(e))
        return out
    if (flag := draft.get(NOT_APPLICABLE)) is not None and flag is not False:  # `is`: 0 nu e false aici
        motiv = draft.get("motiv")
        reason = " ".join(motiv.split()) if isinstance(motiv, str) else ""
        if draft[NOT_APPLICABLE] is True and reason and "text" not in draft:
            out.reason = reason
        else:  # un răspuns amestecat sau fără motiv nu hotărăște nimic: actul rămâne de reluat
            out.result = summarize.Result(act, src, error=f"răspuns „nu e cazul” invalid: {json.dumps(draft, ensure_ascii=False)[:300]}")
        return out
    out.result = summarize.review(act, src, writer, reviewers, draft=draft)
    return out


def entry(o: Outcome, today: date, reviewers: list[Agent]) -> dict:
    base = {"celex": o.act.celex}
    if o.reason is not None:
        return {**base, "applies": False, "reason": o.reason, "checked": today.isoformat(),
                "summary": personal.summary_key(o.summary)}
    r = o.result
    return {**base, "text": r.text, "checked": today.isoformat(), "reviewers": [a.name for a in reviewers],
            "sources": [{"label": r.source.label, "url": r.source.url},
                        *({"label": label, "url": url} for label, url, _ in r.source.amendments)],
            "summary": personal.summary_key(o.summary)}


def write(done: list[Outcome], today: date, reviewers: list[Agent], path: Path = personal.FILE) -> list[str]:
    """Înlocuiește intrările acestor acte dintr-o singură mișcare: o copie alături, verificată, pusă în locul fișierului.
    O intrare pe care personal.load ar refuza-o este lăsată deoparte (întoarsă, pentru raport), nu le strică pe celelalte."""
    refused = []
    good = []
    for o in done:
        if o.reason is None and not personal.well_formed(o.result.text):
            refused.append(f"{o.act.celex}: forma textului")
            continue
        try:
            personal.load_entries([entry(o, today, reviewers)], "intrarea nouă")
        except ValueError as e:
            refused.append(f"{o.act.celex}: {e}")
            continue
        good.append(o)
    if not good:
        return refused
    fd, name = tempfile.mkstemp(prefix=".personal-", suffix=".yaml", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(path.read_text() if path.exists() else "")
        summarize.remove(tmp, {o.act.celex for o in good})
        summarize.insert(tmp, [entry(o, today, reviewers) for o in good])
        personal.load(tmp)  # un fișier care nu s-ar încărca nu înlocuiește unul bun
        tmp.chmod(0o644)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return refused


def decision(o: Outcome) -> dict | None:
    """Decizia scriitorului pentru filtrul „Te privesc direct” (pipeline/cetateni.py), păstrată și când textul a fost
    respins: „nu e cazul” = nu; un text scris = da. O eroare (oricând în rundă) nu hotărăște nimic. Motivul unui text
    respins nu este textul: afirmațiile lui nu au trecut de recenzenți."""
    if o.reason is not None:
        return {"te_priveste": False, "motiv": o.reason}
    r = o.result
    if r is None or r.error or not r.text:
        return None
    if r.accepted:
        return {"te_priveste": True, "motiv": f"Secțiunea „Ce înseamnă pentru tine” aprobată pentru act: {r.text}"}
    return {"te_priveste": True, "motiv": "Scriitorul a hotărât că actul îl privește direct pe cititor și a scris "
                                          "secțiunea „Ce înseamnă pentru tine”; textul ei nu a fost aprobat."}


def classify(outcomes: list[Outcome], writer: Agent, reviewers: list[Agent], report: Path) -> None:
    """Recenzenții verifică decizia scriitorului (decizia proprietarului din 2026-12-06): numai ce aprobă toți intră în
    content/cetateni.yaml; restul rămâne neclasificat, listat în raport."""
    given = {o.act.celex: d for o in outcomes if (d := decision(o)) is not None}
    if not given:
        return
    todo = [cetateni_round.Item(o.act.celex, o.act.kind, o.act.official_ro, o.act.title_ro,
                                " ".join(o.summary["text"].split())) for o in outcomes if o.act.celex in given]
    lines = []
    disputed = report.with_suffix(".cetateni.jsonl")
    try:
        totals = cetateni_round.classify(todo, writer, reviewers, given, writer.name, raport=disputed, log=lines.append)
    except Exception as e:  # noqa: BLE001 — filtrul nu strică runda „pentru tine”, scrisă deja
        with report.open("a") as f:
            f.write(f"\n\n## Filtrul „Te privesc direct” (content/cetateni.yaml)\n\nNescris: {type(e).__name__}: {e}\n")
        return
    with report.open("a") as f:
        f.write("\n\n## Filtrul „Te privesc direct” (content/cetateni.yaml)\n\n"
                f"Decizii aprobate de recenzenți: {totals['da']} da, {totals['nu']} nu; în dezacord: "
                f"{totals['dezacord']}; cu eroare: {totals['erori']}"
                + (f" (detalii: `{disputed}`)" if totals["dezacord"] or totals["erori"] else "") + ".\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m pipeline.personal_round")
    ap.add_argument("celex", nargs="*")
    ap.add_argument("--fresh-from", type=Path, help="actele al căror rezumat s-a schimbat față de copiile din acest folder")
    ap.add_argument("--data", type=Path, default=summarize.ROOT / "data")
    ap.add_argument("--agents", type=Path, default=summarize.PROMPTS / "agenti.toml")
    ap.add_argument("--report", type=Path, default=summarize.ROOT / "data" / "review" / "pentru-tine.md")
    ap.add_argument("--write", action="store_true", help="scrie rezultatul în content/personal.yaml")
    ap.add_argument("--offline", action="store_true", help="fără Cellar: numai sintezele deja arhivate")
    ap.add_argument("--show", action="store_true", help="arată doar materialul, fără modele")
    ap.add_argument("--max-source", type=int, default=summarize.MAX_SOURCE)
    ap.add_argument("--timeout", type=int, default=summarize.TIMEOUT, help="secunde pentru o cerere")
    args = ap.parse_args(argv)
    if args.max_source <= 0 or args.timeout <= 0:
        ap.error("--max-source și --timeout trebuie să fie pozitive")
    if bool(args.celex) == bool(args.fresh_from):
        ap.error("dă fie CELEX-urile, fie --fresh-from")
    acts = processed(args.data)
    celexes = list(dict.fromkeys(args.celex or fresh(args.fresh_from)))
    if not celexes:
        print("niciun act de făcut")
        return 0
    if missing := [c for c in celexes if c not in acts]:
        ap.error(f"nu sunt acte urmărite: {', '.join(missing)}")
    summarize.USAGE.reset()
    writer, reviewers = summarize.load_agents(args.agents)
    summarize.check_prompts("tine_scriitor.md", "tine_revizie.md", "tine_recenzent.md")
    writer = replace(writer, timeout=args.timeout)
    reviewers = [replace(r, timeout=args.timeout) for r in reviewers]
    outcomes, skipped = [], []
    with httpx.Client() as client:
        for celex in celexes:
            act, summary = acts[celex]
            if summary is None:
                skipped.append((act, "actul nu are rezumat"))
                continue
            try:
                src = material(act, summary, args.data, None if args.offline else client)
            except SourceError as e:
                skipped.append((act, str(e)))
                continue
            if (size := len(summarize.material(act, src))) > args.max_source:
                skipped.append((act, f"sursa are {size:,} caractere (limita: {args.max_source:,})"))
                continue
            if args.show:
                print(f"# {celex}\n\n{summarize.material(act, src)}\n")
                continue
            print(f"{celex}: scriitorul și recenzenții lucrează...", flush=True)
            o = run_one(act, summary, src, writer, reviewers)
            state = ("nu e cazul" if o.reason is not None else "aprobat" if o.result.accepted
                     else "eroare" if o.result.error else "neaprobat")
            print(f"{celex}: {state}", flush=True)
            outcomes.append(o)
    for act, why in skipped:
        print(f"{act.celex}: neîncercat: {why}")
    if args.show:
        return 0
    today = date.today()
    results = [o.result for o in outcomes if o.result is not None]
    rep = summarize.report(results, skipped, today).replace("# Runda de rezumate", "# Secțiunile „Ce înseamnă pentru tine”", 1)
    na = [o for o in outcomes if o.reason is not None]
    if na:
        rep += "\n\n## Nu e cazul (după scriitor)\n\n" + "\n".join(f"- {o.act.celex} ({o.act.official_ro}): {o.reason}" for o in na)
    retry = [o.act.celex for o in outcomes if o.result is not None and not o.result.accepted]
    retry += [a.celex for a, _ in skipped]
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(rep)  # raportul întâi: o scriere refuzată nu pierde runda
    try:  # „Consum” rămâne ultima secțiune și dacă scrierea ridică o excepție
        if args.write and (refused := write([o for o in outcomes if o.reason is not None or o.result.accepted], today, reviewers)):
            retry += [r.split(":", 1)[0] for r in refused]
            with args.report.open("a") as f:
                f.write("\n\n## Nescrise în content/personal.yaml\n\n" + "\n".join(f"- {r}" for r in refused) + "\n")
        if retry:
            with args.report.open("a") as f:
                f.write("\n\n## De reluat\n\nNeaprobate, cu eroare, neîncercate sau nescrise; runda obișnuită nu le mai reia. "
                        "După ce rezumatul lor e pe `main` (`--tine` citește rezumatele de acolo): "
                        f"`scripts/rezumate_local.sh --tine {' '.join(dict.fromkeys(retry))}`\n")
        if args.write:  # după scrierea secțiunilor: o eroare a filtrului nu le pierde
            classify(outcomes, writer, reviewers, args.report)
    finally:
        summarize.USAGE.append_to(args.report)
    ok = sum(1 for o in outcomes if o.result is not None and o.result.accepted)
    print(f"aprobate: {ok}; nu e cazul: {len(na)}; din {len(outcomes)}; raportul: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
