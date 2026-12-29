"""Actele din Monitorul Oficial care spun că transpun o directivă (pipeline/legislatie.py): regula de extragere,
arhiva, legarea de situația României și raportul schimbărilor."""

from datetime import date

import httpx
import pytest

from pipeline import legislatie
from pipeline.models import Measure
from pipeline.run import attach_national_acts

DAY = date(2026, 11, 30)
HEADER = ("LEGE nr. 193 din 3 octombrie 2026 privind protecția consumatorilor EMITENT PARLAMENTUL ROMÂNIEI "
          "Publicat în MONITORUL OFICIAL nr. 845 din 7 octombrie 2026 ")


def _doc(doc_id, text, tip="LEGE", numar="193", titlu="LEGE nr. 193 din 3 octombrie 2026 EMITENT PARLAMENTUL PUBLICAT ÎN "
         "Monitorul Oficial nr. 845 din 7 octombrie 2026", celex="32024L0825"):
    full = HEADER + text
    return legislatie.slim({"LinkHtml": f"http://legislatie.just.ro/Public/DetaliiDocument/{doc_id}", "TipAct": tip,
                            "Numar": numar, "Titlu": titlu, "Text": full}, celex)


def _archive(celex, docs, day=DAY):
    return {"rule": legislatie.RULE, "results": {celex: {"day": day.isoformat(), "docs": docs, "incomplete": [], "windows": legislatie.WINDOWS}}}


# --- Numărul directivei ------------------------------------------------------------------------------

def test_queries_write_the_number_as_the_journal_does():
    assert legislatie.queries("32024L0825") == ["2024/825"]
    assert legislatie.queries("32024L1069") == ["2024/1069", "2024/1.069"]
    assert legislatie.queries("31991L0271") == ["91/271"]  # înainte de 1999: anul din două cifre


def test_directive_reference_forms():
    for text in ("Directiva (UE) 2024/1.069 a Parlamentului European", "Directivei 2008/48/CE",
                 "Directiva de punere în aplicare 2014/98/UE", "Directiva delegată (UE) 2025/1.801",
                 "Directivei nr. 91/271/CEE"):
        assert legislatie.DIRECTIVE_REF.search(text), text
    m = legislatie.DIRECTIVE_REF.search("Directiva (UE) 2024/1.069")
    assert legislatie._same("32024L1069", m.group(1), m.group(2))
    m = legislatie.DIRECTIVE_REF.search("Directiva 91/271/CEE")
    assert legislatie._same("31991L0271", m.group(1), m.group(2))
    # „2024/8250” nu este 2024/825.
    assert not legislatie.DIRECTIVE_REF.search("Directiva 2024/8250") or not legislatie._same(
        "32024L0825", *legislatie.DIRECTIVE_REF.search("Directiva 2024/8250").groups())


# --- Regula de extragere -----------------------------------------------------------------------------

def test_the_act_says_it_transposes_the_directive():
    text = ("Art. 1. - Prezenta lege transpune Directiva (UE) 2024/825 a Parlamentului European și a Consiliului din "
            "28 februarie 2024 de modificare a Directivelor 2005/29/CE și 2011/83/UE. Art. 2. - Alt text.")
    found = legislatie.declarations(text, "32024L0825")
    assert found == [("Art. 1. - Prezenta lege transpune Directiva (UE) 2024/825 a Parlamentului European și a Consiliului din "
                      "28 februarie 2024 de modificare a Directivelor 2005/29/CE și 2011/83/UE.", False)]
    # Directiva modificată, numită după cea transpusă în același element, nu este cea transpusă.
    assert legislatie.declarations(text, "32005L0029") == []


def test_a_directive_first_in_a_list_item_counts():
    text = ("Prezenta ordonanță de urgență transpune: a) Directiva 2011/90/UE a Comisiei din 14 noiembrie 2011 de "
            "modificare a părții II din anexa I la Directiva 2008/48/CE; b) Directiva 2014/17/UE a Parlamentului "
            "European. Art. 2. - Text.")
    assert [q for q, _ in legislatie.declarations(text, "32011L0090")]
    assert [q for q, _ in legislatie.declarations(text, "32014L0017")]
    assert legislatie.declarations(text, "32008L0048") == []  # OUG 73/2012: numită numai ca actul modificat


def test_a_directive_coordinated_with_the_one_before_counts():
    """Legea nr. 220/2026: „Directiva 2012/19/UE …, publicată în …, precum și Directiva (UE) 2024/884”."""
    first = ("Prezenta ordonanță de urgență transpune în legislația națională Directiva 2012/19/UE din 4 iulie 2012 privind "
             "DEEE, publicată în Jurnalul Oficial al Uniunii Europene, seria L, nr. 197 din 24 iulie 2012")
    second = "Directiva (UE) 2024/884 din 13 martie 2024 de modificare a Directivei 2012/18/UE privind DEEE."
    for link in (", precum și ", " și ", ", ", ", cu modificările ulterioare, ", ", precum și prevederile art. 1 din "):
        text = f"{first}{link}{second}"
        for celex in ("32012L0019", "32024L0884"):
            assert legislatie.declarations(text, celex) == [(text, False)], (link, celex)
        assert legislatie.declarations(text, "32012L0018") == []  # numai modificată
    vat = first.replace("DEEE", "taxa pe valoarea adăugată, cu modificările ulterioare")  # „adăugată” nu e „completată cu”
    assert legislatie.declarations(f"{vat}, și {second}", "32024L0884")
    # O enumerare lungă de cifre romane urmată de un cuvânt nepermis nu costă exponențial (fără posesiv: minute).
    assert legislatie.declarations(f"{first}, art. 1, anexele {'I, ' * 60}necunoscut din Directiva (UE) 2024/884.", "32024L0884") == []
    # Genitivul ține de „de modificare a …”; „prin Directiva A, …, și Directiva B”: B poate fi tot un act modificator;
    # fără Jurnalul Oficial nu se știe unde se încheie trimiterea dinainte.
    for text in (f"{first} și a Directivei (UE) 2024/884.",
                 "Prezenta lege transpune Directiva 98/27/CE, modificată prin Directiva 1999/44/CE, publicată în Jurnalul "
                 "Oficial nr. L 171 din 7 iulie 1999, și Directiva (UE) 2024/884.",
                 "Prezenta lege transpune Directiva 98/27/CE privind Directiva 1999/44/CE și Directiva (UE) 2024/884.",
                 *(f"Prezenta lege transpune Directiva 98/27/CE, {how} Directiva 1999/44/CE, publicată în Jurnalul Oficial "
                   "nr. L 171 din 7 iulie 1999, și Directiva (UE) 2024/884."
                   for how in ("astfel cum a fost modificată de", "modificată de către", "completată cu", "care abrogă",
                               "care modifică și completează", "modificată prin dispozițiile",
                               "astfel cum a fost modificată prin art. 1 din", "modificată ultima dată prin anexa la",
                               "astfel cum a fost modificată, ultima dată, de art. 2 din")),
                 "Prezenta ordonanță transpune Directiva 2012/27/UE, modificată prin art. 1 din Directiva (UE) 2018/2002, publicată "
                 "în Jurnalul Oficial, seria L, nr. 328 din 21 decembrie 2018, și art. 70 din Directiva (UE) 2024/884.",
                 # directiva coordonată nu este obiectul lui „transpune”
                 f"{first}, prevederile Directivei (UE) 2024/884 urmând să fie transpuse printr-un act normativ distinct.",
                 f"{first}, Directiva (UE) 2024/884 urmând a fi transpusă prin hotărâre a Guvernului.",
                 f"{first} și Directiva (UE) 2024/884 nu se aplică.",
                 f"{first}, prevederile Directivei (UE) 2024/884 făcând obiectul unui act distinct.",
                 f"{first}, și art. 5 din Legea nr. 1/2000 privind prevederile Directivei (UE) 2024/884.",
                 f"{first}, și prevederile necesare aplicării Directivei (UE) 2024/884.",
                 f"{first}, art. 1 pct. 25 referitor la modificarea art. 91 din Directiva (UE) 2024/884."):
        assert legislatie.declarations(text, "32024L0884") == []


def test_a_long_coordinated_sentence_quotes_only_its_directive():
    """Legea nr. 157/2011: o frază lungă cu mai multe directive; citatul nu se termină cu legătura spre următoarea."""
    act = "Directiva {} " + "privind ceva " * 40 + "publicată în Jurnalul Oficial, seria L, nr. 1 din 3 octombrie 2003"
    text = ("Prezenta lege transpune " + act.format("2003/109/CE") + ", art. 2 din Directiva 2003/86/CE, publicată în Jurnalul "
            "Oficial, seria L, nr. 251 din 3 octombrie 2003, și " + act.format("2008/115/CE") + ", " + act.format("2009/50/CE") + ".")
    assert legislatie.declarations(text, "32003L0086") == [
        ("Prezenta lege transpune […] art. 2 din Directiva 2003/86/CE, publicată în Jurnalul Oficial, seria L, nr. 251 din "
         "3 octombrie 2003 […]", False)]
    assert legislatie.declarations(text, "32003L0086", cut_after=True)[0][0].endswith("octombrie 2003 […]")  # un singur „[…]”


def test_no_self_reference_or_no_verb_is_not_a_declaration():
    assert legislatie.declarations("Ordonanța nr. 50/2010 transpune Directiva 2008/48/CE. Text.", "32008L0048") == []
    assert legislatie.declarations("Prezenta lege are în vedere Directiva 2008/48/CE. Text.", "32008L0048") == []


def test_abbreviations_do_not_end_the_sentence():
    text = "Prezentul ordin transpune art. 5 alin. (2) din Directiva (UE) 2024/825. Art. 2. - Text."
    assert legislatie.declarations(text, "32024L0825")[0][0] == (
        "Prezentul ordin transpune art. 5 alin. (2) din Directiva (UE) 2024/825.")


def test_a_quoted_sentence_is_marked_as_inserted_in_another_act():
    text = ('2. După articolul 1 se introduce o notă cu următorul cuprins: „Prezenta lege transpune Directiva (UE) '
            '2024/825 a Parlamentului European.” Art. II. - Text.')
    found = legislatie.declarations(text, "32024L0825")
    assert found and found[0][1] is True


def test_cut_edges_are_marked_and_a_long_sentence_is_shortened():
    text = "prezenta lege transpune Directiva (UE) 2024/825 a Parlamentului European"
    assert legislatie.declarations(text, "32024L0825", cut_before=True, cut_after=True)[0][0].startswith("[…] ")
    assert legislatie.declarations(text, "32024L0825", cut_before=True, cut_after=True)[0][0].endswith(" […]")
    many = "; ".join(f"Directiva 2010/{n}/UE a Comisiei privind un subiect foarte lung de descris" for n in range(10, 40))
    text = f"Prezenta lege transpune: {many}; Directiva (UE) 2024/825 a Parlamentului European. Art. 2. - Text."
    quote = legislatie.declarations(text, "32024L0825")[0][0]
    assert len(quote) <= legislatie.QUOTE_MAX and quote == ("Prezenta lege transpune […] "
                                                            "Directiva (UE) 2024/825 a Parlamentului European.")


def test_journal_header():
    assert legislatie._journal(HEADER) == ("845", date(2026, 10, 7))
    assert legislatie._journal("Publicat în MONITORUL OFICIAL nr. 163 bis din 1 martie 2024") == ("163 bis", date(2024, 3, 1))
    assert legislatie._journal("Fără antet") is None


# --- Arhiva și actele arătate ------------------------------------------------------------------------

def test_acts_from_the_archive_with_source_and_journal():
    text = " Art. 1. - Prezenta lege transpune Directiva (UE) 2024/825 a Parlamentului European. Art. 2. - Text."
    docs = [_doc("300001", text),
            _doc("300002", text, tip="DECIZIE", titlu="DECIZIE nr. 1 din 2 ianuarie 2026"),  # citează, nu transpune
            _doc("300003", " Art. 1. - Se modifică Directiva (UE) 2024/825 în sensul ... Art. 2. - Text.")]
    acts, notes = legislatie.acts(_archive("32024L0825", docs), "32024L0825")
    assert [a.doc_id for a in acts] == ["300001"] and notes == []
    a = acts[0]
    assert (a.journal_number, a.journal_date, a.kind_ro) == ("845", date(2026, 10, 7), "LEGE")
    assert a.title == "LEGE nr. 193 din 3 octombrie 2026"  # fără „EMITENT … PUBLICAT ÎN …”
    assert a.sources[0].url.unicode_string() == "https://legislatie.just.ro/Public/DetaliiDocument/300001"
    assert a.sources[0].retrieved == DAY
    # Altă regulă de extragere, o directivă neîntrebată, nicio arhivă: nimic.
    assert legislatie.acts({**_archive("32024L0825", docs), "rule": "alta"}, "32024L0825") == ([], [])
    assert legislatie.acts(_archive("32024L0825", docs), "32023L2225") == ([], [])
    assert legislatie.acts(None, "32024L0825") == ([], [])


def test_an_act_without_a_journal_header_is_reported_not_shown():
    doc = legislatie.slim({"LinkHtml": "http://legislatie.just.ro/Public/DetaliiDocument/9", "TipAct": "LEGE",
                           "Numar": "1", "Titlu": "LEGE nr. 1",
                           "Text": "Prezenta lege transpune Directiva (UE) 2024/825. Art. 2. - Text."}, "32024L0825")
    acts, notes = legislatie.acts(_archive("32024L0825", [doc]), "32024L0825")
    assert acts == [] and len(notes) == 1 and "Monitorului Oficial" in notes[0]


def test_windows_keep_only_the_text_around_the_number():
    filler = "Un rând oarecare. " * 1000
    doc = _doc("1", filler + "Prezenta lege transpune Directiva (UE) 2024/825. " + filler)
    assert len(doc["ferestre"]) == 1 and len(doc["ferestre"][0][1]) < 5000 and doc["lungime"] > 20000


def test_notified_compares_the_journal_number_and_date():
    text = " Prezenta lege transpune Directiva (UE) 2024/825. Art. 2. - Text."
    act = legislatie.acts(_archive("32024L0825", [_doc("1", text)]), "32024L0825")[0][0]
    m = dict(country="RO", celex="72024L0825ROU_000001", title="Lege", journal_number="845",
             journal_date=date(2026, 10, 7))
    assert legislatie.notified(act, [Measure(**m)])
    assert not legislatie.notified(act, [Measure(**{**m, "journal_date": date(2026, 10, 9)})])
    assert legislatie.same_journal("163 bis", "2024-03-01", "163bis", date(2024, 3, 1))
    assert legislatie.same_journal("966", date(2023, 10, 25), "966/2023", date(2023, 10, 25))  # forma din Cellar
    assert legislatie.same_journal("1.198", date(2023, 12, 29), "1198", date(2023, 12, 29))
    assert not legislatie.same_journal("966", date(2023, 10, 25), "96", date(2023, 10, 25))
    assert legislatie.same_journal("517", date(2018, 6, 25), "517 bis", date(2018, 6, 25))  # portalul nu scrie „bis”
    assert legislatie.same_journal("346", date(2021, 4, 5), "346", date(2021, 4, 4))  # Cellar: o zi mai devreme
    assert not legislatie.same_journal("334", date(2016, 4, 29), "334", date(2016, 5, 29))


# --- Preluarea -----------------------------------------------------------------------------------------

def test_due_asks_daily_for_deadlines_weekly_for_open_cases():
    prev = {"rule": legislatie.RULE, "results": {
        c: {"day": d, "windows": legislatie.WINDOWS} for c, d in
        (("32024L0825", "2026-11-29"), ("32008L0048", "2026-11-27"), ("32001L0029", "2026-11-20"))}}
    got = legislatie.due(prev, {"32024L0825": "deadline", "32008L0048": "open_case", "32001L0029": "open_case",
                                "32023L2225": "deadline"}, DAY)
    # Întâi cea neîntrebată niciodată, apoi cea cu răspunsul cel mai vechi (un buget epuizat nu le amână mereu pe aceleași).
    assert got == ["32023L2225", "32001L0029", "32024L0825"]
    assert legislatie.due({**prev, "rule": "alta"}, {"32008L0048": "open_case"}, DAY) == ["32008L0048"]


def _soap_response(legi: str) -> str:
    return (f'<s:Envelope xmlns:s="{legislatie.SOAP_NS}"><s:Body><SearchResponse xmlns="{legislatie.SERVICE_NS}">'
            f'<SearchResult xmlns:a="{legislatie.DATA_NS}">{legi}</SearchResult></SearchResponse></s:Body></s:Envelope>')


def test_fetch_searches_every_form_and_never_raises(monkeypatch):
    monkeypatch.setattr(legislatie.time, "sleep", lambda _: None)
    leg = ("<a:Legi><a:DataVigoare>2026-10-10</a:DataVigoare><a:Emitent>PARLAMENTUL</a:Emitent>"
           "<a:LinkHtml>http://legislatie.just.ro/Public/DetaliiDocument/42</a:LinkHtml><a:Numar>193</a:Numar>"
           "<a:Publicatie>MONITORUL OFICIAL nr. 845</a:Publicatie>"
           f"<a:Text>{HEADER} Prezenta lege transpune Directiva (UE) 2024/1.069 a Parlamentului European. Art. 2. - T.</a:Text>"
           "<a:TipAct>LEGE</a:TipAct><a:Titlu>LEGE nr. 193</a:Titlu></a:Legi>")
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        if "GetToken" in request.headers.get("SOAPAction", ""):
            return httpx.Response(200, text=f'<s:Envelope xmlns:s="{legislatie.SOAP_NS}"><s:Body><GetTokenResponse '
                                            f'xmlns="{legislatie.SERVICE_NS}"><GetTokenResult>t</GetTokenResult>'
                                            "</GetTokenResponse></s:Body></s:Envelope>")
        text = body.split("<a:SearchText>")[1].split("<")[0]
        page = int(body.split("<a:NumarPagina>")[1].split("<")[0])
        asked.append((text, page))
        return httpx.Response(200, text=_soap_response(leg if page == 1 and text == "2024/1.069" else ""))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        accepted = []
        out = legislatie.fetch(client, {"32024L1069": "deadline"}, DAY, None, accepted=accepted)
    assert {t for t, _ in asked} == {"2024/1069", "2024/1.069"} and out["failed"] == []
    assert accepted == ["32024L1069"]
    acts, _ = legislatie.acts(out, "32024L1069")
    assert [a.doc_id for a in acts] == ["42"]

    def down(request):
        raise httpx.ConnectError("nu")

    prev = _archive("32024L1069", [], day=date(2026, 11, 20))
    with httpx.Client(transport=httpx.MockTransport(down)) as client:
        accepted = []
        out = legislatie.fetch(client, {"32024L1069": "deadline"}, DAY, prev, accepted=accepted)
    assert out["results"]["32024L1069"]["day"] == "2026-11-20" and out["failed"] == ["32024L1069"] and accepted == []


# --- Situația României și raportul schimbărilor ----------------------------------------------------------

def test_attach_puts_acts_on_romania_only_and_reports_the_unnotified(capsys):
    from pipeline.models import CountryStatus, Stage, Source

    src = [Source(label="x", url="https://eur-lex.europa.eu/", retrieved=DAY)]
    statuses = [CountryStatus(country=c, name_ro=c, stage=Stage.due_no_action, stage_label_ro="x", stage_date=None,
                              days_from_deadline=None, measures=[], cases=[], sources=src)
                for c in ("BG", "RO")]
    text = " Prezenta lege transpune Directiva (UE) 2024/825. Art. 2. - Text."
    attach_national_acts("32024L0825", statuses, _archive("32024L0825", [_doc("1", text)]))
    assert statuses[0].national_acts == [] and [a.doc_id for a in statuses[1].national_acts] == ["1"]
    assert statuses[1].national_acts[0].notified is False
    assert "publicat, fără măsură notificată în același MO" in capsys.readouterr().out


def test_an_expired_token_is_renewed_once(monkeypatch):
    """Serviciul răspunde 500 unui token expirat: se cere unul nou și directiva se întreabă din nou."""
    monkeypatch.setattr(legislatie.time, "sleep", lambda _: None)
    tokens = iter(["vechi", "nou"])

    def handler(request):
        body = request.content.decode()
        if "GetToken" in request.headers.get("SOAPAction", ""):
            return httpx.Response(200, text=f'<s:Envelope xmlns:s="{legislatie.SOAP_NS}"><s:Body><GetTokenResponse '
                                            f'xmlns="{legislatie.SERVICE_NS}"><GetTokenResult>{next(tokens)}</GetTokenResult>'
                                            "</GetTokenResponse></s:Body></s:Envelope>")
        if "<tokenKey>vechi</tokenKey>" in body:
            return httpx.Response(500)
        return httpx.Response(200, text=_soap_response(""))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, None)
    assert out["failed"] == [] and out["results"]["32024L0825"]["docs"] == []


def test_a_spent_budget_postpones_the_rest_and_keeps_old_results(monkeypatch):
    prev = _archive("32008L0048", [], day=date(2026, 11, 1))
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))) as client:
        monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
        out = legislatie.fetch(client, {"32008L0048": "open_case", "32024L0825": "deadline"}, DAY, prev, budget=-1)
    assert out["postponed"] == ["32024L0825", "32008L0048"] and out["failed"] == []
    assert out["results"]["32008L0048"]["day"] == "2026-11-01" and "32024L0825" not in out["results"]


def test_the_subject_must_be_the_act_itself():
    """„prezenta …” lângă verb, fără virgulă sau „care” între ele; altfel numai „Prezenta lege … și transpune”."""
    far = ("Prezenta strategie vizează conformarea cu prevederile Legii nr. 202/2016, care transpune Directiva "
           "2012/34/UE privind instituirea spațiului feroviar unic european. Text.")
    assert legislatie.declarations(far, "32012L0034") == []
    other = "Prevederile prezentei legi nu aduc atingere Legii nr. 99/2016, care transpune Directiva 2014/25/UE. Text."
    assert legislatie.declarations(other, "32014L0025") == []
    coordinated = ("Prezenta lege asigură crearea condițiilor necesare aplicării directe a dispozițiilor art. 7 din "
                   "Convenție, și transpune Directiva (UE) 2023/977 a Parlamentului European. Art. 2. - Text.")
    assert legislatie.declarations(coordinated, "32023L0977")
    relative = "Prezenta lege modifică Legea nr. 1/2020 care reglementează piața și transpune Directiva (UE) 2023/977. T."
    assert legislatie.declarations(relative, "32023L0977") == []
    partial = ("Prevederile art. I și art. II pct. 1, 4-7 din prezenta ordonanță de urgență transpun prevederile "
               "Directivei (UE) 2024/825 a Parlamentului European. Art. 2. - Text.")
    assert legislatie.declarations(partial, "32024L0825")


def test_an_article_inserted_into_another_act_is_marked():
    text = ("După articolul 53 se introduce un nou articol, articolul 54, cu următorul cuprins: + Articolul 54 Prezenta "
            "normă transpune prevederile art. 8 din Directiva (UE) 2022/2.556 a Parlamentului European. Art. II. - Text.")
    quote, inserted = legislatie.declarations(text, "32022L2556")[0]
    assert inserted and quote.startswith("Prezenta normă transpune")


def test_long_quotes_keep_the_subject_the_verb_and_the_directive():
    listed = "; ".join(f"Decizia 2008/{n}/JAI a Consiliului privind un subiect foarte lung de descris aici" for n in range(600, 640))
    text = (f"Prezenta lege asigură aplicarea dispozițiilor din {listed} și transpune Directiva (UE) 2023/977 a "
            f"Parlamentului European și a Consiliului din 10 mai 2023. Art. 2. - Text.")
    quote = legislatie.declarations(text, "32023L0977")[0][0]
    head, rest = quote.split(" și transpune ", 1)
    assert head.startswith("Prezenta lege asigură") and " […] " in head and rest.startswith("Directiva (UE) 2023/977")
    assert len(quote) < 900 and "[…] […]" not in quote


# --- Cazurile găsite de recenzie (2026-11-30, runda întâi) ---------------------------------------------

def test_the_directive_must_be_the_first_eu_act_after_the_verb():
    """Ordinul nr. 95/2005: transpune o decizie a Consiliului adoptată în temeiul Directivei 1999/31/CE."""
    text = ("Prezentul ordin transpune Decizia Consiliului 2003/33/CE stabilind criteriile și procedurile pentru "
            "acceptarea deșeurilor la depozite ca urmare a art. 16 și anexei II la Directiva 1999/31/CE , publicată în "
            "Jurnalul Oficial al Comunităților Europene (JOCE) nr. L11 din 16 ianuarie 2003. Art. 2. - Text.")
    assert legislatie.declarations(text, "31999L0031") == []
    listed = "Prezenta lege transpune: – Regulamentul (UE) 2019/1 privind ceva; – Directiva (UE) 2024/825 privind altceva."
    assert legislatie.declarations(listed, "32024L0825")[0][0].endswith("Directiva (UE) 2024/825 privind altceva.")


def test_directive_references_with_the_institution_or_without_parentheses():
    for text, number in [("Directiva UE 2019/692 a Parlamentului", ("2019", "692")),
                         ("Directivei Consiliului 85/337/CEE din 27 iunie 1985", ("85", "337")),
                         ("Directivei Parlamentului European și a Consiliului 2004/35/CE", ("2004", "35"))]:
        assert legislatie.DIRECTIVE_REF.search(text).groups() == number


def test_signatures_and_separators_never_enter_the_quote():
    for tail in [" p. Ministrul economiei, Ion Popescu, secretar de stat", " PRIM-MINISTRU ION POPESCU",
                 " București, 3 octombrie 2026. Nr. 193.", " ────────── * Notă", " + Anexa"]:
        text = f"Prezentul ordin transpune Directiva (UE) 2024/825 a Parlamentului European și a Consiliului{tail}"
        quote = legislatie.declarations(text, "32024L0825")[0][0]
        assert quote == "Prezentul ordin transpune Directiva (UE) 2024/825 a Parlamentului European și a Consiliului", tail


def test_a_ragged_end_is_cut_and_marked():
    text = "Prezenta ordonanță transpune Directiva (UE) 2024/825 privind ceva (+ Capitolul 19 - Dispoziții finale"
    quote = legislatie.declarations(text, "32024L0825")[0][0]
    assert quote == "Prezenta ordonanță transpune Directiva (UE) 2024/825 privind ceva […]"


def test_amendment_formulas_mark_the_sentence_as_inserted():
    for intro in ["3. Mențiunea privind transpunerea normelor Uniunii Europene se modifică și va avea următorul cuprins: ",
                  "35. După articolul 33 se introduce următoarea mențiune: ",
                  "14. După articolul 53 se introduce un nou articol, cu următorul cuprins: + Articolul 54 ",
                  "1. Mențiunea se modifică după cum urmează: * ",
                  'Articolul 294 va avea următorul cuprins: "Art. 294. - (1) În sensul prezentului cod, ceva. (2) ']:
        text = f"Art. 1. - Text. {intro}Prezenta lege transpune Directiva (UE) 2024/825 a Parlamentului European. Art. 2."
        assert legislatie.declarations(text, "32024L0825")[0][1], intro


def test_the_acts_own_note_after_amendments_is_not_inserted():
    for before in ["Legea nr. 1/2000 se modifică după cum urmează: 1. La articolul 75, litera b) se abrogă. ",
                   'litera d), cu următorul cuprins: "d) păcură." + Articolul II Prezenta lege intră în vigoare. * ',
                   "sintagma „Ministerul Economiei“ se înlocuiește cu sintagma „Ministerul Finanțelor“. ... "]:
        text = f"{before}Prezenta lege transpune Directiva (UE) 2024/825 a Parlamentului European. Art. 2."
        assert legislatie.declarations(text, "32024L0825", kind="LEGE")[0][1] is False, before


def test_another_kind_of_act_in_the_subject_means_inserted():
    text = "Art. 31. - Text. Art. 32. - Prezenta ordonanță transpune Directiva (UE) 2024/825 a Parlamentului European."
    assert legislatie.declarations(text, "32024L0825", kind="LEGE")[0][1] is True
    assert legislatie.declarations(text, "32024L0825", kind="ORDONANȚĂ")[0][1] is False
    assert legislatie.declarations(text, "32024L0825", kind="CODUL MUNCII")[0][1] is False  # nu un fel de act cunoscut


def test_negation_is_not_a_declaration():
    assert legislatie.declarations("Prezenta lege nu transpune Directiva (UE) 2024/825 a Parlamentului.", "32024L0825") == []
    assert legislatie.declarations("Prezenta lege reglementează ceva și nu transpune Directiva (UE) 2024/825.",
                                   "32024L0825") == []


def test_title_stops_at_emitent_with_a_colon():
    doc = _doc(9, "Prezenta lege transpune Directiva (UE) 2024/825 a Parlamentului European. Art. 2. - T.",
               titlu="LEGE nr. 193 din 3 octombrie 2026 privind consumatorii EMITENT: PARLAMENTUL PUBLICAT ÎN: MO")
    acts, _ = legislatie.acts(_archive("32024L0825", [doc]), "32024L0825")
    assert acts[0].title == "LEGE nr. 193 din 3 octombrie 2026 privind consumatorii"


def test_journal_numbers_with_a_prefix_and_impossible_dates():
    assert legislatie.same_journal("845", "2026-10-07", "nr. 845", "2026-10-07")
    assert legislatie._journal("Publicat în MONITORUL OFICIAL nr. 845 din 31 iunie 2026") is None


def test_an_incomplete_result_never_replaces_a_complete_one(monkeypatch):
    """O pagină care o repetă pe cea dinainte (paginarea ignorată) face căutarea incompletă."""
    page = "".join(f"<a:Legi><a:LinkHtml>http://legislatie.just.ro/Public/DetaliiDocument/{i}</a:LinkHtml>"
                   f"<a:Text>{HEADER}</a:Text><a:TipAct>LEGE</a:TipAct></a:Legi>" for i in range(10))
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    prev = _archive("32024L0825", [], day=date(2026, 11, 29))
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=_soap_response(page)))) as client:
        accepted, marks = [], []
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, prev, accepted=accepted)
        assert accepted == []  # fără progres nu e niciun marcaj de păstrat, deci nici nimic de importat
        legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, prev, accepted=accepted,
                         on_asked=lambda c, d: marks.append(c))
        assert accepted == [] and marks == ["32024L0825"]  # un callback fără progres nu schimbă nimic
        marks.clear()
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, prev, accepted=accepted, saved_asked={},
                               on_asked=lambda c, d: marks.append(c))
        fresh = legislatie.fetch_one(client, "t", "32024L0825")
    # Cu progres e listată (ca scriptul să verifice remote-ul înainte de a șterge progresul), dar rezultatul ei rămâne
    # cel complet.
    assert accepted == ["32024L0825"] and marks == ["32024L0825"]
    assert fresh["incomplete"] == ["2024/825"] and fresh["found"] == 10
    assert out["results"]["32024L0825"]["day"] == "2026-11-29" and out["failed"] == ["32024L0825"]
    assert legislatie.complete({**out, "results": {**out["results"], "x": {"incomplete": ["q"]}}}) == ["32024L0825"]
    assert legislatie.complete({**out, "rule": "alta"}) == []


def test_results_without_a_link_are_skipped_and_counted(monkeypatch):
    legi = (f"<a:Legi><a:Text>{HEADER}</a:Text><a:TipAct>LEGE</a:TipAct></a:Legi>"
            f"<a:Legi><a:LinkHtml>http://legislatie.just.ro/Public/DetaliiDocument/5</a:LinkHtml><a:Text>{HEADER}"
            "Prezenta lege transpune Directiva (UE) 2024/825.</a:Text><a:TipAct>LEGE</a:TipAct></a:Legi>")
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=_soap_response(legi)))) as client:
        out = legislatie.fetch_one(client, "t", "32024L0825")
    assert out["skipped"] == 1 and [d["id"] for d in out["docs"]] == ["5"] and out["incomplete"] == ["2024/825"]


def test_the_budget_is_checked_before_every_page(monkeypatch):
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    clock = iter(range(0, 10_000, 100))
    monkeypatch.setattr(legislatie.time, "monotonic", lambda: next(clock))
    page = "".join(f"<a:Legi><a:LinkHtml>http://legislatie.just.ro/Public/DetaliiDocument/{i}</a:LinkHtml></a:Legi>"
                   for i in range(10))
    pages = iter(range(1000))

    def handler(request):  # pagini mereu pline, cu alte acte: numai bugetul o oprește
        n = next(pages)
        return httpx.Response(200, text=_soap_response(page.replace("Document/", f"Document/{n}0")))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        out = legislatie.fetch(client, {"32008L0048": "open_case"}, DAY, None, budget=250)
    assert out["postponed"] == ["32008L0048"] and out["results"] == {}


def test_an_unreadable_previous_archive_is_ignored(monkeypatch):
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    bad = {"rule": legislatie.RULE, "results": {"32024L0825": {"day": "nu e o zi"}}}
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=_soap_response("")))) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, bad)
    assert out["results"]["32024L0825"]["day"] == DAY.isoformat()


def test_previous_archive_skips_a_corrupt_file(tmp_path, monkeypatch, capsys):
    from pipeline import run
    for day, body in [("2026-11-28", '{"rule": "transpune-v1", "results": {}}'), ("2026-11-29", "{nu e json")]:
        (tmp_path / day / run.REGISTRY).mkdir(parents=True)
        (tmp_path / day / run.REGISTRY / "legislatie_ro.json").write_text(body)
    monkeypatch.setattr(run, "RAW", tmp_path)
    assert run._previous_legislatie() == {"rule": "transpune-v1", "results": {}}
    assert "2026-11-29" in capsys.readouterr().out


# --- Cazurile găsite de recenzie (2026-11-30, runda a doua) --------------------------------------------

def test_nested_closing_quotes_end_the_inserted_sentence():
    """Legea nr. 27/2007: „… 2006.»" 19. La anexa nr. 1 …”."""
    text = ('18. Mențiunea se modifică și va avea următorul cuprins: "«Prezenta ordonanță de urgență transpune Directiva '
            'nr. 75/442 privind deșeurile, publicată în JOCE nr. L 114/9 din 27 aprilie 2006.»" 19. La anexa nr. 1 ceva.')
    quote, inserted = legislatie.declarations(text, "31975L0442", kind="LEGE")[0]
    assert quote.endswith("din 27 aprilie 2006.") and inserted


def test_a_lone_plus_ends_the_sentence_before():
    """Ordinul nr. 209/2022: „… Partea I. + Prezentul ordin transpune …”."""
    text = ("(2) Prezentul ordin intră în vigoare la data publicării în Monitorul Oficial al României, Partea I. + "
            "Prezentul ordin transpune Directiva (UE) 2017/2.397 a Parlamentului European.")
    assert legislatie.declarations(text, "32017L2397")[0][0].startswith("Prezentul ordin transpune")


def test_an_article_numbered_with_a_caret_belongs_to_another_act():
    """OG nr. 6/2020: art. 40^10 din Codul fiscal, „Dispozițiile prezentului capitol transpun …”."""
    text = ("+ Articolul 40^10 Compatibilitatea cu legislația europeană Dispozițiile prezentului capitol transpun "
            "prevederile Directivei 2016/1.164/UE a Consiliului din 12 iulie 2016. ... 5. Text.")
    assert legislatie.declarations(text, "32016L1164", kind="ORDONANȚĂ")[0][1] is True


def test_the_next_sentence_of_an_inserted_paragraph_is_inserted_too():
    """Legea nr. 190/2022, pct. 59: mențiunea introdusă are două fraze."""
    text = ("59. Mențiunea privind transpunerea normelor europene se modifică și va avea următorul cuprins: Prezenta lege "
            "transpune prevederile Directivei 2010/13/UE a Parlamentului European. Prezenta lege transpune prevederile "
            "Directivei (UE) 2018/1.808 a Parlamentului European. ... + Articolul II Text.")
    assert legislatie.declarations(text, "32018L1808", kind="LEGE")[0][1] is True
    own = ("+ Articolul II Text. Prezenta lege transpune prevederile Directivei 2010/13/UE a Parlamentului European. "
           "Prezenta lege transpune prevederile Directivei (UE) 2018/1.808 a Parlamentului European.")
    assert legislatie.declarations(own, "32018L1808", kind="LEGE")[0][1] is False


def test_through_this_act_is_not_the_subject():
    """OUG nr. 113/2013 spune ceva despre OUG nr. 99/2006; OG nr. 2/2012 („din prezenta ordonanță”) spune despre ea."""
    other = ("Ordonanța de urgență a Guvernului nr. 99/2006, inclusiv cu modificările aduse prin prezenta ordonanță de "
             "urgență transpune Directiva 2013/36/UE a Parlamentului European.")
    assert legislatie.declarations(other, "32013L0036") == []
    own = "Art. I pct. 13 din prezenta ordonanță transpune Directiva 2013/36/UE a Parlamentului European."
    assert legislatie.declarations(own, "32013L0036")


def test_a_list_with_semicolons_and_no_colon():
    text = "Prezenta lege transpune Directiva 2010/1/UE privind ceva; Directiva (UE) 2024/825 privind altceva."
    assert legislatie.declarations(text, "32024L0825")


def test_the_genitive_names_the_kind_of_act():
    text = "Prevederile prezentei ordonanțe transpun Directiva (UE) 2024/825 a Parlamentului European."
    assert legislatie.declarations(text, "32024L0825", kind="LEGE")[0][1] is True


def test_a_broken_kept_entry_is_dropped_when_the_portal_is_down(monkeypatch):
    def down(client, deadline=None):
        raise httpx.ConnectError("jos")
    monkeypatch.setattr(legislatie, "token", down)
    bad = {"rule": legislatie.RULE, "results": {"32024L0825": {"day": "nu e o zi", "docs": []}}}
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, bad)
    assert out["results"] == {} and out["failed"] == ["32024L0825"]
    acts, notes = legislatie.acts(bad, "32024L0825")
    assert acts == [] and "nu se poate citi" in notes[0] and legislatie.complete(bad) == []


def test_no_token_renewal_after_the_budget(monkeypatch):
    asked = []
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: asked.append(1) or "t")
    clock = iter([0, 0, 1000, 1000, 1000])
    monkeypatch.setattr(legislatie.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(legislatie.time, "sleep", lambda _: None)
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, None, budget=10)
    assert asked == [1] and out["postponed"] == ["32024L0825"]


def test_an_amending_acts_own_note_after_an_inserted_article_is_its_own():
    """HG nr. 645/2021: introduce art. 15^1 în altă hotărâre, apoi nota ei: „Prezenta hotărâre transpune …”."""
    text = ("+ Articolul 15^1 (1) Colegiul stabilește metodologia. (2) Hotărârea se publică pe site. Prezenta hotărâre "
            "transpune parțial prevederile Directivei 2005/36/CE a Parlamentului European.")
    assert legislatie.declarations(text, "32005L0036", kind="HOTĂRÂRE")[0][1] is False


def test_the_acts_own_sentence_is_preferred():
    doc = _doc(9, "+ Articolul 40^10 Titlu Dispozițiile prezentului capitol transpun prevederile Directivei (UE) 2024/825 "
                  "a Consiliului. ... + Articolul II Dispozițiile art. I din prezenta lege transpun Directiva (UE) 2024/825 "
                  "a Consiliului.")
    acts, _ = legislatie.acts(_archive("32024L0825", [doc]), "32024L0825")
    assert acts[0].quote.startswith("Dispozițiile art. I din prezenta lege") and acts[0].inserted is False


# --- Cazurile găsite de recenzie (2026-11-30, runda a treia) -------------------------------------------

def test_an_entry_missing_any_field_read_by_acts_is_dropped():
    good = _doc(9, "Prezenta lege transpune Directiva (UE) 2024/825 a Parlamentului European. Art. 2. - T.")
    assert legislatie._valid({"day": "2026-11-30", "docs": [good], "incomplete": []})
    for broken in [{k: v for k, v in good.items() if k != "tip"}, {**good, "ferestre": [None]},
                   {**good, "ferestre": [["0", "text"]]}, {**good, "lungime": "12"}]:
        archive = _archive("32024L0825", [broken])
        assert not legislatie._valid(archive["results"]["32024L0825"])
        acts, notes = legislatie.acts(archive, "32024L0825")
        assert acts == [] and "nu se poate citi" in notes[0] and legislatie.complete(archive) == []


def test_the_caret_rule_needs_a_named_part_of_an_act():
    for kind, subject in [("NORMĂ", "Prezenta normă"), ("REGULAMENT", "Prezentul regulament")]:
        text = f"+ Articolul 15^1 (1) Text. {subject} transpune Directiva (UE) 2024/825 a Parlamentului European."
        assert legislatie.declarations(text, "32024L0825", kind=kind)[0][1] is False, kind
    part = "+ Articolul 15^1 Titlu Dispozițiile prezentului titlu transpun Directiva (UE) 2024/825 a Consiliului."
    assert legislatie.declarations(part, "32024L0825", kind="LEGE")[0][1] is True


# --- Întrebarea din România (scripts/legislatie_local.sh) -------------------------------------------------

def test_carry_keeps_old_results_and_lists_what_to_ask(capsys):
    """Rularea de pe GitHub nu întreabă portalul (îl refuză): păstrează rezultatele și scrie lista de întrebat."""
    prev = _archive("32008L0048", [], day=date(2026, 11, 28))
    out = legislatie.carry({"32024L0825": "deadline", "32008L0048": "open_case"}, DAY, prev)
    assert out["celexes"] == {"32008L0048": "open_case", "32024L0825": "deadline"}
    assert out["results"] == prev["results"] and out["postponed"] == ["32024L0825"]
    assert "scripts/legislatie_local.sh" in capsys.readouterr().out
    assert legislatie.carry({"32024L0825": "deadline"}, DAY, None)["results"] == {}
    assert "nu există încă rezultate anterioare" in capsys.readouterr().out


def test_main_asks_the_portal_for_the_listed_directives(tmp_path, monkeypatch):
    archive = legislatie.carry({"32024L0825": "deadline"}, DAY, None)
    src, out = tmp_path / "in.json", tmp_path / "out.json"
    src.write_text(__import__("json").dumps(archive))
    asked = []

    def fake_fetch(client, celexes, day, previous, budget=legislatie.BUDGET_SECONDS, accepted=None, saved=None,
                   on_result=None, todo_out=None, saved_asked=None, on_asked=None):
        asked.append(celexes)
        accepted.extend(celexes)
        return {"rule": legislatie.RULE, "celexes": celexes, "failed": [], "postponed": [],
                "results": {c: {"day": day.isoformat(), "docs": [], "incomplete": [], "windows": legislatie.WINDOWS} for c in celexes}}

    monkeypatch.setattr(legislatie, "fetch", fake_fetch)
    assert legislatie.main([str(src), str(out), str(tmp_path / "accepted.json")]) == 0
    assert asked == [{"32024L0825": "deadline"}]
    assert __import__("json").loads((tmp_path / "accepted.json").read_text()) == ["32024L0825"]
    assert "32024L0825" in __import__("json").loads(out.read_text())["results"]
    src.write_text('{"rule": "transpune-v1", "results": {}}')  # o arhivă fără listă: nimic de întrebat
    assert legislatie.main([str(src), str(out)]) == 1


def _entry(day, incomplete=(), docs=()):
    return {"day": day.isoformat(), "docs": list(docs), "incomplete": list(incomplete), "windows": legislatie.WINDOWS}


def test_merge_puts_only_fresh_results_into_a_changed_archive(tmp_path, capsys):
    """Arhiva de pe `data` s-a schimbat de la interogare: lista, regula și starea ei rămân, intră numai ce s-a primit acum."""
    old, today = date(2026, 12, 1), date(2026, 12, 3)
    names = "ABCDEFGH"
    base = {"rule": legislatie.RULE, "celexes": {c: "deadline" for c in names},
            "results": {c: _entry(old) for c in names}, "failed": [], "postponed": list(names)}
    fresh = {**base, "results": {**base["results"], "A": _entry(today), "B": _entry(today, ["2024/1"]),
                                 "C": _entry(today), "D": _entry(today), "F": _entry(today), "G": _entry(today),
                                 "H": _entry(today)}, "failed": ["E"], "postponed": []}
    accepted = ["A", "B", "C", "D", "F", "G", "H"]  # E a eșuat local
    target = {"rule": legislatie.RULE, "celexes": {c: "deadline" for c in "ABCEFGHX"},
              "results": {"A": _entry(old), "B": _entry(old),
                          "C": {**_entry(today), "found": 1},  # alt push, aceeași zi: ordinea nu se poate stabili
                          "E": {**_entry(today), "found": 2},  # alt push a reușit unde scriptul local a eșuat
                          "F": {"day": "2026-12-xx", "docs": [], "incomplete": [], "windows": legislatie.WINDOWS},  # alt push, zi ilizibilă
                          "G": {**_entry(old), "day": "20261130"}},  # alt push, zi în formă ISO compactă, mai veche
              "failed": ["X"], "postponed": ["A", "B", "E", "H", "X"]}
    # D: proaspătă, dar nu mai e urmărită; H: proaspătă, fără rezultat în țintă.
    merged = legislatie.merge(base, fresh, accepted, target)
    assert merged["celexes"] == target["celexes"] and merged["rule"] == legislatie.RULE
    assert merged["results"]["A"] == _entry(today)  # proaspăt, ținta neschimbată
    assert merged["results"]["B"] == _entry(old)  # incomplet: nu înlocuiește un rezultat complet
    assert merged["results"]["C"] == target["results"]["C"]
    assert merged["results"]["E"] == target["results"]["E"]
    assert merged["results"]["F"] == target["results"]["F"]
    assert merged["results"]["G"] == _entry(today)  # 30 noiembrie < 3 decembrie, deși "20261130" > "2026-12-03"
    assert merged["results"]["H"] == _entry(today) and "D" not in merged["results"]
    assert merged["failed"] == ["X"] and merged["postponed"] == ["B", "E", "X"]
    assert "3 rezultate proaspete" in capsys.readouterr().out
    # Același rezultat primit din nou azi (identic cu baza) intră, fiindcă e salvat în progres.
    again = {**base, "results": {**base["results"], "A": _entry(today)}}
    assert legislatie.merge(again, again, ["A"], target, {"A": _entry(today)})["results"]["A"] == _entry(today)
    # O intrare stricată, neschimbată de la interogare, e înlocuită.
    broken = {**target, "results": {**target["results"], "A": {"day": "x"}}}
    assert legislatie.merge({**base, "results": {**base["results"], "A": {"day": "x"}}}, fresh, ["A"], broken)[
        "results"]["A"] == _entry(today)
    # O intrare adăugată în țintă după interogare (baza nu o avea), cu zi ilizibilă, rămâne.
    added = {**target, "results": {**target["results"], "A": None}}
    assert legislatie.merge({**base, "results": {}}, fresh, ["A"], added)["results"]["A"] is None
    # O țintă cu `failed` sau `postponed` stricate nu se îmbină.
    assert legislatie.merge(base, fresh, accepted, {**target, "failed": "ABC"}) is None
    assert legislatie.merge(base, fresh, accepted, {**target, "postponed": [1]}) is None
    for key in ("failed", "postponed", "celexes", "results"):
        assert legislatie.merge(base, fresh, accepted, {k: v for k, v in target.items() if k != key}) is None
    for celexes in ({"A": None}, {}, ["A"]):  # o listă pe care `main` ar refuza-o
        assert legislatie.merge(base, fresh, accepted, {**target, "celexes": celexes}) is None
    assert legislatie.merge(base, fresh, accepted, {**target, "results": []}) is None
    # Altă regulă: nu se îmbină; prin linia de comandă, codul de ieșire 1, la fel pentru un fișier stricat.
    assert legislatie.merge(base, fresh, accepted, {**target, "rule": "alta"}) is None
    paths = [tmp_path / n for n in ("base.json", "fresh.json", "accepted.json", "target.json", "out.json")]
    for p, a in zip(paths, (base, fresh, accepted, {**target, "rule": "alta"})):
        p.write_text(__import__("json").dumps(a))
    assert legislatie.merge_main([str(p) for p in paths]) == 1
    paths[3].write_text("{")
    assert legislatie.merge_main([str(p) for p in paths]) == 1
    paths[3].write_text(__import__("json").dumps(target))
    assert legislatie.merge_main([str(p) for p in paths]) == 0
    assert __import__("json").loads(paths[4].read_text())["results"]["A"] == _entry(today)


def test_the_budget_starts_before_the_token_and_bounds_retry_pauses(monkeypatch):
    """Termenul pornește înaintea cererii de token; o pauză de reîncercare care l-ar depăși nu mai începe."""
    requests = []
    with httpx.Client(transport=httpx.MockTransport(lambda r: requests.append(r) or httpx.Response(500))) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, None, budget=-1)
        assert out["postponed"] == ["32024L0825"] and out["failed"] == [] and requests == []
        slept = []
        monkeypatch.setattr(legislatie.time, "sleep", slept.append)
        with pytest.raises(legislatie.OutOfTime):
            legislatie.token(client, legislatie.time.monotonic() + 3)  # prima pauză ar fi de 5 s
    assert len(requests) == 1 and slept == []


def test_progress_survives_an_interruption_and_is_not_asked_again(tmp_path, monkeypatch, capsys):
    """Ctrl-C în mijlocul interogării: ce s-a primit se scrie; execuția următoare nu mai întreabă acele directive."""
    archive = legislatie.carry({"32024L0825": "deadline", "32024L1069": "deadline"}, DAY, None)
    src, out, acc, prog = (tmp_path / n for n in ("in.json", "out.json", "acc.json", "progres.json"))
    src.write_text(__import__("json").dumps(archive))
    monkeypatch.setattr(legislatie, "date", type("D", (date,), {"today": classmethod(lambda cls: DAY)}))
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    asked = []

    def interrupted(client, tok, celex, deadline=None, shown=(), state=None):
        asked.append(celex)
        if len(asked) == 2:
            raise KeyboardInterrupt
        return {"docs": [], "found": 0, "incomplete": [], "skipped": 0, "windows": legislatie.WINDOWS}

    monkeypatch.setattr(legislatie, "fetch_one", interrupted)
    with pytest.raises(KeyboardInterrupt):
        legislatie.main([str(src), str(out), str(acc), str(prog)])
    first = asked[0]
    assert list(__import__("json").loads(prog.read_text())["results"]) == [first]
    asked.clear()
    monkeypatch.setattr(legislatie, "fetch_one", lambda client, tok, celex, deadline=None, shown=(), state=None: asked.append(celex) or
                        {"docs": [], "found": 0, "incomplete": [], "skipped": 0, "windows": legislatie.WINDOWS})
    assert legislatie.main([str(src), str(out), str(acc), str(prog)]) == 0
    assert first not in asked and len(asked) == 1
    assert sorted(__import__("json").loads(acc.read_text())) == ["32024L0825", "32024L1069"]
    assert "1 directive întrebate acum, 1 păstrate de o execuție întreruptă" in capsys.readouterr().out


def test_kept_progress_never_replaces_a_newer_or_complete_result():
    older, newer = date(2026, 11, 28), date(2026, 11, 29)
    entry = {"day": newer.isoformat(), "docs": [], "incomplete": [], "windows": legislatie.WINDOWS}
    assert legislatie._newer(entry, None) and legislatie._newer(entry, {**entry, "day": older.isoformat()})
    assert not legislatie._newer(entry, entry)
    assert not legislatie._newer({**entry, "incomplete": ["q"]}, {**entry, "day": older.isoformat()})


def test_a_slow_response_body_stops_at_the_deadline(monkeypatch):
    """httpx aplică timeout-ul fiecărei citiri: un corp care curge încet se oprește la termen, nu după el."""
    now = [0.0]
    monkeypatch.setattr(legislatie.time, "monotonic", lambda: now[0])

    def trickle():
        for _ in range(100):
            now[0] += 1  # fiecare bucată vine după o secundă, sub timeout-ul unei citiri
            yield b" "

    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=trickle()))) as client:
        with pytest.raises(legislatie.OutOfTime):
            legislatie.token(client, 10)
    assert now[0] <= 11


def test_kept_results_alone_do_not_hide_a_silent_portal(tmp_path, monkeypatch):
    """Rezultatele păstrate de o execuție întreruptă nu înseamnă că portalul răspunde: codul de ieșire rămâne 1."""
    archive = legislatie.carry({"32024L0825": "deadline", "32024L1069": "deadline"}, DAY, None)
    src, out, acc, prog = (tmp_path / n for n in ("in.json", "out.json", "acc.json", "progres.json"))
    src.write_text(__import__("json").dumps(archive))
    prog.write_text(__import__("json").dumps({"rule": legislatie.RULE, "results": {
        "32024L0825": {"day": DAY.isoformat(), "docs": [], "found": 0, "incomplete": [], "skipped": 0, "windows": legislatie.WINDOWS}}}))
    monkeypatch.setattr(legislatie, "date", type("D", (date,), {"today": classmethod(lambda cls: DAY)}))

    def down(client, deadline=None):
        raise httpx.ConnectError("jos")

    monkeypatch.setattr(legislatie, "token", down)
    assert legislatie.main([str(src), str(out), str(acc), str(prog)]) == 1
    assert __import__("json").loads(acc.read_text()) == ["32024L0825"]


def test_a_complete_kept_result_replaces_an_incomplete_one_from_the_same_day():
    entry = {"day": DAY.isoformat(), "docs": [], "incomplete": [], "windows": legislatie.WINDOWS}
    assert legislatie._newer(entry, {**entry, "incomplete": ["q"]})
    assert not legislatie._newer({**entry, "incomplete": ["q"]}, {**entry, "incomplete": ["r"]})


def test_merge_keeps_a_directive_pending_when_only_its_kept_result_is_new():
    """Un rezultat de ieri, păstrat, nu scoate din `postponed`/`failed` o directivă care azi a fost amânată."""
    old = {"day": date(2026, 11, 28).isoformat(), "docs": [], "incomplete": [], "windows": legislatie.WINDOWS}
    kept = {**old, "day": date(2026, 11, 29).isoformat()}
    celexes = {"32024L0825": "deadline", "32024L1069": "deadline"}
    base = {"rule": legislatie.RULE, "celexes": celexes, "results": {"32024L0825": old, "32024L1069": old},
            "failed": [], "postponed": []}
    target = {**base, "celexes": {**celexes, "32024L0001": "deadline"}, "postponed": ["32024L0825", "32024L1069"]}
    fresh = {**base, "results": {"32024L0825": kept, "32024L1069": kept}, "failed": ["32024L1069"],
             "postponed": ["32024L0825"]}
    merged = legislatie.merge(base, fresh, ["32024L0825", "32024L1069"], target)
    assert merged["results"]["32024L0825"] == kept and merged["results"]["32024L1069"] == kept
    assert merged["postponed"] == ["32024L0825", "32024L1069"]
    fresh = {**fresh, "failed": [], "postponed": []}
    assert legislatie.merge(base, fresh, ["32024L0825", "32024L1069"], target)["postponed"] == []


def test_progress_is_written_after_every_result_and_a_ctrl_c_waits_for_the_file(tmp_path, monkeypatch):
    path = tmp_path / "progres.json"
    progress = legislatie.Progress(str(path))
    progress.add("32024L0825", {"day": DAY.isoformat()})
    assert "32024L0825" in __import__("json").loads(path.read_text())["results"]
    dump = legislatie.json.dump

    def interrupted_dump(data, f, **kw):
        __import__("os").kill(__import__("os").getpid(), __import__("signal").SIGINT)
        dump(data, f, **kw)

    monkeypatch.setattr(legislatie.json, "dump", interrupted_dump)
    with pytest.raises(KeyboardInterrupt):
        progress.add("32024L1069", {"day": DAY.isoformat()})
    assert sorted(__import__("json").loads(path.read_text())["results"]) == ["32024L0825", "32024L1069"]
    assert [p.name for p in tmp_path.iterdir()] == ["progres.json"]


def test_a_blocked_read_is_interrupted_at_the_deadline():
    """Fiecare citire e sub timeout, dar cererea întreagă ar trece de termen: se oprește la termen."""
    import time as real

    def stalled():
        yield b" "
        real.sleep(5)  # o citire blocată, mai scurtă decât timeout-ul ei
        yield b" "

    start = real.monotonic()
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=stalled()))) as client:
        with pytest.raises(legislatie.OutOfTime):
            legislatie.token(client, real.monotonic() + 0.5)
    assert real.monotonic() - start < 2
    assert __import__("signal").getitimer(__import__("signal").ITIMER_REAL) == (0.0, 0.0)


def test_what_was_asked_today_is_not_asked_again_and_needs_no_token(monkeypatch):
    """Rezultatul de azi e și în arhivă, și în progres: nu se mai întreabă și nu se cere niciun token."""
    entry = {"day": DAY.isoformat(), "docs": [], "found": 0, "incomplete": [], "skipped": 0, "windows": legislatie.WINDOWS}
    archive = {**legislatie.carry({"32024L0825": "deadline"}, DAY, None), "results": {"32024L0825": entry}}
    requests = []
    with httpx.Client(transport=httpx.MockTransport(lambda r: requests.append(r) or httpx.Response(500))) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, archive, accepted=[],
                               saved={"32024L0825": entry})
    assert requests == [] and out["results"] == {"32024L0825": entry}
    assert out["failed"] == [] and out["postponed"] == []


def test_an_incomplete_answer_from_today_kept_in_progress_counts_as_failed():
    """Aceeași regulă ca la un răspuns primit acum: rezultatul complet de ieri rămâne, directiva e „eșuată”, iar
    portalul nu se mai întreabă."""
    yesterday = {"day": date(2026, 11, 29).isoformat(), "docs": [], "found": 0, "incomplete": [], "skipped": 0, "windows": legislatie.WINDOWS}
    today = {**yesterday, "day": DAY.isoformat(), "incomplete": ["2024/825"]}
    archive = {**legislatie.carry({"32024L0825": "deadline"}, DAY, None), "results": {"32024L0825": yesterday}}
    requests = []
    with httpx.Client(transport=httpx.MockTransport(lambda r: requests.append(r) or httpx.Response(500))) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, archive, accepted=[],
                               saved={"32024L0825": today})
    assert requests == [] and out["results"] == {"32024L0825": yesterday}
    assert out["failed"] == ["32024L0825"] and out["postponed"] == []


def test_exit_code_counts_only_what_had_to_be_asked_now(tmp_path, monkeypatch):
    """Totul întrebat deja azi (A complet de publicat, B incomplet): nicio cerere și codul 0, ca scriptul să publice.
    O directivă de întrebat acum, la un portal mut: codul 1."""
    json = __import__("json")
    old = {"day": date(2026, 11, 28).isoformat(), "docs": [], "found": 0, "incomplete": [], "skipped": 0, "windows": legislatie.WINDOWS}
    celexes = {"32024L0825": "deadline", "32024L1069": "deadline"}
    archive = {**legislatie.carry(celexes, DAY, None), "results": {c: old for c in celexes}}
    src, out, acc, prog = (tmp_path / n for n in ("in.json", "out.json", "acc.json", "progres.json"))
    src.write_text(json.dumps(archive))
    progress = {"32024L0825": {**old, "day": DAY.isoformat()},
                "32024L1069": {**old, "day": DAY.isoformat(), "incomplete": ["2024/1.069"]}}
    prog.write_text(json.dumps({"rule": legislatie.RULE, "results": progress}))
    monkeypatch.setattr(legislatie, "date", type("D", (date,), {"today": classmethod(lambda cls: DAY)}))
    requests = []
    real_client = httpx.Client
    monkeypatch.setattr(legislatie.httpx, "Client", lambda **kw: real_client(
        transport=httpx.MockTransport(lambda r: requests.append(r) or httpx.Response(500)), **kw))
    assert legislatie.main([str(src), str(out), str(acc), str(prog)]) == 0
    assert requests == [] and json.loads(out.read_text())["failed"] == ["32024L1069"]
    prog.write_text(json.dumps({"rule": legislatie.RULE, "results": {"32024L0825": progress["32024L0825"]}}))
    monkeypatch.setattr(legislatie.time, "sleep", lambda _: None)
    assert legislatie.main([str(src), str(out), str(acc), str(prog)]) == 1


def test_every_kept_result_is_reevaluated_against_a_changed_archive():
    """A e identic în progres și în arhiva interogată, B e nou; după un push refuzat, arhiva nouă are pentru A un
    rezultat mai vechi: A intră și el, nu numai B. C, apărută în arhiva nouă, își păstrează starea de acolo."""
    old = {"day": date(2026, 11, 28).isoformat(), "docs": [], "incomplete": [], "windows": legislatie.WINDOWS}
    now = {**old, "day": DAY.isoformat()}
    celexes = {"32024L0825": "deadline", "32024L1069": "deadline"}
    base = {"rule": legislatie.RULE, "celexes": celexes, "results": {"32024L0825": now, "32024L1069": old},
            "failed": [], "postponed": []}
    fresh = {**base, "results": {"32024L0825": now, "32024L1069": now}}
    accepted = ["32024L0825", "32024L1069"]  # `fetch` pune aici tot progresul, nu numai ce e nou față de `base`
    target = {**base, "celexes": {**celexes, "32024L0001": "deadline"}, "postponed": ["32024L0001"],
              "results": {"32024L0825": old, "32024L1069": old}}
    merged = legislatie.merge(base, fresh, accepted, target, {"32024L0825": now, "32024L1069": now})
    assert merged["results"]["32024L0825"] == now and merged["results"]["32024L1069"] == now
    assert merged["postponed"] == ["32024L0001"] and "32024L0001" not in merged["results"]
    unchanged = {**base, "results": {"32024L0825": now, "32024L1069": now}}  # un rezultat păstrat mai vechi nu intră
    assert legislatie.merge(base, {**fresh, "results": {"32024L0825": old, "32024L1069": now}}, accepted,
                            unchanged)["results"]["32024L0825"] == now


def test_merge_uses_the_values_kept_in_progress():
    """Baza are A complet (1.12), progresul A incomplet (3.12, deci `fetch` păstrează în `fresh` rezultatul complet),
    ținta nouă A incomplet (2.12): intră rezultatul din progres, mai nou, nu cel din `fresh`. O directivă urmărită
    numai de ținta nouă primește și ea rezultatul din progres."""
    complete = {"day": "2026-12-01", "docs": [], "found": 0, "incomplete": [], "skipped": 0, "windows": legislatie.WINDOWS}
    mine = {**complete, "day": "2026-12-03", "incomplete": ["2024/825"]}
    theirs = {**complete, "day": "2026-12-02", "incomplete": ["2024/825"]}
    other = {**complete, "day": "2026-12-03"}
    archive = {**legislatie.carry({"32024L0825": "deadline"}, date(2026, 12, 3), None),
               "results": {"32024L0825": complete}}
    accepted: list[str] = []
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))) as client:
        fresh = legislatie.fetch(client, {"32024L0825": "deadline"}, date(2026, 12, 3), archive, accepted=accepted,
                                 saved={"32024L0825": mine, "32024L1069": other})
    assert fresh["results"]["32024L0825"] == complete
    target = {**archive, "celexes": {"32024L0825": "deadline", "32024L1069": "deadline"},
              "results": {"32024L0825": theirs}, "postponed": ["32024L1069"]}
    merged = legislatie.merge(archive, fresh, accepted, target, {"32024L0825": mine, "32024L1069": other})
    assert merged["results"] == {"32024L0825": mine, "32024L1069": other} and merged["postponed"] == []


def test_an_incomplete_answer_is_kept_in_progress_and_not_asked_again(tmp_path, monkeypatch):
    """Un răspuns incomplet, peste un rezultat complet, intră în progres: după o întrerupere, directiva rămâne
    eșuată și portalul o întreabă o singură dată."""
    json = __import__("json")
    complete = {"day": date(2026, 11, 28).isoformat(), "docs": [], "found": 0, "incomplete": [], "skipped": 0, "windows": legislatie.WINDOWS}
    celexes = {"32024L0825": "deadline", "32024L1069": "deadline"}
    archive = {**legislatie.carry(celexes, DAY, None), "results": {c: complete for c in celexes}}
    src, out, acc, prog = (tmp_path / n for n in ("in.json", "out.json", "acc.json", "progres.json"))
    src.write_text(json.dumps(archive))
    monkeypatch.setattr(legislatie, "date", type("D", (date,), {"today": classmethod(lambda cls: DAY)}))
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    asked = []

    def first(client, tok, celex, deadline=None, shown=(), state=None):
        asked.append(celex)
        if celex == "32024L1069":
            raise KeyboardInterrupt
        return {"docs": [], "found": 0, "incomplete": ["2024/825"], "skipped": 0, "windows": legislatie.WINDOWS}

    monkeypatch.setattr(legislatie, "fetch_one", first)
    with pytest.raises(KeyboardInterrupt):
        legislatie.main([str(src), str(out), str(acc), str(prog)])
    monkeypatch.setattr(legislatie, "fetch_one", lambda client, tok, celex, deadline=None, shown=(), state=None: asked.append(celex) or
                        {"docs": [], "found": 0, "incomplete": [], "skipped": 0, "windows": legislatie.WINDOWS})
    assert legislatie.main([str(src), str(out), str(acc), str(prog)]) == 0
    assert asked.count("32024L0825") == 1
    result = json.loads(out.read_text())
    assert result["failed"] == ["32024L0825"] and result["results"]["32024L0825"] == complete


def test_an_incomplete_answer_never_replaces_a_kept_complete_result(tmp_path, monkeypatch, capsys):
    """Arhiva are A complet (28.11), progresul A complet (29.11), azi vine A incomplet: progresul păstrează
    rezultatul din 29.11 și marchează A întrebată; o reluare din aceeași zi (după o întrerupere sau un push eșuat)
    lasă A eșuată, cu rezultatul din 29.11, fără o cerere nouă. Bilanțul nu numără negativ."""
    json = __import__("json")
    complete = {"day": date(2026, 11, 28).isoformat(), "docs": [], "found": 0, "incomplete": [], "skipped": 0, "windows": legislatie.WINDOWS}
    kept = {**complete, "day": date(2026, 11, 29).isoformat()}
    celexes = {"32024L0825": "deadline"}
    archive = {**legislatie.carry(celexes, DAY, None), "results": {"32024L0825": complete}}
    src, out, acc, prog = (tmp_path / n for n in ("in.json", "out.json", "acc.json", "progres.json"))
    src.write_text(json.dumps(archive))
    prog.write_text(json.dumps({"rule": legislatie.RULE, "results": {"32024L0825": kept}}))
    monkeypatch.setattr(legislatie, "date", type("D", (date,), {"today": classmethod(lambda cls: DAY)}))
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    asked = []
    monkeypatch.setattr(legislatie, "fetch_one", lambda client, tok, celex, deadline=None, shown=(), state=None: asked.append(celex) or
                        {"docs": [], "found": 0, "incomplete": ["q"], "skipped": 0, "windows": legislatie.WINDOWS})
    assert legislatie.main([str(src), str(out), str(acc), str(prog)]) == 0
    assert "1 directive întrebate acum, 0 păstrate" in capsys.readouterr().out
    saved = json.loads(prog.read_text())
    assert saved["results"]["32024L0825"] == kept and saved["asked"] == {"32024L0825": DAY.isoformat()}
    assert legislatie.main([str(src), str(out), str(acc), str(prog)]) == 0
    assert asked == ["32024L0825"]
    result = json.loads(out.read_text())
    assert result["failed"] == ["32024L0825"] and result["results"]["32024L0825"] == kept
    target = {**archive, "results": {**archive["results"], "32024L0001": complete},
              "celexes": {**celexes, "32024L0001": "deadline"}}
    merged = legislatie.merge(archive, result, json.loads(acc.read_text()), target, saved["results"])
    assert merged["results"]["32024L0825"] == kept


def test_merge_keeps_the_archives_complete_result_of_the_same_day():
    """Ținta s-a schimbat numai la B: pentru A, din aceeași zi, rămâne rezultatul complet al arhivei, nu altul din
    progres."""
    a = {"day": DAY.isoformat(), "docs": [], "incomplete": [], "windows": legislatie.WINDOWS}
    mine = {**a, "skipped": 1}  # alt rezultat complet, valid, din aceeași zi
    celexes = {"32024L0825": "deadline", "32024L1069": "deadline"}
    base = {"rule": legislatie.RULE, "celexes": celexes, "results": {"32024L0825": a}, "failed": [], "postponed": []}
    target = {**base, "results": {"32024L0825": a, "32024L1069": a}}
    merged = legislatie.merge(base, base, ["32024L0825"], target, {"32024L0825": mine})
    assert merged["results"]["32024L0825"] == a


def test_a_mark_made_now_is_listed_so_the_script_checks_the_remote():
    """A are un rezultat complet, progresul (dat) e gol, portalul răspunde azi incomplet: marcajul intră și în `accepted`,
    ca scriptul să verifice ramura `data` înainte de a șterge progresul."""
    complete = {"day": date(2026, 12, 1).isoformat(), "docs": [], "found": 0, "incomplete": [], "skipped": 0, "windows": legislatie.WINDOWS}
    archive = {**legislatie.carry({"32024L0825": "deadline"}, DAY, None), "results": {"32024L0825": complete},
               "failed": ["32024L0825"]}
    accepted: list[str] = []
    marks = {}
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))) as client:
        legislatie.token, real = (lambda c, deadline=None: "t"), legislatie.token
        legislatie.fetch_one, real_one = (lambda client, tok, celex, deadline=None, shown=(), state=None:
                                          {"docs": [], "found": 0, "incomplete": ["q"], "skipped": 0, "windows": legislatie.WINDOWS}), legislatie.fetch_one
        try:
            out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, archive, accepted=accepted,
                                   saved_asked={}, on_asked=marks.__setitem__)
        finally:
            legislatie.token, legislatie.fetch_one = real, real_one
    assert accepted == ["32024L0825"] and marks == {"32024L0825": DAY.isoformat()}
    assert out["results"]["32024L0825"] == complete and out["failed"] == ["32024L0825"]


def test_an_older_kept_result_does_not_clear_the_targets_postponed_state(tmp_path):
    """Baza urmărește numai A; progresul are B complet din 2.12; ținta din 3.12 adaugă B și o amână: rezultatul din
    2.12 intră, dar B rămâne amânată. `merge_main` ia ziua țintei din calea ei."""
    json = __import__("json")
    a = {"day": "2026-12-03", "docs": [], "incomplete": [], "windows": legislatie.WINDOWS}
    b = {**a, "day": "2026-12-02"}
    base = {"rule": legislatie.RULE, "celexes": {"32024L0825": "deadline"}, "results": {"32024L0825": a},
            "failed": [], "postponed": []}
    target = {**base, "celexes": {"32024L0825": "deadline", "32024L1069": "deadline"}, "postponed": ["32024L1069"]}
    merged = legislatie.merge(base, base, [], target, {"32024L1069": b}, date(2026, 12, 3))
    assert merged["results"]["32024L1069"] == b and merged["postponed"] == ["32024L1069"]
    assert legislatie.merge(base, base, [], target, {"32024L1069": {**b, "day": "2026-12-03"}},
                            date(2026, 12, 3))["postponed"] == []
    folder = tmp_path / "data" / "raw" / "2026-12-03" / "_registry"
    folder.mkdir(parents=True)
    paths = {n: tmp_path / f"{n}.json" for n in ("base", "fresh", "accepted", "out", "progres")}
    paths["target"] = folder / "legislatie_ro.json"
    for n, v in (("base", base), ("fresh", base), ("accepted", []), ("target", target),
                 ("progres", {"rule": legislatie.RULE, "results": {"32024L1069": b}})):
        paths[n].write_text(json.dumps(v))
    assert legislatie.merge_main([str(paths[n]) for n in ("base", "fresh", "accepted", "target", "out", "progres")]) == 0
    assert json.loads(paths["out"].read_text())["postponed"] == ["32024L1069"]


def test_a_mark_alone_never_republishes_the_queried_result():
    """A are în baza interogată un rezultat complet din 1.12; azi a venit un răspuns incomplet (numai marcaj);
    ținta urmărește A, dar nu mai are rezultat pentru ea: `merge` nu pune înapoi rezultatul bazei."""
    a = {"day": "2026-12-01", "docs": [], "incomplete": [], "windows": legislatie.WINDOWS}
    base = {"rule": legislatie.RULE, "celexes": {"32024L0825": "deadline"}, "results": {"32024L0825": a},
            "failed": [], "postponed": []}
    fresh = {**base, "failed": ["32024L0825"]}
    target = {**base, "results": {}}
    merged = legislatie.merge(base, fresh, ["32024L0825"], target, {}, date(2026, 12, 3))
    assert merged["results"] == {}


def test_without_progress_a_result_received_again_is_imported(monkeypatch):
    """Fără fișier de progres: A primește a doua oară același rezultat complet (identic cu arhiva interogată), iar ținta
    o urmărește fără rezultat; `merge` îl importă, fiindcă `accepted` are numai rezultatele primite efectiv."""
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    celexes = {"32024L0825": "deadline"}
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=_soap_response("")))) as client:
        base = legislatie.fetch(client, celexes, DAY, None)
        accepted: list[str] = []
        fresh = legislatie.fetch(client, celexes, DAY, base, accepted=accepted, budget=10**6)
    assert accepted == ["32024L0825"] and fresh["results"] == base["results"]
    target = {**base, "results": {}}
    merged = legislatie.merge(base, fresh, accepted, target)
    assert merged["results"] == base["results"]


def test_without_progress_a_mark_never_republishes_the_queried_result(tmp_path, monkeypatch):
    """Prin `main` și `merge_main` reale: arhiva are A complet din 28.11, portalul răspunde azi incomplet. Fără
    progres, A nu intră în listă; cu un progres dat, dar stricat la `merge`, lista o are, iar ținta tot nu primește
    rezultatul bazei."""
    import json

    complete = {"day": "2026-11-28", "docs": [], "found": 0, "incomplete": [], "skipped": 0, "windows": legislatie.WINDOWS}
    archive = {**legislatie.carry({"32024L0825": "deadline"}, DAY, None), "results": {"32024L0825": complete}}
    names = ("in", "out", "acc", "target", "merged", "prog")
    paths = {n: tmp_path / f"{n}.json" for n in names}
    paths["in"].write_text(json.dumps(archive))
    paths["target"].write_text(json.dumps({**archive, "results": {}}))
    monkeypatch.setattr(legislatie, "date", type("D", (date,), {"today": classmethod(lambda cls: DAY)}))
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    monkeypatch.setattr(legislatie, "fetch_one", lambda client, tok, celex, deadline=None, shown=(), state=None:
                        {"docs": [], "found": 10, "incomplete": ["2024/825"], "skipped": 0, "windows": legislatie.WINDOWS})
    assert legislatie.main([str(paths[n]) for n in ("in", "out", "acc")]) == 0  # portalul a răspuns
    assert json.loads(paths["acc"].read_text()) == []
    assert legislatie.merge_main([str(paths[n]) for n in ("in", "out", "acc", "target", "merged")]) == 0
    assert json.loads(paths["merged"].read_text())["results"] == {}
    assert legislatie.main([str(paths[n]) for n in ("in", "out", "acc", "prog")]) == 0
    assert json.loads(paths["acc"].read_text()) == ["32024L0825"]
    paths["prog"].write_text("{stricat")
    assert legislatie.merge_main([str(paths[n]) for n in ("in", "out", "acc", "target", "merged", "prog")]) == 0
    assert json.loads(paths["merged"].read_text())["results"] == {}


def test_a_given_but_missing_progress_counts_as_empty(tmp_path):
    """`merge_main` cu o cale de progres care nu există și o listă care are numai marcajul: ținta rămâne fără rezultat."""
    import json

    a = {"day": "2026-11-28", "docs": [], "found": 0, "incomplete": [], "skipped": 0, "windows": legislatie.WINDOWS}
    base = {**legislatie.carry({"32024L0825": "deadline"}, DAY, None), "results": {"32024L0825": a}}
    paths = {n: tmp_path / f"{n}.json" for n in ("base", "fresh", "acc", "target", "out")}
    for n, v in (("base", base), ("fresh", {**base, "failed": ["32024L0825"]}), ("acc", ["32024L0825"]),
                 ("target", {**base, "results": {}})):
        paths[n].write_text(json.dumps(v))
    args = [str(paths[n]) for n in ("base", "fresh", "acc", "target", "out")] + [str(tmp_path / "lipsa.json")]
    assert legislatie.merge_main(args) == 0
    assert json.loads(paths["out"].read_text())["results"] == {}


# --- Fraza lungă, ferestrele vechi, măsura fără dată (2026-12-29) -----------------------------------------

# Nota finală a HG nr. 907/2025 (MO nr. 991 din 28 octombrie 2025), cu titlurile directivelor întregi: de la „transpune”
# până la ultima directivă sunt vreo 2.300 de caractere.
_OJ = "publicată în Jurnalul Oficial al Uniunii Europene (JOUE), seria L, nr. "
_ETS = "de stabilire a unui sistem de comercializare a cotelor de emisie de gaze cu efect de seră în cadrul Comunității"
HG_907 = (
    " + Articolul 63 În tot cuprinsul actelor normative în vigoare, trimiterea la Hotărârea Guvernului nr. 780/2006 se "
    "înlocuiește cu trimiterea la prezenta hotărâre. * Prezenta hotărâre transpune prevederile Directivei 2003/87/CE a "
    f"Parlamentului European și a Consiliului din 13 octombrie 2003 {_ETS} și de modificare a Directivei 96/61/CE a Consiliului, "
    f"{_OJ}275 din 25.10.2003, prevederile Directivei 2004/101/CE a Parlamentului European și a Consiliului din 27 octombrie "
    f"2004 de modificare a Directivei 2003/87/CE {_ETS}, în temeiul mecanismelor bazate pe proiectul din Protocolul de la "
    f"Kyoto, {_OJ}L338 din 13.11.2004, prevederile Directivei 2008/101/CE a Parlamentului European și a Consiliului din 19 "
    "noiembrie 2008 de modificare a Directivei 2003/87/CE pentru a include activitățile de aviație în sistemul de "
    f"comercializare a cotelor de emisie de gaze cu efect de seră în cadrul Comunității, {_OJ}8 din 13.01.2009, prevederile "
    "Directivei 2009/29/CE a Parlamentului European și a Consiliului din 23 aprilie 2009 de modificare a Directivei "
    "2003/87/CE în vederea îmbunătățirii și extinderii sistemului comunitar de comercializare a cotelor de emisie de gaze cu "
    f"efect de seră, {_OJ}140 din 5.06.2009, prevederile Directivei 2018/410/CE a Parlamentului European și a Consiliului din 14 "
    "martie 2018 de modificare a Directivei 2003/87/CE în vederea rentabilizării reducerii emisiilor de dioxid de carbon și a "
    f"sporirii investițiilor în acest domeniu și a Deciziei (UE) 2015/1.814, {_OJ}76 din 19.03.2018, prevederile Directivei "
    "(UE) 2023/958 a Parlamentului European și a Consiliului din 10 mai 2023 de modificare a Directivei 2003/87/CE în ceea ce "
    "privește contribuția sectorului aviației la obiectivul Uniunii de reducere a emisiilor la nivelul întregii economii și "
    f"punerea în aplicare în mod corespunzător a unei măsuri globale bazate pe piață, {_OJ}130 din 16.05.2023, și prevederile "
    f"Directivei (UE) 2023/959 a Parlamentului European și a Consiliului din 10 mai 2023 de modificare a Directivei 2003/87/CE {_ETS} "
    f"și a Deciziei (UE) 2015/1.814, {_OJ}130 din 16.05.2023. PRIM-MINISTRU ILIE-GAVRIL BOLOJAN Contrasemnează: ")


def test_the_window_reaches_the_verb_of_a_long_sentence():
    filler = "Un articol oarecare al hotărârii. " * 200
    for celex in ("32003L0087", "32018L0410", "32023L0958", "32023L0959"):
        doc = _doc("303750", filler + HG_907 + filler, tip="HOTĂRÂRE", numar="907", celex=celex)
        acts, _ = legislatie.acts(_archive(celex, [doc]), celex)
        assert [(a.number, a.inserted) for a in acts] == [("907", False)], celex
        assert acts[0].quote.startswith("Prezenta hotărâre transpune") and "BOLOJAN" not in acts[0].quote
    assert HG_907.index("2023/959") - HG_907.index("transpune") > legislatie.WINDOW_BEFORE
    # Oricât de lungă ar fi fraza, cu abrevieri oriunde în ea, și cu subiectul departe de verb.
    many = ", ale art. 5 alin. (2) din Directiva 2003/87/CE" * 1000
    for start in ("Prezenta lege transpune Directiva 2008/48/CE", "Prezenta lege asigură" + " cadrul" * 400
                  + ", și transpune Directiva 2008/48/CE"):
        long = "Altă frază. " * 300 + start + many + " și Directiva (UE) 2023/959. Sfârșit."
        at, window = legislatie._windows(long, "32023L0959")[0]
        assert at == long.index("Prezenta lege") - 1 - legislatie.WINDOW_BEFORE and window.endswith("Sfârșit.")
    # Un „transpune” dintr-o frază dinainte nu lungește fereastra.
    far = "Prezenta lege transpune Directiva 2003/87/CE. " + "Text fără legătură. " * 200 + "Directiva (UE) 2023/959 se aplică."
    assert legislatie._windows(far, "32023L0959")[0][0] == far.index("Directiva (UE)") - legislatie.WINDOW_BEFORE


def test_an_act_naming_the_one_that_transposes_is_not_shown():
    """OUG nr. 54/2026, din preambul: cea care transpune este HG nr. 907/2025."""
    text = (
        " luând în considerare că în lipsa reglementării aspectelor prevăzute în prezentul act normativ nu se realizează "
        "implementarea prevederilor Regulamentului delegat (UE) 2026/787, precum și corelarea deplină cu prevederile "
        "capitolului VII din Hotărârea Guvernului nr. 907/2025 privind stabilirea schemei de comercializare a certificatelor "
        "de emisii de gaze cu efect de seră, cu modificările ulterioare, care transpune în legislația națională prevederile "
        "Directivei (UE) 2023/959 a Parlamentului European și a Consiliului din 10 mai 2023 de modificare a Directivei "
        "2003/87/CE, având în vedere că instituțiile nu au reușit ocuparea posturilor, Guvernul României adoptă prezenta "
        "ordonanță de urgență. + Articolul 1 (1) Prezenta ordonanță de urgență reglementează unele măsuri. ")
    before = " precum și faptul că Directiva 2003/87/CE a fost modificată prin Directiva (UE) 2023/958 și Directiva (UE) 2023/959,"
    for celex in ("32023L0958", "32023L0959"):
        doc = _doc("317336", before + text, tip="ORDONANȚĂ DE URGENȚĂ", numar="54", celex=celex)
        assert doc["ferestre"] and legislatie.acts(_archive(celex, [doc]), celex) == ([], [])


def test_the_windows_of_a_huge_act_are_cut_quickly():
    """Un act de 2 MB (o listă de deșeuri) a ținut o primă formă a căutării 69 de secunde."""
    text = "Prezenta lege transpune Directiva 75/442/CEE, " + "potrivit art. I alin. (2) din Directiva 75/442/CEE; Anexa " * 40000
    began = __import__("time").monotonic()
    assert legislatie._windows(text, "31975L0442") == [[0, text]]
    # Și citirea frazei, pentru ultima directivă dintr-o enumerare de 1,6 MB.
    text = "Prezenta lege transpune " + "Directiva 2003/87/CE, JO din 1 mai 2020, " * 40000 + "Directiva (UE) 2023/959."
    assert len(legislatie.declarations(legislatie._windows(text, "32023L0959")[0][1], "32023L0959")) == 1
    assert __import__("time").monotonic() - began < 30


def test_spaces_in_the_portal_text_do_not_move_the_end_of_a_sentence():
    text = "Prezenta lege transpune " + "prevederile " * 150 + "art." + " " * 200 + "I. (2) din Directiva (UE) 2023/959."
    slim = legislatie.slim({"LinkHtml": "http://legislatie.just.ro/Public/DetaliiDocument/1", "Text": text}, "32023L0959")
    assert slim["ferestre"] == [[0, legislatie._clean(text)]] and slim["lungime"] == len(slim["ferestre"][0][1])


def test_a_result_with_old_windows_is_shown_but_asked_again():
    # fără `windows`: tăiat după regula dinainte
    shown = _doc("7", "Prezenta lege transpune Directiva 2008/48/CE. ", celex="32008L0048")
    old = {"day": "2026-12-28", "docs": [shown], "incomplete": []}
    new = {**old, "day": "2026-12-20", "windows": legislatie.WINDOWS}
    celexes = {"32008L0048": "open_case"}
    today = date(2026, 12, 29)

    def arc(entry):
        return {"rule": legislatie.RULE, "celexes": celexes, "results": {"32008L0048": entry}, "failed": [], "postponed": []}

    kept = legislatie.carry(celexes, today, arc(old))
    assert [a.doc_id for a in legislatie.acts(kept, "32008L0048")[0]] == ["7"]
    assert kept["results"] == {"32008L0048": old} and kept["postponed"] == ["32008L0048"]
    assert legislatie.carry(celexes, date(2026, 12, 21), arc(new))["postponed"] == []
    assert legislatie.complete(arc(old)) == [] and legislatie.complete(arc(new)) == ["32008L0048"]
    # Cel nou câștigă oricare ar fi zilele; cel vechi nu îl înlocuiește niciodată.
    assert legislatie._newer(new, old) and not legislatie._newer(old, new)
    assert legislatie.merge(arc(old), arc(new), ["32008L0048"], arc(old))["results"]["32008L0048"] == new
    assert legislatie.merge(arc(new), arc(old), ["32008L0048"], arc(new), {"32008L0048": old})["results"]["32008L0048"] == new
    changed = {**old, "day": "2026-12-29"}  # schimbat de altcineva după interogare, dar tot cu ferestre vechi
    assert legislatie.merge(arc(old), arc(new), ["32008L0048"], arc(changed))["results"]["32008L0048"] == new


def test_old_windows_kept_from_today_do_not_count_as_asked(monkeypatch):
    old = {"day": DAY.isoformat(), "docs": [], "incomplete": []}
    fresh = {"docs": [], "found": 0, "incomplete": [], "skipped": 0, "windows": legislatie.WINDOWS}
    monkeypatch.setattr(legislatie, "token", lambda *a: "t")
    monkeypatch.setattr(legislatie, "fetch_one", lambda *a: dict(fresh))
    out = legislatie.fetch(None, {"32024L0825": "deadline"}, DAY, None, saved={"32024L0825": old})
    assert out["results"]["32024L0825"] == {"day": DAY.isoformat(), **fresh}


def test_an_old_mark_in_progress_does_not_stop_the_question(tmp_path):
    json = __import__("json")
    path = tmp_path / "progres.json"
    marks = {"rule": legislatie.RULE, "results": {}, "asked": {"32024L0825": DAY.isoformat()}}
    path.write_text(json.dumps(marks))
    assert legislatie.Progress(str(path)).asked == {}
    path.write_text(json.dumps({**marks, "windows": legislatie.WINDOWS}))
    kept = legislatie.Progress(str(path))
    assert kept.asked == marks["asked"]
    kept.write()
    assert legislatie.Progress(str(path)).asked == marks["asked"]


def test_a_notified_measure_without_the_journal_date():
    """HG nr. 907/2025 la 2023/959: Cellar dă „991”, fără dată. La 2023/958 o dă."""
    titlu = "HOTĂRÂRE nr. 907 din 23 octombrie 2025 EMITENT GUVERNUL"
    doc = _doc("303750", HG_907, tip="HOTĂRÂRE", numar="907", titlu=titlu, celex="32023L0959")
    doc["antet"] = "HOTĂRÂRE nr. 907 Publicat în MONITORUL OFICIAL nr. 991 din 28 octombrie 2025"
    act = legislatie.acts(_archive("32023L0959", [doc]), "32023L0959")[0][0]
    m = dict(country="RO", celex="72023L0959ROU_202506119", local_id="907", journal_number="991",
             title="Hotărârea nr. 907 privind stabilirea schemei de comercializare", notified=date(2025, 11, 3))
    assert legislatie.notified(act, [Measure(**m)])
    for other in ({"local_id": "55"}, {"local_id": None}, {"journal_number": "990"}, {"journal_number": "991/2024"}, {"journal_number": None},
                  {"notified": None}, {"notified": date(2025, 10, 27)}, {"notified": date(2026, 10, 29)},
                  {"title": "Hotărârea nr. 907/2016 privind altceva"}, {"title": "Hotărârea nr.907/2024 privind altceva"},
                  {"title": "Hotărârea nr. 907 din 23 octombrie 2024 privind altceva"}, {"title": "HG nr. 907/23.10.2024"}, {"journal_date": date(2016, 12, 9)}):
        assert not legislatie.notified(act, [Measure(**{**m, **other})]), other
    assert legislatie.notified(act, [Measure(**{**m, "title": "Hotărârea nr. 907 din 23 octombrie 2025"})])
    for same in ({"journal_number": "991/2025"}, {"notified": date(2026, 10, 28)},
                 {"title": "Hotărârea nr. 907 pentru modificarea Hotărârii Guvernului nr. 907/2016"}):
        assert legislatie.notified(act, [Measure(**{**m, **same})]), same
    late = {**m, "title": "Hotărârea nr. 907/2025 privind stabilirea schemei", "notified": date(2027, 1, 5)}
    assert legislatie.notified(act, [Measure(**late)])  # anul din titlu e al actului


def test_a_long_list_item_that_opens_another_list_is_marked_as_cut():
    """OUG nr. 57/2007: „… b) Directiva Consiliului 92/43/CEE …, amendată de: Directiva Consiliului 97/62/CE …”."""
    amended = "Directiva Comisiei 91/244/CEE din 6 martie 1991, publicată în Jurnalul Oficial nr. L115 din 8 mai 1991, " * 15
    text = ("Prezenta ordonanță de urgență transpune: a) Directiva Consiliului 79/409/CEE privind conservarea păsărilor "
            f"sălbatice, amendată de: {amended}Actul de aderare a Greciei; ... b) Directiva Consiliului 92/43/CEE din 21 mai 1992 "
            "privind conservarea habitatelor naturale, amendată de: Directiva Consiliului 97/62/CE din 27 octombrie 1997. ")
    assert legislatie.declarations(text, "31992L0043") == [(
        "Prezenta ordonanță de urgență transpune […] ... b) Directiva Consiliului 92/43/CEE din 21 mai 1992 privind conservarea "
        "habitatelor naturale, amendată de […]", False)]
    # Lista care continuă dincolo de fereastră: un singur „[…]” la sfârșit.
    endless = text.rstrip(". ") + ", publicată în Jurnalul Oficial al Uniunii Europene"
    assert legislatie.declarations(endless, "31992L0043", cut_after=True)[0][0].endswith("amendată de […]")
    # Directivele modificatoare din listă nu sunt cele transpuse.
    for amending in ("31997L0062", "31991L0244"):
        assert legislatie.declarations(text, amending) == []


def test_a_reference_written_with_the_cedilla_is_found():
    """OUG nr. 61/2006: „Directiva Parlamentului European şi a Consiliului 2006/12/CE”, cu „ş”, ca textele vechi."""
    text = "Prezenta ordonanţă transpune Directiva Parlamentului European şi a Consiliului 2006/12/CE privind deşeurile. "
    doc = _doc("75213", text, celex="32006L0012")
    acts, _ = legislatie.acts(_archive("32006L0012", [doc]), "32006L0012")
    assert [a.doc_id for a in acts] == ["75213"] and "privind deșeurile" in acts[0].quote


def test_the_acts_that_amend_a_listed_directive_are_not_the_transposed_ones():
    def found(text, celex):
        return bool(legislatie.declarations("Prezenta lege transpune " + text, celex))

    text = "Directiva 92/43/CEE, amendată de: Directiva 97/62/CE; Directiva 2006/105/CE; ... c) Directiva 2009/147/CE."
    assert found(text, "31992L0043") and found(text, "32009L0147")
    assert not found(text, "31997L0062") and not found(text, "32006L0105")
    nested = "Directiva 92/43/CEE, modificată prin: a) Directiva 97/62/CE; b) Directiva 2006/105/CE."
    assert found(nested, "31992L0043") and not found(nested, "31997L0062") and not found(nested, "32006L0105")
    dashes = "a) Directiva 92/43/CEE, amendată de: – Directiva 97/62/CE; – Directiva 2006/105/CE; b) Directiva 2009/147/CE."
    assert found(dashes, "31992L0043") and found(dashes, "32009L0147")
    assert not found(dashes, "31997L0062") and not found(dashes, "32006L0105")
    roman = dashes.replace(": –", ": i)").replace("; –", "; ii)").replace("amendată de", "modificată ultima oară prin")
    assert found(roman, "31992L0043") and found(roman, "32009L0147")
    assert not found(roman, "31997L0062") and not found(roman, "32006L0105")
    for outer, inner in (("(1) (2)", "– –"), ("(1) (2)", "1) 2)"), ("i) ii)", "a) b)"), ("a) b)", "(a) (b)")):
        (a, b), (x, y) = outer.split(), inner.split()
        mixed = (f": {a} Directiva 92/43/CEE, modificată prin: {x} Directiva 97/62/CE; {y} Directiva 2006/105/CE; ... "
                 f"{b} Directiva 2009/147/CE.")
        assert found(mixed, "31992L0043") and found(mixed, "32009L0147"), mixed
        assert not found(mixed, "31997L0062") and not found(mixed, "32006L0105"), mixed
    ninth = ("h) Directiva 92/43/CEE, modificată prin: i) Directiva 97/62/CE; ii) Directiva 2006/105/CE; "
             "i) Directiva 2009/147/CE; j) Directiva 2010/63/UE.")
    assert found(ninth, "32009L0147") and found(ninth, "32010L0063")
    assert not found(ninth, "31997L0062") and not found(ninth, "32006L0105")
    fifth = ("i) Directiva 2005/36/CE; iv) Directiva 92/43/CEE, modificată prin: a) Directiva 97/62/CE; b) Directiva 2006/105/CE; "
             "v) Directiva 2009/147/CE.")
    assert found(fifth, "31992L0043") and found(fifth, "32009L0147")
    assert not found(fifth, "31997L0062") and not found(fifth, "32006L0105")
    below = ("Directiva 92/43/CEE, astfel cum a fost modificată prin directivele de mai jos: Directiva 97/62/CE; "
             "Directiva 2006/105/CE.")
    assert found(below, "31992L0043") and not found(below, "31997L0062") and not found(below, "32006L0105")
    dashed = (": – Directiva 92/43/CEE, modificată prin: a) Directiva 97/62/CE; b) Directiva 2006/105/CE, ... "
              "– Directiva 2009/147/CE.")
    assert found(dashed, "31992L0043") and found(dashed, "32009L0147")
    assert not found(dashed, "31997L0062") and not found(dashed, "32006L0105")
    spelled = ("Directiva 92/43/CEE, astfel cum a fost modificată prin următoarele acte: ... (1) Directiva 97/62/CE; ... "
               "(2) Directiva 2006/105/CE.")
    assert found(spelled, "31992L0043") and not found(spelled, "31997L0062") and not found(spelled, "32006L0105")
    for by in ("cu modificările aduse prin următoarele acte: ... ", "cu modificările și completările aduse prin: "):
        nouns = f"Directiva 92/43/CEE, {by}(1) Directiva 97/62/CE; ... (2) Directiva 2006/105/CE."
        assert found(nouns, "31992L0043") and not found(nouns, "31997L0062") and not found(nouns, "32006L0105")
    letters = "Directiva 92/43/CEE, amendată de: " + "; ".join(f"{x}) Directiva {y}/62/CE" for x, y in zip("abcdefghij", range(90, 100), strict=True))
    assert not any(found(letters, f"319{y}L0062") for y in range(90, 100))
    # Lista directivelor transpuse, cu un cuvânt ca „modificate” înaintea ei, nu este o listă de acte modificatoare.
    listed = ("următoarele directive, astfel cum au fost modificate până la data de 1 ianuarie 2025: a) Directiva 2008/48/CE; "
              "b) Directiva 2014/17/UE.")
    assert found(listed, "32008L0048") and found(listed, "32014L0017")


def test_a_numbered_item_after_the_portal_dots_is_in_the_same_sentence():
    """Ordinul nr. 1.252/2014 (MO nr. 620 din 25 august 2014)."""
    text = ("se abrogă. * Prezentul ordin transpune: (1) prevederile art. 3 pct. 2, 3 și 5 din Directiva 2005/45/CE, publicată în "
            "Jurnalul Oficial al Uniunii Europene, seria L, nr. 255 din 30 septembrie 2005; ... (2) Directiva 2008/106/CE privind "
            "nivelul minim de formare a navigatorilor. ... p. Ministrul transporturilor, ")
    for celex in ("32005L0045", "32008L0106"):
        (quote, inserted), = legislatie.declarations(text, celex)
        assert quote.startswith("Prezentul ordin transpune: (1)") and quote.endswith("a navigatorilor.") and not inserted
    # Numai lista deschisă de „transpune:”, nu și una din interiorul ei.
    for amended in ("Directiva 92/43/CEE, modificată prin (i) Directiva 97/62/CE; ... (ii) Directiva 2006/105/CE. ",
                    "Directiva 92/43/CEE, modificată prin (1) Directiva 97/62/CE; ... (2) Directiva 2006/105/CE. ",
                    ": (1) Directiva 92/43/CEE, modificată prin (i) Directiva 97/62/CE; ... (ii) Directiva 2006/105/CE. "):
        sentence = "Prezenta lege transpune " + amended
        assert legislatie.declarations(sentence, "31992L0043") and not legislatie.declarations(sentence, "32006L0105")
    # Un alineat nou, după o frază încheiată, rămâne altă frază.
    new = "Prezentul ordin transpune Directiva 2005/45/CE. ... (2) Directiva 2008/106/CE se aplică navigatorilor. "
    assert legislatie.declarations(new, "32008L0106") == []


def _portal(passes: list, celex_text: str, asked: list[int], blank: tuple = ()):
    """Un portal fals: la fiecare trecere (o cerere pentru pagina 1), alte pagini de id-uri; ultima se repetă. O trecere
    None e o eroare; actele din `blank` vin fără text."""
    state = {"n": -1}

    def handler(request):
        page = int(request.content.decode().split("<a:NumarPagina>")[1].split("<")[0])
        if page == 1:
            state["n"] += 1
        asked.append(page)
        pages = passes[min(state["n"], len(passes) - 1)]
        if pages is None:
            return httpx.Response(403)
        ids = pages[page - 1] if page <= len(pages) else []
        return httpx.Response(200, text=_soap_response("".join(
            f"<a:Legi><a:LinkHtml>http://legislatie.just.ro/Public/DetaliiDocument/{i}</a:LinkHtml>"
            f"<a:Text>{'' if i in blank else f'{HEADER} {celex_text}'}</a:Text><a:TipAct>LEGE</a:TipAct><a:Titlu>LEGE nr. {i}</a:Titlu></a:Legi>"
            for i in ids)))
    return httpx.MockTransport(handler)


@pytest.mark.parametrize("celex, number, act", [("31992L0013", "92/13/CEE", 178680), ("32014L0017", "2014/17/UE", 182012)])
def test_an_act_skipped_between_pages_is_searched_again(monkeypatch, capsys, celex, number, act):
    """Cazurile din 2026-12-29: Legea nr. 101/2016 la 92/13 și Regulamentul nr. 5/2016 la 2014/17. Un act apare pe două
    pagini, iar cel arătat pe site pe niciuna."""
    slept = []
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    monkeypatch.setattr(legislatie.time, "sleep", slept.append)
    monkeypatch.setattr(legislatie, "queries", lambda c: [number.rsplit("/", 1)[0]])
    text = f"Prezenta lege transpune Directiva {number} a Consiliului. Art. 2. - T."
    first = [*range(1, 10), act]
    good, mixed = [first, [11, 12]], [[*range(1, 10), 11], [11, 12]]

    def ask(passes, previous):
        asked: list[int] = []
        with httpx.Client(transport=_portal(passes, text, asked)) as client:
            out = legislatie.fetch(client, {celex: "deadline"}, DAY, previous)
        return out, {a.doc_id for a in legislatie.acts(out, celex)[0]}, asked

    before, shown, asked = ask([good], None)
    assert str(act) in shown and len(shown) == 12 and asked == [1, 2] and slept == []  # pagini curate: o trecere
    before["results"][celex]["day"] = "2026-12-01"
    # Sărit o dată, găsit la a doua trecere: nimic nu dispare, nici când actul nu era încă știut.
    for previous in (before, None):
        out, now, asked = ask([mixed, good], previous)
        assert now == shown and asked == [1, 2, 1, 2] and out["failed"] == []
        assert "missing" not in out["results"][celex] and out["results"][celex]["incomplete"] == []
    # Lipsește fără ca vreun act să fie dublat (văzut și asta): tot se reia.
    clean = [[*range(1, 10), 11], [12]]
    out, now, asked = ask([clean, good], before)
    assert now == shown and asked == [1, 2, 1, 2]
    # Paginile se amestecă la fiecare trecere: rămâne rezultatul vechi, iar directiva e „eșuată” și se reîntreabă.
    capsys.readouterr()
    out, now, asked = ask([mixed], before)
    assert out["results"] == before["results"] and out["failed"] == [celex] and asked == [1, 2] * legislatie.PASSES
    assert str(act) in capsys.readouterr().out
    # La fel când rezultatul vechi era el însuși incomplet.
    partial = {**before, "results": {celex: {**before["results"][celex], "incomplete": ["q"]}}}
    assert ask([mixed], partial)[0]["results"] == partial["results"]
    # Un act retras: lipsește de fiecare dată, din pagini curate. Dispare, iar mesajul o spune.
    capsys.readouterr()
    out, now, asked = ask([clean], before)
    assert now == shown - {str(act)} and out["failed"] == [] and asked == [1, 2] * legislatie.PASSES
    assert str(act) in capsys.readouterr().out
    assert set(slept) == {legislatie.PASS_PAUSE}


def test_an_act_that_no_longer_declares_is_not_searched_again(monkeypatch):
    """Actul e în răspuns, dar textul lui nu mai spune că transpune: nu lipsește, deci nu se caută din nou."""
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    doc = _doc(5, "Prezenta lege transpune Directiva (UE) 2024/825 a Parlamentului European. Art. 2. - T.")
    asked: list[int] = []
    with httpx.Client(transport=_portal([[[5]]], "Directiva (UE) 2024/825 este menționată.", asked)) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, _archive("32024L0825", [doc], day=date(2026, 11, 29)))
    assert asked == [1] and out["results"]["32024L0825"]["docs"] == []


def test_the_budget_also_limits_the_extra_passes(monkeypatch):
    """Fără timp pentru pauză și încă o trecere, directiva se amână și își păstrează rezultatul."""
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    monkeypatch.setattr(legislatie, "PASS_PAUSE", 1000)
    doc = _doc(5, "Prezenta lege transpune Directiva (UE) 2024/825 a Parlamentului European. Art. 2. - T.")
    before = _archive("32024L0825", [doc], day=date(2026, 11, 29))
    asked: list[int] = []
    with httpx.Client(transport=_portal([[[6]]], "T.", asked)) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, before, budget=100)
    assert asked == [1] and out["postponed"] == ["32024L0825"] and out["results"] == before["results"]


DECLARES = "Prezenta lege transpune Directiva (UE) 2024/825 a Parlamentului European. Art. 2. - T."


def test_a_token_renewed_between_passes_keeps_what_was_found(monkeypatch):
    """Prima trecere găsește un act arătat și îl sare pe celălalt; a doua cade (tokenul expirat), iar cea de după
    reînnoire îl găsește pe al doilea și îl sare pe primul: rămân amândouă, iar trecerile nu se numără de la capăt."""
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    monkeypatch.setattr(legislatie.time, "sleep", lambda _: None)
    before = _archive("32024L0825", [_doc(5, DECLARES), _doc(7, DECLARES)], day=date(2026, 11, 29))
    asked: list[int] = []
    passes = [[[5, *range(11, 20)], [19]], None, [[7]]]
    with httpx.Client(transport=_portal(passes, DECLARES, asked)) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, before)
    assert {"5", "7"} <= {d["id"] for d in out["results"]["32024L0825"]["docs"]} and out["failed"] == []
    assert asked == [1, 2, 1, 1]


@pytest.mark.parametrize("pause, second", [(0, None), (1000, [[5]]), (0, [[5, *range(11, 20)]] * 2)])
def test_a_failed_extra_pass_keeps_the_first_result(monkeypatch, capsys, pause, second):
    """Prima trecere are toate actele arătate și unele noi, dar cu pagini amestecate; a doua cade, nu mai încape în
    buget sau e incompletă (pagina 2 o repetă pe prima): rezultatul primei treceri intră, ca înainte, iar mesajul spune că un act nou poate lipsi."""
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    monkeypatch.setattr(legislatie.time, "sleep", lambda _: None)
    monkeypatch.setattr(legislatie, "PASS_PAUSE", pause)
    before = _archive("32024L0825", [_doc(5, DECLARES)], day=date(2026, 11, 29))
    accepted: list[str] = []
    with httpx.Client(transport=_portal([[[5, *range(11, 20)], [19]], second], DECLARES, [])) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, before, budget=100, accepted=accepted)
    entry = out["results"]["32024L0825"]
    assert len(entry["docs"]) == 10 and entry["day"] == DAY.isoformat() and entry["incomplete"] == []
    assert out["failed"] == out["postponed"] == [] and accepted == ["32024L0825"]
    assert "un act nou poate lipsi" in capsys.readouterr().out


def test_a_shown_act_returned_without_its_text_is_not_lost(monkeypatch):
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    monkeypatch.setattr(legislatie.time, "sleep", lambda _: None)
    before = _archive("32024L0825", [_doc(5, DECLARES)], day=date(2026, 11, 29))
    asked: list[int] = []
    with httpx.Client(transport=_portal([[[5, 6]]], DECLARES, asked, blank=(5,))) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, before)
    assert out["results"] == before["results"] and out["failed"] == ["32024L0825"] and asked == [1] * legislatie.PASSES


def test_pages_mixed_every_time_are_reported(monkeypatch, capsys):
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    monkeypatch.setattr(legislatie.time, "sleep", lambda _: None)
    with httpx.Client(transport=_portal([[[*range(1, 11)], [10]]], DECLARES, [])) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, None)
    assert out["failed"] == [] and "mixed" not in out["results"]["32024L0825"]
    assert "a amestecat paginile" in capsys.readouterr().out


def test_a_failed_extra_pass_keeps_an_incomplete_first_result_too(monkeypatch):
    """Prima trecere are un rezultat fără legătură și pagini amestecate, a doua cade: o directivă fără rezultat anterior
    primește ce s-a găsit, marcat incomplet, ca înainte."""
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    monkeypatch.setattr(legislatie.time, "sleep", lambda _: None)
    with httpx.Client(transport=_portal([[["", *range(1, 10)], [9]], None], DECLARES, [])) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, None)
    entry = out["results"]["32024L0825"]
    assert len(entry["docs"]) == 9 and entry["incomplete"] == ["2024/825"] and out["failed"] == []


def test_a_missing_text_of_one_act_does_not_keep_another(monkeypatch):
    """Actul 5 a fost găsit cu text, apoi vine fără; actul 7 e retras: 7 dispare, iar actul nou 8 intră."""
    monkeypatch.setattr(legislatie, "token", lambda c, deadline=None: "t")
    monkeypatch.setattr(legislatie.time, "sleep", lambda _: None)
    before = _archive("32024L0825", [_doc(5, DECLARES), _doc(7, DECLARES)], day=date(2026, 11, 29))
    asked: list[int] = []

    class Blank:  # fără text numai de la a treia trecere
        def __contains__(self, i):
            return i == 5 and len(asked) >= 3

    with httpx.Client(transport=_portal([[[5, 8]]], DECLARES, asked, blank=Blank())) as client:
        out = legislatie.fetch(client, {"32024L0825": "deadline"}, DAY, before)
    assert [d["id"] for d in out["results"]["32024L0825"]["docs"]] == ["5", "8"] and out["failed"] == []
