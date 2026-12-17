<p align="center">
  <a href="https://stadiulazi.ro/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/img/logo-intunecat.svg">
      <img src="docs/img/logo-luminos.svg" alt="Stadiu la zi" width="320">
    </picture>
  </a>
</p>

<p align="center">Directive și proceduri UE, stat cu stat</p>

<p align="center">
  <a href="https://github.com/sleonte/stadiulazi/actions/workflows/ci.yml"><img src="https://github.com/sleonte/stadiulazi/actions/workflows/ci.yml/badge.svg?branch=main" alt="Starea verificărilor CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/Cod-EUPL--1.2-251c17?labelColor=66574e" alt="Codul, licențiat EUPL-1.2"></a>
  <a href="LICENSE-content"><img src="https://img.shields.io/badge/Date%20%C8%99i%20texte-CC%20BY%204.0-251c17?labelColor=66574e" alt="Datele deschise și textele proiectului, licențiate CC BY 4.0"></a>
</p>

<p align="center"><a href="https://stadiulazi.ro/">Deschide stadiulazi.ro</a></p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/acasa-intunecat.webp">
    <img src="docs/img/acasa-luminos.webp" alt="Prima pagină, cu următorul termen de transpunere și numărul directivelor cu proceduri deschise împotriva României." width="830">
  </picture>
</p>

Un site gratuit, în română, care arată unde este fiecare stat al UE cu transpunerea directivelor europene, cu
România evidențiată și o sursă oficială pentru fiecare situație. Datele se iau zilnic din EUR-Lex, din
registrul Comisiei privind încălcarea dreptului UE (unele verificări ale lui se fac săptămânal) și, prin
EUR-Lex, deciziile Curții de Justiție. Actele din Monitorul Oficial vin dintr-o căutare pe Portalul
legislativ, iar rapoartele lunare ale Ministerului Afacerilor Externe despre procedurile împotriva României
dintr-o preluare separată; pe amândouă le pornește de mână cel care întreține proiectul.

Cele mai multe rezumate ale actelor și secțiunile „Ce înseamnă pentru tine” și „Ce înseamnă pentru România”
sunt scrise de un model AI din sursele oficiale și datele site-ului și verificate afirmație cu afirmație de cel
puțin două alte modele; intră pe site numai ce aprobă toate. Cele mai multe nu au fost citite de un om, iar
fiecare fișă spune dacă textul a fost citit.
Rularea zilnică nu folosește niciun model AI. Ce modele și cum:
[stadiulazi.ro/metodologie/#ai](https://stadiulazi.ro/metodologie/#ai).

- **Pentru jurnaliști:** [stadiulazi.ro/presa/](https://stadiulazi.ro/presa/), cifrele de citat, fiecare cu sursa ei
- **Cum stabilim fiecare stadiu:** [stadiulazi.ro/metodologie/](https://stadiulazi.ro/metodologie/)
- **Cum se actualizează:** [stadiulazi.ro/cum-se-actualizeaza/](https://stadiulazi.ro/cum-se-actualizeaza/), programul zilnic, sursele și verificările
- **Date deschise** (CSV și JSON, CC BY 4.0): [stadiulazi.ro/presa/#date](https://stadiulazi.ro/presa/#date)
- **Fluxul Atom:** [stadiulazi.ro/flux.xml](https://stadiulazi.ro/flux.xml), deciziile Comisiei în procedurile
  României la directivele urmărite și termenele principale împlinite, cel mult 50 de intrări
- **Calendarul termenelor** (iCalendar): [stadiulazi.ro/termene.ics](https://stadiulazi.ro/termene.ics)
- **Contact:** [contact@stadiulazi.ro](mailto:contact@stadiulazi.ro), pentru întrebări sau o cifră care nu se
  potrivește cu sursa
- **Confidențialitate:** [stadiulazi.ro/confidentialitate/](https://stadiulazi.ro/confidentialitate/), ce date ajung la noi și ce facem cu ele

Proiectul este în faza de prototip: site-ul este public și se actualizează zilnic, iar ce acoperă și cum arată
se pot încă schimba.

<p align="center">
  <a href="https://stadiulazi.ro/registru/"><img src="docs/img/registru-luminos.webp" alt="Registrul directivelor, filtrat pe procedurile deschise împotriva României, cu tabelul de rezultate." width="536"></a>
  <a href="https://stadiulazi.ro/directiva/32024L1260/"><img src="docs/img/telefon-directiva-luminos.webp" alt="Fișa directivei 2024/1260 pe telefon, cu stadiul României: fără procedură CE deschisă, împreună cu încă 26 de state." width="248"></a>
</p>

## Ce face

- Urmărește fiecare directivă cu termen de transpunere între 2024 și al cincilea an de după rulare, plus
  orice directivă mai veche pentru care Comisia are o procedură deschisă. Urmărește și regulamentele cu o
  procedură deschisă, cu măsuri naționale notificate sau în vigoare cu un termen în aceeași perioadă.
- Pentru fiecare act arată situația celor 27 de state și măsurile naționale notificate în EUR-Lex. Când un
  stat are mai multe proceduri deschise, stadiul este dat de cea mai avansată. Pentru directive arată și
  actele din Monitorul Oficial al României care cuprind o declarație de transpunere a directivei sau a unor
  dispoziții ale ei, inclusiv declarațiile reproduse din alte acte.
- Adună pe o pagină toate procedurile împotriva României și, pe alta, sumele stabilite de Curtea
  de Justiție pentru România la directivele urmărite.
- Spune ce înregistrează sursele, nu dă opinii juridice: nu scrie niciodată despre o directivă că este
  „transpusă”.

Regulile exacte, cu numele din cod: [`docs/acoperire.md`](docs/acoperire.md).

## Contribuții

Corecturile și codul sunt binevenite. O corectură de fapt se trimite cu formularul „Corectură de fapt” din fila
Issues sau, fără cont GitHub, la [contact@stadiulazi.ro](mailto:contact@stadiulazi.ro). Cum se instalează și se rulează proiectul, ce face fiecare fișier și ce
oprește rularea: [`docs/dezvoltare.md`](docs/dezvoltare.md). Regulile (o sursă oficială pentru fiecare fapt,
textul în română, teste pentru fiecare regulă nouă) sunt în [`CONTRIBUTING.md`](CONTRIBUTING.md). Problemele de
securitate nu se raportează într-un issue public: vezi [`SECURITY.md`](SECURITY.md). Cum rulează site-ul zilnic:
[`docs/operare.md`](docs/operare.md).

Planul și notele de cercetare ale celui care întreține proiectul sunt păstrate private.

## Licență

Codul și fișierele de configurare: EUPL-1.2 ([`LICENSE`](LICENSE)). Conținutul editorial (`content/`, inclusiv textele scrise cu modele AI),
textul site-ului, documentația și datele deschise: CC BY 4.0 ([`LICENSE-content`](LICENSE-content)). Sursele datelor,
fonturile și condițiile lor de reutilizare: [`NOTICE`](NOTICE).
