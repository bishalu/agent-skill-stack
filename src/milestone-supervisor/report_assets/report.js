/* The report's only script. It adds no data and draws nothing: every mark is already in the
   document when it loads, so the file is complete with scripting off. What it adds is the
   second and third route to a cell's detail.

   R20a: whatever a pointer can reveal, a keyboard must reveal too. A cell carries its detail
   in data-* attributes and an aria-label, so a screen reader and a native tooltip already
   have it; this copies the same fields into the panel's readout on click, on focus and on
   Enter or Space. Hover is the fourth route, not the only one. */

(function () {
  "use strict";

  function detail(cell) {
    var d = cell.dataset;
    var lines = [
      "run       " + (d.run || "unknown"),
      "step      " + (d.step || "unknown"),
      "status    " + (d.status || "unknown") + (d.exit ? "  exit " + d.exit : ""),
      "bucket    " + (d.bucket || "unknown"),
      "layer     " + (d.layer || "unknown"),
      "verdict   " + (d.verdict || "unknown"),
      "reach     " + (d.reach || "unknown"),
      "tree      " + (d.tree || "unknown"),
      "gate hash " + (d.gateContentHash || "unknown"),
      "defn hash " + (d.definitionHash || "unknown")
    ];
    if (d.disagreement) {
      lines.push("pair      " + d.disagreement);
    }
    return lines.join("\n");
  }

  function wire(panel) {
    var readout = panel.querySelector(".readout");
    var cells = panel.querySelectorAll("g.cell");
    if (!readout || !cells.length) {
      return;
    }
    var picked = null;

    function show(cell) {
      if (picked && picked !== cell) {
        picked.classList.remove("picked");
      }
      picked = cell;
      cell.classList.add("picked");
      readout.textContent = detail(cell);
    }

    for (var i = 0; i < cells.length; i++) {
      var cell = cells[i];
      cell.addEventListener("click", function (e) { show(e.currentTarget); });
      cell.addEventListener("focus", function (e) { show(e.currentTarget); });
      cell.addEventListener("keydown", function (e) {
        if (e.key === "Enter" || e.key === " " || e.key === "Spacebar") {
          e.preventDefault();
          show(e.currentTarget);
        }
      });
    }
  }

  function start() {
    var panels = document.querySelectorAll("section.panel");
    for (var i = 0; i < panels.length; i++) {
      wire(panels[i]);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
