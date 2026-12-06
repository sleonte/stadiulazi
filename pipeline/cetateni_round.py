"""Runda clasificării pentru filtrul „Te privesc direct” (pipeline/cetateni.py): scriitorul din agenti.toml hotărăște,
pentru câte un lot de acte, din titlul și rezumatul de pe pagină, dacă fiecare îl privește direct pe un om; recenzenții
activi verifică fiecare decizie. O decizie intră în content/cetateni.yaml numai cu acordul tuturor recenzenților; după
o obiecție, scriitorul o mai judecă o dată, iar recenzenții o reverifică. Ce rămâne în dezacord nu se scrie (actul
rămâne neclasificat și nu apare în filtru) și se listează în raport.

    uv run python -m pipeline.cetateni_round --data <ramura data>/data [--lot 20] [--paralel 2] [--limit N] [CELEX...]

Fără CELEX, clasifică regulamentele urmărite care au rezumat și nu sunt încă în content/cetateni.yaml. Directivele nu se
clasifică aici: decizia lor vine din runda „Ce înseamnă pentru tine” (pipeline/personal_round.py, sau --din-personal
pentru deciziile scrise deja în content/personal.yaml).
Se rulează de mână, pe calculatorul proprietarului; rularea zilnică nu cheamă niciodată un model.
"""

import argparse
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

from pipeline import cetateni, personal, summarize
from pipeline.summarize import Agent, AgentError


@dataclass
class Item:
    celex: str
    kind: str  # "directive" | "regulation"
    official: str
    title: str
    summary: str


def summaries() -> dict[str, str]:
    """Textul rezumatului de pe pagină, după CELEX, din ambele fișiere (și cele citite de un om)."""
    out = {}
    for path in summarize.FILES.values():
        for e in yaml.safe_load(path.read_text()) or []:
            out[e["celex"]] = " ".join(str(e["text"]).split())
    return out


def items(data: Path) -> list[Item]:
    texts = summaries()
    out = []
    for p in sorted((data / "processed").glob("3*.json")):
        d = json.loads(p.read_text())["directive"]
        if d["celex"] in texts:
            out.append(Item(d["celex"], "directive", f"Directiva {d['number']}", d["title_ro"], texts[d["celex"]]))
    for p in sorted((data / "processed" / "regulations").glob("*.json")):
        r = json.loads(p.read_text())["regulation"]
        if r["celex"] in texts:
            out.append(Item(r["celex"], "regulation", r["official_ro"], r["title_ro"], texts[r["celex"]]))
    return out


def material(batch: list[Item]) -> str:
    return "\n\n".join(f"### {i.celex}\n\n{i.official}: {i.title}\n\nRezumat: {i.summary}" for i in batch)


def decisions(answer: dict, batch: list[Item], key: str) -> dict[str, dict]:
    """Intrările răspunsului, după CELEX; AgentError dacă lipsește un act, apare unul străin sau o valoare nu e bool."""
    rows = answer.get("acte")
    if not isinstance(rows, list):
        raise AgentError("răspunsul nu are lista „acte”")
    out = {}
    for r in rows:
        if (not isinstance(r, dict) or not isinstance(r.get(key), bool) or not isinstance(r.get("motiv"), str)
                or not r["motiv"].strip()):
            raise AgentError(f"intrare greșită: {str(r)[:200]}")
        celex = str(r.get("celex"))
        if celex in out:  # două verdicte pentru același act: niciunul nu contează
            raise AgentError(f"actul {celex} apare de două ori în răspuns")
        out[celex] = {key: r[key], "motiv": " ".join(r["motiv"].split())}
    if set(out) != {i.celex for i in batch}:
        raise AgentError(f"actele din răspuns nu sunt cele din lot: {sorted(set(out) ^ {i.celex for i in batch})}")
    return out


def ask(agent: Agent, prompt: str, batch: list[Item], key: str) -> dict[str, dict]:
    """Două încercări în total, fie că eșuează CLI-ul, fie că răspunsul nu are forma cerută."""
    for attempt in range(2):
        try:
            return decisions(summarize.ask(agent, prompt, tries=1), batch, key)
        except AgentError:
            if attempt:
                raise
    raise AssertionError("unreachable")


def writer_view(batch: list[Item], decided: dict[str, dict]) -> str:
    return "\n\n".join(f"### {i.celex}\n\n{i.official}: {i.title}\n\nRezumat: {i.summary}\n\n"
                       f"Decizia scriitorului: te_priveste = {json.dumps(decided[i.celex]['te_priveste'])}. "
                       f"Motivul: {decided[i.celex]['motiv']}" for i in batch)


def review(reviewers: list[Agent], batch: list[Item], decided: dict[str, dict]) -> dict[str, dict[str, dict]]:
    """Verdictul fiecărui recenzent, după numele lui, apoi după CELEX."""
    text = f"{summarize.prompt('cetateni_recenzent.md')}\n\n## Actele și deciziile de verificat\n\n{writer_view(batch, decided)}"
    with ThreadPoolExecutor(len(reviewers)) as pool:
        verdicts = list(pool.map(lambda r: ask(r, text, batch, "de_acord"), reviewers))
    return {r.name: v for r, v in zip(reviewers, verdicts)}


def run_batch(batch: list[Item], writer: Agent, reviewers: list[Agent],
              given: dict[str, dict] | None = None) -> tuple[dict[str, dict], dict[str, dict]]:
    """(acceptate, în dezacord), după CELEX. `given`: deciziile scriitorului luate deja în altă rundă (runda „pentru
    tine”, pipeline/personal_round.py), care se verifică fără să i se mai ceară scriitorului o primă decizie."""
    decided = given if given is not None else ask(
        writer, f"{summarize.prompt('cetateni_scriitor.md')}\n\n## Actele\n\n{material(batch)}", batch, "te_priveste")
    verdicts = review(reviewers, batch, decided)
    agreed = {i.celex for i in batch if all(v[i.celex]["de_acord"] for v in verdicts.values())}
    accepted = {c: decided[c] for c in agreed}
    rest = [i for i in batch if i.celex not in agreed]
    if not rest:
        return accepted, {}
    objections = {i.celex: [{"recenzent": n, "motiv": v[i.celex]["motiv"]} for n, (_, v) in
                            enumerate(verdicts.items(), 1) if not v[i.celex]["de_acord"]] for i in rest}
    text = (f"{summarize.prompt('cetateni_scriitor.md')}\n\n## Actele\n\n{writer_view(rest, decided)}\n\n"
            f"## Obiecțiile recenzenților\n\n{json.dumps(objections, ensure_ascii=False, indent=1)}\n\n"
            f"{summarize.prompt('cetateni_revizie.md')}")
    redecided = ask(writer, text, rest, "te_priveste")
    verdicts2 = review(reviewers, rest, redecided)
    disputed = {}
    for i in rest:
        if all(v[i.celex]["de_acord"] for v in verdicts2.values()):
            accepted[i.celex] = {**redecided[i.celex], "rejudecat": True}
        else:
            disputed[i.celex] = {"scriitor": redecided[i.celex],
                                 "recenzenti": {n: v[i.celex] for n, v in verdicts2.items()}}
    return accepted, disputed


def classify(todo: list[Item], writer: Agent, reviewers: list[Agent], given: dict[str, dict] | None = None,
             given_by: str | None = None, lot: int = 20, paralel: int = 2, raport: Path | None = None, path: Path | None = None,
             log=print) -> dict[str, int]:
    """Clasifică (sau, cu `given`, verifică deciziile date) pe loturi și scrie în `path` ce au aprobat toți
    recenzenții. Un lot eșuat nu le oprește pe celelalte: actele lui rămân neclasificate (o intrare veche rămâne,
    fiindcă nu s-a hotărât nimic nou). Un act care se încheie în dezacord își pierde intrarea veche: decizia de acum a
    scriitorului nu mai are acordul recenzenților. `raport` se golește la început, ca să arate numai runda de acum.
    `given_by`: cine a luat deciziile din `given` (scriitorul activ le-a luat numai dacă le-a rejudecat aici)."""
    if given is not None and not given_by:
        raise ValueError("deciziile date au nevoie de autorul lor (given_by)")
    names = [r.name.strip() for r in reviewers]
    if len(names) < 2 or "" in names or len({n.casefold() for n in names}) != len(names):
        raise ValueError("trebuie cel puțin doi recenzenți, cu nume diferite")
    if raport:
        raport.write_text("")
    batches = [todo[k:k + lot] for k in range(0, len(todo), lot)]
    log(f"de clasificat: {len(todo)} acte, {len(batches)} loturi")
    lock = threading.Lock()
    today = date.today()
    totals = {"da": 0, "nu": 0, "dezacord": 0, "erori": 0}

    def one(n_batch: tuple[int, list[Item]]) -> None:
        n, batch = n_batch
        try:
            accepted, disputed = run_batch(batch, writer, reviewers,
                                           None if given is None else {i.celex: given[i.celex] for i in batch})
        except Exception as e:  # noqa: BLE001 — un lot eșuat nu oprește celelalte loturi
            accepted, disputed = {}, {i.celex: {"eroare": f"{type(e).__name__}: {e}"[:300]} for i in batch}
        with lock:
            cetateni.add([{"celex": c, "te_priveste": d["te_priveste"], "motiv": d["motiv"], "checked": today,
                           "writer": writer.name if given is None or d.get("rejudecat") else given_by,
                           "reviewers": list(names)} for c, d in accepted.items()], path,
                         remove={c for c, d in disputed.items() if "eroare" not in d})
            for d in accepted.values():
                totals["da" if d["te_priveste"] else "nu"] += 1
            for c, d in disputed.items():
                totals["erori" if "eroare" in d else "dezacord"] += 1
                if raport:
                    with raport.open("a") as f:
                        f.write(json.dumps({"celex": c, **d}, ensure_ascii=False) + "\n")
                else:
                    log(f"  {c}: " + (d["eroare"] if "eroare" in d else "; ".join(
                        f"{n}: {v['motiv']}" for n, v in d["recenzenti"].items() if not v["de_acord"])))
            log(f"lotul {n}/{len(batches)}: {sum(d['te_priveste'] for d in accepted.values())} da, "
                f"{sum(not d['te_priveste'] for d in accepted.values())} nu, {len(disputed)} neclasificate")

    with ThreadPoolExecutor(max(1, paralel)) as pool:
        list(pool.map(one, enumerate(batches, 1)))
    return totals


def from_personal(entries: dict[str, dict]) -> dict[str, dict]:
    """Decizia scriitorului din content/personal.yaml: textul aprobat înseamnă „da” (motivul este textul), „nu e
    cazul” înseamnă „nu” (motivul scriitorului)."""
    out = {}
    for celex, e in entries.items():
        if e.get("applies", True) is False:
            out[celex] = {"te_priveste": False, "motiv": " ".join(e["reason"].split())}
        elif e.get("text"):
            out[celex] = {"te_priveste": True, "motiv": "Secțiunea „Ce înseamnă pentru tine” scrisă pentru act: "
                                                        + " ".join(e["text"].split())}
    return out


PERSONAL = "runda „Ce înseamnă pentru tine” (content/personal.yaml)"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--lot", type=int, default=20)
    ap.add_argument("--paralel", type=int, default=2)
    ap.add_argument("--limit", type=int, help="cel mult atâtea acte")
    ap.add_argument("--raport", type=Path, help="fișierul JSON Lines cu deciziile în dezacord și erorile")
    ap.add_argument("--tip", choices=["directive", "regulation"], help="numai directivele sau numai regulamentele")
    ap.add_argument("--din-personal", action="store_true",
                    help="numai actele din content/personal.yaml: recenzenții verifică decizia scriitorului de acolo")
    ap.add_argument("celex", nargs="*")
    args = ap.parse_args(argv)
    if args.lot <= 0 or (args.limit is not None and args.limit < 0):
        ap.error("--lot trebuie să fie pozitiv, iar --limit nenegativ")

    writer, reviewers = summarize.load_agents()
    summarize.check_prompts("cetateni_scriitor.md", "cetateni_recenzent.md", "cetateni_revizie.md")
    given = from_personal(personal.load()) if args.din_personal else None
    done = cetateni.load()
    todo = [i for i in items(args.data)
            if ((i.celex in args.celex) if args.celex else (i.celex not in done))
            and (given is None or i.celex in given) and (not args.tip or i.kind == args.tip)
            # Directivele se clasifică numai prin runda „pentru tine” (decizia proprietarului din 2026-12-06).
            and (given is not None or i.kind == "regulation")]
    if args.celex and (missing := sorted(set(args.celex) - {i.celex for i in todo})):
        print(f"fără rezumat, neurmărite sau în afara selecției: {', '.join(missing)}", file=sys.stderr)
        return 2
    todo.sort(key=lambda i: i.kind != "directive")
    todo = todo[:args.limit] if args.limit is not None else todo
    totals = classify(todo, writer, reviewers, given, PERSONAL if args.din_personal else None, args.lot, args.paralel, args.raport,
                      log=lambda m: print(m, flush=True))
    print(f"gata: {totals['da']} da, {totals['nu']} nu, {totals['dezacord']} în dezacord, {totals['erori']} erori")
    return 0


if __name__ == "__main__":
    sys.exit(main())
