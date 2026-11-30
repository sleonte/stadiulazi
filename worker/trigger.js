// Declanșatorul rulării zilnice: un Worker Cloudflare cu Cron Trigger care cere API-ului GitHub
// (workflow_dispatch) pornirea lui `daily.yml`, cu inputul `scheduled` pus pe "true". Programările din
// GitHub Actions au pornit cu 8-9 h întârziere în noiembrie 2026, iar după mutarea repo-ului, la
// 2026-11-29, niciuna nu pornise la 2026-11-30 până la 13:18 UTC. Programările din `daily.yml` rămân ca
// rezervă: jobul `due` oprește orice rulare programată, de oriunde vine, când datele zilei sunt deja
// salvate.
//
// Setările Worker-ului (făcute în panoul Cloudflare; pașii sunt în README.md, „Declanșatorul”):
//   GITHUB_REPO   variabilă text: proprietarul și numele repo-ului, „<proprietar>/<repo>”
//   GITHUB_TOKEN  secret: un token fine-grained numai pentru acel repo, cu „Actions: Read and write”
//   Cron Triggers: „47 11 * * *” și „47 13 * * *” (UTC; de ce la aceste ore: comentariul din daily.yml)
//
// Worker-ul nu răspunde la cereri HTTP: nu are handler `fetch`, iar adresele workers.dev și Preview URLs
// se opresc din setări. Un eșec nu anunță pe nimeni: se vede în Cron Events și în Workers Logs.

const WORKFLOW = "daily.yml";
const REF = "main";
// Proprietarul: litere, cifre și cratime; repo-ul: și `.` și `_`, dar nu `.` sau `..` singure.
const REPO = /^[A-Za-z0-9-]+\/(?!\.\.?$)[A-Za-z0-9_.-]+$/;

export default {
  async scheduled(controller, env) {
    if (!REPO.test(env.GITHUB_REPO ?? "")) {
      throw new Error("GITHUB_REPO lipsește sau nu are forma <proprietar>/<repo>");
    }
    if (!env.GITHUB_TOKEN || /\s/.test(env.GITHUB_TOKEN)) {
      throw new Error("secretul GITHUB_TOKEN lipsește sau conține spații ori rânduri noi");
    }
    const response = await fetch(
      `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/${WORKFLOW}/dispatches`,
      {
        method: "POST",
        headers: {
          Accept: "application/vnd.github+json",
          Authorization: `Bearer ${env.GITHUB_TOKEN}`,
          "Content-Type": "application/json",
          "User-Agent": "declansator-zilnic",
          "X-GitHub-Api-Version": "2022-11-28",
        },
        // Valorile din `inputs` se trimit ca șiruri, cum le trimite și `gh workflow run -f scheduled=true`.
        body: JSON.stringify({ ref: REF, inputs: { scheduled: "true" } }),
        signal: AbortSignal.timeout(30_000),
      },
    );
    if (!response.ok) {
      const detail = (await response.text()).slice(0, 500);
      throw new Error(
        `GitHub a refuzat pornirea rulării (${controller.cron}): HTTP ${response.status} ${detail}`,
      );
    }
    console.log(
      `GitHub a acceptat cererea de pornire a rulării zilnice (${controller.cron}): HTTP ${response.status}`,
    );
  },
};
