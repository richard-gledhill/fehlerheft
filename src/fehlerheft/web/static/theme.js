// Dark mode switch (RFC-001, NFR1, NFR2). Our own small MIT-licensed script; nothing is loaded from the network.
// Until the learner uses a control the theme follows the system. The choice sets data-theme on <html>, which HTMX swaps
// leave alone, and is kept in localStorage; a script inline in <head> applies it before the page is painted. Controls
// are marked data-theme-toggle (a checkbox or a button) and can arrive with any swap, so listeners are delegated to
// the document. A wrapper marked data-theme-control is hidden until this script runs, as it does nothing without it.
(function () {
  "use strict";

  var KEY = "fehlerheft.theme";
  var root = document.documentElement;
  var system = window.matchMedia("(prefers-color-scheme: dark)");

  function isDark() {
    var chosen = root.dataset.theme;
    return chosen ? chosen === "dark" : system.matches;
  }

  function sync() {
    var dark = isDark();
    document.querySelectorAll("[data-theme-toggle]").forEach(function (control) {
      if (control.type === "checkbox") {
        control.checked = dark;
      } else {
        control.setAttribute("aria-pressed", dark ? "true" : "false");
      }
    });
    document.querySelectorAll("[data-theme-control]").forEach(function (element) { element.hidden = false; });
  }

  function choose(dark) {
    root.dataset.theme = dark ? "dark" : "light";
    try { window.localStorage.setItem(KEY, root.dataset.theme); } catch (e) { /* storage blocked: lasts until reload */ }
    sync();
  }

  // A page restored by Back may be older than the last choice.
  function restore() {
    try {
      var stored = window.localStorage.getItem(KEY);
      if (stored === "light" || stored === "dark") { root.dataset.theme = stored; }
    } catch (e) { /* storage blocked: keep what the page has */ }
    sync();
  }

  document.addEventListener("change", function (event) {
    var target = event.target;
    if (target && target.matches && target.matches("input[data-theme-toggle]")) { choose(target.checked); }
  });
  document.addEventListener("click", function (event) {
    var target = event.target;
    if (target && target.closest && target.closest("button[data-theme-toggle]")) { choose(!isDark()); }
  });
  system.addEventListener("change", sync);
  window.addEventListener("pageshow", restore);
  document.addEventListener("htmx:afterSwap", sync);
  document.addEventListener("htmx:historyRestore", sync);
  document.addEventListener("DOMContentLoaded", sync);
  if (document.readyState !== "loading") { sync(); }
})();
