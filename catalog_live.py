"""Reads of QuickBooks and MMK for the catalog site. READ-ONLY.

Every call here goes through the existing library in ~/python/qbo_scripts (the
code behind orders.satlaspirits.com). Nothing is reimplemented, and nothing here
knows which system a state keeps its inventory in: the library's STATES table
does (Illinois: MMK; Florida: QuickBooks Florida), so a state added there shows
up on the site at the next refresh.

  Which products a state has, and   mmk_common.get_current_inventory(state)
    its cases on hand
  Regular price                     mmk_common.get_regular_prices(state)
  Customers                         qbo.fetch_customers(qb)
  Invoices (all of them: the last   qbo.fetch_invoices_since(qb, date)
    12 months are shown; older ones
    only supply previous prices)
  Invoice line items, with SKUs     qbo.fetch_item_skus() + qbo.build_orders()
  Bottles per case, ml              the bpc / vol_ml columns of the first two

Run with ~/python/venvs/qbo311/bin/python3 (the library's environment). The web
worker never imports this module: `manage.py refresh` runs it on a timer and
stores the result in Catalog.db, so a page view costs no QuickBooks or MMK call
and never touches the QuickBooks token.

Two rules inherited from the library's notes:
  * A QuickBooks client always comes from qbo.qbo_client().
  * A scheduled job must NEVER trigger an MMK login (reCAPTCHA; an account lock
    would take the order system down). So inventory is read with
    mmk_login=False: when the saved MMK login is not alive the read is skipped
    and the page shows the last known figures with their time.
"""
import sys
from datetime import date, timedelta
from pathlib import Path

import catalog_db as db

LIBRARY = Path.home() / "python" / "qbo_scripts"
HISTORY_DAYS = 800          # invoices kept: a little over two years, so that "this year
                            # against the same days last year" and "bought well, then
                            # stopped" can be worked out (catalog_insight.py). The
                            # customer page still LISTS the last 12 months.
ALL_INVOICES_FROM = "2000-01-01"   # previous prices use every invoice, however old
# The customer custom field in QuickBooks that names the customer's salesman.
# A company that has no such field gives every customer a blank salesman.
SALESMAN_FIELD = "SALESMAN"

# The customer custom field that says whether the customer may buy spirits (the
# owner, 2026-12-14: "In FL, not every store is able to sell SPIRITS"; he added
# it to QuickBooks Florida as a Yes / No drop-down). A drop-down comes back as a
# code, which the library turns into its word (custom_field_word(), from its
# table CUSTOM_FIELD_CHOICES: 1 = Yes, 2 = No, both confirmed that day on a
# customer he had set). Blank = never answered. A company without the field
# gives '' for everyone.
SPIRITS_FIELD = "SPIRITS"


def spirits_answer(word):
    """'Yes', 'No' or '' from the SPIRITS field's word (the library's
    custom_field_word()). The words typed out count too, should the field ever
    be made a text field. A choice the library's table does not know ('#3')
    counts as No: for a licence, the careful side."""
    word = str(word or "").strip().upper()
    if not word:
        return ""
    return {"YES": "Yes", "Y": "Yes"}.get(word, "No")
# The library's word for a STATES row with no inventory system behind it.
PRICE_LIST = "list"


def _library():
    """Import the existing API library (lazily: it pulls in pandas)."""
    if str(LIBRARY) not in sys.path:
        sys.path.insert(0, str(LIBRARY))
    import mmk_common as mc
    return mc


def _num(value):
    """A pandas cell as a float, or None for blank / NaN."""
    if value is None or value != value:
        return None
    return float(value)


def _wanted(df, skus):
    """The rows of a library table for the SKUs in `skus`; None = every row."""
    return df if skus is None else df[df["sku"].isin(skus)]


def read_inventory(state, skus, qb=None):
    """{sku: {cases, bpc, ml, name}} for the SKUs in `skus` (None = every item)
    that have a record in the state's inventory system (in stock or not; `cases`
    is None only for an item QuickBooks does not track; `name` is that system's
    name for the item). A SKU absent here is not sold in that state. Never
    triggers an MMK login."""
    df = _wanted(_library().get_current_inventory(state, qb=qb, mmk_login=False), skus)
    return {r.sku: {"cases": _num(r.cases_on_hand), "bpc": _num(r.bpc),
                    "ml": _num(r.vol_ml), "name": r.name} for r in df.itertuples()}


def read_company(state, qb, skus):
    """One state's QuickBooks company through ONE client session `qb`: the
    regular prices of the items in `skus` (None = every item), its customers,
    and its invoices.

    Returns (items, customers, invoices, last_prices, history). `items` is
    {sku: {price, bpc, ml, name}}; `price` is the regular price per case (None
    when QuickBooks has none set), `name` what that company calls the item. `customers` and `invoices`
    are rows ready for Catalog.db: a customer's address is the billing address,
    or the shipping address when there is no billing one, and `salesman` is the
    customer's SALESMAN custom field ('' when blank) and `spirits` its SPIRITS
    field as 'Yes', 'No' or '' (spirits_answer()); an invoice carries its
    product lines as [{sku, name, qty, price, amount}], exactly as QuickBooks
    holds them. `invoices` covers the last HISTORY_DAYS days only.

    `last_prices` is {(customer_id, sku): (price, 'YYYY-MM-DD')}: for each
    customer and each of those items, the price per case on the most recent invoice
    that includes it, however old (wireframe rule, approved 2026-11-12). A line
    with no price or a price of zero (a free sample) is not a previous price.
    
    The fifth value, `history`, is every invoice of the company, however old,
    for the kept history (db.keep_invoices()): the same fields plus the
    customer's name, the due date and `raw`, the invoice as QuickBooks gave it.

    A price-list state (Meat) that has a QuickBooks company gives its customers
    and invoices only: `items` and `last_prices` come back empty, because its
    items and prices are the price list's, not QuickBooks'.
    """
    mc = _library()
    import qbo_mmk_salesorder as qbo

    since = date.today() - timedelta(days=HISTORY_DAYS)
    items = {}
    if mc.state_info(state)["inventory"] != PRICE_LIST:
        prices = mc.get_regular_prices(state, qb=qb)
        items = {r.sku: {"price": _num(r.unit_price), "bpc": _num(r.bpc), "ml": _num(r.vol_ml),
                         "name": r.name}
                 for r in _wanted(prices, skus).itertuples()}
    raw_customers = qbo.fetch_customers(qb)
    custom = qbo.fetch_customer_custom_fields(qb)
    raw_invoices = qbo.fetch_invoices_since(qb, ALL_INVOICES_FROM)
    sku_map = qbo.fetch_item_skus(qb, raw_invoices)
    customers = []
    for c in raw_customers:
        addr = c["billing"] if (c["billing"]["street"] or c["billing"]["city"]) else c["shipping"]
        customers.append({"id": c["id"], "name": c["name"], "contact": c["contact"],
                          "phone": c["phone"], "email": c["email"], "balance": c["balance"],
                          "salesman": custom.get(c["id"], {}).get(SALESMAN_FIELD, ""),
                          "spirits": spirits_answer(qbo.custom_field_word(
                              SPIRITS_FIELD, custom.get(c["id"], {}).get(SPIRITS_FIELD, ""))),
                          **addr})
    invoices, last_prices, overdue, opened = [], {}, {}, {}
    history, as_read = [], {str(v.Id): v for v in raw_invoices}
    cutoff = since.strftime("%Y-%m-%d")
    today = date.today().isoformat()
    for o in qbo.build_orders(raw_invoices, "", sku_map):       # oldest first
        day = o["date"].strftime("%Y-%m-%d")
        # Overdue: what is still open on an invoice whose QuickBooks due date
        # has passed (an invoice with no due date is due on its own day). Every
        # invoice counts, however old, not only the ones kept below.
        owed, cid = _num(o["balance"]) or 0.0, str(o["customer_id"])
        is_open, late = db.invoice_status(owed, o["due"], day, today)   # THE rule
        if is_open:
            opened[cid] = opened.get(cid, 0) + 1
            due = o["due"] or day
            if late:                        # [amount, invoices, the earliest due date]
                was = overdue.get(cid, [0.0, 0, due])
                overdue[cid] = [was[0] + owed, was[1] + 1, min(was[2], due)]
        for ln in o["lines"]:
            price = _num(ln["price"])
            if ln["sku"] in items and price and price > 0:
                last_prices[(str(o["customer_id"]), ln["sku"])] = (price, day)
        row = _invoice_row(o)
        # The kept history: EVERY invoice, however old, each line with its SKU,
        # and the invoice exactly as QuickBooks gave it (db.keep_invoices()).
        history.append({**row, "customer": o["customer"], "due_date": o["due"],
                        "raw": as_read[str(o["id"])].to_json()})
        if day < cutoff:
            continue
        invoices.append(row)
    for c in customers:
        # never more than the customer owes in all (a credit can stand against it)
        late = overdue.get(str(c["id"]), [0.0, 0, None])
        c["overdue"] = round(max(0.0, min(late[0], _num(c["balance"]) or 0.0)), 2)
        # how many invoices are open, how many of them are past due, and the
        # due date of the one that has been past due the longest
        c["open_n"], c["overdue_n"], c["overdue_since"] = opened.get(str(c["id"]), 0), late[1], late[2]
    return items, customers, invoices, last_prices, history


def _invoice_row(o):
    """One of the library's build_orders() dicts as the site stores an invoice."""
    return {"id": str(o["id"]), "doc_number": o["docnumber"], "customer_id": str(o["customer_id"]),
            "txn_date": o["date"].strftime("%Y-%m-%d"),
            "total": _num(o["total"]) or 0.0, "balance": _num(o["balance"]) or 0.0,
            "lines": [{"sku": ln["sku"], "name": ln["name"], "qty": _num(ln["qty"]),
                       "price": _num(ln["price"]), "amount": _num(ln["amount"])}
                      for ln in o["lines"]]}


def refresh_customer(state, cid):
    """The Refresh button on the customer page (the owner, 2026-12-15): read
    ONE customer's balance and invoices from QuickBooks now and store them, so
    the page does not wait for the 30-minute refresh. Read-only on the
    QuickBooks side. Run by `manage.py customer-refresh`, never inside the web
    worker. Returns {'invoices': how many were read, 'balance', 'open_n',
    'overdue'}.

    The invoices are the library's mc.get_customer_invoices(): the last 120
    days and every one still open. An invoice the site holds as open that is
    not among them was paid since and is older than that: it is read by its
    number, so it stops showing as open. What each customer last paid for a
    product and the selling help are NOT touched: they follow the next full
    refresh."""
    mc = _library()
    import qbo_mmk_salesorder as qbo
    from pipeline_errors import PipelineError

    cid = str(cid).strip()
    if not cid.isdigit():
        raise PipelineError(f"{cid!r} is not a QuickBooks customer Id.")
    con = db.connect()
    today = date.today().isoformat()
    with qbo.qbo_client(mc.state_info(state)["qbo_config"]) as qb:
        found = qbo.query_all(qb, "Customer", f"WHERE Id = '{cid}'")
        if not found:
            raise PipelineError("QuickBooks no longer lists this customer as active.")
        orders = mc.get_customer_invoices(state, cid, qb=qb)
        have = {str(o["id"]) for o in orders}
        paid_since = {v["id"]: v["doc_number"] for v in
                      db.get_customer_invoices(con, state, cid, open_only=True)
                      if v["id"] not in have and v["doc_number"]}
        if paid_since:
            more = [v for v in qbo.fetch_invoices_by_numbers(qb, sorted(set(paid_since.values())))
                    if str(v.Id) in paid_since]
            orders += qbo.build_orders(more, "", qbo.fetch_item_skus(qb, more))
    balance = float(found[0].get("Balance") or 0)
    rows, late, opened = [], [0.0, 0, None], 0
    for o in orders:
        row = _invoice_row(o)
        is_open, past = db.invoice_status(row["balance"], o["due"], row["txn_date"], today)
        opened += is_open
        if past:                            # as read_company(): amount, invoices, earliest due date
            due = o["due"] or row["txn_date"]
            late = [late[0] + row["balance"], late[1] + 1, min(late[2] or due, due)]
        rows.append({**row, "customer": o["customer"], "due_date": o["due"]})
    figures = {"balance": balance, "overdue": round(max(0.0, min(late[0], balance)), 2),
               "open_n": opened, "overdue_n": late[1], "overdue_since": late[2]}
    since = (date.today() - timedelta(days=HISTORY_DAYS)).strftime("%Y-%m-%d")
    db.refresh_customer(con, state, cid, figures, rows, since)
    con.close()
    return {"invoices": len(rows), "balance": balance, "open_n": opened, "overdue": figures["overdue"]}


def save_states(con):
    """Copy the library's STATES table into Catalog.db (snapshot `states`), for
    the web pages: each state's name, the name of its inventory system, and the
    flags the site acts on. `price_list` marks a row whose inventory is "list":
    a supplier's price list held in Catalog.db, with no MMK behind it and no
    items or prices from QuickBooks. `customers` marks a row with a QuickBooks
    company to read customers and invoices from: every state, and a price list
    whose row names one (`qbo_config`)."""
    mc = _library()
    db.save_snapshot(con, db.STATES_SOURCE, payload={
        code: {"name": info["name"], "inventory": info["inventory_name"],
               "catalog_all": bool(info.get("catalog_all")),
               "order_email": info.get("order_email") or "",
               "price_list": info["inventory"] == PRICE_LIST,
               "price_admin_only": bool(info.get("price_admin_only")),
               "customers": info["inventory"] != PRICE_LIST or bool(info.get("qbo_config")),
               "customers_admin_only": bool(info.get("customers_admin_only")),
               "contact": info.get("contact") or ""}
        for code, info in mc.STATES.items()})


def refresh(log=print):
    """Read every state and store it in Catalog.db. One source failing does not
    stop the others; a failure keeps that source's last good figures.

    A price-list state (the Meat list) has no items, prices or stock to read:
    those stay as `manage.py load-price-list` stored them. When its row names
    a QuickBooks company, its customers and invoices are read from it like any
    state's (the owner, 2026-11-27: a customer list for Meat, "It has it's own
    QBO"); with none it is skipped.

    Snapshot `co_<st>` (db.company_source()) holds no figures: it records when
    a state's customers and invoices were last read and whether that worked.

    Stored per state (codes come from the library's STATES): snapshot
    `qbo_<st>` = {sku: {price, name}} for every item of that state's QuickBooks
    company, snapshot `inv_<st>` = {sku: cases on hand} for every item of that
    state's inventory, snapshot `extra_<st>` = {sku: {name, ml, bpc}} = what
    the inventory system says about each of those items, and the company's
    customers / invoices / last prices. Snapshot `states` is the list of states
    itself, for the web pages, with each state's `catalog_all` flag.

    EVERY item is stored, with or without a catalog entry (since 2026-11-16):
    an admin can add an item to the catalog or delete one on the site, and the
    pages must be right at once, not at the next refresh. Which items a state
    SHOWS is decided when a page is built (db.state_products()): the catalog
    products its inventory holds, plus, for a `catalog_all` state, the items
    with no catalog entry.
    """
    mc = _library()
    import qbo_mmk_salesorder as qbo

    db.init()                                        # creates any missing table
    con = db.connect()
    catalog_skus = db.skus(con)
    save_states(con)
    results = {}

    def inventory(state, qb):
        """Read and store one state's inventory; never raises."""
        source = db.inv_source(state)
        try:
            data = read_inventory(state, None, qb=qb)
            extra = sum(1 for s in data if s not in catalog_skus)
            db.save_snapshot(con, source, payload={s: v["cases"] for s, v in data.items()})
            db.save_snapshot(con, db.extra_source(state), payload={
                s: {"name": v["name"], "ml": v["ml"], "bpc": v["bpc"]} for s, v in data.items()})
            results[source] = data
            log(f"{label} inventory ({info['inventory_name']}): {len(data) - extra} catalog "
                f"products, {extra} items with no catalog entry, "
                f"{sum(1 for v in data.values() if v['cases'])} in stock")
        except Exception as e:                       # noqa: BLE001 - keep going
            db.save_snapshot(con, source, error=f"{type(e).__name__}: {e}")
            log(f"{label} inventory ({info['inventory_name']}): FAILED - {type(e).__name__}: {e}")

    for state, info in mc.STATES.items():
        listed = info["inventory"] == PRICE_LIST
        if listed and not info.get("qbo_config"):
            # Nothing to read: its price list is loaded by hand
            # (`manage.py load-price-list`) and its snapshots stay as loaded.
            log(f"{info['name']}: a price list held in Catalog.db, not read here")
            continue
        source, label = db.qbo_source(state), info["name"]
        if listed:
            # Customers and invoices only. Its price snapshot (qbo_<st>) and
            # its items belong to the price list and are NOT touched here.
            try:
                with qbo.qbo_client(info["qbo_config"]) as qb:
                    _items, customers, invoices, last_prices, history = read_company(state, qb, None)
                    db.replace_company(con, state, customers, invoices, last_prices)
                    kept = db.keep_invoices(con, state, history)
                    db.save_snapshot(con, db.company_source(state), payload={})
                    log(f"QuickBooks {label}: {len(customers)} customers, {len(invoices)} "
                        f"invoices read; {kept} invoices in the kept history "
                        "(items and prices: the price lists held in Catalog.db)")
            except Exception as e:                   # noqa: BLE001 - keep going
                db.save_snapshot(con, db.company_source(state), error=f"{type(e).__name__}: {e}")
                log(f"QuickBooks {label}: FAILED - {type(e).__name__}: {e}")
            continue
        inventory_read = False
        try:
            with qbo.qbo_client(info["qbo_config"]) as qb:
                data, customers, invoices, last_prices, history = read_company(state, qb, None)
                db.replace_company(con, state, customers, invoices, last_prices)
                kept = db.keep_invoices(con, state, history)
                db.save_snapshot(con, source, payload={
                    s: {"price": v["price"], "name": v["name"]} for s, v in data.items()})
                db.save_snapshot(con, db.company_source(state), payload={})
                results[source] = data
                log(f"QuickBooks {label}: {len(data)} items, {len(customers)} customers, "
                    f"{len(invoices)} invoices, {len(last_prices)} previous prices read; "
                    f"{kept} invoices in the kept history")
                inventory_read = True
                inventory(state, qb)                 # same client when it is QuickBooks
        except Exception as e:                       # noqa: BLE001 - keep going
            db.save_snapshot(con, source, error=f"{type(e).__name__}: {e}")
            if not inventory_read:                   # the company read itself failed
                db.save_snapshot(con, db.company_source(state), error=f"{type(e).__name__}: {e}")
            log(f"QuickBooks {label}: FAILED - {type(e).__name__}: {e}")
        if not inventory_read:
            # QuickBooks failed; inventory kept elsewhere (MMK) can still be read.
            inventory(state, None)
    con.close()
    return results


def _invoices():
    """The library's invoice_pdf module (a QuickBooks invoice as a PDF, and
    that PDF emailed)."""
    _library()
    import invoice_pdf
    return invoice_pdf


def invoice_pdf(state, invoice_ids, customer_id=None):
    """The PDF of one invoice of a state's QuickBooks company, or of several
    put together into one PDF, as QuickBooks prints them now: {'pdf',
    'filename', 'invoices': [the library's get_invoice_pdf() dicts, without
    their PDFs]}. `customer_id`: they must all be that customer's. A read. Run
    by `manage.py invoice-pdf`, never inside the web worker."""
    lib = _invoices()
    many = lib.get_invoice_pdfs(state, invoice_ids=invoice_ids, customer_id=customer_id)
    name = many[0]["filename"] if len(many) == 1 else f"Invoices-{len(many)}.pdf"
    return {"pdf": lib.merge_pdfs(v["pdf"] for v in many), "filename": name,
            "invoices": [{k: x for k, x in v.items() if k != "pdf"} for v in many]}


def send_invoice(state, invoice_ids, to, reply_to, signed, customer_id=None):
    """Email the PDFs of one or several invoices in ONE email to `to` and to
    nobody else, through the library's send_invoices() (the owner, 2026-12-14:
    "Just to the customer"). Run by `manage.py invoice-send`."""
    return _invoices().send_invoices(state, to, invoice_ids=invoice_ids, customer_id=customer_id,
                                     reply_to=reply_to, signed=signed)


def load_pack(overwrite=False, log=print):
    """Fill products.bottles_per_case and bottle_ml (item data held in Catalog.db)
    from each state's QuickBooks company, then each state's inventory system: the
    first source that knows the value wins. Blank values only, unless overwrite=True;
    a figure typed by a person (pack_source 'admin' or 'owner') is never replaced."""
    results = refresh(log=log)
    sources = sorted(results, key=lambda k: not k.startswith("qbo_"))   # QuickBooks first
    con = db.connect()
    filled = 0
    with con:
        for row in con.execute("SELECT sku, bottles_per_case, bottle_ml, pack_source "
                               "FROM products").fetchall():
            if row["bottles_per_case"] and row["bottle_ml"] and not overwrite:
                continue
            if row["pack_source"] in ("admin", "owner"):
                continue
            for source in sources:
                v = results.get(source, {}).get(row["sku"])
                if v and v.get("bpc") and v.get("ml"):
                    con.execute("UPDATE products SET bottles_per_case=?, bottle_ml=?, "
                                "pack_source=? WHERE sku=?",
                                (v["bpc"], v["ml"], source, row["sku"]))
                    filled += 1
                    break
    missing = [r["sku"] for r in con.execute(
        "SELECT sku FROM products WHERE bottles_per_case IS NULL ORDER BY sku")]
    con.close()
    log(f"bottles per case / ml filled for {filled} products; still unknown for {len(missing)}")
    return missing
