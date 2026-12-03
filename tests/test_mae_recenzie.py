"""A treia verificare a edițiilor MAE (pipeline/mae_recenzie.py), fără apeluri reale de model: recenzenții sunt
înlocuiți cu un script Python care scrie evenimentele unui CLI, iar decupajele cu PNG-uri de probă."""

import io
import json
import os
import shlex
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pytest

from pipeline import mae, mae_recenzie, mae_sheet
from pipeline.mae_recenzie import DIFFERENT, INCOMPLETE, PASSED
from pipeline.models import Source, Stage
from pipeline.summarize import Agent, AgentError
from tests.test_mae_pdfium import synthetic  # noqa: F401  # fixture: anexa sintetică, tipărită de Chromium

NOTE = "Toate măsurile naționale de transpunere au fost comunicate Comisiei."


def row(n=1, case="INFR(2024)0127", claim="Transpunere totală", note=NOTE) -> mae.MaeRow:
    return mae.MaeRow(row=n, case=case, directive="2023/959", celex="32023L0959",
                      stage_ro="Etapa I a fazei precontencioase – punere în întârziere", stage=Stage.formal_notice,
                      claim=claim, note_ro=note)


def answer(**kw) -> dict:
    return {"rand": "1", "cauza": "2024/0127", "situatia": "Transpunere totală", "fraza": NOTE} | kw


# --- parsarea și comparația -------------------------------------------------------------------------------


def png(data: bytes, page: int) -> mae_sheet.Png:
    """Un decupaj fals, cu pagina lui."""
    p = mae_sheet.Png(data)
    p.page = page
    return p

def test_an_exact_transcription_passes():
    assert mae_recenzie.check_answer(answer(), row()).status == PASSED


def test_the_comparison_normalizes_only_what_pdfium_normalizes():
    # ş/ţ cu sedilă, spații în plus, „Cauza” rămas în față, numărul rândului cu punct sau ca număr
    got = answer(rand="1.", cauza="Cauza 2024/0127", fraza="Toate  măsurile naţionale de transpunere au fost comunicate Comisiei.")
    assert mae_recenzie.check_answer(got, row()).status == PASSED
    assert mae_recenzie.check_answer(answer(rand=1), row()).status == PASSED


@pytest.mark.parametrize(("key", "value"), [
    ("rand", "7"), ("cauza", "2024/0172"), ("situatia", "Transpunere parțială"),
    ("fraza", "Toate măsurile naționale de transpunere au fost comunicate Comisiei"),  # fără punct
    ("fraza", "Toate masurile naționale de transpunere au fost comunicate Comisiei."),  # fără diacritic
])
def test_one_wrong_character_makes_the_row_different(key, value):
    outcome = mae_recenzie.check_answer(answer(**{key: value}), row())
    assert outcome.status == DIFFERENT
    assert [k for k, *_ in outcome.diffs] == [key]


def test_a_changed_reference_is_caught():
    # rândul modificat intenționat din --check-images: aceeași transcriere, referința cu o literă schimbată
    outcome = mae_recenzie.check_answer(answer(), row(note=mae_recenzie.altered(NOTE)))
    assert outcome.status == DIFFERENT and outcome.diffs == [("fraza", NOTE, "x" + NOTE[1:])]
    assert mae_recenzie.altered("Xa") == "ya" and mae_recenzie.altered("1. ab") == "1. xb"


@pytest.mark.parametrize("bad", [answer(fraza=None), answer(cauza=2024), answer(rand=True),
                                 answer(situatia=["Transpunere totală"])])
def test_a_missing_value_is_incomplete_not_different(bad):
    outcome = mae_recenzie.check_answer(bad, row())
    assert outcome.status == INCOMPLETE and outcome.reason.startswith("răspuns incomplet")


@pytest.mark.parametrize("bad", [answer(rand=""), answer(rand="unu"), answer(cauza="?"), answer(cauza="2024/127"),
                                 answer(situatia="nu știu"), answer(situatia="Transpunere")])
def test_a_transcription_without_the_field_shape_is_incomplete(bad):
    outcome = mae_recenzie.check_answer(bad, row())
    assert outcome.status == INCOMPLETE and outcome.reason.startswith("transcriere fără forma cerută")


def test_an_empty_sentence_must_be_transcribed_as_empty():
    assert mae_recenzie.check_answer(answer(fraza=""), row(note="")).status == PASSED
    assert mae_recenzie.check_answer(answer(fraza="Ceva."), row(note="")).status == DIFFERENT


def test_the_answer_must_be_exactly_one_object_with_the_four_keys():
    good = json.dumps(answer(), ensure_ascii=False)
    assert mae_recenzie.parse_answer(good) == answer()
    assert mae_recenzie.parse_answer(f"```json\n{good}\n```") == answer()
    for bad in ["Iată transcrierea: " + good, good + " gata", json.dumps(answer() | {"extra": 1}),
                json.dumps({k: v for k, v in answer().items() if k != "fraza"}),
                '{"rand": "1", "rand": "2", "cauza": "2024/0127", "situatia": "Netranspunere", "fraza": ""}',
                "[1, 2]", ""]:
        with pytest.raises(AgentError):
            mae_recenzie.parse_answer(bad)


# --- comenzile și evenimentele ----------------------------------------------------------------------------

def test_the_real_reviewer_commands_get_one_output_format(tmp_path):
    from pipeline.summarize import load_agents

    _, reviewers = load_agents()
    commands = {mae_recenzie.kind(a): mae_recenzie.image_command(a, [tmp_path / "rand-1.png"]) for a in reviewers}
    claude = commands["claude"]
    assert claude.count("--output-format") == 1 and claude[claude.index("--output-format") + 1] == "stream-json"
    assert "text" not in claude
    assert commands["codex"].count("--json") == 1 and commands["codex"][-1] == "-"


def test_the_commands_are_isolated(tmp_path):
    files = [tmp_path / "rand-1.png", tmp_path / "rand-2.png"]
    claude = mae_recenzie.image_command(Agent("F", ["claude", "-p", "--model", "m"]), files)
    assert claude[:4] == ["claude", "-p", "--model", "m"]
    assert {"--restricted", "--strict-mcp-config"} <= set(claude) and claude[claude.index("--tools") + 1] == "Read"
    assert claude[claude.index("--output-format") + 1] == "stream-json"
    codex = mae_recenzie.image_command(Agent("A", ["codex", "exec", "--model", "m", "--sandbox", "read-only", "-"]), files)
    assert codex[:4] == ["codex", "exec", f"--image={files[0]}", f"--image={files[1]}"] and codex[-5:] == \
        ["--model", "m", "--sandbox", "read-only", "-"]
    disabled = {codex[i + 1] for i, x in enumerate(codex) if x == "--disable"}
    assert {"shell_tool", "unified_exec", "apps", "plugins", "browser_use"} <= disabled
    assert {"--ignore-user-config", "--json", "--ephemeral"} <= set(codex) and 'web_search="disabled"' in codex
    with pytest.raises(AgentError):
        mae_recenzie.image_command(Agent("G", ["agy", "-p"]), files)
    with pytest.raises(AgentError, match="arg"):  # instrucțiunile merg numai pe stdin
        mae_recenzie.kind(Agent("F", ["claude", "-p"], prompt_as_arg=True))


IMAGE = [{"type": "image", "source": {"type": "base64", "data": "iVBORw0K", "media_type": "image/png"}}]


def claude_events(*tool_uses, result=None, subtype="success", failed=()) -> str:
    """Evenimentele stream-json ale lui claude: fiecare unealtă cu rezultatul ei (o eroare pentru `failed`)."""
    lines = [{"type": "system", "subtype": "init"}]
    for i, (name, path) in enumerate(tool_uses):
        lines.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": f"t{i}", "name": name, "input": {"file_path": str(path)}}]}})
        lines.append({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": f"t{i}", "is_error": path in failed, "content": IMAGE}]}})
    lines.append({"type": "result", "subtype": subtype, "is_error": subtype != "success", "result": result})
    return "\n".join(json.dumps(x) for x in lines)


def codex_events(*items, completed=True) -> str:
    lines = [{"type": "thread.started"}, {"type": "turn.started"}]
    lines += [{"type": "item.completed", "item": it} for it in items]
    return "\n".join(json.dumps(x) for x in [*lines, *([{"type": "turn.completed"}] if completed else [])])


def test_claude_may_read_only_the_row_images(tmp_path):
    files = [tmp_path / "rand-1.png"]
    assert mae_recenzie.final_text("claude", claude_events(("Read", files[0]), result="{}"), files) == "{}"
    # rand-2.png nu există la un rând cu o imagine, dar e în folderul rândului: nu vede nimic în plus
    extra = tmp_path / "rand-2.png"
    assert mae_recenzie.final_text("claude", claude_events(("Read", files[0]), ("Read", extra), result="{}",
                                                           failed=(extra,)), files) == "{}"
    for bad in [("Read", tmp_path.parent / "content.yaml"), ("Read", tmp_path / "sub" / "x.png"),
                ("Read", tmp_path / ".." / tmp_path.name / ".." / "x.yaml"), ("Bash", files[0]), ("Read", "")]:
        with pytest.raises(AgentError, match="unealtă"):
            mae_recenzie.final_text("claude", claude_events(bad, result="{}"), files)
    with pytest.raises(AgentError, match="rezultat"):
        mae_recenzie.final_text("claude", claude_events(("Read", files[0]), result="x", subtype="error_max_turns"), files)
    with pytest.raises(AgentError, match="niciun răspuns"):
        mae_recenzie.final_text("claude", claude_events(("Read", files[0])), files)
    server_tool = json.dumps({"type": "assistant", "message": {"content": [
        {"type": "server_tool_use", "id": "s", "name": "Read", "input": {"file_path": str(files[0])}}]}})
    with pytest.raises(AgentError, match="unealtă"):
        mae_recenzie.final_text("claude", server_tool + "\n" + claude_events(("Read", files[0]), result="{}"), files)
    for odd in ['{"type": "assistant", "message": {"content": ["text"]}}',
                '{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {"file_path": 3}}]}}',
                '{"type": "assistant", "message": "x"}']:
        with pytest.raises(AgentError):
            mae_recenzie.final_text("claude", odd + "\n" + claude_events(("Read", files[0]), result="{}"), files)


def test_claude_must_read_every_image_of_the_row(tmp_path):
    files = [tmp_path / "rand-1.png", tmp_path / "rand-2.png"]
    with pytest.raises(AgentError, match="necitite: rand-1.png, rand-2.png"):
        mae_recenzie.final_text("claude", claude_events(result="{}"), files)  # niciun Read
    with pytest.raises(AgentError, match="necitite: rand-2.png"):
        mae_recenzie.final_text("claude", claude_events(("Read", files[0]), result="{}"), files)  # numai prima
    with pytest.raises(AgentError, match="necitite: rand-2.png"):
        mae_recenzie.final_text("claude", claude_events(("Read", files[0]), ("Read", files[1]), result="{}",
                                                        failed=(files[1],)), files)  # a doua a eșuat
    both = claude_events(("Read", files[0]), ("Read", files[1]), result="{}")
    assert mae_recenzie.final_text("claude", both, files) == "{}"


def test_a_read_is_confirmed_only_by_the_cli_for_a_pending_request(tmp_path):
    files = [tmp_path / "rand-1.png"]
    use = {"type": "tool_use", "id": "t0", "name": "Read", "input": {"file_path": str(files[0])}}
    ok = {"type": "tool_result", "tool_use_id": "t0", "content": IMAGE}
    final = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "{}"})

    def stream(*events):
        return "\n".join([*(json.dumps({"type": t, "message": {"content": c}}) for t, c in events), final])
    assert mae_recenzie.final_text("claude", stream(("assistant", [use]), ("user", [ok])), files) == "{}"
    for bad in [stream(("assistant", [use, ok])),  # confirmarea scrisă de model, nu de CLI
                stream(("assistant", [use | {"id": None}]), ("user", [ok | {"tool_use_id": None}])),  # fără id
                stream(("user", [ok]), ("assistant", [use])),  # confirmarea înaintea cererii
                stream(("assistant", [use]), ("user", [ok | {"tool_use_id": "alt"}])),
                stream(("assistant", [use]), ("user", [ok | {"content": []}])),  # rezultat gol
                stream(("assistant", [use]), ("user", [ok | {"content": "text"}])),
                stream(("assistant", [use]), ("user", [ok | {"content": [{"type": "image", "source": {}}]}])),
                stream(("assistant", [use]), ("user", [ok | {"content": [{"type": "image", "source": {"data": True}}]}])),
                stream(("assistant", [use]), ("user", [ok | {"content": [{"type": "image", "source": {"data": "  "}}]}]))]:
        with pytest.raises(AgentError, match="necitite"):
            mae_recenzie.final_text("claude", bad, files)
    with pytest.raises(AgentError, match="unealtă"):  # o cerere de unealtă în mesajul „user”
        mae_recenzie.final_text("claude", stream(("user", [use])), files)


def test_a_read_after_the_answer_does_not_count(tmp_path):
    files = [tmp_path / "rand-1.png"]
    early = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "{}"})
    with pytest.raises(AgentError, match="necitite"):
        mae_recenzie.final_text("claude", early + "\n" + claude_events(("Read", files[0])), files)


def test_relative_paths_are_resolved_from_the_reviewer_folder(tmp_path):
    folder = tmp_path / "rand"
    folder.mkdir()
    files = [folder / "rand-1.png"]
    assert mae_recenzie.final_text("claude", claude_events(("Read", "rand-1.png"), result="{}"), files) == "{}"
    with pytest.raises(AgentError, match="unealtă"):
        mae_recenzie.final_text("claude", claude_events(("Read", "../rand-1.png"), result="{}"), files)
    with pytest.raises(mae_recenzie.IsolationError):  # o cale cu octet nul nu e în folderul rândului
        mae_recenzie.final_text("claude", claude_events(("Read", "rand-\x00.png"), result="{}"), files)
    with pytest.raises(AgentError, match="nu e JSON"):
        mae_recenzie.final_text("claude", "{}\nnu json", files)


def test_codex_may_not_run_any_tool(tmp_path):
    msg = {"type": "agent_message", "text": "{}"}
    assert mae_recenzie.final_text("codex", codex_events({"type": "reasoning"}, msg), []) == "{}"
    for tool in [{"type": "command_execution", "command": "cat content/mae/x.yaml"},
                 {"type": "mcp_tool_call", "tool": "list_mcp_resources"}, {"type": "web_search"}]:
        with pytest.raises(AgentError, match="unealtă"):
            mae_recenzie.final_text("codex", codex_events(tool, msg), [])
    with pytest.raises(AgentError, match="eroare"):
        mae_recenzie.final_text("codex", codex_events(msg) + '\n{"type": "turn.failed"}', [])
    with pytest.raises(AgentError, match="tura nu s-a încheiat"):  # fluxul oprit după mesaj, chiar cu codul 0
        mae_recenzie.final_text("codex", codex_events(msg, completed=False), [])
    second_turn = codex_events(msg) + "\n" + json.dumps({"type": "turn.started"}) + "\n" + json.dumps({"type": "turn.completed"})
    with pytest.raises(AgentError, match="niciun răspuns"):  # ultima tură n-a dat un răspuns
        mae_recenzie.final_text("codex", second_turn, [])
    with pytest.raises(mae_recenzie.IsolationError):  # un element de formă necunoscută: nu e un mesaj
        mae_recenzie.final_text("codex", '{"type": "item.completed", "item": "x"}', [])
    # o eroare raportată ca element e o eroare de moment (se reîncearcă), nu o unealtă
    with pytest.raises(AgentError, match="eroare") as caught:
        mae_recenzie.final_text("codex", codex_events({"type": "error", "message": "reconectare"}, msg), [])
    assert not isinstance(caught.value, mae_recenzie.IsolationError)
    line_sep = "\n".join(json.dumps(x, ensure_ascii=False) for x in [
        {"type": "turn.started"}, {"type": "item.completed", "item": {"type": "agent_message", "text": "a\u2028b"}},
        {"type": "turn.completed"}])
    assert "\u2028" in line_sep  # caracterul literal, nu secvența \\u2028
    assert mae_recenzie.final_text("codex", line_sep, []) == "a\u2028b"  # U+2028 nu taie evenimentul


def test_the_prompt_names_the_images_and_never_the_reference(tmp_path):
    files = [tmp_path / "rand-1.png", tmp_path / "rand-2.png"]
    text = mae_recenzie.prompt(files, "claude")
    assert "rand-1.png, rand-2.png" in text and "unealta Read" in text and "{imagini}" not in text
    assert "INFR" not in text and NOTE not in text
    assert "atașate" in mae_recenzie.prompt(files, "codex")


# --- apelurile, cu un recenzent fals ----------------------------------------------------------------------

FAKE = """
import json, os, subprocess, sys, time
sys.stdin.read()
entries = sorted(os.listdir("."))
files = [f for f in entries if f.endswith(".png")]
log = os.environ.get("MAE_FAKE_LOG")
if log:
    with open(log, "a") as f:
        f.write(json.dumps({"entries": entries, "cwd": os.getcwd(), "pwd": os.environ.get("PWD")}) + "\\n")
mode = os.environ.get("MAE_FAKE", "ok")
if mode == "fail":
    sys.exit(3)
if mode == "sleep":
    time.sleep(30)
if mode == "child":  # un copil care ține ieșirea deschisă și își scrie PID-ul
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    open(os.environ["MAE_FAKE_PID"], "w").write(str(child.pid))
    time.sleep(60)
answer = {"rand": os.environ.get("MAE_FAKE_ROW", "1"), "cauza": "2024/0127", "situatia": "Transpunere totală",
          "fraza": "Toate măsurile naționale de transpunere au fost comunicate Comisiei."}
text = "nu pot citi imaginea" if mode == "text" else json.dumps(answer, ensure_ascii=False)
read = [] if mode == "noread" else files
events = [{"type": "assistant", "message": {"content": [
    {"type": "tool_use", "id": f"t{i}", "name": "Read", "input": {"file_path": os.path.abspath(f)}}
    for i, f in enumerate(read)]}},
          {"type": "user", "message": {"content": [
    {"type": "tool_result", "tool_use_id": f"t{i}", "content": [{"type": "image", "source": {"data": "x"}}]}
    for i, _ in enumerate(read)]}}]
if mode in ("escape", "escape-fail"):
    events.append({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "x", "name": "Read", "input": {"file_path": "/etc/hosts"}}]}})
events.append({"type": "result", "subtype": "success", "is_error": False, "result": text})
print("\\n".join(json.dumps(e, ensure_ascii=False) for e in events))
if mode == "escape-fail":
    sys.exit(1)
"""


@pytest.fixture
def fake(tmp_path, monkeypatch):
    script = tmp_path / "fake.py"
    script.write_text(FAKE)
    # kind() recunoaște claude după numele executabilului: un „claude” care pornește scriptul
    exe = tmp_path / "bin" / "claude"
    exe.parent.mkdir()
    exe.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(script))}\n")
    exe.chmod(0o755)
    monkeypatch.setenv("MAE_FAKE_LOG", str(tmp_path / "log.jsonl"))
    return Agent("Fals", [str(exe), "-p"])


def calls_log(tmp_path) -> list[dict]:
    return [json.loads(x) for x in (tmp_path / "log.jsonl").read_text().splitlines()]


def test_a_row_is_reviewed_in_a_folder_with_only_its_images(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("PWD", str(tmp_path))
    raw = tmp_path / "out" / "rand-01"
    outcome = mae_recenzie.review_row(fake, row(), [b"png-a", b"png-b"], raw)
    assert outcome.status == PASSED and outcome.calls == 1
    seen = calls_log(tmp_path)[0]
    assert seen["entries"] == ["rand-1.png", "rand-2.png"]  # tot ce e în folder, nu numai PNG-urile
    assert Path(seen["pwd"]).resolve() == Path(seen["cwd"]).resolve() != tmp_path.resolve()  # nici PWD nu mai arată folderul de pornire
    assert "# cod: 0" in (tmp_path / "out" / "rand-01-1.txt").read_text()


@pytest.mark.parametrize(("mode", "reason"), [("fail", "codul 3"), ("text", "răspuns invalid"),
                                              ("noread", "răspuns invalid: imagini necitite")])
def test_a_failing_reviewer_is_retried_then_incomplete(fake, tmp_path, monkeypatch, mode, reason):
    monkeypatch.setenv("MAE_FAKE", mode)
    outcome = mae_recenzie.review_row(fake, row(), [b"png"], tmp_path / "rand-01")
    assert outcome.status == INCOMPLETE and outcome.reason.startswith(reason) and outcome.calls == 2
    assert (tmp_path / "rand-01-2.txt").exists()


def test_leaving_the_images_is_not_retried(fake, tmp_path, monkeypatch):
    # o a doua încercare reușită nu poate șterge faptul că prima a ieșit din izolare
    monkeypatch.setenv("MAE_FAKE", "escape")
    outcome = mae_recenzie.review_row(fake, row(), [b"png"], tmp_path / "rand-01")
    assert outcome.status == INCOMPLETE and outcome.reason.startswith("răspuns invalid: unealtă") and outcome.calls == 1
    assert not (tmp_path / "rand-01-2.txt").exists() and (tmp_path / "rand-01-1.txt").exists()


def test_a_tool_is_found_in_an_interrupted_or_malformed_stream(tmp_path):
    files = [tmp_path / "rand-1.png"]
    bash = json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "b", "name": "Bash", "input": {"command": "cat content/mae/x.yaml"}}]}})
    odd = json.dumps({"type": "assistant", "message": {"content": [{"fara": "tip"}, 3]}})
    assert "Bash" in mae_recenzie.isolation("claude", "nu json\n" + odd + "\n" + bash, files)
    started = json.dumps({"type": "item.started", "item": {"type": "command_execution", "command": "cat x"}})
    assert "command_execution" in mae_recenzie.isolation("codex", started, [])
    for odd in ([], ["command_execution"], {"a": 1}, None, 3):  # un tip care nu e șir: element necunoscut
        assert mae_recenzie.isolation("codex", json.dumps({"type": "item.started", "item": {"type": odd}}), [])
    assert mae_recenzie.isolation("claude", claude_events(("Read", files[0]), result="{}"), files) is None


def test_leaving_the_images_wins_over_a_failed_exit(fake, tmp_path, monkeypatch):
    # prima încercare iese din izolare și se termină cu un cod nenul: nu se mai încearcă a doua oară
    monkeypatch.setenv("MAE_FAKE", "escape-fail")
    outcome = mae_recenzie.review_row(fake, row(), [b"png"], tmp_path / "rand-01")
    assert outcome.status == INCOMPLETE and "unealtă în afara imaginilor" in outcome.reason and outcome.calls == 1


def test_the_partial_output_of_a_timeout_is_kept(monkeypatch, tmp_path):
    # recenzentul expiră și un descendent ține ieșirea deschisă și după oprire: ce scrisese tot e căutat
    leak = json.dumps({"type": "item.started", "item": {"type": "command_execution", "command": "cat x"}})

    class Stuck:
        pid = 0
        returncode = None

        def __init__(self, *a, **k):
            self.n = 0

        def communicate(self, *a, **k):
            self.n += 1
            raise subprocess.TimeoutExpired("codex", 1, output=leak.encode() if self.n == 1 else None)
    monkeypatch.setattr(mae_recenzie.subprocess, "Popen", Stuck)
    monkeypatch.setattr(mae_recenzie, "_kill", lambda proc: None)
    monkeypatch.setattr(mae_recenzie, "_reap", lambda proc: None)
    out, _, code, failure = mae_recenzie.call(["codex"], "", str(tmp_path), [0])
    assert out == leak and code is None and failure.startswith("timeout")
    outcome = mae_recenzie.review_row(Agent("A", ["codex", "exec", "-"]), row(), [b"png"], tmp_path / "rand-01")
    assert outcome.status == INCOMPLETE and "unealtă" in outcome.reason and outcome.calls == 1


def test_deeply_nested_json_is_an_invalid_answer(tmp_path):
    with pytest.raises(AgentError):
        mae_recenzie.parse_answer("[" * 100000)
    with pytest.raises(AgentError):
        mae_recenzie.final_text("claude", "[" * 100000, [tmp_path / "rand-1.png"])


def test_a_timeout_kills_the_whole_process_group(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("MAE_FAKE", "child")
    monkeypatch.setenv("MAE_FAKE_PID", str(tmp_path / "child.pid"))
    monkeypatch.setattr(mae_recenzie, "TIMEOUT", 2)
    monkeypatch.setattr(mae_recenzie, "TRIES", 1)
    outcome = mae_recenzie.review_row(fake, row(), [b"png"], tmp_path / "rand-01")
    assert outcome.status == INCOMPLETE and outcome.reason.startswith("timeout") and outcome.calls == 1
    pid = int((tmp_path / "child.pid").read_text())
    assert gone(pid)  # copilul care ținea ieșirea deschisă a fost oprit odată cu grupul


def gone(pid: int) -> bool:
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    return False


def test_a_reviewer_that_does_not_start_is_not_counted_as_a_call(tmp_path):
    outcome = mae_recenzie.review_row(Agent("Lipsă", [str(tmp_path / "nu-exista" / "claude"), "-p"]), row(), [b"png"],
                                      tmp_path / "rand-01")
    assert outcome.status == INCOMPLETE and outcome.reason.startswith("nu a pornit") and outcome.calls == 0


def test_a_missing_image_is_incomplete_without_a_call(fake, tmp_path):
    outcome = mae_recenzie.review_row(fake, row(), [], tmp_path / "rand-01")
    assert outcome == mae_recenzie.Outcome(INCOMPLETE, reason="imagine lipsă", calls=0)


def test_an_unexpected_error_is_incomplete_not_a_crash(fake, tmp_path):
    blocked = tmp_path / "fisier"
    blocked.write_text("")  # folderul pentru ieșirea brută nu se poate crea
    outcome = mae_recenzie.review_row(fake, row(), [b"png"], blocked / "rand-01")
    assert outcome.status == INCOMPLETE and outcome.reason.startswith(("FileExistsError", "NotADirectoryError"))
    assert outcome.calls == len(calls_log(tmp_path)) == 1  # apelul făcut e numărat și pe calea erorii


def edition(rows, sha="0" * 64, declared=None) -> mae.MaeEdition:
    return mae.MaeEdition(edition=date(2026, 9, 30), title="Anexa", declared=len(rows) if declared is None else declared,
                          sha256=sha, source=Source(label="MAE", url="https://www.mae.ro/", retrieved=date(2026, 10, 1)),
                          rows=rows)


def test_an_edition_without_its_pdf_is_incomplete_on_every_row(fake, tmp_path):
    results, problems, calls = mae_recenzie.run([(edition([row(1), row(2, case="INFR(2024)0128")]), None)], [fake],
                                                150, 1, tmp_path)
    outcomes = [o for _, o in results[("2026-09-30", "Fals")]]
    assert calls == 0 and all(o.status == INCOMPLETE and "lipsește" in o.reason for o in outcomes)
    lines, ok = mae_recenzie.report(results, problems)
    assert not ok and "total, Fals: trecute 0/2" in lines and lines[0].startswith("2026-09-30: neîncheiată")


@pytest.mark.parametrize(("e", "why"), [
    (edition([], declared=39), "niciun rând"),
    (edition([row(1)], declared=39), "declarate"),
    (edition([row(1), row(1, case="INFR(2024)0128")]), "numerotate"),
    (edition([row(1, case="2024/0127")]), "număr de cauză"),
])
def test_an_edition_that_fails_its_own_checks_is_not_reviewed(fake, tmp_path, monkeypatch, e, why):
    monkeypatch.setattr(mae_recenzie, "row_pngs", lambda pdf, dpi: [[b"a"]] * len(e.rows))
    results, problems, calls = mae_recenzie.run([(e, tmp_path / "x.pdf")], [fake], 150, 1, tmp_path)
    assert calls == 0 and why in problems["2026-09-30"]
    assert mae_recenzie.report(results, problems)[1] is False


def test_the_report_passes_only_when_every_row_passed_at_every_reviewer(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(mae_recenzie, "row_pngs", lambda pdf, dpi: [[png(b"a", 1)], [png(b"b", 1), png(b"c", 2)]])
    pdf = tmp_path / "x.pdf"
    two = edition([row(1), row(2, case="INFR(2024)0128")])
    results, problems, calls = mae_recenzie.run([(two, pdf)], [fake], 150, 2, tmp_path / "out")
    lines, ok = mae_recenzie.report(results, problems)
    # recenzentul fals spune mereu „rândul 1, cauza 2024/0127”, deci rândul 2 iese diferit la amândouă
    assert calls == 2 and not ok
    assert lines[0] == "2026-09-30, Fals: trecute 1/2, diferit: 1"
    assert lines[1].startswith("  rândul 2, rand:") and lines[2].startswith("  rândul 2, cauza:")
    assert sorted(p.name for p in (tmp_path / "out" / "2026-09-30" / "fals").iterdir()) == ["rand-01-1.txt", "rand-02-1.txt"]
    monkeypatch.setattr(mae_recenzie, "row_pngs", lambda pdf, dpi: [[b"a"]])
    results, problems, _ = mae_recenzie.run([(edition([row(1)]), pdf)], [fake], 150, 1, tmp_path)
    assert mae_recenzie.report(results, problems)[1] is True


def test_a_crop_count_that_differs_from_the_yaml_is_incomplete(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(mae_recenzie, "row_pngs", lambda pdf, dpi: [[b"a"]])
    two = edition([row(1), row(2, case="INFR(2024)0128")])
    results, problems, calls = mae_recenzie.run([(two, tmp_path / "x.pdf")], [fake], 150, 1, tmp_path)
    assert calls == 0 and problems == {"2026-09-30": "decupaje: 1; rânduri în YAML: 2"}


def test_an_unreadable_pdf_is_skipped_and_its_edition_has_no_pdf(tmp_path, capsys):
    (tmp_path / "content").mkdir()
    (tmp_path / "pdfs").mkdir()
    (tmp_path / "pdfs" / "a.pdf").mkdir()  # read_bytes ridică IsADirectoryError
    (tmp_path / "content" / "2026-09-30.yaml").write_text(json.dumps(edition([row(1)]).model_dump(mode="json")))
    assert mae_recenzie.load(tmp_path / "content", tmp_path / "pdfs") == ([(edition([row(1)]), None)], {})
    assert "nu se poate citi" in capsys.readouterr().out


def test_a_broken_yaml_does_not_stop_the_other_editions(tmp_path):
    (tmp_path / "pdfs").mkdir()
    good = edition([row(1)])
    (tmp_path / "2026-09-30.yaml").write_text(json.dumps(good.model_dump(mode="json")))
    (tmp_path / "2026-08-31.yaml").write_text("rows: [")
    (tmp_path / "2026-07-31.yaml").write_text(json.dumps(good.model_dump(mode="json")))  # altă dată în nume
    editions, broken = mae_recenzie.load(tmp_path, tmp_path / "pdfs")
    assert editions == [(good, None)] and set(broken) == {"2026-08-31", "2026-07-31"}
    assert "din numele fișierului" in broken["2026-07-31"]
    # cu --edition se încarcă numai ce s-a cerut: august stricat nu oprește septembrie
    assert mae_recenzie.load(tmp_path, tmp_path / "pdfs", {"2026-09-30"}) == ([(good, None)], {})


def test_the_probe_needs_the_changed_row_to_differ_only_by_the_changed_letter(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(mae_recenzie, "row_pngs", lambda pdf, dpi: [[png(b"a", 1)], [png(b"b", 1), png(b"c", 2)]])
    monkeypatch.setenv("MAE_FAKE_ROW", "1")
    e = edition([row(1), row(2, case="INFR(2024)0128")])
    missing = edition([row(1)], sha="1" * 64).model_copy(update={"edition": date(2026, 10, 31)})
    lines, ok, calls = mae_recenzie.probe([(missing, None), (e, tmp_path / "x.pdf")], [fake], 150, 1, tmp_path)
    # ediția fără PDF e sărită; rândul tăiat (2) iese diferit, fiindcă falsul spune mereu rândul 1
    assert calls == 3 and not ok and lines[0].startswith("2026-10-31: sărită")
    assert lines[1].endswith("cum trebuie") and "GREȘIT" in lines[2] and lines[3].endswith("cum trebuie")


def test_the_probe_rejects_an_invented_sentence_on_the_changed_row(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(mae_recenzie, "row_pngs", lambda pdf, dpi: [[png(b"a", 1)], [png(b"b", 1), png(b"c", 2)]])
    e = edition([row(1), row(1, case="INFR(2024)0128")]).model_copy(update={"declared": 2})
    real = mae_recenzie.review_row
    answers = iter([None, None, "inventată"])

    def review(agent, r, pngs, raw):
        o = real(agent, r, pngs, raw)
        invented = next(answers)
        if invented:  # al treilea răspuns: altă frază decât cea reală, deci tot „diferit” numai la frază
            o = mae_recenzie.Outcome(DIFFERENT, [("fraza", invented, r.note_ro)], calls=o.calls)
        return o
    monkeypatch.setattr(mae_recenzie, "review_row", review)
    monkeypatch.setattr(mae, "check", lambda e: None)  # cele două rânduri cu numărul 1, ca falsul să le treacă
    lines, ok, _ = mae_recenzie.probe([(e, tmp_path / "x.pdf")], [fake], 150, 1, tmp_path)
    assert not ok and "GREȘIT" in lines[2]


def test_the_probe_picks_a_sentence_with_a_letter_to_change(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(mae_recenzie, "row_pngs", lambda pdf, dpi: [[png(b"a", 1)], [png(b"b", 1)], [png(b"c", 1), png(b"d", 2)]])
    e = edition([row(1, note="—"), row(2, case="INFR(2024)0128"), row(3, case="INFR(2024)0129")])
    seen = []
    monkeypatch.setattr(mae_recenzie, "parallel", lambda jobs, items: seen.extend(items) or [])
    mae_recenzie.probe([(e, tmp_path / "x.pdf")], [fake], 150, 1, tmp_path)
    assert [meta[2].row for meta, _ in seen] == [2, 3, 2]  # nu rândul 1, a cărui frază n-are litere


def test_the_probe_fails_without_a_split_row(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(mae_recenzie, "row_pngs", lambda pdf, dpi: [[b"a"]])
    lines, ok, calls = mae_recenzie.probe([(edition([row(1)]), tmp_path / "x.pdf")], [fake], 150, 1, tmp_path)
    assert not ok and calls == 0 and "tăiat" in lines[-1]


def test_every_run_gets_its_own_folder(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(mae_recenzie, "load_agents", lambda path: (None, []))
    monkeypatch.setattr(mae_recenzie, "load", lambda c, p, w: ([(edition([row(1)]), None)], {}))
    monkeypatch.setattr(mae_recenzie, "run", lambda eds, ags, dpi, jobs, out: (seen.append(out), ({}, {}, 0))[1])
    for _ in range(2):
        assert mae_recenzie.main(["--all", "--out", str(tmp_path)]) == 1  # niciun rezultat: nu trece
    assert len(set(seen)) == 2 and all(p.parent == tmp_path and p.is_dir() for p in seen)


def test_row_pngs_crops_one_image_per_row_and_two_for_a_split_row(synthetic):  # noqa: F811
    pytest.importorskip("pdfplumber")
    crops = mae_sheet.row_pngs(synthetic, 100)
    assert [len(c) for c in crops] == [1, 1, 2, 1]  # rândul 3 continuă pe pagina 2
    assert all(png.startswith(b"\x89PNG") for c in crops for png in c)
    sharper = mae_sheet.row_pngs(synthetic, 200)
    assert len(sharper[0][0]) > len(crops[0][0])  # rezoluția e parametru
    assert mae_sheet.row_images(synthetic)[2][1].startswith("data:image/png;base64,")


@pytest.fixture(autouse=True)
def _not_stopped():
    yield
    mae_recenzie._STOP.clear()  # o întrerupere dintr-un test nu le oprește pe celelalte


def test_ctrl_c_cancels_the_queue_and_kills_the_live_reviewers(fake, tmp_path, monkeypatch):
    import signal
    import threading

    monkeypatch.setenv("MAE_FAKE", "child")
    monkeypatch.setenv("MAE_FAKE_PID", str(tmp_path / "child.pid"))
    monkeypatch.setattr(mae_recenzie, "row_pngs", lambda pdf, dpi: [[b"a"]] * 6)
    six = edition([row(i, case=f"INFR(2024){i:04d}") for i in range(1, 7)])
    pid_file = tmp_path / "child.pid"

    def interrupt():  # după ce primul recenzent a pornit și și-a pornit copilul
        for _ in range(200):
            if pid_file.exists() and pid_file.read_text():
                break
            time.sleep(0.05)
        signal.raise_signal(signal.SIGINT)
    threading.Thread(target=interrupt, daemon=True).start()
    started = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        mae_recenzie.run([(six, tmp_path / "x.pdf")], [fake], 150, 1, tmp_path / "out")
    assert time.monotonic() - started < 10  # nu așteaptă cele șase rânduri de câte 60 s
    time.sleep(1)
    assert len(calls_log(tmp_path)) == 1  # numai primul rând pornise; restul cozii s-a anulat
    assert gone(int((tmp_path / "child.pid").read_text()))


def test_ctrl_c_while_submitting_still_stops_everything(fake, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setenv("MAE_FAKE", "child")
    monkeypatch.setenv("MAE_FAKE_PID", str(tmp_path / "child.pid"))
    monkeypatch.setattr(mae_recenzie, "row_pngs", lambda pdf, dpi: [[b"a"]] * 3)

    class Interrupted(ThreadPoolExecutor):
        def submit(self, *args, **kwargs):  # al doilea submit: după ce primul recenzent a pornit
            if getattr(self, "n", 0) == 1:
                for _ in range(200):
                    if (tmp_path / "child.pid").exists() and (tmp_path / "child.pid").read_text():
                        break
                    time.sleep(0.05)
                raise KeyboardInterrupt
            self.n = getattr(self, "n", 0) + 1
            return super().submit(*args, **kwargs)
    monkeypatch.setattr(mae_recenzie, "ThreadPoolExecutor", Interrupted)
    three = edition([row(i, case=f"INFR(2024){i:04d}") for i in range(1, 4)])
    started = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        mae_recenzie.run([(three, tmp_path / "x.pdf")], [fake], 150, 1, tmp_path / "out")
    assert time.monotonic() - started < 15
    assert len(calls_log(tmp_path)) == 1 and gone(int((tmp_path / "child.pid").read_text()))


def test_reviewer_names_must_give_distinct_folders(fake, tmp_path, monkeypatch):
    twins = [Agent("Astra 1", fake.command), Agent("Astra-1", fake.command)]
    monkeypatch.setattr(mae_recenzie, "load_agents", lambda path: (None, twins))
    with pytest.raises(SystemExit):
        mae_recenzie.main(["--all", "--out", str(tmp_path)])


def test_main_reports_a_broken_edition_and_fails(fake, tmp_path, monkeypatch, capsys):
    (tmp_path / "content").mkdir()
    (tmp_path / "pdfs").mkdir()
    (tmp_path / "content" / "2026-08-31.yaml").write_text("rows: [")
    monkeypatch.setattr(mae_recenzie, "load_agents", lambda path: (None, [fake]))
    assert mae_recenzie.main(["--all", "--content", str(tmp_path / "content"), "--pdfs", str(tmp_path / "pdfs"),
                              "--out", str(tmp_path / "out")]) == 1
    assert "2026-08-31: neîncheiată: 2026-08-31.yaml nu se poate încărca" in capsys.readouterr().out


def test_a_read_error_after_a_timeout_still_reaps(monkeypatch, tmp_path):
    # a doua așteptare, după oprire, se termină cu o eroare: procesul e totuși așteptat și scos din registru
    leak = json.dumps({"type": "item.started", "item": {"type": "command_execution", "command": "cat x"}})
    reaped = []

    class Broken:
        pid = 0
        returncode = None

        def __init__(self, *a, **k):
            self.n = 0

        def communicate(self, *a, **k):
            self.n += 1
            if self.n == 1:
                raise subprocess.TimeoutExpired("codex", 1, output=leak.encode())
            raise OSError("conductă închisă")
    monkeypatch.setattr(mae_recenzie.subprocess, "Popen", Broken)
    monkeypatch.setattr(mae_recenzie, "_kill", lambda proc: None)
    monkeypatch.setattr(mae_recenzie, "_reap", reaped.append)
    out, _, code, failure = mae_recenzie.call(["codex"], "", str(tmp_path), [0])
    assert out == leak and code is None and failure.startswith("timeout")
    assert len(reaped) == 1 and not mae_recenzie._LIVE
    # unealta folosită înainte de timeout rămâne în raport și în fișierul brut
    outcome = mae_recenzie.review_row(Agent("A", ["codex", "exec", "-"]), row(), [b"png"], tmp_path / "rand-01")
    assert outcome.status == INCOMPLETE and "unealtă" in outcome.reason
    assert "cat x" in (tmp_path / "rand-01-1.txt").read_text()


def test_main_rejects_a_reviewer_without_images_by_name(tmp_path, monkeypatch, capsys):
    for bad in (Agent("G", ["agy", "-p"]), Agent("Gol", [])):
        monkeypatch.setattr(mae_recenzie, "load_agents", lambda path, bad=bad: (None, [bad]))
        with pytest.raises(SystemExit):
            mae_recenzie.main(["--all", "--out", str(tmp_path)])
        err = capsys.readouterr().err
        assert err.count(f"{bad.name}:") == 1


def test_reap_closes_the_pipes_and_waits():
    class Pipe:
        closed = False

        def close(self):
            self.closed = True

    class Proc:
        stdin, stdout, stderr = Pipe(), Pipe(), Pipe()
        waited = None

        def wait(self, timeout=None):
            self.waited = timeout
    proc = Proc()
    mae_recenzie._reap(proc)
    assert proc.stdin.closed and proc.stdout.closed and proc.stderr.closed and proc.waited is not None


def test_a_later_turn_message_replaces_the_earlier_one():
    out = "\n".join(json.dumps(e) for e in [
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "primul"}},
        {"type": "turn.completed"},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "al doilea"}},
        {"type": "turn.completed"},
    ])
    assert mae_recenzie.final_text("codex", out, []) == "al doilea"


def test_a_read_error_is_an_incomplete_row_with_a_raw_file(monkeypatch, tmp_path):
    class Broken:
        pid = 0
        returncode = None

        def __init__(self, *a, **k):
            pass

        def communicate(self, *a, **k):
            raise OSError("conductă închisă")
    monkeypatch.setattr(mae_recenzie.subprocess, "Popen", Broken)
    monkeypatch.setattr(mae_recenzie, "_kill", lambda proc: None)
    monkeypatch.setattr(mae_recenzie, "_reap", lambda proc: None)
    monkeypatch.setattr(mae_recenzie, "TRIES", 1)
    outcome = mae_recenzie.review_row(Agent("A", ["codex", "exec", "-"]), row(), [b"png"], tmp_path / "rand-01")
    assert outcome.status == INCOMPLETE and "citire eșuată" in outcome.reason and outcome.calls == 1
    assert "conductă închisă" in (tmp_path / "rand-01-1.txt").read_text() and not mae_recenzie._LIVE


def test_raw_output_is_refused_inside_the_repo_outside_data(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "site").mkdir(parents=True)
    monkeypatch.setattr(mae, "ROOT", repo)
    (tmp_path / "elsewhere").symlink_to(repo / "site")
    for out in (repo / "site" / "x", repo / "content", repo / "docs" / "recenzii", repo, tmp_path / "elsewhere" / "y",
                tmp_path / "REPO" / "SITE" / "z", repo / "Content" / "w", repo / "data" / "processed" / "r",
                repo / "data"):
        with pytest.raises(SystemExit):
            mae_recenzie.main(["--all", "--out", str(out)])
    assert not (repo / "site" / "x").exists() and not (repo / "docs").exists()
    for fine in (repo / "data" / "review", repo / "data" / "review" / "mae-c", tmp_path / "afara"):
        assert not mae_sheet.unsafe_output(fine)
    # altă grafie: acceptată numai când discul spune că e chiar data/review
    assert mae_sheet.unsafe_output(repo / "Data" / "Review" / "x")
    (repo / "data" / "review").mkdir(parents=True)
    other = repo / "Data" / "Review"
    assert mae_sheet.unsafe_output(other / "x") is not (other.exists() and other.samefile(repo / "data" / "review"))


@pytest.mark.parametrize("cropbox", [(-50, 0, 200, 100), (0, 0, 180, 100)])
def test_a_cropbox_other_than_the_mediabox_is_refused(tmp_path, cropbox):
    pdfium = pytest.importorskip("pypdfium2")
    from PIL import Image

    raw, path = tmp_path / "a.pdf", tmp_path / "b.pdf"
    Image.new("RGB", (200, 100), "white").save(raw, resolution=72)
    doc = pdfium.PdfDocument(raw)
    doc[0].set_cropbox(*cropbox)
    doc.save(path)
    doc.close()
    with pytest.raises(ValueError, match="CropBox"):
        mae_sheet.row_pngs(path, 72)


def test_a_sheet_file_must_be_strictly_inside_data_review(tmp_path, monkeypatch):
    monkeypatch.setattr(mae, "ROOT", tmp_path)
    assert mae_sheet.unsafe_output(tmp_path / "data" / "review", file=True)  # fișierul ar lua numele folderului
    assert not mae_sheet.unsafe_output(tmp_path / "data" / "review" / "mae.html", file=True)
    assert not mae_sheet.unsafe_output(tmp_path / "data" / "review")  # ca folder, pentru mae_recenzie


def _chromium_pdf(body: str, path: Path) -> Path:
    """Un PDF tipărit de Chromium dintr-un tabel ca al anexei (chenare de 0,75 pt), cu fundalurile tipărite."""
    sync_api = pytest.importorskip("playwright.sync_api")
    html = ("<!doctype html><meta charset=utf-8><style>body{margin:20pt}table{border-collapse:collapse;width:90%}"
            "td{border:0.75pt solid #000;padding:3pt;height:14pt;position:relative}.next{break-before:page}</style>"
            "<p>Anexa nr. 2</p>" + body)
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync_api.Error as e:
            if "Executable doesn't exist" not in str(e):
                raise
            pytest.skip("Chromium pentru Playwright nu este instalat: uv run playwright install chromium")
        page = browser.new_page()
        page.set_content(html)
        page.pdf(path=str(path), format="A4", landscape=True, print_background=True)
        browser.close()
    return path


def _tr(*cells: str, style: str = "") -> str:
    return "<tr>" + "".join(f"<td style='{style}'>{c}</td>" for c in cells) + "</tr>"


ROW_1 = _tr("1.", "Cauza 2024/0127 Directiva", "Etapa", "Energie", "Transpunere totală")
ROW_2 = _tr("2.", "Cauza 2025/0169 Directiva", "Etapa", "Energie", "Netranspunere")
DOT = "<div style='position:absolute;right:-1.4pt;top:6pt;width:1pt;height:1pt;background:#000'></div>"


def test_empty_bordered_rows_are_skipped_and_crops_come_from_one_raster(tmp_path):
    # un rând gol (numai chenare) pe pagina a doua nu schimbă nimic; fiecare decupaj e o bucată a paginii
    path = _chromium_pdf(f"<table>{ROW_1}</table><table class=next>{_tr('', '', '', '', '')}{ROW_2}</table>",
                         tmp_path / "gol.pdf")
    crops = mae_sheet.row_pngs(path, 150)
    assert [len(c) for c in crops] == [1, 1]


@pytest.mark.parametrize("name, body", [
    # o continuare pe care importul n-a citit-o: într-un rând fără text sau în afara oricărui rând
    ("imagine", f"<table>{ROW_1}</table><table class=next>{_tr('', '', '', '', '<img src=\'{png}\'>')}{ROW_2}</table>"),
    ("traseu", f"<table>{ROW_1}</table><table class=next>{_tr('', '', '', '', "<svg width=20 height=20><path d='M2 18 L10 2 L18 18 M5 12 L15 12' stroke=black stroke-width=2 fill=none /></svg>")}{ROW_2}</table>"),
    ("gri", f"<table>{ROW_1}</table><table class=next>{_tr('', '', '', '', '<div style=\'width:20pt;height:6pt;background:#999\'></div>')}{ROW_2}</table>"),
    ("rosu pe verde", f"<table>{ROW_1}{_tr('', '', '', '', '<div style=\'width:20pt;height:6pt;background:#f00\'></div>', style='background:#008200')}{ROW_2}</table>"),
    ("fara chenare", f"<table>{ROW_1}</table><p style='break-before:page;margin-left:80%'>restul frazei.</p>"),
    ("celula fara chenar", f"<table>{ROW_1}<tr><td></td><td></td><td></td><td></td><td style='border:none'>restul frazei.</td></tr>{ROW_2}</table>"),
    ("punct langa chenar", f"<table>{_tr('1.', 'Cauza 2024/0127 Directiva', 'Etapa', 'Energie', 'Transpunere totală' + DOT)}</table>"),
])
def test_anything_printed_outside_the_read_rows_is_refused(tmp_path, name, body):
    import base64

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (120, 20), "black").save(buf, format="PNG")
    body = body.replace("{png}", "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode())
    path = _chromium_pdf(body, tmp_path / "x.pdf")
    with pytest.raises(ValueError, match="în afara rândurilor citite"):
        mae_sheet.row_pngs(path, 150)


@pytest.mark.parametrize("origin", [-40, 0, 40])
def test_pixel_boxes_follow_the_page_origin(origin):
    from PIL import Image

    class Page:
        bbox = (0, origin, 200, origin + 100)
    image = Image.new("RGB", (400, 200))
    px = mae_sheet._pixels(Page(), image, 144)
    assert px((10, origin + 10, 20.2, origin + 20.6)) == (20, 20, 41, 42)  # cuprinde caseta, în pixeli întregi
    assert px((-5, origin - 5, 500, origin + 500)) == (0, 0, 399, 199)  # tăiată la imagine
    left, _, right, _ = px((300, origin, 310, origin + 1))  # cu totul în afara imaginii: casetă inversată, sărită
    assert right < left


def _stroked_pdf(path: Path, width: float = 1.0, extra: tuple = (), dash: tuple = (), right: float = 400,
                 polyline: bool = False) -> Path:
    """Un tabel desenat cu linii trasate (nu dreptunghiuri umplute, ca la Chromium), de grosimea dată:
    un rând citit și unul gol; `extra` sunt alte linii trasate (x0, y0, x1, y1, în coordonate PDF), `dash`
    modelul de întrerupere al tuturor liniilor, `right` marginea dreaptă a paginii (MediaBox); cu `polyline`,
    fiecare linie e un traseu din două segmente (o curbă pentru pdfplumber)."""
    import ctypes

    pdfium = pytest.importorskip("pypdfium2")
    raw = pdfium.raw
    doc = pdfium.PdfDocument.new()
    page = doc.new_page(400, 200)
    xs, ys = [10, 40, 200, 260, 320, 390], [190, 160, 130]

    def line(x0, y0, x1, y1):
        obj = raw.FPDFPageObj_CreateNewPath(x0, y0)
        if polyline:
            raw.FPDFPath_LineTo(obj, (x0 + x1) / 2, (y0 + y1) / 2)
        raw.FPDFPath_LineTo(obj, x1, y1)
        raw.FPDFPageObj_SetStrokeColor(obj, 0, 0, 0, 255)
        raw.FPDFPageObj_SetStrokeWidth(obj, width)
        raw.FPDFPath_SetDrawMode(obj, 0, True)
        if dash:
            raw.FPDFPageObj_SetDashArray(obj, (ctypes.c_float * len(dash))(*dash), len(dash), 0)
        raw.FPDFPage_InsertObject(page.raw, obj)
    for y in ys:
        line(xs[0], y, xs[-1], y)
    for x in xs:
        line(x, ys[-1], x, ys[0])
    for more in extra:
        line(*more)
    font = raw.FPDFText_LoadStandardFont(doc.raw, b"Helvetica")
    for x, text in zip(xs, ["1.", "Cauza 2024/0127 Directiva", "Etapa", "Energie", "Netranspunere"]):
        obj = raw.FPDFPageObj_CreateTextObj(doc.raw, font, 8.0)
        buf = ctypes.create_string_buffer((text + "\0").encode("utf-16-le"))
        raw.FPDFText_SetText(obj, ctypes.cast(buf, ctypes.POINTER(raw.FPDF_WCHAR)))
        raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, x + 3, 172)
        raw.FPDFPage_InsertObject(page.raw, obj)
    raw.FPDFPage_GenerateContent(page.raw)
    if right != 400:
        page.set_mediabox(0, 0, right, 200)
    doc.save(path)
    doc.close()
    return path


@pytest.mark.parametrize("resolution", [150, 300])
def test_stroked_borders_are_masked_with_their_width(tmp_path, resolution):
    # chenare trasate de 1 pt: la 300 dpi au peste 4 pixeli; nimic nu rămâne în afara rândurilor citite
    path = _stroked_pdf(tmp_path / "trasat.pdf", width=1.0)
    assert [len(c) for c in mae_sheet.row_pngs(path, resolution)] == [1]


def test_a_dash_inside_an_empty_row_is_not_a_border(tmp_path):
    # o liniuță de 9 × 1 pt în mijlocul ultimei celule a rândului gol: subțire și lungă, dar nu pe o latură
    path = _stroked_pdf(tmp_path / "liniuta.pdf", extra=[(330, 145, 339, 145)])
    with pytest.raises(ValueError, match="în afara rândurilor citite"):
        mae_sheet.row_pngs(path, 150)


def test_a_dash_in_line_with_a_border_elsewhere_is_not_a_border(tmp_path):
    # o despărțitură doar sub ultimele trei coloane (y=145) și o liniuță pe aceeași dreaptă, în a doua coloană
    path = _stroked_pdf(tmp_path / "coliniar.pdf", extra=[(200, 145, 390, 145), (50, 145, 59, 145)])
    with pytest.raises(ValueError, match="în afara rândurilor citite"):
        mae_sheet.row_pngs(path, 150)


def _filled_pdf(path: Path, state_width: float) -> Path:
    """Un PDF scris de mână: chenare din dreptunghiuri numai umplute (0,5 pt), după un `w` mare rămas în
    starea grafică, un rând citit, unul gol și un pătrat de 3 × 3 pt în rândul gol, la 6 pt de chenar."""
    xs, ys = [10, 40, 200, 260, 320, 390], [190, 160, 130]
    ops = [f"{state_width} w 0 g"]
    ops += [f"{xs[0]} {y - 0.25} {xs[-1] - xs[0]} 0.5 re f" for y in ys]
    ops += [f"{x - 0.25} {ys[-1]} 0.5 {ys[0] - ys[-1]} re f" for x in xs]
    ops += ["326 145 3 3 re f"]
    ops += [f"BT /F1 8 Tf {x + 3} 172 Td ({text}) Tj ET"
            for x, text in zip(xs, ["1.", "Cauza 2024/0127 Directiva", "Etapa", "Energie", "Netranspunere"])]
    return _handmade_pdf(path, ops)


def _handmade_pdf(path: Path, ops: list[str], resources: str = "") -> Path:
    """Un PDF de 400 × 200 pt scris de mână din operatorii de conținut dați (fontul F1: Helvetica;
    `resources`, intrări în plus în dicționarul de resurse)."""
    stream = "\n".join(ops).encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 200] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> " + resources.encode() + b" >> >>",
               b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    path.write_bytes(bytes(out))
    return path


@pytest.mark.parametrize("state_width", [0, 20])
def test_a_filled_border_is_masked_without_the_stroke_width(tmp_path, state_width):
    path = _filled_pdf(tmp_path / f"umplut-{state_width}.pdf", state_width)
    with pytest.raises(ValueError, match="în afara rândurilor citite"):
        mae_sheet.row_pngs(path, 150)


def test_very_light_text_under_the_table_is_refused(tmp_path):
    path = _chromium_pdf(f"<table>{ROW_1}</table><p style='color:#e6e6e6'>restul frazei.</p>", tmp_path / "deschis.pdf")
    with pytest.raises(ValueError, match="în afara rândurilor citite"):
        mae_sheet.row_pngs(path, 150)


@pytest.mark.parametrize("name, options", [
    ("intrerupt", {"dash": (2, 28)}),  # masca ar acoperi și pauzele
    ("polilinie intrerupta", {"dash": (2, 28), "polyline": True}),  # curbele n-au trasarea în muchii
    ("polilinie", {"polyline": True}),  # conservator: o curbă nu e niciodată chenar
    ("gros", {"width": 3.0}),  # o trasare mai groasă decât un chenar
])
def test_dashed_or_thick_lines_are_not_borders(tmp_path, name, options):
    path = _stroked_pdf(tmp_path / f"{name}.pdf", **options)
    with pytest.raises(ValueError, match="în afara rândurilor citite"):
        mae_sheet.row_pngs(path, 150)


def test_a_year_row_masks_only_the_year(tmp_path):
    # rândul anului: un bloc gri în ultima celulă rămâne de verificat
    block = "<div style='width:20pt;height:6pt;background:#999'></div>"
    path = _chromium_pdf(f"<table>{_tr('2024', '', '', '', block)}{ROW_1}</table>", tmp_path / "an.pdf")
    with pytest.raises(ValueError, match="în afara rândurilor citite"):
        mae_sheet.row_pngs(path, 150)


def test_a_read_row_cut_by_the_page_edge_is_refused(tmp_path):
    path = _stroked_pdf(tmp_path / "taiat.pdf", right=337)
    with pytest.raises(ValueError, match="iese din pagină"):
        mae_sheet.row_pngs(path, 150)


def test_a_merged_year_cell_masks_only_the_year_letters(tmp_path):
    block = "<div style='display:inline-block;margin-left:400pt;width:20pt;height:6pt;background:#999'></div>"
    path = _chromium_pdf(f"<table><tr><td colspan=5>2024{block}</td></tr>{ROW_1}</table>", tmp_path / "an-unit.pdf")
    with pytest.raises(ValueError, match="în afara rândurilor citite"):
        mae_sheet.row_pngs(path, 150)


def test_a_row_starting_with_nr_that_is_not_the_header_is_refused(tmp_path):
    # importul sare orice rând care începe cu „Nr.”: aici restul frazei ar dispărea odată cu el
    path = _chromium_pdf(f"<table>{ROW_1}{_tr('Nr.', '', '', '', 'restul frazei.')}</table>", tmp_path / "nr.pdf")
    with pytest.raises(ValueError, match="nu e antetul"):
        mae_sheet.row_pngs(path, 150)


@pytest.mark.parametrize("offset", [1.0, 1.4, 2.5])
def test_a_thin_dash_parallel_to_a_border_is_not_a_border(tmp_path, offset):
    # o liniuță de 9 pt aproape de chenarul de jos (y=130), cu spațiu alb între ele: pdfplumber le poate contopi
    path = _stroked_pdf(tmp_path / "paralel.pdf", width=0.3, extra=[(330, 130 + offset, 339, 130 + offset)])
    with pytest.raises(ValueError, match="paralele foarte apropiate|în afara rândurilor citite"):
        mae_sheet.row_pngs(path, 300)


def test_a_tall_year_cell_masks_only_its_own_letters(tmp_path):
    # celula anului coboară 25 pt sub celelalte; „restul frazei.” stă sub ultima celulă, în caseta rândului
    xs = [10, 40, 200, 260, 320, 390]
    ops = ["0 g"]
    ops += [f"{xs[0]} 189.75 380 0.5 re f", f"{xs[1]} 159.75 350 0.5 re f", f"{xs[0]} 134.75 380 0.5 re f",
            f"{xs[0]} 104.75 380 0.5 re f"]
    ops += [f"{x - 0.25} 160 0.5 30 re f" for x in xs] + [f"{x - 0.25} 135 0.5 25 re f" for x in xs[:2]]
    ops += [f"{x - 0.25} 105 0.5 30 re f" for x in xs]
    ops += ["BT /F1 8 Tf 13 172 Td (2024) Tj ET", "BT /F1 8 Tf 323 150 Td (restul frazei.) Tj ET"]
    ops += [f"BT /F1 8 Tf {x + 3} 117 Td ({text}) Tj ET"
            for x, text in zip(xs, ["1.", "Cauza 2024/0127 Directiva", "Etapa", "Energie", "Netranspunere"])]
    path = _handmade_pdf(tmp_path / "an-inalt.pdf", ops)
    with pytest.raises(ValueError, match="în afara rândurilor citite"):
        mae_sheet.row_pngs(path, 300)


def test_the_probe_wants_a_row_split_across_pages(fake, tmp_path, monkeypatch):
    # două decupaje de pe aceeași pagină (un rând fără număr sub cel numerotat) nu sunt un rând tăiat între pagini
    monkeypatch.setattr(mae_recenzie, "row_pngs", lambda pdf, dpi: [[png(b"a", 1)], [png(b"b", 1), png(b"c", 1)]])
    e = edition([row(1), row(2, case="INFR(2024)0128")])
    lines, ok, calls = mae_recenzie.probe([(e, tmp_path / "x.pdf")], [fake], 150, 1, tmp_path)
    assert not ok and calls == 0 and "tăiat" in lines[-1]


def test_a_short_line_next_to_a_border_is_refused(tmp_path):
    # o liniuță de 4 pt, la 0,5 pt de chenarul de jos: sub pragul de lungime al unui chenar, dar tot lângă el
    path = _stroked_pdf(tmp_path / "scurt.pdf", width=0.3, extra=[(330, 130.5, 334, 130.5)])
    with pytest.raises(ValueError, match="paralele foarte apropiate"):
        mae_sheet.row_pngs(path, 300)


def test_parallel_lines_inside_a_read_cell_are_not_refused(tmp_path):
    # două linii la 1,5 pt una de alta, în ultima celulă a rândului citit, departe de chenare: ajung în decupaj
    path = _stroked_pdf(tmp_path / "in-celula.pdf", extra=[(340, 175, 375, 175), (340, 176.5, 375, 176.5)])
    assert [len(c) for c in mae_sheet.row_pngs(path, 150)] == [1]


DASH = ["0 g", "330 129.75 4 0.5 re f"]  # o liniuță neagră de 4 pt pe latura de jos a rândului gol


@pytest.mark.parametrize("name, border, mark, resources", [
    ("alb", ["1 g", "10 129.75 380 0.5 re f"], DASH, ""),
    # negru, dar acoperit apoi de un dreptunghi alb pe 70 pt: liniuța e desenată peste alb
    ("acoperit", ["0 g", "10 129.75 380 0.5 re f", "1 g", "300 128 70 4 re f"], DASH, ""),
    # negru declarat, dar cu opacitatea 0 (nu se vede): numai rasterul o arată
    ("transparent", ["q /G0 gs 0 g 10 129.75 380 0.5 re f Q"], DASH, "/ExtGState << /G0 << /ca 0 >> >>"),
    # latura din dreapta, albită peste cea neagră, cu o liniuță verticală pe ea
    ("vertical", ["0 g", "10 129.75 380 0.5 re f", "1 g", "389.75 130 0.5 60 re f"],
     ["0 g", "389.75 140 0.5 4 re f"], ""),
])
def test_an_invisible_border_is_not_masked(tmp_path, name, border, mark, resources):
    # o latură a rândului gol nu se vede (pe toată lungimea sau pe o porțiune); pe aceeași dreaptă, o liniuță
    xs, ys = [10, 40, 200, 260, 320, 390], [190, 160]
    ops = ["0 g"] + [f"{xs[0]} {y - 0.25} 380 0.5 re f" for y in ys]
    ops += [f"{x - 0.25} 130 0.5 60 re f" for x in xs]
    ops += border + mark
    ops += [f"BT /F1 8 Tf {x + 3} 172 Td ({text}) Tj ET"
            for x, text in zip(xs, ["1.", "Cauza 2024/0127 Directiva", "Etapa", "Energie", "Netranspunere"])]
    path = _handmade_pdf(tmp_path / f"{name}.pdf", ops, resources)
    for dpi in (150, 300):
        with pytest.raises(ValueError, match="în afara rândurilor citite"):
            mae_sheet.row_pngs(path, dpi)


@pytest.mark.parametrize("mark", [False, True])
def test_the_year_mask_stays_in_its_cell(tmp_path, mark):
    # „2024” de 12 pt, cu masca lărgită pentru diacritice; sub el, în rândul gol, un semn la 3 pt de chenar
    xs, ys = [10, 40, 200, 260, 320, 390], [190, 170, 150, 110]
    ops = ["0 g"] + [f"{xs[0]} {y - 0.25} 380 0.5 re f" for y in ys]
    ops += [f"{x - 0.25} 110 0.5 80 re f" for x in xs]
    ops += ["BT /F1 12 Tf 13 173 Td (2024) Tj ET"]
    ops += [f"BT /F1 8 Tf {x + 3} 128 Td ({text}) Tj ET"
            for x, text in zip(xs, ["1.", "Cauza 2024/0127 Directiva", "Etapa", "Energie", "Netranspunere"])]
    ops += ["15 166 m 19 166 l 17 167 l h f"] if mark else []
    path = _handmade_pdf(tmp_path / "an.pdf", ops)
    if not mark:
        assert len(mae_sheet.row_pngs(path, 300)) == 1
        return
    with pytest.raises(ValueError, match="în afara rândurilor citite"):
        mae_sheet.row_pngs(path, 300)


@pytest.mark.parametrize("spaces", [False, True])
def test_spaces_in_the_year_row_do_not_mask_a_mark(tmp_path, spaces):
    # rândul anului e o celulă unită; în dreapta ei, un semn, cu sau fără spații tipărite peste el
    xs, ys = [10, 40, 200, 260, 320, 390], [190, 170, 130]
    ops = ["0 g"] + [f"{xs[0]} {y - 0.25} 380 0.5 re f" for y in ys]
    ops += [f"{x - 0.25} 130 0.5 40 re f" for x in xs] + ["9.75 170 0.5 20 re f", "389.75 170 0.5 20 re f"]
    ops += ["BT /F1 12 Tf 13 175 Td (2024) Tj ET", "300 178 m 306 178 l 303 182 l h f"]
    ops += ["BT /F1 12 Tf 295 175 Td (     ) Tj ET"] if spaces else []
    ops += [f"BT /F1 8 Tf {x + 3} 150 Td ({text}) Tj ET"
            for x, text in zip(xs, ["1.", "Cauza 2024/0127 Directiva", "Etapa", "Energie", "Netranspunere"])]
    path = _handmade_pdf(tmp_path / "spatii.pdf", ops)
    with pytest.raises(ValueError, match="în afara rândurilor citite"):
        mae_sheet.row_pngs(path, 300)


def test_a_year_row_without_a_mark_passes_with_spaces(tmp_path):
    xs, ys = [10, 40, 200, 260, 320, 390], [190, 170, 130]
    ops = ["0 g"] + [f"{xs[0]} {y - 0.25} 380 0.5 re f" for y in ys]
    ops += [f"{x - 0.25} 130 0.5 40 re f" for x in xs] + ["9.75 170 0.5 20 re f", "389.75 170 0.5 20 re f"]
    ops += ["BT /F1 12 Tf 13 175 Td (2024) Tj ET", "BT /F1 12 Tf 295 175 Td (     ) Tj ET"]
    ops += [f"BT /F1 8 Tf {x + 3} 150 Td ({text}) Tj ET"
            for x, text in zip(xs, ["1.", "Cauza 2024/0127 Directiva", "Etapa", "Energie", "Netranspunere"])]
    assert len(mae_sheet.row_pngs(_handmade_pdf(tmp_path / "spatii-fara-semn.pdf", ops), 300)) == 1


def test_a_second_table_with_two_columns_is_refused(tmp_path):
    path = _chromium_pdf(f"<table>{ROW_1}</table><br><table><tr><td style='width:200px;height:30px'></td>"
                         "<td style='width:200px'></td></tr></table>", tmp_path / "doua-coloane.pdf")
    with pytest.raises(ValueError, match="celule, nu 5"):
        mae_sheet.row_pngs(path, 150)


def test_a_numbered_row_without_a_case_is_not_a_continuation(tmp_path):
    path = _chromium_pdf(f"<table>{ROW_1}{_tr('2.', 'Altceva', 'Etapa', 'Energie', 'Netranspunere')}</table>",
                         tmp_path / "fara-cauza.pdf")
    with pytest.raises(ValueError, match="rând neînțeles"):
        mae_sheet.row_pngs(path, 150)


def test_the_prompt_does_not_assume_the_next_page():
    text = (mae_recenzie.PROMPTS / "mae_transcriere.md").read_text()
    assert "pagina următoare" not in text and "în ordinea dată" in text
