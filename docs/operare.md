# Operare

Ce trebuie știut ca site-ul să ruleze zilnic. Interesează numai pe cine întreține proiectul; pentru a lucra
la cod ajunge `dezvoltare.md`.

## Rularea zilnică

`.github/workflows/daily.yml` preia datele, construiește site-ul fără secrete, îl publică pe Cloudflare Pages,
pune arhiva brută a zilei (.tar.gz) în R2 și salvează starea pe ramura `data` (`scripts/ci_state.sh`). În stare
intră și `data/processed/infografice/pachete.json`: adresele publicate ale edițiilor infograficului lunar
(`infografice/pachet/<zi>/`), ca o ediție să nu-și schimbe adresa; dacă una dispare (de exemplu două ediții unite),
rularea scrie „avertisment: edițiile pachetului lunar … nu mai există”. Caz rar: dacă o ediție și-a păstrat adresa după o zi dispărută și ziua aceea reapare mai târziu în alt pachet, adresa trece la pachetul nou, fără avertisment. Publicarea fără rulare (`publica.yml`) nu
salvează starea: fișierul apare la prima rulare zilnică. Când
schimbările zilei cuprind una care merită o alertă (`changes.alerting`), deschide un issue "Schimbări <zi>"; la
un eșec, deschide un issue de eșec.

O rulare `mod: complet` pornită de dispecer se oprește
imediat când ziua UTC de azi are deja o rulare completă confirmată (verificările registrului, rulări `mod:
actualizare`, au regula lor: „Dispecerul”, mai jos), așa că pornirile în plus nu costă nimic. Regula e în `scripts/completa_zilei.py`: în
istoricul ramurii `data` (nu numai ultimul commit, fiindcă `scripts/legislatie_local.sh` pune și el commit-uri
cu același titlu) există commit-ul lui `save-state` al zilei, cu „Modul: complet” și „Raportul schimbărilor:
scris”, iar rularea numită în el („Rularea: ...”) îl confirmă: e o rulare a lui `daily.yml` pe `main`, creată în
acea zi UTC, cu `save-state` reușit și cu arhivarea reușită pentru exact sha256-ul din commit („Arhiva: ...”;
numele jobului de arhivare îl poartă). Dacă lipsește numai arhivarea, `due` nu pornește o rulare nouă, ci
avertizează: se reiau joburile eșuate ale acelei rulări („Re-run failed jobs”). La fiecare verificare, „de
relansat” permite pornirea, iar „reușită” și „arhiva de reîncărcat” o opresc; dacă `due` nu poate citi starea,
rularea continuă. O rulare cu raportul schimbărilor nescris nu încheie ziua; dacă o refac pornirile
următoare ale dispecerului hotărăște aceeași regulă (după o completă anterioară confirmată, de exemplu, o rulare a doua eșuată se
reface numai de mână, fără `scheduled`). Cât timp verdictul rămâne „de relansat”, o eroare deterministă în raport face ca
fiecare pornire din zi să refacă rularea (până la trei, ale dispecerului); jobul de construire o
semnalează cu un avertisment. O
rulare pornită înainte de miezul nopții UTC, care preia datele după el, nu încheie ziua nouă: rularea trebuie
creată în ziua pe care o salvează.

O rulare manuală poate primi `mod`: `complet` (implicit, la fel ca pornirile dispecerului) sau `actualizare`,
rulările suplimentare de după completa zilei. Modul se scrie în commit-ul stării; numai o rulare
`complet` încheie ziua, iar una `actualizare` pornită de mână (fără `scheduled`) nu e oprită de `due`; cea cerută de
dispecer rulează numai dacă registrul Comisiei s-a schimbat (verificările registrului, la „Dispecerul”). Rulările stau la coadă în grupul de
concurență `daily` (`queue: max`): una pornită cât alta rulează nu o mai înlocuiește pe cea care așteaptă.

Arhiva brută ajunge în R2 sub `raw/raw-<zi>-<sha256>.tar.gz`, cu sha256-ul din commit-ul stării („Arhiva:
...”), deci reluarea arhivării unei rulări mai vechi din aceeași zi nu suprascrie arhiva alteia.

### Un act pe care Cellar îl pierde

Când interogarea SPARQL a Cellar nu mai întoarce metadatele unui act urmărit (2026-12-04: 32026L1472 și trei
regulamente) sau nu mai întoarce nimic despre el (2026-12-28: 32026L2824), rularea nu-l scoate de pe site și nu
dă alertă, ci spune în jurnal „Cellar nu întoarce azi
metadatele actului (nici ELI-ul); se păstrează datele lui din rularea din <zi>”. Actul rămâne în listă cu
datele lui (titlu, termene, date) din ultima rulare care le-a luat din Cellar, iar situațiile pe state,
procedurile, măsurile și monitorizarea se iau ca de obicei. Când Cellar nu întoarce nimic despre un act, nu se
pot găsi nici măsurile, regulamentele delegate, actele ulterioare și propunerile (se caută tot după CELEX-ul lui):
măsurile rămân cele de pe pagina anterioară, cu data lor pe pagină, iar legăturile
celelalte se păstrează din rularea anterioară, ca să nu dea alerte. Pagina actului, cardul și CSV-urile dau ziua reală a
datelor păstrate; în CSV-urile pe state, `preluat_la` este cea mai veche dintre ziua datelor actului și ziua măsurilor.
Paginile de ansamblu (de exemplu Directive, Regulamente) poartă ziua ediției. Un act urmărit numai printr-o procedură
deschisă, iar un regulament și numai prin măsuri, nu se păstrează așa: ieșirea lui poate veni din închiderea procedurii
sau din retragerea măsurii. Un regulament delegat pierdut lipsește, cât ține pierderea, din lista de pe pagina directivei
lui. Dacă datele actului sunt mai vechi de trei zile
(ziua celei mai noi surse a actului), rularea se oprește cu „de verificat în EUR-Lex dacă mai trebuie urmărit”:

- dacă actul are în EUR-Lex datele lui (ELI-ul, data intrării în vigoare) și ar trebui să fie urmărit, problema
  e în Cellar: rularea așteaptă să-și revină (fiecare pornire se oprește la fel), iar ziua se reia de mână după
  aceea;
- dacă actul nu mai trebuie urmărit (abrogat, termen ieșit din perioada urmărită), se șterge fișierul lui
  prelucrat de pe ramura `data` (`data/processed/<celex>.json` sau `data/processed/regulations/<celex>.json`) și
  se pornește rularea de mână.

Alte două opriri lasă publicat site-ul de la rularea anterioară:

- „nu întoarce azi nimic (nici metadate, nici titlu, nici măsuri)”: o directivă cu o pagină din rularea anterioară,
  urmărită numai printr-o procedură deschisă sau pierdută de Cellar chiar în timpul rulării. La fel un regulament cu o
  pagină, găsit în listele Cellar (termene, măsuri) și pierdut apoi în timpul rulării. O directivă pierdută în timpul
  rulării lipsește de obicei, la reluare, de la început și rămâne pe site (secțiunea de mai sus); dacă oprirea ei se
  repetă, interogarea termenelor de transpunere o cuprinde, dar interogările după CELEX nu. La una urmărită numai
  printr-o procedură deschisă, oprirea se repetă cât timp Cellar nu întoarce nimic; la fel la un regulament urmărit fără
  termen (printr-o procedură deschisă sau prin măsuri), cât timp vreo listă din Cellar îl cuprinde. Se verifică în EUR-Lex dacă actul
  mai există: dacă da, problema e în Cellar, iar rularea se reia după ce își revine; dacă nu, e nevoie de o schimbare
  în cod.
- „lipsesc din lista tuturor directivelor din Cellar”: peste trei directive, numărate împreună, cu date de
  transpunere sau cu o procedură deschisă la verificarea săptămânală anterioară (mesajul numește cel mult 20).
  Rularea se reia după ce Cellar își revine; dacă lipsa ține mai multe zile, deși actele există, e nevoie de o
  schimbare în cod (interogarea sau pragul).

### Registrul Comisiei nu răspunde

Când o cerere către registru rămâne fără răspuns după toate reîncercările (eroare de conexiune, timeout sau cod
HTTP de eroare), ori când cererile către el trec împreună de 25 de minute (`themis.BUDGET_SECONDS`), registrul e
socotit căzut pentru toată rularea: nicio altă cerere nu mai pleacă spre el. Preluarea se reia de la început fără el
(`run.fetch_raw`), cu datele noi din Cellar și cu toate răspunsurile lui (procedurile pe act, cele ale României,
numărul lor pe stat, verificarea săptămânală) din aceeași zi, cea a ultimei preluări reușite. Un răspuns neașteptat
(altă formă, alt stat, o pagină scurtă) oprește în continuare rularea.

O excepție: când numai cererile mari ale verificării săptămânale eșuează, iar registrul răspunde la o cerere mică, se
refolosește verificarea săptămânală anterioară (cel mult 28 de zile), iar procedurile pe act se preiau ca de obicei.

- **De unde vin procedurile vechi.** Jobul `anterior` aduce arhiva brută a ultimei stări salvate pe ramura `data`
  (artefactul `raw` al rulării ei) și o pune în `data/raw-anterior/`; local contează și `data/raw/`. Un eșec al lui dă
  numai un avertisment. Artefactul se păstrează 7 zile, deci după o săptămână fără nicio stare salvată rezerva lipsește.
  Fără arhivă, cu răspunsuri mai vechi de 14 zile (`registru_anterior.MAX_DAYS`), cu o verificare
  săptămânală peste vechimea ei maximă sau cu răspunsuri mai vechi decât cele de pe pagini, rularea se oprește și
  site-ul rămâne cel de dinainte.
- **Zilele.** `_registry/themis_previous.json` din arhiva brută spune ziua răspunsurilor și eroarea. La mai multe
  rulări la rând fără registru, ziua rămâne cea a ultimului răspuns adevărat. Paginile, imaginile și exporturile
  (`registru_preluat_la`) o arată lângă datele registrului, iar antetul are o bandă.
- **Acte noi.** Un act despre care registrul nu a fost întrebat niciodată nu apare în ediție (jurnalul îl numește),
  ca să nu pară fără proceduri; apare la prima rulare cu registrul. La fel un regulament nou, urmărit prin termen,
  când numai verificarea săptămânală a eșuat. Un regulament urmărit prin termen care capătă acum măsuri apare cu ele și
  cu ziua verificării săptămânale.
- **Unde se vede.** Un avertisment în rularea din Actions, raportul rulării și primul rând din issue-ul „Schimbări
  <zi>”. Procedurile nu dau schimbări în acea zi; ce s-a schimbat între timp apare la prima rulare cu registrul.
- **Revenirea.** Rularea încheie ziua ca oricare alta. Verificările registrului cerute de dispecer (de la 11:25 UTC)
  pornesc însă o actualizare de îndată ce registrul răspunde la toate întrebările lor, în limita celor 2 pe zi.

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
fiindcă ea poate deveni vizibilă oricând; o rezolvă o rulare nouă, pe care dispecerul o cere la o trecere următoare din zi
dacă verdictul zilei este „de relansat”, ori „Re-run failed jobs” pe rularea zilnică. Reluarea merge numai dacă ramura `data` nu s-a schimbat de la build;
altfel `save-state` se oprește și e nevoie de o rulare nouă.

## Cache-ul fișierelor statice

Paginile cer fișierele din `static/` cu `?v=<amprenta tuturor>` (`build._env`), dar serverul nu verifică `?v=`: la orice
versiune dă fișierul pe care îl are. În primele minute după o publicare, o pagină nouă poate primi astfel un CSS sau
un JS vechi, ori invers: amestecul a fost văzut la 2027-01-01, după PR #210, iar cauza probabilă (dedusă) este că
publicarea nu ajunge deodată pe toate serverele Cloudflare. Cât timp browserul întreabă serverul la fiecare pagină,
o asemenea încărcare se corectează la una dintre următoarele, după ce publicarea ajunge peste tot.

Cloudflare Pages trimite `Cache-Control: public, max-age=0, must-revalidate`, adică exact asta. Zona domeniului ridica
însă durata la 4 ore (`max-age=14400`, numai pe `stadiulazi.ro`, nu și pe `stadiulazi.pages.dev`), iar fișierul greșit
rămânea până la 4 ore în browser. De la 2027-01-01, o regulă din contul Cloudflare (Caching → Cache Rules, „CSS și JS: respectă
antetul site-ului”) lasă neschimbat antetul pentru CSS-ul și JS-ul din `/static/`: Eligible for cache, Browser TTL:
Respect origin, cu expresia

```
(http.host eq "stadiulazi.ro" and starts_with(http.request.uri.path, "/static/") and http.request.uri.path.extension in {"js" "css"})
```

- **Nu se poate înlocui cu o durată mică în `_headers`:** fără regulă, zona ridică orice `max-age` mai mic decât
  setarea ei. Cu regula, o durată pusă în `_headers` ar ajunge neschimbată în browsere, de aceea `_headers` nu are
  `Cache-Control`.
- **Fonturile, iconițele, imaginile și CSV-urile din `date/`** rămân la 4 ore; regula nu le privește.
- **Costul:** la paginile următoare, browserul întreabă de fiecare fișier și, dacă are deja o copie și fișierul nu
  s-a schimbat, primește de regulă un 304, fără conținut.
- **Copiile salvate înainte de regulă** au rămas în browsere până la expirare, cel mult 4 ore.
- **Ce rămâne:** în minutele de după o publicare, o încărcare poate fi încă amestecată.

Verificarea, numai de mână: `curl -sI 'https://stadiulazi.ro/static/js.js?v=1'` și la fel pentru `buletin.css` trebuie
să arate `max-age=0`. Dacă arată `max-age=14400`, regula lipsește, e dezactivată sau nu se potrivește. Cele trei combinații sunt reproduse în `tests/test_cache_static.py`.

## Dispecerul

Programările din GitHub Actions pot porni cu ore de întârziere sau deloc. De aceea rularea zilei o cere un Worker
Cloudflare, dispecerul (`worker/dispecer.mjs`, configurat în `worker/wrangler.toml`), cu un Cron Trigger la
:25 și :55 între 10:25 și 19:55 UTC; prima trecere este cea de la 10:25, după ce hotărârile
Curții din acea zi au ajuns de obicei în Cellar (amănunte în comentariul din `daily.yml`). La fiecare trecere:

- aplică aceeași regulă ca `due` (`scripts/completa_zilei.py`, pe aceleași cazuri: `tests/completa_cazuri.json`):
  la „reușită” nu mai pornește nicio rulare `complet` și ține minte confirmarea (o completă confirmată nu
  se desface; nici dacă ramura `data` e rescrisă de mână: atunci rularea se pornește tot de mână); de la 11:25
  UTC cere însă verificările registrului (mai jos);
- nu face nimic nici cât timp o rulare a lui `daily.yml` pe `main` nu s-a terminat, oricât de veche ar fi;
- la „arhiva de reîncărcat” reia joburile eșuate ale rulării numite („Re-run failed jobs”);
- la „de relansat” cere o rulare manuală a lui `daily.yml` pe `main`, cu `scheduled: true`, `mod: complet` și
  un identificator de operație, pe care rularea îl poartă în nume (`daily [<identificator>]`); `due` o tratează
  ca pe una programată.

Verificările registrului: pachetele de decizii ale Comisiei privind încălcarea dreptului UE apar în registru
după prima rulare a zilei (cel din 2026-12-16, cu INFR(2026)2286 împotriva României, nu era acolo la 10:25 UTC).
După completa confirmată a zilei, de la 11:25 UTC, dispecerul cere cel mult o dată pe oră (cel mult 9 pe zi) o
rulare `mod: actualizare` cu `scheduled: true` (numele ei: `daily actualizare [<identificator>]`), numai când
nimic din `daily.yml` nu rulează; verificările nu țin de pragul și de pauza pornirilor. Jobul ei `due`
(`scripts/registru_schimbat.py`, cu un termen de 200 de secunde) compară registrul de acum cu ce a văzut ultima
rulare, scris în instantaneu (`registry` din `data/processed/changes/snapshot.json`, al zilei): numărul
procedurilor deschise ale fiecărui stat și amprenta tuturor procedurilor României, cu deciziile lor. Rularea
continuă numai dacă diferă (sau dacă ultima rulare nu a primit răspuns de la registru, iar acum el răspunde) și numai de cel mult 2 ori pe zi (rulările `actualizare` care au trecut de `due`,
oricum s-ar fi încheiat); altfel se oprește după `due`, în circa un minut, iar o stare care nu se poate citi dă
un avertisment în rularea respectivă, nu un issue. Limita semnalului: o decizie care doar mută stadiul unei
proceduri a altui stat (un aviz motivat, o sesizare a Curții), fără nicio procedură nouă sau închisă în aceeași
zi, se vede abia a doua zi; un pachet lunar deschide și închide mereu proceduri. Issue-ul zilei („Schimbări
<zi>”) se actualizează, iar rândurile noi (care nu sunt nici în descriere, nici într-un comentariu al botului)
vin întâi ca un comentariu, ca GitHub să trimită e-mail; fiecare rând se comentează o singură dată, și la o
reluare (un rând deja comentat, dispărut și reapărut identic în aceeași zi, nu se mai anunță). Dacă descrierea sau comentariile
nu se pot citi (după trei încercări), pasul se oprește înaintea oricărei schimbări și se reia cu „Re-run failed
jobs”. Descrierea poartă rularea care a scris-o (`<!-- rularea <id> -->`): reluarea jobului unei rulări mai
vechi nu înlocuiește lista unei rulări mai noi.

Pornirile automate (rulări noi și reluări) sunt cel mult 3 pe zi, la cel puțin 55 de minute una de alta;
evidența lor stă într-un Durable Object, se scrie înaintea fiecărei cereri către GitHub, iar timpul se măsoară
pe ceasul lui, între rezervări. Întârzierea rezervării față de ora programată variază și este de obicei de
câteva secunde: cu o pauză de exact o oră, trecerea de peste o oră era refuzată ori de câte ori întârzierea ei era
mai mică decât a rezervării anterioare (la 2026-12-04, cu 0,963 s).
Cu 55 de minute, pauza refuză trecerea de peste o oră numai dacă întârzierea rezervării anterioare o depășește pe
a ei cu peste 5 minute; când toate pornirile eșuează repede, ele au loc de obicei la trecerile de la 10:25,
11:25 și 12:25 UTC (o rulare încă activă la o trecere amână, ca și până acum, pornirea la trecerea următoare la
care nimic nu rulează). O
cerere fără răspuns rămâne numărată, iar o pornire nouă vine numai după pauză, dacă ziua tot nu e încheiată
și nimic nu rulează;
identificatorul din numele rulării arată în evidență și în jurnal („relansarea <identificator> a pornit”) dacă cererea a pornit totuși ceva. O stare
care nu se poate citi (verdictul sau rulările active) amână o trecere; la a doua la rând (la o altă oră programată), dispecerul pornește
oricum, iar `due` hotărăște. De la 18:25 UTC, o zi încă neîncheiată (sau a cărei stare nu s-a putut citi de
două ori la rând) primește o alertă, iar a treia pornire automată a zilei, alta: le scrie `alerta-zi.yml`, ca
un singur issue deschis pe zi („Zi fără date complete <zi>”), care nu se închide singur dacă ziua se încheie
mai târziu. Dispecerul urmărește rularea alertei și o retrimite dacă eșuează (cel mult 3 trimiteri pe motiv și pe zi), iar
workflow-ul nu scrie de două ori aceeași alertă. Jurnalul dispecerului este în Workers Logs.

`daily.yml` nu mai are programări GitHub: cele patru de rezervă (11:47–14:47 UTC) au fost scoase la 2026-12-05,
după ce dispecerul a recuperat singur ziua de 2026-12-04 (ele porniseră atunci abia între 19:55 și 22:11 UTC).
Dispecerul este deci singurul care cere rularea zilei și singurul care cere alertele zilei (issue-ul îl scrie
`alerta-zi.yml`, pornit de el; o alertă cerută, dar fără issue, se vede în rularea lui `alerta-zi.yml` din
Actions). Dacă el nu rulează (Worker oprit, cota zilnică a contului epuizată, tokenul GitHub expirat sau
revocat), ziua rămâne fără date și fără alertă; semnul este antetul site-ului, care arată datele zilei precedente. Atunci: Workers Logs pentru
`declansator-zilnic`, apoi o rulare a lui `daily.yml` pornită de mână pe `main` (din Actions, „Run workflow”,
fără `scheduled`).

Dispecerul se publică de pe calculatorul proprietarului, din rădăcina repo-ului, cu
`npx wrangler@4 deploy -c worker/wrangler.toml`, numai după ce `daily.yml` (cu inputurile `mod` și `operatie`)
și `alerta-zi.yml` sunt pe `main` (un input sau un workflow necunoscut face GitHub să refuze cererea). Se publică seara, după 19:55 UTC: evidența pornirilor începe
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
pornirile dispecerului: atunci rularea zilei se pornește de mână). În proiectul Pages, la Settings → Runtime,
setarea „Fail open” face ca, după epuizarea cotei, site-ul să fie servit tot static, adică HTML, până la miezul nopții
UTC; citită prin API la 2026-12-03, este activă pentru producție și pentru previzualizări (`fail_open: true`).
Fiecare `index.md` are, din `_headers`, antetul `Link: <adresa paginii>; rel="canonical"`, ca motoarele de căutare
să trimită la pagina HTML (trei reguli cu placeholdere, `/index.md`, `/:a/index.md`, `/:a/:b/index.md`, scrise de
`build.write_markdown_headers`; construirea se oprește la o pagină mai adâncă). Nu `noindex`: funcția copiază antetele
lui `index.md` pe răspunsul negociat de la adresa paginii, unde canonicalul trimite la pagina însăși.
Funcția „Markdown for Agents” a Cloudflare ar face același lucru fără cod, dar numai pe planurile plătite ale zonei.
Testele funcției: `node --test worker/test/pagini.test.mjs` (în CI, jobul `worker`).

Configurarea conturilor (Cloudflare, GitHub) și a datelor de acces nu este descrisă în repo.

## Indexare

Sitemap-ul are `<lastmod>` pe fiecare pagină cu o dată cunoscută, nodul `Dataset` din JSON-LD are `dateModified`, iar
paginile schimbate se anunță la IndexNow (Bing, Yandex și alții; Google nu îl folosește). Data este ziua publicării
(Europe/Bucharest) în care conținutul paginii s-a schimbat ultima dată, nu ziua preluării.

- **Amprenta.** La construire, `pipeline/amprenta.py` calculează pentru fiecare pagină din sitemap o amprentă a
  conținutului: titlul, descrierea, JSON-LD fără `dateModified`, textul paginii, atributele `href`/`src`/`datetime` și
  fișierele de date pe care pagina le distribuie, fără câmpurile de preluare (`VOLATILE_KEYS` din
  `pipeline/indexare.py`). Elementele marcate în șabloane cu `data-volatil` nu intră: data ediției, „preluat la …”,
  „acum N zile”, rândul „Azi” din cronologii, banda de valabilitate (datele ei juridice intră dintr-un reper ascuns).
  O dată de preluare scrisă într-o frază compusă în Python se marchează la randare cu filtrul `volatile_in`. Build-ul
  scrie `indexare-amprente.json`, un sitemap fără `<lastmod>` și JSON-LD fără `dateModified`. Amprentele se
  validează chiar în build, cu regulile finalizării: o adresă de pagină în afara formei permise (litere, cifre, `-`,
  `_`, `.`, terminată cu `/`) oprește build-ul, deci și publicarea zilei. Adresele vin și din date (CELEX), așa că o
  formă nouă de identificator se tratează în build înainte de publicare.
- **Finalizarea**, în jobul `deploy` (`daily.yml`, `publica.yml`), sub blocarea grupului `pages`: citește
  `indexare.json` servit acum de pages.dev și compară. Aceeași amprentă păstrează data veche; una nouă primește ziua
  de azi. Rezultatul e un dosar candidat, `site-seo/`, pus în locul lui `site/` numai dacă are aceleași fișiere și
  același `versiune.json` (`scripts/indexare_deploy.sh aplica`). Pașii rulează cu `python3` al runner-ului, dintr-un
  checkout restrâns în `seo-tools/` (numai `pipeline/indexare.py` și scriptul), fără mediul proiectului.
- **Niciun pas de indexare nu oprește publicarea** (`continue-on-error`); fatali sunt doar „Marchează încercarea”
  (`incercare` în `versiune.json`) și plasa care readuce site-ul build-ului în `site/` ori de câte ori mutarea nu a fost
  confirmată (`mutat=da`), inclusiv după o întrerupere. La un eșec se publică site-ul
  build-ului, cu starea anterioară păstrată ca `indexare.json` (cea citită în deploy, altfel rezerva citită de build,
  artefactul `indexare-rezerva`), deci paginile schimbate atunci primesc data la publicarea următoare. Pasul care
  păstrează starea rulează și când checkout-ul scripturilor a picat: atunci copiază rezerva (validată integral în
  build). Fără mutare reușită, pasul scoate întâi din `site/` orice `indexare.json` și `indexare-amprente.json` venite
  cu artefactul build-ului, apoi pune starea aleasă prin redenumirea unui fișier temporar.
- **Stări** (`stare_finala` în rezumatul pasului „Finalizează indexarea”): `valid` (comparat cu starea servită;
  numai atunci se trimite la IndexNow), `absent` (prima publicare: nicio dată, apar odată cu primele schimbări),
  `degradat` (starea servită nu s-a putut citi sau nu e validă: baza e rezerva build-ului, IndexNow nu primește
  nimic; rezerva poate fi mai veche decât ultima publicare, deci o pagină revenită la o formă anterioară poate păstra
  o dată veche) și `migrare` (`amprenta_v` diferit: datele se păstrează, amprentele se înlocuiesc, IndexNow tace).
- **`amprenta_v`** crește la orice schimbare a regulilor amprentei sau a marcajelor `data-volatil` (testele din
  `tests/test_indexare.py` fixează amprenta unei pagini-martor și inventarul marcajelor) și la o schimbare a meniului
  comun: textul lui intră în amprenta fiecărei pagini, deci fără migrare tot site-ul ar primi dată nouă (D-036;
  trimiterile la eticheta schimbată merg în același PR și rămân cu data veche). Într-un PR separat de schimbările de
  conținut: altfel acele schimbări nu primesc dată și nu se anunță. Excepție: un marcaj nou care cuprinde numai text
  nou, cu marcajele vechi neschimbate; atunci se schimbă numai `INVENTORY_SHA`.
- **IndexNow:** cheia se publică în `/<cheie>.txt`; anunțul pleacă numai după ce stadiulazi.ro servește noul
  `versiune.json` și cheia. Fără cheie, datele funcționează și anunțul se sare. Răspunsuri: 200/202 primit, 403 cheia
  nu se potrivește, 422 adrese din alt domeniu, 429 prea des. Nu se reîncearcă.
- **Măsurare:** `.venv/bin/python scripts/masoara_amprente.py <commit-data-1> <commit-data-2>` construiește site-ul din
  două stări ale ramurii `data` și arată câte pagini și-au schimbat amprenta și de ce (cifrele înlocuite cu 9); orice
  motiv care nu e o schimbare reală înseamnă un marcaj lipsă. Durează cam două minute; nu în timpul rulării zilnice.
  Construiește fără Proceduri și fără planșe (starea României vine din datele brute din R2), deci acelea sunt
  acoperite doar de testele pe fixturi (`tests/test_indexare.py`).
- **Mărimea:** `indexare.json` are cel mult 2 MB, la citire și la scriere (`MAX_BYTES`). Peste limită, finalizarea
  eșuează la fiecare publicare (avertisment în pasul ei), iar lastmod rămâne la starea anterioară; la vreo 100 de
  octeți pe pagină, limita e departe.
- **Listele de surse** („Toate sursele” pe fișa directivei, „Surse” la Metodologie și pe planșe, nota stadiului pe
  fișa regulamentului) marchează toate datele, fără deosebire. Acolo intră datele de verificare ale glosarului
  (`checked`, `regulation_checked` din `content/glossary.yaml`), comune multor pagini: o reverificare doar de dată ar
  redata paginile care le afișează și ar trimite în masă notificări IndexNow. Tot acolo intră datele `checked` sau
  `retrieved` ale surselor din `content/directives.yaml`, ale unei singure fișe și vizibile numai în listă: nici
  reverificarea lor doar de dată nu schimbă lastmod. O schimbare de text în glosar sau în note schimbă paginile care
  îl arată.
- **Ce rămâne schimbare:** data „verificat la …” a rezumatului (în corpul fișei), acronimul, plățile și parametrii de la
  Sancțiuni (`pay.checked`, `params.checked`) și textele automate: o reverificare care schimbă doar data schimbă și
  lastmod. Rândul plății fără sursă publicată (Sancțiuni) e marcat: data lui e mereu ziua de azi. Datele reverificării
  lunare a textelor Cellar (`text_indisponibil_la`, `text_prea_mare_la`) contează numai ca prezență. Distanțele față
  de termen („peste 12 zile”) păstrează starea (viitor, azi, trecut) și ascund numai numărătoarea (filtrul
  `volatile_count`).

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
din ramura actualizată. O pornire următoare a dispecerului din aceeași zi o face și ea, dacă verdictul lui `due` e „de
relansat” sau starea nu se poate citi (nu la „reușită” sau „arhiva de reîncărcat”, de la altă rulare a zilei): commit-ul scriptului, chiar cu titlul „Datele din <azi>”, nu e al lui `save-state` și nu
încheie ziua pentru `due`. Până atunci site-ul are deja datele zilei, dar
`publica.yml` nu publică. Dacă până la push arhiva de pe `data` s-a schimbat (o zi nouă sau alt push), scriptul
nu o suprascrie: pune în ea numai rezultatele întrebate acum, pentru directivele pe care le urmărește încă, fără
să înlocuiască un rezultat complet cu unul incomplet sau unul mai nou, schimbat între timp, cu unul mai vechi.
Portalul nu ține mereu aceeași ordine între paginile unei căutări: un act poate apărea pe două pagini, iar altul pe
niciuna. Scriptul reia atunci căutarea, la fel și când lipsește un act arătat pe site: cel mult trei treceri, cu o
pauză de 2 secunde, ale căror rezultate se adună. Un act arătat care tot lipsește este numit în mesaje. Dacă și ultima
trecere a avut pagini amestecate sau a dat actul fără text, directiva e „eșuată” și își păstrează rezultatul anterior;
altfel actul e socotit retras de pe portal și iese din rezultat (raportul schimbărilor îl spune, când și rezultatul
dinainte era complet).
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

## Seria pe ani, în ianuarie

Fișa „Proceduri deschise la sfârșitul anului” adaugă singură anul încheiat, la prima rulare cu date preluate după
31 decembrie. De mână rămâne comparația cu graficul Comisiei: pe pagina numită în `content/serie_comisie.yaml`, cu
filtrul „Romania”, se citesc din nou toți anii (graficul arată cel mult nouă odată), se adaugă anul încheiat și se schimbă
`checked`. Până atunci, fișa spune că pentru anul acela comparația este în curs, iar raportul rulării scrie că lipsește.
La o diferență nouă, raportul scrie „diferență nouă, de verificat”, iar fișa arată amândouă cifrele.

## Edițiile MAE

Anexa lunară a MAE nu face parte din rularea zilnică: rularea nu descarcă nimic de la MAE și citește numai
edițiile din `content/mae/`. mae.ro nu răspunde runner-elor GitHub (și nici fără User-Agent), deci totul se
face pe calculatorul proprietarului, pornit de mână:

```sh
scripts/rezumate_local.sh --mae            # edițiile noi: descoperire, import, A, B, C, ramură și PR
scripts/rezumate_local.sh --mae --dry-run  # la fel, fără commit, push și PR
```

`--mae` (cu `gh` autentificat în contul repo-ului, prin `GH_CONFIG_DIR`; `SITE` implicit
`https://stadiulazi.ro`):

- citește pagina mae.ro/node/68149 și descarcă fiecare adresă de PDF necunoscută (numai https://www.mae.ro, și
  la redirecționări); evidența adreselor văzute, cu motivul respingerii și titlul citit (rapoartele 2 și 3,
  anexele din afara intervalului urmărit, alte documente), stă în `data/raw/mae/vazute.json`, scrisă sub lacătul
  `vazute.lock` (și de anunțul de mai jos). Ce nu se poate judeca acum (un răspuns care nu e PDF, o eroare de
  rețea, un PDF pe care biblioteca nu îl deschide) nu intră în evidență și se reîncearcă; un PDF fără text sau o
  „Anexa 2” cu titlul necitibil e semnalat ca „neparsabil” la fiecare rulare;
- păstrează un candidat ca `data/raw/mae/<data ediției>-<sha256>.pdf` (numele nu vine niciodată din adresă);
- revalidează săptămânal fiecare adresă cu un PDF de ediție din interval (ale edițiilor importate, ale celor din
  PR-uri, ale reviziilor și ale copiilor, adică același PDF la altă adresă), iar candidații unei ediții fără
  referință (nici importată, nici într-un PR cu SHA-256 cunoscut) la fiecare rulare, înainte de import, ca să se
  importe ce dă adresa acum; o ediție cu o adresă care nu s-a putut revalida nu se importă în acea rulare (cod
  nenul). Cererea e condiționată (ETag/Last-Modified), altfel se compară SHA-256. Un conținut nou se citește din
  nou, deci o adresă care trece la altă ediție e atribuită acesteia. Evidența ține, pentru fiecare adresă,
  SHA-256-ul conținutului de acum, scris mereu împreună cu validatorii răspunsului care l-a dat, și numai dacă
  altă rulare (anunțul, de pildă) n-a scris aceeași adresă între timp; un candidat neconfirmat în rulare nu se
  importă în ea. O intrare incompletă (din formatul vechi: fără ediție sau fișier) se cere acum, fără validator,
  ca să se completeze; una cu data revalidării scrisă greșit se cere acum, cu validatorul ei. Un 404 sau 410 la
  candidatul unei ediții fără referință e definitiv: adresa devine „disparut”, iese dintre candidați și se
  descarcă din nou numai dacă reapare pe pagină. Un candidat care devine „respins” sau „neparsabil” iese și el
  dintre candidați și nu mai e întrebat: dacă revine la o anexă, intrarea lui se șterge de mână din
  `vazute.json`. Adresa unei ediții importate sau din PR care dă acum altceva decât o ediție rămâne o revizie a
  acelei ediții (motivul spune ce s-a citit, iar `citit` ține starea citită); dacă PR-ul se închide, redevine
  „respins”/„neparsabil”, nu un candidat, iar dacă ediția își recapătă referința (PR redeschis, merge, reimport
  de la altă adresă), redevine revizie. Un document care nu e o ediție, citit la o adresă cunoscută a unei
  ediții fără referință (un candidat, o adresă „disparut” care reapare, o ediție cu PR închis), își ține ziua în
  `editia` și starea citită în `citit`: când ediția capătă referință, devine și el revizie (se închide cu
  `ignorate`, ca orice revizie). O ediție blocată de un PR sau de o ramură cu PDF necunoscut (`=-`, de pildă un
  PR fără rândul „SHA-256: …” în descriere) dă cod nenul la fiecare rulare, până la merge, ștergerea ramurii sau
  completarea descrierii. O revizie e o adresă al cărei conținut de acum diferă de PDF-ul
  ediției importate sau din PR: rămâne în `data/raw/mae/revizii/`, nu se importă și e semnalată la fiecare
  rulare (cod nenul), până când adresa dă iar PDF-ul ediției, ediția e reimportată din revizie (de mână) sau
  omul pune SHA-256-ul ei în `"ignorate": ["<sha256>"]` la intrarea adresei din `vazute.json` (un PDF ulterior,
  diferit, e iar semnalat). Dacă PR-ul unei ediții e închis și ramura ștearsă, ediția se reimportă din
  conținutul de acum al adresei. Două PDF-uri diferite pentru aceeași ediție nouă sunt o ambiguitate: rămân
  amândouă, niciunul nu se importă; se rezolvă de mână: intrarea adresei greșite din `vazute.json` primește
  `"stare": "respins"` și un motiv;
- o cerere se oprește peste limită (5 MB pentru pagina MAE, 50 MB pentru un PDF): adresa e semnalată („PREA
  MARE”), nu se păstrează și nu se importă, iar rularea iese cu cod nenul. Un PDF păstrat local peste limită
  (de dinaintea ei) se cere din nou fără validator, deci e măsurat din nou. Un PDF peste limită rămas pe pagină
  dă cod nenul la fiecare rulare (și e descărcat până la limită și de anunț); ieșirea: o intrare pentru adresa
  lui în `vazute.json`, cu `"stare": "respins"` și un motiv, face descoperirea să o sară. Pentru adresa unei
  ediții importate care dă acum peste limită nu există o asemenea închidere: codul rămâne nenul cât serverul o
  dă așa;
- importă o ediție nouă din interval, apoi o verifică: A pe starea publicată a site-ului (`versiune.json`, apoi
  commitul ei de pe `data`, într-un worktree separat; dacă starea nu se poate afla, A e neîncheiată și ediția
  devine draft), B (PDFium), iar C (recenzenții din `agenti.toml`) numai dacă A și B au trecut; `auto_checked`
  și `auto_checks` se scriu numai dacă toate trei au trecut;
- pune fiecare ediție nouă pe ramura `continut/mae-<data ediției>` (`scripts/mae_publica.sh`), cu un commit semnat
  făcut într-un worktree propriu, și deschide PR-ul; o ediție neverificată merge ca draft, cu avertismentul că
  nu se integrează așa. Descrierea PR-ului are numai o formă scurtă și inertă a dovezilor (în blocuri de cod,
  fără ieșirea programelor); diagnosticul complet rămâne local.
- Edițiile în așteptare nu se reimportă: cele care nu sunt încă pe `main` și au un PR deschis (după SHA-256) sau
  o ramură `continut/mae-*`. O ramură rămasă fără PR de la o rulare întreruptă (push sau `gh pr create` eșuat) se
  reia la rularea următoare, dacă e exact commitul scriptului, cu dovezile numite în el; orice altă ramură cu acel
  nume rămâne neatinsă și e semnalată. Un PR închis fără merge blochează ediția cât ramura lui (același commit)
  există: ca să fie reimportată, ramura se șterge (local și pe GitHub); ca să continue, PR-ul se redeschide. O ramură locală rămasă
  după merge e numai amintită (`git curata` o șterge).
- Commitul ediției numește dovezile numai prin calea relativă din repo și SHA-256-ul PDF-ului („Dovezile:
  data/review/mae/<data>/<nume>, SHA-256 <sha>”), fără căi absolute sau nume de utilizator.
- Dovezile, textul PR-ului și o copie a YAML-ului rămân în `data/review/mae/<data ediției>/<momentul>-<pid>-<sha256>/`
  (privat), câte un director pe verificare, deci nu se pierd și nu se amestecă între rulări.
- Codul de ieșire e nenul dacă ceva cere atenție (un import sau o verificare eșuate, o revizie, o ambiguitate,
  o ramură străină, o publicare neterminată); celelalte ediții se procesează oricum.
- `--dry-run` sare numai peste commit, push și PR: descoperirea, evidența, importul în worktree-ul temporar și
  verificările A, B, C (cu costul recenzenților) se fac la fel.

`scripts/legislatie_local.sh` face, după ce a salvat (sau a decis că n-are ce salva) și după ce și-a eliberat
lacătul, o descoperire rapidă, strict informativă: „a apărut ediția MAE din …; rulează scripts/rezumate_local.sh
--mae”. Termenul (30 de secunde; `MAE_ANUNT_SECUNDE`) cuprinde tot pasul, cu pornirea lui uv; la capăt, procesul
e oprit cu tot cu copiii lui. Nu importă nimic, iar un eșec dă un avertisment fără să schimbe codul de ieșire.
Anunțul citește edițiile din `content/mae/` al arborelui de lucru: dacă `main` local e în urmă, poate anunța o
ediție deja integrată pe GitHub (`git pull` o lămurește).

Uneltele, câte una:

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
pre-commit.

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
Opus 5.6 are context de 1M de tokeni; pentru Astra, `agenti.toml` ridică fereastra lui Codex la 872.000. Scriitorul,
Gemini 4 Neon (agy), primește promptul ca argument: o cerere mai mare de 900.000 de octeți nu poate fi trimisă și
eșuează, iar raportul o spune.

Un model scrie, modelele-recenzent active din `pipeline/prompts/agenti.toml` verifică afirmație cu afirmație
față de aceeași sursă; intră numai ce aprobă toți. De la 2026-12-05 (decizia proprietarului) scrie Gemini 4 Neon
și verifică Opus 5.5 și GPT-6.2 Astra, toți cu efort medium; de la 2026-12-12, GPT-6.3 Astra îl înlocuiește pe GPT-6.2 Astra, iar pentru textele verificate după 2027-01-01, Opus 5.6 pe Opus 5.5; Gemini 4 Carbon rămâne scos din recenzii
(`enabled = false`). Instrucțiunile celor trei tipuri de text (rezumat, „Ce înseamnă pentru tine”, „Ce înseamnă
pentru România”) au o parte comună, în `pipeline/prompts/comun/` (vezi `docs/dezvoltare.md`). Raportul (verdictele, obiecțiile, ce nu a trecut) rămâne în `data/review/rezumate-<zi>.md`
și se pune în descrierea PR-ului. Recenzentul Codex este GPT-6.3 Astra, cu efort medium.
De la 2026-12-31 (decizia proprietarului), tot GPT-6.3 Astra, dar cu efort High, propune și revizuiește designul, în locul lui GPT-6.2 Sol.

Fiecare raport (rezumate, „Ce înseamnă pentru tine”, „Ce înseamnă pentru România”) are la final secțiunea „Consum”:
pe agent, cererile (și cele reîncercate sau eșuate), tokenii de intrare, citiți și scriși în cache, de ieșire,
durata însumată a cererilor și, pentru claude, costul echivalent API (preț de listă, nu o sumă plătită: modelele
rulează pe abonamente). Pentru agy (Gemini), care raportează tokenii, dar nu costul, costul e estimat din tokeni la
prețul de listă din `agenti.toml` (`pret_usd`) și e marcat cu „≈”. Pentru asta, `pipeline/summarize.py` cere de la
claude și de la agy `--output-format json` și de la `codex exec` `--json`, iar răspunsul îl scoate din plic, respectiv
din evenimente; formatul de ieșire scris în `agenti.toml` pentru claude nu are efect în aceste runde. La agy, un plic
fără `"status": "SUCCESS"` sau fără răspuns e o cerere eșuată. Tabelul are un rând pe agent: o
cerere oprită la timeout sau fără consum raportat se numără în coloana „Fără consum raportat”, iar sumele cuprind
numai valorile raportate de celelalte cereri; o valoare pe care nu a raportat-o nicio cerere apare cu „–”, nu cu
zero. Se măsoară numai comenzile care încep direct cu `claude -p`, `codex exec` sau `agy` (cu `-p`); una învelită (de exemplu `env …
claude`) rulează cum e scrisă și apare la „Fără consum raportat”; dacă scoate totuși plicul JSON al lui claude sau
al lui agy ori evenimentele codex, cererea e respinsă, nu citită ca verdict; la fel și când răspunsul scos din plic e el însuși un
eveniment sau un plic al unui CLI. Răspunsul trebuie să fie UTF-8 valid; altfel cererea e eșuată și se reîncearcă.
`scripts/rezumate_local.sh --check` arată consumul cererilor de probă.
