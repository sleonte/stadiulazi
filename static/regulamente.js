// Căutarea și filtrul de colecție de pe pagina Regulamente.
// Fără script, cele trei colecții se arată întregi și formularul rămâne ascuns; Ctrl+F merge în continuare.
// Un regulament poate fi în mai multe colecții: numărul de rezultate numără codurile CELEX, nu rândurile.
(function () {
  "use strict";
  var form = document.getElementById("regfinder");
  if (!form) return;
  var groups = Array.prototype.slice.call(document.querySelectorAll(".reg-group[data-group]"));
  var rows = Array.prototype.slice.call(document.querySelectorAll(".reg-group .ledger-row[data-q]"));
  var top = document.querySelector("[data-result-top]");
  var count = top.querySelector("[data-count]");
  var active = top.querySelector("[data-active]");
  var empty = document.querySelector("[data-empty]");
  var allBtn = empty.querySelector("[data-all]");
  var fields = ["q", "colectie"];
  // „Doar actele care te privesc direct” (D-015): rândurile cu data-direct="da", clasificate cu acordul recenzenților.
  var direct = form.elements.direct;
  var undirect = empty.querySelector("[data-undirect]");

  // Aceeași normalizare ca la construire: litere mici, fără diacritice.
  function fold(s) {
    return s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
  }

  function values() {
    return { q: form.elements.q.value.trim(), colectie: form.elements.colectie.value, direct: direct.checked };
  }

  function describe(v) {
    var parts = [];
    if (v.q) parts.push("Căutare: „" + v.q + "”");
    if (v.colectie) {
      var el = form.elements.colectie;
      parts.push("Colecția: " + el.options[el.selectedIndex].text.replace(/ \(\d+\)$/, ""));
    }
    if (v.direct) parts.push("Te privesc direct");
    return parts.join(" · ");
  }

  function apply(updateUrl) {
    var v = values();
    var words = fold(v.q).split(/\s+/).filter(Boolean);
    var seen = {}, hits = {};
    groups.forEach(function (g) {
      var inGroup = !v.colectie || g.dataset.group === v.colectie;
      var shown = 0;
      g.querySelectorAll(".ledger-row[data-q]").forEach(function (li) {
        var hit = (!v.direct || li.dataset.direct === "da") &&
          words.every(function (w) { return li.dataset.q.indexOf(w) >= 0; });
        if (hit) hits[g.dataset.group] = (hits[g.dataset.group] || 0) + 1;
        var ok = inGroup && hit;
        li.hidden = !ok;
        if (ok) { shown++; seen[li.dataset.celex] = true; }
      });
      // O colecție fără niciun rând potrivit dispare cu totul când se caută ceva sau filtrul „Te privesc direct” e activ;
      // altfel rămâne, cu textul ei.
      var narrowed = words.length > 0 || v.direct;
      g.hidden = !inGroup || (narrowed && shown === 0);
      // La o căutare sau un filtru, titlul colecției spune câte dintre ale ei se văd, nu doar totalul colecției.
      var gn = g.querySelector(".reg-group-n");
      if (gn) gn.textContent = narrowed ? "(" + shown + " din " + gn.getAttribute("data-total") + ")" : "(" + gn.getAttribute("data-total") + ")";
    });
    // Numerele din opțiunile „Colecția” urmează căutarea și filtrul „Te privesc direct”: fiecare spune câte rânduri
    // ar rămâne alegând acea colecție, nu totalul ei din ediție.
    Array.prototype.forEach.call(form.elements.colectie.options, function (opt) {
      if (opt.value) opt.textContent = opt.textContent.replace(/ \(\d+\)$/, "") + " (" + (hits[opt.value] || 0) + ")";
    });
    var n = Object.keys(seen).length;
    count.textContent = n;
    var text = describe(v);
    active.textContent = text ? "Filtre active: " + text : "";
    active.hidden = !text;
    empty.hidden = n > 0;
    empty.querySelector("strong[data-empty-search]").hidden = v.direct || !words.length;
    // Unde am căutat se spune la orice căutare fără rezultat, cu sau fără filtrul „Te privesc direct” (ca pe Registru).
    empty.querySelector("[data-empty-where]").hidden = !words.length;
    empty.querySelector("[data-empty-group]").hidden = v.direct || words.length > 0;
    empty.querySelector("[data-empty-direct]").hidden = !v.direct;
    undirect.hidden = !v.direct;
    allBtn.hidden = !v.colectie;
    if (updateUrl) {
      var p = new URLSearchParams();
      fields.forEach(function (f) { if (v[f]) p.set(f, v[f]); });
      if (v.direct) p.set("direct", "1");
      var qs = p.toString();
      // Fișa deschisă din această intrare rămâne: dacă rândul ei se vede încă, revenirea prin istoric îl găsește.
      var keep = opened();
      history.replaceState(keep ? { opened: keep } : null, "", qs ? "?" + qs : location.pathname);
    }
  }

  function clear() {
    form.reset();
    setTimeout(function () { apply(true); form.elements.q.focus(); }, 0);
  }

  // Refă din adresă o vedere distribuită; o valoare necunoscută se ignoră.
  function restore() {
    var params = new URLSearchParams(location.search);
    form.elements.q.value = params.get("q") || "";
    var c = params.get("colectie") || "";
    var sel = form.elements.colectie;
    sel.value = c && sel.querySelector('option[value="' + CSS.escape(c) + '"]') ? c : "";
    direct.checked = params.get("direct") === "1";
  }

  var timer;
  form.elements.q.addEventListener("input", function () {
    clearTimeout(timer);
    timer = setTimeout(function () { apply(true); }, 120);
  });
  form.elements.colectie.addEventListener("change", function () { apply(true); });
  direct.addEventListener("change", function () { apply(true); });
  // Scoate numai filtrul nou; căutarea și colecția rămân.
  undirect.addEventListener("click", function () { direct.checked = false; apply(true); direct.focus(); });
  form.addEventListener("submit", function (e) { e.preventDefault(); apply(true); });
  top.querySelector("[data-clear]").addEventListener("click", clear);
  empty.querySelector("[data-reset]").addEventListener("click", clear);
  // Fără rezultat într-o colecție: aceeași căutare în toate, fără a șterge termenul.
  allBtn.addEventListener("click", function () { form.elements.colectie.value = ""; apply(true); form.elements.colectie.focus(); });
  window.addEventListener("pageshow", function (e) { if (e.persisted) { restore(); apply(false); var o = opened(); if (o) focusRow(o.celex, o.group); } });
  window.addEventListener("popstate", function () { restore(); apply(false); });

  // Revenit la listă din fișa unui regulament: prin „Înapoi la regulamente” (fragmentul „#inapoi”, pus de js.js) sau
  // prin butonul Înapoi al browserului. Focusul trece pe legătura spre fișa de unde vine cititorul, dacă se vede, ca
  // tastatura să nu reia pagina de la început. O reîncărcare sau o venire din antet nu mută cititorul.
  // Fișa deschisă stă în starea intrării din istoric a listei din care a fost deschisă (history.state), deci fiecare
  // intrare își știe propria fișă. Colecția trece spre fișă în fragmentul legăturii („#din-termene”), fără sessionStorage
  // sau altă stocare web (numai în istoricul filei); fișa o păstrează în propria intrare din istoric și o pune în
  // fragmentul legăturii „Înapoi” („#inapoi-termene”), fiindcă acea legătură face o intrare nouă.
  // Starea rămâne cât timp cititorul circulă între listă și fișă (Înapoi, Înainte, iar Înapoi); se șterge când pleacă
  // din listă prin altă legătură (de ex. Metodologie din antet), ca o revenire de acolo să nu mute focusul.
  function opened() {
    var st = history.state, o = st && st.opened;
    return o && typeof o.celex === "string" ? o : null;
  }
  function focusRow(celex, group) {
    var sel = '.ledger-row[data-celex="' + CSS.escape(celex) + '"]:not([hidden])';
    // Un regulament poate fi în mai multe colecții: întâi rândul din colecția din care a fost deschisă fișa.
    var li = (group && document.querySelector('.reg-group[data-group="' + CSS.escape(group) + '"]:not([hidden]) ' + sel)) ||
      document.querySelector(".reg-group:not([hidden]) " + sel);
    var a = li && li.querySelector(".ledger-name a");
    if (a) a.focus();
  }
  function focusOrigin() {
    var last = opened();
    var h = /^#inapoi(?:-([a-z]+))?$/.exec(location.hash);
    if (h) {
      history.replaceState(null, "", location.pathname + location.search);
      var from = document.referrer ? new URL(document.referrer) : null;
      var m = from && from.origin === location.origin && /\/regulament\/([0-9A-Z()]+)\/?$/.exec(from.pathname);
      if (m) focusRow(m[1], h[1] || null);
      return;
    }
    // Butonul Înapoi al browserului, când pagina se încarcă din nou din istoric (fără copia păstrată în memorie).
    var nav = performance.getEntriesByType && performance.getEntriesByType("navigation")[0];
    if (last && nav && nav.type === "back_forward") focusRow(last.celex, last.group);
  }

  // La deschiderea unei fișe: fișa și colecția ei, în starea acestei intrări din istoric, iar colecția și în fragmentul
  // adresei fișei (fără date personale; fișa scoate fragmentul din adresă imediat).
  document.addEventListener("click", function (e) {
    // Numai un clic simplu: cu o tastă modificatoare legătura se deschide în altă filă, iar lista rămâne pe loc.
    if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || !e.target.closest) return;
    var a = e.target.closest(".reg-group .ledger-name a");
    if (!a) {
      var other = e.target.closest("a[href]");
      if (other && opened()) { try { history.replaceState(null, "", location.href); } catch (e0) { /* istoric indisponibil */ } }
      return;
    }
    var o = { celex: a.closest(".ledger-row").dataset.celex, group: a.closest(".reg-group").dataset.group };
    try { history.replaceState({ opened: o }, "", location.href); } catch (e1) { /* istoric indisponibil */ }
    // Navigarea pleacă spre o adresă construită separat, ca legătura din listă să rămână curată (o navigare oprită
    // cu Esc sau o listă restaurată din bfcache nu lasă „#din-…” pe ea pentru „Copiază adresa legăturii”).
    if (/^[a-z]+$/.test(o.group)) {
      var url = new URL(a.href);
      url.hash = "din-" + o.group;
      e.preventDefault();
      location.assign(url.href);
    }
  });

  restore();
  form.hidden = false;
  top.hidden = false;
  apply(false);
  try { focusOrigin(); } catch (e) { /* adresă de proveniență ilizibilă: focusul rămâne la începutul paginii */ }
})();
