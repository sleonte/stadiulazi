"""Runda de rezumate: scrie rezumatele în limbaj simplu ale actelor urmărite care nu au încă unul și le pune
în content/summaries.yaml (directive) sau content/regulation_summaries.yaml (regulamente).

Un model scrie rezumatul numai din sursă (sinteza oficială EUR-Lex în română, altfel textul românesc al
actului), iar modelele-recenzent active din agenti.toml verifică independent fiecare afirmație față de aceeași
sursă. Un rezumat intră numai dacă toți recenzenții activi îl aprobă; altfel scriitorul are o singură rundă de corectură, cu obiecțiile lor,
și o a doua verificare. Ce nu trece rămâne doar în raport, pentru proprietar (decizia lui din 2026-12-01:
Opus 5.5 scrie; Fable 5.2, GPT-6.2 Astra și Gemini 4 Carbon verifică; Gemini este scos temporar din
2026-12-01). Recenzenții nu văd verdictele
celorlalți, nici notele scriitorului despre de unde vine fiecare afirmație.

Instrucțiunile agenților sunt în pipeline/prompts/ (scriitor.md, scriitor_revizie.md, recenzent.md), iar
comenzile care îi pornesc în pipeline/prompts/agenti.toml. Se rulează de mână, pe calculatorul proprietarului,
prin scripts/rezumate_local.sh; rularea zilnică nu cheamă niciodată un model.

    uv run python -m pipeline.summarize --check              # o cerere de probă către fiecare agent
    uv run python -m pipeline.summarize --data <folder>      # runda, pe datele din <folder> (processed/, raw/texts/)
"""

import argparse
import json
import re
import subprocess  # noqa: S404  # pornește CLI-urile agenților, din comenzile fixe din agenti.toml
import sys
import tempfile
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

import httpx
import yaml
from pydantic import ValidationError

from . import lsu
from .models import Summary

ROOT = Path(__file__).resolve().parent.parent
PROMPTS = Path(__file__).resolve().parent / "prompts"
CONTENT = ROOT / "content"
FILES = {"directive": CONTENT / "summaries.yaml", "regulation": CONTENT / "regulation_summaries.yaml"}
TIMEOUT = 900  # secunde pentru o cerere (implicit; --timeout îl schimbă pentru o rundă)
MAX_SOURCE = 400_000  # caractere; o sursă mai lungă nu se trimite (raportul o listează); --max-source o ridică
VERDICTS = {"sustinuta", "imprecisa", "nesustinuta", "contrazisa"}


class AgentError(Exception):
    pass


class SourceError(Exception):
    pass


MAX_ARG = 900_000  # octeți: un prompt dat ca argument trebuie să încapă în ARG_MAX (1.048.576 pe macOS)


@dataclass
class Agent:
    name: str
    command: list[str]
    prompt_as_arg: bool = False  # promptul se adaugă la sfârșitul comenzii, nu pe stdin (agy -p nu citește stdin)
    timeout: int = TIMEOUT  # secunde pentru o cerere


def load_agents(path: Path = PROMPTS / "agenti.toml", include_disabled: bool = False) -> tuple[Agent, list[Agent]]:
    """Scriitorul și recenzenții activi (cei fără `enabled = false`)."""
    raw = tomllib.loads(path.read_text())
    def agent(a: dict) -> Agent:
        return Agent(a["name"], list(a["command"]), a.get("prompt") == "arg")
    writer = agent(raw["writer"])
    reviewers = [agent(r) for r in raw["reviewers"] if include_disabled or r.get("enabled", True)]
    names = {r.name.strip() for r in reviewers}
    if len(names) != len(reviewers) or "" in names or len(reviewers) < 2:
        # content.load_auto_summaries respinge un rezumat automat cu mai puțin de doi recenzenți: aici, înainte de generare.
        raise ValueError(f"{path.name}: trebuie cel puțin doi recenzenți activi, cu nume diferite")
    return writer, reviewers


def parse_json(out: str) -> dict:
    """Obiectul JSON din răspunsul unui agent: tot răspunsul, altfel cel dintre prima „{” și ultima „}”
    (unele CLI-uri înconjoară răspunsul cu ```json sau cu un rând de stare)."""
    out = out.strip()
    for candidate in (out, out[out.find("{"): out.rfind("}") + 1]):
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    raise AgentError(f"răspunsul nu este un obiect JSON: {out[:300]!r}")


def ask(agent: Agent, prompt: str, tries: int = 2) -> dict:
    """Răspunsul agentului; o cerere care eșuează (un cod de ieșire, un răspuns fără JSON) se mai încearcă
    o dată, ca o eroare de moment să nu piardă un act întreg."""
    for attempt in range(tries):
        try:
            return _ask_once(agent, prompt)
        except AgentError:
            if attempt == tries - 1:
                raise
    raise AssertionError("unreachable")


def _ask_once(agent: Agent, prompt: str) -> dict:
    if agent.prompt_as_arg:
        if len(prompt.encode()) > MAX_ARG:
            raise AgentError(f"{agent.name}: cererea are {len(prompt.encode()):,} octeți, prea mult pentru un argument")
        command, stdin = [*agent.command, prompt], ""
    else:
        command, stdin = agent.command, prompt
    with tempfile.TemporaryDirectory() as empty:  # agentul nu pornește în repo
        try:
            done = subprocess.run(command, input=stdin, capture_output=True, text=True,  # noqa: S603
                                  timeout=agent.timeout, cwd=empty, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise AgentError(f"{agent.name}: {e}") from e
    if done.returncode != 0:
        said = (done.stderr.strip() or done.stdout.strip())[-300:]
        raise AgentError(f"{agent.name}: codul {done.returncode}: {said}")
    try:
        return parse_json(done.stdout)
    except AgentError as e:
        raise AgentError(f"{agent.name}: {e}") from e


# --- Ce este de rezumat ---------------------------------------------------------------------------------

@dataclass
class Act:
    celex: str
    kind: str  # "directive" | "regulation"
    official_ro: str  # "Directiva 2023/2225", "Regulamentul delegat (UE) 2026/1841"
    title_ro: str


def genitive(official: str) -> str:
    for nom, gen in (("Regulamentul", "Regulamentului"), ("Directiva", "Directivei")):
        if official.startswith(nom):
            return gen + official[len(nom):]
    return official


def written(kind: str) -> set[str]:
    """Actele care au deja un rezumat, automat sau citit de un om (`reviewed: om`)."""
    return {s["celex"] for s in yaml.safe_load(FILES[kind].read_text()) or []}


def queue(data: Path, redo: list[str] | None = None) -> list[Act]:
    """Actele urmărite (data/processed/ al ultimei rulări zilnice) fără rezumat, directivele întâi; cu
    `redo`, numai aceste acte, chiar dacă au deja un rezumat automat (cel citit de un om nu se rescrie)."""
    acts = []
    have = written("directive")
    for p in sorted((data / "processed").glob("3*.json")):
        d = json.loads(p.read_text())["directive"]
        if (d["celex"] in redo) if redo else (d["celex"] not in have):
            acts.append(Act(d["celex"], "directive", f"Directiva {d['number']}", d["title_ro"]))
    have = written("regulation")
    for p in sorted((data / "processed" / "regulations").glob("*.json")):
        r = json.loads(p.read_text())["regulation"]
        if (r["celex"] in redo) if redo else (r["celex"] not in have):
            acts.append(Act(r["celex"], "regulation", r["official_ro"], r["title_ro"]))
    if redo:
        human = {e["celex"] for f in FILES.values() for e in yaml.safe_load(f.read_text()) or []
                 if e.get("reviewed") == "om"}
        if bad := sorted(set(redo) & human):
            raise ValueError(f"rezumatul citit de un om nu se rescrie automat: {', '.join(bad)}")
        if missing := sorted(set(redo) - {a.celex for a in acts}):
            raise ValueError(f"nu sunt acte urmărite: {', '.join(missing)}")
    return acts


@dataclass
class Source:
    basis: str  # "sinteza" | "text" | "romania" (pipeline/impact.py)
    text: str
    label: str
    url: str
    amendments: list[tuple[str, str, str]] = field(default_factory=list)  # (eticheta, adresa, textul)
    writer: str = "scriitor.md"  # instrucțiunile scriitorului (pipeline/prompts/)
    reviewer: str = "recenzent.md"
    reviser: str = "scriitor_revizie.md"  # instrucțiunile rundei de corectură


def amending_label(celex: str) -> str:
    """32026L0470 -> „EUR-Lex, textul Directivei 2026/470”."""
    kind = {"L": "Directivei", "R": "Regulamentului"}.get(celex[5], "actului")
    return f"EUR-Lex, textul {kind} {celex[1:5]}/{int(celex[6:])}"


def with_amendments(src: Source, data: Path, celexes: list[str]) -> Source:
    """Adaugă la sursă textul românesc al actelor care au modificat actul de după sursă (o sinteză EUR-Lex
    nu este rescrisă când actul se modifică)."""
    for c in celexes:
        path = data / "raw" / "texts" / f"{c}.ron.xhtml.gz"
        if not path.exists():
            raise SourceError(f"textul actului de modificare {c} nu este arhivat")
        src.amendments.append((amending_label(c), f"https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:{c}",
                               lsu.text(path)))
    return src


def source(act: Act, data: Path, client: httpx.Client | None) -> Source | None:
    """Sinteza oficială EUR-Lex în română, unde există (preluată acum, dacă nu e arhivată), altfel textul
    românesc al actului, arhivat de rularea zilnică. Când Cellar nu răspunde, actul nu se încearcă: textul
    ar înlocui pe tăcute o sinteză care poate exista."""
    if client is not None:
        try:
            lsu.fetch_missing(client, [act.celex])
        except (httpx.HTTPError, ValueError) as e:
            raise SourceError(f"Cellar nu a răspuns pentru sinteză: {e}") from e
    if parts := lsu.archived(act.celex):
        return Source("sinteza", "\n\n".join(lsu.text(p) for p in parts),
                      f"EUR-Lex, sinteza oficială a {genitive(act.official_ro)}", lsu.url(act.celex))
    path = data / "raw" / "texts" / f"{act.celex}.ron.xhtml.gz"
    if path.exists():
        return Source("text", lsu.text(path), f"EUR-Lex, textul {genitive(act.official_ro)}",
                      f"https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:{act.celex}")
    return None


# --- Runda --------------------------------------------------------------------------------------------

def prompt(name: str) -> str:
    return (PROMPTS / name).read_text().strip()


AMENDED = ("Actul a fost modificat după sursa de mai sus, prin actele de modificare de mai jos. Rezumatul descrie "
           "actul așa cum este după modificare: unde un act de modificare schimbă o regulă din sursă (un prag, "
           "un termen, cine are o obligație), contează regula modificată, iar cea veche nu se mai menționează.")


def material(act: Act, src: Source) -> str:
    what = {"sinteza": "sinteza oficială EUR-Lex", "romania": "datele oficiale despre act și despre România"}.get(
        src.basis, "textul actului")
    out = f"## Actul\n\n{act.official_ro}: {act.title_ro}\n\n## Sursa ({what})\n\n{src.text}"
    if src.amendments:
        out += f"\n\n## Modificări\n\n{AMENDED}"
        out += "".join(f"\n\n## Act de modificare ({label})\n\n{text}" for label, _, text in src.amendments)
    return out


def writer_prompt(act: Act, src: Source) -> str:
    return f"{prompt(src.writer)}\n\n{material(act, src)}"


def revision_prompt(act: Act, src: Source, text: str, objections: list[dict]) -> str:
    return (f"{writer_prompt(act, src)}\n\n## Rezumatul tău\n\n{text}\n\n## Obiecțiile recenzenților\n\n"
            f"{json.dumps(objections, ensure_ascii=False, indent=1)}\n\n{prompt(src.reviser)}")


def reviewer_prompt(act: Act, src: Source, text: str) -> str:
    return f"{prompt(src.reviewer)}\n\n## Rezumatul de verificat\n\n{text}\n\n{material(act, src)}"


def passes(verdict: dict) -> bool:
    """Un recenzent aprobă numai când spune `pass` și fiecare afirmație a lui este susținută, fără obiecție
    de ansamblu: un `pass` care contrazice propriile verdicte nu contează."""
    claims = verdict.get("claims") or []
    return (verdict.get("pass") is True and bool(claims)
            and all(c.get("verdict") == "sustinuta" for c in claims)
            and not str(verdict.get("overall_objection") or "").strip())


def objections(verdicts: dict[str, dict]) -> list[dict]:
    out = []
    for n, v in enumerate(verdicts.values(), 1):
        for c in v.get("claims") or []:
            if c.get("verdict") != "sustinuta":
                out.append({"recenzent": n, **{k: c.get(k, "") for k in ("text", "verdict", "quote", "reason")}})
        if overall := str(v.get("overall_objection") or "").strip():
            out.append({"recenzent": n, "obiectie_de_ansamblu": overall})
        if not v.get("claims"):
            out.append({"recenzent": n, "obiectie_de_ansamblu": "nicio afirmație verificată"})
    return out


def shape_problem(text: str) -> str | None:
    """Ce validează pipeline-ul pentru orice text nou al unui model (rezumat, paragraful despre România, secțiunea
    pentru cititor: 2-5 fraze, models.SENTENCES), înainte să-l vadă recenzenții."""
    try:
        Summary(text=text, checked=date.today(),
                sources=[{"label": "x", "url": "https://eur-lex.europa.eu/", "retrieved": date.today()}])
    except ValidationError as e:
        return "; ".join(err["msg"] for err in e.errors())
    return None


@dataclass
class Result:
    act: Act
    source: Source | None = None
    text: str | None = None
    claims: list = field(default_factory=list)
    rounds: list[dict] = field(default_factory=list)  # {text, verdicts: {recenzent: verdict}}
    accepted: bool = False
    error: str | None = None


def reshape(act: Act, src: Source, writer: Agent, draft: dict) -> dict:
    """Un rezumat care nu are forma cerută (2-5 fraze) se întoarce o dată la scriitor înainte să-l vadă
    recenzenții; corectura de formă nu consumă runda de corectură pe fond."""
    text = " ".join(str(draft.get("text") or "").split())
    if problem := shape_problem(text):
        return ask(writer, revision_prompt(act, src, text, [{"obiectie_de_ansamblu": problem}]))
    return draft


def review(act: Act, src: Source, writer: Agent, reviewers: list[Agent], draft: dict | None = None) -> Result:
    """`draft`: prima variantă a scriitorului, dacă a fost deja cerută (pipeline/personal_round.py o citește întâi,
    fiindcă scriitorul poate răspunde că secțiunea nu e cazul)."""
    res = Result(act, src)
    try:
        draft = draft if draft is not None else ask(writer, writer_prompt(act, src))
        for attempt in (1, 2):
            draft = reshape(act, src, writer, draft)
            text = " ".join(str(draft.get("text") or "").split())
            res.text, res.claims = text, draft.get("claims") or []
            if problem := shape_problem(text):
                verdicts = {"pipeline": {"claims": [], "overall_objection": problem, "pass": False}}
            else:
                with ThreadPoolExecutor(len(reviewers)) as pool:
                    answers = list(pool.map(lambda r: ask(r, reviewer_prompt(act, src, text)), reviewers))
                verdicts = {r.name: a for r, a in zip(reviewers, answers, strict=True)}
            res.rounds.append({"text": text, "verdicts": verdicts})
            if "pipeline" not in verdicts and all(passes(v) for v in verdicts.values()):
                res.accepted = True
                return res
            if attempt == 1:
                draft = ask(writer, revision_prompt(act, src, text, objections(verdicts)))
                if not str(draft.get("text") or "").strip():  # scriitorul renunță la corectură: nu se mai cere nimic
                    res.text, res.error = "", "scriitorul a renunțat la text la corectură"
                    return res
    except AgentError as e:
        res.error = str(e)
    except (AttributeError, KeyError, TypeError, ValueError) as e:  # un răspuns JSON valid, dar cu altă formă
        res.error = f"răspuns cu formă neașteptată: {type(e).__name__}: {e}"
    return res


# --- Rezultatul ---------------------------------------------------------------------------------------

def entry(res: Result, today: date, reviewers: list[Agent]) -> dict:
    return {"celex": res.act.celex, "basis": res.source.basis, "text": res.text, "checked": today.isoformat(),
            "reviewers": [r.name for r in reviewers],
            "sources": [{"label": res.source.label, "url": res.source.url},
                        *({"label": label, "url": url} for label, url, _ in res.source.amendments)]}


def remove(path: Path, celexes: set[str]) -> None:
    """Scoate intrările acestor acte (rândul „- celex:” și tot ce ține de el, până la următoarea intrare
    sau următorul comentariu de la începutul rândului)."""
    out, skipping = [], False
    for line in path.read_text().splitlines(keepends=True):
        if line.startswith("- ") or line.startswith("#"):
            skipping = line.startswith("- celex: ") and line[9:].strip().strip("'\"") in celexes
        if not skipping:
            out.append(line)
    path.write_text("".join(out))


def insert(path: Path, entries: list[dict]) -> None:
    """Adaugă intrările în fișier, la locul lor după CELEX, fără să atingă restul textului (comentariile
    și formatarea intrărilor existente rămân cum sunt)."""
    lines = path.read_text().splitlines(keepends=True)
    for e in sorted(entries, key=lambda e: e["celex"]):
        block = yaml.safe_dump([e], allow_unicode=True, sort_keys=False, width=120).splitlines(keepends=True)
        at = next((i for i, line in enumerate(lines)
                   if line.startswith("- celex: ") and line[9:].strip().strip("'\"") > e["celex"]), len(lines))
        if at == len(lines) and lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines[at:at] = block
    path.write_text("".join(lines))


def report(results: list[Result], skipped: list[tuple[Act, str]], today: date) -> str:
    ok = [r for r in results if r.accepted]
    out = [f"# Runda de rezumate, {today.isoformat()}", "",
           f"Aprobate de toți recenzenții: {len(ok)}. Neaprobate: {len(results) - len(ok)}. "
           f"Fără sursă sau prea lungi: {len(skipped)}.", ""]
    for r in results:
        state = "aprobat" if r.accepted else ("eroare" if r.error else "neaprobat")
        out += [f"## {r.act.celex} ({r.act.official_ro}): {state}", ""]
        if r.error:
            out += [f"Eroare: {r.error}", ""]
        for n, rnd in enumerate(r.rounds, 1):
            out += [f"Runda {n}: {rnd['text']}", ""]
            for name, v in rnd["verdicts"].items():
                if not isinstance(v, dict) or not isinstance(v.get("claims") or [], list):
                    out.append(f"- {name}: răspuns cu formă neașteptată: {str(v)[:300]}")
                    continue
                bad = [c for c in v.get("claims") or [] if not isinstance(c, dict) or c.get("verdict") != "sustinuta"]
                bad = [c if isinstance(c, dict) else {"verdict": "?", "text": str(c)} for c in bad]
                try:
                    verdict = "aprobă" if passes(v) else "nu aprobă"
                except (AttributeError, TypeError):
                    verdict = "răspuns cu formă neașteptată"
                line = f"- {name}: {verdict}"
                if overall := str(v.get("overall_objection") or "").strip():
                    line += f"; de ansamblu: {overall}"
                out.append(line)
                out += [f"  - {c.get('verdict')}: {c.get('text')} ({c.get('reason', '')})" for c in bad]
            out.append("")
        if r.claims:
            out += ["Notele scriitorului (afirmație, citat):", ""]
            out += [f"- {c.get('claim')}: „{c.get('quote')}”" for c in r.claims if isinstance(c, dict)]
            out.append("")
    if skipped:
        out += ["## Neîncercate", ""] + [f"- {a.celex} ({a.official_ro}): {why}" for a, why in skipped] + [""]
    return "\n".join(out)


def check(writer: Agent, reviewers: list[Agent]) -> bool:
    good = True
    for a in [writer, *reviewers]:
        try:
            answer = ask(a, 'Răspunde numai cu obiectul JSON {"ok": true}, fără alt text.')
            print(f"{a.name}: {'răspunde' if answer.get('ok') is True else f'răspuns neașteptat: {answer}'}")
            good &= answer.get("ok") is True
        except AgentError as e:
            print(f"eroare: {e}")
            good = False
    return good


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m pipeline.summarize")
    ap.add_argument("--data", type=Path, default=ROOT / "data", help="folderul cu processed/ și raw/texts/")
    ap.add_argument("--agents", type=Path, default=PROMPTS / "agenti.toml")
    ap.add_argument("--report", type=Path, default=ROOT / "data" / "review" / "rezumate.md")
    ap.add_argument("--limit", type=int, default=None, help="cel mult atâtea acte")
    ap.add_argument("--only", nargs="*", default=None, help="numai aceste CELEX-uri")
    ap.add_argument("--list", action="store_true", help="arată doar ce este de rezumat")
    ap.add_argument("--check", action="store_true", help="o cerere de probă către fiecare agent")
    ap.add_argument("--offline", action="store_true", help="fără Cellar: numai sintezele deja arhivate")
    ap.add_argument("--redo", nargs="+", default=None, help="rescrie rezumatul automat al acestor CELEX-uri")
    ap.add_argument("--amended-by", nargs="+", default=[], help="cu --redo: actele care le-au modificat")
    ap.add_argument("--max-source", type=int, default=MAX_SOURCE,
                    help=f"cel mult atâtea caractere de sursă (implicit {MAX_SOURCE:,}); o limită mai mare cere un "
                         "context pe măsură la fiecare agent")
    ap.add_argument("--timeout", type=int, default=TIMEOUT, help=f"secunde pentru o cerere (implicit {TIMEOUT})")
    args = ap.parse_args(argv)
    if args.amended_by and not args.redo:
        ap.error("--amended-by merge numai cu --redo")
    if args.max_source <= 0 or args.timeout <= 0:
        ap.error("--max-source și --timeout trebuie să fie pozitive")

    writer, reviewers = load_agents(args.agents)
    writer = replace(writer, timeout=args.timeout)
    reviewers = [replace(r, timeout=args.timeout) for r in reviewers]
    if args.check:
        return 0 if check(writer, reviewers) else 1
    acts = [a for a in queue(args.data, args.redo) if args.only is None or a.celex in args.only][:args.limit]
    print(f"de rezumat: {len(acts)}" + "".join(f"\n  {a.celex} {a.official_ro}" for a in acts))
    if args.list or not acts:
        return 0

    today = date.today()
    results, skipped = [], []
    with httpx.Client() as client:
        for act in acts:
            try:
                src = source(act, args.data, None if args.offline else client)
                if src is not None and args.amended_by:
                    src = with_amendments(src, args.data, args.amended_by)
            except SourceError as e:
                skipped.append((act, str(e)))
                continue
            if src is None:
                skipped.append((act, "nicio sinteză în română și niciun text românesc arhivat"))
            elif (size := len(material(act, src))) > args.max_source:
                skipped.append((act, f"sursa are {size:,} caractere (limita: {args.max_source:,})"))
            else:
                print(f"{act.celex}: scriitorul și recenzenții lucrează ({src.basis})...", flush=True)
                results.append(r := review(act, src, writer, reviewers))
                print(f"{act.celex}: {'aprobat' if r.accepted else r.error or 'neaprobat'}", flush=True)

    for kind, path in FILES.items():
        if new := [entry(r, today, reviewers) for r in results if r.accepted and r.act.kind == kind]:
            remove(path, {e["celex"] for e in new})  # cu --redo, rezumatul vechi lasă locul celui nou
            insert(path, new)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(report(results, skipped, today))
    print(f"aprobate: {sum(r.accepted for r in results)} din {len(results)}; raportul: {args.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
