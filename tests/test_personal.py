"""Secțiunea „Ce înseamnă pentru tine” (pipeline/personal.py, pipeline/personal_round.py), cu agenți falși."""

import gzip
import json
import re
import sys
from datetime import date

import pytest

from pipeline import build, personal, personal_round, summarize
from pipeline.summarize import Act, Agent
from test_pipeline import _home_report, _ro_report, raw, statuses  # noqa: F401  # `raw`, `statuses`: fixture-urile fișei de probă

SUMMARY = {"text": "Stabilește reguli pentru credite. Statele trebuie să facă un lucru.",
           "sources": [{"label": "EUR-Lex, textul Directivei 2026/1",
                        "url": "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32026L0001",
                        "retrieved": "2026-12-04"}],
           "checked": "2026-12-04", "reviewed": "auto", "basis": "text", "reviewers": ["a", "b"]}
TEXT = "Directiva cere statelor să-ți asigure că, de la 1 mai 2027, creditorul îți arată costul. Atunci vei putea renunța în 14 zile. Nu plătești penalități. Poți cere informații."


def _entry(**kw) -> dict:
    return {"celex": "32026L0001", "text": TEXT, "checked": date(2026, 12, 4), "reviewers": ["Fable 5.2", "GPT-6.2 Astra"],
            "sources": [{"label": "EUR-Lex, textul Directivei 2026/1",
                         "url": "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32026L0001"}],
            "summary": personal.summary_key(SUMMARY), **kw}


def test_section_only_next_to_the_summary_it_was_written_from():
    entries = {"32026L0001": _entry()}
    got = personal.current("32026L0001", SUMMARY, entries)
    assert got["text"] == TEXT and got["reviewers"] == 2
    assert personal.current("32026L0001", None, entries) is None  # fără rezumat pe pagină
    assert personal.current("32026L0001", {**SUMMARY, "text": "Alt rezumat. Cu două fraze."}, entries) is None
    moved = {**SUMMARY, "sources": [{**SUMMARY["sources"][0], "url": "https://eur-lex.europa.eu/x"}]}
    assert personal.current("32026L0001", moved, entries) is None  # rezumat scris din altă sursă
    # data verificării rezumatului sau a preluării nu contează
    assert personal.current("32026L0001", {**SUMMARY, "checked": "2027-01-01"}, entries)
    assert personal.current("32026L0001", SUMMARY, {"32026L0001": _entry(text="Prea scurt.")}) is None
    six = "Unu. Doi. Trei. Patru. Cinci. Șase."
    assert personal.current("32026L0001", SUMMARY, {"32026L0001": _entry(text=six)}) is None
    long = " ".join(["cuvânt"] * 200) + ". Două cuvinte."  # fără limită de cuvinte (2026-12-04)
    assert personal.current("32026L0001", SUMMARY, {"32026L0001": _entry(text=long)})


def test_not_applicable_never_shows():
    e = {"celex": "32026L0001", "applies": False, "reason": "privește autoritățile", "checked": date(2026, 12, 4),
         "summary": personal.summary_key(SUMMARY)}
    assert personal.current("32026L0001", SUMMARY, {"32026L0001": e}) is None


def _write(tmp_path, entries):
    import yaml
    p = tmp_path / "personal.yaml"
    p.write_text(yaml.safe_dump(entries, allow_unicode=True))
    return p


@pytest.mark.parametrize("bad, message", [
    ({"reviewers": ["Fable 5.2"]}, "doi recenzenți"),
    ({"reviewers": ["Fable", "fable"]}, "doi recenzenți"),
    ({"summary": "abc"}, "16 caractere"),
    ({"sources": [{"label": "x", "url": "https://example.com/"}]}, "surse EUR-Lex"),
    ({"applies": "nu"}, "true sau false"),
    ({"applies": 0, "reason": "x"}, "true sau false"),
    ({"applies": 1}, "true sau false"),
    ({"applies": False}, "lipsește reason"),
    ({"applies": False, "reason": "x"}, "nu are text"),
    ({"checked": "4.12.2026"}, "nu este o dată"),
])
def test_load_refuses_bad_entries(tmp_path, bad, message):
    with pytest.raises(ValueError, match=message):
        personal.load(_write(tmp_path, [_entry(**bad)]))
    with pytest.raises(ValueError, match="de două ori"):
        personal.load(_write(tmp_path, [_entry(), _entry()]))
    assert personal.load(_write(tmp_path, [_entry()]))["32026L0001"]["checked"] == date(2026, 12, 4)


def test_the_repository_file_loads():
    personal.load()


def _report(raw):
    return _ro_report(raw)


def test_page_shows_the_section_with_its_source_and_provenance(raw, statuses):
    report = _report(raw)
    summary = report.regulation.summary.model_dump(mode="json")
    e = _entry(celex="32023R1804", text="Operatorul trebuie să-ți arate prețul. Poți plăti cu cardul.",
               sources=[{"label": s["label"], "url": s["url"]} for s in summary["sources"]],
               summary=personal.summary_key(summary))
    section = build.personal_section(report, "regulation", {"32023R1804": e})
    assert section and section["text"] == e["text"]
    page = build._env().get_template("regulament.html").render(root="../../", personal=section,
                                                                **build.regulation_context(report, {}))
    block = page.split('id="ce-inseamna-pentru-tine"', 1)[1].split("</section>", 1)[0]
    assert "Ce înseamnă pentru tine" in block and e["text"] in block and "Nu a fost citit încă de un om." in block
    assert 'href="#despre-textele-automate"' in block and "Regulamentul se aplică direct" in block
    assert "Stadiul României" not in block and "preia în lege" not in block
    assert page.index('id="ce-inseamna-pentru-tine"') < page.index('class="lead"') < page.index('id="despre-textele-automate"')
    note = page.split('id="despre-textele-automate"', 1)[1].split("</aside>", 1)[0]
    assert page.count('id="despre-textele-automate"') == 1 and note.count(summary["sources"][0]["url"]) == 1
    assert "Textul pe EUR-Lex" in note and 'datetime="2026-12-04"' in note and "cel puțin două modele AI independente" in note
    from pipeline import content
    glossary = content.load_glossary(build.ROOT / "content" / "glossary.yaml")
    directive = build._env().get_template("directive.html").render(
        root="../../", personal=section, **build._context(_home_report(raw, statuses), glossary, {}))
    block = directive.split('id="ce-inseamna-pentru-tine"', 1)[1].split("</section>", 1)[0]
    assert e["text"] in block and 'href="#h-ro-status"' in block and "trebuie să le preia în lege" in block
    assert directive.index('id="ce-inseamna-pentru-tine"') < directive.index('id="tl-h"')  # înainte de cronologie
    assert 'id="h-ro-status" tabindex="-1"' in directive
    without = build._env().get_template("regulament.html").render(root="../../", **build.regulation_context(report, {}))
    assert "ce-inseamna-pentru-tine" not in without
    report.regulation.summary = None
    assert build.personal_section(report, "regulation", {"32023R1804": e}) is None


def _summary(day=date(2026, 12, 6), reviewed="auto", n=2, url="https://eur-lex.europa.eu/legal-content/RO/LSU/?uri=CELEX:32026L0001"):
    from pipeline.models import Source, Summary
    return Summary(text="Stabilește reguli. Se aplică în Uniune.", checked=day, reviewed=reviewed, reviewers=["x"] * n,
                   sources=[Source(label="EUR-Lex, sinteza", url=url, retrieved=day)])


def test_one_note_covers_every_automatic_text():
    """D-018, D-021: o singură notă; verificarea de către modele AI se spune o dată, ca prag; data comună tot o dată."""
    d6, d4, d2, d7 = date(2026, 12, 6), date(2026, 12, 4), date(2026, 12, 2), date(2026, 12, 7)
    lsu = "https://eur-lex.europa.eu/legal-content/RO/LSU/?uri=CELEX:32026L0001"
    txt = "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32026L0001"
    you = lambda day=d6, n=2, url=lsu: {"text": "x", "checked": day, "reviewers": n, "sources": [{"label": "y", "url": url}]}  # noqa: E731
    ro = lambda day=d6: {"text": "x", "checked": day}  # noqa: E731

    def said(*args):
        lines = [re.sub(r"<[^>]+>", "", str(x)).replace("\xa0", " ") for x in build.text_note(*args)["lines"]]
        assert " ".join(lines).count("modele AI") == 1
        return lines

    origin = "din datele fișei și, când a fost folosit, dintr-un pasaj al comunicatului Comisiei."
    t, r = "„Ce înseamnă pentru tine”", "„Ce înseamnă pentru România”"
    assert build.text_note(None, None, None) is None and build.text_note(_summary(reviewed="human"), None, None) is None
    assert said(_summary(), None, None) == said(_summary(n=3), None, None) == [
        "Rezumatul a fost scris automat și verificat la 6 decembrie 2026 de cel puțin două modele AI independente. "
        "Nu a fost citit încă de un om."]
    assert said(_summary(reviewed="human"), you(d4), None) == [
        f"Textul {t} a fost scris automat și verificat la 4 decembrie 2026 de cel puțin două modele AI independente. "
        "Nu a fost citit încă de un om."]
    assert said(_summary(reviewed="human"), None, ro()) == [
        f"Textul {r} a fost scris automat {origin} A fost verificat la 6 decembrie 2026 de cel puțin două modele AI "
        "independente. Nu a fost citit încă de un om."]
    assert build.text_source_label(txt, "EUR-Lex, textul în limba engleză al Directivei 1975/442", True) == "Textul în engleză pe EUR-Lex"
    opening = "Texte scrise automat. Nu au fost citite încă de un om. Verificate de cel puțin două modele AI independente"
    on6, prov, alone = opening + " la 6 decembrie 2026.", f"{r} · {origin}", " D" + origin[1:]
    # aceeași zi: data intră în deschidere, oricâte modele are fiecare text
    assert said(_summary(), you(), None) == said(_summary(n=3), you(), None) == [on6]
    assert said(_summary(), you(), ro()) == said(_summary(n=3), you(), ro()) == said(_summary(reviewed="human"), you(), ro()) == [on6, prov]
    assert said(_summary(), None, ro()) == [on6, prov]
    # zile diferite: câte un rând pe zi, cu textele verificate atunci
    assert said(_summary(), you(d4), None) == said(_summary(n=3), you(d4), None) == [
        opening + ".", "Rezumatul · 6 decembrie 2026.", f"{t} · 4 decembrie 2026."]
    assert said(_summary(), None, ro(d7)) == [opening + ".", "Rezumatul · 6 decembrie 2026.", f"{r} · 7 decembrie 2026." + alone]
    assert said(_summary(reviewed="human"), you(d4), ro()) == [
        opening + ".", f"{t} · 4 decembrie 2026.", f"{r} · 6 decembrie 2026." + alone]
    assert said(_summary(), you(d4), ro()) == [
        opening + ".", f"Rezumatul și {r} · 6 decembrie 2026.", f"{t} · 4 decembrie 2026.", prov]
    assert said(_summary(), you(d4), ro(d4)) == [
        opening + ".", "Rezumatul · 6 decembrie 2026.", f"{t} și {r} · 4 decembrie 2026.", prov]
    assert said(_summary(), you(), ro(d2)) == [
        opening + ".", f"Rezumatul și {t} · 6 decembrie 2026.", f"{r} · 2 decembrie 2026." + alone]
    assert str(build.text_note(_summary(), you(d4), ro())["lines"][1]) == (  # numele în aldine, data în <time>, ca grup de cuvinte
        f'<strong>Rezumatul și {r}</strong> · <time datetime="2026-12-06">6\xa0decembrie\xa02026</time>.')
    assert said(_summary(), you(d4), ro(d2)) == [
        opening + ".", "Rezumatul · 6 decembrie 2026.", f"{t} · 4 decembrie 2026.", f"{r} · 2 decembrie 2026." + alone]
    # sursa comună apare o dată; una care ține de un singur text spune al cui e
    assert build.text_note(_summary(), you(), None)["sources"] == [("Sinteza pe EUR-Lex", lsu)]
    assert build.text_note(_summary(), you(url=txt), None)["sources"] == [
        ("Sinteza pe EUR-Lex · rezumat", lsu), ("Textul pe EUR-Lex · pentru tine", txt)]
    assert build.text_note(_summary(reviewed="human"), None, ro())["sources"] == []


def fake(code: str) -> list[str]:
    return [sys.executable, "-c", "import json, sys\nprompt = sys.stdin.read()\n" + code]


ACT = Act("32026L0001", "directive", "Directiva 2026/1", "Directiva 2026/1 privind creditele")
APPROVE = Agent("Fable 5.2", fake(
    "print(json.dumps({'claims': [{'text': 'x', 'verdict': 'sustinuta'}], 'overall_objection': '', 'pass': True}))"))
APPROVE2 = Agent("GPT-6.2 Astra", APPROVE.command)
WRITES = Agent("Opus 5.5", fake(f"print(json.dumps({{'text': {TEXT!r}, 'claims': []}}))"))
DECLINES = Agent("Opus 5.5", fake("print(json.dumps({'nu_e_cazul': True, 'motiv': 'privește  autoritățile fiscale'}))"))


def _data(tmp_path):
    (tmp_path / "processed").mkdir(parents=True)
    (tmp_path / "raw" / "texts").mkdir(parents=True)
    d = {"celex": "32026L0001", "number": "2026/1", "title_ro": "privind creditele", "summary": None}
    (tmp_path / "processed" / "32026L0001.json").write_text(json.dumps({"directive": d}))
    with gzip.open(tmp_path / "raw" / "texts" / "32026L0001.ron.xhtml.gz", "wt") as f:
        f.write("<html><body><p>Creditorul arată costul. Consumatorul poate renunța în 14 zile.</p></body></html>")
    return tmp_path


def test_fresh_takes_only_acts_whose_summary_is_new_or_changed(tmp_path, monkeypatch):
    import yaml
    entries = [{"celex": "32026L0001", "basis": "text", "text": SUMMARY["text"], "checked": "2026-12-04",
                "reviewers": ["a", "b"], "sources": [{k: v for k, v in SUMMARY["sources"][0].items() if k != "retrieved"}]}]
    now = tmp_path / "acum"
    now.mkdir()
    (now / "summaries.yaml").write_text(yaml.safe_dump(entries, allow_unicode=True))
    (now / "regulation_summaries.yaml").write_text("")
    monkeypatch.setattr(personal_round.summarize, "FILES", {"directive": now / "summaries.yaml",
                                                            "regulation": now / "regulation_summaries.yaml"})
    before = tmp_path / "inainte"
    before.mkdir()
    (before / "summaries.yaml").write_text("")
    with pytest.raises(ValueError, match="lipsește"):  # o copie lipsă nu face eligibil orice rezumat
        personal_round.fresh(before)
    (before / "regulation_summaries.yaml").write_text("")
    assert personal_round.fresh(before) == ["32026L0001"]  # rezumat nou
    (before / "summaries.yaml").write_text(yaml.safe_dump([{**entries[0], "checked": "2026-11-01"}], allow_unicode=True))
    assert personal_round.fresh(before) == []  # numai data verificării diferă
    (before / "summaries.yaml").write_text(yaml.safe_dump([{**entries[0], "text": "Alt text. Cu două fraze."}], allow_unicode=True))
    assert personal_round.fresh(before) == ["32026L0001"]  # rescris
    acts = personal_round.processed(_data(tmp_path / "date"), {"32026L0001": SUMMARY})
    assert acts["32026L0001"][1] == SUMMARY  # rezumatul vine din content/, nu din data/processed


def test_round_writes_an_approved_section_and_a_not_applicable_one(tmp_path):
    data = _data(tmp_path / "data")
    act, summary = personal_round.processed(data, {"32026L0001": SUMMARY})["32026L0001"]
    src = personal_round.material(act, summary, data, None)
    assert (src.writer, src.reviewer, src.reviser) == ("tine_scriitor.md", "tine_recenzent.md", "tine_revizie.md")
    assert "14 zile" in src.text
    assert src.url == SUMMARY["sources"][0]["url"]
    ok = personal_round.run_one(act, summary, src, WRITES, [APPROVE, APPROVE2])
    assert ok.result.accepted and ok.result.text == TEXT
    out = tmp_path / "personal.yaml"
    out.write_text("# antet\n")
    personal_round.write([ok], date(2026, 12, 4), [APPROVE, APPROVE2], out)
    assert out.read_text().startswith("# antet\n")
    e = personal.load(out)["32026L0001"]
    assert e["reviewers"] == ["Fable 5.2", "GPT-6.2 Astra"] and personal.current("32026L0001", summary, {"32026L0001": e})
    no = personal_round.run_one(act, summary, src, DECLINES, [APPROVE, APPROVE2])
    assert no.result is None and no.reason == "privește autoritățile fiscale"
    personal_round.write([no], date(2026, 12, 5), [APPROVE, APPROVE2], out)
    e = personal.load(out)["32026L0001"]  # intrarea veche lasă locul celei noi
    assert e["applies"] is False and "text" not in e
    assert personal.current("32026L0001", summary, {"32026L0001": e}) is None


def test_material_is_exactly_the_source_cited_under_the_summary(tmp_path):
    data = _data(tmp_path)
    with gzip.open(data / "raw" / "texts" / "32026L0470.ron.xhtml.gz", "wt") as f:
        f.write("<html><body><p>Pragul devine 200.</p></body></html>")
    amended = {**SUMMARY, "sources": [*SUMMARY["sources"], {"label": "EUR-Lex, textul Directivei 2026/470",
               "url": "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32026L0470"}]}
    src = personal_round.material(ACT, amended, data, None)
    assert [a[1] for a in src.amendments] == ["https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32026L0470"]
    first = SUMMARY["sources"][0]
    for url in ("https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:32026L0001",  # textul englezesc
                "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32026L0002",  # alt act
                "https://eur-lex.europa.eu/legal-content/RO/LSU/?uri=CELEX:32026L0002"):
        with pytest.raises(personal_round.SourceError):
            personal_round.material(ACT, {**SUMMARY, "sources": [{**first, "url": url}]}, data, None)
    with pytest.raises(personal_round.SourceError):  # o sursă în plus nerecunoscută
        personal_round.material(ACT, {**SUMMARY, "sources": [first, {"label": "x", "url": "https://eur-lex.europa.eu/x"}]},
                                data, None)


def test_bad_writer_answers_decide_nothing(tmp_path):
    data = _data(tmp_path)
    src = personal_round.material(ACT, SUMMARY, data, None)
    for answer in ("{'nu_e_cazul': True}", "{'nu_e_cazul': True, 'motiv': 'x', 'text': 'Ceva. Altceva.'}",
                   "{'nu_e_cazul': 'da', 'motiv': 'x'}", "{'nu_e_cazul': True, 'motiv': True}",
                   "{'nu_e_cazul': True, 'motiv': 'x', 'text': ''}"):
        o = personal_round.run_one(ACT, SUMMARY, src, Agent("w", fake(f"print(json.dumps({answer}))")), [APPROVE, APPROVE2])
        assert o.reason is None and o.result.error and not o.result.accepted
    for flag in ("0", "0.0", "''"):  # numai `false` sau lipsa cheii trimit textul la recenzie
        o = personal_round.run_one(ACT, SUMMARY, src, Agent("w", fake(
            f"print(json.dumps({{'nu_e_cazul': {flag}, 'text': {TEXT!r}, 'claims': []}}))")), [APPROVE, APPROVE2])
        assert o.result.error and not o.result.accepted
    o = personal_round.run_one(ACT, SUMMARY, src, Agent("w", fake(
        f"print(json.dumps({{'nu_e_cazul': False, 'text': {TEXT!r}, 'claims': []}}))")), [APPROVE, APPROVE2])
    assert o.result.accepted
    o = personal_round.run_one(ACT, SUMMARY, src, Agent("w", fake("sys.exit(3)")), [APPROVE, APPROVE2])
    assert o.result.error and not o.result.accepted


def test_write_leaves_out_a_refused_entry_and_keeps_the_rest(tmp_path):
    data = _data(tmp_path / "data")
    src = personal_round.material(ACT, SUMMARY, data, None)
    ok = personal_round.run_one(ACT, SUMMARY, src, WRITES, [APPROVE, APPROVE2])
    out = tmp_path / "personal.yaml"
    out.write_text("")
    same_name = [APPROVE, Agent("fable 5.2", APPROVE.command)]  # doi recenzenți cu același nume: refuzat
    refused = personal_round.write([ok], date(2026, 12, 4), same_name, out)
    assert refused and out.read_text() == ""
    bad = personal_round.Outcome(Act("32026L0002", "directive", "Directiva 2026/2", "x"), SUMMARY,
                                 summarize.Result(ACT, src, text="Prea lung. " * 50, accepted=True))
    refused = personal_round.write([bad, ok], date(2026, 12, 4), [APPROVE, APPROVE2], out)  # una bună, una refuzată
    assert refused == ["32026L0002: forma textului"] and list(personal.load(out)) == ["32026L0001"]
    out.write_text("")
    assert personal_round.write([ok], date(2026, 12, 4), [APPROVE, APPROVE2], out) == []
    assert "32026L0001" in personal.load(out)


def test_prompts_ask_for_second_person_and_a_way_out():
    from pipeline.summarize import prompt
    writer = prompt("tine_scriitor.md")  # compus: partea proprie și partea comună (pipeline/prompts/comun/)
    assert '"nu_e_cazul": true' in writer and "persoana a doua" in writer and "Directiva cere statelor" in writer and "cere ca" not in writer
    reviewer = prompt("tine_recenzent.md")
    assert "persoana a doua" in reviewer and "data de aplicare" in reviewer and "abrogat" in reviewer


def test_main_end_to_end_with_fake_agents(tmp_path, monkeypatch):
    data = _data(tmp_path / "data")
    agents = tmp_path / "agenti.toml"
    q = lambda c: "[" + ", ".join(json.dumps(x) for x in c) + "]"  # noqa: E731
    agents.write_text(f'[writer]\nname = "Opus 5.5"\ncommand = {q(WRITES.command)}\n'
                      f'[[reviewers]]\nname = "Fable 5.2"\ncommand = {q(APPROVE.command)}\n'
                      f'[[reviewers]]\nname = "GPT-6.2 Astra"\ncommand = {q(APPROVE.command)}\n')
    out = tmp_path / "personal.yaml"
    out.write_text("")
    monkeypatch.setattr(personal, "FILE", out)
    monkeypatch.setattr(personal_round, "summaries", lambda: {"32026L0001": SUMMARY})
    write = personal_round.write
    monkeypatch.setattr(personal_round, "write", lambda done, today, reviewers: write(done, today, reviewers, out))
    monkeypatch.setattr(personal_round, "classify", lambda *_: None)  # filtrul are testele lui (tests/test_cetateni.py)
    report = tmp_path / "raport.md"
    assert personal_round.main(["--data", str(data), "--agents", str(agents), "--report", str(report), "--offline",
                                "--write", "32026L0001"]) == 0
    assert personal.load(out)["32026L0001"]["text"] == TEXT and "aprobat" in report.read_text()
    assert "## Consum" in report.read_text() and "| Fable 5.2 | 1 |" in report.read_text()

    def broken(*_):
        raise ValueError("fișier refuzat")
    monkeypatch.setattr(personal_round, "write", broken)
    with pytest.raises(ValueError, match="fișier refuzat"):
        personal_round.main(["--data", str(data), "--agents", str(agents), "--report", str(report), "--offline",
                             "--write", "32026L0001"])
    assert "## Consum" in report.read_text()  # consumul rămâne și când scrierea eșuează
    with pytest.raises(SystemExit):
        personal_round.main(["--data", str(data), "--agents", str(agents), "32026L0001", "--fresh-from", str(tmp_path)])


def test_an_empty_revision_ends_the_review(tmp_path):
    data = _data(tmp_path)
    src = personal_round.material(ACT, SUMMARY, data, None)
    gives_up = Agent("w", fake(f"text = '' if 'Obiecțiile recenzenților' in prompt else {TEXT!r}\n"
                               "print(json.dumps({'text': text, 'claims': []}))"))
    reject = Agent("r", fake("print(json.dumps({'claims': [{'text': 'x', 'verdict': 'nesustinuta'}], 'pass': False}))"))
    o = personal_round.run_one(ACT, SUMMARY, src, gives_up, [APPROVE, reject])
    assert not o.result.accepted and o.result.error and len(o.result.rounds) == 1
