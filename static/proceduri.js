// Căutarea și filtrele listei tuturor procedurilor împotriva României (proceduri/).
// Fără script, lista se arată întreagă și formularul rămâne ascuns; Ctrl+F merge în continuare.
(function () {
  "use strict";
  var form = document.getElementById("finder");
  if (!form) return;
  var groups = Array.prototype.slice.call(document.querySelectorAll(".case-year[data-year]"));
  var top = document.querySelector("[data-result-top]");
  var count = top.querySelector("[data-count]");
  var active = top.querySelector("[data-active]");
  var empty = document.querySelector("[data-empty]");
  var more = form.querySelector(".reg-more");
  var fields = ["q", "stadiu", "an", "tip", "dg"];
  var labels = { stadiu: "Stadiu", an: "Anul primei decizii", tip: "Tip de procedură", dg: "Departamentul Comisiei" };
  var OPEN = { formal_notice: 1, reasoned_opinion: 1, referred: 1, fines: 1 };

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
    if (v.stadiu === "open" ? !OPEN[d.stage] : v.stadiu && d.stage !== v.stadiu) return false;
    if (v.tip && d.kind !== v.tip) return false;
    if (v.an && d.year !== v.an) return false;
    if (v.dg && d.dg !== v.dg) return false;
    return true;
  }

  function values() {
    var v = {};
    fields.forEach(function (f) { v[f] = form.elements[f].value.trim(); });
    return v;
  }

  function describe(v) {
    var parts = [];
    if (v.q) parts.push("Căutare: „" + v.q + "”");
    Object.keys(labels).forEach(function (f) {
      if (!v[f]) return;
      var el = form.elements[f];
      parts.push(labels[f] + ": " + el.options[el.selectedIndex].text);
    });
    return parts.join(" · ");
  }

  function apply(updateUrl) {
    var v = values(), shown = 0, filtered = fields.some(function (f) { return v[f]; });
    groups.forEach(function (sec) {
      var n = 0;
      sec.querySelectorAll("li[data-q]").forEach(function (li) {
        var ok = matches(li, v);
        li.hidden = !ok;
        if (ok) n++;
      });
      sec.hidden = n === 0;
      var note = sec.querySelector("[data-shown]");
      note.hidden = !filtered;
      note.textContent = filtered ? ", afișate: " + n : "";
      shown += n;
    });
    count.textContent = shown;
    var text = describe(v);
    active.textContent = text ? "Filtre active: " + text : "";
    active.hidden = !text;
    empty.hidden = shown > 0;
    if (updateUrl) {
      // Păstrează vederea filtrată în adresă, ca să poată fi distribuită sau citată.
      var p = new URLSearchParams();
      fields.forEach(function (f) { if (v[f]) p.set(f, v[f]); });
      var qs = p.toString();
      history.replaceState(null, "", qs ? "?" + qs : location.pathname + location.hash);
    }
  }

  function clear() {
    form.reset();
    setTimeout(function () { apply(true); form.elements.q.focus(); }, 0);
  }

  // Refă din adresă o vedere distribuită; o valoare necunoscută se ignoră.
  function restore() {
    var params = new URLSearchParams(location.search);
    fields.forEach(function (f) {
      var el = form.elements[f], val = params.get(f);
      if (!val) { el.value = ""; return; }
      if (el.tagName === "SELECT") {
        var known = Array.prototype.some.call(el.options, function (o) { return o.value === val && !o.disabled; });
        if (!known) { el.value = ""; return; }  // o valoare necunoscută nu lasă în urmă ce rămăsese în formular
      }
      el.value = val;
    });
    if (more && (form.elements.tip.value || form.elements.dg.value)) more.open = true;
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
  window.addEventListener("pageshow", function (e) { if (e.persisted) { restore(); apply(false); } });

  // Legătura unui an duce la pagina fără filtre (așa o deschide și o filă nouă). Pe pagină: un an la vedere e un salt
  // obișnuit, cu filtrele păstrate; unul ascuns de filtre devine o intrare nouă în istoric, fără filtre, iar Înapoi
  // reface vederea filtrată din care a plecat cititorul.
  document.querySelectorAll("[data-year-link]").forEach(function (a) {
    a.addEventListener("click", function (e) {
      if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button) return;
      var y = a.dataset.yearLink, sec = document.querySelector('.case-year[data-year="' + y + '"]');
      if (!sec) return;
      e.preventDefault();
      if (sec.hidden) {
        history.pushState(null, "", location.pathname + "#an-" + y);
        fields.forEach(function (f) { form.elements[f].value = ""; });
        apply(false);
      } else {
        history.pushState(null, "", location.search + "#an-" + y);
      }
      var h = document.getElementById("an-" + y);
      h.tabIndex = -1;
      h.scrollIntoView({ block: "start" });
      h.focus({ preventScroll: true });
    });
  });
  window.addEventListener("popstate", function () { restore(); apply(false); });

  restore();
  form.hidden = false;
  top.hidden = false;
  apply(false);
})();
