# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Două publicuri, servite în straturi pe aceeași pagină:

- **Oricine vrea răspunsul simplu** (publicul larg, venit mai ales din distribuiri pe Facebook/WhatsApp, pe telefon): „ce face această directivă și unde este România cu ea?” Citește partea de sus a paginii și pleacă.
- **Jurnaliștii și ONG-urile care au nevoie de un răspuns citabil** (publicul pentru care există proiectul și cel pe care îl măsoară verificarea „continuăm sau oprim”): „a făcut România asta, cum stau celelalte 26 și care este sursa oficială pe care o pot cita?” Deschid stratul tehnic: numerele cauzelor și datele deciziilor Comisiei, măsurile notificate, tabelul complet UE27, lista surselor, datele deschise.

Stratul simplu vine primul; stratul citabil este mereu la un clic distanță și nu este niciodată diluat. Specialiștii în conformitate și cercetătorii folosesc și ei stratul citabil; pentru ei nu se proiectează separat.

## Product Purpose

Un site static gratuit, în limba română, care urmărește fiecare directivă a UE cu termen de transpunere din 2024 încolo (circa 143, din toate domeniile). Pentru fiecare directivă arată situația tuturor celor 27 de state membre, cu România evidențiată, datele directivei până la termenul de transpunere și o sursă oficială pentru fiecare situație.

Succesul: jurnaliștii și ONG-urile îl citează. Verificarea „continuăm sau oprim” (la mijlocul lui decembrie 2026, cu indicatorul încă neales) înseamnă cel puțin o citare într-o publicație sau de către un ONG, ori un număr de vizite convenit; dacă nu se întâmplă niciuna, tabelul automat continuă să ruleze cu un efort aproape nul, iar conținutul scris de mână se oprește.

## Positioning

Ce ne deosebește este **legarea**: o singură situație, cu sursă, pentru fiecare stat membru și fiecare directivă, care combină ce s-a notificat în EUR-Lex cu stadiul procedurii de necomunicare a Comisiei. Acoperă și perioada dinainte ca Comisia să acționeze, termenele încă viitoare și statele care au notificat doar legi mai vechi decât directiva. Instituțiile oficiale publică piesele separat (registrul Comisiei privind încălcarea dreptului UE, paginile EUR-Lex cu măsurile naționale, raportul lunar al MAE, tabloul de bord al Comisiei). Nimeni nu le publică legate, cu surse, pe directivă, în română.

Ce ne deosebește nu este amploarea acoperirii și nici textele explicative. Pentru explicații, se trimite la sintezele oficiale în română de pe EUR-Lex și se scrie doar ce este specific României.

## Operating Context

- Un cititor ajunge pe pagina unei directive de la o legătură distribuită, de obicei pe telefon, adesea în preajma unui termen sau a pachetului lunar al Comisiei privind încălcarea dreptului UE.
- Un jurnalist copiază într-un articol o situație, un număr de cauză sau legătura spre o sursă, ori descarcă CSV/JSON (CC BY 4.0).
- Datele se reîmprospătează zilnic din Cellar SPARQL și din API-ul Comisiei privind încălcarea dreptului UE, prin GitHub Actions. Răspunsurile brute se arhivează, așa că orice situație publicată poate fi urmărită până la ce spunea sursa în ziua aceea.
- Faptele din partea României (Monitorul Oficial, legislatie.just.ro, senat.ro, cdep.ro, rapoartele MAE) sunt căutate și legate de mână, niciodată extrase automat. Singura excepție este anexa lunară a MAE despre procedurile de necomunicare împotriva României: fiecare ediție este citită de un program și verificată de un om înainte să apară, iar rularea zilnică nu o preia niciodată.
- Administrat de o singură persoană fizică, în Python. Fără conturi și fără date personale stocate.

## Capabilities and Constraints

- **Construit acum (prototip):** o directivă (CCD2, `32023L2225`). Pagina ei are un rezumat în limbaj simplu, datele-cheie, un card „Unde este România” cu scara procedurii Comisiei, o figură cu distribuția în UE27 și grupuri după situație, un calendar, un glosar al stadiilor și un strat tehnic (tabelul complet pe state, măsurile notificate, metoda, toate sursele). Se generează date deschise CSV/JSON. Rezultatul ajunge în `site/`, construit din `templates/` și `static/style.css`.
- **Planificat pentru lansare:** prima pagină, ca registrul citit ca o imagine (construită la 2026-10-24: o bandă a stadiilor cu toate directivele, după stadiul României, un explorator cu câte un pătrat pentru fiecare directivă, regrupate după stadiu, termen sau domeniu, următoarele termene, cele 27 de state ca bare și tabelul registrului pentru selecție, într-un sertar; simplificată la 2026-11-01 la un selector și un panou: banda stadiilor filtrează pătratele, cele 27 de state sunt o hartă cu pătrate, metoda stă în sertare, iar tabelul registrului este numai pe `registru/`); tabelul complet, care se poate filtra după an, domeniu și situație, cu coloana României fixată, pe pagina lui, Registru (`registru/`); o pagină pentru fiecare directivă; o pagină de metodologie (construită la 2026-11-11, `metodologie/`); o pagină pentru presă, cu cifrele site-ului ca propoziții de citat (construită la 2026-11-28, `presa/`); imagini de distribuit (construite la 2026-11-01); verificări ale faptelor privind România la circa 10 directive întârziate. Pagina separată cu rezumatul pentru România a fost retrasă la 2026-10-24: graficul ei de tip waffle și comparația între state sunt pe prima pagină. Ținta: 16–18 noiembrie 2026.
- **Tehnologii (decise):** Python 3.12, `uv`, Jinja2 și grafice SVG generate pe server. JavaScript doar îmbunătățește: exploratorul de pe prima pagină, selectorul de stat de pe pagina directivei, filtrele tabelelor din Registru și din pagina procedurilor, butoanele de copiere de pe pagina pentru presă și comutatorul de temă din antet; fiecare pagină se citește și fără el. Fără unelte Node. Găzduirea este statică (Cloudflare Pages sau GitHub Pages).
- **Vocabularul situațiilor:** `not_due`, `due_no_action`, `formal_notice`, `reasoned_opinion`, `referred`, `fines`, `case_closed`. Acestea sunt codurile interne; datele deschise publicate (`date/`) folosesc codurile românești (`termen_neimplinit`, `punere_in_intarziere`…). Stadiul procedurii de necomunicare a Comisiei decide situația. Numărul măsurilor notificate nu o decide niciodată; este doar un detaliu.
- **Formulare:** niciodată „transpus”. Se spune „notificat conform EUR-Lex” și se dă „stadiu CE”. Fiecare stadiu se numește numai cu termenul oficial al Comisiei („Punere în întârziere”, „Aviz motivat”, „Clasarea cauzei”), niciodată cu un înlocuitor în limbaj simplu, ca „primul avertisment”; se explică în cuvinte simple în textul din jur (decis la 2026-10-05).
- **Surse:** fiecare situație, fapt și dată din calendar are `{label, url, retrieved}`, iar construirea eșuează fără ele. Fiecare pagină arată când au fost preluate datele și, unde e cazul, când un om a confirmat verificarea faptelor.
- **Limitele acoperirii:** numai directive în tabelul automat; regulamentele vin mai târziu, ca pagini consemnate și actualizate de mână. Datele din calendar se opresc la termenul de transpunere. Numai în română la lansare.
- **Nedecise:** indicatorul pentru „continuăm sau oprim”, canalul pentru corecții și donațiile. Decis la 2026-11-28: numele site-ului este „Stadiu la zi”, cu descriptorul „Directive și proceduri UE, stat cu stat” lângă el, iar domeniul lui principal va fi `stadiulazi.ro`. Decis la 2026-11-11: ce raportează MAE despre fiecare procedură de necomunicare deschisă împotriva României se citează sub procedură (un pilot din importuri lunare pe care le verifică un om).

## Brand Commitments

- **Voce neutră, factuală.** Se relatează ce arată înregistrările oficiale și nu se dă niciodată o opinie juridică. România este pe la mijloc: se arată mereu „România și încă N state”, se arată unde România este înainte și nu se adoptă niciodată unghiul „România este ultima”. Se evită numele sau formulările care sună a confruntare („România vs UE” a fost respins din acest motiv).
- **Întâi româna simplă, termenul oficial alături.** Explicațiile simple nu înlocuiesc niciodată termenul oficial al Comisiei.
- Numele este „Stadiu la zi”. Nu există încă un logo.

## Evidence on Hand

- Instantaneul datelor reale din 2026-10-04 (`data/raw/`, `data/processed/` și ieșirea brută din spatele rundelor de cercetare) și pagina CCD2 generată în `site/directiva/32023L2225/`.
- Rundele de cercetare (analize ale concurenților și verificări ale surselor de date, păstrate în notele private ale celui care întreține proiectul). Cifrele marcate acolo UNVERIFIED trebuie verificate din nou înainte de a fi publicate.
- Rezumatele în limbaj simplu citite de un om (`reviewed: om` în `content/summaries.yaml`) și glosarul stadiilor (`content/glossary.yaml`), fiecare cu o sursă.
- **Încă nimic:** utilizatori, citări, mărturii, parteneri, apariții în presă sau cifre de trafic. Partenerii numiți în planul celui care întreține proiectul sunt candidați, nu angajamente. Niciunul nu se prezintă ca o susținere.

## Product Principles

1. **Fiecare afirmație are sursa ei.** Ce nu se poate sprijini pe o sursă nu se arată.
2. **Întâi răspunsul, iar dovada la un clic distanță.** O situație simplă pentru oricine, apoi înregistrarea completă pentru cel care o va cita.
3. **Fapte, nu verdicte.** Se raportează notificarea și stadiul Comisiei; nu se judecă niciodată dacă o lege este transpusă corect.
4. **Arată România în context.** România apare mereu lângă numărul celorlalte state care au aceeași poziție.
5. **Automatizarea rămâne, munca de mână rămâne puțină.** Tabelul rulează singur; conținutul scris de mână rămâne destul de limitat încât să-l poată ține la zi un singur om.

## Accessibility & Inclusion

- **WCAG 2.2 AA este o cerință fermă:** contrast, acces de la tastatură, structură pentru cititoarele de ecran la tabele și la graficele SVG, și o situație care nu se sprijină niciodată numai pe culoare.
- **Întâi pentru telefoane.** Cei mai mulți cititori vin din distribuiri pe rețelele sociale și în aplicațiile de mesagerie, pe telefon, așa că fiecare pagină, inclusiv tabelul UE27, trebuie să funcționeze la lățimea unui telefon înainte de desktop.
- Paginile sunt HTML static, generat pe server; conținutul și situația trebuie să se poată citi fără JavaScript.
