// Căutarea și filtrele registrului directivelor (pagina Registru).
// Fără script, lista se arată întreagă și formularul rămâne ascuns; Ctrl+F merge în continuare.
(function () {
  "use strict";
  var form = document.getElementById("finder");
  if (!form) return;
  var rows = Array.prototype.slice.call(document.querySelectorAll(".register > li[data-q]"));
  var top = document.querySelector("[data-result-top]");
  var count = top.querySelector("[data-count]");
  var active = top.querySelector("[data-active]");
  var empty = document.querySelector("[data-empty]");
  var fields = ["q", "ro", "termen", "domeniu", "fata"];
  var labels = { ro: "Stadiul României", termen: "Termen", domeniu: "Domeniu", fata: "Față de cele mai multe state" };
  var OPEN = { formal_notice: 1, reasoned_opinion: 1, referred: 1, fines: 1 };
  // Registrul se deschide pe procedurile deschise ale României (decizia proprietarului din 2026-10-13):
  // opțiunea "selected" din șablon. "toate" (orice stadiu) e valoare reală, ca adresa distribuită s-o poată spune.
  var ALL = "toate";
  var roDefault = form.elements.ro.querySelector("option[selected]");
  var defaults = { ro: roDefault ? roDefault.value : "" };
  var noteRo = empty.querySelector(".no-results-ro");
  var allBtn = empty.querySelector("[data-all]");
  var more = form.querySelector(".reg-more");

  // Aceeași normalizare ca la construire: litere mici, fără diacritice (ș, ş și s se potrivesc toate).
  function fold(s) {
    return s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
  }

  function matches(li, v) {
    var d = li.dataset;
    if (v.q) {
      var words = fold(v.q).split(/\s+/).filter(Boolean);
      for (var i = 0; i < words.length; i++) if (d.q.indexOf(words[i]) < 0) return false;
    }
    if (v.ro === "open" ? !OPEN[d.ro] : v.ro && v.ro !== ALL && d.ro !== v.ro) return false;
    if (v.termen === "past" || v.termen === "future" || v.termen === "none") {
      if (d.due !== v.termen) return false;
    } else if (v.termen && d.year !== v.termen) return false;
    if (v.domeniu && (" " + d.areas + " ").indexOf(" " + v.domeniu + " ") < 0) return false;
    if (v.fata && d.fata !== v.fata) return false;
    return true;
  }

  function values() {
    var v = {};
    fields.forEach(function (f) { v[f] = form.elements[f].value.trim(); });
    return v;
  }

  // Filtrele active, în cuvinte: „Stadiul României: Aviz motivat (12) · Termen: În 2025”.
  function describe(v) {
    var parts = [];
    if (v.q) parts.push("Căutare: „" + v.q + "”");
    Object.keys(labels).forEach(function (f) {
      if (!v[f] || v[f] === ALL) return;
      var el = form.elements[f];
      parts.push(labels[f] + ": " + el.options[el.selectedIndex].text);
    });
    return parts.join(" · ");
  }

  function apply(updateUrl) {
    var v = values(), shown = 0;
    rows.forEach(function (li) {
      var ok = matches(li, v);
      li.hidden = !ok;
      if (ok) shown++;
    });
    count.textContent = shown;
    var text = describe(v);
    active.textContent = text ? "Filtre active: " + text : "";
    active.hidden = !text;
    empty.hidden = shown > 0;
    // Fără nicio potrivire sub un filtru pe România, oferă aceeași căutare pe toate directivele.
    var roFiltered = !!v.ro && v.ro !== ALL;
    noteRo.hidden = allBtn.hidden = !roFiltered;
    if (updateUrl) {
      // Păstrează vederea filtrată în adresă, ca să poată fi distribuită sau citată și ca butonul Înapoi
      // să o refacă la întoarcerea din fișă. Vederea implicită nu are parametri; "ro=toate" se scrie explicit.
      var p = new URLSearchParams();
      fields.forEach(function (f) { if (v[f] && (v[f] !== defaults[f] || v[f] === ALL)) p.set(f, v[f]); });
      var qs = p.toString();
      // Fișa deschisă din această intrare rămâne: dacă rândul ei se vede încă, revenirea prin istoric îl găsește.
      var keep = opened();
      history.replaceState(keep ? { opened: keep } : null, "", qs ? "?" + qs : location.pathname);
    }
  }

  // Șterge tot, inclusiv filtrul implicit pe România (arată toate directivele), și mută focusul în căutare.
  function clear() {
    form.reset();
    setTimeout(function () { form.elements.ro.value = ALL; apply(true); form.elements.q.focus(); }, 0);
  }

  // Refă din adresă o vedere distribuită; un parametru necunoscut sau o valoare care nu există se ignoră.
  function restore() {
    var params = new URLSearchParams(location.search);
    fields.forEach(function (f) {
      var el = form.elements[f], val = params.get(f);
      if (!val) { el.value = f === "ro" ? defaults.ro : ""; return; }
      // Un stadiu al României fără nicio directivă în ediția de azi are opțiunea dezactivată, dar o adresă distribuită
      // când avea directive îl păstrează: lista arată zero, nu vederea implicită (care ar fi alte directive).
      var opt = el.tagName === "SELECT" && el.querySelector('option[value="' + CSS.escape(val) + '"]');
      if (el.tagName === "SELECT" && (!opt || (opt.disabled && f !== "ro"))) {
        el.value = f === "ro" ? defaults.ro : "";  // o valoare necunoscută: implicitul paginii, nu ce rămăsese în formular
        return;
      }
      el.value = val;
    });
    // Un filtru din „Mai multe filtre” ales în adresă rămâne la vedere.
    if (more && (form.elements.domeniu.value || form.elements.fata.value)) more.open = true;
  }

  var timer;
  form.elements.q.addEventListener("input", function () {
    clearTimeout(timer);
    timer = setTimeout(function () { apply(true); }, 120);
  });
  form.addEventListener("change", function (e) {
    if (e.target.tagName === "SELECT") apply(true);
  });
  form.addEventListener("submit", function (e) { e.preventDefault(); apply(true); });
  top.querySelector("[data-clear]").addEventListener("click", clear);
  empty.querySelector("[data-reset]").addEventListener("click", clear);
  allBtn.addEventListener("click", function () { form.elements.ro.value = ALL; apply(true); form.elements.ro.focus(); });
  // Revenit din fișa unei directive, prin „Înapoi la registru” (fragmentul „#inapoi”, pus de js.js) sau prin butonul
  // Înapoi al browserului: focusul trece pe legătura rândului de unde a plecat cititorul, dacă rândul se vede, ca
  // tastatura să nu reia pagina de la început (același model ca lista Regulamentelor). Fișa deschisă stă în starea
  // intrării din istoric (history.state); o reîncărcare sau o venire din antet nu mută cititorul.
  function opened() {
    var st = history.state;
    return st && typeof st.opened === "string" ? st.opened : null;
  }
  function focusRow(celex) {
    var li = document.querySelector('.register > li[data-celex="' + CSS.escape(celex) + '"]:not([hidden])');
    var a = li && li.querySelector(".ledger-name a");
    if (a) a.focus();
  }
  function focusOrigin() {
    if (location.hash === "#inapoi") {
      history.replaceState(null, "", location.pathname + location.search);
      var from = document.referrer ? new URL(document.referrer) : null;
      var m = from && from.origin === location.origin && /\/directiva\/([0-9A-Z()]+)\/?$/.exec(from.pathname);
      if (m) focusRow(m[1]);
      return;
    }
    var last = opened(), nav = performance.getEntriesByType && performance.getEntriesByType("navigation")[0];
    if (last && nav && nav.type === "back_forward") focusRow(last);
  }
  document.addEventListener("click", function (e) {
    // Numai un clic simplu: cu o tastă modificatoare legătura se deschide în altă filă, iar lista rămâne pe loc.
    if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || !e.target.closest) return;
    var a = e.target.closest(".register .ledger-name a");
    try {
      if (a) history.replaceState({ opened: a.closest(".ledger-row").dataset.celex }, "", location.href);
      else if (e.target.closest("a[href]") && opened()) history.replaceState(null, "", location.href);
    } catch (e1) { /* istoric indisponibil */ }
  });

  // Pagina venită din cache-ul de navigare (Înapoi din fișă) își reface filtrele după adresă.
  window.addEventListener("pageshow", function (e) { if (e.persisted) { restore(); apply(false); var o = opened(); if (o) focusRow(o); } });
  window.addEventListener("popstate", function () { restore(); apply(false); });

  restore();
  form.hidden = false;
  top.hidden = false;
  apply(false);
  try { focusOrigin(); } catch (e) { /* adresă de proveniență ilizibilă: focusul rămâne la începutul paginii */ }
})();
