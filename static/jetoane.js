// „Filtre active” pe paginile Directive, Regulamente și Proceduri (D-032): un buton pentru fiecare filtru, care îl scoate numai pe
// el, și „Șterge filtrele” de la două filtre în sus. Se încarcă înaintea scriptului paginii (ambele cu defer).
(function () {
  "use strict";
  var MAX = 48;  // din căutare se arată și se citesc primele 48 de caractere; la tipar, textul întreg

  function span(cls, text) {
    var s = document.createElement("span");
    s.className = cls;
    s.textContent = text;
    return s;
  }

  function short(text) {
    var chars = Array.from(text);
    return chars.length > MAX ? chars.slice(0, MAX).join("") + "…" : text;
  }

  // O apăsare pe un buton, o singură acțiune: după ea, alt buton, o legătură din listă sau căutarea ajunge sub cursor ori
  // primește focusul, iar al doilea clic al unui dublu-clic și Enter ținut apăsat le-ar activa și pe ele.
  var clicked = false, pressed = false;
  function onButton(e) { return !!(e.target.closest && e.target.closest(".reg-button")); }
  document.addEventListener("click", function (e) {
    if (e.detail < 2) clicked = onButton(e);
    else if (clicked) { e.preventDefault(); e.stopImmediatePropagation(); }
  }, true);
  document.addEventListener("mousedown", function (e) { if (e.detail > 1 && clicked) e.preventDefault(); }, true);  // nici focusul nu se mută
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Enter") return;
    if (!e.repeat) pressed = onButton(e);
    else if (pressed) e.preventDefault();
  }, true);

  // `top`: blocul [data-result-top]; `order`: câmpurile, în ordinea jetoanelor; `remove(câmp)`: golește câmpul și aplică;
  // `fallback()`: unde trece focusul când nu mai rămâne niciun jeton.
  window.stadiuJetoane = function (top, order, remove, fallback) {
    var group = top.querySelector("[data-active]"), clear = top.querySelector("[data-clear]"), shown = {};

    // Jetonul unui câmp rămâne același element cât timp filtrul e activ, ca focusul să nu se piardă la o redesenare.
    function button(field) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "reg-button reg-chip";
      b.setAttribute("data-chip", field);
      b.addEventListener("click", function () {
        remove(field);
        next(field).focus();
      });
      return b;
    }

    // Unde trece focusul după ce dispare jetonul `field`: primul de după el, altfel ultimul, altfel `fallback()`.
    function next(field) {
      var left = order.filter(function (f) { return shown[f]; });
      var after = left.filter(function (f) { return order.indexOf(f) > order.indexOf(field); });
      return left.length ? shown[after[0] || left[left.length - 1]] : fallback();
    }

    // `labels`: câmp → textul jetonului (numai filtrele active); `query`: textul căutat; `apart`: filtre active arătate
    // în afara jetoanelor (stadiul, pe pagina Directive, cât timp D-030 oferă „Orice stadiu”), numărate la „Șterge filtrele”.
    function draw(labels, query, apart) {
      var last = null, n = 0, active = document.activeElement;
      var held = active === clear ? "" : active && active.parentNode === group ? active.getAttribute("data-chip") : null;
      if (query) labels.q = "Căutare: „" + short(query) + "”";
      order.forEach(function (f) {
        var text = labels[f], b = shown[f];
        if (!text) {
          if (b) { b.remove(); delete shown[f]; }
          return;
        }
        n++;
        if (!b) {
          b = shown[f] = button(f);
          if (last) last.after(b); else group.querySelector(".reg-active-label").after(b);
        }
        var full = f === "q" ? "Căutare: „" + query + "”" : text;
        if (b.getAttribute("data-full") !== full) {
          b.setAttribute("data-full", full);
          b.setAttribute("aria-label", "Scoate filtrul " + text);
          var x = span("reg-chip-x", "×");
          x.setAttribute("aria-hidden", "true");
          b.replaceChildren(span("reg-chip-text", text), x);
        }
        last = b;
      });
      group.hidden = !n;
      clear.hidden = n + (apart || 0) < 2;
      // O căutare aplicată după pauza de tastare poate ascunde chiar butonul pe care a ajuns focusul între timp.
      if (held !== null && (held ? !shown[held] : clear.hidden)) next(held).focus();
    }

    return draw;
  };
})();
