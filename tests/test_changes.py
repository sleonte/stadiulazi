"""Raportul schimbărilor între rulări (pipeline/changes.py) și monitorizarea Cellar pe care o compară (cellar.py)."""

import copy
import json
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

from pipeline import cellar, changes, themis
from pipeline.models import DirectiveReport
from pipeline.run import make_directive
from pipeline.status import all_statuses

FIX = Path(__file__).parent / "fixtures"
DAY = date(2026, 10, 4)
ENTRY = next(e for e in yaml.safe_load((Path(__file__).parent.parent / "content" / "directives.yaml").read_text())
             if e["celex"] == "32023L2225")


def _sparql(rows):
    return {"results": {"bindings": [{k: {"value": v} for k, v in r.items()} for r in rows]}}


@pytest.fixture
def ccd2():
    """Raportul CCD2 pe răspunsurile arhivate la 2026-10-04, scris așa cum îl păstrează un fișier prelucrat."""
    raw = {p.stem: json.loads(p.read_text()) for p in FIX.glob("*.json")}
    d = make_directive(ENTRY, raw, DAY)
    statuses = all_statuses(d, cellar.parse_measures(raw["cellar_measures"]),
                            themis.parse_cases(raw["themis_ro"], raw["themis_en"]), DAY)
    return DirectiveReport(directive=d, retrieved=DAY, statuses=statuses).model_dump(mode="json")


def _snap(day, directives, links=None, proposals=None, state=None, titles=None):
    return changes.snapshot(day, directives, [], state, links, proposals, titles)


def _status(report, country):
    return next(s for s in report["statuses"] if s["country"] == country)


# --- Monitorizarea Cellar -------------------------------------------------------------------------

def test_parse_links_names_the_relation_and_keeps_the_earliest_date():
    raw = _sparql([
        {"celex": "32022L2464", "rel": "http://publications.europa.eu/ontology/cdm#resource_legal_amends_resource_legal",
         "act": "32025L0794", "date": "2025-04-16"},
        {"celex": "32022L2464", "rel": "http://publications.europa.eu/ontology/cdm#resource_legal_amends_resource_legal",
         "act": "32025L0794", "date": "2025-04-14"},
        {"celex": "32022L2464", "rel": "http://publications.europa.eu/ontology/cdm#resource_legal_corrects_resource_legal",
         "act": "32022L2464R(09)"},
    ])
    assert cellar.parse_links(raw) == [
        {"target": "32022L2464", "relation": "amends", "act": "32025L0794", "date": "2025-04-14"},
        {"target": "32022L2464", "relation": "corrects", "act": "32022L2464R(09)", "date": None},
    ]


def test_parse_links_fails_on_an_unknown_relation():
    raw = _sparql([{"celex": "32022L2464", "rel": "http://publications.europa.eu/ontology/cdm#resource_legal_completes_resource_legal",
                    "act": "32023R2772"}])
    with pytest.raises(ValueError, match="relație Cellar neașteptată"):
        cellar.parse_links(raw)


def test_parse_proposals_keeps_every_flag_and_every_target():
    raw = _sparql([
        {"celex": "32022L2464", "prop": "52025PC0081", "date": "2025-02-26", "ref": "2025/0045/COD",
         "pending": "0", "adopted": "1", "withdrawn": "0"},
        {"celex": "32024L1760", "prop": "52025PC0081", "date": "2025-02-26"},
        {"celex": "32019L0882", "prop": "52020PC0001", "pending": "1", "withdrawn": "1"},  # amândouă: arătate ca amândouă
        {"celex": "32019L0882", "prop": "51998PC0001"},  # niciun dosar: necunoscut
    ])
    p = cellar.parse_proposals(raw)
    assert p["52025PC0081"] == {"date": "2025-02-26", "procedures": {"2025/0045/COD": ["adopted"]},
                                "targets": ["32022L2464", "32024L1760"]}
    assert p["52020PC0001"]["procedures"] == {"": ["pending", "withdrawn"]}
    assert p["51998PC0001"]["procedures"] == {} and not cellar.is_pending(p["51998PC0001"])
    with pytest.raises(ValueError, match="valoare neașteptată a marcajului pending"):
        cellar.parse_proposals(_sparql([{"celex": "32019L0882", "prop": "52020PC0001", "pending": "yes"}]))


def test_a_proposal_in_two_procedures_keeps_each_status():
    # 52025PC0101 la 2026-11-21: 2018/0329/COD retrasă, 2025/0059/COD adoptată.
    raw = _sparql([
        {"celex": "32019L0882", "prop": "52025PC0101", "ref": "2018/0329/COD", "pending": "0", "adopted": "0", "withdrawn": "1"},
        {"celex": "32019L0882", "prop": "52025PC0101", "ref": "2025/0059/COD", "pending": "0", "adopted": "1", "withdrawn": "0"},
        {"celex": "32019L0882", "prop": "52025PC0101"},  # dosarul intproc: nicio referință, niciun marcaj
    ])
    p = cellar.parse_proposals(raw)["52025PC0101"]
    assert p["procedures"] == {"2018/0329/COD": ["withdrawn"], "2025/0059/COD": ["adopted"]}
    assert cellar.main_procedure(p) == "2025/0059/COD" and not cellar.is_pending(p)


def test_watch_queries_fit_the_endpoint_limit():
    acts = [f"3202{n % 10}L{n:04d}" for n in range(1200)]
    for q in (cellar.bulk_links_query, cellar.bulk_proposals_query):
        assert all(cellar.body_size(q(c)) <= cellar.MAX_BODY for c in cellar.chunks(q, acts))


def test_oeil_link_uses_the_parliament_reference():
    assert changes.oeil("2025/0045/COD") == \
        "https://oeil.europarl.europa.eu/oeil/en/procedure-file?reference=2025/0045(COD)"
    assert changes.oeil("2026/0001(COD)") is None and changes.oeil(None) is None  # altă formă: nicio legătură


# --- Diferențe ------------------------------------------------------------------------------------

def test_no_base_is_a_baseline(ccd2):
    assert changes.diff(None, _snap(DAY, [ccd2])) == []


def test_same_snapshot_has_no_changes(ccd2):
    assert changes.diff(_snap(DAY, [ccd2]), _snap(date(2026, 10, 5), [ccd2])) == []


def test_new_decision_and_stage_are_listed(ccd2):
    old = copy.deepcopy(ccd2)
    ro = _status(ccd2, "RO")
    assert ro["cases"], "CCD2 are o procedură împotriva României în datele de test"
    case = ro["cases"][-1]
    # La rularea anterioară, ultima decizie nu era încă acolo, iar stadiul era cel de dinaintea ei.
    old_ro = _status(old, "RO")
    old_ro["cases"][-1]["decisions"] = old_ro["cases"][-1]["decisions"][:-1] or []
    old_ro["stage"] = "due_no_action"
    found = changes.diff(_snap(DAY, [old]), _snap(date(2026, 10, 5), [ccd2]))
    kinds = {c["kind"] for c in found}
    assert "stage" in kinds and "decision" in kinds
    decision = next(c for c in found if c["kind"] == "decision")
    assert decision["case"] == case["number"] and decision["country"] == "RO"
    assert decision["url"] == themis.PUBLIC_CASE.format(number=case["number"])
    assert all(c["url"].startswith("https://") for c in found)
    assert any(line.endswith("<-- ROMÂNIA") for line in changes.report(found, _snap(DAY, [ccd2]), "x"))


def test_new_closed_and_gone_cases(ccd2):
    old = copy.deepcopy(ccd2)
    ro_old, ro_new = _status(old, "RO"), _status(ccd2, "RO")
    number = ro_new["cases"][-1]["number"]
    ro_old["cases"] = [c for c in ro_old["cases"] if c["number"] != number]  # absentă la rularea anterioară
    found = changes.diff(_snap(DAY, [old]), _snap(DAY, [ccd2]))
    assert [c["case"] for c in found if c["kind"] == "case_new"] == [number]
    assert not [c for c in found if c["kind"] == "decision"]  # deciziile unei proceduri noi nu se listează din nou

    closed = copy.deepcopy(ccd2)
    _status(closed, "RO")["cases"][-1]["active"] = False
    found = changes.diff(_snap(DAY, [ccd2]), _snap(DAY, [closed]))
    assert any(c["kind"] == "case_closed" and c["case"] == number for c in found)
    found = changes.diff(_snap(DAY, [closed]), _snap(DAY, [ccd2]))
    assert any(c["kind"] == "case_reopened" and c["case"] == number for c in found)

    found = changes.diff(_snap(DAY, [ccd2]), _snap(DAY, [old]))
    assert any(c["kind"] == "case_gone" and c["case"] == number for c in found)


def test_deadline_measures_and_tracking(ccd2):
    moved = copy.deepcopy(ccd2)
    moved["directive"]["main_deadline"] = "2026-11-20"
    _status(moved, "RO")["measures"].append({"celex": "72023L2225ROU_999", "country": "RO", "title": "x"})
    found = changes.diff(_snap(DAY, [ccd2]), _snap(DAY, [moved]))
    deadline = next(c for c in found if c["kind"] == "deadline")
    assert (deadline["before"], deadline["after"]) == ("2025-11-20", "2026-11-20")
    assert next(c for c in found if c["kind"] == "measures_added")["measures"] == ["72023L2225ROU_999"]

    other = copy.deepcopy(ccd2)
    other["directive"]["celex"] = "32099L0001"
    found = changes.diff(_snap(DAY, [ccd2]), _snap(DAY, [other]))
    assert {(c["kind"], c["act"]) for c in found if c["kind"].startswith("tracked")} == \
        {("tracked_added", "32099L0001"), ("tracked_removed", "32023L2225")}
    # Procedurile lui sunt aceleași, acum sub noul act: listate ca mutate, nu ca noi.
    assert not [c for c in found if c["kind"] == "case_new"]


def test_court_ruling_is_listed(ccd2):
    ruled = copy.deepcopy(ccd2)
    case = _status(ruled, "RO")["cases"][-1]
    case["decisions"][-1]["court_ruling"] = {"celex": "62026CJ0001"}
    found = changes.diff(_snap(DAY, [ccd2]), _snap(DAY, [ruled]))
    assert [c["ruling"] for c in found if c["kind"] == "court_ruling"] == ["62026CJ0001"]


def test_state_cases_only_where_no_page_shows_them(ccd2):
    shown = _status(ccd2, "RO")["cases"][-1]
    treaty = {**copy.deepcopy(shown), "number": "INFR(2026)9999"}
    state = {"country": "RO", "cases": [{"case": shown}]}
    found = changes.diff(_snap(DAY, [ccd2], state=state),
                         _snap(DAY, [ccd2], state={"country": "RO", "cases": [{"case": shown}, {"case": treaty}]}))
    assert [(c["kind"], c["case"], c.get("act")) for c in found] == [("case_new", "INFR(2026)9999", None)]


def test_links_new_and_gone_only_for_acts_tracked_last_run(ccd2):
    old_links = [{"target": "32023L2225", "relation": "corrects", "act": "32023L2225R(01)", "date": "2024-01-01"}]
    new_links = [{"target": "32023L2225", "relation": "amends", "act": "32026L0001", "date": "2026-10-04"},
                 {"target": "32099L0001", "relation": "amends", "act": "32026L0002", "date": "2026-10-04"}]
    other = copy.deepcopy(ccd2)
    other["directive"]["celex"] = "32099L0001"
    found = changes.diff(_snap(DAY, [ccd2], links=old_links, proposals={}),
                         _snap(DAY, [ccd2, other], links=new_links, proposals={}, titles={"32026L0001": "Directiva X"}))
    links = [c for c in found if c["kind"].startswith("link")]
    assert [(c["kind"], c["by"]) for c in links] == [("link_new", "32026L0001"), ("link_gone", "32023L2225R(01)")]
    assert links[0]["title"] == "Directiva X"
    assert changes.line(links[0]) == "32023L2225: modificat prin 32026L0001 (2026-10-04): Directiva X"
    # Fără monitorizare la rularea anterioară (o arhivă făcută înaintea ei): punct de plecare, nimic listat.
    assert not [c for c in changes.diff(_snap(DAY, [ccd2]), _snap(DAY, [ccd2], links=new_links, proposals={}))
                if c["kind"].startswith(("link", "proposal"))]


def test_proposals_new_status_targets_and_gone(ccd2):
    p = {"date": "2026-10-01", "procedures": {"2026/0001/COD": ["pending"]}, "targets": ["32023L2225"]}
    base = _snap(DAY, [ccd2], links=[], proposals={})
    found = changes.diff(base, _snap(DAY, [ccd2], links=[], proposals={"52026PC0001": p}))
    assert [(c["kind"], c["url"]) for c in found] == [
        ("proposal_new", "https://oeil.europarl.europa.eu/oeil/en/procedure-file?reference=2026/0001(COD)")]
    adopted = {**p, "procedures": {"2026/0001/COD": ["adopted"]}}
    found = changes.diff(_snap(DAY, [ccd2], links=[], proposals={"52026PC0001": p}),
                         _snap(DAY, [ccd2], links=[], proposals={"52026PC0001": adopted}))
    assert [(c["kind"], c["before"], c["after"]) for c in found] == [
        ("proposal_status", {"2026/0001/COD": ["pending"]}, {"2026/0001/COD": ["adopted"]})]
    assert changes.line(found[0]) == "propunerea 52026PC0001: 2026/0001/COD pending -> 2026/0001/COD adopted; acte vizate: 32023L2225"
    # O propunere care modifică numai acte neurmărite la rularea anterioară nu este o noutate aici.
    found = changes.diff(base, _snap(DAY, [ccd2], links=[], proposals={"52026PC0002": {**p, "targets": ["32099L0001"]}}))
    assert found == []
    # Una care dispare sau pierde un act-țintă încă urmărit.
    found = changes.diff(_snap(DAY, [ccd2], links=[], proposals={"52026PC0001": p}), base)
    assert [c["kind"] for c in found] == ["proposal_gone"]
    two = {**p, "targets": ["32023L2225", "32099L0001"]}
    other = copy.deepcopy(ccd2)
    other["directive"]["celex"] = "32099L0001"
    found = changes.diff(_snap(DAY, [ccd2, other], links=[], proposals={"52026PC0001": two}),
                         _snap(DAY, [ccd2, other], links=[], proposals={"52026PC0001": p}))
    assert [(c["kind"], c["targets"]) for c in found] == [("proposal_targets_gone", ["32099L0001"])]


def _props(procs):
    return {c: {"date": "2026-01-01", "procedures": p, "targets": ["32022L2464"]} for c, p in procs.items()}


def _run(ccd2, base_procs, *runs):
    """Rulările succesive (ca run.report_day_changes: remember_final cu instantaneul anterior), comparate fiecare cu
    `base` dacă run e (procs, "aceeași zi"), altfel cu rularea anterioară. Întoarce felurile cu alertă, pe rulări."""
    base = _snap(DAY, [ccd2], links=[], proposals=_props(base_procs))
    latest, out = base, []
    for procs, same_day in runs:
        new = _snap(DAY, [ccd2], links=[], proposals=_props(procs))
        changes.remember_final(base, latest, new)
        found = changes.diff(base, new)
        out.append([(c["kind"], changes.alerting(c)) for c in found])
        latest = new
        if not same_day:
            base = new
    return out


def test_a_cellar_gap_in_proposal_procedures_does_not_alert_and_an_adoption_does(ccd2):
    # 2026-12-04 (din instantaneele reale): referința pierdută, procedura pierdută, o procedură fără referință în
    # plus; numai 52026PC0515 a fost adoptată cu adevărat. A doua zi, Cellar le arată din nou ca înainte.
    before = {"52016PC0815": {"2016/0397/COD": ["adopted"]}, "52023PC0445": {"2023/0265/COD": ["pending"]},
              "52025PC0501": {"2025/0130/COD": ["pending"]}, "52026PC0515": {"2026/0292/CNS": ["pending"]}}
    gap = {"52016PC0815": {"": ["adopted"]}, "52023PC0445": {},
           "52025PC0501": {"": ["pending"], "2025/0130/COD": ["pending"]}, "52026PC0515": {"2026/0292/CNS": ["adopted"]}}
    after = {**before, "52026PC0515": {"2026/0292/CNS": ["adopted"]}}
    a = _snap(DAY, [ccd2], links=[], proposals=_props(before))
    b = _snap(DAY, [ccd2], links=[], proposals=_props(gap))
    changes.remember_final(a, a, b)
    found = changes.diff(a, b)
    assert [(c["proposal"], c["kind"], changes.alerting(c)) for c in found] == [
        ("52016PC0815", "proposal_reference", False), ("52023PC0445", "proposal_reference", False),
        ("52025PC0501", "proposal_reference", False), ("52026PC0515", "proposal_status", True)]
    assert changes.line(found[0]) == ("propunerea 52016PC0815: Cellar îi arată altfel procedura, fără o situație finală "
                                      "nouă: 2016/0397/COD adopted -> procedură fără referință adopted; acte vizate: 32022L2464")
    assert changes.line(found[3]) == "propunerea 52026PC0515: 2026/0292/CNS pending -> 2026/0292/CNS adopted; acte vizate: 32022L2464"
    c = _snap(DAY, [ccd2], links=[], proposals=_props(after))
    changes.remember_final(b, b, c)
    assert [changes.alerting(x) for x in changes.diff(b, c)] == [False, False, False]
    # Instantaneul de la 2026-12-04 a fost scris fără final_seen: se iau situațiile de pe procedurile lui.
    old = _snap(DAY, [ccd2], links=[], proposals=_props(gap))
    assert "final_seen" not in old and changes._history(old)["52016PC0815"] == {"adopted"}


def test_only_a_first_final_status_alerts_across_days_and_runs(ccd2):
    alert = [("proposal_status", True)]
    quiet = [("proposal_reference", False)]
    # În curs -> fără procedură -> adoptată (fără referință) -> adoptată cu referință: o singură alertă.
    assert _run(ccd2, {"P": {"A": ["pending"]}}, ({"P": {}}, False), ({"P": {"": ["adopted"]}}, False),
                ({"P": {"A": ["adopted"]}}, False)) == [quiet, alert, quiet]
    # Retrasă după ce fusese adoptată pe o altă procedură: o situație finală nouă.
    assert _run(ccd2, {"P": {"A": ["adopted"]}}, ({"P": {"A": ["adopted"], "B": ["withdrawn"]}}, False)) == [alert]
    # O procedură nouă în curs nu e o situație finală; adoptarea ei, după una adoptată deja, nu mai dă alertă
    # (limită cunoscută: la 2026-12-04, o singură propunere din 596 avea două proceduri cu referință).
    assert _run(ccd2, {"P": {"A": ["adopted"]}}, ({"P": {"A": ["adopted"], "B": ["pending"]}}, False),
                ({"P": {"A": ["adopted"], "B": ["adopted"]}}, False)) == [quiet, quiet]
    # Două rulări în aceeași zi: dimineața adoptată, seara Cellar n-o mai arată (sau o arată din nou în curs);
    # alerta rămâne în raportul zilei, iar a doua zi nu se repetă.
    for evening in ({"P": {}}, {"P": {"A": ["pending"]}}):
        assert _run(ccd2, {"P": {"A": ["pending"]}}, ({"P": {"A": ["adopted"]}}, True), (evening, False),
                    ({"P": {"A": ["adopted"]}}, False)) == [alert, alert, quiet]
    base = _snap(DAY, [ccd2], links=[], proposals=_props({"P": {"A": ["pending"]}}))
    morning = _snap(DAY, [ccd2], links=[], proposals=_props({"P": {"A": ["adopted"]}}))
    evening = _snap(DAY, [ccd2], links=[], proposals=_props({"P": {}}))
    changes.remember_final(base, base, morning)
    changes.remember_final(base, morning, evening)
    assert [changes.line(c) for c in changes.diff(base, evening)] == [
        "propunerea P: A pending -> fără procedură sau situație în Cellar (situație văzută azi la o rulare anterioară: "
        "adopted); acte vizate: 32022L2464"]


def test_the_final_statuses_outlive_a_proposal_that_disappears_for_a_while(ccd2):
    # Adoptată ieri; azi dimineață lipsește din Cellar, seara revine fără procedură (sau revine abia a doua zi);
    # apoi din nou adoptată: nicio alertă de situație, iar istoricul rămâne și cât timp lipsește.
    for gone_same_day in (True, False):
        runs = _run(ccd2, {"P": {"A": ["adopted"]}}, ({}, gone_same_day), ({"P": {}}, False), ({"P": {"A": ["adopted"]}}, False))
        assert all(kind != "proposal_status" for run in runs for kind, _ in run), runs
    base = _snap(DAY, [ccd2], links=[], proposals=_props({"P": {"A": ["adopted"]}}))
    empty = _snap(DAY, [ccd2], links=[], proposals={})
    changes.remember_final(base, base, empty)
    assert empty["final_seen"] == {"P": ["adopted"]}


def test_the_first_run_after_the_change_keeps_a_final_status_only_in_the_base(ccd2):
    # Ieri adoptată; azi dimineață versiunea veche a scris-o fără procedură și fără final_seen; seara rulează versiunea
    # nouă; mâine Cellar o arată din nou adoptată: nicio alertă falsă.
    base = _snap(DAY, [ccd2], links=[], proposals=_props({"P": {"A": ["adopted"]}}))
    morning = _snap(DAY, [ccd2], links=[], proposals=_props({"P": {}}))
    evening = _snap(DAY, [ccd2], links=[], proposals=_props({"P": {}}))
    changes.remember_final(base, morning, evening)
    assert evening["final_seen"] == {"P": ["adopted"]}
    tomorrow = _snap(DAY, [ccd2], links=[], proposals=_props({"P": {"A": ["adopted"]}}))
    changes.remember_final(evening, evening, tomorrow)
    assert [changes.alerting(c) for c in changes.diff(evening, tomorrow)] == [False]


def test_an_adoption_seen_in_the_morning_survives_an_evening_without_monitoring(ccd2):
    # Ieri în curs; dimineața adoptată (alertă); seara monitorizarea Cellar eșuează: carry_over păstrează propunerile
    # de dimineață, cu istoricul lor, iar alerta rămâne în raportul zilei.
    base = _snap(DAY, [ccd2], links=[], proposals=_props({"P": {"A": ["pending"]}}))
    morning = _snap(DAY, [ccd2], links=[], proposals=_props({"P": {"A": ["adopted"]}}))
    changes.remember_final(base, base, morning)
    evening = _snap(DAY, [ccd2], links=None, proposals=None)
    changes.carry_over(morning, evening)
    changes.remember_final(base, morning, evening)
    assert [(c["kind"], changes.alerting(c)) for c in changes.diff(base, evening)] == [("proposal_status", True)]
    assert evening["final_seen"] == {"P": ["adopted"]} and "watch" in evening["carried"]


def test_an_earlier_adoption_stays_in_the_evening_report_of_a_proposal_gone_or_new(ccd2):
    tracked = ["32023L2225"]  # urmărit de ccd2

    def snap(procs):
        return _snap(DAY, [ccd2], links=[], proposals={c: {"date": "2026-01-01", "procedures": p, "targets": tracked}
                                                        for c, p in procs.items()})
    # Ieri în curs, dimineața adoptată, seara lipsește: raportul de seară (care îl înlocuiește pe cel de dimineață)
    # păstrează adoptarea pe proposal_gone.
    base, morning, evening = snap({"P": {"A": ["pending"]}}), snap({"P": {"A": ["adopted"]}}), snap({})
    changes.remember_final(base, base, morning)
    changes.remember_final(base, morning, evening)
    [gone] = changes.diff(base, evening)
    assert (gone["kind"], gone["final"], changes.alerting(gone)) == ("proposal_gone", ["adopted"], True)
    assert changes.line(gone).endswith("(situație văzută azi la o rulare anterioară: adopted)")
    # Ieri absentă, dimineața adoptată, seara fără procedură: proposal_new spune și adoptarea.
    base, morning, evening = snap({}), snap({"P": {"A": ["adopted"]}}), snap({"P": {}})
    changes.remember_final(base, base, morning)
    changes.remember_final(base, morning, evening)
    [new] = changes.diff(base, evening)
    assert (new["kind"], new["final"]) == ("proposal_new", ["adopted"])
    assert "(fără procedură sau situație în Cellar (situație văzută azi la o rulare anterioară: adopted))" in changes.line(new)
    # Fără o rulare anterioară cu o situație ascunsă acum: liniile rămân ca înainte.
    [new] = changes.diff(base, morning)
    assert "situație văzută" not in changes.line(new)
    # Ieri absentă, dimineața adoptată, seara iar absentă (iar Q e retrasă seara): raportul de seară le are pe amândouă,
    # și la o a treia rulare din zi.
    base = snap({"Q": {"B": ["pending"]}})
    morning = snap({"P": {"A": ["adopted"]}, "Q": {"B": ["pending"]}})
    evening = snap({"Q": {"B": ["withdrawn"]}})
    changes.remember_final(base, base, morning)
    changes.remember_final(base, morning, evening)
    found = changes.diff(base, evening)
    assert [(c["kind"], c["proposal"], changes.alerting(c)) for c in found] == [
        ("proposal_status", "Q", True), ("proposal_seen_earlier", "P", True)]
    assert changes.line(found[1]) == ("propunerea P: adopted, situație văzută azi la o rulare anterioară; acte "
                                      "urmărite pe care le viza azi: 32023L2225")
    third = snap({"Q": {"B": ["withdrawn"]}})
    changes.remember_final(base, evening, third)
    assert [c["kind"] for c in changes.diff(base, third)] == ["proposal_status", "proposal_seen_earlier"]
    # A doua zi (baza = seara): nimic de spus despre P, iar dacă revine adoptată, numai proposal_new, fără alertă de situație nouă.
    tomorrow = snap({"Q": {"B": ["withdrawn"]}})
    changes.remember_final(third, third, tomorrow)
    assert changes.diff(third, tomorrow) == [] and tomorrow["final_earlier"] == {}
    back = snap({"P": {"A": ["adopted"]}, "Q": {"B": ["withdrawn"]}})
    changes.remember_final(third, third, back)
    [new] = changes.diff(third, back)
    assert new["kind"] == "proposal_new" and "final" not in new



def test_an_earlier_adoption_stays_when_the_proposal_no_longer_targets_an_act_watched_yesterday(ccd2):
    # A urmărit ieri și azi; B intră azi în monitorizare. Ieri P lipsea; dimineața e adoptată și vizează A și B
    # (alertă pentru A); seara Cellar o mai leagă numai de B, iar la a treia rulare nu mai apare deloc. Raportul zilei
    # păstrează adoptarea pentru A la fiecare rulare.
    a, b = "32023L2225", "32099L0001"

    def snap(procs, targets, watch):
        s = _snap(DAY, [ccd2], links=[], proposals={c: {"date": "2026-01-01", "procedures": p, "targets": targets}
                                                    for c, p in procs.items()})
        s["watch_acts"] = watch
        return s
    base = snap({}, [], [a])
    morning = snap({"P": {"X": ["adopted"]}}, [a, b], [a, b])
    evening = snap({"P": {"X": ["adopted"]}}, [b], [a, b])
    third = snap({}, [], [a, b])
    latest = base
    for run in (morning, evening, third):
        changes.remember_final(base, latest, run)
        body = changes.alert(changes.diff(base, run), "baza", "2026-12-04")
        assert body and "P" in body and a in body, body
        latest = run
    [kept] = [c for c in changes.diff(base, evening) if c["proposal"] == "P"]
    assert changes.line(kept) == ("propunerea P: adopted, situație văzută azi la o rulare anterioară; acte "
                                  "urmărite pe care le viza azi: 32023L2225")
    assert third["final_earlier"] == {"P": {"adopted": [a]}}


def test_the_earlier_runs_count_only_on_the_same_day_and_with_a_status_hidden_at_noon(ccd2):
    a, b = "32023L2225", "32099L0001"
    yesterday, today = date(2026, 12, 3), date(2026, 12, 4)

    def snap(day, procs, targets, watch):
        s = _snap(day, [ccd2], links=[], proposals={c: {"date": "2026-01-01", "procedures": p, "targets": targets}
                                                    for c, p in procs.items()})
        s["watch_acts"] = watch
        return s
    # Ieri: P adoptată pentru A, văzută dimineața și lipsă seara (final_earlier al serii o ține). Azi, la prima rulare,
    # Cellar o arată retrasă numai pentru B, intrat azi în monitorizare: nicio linie despre A, nicio alertă.
    before = snap(date(2026, 12, 2), {}, [], [a])
    morning = snap(yesterday, {"P": {"X": ["adopted"]}}, [a], [a])
    evening = snap(yesterday, {}, [], [a])
    changes.remember_final(before, before, morning)
    changes.remember_final(before, morning, evening)
    assert evening["final_earlier"] == {"P": {"adopted": [a]}}
    first = snap(today, {"P": {"X": ["withdrawn"]}}, [b], [a, b])
    changes.remember_final(evening, evening, first)
    assert first["final_earlier"] == {}
    assert all(c.get("proposal") != "P" for c in changes.diff(evening, first))
    # Dimineața P (absentă ieri) e adoptată numai pentru B (neurmărit ieri): nicio linie. La prânz Cellar n-o mai arată
    # adoptată, dar o leagă de A: proposal_new păstrează adoptarea (din final_seen). Seara P lipsește: issue-ul de seară
    # păstrează adoptarea pentru A.
    base = snap(yesterday, {}, [], [a])
    morning = snap(today, {"P": {"X": ["adopted"]}}, [b], [a, b])
    noon = snap(today, {"P": {}}, [a], [a, b])
    night = snap(today, {}, [], [a, b])
    latest = base
    bodies = []
    for run in (morning, noon, night):
        changes.remember_final(base, latest, run)
        bodies.append(changes.alert(changes.diff(base, run), "baza", "2026-12-04") or "")
        latest = run
    assert "P" not in bodies[0] and all("adopted" in x and a in x for x in bodies[1:]), bodies
    # Fiecare situație rămâne legată de actele ei: dimineața adoptată pentru A, seara retrasă numai pentru B
    # (neurmărit ieri): seara se păstrează adoptarea pentru A, fără retragerea.
    morning = snap(today, {"P": {"X": ["adopted"]}}, [a], [a, b])
    evening = snap(today, {"P": {"X": ["adopted"], "Y": ["withdrawn"]}}, [b], [a, b])
    changes.remember_final(base, base, morning)
    changes.remember_final(base, morning, evening)
    [kept] = [c for c in changes.diff(base, evening) if c.get("proposal") == "P"]
    assert (kept["kind"], kept["final"], kept["targets"]) == ("proposal_seen_earlier", ["adopted"], [a])
    # Ieri P în curs pentru A; azi e urmărit numai B. Dimineața P e adoptată pentru B (proposal_status), seara lipsește:
    # raportul de seară păstrează exact o linie cu adoptarea pentru B.
    base = snap(yesterday, {"P": {"X": ["pending"]}}, [a], [a])
    morning = snap(today, {"P": {"X": ["adopted"]}}, [b], [b])
    evening = snap(today, {}, [], [b])
    latest = base
    for run in (morning, evening):
        changes.remember_final(base, latest, run)
        lines = [c for c in changes.diff(base, run) if c.get("proposal") == "P" and changes.alerting(c)]
        assert len(lines) == 1 and lines[0]["final"] == ["adopted"] and b in lines[0]["targets"], lines
        latest = run

# --- Baza comparației și salvarea -----------------------------------------------------------------

def test_second_run_on_a_day_compares_with_the_day_before(ccd2, tmp_path):
    folder, processed = tmp_path / "changes", tmp_path / "processed"
    first = _snap(date(2026, 10, 4), [ccd2])
    changes.save(folder, None, first, [], "x")
    base, since, _ = changes.load_base(folder, processed, date(2026, 10, 5))
    assert base["day"] == "2026-10-04" and since == "instantaneul din 2026-10-04"
    second = _snap(date(2026, 10, 5), [ccd2])
    changes.save(folder, base, second, [], since)
    again, since, latest = changes.load_base(folder, processed, date(2026, 10, 5))  # o reconstruire în aceeași zi
    assert again["day"] == "2026-10-04" and "a doua rulare" in since
    assert latest["day"] == "2026-10-05"  # ce se păstrează vine din instantaneul zilei înseși
    assert json.loads((folder / "2026-10-05.json").read_text())["since"] == "2026-10-04"


def test_an_older_archive_writes_nothing(ccd2, tmp_path):
    folder = tmp_path / "changes"
    changes.save(folder, None, _snap(date(2026, 10, 5), [ccd2]), [], "x")
    base, since, _ = changes.load_base(folder, tmp_path / "processed", date(2026, 10, 4))
    assert base is None and "mai nou" in since
    assert changes.save(folder, None, _snap(date(2026, 10, 4), [ccd2]), [], since) is None
    assert json.loads((folder / changes.SNAPSHOT).read_text())["day"] == "2026-10-05"


def test_first_run_starts_from_the_processed_files(ccd2, tmp_path):
    processed = tmp_path / "processed"
    processed.mkdir()
    (processed / "32023L2225.json").write_text(json.dumps(ccd2))
    base, since, _ = changes.load_base(tmp_path / "changes", processed, date(2026, 10, 5))
    assert base["day"] == "2026-10-04" and base["links"] is None and "32023L2225" in base["acts"]
    base, since, _ = changes.load_base(tmp_path / "changes", processed, date(2026, 10, 4))
    assert base is None


def test_step_summary_links_every_change(ccd2, tmp_path):
    found = [{"kind": "link_new", "act": "32022L2464", "relation": "corrects", "by": "32022L2464R(09)",
              "date": "2026-07-01", "url": changes.eurlex("32022L2464R(09)")}]
    out = tmp_path / "summary.md"
    changes.step_summary(found, "instantaneul din 2026-11-20", str(out))
    text = out.read_text()
    assert "[32022L2464: rectificat prin 32022L2464R\\(09\\)" not in text  # parantezele din text sunt în regulă
    assert "[32022L2464: rectificat prin 32022L2464R(09)" in text
    assert "(https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32022L2464R%2809%29)" in text


# --- Constatările recenziei din 2026-11-21 --------------------------------------------------------

def test_a_case_on_an_act_joining_the_list_is_listed(ccd2):
    """Verificarea săptămânală adaugă o directivă din cauza unei proceduri deschise noi: procedura României
    este listată prin lista statului, iar actul care intră în listă își numește procedurile deschise."""
    ro_case = _status(ccd2, "RO")["cases"][-1]
    state_new = {"country": "RO", "cases": [{"case": ro_case}]}
    found = changes.diff(_snap(DAY, [], state={"country": "RO", "cases": []}), _snap(DAY, [ccd2], state=state_new))
    added = next(c for c in found if c["kind"] == "tracked_added")
    assert any(x.startswith(f"RO {ro_case['number']}") for x in added["open_cases"]) == ro_case["active"]
    assert [c["case"] for c in found if c["kind"] == "case_new"] == [ro_case["number"]]
    # O procedură cunoscută care se închide în ziua în care actul ei intră în listă este o închidere,
    # nu o procedură pierdută.
    old_case = {**ro_case, "active": True}
    closed = {**ro_case, "active": False}
    found = changes.diff(_snap(DAY, [], state={"country": "RO", "cases": [{"case": old_case}]}),
                         _snap(DAY, [ccd2], state={"country": "RO", "cases": [{"case": closed}]}))
    assert any(c["kind"] == "case_closed" and c["case"] == ro_case["number"] for c in found)


def test_a_romanian_case_gone_from_the_state_list(ccd2):
    case = _status(ccd2, "RO")["cases"][-1]
    other = {**copy.deepcopy(case), "number": "INFR(2026)9999"}
    found = changes.diff(_snap(DAY, [ccd2], state={"country": "RO", "cases": [{"case": other}]}),
                         _snap(DAY, [ccd2], state={"country": "RO", "cases": []}))
    assert [(c["kind"], c["case"]) for c in found] == [("case_gone", "INFR(2026)9999")]


def test_corrections_to_a_case_are_listed(ccd2):
    old = copy.deepcopy(ccd2)
    case = _status(ccd2, "RO")["cases"][-1]
    o = _status(old, "RO")["cases"][-1]
    o["kind"] = "non_conformity" if case["kind"] != "non_conformity" else "non_communication"
    o["decisions"].append({**o["decisions"][-1], "date": "2001-01-01", "label_ro": "x"})  # dispărută de atunci
    case["decisions"][0]["court_case"] = "C-1/26"  # numărul de la Curte al unei sesizări, sosit mai târziu
    found = changes.diff(_snap(DAY, [old]), _snap(DAY, [ccd2]))
    kinds = [c["kind"] for c in found if c.get("case") == case["number"]]
    assert {"case_kind", "decision_gone", "court_case"} <= set(kinds)
    assert "decision" not in kinds  # o decizie neschimbată, cu un număr nou de la Curte, nu este nouă


def test_a_delegated_act_getting_its_own_page_is_not_27_stage_changes(ccd2):
    deleg = copy.deepcopy(ccd2)
    deleg["delegated"] = [{"celex": "32021R1423", "title_ro": "Regulamentul delegat", "cases": []}]
    reg = {"regulation": {"celex": "32021R1423", "number": "2021/1423", "short_name_ro": "x", "tracked": ["measures"],
                          "deadlines": []},
           "statuses": [{"country": s["country"], "stage": "due_no_action", "cases": [], "measures": []}
                        for s in ccd2["statuses"]]}
    found = changes.diff(changes.snapshot(DAY, [deleg], [], None, None, None),
                         changes.snapshot(DAY, [deleg], [reg], None, None, None))
    assert [(c["kind"], c.get("act")) for c in found] == [("act_kind", "32021R1423")]
    # Iar un act delegat fără procedură, care intră în listă odată cu directiva lui, nu este listat.
    found = changes.diff(changes.snapshot(DAY, [ccd2], [], None, None, None), changes.snapshot(DAY, [deleg], [], None, None, None))
    assert found == []


def test_regulation_deadlines_and_reasons_are_compared(ccd2):
    def reg(dates, tracked):
        return {"regulation": {"celex": "32023R1804", "number": "2023/1804", "short_name_ro": "AFIR", "tracked": tracked,
                               "deadlines": [{"date": d} for d in dates]},
                "statuses": [{"country": s["country"], "stage": "due_no_action", "cases": [], "measures": []}
                             for s in ccd2["statuses"]]}
    found = changes.diff(changes.snapshot(DAY, [], [reg(["2026-04-13"], ["deadline"])], None, None, None),
                         changes.snapshot(DAY, [], [reg(["2027-04-13"], ["deadline", "open_case"])], None, None, None))
    assert {c["kind"] for c in found} == {"deadlines", "tracked_reason"}
    assert changes.line(next(c for c in found if c["kind"] == "deadlines")) == \
        "32023R1804: termene din Cellar ['2026-04-13'] -> ['2027-04-13']"


def test_a_part_not_fetched_is_carried_over(ccd2):
    links = [{"target": "32023L2225", "relation": "amends", "act": "32026L0001", "date": None}]
    base = _snap(DAY, [ccd2], links=links, proposals={})
    new = changes.carry_over(base, _snap(DAY, [ccd2]))
    assert new["links"] == links and new["proposals"] == {} and new["carried"] == ["watch"]
    assert new["watch_acts"] == ["32023L2225"]
    assert changes.line({"kind": "link_new", "act": "32023L2225", "relation": "amends", "by": "32026L0001",
                         "url": "x"}) == "32023L2225: modificat prin 32026L0001"


def test_summary_caps_each_group_and_puts_the_watch_first(tmp_path):
    many = [{"kind": "stage", "act": "32023L2225", "country": f"C{n}", "before": "a", "after": "b", "url": "https://x"}
            for n in range(changes.SUMMARY_LINES + 5)]
    link = {"kind": "link_new", "act": "32022L2464", "relation": "amends", "by": "32025L0794", "url": "https://y"}
    out = tmp_path / "s.md"
    changes.step_summary([*many, link], "test", str(out))
    text = out.read_text()
    assert text.index("Acte ulterioare în Cellar") < text.index("Comisia și Curtea")
    assert "32025L0794" in text and "fișierul schimbărilor zilei (data/processed/changes/): 5." in text


# --- Constatările celei de-a doua runde de recenzie -----------------------------------------------

def test_an_unreadable_snapshot_is_a_baseline(tmp_path):
    folder = tmp_path / "changes"
    folder.mkdir()
    (folder / changes.SNAPSHOT).write_text('{"version": 2, "day": "2026-10')  # o rulare oprită în mijlocul scrierii
    base, since, latest = changes.load_base(folder, tmp_path / "processed", date(2026, 10, 5))
    assert base is None and latest is None and "nu poate fi citit" in since


def test_a_format_1_snapshot_of_today_falls_back_to_processed(ccd2, tmp_path):
    folder, processed = tmp_path / "changes", tmp_path / "processed"
    folder.mkdir()
    processed.mkdir()
    (folder / changes.SNAPSHOT).write_text(json.dumps({"version": 1, "day": "2026-10-05"}))
    (processed / "32023L2225.json").write_text(json.dumps(ccd2))  # datat 2026-10-04
    base, since, _ = changes.load_base(folder, processed, date(2026, 10, 5))
    assert base["day"] == "2026-10-04" and "fișierele prelucrate" in since


def test_a_case_moving_between_acts_is_listed_and_its_closure_kept(ccd2):
    case = _status(ccd2, "RO")["cases"][-1]
    other = copy.deepcopy(ccd2)
    other["directive"]["celex"] = "32099L0001"
    _status(other, "RO")["cases"] = []
    moved_from, moved_to = copy.deepcopy(ccd2), copy.deepcopy(other)
    _status(moved_from, "RO")["cases"] = []
    _status(moved_to, "RO")["cases"] = [{**case, "active": False}]
    old_state = {"country": "RO", "cases": [{"case": {**case, "active": True}}]}
    new_state = {"country": "RO", "cases": [{"case": {**case, "active": False}}]}
    found = changes.diff(_snap(DAY, [ccd2, other], state=old_state), _snap(DAY, [moved_from, moved_to], state=new_state))
    kinds = {(c["kind"], c.get("act")) for c in found if c.get("case") == case["number"]}
    assert ("case_unlisted", "32023L2225") in kinds and ("case_listed", "32099L0001") in kinds
    assert ("case_closed", "32099L0001") in kinds  # închiderea, comparată cu înregistrarea ei sub vechiul act
    assert len([c for c in found if c["kind"] == "case_closed"]) == 1  # nu încă o dată din lista României
    assert not [c for c in found if c["kind"] in ("case_gone", "case_new")]


def test_no_measure_lines_when_a_delegated_act_gets_its_page(ccd2):
    deleg = copy.deepcopy(ccd2)
    deleg["delegated"] = [{"celex": "32021R1423", "title_ro": "x", "cases": []}]
    reg = {"regulation": {"celex": "32021R1423", "number": "2021/1423", "short_name_ro": "x", "tracked": ["measures"],
                          "deadlines": []},
           "statuses": [{"country": s["country"], "stage": "due_no_action", "cases": [],
                         "measures": [{"celex": f"72021R1423{s['country']}_1"}]} for s in ccd2["statuses"]]}
    found = changes.diff(changes.snapshot(DAY, [deleg], [], None, None, None),
                         changes.snapshot(DAY, [deleg], [reg], None, None, None))
    assert [c["kind"] for c in found] == ["act_kind"]


def test_carried_watch_and_new_relation_bring_no_history(ccd2):
    other = copy.deepcopy(ccd2)
    other["directive"]["celex"] = "32099L0001"
    old_link = {"target": "32023L2225", "relation": "amends", "act": "32020L0001", "date": None}
    watched = _snap(DAY, [ccd2], links=[old_link], proposals={})
    # Ziua D: monitorizarea eșuează și 32099L0001 intră în listă; monitorizarea se păstrează cu actele
    # despre care a întrebat.
    day_d = changes.carry_over(watched, _snap(DAY, [ccd2, other]))
    assert day_d["watch_acts"] == ["32023L2225"]
    # Ziua D+1: monitorizarea funcționează din nou; istoricul lui 32099L0001 nu este o noutate, nici o
    # relație despre care nu s-a întrebat înainte.
    history = {"target": "32099L0001", "relation": "amends", "act": "32010L0001", "date": None}
    relation = {"target": "32023L2225", "relation": "x_new", "act": "32021L0001", "date": None}
    found = changes.diff(day_d, _snap(DAY, [ccd2, other], links=[old_link, history, relation], proposals={}))
    assert not [c for c in found if c["kind"] == "link_new"]


def test_watch_reads_the_relations_the_archive_asked_about():
    from pipeline import run
    rows = _sparql([{"celex": "32022L2464", "rel": "http://publications.europa.eu/ontology/cdm#resource_legal_amends_resource_legal",
                     "act": "32025L0794", "date": "2025-04-14"}])
    bulk = {"cellar_links": rows, "cellar_proposals": _sparql([])}
    assert run.watch(bulk)[3] == ["amends"]  # o arhivă care nu le-a înregistrat: relațiile care apar în cellar_links
    bulk["cellar_watch_relations"] = {"relations": ["amends", "corrects"]}
    assert run.watch(bulk)[3] == ["amends", "corrects"]
    assert run.watch({})[0] is None


# --- Constatările celei de-a treia runde de recenzie ----------------------------------------------

def test_a_corrupt_snapshot_is_replaced(ccd2, tmp_path):
    folder = tmp_path / "changes"
    folder.mkdir()
    (folder / changes.SNAPSHOT).write_text("{")
    assert changes.save(folder, None, _snap(DAY, [ccd2]), [], "x") is not None
    assert json.loads((folder / changes.SNAPSHOT).read_text())["day"] == DAY.isoformat()


def test_watch_acts_leave_out_delegated_regulations(ccd2):
    deleg = copy.deepcopy(ccd2)
    deleg["delegated"] = [{"celex": "32021R1423", "title_ro": "x", "cases": []}]
    assert _snap(DAY, [deleg], links=[], proposals={})["watch_acts"] == ["32023L2225"]


def test_a_moved_case_of_another_state_keeps_its_changes(ccd2):
    fr = {"number": "INFR(2026)1234", "country": "FR", "active": True, "kind": "non_conformity",
          "decisions": [{"date": "2026-01-01", "stage": "formal_notice", "label_ro": "Punere în întârziere"}]}
    a, b = copy.deepcopy(ccd2), copy.deepcopy(ccd2)
    b["directive"]["celex"] = "32099L0001"
    _status(a, "FR")["cases"] = [fr]
    _status(b, "FR")["cases"] = []
    a2, b2 = copy.deepcopy(a), copy.deepcopy(b)
    _status(a2, "FR")["cases"] = []
    _status(b2, "FR")["cases"] = [{**fr, "active": False}]
    found = changes.diff(_snap(DAY, [a, b]), _snap(DAY, [a2, b2]))
    assert ("case_closed", "32099L0001", "INFR(2026)1234") in {(c["kind"], c.get("act"), c.get("case")) for c in found}


def test_a_new_romanian_case_is_listed_once(ccd2):
    case = _status(ccd2, "RO")["cases"][-1]
    old = copy.deepcopy(ccd2)
    _status(old, "RO")["cases"] = [c for c in _status(old, "RO")["cases"] if c["number"] != case["number"]]
    found = changes.diff(_snap(DAY, [old], state={"country": "RO", "cases": []}),
                         _snap(DAY, [ccd2], state={"country": "RO", "cases": [{"case": case}]}))
    assert len([c for c in found if c["kind"] == "case_new" and c["case"] == case["number"]]) == 1
    # Iar una dispărută de peste tot este listată o singură dată.
    found = changes.diff(_snap(DAY, [ccd2], state={"country": "RO", "cases": [{"case": case}]}),
                         _snap(DAY, [old], state={"country": "RO", "cases": []}))
    assert len([c for c in found if c["kind"] == "case_gone" and c["case"] == case["number"]]) == 1


def test_an_empty_relation_list_is_not_all_relations(ccd2):
    base = changes.snapshot(DAY, [ccd2], [], None, [], {}, relations=[])
    assert base["relations"] == []
    new = _snap(DAY, [ccd2], links=[{"target": "32023L2225", "relation": "amends", "act": "32026L0001", "date": None}],
                proposals={})
    assert not [c for c in changes.diff(base, new) if c["kind"] == "link_new"]


def test_link_gone_only_for_relations_asked_now(ccd2):
    link = {"target": "32023L2225", "relation": "derogates", "act": "32026R0001", "date": None}
    base = _snap(DAY, [ccd2], links=[link], proposals={})
    new = changes.snapshot(DAY, [ccd2], [], None, [], {}, relations=["amends"])
    assert not [c for c in changes.diff(base, new) if c["kind"] == "link_gone"]


def test_a_bad_snapshot_before_keeps_the_day_snapshot(ccd2, tmp_path):
    folder = tmp_path / "changes"
    changes.save(folder, None, _snap(date(2026, 10, 5), [ccd2], links=[], proposals={}), [], "x")
    (folder / changes.BEFORE).write_text("{")
    (folder / "snapshot.json.tmp").write_text("half")
    base, since, latest = changes.load_base(folder, tmp_path / "processed", date(2026, 10, 5))
    assert base is None and latest["day"] == "2026-10-05"
    changes.save(folder, None, _snap(date(2026, 10, 5), [ccd2]), [], since)
    assert not list(folder.glob("*.tmp"))


# --- Constatările celei de-a patra runde de recenzie ----------------------------------------------

def test_a_case_moving_to_a_joining_act_keeps_its_changes(ccd2):
    fr = {"number": "INFR(2026)1234", "country": "FR", "active": True, "kind": "non_conformity",
          "decisions": [{"date": "2026-01-01", "stage": "formal_notice", "label_ro": "Punere în întârziere"}]}
    a = copy.deepcopy(ccd2)
    _status(a, "FR")["cases"] = [fr]
    a2, b2 = copy.deepcopy(ccd2), copy.deepcopy(ccd2)
    b2["directive"]["celex"] = "32099L0001"
    _status(a2, "FR")["cases"] = []
    _status(b2, "FR")["cases"] = [{**fr, "active": False}]
    found = changes.diff(_snap(DAY, [a]), _snap(DAY, [a2, b2]))
    assert ("case_closed", "32099L0001") in {(c["kind"], c.get("act")) for c in found}


def test_gone_only_where_the_watch_asked_this_run(ccd2):
    link = {"target": "32023L2225", "relation": "amends", "act": "32026L0001", "date": None}
    p = {"date": None, "procedures": {}, "targets": ["32023L2225"]}
    base = _snap(DAY, [ccd2], links=[link], proposals={"52026PC0001": p})
    new = _snap(DAY, [ccd2], links=[], proposals={})
    new["watch_acts"] = []  # actul este încă pe listă, dar monitorizarea nu a întrebat despre el
    assert not [c for c in changes.diff(base, new) if c["kind"] in ("link_gone", "proposal_gone")]


def test_a_baseline_removes_an_old_snapshot_before(ccd2, tmp_path):
    folder = tmp_path / "changes"
    changes.save(folder, _snap(date(2026, 10, 3), [ccd2]), _snap(date(2026, 10, 4), [ccd2]), [], "x")
    assert (folder / changes.BEFORE).exists()
    (folder / changes.SNAPSHOT).write_text("{")
    base, since, _ = changes.load_base(folder, tmp_path / "processed", date(2026, 10, 5))
    changes.save(folder, base, _snap(date(2026, 10, 5), [ccd2]), [], since)
    assert not (folder / changes.BEFORE).exists()
    base, since, _ = changes.load_base(folder, tmp_path / "processed", date(2026, 10, 5))
    assert base is None


def test_a_case_moving_from_the_romania_list_gets_no_false_ruling(ccd2):
    case = copy.deepcopy(_status(ccd2, "RO")["cases"][-1])
    case["decisions"][-1]["court_ruling"] = {"celex": "62018CJ0549"}
    old, new = copy.deepcopy(ccd2), copy.deepcopy(ccd2)
    _status(old, "RO")["cases"] = []
    _status(new, "RO")["cases"] = [case]
    listed = {**case, "decisions": [{k: v for k, v in d.items() if k != "court_ruling"} for d in case["decisions"]]}
    state = {"country": "RO", "cases": [{"case": listed}]}
    found = changes.diff(_snap(DAY, [old], state=state), _snap(DAY, [new], state=state))
    assert [c["kind"] for c in found] == ["case_listed"]


def test_a_romanian_case_moving_to_a_joining_act_keeps_its_new_ruling(ccd2):
    case = copy.deepcopy(_status(ccd2, "RO")["cases"][-1])
    a, a2, b2 = copy.deepcopy(ccd2), copy.deepcopy(ccd2), copy.deepcopy(ccd2)
    b2["directive"]["celex"] = "32099L0001"
    _status(a, "RO")["cases"] = [case]
    _status(a2, "RO")["cases"] = []
    ruled = copy.deepcopy(case)
    ruled["decisions"][-1]["court_ruling"] = {"celex": "62026CJ0002"}
    _status(b2, "RO")["cases"] = [ruled]
    state = {"country": "RO", "cases": [{"case": case}]}
    found = changes.diff(_snap(DAY, [a], state=state), _snap(DAY, [a2, b2], state=state))
    assert [(c["kind"], c.get("act")) for c in found if c["kind"].startswith("court")] == [("court_ruling", "32099L0001")]


# --- Alertă ---------------------------------------------------------------------------------------

def _c(kind, **f):
    return {"kind": kind, "url": "https://example.eu/x", **f}


def test_alert_filter():
    yes = [
        _c("measures_added", act="32023L2225", country="RO", count=1, measures=["x"]),  # orice despre România
        _c("stage", act="32023L2225", country="FR", before="a", after="b"),
        _c("case_new", act="32023L2225", country="DE", case="INFR(2026)0001"),
        _c("court_ruling", act="32023L2225", country="IT", case="INFR(2020)0001", ruling="62026CJ0001"),
        _c("link_new", act="32022L2464", relation="amends", by="32025L0794"),
        _c("proposal_new", proposal="52026PC0001", procedures={}, targets=["32022L2464"]),
        _c("proposal_status", proposal="52026PC0001", before={}, after={}, targets=["32022L2464"]),
        _c("deadline", act="32023L2225", before="a", after="b"),
        _c("deadlines", act="32023L2225", act_kind="directive", before=[], after=[]),
        _c("tracked_added", act="32011L0007", act_kind="directive", open_cases=["FR INFR(2026)0002 formal_notice"]),
    ]
    no = [
        _c("measures_added", act="32023L2225", country="FR", count=1, measures=["x"]),
        _c("link_new", act="32023R1230", relation="corrects", by="32023R1230R(06)"),
        _c("link_new", act="32024R0573", relation="derogates", by="32026R2520"),
        _c("link_new", act="32023L1791", relation="interpretes_authoritatively", by="32026H0001"),
        _c("deadlines", act="32023R1804", act_kind="regulation", before=[], after=[]),
        _c("decision", act="32023L2225", country="FR", case="INFR(2026)0001", date="2026-01-01", label="x"),
    ]
    assert all(map(changes.alerting, yes)) and not any(map(changes.alerting, no))
    assert changes.alert(no, "instantaneul din 2026-11-20", "2026-11-21") is None


def test_alert_body_is_inert_and_romania_first():
    found = [
        _c("link_new", act="32022L2464", relation="amends", by="32025L0794", title="@someone see #12 [x](https://evil) <b>"),
        _c("stage", act="32023L2225", country="FR", before="a", after="b"),
        _c("stage", act="32023L2225", country="RO", before="a", after="b", url="https://eur-lex.europa.eu/x?uri=CELEX:32022L2464R(09)"),
    ]
    body = changes.alert(found, "instantaneul din 2026-11-20", "2026-11-21")
    assert "@​someone" in body and "\\#\u200b12" in body and "\\[x\\]" in body and "\\<b\\>" in body
    assert "https://evil" not in body
    assert body.index("32023L2225 RO") < body.index("32023L2225 FR")
    assert "R%2809%29)" in body
    assert body.index("Acte ulterioare în Cellar") < body.index("Comisia și Curtea")


def test_alert_is_cut_to_the_issue_limit():
    found = [_c("stage", act="32023L2225", country="RO", before="a" * 200, after="b") for _ in range(400)]
    assert len(changes.alert(found, "x", "2026-11-21")) <= changes.ALERT_MAX + 100


def test_alert_text_stays_on_one_line_and_links_only_known_pages():
    from pipeline import changes
    assert "\n" not in changes._safe("a\n\nwww.example.com\n\n- b")
    assert "www.example" not in changes._safe("www.example.com")
    assert changes._alert_url("https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:32022L2464R(09)")
    assert changes._alert_url("https://eur-lex.europa.eu/x?uri=CELEX:3\n\n@someone") is None
    assert changes._alert_url("https://evil.example/") is None
    assert changes._alert_url(None) is None


def test_alert_text_breaks_references_and_entities():
    from pipeline import changes
    out = changes._safe("see #12 and &#64;someone")
    assert "#12" not in out and "&#64;" not in out


def test_romanian_acts_that_say_they_transpose_are_compared(ccd2):
    """Actele din Monitorul Oficial (legislatie.py): noi, dispărute, ajunse printre măsurile notificate; numai când
    ambele rulări au întrebat Portalul legislativ."""
    act = {"doc_id": "7", "kind_ro": "LEGE", "number": "1", "title": "LEGE nr. 1", "journal_number": "845",
           "journal_date": "2026-10-07", "quote": "q", "inserted": False, "notified": False,
           "sources": [{"label": "x", "url": "https://legislatie.just.ro/Public/DetaliiDocument/7", "retrieved": "2026-11-30"}]}

    def snap(acts, asked=("32023L2225",)):
        r = copy.deepcopy(ccd2)
        _status(r, "RO")["national_acts"] = acts
        return changes.snapshot(DAY, [r], [], None, None, None, None, national_asked=list(asked) if asked else None)

    empty, one = snap([]), snap([act])
    found = changes.diff(empty, one)
    assert [c["kind"] for c in found] == ["national_act_new"] and changes.alerting(found[0])
    assert "NU listează nicio măsură notificată" in changes.line(found[0])
    assert [c["kind"] for c in changes.diff(one, empty)] == ["national_act_gone"]
    assert [c["kind"] for c in changes.diff(one, snap([{**act, "notified": True}]))] == ["national_act_notified"]
    # O rulare fără răspunsul portalului nu face actele să pară dispărute.
    assert changes.diff(one, snap([], asked=None)) == []
    # Un instantaneu de dinaintea ferestrelor de acum: actul găsit abia acum nu este o noutate.
    old = {k: v for k, v in empty.items() if k != "national_windows"}
    assert changes.diff(old, one) == []


def test_an_act_cellar_no_longer_links_gives_no_alert_when_it_leaves_or_returns():
    """32026L2824 la 2026-12-28: monitorizarea caută după CELEX, deci relațiile și propunerile ei lipsesc o zi."""
    lost, other = "32026L2824", "32014L0065"

    def link(target, act):
        return {"target": target, "relation": "amends", "act": act, "date": "2026-12-20"}

    def proposal(*targets):
        return {"date": "2026-11-01", "procedures": {"2026/0001/COD": ["pending"]}, "targets": sorted(targets)}

    links = [link(other, "32026R0001"), link(other, lost), link(lost, "32026R0002")]
    proposals = {"52026PC0001": proposal(lost), "52026PC0002": proposal(lost, other), "52026PC0003": proposal(other)}
    before = {"links": links, "proposals": proposals}
    # Azi: fără actul pierdut; 52026PC0003 a dispărut cu adevărat, 32026R0003 e nou.
    today_links = [link(other, "32026R0001"), link(other, "32026R0003")]
    today = {"52026PC0002": proposal(other)}
    got_links, got = changes.carry_unlinked(before, today_links, today, {lost})
    assert got_links == [link(other, lost), link(other, "32026R0001"), link(other, "32026R0003"), link(lost, "32026R0002")]
    assert got == {"52026PC0001": proposal(lost), "52026PC0002": proposal(lost, other)}
    assert today == {"52026PC0002": proposal(other)}  # răspunsul de azi nu se modifică
    # Prin raport, în ziua fără act și la revenire: numai ce s-a schimbat cu adevărat.
    def snap(day, links_, proposals_):
        acts = {c: {"kind": "directive"} for c in (lost, other)}
        return changes.snapshot(day, [], [], None, links_, proposals_) | {"acts": {}, "watch_acts": sorted(acts)}

    first = snap(DAY, links, proposals)
    second = snap(DAY + timedelta(days=1), got_links, got)
    third = snap(DAY + timedelta(days=2), sorted([*links, link(other, "32026R0003")], key=str),
                 {c: p for c, p in proposals.items() if c != "52026PC0003"})
    assert [(c["kind"], c.get("by") or c.get("proposal")) for c in changes.diff(first, second)] == [
        ("link_new", "32026R0003"), ("proposal_gone", "52026PC0003")]
    assert changes.diff(second, third) == []
    # Fără păstrare, același drum ar da alerte.
    bare = snap(DAY + timedelta(days=1), today_links, today)
    assert any(changes.alerting(c) and c.get("by") == lost for c in changes.diff(bare, third))
    # Fără niciun act pierdut, fără instantaneu sau fără monitorizare: neschimbate.
    assert changes.carry_unlinked(before, today_links, today, set()) == (today_links, today)
    assert changes.carry_unlinked(None, today_links, today, {lost}) == (today_links, today)
    assert changes.carry_unlinked(before, None, None, {lost}) == (None, None)


def test_the_old_relations_of_a_lost_act_that_was_never_watched_are_not_news_when_it_returns(ccd2):
    """Intrat în listă când monitorizarea a eșuat, apoi pierdut de Cellar: nu e nimic de păstrat pentru el."""
    lost = "32023L2225"
    links = [{"target": lost, "relation": "amends", "act": "32026R0002", "date": "2026-12-20"}]
    unseen = _snap(DAY, [ccd2]) | {"links": None, "proposals": None, "watch_acts": None}
    elsewhere = _snap(DAY, [ccd2], links=[], proposals={}) | {"watch_acts": ["32014L0065"]}
    seen = _snap(DAY, [ccd2], links=[], proposals={})
    assert [changes.never_watched(x, {lost}) for x in (None, unseen, elsewhere, seen)] == [{lost}, {lost}, {lost}, set()]
    back = _snap(DAY + timedelta(days=2), [ccd2], links=links, proposals={})
    for unwatched, kinds in (({lost}, []), (set(), ["link_new"])):
        away = changes.snapshot(DAY + timedelta(days=1), [ccd2], [], None, [], {}, unwatched=unwatched)
        assert [c["kind"] for c in changes.diff(away, back)] == kinds


def test_a_lost_directive_that_amends_a_newly_tracked_act_gives_no_alert_when_it_returns(ccd2):
    """Actul modificat a intrat în listă chiar în ziua în care Cellar a pierdut directiva care îl modifică."""
    links = [{"target": "32023L2225", "relation": "amends", "act": lost, "date": "2026-12-20"} for lost in ("32026L2824", "32026R0002")]
    back = _snap(DAY + timedelta(days=1), [ccd2], links=links, proposals={})
    for unlinked, said in (({"32026L2824"}, ["32026R0002"]), (set(), ["32026L2824", "32026R0002"])):
        away = changes.snapshot(DAY, [ccd2], [], None, [], {}, unlinked=unlinked)
        assert [c["by"] for c in changes.diff(away, back)] == said
