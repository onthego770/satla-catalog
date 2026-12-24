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

/* "What they buy" (the owner, 2026-12-17). The page holds every row; this shows
   the first 8 with a "Show all" button, a search box that narrows the list, and
   a tick box that adds the discontinued items (what the state no longer lists).
   Each row carries its words in data-hay (name, item number, brand, grape,
   country, region, category, size, status); every word typed must match, as on
   the catalog. While something is typed the whole list is searched. The place
   number counts the rows in play: with the discontinued ones when they are shown. */
(function () {
  const box = document.getElementById("buys");
  if (!box) return;
  const {norm, wordsMatch, load, save} = window.Satla;
  const q = document.getElementById("bq"), gone = document.getElementById("bgone");
  const more = document.getElementById("bmore"), note = document.getElementById("bqnone");
  const rows = [...box.querySelectorAll(".brow")], FIRST = 8, GKEY = "satla.buys.gone";
  rows.forEach(r => { r.hay = norm(r.dataset.hay); r.old = r.classList.contains("gone"); r.rk = r.querySelector(".rk"); r.own = r.rk.textContent; });
  let all = false;
  if (gone) gone.checked = !!load(GKEY);       /* kept for the browser tab, from customer to customer */
  function run() {
    const on = q.value.trim() !== "", withGone = !!(gone && gone.checked);
    const hit = rows.filter(r => !on || wordsMatch(r.hay, q.value));
    const list = hit.filter(r => withGone || !r.old), cut = on || all ? list.length : FIRST;
    rows.forEach(r => { r.hidden = true; });
    list.forEach((r, i) => { r.hidden = i >= cut; r.rk.textContent = withGone ? r.rk.dataset.all : r.own; });
    more.hidden = on || list.length <= FIRST;
    more.textContent = all ? "Show the first " + FIRST + " only" : "Show all " + list.length + " products";
    /* a search that matches discontinued items while they are not shown says so */
    const held = hit.length - list.length;
    const tick = held ? '<button class="link" type="button" id="bheld">' + held + (list.length ? " more in" : " in") + " discontinued items</button>" : "";
    note.hidden = list.length > 0 && !(on && held);
    note.innerHTML = on ? (list.length ? tick : "No product they " + (withGone ? "ever bought" : "buy today") + " matches. " + (tick || "Change the search.")) : "Everything this customer bought is discontinued. " + tick;
  }
  q.addEventListener("input", run);
  more.addEventListener("click", () => { all = !all; run(); });
  if (gone) gone.addEventListener("change", () => { save(GKEY, gone.checked); run(); });
  note.addEventListener("click", e => { if (e.target.id === "bheld") { gone.checked = true; save(GKEY, true); run(); } });
  window.addEventListener("pageshow", run);   /* Back keeps what was typed */
})();
