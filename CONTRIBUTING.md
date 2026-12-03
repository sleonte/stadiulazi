# Contribuții

Corecturile și codul sunt binevenite. Site-ul face afirmații de fapt pe care jurnaliștii le citează,
așa că regulile sunt stricte.

- **O sursă pentru fiecare fapt.** Fiecare situație, dată și citat are `{label, url, retrieved}`;
  construirea eșuează fără sursă. O corectură are nevoie de sursa oficială (EUR-Lex, registrul
  Comisiei privind încălcarea dreptului UE, Curtea de Justiție, Monitorul Oficial).
- **Fapte, nu opinii juridice.** Site-ul nu spune niciodată despre o directivă că este „transpus”;
  spune ce înregistrează EUR-Lex ca notificat și dă stadiul Comisiei. Vezi `docs/dezvoltare.md`, „Ce
  oprește rularea”.
- **O corectură** se deschide cu formularul „Corectură de fapt” din fila Issues: pagina, ce scrie,
  ce ar trebui să scrie, sursa oficială și ziua în care ați citit-o.
- **Textul site-ului în română**, cu termenii oficiali ai Comisiei pentru stadii.
- **Teste:** `uv sync && uv run pytest` trebuie să treacă. Adăugați un test pentru orice regulă nouă
  de citire a datelor, cu înregistrarea din sursă din care vine și data la care ați verificat-o.
- **Workflow-urile** (`.github/`) și tot ce schimbă ce se publică sunt recenzate separat și
  integrate numai de cel care întreține proiectul.
- **Problemele de securitate:** vezi `SECURITY.md`; nu deschideți un issue public.

Prin contribuție acceptați licențierea codului dumneavoastră sub EUPL-1.2 și a textului și a
datelor sub CC BY 4.0, așa cum descrie `NOTICE`.

## Recenzia

Regulile de lucru ale celui care întreține proiectul, înainte ca o schimbare să fie integrată:

- **Codul:** două recenzii independente, făcute de modele AI diferite; o constatare rămâne numai când
  recenzenții sunt de acord.
- **Designul:** o recenzie separată de design pentru schimbările vizibile pe site.
- **Textele și paginile:** un fact-check al fiecărei afirmații față de sursa ei și față de cod.
- **Aprobarea autorului:** nicio schimbare nu este integrată fără ea.

## Limba

Tot ce se scrie în proiect este în română: mesajele de commit, issue-urile, pull request-urile,
documentele, comentariile din cod, mesajele rulării, numele afișate ale joburilor și ale pașilor
din workflow-uri și câmpurile JSON din datele deschise. Numele din cod rămân în engleză:
funcțiile, variabilele, clasele, modulele, fișierele, clasele CSS, cheile YAML și cheile JSON ale
stării interne, codurile de stadiu din cod (`formal_notice`…).

Nu se traduce nimic din ce codul compară cu sursele sau cu alt cod: formulările deciziilor din
registrul Comisiei ("Reasoned opinion ex Art. 228 EC"…), tipurile de procedură, codurile notelor din
Cellar (AU TARD, ADOPTION…), frazele fixe după care se citesc hotărârile Curții, fișierele din
`tests/fixtures/`, numele workflow-urilor (`daily`, `ci`), ale artefactelor și ale grupurilor lor.
Un șir se traduce numai dacă îl citește un om și nimic nu îl compară. Textul
citat din surse (titlurile cauzelor din registru, titlurile măsurilor naționale) rămâne exact cum
este scris.

Reguli de scriere:

- mesajul de commit la imperativ, persoana a II-a singular, fără punct la capăt („Adaugă pagina
  pentru presă”);
- diacritice cu virgulă (ș, ț), nu cu sedilă (ş, ţ);
- ghilimele „ ” în proză; citatele din surse rămân exact cum sunt scrise;
- datele în format ISO (2026-11-28) în cod, în commit-uri și în titlurile automate.

Glosarul de mai jos dă echivalentul românesc al termenilor englezești din cod. Vocabularul
site-ului (`content/glossary.yaml`, pagina `metodologie/`) are întâietate.

| Engleză | Română | Notă |
|---|---|---|
| run | rulare | „rularea zilnică”, „raportul rulării” |
| build | construire | „construirea eșuează” |
| rebuild | reconstruire | |
| fails the run | oprește rularea | |
| fetch | preluare | ca „preluat la” de pe site |
| deploy | publicare | |
| state (ramura `data`) | stare | |
| snapshot | instantaneu | pl. instantanee |
| raw archive | arhiva brută | |
| check | verificare | |
| override | corectură | cum scrie metodologia |
| review, reviewer | recenzie, recenzent | |
| retry | reîncercare | |
| branch | ramură | |
| baseline (reconstruirea de control) | linie de referință | |
| baseline (în raportul schimbărilor) | punct de plecare | |
| pattern (al unei căutări) | tipar | |
| locale | localizare | „localizarea C” |
| checksum | sumă de control | |
| front matter | antet YAML | |
| engine (al unei unelte) | motor | |
| scratch (folder, proiect) | de probă | „proiecte de probă” |
| commit, push, pull request, issue, workflow, job | rămân | „commit-uri”, „issue-uri” |
| stage | stadiu | pl. stadii |
| case | procedură (cauză, pentru numărul ei) | |
| measure | măsură | |
| legal basis | temei juridic | |
| deadline | termen | pl. termene |
| directive | directivă | |
| regulation | regulament | |
| transposition date | dată de transpunere | |
| main deadline | termen principal | |
| not due | termen neîmplinit | |
| open case / closed case | procedură deschisă / închisă | |
| case number | numărul cauzei | |
| formal notice | punere în întârziere | |
| reasoned opinion | aviz motivat | |
| referral | sesizarea Curții | nu „a ajuns la Curte” |
| judgment / order (Court) | hotărâre / ordonanță | |
| the Commission's register | registrul Comisiei | |
| status (per state) | situație | „stadiu” numai pentru stage |
| tracked | urmărit | |
| weekly scan | verificarea săptămânală | |
| summary / EUR-Lex summary | rezumat / sinteză | |
| source | sursă | |
| home page | prima pagină | |
