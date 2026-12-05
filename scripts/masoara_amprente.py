"""Câte pagini își schimbă amprenta între două zile de date reale (pipeline/amprenta.py), și de ce.

    uv run python scripts/masoara_amprente.py <commit-data-1> <commit-data-2> [--arata N]

Construiește site-ul (fără Proceduri și fără imagini) din data/processed de pe ramura `data` la fiecare dintre cele
două commit-uri, cu codul din arborele de lucru, și compară amprentele. Pentru primele N pagini schimbate arată
bucățile de amprentă care diferă: o schimbare care nu e de conținut (o dată de preluare, o numărătoare față de azi)
înseamnă un marcaj `data-volatil` lipsă. Nu folosește rețeaua. Scrie numai în directoare temporare.
"""

import argparse
import difflib
import glob
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from collections import Counter
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline import amprenta, build, content, run  # noqa: E402
from pipeline.models import DirectiveReport, RegulationReport  # noqa: E402


def _build(commit: str, out: Path) -> tuple[dict, float]:
    data = out / "data"
    raw = subprocess.run(["git", "archive", commit, "data/processed"], cwd=ROOT, capture_output=True, check=True).stdout  # noqa: S603, S607
    with tarfile.open(fileobj=BytesIO(raw)) as tar:
        tar.extractall(data, filter="data")
    processed = data / "data" / "processed"
    reports = [DirectiveReport.model_validate_json(Path(p).read_text()) for p in sorted(glob.glob(str(processed / "3*.json")))]
    regs = [RegulationReport.model_validate_json(Path(p).read_text()) for p in sorted(glob.glob(str(processed / "regulations" / "*.json")))]
    glossary = content.load_glossary(run.CONTENT / "glossary.yaml")
    sanctions = content.load_sanctions(run.CONTENT / "sanctiuni.yaml")
    build.SITE = out / "site"
    started = time.monotonic()
    site = build.build_site(reports, glossary, {}, sanctions, None, regs, None, None)
    took = time.monotonic() - started
    fp = json.loads((site / "indexare-amprente.json").read_text())["pagini"]
    return {u: (e["h"], site) for u, e in fp.items()}, took


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("inainte")
    p.add_argument("dupa")
    p.add_argument("--arata", type=int, default=10)
    p.add_argument("--motive", type=int, default=40)
    p.add_argument("--tip", default="", help="arată doar paginile acestui tip (de ex. regulament)")
    p.add_argument("--pastreaza", type=Path, help="păstrează cele două site-uri construite în acest dosar")
    a = p.parse_args()
    if a.pastreaza:
        a.pastreaza.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=a.pastreaza, delete=not a.pastreaza) as t1, \
            tempfile.TemporaryDirectory(dir=a.pastreaza, delete=not a.pastreaza) as t2:
        before, took1 = _build(a.inainte, Path(t1))
        after, took2 = _build(a.dupa, Path(t2))
        print(f"construire: {took1:.0f} s și {took2:.0f} s (cu amprentele)")
        changed = sorted(u for u in after if u not in before or before[u][0] != after[u][0])
        kinds = Counter(u.removeprefix(build.SITE_URL + "/").split("/", 1)[0] or "(acasă)" for u in changed)
        print(f"{len(changed)} din {len(after)} pagini și-au schimbat amprenta; pe tipuri: {dict(kinds)}")
        new, gone = [u for u in after if u not in before], [u for u in before if u not in after]
        print(f"dintre ele, pagini noi: {len(new)}; în plus, dispărute (anunțate și ele la IndexNow): {len(gone)}")
        for url in gone[: a.arata]:
            print(f"   dispărută: {url}")
        # Motivele, pe toate paginile schimbate: liniile diferite, cu cifrele înlocuite, numărate.
        reasons: Counter = Counter()
        for url in changed:
            if url not in before:
                continue
            parts = []
            for site in (before[url][1], after[url][1]):
                page = site / url.removeprefix(build.SITE_URL + "/") / "index.html"
                parts.append(amprenta.parts(page.read_text(), site, build.SITE_URL)[0])
            for line in difflib.unified_diff(parts[0], parts[1], lineterm="", n=0):
                if line[:1] in "+-" and not line.startswith(("+++", "---")):
                    reasons[re.sub(r"\d", "9", line)[:160]] += 1
        print("\nmotive (cifrele înlocuite cu 9):")
        for line, n in reasons.most_common(a.motive):
            print(f"{n:6} {line}")
        shown = [u for u in changed if not a.tip or u.removeprefix(build.SITE_URL + "/").startswith(a.tip + "/")]
        for url in shown[: a.arata]:
            print(f"\n== {url}")
            if url not in before:
                print("   (pagină nouă)")
                continue
            parts = []
            for site, _ in ((before[url][1], 0), (after[url][1], 1)):
                page = site / url.removeprefix(build.SITE_URL + "/") / "index.html"
                parts.append(amprenta.parts(page.read_text(), site, build.SITE_URL)[0])
            for line in list(difflib.unified_diff(parts[0], parts[1], lineterm="", n=0))[2:14]:
                print("  ", line[:220])
    return 0


if __name__ == "__main__":
    sys.exit(main())
