"""Filtrul „Te privesc direct” (pipeline/cetateni.py, pipeline/cetateni_round.py), cu agenți falși."""

import sys
from datetime import date

import pytest

from pipeline import cetateni, cetateni_round, personal_round, summarize
from pipeline.summarize import Act, Agent
from test_personal import SUMMARY, TEXT

ITEMS = [cetateni_round.Item("32026L0001", "directive", "Directiva 2026/1", "privind creditele", "Reguli pentru credite."),
         cetateni_round.Item("32026R0002", "regulation", "Regulamentul (UE) 2026/2", "privind statisticile",
                             "Statele transmit date.")]


def fake(code: str) -> list[str]:
    return [sys.executable, "-c", "import json, re, sys\nprompt = sys.stdin.read()\n"
            "acts = re.findall(r'^### (\\S+)$', prompt, re.M)\n" + code]


# Scriitorul: „da” pentru directive, „nu” pentru regulamente.
WRITER = Agent("Gemini 4 Neon", fake(
    "print(json.dumps({'acte': [{'celex': c, 'te_priveste': c[5] == 'L', 'motiv': 'm'} for c in acts]}))"))
AGREES = Agent("Opus 5.5", fake("print(json.dumps({'acte': [{'celex': c, 'de_acord': True, 'motiv': 'ok'} for c in acts]}))"))
AGREES2 = Agent("GPT-6.2 Astra", AGREES.command)
# Nu e de acord cu nimic despre regulament.
PICKY = Agent("GPT-6.2 Astra", fake(
    "print(json.dumps({'acte': [{'celex': c, 'de_acord': c[5] == 'L', 'motiv': 'nu'} for c in acts]}))"))
BROKEN = Agent("Gemini 4 Neon", [sys.executable, "-c", "import sys; sys.exit(1)"])


def _entry(**kw) -> dict:
    return {"celex": "32026L0001", "te_priveste": True, "motiv": "drepturi la credit", "checked": "2026-12-06",
            "writer": "Gemini 4 Neon", "reviewers": ["Opus 5.5", "GPT-6.2 Astra"], **kw}


def test_add_and_load(tmp_path):
    out = tmp_path / "cetateni.yaml"
    cetateni.add([_entry(checked=date(2026, 12, 6)), _entry(celex="32026R0002", te_priveste=False)], out)
    cetateni.add([_entry(te_priveste=False)], out)  # o intrare nouă o înlocuiește pe cea veche
    assert out.read_text().startswith("# Clasificarea")
    assert cetateni.load(out) == {"32026L0001": False, "32026R0002": False}
    assert cetateni.load(tmp_path / "lipsa.yaml") == {}


@pytest.mark.parametrize("bad, message", [
    ({"te_priveste": "da"}, "true sau false"),
    ({"reviewers": ["Opus 5.5"]}, "doi recenzenți"),
    ({"reviewers": ["Opus 5.5", "Opus 5.5"]}, "doi recenzenți"),
    ({"motiv": " "}, "motivul"),
    ({"celex": "2026/1"}, "CELEX"),
    ({"checked": "ieri"}, "dată"),
    ({"writer": ""}, "scriitorul"),
])
def test_load_refuses_bad_entries(tmp_path, bad, message):
    import yaml
    out = tmp_path / "cetateni.yaml"
    out.write_text(yaml.safe_dump([_entry(**bad)], allow_unicode=True))
    with pytest.raises(ValueError, match=message):
        cetateni.load(out)


def test_load_refuses_duplicates(tmp_path):
    import yaml
    out = tmp_path / "cetateni.yaml"
    out.write_text(yaml.safe_dump([_entry(), _entry()]))
    with pytest.raises(ValueError, match="de două ori"):
        cetateni.load(out)


def test_the_repository_file_loads():
    cetateni.load()


def test_only_what_every_reviewer_approves_is_written(tmp_path):
    out = tmp_path / "cetateni.yaml"
    raport = tmp_path / "dezacord.jsonl"
    totals = cetateni_round.classify(ITEMS, WRITER, [AGREES, PICKY], raport=raport, path=out, log=lambda _: None)
    assert totals == {"da": 1, "nu": 0, "dezacord": 1, "erori": 0}
    assert cetateni.load(out) == {"32026L0001": True}  # regulamentul rămâne neclasificat, după a doua rundă
    assert '"32026R0002"' in raport.read_text()
    cetateni_round.classify(ITEMS, WRITER, [AGREES, AGREES2], path=out, log=lambda _: None)
    assert cetateni.load(out) == {"32026L0001": True, "32026R0002": False}


def test_given_decisions_are_only_reviewed(tmp_path):
    out = tmp_path / "cetateni.yaml"
    given = {"32026L0001": {"te_priveste": True, "motiv": "a"}, "32026R0002": {"te_priveste": True, "motiv": "b"}}
    # Scriitorul nu e întrebat pentru decizia dată; e întrebat numai la revizie, unde aici eșuează: lotul nu scrie nimic.
    totals = cetateni_round.classify(ITEMS, BROKEN, [AGREES, PICKY], given, "Opus 5.5", path=out, log=lambda _: None)
    assert totals["erori"] == 2 and cetateni.load(out) == {}
    totals = cetateni_round.classify(ITEMS, BROKEN, [AGREES, AGREES2], given, "Opus 5.5", path=out, log=lambda _: None)
    assert totals == {"da": 2, "nu": 0, "dezacord": 0, "erori": 0}
    import yaml
    assert {e["writer"] for e in yaml.safe_load(out.read_text())} == {"Opus 5.5"}  # cine a decis, nu scriitorul de azi
    with pytest.raises(ValueError, match="given_by"):
        cetateni_round.classify(ITEMS, BROKEN, [AGREES, AGREES2], given, path=out)


def test_an_answer_with_other_acts_is_refused():
    with pytest.raises(summarize.AgentError, match="nu sunt cele din lot"):
        cetateni_round.decisions({"acte": [{"celex": "32026L0001", "te_priveste": True, "motiv": "m"}]}, ITEMS,
                                 "te_priveste")
    with pytest.raises(summarize.AgentError, match="intrare greșită"):
        cetateni_round.decisions({"acte": [{"celex": "32026L0001", "te_priveste": "da", "motiv": "m"}]}, ITEMS[:1],
                                 "te_priveste")


def test_from_personal():
    got = cetateni_round.from_personal({
        "32026L0001": {"text": TEXT},
        "32026L0002": {"applies": False, "reason": "privește  autoritățile"},
    })
    assert got["32026L0001"]["te_priveste"] is True and TEXT in got["32026L0001"]["motiv"]
    assert got["32026L0002"] == {"te_priveste": False, "motiv": "privește autoritățile"}


def test_personal_round_keeps_the_decision_when_the_text_is_rejected(tmp_path, monkeypatch):
    act = Act("32026L0001", "directive", "Directiva 2026/1", "privind creditele")
    no = personal_round.Outcome(act, SUMMARY, reason="privește autoritățile")
    rejected = personal_round.Outcome(act, SUMMARY, summarize.Result(act, text=TEXT, rounds=[{}], accepted=False))
    failed = personal_round.Outcome(act, SUMMARY, summarize.Result(act, error="eroare"))
    assert personal_round.decision(no) == {"te_priveste": False, "motiv": "privește autoritățile"}
    assert personal_round.decision(rejected)["te_priveste"] is True
    assert TEXT not in personal_round.decision(rejected)["motiv"]  # afirmațiile respinse nu ajung în fișier
    assert personal_round.decision(failed) is None
    late = personal_round.Outcome(act, SUMMARY, summarize.Result(act, text=TEXT, rounds=[{}], error="revizia a eșuat"))
    assert personal_round.decision(late) is None
    out = tmp_path / "cetateni.yaml"
    monkeypatch.setattr(cetateni, "FILE", out)
    report = tmp_path / "raport.md"
    report.write_text("")
    personal_round.classify([rejected], BROKEN, [AGREES, AGREES2], report)
    assert cetateni.load(out) == {"32026L0001": True} and "1 da, 0 nu" in report.read_text()


def test_prompts_compose():
    summarize.check_prompts("cetateni_scriitor.md", "cetateni_recenzent.md", "cetateni_revizie.md")


def test_a_duplicate_verdict_is_refused():
    with pytest.raises(summarize.AgentError, match="de două ori"):
        cetateni_round.decisions({"acte": [{"celex": "32026L0001", "de_acord": False, "motiv": "nu"},
                                           {"celex": "32026L0001", "de_acord": True, "motiv": "da"}]}, ITEMS[:1],
                                 "de_acord")


def test_add_never_breaks_the_file(tmp_path):
    out = tmp_path / "cetateni.yaml"
    cetateni.add([_entry()], out)
    before = out.read_text()
    with pytest.raises(ValueError):
        cetateni.add([_entry(celex="32016R0679R(01)")], out)
    assert out.read_text() == before and not list(tmp_path.glob("*.tmp"))
    assert "&id" not in out.read_text()


def test_a_dispute_removes_the_old_entry_and_an_error_keeps_it(tmp_path):
    out = tmp_path / "cetateni.yaml"
    cetateni.add([_entry(celex="32026R0002", te_priveste=True)], out)
    cetateni_round.classify(ITEMS[1:], BROKEN, [AGREES, AGREES2], path=out, log=lambda _: None)
    assert cetateni.load(out) == {"32026R0002": True}  # eroare: nimic nou hotărât
    lines = []
    cetateni_round.classify(ITEMS[1:], WRITER, [AGREES, PICKY], path=out, log=lines.append)
    assert cetateni.load(out) == {}  # dezacord: intrarea veche nu mai are acordul recenzenților
    assert any("32026R0002" in m and "nu" in m for m in lines)  # fără raport, motivele apar în jurnal


def test_a_decision_changed_at_revision_is_the_one_written(tmp_path):
    out = tmp_path / "cetateni.yaml"
    # Scriitorul spune întâi „da” pentru regulament; la revizie (prompt cu „Obiecțiile”), „nu”.
    flip = Agent("Gemini 4 Neon", fake(
        "rev = 'Obiecțiile recenzenților' in prompt\n"
        "print(json.dumps({'acte': [{'celex': c, 'te_priveste': not rev, 'motiv': 'm'} for c in acts]}))"))
    # Recenzentul e de acord numai cu „nu”.
    only_no = Agent("GPT-6.2 Astra", fake(
        "print(json.dumps({'acte': [{'celex': c, 'de_acord': 'te_priveste = false' in prompt.split('### ' + c)[1]"
        ".split('###')[0], 'motiv': 'm'} for c in acts]}))"))
    totals = cetateni_round.classify(ITEMS[1:], flip, [AGREES, only_no], path=out, log=lambda _: None)
    assert totals["nu"] == 1 and cetateni.load(out) == {"32026R0002": False}


def test_classify_needs_two_distinct_reviewers(tmp_path):
    with pytest.raises(ValueError, match="doi recenzenți"):
        cetateni_round.classify(ITEMS, WRITER, [AGREES, Agent(" opus 5.5", AGREES.command)], path=tmp_path / "c.yaml")


def test_a_filter_failure_keeps_the_personal_sections(tmp_path, monkeypatch):
    from test_personal import APPROVE, APPROVE2, WRITES, _data
    import json as _json
    data = _data(tmp_path / "data")
    agents = tmp_path / "agenti.toml"
    q = lambda c: "[" + ", ".join(_json.dumps(x) for x in c) + "]"  # noqa: E731
    agents.write_text(f'[writer]\nname = "Opus 5.5"\ncommand = {q(WRITES.command)}\n'
                      f'[[reviewers]]\nname = "Fable 5.2"\ncommand = {q(APPROVE.command)}\n'
                      f'[[reviewers]]\nname = "GPT-6.2 Astra"\ncommand = {q(APPROVE2.command)}\n')
    out = tmp_path / "personal.yaml"
    out.write_text("")
    from pipeline import personal
    monkeypatch.setattr(personal, "FILE", out)
    monkeypatch.setattr(personal_round, "summaries", lambda: {"32026L0001": SUMMARY})
    write = personal_round.write
    monkeypatch.setattr(personal_round, "write", lambda done, today, reviewers: write(done, today, reviewers, out))
    bad = tmp_path / "cetateni.yaml"
    bad.write_text("- nu este o intrare\n")
    monkeypatch.setattr(cetateni, "FILE", bad)
    report = tmp_path / "raport.md"
    assert personal_round.main(["--data", str(data), "--agents", str(agents), "--report", str(report), "--offline",
                                "--write", "32026L0001"]) == 0
    assert personal.load(out)["32026L0001"]["text"] == TEXT
    rep = report.read_text()
    assert "Nescris:" in rep and rep.rstrip().split("\n## ")[-1].startswith("Consum")


def test_main_classifies_directives_only_through_the_personal_round(tmp_path, monkeypatch, capsys):
    from test_personal import _data
    data = _data(tmp_path / "data")
    monkeypatch.setattr(cetateni_round, "summaries", lambda: {"32026L0001": "Reguli pentru credite."})
    monkeypatch.setattr(cetateni, "FILE", tmp_path / "cetateni.yaml")
    assert cetateni_round.main(["--data", str(data), "32026L0001"]) == 2
    assert "32026L0001" in capsys.readouterr().err


def test_add_refuses_an_old_file_with_a_duplicate(tmp_path):
    import yaml
    out = tmp_path / "cetateni.yaml"
    out.write_text(yaml.safe_dump([_entry(), _entry(te_priveste=False)]))
    before = out.read_text()
    with pytest.raises(ValueError, match="de două ori"):
        cetateni.add([_entry(celex="32026R0002")], out)
    assert out.read_text() == before


def test_main_limit_and_empty_personal(tmp_path, monkeypatch):
    from pipeline import personal
    from test_personal import _data
    data = _data(tmp_path / "data")
    monkeypatch.setattr(cetateni_round, "summaries", lambda: {"32026L0001": "Reguli pentru credite."})
    monkeypatch.setattr(cetateni, "FILE", tmp_path / "cetateni.yaml")
    monkeypatch.setattr(personal, "FILE", tmp_path / "personal.yaml")
    assert cetateni_round.main(["--data", str(data), "--din-personal"]) == 0  # nimic de verificat: zero acte
    seen = []
    monkeypatch.setattr(cetateni_round, "items", lambda _: [ITEMS[1]])  # un regulament eligibil
    monkeypatch.setattr(cetateni_round, "classify", lambda todo, *a, **k: seen.append(todo) or
                        {"da": 0, "nu": 0, "dezacord": 0, "erori": 0})
    assert cetateni_round.main(["--data", str(data), "--limit", "0"]) == 0
    assert seen == [[]]
    with pytest.raises(SystemExit):
        cetateni_round.main(["--data", str(data), "--limit", "-1"])
