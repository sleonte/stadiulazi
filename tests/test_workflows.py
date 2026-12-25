"""publica.yml, daily.yml și scripts/ultima_publicare.sh: ce citește publica.yml de la rularea zilnică
(versiune.json pe site, commit-ul stării marcat cu rularea) și scriptul, cu `gh` și `curl` simulate."""

import json
import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def test_daily_writes_what_publica_reads():
    daily = (ROOT / ".github/workflows/daily.yml").read_text()
    assert "site/versiune.json" in daily
    assert '"Arhiva: $ARHIVA"' in daily and "--allow-empty" in daily
    jobs = yaml.safe_load(daily)["jobs"]
    assert jobs["deploy"]["concurrency"] == {"group": "pages", "queue": "max"}
    assert "publica.yml/dispatches" in jobs["republish"]["steps"][0]["run"]
    # scripts/ultima_publicare.sh zilnic caută jobul de publicare după nume
    assert jobs["deploy"]["name"] == "Publică site-ul"
    assert '.name == "Publică site-ul"' in (ROOT / "scripts/ultima_publicare.sh").read_text()


def test_publica_deploys_only_from_main():
    publica = yaml.safe_load((ROOT / ".github/workflows/publica.yml").read_text())
    deploy = publica["jobs"]["deploy"]
    assert "refs/heads/main" in deploy["if"] and "pull_request" in deploy["if"]
    secrets = [j for j, job in publica["jobs"].items() if "secrets." in yaml.safe_dump(job)]
    assert secrets == ["deploy"]
    assert deploy["concurrency"] == {"group": "pages", "queue": "max"}
    assert "github.run_id" in publica["concurrency"]["group"]  # pe main, nicio rulare nu o anulează pe alta


def test_secrets_only_in_production_environment():
    # Orice job care citește un secret rulează în mediul `production`, numai pe main.
    for name in ("daily.yml", "publica.yml"):
        workflow = yaml.safe_load((ROOT / ".github/workflows" / name).read_text())
        for job_id, job in workflow["jobs"].items():
            if "secrets." in yaml.safe_dump(job):
                assert job.get("environment") == "production", (name, job_id)
                assert "refs/heads/main" in job["if"], (name, job_id)


# scripts/ultima_publicare.sh cu `gh` și `curl` simulate: fiecare cerere este căutată într-o listă de (regex,
# răspuns); răspunsul None înseamnă o eroare. --jq se aplică cu jq, ca la gh.
FAKE = r'''#!/usr/bin/env python3
import json, os, re, subprocess, sys
args = sys.argv[1:]
if os.path.basename(sys.argv[0]) == "gh":
    assert args[0] == "api", args
    endpoint, jq = args[1], args[args.index("--jq") + 1] if "--jq" in args else "."
else:
    endpoint, jq = args[-1], "."
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(endpoint + "\n")
for pattern, body in json.loads(open(os.environ["FAKE_ROUTES"]).read()):
    if re.search(pattern, endpoint):
        if body is None:
            sys.exit(22)
        out = subprocess.run(["jq", "-r", jq], input=json.dumps(body), capture_output=True, text=True, check=True)
        sys.stdout.write(out.stdout)
        sys.exit(0)
sys.exit(f"cerere neașteptată: {endpoint}")
'''

SHA, OLD = "a" * 40, "b" * 40
RAW, RAW2 = "1" * 64, "2" * 64
SITE = "https://site.test"


def _run_script(tmp_path, routes, *args):
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    for name in ("gh", "curl"):
        (bin_ / name).write_text(FAKE)
        (bin_ / name).chmod(0o755)
    (tmp_path / "routes.json").write_text(json.dumps(routes))
    env = os.environ | {
        "PATH": f"{bin_}:{os.environ['PATH']}", "GH_REPO": "o/r", "SITE": SITE, "RETRY_SECONDS": "0",
        "FAKE_LOG": str(tmp_path / "calls.log"), "FAKE_ROUTES": str(tmp_path / "routes.json"),
    }
    script = ROOT / "scripts/ultima_publicare.sh"
    return subprocess.run([script, *args], env=env, capture_output=True, text=True)  # noqa: S603 - scriptul din repo


def _commit(sha, raw):
    return {"sha": sha, "commit": {"message": f"Datele din 2026-12-02\n\nRularea: 7\nArhiva: {raw}"}}


def test_published_version_comes_from_the_site(tmp_path):
    version = {"rulare_date": 7, "arhiva": RAW, "cod": SHA, "publicare": "daily", "rulare": 7}
    r = _run_script(tmp_path, [[r"/versiune\.json\?t=", version]], "publicat")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["rulare_date=7", f"arhiva={RAW}", f"cod={SHA}"]


def test_site_without_a_valid_version_stops(tmp_path):
    good = {"rulare_date": 7, "arhiva": RAW, "cod": SHA}
    for body in (None, {"cod": SHA}, good | {"rulare_date": "7; rm"}, good | {"cod": "x"}, good | {"arhiva": "1"}):
        r = _run_script(tmp_path, [[r"versiune", body]], "publicat")
        assert r.returncode != 0 and "arhiva=" not in r.stdout, body


def test_state_is_the_commit_marked_with_the_archive(tmp_path):
    commits = [_commit(OLD, RAW2), {"sha": "c" * 40, "commit": {"message": "Datele din 2026-12-02"}},
               _commit(SHA, RAW), _commit("d" * 40, RAW)]
    r = _run_script(tmp_path, [[r"/commits\?sha=data&per_page=100&page=1$", commits]], "stare", RAW)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == [f"state={SHA}"]


def test_state_on_a_later_page(tmp_path):
    filler = [{"sha": "e" * 40, "commit": {"message": "Datele din 2026-12-01"}}] * 100
    routes = [[r"page=1$", filler], [r"page=2$", [_commit(SHA, RAW)]]]
    r = _run_script(tmp_path, routes, "stare", RAW)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == [f"state={SHA}"]


def test_missing_state_or_api_error_stops(tmp_path):
    r = _run_script(tmp_path, [[r"/commits", [_commit(OLD, RAW2)]]], "stare", RAW)
    assert r.returncode == 1 and f"Arhiva: {RAW}" in r.stderr
    r = _run_script(tmp_path, [[r".", None]], "stare", RAW)
    assert r.returncode != 0 and "state=" not in r.stdout


def test_latest_saved_archive(tmp_path):
    commits = [{"sha": "f" * 40, "commit": {"message": "Datele din 2026-12-03\n\nPortalul legislativ"}},
               _commit(SHA, RAW2), _commit(OLD, RAW)]
    r = _run_script(tmp_path, [[r"/commits\?sha=data", commits]], "salvat")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == [f"salvat={RAW2}"]


def test_deploy_paths_regex_matches_the_trigger_paths():
    publica = yaml.safe_load((ROOT / ".github/workflows/publica.yml").read_text())
    on = publica[True]  # YAML 1.1 citește cheia `on` ca True
    assert on["push"]["paths"] == on["pull_request"]["paths"]
    step = next(s for s in publica["jobs"]["deploy"]["steps"] if s.get("id") == "latest")
    regex = re.compile(step["env"]["PATHS"])
    for glob in on["push"]["paths"]:
        assert regex.search(glob.replace("**", "a/b.html")), glob
    for other in ("README.md", "docs/operare.md", "tests/test_pipeline.py", "templatesx/a.html", ".github/workflows/daily.yml"):
        assert not regex.search(other), other


def _deploy_job(completed, conclusion, name="Publică site-ul"):
    return {"name": name, "status": "completed", "conclusion": conclusion, "completed_at": completed}


def test_latest_daily_deploy_by_completion_time(tmp_path):
    runs = {"workflow_runs": [{"id": 9}, {"id": 8}, {"id": 7}]}
    routes = [
        [r"/workflows/daily\.yml/runs\?branch=main", runs],
        [r"/runs/9/jobs", {"jobs": [_deploy_job(None, "skipped")]}],
        # rularea 8 a fost repornită după rularea 7, deci publicarea ei e cea mai recentă
        [r"/runs/8/jobs", {"jobs": [_deploy_job("2026-12-02T12:30:00Z", "failure"),
                                    _deploy_job("2026-12-02T12:40:00Z", "success", "Preia, validează, construiește")]}],
        [r"/runs/7/jobs", {"jobs": [_deploy_job("2026-12-02T12:10:00Z", "success")]}],
    ]
    r = _run_script(tmp_path, routes, "zilnic")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["zilnic=failure"]
    routes[2] = [r"/runs/8/jobs", {"jobs": [_deploy_job("2026-12-02T11:30:00Z", "failure")]}]
    r = _run_script(tmp_path, routes, "zilnic")
    assert r.stdout.split() == ["zilnic=success"]


def test_no_daily_deploy_stops(tmp_path):
    routes = [[r"/runs\?", {"workflow_runs": [{"id": 9}]}], [r"/runs/9/jobs", {"jobs": []}]]
    r = _run_script(tmp_path, routes, "zilnic")
    assert r.returncode == 1 and "zilnic=" not in r.stdout


def test_newer_changes_count_renames_and_truncated_lists():
    publica = yaml.safe_load((ROOT / ".github/workflows/publica.yml").read_text())
    step = next(s for s in publica["jobs"]["deploy"]["steps"] if s.get("id") == "latest")
    expr = re.search(r"--jq \\\n\s+'([^']+)'", step["run"]).group(1)

    def newer(files):
        env = os.environ | {"PATHS": step["env"]["PATHS"]}
        out = subprocess.run(["jq", expr], input=json.dumps({"files": files}), env=env,  # noqa: S603, S607
                             capture_output=True, text=True, check=True)
        return int(out.stdout)

    assert newer([{"filename": "docs/vechi.html", "previous_filename": "templates/vechi.html"}]) == 1
    assert newer([{"filename": "README.md"}, {"filename": "docs/a.md"}]) == 0
    assert newer([{"filename": "templates/a.html"}]) == 1
    assert newer([{"filename": f"docs/{i}.md"} for i in range(300)]) == 1


def test_previous_archive_comes_with_its_run(tmp_path):
    routes = [[r"commits\?sha=data", [{"sha": OLD, "commit": {"message": "altceva"}}, _commit(SHA, RAW), _commit(OLD, RAW2)]]]
    r = _run_script(tmp_path, routes, "anterior")
    assert r.returncode == 0 and r.stdout.split() == ["rulare=7", f"arhiva={RAW}"], r.stderr
    unnamed = {"sha": SHA, "commit": {"message": f"Datele\n\nArhiva: {RAW}"}}
    assert _run_script(tmp_path, [[r"commits\?sha=data", [unnamed]]], "anterior").returncode == 1
