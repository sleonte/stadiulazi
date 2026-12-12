// Încărcat cu defer: rulează după ce documentul e citit, fără să oprească desenarea. Ce trebuie făcut înainte de
// desenare (clasa .js, sub care paginile își stilizează părțile interactive, și tema aleasă de cititor) face scriptul
// inline din <head> (templates/_tema.js), ca nimic să nu clipească. Tema urmează sistemul, dacă cititorul nu a ales
// Luminos sau Întunecat în antet; alegerea se păstrează numai în acest browser (localStorage, cheia „tema”).
(function () {
  "use strict";
  var root = document.documentElement;
  var KEY = "tema";
  var canPersist = false;
  try {
    localStorage.getItem(KEY);
    canPersist = true;
  } catch (e) { /* stocare blocată: urmează sistemul */ }

  // Culoarea barei browserului urmează tema aleasă; fără alegere, fiecare meta își păstrează schema din media.
  function updateThemeColor() {
    var chosen = root.getAttribute("data-theme");
    Array.prototype.forEach.call(document.querySelectorAll('meta[name="theme-color"]'), function (meta) {
      var scheme = chosen || ((meta.getAttribute("media") || "").indexOf("dark") !== -1 ? "dark" : "light");
      meta.content = scheme === "dark" ? "#211a17" : "#f7f2e8";
    });
  }


  // Titlurile spre care duc legăturile interne primesc focusul, cu contur, ca cititorul de la tastatură să vadă unde a
  // ajuns (buletin.css). După un clic cu mouse-ul sau o atingere, conturul nu își are rostul: data-clic pe <html> îl
  // ascunde până la prima tastă apăsată (Safari arată conturul la orice salt spre un fragment, deci :focus-visible
  // singur nu ajunge). O pagină deschisă direct la un fragment pornește tot cu data-clic (scriptul din <head>,
  // templates/_tema.js): nu știm dacă saltul a venit de la tastatură, iar starea nu trece între pagini, fiindcă
  // site-ul nu ține în browser nimic în afară de temă.
  document.addEventListener("pointerdown", function () { root.setAttribute("data-clic", ""); }, true);
  document.addEventListener("keydown", function () { root.removeAttribute("data-clic"); }, true);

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

  // Meniul „Resurse” din antet (un <details>): se închide la Escape (cu focusul înapoi pe titlul lui, dacă focusul era
  // în meniu), când focusul iese din el și la un clic în afara lui. Fără script, se deschide și se închide numai din titlu.
  document.addEventListener("DOMContentLoaded", function () {
    var menu = document.querySelector(".masthead details.resources");
    if (!menu) return;
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape" || !menu.open || e.defaultPrevented) return;
      var inside = menu.contains(document.activeElement);
      menu.open = false;
      if (inside) { e.preventDefault(); menu.querySelector("summary").focus(); }
    });
    menu.addEventListener("focusout", function (e) {
      if (e.relatedTarget && !menu.contains(e.relatedTarget)) menu.open = false;
    });
    document.addEventListener("click", function (e) { if (menu.open && !menu.contains(e.target)) menu.open = false; });
  });

  // Un singur panou deschis în antet: deschiderea meniului Resurse îl închide pe al temei și invers.
  document.addEventListener("DOMContentLoaded", function () {
    var panels = document.querySelectorAll(".masthead details");
    Array.prototype.forEach.call(panels, function (d) {
      d.addEventListener("toggle", function () {
        if (!d.open) return;
        Array.prototype.forEach.call(panels, function (o) { if (o !== d) o.open = false; });
      });
    });
  });

  // Selectorul de temă din antet (D-001): un <details> cu butonul-icoană și panoul Sistem / Luminos / Întunecat.
  // „Sistem” șterge alegerea păstrată, ca tema să urmeze din nou dispozitivul. Fără stocare, alegerea ține cât pagina,
  // iar panoul o spune. Fără script, butoanele radio schimbă culorile tot din CSS (:has), numai pentru pagina deschisă.
  // Panoul se închide la Escape (cu focusul înapoi pe buton), când focusul iese din el și la un clic în afara lui
  // (focusul rămâne unde l-a dus clicul).
  document.addEventListener("DOMContentLoaded", function () {
    var picker = document.querySelector("[data-theme-picker]");
    if (!picker) return;
    var trigger = picker.querySelector("summary");
    if (canPersist) picker.setAttribute("data-theme-persistence", "");
    var current = root.getAttribute("data-theme") || "system";
    Array.prototype.forEach.call(picker.querySelectorAll('input[name="tema"]'), function (r) {
      r.checked = r.value === current;
      r.addEventListener("change", function () {
        if (!r.checked) return;
        if (r.value === "light" || r.value === "dark") root.setAttribute("data-theme", r.value);
        else root.removeAttribute("data-theme");
        updateThemeColor();
        try {
          if (r.value === "system") localStorage.removeItem(KEY);
          else localStorage.setItem(KEY, r.value);
          picker.setAttribute("data-theme-persistence", "");
        } catch (e) {
          picker.removeAttribute("data-theme-persistence");
        }
      });
    });
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape" || !picker.open || e.defaultPrevented) return;
      var inside = picker.contains(document.activeElement);
      picker.open = false;
      if (inside) { e.preventDefault(); trigger.focus(); }
    });
    picker.addEventListener("focusout", function (e) {
      if (e.relatedTarget && !picker.contains(e.relatedTarget)) picker.open = false;
    });
    document.addEventListener("click", function (e) {
      if (picker.open && !picker.contains(e.target)) picker.open = false;
    });
  });
  // „Înapoi la …” de pe o fișă: când cititorul a venit chiar din lista la care duce legătura, se întoarce la ea cu
  // căutarea și filtrele pe care le avea (SPECIFICAȚIE: starea se păstrează la revenirea din fișă). Fragmentul
  // „#inapoi” spune listei că revenirea vine de aici (lista Regulamentelor mută atunci focusul pe rândul fișei).
  // Fișa unui regulament își ține în propria intrare din istoric (history.state, nu în stocarea web) colecția din care
  // a fost deschisă, pusă de regulamente.js la clic în fragmentul adresei („#din-<colecție>”), ca o revenire ulterioară
  // să ducă tot la acel rând. Fragmentul iese din adresă aici, înainte de DOMContentLoaded, ca să nu ajungă într-o
  // adresă copiată sau distribuită.
  var din = null;
  try {
    var m = /\/regulament\/([0-9A-Z()]+)\/?$/.exec(location.pathname), h = /^#din-([a-z]+)$/.exec(location.hash);
    din = history.state && history.state.din;
    if (m && h) {
      din = din || h[1];
      history.replaceState({ din: din }, "", location.pathname + location.search);
    }
  } catch (e0) { /* istoric indisponibil */ }
  document.addEventListener("DOMContentLoaded", function () {
    var back = document.querySelector("a.back-link");
    if (!back || !document.referrer) return;
    try {
      var from = new URL(document.referrer), to = new URL(back.href);
      if (from.origin !== to.origin || from.pathname !== to.pathname) return;
      back.href = from.pathname + from.search + "#inapoi" + (din && /^[a-z]+$/.test(din) ? "-" + din : "");
    } catch (e) { /* adresă de proveniență ilizibilă: legătura rămâne cum este */ }
  });

  // Starea actualizării din antet (D-014): CSS-ul ascunde banda sub .js până când static/stare.js o completează.
  // Dacă stare.js nu s-a încărcat sau a eșuat, banda își arată programul static.
  window.addEventListener("load", function () {
    var band = document.querySelector("[data-update-status]");
    if (band && !band.hasAttribute("data-done")) band.classList.add("is-shown");
  });
})();
