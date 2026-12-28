"""Calculează câte o situație pentru fiecare pereche (directivă, stat).

Procedurile Comisiei, de orice tip, și stadiul lor decid situația. Numărul măsurilor notificate
este doar un detaliu: statele notifică legi existente dinainte, deci un număr nu spune nimic, în
niciun sens.
"""

from datetime import date

from . import themis
from .countries import EU27
from .models import (
    STAGE_LABEL_RO,
    Case,
    CountryStatus,
    Directive,
    Measure,
    Source,
    Stage,
)


def nim_url(celex: str) -> str:
    return f"https://eur-lex.europa.eu/legal-content/RO/NIM/?uri=CELEX:{celex}"


def text_url(celex: str) -> str:
    return f"https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:{celex}"


def lead_case(cases: list[Case], deadline: date | None) -> Case | None:
    """Procedura care dă stadiul unui stat pentru o directivă: dintre cele deschise, cea mai avansată (mai multe
    deschise: termene eșalonate, sau necomunicare și apoi transpunere neconformă); fără una deschisă, dintre
    cele închise deschise după termenul principal, cea cu ultima decizie cea mai recentă. None fără una.
    country_status și pagina directivei (dovada din panoul României) o aleg aici, deci aleg aceeași."""
    cases = sorted(cases, key=lambda c: (c.decisions[0].date if c.decisions else date.max, c.number))
    active = [c for c in cases if c.active]
    if active:
        return max(active, key=lambda c: (list(Stage).index(c.stage), c.decisions[-1].date if c.decisions else date.min))
    closed = [c for c in cases if not c.active and c.decisions and deadline and c.decisions[0].date > deadline]
    return max(closed, key=lambda c: c.decisions[-1].date) if closed else None


def country_status(
    directive: Directive,
    country_code: str,
    measures: list[Measure],
    cases: list[Case],
    today: date,
    register: date | None = None,
    measured: date | None = None,
) -> CountryStatus:
    # `register`: ziua în care au fost preluate procedurile, când registrul nu a răspuns azi (implicit, azi).
    register = register or today
    # `measured`: ziua în care au fost preluate măsurile, când vin de pe pagina anterioară (implicit, azi).
    # Fiecare procedură deschisă stabilește stadiul, oricare i-ar fi tipul și oricând ar fi fost deschisă
    # (decizia proprietarului din 2026-10-07): o directivă transpusă la timp poate fi vizată, ani mai
    # târziu, de o procedură pentru transpunere greșită sau incompletă, iar o procedură privind o dată
    # eșalonată anterioară este încă deschisă. O procedură închisă, deschisă înainte de termenul principal,
    # privește o dată de transpunere anterioară (o directivă veche modificată): rămâne în istoric, dar nu
    # face ca situația să fie "Clasarea cauzei". Fără termen în Cellar (decizia proprietarului din
    # 2026-11-21), ca la un regulament: procedurile închise sunt doar istoric și nu există „termen
    # neîmplinit”.
    cases = sorted(cases, key=lambda c: (c.decisions[0].date if c.decisions else date.max, c.number))
    deadline = directive.main_deadline
    lead = lead_case(cases, deadline)

    if lead and lead.active:
        stage, stage_date, kind = lead.stage, lead.decisions[-1].date if lead.decisions else None, lead.kind
    elif lead:
        stage, stage_date, kind = Stage.case_closed, lead.decisions[-1].date, lead.kind
    elif deadline and today <= deadline:
        stage, stage_date, kind = Stage.not_due, None, None
    else:
        stage, stage_date, kind = Stage.due_no_action, None, None

    sources = [
        Source(
            label=f"EUR-Lex, măsuri naționale de transpunere ({directive.celex})",
            url=nim_url(directive.celex),
            retrieved=measured or today,
        ),
        Source(
            label=f"Comisia Europeană, registrul deciziilor privind încălcarea dreptului UE ({directive.celex})",
            url=themis.PUBLIC_SEARCH.format(celex=directive.celex),
            retrieved=register,
        ),
    ]
    for c in cases:
        if c.filed_under:
            sources.append(Source(
                label=f"Comisia Europeană, registrul deciziilor privind încălcarea dreptului UE ({c.filed_under}, unde figurează cauza {c.number})",
                url=themis.PUBLIC_SEARCH.format(celex=c.filed_under),
                retrieved=register,
            ))
        sources += _decision_sources(c, register)

    country = next(c for c in EU27 if c.code == country_code)
    # Numărul de lângă total se ia după data la care fiecare act a fost publicat în jurnalul oficial al
    # statului, niciodată după data notificării: statele notifică legi cu decenii mai vechi decât
    # directiva. Se arată numai când data de reper (semnarea, altfel intrarea în vigoare) cade la
    # termenul principal sau înainte de el; o dată din jurnal ulterioară zilei de azi este imposibilă și
    # nu se numără (raportul rulării o listează).
    after = directive.signed or directive.in_force
    compare = bool(after and directive.main_deadline and after <= directive.main_deadline)
    return CountryStatus(
        country=country_code,
        name_ro=country.name_ro,
        stage=stage,
        stage_label_ro=STAGE_LABEL_RO[stage],
        stage_date=stage_date,
        stage_kind=kind,
        days_from_deadline=(today - deadline).days if deadline else None,
        measures=measures,
        measures_after_directive=sum(1 for m in measures if m.journal_date and after <= m.journal_date <= today)
        if compare else None,
        measures_undated=sum(1 for m in measures if not m.journal_date),
        cases=cases,
        sources=_dedupe(sources),
    )


def _decision_sources(c: Case, register: date) -> list[Source]:
    """Sursele deciziilor unei proceduri: comunicatul Comisiei, pagina cauzei la Curte (amândouă din registru, deci cu
    ziua lui) și sursele hotărârii (din Cellar, cu ziua lor)."""
    sources = []
    for d in c.decisions:
        if d.memo_url:
            sources.append(Source(label=f"Comunicat CE, {c.number}, {d.date:%d.%m.%Y}", url=d.memo_url, retrieved=register))
        if d.court_url:
            sources.append(Source(label=f"Curtea de Justiție, cauza {d.court_case} ({c.number})", url=d.court_url, retrieved=register))
        if d.court_ruling:
            sources += d.court_ruling.sources
    return sources


def _dedupe(sources: list[Source]) -> list[Source]:
    seen, out = set(), []
    for s in sources:
        if str(s.url) not in seen:
            seen.add(str(s.url))
            out.append(s)
    return out


def all_statuses(
    directive: Directive, measures: list[Measure], cases: list[Case], today: date,
    register: date | None = None, measured: date | None = None,
) -> list[CountryStatus]:
    return [
        country_status(
            directive,
            c.code,
            [m for m in measures if m.country == c.code],
            [k for k in cases if k.country == c.code],
            today,
            register,
            measured,
        )
        for c in EU27
    ]


def regulation_statuses(reg: "Regulation", measures: list[Measure], cases: list[Case], today: date,
                        register_checked: date | None, measured: date | None = None) -> list["RegulationStatus"]:
    """Câte o situație pe stat pentru un regulament: decide cea mai avansată procedură deschisă, de orice
    tip, ca la o directivă; fără una, „fără procedură deschisă”. Procedurile închise rămân numai în istoric.
    `register_checked`: când a fost întrebat registrul despre el (ziua preluării, dacă procedurile lui au
    fost preluate, altfel data verificării săptămânale; None când registrul nu a fost întrebat niciodată, iar
    sursa spune atunci acest lucru). `measured`: ziua în care au fost preluate măsurile (implicit, azi)."""
    from .models import RegulationStatus

    out = []
    for country in EU27:
        mine = sorted((c for c in cases if c.country == country.code),
                      key=lambda c: (c.decisions[0].date if c.decisions else date.max, c.number))
        active = [c for c in mine if c.active]
        if active:
            lead = max(active, key=lambda c: (list(Stage).index(c.stage), c.decisions[-1].date if c.decisions else date.min))
            stage, stage_date, kind = lead.stage, lead.decisions[-1].date if lead.decisions else None, lead.kind
        else:
            stage, stage_date, kind = Stage.due_no_action, None, None
        sources = [Source(
            label=f"Comisia Europeană, registrul deciziilor privind încălcarea dreptului UE ({reg.celex})"
            + ("" if register_checked else ", neinterogat încă pentru acest regulament"),
            url=themis.PUBLIC_SEARCH.format(celex=reg.celex), retrieved=register_checked or today,
        )]
        mine_measures = [m for m in measures if m.country == country.code]
        if mine_measures:
            sources.insert(0, Source(label=f"EUR-Lex, măsuri naționale ({reg.celex})", url=nim_url(reg.celex), retrieved=measured or today))
        for c in mine:
            sources += _decision_sources(c, register_checked or today)
        out.append(RegulationStatus(
            country=country.code, name_ro=country.name_ro, stage=stage,
            stage_label_ro=STAGE_LABEL_RO[stage],
            stage_date=stage_date, stage_kind=kind, measures=mine_measures, cases=mine, sources=_dedupe(sources),
        ))
    return out


