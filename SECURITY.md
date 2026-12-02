# Securitate

## Raportarea unei vulnerabilități

Vă rugăm să raportați problemele de securitate în privat, din fila **Security** a acestui repo ("Report a
vulnerability"), nu într-un issue public. Veți primi un răspuns în cel mult 7 zile.

Ce acoperă:

- pipeline-ul (`pipeline/`): orice permite ca niște date de la surse, făcute anume, să ruleze cod, să scrie în afara
  proiectului sau să pună pe site marcaj ori legături controlate de un atacator;
- site-ul generat (`templates/`, `static/`, `site/_headers`): XSS, injectare de conținut, lipsuri în antete;
- workflow-urile GitHub Actions (`.github/`): orice expune un secret, permite unui pull request să ajungă
  la jobul de publicare sau permite altcuiva decât celui care întreține proiectul să facă push pe `main` sau pe `data`.

Nu sunt probleme de securitate: o situație, o dată sau un citat greșit pe site. Acestea sunt corecturi de fapt; deschideți
un issue cu formularul „Corectură de fapt”, cu sursa oficială care arată valoarea corectă.

## Cum este protejat proiectul

- Fără conturi, fără formulare, fără date personale stocate, fără scripturi de la terți pe site. Paginile sunt
  servite cu o politică Content-Security-Policy strictă (`pipeline/build.py`, `HEADERS`).
- Șabloanele escapează toate datele; legăturile trebuie să fie `http(s)` (pydantic `HttpUrl`); blocul de date al primei
  pagini escapează `<`, `>` și `&`. Datele de contact găsite în înregistrările surselor nu sunt publicate
  (`pipeline/cellar.py`, `redact_contact_data`).
- Workflow-uri: acțiuni fixate prin SHA-ul commit-ului, un token numai pentru citire în mod implicit, datele de acces la
  Cloudflare folosite numai de joburile de publicare și de arhivare și numai pe `main` (deocamdată secrete ale repo-ului;
  de la publicarea repo-ului încolo, un mediu `production` limitat la `main`, cu reguli de ramură pe `main` și
  `data`), fără `pull_request_target`, verificate cu zizmor la fiecare schimbare. Pull request-urile din
  fork-uri au nevoie de aprobarea celui care întreține proiectul înainte să ruleze CI.
- Dependențele sunt fixate (`uv.lock`, instalate cu `uv sync --locked`) și actualizate prin
  pull request-uri Dependabot.
