# Operare

Ce trebuie știut ca site-ul să ruleze zilnic. Interesează numai pe cine întreține proiectul; pentru a lucra
la cod ajunge `README.md`.

## Rularea zilnică

`.github/workflows/daily.yml` preia datele, construiește site-ul fără secrete, îl publică pe Cloudflare Pages,
pune arhiva brută a zilei (.tar.gz) în R2 și salvează starea pe ramura `data` (`scripts/ci_state.sh`). Când
schimbările zilei cuprind una care merită o alertă (`changes.alerting`), deschide un issue "Schimbări <zi>"; la
un eșec, deschide un issue de eșec.

O rulare programată, ori una pornită de declanșator, se oprește imediat când ultimul commit de pe ramura `data`
este "Datele din <zi>" de azi, așa că pornirile în plus nu costă nimic.

### Variabile și secrete

Setate în repo (Settings → Secrets and variables → Actions):

| Nume | Tip | Ce este |
|---|---|---|
| `CLOUDFLARE_ACCOUNT_ID` | variabilă | Contul Cloudflare |
| `CF_PAGES_PROJECT` | variabilă | Proiectul Cloudflare Pages în care se publică |
| `R2_BUCKET` | variabilă | Bucket-ul R2 pentru arhivele brute |
| `CF_PAGES_TOKEN` | secret | Token Cloudflare cu permisiunea Pages: Edit |
| `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | secret | Cheile S3 ale unui token API R2 cu Object Read & Write numai pe `R2_BUCKET` |

Amănunte (de ce R2 merge prin API-ul S3 și nu prin wrangler) în comentariul de la începutul lui `daily.yml`.

## Declanșatorul

Programările din GitHub Actions pot porni cu ore de întârziere sau deloc. De aceea rularea zilei o cere un Worker
Cloudflare, `worker/trigger.js`, cu un Cron Trigger la 11:47 și unul la 13:47 UTC (după ce hotărârile Curții
din acea zi au ajuns de obicei în Cellar; amănunte în comentariul din `daily.yml`). El cere API-ului GitHub o
rulare manuală a lui `daily.yml` pe `main`, cu `scheduled` pus pe `true`, iar jobul `due` o tratează ca pe una
programată (se oprește dacă datele zilei sunt deja salvate; numai programările GitHub sunt oprite și când ajung
la el înainte de 11:00 UTC). Patru programări GitHub, între 11:47 și 14:47 UTC, rămân ca rezervă. Worker-ul nu
are cod de construit și nu are handler `fetch`; se pune în contul Cloudflare din panou.

### Punerea lui în funcțiune

**Înainte de toate:** `daily.yml` cu inputul `scheduled` trebuie să fie pe `main` înainte de primul cron. Altfel GitHub refuză pornirea (HTTP 422, input necunoscut), iar Worker-ul o raportează ca eroare.

1. **Tokenul GitHub.** Pe GitHub, în contul care deține repo-ul: Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token. Resource owner: contul repo-ului; Expiration: o dată de expirare (de notat când trebuie înlocuit); Repository access: Only select repositories, numai repo-ul site-ului; Permissions → Repository permissions → Actions: Read and write (Metadata: Read-only se adaugă singur). Nimic altceva.
2. **Worker-ul.** În Cloudflare: Workers & Pages → Create → Worker → Start with Hello World, cu numele `declansator-zilnic` → Deploy → Edit code: se înlocuiește tot codul cu `worker/trigger.js` → Deploy.
3. **Setările lui** (Settings):
   - Variables and Secrets → Add: tip Text, `GITHUB_REPO` = `<proprietar>/<repo>`; tip Secret, `GITHUB_TOKEN` = tokenul de la pasul 1. Deploy.
   - Observability: Workers Logs pornit (ca mesajul unei erori să rămână în Logs).
   - Domains & Routes: se dezactivează `workers.dev` și Preview URLs.
   - Trigger Events → Add → Cron Triggers: `47 11 * * *`, apoi încă unul, `47 13 * * *`. Un cron adăugat sau schimbat poate avea nevoie de până la 15 minute ca să intre în vigoare: adăugat cu mai puțin de 20 de minute înaintea orei lui, poate rata prima execuție (și rulează abia a doua zi).
4. **Proba.** Panoul nu are un buton care să pornească pe loc un cron publicat: se adaugă temporar un Cron Trigger la cel puțin 20 de minute în viitor (de ex. `45 14 * * *` pentru 14:45 UTC, adăugat cel târziu la 14:25), se așteaptă să apară pe GitHub o rulare `daily` nouă, de tip `workflow_dispatch`, care se oprește la `due` dacă datele zilei sunt deja salvate, apoi se șterge acel cron. Dacă nu apare: Settings → Trigger Events → View events arată ultimele 100 de execuții și dacă au reușit (la un Worker nou, apariția evenimentelor poate dura până la 30 de minute), iar Logs arată mesajul erorii.

Un eșec al declanșatorului nu anunță pe nimeni: când tokenul expiră, fiecare cron eșuează (HTTP 401) până la înlocuirea lui (pasul 1, apoi secretul de la pasul 3), iar rularea zilei depinde atunci de programările GitHub.

## Portalul legislativ

Portalul legislativ (legislatie.just.ro) refuză conexiunile de pe runner-ele GitHub, așa că rularea zilnică
(`LEGISLATIE=remote`) doar păstrează rezultatele anterioare. Le aduce la zi `scripts/legislatie_local.sh`,
pornit de mână de pe un calculator din România:

```sh
scripts/legislatie_local.sh --dry-run   # arată ce s-ar schimba, fără push
scripts/legislatie_local.sh             # întreabă portalul și face push cu rezultatul pe ramura data
```

Scriptul ia cea mai nouă arhivă a portalului de pe ramura `data` și întreabă directivele listate de rularea
zilnică; rularea zilnică următoare pune rezultatul pe site.

## Ce rămâne privat

`scripts/public_files.txt` listează tot ce poate fi în repo; `scripts/check_public.sh` verifică lista (și
caută nume, căi locale, trimiteri la fișiere private și date de autentificare) în CI și poate rula ca hook
pre-commit. `scripts/export_public.sh` copiază numai fișierele listate într-un folder gol.
