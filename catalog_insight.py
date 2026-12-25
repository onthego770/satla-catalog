"""What to sell to a customer, worked out from the QuickBooks invoices that
Catalog.db already holds (the owner, 2026-11-19: "when the saleperson clicks on
"Customer" (and sees their own customers), there is a bunch of helpful data they
are presented with that helps them close a sale").

Nothing here is typed in by anyone and nothing is stored: every figure is worked
out from the last read of a state's invoices (qbo_invoices) each time a page is
built. This module reads no database and calls nothing outside; catalog_web.py
hands it the rows. It names no state: it is given one state's invoices and one
state's products.

Words used here and on the pages:
  cases     the quantity on an invoice line (the site's invoices are in cases;
            part of a case is a decimal).
  bought    an invoice line with a SKU, a quantity above zero and an amount
            above zero. A free sample (amount 0) is not a purchase.
  rhythm    the usual gap, in days, between the days something was bought: the
            median gap. It needs two different days.
  status    where a product (or the customer as a whole) stands against its
            rhythm today: see status().
"""
import calendar
import json
from datetime import date, timedelta
from statistics import median

# Every threshold in ONE place, so they can be tuned without reading the code.
RULES = {
    "window_days": 365,       # "the last 12 months"
    "active_days": 90,        # "products bought lately" on the customer page
    "min_cycle_days": 7,      # a rhythm is never taken as shorter than a week
    "due_soon": 0.85,         # Due soon: at 85% of the usual gap or later
    "overdue": 1.25,          # Overdue: past 125% of the usual gap
    "lapsed_cycles": 3,       # Lapsed: past 3 usual gaps ...
    "lapsed_min_days": 90,    # ... and never sooner than 90 days
    "winback_min_cases": 3,   # a win-back sold at least this many cases in a year
    "new_days": 60,           # New: first sold in the state this many days ago or less
    "peer_band": 0.5,         # similar customers: 12-month cases within 50% either way
    "peer_min": 5,            # fewer similar customers than this: use every buying customer
    "gap_share": 0.25,        # a gap: carried by at least a quarter of the similar customers
    "gap_min_peers": 2,       # ... and by at least two of them
    "top": 5,                 # best sellers that count as "top"
    "opportunities": 5,       # sales opportunities shown above the customers list
    "inactive_days": 730,     # Inactive customer: owes nothing and no order for 2 years
                              # (keep under the days of invoices the site stores)
    "asks": 3, "winbacks": 3, "gaps": 3, "new": 2,     # how many of each are shown
    # What Satla keeps on a channel it handles for a supplier (KOVAL; the owner,
    # 2026-12-17: "per-case-handling at $8/case for 2026, and $6/case for 2027
    # with $10K minimum monthly charge"): {year: (per case, the month's
    # minimum)}; a later year goes by the last one written here.
    "channel_fee": {2026: (8.00, 0.0), 2027: (6.00, 10000.0)},
    # Where the handled channel sits in the books of the company that carries
    # it (QuickBooks Illinois, found 2026-12-18): its sales and its cost have
    # accounts of their own; its Illinois tax and its warehouse fees are paid
    # together with Satla's own, the month AFTER the sales, into these two.
    "channel_accounts": {"income": "KOVAL Sales", "cogs": "Koval COGS",
                         "tax": "Excise Tax RL-26", "mmk": "Storage - Distribution"},
    # The account QuickBooks keeps the stock on hand in (every company's).
    "inventory_account": "Inventory Asset",
}

OVERDUE, DUE, LAPSED, OK = "overdue", "due", "lapsed", "ok"
STATUS_WORDS = {OVERDUE: "Overdue", DUE: "Due soon", LAPSED: "Lapsed", OK: "On track"}
# The order in which statuses need attention (the customers list sorts by it).
ATTENTION = {OVERDUE: 0, DUE: 1, LAPSED: 2, OK: 3, None: 4}


def rhythm(days):
    """The usual gap in days between the given days (dates): the median gap
    between different days, never under RULES['min_cycle_days']. None when
    there are fewer than two different days."""
    days = sorted(set(days))
    if len(days) < 2:
        return None
    gaps = [(b - a).days for a, b in zip(days, days[1:])]
    return max(median(gaps), RULES["min_cycle_days"])


def status(days_since, cycle):
    """Where something last bought `days_since` days ago stands against its
    usual gap `cycle` (None = no rhythm known): LAPSED past three gaps and at
    least 90 days; else OVERDUE past 1.25 gaps; else DUE from 0.85 of a gap;
    else OK. With no rhythm only LAPSED can be told; otherwise None."""
    if days_since > max(RULES["lapsed_cycles"] * (cycle or 0), RULES["lapsed_min_days"]):
        return LAPSED
    if not cycle:
        return None
    if days_since > RULES["overdue"] * cycle:
        return OVERDUE
    if days_since >= RULES["due_soon"] * cycle:
        return DUE
    return OK


def span(days):
    """A number of days in words: '10 days', '5 weeks'."""
    if days is None:
        return ""
    if days < 14:
        n = max(1, round(days))
        return f"{n} day" + ("" if n == 1 else "s")
    return f"{round(days / 7)} weeks"


def cases(value):
    """Cases as text, two decimals at most: 12, 3.5 (never 12.0)."""
    return f"{round(value, 2):g}"


def _usual(quantities):
    """The usual quantity per order: the median, to the nearest half case."""
    return max(0.5, round(median(quantities) * 2) / 2)


def _months(first, last, today):
    """The months a product was bought in, in words: 'Jun', 'Mar–Jun',
    'Nov 2025–Feb 2026' (the year is left out when it is this year)."""
    def m(d, year):
        return d.strftime("%b %Y") if year else d.strftime("%b")
    if (first.year, first.month) == (last.year, last.month):
        return m(last, last.year != today.year)
    if first.year == last.year:
        return m(first, False) + "–" + m(last, last.year != today.year)
    return m(first, True) + "–" + m(last, True)


def book(invoices, by_name=False):
    """One state's invoices, sorted out once for every page that asks:

      orders  {customer_id: [(day, total, balance, doc_number)]}, oldest first
      buys    {customer_id: {sku: {day: cases}}}: what was bought (see the top)
      first   {sku: the first day anyone in the state bought it}
      buyers  {sku: how many customers ever bought it}

      names   {sku: what QuickBooks called it on its latest invoice}

    `invoices` is the rows of qbo_invoices for the state (customer_id,
    txn_date, total, balance, doc_number, lines as JSON text).

    `by_name`: for a state whose invoices are not tied to its catalog by item
    number, a line with no item number counts under its QuickBooks name (the
    name stands where the SKU would)."""
    orders, buys, first, buyers, names, named = {}, {}, {}, {}, {}, {}
    for v in invoices:
        cid, day = v["customer_id"], date.fromisoformat(v["txn_date"])
        orders.setdefault(cid, []).append((day, v["total"] or 0.0, v["balance"] or 0.0,
                                           v["doc_number"]))
        for ln in json.loads(v["lines"] or "[]"):
            sku = ln.get("sku") or (by_name and ln.get("name")) or ""
            if not sku or not (ln.get("qty") or 0) > 0 or not (ln.get("amount") or 0) > 0:
                continue
            by_day = buys.setdefault(cid, {}).setdefault(sku, {})
            by_day[day] = by_day.get(day, 0) + ln["qty"]
            if sku not in first or day < first[sku]:
                first[sku] = day
            if sku not in named or day >= named[sku]:
                named[sku], names[sku] = day, ln.get("name") or sku
    for mine in buys.values():
        for sku in mine:
            buyers[sku] = buyers.get(sku, 0) + 1
    for rows in orders.values():
        rows.sort(key=lambda r: r[0])
    return {"orders": orders, "buys": buys, "first": first, "buyers": buyers, "names": names}


def customer_flags(order_days, today):
    """For the customers list: {customer_id: {last, days, cycle, status}} from
    {customer_id: [the days of its invoices]}. `days` is how long ago the last
    order was; `status` is the customer's own, against its usual gap between
    orders. A customer with no invoices is not in the result."""
    out = {}
    for cid, days in order_days.items():
        days = sorted(set(days))
        since = max(0, (today - days[-1]).days)
        cycle = rhythm(days)
        out[cid] = {"last": days[-1], "days": since, "cycle": cycle,
                    "status": status(since, cycle)}
    return out


def inactive(balance, days_since, open_invoices=0):
    """True for a customer the customers list files under "Inactive" (the
    owner, 2026-12-17: "0 Balance, no order for at least 2 years";
    "never-ordered = Inactive is fine").

    `balance` is what the customer owes (a credit is a balance too, so it
    keeps the customer active, as does an open invoice); `days_since` is how
    long ago the last order was (customer_flags()['days']), None when the
    customer has no stored order at all."""
    if abs(balance or 0) > 0.004 or open_invoices:
        return False
    return days_since is None or days_since > RULES["inactive_days"]


def opportunities(orders, ids, today):
    """The customers most worth a call today, best first, for the top of the
    customers list (the owner, 2026-11-23: "Top 5 sales opportunities based on
    overdue, $$, and chance to close a sale base on schudule").

    A customer counts when its own rhythm says an order is DUE or OVERDUE (a
    Lapsed customer is a win-back, not a likely sale, and is left out). Each is
    worth its usual order (the median invoice total of the last 12 months, else
    of every stored invoice) times the chance its schedule gives: full while
    the customer is inside RULES['overdue'] gaps, then falling as the gaps go
    by (1.25 gaps late = 1, 2.5 gaps = a half).

    `orders` is book()['orders']; `ids` the customers to look at. Returns up to
    RULES['opportunities'] of {id, status, days, cycle, usual, score}."""
    since_day = today - timedelta(days=RULES["window_days"])
    out = []
    for cid in ids:
        sold = [(d, t) for d, t, _b, _n in orders.get(cid, ()) if t > 0]
        if not sold:
            continue
        days = sorted({d for d, _t in sold})
        since, cycle = max(0, (today - days[-1]).days), rhythm(days)
        st = status(since, cycle)
        if st not in (OVERDUE, DUE):
            continue
        usual = median([t for d, t in sold if d >= since_day] or [t for _d, t in sold])
        chance = min(1.0, RULES["overdue"] * cycle / since)
        out.append({"id": cid, "status": st, "days": since, "cycle": cycle,
                    "usual": usual, "score": usual * chance})
    out.sort(key=lambda r: -r["score"])
    return out[:RULES["opportunities"]]


def _year_ago(day):
    """The same day a year earlier (Feb 29 gives Feb 28)."""
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return day.replace(year=day.year - 1, day=28)


def _change(now, before):
    """How much `now` is above or below `before`, in whole percent; None when
    there is nothing to compare with."""
    return round((now - before) / before * 100) if before > 0 else None


def sales(orders, ids, today):
    """Sales to the customers `ids`, for the Sales box above the customers list
    (the owner, 2026-12-15: "Sales for this user ... start with Sale this
    month, but have a ddlb that allows for Sales YTD ... comparisons to the
    same period last YTD or last month", a pace chart for the month and "a bar
    chart / month" for the year).

    A sale is an invoice's total on the invoice's day: what was invoiced, not
    what was collected (credit memos are not read). Every comparison is over
    the SAME DAYS: the month so far against the first days of last month and
    of the same month last year; the year so far against last year to the same
    day. `orders` is book()['orders'].

      month  {label, days, now,
              last / year: {label, same, full, change},   # same = the same days
              pace: {now, last, year}}   # running totals, one figure per day of
                                         # the month; `now` stops at today
      ytd    {year, now, before, change, upto (this month's number),
              months: [{label, now, before}] for the twelve months}"""
    by_day = {}
    for cid in ids:
        for d, t, _b, _n in orders.get(cid, ()):
            by_day[d] = by_day.get(d, 0.0) + t

    def running(year, month, upto=None):
        total, out = 0.0, []
        for n in range(1, (upto or calendar.monthrange(year, month)[1]) + 1):
            total += by_day.get(date(year, month, n), 0.0)
            out.append(round(total, 2))
        return out

    now = running(today.year, today.month, today.day)

    def against(year, month, label):
        run = running(year, month)
        same = run[min(today.day, len(run)) - 1]
        return {"label": label, "same": same, "full": run[-1],
                "change": _change(now[-1], same), "run": run}

    before = (today.replace(day=1) - timedelta(days=1))
    last = against(before.year, before.month, before.strftime("%B"))
    year = against(today.year - 1, today.month, today.strftime("%B ") + str(today.year - 1))
    pace = {"now": now, "last": last.pop("run"), "year": year.pop("run")}

    year_ago = _year_ago(today)
    months = []
    for m in range(1, 13):
        months.append({
            "label": calendar.month_abbr[m],
            "now": round(sum(t for d, t in by_day.items()
                             if (d.year, d.month) == (today.year, m) and d <= today), 2),
            "before": round(sum(t for d, t in by_day.items()
                                if (d.year, d.month) == (today.year - 1, m)), 2)})
    ytd = sum(m["now"] for m in months)
    ytd_before = sum(t for d, t in by_day.items() if d.year == today.year - 1 and d <= year_ago)
    return {
        "month": {"label": today.strftime("%B"), "days": today.day, "now": now[-1],
                  "last": last, "year": year, "pace": pace},
        "ytd": {"year": today.year, "now": round(ytd, 2), "before": round(ytd_before, 2),
                "change": _change(ytd, ytd_before), "upto": today.month, "months": months},
    }


def performance(orders, ids, today):
    """Each customer's sales of the last 12 months against the 12 months before
    (the owner, 2026-12-17: "the account performance for the last 12 months as
    compared to the previous 12 months", for each customer on the customers
    list): {customer_id: {now, before, change}}.

    A sale is an invoice's total on the invoice's day, as in sales(). The 12
    months are RULES['window_days'], the same window the selling help uses;
    `change` is in whole percent, None when the earlier 12 months had no sale.
    A customer with no sale in either period is left out. `orders` is
    book()['orders']."""
    win = today - timedelta(days=RULES["window_days"])
    before = win - timedelta(days=RULES["window_days"])
    out = {}
    for cid in ids:
        now = sum(t for d, t, _b, _n in orders.get(cid, ()) if win < d <= today)
        was = sum(t for d, t, _b, _n in orders.get(cid, ()) if before < d <= win)
        if now > 0.004 or was > 0.004:
            out[cid] = {"now": round(now, 2), "before": round(was, 2),
                        "change": _change(now, was)}
    return out


def channel_fee(year, cases):
    """What Satla keeps for a month's cases of a handled channel
    (RULES['channel_fee']): cases x the year's fee, never under the year's
    monthly minimum. The minimum counts from the first day of the month (the
    owner, 2026-12-17: "let's go with 10K")."""
    fees = RULES["channel_fee"]
    rate, least = fees[max(y for y in fees if y <= year)] if year >= min(fees) else fees[min(fees)]
    return round(max(cases * rate, least), 2)


def channel_months(orders, closed, estimates, today):
    """A handled channel's profit and loss by month (KOVAL; the owner,
    2026-12-17: "Sales == Total Sales. Expenses == MMK and IL/Cook/Chicago
    Taxes. Profit = per-case-handling ... So, COGS == Sales - Expenses -
    per-case handling"), from the channel's first order to this month:

      [{month 'YYYY-MM', label, sales, city_tax, il_tax, il_estimate, mmk,
        cases, profit, cogs, settled}]

    `orders`     [(day, cases, total, invoice_total)]: `total` the products,
                 `invoice_total` with the tax lines.
    `closed`     {month: {cases, il_tax, mmk}}, each key only when known: the
                 month's reconciled cases and Illinois tax, and the supplier
                 warehouse's fees for that month's OWN statement.
    `estimates`  {month: {cases, il_tax}}: what the warehouse's depletions
                 report shows as sold in the month and the Illinois tax on it.

    sales     the invoice totals, tax lines included ("Sales include tax").
    city_tax  the tax lines on the invoices: Cook and Chicago ("Let's just go
              with what's on the invoices").
    il_tax    the reconciled figure; before the month is reconciled, the
              estimate's tax PER CASE x the month's cases (`il_estimate`
              True); None when there is neither.
    mmk       the month's own statement; None until it is in.
    cases     the reconciled count; before that, the cases delivered (a
              pickup, a negative order, is not taken off).
    profit    channel_fee(); cogs = sales - city_tax - il_tax - mmk - profit,
              with a figure not known yet counted as 0 (`settled` False)."""
    by = {}
    for day, cases, total, invoice_total in orders:
        m = by.setdefault(day.strftime("%Y-%m"), [0.0, 0.0, 0.0])
        m[0] += invoice_total
        m[1] += invoice_total - total
        m[2] += max(cases, 0.0)
    if not by:
        return []
    out, (year, month) = [], map(int, min(by).split("-"))
    while (year, month) <= (today.year, today.month):
        key = f"{year}-{month:02d}"
        sales, city, cases = by.get(key, (0.0, 0.0, 0.0))
        known, guess = closed.get(key, {}), estimates.get(key, {})
        if known.get("cases") is not None:
            cases = known["cases"]
        il, estimated = known.get("il_tax"), False
        if il is None and (guess.get("cases") or 0) > 0:
            il, estimated = guess["il_tax"] / guess["cases"] * cases, True
        mmk, profit = known.get("mmk"), channel_fee(year, cases)
        out.append({
            "month": key, "label": calendar.month_name[month] + " " + str(year),
            "sales": round(sales, 2), "city_tax": round(city, 2),
            "il_tax": None if il is None else round(il, 2), "il_estimate": estimated,
            "mmk": None if mmk is None else round(mmk, 2), "cases": round(cases, 2),
            "profit": profit,
            "cogs": round(sales - city - (il or 0.0) - (mmk or 0.0) - profit, 2),
            "settled": il is not None and not estimated and mmk is not None})
        year, month = (year, month + 1) if month < 12 else (year + 1, 1)
    return out


def company_pnl(report, today, channel=None):
    """A company's profit and loss for this month and for the year so far,
    from its own books (the owner, 2026-12-18: "under the Past Due, can you
    put a line, and then a P&L statement?"):

      {'month': {income, cogs, gross, expenses, other, net}, 'ytd': {...},
       'without': what was taken out for the channel, in the same two parts,
                  {income, cogs, tax, mmk}; absent when nothing was}

    `report` is the stored QuickBooks Profit and Loss by month (the library's
    fetch_profit_and_loss()); None gives None. `other` is other income less
    other expenses; net = QuickBooks' Net Income.

    `channel` (the months of channel_months()) is given for every company; it
    changes only the one whose books hold RULES['channel_accounts'] (the
    owner, 2026-12-18: "IL box, exclude Koval Sales / Koval COGS / MMK Fees
    (Koval) / IL COOK CHI Taxes (exclude Koval)"). Taken out of that company:
    the channel's sales account and its cost account, whole; and from the
    expenses, month by month, the channel's Illinois tax and warehouse fees
    of the month BEFORE (the books carry them when they are paid), never more
    than the month's amount in the account they are paid into. Cook and
    Chicago tax is not taken out: the books show no account it is paid into."""
    if not report or not report.get("months"):
        return None
    months, groups, accounts = report["months"], report["groups"], report["accounts"]
    n, names = len(months), RULES["channel_accounts"]

    def line(key):
        return list(groups.get(key) or [0.0] * n)

    def account(key):
        return list(accounts.get(names[key]) or [0.0] * n)

    out = {k: [0.0] * n for k in ("income", "cogs", "tax", "mmk")}
    if channel and names["income"] in accounts:
        owed = {m["month"]: m for m in channel}
        out["income"], out["cogs"] = account("income"), account("cogs")
        tax, mmk = account("tax"), account("mmk")
        for i, month in enumerate(months):
            year, mon = map(int, month.split("-"))
            before = owed.get(f"{year}-{mon - 1:02d}" if mon > 1 else f"{year - 1}-12")
            if before:
                out["tax"][i] = max(0.0, min(before["il_tax"] or 0.0, tax[i]))
                out["mmk"][i] = max(0.0, min(before["mmk"] or 0.0, mmk[i]))
    income = [a - b for a, b in zip(line("Income"), out["income"])]
    cogs = [a - b for a, b in zip(line("COGS"), out["cogs"])]
    expenses = [a - t - m for a, t, m in zip(line("Expenses"), out["tax"], out["mmk"])]
    other = line("NetOtherIncome")
    this = months.index(today.strftime("%Y-%m")) if today.strftime("%Y-%m") in months else None

    def part(pick):
        i, c, e, o = (round(pick(v), 2) for v in (income, cogs, expenses, other))
        return {"income": i, "cogs": c, "gross": round(i - c, 2), "expenses": e,
                "other": o, "net": round(i - c - e + o, 2)}

    def one(v):
        return v[this] if this is not None else 0.0

    result = {"month": part(one), "ytd": part(sum)}
    if any(any(v) for v in out.values()):
        result["without"] = {"month": {k: round(one(v), 2) for k, v in out.items()},
                             "ytd": {k: round(sum(v), 2) for k, v in out.items()}}
    return result


BALANCE_LINES = ("cash", "receivable", "inventory", "other_assets", "assets",
                 "payable", "cards", "loans", "debts", "equity")


def balance(report):
    """Where a company stands on the day of its stored Balance Sheet (the
    owner, 2026-12-18, asked for it under each profit and loss): the lines of
    BALANCE_LINES. `report` is the library's fetch_balance_sheet(); None gives
    None. Every figure is QuickBooks' own: cash = its bank accounts,
    receivable = what customers owe, inventory = RULES['inventory_account'],
    other_assets = the rest of the assets (the balances between the companies
    are here), payable = what suppliers are owed, cards = credit cards, loans
    = every other debt (lines of credit, loans, due to the owners), equity =
    what is left: assets - debts."""
    if not report or "TotalAssets" not in report.get("groups", {}):
        return None
    g, accounts = report["groups"], report["accounts"]
    cash, owed = g.get("BankAccounts", 0.0), g.get("AR", 0.0)
    stock = accounts.get(RULES["inventory_account"], 0.0)
    assets, debts = g["TotalAssets"], g.get("Liabilities", 0.0)
    payable, cards = g.get("AP", 0.0), g.get("CreditCards", 0.0)
    out = {"cash": cash, "receivable": owed, "inventory": stock,
           "other_assets": assets - cash - owed - stock, "assets": assets,
           "payable": payable, "cards": cards, "loans": debts - payable - cards,
           "debts": debts, "equity": assets - debts}
    return {k: round(v, 2) for k, v in out.items()}


def channel_pnl(month):
    """One part of channel_months() (a month, or a year's totals) in the lines
    of company_pnl(): its sales as income, what is left for the goods as the
    cost, its taxes and warehouse fees as the expenses, and what Satla keeps
    as the net."""
    expenses = month["city_tax"] + (month["il_tax"] or 0.0) + (month["mmk"] or 0.0)
    return {"income": month["sales"], "cogs": month["cogs"],
            "gross": round(month["sales"] - month["cogs"], 2),
            "expenses": round(expenses, 2), "other": 0.0, "net": month["profit"]}


def brief(bk, cid, products, today, history=None):
    """Everything the customer page shows about what to sell to one customer.

    `bk` is book() for the customer's state; `products` is {sku: {...}} for the
    products that state sells today, each with name, brand, grape, reg (regular
    price, None = cannot be ordered), prev (what this customer last paid),
    hand (cases on hand as text), out (true when out of stock) and barred
    (true when this customer may not buy it: no licence for it).

    Returns a dict:
      figures   last order, usual gap and status; sales this year to date and
                the same days last year; products bought lately; open invoices
      bought    every product bought in the last 12 months, best seller first
                (what the asks, the gaps and "new" go by)
      ever      every product the customer EVER bought, best seller of all
                time first (the customer page's list; the owner, 2026-12-17:
                "all time instead of 12 months"): the same records as `bought`
                with `cases_ever`, `times_ever` (on how many days it was
                bought) and its own `rank`. `history` is this
                customer's buys from every invoice, {sku: {day: cases}}
                (book() of the customer's whole history); without it, the
                book's own stored invoices stand for "ever".
                A product marked `gone` in `products` (one the state no
                longer lists: discontinued) is in `ever` only, marked `gone`:
                it takes no part in `bought` or in anything suggested. `rank`
                counts the listed products only (None for a gone one),
                `rank_all` counts them all.
      winbacks  bought well, then stopped (LAPSED)
      gaps      carried by similar customers, not by this one
      peers     {n, similar}: how many customers `gaps` compares with, and
                whether they are of similar size or simply everyone
      new       first sold in the state lately, never bought by this customer
      asks      up to three things to ask for today, most pressing first
      due       [{sku, name, qty}]: the OVERDUE and DUE products that can be
                ordered now, at their usual quantity (New Order starts from it)
    A product that cannot be ordered, is out of stock or is barred to this
    customer is never suggested
    (winbacks, gaps, new, asks, due); `bought` and `ever` show it all the same.
    """
    R = RULES
    mine = bk["buys"].get(cid, {})
    orders = bk["orders"].get(cid, [])
    order_days = sorted({d for d, total, _b, _n in orders if total > 0})
    win = today - timedelta(days=R["window_days"])
    before = win - timedelta(days=R["window_days"])
    lately = today - timedelta(days=R["active_days"])
    my_cycle = rhythm(order_days)

    def sellable(sku):
        p = products.get(sku)
        return (p is not None and p["reg"] is not None and not p.get("out")
                and not p.get("barred"))

    # --- every product this customer bought, with its own rhythm --------------
    def record(sku, by_day):
        p = products[sku]
        days = sorted(by_day)
        since = max(0, (today - days[-1]).days)
        own = rhythm(days)
        cycle = own or my_cycle
        return {
            "sku": sku, "name": p["name"], "p": p,
            "cases": sum(q for d, q in by_day.items() if d > win),
            "cases_before": sum(q for d, q in by_day.items() if before < d <= win),
            "cases_all": sum(by_day.values()),
            "first": days[0], "last": days[-1], "since": since, "times": len(days),
            "qty": _usual(list(by_day.values())), "cycle": cycle, "own_cycle": own is not None,
            "status": status(since, cycle), "sellable": sellable(sku)}
    # QuickBooks holds old items the state no longer sells: they are left out
    known = [record(sku, by_day) for sku, by_day in mine.items()
             if sku in products and not products[sku].get("gone")]
    bought = sorted((m for m in known if m["cases"] > 0),
                    key=lambda m: (-m["cases"], m["name"].casefold()))
    for i, m in enumerate(bought, 1):
        m["rank"] = i
    top = bought[:R["top"]]

    # --- everything the customer ever bought (the customer page's list) -------
    # A product bought inside the stored invoices keeps the record the asks go
    # by (the same rhythm, usual quantity and status); an older one gets its
    # own from the days it was bought.
    by_sku = {m["sku"]: m for m in known}
    ever = []
    for sku, by_day in {**mine, **(history or {})}.items():
        if sku in products:
            ever.append({**(by_sku.get(sku) or record(sku, by_day)),
                         "cases_ever": sum(by_day.values()), "first": min(by_day),
                         "times_ever": len(by_day),
                         "gone": bool(products[sku].get("gone"))})
    ever.sort(key=lambda m: (-m["cases_ever"], m["name"].casefold()))
    listed = 0
    for i, m in enumerate(ever, 1):
        listed += not m["gone"]
        m["rank"], m["rank_all"] = (None if m["gone"] else listed), i

    winbacks = sorted(
        (m for m in known if m["status"] == LAPSED and m["sellable"]
         and max(m["cases"], m["cases_before"]) >= R["winback_min_cases"]),
        key=lambda m: (-m["cases_all"], m["name"].casefold()))[:R["winbacks"]]
    for m in winbacks:
        m["months"] = _months(m["first"], m["last"], today)

    # --- similar customers, and what they carry that this one does not -------
    year = {}                               # {customer: {sku: cases in the last 12 months}}
    for other, skus in bk["buys"].items():
        got = {s: c for s, c in ((s, sum(q for d, q in by_day.items() if d > win))
                                 for s, by_day in skus.items()) if c > 0}
        if got:
            year[other] = got
    volume = {c: sum(v.values()) for c, v in year.items()}
    my_volume = volume.get(cid, 0)
    others = [c for c in year if c != cid]
    band = [c for c in others
            if my_volume and (1 - R["peer_band"]) * my_volume <= volume[c] <= (1 + R["peer_band"]) * my_volume]
    similar = len(band) >= R["peer_min"]
    peers = band if similar else others
    gaps = []
    if peers:
        carried = {}
        for c in peers:
            for sku, n in year[c].items():
                carried.setdefault(sku, []).append(n)
        mine_now = {m["sku"] for m in bought} | {m["sku"] for m in winbacks}
        for sku, each in carried.items():
            if (sku in mine_now or not sellable(sku) or len(each) < R["gap_min_peers"]
                    or len(each) / len(peers) < R["gap_share"]):
                continue
            gaps.append({"sku": sku, "name": products[sku]["name"], "p": products[sku],
                         "n": len(each), "of": len(peers), "each": sum(each) / len(each)})
        gaps.sort(key=lambda x: (-x["n"], -x["each"], x["name"].casefold()))
        gaps = gaps[:R["gaps"]]

    def active(skus):                       # different products bought lately
        return sum(1 for by_day in skus.values() if any(d > lately for d in by_day))
    peer_active = (sum(active(bk["buys"][c]) for c in peers) / len(peers)) if peers else None

    # --- new in the state, never bought here ---------------------------------
    since_new = today - timedelta(days=R["new_days"])
    top_grape = {}                          # grape -> the rank of the best seller made of it
    for m in top:
        grape = (m["p"].get("grape") or "").strip()
        if grape:
            top_grape.setdefault(grape.casefold(), (m["rank"], grape))
    my_brands = {}
    for m in bought:
        brand = (m["p"].get("brand") or "").strip()
        if brand:
            my_brands[brand.casefold()] = my_brands.get(brand.casefold(), 0) + 1
    new = []
    for sku, first in bk["first"].items():
        if first < since_new or sku in mine or not sellable(sku):
            continue
        p = products[sku]
        grape, brand = (p.get("grape") or "").strip(), (p.get("brand") or "").strip()
        buyers = bk["buyers"].get(sku, 0)
        fit = 0
        if grape.casefold() in top_grape:
            rank, word = top_grape[grape.casefold()]
            fit, why = 2, f"{word} is their #{rank} seller of the last 12 months."
        elif brand.casefold() in my_brands:
            n = my_brands[brand.casefold()]
            fit, why = 1, f"They already buy {n} {brand} product{'' if n == 1 else 's'}."
        elif buyers > 1:
            why = f"{buyers} customers have bought it since it arrived."
        else:
            why = "New here."
        new.append({"sku": sku, "name": p["name"], "p": p, "first": first, "fit": fit,
                    "buyers": buyers, "why": why})
    new.sort(key=lambda x: (-x["fit"], -x["buyers"], x["name"].casefold()))
    new = new[:R["new"]]

    # --- what to ask for today ------------------------------------------------
    def reorder(m):
        text = f"Their #{m['rank']} seller of the last 12 months."
        if m["cycle"]:
            text += (f" Usually every {span(m['cycle'])}; it has been {span(m['since'])}.")
        return {"kind": "reorder", "sku": m["sku"], "qty": m["qty"],
                "lead": f"Reorder {m['name']}: {cases(m['qty'])} cs.", "text": text}
    ready = [m for m in bought if m["sellable"]]
    kinds = [
        [reorder(m) for m in ready if m["rank"] <= R["top"] and m["status"] == OVERDUE],
        [{"kind": "new", "sku": x["sku"], "qty": 1, "lead": f"Introduce the new {x['name']}: 1 cs.",
          "text": x["why"]} for x in new[:1]],
        [{"kind": "winback", "sku": m["sku"], "qty": m["qty"],
          "lead": f"Win back {m['name']}: {cases(m['qty'])} cs.",
          "text": f"Bought {cases(m['cases_all'])} cs {m['months']}, nothing in {span(m['since'])}."}
         for m in winbacks[:1]],
        [{"kind": "gap", "sku": x["sku"], "qty": 1, "lead": f"Add {x['name']}: 1 cs.",
          "text": f"Carried by {x['n']} of {x['of']} "
                  f"{'similar customers' if similar else 'customers'}."} for x in gaps[:1]],
        [reorder(m) for m in ready if m["status"] in (OVERDUE, DUE)],
    ]
    asks, used = [], set()
    for one_each in (True, False):          # one of each kind first, then whatever is left
        for kind in kinds:
            for a in kind:
                if len(asks) < R["asks"] and a["sku"] not in used:
                    asks.append(a)
                    used.add(a["sku"])
                    if one_each:
                        break
    due = [{"sku": m["sku"], "name": m["name"], "qty": m["qty"]}
           for m in ready if m["status"] in (OVERDUE, DUE)]

    # --- the four figures -----------------------------------------------------
    last_year = _year_ago(today)
    ytd = sum(t for d, t, _b, _n in orders if d.year == today.year and d <= today)
    ytd_before = sum(t for d, t, _b, _n in orders if d.year == today.year - 1 and d <= last_year)
    unpaid = [(d, b) for d, _t, b, _n in orders if b > 0.004]
    since = max(0, (today - order_days[-1]).days) if order_days else None
    figures = {
        "last": order_days[-1] if order_days else None, "since": since, "cycle": my_cycle,
        "status": status(since, my_cycle) if since is not None else None,
        "ytd": ytd, "ytd_before": ytd_before,
        "ytd_change": _change(ytd, ytd_before),
        "active": active(mine), "peer_active": peer_active,
        "open": len(unpaid),
        "open_oldest": max(0, (today - min(d for d, _b in unpaid)).days) if unpaid else None,
    }
    return {"figures": figures, "bought": bought, "ever": ever, "winbacks": winbacks, "gaps": gaps,
            "peers": {"n": len(peers), "similar": similar}, "new": new, "asks": asks, "due": due}
