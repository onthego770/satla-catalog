/* Customers screen: search by business name or city. The page holds one state's
   customers: the state the header switch is on (for a salesman, only their own).
   Each row shows how long ago the customer last ordered and, when the customer
   is past its usual gap between orders, a mark (worked out on the server:
   catalog_insight.py). "Needs attention first" puts those on top. Under it: what
   the customer owes and how much of that is past due (from the last QuickBooks read).
   The Active | Inactive switch on top (the owner, 2026-12-17) shows one or the
   other: Inactive is a customer that owes nothing and has not ordered for 2 years
   (`off`, worked out on the server: catalog_insight.inactive()). The search looks
   through the side shown and says when the other side has matches too. */
"use strict";
(function () {
  const {esc, norm, wordsMatch, load, save, money} = window.Satla;
  const C = JSON.parse(document.getElementById("cdata").textContent);
  const view = document.getElementById("view");
  const KEY = "satla.customers.v2." + document.body.dataset.state;
  C.forEach(c => { c.hay = norm(c.name + " " + c.city); });
  const saved = load(KEY) || {};
  const S = {q: saved.q || "", sort: ["due", "open", "late"].includes(saved.sort) ? saved.sort : "az", off: saved.off ? 1 : 0};
  if (S.off && S.sort !== "due") S.sort = "az";
  const N = [C.filter(c => !c.off).length, C.filter(c => c.off).length], SIDE = ["Active", "Inactive"];
  const WORDS = JSON.parse(view.dataset.words || "{}");
  const ago = d => d === 0 ? "today" : d === 1 ? "yesterday" : d < 60 ? d + " days ago" : d < 730 ? Math.round(d / 30.44) + " months ago" : "over 2 years ago";
  /* overdue, then due soon, then lapsed, then on track, then no orders; inside each, the
     most recent buyer first (a weekly customer two weeks late comes before a yearly one) */
  const byNeed = (a, b) => (a.rank == null ? 9 : a.rank) - (b.rank == null ? 9 : b.rank) || (a.days || 0) - (b.days || 0) || a.name.localeCompare(b.name);
  /* what the customer owes in all (QuickBooks' balance) and the part of it on invoices
     past their due date; nothing when the customer owes nothing */
  const isOpen = c => c.open > 0 || c.bal > 0.004 || c.late > 0.004;
  function owes(c) {
    if (!(c.bal > 0.004)) return c.bal < -0.004 ? '<br><span class="meta">Credit ' + money(-c.bal) + "</span>" : "";
    return '<br><span class="meta">Owes ' + money(c.bal) + "</span>" + (c.late > 0.004 ? ' <span class="late">' + money(c.late) + " past due</span>" : "");
  }
  function end(c) {
    return '<span class="end">' + (c.flag && c.flag !== "ok" ? '<span class="tag s-' + c.flag + '">' + esc(WORDS[c.flag]) + "</span><br>" : "") + '<span class="meta">' + (c.days == null ? "No orders in 2 years" : "Last order " + ago(c.days)) + "</span>" + owes(c) + "</span>";
  }

  function html() {
    /* "Open" and "Past Due" (the owner, 2026-12-15) are filters: Open lists only the
       customers with an open invoice (the past-due ones included), Past Due only those
       with something past due. "A to Z" and "Needs attention first" list everyone. */
    const pick = S.sort === "open" ? isOpen : S.sort === "late" ? c => c.late > 0.004 : () => true;
    const side = C.filter(c => !c.off === !S.off);
    const list = side.filter(c => pick(c) && wordsMatch(c.hay, S.q));
    /* the same search on the other side, so a customer filed there is not "missing" */
    const other = S.q.trim() ? C.filter(c => !c.off !== !S.off && wordsMatch(c.hay, S.q)).length : 0;
    const there = other ? '<button class="link" type="button" data-off="' + (S.off ? 0 : 1) + '">' + other + (list.length ? " more in " : " in ") + SIDE[S.off ? 0 : 1] + "</button>" : "";
    const sorts = [["az", "A to Z"], ["due", "Needs attention first"]].concat(S.off ? [] : [["open", "Open (" + C.filter(isOpen).length + ")"], ["late", "Past Due (" + C.filter(c => c.late > 0.004).length + ")"]]);
    if (S.sort === "due") list.sort(byNeed);
    /* Open: who owes the most first. Past Due: the most past due first. */
    if (S.sort === "open") list.sort((a, b) => (b.bal || 0) - (a.bal || 0) || a.name.localeCompare(b.name));
    if (S.sort === "late") list.sort((a, b) => (b.late || 0) - (a.late || 0) || (b.bal || 0) - (a.bal || 0) || a.name.localeCompare(b.name));
    let h = '<div class="seg" role="group" aria-label="Active or inactive customers">' + SIDE.map((w, i) => '<button type="button" data-off="' + i + '" aria-pressed="' + (!S.off === !i) + '">' + w + " (" + N[i] + ")</button>").join("") + "</div>" +
      '<div class="srow"><input class="inp" id="cq" type="search" placeholder="Search customers by name or city" value="' + esc(S.q) + '" aria-label="Search customers" enterkeyhint="search"></div>' +
      '<div class="count"><span class="meta">' + list.length + " of " + side.length + " " + SIDE[S.off].toLowerCase() + " customers" + (there ? " · " + there : "") + '</span><span class="chips" role="group" aria-label="Order of the list">' +
      sorts.map(k => '<button class="chip" type="button" data-sort="' + k[0] + '" aria-pressed="' + (S.sort === k[0]) + '">' + k[1] + "</button>").join("") + "</span></div>";
    /* a salesman sees only the customers with their name in QuickBooks' SALESMAN field */
    if (!C.length && view.dataset.mine) return h + '<div class="empty"><b>No customers in this state are under your name.</b><br>A customer shows here when its SALESMAN field in QuickBooks is your name. Ask the office if one is missing.</div>';
    if (!C.length) return h + '<div class="empty"><b>No customers have been read yet.</b><br>They are read from QuickBooks every 30 minutes.</div>';
    if (!side.length) return h + '<div class="empty"><b>No ' + SIDE[S.off].toLowerCase() + " customers.</b><br>" + (S.off ? "A customer is filed here when it owes nothing and has not ordered for 2 years." : "Every customer here owes nothing and has not ordered for 2 years: see Inactive.") + (there ? "<br>" + there : "") + "</div>";
    if (!list.length && !S.q) return h + '<div class="empty"><b>' + (S.sort === "late" ? "No customer has a past-due invoice." : "No customer has an open invoice.") + "</b></div>";
    if (!list.length) return h + '<div class="empty"><b>No ' + SIDE[S.off].toLowerCase() + " customers match.</b><br>" + (there || "Check the spelling.") + "</div>";
    return h + '<div class="list">' + list.map(c => '<a class="rowbtn" href="/customer/' + c.co + "/" + encodeURIComponent(c.id) + '"><b>' + esc(c.name) + '</b><span class="meta">' + esc([c.city, c.st].filter(Boolean).join(", ") || "No address in QuickBooks") + "</span>" + end(c) + "</a>").join("") + "</div>";
  }
  function render() {
    const ae = document.activeElement, keepFocus = ae && ae.id === "cq", caret = keepFocus ? [ae.selectionStart, ae.selectionEnd] : null;
    view.innerHTML = html();
    if (keepFocus) { const e = document.getElementById("cq"); e.focus({preventScroll: true}); try { e.setSelectionRange(caret[0], caret[1]); } catch (x) { /* no caret */ } }
    remember();
  }
  function remember() { save(KEY, {q: S.q, sort: S.sort, off: S.off, scroll: window.scrollY}); }
  /* the switch (and "3 more in Inactive"): Open and Past Due exist on Active only */
  document.addEventListener("click", e => { const t = e.target.closest("button[data-off]"); if (t) { S.off = +t.dataset.off; if (S.off && (S.sort === "open" || S.sort === "late")) S.sort = "az"; render(); } });
  document.addEventListener("click", e => { const t = e.target.closest("button[data-sort]"); if (t) { S.sort = t.dataset.sort; render(); } });
  document.addEventListener("input", e => { if (e.target.id === "cq") { S.q = e.target.value; render(); } });
  window.addEventListener("pagehide", remember);
  render();
  if (saved.scroll) window.scrollTo(0, saved.scroll);

  /* The Sales box above the list (the owner, 2026-12-15): sales to the signed-in
     person's customers, this month or the year to date, each against the same days
     before. The figures come from the server (catalog_insight.sales()); this only
     draws them: the month as running totals day by day (this month, last month,
     the same month last year), the year as a pair of bars for each month. */
  const sbox = document.getElementById("sales"), pick = document.getElementById("salespan");
  if (!sbox) return;
  /* ALL holds the figures for each choice of "whose": one for a salesman; for an
     admin everyone and each salesman (the owner, 2026-12-16), picked in #saleswho */
  const sdata = document.getElementById("sdata"), ALL = JSON.parse(sdata.textContent), whose = document.getElementById("saleswho");
  let D = ALL[sdata.dataset.start];
  const SKEY = "satla.sales.span", WKEY = "satla.sales.who";
  const short = n => n >= 999500 ? "$" + (n / 1e6).toFixed(1) + "M" : n >= 1000 ? "$" + Math.round(n / 1000) + "k" : "$" + Math.round(n);
  const W = 320, H = 120, L = 34, R = 6, T = 8, B = 16;   /* the drawing and its margins */
  function versus(c, words) {
    if (c.change == null) return '<div class="cmp">' + esc(words) + ": " + money(c.same) + "</div>";
    return '<div class="cmp"><b class="' + (c.change < 0 ? "dn" : "up") + '">' + (c.change < 0 ? "▼ " : "▲ ") + Math.abs(c.change) + "%</b> vs " + esc(words) + " (" + money(c.same) + ")</div>";
  }
  function frame(top, inner, label) {   /* the scale's two lines and the drawing inside them */
    return '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="' + esc(label) + '">' +
      '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + T + '" y2="' + T + '" stroke="var(--fill)"/><line x1="' + L + '" x2="' + (W - R) + '" y1="' + (H - B) + '" y2="' + (H - B) + '" stroke="var(--line)"/>' +
      '<text x="' + (L - 4) + '" y="' + (T + 4) + '" text-anchor="end">' + short(top) + '</text><text x="' + (L - 4) + '" y="' + (H - B + 3) + '" text-anchor="end">$0</text>' + inner + "</svg>";
  }
  function month() {
    const m = D.month, p = m.pace, top = Math.max(1, ...p.now, ...p.last, ...p.year);
    const x = d => L + (d - 1) / 30 * (W - L - R), y = v => H - B - Math.max(0, v) / top * (H - T - B);
    const line = (run, style) => '<polyline fill="none" ' + style + ' points="' + [[1, 0]].concat(run.map((v, i) => [i + 1, v])).map(q => x(q[0]).toFixed(1) + "," + y(q[1]).toFixed(1)).join(" ") + '"/>';
    const days = "the first " + m.days + (m.days === 1 ? " day" : " days") + " of ";
    return '<div class="big">' + money(m.now) + '</div><span class="meta">' + esc(m.label) + " so far</span>" +
      versus(m.last, days + m.last.label) + versus(m.year, days + m.year.label) +
      frame(top, line(p.year, 'stroke="var(--mute)" stroke-width="1.5" stroke-dasharray="2 3"') + line(p.last, 'stroke="var(--line)" stroke-width="2.5"') + line(p.now, 'stroke="var(--ink)" stroke-width="2.5"') +
        '<circle cx="' + x(m.days).toFixed(1) + '" cy="' + y(m.now).toFixed(1) + '" r="3.5" fill="var(--ink)"/>' +
        [1, 10, 20, 30].map(d => '<text x="' + x(d).toFixed(1) + '" y="' + (H - 4) + '" text-anchor="middle">' + d + "</text>").join(""),
        "Sales day by day: " + m.label + " against " + m.last.label + " and " + m.year.label) +
      '<div class="key"><span><i></i>' + esc(m.label) + '</span><span><i class="k-last"></i>' + esc(m.last.label) + " (" + money(m.last.full) + ')</span><span><i class="k-year"></i>' + esc(m.year.label) + " (" + money(m.year.full) + ")</span></div>";
  }
  function ytd() {
    const t = D.ytd, top = Math.max(1, ...t.months.map(m => Math.max(m.now, m.before)));
    const slot = (W - L - R) / 12, bw = slot * 0.36, h = v => Math.max(0, v) / top * (H - T - B);
    const bars = t.months.map((m, i) => {
      const x0 = L + i * slot + slot * 0.12, tip = m.label + ": " + (i < t.upto ? money(m.now) + " (" + (t.year - 1) + ": " + money(m.before) + ")" : (t.year - 1) + ": " + money(m.before));
      return "<g><title>" + esc(tip) + '</title><rect x="' + x0.toFixed(1) + '" y="' + (H - B - h(m.before)).toFixed(1) + '" width="' + bw.toFixed(1) + '" height="' + h(m.before).toFixed(1) + '" fill="var(--line)"/>' +
        (i < t.upto ? '<rect x="' + (x0 + bw + 1).toFixed(1) + '" y="' + (H - B - h(m.now)).toFixed(1) + '" width="' + bw.toFixed(1) + '" height="' + h(m.now).toFixed(1) + '" fill="var(--ink)"' + (i === t.upto - 1 ? ' fill-opacity=".55"' : "") + "/>" : "") +
        '<text x="' + (x0 + bw + 0.5).toFixed(1) + '" y="' + (H - 4) + '" text-anchor="middle">' + m.label[0] + "</text></g>";
    }).join("");
    return '<div class="big">' + money(t.now) + '</div><span class="meta">' + t.year + " so far</span>" +
      versus({change: t.change, same: t.before}, "the same days of " + (t.year - 1)) +
      frame(top, bars, "Sales by month: " + t.year + " against " + (t.year - 1)) +
      '<div class="key"><span><i></i>' + t.year + '</span><span><i class="k-last"></i>' + (t.year - 1) + "</span><span>" + esc(t.months[t.upto - 1].label) + " is not over yet</span></div>";
  }
  function drawSales() { sbox.innerHTML = pick.value === "ytd" ? ytd() : month(); }
  if (load(SKEY) === "ytd") pick.value = "ytd";
  pick.addEventListener("change", () => { save(SKEY, pick.value); drawSales(); });
  if (whose) {
    const w = load(WKEY);
    if (w != null && ALL[w]) { whose.value = w; D = ALL[w]; }
    whose.addEventListener("change", () => { save(WKEY, whose.value); D = ALL[whose.value]; drawSales(); });
  }
  drawSales();
})();
