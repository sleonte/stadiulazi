// Căutarea și filtrele pentru lista tuturor procedurilor împotriva României (proceduri/).
// Fără script, lista se arată întreagă și formularul rămâne ascuns; Ctrl+F merge în continuare.
(function () {
  "use strict";
  var form = document.getElementById("finder");
  if (!form) return;
  var groups = Array.prototype.slice.call(document.querySelectorAll(".cases tbody[data-year]"));
  var rows = Array.prototype.slice.call(document.querySelectorAll(".cases tr[data-q]"));
  var empty = document.querySelector(".cases .no-results");
  var count = form.querySelector("[data-count]");
  var bar = document.querySelector(".finder-bar");
  var fields = ["q", "stadiu", "tip", "an", "dg"];
  var OPEN = { formal_notice: 1, reasoned_opinion: 1, referred: 1, fines: 1 };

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

  function apply(updateUrl) {
    var v = values(), shown = 0, filtered = fields.some(function (f) { return v[f]; });
    groups.forEach(function (tb) {
      var n = 0;
      tb.querySelectorAll("tr[data-q]").forEach(function (tr) {
        var ok = matches(tr, v);
        tr.hidden = !ok;
        if (ok) n++;
      });
      tb.hidden = n === 0;
      var note = tb.querySelector("[data-shown]");
      note.hidden = !filtered;
      note.textContent = filtered ? ", afișate: " + n : "";
      shown += n;
    });
    count.textContent = shown;
    empty.hidden = shown > 0;
    if (updateUrl) {
      // Păstrează vederea filtrată în adresă, ca să poată fi distribuită sau citată.
      var p = new URLSearchParams();
      fields.forEach(function (f) { if (v[f]) p.set(f, v[f]); });
      var qs = p.toString();
      history.replaceState(null, "", qs ? "?" + qs : location.pathname + location.hash);
    }
  }

  // Refă din adresă o vedere distribuită.
  var params = new URLSearchParams(location.search);
  fields.forEach(function (f) {
    var el = form.elements[f], val = params.get(f);
    if (!val) return;
    if (el.tagName === "SELECT") {
      var known = Array.prototype.some.call(el.options, function (o) { return o.value === val && !o.disabled; });
      if (!known) return;
    }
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
    setTimeout(function () { apply(true); form.elements.q.focus(); }, 0);
  });
  empty.querySelector("[data-reset]").addEventListener("click", function () { form.reset(); });

  // Un an din grafic: dacă filtrele îl ascund, întâi le șterge, ca saltul să ajungă la el.
  document.querySelectorAll(".years a.yr").forEach(function (a) {
    a.addEventListener("click", function () {
      var tb = document.querySelector('.cases tbody[data-year="' + a.getAttribute("href").slice(4) + '"]');
      if (tb && tb.hidden) {
        fields.forEach(function (f) { form.elements[f].value = ""; });
        apply(true);
      }
    });
  });

  // Rândul sticky cu capetele tabelului stă sub bara sticky a filtrelor.
  if (bar && "ResizeObserver" in window) {
    new ResizeObserver(function () {
      document.documentElement.style.setProperty("--finder-h", bar.offsetHeight + "px");
    }).observe(bar);
  }

  form.hidden = false;
  apply(false);
})();
