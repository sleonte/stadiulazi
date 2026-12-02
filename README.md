<p align="center">
  <a href="https://stadiulazi.ro/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/img/logo-intunecat.svg">
      <img src="docs/img/logo-luminos.svg" alt="Stadiu la zi" width="320">
    </picture>
  </a>
</p>

<p align="center">Directive și proceduri UE, stat cu stat</p>

<p align="center">
  <a href="https://github.com/sleonte/stadiulazi/actions/workflows/ci.yml"><img src="https://github.com/sleonte/stadiulazi/actions/workflows/ci.yml/badge.svg?branch=main" alt="Starea verificărilor CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/Cod-EUPL--1.2-251c17?labelColor=66574e" alt="Codul, licențiat EUPL-1.2"></a>
  <a href="LICENSE-content"><img src="https://img.shields.io/badge/Date%20%C8%99i%20texte-CC%20BY%204.0-251c17?labelColor=66574e" alt="Datele deschise și textele proiectului, licențiate CC BY 4.0"></a>
</p>

<p align="center"><a href="https://stadiulazi.ro/">Deschide stadiulazi.ro</a></p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/acasa-intunecat.webp">
    <img src="docs/img/acasa-luminos.webp" alt="Prima pagină, cu următorul termen de transpunere și numărul directivelor cu proceduri deschise împotriva României." width="830">
  </picture>
</p>

Un site gratuit, în română, care arată unde este fiecare stat al UE cu transpunerea directivelor europene, cu
România evidențiată și o sursă oficială pentru fiecare situație. Datele se iau zilnic din EUR-Lex, din
registrul Comisiei privind încălcarea dreptului UE, de la Curtea de Justiție și din Monitorul Oficial.

- **Pentru jurnaliști:** [stadiulazi.ro/presa/](https://stadiulazi.ro/presa/), cifrele de citat, fiecare cu sursa ei
- **Cum stabilim fiecare stadiu:** [stadiulazi.ro/metodologie/](https://stadiulazi.ro/metodologie/)
- **Date deschise** (CSV și JSON, CC BY 4.0): [stadiulazi.ro/presa/#date](https://stadiulazi.ro/presa/#date)

Proiectul este în faza de prototip: site-ul este public și se actualizează zilnic, iar ce acoperă și cum arată
se pot încă schimba.

<p align="center">
  <a href="https://stadiulazi.ro/registru/"><img src="docs/img/registru-luminos.webp" alt="Registrul directivelor, filtrat pe procedurile deschise împotriva României, cu tabelul de rezultate." width="536"></a>
  <a href="https://stadiulazi.ro/directiva/32024L1260/"><img src="docs/img/telefon-directiva-luminos.webp" alt="Fișa directivei 2024/1260 pe telefon, cu stadiul României: fără procedură CE deschisă, împreună cu încă 26 de state." width="248"></a>
</p>

## Ce face

- Urmărește fiecare directivă cu termen de transpunere din 2024 încolo, plus orice directivă mai veche pentru
  care Comisia are o procedură deschisă, și regulamentele cu proceduri, măsuri notificate sau termene.
- Pentru fiecare arată situația celor 27 de state, după cea mai avansată procedură a Comisiei, măsurile
  notificate în EUR-Lex și, pentru România, actele din Monitorul Oficial care spun că o transpun.
- Adună pe o pagină toate procedurile împotriva României și, pe alta, sancțiunile financiare ale Curții.
- Spune ce înregistrează sursele, nu dă opinii juridice: nu scrie niciodată despre o directivă că este
  „transpusă”.

Regulile exacte, cu numele din cod: [`docs/acoperire.md`](docs/acoperire.md).

## Primii pași

Cerințe: Python 3.12 și [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run playwright install --only-shell chromium   # Chromium headless pentru imaginile de distribuit (PNG)
uv run pytest                                     # testele, pe răspunsuri arhivate ale surselor
```

Datele nu sunt în git. O primă rulare le preia de la surse; ca să nu preia din nou textele tuturor actelor,
se pornește de la starea salvată de rularea zilnică pe ramura `data`:

```sh
git fetch origin data
git worktree add ../stadiulazi-data origin/data
scripts/ci_state.sh restore ../stadiulazi-data
LEGISLATIE=remote uv run python -m pipeline.run --no-images
python3 -m http.server -d site 8000               # http://localhost:8000
```

`LEGISLATIE=remote` păstrează rezultatele arhivate ale Portalului legislativ în loc să-l întrebe (portalul
răspunde numai din România și o întrebare durează în jur de 20 de minute). `--no-images` sare peste PNG-uri.

## Rulare

```sh
uv run python -m pipeline.run             # preia datele de la surse, le arhivează, construiește site-ul
uv run python -m pipeline.run --offline   # reconstruiește din cele mai recente date arhivate
uv run python -m pipeline.run --offline --no-images   # la fel, fără PNG-uri (cu circa 30 s mai repede)
uv run pytest                             # testele pe răspunsurile din 2026-10-04
uv run python -m pipeline.mae <adresa PDF-ului Anexei 2>   # importă o ediție a Anexei 2 a MAE în content/mae/ (de mână, lunar)
uv run python -m pipeline.mae_sheet       # fișa de verificare, rând cu rând, a edițiilor importate: data/review/mae.html
scripts/rezumate_local.sh --check         # runda de rezumate (de mână): o cerere de probă către fiecare agent; fără --check, runda
python3 -m http.server -d site 8000       # de văzut la http://localhost:8000 (acest server răspunde la o adresă necunoscută cu propria lui pagină de eroare; a site-ului este la /404.html)
```

Din nou `uv run playwright install --only-shell chromium` când `uv.lock` schimbă versiunea playwright.

## Structura

| Cale | Ce este |
|---|---|
| `content/directives.yaml` | Corecturi scrise de mână: termenul principal, un rezumat simplu de 2-3 fraze (cu sursă), etichetele celorlalte date, alineatul (sau actul de modificare) din care vine citatul unei date acolo unde trimiterea EUR-Lex induce în eroare, procedurile pe care registrul le încadrează la o directivă greșită. Directivele care nu sunt listate primesc un nume extras din titlul oficial (obiectul lui, niciodată tăiat) și rezumatul lor automat din `content/summaries.yaml` |
| `content/glossary.yaml` | Explicația în limbaj simplu a fiecărui stadiu și a fiecărui termen al Comisiei, cu surse; separat (`regulation_stages`, cu ziua ei de verificare), explicația stadiilor unei proceduri deschise pentru un regulament, arătată pe pagina regulamentului |
| `pipeline/run.py` | Rularea: preluare, arhivare brută, citire și validare, situație, JSON prelucrat, site (`--offline`, `--no-images`) |
| `pipeline/models.py` | Modelul datelor (pydantic): fiecare situație și fiecare fapt publicat are cel puțin o sursă |
| `pipeline/countries.py` | Cele 27 de state membre și numele pe care le folosește fiecare sursă pentru ele |
| `pipeline/content.py` | Încarcă și validează conținutul scris de mână |
| `pipeline/cellar.py` | Datele EUR-Lex prin Cellar SPARQL: datele calendaristice și notele lor (adoptare/aplicare, articol), titlul românesc, măsurile notificate |
| `content/summaries.yaml` | Rezumatele simple automate: câte unul pentru fiecare directivă, cu baza lui (`sinteza`, sinteza oficială, sau `text`, directiva), sursa lui și data la care recenzenții au căzut de acord asupra lui (`reviewers` îi numește, pentru rezumatele scrise de la 2026-12-01 încoace). O directivă cu rezumat în ambele fișiere oprește rularea |
| `content/regulation_summaries.yaml` | La fel, pentru paginile regulamentelor: câte unul pentru fiecare regulament, cu baza `sinteza` (sinteza oficială numai a acelui regulament) sau `text` (regulamentul), sursa și data. O intrare cu `reviewed: om` a fost citită de un om față de sursă: pagina nu o mai numește automată, iar runda de rezumate nu o rescrie. Un regulament care nu mai este urmărit își păstrează intrarea, listată în raportul rulării |
| `pipeline/mae.py` | Importă o ediție a anexei lunare a MAE despre procedurile de necomunicare împotriva României (`content/mae/<data ediției>.yaml`, `checked: null` până când un om o compară cu PDF-ul) și leagă edițiile afișate de procedurile României după numărul cauzei. PDF-ul este păstrat local, în `data/raw/mae/` (nu în git și nici în arhiva R2); YAML-ul înregistrează adresa lui și SHA-256. Un reimport nu înlocuiește niciodată un PDF diferit de cel păstrat. Are nevoie de dependențele de dezvoltare (pdfplumber) |
| `pipeline/mae_sheet.py` | Fișa de verificare a edițiilor MAE importate: fiecare rând decupat din PDF deasupra a ceea ce a citit importul, cu procedura Comisiei și stadiul ei la data raportului, cu cea mai nouă ediție prima; bifele se păstrează în browserul cititorului. Scrie `data/review/mae.html` (privat: conține decupaje din PDF-urile MAE). Are nevoie de dependențele de dezvoltare |
| `content/mae/` | Câte un fișier pentru fiecare ediție MAE importată: pentru fiecare rând, procedura, directiva, formularea stadiului de către MAE, raportarea MAE și fraza ei, cuvânt cu cuvânt. O ediție verificată este afișată numai când fiecare ediție importată mai nouă este și ea verificată |
| `pipeline/summarize.py` | Runda de rezumate, pornită de mână prin `scripts/rezumate_local.sh`: pentru actele urmărite fără rezumat, un model scrie rezumatul numai din sursă, iar modelele-recenzent active din `pipeline/prompts/agenti.toml` (acum Fable 5.2 și GPT-6.2 Astra; Gemini 4 Carbon este scos temporar) îl verifică independent, afirmație cu afirmație; intră numai ce aprobă toți, după cel mult o rundă de corectură. Rularea zilnică nu cheamă niciodată un model |
| `pipeline/prompts/` | Instrucțiunile agenților rundei de rezumate (`scriitor.md`, `scriitor_revizie.md`, `recenzent.md`) și comenzile care îi pornesc (`agenti.toml`) |
| `content/romania.yaml` și `pipeline/impact.py`, `pipeline/romania.py` | Paragraful „Ce înseamnă pentru România” al unui act (secțiunea de după antetul fișei): scris de `pipeline/impact.py`, pornit de mână pe calculatorul proprietarului, numai din datele de pe pagină (rezumatul, termenele, situația României, măsurile notificate, procedurile cu deciziile și hotărârile Curții, raportarea MAE, explicațiile glosarului) și din paragrafele comunicatelor Comisiei despre procedură; verificat afirmație cu afirmație de aceiași recenzenți ca rezumatele; sub 80 de cuvinte și 2-3 fraze, verificate de cod la scriere și la randare. Fiecare paragraf poartă amprenta faptelor din care a fost scris (`pipeline/romania.py`); când oricare se schimbă, pagina nu îl mai arată până nu e rescris (`--todo open` sau `--todo all`, cu `--write`). Un act fără rezumat nu are paragraf |
| `pipeline/lsu.py` | Arhivează sintezele oficiale EUR-Lex în română (`data/raw/summaries/`), sursa celor mai multe rezumate automate: `uv run python -m pipeline.lsu` |
| `pipeline/texts.py` | Textul românesc al fiecărui act urmărit (directivă sau regulament), din Cellar, și fraza care stabilește fiecare dată de transpunere |
| `pipeline/themis.py` | API-ul Comisiei pentru încălcarea dreptului UE: procedurile și deciziile, cu verificări ale răspunsurilor |
| `pipeline/legislatie.py` | Actele publicate în Monitorul Oficial care spun că transpun o directivă urmărită, prin serviciul web al Portalului legislativ al Ministerului Justiției (legislatie.just.ro, SOAP): caută numărul fiecărei directive în textul actelor, în fiecare formă în care îl scrie Monitorul Oficial („2024/825”, „2024/1.069”), arhivează numai antetul și ferestrele de text din jurul numărului și arată, în panoul României, numai actele care au o frază cu „prezenta/prezentul … transpune” în care directiva este primul act al Uniunii numit după verb sau într-un element de listă (deciziile și celelalte acte care doar citează sunt lăsate deoparte), citată cuvânt cu cuvânt, cu numărul și data Monitorului Oficial și cu faptul dacă EUR-Lex listează, pentru directivă, o măsură notificată în același număr al Monitorului Oficial. Directivele urmărite printr-un termen sunt întrebate zilnic, cele urmărite numai printr-o procedură deschisă săptămânal; o rulare îi dă portalului în jur de 20 de minute (nu mai începe o pagină nouă după ele), iar ce rămâne neîntrebat se întreabă la rularea următoare. Nu stabilește niciun stadiu și nu oprește niciodată rularea: o directivă care nu poate fi întrebată își păstrează rezultatul anterior, cu ziua lui. O căutare incompletă nu înlocuiește un rezultat complet. Raportul rulării listează fiecare act „publicat, fără măsură notificată în același MO” |
| `pipeline/court.py` | Decizia Curții de Justiție în fiecare cauză cu sesizarea Curții, din Cellar: rezultatul și sancțiunile citate din dispozitiv, cu sumele extrase (`parse_sanctions`; un punct despre o plată care nu numește o sumă oprește rularea) |
| `content/sanctiuni.yaml` | Fapte consemnate și actualizate de mână pentru pagina Sancțiuni: formularea simplă a fiecărei cauze, fapte citate din motivarea hotărârilor, cu numerele punctelor, plățile de îndată ce o sursă oficială le publică (sursa este obligatorie), parametrii anuali ai Comisiei |
| `pipeline/status.py` | O singură situație pentru fiecare stat: decide cea mai avansată procedură deschisă, de orice tip; numărul măsurilor nu decide niciodată; fără un termen în Cellar, procedurile închise sunt doar istoric |
| `pipeline/build.py` | Paginile Jinja2 (prima pagină, tabelul Registru, câte o pagină pentru fiecare directivă, pagina Metodologie, pagina Pentru presă, pagina pentru o adresă care nu există), blocul de date al primei pagini, SVG generat pe server, datele deschise CSV/JSON, verificarea formatului legăturilor EUR-Lex |
| `pipeline/open_data.py` | Numele românești ale câmpurilor și ale valorilor-cod din datele deschise publicate în `date/` (`FIELD_RO`, `CODE_RO`) |
| `pipeline/images.py` | Imaginile de distribuit, ca PNG: fiecare pagină de infografic deschisă în Chromium headless (Playwright; cererile de rețea sunt refuzate, cererile de fișiere sunt permise numai în interiorul `site/`) și planșa ei salvată lângă ea, ca `.png` |
| `templates/` | `index.html` prima pagină, `registru.html` tabelul cu toate directivele, `directive.html` o directivă (cu cardul ei, legăturile de distribuire și `og:image`), `sanctiuni.html` sancțiunile financiare ale Curții, `regulament.html` un regulament (cu cardul lui), `regulamente.html` lista regulamentelor, `proceduri.html` toate procedurile împotriva României, `infografice.html` galeria imaginilor de distribuit, cu legătura spre fișa fiecăreia; `infografic-fisa.html` fișa unei imagini (`infografice/<nume>/`: afirmația, valorile ca text, sfera, ziua și sursele, butonul „Copiază cu sursa”, apoi PNG-ul publicat cu dimensiunile și licența; planșa rămâne la adresa ei); `infografic-*.html` imaginile de distribuit (pagini de mărime fixă pe scheletul `_infografic.html` și `static/infografic.css`, completate din aceleași date la fiecare rulare, salvate ca PNG de `pipeline/images.py`: `scurt` 1080×1080, `card` 1200×630 pentru fiecare directivă (cele 27 grupate după stadiu, România prima în grupul ei), `regulament` 1200×630 pentru fiecare regulament (aceeași grupare când un stat are o procedură sau măsuri, altfel termenele lui), `stadii` și `intarziere` 1080×1440, `proceduri` 1080×2700, `sanctiuni` 1080×1440), `infografice.html` galeria lor, `metodologie.html` pagina Metodologie (regulile în proză; numerele, datele, etichetele de stadiu și explicațiile stadiilor vin din date și din `content/glossary.yaml`), `presa.html` pagina Pentru presă (`build.press_context`: cifrele pe care le arată prima pagină și paginile `proceduri/` și `sanctiuni/`, ca propoziții de citat, fiecare cu sursa ei, ziua în care a fost preluată și pagina care o arată în întregime; un rezumat de lipit; cum se citează; datele deschise), `404.html` pagina pentru o adresă pe care site-ul nu o are (`build.render_not_found`; este servită la orice adâncime, așa că legăturile ei pornesc de la rădăcina site-ului, calea din `SITE_URL`, în loc să fie relative, ca ale tuturor celorlalte pagini), `base.html` scheletul |
| `static/frontpage.js` | Prima pagină: regrupează și filtrează pătratele din blocul JSON al paginii, le filtrează după zona de stadiu sau după stadiul ales din bandă, le compară cu celelalte state, deschide cardul directivei și arată detaliile statului selectat lângă hartă; vederea se păstrează în adresă (`?vedere=…`, `?stadiu=…`). Fără el, pagina arată gruparea implicită, cu fiecare pătrat o legătură |
| `static/directive.js` | Pagina directivei: harta cu pătrate alege un stat, iar un singur panou îl arată (pe telefoane, o foaie pe toată înălțimea); anterior/următor trec prin cele 27; statul se păstrează în adresă (`#stat-AT`). Fără el, se văd toate panourile, România prima |
| `static/js.js` | Rulează în `<head>` pe fiecare pagină, înainte ca ea să fie desenată: adaugă clasa `js` (ca aspectul care cere scriptul să nu clipească niciodată) și aplică tema cititorului. Comutatorul luminos/întunecat din antet își păstrează alegerea numai în acest browser (`localStorage`, cheia `tema`, fără date personale) și o uită când coincide cu tema sistemului; fără o alegere, site-ul urmează `prefers-color-scheme`. Mai aduce complet în vedere o legătură din antet care primește focusul tastaturii; asta are efect numai până la 860px lățime, unde legăturile sunt un singur rând care se derulează pe orizontală (aspectul însuși este CSS). Pe o fișă, legătura „Înapoi la …” duce înapoi la lista din care a venit cititorul, cu căutarea și filtrele ei, plus fragmentul `#inapoi`. |
| `static/regulamente.js` | Căutarea și filtrul de colecție de pe pagina Regulamente, păstrate în adresă (`?q=`, `?colectie=`). La revenirea din fișa unui regulament (prin „Înapoi la regulamente” sau prin butonul Înapoi al browserului), focusul trece pe rândul fișei; pentru asta, intrarea listei din istoric (`history.state`) ține codul CELEX și colecția fișei deschise din ea, iar colecția trece prin `sessionStorage` (cheia `regulamente-din:<CELEX>`, ștearsă de fișă la citire) spre fișă, care o ține în propria intrare din istoric și o pune în fragmentul legăturii „Înapoi” (`#inapoi-<colecție>`); fără date personale. Fără el, se văd toate cele trei colecții |
| `static/filter.js` | Căutarea și filtrele din tabelul paginii Registru. Pornește cu procedurile deschise ale României (`?ro=toate` pentru toate). Fără el, se vede tot tabelul |
| `static/presa.js` | Butoanele de copiere ale paginii Pentru presă și ale fișelor infograficelor: fiecare copiază textul pregătit pentru el la construire (propoziția, sursa ei, ziua și adresele surselor) și răspunde pe buton și într-un rând citit cu voce tare. Butoanele și propoziția care le pomenește sunt ascunse fără script. Când clipboardul lipsește sau refuză, textul apare sub buton, selectat într-un câmp care primește focusul, cu explicația cum se copiază (Ctrl+C sau ⌘C) |
| `static/proceduri.js` | Căutarea și filtrele din lista tuturor procedurilor împotriva României (`proceduri/`): stadiu, tip, anul deschiderii, departamentul Comisiei; vederea se păstrează în adresă. Fără el, se vede toată lista |
| `data/raw/<zi>/_registry/` | Răspunsurile Cellar în bloc (lista directivelor, metadate, titluri, măsuri, numele domeniilor), arhivate la fiecare rulare; tot aici, `legislatie_ro.json`, rezultatele Portalului legislativ (pentru fiecare directivă: ziua întrebării, câte acte au fost găsite și, pentru cele în care verbul „transpune” apare lângă număr, antetul și ferestrele de text) |
| `data/raw/<zi>/<celex>/` | Răspunsurile registrului Comisiei privind încălcarea dreptului UE, pe directivă, arhivate la fiecare rulare |
| `data/raw/court_texts/` | Textul românesc al deciziilor Curții în cauzele României, preluat o singură dată (gzip) |
| `data/raw/texts/` | XHTML-ul românesc al fiecărei directive și al fiecărui regulament, preluat o singură dată (gzip), fără datele imaginilor din interiorul textului (`<img src="data:…">`, golite; fiecare rulare le golește și pe cele rămase în arhivele mai vechi): se citesc numai textul și id-urile, iar câteva regulamente aveau, cu ele, peste 100 MB comprimate. Un text care are tot peste 50 MB comprimat nu este arhivat, este raportat și cerut din nou după 30 de zile |
| `data/processed/<celex>.json` | Ieșirea validată. Regulamentele: `data/processed/regulations/<celex>.json` |
| `pipeline/changes.py` | Ce s-a schimbat de la ultima rulare: instantaneul compact al fiecărei rulări (stadii, proceduri și decizii, deciziile Curții, termene, măsuri, toate procedurile împotriva României, actele din Monitorul Oficial care spun că transpun o directivă și monitorizarea Cellar), comparat cu cel anterior. Monitorizarea privește actele ulterioare pe care Cellar le leagă de fiecare act urmărit (relațiile din `cellar.LINK_RELATIONS`: modificat, rectificat, abrogat, înlocuit, suspendat, cu derogări, cu valabilitatea sau aplicarea prelungită, interpretat, eliminat parțial) și propunerile de modificare a unui astfel de act, cu situația fiecărei proceduri (în curs, adoptată, retrasă), așa cum o marchează Cellar. Fiecare diferență ajunge în raportul rulării, în `data/processed/changes/<zi>.json` (fiecare cu adresa sursei ei) și, în Actions, în rezumatul jobului (monitorizarea prima, cel mult 150 de rânduri pe grupă). Doar pentru întreținere: nu stabilește nicio situație și nicio dată și nu oprește niciodată rularea (o eroare în el sau la preluarea monitorizării este tipărită; o parte nepreluată o păstrează pe cea din instantaneul anterior). O parte fără nimic cu care să fie comparată înregistrează un punct de plecare |
| `data/processed/changes/` | `snapshot.json` (al ultimei rulări), `snapshot-before.json` (al rulării dinainte: o a doua rulare din aceeași zi se compară cu el), `<zi>.json` (schimbările din acea zi) |
| `scripts/ci_state.sh` | Mută starea pipeline-ului (datele prelucrate, textele, ultima verificare a procedurilor deschise, ultima arhivă a Portalului legislativ) între arborele de lucru și ramura `data`, în CI |
| `worker/trigger.js` | Declanșatorul rulării zilnice: un Worker Cloudflare cu Cron Trigger care cere API-ului GitHub pornirea lui `daily.yml` (vezi `docs/operare.md`) |
| `scripts/rezumate_local.sh` | Runda de rezumate, pornită numai de mână pe calculatorul proprietarului: în worktree-uri temporare ale ramurilor `main` și `data`, rulează `pipeline/summarize.py` și face push cu rezumatele aprobate pe o ramură nouă `rezumate/<zi>`, pentru un PR; raportul rămâne în `data/review/`. `--check` încearcă agenții, `--list` arată ce este de rezumat, `--dry-run` nu face commit, `--only` reia numai actele alese, `--redo CELEX --amended-by CELEX` rescrie un rezumat automat după o modificare a actului (sinteza EUR-Lex nu se rescrie când actul se modifică) |
| `scripts/legislatie_local.sh` | Întreabă Portalul legislativ de pe calculatorul proprietarului, pornit numai de mână (portalul refuză runner-ele GitHub): ia cea mai nouă arhivă a portalului de pe ramura `data`, întreabă directivele listate de rularea zilnică și face push cu rezultatul pe `data`; rularea zilnică următoare îl pune pe site. `--dry-run` arată ce s-ar schimba, fără push |
| `scripts/export_public.sh` | Copiază fișierele din `scripts/public_files.txt` într-un folder gol și le verifică cu `scripts/check_public.sh` |
| `scripts/check_public.sh`, `scripts/public_files.txt` | Lista fișierelor permise în repo și verificarea ei, care rulează în CI: eșuează la un fișier urmărit care nu este în listă și la nume, căi locale, trimiteri la fișiere private și date de autentificare |
| `.github/workflows/` | `daily.yml` rularea zilnică: preluare, construire fără secrete, publicare pe Cloudflare Pages, arhiva brută .tar.gz în R2, starea pe ramura `data`, un issue "Schimbări <zi>" când schimbările zilei cuprind una care merită o alertă (`changes.alerting`: orice privește România; o procedură nouă, un stadiu nou sau o decizie a Curții, la orice stat; un act ulterior care modifică, abrogă, înlocuiește, suspendă sau prelungește un act urmărit, nu rectificările sau derogările; o propunere nouă, dispărută sau care își schimbă situația; un termen principal sau datele de transpunere; un act care intră în listă sau iese din ea), un issue la eșec; când și cum pornește: `docs/operare.md`. `publica.yml` aduce pe site un merge în `main` fără rularea zilnică: reconstruiește site-ul din datele ultimei rulări zilnice publicate, fără să preia nimic. `ci.yml` testele, regulile de securitate ale lui ruff (`S`), vulnerabilitățile cunoscute ale dependențelor din `uv.lock` (pip-audit), secretele din tot istoricul ramurii (gitleaks), o verificare cu zizmor a workflow-urilor și lista fișierelor publice |
| `site/` | Site-ul generat (nu se editează de mână): `_headers` (antetele de securitate pentru Cloudflare Pages), `index.html`, `404.html` (ce răspunde Cloudflare Pages, cu codul 404, pentru o adresă pe care site-ul nu o are; fără un asemenea fișier în rădăcină, răspunde cu prima pagină și codul 200), `registru/`, `metodologie/`, `sanctiuni/` (pagina, `infografic.html` și `.png`), `infografice/` (galeria și patru imagini de distribuit, fiecare `.html` și `.png`), `directiva/<celex>/` (pagina, `infografic.html` și `infografic.png`, cardul ei), `regulament/<celex>/` (la fel, pentru un regulament), `regulamente/`, `proceduri/` (toate procedurile împotriva României), `presa/` (pagina Pentru presă), `date/` (cu `date/regulamente/` și `date/proceduri-romania.csv`; în fișierele JSON publicate acolo câmpurile au nume românești, din `pipeline/open_data.py`, iar codul și `data/processed/` le păstrează pe cele englezești; tot acolo, valorile-cod publicate, în JSON și în CSV, sunt românești, din `open_data.CODE_RO` (`punere_in_intarziere`, nu `formal_notice`), iar booleenii din CSV se scriu `da`/`nu`), `static/` |
| `docs/` | `acoperire.md` regulile după care un act intră în site; `operare.md` rularea zilnică, declanșatorul, Portalul legislativ |

## Ce oprește rularea

- O situație, o dată din calendar sau o directivă fără sursă (pydantic, `min_length=1`).
- Un răspuns Themis cu chei neașteptate, cu peste 2.000 de proceduri (filtru ignorat) sau cu o pagină scurtă.
- Un tip de decizie a Comisiei, un tip de procedură sau un nume de stat membru necunoscut.
- Un `main_deadline` care nu este una dintre datele înregistrate de EUR-Lex sau unul stabilit pentru o directivă pentru care Cellar nu înregistrează nicio dată de transpunere; o directivă fără dată de transpunere urmărită altfel decât printr-o procedură deschisă.
- O legătură EUR-Lex cu format greșit.
- Un câmp întâlnit într-un raport publicat în `date/` fără nume românesc în `pipeline/open_data.py` (`FIELD_RO`; testele verifică toate câmpurile modelelor, și pe cele pe care nicio rulare nu le întâlnește), un model publicat care scrie alte câmpuri decât declară (un câmp calculat sau exclus), sau două câmpuri ale aceleiași clase cu același nume românesc; la fel, o valoare a unui enum sau a unui `Literal` publicat fără cod românesc în `open_data.CODE_RO`, sau două valori ale aceleiași familii cu același cod.
- O intrare din `content/summaries.yaml` sau din `content/regulation_summaries.yaml` listată de două ori sau fără text, bază, dată ori sursă. (O intrare pentru o directivă care nu mai este urmărită, fiindcă ultima ei procedură deschisă s-a închis, este păstrată și doar listată în raportul rulării.)
- O directivă listată în `content/directives.yaml` fără rezumat simplu, cu un rezumat care nu are 2-3 fraze sau cu unul fără sursă.
- O dată de transpunere înregistrată de EUR-Lex pe care `content/directives.yaml` nu o explică (numai la directivele listate cu rezumat; la celelalte, fiecare dată primește eticheta tipului ei din EUR-Lex: adoptare, aplicare sau niciunul).
- O intrare din `content/directives.yaml` care nu are nici rezumat, nici `main_deadline_reason`; sau o corectură a termenului principal fără `main_deadline_reason`, `main_deadline_source` și `checked`.
- O intrare din `content/directives.yaml` pentru o directivă din afara perioadei urmărite.
- O corectură de citat din `content/directives.yaml` al cărei alineat nu scrie data; o procedură pe care o mută (`cases_from`) și pe care registrul nu o încadrează la niciuna dintre cele două directive.
- Un număr de directive sub 90% din cel al rulării anterioare.
- O interogare Cellar SPARQL al cărei corp POST are peste 8.000 de octeți (endpoint-ul răspunde 403 la aproximativ 8 KB: 8.187 de octeți au trecut, 8.196 au eșuat; interogările în bloc sunt împărțite ca să încapă, `cellar.chunks`) sau un singur CELEX a cărui interogare, singură, este prea lungă. O cerere către Cellar (o interogare, textul unei directive sau o decizie a Curții) care tot depășește timpul sau își pierde conexiunea după 4 încercări (cu așteptări de 15, 30 și 60 s); o interogare care tot primește 429, 500, 502, 503 sau 504, ori 403 sau 406 (răspunsuri izolate ale endpoint-ului la 2026-11-17 și la 2026-11-19; un corp prea mare este refuzat înainte de a fi trimis), după 4 încercări, sau orice altă eroare HTTP, imediat (o cerere de text nu reîncearcă la 403 sau 406). (O decizie a Curții pe care Cellar nu o servește este doar raportată și cerută din nou la rularea următoare; textul unei directive sau al unui regulament pentru care Cellar răspunde 404 este înregistrat în `data/raw/texts/unavailable.json` și cerut din nou după 30 de zile.)
- O eroare de conexiune sau HTTP de la registru în timpul verificării săptămânale a procedurilor deschise, afară de cazul în care ultima verificare arhivată a fost făcută după aceeași regulă și are cel mult 28 de zile. Dacă e așa, este refolosită: raportul rulării o spune, pagina Registru arată data acelei verificări, directivele despre care nu a întrebat rămân pe dinafară până când reușește o verificare, iar rularea următoare încearcă din nou verificarea. Un răspuns neașteptat oprește totuși rularea, la fel și o pană care oprește și cererile către registru pentru fiecare directivă.
- O procedură deschisă pentru un regulament delegat pe care lista Cellar a regulamentelor delegate nu îl are, sau fără răspuns arhivat al registrului; o valoare „în vigoare” din Cellar alta decât 0, 1, true sau false. (Un regulament delegat care are o procedură deschisă și nu se întemeiază pe nicio directivă urmărită este doar listat în raportul rulării.)
- Un regulament urmărit fără metadate Cellar; unul cu o procedură deschisă sau cu măsuri notificate fără răspuns arhivat al registrului; un număr de regulamente sub 90% din cel al rulării anterioare.
- Un răspuns al registrului cu toate procedurile împotriva României (`themis_state`) care conține o procedură împotriva altui stat, o pagină scurtă, peste 5.000 de proceduri (filtru ignorat), o procedură listată de două ori, proceduri diferite în versiunea românească și în cea engleză sau o procedură fără nicio decizie (deci fără dată de deschidere); un număr de proceduri deschise pentru un stat de peste 500 (filtru ignorat) sau a cărui procedură-mostră este a altui stat; un număr care lipsește pentru unul dintre cele 27. (O arhivă făcută înainte de 2026-11-21 nu are un asemenea răspuns: atunci `--offline` construiește site-ul fără `proceduri/`. O procedură pe care una dintre paginile noastre o arată pentru România și care lipsește din răspuns este doar listată în raportul rulării; la fel și un număr de proceduri deschise pentru România care diferă de lista completă, a cărei cifră este cea folosită.)
- Un stat din datele Comisiei sau din Cellar care nu este nici unul dintre cele 27 ale UE, nici Regatul Unit (înregistrările de dinainte de Brexit sunt sărite).
- Un stadiu fără explicație în limbaj simplu în `content/glossary.yaml`, sau o explicație pentru regulamente lipsă (sau în plus) pentru vreunul dintre stadiile unei proceduri deschise.
- Un punct din dispozitivul unei hotărâri care dispune o plată, dar nu numește o sumă; o plată din `content/sanctiuni.yaml` fără sursă; o cauză din `content/sanctiuni.yaml` pentru care pipeline-ul nu are o hotărâre cu sume.
- O ediție MAE din `content/mae/` ale cărei rânduri nu sunt numerotate 1..N, al cărei număr diferă de cel declarat în titlul ei, care listează o procedură de două ori, al cărei nume de fișier nu este data ei sau a cărei dată `checked` este înaintea importului ei ori la mai mult de o zi după data rulării (marja acoperă ora României față de ora UTC a mașinii care rulează). (Un rând verificat care nu se leagă de nicio procedură urmărită, sau unul despre altă directivă decât cea a procedurii lui, este doar listat în raportul rulării și nu este afișat.)
- O propoziție de pe pagina Pentru presă fără text, fără o sursă de numit sau cu o sursă fără denumire, legătură ori dată (`build.check_facts`).
- O pagină de imagine de distribuit pe care construirea nu a scris-o, una care nu poate fi randată ca PNG (nu are planșă sau Chromium depășește timpul) ori una al cărei text iese din planșă (dincolo de subsol, în afara coloanei lui sau un cuvânt mai lat decât caseta lui); se omite cu `--no-images`.

## Contribuții

Corecturile și codul sunt binevenite. Regulile (o sursă oficială pentru fiecare fapt, textul în română,
teste pentru fiecare regulă nouă) sunt în [`CONTRIBUTING.md`](CONTRIBUTING.md). Problemele de securitate nu se
raportează într-un issue public: vezi [`SECURITY.md`](SECURITY.md). Cum rulează site-ul zilnic:
[`docs/operare.md`](docs/operare.md).

Planul și notele de cercetare ale celui care întreține proiectul sunt păstrate private.

## Licență

Codul: EUPL-1.2 (`LICENSE`). Conținutul scris de mână și datele deschise: CC BY 4.0 (`LICENSE-content`). Sursele datelor și condițiile lor de reutilizare: `NOTICE`.
