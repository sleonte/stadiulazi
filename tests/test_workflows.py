"""Contractul dintre daily.yml și scripts/ultima_publicare.sh (publica.yml): scriptul caută joburile rulării
zilnice după nume, deci o redenumire într-o parte trebuie să apară și în cealaltă."""

import re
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
