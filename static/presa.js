// Pagina Pentru presă: fiecare buton copiază textul pregătit pentru el la construire (data-text): propoziția,
// apoi sursa ei și ziua în care a fost preluată. Butoanele și propoziția care le pomenește sunt ascunse în
// pagină și arătate aici, deci fără script sau fără clipboard cititorul selectează textul de mână.
(function () {
  "use strict";
  if (!navigator.clipboard) return;
  var status = document.getElementById("copy-status"), hint = document.getElementById("copy-hint");
  var timer = null, last = null, speak = null;
  if (hint) hint.hidden = false;
  Array.prototype.forEach.call(document.querySelectorAll("button[data-text]"), function (button) {
    var label = button.textContent;
    button.hidden = false;
    button.addEventListener("click", function () {
      function say(text) {
        // Un mesaj o dată: răspunsul unui al doilea clic nu trebuie șters de cronometrul primului clic.
        if (timer) { clearTimeout(timer); last(); }
        button.textContent = text;
        // Rândul citit cu voce tare se golește și se umple puțin după, ca același răspuns de două ori la rând
        // ("Copiat" la un buton, apoi la următorul) să fie mereu o schimbare și să poată fi anunțat mereu.
        if (status) {
          status.textContent = "";
          speak = setTimeout(function () { status.textContent = text; }, 50);
        }
        last = function () {
          clearTimeout(speak);
          button.textContent = label;
          if (status) status.textContent = "";
          timer = null;
        };
        timer = setTimeout(last, 2500);
      }
      navigator.clipboard.writeText(button.dataset.text).then(
        function () { say("Copiat"); },
        function () { say("Nu s-a putut copia"); });
    });
  });
})();
