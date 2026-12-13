# Contribuții

Corecturile și codul sunt binevenite. Site-ul face afirmații de fapt pe care jurnaliștii le citează,
așa că regulile sunt stricte.

- **O sursă pentru fiecare fapt.** Fiecare situație, dată și citat are `{label, url, retrieved}`;
  construirea eșuează fără sursă. O corectură are nevoie de sursa oficială (EUR-Lex, registrul
  Comisiei privind încălcarea dreptului UE, Curtea de Justiție, Monitorul Oficial prin Portalul
  legislativ, rapoartele MAE).
- **Fapte, nu opinii juridice.** Site-ul nu spune niciodată despre o directivă că este „transpusă”;
  spune ce înregistrează EUR-Lex ca notificat și dă stadiul Comisiei. Vezi `docs/dezvoltare.md`, „Ce
  oprește rularea”.
- **O corectură** se deschide cu formularul „Corectură de fapt” din fila Issues: pagina, ce scrie,
  ce ar trebui să scrie, sursa oficială și ziua în care ați citit-o. Fără cont GitHub, aceleași
  informații se trimit la contact@stadiulazi.ro.
- **Textul site-ului în română**, cu termenii oficiali ai Comisiei pentru stadii.
- **Verificări:** înainte de un pull request trebuie să treacă verificările pe care CI le rulează pe
  cod (`.github/workflows/ci.yml`):

  ```sh
  uv sync --locked
  uv run playwright install --with-deps chromium   # pe Linux, --with-deps cere drepturi de administrator
  uv run pytest
  uv run ruff check .
  node --test worker/test/dispecer.test.mjs worker/test/pagini.test.mjs tests/stare.test.mjs
  scripts/check_public.sh
  ```

  CI mai rulează zizmor pe workflow-uri, pip-audit pe dependențe și gitleaks pe istoricul ramurii,
  iar un pull request care schimbă șabloanele, pipeline-ul sau conținutul primește și o construire
  de probă a site-ului (`publica.yml`, fără publicare).

  Adăugați un test pentru orice regulă nouă
  de citire a datelor, cu înregistrarea din sursă din care vine și data la care ați verificat-o.
- **Ramura** se numește `tip/descriere-scurta`, cu tipul `fix`, `continut`, `text`, `redesign`, `ci`
  sau `docs` și descrierea în română, fără diacritice (`fix/data-termenului`). Excepție: ramurile
  `rezumate/<zi>` (și `rezumate/<zi>-2`…), făcute de `scripts/rezumate_local.sh`, și cele ale lui
  Dependabot. Un pull request are o singură schimbare și se integrează prin squash în `main`.
- **Textele scrise cu modele AI** (rezumatele din `content/summaries.yaml` și
  `content/regulation_summaries.yaml` fără `reviewed: om`, `content/personal.yaml`,
  `content/romania.yaml`) și încadrarea din `content/cetateni.yaml` nu se rescriu de mână în pull
  request-uri: o greșeală se semnalează cu formularul „Corectură de fapt” sau la contact@stadiulazi.ro,
  iar textul se reface și se verifică din nou.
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
- **Textele și paginile:** verificarea fiecărei afirmații față de sursa ei și față de cod.
- **Textele scrise cu modele AI** (rezumate, „Ce înseamnă pentru tine”, „Ce înseamnă pentru
  România”): un model scrie din sursele oficiale și din datele site-ului, cel puțin două alte modele
  verifică independent fiecare afirmație și intră numai ce aprobă toate. Modelele folosite azi: pagina
  [Metodologie](https://stadiulazi.ro/metodologie/#ai) și `pipeline/prompts/agenti.toml`.
- **Aprobarea autorului:** nicio schimbare nu este integrată fără ea.

## Limba

Tot ce se scrie în proiect este în română: mesajele de commit, issue-urile, pull request-urile,
documentele, comentariile din cod, mesajele rulării, numele afișate ale joburilor și ale pașilor
din workflow-uri și câmpurile JSON din datele deschise. Numele din cod rămân în engleză:
funcțiile, variabilele, clasele, modulele, fișierele, clasele CSS, cheile YAML și cheile JSON ale
stării interne, codurile de stadiu din cod (`formal_notice`…).

Nu se traduce nimic din ce codul compară cu sursele sau cu alt cod: formulările deciziilor din
registrul Comisiei („Reasoned opinion ex Art. 228 EC”…), tipurile de procedură, codurile notelor din
Cellar (AU TARD, ADOPTION…), frazele fixe după care se citesc hotărârile Curții, fișierele din
`tests/fixtures/`, numele workflow-urilor (`daily`, `ci`), ale artefactelor și ale grupurilor lor.
Un șir se traduce numai dacă îl citește un om și nimic nu îl compară. Textul
citat din surse (titlurile cauzelor din registru, titlurile măsurilor naționale) rămâne exact cum
este scris; din titlurile măsurilor se scot numai datele de contact (vezi `SECURITY.md`).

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
