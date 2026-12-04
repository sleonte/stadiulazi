"""Runda de rezumate (pipeline/summarize.py), cu agenți falși: scripturi Python care citesc cererea de pe
stdin și răspund cu JSON, ca CLI-urile adevărate."""

import json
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
    assert summarize.main([*base, "--max-source", "100000", "--timeout", "60"]) == 0
    assert "limita" not in report.read_text() and "neaprobat" in report.read_text()
    with pytest.raises(SystemExit):
        summarize.main([*base, "--max-source", "0"])
