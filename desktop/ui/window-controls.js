// Windows uses the panel's title bar; macOS keeps its native traffic lights.
"use strict";
(() => {
  const api = window.__TAURI__;
  if (!api || !/Windows/.test(navigator.userAgent || "")) return;
  const panel = api.window.getCurrentWindow();
  document.getElementById("window-controls").hidden = false;
  for (const [id, action] of [["window-close", "close"], ["window-minimize", "minimize"]]) {
    document.getElementById(id).addEventListener("click", async () => {
      try { await panel[action](); }
      catch (error) { console.error(`Window ${action} failed`, error); }
    });
  }
})();
