/* Catalog screen: search, browse menu, filters, product grid.
   The behaviour is the approved wireframe's (wireframes/index.html), moved here
   with real data: every search word must match, accents are ignored; within one
   filter any ticked value matches, across filters all must match; the country
   filter has no region level under it (the owner, 2026-11-15: "Country is
   enough"); a blank field means unknown, not "no"; products are listed by
   brand then name. No prices on this screen. */
"use strict";
(function () {
  const P = JSON.parse(document.getElementById("pdata").textContent);
  const view = document.getElementById("view"), ovl = document.getElementById("overlay");
  const {esc, norm, wordsMatch, load, save: store} = window.Satla;
  const sid = s => String(s).replace(/[^a-zA-Z0-9]+/g, "_");

  P.forEach(p => {
    p.hay = norm([p.name, p.brand, p.grape, p.country, p.region, p.sku, document.body.dataset.list ? p.cat : "", p.more].join(" "));
    p.grapes = p.grape ? p.grape.split(/\s*,\s*/) : [];
  });
  P.sort((a, b) => norm(a.brand + a.name).localeCompare(norm(b.brand + b.name)));
  const BY = Object.fromEntries(P.map(p => [p.sku, p]));

  /* ---------- menu and filters (agreed 2026-10-29) ---------- */
  const MENU = [["all", "All"], ["wine", "Wine"], ["spirits", "Spirits"], ["liq", "Liqueurs & Aperitifs"], ["sake", "Sake"], ["rtd", "Ready-to-Drink"], ["beer", "Beer"], ["brands", "Brands (A–Z)"], ["countries", "Countries"], ["mev", "Mevushal"], ["kfp", "Kosher for Passover"], ["new", "New Arrivals"]];
  /* A price list (the Meat list; the server marks the page): its items are not
     drinks, so the menu is All, the list's own sections (each item's category,
     A to Z) and Brands; the stock and bottle-size filters are left out. */
  const LIST = !!document.body.dataset.list;
  const SECTION = "sec:";
  if (LIST) {
    P.sort((a, b) => a.n - b.n);                 /* the list's own order, section by section */
    const sections = [...new Set(P.map(p => p.cat).filter(Boolean))];
    MENU.splice(0, MENU.length, ["all", "All"], ...sections.map(s => [SECTION + s, s]), ["brands", "Brands (A–Z)"]);
  }
  /* Items the state sells that have no catalog entry yet (marked x by the server). */
  if (P.some(p => p.x)) MENU.push(["nocat", "Not in catalog"]);
  const SUB = {wine: ["Red", "White", "Rosé", "Sparkling", "Orange", "Dessert & Fortified"], spirits: ["Tequila", "Whiskey", "Gin", "Vodka", "Brandy & Cognac"]};
  const ml = s => { const m = /([\d.]+)\s*(ml|l)/i.exec(s || ""); return m ? parseFloat(m[1]) * (m[2].toLowerCase() === "l" ? 1000 : 1) : 0; };
  const FG = [
    {k: "stock", label: "Stock", get: p => [p.out ? "" : "In stock only"]},   /* the owner, 2026-11-17 */
    {k: "country", label: "Country", get: p => [p.country]},
    {k: "brand", label: "Brand / producer", get: p => [p.brand]},
    {k: "grape", label: "Grape / base", get: p => p.grapes},
    {k: "sweet", label: "Sweetness", get: p => [p.sweet], ord: ["Dry", "Semi-Dry", "Semi-Sweet", "Sweet"]},
    {k: "mev", label: "Mevushal", get: p => [p.mev], ord: ["Yes", "No"]},
    {k: "kfp", label: "Kosher for Passover", get: p => [p.kfp]},
    {k: "org", label: "Organic", get: p => [p.org]},
    {k: "size", label: "Bottle size", get: p => [p.size], cmp: (a, b) => ml(a) - ml(b)},
    {k: "vint", label: "Vintage", get: p => [p.vint], cmp: (a, b) => (a === "NV") - (b === "NV") || b.localeCompare(a)}
  ];
  /* A price list's own filters (the owner, 2026-12-24: "add the filter buttons
     for the new fields on the MEAT page"; 2026-12-27: "turn to a ddlb where
     default is "All", and they are on a row directly below the filters instead
     of stacked"): ONE row under the category buttons with a drop-down for each
     field some item has a value in (filterRowsHTML()). A drop-down holds All
     or one value; the drop-downs narrow each other (CHK and Frozen). */
  const LIST_FG = [
    {k: "hech", label: "Hechsher", get: p => [p.h]},
    {k: "by", label: "", get: p => [p.by]},                /* its one button reads "Beis Yosef" */
    {k: "cut", label: "Sub Category", get: p => [p.cut]},
    {k: "ff", label: "Condition", get: p => [p.ff], ord: ["Fresh", "Frozen", "Dry"]},
    {k: "pk", label: "Packaging", get: p => [p.pk]}
  ];
  if (LIST) FG.push(...LIST_FG);
  const isListF = k => LIST_FG.some(g => g.k === k);
  const blankF = () => ({stock: [], country: [], brand: [], grape: [], sweet: [], mev: [], kfp: [], org: [], size: [], vint: [], hech: [], by: [], cut: [], ff: [], pk: []});

  /* ---------- state: kept for the browser tab, so "Back to results" returns
     to the same search, menu, filters and scroll position ---------- */
  const KEY = "satla.catalog.v2." + document.body.dataset.state;   /* each state keeps its own search and filters */
  const wideQuery = window.matchMedia("(min-width:700px)");
  /* The menu buttons add up (the owner, 2026-11-22, on the Meat page: "other
     than "All" ... all the other buttons can be accummulated"; 2026-11-26:
     "enable this same functionality for the FL and IL"). `picks` holds the
     buttons pressed; none pressed is All. The kinds of product (a list's
     sections; Wine, Spirits ...) widen what is shown: any of them. Mevushal
     and Kosher for Passover narrow it: each must hold. `subs` holds the types
     pressed under Wine and under Spirits, which add up the same way. The
     other buttons (All, Brands, Countries, New Arrivals) are views of their
     own: `menu`. */
  const KIND = {wine: "Wine", spirits: "Spirits", liq: "Liqueur & Aperitif", sake: "Sake", rtd: "Ready-to-Drink", beer: "Beer"};
  const NARROW = {mev: p => p.mev === "Yes", kfp: p => p.kfp === "Yes"};
  const isPick = k => k.startsWith(SECTION) || k in KIND || k in NARROW || k === "nocat";
  /* Group by (the owner, 2026-12-10: "Group by Region (Israel, France,
     Spain)", "Group by type", "Group by Wineries", and "I'd like to see all of
     Adir's Red, then Gondola's Red, etc. Not just a blob of all red wines ...
     maybe we can go two levels deep?"). Under each kind of product (Wine,
     Spirits ...) the items stand under `g1`, and inside it under `g2`; the
     one of the three not chosen orders the items inside that. THEN: what may
     follow each first choice (Winery then Country: his "NO"). The PDF prints
     the same order: it is sent the items as sorted here. */
  const GROUPS = {type: "Type", country: "Country", brand: "Winery / Brand"};
  /* "az" (the owner, 2026-12-10: add "Alphabetical" to the second box, "and
     then of course, don't break up by letters ... Please make it default to
     that"): no second level; the items of each group by brand, then name. */
  const AZ = "az";
  const THEN = {type: [AZ, "brand", "country"], country: [AZ, "brand", "type"], brand: [AZ, "type"]};
  const TYPES = [...SUB.wine, ...SUB.spirits];           /* types in this order, any other after them A to Z */
  const KINDS = JSON.parse(view.dataset.kinds || "[]");  /* the kinds in the sheet's order (pricelist.kinds()) */
  const S = {q: "", menu: "all", picks: [], subs: {wine: [], spirits: []}, f: blankF(), openF: {country: true}, drawer: false, wide: wideQuery.matches, scroll: 0, g1: "", g2: "", sel: [], selOnly: false};
  const saved = load(KEY);
  if (saved) {
    S.q = saved.q || ""; S.scroll = saved.scroll || 0;
    if (MENU.some(m => m[0] === saved.menu)) S.menu = saved.menu;
    /* a tab saved before the buttons added up held one button in `menu` (and
       its type in `sub`), or a list's sections in `secs` */
    const had = Array.isArray(saved.picks) ? saved.picks : (Array.isArray(saved.secs) ? saved.secs.map(x => SECTION + x) : []);
    if (isPick(S.menu)) { had.push(S.menu); if (SUB[S.menu] && saved.sub) S.subs[S.menu] = [saved.sub]; S.menu = "all"; }
    S.picks = [...new Set(had)].filter(k => isPick(k) && MENU.some(m => m[0] === k));
    for (const k in S.subs) if (saved.subs && Array.isArray(saved.subs[k]) && S.picks.includes(k)) S.subs[k] = saved.subs[k].filter(x => SUB[k].includes(x));
    /* only the filters that exist today: a tab saved earlier may hold others */
    for (const k in S.f) if (saved.f && Array.isArray(saved.f[k])) S.f[k] = saved.f[k];
    Object.assign(S.openF, saved.openF || {});
    /* the items ticked for a custom catalog: those the list still holds */
    if (LIST && Array.isArray(saved.sel)) { S.sel = [...new Set(saved.sel)].filter(k => BY[k]); S.selOnly = !!saved.selOnly && S.sel.length > 0; }
    if (!LIST && THEN[saved.g1]) { S.g1 = saved.g1; S.g2 = THEN[S.g1].includes(saved.g2) ? saved.g2 : THEN[S.g1][0]; }
  }
  function save() { store(KEY, {q: S.q, menu: S.menu, picks: S.picks, subs: S.subs, f: S.f, openF: S.openF, g1: S.g1, g2: S.g2, sel: S.sel, selOnly: S.selOnly, scroll: window.scrollY}); }

  /* ---------- catalog logic ---------- */
  function kindMatch(k, p) {
    if (k.startsWith(SECTION)) return p.cat === k.slice(SECTION.length);
    if (k === "nocat") return !!p.x;
    return p.cat === KIND[k] && (!SUB[k] || !S.subs[k].length || S.subs[k].includes(p.type));
  }
  function menuMatch(p) {
    if (S.menu === "new") return false;
    if (S.menu !== "all") return true;
    const kinds = S.picks.filter(k => !(k in NARROW));
    /* Mevushal is a matter of wine only (the owner, 2026-11-26: "there is no
       such thing as Mevushal spirits"): pressed with kinds of product it
       narrows the wines and leaves the rest; pressed alone it shows the
       Mevushal items. */
    const spared = k => k === "mev" && kinds.length && p.cat !== KIND.wine;
    return (!kinds.length || kinds.some(k => kindMatch(k, p))) && S.picks.every(k => !(k in NARROW) || spared(k) || NARROW[k](p));
  }
  const qMatch = (p, q) => wordsMatch(p.hay, q);
  function fMatch(p, skip) {
    for (const g of FG) {
      if (g.k === skip) continue;
      const sel = S.f[g.k]; if (!sel.length) continue;
      if (!g.get(p).some(v => sel.includes(v))) return false;
    }
    return true;
  }
  function options(g, base) {
    const m = new Map();
    base.filter(p => fMatch(p, g.k)).forEach(p => g.get(p).forEach(v => { if (v) m.set(v, (m.get(v) || 0) + 1); }));
    S.f[g.k].forEach(v => { if (!m.has(v)) m.set(v, 0); });
    const a = [...m.entries()];
    if (g.ord) a.sort((x, y) => g.ord.indexOf(x[0]) - g.ord.indexOf(y[0]));
    else if (g.cmp) a.sort((x, y) => g.cmp(x[0], y[0]));
    else a.sort((x, y) => norm(x[0]).localeCompare(norm(y[0])));
    return a;
  }
  const nFilters = () => Object.values(S.f).reduce((s, a) => s + a.length, 0);
  /* Two values of one grouping, in the order their headings come: a blank one last. */
  function groupCmp(k, x, y) {
    if (!x || !y) return !x - !y;
    if (k === "type") { const i = TYPES.indexOf(x), j = TYPES.indexOf(y); if (i !== j) return (i < 0) - (j < 0) || i - j; }
    return norm(x).localeCompare(norm(y));
  }
  /* The items shown, in grouped order: kind, g1, g2, the third grouping, then
     as they were (brand, name). */
  function grouped(res) {
    const third = Object.keys(GROUPS).find(k => k !== S.g1 && k !== S.g2);
    const kind = p => { const i = KINDS.indexOf(p.cat || ""); return i < 0 ? KINDS.length : i; };
    return [...res].sort((a, b) => kind(a) - kind(b) || groupCmp(S.g1, a[S.g1], b[S.g1]) || (S.g2 === AZ ? 0 : groupCmp(S.g2, a[S.g2], b[S.g2]) || groupCmp(third, a[third], b[third])));
  }
  const baseList = () => P.filter(p => menuMatch(p) && qMatch(p, S.q));

  /* ---------- view parts ---------- */
  const photo = p => window.Satla.photo(p.sku, p.pv);
  function badges(p) {
    return '<div class="tags">' + (p.out ? '<span class="tag out">OUT</span>' : "") + (p.mev === "Yes" ? '<span class="tag">Mevushal</span>' : "") + (p.org === "Yes" ? '<span class="tag">Organic</span>' : "") + (p.x ? '<span class="tag">Not in catalog</span>' : "") + "</div>";
  }
  function filtersHTML(base) {
    let h = '<div class="filters">';
    for (const g of FG) {
      if (LIST && (g.k === "stock" || g.k === "size")) continue;
      const o = options(g, base); if (!o.length) continue;
      h += '<details data-fg="' + g.k + '"' + (S.openF[g.k] ? " open" : "") + "><summary>" + g.label + (S.f[g.k].length ? " (" + S.f[g.k].length + ")" : "") + '</summary><div class="opts" id="opts-' + g.k + '">';
      for (const [v, n] of o) {
        const on = S.f[g.k].includes(v);
        h += '<label class="opt"><input type="checkbox" id="f-' + g.k + "-" + sid(v) + '" data-f="' + g.k + '" data-v="' + esc(v) + '"' + (on ? " checked" : "") + "><span>" + esc(v) + "</span><small>" + n + "</small></label>";
      }
      h += "</div></details>";
    }
    return h + "</div>";
  }
  function filterRowsHTML(base) {
    let h = "";
    for (const g of LIST_FG) {
      const o = options(g, base); if (!o.length) continue;
      const f = S.f[g.k], name = g.label || "Beis Yosef";
      if (f.length > 1) f.length = 1;                        /* a drop-down holds one choice */
      h += '<span class="grp"><label class="flabel" for="fs-' + g.k + '">' + name + '</label><select class="psel" id="fs-' + g.k + '" data-fs="' + g.k + '"><option value="">All</option>';
      for (const [v, n] of o) h += '<option value="' + esc(v) + '"' + (f[0] === v ? " selected" : "") + ">" + esc(v) + " (" + n + ")</option>";
      h += "</select></span>";
    }
    return h && '<div class="mrow" id="fb">' + h + "</div>";
  }
  const chipLabel = (k, v) => k === "mev" ? "Mevushal: " + v : k === "kfp" ? "Kosher for Passover" : k === "org" ? "Organic" : v;

  function catalogHTML() {
    const base = baseList(), found = base.filter(p => fMatch(p)), res = S.g1 ? grouped(found) : found;
    const listView = S.menu === "brands" || S.menu === "countries";
    let h = '<div class="srow"><input class="inp" id="q" type="search" data-in="q" placeholder="' + (LIST ? "Search name, category, hechsher, item number" : "Search name, brand, grape, country, region") + '" value="' + esc(S.q) + '" aria-label="Search products" enterkeyhint="search"></div>';
    h += '<div class="chips" id="menu" role="group" aria-label="Browse menu">' + MENU.map(m => '<button class="chip" data-act="menu" data-m="' + esc(m[0]) + '" aria-pressed="' + (isPick(m[0]) ? S.menu === "all" && S.picks.includes(m[0]) : S.menu === m[0] && !(m[0] === "all" && S.picks.length)) + '">' + esc(m[1]) + "</button>").join("") + "</div>";
    if (S.menu === "all") for (const k in SUB) if (S.picks.includes(k)) h += '<div class="chips" id="submenu-' + k + '" role="group" aria-label="' + k + ' types"><button class="chip" data-act="sub" data-m="' + k + '" data-s="" aria-pressed="' + (!S.subs[k].length) + '">All ' + k + "</button>" + SUB[k].map(s => '<button class="chip" data-act="sub" data-m="' + k + '" data-s="' + esc(s) + '" aria-pressed="' + S.subs[k].includes(s) + '">' + s + "</button>").join("") + "</div>";
    if (listView) {
      const key = S.menu === "brands" ? "brand" : "country", m = new Map();
      P.forEach(p => { if (p[key]) m.set(p[key], (m.get(p[key]) || 0) + 1); });
      const items = [...m.entries()].sort((a, b) => norm(a[0]).localeCompare(norm(b[0])));
      h += '<p class="meta">' + items.length + (key === "brand" ? " brands" : " countries") + '. Choose one to see its products.</p><div class="alist">';
      let L = "";
      for (const [v, n] of items) {
        if (key === "brand") { const l = norm(v)[0].toUpperCase().replace(/\d/, "#"); if (l !== L) { L = l; h += "<h4>" + L + "</h4>"; } }
        h += '<button data-act="pick" data-k="' + key + '" data-v="' + esc(v) + '"><span>' + esc(v) + "</span><small>" + n + "</small></button>";
      }
      return h + "</div>";
    }
    /* "Show selected": the ticked items, whatever the search and the buttons hide */
    if (LIST) return h + filterRowsHTML(base) + listHTML(S.selOnly ? picked() : res);
    h += '<div class="cat">';
    if (S.wide) h += '<div><div class="count"><b>Filters</b>' + (nFilters() ? '<button class="link" data-act="clear">Clear all</button>' : "") + "</div>" + filtersHTML(base) + "</div>";
    h += '<div class="col"><div class="count"><span><b>' + res.length + "</b> of " + P.length + ' products</span>' + groupHTML() + pdfHTML(res) +
      (S.wide ? "" : '<button class="btn sm" data-act="drawer">Filters' + (nFilters() ? " (" + nFilters() + ")" : "") + "</button>") + "</div>";
    if (nFilters()) {
      h += '<div class="chips" id="active">';
      for (const k in S.f) for (const v of S.f[k]) h += '<button class="chip x" data-act="unf" data-f="' + k + '" data-v="' + esc(v) + '" aria-label="Remove filter ' + esc(v) + '">' + esc(chipLabel(k, v)) + " ×</button>";
      h += '<button class="chip" data-act="clear">Clear all</button></div>';
    }
    if (S.menu === "new") h += '<div class="empty"><b>New Arrivals is not set up yet.</b><br>The product data has no arrival date, so nothing can be listed here until the rule is decided.</div>';
    else if (!P.length) h += '<div class="empty"><b>No products are listed for this state yet.</b><br>They are read every 30 minutes.</div>';
    else if (!res.length) h += '<div class="empty"><b>No products match.</b><br>Remove a filter or change the search.</div>';
    else {
      /* Grouped: a heading for the kind, one for g1 and a light one for g2,
         each time its value changes (a blank value reads "Other"). */
      let open = false, k = null, a = null, b = null;
      if (!S.g1) { h += '<div class="grid">'; open = true; }
      for (const p of res) {
        if (S.g1) {
          const kk = p.cat || "Other", aa = p[S.g1] || "Other", bb = S.g2 === AZ ? "" : p[S.g2] || "Other";
          const ck = kk !== k, ca = ck || aa !== a, cb = ca || bb !== b;
          if (cb) {
            if (open) h += "</div>";
            if (ck) h += '<h2 class="gk">' + esc(kk) + "</h2>";
            if (ca) h += '<h3 class="g1">' + esc(aa) + "</h3>";
            h += (bb ? '<h4 class="g2">' + esc(bb) + "</h4>" : "") + '<div class="grid">';
            k = kk; a = aa; b = bb; open = true;
          }
        }
        h += '<a class="card" href="/product/' + encodeURIComponent(p.sku) + '">' + photo(p) + '<span class="eyebrow">' + esc(p.brand) + "</span><h3>" + esc(p.name) + '</h3><span class="meta">' + esc([p.type, p.country, p.size].filter(Boolean).join(" · ")) + "</span>" + badges(p) + "</a>";
      }
      if (open) h += "</div>";
    }
    return h + "</div></div>";
  }
  /* The two Group by boxes, beside the Download buttons (a state's own catalog). */
  function groupHTML() {
    const opt = (k, on) => '<option value="' + k + '"' + (k === on ? " selected" : "") + ">" + (GROUPS[k] || (k === AZ ? "Alphabetical" : "None")) + "</option>";
    return '<span class="grp"><label for="g1">Group by</label><select class="psel" id="g1" data-g="1">' + opt("", S.g1) + Object.keys(GROUPS).map(k => opt(k, S.g1)).join("") + "</select>" +
      (S.g1 ? '<label for="g2">then by</label><select class="psel" id="g2" data-g="2">' + THEN[S.g1].map(k => opt(k, S.g2)).join("") + "</select>" : "") + "</span>";
  }

  /* A price list's page (the owner, 2026-11-18): a sheet like the supplier's,
     rows and columns, with the small picture; the price column only for
     someone who may see prices, and as a box to type in for an admin (leaving
     the box saves it: see the "change" listener). */
  const PRICES = !!view.dataset.prices, PRICE_URL = view.dataset.priceUrl || "";
  const priceText = v => v == null ? "" : v.toFixed(2);
  /* The Download buttons. The PDF holds exactly the items shown just now (the
     owner, 2026-11-18): the search, the menu buttons and the filters in force;
     with nothing filtered, everything. Without the price column unless the
     viewer may see prices. A form, because a few hundred item numbers do not
     fit in an address. */
  /* A custom catalog (the owner, 2026-12-27, for a price list's page: "a
     checkbox ... that we can select to include in the pdf"; "it will select
     all, except for if it finds that anything has been checked. If so, it
     only selects the checked box"). `S.sel` holds the item numbers ticked;
     a tick stays when the search or a button hides its row, and lasts as long
     as the browser tab. With any tick the Download buttons send the ticked
     items in place of the items shown. */
  const picked = () => P.filter(p => S.sel.includes(p.sku));
  function pdfHTML(res) {
    const pdf = view.dataset.pdfUrl;
    if (LIST && S.sel.length) res = picked();
    if (!pdf || !res.length) return "";
    /* Grouped: every item shown is sent, in the order shown, with the two groupings. */
    const part = res.length < P.length || (LIST && S.sel.length > 0), by = !LIST && S.g1;
    const shown = LIST && S.sel.length ? " (" + res.length + " selected)" : part ? " (" + res.length + " shown)" : "";
    return '<form class="srow" method="post" action="' + pdf + '" data-pdf="1"><input type="hidden" name="csrf" value="' + esc(view.dataset.csrf) + '">' +
      (part || by ? '<input type="hidden" name="only" value="' + esc(res.map(p => p.sku).join(",")) + '">' : "") +
      (by ? '<input type="hidden" name="g1" value="' + S.g1 + '">' + (S.g2 === AZ ? "" : '<input type="hidden" name="g2" value="' + S.g2 + '">') : "") +
      (PRICES ? '<button class="btn sm" name="prices" value="1">Download PDF' + shown + '</button><button class="btn sm">PDF without prices' + shown + "</button>"
              : '<button class="btn sm">Download PDF' + shown + "</button>") + "</form>";
  }
  function listHTML(res) {
    const pdfs = pdfHTML(res);
    /* Admins: the page that takes a supplier's newer list (a PDF). */
    const up = view.dataset.uploadUrl ? '<a class="btn sm" href="' + view.dataset.uploadUrl + '">Upload a new list</a>' : "";
    let h = '<div class="count"><span><b>' + res.length + "</b> of " + P.length + " items</span>" + pdfs + up + "</div>";
    if (Object.keys(S.f).some(k => !isListF(k) && S.f[k].length)) {      /* a row's own buttons show what is pressed there */
      h += '<div class="chips" id="active">';
      for (const k in S.f) if (!isListF(k)) for (const v of S.f[k]) h += '<button class="chip x" data-act="unf" data-f="' + k + '" data-v="' + esc(v) + '" aria-label="Remove filter ' + esc(v) + '">' + esc(chipLabel(k, v)) + " ×</button>";
      h += "</div>";
    }
    if (S.sel.length) h += '<div class="selbar" role="status"><span><b>' + S.sel.length + " selected</b> for the PDF" + (S.selOnly ? "" : ", " + res.filter(p => S.sel.includes(p.sku)).length + " of them showing") +
      '</span><button class="btn sm" id="sel-only" data-act="selonly" aria-pressed="' + S.selOnly + '">' + (S.selOnly ? "Show all" : "Show selected") + '</button><button class="btn sm" id="sel-clear" data-act="selclear">Clear</button></div>';
    if (!P.length) return h + '<div class="empty"><b>No items are listed here yet.</b></div>';
    if (!res.length) return h + '<div class="empty"><b>No items match.</b><br>Change the search or the buttons pressed.</div>';
    const cols = 7 + (PRICES ? 1 : 0), nOn = res.filter(p => S.sel.includes(p.sku)).length;
    h += '<div class="tw"><table class="sheet"><thead><tr><th class="tick"><input type="checkbox" id="sel-all" data-selall="1"' + (nOn === res.length ? " checked" : "") + (nOn && nOn < res.length ? ' data-some="1"' : "") + ' aria-label="Select every item shown, for the PDF"></th><th></th><th>SKU</th><th>Description</th><th>UPC</th><th>Brand</th><th>Pack / Weight</th>' + (PRICES ? '<th class="num">Price</th>' : "") + "</tr></thead><tbody>";
    let sec = null;
    for (const p of res) {
      if (p.cat !== sec) { sec = p.cat; h += '<tr class="sec"><th colspan="' + cols + '">' + esc(sec || "Other") + "</th></tr>"; }
      const href = "/product/" + encodeURIComponent(p.sku);
      const on = S.sel.includes(p.sku);
      h += "<tr" + (on ? ' class="on"' : "") + '><td class="tick"><input type="checkbox" id="sel-' + sid(p.sku) + '" data-sel="' + esc(p.sku) + '"' + (on ? " checked" : "") + ' aria-label="Select ' + esc(p.name) + ' for the PDF"></td><td class="pic"><a href="' + href + '" tabindex="-1" aria-hidden="true">' + photo(p) + '</a></td><td class="mono">' + esc(p.sku) + '</td><td><a class="link" href="' + href + '">' + esc(p.name) + '</a></td><td class="mono">' + esc(p.upc) + "</td><td>" + esc(p.brand) + "</td><td>" + esc(p.size) + "</td>";
      if (PRICES) h += '<td class="num">' + (PRICE_URL
        ? '<input class="inp price" id="pr-' + sid(p.sku) + '" data-price="' + esc(p.sku) + '" inputmode="decimal" autocomplete="off" value="' + priceText(p.price) + '" aria-label="Price of ' + esc(p.name) + '">'
        : (p.price == null ? "" : "$" + priceText(p.price))) + "</td>";
      h += "</tr>";
    }
    return h + "</tbody></table></div>" + (PRICE_URL ? '<p class="meta" id="price-msg" role="status">Type a price and move off the box: it is saved at once. Only admins see prices.</p>' : "");
  }
  /* Save a typed price; the box turns green when it is stored, red when not. */
  async function savePrice(box) {
    const p = BY[box.dataset.price], msg = document.getElementById("price-msg");
    const body = new FormData();
    body.append("csrf", view.dataset.csrf); body.append("sku", p.sku); body.append("price", box.value);
    box.classList.remove("saved", "bad");
    let r = null;
    try { r = await (await fetch(PRICE_URL, {method: "POST", body, credentials: "same-origin"})).json(); } catch (e) { /* reported below */ }
    const now = document.getElementById(box.id) || box;    /* the page may have been redrawn meanwhile */
    if (r && r.ok) {
      p.price = r.price; now.value = priceText(r.price); now.classList.add("saved");
      if (msg) msg.textContent = "Saved: " + p.sku + " " + p.name + (r.price == null ? ", no price." : ", $" + priceText(r.price) + ".");
    } else {
      now.classList.add("bad");
      if (msg) msg.textContent = "NOT saved: " + p.sku + " " + p.name + ". " + ((r && r.error) || "The site did not answer; reload the page and try again.");
    }
  }

  /* ---------- render (keeps focus, caret and inner scroll positions) ---------- */
  function render() {
    const ae = document.activeElement, fid = ae && ae.id ? ae.id : "";
    const ss = ae && fid && "selectionStart" in ae ? [ae.selectionStart, ae.selectionEnd] : null;
    const keep = {};
    document.querySelectorAll(".opts,.bd,.chips[id]").forEach(e => { if (e.id) keep[e.id] = [e.scrollTop, e.scrollLeft]; });
    view.innerHTML = catalogHTML();
    let o = "";
    if (S.drawer && !S.wide) {
      const base = baseList(), n = base.filter(p => fMatch(p)).length;
      o = '<div class="overlay" data-act="closedrawer"><div class="drawer" role="dialog" aria-label="Filters"><div class="hd"><b>Filters</b>' + (nFilters() ? '<button class="link" data-act="clear">Clear all</button>' : "") + '</div><div class="bd" id="drawerbd">' + filtersHTML(base) + '</div><div class="ft"><span class="meta">' + n + ' products</span><button class="btn pri" data-act="closedrawer" data-x="1">Show products</button></div></div></div>';
    }
    const some = document.querySelector("[data-some]"); if (some) some.indeterminate = true;
    ovl.innerHTML = o;
    document.body.style.overflow = o ? "hidden" : "";
    for (const id in keep) { const e = document.getElementById(id); if (e) { e.scrollTop = keep[id][0]; e.scrollLeft = keep[id][1]; } }
    if (fid) {
      const e = document.getElementById(fid);
      if (e) { e.focus({preventScroll: true}); if (ss && e.setSelectionRange) { try { e.setSelectionRange(ss[0], ss[1]); } catch (x) { /* some input types have no caret */ } } }
    }
    save();
  }
  function toggle(arr, v) { const i = arr.indexOf(v); if (i < 0) arr.push(v); else arr.splice(i, 1); }

  document.addEventListener("click", e => {
    const b = e.target.closest("[data-act]"); if (!b) return;
    const d = b.dataset;
    switch (d.act) {
      case "menu":
        if (isPick(d.m)) {                         /* added to, or taken from, the buttons pressed */
          if (S.menu !== "all") { S.menu = "all"; S.picks = []; }
          toggle(S.picks, d.m);
        } else { S.menu = d.m; S.picks = []; }
        for (const k in S.subs) if (!S.picks.includes(k)) S.subs[k] = [];
        render(); break;
      case "sub": if (d.s) toggle(S.subs[d.m], d.s); else S.subs[d.m] = []; render(); break;
      case "pick": S.f = blankF(); S.f[d.k] = [d.v]; S.menu = "all"; S.picks = []; S.subs = {wine: [], spirits: []}; S.openF[d.k] = true; render(); window.scrollTo(0, 0); break;
      case "drawer": S.drawer = true; render(); break;
      case "closedrawer": if (e.target === b || d.x) { S.drawer = false; render(); } break;
      case "clear": S.f = blankF(); render(); break;
      case "unf": toggle(S.f[d.f], d.v); render(); break;
      case "selonly": S.selOnly = !S.selOnly; render(); break;
      case "selclear": S.sel = []; S.selOnly = false; render(); break;
    }
  });
  document.addEventListener("input", e => { if (e.target.dataset && e.target.dataset.in === "q") { S.q = e.target.value; render(); } });
  document.addEventListener("change", e => {
    const t = e.target;
    if (t.dataset && t.dataset.price) { savePrice(t); return; }
    if (t.dataset && (t.dataset.sel || t.dataset.selall)) {
      /* the box of the heading row ticks, or unticks, every item shown */
      const rows = t.dataset.sel ? [t.dataset.sel] : [...document.querySelectorAll("[data-sel]")].map(b => b.dataset.sel);
      S.sel = S.sel.filter(k => !rows.includes(k));
      if (t.checked) S.sel.push(...rows);
      if (!S.sel.length) S.selOnly = false;
      render(); return;
    }
    if (t.dataset && t.dataset.g) {
      if (t.dataset.g === "1") { S.g1 = THEN[t.value] ? t.value : ""; S.g2 = S.g1 ? THEN[S.g1][0] : ""; }
      else if (S.g1 && THEN[S.g1].includes(t.value)) S.g2 = t.value;
      render(); return;
    }
    if (t.dataset && t.dataset.fs) { S.f[t.dataset.fs] = t.value ? [t.value] : []; render(); return; }
    if (!(t.dataset && t.dataset.f)) return;
    toggle(S.f[t.dataset.f], t.dataset.v);
    render();
  });
  document.addEventListener("toggle", e => { const k = e.target.dataset && e.target.dataset.fg; if (k) { S.openF[k] = e.target.open; save(); } }, true);
  document.addEventListener("keydown", e => { if (e.key === "Escape" && S.drawer) { S.drawer = false; render(); } });
  document.addEventListener("keydown", e => { if (e.key === "Enter" && e.target.dataset && e.target.dataset.price) e.target.blur(); });
  wideQuery.addEventListener("change", e => { S.wide = e.matches; if (S.wide) S.drawer = false; render(); });
  window.addEventListener("pagehide", save);

  const startScroll = S.scroll;
  render();
  if (startScroll) window.scrollTo(0, startScroll);
})();
