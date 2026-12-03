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


@pytest.mark.parametrize(("commits", "known", "expected"), [
    # Un commit local cu același titlu la HEAD nu ascunde commit-ul lui save-state de sub el.
    ([LOCAL, commit()], runs(r101=ev()), (cz.DONE, 101)),
    # Numai commit-ul local: ziua nu e încheiată.
    ([LOCAL], runs(), (cz.RELAUNCH, None)),
    # Raportul schimbărilor eșuat sau marcajul lipsă (un commit de dinaintea marcajului).
    ([commit(raport="nescris")], runs(r101=ev()), (cz.RELAUNCH, None)),
    ([commit(raport=None)], runs(r101=ev()), (cz.RELAUNCH, None)),
    # Arhivarea eșuată sau nereluată încă: se reiau joburile eșuate ale acelei rulări.
    ([commit()], runs(r101=ev(archived=())), (cz.ARCHIVE, 101)),
    # Aceeași rulare, reluată integral: a arhivat alt sha256 decât cel din commit (al încercării care a salvat).
    ([commit()], runs(r101=ev(archived=(SHB,))), (cz.ARCHIVE, 101)),
    # Arhiva salvată, reîncărcată reușit la o încercare ulterioară (Re-run failed jobs), lângă alta.
    ([commit()], runs(r101=ev(archived=(SHB, SHA))), (cz.DONE, 101)),
    # Modul actualizare nu încheie ziua; nici un commit fără mod.
    ([commit(mod="actualizare")], runs(r101=ev()), (cz.RELAUNCH, None)),
    ([commit(mod=None)], runs(r101=ev()), (cz.RELAUNCH, None)),
    # O actualizare de după completa zilei nu o desface.
    ([commit(mod="actualizare", run=202, arhiva=SHB), commit()], runs(r101=ev(), r202=ev(archived=(SHB,))), (cz.DONE, 101)),
    # A doua rulare din zi: o completă arhivată oriunde încheie ziua; altfel se reîncarcă arhiva celei mai noi.
    ([commit(run=202, arhiva=SHB), commit()], runs(r101=ev(), r202=ev(archived=())), (cz.DONE, 101)),
    ([commit(run=202, arhiva=SHB), commit()], runs(r101=ev(archived=()), r202=ev(archived=())), (cz.ARCHIVE, 202)),
    # Rularea numită în commit nu îl confirmă: alt workflow, altă ramură, inexistentă, starea nesalvată.
    ([commit()], runs(r101=ev(path=".github/workflows/publica.yml")), (cz.RELAUNCH, None)),
    ([commit()], runs(r101=ev(branch="ci/proba")), (cz.RELAUNCH, None)),
    ([commit()], runs(), (cz.RELAUNCH, None)),
    ([commit()], runs(r101=ev(saved=False)), (cz.RELAUNCH, None)),
    # O rulare creată înainte de miezul nopții UTC, care a preluat datele după el, nu încheie ziua nouă.
    ([commit()], runs(r101=ev(created="2026-12-02")), (cz.RELAUNCH, None)),
    # Ziua de ieri, alt autor, rulare sau arhivă fără format.
    ([commit(title="Datele din 2026-12-02")], runs(r101=ev()), (cz.RELAUNCH, None)),
    ([commit(email="altcineva@example.invalid")], runs(r101=ev()), (cz.RELAUNCH, None)),
    ([commit(run="abc")], runs(), (cz.RELAUNCH, None)),
    ([commit(arhiva="b" * 63)], runs(r101=ev()), (cz.RELAUNCH, None)),
    ([commit(title=f"Datele din {DAY} (bis)")], runs(r101=ev()), (cz.RELAUNCH, None)),
    ([], runs(), (cz.RELAUNCH, None)),
])
def test_verdict(commits, known, expected):
    assert cz.verdict(DAY, commits, known) == expected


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
    assert jobs["due"]["steps"][0]["with"]["sparse-checkout"] == "scripts/completa_zilei.py"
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
  +%H) echo "$FAKE_HOUR" ;;
  +%H:%M) echo "$FAKE_HOUR:47" ;;
  *) exit 2 ;;
esac
"""


@pytest.mark.parametrize(("event", "scheduled", "mod", "hour", "code", "run"), [
    ("schedule", "", "complet", "11", 0, "false"),
    ("schedule", "", "complet", "11", 10, "false"),  # arhiva de reîncărcat: nu o rulare nouă
    ("schedule", "", "complet", "11", 11, "true"),
    ("schedule", "", "complet", "11", 1, "true"),  # starea nu s-a putut citi: rulează, ca înainte
    ("schedule", "", "complet", "03", 11, "false"),  # programare GitHub înainte de 11:00 UTC
    ("workflow_dispatch", "true", "complet", "03", 0, "false"),  # declanșatorul
    ("workflow_dispatch", "true", "complet", "03", 11, "true"),
    ("workflow_dispatch", "true", "actualizare", "12", 0, "true"),  # actualizarea nu e oprită de due
    ("workflow_dispatch", "false", "complet", "12", 0, "true"),  # o rulare manuală rulează mereu
])
def test_due_step(tmp_path, event, scheduled, mod, hour, code, run):
    step = yaml.safe_load((ROOT / ".github/workflows/daily.yml").read_text())["jobs"]["due"]["steps"][-1]
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "date").write_text(FAKE_DATE)
    (bin_ / "python3").write_text(f'#!/usr/bin/env bash\n[ "$*" = "scripts/completa_zilei.py --day 2026-12-03" ] || exit 99\nexit {code}\n')
    for f in bin_.iterdir():
        f.chmod(0o755)
    out = tmp_path / "out"
    env = {"PATH": f"{bin_}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(out), "EVENT": event, "SCHEDULED": scheduled,
           "MOD": mod, "FAKE_HOUR": hour}
    subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, check=True, capture_output=True)  # noqa: S603, S607
    assert out.read_text() == f"run={run}\n"
