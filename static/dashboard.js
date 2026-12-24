/* Admin > Dashboard (the owner, 2026-12-17): a Sales card and a money box for each
   state and for KOVAL, and one for all of Satla Spirits. The figures come from the
   server; the Sales cards are drawn by static/salescard.js. One choice on top,
   "This month" / "Year to date" (the same one the customers page keeps), sets every
   card, KOVAL's profit and loss and the small print under the Satla total. */
"use strict";
(function () {
  const {esc, load, save, money} = window.Satla;
  const data = document.getElementById("ddata"), ALL = JSON.parse(data.textContent);
  const PNL = JSON.parse(data.dataset.pnl), LEAN = JSON.parse(data.dataset.lean);
  const pick = document.getElementById("salespan"), SKEY = "satla.sales.span";
  const cases = n => n.toLocaleString("en-US", {maximumFractionDigits: 2});
  /* KOVAL's profit and loss for the month or the year so far, under the line in
     its money box like the others (the owner, 2026-12-18): its sales, the three
     expenses, what is left for the goods, and what Satla keeps (catalog_insight.channel_months()) */
  function pnl(p, span) {
    if (!p) return '<h3>Profit and loss</h3><span class="meta">No sales ' + (span === "ytd" ? "this year" : "this month") + " yet.</span>";
    const fig = (name, value, cls) => '<div class="fig"><h3>' + name + "</h3><b" + (cls ? ' class="' + cls + '"' : "") + ">" + value + "</b></div>";
    const missing = span === "ytd" ? (p.mmk_missing || []) : (p.mmk == null ? ["the month"] : []);
    const notes = ["Profit: the handling fee on " + cases(p.cases) + " cases", p.il_estimate ? "the Illinois tax is an estimate until the month is reconciled" : "", missing.length ? "MMK’s statement for " + missing.join(", ") + " is not in yet" : ""].filter(Boolean);
    return '<h3>Profit and loss · ' + esc(p.label) + (p.settled ? "" : " so far") + "</h3>" +
      fig("Sales", money(p.sales)) + fig("Cook and Chicago tax", "−" + money(p.city_tax)) +
      fig("Illinois tax" + (p.il_estimate ? " (estimate)" : ""), p.il_tax == null ? "not known" : "−" + money(p.il_tax)) +
      fig("MMK fees", span !== "ytd" && p.mmk == null ? "not known" : "−" + money(p.mmk || 0)) +
      fig("Cost of goods" + (p.settled ? "" : " (will change)"), "−" + money(p.cogs)) + fig("Profit", money(p.profit)) +
      '<span class="meta small">' + esc(notes.join("; ")) + ".</span>";
  }
  /* Under Past due in each money box (the owner, 2026-12-18): a line, then the
     company's profit and loss from its own books (catalog_insight.company_pnl()).
     The company that carries KOVAL shows what was taken out for it; the Satla box
     is the companies' added up, with KOVAL's own profit and loss. */
  const BOOKS = JSON.parse(data.dataset.books), CHANNEL = data.dataset.channel;
  const signed = n => (n < 0 ? "−" : "") + money(Math.abs(n));
  function books(key, span) {
    if (key === CHANNEL) return pnl(PNL[span], span);
    const b = BOOKS[key];
    if (!b) return '<h3>Profit and loss</h3><span class="meta">Not read from QuickBooks yet.</span>';
    const p = b[span], out = b.without && b.without[span];
    const fig = (name, value, cls) => '<div class="fig"><h3>' + name + "</h3><b" + (cls ? ' class="' + cls + '"' : "") + ">" + value + "</b></div>";
    const less = out ? [["sales", out.income], ["cost of goods", out.cogs], ["Illinois tax", out.tax], ["MMK fees", out.mmk]].filter(x => x[1]).map(x => x[0] + " " + money(x[1])).join(", ") : "";
    return '<h3>Profit and loss · ' + (span === "ytd" ? "the year so far" : "this month so far") + '</h3>' +
      fig("Income", signed(p.income)) + fig("Cost of goods", "−" + signed(p.cogs)) + fig("Gross profit", signed(p.gross), p.gross < 0 ? "stop" : "") +
      fig("Expenses", "−" + signed(p.expenses)) + (Math.abs(p.other) > 0.004 ? fig("Other income and expenses", signed(p.other)) : "") +
      fig("Net income", signed(p.net), p.net < 0 ? "stop" : "") +
      (key === "all" ? '<span class="meta small">The companies’ own books with ' + esc(CHANNEL) + " taken out, and " + esc(CHANNEL) + "’s profit and loss added.</span>" :
        less ? '<span class="meta small">Without ' + esc(CHANNEL) + ": " + esc(less) + " taken out.</span>" : "");
  }
  /* Under the profit and loss (the owner, 2026-12-18): where the company stands
     today, from its Balance Sheet in QuickBooks (catalog_insight.balance()).
     It does not follow the month / year choice. */
  const SHEETS = JSON.parse(data.dataset.balance);
  function sheet(key) {
    const b = SHEETS[key];
    if (!b) return "";
    const fig = (name, value, cls) => '<div class="fig' + (cls ? " " + cls : "") + '"><h3>' + name + "</h3><b" + (value < 0 ? ' class="stop"' : "") + ">" + signed(value) + "</b></div>";
    return '<h3>Balance sheet · today</h3>' +
      fig("Cash in the bank", b.cash) + fig("Customers owe", b.receivable) + fig("Inventory", b.inventory) + fig("Other assets", b.other_assets) +
      fig("Total assets", b.assets, "sum") +
      fig("Suppliers are owed", b.payable) + fig("Credit cards", b.cards) + fig("Loans and other debts", b.loans) +
      fig("Total debts", b.debts, "sum") + fig("What is left (equity)", b.equity, "sum");
  }
  // Refresh now: show that it is working while the page waits for QuickBooks
  const fresh = document.querySelector(".dashhead .fresh");
  if (fresh) fresh.addEventListener("submit", () => { fresh.classList.add("busy"); fresh.querySelector("button").textContent = "Reading QuickBooks…"; });
  function draw() {
    const span = pick.value === "ytd" ? "ytd" : "month";
    document.querySelectorAll("[data-sales]").forEach(e => { e.innerHTML = window.Satla.salesCard(ALL[e.dataset.sales], span); });
    document.querySelectorAll("[data-profit]").forEach(e => { e.innerHTML = books(e.dataset.profit, span); });
    document.querySelectorAll("[data-books]:not(script)").forEach(e => { e.innerHTML = sheet(e.dataset.books); });
    document.getElementById("lean").textContent = "With KOVAL at its profit only: " + money(LEAN[span]);
  }
  if (load(SKEY) === "ytd") pick.value = "ytd";
  pick.addEventListener("change", () => { save(SKEY, pick.value); draw(); });
  draw();
})();
