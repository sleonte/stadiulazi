// Starea actualizării zilnice, în antetul fiecărei pagini (D-014, varianta A). Când actualizarea zilei eșuează,
// site-ul nu se reconstruiește, deci un text scris la construire nu poate spune asta: scriptul compară ziua datelor
// (ediția, ziua UTC a preluării) cu ceasul cititorului și cu programul verificărilor automate, scris de construire
// în atributele lui [data-update-status] (pipeline/build.py, check_schedule; orele în minute UTC).
//
// Nu știe niciodată de ce lipsesc datele și nu deosebește „rulează acum” de „a eșuat și se reia”: spune numai ce
// ediție e afișată și când e următoarea verificare. Calculează o singură dată, la încărcare (fără aria-live).
// Fără script, dacă ora României nu se poate calcula sau dacă acest fișier nu rulează deloc (js.js arată atunci
// banda la `load`), banda arată programul static. Un ceas sau o ediție
// neplauzibile (ediția în viitor, peste 366 de zile) lasă numai ediția.
(function (root) {
  "use strict";

  var DAY = 86400000;
  var MONTHS = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie",
    "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie"];

  function utcDay(ms) { return Math.floor(ms / DAY); }

  function dateRo(day) {
    var d = new Date(day * DAY);
    return d.getUTCDate() + " " + MONTHS[d.getUTCMonth()] + " " + d.getUTCFullYear();
  }

  // „3 zile”, „20 de zile”, „101 zile” (numerele terminate în 01–19 nu iau „de”).
  function days(n) {
    var r = n % 100;
    return n + (r === 0 || r >= 20 ? " de zile" : " zile");
  }

  // Ziua și ora unui moment în ora României: { day: număr de zile, time: "HH:MM" }.
  function bucharest(ms) {
    var parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: "Europe/Bucharest", year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hourCycle: "h23", hour12: false,
    }).formatToParts(new Date(ms));
    var p = {};
    parts.forEach(function (x) { p[x.type] = x.value; });
    // Un motor care tot formatează pe 12 ore (sau scrie „24”) nu dă ora României: cade pe programul static.
    if (p.dayPeriod || !/^([01]\d|2[0-3])$/.test(p.hour || "")) throw new Error("ora");
    return { day: utcDay(Date.UTC(+p.year, +p.month - 1, +p.day)), time: p.hour + ":" + p.minute };
  }

  // Prima verificare strict după `now`: azi, între first și last din step în step, altfel mâine la first.
  function nextCheck(now, s) {
    var start = utcDay(now) * DAY;
    for (var m = s.first; m <= s.last; m += s.step) {
      if (start + m * 60000 > now) return start + m * 60000;
    }
    return start + DAY + s.first * 60000;
  }

  // Starea pentru momentul `now` (ms), ediția `edition` ("AAAA-LL-ZZ") și programul `s` ({first, last, step,
  // grace}, minute UTC). Întoarce { kind: "note" | "band" | "none", head, next }.
  function state(now, edition, s) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(edition || "");
    if (!m || !isFinite(now)) return { kind: "none" };
    var t = Date.UTC(+m[1], +m[2] - 1, +m[3]);
    var d = new Date(t);
    // Date.UTC îndreaptă datele imposibile (2026-02-30 → 2 martie): o asemenea ediție nu e o zi.
    if (d.getUTCFullYear() !== +m[1] || d.getUTCMonth() !== +m[2] - 1 || d.getUTCDate() !== +m[3]) return { kind: "none" };
    var e = utcDay(t);
    var z = utcDay(now);
    var age = z - e;
    if (!(age >= 0 && age <= 366)) return { kind: "none" };
    var local = bucharest(now);
    var sameDay = local.day === z;  // după miezul nopții în România, ziua UTC e încă cea dinainte
    if (age === 0) {
      return { kind: "note", head: sameDay ? "Datele de azi au fost preluate." : "Datele din " + dateRo(e) + " au fost preluate." };
    }
    var at = nextCheck(now, s);
    var when = bucharest(at);
    var rel = when.day === local.day ? "azi" : when.day === local.day + 1 ? "mâine" : "pe " + dateRo(when.day);
    var minute = now - z * DAY;
    minute = Math.floor(minute / 60000);
    if (age === 1 && minute < s.first) {
      return { kind: "note", head: "Prima verificare automată, " + rel + " la " + when.time + " (ora României)." };
    }
    var next = "Următoarea verificare automată, " + rel + " la " + when.time + " (ora României).";
    if (age === 1 && minute < s.last + s.grace) {
      return { kind: "band", head: sameDay ? "Datele de azi nu sunt încă publicate." : "Datele din " + dateRo(z) + " nu sunt încă publicate.", next: next };
    }
    if (age === 1) {
      return {
        kind: "band",
        head: sameDay ? "Datele de azi nu au fost publicate. Site-ul afișează datele de ieri."
          : "Datele din " + dateRo(z) + " nu au fost publicate. Site-ul afișează datele din " + dateRo(e) + ".",
        next: next,
      };
    }
    return { kind: "band", head: "Datele afișate au " + days(age) + ".", next: next };
  }

  // Banda unei ediții cu registrul Comisiei întârziat (scrisă la construire): fraza care ține locul programului static.
  // Gol = rămâne programul (datele EUR-Lex sunt de azi sau starea nu se poate calcula).
  function lateText(now, edition, s) {
    var r = state(now, edition, s);
    if (r.kind === "band") {
      var p = edition.split("-");
      return "Cea mai recentă ediție publicată este din " + dateRo(utcDay(Date.UTC(+p[0], +p[1] - 1, +p[2]))) + ". " + r.next;
    }
    return r.kind === "note" && utcDay(now) * DAY > Date.parse(edition + "T00:00:00Z") ? r.head : "";
  }

  root.stadiuStare = { state: state, lateText: lateText, nextCheck: nextCheck, days: days };

  if (typeof document === "undefined") return;

  function show() {
    var band = document.querySelector("[data-update-status]");
    if (!band) return;
    // Un atribut lipsă sau gol dă NaN (nu 0, cât ar da `+""`), deci garda de mai jos îl respinge.
    function num(name) { var v = band.getAttribute(name); return v ? Number(v) : NaN; }
    var s = { first: num("data-first"), last: num("data-last"), step: num("data-step"), grace: num("data-grace") };
    var r;
    var late = band.querySelector("[data-update-next]");
    if (band.hasAttribute("data-register-late")) {
      band.setAttribute("data-done", "");
      try {
        var text = s.step > 0 && s.first <= s.last && s.grace >= 0 ? lateText(Date.now(), band.getAttribute("data-edition"), s) : "";
        if (late && text) {
          late.textContent = text;
          late.setAttribute("data-computed", "");  // pe telefon, CSS ascunde numai programul static (D-035)
        }
      } catch (e) { /* fără ora României: rămâne programul static */ }
      return;
    }
    try {
      if (!(s.step > 0) || !(s.first <= s.last) || !(isFinite(s.grace) && s.grace >= 0)) throw new Error("program");
      r = state(Date.now(), band.getAttribute("data-edition"), s);
    } catch (e) {
      band.setAttribute("data-done", "");
      band.classList.add("is-shown");  // fără ora României: rămâne programul static
      return;
    }
    band.setAttribute("data-done", "");
    if (r.kind !== "band") band.hidden = true;  // și când js.js n-a rulat (fără clasa .js)
    if (r.kind === "note") {
      var note = document.querySelector("[data-update-note]");
      if (note) { note.textContent = r.head; note.hidden = false; }
    } else if (r.kind === "band") {
      Array.prototype.slice.call(band.childNodes).forEach(function (n) {
        if (!(n.nodeType === 1 && n.hasAttribute("data-update-link"))) band.removeChild(n);
      });
      var p = document.createElement("p");
      var head = document.createElement("span");
      head.className = "update-head";
      head.textContent = r.head;
      var next = document.createElement("span");
      next.className = "update-next";
      next.textContent = r.next;
      p.appendChild(head);
      p.appendChild(document.createTextNode(" "));  // la copiere și fără CSS, frazele nu se lipesc
      p.appendChild(next);
      // Legătura e deja în pagină (scrisă la construire, ascunsă): scriptul o mută, nu construiește o adresă.
      var a = band.querySelector("a[data-update-link]");
      band.appendChild(p);
      if (a) { a.hidden = false; band.appendChild(a); }
      band.classList.add("is-alert", "is-shown");
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", show);
  else show();
})(typeof window !== "undefined" ? window : globalThis);
