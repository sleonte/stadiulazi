"""Numele românești ale câmpurilor din JSON-urile publicate (lotul L7) și codurile românești din JSON și CSV
(lotul L7b), din pipeline/open_data.py."""

import csv
import json
import types
import typing
from datetime import date
from enum import Enum

import pytest
from pydantic import BaseModel

from pipeline import build, open_data, serie
from pipeline.models import (
    Case, CaseKind, Decision, Directive, DirectiveReport, PageLink, RegulationReport, Source, Stage, StateCase, StateRecord,
)

REPORTS = (DirectiveReport, RegulationReport)
# Cuvinte la fel în ambele limbi: singurele nume englezești care pot rămâne în fișierele publicate.
SAME_IN_BOTH = {"celex", "eli", "ecli", "url", "text", "mae"}


def _models_in(annotation) -> list[type[BaseModel]]:
    """Clasele de model dintr-o adnotare (prin listă, `| None` și Annotated; nu și valorile unui Literal)."""
    if typing.get_origin(annotation) is typing.Literal:
        return []
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    return [m for arg in typing.get_args(annotation) for m in _models_in(arg)]


def _reachable(root: type[BaseModel]) -> list[type[BaseModel]]:
    seen, todo = [], [root]
    while todo:
        cls = todo.pop()
        if cls in seen:
            continue
        seen.append(cls)
        for f in cls.model_fields.values():
            todo += _models_in(f.annotation)
    return seen


def _sample(annotation, name="", pick=-1):
    """O valoare pentru fiecare câmp, niciuna lipsă: un raport în care apare fiecare cale publicată. `pick`
    alege valoarea fiecărui enum și `Literal` (cu modulo), ca mai multe rapoarte să le cuprindă pe toate."""
    origin = typing.get_origin(annotation)
    args = [a for a in typing.get_args(annotation) if a is not type(None)]
    if origin is typing.Annotated:
        return _sample(args[0], name, pick)
    if origin in (typing.Union, types.UnionType):
        return _sample(args[0], name, pick)
    if origin is list:
        return [_sample(args[0], name, pick) for _ in range(27 if name == "statuses" else 1)]
    if origin is typing.Literal:
        return args[pick % len(args)]
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _full(annotation, pick)
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        return list(annotation)[pick % len(annotation)]
    if annotation is bool:
        return True
    if annotation is int:
        return 3
    if annotation is date:
        return date(2026, 5, 4)
    if annotation is str:
        return "Prima frază. A doua frază." if name == "text" else "x"
    if "Url" in getattr(annotation, "__name__", ""):
        return "https://eur-lex.europa.eu/a"
    raise AssertionError(f"tip neprevăzut în test: {annotation!r}")


def _full(cls: type[BaseModel], pick=-1) -> dict:
    out = {name: _sample(f.annotation, name, pick) for name, f in cls.model_fields.items()}
    if cls is Directive:  # o directivă cu termen principal are și date de transpunere
        out["main_deadline"] = out["transposition_dates"][0]
    return out


def _uncode(family, value):
    back = {ro: en for en, ro in open_data.CODE_RO[family].items()}
    if value is None:
        return None
    return [back[v] for v in value] if isinstance(value, list) else back[value]


def _to_english(obj, value):
    """Fișierul publicat, adus înapoi la numele și codurile din cod cu tabelele inverse, mergând pe instanță."""
    if isinstance(obj, BaseModel):
        cls = type(obj)
        back = {ro: name for (c, name), ro in open_data.FIELD_RO.items() if c is cls}
        assert list(value) == [open_data.FIELD_RO[(cls, n)] for n in cls.model_fields]  # aceeași ordine
        out = {}
        for ro, v in value.items():
            name = back[ro]
            family = open_data._family(cls, name)
            out[name] = _uncode(family, v) if family else _to_english(getattr(obj, name), v)
        return out
    if isinstance(obj, list):
        return [_to_english(o, v) for o, v in zip(obj, value, strict=True)]
    return value


def _keys(value) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


def _values(value):
    if isinstance(value, dict):
        return [x for v in value.values() for x in _values(v)]
    if isinstance(value, list):
        return [x for v in value for x in _values(v)]
    return [value]


@pytest.fixture(scope="module")
def full_reports():
    return [DirectiveReport.model_validate(_full(DirectiveReport)), RegulationReport.model_validate(_full(RegulationReport))]


# Destule rapoarte cât fiecare valoare a fiecărui enum și `Literal` să apară în fișierele scrise.
PICKS = range(max(len(c) for c in open_data.CODE_RO.values()))


@pytest.fixture(scope="module")
def every_value_reports():
    return [(DirectiveReport.model_validate(_full(DirectiveReport, i)), RegulationReport.model_validate(_full(RegulationReport, i)))
            for i in PICKS]


@pytest.mark.parametrize("root", REPORTS, ids=lambda c: c.__name__)
def test_every_published_field_has_a_romanian_name(root):
    missing = [(c.__name__, n) for c in _reachable(root) for n in c.model_fields if (c, n) not in open_data.FIELD_RO]
    assert missing == []


def test_the_table_names_only_published_fields_and_is_one_to_one_between_siblings():
    reachable = {c for root in REPORTS for c in _reachable(root)}
    assert {(c, n) for c in reachable for n in c.model_fields} == set(open_data.FIELD_RO)
    for cls in reachable:
        names = [open_data.FIELD_RO[(cls, n)] for n in cls.model_fields]
        assert len(names) == len(set(names)), cls.__name__
        assert all(n.isascii() and n == n.lower() and n.replace("_", "").isalnum() for n in names), cls.__name__


def test_class_not_key_decides_the_name(full_reports):
    d, r = (open_data.published(x) for x in full_reports)
    case = d["state"][0]["proceduri"][0]
    assert "tip_procedura" in case and "tip" in case["decizii"][0]["decizie_curte"] and "tip" in r["regulament"]
    assert d["directiva"]["data_intrarii_in_vigoare"] == "2026-05-04" and d["regulamente_delegate"][0]["in_vigoare"] is True
    assert r["regulament"]["data_intrarii_in_vigoare"] == "2026-05-04" and r["regulament"]["in_vigoare"] is True


def test_no_english_field_name_left_and_values_unchanged(full_reports, tmp_path):
    english = {n for root in REPORTS for c in _reachable(root) for n in c.model_fields}
    build.write_open_data(full_reports[0], tmp_path)
    build.write_regulation_open_data([full_reports[1]], tmp_path / "regulamente")
    written = [tmp_path / f"{full_reports[0].directive.celex}.json",
               tmp_path / "regulamente" / f"{full_reports[1].regulation.celex}.json"]
    for report, path in zip(full_reports, written, strict=True):
        text = path.read_text()
        value = json.loads(text)
        assert _keys(value) & english <= SAME_IN_BOTH
        assert _to_english(report, value) == report.model_dump(mode="json")
        assert text == open_data.dumps(report)
        # Formatul rămâne cel de până acum în afara cheilor: aceleași rânduri, aceleași valori.
        before = report.model_dump_json(indent=1).split("\n")
        assert len(before) == len(text.split("\n"))
        assert json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=1) == report.model_dump_json(indent=1)


def test_romanian_text_stays_utf8_and_internal_dump_keeps_english_names(full_reports):
    report = full_reports[0].model_copy(deep=True)
    report.directive.title_ro = "Directiva privind protecția consumatorilor"
    assert "protecția" in open_data.dumps(report)
    assert '"statuses"' in report.model_dump_json(indent=1)  # starea din data/processed/ nu se schimbă


def test_an_unnamed_field_stops_the_run(monkeypatch):
    table = dict(open_data.FIELD_RO)
    del table[(Source, "label")]
    monkeypatch.setattr(open_data, "FIELD_RO", table)
    source = Source(label="EUR-Lex", url="https://eur-lex.europa.eu/a", retrieved=date(2026, 1, 1))
    with pytest.raises(open_data.UnnamedField, match="Source.label: câmp fără nume românesc"):
        open_data.published(source)


# --- Valorile-cod (lotul L7b) -------------------------------------------------------------------------

ENGLISH_CODES = {en for family in open_data.CODE_RO.values() for en, ro in family.items() if en != ro}


def _coded_fields(root):
    """Fiecare (clasă, câmp) la care se ajunge din raport și care poartă un enum sau un `Literal`, cu valorile tipului."""
    out = {}
    for cls in _reachable(root):
        for name, f in cls.model_fields.items():
            enums, literal = open_data._code_types(f.annotation)
            if literal or enums:
                ann = f.annotation
                values = set()

                def collect(a):
                    if typing.get_origin(a) is typing.Literal:
                        values.update(typing.get_args(a))
                    elif isinstance(a, type) and issubclass(a, Enum):
                        values.update(v.value for v in a)
                    else:
                        for x in typing.get_args(a):
                            collect(x)
                collect(ann)
                out[(cls, name)] = values
    return out


@pytest.mark.parametrize("root", REPORTS, ids=lambda c: c.__name__)
def test_every_enum_and_literal_value_has_a_romanian_code(root):
    coded = _coded_fields(root)
    assert coded  # stadiul, tipul procedurii, felul deciziei Curții…
    for (cls, name), values in coded.items():
        family = open_data._family(cls, name)
        assert family, f"{cls.__name__}.{name}"
        assert values <= set(open_data.CODE_RO[family]), f"{cls.__name__}.{name}"
    assert {v.value for v in Stage} == set(open_data.CODE_RO["stadiu"])
    assert {v.value for v in CaseKind} == set(open_data.CODE_RO["tip_procedura"])
    # Câmpurile `str` libere și cele de alte tipuri nu poartă coduri.
    assert open_data._family(Case, "title") is None and open_data._family(Case, "kind_ro") is None


def test_every_family_is_used_and_its_codes_are_one_to_one_and_ascii_snake_case():
    used = {open_data._family(c, n) for root in REPORTS for (c, n) in _coded_fields(root)}
    assert used == set(open_data.CODE_RO)
    for family, codes in open_data.CODE_RO.items():
        ro = list(codes.values())
        assert len(ro) == len(set(ro)), family
        assert all(c.isascii() and c == c.lower() and c.replace("_", "").isalnum() and not c.startswith("_") for c in ro), family
    assert open_data.CODE_RO["stadiu"]["formal_notice"] == "punere_in_intarziere"
    assert open_data.CODE_RO["scris_dupa"] == {"sinteza": "sinteza", "text": "text"}  # deja românești


def _state_record(report: DirectiveReport, title="t") -> StateRecord:
    case = report.statuses[0].cases[0].model_copy(update={"title": title})
    src = report.statuses[0].sources
    return StateRecord(
        country="RO", retrieved=report.retrieved, sources=src,
        cases=[StateCase(case=case, opened=report.retrieved, pages=[PageLink(path="directiva/x/", number="x", name="x")],
                         sources=src),
               StateCase(case=case.model_copy(update={"active": False}), opened=report.retrieved, sources=src)],
        open_by_state={f"S{i}": 1 for i in range(27)})


def _write_all(directive: DirectiveReport, regulation: RegulationReport, out):
    build.write_open_data(directive, out)
    build.write_register_data([directive], out)
    build.write_state_data(_state_record(directive), out)
    case = _state_record(directive).cases[0]
    first = case.case.decisions[0].model_copy(update={"date": date(directive.retrieved.year - 1, 1, 1)})
    old = case.model_copy(update={"case": case.case.model_copy(update={"decisions": [first], "active": True})})
    build.write_series_data(serie.series(_state_record(directive).model_copy(update={"cases": [old]})), out)
    build.write_regulation_open_data([regulation], out / "regulamente")
    return sorted(out.rglob("*.json")), sorted(out.rglob("*.csv"))


def _cells(path):
    rows = list(csv.reader(path.open()))
    return rows[0], rows[1:]


@pytest.mark.parametrize("pick", PICKS)
def test_written_files_carry_only_romanian_codes_and_da_nu(every_value_reports, tmp_path, pick):
    directive, regulation = every_value_reports[pick]
    jsons, csvs = _write_all(directive, regulation, tmp_path)
    assert len(jsons) == 2 and {p.name for p in csvs} == {
        f"{directive.directive.celex}.csv", "toate.csv", "proceduri-romania.csv", build.SERIES_CSV, f"{regulation.regulation.celex}.csv",
        "regulamente.csv", "regulamente-termene.csv"}
    for path in jsons:
        values = _values(json.loads(path.read_text()))
        assert not ENGLISH_CODES & {v for v in values if isinstance(v, str)}, path.name
    for path in csvs:
        head, rows = _cells(path)
        tokens = {t for r in rows for cell in r for word in cell.split(" ") for t in word.split(":")}
        assert not ENGLISH_CODES & tokens, path.name
        assert not {"True", "False"} & {cell for r in rows for cell in r}, path.name
    # JSON: booleenii rămân booleeni.
    reg = json.loads((tmp_path / "regulamente" / f"{regulation.regulation.celex}.json").read_text())
    assert reg["proceduri_inchise_preluate"] is True and reg["regulament"]["in_vigoare"] is True


def test_every_value_of_every_family_reaches_the_written_json(every_value_reports, tmp_path):
    seen: dict[str, set] = {f: set() for f in open_data.CODE_RO}

    def collect(obj, value):
        if isinstance(obj, BaseModel):
            for name in type(obj).model_fields:
                v = value[open_data.FIELD_RO[(type(obj), name)]]
                family = open_data._family(type(obj), name)
                if family:
                    seen[family].update(v if isinstance(v, list) else [v] if v is not None else [])
                else:
                    collect(getattr(obj, name), v)
        elif isinstance(obj, list):
            for o, v in zip(obj, value, strict=True):
                collect(o, v)

    for d, r in every_value_reports:
        for report in (d, r):
            collect(report, json.loads(open_data.dumps(report)))
    assert seen == {f: set(c.values()) for f, c in open_data.CODE_RO.items()}


def test_csv_columns_carry_the_codes_of_the_model(full_reports, tmp_path):
    directive, regulation = full_reports
    _write_all(directive, regulation, tmp_path)
    head, rows = _cells(tmp_path / f"{directive.directive.celex}.csv")
    col = {h: [r[i] for r in rows] for i, h in enumerate(head)}
    assert col["stadiu"] == [open_data.CODE_RO["stadiu"][s.stage.value] for s in directive.statuses]
    assert col["tip_procedura"] == [open_data.CODE_RO["tip_procedura"][s.stage_kind.value] for s in directive.statuses]
    ruling = directive.statuses[0].cases[0].decisions[0].court_ruling
    assert col["decizii_curte"][0].endswith(":" + open_data.CODE_RO["tip_decizie_curte"][ruling.kind])
    head, rows = _cells(tmp_path / "regulamente.csv")
    r0 = dict(zip(head, rows[0], strict=True))
    assert r0["tip"] == open_data.CODE_RO["tip_regulament"][regulation.regulation.kind]
    assert r0["proceduri_inchise_preluate"] == "da" and r0["stadiu"] in open_data.CODE_RO["stadiu"].values()
    head, rows = _cells(tmp_path / "regulamente-termene.csv")
    r0 = dict(zip(head, rows[0], strict=True))
    assert (r0["cel_tarziu"], r0["cel_mai_devreme"]) == ("da", "da")
    head, rows = _cells(tmp_path / "proceduri-romania.csv")
    assert [r[head.index("deschisa")] for r in rows] == ["da", "nu"]
    assert rows[1][head.index("stadiu")] == "clasarea_cauzei"
    assert rows[0][head.index("tip")] == open_data.CODE_RO["tip_procedura"][directive.statuses[0].cases[0].kind.value]


def test_type_not_look_decides_what_is_a_code(full_reports, tmp_path):
    """Un șir liber care arată ca un cod („order”, „formal_notice”) rămâne cum e, în JSON și în CSV."""
    report = full_reports[0].model_copy(deep=True)
    report.statuses[0].cases[0].title = "order"
    report.statuses[0].cases[0].kind_ro = "formal_notice"
    report.directive.short_name_ro = "judgment"
    case = open_data.published(report)["state"][0]["proceduri"][0]
    assert case["titlu_registru"] == "order" and case["tip_procedura_ro"] == "formal_notice"
    assert open_data.published(report)["directiva"]["nume_scurt"] == "judgment"
    build.write_state_data(_state_record(report, title="order"), tmp_path)
    build.write_register_data([report], tmp_path)
    head, rows = _cells(tmp_path / "proceduri-romania.csv")
    assert rows[0][head.index("titlu_registru")] == "order"
    head, rows = _cells(tmp_path / "toate.csv")
    assert rows[0][head.index("nume_scurt")] == "judgment"
    with pytest.raises(open_data.UncodedValue, match="Case.title: câmpul nu poartă o valoare-cod"):
        open_data.field_code(report.statuses[0].cases[0], "title")


def test_internal_dump_keeps_english_codes(full_reports):
    report = full_reports[0]
    internal = json.loads(report.model_dump_json(indent=1))
    assert internal["statuses"][0]["stage"] == report.statuses[0].stage.value in open_data.CODE_RO["stadiu"]
    assert open_data.published(report)["state"][0]["stadiu"] == open_data.CODE_RO["stadiu"][report.statuses[0].stage.value]
    assert ENGLISH_CODES & set(_values(internal))  # starea din data/processed/ rămâne cu codurile englezești


def test_a_value_without_a_code_stops_the_run(monkeypatch):
    table = {f: dict(c) for f, c in open_data.CODE_RO.items()}
    del table["stadiu"]["formal_notice"]
    monkeypatch.setattr(open_data, "CODE_RO", table)
    decision = Decision(date=date(2026, 1, 1), stage=Stage.formal_notice, label_ro="x")
    with pytest.raises(open_data.UncodedValue, match="familia stadiu: valoarea „formal_notice” nu are cod românesc"):
        open_data.published(decision)
    with pytest.raises(open_data.UncodedValue, match="nu are cod românesc"):
        open_data.enum_code(Stage.formal_notice)
    with pytest.raises(open_data.UncodedValue, match="familia stadiu"):
        open_data._check_codes()


def test_a_literal_field_without_a_family_stops_the_run(monkeypatch, full_reports):
    families = dict(open_data.LITERAL_FAMILY)
    del families[(Directive, "tracked_reason")]
    monkeypatch.setattr(open_data, "LITERAL_FAMILY", families)
    open_data._family.cache_clear()
    try:
        with pytest.raises(open_data.UncodedValue, match="Directive.tracked_reason: câmp cu valori-cod \\(Literal\\)"):
            open_data.published(full_reports[0])
    finally:
        monkeypatch.undo()
        open_data._family.cache_clear()


def test_a_field_the_model_writes_differently_stops_the_run():
    """Un câmp calculat apare în `model_dump`, dar nu în `model_fields`: fără oprire, ar lipsi tăcut din fișier."""
    from pydantic import computed_field

    class WithComputed(Source):
        @computed_field
        @property
        def host(self) -> str:
            return "x"

    with pytest.raises(open_data.UnnamedField, match="WithComputed: modelul scrie câmpurile .*'host'.*, dar declară"):
        open_data.published(WithComputed(label="a", url="https://example.org/", retrieved=date(2026, 11, 21)))


def test_every_csv_writer_in_build_is_one_these_tests_run():
    """`_write_all` numește de mână scriitoarele de CSV: una nouă în `build.py` trebuie adăugată acolo, altfel
    ar putea publica un cod englezesc sau `True`/`False` fără ca vreun test de aici să o ruleze."""
    import inspect

    writers = {name for name, f in inspect.getmembers(build, inspect.isfunction)
               if f.__module__ == build.__name__ and "csv.writer(" in inspect.getsource(f)}
    assert writers == {"write_open_data", "write_register_data", "write_state_data", "write_series_data", "write_regulation_open_data"}


def test_a_false_boolean_is_written_nu_in_the_regulation_csvs(full_reports, tmp_path):
    """Rapoartele de probă au toți booleenii adevărați; aici, cei trei din CSV-urile regulamentelor sunt falși."""
    report = full_reports[1].model_copy(deep=True)
    report.cases_fetched = False
    for t in report.regulation.deadlines:
        t.at_latest = t.at_earliest = False
    out = tmp_path / "regulamente"
    out.mkdir()
    build.write_regulation_open_data([report], out)
    for name, columns in (("regulamente.csv", ["proceduri_inchise_preluate"]),
                          (f"regulamente/{report.regulation.celex}.csv", ["proceduri_inchise_preluate"]),
                          ("regulamente-termene.csv", ["cel_tarziu", "cel_mai_devreme"])):
        head, rows = _cells(tmp_path / name)
        assert rows and all(row[head.index(c)] == "nu" for row in rows for c in columns), name
        assert not {"True", "False"} & {cell for row in rows for cell in row}, name


def test_summary_reviewers_are_published_as_recenzenti(full_reports):
    report = full_reports[0].model_copy(deep=True)
    report.directive.summary = report.directive.summary.model_copy(update={"reviewers": ["Fable 5.2", "gpt-6.2-astra"]})
    published = open_data.published(report)
    directive = published[open_data.FIELD_RO[(DirectiveReport, "directive")]]
    assert directive["rezumat"]["recenzenti"] == ["Fable 5.2", "gpt-6.2-astra"]
