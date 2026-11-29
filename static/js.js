// Încărcat în <head>, înainte ca pagina să fie desenată: paginile își stilizează părțile interactive
// sub .js, ca cititorii fără JavaScript să aibă toate panourile deschise, iar la ceilalți să nu clipească nimic.
// Tema urmează sistemul, dacă cititorul nu a ales una cu comutatorul din antet; alegerea se păstrează numai
// în acest browser (localStorage) și se aplică aici, înainte de desenare, ca pagina să nu clipească niciodată.
(function () {
  "use strict";
  var root = document.documentElement;
  root.classList.add("js");
  var KEY = "tema";
  try {
    var saved = localStorage.getItem(KEY);
    if (saved === "dark" || saved === "light") root.setAttribute("data-theme", saved);
  } catch (e) { /* stocare blocată: urmează sistemul */ }

  var system = window.matchMedia("(prefers-color-scheme: dark)");
  function isDark() {
    var t = root.getAttribute("data-theme");
    return t ? t === "dark" : system.matches;
  }

  // Previzualizările imaginilor de distribuit sunt pagini întregi în ramă, micșorate: fiecare ia lățimea ramei,
  // ca o ramă sub cei 324 px ai galeriei (un telefon de 320 px) să arate toată imaginea. Cardul de distribuit al
  // paginii de directivă sau de regulament se lărgește și el la coloana lui. Fără script, ramele își țin scara.
  document.addEventListener("DOMContentLoaded", function () {
    if (!window.ResizeObserver) return;
    Array.prototype.forEach.call(document.querySelectorAll(".g-frame"), function (frame) {
      var page = frame.querySelector("iframe");
      if (!page) return;
      if (frame.classList.contains("share-card")) frame.classList.add("is-fluid");
      new ResizeObserver(function () {
        page.style.setProperty("--s", (frame.clientWidth / page.width).toFixed(4));
      }).observe(frame);
    });
  });

  // Până la 860 px lățime, legăturile antetului sunt un rând derulat pe orizontală (style.css). O legătură care
  // primește focusul tastaturii cât e parțial ascunsă rămâne așa în Chromium, tăiată de marginea ecranului și
  // de săgeata rândului: o aducem întreagă. Fără script, orice legătură e accesibilă și rândul tot se derulează.
  document.addEventListener("DOMContentLoaded", function () {
    var nav = document.querySelector(".site-nav");
    if (!nav) return;
    nav.addEventListener("focusin", function (e) {
      var link = e.target;
      try { if (!link.matches("a:focus-visible")) return; } catch (err) { /* fără :focus-visible: orice focus */ }
      link.scrollIntoView({ block: "nearest", inline: "nearest" });
    });
  });

  document.addEventListener("DOMContentLoaded", function () {
    var button = document.getElementById("theme");
    if (!button) return;
    function sync() { button.setAttribute("aria-pressed", String(isDark())); }
    button.addEventListener("click", function () {
      var next = isDark() ? "light" : "dark";
      // Înapoi la tema sistemului când alegerea e aceeași, ca o schimbare ulterioară a sistemului să mai aibă efect.
      if ((next === "dark") === system.matches) {
        root.removeAttribute("data-theme");
        try { localStorage.removeItem(KEY); } catch (e) { /* nimic de uitat */ }
      } else {
        root.setAttribute("data-theme", next);
        try { localStorage.setItem(KEY, next); } catch (e) { /* numai această pagină */ }
      }
      sync();
    });
    // O schimbare a sistemului care face de prisos alegerea păstrată o șterge, cum ar face un clic.
    function onSystem() {
      if (root.getAttribute("data-theme") === (system.matches ? "dark" : "light")) {
        root.removeAttribute("data-theme");
        try { localStorage.removeItem(KEY); } catch (e) { /* nimic de uitat */ }
      }
      sync();
    }
    if (system.addEventListener) system.addEventListener("change", onSystem);
    else if (system.addListener) system.addListener(onSystem);  // Safari 13 și mai vechi
    sync();
  });
})();
