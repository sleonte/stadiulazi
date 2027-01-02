// Prima pagină: filele „Decizii recente” / „Termene apropiate”. Fără script, ambele liste sunt pe pagină, una sub
// alta, iar legăturile #decizii și #h-next duc la ele. Cu script, o filă se alege din clic, din săgețile stânga/dreapta,
// Home și End, din adresă (#decizii, #h-next) și din legăturile paginii către ele, dacă are. Un salt la o filă aduce în
// vedere titlul „Actualizări” și filele, nu numai lista (pe telefon, filele), și, dintr-o legătură, mută focusul pe fila aleasă.
// Adresele vechi ale exploratorului de pe prima pagină (până la redesign): /?stadiu=…, /?q=…, /?fata=…, /?termen=viitor.
// Filtrul lor stă acum în pagina Directive; adresa se trimite acolo, cu filtrele echivalente, ca o legătură distribuită
// atunci să arate în continuare directivele cerute. Vederea („vedere”) și domeniul de pe bandă nu au echivalent.
(function () {
  "use strict";
  var p = new URLSearchParams(location.search);
  var STAGES = ["not_due", "due_no_action", "case_closed", "formal_notice", "reasoned_opinion", "referred", "fines"];
  var ZONES = ["future", "none", "open"];
  // Numai valorile pe care exploratorul vechi le aplica; una necunoscută sau goală lasă adresa pe Acasă, ca atunci.
  var stadiu = p.get("stadiu"), q = (p.get("q") || "").trim(), fata = p.get("fata"), termen = p.get("termen");
  if (STAGES.indexOf(stadiu) < 0 && ZONES.indexOf(stadiu) < 0) stadiu = null;
  if (fata !== "ahead" && fata !== "same" && fata !== "behind") fata = null;
  if (!stadiu && !q && !fata && termen !== "viitor") return;
  var out = new URLSearchParams();
  if (q) out.set("q", q);
  // Zonele benzii vechi: „future” = termen neîmplinit, „open” = orice procedură deschisă, „none” = fără o
  // procedură deschisă (două stadii, fără un filtru unic în pagina Directive: se arată toate directivele).
  if (stadiu === "future" || termen === "viitor") out.set("ro", "not_due");
  else if (stadiu === "open") out.set("ro", "open");
  else if (STAGES.indexOf(stadiu) >= 0) out.set("ro", stadiu);
  else out.set("ro", "toate");
  if (fata) out.set("fata", fata);
  var root = document.querySelector('link[rel="stylesheet"][href*="static/buletin.css"]');
  var base = root ? root.getAttribute("href").split("static/")[0] : "";
  location.replace(base + "registru/?" + out.toString());
})();

(function () {
  "use strict";
  var list = document.querySelector(".feed-tabs");
  if (!list) return;
  var tabs = Array.prototype.slice.call(list.querySelectorAll('[role="tab"]'));
  var section = list.closest(".updates") || list;
  var panels = tabs.map(function (t) { return document.getElementById(t.getAttribute("aria-controls")); });

  panels.forEach(function (p, i) {
    p.setAttribute("role", "tabpanel");
    p.setAttribute("aria-labelledby", tabs[i].id);
  });

  function select(i) {
    tabs.forEach(function (t, j) {
      var on = i === j;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      panels[j].hidden = !on;
    });
  }
  function indexFor(hash) {
    if (hash === "#termene") hash = "#h-next";  // adresa veche a calendarului de pe prima pagină
    for (var i = 0; i < panels.length; i++) if ("#" + panels[i].id === hash) return i;
    return -1;
  }
  // `push`: o legătură din pagină lasă o intrare în istoric (Înapoi revine unde era cititorul); filele și tastele
  // doar înlocuiesc adresa.
  function activate(i, push) {
    select(i);
    try { history[push ? "pushState" : "replaceState"](null, "", "#" + panels[i].id); } catch (e) { /* adresa rămâne */ }
  }

  // Saltul la o filă: la „Actualizări”; pe telefon, unde între titlu și file stau reperele (D-033), chiar la file, ca lista
  // cerută să rămână în ecran și cu textul mărit.
  var briefing = section.querySelector(".mobile-briefing");
  function jump() { (briefing && briefing.getClientRects().length ? list : section).scrollIntoView(); }

  tabs.forEach(function (t, i) { t.addEventListener("click", function () { activate(i); }); });
  list.addEventListener("keydown", function (e) {
    var i = tabs.indexOf(e.target);
    if (i === -1) return;
    var next = { ArrowLeft: (i + tabs.length - 1) % tabs.length, ArrowRight: (i + 1) % tabs.length, Home: 0, End: tabs.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    activate(next);
    tabs[next].focus();
  });
  window.addEventListener("hashchange", function () { var i = indexFor(location.hash); if (i !== -1) select(i); });
  // Înapoi/Înainte: fila urmează adresa, ca la încărcare (fără fragmentul unei file, „Decizii recente”); poziția o
  // reface browserul, fără un salt în plus.
  window.addEventListener("popstate", function () { var i = indexFor(location.hash); select(i === -1 ? 0 : i); });
  // Legăturile din pagină către file: fila se alege aici, adresa se schimbă fără salt, iar focusul trece pe filă.
  Array.prototype.forEach.call(document.querySelectorAll('a[href^="#"]'), function (a) {
    var i = indexFor(a.getAttribute("href"));
    if (i === -1) return;
    a.addEventListener("click", function (e) {
      // Ctrl/Cmd/Shift+clic sau alt buton: comportamentul obișnuit al browserului (filă nouă, fereastră nouă).
      if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      activate(i, true);
      jump();
      tabs[i].focus({ preventScroll: true });
    });
  });

  var start = indexFor(location.hash);
  select(start === -1 ? 0 : start);
  list.hidden = false;
  // Browserul a sărit deja la panou cu ambele liste pe pagină; după ascunderea celeilalte, saltul se reface.
  if (start !== -1) {
    jump();
    // Unele browsere sar la fragment abia la încărcarea completă; saltul se reface atunci numai dacă cititorul nu a
    // derulat sau apăsat ceva între timp.
    var moved = false;
    var mark = function () { moved = true; };
    ["wheel", "touchstart", "keydown", "mousedown"].forEach(function (t) { window.addEventListener(t, mark, { once: true, passive: true }); });
    window.addEventListener("load", function () { if (!moved && indexFor(location.hash) === start) jump(); });
  }
})();

// România în UE: statul comparat cu România (?peer=, implicit cel ales de pagină). O valoare necunoscută
// lasă comparația implicită; înapoi/înainte refac alegerea din adresă.
(function () {
  var form = document.getElementById("eu-peer");
  if (!form) return;
  var select = form.elements.peer, fallback = select.value;
  var bars = Array.prototype.slice.call(document.querySelectorAll(".eu-bars > li[data-code]"));
  // Statul ales este marcat și în tabelul celor 27 (desktop) și în lista de pe telefon (D-002), cu text, nu doar cu culoare.
  var rows = Array.prototype.slice.call(document.querySelectorAll(".eu-table tr[data-code], .eu-list > ol > li[data-code]"));
  var name = document.querySelector("[data-peer-name]"), count = document.querySelector("[data-peer-count]");
  var note = document.querySelector("[data-chart-note]");
  // „România, Bulgaria (statul ales), Danemarca … și Polonia”: barele la vedere, în ordinea lor, ca la construire.
  function names(code) {
    var out = bars.filter(function (li) { return !li.hidden; }).map(function (li) {
      return li.querySelector(".eu-bar-name").firstChild.textContent + (li.getAttribute("data-code") === code ? " (statul ales)" : "");
    });
    return out.slice(0, -1).join(", ") + " și " + out[out.length - 1];
  }
  function valid(code) { return !!select.querySelector('option[value="' + CSS.escape(code) + '"]'); }
  function show(code) {
    select.value = code;
    rows.forEach(function (row) {
      var peer = row.getAttribute("data-code") === code;
      if (row.getAttribute("data-code") !== "RO") row.classList.toggle("is-peer", peer);
      row.querySelector("[data-peer-mark]").hidden = !peer;
    });
    bars.forEach(function (li) {
      var peer = li.getAttribute("data-code") === code;
      li.hidden = !(li.hasAttribute("data-base") || peer);
      if (li.getAttribute("data-code") !== "RO") li.classList.toggle("is-peer", peer);
      li.querySelector("[data-peer-mark]").hidden = !peer;
      if (peer) {
        var n = li.querySelector(".eu-bar-name").firstChild.textContent, c = li.querySelector("strong").textContent;
        if (name.textContent !== n) name.textContent = n;
        if (count.textContent !== c) count.textContent = c;
      }
    });
    var text = names(code) + ". Toate cele 27, mai jos.";
    if (note.textContent !== text) note.textContent = text;
  }
  function fromUrl() {
    var code = new URLSearchParams(location.search).get("peer");
    show(code && valid(code) ? code : fallback);
  }
  form.hidden = false;
  fromUrl();
  select.addEventListener("change", function () {
    var params = new URLSearchParams(location.search);
    if (select.value === fallback) params.delete("peer"); else params.set("peer", select.value);
    var q = params.toString();
    history.pushState(null, "", location.pathname + (q ? "?" + q : "") + location.hash);
    show(select.value);
  });
  form.addEventListener("submit", function (e) { e.preventDefault(); });
  window.addEventListener("popstate", fromUrl);
})();
