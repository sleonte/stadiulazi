// Căutarea și filtrele pentru tabelul cu toate directivele (pagina Registru).
// Fără script, tabelul se arată întreg și formularul rămâne ascuns; Ctrl+F merge în continuare.
(function () {
  "use strict";
  var form = document.getElementById("finder");
  if (!form) return;
  var rows = Array.prototype.slice.call(document.querySelectorAll(".register tbody tr[data-q]"));
  var empty = document.querySelector(".register .no-results");
  var count = form.querySelector("[data-count]");
  var bar = document.querySelector(".finder-bar");
  var fields = ["q", "ro", "termen", "domeniu", "fata"];
  var OPEN = { formal_notice: 1, reasoned_opinion: 1, referred: 1, fines: 1 };
  // Tabelul se deschide pe procedurile deschise ale României (decizia proprietarului din 2026-10-13):
  // opțiunea "selected" din șablon. "toate" (orice stadiu) e valoare reală, ca adresa distribuită s-o poată spune.
  var ALL = "toate";
  var roDefault = form.elements.ro.querySelector("option[selected]");
  var defaults = { ro: roDefault ? roDefault.value : "" };
  var noteRo = document.querySelector(".register .no-results-ro");
  var allBtn = empty.querySelector("[data-all]");

  // Aceeași normalizare ca la construire: litere mici, fără diacritice (ș, ş și s se potrivesc toate).
  function fold(s) {
    return s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
  }

  function matches(tr, v) {
    var d = tr.dataset;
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

  function apply(updateUrl) {
    var v = values(), shown = 0;
    rows.forEach(function (tr) {
      var ok = matches(tr, v);
      tr.hidden = !ok;
      if (ok) shown++;
    });
    count.textContent = shown;
    empty.hidden = shown > 0;
    // Fără nicio potrivire sub un filtru pe România, oferă aceeași căutare pe toate directivele.
    var roFiltered = !!v.ro && v.ro !== ALL;
    noteRo.hidden = allBtn.hidden = !roFiltered;
    if (updateUrl) {
      // Păstrează vederea filtrată în adresă, ca să poată fi distribuită sau citată. Vederea implicită
      // nu are parametri; "ro=toate" se scrie explicit, ca adresa să spună limpede „toate stadiile”.
      var p = new URLSearchParams();
      fields.forEach(function (f) { if (v[f] && v[f] !== defaults[f]) p.set(f, v[f]); });
      var qs = p.toString();
      history.replaceState(null, "", qs ? "?" + qs : location.pathname);
    }
  }

  // form.reset() declanșează evenimentul "reset" de mai jos, care aplică iar după golirea câmpurilor.
  // Resetarea șterge toate filtrele, inclusiv cel implicit pe România: arată toate directivele.
  function reset() { form.reset(); }

  // Refă din adresă o vedere distribuită.
  var params = new URLSearchParams(location.search);
  fields.forEach(function (f) {
    var el = form.elements[f], val = params.get(f);
    if (!val) return;
    if (el.tagName === "SELECT" && !el.querySelector('option[value="' + CSS.escape(val) + '"]')) return;
    el.value = val;
  });

  var timer;
  form.elements.q.addEventListener("input", function () {
    clearTimeout(timer);
    timer = setTimeout(function () { apply(true); }, 120);
  });
  form.addEventListener("change", function (e) {
    if (e.target.tagName === "SELECT") apply(true);
  });
  form.addEventListener("submit", function (e) { e.preventDefault(); apply(true); });
  form.addEventListener("reset", function () {
    setTimeout(function () { form.elements.ro.value = ALL; apply(true); form.elements.q.focus(); }, 0);
  });
  empty.querySelector("[data-reset]").addEventListener("click", reset);
  allBtn.addEventListener("click", function () { form.elements.ro.value = ALL; apply(true); });

  // Rândul sticky cu capetele tabelului stă sub bara sticky a filtrelor.
  if (bar && "ResizeObserver" in window) {
    new ResizeObserver(function () {
      document.documentElement.style.setProperty("--finder-h", bar.offsetHeight + "px");
    }).observe(bar);
  }

  form.hidden = false;
  apply(false);
})();
