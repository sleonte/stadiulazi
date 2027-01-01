// Pagina directivei: apare butonul de copiere (js.js scalează cardul de distribuit); harta cu pătrate
// alege un stat, iar panoul alăturat arată doar acel stat. Fără script, toate panourile sunt pe pagină, România prima, și fiecare pătrat duce la panoul lui.
// Statul ales se păstrează în adresă (#stat-AT), ca o legătură să poată trimite la un singur stat.
(function () {
  "use strict";
  // Adresa pe care este cititorul, nu adresa site-ului din construire: corectă și la publicările de previzualizare.
  var copy = document.getElementById("copy-link"), status = document.getElementById("copy-status");
  if (copy && status && navigator.clipboard) {
    copy.hidden = false;
    copy.addEventListener("click", function () {
      function say(text) {
        copy.textContent = status.textContent = text;
        setTimeout(function () { copy.textContent = "Copiază legătura"; status.textContent = ""; }, 2500);
      }
      navigator.clipboard.writeText(location.origin + location.pathname).then(
        function () { say("Legătura a fost copiată"); },
        function () { say("Legătura nu s-a putut copia"); });
    });
  }

  var map = document.getElementById("dmap"), wrap = document.getElementById("panels");
  if (!map || !wrap) return;
  var panels = Array.prototype.slice.call(wrap.querySelectorAll(".spanel"));
  var tiles = Array.prototype.slice.call(map.querySelectorAll(".tile"));
  var byCode = {}; panels.forEach(function (p, i) { byCode[p.dataset.c] = i; });
  var phone = window.matchMedia("(max-width: 760px)");  // același prag ca foaia de stil (buletin.css)
  var reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var current = null, opener = null;
  document.documentElement.classList.add("has-picker");

  function name(i) { return panels[i].querySelector("h3").textContent; }
  function button(text, cls, onClick, label) {
    var b = document.createElement("button");
    b.type = "button"; b.className = "btn " + cls; b.textContent = text;
    if (label) b.setAttribute("aria-label", label);
    b.addEventListener("click", onClick);
    return b;
  }

  // Anterior / următor le parcurg pe cele 27 în ordinea panourilor (România prima, apoi după nume); pe telefoane, un buton de închidere,
  // pe rândul lui, prima comandă de după titlu (D-030).
  panels.forEach(function (p, i) {
    var nav = p.querySelector(".sp-nav");
    var prev = (i + panels.length - 1) % panels.length, next = (i + 1) % panels.length;
    nav.appendChild(button("← " + name(prev), "sp-prev", function () { show(panels[prev].dataset.c, true); }, "Statul anterior, " + name(prev)));
    nav.appendChild(button(name(next) + " →", "sp-next", function () { show(panels[next].dataset.c, true); }, "Statul următor, " + name(next)));
    var row = document.createElement("div");
    row.className = "sp-close-row";
    row.appendChild(button("Închide", "sp-close", function () { closeSheet(); }));
    nav.parentNode.insertBefore(row, nav);
    nav.hidden = false;
  });

  function show(code, focus) {
    if (!(code in byCode)) return;
    current = code;
    panels.forEach(function (p) { p.classList.toggle("is-shown", p.dataset.c === code); });
    tiles.forEach(function (t) { if (t.dataset.c === code) t.setAttribute("aria-current", "true"); else t.removeAttribute("aria-current"); });
    if (focus !== null) history.replaceState(null, "", "#stat-" + code);
    var panel = panels[byCode[code]];
    if (phone.matches) { if (focus) openSheet(); }
    else if (focus) {  // la încărcare (focus null), pagina rămâne sus: răspunsul e sub titlu (D-005)
      var top = panel.getBoundingClientRect().top;
      if (top < 0 || top > window.innerHeight * 0.6) panel.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
    }
    if (focus) panel.querySelector("h3").focus({ preventScroll: !phone.matches });
  }
  panels.forEach(function (p) { p.querySelector("h3").tabIndex = -1; });

  // ---- Telefon: panoul este o foaie pe toată înălțimea ----
  // Rândul cu „Închide” rămâne sus la derulare: salturile și focusul se opresc sub el.
  function reserve() {
    var row = wrap.querySelector(".spanel.is-shown .sp-close-row");
    wrap.style.scrollPaddingTop = row && wrap.classList.contains("is-sheet") ? row.offsetHeight + 8 + "px" : "";
  }
  window.addEventListener("resize", reserve);
  function openSheet() {
    if (wrap.classList.contains("is-sheet")) { reserve(); wrap.scrollTop = 0; return; }
    wrap.classList.add("is-sheet");
    document.body.classList.add("has-sheet");
    wrap.setAttribute("role", "dialog"); wrap.setAttribute("aria-modal", "true");
    wrap.setAttribute("aria-label", "Stat selectat");
    reserve();
    wrap.scrollTop = 0;
    setInert(true);
  }
  // Tot ce e în afara foii este inert cât ea e deschisă, ca focusul să nu poată rătăci sub ea.
  function setInert(on) {
    for (var el = wrap; el && el !== document.body; el = el.parentElement) {
      Array.prototype.forEach.call(el.parentElement.children, function (sib) {
        if (sib !== el && sib.tagName !== "SCRIPT") { if (on) sib.setAttribute("inert", ""); else sib.removeAttribute("inert"); }
      });
    }
  }
  function closeSheet(refocus) {
    if (!wrap.classList.contains("is-sheet")) return;
    wrap.classList.remove("is-sheet");
    reserve();
    document.body.classList.remove("has-sheet");
    wrap.removeAttribute("role"); wrap.removeAttribute("aria-modal"); wrap.removeAttribute("aria-label");
    setInert(false);
    var t = opener || tiles.filter(function (x) { return x.dataset.c === current; })[0];
    opener = null;
    if (t && refocus !== false) t.focus();
  }
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeSheet(); });
  function onPhone(e) { if (!e.matches) closeSheet(); }
  if (phone.addEventListener) phone.addEventListener("change", onPhone);
  else if (phone.addListener) phone.addListener(onPhone);  // Safari 13 și mai vechi

  map.addEventListener("click", function (e) {
    var t = e.target.closest(".tile"); if (!t) return;
    if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;  // filă nouă: a browserului
    e.preventDefault();
    opener = t;
    show(t.dataset.c, phone.matches || e.detail === 0);
  });

  // ---- Legenda stadiilor: estompează fiecare stat din afara stadiului ----
  var key = document.getElementById("stage-key"), keyStage = null;
  // Fără script, legenda e text; cu script, fiecare rând devine un buton care estompează celelalte stadii.
  Array.prototype.forEach.call(key.querySelectorAll("span.k[data-stage]"), function (k) {
    var b = document.createElement("button");
    b.type = "button"; b.dataset.stage = k.dataset.stage; b.setAttribute("aria-pressed", "false");
    while (k.firstChild) b.appendChild(k.firstChild);
    k.parentNode.replaceChild(b, k);
  });
  key.addEventListener("click", function (e) {
    var b = e.target.closest("button[data-stage]"); if (!b) return;
    keyStage = keyStage === b.dataset.stage ? null : b.dataset.stage;
    Array.prototype.forEach.call(key.querySelectorAll("button"), function (x) { x.setAttribute("aria-pressed", String(x.dataset.stage === keyStage)); });
    tiles.forEach(function (t) { t.classList.toggle("dim", !!keyStage && t.dataset.stage !== keyStage); });
  });

  // ---- Legături spre sertare închise: definiția unui stadiu, actele notificate ale unui stat, tabelul pe state ----
  // click: true când cititorul a ales legătura în pagină (atunci panoul statului se arată și primește focusul);
  // la încărcarea unei adrese cu fragment, derularea o face browserul.
  function reveal(el) {
    if (phone.matches) openSheet();
    var det = el.closest("details"); if (det) det.open = true;
    el.scrollIntoView({ block: "start" });
  }
  function follow(hash, click) {
    var m = /^#(stat|masuri)-([A-Z]{2})$/.exec(hash);
    if (m) {
      show(m[2], m[1] === "stat" && click ? true : false);
      if (m[1] === "masuri") {
        var d = document.getElementById("masuri-" + m[2]);
        if (d) { reveal(d); history.replaceState(null, "", hash); if (click) d.querySelector("summary").focus({ preventScroll: true }); }
      }
      return true;
    }
    if (hash === "#acte-mo") {  // stă în panoul României, ascuns când e ales alt stat
      var a = document.getElementById("acte-mo");
      if (a) {
        show("RO", false); reveal(a); history.replaceState(null, "", hash);
        if (click) { var h = a.querySelector("h4") || a; h.tabIndex = -1; h.focus({ preventScroll: true }); }
      }
      return true;
    }
    if (hash === "#tabel-state") {
      var t = document.getElementById("tabel-state");
      if (!t) return false;
      t.open = true;
      if (!click) return false;  // la încărcare, saltul îl face browserul
      closeSheet(false);
      history.pushState(null, "", hash);
      t.scrollIntoView({ block: "start" });
      t.querySelector("summary").focus({ preventScroll: true });
      return true;
    }
    if (/^#stadiu-[a-z_]+$/.test(hash)) {
      var el = document.querySelector(hash);
      if (el) { var det = el.closest("details"); if (det) det.open = true; el.scrollIntoView({ block: "start" }); }
      return true;
    }
    return false;
  }
  document.addEventListener("click", function (e) {
    var a = e.target.closest('a[href^="#"]'); if (!a || map.contains(a)) return;
    if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    var href = a.getAttribute("href");
    if (/^#stadiu-/.test(href)) closeSheet(false);
    if (follow(href, true)) {
      if (wrap.classList.contains("is-sheet")) opener = a;  // la închiderea foii, focusul revine la legătură
      e.preventDefault();
      if (/^#stadiu-/.test(href)) {
        history.pushState(null, "", href);
        var el = document.querySelector(href); if (el) { el.tabIndex = -1; el.focus({ preventScroll: true }); }
      }
    }
  });
  window.addEventListener("hashchange", function () { follow(location.hash); });

  // ---- Pornire: statul din adresă, altfel România ----
  if (!follow(location.hash)) show("RO", null);
})();
