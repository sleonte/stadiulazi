"""scripts/completa_zilei.py: completa confirmată a zilei, pe istorii sintetice ale ramurii `data`. Aceleași
cazuri, cu aceleași rezultate, trebuie să le treacă și dispecerul."""

import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("completa_zilei", ROOT / "scripts/completa_zilei.py")
cz = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cz)

DAY = "2026-12-03"
SHA = "a" * 64
SHB = "b" * 64


def commit(title=f"Datele din {DAY}", run=101, arhiva=SHA, mod="complet", raport="scris", email=cz.BOT, body=None):
    lines = [f"Rularea: {run}", f"Arhiva: {arhiva}"]
    if mod is not None:
        lines.append(f"Modul: {mod}")
    if raport is not None:
        lines.append(f"Raportul schimbărilor: {raport}")
    message = title + "\n\n" + (body if body is not None else "\n".join(lines))
    return {"sha": "0" * 40, "commit": {"message": message, "author": {"email": email}}}


LOCAL = commit(body="Portalul legislativ, întrebat din România (scripts/legislatie_local.sh).", email="operator@example.invalid")


def ev(archived=(SHA,), path=cz.WORKFLOW, branch="main", created=DAY, saved=True):
    return {"path": path, "branch": branch, "created": created, "saved": saved, "archived": set(archived)}


def runs(**by_run):
    return lambda run: by_run.get(f"r{run}")


# Cazurile comune cu dispecerul (worker/dispecer.mjs, worker/test/dispecer.test.mjs): aceleași istorii, în
# forma răspunsurilor API-ului GitHub, cu același rezultat așteptat, trecute aici prin main(), cu tot cu citirea.
CASES = json.loads((ROOT / "tests/completa_cazuri.json").read_text())


@pytest.mark.parametrize("case", CASES["cazuri"], ids=[c["nume"] for c in CASES["cazuri"]])
def test_common_cases(monkeypatch, capsys, case):
    day = CASES["zi"]
    routes = [(r"commits\?sha=data&since=", case["commits"])]
    for run_id, run in case["rulari"].items():
        routes.append((rf"runs/{run_id}$", run["rulare"]))
        routes += [(rf"runs/{run_id}/attempts/{n}/jobs", {"jobs": jobs}) for n, jobs in enumerate(run["incercari"], 1)]
    routes.append((r"runs/\d+$", 404))
    _fake_gh(monkeypatch, routes, [])
    result, run = case["asteptat"]
    assert cz.main(["--day", day]) == cz.EXIT[result]
    assert capsys.readouterr().out == f"completa zilei {day}: {result}" + (f" (rularea {run})" if run else "") + "\n"


def test_common_cases_cover_the_rule():
    assert {c["asteptat"][0] for c in CASES["cazuri"]} == {cz.DONE, cz.ARCHIVE, cz.RELAUNCH}


def test_verdict_asks_about_complete_commits_only():
    asked = []
    cz.verdict(DAY, [LOCAL, commit(raport="nescris", run=7), commit(run=8)], lambda r: asked.append(r) or ev())
    assert asked == [8]


def _fake_gh(monkeypatch, routes, calls):
    def run(cmd, **kwargs):
        assert cmd[:2] == ["gh", "api"]
        calls.append(cmd[2])
        for pattern, body in routes:
            if re.search(pattern, cmd[2]):
                if isinstance(body, int):
                    raise subprocess.CalledProcessError(1, cmd, "", f"gh: Not Found (HTTP {body})")
                return subprocess.CompletedProcess(cmd, 0, json.dumps(body), "")
        raise AssertionError(cmd[2])
    monkeypatch.setattr(cz.subprocess, "run", run)
    monkeypatch.setenv("GH_REPO", "o/r")


RUN = {"path": cz.WORKFLOW, "head_branch": "main", "created_at": f"{DAY}T11:47:03Z", "run_attempt": 2}
ATTEMPT1 = {"jobs": [{"name": "Publică site-ul", "conclusion": "success"},
                     {"name": cz.SAVE_JOB, "conclusion": "success"},
                     {"name": f"Arhivează datele brute ({SHA})", "conclusion": "failure"}]}
ATTEMPT2 = {"jobs": [{"name": f"Arhivează datele brute ({SHA})", "conclusion": "success"}]}


def test_main_exit_codes(monkeypatch, capsys):
    calls = []
    routes = [(r"commits\?sha=data", [LOCAL, commit()]), (r"runs/101$", RUN), ("attempts/1/jobs", ATTEMPT1),
              ("attempts/2/jobs", ATTEMPT2)]
    _fake_gh(monkeypatch, routes, calls)
    assert cz.main(["--day", DAY]) == 0
    assert capsys.readouterr().out == f"completa zilei {DAY}: reușită (rularea 101)\n"
    assert calls == ["repos/o/r/commits?sha=data&since=2026-12-02T00:00:00Z&per_page=100&page=1",
                     "repos/o/r/actions/runs/101",
                     "repos/o/r/actions/runs/101/attempts/1/jobs?per_page=100",
                     "repos/o/r/actions/runs/101/attempts/2/jobs?per_page=100"]
    # Fără reîncărcarea reușită de la a doua încercare: arhiva e de reîncărcat.
    _fake_gh(monkeypatch, [*routes[:3], ("attempts/2/jobs", {"jobs": []})], [])
    assert cz.main(["--day", DAY]) == 10
    # O rulare care nu mai există (404): commit-ul nu e confirmat.
    _fake_gh(monkeypatch, [routes[0], (r"runs/101$", 404)], [])
    assert cz.main(["--day", DAY]) == 11
    _fake_gh(monkeypatch, [(r"commits\?sha=data", [LOCAL])], [])
    assert cz.main(["--day", DAY]) == 11
    capsys.readouterr()
    # O citire eșuată nu e niciunul dintre cele trei rezultate: `due` rulează atunci.
    _fake_gh(monkeypatch, [(r"commits\?sha=data", 500)], [])
    assert cz.main(["--day", DAY]) == 1
    _fake_gh(monkeypatch, [routes[0], (r"runs/101$", 502)], [])
    assert cz.main(["--day", DAY]) == 1
    _fake_gh(monkeypatch, [routes[0], (r"runs/101$", {**RUN, "run_attempt": 0})], [])
    assert cz.main(["--day", DAY]) == 1
    # O eroare de transport al cărei mesaj conține „404” nu e un 404: citire eșuată, nu „de relansat”.
    def timeout(cmd, **kwargs):
        if "commits?sha=data" in cmd[2]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps([commit()]), "")
        raise subprocess.CalledProcessError(1, cmd, "", "Get https://api.github.com/repos/o/r/actions/runs/404123: i/o timeout")
    monkeypatch.setattr(cz.subprocess, "run", timeout)
    assert cz.main(["--day", DAY]) == 1
    assert "starea nu s-a putut citi" in capsys.readouterr().err


def test_main_reads_every_attempt(monkeypatch):
    # Arhiva reîncărcată reușit abia la încercarea 21 (GitHub permite până la 50).
    calls = []
    routes = [(r"commits\?sha=data", [commit()]), (r"runs/101$", {**RUN, "run_attempt": 21}),
              ("attempts/1/jobs", ATTEMPT1), ("attempts/21/jobs", ATTEMPT2), (r"attempts/\d+/jobs", {"jobs": []})]
    _fake_gh(monkeypatch, routes, calls)
    assert cz.main(["--day", DAY]) == 0
    assert len(calls) == 2 + 21


def test_main_pages_through_the_branch(monkeypatch):
    calls = []
    full = [LOCAL] * 100
    _fake_gh(monkeypatch, [("&page=1$", full), ("&page=2$", [commit()]), (r"runs/101$", {**RUN, "run_attempt": 1}),
                           ("attempts/1/jobs", {"jobs": [*ATTEMPT1["jobs"][:2], *ATTEMPT2["jobs"]]})], calls)
    assert cz.main(["--day", DAY]) == 0
    assert [c.rsplit("page=", 1)[1] for c in calls[:2]] == ["1", "2"]
    _fake_gh(monkeypatch, [(r"commits\?sha=data", full)], [])
    assert cz.main(["--day", DAY]) == 1  # mai multe pagini decât MAX_PAGES: nu se ghicește


def test_daily_writes_what_the_rule_reads():
    daily = (ROOT / ".github/workflows/daily.yml").read_text()
    workflow = yaml.safe_load(daily)
    jobs = workflow["jobs"]
    assert cz.ARCHIVE_JOB.fullmatch(jobs["archive"]["name"].replace("${{ needs.build.outputs.arhiva }}", SHA))
    assert jobs["save-state"]["name"] == cz.SAVE_JOB
    commit_step = next(s for s in jobs["save-state"]["steps"] if s.get("name") == "Fă commit-ul datelor zilei")
    assert '"Modul: $MOD"' in commit_step["run"] and '"Raportul schimbărilor: $RAPORT"' in commit_step["run"]
    assert f'user.email "{cz.BOT}"' in commit_step["run"]
    assert commit_step["env"]["MOD"] == "${{ inputs.mod || 'complet' }}"
    assert jobs["due"]["permissions"] == {"contents": "read", "actions": "read"}
    assert "python3 scripts/completa_zilei.py" in jobs["due"]["steps"][-1]["run"]
    assert jobs["due"]["steps"][0]["with"]["sparse-checkout"].split() == ["scripts/completa_zilei.py", "scripts/registru_schimbat.py"]
    # Instantaneul, numai pentru verificările registrului; calea e cea din pas.
    snap = jobs["due"]["steps"][1]
    assert snap["if"] == "inputs.scheduled && inputs.mod == 'actualizare'"
    assert snap["with"]["ref"] == "data" and snap["with"]["path"] == "state"
    assert f'--snapshot state/{snap["with"]["sparse-checkout"]}' in jobs["due"]["steps"][-1]["run"]
    assert workflow["concurrency"] == {"group": "daily", "queue": "max"}
    mod = workflow[True]["workflow_dispatch"]["inputs"]["mod"]  # PyYAML citește cheia `on` ca True
    assert mod["options"] == ["complet", "actualizare"] and mod["default"] == "complet"
    # Marcajul raportului: același nume în pipeline și în workflow.
    from pipeline import run
    assert f'"$(cat {run.REPORT_MARK} 2>/dev/null)"' in daily
    # Cheia R2 poartă sha256-ul arhivei.
    upload = jobs["archive"]["steps"][-1]["run"]
    assert 'key="raw/raw-$DAY-$ARHIVA.tar.gz"' in upload and '"$sha" != "$ARHIVA"' in upload


def test_report_mark(tmp_path, monkeypatch, capsys):
    from datetime import date

    from pipeline import changes, run
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr(run, "CHANGES", tmp_path / "changes")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "rezumat.md"))  # nu rezumatul jobului real
    day = date(2026, 12, 3)
    mark = tmp_path / run.REPORT_MARK
    args = (None, "prima rulare", None, [], [], None, {})
    assert run.report_day_changes(day, *args) is True
    assert mark.read_text() == "2026-12-03"  # ziua, pe care daily.yml o compară cu ziua rulării
    assert "## Schimbări de la rularea anterioară" in (tmp_path / "rezumat.md").read_text()
    # Un pas al raportului care eșuează după salvarea instantaneului: fără marcaj, nici cel al unei rulări vechi.
    monkeypatch.setattr(changes, "step_summary", lambda *a: 1 / 0)
    assert run.report_day_changes(day, *args) is False
    assert not mark.exists()
    assert "ziua nu va fi socotită încheiată" in capsys.readouterr().out
    # Un instantaneu mai nou decât rularea (o reconstruire a unei arhive vechi): nimic scris, deci fără marcaj.
    monkeypatch.undo()
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "rezumat.md"))
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr(run, "CHANGES", tmp_path / "changes")
    assert run.report_day_changes(date(2026, 12, 1), *args) is False
    assert not mark.exists()


FAKE_DATE = """#!/usr/bin/env bash
case "$2" in
  +%F) echo 2026-12-03 ;;
  *) exit 2 ;;
esac
"""


@pytest.mark.parametrize(("scheduled", "mod", "code", "run"), [
    ("true", "complet", 0, "false"),  # declanșatorul, cu ziua deja completă
    ("true", "complet", 10, "false"),  # arhiva de reîncărcat: nu o rulare nouă
    ("true", "complet", 11, "true"),
    ("true", "complet", 1, "true"),  # starea nu s-a putut citi: rulează
    # Verificarea registrului cerută de dispecer: numai cu registrul schimbat.
    ("true", "actualizare", 0, "true"),
    ("true", "actualizare", 11, "false"),  # neschimbat
    ("true", "actualizare", 12, "false"),  # instantaneul fără numerele registrului
    ("true", "actualizare", 13, "false"),  # pragul de actualizări al zilei
    ("true", "actualizare", 1, "false"),  # starea nu s-a putut citi: nu rulează
    ("true", "actualizare", 124, "false"),  # termenul pasului (timeout 200)
    ("false", "actualizare", 11, "true"),  # o actualizare manuală rulează mereu
    ("false", "complet", 0, "true"),  # o rulare manuală rulează mereu
    ("", "complet", 0, "true"),
])
def test_due_step(tmp_path, scheduled, mod, code, run):
    step = yaml.safe_load((ROOT / ".github/workflows/daily.yml").read_text())["jobs"]["due"]["steps"][-1]
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "date").write_text(FAKE_DATE)
    script = ("scripts/registru_schimbat.py --day 2026-12-03 --snapshot state/data/processed/changes/snapshot.json"
              if mod == "actualizare" else "scripts/completa_zilei.py --day 2026-12-03")
    (bin_ / "python3").write_text(f'#!/usr/bin/env bash\n[ "$*" = "{script}" ] || exit 99\nexit {code}\n')
    for f in bin_.iterdir():
        f.chmod(0o755)
    out = tmp_path / "out"
    env = {"PATH": f"{bin_}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(out), "SCHEDULED": scheduled, "MOD": mod}
    subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, check=True, capture_output=True)  # noqa: S603, S607
    assert out.read_text() == f"run={run}\n"


# `gh` simulat: răspunsurile API-ului sunt fișiere JSON, trecute prin filtrul `--jq` al pasului, cu jq.
FAKE_GH = """#!/usr/bin/env bash
d="$FAKE_GH_DIR"
echo "$*" >> "$d/calls"
args=("$@")
filter=""
for i in "${!args[@]}"; do [ "${args[$i]}" = --jq ] && filter="${args[$((i + 1))]}"; done
case "$*" in
  "api --paginate repos/o/r/issues?state=open&per_page=100 "*) [ -z "${FAIL_LIST:-}" ] || exit 1; jq -r "$filter" "$d/issues.json" ;;
  "api repos/o/r/issues/7 "*) jq -r "$filter" "$d/issue7.json" ;;
  "api --paginate repos/o/r/issues/7/comments?per_page=100 "*) jq -r "$filter" "$d/comments.json" ;;
  "issue create "*) echo create >> "$d/log" ;;
  "issue comment 7 "*) echo comment >> "$d/log" ;;
  *) echo "neașteptat: $*" >&2; exit 99 ;;
esac
"""
BOT_LOGIN = "github-actions[bot]"
TITLE = "Zi fără date complete 2026-12-03"
MARK = "<!-- alerta-zi 2026-12-03 zi-fara-date -->"
ISSUE = {"number": 7, "title": TITLE, "user": {"login": BOT_LOGIN}, "body": "alerta prag", "pull_request": None}


def note(body, login=BOT_LOGIN):
    return {"body": body, "user": {"login": login}}


@pytest.mark.parametrize(("issues", "comments", "fail_list", "zi", "ok", "log"), [
    ([], [], "", "2026-12-03", True, "create\n"),  # niciun issue al zilei
    ([ISSUE], [note("alt comentariu")], "", "2026-12-03", True, "comment\n"),  # issue-ul zilei, fără această alertă
    ([ISSUE], [note(f"text\n{MARK}")], "", "2026-12-03", True, ""),  # deja scrisă de bot
    ([ISSUE], [note(f"text\n{MARK}", "cineva")], "", "2026-12-03", True, "comment\n"),  # marcajul altcuiva nu contează
    ([{**ISSUE, "user": {"login": "cineva"}}], [], "", "2026-12-03", True, "create\n"),  # issue-ul altcuiva, același titlu
    ([{**ISSUE, "pull_request": {"url": "x"}}], [], "", "2026-12-03", True, "create\n"),
    ([], [], "1", "2026-12-03", False, ""),  # listarea eșuată nu deschide un al doilea issue
    ([], [], "", "2026-12-03; rm -rf /", False, ""),
    ([], [], "", "2026-02-31", False, ""),  # o zi care nu există
])
def test_alert_step(tmp_path, issues, comments, fail_list, zi, ok, log):
    step = yaml.safe_load((ROOT / ".github/workflows/alerta-zi.yml").read_text())["jobs"]["alerta"]["steps"][-1]
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "gh").write_text(FAKE_GH)
    (bin_ / "gh").chmod(0o755)
    (tmp_path / "issues.json").write_text(json.dumps(issues))
    (tmp_path / "issue7.json").write_text(json.dumps(ISSUE))
    (tmp_path / "comments.json").write_text(json.dumps(comments))
    env = {"PATH": f"{bin_}:{os.environ['PATH']}", "FAKE_GH_DIR": str(tmp_path), "FAIL_LIST": fail_list,
           "GH_REPO": "o/r", "ZI": zi, "MOTIV": "zi-fara-date", "RUNS_URL": "https://example.invalid/runs"}
    done = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, cwd=tmp_path,  # noqa: S603, S607
                          capture_output=True, text=True)
    assert (done.returncode == 0) == ok, done.stderr
    assert ((tmp_path / "log").read_text() if (tmp_path / "log").exists() else "") == log
    if not ok and not fail_list:
        assert not (tmp_path / "calls").exists() and not (tmp_path / "body.md").exists()  # oprit înaintea oricărei cereri
    if ok and log:
        assert MARK in (tmp_path / "body.md").read_text()


def test_dispatcher_sends_only_declared_inputs():
    # Un input nedeclarat face GitHub să refuze cererea (422): ce trimite worker/dispecer.mjs trebuie să existe
    # în workflow-urile de pe main înaintea Worker-ului.
    import tomllib
    source = (ROOT / "worker/dispecer.mjs").read_text()
    daily = yaml.safe_load((ROOT / ".github/workflows/daily.yml").read_text())
    alert = yaml.safe_load((ROOT / ".github/workflows/alerta-zi.yml").read_text())
    assert 'inputs: { scheduled: "true", mod: "complet", operatie: action.id }' in source
    assert 'inputs: { scheduled: "true", mod: "actualizare", operatie: action.id }' in source
    assert set(daily[True]["workflow_dispatch"]["inputs"]) == {"scheduled", "mod", "operatie"}
    # Rularea zilei o cere numai dispecerul: daily.yml nu are programări GitHub (scoase la 2026-12-05).
    assert set(daily[True]) == {"workflow_dispatch"}
    assert "inputs: { zi: day, motiv: action.motiv }" in source
    assert set(alert[True]["workflow_dispatch"]["inputs"]) == {"zi", "motiv"}
    assert alert["run-name"] == "alerta-zi [${{ inputs.zi }} ${{ inputs.motiv }}]"
    assert r"/^alerta-zi \[(\d{4}-\d{2}-\d{2}) (zi-fara-date|prag-atins)\]$/" in source
    assert alert[True]["workflow_dispatch"]["inputs"]["motiv"]["options"] == ["zi-fara-date", "prag-atins"]
    assert alert["jobs"]["alerta"]["permissions"] == {"issues": "write"}
    # Numele rulării poartă identificatorul în forma pe care o caută dispecerul.
    # (`daily [<id>]`, iar o verificare a registrului `daily actualizare [<id>]`; regula dispecerului e ancorată la
    # sfârșit, deci le găsește pe amândouă).
    assert daily["run-name"] == ("${{ inputs.operatie && format('daily{0} [{1}]', inputs.mod == 'actualizare' && "
                                 "' actualizare' || '', inputs.operatie) || '' }}")
    assert r"/\[(\d{4}-\d{2}-\d{2}T\d{4}Z-[0-9a-f]{8})\]$/" in source
    config = tomllib.loads((ROOT / "worker/wrangler.toml").read_text())
    assert config["triggers"]["crons"] == ["25,55 10-19 * * *"]
    assert config["main"] == "index.mjs" and config["migrations"][0]["new_sqlite_classes"] == ["Stare"]
    assert config["workers_dev"] is False and config["preview_urls"] is False
