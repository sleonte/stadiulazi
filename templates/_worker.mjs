// Funcția Pages a site-ului („advanced mode”): build_site o copiază ca site/_worker.js, iar wrangler o publică
// odată cu fișierele statice. Face un singur lucru: o cerere care preferă Markdown (`Accept: text/markdown`,
// de obicei de la un agent AI) primește index.md-ul paginii, scris la construire de pipeline/markdown.py.
// Orice altă cerere merge neatinsă la fișierele statice, deci browserele primesc HTML-ul ca până acum.
//
// - Rulează numai pe adresele din site/_routes.json (paginile, adică adresele fără punct); fișierele statice,
//   datele deschise, imaginile și planșele nu trec pe aici. Fiecare afișare a unei pagini, și de către un
//   browser, este o cerere din cele 100.000 pe zi ale planului Workers Free, comune cu dispecerul. La
//   depășirea cotei, Pages servește fișierele statice („fail open”, setarea proiectului), adică HTML.
// - Nu citește corpul răspunsului: îl dă mai departe ca flux, ca timpul de procesor să rămână mult sub
//   limita de 10 ms pe cerere. Numărul de tokeni din `x-markdown-tokens` e o estimare din mărimea fișierului.
// - Antetele de securitate din _headers nu se aplică garantat răspunsurilor unei funcții, deci le pune ea pe
//   fiecare răspuns; build_site completează lista de mai jos din HEADERS (pipeline/build.py).
// - `Vary: Accept` pe ambele variante ale unei pagini, ca un cache să nu dea Markdown unui browser sau invers.
// - Antetele condiționale (If-None-Match, If-Modified-Since) trec și la index.md, deci un agent poate primi 304.

export const SECURITY_HEADERS = {}; // completat la construire

const QVALUE = /^(?:0(?:\.\d{0,3})?|1(?:\.0{0,3})?)$/; // RFC 9110, 12.4.2
const TOKEN = /^[a-z0-9!#$%&'*+.^_`|~-]+$/;
const CONDITIONAL = ["If-None-Match", "If-Modified-Since"];

// Desparte `text` la `sep`, dar nu în interiorul unui șir între ghilimele (RFC 9110, 5.6.4).
function split(text, sep) {
  const parts = [];
  let current = "";
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted && c === "\\") {
      current += c + (text[i + 1] ?? "");
      i++;
      continue;
    }
    if (c === '"') quoted = !quoted;
    if (c === sep && !quoted) {
      parts.push(current);
      current = "";
    } else {
      current += c;
    }
  }
  parts.push(current);
  return parts;
}

// Intervalele din antetul Accept care se pot potrivi cu reprezentările noastre (`text/markdown; charset=utf-8`,
// `text/html; charset=utf-8`), cu q-ul lor și cu `extra` = 1 când numesc și charset-ul (deci sunt mai specifice).
// Nu se iau în seamă intervalele cu o formă greșită, cu un q invalid (peste 1, mai mult de trei zecimale,
// nenumeric, între ghilimele), cu un charset altul decât UTF-8 sau cu alt parametru, pe care fișierele nu îl au.
export function ranges(accept) {
  const out = [];
  for (const element of split(accept || "", ",")) {
    const [first, ...params] = split(element, ";");
    const range = first.trim().toLowerCase();
    if (!range) continue;
    const [major, minor, ...rest] = range.split("/");
    if (rest.length || !TOKEN.test(major || "") || !TOKEN.test(minor || "") || (major === "*" && minor !== "*")) continue;
    let q = 1;
    let extra = 0;
    let ok = true;
    for (const param of params) {
      if (!param.trim()) continue; // un „;” fără parametru (RFC 9110, 5.6.6)
      const at = param.indexOf("=");
      if (at < 0) {
        ok = false;
        break;
      }
      const name = param.slice(0, at).trim().toLowerCase();
      let value = param.slice(at + 1).trim();
      if (name === "q") {
        if (QVALUE.test(value)) q = Number(value);
        else ok = false;
      } else if (name === "charset") {
        if (value.startsWith('"') && value.endsWith('"') && value.length >= 2) value = value.slice(1, -1).replace(/\\(.)/g, "$1");
        if (["utf-8", "utf8"].includes(value.toLowerCase())) extra = 1;
        else ok = false;
      } else {
        ok = false;
      }
      if (!ok) break;
    }
    if (ok) out.push({ range, q, extra });
  }
  return out;
}

// Cât de mult preferă cererea un tip: q-ul celui mai specific interval care se potrivește (întâi după tip: exact,
// „text/*”, „*/*”; apoi, la același tip, cel care numește și charset-ul; la egalitate, cel mai mare q); 0 dacă
// niciunul nu se potrivește.
export function quality(accept, type) {
  const [major] = type.split("/");
  let best = -1;
  let q = 0;
  for (const { range, q: value, extra } of ranges(accept)) {
    const base = range === type ? 2 : range === `${major}/*` ? 1 : range === "*/*" ? 0 : -1;
    if (base < 0) continue;
    const rank = base * 2 + extra;
    if (rank < best) continue;
    if (rank > best || value > q) {
      best = rank;
      q = value;
    }
  }
  return q;
}

// Markdown numai când e cerut explicit (un interval exact text/markdown, cu q > 0), q-ul lui efectiv e peste 0 și
// nu e mai puțin dorit decât HTML-ul; la egalitate, cererea explicită de Markdown câștigă.
export function wantsMarkdown(accept) {
  if (!ranges(accept).some(({ range, q }) => range === "text/markdown" && q > 0)) return false;
  const md = quality(accept, "text/markdown");
  return md > 0 && md >= quality(accept, "text/html");
}

function withHeaders(response, extra, vary) {
  const out = new Response(response.body, response);
  for (const [name, value] of Object.entries(SECURITY_HEADERS)) out.headers.set(name, value);
  for (const [name, value] of Object.entries(extra)) out.headers.set(name, value);
  if (!vary) return out;
  const old = out.headers.get("Vary");
  if (!old || !/(^|,)\s*accept\s*(,|$)/i.test(old)) out.headers.set("Vary", old ? `${old}, Accept` : "Accept");
  return out;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const page = url.pathname.endsWith("/");
    if (page && (request.method === "GET" || request.method === "HEAD") && wantsMarkdown(request.headers.get("Accept"))) {
      // Calea se schimbă pe obiectul URL, nu se rezolvă ca text: „//alt.site/” ar deveni altă gazdă.
      const target = new URL(url);
      target.pathname = `${url.pathname}index.md`;
      target.search = "";
      const headers = new Headers();
      for (const name of CONDITIONAL) {
        const value = request.headers.get(name);
        if (value !== null) headers.set(name, value);
      }
      const md = await env.ASSETS.fetch(new Request(target, { method: request.method, headers }));
      if (md.ok || md.status === 304) {
        const extra = { "Content-Type": "text/markdown; charset=utf-8" };
        const size = Number(md.headers.get("Content-Length"));
        if (md.ok && size > 0) extra["x-markdown-tokens"] = String(Math.ceil(size / 4));
        return withHeaders(md, extra, true);
      }
      await md.body?.cancel();
    }
    return withHeaders(await env.ASSETS.fetch(request), {}, page);
  },
};
