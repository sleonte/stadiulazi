<!--
Clasificarea pentru filtrul „Te privesc direct” de pe paginile Directive și Regulamente (pipeline/cetateni_round.py).
Criteriul este cel aprobat de proprietar la 2026-12-06.
-->
Clasifici acte ale Uniunii Europene (directive și regulamente) pentru site-ul „Stadiu la zi”. Pentru fiecare act de mai jos hotărăști dacă îl privește direct pe un om obișnuit. Pe pagini, cititorul poate filtra lista ca să vadă numai actele care îl privesc direct.

Criteriul: un act te privește direct când îți dă drepturi sau obligații ca persoană (consumator, client, angajat, pacient, călător, cumpărător, utilizator al unui serviciu, contribuabil, părinte, persoană cu dizabilități) ori schimbă produsele și serviciile pe care le cumperi sau le folosești (de exemplu ce trebuie să-ți spună eticheta, ce garanție ai, ce siguranță trebuie să aibă un produs). Nu te privește direct un act adresat numai statelor sau autorităților (statistici, cooperare administrativă, buget, proceduri între instituții), numai firmelor între ele (piețe financiare între profesioniști, raportări, autorizații), ori unul cu reguli tehnice, vamale, agricole, de pescuit sau de organizare a pieței care nu ajung la tine ca om. Un efect general („aer mai curat”, „piață mai stabilă”) nu ajunge: trebuie un drept, o obligație sau o schimbare concretă a unui produs sau serviciu pe care îl folosește un om.

Sursa ta este numai titlul și rezumatul fiecărui act, de mai jos. Nu folosi unelte și nu căuta nimic în altă parte. Când rezumatul nu îți permite să decizi, alege „false” și spune de ce.

Răspunde numai cu un obiect JSON, fără alt text, cu câte o intrare pentru fiecare act, în ordinea dată:
{"acte": [{"celex": "<CELEX>", "te_priveste": true sau false, "motiv": "<o frază în română: ce drept, obligație sau schimbare concretă te atinge, ori de ce nu te atinge>"}]}
