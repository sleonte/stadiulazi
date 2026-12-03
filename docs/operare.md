# Operare

Ce trebuie știut ca site-ul să ruleze zilnic. Interesează numai pe cine întreține proiectul; pentru a lucra
la cod ajunge `dezvoltare.md`.

## Rularea zilnică

`.github/workflows/daily.yml` preia datele, construiește site-ul fără secrete, îl publică pe Cloudflare Pages,
pune arhiva brută a zilei (.tar.gz) în R2 și salvează starea pe ramura `data` (`scripts/ci_state.sh`). Când
schimbările zilei cuprind una care merită o alertă (`changes.alerting`), deschide un issue "Schimbări <zi>"; la
un eșec, deschide un issue de eșec.

O rulare programată, ori una pornită de dispecer, se oprește imediat când ziua UTC de azi are deja o rulare
completă confirmată, așa că pornirile în plus nu costă nimic. Regula e în `scripts/completa_zilei.py`: în
istoricul ramurii `data` (nu numai ultimul commit, fiindcă `scripts/legislatie_local.sh` pune și el commit-uri
cu același titlu) există commit-ul lui `save-state` al zilei, cu „Modul: complet” și „Raportul schimbărilor:
scris”, iar rularea numită în el („Rularea: ...”) îl confirmă: e o rulare a lui `daily.yml` pe `main`, creată în
acea zi UTC, cu `save-state` reușit și cu arhivarea reușită pentru exact sha256-ul din commit („Arhiva: ...”;
numele jobului de arhivare îl poartă). Dacă lipsește numai arhivarea, `due` nu pornește o rulare nouă, ci
avertizează: se reiau joburile eșuate ale acelei rulări („Re-run failed jobs”). La fiecare verificare, „de
relansat” permite pornirea, iar „reușită” și „arhiva de reîncărcat” o opresc; dacă `due` nu poate citi starea,
programarea continuă. O rulare cu raportul schimbărilor nescris nu încheie ziua; dacă o refac programările
următoare hotărăște aceeași regulă (după o completă anterioară confirmată, de exemplu, o rulare a doua eșuată se
reface numai de mână, fără `scheduled`). Cât timp verdictul rămâne „de relansat”, o eroare deterministă în raport face ca
fiecare pornire din zi să refacă rularea (până la șapte: trei ale dispecerului și cele patru programări); jobul de construire o
semnalează cu un avertisment. O
rulare pornită înainte de miezul nopții UTC, care preia datele după el, nu încheie ziua nouă: rularea trebuie
creată în ziua pe care o salvează.

O rulare manuală poate primi `mod`: `complet` (implicit, la fel ca rulările programate) sau `actualizare`,
rezervat rulărilor suplimentare de după completa zilei. Modul se scrie în commit-ul stării; numai o rulare
`complet` încheie ziua, iar una `actualizare` nu e oprită de `due`. Rulările stau la coadă în grupul de
concurență `daily` (`queue: max`): una pornită cât alta rulează nu o mai înlocuiește pe cea care așteaptă.

Arhiva brută ajunge în R2 sub `raw/raw-<zi>-<sha256>.tar.gz`, cu sha256-ul din commit-ul stării („Arhiva:
...”), deci reluarea arhivării unei rulări mai vechi din aceeași zi nu suprascrie arhiva alteia.

## Publicarea fără preluare

`.github/workflows/publica.yml` aduce pe site, în câteva minute, un merge în `main` care schimbă șabloanele,
CSS-ul, JS-ul, pipeline-ul sau conținutul editorial (`content/`), fără să aștepte rularea zilnică. Nu întreabă
nicio sursă și nu scrie pe ramura `data`. Fiecare publicare scrie în site `versiune.json` (rularea zilnică ale
cărei date le are, sha256-ul arhivei ei brute, commit-ul de cod); `publica.yml` îl citește, ia arhiva brută a
acelei rulări și starea salvată de ea pe `data` (commit-ul marcat „Arhiva: <sha256>”), reconstruiește site-ul cu
`pipeline.run --offline` și îl publică. Cele două publicări stau la coadă în același grup de concurență, iar o
rulare zilnică construită din alt commit decât main-ul de la sfârșitul ei pornește singură `publica.yml`. La un
pull request se face numai construirea, fără publicare.

`publica.yml` eșuează (fără să publice nimic) când nu are din ce reconstrui: arhiva brută a datelor publicate a
expirat (după 7 zile), starea lor nu s-a salvat, ori site-ul nu are `versiune.json` (publicat de o rulare zilnică
dinaintea acestui mecanism, inclusiv una veche repornită, al cărei build construiește din codul ei vechi).
Următoarea rulare zilnică reușită îl repune pe picioare; până atunci, un merge ajunge pe site cu ea. Nu publică
nici când site-ul nu servește încă ultimele date salvate pe `data`, nici un cod mai vechi decât cel de pe site. Nu publică
nici după o publicare zilnică eșuată sau neconfirmată (site-ul nu a servit noul `versiune.json` în 5 minute),
fiindcă ea poate deveni vizibilă oricând; o rezolvă următoarea programare din zi, care reface rularea, ori
„Re-run failed jobs” pe rularea zilnică. Reluarea merge numai dacă ramura `data` nu s-a schimbat de la build;
altfel `save-state` se oprește și e nevoie de o rulare nouă.

## Dispecerul

Programările din GitHub Actions pot porni cu ore de întârziere sau deloc. De aceea rularea zilei o cere un Worker
Cloudflare, dispecerul (`worker/dispecer.mjs`, configurat în `worker/wrangler.toml`), cu un Cron Trigger la
:17 și :47 între 11:17 și 19:47 UTC; prima trecere care face ceva este cea de la 11:47, după ce hotărârile
Curții din acea zi au ajuns de obicei în Cellar (amănunte în comentariul din `daily.yml`). La fiecare trecere:

- aplică aceeași regulă ca `due` (`scripts/completa_zilei.py`, pe aceleași cazuri: `tests/completa_cazuri.json`):
  la „reușită” nu face nimic și ține minte confirmarea: în ziua aceea nu mai pornește nimic (o completă confirmată nu
  se desface; nici dacă ramura `data` e rescrisă de mână: atunci rularea se pornește tot de mână);
- nu face nimic nici cât timp o rulare a lui `daily.yml` pe `main` nu s-a terminat, oricât de veche ar fi;
- la „arhiva de reîncărcat” reia joburile eșuate ale rulării numite („Re-run failed jobs”);
- la „de relansat” cere o rulare manuală a lui `daily.yml` pe `main`, cu `scheduled: true`, `mod: complet` și
  un identificator de operație, pe care rularea îl poartă în nume (`daily [<identificator>]`); `due` o tratează
  ca pe una programată.

Pornirile automate (rulări noi și reluări) sunt cel mult 3 pe zi, la cel puțin o oră una de alta; evidența lor
stă într-un Durable Object, se scrie înaintea fiecărei cereri către GitHub, iar ora se măsoară pe ceasul lui,
între rezervări (cu trecerile din 30 în 30 de minute, de obicei la 90 de minute). O cerere fără răspuns rămâne
numărată, iar o pornire nouă vine numai după pauză, dacă ziua tot nu e încheiată și nimic nu rulează;
identificatorul din numele rulării arată în evidență și în jurnal („relansarea <identificator> a pornit”) dacă cererea a pornit totuși ceva. O stare
care nu se poate citi (verdictul sau rulările active) amână o trecere; la a doua la rând (la o altă oră programată), dispecerul pornește
oricum, iar `due` hotărăște. De la 18:17 UTC, o zi încă neîncheiată (sau a cărei stare nu s-a putut citi de
două ori la rând) primește o alertă, iar a treia pornire automată a zilei, alta: le scrie `alerta-zi.yml`, ca
un singur issue deschis pe zi („Zi fără date complete <zi>”), care nu se închide singur dacă ziua se încheie
mai târziu. Dispecerul urmărește rularea alertei și o retrimite dacă eșuează (de cel mult 3 ori), iar
workflow-ul nu scrie de două ori aceeași alertă. Patru programări GitHub, între 11:47 și 14:47 UTC, rămân ca
rezervă. Jurnalul dispecerului este în Workers Logs.

Dispecerul se publică de pe calculatorul proprietarului, din rădăcina repo-ului, cu
`npx wrangler@4 deploy -c worker/wrangler.toml`, numai după ce `daily.yml` (cu inputurile `mod` și `operatie`)
și `alerta-zi.yml` sunt pe `main` (un input sau un workflow necunoscut face GitHub să refuze cererea) și după ce
tokenul lui poate citi și conținutul repo-ului. Se publică seara, după 19:47 UTC: evidența pornirilor începe
goală, iar o publicare în timpul zilei ar adăuga trei porniri la cele deja făcute de Worker-ul anterior.
Publicarea înlocuiește cronurile din panou cu cel din `worker/wrangler.toml`. Testele lui:
`node --test worker/test/dispecer.test.mjs` (în CI, jobul `worker`).

## Markdown pentru agenții AI

O cerere cu `Accept: text/markdown` (de obicei de la un agent AI) primește varianta Markdown a paginii, cu
`Content-Type: text/markdown`; fără acest antet, inclusiv în browsere, răspunsul rămâne HTML. Varianta este fișierul
`index.md` de lângă fiecare `index.html`, scris la construire de `pipeline/markdown.py` (conținutul din `<main>` și
din subsolul paginii, cu titlul, descrierea și adresa paginii în antetul YAML). O servește funcția Pages
`site/_worker.js`, copiată din `templates/_worker.mjs` și publicată de wrangler odată cu site-ul; `site/_routes.json`
o limitează la pagini (adresele fără punct), așa că fișierele statice, datele deschise, imaginile și planșele se
servesc direct. Funcția face parte din planul gratuit Workers: fiecare afișare a unei pagini, și de către un browser,
este o cerere din cele 100.000 pe zi ale contului, comune cu dispecerul (o zi în care cota se epuizează poate opri și
pornirile dispecerului; rămân programările de rezervă din `daily.yml`). În proiectul Pages, la Settings → Runtime,
setarea „Fail open” face ca, după epuizarea cotei, site-ul să fie servit tot static, adică HTML, până la miezul nopții
UTC; citită prin API la 2026-12-03, este activă pentru producție și pentru previzualizări (`fail_open: true`).
Funcția „Markdown for Agents” a Cloudflare ar face același lucru fără cod, dar numai pe planurile plătite ale zonei.
Testele funcției: `node --test worker/test/pagini.test.mjs` (în CI, jobul `worker`).

Configurarea conturilor (Cloudflare, GitHub) și a datelor de acces nu este descrisă în repo.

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

Înainte de a întreba portalul și din nou înainte de push, scriptul întreabă `gh run list --workflow daily.yml`
pentru repo-ul de pe github.com în care face push `origin` (și când adresa folosește un alias SSH din
`~/.ssh/config`) și, dacă o rulare zilnică e pornită sau în coadă, așteaptă să se termine (cel mult 75 de
minute). `gh` trebuie să fie autentificat cu un cont care vede repo-ul (alt cont decât cel implicit se alege cu
`GH_CONFIG_DIR`); fără el, scriptul doar avertizează. Dacă totuși un push ajunge pe `data` în timpul rulării
zilnice, `save-state` nu mai salvează starea (ar suprascrie push-ul) și eșuează cu un mesaj. Atunci se pornește
manual o rulare nouă a `daily.yml` pe `main`, fără `scheduled` (nu reluarea jobului): rularea nouă construiește
din ramura actualizată. O programare de rezervă din aceeași zi o face și ea, dacă verdictul lui `due` e „de
relansat” sau starea nu se poate citi (nu la „reușită” sau „arhiva de reîncărcat”, de la altă rulare a zilei): commit-ul scriptului, chiar cu titlul „Datele din <azi>”, nu e al lui `save-state` și nu
încheie ziua pentru `due`. Până atunci site-ul are deja datele zilei, dar
`publica.yml` nu publică. Dacă până la push arhiva de pe `data` s-a schimbat (o zi nouă sau alt push), scriptul
nu o suprascrie: pune în ea numai rezultatele întrebate acum, pentru directivele pe care le urmărește încă, fără
să înlocuiască un rezultat complet cu unul incomplet sau unul mai nou, schimbat între timp, cu unul mai vechi.
Dacă scriptul e întrerupt (Ctrl-C, o eroare, un push eșuat), rezultatele primite rămân în
`.git/legislatie-progres.json`; rularea următoare a scriptului le folosește și nu mai întreabă azi aceleași directive.
Fișierul se scrie după fiecare rezultat și se șterge după ce rezultatul a ajuns pe `data` (sau acolo era deja
același, verificat cu remote-ul). Dacă arhiva de pe `data` s-a schimbat între timp (o zi nouă, un push refuzat),
toate rezultatele din progres se reevaluează față de ea, fără cereri noi. Se șterge și când arhiva verificată are, pentru aceeași zi, alt rezultat complet:
acela are prioritate. Un răspuns incomplet peste un rezultat complet nu intră în rezultate: se notează
separat (`asked`), ca directiva să rămână eșuată azi fără o cerere nouă. `--dry-run` nu face push, deci îl lasă: rularea obișnuită de după îl folosește. O
directivă amânată sau eșuată azi rămâne amânată sau eșuată chiar dacă primește un rezultat mai vechi păstrat astfel.
Două execuții simultane ale scriptului în același repo nu sunt posibile: a doua iese (blocare pe
`.git/legislatie-progres.lock`, eliberată automat la ieșire).

## Edițiile MAE

Anexa lunară a MAE nu face parte din rularea zilnică: rularea nu descarcă nimic de la MAE și citește numai
edițiile din `content/mae/`. O ediție nouă se importă de mână, pe calculatorul proprietarului:

```sh
uv run python -m pipeline.mae <adresa PDF-ului>          # importul: content/mae/<data>.yaml, neverificat
uv run python -m pipeline.mae_sheet                      # fișa pentru verificarea făcută de un om
uv run python -m pipeline.mae_pdfium                     # B: a doua citire a PDF-ului
uv run python -m pipeline.mae_recenzie --edition <data>  # C: transcrierile oarbe ale rândurilor
```

Ediția este luată în calcul după una dintre cele două verificări: un om compară fiecare rând cu PDF-ul și
pune `checked`, sau A (registrul), B și C trec pe toate rândurile și se consemnează `auto_checked` cu
`auto_checks`. Un YAML neverificat pe `main` ascunde edițiile mai vechi de pe site, deci nu se integrează
până nu e verificat. Testele (și CI-ul) recalculează amprenta fiecărei ediții verificate automat; un rând
schimbat după verificare invalidează dovada automată (testul CI eșuează). La construire, ediția rămâne
verificată de un om dacă are `checked` valid; altfel oprește prefixul edițiilor afișate.

## Ce rămâne privat

`scripts/public_files.txt` listează tot ce poate fi în repo; `scripts/check_public.sh` verifică lista (și
caută nume, căi locale, trimiteri la fișiere private și date de autentificare) în CI și poate rula ca hook
pre-commit. `scripts/export_public.sh` copiază numai fișierele listate într-un folder gol.

## Runda de rezumate

Rezumatele actelor urmărite care nu au încă unul (de obicei regulamente și directive noi) le scrie o rundă
pornită de mână de pe calculatorul proprietarului, unde sunt instalate CLI-urile modelelor:

```sh
scripts/rezumate_local.sh --check     # fiecare agent din pipeline/prompts/agenti.toml răspunde?
scripts/rezumate_local.sh --list      # ce este de rezumat
scripts/rezumate_local.sh --dry-run   # runda, fără commit
scripts/rezumate_local.sh             # runda; push pe ramura rezumate/<zi>, pentru un PR
```

Un act cu sursa mai lungă de 400.000 de caractere este sărit, iar raportul o spune. Pentru un asemenea act,
limita se ridică explicit, numai pentru el: `scripts/rezumate_local.sh --only CELEX --max-source 900000 --timeout 3600`.
Opus 5.5 și Fable 5.2 au context de 1M de tokeni; pentru Astra, `agenti.toml` ridică fereastra lui Codex la 872.000.

Un model scrie, modelele-recenzent active din `pipeline/prompts/agenti.toml` verifică afirmație cu afirmație
față de aceeași sursă; intră numai ce aprobă toți. Gemini 4 Carbon este scos temporar (`enabled = false`), deci
acum verifică doi: Fable 5.2 și GPT-6.2 Astra. Raportul (verdictele, obiecțiile, ce nu a trecut) rămâne în `data/review/rezumate-<zi>.md`
și se pune în descrierea PR-ului. Recenzentul Codex este GPT-6.2 Astra; GPT-6.2 Sol este rezervat designului.
