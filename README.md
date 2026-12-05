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
registrul Comisiei privind încălcarea dreptului UE și de la Curtea de Justiție; actele din Monitorul Oficial
vin dintr-o căutare pe Portalul legislativ pornită manual.

- **Pentru jurnaliști:** [stadiulazi.ro/presa/](https://stadiulazi.ro/presa/), cifrele de citat, fiecare cu sursa ei
- **Cum stabilim fiecare stadiu:** [stadiulazi.ro/metodologie/](https://stadiulazi.ro/metodologie/)
- **Cum se actualizează:** [stadiulazi.ro/cum-se-actualizeaza/](https://stadiulazi.ro/cum-se-actualizeaza/), programul zilnic, sursele și verificările
- **Date deschise** (CSV și JSON, CC BY 4.0): [stadiulazi.ro/presa/#date](https://stadiulazi.ro/presa/#date)
- **Confidențialitate:** [stadiulazi.ro/confidentialitate/](https://stadiulazi.ro/confidentialitate/), ce date ajung la noi și ce facem cu ele

Proiectul este în faza de prototip: site-ul este public și se actualizează zilnic, iar ce acoperă și cum arată
se pot încă schimba.

<p align="center">
  <a href="https://stadiulazi.ro/registru/"><img src="docs/img/registru-luminos.webp" alt="Registrul directivelor, filtrat pe procedurile deschise împotriva României, cu tabelul de rezultate." width="536"></a>
  <a href="https://stadiulazi.ro/directiva/32024L1260/"><img src="docs/img/telefon-directiva-luminos.webp" alt="Fișa directivei 2024/1260 pe telefon, cu stadiul României: fără procedură CE deschisă, împreună cu încă 26 de state." width="248"></a>
</p>

## Ce face

- Urmărește fiecare directivă cu termen de transpunere din 2024 încolo, plus orice directivă mai veche pentru
  care Comisia are o procedură deschisă, și regulamentele cu proceduri, măsuri notificate sau termene.
- Pentru fiecare arată situația celor 27 de state, după cea mai avansată procedură a Comisiei, măsurile
  notificate în EUR-Lex și, pentru România, actele din Monitorul Oficial care spun că o transpun.
- Adună pe o pagină toate procedurile împotriva României și, pe alta, sancțiunile financiare ale Curții.
- Spune ce înregistrează sursele, nu dă opinii juridice: nu scrie niciodată despre o directivă că este
  „transpusă”.

Regulile exacte, cu numele din cod: [`docs/acoperire.md`](docs/acoperire.md).

## Contribuții

Corecturile și codul sunt binevenite. Cum se instalează și se rulează proiectul, ce face fiecare fișier și ce
oprește rularea: [`docs/dezvoltare.md`](docs/dezvoltare.md). Regulile (o sursă oficială pentru fiecare fapt,
textul în română, teste pentru fiecare regulă nouă) sunt în [`CONTRIBUTING.md`](CONTRIBUTING.md). Problemele de
securitate nu se raportează într-un issue public: vezi [`SECURITY.md`](SECURITY.md). Cum rulează site-ul zilnic:
[`docs/operare.md`](docs/operare.md).

Planul și notele de cercetare ale celui care întreține proiectul sunt păstrate private.

## Licență

Codul: EUPL-1.2 (`LICENSE`). Conținutul scris de mână și datele deschise: CC BY 4.0 (`LICENSE-content`). Sursele datelor și condițiile lor de reutilizare: `NOTICE`.
