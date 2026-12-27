# Satla catalog and salesman ordering site

The site behind catalog.satlaspirits.com: an internal website for Satla Spirits salesmen, behind a login. A product catalog, customers with their invoices and selling help, New Order sent as an email, and a MEAT tab (suppliers' price lists). Live since 2026-11-14.

## The full record is in `docs/PROJECT-HISTORY.md`
This file holds only the standing rules. Every decision in the owner's own words, every feature as built, every item added and every lesson is in `docs/PROJECT-HISTORY.md` (this file as it stood on 2026-12-16, word for word). BEFORE working on a feature, search that file for it (`grep -n '^## ' docs/PROJECT-HISTORY.md` lists the sections) and read the section. Check it before asking the owner something: he does not want to repeat a decision.

WHEN YOU ARE LOST, CHECK THE HISTORY YOURSELF, without being told: whenever you do not know why something is the way it is, what a name, SKU, table or function is for, what he decided, or what he means by something he mentions as already settled, search `docs/PROJECT-HISTORY.md` (and the handoffs) before guessing and before asking him. Ask him only when the record does not answer it, and say that you looked. NEVER read the whole history file into context: search it for the word in question (`grep -n`, with `cut -c1-300` to keep the hits short), then read only the section or lines that match.

When a decision or a feature is added: write the dated record (his words, what was built, Claude's readings and choices) at the END of `docs/PROJECT-HISTORY.md`. Add to this file only a standing rule, in a line or two. Keep this file under 20,000 characters.

Session handoffs are `docs/HANDOFF-YYYY-MM-DD.md` (a letter marks a later one of the same day); the newest is `docs/HANDOFF-2026-11-19b.md`. `docs/HANDOFF.md` is the original agreement; the specs are `docs/satla-functional-spec.md`, `docs/satla-catalog-data-model.md`, `docs/satla-build-plan.md`. The masters live in the owner's Claude Project "Catalog", which the server cannot reach: when a decision changes, update the copy in `docs/` with a version bump and tell him.

## What is here
- `catalog_web.py`: the Flask site. Reads only `Catalog.db`; never loads the QuickBooks library. An order is never stored (it lives in the browser, `static/order.js`, until Send). Every posted form carries a `csrf` token (`form_token()`).
- `catalog_db.py`: Catalog.db schema and queries. `db.state_products()` is the ONE place that builds a state's product list; `db.customers()` / `db.customer()` hold the who-sees-which-customer rule; `db.get_customer_invoices()` is the one call for invoices.
- `catalog_live.py`: the read-only QuickBooks / MMK reads, through the library. Loops over the library's `STATES`.
- `catalog_insight.py`: the selling help and the dashboards; every threshold in its `RULES` block; reads no database, names no state.
- `catalog_items.py`: every change to a product goes through its `save()` (edit, add, delete, undo, photos, history, rewriting `Satla_Master_Catalog.csv`). Catalog.db is the master; the CSV is an export.
- `catalog_pricelist.py`: the MEAT price lists (reading supplier PDFs, upload, the download PDFs for every state).
- `catalog_source.py`: filling an item from a retailer page (Kosher Wine World, Kosher Wine Direct, a pasted page).
- `manage.py`: run with `~/python/venvs/qbo311/bin/python3 /home/dovid/python/catalog/manage.py <command>`.
- `templates/`, `static/`: `static/common.js` holds the helpers every page script shares; do not copy them into a page script.
- `photos/grid`, `photos/detail`: `<SKU>.webp`, 600x800 and 900x1200. Earlier photos are kept in `photos/history/`.
- `deploy/`: service `catalog-web` on 127.0.0.1:5001; timer `catalog-refresh` every 30 minutes. After changing Python or templates: `sudo systemctl restart catalog-web`.
- `logs/signin.log`: refused sign-ins (never the password). When someone cannot sign in, read it first.
- Not in git: Catalog.db, `exports/`, `first-pass-*.json`, `pdf-cache/`, `price-lists/`, `logs/`.
- Built with Flask, gunicorn, Caddy, SQLite on the existing `qbo311` environment. Do NOT `pip install` into it. The server has 1 GB of memory.

## Hard limits
- Never write to QuickBooks or MMK. Each write he has allowed (SALESMAN fills, item Descriptions for ABV, SPIRITS set to Yes on 90 Florida customers, then SPIRITS on all 221 from his sheet on 2026-12-25) covered that one job and nothing further: ask again before any other write.
- Do not modify, move or delete EXISTING code or data under `~/python`. The one exception is adding documented API functions to `~/python/qbo_scripts`. The order scripts there own the QuickBooks token chain; breaking it stops the business.
- `sudo systemctl restart mmk-web` (the orders site) only after asking him.
- Never rename products in QuickBooks or MMK. An admin may change a name in the catalog on the Edit form; that changes Catalog.db only.
- Secrets stay in `~/python/config/` (chmod 600); never print them or write them in the repo, a document or a handoff. Yoel's email address is not written in this repo either.
- A site that refuses the server (403, a bot check) is NOT worked around: no disguised requests, no side doors. Say so and ask him for the picture or a paste.

## Code rule (the owner's words, 2026-11-13)
"Please make sure we are not duplicating ANY code. I have API for almost EVERYTHING, and I ALWAYS want it used. If you need to create a new API, please do so, keeping future usability in mind. Please put in the same API library as we currently have, and document the function."
- The library is `~/python/qbo_scripts`: `qbo_mmk_salesorder.py` (as `qbo`), `mmk_common.py` (as `mc`), `mmk_data.py`, `fl_sales.py`, `mail_remit.py`, `mail_send.py`, `invoice_pdf.py`. Read its `CLAUDE.md` and the matching `.claude/rules/*.md` before using or changing a module.
- Always take a QuickBooks client from `qbo.qbo_client(path)`. Read-only QuickBooks and MMK calls are always allowed, every company.
- The states live in ONE place, `STATES` in `mmk_common.py` (Illinois, Florida, MEAT; each row's inventory system, QuickBooks company, order address, flags). Adding a state is a row there. NEVER name a state or an address in the site's code.
- A web page never waits on QuickBooks, with three exceptions that run as a separate short `manage.py` process: the invoice PDF / email, the customer Refresh button and the Dashboard's "Refresh now" (the P&L and balance sheet only; never MMK).

## Where data lives
"QBO will be read for invoicing. MMK will be read for QTY on HAND. Our Catalog.db will hold all the item data." (2026-11-13)
- Illinois and Florida are kept completely apart; a header switch picks the state and each login has the states it may use.
- Illinois: inventory from MMK, customers and invoices from QuickBooks Illinois. Never read customers or orders from MMK (KOVAL's are there). Never add a product from QuickBooks alone.
- Florida: everything from QuickBooks Florida. It also shows active QuickBooks items with no catalog entry ("Not in catalog"), unless hidden.
- MEAT: a price list, not an inventory (`inventory: "list"`); customers and invoices from the Meat QuickBooks, admins only; no orders.
- A meat item's own fields (cut, hechsher, Beis Yosef, condition, packaging) are in `meat_details`, saved through `catalog_items.save()` under the row's `meat` key; its Category is the page's section. "Sub Category" on the pages is the `cut` column: the sub categories kept under each category (2026-12-24). "Condition" (Fresh, Frozen, Dry ...) is the `fresh_frozen` column. "Pack / Weight" is the `size` column (the suppliers' "Specs"). The lists behind them (`meat_choices`) are kept by admins on Items > Add items > Lists, and each drop-down of the item form ends with "+ Add New"; an item added by hand on the MEAT tab shows at once (`catalog_pricelist.add_by_hand()`).
- The MEAT page's tick boxes (2026-12-27): with any item ticked the Download PDF buttons print only the ticked items, shown or not; ticks live in the browser tab (`S.sel` in `static/catalog.js`), nothing is stored. MEAT only; saved catalogs are not built.
- A catalog entry serves every state whose inventory holds its SKU. A photo belongs to the SKU.
- Hidden means hidden everywhere; a delete also hides the item. One exception he asked for (2026-12-17): the customer page's "What they buy" lists hidden and gone items the customer bought, as "Discontinued", behind its tick box only.
- The refresh keeps two years of invoices for the pages and EVERY invoice in `qbo_invoice_history`, from which nothing is ever removed.

## Rules of the site
- Salesmen see only the customers whose SALESMAN field in QuickBooks equals their login's name; admins (Dovid, Yoel) see all. All customer pages go through `_customer()`.
- Customers list: an Active | Inactive switch. Inactive = owes nothing (no balance, no credit, no open invoice) and no order for 2 years, never-ordered included (`insight.inactive()`, `RULES['inactive_days']`). Worked out on the site; nothing is marked in QuickBooks.
- "View as" (admins): `g.user` is whose site is shown, `g.real` is who signed in. What a page shows or allows follows `g.user`; an email or a record carries `g.real`.
- Labels: Mevushal, Organic and OUT only. No "Kosher" or "Kosher for Passover" label; Kosher for Passover is a menu entry and a filter. A name holding "(M)" or "Mevushal" is Mevushal.
- Every wine is Kosher for Passover Yes; other products only when the data says Yes. A new item's Organic is No unless a source says Yes.
- Country filter only, no region filter.
- No prices on the catalog grid. Orders are in cases (0.5 allowed) plus loose bottles (2026-12-25; a bottle costs the price per case / the bottles per case). Default price: the customer's previous price, else the regular price.
- An OUT item is marked, not blocked. A customer whose SPIRITS field says No is not offered spirits and cannot order them; blank counts as Yes.
- Orders are emailed to the state's `order_email` with a copy to the salesman. An invoice email goes to the customer only.
- KOVAL products (MMK only) show stock, have no price and cannot be ordered.
- The header (2026-12-24): for an admin the state switch ends with ADMIN (Logins, Dashboard); the tabs are Catalog / Customers / Orders / Items, and Items (admins only) holds Add items, Item history and Inactive (the items hidden from Add items, with Show again; 2026-12-25). The Admin pages show no tab row (2026-12-25). Item history follows the state switch (an item in two states is in both lists; an item in no state's inventory is in every list) and has a search box over every stored change (`items.changes(state=, q=)`); the switch keeps the open Items page.
- The Orders tab (2026-12-25) lists the state's QuickBooks invoices, newest first (his answer: an order there is an invoice; nothing new is stored), with a customer drop-down and New Order; a salesman gets only their own customers' (`orders()`). An invoice's status is coloured the same everywhere: Open green, Past due red, Paid black.
- Admin > Dashboard: the Sales card and money box for each state, KOVAL (sales and its profit and loss, his definitions of 2026-12-17) and all of Satla; `static/salescard.js` draws every Sales card. Each money box there ends with the company's P&L from QuickBooks' own report (`qbo.fetch_profit_and_loss()`, stored by the refresh); KOVAL's accounts and its share of the tax and MMK payments are taken out of the company that carries it (`insight.company_pnl()`). Under it, the company's balance sheet of today (`qbo.fetch_balance_sheet()`, `insight.balance()`); KOVAL has none.
- KOVAL's sales totals are stored for an admin Dashboard only (table `mmk_koval_orders`, no customer names; `catalog_live.refresh_channel()`): the one exception (2026-12-17) to "no KOVAL customers or orders on the site". The refresh never triggers an MMK login.
- ABV: the rule of 2026-11-18 (see the history) decides between QuickBooks Illinois, Florida and the catalog. Compare any figure from a store page with QuickBooks before saving it.

## Catalog items and photos
- Add, change and delete only through `catalog_items.save()`, with a "Claude (...)" name that says where it came from, so each change is in Item history and can be undone.
- Name: as QuickBooks has it (MMK names carry the pack, "750/12").
- Photo standard: white background, product centred, 90% of the height (or of the width if it is wide). Make photos with the site's own tool (`static/item.js`) in the server's Chromium; there is no image library.
- Photos changed by hand are NOT in the photo masters; never reload photos from the masters.
- The server reads his Drive folder "Catalog" with rclone (`rclone copy "gdrive:Catalog" <scratch folder>`; name the folder).

## Working with the owner
- Record what he says about data and rules in his own words. Do not generalize a short answer; if it could cover several things, ask which. Mark Claude's own readings and choices as such and tell him.
- Plain language, conclusion first. Real paths in commands, never placeholders.
- When you name a SKU to him, say which system holds it (MMK, QuickBooks Illinois, QuickBooks Florida).
- Searching is Claude's job: find pictures and product details without being asked, and bring him a list to approve ("all" / "all except ..."). Add only what he names.
- For a brand, try the producer's own shop first (a Shopify store's `products.json` lists everything). Match against the stored store lists before spending web searches.
- Read the label in the picture before trusting a store's title or SKU. When two different items are filled from one store page, say so every time.
- When a source leaves a field blank, look at the same brand's entries in the catalog and propose that value.
- Look at the page a person sees before saying what a site does not have.
- Test on a scratch copy of Catalog.db with sending replaced by a stand-in; check pages at 390 and 1280 px.

## Writing to QuickBooks, when he has asked
- QuickBooks blanks every custom field left out of an update: `qbo.set_custom_field()` sends them all back. Compare the record before and after every write.
- A drop-down custom field comes back as a code and is written as the bare number of the choice; `qbo.set_custom_field(..., field_type=None)` handles both kinds.
- `sku_master.csv` in the library mixes CRLF and LF line endings: keep each line's as it is.

## Open items (do not build until he asks)
- Matching the Meat QuickBooks items to the MEAT tab items (what selling help, previous prices and ordering for meat wait on).
- Orders for meat; Meat customers and prices for salesmen.
- Visit notes; a customer statement.
- No photo yet: `I-SR04-R`, `I-SR08-R`, `I-EY16R-20`, `I-TT02R-21` (checked 2026-12-16), and 23 of the GEN7 meat items.
- The grape / ABV research list (`exports/wines-grape-abv-proposal-2026-11-18.csv`) waits for his answer.
- Pack / Weight on the meat form: a drop-down for now; Yoel is to say whether it goes back to a typed box (Dovid, 2026-12-24).
- He is weighing a move from QuickBooks to BooksGPT; not decided, nothing connected.
