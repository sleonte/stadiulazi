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
  var fields = ["q", "stadiu", "an", "tip", "dg", "art260_3"];
  var labels = { stadiu: "Stadiu", an: "Anul primei decizii", tip: "Tip de procedură", dg: "Departamentul Comisiei" };
  // Caseta D-023: procedurile marcate cu art. 260 alin. (3); în adresă, art260_3=da.
  var mark = form.elements.art260_3;
  var MARK_LABEL = "Doar procedurile marcate cu art. 260 alin. (3)";
  var emptyPlain = empty.querySelector("[data-empty-plain]");
  var emptyMark = empty.querySelector("[data-empty-art260]");
  var markOff = empty.querySelector("[data-art260-off]");
  var CASE = /^#(card-)?infr-(\d{4})-(\d{4})$/;
  var OPEN = { formal_notice: 1, reasoned_opinion: 1, referred: 1, fines: 1 };

  // Aceeași normalizare ca la construire: litere mici, fără diacritice (ș, ş și s se potrivesc toate).
  function fold(s) {
    return s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
  }

  // Filtrele pe care procedura nu le trece; `words` sunt cuvintele căutate, normalizate o singură dată.
  function misses(d, v, words) {
    var out = [];
    if (!words.every(function (w) { return d.q.indexOf(w) >= 0; })) out.push("q");
    if (v.stadiu === "open" ? !OPEN[d.stage] : v.stadiu && d.stage !== v.stadiu) out.push("stadiu");
    if (v.tip && d.kind !== v.tip) out.push("tip");
    if (v.an && d.year !== v.an) out.push("an");
    if (v.dg && d.dg !== v.dg) out.push("dg");
    if (v.art260_3 && d.art260 !== "da") out.push("art260_3");
    return out;
  }

  // Numerele din opțiunile „Stadiu”, „Tip de procedură” și „Departamentul Comisiei” urmează celelalte filtre active:
  // fiecare spune câte proceduri ar rămâne alegând acea opțiune. O opțiune cu zero se dezactivează, afară de cea
  // aleasă (rămâne de citit în listă, cu zero rezultate).
  var counted = { stadiu: "stage", tip: "kind", dg: "dg" };
  function updateCounts(counts) {
    Object.keys(counted).forEach(function (f) {
      Array.prototype.forEach.call(form.elements[f].options, function (opt) {
        if (!opt.value) return;
        var n = counts[f][opt.value] || 0;
        opt.textContent = opt.textContent.replace(/ \(\d+\)$/, "") + " (" + n + ")";
        opt.disabled = n === 0 && !opt.selected;
      });
    });
  }

  function values() {
    var v = {};
    fields.forEach(function (f) { v[f] = f === "art260_3" ? (mark.checked ? "da" : "") : form.elements[f].value.trim(); });
    return v;
  }

  function describe(v) {
    var parts = [];
    if (v.q) parts.push("Căutare: „" + v.q + "”");
    Object.keys(labels).forEach(function (f) {
      if (!v[f]) return;
      var el = form.elements[f];
      // Fără numărul din opțiune: numărul curent se citește o singură dată, în rezumatul de deasupra.
      parts.push(labels[f] + ": " + el.options[el.selectedIndex].text.replace(/ \(\d+\)$/, ""));
    });
    if (v.art260_3) parts.push(MARK_LABEL);
    return parts.join(" · ");
  }

  function apply(updateUrl) {
    var v = values(), shown = 0, filtered = fields.some(function (f) { return v[f]; });
    var words = fold(v.q).split(/\s+/).filter(Boolean), counts = { stadiu: {}, tip: {}, dg: {} };
    groups.forEach(function (sec) {
      var n = 0;
      sec.querySelectorAll("li[data-q]").forEach(function (li) {
        var d = li.dataset, miss = misses(d, v, words), ok = !miss.length;
        // Un rând intră în numerele unui filtru când trece toate celelalte filtre.
        Object.keys(counted).forEach(function (f) {
          if (miss.length > 1 || (miss.length && miss[0] !== f)) return;
          var key = d[counted[f]], c = counts[f];
          c[key] = (c[key] || 0) + 1;
          if (f === "stadiu" && OPEN[key]) c.open = (c.open || 0) + 1;
        });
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
    updateCounts(counts);
    var text = describe(v);
    active.textContent = text ? "Filtre active: " + text : "";
    active.hidden = !text;
    empty.hidden = shown > 0;
    emptyPlain.hidden = !!v.art260_3;
    emptyMark.hidden = markOff.hidden = !v.art260_3;
    if (updateUrl) {
      clearNote();
      // Păstrează vederea filtrată în adresă, ca să poată fi distribuită sau citată.
      var p = new URLSearchParams();
      fields.forEach(function (f) { if (v[f]) p.set(f, v[f]); });
      var qs = p.toString();
      // Legătura permanentă a unei proceduri nu se păstrează lângă filtre noi: ele hotărăsc ce se vede.
      history.replaceState(null, "", qs ? "?" + qs : location.pathname + (CASE.test(location.hash) ? "" : location.hash));
    }
  }

  // Legătura permanentă a unei proceduri (D-024), de ex. #infr-2024-4004, sau a cardului ei, #card-infr-2024-4004:
  // deschide rândul. Filtrele se păstrează dacă rândul trece de ele; altfel se golesc, cu o notă deasupra rândului. O
  // procedură care nu e în ediție primește o notă deasupra listei.
  var note = document.querySelector("[data-case-note]"), list = document.querySelector(".cases-list");
  function clearNote() { note.hidden = true; note.textContent = ""; }
  function openCase() {
    clearNote();
    var m = CASE.exec(location.hash);
    if (!m) return;
    var row = document.getElementById("infr-" + m[2] + "-" + m[3]), target = note, message;
    if (!row) {
      var number = "INFR(" + m[2] + ")" + m[3], a = document.createElement("a");
      a.href = "https://ec.europa.eu/implementing-eu-law/search-infringement-decisions/index.html?langCode=RO&version=v1&typeOfSearch=byCase&refId=" + number;
      a.textContent = "Caută în registrul Comisiei";
      list.before(note);
      message = ["Procedura " + number + " nu figurează în această ediție. ", a];
    } else {
      if (row.closest("li").hidden) {
        fields.forEach(function (f) { if (f === "art260_3") mark.checked = false; else form.elements[f].value = ""; });
        history.replaceState(null, "", location.pathname + location.hash);
        apply(false);
        row.before(note);
        message = ["Filtrele au fost șterse pentru a afișa procedura din legătură."];
      }
      row.open = true;
      target = m[1] && document.getElementById(location.hash.slice(1)) || row.querySelector("summary");
    }
    // Zona de anunț se arată întâi goală, iar focusul vine după saltul browserului la fragment, care altfel l-ar lua înapoi.
    if (message) note.hidden = false;
    setTimeout(function () {
      if (message) note.append.apply(note, message);
      (message && !m[1] ? note : target).scrollIntoView({ block: "start" });
      target.focus({ preventScroll: true });
    }, 0);
  }

  function clear() {
    form.reset();
    setTimeout(function () { apply(true); form.elements.q.focus(); }, 0);
  }

  // Refă din adresă o vedere distribuită; o valoare necunoscută se ignoră. O opțiune dezactivată (zero proceduri sub
  // filtrele de dinainte) este cunoscută: adresa o păstrează, iar numerele se refac după ea.
  function restore() {
    var params = new URLSearchParams(location.search);
    fields.forEach(function (f) {
      var el = form.elements[f], val = params.get(f);
      if (f === "art260_3") { el.checked = val === "da"; return; }
      if (!val) { el.value = ""; return; }
      if (el.tagName === "SELECT") {
        var known = Array.prototype.some.call(el.options, function (o) { return o.value === val; });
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
    if (e.target.tagName === "SELECT" || e.target === mark) apply(true);
  });
  form.addEventListener("submit", function (e) { e.preventDefault(); apply(true); });
  top.querySelector("[data-clear]").addEventListener("click", clear);
  empty.querySelector("[data-reset]").addEventListener("click", clear);
  markOff.addEventListener("click", function () { mark.checked = false; apply(true); mark.focus(); });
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
      clearNote();
      if (sec.hidden) {
        history.pushState(null, "", location.pathname + "#an-" + y);
        fields.forEach(function (f) { if (f === "art260_3") mark.checked = false; else form.elements[f].value = ""; });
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
  // Și saltul la altă procedură din pagină trece pe aici: navigarea la un fragment dă popstate.
  window.addEventListener("popstate", function () { restore(); apply(false); openCase(); });

  restore();
  form.hidden = false;
  top.hidden = false;
  apply(false);
  if (document.readyState === "complete") openCase(); else window.addEventListener("load", openCase);
})();
