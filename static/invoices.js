/* Customer page, the invoice list (the owner, 2026-12-14): "All / Open" on top
   (and "Past Due" since 2026-12-15: the open invoices whose due date has passed), a
   tick box beside each invoice, and one Download PDF and one Email for the ticked
   ones. The form works without this script; the script adds the All / Open switch,
   "Tick all listed", the count on the buttons and the limit. An invoice that the
   switch hides is unticked, so what is sent is always what is seen. */
"use strict";
/* the Refresh button: turn while QuickBooks is read, and no second press */
document.querySelectorAll("form.fresh").forEach(f => f.addEventListener("submit", () => {
  f.classList.add("busy");
  setTimeout(() => { f.querySelector("button").disabled = true; }, 0);
}));
(function () {
  const form = document.getElementById("invform");
  if (!form) return;
  const MAX = +form.dataset.max || 15;
  const rows = [...form.querySelectorAll(".invrow")];
  const box = r => r.querySelector('input[name="iid"]');
  const all = document.getElementById("invall");
  const count = document.getElementById("invcount");
  const pdf = form.querySelector('button[value="pdf"]'), send = form.querySelector('button[value="send"]');
  const shown = () => rows.filter(r => !r.hidden);
  function update() {
    const n = rows.filter(r => box(r).checked).length, list = shown();
    all.checked = list.length > 0 && list.every(r => box(r).checked);
    pdf.disabled = send.disabled = n === 0 || n > MAX;
    pdf.textContent = n ? "Download PDF (" + n + ")" : "Download PDF";
    send.textContent = n ? "Send (" + n + ")" : "Send";
    count.textContent = n === 0 ? "Tick the invoices to download or email (up to " + MAX + " at a time)."
      : n > MAX ? n + " ticked: that is more than " + MAX + " at a time. Untick some."
      : n + (n === 1 ? " invoice ticked." : " invoices ticked.");
    count.classList.toggle("late", n > MAX);
  }
  form.querySelectorAll("[data-show]").forEach(b => b.addEventListener("click", () => {
    const want = b.dataset.show;      /* all, open, or late (open and past its due date) */
    form.querySelectorAll("[data-show]").forEach(x => x.setAttribute("aria-pressed", String(x === b)));
    rows.forEach(r => { r.hidden = (want === "open" && r.dataset.open !== "1") || (want === "late" && r.dataset.late !== "1"); if (r.hidden) box(r).checked = false; });
    update();
  }));
  all.addEventListener("change", () => { shown().forEach(r => { box(r).checked = all.checked; }); update(); });
  rows.forEach(r => box(r).addEventListener("change", update));
  form.addEventListener("submit", e => {
    const b = e.submitter;
    if (b && b.value === "send") {
      if (!form.elements.to.value.trim()) { e.preventDefault(); form.elements.to.focus(); return; }
      setTimeout(() => { send.disabled = true; send.textContent = "Sending…"; }, 0);   /* no second press */
    }
  });
  /* Enter in the address box means Send, not the first button (Download) */
  form.elements.to.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); if (!send.disabled) send.click(); } });
  window.addEventListener("pageshow", update);
  update();
})();

/* "What they buy": a search box that narrows the list (the owner, 2026-12-17).
   Each row carries its words in data-hay (name, item number, brand, grape,
   country, region, category, size, status); every word typed must match, as on
   the catalog. While something is typed the whole list is searched, the
   products behind "Show all" included. */
(function () {
  const q = document.getElementById("bq");
  if (!q) return;
  const {norm, wordsMatch} = window.Satla;
  const rows = [...q.closest(".box").querySelectorAll(".brow")];
  const more = document.getElementById("bmore"), none = document.getElementById("bqnone");
  rows.forEach(r => { r.hay = norm(r.dataset.hay); });
  let wasOpen = false, finding = false;
  function run() {
    const on = q.value.trim() !== "";
    if (on && !finding) wasOpen = more.open;
    if (on) more.open = true; else if (finding) more.open = wasOpen;
    finding = on;
    more.classList.toggle("finding", on);
    let n = 0;
    rows.forEach(r => { r.hidden = on && !wordsMatch(r.hay, q.value); if (!r.hidden) n++; });
    none.hidden = n > 0;
  }
  q.addEventListener("input", run);
  window.addEventListener("pageshow", run);   /* Back keeps what was typed */
})();
