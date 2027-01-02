# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Trei publicuri țintă, servite în straturi pe aceeași pagină:

- **Publicul larg**, care vrea răspunsul simplu: „ce face acest act, ce înseamnă pentru mine și unde este România cu el?” Presupunem (ipoteză editorială, nemăsurată) că vine mai ales din distribuiri, pe telefon, adesea în preajma unui termen sau a pachetului lunar al Comisiei privind încălcarea dreptului UE, că citește partea de sus a fișei și pleacă. Filtrul „Doar actele care te privesc direct” din Directive și din Regulamente îi arată actele clasificate pozitiv, fără ieșire din vigoare potrivit datelor; un act neclasificat rămâne în lista generală.
- **Jurnaliștii și ONG-urile**, care au nevoie de un răspuns citabil: „a făcut România asta, cum stau celelalte 26 și care este sursa oficială pe care o pot cita?” Deschid stratul tehnic: numerele cauzelor și datele deciziilor Comisiei, măsurile notificate, comparația UE27, sursele, datele deschise. Pagina pentru presă le dă propoziții de citat, iar fluxul Atom (`flux.xml`) publică deciziile Comisiei în procedurile României la directivele urmărite și termenele principale ajunse la termen până în ziua ediției inclusiv; fluxul păstrează cel mult cele mai noi 50 de intrări.
- **Specialiștii, cercetătorii și agenții automați**, care folosesc stratul citabil și datele deschise; paginile există și ca Markdown. Pentru ei nu se proiectează separat.

Stratul simplu vine primul; stratul citabil este mereu la un clic distanță și nu este niciodată diluat.

## Product Purpose

Un site static, gratuit pentru cititori, în limba română, publicat pe `stadiulazi.ro`. Urmărește:

- directivele UE cu un termen de transpunere între 1 ianuarie 2024 și sfârșitul celui de-al cincilea an de după anul rulării;
- orice altă directivă pentru care Comisia are deschisă o procedură, inclusiv cele fără dată de transpunere în Cellar;
- regulamentele cu proceduri deschise, cu măsuri naționale notificate sau, dacă sunt în vigoare, cu un termen în aceeași perioadă.

Regulile exacte sunt în `docs/acoperire.md`. Pentru fiecare act, site-ul arată datele actului, situația României și, unde există informații pe state, situația celor 27 de state membre, cu o sursă oficială pentru fiecare situație.

Obiectivul: jurnaliștii și ONG-urile îl folosesc și îl citează.

## Positioning

Site-ul pune împreună, pe act și pe stat, cu sursă la fiecare pas: registrul Comisiei privind încălcarea dreptului UE, termenele și măsurile naționale notificate din EUR-Lex, hotărârile Curții de Justiție și dovezile naționale disponibile (Monitorul Oficial, raportul lunar al MAE). Acoperă și perioada dinainte ca Comisia să acționeze, termenele încă viitoare și statele care au notificat doar legi mai vechi decât directiva.

Textele explicative însoțesc dovada, nu o înlocuiesc. „Ce înseamnă pentru tine” și „Ce înseamnă pentru România” sunt scrise cu ajutorul AI; rezumatul este scris cu ajutorul AI sau scris ori verificat de un om (vezi „Capabilities and Constraints”).

## Operating Context

- Un parcurs posibil: cititorul ajunge pe fișa unui act de la o legătură distribuită sau dintr-o căutare.
- Un jurnalist copiază o situație, un număr de cauză sau o sursă (de pe fișă, de pe pagina pentru presă sau de pe o planșă), ori descarcă CSV/JSON (CC BY 4.0).
- Datele se preiau din Cellar (EUR-Lex), din registrul Comisiei și de la Curtea de Justiție, cu frecvențe diferite (zilnic, săptămânal pentru verificarea largă a registrului). Prima verificare a zilei este la 10:25 UTC (12:25 iarna și 13:25 vara, ora României); un dispecer pe Cloudflare pornește rularea zilnică din GitHub Actions și o poate relua numai când e nevoie, cu cel mult trei porniri automate pe zi (rulările noi și reluările numărate împreună). O schimbare de cod sau de conținut se publică și fără preluare nouă. Fiecare pagină arată ediția și dacă datele zilei au ajuns; detaliile sunt pe pagina „Cum se actualizează” și în `docs/operare.md`.
- Arhiva brută a fiecărei zile se păstrează în R2 (durata documentată: șapte zile); ramura `data` ține starea, textele arhivate și ultimele rezultate auxiliare, deci o situație publicată poate fi urmărită până la sursă.
- Unele surse românești refuză serverele GitHub. Portalul legislativ (legislatie.just.ro) se interoghează local, cu un script pornit de mână; rularea zilnică păstrează ultimul rezultat. Edițiile anexei lunare a MAE se importă în `content/mae/`; o ediție apare numai după o verificare umană sau după verificările automate (pagina spune care), și numai când nicio ediție importată mai nouă nu e încă neverificată. Pe fișă apare raportarea MAE la cauzele care au o informație verificată.
- Administrat de o persoană fizică, în Python. Fără conturi și fără urmărire proprie a vizitatorilor. Pagina „Confidențialitate” spune ce date prelucrează Cloudflare, ce rămâne local în browser (tema aleasă) și ce se întâmplă cu mesajele primite.
- Corecturile de fapt se cer prin formularul public „Corectură de fapt” din GitHub (vezi `CONTRIBUTING.md`).

## Capabilities and Constraints

- **Paginile:** Acasă (ediția zilei, deciziile recente și termenele apropiate, comparația celor 27 de state); Directive (directivele urmărite); Regulamente (fiecare regulament numărat o singură dată, chiar dacă e în mai multe colecții); fișa unei directive și fișa unui regulament; Proceduri (procedurile României, câte una pentru fiecare cauză INFR); Sancțiuni (sancțiunile financiare stabilite de Curte pentru România în cauzele privind directivele urmărite); Infografice; Pentru presă; Metodologie; Cum se actualizează; Confidențialitate. Plus date deschise (`date/`), flux Atom, sitemap și varianta Markdown a fiecărei pagini (generată lângă `index.html` și servită și la `Accept: text/markdown`; pagina 404 face excepție).
- **Fișa unei directive:** rezumatul sau titlul oficial, „Ce înseamnă pentru tine” și „Ce înseamnă pentru România” când există, stadiul României, banda valabilității (când are termen principal), cronologia, procedurile, situația celor 27 de state (hartă și panou), regulamentele delegate și sursele. Fișa directivei arată în panoul României câte alte state au același stadiu. **Fișa unui regulament:** aceleași texte și stadiul, situația pe state când există proceduri sau măsuri (cu numărul statelor care au cel puțin o procedură deschisă), altfel răspunsul general al registrului sau „Neverificat încă”, apoi termenele din EUR-Lex.
- **Vocabularul situațiilor:** `not_due`, `due_no_action`, `formal_notice`, `reasoned_opinion`, `referred`, `fines`, `case_closed` (codurile interne; datele deschise folosesc codurile românești, `termen_neimplinit`, `punere_in_intarziere`…). Situația unui stat o dă cea mai avansată procedură deschisă a Comisiei, de orice tip. Fără procedură deschisă, la o directivă contează termenul, iar „Clasarea cauzei” cere o procedură închisă deschisă după termenul principal; la o directivă fără termen principal și la un regulament, procedurile închise sunt doar istoric. Numărul măsurilor notificate nu decide niciodată situația. Absența unei proceduri deschise nu dovedește aplicarea corectă.
- **Dovezi distincte:** notificările din EUR-Lex și actele identificate în Monitorul Oficial sunt dovezi diferite și se arată separat. Cronologia poate arăta toate datele de transpunere înregistrate și evenimentele ulterioare (decizii, măsuri), și după termenul principal. Rapoartele, evaluările și țintele cerute după transpunere nu sunt acoperite.
- **Comparația UE27 de pe Acasă:** o directivă contează o singură dată pe stat dacă are cel puțin o procedură deschisă; populația include directivele cu termenul trecut (ziua termenului contează încă drept netrecută) și pe cele fără termen principal; pagina arată totalul eligibil și, când există, câte sunt fără termen principal. Comparația este numerică: câte directive au cel puțin o procedură deschisă pentru fiecare stat, iar egalitatea cu alt stat se spune când există.
- **Marcajul art. 260 alin. (3) TFUE** (Proceduri) este o însușire a procedurii, nu un stadiu: procedurile de necomunicare deschise, la punere în întârziere sau aviz motivat, înainte de orice decizie de sesizare a Curții, a căror decizie curentă poartă în registru eticheta „Art. 258-260(3) TFEU”. Pagina spune regula și cazurile pe care eticheta le lasă pe dinafară.
- **Sancțiunile:** totalul publicat adună sumele forfetare stabilite de Curte. Rata penalității se arată cu unitatea, perioada și sursa. Plățile și cererile de plată apar numai cu dovadă publicată, iar o cerere de plată are statut separat. Valorile metodei Comisiei explică propunerea ei. Site-ul nu estimează un total al penalității curente.
- **Formulare:** niciodată „transpus”; se spune „notificat conform EUR-Lex” și se dă stadiul Comisiei, numit cu termenul ei oficial („Punere în întârziere”, „Aviz motivat”, „Clasarea cauzei”), explicat în cuvinte simple alături. „Comisia a decis sesizarea Curții”, nu „a ajuns la Curte”.
- **Textele scrise cu AI** (`content/summaries.yaml`, `content/regulation_summaries.yaml`, `content/personal.yaml`, `content/romania.yaml`). Textele noi ale rundelor automate au între 2 și 5 fraze și apar numai cu aprobarea tuturor recenzenților activi, cel puțin două modele independente. Rezumatul și „Ce înseamnă pentru tine” pornesc de la sinteza oficială sau de la textul actului (și actele de modificare, când e cazul); „Ce înseamnă pentru România”, de la faptele fișei și, când e folosit, de la comunicatul Comisiei. Pagina arată felul verificării și ziua ei (D-021). Rezumatele scrise sau verificate de un om au regimul lor, cu dată și sursă; la rezumatele automate mai vechi, lista recenzenților poate lipsi. „Ce înseamnă pentru tine” poartă amprenta rezumatului și dispare când rezumatul e rescris; „Ce înseamnă pentru România” poartă amprenta faptelor și dispare când acestea se schimbă; clasificarea „te privește direct” (`content/cetateni.yaml`) ține de act, urmează aceeași regulă de acord și rămâne după o rescriere a rezumatului. Rularea zilnică nu cheamă niciodată un model.
- **Surse:** obiectele validate ca sursă au contractul `{label, url, retrieved}`; construirea eșuează fără el. O sursă editorială poate da data prin `checked`, pe care încărcătorul o copiază în `retrieved`. Ediția, ziua preluării și verificarea umană sunt câmpuri diferite, arătate când există. Titlurile și citatele surselor pot fi în altă limbă decât româna.
- **Citarea:** o cifră de citat poartă cu ea măsura, populația, unitatea, ediția și dovada, la fel pe pagini, în exporturi și pe planșe.
- **Tehnologii:** Python 3.12, `uv`, Jinja2, grafice SVG generate la construire și PNG-uri randate cu Playwright; găzduire statică pe Cloudflare Pages. Testele Workerului rulează cu Node, iar publicarea folosește Wrangler (vezi `docs/dezvoltare.md` și `docs/operare.md`). JavaScript doar îmbunătățește: conținutul de bază se citește fără el, filtrele interactive au nevoie de el.
- **Limitele acoperirii:** regulamentele urmărite numai printr-un termen primesc răspunsul registrului doar la verificarea săptămânală. Interfața este în română.

## Brand Commitments

- **Voce neutră, factuală.** Se relatează ce arată înregistrările oficiale și nu se dă niciodată o opinie juridică.
- **Comparabil, nu clasat.** Pe fișa directivei, România apare lângă numărul statelor cu același stadiu („România și încă N state”, „singurul stat în acest stadiu”); pe Acasă, comparația e numerică, pe aceeași măsură pentru toate statele; totul fără clasament și fără unghiul „România este ultima”. Se evită formulările care sună a confruntare.
- **Întâi româna simplă, termenul oficial alături.** Explicațiile simple nu înlocuiesc niciodată termenul oficial al Comisiei.
- **Sincer despre AI.** Subsolul fiecărei pagini spune că unele texte sunt scrise cu ajutorul AI și că ele și datele preluate automat pot avea erori, cu trimitere la metodologie.
- Numele este „Stadiu la zi”, cu descriptorul „Directive și proceduri UE, stat cu stat”.

## Evidence on Hand

- Site-ul public, codul public (EUPL-1.2), datele și textele deschise (CC BY 4.0), metodologia și pagina „Cum se actualizează”.
- Textele explicative, cu proveniența lor în `content/`, și glosarul stadiilor (`content/glossary.yaml`), fiecare cu o sursă.

## Product Principles

1. **Fiecare afirmație are sursa ei.** Ce nu se poate sprijini pe o sursă nu se arată.
2. **Întâi răspunsul, iar dovada la un clic distanță.** O situație simplă pentru oricine, apoi înregistrarea completă pentru cel care o va cita.
3. **Fapte, nu verdicte.** Se raportează notificarea și stadiul Comisiei; nu se judecă niciodată dacă o lege este transpusă corect.
4. **Arată România în context.** Unde există o comparație, România apare lângă celelalte state, pe aceeași măsură.
5. **Automatizarea rămâne, munca de mână rămâne puțină.** Ce se scrie sau se verifică de mână rămâne destul de limitat încât să-l poată ține la zi o singură persoană, cu costuri cât mai mici.

## Accessibility & Inclusion

- **Țintă: WCAG 2.2 AA.** Contrast, acces de la tastatură, structură pentru cititoarele de ecran la tabele și la graficele SVG, culori forțate, mișcare redusă și o situație care nu se sprijină niciodată numai pe culoare.
- **Întâi pentru telefoane.** Fiecare pagină se verifică de la 320 px și cu textul mărit la 200%. Țintă verificabilă: controalele principale (căutarea, filtrele, selectorul de temă, acțiunile) au cel puțin 44 × 44 px; condițiile pentru legăturile de pe fișă sunt în DESIGN.md.
- Trei teme: Sistem, Luminos, Întunecat.
- Paginile sunt HTML static, generat la construire.
