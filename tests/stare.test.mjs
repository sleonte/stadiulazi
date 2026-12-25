// Testele scriptului static/stare.js (starea actualizării zilnice din antet, D-014): stările 1–6 ale fișei, la
// granițele programului, peste miezul nopții în România și UTC și peste schimbarea orei. Rulează în CI cu
// `node --test` (ci.yml), alături de testele dispecerului.
import { test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";

createRequire(import.meta.url)("../static/stare.js");
const { state, days, lateText } = globalThis.stadiuStare;

// Programul citit din dispecer, ca în pipeline/build.py (check_schedule).
const src = readFileSync(new URL("../worker/dispecer.mjs", import.meta.url), "utf8");
const minute = (name) => {
  const m = new RegExp(`^export const ${name} = (\\d+) \\* 60 \\+ (\\d+);$`, "m").exec(src);
  return +m[1] * 60 + +m[2];
};
const S = { first: minute("FIRST_MINUTE"), last: minute("LAST_MINUTE"), step: 30, grace: 60 };
const at = (iso) => Date.parse(iso);

test("programul dispecerului e cel pe care îl presupun testele (10:25–19:55 UTC)", () => {
  assert.deepEqual([S.first, S.last], [10 * 60 + 25, 19 * 60 + 55]);
  // cronul verifică la :25 și :55, deci din 30 în 30 de minute
  assert.match(readFileSync(new URL("../worker/wrangler.toml", import.meta.url), "utf8"), /^crons = \["25,55 10-19 \* \* \*"\]$/m);
});

test("1: ediția de azi", () => {
  assert.deepEqual(state(at("2026-12-04T14:40:00Z"), "2026-12-04", S), { kind: "note", head: "Datele de azi au fost preluate." });
});

test("1: după miezul nopții în România, ziua UTC e încă cea a ediției", () => {
  assert.equal(state(at("2026-12-04T22:30:00Z"), "2026-12-04", S).head, "Datele din 4 decembrie 2026 au fost preluate.");
});

test("2 → 3 la prima verificare", () => {
  assert.deepEqual(state(at("2026-12-04T10:24:59Z"), "2026-12-03", S),
    { kind: "note", head: "Prima verificare automată, azi la 12:25 (ora României)." });
  const r = state(at("2026-12-04T10:25:00Z"), "2026-12-03", S);
  assert.equal(r.kind, "band");
  assert.equal(r.head, "Datele de azi nu sunt încă publicate.");
  assert.equal(r.next, "Următoarea verificare automată, azi la 12:55 (ora României).");
});

test("3 după ultima verificare: reperul e mâine, banda rămâne „încă” până la 20:55 UTC", () => {
  assert.equal(state(at("2026-12-04T19:54:59Z"), "2026-12-03", S).next, "Următoarea verificare automată, azi la 21:55 (ora României).");
  const r = state(at("2026-12-04T20:54:59Z"), "2026-12-03", S);
  assert.equal(r.head, "Datele de azi nu sunt încă publicate.");
  assert.equal(r.next, "Următoarea verificare automată, mâine la 12:25 (ora României).");
});

test("4 de la 20:55 UTC", () => {
  const r = state(at("2026-12-04T20:55:00Z"), "2026-12-03", S);
  assert.equal(r.head, "Datele de azi nu au fost publicate. Site-ul afișează datele de ieri.");
  assert.equal(r.next, "Următoarea verificare automată, mâine la 12:25 (ora României).");
});

test("4 după miezul nopții în România: datele, nu „azi” și „ieri”; verificarea e „azi”", () => {
  const r = state(at("2026-12-04T22:50:00Z"), "2026-12-03", S);
  assert.equal(r.head, "Datele din 4 decembrie 2026 nu au fost publicate. Site-ul afișează datele din 3 decembrie 2026.");
  assert.equal(r.next, "Următoarea verificare automată, azi la 12:25 (ora României).");
});

test("ora de vară: prima verificare la 13:25", () => {
  assert.equal(state(at("2026-07-04T08:00:00Z"), "2026-07-03", S).head, "Prima verificare automată, azi la 13:25 (ora României).");
});

test("schimbarea orei: ora verificării urmează ziua ei", () => {
  // 24 octombrie 2026, 20:00 UTC (23:00, ora de vară); verificarea de mâine, 25 octombrie, e deja pe ora de iarnă
  assert.equal(state(at("2026-10-24T20:00:00Z"), "2026-10-23", S).next, "Următoarea verificare automată, mâine la 12:25 (ora României).");
  assert.equal(state(at("2026-03-28T21:00:00Z"), "2026-03-27", S).next, "Următoarea verificare automată, mâine la 13:25 (ora României).");
});

test("5: datele au N zile", () => {
  assert.equal(state(at("2026-12-04T09:00:00Z"), "2026-12-02", S).head, "Datele afișate au 2 zile.");
  assert.equal(state(at("2026-12-04T09:00:00Z"), "2026-12-02", S).next, "Următoarea verificare automată, azi la 12:25 (ora României).");
  assert.deepEqual([3, 19, 20, 100, 101, 119, 120].map(days), ["3 zile", "19 zile", "20 de zile", "100 de zile", "101 zile", "119 zile", "120 de zile"]);
});

test("6: ediție în viitor, prea veche sau invalidă: numai ediția", () => {
  assert.equal(state(at("2026-12-04T12:00:00Z"), "2026-12-05", S).kind, "none");
  assert.equal(state(at("2026-12-04T12:00:00Z"), "2025-12-02", S).kind, "none");
  assert.equal(state(at("2026-12-04T12:00:00Z"), "", S).kind, "none");
  assert.equal(state(NaN, "2026-12-03", S).kind, "none");
});

test("granița de la 19:55:00 UTC: reperul trece pe mâine", () => {
  assert.equal(state(at("2026-12-04T19:55:00Z"), "2026-12-03", S).next, "Următoarea verificare automată, mâine la 12:25 (ora României).");
});

test("6: o dată imposibilă în formatul corect nu e o ediție", () => {
  assert.equal(state(at("2026-03-01T12:00:00Z"), "2026-02-29", S).kind, "none");
  assert.equal(state(at("2026-12-04T12:00:00Z"), "2026-11-31", S).kind, "none");
});

test("registrul întârziat: programul rămâne cât datele EUR-Lex sunt ale zilei, apoi ediția și ora verificării", () => {
  assert.equal(lateText(at("2026-12-25T13:00:00Z"), "2026-12-25", S), "");
  assert.equal(lateText(at("2026-12-26T09:00:00Z"), "2026-12-25", S), "Prima verificare automată, azi la 12:25 (ora României).");
  assert.equal(lateText(at("2026-12-26T12:00:00Z"), "2026-12-25", S),
    "Cea mai recentă ediție publicată este din 25 decembrie 2026. Următoarea verificare automată, azi la 14:25 (ora României).");
  assert.equal(lateText(at("2026-12-26T12:00:00Z"), "2027-12-25", S), "");
});
