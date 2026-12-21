"""Varianta Markdown a paginilor (pipeline/markdown.py) și funcția Pages care o servește (templates/_worker.mjs)."""

import json

import pytest
import yaml

from pipeline import build, markdown

PAGE = """<!doctype html><html lang="ro"><head><meta charset="utf-8">
<title>Registru – Stadiu la zi</title><meta name="description" content="Toate directivele: „stadiul” României.">
<script>var x = 1;</script></head><body>
<header><nav><a href="../">Acasă</a></nav></header>
<main id="main"><h1>Registrul directivelor</h1>
<form><label>Caută <input name="q"></label><button>Filtrează</button></form>
<p>Vezi <a href="../directiva/32019L0904/">Directiva 2019/904</a> și <a href="#stadii">stadiile</a>.</p>
<p><span>Date la 21 noiembrie 2026</span><a href="https://eur-lex.europa.eu/">EUR-Lex</a></p>
<svg><text>desen</text></svg><p hidden>ascuns</p><span aria-hidden="true">★</span>
<ul><li>Aviz motivat</li><li>Sesizarea Curții</li></ul>
<table><thead><tr><th>Stat</th><th>Stadiu</th></tr></thead><tbody><tr><td>RO</td><td>Aviz</td></tr></tbody></table>
</main><footer class="site-footer"><nav>Subsol</nav></footer></body></html>"""


def test_to_markdown_keeps_content_and_drops_chrome():
    md = markdown.to_markdown(PAGE, "https://stadiulazi.ro/registru/")
    front, body = md.split("---\n", 2)[1:]
    assert yaml.safe_load(front) == {"title": "Registru – Stadiu la zi",
                                     "description": "Toate directivele: „stadiul” României.",
                                     "url": "https://stadiulazi.ro/registru/"}
    assert body.startswith("\n# Registrul directivelor\n")
    assert "[Directiva 2019/904](https://stadiulazi.ro/directiva/32019L0904/)" in body
    assert "și stadiile." in body and "#stadii" not in body
    assert "Date la 21 noiembrie 2026 [EUR-Lex](https://eur-lex.europa.eu/)" in body
    assert "- Aviz motivat\n- Sesizarea Curții" in body
    assert "| RO | Aviz |" in body
    for gone in ("Acasă", "Subsol", "Caută", "Filtrează", "var x", "desen", "ascuns", "★"):
        assert gone not in body
    assert md.endswith("\n") and "\n\n\n" not in md


def test_to_markdown_keeps_site_footer_sources_and_spaces():
    page = PAGE.replace('<footer class="site-footer"><nav>Subsol</nav></footer>', (
        '<footer class="site-footer"><div class="wrap"><p>Date din <a href="https://publications.europa.eu/">Cellar</a>'
        ' (preluat la 21.11.2026).</p><nav><a href="../metodologie/">Metodologie</a></nav></div></footer>'))
    page = page.replace("</main>", (
        '<p><span>registrul Comisiei Europene</span><a href="#distribuie">Distribuie</a></p>'
        '<p><a href="https://ec.europa.eu/x">INFR(2026)0131</a><button>Copiază</button><a href="#ro">Vezi dosarul</a></p></main>'))
    body = markdown.to_markdown(page, "https://stadiulazi.ro/").split("---\n", 2)[2]
    assert "Date din [Cellar](https://publications.europa.eu/) (preluat la 21.11.2026)." in body
    assert "Metodologie" not in body
    assert "registrul Comisiei Europene Distribuie" in body
    assert "[INFR(2026)0131](https://ec.europa.eu/x) Vezi dosarul" in body
    assert "Copiază" not in body


def test_to_markdown_separates_small_notes_from_the_value_before_them():
    page = PAGE.replace("<ul>", "<dl><dd>62<small>36 la aviz</small></dd></dl><p>Spania<small hidden>3 state</small></p>"
                                "<p>Bulgaria<small aria-hidden='true'>x</small><small>· statul ales</small></p><ul>", 1)
    md = markdown.to_markdown(page, "https://stadiulazi.ro/registru/")
    assert "62 · 36 la aviz" in md and "Spania\n" in md and "Bulgaria · statul ales" in md


def test_to_markdown_requires_site_footer():
    with pytest.raises(ValueError, match="site-footer"):
        markdown.to_markdown(PAGE.replace('class="site-footer"', ""), "https://stadiulazi.ro/")


def test_write_markdown_pages_only(tmp_path):
    (tmp_path / "registru").mkdir()
    (tmp_path / "index.html").write_text(PAGE)
    (tmp_path / "registru" / "index.html").write_text(PAGE)
    (tmp_path / "registru" / "infografic.html").write_text(PAGE)
    (tmp_path / "404.html").write_text(PAGE)
    assert markdown.write_markdown(tmp_path, "https://example.org") == 2
    assert sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*.md")) == ["index.md", "registru/index.md"]
    assert "url: https://example.org/registru/" in (tmp_path / "registru" / "index.md").read_text()
    html = (tmp_path / "registru" / "index.html").read_text()
    assert '<link rel="alternate" type="text/markdown" href="index.md">\n</head>' in html
    assert "text/markdown" not in (tmp_path / "registru" / "infografic.html").read_text()


def test_write_worker_fills_security_headers(tmp_path):
    (tmp_path / "directiva" / "32023L2225").mkdir(parents=True)
    (tmp_path / "directiva" / "32023L2225" / "index.html").write_text(PAGE)
    (tmp_path / "directiva" / "32023L2225" / "infografic.html").write_text(PAGE)
    (tmp_path / "404.html").write_text(PAGE)
    build.write_worker(tmp_path)
    worker = (tmp_path / "_worker.js").read_text()
    assert build.WORKER_PLACEHOLDER not in worker
    line = next(x for x in worker.splitlines() if x.startswith("export const SECURITY_HEADERS = "))
    headers = json.loads(line.removeprefix("export const SECURITY_HEADERS = ").removesuffix(";"))
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Content-Security-Policy"].startswith("default-src 'self'")
    assert len(headers) == len(build.HEADERS.splitlines()) - 1
    routes = json.loads((tmp_path / "_routes.json").read_text())
    assert routes["include"] == ["/*"] and "/static/*" in routes["exclude"] and "/date/*" in routes["exclude"]
    assert "/*.*" in routes["exclude"]  # imaginile, planșele și index.md din folderele paginilor
    assert "/*/infografic" in routes["exclude"] and "/*/404" not in routes["exclude"]  # planșa, cerută fără .html
    assert len(routes["include"]) + len(routes["exclude"]) <= 100


def test_write_worker_refuses_pages_in_dotted_folders(tmp_path):
    for folder in (".x/y", "arhiva."):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "index.html").write_text(PAGE)
        with pytest.raises(ValueError, match="folder cu punct"):
            build.write_worker(tmp_path)
        (tmp_path / folder / "index.html").unlink()


def test_write_markdown_headers_adds_canonical_rules(tmp_path):
    (tmp_path / "_headers").write_text(build.HEADERS)
    for folder in ("", "registru", "directiva/32023L2225"):
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
        (tmp_path / folder / "index.md").write_text("x")
    build.write_markdown_headers(tmp_path, "https://stadiulazi.ro")
    text = (tmp_path / "_headers").read_text()
    assert text.startswith(build.HEADERS)
    assert text.removeprefix(build.HEADERS) == (
        "\n/index.md\n  Link: <https://stadiulazi.ro/>; rel=\"canonical\"\n"
        "/:a/index.md\n  Link: <https://stadiulazi.ro/:a/>; rel=\"canonical\"\n"
        "/:a/:b/index.md\n  Link: <https://stadiulazi.ro/:a/:b/>; rel=\"canonical\"\n"
        "/:a/:b/:c/index.md\n  Link: <https://stadiulazi.ro/:a/:b/:c/>; rel=\"canonical\"\n")
    # funcția Pages primește tot numai antetele de securitate, fără Link
    assert "Link" not in build.security_headers()


def test_write_markdown_headers_refuses_deeper_pages(tmp_path):
    (tmp_path / "_headers").write_text(build.HEADERS)
    (tmp_path / "a" / "b" / "c" / "d").mkdir(parents=True)
    (tmp_path / "a" / "b" / "c" / "d" / "index.md").write_text("x")
    with pytest.raises(ValueError, match="mai adânc"):
        build.write_markdown_headers(tmp_path, "https://stadiulazi.ro")


def test_markdown_headers_refuses_placeholder_like_base():
    assert "http://localhost:8000/:a/" in build.markdown_headers("http://localhost:8000")
    with pytest.raises(ValueError, match="placeholder"):
        build.markdown_headers("https://example.org/:cale")
