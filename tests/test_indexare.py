"""lastmod, dateModified și IndexNow: amprenta paginilor (pipeline/amprenta.py), finalizarea din deploy
(pipeline/indexare.py), pașii din workflow (scripts/indexare_deploy.sh) și workflow-urile care îi leagă."""

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml
from test_pipeline import CONTENT, DAY, _reg_bulk, _sanctions, _sanctions_report, _state_bulk, raw, statuses  # noqa: F401 (fixturi)

from pipeline import amprenta, build, content, indexare, run

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://stadiulazi.ro"
TODAY = date(2026, 12, 5)


# ---------------------------------------------------------------------------------------------------------------
# Amprenta pe site-ul construit din fixturi: aceleași date preluate în altă zi nu schimbă nicio pagină.

SHIFTED = {"retrieved", "scanned"}  # câmpurile pe care o preluare nouă, fără schimbări, le mută


def _shift(model, days: int):
    def walk(v):
        if isinstance(v, dict):
            return {k: (str(date.fromisoformat(x) + timedelta(days=days)) if k in SHIFTED and isinstance(x, str) else walk(x))
                    for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        return v
    return type(model).model_validate(walk(model.model_dump(mode="json")))


@pytest.fixture
def fixture_site(raw, statuses, tmp_path, monkeypatch):
    """build(zile): site-ul din fixturi, cu toate preluările mutate cu `zile`; întoarce dosarul și amprentele."""
    monkeypatch.setattr(build, "SITE_URL", BASE)
    monkeypatch.setattr(build, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(run, "TEXTS", tmp_path)
    report, case = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    brief = [{"number": "INFR(2026)0001", "state": "Austria", "type": "Bad application of regulations, Treaties and decisions"}]
    regulations = run.regulation_reports(_reg_bulk(raw, {"32019R0317": brief, "32023R1114": brief}), DAY, {})
    record = run.state_record(_state_bulk(raw), DAY, [report], regulations)

    def make(days: int = 0, report=report, name: str | None = None, regulations=regulations, glossary=glossary):
        monkeypatch.setattr(build, "SITE", tmp_path / (name or f"site{days}"))
        rep, regs, rec = _shift(report, days), [_shift(r, days) for r in regulations], _shift(record, days)
        site = build.build_site([rep], glossary, {}, _sanctions(case), regulations=regs, state=rec)
        pages = json.loads((site / indexare.FINGERPRINTS).read_text())["pagini"]
        return site, {u: e["h"] for u, e in pages.items()}

    make.report = report
    make.regulations = regulations
    return make


def test_a_regulation_lost_in_cellar_keeps_the_fingerprint_of_its_page(fixture_site):
    """Pagina păstrată spune alte zile, dar niciun conținut nou: amprenta (și lastmod) rămân, la pierdere și la revenire."""
    _, before = fixture_site(0)
    yesterday = DAY - timedelta(days=1)
    lost = [r.model_copy(update={"measures_retrieved": yesterday, "regulation": _shift(r.regulation, -1)}) for r in fixture_site.regulations]
    site, after = fixture_site(0, name="pierdut", regulations=lost)
    url = f"{BASE}/regulament/32023R1804/"
    assert "Măsurile naționale au fost căutate" in indexare.page_file(site, url, BASE).read_text()
    assert before == after


def _diff(site_a: Path, site_b: Path, url: str) -> list[str]:
    import difflib
    parts = [amprenta.parts(indexare.page_file(s, url, BASE).read_text(), s, BASE)[0] for s in (site_a, site_b)]
    return [x for x in difflib.unified_diff(*parts, lineterm="", n=0) if x[:1] in "+-" and x[:3] not in ("+++", "---")]


def test_the_same_data_retrieved_later_changes_no_page(fixture_site):
    site0, fp0 = fixture_site(0)
    site, fp = fixture_site(1)
    assert fp.keys() == fp0.keys()
    changed = [u for u in fp if fp[u] != fp0[u]]
    assert not changed, {u: _diff(site0, site, u)[:6] for u in changed}
    # După 40 de zile, singura schimbare e una reală: deciziile din fixturi ies din „recente” (30 de zile), deci
    # mențiunea „nou” / „decizie nouă” dispare, cu legenda ei. Orice alt rând diferit e o valoare volatilă nemarcată.
    site, fp = fixture_site(40)
    lines = [x for u in fp if fp[u] != fp0[u] for x in _diff(site0, site, u)]
    other = [x for x in lines if not (re.search(r"\bnou(ă)?\b|în ultimele 30 de zile", x) or re.fullmatch(r"\+\S.*: Aviz motivat", x))]
    assert lines and not other, other


def test_weekly_scan_day_of_a_closed_case_is_marked(fixture_site):
    """Fișa unui regulament a cărui procedură s-a închis de la verificarea săptămânală: o verificare nouă, cu
    aceeași situație, nu schimbă pagina; închiderea însăși o schimbă."""
    regs = fixture_site.regulations
    i = next(k for k, r in enumerate(regs) if r.regulation.celex == "32019R0317")
    reg = regs[i]
    assert "open_case" in reg.regulation.tracked and reg.scanned
    closed = reg.model_copy(update={"cases_fetched": True,
                                    "statuses": [s.model_copy(update={"cases": []}) for s in reg.statuses]})
    later = closed.model_copy(update={"scanned": closed.scanned + timedelta(days=1)})
    url = f"{BASE}/regulament/32019R0317/"
    _, fp_open = fixture_site(0, name="deschis", regulations=[*regs[:i], reg, *regs[i + 1:]])
    site, fp = fixture_site(0, name="inchis", regulations=[*regs[:i], closed, *regs[i + 1:]])
    _, fp_later = fixture_site(0, name="inchis-mai-tarziu", regulations=[*regs[:i], later, *regs[i + 1:]])
    # Fraza intră în amprentă: numai data din ea e marcată.
    page = indexare.page_file(site, url, BASE).read_text()
    assert any("între timp s-a închis" in x for x in amprenta.parts(page, site, BASE)[0])
    assert fp[url] == fp_later[url] != fp_open[url]


def test_glossary_dates_are_volatile_and_its_text_is_not(fixture_site, tmp_path):
    """Datele glosarului (`checked`, `regulation_checked`) sunt comune paginilor care îl citează (fișele
    directivelor, Metodologie, planșa stadiilor; fișele de regulament cu nota stadiului: test_pipeline.py,
    test_regulation_reports_and_pages): o reverificare doar de dată nu schimbă nicio pagină. O schimbare de text în
    glosar schimbă paginile care îl arată."""
    import yaml
    raw_glossary = yaml.safe_load((CONTENT / "glossary.yaml").read_text())

    def site_with(name, data):
        path = tmp_path / f"{name}.yaml"
        path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
        return fixture_site(0, name=name, glossary=content.load_glossary(path))

    site0, fp0 = fixture_site(0, name="glosar-0")
    later = {**raw_glossary, "checked": raw_glossary["checked"] + timedelta(days=1),
             "regulation_checked": raw_glossary["regulation_checked"] + timedelta(days=1)}
    site, fp = site_with("glosar-data", later)
    assert fp.keys() == fp0.keys()
    changed = [u for u in fp if fp[u] != fp0[u]]
    assert not changed, {u: _diff(site0, site, u)[:6] for u in changed}
    # Data chiar apare pe paginile cu glosar (deci testul nu trece în gol).
    celex = fixture_site.report.directive.celex
    for page in (f"directiva/{celex}", "metodologie", "infografice/cele-sapte-stadii"):
        a = (site0 / page / "index.html").read_text()
        b = (site / page / "index.html").read_text()
        assert a != b, page
    stages = {k: {**v, "explain": v["explain"] + " Text nou."} for k, v in raw_glossary["stages"].items()}
    _, fp_text = site_with("glosar-text", {**raw_glossary, "stages": stages})
    for page in (f"directiva/{celex}", "metodologie", "infografice/cele-sapte-stadii"):
        assert fp_text[f"{BASE}/{page}/"] != fp0[f"{BASE}/{page}/"], page
    terms = {k: {**v, "explain": v["explain"] + " Text nou."} for k, v in raw_glossary["terms"].items()}
    _, fp_terms = site_with("glosar-termeni", {**raw_glossary, "terms": terms})
    assert fp_terms[f"{BASE}/directiva/{celex}/"] != fp0[f"{BASE}/directiva/{celex}/"]


def test_a_csv_field_over_the_default_limit_is_read(tmp_path):
    """Un citat de termen mai lung decât limita implicită a modulului csv nu oprește build-ul."""
    import csv
    (tmp_path / "date").mkdir()
    (tmp_path / "date" / "x.json").write_text("{}")
    long = "a" * (csv.field_size_limit() + 1)
    with open(tmp_path / "date" / "x.csv", "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([["citat", "preluat_la"], [long, "2026-12-05"]])
    before = csv.field_size_limit()
    h, dataset = amprenta.fingerprint(PAGE.read_text(), tmp_path, BASE)
    assert dataset and csv.field_size_limit() == before
    assert amprenta._data_file(tmp_path / "date" / "x.csv") == f"citat\n{long}"


def test_today_passing_an_event_in_the_timeline_is_a_change(fixture_site):
    """Cronologia directivei: „Azi” trece de data de aplicare (20.11.2026), deci pagina se schimbă, exact atunci."""
    site0, fp0 = fixture_site(0)
    site, fp = fixture_site(50)
    celex = fixture_site.report.directive.celex
    url = f"{BASE}/directiva/{celex}/"
    assert fp[url] != fp0[url]
    assert any("Azi, după evenimentul" in line for line in _diff(site0, site, url))


def test_volatile_marks_are_in_the_built_pages(fixture_site):
    """Fiecare familie de marcaje apare în paginile construite, cu textul așteptat (ramura marcată există)."""
    from bs4 import BeautifulSoup
    site, _ = fixture_site(0)
    texts = []
    for page in site.rglob("index.html"):
        soup = BeautifulSoup(page.read_text(), "html.parser")
        texts += [" ".join(t.get_text(" ").split()) for t in soup.find_all(attrs={"data-volatil": True})]
    joined = "\n".join(texts)
    for expected in ("Date la", "preluat la", "Preluate la", "Ediția din"):
        assert expected in joined, expected
    celex = fixture_site.report.directive.celex
    pages = {p: BeautifulSoup((site / p / "index.html").read_text(), "html.parser")
             for p in (f"directiva/{celex}", "registru", "sanctiuni", "regulamente", "proceduri", "presa", "")}
    d = pages[f"directiva/{celex}"]
    assert d.select_one("li.cal-today[data-volatil]") and d.select_one("div.validity[data-volatil]")
    assert d.select_one("p.v-say span[data-volatil]").get_text().endswith("zile")
    counts = [x for x in pages["registru"].select(".ledger-deadline small") if x.get_text().startswith(("peste ", "acum "))]
    assert counts
    for small in counts:  # numărul e marcat, starea („peste”/„acum”) rămâne în amprentă
        spans = small.select("span[data-volatil]")
        assert len(spans) == 1 and small.get_text().split(" ", 1)[1] == spans[0].get_text(), small
        assert not re.search(r"\b(?:peste|acum)\b", spans[0].get_text()), small
    assert pages["presa"].select("p.fact span[data-volatil]")
    # Nimic din conținut nu e marcat: titlul, stadiul și sursele rămân în amprentă.
    for soup in pages.values():
        for tag in soup.find_all(attrs={"data-volatil": True}):
            assert not tag.find(["h1", "h2", "h3", "a", "table"]), tag
    # Reperul „Azi” și datele juridice ale benzii stau în afara marcajelor, ascunse.
    celex = fixture_site.report.directive.celex
    html = (site / "directiva" / celex / "index.html").read_text()
    assert re.search(r'<p class="cal-anchor" hidden>Azi, după evenimentul \d+</p>', html)
    assert '<p class="v-anchor" hidden>' in html


def test_pages_with_data_have_a_dataset(fixture_site):
    """Cele cinci tipuri de pagini cu date au Dataset în amprente: finalizarea le cere exact un bloc ld+json."""
    site, _ = fixture_site(0)
    pages = json.loads((site / indexare.FINGERPRINTS).read_text())["pagini"]
    celex = fixture_site.report.directive.celex
    for path in (f"directiva/{celex}/", "registru/", "regulamente/", "proceduri/", "regulament/32019R0317/"):
        assert pages[f"{BASE}/{path}"]["dataset"] is True, path
    assert pages[f"{BASE}/"]["dataset"] is False


def test_validity_band_threshold_and_legal_dates(raw, statuses):
    """Banda, randată din șablon: aceeași dată juridică de o parte și de alta a pragului de 15% (eticheta
    „adoptată” își schimbă locul) nu schimbă amprenta; altă dată de adoptare, da."""
    report, _ = _sanctions_report(raw, statuses)
    glossary = content.load_glossary(CONTENT / "glossary.yaml")
    d = report.directive

    def fp(signed, deadline, today):
        dd = d.model_copy(update={"signed": signed, "main_deadline": deadline})
        rep = _shift(report.model_copy(update={"directive": dd}), (today - DAY).days)
        html = build._env().get_template("directive.html").render(root="../../", **build._context(rep, glossary, {}))
        band = re.search(r'<div class="validity[^"]*"[^>]*>', html).group(0)
        return amprenta.fingerprint(html, Path("."), BASE)[0], band, html

    # 365 de zile, pragul de 15% la ~55; ambele zile departe de deciziile din fixturi (aceleași „recente”)
    # și fără vreun eveniment al cronologiei între ele.
    signed, deadline = date(2027, 1, 1), date(2028, 1, 1)
    early, late = fp(signed, deadline, date(2027, 1, 20)), fp(signed, deadline, date(2027, 3, 20))
    assert "adoptată 01.01.2027, azi" in early[2] and "adoptată 01.01.2027, azi" not in late[2]
    assert early[0] == late[0]
    assert fp(date(2027, 1, 2), deadline, date(2027, 3, 20))[0] != late[0]


def test_volatile_count_keeps_the_state():
    assert str(build.volatile_count("peste 12 zile")) == "peste <span data-volatil>12 zile</span>"
    assert str(build.volatile_count("acum 1 an și 2 luni")) == "acum <span data-volatil>1 an și 2 luni</span>"
    assert str(build.volatile_count("azi")) == "azi"
    marked = [amprenta.fingerprint(f"<html><body><p>{build.volatile_count(x)}</p></body></html>", Path("."), BASE)[0]
              for x in ("peste 2 zile", "peste 1 zi", "azi", "acum 1 zi", "acum 9 zile")]
    assert marked[0] == marked[1] != marked[2] != marked[3] == marked[4]


def test_monthly_recheck_dates_count_only_as_presence(tmp_path):
    def fp(value):
        (tmp_path / "date").mkdir(exist_ok=True)
        (tmp_path / "date" / "x.json").write_text(json.dumps({"regulament": {"text_indisponibil_la": value,
                                                                              "text_prea_mare_la": None}}))
        (tmp_path / "date" / "x.csv").write_text("a\n1\n")
        return amprenta.fingerprint(PAGE.read_text(), tmp_path, BASE)[0]
    assert fp("2026-11-01") == fp("2026-12-01") != fp(None)


def test_press_marks_only_the_retrieval_day(fixture_site):
    """La Presă se marchează numai ziua preluării din propozițiile care o pomenesc, nu și alte date egale cu ea."""
    from bs4 import BeautifulSoup
    site, _ = fixture_site(0)
    soup = BeautifulSoup((site / "presa" / "index.html").read_text(), "html.parser")
    facts = soup.select("p.fact")
    marked = [f for f in facts if f.select("span[data-volatil]")]
    assert marked and all(f.get_text().startswith(("La ", "De la începutul anului", "După registrul Comisiei Europene, consultat la ")) for f in marked)
    assert all(len(f.select("span[data-volatil]")) == 1 for f in marked)


@pytest.mark.parametrize("present", [(), ("scripts/indexare_deploy.sh",), ("pipeline/indexare.py",), "real"])
@pytest.mark.parametrize("mutat", ["", "da", "capcane"])
def test_keep_state_step(tmp_path, present, mutat):
    """Fără mutare (finalizarea sau mutarea au eșuat), pasul scoate manifestul și amprentele venite cu build-ul și pune
    rezerva, cu scripturile reale sau, dacă lipsește oricare dintre ele, pe ramura jq. După o mutare reușită nu
    atinge nimic."""
    step = _workflow_step("daily.yml", "Păstrează starea indexării")
    assert "if" not in step
    if present == "real":
        for rel in ("scripts/indexare_deploy.sh", "pipeline/indexare.py"):
            (tmp_path / "seo-tools" / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / rel, tmp_path / "seo-tools" / rel)
    for rel in () if present == "real" else present:  # un fișier fără celălalt: scriptul nu e ales
        (tmp_path / "seo-tools" / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "seo-tools" / rel).write_text("exit 1\n" if rel.endswith(".sh") else "raise SystemExit(1)\n")
    site = _mini_site(tmp_path, {})
    stale = _manifest({"/a/": ("2" * 16, "2026-10-01")})  # format valid, dar refuzat de finalizare (există deja)
    (site / indexare.MANIFEST).write_text(json.dumps(stale))
    with pytest.raises(indexare.Invalid, match="există deja"):
        indexare.finalize(site, tmp_path / "site-seo", None, TODAY, BASE)
    if mutat == "capcane":  # nume venite cu artefactul: manifestul ca director și vechiul nume de temporar
        (site / indexare.MANIFEST).unlink()
        (site / indexare.MANIFEST).mkdir()
        (site / indexare.MANIFEST / "x").write_text("{}")
        (site / ".indexare.json.tmp").mkdir()
        mutat = ""
    (tmp_path / "rt" / "rezerva").mkdir(parents=True)
    rezerva = _manifest({"/a/": ("1" * 16, "2026-11-01")})
    (tmp_path / "rt" / "rezerva" / "indexare.json").write_text(json.dumps(rezerva))
    env = {"PATH": os.environ["PATH"], "RUNNER_TEMP": str(tmp_path / "rt"), "STARE": "necunoscut", "BAZA": BASE,
           "MUTAT": mutat}
    r = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path, env=env, capture_output=True, text=True, check=False)  # noqa: S603, S607
    assert r.returncode == 0, r.stderr
    assert (site / indexare.MANIFEST).is_file() and not (site / indexare.MANIFEST).is_symlink()
    got = json.loads((site / indexare.MANIFEST).read_text())
    if mutat == "da":
        assert got == stale and (site / indexare.FINGERPRINTS).exists()
    else:
        assert got == rezerva
        assert not (site / indexare.FINGERPRINTS).exists()
    assert not [p for p in site.glob(".indexare*") if p.is_file()]  # niciun temporar al nostru rămas
    if mutat != "da":
        assert (site / indexare.MANIFEST).stat().st_mode & 0o777 == 0o644


def test_keep_state_step_is_the_same_in_both_workflows():
    daily = _workflow_step("daily.yml", "Păstrează starea indexării")
    publish = _workflow_step("publica.yml", "Păstrează starea indexării")
    assert publish["run"] == daily["run"] and publish["env"] == daily["env"]
    assert "steps.seo" not in publish.get("if", "")
    # Ramura fără scripturi verifică versiunea cu jq: aceeași cu cea a validatorului.
    assert f"(.versiune == {indexare.VERSIUNE})" in daily["run"]


def test_inside_mark_reads_the_open_elements():
    assert _inside_mark('<span data-volatil>x <i></i> la ')
    assert _inside_mark('<span data-volatil>x </b> la ')  # o închidere fără pereche nu golește stiva
    assert not _inside_mark('<span data-volatil>x</span> la ')
    assert _inside_mark('<p><span data-volatil>la <br> ')


def test_volatile_in_marks_only_a_whole_date():
    html = str(build.volatile_in("Termenul din 15 decembrie 2026; date la 5 decembrie 2026 <b>.", "5 decembrie 2026"))
    assert html == "Termenul din 15 decembrie 2026; date la <span data-volatil>5 decembrie 2026</span> &lt;b&gt;."


def test_a_real_change_changes_the_page_and_its_date(fixture_site):
    report = fixture_site.report
    site0, fp0 = fixture_site(0)
    d = report.directive
    changed = report.model_copy(update={"directive": d.model_copy(update={"short_name_ro": d.short_name_ro + " (nou)"})})
    site, fp = fixture_site(0, report=changed, name="changed")
    url = f"{BASE}/directiva/{d.celex}/"
    assert fp[url] != fp0[url]
    previous = {"versiune": 1, "amprenta_v": indexare.AMPRENTA_V,
                "pagini": {u: {"h": h, "lastmod": "2026-12-01"} for u, h in fp0.items()}}
    pages, state = indexare.lastmods(json.loads((site / indexare.FINGERPRINTS).read_text()), previous, TODAY)
    assert state == "valid" and pages[url]["lastmod"] == TODAY.isoformat()
    assert sum(1 for e in pages.values() if e["lastmod"] == TODAY.isoformat()) == sum(1 for u in fp if fp[u] != fp0[u])


# ---------------------------------------------------------------------------------------------------------------
# Versiunea amprentei: algoritmul și inventarul marcajelor sunt fixate împreună cu AMPRENTA_V.

PAGE = (ROOT / "tests" / "fixtures" / "amprenta" / "pagina.html")
# Când unul dintre aceste teste pică: regulile amprentei sau marcajele s-au schimbat. Crește AMPRENTA_V în
# pipeline/indexare.py (într-un PR fără alte schimbări de conținut: docs/operare.md, „Indexare”) și pune aici
# valorile noi, împreună cu noul AMPRENTA_V. Excepție: marcaje noi numai în șabloane sau ramuri de șablon noi (pagini
# care nu existau, ca fișele datate D-016) nu schimbă amprenta niciunei pagini publicate; atunci se schimbă numai
# INVENTORY_SHA. La fel la D-018: marcajul nou cuprinde numai text nou (data din banda de pe telefon), pe fișe al căror
# text se schimbă oricum cu adevărat; o migrare ar ascunde schimbarea. Marcajele vechi au rămas cum erau.
# Versiunea 2 (D-036, 2027-01-02): regulile și marcajele au rămas aceleași; meniul comun și-a schimbat o etichetă
# și ordinea, iar textul lui intră în amprenta fiecărei pagini: fără migrare, tot site-ul ar fi primit dată nouă.
PINNED = {2: "ec339777edf25894"}


def test_fingerprint_algorithm_is_pinned_to_its_version(tmp_path):
    (tmp_path / "date").mkdir()
    (tmp_path / "date" / "x.json").write_text('{"a": 1, "preluat_la": "2026-12-04", "b": [{"verificat_la": "x", "c": 2}]}')
    (tmp_path / "date" / "x.csv").write_text("a,preluat_la,b\n1,2026-12-04,2\n")
    h, dataset = amprenta.fingerprint(PAGE.read_text(), tmp_path, BASE)
    assert dataset
    assert (indexare.AMPRENTA_V, h) == (2, PINNED[2]), h


def _inventory() -> dict:
    """Fiecare marcaj, cu ce marchează: textul de după `data-volatil` și expresia filtrată cu volatile_*. Mutarea
    unui marcaj pe alt text schimbă inventarul; o schimbare de text în altă parte a rândului, nu."""
    marks = {}
    for p in sorted((ROOT / "templates").glob("*.html")):
        text = p.read_text()
        # De la începutul tagului marcat (cu condiția din el, de ex. rândul „Azi”) până la 120 de caractere după
        # marcaj, fără să treacă de capătul rândului.
        found = []
        for m in re.finditer("data-volatil", text):  # fiecare marcaj cu fereastra lui, chiar dacă se suprapun
            end = text.find("\n", m.end())
            found.append(text[text.rfind("<", 0, m.start()):min(m.end() + 120, len(text) if end < 0 else end)])
        found += [m.group(0) for m in re.finditer(r"\{\{[^{}]*\| volatile_\w+[^{}]*\}\}", text)]
        if found:
            marks[p.name] = found
    return {"sabloane": marks, "chei": sorted(indexare.VOLATILE_KEYS), "prezenta": sorted(indexare.PRESENCE_KEYS),
            "atribute": list(amprenta.ATTRS),
            "python": ["when (dovezile datate, Sancțiuni)", "volatile (propozițiile de la Presă)"]}


# Proceduri (D-023, 2026-12-12): ziua preluării registrului în nota despre art. 260 alin. (3), marcată ca volatilă;
# text nou, deci, ca la D-018, fără migrare. Înainte: Sancțiuni D-022 (9fb180010e2e7d2a), Sancțiuni R4 (a0ba634961875e06).
# Înainte: tabelul de lipit al pachetului (9c774bb2ebc04081, text nou).
# Înainte: lunile bilanțului anual (46651c9af0592082, 2026-12-17): pagina își schimbă oricum cifrele și textele, deci fără migrare.
# Înainte: cardul unei proceduri (D-024, 14d5829b901132b0, 2026-12-17): text nou pe proceduri/.
# Înainte: seria pe ani (D-025, 2f341359960f3319, 2026-12-17): marcaje numai în ramura unei fișe noi.
# Înainte: D-026 (dec18133c826d33f, 2026-12-20): ziua verificării regulamentelor și textele lunilor; fișele își schimbau oricum textul.
# D-028 (2026-12-21): cronologia procedurilor, text nou (data ediției, axa ei și zilele celor deschise); banda coperților din galerie
# a ieșit cu tot cu textul ei. Marcajele rămase sunt neschimbate, deci fără migrare.
# D-029 (2026-12-21, înainte 59c22b02c69b370f): marcaje numai în ramurile celor două fișe noi și, în galerie, ziua unei coperți
# cu altă zi decât ediția. Paginile existente își păstrează marcajele.
# Registrul Comisiei întârziat (2026-12-25, înainte 1d464121904ab17a): marcaje numai în ramurile unei ediții în care registrul
# nu a răspuns și date scrise prin filtre; într-o ediție obișnuită amprenta fiecărei pagini a rămas aceeași (comparate toate).
# Datele unui act pierdut de Cellar (2026-12-28, înainte 21838a4b8ce2b00c): ziua lor, în marcaje existente și numai când
# diferă de ediție; celelalte pagini își păstrează amprenta.
# Un regulament pierdut de Cellar (2026-12-28, înainte a8c42d1fdbac18c0): la fel; marcajele noi apar numai când măsurile sunt
# dintr-o zi anterioară, iar câmpul nou din JSON, ziua lor, este scos din amprentă.
# D-030 (2027-01-01, înainte fbabbfcf59b53653): etichetele lunilor bilanțului vin din build.month_state, în aceleași marcaje, iar
# afirmația lui marchează ziua registrului, nu a ediției (înainte, un registru întârziat îi schimba amprenta). Numai pagina
# bilanțului, al cărei text se schimbă oricum, deci fără migrare.
# D-031 (2027-01-01, înainte 8dd4f70f04a8d49a): un singur marcaj nou, ziua selecției din Registru de pe /presa/, numai pe text
# nou; /presa/, /proceduri/ și Acasă își schimbă oricum textul, celelalte pagini își păstrează amprenta (comparate toate).
# D-033–D-035 (2027-01-01, înainte 930c9e389244656c): marcaje noi numai pe textele pentru telefon (zilele surselor de pe Acasă,
# reperul unui act cu termenul în viitor, forma scurtă a benzii registrului). Acasă și cele 50 de fișe cu reperul nou își
# schimbă oricum textul; celelalte pagini, și cele cu banda, își păstrează amprenta (comparate toate), deci fără migrare.
INVENTORY_SHA = "507ba20161869714"


def test_volatile_inventory_is_pinned_to_the_fingerprint_version():
    got = hashlib.sha256(json.dumps(_inventory(), sort_keys=True).encode()).hexdigest()[:16]
    assert (indexare.AMPRENTA_V, got) == (2, INVENTORY_SHA), (got, _inventory())


# Plasa statică: o dată de preluare sau a ediției, scrisă într-un șablon de pagină fără marcaj pe același rând.
# Excepțiile au motivul lângă ele. Planșele (infografic*.html, _infografic.html) sunt imagini, nu pagini.
EXCEPTIONS = {
    # Cheia: fișierul și textul care se termină chiar cu expresia scutită; scutește numai acea apariție, nu
    # rândul întreg. Fiecare excepție trebuie să fie folosită (testul de mai jos pică la una rămasă fără obiect).
    ("proceduri.html", 'download="{{ r.anchor }}-{{ retrieved.isoformat() }}'): "numele fișierului descărcat, nu intră în amprentă",
    ("base.html", 'data-edition="{{ edition.isoformat() }}'): "atribut data-*, nu intră în amprentă",
    ("directive.html", '{% endif %}azi {{ r.retrieved | date_short }}'):
        "eticheta „azi” din banda de valabilitate, marcată întreagă pe rândul ei de deschidere",
    ("directive.html", 'MAE raportează, situația la {{ m.edition | date_ro }}'):
        "ediția raportului MAE: o ediție nouă e o schimbare reală",
    ("directive.html", '{{ ruling(dec, r.retrieved, withdrawal(c, dec)) }}'): "apelul macroului; textul e marcat în macro",
    ("directive.html", 'ro_lead.number if ro_lead else "această directivă", quick_dates, deadline_src) }}'): "apelul macroului; textul e marcat în macro",
    ("directive.html", 'Raportarea MAE, situația la {{ m.edition | date_ro }}'): "ediția raportului MAE, în lista surselor",
    ("proceduri.html", 'În {{ retrieved.year }}'): "anul: schimbarea anului e reală",
    # Ediția cu registrul Comisiei întârziat (2026-12-25): zilele celor două surse în textul alternativ al unei imagini.
    ("directive.html", 'celorlalte 26 de state după registrul Comisiei Europene{% if late_register or r.act_day != r.retrieved %}.{{ r.act_day | date_alt(r.register_day) }}'):
        "og:image:alt, nu intră în amprentă",
    ("directive.html", 'ca pagină la mărime reală{% if late_register or r.act_day != r.retrieved %}.{{ r.act_day | date_alt(r.register_day) }}'): "aria-label, nu intră în amprentă",
    ("regulament.html", 'termenele înregistrate în EUR-Lex{% endif %}{% if late_register or r.act_day != r.retrieved %}.{{ r.act_day | date_alt(r.checked_day) }}'):
        "og:image:alt, nu intră în amprentă",
    ("regulament.html", 'ca pagină la mărime reală{% if late_register or r.act_day != r.retrieved %}.{{ r.act_day | date_alt(r.checked_day) }}'): "aria-label, nu intră în amprentă",
    ("infografic-fisa.html", '{{ retrieved | date_alt }}'): "alt, nu intră în amprentă",
}
DATED = re.compile(r"\b(?:r\.)?(?:retrieved|edition|scanned|register_day|late_register|act_day|measures_day|checked_day)\b")


def _inside_mark(before: str) -> bool:
    """Textul de pe rând dinaintea expresiei lasă deschis un element marcat `data-volatil` (fără tagurile goale
    și cele care se închid singure)."""
    tail = before[before.rfind("<"):] if "<" in before else ""
    if ">" not in tail and "data-volatil" in tail:  # expresia e chiar în atributele unui tag marcat
        return True
    stack = []
    for m in re.finditer(r"<(/?)([a-z0-9]+)\b[^>]*>", before):
        closing, name = m.group(1), m.group(2)
        if name in ("br", "img", "input", "meta", "link") and not closing:
            continue
        if closing:
            if any(n == name for n, _ in stack):  # o închidere fără pereche pe rând nu golește stiva
                while stack.pop()[0] != name:
                    pass
        else:
            stack.append((name, "data-volatil" in m.group(0)))
    return any(marked for _, marked in stack)


def _unmarked_dated(name: str, text: str) -> tuple[list[str], set]:
    """Expresiile cu o dată de preluare sau a ediției, nemarcate, dintr-un șablon; și excepțiile folosite."""
    missing, used = [], set()
    for n, line in enumerate(text.splitlines(), 1):
        for m in re.finditer(r"\{\{[^}]*\}\}", line):
            expr = m.group(0)
            if not DATED.search(expr) or "volatile_" in expr or _inside_mark(line[:m.start()]):
                continue
            hit = [k for k in EXCEPTIONS if k[0] == name and line[:m.end()].endswith(k[1])]
            if hit:
                used.update(hit)
            else:
                missing.append(f"{n}: {expr}")
    return missing, used


def test_dated_values_in_page_templates_are_marked():
    missing, used = [], set()
    for path in sorted((ROOT / "templates").glob("*.html")):
        if path.name.startswith(("infografic-", "_infografic")) and path.name != "infografic-fisa.html":
            continue  # planșele (imagini PNG), nu pagini
        found, hits = _unmarked_dated(path.name, path.read_text())
        missing += [f"{path.name}:{x}" for x in found]
        used |= hits
    assert not missing, missing
    assert used == set(EXCEPTIONS), set(EXCEPTIONS) - used


def test_an_exception_covers_only_its_own_expression():
    """Aceeași dată, o dată în span-ul marcat și o dată după el: a doua e prinsă, chiar pe un rând cu excepție."""
    line = ('<span data-volatil>la {{ r.retrieved | date_ro }}</span> și {{ r.retrieved | date_ro }} '
            'MAE raportează, situația la {{ m.edition | date_ro }}')
    missing, _ = _unmarked_dated("directive.html", line)
    assert missing == ["1: {{ r.retrieved | date_ro }}"]
    # O excepție e a fișierului ei: același text în alt șablon e prins.
    assert _unmarked_dated("proceduri.html", "<p>În {{ retrieved.year }} x</p>")[0] == []
    assert _unmarked_dated("index.html", "<p>În {{ retrieved.year }} x</p>")[0] == ["1: {{ retrieved.year }}"]
    assert _inside_mark('<time data-volatil datetime="')

# ---------------------------------------------------------------------------------------------------------------
# Finalizarea (pipeline/indexare.py), pe un site mic scris de mână.

HOME = ('<!DOCTYPE html><html><head><title>Acasă</title><script type="application/ld+json">'
        '{"@context":"https://schema.org","@graph":[{"@type":"WebSite","name":"x"},{"@type":"Organization","name":"y"}]}'
        '</script></head><body><main><p>Acasă</p></main></body></html>\n')


def _dataset_html(name: str) -> str:
    ld = indexare.json_text({"@context": "https://schema.org", "@graph": [
        {"@type": "BreadcrumbList", "itemListElement": []},
        {"@type": "Dataset", "name": name, "publisher": {"@type": "Organization", "name": "y"},
         "license": "https://creativecommons.org/licenses/by/4.0/", "distribution": []}]})
    return (f'<!DOCTYPE html><html><head><title>{name}</title><script type="application/ld+json">{ld}</script>'
            f'</head><body><main><p>{name} &lt; „ș”</p></main></body></html>\n')


def _mini_site(root: Path, hashes: dict[str, str]) -> Path:
    site = root / "site"
    (site / "a").mkdir(parents=True)
    (site / "b").mkdir()
    (site / "index.html").write_text(HOME)
    (site / "a" / "index.html").write_text(_dataset_html("A"))
    (site / "b" / "index.html").write_text(_dataset_html("B"))
    (site / "versiune.json").write_text('{"rulare": 1}')
    urls = [f"{BASE}/", f"{BASE}/a/", f"{BASE}/b/"]
    (site / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                                      + "".join(f"  <url><loc>{u}</loc></url>\n" for u in urls) + "</urlset>\n")
    fp = {"versiune": 1, "amprenta_v": indexare.AMPRENTA_V,
          "pagini": {u: {"h": hashes.get(u, "0" * 16), "dataset": u != f"{BASE}/"} for u in urls}}
    (site / indexare.FINGERPRINTS).write_text(json.dumps(fp))
    return site


def _manifest(pages: dict, v: int = indexare.AMPRENTA_V) -> dict:
    pages = {"/": ("0" * 16, None), **pages}  # Acasă e în orice manifest valid
    return {"versiune": 1, "amprenta_v": v, "pagini": {f"{BASE}{u}": {"h": h, "lastmod": lm} for u, (h, lm) in pages.items()}}


def test_first_publication_has_no_dates(tmp_path):
    site = _mini_site(tmp_path, {})
    manifest, state, urls = indexare.finalize(site, tmp_path / "site-seo", None, TODAY, BASE)
    assert state == "absent" and urls == []
    assert all(e["lastmod"] is None for e in manifest["pagini"].values())
    cand = tmp_path / "site-seo"
    assert "<lastmod>" not in (cand / "sitemap.xml").read_text()
    assert "dateModified" not in (cand / "a" / "index.html").read_text()
    assert not (cand / indexare.FINGERPRINTS).exists() and (site / indexare.FINGERPRINTS).exists()
    assert json.loads((cand / indexare.MANIFEST).read_text()) == manifest


def test_unchanged_pages_keep_their_date_and_changed_ones_get_today(tmp_path):
    site = _mini_site(tmp_path, {f"{BASE}/": "1" * 16, f"{BASE}/a/": "2" * 16, f"{BASE}/b/": "9" * 16})
    previous = _manifest({"/": ("1" * 16, "2026-11-01"), "/a/": ("2" * 16, None), "/b/": ("3" * 16, "2026-11-02"),
                          "/gone/": ("4" * 16, "2026-11-03")})
    manifest, state, urls = indexare.finalize(site, tmp_path / "site-seo", previous, TODAY, BASE)
    assert state == "valid"
    lm = {u.removeprefix(BASE): e["lastmod"] for u, e in manifest["pagini"].items()}
    assert lm == {"/": "2026-11-01", "/a/": None, "/b/": "2026-12-05"}
    assert urls == [f"{BASE}/b/", f"{BASE}/gone/"]  # schimbată și dispărută
    cand = tmp_path / "site-seo"
    sitemap = (cand / "sitemap.xml").read_text()
    assert f"<loc>{BASE}/</loc><lastmod>2026-11-01</lastmod>" in sitemap
    assert f"  <url><loc>{BASE}/a/</loc></url>\n" in sitemap
    # Pe pagina cu Dataset se schimbă numai dateModified; Acasă rămâne identică, octet cu octet.
    before, after = (site / "b" / "index.html").read_text(), (cand / "b" / "index.html").read_text()
    assert after.replace(',"dateModified":"2026-12-05"', "") == before
    assert '"publisher":{"@type":"Organization","name":"y"},"dateModified":"2026-12-05"' in after
    assert (cand / "index.html").read_text() == HOME
    assert (cand / "a" / "index.html").read_text() == (site / "a" / "index.html").read_text()


@pytest.mark.parametrize("step", [-1, 1])
def test_a_new_fingerprint_version_keeps_dates_and_announces_nothing(tmp_path, step):
    site = _mini_site(tmp_path, {f"{BASE}/a/": "2" * 16})
    previous = _manifest({"/a/": ("5" * 16, "2026-11-01")}, v=indexare.AMPRENTA_V + step)
    manifest, state, urls = indexare.finalize(site, tmp_path / "site-seo", previous, TODAY, BASE)
    assert state == "migrare" and urls == []
    assert manifest["pagini"][f"{BASE}/a/"]["lastmod"] == "2026-11-01"
    assert manifest["pagini"][f"{BASE}/b/"]["lastmod"] == "2026-12-05"  # adresă nouă


def test_finalization_is_all_or_nothing(tmp_path):
    site = _mini_site(tmp_path, {})
    page = site / "b" / "index.html"
    page.write_text(page.read_text().replace("</head>", '<script type="application/ld+json">{}</script></head>'))
    before = {p: p.read_bytes() for p in site.rglob("*") if p.is_file()}
    with pytest.raises(indexare.Invalid, match="2 blocuri"):
        indexare.finalize(site, tmp_path / "site-seo", None, TODAY, BASE)
    assert not (tmp_path / "site-seo").exists()
    assert before == {p: p.read_bytes() for p in site.rglob("*") if p.is_file()}


def test_finalizer_refuses_symlinks_and_a_bad_sitemap(tmp_path):
    site = _mini_site(tmp_path / "1", {})
    outside = tmp_path / "1" / "afara.html"
    outside.write_text(_dataset_html("X"))
    (site / "b" / "index.html").unlink()
    (site / "b" / "index.html").symlink_to(outside)
    with pytest.raises(indexare.Invalid, match="legătură"):
        indexare.finalize(site, tmp_path / "1" / "site-seo", None, TODAY, BASE)
    assert outside.read_text() == _dataset_html("X") and not (tmp_path / "1" / "site-seo").exists()
    site = _mini_site(tmp_path / "2", {})
    sm = site / "sitemap.xml"
    sm.write_text(sm.read_text().replace(f"<loc>{BASE}/b/</loc>", f"<loc>{BASE}/a/</loc>"))  # /a/ de două ori, /b/ lipsă
    with pytest.raises(indexare.Invalid, match="repetată"):
        indexare.finalize(site, tmp_path / "2" / "site-seo", None, TODAY, BASE)


@pytest.mark.parametrize("rel", ["index.html", "a/index.html"])
def test_finalizer_refuses_a_missing_page(tmp_path, rel):
    """O pagină din amprente fără fișier (cu sau fără Dataset) nu primește lastmod și nu se anunță."""
    site = _mini_site(tmp_path, {})
    (site / rel).unlink()
    with pytest.raises(indexare.Invalid, match="lipsește"):
        indexare.finalize(site, tmp_path / "site-seo", None, TODAY, BASE)
    assert not (tmp_path / "site-seo").exists()


def test_finalizer_refuses_a_manifest_the_next_run_could_not_read(tmp_path, monkeypatch):
    """Limita de citire se aplică și la scriere: o stare anterioară care se citește, dar al cărei urmaș (cu date)
    ar trece de limită, rămâne cea publicată (pe traseul de păstrare), nu una pe care rularea următoare ar refuza-o."""
    site = _mini_site(tmp_path, {})
    fp = site / indexare.FINGERPRINTS  # compacte, ca în build
    fp.write_text(json.dumps(json.loads(fp.read_text()), separators=(",", ":")))
    previous = _manifest({"/a/": ("1" * 16, None), "/b/": ("1" * 16, None)})
    previous["pagini"][f"{BASE}/"]["h"] = "1" * 16  # toate trei se schimbă, deci primesc data de azi
    served = tmp_path / "servit.json"
    served.write_text(json.dumps(previous, separators=(",", ":")))
    monkeypatch.setattr(indexare, "MAX_BYTES", max(served.stat().st_size, fp.stat().st_size))
    assert indexare.load(served, BASE, TODAY) == previous  # starea anterioară încape și se citește
    with pytest.raises(indexare.Invalid, match="prea mare"):
        indexare.finalize(site, tmp_path / "site-seo", indexare.load(served, BASE, TODAY), TODAY, BASE)
    assert not (tmp_path / "site-seo").exists()


def test_finalizer_refuses_an_existing_manifest_or_link(tmp_path):
    """indexare.json se scrie cu creare exclusivă: o legătură cu acest nume, venită din site, nu e urmată."""
    site = _mini_site(tmp_path, {})
    target = tmp_path / "tinta.json"
    target.write_text("neatins")
    (site / indexare.MANIFEST).symlink_to(target)
    with pytest.raises(indexare.Invalid, match="există deja"):
        indexare.finalize(site, tmp_path / "site-seo", None, TODAY, BASE)
    assert target.read_text() == "neatins" and not (tmp_path / "site-seo").exists()


@pytest.mark.parametrize(("extra", "error"), [
    (f"\t<url><loc>{BASE}/b/</loc></url>\n", "elemente <url>"),
    (f"  <url>\n    <loc>{BASE}/c/</loc>\n  </url>\n", "elemente <url>"),
    ("  <url><loc>", "nu e XML"),
])
def test_every_sitemap_url_must_get_its_lastmod(tmp_path, extra, error):
    """Un <url> în plus, scris altfel (alt spațiu, alt rând), nu trece neobservat: parserul XML numără toate
    elementele; un sitemap stricat dă Invalid, nu o excepție a parserului."""
    site = _mini_site(tmp_path, {})
    sm = site / "sitemap.xml"
    sm.write_text(sm.read_text().replace("</urlset>", extra + "</urlset>"))
    with pytest.raises(indexare.Invalid, match=error):
        indexare.finalize(site, tmp_path / "site-seo", None, TODAY, BASE)
    assert not (tmp_path / "site-seo").exists()


def test_fingerprints_are_validated_in_the_build(tmp_path):
    """O adresă în afara regulii oprește build-ul (în CI-ul PR-ului), nu finalizarea din deploy."""
    site = _mini_site(tmp_path, {})
    (site / "a(1)").mkdir()
    (site / "a(1)" / "index.html").write_text(_dataset_html("C"))
    with pytest.raises(indexare.Invalid, match="adresă invalidă"):
        amprenta.write_fingerprints(site, [f"{BASE}/", f"{BASE}/a(1)/"], BASE)


def _ok(**pages) -> dict:
    """Un manifest valid (cu Acasă), cu paginile date în plus: fiecare caz schimbă un singur lucru."""
    return {"versiune": 1, "amprenta_v": 1, "pagini": {f"{BASE}/": {"h": "0" * 16, "lastmod": None}, **pages}}


@pytest.mark.parametrize(("bad", "reason"), [
    ({"versiune": 1, "pagini": {"x": 7}}, "amprenta_v lipsește"),
    ({**_ok(), "versiune": 2}, "versiune necunoscută"),
    (_ok(**{f"{BASE}/a/": {"h": "z" * 16, "lastmod": None}}), "amprentă invalidă"),
    (_ok(**{f"{BASE}/a/": {"h": "0" * 16, "lastmod": "2027-01-01"}}), "dată"),
    (_ok(**{"https://altul.ro/a/": {"h": "0" * 16, "lastmod": None}}), "adresă invalidă"),
    ({**_ok(), "amprenta_v": True}, "amprenta_v lipsește sau nu e un întreg"),
    ({**_ok(), "versiune": True}, "versiune lipsește sau nu e un întreg"),
    ({"versiune": 1, "amprenta_v": 1, "pagini": {}}, "lipsește prima pagină"),
    (_ok(**{f"{BASE}/a/../../x/": {"h": "0" * 16, "lastmod": None}}), "adresă invalidă"),
    (_ok(**{f"{BASE}//etc/": {"h": "0" * 16, "lastmod": None}}), "adresă invalidă"),
    (_ok(**{f"{BASE}/a": {"h": "0" * 16, "lastmod": None}}), "adresă invalidă"),
    (_ok(**{f"{BASE}/a/": {"h": "0" * 16, "lastmod": None, "x": 1}}), "câmpuri neașteptate"),
])
def test_invalid_states_are_refused(bad, reason):
    indexare.validate(_ok(), BASE, TODAY)  # baza fiecărui caz e validă
    with pytest.raises(indexare.Invalid, match=reason):
        indexare.validate(bad, BASE, TODAY)


def _main(tmp_path, stare, served=None, rezerva=None):
    site = _mini_site(tmp_path, {f"{BASE}/a/": "2" * 16})
    args = ["finalizeaza", "--site", str(site), "--candidat", str(tmp_path / "site-seo"), "--stare", stare,
            "--azi", TODAY.isoformat(), "--baza", BASE, "--lista", str(tmp_path / "lista.json")]
    for flag, value, name in (("--anterior", served, "servit.json"), ("--rezerva", rezerva, "rezerva.json")):
        path = tmp_path / name
        if value is not None:
            path.write_text(json.dumps(value))
        args += [flag, str(path)]
    out = tmp_path / "output"
    os.environ["GITHUB_OUTPUT"] = str(out)
    try:
        assert indexare.main(args) == 0
    finally:
        del os.environ["GITHUB_OUTPUT"]
    return dict(line.split("=", 1) for line in out.read_text().split()), json.loads((tmp_path / "lista.json").read_text())


def test_main_paths(tmp_path):
    served = _manifest({"/a/": ("1" * 16, "2026-11-01"), "/b/": ("0" * 16, "2026-11-01"), "/": ("0" * 16, None)})
    out, urls = _main(tmp_path / "1", "valid", served)
    assert out["stare_finala"] == "valid" and urls == [f"{BASE}/a/"]
    # Starea servită nu se poate citi: rezerva dă datele, IndexNow nu primește nimic.
    out, urls = _main(tmp_path / "2", "necunoscut", rezerva=served)
    assert (out["stare_finala"], urls) == ("degradat", [])
    manifest = json.loads((tmp_path / "2" / "site-seo" / indexare.MANIFEST).read_text())
    assert manifest["pagini"][f"{BASE}/b/"]["lastmod"] == "2026-11-01"
    # Un JSON bine format, dar invalid: nu se folosește (nici ca rezervă).
    out, urls = _main(tmp_path / "3", "valid", {"versiune": 1, "pagini": {"x": 7}}, {"versiune": 1, "pagini": {"x": 7}})
    assert (out["stare_finala"], urls) == ("degradat", [])
    for i, bad in enumerate(({"versiune": 1, "amprenta_v": indexare.AMPRENTA_V, "pagini": {}},
                             {**served, "versiune": True})):
        out, urls = _main(tmp_path / f"3{i}", "valid", bad, served)
        assert (out["stare_finala"], urls) == ("degradat", [])
        manifest = json.loads((tmp_path / f"3{i}" / "site-seo" / indexare.MANIFEST).read_text())
        assert manifest["pagini"][f"{BASE}/b/"]["lastmod"] == "2026-11-01"  # din rezervă, nu „azi” peste tot
    out, urls = _main(tmp_path / "4", "absent")
    assert (out["stare_finala"], urls) == ("absent", [])
    # Rezerva lipsă nu e eroare.
    out, urls = _main(tmp_path / "5", "necunoscut")
    assert (out["stare_finala"], urls) == ("degradat", [])


# ---------------------------------------------------------------------------------------------------------------
# Rularea izolată din deploy: numai biblioteca standard, ca script, dintr-un dosar gol.

def test_finalizer_imports_only_the_standard_library():
    tree = ast.parse((ROOT / "pipeline" / "indexare.py").read_text())
    names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) if n.level == 0}
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level]
    assert names <= sys.stdlib_module_names, names - sys.stdlib_module_names


def test_finalizer_runs_alone_as_in_deploy(tmp_path):
    tools = tmp_path / "seo-tools" / "pipeline"
    tools.mkdir(parents=True)
    shutil.copy(ROOT / "pipeline" / "indexare.py", tools)
    _mini_site(tmp_path, {})
    env = {"PATH": os.environ["PATH"], "GITHUB_OUTPUT": str(tmp_path / "out")}
    r = subprocess.run(["python3", "-I", "seo-tools/pipeline/indexare.py", "finalizeaza", "--site", "site",  # noqa: S603, S607
                        "--candidat", "site-seo", "--stare", "absent", "--azi", TODAY.isoformat(), "--baza", BASE,
                        "--lista", "lista.json"], cwd=tmp_path, env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "site-seo" / indexare.MANIFEST).is_file()
    assert "stare_finala=absent" in (tmp_path / "out").read_text()


# ---------------------------------------------------------------------------------------------------------------
# IndexNow

class _Resp:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_indexnow_batches_and_codes():
    sent = []

    def opener(req, timeout):
        body = json.loads(req.data)
        sent.append(body)
        assert req.full_url == indexare.INDEXNOW and req.get_method() == "POST"
        assert body["host"] == "stadiulazi.ro" and body["keyLocation"] == f"{BASE}/{'k' * 32}.txt"
        if len(sent) == 2:
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
        return _Resp(202)

    urls = [f"{BASE}/p{i}/" for i in range(10_001)]
    assert indexare.submit(urls, "k" * 32, BASE, opener=opener) == [202, 429]
    assert [len(b["urlList"]) for b in sent] == [10_000, 1]
    with pytest.raises(indexare.Invalid):
        indexare.submit(urls, "scurt", BASE, opener=opener)


def test_indexnow_without_a_key_sends_nothing(tmp_path, monkeypatch, capsys):
    (tmp_path / "lista.json").write_text(json.dumps([f"{BASE}/a/"]))
    monkeypatch.setattr(indexare, "submit", lambda *a, **k: pytest.fail("trimis fără cheie"))
    for key in (None, "", "cheie cu spații", "x" * 129):
        if key is None:
            monkeypatch.delenv("INDEXNOW_KEY", raising=False)
        else:
            monkeypatch.setenv("INDEXNOW_KEY", key)
        assert indexare.main(["trimite", "--lista", str(tmp_path / "lista.json"), "--baza", BASE]) == 0
    assert "INDEXNOW_KEY lipsește" in capsys.readouterr().out
    # O listă cu adrese din afara site-ului e refuzată.
    monkeypatch.setenv("INDEXNOW_KEY", "a" * 32)
    (tmp_path / "lista.json").write_text(json.dumps(["https://altul.ro/a/"]))
    with pytest.raises(indexare.Invalid):
        indexare.main(["trimite", "--lista", str(tmp_path / "lista.json"), "--baza", BASE])


# ---------------------------------------------------------------------------------------------------------------
# scripts/indexare_deploy.sh, cu `curl` și `mv` simulate unde e nevoie.

SCRIPT = ROOT / "scripts" / "indexare_deploy.sh"
FAKE_CURL = r'''#!/usr/bin/env bash
# Răspunsurile vin în ordine din $FAKE_CODES (unul pe apel); 200 scrie $FAKE_BODY în fișierul de la -o.
n=$(cat "$FAKE_N" 2>/dev/null || echo 0); echo $((n + 1)) > "$FAKE_N"
code=$(sed -n "$((n + 1))p" "$FAKE_CODES")
out=""; while [ $# -gt 0 ]; do if [ "$1" = -o ]; then out=$2; shift; fi; shift; done
[ "$code" = 200 ] && [ -n "$out" ] && cp "$FAKE_BODY" "$out"
[ "$code" = 000 ] && exit 28
printf '%s' "$code"
'''


def _deploy_env(tmp_path, **extra):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    env = {"PATH": f"{bindir}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(tmp_path / "out"), "AZI": TODAY.isoformat(),
           "BAZA": BASE, "SITE": "https://x.pages.dev", "PAUSE": "0"}
    env.update(extra)
    return env


def _sh(tmp_path, env, *args):
    return subprocess.run(["bash", str(SCRIPT), *args], cwd=tmp_path, env=env, capture_output=True, text=True, check=False)  # noqa: S603, S607


def _outputs(tmp_path):
    path = tmp_path / "out"
    return dict(line.split("=", 1) for line in path.read_text().split()) if path.exists() else {}


@pytest.mark.parametrize(("codes", "stare", "has_file"), [
    (["200"], "valid", True), (["404"], "absent", False), (["503", "000", "200"], "valid", True),
    (["503", "503", "503"], "necunoscut", False),
])
def test_read_served_state(tmp_path, codes, stare, has_file):
    env = _deploy_env(tmp_path, FAKE_CODES=str(tmp_path / "codes"), FAKE_N=str(tmp_path / "n"), FAKE_BODY=str(tmp_path / "body"))
    (tmp_path / "codes").write_text("\n".join(codes) + "\n")
    (tmp_path / "body").write_text('{"versiune":1}')
    curl = tmp_path / "bin" / "curl"
    curl.write_text(FAKE_CURL)
    curl.chmod(0o755)
    r = _sh(tmp_path, env, "citeste", str(tmp_path / "servit" / "indexare.json"))
    assert r.returncode == 0, r.stderr
    assert _outputs(tmp_path) == {"stare": stare}
    assert (tmp_path / "servit" / "indexare.json").exists() == has_file


def _candidate(tmp_path):
    site = _mini_site(tmp_path, {})
    indexare.finalize(site, tmp_path / "site-seo", None, TODAY, BASE)
    return site


GNU_MV = subprocess.run(["mv", "--version"], capture_output=True, text=True, check=False).returncode == 0  # noqa: S603, S607
needs_gnu_mv = pytest.mark.skipif(not GNU_MV, reason="mv -T e din GNU coreutils (runner-ul Ubuntu); macOS nu îl are")


@needs_gnu_mv
def test_apply_moves_the_candidate(tmp_path):
    _candidate(tmp_path)
    r = _sh(tmp_path, _deploy_env(tmp_path), "aplica")
    assert r.returncode == 0, r.stderr
    assert _outputs(tmp_path) == {"mutat": "da"}
    assert (tmp_path / "site" / indexare.MANIFEST).is_file() and not (tmp_path / "site-seo").exists()
    assert (tmp_path / "site-build" / indexare.FINGERPRINTS).is_file()


@pytest.mark.parametrize("damage", ["extra", "versiune", "manifest"])
def test_apply_guard_refuses_a_different_candidate(tmp_path, damage):
    _candidate(tmp_path)
    if damage == "extra":
        (tmp_path / "site-seo" / "nou.html").write_text("x")
    elif damage == "versiune":
        (tmp_path / "site-seo" / "versiune.json").write_text('{"rulare": 2}')
    else:
        (tmp_path / "site-seo" / indexare.MANIFEST).unlink()
    r = _sh(tmp_path, _deploy_env(tmp_path), "aplica")
    assert r.returncode != 0 and "mutat" not in _outputs(tmp_path)
    assert (tmp_path / "site" / indexare.FINGERPRINTS).is_file()  # site/ al build-ului, neatins


FAKE_MV = r'''#!/usr/bin/env bash
# Pică la mutarea care pomenește $FAIL_ON; altfel mv-ul adevărat.
for a in "$@"; do [ "$a" = "$FAIL_ON" ] && exit 1; done
exec /bin/mv "$@"
'''


@needs_gnu_mv
@pytest.mark.parametrize("fail_on", ["site-build", "site-seo"])
def test_apply_restores_the_build_site_when_a_move_fails(tmp_path, fail_on):
    _candidate(tmp_path)
    env = _deploy_env(tmp_path, FAIL_ON=fail_on)
    mv = tmp_path / "bin" / "mv"
    mv.write_text(FAKE_MV)
    mv.chmod(0o755)
    r = _sh(tmp_path, env, "aplica")
    assert r.returncode != 0 and "mutat" not in _outputs(tmp_path)
    assert (tmp_path / "site" / indexare.FINGERPRINTS).is_file() and not (tmp_path / "site" / indexare.MANIFEST).exists()


@needs_gnu_mv
@pytest.mark.parametrize(("moment", "mutat", "published"), [
    ("intre", "", "build"),       # întrerupt între cele două redenumiri
    ("dupa", "", "build"),        # după a doua, dar fără mutat=da: candidatul nu se publică neconfirmat
    ("dupa", "da", "candidat"),   # mutare confirmată
])
def test_safety_net_restores_the_build_site_unless_the_move_is_confirmed(tmp_path, moment, mutat, published):
    _candidate(tmp_path)
    (tmp_path / "site").rename(tmp_path / "site-build")
    if moment == "dupa":
        (tmp_path / "site-seo").rename(tmp_path / "site")
    net = _workflow_step("daily.yml", "Verifică site/ după indexare")
    env = {"PATH": os.environ["PATH"], "MUTAT": mutat}
    r = subprocess.run(["bash", "-e", "-c", net["run"]], cwd=tmp_path, env=env, capture_output=True, text=True, check=False)  # noqa: S603, S607
    assert r.returncode == 0, r.stderr
    site = tmp_path / "site"
    if published == "build":
        assert (site / indexare.FINGERPRINTS).is_file() and not (site / indexare.MANIFEST).exists()
        assert not (tmp_path / "site-build").exists()
    else:
        assert (site / indexare.MANIFEST).is_file() and not (site / indexare.FINGERPRINTS).exists()
    assert net["env"]["MUTAT"] == "${{ steps.aplica.outputs.mutat }}"
    assert net | {"if": PUBLISH} == _workflow_step("publica.yml", "Verifică site/ după indexare")


def test_keep_previous_state_picks_the_newest_valid_one(tmp_path):
    served = _manifest({"/a/": ("1" * 16, "2026-12-01")})
    rezerva = _manifest({"/a/": ("1" * 16, "2026-11-01")})
    for name, value in (("servit.json", served), ("rezerva.json", rezerva), ("rau.json", {"versiune": 1, "pagini": {"x": 7}})):
        (tmp_path / name).write_text(json.dumps(value))
    tools = tmp_path / "t"
    (tools / "scripts").mkdir(parents=True)
    (tools / "pipeline").mkdir()
    shutil.copy(SCRIPT, tools / "scripts")
    shutil.copy(ROOT / "pipeline" / "indexare.py", tools / "pipeline")
    env = _deploy_env(tmp_path)

    def keep(*args):
        site = _mini_site(tmp_path / "w", {}) if not (tmp_path / "w" / "site").exists() else tmp_path / "w" / "site"
        (site / indexare.MANIFEST).unlink(missing_ok=True)
        r = subprocess.run(["bash", str(tools / "scripts" / "indexare_deploy.sh"), "pastreaza", *map(str, args)],  # noqa: S603, S607
                           cwd=tmp_path / "w", env=env, capture_output=True, text=True, check=False)
        assert r.returncode == 0, r.stderr
        assert not (site / indexare.FINGERPRINTS).exists()
        path = site / indexare.MANIFEST
        return json.loads(path.read_text()) if path.exists() else None

    assert keep(tmp_path / "servit.json", "valid", tmp_path / "rezerva.json") == served
    assert keep(tmp_path / "servit.json", "necunoscut", tmp_path / "rezerva.json") == rezerva
    assert keep(tmp_path / "rau.json", "valid", tmp_path / "rezerva.json") == rezerva
    assert keep(tmp_path / "rau.json", "valid", tmp_path / "rau.json") is None
    assert keep(tmp_path / "lipsa.json", "valid", tmp_path / "lipsa2.json") is None


FAKE_CURL_BODY = r'''#!/usr/bin/env bash
# Scrie răspunsul corect pentru adresă și iese cu $FAKE_EXIT_V (versiune.json) sau $FAKE_EXIT_K (cheia): conținut
# corect, transfer eventual eșuat. Adresele cerute se notează în $FAKE_LOG.
for a in "$@"; do url=$a; done
echo "$url" >> "$FAKE_LOG"
case "$url" in
  *versiune.json*) cat "$FAKE_VERSION"; exit "$FAKE_EXIT_V" ;;
  *) printf '%s' "$INDEXNOW_KEY"; exit "$FAKE_EXIT_K" ;;
esac
'''


@pytest.mark.parametrize(("exit_v", "exit_k", "key", "ok"), [
    (0, 0, "", True), (0, 0, "cheie-de-test-1234", True), (18, 0, "", False), (18, 0, "cheie-de-test-1234", False),
    (0, 18, "cheie-de-test-1234", False)])
def test_domain_needs_complete_responses(tmp_path, exit_v, exit_k, key, ok):
    """Confirmarea domeniului cere ca fiecare curl să reușească: un transfer întrerupt nu confirmă publicarea, chiar
    dacă partea sosită e chiar conținutul așteptat (versiunea sau cheia)."""
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "versiune.json").write_text('{"rulare": 7, "incercare": 1}')
    env = _deploy_env(tmp_path, DOMENIU="https://stadiulazi.ro", WAIT="1", FAKE_EXIT_V=str(exit_v),
                      FAKE_EXIT_K=str(exit_k), FAKE_LOG=str(tmp_path / "cereri"),
                      FAKE_VERSION=str(tmp_path / "site" / "versiune.json"), INDEXNOW_KEY=key)
    curl = tmp_path / "bin" / "curl"
    curl.write_text(FAKE_CURL_BODY)
    curl.chmod(0o755)
    r = _sh(tmp_path, env, "domeniu")
    assert (r.returncode == 0) == ok, r.stdout + r.stderr
    if exit_v == 0 and key:  # cheia chiar a fost cerută: cazul (0, 18) verifică ramura cheii
        assert f"/{key}.txt" in (tmp_path / "cereri").read_text()


def test_key_file(tmp_path):
    (tmp_path / "site").mkdir()
    for key, written in (("a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6", True), ("", False), ("scurt", False), ("../x/abcdefgh", False)):
        r = _sh(tmp_path, _deploy_env(tmp_path, INDEXNOW_KEY=key), "cheie")
        assert r.returncode == 0, r.stderr
        files = [p.name for p in (tmp_path / "site").iterdir()]
        assert files == ([f"{key}.txt"] if written else []), files
        if written:
            assert (tmp_path / "site" / f"{key}.txt").read_text() == key
            (tmp_path / "site" / f"{key}.txt").unlink()


# ---------------------------------------------------------------------------------------------------------------
# Workflow-urile

SEO_STEPS = ["Ia scripturile de indexare", "Descarcă rezerva indexării", "Citește starea indexării servită acum",
             "Finalizează indexarea", "Aplică indexarea", "Păstrează starea indexării", "Scrie cheia IndexNow",
             "Confirmă publicarea pe stadiulazi.ro", "Anunță IndexNow"]
NEW_FATAL = ["Marchează încercarea", "Verifică site/ după indexare"]
ORDER = ["Marchează încercarea", "Ia scripturile de indexare", "Descarcă rezerva indexării",
         "Citește starea indexării servită acum", "Finalizează indexarea", "Aplică indexarea", "Verifică site/ după indexare",
         "Păstrează starea indexării", "Scrie cheia IndexNow", "Publică site-ul",
         "Așteaptă ca site-ul să servească această publicare", "Confirmă publicarea pe stadiulazi.ro", "Anunță IndexNow"]
PUBLISH = "steps.latest.outputs.publish == 'true'"


def _jobs(name):
    return yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())["jobs"]


def _workflow_step(name, title, job="deploy"):
    return next(s for s in _jobs(name)[job]["steps"] if s.get("name") == title)


@pytest.mark.parametrize("name", ["daily.yml", "publica.yml"])
def test_deploy_indexing_steps(name):
    deploy = _jobs(name)["deploy"]
    steps = deploy["steps"]
    names = [s.get("name") for s in steps]
    assert [n for n in names if n in ORDER] == ORDER
    if name == "publica.yml":  # tools → latest → site → pașii noi
        assert names.index(None) < [s.get("id") for s in steps].index("latest")
    download = next(i for i, s in enumerate(steps) if s.get("with", {}).get("name") == "site")
    assert download < names.index("Marchează încercarea")
    by = {s["name"]: s for s in steps if s.get("name")}
    for title in SEO_STEPS:
        s = by[title]
        assert s.get("continue-on-error") is True and s["timeout-minutes"] >= 1, title
    for title in [*NEW_FATAL, "Publică site-ul", "Așteaptă ca site-ul să servească această publicare"]:
        assert "continue-on-error" not in by[title], title
    if name == "publica.yml":
        for title in [*SEO_STEPS, *NEW_FATAL]:
            assert by[title]["if"].startswith(PUBLISH), title
    # Bugetul: 20 de minute pentru pașii de dinainte, plus pașii SEO și cei doi pași fatali noi.
    seo = sum(by[t]["timeout-minutes"] for t in SEO_STEPS)
    fatal = sum(by[t]["timeout-minutes"] for t in NEW_FATAL)
    assert (seo, fatal) == (12, 2) and 20 + seo + fatal <= deploy["timeout-minutes"] == 35
    # Checkout-ul restrâns, fixat pe SHA, fără credențiale, în afara rădăcinii.
    co = by["Ia scripturile de indexare"]
    assert re.fullmatch(r"actions/checkout@[0-9a-f]{40}", co["uses"])
    assert co["with"]["path"] == "seo-tools" and co["with"]["persist-credentials"] is False
    assert co["with"]["ref"] == "${{ github.sha }}" and co["with"]["sparse-checkout-cone-mode"] is False
    assert co["with"]["sparse-checkout"].split() == ["pipeline/indexare.py", "scripts/indexare_deploy.sh"]
    # Condițiile: finalizarea depinde de checkout, mutarea de finalizare, IndexNow de mutare, domeniu și stare.
    assert "steps.seo.outcome == 'success'" in by["Finalizează indexarea"]["if"]
    assert "steps.finalizeaza.outcome == 'success'" in by["Aplică indexarea"]["if"]
    assert "steps.aplica.outputs.mutat == 'da'" in by["Confirmă publicarea pe stadiulazi.ro"]["if"]
    now = by["Anunță IndexNow"]["if"]
    for c in ("steps.aplica.outputs.mutat == 'da'", "steps.domeniu.outcome == 'success'",
              "steps.finalizeaza.outputs.stare_finala == 'valid'"):
        assert c in now
    assert "'necunoscut'" in by["Finalizează indexarea"]["env"]["STARE"]
    # Secretul IndexNow: numai în env-ul pașilor care îl folosesc, niciodată în `if` sau `run`.
    with_key = [s["name"] for s in steps if "INDEXNOW_KEY" in yaml.safe_dump(s)]
    assert with_key == ["Scrie cheia IndexNow", "Confirmă publicarea pe stadiulazi.ro", "Anunță IndexNow"]
    for title in with_key:
        assert by[title]["env"]["INDEXNOW_KEY"] == "${{ secrets.INDEXNOW_KEY }}"
        assert "secrets" not in by[title].get("if", "") and "secrets" not in by[title]["run"]
    # Adresa publică e aceeași cu a build-ului.
    for title in ("Finalizează indexarea", "Păstrează starea indexării", "Anunță IndexNow"):
        assert by[title]["env"]["BAZA"] == build.SITE_URL == BASE
    assert by["Confirmă publicarea pe stadiulazi.ro"]["env"]["DOMENIU"] == BASE


@pytest.mark.parametrize("name", ["daily.yml", "publica.yml"])
def test_build_uploads_the_optional_fallback_after_the_site(name):
    steps = _jobs(name)["build"]["steps"]
    site = next(i for i, s in enumerate(steps) if s.get("with", {}).get("name") == "site")
    read = next(i for i, s in enumerate(steps) if s.get("id") == "rezerva")
    up = next(i for i, s in enumerate(steps) if s.get("with", {}).get("name") == "indexare-rezerva")
    assert site < read < up
    for s in (steps[read], steps[up]):
        assert s["continue-on-error"] is True and s["timeout-minutes"] == 1
    assert steps[up]["with"]["if-no-files-found"] == "ignore"
    assert "pipeline.indexare valideaza" in steps[read]["run"]


def test_attempt_is_written_in_deploy_not_in_build():
    for name in ("daily.yml", "publica.yml"):
        assert "incercare" not in yaml.safe_dump(_jobs(name)["build"])
        assert "github.run_attempt" in _workflow_step(name, "Marchează încercarea")["env"]["INCERCARE"]
    # ultima_publicare.sh citește numai câmpurile lui: `incercare` nu îi schimbă rezultatul.
    assert "incercare" not in (ROOT / "scripts" / "ultima_publicare.sh").read_text()
