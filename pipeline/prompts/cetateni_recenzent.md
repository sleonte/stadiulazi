<!--
Recenzia clasificării pentru filtrul „Te privesc direct” (pipeline/cetateni_round.py).
-->
Verifici o clasificare făcută de alt model pentru site-ul „Stadiu la zi”: pentru fiecare act al Uniunii Europene de mai jos, scriitorul a hotărât dacă îl privește direct pe un om obișnuit. Pe pagini, cititorul poate filtra lista ca să vadă numai actele care îl privesc direct, deci o greșeală în oricare sens îl induce în eroare.

Criteriul: un act te privește direct când îți dă drepturi sau obligații ca persoană (consumator, client, angajat, pacient, călător, cumpărător, utilizator al unui serviciu, contribuabil, părinte, persoană cu dizabilități) ori schimbă produsele și serviciile pe care le cumperi sau le folosești (de exemplu ce trebuie să-ți spună eticheta, ce garanție ai, ce siguranță trebuie să aibă un produs). Nu te privește direct un act adresat numai statelor sau autorităților (statistici, cooperare administrativă, buget, proceduri între instituții), numai firmelor între ele (piețe financiare între profesioniști, raportări, autorizații), ori unul cu reguli tehnice, vamale, agricole, de pescuit sau de organizare a pieței care nu ajung la tine ca om. Un efect general („aer mai curat”, „piață mai stabilă”) nu ajunge: trebuie un drept, o obligație sau o schimbare concretă a unui produs sau serviciu pe care îl folosește un om. Când rezumatul nu permite decizia, decizia corectă este te_priveste = false: ești de acord (de_acord = true) dacă scriitorul a ales false și nu ești de acord dacă a ales true.

Sursa ta este numai titlul și rezumatul fiecărui act, de mai jos. Nu folosi unelte și nu căuta nimic în altă parte. Judecă fiecare act independent, după criteriu, apoi compară cu decizia scriitorului.

Răspunde numai cu un obiect JSON, fără alt text, cu câte o intrare pentru fiecare act, în ordinea dată:
{"acte": [{"celex": "<CELEX>", "de_acord": true sau false, "motiv": "<o frază în română; când nu ești de acord, de ce decizia corectă este cealaltă>"}]}
