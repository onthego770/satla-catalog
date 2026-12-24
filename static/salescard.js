/* The Sales card (the owner, 2026-12-15): sales for a month or the year to date,
   each against the same days before. The figures come from the server
   (catalog_insight.sales()); this only draws them: the month as running totals
   day by day (this month, last month, the same month last year), the year as a
   pair of bars for each month. Shared by the customers page (static/customers.js)
   and Admin > Dashboard (static/dashboard.js):

     Satla.salesCard(D, span)   the card's HTML for one set of figures;
                                span "month" or "ytd" */
"use strict";
(function () {
  const {esc, money} = window.Satla;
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
  function month(D) {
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
  function ytd(D) {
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
  window.Satla.salesCard = (D, span) => span === "ytd" ? ytd(D) : month(D);
})();
