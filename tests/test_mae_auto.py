"""Descoperirea, evidența, revalidarea și verificările edițiilor MAE (pipeline/mae_auto.py), fără rețea.

Pagina și PDF-urile sunt simulate: `get` întoarce conținutul din dicționare, iar textul primei pagini a fiecărui
„PDF” e dat de `text_of`, după conținut."""

import argparse
import json
import multiprocessing
import os
import re
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pytest
import yaml

from pipeline import mae, mae_auto
from pipeline.models import Source, Stage

ROOT = Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 3)
BASE = "https://www.mae.ro/sites/default/files/file/"


def update_ledger(path: Path, changes: dict[str, dict]) -> None:
    """Pune intrările din `changes` în evidență, prin `modify_ledger` (sub lacăt). Un câmp cu valoarea None se
    șterge din intrare. Doar testele scriu așa evidența; scriptul o schimbă prin `modify_ledger` și `replace_entry`."""
    def merge(entries: dict[str, dict]) -> bool:
        for url, entry in changes.items():
            merged = {**entries.get(url, {}), **entry}
            entries[url] = {k: v for k, v in merged.items() if v is not None}
        return True

    mae_auto.modify_ledger(path, merge)

# Numele de fișiere de pe pagina reală nu urmează niciun tipar; legăturile sunt absolute sau relative.
PAGE = f"""<html><body>
<a href="{BASE}2026_files/pdf/raport_reprez_30_septembrie_anexa_2.pdf">Anexa 2, septembrie</a>
<a href="/sites/default/files/file/2026_files/pdf/2._09.30_raport_transpunere_site_-_cu_termen_împlinit.pdf">raport 2</a>
<a href="/sites/default/files/file/2026_files/pdf/3._09.30_raport_transpunere_site_-_termen_2026-2028.pdf">raport 3</a>
<a href="{BASE}2025_files/pdf/rap._reprez._31_martie_2025_-_anexa_nr._2.pdf">anexa 2025</a>
<a href="{BASE}2025_files/pdf/rap._reprez._31_martie_2025_-_anexa_nr._2.pdf">aceeași, din nou</a>
<a href="/sites/default/files/file/2026.11.12_rap_oct_ANEXA_2.pdf">octombrie</a>
<a href="/sites/default/files/file/2026_files/pdf/scanare_anexa_2_noiembrie.pdf">scanată</a>
<a href="http://www.mae.ro/sites/default/files/file/pdf/email_policy_mae.pdf">politica</a>
<a href="https://altundeva.ro/x.pdf">altundeva</a>
<a href="/node/1">pagină</a>
</body></html>"""

SEPT = f"{BASE}2026_files/pdf/raport_reprez_30_septembrie_anexa_2.pdf"
OCT = "https://www.mae.ro/sites/default/files/file/2026.11.12_rap_oct_ANEXA_2.pdf"
R2 = f"{BASE}2026_files/pdf/2._09.30_raport_transpunere_site_-_cu_termen_împlinit.pdf"
R3 = f"{BASE}2026_files/pdf/3._09.30_raport_transpunere_site_-_termen_2026-2028.pdf"
OLD = f"{BASE}2025_files/pdf/rap._reprez._31_martie_2025_-_anexa_nr._2.pdf"
SCAN = f"{BASE}2026_files/pdf/scanare_anexa_2_noiembrie.pdf"
POLICY = "http://www.mae.ro/sites/default/files/file/pdf/email_policy_mae.pdf"


def title(day: str) -> str:
    return f"Anexa nr. 2 la Raportul privind reprezentarea – {day} 39 acțiuni în constatarea neîndeplinirii obligațiilor"


PDFS = {SEPT: b"%PDF-septembrie", OCT: b"%PDF-octombrie", R2: b"%PDF-raport 2", R3: b"%PDF-raport 3",
        OLD: b"%PDF-anexa 2025", SCAN: b"%PDF-scanare"}
TEXTS = {b"%PDF-septembrie": title("30 septembrie 2026"), b"%PDF-octombrie": title("31 octombrie 2026"),
         b"%PDF-raport 2": "Raport privind stadiul transpunerii – cu termen împlinit",
         b"%PDF-raport 3": "Raport termen 2026-2028", b"%PDF-anexa 2025": title("31 martie 2025"), b"%PDF-scanare": ""}


class Site:
    def __init__(self, pdfs=None, page=PAGE):
        self.pdfs, self.page, self.asked = dict(pdfs or PDFS), page, []

    def get(self, url, headers):
        self.asked.append((url, headers))
        if url == mae.PAGE:
            return 200, {}, self.page.encode()
        if url in self.pdfs:
            return 200, {"etag": '"e1"'}, self.pdfs[url]
        return 404, {}, b""


def text_of(path: Path) -> str:
    """Titlul după conținut; o variantă („%PDF-octombrie, schimbat”) are titlul PDF-ului din care provine."""
    body = path.read_bytes()
    if body in TEXTS:
        return TEXTS[body]
    return TEXTS[max((k for k in TEXTS if body.startswith(k)), key=len)]


@pytest.fixture(autouse=True)
def _pdf_text(monkeypatch):
    monkeypatch.setattr(mae_auto, "first_page_text", text_of)  # revalidarea citește din nou un PDF schimbat


def edition(day=date(2026, 9, 30), url=SEPT, body=b"%PDF-septembrie", checked=date(2026, 11, 11)):
    import hashlib
    row = mae.MaeRow(row=1, case="INFR(2026)0001", directive="2023/2225", celex="32023L2225",
                     stage_ro="Etapa I", stage=Stage.formal_notice, claim="Transpunere totală")
    return mae.MaeEdition(edition=day, title="Anexa nr. 2", declared=1, sha256=hashlib.sha256(body).hexdigest(),
                          source=Source(label="MAE", url=url, retrieved=date(2026, 11, 11)), checked=checked, rows=[row])


def setup(tmp_path, editions=None):
    content, raw = tmp_path / "content", tmp_path / "raw"
    content.mkdir()
    for e in editions if editions is not None else [edition()]:
        mae_auto.write(e, content / f"{e.edition}.yaml")
    return content, raw, raw / "vazute.json"


def test_links_keep_only_https_pdfs_on_mae_once_each():
    bad = '<a href="https://[www.mae.ro/a.pdf">x</a><a href="https://www.mae.ro:99999/b.pdf">y</a>'
    assert mae_auto.links(bad + PAGE) == mae_auto.links(PAGE)  # o legătură malformată nu oprește pagina
    got = mae_auto.links(PAGE)
    assert got == [SEPT, R2, R3, OLD, OCT, SCAN]  # fără http, fără alt site, fără pagini, fără dubluri
    assert mae_auto.same_url("https://www.mae.ro/a/%C3%AEmplinit.pdf") == "https://www.mae.ro/a/împlinit.pdf"


def test_discovery_downloads_each_new_address_once_and_keeps_only_the_annex(tmp_path):
    content, raw, ledger = setup(tmp_path)
    site = Site()
    found, lines, complete = mae_auto.discover(site.get, content, raw, ledger, TODAY, text_of)
    assert complete and [(f.edition, f.url) for f in found] == [(date(2026, 10, 31), OCT)]
    sha = edition(body=b"%PDF-octombrie").sha256
    assert found[0].pdf == (raw / f"2026-10-31-{sha}.pdf").resolve() and found[0].pdf.read_bytes() == b"%PDF-octombrie"
    entries = mae_auto.read_ledger(ledger)
    assert SEPT not in entries  # adresa edițiilor importate nu se descarcă
    assert {u: e["stare"] for u, e in entries.items()} == {
        R2: "respins", R3: "respins", OLD: "respins", OCT: "anexa", SCAN: "neparsabil"}
    assert "înaintea intervalului urmărit (2026-01-01)" not in entries[OLD]["motiv"]  # prima ediție: 30.09
    assert "înaintea intervalului urmărit (2026-09-30)" in entries[OLD]["motiv"]
    assert sorted(p.name for p in raw.glob("*.pdf")) == [f"2026-10-31-{sha}.pdf"]  # rapoartele nu rămân
    assert entries[R2]["titlu"].startswith("Raport privind stadiul")  # titlul citit rămâne și la o respingere
    assert any("neparsabil" in line and SCAN in line for line in lines)
    # A doua descoperire: numai pagina; candidatul neimportat rămâne de importat.
    site.asked.clear()
    found, _, _ = mae_auto.discover(site.get, content, raw, ledger, TODAY, text_of)
    assert [u for u, _ in site.asked] == [mae.PAGE] and [f.url for f in found] == [OCT]
    # După import, nu mai e candidat.
    imported = edition(date(2026, 10, 31), OCT, b"%PDF-octombrie")
    mae_auto.write(imported, content / "2026-10-31.yaml")
    assert mae_auto.discover(site.get, content, raw, ledger, TODAY, text_of)[0] == []


def test_the_window_starts_last_year_but_not_before_the_first_import():
    assert mae_auto.window(TODAY, []) == date(2025, 1, 1)
    assert mae_auto.window(TODAY, [edition(date(2024, 5, 31)), edition()]) == date(2025, 1, 1)
    assert mae_auto.window(TODAY, [edition(date(2026, 1, 31)), edition()]) == date(2026, 1, 31)


def test_a_new_address_for_an_imported_edition_is_a_revision_or_a_copy(tmp_path):
    content, raw, ledger = setup(tmp_path)
    moved = "https://www.mae.ro/sites/default/files/file/septembrie_corectat_anexa_2.pdf"
    copy = "https://www.mae.ro/sites/default/files/file/septembrie_copie_anexa_2.pdf"
    page = f'<a href="{moved}">x</a><a href="{copy}">y</a>'
    TEXTS[b"%PDF-septembrie, corectat"] = title("30 septembrie 2026")
    try:
        site = Site({moved: b"%PDF-septembrie, corectat", copy: b"%PDF-septembrie"}, page)
        found, lines, _ = mae_auto.discover(site.get, content, raw, ledger, TODAY, text_of)
        assert found == []  # nimic de importat automat
        entries = mae_auto.read_ledger(ledger)
        assert entries[moved]["stare"] == "revizie" and entries[copy]["stare"] == "copie"
        kept = raw / entries[moved]["fisier"]
        assert kept.parent.name == "revizii" and kept.read_bytes() == b"%PDF-septembrie, corectat"
        assert any("revizie" in line for line in lines)
        since = date(2026, 1, 1)
        assert mae_auto.open_revisions(content, ledger, {}, since) == {date(2026, 9, 30): {entries[moved]["sha256"]}}
        # Copia e o adresă a ediției: revalidată săptămânal, deci o corectură pusă numai acolo se vede.
        update_ledger(ledger, {moved: {"ignorate": [entries[moved]["sha256"]]}})
        assert mae_auto.open_revisions(content, ledger, {}, since) == {}
        site.pdfs[copy] = b"%PDF-septembrie, numai la copie"
        lines, *_ = mae_auto.revalidate(site.get, content, raw, ledger, date(2026, 12, 11))
        assert any(f"REVIZIE la aceeași adresă ({copy})" in line for line in lines)
        only = edition(body=b"%PDF-septembrie, numai la copie").sha256
        assert mae_auto.open_revisions(content, ledger, {}, since) == {date(2026, 9, 30): {only}}
        assert mae_auto.read_ledger(ledger)[copy]["stare"] == "revizie"
    finally:
        del TEXTS[b"%PDF-septembrie, corectat"]


def test_discovery_stops_at_the_deadline_and_says_so(tmp_path):
    content, raw, ledger = setup(tmp_path)
    found, _, complete = mae_auto.discover(Site().get, content, raw, ledger, TODAY, text_of, deadline=0)
    assert not complete and found == [] and mae_auto.read_ledger(ledger) == {}


def _write_many(args):
    ledger, prefix = args
    for i in range(40):
        update_ledger(Path(ledger), {f"{prefix}{i}": {"stare": "respins"}})


def test_two_concurrent_ledger_writers_lose_nothing(tmp_path):
    ledger = tmp_path / "vazute.json"
    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(2) as pool:
        pool.map(_write_many, [(str(ledger), "a"), (str(ledger), "b")])
    entries = mae_auto.read_ledger(ledger)
    assert len(entries) == 80 and not list(tmp_path.glob("*.tmp"))


def test_ledger_update_merges_into_an_entry(tmp_path):
    ledger = tmp_path / "vazute.json"
    update_ledger(ledger, {SEPT: {"sha256": "x", "etag": '"e1"'}})
    update_ledger(ledger, {SEPT: {"revalidat": "2026-12-03"}})
    assert mae_auto.read_ledger(ledger)[SEPT] == {"sha256": "x", "etag": '"e1"', "revalidat": "2026-12-03"}


def test_weekly_revalidation_keeps_a_revision_apart_and_imports_nothing(tmp_path):
    content, raw, ledger = setup(tmp_path)
    original = (content / "2026-09-30.yaml").read_text()
    site = Site({SEPT: b"%PDF-septembrie"})
    assert mae_auto.revalidate(site.get, content, raw, ledger, TODAY)[:2] == ([], set())
    assert mae_auto.read_ledger(ledger)[SEPT]["etag"] == '"e1"'
    site.asked.clear()
    assert mae_auto.revalidate(site.get, content, raw, ledger, date(2026, 12, 5))[:2] == ([], set())
    assert site.asked == []  # revalidată acum două zile: nu se întreabă din nou
    site.pdfs[SEPT] = b"%PDF-septembrie, revizuit"
    lines, *_ = mae_auto.revalidate(site.get, content, raw, ledger, date(2026, 12, 11))
    assert site.asked[-1][1] == {"If-None-Match": '"e1"'}  # validatorul trimis
    assert len(lines) == 1 and "REVIZIE la aceeași adresă" in lines[0]
    assert [p.read_bytes() for p in (raw / "revizii").iterdir()] == [b"%PDF-septembrie, revizuit"]
    assert (content / "2026-09-30.yaml").read_text() == original  # ediția importată rămâne neatinsă

    def not_modified(url, headers):
        return 304, {}, b""

    assert mae_auto.revalidate(not_modified, content, raw, ledger, date(2026, 12, 30))[:2] == ([], set())


def _state(tmp_path, day=date(2026, 12, 2)):
    return mae_auto.State(tmp_path / "processed", day, 47170610946, "a" * 64, "c" * 40)


def test_c_runs_only_after_a_and_b_and_the_proof_is_written_only_when_all_pass(tmp_path, monkeypatch):
    e = edition(checked=None)
    calls = []

    def c(ed, pdf, out, dpi, jobs):
        calls.append(ed.edition)
        return mae.TranscriptionCheck(passed=True, reviewers=["fable", "astra"]), ["trecute 1/1"], ["trecute 1/1"]

    a_ok = (mae.RegisterCheck(passed=True, register_day=date(2026, 12, 2)), [], [])
    monkeypatch.setattr(mae_auto, "check_a", lambda ed, st: a_ok)
    monkeypatch.setattr(mae_auto, "check_b", lambda ed, pdf: (mae.ReadingCheck(passed=False), ["rândul 1, claim"],
                                                              ["rândul 1, claim"]))
    out, proof = mae_auto.verify(e, Path("x.pdf"), _state(tmp_path), tmp_path, TODAY, c=c)
    assert calls == [] and out.auto_checked is None and not proof["c"]["trecut"]
    monkeypatch.setattr(mae_auto, "check_b", lambda ed, pdf: (mae.ReadingCheck(passed=True), [], []))
    out, proof = mae_auto.verify(e, Path("x.pdf"), _state(tmp_path), tmp_path, TODAY, c=c)
    assert calls == [e.edition] and out.auto_checked == TODAY and mae.verification(out) == "auto"
    assert "Draft" not in mae_auto.pr_text(out, proof, _state(tmp_path))

    def broken(*_):
        raise RuntimeError("codex lipsește")

    out, proof = mae_auto.verify(e, Path("x.pdf"), _state(tmp_path), tmp_path, TODAY, c=broken)
    assert out.auto_checked is None and "codex lipsește" in proof["c"]["linii"][0]
    text = mae_auto.pr_text(out, proof, _state(tmp_path))
    assert "Draft: ediția NU e verificată" in text and f"SHA-256: {e.sha256}" in text


def test_a_needs_the_published_state_to_be_no_older_than_the_edition(tmp_path):
    (tmp_path / "processed").mkdir()
    e = edition(checked=None)
    reg, lines, _ = mae_auto.check_a(e, _state(tmp_path, date(2026, 9, 29)))
    assert not reg.passed and "neîncheiată: starea publicată are procedurile din 2026-09-29" in lines[0]
    reg, lines, _ = mae_auto.check_a(e, _state(tmp_path))
    assert not reg.passed and "nu este printre procedurile" in lines[0]  # registrul gol: cauza nu e găsită
    report = {"retrieved": "2026-12-02", "statuses": [{"cases": [
        {"number": "INFR(2026)0001", "country": "RO", "decisions": [{"date": "2026-07-14", "stage": "formal_notice"}]}]}]}
    page = tmp_path / "processed" / "32023L2225.json"
    page.write_text(json.dumps(report))
    reg, lines, _ = mae_auto.check_a(e, _state(tmp_path))
    assert reg.passed and lines == [] and reg.data_commit == "c" * 40 and reg.archive == "a" * 64
    # Registrul nu a răspuns la acea rulare: contează ziua procedurilor, nu cea a stării.
    page.write_text(json.dumps(report | {"register_retrieved": "2026-10-02"}))
    assert mae_auto.check_a(e, _state(tmp_path))[0].register_day == date(2026, 10, 2)
    page.write_text(json.dumps(report | {"register_retrieved": "2026-09-29"}))
    reg, lines, _ = mae_auto.check_a(e, _state(tmp_path))
    assert not reg.passed and "procedurile din 2026-09-29" in lines[0]


def test_import_refuses_a_changed_pdf_and_an_existing_file(tmp_path, monkeypatch):
    content, raw, _ = setup(tmp_path, [])
    raw.mkdir()
    pdf = raw / "oct.pdf"
    pdf.write_bytes(b"%PDF-octombrie")
    found = mae_auto.Found(OCT, pdf, date(2026, 10, 31), edition(body=b"%PDF-octombrie").sha256)
    monkeypatch.setattr(mae, "read_pdf", lambda path, url, day: edition(date(2026, 10, 31), url, b"%PDF-octombrie", None))
    e = mae_auto.import_edition(found, content, TODAY)
    assert (content / "2026-10-31.yaml").exists() and e.checked is None
    with pytest.raises(ValueError, match="există deja"):
        mae_auto.import_edition(found, content, TODAY)
    pdf.write_bytes(b"altceva")
    with pytest.raises(ValueError, match="nu mai e cel din evidență"):
        mae_auto.import_edition(found, content, TODAY)


def test_the_script_finds_an_untracked_yaml_that_git_diff_misses(tmp_path):
    """rezumate_local.sh --mae: YAML-ul unei ediții noi e neurmărit; comanda din script îl vede, `git diff` nu."""
    script = (ROOT / "scripts" / "rezumate_local.sh").read_text()
    command = re.search(r"new=\$\((git status --porcelain --untracked-files=all -- content/mae \| sed -n '[^']+')\)",
                        script).group(1)
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, env=env)  # noqa: S603, S607
    (tmp_path / "content" / "mae").mkdir(parents=True)
    (tmp_path / "content" / "mae" / "2026-10-31.yaml").write_text("edition: 2026-10-31\n")
    diff = subprocess.run(["git", "diff", "--quiet", "--", "content"], cwd=tmp_path, env=env)  # noqa: S603, S607
    assert diff.returncode == 0  # `git diff` nu vede fișierul nou
    out = subprocess.run(["bash", "-c", command], cwd=tmp_path, env=env, capture_output=True, text=True,  # noqa: S603, S607
                         check=True)
    assert out.stdout.split() == ["content/mae/2026-10-31.yaml"]


def test_the_mae_announcement_never_changes_the_scripts_exit_code(tmp_path):
    """legislatie_local.sh: un anunț care eșuează sau depășește timpul dă un avertisment, iar scriptul iese tot cu 0."""
    script = (ROOT / "scripts" / "legislatie_local.sh").read_text()
    function = re.search(r"\nannounce_mae\(\) \{\n.*?\n\}\n", script, re.S).group(0)
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "uv").write_text("#!/bin/sh\necho 'MAE: pagina nu răspunde' >&2\nexit 3\n")
    (fake / "uv").chmod(0o755)
    harness = f"set -euo pipefail\nroot={tmp_path}\n{function}\nannounce_mae || true\necho continuat\nexit 0\n"
    env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}"}
    out = subprocess.run(["bash", "-c", harness], env=env, capture_output=True, text=True)  # noqa: S603, S607
    assert out.returncode == 0 and "continuat" in out.stdout
    assert "avertisment: anunțul MAE nu s-a putut face" in out.stderr
    # În scriptul real, anunțul vine din cleanup, după ce codul de ieșire a fost reținut, și numai pe drumul reușit.
    cleanup = re.search(r"\ncleanup\(\) \{\n(.*?)\n\}\n", script, re.S).group(1).splitlines()
    assert cleanup[0].strip() == "local rc=$?" and cleanup[-1].strip() == 'exit "$rc"'
    assert cleanup[-2].strip() == 'if [ "$rc" -eq 0 ]; then announce_mae || true; fi'
    assert cleanup[-3].strip().startswith("exec 9>&-")  # lacătul scriptului e eliberat înaintea anunțului


def test_announce_lists_new_editions_and_the_time_it_took(tmp_path, monkeypatch):
    content, raw, ledger = setup(tmp_path)
    real = mae_auto.discover
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: real(*a, text_of=text_of, **k))
    args = type("A", (), {"content": content, "raw": raw, "ledger": ledger, "timeout": 30})()
    lines = mae_auto.announce(args, Site().get)
    assert "a apărut ediția MAE din 2026-10-31; rulează scripts/rezumate_local.sh --mae" in lines
    assert lines[-1].startswith("MAE: descoperirea a durat ")


def test_yaml_written_by_the_import_round_trips(tmp_path):
    e = edition()
    mae_auto.write(e, tmp_path / "x.yaml")
    assert mae.MaeEdition(**yaml.safe_load((tmp_path / "x.yaml").read_text())) == e


# Remedierile rundei 1 a recenziei

def test_a_name_from_the_page_never_writes_outside_raw(tmp_path):
    """Numele local vine numai din data validată și SHA-256; adresa (cu %252F) se cere neschimbată."""
    content, raw, ledger = setup(tmp_path)
    evil = f"{BASE}..%252F..%252Fafara_anexa_2.pdf"
    TEXTS[b"%PDF-afara"] = title("31 octombrie 2026")
    try:
        site = Site({evil: b"%PDF-afara"}, f'<a href="{evil}">x</a>')
        found, _, _ = mae_auto.discover(site.get, content, raw, ledger, TODAY, text_of)
        assert [u for u, _ in site.asked] == [mae.PAGE, evil]  # cererea, cu adresa de pe pagină, nedecodificată
        assert [f.pdf.parent for f in found] == [raw.resolve()]
        assert [p.name for p in tmp_path.rglob("*.pdf")] == [found[0].pdf.name]
        assert found[0].pdf.name == f"2026-10-31-{found[0].sha256}.pdf"
        # O evidență al cărei nume de fișier iese din raw/ nu e folosită: revalidarea descarcă adresa din nou, în raw/.
        update_ledger(ledger, {mae_auto.same_url(evil): {"fisier": "../../x.pdf"}})
        mae_auto.revalidate(site.get, content, raw, ledger, TODAY)
        again = mae_auto.candidates(content, raw, ledger, TODAY)
    finally:
        del TEXTS[b"%PDF-afara"]
    assert [f.pdf for f in again] == [found[0].pdf] and site.asked[-1][0] == evil


def test_requests_and_redirects_stay_on_mae(monkeypatch):
    import httpx

    hops = {"https://www.mae.ro/a.pdf": "/b.pdf", "https://www.mae.ro/b.pdf": "https://evil.example/c.pdf"}
    asked = []

    class R:
        def __init__(self, url):
            self.url, self.is_redirect = url, url in hops or url.endswith("/n.pdf")  # ca httpx: 304 e „redirect”
            self.headers = {"location": hops.get(url, "")}
            self.status_code = 302 if url in hops else 304 if url.endswith("/n.pdf") else 200

        def iter_bytes(self):
            yield b"%PDF-"

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def stream(method, url, **_):
        asked.append(url)
        return R(url)

    monkeypatch.setattr(httpx, "stream", stream)
    with pytest.raises(ValueError, match="în afara https://www.mae.ro"):
        mae_auto.http_get("https://www.mae.ro/a.pdf", {})
    assert asked == ["https://www.mae.ro/a.pdf", "https://www.mae.ro/b.pdf"]  # evil.example nu e cerut
    hops.update({"https://www.mae.ro/b.pdf": "/a.pdf"})
    with pytest.raises(ValueError, match="redirecționări"):
        mae_auto.http_get("https://www.mae.ro/a.pdf", {})
    # 304 la o cerere condițională nu e o redirecționare (httpx îl numește totuși `is_redirect`).
    assert mae_auto.http_get("https://www.mae.ro/n.pdf", {"If-None-Match": '"e1"'})[0] == 304
    for url in ("http://www.mae.ro/a.pdf", "https://mae.ro/a.pdf", "https://www.mae.ro:8443/a.pdf",
                "https://u@www.mae.ro/a.pdf"):
        assert not mae_auto.allowed(url)
        assert "în afara" in mae_auto.fetch(lambda *_: pytest.fail("cerut"), url, {})


def test_what_cannot_be_judged_now_is_retried_not_recorded(tmp_path):
    """Un răspuns care nu e PDF, o eroare de rețea sau un PDF pe care biblioteca nu îl deschide acum nu intră în
    evidență; un titlu cu data în viitor e respins."""
    content, raw, ledger = setup(tmp_path)
    html, net, broken, future = (f"{BASE}{n}_anexa_2.pdf" for n in ("html", "net", "broken", "viitor"))
    TEXTS[b"%PDF-viitor"] = title("31 ianuarie 2027")

    def get(url, headers):
        if url == net:
            raise OSError("conexiune întreruptă")
        return Site({html: b"<html>verificare</html>", broken: b"%PDF-stricat", future: b"%PDF-viitor"},
                    "".join(f'<a href="{u}">x</a>' for u in (html, net, broken, future))).get(url, headers)

    def reader(path):
        if path.read_bytes() == b"%PDF-stricat":
            raise ModuleNotFoundError("pdfplumber")
        return text_of(path)

    try:
        _, lines, _ = mae_auto.discover(get, content, raw, ledger, TODAY, reader)
    finally:
        del TEXTS[b"%PDF-viitor"]
    entries = mae_auto.read_ledger(ledger)
    assert list(entries) == [future] and "după ziua de azi" in entries[future]["motiv"]
    assert sum("se reîncearcă data viitoare" in line for line in lines) == 3


def test_an_interrupted_announcement_leaves_no_classification(tmp_path):
    """SIGALRM sau SIGTERM în timpul citirii: `Expired` nu e prins ca eroarea unei adrese, deci adresa nu e
    clasificată și se reîncearcă."""
    content, raw, ledger = setup(tmp_path)

    def interrupted(path):
        raise mae_auto.Expired

    with pytest.raises(mae_auto.Expired):
        mae_auto.discover(Site().get, content, raw, ledger, TODAY, interrupted)
    assert mae_auto.read_ledger(ledger) == {}


def test_the_announcement_is_stopped_whole_at_its_deadline(tmp_path):
    """legislatie_local.sh: un anunț care nu se termină (uv și un proces-copil) e oprit cu tot grupul la termen,
    iar scriptul continuă."""
    script = (ROOT / "scripts" / "legislatie_local.sh").read_text()
    function = re.search(r"\nannounce_mae\(\) \{\n.*?\n\}\n", script, re.S).group(0)
    fake = tmp_path / "bin"
    fake.mkdir()
    # Copilul ignoră TERM: uv iese la TERM, iar copilul trebuie oprit totuși.
    (fake / "uv").write_text(f"#!/bin/sh\nsh -c 'trap \"\" TERM; sleep 60' &\necho $! > {tmp_path}/copil\nwait\n")
    (fake / "uv").chmod(0o755)
    harness = f"set -euo pipefail\nroot={tmp_path}\n{function}\nannounce_mae || true\necho continuat\nexit 0\n"
    env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", "MAE_ANUNT_SECUNDE": "2"}
    started = time.monotonic()
    out = subprocess.run(["bash", "-c", harness], env=env, capture_output=True, text=True, timeout=30)  # noqa: S603, S607
    assert out.returncode == 0 and "continuat" in out.stdout and time.monotonic() - started < 10
    assert "a depășit 2 s și a fost oprit" in out.stderr and "Terminated" not in out.stderr
    child = int((tmp_path / "copil").read_text())
    time.sleep(0.3)
    with pytest.raises(ProcessLookupError):
        os.kill(child, 0)


def _args(tmp_path, content, raw, ledger, **kw):
    return argparse.Namespace(content=content, raw=raw, ledger=ledger, fara_stare="", processed=tmp_path / "p",
                              register_day=date(2026, 12, 2), data_run=1, archive="a" * 64, data_commit="c" * 40,
                              evidence=tmp_path / "dovezi", manifest=tmp_path / "manifest.tsv", deja=None, dpi=150,
                              jobs=1, **kw)


def _no_checks(monkeypatch):
    monkeypatch.setattr(mae_auto, "check_b", lambda ed, pdf: (mae.ReadingCheck(passed=True), [], []))
    monkeypatch.setattr(mae, "read_pdf", lambda path, url, day: edition(
        date(2026, 10, 31), url, path.read_bytes(), None))


def test_run_skips_pending_editions_and_flags_revisions_ambiguities_and_failed_imports(tmp_path, monkeypatch, capsys):
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    sha = edition(body=b"%PDF-octombrie").sha256
    site = Site()
    # Un PR deschis pentru același PDF: sărit, fără import, cod 0.
    args = _args(tmp_path, content, raw, ledger)
    args.deja = [f"2026-10-31={sha}"]
    assert mae_auto.run(args, site.get) == 0
    assert not (content / "2026-10-31.yaml").exists() and "o sar" in capsys.readouterr().out
    # Un PR deschis pentru alt PDF al ediției: revizie, nimic importat, cod 1.
    args.deja = [f"2026-10-31={'0' * 64}"]
    assert mae_auto.run(args, site.get) == 1
    assert not (content / "2026-10-31.yaml").exists() and "REVIZIE a unei ediții în așteptare" in capsys.readouterr().out
    # Două PDF-uri diferite pentru aceeași ediție nouă: ambiguitate, amândouă păstrate, nimic importat.
    other = f"{BASE}oct_bis_anexa_2.pdf"
    TEXTS[b"%PDF-octombrie bis"] = title("31 octombrie 2026")
    try:
        site2 = Site({**PDFS, other: b"%PDF-octombrie bis"}, PAGE + f'<a href="{other}">bis</a>')
        args.deja = None
        assert mae_auto.run(args, site2.get) == 1
    finally:
        del TEXTS[b"%PDF-octombrie bis"]
    out = capsys.readouterr().out
    assert "AMBIGUITATE" in out and not (content / "2026-10-31.yaml").exists()
    assert len(list(raw.glob("2026-10-31-*.pdf"))) == 2
    # Un import eșuat nu e raportat ca „nimic nou”.
    update_ledger(ledger, {mae_auto.same_url(other): {"stare": "respins"}})

    def broken(*_):
        raise ValueError("tabelul nu se citește")

    monkeypatch.setattr(mae, "read_pdf", broken)
    assert mae_auto.run(args, site.get) == 1
    out = capsys.readouterr().out
    assert "IMPORTUL A EȘUAT" in out and "nimic nou" not in out


_real_discover = mae_auto.discover


def test_each_run_keeps_its_own_evidence_and_names_it_in_the_manifest(tmp_path, monkeypatch):
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    args = _args(tmp_path, content, raw, ledger)
    args.fara_stare = "starea nu s-a putut afla"  # A neîncheiată: draft, B tot rulează, C nu
    assert mae_auto.run(args, Site().get) == 0
    line = args.manifest.read_text().splitlines()
    assert len(line) == 1 and line[0].startswith("2026-10-31.yaml\t")
    folder = Path(line[0].split("\t")[1])
    assert folder.parent == args.evidence / "2026-10-31" and folder.name.endswith(edition(body=b"%PDF-octombrie").sha256)
    assert (folder / "rezumat.env").read_text().endswith("verificata=draft\n")
    proof = json.loads((folder / "dovezi.json").read_text())
    assert proof["a"]["linii"] == ["neîncheiată: starea nu s-a putut afla"] and proof["b"]["trecut"]
    assert proof["c"]["linii"][0].startswith("nepornită")
    # O a doua verificare a aceleiași ediții nu scrie peste dovezile primei.
    (content / "2026-10-31.yaml").unlink()
    time.sleep(1.1)
    assert mae_auto.run(args, Site().get) == 0
    assert len(list((args.evidence / "2026-10-31").iterdir())) == 2


def test_a_does_not_stop_the_round_when_the_state_cannot_be_read(tmp_path):
    processed = tmp_path / "processed"
    processed.mkdir()
    (processed / "32023L2225.json").write_text("{nu e json")
    reg, lines, public = mae_auto.check_a(edition(checked=None), _state(tmp_path))
    assert reg is None and lines[0].startswith("neîncheiată: JSONDecodeError")
    assert public == ["neîncheiată: datele stării nu se citesc (JSONDecodeError)"]


def test_the_pr_text_is_inert_and_carries_no_raw_diagnostics(tmp_path):
    e = edition(checked=None)
    proof = {"a": {"trecut": False, "public": ["rândul 1: @cineva <b>x</b> ```` ascuns", "două\nrânduri"]},
             "b": {"trecut": True, "public": []},
             "c": {"trecut": False, "linii": ["/opt/agent/.codex: eroare"], "public": ["nepornită"]}}
    text = mae_auto.pr_text(e, proof, _state(tmp_path))
    assert "/opt/agent" not in text
    fences = [line for line in text.splitlines() if line.startswith("`````")]
    assert fences[0] == "`````text" and fences[1] == "`````"  # gardul e mai lung decât accentele din conținut
    block = text.split(fences[0], 1)[1].split("\n" + fences[1], 1)[0]
    assert "@cineva <b>x</b>" in block and "două rânduri" in block  # în bloc, pe un singur rând
    long = mae_auto.fenced(["x" * 1000])
    assert len(long[1]) == mae_auto.PUBLIC_LINE


def test_c_public_lines_are_only_the_counts():
    lines = ["2026-10-31: neîncheiată: codex a ieșit cu 1: /opt/agent/.codex/auth.json lipsește",
             "2026-10-31, fable: trecute 38/39, diferit: 1",
             "  rândul 4, claim:\n    recenzentul: '@cineva'\n    importul:    'x'",
             "total, fable: trecute 38/39"]
    assert [line for line in lines if mae_auto.COUNT_LINE.fullmatch(line)] == lines[1:2] + lines[3:]


def test_prs_lists_only_this_repos_mae_branches_open_or_closed_unmerged():
    sha = "f" * 64

    def pr(n, ref, state="open", repo="o/r", merged=None, body=f"- SHA-256: {sha}\n", base="main"):
        return {"number": n, "state": state, "merged_at": merged, "body": body,
                "head": {"ref": ref, "sha": "a" * 40, "repo": {"full_name": repo}}, "base": {"ref": base}}

    data = [[pr(1, "continut/mae-2026-10-31"), pr(2, "continut/mae-2026-09-30", repo="alt/fork"),
             pr(3, "continut/mae-2026-08-31", "closed", merged="2026-09-01T00:00:00Z"),
             pr(4, "continut/mae-2026-07-31", "closed", body=None)],
            [pr(5, "fix/altceva"), pr(6, "continut/mae-2026-06-30", base="data")]]
    assert mae_auto.prs(data, "o/r") == [f"1 open 2026-10-31 {sha} {'a' * 40}", f"4 closed 2026-07-31 - {'a' * 40}"]


# scripts/mae_publica.sh, cu git real, semnare SSH și un `gh` fals

GH = """#!/bin/sh
case "$1" in
  api) cat "$GH_PULLS" ;;
  pr) shift; [ -n "$GH_FAIL_CREATE" ] && exit 1; echo "$*" >> "$GH_LOG" ;;
  *) exit 9 ;;
esac
"""


class Repo:
    """Un repo cu `origin` local, semnare SSH și `gh` fals; `sh(...)` rulează scripts/mae_publica.sh în el."""

    def __init__(self, tmp: Path):
        self.tmp, self.work, self.origin = tmp, tmp / "work", tmp / "origin.git"
        self.env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
                    "MAE_PYTHON": sys.executable, "PYTHONPATH": str(ROOT), "GH_PULLS": str(tmp / "pulls.json"),
                    "GH_LOG": str(tmp / "gh.log"), "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}"}
        (tmp / "bin").mkdir()
        (tmp / "bin" / "gh").write_text(GH)
        (tmp / "bin" / "gh").chmod(0o755)
        self.pulls([])
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(tmp / "key")], check=True)  # noqa: S603, S607
        (tmp / "allowed").write_text(f'mae@example.com namespaces="git" {(tmp / "key.pub").read_text()}')
        self.git("init", "-q", "--bare", "-b", "main", str(self.origin), cwd=tmp)
        self.git("init", "-q", "-b", "main", str(self.work), cwd=tmp)
        for k, v in {"user.name": "MAE", "user.email": "mae@example.com", "gpg.format": "ssh",
                     "user.signingkey": str(tmp / "key"), "gpg.ssh.allowedSignersFile": str(tmp / "allowed")}.items():
            self.git("config", k, v)
        (self.work / "content" / "mae").mkdir(parents=True)
        (self.work / "content" / "mae" / "2026-09-30.yaml").write_text("edition: 2026-09-30\n")
        (self.work / "scripts").mkdir()
        (self.work / "scripts" / "mae_publica.sh").write_text((ROOT / "scripts" / "mae_publica.sh").read_text())
        self.git("add", ".")
        self.git("commit", "-q", "-m", "început")
        self.git("remote", "add", "origin", str(self.origin))
        self.git("push", "-q", "-u", "origin", "main")

    def git(self, *args, cwd=None, check=True):
        return subprocess.run(["git", *args], cwd=cwd or self.work, env=self.env, capture_output=True, text=True,  # noqa: S603, S607
                              check=check)

    def pulls(self, prs):
        (self.tmp / "pulls.json").write_text(json.dumps([prs]))

    def edition(self, day, kind="draft", body=None):
        """Un YAML neurmărit în content/mae și dovezile lui, ca după `ruleaza`."""
        text = body or f"edition: {day}\nsha256: {day.replace('-', '') * 8}\n"
        sha = re.search(r"sha256: (\w+)", text).group(1)
        yaml_path = self.work / "content" / "mae" / f"{day}.yaml"
        yaml_path.write_text(text)
        folder = self.tmp / "dovezi" / day / f"20261203T000000Z-1-{sha}"
        folder.mkdir(parents=True)
        (folder / f"{day}.yaml").write_text(text)
        (folder / "pr.md").write_text(f"- SHA-256: {sha}\n")
        (folder / "rezumat.env").write_text(f"sha256={sha}\nverificata={kind}\n")
        return f"content/mae/{day}.yaml", folder, sha

    def sh(self, *args, **env):
        return subprocess.run(["bash", "scripts/mae_publica.sh", *args], cwd=self.work, env={**self.env, **env},  # noqa: S603, S607
                              capture_output=True, text=True, errors="replace")

    def files(self, ref):
        base = self.git("merge-base", "origin/main", ref).stdout.strip()
        return self.git("diff", "--name-only", base, ref).stdout.split()


def test_a_failed_signature_leaves_nothing_behind_for_the_next_edition(tmp_path):
    repo = Repo(tmp_path)
    first, first_ev, _ = repo.edition("2026-10-31")
    second, second_ev, _ = repo.edition("2026-11-30", "auto")
    bad = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.signingkey", "GIT_CONFIG_VALUE_0": str(tmp_path / "lipsă")}
    out = repo.sh("publica", "o/r", first, str(first_ev), **bad)
    assert out.returncode == 1 and "commitul semnat a eșuat" in out.stderr
    assert repo.git("branch", "--list", "continut/mae-*").stdout == ""  # ramura ștearsă
    assert repo.git("diff", "--cached", "--name-only").stdout == ""  # nimic în index
    out = repo.sh("publica", "o/r", second, str(second_ev))
    assert out.returncode == 0, out.stderr
    assert repo.files("continut/mae-2026-11-30") == ["content/mae/2026-11-30.yaml"]
    assert repo.git("log", "-1", "--format=%G?", "continut/mae-2026-11-30").stdout.strip() == "G"
    log = (tmp_path / "gh.log").read_text()
    assert "--head continut/mae-2026-11-30" in log and "--draft" not in log
    assert repo.git("ls-remote", "origin", "refs/heads/continut/mae-2026-11-30").stdout


def test_an_interrupted_publication_is_resumed_and_a_foreign_branch_is_left_alone(tmp_path):
    repo = Repo(tmp_path)
    day, evidence, sha = repo.edition("2026-10-31")
    repo.git("remote", "set-url", "--push", "origin", str(tmp_path / "nu-exista.git"))
    out = repo.sh("publica", "o/r", day, str(evidence))
    assert out.returncode == 1 and "push-ul a eșuat" in out.stderr
    assert repo.git("branch", "--list", "continut/mae-2026-10-31").stdout.strip()  # ramura bună rămâne
    # Rularea următoare: `pregateste` o raportează ca ediție în așteptare și o reia.
    repo.git("remote", "set-url", "--push", "origin", str(repo.origin))
    out = repo.sh("pregateste", "o/r", str(tmp_path / "dovezi"))
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines() == [f"2026-10-31={sha}", "gata"]
    assert "reluată" in out.stderr and "--head continut/mae-2026-10-31 --draft" in (tmp_path / "gh.log").read_text()
    # PR-ul e acum deschis: ediția e doar în așteptare.
    repo.pulls([{"number": 7, "state": "open", "merged_at": None, "body": f"SHA-256: {sha}",
                 "head": {"ref": "continut/mae-2026-10-31", "repo": {"full_name": "o/r"}}, "base": {"ref": "main"}}])
    out = repo.sh("pregateste", "o/r", str(tmp_path / "dovezi"))
    assert out.stdout.splitlines() == [f"2026-10-31={sha}", "gata"] and out.returncode == 0
    # O ramură care nu e opera scriptului (două fișiere) rămâne neatinsă și oprește reimportul ediției.
    repo.git("switch", "-q", "-c", "continut/mae-2026-11-30", "origin/main")
    (repo.work / "content" / "mae" / "2026-11-30.yaml").write_text("edition: 2026-11-30\n")
    (repo.work / "alt.txt").write_text("x")
    repo.git("add", ".")
    repo.git("commit", "-q", "-S", "-m", "de mână")
    head = repo.git("rev-parse", "HEAD").stdout
    repo.git("switch", "-q", "--detach", "origin/main")
    out = repo.sh("pregateste", "o/r", str(tmp_path / "dovezi"))
    assert out.returncode == 1 and "2026-11-30=-" in out.stdout.splitlines() and out.stdout.endswith("gata\n")
    assert "o las neatinsă" in out.stderr and repo.git("rev-parse", "continut/mae-2026-11-30").stdout == head


def test_a_pr_closed_without_merge_blocks_only_its_own_branch(tmp_path):
    repo = Repo(tmp_path)
    old = repo.git("rev-parse", "origin/main").stdout.strip()

    def closed(head):
        repo.pulls([{"number": 9, "state": "closed", "merged_at": None, "body": "",
                     "head": {"ref": "continut/mae-2026-10-31", "sha": head, "repo": {"full_name": "o/r"}},
                     "base": {"ref": "main"}}])

    closed(old)
    out = repo.sh("pregateste", "o/r", str(tmp_path / "dovezi"))
    assert out.returncode == 0 and out.stdout.splitlines() == ["gata"]  # fără ramură: se poate reimporta
    repo.git("branch", "continut/mae-2026-10-31", "origin/main")  # ramura PR-ului închis
    out = repo.sh("pregateste", "o/r", str(tmp_path / "dovezi"))
    assert out.returncode == 1 and out.stdout.splitlines() == ["2026-10-31=-", "gata"]
    assert "#9 a fost închis fără merge" in out.stderr
    # Ramura ștearsă, ediția reimportată, publicarea nouă întreruptă la push: se reia, PR-ul vechi nu o oprește.
    repo.git("branch", "-D", "continut/mae-2026-10-31")
    day, evidence, sha = repo.edition("2026-10-31")
    repo.git("remote", "set-url", "--push", "origin", str(tmp_path / "nu-exista.git"))
    assert repo.sh("publica", "o/r", day, str(evidence)).returncode == 1
    repo.git("remote", "set-url", "--push", "origin", str(repo.origin))
    out = repo.sh("pregateste", "o/r", str(tmp_path / "dovezi"))
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines() == [f"2026-10-31={sha}", "gata"] and "reluată" in out.stderr


def test_a_branch_left_after_the_merge_is_not_published_again(tmp_path):
    repo = Repo(tmp_path)
    day, evidence, sha = repo.edition("2026-10-31")
    assert repo.sh("publica", "o/r", day, str(evidence)).returncode == 0
    # „Squash and merge”: YAML-ul ajunge pe main, ramura de pe GitHub e ștearsă, PR-ul e integrat.
    repo.git("switch", "-q", "main")
    repo.git("add", day)
    repo.git("commit", "-q", "-m", "squash")
    repo.git("push", "-q", "origin", "main", ":continut/mae-2026-10-31")
    repo.git("fetch", "-q", "--prune", "origin")
    repo.pulls([{"number": 7, "state": "closed", "merged_at": "2026-12-04T00:00:00Z", "body": f"SHA-256: {sha}",
                 "head": {"ref": "continut/mae-2026-10-31", "repo": {"full_name": "o/r"}}, "base": {"ref": "main"}}])
    before = (tmp_path / "gh.log").read_text()
    out = repo.sh("pregateste", "o/r", str(tmp_path / "dovezi"))
    assert out.returncode == 0 and out.stdout.splitlines() == ["gata"] and "a rămas după merge" in out.stderr
    assert (tmp_path / "gh.log").read_text() == before
    assert not repo.git("ls-remote", "origin", "refs/heads/continut/mae-2026-10-31").stdout


def test_the_resume_uses_the_evidence_named_in_the_commit(tmp_path):
    repo = Repo(tmp_path)
    day, first, _ = repo.edition("2026-10-31")
    other = first.parent / "20261203T120000Z-2-x"  # aceeași ediție, același YAML, alt diagnostic
    other.mkdir()
    for name in ("2026-10-31.yaml", "rezumat.env"):
        (other / name).write_text((first / name).read_text())
    (other / "pr.md").write_text("ALT DIAGNOSTIC\n")
    (first / "pr.md").write_text("DIAGNOSTICUL BUN\n")
    repo.git("remote", "set-url", "--push", "origin", str(tmp_path / "nu-exista.git"))
    assert repo.sh("publica", "o/r", day, str(first)).returncode == 1
    body = repo.git("log", "-1", "--format=%B", "continut/mae-2026-10-31").stdout
    sha = (first / "rezumat.env").read_text().split("sha256=")[1].split()[0]
    assert f"Dovezile: data/review/mae/2026-10-31/{first.name}, SHA-256 {sha}" in body
    assert str(tmp_path) not in body and not re.search(r"(?m)\s/\w", body)  # numai căi relative din repo
    repo.git("remote", "set-url", "--push", "origin", str(repo.origin))
    (tmp_path / "bin" / "gh").write_text(GH.replace('echo "$*" >> "$GH_LOG"', 'echo "$*" >> "$GH_LOG"; '
                                                    'f=$(echo "$*" | sed -n "s/.*--body-file //p"); cat "$f" >> "$GH_LOG"'))
    out = repo.sh("pregateste", "o/r", str(tmp_path / "dovezi"))
    assert out.returncode == 0, out.stderr
    log = (tmp_path / "gh.log").read_text()
    assert "DIAGNOSTICUL BUN" in log and "ALT DIAGNOSTIC" not in log


def test_an_interruption_before_the_commit_leaves_no_branch_and_no_worktree(tmp_path):
    repo = Repo(tmp_path)
    day, evidence, _ = repo.edition("2026-10-31")
    (tmp_path / "bin" / "cp").write_text("#!/bin/sh\nexit 1\n")
    (tmp_path / "bin" / "cp").chmod(0o755)
    out = repo.sh("publica", "o/r", day, str(evidence))
    assert out.returncode != 0
    assert repo.git("branch", "--list", "continut/mae-*").stdout == ""
    assert len(repo.git("worktree", "list").stdout.splitlines()) == 1


def test_a_same_address_revision_of_a_pending_edition_is_flagged(tmp_path, monkeypatch, capsys):
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    site = Site()
    sha = edition(body=b"%PDF-octombrie").sha256
    args = _args(tmp_path, content, raw, ledger)
    args.deja = [f"2026-10-31={sha}"]
    assert mae_auto.run(args, site.get) == 0  # PR-ul deschis, același PDF
    capsys.readouterr()
    site.pdfs[OCT] = b"%PDF-octombrie, revizuit"  # aceeași adresă, alt conținut; SHA-ul PR-ului rămâne
    update_ledger(ledger, {mae_auto.same_url(OCT): {"revalidat": "2026-01-01"}})  # o săptămână mai târziu
    assert mae_auto.run(args, site.get) == 1
    out = capsys.readouterr().out
    assert "REVIZIE la aceeași adresă" in out and "REVIZIE a unei ediții în așteptare" in out
    assert "nimic nou" not in out and not (content / "2026-10-31.yaml").exists()


def test_a_non_pdf_answer_at_revalidation_is_a_temporary_failure(tmp_path):
    content, raw, ledger = setup(tmp_path)
    lines, *_ = mae_auto.revalidate(Site({SEPT: b"<html>verificare</html>"}).get, content, raw, ledger, TODAY)
    assert "nu e PDF" in lines[0] and "revalidat" not in mae_auto.read_ledger(ledger).get(mae_auto.same_url(SEPT), {})
    assert not (raw / "revizii").exists()


def test_b_without_pdfium_is_incomplete_and_a_failed_verification_does_not_lose_the_manifest(tmp_path, monkeypatch,
                                                                                            capsys):
    from pipeline import mae_pdfium

    def missing(pdf):
        raise ModuleNotFoundError("pypdfium2")

    monkeypatch.setattr(mae_pdfium, "read_pdf", missing)
    read, lines, public = mae_auto.check_b(edition(), Path("x.pdf"))
    assert not read.passed and public == ["citire neîncheiată (ModuleNotFoundError)"]
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))

    def broken(*_a, **_k):
        raise RuntimeError("disc plin")

    monkeypatch.setattr(mae_auto, "verify", broken)
    args = _args(tmp_path, content, raw, ledger)
    assert mae_auto.run(args, Site().get) == 1
    assert "VERIFICAREA A EȘUAT" in capsys.readouterr().out and args.manifest.read_text() == ""


def test_the_pr_text_names_the_source_address_inertly(tmp_path):
    e = edition(checked=None)
    proof = {"a": {"trecut": True, "public": []}, "b": {"trecut": True, "public": []},
             "c": {"trecut": False, "public": []}}
    text = mae_auto.pr_text(e, proof, _state(tmp_path))
    assert f"```text\n{SEPT}\n```" in text


def test_an_open_revision_is_reported_on_every_run_until_it_is_resolved(tmp_path, monkeypatch, capsys):
    """Statutul reviziilor vine din evidență: același la fiecare rulare, până când adresa dă iar PDF-ul de
    referință, ediția e reimportată sau omul pune SHA-256-ul în `ignorate` (un PDF ulterior e iar deschis)."""
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    moved = f"{BASE}septembrie_corectat_anexa_2.pdf"
    key = mae_auto.same_url(moved)
    TEXTS[b"%PDF-septembrie, corectat"] = title("30 septembrie 2026")
    oct_sha = edition(body=b"%PDF-octombrie").sha256
    args = _args(tmp_path, content, raw, ledger)
    args.deja = [f"2026-10-31={oct_sha}"]

    def runs(n, code, site):
        for _ in range(n):
            assert mae_auto.run(args, site.get) == code
        return capsys.readouterr().out

    def week_later(*urls):
        update_ledger(ledger, {mae_auto.same_url(u): {"revalidat": "2026-01-01"} for u in urls})

    try:
        site = Site({**PDFS, moved: b"%PDF-septembrie, corectat"}, PAGE + f'<a href="{moved}">x</a>')
        _real_discover(site.get, content, raw, ledger, TODAY, text_of)  # anunțul o găsește primul
        assert "2026-09-30: REVIZIE DESCHISĂ" in runs(2, 1, site)
        corrected = mae_auto.read_ledger(ledger)[key]["sha256"]
        update_ledger(ledger, {key: {"ignorate": [corrected]}})
        assert "REVIZIE DESCHISĂ" not in runs(2, 0, site)
        # Un al treilea PDF la aceeași adresă: revizia e iar deschisă, și după revalidare.
        TEXTS[b"%PDF-septembrie, a doua corectura"] = title("30 septembrie 2026")
        site.pdfs[moved] = b"%PDF-septembrie, a doua corectura"
        week_later(moved)
        assert "REVIZIE DESCHISĂ" in runs(2, 1, site)
        update_ledger(ledger, {key: {"ignorate": [corrected, mae_auto.read_ledger(ledger)[key]["sha256"]]}})
        runs(1, 0, site)
        # Revizia la aceeași adresă a ediției din PR: deschisă la fiecare rulare, și cu 304 (același conținut).
        site.pdfs[OCT] = b"%PDF-octombrie, revizuit"
        week_later(OCT)
        out = runs(2, 1, site)
        assert "2026-10-31: REVIZIE DESCHISĂ" in out and "o sar" not in out
        entry = mae_auto.read_ledger(ledger)[mae_auto.same_url(OCT)]
        week_later(OCT)
        assert mae_auto.revalidate(lambda u, h: (304, {}, b""), content, raw, ledger, TODAY, {date(2026, 10, 31): oct_sha})[:2] == ([], set())
        assert mae_auto.read_ledger(ledger)[mae_auto.same_url(OCT)]["sha256"] == entry["sha256"]
        runs(1, 1, site)
        # Adresa dă iar PDF-ul din PR: revizia se închide singură.
        site.pdfs[OCT] = b"%PDF-octombrie"
        week_later(OCT)
        assert "dă iar PDF-ul ediției" in runs(1, 0, site)
        # PR-ul închis și ramura ștearsă, după o revizie: se importă PDF-ul de acum al adresei, nu cel vechi.
        site.pdfs[OCT] = b"%PDF-octombrie, revizuit"
        week_later(OCT)
        runs(1, 1, site)
        args.deja = None
        assert mae_auto.run(args, site.get) == 0
        imported_now = mae.MaeEdition(**yaml.safe_load((content / "2026-10-31.yaml").read_text()))
        assert imported_now.sha256 == edition(body=b"%PDF-octombrie, revizuit").sha256
    finally:
        TEXTS.pop(b"%PDF-septembrie, corectat", None)
        TEXTS.pop(b"%PDF-septembrie, a doua corectura", None)


def test_an_impossible_pending_date_does_not_stop_the_other_editions(tmp_path, monkeypatch, capsys):
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    args = _args(tmp_path, content, raw, ledger)
    args.deja = ["2026-02-31=-"]
    assert mae_auto.run(args, Site().get) == 1
    out = capsys.readouterr().out
    assert "dată imposibilă (2026-02-31=-)" in out and "2026-10-31: importată" in out


def test_the_manifest_keeps_an_edition_finished_before_a_later_one_fails(tmp_path, monkeypatch):
    content, raw, ledger = setup(tmp_path)
    nov = f"{BASE}noiembrie_anexa_2.pdf"
    TEXTS[b"%PDF-noiembrie"] = title("30 noiembrie 2026")
    monkeypatch.setattr(mae_auto, "check_b", lambda ed, pdf: (mae.ReadingCheck(passed=True), [], []))
    monkeypatch.setattr(mae, "read_pdf", lambda path, url, day: edition(
        date(2026, 11, 30) if b"noiembrie" in path.read_bytes() else date(2026, 10, 31), url, path.read_bytes(), None))
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    real_verify = mae_auto.verify

    def verify(e, *a, **k):
        if e.edition == date(2026, 11, 30):
            raise RuntimeError("disc plin")
        return real_verify(e, *a, **k)

    monkeypatch.setattr(mae_auto, "verify", verify)
    args = _args(tmp_path, content, raw, ledger)
    try:
        assert mae_auto.run(args, Site({**PDFS, nov: b"%PDF-noiembrie"}, PAGE + f'<a href="{nov}">n</a>').get) == 1
    finally:
        del TEXTS[b"%PDF-noiembrie"]
    assert [line.split("\t")[0] for line in args.manifest.read_text().splitlines()] == ["2026-10-31.yaml"]


def test_the_source_address_is_never_cut_in_the_pr_text(tmp_path):
    long = f"{BASE}{'x' * 330}_anexa_2.pdf"
    e = edition(url=long, checked=None)
    proof = {"a": {"trecut": True, "public": []}, "b": {"trecut": True, "public": []},
             "c": {"trecut": False, "public": []}}
    assert f"\n{long}\n" in mae_auto.pr_text(e, proof, _state(tmp_path))


def test_the_run_imports_what_the_address_serves_now_even_when_it_changed_since_the_announcement(
        tmp_path, monkeypatch):
    """Anunțul găsește candidatul, MAE îl schimbă la aceeași adresă, apoi `ruleaza`: se importă PDF-ul de acum."""
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    site = Site()
    _real_discover(site.get, content, raw, ledger, TODAY, text_of)  # anunțul
    site.pdfs[OCT] = b"%PDF-octombrie, schimbat"
    assert mae_auto.run(_args(tmp_path, content, raw, ledger), site.get) == 0
    got = mae.MaeEdition(**yaml.safe_load((content / "2026-10-31.yaml").read_text()))
    assert got.sha256 == edition(body=b"%PDF-octombrie, schimbat").sha256


def test_a_closed_pr_whose_pdf_changed_unseen_imports_the_pdf_served_now(tmp_path, monkeypatch):
    """PR deschis pe X, adresa trece la Y fără ca vreo rulare s-o vadă, PR-ul se închide: se importă Y."""
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    site = Site()
    args = _args(tmp_path, content, raw, ledger)
    args.deja = [f"2026-10-31={edition(body=b'%PDF-octombrie').sha256}"]
    assert mae_auto.run(args, site.get) == 0 and not (content / "2026-10-31.yaml").exists()
    site.pdfs[OCT] = b"%PDF-octombrie, schimbat"
    args.deja = None
    assert mae_auto.run(args, site.get) == 0
    got = mae.MaeEdition(**yaml.safe_load((content / "2026-10-31.yaml").read_text()))
    assert got.sha256 == edition(body=b"%PDF-octombrie, schimbat").sha256


def test_a_recovered_pdf_is_written_with_its_own_validators(tmp_path):
    """Un PDF pierdut din raw/ se descarcă din nou; validatorii vechi nu rămân lângă SHA-256-ul nou."""
    content, raw, ledger = setup(tmp_path)
    tags = {b"%PDF-octombrie": '"a"', b"%PDF-octombrie, schimbat": None}
    pdfs = dict(PDFS)

    def get(url, headers):
        if url == mae.PAGE:
            return 200, {}, PAGE.encode()
        if url not in pdfs:
            return 404, {}, b""
        tag = tags[pdfs[url]]
        if tag and headers.get("If-None-Match") == tag:
            return 304, {}, b""
        return 200, {"etag": tag} if tag else {}, pdfs[url]

    TEXTS[b"%PDF-octombrie, schimbat"] = title("31 octombrie 2026")
    try:
        _real_discover(get, content, raw, ledger, TODAY, text_of)
        key = mae_auto.same_url(OCT)
        assert mae_auto.read_ledger(ledger)[key]["etag"] == '"a"'
        (raw / mae_auto.read_ledger(ledger)[key]["fisier"]).unlink()
        pdfs[OCT] = b"%PDF-octombrie, schimbat"
        mae_auto.revalidate(get, content, raw, ledger, TODAY)  # recuperarea o face revalidarea
    finally:
        del TEXTS[b"%PDF-octombrie, schimbat"]
    entry = mae_auto.read_ledger(ledger)[key]
    assert entry["sha256"] == edition(body=b"%PDF-octombrie, schimbat").sha256
    assert entry["etag"] == "" and entry["revalidat"] == TODAY.isoformat()
    # Serverul revine la primul PDF: fără validatorul lui în intrare, răspunsul e 200, iar intrarea îl urmează.
    pdfs[OCT] = b"%PDF-octombrie"
    mae_auto.revalidate(get, content, raw, ledger, TODAY)
    assert mae_auto.read_ledger(ledger)[key]["sha256"] == edition(body=b"%PDF-octombrie").sha256


def test_another_pdf_of_an_edition_in_a_pr_is_kept_with_the_revisions(tmp_path, monkeypatch, capsys):
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    other = f"{BASE}oct_bis_anexa_2.pdf"
    oct_sha = edition(body=b"%PDF-octombrie").sha256
    TEXTS[b"%PDF-octombrie bis"] = title("31 octombrie 2026")
    try:
        site = Site({**PDFS, other: b"%PDF-octombrie bis"}, PAGE + f'<a href="{other}">bis</a>')
        _real_discover(site.get, content, raw, ledger, TODAY, text_of)  # anunțul nu știe de PR: candidați
        args = _args(tmp_path, content, raw, ledger)
        args.deja = [f"2026-10-31={oct_sha}"]
        assert mae_auto.run(args, site.get) == 1
    finally:
        del TEXTS[b"%PDF-octombrie bis"]
    assert "2026-10-31: REVIZIE DESCHISĂ" in capsys.readouterr().out
    entries = mae_auto.read_ledger(ledger)
    bis, first = entries[mae_auto.same_url(other)], entries[mae_auto.same_url(OCT)]
    assert bis["stare"] == "revizie" and Path(bis["fisier"]).parent.name == "revizii"
    assert (raw / bis["fisier"]).read_bytes() == b"%PDF-octombrie bis"
    assert first["stare"] == "copie" and Path(first["fisier"]).parent == Path(".")
    # PR-ul închis: ediția nu mai are referință, deci amândouă redevin candidați (o ambiguitate, nimic importat).
    args.deja = None
    assert mae_auto.run(args, site.get) == 1 and "AMBIGUITATE" in capsys.readouterr().out
    assert Path(mae_auto.read_ledger(ledger)[mae_auto.same_url(other)]["fisier"]).parent == Path(".")


def test_an_old_format_entry_is_asked_without_a_validator_and_completed(tmp_path):
    content, raw, ledger = setup(tmp_path)
    update_ledger(ledger, {SEPT: {"sha256": edition().sha256, "etag": '"e1"', "revalidat": "2026-11-01"}})
    site = Site({SEPT: b"%PDF-septembrie"})
    assert mae_auto.revalidate(site.get, content, raw, ledger, TODAY)[:2] == ([], set())
    assert site.asked == [(SEPT, {})]
    entry = mae_auto.read_ledger(ledger)[SEPT]
    assert entry["editia"] == "2026-09-30" and entry["stare"] == "copie" and (raw / entry["fisier"]).is_file()


@pytest.mark.parametrize("answer", [(503, {}, b""), (200, {}, b"<html>verificare</html>")])
def test_a_candidate_that_cannot_be_revalidated_is_not_imported_in_that_run(tmp_path, monkeypatch, capsys, answer):
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    site = Site()
    _real_discover(site.get, content, raw, ledger, TODAY, text_of)  # anunțul păstrează PDF-ul

    def get(url, headers):
        return answer if url == OCT else site.get(url, headers)

    args = _args(tmp_path, content, raw, ledger)
    assert mae_auto.run(args, get) == 1
    assert "nu importez nimic în această rulare" in capsys.readouterr().out
    assert not (content / "2026-10-31.yaml").exists() and args.manifest.read_text() == ""
    assert mae_auto.run(args, site.get) == 0 and (content / "2026-10-31.yaml").exists()  # data viitoare, da


def test_refiling_reads_the_entry_under_the_lock(tmp_path, monkeypatch):
    """Altă rulare scrie B la aceeași adresă chiar înainte ca `refile` să ia lacătul: se așază B, nu A."""
    content, raw, ledger = setup(tmp_path)
    _real_discover(Site().get, content, raw, ledger, TODAY, text_of)
    key = mae_auto.same_url(OCT)
    b_body = b"%PDF-octombrie, schimbat"
    b_sha = edition(body=b_body).sha256
    b_path = mae_auto.pdf_path(raw, "2026-10-31", b_sha, False)
    mae_auto.atomic_write(b_path, b_body)
    real_locked, done = mae_auto.locked, []

    @mae_auto.contextmanager
    def racing(path):
        if not done:
            done.append(1)
            with real_locked(path):
                entries = mae_auto.read_ledger(path)
                entries[key] |= {"sha256": b_sha, "fisier": str(b_path.relative_to(raw)), "etag": '"b"'}
                mae_auto.atomic_write(path, json.dumps({"adrese": entries}).encode())
        with real_locked(path):
            yield

    monkeypatch.setattr(mae_auto, "locked", racing)
    mae_auto.refile(raw, ledger, {date(2026, 10, 31): edition(body=b"%PDF-octombrie").sha256})
    entry = mae_auto.read_ledger(ledger)[key]
    assert entry["sha256"] == b_sha and entry["stare"] == "revizie"
    assert (raw / entry["fisier"]).read_bytes() == b_body and Path(entry["fisier"]).parent.name == "revizii"


def test_an_address_that_moves_to_the_next_edition_is_read_again(tmp_path, monkeypatch, capsys):
    content, raw, ledger = setup(tmp_path)
    monkeypatch.setattr(mae_auto, "check_b", lambda ed, pdf: (mae.ReadingCheck(passed=True), [], []))
    monkeypatch.setattr(mae, "read_pdf", lambda path, url, day: edition(
        date(2026, 11, 30) if b"noiembrie" in path.read_bytes() else date(2026, 10, 31), url, path.read_bytes(), None))
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    site = Site()
    _real_discover(site.get, content, raw, ledger, TODAY, text_of)  # octombrie, la OCT
    TEXTS[b"%PDF-noiembrie"] = title("30 noiembrie 2026")
    try:
        site.pdfs[OCT] = b"%PDF-noiembrie"
        assert mae_auto.run(_args(tmp_path, content, raw, ledger), site.get) == 0
    finally:
        del TEXTS[b"%PDF-noiembrie"]
    assert "nu mai dă această ediție: acum anexa (2026-11-30)" in capsys.readouterr().out
    assert (content / "2026-11-30.yaml").exists() and not (content / "2026-10-31.yaml").exists()
    assert mae_auto.read_ledger(ledger)[mae_auto.same_url(OCT)]["editia"] == "2026-11-30"


def test_incomplete_or_hand_broken_entries_are_revalidated_now(tmp_path):
    content, raw, ledger = setup(tmp_path)
    update_ledger(ledger, {SEPT: {"sha256": edition().sha256, "etag": '"e1"', "revalidat": TODAY.isoformat()}})
    site = Site({SEPT: b"%PDF-septembrie"})
    mae_auto.revalidate(site.get, content, raw, ledger, TODAY)
    assert site.asked == [(SEPT, {})]  # formatul vechi: revalidată azi, dar incompletă, deci întrebată acum
    update_ledger(ledger, {SEPT: {"revalidat": "ieri"}})
    site.asked.clear()
    assert mae_auto.revalidate(site.get, content, raw, ledger, TODAY)[:2] == ([], set())
    assert len(site.asked) == 1 and mae_auto.read_ledger(ledger)[SEPT]["revalidat"] == TODAY.isoformat()


def test_an_unrevalidated_edition_without_a_candidate_still_gives_a_nonzero_code(tmp_path, monkeypatch, capsys):
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    site = Site()
    _real_discover(site.get, content, raw, ledger, TODAY, text_of)
    (raw / mae_auto.read_ledger(ledger)[mae_auto.same_url(OCT)]["fisier"]).unlink()  # PDF-ul local pierdut

    def get(url, headers):
        return (503, {}, b"") if url == OCT else site.get(url, headers)

    args = _args(tmp_path, content, raw, ledger)
    assert mae_auto.run(args, get) == 1
    assert "nu importez nimic în această rulare" in capsys.readouterr().out and args.manifest.read_text() == ""


def test_a_candidate_written_by_another_run_after_revalidation_is_not_imported(tmp_path, monkeypatch, capsys):
    """Între revalidarea lui B și colectarea candidaților, altă rulare scrie A: A nu e confirmat, deci așteaptă."""
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    site = Site()
    key = mae_auto.same_url(OCT)
    stale = b"%PDF-octombrie, vechi"
    real = mae_auto.candidates

    def interleaved(*a, **k):
        path = mae_auto.pdf_path(raw, "2026-10-31", edition(body=stale).sha256, False)
        mae_auto.atomic_write(path, stale)
        update_ledger(ledger, {key: {"sha256": edition(body=stale).sha256,
                                              "fisier": str(path.relative_to(raw))}})
        return real(*a, **k)

    monkeypatch.setattr(mae_auto, "candidates", interleaved)
    args = _args(tmp_path, content, raw, ledger)
    assert mae_auto.run(args, site.get) == 1
    assert "nu importez nimic în această rulare" in capsys.readouterr().out
    assert not (content / "2026-10-31.yaml").exists()


def test_discovery_does_not_overwrite_an_address_another_run_wrote_meanwhile(tmp_path):
    content, raw, ledger = setup(tmp_path)
    site = Site()
    key = mae_auto.same_url(OCT)
    theirs = {"stare": "anexa", "editia": "2026-10-31", "sha256": "b" * 64, "adresa": OCT}

    def get(url, headers):
        if url == OCT:  # altă rulare termină aceeași adresă cât timp aceasta o descarcă
            update_ledger(ledger, {key: theirs})
        return site.get(url, headers)

    _, lines, _ = _real_discover(get, content, raw, ledger, TODAY, text_of)
    assert mae_auto.read_ledger(ledger)[key] == theirs
    assert any("altă rulare a scris adresa între timp" in line for line in lines)


def test_a_candidate_address_that_disappears_leaves_the_candidates(tmp_path, monkeypatch, capsys):
    """Anunțul păstrează octombrie la OCT; MAE mută fișierul la altă adresă, iar OCT dă 404: se importă de acolo."""
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    _real_discover(Site().get, content, raw, ledger, TODAY, text_of)
    moved = f"{BASE}octombrie_mutat_anexa_2.pdf"
    pdfs = {k: v for k, v in PDFS.items() if k != OCT} | {moved: b"%PDF-octombrie"}
    site = Site(pdfs, PAGE.replace("/sites/default/files/file/2026.11.12_rap_oct_ANEXA_2.pdf", moved))
    assert mae_auto.run(_args(tmp_path, content, raw, ledger), site.get) == 0
    out = capsys.readouterr().out
    assert "a dispărut (404)" in out and "2026-10-31: importată" in out
    assert mae_auto.read_ledger(ledger)[mae_auto.same_url(OCT)]["stare"] == "disparut"


def test_the_address_of_an_imported_edition_that_now_serves_something_else_is_an_open_revision(
        tmp_path, monkeypatch, capsys):
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    site = Site({**PDFS, SEPT: b"%PDF-raport 2"})  # alt document la adresa ediției publicate
    args = _args(tmp_path, content, raw, ledger)
    args.deja = [f"2026-10-31={edition(body=b'%PDF-octombrie').sha256}"]
    assert mae_auto.run(args, site.get) == 1
    assert mae_auto.run(args, site.get) == 1
    assert "2026-09-30: REVIZIE DESCHISĂ" in capsys.readouterr().out
    entry = mae_auto.read_ledger(ledger)[SEPT]
    assert entry["stare"] == "revizie" and entry["editia"] == "2026-09-30" and "citit acum ca neparsabil" in entry["motiv"]
    assert Path(entry["fisier"]).parent.name == "revizii" and not mae_auto.due(entry, raw, TODAY)


def test_a_lost_pdf_of_an_edition_in_a_pr_now_scanned_is_an_open_revision(tmp_path, monkeypatch, capsys):
    """Recuperarea unui PDF pierdut o face revalidarea, care știe ziua: o scanare la adresa ediției din PR e revizie."""
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    site = Site()
    args = _args(tmp_path, content, raw, ledger)
    args.deja = [f"2026-10-31={edition(body=b'%PDF-octombrie').sha256}"]
    assert mae_auto.run(args, site.get) == 0
    (raw / mae_auto.read_ledger(ledger)[mae_auto.same_url(OCT)]["fisier"]).unlink()
    site.pdfs[OCT] = b"%PDF-scanare"
    assert mae_auto.run(args, site.get) == 1
    assert mae_auto.run(args, site.get) == 1
    assert "2026-10-31: REVIZIE DESCHISĂ" in capsys.readouterr().out


def test_an_unreadable_revision_does_not_become_a_candidate_when_the_pr_closes(tmp_path, monkeypatch, capsys):
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    site = Site()
    args = _args(tmp_path, content, raw, ledger)
    args.deja = [f"2026-10-31={edition(body=b'%PDF-octombrie').sha256}"]
    assert mae_auto.run(args, site.get) == 0
    site.pdfs[OCT] = b"%PDF-scanare"
    update_ledger(ledger, {mae_auto.same_url(OCT): {"revalidat": "2026-01-01"}})
    assert mae_auto.run(args, site.get) == 1 and "REVIZIE DESCHISĂ" in capsys.readouterr().out
    # PR-ul închis; ediția validă apare la altă adresă: scanarea redevine „neparsabil”, se importă cealaltă.
    other = f"{BASE}octombrie_bis_anexa_2.pdf"
    site.pdfs[other] = b"%PDF-octombrie"
    site.page = PAGE + f'<a href="{other}">bis</a>'
    args.deja = None
    assert mae_auto.run(args, site.get) == 0
    assert "AMBIGUITATE" not in capsys.readouterr().out
    got = mae.MaeEdition(**yaml.safe_load((content / "2026-10-31.yaml").read_text()))
    assert got.sha256 == edition(body=b"%PDF-octombrie").sha256 and got.source.url.unicode_string() == other
    assert mae_auto.read_ledger(ledger)[mae_auto.same_url(OCT)]["stare"] == "neparsabil"


def test_the_reason_of_an_unreadable_revision_survives_the_weekly_revalidation(tmp_path):
    content, raw, ledger = setup(tmp_path)
    site = Site({SEPT: b"%PDF-raport 2"})
    mae_auto.revalidate(site.get, content, raw, ledger, TODAY)
    why = mae_auto.read_ledger(ledger)[SEPT]["motiv"]
    assert "citit acum ca" in why
    mae_auto.revalidate(site.get, content, raw, ledger, date(2026, 12, 11))  # 200, același conținut
    entry = mae_auto.read_ledger(ledger)[SEPT]
    assert entry["motiv"] == why and entry["revalidat"] == "2026-12-11"


def test_an_unreadable_revision_reopens_with_the_pr_and_stays_open_after_the_merge(tmp_path, monkeypatch, capsys):
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    oct_sha = edition(body=b"%PDF-octombrie").sha256
    site = Site()
    args = _args(tmp_path, content, raw, ledger)
    args.deja = [f"2026-10-31={oct_sha}"]
    assert mae_auto.run(args, site.get) == 0
    site.pdfs[OCT] = b"%PDF-scanare"
    update_ledger(ledger, {mae_auto.same_url(OCT): {"revalidat": "2026-01-01"}})
    assert mae_auto.run(args, site.get) == 1
    args.deja = ["2026-10-31=-"]  # PR închis, ramura încă există
    assert mae_auto.run(args, site.get) == 1
    assert mae_auto.read_ledger(ledger)[mae_auto.same_url(OCT)]["stare"] == "neparsabil"
    capsys.readouterr()
    args.deja = [f"2026-10-31={oct_sha}"]  # PR redeschis
    assert mae_auto.run(args, site.get) == 1
    assert "2026-10-31: REVIZIE DESCHISĂ" in capsys.readouterr().out
    entry = mae_auto.read_ledger(ledger)[mae_auto.same_url(OCT)]
    assert entry["stare"] == "revizie" and "citit acum ca neparsabil" in entry["motiv"]
    # Merge: ediția e pe main, de la acea adresă; serverul răspunde 304 la validator. Revizia rămâne deschisă.
    mae_auto.write(edition(date(2026, 10, 31), OCT, b"%PDF-octombrie"), content / "2026-10-31.yaml")
    args.deja = None

    def not_modified(url, headers):
        return (304, {}, b"") if headers.get("If-None-Match") else site.get(url, headers)

    for _ in range(2):
        assert mae_auto.run(args, not_modified) == 1
    assert "2026-10-31: REVIZIE DESCHISĂ" in capsys.readouterr().out


def test_a_vanished_address_that_comes_back_scanned_is_a_revision_of_an_edition_in_a_pr(tmp_path, monkeypatch, capsys):
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    _real_discover(Site().get, content, raw, ledger, TODAY, text_of)  # anunțul: octombrie la OCT
    gone = Site({k: v for k, v in PDFS.items() if k != OCT})
    args = _args(tmp_path, content, raw, ledger)
    assert mae_auto.run(args, gone.get) == 0
    key = mae_auto.same_url(OCT)
    assert mae_auto.read_ledger(ledger)[key]["stare"] == "disparut"
    args.deja = [f"2026-10-31={edition(body=b'%PDF-octombrie').sha256}"]  # PR de la altă adresă
    back = Site({**PDFS, OCT: b"%PDF-scanare"})
    for _ in range(2):
        assert mae_auto.run(args, back.get) == 1
    assert "2026-10-31: REVIZIE DESCHISĂ" in capsys.readouterr().out
    entry = mae_auto.read_ledger(ledger)[key]
    assert entry["stare"] == "revizie" and entry["citit"] == "neparsabil"
    assert Path(entry["fisier"]).parent.name == "revizii"


def test_a_response_over_the_limit_is_flagged_not_kept_and_the_run_fails(tmp_path, monkeypatch, capsys):
    import httpx

    class Big:
        status_code, headers = 200, {}

        def __init__(self, size):
            self.size = size

        def iter_bytes(self):
            sent = 0
            while sent < self.size:
                sent += 1024 * 1024
                yield b"%PDF-" + b"x" * (1024 * 1024 - 5)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    sizes = {mae.PAGE: 6 * 1024 * 1024, OCT: 51 * 1024 * 1024, SEPT: 2 * 1024 * 1024}
    monkeypatch.setattr(httpx, "stream", lambda method, url, **_: Big(sizes[url]))
    with pytest.raises(mae_auto.TooLarge, match="5 MB"):
        mae_auto.http_get(mae.PAGE, {})
    with pytest.raises(mae_auto.TooLarge, match="50 MB"):
        mae_auto.http_get(OCT, {})
    assert len(mae_auto.http_get(SEPT, {})[2]) == 2 * 1024 * 1024  # sub limită: întreg
    # În rulare: adresa e semnalată, nu păstrată și nu importată, iar codul e 1.
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    site = Site()

    def get(url, headers):
        if url == OCT:
            raise mae_auto.TooLarge(f"{url}: răspunsul depășește 50 MB")
        return site.get(url, headers)

    args = _args(tmp_path, content, raw, ledger)
    assert mae_auto.run(args, get) == 1
    out = capsys.readouterr().out
    assert f"{mae_auto.OVERSIZE}: {OCT}" in out and not (content / "2026-10-31.yaml").exists()
    assert mae_auto.same_url(OCT) not in mae_auto.read_ledger(ledger) and not list(raw.glob("2026-10-31-*.pdf"))


def test_a_scan_seen_first_by_the_announcement_reopens_as_a_revision_with_the_pr(tmp_path, monkeypatch, capsys):
    """Drumul A: adresa dispare, ediția intră în PR de la altă adresă, adresa reapare cu o scanare, iar anunțul
    (fără PR-uri) o vede primul: `--mae` o face revizie."""
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    _real_discover(Site().get, content, raw, ledger, TODAY, text_of)
    args = _args(tmp_path, content, raw, ledger)
    assert mae_auto.run(args, Site({k: v for k, v in PDFS.items() if k != OCT}).get) == 0  # OCT: 404, dispărută
    back = Site({**PDFS, OCT: b"%PDF-scanare"})
    _real_discover(back.get, content, raw, ledger, TODAY, text_of)  # anunțul vede primul reapariția
    key = mae_auto.same_url(OCT)
    assert mae_auto.read_ledger(ledger)[key]["citit"] == "neparsabil"
    args.deja = [f"2026-10-31={edition(body=b'%PDF-octombrie').sha256}"]
    for _ in range(2):
        assert mae_auto.run(args, back.get) == 1
    assert "2026-10-31: REVIZIE DESCHISĂ" in capsys.readouterr().out
    assert mae_auto.read_ledger(ledger)[key]["stare"] == "revizie"


def test_a_scan_that_appears_while_the_pr_is_closed_reopens_as_a_revision(tmp_path, monkeypatch, capsys):
    """Drumul B: PR deschis (adresa e copie), PR închis cu ramura păstrată (`=-`), scanarea apare, PR redeschis."""
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    oct_sha = edition(body=b"%PDF-octombrie").sha256
    site = Site()
    args = _args(tmp_path, content, raw, ledger)
    args.deja = [f"2026-10-31={oct_sha}"]
    assert mae_auto.run(args, site.get) == 0
    args.deja = ["2026-10-31=-"]
    site.pdfs[OCT] = b"%PDF-scanare"
    assert mae_auto.run(args, site.get) == 1  # blocată
    key = mae_auto.same_url(OCT)
    assert mae_auto.read_ledger(ledger)[key]["citit"] == "neparsabil"
    capsys.readouterr()
    args.deja = [f"2026-10-31={oct_sha}"]
    for _ in range(2):
        assert mae_auto.run(args, site.get) == 1
    assert "2026-10-31: REVIZIE DESCHISĂ" in capsys.readouterr().out


def test_a_local_candidate_over_the_limit_is_asked_again_without_a_validator(tmp_path, monkeypatch, capsys):
    """Un candidat păstrat înainte de limită, acum peste ea: nu se confirmă printr-un 304, ci se descarcă din nou."""
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    site = Site()
    _real_discover(site.get, content, raw, ledger, TODAY, text_of)  # octombrie păstrat, cu ETag
    monkeypatch.setattr(mae_auto, "PDF_LIMIT", 10)  # limita a venit după: fișierul local o depășește
    asked = []

    def get(url, headers):
        if url != OCT:
            return site.get(url, headers)
        asked.append(headers)
        if headers.get("If-None-Match"):
            return 304, {}, b""
        raise mae_auto.TooLarge(f"{url}: răspunsul depășește limita")

    args = _args(tmp_path, content, raw, ledger)
    assert mae_auto.run(args, get) == 1
    assert asked == [{}] and not (content / "2026-10-31.yaml").exists()
    assert f"{mae_auto.OVERSIZE}: {OCT}" in capsys.readouterr().out


def test_an_address_that_merely_contains_the_marker_does_not_fail_the_run(tmp_path, monkeypatch, capsys):
    content, raw, ledger = setup(tmp_path)
    _no_checks(monkeypatch)
    monkeypatch.setattr(mae_auto, "discover", lambda *a, **k: _real_discover(*a, text_of=text_of, **k))
    odd = f"{BASE}PREA MARE.pdf"
    args = _args(tmp_path, content, raw, ledger)
    assert mae_auto.run(args, Site(page=PAGE + f'<a href="{odd}">x</a>').get) == 0  # 404 la ea: se reîncearcă
    out = capsys.readouterr().out
    assert f"{odd}: răspuns 404" in out and "2026-10-31: importată" in out
