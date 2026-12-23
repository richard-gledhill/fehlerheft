// The Patterns screen (RFC-001, FR4). Our own small MIT-licensed script, loaded only there; nothing is loaded from the
// network. It filters the rendered rows by category and search words, combined, and keeps the row of the pattern in the
// detail panel marked. Without it every row shows and the filter controls stay hidden. Listeners are delegated to the
// document and the chosen filter is kept here, because an HTMX history restore replaces the body.
(function () {
  "use strict";

  var category = "";
  var query = "";

  // Lower case the German way, with one spelling for each letter: composed umlauts, and ß as ss.
  function fold(text) {
    return text.normalize("NFC").toLocaleLowerCase("de").replace(/ß/g, "ss");
  }

  function apply() {
    var tools = document.querySelector("[data-pattern-tools]");
    if (!tools) { return; }
    tools.hidden = false;
    var input = tools.querySelector("[data-pattern-search]");
    if (input.value !== query) { input.value = query; }
    tools.querySelectorAll("[data-filter]").forEach(function (chip) {
      chip.setAttribute("aria-pressed", chip.dataset.filter === category ? "true" : "false");
    });
    var words = fold(query.trim());
    var shown = 0;
    document.querySelectorAll("tr[data-category]").forEach(function (row) {
      var match = (!category || row.dataset.category === category) && fold(row.dataset.search).indexOf(words) !== -1;
      row.hidden = !match;
      if (match) { shown += 1; }
    });
    document.querySelector(".pattern-table").hidden = shown === 0;
    var status = document.querySelector("[data-pattern-status]");
    var message = shown === 0 ? "No patterns match." : "";
    if (status.textContent !== message) { status.textContent = message; }
  }

  function mark() {
    var detail = document.getElementById("pattern-detail");
    if (!detail) { return; }
    document.querySelectorAll("tr[data-key]").forEach(function (row) {
      var current = row.dataset.key === detail.dataset.key;
      row.setAttribute("aria-selected", current ? "true" : "false");
      var link = row.querySelector("[data-pattern-link]");
      if (current) { link.setAttribute("aria-current", "true"); } else { link.removeAttribute("aria-current"); }
    });
  }

  // In one column the panel is below the list, so it is scrolled to. Beside the list it stays in view (it is sticky),
  // and the page is left where it is.
  function reveal() {
    var detail = document.getElementById("pattern-detail");
    var list = document.querySelector(".pattern-table");
    var panel = detail.getBoundingClientRect();
    var below = !list.hidden && panel.top >= list.getBoundingClientRect().bottom;
    if (below || panel.top < 0) { detail.scrollIntoView({ block: "start" }); }
  }

  // A click that asks for a new tab or window is the browser's: kept from HTMX, which would swap the panel instead.
  document.addEventListener("click", function (event) {
    var modified = event.ctrlKey || event.metaKey || event.shiftKey;
    if (modified && event.target.closest && event.target.closest("[data-pattern-link]")) { event.stopPropagation(); }
  }, true);
  document.addEventListener("click", function (event) {
    var chip = event.target.closest && event.target.closest("[data-filter]");
    if (chip) {
      category = chip.dataset.filter;
      apply();
    }
  });
  document.addEventListener("input", function (event) {
    if (event.target.matches && event.target.matches("[data-pattern-search]")) {
      query = event.target.value;
      apply();
    }
  });
  document.addEventListener("htmx:afterSettle", function (event) {
    var asked = event.detail.requestConfig;
    if (!event.detail.successful || !asked || !asked.elt.matches("[data-pattern-link]")) { return; }
    mark();
    document.getElementById("pattern-detail-title").focus({ preventScroll: true });
    reveal();
  });
  // The message about a pattern that did not open is at the top of the page, which may be scrolled out of sight.
  document.addEventListener("htmx:sendError", function (event) {
    if (event.detail.requestConfig.elt.matches("[data-pattern-link]")) {
      document.getElementById("flash").scrollIntoView({ block: "nearest" });
    }
  });
  document.addEventListener("htmx:historyRestore", function () {
    apply();
    mark();
  });

  apply();
  // A pattern's own address opened without the #pattern-detail part (a reload) still shows the pattern.
  var opened = document.getElementById("pattern-detail");
  if (opened && opened.dataset.key && !window.location.hash && window.scrollY === 0) { reveal(); }
})();
