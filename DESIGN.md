---
name: "Stadiu la zi"
description: Un buletin de avertizare pentru transpunerea directivelor UE. O hartă pe zone, un interval de valabilitate, o propoziție simplă pentru fiecare stat, România încercuită cu albastru, o sursă pentru fiecare stadiu.
colors:
  ground: "#eef1f5"
  sheet: "#ffffff"
  ink: "#121c28"
  ink-2: "#4f5b6b"
  rule: "#d6dce4"
  edge: "#7d8796"
  strip: "#121c28"
  strip-ink: "#f3f5f8"
  strip-ink-2: "#aab4c2"
  ro-blue: "#1d55a6"
  ro-wash: "#e2ebf8"
  st-not-due: "#dde4ed"
  st-due-no-action: "#e2ded6"
  st-case-closed: "#a6cdbf"
  st-formal-notice: "#f1cd5f"
  st-reasoned-opinion: "#e68f3a"
  st-referred: "#b44d2a"
  st-fines: "#8c2828"
  ground-dark: "#10151c"
  sheet-dark: "#18202a"
  ink-dark: "#e6eaf0"
  ink-2-dark: "#9ca7b6"
  rule-dark: "#2a3440"
  edge-dark: "#66717f"
  strip-dark: "#070a0e"
  strip-ink-dark: "#e6eaf0"
  strip-ink-2-dark: "#8d98a7"
  ro-blue-dark: "#8fb6ee"
  ro-wash-dark: "#1a2a40"
  st-not-due-dark: "#34404f"
  st-due-no-action-dark: "#48443d"
  st-case-closed-dark: "#3d7666"
  st-formal-notice-dark: "#c39d3a"
  st-reasoned-opinion-dark: "#c97832"
  st-referred-dark: "#b5532f"
  st-fines-dark: "#a53a3a"
typography:
  display:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "clamp(1.75rem, 3.8vw, 2.6rem)"
    fontWeight: 720
    lineHeight: 1.12
    letterSpacing: "-0.025em"
  figure:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "2rem"
    fontWeight: 720
    lineHeight: 1.1
    letterSpacing: "-0.02em"
    fontFeature: "tnum"
  headline:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "-0.015em"
  title:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 650
    lineHeight: 1.3
  lead:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "1.15rem"
    fontWeight: 400
    lineHeight: 1.55
  body:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.55
  small:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "0.9rem"
    fontWeight: 400
    lineHeight: 1.5
  caption:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "0.82rem"
    fontWeight: 400
    lineHeight: 1.45
  label:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "0.78rem"
    fontWeight: 600
    lineHeight: 1.3
rounded:
  tile: "3px"
  cell: "2px"
  sheet: "6px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "24px"
  section: "64px"
components:
  sheet:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.sheet}"
    padding: "20px 22px"
  header-strip:
    backgroundColor: "{colors.strip}"
    textColor: "{colors.strip-ink}"
    height: "52px"
  tile:
    backgroundColor: "{colors.st-due-no-action}"
    textColor: "{colors.ink}"
    rounded: "{rounded.tile}"
    size: "48px"
  tile-open-case:
    backgroundColor: "{colors.st-reasoned-opinion}"
    textColor: "{colors.ink}"
    rounded: "{rounded.tile}"
    size: "48px"
  tile-referred:
    backgroundColor: "{colors.st-referred}"
    textColor: "#ffffff"
    rounded: "{rounded.tile}"
    size: "48px"
  tile-not-due:
    backgroundColor: "{colors.st-not-due}"
    textColor: "{colors.ink}"
    rounded: "{rounded.tile}"
    size: "48px"
  square:
    backgroundColor: "{colors.st-due-no-action}"
    rounded: "{rounded.cell}"
    size: "17px"
  pill:
    backgroundColor: "{colors.st-formal-notice}"
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    rounded: "{rounded.tile}"
    padding: "1px 8px"
  button:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ro-blue}"
    rounded: "{rounded.tile}"
    padding: "5px 12px"
    height: "36px"
  button-hover:
    textColor: "{colors.ro-blue}"
  input:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.tile}"
    padding: "7px 10px"
    height: "40px"
  segmented-selected:
    backgroundColor: "{colors.ro-wash}"
    textColor: "{colors.ink}"
    height: "38px"
    padding: "6px 12px"
  token:
    backgroundColor: "{colors.ro-wash}"
    textColor: "{colors.ink}"
    rounded: "{rounded.tile}"
    padding: "2px 4px 2px 8px"
  nou-tag:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.sheet}"
    rounded: "{rounded.tile}"
    padding: "0 5px"
---

# Sistem de design: Stadiu la zi

## Overview

**Creative North Star: "Buletinul de avertizare"**

Site-ul se citește ca un buletin de serviciu public, nu ca un tablou de bord. Fiecare pagină este o hartă pe zone, un interval de valabilitate și o propoziție simplă: un fond gri rece, foi albe așezate pe el și o bandă aproape neagră sus. Nu există o culoare de marcă și nici decor. Singura culoare caldă de pe pagină este scala stadiilor, în șapte trepte, așa că orice căldură înseamnă o procedură a Comisiei. Albastrul-cerneală (#1d55a6) se folosește pentru exact două lucruri: România și legăturile.

Stadiul se citește din formă înaintea nuanței, așa că rezistă la daltonism și la tipar. O celulă plină este o procedură deschisă a Comisiei; o celulă pală înseamnă nicio procedură deschisă; un contur întrerupt este un termen care nu a trecut încă. Un punct sau o etichetă „nou” marchează o decizie a Comisiei din ultimele 30 de zile. România nu este niciodată așezată după un clasament, ci doar marcată: un inel albastru în jurul pătratului ei, abrevierea „RO” cu albastru, o tentă albastră în spatele rândului ei din tabel.

Structura este „un selector, un panou”. Pe prima pagină, banda stadiilor și cele trei zone ale ei filtrează un singur câmp de pătrate (câte unul pentru fiecare directivă). Pe pagina unei directive, o cartogramă 7x7 a celor 27 de state este selectorul, iar un singur panou arată statul ales; pe telefoane, acel panou devine o foaie pe toată înălțimea, cu anteriorul și următorul. Metodologia nu stă niciodată în fluxul unei pagini de date: locuiește în sertarele „Despre date” și, completă, pe pagina ei de proză (`metodologie/`). Tiparul respins este cel obișnuit în categorie: casete KPI deasupra unei bare de filtre, deasupra unui tabel.

**Key Characteristics:**
- Fond gri-albăstrui rece, foi albe, banda antetului în cerneală; modul luminos și cel întunecat, amândouă de prim rang.
- Stadiul este purtat atât de formă (plin / pal / întrerupt), cât și de nuanță.
- Plat: contururi și inele de 1px, fără umbre, fără bare laterale colorate.
- Pătrate cu raza de 3px; foi cu raza de 6px.
- România încercuită cu albastru peste tot, niciodată clasată.
- Un singur font de sistem, cifre tabulare oriunde se aliniază numere.
- Sursele și termenii oficiali ai Comisiei sunt text vizibil, niciodată decor.

## Colors

Un fond rece, aproape monocrom, cu o singură voce albastră și o scală caldă a stadiilor, în șapte trepte. Valorile hex de mai jos sunt normative în antetul YAML; valorile pentru modul întunecat sunt cheile `-dark`, puse pe `:root` sub `prefers-color-scheme: dark` și sub `[data-theme="dark"]`.

### Primare
- **Albastru-cerneală al României** (`ro-blue`, #1d55a6; întunecat #8fb6ee): legăturile, inelul României, starea selectată a controalelor, abrevierea „RO”, treapta curentă de pe scară. 6.6:1 pe fond.
- **Tenta României** (`ro-wash`, #e2ebf8): segmentul apăsat, jetonul unui filtru care se poate scoate, rândul României din tabel, o hotărâre care privește anume România.

### Secundare (scala stadiilor, singura culoare caldă)
- **Termen neîmplinit** (`st-not-due`, #dde4ed): termenul nu a trecut încă. Mereu împreună cu un contur întrerupt.
- **Fără procedură CE deschisă** (`st-due-no-action`, #e2ded6): termenul a trecut, nicio procedură deschisă. Un pal cald.
- **Clasarea cauzei** (`st-case-closed`, #a6cdbf): procedura Comisiei, închisă după termen.
- **Punere în întârziere** (`st-formal-notice`, #f1cd5f): „Punere în întârziere”. Text cu cerneală închisă.
- **Aviz motivat** (`st-reasoned-opinion`, #e68f3a): „Aviz motivat”. Text cu cerneală închisă.
- **Sesizarea Curții de Justiție** (`st-referred`, #b44d2a): Curtea de Justiție a fost sesizată. Text alb.
- **Procedură de sancționare (art. 260 alin. (2) TFUE)** (`st-fines`, #8c2828): stadiul sancțiunilor. Text alb.

Textul de pe o culoare de stadiu se alege pentru fiecare stadiu (`--st-ink`, `--st-ink-warm`, `--st-ink-light`), nu se calculează.

### Neutre
- **Fond** (`ground`, #eef1f5; întunecat #10151c): pagina. Și umplerea cardului deschis al directivei și a separatoarelor întrerupte „azi”.
- **Foaie** (`sheet`, #ffffff; întunecat #18202a): panourile, planșa, tabelele, câmpurile, butoanele.
- **Cerneală** (`ink`, #121c28; întunecat #e6eaf0): textul curent, contururile la hover și la selecție, porțiunea parcursă a benzii valabilității, eticheta „nou”.
- **Ardezie pentru adnotări** (`ink-2`, #4f5b6b; întunecat #9ca7b6): rândurile de metadate, legendele, etichetele. 5.9:1 pe fond.
- **Linie de separare** (`rule`, #d6dce4; întunecat #2a3440): liniile subțiri dintre rânduri, marginile foilor.
- **Contur** (`edge`, #7d8796; întunecat #66717f): conturul de 1px al fiecărei celule pale și al fiecărui control de formular; 3:1 pe fond, așa că celulele și controalele se văd fără nuanță.
- **Banda antetului** (`strip`, #121c28; întunecat #070a0e) cu `strip-ink` (#f3f5f8) și `strip-ink-2` (#aab4c2): numai bara de sus.

### Reguli cu nume
**The Only Warm Rule.** Culoarea caldă apare numai ca stadiu. Nu folosi niciodată chihlimbar, portocaliu sau roșu pentru accent, pentru avertismente în cadrul interfeței sau pentru decor; dacă e caldă, înseamnă un stadiu al Comisiei.

**The One Blue Rule.** Albastrul-cerneală înseamnă România sau o legătură. Nu este un accent pentru umplerea butoanelor, pentru titluri sau pentru pictograme dincolo de aceste înțelesuri. Butoanele-text sunt text albastru pe o foaie albă, cu contur.

**The Form Before Hue Rule.** Fiecare marcaj de stadiu trebuie să se poată citi fără culoare: plin, cu contur de 1px = procedură deschisă, pal = nicio procedură deschisă, contur întrerupt de 1px = termenul nu a trecut încă. O suprafață nouă care arată stadii trebuie să refolosească aceste trei forme.

## Typography

**Fontul titlurilor / al textului / al etichetelor:** un singur font, stiva UI a sistemului (`system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`). Pe site nu se încarcă niciun font web. Textul curent are 16px / 1.55. Imaginile de distribuit (`static/infografic.css`) sunt singura excepție: includ Inter (`static/inter.woff2`) pentru text și Libre Baskerville Bold, redenumit „Stadiu Titluri” (`static/stadiu-titluri.woff2`), pentru titluri, ambele SIL OFL 1.1, ca PNG-urile pe care rularea zilnică le randează pe Linux să arate ca cele randate pe un Mac (D-009, varianta B).

**Character:** un font de document, strâns sus (spațiere negativă între litere la mărimile mari) și simplu mai jos. Ierarhia vine din grosime (între 650 și 720 pentru accent, 400 pentru text) și din cifrele tabulare, nu dintr-o a doua familie. Numerele care se aliniază sau se compară folosesc `tabular-nums`.

### Hierarchy
CSS-ul folosește în jur de douăzeci de mărimi rem fracționare; aceasta este scara consolidată în jurul căreia se grupează. Intervalele numesc valorile găsite efectiv, nu tokenuri care să existe în foaia de stil (nu există proprietăți personalizate pentru text).
- **Titlu mare** (720, clamp(1.75rem, 3.8vw, 2.6rem), 1.12, -0.025em): numai `h1` al paginii; limitat la 22–26ch, cu rânduri echilibrate.
- **Cifră** (720, 1.6–2.2rem, 1.1, -0.02em, cifre tabulare): numărul mare din panoul unui stat (2rem), un total al sancțiunilor (2.2rem), o cifră din rândul sumelor (1.6rem). Scade la 1.7rem pe telefoane.
- **Titlu de secțiune** (700, 1.5rem, 1.2, -0.015em): `h2` al unei secțiuni.
- **Titlu** (650–700, 1.1–1.35rem): numele statului din panou (1.35rem), numerele zonelor din bandă (1.35rem), titlul care este o propoziție simplă (1.25rem, 650, max. 40ch), `h3` din cardul directivei și din detalii (1.15rem), numărul din eticheta unui rând (1.15rem), propoziția cu stadiul României de sub titlul unei directive (1.1rem, 650).
- **Paragraf introductiv** (400, 1.15rem, 1.55, max. 66ch): paragraful de sub titlul unei pagini.
- **Text** (400, 1rem, 1.55, max. 66–70ch): proza și paragrafele din panouri.
- **Text mic** (0.88–0.95rem): controalele de formular, corpul tabelelor, listele de proceduri și de măsuri, navigarea, descriptorul din antet, textul din sertare.
- **Legendă** (0.78–0.85rem): rândurile de metadate, subetichetele rândurilor, rândurile cu surse, metadatele calendarului, legenda, legenda formelor, descriptorul din antet pe telefoane (0.82rem).
- **Etichetă** (600–700, 0.7–0.8rem): etichetele câmpurilor, antetele tabelelor, codurile din bandă; insigna și titlurile blocurilor din panou sunt cu majuscule, cu spațiere de 0.04–0.08em între litere.

Datoria tipografică (consemnată, nu fixată ca regulă): banda 0.78–0.95rem are în jur de nouă trepte aproape identice (0.78, 0.8, 0.82, 0.84, 0.85, 0.88, 0.9, 0.92, 0.93, 0.95), iar banda titlurilor are cinci (1.05, 1.1, 1.15, 1.25, 1.35). O trecere viitoare ar trebui să le strângă în cele nouă trepte numite mai sus și să introducă proprietăți personalizate reale; până atunci, o lucrare nouă ar trebui să aleagă o valoare deja prezentă în grupa cea mai apropiată, nu una nouă.

### Reguli cu nume
**The One Face Rule.** O singură familie de sistem. Accentul vine din grosime și mărime, niciodată dintr-un al doilea font.

**The Tabular Rule.** Datele, numerele, numerele cauzelor și termenele se culeg cu cifre tabulare, ca să se alinieze coloanele și rândurile.

## Layout

Conținutul stă într-un `.wrap` centrat de 1080px pe fiecare pagină, cu margini laterale de 16px, pe fond. Secțiunile sunt despărțite de un spațiu de 64px (52px sub 600px). Spațierea nu este definită prin tokenuri; ritmul folosit peste tot este 4, 6, 8, 10, 12, 14, 16, 20, 24 și 28px, cu spații mai mari, de la 32 la 56px, între blocurile așezate unul lângă altul.

Structura, pe pagini:
- **Prima pagină:** banda antetului, răspunsul în `h1` și paragraful introductiv, apoi o foaie albă, „planșa”, care ține zonele, banda stadiilor (filtrul), o bară de unelte și rânduri cu câte un pătrat de 17px pentru fiecare directivă, cu un card al directivei care se deschide în pagină sub rândul pe care s-a dat clic; apoi următoarele termene, lângă harta celor 27 de state.
- **Directivă:** titlul, stadiul României într-o propoziție, cu câte state au același stadiu, paragraful introductiv, banda valabilității (semnarea, termenul, azi), apoi un „atlas” pe două coloane: cartograma 7x7 și legenda stadiilor la stânga (fixate la derulare), un singur panou al statului la dreapta. Propoziția cu stadiul vine înaintea paragrafului introductiv, ca pe telefon răspunsul să fie aproape de sus (pe pagina Directivei 2023/2225, la 375px lățime: la 219px de sus, unde înainte era la 1050px; alte titluri și rezumate schimbă ambele cifre); se spune o singură dată acolo și nu din nou deasupra atlasului.
- **Registru:** o bară de căutare fixată la derulare, deasupra unui tabel cu toate directivele; fiecare rând poartă cele 27 de state ca o bandă de pătrate.
- **Sancțiuni:** câte o fișă pentru fiecare cauză de la Curte, fiecare cu linia ei de calendar, cu date.
- **Presă:** o pagină de proză, ca metodologia: cifrele pe care le arată celelalte pagini, ca o listă de propoziții de citat despărțite prin linii (rândul sursei sub fiecare, un buton de copiere alături), aceleași propoziții ca o singură foaie albă de lipit, apoi cum se citează și descărcările.

Grilele care contează: cartograma este o grilă fixă de 7 coloane, cu pătrate de 46–50px și un spațiu de 4px între ele (40–41px sub 420px); banda din Registru are 1 + spațiu + 26 de coloane de pătrate. Punctele de întrerupere observate: 1080 (căutarea și tabelele din Registru se strâng), 920 (tabelul din Registru devine carduri), 900 (tabelul procedurilor devine carduri), 860 (atlasul și harta statelor se așază una sub alta, partea laterală nu mai e fixată la derulare; legăturile din antet devin un singur rând care se derulează pe orizontală), 760 (telefon: filtrele se așază unul sub altul, panoul statului devine o foaie), 600 (text și spații interioare mai strânse; titlul din antet se rupe pe rânduri lângă insignă și comutator), 420 (pătrate mai mici).

### Reguli cu nume
**The One Picker, One Panel Rule.** O pagină are un singur control care selectează și o singură suprafață care răspunde. Nu repeta aceleași șapte stadii sau aceleași 27 de state într-un al doilea loc pe aceeași pagină.

## Elevation & Depth

Plat. Adâncimea este tonală: fondul, apoi foaia albă, apoi din nou fondul pentru un card inclus (cardul deschis al directivei este o inserție în culoarea fondului pe o planșă albă). Separarea este o linie de 1px sau un contur de 1px. Nu există umbre și nici estompare; bara de căutare fixată și caseta de indicație sunt separate printr-o margine, nu printr-o umbră.

`box-shadow` se folosește în acest sistem numai ca mijloc de contur fără estompare: un contur interior de 1px pe celule, un spațiu de 2px în culoarea fondului plus un inel albastru de 2px pentru România, un contur interior în cerneală la hover și la selecție și o bară albastră interioară de 3px sub segmentul apăsat. Sunt margini sub alt nume.

### Reguli cu nume
**The No Shadow Rule.** Nu adăuga niciodată o umbră estompată sau decalată. Dacă ceva trebuie să iasă în relief, dă-i un contur de 1px și o umplere de foaie.

**The Ring Rule.** Accentul pe o celulă este un inel (albastru pentru România, cerneală pentru hover sau selecție) desenat în afara unui spațiu de 2px în culoarea fondului, nu o strălucire sau o schimbare de umplere.

## Shapes

Pătrat și discret. Pătratele hărții, celulele, etichetele, butoanele și câmpurile au raza de 3px; pătratele mici, de 12–17px, și segmentele barelor, 2px; foile, panourile, planșa și cardurile, 6px; punctele (semnul „nou”, marcajele valabilității și ale scării) sunt cercuri. Marginile au 1px (`rule` pentru structură, `edge` pentru ce trebuie să se vadă); linia întreruptă de 1px în `edge` este rezervată pentru „termenul nu a trecut încă” și „azi”. Liniile de deasupra sumelor și zonelor au 2px, în cerneală. Fără dungi laterale colorate pe carduri.

Silueta caracteristică este cartograma: 27 de pătrate egale pe o grilă 7x7, așezate cam acolo unde sunt statele (`TILE_MAP` în `pipeline/build.py`), fiecare stat de aceeași mărime, așa că niciun stat nu pare mai mare. Cartograma servește la alegerea unui stat, așa că un stat nu se mută niciodată. Cardul de distribuit al fiecărei directive, unde nu alege nimeni, grupează în schimb cele 27 după stadiu (un rând pentru fiecare stadiu prezent, numărul și eticheta la stânga, România prima în grupa ei), așa că se citește dintr-o privire „România și încă N state”.

## Components

### Banda antetului
- Bară aproape neagră, de minimum 52px, numele site-ului („Stadiu la zi”) cu grosimea 650, lângă el descriptorul „Directive și proceduri UE, stat cu stat” în `strip-ink-2`, la 0.92rem, apoi o insignă mică „Prototip”, cu contur și majuscule, o navigare cu opt legături (Unde este România, Registrul, Proceduri, Regulamente, Sancțiuni, Infografice, Presă, Metodologie) în `strip-ink-2`. La hover textul se luminează și se adaugă o tentă de 10%; pagina curentă primește o subliniere interioară de 2px în `strip-ink`.
- Legăturile stau mereu pe rândul lor, sub numele site-ului. Până la 860px rândul nu se rupe: se derulează pe orizontală când legăturile nu încap (de la circa 800–840px în jos, după fontul sistemului) și merge până la marginea din dreapta a ecranului; acolo legăturile au circa 37px înălțime. Până la 600px descriptorul trece, la 0.82rem, pe rândul lui, sub nume și insignă: cele două rânduri țin aproape cât comutatorul de lângă ele (36.4px față de 36px), deci cu scriptul pornit înălțimea benzii rămâne aproape aceeași, iar fără script, când comutatorul lipsește, blocul rămâne tot pe două rânduri. Pe ecrane mai late descriptorul stă pe rândul numelui și, dacă nu încape, i se rupe textul, fără să se mute insigna sau comutatorul. Pe un telefon de 375px banda a măsurat 85px (89px cu titlul de lucru de dinainte, care se rupea pe două rânduri), față de 201px când șapte legături se rupeau pe trei rânduri (Chromium, fontul de sistem al unui Mac, cu scriptul pornit).
- O săgeată la fiecare capăt al rândului (`←`, `→`: aceleași săgeți-text ca la anteriorul și următorul din panoul statului, în `strip-ink-2` pe culoarea benzii) apare cât timp sunt legături ascunse în partea aceea. O legătură tăiată de marginea ecranului nu este un semn suficient: la unele lățimi marginea cade între două legături (măsurat cu fontul de sistem al unui Mac: la 320, 414 și 428px nu se vede nimic din textul legăturii următoare). Săgețile le desenează o animație condusă de derulare, fără script; un browser care nu are așa ceva nu arată niciuna. Unde browserul suportă `scroll-initial-target`, rândul pornește cu legătura paginii curente la vedere (la mijloc în Chromium, care o așază și după `scroll-snap-align` al legăturii, când rândul se poate mișca atât de mult), în rest de la prima legătură. Fără bară de derulare unde indicatorul principal este grosier (atingere), una subțire unde este fin (mouse).
- Așezarea este numai CSS. `static/js.js` adaugă un singur lucru: o legătură care primește focusul tastaturii când este parțial ascunsă este adusă întreagă la vedere (Chromium o lasă tăiată).
- Limită cunoscută: într-un browser fără animații conduse de derulare (`animation-timeline: scroll()`) nu există săgeți, iar la asemenea lățimi nimic de pe un ecran tactil nu arată că rândul continuă (un mouse primește totuși bara subțire de derulare).

### Pătratul hărții (cartograma)
- Un pătrat de 46–50px, cu codul statului (700, 0.8rem) în centru, eventual cu un număr și o mini-bară de 4px cu stadiile acelui stat. Umplerea este culoarea stadiului; culoarea textului depinde de stadiu.
- Forma: plin, cu contur interior de 1px = procedură deschisă; pal = niciuna; contur întrerupt de 1px la `not_due`.
- România: un spațiu de 2px în culoarea fondului, apoi un inel `ro-blue` de 2px, mereu, plus o abreviere albastră unde pătratul are una.
- Hover: contur interior de 2px în cerneală. Selectat (`aria-current` sau `aria-pressed`): contur interior de 2px în cerneală plus un inel exterior de 2px în cerneală. Un punct de 6px în cerneală, sus în dreapta, marchează o decizie din ultimele 30 de zile (`.new`). Pătratele estompate scad la opacitatea 0.2 (0.28 în modul întunecat). Varianta `is-small` are 15px și nu are text.

### Pătratul directivei (câte unul pentru fiecare directivă)
- Pătrat de 17px (16px pe telefoane), raza de 2px, aceleași reguli de umplere și de formă ca la pătratele hărții; hover-ul, focusul tastaturii și cardul deschis arată un contur albastru de 2px. Un punct de 5px în centru marchează o decizie recentă. O animație FLIP mută pătratele când se schimbă filtrul.

### Banda stadiilor și zonele
- Trei zone cu nume (fiecare cu o linie de sus de 2px în cerneală, un număr de 1.35rem, o etichetă) stau deasupra unei bare flex cu câte un segment pentru fiecare stadiu (30px înălțime, 26px pe telefoane). Zonele și segmentele sunt comutatoare `aria-pressed` care filtrează pătratele; zona apăsată devine albastră, segmentele neapăsate se estompează. Legenda formelor de sub ea repetă numai cele trei forme și punctul „nou”.

### Eticheta stadiului
- Termenul oficial al Comisiei pe culoarea stadiului său: raza de 3px, spațiu interior de 1px 8px, 0.84rem / 600, cu un contur interior de 1px în tentă de cerneală. Trimite la intrarea din glosar (la hover conturul devine cerneală).

### Butoane și controale
- Buton: foaie albă, `edge` de 1px, raza de 3px, text albastru 600, 36px înălțime; la hover marginea devine albastră. Nu există un buton principal plin.
- Căutare și listă de selecție: 40px, alb, `edge` de 1px; la hover marginea devine cerneală; textul-indiciu în `ink-2`.
- Control segmentat: o singură bandă cu linii, din butoane radio sau comutatoare, 38px; cel selectat este `ro-wash`, cu o bară albastră interioară de 3px dedesubt. Numerele urmează în `ink-2`, cu cifre tabulare.
- Jetonul unui filtru: o plăcuță `ro-wash` cu un buton albastru de închidere.
- Focus: contur albastru de 2px, la 2px distanță, peste tot (cerneală pe banda antetului).

### Panoul statului și scara
- O foaie albă cu raza de 6px (cu margine în tentă albastră pentru România): numele, anteriorul și următorul, eticheta stadiului și data ei, un titlu de o propoziție, apoi blocuri despărțite prin linii (procedurile cu pașii lor datați, deciziile Curții, actele notificate) și o scară în patru trepte a stadiilor Comisiei, cu cea curentă ca un punct albastru mare. Pe telefoane: panoul este o foaie fixă pe toată înălțimea, peste pagină, cu un control de închidere; Escape îl închide.

### Sertare
- `details` nativ: titlul sertarului albastru, 600, rânduri despărțite prin linii (`.drawers`) sau în text, care țin metodologia („Despre date”). Pe o pagină de date metodologia nu apare niciodată în afara unui sertar; pagina de metodologie (`metodologie/`), pagina pentru presă (`presa/`) și pagina pentru adrese inexistente (`404.html`) sunt paginile de proză: paragrafe și liste la lățimea de citit; pe prima dintre ele, sursele și cele șapte stadii (cu etichetele lor) ca liste de definiții despărțite prin linii.

### Rândul cu un fapt (pagina Pentru presă)
- O propoziție de citat la 1.05rem, rândul sursei sub ea (Legendă: sursele oficiale, cu ziua în care a fost preluată fiecare, apoi pagina site-ului care arată cifra în întregime) și un buton-text „Copiază” la dreapta; rândurile sunt despărțite prin linii de 1px. Sub 600px butonul coboară sub rândul sursei. Butonul este ascuns până când îl arată scriptul și copiază textul pregătit la construire: propoziția, apoi sursa și ziua. Aceleași propoziții se repetă o dată, ca o singură foaie albă de lipit („Rezumat de copiat”); pagina nu dă nicio cifră pe care să nu o arate altă pagină, cu excepția numărului de directive „la fel” al căror termen nu a trecut încă.

### Linia calendarului
- Dată | punct | eveniment, legate printr-o linie de 2px care devine întreruptă după azi. Termenul este un rând mai apăsat (linie de sus de 2px în cerneală, punct plin de 15px, întrerupt cât timp termenul nu a trecut încă); pașii Comisiei folosesc marcaje pătrate în culoarea stadiului; actele României sunt puncte albastre.

### Tabelul din Registru
- Antet și bară de căutare fixate la derulare; fiecare rând: numele și numărul directivei, eticheta stadiului României și tipul procedurii, termenul cu timpul rămas sau scurs și o bandă de 27 de pătrate, cu România încercuită. Sub 920px fiecare rând devine un card cu margine.

### Marcajul „nou”
- Etichetă în culoarea cernelii (umplere `ink`, text `sheet`, raza de 3px, 0.78rem / 700) sau un punct pe pătratele hărții și pe ale directivelor: o decizie a Comisiei din ultimele 30 de zile.

## Do's and Don'ts

### Do:
- **Do** marchează România cu inelul albastru (`0 0 0 2px ground, 0 0 0 4px ro-blue` pe pătratele hărții) sau cu text/tentă albastră și arată alături „România și încă N state”.
- **Do** codifică stadiul atât prin formă, cât și prin culoare: plin, cu contur = procedură deschisă, pal = niciuna, întrerupt = termenul nu a trecut încă.
- **Do** folosește ca text al etichetei termenii oficiali ai Comisiei pentru stadii și păstrează o legătură spre sursă la fiecare stadiu.
- **Do** păstrează un singur selector și un singur panou pe pagină; pune metodologia într-un sertar „Despre date” (textul complet este pagina de metodologie).
- **Do** folosește raza de 3px pentru pătratele hărții, etichete și controale și 6px pentru foi; desparte cu linii și contururi de 1px.
- **Do** folosește cifre tabulare pentru fiecare dată, număr și număr de cauză.
- **Do** respectă `prefers-reduced-motion`: tranzițiile sunt opacity 0.2s și box-shadow 0.12s, iar alunecarea FLIP a pătratelor (0.45s, cubic-bezier(0.16, 1, 0.3, 1)) apare numai când mișcarea este permisă.
- **Do** păstrează țintele de atingere la 36px sau mai mult pentru controale și la 40px pentru câmpuri.

### Don't:
- **Don't** folosi culoare caldă pentru ceva care nu este un stadiu.
- **Don't** clasa România, nu o colora ca fiind cea mai bună sau cea mai rea și nu o face mai mare decât alte state.
- **Don't** adăuga umbre, străluciri, estompări, degradeuri sau dungi laterale colorate.
- **Don't** repeta cele șapte stadii sau cele 27 de state într-un al doilea control pe aceeași pagină.
- **Don't** construi casete KPI deasupra unei bare de filtre, deasupra unui tabel.
- **Don't** introduce pe site un al doilea font sau un font web (Inter și „Stadiu Titluri”, incluse în imaginile de distribuit, sunt singura excepție).
- **Don't** spune despre o directivă „transpus”; arată „notificat conform EUR-Lex” și stadiul Comisiei.

### Datorii și defecte pe care le poartă construirea (nefixate ca reguli)
- Mărimile textului sunt valori rem literale, cu în jur de nouă trepte aproape identice; nu există proprietăți personalizate pentru text.
- Modul întunecat este scris de două ori (blocul media-query și `[data-theme="dark"]`). Comutatorul din antet (`#theme`, `static/js.js`) setează `data-theme` când alegerea cititorului diferă de cea a sistemului; altfel decide sistemul.
- Legăturile externe adaugă o săgeată-text (`↗`) prin `::after`; este un semn moștenit, nu un sistem de pictograme de extins.
- `.sp-block > h4` și `.badge` sunt etichete mici, cu majuscule și spațiere între litere, apropiate de tiparul „eyebrow”; sunt moștenite, nu o regulă pentru suprafețe noi.
- `.stage-key` fixează în cod lățimea cartogramei (`7 * 48px + 6 * 4px`), iar mai multe reguli au fost adăugate după blocurile responsive, la sfârșitul foii de stil.
- Spațierea și razele (în afară de 3px / 6px) nu sunt tokenuri.
