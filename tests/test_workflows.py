"""publica.yml și scripts/ultima_publicare.sh: contractul cu daily.yml (scriptul caută joburile rulării zilnice
după nume, deci o redenumire într-o parte trebuie să apară și în cealaltă) și alegerea rulării publicate, cu un
`gh` simulat."""

import json
import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def test_job_names_used_by_publica_exist_in_daily():
    daily = yaml.safe_load((ROOT / ".github/workflows/daily.yml").read_text())
    names = {job.get("name") for job in daily["jobs"].values()}
    script = (ROOT / "scripts/ultima_publicare.sh").read_text()
    wanted = dict(re.findall(r'^(DEPLOY_JOB|SAVE_JOB)="([^"]+)"$', script, re.M))
    assert set(wanted) == {"DEPLOY_JOB", "SAVE_JOB"}
    assert wanted["DEPLOY_JOB"] == daily["jobs"]["deploy"]["name"]
    assert wanted["SAVE_JOB"] == daily["jobs"]["save-state"]["name"]
    assert set(wanted.values()) <= names


def test_publica_deploys_only_from_main():
    publica = yaml.safe_load((ROOT / ".github/workflows/publica.yml").read_text())
    deploy = publica["jobs"]["deploy"]
    assert "refs/heads/main" in deploy["if"] and "pull_request" in deploy["if"]
    secrets = [j for j, job in publica["jobs"].items() if "secrets." in yaml.safe_dump(job)]
    assert secrets == ["deploy"]


# scripts/ultima_publicare.sh cu un `gh` simulat: fiecare cerere este căutată într-o listă de (regex, răspuns);
# răspunsul None înseamnă o eroare a API-ului. --jq se aplică cu jq, ca gh.
FAKE_GH = r'''#!/usr/bin/env python3
import json, os, re, subprocess, sys
args = sys.argv[1:]
assert args[0] == "api", args
endpoint, jq = args[1], args[args.index("--jq") + 1] if "--jq" in args else "."
with open(os.environ["FAKE_GH"], "a") as log:
    log.write(endpoint + "\n")
for pattern, body in json.loads(open(os.environ["FAKE_GH_ROUTES"]).read()):
    if re.search(pattern, endpoint):
        if body is None:
            sys.exit(1)
        out = subprocess.run(["jq", "-r", jq], input=json.dumps(body), capture_output=True, text=True, check=True)
        sys.stdout.write(out.stdout)
        sys.exit(0)
sys.exit(f"cerere neașteptată: {endpoint}")
'''

DEPLOY, SAVE = "Publică site-ul", "Salvează starea pe ramura data"
SHA = "a" * 40


def _job(id_, name, done, conclusion="success"):
    return {"id": id_, "name": name, "conclusion": conclusion, "completed_at": done}


def _run_script(tmp_path, mode, routes):
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    (bin_ / "gh").write_text(FAKE_GH)
    (bin_ / "gh").chmod(0o755)
    (tmp_path / "routes.json").write_text(json.dumps(routes))
    env = os.environ | {
        "PATH": f"{bin_}:{os.environ['PATH']}", "GH_REPO": "o/r", "RETRY_SECONDS": "0", "WAIT_MINUTES": "0",
        "FAKE_GH": str(tmp_path / "calls.log"), "FAKE_GH_ROUTES": str(tmp_path / "routes.json"),
    }
    script = ROOT / "scripts/ultima_publicare.sh"
    return subprocess.run([script, mode], env=env, capture_output=True, text=True)  # noqa: S603 - scriptul din repo


def _routes(runs, jobs, idle=True, state=SHA, raw=1):
    routes = [
        [r"runs\?status=", {"total_count": 0 if idle else 1}],
        [r"daily\.yml/runs\?branch=main", {"workflow_runs": [{"id": i, "run_attempt": a, "status": "completed"} for i, a in runs]}],
        [r"daily\.yml/runs\?per_page", {"workflow_runs": [{"status": "completed"}]}],
        [r"/artifacts\?name=raw", {"artifacts": [{"expired": False}] * raw}],
        [r"/commits\?sha=data", [{"sha": state, "author": {"login": "github-actions[bot]"}}]],
    ]
    routes += [[rf"/runs/{i}/jobs", {"jobs": js}] for i, js in jobs.items()]
    return routes


def test_newest_run_that_published(tmp_path):
    jobs = {3: [_job(30, DEPLOY, "2026-12-03T12:00:00Z", "skipped")],
            2: [_job(20, DEPLOY, "2026-12-02T12:00:00Z"), _job(21, SAVE, "2026-12-02T12:01:00Z")],
            1: [_job(10, DEPLOY, "2026-12-01T12:00:00Z")]}
    r = _run_script(tmp_path, "arhiva", _routes([(3, 1), (2, 1), (1, 1)], jobs))
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["run=2", "deploy_job=20", f"state={SHA}"]
    # rularea 1 nu a fost repornită, deci nu poate fi publicat după 2: nu se mai întreabă
    assert "/runs/1/jobs" not in (tmp_path / "calls.log").read_text()


def test_old_run_restarted_after_a_newer_one(tmp_path):
    jobs = {2: [_job(20, DEPLOY, "2026-12-02T12:00:00Z")],
            1: [_job(11, DEPLOY, "2026-12-02T15:00:00Z")]}  # a doua încercare a rulării 1, după 2
    r = _run_script(tmp_path, "alege", _routes([(2, 1), (1, 2)], jobs))
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["run=1", "deploy_job=11"]


def test_state_not_saved_or_raw_expired(tmp_path):
    jobs = {2: [_job(20, DEPLOY, "2026-12-02T12:00:00Z"), _job(21, SAVE, "2026-12-02T12:01:00Z", "failure")]}
    r = _run_script(tmp_path, "arhiva", _routes([(2, 1)], jobs))
    assert r.returncode == 1 and "nu s-a salvat" in r.stderr
    jobs[2][1]["conclusion"] = "success"
    r = _run_script(tmp_path, "arhiva", _routes([(2, 1)], jobs, raw=0))
    assert r.returncode == 1 and "a expirat" in r.stderr


def test_api_error_stops_instead_of_assuming_idle(tmp_path):
    routes = [[r"daily\.yml/runs", None]]
    r = _run_script(tmp_path, "asteapta", routes)
    assert r.returncode != 0
    r = _run_script(tmp_path, "alege", routes)
    assert r.returncode != 0 and "run=" not in r.stdout


def test_waits_while_a_daily_run_is_active(tmp_path):
    r = _run_script(tmp_path, "asteapta", _routes([], {}, idle=False))
    assert r.returncode == 1 and "încă nu s-a terminat" in r.stderr
    r = _run_script(tmp_path, "asteapta", _routes([], {}))
    assert r.returncode == 0, r.stderr
