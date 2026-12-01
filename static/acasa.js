// Prima pagină: filele „Decizii recente” / „Termene apropiate”. Fără script, ambele liste sunt pe pagină, una sub
// alta, iar legăturile #decizii și #h-next duc la ele. Cu script, o filă se alege din clic, din săgețile stânga/dreapta,
// Home și End, din adresă (#decizii, #h-next) și din legăturile antetului către ele. Un salt la o filă aduce în
// vedere titlul „Actualizări” și filele (nu numai lista) și, din antet, mută focusul pe fila aleasă.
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
    for (var i = 0; i < panels.length; i++) if ("#" + panels[i].id === hash) return i;
    return -1;
  }
  // `push`: o legătură din antet lasă o intrare în istoric (Înapoi revine unde era cititorul); filele și tastele
  // doar înlocuiesc adresa.
  function activate(i, push) {
    select(i);
    try { history[push ? "pushState" : "replaceState"](null, "", "#" + panels[i].id); } catch (e) { /* adresa rămâne */ }
  }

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
  // Legăturile către file (din antet): fila se alege aici, adresa se schimbă fără salt, iar focusul trece pe filă.
  Array.prototype.forEach.call(document.querySelectorAll('a[href^="#"]'), function (a) {
    var i = indexFor(a.getAttribute("href"));
    if (i === -1) return;
    a.addEventListener("click", function (e) {
      // Ctrl/Cmd/Shift+clic sau alt buton: comportamentul obișnuit al browserului (filă nouă, fereastră nouă).
      if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      activate(i, true);
      section.scrollIntoView();
      tabs[i].focus({ preventScroll: true });
    });
  });

  var start = indexFor(location.hash);
  select(start === -1 ? 0 : start);
  list.hidden = false;
  // Browserul a sărit deja la panou cu ambele liste pe pagină; după ascunderea celeilalte, saltul se reface.
  if (start !== -1) {
    section.scrollIntoView();
    // Unele browsere sar la fragment abia la încărcarea completă; saltul se reface atunci numai dacă cititorul nu a
    // derulat sau apăsat ceva între timp.
    var moved = false;
    var mark = function () { moved = true; };
    ["wheel", "touchstart", "keydown", "mousedown"].forEach(function (t) { window.addEventListener(t, mark, { once: true, passive: true }); });
    window.addEventListener("load", function () { if (!moved && indexFor(location.hash) === start) section.scrollIntoView(); });
  }
})();
