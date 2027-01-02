# Ce acoperă site-ul

Regulile după care un act intră în site și cum este arătat. Pagina Metodologie a site-ului le spune în proză,
pentru cititori; aici sunt cu numele din cod, pentru cine lucrează la pipeline.

## Directivele urmărite

- **Printr-un termen.** Fiecare directivă cu un termen de adoptare a legilor naționale (sau cu o dată de
  transpunere fără tip) între 2024-01-01 și 31 decembrie al celui de-al cincilea an de după data rulării. Datele
  pe care EUR-Lex le marchează doar ca date de aplicare nu contează.
- **Termenul principal** al unei directive este termenul ei general, așa că una cu termenul înainte de 2024
  rămâne urmărită printr-o dată ulterioară, pentru o parte din ea (`content/directives.yaml` stabilește termenul
  general și dă etichete datelor parțiale).
- **Printr-o procedură deschisă.** Orice directivă mai veche, cât timp Comisia are deschisă pentru ea o
  procedură de orice tip, găsită prin verificarea săptămânală a registrului pentru fiecare directivă din Cellar.
- **Fără dată de transpunere în Cellar.** O directivă pentru care Cellar nu înregistrează nicio dată de
  transpunere (codificări precum 2009/147, reformări precum 2008/106, unele directive mai vechi) este urmărită
  la fel.

## Directivele fără termen principal

- Dacă Cellar trece termenul de transpunere numai printre datele de tip „deadline” (2002/49), acea dată este
  termenul principal, dar numai când Cellar o marchează „cel târziu” și alineatul citat însuși (nu un articol
  la care trimite mai departe, nici articolul lui în locul unui alineat care lipsește) scrie exact acea dată
  în fraza care cere legile naționale necesare pentru conformarea cu întreaga directivă
  (`run.deadline_field_transposition`, `texts.TRANSPOSITION_SENTENCE`: niciun articol, alineat sau anexă numit
  înainte de "prezentei directive"). 2001/42 nu îndeplinește condiția (Cellar: 20.07.2004, textul: 21 iulie
  2004).
- Altfel, directiva nu are termen principal și este arătată ca un regulament: fără termen, stadiul unui stat
  este cel al celei mai avansate proceduri deschise a lui, procedurile închise sunt doar istoric și nu există
  „Termen neîmplinit”.
- Când singura înregistrare de transpunere din Cellar are drept dată valoarea fictivă 1001-01-01 (2019/997,
  art. 19 alin. (1): 24 de luni după un act ulterior), pagina spune că EUR-Lex nu înregistrează nicio dată
  calendaristică și citează alineatul pe care îl indică EUR-Lex (`Directive.undated_reference`).
- Comparația celor 27 de pe prima pagină numără directivele fără termen principal împreună cu cele cu termenul
  trecut și spune câte sunt.

## Regulamentele delegate

Pagina fiecărei directive listează și regulamentele delegate ale Comisiei întemeiate pe ea (relația „based on”
din Cellar), cu procedurile lor, când aceeași verificare săptămânală, care întreabă despre fiecare regulament
delegat din Cellar, găsește una deschisă. Aceste proceduri nu stabilesc niciodată un stadiu.

## Regulamentele

- Au paginile lor (`regulament/<celex>/`, listate pe `regulamente/`): orice regulament pentru care verificarea
  săptămânală (care întreabă și despre fiecare regulament în vigoare) găsește o procedură deschisă, orice
  regulament cu măsuri naționale notificate în Cellar și orice regulament în vigoare cu un termen Cellar în
  perioada urmărită.
- Stadiul unui stat la un regulament este cel al celei mai avansate proceduri deschise a lui; procedurile
  închise sunt istoric; măsurile sunt detaliu.
- Pentru regulamentele urmărite numai printr-un termen, registrul nu este preluat zilnic: pagina dă răspunsul
  verificării săptămânale și trimite la registru.
- Textele regulamentelor sunt preluate o singură dată, cel mult 100 la o rulare, pentru fraza care stabilește
  fiecare termen. Un text pe care Cellar nu îl are deloc este înregistrat în `data/raw/texts/unavailable.json`
  și cerut din nou după 30 de zile.
- Paginile regulamentelor au un card de distribuit și date deschise (`date/regulamente/`,
  `date/regulamente.csv`, `date/regulamente-termene.csv`).

## Procedurile împotriva României

Toate procedurile pe care registrul Comisiei le listează împotriva României, oricare ar fi actul în cauză (o
directivă, un regulament, un articol din tratate), sunt pe o singură pagină (`proceduri/`), cele mai noi
primele, după data primei decizii. Fiecare are legătura spre pagina de directivă sau de regulament care o
arată, acolo unde există una (după numărul cauzei, niciodată după titlu), și numărul de proceduri deschise pe
care îl are fiecare dintre cele 27 de state în aceeași zi.

## Paginile

Prima pagină citește registrul ca pe o imagine: banda stadiilor României, care filtrează câte un pătrat pentru
fiecare directivă, următoarele termene, harta cu pătrate a celor 27 de state. Tabelul complet este pagina
Directive (`registru/`); fiecare directivă are pagina ei.

## Rezumatele

- Toate rezumatele directivelor sunt în `content/summaries.yaml`. Două sunt citite de un om față de sursă
  (`reviewed: om`): CCD2 (32023L2225) și Directiva (UE) 2026/2649 privind medicamentele de uz uman. Celelalte sunt
  scrise automat (din sinteza oficială EUR-Lex în română, acolo unde există una, altfel din textul directivei),
  verificate de cel puțin două modele AI independente și marcate pe pagină ca necitite încă de un om.
- Paginile regulamentelor au același fel de rezumat (`content/regulation_summaries.yaml`), acolo unde textul pe
  care îl are Cellar îl permite. O pagină fără rezumat spune că rezumatul nu este scris încă.
