// MotionLoop keyboard shortcuts: n = new task, / = search, d = today plan.
document.addEventListener("keydown", function (e) {
  if (e.target.matches("input, textarea, select")) return;
  if (e.key === "n") { var el = document.querySelector("[data-shortcut-new]"); if (el) el.focus(); }
  if (e.key === "/") { e.preventDefault(); var s = document.querySelector("input[name=q]"); if (s) s.focus(); }
  if (e.key === "d") { window.location = "/plan"; }
});
