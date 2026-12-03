// Prima pagină: regrupează și filtrează pătratele exploratorului, deschide cardul directivei și completează
// panoul statului de lângă harta cu pătrate. Tot ce îi trebuie este în blobul JSON
// `#directive-data` (o înregistrare pe directivă, în ordinea registrului); nu extrage niciodată date din pagină.
// Fără script, pagina este gruparea implicită, fiecare pătrat o legătură, iar legăturile benzii sar la rânduri.
(function () {
  "use strict";
  var blob = document.getElementById("directive-data");
  var rowsEl = document.getElementById("rows");
  if (!blob || !rowsEl) return;
  var DATA = JSON.parse(blob.textContent);
  var TODAY = DATA.retrieved;
  var STAGES = [
    { k: "N", slug: "not_due", label: "Termen neîmplinit", sev: 0 },
    { k: "D", slug: "due_no_action", label: "Fără procedură CE deschisă", sev: 0 },
    { k: "C", slug: "case_closed", label: "Clasarea cauzei", sev: 0 },
    { k: "F", slug: "formal_notice", label: "Punere în întârziere", sev: 1 },
    { k: "R", slug: "reasoned_opinion", label: "Aviz motivat", sev: 2 },
    { k: "J", slug: "referred", label: "Sesizarea Curții de Justiție", sev: 3 },
    { k: "P", slug: "fines", label: "Procedură de sancționare (art. 260 alin. (2) TFUE)", sev: 4 }
  ];
  var ST = {}, BY_SLUG = {};
  STAGES.forEach(function (s) { ST[s.k] = s; BY_SLUG[s.slug] = s; });
  var KINDS = { n: "necomunicare", c: "transpunere neconformă", b: "aplicare greșită", o: "aplicare greșită a dreptului UE" };
  var MONTHS = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie"];
  var COUNTRIES = DATA.countries; // [cod, nume], România prima, apoi în ordinea protocolară
  var CIDX = {}; COUNTRIES.forEach(function (c, i) { CIDX[c[0]] = i; });
  var TILES = DATA.tiles;         // cod -> [coloană, rând] pe harta cu pătrate
  // Cele trei zone ale benzii: un clic selectează toate stadiile de sub ele.
  var ZONES = {
    future: { label: "Termen în viitor", stages: ["not_due"] },
    none: { label: "Fără procedură deschisă", stages: ["due_no_action", "case_closed"] },
    open: { label: "Cu procedură deschisă", stages: ["formal_notice", "reasoned_opinion", "referred", "fines"] }
  };
  var CMP_LABEL = { ahead: "Înaintea celor mai multe state", same: "La fel ca cele mai multe state", behind: "În urma celor mai multe state" };
  // Rândurile Termen: "Până în 2009", "2010–2017", câte un rând pe an, apoi un singur interval pentru coada rară.
  // Aceeași regulă ca build.termen_rows, cu aceleași constante.
  var TERMEN_CUTS = [2009, 2017], TERMEN_TAIL_MIN = 5;
  var WIN_END_YEAR = +TODAY.slice(0, 4) + 5;

  // ---- Funcții ajutătoare pentru textul românesc (aceleași reguli ca la construire) ----
  function cate(n, sg, pl) { if (n === 1) return "1 " + sg; return (n === 0 || (n % 100 > 0 && n % 100 < 20)) ? n + " " + pl : n + " de " + pl; }
  function zile(n) { return cate(n, "zi", "zile"); }
  function relative(days) { if (days === 0) return "azi"; return days > 0 ? "acum " + zile(days) : "peste " + zile(-days); }
  function dateRo(iso) { var p = iso.split("-"); return (+p[2]) + " " + MONTHS[+p[1] - 1] + " " + p[0]; }
  function dateShort(iso) { var p = iso.split("-"); return p[2] + "." + p[1] + "." + p[0]; }
  function daysBetween(a, b) { return Math.round((Date.UTC(+a.slice(0, 4), +a.slice(5, 7) - 1, +a.slice(8, 10)) - Date.UTC(+b.slice(0, 4), +b.slice(5, 7) - 1, +b.slice(8, 10))) / 86400000); }
  function fold(s) { return s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, ""); }
  function h(tag, attrs, children) {
    var el = document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (k) {
      if (k === "class") el.className = attrs[k];
      else if (k === "text") el.textContent = attrs[k];
      else if (k === "style") el.style.cssText = attrs[k];
      else el.setAttribute(k, attrs[k]);
    });
    // Un șir intră numai ca nod de text; altfel, numai un nod DOM deja construit.
    (children || []).forEach(function (c) {
      if (typeof c === "string") el.appendChild(document.createTextNode(c));
      else if (c instanceof Node) el.appendChild(c);
    });
    return el;
  }
  function stageList(counts, sep) {
    return STAGES.filter(function (s) { return counts[s.k]; }).map(function (s) { return s.label + " " + counts[s.k]; }).join(sep || " · ");
  }
  function termText(d, fmt) { return d.d ? "termen " + fmt(d.d) + " (" + relative(d.days) + ")" : "fără dată de transpunere în EUR-Lex"; }
  function href(d) { return "directiva/" + d.c + "/"; }

  // ---- Date derivate ----
  var D = DATA.directives;
  D.forEach(function (d, i) {
    d.i = i;
    d.year = d.d ? +d.d.slice(0, 4) : null;   // null: nicio dată de transpunere în EUR-Lex
    d.days = d.d ? daysBetween(TODAY, d.d) : null;  // azi - termen
    d.past = d.days > 0;
    d.ro = d.st[0];
    d.rok = d.k[0];
    d.counts = {}; STAGES.forEach(function (s) { d.counts[s.k] = 0; });
    for (var j = 0; j < d.st.length; j++) d.counts[d.st[j]]++;
    d.peers = d.counts[d.ro] - 1;
    d.nOpen = d.counts.F + d.counts.R + d.counts.J + d.counts.P;
    var levels = {}, top = 0;
    for (var j2 = 0; j2 < d.st.length; j2++) { var lv = ST[d.st[j2]].sev; levels[lv] = (levels[lv] || 0) + 1; if (levels[lv] > top) top = levels[lv]; }
    var modes = Object.keys(levels).filter(function (l) { return levels[l] === top; }).map(Number);
    var roSev = ST[d.ro].sev;
    d.compare = roSev < Math.min.apply(null, modes) ? "ahead" : roSev > Math.max.apply(null, modes) ? "behind" : "same";
    d.areaName = DATA.areas[d.a[0]] || d.a[0] || "";
    d.search = d.q || fold([d.s, d.n, d.c, d.areaName].join(" "));
    d.vis = true;
  });
  var N = D.length;
  // Ca n_past de pe server: directivele cu termenul trecut și cele fără dată în EUR-Lex.
  var nPast = D.filter(function (d) { return d.past || !d.d; }).length;
  var nUndated = D.filter(function (d) { return !d.d; }).length;
  var UNDATED_NOTE = nUndated ? " sau fără termen principal (" + nUndated + ": EUR-Lex nu le înregistrează nicio dată de transpunere)" : "";  // ca build.home_context

  // Pe stat: numărători pe directivele cu termenul trecut
  var stateRows = COUNTRIES.map(function (c, idx) {
    var counts = {}; STAGES.forEach(function (s) { counts[s.k] = 0; });
    D.forEach(function (d) { if (d.past || !d.d) counts[d.st[idx]]++; });
    return { code: c[0], name: c[1], idx: idx, counts: counts, open: counts.F + counts.R + counts.J + counts.P };
  });

  // ---- Starea ----
  // stage: un slug de stadiu sau o cheie de zonă (ZONES); null = tot.
  var state = { view: "stadiu", stage: null, cmp: null, q: "", open: null, sel: "RO" };
  var reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var explorer = document.getElementById("explorer");
  function scrollToExplorer() { explorer.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" }); }

  // ---- Segmentele și zonele benzii: legăturile devin comutatoare ----
  var bar = document.getElementById("bar"), zones = document.getElementById("zones");
  var stageButtons = Array.prototype.slice.call(document.querySelectorAll("[data-stage], [data-zone]"));
  stageButtons.forEach(function (b) { b.setAttribute("role", "button"); b.setAttribute("aria-pressed", "false"); });
  function keyOf(b) { return b.dataset.stage || b.dataset.zone; }
  function onStage(e) {
    var b = e.target.closest("[data-stage], [data-zone]"); if (!b) return;
    e.preventDefault();
    state.stage = state.stage === keyOf(b) ? null : keyOf(b);
    update(true);
  }
  function onStageKey(e) { if (e.key === " " && e.target.closest("[data-stage], [data-zone]")) { e.preventDefault(); onStage(e); } }
  [bar, zones].forEach(function (el) { el.addEventListener("click", onStage); el.addEventListener("keydown", onStageKey); });

  // ---- România față de cele mai multe state ----
  var cmpCtl = document.getElementById("cmp");
  cmpCtl.addEventListener("click", function (e) {
    var b = e.target.closest("button"); if (!b) return;
    state.cmp = state.cmp === b.dataset.val ? null : b.dataset.val;
    update(true);
  });

  // ---- Pătrate: serverul a generat câte un <a> pe directivă; aceleași elemente se mută între rânduri ----
  var squares = [];
  Array.prototype.slice.call(rowsEl.querySelectorAll(".sq")).forEach(function (sq) { squares[+sq.dataset.i] = sq; });

  function termenBucket(d, lastFull) {
    if (d.year === null) return { key: "nd", label: "Fără dată de transpunere în EUR-Lex" };
    if (d.year <= TERMEN_CUTS[0]) return { key: "b0", label: "Până în " + TERMEN_CUTS[0] };
    if (d.year <= TERMEN_CUTS[1]) return { key: "b1", label: (TERMEN_CUTS[0] + 1) + "–" + TERMEN_CUTS[1] };
    if (d.year > lastFull) return { key: "b9", label: (lastFull + 1) + "–" + WIN_END_YEAR };
    if (d.year === +TODAY.slice(0, 4)) return d.past ? { key: "y" + d.year + "a", label: String(d.year), sub: "până azi" } : { key: "y" + d.year + "b", label: String(d.year), sub: "de azi înainte" };
    return { key: "y" + d.year, label: String(d.year) };
  }
  function groupsFor(view) {
    var groups = [];
    if (view === "stadiu") {
      STAGES.forEach(function (s) {
        groups.push({ key: s.slug, id: "stadiu-" + s.slug, label: s.label, swatch: s.slug, items: D.filter(function (d) { return d.ro === s.k; }) });
      });
    } else if (view === "termen") {
      var years = {}, full = [];
      D.forEach(function (d) { if (d.year > TERMEN_CUTS[1]) years[d.year] = (years[d.year] || 0) + 1; });
      Object.keys(years).forEach(function (y) { if (years[y] >= TERMEN_TAIL_MIN) full.push(+y); });
      if (!full.length) full = Object.keys(years).map(Number);
      var lastFull = full.length ? Math.max.apply(null, full) : TERMEN_CUTS[1] + 1;
      var byKey = {}, buckets = [];
      D.forEach(function (d) {   // ordinea registrului: grupele ies de la cea mai veche
        var b = termenBucket(d, lastFull);
        if (!byKey[b.key]) { byKey[b.key] = b; b.items = []; buckets.push(b); }
        byKey[b.key].items.push(d);
      });
      var todayDone = false;
      buckets.forEach(function (b) {
        if (!todayDone && !b.items[0].past && b.items[0].d) { groups.push({ today: true }); todayDone = true; }
        groups.push(b);
      });
    } else {
      var byArea = {};
      D.forEach(function (d) {
        var code = d.a[0] || "";
        if (!byArea[code]) byArea[code] = { key: "a" + (code || "none"), label: code ? (DATA.areas[code] || code) : "Fără domeniu înregistrat", items: [] };
        byArea[code].items.push(d);
      });
      groups = Object.keys(byArea).map(function (k) { return byArea[k]; }).sort(function (a, b) { return b.items.length - a.items.length || fold(a.label).localeCompare(fold(b.label)); });
    }
    return groups;
  }

  function inStage(slug) {
    if (!state.stage) return true;
    return ZONES[state.stage] ? ZONES[state.stage].stages.indexOf(slug) >= 0 : slug === state.stage;
  }
  function matches(d) {
    if (!inStage(ST[d.ro].slug)) return false;
    if (state.cmp && d.compare !== state.cmp) return false;
    if (state.q) {
      var words = fold(state.q).split(/\s+/).filter(Boolean);
      for (var i = 0; i < words.length; i++) if (d.search.indexOf(words[i]) < 0) return false;
    }
    return true;
  }
  function filterActive() { return !!(state.stage || state.cmp || state.q); }

  var layoutView = "stadiu"; // gruparea generată de server
  function layout() {
    if (layoutView === state.view) return;
    var first = {};
    if (!reduce) squares.forEach(function (sq) { first[sq.dataset.i] = sq.getBoundingClientRect(); });
    closeCard();
    rowsEl.textContent = "";
    groupsFor(state.view).forEach(function (g) {
      if (g.today) { rowsEl.appendChild(h("div", { class: "row today" }, [h("p", { text: "Azi, " + dateRo(TODAY) + ": termenele de mai jos sunt în viitor." })])); return; }
      var row = h("div", { class: "row" + (g.items.length ? "" : " is-empty"), "data-key": g.key });
      if (g.id) row.id = g.id;
      var name = h("span", { class: "w-name" }, [g.swatch ? h("i", { class: "cell st-" + g.swatch, "aria-hidden": "true" }) : null, h("span", null, [g.label, g.sub ? h("span", { class: "w-sub", text: g.sub }) : null])]);
      row.appendChild(h("p", { class: "w-label" }, [h("span", { class: "w-count", "data-total": String(g.items.length), text: String(g.items.length) }), name]));
      var cells = h("div", { class: "cells" });
      if (g.items.length) g.items.forEach(function (d) { cells.appendChild(squares[d.i]); });
      else cells.appendChild(h("span", { class: "w-none", text: "nicio directivă" }));
      row.appendChild(cells);
      rowsEl.appendChild(row);
    });
    if (!reduce) {
      // FLIP: fiecare pătrat alunecă de unde era până unde este acum.
      squares.forEach(function (sq) {
        var a = first[sq.dataset.i], b = sq.getBoundingClientRect();
        var dx = a.left - b.left, dy = a.top - b.top;
        if (!dx && !dy) return;
        sq.style.transform = "translate(" + dx + "px," + dy + "px)";
        sq.classList.remove("moving");
      });
      requestAnimationFrame(function () { requestAnimationFrame(function () {
        squares.forEach(function (sq) { if (sq.style.transform) { sq.classList.add("moving"); sq.style.transform = ""; } });
        setTimeout(function () { squares.forEach(function (sq) { sq.classList.remove("moving"); }); }, 500);
      }); });
    }
    layoutView = state.view;
  }

  var countEl = document.getElementById("count"), countOf = document.getElementById("count-of");
  var resetBtn = document.getElementById("reset"), tokens = document.getElementById("tokens");
  var shown = N;
  function applyFilters() {
    shown = 0;
    D.forEach(function (d) { var ok = matches(d); squares[d.i].classList.toggle("dim", !ok); if (ok) shown++; d.vis = ok; });
    var active = filterActive();
    Array.prototype.forEach.call(rowsEl.querySelectorAll(".row[data-key]"), function (row) {
      var c = row.querySelector(".w-count"), tot = +c.dataset.total;
      var vis = row.querySelectorAll(".sq:not(.dim)").length;
      c.textContent = "";
      if (active) { c.appendChild(document.createTextNode(String(vis))); c.appendChild(h("small", { text: " din " + tot })); }
      else c.textContent = String(tot);
    });
    countEl.textContent = String(shown);
    countOf.textContent = "din " + cate(N, "directivă", "directive") + (active ? " corespund selecției" : "");
    resetBtn.hidden = !active;
    bar.classList.toggle("has-active", !!state.stage);
    Array.prototype.forEach.call(bar.querySelectorAll(".seg"), function (b) { b.setAttribute("aria-pressed", String(!!state.stage && inStage(b.dataset.stage))); });
    Array.prototype.forEach.call(zones.querySelectorAll(".zone"), function (b) { b.setAttribute("aria-pressed", String(b.dataset.zone === state.stage)); });
    Array.prototype.forEach.call(cmpCtl.querySelectorAll("button"), function (b) { b.setAttribute("aria-pressed", String(state.cmp === b.dataset.val)); });
    // Ce este selectat, fiecare cu felul lui de a-l scoate.
    tokens.textContent = "";
    function token(text, clear) {
      var b = h("button", { type: "button", "aria-label": "Scoate filtrul " + text, text: "×" });
      b.addEventListener("click", function () { clear(); update(true); });
      tokens.appendChild(h("span", { class: "token" }, [text, b]));
      tokens.appendChild(document.createTextNode(" "));
    }
    if (state.stage) token(ZONES[state.stage] ? ZONES[state.stage].label : BY_SLUG[state.stage].label, function () { state.stage = null; });
    if (state.cmp) token(CMP_LABEL[state.cmp], function () { state.cmp = null; });
    if (state.q) token("„" + state.q + "”", function () { state.q = ""; qInput.value = ""; });
  }

  // Vederea în adresă, ca să poată fi distribuită sau citată; valorile implicite rămân în afara ei.
  var VIEW_PARAM = { stadiu: "stadiu", termen: "termen", domeniu: "domeniu" };
  function writeUrl() {
    var p = new URLSearchParams();
    if (state.view !== "stadiu") p.set("vedere", VIEW_PARAM[state.view]);
    if (state.stage) p.set("stadiu", state.stage);
    if (state.cmp) p.set("fata", state.cmp);
    if (state.q) p.set("q", state.q);
    var qs = p.toString();
    history.replaceState(null, "", (qs ? "?" + qs : location.pathname) + location.hash);
  }
  function readUrl() {
    var p = new URLSearchParams(location.search);
    var v = p.get("vedere"); if (v && VIEW_PARAM[v]) state.view = v;
    var s = p.get("stadiu"); if (s && (BY_SLUG[s] || ZONES[s])) state.stage = s;
    if (p.get("termen") === "viitor") state.stage = "future";  // adrese distribuite înainte de 2026-11-01
    var f = p.get("fata"); if (f === "ahead" || f === "same" || f === "behind") state.cmp = f;
    var q = p.get("q"); if (q) { state.q = q.trim(); qInput.value = state.q; }
    var r = document.querySelector('input[name="view"][value="' + state.view + '"]'); if (r) r.checked = true;
  }
  function update(toUrl) { applyFilters(); if (toUrl) writeUrl(); }

  var form = document.getElementById("finder"), qInput = document.getElementById("q");
  Array.prototype.forEach.call(document.querySelectorAll('input[name="view"]'), function (r) {
    r.addEventListener("change", function () { if (r.checked) { state.view = r.value; layout(); update(true); } });
  });
  var timer;
  qInput.addEventListener("input", function (e) { clearTimeout(timer); timer = setTimeout(function () { state.q = e.target.value.trim(); update(true); }, 120); });
  form.addEventListener("submit", function (e) { e.preventDefault(); });
  resetBtn.addEventListener("click", function () {
    state.stage = null; state.cmp = null; state.q = ""; qInput.value = ""; update(true); qInput.focus();
  });

  // ---- Card: se deschide sub rândul pătratului apăsat, câte unul o dată ----
  function closeCard() {
    var c = rowsEl.querySelector(".dcard"); if (c) c.remove();
    if (state.open != null) squares[state.open].classList.remove("is-open");
    state.open = null;
  }
  // Cele 27 de state ale directivei pe o hartă mică cu pătrate, România încercuită.
  function miniMap(d) {
    var map = h("div", { class: "tilemap is-small", "aria-hidden": "true" });
    COUNTRIES.forEach(function (c, j) {
      var k = d.st[j], kind = d.k[j], p = TILES[c[0]];
      map.appendChild(h("i", {
        class: "tile st-" + ST[k].slug + (j === 0 ? " is-ro" : ""),
        style: "grid-column:" + (p[0] + 1) + ";grid-row:" + (p[1] + 1),
        title: c[1] + ": " + ST[k].label + (kind !== "-" && kind !== "n" ? " (" + KINDS[kind] + ")" : "")
      }));
    });
    return map;
  }
  function openCard(d, sq) {
    if (state.open === d.i) { closeCard(); return; }
    closeCard();
    var row = sq.closest(".row");
    var cmpText = { ahead: "înaintea celor mai multe state", same: "la fel ca cele mai multe state", behind: "în urma celor mai multe state" }[d.compare];
    var card = h("article", { class: "dcard", "aria-label": "Directiva " + d.n }, [
      h("div", { class: "dcard-main" }, [
      h("h3", { text: d.s }),
      h("p", { class: "meta-line", text: "Directiva " + d.n + " · " + termText(d, dateRo) + (d.areaName ? " · " + d.areaName : "") }),
      h("p", { class: "ro-line" }, [
        h("span", { class: "who", text: "România" }),
        h("span", { class: "pill st-" + ST[d.ro].slug, text: ST[d.ro].label }),
        d.rok !== "-" && d.rok !== "n" ? h("span", { class: "meta", text: "procedură pentru " + KINDS[d.rok] }) : null,
        d.rd ? h("span", { class: "meta", text: "decizia din " + dateRo(d.rd) }) : null,
        h("span", { class: "meta", text: d.peers ? "și încă " + cate(d.peers, "stat", "state") + " în aceeași situație" : "singurul stat în această situație" })
      ]),
      h("p", { class: "eu-count", text: "Cele 27 de state: " + stageList(d.counts) + ". România este " + cmpText + "." }),
      h("p", { class: "dcard-links" }, [
        h("a", { href: href(d), text: "Pagina directivei, cu sursa fiecărui stadiu" }),
        h("a", { href: "https://eur-lex.europa.eu/legal-content/RO/TXT/?uri=CELEX:" + d.c, target: "_blank", rel: "noopener", text: "Textul directivei pe EUR-Lex" })
      ])
      ]),
      h("div", { class: "dcard-map" }, [miniMap(d), h("p", { text: "Cele 27 de state; România conturată" })]),
      h("button", { type: "button", class: "btn dcard-close", text: "Închide" })
    ]);
    card.querySelector(".dcard-close").addEventListener("click", function () { closeCard(); sq.focus(); });
    row.after(card);
    sq.classList.add("is-open");
    state.open = d.i;
  }
  rowsEl.addEventListener("click", function (e) {
    var sq = e.target.closest(".sq"); if (!sq) return;
    e.preventDefault();
    openCard(D[+sq.dataset.i], sq);
  });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && state.open != null) { var sq = squares[state.open]; closeCard(); sq.focus(); } });

  // ---- Caseta de indicație (numai vizuală; pătratele au textul lor pentru cititoarele de ecran) ----
  var tip = document.getElementById("tip");
  function showTip(d, x, y) {
    tip.textContent = "";
    tip.appendChild(h("strong", { text: d.s }));
    tip.appendChild(h("span", { class: "meta", text: d.n + " · " + termText(d, dateShort) }));
    tip.appendChild(h("br"));
    tip.appendChild(h("span", { class: "pill st-" + ST[d.ro].slug, text: ST[d.ro].label }));
    tip.appendChild(document.createTextNode(" "));
    tip.appendChild(h("span", { class: "meta", text: d.peers ? "și încă " + cate(d.peers, "stat", "state") : "singurul stat" }));
    tip.style.display = "block";
    var w = tip.offsetWidth, hgt = tip.offsetHeight, vw = window.innerWidth, vh = window.innerHeight;
    var left = Math.min(x + 14, vw - w - 8), top = y + 16; if (top + hgt > vh - 8) top = y - hgt - 10;
    tip.style.left = Math.max(8, left) + "px"; tip.style.top = Math.max(8, top) + "px";
  }
  function hideTip() { tip.style.display = "none"; }
  rowsEl.addEventListener("mousemove", function (e) { var sq = e.target.closest(".sq"); if (sq) showTip(D[+sq.dataset.i], e.clientX, e.clientY); else hideTip(); });
  rowsEl.addEventListener("mouseleave", hideTip);
  rowsEl.addEventListener("focusin", function (e) { var sq = e.target.closest(".sq"); if (sq) { var r = sq.getBoundingClientRect(); showTip(D[+sq.dataset.i], r.left, r.bottom); } });
  rowsEl.addEventListener("focusout", hideTip);
  window.addEventListener("scroll", hideTip, { passive: true });

  // ---- "Ce urmează": legătura trece exploratorul pe Termen, numai cu termenele viitoare ----
  var nextAll = document.getElementById("next-all");
  if (nextAll) nextAll.addEventListener("click", function (e) {
    e.preventDefault();
    state.stage = "future"; state.cmp = null; state.q = ""; qInput.value = "";
    var r = document.querySelector('input[name="view"][value="termen"]');
    if (!r.checked) { r.checked = true; state.view = "termen"; layout(); }
    update(true);
    scrollToExplorer();
  });

  // ---- 27 de state: un pătrat scrie cifrele statului lui în panoul de lângă hartă ----
  var smap = document.getElementById("smap"), sbDetail = document.getElementById("sb-detail");
  var PAST_KEYS = ["D", "C", "F", "R", "J", "P"];
  function renderState(code) {
    var s = stateRows[CIDX[code]];
    var open = s.open, more = stateRows.filter(function (x) { return x.open > open; }).length, fewer = stateRows.filter(function (x) { return x.open < open; }).length;
    var same = stateRows.length - more - fewer - 1;
    var sbar = h("div", { class: "sbar", "aria-hidden": "true" });
    var list = h("ul");
    PAST_KEYS.forEach(function (k) {
      if (s.counts[k]) sbar.appendChild(h("i", { class: "st-" + ST[k].slug, style: "flex-grow:" + s.counts[k] }));
      list.appendChild(h("li", null, [h("i", { class: "cell st-" + ST[k].slug, "aria-hidden": "true" }), h("b", { text: String(s.counts[k]) }), " " + ST[k].label]));
    });
    sbDetail.textContent = "";
    sbDetail.appendChild(h("h3", { text: s.name }));
    sbDetail.appendChild(h("p", { class: "big" }, [String(open) + " ", h("small", { text: (open === 1 ? "directivă" : "directive") + " cu procedură deschisă, din " + nPast + " cu termenul trecut" + UNDATED_NOTE })]));
    sbDetail.appendChild(sbar);
    sbDetail.appendChild(list);
    sbDetail.appendChild(h("p", { text: cate(more, "stat are", "state au") + " mai multe proceduri deschise, " + cate(fewer, "stat are", "state au") + " mai puține" + (same ? ", " + cate(same, "stat are", "state au") + " tot " + open : "") + "." }));
  }
  smap.addEventListener("click", function (e) {
    var b = e.target.closest(".tile"); if (!b) return;
    state.sel = b.dataset.c;
    Array.prototype.forEach.call(smap.querySelectorAll(".tile"), function (x) { x.setAttribute("aria-pressed", String(x.dataset.c === state.sel)); });
    renderState(state.sel);
  });

  // ---- Pornire ----
  form.hidden = false; document.getElementById("selection").hidden = false;
  renderState("RO");
  readUrl();
  layout();
  applyFilters();
})();
