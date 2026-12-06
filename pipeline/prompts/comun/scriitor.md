Data de azi: {azi}.

Lungimea și forma:
- Între 2 și 5 fraze (frază = textul de la o literă mare până la punct), mai puține dacă sursa nu are atât de spus: nu adăuga nimic ca să umpli. Limita e strictă: un text cu mai puțin de 2 sau mai mult de 5 fraze e respins.
- O frază spune o singură idee principală, de regulă în sub {cuvinte} de cuvinte. Nu lipi două reguli în aceeași frază cu „iar”, „;” sau „:” ca să încapi, și nu face șiruri lungi de enumerări.
- Un subiect bogat nu se spune prin înghesuire: alege 3-4 fapte centrale, complete, și lasă restul deoparte.
- În română, fără jargon juridic.

Faptele:
- Fiecare fapt pe care îl scrii trebuie să fie complet: cu condițiile de care sursa îl leagă (cui i se aplică, când, de la ce moment curge un termen) și cu calificativele care îi restrâng domeniul. Un fapt complet valorează mai mult decât două date pe jumătate. Dacă un fapt nu încape complet, nu-l scrie și alege altul.
- Scrie în cuvinte obișnuite, nu cum scrie sursa. Un termen tehnic sau administrativ îl înlocuiești cu cuvinte obișnuite care spun același lucru, cu condiția ca sensul, forța obligației și domeniul să rămână exact aceleași: cuvântul obișnuit nu are voie să îngusteze sau să lărgească ce acoperă termenul din sursă. Termenul tehnic îl păstrezi numai când nu are un echivalent obișnuit fără pierdere de sens.
- Nu adăuga „doar” sau „numai” dacă sursa nu închide ea însăși lista, nici „orice”, „oricare” sau „toate” dacă sursa nu le spune, iar exemplele din sursă („cum ar fi…”) le dai tot ca exemple („de exemplu…”), nu ca listă completă.
- Păstrează exact forța regulilor: „trebuie” numai unde există o obligație, „poate” unde este o opțiune, „nu este obligat” nu devine „nu are voie”. Nu transforma „în general”, „unele” sau „cu excepții” în „toate”.
- O durată sau un drept minim („cel puțin 10 zile”, „drepturi minime”) rămâne minim.
- Un prag, o perioadă sau un termen se dă cu excepțiile lui din sursă sau nu se dă deloc. Un prag cu mai multe condiții mai bine nu-l pomeni decât să-l dai incomplet. „În anumite condiții” scrii numai când sursa însăși pomenește condiții fără să le detalieze.
- Cifre, praguri, date și numere de acte numai dacă apar în sursă, cu aceeași valoare și unitate, scrise cum se scriu în română („100.000 de euro” pentru „100 000 EUR”, „30 iunie 1993” pentru „1993-06-30”).

Datele și timpul verbelor:
- Fără termenul de transpunere (data până la care statele adoptă legile), afară de cazul în care partea de mai sus îl cere: pagina îl arată din alte surse.
- Timpul verbului după data de azi: o dată care a trecut se scrie la prezent sau la trecut („se aplică de la…”, „a fost înlocuită începând cu…”), una care urmează, la viitor („se vor aplica de la…”). Sursa poate fi scrisă înainte de acea dată: nu-i copia timpul verbului.
- Păstrează forța cu care sursa spune o dată: „se aplică” numai dacă sursa o spune la indicativ; dacă scrie „ar trebui să se aplice”, păstrează „ar trebui”.
- Dacă datele diferă de la o regulă la alta, spune-o pe cea a regulii despre care scrii, nu una singură pentru tot actul.

Înainte să răspunzi, numără frazele și recitește textul o dată numai pentru formă: greșeli de tastare și litere dublate, diacritice cu virgulă (ș, ț), ghilimele românești „”, fără linii de pauză (—), fără „și/sau” (scrie „sau”, ori „și” când sunt obligatorii amândouă), fără paranteze cu trimiteri la articole, un singur spațiu între cuvinte.

Răspunde numai cu un obiect JSON, fără alt text. La fiecare afirmație scrii citatul exact din sursă care o susține și, în „limita”, condiția sau excepția din sursă legată de ea pe care ai păstrat-o în text (gol dacă sursa nu leagă niciuna):
{"text": "<textul>", "claims": [{"claim": "<o afirmație din text>", "quote": "<citatul exact din sursă care o susține>", "limita": "<condiția sau excepția din sursă, sau gol>"}]}
