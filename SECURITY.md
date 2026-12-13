# Securitate

## Raportarea unei vulnerabilități

Vă rugăm să raportați problemele de securitate în privat, din fila **Security** a acestui repo („Report a
vulnerability”), nu într-un issue public. Puteți scrie în română sau în engleză. Veți primi un răspuns în cel
mult 7 zile. Adresa formularului de raportare este și în
`https://stadiulazi.ro/.well-known/security.txt`.

Sunt acoperite ramurile `main` și `data`, dispecerul din `worker/` și site-ul publicat la stadiulazi.ro; nu
există alte versiuni întreținute.

Ce acoperă:

- pipeline-ul (`pipeline/`): orice permite ca niște date de la surse, făcute anume, să ruleze cod, să scrie în afara
  proiectului sau să pună pe site marcaj ori legături controlate de un atacator;
- site-ul generat (`templates/`, `static/`, `site/_headers`) și funcția Pages care dă varianta Markdown a paginilor
  (`templates/_worker.mjs`): XSS, injectare de conținut, lipsuri în antete;
- dispecerul care pornește rularea zilnică (`worker/`, Worker-ul Cloudflare `declansator-zilnic`): orice permite
  altcuiva să pornească, să oprească sau să schimbe rulările;
- workflow-urile GitHub Actions (`.github/`): orice expune un secret, permite unui pull request să ajungă
  la jobul de publicare sau permite altcuiva decât celui care întreține proiectul să facă push pe `main` sau pe `data`.

Nu sunt probleme de securitate: o situație, o dată sau un citat greșit pe site. Acestea sunt corecturi de fapt;
deschideți un issue cu formularul „Corectură de fapt” sau scrieți la contact@stadiulazi.ro, cu sursa oficială
care arată valoarea corectă.

## Cum este protejat proiectul

- Site-ul nu are conturi, formulare de contact, cookie-uri proprii sau scripturi de la terți. Ce date
  personale primesc găzduirea și adresa de contact și cât le păstrează:
  [stadiulazi.ro/confidentialitate/](https://stadiulazi.ro/confidentialitate/). Paginile sunt servite cu o
  politică Content-Security-Policy strictă (`pipeline/build.py`, `HEADERS`).
- Șabloanele escapează toate datele; legăturile spre surse trebuie să fie `http(s)` (Pydantic `HttpUrl`);
  blocul de date al primei pagini escapează `<`, `>` și `&`. Din titlurile măsurilor naționale din EUR-Lex se
  scot fișele de contact și adresele de e-mail pe care le recunoaște `pipeline/cellar.py` (`redact_contact_data`).
- Workflow-uri: acțiuni fixate prin SHA-ul commit-ului, fără `pull_request_target`, verificate cu zizmor la fiecare
  schimbare; numai joburile de publicare de pe `main` pot publica. Pull request-urile din fork-uri au nevoie de
  aprobarea celui care întreține proiectul înainte să ruleze CI.
- Dependențele sunt fixate (`uv.lock`, instalate cu `uv sync --locked`) și actualizate prin
  pull request-uri Dependabot.
- CI-ul rulează la fiecare pull request regulile de securitate ale lui Ruff (`S`), pip-audit pe dependențele din
  `uv.lock`, gitleaks pe tot istoricul ramurii și verificarea listei fișierelor publice
  (`scripts/check_public.sh`); GitHub scanează secretele și poate bloca push-urile cu secrete pe care le recunoaște.
- Rularea zilnică nu cheamă niciun model AI. Rundele care scriu texte cu modele AI sunt pornite de mână de pe
  calculatorul celui care întreține proiectul (modelele rulează la furnizorii lor), iar textele ajung pe site
  printr-un pull request recenzat, ca text escapat de șabloane.
