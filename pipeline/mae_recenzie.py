"""A treia verificare a edițiilor MAE: recenzenții transcriu orb fiecare rând din imaginea lui.

Fiecare rând al anexei, decupat din PDF ca PNG (mae_sheet.row_pngs; un rând tăiat între pagini dă două
imagini), este dat fiecărui recenzent activ din pipeline/prompts/agenti.toml. Recenzentul nu vede ce a citit
importul: transcrie din imagine numărul rândului, cauza, situația și fraza de după ea, ca JSON
(pipeline/prompts/mae_transcriere.md). Codul compară transcrierea, determinist, cu rândul din YAML-ul ediției
(citirea pdfplumber), cu normalizarea din pipeline.mae_pdfium. Rezultatul pe rând și recenzent: trecut, diferit
(cu câmpurile) sau neîncheiat (imagine lipsă, timeout, răspuns invalid sau incomplet, o unealtă folosită în
afara imaginilor).

Izolarea: recenzentul pornește într-un folder temporar care are numai imaginile rândului. `claude` rulează cu
--restricted (uneltele de fișiere numai în folderul de lucru, fără setările utilizatorului), numai cu unealta
Read și fără MCP; `codex` primește imaginile atașate, fără configurația utilizatorului, fără shell, fără
aplicații, pluginuri, browser sau căutare. Amândoi raportează ce unelte au folosit (stream-json, respectiv
--json), iar orice unealtă în afară de citirea imaginilor rândului face rândul neîncheiat. Se rulează de mână,
local (PDF-urile nu sunt în git):

    uv run python -m pipeline.mae_recenzie --check-images            # proba pe fiecare recenzent
    uv run python -m pipeline.mae_recenzie --edition 2026-09-30 [--dpi 150]
    uv run python -m pipeline.mae_recenzie --all

Răspunsurile brute rămân în data/review/mae-c/ (privat, nepublicat), câte un folder pentru fiecare rulare.
Iese cu 0 numai când fiecare rând a trecut la fiecare recenzent (la --check-images: când proba a ieșit cum
trebuie).
"""

import argparse
import hashlib
import json
import os
import re
import signal
import subprocess  # noqa: S404  # pornește CLI-urile recenzenților, din comenzile fixe din agenti.toml
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

from . import mae
from .mae_pdfium import normalize
from .mae_sheet import row_pngs, unsafe_output
from .summarize import PROMPTS, Agent, AgentError, load_agents

OUT = mae.ROOT / "data" / "review" / "mae-c"
TIMEOUT = 300  # secunde pentru o cerere
GRACE = 10  # secunde pentru ieșirea rămasă, după ce grupul procesului a fost oprit
TRIES = 2  # o cerere care eșuează (cod de ieșire, timeout, răspuns invalid) se mai încearcă o dată
KEYS = ("rand", "cauza", "situatia", "fraza")
PASSED, DIFFERENT, INCOMPLETE = "trecut", "diferit", "neîncheiat"
# codex: tot ce poate citi sau atinge altceva decât imaginile atașate este oprit
CODEX_ISOLATION = ["--ignore-user-config", "--ignore-rules", "--ephemeral", "--json",
                   *(x for f in ("shell_tool", "unified_exec", "apps", "plugins", "browser_use", "browser_use_external",
                                 "in_app_browser", "skill_search", "tool_suggest") for x in ("--disable", f)),
                   "-c", 'web_search="disabled"']
CLAUDE_ISOLATION = ["--restricted", "--tools", "Read", "--strict-mcp-config", "--output-format", "stream-json",
                    "--verbose"]
CODEX_QUIET_ITEMS = {"agent_message", "reasoning"}  # orice alt element (comandă, MCP, căutare) e o unealtă
# Recenzenții pornesc în sesiuni proprii, deci nu primesc Ctrl-C din terminal: la întrerupere, stop_all îi
# oprește pe cei vii și nu mai lasă să pornească alții.
_LIVE: set[subprocess.Popen] = set()
_LOCK = threading.Lock()
_STOP = threading.Event()


class IsolationError(AgentError):
    """Recenzentul a folosit o unealtă în afara imaginilor: rândul e neîncheiat, fără o a doua încercare."""


@dataclass
class Outcome:
    status: str  # PASSED, DIFFERENT sau INCOMPLETE
    diffs: list[tuple[str, str, str]] = field(default_factory=list)  # (câmpul, transcrierea, referința)
    reason: str = ""  # de ce e neîncheiat
    calls: int = 0


def expected(row: mae.MaeRow) -> dict[str, str]:
    """Ce trebuie să transcrie recenzentul, după rândul importat: cauza în forma din anexă (AAAA/NNNN)."""
    case = re.fullmatch(r"INFR\((\d{4})\)(\d{4})", row.case)
    if not case:
        raise ValueError(f"număr de cauză neașteptat în YAML: {row.case!r}")
    return {"rand": str(row.row), "cauza": f"{case.group(1)}/{case.group(2)}", "situatia": row.claim,
            "fraza": row.note_ro}


def parse_answer(text: str) -> dict:
    """Transcrierea: tot răspunsul trebuie să fie un singur obiect JSON (eventual între ```json și ```), cu
    exact cele patru chei, fiecare o singură dată. Altfel AgentError."""
    text = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.S)
    if fenced:
        text = fenced.group(1)

    def pairs(items):
        keys = [k for k, _ in items]
        if len(set(keys)) != len(keys):
            raise AgentError(f"chei repetate: {keys}")
        return dict(items)
    try:
        value = json.loads(text, object_pairs_hook=pairs)
    except (ValueError, RecursionError) as e:
        raise AgentError(f"răspunsul nu este un singur obiect JSON: {text[:200]!r}") from e
    if not isinstance(value, dict) or set(value) != set(KEYS):
        raise AgentError(f"cheile răspunsului nu sunt exact {KEYS}: {text[:200]!r}")
    return value


def check_answer(answer: dict, row: mae.MaeRow) -> Outcome:
    """Compară o transcriere cu rândul importat. O valoare lipsă (null), de alt tip sau care nu are forma
    câmpului (un număr de rând, AAAA/NNNN, una dintre cele trei situații) face rândul neîncheiat: recenzentul
    n-a dat o transcriere cu care să se poată compara. O transcriere bine formată, dar alta decât
    referința, face rândul diferit."""
    rand, cauza, situatia, fraza = (answer.get(k) for k in KEYS)
    if isinstance(rand, int) and not isinstance(rand, bool):
        rand = str(rand)
    bad = [k for k, v in zip(KEYS, (rand, cauza, situatia, fraza)) if not isinstance(v, str)]
    if bad:
        return Outcome(INCOMPLETE, reason=f"răspuns incomplet: {', '.join(bad)}")
    rand = rand.strip().removesuffix(".")
    cauza = re.sub(r"^\s*Cauza\s+", "", cauza).strip()
    claims = {normalize(c) for c in mae.CLAIMS}
    bad = [k for k, ok in (("rand", re.fullmatch(r"\d+", rand)), ("cauza", re.fullmatch(r"\d{4}/\d{4}", cauza)),
                           ("situatia", normalize(situatia) in claims)) if not ok]
    if bad:
        return Outcome(INCOMPLETE, reason=f"transcriere fără forma cerută: {', '.join(bad)}")
    got = {"rand": rand, "cauza": cauza, "situatia": situatia, "fraza": fraza}
    want = expected(row)
    diffs = [(k, got[k], want[k]) for k in KEYS if normalize(got[k]) != normalize(want[k])]
    return Outcome(DIFFERENT, diffs) if diffs else Outcome(PASSED)


def kind(agent: Agent) -> str:
    if not agent.command:
        raise AgentError(f"{agent.name}: comanda e goală")
    exe = Path(agent.command[0]).name
    if agent.prompt_as_arg:  # instrucțiunile merg aici numai pe stdin
        raise AgentError(f"{agent.name}: prompt = \"arg\" nu e acceptat pentru verificarea MAE")
    if exe == "claude" or (exe == "codex" and "exec" in agent.command):
        return exe
    raise AgentError(f"{agent.name}: nu știu să dau imagini comenzii {agent.command[0]!r}")


def image_command(agent: Agent, files: list[Path]) -> list[str]:
    """Comanda recenzentului, izolată, cu imaginile."""
    command = list(agent.command)
    if kind(agent) == "claude":  # formatul ieșirii din agenti.toml (text) e înlocuit, nu repetat
        while "--output-format" in command:
            at = command.index("--output-format")
            del command[at:at + 2]
        command = [c for c in command if not c.startswith("--output-format=")]
        return [*command, *CLAUDE_ISOLATION]
    at = command.index("exec") + 1
    return [*command[:at], *(f"--image={f}" for f in files), *CODEX_ISOLATION, *command[at:]]


def _events(out: str) -> list:
    """Evenimentele JSONL, câte unul pe linie (despărțite numai la \\n: un U+2028 din text nu taie
    evenimentul). AgentError la o linie care nu e JSON."""
    events = []
    for line in out.split("\n"):
        if line.strip():
            try:
                events.append(json.loads(line))
            except (ValueError, RecursionError) as e:
                raise AgentError(f"eveniment care nu e JSON: {line[:200]!r}") from e
    return events


class _Paths:
    """Căile din folderul rândului: o cale relativă e față de folderul recenzentului."""

    def __init__(self, files: list[Path]):
        self.folder = {str(f.parent.resolve()) for f in files}
        self.cwd = files[0].parent if files else Path(".")

    def canonical(self, path) -> str | None:
        """Calea rezolvată, dacă e în folderul rândului (care are numai imaginile lui), altfel None."""
        if not isinstance(path, str) or not path:
            return None
        try:
            resolved = (self.cwd / path).resolve()
        except (ValueError, OSError, RuntimeError):
            return None
        return str(resolved) if str(resolved.parent) in self.folder else None


def isolation(exe: str, out: str, files: list[Path]) -> str | None:
    """Prima unealtă folosită în afara imaginilor rândului, căutată în tot ce a scris recenzentul (și într-un
    flux întrerupt, după un timeout sau un cod nenul). Liniile și blocurile de altă formă sunt sărite, ca
    să nu ascundă o unealtă de după ele. claude: numai Read, cerut de model, pe o cale din folderul rândului
    (și a unui fișier care nu există, ca rand-2.png la un rând cu o singură imagine: nu poate vedea altceva
    decât imaginile). codex: niciun element în afară de mesaje, raționament și erori."""
    paths = _Paths(files)
    for line in out.split("\n"):
        try:
            e = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(e, dict):
            continue
        if exe == "claude":
            message = e.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            for c in content if isinstance(content, list) else []:
                kind_ = c.get("type") if isinstance(c, dict) else None
                if isinstance(kind_, str) and kind_.endswith("tool_use"):  # tool_use, server_tool_use, mcp_tool_use
                    path = c.get("input", {}).get("file_path") if isinstance(c.get("input"), dict) else None
                    if kind_ != "tool_use" or c.get("name") != "Read" or e.get("type") != "assistant" \
                            or paths.canonical(path) is None:
                        return f"{c.get('name')} {json.dumps(c.get('input'), default=str)[:200]}"
        else:
            item = e.get("item")
            if str(e.get("type", "")).startswith("item."):
                kind_ = item.get("type") if isinstance(item, dict) else None
                if not isinstance(kind_, str) or kind_ not in CODEX_QUIET_ITEMS | {"error"}:
                    return f"{kind_} {json.dumps(item, default=str)[:200]}"
    return None


def final_text(exe: str, out: str, files: list[Path]) -> str:
    """Răspunsul final din evenimentele CLI-ului. IsolationError dacă recenzentul a folosit o unealtă în
    afara imaginilor; AgentError dacă n-a citit (claude) fiecare imagine înainte de răspuns, dacă tura nu s-a
    încheiat (codex), dacă nu are un răspuns final sau dacă un eveniment are altă formă decât cea știută."""
    leak = isolation(exe, out, files)
    if leak:
        raise IsolationError(f"unealtă în afara imaginilor: {leak}")
    events = _events(out)
    try:
        answer = _claude_text(events, files) if exe == "claude" else _codex_text(events)
    except (AttributeError, TypeError, KeyError, ValueError, OSError, RuntimeError) as e:
        raise AgentError(f"eveniment de formă neașteptată: {type(e).__name__}: {e}") from e
    if not isinstance(answer, str):
        raise AgentError("niciun răspuns final")
    return answer


def _claude_text(events: list, files: list[Path]) -> str | None:
    paths = _Paths(files)
    reads: dict[str, str] = {}  # id-ul apelului Read -> calea rezolvată
    read_ok: set[str] = set()  # imaginile citite cu succes
    answer = None
    for e in events:
        message = e.get("message") or {}
        role = e.get("type")
        content = message.get("content") if role in ("assistant", "user") else None
        for c in content if isinstance(content, list) else []:
            if c["type"] == "tool_use" and role == "assistant" and isinstance(c.get("id"), str) and c["id"]:
                path = paths.canonical(c["input"]["file_path"])  # isolation() a verificat deja calea
                if path:  # o cerere fără id nu poate fi confirmată
                    reads[c["id"]] = path
            elif c["type"] == "tool_result" and role == "user" and not c.get("is_error") \
                    and isinstance(c.get("tool_use_id"), str) and c["tool_use_id"] in reads \
                    and _has_image(c.get("content")):
                # confirmarea vine numai de la CLI (mesajul „user”), pentru o cerere încă neconfirmată
                read_ok.add(reads.pop(c["tool_use_id"]))
        if e.get("type") == "result":
            if e.get("subtype") != "success" or e.get("is_error"):
                raise AgentError(f"rezultat {e.get('subtype')}: {str(e.get('result'))[:200]}")
            # imaginile trebuie citite înainte de răspuns: o citire de după nu-l face transcriere
            unread = [f.name for f in files if str(f.resolve()) not in read_ok]
            if unread:
                raise AgentError(f"imagini necitite: {', '.join(unread)}")
            answer = e.get("result")
    return answer


def _has_image(content) -> bool:
    """Rezultatul unui Read conține imaginea: un bloc „image” cu date (un șir nevid), nu e gol sau doar text."""
    def data(block) -> bool:
        source = block.get("source") if isinstance(block, dict) else None
        value = source.get("data") if isinstance(source, dict) else None
        return block.get("type") == "image" and isinstance(value, str) and bool(value.strip())
    return isinstance(content, list) and any(data(b) for b in content)


def _codex_text(events: list) -> str | None:
    answer, done = None, False
    for e in events:
        item = e.get("item") or {}
        kind_ = e["type"] if "type" in e else ""
        if kind_ in ("error", "turn.failed") or (str(kind_).startswith("item.") and item.get("type") == "error"):
            raise AgentError(f"eroare: {json.dumps(e)[:200]}")  # o eroare de moment: se reîncearcă
        if kind_ == "turn.started":  # o tură nouă: răspunsul unei ture vechi nu mai contează
            answer, done = None, False
        if kind_ == "item.completed" and item.get("type") == "agent_message":
            answer, done = item.get("text"), False
        if kind_ == "turn.completed":
            done = True
    if answer is not None and not done:  # fluxul s-a oprit după mesaj, înainte de încheierea turei
        raise AgentError("tura nu s-a încheiat")
    return answer


def prompt(files: list[Path], exe: str) -> str:
    names = ", ".join(f.name for f in files)
    if exe == "claude":
        intro = (f"În folderul de lucru sunt {len(files)} imagini PNG: {names}. Citește-le cu unealta Read, "
                 "în această ordine.") if len(files) > 1 else f"În folderul de lucru este imaginea PNG {names}. Citește-o cu unealta Read."
    else:
        intro = (f"Ai atașate {len(files)} imagini, în ordine: {names}." if len(files) > 1
                 else f"Ai atașată o imagine: {names}.")
    return (PROMPTS / "mae_transcriere.md").read_text().replace("{imagini}", intro)


def call(command: list[str], text: str, cwd: str, counter: list[int]) -> tuple[str, str, int | None, str]:
    """Pornește comanda într-o sesiune proprie: la timeout se oprește tot grupul ei, cu copiii pe care i-a
    pornit. `counter[0]` crește numai când procesul a pornit. Întoarce (stdout, stderr, codul sau None,
    motivul eșecului de pornire sau de timp)."""
    env = {k: v for k, v in os.environ.items() if k not in ("PWD", "OLDPWD")} | {"PWD": cwd}
    with _LOCK:
        if _STOP.is_set():
            return "", "", None, "rulare întreruptă"
        try:
            proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,  # noqa: S603
                                    stderr=subprocess.PIPE, cwd=cwd, env=env, text=True, errors="replace",
                                    start_new_session=True)
        except OSError as e:
            return "", str(e), None, f"nu a pornit: {e}"
        counter[0] += 1
        _LIVE.add(proc)
    try:
        try:
            out, err = proc.communicate(text, timeout=TIMEOUT)
            failure = "rulare întreruptă" if _STOP.is_set() else ""
            return out, err, (None if failure else proc.returncode), failure
        except subprocess.TimeoutExpired as e:
            failure = f"timeout ({TIMEOUT} s)"
            out, err = _text(e.stdout), _text(e.stderr)  # ce s-a scris până atunci (căutat apoi de unelte)
        except OSError as e:  # citirea a eșuat: rândul rămâne neîncheiat, cu fișierul brut scris de ask
            _kill(proc)
            _reap(proc)
            return "", str(e), None, f"citire eșuată: {e}"
        except BaseException:
            _kill(proc)
            _reap(proc)
            raise
        _kill(proc)
        try:
            out, err = proc.communicate(timeout=GRACE)
        except subprocess.TimeoutExpired as e:  # un descendent ține ieșirea deschisă: se păstrează ce există
            out, err = _text(e.stdout) or out, _text(e.stderr) or err
        except OSError:  # citirea a eșuat după oprire: rămâne ce se scrisese până la timeout
            pass
        finally:  # și după o eroare de citire, conductele se închid și procesul e așteptat
            _reap(proc)
        return out, err, None, failure
    finally:
        with _LOCK:
            _LIVE.discard(proc)


def _text(value) -> str:
    """Ieșirea parțială dintr-un TimeoutExpired: octeți sau text, după cum a citit-o communicate."""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value or ""


def _reap(proc: subprocess.Popen) -> None:
    """Închide conductele și culege procesul oprit, ca o rulare lungă să nu adune descriptori și zombi."""
    for pipe in (proc.stdin, proc.stdout, proc.stderr):
        try:
            if pipe:
                pipe.close()
        except OSError:
            pass
    try:
        proc.wait(timeout=1)
    except subprocess.TimeoutExpired:
        pass


def _kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def stop_all() -> None:
    """La întrerupere: nu mai pornește niciun recenzent, iar grupurile celor vii sunt oprite."""
    with _LOCK:
        _STOP.set()
        live = list(_LIVE)
    for proc in live:
        _kill(proc)


def _wait(future):
    """Rezultatul, așteptat în pași scurți: firul principal ajunge astfel să trateze Ctrl-C (un semnal poate
    fi livrat altui fir, iar o așteptare fără limită nu s-ar trezi până la sfârșitul cererii)."""
    while True:
        try:
            return future.result(timeout=0.5)
        except FutureTimeout:
            continue


def parallel(jobs: int, items: list[tuple[tuple, tuple]]) -> list[tuple[tuple, "Outcome"]]:
    """review_row pentru fiecare (meta, argumente), cu `jobs` în paralel; rezultatele în ordinea dată, cu
    meta lor. La Ctrl-C, oricând (și în timpul trimiterii): cererile nepornite se anulează, recenzenții vii
    se opresc, apoi întreruperea merge mai departe."""
    pool = ThreadPoolExecutor(max_workers=jobs)
    try:
        futures = [(meta, pool.submit(review_row, *args)) for meta, args in items]
        done = [(meta, _wait(f)) for meta, f in futures]
    except KeyboardInterrupt:
        stop_all()  # întâi recenzenții vii: un al doilea Ctrl-C în shutdown nu-i mai poate lăsa pe dinafară
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    pool.shutdown(wait=True)
    return done


def ask(agent: Agent, pngs: list[bytes], raw: Path, counter: list[int]) -> tuple[dict | None, str]:
    """Transcrierea unui rând: (răspunsul sau None, motivul eșecului); `counter[0]` numără recenzenții
    porniți, și când o eroare întrerupe rândul. Fiecare încercare își păstrează ieșirea brută în `raw` (…-1.txt,
    …-2.txt)."""
    if not pngs:
        return None, "imagine lipsă"
    exe = kind(agent)
    reason = ""
    for attempt in range(1, TRIES + 1):
        with tempfile.TemporaryDirectory() as tmp:  # recenzentul pornește aici, numai cu imaginile
            files = []
            for i, png in enumerate(pngs, 1):
                files.append(Path(tmp) / f"rand-{i}.png")
                files[-1].write_bytes(png)
            command = image_command(agent, files)
            out, err, code, failure = call(command, prompt(files, exe), tmp, counter)
            answer = None
            leak = isolation(exe, out, files)  # și într-un flux întrerupt: are prioritate față de orice eroare
            if leak:
                failure = f"răspuns invalid: unealtă în afara imaginilor: {leak}"
            elif not failure and code != 0:
                failure = f"codul {code}: {(err.strip() or out.strip())[-200:]}"
            if not failure:
                try:
                    answer = parse_answer(final_text(exe, out, files))
                except AgentError as e:
                    failure = f"răspuns invalid: {e}"
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.with_name(f"{raw.name}-{attempt}.txt").write_text(
            f"# cod: {code}\n# motiv: {failure}\n# comanda: {json.dumps(command, ensure_ascii=False)}\n"
            f"# stdout\n{out}\n# stderr\n{err}\n")
        if answer is not None:
            return answer, ""
        reason = failure
        if _STOP.is_set() or leak:  # o ieșire din izolare nu se mai încearcă: rândul rămâne neîncheiat
            break
    return None, reason


def review_row(agent: Agent, row: mae.MaeRow, pngs: list[bytes], raw: Path) -> Outcome:
    """Un rând la un recenzent. Orice eroare neprevăzută (o ieșire brută care nu se poate scrie, un CLI
    necunoscut) face rândul neîncheiat, nu oprește rularea."""
    counter = [0]
    try:
        answer, reason = ask(agent, pngs, raw, counter)
    except Exception as e:  # noqa: BLE001
        return Outcome(INCOMPLETE, reason=f"{type(e).__name__}: {e}", calls=counter[0])
    if answer is None:
        return Outcome(INCOMPLETE, reason=reason, calls=counter[0])
    outcome = check_answer(answer, row)
    outcome.calls = counter[0]
    return outcome


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def load(content: Path, pdfs: Path, wanted: set[str] | None = None
         ) -> tuple[list[tuple[mae.MaeEdition, Path | None]], dict[str, str]]:
    """Edițiile din content/ (numai cele din `wanted`, după numele fișierului, când e dat), cea mai nouă
    prima, fiecare cu PDF-ul care are SHA-256-ul ei (sau None), și {ediția: motivul} pentru fișierele care nu
    se pot încărca (YAML invalid, data din nume diferită de data ediției). Un PDF care nu se poate citi este
    semnalat și sărit: edițiile lui rămân fără PDF, deci neîncheiate."""
    by_hash: dict[str, Path] = {}
    for pdf in sorted(pdfs.glob("*.pdf")):
        try:
            by_hash.setdefault(hashlib.sha256(pdf.read_bytes()).hexdigest(), pdf)
        except OSError as e:
            print(f"{pdf}: nu se poate citi: {e}")
    editions, problems = [], {}
    for path in sorted(content.glob("*.yaml"), reverse=True):
        if wanted is not None and path.stem not in wanted:
            continue
        try:
            edition = mae.MaeEdition(**yaml.safe_load(path.read_text()))
            if str(edition.edition) != path.stem:
                raise ValueError(f"data ediției, {edition.edition}, nu e cea din numele fișierului")
        except Exception as e:  # noqa: BLE001  # un fișier stricat nu oprește verificarea celorlalte
            problems[path.stem] = f"{path.name} nu se poate încărca: {type(e).__name__}: {str(e)[:300]}"
            continue
        editions.append((edition, by_hash.get(edition.sha256)))
    return editions, problems


def prepare(edition: mae.MaeEdition, pdf: Path | None, dpi: int) -> tuple[list[list[bytes]], str]:
    """Decupajele rândurilor ediției, după ce ediția trece de mae.check și de forma cauzelor; listă goală
    și motivul când ediția nu se poate verifica pe toate rândurile."""
    try:
        if not edition.rows:
            raise ValueError("ediția nu are niciun rând")
        mae.check(edition)
        for row in edition.rows:
            expected(row)
    except ValueError as e:
        return [], str(e)
    if pdf is None:
        return [], f"PDF-ul ediției (SHA-256 {edition.sha256[:12]}…) lipsește"
    try:
        images = row_pngs(pdf, dpi)
    except Exception as e:  # noqa: BLE001  # un PDF stricat lasă ediția neîncheiată, nu oprește rularea
        return [], f"decupajele nu s-au putut face: {type(e).__name__}: {e}"
    if len(images) != len(edition.rows):
        return [], f"decupaje: {len(images)}; rânduri în YAML: {len(edition.rows)}"
    return images, ""


def run(editions: list[tuple[mae.MaeEdition, Path | None]], agents: list[Agent], dpi: int, jobs: int,
        out: Path) -> tuple[dict, dict[str, str], int]:
    """Fiecare rând al fiecărei ediții, la fiecare recenzent. Întoarce {(ediția, recenzentul): [(rândul,
    rezultatul)]}, {ediția: motivul} pentru edițiile care nu s-au putut verifica și numărul de apeluri."""
    tasks = []
    results: dict[tuple[str, str], list] = {}
    problems: dict[str, str] = {}
    for edition, pdf in editions:
        images, why = prepare(edition, pdf, dpi)
        if why:
            problems[str(edition.edition)] = why
        for agent in agents:
            key = (str(edition.edition), agent.name)
            results[key] = []
            for i, row in enumerate(edition.rows):
                if not images:
                    results[key].append((i, row, Outcome(INCOMPLETE, reason=why)))
                    continue
                raw = out / str(edition.edition) / slug(agent.name) / f"rand-{i + 1:02d}"
                tasks.append((key, i, row, agent, images[i], raw))
    for (key, i, row), outcome in parallel(jobs, [((key, i, row), (agent, row, pngs, raw))
                                                  for key, i, row, agent, pngs, raw in tasks]):
        results[key].append((i, row, outcome))
    calls = 0
    for key in results:
        results[key] = [(row, o) for _, row, o in sorted(results[key], key=lambda x: x[0])]
        calls += sum(o.calls for _, o in results[key])
    return results, problems, calls


def report(results: dict, problems: dict[str, str]) -> tuple[list[str], bool]:
    lines = [f"{edition}: neîncheiată: {why}" for edition, why in problems.items()]
    ok = not problems and bool(results)
    total: dict[str, list[int]] = {}
    for (edition, agent), rows in results.items():
        passed = sum(o.status == PASSED for _, o in rows)
        t = total.setdefault(agent, [0, 0])
        t[0] += passed
        t[1] += len(rows)
        counts = {s: sum(o.status == s for _, o in rows) for s in (DIFFERENT, INCOMPLETE)}
        lines.append(f"{edition}, {agent}: trecute {passed}/{len(rows)}"
                     + "".join(f", {s}: {n}" for s, n in counts.items() if n))
        for row, o in rows:
            if o.status == DIFFERENT:
                for k, got, want in o.diffs:
                    lines.append(f"  rândul {row.row}, {k}:\n    recenzentul: {got!r}\n    importul:    {want!r}")
            elif o.status == INCOMPLETE:
                lines.append(f"  rândul {row.row}: neîncheiat: {o.reason}")
        ok = ok and bool(rows) and passed == len(rows)
    for agent, (p, n) in total.items():
        lines.append(f"total, {agent}: trecute {p}/{n}")
    return lines, ok


def probe(editions: list[tuple[mae.MaeEdition, Path | None]], agents: list[Agent], dpi: int, jobs: int,
          out: Path) -> tuple[list[str], bool, int]:
    """Proba --check-images: un rând obișnuit (o imagine), un rând tăiat între pagini (două imagini) și
    rândul obișnuit cu o literă schimbată în fraza de referință, care trebuie să iasă diferit numai la frază,
    cu fraza transcrisă egală cu cea reală."""
    normal = split = None
    skipped = []
    for edition, pdf in editions:
        images, why = prepare(edition, pdf, dpi)
        if why:
            skipped.append(f"{edition.edition}: sărită: {why}")
            continue
        for row, pngs in zip(edition.rows, images):
            if normal is None and len(pngs) == 1 and any(ch.isalpha() for ch in row.note_ro):
                normal = (edition, row, pngs)
            pages = [getattr(png, "page", None) for png in pngs]
            if split is None and None not in pages and len(set(pages)) > 1:  # pe pagini diferite, cunoscute
                split = (edition, row, pngs)
        if normal and split:
            break
    if not (normal and split):
        return [*skipped, "proba are nevoie de un rând cu o imagine și cu o frază în care să schimbe o literă "
                          "și de un rând tăiat între pagini"], False, 0
    changed = normal[1].model_copy(update={"note_ro": altered(normal[1].note_ro)})
    cases = [("obișnuit", "obisnuit", normal[0], normal[1], normal[2], PASSED),
             ("tăiat între pagini", "taiat", split[0], split[1], split[2], PASSED),
             ("referință modificată", "modificat", normal[0], changed, normal[2], DIFFERENT)]
    lines, ok, calls = list(skipped), True, 0
    items = [((name, e, r, want, a), (a, r, pngs, out / "proba" / slug(a.name) / f"{tag}-rand-{r.row:02d}"))
             for a in agents for name, tag, e, r, pngs, want in cases]
    for (name, e, r, want, a), o in parallel(jobs, items):
        calls += o.calls
        good = o.status == want
        if want == DIFFERENT:  # numai litera schimbată: fraza transcrisă este cea reală
            good = good and len(o.diffs) == 1 and o.diffs[0][0] == "fraza" \
                and normalize(o.diffs[0][1]) == normalize(normal[1].note_ro)
        ok = ok and good
        detail = o.reason or "; ".join(f"{k}: {g!r} ≠ {w!r}" for k, g, w in o.diffs)
        lines.append(f"{a.name}, rând {name} ({e.edition}, rândul {r.row}): {o.status}"
                     f"{', ' + detail if detail else ''} — {'cum trebuie' if good else f'GREȘIT (așteptat: {want})'}")
    return lines, ok, calls


def altered(text: str) -> str:
    """Textul cu prima literă înlocuită de alta: o greșeală de o singură literă."""
    for i, ch in enumerate(text):
        if ch.isalpha():
            return text[:i] + ("x" if ch.lower() != "x" else "y") + text[i + 1:]
    raise ValueError("nicio literă de schimbat")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--edition", action="append", help="data ediției, AAAA-LL-ZZ (se poate repeta)")
    which.add_argument("--all", action="store_true", help="toate edițiile din content/mae/")
    which.add_argument("--check-images", action="store_true", help="proba pe fiecare recenzent")
    ap.add_argument("--dpi", type=int, default=150, help="rezoluția decupajelor (implicit 150)")
    ap.add_argument("--jobs", type=int, default=2, help="cereri în paralel (implicit 2)")
    ap.add_argument("--agents", type=Path, default=PROMPTS / "agenti.toml")
    ap.add_argument("--content", type=Path, default=mae.CONTENT)
    ap.add_argument("--pdfs", type=Path, default=mae.RAW)
    ap.add_argument("--out", type=Path, default=OUT, help="unde rămân răspunsurile brute (implicit data/review/mae-c)")
    args = ap.parse_args(argv)
    if args.dpi < 50 or args.jobs < 1:
        ap.error("--dpi cel puțin 50, --jobs cel puțin 1")
    _, agents = load_agents(args.agents)
    for agent in agents:
        try:  # un recenzent căruia nu i se pot da imagini oprește rularea înainte de primul apel
            kind(agent)
        except AgentError as e:
            ap.error(str(e))
    if len({slug(a.name) for a in agents}) != len(agents) or not all(slug(a.name) for a in agents):
        ap.error("recenzenții trebuie să aibă nume care dau foldere diferite (litere și cifre)")
    if unsafe_output(args.out):
        ap.error("--out: ieșirea brută conține decupaje din PDF-urile MAE; în repo, numai sub data/review/ (privat)")
    wanted = set(args.edition) if args.edition else None
    editions, broken = load(args.content, args.pdfs, wanted)
    if wanted:
        unknown = wanted - {str(e.edition) for e, _ in editions} - set(broken)
        if unknown:
            print(f"ediții necunoscute: {', '.join(sorted(unknown))}")
            return 1
    if not editions and not broken:
        print(f"nicio ediție în {args.content}")
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("%Y%m%d-%H%M%S-"), dir=args.out))
    started = time.monotonic()
    print(f"recenzenți: {', '.join(a.name for a in agents)}; {args.dpi} dpi; {args.jobs} în paralel; brut: {out}")
    if args.check_images:
        lines, ok, calls = probe(editions, agents, args.dpi, args.jobs, out)
        lines = [f"{e}: sărită: {why}" for e, why in broken.items()] + lines
    else:
        results, problems, calls = run(editions, agents, args.dpi, args.jobs, out)
        lines, ok = report(results, broken | problems)
    print("\n".join(lines))
    print(f"timp: {time.monotonic() - started:.0f} s; apeluri: {calls}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
