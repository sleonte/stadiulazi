// Dispecerul rulării zilnice: un Worker Cloudflare cu Cron Trigger („25,55 10-19 * * *”, UTC) care se asigură
// că fiecare zi UTC are o rulare zilnică completă confirmată. Programările din GitHub Actions au pornit cu
// 8-9 h întârziere în noiembrie 2026, iar după mutarea repo-ului, la 2026-11-29, niciuna nu pornise la
// 2026-11-30 până la 13:18 UTC; de aceea rularea o cere Worker-ul. `daily.yml` nu mai are programări
// (scoase la 2026-12-05): Worker-ul e singurul care cere rularea zilei, iar jobul `due` oprește orice rulare
// care nu mai e necesară.
//
// La fiecare trecere, între 10:25 și 19:55 UTC (de ce de la această oră: comentariul din daily.yml):
//   1. aplică regula „completei confirmate a zilei”, aceeași ca scripts/completa_zilei.py (aceleași cazuri,
//      tests/completa_cazuri.json): „reușită” → nicio pornire (numai verificările registrului, pasul 4);
//   2. dacă o rulare a lui daily.yml pe main e activă (requested, queued, pending, waiting, in_progress),
//      oricând ar fi fost creată → nimic (rulările active se citesc înaintea verdictului);
//   3. „arhiva de reîncărcat” → reia joburile eșuate ale acelei rulări (rerun-failed-jobs);
//      „de relansat” → cere o rulare nouă (workflow_dispatch) cu `mod: complet` și un identificator de
//      operație, pe care daily.yml îl pune în numele rulării (`run-name`), ca o trecere următoare s-o
//      găsească și după o cerere cu rezultat incert;
//   4. după completa confirmată a zilei, de la 11:25 UTC, cel mult o dată pe oră și de cel mult CHECK_LIMIT ori pe
//      zi, cere o rulare `mod: actualizare` (o „verificare”, cu numele `daily actualizare [<identificator>]`),
//      dacă nimic din daily.yml nu rulează: jobul ei `due`
//      (scripts/registru_schimbat.py) o lasă să continue numai dacă registrul Comisiei s-a schimbat față de
//      instantaneul ultimei rulări. Pachetele lunare de proceduri de încălcare a dreptului UE apar în registru
//      după prima rulare a zilei (cel din 2026-12-16 nu era acolo la 10:25 UTC); fără verificări, ar fi
//      apărut abia a doua zi;
//   5. de la 18:25 UTC, o zi încă neîncheiată (sau a cărei stare nu s-a putut citi de două ori la rând)
//      primește o alertă („zi fără date”), chiar dacă o rulare e activă sau pragul e atins; odată cu a treia
//      pornire automată a zilei, alerta „prag atins”.
//
// Pornirile automate (rulări noi și reluări) sunt cel mult 3 pe zi, la cel puțin 55 de minute una de alta,
// măsurate pe ceasul Durable Object-ului `Stare` între rezervări. Întârzierea rezervării față de ora programată
// variază și este de obicei de câteva secunde; cu o pauză de exact o oră, trecerea de peste o oră era
// refuzată ori de câte ori întârzierea ei era mai mică decât a rezervării anterioare (la 2026-12-04, cu 0,963 s:
// rezervarea de la 12:47:33.963 a refuzat trecerea de la 13:47:33.000). Cu 55 de minute, trecerea de peste o oră
// e refuzată de pauză numai dacă întârzierea rezervării anterioare o depășește pe a ei cu peste 5 minute.
// Evidența lor stă în `Stare`: verificarea pragului și a pauzei și rezervarea pornirii sunt o singură operație,
// scrisă înaintea cererii către GitHub. O cerere fără răspuns (expirată, 5xx) rămâne numărată; o pornire nouă
// vine numai după pauză, dacă ziua tot nu e încheiată și nimic nu rulează. O citire
// eșuată a verdictului sau a rulărilor active amână o singură trecere; la a doua la rând, dispecerul pornește
// oricum (în buget), iar `due` hotărăște.
//
// Alertele le scrie .github/workflows/alerta-zi.yml (un issue deschis pe zi, idempotent), pornit de dispecer:
// tokenul Worker-ului nu poate scrie issue-uri. Dispecerul urmărește rularea alertei după numele ei și o
// retrimite dacă eșuează sau nu apare într-o oră (de cel mult 3 ori pe zi și motiv).
//
// Setările Worker-ului: worker/wrangler.toml, iar pașii sunt în docs/operare.md, „Dispecerul”.
//   GITHUB_REPO   variabilă text, din panou (keep_vars): „<proprietar>/<repo>”
//   GITHUB_TOKEN  secret
//
// Worker-ul nu răspunde la cereri HTTP: Durable Object-ul are un handler `fetch`, dar numai Worker-ul îl poate
// apela, iar adresele workers.dev și Preview URLs sunt oprite. Un eșec se vede în Workers Logs.
//
// Limitele planului Workers Free: cel mult 50 de cereri externe pe trecere (citirile se opresc la
// MAX_READS, iar cererile de scriere sunt cel mult 3) și 10 ms CPU (vezi worker/test/dispecer.test.mjs).
// Modulul de intrare este worker/index.mjs: exportă numai handler-ul și clasa Durable Object-ului.

export const WORKFLOW = ".github/workflows/daily.yml";
export const BOT = "41898282+github-actions[bot]@users.noreply.github.com";
export const SAVE_JOB = "Salvează starea pe ramura data";
const ARCHIVE_JOB = /^Arhivează datele brute \(([0-9a-f]{64})\)$/;
export const DONE = "reușită";
export const ARCHIVE = "arhiva de reîncărcat";
export const RELAUNCH = "de relansat";
export const UNKNOWN = "necunoscut";

// Mai puține decât în scripts/completa_zilei.py, ca o trecere să rămână în limitele planului: peste ele,
// starea e „necunoscută”, iar `due` (fără aceste limite) hotărăște după a doua trecere.
export const MAX_PAGES = 2;
export const MAX_ATTEMPTS = 20;
export const MAX_READS = 44;

export const OP_PAGES = 3;

// Orele (UTC) le dă cronul, dar le ține și codul: un cron schimbat din panou nu pornește rulări în afara lor.
export const FIRST_MINUTE = 10 * 60 + 25;
export const LAST_MINUTE = 19 * 60 + 55;
export const ALERT_MINUTE = 18 * 60 + 25;
export const ALERT_TRIES = 3;
const CLOCK_SKEW_MS = 60_000;
export const START_LIMIT = 3;
export const PAUSE_MS = 55 * 60 * 1000;
// Verificările registrului după completa zilei (pasul 4): prima la 11:25 UTC (13:25 ora României), apoi cel mult
// una pe oră, la cel puțin PAUSE_MS una de alta, deci cel mult 9 până la 19:55. Fiecare e o rulare scurtă a lui
// daily.yml (numai `due`), afară de cele care găsesc registrul schimbat.
export const CHECK_FIRST = 11 * 60 + 25;
export const CHECK_LIMIT = 9;
// După cât timp se retrimite o alertă nevăzută sau neconfirmată (wantAlert); nu e legat de pauza pornirilor.
export const ALERT_RETRY_MS = 60 * 60 * 1000;
const KEEP_DAYS = 7;
const ACTIVE = ["requested", "queued", "pending", "waiting", "in_progress"];
const REF = "main";
// Proprietarul: litere, cifre și cratime; repo-ul: și `.` și `_`, dar nu `.` sau `..` singure.
const REPO = /^[A-Za-z0-9-]+\/(?!\.\.?$)[A-Za-z0-9_.-]+$/;
const OPERATION = /^\d{4}-\d{2}-\d{2}T\d{4}Z-[0-9a-f]{8}$/;

// --- Regula: aceeași ca în scripts/completa_zilei.py -----------------------------------------------------

export function completeRun(message, authorEmail, day) {
  if (authorEmail !== BOT) return null;
  const lines = String(message).split(/\r\n|\r|\n/);
  if (lines[0] !== `Datele din ${day}`) return null;
  const fields = {};
  for (const line of lines.slice(1)) {
    const at = line.indexOf(": ");
    if (at >= 0) fields[line.slice(0, at)] = line.slice(at + 2);
  }
  const run = fields["Rularea"] ?? "";
  const digest = fields["Arhiva"] ?? "";
  if (!/^[1-9][0-9]*$/.test(run) || !/^[0-9a-f]{64}$/.test(digest)) return null;
  if (fields["Modul"] !== "complet" || fields["Raportul schimbărilor"] !== "scris") return null;
  return { run: Number(run), digest };
}

export function confirmed(run, day) {
  return Boolean(run) && run.path === WORKFLOW && run.branch === "main" && run.created === day && run.saved;
}

// `commits`: commit-urile ramurii `data`, cel mai nou primul; `evidence(rulare)`: ce spune API-ul Actions
// despre rulare, sau null dacă nu există. Întoarce [rezultatul, rularea lui].
export async function verdict(day, commits, evidence) {
  let reupload = null;
  for (const c of commits) {
    const found = completeRun(c.commit.message, c.commit.author.email, day);
    if (found === null) continue;
    const run = await evidence(found.run);
    if (!confirmed(run, day)) continue;
    if (run.archived.has(found.digest)) return [DONE, found.run];
    reupload ??= found.run;
  }
  return reupload ? [ARCHIVE, reupload] : [RELAUNCH, null];
}

// --- GitHub -----------------------------------------------------------------------------------------

export class GitHub {
  constructor(repo, token, fetchImpl = fetch) {
    this.repo = repo;
    this.token = token;
    // `fetch` se cheamă ca funcție liberă: pus ca metodă a obiectului, fetch-ul din Workers aruncă
    // „Illegal invocation” (văzut la prima trecere reală, 2026-12-03 19:47 UTC).
    this.fetch = (url, init) => fetchImpl(url, init);
    this.reads = 0;
    this.writes = 0;
  }

  async call(method, path, body) {
    return this.fetch(`https://api.github.com/repos/${this.repo}/${path}`, {
      method,
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${this.token}`,
        "Content-Type": "application/json",
        "User-Agent": "declansator-zilnic",
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      // Fiecare redirecționare ar fi încă o cerere externă, nenumărată: un 3xx e un răspuns ca oricare altul.
      redirect: "manual",
      signal: AbortSignal.timeout(20_000),
    });
  }

  // null pentru 404; orice alt răspuns care nu e 2xx este o citire eșuată.
  async get(path) {
    if (this.reads >= MAX_READS) throw new Error(`peste ${MAX_READS} citiri într-o trecere`);
    this.reads += 1;
    const response = await this.call("GET", path);
    if (response.status === 404) return null;
    if (!response.ok) throw new Error(`GET ${path}: HTTP ${response.status}`);
    return response.json();
  }

  // „acceptat” (2xx), „refuzat” (4xx: GitHub n-a pornit nimic) sau „incert” (5xx, expirare, conexiune).
  async post(path, body) {
    this.writes += 1;
    try {
      const response = await this.call("POST", path, body);
      const detail = response.ok ? "" : ` ${(await response.text()).slice(0, 300)}`;
      const outcome = response.ok ? "acceptat" : response.status < 500 ? "refuzat" : "incert";
      return { outcome, detail: `HTTP ${response.status}${detail}` };
    } catch (error) {
      return { outcome: "incert", detail: String(error) };
    }
  }
}

export async function dataCommits(gh, day) {
  const since = new Date(Date.parse(`${day}T00:00:00Z`) - 86_400_000).toISOString().slice(0, 10);
  const commits = [];
  for (let page = 1; page <= MAX_PAGES; page += 1) {
    const batch = await gh.get(`commits?sha=data&since=${since}T00:00:00Z&per_page=100&page=${page}`);
    if (!Array.isArray(batch)) throw new Error("răspuns neașteptat pentru commit-urile ramurii data");
    commits.push(...batch);
    if (batch.length < 100) return commits;
  }
  throw new Error(`peste ${MAX_PAGES * 100} commit-uri pe ramura data din ${since}`);
}

export async function runEvidence(gh, runId) {
  const run = await gh.get(`actions/runs/${runId}`);
  if (run === null) return null;
  if (![run.path, run.head_branch, run.created_at].every((v) => typeof v === "string")) {
    throw new Error(`rularea ${runId}: câmpuri lipsă`);
  }
  const attempts = Number(run.run_attempt);
  if (!Number.isInteger(attempts) || attempts < 1 || attempts > MAX_ATTEMPTS) {
    throw new Error(`rularea ${runId}: încercări neașteptate: ${run.run_attempt}`);
  }
  let saved = false;
  const archived = new Set();
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    const page = await gh.get(`actions/runs/${runId}/attempts/${attempt}/jobs?per_page=100`);
    if (page === null || !Array.isArray(page.jobs)) throw new Error(`rularea ${runId}: joburi lipsă`);
    for (const job of page.jobs) {
      if (job.conclusion !== "success") continue;
      saved ||= job.name === SAVE_JOB;
      const m = ARCHIVE_JOB.exec(job.name ?? "");
      if (m) archived.add(m[1]);
    }
  }
  return { path: run.path, branch: run.head_branch, created: run.created_at.slice(0, 10), saved, archived };
}

export async function readVerdict(gh, day) {
  const known = new Map(); // două commit-uri pot numi aceeași rulare
  const evidence = (runId) => {
    if (!known.has(runId)) known.set(runId, runEvidence(gh, runId));
    return known.get(runId);
  };
  return verdict(day, await dataCommits(gh, day), evidence);
}

// O rulare a lui daily.yml pe main care încă n-a terminat, oricând ar fi fost creată. Se întreabă toate
// stările: oricare găsită dă „activă”; niciuna găsită, dar cu o citire eșuată, dă eroare (necunoscut).
export async function activeRun(gh) {
  let failed = null;
  for (const status of ACTIVE) {
    try {
      const page = await gh.get(`actions/workflows/daily.yml/runs?branch=${REF}&status=${status}&per_page=1`);
      if (page === null || typeof page.total_count !== "number") throw new Error("listă de rulări neașteptată");
      if (page.total_count > 0) return true;
    } catch (error) {
      failed ??= error;
    }
  }
  if (failed) throw failed;
  return false;
}

// Identificatorii de operație din numele rulărilor manuale pe main create azi (`daily [<identificator>]`).
// Numai pentru evidență: o pornire găsită devine „acceptat”. O listă incompletă (peste OP_PAGES pagini) lasă
// pornirile negăsite cum erau.
export async function seenOperations(gh, day) {
  const seen = [];
  for (let page = 1; page <= OP_PAGES; page += 1) {
    const batch = await gh.get(
      `actions/workflows/daily.yml/runs?branch=${REF}&event=workflow_dispatch&created=%3E%3D${day}&per_page=20&page=${page}`,
    );
    if (batch === null || !Array.isArray(batch.workflow_runs)) throw new Error("listă de rulări neașteptată");
    for (const run of batch.workflow_runs) {
      const m = /\[(\d{4}-\d{2}-\d{2}T\d{4}Z-[0-9a-f]{8})\]$/.exec(run.display_title ?? "");
      if (m) seen.push(m[1]);
    }
    if (batch.workflow_runs.length < 20) break;
  }
  return seen;
}

// Rulările lui alerta-zi.yml ale zilei, pe motiv (`alerta-zi [<zi> <motiv>]`), cea mai nouă prima: ora creării
// și starea („reușită”, „eșuată” sau „în curs”).
export async function alertRuns(gh, day) {
  // Numai rulările cerute pe main: una de pe o ramură de probă, cu același nume, n-a scris alerta.
  const batch = await gh.get(
    `actions/workflows/alerta-zi.yml/runs?branch=${REF}&event=workflow_dispatch&created=%3E%3D${day}&per_page=20`,
  );
  if (batch === null || !Array.isArray(batch.workflow_runs)) throw new Error("listă de rulări neașteptată");
  const found = {};
  for (const run of batch.workflow_runs) {
    const m = /^alerta-zi \[(\d{4}-\d{2}-\d{2}) (zi-fara-date|prag-atins)\]$/.exec(run.display_title ?? "");
    const created = Date.parse(run.created_at);
    if (!m || m[1] !== day || Number.isNaN(created)) continue;
    const state = run.status !== "completed" ? "în curs" : run.conclusion === "success" ? "reușită" : "eșuată";
    (found[m[2]] ??= []).push({ created, state });
  }
  return found;
}

// --- Decizia: pură, aplicată atomic în Durable Object ---------------------------------------------------

export function emptyDay(day) {
  return { day, starts: [], unknown: 0, alerts: {} };
}

// Alerta se (re)trimite dacă n-a fost trimisă, dacă cererea ei a fost refuzată sau rularea ei a eșuat, ori dacă
// rularea ei nu s-a văzut într-o oră; de cel mult ALERT_TRIES ori pe zi și motiv. Workflow-ul e idempotent.
function wantAlert(r, motiv, now) {
  const a = r.alerts[motiv];
  if (!a) return true;
  if (a.outcome === "confirmat" || a.tries >= ALERT_TRIES) return false;
  // „În curs” cât timp rularea se vede așa; nevăzută o oră (citire eșuată, ieșită din listă), se retrimite.
  if (a.outcome === "în curs") return now - a.seenAt >= ALERT_RETRY_MS;
  return ["refuzat", "eșuat"].includes(a.outcome) || now - a.at >= ALERT_RETRY_MS;
}

function reserveAlert(r, actions, motiv, now) {
  r.alerts[motiv] = { outcome: "rezervat", at: now, tries: (r.alerts[motiv]?.tries ?? 0) + 1 };
  actions.push({ type: "alerta", motiv });
}

// `record`: evidența zilei (sau null); `input`: { day, minutes, verdict, run, active, seen, alerts, nonce };
// `now`: ceasul Durable Object-ului (ora reală a rezervării, nu ora programată a trecerii). Întoarce
// { record, actions, note }; pornirile și alertele din `actions` sunt deja rezervate în `record`.
export function decide(record, input, now) {
  const r = record && record.day === input.day ? structuredClone(record) : emptyDay(input.day);
  const actions = [];
  const found = [];
  const done = (note) => ({ record: r, actions, note, found });
  // Evidența: pornirile găsite după identificator, rulările alertelor.
  for (const start of [...r.starts, ...(r.checks ?? [])]) {
    if ((start.kind === "relansare" || start.kind === "verificare") && start.outcome !== "acceptat" && input.seen.includes(start.id)) {
      start.outcome = "acceptat";
      start.found = true;
      found.push(`${start.kind === "verificare" ? "verificarea registrului" : "relansarea"} ${start.id}`);
    }
  }
  // O rulare a alertei ține de ultima ei trimitere numai dacă e creată după rezervarea ei (cu o marjă pentru
  // ceasuri): rezultatul unei trimiteri mai vechi nu se socotește pentru una nouă.
  for (const [motiv, a] of Object.entries(r.alerts)) {
    const run = (input.alerts[motiv] ?? []).find((x) => x.created >= a.at - CLOCK_SKEW_MS);
    if (a.outcome === "confirmat" || !run) continue;
    a.outcome = run.state === "reușită" ? "confirmat" : run.state === "eșuată" ? "eșuat" : "în curs";
    if (a.outcome === "în curs") a.seenAt = now;
  }
  // Ora programată cea mai nouă văzută de vreo trecere a zilei (`slot`); o trecere pentru o oră deja văzută
  // nu poate crește seria necunoscutelor.
  const fresh = !(typeof r.slot === "number" && input.minutes <= r.slot);
  if (fresh) r.slot = input.minutes;
  // Confirmarea zilei rămâne în evidență: completa confirmată nu se desface (aceeași regulă ca în `due`), deci o
  // trecere întârziată, cu citiri făcute înaintea confirmării, nu redeschide ziua.
  if (input.verdict === DONE) r.done = true;
  if (r.done) {
    r.unknown = 0;
    // O alertă de prag deja trimisă, dar refuzată sau neconfirmată, se termină de trimis și după reușită.
    if (r.alerts["prag-atins"] && wantAlert(r, "prag-atins", now)) reserveAlert(r, actions, "prag-atins", now);
    return done(`ziua are o rulare completă confirmată${check(r, input, actions, now)}`);
  }
  let kind = input.verdict === ARCHIVE ? "reincarcare" : "relansare";
  let forced = false;
  // Alertele datorate se (re)trimit înaintea oricărui „nimic de pornit” (și cu o rulare activă sau cu rulările
  // active necitite); un verdict necunoscut pentru prima dată amână numai alerta de seară, cu tot cu pornirea.
  const alerts = () => {
    if (input.minutes >= ALERT_MINUTE && wantAlert(r, "zi-fara-date", now)) reserveAlert(r, actions, "zi-fara-date", now);
    if (r.starts.length >= START_LIMIT && wantAlert(r, "prag-atins", now)) reserveAlert(r, actions, "prag-atins", now);
  };
  if (input.verdict !== UNKNOWN) alerts();
  // Alerta de prag depinde numai de evidență: se (re)trimite și când verdictul nu s-a putut citi.
  else if (r.starts.length >= START_LIMIT && wantAlert(r, "prag-atins", now)) reserveAlert(r, actions, "prag-atins", now);
  if (input.verdict === UNKNOWN || input.active === null) {
    // Se numără o singură necunoscută pe oră programată și numai la o oră mai nouă decât oricare trecere
    // văzută: o invocare repetată sau întârziată (cronul Cloudflare poate repeta una) doar amână, nu
    // grăbește pornirea forțată.
    if (fresh === false) return done("stare necunoscută la o oră deja văzută: amân");
    r.unknown += 1;
    if (r.unknown < 2) return done("stare necunoscută: amân o trecere");
    // A doua la rând: pornește oricum (în buget), iar `due` hotărăște; următoarea necunoscută amână iar.
    r.unknown = 0;
    forced = true;
    if (input.verdict === UNKNOWN) {
      kind = "relansare";
      alerts();
    }
  } else if (fresh) {
    // Numai o oră nouă rupe seria: o trecere întârziată cu citiri bune nu șterge o necunoscută mai recentă.
    r.unknown = 0;
  }
  if (input.active === true) return done("o rulare a lui daily.yml pe main e activă");
  if (r.starts.length >= START_LIMIT) return done(`pragul de ${START_LIMIT} porniri automate e atins`);
  const last = r.starts.at(-1);
  if (last && now - last.at < PAUSE_MS) {
    const why = ["rezervat", "incert"].includes(last.outcome) ? "soarta pornirii anterioare e incertă" : "pauza";
    return done(`${why}: ${last.id}, rezervată la ${new Date(last.at).toISOString()}`);
  }
  const start = {
    id: `${input.day}T${String(Math.floor(input.minutes / 60)).padStart(2, "0")}${String(input.minutes % 60).padStart(2, "0")}Z-${input.nonce}`,
    at: now,
    kind,
    run: kind === "reincarcare" ? input.run : null,
    outcome: "rezervat",
  };
  r.starts.push(start);
  actions.unshift({ type: "pornire", ...start });
  // A treia pornire e ultima a zilei: alerta pleacă acum, ca să nu se piardă dacă e și ultima trecere.
  if (r.starts.length === START_LIMIT && wantAlert(r, "prag-atins", now)) reserveAlert(r, actions, "prag-atins", now);
  return done(`pornire rezervată (${r.starts.length} din ${START_LIMIT}${forced ? ", după două stări necunoscute" : ""})`);
}

// O verificare a registrului după completa zilei (pasul 4), rezervată în `record`: numai când rulările active
// s-au putut citi și nu e niciuna (o actualizare încă în curs ar găsi altfel registrul „schimbat” încă o dată),
// de la CHECK_FIRST, la cel puțin PAUSE_MS de cea anterioară (măsurată pe ceasul Durable Object-ului, deci o
// trecere repetată sau întârziată nu cere încă una) și de cel mult CHECK_LIMIT ori pe zi.
// Nu ține de pornirile zilei: nici de prag, nici de pauza lor. Întoarce o notă pentru jurnal.
function check(r, input, actions, now) {
  r.checks ??= [];
  if (input.minutes < CHECK_FIRST) return "";
  if (input.active !== false) return input.active === true ? "; verificarea registrului așteaptă rularea activă" : "";
  if (r.checks.length >= CHECK_LIMIT) return "";
  const last = r.checks.at(-1);
  if (last && now - last.at < PAUSE_MS) return "";
  const id = `${input.day}T${String(Math.floor(input.minutes / 60)).padStart(2, "0")}${String(input.minutes % 60).padStart(2, "0")}Z-${input.nonce}`;
  r.checks.push({ id, at: now, kind: "verificare", outcome: "rezervat" });
  actions.push({ type: "verificare", id });
  return `; verificarea registrului ${r.checks.length} din ${CHECK_LIMIT} rezervată`;
}

export function settle(record, change) {
  const r = structuredClone(record);
  if (change.id) {
    const start = [...r.starts, ...(r.checks ?? [])].find((s) => s.id === change.id);
    if (start && start.outcome !== "acceptat") start.outcome = change.outcome;
  }
  if (change.motiv && r.alerts[change.motiv]?.outcome === "rezervat") r.alerts[change.motiv].outcome = change.outcome;
  return r;
}

// Durable Object-ul cu evidența pornirilor. `blockConcurrencyWhile` face din citire, decizie și scriere o
// singură operație: nicio altă cerere către obiect nu intră între ele, iar răspunsul pleacă după scriere.
export class Stare {
  constructor(state) {
    this.state = state;
    this.now = () => Date.now();
  }

  async fetch(request) {
    const { op, day, ...body } = await request.json();
    return this.state.blockConcurrencyWhile(async () => {
      const days = (await this.state.storage.get("zile")) ?? {};
      let result;
      if (op === "decide") {
        result = decide(days[day] ?? null, { day, ...body }, this.now());
        days[day] = result.record;
      } else if (op === "settle" && days[day]) {
        days[day] = settle(days[day], body);
        result = { record: days[day] };
      } else {
        return new Response("operație necunoscută", { status: 400 });
      }
      for (const old of Object.keys(days).sort().slice(0, -KEEP_DAYS)) delete days[old];
      await this.state.storage.put("zile", days);
      return Response.json(result);
    });
  }
}

async function store(env, payload) {
  const stub = env.STARE.get(env.STARE.idFromName("dispecer"));
  const response = await stub.fetch("https://stare/", { method: "POST", body: JSON.stringify(payload) });
  if (!response.ok) throw new Error(`Durable Object: HTTP ${response.status}`);
  return response.json();
}

// --- Trecerea ---------------------------------------------------------------------------------------------

export function clock(now) {
  const iso = new Date(now).toISOString();
  return { day: iso.slice(0, 10), minutes: Number(iso.slice(11, 13)) * 60 + Number(iso.slice(14, 16)) };
}

async function attempt(log, day, what, fn, fallback) {
  try {
    return await fn();
  } catch (error) {
    log(`dispecer ${day}: citire eșuată, ${what} (${error.message})`);
    return fallback;
  }
}

const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;

// `now`: ora programată a trecerii (controller.scheduledTime), care dă ziua și ora; pauza dintre porniri o
// măsoară Durable Object-ul pe ceasul lui.
export async function tick({ now, env, fetchImpl = fetch, nonce = () => crypto.randomUUID().slice(0, 8), log = console.log }) {
  if (!REPO.test(env.GITHUB_REPO ?? "")) throw new Error("GITHUB_REPO lipsește sau nu are forma <proprietar>/<repo>");
  if (!env.GITHUB_TOKEN || /\s/.test(env.GITHUB_TOKEN)) {
    throw new Error("secretul GITHUB_TOKEN lipsește sau conține spații ori rânduri noi");
  }
  const { day, minutes } = clock(now);
  if (minutes < FIRST_MINUTE || minutes > LAST_MINUTE) {
    log(`dispecer ${day}: în afara orelor ${hhmm(FIRST_MINUTE)}–${hhmm(LAST_MINUTE)} UTC, nimic de făcut`);
    return { day, note: "în afara orelor", gh: null };
  }
  const gh = new GitHub(env.GITHUB_REPO, env.GITHUB_TOKEN, fetchImpl);
  // Întâi rulările active, apoi verdictul: o rulare care se încheie între cele două citiri e văzută încheiată,
  // nu „nicio rulare activă” lângă un verdict de dinaintea ei.
  const active = await attempt(log, day, "rulările active", () => activeRun(gh), null);
  const [result, run] = await attempt(log, day, "starea zilei", () => readVerdict(gh, day), [UNKNOWN, null]);
  const seen = await attempt(log, day, "rulările cerute azi", () => seenOperations(gh, day), []);
  const alerts = await attempt(log, day, "rulările alertelor", () => alertRuns(gh, day), {});
  const id = nonce();
  if (!/^[0-9a-f]{8}$/.test(id)) throw new Error("identificator de operație nevalid");
  const decision = await store(env, { op: "decide", day, minutes, verdict: result, run, active, seen, alerts, nonce: id });
  log(`dispecer ${day}: ${result}${run ? ` (rularea ${run})` : ""}, activă: ${active ?? "necunoscut"}; ${decision.note}`);
  for (const found of decision.found ?? []) log(`dispecer ${day}: ${found} a pornit (găsită după identificator)`);
  // Fiecare acțiune rezervată se încearcă, oricum ar fi ieșit celelalte; o evidență care nu s-a putut scrie
  // (Durable Object indisponibil) se raportează la sfârșit, ca eroare a trecerii.
  const sent = [];
  const errors = [];
  for (const action of decision.actions) {
    let answer;
    if (["pornire", "verificare"].includes(action.type) && !OPERATION.test(action.id)) {
      errors.push(`identificator de operație nevalid: ${action.id}`);
      continue;
    }
    if (action.type === "pornire") {
      answer =
        action.kind === "reincarcare"
          ? await gh.post(`actions/runs/${action.run}/rerun-failed-jobs`)
          : await gh.post("actions/workflows/daily.yml/dispatches", {
              ref: REF,
              inputs: { scheduled: "true", mod: "complet", operatie: action.id },
            });
      log(`dispecer ${day}: ${action.kind} ${action.id}${action.run ? ` (rularea ${action.run})` : ""}: ${answer.outcome}, ${answer.detail}`);
    } else if (action.type === "verificare") {
      answer = await gh.post("actions/workflows/daily.yml/dispatches", {
        ref: REF,
        inputs: { scheduled: "true", mod: "actualizare", operatie: action.id },
      });
      log(`dispecer ${day}: verificarea registrului ${action.id}: ${answer.outcome}, ${answer.detail}`);
    } else {
      answer = await gh.post("actions/workflows/alerta-zi.yml/dispatches", {
        ref: REF,
        inputs: { zi: day, motiv: action.motiv },
      });
      log(`dispecer ${day}: alerta ${action.motiv}: ${answer.outcome}, ${answer.detail}`);
    }
    sent.push({ ...action, outcome: answer.outcome });
    const change = action.type === "alerta" ? { motiv: action.motiv } : { id: action.id };
    try {
      await store(env, { op: "settle", day, ...change, outcome: answer.outcome });
    } catch (error) {
      errors.push(`evidența pentru ${action.id ?? action.motiv} nu s-a putut scrie (${error.message})`);
    }
  }
  if (errors.length) throw new Error(`dispecer ${day}: ${errors.join("; ")}`);
  return { day, result, run, active, note: decision.note, actions: sent, gh };
}

export default {
  async scheduled(controller, env) {
    await tick({ now: controller.scheduledTime, env });
  },
};
