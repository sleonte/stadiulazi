// Testele dispecerului (worker/dispecer.mjs): `node --test worker/test/`, fără dependențe. Regula se verifică
// pe aceleași cazuri ca scripts/completa_zilei.py (tests/completa_cazuri.json), apoi deciziile dispecerului,
// pe un GitHub și un Durable Object simulate, și limitele planului Workers Free.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import worker, {
  ALERT_MINUTE,
  CHECK_FIRST,
  CHECK_LIMIT,
  START_LIMIT,
  ALERT_RETRY_MS,
  ARCHIVE,
  DONE,
  MAX_READS,
  PAUSE_MS,
  RELAUNCH,
  UNKNOWN,
  Stare,
  decide,
  emptyDay,
  tick,
} from "../dispecer.mjs";

const CASES = JSON.parse(readFileSync(new URL("../../tests/completa_cazuri.json", import.meta.url), "utf8"));
const DAY = CASES.zi;
const BOT = "41898282+github-actions[bot]@users.noreply.github.com";
const SHA = "a".repeat(64);
const HOUR = 3_600_000;
const at = (hhmm, day = DAY) => Date.parse(`${day}T${hhmm}:00Z`);

// GitHub simulat: răspunde din „lumea” dată și ține minte cererile.
function github(world) {
  const calls = [];
  // Ca fetch-ul din Workers: chemat ca metodă a unui obiect, aruncă „Illegal invocation”.
  const fetchImpl = async function (url, init) {
    if (this !== undefined) throw new TypeError("Illegal invocation: function called with incorrect `this` reference.");
    const path = url.replace(/^https:\/\/api\.github\.com\/repos\/o\/r\//, "");
    calls.push({ method: init.method, path, body: init.body ? JSON.parse(init.body) : undefined });
    const json = (body, status = 200) => new Response(JSON.stringify(body), { status });
    if (init.method === "POST") {
      const answer = world.post?.(path, calls.at(-1).body) ?? 204;
      if (answer instanceof Error) throw answer;
      if (answer === 204 && path === "actions/workflows/alerta-zi.yml/dispatches") {
        // Rularea alertei apare în listă, cu rezultatul ales de test (implicit reușită).
        const { zi, motiv } = calls.at(-1).body.inputs;
        world.alertRuns = [
          {
            display_title: `alerta-zi [${zi} ${motiv}]`,
            status: "completed",
            conclusion: world.alertConclusion ?? "success",
            created_at: world.createdAt(),
          },
          ...(world.alertRuns ?? []),
        ];
      }
      return new Response(answer === 204 ? null : "{}", { status: answer });
    }
    if (world.fail?.(path)) return json({ message: "Server Error" }, 502);
    let m;
    if ((m = /^commits\?sha=data&since=[^&]+&per_page=100&page=(\d+)$/.exec(path))) {
      const all = world.commits ?? [];
      return json(all.slice((m[1] - 1) * 100, m[1] * 100));
    }
    if ((m = /^actions\/runs\/(\d+)$/.exec(path))) {
      const run = world.runs?.[m[1]];
      return run ? json(run.rulare) : json({ message: "Not Found" }, 404);
    }
    if ((m = /^actions\/runs\/(\d+)\/attempts\/(\d+)\/jobs\?per_page=100$/.exec(path))) {
      return json({ jobs: world.runs[m[1]].incercari[m[2] - 1] ?? [] });
    }
    if ((m = /^actions\/workflows\/daily\.yml\/runs\?branch=main&status=(\w+)&per_page=1$/.exec(path))) {
      const n = (world.active ?? []).filter((r) => r.status === m[1]).length;
      return json({ total_count: n, workflow_runs: [] });
    }
    if ((m = /^actions\/workflows\/daily\.yml\/runs\?branch=main&event=workflow_dispatch&created=%3E%3D[\d-]+&per_page=20&page=(\d+)$/.exec(path))) {
      const runs = [{ display_title: "daily" }, ...(world.dispatched ?? []).map((op) => ({ display_title: op.startsWith("daily") ? op : `daily [${op}]`, ...world.runPadding }))];
      return json({ total_count: runs.length, workflow_runs: runs.slice((m[1] - 1) * 20, m[1] * 20) });
    }
    if (/^actions\/workflows\/alerta-zi\.yml\/runs\?branch=main&event=workflow_dispatch&created=%3E%3D[\d-]+&per_page=20$/.test(path)) {
      // GitHub filtrează după ramură: rulările de pe alte ramuri nu apar.
      return json({ workflow_runs: (world.alertRuns ?? []).filter((r) => (r.head_branch ?? "main") === "main") });
    }
    throw new Error(`cerere neașteptată: ${init.method} ${path}`);
  };
  return { calls, fetchImpl };
}

// Durable Object simulat: o hartă în memorie și o coadă care serializează cererile, ca blockConcurrencyWhile.
function durableObject() {
  const data = new Map();
  let queue = Promise.resolve();
  const state = {
    storage: {
      get: async (key) => structuredClone(data.get(key)),
      put: async (key, value) => void data.set(key, structuredClone(value)),
    },
    blockConcurrencyWhile(fn) {
      const run = queue.then(fn);
      queue = run.catch(() => {});
      return run;
    },
  };
  const object = new Stare(state);
  const clock = { t: 0 };
  object.now = () => clock.t;
  const namespace = {
    idFromName: (name) => name,
    get: () => ({ fetch: (url, init) => object.fetch(new Request(url, init)) }),
  };
  return { data, namespace, clock, day: (day = DAY) => data.get("zile")?.[day] };
}

function setup(world = {}) {
  const gh = github(world);
  const store = durableObject();
  world.createdAt = () => new Date(store.clock.t + 5_000).toISOString(); // rularea apare la câteva secunde după cerere
  const env = { GITHUB_REPO: "o/r", GITHUB_TOKEN: "t", STARE: store.namespace };
  let n = 0;
  const logs = [];
  // `delay`: cât după ora programată ajunge trecerea la Durable Object (ceasul lui, al rezervării).
  const run = (now, delay = 0) => (store.clock.t = now + delay) &&
    tick({ now, env, fetchImpl: gh.fetchImpl, nonce: () => (n++).toString(16).padStart(8, "0"), log: (l) => logs.push(l) });
  return { world, gh, store, env, run, logs };
}

const posts = (calls) => calls.filter((c) => c.method === "POST");
// O cerere care nu e o verificare a registrului de după completa zilei (rulare `mod: actualizare`).
const notCheck = (p) => p.body?.inputs?.mod !== "actualizare";

// --- Cazurile comune cu scripts/completa_zilei.py ---------------------------------------------------------

for (const c of CASES.cazuri) {
  test(`caz comun: ${c.nume}`, async () => {
    const s = setup({ commits: c.commits, runs: c.rulari, active: c.active });
    const out = await s.run(at("10:55")); // înaintea verificărilor registrului (CHECK_FIRST)
    assert.deepEqual([out.result, out.run], c.asteptat);
    const sent = posts(s.gh.calls);
    if (c.dispecer === "nimic") {
      assert.deepEqual(sent, []);
    } else if (c.dispecer === "reincarcare") {
      assert.deepEqual(sent.map((p) => p.path), [`actions/runs/${c.asteptat[1]}/rerun-failed-jobs`]);
    } else {
      assert.deepEqual(sent.map((p) => p.path), ["actions/workflows/daily.yml/dispatches"]);
      assert.deepEqual(sent[0].body, {
        ref: "main",
        inputs: { scheduled: "true", mod: "complet", operatie: "2026-12-03T1055Z-00000000" },
      });
    }
    assert.ok(s.gh.calls.length <= 50);
  });
}

test("cazurile comune acoperă toate rezultatele și toate acțiunile", () => {
  assert.deepEqual(new Set(CASES.cazuri.map((c) => c.asteptat[0])), new Set([DONE, ARCHIVE, RELAUNCH]));
  assert.deepEqual(new Set(CASES.cazuri.map((c) => c.dispecer)), new Set(["nimic", "reincarcare", "relansare"]));
});

// --- Orele --------------------------------------------------------------------------------------------

test("înainte de 10:25 UTC nu citește și nu pornește nimic", async () => {
  const s = setup();
  await s.run(at("10:24"));
  await s.run(at("09:55"));
  assert.deepEqual(s.gh.calls, []);
  assert.equal(s.store.day(), undefined);
});

test("prima trecere, la 10:25 UTC, cere rularea unei zile neîncheiate", async () => {
  const s = setup({ commits: [] });
  await s.run(at("10:25"));
  assert.deepEqual(posts(s.gh.calls).map((p) => p.path), ["actions/workflows/daily.yml/dispatches"]);
});

test("se poate apela ca handler `scheduled`", async () => {
  const s = setup({ commits: [] });
  const original = globalThis.fetch;
  globalThis.fetch = s.gh.fetchImpl;
  try {
    await worker.scheduled({ scheduledTime: at("12:55"), cron: "25,55 10-19 * * *" }, s.env);
  } finally {
    globalThis.fetch = original;
  }
  assert.equal(posts(s.gh.calls).length, 1);
});

test("setările lipsă opresc trecerea înaintea oricărei cereri", async () => {
  const s = setup();
  await assert.rejects(tick({ now: at("12:25"), env: { ...s.env, GITHUB_REPO: "o" } }), /GITHUB_REPO/);
  await assert.rejects(tick({ now: at("12:25"), env: { ...s.env, GITHUB_TOKEN: "a b" } }), /GITHUB_TOKEN/);
  assert.deepEqual(s.gh.calls, []);
});

// --- Pragul, pauza, soarta cererilor ----------------------------------------------------------------

test("pauza între porniri, apoi pragul de 3 și alerta lui", async () => {
  const s = setup({ commits: [] });
  await s.run(at("11:55"));
  await s.run(at("12:25")); // pauză
  await s.run(at("12:55"));
  await s.run(at("13:25")); // pauză
  await s.run(at("13:55"));
  await s.run(at("14:25")); // pragul de 3 e atins: alerta
  const sent = posts(s.gh.calls).map((p) => p.path);
  assert.deepEqual(sent, [
    "actions/workflows/daily.yml/dispatches",
    "actions/workflows/daily.yml/dispatches",
    "actions/workflows/daily.yml/dispatches",
    "actions/workflows/alerta-zi.yml/dispatches",
  ]);
  assert.deepEqual(posts(s.gh.calls).at(-1).body, { ref: "main", inputs: { zi: DAY, motiv: "prag-atins" } });
  assert.equal(s.store.day().starts.length, 3);
  await s.run(at("14:55")); // alerta e trimisă o singură dată
  assert.equal(posts(s.gh.calls).length, 4);
});

test("o cerere fără răspuns rămâne numărată, e găsită după identificator și nu se repetă în pauză", async () => {
  const s = setup({ commits: [], post: () => new Error("The operation was aborted due to timeout") });
  await s.run(at("11:55"));
  assert.equal(s.store.day().starts[0].outcome, "incert");
  // Rularea a pornit totuși și apare cu identificatorul ei; nu mai e activă, iar ziua e tot neîncheiată.
  s.world.post = () => 204;
  s.world.dispatched = [s.store.day().starts[0].id];
  await s.run(at("12:25"));
  assert.equal(posts(s.gh.calls).length, 1);
  assert.equal(s.store.day().starts[0].outcome, "acceptat");
  assert.equal(s.store.day().starts[0].found, true);
  // La trecerea de peste o oră (după pauza de 55 de minute), o nouă pornire, în buget.
  await s.run(at("12:55"));
  assert.equal(posts(s.gh.calls).length, 2);
  assert.equal(s.store.day().starts.length, 2);
});

test("o cerere fără răspuns care nu apare se reîncearcă după pauză", async () => {
  const s = setup({ commits: [], post: () => 503 });
  await s.run(at("11:55"));
  await s.run(at("12:25"));
  assert.match(s.logs.at(-1), /soarta pornirii anterioare e incertă/);
  s.world.post = () => 204;
  await s.run(at("12:55"));
  assert.deepEqual(s.store.day().starts.map((x) => x.outcome), ["incert", "acceptat"]);
});

test("o cerere refuzată (4xx) se numără, fără reîncercare în pauză", async () => {
  const s = setup({ commits: [], post: () => 422 });
  await s.run(at("11:55"));
  await s.run(at("12:25"));
  assert.equal(posts(s.gh.calls).length, 1);
  assert.equal(s.store.day().starts[0].outcome, "refuzat");
});

test("o citire eșuată amână o trecere; la a doua la rând pornește, iar o citire bună resetează", async () => {
  const s = setup({ commits: [], fail: (p) => p.startsWith("commits") });
  await s.run(at("11:55"));
  assert.equal(posts(s.gh.calls).length, 0);
  await s.run(at("12:25"));
  assert.deepEqual(posts(s.gh.calls).map((p) => p.path), ["actions/workflows/daily.yml/dispatches"]);
  s.world.fail = (p) => p.includes("status=queued");
  s.world.active = [];
  await s.run(at("13:25"));
  assert.equal(s.store.day().unknown, 1);
  s.world.fail = undefined;
  await s.run(at("13:55"));
  assert.equal(s.store.day().unknown, 0);
  assert.equal(posts(s.gh.calls).length, 2);
});

test("arhiva de reîncărcat: reia joburile eșuate ale rulării, în același buget", async () => {
  const c = CASES.cazuri.find((x) => x.dispecer === "reincarcare" && !x.active);
  const s = setup({ commits: c.commits, runs: c.rulari });
  await s.run(at("11:55"));
  assert.deepEqual(s.store.day().starts.map((x) => [x.kind, x.run]), [["reincarcare", c.asteptat[1]]]);
  await s.run(at("12:25"));
  assert.equal(posts(s.gh.calls).length, 1);
});

test("alerta de seară: la 18:25, și cu o rulare activă; nu după ce ziua e încheiată", async () => {
  const s = setup({ commits: [], active: [{ status: "in_progress" }] });
  await s.run(at("18:25"));
  assert.deepEqual(posts(s.gh.calls).map((p) => p.body.inputs.motiv), ["zi-fara-date"]);
  await s.run(at("18:55")); // trimisă o dată
  assert.equal(posts(s.gh.calls).length, 1);
  const done = CASES.cazuri.find((x) => x.asteptat[0] === DONE);
  const t = setup({ commits: done.commits, runs: done.rulari });
  await t.run(at("19:55"));
  assert.deepEqual(posts(t.gh.calls).filter(notCheck), []); // numai verificarea registrului
  assert.equal(ALERT_MINUTE, 18 * 60 + 25);
});

test("o alertă refuzată (4xx) se reîncearcă la trecerea următoare; una fără răspuns, după o oră", async () => {
  const s = setup({ commits: [], active: [{ status: "queued" }], post: () => 422 });
  await s.run(at("18:25"));
  s.world.post = () => 204;
  await s.run(at("18:55"));
  assert.equal(posts(s.gh.calls).length, 2);
  await s.run(at("19:25")); // rularea alertei, reușită, se vede la trecerea următoare
  assert.equal(posts(s.gh.calls).length, 2);
  assert.equal(s.store.day().alerts["zi-fara-date"].outcome, "confirmat");
  const t = setup({ commits: [], active: [{ status: "queued" }], post: () => 503 });
  await t.run(at("18:25"));
  t.world.post = () => 204;
  await t.run(at("18:55"));
  assert.equal(posts(t.gh.calls).length, 1);
  await t.run(at("19:25"));
  assert.equal(posts(t.gh.calls).length, 2);
});

test("rezultatul unei trimiteri vechi a alertei nu se socotește pentru una nouă", async () => {
  const s = setup({ commits: [], active: [{ status: "queued" }], alertConclusion: "failure" });
  await s.run(at("18:25")); // A, eșuată
  s.world.post = (path) => (path.includes("alerta-zi") ? new Error("timeout") : 204);
  await s.run(at("18:55")); // A văzută eșuată: B, fără răspuns
  await s.run(at("19:25")); // în listă e tot numai A: B rămâne incertă, nu se retrimite încă
  assert.equal(posts(s.gh.calls).length, 2);
  assert.equal(s.store.day().alerts["zi-fara-date"].outcome, "incert");
  assert.equal(s.store.day().alerts["zi-fara-date"].tries, 2);
});

test("alerta de prag refuzată se retrimite și cât timp o rulare e activă", async () => {
  const s = setup({ commits: [] });
  await s.run(at("11:55"));
  await s.run(at("13:25"));
  s.world.post = (path) => (path.includes("alerta-zi") ? 422 : 204);
  await s.run(at("14:55")); // a treia pornire; alerta de prag refuzată
  s.world.post = () => 204;
  s.world.active = [{ status: "in_progress" }];
  await s.run(at("15:25"));
  assert.deepEqual(posts(s.gh.calls).slice(-1)[0].body.inputs, { zi: DAY, motiv: "prag-atins" });
});

test("o evidență nescrisă după o pornire nu oprește alertele rezervate odată cu ea", async () => {
  const s = setup({ commits: [] });
  await s.run(at("16:25"));
  await s.run(at("17:55"));
  const real = s.env.STARE;
  s.env.STARE = {
    idFromName: (n) => n,
    get: () => ({
      fetch: async (url, init) => (JSON.parse(init.body).op === "settle" ? new Response("eroare", { status: 500 }) : real.get().fetch(url, init)),
    }),
  };
  await assert.rejects(s.run(at("19:55")), /evidența/);
  const motive = posts(s.gh.calls).map((p) => p.body?.inputs?.motiv).filter(Boolean);
  assert.deepEqual(motive, ["zi-fara-date", "prag-atins"]);
});

test("o zi confirmată între două citiri eșuate întrerupe seria lor", async () => {
  const done = CASES.cazuri.find((x) => x.asteptat[0] === DONE);
  const s = setup({ commits: done.commits, runs: done.rulari, fail: (p) => p.startsWith("commits") });
  await s.run(at("12:25"));
  s.world.fail = undefined;
  await s.run(at("12:55"));
  s.world.fail = (p) => p.startsWith("commits");
  await s.run(at("13:25"));
  assert.deepEqual(posts(s.gh.calls).filter(notCheck), []);
});

test("rulările active necitite la ultima trecere nu amână alertele datorate", async () => {
  const s = setup({ commits: [] });
  await s.run(at("11:55"));
  await s.run(at("13:25"));
  s.world.post = (path) => (path.includes("alerta-zi") ? 422 : 204);
  await s.run(at("14:55")); // a treia pornire; alerta de prag refuzată
  s.world.post = () => 204;
  s.world.fail = (p) => p.includes("status=");
  await s.run(at("19:55")); // verdictul e cunoscut („de relansat”); numai rulările active nu s-au putut citi
  const motive = posts(s.gh.calls).map((p) => p.body?.inputs?.motiv).filter(Boolean);
  assert.deepEqual(motive, ["prag-atins", "zi-fara-date", "prag-atins"]);
  assert.equal(s.store.day().unknown, 1);
});

test("o alertă văzută „în curs”, apoi nevăzută o oră, se retrimite", async () => {
  const s = setup({ commits: [], active: [{ status: "queued" }] });
  s.world.post = () => 204;
  await s.run(at("18:25"));
  s.world.alertRuns[0].status = "queued"; // rularea alertei stă în coadă
  await s.run(at("18:55"));
  assert.equal(s.store.day().alerts["zi-fara-date"].outcome, "în curs");
  s.world.fail = (p) => p.includes("alerta-zi.yml/runs");
  await s.run(at("19:25"));
  assert.equal(posts(s.gh.calls).length, 1);
  await s.run(at("19:55"));
  assert.equal(posts(s.gh.calls).length, 2);
});

test("o stare a rulărilor active necitită nu ascunde o rulare activă găsită la alta", async () => {
  const s = setup({ commits: [], active: [{ status: "in_progress" }], fail: (p) => p.includes("status=requested") });
  await s.run(at("12:25"));
  await s.run(at("12:55"));
  assert.deepEqual(posts(s.gh.calls), []);
  assert.equal(s.store.day().unknown, 0);
  const t = setup({ commits: [], fail: (p) => p.includes("status=requested") });
  await t.run(at("12:25")); // nimic activ găsit, o stare necitită: necunoscut, amânare
  assert.deepEqual(posts(t.gh.calls), []);
  assert.equal(t.store.day().unknown, 1);
});

test("alerta de prag refuzată se retrimite și după ce a treia pornire încheie ziua", async () => {
  const done = CASES.cazuri.find((x) => x.asteptat[0] === DONE);
  const s = setup({ commits: [] });
  await s.run(at("11:55"));
  await s.run(at("13:25"));
  s.world.post = (path) => (path.includes("alerta-zi") ? 422 : 204);
  await s.run(at("14:55"));
  s.world.post = () => 204;
  Object.assign(s.world, { commits: done.commits, runs: done.rulari });
  await s.run(at("15:25"));
  assert.deepEqual(posts(s.gh.calls).filter(notCheck).at(-1).body.inputs, { zi: DAY, motiv: "prag-atins" });
  assert.equal(posts(s.gh.calls).filter(notCheck).length, 5);
});

// --- Verificările registrului după completa zilei -----------------------------------------------------------

const checks = (calls) => posts(calls).filter((p) => !notCheck(p));

test("verificările registrului: după completa zilei, de la 11:25, cel mult una pe oră", async () => {
  const done = CASES.cazuri.find((x) => x.asteptat[0] === DONE);
  const s = setup({ commits: done.commits, runs: done.rulari });
  await s.run(at("10:55"));
  assert.deepEqual(posts(s.gh.calls), []); // înainte de CHECK_FIRST
  assert.equal(CHECK_FIRST, 11 * 60 + 25);
  await s.run(at("11:25"));
  assert.deepEqual(posts(s.gh.calls), [{
    method: "POST",
    path: "actions/workflows/daily.yml/dispatches",
    body: { ref: "main", inputs: { scheduled: "true", mod: "actualizare", operatie: "2026-12-03T1125Z-00000001" } },
  }]);
  assert.equal(s.store.day().checks[0].outcome, "acceptat");
  assert.deepEqual(s.store.day().starts, []); // nu e o pornire a zilei
  await s.run(at("11:55")); // pauza
  assert.equal(checks(s.gh.calls).length, 1);
  await s.run(at("12:25"));
  assert.equal(checks(s.gh.calls).length, 2);
  assert.ok(s.logs.some((l) => l.includes("verificarea registrului 2 din 9 rezervată")));
});

test("verificările registrului: nu cu o rulare activă sau cu rulările active necitite", async () => {
  const done = CASES.cazuri.find((x) => x.asteptat[0] === DONE);
  const s = setup({ commits: done.commits, runs: done.rulari, active: [{ status: "in_progress" }] });
  await s.run(at("11:25"));
  assert.deepEqual(posts(s.gh.calls), []);
  assert.ok(s.logs.some((l) => l.includes("verificarea registrului așteaptă rularea activă")));
  s.world.active = [];
  s.world.fail = (p) => p.includes("status=");
  await s.run(at("11:55"));
  assert.deepEqual(posts(s.gh.calls), []);
  s.world.fail = undefined;
  await s.run(at("12:25"));
  assert.equal(checks(s.gh.calls).length, 1);
});

test("verificările registrului: cel mult CHECK_LIMIT pe zi, fără să atingă pornirile zilei", async () => {
  const done = CASES.cazuri.find((x) => x.asteptat[0] === DONE);
  const s = setup({ commits: [] });
  await s.run(at("10:25")); // o pornire a zilei, înainte de completă
  Object.assign(s.world, { commits: done.commits, runs: done.rulari });
  for (let m = CHECK_FIRST; m <= 19 * 60 + 55; m += 30) {
    await s.run(at(`${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`));
  }
  assert.equal(checks(s.gh.calls).length, CHECK_LIMIT);
  assert.equal(s.store.day().starts.length, 1);
  assert.ok(START_LIMIT > s.store.day().starts.length);
});

test("verificările registrului: decide nu trece de CHECK_LIMIT, oricât de vechi ar fi cele anterioare", () => {
  const record = { ...emptyDay(DAY), done: true, checks: Array.from({ length: CHECK_LIMIT }, (_, i) => ({ id: `c${i}`, at: 0, outcome: "acceptat" })) };
  const input = { day: DAY, minutes: 19 * 60 + 55, verdict: DONE, run: 1, active: false, seen: [], alerts: {}, nonce: "00000000" };
  assert.deepEqual(decide(record, input, at("19:55")).actions, []);
  record.checks.pop();
  assert.deepEqual(decide(record, input, at("19:55")).actions, [{ type: "verificare", id: `${DAY}T1955Z-00000000` }]);
});

test("verificările registrului: o cerere incertă rămâne numărată și ține pauza", async () => {
  const done = CASES.cazuri.find((x) => x.asteptat[0] === DONE);
  const s = setup({ commits: done.commits, runs: done.rulari, post: () => new Error("timeout") });
  await s.run(at("11:25"));
  const id = s.store.day().checks[0].id;
  assert.equal(s.store.day().checks[0].outcome, "incert");
  s.world.post = () => 204;
  s.world.dispatched = [`daily actualizare [${id}]`]; // a pornit totuși: găsită după identificator, în numele `daily actualizare [...]`
  await s.run(at("11:55"));
  assert.equal(checks(s.gh.calls).length, 1);
  assert.equal(s.store.day().checks[0].outcome, "acceptat");
  assert.ok(s.logs.some((l) => l.includes(`verificarea registrului ${id} a pornit`)));
  await s.run(at("12:25"));
  assert.equal(checks(s.gh.calls).length, 2);
  assert.equal(s.store.day().checks[1].outcome, "acceptat");
});

test("jurnalul spune când o relansare incertă e găsită după identificator", async () => {
  const s = setup({ commits: [], post: () => new Error("timeout") });
  await s.run(at("11:55"));
  const id = s.store.day().starts[0].id;
  s.world.dispatched = [id];
  await s.run(at("12:25"));
  assert.ok(s.logs.some((l) => l.includes(`relansarea ${id} a pornit`)));
});

test("o rulare a alertei de pe altă ramură nu confirmă alerta de pe main", async () => {
  const s = setup({ commits: [], active: [{ status: "queued" }], post: () => new Error("timeout") });
  await s.run(at("18:25"));
  s.world.post = () => 204;
  s.world.alertRuns = [
    { display_title: `alerta-zi [${DAY} zi-fara-date]`, status: "completed", conclusion: "success", head_branch: "ci/proba", created_at: new Date(at("18:28")).toISOString() },
  ];
  await s.run(at("18:55"));
  assert.equal(s.store.day().alerts["zi-fara-date"].outcome, "incert");
  assert.ok(s.gh.calls.some((c) => c.path.startsWith("actions/workflows/alerta-zi.yml/runs?branch=main&event=workflow_dispatch")));
});

test("o alertă a cărei rulare eșuează se retrimite, de cel mult 3 ori", async () => {
  const s = setup({ commits: [], active: [{ status: "queued" }], alertConclusion: "failure" });
  for (const hhmm of ["18:25", "18:55", "19:25", "19:55"]) await s.run(at(hhmm));
  assert.equal(posts(s.gh.calls).length, 3);
  assert.equal(s.store.day().alerts["zi-fara-date"].outcome, "eșuat");
});

test("alerta de seară cu pragul atins: pleacă deși nu mai e nicio pornire", async () => {
  const s = setup({ commits: [] });
  await s.run(at("11:55"));
  await s.run(at("13:25"));
  await s.run(at("14:55")); // a treia pornire și alerta de prag
  assert.deepEqual(posts(s.gh.calls).map((p) => p.body.inputs.motiv ?? "pornire"), ["pornire", "pornire", "pornire", "prag-atins"]);
  await s.run(at("18:25"));
  assert.deepEqual(posts(s.gh.calls).at(-1).body.inputs, { zi: DAY, motiv: "zi-fara-date" });
  assert.equal(posts(s.gh.calls).length, 5);
});

test("a treia pornire la ultima trecere (19:55) trimite alerta de prag chiar dacă cererea e refuzată", async () => {
  const s = setup({ commits: [] });
  await s.run(at("16:25"));
  await s.run(at("17:55"));
  s.world.post = (path) => (path.includes("daily.yml") ? 422 : 204);
  await s.run(at("19:55"));
  const motive = posts(s.gh.calls).map((p) => p.body?.inputs?.motiv).filter(Boolean);
  assert.deepEqual(motive, ["zi-fara-date", "prag-atins"]);
});

test("stare necunoscută la 18:25: alerta abia la a doua trecere, odată cu pornirea", async () => {
  const s = setup({ commits: [], fail: (p) => p.startsWith("commits") });
  await s.run(at("18:25"));
  assert.deepEqual(posts(s.gh.calls), []);
  await s.run(at("18:55"));
  assert.deepEqual(posts(s.gh.calls).map((p) => p.path), ["actions/workflows/daily.yml/dispatches", "actions/workflows/alerta-zi.yml/dispatches"]);
});

test("rulările active necitite de două ori, cu verdictul „arhiva de reîncărcat”: reia joburile, nu relansează", async () => {
  const c = CASES.cazuri.find((x) => x.dispecer === "reincarcare" && !x.active);
  const s = setup({ commits: c.commits, runs: c.rulari, fail: (p) => p.includes("status=") });
  await s.run(at("12:25"));
  await s.run(at("12:55"));
  assert.deepEqual(posts(s.gh.calls).map((p) => p.path), [`actions/runs/${c.asteptat[1]}/rerun-failed-jobs`]);
});

test("reluarea joburilor fără răspuns rămâne numărată și incertă cât pauza", async () => {
  const c = CASES.cazuri.find((x) => x.dispecer === "reincarcare" && !x.active);
  const s = setup({ commits: c.commits, runs: c.rulari, post: () => new Error("timeout") });
  await s.run(at("12:25"));
  await s.run(at("12:55"));
  assert.equal(posts(s.gh.calls).length, 1);
  assert.equal(s.store.day().starts[0].outcome, "incert");
  await s.run(at("13:25"));
  assert.equal(posts(s.gh.calls).length, 2);
});

test("o citire eșuată numai a rulărilor cerute sau a alertelor nu schimbă verdictul", async () => {
  const s = setup({ commits: [], fail: (p) => p.includes("event=workflow_dispatch") || p.includes("alerta-zi") });
  await s.run(at("12:25"));
  assert.equal(posts(s.gh.calls).length, 1);
  assert.equal(s.store.day().unknown, 0);
});

test("pauza de 55 de minute se măsoară pe ceasul Durable Object-ului, între rezervări", async () => {
  const s = setup({ commits: [] });
  await s.run(at("11:55"), 300_001); // rezervată la 12:00:00.001
  await s.run(at("12:25"));
  await s.run(at("12:55")); // 54 de minute, 59,999 secunde mai târziu: încă pauză
  assert.equal(posts(s.gh.calls).length, 1);
  await s.run(at("13:25"));
  assert.equal(posts(s.gh.calls).length, 2);
  assert.equal(s.store.day().starts[1].at, at("13:25"));
  await s.run(at("14:20")); // exact 55 de minute (o oră în afara trecerilor, numai pentru prag): pornește
  assert.equal(posts(s.gh.calls).filter((p) => p.path === "actions/workflows/daily.yml/dispatches").length, 3);
});

test("o rezervare cu câteva secunde după ora programată nu amână trecerea de peste o oră (2026-12-04)", async () => {
  const s = setup({ commits: [] });
  await s.run(at("12:55"), 33_963); // rezervată la 12:55:33.963
  await s.run(at("13:55"), 33_000); // la 13:55:33.000, cu 0,963 s mai puțin decât o oră
  assert.equal(posts(s.gh.calls).length, 2);
});

test("o alertă se retrimite după ALERT_RETRY_MS (o oră), nu după pauza pornirilor", async () => {
  assert.ok(ALERT_RETRY_MS > PAUSE_MS);
  // Trimisă și nevăzută (cererea fără răspuns): măsurat de la rezervare (`at`).
  const s = setup({ commits: [], active: [{ status: "queued" }], post: () => 503 });
  await s.run(at("18:25"));
  s.world.post = () => 204;
  await s.run(at("19:25"), -1); // 59:59,999
  assert.equal(posts(s.gh.calls).length, 1);
  await s.run(at("19:25")); // 60:00
  assert.equal(posts(s.gh.calls).length, 2);
  // Văzută „în curs”, apoi nevăzută: măsurat de la ultima vedere (`seenAt`).
  const t = setup({ commits: [], active: [{ status: "queued" }] });
  t.world.post = () => 204;
  await t.run(at("18:25"));
  t.world.alertRuns[0].status = "queued";
  await t.run(at("18:55"));
  assert.equal(t.store.day().alerts["zi-fara-date"].outcome, "în curs");
  t.world.fail = (p) => p.includes("alerta-zi.yml/runs");
  await t.run(at("19:55"), -1); // 59:59,999 de la ultima vedere
  assert.equal(posts(t.gh.calls).length, 1);
  await t.run(at("19:55")); // 60:00
  assert.equal(posts(t.gh.calls).length, 2);
});

test("după 19:55 (un cron schimbat din panou) nu citește și nu pornește nimic", async () => {
  const s = setup({ commits: [] });
  await s.run(at("19:56"));
  await s.run(at("20:25"));
  await s.run(at("23:55"));
  assert.deepEqual(s.gh.calls, []);
});

test("rulările cerute se caută pe main, pe mai multe pagini", async () => {
  const s = setup({ commits: [], post: () => new Error("timeout") });
  await s.run(at("11:55"));
  const id = s.store.day().starts[0].id;
  s.world.post = () => 204;
  s.world.dispatched = [...Array.from({ length: 25 }, (_, i) => `${DAY}T1155Z-${String(i).padStart(8, "a")}`), id];
  await s.run(at("12:25"));
  assert.equal(s.store.day().starts[0].outcome, "acceptat");
  assert.ok(s.gh.calls.some((c) => c.path.includes("branch=main&event=workflow_dispatch") && c.path.endsWith("page=2")));
});

test("un Durable Object indisponibil oprește trecerea înaintea oricărei cereri de scriere", async () => {
  const s = setup({ commits: [] });
  s.env.STARE = { idFromName: (n) => n, get: () => ({ fetch: async () => new Response("eroare", { status: 500 }) }) };
  await assert.rejects(s.run(at("12:25")), /Durable Object/);
  assert.deepEqual(posts(s.gh.calls), []);
});

test("modulul de intrare exportă numai handler-ul și clasa Durable Object-ului", async () => {
  const entry = await import("../index.mjs");
  assert.deepEqual(Object.keys(entry).sort(), ["Stare", "default"]);
  assert.equal(typeof entry.default.scheduled, "function");
});

test("evidența e pe zile: ziua nouă începe de la zero și se păstrează ultimele 7", async () => {
  const s = setup({ commits: [] });
  for (let d = 1; d <= 9; d += 1) await s.run(at("12:25", `2026-12-${String(d).padStart(2, "0")}`));
  assert.deepEqual(Object.keys(s.store.data.get("zile")), [3, 4, 5, 6, 7, 8, 9].map((d) => `2026-12-0${d}`));
  assert.equal(s.store.day("2026-12-09").starts.length, 1);
});

test("rezervarea e atomică: două treceri simultane nu fac două porniri", async () => {
  const store = durableObject();
  store.clock.t = at("12:25");
  const object = store.namespace.get();
  const ask = (nonce) =>
    object.fetch("https://stare/", {
      method: "POST",
      body: JSON.stringify({ op: "decide", day: DAY, minutes: 745, verdict: RELAUNCH, run: null, active: false, seen: [], alerts: {}, nonce }),
    }).then((r) => r.json());
  const [a, b] = await Promise.all([ask("00000001"), ask("00000002")]);
  assert.equal([a, b].filter((x) => x.actions.length).length, 1);
  assert.equal(store.day().starts.length, 1);
});

test("două invocări necunoscute pentru aceeași oră programată numără o singură necunoscută", async () => {
  const store = durableObject();
  const object = store.namespace.get();
  const ask = (minutes, nonce) =>
    object.fetch("https://stare/", {
      method: "POST",
      body: JSON.stringify({ op: "decide", day: DAY, minutes, verdict: RELAUNCH, run: null, active: null, seen: [], alerts: {}, nonce }),
    }).then((r) => r.json());
  store.clock.t = at("12:25");
  const first = await Promise.all([ask(745, "00000001"), ask(745, "00000002")]);
  assert.equal(first.filter((x) => x.actions.length).length, 0);
  assert.equal(store.day().starts.length, 0);
  assert.equal(store.day().unknown, 1);
  store.clock.t = at("12:55");
  const second = await Promise.all([ask(775, "00000003"), ask(775, "00000004")]);
  assert.equal(second.filter((x) => x.actions.length).length, 1);
  assert.equal(store.day().starts.length, 1);
});

test("o invocare întârziată pentru o oră deja depășită nu crește seria necunoscutelor", async () => {
  const store = durableObject();
  const object = store.namespace.get();
  const ask = (minutes, active, nonce) =>
    object.fetch("https://stare/", {
      method: "POST",
      body: JSON.stringify({ op: "decide", day: DAY, minutes, verdict: RELAUNCH, run: null, active, seen: [], alerts: {}, nonce }),
    }).then((r) => r.json());
  store.clock.t = at("12:25");
  await ask(745, null, "00000001");
  store.clock.t = at("12:55");
  await ask(775, true, "00000002");
  store.clock.t = at("13:25");
  await ask(805, null, "00000003");
  const late = await ask(745, null, "00000004");
  assert.equal(late.actions.length, 0);
  assert.equal(store.day().unknown, 1);
  assert.equal(store.day().starts.length, 0);
  store.clock.t = at("13:55");
  const next = await ask(835, null, "00000005");
  assert.equal(next.actions.length, 1);
});

test("după o trecere încheiată cu reușită, necunoscutele (duplicatul ei, orele următoare) nu mai pornesc nimic", async () => {
  const store = durableObject();
  const object = store.namespace.get();
  const ask = (minutes, verdict, active, nonce) =>
    object.fetch("https://stare/", {
      method: "POST",
      body: JSON.stringify({ op: "decide", day: DAY, minutes, verdict, run: null, active, seen: [], alerts: {}, nonce }),
    }).then((r) => r.json());
  store.clock.t = at("12:55");
  await ask(775, RELAUNCH, true, "00000001");
  store.clock.t = at("13:25");
  await ask(805, DONE, false, "00000002");
  const dup = await ask(805, UNKNOWN, null, "00000003");
  assert.equal(dup.actions.length, 0);
  store.clock.t = at("13:55");
  const next = await ask(835, UNKNOWN, null, "00000004");
  assert.equal(next.actions.length, 0);
  store.clock.t = at("14:25");
  assert.equal((await ask(865, UNKNOWN, null, "00000005")).actions.length, 0);
  assert.equal(store.day().unknown, 0);
  assert.equal(store.day().starts.length, 0);
});

test("alerta de prag refuzată se retrimite la ultima trecere și cu verdictul necitit", () => {
  const starts = ["11:55", "13:25", "19:25"].map((h, i) => ({ id: `s${i}`, at: at(h), kind: "relansare", outcome: "acceptat" }));
  const record = {
    ...emptyDay(DAY),
    slot: 1165,
    starts,
    alerts: { "prag-atins": { outcome: "refuzat", at: at("19:25"), tries: 1 } },
  };
  const input = { day: DAY, minutes: 1195, verdict: UNKNOWN, run: null, active: false, seen: [], alerts: {}, nonce: "00000009" };
  const decision = decide(record, input, at("19:55"));
  assert.deepEqual(decision.actions.map((a) => [a.type, a.motiv]), [["alerta", "prag-atins"]]);
  assert.equal(decision.record.unknown, 1);
});

test("o trecere întârziată, cu citiri dinaintea confirmării, nu redeschide ziua confirmată", async () => {
  const store = durableObject();
  const object = store.namespace.get();
  const ask = (verdict, nonce) =>
    object.fetch("https://stare/", {
      method: "POST",
      body: JSON.stringify({ op: "decide", day: DAY, minutes: 1105, verdict, run: null, active: false, seen: [], alerts: {}, nonce }),
    }).then((r) => r.json());
  store.clock.t = at("18:25");
  await ask(DONE, "00000001");
  const late = await ask(RELAUNCH, "00000002");
  assert.equal(late.actions.length, 0);
  store.clock.t = at("18:55");
  const later = await object
    .fetch("https://stare/", {
      method: "POST",
      body: JSON.stringify({ op: "decide", day: DAY, minutes: 1135, verdict: RELAUNCH, run: null, active: false, seen: [], alerts: {}, nonce: "00000003" }),
    })
    .then((r) => r.json());
  assert.equal(later.actions.length, 0);
  assert.equal(store.day().starts.length, 0);
  assert.deepEqual(store.day().alerts, {});
});

test("o trecere întârziată cu citiri bune nu șterge o necunoscută mai recentă", async () => {
  const store = durableObject();
  const object = store.namespace.get();
  const ask = (minutes, verdict, active, nonce) =>
    object.fetch("https://stare/", {
      method: "POST",
      body: JSON.stringify({ op: "decide", day: DAY, minutes, verdict, run: null, active, seen: [], alerts: {}, nonce }),
    }).then((r) => r.json());
  store.clock.t = at("19:25");
  await ask(1165, UNKNOWN, false, "00000001");
  await ask(1135, RELAUNCH, true, "00000002");
  assert.equal(store.day().unknown, 1);
  store.clock.t = at("19:55");
  const last = await ask(1195, UNKNOWN, false, "00000003");
  assert.equal(last.actions.filter((a) => a.type === "pornire").length, 1);
});

test("decide: o pornire rezervată, fără rezultat (Worker oprit după rezervare), amână ca una incertă", () => {
  const record = { ...emptyDay(DAY), starts: [{ id: "x", at: at("12:25"), kind: "relansare", outcome: "rezervat" }] };
  const input = { day: DAY, minutes: 775, verdict: RELAUNCH, run: null, active: false, seen: [], alerts: {}, nonce: "00000009" };
  assert.match(decide(record, input, at("12:55")).note, /incertă/);
  assert.equal(decide(record, input, at("13:25")).actions[0].type, "pornire");
});

// --- Limitele planului Workers Free ------------------------------------------------------------------

function realisticCommit(i) {
  // Mărimea unui commit din API-ul GitHub (~3,8 KB, măsurată pe ramura data la 2026-12-03).
  return {
    sha: i.toString(16).padStart(40, "0"),
    commit: { message: `Alt commit ${i}\n\n${"x".repeat(200)}`, author: { email: "operator@example.invalid", name: "o", date: "" } },
    padding: "p".repeat(3500),
  };
}

// Cererile externe ale unei singure treceri (citiri și scrieri), numărate pe GitHub-ul simulat.
async function perPass(s, when) {
  const before = s.gh.calls.length;
  await s.run(when);
  return s.gh.calls.length - before;
}

test("drumul cu paginare: cel mult MAX_PAGES pagini de commit-uri, apoi stare necunoscută", async () => {
  const s = setup({ commits: Array.from({ length: 250 }, (_, i) => realisticCommit(i)) });
  assert.equal(await perPass(s, at("12:25")), 5 + 2 + 1 + 1);
  assert.equal(s.gh.calls.filter((c) => c.path.startsWith("commits")).length, 2);
  assert.equal(s.store.day().unknown, 1);
});

test("drumul cel mai lung: citirile se opresc la MAX_READS, iar fiecare trecere rămâne sub 50 de cereri", async () => {
  // 30 de commit-uri complete ale zilei, fiecare cu altă rulare, neconfirmată la arhivare: citiri multe.
  const commits = [];
  const runs = {};
  for (let i = 1; i <= 30; i += 1) {
    commits.push({ commit: { message: `Datele din ${DAY}\n\nRularea: ${i}\nArhiva: ${SHA}\nModul: complet\nRaportul schimbărilor: scris`, author: { email: BOT } } });
    runs[i] = { rulare: { path: ".github/workflows/daily.yml", head_branch: "main", created_at: `${DAY}T12:00:00Z`, run_attempt: 1 }, incercari: [[]] };
  }
  const s = setup({ commits, runs });
  const first = await perPass(s, at("16:25"));
  assert.equal(first, MAX_READS); // verdictul a consumat restul; rulările cerute și alertele nu mai încap
  const second = await perPass(s, at("18:55")); // a doua necunoscută: pornire, alertă de seară
  assert.equal(second, MAX_READS + 2);
  const third = await perPass(s, at("19:55")); // prima necunoscută după pornire: amână, fără cerere
  assert.equal(third, MAX_READS);
  assert.match(s.logs.at(-1), /stare necunoscută: amân o trecere/);
  for (const n of [first, second, third]) assert.ok(n <= 50);
});

function cpuMs(fn) {
  const start = process.cpuUsage();
  return fn().then(() => {
    const used = process.cpuUsage(start);
    return (used.user + used.system) / 1000;
  });
}

// Răspunsurile primite de o trecere, făcute încă o dată ca în simulare (JSON, Response) și parsate, fără dispecer: cât
// costă pe această mașină numai datele. Etalonul testului de mai jos. Trecerea măsurată cuprinde aceeași simulare, deci
// raportul dintre ele nu spune de câte ori costă logica dispecerului, ci cât adaugă ea peste date.
async function replay(bodies) {
  for (const body of bodies) await new Response(JSON.stringify(body)).json();
}

// Timpul în ms depinde de mașină (pe GitHub, aceeași trecere a luat 3,8 și 12,2 ms; 16 decembrie 2026), deci nu se
// compară cu limita de 10 ms din Workers: încadrarea în ea se vede în Workers Logs (cpuTime) după publicare. Aici se
// verifică ce poate strica o schimbare de cod, oricât de repede ar merge mașina: câte cereri face o trecere, câți KB
// citește și de câte ori mai mult procesor cere decât etalonul. Pragurile raportului sunt peste cele mai mari valori
// măsurate și pe o mașină încetinită (1,4 la paginare; 1,8 la cel mai lung; 2,1 la relansare; 2,5 la succes; 4 la
// eroare, unde etalonul e aproape zero).
test("CPU: drumurile de succes, eroare, paginare și cel mai lung, pe răspunsuri de mărime reală", async (t) => {
  const done = CASES.cazuri.find((x) => x.asteptat[0] === DONE);
  // Mărimea reală a răspunsurilor: o rulare ~13 KB, joburile unei încercări ~17 KB, o rulare listată ~13 KB.
  const pad = "p".repeat(12_000);
  const runs = Object.fromEntries(
    Object.entries(done.rulari).map(([k, v]) => [k, { rulare: { ...v.rulare, pad }, incercari: v.incercari.map((jobs) => jobs.map((j) => ({ ...j, steps: "s".repeat(1500) }))) }]),
  );
  const longest = { commits: [], runs: {} };
  for (let i = 1; i <= 30; i += 1) {
    longest.commits.push({ commit: { message: `Datele din ${DAY}\n\nRularea: ${i}\nArhiva: ${SHA}\nModul: complet\nRaportul schimbărilor: scris`, author: { email: BOT } } });
    longest.runs[i] = { rulare: { path: ".github/workflows/daily.yml", head_branch: "main", created_at: `${DAY}T12:00:00Z`, run_attempt: 1, pad }, incercari: [[{ name: "x", conclusion: "success", steps: "s".repeat(16_000) }]] };
  }
  const paths = {
    succes: { commits: [...Array.from({ length: 20 }, (_, i) => realisticCommit(i)), ...done.commits], runs },
    eroare: { commits: [], fail: (p) => p.startsWith("commits") },
    relansare: {
      commits: Array.from({ length: 30 }, (_, i) => realisticCommit(i)),
      dispatched: Array.from({ length: 59 }, (_, i) => `${DAY}T1155Z-${String(i).padStart(8, "0")}`),
      runPadding: { pad },
    },
    paginare: { commits: Array.from({ length: 250 }, (_, i) => realisticCommit(i)) },
    "cel mai lung": longest,
  };
  // Cel mult: [cereri, KB citiți, raportul față de etalon].
  const limits = {
    succes: [11, 100, 4],
    eroare: [8, 1, 8],
    relansare: [11, 850, 4],
    paginare: [9, 800, 2.5],
    "cel mai lung": [44, 560, 3],
  };
  const over = [];
  for (const [name, world] of Object.entries(paths)) {
    const fresh = () => {
      const s = setup(structuredClone({ ...world, fail: undefined, createdAt: undefined }));
      s.world.fail = world.fail;
      return s;
    };
    const first = fresh();
    const bodies = [];
    const answer = first.gh.fetchImpl;
    first.gh.fetchImpl = async function (url, init) {
      const response = await answer(url, init);
      const text = await response.clone().text();
      if (text) bodies.push(JSON.parse(text));
      return response;
    };
    await first.run(at("12:25"));
    const kb = bodies.reduce((n, body) => n + Buffer.byteLength(JSON.stringify(body)), 0) / 1024;
    const own = [];
    const base = [];
    for (let i = 0; i < 25; i += 1) {
      const s = fresh();
      own.push(await cpuMs(() => s.run(at("12:25"))));
      base.push(await cpuMs(() => replay(bodies)));
    }
    const median = (xs) => xs.sort((x, y) => x - y)[12];
    const [mine, reference] = [median(own), median(base)];
    const count = first.gh.calls.length;
    const ratio = mine / reference;
    t.diagnostic(
      `${name}: ${count} cereri, ${kb.toFixed(0)} KB, CPU median ${mine.toFixed(2)} ms, etalon ${reference.toFixed(2)} ms, raport ${ratio.toFixed(2)}`,
    );
    const [maxCount, maxKb, maxRatio] = limits[name];
    if (count > maxCount) over.push(`${name}: ${count} cereri, peste ${maxCount}`);
    if (kb > maxKb) over.push(`${name}: ${kb.toFixed(0)} KB, peste ${maxKb}`);
    if (ratio > maxRatio) over.push(`${name}: de ${ratio.toFixed(2)} ori etalonul, peste ${maxRatio}`);
  }
  assert.deepEqual(over, []);
});
