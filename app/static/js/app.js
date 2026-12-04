/* Μητρώο ΤΠΕ — μικρές βελτιώσεις διεπαφής (όλα λειτουργούν και χωρίς JS). CSP: μόνο αρχεία. */
(function () {
  "use strict";

  function bulkForm(el) { return el.closest("form[data-bulk]"); }

  // Όνομα των checkbox επιλογής: `data-select-name` της φόρμας (προεπιλογή «ids»).
  function boxName(form) { return form.getAttribute("data-select-name") || "ids"; }

  function updateCount(form) {
    if (!form) return;
    var boxes = form.querySelectorAll("input[type=checkbox][name='" + boxName(form) + "']");
    var checked = form.querySelectorAll("input[type=checkbox][name='" + boxName(form) + "']:checked").length;
    var out = form.querySelector("[data-selected-count]");
    if (out) out.textContent = String(checked);
    var all = form.querySelector("[data-select-all]");
    if (all) {
      all.checked = boxes.length > 0 && checked === boxes.length;
      all.indeterminate = checked > 0 && checked < boxes.length;
    }
  }

  document.addEventListener("change", function (ev) {
    var t = ev.target;
    if (!(t instanceof HTMLInputElement)) return;
    var form = bulkForm(t);
    if (!form) return;
    if (t.hasAttribute("data-select-all")) {
      form.querySelectorAll("input[type=checkbox][name='" + boxName(form) + "']").forEach(function (b) {
        b.checked = t.checked;
      });
    }
    updateCount(form);
  });

  // Επιβεβαίωση πριν από ενέργεια σε όλα τα αποτελέσματα του φίλτρου.
  document.addEventListener("submit", function (ev) {
    var form = ev.target;
    if (!(form instanceof HTMLFormElement) || !form.hasAttribute("data-bulk")) return;
    var scope = form.querySelector("input[name=scope]:checked");
    if (scope && scope.value === "all") {
      var n = form.getAttribute("data-total") || "όλα";
      if (!window.confirm("Η ενέργεια θα εφαρμοστεί σε " + n + " είδη του φίλτρου. Συνέχεια;")) {
        ev.preventDefault();
      }
    }
  });

  document.addEventListener("htmx:afterSwap", function () {
    document.querySelectorAll("form[data-bulk]").forEach(updateCount);
  });
})();

/* Κουμπί «Εκτύπωση» (data-print) — χωρίς inline onclick (CSP). */
document.addEventListener("click", function (ev) {
  var t = ev.target;
  if (t instanceof Element && t.closest("[data-print]")) {
    ev.preventDefault();
    window.print();
  }
});
