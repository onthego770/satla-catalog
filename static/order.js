/* New Order and Review order (wireframe screens 7 and 8), for one customer.
   Rules, as approved:
   - cases (part of a case is a decimal such as 0.5) and, beside them, loose
     bottles (the owner, 2026-12-25): a bottle costs the price per case / the
     bottles per case; a product is on the order when either is above zero;
   - the price per case starts at what this customer paid last time, otherwise
     at the regular QuickBooks price; the salesman can type over it, and a
     picker offers Regular and Previous;
   - a product with no regular price in the customer's QuickBooks company
     cannot be added;
   - Copy Order copies products and quantities, not prices, and opens on Review;
   - nothing is saved on the server: the order lives in this browser tab until
     Send, and leaving with lines on it asks first. */
"use strict";
(function () {
  const {esc, norm, wordsMatch, load, save, photo, money} = window.Satla;
  const DATA = JSON.parse(document.getElementById("odata").textContent);
  const P = DATA.products, INFO = DATA.info;
  const bySku = Object.fromEntries(P.map(p => [p.sku, p]));
  const view = document.getElementById("view"), ovl = document.getElementById("overlay");
  const KEY = "satla.order.v1." + INFO.co + "." + INFO.id;
  const CATS = [["all", "All"], ["Wine", "Wine"], ["Spirits", "Spirits"], ["Liqueur & Aperitif", "Liqueurs & Aperitifs"], ["Sake", "Sake"], ["Ready-to-Drink", "Ready-to-Drink"], ["Beer", "Beer"]];
  /* The list shows every product, in three parts (the owner, 2026-12-25): the
     overdue and due soon ones (overdue first), then what this customer orders,
     most often first, then the rest. */
  const PARTS = ["Overdue and due soon", "Most frequently ordered", "All other products"];
  const part = p => p.st ? 0 : p.n ? 1 : 2;
  const late = p => p.st === INFO.overdue ? 0 : 1;
  P.forEach((p, i) => { p.i = i; });
  const LIST = P.slice().sort((a, b) => part(a) - part(b) || late(a) - late(b) || (b.n || 0) - (a.n || 0) || a.i - b.i);
  const sid = s => String(s).replace(/[^a-zA-Z0-9]+/g, "_");
  const r2 = n => Math.round(n * 100) / 100;
  const same = (a, b) => Math.abs(a - b) < 0.005;
  const plural = (n, one, many) => n + " " + (n === 1 ? one : many);
  P.forEach(p => { p.hay = norm([p.name, p.brand, p.grape, p.country, p.region, p.sku].join(" ")); });

  /* lines: {sku: {c: cases, b: loose bottles, p: price chosen or typed (absent = the default)}} */
  const S = {lines: {}, note: "", q: "", cat: "all", screen: "order", copied: null, label: null, skipped: [], dialog: false, leaving: false};

  const saved = load(KEY);
  if (saved && saved.lines) {
    for (const [sku, l] of Object.entries(saved.lines)) if (bySku[sku] && bySku[sku].reg != null) S.lines[sku] = l;
    S.note = saved.note || ""; S.copied = saved.copied || null; S.label = saved.label || null; S.skipped = saved.skipped || [];
  }
  if (INFO.copy) {                       /* Copy Order replaces whatever was on the screen */
    /* `label` instead of an invoice: the order was started from the customer page's due products */
    S.lines = {}; S.note = ""; S.copied = INFO.copy.doc || null; S.label = INFO.copy.label || null; S.skipped = [];
    for (const l of INFO.copy.lines) {
      const p = bySku[l.sku];
      if (p && p.reg != null && l.qty > 0) (S.lines[p.sku] = S.lines[p.sku] || {c: 0}).c = r2(S.lines[p.sku].c + l.qty);
      else if (l.name || l.sku) S.skipped.push(l.name || l.sku);
    }
    S.screen = "review";
    history.replaceState(null, "", location.pathname);      /* a reload must not copy again */
  }
  function keep() { save(KEY, {lines: S.lines, note: S.note, copied: S.copied, label: S.label, skipped: S.skipped}); }

  /* ---------- pricing ---------- */
  const startPrice = p => p.prev ? p.prev.p : p.reg;
  const linePrice = p => { const l = S.lines[p.sku]; return l && l.p != null ? l.p : startPrice(p); };
  const source = p => { const pc = linePrice(p); return p.prev && same(pc, p.prev.p) ? "prev" : same(pc, p.reg) ? "reg" : "typed"; };
  /* a line's quantity in cases, its loose bottles counted as part of a case */
  const bottles = p => { const l = S.lines[p.sku]; return p.bpc && l && l.b > 0 ? l.b : 0; };
  const qty = p => (S.lines[p.sku].c || 0) + (p.bpc ? bottles(p) / p.bpc : 0);
  const amount = p => r2(qty(p) * linePrice(p));
  const olines = () => P.filter(p => S.lines[p.sku] && qty(p) > 0).map(p =>
    ({p: p, c: S.lines[p.sku].c || 0, b: bottles(p), pc: linePrice(p), t: amount(p)}));
  const qtext = l => [l.c ? plural(l.c, "case", "cases") : "", l.b ? plural(l.b, "bottle", "bottles") : ""].filter(Boolean).join(" + ");
  const ototal = ls => ls.reduce((s, l) => s + l.t, 0);

  /* ---------- pieces ---------- */
  /* One product is one row across, like a line of a QuickBooks form (the owner,
     2026-12-25): Name / Item number / Pack / Qty / Price per case / Previous.
     Review adds Amount and Remove. On a narrow screen the row folds (catalog.css). */
  const COLS = ["Name", "Item number", "Pack", "Qty (cases)", "Qty (bottles)", "Price per case", "Previous"];
  const head = review => '<div class="ohead" aria-hidden="true">' + COLS.concat(review ? ["Amount", ""] : []).map((c, i) => "<span" + (i === 7 ? ' class="num"' : "") + ">" + c + "</span>").join("") + "</div>";
  function qtybox(p) {
    const l = S.lines[p.sku] || {}, id = sid(p.sku);
    return '<div class="c-qty" data-l="Cases"><input class="qin" type="number" min="0" step="0.5" inputmode="decimal" id="n-' + id + '" data-qty="' + esc(p.sku) + '" value="' + (l.c || 0) + '" aria-label="Cases of ' + esc(p.name) + '"></div>' +
      '<div class="c-qty" data-l="Bottles"><input class="qin" type="number" min="0" step="1" inputmode="numeric" id="b-' + id + '" data-bot="' + esc(p.sku) + '" value="' + (p.bpc ? l.b || 0 : "") + '"' +
      (p.bpc ? "" : ' disabled title="The bottles per case are not known: cases only"') + ' aria-label="Loose bottles of ' + esc(p.name) + '"></div>';
  }
  /* the price box, with a small arrow that offers the previous and the regular price */
  function pricebox(p) {
    const cur = linePrice(p), sel = source(p), id = sid(p.sku);
    return '<span class="pbox"><input class="pin" id="p-' + id + '" inputmode="decimal" data-price="' + esc(p.sku) + '" value="' + cur.toFixed(2) + '" aria-label="Price per case of ' + esc(p.name) + '">' +
      '<span class="pmore">▾<select id="ps-' + id + '" data-psel="' + esc(p.sku) + '" aria-label="Choose the regular or the previous price">' +
      (p.prev ? '<option value="prev"' + (sel === "prev" ? " selected" : "") + ">Previous " + money(p.prev.p) + " · " + esc(p.prev.d) + "</option>" : "") +
      '<option value="reg"' + (sel === "reg" ? " selected" : "") + ">Regular " + money(p.reg) + "</option>" +
      (sel === "typed" ? '<option value="typed" selected>Typed ' + money(cur) + "</option>" : "") + "</select></span></span>";
  }
  function orow(p, review) {
    const ok = p.reg != null, on = ok && S.lines[p.sku] && qty(p) > 0;
    return '<div class="orow' + (ok ? "" : " off") + (on && !review ? " on" : "") + '">' +
      '<div class="c-name">' + photo(p.sku, p.pv) + "<div><h4>" + esc(p.name) + (p.out ? ' <span class="tag out">OUT</span>' : "") + (p.st && !review ? ' <span class="tag s-' + esc(p.st) + '">' + esc(INFO.words[p.st]) + "</span>" : "") +
      '</h4><span class="meta">On hand: ' + (p.hand == null ? "unavailable" : esc(p.hand) + " cases") + (p.out ? " " + OUT : "") + (p.n && !review ? " · Ordered " + plural(p.n, "time", "times") : "") + "</span></div></div>" +
      '<div class="c-sku">' + esc(p.sku) + "</div>" +
      '<div class="c-pack">' + esc(p.pack || "") + "</div>" +
      (ok ? qtybox(p) +
            '<div class="c-price" data-l="Price per case">' + pricebox(p) + "</div>" +
            '<div class="c-prev" data-l="Previous">' + (p.prev ? money(p.prev.p) + ' <span class="meta">' + esc(p.prev.d) + "</span>" : '<span class="meta">None</span>') + "</div>"
          : '<div class="c-no">No ' + esc(INFO.state) + " price in QuickBooks: cannot be ordered</div>") +
      (review ? '<div class="c-amt num" data-l="Amount"><b>' + money(amount(p)) + '</b></div><div class="c-rm"><button class="link" type="button" data-rm="' + esc(p.sku) + '" aria-label="Remove ' + esc(p.name) + '">Remove</button></div>' : "") +
      "</div>";
  }
  const OUT = '<b class="outnote">Out of stock</b>';   /* beside on hand; the red OUT box is by the name */
  /* a customer whose SPIRITS field in QuickBooks says No: the server leaves the spirits out of the list */
  const who = '<span class="meta">' + esc(INFO.name) + ' <span class="st">' + INFO.co + "</span>" + (INFO.nospirits ? ' <span class="tag out">NO SPIRITS</span> No spirits license: spirits are not listed.' : "") + "</span>";

  /* ---------- screens ---------- */
  function orderScreen() {
    const res = LIST.filter(p => (S.cat === "all" || p.cat === S.cat) && wordsMatch(p.hay, S.q)), ls = olines();
    let h = '<div class="subbar"><div><button class="link" type="button" data-act="cancel">‹ Cancel</button><h2>New Order</h2>' + who + "</div></div>" +
      '<div class="wrap"><div class="pad"><div class="ord"><div class="col">' +
      '<div class="srow"><input class="inp" id="oq" type="search" placeholder="Search products to add" value="' + esc(S.q) + '" aria-label="Search products to add" enterkeyhint="search"></div>' +
      '<div class="chips" role="group" aria-label="Category">' + CATS.filter(k => !INFO.nospirits || k[0] === "all" || P.some(p => p.cat === k[0])).map(k => '<button class="chip" type="button" data-cat="' + esc(k[0]) + '" aria-pressed="' + (S.cat === k[0]) + '">' + k[1] + "</button>").join("") + "</div>" +
      '<div class="meta">' + plural(res.length, "product", "products") + "</div><div>";
    if (!res.length) h += '<div class="empty"><b>No products match.</b><br>Change the search or the category.</div>';
    else h += '<div class="otab">' + head(false) + PARTS.map((name, k) => {
      const rows = res.filter(p => part(p) === k);
      return rows.length ? '<h3 class="g1">' + name + ' <span class="meta">' + rows.length + "</span></h3>" + rows.map(p => orow(p, false)).join("") : "";
    }).join("") + "</div>";
    h += "</div></div>" +
      '<div class="box side"><h3>This order</h3>' + (ls.length ? ls.map(l => '<div class="sline"><span>' + esc(l.p.name) + '<br><span class="meta">' + qtext(l) + '</span></span><span class="num">' + money(l.t) + "</span></div>").join("") : '<p class="meta">No products added yet.</p>') + "</div>" +
      "</div></div></div>" +
      '<div class="foot"><span class="t">' + plural(ls.length, "line", "lines") + " · <b>" + money(ototal(ls)) + '</b></span><button class="btn pri" type="button" data-act="review"' + (ls.length ? "" : " disabled") + ">Review order</button></div>";
    return h;
  }
  function reviewScreen() {
    const ls = olines();
    let h = '<div class="subbar"><div><button class="link" type="button" data-act="add">‹ Add more products</button><h2>Review order</h2>' + who + "</div>" +
      '<button class="link" type="button" data-act="cancel">Cancel order</button></div><div class="wrap"><div class="pad">';
    if (S.copied || S.label) {
      h += '<div class="box" style="border-style:dashed"><span>' + (S.label ? "<b>" + esc(S.label) + ".</b> Each at this customer's usual quantity. Change or remove any line; each price is today's default and can be changed."
        : "<b>Copied from invoice " + esc(S.copied) + ".</b> Same products and quantities. Each price is today's default and can be changed.") + "</span>" +
        (S.skipped.length ? "<span>" + plural(S.skipped.length, "line was", "lines were") + " left out because the product is not in the catalog or cannot be ordered: " + esc(S.skipped.join("; ")) + ".</span>" : "") + "</div>";
    }
    if (ls.length) h += '<div class="otab rev">' + head(true) + ls.map(l => orow(l.p, true)).join("") + "</div>";
    if (!ls.length) h += '<div class="empty"><b>The order is empty.</b><br>Go back and add products.</div>';
    h += '<label class="field" for="onote"><span>Note to the office (optional)</span><textarea class="inp" id="onote" rows="2" maxlength="2000" placeholder="Delivery instructions, PO number">' + esc(S.note) + "</textarea></label>" +
      '<div class="box"><h3>Where this order goes</h3><dl class="kv"><dt>To</dt><dd>' + esc(INFO.to) + "</dd><dt>Copy</dt><dd>" + esc(INFO.me) + " (you)</dd><dt>Saved?</dt><dd>No. The email is the order.</dd></dl></div></div></div>" +
      '<div class="foot"><span class="t">Total <b>' + money(ototal(ls)) + '</b></span><button class="btn pri" type="button" data-act="send"' + (ls.length ? "" : " disabled") + ">Send order</button></div>";
    return h;
  }

  function render() {
    const ae = document.activeElement, fid = ae && ae.id, caret = fid === "oq" ? [ae.selectionStart, ae.selectionEnd] : null;
    dirty = false;
    view.innerHTML = S.screen === "review" ? reviewScreen() : orderScreen();
    ovl.innerHTML = S.dialog ? '<div class="overlay"><div class="dialog" role="alertdialog" aria-label="Discard this order?"><b>Discard this order?</b><span>It has not been sent and it is not saved. Leaving now loses it.</span><div class="acts"><button class="btn" type="button" data-act="keep">Keep working</button><button class="btn pri" type="button" data-act="discard">Discard</button></div></div></div>' : "";
    if (fid) { const e = document.getElementById(fid); if (e) { e.focus({preventScroll: true}); if (caret) try { e.setSelectionRange(caret[0], caret[1]); } catch (x) { /* no caret */ } } }
    keep();
  }
  function go(screen) { S.screen = screen; render(); window.scrollTo(0, 0); }
  const line = sku => S.lines[sku] || (S.lines[sku] = {c: 0});

  document.addEventListener("click", e => {
    const t = e.target.closest("button"); if (!t) return;
    const d = t.dataset;
    if (d.rm) { delete S.lines[d.rm]; render(); }
    else if (d.cat) { S.cat = d.cat; render(); }
    else if (d.act === "review") go("review");
    else if (d.act === "add") go("order");
    else if (d.act === "cancel") { if (olines().length) { S.dialog = true; render(); } else leave(); }
    else if (d.act === "keep") { S.dialog = false; render(); }
    else if (d.act === "discard") leave();
    else if (d.act === "send") send(t);
  });
  document.addEventListener("input", e => {
    const t = e.target;
    if (t.id === "oq") { S.q = t.value; render(); }
    else if (t.id === "onote") { S.note = t.value; keep(); }
  });
  /* Cases and prices are taken when the field is left, so typing "0.5" is not
     interrupted half way. The redraw that follows is described at settle(). */
  document.addEventListener("change", e => {
    const t = e.target, d = t.dataset || {};
    if (d.qty) { line(d.qty).c = Math.max(0, r2(+t.value || 0)); settle(); }
    else if (d.bot) { line(d.bot).b = Math.max(0, Math.round(+t.value || 0)); settle(); }
    else if (d.price) {
      const v = parseFloat(String(t.value).replace(/[^0-9.]/g, ""));
      if (isFinite(v) && v >= 0) line(d.price).p = r2(v);
      settle();
    } else if (d.psel) {
      const p = bySku[d.psel];
      if (t.value === "reg") line(p.sku).p = p.reg; else if (t.value === "prev" && p.prev) line(p.sku).p = p.prev.p;
      render();
    }
  });

  /* A field's change arrives when the finger goes down on the next thing. Redrawing
     at that moment would replace the button being pressed and lose the tap, so the
     redraw waits until the finger is up. */
  let down = false, dirty = false;
  function settle() {
    keep();
    if (down) dirty = true;
    /* Not at once: when the change comes from moving to the next field (Tab, or the
       keyboard's Next), wait until that field has the cursor so the redraw can put
       the cursor back in it. */
    else setTimeout(render, 0);
  }
  document.addEventListener("pointerdown", () => { down = true; }, true);
  ["pointerup", "pointercancel"].forEach(n => document.addEventListener(n, () => {
    down = false;
    setTimeout(() => { if (dirty) { dirty = false; render(); } }, 0);
  }, true));

  function leave() {
    S.leaving = true;
    try { sessionStorage.removeItem(KEY); } catch (x) { /* nothing stored */ }
    location.href = INFO.back;
  }
  function send(button) {
    const ls = olines(); if (!ls.length) return;
    button.disabled = true; button.textContent = "Sending…";
    S.leaving = true;
    document.getElementById("sendorder").value = JSON.stringify({nonce: INFO.nonce, note: S.note, lines: ls.map(l => ({sku: l.p.sku, cases: l.c, bottles: l.b, price: l.pc}))});
    document.getElementById("sendform").submit();
  }
  window.addEventListener("beforeunload", e => { if (!S.leaving && olines().length) { e.preventDefault(); e.returnValue = ""; } });
  /* Coming back with the browser's Back button after a send: start clean. */
  window.addEventListener("pageshow", e => { if (e.persisted) location.reload(); });

  render();
})();
