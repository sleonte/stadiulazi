// Pagina Pentru presă: fiecare buton copiază textul pregătit pentru el la construire (data-text): propoziția,
// apoi sursa ei și ziua în care a fost preluată. Butoanele și propoziția care le pomenește sunt ascunse în
// pagină și arătate aici, deci fără script cititorul selectează textul de mână. Când clipboardul lipsește sau
// refuză, textul apare sub buton, selectat într-un câmp cu focusul pe el, cu explicația cum se copiază.
(function () {
  "use strict";
  var status = document.getElementById("copy-status"), hint = document.getElementById("copy-hint");
  var timer = null, last = null, speak = null, n = 0, turn = 0;
  if (hint) hint.hidden = false;

  function announce(text) {
    // Rândul citit cu voce tare se golește și se umple puțin după, ca același răspuns de două ori la rând
    // ("Copiat" la un buton, apoi la următorul) să fie mereu o schimbare și să poată fi anunțat mereu.
    if (!status) return;
    clearTimeout(speak);
    status.textContent = "";
    speak = setTimeout(function () { status.textContent = text; }, 50);
  }

  function fallback(button, focus) {
    // Răspunsul unei copieri reușite de dinainte se încheie acum, ca anunțul de mai jos să nu fie șters de cronometrul ei.
    if (timer) { clearTimeout(timer); last(); }
    var box = button.copyBox;
    if (!box) {
      var id = "copiaza-" + (++n);
      box = document.createElement("div");
      box.className = "copy-fallback";
      var field = document.createElement("textarea");
      field.readOnly = true;
      field.id = id;
      field.setAttribute("aria-label", "Textul de copiat");
      field.setAttribute("aria-describedby", id + "-cum");
      field.value = button.dataset.text;
      var how = document.createElement("p");
      how.id = id + "-cum";
      how.textContent = "Copierea automată nu a mers în acest browser. Selectează textul din câmp (Ctrl+A sau ⌘A) și copiază-l cu Ctrl+C (⌘C pe Mac).";
      box.appendChild(field);
      box.appendChild(how);
      button.insertAdjacentElement("afterend", box);
      button.copyBox = box;
      button.setAttribute("aria-controls", id);
    }
    var area = box.querySelector("textarea");
    if (focus) { area.focus(); area.select(); area.setSelectionRange(0, area.value.length); }
    announce(focus ? "Copierea automată nu a mers: textul este selectat, apasă Ctrl+C sau ⌘C."
                   : "Copierea automată nu a mers: textul de copiat este sub buton.");
  }

  Array.prototype.forEach.call(document.querySelectorAll("button[data-text]"), function (button) {
    var label = button.textContent;
    button.hidden = false;
    button.addEventListener("click", function () {
      function say(text) {
        // Un mesaj o dată: răspunsul unui al doilea clic nu trebuie șters de cronometrul primului clic.
        if (timer) { clearTimeout(timer); last(); }
        button.textContent = text;
        announce(text);
        last = function () {
          clearTimeout(speak);
          button.textContent = label;
          if (status) status.textContent = "";
          timer = null;
        };
        timer = setTimeout(last, 2500);
      }
      // Numai răspunsul ultimului clic contează: un refuz întârziat pentru alt buton nu mută focusul. Câmpul
      // primește focusul numai dacă cititorul nu l-a mutat între timp (Safari nu dă focus unui buton la clic,
      // deci se compară cu elementul activ de la clic, nu cu butonul).
      var mine = ++turn, then = document.activeElement;
      if (!navigator.clipboard || !navigator.clipboard.writeText) { fallback(button, true); return; }
      navigator.clipboard.writeText(button.dataset.text).then(
        function () { if (mine === turn) say("Copiat"); },
        function () { if (mine === turn) fallback(button, document.activeElement === then); });
    });
  });
})();
