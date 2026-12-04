/* Μητρώο ΤΠΕ — επεξεργαστής τοποθέτησης στο σχεδιάγραμμα (M5-T03, FR-LOC-03).
 *
 * Προοδευτική βελτίωση: χωρίς JS ο χρήστης γράφει τις συντεταγμένες (0–1) στον πίνακα.
 * Εδώ τα σημάδια σύρονται πάνω στην εικόνα και ο κώδικας απλώς συμπληρώνει τα ίδια πεδία·
 * η αποθήκευση είναι η κανονική υποβολή της φόρμας. Χωρίς inline JS/style (CSP, ADR-0011):
 * η θέση ορίζεται μέσω CSSOM (element.style), που επιτρέπεται.
 */
(function () {
  "use strict";

  var STEP = 0.005;
  var BIG_STEP = 0.05;
  var DECIMALS = 4;

  function clamp(v) { return Math.min(1, Math.max(0, v)); }

  function fmt(v) {
    return v.toFixed(DECIMALS).replace(/0+$/, "").replace(/\.$/, "");
  }

  function parse(text) {
    var s = (text || "").trim().replace(",", ".");
    if (s === "") return null;
    var n = Number(s);
    return isFinite(n) && n >= 0 && n <= 1 ? n : NaN;
  }

  function setup(form) {
    var canvas = form.querySelector("[data-plan-canvas]");
    var image = form.querySelector("[data-plan-image]");
    var tray = form.querySelector("[data-plan-tray]");
    var trayItems = form.querySelector("[data-plan-tray-items]");
    var dirtyNote = form.querySelector("[data-plan-dirty]");
    var help = form.querySelector("[data-plan-help]");
    var coords = form.querySelector("[data-plan-coords]");
    if (!canvas || !image || !tray || !trayItems) return;

    var markers = [];
    var selected = null;
    var dirty = false;
    var drag = null;

    function markDirty() {
      dirty = true;
      if (dirtyNote) dirtyNote.hidden = false;
    }

    function inputs(m) {
      return {
        x: form.querySelector("input[name='x_" + m.key + "']"),
        y: form.querySelector("input[name='y_" + m.key + "']")
      };
    }

    function value(m) {
      var f = inputs(m);
      var x = parse(f.x.value), y = parse(f.y.value);
      if (x === null || y === null || isNaN(x) || isNaN(y)) return null;
      return { x: x, y: y };
    }

    function render(m) {
      var v = value(m);
      if (v) {
        if (m.el.parentNode !== canvas) canvas.appendChild(m.el);
        m.el.style.left = (v.x * 100) + "%";
        m.el.style.top = (v.y * 100) + "%";
        m.el.classList.add("placed");
        m.el.setAttribute("aria-label", m.title + " — X " + fmt(v.x) + ", Y " + fmt(v.y));
      } else {
        if (m.el.parentNode !== trayItems) trayItems.appendChild(m.el);
        m.el.style.left = "";
        m.el.style.top = "";
        m.el.classList.remove("placed");
        m.el.setAttribute("aria-label", m.title + " — εκτός σχεδίου");
      }
      tray.hidden = trayItems.children.length === 0;
    }

    function place(m, x, y) {
      var f = inputs(m);
      f.x.value = fmt(clamp(x));
      f.y.value = fmt(clamp(y));
      render(m);
      markDirty();
    }

    function unplace(m) {
      var f = inputs(m);
      f.x.value = "";
      f.y.value = "";
      render(m);
      markDirty();
    }

    function select(m) {
      if (selected) selected.el.classList.remove("selected");
      selected = m;
      if (m) {
        m.el.classList.add("selected");
        m.el.setAttribute("aria-pressed", "true");
      }
      markers.forEach(function (o) { if (o !== m) o.el.setAttribute("aria-pressed", "false"); });
    }

    function relative(ev) {
      var r = image.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) return null;
      return {
        x: (ev.clientX - r.left) / r.width,
        y: (ev.clientY - r.top) / r.height,
        inside: ev.clientX >= r.left && ev.clientX <= r.right &&
                ev.clientY >= r.top && ev.clientY <= r.bottom
      };
    }

    form.querySelectorAll("tr[data-marker]").forEach(function (row) {
      var m = {
        key: row.getAttribute("data-marker"),
        kind: row.getAttribute("data-kind"),
        label: row.getAttribute("data-label"),
        title: row.getAttribute("data-title") || row.getAttribute("data-label")
      };
      var el = document.createElement("button");
      el.type = "button";
      el.className = "plan-marker k-" + m.kind;
      el.textContent = m.label;
      el.title = m.title;
      el.setAttribute("aria-pressed", "false");
      m.el = el;
      markers.push(m);

      el.addEventListener("pointerdown", function (ev) {
        if (ev.button !== 0) return;
        ev.preventDefault();
        select(m);
        el.focus();
        // Τα pointermove/up ακούγονται στο document: όταν το σημάδι περνά από τα «Εκτός σχεδίου»
        // στο σχέδιο αλλάζει γονέα και ο browser αφήνει το pointer capture.
        drag = { m: m, id: ev.pointerId };
      });

      el.addEventListener("keydown", function (ev) {
        var v = value(m);
        if (ev.key === "Delete" || ev.key === "Backspace") {
          if (v) { ev.preventDefault(); unplace(m); el.focus(); }
          return;
        }
        var d = ev.shiftKey ? BIG_STEP : STEP;
        var dx = 0, dy = 0;
        if (ev.key === "ArrowLeft") dx = -d;
        else if (ev.key === "ArrowRight") dx = d;
        else if (ev.key === "ArrowUp") dy = -d;
        else if (ev.key === "ArrowDown") dy = d;
        else if (ev.key === "Escape") { select(null); return; }
        else return;
        ev.preventDefault();
        select(m);
        var base = v || { x: 0.5, y: 0.5 };
        place(m, base.x + dx, base.y + dy);
        el.focus();
      });
      el.addEventListener("click", function () { select(m); });

      var f = inputs(m);
      [f.x, f.y].forEach(function (input) {
        input.addEventListener("input", function () { render(m); markDirty(); });
      });
      render(m);
    });

    function onMove(ev) {
      if (!drag || drag.id !== ev.pointerId) return;
      var m = drag.m;
      var p = relative(ev);
      if (!p) return;
      // Από τα «Εκτός σχεδίου» μπαίνει στο σχέδιο μόνο όταν ο δείκτης περάσει πάνω του.
      if (!m.el.classList.contains("placed") && !p.inside) return;
      ev.preventDefault();
      m.el.classList.add("dragging");
      place(m, p.x, p.y);
    }
    function onEnd(ev) {
      if (!drag || drag.id !== ev.pointerId) return;
      drag.m.el.classList.remove("dragging");
      drag.m.el.focus();
      drag = null;
    }
    document.addEventListener("pointermove", onMove);
    document.addEventListener("pointerup", onEnd);
    document.addEventListener("pointercancel", onEnd);

    // Κλικ στην εικόνα: τοποθετεί το επιλεγμένο σημάδι εκεί.
    image.addEventListener("click", function (ev) {
      if (!selected) return;
      var p = relative(ev);
      if (!p) return;
      place(selected, p.x, p.y);
      selected.el.focus();
    });

    form.addEventListener("submit", function () { dirty = false; });
    window.addEventListener("beforeunload", function (ev) {
      if (!dirty) return;
      ev.preventDefault();
      ev.returnValue = "";
    });

    canvas.hidden = false;
    if (help) help.hidden = false;
    if (coords) coords.open = false;
    form.classList.add("js-active");
  }

  document.querySelectorAll("form[data-plan-editor]").forEach(setup);
})();
