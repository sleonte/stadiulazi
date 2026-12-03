// Funcția Pages care servește Markdown agenților AI (templates/_worker.mjs, publicată ca site/_worker.js):
// `node --test worker/test/pagini.test.mjs`, fără dependențe. Fișierele statice sunt simulate de un ASSETS fals.
import assert from "node:assert/strict";
import { test } from "node:test";

import worker, { SECURITY_HEADERS, quality, wantsMarkdown } from "../../templates/_worker.mjs";

SECURITY_HEADERS["X-Content-Type-Options"] = "nosniff"; // build_site le completează din HEADERS

const FILES = {
  "/registru/": ["<html>registru</html>", "text/html; charset=utf-8"],
  "/registru/index.md": ["---\ntitle: Registru\n---\n\n# Registru\n", "text/markdown"],
  "/fara-md/": ["<html>fără</html>", "text/html; charset=utf-8"],
  "/registru/infografic.html": ["<html>planșă</html>", "text/html; charset=utf-8"],
};

function assets() {
  const seen = [];
  return {
    seen,
    async fetch(request) {
      const { pathname } = new URL(request.url);
      seen.push({ url: request.url, pathname, method: request.method, accept: request.headers.get("Accept") });
      const file = FILES[pathname];
      if (!file) return new Response("<html>404</html>", { status: 404, headers: { "Content-Type": "text/html" } });
      const etag = `"${pathname}"`;
      if (request.headers.get("If-None-Match") === etag) return new Response(null, { status: 304, headers: { ETag: etag } });
      const body = new TextEncoder().encode(file[0]);
      const headers = { "Content-Type": file[1], "Content-Length": String(body.length), ETag: etag };
      if (pathname.endsWith("/index.md")) headers.Link = `<https://stadiulazi.ro${pathname.slice(0, -8)}>; rel="canonical"`;
      return new Response(request.method === "HEAD" ? null : body, { headers });
    },
  };
}

async function get(path, accept, method = "GET", more = {}) {
  const env = { ASSETS: assets() };
  const headers = accept === undefined ? { ...more } : { Accept: accept, ...more };
  const res = await worker.fetch(new Request(`https://stadiulazi.ro${path}`, { method, headers }), env);
  return { res, seen: env.ASSETS.seen };
}

test("negocierea după Accept", () => {
  assert.equal(wantsMarkdown("text/markdown"), true);
  assert.equal(wantsMarkdown("text/markdown, text/html;q=0.9"), true);
  assert.equal(wantsMarkdown("text/markdown;q=0.5, text/html"), false);
  assert.equal(wantsMarkdown("text/html, text/markdown"), true); // la egalitate, cererea explicită de Markdown
  assert.equal(wantsMarkdown("text/markdown;q=0"), false);
  assert.equal(wantsMarkdown("text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"), false); // browser
  assert.equal(wantsMarkdown("*/*"), false);
  assert.equal(wantsMarkdown(""), false);
  assert.equal(wantsMarkdown(null), false);
  assert.equal(quality("text/*;q=0.3, text/html;q=0.7", "text/html"), 0.7);
  assert.equal(quality("text/*;q=0.3", "text/markdown"), 0.3);
  assert.equal(quality("application/json", "text/html"), 0);
  // numai intervalul exact text/markdown contează, cu un q valid și în UTF-8
  assert.equal(wantsMarkdown("text/markdown-extra, */*"), false);
  assert.equal(wantsMarkdown("text/markdownx"), false);
  assert.equal(wantsMarkdown("TEXT/MARKDOWN; Q=0.8, text/html;q=0.5"), true);
  assert.equal(wantsMarkdown("text/markdown;charset=iso-8859-1, text/html"), false);
  assert.equal(wantsMarkdown("text/markdown;charset=UTF-8"), true);
  assert.equal(wantsMarkdown("text/markdown;q=oops"), false);
  assert.equal(wantsMarkdown("text/markdown;q=2"), false);
  assert.equal(wantsMarkdown("text/markdown;q=0.0001"), false);
  assert.equal(wantsMarkdown("text/markdown;q=0.5, text/html;q=oops"), true); // HTML cu q invalid nu contează
  assert.equal(quality("text/html;q=2, */*;q=0.1", "text/html"), 0.1);
  // charset-ul face intervalul mai specific; parametrii altfel decât q și charset nu se potrivesc cu fișierele
  assert.equal(wantsMarkdown("text/markdown;charset=utf-8;q=0, text/markdown;q=1, text/html;q=0.8"), false);
  assert.equal(wantsMarkdown("text/markdown;charset=utf-8;q=0"), false);
  assert.equal(wantsMarkdown('text/markdown;charset="UTF-8"'), true);
  assert.equal(wantsMarkdown("text/markdown;variant=GFM"), false);
  // virgulele dintre ghilimele nu despart intervale; un q cu „=” în plus e invalid
  assert.equal(wantsMarkdown('text/html;example="a,text/markdown,b"'), false);
  assert.equal(wantsMarkdown('text/html;example="a\\",text/markdown"'), false);
  assert.equal(wantsMarkdown("text/markdown;q=1=oops"), false);
  assert.equal(wantsMarkdown('text/markdown;q="1"'), false);
  assert.equal(wantsMarkdown("text/markdown;q"), false);
  assert.equal(wantsMarkdown(",, text/markdown ,,"), true);
  assert.equal(wantsMarkdown("*/markdown"), false);
  // specificitatea: întâi tipul, apoi charset-ul, și la „text/*” sau „*/*”
  assert.equal(wantsMarkdown("text/markdown;q=0.5, text/*;charset=utf-8;q=0.3, text/*;q=0.8"), true);
  assert.equal(quality("*/*;charset=utf-8;q=0.2, */*;q=0.9", "text/html"), 0.2);
  assert.equal(quality("text/*;charset=utf-8;q=0.2, text/html;q=0.9", "text/html"), 0.9);
  // un „;” fără parametru nu invalidează intervalul
  assert.equal(wantsMarkdown("text/markdown;q=0.2, text/html;"), false);
  assert.equal(wantsMarkdown("text/markdown; ;q=0.9"), true);
});

test("o cerere de Markdown primește index.md al paginii", async () => {
  const { res, seen } = await get("/registru/", "text/markdown");
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("Content-Type"), "text/markdown; charset=utf-8");
  assert.equal(res.headers.get("Vary"), "Accept");
  assert.equal(res.headers.get("X-Content-Type-Options"), "nosniff");
  assert.equal(res.headers.get("x-markdown-tokens"), String(Math.ceil(FILES["/registru/index.md"][0].length / 4)));
  assert.equal(await res.text(), FILES["/registru/index.md"][0]);
  assert.deepEqual(seen.map((s) => s.pathname), ["/registru/index.md"]);
  // antetul Link din _headers (pus pe index.md) ajunge pe răspunsul negociat, ca trimitere a paginii spre ea însăși
  assert.equal(res.headers.get("Link"), '<https://stadiulazi.ro/registru/>; rel="canonical"');
});

test("o cale care începe cu // rămâne pe aceeași gazdă", async () => {
  const { seen } = await get("//alt.example/", "text/markdown");
  assert.equal(seen[0].url, "https://stadiulazi.ro//alt.example/index.md");
});

test("revalidarea: un ETag al lui index.md dă 304 tot ca Markdown", async () => {
  const { res, seen } = await get("/registru/", "text/markdown", "GET", { "If-None-Match": '"/registru/index.md"' });
  assert.equal(res.status, 304);
  assert.equal(res.headers.get("Content-Type"), "text/markdown; charset=utf-8");
  assert.equal(res.headers.get("Vary"), "Accept");
  assert.equal(res.headers.get("x-markdown-tokens"), null);
  assert.deepEqual(seen.map((s) => s.pathname), ["/registru/index.md"]);
});

test("query string-ul nu ajunge la index.md", async () => {
  const { res, seen } = await get("/registru/?x=1", "text/markdown");
  assert.equal(res.status, 200);
  assert.equal(seen[0].url, "https://stadiulazi.ro/registru/index.md");
});

test("HEAD cu Markdown: aceleași antete, fără corp", async () => {
  const { res, seen } = await get("/registru/", "text/markdown", "HEAD");
  assert.equal(res.headers.get("Content-Type"), "text/markdown; charset=utf-8");
  assert.equal(seen[0].method, "HEAD");
});

test("un browser primește HTML-ul neschimbat, cu Vary: Accept", async () => {
  const { res, seen } = await get("/registru/", "text/html,application/xhtml+xml,*/*;q=0.8");
  assert.equal(res.headers.get("Content-Type"), "text/html; charset=utf-8");
  assert.equal(res.headers.get("Vary"), "Accept");
  assert.equal(res.headers.get("X-Content-Type-Options"), "nosniff");
  assert.equal(await res.text(), FILES["/registru/"][0]);
  assert.deepEqual(seen.map((s) => s.pathname), ["/registru/"]);
});

test("fără Accept: HTML", async () => {
  const { res } = await get("/registru/");
  assert.equal(await res.text(), FILES["/registru/"][0]);
});

test("o pagină fără index.md rămâne HTML", async () => {
  const { res, seen } = await get("/fara-md/", "text/markdown");
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("Content-Type"), "text/html; charset=utf-8");
  assert.deepEqual(seen.map((s) => s.pathname), ["/fara-md/index.md", "/fara-md/"]);
});

test("o adresă inexistentă dă tot 404, nu Markdown", async () => {
  const { res } = await get("/nu-exista/", "text/markdown");
  assert.equal(res.status, 404);
  assert.equal(res.headers.get("Content-Type"), "text/html");
});

test("fișierele care nu sunt pagini trec neatinse, fără Vary", async () => {
  const { res, seen } = await get("/registru/infografic.html", "text/markdown");
  assert.equal(await res.text(), FILES["/registru/infografic.html"][0]);
  assert.equal(res.headers.get("Vary"), null);
  assert.equal(res.headers.get("X-Content-Type-Options"), "nosniff");
  assert.deepEqual(seen.map((s) => s.pathname), ["/registru/infografic.html"]);
});

test("POST nu primește Markdown", async () => {
  const { seen } = await get("/registru/", "text/markdown", "POST");
  assert.deepEqual(seen.map((s) => s.pathname), ["/registru/"]);
});

test("un Vary existent se păstrează", async () => {
  const env = { ASSETS: { fetch: async () => new Response("x", { headers: { Vary: "Accept-Encoding" } }) } };
  const res = await worker.fetch(new Request("https://stadiulazi.ro/"), env);
  assert.equal(res.headers.get("Vary"), "Accept-Encoding, Accept");
});
