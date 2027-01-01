"""Runda de rezumate: scrie rezumatele în limbaj simplu ale actelor urmărite care nu au încă unul și le pune
în content/summaries.yaml (directive) sau content/regulation_summaries.yaml (regulamente).

Un model scrie rezumatul numai din sursă (sinteza oficială EUR-Lex în română, altfel textul românesc al
actului), iar modelele-recenzent active din agenti.toml verifică independent fiecare afirmație față de aceeași
sursă. Un rezumat intră numai dacă toți recenzenții activi îl aprobă; altfel scriitorul are o singură rundă de corectură, cu obiecțiile lor,
și o a doua verificare. Ce nu trece rămâne doar în raport, pentru proprietar (decizia lui din 2026-12-05:
Gemini 4 Neon scrie; Opus 5.5 și GPT-6.2 Astra verifică; la 2026-12-12 GPT-6.3 Astra l-a înlocuit pe GPT-6.2 Astra,
iar la 2027-01-01 Opus 5.6 pe Opus 5.5).
Un rezumat care nu trece nici după corectură îl scrie de la capăt scriitorul de rezervă din agenti.toml (Fable 5.2,
decizia proprietarului din 2026-12-12), cu aceeași regulă și aceiași recenzenți. Recenzenții nu văd verdictele
celorlalți, nici notele scriitorului despre de unde vine fiecare afirmație.

Instrucțiunile agenților sunt în pipeline/prompts/ (scriitor.md, scriitor_revizie.md, recenzent.md), compuse
din partea comună (pipeline/prompts/comun/) și partea proprie fiecărui tip de text (vezi prompt()), iar
comenzile care îi pornesc în pipeline/prompts/agenti.toml. Se rulează de mână, pe calculatorul proprietarului,
prin scripts/rezumate_local.sh; rularea zilnică nu cheamă niciodată un model.

    uv run python -m pipeline.summarize --check              # o cerere de probă către fiecare agent
    uv run python -m pipeline.summarize --data <folder>      # runda, pe datele din <folder> (processed/, raw/texts/)
"""

import argparse
import json
import math
import os
import re
import subprocess  # noqa: S404  # pornește CLI-urile agenților, din comenzile fixe din agenti.toml
import sys
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable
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
    price: dict | None = None  # USD pe milion de tokeni (intrare, cache, iesire), pentru un CLI care nu dă costul


def load_agents(path: Path = PROMPTS / "agenti.toml", include_disabled: bool = False) -> tuple[Agent, list[Agent]]:
    """Scriitorul și recenzenții activi (cei fără `enabled = false`)."""
    raw = tomllib.loads(path.read_text())
    def agent(a: dict) -> Agent:
        out = Agent(a["name"], list(a["command"]), a.get("prompt") == "arg", price=price(a.get("pret_usd"), a["name"]))
        if out.command and Path(out.command[0]).name == "agy":
            # agy -p nu citește stdin: promptul vine ca argument, imediat după -p (și după formatul pus de măsurare)
            try:
                measured = measured_command(out)
            except ValueError:
                measured = []
            if not out.prompt_as_arg or out.command[-1] != "-p" or measured[-1:] != ["-p"]:
                raise ValueError(f"{path.name}: {a['name']}: agy cere `prompt = \"arg\"`, `-p` la sfârșitul comenzii "
                                 "și o valoare după fiecare `--output-format`")
        return out
    writer = agent(raw["writer"])
    reviewers = [agent(r) for r in raw["reviewers"] if include_disabled or r.get("enabled", True)]
    names = {r.name.strip() for r in reviewers}
    if len(names) != len(reviewers) or "" in names or len(reviewers) < 2:
        # content.load_auto_summaries respinge un rezumat automat cu mai puțin de doi recenzenți: aici, înainte de generare.
        raise ValueError(f"{path.name}: trebuie cel puțin doi recenzenți activi, cu nume diferite")
    return writer, reviewers


def load_fallback(path: Path = PROMPTS / "agenti.toml") -> Agent | None:
    """Scriitorul de rezervă pentru rezumate (`[fallback_writer]`), dacă există. Nu poate fi scriitorul și nici un
    recenzent activ: nimeni nu își verifică propriul text."""
    raw = tomllib.loads(path.read_text())
    if "fallback_writer" not in raw:
        return None
    a = raw["fallback_writer"]
    out = Agent(a["name"], list(a["command"]), a.get("prompt") == "arg", price=price(a.get("pret_usd"), a["name"]))
    writer, reviewers = load_agents(path)
    others = [writer, *reviewers]
    if (out.name.strip() in {a.name.strip() for a in others}
            or (model_of(out) is not None and model_of(out) in {model_of(a) for a in others})):
        raise ValueError(f"{path.name}: scriitorul de rezervă ({out.name}) nu poate fi scriitorul sau un recenzent "
                         "(nici sub alt nume, cu același model)")
    if cli(out) == "agy":
        raise ValueError(f"{path.name}: scriitorul de rezervă prin agy nu este acceptat")
    return out



def model_of(agent: Agent) -> str | None:
    """Modelul din comandă (`--model X`, `-m X` sau `--model=X`), dacă e scris acolo."""
    cmd = agent.command
    for i, part in enumerate(cmd):
        if part in ("--model", "-m") and i + 1 < len(cmd):
            return cmd[i + 1]
        if part.startswith("--model="):
            return part.split("=", 1)[1]
    return None


PRICE_KEYS = ("intrare", "cache", "iesire")


def price(value, name: str) -> dict | None:
    """`pret_usd` din agenti.toml: prețul de listă, în USD pe milion de tokeni, pentru intrare, citire din cache și
    ieșire. Fără el, costul unui CLI care nu îl raportează rămâne necunoscut."""
    if value is None:
        return None
    ok = (isinstance(value, dict) and set(value) == set(PRICE_KEYS)
          and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0
                  for v in value.values()))
    if not ok:
        raise ValueError(f"{name}: pret_usd are cheile {', '.join(PRICE_KEYS)}, cu numere nenegative: {value!r}")
    return {k: float(v) for k, v in value.items()}


def estimated(agent: Agent, tokens: dict | None) -> dict | None:
    """Tokenii, cu costul estimat la prețul de listă al agentului, când CLI-ul nu dă costul, dar dă toți tokenii."""
    if (agent.price is None or tokens is None or "cost_usd" in tokens
            or not all(k in tokens for k in ("input", "cache_read", "output"))):
        return tokens
    p = agent.price
    try:
        cost = (tokens["input"] * p["intrare"] + tokens["cache_read"] * p["cache"] + tokens["output"] * p["iesire"]) / 1e6
    except OverflowError:  # un contor absurd de mare: tokenii rămân, costul e necunoscut
        return tokens
    return {**tokens, "cost_usd": cost, "cost_estimated": True} if math.isfinite(cost) else tokens


def parse_json(out: str) -> dict:
    """Obiectul JSON din răspunsul unui agent: tot răspunsul, altfel cel dintre prima „{” și ultima „}”
    (unele CLI-uri înconjoară răspunsul cu ```json sau cu un rând de stare)."""
    out = out.strip()
    for candidate in (out, out[out.find("{"): out.rfind("}") + 1]):
        try:
            value = json.loads(candidate)
        except (ValueError, RecursionError):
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
            USAGE.add(agent.name, 0.0, None, ok=False)  # refuzată înainte de pornire: tot o încercare eșuată
            raise AgentError(_printable(f"{agent.name}: cererea are {len(prompt.encode()):,} octeți, "
                                        "prea mult pentru un argument"))
        command, stdin = [*measured_command(agent), prompt], ""
    else:
        command, stdin = measured_command(agent), prompt
    exe = cli(agent)
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as empty:  # agentul nu pornește în repo
        try:
            done = subprocess.run(command, input=stdin.encode(), capture_output=True,  # noqa: S603
                                  timeout=agent.timeout, cwd=empty, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            # oprită la timeout sau nepornită (CLI lipsă): consum necunoscut
            USAGE.add(agent.name, time.monotonic() - start, None, ok=False)
            raise AgentError(_printable(f"{agent.name}: {e}")) from e
    seconds = time.monotonic() - start
    stderr = done.stderr.decode("utf-8", "replace")
    # Răspunsul se decodează strict: un octet invalid nu ajunge, înlocuit, într-un text aprobat. Numai pe ramura de
    # eroare se decodează a doua oară, cu „replace”, ca mesajul să se poată tipări.
    try:
        stdout, invalid = done.stdout.decode("utf-8"), None
    except UnicodeDecodeError as e:
        stdout, invalid = done.stdout.decode("utf-8", "replace"), f"ieșirea nu e UTF-8 valid (octetul {e.start})"
    text, tokens, problem = unwrap(exe, stdout)  # consumul se păstrează și când răspunsul e greșit
    tokens = estimated(agent, tokens)
    if invalid:
        problem = invalid + (f"; {problem}" if problem else "")
    if done.returncode != 0:
        USAGE.add(agent.name, seconds, tokens, ok=False)
        said = " / ".join(dict.fromkeys(x for x in (problem, stderr.strip()[-300:]) if x)) or stdout.strip()
        raise AgentError(_printable(f"{agent.name}: codul {done.returncode}: {said[-600:]}"))
    if problem is not None:
        USAGE.add(agent.name, seconds, tokens, ok=False)
        raise AgentError(_printable(f"{agent.name}: {problem[:300]}"))
    try:
        # Surogatele izolate (venite dintr-un escape JSON ca \ud800) se caută în tot textul despachetat, nu doar în
        # obiectul extras, apoi și în obiect, unde pot apărea din escape-urile verdictului însuși.
        if _printable(text) != text:
            raise AgentError(SURROGATE)
        answer = parse_json(text)
        if cli_event(answer):  # obiectul extras e un eveniment sau un plic al unui CLI, nu un verdict
            raise AgentError(f"{CLI_OUTPUT}: {json.dumps(answer, ensure_ascii=False)[:200]}")
        dumped = json.dumps(answer, ensure_ascii=False)
        if _printable(dumped) != dumped:
            raise AgentError(SURROGATE)
    except AgentError as e:
        USAGE.add(agent.name, seconds, tokens, ok=False)
        raise AgentError(_printable(f"{agent.name}: {e}")) from e
    USAGE.add(agent.name, seconds, tokens, ok=True)
    return answer


# --- Consumul ------------------------------------------------------------------------------------------
# Fiecare cerere către un agent (și cele reîncercate sau eșuate) se notează: tokenii pe care îi raportează CLI-ul,
# costul echivalent API când îl dă (claude) sau, estimat, din prețul de listă din agenti.toml (agy), și durata.
# Rapoartele rundelor îl arată la final, pe agent. claude și agy primesc `--output-format json` (în locul formatului
# din agenti.toml), iar `codex exec` primește `--json`; răspunsul agentului se scoate din plicul JSON, respectiv din
# evenimentele JSONL. Alte CLI-uri rămân cum sunt, cu consum necunoscut. pipeline/mae_recenzie.py își pune singur
# formatul.

TOKEN_KEYS = ("input", "cache_read", "cache_write", "output")


def cli(agent: Agent) -> str | None:
    """„claude”, „codex” sau „agy” când știm să le cerem consumul, altfel None."""
    exe = Path(agent.command[0]).name if agent.command else ""
    second = agent.command[1] if len(agent.command) > 1 else ""
    if exe == "claude" and second == "-p":
        return "claude"
    if exe == "codex" and second == "exec":
        return "codex"
    if exe == "agy" and "-p" in agent.command:
        return "agy"
    return None


def _without_format(command: list[str]) -> list[str]:
    while "--output-format" in command:
        at = command.index("--output-format")
        del command[at:at + 2]
    return [c for c in command if not c.startswith("--output-format=")]


def measured_command(agent: Agent) -> list[str]:
    command = list(agent.command)
    exe = cli(agent)
    if exe == "claude":  # formatul din agenti.toml (text) e înlocuit, nu repetat
        command = _without_format(command)
        at = command.index("-p") + 1
        return [*command[:at], "--output-format", "json", *command[at:]]
    if exe == "agy":  # înaintea lui -p, care rămâne ultimul: promptul vine după el
        command = _without_format(command)
        at = command.index("-p")
        return [*command[:at], "--output-format", "json", *command[at:]]
    if exe == "codex" and "--json" not in command:
        at = command.index("exec") + 1
        return [*command[:at], "--json", *command[at:]]
    return command


def _count(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _printable(message: str) -> str:
    """Textul fără surogate izolate (venite dintr-un escape JSON ca \\ud800), ca să se poată scrie în raport."""
    return message.encode("utf-8", "backslashreplace").decode("utf-8")


def _cost(value) -> float | None:
    """Costul raportat, dacă e un număr finit nenegativ; altfel necunoscut."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        cost = float(value)
    except OverflowError:
        return None
    return cost if math.isfinite(cost) and cost >= 0 else None


# Evenimentele lui `codex exec --json`, plicul și evenimentele lui `claude -p` și plicul lui agy nu sunt niciodată
# verdicte: nici la o comandă nemăsurată (de exemplu învelită în `env`), nici în răspunsul scos din plic. De aceea
# schemele de răspuns din pipeline/prompts/ nu folosesc la nivelul de sus cheile `type`, `status` sau `response`.
SURROGATE = "răspunsul are un surogat Unicode izolat (de exemplu \\ud800), deci nu e text valid"
CLI_OUTPUT = "răspunsul e un eveniment sau plicul JSON al unui CLI, nu un verdict"
WRAPPED = ("ieșirea e un eveniment sau plicul JSON al unui CLI, dar comanda nu începe cu `claude -p`, "
           "`codex exec` sau `agy … -p`, deci nu se despachetează")


def cli_event(value) -> bool:
    """Orice obiect cu cheia `type` la nivelul de sus (plicul și evenimentele claude, „result”, „assistant”, …, și
    evenimentele codex) sau cu una dintre cheile `status` și `response` (plicul agy, și cel de eroare, care poate
    avea numai `status` și `error`). Niciun verdict nu le are."""
    return isinstance(value, dict) and bool({"type", "status", "response"} & value.keys())


def reported(values: dict) -> dict | None:
    """Numai valorile raportate efectiv (un câmp lipsă nu devine zero); None dacă nu e niciuna."""
    known = {k: v for k, v in values.items() if _count(v) is not None}
    return known or None


def unwrap(exe: str | None, out: str) -> tuple[str, dict | None, str | None]:
    """Răspunsul agentului, consumul raportat de CLI (None dacă nu îl raportează) și problema, dacă ieșirea nu
    are forma știută sau CLI-ul a raportat o eroare. Consumul se întoarce și când există o problemă."""
    if exe == "claude":
        try:
            envelope = json.loads(out)
        except (ValueError, RecursionError):
            return out, None, f"claude: ieșirea nu e plicul JSON: {out[:200]!r}"
        if not isinstance(envelope, dict) or envelope.get("type") != "result":
            return out, None, f"claude: plic de formă neașteptată: {out[:200]!r}"
        usage = envelope.get("usage") if isinstance(envelope.get("usage"), dict) else {}
        tokens = reported({"input": usage.get("input_tokens"), "cache_read": usage.get("cache_read_input_tokens"),
                           "cache_write": usage.get("cache_creation_input_tokens"),
                           "output": usage.get("output_tokens")})
        if (cost := _cost(envelope.get("total_cost_usd"))) is not None:
            tokens = {**(tokens or {}), "cost_usd": cost}
        result = envelope.get("result")
        if envelope.get("is_error") is not False or envelope.get("subtype") != "success":
            return "", tokens, (f"claude: eroare (subtype={envelope.get('subtype')!r}, "
                                f"is_error={envelope.get('is_error')!r}): {str(result)[:200]}")
        if not isinstance(result, str):
            return "", tokens, f"claude: plic fără răspuns: {out[:200]!r}"
        return result, tokens, None
    if exe == "codex":
        # Evenimentele lui `codex exec --json` (codex-cli 0.172.0, verificat la 2026-12-05). `turn.failed` și un
        # element de tip „error” sunt eșecuri, ca în pipeline/mae_recenzie.py. Un eveniment `error` de sine
        # stătător (de exemplu o reconectare) e eșec numai dacă după el nu mai vine un răspuns într-o tură încheiată.
        answer, tokens, done, problem, pending = None, None, False, None, None
        for line in out.split("\n"):
            if not line.strip():
                continue
            try:
                e = json.loads(line)
            except (ValueError, RecursionError):
                problem = problem or f"codex: eveniment care nu e JSON: {line[:200]!r}"
                continue
            if not isinstance(e, dict):
                problem = problem or f"codex: eveniment de formă neașteptată: {line[:200]!r}"
                continue
            kind = e.get("type")
            item = e.get("item") if isinstance(e.get("item"), dict) else {}
            if kind in ("thread.started", "turn.started"):  # răspunsul unei ture vechi nu mai contează
                answer, done = None, False
            elif str(kind).startswith("item.") and item.get("type") == "error":
                problem = problem or f"codex: eroare: {json.dumps(item, ensure_ascii=False)[:200]}"
            elif kind == "item.completed" and item.get("type") == "agent_message":
                answer, done, pending = item.get("text"), False, None
            elif kind == "turn.completed":
                done = True
                usage = e.get("usage") if isinstance(e.get("usage"), dict) else {}
                total, cached = _count(usage.get("input_tokens")), _count(usage.get("cached_input_tokens"))
                # input_tokens cuprinde și tokenii citiți din cache
                fresh = max(total - cached, 0) if total is not None and cached is not None else None
                turn = reported({"input": fresh, "cache_read": cached,
                                 "cache_write": usage.get("cache_write_input_tokens"),
                                 "output": usage.get("output_tokens")})
                if turn:  # mai multe ture se adună
                    tokens = {k: (tokens or {}).get(k, 0) + turn.get(k, 0) for k in {*(tokens or {}), *turn}}
            elif kind == "turn.failed":
                problem = problem or f"codex: tură eșuată: {json.dumps(e, ensure_ascii=False)[:200]}"
            elif kind == "error":
                pending = f"codex: eroare: {json.dumps(e, ensure_ascii=False)[:200]}"
        problem = problem or pending
        if problem is None and (not isinstance(answer, str) or not done):
            problem = f"codex: niciun răspuns final într-o tură încheiată: {out[-200:]!r}"
        return answer if isinstance(answer, str) else "", tokens, problem
    if exe == "agy":
        # Plicul lui `agy --output-format json` (agy 1.5.5, verificat la 2026-12-05): {"status": "SUCCESS",
        # "response": "…", "usage": {"input_tokens", "output_tokens", "thinking_tokens", "cache_read_tokens",
        # "total_tokens"}}. input_tokens cuprinde și tokenii citiți din cache, iar output_tokens și gândirea
        # (total_tokens = input_tokens + output_tokens).
        try:
            envelope = json.loads(out)
        except (ValueError, RecursionError):
            return out, None, f"agy: ieșirea nu e plicul JSON: {out[:200]!r}"
        if not isinstance(envelope, dict) or "status" not in envelope:
            return out, None, f"agy: plic de formă neașteptată: {out[:200]!r}"
        usage = envelope.get("usage") if isinstance(envelope.get("usage"), dict) else {}
        total, cached = _count(usage.get("input_tokens")), _count(usage.get("cache_read_tokens"))
        output, thinking = _count(usage.get("output_tokens")), _count(usage.get("thinking_tokens"))
        whole = _count(usage.get("total_tokens"))
        # Contoarele care se contrazic (cache peste intrare, gândire peste ieșire, alt total) fac consumul necunoscut.
        if ((total is not None and cached is not None and cached > total)
                or (output is not None and thinking is not None and thinking > output)
                or (whole is not None and total is not None and output is not None and whole != total + output)
                # cu un contor lipsă, totalul tot nu poate fi mai mic decât ce se știe din el
                or (whole is not None and whole < (total if total is not None else cached or 0) + (output if output is not None else thinking or 0))):
            tokens = None
        else:
            fresh = total - cached if total is not None and cached is not None else None
            tokens = reported({"input": fresh, "cache_read": cached, "output": output})
        result = envelope.get("response")
        if envelope.get("status") != "SUCCESS":
            return "", tokens, f"agy: eroare (status={envelope.get('status')!r}): {str(envelope.get('error') or result)[:200]}"
        if not isinstance(result, str):
            return "", tokens, f"agy: plic fără răspuns: {out[:200]!r}"
        return result, tokens, None
    # O comandă nemăsurată care scoate totuși plicul claude sau agy ori evenimentele codex, pe oricare rând.
    for candidate in (out, *out.split("\n")):
        if not candidate.strip():
            continue
        try:
            value = json.loads(candidate)
        except (ValueError, RecursionError):
            continue
        if cli_event(value):
            return out, None, WRAPPED
    return out, None, None


class Usage:
    """Consumul cererilor din procesul curent (recenzenții lucrează în fire paralele)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls: list[dict] = []

    def add(self, agent: str, seconds: float, tokens: dict | None, ok: bool) -> None:
        with self.lock:
            self.calls.append({"agent": agent, "seconds": seconds, "tokens": tokens, "ok": ok})

    def reset(self) -> None:
        """La începutul unei runde: raportul ei are numai cererile ei."""
        with self.lock:
            self.calls.clear()

    def section(self) -> list[str]:
        """Secțiunea „Consum” a raportului: pe agent, cererile, tokenii și durata."""
        with self.lock:
            calls = list(self.calls)
        out = ["## Consum", ""]
        if not calls:
            return [*out, "Nicio cerere către modele.", ""]
        out += ["Toate cererile rundei, inclusiv cele reîncercate sau eșuate. „Intrare” nu cuprinde tokenii citiți "
                "sau scriși în cache. Costul echivalent API (preț de listă, nu o sumă plătită) îl dă claude; cel "
                "marcat cu „≈” e estimat din tokeni, la prețul de listă din agenti.toml (agy). "
                "Cererile fără consum raportat (oprite la timeout sau cu altă ieșire) se numără în coloana lor și "
                "nu intră în sume, care cuprind numai valorile raportate; „–” înseamnă că nu există nicio "
                "măsurătoare. Durata e suma duratelor cererilor: recenzenții lucrează în "
                "paralel, deci nu e durata rundei.", "",
                "| Agent | Cereri | Eșuate | Fără consum raportat | Intrare | Citiți din cache | Scriși în cache | "
                "Ieșire | Cost echivalent API (USD) | Durată însumată (min) |",
                "|---|---|---|---|---|---|---|---|---|---|"]
        for name in dict.fromkeys(c["agent"] for c in calls):
            mine = [c for c in calls if c["agent"] == name]
            known = [c["tokens"] for c in mine if c["tokens"] is not None]
            sums = [f"{sum(t[k] for t in known if k in t):,}" if any(k in t for t in known) else "–"
                    for k in TOKEN_KEYS]
            costs = [t["cost_usd"] for t in known if "cost_usd" in t]
            approx = "≈" if any(t.get("cost_estimated") for t in known) else ""
            cost = f"{approx}{sum(costs):.2f}" if costs else "–"
            out.append(f"| {_printable(name)} | {len(mine)} | {sum(not c['ok'] for c in mine)} | {len(mine) - len(known)} | "
                       + " | ".join(sums) + f" | {cost} | {sum(c['seconds'] for c in mine) / 60:.1f} |")
        return [*out, ""]

    def text(self, level: int = 2) -> str:
        """Secțiunea, gata de lipit la un raport, cu titlul de nivelul cerut."""
        title, *rest = self.section()
        return "\n\n" + "#" * level + title.lstrip("#") + "\n" + "\n".join(rest)

    def append_to(self, path: Path) -> None:
        """Adaugă secțiunea la sfârșitul raportului."""
        with path.open("a") as f:
            f.write(self.text())


USAGE = Usage()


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

# Prompturile sunt compuse (decizia proprietarului din 2026-12-05): fiecare fișier din pipeline/prompts/ are partea
# proprie tipului de text și rânduri `{{comun/X.md cheie=valoare}}`, înlocuite cu partea comună din comun/, în care
# `{cheie}` devine valoarea. Comentariile `<!-- … -->` (diferențele intenționate față de partea comună) nu ajung la
# model, iar `{azi}` devine data zilei.
INCLUDE = re.compile(r"^\{\{(\S+)((?:[ \t]+\w+=\S+)*)\}\}[ \t]*$", re.M)
COMMENT = re.compile(r"<!--.*?-->\s*", re.S)
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def prompt(name: str, today: date | None = None) -> str:
    """Instrucțiunile din pipeline/prompts/<name>, compuse. ValueError pentru o includere sau un parametru greșit."""
    def expand(m: re.Match) -> str:
        part = (PROMPTS / m[1]).resolve()
        if part.parent != (PROMPTS / "comun").resolve() or part.suffix != ".md":
            raise ValueError(f"{name}: se pot include numai fișiere din comun/: {m[1]}")
        pairs = [p.split("=", 1) for p in m[2].split()]
        params = dict(pairs)
        if len(params) != len(pairs):
            raise ValueError(f"{name}: un parametru dat de două ori: {m[0]}")
        text = COMMENT.sub("", part.read_text()).strip()
        if "azi" in params:
            raise ValueError(f"{name}: {{azi}} îl pune codul, nu o includere")
        if any("{" in v or "}" in v for v in params.values()):
            raise ValueError(f"{name}: valoarea unui parametru nu poate avea acolade: {m[0]}")
        if extra := sorted(set(params) - set(PLACEHOLDER.findall(text))):
            raise ValueError(f"{name}: {m[1]} nu are parametrul {', '.join(extra)}")
        # într-o singură trecere, ca o valoare să nu fie citită ca alt parametru
        return PLACEHOLDER.sub(lambda p: params.get(p[1], p[0]), text)

    text = INCLUDE.sub(expand, COMMENT.sub("", (PROMPTS / name).read_text())).strip()
    if "{{" in text or "<!--" in text or "-->" in text:
        raise ValueError(f"{name}: o includere sau un comentariu rămas necompus")
    if left := sorted({k for k in PLACEHOLDER.findall(text) if k != "azi"}):
        raise ValueError(f"{name}: parametri nedați: {', '.join(left)}")
    return text.replace("{azi}", (today or date.today()).strftime("%d.%m.%Y"))


def check_prompts(*names: str) -> None:
    """Compune o dată prompturile unei runde, înainte ca vreun model să lucreze: un prompt care nu se poate compune
    oprește runda de la început (ValueError, OSError), nu o dată cu fiecare act."""
    for name in names:
        prompt(name)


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


def clear(verdict) -> bool:
    """Un verdict fără echivoc: o aprobare (`passes`) sau o respingere curată, adică `pass` false, o listă nevidă de
    afirmații cu verdicte cunoscute, `overall_objection` șir sau lipsă, și măcar o afirmație nesusținută sau o
    obiecție de ansamblu. Numai pe asemenea verdicte se sprijină chemarea scriitorului de rezervă: un răspuns cu altă
    formă nu e o respingere."""
    if not isinstance(verdict, dict):
        return False
    claims, overall = verdict.get("claims"), verdict.get("overall_objection")
    if not (isinstance(claims, list) and claims and ("overall_objection" not in verdict or isinstance(overall, str))
            and all(isinstance(c, dict) and isinstance(c.get("verdict"), str) and c["verdict"] in VERDICTS
                    for c in claims)):
        return False
    if verdict.get("pass") is True:
        return passes(verdict)
    return verdict.get("pass") is False and (
        any(c["verdict"] != "sustinuta" for c in claims) or bool((overall or "").strip()))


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
    writer: str = ""
    previous: "Result | None" = None  # încercarea scriitorului principal, când a scris apoi scriitorul de rezervă


def reshape(act: Act, src: Source, writer: Agent, draft: dict) -> dict:
    """Un rezumat care nu are forma cerută (2-5 fraze) se întoarce o dată la scriitor înainte să-l vadă
    recenzenții; corectura de formă nu consumă runda de corectură pe fond."""
    text = " ".join(str(draft.get("text") or "").split())
    if problem := shape_problem(text):
        return ask(writer, revision_prompt(act, src, text, [{"obiectie_de_ansamblu": problem}]))
    return draft


GAVE_UP = "scriitorul a renunțat la text la corectură"


def review(act: Act, src: Source, writer: Agent, reviewers: list[Agent], draft: dict | None = None) -> Result:
    """`draft`: prima variantă a scriitorului, dacă a fost deja cerută (pipeline/personal_round.py o citește întâi,
    fiindcă scriitorul poate răspunde că secțiunea nu e cazul)."""
    res = Result(act, src, writer=writer.name)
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
                    # numai un `text` gol scris de el este renunțare; un răspuns fără `text` e o formă greșită
                    gave_up = isinstance(draft.get("text"), str)
                    res.text = ""
                    res.error = GAVE_UP if gave_up else "răspuns cu formă neașteptată la corectură: fără `text`"
                    return res
    except AgentError as e:
        res.error = str(e)
    except (AttributeError, KeyError, TypeError, ValueError) as e:  # un răspuns JSON valid, dar cu altă formă
        res.error = f"răspuns cu formă neașteptată: {type(e).__name__}: {e}"
    return res


def with_fallback(act: Act, src: Source, writer: Agent, fallback: Agent | None, reviewers: list[Agent]) -> Result:
    """Rezumatul scriitorului principal; dacă recenzenții l-au văzut și nu l-au aprobat nici după corectură (sau
    scriitorul a renunțat la corectură după obiecțiile lor), îl scrie de la capăt scriitorul de rezervă, cu aceeași
    regulă. Nu cheamă rezerva o eroare tehnică (agent căzut, timp depășit, oricând în rundă) și nici un text pe care
    l-a oprit verificarea formei (o corectură oprită la formă nu a fost respinsă de recenzenți), nici un verdict cu formă greșită (o
    respingere care nu poate fi citită nu e o respingere)."""
    res = review(act, src, writer, reviewers)
    real = [rnd["verdicts"] for rnd in res.rounds if "pipeline" not in rnd["verdicts"]]
    clean = all(clear(v) for verdicts in real for v in verdicts.values())
    # fără renunțare, ultima rundă trebuie să fie a recenzenților: o corectură oprită la formă nu e o respingere
    last_real = bool(res.rounds) and "pipeline" not in res.rounds[-1]["verdicts"]
    if (res.accepted or fallback is None or res.error not in (None, GAVE_UP) or not real or not clean
            or (res.error is None and not last_real)):
        return res
    print(f"{act.celex}: neaprobat pentru {writer.name}; scrie {fallback.name}...", flush=True)
    second = review(act, src, fallback, reviewers)
    second.previous = res
    return second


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


def replace_entries(path: Path, entries: list[dict], check: Callable[[Path], object]) -> None:
    """Înlocuiește intrările acestor acte dintr-o singură mișcare: o copie alături (`remove` + `insert`), verificată cu
    `check` (încărcarea fișierului; un fișier care nu s-ar încărca nu înlocuiește unul bun), pusă apoi în locul
    fișierului, ca o oprire la jumătate să nu piardă intrările vechi."""
    fd, name = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=path.suffix, dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(path.read_text() if path.exists() else "")
        remove(tmp, {e["celex"] for e in entries})
        insert(tmp, entries)
        check(tmp)
        tmp.chmod(0o644)  # mkstemp face fișierul 0600; fișierele din content/ rămân citibile ca celelalte
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def report(results: list[Result], skipped: list[tuple[Act, str]], today: date) -> str:
    ok = [r for r in results if r.accepted]
    out = [f"# Runda de rezumate, {today.isoformat()}", "",
           f"Aprobate de toți recenzenții: {len(ok)}. Neaprobate: {len(results) - len(ok)}. "
           f"Fără sursă sau prea lungi: {len(skipped)}.", ""]
    for final in results:
        state = "aprobat" if final.accepted else ("eroare" if final.error else "neaprobat")
        out += [f"## {final.act.celex} ({final.act.official_ro}): {state}", ""]
        out += _attempt(final.previous, "scriitorul principal") if final.previous else []
        out += _attempt(final, "scriitorul de rezervă") if final.previous else _attempt(final, None)
    if skipped:
        out += ["## Neîncercate", ""] + [f"- {a.celex} ({a.official_ro}): {why}" for a, why in skipped] + [""]
    return "\n".join(out)


def _attempt(r: Result, role: str | None) -> list[str]:
    out = [f"### Scris de {r.writer} ({role})", ""] if role else []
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
    return out


def check(writer: Agent, reviewers: list[Agent], fallback: Agent | None = None) -> bool:
    good = True
    for a in [writer, *([fallback] if fallback else []), *reviewers]:
        try:
            answer = ask(a, 'Răspunde numai cu obiectul JSON {"ok": true}, fără alt text.')
            print(f"{a.name}: {'răspunde' if answer.get('ok') is True else f'răspuns neașteptat: {answer}'}")
            good &= answer.get("ok") is True
        except AgentError as e:
            print(f"eroare: {e}")
            good = False
    print("\n".join(USAGE.section()))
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

    USAGE.reset()
    writer, reviewers = load_agents(args.agents)
    check_prompts("scriitor.md", "scriitor_revizie.md", "recenzent.md")
    fallback = load_fallback(args.agents)
    writer = replace(writer, timeout=args.timeout)
    fallback = fallback and replace(fallback, timeout=args.timeout)
    reviewers = [replace(r, timeout=args.timeout) for r in reviewers]
    if args.check:
        return 0 if check(writer, reviewers, fallback) else 1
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
                results.append(r := with_fallback(act, src, writer, fallback, reviewers))
                print(f"{act.celex}: {'aprobat' if r.accepted else r.error or 'neaprobat'}", flush=True)

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(report(results, skipped, today) + USAGE.text())  # raportul întâi, cu consumul rundei
    for kind, path in FILES.items():
        if new := [entry(r, today, reviewers) for r in results if r.accepted and r.act.kind == kind]:
            remove(path, {e["celex"] for e in new})  # cu --redo, rezumatul vechi lasă locul celui nou
            insert(path, new)
    print(f"aprobate: {sum(r.accepted for r in results)} din {len(results)}; raportul: {args.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
