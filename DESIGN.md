---
name: "Stadiu la zi · Buletin civic"
description: Un buletin civic pe hârtie caldă pentru actele și procedurile UE. Masthead datat, titluri serif, registre cu linii, un accent cărămiziu, stadiul României la vedere și o sursă lângă fiecare fapt citabil.
colors:
  paper: "#f7f2e8"
  ink: "#251c17"
  muted: "#66574e"
  rule: "#cdbeb0"
  strong-rule: "#9a8172"
  wash: "#eee4d4"
  soft: "#ead4c4"
  accent: "#a13622"
  brick: "#9d3222"
  brick-ink: "#fff3e2"
  brick-rule: "#cf8a78"
  bar: "#743022"
  st-not-due: "#f7f2e8"
  st-due-no-action: "#e4d9c8"
  st-case-closed: "#d3cdbf"
  st-formal-notice: "#ecc9b5"
  st-reasoned-opinion: "#d28b70"
  st-referred: "#9d3222"
  st-fines: "#5c1c13"
  st-ink: "#251c17"
  st-ink-light: "#fff3e2"
  paper-dark: "#211a17"
  ink-dark: "#f8eadc"
  muted-dark: "#cfb9a9"
  rule-dark: "#685247"
  strong-rule-dark: "#a68070"
  wash-dark: "#392a24"
  soft-dark: "#51332a"
  accent-dark: "#f39b84"
  brick-dark: "#842f23"
  brick-rule-dark: "#bc7566"
  bar-dark: "#51271e"
  st-not-due-dark: "#211a17"
  st-due-no-action-dark: "#3f312a"
  st-case-closed-dark: "#4b4139"
  st-formal-notice-dark: "#6a3b2f"
  st-reasoned-opinion-dark: "#a24c38"
  st-referred-dark: "#dc735a"
  st-fines-dark: "#f6b6a3"
  st-ink-dark: "#f8eadc"
  st-ink-light-dark: "#211a17"
typography:
  display:
    fontFamily: "Baskerville, Georgia, 'Times New Roman', serif"
    fontSize: "clamp(1.75rem, 3.8vw, 2.6rem)"
    fontWeight: 700
    lineHeight: 1.12
    letterSpacing: "-0.028em"
  body:
    fontFamily: "system-ui, -apple-system, 'Segoe UI', sans-serif"
    fontSize: "16px"
    fontWeight: 400
    lineHeight: 1.55
  kicker:
    fontFamily: "ui-monospace, 'SFMono-Regular', Consolas, monospace"
    fontSize: "0.76rem"
    fontWeight: 650
    lineHeight: 1.35
    letterSpacing: "0.1em"
  interior-issue-date:
    fontFamily: "ui-monospace, 'SFMono-Regular', Consolas, monospace"
    fontSize: "0.75rem"
    fontWeight: 650
    lineHeight: 1.4
    letterSpacing: "0.035em"
  stage:
    fontFamily: "system-ui, -apple-system, 'Segoe UI', sans-serif"
    fontSize: "0.78rem"
    fontWeight: 680
    lineHeight: 1.3
components:
  home-lead-link:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
    height: "44px"
    padding: "0.55rem 0.82rem"
  register-search:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    height: "44px"
    padding: "0.47rem 0.62rem"
  theme-trigger:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    size: "44px"
  stage-quiet:
    backgroundColor: "{colors.wash}"
    textColor: "{colors.ink}"
    typography: "{typography.stage}"
    padding: "0.19rem 0.38rem"
  stage-open:
    backgroundColor: "{colors.soft}"
    textColor: "{colors.accent}"
    typography: "{typography.stage}"
    padding: "0.19rem 0.38rem"
  ro-status-panel:
    backgroundColor: "{colors.brick}"
    textColor: "{colors.brick-ink}"
---

# Sistem de design: Stadiu la zi · Buletin civic

Sistemul de design în vigoare pe `stadiulazi.ro`. Direcția „Buletin civic” a înlocuit la începutul lui decembrie 2026 sistemul anterior (fond gri rece, albastru pentru România). Schimbările vizibile se fac prin decizii de design numerotate (D-001, D-002…); numerele de mai jos arată din ce decizie vine o regulă. Unde o decizie mai nouă o schimbă pe una mai veche, regula de aici este cea nouă.

## Overview

**Creative North Star: „Buletinul civic”**

Site-ul se citește ca un buletin public tipărit: un masthead datat, titluri serif, registre cu linii, cerneală pe hârtie caldă. Cititorul trece de la stadiu și dată la sursa oficială fără să caute. Ierarhia vine din serif, din grosime și din linii; nu există decor. Un singur accent, cărămiziu, servește legăturilor, selecțiilor, procedurilor deschise și României; pe fișă, panoul cărămiziu al stadiului României scoate în față răspunsul.

Pe suprafețele care răspund la „unde este România?” (Acasă, fișele), răspunsul și dovada lui vin înaintea explicațiilor lungi; pe Acasă, faptul, fișa și dovada vin înaintea rezumatului la orice lățime. Listele și paginile de proză au alte intrări. Metodologia completă stă pe paginile ei și în sertarele „Despre date”; explicațiile scurte de metodă pot apărea în flux. Tiparul respins rămâne cel obișnuit în categorie: casete KPI deasupra unei bare de filtre, deasupra unui tabel.

**Key Characteristics:**
- Hârtie caldă, cerneală maro-închis, un accent cărămiziu; teme Sistem, Luminos și Întunecat.
- Titluri serif, text sans-serif de sistem, ediția, kickerele și identificatorii în monospace.
- Plat: linii și contururi fără estompare, fără umbre și fără decor.
- Stadiul se citește din text și din formă, nu numai din nuanță.
- România marcată, niciodată clasată.
- Sursele și termenii oficiali ai Comisiei sunt text vizibil.

## Colors

Valorile din antetul YAML sunt cele din `static/buletin.css`; cheile `-dark` sunt pentru tema întunecată. În exemplele de componente, `height` înseamnă înălțimea minimă (44 px la căutare și la legătura principală de pe Acasă); selectorul de temă are 44 × 44 px exact.

### Neutre
- **Hârtie** (`paper`): fondul paginii și al panourilor.
- **Cerneală** (`ink`): textul, liniile de 2 px de deasupra registrelor, legătura principală de pe Acasă.
- **Adnotare** (`muted`): metadate, legende, rânduri de sursă.
- **Linie** (`rule`) pentru separatoare; **linie tare** (`strong-rule`) pentru conturul controalelor.
- **Tentă** (`wash`) și **tentă caldă** (`soft`): filtrele, rândul selectat, etichetele de stadiu.

### Accent
- **Accent** (`accent`): legăturile, starea deschisă a controalelor, procedurile deschise, marcajul României (inelul de pe hartă, filetul rândului ei din tabele, titlul panoului când statul ales e România), kickerele care anunță un eveniment, etichetele controalelor din antet când rolul lor o cere, punctul din logotip.
- **Cărămidă** (`brick`, cu `brick-ink`, `brick-rule`): panoul „Stadiul României” de pe fișă. `bar` este fondul barei din caseta „Situația României” de pe Acasă.

### Scala stadiilor
`not_due` folosește hârtia în ambele teme. Celelalte stadii sunt tonuri ale hârtiei pentru „fără procedură” (`due_no_action`, `case_closed`) și ale cărămizii pentru procedurile deschise (`formal_notice`, `reasoned_opinion`, `referred`, `fines`). În tema luminoasă se închid pe măsură ce procedura înaintează, în cea întunecată se deschid. Textul de pe o culoare de stadiu se alege pe stadiu, nu se calculează: `st-ink` și `st-ink-warm` (identice între ele în fiecare temă) pentru primele cinci stadii, `st-ink-light` pentru `referred` și `fines`.

### Reguli cu nume
**The One Accent Rule.** Cărămiziul înseamnă legătură, selecție, procedură deschisă, România sau panoul stadiului României. Nu se folosește decorativ, nici pe titluri.

**The Form Before Hue Rule.** Un stadiu se citește fără culoare. Eticheta poartă textul oficial al Comisiei; punctul din fața ei e gol până la punerea în întârziere și plin de la avizul motivat încolo. Pe hartă, conturul de bază are 1 px. Este întrerupt pentru „termen neîmplinit” și continuu pentru celelalte stadii. Selecția adaugă un contur interior de 2 px. Paleta de bază folosește tonuri ale hârtiei pentru stadiile fără procedură deschisă. De la punerea în întârziere la procedura de sancționare, tonurile cărămizii se închid treptat în tema luminoasă și se deschid treptat în tema întunecată. Textul accesibil al fiecărui pătrat spune stadiul. Pătratele și legendele poartă și un semn (D-027), același pe site și pe planșe: contur întrerupt la „termen neîmplinit”, umplere uniformă la „fără procedură CE deschisă”, hașură la clasare, apoi un filet care coboară odată cu procedura (sus la punerea în întârziere, la mijloc la avizul motivat, jos la sesizarea Curții) și două la procedura de sancționare. Semnul are cel puțin 3:1 față de umplere. Pe harta directivei stă într-un chenar mic sub cod, la fel pe cardurile de distribuit. O suprafață nouă care arată stadii refolosește aceste forme.

## Typography

- **Titluri:** serif (`Baskerville, Georgia, "Times New Roman", serif`), 700. Paginile interioare folosesc scara comună: `clamp(1.75rem, 3.8vw, 2.6rem)`, interlinie 1.12, spațiere -0.028em. Excepții: titlul articolului principal de pe Acasă (mărimea urmează lungimea, titlul rămâne întreg; D-004, D-011), titlul fișei unui act, titlul paginii Sancțiuni; pagina 404 păstrează lățimea moștenită, iar „Cum se actualizează” micșorează titlul când containerul e foarte îngust.
- **Text:** sans-serif de sistem, 16px, interlinie 1.55. Controalele au mărimile lor.
- **Monospace:** ediția din antetul paginilor interioare (pe Acasă, data ediției e sans, 0.82rem), kickerele, codurile CELEX și INFR, datele din „Actualizări” și din registru și cifrele din tabelele de comparație. Nu orice dată e în monospace: data articolului de pe Acasă și datele din cronologie sunt în sans.
- **Planșele PNG** (`static/infografic.css`) sunt singurele care încarcă fonturi: Inter pentru text și Libre Baskerville Bold, redenumit „Stadiu Titluri”, pentru titluri (SIL OFL 1.1), ca randarea pe Linux să arate ca pe un Mac (D-009). Logotipul este desenat în contururi, deci nu cere fontul pe site.

**The Three Voices Rule.** Serif pentru titluri, sans pentru lectură, monospace pentru ediție, kickere și identificatori. Nicio a patra familie și niciun font web pe site.

**The Tabular Rule.** `tabular-nums` se aplică global la `time` și `.num`, deci și datelor culese în sans, și oriunde cifrele se aliniază sau se compară (tabelele de comparație, numerele de cauză).

**Antetele tabelelor.** Denumirile coloanelor se scriu în sans-serif de sistem, inclusiv deasupra coloanelor numerice. Antetul unei coloane numerice se aliniază la fel ca valorile ei: la dreapta în tabelele obișnuite, pe centru în matricea tip × stadiu. În tabelele de comparație care folosesc monospace pentru valori, această familie se aplică numai celulelor numerice din corpul tabelului. Clasa `.num` asigură cifre tabulare și nu impune prin ea însăși familia de font.

## Layout

Un container de cel mult 1170 px (`min(100% - clamp(32px, 9vw, 140px), 1170px)`); la 645 px și mai puțin, marginile laterale devin 16 px.

Pragurile, pe componente:
- **820 px inclusiv:** fișele trec pe o singură coloană; comparația UE27 de pe Acasă trece din tabel în listă (D-002); meniul „Resurse” se deschide în flux în loc de ancorat.
- **645 px inclusiv:** Directive și Regulamente trec la rânduri cu etichete de câmp vizibile; pe Acasă, logotipul complet devine compact (D-006).
- Acasă mai are ajustări la 1199 și 550 px; „Cum se actualizează” folosește praguri de container.

### Acasă (D-002–D-004, D-011, D-020, D-031)
Masthead, apoi articolul principal lângă „Situația României”. Articolul principal se alege așa: o decizie a Comisiei din ziua ediției, altfel primul termen din ziua ediției sau de după, altfel cea mai recentă decizie, altfel prezentarea de rezervă. Faptul, fișa și dovada vin înaintea rezumatului la orice lățime (D-003). Până la 645 px, panoul întreg „Situația României” urmează direct după fișă și dovadă, cu cifra și legenda alăturate și cu ziua fiecărei surse sub ele; rezumatul, cu nota lui, vine după panou, sub „Rezumat · Directiva …”, iar „Ultima decizie” și „Următorul termen” stau la „Actualizări”, înaintea filelor, fără să repete evenimentul principal (D-033). Ordinea de citire și de tastatură e cea văzută, și fără script. Excepția D-004: până la 645 px, când articolul principal e o decizie cu titlul de cel mult 100 de caractere, titlul folosește toată lățimea, iar fișa și dovada stau alăturate când încap (altfel trec pe rânduri separate, inclusiv cu textul mărit). Urmează „Actualizări” (filele „Decizii recente” și „Termene apropiate”), „România în UE”, „Cum citim datele”, comparația celor 27 de state (`#h-eu`) și „Explorează datele”. Comparația are aceleași date la orice lățime și o singură prezentare la fiecare lățime: România prima, apoi statele în ordinea protocolară. În graficul mic și în nota lui, România apare prima, urmată de celelalte state în ordinea protocolară a UE. Statul ales apare o singură dată, la locul lui, cu marcaj textual; cu textul mărit pe un ecran îngust, numele și cifra trec deasupra barei (D-031).

### Fișa unei directive (D-005, D-008, D-018 B, D-021, D-034)
Titlul; până la 820 px, sub el, un reper scurt cu stadiul României și dovada. Cât termenul principal e în viitor („Termen neîmplinit”), reperul are câte un rând pentru stadiu, cu ziua registrului în legătura sursei, și pentru datele legilor naționale, fiecare cu sursa ei: adoptarea („până la”) și aplicarea („de la”), numai când directiva are exact aceste două date și fraza ei spune fără excepții de când se aplică toate legile; altfel, un singur rând, „Termen pentru legile naționale” (D-034). Apoi coloana de lectură („Ce înseamnă pentru tine”, dacă există; rezumatul, iar fără rezumat titlul oficial (sau, când titlul paginii e chiar cel oficial, mențiunea aceasta), cu sursa și cu mesajul explicit că rezumatul în limbaj simplu nu este scris încă; „Ce înseamnă pentru România”, dacă există; nota despre textele automate) și, alături sau dedesubt, panoul „Stadiul României” și faptele. Banda valabilității (numai cu termen principal), cronologia, procedurile, „România și celelalte 26 de state” (harta și panoul statului ales; „România și încă N state” sau „singurul stat în acest stadiu” apar în panoul României), tabelul pe state de citat într-un sertar (tabel sau listă, după lățime), regulamentele delegate (când există), „Distribuie” și „Surse și documente”.

### Fișa unui regulament (D-018 B, D-021)
Aceeași coloană de lectură (inclusiv, fără rezumat, titlul oficial sau mențiunea că titlul afișat e cel oficial, cu sursa și mesajul că rezumatul în limbaj simplu nu este scris încă) și același panou al stadiului. Fără banda valabilității și fără hartă: un tabel sau o listă pe state când există proceduri sau măsuri; altfel răspunsul verificării registrului sau „neverificat încă”; apoi termenele din EUR-Lex. Eticheta stadiului poate fi text simplu.

### Liste și pagini de proză
- **Directive și Regulamente:** căutare, filtre etichetate (cu „Doar actele care te privesc direct”, D-015), numărul rezultatelor, filtrele active, apoi registrul cu linii.
- **Proceduri:** procedurile României, câte una pentru fiecare cauză INFR, filtrate după stadiu și tip, cu marcajul art. 260 alin. (3) TFUE (D-023).
- **Sancțiuni** (D-022): legătura „Citează” în primul ecran, câte o fișă pentru fiecare hotărâre, cu dispozitivul înaintea cronologiei, și secțiunea de citare după fișe. În sinteză, totalul sumelor forfetare și, dacă există o penalitate în curs, rata ei apar pe rânduri distincte, cu aceeași structură. Suma forfetară se plătește o singură dată. Rata penalității are unitatea și perioada de aplicare și trimite la dispozitivul hotărârii. Pentru procedurile închise, rata rămâne în fișa hotărârii. Formula Comisiei și valorile anuale folosite la calcul sunt într-o secțiune separată, cu sursele lor. Plățile și cererile de plată documentate apar în fișa hotărârii, cu suma, data și dovada publicată.
- **Proză:** Metodologie, Pentru presă (începe cu „Ultimul pachet”), Cum se actualizează (D-010: cuprins, tabele care devin perechi rubrică–valoare când coloana se îngustează, cu praguri de container la 37 și 46 rem), Confidențialitate, 404.
- **Infografice:** galeria, fișele planșelor, cardurile de distribuit (D-009, D-016, D-017, D-026, D-027, D-028, D-029).

### Reguli cu nume
**The One Picker, One Panel Rule.** Pe o suprafață interactivă există un singur control care alege un stat și o singură suprafață care răspunde. Cele 27 de state nu se repetă într-un al doilea selector pe aceeași pagină.

**The Answer First Rule.** Unde pagina răspunde la stadiul României, răspunsul și dovada lui apar înaintea explicațiilor lungi, și pe telefon.

## Elevation & Depth

Plat. Liniile delimitează secțiunile și rândurile (1 px `rule`; 2 px `ink` deasupra unui registru); tentele disting filtrele, panourile și selecțiile. `box-shadow` și filetele se folosesc numai fără estompare, cu rol: inelul României și al selecției pe hartă, filetul rândului României, conturul unei planșe la hover și focus. Săgeata listelor de selecție e desenată din două gradiente în culoarea textului, ca să urmeze tema; nu e decor.

**The No Shadow Rule.** Fără umbre estompate sau decalate, fără străluciri, fără degradeuri decorative.

## Shapes

Dreptunghiular: panourile, câmpurile, butoanele și pătratele hărții au colțuri drepte. Marcajul de stadiu este un punct lângă etichetă; reperele benzii valabilității și ale cronologiei sunt cercuri.

Silueta caracteristică a fișei directivei este harta celor 27 de state: pătrate egale pe o grilă de 7 coloane, așezate cam acolo unde sunt statele (`TILE_MAP` în `pipeline/build.py`), fiecare de aceeași mărime. Harta servește la alegerea unui stat, așa că un stat nu se mută niciodată. Cardul de distribuit, unde nu alege nimeni, grupează statele după stadiu, cu România prima în grupa ei.

## Components

### Masthead și meniu (D-006, D-014, D-020, D-035, D-036)
Logotipul („Stadiu la zi.” în contururi Libre Baskerville Bold, literele în cerneală, punctul în accent; complet pe Acasă peste 645 px, compact în rest; semnul „S cu punct” pentru favicon și formatele mici), descriptorul „Directive și proceduri UE, stat cu stat”, ediția și selectorul de temă. Sub ele, starea actualizării, dedusă din ediție, ceasul cititorului și programul verificărilor: înainte de prima verificare, o notă cu programul; când datele zilei au ajuns, o notă sub ediție; când lipsesc, o bandă cu legătura „Cum se actualizează”. Când registrul Comisiei nu a răspuns, banda spune asta, cu ziua fiecărei surse; până la 645 px are forma scurtă și legătura „Programul verificărilor”, fără programul static, iar mesajul calculat de script rămâne (D-035). Fără script, sau când calculul programului eșuează, rămâne programul static; când ediția ori ceasul nu sunt plauzibile, poate rămâne doar data ediției. Meniul comun tuturor paginilor cuprinde, în ordine, Acasă, Directive, Regulamente, Proceduri (când pagina există), România în UE (pe Acasă, saltul la `#h-eu`) și Resurse (Sancțiuni, Infografice, Pentru presă, Metodologie). Destinația exactă are `aria-current="page"`; secțiunea părinte a unei fișe are `aria-current="true"`. Cu script, antetul ține deschis un singur panou, iar Escape îl închide și întoarce focusul la declanșator când focusul era în panou. Fără script, panourile se deschid nativ.

### Selectorul de temă (D-001)
Buton de 44 × 44 px cu pictograma temei (monitor, soare, lună) și un panou: „Temă curentă”, apoi Sistem, Luminos, Întunecat ca rânduri radio de cel puțin 44 px. „Luminos” și „Întunecat” se păstrează în browser; „Sistem” șterge alegerea. Fără script, în browserele cu `:has()`, sau fără stocare, alegerea ține cât pagina curentă.

### Eticheta stadiului
Termenul oficial al Comisiei, 0.78rem / 680: pe `wash`, cu text `ink`, fără procedură; pe `soft`, cu text `accent`, cu procedură deschisă; punctul de stadiu în față. Pe panoul cărămiziu devine text subliniat și preia cerneala panoului. Unde e legătură, trimite la glosar.

### Harta statelor și panoul statului (D-005, D-030)
Pătratele poartă codul statului, culoarea și forma stadiului; România are un inel `accent` după un spațiu în culoarea hârtiei; selecția are contur de cerneală. O decizie a Comisiei din ultimele 30 de zile privind stadiul afișat are un punct pe pătrat și eticheta „nou” în dosarul statului. Panoul statului ales arată stadiul, data, procedurile, deciziile Curții și actele notificate. Cu script, până la 760 px inclusiv, panoul se deschide ca dialog, cu Anterior/Următor; se închide cu un control propriu sau cu Escape, iar focusul revine la pătratul care l-a deschis (sau la pătratul statului curent). În dialog, „Închide” este prima comandă după titlu, pe rând propriu, vizibilă și la derulare. Vecinii trec pe rânduri separate când nu încap (D-030). Fără script, legăturile hărții duc la dosarele statelor din pagină.

### Banda valabilității (D-008)
Adoptarea (când data e disponibilă), termenul și „azi” (ziua datelor) pe o axă. Când termenul și „azi” sunt apropiate, termenul stă deasupra axei și „azi” dedesubt; în aceeași zi se unesc. Același lucru e spus și în text.

### Textele automate și nota lor (D-007, D-013, D-021)
„Ce înseamnă pentru tine” și „Ce înseamnă pentru România” sunt mereu automate; rezumatul poate fi automat sau scris ori verificat de un om. Fiecare text automat are titlul lui și marcajul „Scris automat”. Când există cel puțin un text automat, sub ele apare o singură notă: spune o dată că textele au fost verificate de cel puțin două modele AI independente și că nu au fost citite încă de un om, grupează zilele verificării și leagă sursele. Un rezumat citit de un om are mențiunea, data și sursa lui. Când „pentru tine” sau „pentru România” lipsește, secțiunea lipsește; când lipsește rezumatul, rămâne secțiunea cu titlul oficial.

### Raportarea MAE (D-012 A)
Atribuită separat de stadiul Comisiei, sub procedură. Marcajul spune când citirea a fost verificată automat; la absența procedurii dintr-un raport ulterior, spune că a fost verificată automat citirea a cel puțin uneia dintre edițiile ulterioare luate în calcul. Apare și lângă PDF, în lista surselor.

### Filtre și rezultate (D-015, D-023, D-030, D-031, D-032)
Câmpurile etichetate au cel puțin 44 px înălțime. Numai contorul anunță rezultatele. Sub „Filtre active”, fiecare buton scoate un singur filtru, inclusiv la zero rezultate. „Șterge filtrele” apare de la două filtre active (D-032). Starea filtrelor se poate distribui prin adresă. În paginile Directive și Regulamente, la revenirea dintr-o fișă, focusul ajunge pe rândul din care s-a deschis fișa când acesta poate fi identificat (din istoric sau din proveniența navigării) și e încă vizibil. În pagina Directive, stadiul implicit se poate scoate. Când stadiul ascunde potriviri, oferim trecerea la „Orice stadiu” sub căutarea cu text, inclusiv la rezultate parțiale. Fără text, o oferim doar la zero rezultate și numai dacă aduce potriviri (D-030). Cât timp apare această comandă, stadiul ales se citește lângă contor. În rest, orice stadiu restrictiv are jeton propriu (D-032). Opțiunile care arată un număr îl actualizează după celelalte filtre. Filtrul art. 260 alin. (3) se combină cu stadiul și are un marcaj textual pe rând, după regula din PRODUCT.md. În Proceduri, saltul la tabelul pe ani și întoarcerea la filtre păstrează selecția. Tabelul numără toate procedurile. Alegerea unui an ascuns șterge filtrele (D-031).

### Citarea și distribuirea (D-031)
Pe Pentru presă, Sancțiuni și fișele infograficelor: „Copiază” cu sursa, cu confirmare și cu o alternativă manuală (text selectabil, cu focus). Fișa unei directive are un buton care copiază adresa fișei, fără fragmentul statului, cu mesaj de reușită sau eșec; butonul apare când browserul expune `navigator.clipboard`, iar scrierea poate fi refuzată și după afișare. Fișa unui regulament are legături de distribuire. Pe pagina „Pentru presă”, citatul despre următorul termen și rezumatul includ legăturile EUR-Lex ale tuturor actelor din acea zi. Selecția din Registrul Stadiu la zi apare separat de sursele oficiale, cu data preluării din EUR-Lex (D-031).

### Subsolul (D-019)
Pe paginile interioare: numele, ediția, „Cum se actualizează”, apoi Metodologie, Pentru presă, Date deschise · CSV și Confidențialitate. Acasă are subsolul ei, cu sursele datelor, descărcarea CSV, „Cum se actualizează” și Confidențialitate. Pe toate, dedesubt, nota despre AI pe toată lățimea: unele texte sunt scrise cu ajutorul AI, iar ele și datele preluate automat pot avea erori; legătura duce la `metodologie/#ai`.

### Planșele PNG și cardurile de distribuit (D-009 B, D-016, D-017, D-026, D-027, D-028, D-029)
O singură temă, luminoasă: hârtie, cerneală, titluri „Stadiu Titluri”, antet de ziar cu filet de 3 px. Seria D-017: termenele din lunile următoare, „Te privesc direct”, România pe domenii, intervalele dintre etapele procedurii și previzualizările pachetului lunar și ale anului (D-016). Cardurile actelor și previzualizările au 1200 × 630; planșele au mai multe formate. Titlurile cardurilor se potrivesc la randare: încercările pe toată lățimea se opresc la 24 px, în coloană titlul poate rămâne la 20, 18 sau 16 px, iar elipsa intervine numai când nicio așezare încercată nu încape. Fișa HTML a unei planșe dă afirmația, populația, ediția, valorile și dovada; imaginea le poartă pe cele necesare când circulă singură. Pe pachet și an, cifra spune întotdeauna sfera ei, iar totalul României din registru apare alături când e disponibil și mai mare.

Convenții comune (D-026): adresa din antet duce la fișa planșei și se rupe întâi înaintea ultimului segment; licența imaginii („Imagine de Stadiu la zi · CC BY 4.0”) stă pe un rând al ei, după surse. Pe carduri, unde rândurile se iau din titlu, stă la dreapta, pe ultimul rând al surselor când încape. Cărămiziul însoțește totalul cu proceduri deschise, oriunde ar sta, iar filetele celorlalte cifre rămân neutre. Fiecare cifră spune ce numără: directive, proceduri sau acte. În bilanț, ziua ediției arată dacă luna s-a încheiat. Luna preluării registrului are valoare parțială, asterisc, subliniere și notă, inclusiv în ultima zi. Lunile anterioare au valori fără asterisc. Lunile ulterioare au doar contur întrerupt, fără cifră, chiar dacă între timp s-au încheiat (D-030). În PNG, legăturile din subsol nu sunt subliniate.

Citirea pe telefon (D-027): o planșă de 1080 px se vede la 360, deci la o treime. Mărimile minime, în px la export: afirmația 32, unitatea unei cifre 30, notele și legendele 27 (25–26 în legenda grupată și în listele dense), sursele și ziua ediției 25, adresa 24; reperele sancțiunilor (22) sunt o excepție. Cardurile și previzualizările de 1200 × 630 au mărimile lor. Legenda celor șapte stadii are două grupe, „Situații fără procedură deschisă” și „Stadii ale unei proceduri deschise”. Explicațiile scurte stau pe planșă, cele complete în fișă. Pe planșele cu număr variabil de rânduri (termenele, pachetul lunar), randarea alege cea mai mică înălțime în care încape tot (1080, 1350 sau 1620); dacă nici ultima nu ajunge, câte rânduri încap și câte linii ia fiecare nume, iar „Și încă N … în fișă” numără restul; pachetul păstrează întâi câte un rând din fiecare casetă. Pătratele nu coboară sub 18 px: planșele 1 și 3 trec atunci la totaluri. Lista domeniilor se continuă în fișă când nu încape nici pe 1620. Seria pe ani trece pe două rânduri când cifrele nu mai au loc pe bare. Micșorarea întregului conținut, cel mult cu a zecea parte, e ultima plasă; raportul rulării o spune.

Duratele, intervalele și galeria (D-028): planșa duratelor arată procedurile închise pe tranșe de 365 de zile (barele au același zero și scara celei mai pline tranșe; ultima, fără capăt, e numai text), iar alături stadiile celor deschise, sub filetul cărămiziu. Cronologia tuturor procedurilor stă numai în fișă, pe toată lățimea, cu datele ei într-un tabel dedesubt: la 3–4 px, linia poartă numai culoarea stadiului, iar semnele stau în legendă. Planșa intervalelor are o singură scară în zile, cu patru pași egali. Forma spune ce e desenat: linie cu punct plin (jumătatea din mijloc și mediana), linie întreruptă cu pătrate goale (cel mai scurt și cel mai lung, sub 10 proceduri), romb gol (un singur interval), un pătrat gol (aceeași durată peste tot). Planșa trece la 1080 × 1350 când rândurile nu încap la 1080. Galeria are trei grupe cu ordine fixă; coperta e un panou `wash` cu o singură valoare dominantă, fără logotip și fără dată, cu un desen mic numai la durate și la intervale. Cărămiziul apare doar pe numărul directivelor cu proceduri deschise.

Comparația UE27 și matricea procedurilor (D-029): două planșe despre populații diferite, spuse pe fiecare. Comparația numără, pentru fiecare stat, directivele eligibile cu cel puțin o procedură deschisă: 27 de bare cu același zero și aceeași scară, România prima (marcaj la nume, nu altă culoare a barei), apoi ordinea protocolară, cu mediana celor 27 scrisă deasupra; niciun clasament. Matricea numără toate procedurile deschise ale României din registru, după tip și stadiu: numele tipului stă pe toată lățimea, valorile sub el, fără culoare de fond după mărime, iar zerourile rămân scrise. O procedură deschisă a cărei ultimă decizie este în afara celor patru stadii are rândul ei și intră numai în totalul general. Rândurile obligatorii nu se micșorează și nu se taie: planșa trece la formatul înalt (1080 × 2700, respectiv 1080 × 1620), iar un text care iese din celula lui oprește randarea. În fișă, într-o coloană de cel mult 34rem (telefon, text mărit), matricea devine o listă pe tipuri, cu stadiile repetate; la tipar rămâne tabelul.

### Focusul
Conturul de focus de 2 px (culoarea curentă; accent pe controalele care îl cer) marchează controalele și destinațiile de salt tratate explicit, ca comparația de pe Acasă și titlurile din „Cum se actualizează”. După un clic sau o atingere, ținta nu primește contur. Saltul la conținut are ca destinație `#main`, al cărui contur e suprimat.

## Do's and Don'ts

### Do:
- **Do** marchează România cu accentul (inel pe hartă, filet în tabel) și arată alături câte state au aceeași situație.
- **Do** scrie stadiul cu termenul oficial al Comisiei și pune sursa lângă faptele citabile sau la o destinație explicită, cu măsura, populația, unitatea și ediția.
- **Do** păstrează un singur selector și un singur panou pe o suprafață interactivă.
- **Do** ține la cel puțin 44 × 44 px controalele principale: căutarea și listele de selecție (înălțime minimă), selectorul de temă (44 × 44 explicit), legătura principală de pe Acasă și cele două acțiuni ale articolului principal. Pe fișe, navigarea și legăturile din reperul scurt au cel puțin 44 × 44 px. În panoul complet, legăturile interne și externe din grupul de dovezi au cel puțin 44 × 44 px.
- **Do** verifică contrastul în ambele palete, 320–1440 px, textul la 200%, culorile forțate, mișcarea redusă, tastatura, cele trei teme și, unde se promite, lectura fără JavaScript.
- **Do** adu la zi acest fișier și `.impeccable/design.json` în același PR cu orice schimbare vizibilă nouă, aprobată ca decizie de design.

### Don't:
- **Don't** folosi accentul decorativ, nici pe titluri.
- **Don't** clasa România, nu o colora ca fiind cea mai bună sau cea mai rea și nu o face mai mare decât alte state.
- **Don't** adăuga umbre, străluciri sau degradeuri decorative și nici dungi laterale colorate pe carduri.
- **Don't** construi casete KPI deasupra unei bare de filtre, deasupra unui tabel.
- **Don't** încărca un font web pe site.
- **Don't** spune despre un act „transpus”; arată „notificat conform EUR-Lex” și stadiul Comisiei. Scrie „Comisia a decis sesizarea Curții”, nu „a ajuns la Curte”.

### Note de întreținere
- `static/buletin.css` este singura foaie de stil a paginilor (planșele infograficelor au `static/infografic.css`); sistemul anterior, `static/style.css`, și stratul care îi mapa tokenurile pe cele noi au fost scoase. Tema întunecată e scrisă de trei ori (atributul `data-theme`, preferința sistemului și alegerea fără script). Mărimile textului sunt valori literale, nu tokenuri. Unele legături secundare au 36–37 px pe desktop și 44 px numai pe ecrane tactile.
- Legăturile care se deschid în altă filă au o săgeată-text (`↗`) și un text accesibil care o spune.
