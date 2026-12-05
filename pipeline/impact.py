"""Paragraful „Ce înseamnă pentru România”: o explicație pe înțelesul oricui a ce înseamnă un act
al UE pentru România, scrisă numai din date oficiale și verificată ca rezumatele (pipeline/summarize.py).

Sursa scriitorului și a recenzenților este rezumatul verificat de pe pagina actului și ce știe site-ul despre
România: termenul, măsurile naționale notificate Comisiei (EUR-Lex), procedurile de încălcare, rândul din
raportul MAE și, unde se pot prelua, pasajele despre România din comunicatele Comisiei.

    uv run python -m pipeline.impact --data <ramura data>/data --todo open --limit 20 --write
    uv run python -m pipeline.impact --data <ramura data>/data CELEX...   (numai raportul)

Paragrafele aprobate ajung, cu --write, în content/romania.yaml, cu amprenta datelor din care au fost scrise
(pipeline/romania.py); pagina unui act îl arată numai cât timp amprenta corespunde datelor de acum.
"""

import argparse
import html
import json
import os
import re
import tempfile
from datetime import date
from pathlib import Path

import httpx
import yaml

from pipeline import romania, summarize
from pipeline.build import date_ro
from pipeline.romania import summary_of
from pipeline.summarize import Act, Source

ACCESSION = date(2007, 1, 1)
PRESS_API = "https://ec.europa.eu/commission/presscorner/api/documents"
MAX_PRESS = 6_000  # caractere din fiecare comunicat


def glossary_notes(kind: str, ro: dict) -> str:
    """Explicațiile din glosarul site-ului pentru stadiile și termenii care apar în material, ca scriitorul să
    explice jargonul cu cuvintele verificate ale site-ului, nu cu ale lui. Glosarul este scris pentru directive
    (transpunere, legi necomunicate): un regulament nu primește nimic de aici, iar scriitorul numește atunci
    etapele fără să le explice."""
    if kind != "directive":
        return ""
    g = yaml.safe_load((summarize.CONTENT / "glossary.yaml").read_text())
    stages = [ro["stage"]] + [x["stage"] for c in ro["cases"] for x in c["decisions"]]
    # Titlurile sunt scrise pentru România ({stat} poate sta oriunde în propoziție, cu acordul ei).
    notes = [f"- {g['stages'][s]['headline'].format(stat='România')} {' '.join(g['stages'][s]['explain'].split())}"
             for s in dict.fromkeys(stages) if s in g["stages"]]
    terms = ["transposition"] + (["measures"] if ro["measures"] else []) + (["case_kinds"] if ro["cases"] else [])
    notes += [f"- {g['terms'][t]['title']} {' '.join(g['terms'][t]['explain'].split())}" for t in terms]
    return "### Explicațiile site-ului pentru termenii de mai sus (glosarul site-ului)\n\n" + "\n".join(notes)


def press_reference(url: str) -> str | None:
    ref = romania.press_ref(url)
    return ref.upper().replace("_", "/") if ref else None


def ro_date(iso: str | None) -> str:
    return date_ro(date.fromisoformat(iso)) if iso else "necunoscută"


def press_passages(client: httpx.Client, url: str, case: str) -> str | None:
    """Paragrafele unui comunicat al Comisiei care numesc procedura (pachetele lunare de încălcări acoperă
    multe state și multe acte), sau None când comunicatul nu se poate prelua."""
    ref = press_reference(url)
    if not ref:
        return None
    try:
        r = client.get(PRESS_API, params={"reference": ref, "language": "ro"}, timeout=30)
        r.raise_for_status()
        body = r.json()["docuLanguageResource"]["htmlContent"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(body, str):
        return None
    paras = [html.unescape(re.sub(r"<[^>]+>", " ", p)) for p in re.split(r"</p>|<br\s*/?>", body)]
    paras = [" ".join(p.split()) for p in paras]
    keep = [p for p in paras if case in p]
    text = "\n\n".join(keep)
    return text[:MAX_PRESS] or None


def processed(act: Act, data: Path) -> dict:
    path = (data / "processed" / f"{act.celex}.json") if act.kind == "directive" else (
        data / "processed" / "regulations" / f"{act.celex}.json")
    return json.loads(path.read_text())


def no_case_line(kind: str, d: dict) -> str:
    """Ce se poate spune când nu există nicio procedură împotriva României, după cât de complet a fost întrebat
    registrul Comisiei."""
    if kind == "directive" or d.get("cases_fetched"):
        # fără data preluării: ea se schimbă la fiecare rulare și nu intră în amprentă (pipeline/romania.py)
        return ("Registrul Comisiei nu are nicio procedură de încălcare împotriva României pentru acest act, deschisă "
                "sau închisă, la ultima preluare completă a registrului pentru el.")
    if d.get("scanned"):
        # fără data verificării săptămânale, din același motiv
        return ("Registrul Comisiei nu avea nicio procedură deschisă pentru acest regulament, împotriva vreunui stat "
                "membru, la ultima verificare săptămânală. Procedurile închise nu au fost preluate.")
    return ("Registrul Comisiei nu a fost încă verificat pentru acest regulament: nu se știe dacă există proceduri "
            "împotriva României.")


def court_ruling(r: dict) -> str:
    out = f"{'ordonanța' if r.get('kind') == 'order' else 'hotărârea'} Curții din {ro_date(r.get('date'))}"
    if r.get("outcome_ro"):
        out += f": {r['outcome_ro']}"
    if r.get("sanctions_ro"):
        out += "; sancțiuni: " + " ".join(r["sanctions_ro"])
    return out


def romania_material(act: Act, d: dict, client: httpx.Client | None) -> Source | None:
    kind = act.kind
    summ = summary_of(kind, d)
    if summ is None:
        return None
    ro = romania.ro_status(d)
    out = [f"### Ce face actul (rezumatul verificat de pe site, după {summ[1]})\n\n{summ[0]}", "### România"]
    if kind == "directive":
        a = d["directive"]
        deadline = a.get("main_deadline")
        if deadline:
            out.append(f"Termenul principal de transpunere stabilit de directivă pentru statele membre (data până la "
                       f"care trebuie să adopte legile naționale): {ro_date(deadline)}.")
        elif (u := a.get("undated_reference")) and u.get("quote"):
            m = re.fullmatch(r"(\d+)\.(\d+)", u["article"])
            ref = f"articolul {m[1]} alineatul ({m[2]})" if m else f"trimiterea EUR-Lex {u['article']}"
            out.append(f"Directiva nu are o dată fixă de transpunere: {ref} o stabilește altfel: "
                       f"„{' '.join(u['quote'].split())}”")
        else:
            out.append("EUR-Lex nu înregistrează nicio dată de transpunere pentru această directivă.")
        for o in a.get("other_dates") or []:
            out.append(f"{o['label_ro']}: {ro_date(o['date'])}.")
        if deadline and date.fromisoformat(deadline) < ACCESSION:
            out.append(f"Acest termen a trecut înainte ca România să adere la UE ({date_ro(ACCESSION)}), deci nu "
                       "este termenul României; datele de aici nu spun de când trebuie aplicată directiva în România.")
    else:
        out.append("Actul este un regulament: se aplică direct în toate statele, fără legi naționale care să-l preia; "
                   "statele pot avea totuși de adoptat măsuri de aplicare.")
        if dates := sorted({t["date"] for t in d["regulation"].get("deadlines") or []}):
            out.append("Termene înregistrate pentru regulament în EUR-Lex (nu se știe cine trebuie să acționeze la ele: "
                       "statele membre, Comisia sau alt organism): " + ", ".join(ro_date(x) for x in dates) + ".")
    verified = kind == "directive" or d.get("cases_fetched") or d.get("scanned")
    if verified:  # un regulament neverificat în registru nu are o situație pe care s-o spună materialul
        out.append(f"Situația României pe site: {ro['stage_label_ro']}"
                   + (f" (de la {ro_date(ro['stage_date'])})" if ro.get("stage_date") else "") + ".")
    if ms := romania.measures(ro):
        out.append("Măsuri naționale pe care România le-a notificat Comisiei pentru acest act (EUR-Lex):\n"
                   + "\n".join(f"- {m['act_type']} nr. {m['local_id']}: {' '.join(m['title'].split())} (Monitorul Oficial nr. "
                               f"{m.get('journal_number') or '?'} din {ro_date(m.get('journal_date'))}; notificată "
                               f"Comisiei la {ro_date(m.get('notified'))})" for m in ms))
    else:
        out.append("România nu a notificat Comisiei nicio măsură națională pentru acest act (EUR-Lex).")
    for c in ro["cases"]:
        steps = "\n".join(f"  - {ro_date(x['date'])}: {x['label_ro']}" + (f", cauza {x['court_case']}" if x.get("court_case")
                          else "") + (f", {court_ruling(x['court_ruling'])}" if x.get("court_ruling") else "")
                          for x in c["decisions"])
        out.append(f"Procedura de încălcare {c['number']} împotriva României ({c['kind_ro']}; "
                   f"{'deschisă' if c['active'] else 'închisă'}): {c['title']}\n{steps}")
        if client is not None and c["decisions"]:
            last = c["decisions"][-1]
            if last.get("memo_url") and (text := press_passages(client, last["memo_url"], c["number"])):
                out.append(f"Din comunicatul Comisiei din {ro_date(last['date'])}, paragraful despre procedura "
                           f"{c['number']}:\n\n{text}")
        if m := romania.mae_claim(c):  # raportarea MAE verificată, legată de procedură ca pe pagină (pipeline/mae.py)
            if m["listed"]:
                out.append(f"Raportarea MAE (cel mai nou raport verificat), pentru procedura {c['number']} în ansamblul ei, "
                           f"nu pentru o anumită lege: etapa „{m['stage_ro']}”; stadiul transpunerii, după raportarea MAE: "
                           f"„{m['claim'] or ''}”" + (f"; observația din raportare: „{m['note_ro']}”" if m["note_ro"] else "") + ".")
            else:
                out.append(f"Procedura {c['number']} nu mai figurează în cel mai nou raport MAE verificat; nu cita o "
                           "raportare MAE pentru ea.")
    if not ro["cases"]:
        out.append(no_case_line(kind, d))
    if notes := glossary_notes(kind, ro):
        out.append(notes)
    return Source("romania", "\n\n".join(out), "date oficiale despre România", "", writer="impact_scriitor.md",
                  reviewer="impact_recenzent.md", reviser="impact_revizie.md")


def act_of(celex: str, data: Path) -> Act:
    p = data / "processed" / f"{celex}.json"
    if p.exists():
        d = json.loads(p.read_text())["directive"]
        return Act(celex, "directive", f"Directiva {d['number']}", d["title_ro"])
    r = json.loads((data / "processed" / "regulations" / f"{celex}.json").read_text())["regulation"]
    return Act(celex, "regulation", r["official_ro"], r["title_ro"])


def todo(data: Path, which: str) -> list[str]:
    """Actele cu rezumat al căror paragraf lipsește sau a fost scris din alte date decât cele de acum.
    `open`: numai cele cu o procedură deschisă împotriva României; `all`: toate."""
    have = romania.load()
    out = []
    for kind, folder, key in (("directive", data / "processed", "directive"),
                              ("regulation", data / "processed" / "regulations", "regulation")):
        for p in sorted(folder.glob("*.json")):
            d = json.loads(p.read_text())
            celex = d[key]["celex"]
            if summary_of(kind, d) is None or romania.current(celex, kind, d, have):
                continue
            if which == "open" and not any(c["active"] for c in romania.ro_status(d)["cases"]):
                continue
            out.append(celex)
    return out


def entry(res, d: dict, today: date, reviewers) -> dict:
    return {"celex": res.act.celex, "text": res.text, "checked": today.isoformat(),
            "reviewers": [r.name for r in reviewers], "fingerprint": romania.fingerprint(res.act.kind, d)}


def write(ok: list, facts: dict[str, dict], today: date, reviewers) -> None:
    """Înlocuiește paragrafele acestor acte în content/romania.yaml dintr-o singură mișcare: scrie o copie alături,
    o verifică și o pune în locul fișierului, ca o oprire la jumătate să nu piardă paragrafele vechi."""
    ok = [r for r in ok if romania.well_formed(r.text)]
    fd, name = tempfile.mkstemp(prefix=".romania-", suffix=".yaml", dir=romania.FILE.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(romania.FILE.read_text() if romania.FILE.exists() else "")
        summarize.remove(tmp, {r.act.celex for r in ok})
        summarize.insert(tmp, [entry(r, facts[r.act.celex], today, reviewers) for r in ok])
        romania.load(tmp)  # un fișier care nu s-ar încărca nu înlocuiește unul bun
        tmp.chmod(0o644)  # mkstemp face fișierul 0600; content/romania.yaml rămâne citibil ca celelalte
        os.replace(tmp, romania.FILE)
    finally:
        tmp.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m pipeline.impact")
    ap.add_argument("celex", nargs="*")
    ap.add_argument("--data", type=Path, default=summarize.ROOT / "data")
    ap.add_argument("--agents", type=Path, default=summarize.PROMPTS / "agenti.toml")
    ap.add_argument("--report", type=Path, default=summarize.ROOT / "data" / "review" / "impact.md")
    ap.add_argument("--todo", choices=["open", "all"], help="actele fără paragraf sau cu paragraf învechit")
    ap.add_argument("--limit", type=int, help="cel mult atâtea acte din --todo")
    ap.add_argument("--write", action="store_true", help="scrie paragrafele aprobate în content/romania.yaml")
    ap.add_argument("--offline", action="store_true", help="fără comunicatele Comisiei")
    ap.add_argument("--show", action="store_true", help="arată doar materialul, fără modele")
    args = ap.parse_args(argv)
    celexes = list(dict.fromkeys(args.celex)) or (todo(args.data, args.todo) if args.todo else [])
    if args.todo and args.limit:
        celexes = celexes[: args.limit]
    if not celexes:
        print("niciun act de făcut")
        return 0
    summarize.USAGE.reset()
    writer, reviewers = summarize.load_agents(args.agents)
    summarize.check_prompts("impact_scriitor.md", "impact_revizie.md", "impact_recenzent.md")
    results, skipped, facts = [], [], {}
    with httpx.Client() as client:
        for celex in celexes:
            act = act_of(celex, args.data)
            d = facts[celex] = processed(act, args.data)
            src = romania_material(act, d, None if args.offline else client)
            if src is None:
                skipped.append((act, "actul nu are încă un rezumat pe site"))
                continue
            if args.show:
                print(f"# {celex}\n\n{summarize.material(act, src)}\n")
                continue
            print(f"{celex}: scriitorul și recenzenții lucrează...", flush=True)
            res = summarize.review(act, src, writer, reviewers)
            print(f"{celex}: {'aprobat' if res.accepted else 'eroare' if res.error else 'neaprobat'}")
            results.append(res)
    if args.show:
        return 0
    today = date.today()
    rep = summarize.report(results, skipped, today).replace(
        "# Runda de rezumate", "# Paragrafele „Ce înseamnă pentru România”", 1)
    rep += "\n\n# Materialul primit de scriitor și recenzenți\n" + "".join(
        f"\n## {r.act.celex}\n\n{summarize.material(r.act, r.source)}\n" for r in results)
    rep += summarize.USAGE.text(level=1)  # la final, nu sub material
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(rep)  # raportul întâi: o scriere refuzată nu pierde runda
    if args.write and (ok := [r for r in results if r.accepted]):
        write(ok, facts, today, reviewers)
    print(f"aprobate: {sum(r.accepted for r in results)} din {len(results)}; raportul: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
