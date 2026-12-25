"""scripts/registru_schimbat.py (verificările registrului de după completa zilei) și comentariul pe issue-ul zilei
pentru schimbările găsite de o rulare ulterioară (jobul `alert` din daily.yml)."""

import copy
import importlib.util
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
_spec = importlib.util.spec_from_file_location("registru_schimbat", ROOT / "scripts/registru_schimbat.py")
rs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rs)

DAY = "2026-12-16"
OPEN = {code: 10 for code in rs.THEMIS_RO} | {"RO": 70}


def record(number="INFR(2026)2286", active="Yes", decisions=(("16/12/2026", "Formal notice Art. 258 TFEU"),), state="Romania"):
    return {"infringementNumber": number, "activeInfringementCase": active, "memberState": state,
            "decisions": [{"decisionDate": d, "decisionType": t, "normalCuriaReference": None, "memo": "inf_26_1"}
                          for d, t in decisions]}


RO_CASES = [record(), record("INFR(2026)0490", decisions=(("14/07/2026", "Formal notice Art. 258-260(3) TFEU"),))]


def run_listed(id_, title, build="success", created=f"{DAY}T12:25:05Z"):
    return {"id": id_, "display_title": title, "created_at": created, "jobs": [{"name": rs.BUILD_JOB, "conclusion": build}]}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Registrul simulat (`open`, `ro`), rulările lui daily.yml de azi și instantaneul."""
    w = {"open": dict(OPEN), "ro": copy.deepcopy(RO_CASES), "runs": [], "posts": []}

    def post(body):
        w["posts"].append(body)
        if w.get("fail"):
            raise rs.urllib.error.URLError("refuzat")
        if w.get("answer"):
            return w["answer"]
        code = body["memberState"]
        if body.get("activeCase"):
            names = rs.THEMIS_RO[code]
            n = w["open"][code]
            return {"pageNumber": 0, "pageSize": 1, "totalRows": n,
                    "records": [{"memberState": w.get("state_name", names[0]), "activeInfringementCase": w.get("active", "Da")}][:n]}
        assert body["langCode"] == "EN" and body["size"] == rs.PAGE_SIZE
        page = w["ro"][body["page"] * rs.PAGE_SIZE:(body["page"] + 1) * rs.PAGE_SIZE]
        return {"pageNumber": body["page"], "pageSize": rs.PAGE_SIZE, "totalRows": len(w["ro"]), "records": page}

    def gh(endpoint):
        if endpoint.startswith("repos/o/r/actions/workflows/daily.yml/runs?branch=main&event=workflow_dispatch&created=%3E%3D2026-12-16"):
            return {"total_count": len(w["runs"]), "workflow_runs": w["runs"]}
        for r in w["runs"]:
            if endpoint == f"repos/o/r/actions/runs/{r['id']}/jobs?per_page=100":
                return {"jobs": r["jobs"]}
        raise AssertionError(endpoint)

    monkeypatch.setattr(rs, "_post", post)
    monkeypatch.setattr(rs.cz, "gh", gh)
    monkeypatch.setenv("GH_REPO", "o/r")
    monkeypatch.setenv("GITHUB_RUN_ID", "999")
    snap = tmp_path / "snapshot.json"
    registry = {"open": dict(OPEN), "state": {"code": "RO", "fingerprint": rs.fingerprint(RO_CASES)}}
    snap.write_text(json.dumps({"day": DAY, "registry": registry}))
    w["snapshot"] = snap
    return w


def main(w):
    return rs.main(["--day", DAY, "--snapshot", str(w["snapshot"])])


def test_unchanged(world, capsys):
    assert main(world) == rs.SAME
    assert "neschimbat" in capsys.readouterr().out
    asked = sorted(p["memberState"] for p in world["posts"] if p.get("activeCase"))
    assert asked == sorted(rs.THEMIS_RO)
    assert [p["memberState"] for p in world["posts"] if not p.get("activeCase")] == ["RO"]


@pytest.mark.parametrize("state", ["BE", "RO"])
@pytest.mark.parametrize("delta", [1, -1])  # o procedură nouă sau una închisă
def test_open_count_changed(world, capsys, state, delta):
    world["open"][state] += delta
    assert main(world) == rs.CHANGED
    assert f"{state}: proceduri deschise" in capsys.readouterr().out


def test_stage_only_change_of_romania(world, capsys):
    """Un aviz motivat (INFR(2026)0490, 16.12.2026) nu schimbă niciun număr, ci numai amprenta."""
    world["ro"][1]["decisions"].append({"decisionDate": "16/12/2026", "decisionType": "Reasoned opinion Art. 258 TFEU",
                                        "normalCuriaReference": None})
    assert main(world) == rs.CHANGED
    assert "RO: procedurile sau deciziile lor s-au schimbat" in capsys.readouterr().out


def test_fingerprint_ignores_order_and_press_links():
    other = copy.deepcopy(list(reversed(RO_CASES)))
    other[0] = {**other[0], "decisions": [{**d, "memo": "alt memo"} for d in other[0]["decisions"]]}
    assert rs.fingerprint(other) == rs.fingerprint(RO_CASES)


def test_romania_paged(world):
    world["ro"] = [record(f"INFR(2020){i:04d}") for i in range(rs.PAGE_SIZE + 3)]
    world["snapshot"].write_text(json.dumps({"day": DAY, "registry": {
        "open": OPEN, "state": {"code": "RO", "fingerprint": rs.fingerprint(world["ro"])}}}))
    assert main(world) == rs.SAME
    assert sorted(p["page"] for p in world["posts"] if not p.get("activeCase")) == [0, 1]


@pytest.mark.parametrize("change", [
    lambda w: w["ro"].append(record(state="Bulgaria")),
    lambda w: w["ro"].append(dict(w["ro"][0])),  # același număr de două ori
])
def test_romania_list_checked(world, change):
    change(world)
    assert main(world) == 1


@pytest.mark.parametrize("snap", [
    {"day": DAY},  # un instantaneu de dinaintea numerelor registrului
    {"day": DAY, "registry": None},
    {"day": "2026-12-15", "registry": {"open": OPEN, "state": {"code": "RO", "fingerprint": "a" * 64}}},  # al altei zile
])
def test_no_base(world, snap):
    world["snapshot"].write_text(json.dumps(snap))
    assert main(world) == rs.NO_BASE
    assert world["posts"] == []


@pytest.mark.parametrize("registry", [
    {"open": {"RO": 70}, "state": {"code": "RO", "fingerprint": "a" * 64}},  # nu toate statele
    {"open": OPEN | {"RO": "70"}, "state": {"code": "RO", "fingerprint": "a" * 64}},
    {"open": OPEN | {"RO": True}, "state": {"code": "RO", "fingerprint": "a" * 64}},
    {"open": OPEN, "state": {"code": "BG", "fingerprint": "a" * 64}},
    {"open": OPEN, "state": {"code": "RO", "fingerprint": "x"}},
    {"open": OPEN},
])
def test_bad_base_is_unreadable(world, registry):
    world["snapshot"].write_text(json.dumps({"day": DAY, "registry": registry}))
    assert main(world) == 1


def test_attempt_limit_counts_runs_past_due(world, capsys):
    world["open"]["RO"] += 1
    world["runs"] = [
        run_listed(1, "daily actualizare [2026-12-16T1125Z-0000000a]", build="failure"),  # eșuată: contează
        run_listed(2, "daily actualizare [2026-12-16T1225Z-0000000b]", build="skipped"),  # oprită de due
        run_listed(3, "daily [2026-12-16T1025Z-0000000c]"),  # rularea completă
        run_listed(999, "daily actualizare [2026-12-16T1325Z-0000000d]"),  # cea curentă
        run_listed(4, "daily actualizare [2026-12-15T1925Z-0000000e]", created="2026-12-15T19:25:05Z"),
    ]
    assert main(world) == rs.CHANGED
    world["runs"].append(run_listed(5, "daily actualizare [2026-12-16T1425Z-0000000f]", build=None))  # în curs
    assert main(world) == rs.LIMIT
    assert "2 actualizări" in capsys.readouterr().out


def test_too_many_runs_is_unreadable(world, monkeypatch):
    monkeypatch.setattr(rs.cz, "gh", lambda e: {"total_count": 101, "workflow_runs": []})
    assert main(world) == 1


@pytest.mark.parametrize("change", [
    lambda w: w.update(answer={"pageNumber": 0, "pageSize": 1, "totalRows": 25800, "records": []}),  # filtru ignorat
    lambda w: w.update(answer={"pageNumber": 0, "pageSize": 1, "totalRows": "70", "records": []}),
    lambda w: w.update(answer={"totalRows": 70}),
    lambda w: w.update(state_name="Bulgaria"),  # memberState ignorat, sub plafon
    lambda w: w.update(active="Nu"),  # activeCase ignorat, sub plafon
])
def test_unexpected_answer_is_unreadable(world, change):
    change(world)
    assert main(world) == 1


def test_register_down_is_unreadable(world, capsys):
    world["fail"] = True
    assert main(world) == 1
    assert "nu s-a putut citi" in capsys.readouterr().err


def test_post_retries_with_a_timeout(monkeypatch):
    calls = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            return b'{"pageNumber": 0, "pageSize": 1, "totalRows": 0, "records": []}'

    def urlopen(request, timeout):
        calls.append((json.loads(request.data), timeout))
        if len(calls) < rs.RETRIES:
            raise TimeoutError("timed out")
        return Response()

    monkeypatch.setattr(rs.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(rs.time, "sleep", lambda s: None)
    assert rs.count_open("RO") == 0
    assert calls[-1] == ({"memberState": "RO", "activeCase": True, "langCode": "RO", "page": 0, "size": 1}, rs.TIMEOUT)
    # Cel mai rău caz rămâne sub termenul pasului (timeout 200 în daily.yml): o cerere de cel mult
    # RETRIES × TIMEOUT + pauze, câte WORKERS odată.
    worst = rs.RETRIES * rs.TIMEOUT + 5 * (rs.RETRIES - 1)
    requests = len(rs.THEMIS_RO) + rs.MAX_CASES_PER_STATE // rs.PAGE_SIZE
    assert -(-requests // rs.WORKERS) * worst > 200  # de aceea termenul din pas, nu numai cele pe cerere
    with pytest.raises(TimeoutError):
        monkeypatch.setattr(rs.urllib.request, "urlopen", lambda r, timeout: (_ for _ in ()).throw(TimeoutError()))
        rs.count_open("RO")


def test_a_run_without_the_register_is_redone_once_it_answers(world, capsys):
    """Ultima rulare a publicat procedurile unei zile anterioare: nu e nimic de comparat, deci ajunge un răspuns întreg."""
    world["snapshot"].write_text(json.dumps({"day": DAY, "registry": {"unavailable": True, "retrieved": "2026-12-14"}}))
    assert main(world) == rs.CHANGED
    assert "procedurile publicate sunt din 2026-12-14); acum răspunde" in capsys.readouterr().out
    assert len(world["posts"]) >= len(rs.THEMIS_RO) + 1
    world["fail"] = True
    assert main(world) == 1


def test_same_endpoint_names_and_fingerprint_as_the_pipeline():
    from pipeline import countries, themis
    assert rs.ENDPOINT == themis.ENDPOINT
    assert (rs.MAX_OPEN_PER_STATE, rs.MAX_CASES_PER_STATE) == (themis.MAX_OPEN_PER_STATE, themis.MAX_CASES_PER_STATE)
    assert rs.THEMIS_RO == {c.code: c.themis_ro for c in countries.EU27}
    assert rs.fingerprint(RO_CASES) == themis.state_fingerprint(RO_CASES)
    assert themis.state_fingerprint(RO_CASES) != themis.state_fingerprint(RO_CASES[:1])


def test_pipeline_writes_what_the_script_reads(tmp_path):
    """Ce scrie pipeline.run în instantaneu (registry_counts) e ce citește scriptul."""
    from pipeline import changes, run
    raw = {"code": "RO", "themis_ro": {}, "themis_en": {"records": RO_CASES}, "open_by_state": dict(reversed(OPEN.items()))}
    registry = run.registry_counts({"themis_state": raw}, date(2026, 12, 16))
    assert registry == {"open": dict(sorted(OPEN.items())), "state": {"code": "RO", "fingerprint": rs.fingerprint(RO_CASES)}}
    assert run.registry_counts({}, date(2026, 12, 16)) is None
    snap = changes.snapshot(date(2026, 12, 16), [], [], None, None, None, registry=registry)
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(snap))
    assert rs.base(path, DAY) == registry
    # Nu se păstrează din instantaneul anterior: o rulare fără numere nu le moștenește.
    new = changes.snapshot(date(2026, 12, 16), [], [], None, None, None)
    assert changes.carry_over(snap, new)["registry"] is None


def test_run_name_marks_the_updates():
    """Numele rulării pe care îl numără scriptul e cel pe care îl dă daily.yml."""
    daily = yaml.safe_load((ROOT / ".github/workflows/daily.yml").read_text())
    assert daily["run-name"] == ("${{ inputs.operatie && format('daily{0} [{1}]', inputs.mod == 'actualizare' && "
                                 "' actualizare' || '', inputs.operatie) || '' }}")
    assert daily["jobs"]["build"]["name"] == rs.BUILD_JOB
    assert rs.UPDATE_RUN.match("daily actualizare [2026-12-16T1125Z-0123abcd]")
    assert not rs.UPDATE_RUN.match("daily [2026-12-16T1125Z-0123abcd]")


# --- Comentariul pe issue-ul zilei ----------------------------------------------------------------------------

FAKE_GH = """#!/usr/bin/env bash
d="$FAKE_GH_DIR"
echo "$*" >> "$d/calls"
case "$*" in
  "issue list "*) if [ -f "$d/body.md" ]; then echo 5; fi ;;
  "issue view 5 --json body --jq .body")
    n=$(cat "$d/view-fails" 2>/dev/null || echo 0); echo $((n + 1)) > "$d/view-fails"
    [ "$n" -ge "${FAIL_VIEW:-0}" ] || exit 1; cat "$d/body.md" ;;
  "api --paginate repos/o/r/issues/5/comments?per_page=100 "*)
    n=$(cat "$d/comments-fails" 2>/dev/null || echo 0); echo $((n + 1)) > "$d/comments-fails"
    [ "$n" -ge "${FAIL_COMMENTS:-0}" ] || exit 1; cat "$d/comments.md" 2>/dev/null || true ;;
  "issue edit 5 --body-file "*) [ -z "${FAIL_EDIT:-}" ] || exit 1; echo edit >> "$d/log"; cp "${@: -1}" "$d/body.md" ;;
  "issue comment 5 --body-file "*) echo comment >> "$d/log"; cp "${@: -1}" "$d/comentariu.md"; cat "${@: -1}" >> "$d/comments.md" ;;
  "issue create "*) echo create >> "$d/log"; cp "${@: -1}" "$d/body.md" ;;
  *) echo "neașteptat: $*" >&2; exit 99 ;;
esac
"""

BODY = "Schimbări în datele oficiale la 2026-12-16 care merită o alertă: 1\n\n### Proceduri (1)\n\n- [RO: INFR(2026)0490 aviz](u)\n"
OLD = "- [RO: INFR(2026)0490 aviz](u)"
NEW = "- [RO: INFR(2026)2286 punere în întârziere](u)"
AFTER = BODY.replace(": 1", ": 2") + NEW + "\n"


def alert_step(tmp_path, before, after, run_id="200", **extra):
    """Pasul jobului alert, cu `gh` simulat. `before`: descrierea issue-ului existent (None: niciun issue)."""
    step = yaml.safe_load((ROOT / ".github/workflows/daily.yml").read_text())["jobs"]["alert"]["steps"][-1]
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    (bin_ / "gh").write_text(FAKE_GH)
    (bin_ / "gh").chmod(0o755)
    (bin_ / "sleep").write_text("#!/usr/bin/env bash\n")  # pauzele dintre încercări, fără așteptare
    (bin_ / "sleep").chmod(0o755)
    gh_dir = tmp_path / "gh"
    gh_dir.mkdir(exist_ok=True)
    for f in ("view-fails", "comments-fails"):
        (gh_dir / f).unlink(missing_ok=True)
    if before is not None:
        (gh_dir / "body.md").write_text(before)
    (gh_dir / "comentariu.md").unlink(missing_ok=True)
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    (work / "alert.md").write_text(after)
    runner = tmp_path / "runner"
    runner.mkdir(exist_ok=True)
    env = {"PATH": f"{bin_}:{os.environ['PATH']}", "FAKE_GH_DIR": str(gh_dir), "RUNNER_TEMP": str(runner),
           "DAY": DAY, "GH_REPO": "o/r", "GH_TOKEN": "t", "GITHUB_RUN_ID": run_id, **extra}
    done = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, cwd=work, capture_output=True)  # noqa: S603, S607
    log = (gh_dir / "log").read_text().split() if (gh_dir / "log").exists() else []
    comment = (gh_dir / "comentariu.md").read_text() if (gh_dir / "comentariu.md").exists() else None
    body = (gh_dir / "body.md").read_text() if (gh_dir / "body.md").exists() else None
    return done.returncode, log, comment, body


def listed(comment):
    return [line for line in comment.splitlines() if line.startswith("- ")]


@pytest.mark.parametrize(("before", "after", "log"), [
    (None, BODY, ["create"]),  # prima rulare a zilei: issue nou
    ("<!-- rularea 100 -->\n" + BODY, BODY, ["edit"]),  # nimic nou: fără comentariu
    ("<!-- rularea 100 -->\r\n" + BODY.replace("\n", "\r\n"), BODY, ["edit"]),  # o descriere cu CRLF
    (BODY, BODY, ["edit"]),  # o descriere de dinaintea marcajului rulării
    ("<!-- rularea 100 -->\n" + BODY, AFTER, ["comment", "edit"]),  # comentariul întâi
])
def test_alert_comment(tmp_path, before, after, log):
    code, got, comment, body = alert_step(tmp_path, before, after)
    assert code == 0 and got == log
    assert body == "<!-- rularea 200 -->\n" + after
    if "comment" in log:
        assert comment.startswith("O rulare ulterioară din aceeași zi a găsit 1 schimbări noi")
        assert listed(comment) == [NEW]


def test_alert_comment_once_after_a_failed_edit(tmp_path):
    code, log, _, _ = alert_step(tmp_path, "<!-- rularea 100 -->\n" + BODY, AFTER, FAIL_EDIT="1")
    assert code != 0 and log == ["comment"]
    code, log, _, _ = alert_step(tmp_path, None, AFTER)  # reluarea: rândul e deja comentat
    assert code == 0 and log == ["comment", "edit"]


def test_comment_once_across_runs(tmp_path):
    """O a treia rulare cu încă un rând: numai acela se comentează."""
    alert_step(tmp_path, "<!-- rularea 100 -->\n" + BODY, AFTER)
    third = AFTER + "- [RO: INFR(2026)9999 alt rând](u)\n"
    code, log, comment, _ = alert_step(tmp_path, None, third, run_id="300")
    assert code == 0 and log == ["comment", "edit", "comment", "edit"]
    assert listed(comment) == ["- [RO: INFR(2026)9999 alt rând](u)"]


def test_unreadable_body_stops_before_any_change(tmp_path):
    """Fără descriere (după trei încercări), nimic nu se schimbă: o rulare mai veche nu poate suprascrie lista.
    Reluarea, cu descrierea citită, se oprește la gardă."""
    newer = "<!-- rularea 300 -->\n" + AFTER
    code, log, _, body = alert_step(tmp_path, newer, BODY, run_id="200", FAIL_VIEW="3")
    assert code != 0 and log == [] and body == newer
    code, log, _, body = alert_step(tmp_path, None, BODY, run_id="200")
    assert code == 0 and log == [] and body == newer


@pytest.mark.parametrize("fail", [{"FAIL_VIEW": "3"}, {"FAIL_COMMENTS": "3"}])
def test_unreadable_history_then_rerun_of_the_current_run(tmp_path, fail):
    code, log, _, _ = alert_step(tmp_path, "<!-- rularea 100 -->\n" + BODY, AFTER, **fail)
    assert code != 0 and log == []
    code, log, comment, _ = alert_step(tmp_path, None, AFTER)  # reluarea aceleiași rulări (200)
    assert code == 0 and log == ["comment", "edit"] and listed(comment) == [NEW]


def test_failed_edit_then_unreadable_comments_then_rerun(tmp_path):
    """Comentariu reușit, editare eșuată; o reluare cu comentariile necitite se oprește; următoarea nu repetă."""
    code, log, _, _ = alert_step(tmp_path, "<!-- rularea 100 -->\n" + BODY, AFTER, FAIL_EDIT="1")
    assert code != 0 and log == ["comment"]
    code, log, _, _ = alert_step(tmp_path, None, AFTER, FAIL_COMMENTS="3")
    assert code != 0 and log == ["comment"]
    code, log, _, _ = alert_step(tmp_path, None, AFTER)
    assert code == 0 and log == ["comment", "edit"]


def test_an_older_rerun_needs_no_comments(tmp_path):
    """O reluare a unei rulări mai vechi se oprește la gardă, fără să mai citească comentariile."""
    newer = "<!-- rularea 300 -->\n" + AFTER
    code, log, _, body = alert_step(tmp_path, newer, BODY, run_id="200", FAIL_COMMENTS="3")
    assert code == 0 and log == [] and body == newer


@pytest.mark.parametrize("fail", [{"FAIL_VIEW": "2"}, {"FAIL_COMMENTS": "2"}])
def test_reads_are_retried(tmp_path, fail):
    code, log, comment, _ = alert_step(tmp_path, "<!-- rularea 100 -->\n" + BODY, AFTER, **fail)
    assert code == 0 and log == ["comment", "edit"] and listed(comment) == [NEW]


def test_an_older_run_does_not_overwrite_a_newer_list(tmp_path):
    code, log, _, body = alert_step(tmp_path, "<!-- rularea 300 -->\n" + AFTER, BODY, run_id="200")
    assert code == 0 and log == [] and body == "<!-- rularea 300 -->\n" + AFTER
