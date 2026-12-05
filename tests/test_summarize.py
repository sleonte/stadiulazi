"""Runda de rezumate (pipeline/summarize.py), cu agenți falși: scripturi Python care citesc cererea de pe
stdin și răspund cu JSON, ca CLI-urile adevărate."""

import json
import os
import sys
from datetime import date

import pytest
import yaml

from pipeline import content, summarize
from pipeline.summarize import Act, Agent, Source

GOOD = "Stabilește reguli comune pentru un lucru. Statele trebuie să facă un alt lucru. Firmele pot cere o derogare. Comisia verifică."
WRONG = "Stabilește reguli comune pentru orice lucru. Statele trebuie să facă un alt lucru. Firmele pot cere o derogare. Comisia verifică."
ACT = Act("32026R2376", "regulation", "Regulamentul (UE) 2026/2376", "Regulamentul (UE) 2026/2376 privind ceva")
SRC = Source("text", "Articolul 1. Prezentul regulament stabilește reguli comune pentru un lucru.", "EUR-Lex, textul X",
             "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32026R2376")


def fake(code: str) -> list[str]:
    return [sys.executable, "-c", "import json, sys\nprompt = sys.stdin.read()\n" + code]


# Scriitorul greșește prima dată („orice”) și corectează când primește obiecțiile.
WRITER = Agent("scriitor", fake(
    f"text = {GOOD!r} if 'Obiecțiile recenzenților' in prompt else {WRONG!r}\n"
    "print(json.dumps({'text': text, 'claims': [{'claim': 'a', 'quote': 'b'}]}))"))
# Recenzentul respinge „orice”, pe care sursa nu îl spune.
STRICT = Agent("strict", fake(
    "summary = prompt.split('## Rezumatul de verificat')[1].split('## Actul')[0]\n"
    "bad = 'orice' in summary\n"
    "claim = {'text': 'x', 'verdict': 'imprecisa' if bad else 'sustinuta', 'quote': '', 'reason': 'domeniu'}\n"
    "print('```json'); print(json.dumps({'claims': [claim], 'overall_objection': '', 'pass': not bad})); print('```')"))
APPROVE = Agent("aproba", fake(
    "print(json.dumps({'claims': [{'text': 'x', 'verdict': 'sustinuta'}], 'overall_objection': '', 'pass': True}))"))
REJECT = Agent("respinge", fake(
    "print(json.dumps({'claims': [{'text': 'x', 'verdict': 'nesustinuta', 'reason': 'nu e în sursă'}], 'pass': False}))"))


def test_parse_json_accepts_fenced_and_plain():
    assert summarize.parse_json('{"a": 1}') == {"a": 1}
    assert summarize.parse_json('stare\n```json\n{"a": {"b": 2}}\n```') == {"a": {"b": 2}}
    with pytest.raises(summarize.AgentError):
        summarize.parse_json("nu știu")


def test_pass_must_agree_with_the_claims():
    ok = {"claims": [{"verdict": "sustinuta"}], "pass": True}
    assert summarize.passes(ok)
    assert not summarize.passes({**ok, "claims": [{"verdict": "sustinuta"}, {"verdict": "imprecisa"}]})
    assert not summarize.passes({**ok, "overall_objection": "omite excepția"})
    assert not summarize.passes({**ok, "claims": []})
    assert not summarize.passes({**ok, "pass": "true"})


def test_revision_after_objections_is_accepted():
    res = summarize.review(ACT, SRC, WRITER, [STRICT, APPROVE, APPROVE])
    assert res.accepted and res.text == GOOD and len(res.rounds) == 2
    assert not summarize.passes(res.rounds[0]["verdicts"]["strict"])


def test_one_dissenting_reviewer_blocks_the_summary():
    res = summarize.review(ACT, SRC, WRITER, [APPROVE, APPROVE, REJECT])
    assert not res.accepted and len(res.rounds) == 2 and res.error is None
    assert "nu aprobă" in summarize.report([res], [], date(2026, 12, 1))


def test_wrong_shape_is_sent_back_without_asking_the_reviewers():
    one = Agent("o-fraza", fake("print(json.dumps({'text': 'O singură frază.'}))"))
    res = summarize.review(ACT, SRC, one, [REJECT])
    assert not res.accepted and list(res.rounds[0]["verdicts"]) == ["pipeline"]


def test_a_failing_agent_is_an_error_not_an_approval():
    broken = Agent("stricat", fake("sys.exit(3)"))
    res = summarize.review(ACT, SRC, WRITER, [APPROVE, broken])
    assert not res.accepted and "stricat" in res.error


def test_insert_keeps_comments_and_order(tmp_path):
    path = tmp_path / "summaries.yaml"
    path.write_text("# antet\n\n- celex: 31975L0442\n  basis: text\n  text: " + GOOD + "\n  checked: '2026-11-01'\n"
                    "  sources:\n  - label: L\n    url: https://eur-lex.europa.eu/a\n"
                    "- celex: 32026R9999\n  basis: text\n  text: " + GOOD + "\n  checked: '2026-11-01'\n"
                    "  sources:\n  - label: L\n    url: https://eur-lex.europa.eu/b\n")
    res = summarize.Result(ACT, SRC, GOOD, accepted=True)
    summarize.insert(path, [summarize.entry(res, date(2026, 12, 1), [APPROVE, STRICT])])
    assert path.read_text().startswith("# antet\n")
    entries = yaml.safe_load(path.read_text())
    assert [e["celex"] for e in entries] == ["31975L0442", "32026R2376", "32026R9999"]
    assert entries[1]["reviewers"] == ["aproba", "strict"] and entries[1]["checked"] == "2026-12-01"
    assert content.load_auto_summaries(path)["32026R2376"].reviewed == "auto"


def test_queue_lists_tracked_acts_without_a_summary(tmp_path):
    (tmp_path / "processed" / "regulations").mkdir(parents=True)
    have = yaml.safe_load(summarize.FILES["directive"].read_text())[0]["celex"]
    for celex in (have, "32099L0001"):
        (tmp_path / "processed" / f"{celex}.json").write_text(json.dumps(
            {"directive": {"celex": celex, "number": "2099/1", "title_ro": "Directiva"}}))
    (tmp_path / "processed" / "regulations" / "32099R0001.json").write_text(json.dumps(
        {"regulation": {"celex": "32099R0001", "official_ro": "Regulamentul (UE) 2099/1", "title_ro": "R"}}))
    acts = summarize.queue(tmp_path)
    assert [(a.celex, a.kind) for a in acts] == [("32099L0001", "directive"), ("32099R0001", "regulation")]
    assert summarize.genitive(acts[1].official_ro) == "Regulamentului (UE) 2099/1"


def test_agents_file_names_one_writer_and_three_reviewers_with_gemini_set_aside():
    writer, reviewers = summarize.load_agents()
    assert writer.name == "Opus 5.5"
    # Decizia proprietarului (2026-12-01): Gemini este scos temporar din recenzii, fără să fie șters.
    assert [r.name for r in reviewers] == ["Fable 5.2", "GPT-6.2 Astra"]
    assert [r.name for r in summarize.load_agents(include_disabled=True)[1]] == [
        "Fable 5.2", "GPT-6.2 Astra", "Gemini 4 Carbon"]


def test_the_codex_reviewer_is_astra_never_sol():
    # Decizia proprietarului (2026-12-01): GPT-6.2 Astra verifică rezumatele; GPT-6.2 Sol este numai pentru design.
    _, reviewers = summarize.load_agents(include_disabled=True)
    codex = [r for r in reviewers if r.command[0] == "codex"]
    assert len(codex) == 1 and "gpt-6.2-astra" in codex[0].command
    assert not any("sol" in part.lower() for r in reviewers for part in r.command)


def test_prompt_can_be_passed_as_the_last_argument():
    echo = Agent("arg", [sys.executable, "-c", "import json, sys; print(json.dumps({'got': sys.argv[-1]}))"],
                 prompt_as_arg=True)
    assert summarize.ask(echo, "salut") == {"got": "salut"}
    with pytest.raises(summarize.AgentError):
        summarize.ask(echo, "x" * (summarize.MAX_ARG + 1))
    gemini = summarize.load_agents(include_disabled=True)[1][2]
    assert gemini.prompt_as_arg and gemini.command[-1] == "-p" and "gemini-4-carbon-medium" in gemini.command


def test_a_summary_of_the_wrong_shape_is_fixed_before_the_reviewers_see_it():
    # Scriitorul dă întâi o singură frază; corectura de formă nu consumă runda de corectură pe fond.
    shaped = Agent("forma", fake(
        f"text = {GOOD!r} if 'obiectie_de_ansamblu' in prompt else 'O singură frază.'\n"
        "print(json.dumps({'text': text}))"))
    res = summarize.review(ACT, SRC, shaped, [APPROVE])
    assert res.accepted and len(res.rounds) == 1


def test_a_failed_request_is_tried_once_more(tmp_path):
    flag = tmp_path / "seen"
    flaky = Agent("instabil", fake(
        f"import pathlib\nflag = pathlib.Path({str(flag)!r})\n"
        "if not flag.exists():\n    flag.write_text('1'); print('limită atinsă'); sys.exit(1)\n"
        "print(json.dumps({'ok': True}))"))
    assert summarize.ask(flaky, "x") == {"ok": True}
    broken = Agent("stricat", fake("print('limită atinsă'); sys.exit(1)"))
    with pytest.raises(summarize.AgentError, match="limită atinsă"):
        summarize.ask(broken, "x")


def test_redo_replaces_the_old_summary_and_cites_the_amending_act(tmp_path):
    path = tmp_path / "summaries.yaml"
    old = ("- celex: 32024L1760\n  basis: sinteza\n  text: " + WRONG + "\n  checked: '2026-11-01'\n"
           "  sources:\n  - label: L\n    url: https://eur-lex.europa.eu/a\n"
           "# comentariu care rămâne\n- celex: 32099L0001\n  basis: text\n  text: " + GOOD + "\n"
           "  checked: '2026-11-01'\n  sources:\n  - label: L\n    url: https://eur-lex.europa.eu/b\n")
    path.write_text(old)
    texts = tmp_path / "data" / "raw" / "texts"
    texts.mkdir(parents=True)
    import gzip
    (texts / "32026L0470.ron.xhtml.gz").write_bytes(gzip.compress(
        "<html><p>Pragul de 1 000 de angajați se ridică la 5 000.</p></html>".encode()))
    act = Act("32024L1760", "directive", "Directiva 2024/1760", "Directiva (UE) 2024/1760")
    src = summarize.with_amendments(Source("sinteza", "1 000 de angajați", "EUR-Lex, sinteza", "https://eur-lex.europa.eu/s"),
                                    tmp_path / "data", ["32026L0470"])
    assert "5 000" in summarize.material(act, src) and summarize.AMENDED in summarize.writer_prompt(act, src)
    new = summarize.entry(summarize.Result(act, src, GOOD, accepted=True), date(2026, 12, 1), [APPROVE])
    summarize.remove(path, {"32024L1760"})
    summarize.insert(path, [new])
    entries = yaml.safe_load(path.read_text())
    assert [e["celex"] for e in entries] == ["32024L1760", "32099L0001"] and entries[0]["text"] == GOOD
    assert entries[0]["sources"][1] == {"label": "EUR-Lex, textul Directivei 2026/470",
                                        "url": "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32026L0470"}
    assert "# comentariu care rămâne" in path.read_text()
    with pytest.raises(summarize.SourceError):
        summarize.with_amendments(src, tmp_path / "data", ["32026L9999"])


def test_redo_lists_only_the_named_acts_and_never_one_read_by_a_person(tmp_path):
    (tmp_path / "processed" / "regulations").mkdir(parents=True)
    auto = yaml.safe_load(summarize.FILES["directive"].read_text())[0]["celex"]
    for celex in (auto, "32099L0001"):
        (tmp_path / "processed" / f"{celex}.json").write_text(json.dumps(
            {"directive": {"celex": celex, "number": "x", "title_ro": "D"}}))
    assert [a.celex for a in summarize.queue(tmp_path, [auto])] == [auto]
    human = "32023L2225"  # CCD2: citit de un om (`reviewed: om` în content/summaries.yaml)
    assert human in summarize.written("directive")
    (tmp_path / "processed" / f"{human}.json").write_text(json.dumps(
        {"directive": {"celex": human, "number": "x", "title_ro": "D"}}))
    with pytest.raises(ValueError, match="citit de un om nu se rescrie"):
        summarize.queue(tmp_path, [human])


def test_a_summary_read_by_a_person_is_marked_human(tmp_path):
    path = tmp_path / "regulation_summaries.yaml"
    path.write_text("- celex: 32026R2376\n  basis: text\n  text: " + GOOD + "\n  checked: '2026-12-01'\n  reviewed: om\n"
                    "  sources:\n  - label: L\n    url: https://eur-lex.europa.eu/a\n")
    assert content.load_auto_summaries(path)["32026R2376"].reviewed == "human"
    path.write_text(path.read_text().replace("reviewed: om", "reviewed: da"))
    with pytest.raises(ValueError, match="reviewed"):
        content.load_auto_summaries(path)


def test_shape_problem_two_to_five_sentences_no_word_limit():
    assert summarize.shape_problem("Prima frază. A doua frază.") is None
    assert summarize.shape_problem("Unu. Doi. Trei. Patru. Cinci.") is None
    assert summarize.shape_problem(" ".join(["cuvânt"] * 200) + ". Gata.") is None
    assert "2-5 fraze" in summarize.shape_problem("Unu. Doi. Trei. Patru. Cinci. Șase.")
    assert "2-5 fraze" in summarize.shape_problem("O singură frază.")

def test_one_active_reviewer_stops_before_any_summary_is_written(tmp_path):
    # content.load_auto_summaries respinge un rezumat automat cu un singur recenzent; generatorul se oprește înainte.
    agents = tmp_path / "agenti.toml"
    agents.write_text('[writer]\nname = "W"\ncommand = ["w"]\n\n'
                      '[[reviewers]]\nname = "A"\ncommand = ["a"]\n\n'
                      '[[reviewers]]\nname = "B"\ncommand = ["b"]\nenabled = false\n')
    with pytest.raises(ValueError, match="cel puțin doi recenzenți"):
        summarize.load_agents(agents)
    assert len(summarize.load_agents(agents, include_disabled=True)[1]) == 2
    agents.write_text(agents.read_text().replace("enabled = false\n", "").replace('"B"', '"   "'))
    with pytest.raises(ValueError, match="cel puțin doi recenzenți"):
        summarize.load_agents(agents)


def test_a_request_slower_than_the_agent_timeout_is_an_error():
    slow = Agent("lent", fake("import time; time.sleep(5); print(json.dumps({'ok': True}))"), timeout=1)
    with pytest.raises(summarize.AgentError, match="lent"):
        summarize.ask(slow, "x", tries=1)


def test_max_source_lets_a_long_act_through_only_when_asked(tmp_path, capsys):
    import gzip
    data = tmp_path / "data"
    (data / "processed" / "regulations").mkdir(parents=True)
    (data / "processed" / "32099L0001.json").write_text(json.dumps(
        {"directive": {"celex": "32099L0001", "number": "2099/1", "title_ro": "Directiva"}}))
    (data / "raw" / "texts").mkdir(parents=True)
    (data / "raw" / "texts" / "32099L0001.ron.xhtml.gz").write_bytes(gzip.compress(
        f"<html><p>{'Articolul 1. Text lung. ' * 40}</p></html>".encode()))
    agents = tmp_path / "agenti.toml"
    # Recenzenții resping mereu, ca nimic să nu ajungă în content/.
    def toml(agent: Agent) -> str:
        return f'name = "{agent.name}"\ncommand = {json.dumps(agent.command)}\n'
    agents.write_text(f"[writer]\n{toml(WRITER)}\n[[reviewers]]\n{toml(REJECT)}\n"
                      f"[[reviewers]]\n{toml(Agent('respinge2', REJECT.command))}")
    report = tmp_path / "raport.md"
    base = ["--data", str(data), "--agents", str(agents), "--report", str(report), "--offline", "--only", "32099L0001"]
    assert summarize.main([*base, "--max-source", "500"]) == 0
    assert "(limita: 500)" in report.read_text()
    assert report.read_text().rstrip().endswith("Nicio cerere către modele.")
    assert summarize.main([*base, "--max-source", "100000", "--timeout", "60"]) == 0
    text = report.read_text()
    assert "limita" not in text and "neaprobat" in text
    assert f"| {WRITER.name} | 2 |" in text and "| respinge2 | 2 |" in text  # consumul, la final
    assert summarize.main([*base, "--max-source", "500"]) == 0  # runda nouă nu duce cererile celei vechi
    assert report.read_text().rstrip().endswith("Nicio cerere către modele.")
    with pytest.raises(SystemExit):
        summarize.main([*base, "--max-source", "0"])


# --- Consumul -----------------------------------------------------------------------------------------
# Ieșirile CLI-urilor, în forma lor reală (claude 2.1.333 cu --output-format json, codex-cli 0.172.0 cu --json,
# 2026-12-05), prescurtate la câmpurile folosite.
CLAUDE_OUT = {"type": "result", "subtype": "success", "is_error": False, "result": '{"ok": true}',
              "total_cost_usd": 0.2196284, "duration_ms": 3049,
              "usage": {"input_tokens": 2, "cache_creation_input_tokens": 26912, "cache_read_input_tokens": 20722,
                        "output_tokens": 9, "output_tokens_details": {"thinking_tokens": 0}}}
CODEX_OUT = "\n".join(json.dumps(e) for e in [
    {"type": "thread.started", "thread_id": "x"}, {"type": "turn.started"},
    {"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": '{"ok": true}'}},
    {"type": "turn.completed", "usage": {"input_tokens": 19942, "cached_input_tokens": 15104,
                                         "cache_write_input_tokens": 0, "output_tokens": 9,
                                         "reasoning_output_tokens": 0}}])


def fake_cli(tmp_path, monkeypatch, exe: str, output: str, code: int = 0):
    """Pune în PATH un `exe` fals care notează argumentele în args.json și tipărește `output`."""
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    log = tmp_path / f"{exe}-args.json"
    script = bin_ / exe
    script.write_text(f"#!{sys.executable}\nimport json, sys\nsys.stdin.read()\n"
                      f"open({str(log)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
                      f"sys.stdout.write({output!r})\nsys.exit({code})\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}:" + os.environ["PATH"])
    return log


@pytest.fixture
def usage(monkeypatch):
    fresh = summarize.Usage()
    monkeypatch.setattr(summarize, "USAGE", fresh)
    return fresh


def test_claude_answers_through_the_json_envelope_and_reports_its_usage(tmp_path, monkeypatch, usage):
    log = fake_cli(tmp_path, monkeypatch, "claude", json.dumps(CLAUDE_OUT))
    agent = Agent("Opus", ["claude", "-p", "--model", "m", "--output-format", "text"])
    assert summarize.ask(agent, "x") == {"ok": True}
    args = json.loads(log.read_text())
    assert args.count("--output-format") == 1 and args[args.index("--output-format") + 1] == "json"
    [call] = usage.calls
    assert call["ok"] and call["tokens"] == {"input": 2, "cache_read": 20722, "cache_write": 26912, "output": 9,
                                             "cost_usd": 0.2196284}


def test_a_claude_error_envelope_is_an_error_not_a_silent_rejection(tmp_path, monkeypatch, usage):
    bad = {**CLAUDE_OUT, "is_error": True, "subtype": "error_during_execution", "result": "limită atinsă"}
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps(bad), code=1)
    with pytest.raises(summarize.AgentError, match="limită atinsă"):
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x")
    assert len(usage.calls) == 2 and not any(c["ok"] for c in usage.calls)  # reîncercată o dată, ambele notate


def test_claude_output_that_is_not_the_envelope_is_an_error(tmp_path, monkeypatch, usage):
    # Fără despachetare, verdictul ar fi plicul însuși, iar passes() l-ar respinge pe tăcute.
    fake_cli(tmp_path, monkeypatch, "claude", '{"ok": true}')
    with pytest.raises(summarize.AgentError, match="plic"):
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1)


def test_codex_answers_through_jsonl_events_and_reports_its_usage(tmp_path, monkeypatch, usage):
    log = fake_cli(tmp_path, monkeypatch, "codex", CODEX_OUT)
    agent = Agent("Astra", ["codex", "exec", "--model", "gpt-6.2-astra", "-"])
    assert summarize.ask(agent, "x") == {"ok": True}
    assert json.loads(log.read_text())[:2] == ["exec", "--json"]
    assert usage.calls[0]["tokens"] == {"input": 4838, "cache_read": 15104, "cache_write": 0, "output": 9}


def test_codex_without_a_finished_turn_is_an_error(tmp_path, monkeypatch, usage):
    fake_cli(tmp_path, monkeypatch, "codex", CODEX_OUT.rsplit("\n", 1)[0])
    with pytest.raises(summarize.AgentError, match="niciun răspuns final"):
        summarize.ask(Agent("Astra", ["codex", "exec", "-"]), "x", tries=1)


def test_the_agents_file_keeps_its_commands_and_mae_review_still_sets_its_own_format():
    from pipeline import mae_recenzie
    writer, reviewers = summarize.load_agents()
    assert "text" in writer.command and "--json" not in reviewers[1].command  # agenti.toml neschimbat
    claude = mae_recenzie.image_command(writer, [])
    assert claude.count("--output-format") == 1 and "stream-json" in claude
    codex = mae_recenzie.image_command(reviewers[1], [])
    assert codex.count("--json") == 1


def test_other_clis_run_unchanged_with_unknown_usage(usage):
    echo = Agent("altul", fake("print(json.dumps({'ok': True}))"))
    assert summarize.measured_command(echo) == echo.command
    assert summarize.ask(echo, "x") == {"ok": True}
    assert usage.calls[0]["ok"] and usage.calls[0]["tokens"] is None


def test_a_timed_out_request_is_counted_with_unknown_usage(usage):
    slow = Agent("lent", fake("import time; time.sleep(5)"), timeout=1)
    with pytest.raises(summarize.AgentError):
        summarize.ask(slow, "x", tries=1)
    [call] = usage.calls
    assert call["agent"] == "lent" and call["tokens"] is None and not call["ok"] and call["seconds"] >= 0.9


def test_the_usage_section_sums_per_agent_and_marks_missing_measurements(tmp_path, usage):
    usage.add("Opus", 60, {"input": 10, "cache_read": 5, "cache_write": 1, "output": 3, "cost_usd": 0.5}, ok=True)
    usage.add("Opus", 30, None, ok=False)
    usage.add("Astra", 120, {"input": 7, "cache_read": 0, "cache_write": 0, "output": 2}, ok=True)
    usage.add("Carbon", 6, None, ok=True)
    text = "\n".join(usage.section())
    assert text.startswith("## Consum") and "Durată însumată (min)" in text
    assert "| Opus | 2 | 1 | 1 | 10 | 5 | 1 | 3 | 0.50 | 1.5 |" in text
    assert "| Astra | 1 | 0 | 0 | 7 | 0 | 0 | 2 | – | 2.0 |" in text
    assert "| Carbon | 1 | 0 | 1 | – | – | – | – | – | 0.1 |" in text
    assert "## Consum" not in summarize.report([], [], date(2026, 12, 5))
    report = tmp_path / "r.md"
    report.write_text("# Raport\n\n## Anexă\n")
    usage.append_to(report)
    assert report.read_text().rstrip().endswith("| Carbon | 1 | 0 | 1 | – | – | – | – | – | 0.1 |")
    usage.reset()
    assert usage.section() == ["## Consum", "", "Nicio cerere către modele.", ""]


def test_a_codex_error_item_after_a_favourable_answer_fails(tmp_path, monkeypatch, usage):
    error = json.dumps({"type": "item.completed", "item": {"id": "item_1", "type": "error", "message": "rupt"}})
    out = CODEX_OUT.replace('{"type": "turn.completed"', error + '\n{"type": "turn.completed"')
    fake_cli(tmp_path, monkeypatch, "codex", out)
    with pytest.raises(summarize.AgentError, match="rupt"):
        summarize.ask(Agent("Astra", ["codex", "exec", "-"]), "x", tries=1)
    assert usage.calls[0]["tokens"]["cache_read"] == 15104 and not usage.calls[0]["ok"]  # consumul rămâne


def test_a_codex_reconnect_error_followed_by_an_answer_is_fine(tmp_path, monkeypatch, usage):
    error = json.dumps({"type": "error", "message": "Reconnecting... 1/5"})
    out = CODEX_OUT.replace('{"type": "item.completed"', error + '\n{"type": "item.completed"', 1)
    fake_cli(tmp_path, monkeypatch, "codex", out)
    assert summarize.ask(Agent("Astra", ["codex", "exec", "-"]), "x", tries=1) == {"ok": True}
    late = CODEX_OUT + "\n" + error
    fake_cli(tmp_path, monkeypatch, "codex", late)
    with pytest.raises(summarize.AgentError, match="Reconnecting"):
        summarize.ask(Agent("Astra", ["codex", "exec", "-"]), "x", tries=1)


def test_a_claude_envelope_without_usage_has_unknown_usage(tmp_path, monkeypatch, usage):
    bare = {k: v for k, v in CLAUDE_OUT.items() if k not in ("usage", "total_cost_usd")}
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps(bare))
    assert summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1) == {"ok": True}
    assert usage.calls[0]["tokens"] is None


def test_a_nonzero_exit_is_an_error_whatever_stdout_says(tmp_path, monkeypatch, usage):
    fake_cli(tmp_path, monkeypatch, "claude", "nu e plic", code=2)
    with pytest.raises(summarize.AgentError, match="codul 2"):
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1)
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps(CLAUDE_OUT), code=1)
    with pytest.raises(summarize.AgentError, match="codul 1"):
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1)
    assert [c["ok"] for c in usage.calls] == [False, False]
    assert usage.calls[0]["tokens"] is None and usage.calls[1]["tokens"]["output"] == 9


def test_missing_usage_fields_stay_unknown_instead_of_zero(tmp_path, monkeypatch, usage):
    cost_only = {**CLAUDE_OUT, "usage": {}}
    partial = {**CLAUDE_OUT, "usage": {"output_tokens": 4}, "total_cost_usd": None}
    for out in (cost_only, partial):
        fake_cli(tmp_path, monkeypatch, "claude", json.dumps(out))
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1)
    assert [c["tokens"] for c in usage.calls] == [{"cost_usd": 0.2196284}, {"output": 4}]
    empty = CODEX_OUT.replace('"usage": {"input_tokens"', '"ignorat": {"input_tokens"')
    fake_cli(tmp_path, monkeypatch, "codex", empty)
    summarize.ask(Agent("Astra", ["codex", "exec", "-"]), "x", tries=1)
    assert usage.calls[2]["tokens"] is None
    assert "| Opus | 2 | 0 | 0 | – | – | – | 4 | 0.22 |" in "\n".join(usage.section())
    assert "| Astra | 1 | 0 | 1 | – | – | – | – | – |" in "\n".join(usage.section())


def test_codex_usage_of_several_turns_adds_up(tmp_path, monkeypatch, usage):
    fake_cli(tmp_path, monkeypatch, "codex", CODEX_OUT + "\n" + CODEX_OUT)
    summarize.ask(Agent("Astra", ["codex", "exec", "-"]), "x", tries=1)
    assert usage.calls[0]["tokens"] == {"input": 9676, "cache_read": 30208, "cache_write": 0, "output": 18}


def test_a_nonzero_exit_keeps_the_envelope_error_next_to_stderr(tmp_path, monkeypatch, usage):
    bad = {**CLAUDE_OUT, "is_error": True, "subtype": "error_during_execution", "result": "limită atinsă"}
    bin_log = fake_cli(tmp_path, monkeypatch, "claude", json.dumps(bad), code=1)
    script = bin_log.parent / "bin" / "claude"
    script.write_text(script.read_text().replace("sys.stdout.write", "sys.stderr.write('avertisment\\n'); sys.stdout.write"))
    with pytest.raises(summarize.AgentError, match="limită atinsă.*avertisment"):
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1)


def test_a_deeply_nested_answer_is_an_error_not_a_crash(tmp_path, monkeypatch, usage):
    fake_cli(tmp_path, monkeypatch, "claude", "[" * 100000)
    with pytest.raises(summarize.AgentError):
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1)
    with pytest.raises(summarize.AgentError):
        summarize.parse_json('{"a": ' + "[" * 100000 + "]" * 100000 + "}")


def test_invalid_bytes_in_a_favourable_answer_are_an_error_not_an_approval(tmp_path, monkeypatch, usage):
    log = fake_cli(tmp_path, monkeypatch, "claude", "", code=0)
    script = log.parent / "bin" / "claude"
    verdict = json.dumps({**CLAUDE_OUT, "result": '{"ok": true, "note": "XX"}'}).encode().replace(b"XX", b"\xff")
    patched = script.read_text().replace("sys.exit(", f"sys.stdout.buffer.write({verdict!r}); "
                                         "sys.stderr.buffer.write(b'\\xfe'); sys.exit(")
    assert patched != script.read_text()
    script.write_text(patched)
    with pytest.raises(summarize.AgentError, match="UTF-8"):
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1)
    [call] = usage.calls
    assert not call["ok"] and call["tokens"]["output"] == 9


def test_a_wrapped_cli_envelope_is_never_read_as_a_verdict(tmp_path, monkeypatch, usage):
    wrapped = Agent("Opus", ["env", "claude", "-p", "--output-format", "json"])
    assert summarize.cli(wrapped) is None and summarize.measured_command(wrapped) == wrapped.command
    assert summarize.cli(Agent("x", ["claude", "--model", "m", "-p"])) is None  # numai prefixul direct
    bad = {**CLAUDE_OUT, "is_error": True, "result": "API Error: 500"}
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps(bad))
    with pytest.raises(summarize.AgentError, match="plicul JSON"):
        summarize.ask(wrapped, "x", tries=1)
    fake_cli(tmp_path, monkeypatch, "codex", CODEX_OUT)
    with pytest.raises(summarize.AgentError, match="plicul JSON"):
        summarize.ask(Agent("Astra", ["env", "codex", "exec", "--json", "-"]), "x", tries=1)
    assert [c["ok"] for c in usage.calls] == [False, False]


def test_the_report_with_its_usage_is_written_before_the_summaries(tmp_path, monkeypatch):
    import gzip
    data = tmp_path / "data"
    (data / "processed" / "regulations").mkdir(parents=True)
    (data / "processed" / "32099L0001.json").write_text(json.dumps(
        {"directive": {"celex": "32099L0001", "number": "2099/1", "title_ro": "Directiva"}}))
    (data / "raw" / "texts").mkdir(parents=True)
    (data / "raw" / "texts" / "32099L0001.ron.xhtml.gz").write_bytes(gzip.compress(
        b"<html><p>Articolul 1. Text scurt.</p></html>"))
    agents = tmp_path / "agenti.toml"
    q = lambda a: f'name = "{a.name}"\ncommand = {json.dumps(a.command)}\n'  # noqa: E731
    agents.write_text(f"[writer]\n{q(WRITER)}\n[[reviewers]]\n{q(APPROVE)}\n"
                      f"[[reviewers]]\n{q(Agent('aproba2', APPROVE.command))}")
    monkeypatch.setattr(summarize, "remove", lambda *_: None)

    def broken(*_):
        raise ValueError("fișier refuzat")
    monkeypatch.setattr(summarize, "insert", broken)
    report = tmp_path / "raport.md"
    with pytest.raises(ValueError, match="fișier refuzat"):
        summarize.main(["--data", str(data), "--agents", str(agents), "--report", str(report), "--offline",
                        "--only", "32099L0001"])
    assert f"| {WRITER.name} | 1 |" in report.read_text() and f"| {APPROVE.name} | 1 |" in report.read_text()


def test_a_wrapped_cli_error_is_retried_not_read_as_a_verdict(tmp_path, monkeypatch, usage):
    wrapped = Agent("Opus", ["env", "claude", "-p"])
    status = "stare: pornit\n" + json.dumps({**CLAUDE_OUT, "is_error": True, "result": "limită"})
    for out in (json.dumps({"type": "error", "message": "limită"}), status):
        fake_cli(tmp_path, monkeypatch, "claude", out)
        with pytest.raises(summarize.AgentError, match="plicul JSON"):
            summarize.ask(wrapped, "x")
    assert [c["ok"] for c in usage.calls] == [False] * 4  # fiecare reîncercată o dată


def test_a_new_codex_thread_drops_the_answer_of_the_previous_one(tmp_path, monkeypatch, usage):
    cut = CODEX_OUT + "\n" + json.dumps({"type": "thread.started", "thread_id": "y"})
    fake_cli(tmp_path, monkeypatch, "codex", cut)
    with pytest.raises(summarize.AgentError, match="niciun răspuns final"):
        summarize.ask(Agent("Astra", ["codex", "exec", "-"]), "x", tries=1)
    assert usage.calls[0]["tokens"]["cache_read"] == 15104 and not usage.calls[0]["ok"]


def test_an_unrepresentable_cost_is_unknown_and_the_tokens_stay(tmp_path, monkeypatch, usage):
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps(CLAUDE_OUT).replace("0.2196284", "1" + "0" * 400))
    assert summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1) == {"ok": True}
    assert usage.calls[0]["tokens"] == {"input": 2, "cache_read": 20722, "cache_write": 26912, "output": 9}


def test_the_usage_section_can_be_a_top_level_heading(usage):
    usage.add("Opus", 60, None, ok=True)
    assert usage.text(level=1).startswith("\n\n# Consum\n") and usage.text().startswith("\n\n## Consum\n")


def test_a_cli_event_inside_the_envelope_is_retried_not_read_as_a_verdict(tmp_path, monkeypatch, usage):
    inner = {**CLAUDE_OUT, "result": json.dumps({"type": "error", "message": "limită"})}
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps(inner))
    with pytest.raises(summarize.AgentError, match="nu un verdict"):
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x")
    assert [c["ok"] for c in usage.calls] == [False, False]
    assert all(c["tokens"]["output"] == 9 for c in usage.calls)
    # la o comandă nemăsurată, plicul pe mai multe rânduri după un rând de stare e prins pe obiectul extras
    env = {**CLAUDE_OUT, "is_error": True, "result": "limită"}
    fake_cli(tmp_path, monkeypatch, "claude", "stare\n" + json.dumps(env, indent=1))
    with pytest.raises(summarize.AgentError, match="nu un verdict"):
        summarize.ask(Agent("Opus", ["env", "claude", "-p"]), "x", tries=1)


@pytest.mark.parametrize("flag", [None, "absent"])
def test_a_claude_envelope_must_say_it_is_not_an_error(tmp_path, monkeypatch, usage, flag):
    env = {k: v for k, v in CLAUDE_OUT.items() if k != "is_error"} if flag == "absent" else {**CLAUDE_OUT,
                                                                                           "is_error": flag}
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps(env))
    with pytest.raises(summarize.AgentError, match="eroare"):
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1)


def test_any_result_envelope_is_not_a_verdict_even_without_is_error(tmp_path, monkeypatch, usage):
    bare = {"type": "result", "subtype": "error_max_turns", "result": "limită"}
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps(bare))
    with pytest.raises(summarize.AgentError):
        summarize.ask(Agent("Opus", ["env", "claude", "-p"]), "x", tries=1)
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps({**CLAUDE_OUT, "result": json.dumps(bare)}))
    with pytest.raises(summarize.AgentError, match="nu un verdict"):
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1)
    assert [c["ok"] for c in usage.calls] == [False, False]


def test_a_lone_surrogate_is_never_approved_and_its_error_can_be_written(tmp_path, monkeypatch, usage):
    approve = {**CLAUDE_OUT, "result": '{"ok": true, "text": "a\\ud800b"}'}
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps(approve))
    with pytest.raises(summarize.AgentError, match="surogat"):
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1)
    failed = {**CLAUDE_OUT, "is_error": True, "result": "a\ud800b"}
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps(failed))
    with pytest.raises(summarize.AgentError) as e:
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1)
    report = tmp_path / "r.md"
    report.write_text(str(e.value), encoding="utf-8")  # nu ridică UnicodeEncodeError
    usage.append_to(report)
    assert "\\ud800" in report.read_text(encoding="utf-8") and "## Consum" in report.read_text(encoding="utf-8")


def test_a_lone_surrogate_outside_the_verdict_still_fails_the_request(tmp_path, monkeypatch, usage):
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps({**CLAUDE_OUT, "result": 'notă \ud800\n{"ok": true}'}))
    with pytest.raises(summarize.AgentError, match="surogat"):
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1)
    assert [c["ok"] for c in usage.calls] == [False]


def test_romanian_diacritics_and_emoji_pass_unchanged(tmp_path, monkeypatch, usage):
    text = "Țările își transpun directiva până în 2027 — șț ăâî ŞŢ 😀 🇷🇴"
    escaped = json.dumps({"ok": True, "text": text})  # escape-uri \\uXXXX, perechi de surogate la emoji
    for result in (json.dumps({"ok": True, "text": text}, ensure_ascii=False), escaped):
        fake_cli(tmp_path, monkeypatch, "claude", json.dumps({**CLAUDE_OUT, "result": result}))
        assert summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1) == {"ok": True, "text": text}
    assert [c["ok"] for c in usage.calls] == [True, True]


def test_errors_before_the_cli_answers_are_printable(tmp_path, usage):
    with pytest.raises(summarize.AgentError) as e:
        summarize.ask(Agent("lipsă\ud800", ["nu-exista-acest-cli-xyz"]), "x", tries=1)
    assert "\\ud800" in str(e.value)
    report = tmp_path / "r.md"
    report.write_text(str(e.value), encoding="utf-8")
    usage.append_to(report)  # și numele agentului se scrie în „Consum”
    assert "| lipsă\\ud800 | 1 | 1 |" in report.read_text(encoding="utf-8")


def test_a_prompt_too_long_for_an_argument_is_counted_as_failed_attempts(usage):
    agent = Agent("agy", ["nu-exista-acest-cli-xyz"], prompt_as_arg=True)
    with pytest.raises(summarize.AgentError, match="prea mult"):
        summarize.ask(agent, "x" * (summarize.MAX_ARG + 1))
    assert usage.calls == [{"agent": "agy", "seconds": 0.0, "tokens": None, "ok": False}] * 2
    assert "| agy | 2 | 2 | 2 |" in "\n".join(usage.section())


def test_any_claude_event_is_not_a_verdict(tmp_path, monkeypatch, usage):
    event = {"type": "assistant", "error": "rate_limit", "message": {"content": []}}
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps(event))
    with pytest.raises(summarize.AgentError):
        summarize.ask(Agent("Opus", ["env", "claude", "-p"]), "x", tries=1)
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps({**CLAUDE_OUT, "result": json.dumps(event)}))
    with pytest.raises(summarize.AgentError, match="nu un verdict"):
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1)
    assert [c["ok"] for c in usage.calls] == [False, False]


def test_an_error_reported_with_exit_code_zero_is_still_an_error(tmp_path, monkeypatch, usage):
    bad = {**CLAUDE_OUT, "is_error": True, "subtype": "success", "result": "API Error: 500"}
    fake_cli(tmp_path, monkeypatch, "claude", json.dumps(bad))
    with pytest.raises(summarize.AgentError, match="API Error: 500"):
        summarize.ask(Agent("Opus", ["claude", "-p"]), "x", tries=1)
    failed = CODEX_OUT.replace('{"type": "turn.completed"', '{"type": "turn.failed", "error": {"message": "limită"}}\n'
                               '{"type": "turn.completed"')
    fake_cli(tmp_path, monkeypatch, "codex", failed)
    with pytest.raises(summarize.AgentError, match="limită"):
        summarize.ask(Agent("Astra", ["codex", "exec", "-"]), "x", tries=1)
    assert [c["ok"] for c in usage.calls] == [False, False]
