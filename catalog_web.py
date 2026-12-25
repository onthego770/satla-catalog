"""catalog.satlaspirits.com: the salesman catalog site (Stage 1: sign in, catalog,
product page; Stage 2: customers, customer page with order history, invoice;
Stage 3: New Order and Copy Order, sent as an email; Admin pages for logins and
for editing, adding and deleting catalog items).

Illinois and Florida are kept completely apart (owner, 2026-11-15): each has its
own products, stock, prices, customers and orders. A login is given the states
it may use; the switch in the header picks the one every page shows (`g.state`).
The states themselves come from the library's STATES table by way of the
refresh, so nothing in this file names a state.

Run by gunicorn as the systemd service `catalog-web` (127.0.0.1:5001) behind
Caddy, the same arrangement as orders.satlaspirits.com.

This worker reads ONLY Catalog.db (and, for an admin, writes item data to it:
catalog_items.py). It never calls QuickBooks or MMK: prices and
on hand come from the snapshot that `manage.py refresh` stores on a timer (see
catalog_live.py), so a page view cannot disturb the QuickBooks token or the MMK
login. Nothing on the site is visible without signing in.

An order is never stored: it lives in the salesman's browser until Send, and
Send turns it into one email through the library's mail_send.send_mail().

Local test over plain http: CATALOG_WEB_INSECURE=1 (relaxes the HTTPS-only cookie).
"""
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from zoneinfo import ZoneInfo

from flask import (Flask, Response, abort, g, jsonify, redirect, render_template, request,
                   send_file, send_from_directory, session, url_for)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

import catalog_db as db
import catalog_insight as insight
import catalog_items as items
import catalog_pricelist as pricelist
import catalog_source as source
from urllib.parse import quote_plus, urlsplit

CONFIG_PATH = db.ROOT.parent / "config" / "catalog_config.json"
PHOTO_DIR = db.ROOT / "photos"
OFFICE_TZ = ZoneInfo("America/Chicago")
LIBRARY = db.ROOT.parent / "qbo_scripts"          # the existing API library
MIN_PASSWORD = 8

app = Flask(__name__)
# Behind Caddy: trust one proxy hop so the visitor's address (login throttle) and
# the https scheme (secure cookie) are the real ones.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.secret_key = json.loads(CONFIG_PATH.read_text())["secret_key"]
app.config.update(
    SESSION_COOKIE_NAME="satla_catalog",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("CATALOG_WEB_INSECURE") != "1",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    MAX_CONTENT_LENGTH=6 * 1024 * 1024,        # the largest post is an item's two photos
)

LIST_PDF_MAX = 30 * 1024 * 1024             # a supplier's price list, uploaded by an admin

# Brute-force throttle for /login: recent failures per visitor address.
# In-process, which is enough for a single worker.
_LOGIN_FAILS = {}
_MAX_FAILS = 8
_FAIL_WINDOW = 300


SIGNIN_LOG = db.ROOT / "logs" / "signin.log"


def _journal_signin_fail(ip, email, password, why):
    """One line per REFUSED sign-in, so "why can't I sign in" has an answer.

    Records the time, the visitor's address, the email typed and the reason.
    NEVER the password: only whether it began or ended with a space, which is
    what a tablet keyboard adds. Best-effort: a log failure must not break
    the sign-in page.
    """
    if password != password.strip():
        why += "; password typed with a space at the start or end"
    try:
        SIGNIN_LOG.parent.mkdir(parents=True, exist_ok=True)
        new = not SIGNIN_LOG.exists()
        with open(SIGNIN_LOG, "a") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} REFUSED ip={ip} "
                    f"email={email[:80]!r}: {why}\n")
        if new:
            SIGNIN_LOG.chmod(0o600)
    except OSError as e:
        print(f"warning: could not journal a sign-in ({e}).", file=sys.stderr)


def _throttled(ip):
    now = time.time()
    recent = [t for t in _LOGIN_FAILS.get(ip, []) if now - t < _FAIL_WINDOW]
    _LOGIN_FAILS[ip] = recent
    return len(recent) >= _MAX_FAILS


@app.before_request
def _open_db():
    g.db = db.connect()
    g.user = g.real = None
    g.states, g.allowed, g.state = {}, [], None
    uid = session.get("uid")
    if uid:
        user = db.user_by_id(g.db, uid)
        if user and user["active"]:
            # g.real: the person who signed in. g.user: whose site is shown,
            # which is another login while an admin has "View as" on (the
            # owner, 2026-12-16; see view_as()). Everything a page shows or
            # allows follows g.user; an email or a record carries g.real.
            g.user = g.real = user
            if session.get("view_as"):
                other = db.user_by_id(g.db, session["view_as"]) if user["is_admin"] else None
                if other and other["active"] and not other["is_admin"]:
                    g.user = user = other
                else:
                    session.pop("view_as")
            # g.states: every state the site knows. g.allowed: the ones this
            # login may use. g.state: the one the switch is on.
            g.states = db.states(g.db)
            mine = db.user_states(user)
            g.allowed = [code for code in g.states if code in mine]
            if session.get("state") in g.allowed:
                g.state = session["state"]
            elif g.allowed:
                g.state = g.allowed[0]
        else:
            session.clear()


@app.teardown_request
def _close_db(_exc):
    con = g.pop("db", None)
    if con is not None:
        con.close()


@app.before_request
def _check_form_token():
    """Every form a signed-in person posts must carry the token this site put
    in the page, so another website cannot post on their behalf."""
    if request.method == "POST" and g.user is not None:
        if request.endpoint == "admin_price_list" and g.user["is_admin"]:
            request.max_content_length = LIST_PDF_MAX      # a supplier's PDF is larger than a photo
        sent = request.form.get("csrf") or ""
        if not secrets.compare_digest(sent, session.get("csrf") or "-"):
            abort(400)


def _form_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return redirect(url_for("login", next=request.full_path.rstrip("?")))
        if not g.user["is_admin"]:
            abort(404)
        return view(*args, **kwargs)
    return wrapped


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            if request.path.startswith("/photo/"):
                abort(401)
            return redirect(url_for("login", next=request.full_path.rstrip("?")))
        if g.state is None:
            return render_template("message.html", title="No state yet", message=(
                "This login has not been given a state yet. "
                "Ask an admin to tick one for you on the Admin page.")), 403
        return view(*args, **kwargs)
    return wrapped


def _use_state(code):
    """A page that belongs to one state (a customer, an invoice, an order): refuse
    it to a login without that state, and move the switch to it."""
    if code not in g.allowed:
        abort(404)
    if code != g.state:
        session["state"] = g.state = code


def _state_name(code):
    return g.states[code]["name"]


def _order_to(code):
    """Where an order for a customer of this state is emailed: the state's
    `order_email` in the library's STATES (the owner, 2026-11-17: each state's
    orders go to their own address). '' when the state has none."""
    return g.states[code].get("order_email") or ""


def _price_list(code):
    """True for a choice on the switch that is a supplier's price list held in
    Catalog.db (the Meat list; `price_list` in db.states()): it has no stock
    and no orders, only items to look at (the owner, 2026-11-18: "View only
    first"). Whether it has customers is a separate matter: _has_customers()."""
    return bool(g.states[code].get("price_list"))


def _has_customers(code):
    """Whether the signed-in person gets this state's Customers pages: the
    state has a QuickBooks company its customers are read from (`customers` in
    db.states(): every state, and a price list that has one), and its row does
    not keep them to admins (`customers_admin_only`; the owner, 2026-11-27, on
    a customer list for Meat: "yes, admins only")."""
    info = g.states[code]
    return (bool(info.get("customers", not info.get("price_list")))
            and (bool(g.user["is_admin"]) or not info.get("customers_admin_only")))


def _takes_orders(code):
    """Whether New Order and Copy Order exist for this state's customers: not
    for a price list (Meat is view only; its customers are there to look at)."""
    return not _price_list(code)


def _sees_prices(code):
    """Whether the signed-in person sees this state's prices: everyone, unless
    the state's row says admins only (the owner, 2026-11-18, on the Meat
    prices: "Admins only")."""
    return bool(g.user["is_admin"]) or not g.states[code].get("price_admin_only")


@app.context_processor
def _asset_version():
    def asset(name):
        path = db.ROOT / "static" / name
        return url_for("static", filename=name, v=int(path.stat().st_mtime))
    return {"asset": asset, "form_token": _form_token, "has_customers": _has_customers,
            "view_as_choices": _view_as_choices}


@app.after_request
def _no_store(resp):
    # Pages hold prices and stock: never let a shared cache keep them.
    if resp.mimetype == "text/html":
        resp.headers["Cache-Control"] = "no-store"
    return resp


# --- sign in ------------------------------------------------------------------

def _safe_next(target):
    """Only ever redirect to a path on this site."""
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return url_for("catalog")


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user is not None:
        return redirect(url_for("catalog"))
    error = None
    email = ""
    if request.method == "POST":
        ip = request.remote_addr or "?"
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        if _throttled(ip):
            _journal_signin_fail(ip, email, password,
                                 "locked out after too many failed tries")
            return render_template("login.html", email=email, error=(
                "Too many failed attempts. Wait five minutes and try again.")), 429
        user = db.user_by_email(g.db, email)
        if user and user["active"] and check_password_hash(user["password_hash"], password):
            _LOGIN_FAILS.pop(ip, None)
            session.clear()
            session.permanent = True
            session["uid"] = user["id"]
            return redirect(_safe_next(request.args.get("next")))
        _LOGIN_FAILS.setdefault(ip, []).append(time.time())
        _journal_signin_fail(ip, email, password,
                             "no login with that email" if not user
                             else "that login is switched off" if not user["active"]
                             else "wrong password")
        error = "That email and password do not match a login."
    return render_template("login.html", email=email, error=error)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


def _view_as_choices():
    """The logins an admin can view the site as: the active ones that are not
    admins (an admin's site is the same as the viewer's own). [] for anyone
    who is not an admin."""
    if g.real is None or not g.real["is_admin"]:
        return []
    return [u for u in db.users(g.db) if u["active"] and not u["is_admin"]]


@app.route("/view-as", methods=["POST"])
def view_as():
    """An admin's "View as" (the owner, 2026-12-16: "mimic the whole login for
    the sales person ... Yoel is having to log into Henry's account to see what
    he sees"): from here on every page is the one that login would get (their
    states, their customers, no Admin tab) until "Back to me". Only what is
    SHOWN changes: an order or invoice email sent meanwhile still carries the
    admin's own name and address (g.real)."""
    if g.real is None or not g.real["is_admin"]:
        abort(404)
    uid = request.form.get("uid") or ""
    if not request.form.get("back") and any(str(u["id"]) == uid for u in _view_as_choices()):
        session["view_as"] = int(uid)
    else:
        session.pop("view_as", None)
    back = urlsplit(request.referrer or "").path
    return redirect(back if back in (url_for("catalog"), url_for("customers")) else url_for("catalog"))


@app.route("/state", methods=["POST"])
@login_required
def set_state():
    """The header switch: show another state's catalog and customers."""
    code = request.form.get("state")
    if code not in g.allowed:
        abort(400)
    session["state"] = code
    section = request.form.get("section")
    if section == "items" and g.user["is_admin"]:    # each Items page is a list for each state
        return redirect(url_for({"history": "admin_history", "inactive": "admin_inactive"}
                                .get(request.form.get("page"), "admin_items")))
    return redirect(url_for(section if section in ("customers", "orders")
                            and _has_customers(code) else "catalog"))


# --- catalog ------------------------------------------------------------------
# A state's catalog is db.state_products(): the catalog products that have a
# record in that state's inventory (Illinois, a record in MMK; Florida, an active
# item in QuickBooks Florida), in stock or not. Florida also lists the QuickBooks
# Florida items that have no catalog entry yet, marked "Not in catalog" (the
# owner, 2026-11-15: "This gives us an idea of what is missing").

@app.route("/")
def home():
    return redirect(url_for("catalog"))


def _kfp(r):
    """Kosher for Passover, the owner's rule (2026-11-15): every wine is, all
    year round; anything else only when the product data says "Yes"."""
    return "Yes" if r["category"] == "Wine" else r["kfp"]


@app.route("/catalog")
@login_required
def catalog():
    # Short keys keep the page small; the grid needs no descriptions.
    # `x` marks an item with no catalog entry.
    # `out` marks an item with no stock (see _out()).
    have = db.snapshot(g.db, db.inv_source(g.state))["data"]
    if _price_list(g.state):
        return _list_page(have or {})
    rows = db.state_products(g.db, g.state)
    products = [{
        "sku": r["sku"], "name": r["name"], "size": r["size"], "brand": r["brand"],
        "cat": r["category"], "type": r["type"], "sweet": r["sweetness"],
        "grape": r["grape"], "country": r["country"], "region": r["region"],
        "mev": r["mevushal"], "kfp": _kfp(r), "org": r["organic"], "vint": r["vintage"],
        **({"x": 1} if r["uncataloged"] else {}),
        **({"pv": r["photo_v"]} if r["photo_v"] else {}),
        **({"out": 1} if _out(have, r["sku"]) else {}),
    } for r in rows]
    return render_template("catalog.html", products=products, pdf_url=url_for("list_pdf"),
                           prices=_sees_prices(g.state), kinds=pricelist.kinds(rows))


def _list_page(have):
    """The catalog page of a price list: a table like the supplier's sheet (the
    owner, 2026-11-18: "Spreadsheet layout similar to the PDF. Meaning, rows
    and columns", "include the small pics", and the price "in an editable text
    box"). Rows keep the sheet's order (`n`; pricelist.ordered()). The price goes out only to
    someone who may see it, and only an admin gets the address that saves it."""
    prices = (db.snapshot(g.db, db.qbo_source(g.state))["data"] or {}) if _sees_prices(g.state) else None
    meat = items.meat_all(g.db)
    products = [{
        "sku": r["sku"], "name": r["name"], "size": r["size"], "brand": r["brand"],
        "cat": r["category"], "upc": r["upc"], "n": n,
        # What the search also finds: cut, hechsher, Beis Yosef, condition (fresh / frozen / dry), packaging.
        **({"more": more} if (more := " ".join(
            "Beis Yosef" if col == "beis_yosef" else v
            for col, v in meat.get(r["sku"], {}).items())) else {}),
        # What the page's filter buttons go by (static/catalog.js, LIST_FG).
        **{key: ("Beis Yosef" if col == "beis_yosef" else v)
           for key, col in (("h", "hechsher"), ("by", "beis_yosef"), ("cut", "cut"),
                            ("ff", "fresh_frozen"), ("pk", "packaging"))
           if (v := meat.get(r["sku"], {}).get(col))},
        **({"pv": r["photo_v"]} if r["photo_v"] else {}),
        **({"price": (prices.get(r["sku"]) or {}).get("price")} if prices is not None else {}),
    } for n, r in enumerate(pricelist.ordered(g.db, g.state))]
    return render_template("catalog.html", products=products, prices=prices is not None,
                           pdf_url=url_for("list_pdf"),
                           price_url=url_for("admin_list_price") if g.user["is_admin"] else None,
                           upload_url=url_for("admin_price_list") if g.user["is_admin"] else None)


@app.route("/price-list.pdf", methods=["GET", "POST"])
@login_required
def list_pdf():
    """The state's sheet as a PDF to download: a price list's with the state's
    logo (the owner, 2026-11-18), a state's own catalog by category (the
    owner, 2026-11-26: "select multiple filters and then generate a catalog
    based on those"). `prices=1` adds the price column, for someone who may
    see prices; anyone else gets the sheet without it whatever they ask.
    `only` limits it to the items the page is showing (the owner, 2026-11-18:
    "the pdf only prints what's been filtered at that moment"). The page
    posts a form, because a few hundred item numbers do not fit in an address.
    `g1`, `g2`: what the page has grouped a state's own catalog by (the owner,
    2026-12-10: by type, country or winery, "two levels deep"); `only` is then
    every item shown, in the page's order, and the sheet keeps that order."""
    prices = request.values.get("prices") == "1" and _sees_prices(g.state)
    # `only`: the item numbers the page is showing just now (its search, section
    # and brand), separated by commas; absent = the whole list.
    only, part = None, False
    group = tuple(dict.fromkeys(k for k in (request.values.get("g1"), request.values.get("g2"))
                                if k in pricelist.GROUP_BY))
    if request.values.get("only"):
        held = {p["sku"] for p in db.state_products(g.db, g.state)}
        asked = request.values["only"].split("\n" if "\n" in request.values["only"] else ",")
        only = held & set(asked)
        if not only:
            abort(404)
        part = only != held
        if group and not _price_list(g.state):
            only = [sku for sku in dict.fromkeys(asked) if sku in held]
        elif not part:
            only = None
    if only is None or _price_list(g.state):
        group = ()
    try:
        path = pricelist.pdf_file(g.db, g.state, prices, only, group)
    except RuntimeError as e:
        app.logger.error("price list PDF failed: %s", e)
        return render_template("message.html", title="The PDF could not be made", message=(
            "The server could not make the PDF just now. Try again in a minute.")), 503
    today = datetime.now(OFFICE_TZ).strftime("%Y-%m-%d")
    resp = send_file(path, mimetype="application/pdf", as_attachment=True, max_age=0,
                     download_name=f"Satla-{_state_name(g.state)}-"
                                   f"{'price-list' if _price_list(g.state) or prices else 'catalog'}-{today}"
                                   f"{'-selection' if part else ''}"
                                   f"{'' if prices else '-no-prices'}.pdf")
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _typed_price(text):
    """A price as an admin typed it ("14.04", "$1,200"): a float, or None for a
    blank box. ValueError when it is not a price."""
    text = (text or "").strip().replace("$", "").replace(",", "")
    price = round(float(text), 2) if text else None
    if price is not None and not 0 <= price <= 99999:      # also refuses "nan"
        raise ValueError(text)
    return price


@app.route("/admin/list-price", methods=["POST"])
@admin_required
def admin_list_price():
    """Save one price typed on a price list's catalog page. Answers JSON:
    {'ok': True, 'price': number or None} or {'ok': False, 'error': text}."""
    sku = request.form.get("sku") or ""
    if g.state is None or not _price_list(g.state):
        abort(400)
    try:
        price = _typed_price(request.form.get("price"))
    except ValueError:
        return jsonify(ok=False, error="Type a price such as 14.04, or leave it blank."), 400
    if not db.set_list_price(g.db, g.state, sku, price, g.user["name"]):
        return jsonify(ok=False, error="That item is not on the list."), 404
    return jsonify(ok=True, price=price)


@app.route("/admin/price-list", methods=["GET", "POST"])
@admin_required
def admin_price_list():
    """Upload a newer issue of one of a price list's supplier lists (the owner,
    2026-11-19: "an Upload box where I can enter in either a new CHB pdf or
    Springfield pdf so you can parse it and update all the items and add any
    new items"). Three steps on one page: choose the PDF; see what it would
    change (nothing is changed yet); confirm. The reading and the loading are
    pricelist.upload_read() and upload_apply()."""
    if g.state is None or not _price_list(g.state):
        abort(404)
    page = dict(state_name=_state_name(g.state),
                lists=sorted({v.get("list") for v in (db.snapshot(g.db, db.extra_source(g.state))["data"]
                                                      or {}).values() if v.get("list")}))
    if request.method == "GET" and request.args.get("job"):
        # A load that was confirmed: still running (the page asks again), done, or failed.
        how = pricelist.upload_state(g.state, request.args["job"])
        if how is None:
            return redirect(url_for("admin_price_list"))
        if how.get("running"):
            return render_template("pricelist.html", **page, running=True)
        if how["ok"]:
            return render_template("pricelist.html", **page, done=how["message"])
        app.logger.error("price list upload failed: %s", how["message"])
        return render_template("pricelist.html", **page, problem=(
            f"The list was NOT loaded, or only part of it. {how['message']} "
            "Look at the list and at Items › Item history before trying again."))
    if request.method == "GET":
        return render_template("pricelist.html", **page)
    if request.form.get("action") == "read":
        f = request.files.get("file")
        data = f.read(LIST_PDF_MAX + 1) if f and f.filename else b""
        if not data.startswith(b"%PDF"):
            return render_template("pricelist.html", **page, problem=(
                "Choose the supplier's price list as a PDF file, then press Read the list."))
        try:
            token, seen = pricelist.upload_read(g.state, data)
        except RuntimeError as e:
            return render_template("pricelist.html", **page, problem=f"The list was not read. {e}")
        return render_template("pricelist.html", **page, token=token, seen=seen, file_name=f.filename)
    token = request.form.get("token") or ""
    seen = pricelist.upload_seen(token)
    if seen is None:
        return render_template("pricelist.html", **page, problem=(
            "That upload is no longer here. Choose the file again."))
    add = set(request.form.getlist("add"))
    # The price boxes: only a price typed over what the box held is a choice.
    prices, bad = {}, []
    for box, rows in (("newprice", seen["new"]),):
        for n, r in enumerate(rows):
            try:
                price = _typed_price(request.form.get(f"{box}-{n}"))
            except ValueError:
                bad.append(r["name"])
                continue
            if price != (None if r["price"] is None else round(r["price"], 2)):
                prices[r["sku"]] = r["price"] = price       # shown again if the page comes back
    if bad:
        return render_template("pricelist.html", **page, token=token, seen=seen,
                               file_name=request.form.get("file_name") or "This file", problem=(
            "Nothing was loaded. Type a price such as 14.04, or leave the box blank, for: "
            + ", ".join(bad) + "."))
    choices = {
        "sections": {r["sku"]: " ".join((request.form.get(f"section-{n}") or "").split())[:60]
                     for n, r in enumerate(seen["new"]) if not r["section"]},
        "leave": [r["sku"] for r in seen["new"] if r["sku"] not in add],
        "prices": prices,
    }
    try:
        pricelist.upload_apply(g.state, token, choices, g.user["name"])
    except RuntimeError as e:
        return render_template("pricelist.html", **page, problem=f"The list was NOT loaded: {e}.")
    return redirect(url_for("admin_price_list", job=token))


_out = db.out          # out of stock: the rule is db.out(), which the PDF sheet uses too


def _when(stamp):
    """A stored UTC stamp as {'iso', 'text'}; text is office (Central) time, and
    the page rewrites it into the viewer's own time zone."""
    if not stamp:
        return None
    dt = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    local = dt.astimezone(OFFICE_TZ)
    return {"iso": stamp, "text": local.strftime("%b %-d, %-I:%M %p") + " Central"}


def _cases(value):
    """Cases as text, to two decimals at most: 12, 3.5, 54.17 (never 12.0)."""
    return f"{round(value, 2):g}"


def _pack(row):
    """A product's pack as an order line shows it, "6 x 750ml": bottles per case
    x bottle size. The size alone when the bottles per case are not known, ""
    when neither is."""
    size = (row["size"] or "").replace(" ", "")
    bpc = row["bottles_per_case"]
    return f"{_cases(bpc)} x {size}" if bpc and size else size


def _state_figures(sku, state):
    """Regular price per case and cases on hand in one state, from the last
    snapshot: the price from that state's QuickBooks company, on hand from its
    inventory system."""
    qbo, inv = db.snapshot(g.db, db.qbo_source(state)), db.snapshot(g.db, db.inv_source(state))
    name = _state_name(state)

    if _price_list(state):
        # A price list: the list's own price, and no stock figure at all.
        listed = (qbo["data"] or {}).get(sku) or {}
        price = ({"text": "No price on the list", "muted": True} if listed.get("price") is None
                 else {"text": f"${listed['price']:,.2f}", "muted": False})
        edited = listed.get("edited")
        return {"state": name, "price": price, "hand": None, "list": True,
                "edited": edited and {"by": edited["by"], "at": _when(edited["at"]),
                                      "was": None if edited["was"] is None else f"${edited['was']:,.2f}"},
                "sources": [{"label": "Price: " + g.states[state]["inventory"],
                             "as_of": _when(qbo["fetched_at"]), "stale": False,
                             "tried": _when(qbo["attempted_at"])}]}
    if qbo["data"] is None:
        price = {"text": "Unavailable", "muted": True}
    elif (qbo["data"].get(sku) or {}).get("price") is None:
        price = {"text": f"No price in QuickBooks {name}", "muted": True}
    else:
        price = {"text": f"${qbo['data'][sku]['price']:,.2f}", "muted": False}
    if inv["data"] is None:
        hand = {"text": "Unavailable", "muted": True}
    elif inv["data"].get(sku) is None:
        hand = {"text": "—", "muted": True}
    else:
        hand = {"text": _cases(inv["data"][sku]), "muted": False, "out": _out(inv["data"], sku)}

    sources = []
    for label, snap in ((f"Regular price: QuickBooks {name}", qbo),
                        (f"On hand: {g.states[state]['inventory']}", inv)):
        sources.append({"label": label, "as_of": _when(snap["fetched_at"]),
                        "stale": not snap["ok"], "tried": _when(snap["attempted_at"])})
    return {"state": name, "price": price, "hand": hand, "sources": sources}


@app.route("/product/<path:sku>")
@login_required
def product(sku):
    p = db.state_product(g.db, g.state, sku)
    if p is None:
        other = db.product(g.db, sku)
        if other is None:
            abort(404)
        if db.snapshot(g.db, db.inv_source(g.state))["data"] is not None:
            return render_template("message.html", title="Not in this state", message=(
                f"{other['name']} is not in the {_state_name(g.state)} catalog.")), 404
        p = dict(other, uncataloged=False)      # inventory never read yet: show it
    bpc = p["bottles_per_case"]
    listed = _price_list(g.state)
    meat = items.meat_of(g.db, sku) if listed else {}
    facts = [(label, value) for label, value in (
        ("Brand", p["brand"]), ("Category", p["category"]), ("Sub Category", meat.get("cut")),
        # The hechsher an admin set; until then, the kosher line the supplier printed.
        ("Hechsher", meat.get("hechsher") or p["certifier"]),
        ("Beis Yosef", meat.get("beis_yosef")), ("Condition", meat.get("fresh_frozen")),
        ("Packaging", meat.get("packaging")), ("Pack / Weight", p["size"]), ("UPC", p["upc"]),
        ("SKU", p["sku"])) if value
    ] if listed else [
        ("Brand", p["brand"]), ("Category", p["category"]), ("Type", p["type"]),
        ("Style", p["style"]), ("Sweetness", p["sweetness"]), ("Grape / base", p["grape"]),
        ("Country", p["country"]), ("Region", p["region"]),
        ("Sub-region / appellation", p["subregion"]), ("ABV", p["abv"]),
        ("Vintage", p["vintage"]), ("Bottle size", p["size"]),
        ("Bottles per case", _cases(bpc) if bpc else ""),
        ("Mevushal", p["mevushal"]), ("Organic", p["organic"]),
        ("Kosher certifier", p["certifier"]), *([("UPC", p["upc"])] if p["upc"] else []),
        ("SKU", p["sku"]),
    ]
    return render_template("product.html", p=p, facts=facts,
                           live=_state_figures(sku, g.state) if _sees_prices(g.state) else None,
                           inventory_name=g.states[g.state]["inventory"],
                           out=_out(db.snapshot(g.db, db.inv_source(g.state))["data"], sku),
                           can_add=bool(p["uncataloged"]) and items.inventory_item(g.db, sku) is not None,
                           in_states=[] if p["uncataloged"] else items.catalog_states(g.db, sku),
                           # Copy is between states that sell the same drinks, never
                           # to or from a price list.
                           all_states=[] if listed else
                           [st for st in g.states if not _price_list(st)])


# --- customers and order history (Stage 2) ------------------------------------
# Everything here is the last copy read from each state's QuickBooks company by
# the refresh timer. A customer belongs to the state whose QuickBooks company
# holds it. Customers and orders come from QuickBooks only, so KOVAL customers
# and orders, which live only in MMK, never appear.


@app.template_filter("money")
def money(value):
    """$1,234.50; a negative amount as -$20.00."""
    value = value or 0
    return f"{'-' if value < 0 else ''}${abs(value):,.2f}"


def _day(iso_date):
    """'2026-11-03' as 'Nov 3, 2026'."""
    return datetime.strptime(iso_date, "%Y-%m-%d").strftime("%b %-d, %Y")


def _qbo_sources(companies):
    out = []
    for code in companies:
        snap = db.snapshot(g.db, db.company_source(code))
        out.append({"label": _state_name(code), "as_of": _when(snap["fetched_at"]),
                    "stale": not snap["ok"]})
    return out


def _whose():
    """Whose customers the signed-in person sees: None = everyone's (an admin),
    otherwise their own name, matched to the customer's SALESMAN field in
    QuickBooks. The owner, 2026-11-15: "Each salesman should see only their own
    customers, However Yoel and Dovid are Admins, so we can see everything." """
    return None if g.user["is_admin"] else g.user["name"]


def _customer(company, cid):
    """The customer, or a 404 when it does not exist or is not this person's.
    Every page about one customer (its page, invoices, orders) goes through here."""
    if not _has_customers(company):
        abort(404)
    c = db.customer(g.db, company, cid, _whose())
    if c is None:
        abort(404)
    return c


# --- What to sell (owner, 2026-11-19) -------------------------------------------
# Worked out from the stored invoices each time a page is built; nothing is
# typed in and nothing is stored. The rules are in catalog_insight.py.

_BOOKS = {}          # {state: (the stamp of its invoice read, insight.book())}


def _today():
    """Today at the office (Central time)."""
    return datetime.now(OFFICE_TZ).date()


def _date(iso_date):
    return datetime.strptime(iso_date, "%Y-%m-%d").date()


def _book(company):
    """insight.book() for one state's invoices, kept in this worker until the
    refresh reads them again (sorting them out for every page view would be
    wasted work on a small server). A price list's invoices are not tied to
    its items by item number, so a line with none counts under its name."""
    stamp = db.snapshot(g.db, db.company_source(company))["attempted_at"]
    held = _BOOKS.get(company)
    if held is None or held[0] != stamp:
        held = _BOOKS[company] = (stamp, insight.book(db.company_invoices(g.db, company),
                                                      by_name=_price_list(company)))
    return held[1]


def _invoiced_products(company, older=None):
    """The `products` of insight.brief() for a state with no orders (a price
    list with customers: Meat): everything its invoices name, called what
    QuickBooks calls it (without QuickBooks' category in front), or by its
    catalog entry where the invoice's item number is an item of the list.
    None can be ordered (`reg` None), so nothing is suggested: the customer
    page shows what was bought, how often and when. `page` says whether the
    name can link to a product page. `older` is {key: name} from invoices
    older than the stored ones (one customer's whole history), added so that
    "ever bought" can name them; `nosku` marks a line that had no item
    number, where the QuickBooks name stands in for it (not shown as a SKU)."""
    listed = {p["sku"]: p for p in db.state_products(g.db, company)}
    out = {}
    for key, name in {**(older or {}), **_book(company)["names"]}.items():
        p = listed.get(key)
        out[key] = {"sku": key, "name": p["name"] if p else (name.rsplit(":", 1)[-1].strip() or name),
                    "brand": p["brand"] if p else "", "grape": "", "page": p is not None,
                    "nosku": p is None and key == name, "reg": None, "prev": None, "hand": None}
    return out


def _brief(company, cid, today=None):
    """insight.brief() for one customer: what they buy, what they stopped
    buying, what similar customers carry, what is new, and what to ask for.
    The products are the ones New Order offers (_order_products()), so what is
    suggested is exactly what can be ordered.

    "What they buy" is of all time (the owner, 2026-12-17): the customer's
    whole invoice history, through the one call for invoices, sorted out by
    the same insight.book() as the state's stored invoices.

    Discontinued items (the owner, 2026-12-17: "a checkbox to add discontinued
    items", to look up what a customer paid for one): what the customer's
    invoices name by item number and the state does not list today (gone from
    its inventory, or hidden on the site), marked `gone`. They are in that
    list only, behind its tick box, never suggested and never orderable. A tax
    line is not a product (`tax` in the QuickBooks items read) and stays out."""
    ever = insight.book(db.get_customer_invoices(g.db, company, cid, days=None),
                        by_name=_price_list(company))
    if not _takes_orders(company):
        products = _invoiced_products(company, ever["names"])
    else:
        products = {p["sku"]: p for p in _order_products(company, cid, barred=True)}
        items = db.snapshot(g.db, db.qbo_source(company))["data"] or {}
        last = db.last_prices(g.db, company, cid)
        for sku, name in ever["names"].items():
            if sku in products or (items.get(sku) or {}).get("tax"):
                continue
            entry = db.product(g.db, sku) or {}          # its catalog entry, when it has one
            products[sku] = {
                "sku": sku, "name": entry["name"] if entry else (name.rsplit(":", 1)[-1].strip() or name),
                "brand": entry["brand"] if entry else "", "grape": entry["grape"] if entry else "",
                "country": entry["country"] if entry else "", "cat": entry["category"] if entry else "",
                "size": entry["size"] if entry else "", "page": False, "gone": True,
                "reg": None, "hand": None, "prev": _paid(last.get(sku))}
    return insight.brief(_book(company), cid, products, today or _today(),
                         history=ever["buys"].get(str(cid)))


@app.template_filter("shortday")
def shortday(day):
    """A date as 'Aug 14', with the year when it is not this year."""
    return day.strftime("%b %-d" if day.year == _today().year else "%b %-d, %Y")


@app.template_filter("cs")
def cs(value):
    return _cases(value)


@app.template_filter("span")
def span(days):
    return insight.span(days)


def _money_box(company, seen):
    """What the customers `seen` (rows of db.customers() of one state) owe, for
    the money box (the owner, 2026-12-15): "Total due" = QuickBooks' balances;
    "Total open" = what is still unpaid on their open invoices; "Past due" =
    the part on invoices past their due date, with the oldest due date."""
    ids = {r["id"] for r in seen}
    owing = [r for r in seen if (r["balance"] or 0) > 0.004]
    late = [r for r in seen if (r["overdue"] or 0) > 0.004]
    still_open = [v for v in db.get_customer_invoices(g.db, company, open_only=True)
                  if v["customer_id"] in ids]
    return {
        "due": sum(r["balance"] for r in owing), "due_customers": len(owing),
        "open": sum(v["balance"] or 0 for v in still_open), "open_n": len(still_open),
        "open_customers": len({v["customer_id"] for v in still_open}),
        "late": sum(r["overdue"] for r in late), "late_customers": len(late),
        "late_n": sum(r["overdue_n"] or 0 for r in late),
        "late_since": _date(min(r["overdue_since"] for r in late if r["overdue_since"]))
                      if any(r["overdue_since"] for r in late) else None,
    }


@app.route("/customers")
@login_required
def customers():
    if not _has_customers(g.state):
        return render_template("message.html", title="No customers here", message=(
            f"{_state_name(g.state)} has no customers for this login on this site. "
            "Use the switch at the top for a state's customers."))
    # Beside each customer: how long ago the last order was and where the
    # customer stands against its usual gap between orders (catalog_insight).
    flags = insight.customer_flags(
        {cid: [_date(d) for d in days] for cid, days in db.order_days(g.db, g.state).items()},
        _today())
    rows, seen = [], db.customers(g.db, g.state, _whose())
    # Above the list: what these customers owe in all, what is past due
    # (_money_box()), and the customers most worth a call today
    # (catalog_insight.opportunities()).
    names = {r["id"]: r for r in seen}
    # Sales (the owner, 2026-12-15: "Sales = only the current login
    # (salesman)"): the customers under the signed-in person's own name, also
    # for an admin. An admin with no customer under their name in this state
    # starts on the sales to everyone they see. An admin also gets a choice of
    # whose sales the box shows (the owner, 2026-12-16): everyone, or any one
    # salesman named on this state's customers.
    orders, me = _book(g.state)["orders"], db.salesman_key(g.user["name"])
    logins = {db.salesman_key(u["name"]): u["name"] for u in db.users(g.db)}
    people = {}                      # salesman as compared -> [name shown, customer ids]
    for r in seen:                   # shown as the login spells it, else as QuickBooks does
        key = db.salesman_key(r["salesman"])
        if key:
            people.setdefault(key, [logins.get(key) or " ".join(r["salesman"].split()), []])[1].append(r["id"])
    if _whose() is not None:         # a salesman: their own customers, no choice
        who, start = [("me", g.user["name"], [r["id"] for r in seen])], "me"
    else:
        who = [("", "All salesmen", [r["id"] for r in seen])] + sorted(
            ((k, v[0], v[1]) for k, v in people.items()), key=lambda w: w[1].casefold())
        start = me if me in people else ""
    sales = {k: insight.sales(orders, ids, _today()) for k, _n, ids in who}
    board = {
        **_money_box(g.state, seen),
        "sales": sales, "sales_who": [(k, n) for k, n, _i in who], "sales_start": start,
        "asks": [{**o, "name": names[o["id"]]["name"], "city": names[o["id"]]["city"],
                  "late": names[o["id"]]["overdue"] or 0}
                 for o in insight.opportunities(_book(g.state)["orders"], list(names), _today())],
    }
    # Beside each customer: the last 12 months' sales against the 12 months
    # before (the owner, 2026-12-17)
    perf = insight.performance(orders, [r["id"] for r in seen], _today())
    for r in seen:
        f = flags.get(r["id"])
        rows.append({"co": r["company"], "id": r["id"], "name": r["name"], "city": r["city"],
                     "st": r["state"],
                     # what the customer owes in all, and the part of it past due
                     "bal": round(r["balance"] or 0, 2), "late": round(r["overdue"] or 0, 2),
                     "open": r["open_n"] or 0,       # open invoices, for the "Open" button
                     # the Active | Inactive switch (the owner, 2026-12-17)
                     **({"yr": perf[r["id"]]} if r["id"] in perf else {}),
                     **({"off": 1} if insight.inactive(
                         r["balance"], f["days"] if f else None,
                         (r["open_n"] or 0) or (r["overdue"] or 0) > 0.004) else {}),
                     **({"days": f["days"], "flag": f["status"],
                         "rank": insight.ATTENTION[f["status"]]} if f else {})})
    return render_template("customers.html", customers=rows, mine=_whose() is not None,
                           board=board,
                           words=insight.STATUS_WORDS,
                           sources=_qbo_sources((g.state,)))


# How far back the customer page's invoice list can go: {?back= value: (the
# words, the days for db.get_customer_invoices(); None = no limit)}. The first
# is where the page starts.
INVOICE_SPANS = {"120": ("120 days", db.INVOICE_DAYS), "365": ("12 months", 365),
                 "730": ("2 years", 730), "all": ("Everything", None)}


@app.route("/customer/<company>/<cid>")
@login_required
def customer(company, cid):
    _use_state(company)
    c = _customer(company, cid)
    today = _today()
    # The invoice list, through the one call db.get_customer_invoices() (the
    # owner, 2026-12-15): the last 120 days and every invoice still open,
    # however old; "we could select further back" is the choice above the list
    # (?back=), which starts at 120 days each time. All / Open / Past Due and
    # the tick boxes work on what is listed (static/invoices.js).
    back = request.args.get("back", "")
    back = back if back in INVOICE_SPANS else next(iter(INVOICE_SPANS))
    invoices = [{"id": v["id"], "doc_number": v["doc_number"], "date": _day(v["txn_date"]),
                 "items": len(json.loads(v["lines"])), "total": v["total"],
                 "open": v["open"], "late": v["past_due"], "balance": v["balance"] or 0}
                for v in db.get_customer_invoices(g.db, company, cid, days=INVOICE_SPANS[back][1],
                                                  today=today.isoformat())]
    # The Email box starts with the address on the newest invoice that has one,
    # else the customer's; the person can type over it.
    bill = db.customer_bill_emails(g.db, company, cid)
    send_to = next((bill[v["id"]] for v in invoices if v["id"] in bill), "") or c["email"] or ""
    # Beside "Balance owed": how many invoices are open and how old the oldest
    # is, from the same list (every open invoice is in it, however old), so
    # the count agrees with the list and with the balance after a Refresh.
    unpaid = [_date(v["txn_date"]) for v in db.get_customer_invoices(
        g.db, company, cid, open_only=True, today=today.isoformat())]
    owed = {"open": len(unpaid), "oldest": max(0, (today - min(unpaid)).days) if unpaid else None}
    fresh = session.pop("customer_fresh", None)    # the Refresh button was just pressed
    if fresh != [company, cid]:
        fresh = None
    sent = session.pop("invoices_sent", None)      # just emailed from this page
    if sent and (sent.get("company"), sent.get("cid")) != (company, cid):
        sent = None
    place = " ".join(x for x in (", ".join(x for x in (c["city"], c["state"]) if x), c["zip"]) if x)
    address = ", ".join(x for x in (c["street"], place) if x)
    return render_template("customer.html", c=c, address=address, invoices=invoices,
                           brief=_brief(company, cid, today), words=insight.STATUS_WORDS,
                           no_spirits=db.no_spirits(c),
                           invoice_sent=sent, send_to=send_to, max_invoices=MAX_INVOICES,
                           back=back, spans=INVOICE_SPANS, owed=owed, fresh=fresh,
                           rules=insight.RULES, today=today, orders=_takes_orders(company),
                           company_name=_state_name(company),
                           sources=_qbo_sources((company,)))


@app.route("/customer/<company>/<cid>/refresh", methods=["POST"])
@login_required
def customer_refresh(company, cid):
    """The Refresh button (the owner, 2026-12-15): read this customer's balance
    and invoices from QuickBooks now, instead of waiting for the 30-minute
    refresh. Like the invoice PDF, it runs as a separate short process
    (`manage.py customer-refresh`); the page waits a few seconds for it."""
    _use_state(company)
    c = _customer(company, cid)
    back = url_for("customer", company=company, cid=cid)
    try:
        _invoice_job(["customer-refresh", company, c["id"]])
    except RuntimeError as e:
        app.logger.error("customer refresh %s %s failed: %s", company, cid, e)
        return render_template("message.html", title="Not refreshed", back=back, back_text=c["name"],
                               message=f"QuickBooks could not be read just now: {e} "
                                       "The page still shows the last copy."), 502
    session["customer_fresh"] = [company, cid]
    return redirect(back)


def _invoice_of(company, iid):
    """(the stored invoice, its customer), or a 404 when the invoice does not
    exist or its customer is not this person's. Every page and button about
    one invoice goes through here."""
    _use_state(company)
    v = db.invoice(g.db, company, iid)
    if v is None:
        abort(404)
    return v, _customer(company, v["customer_id"])


@app.route("/invoice/<company>/<iid>")
@login_required
def invoice(company, iid):
    return _invoice_page(company, iid, sent=request.args.get("sent") == "1")


def _invoice_page(company, iid, sent=False, problem=None, typed=None):
    v, c = _invoice_of(company, iid)
    lines, product_sum = [], 0.0
    products = {p["sku"]: p for p in db.state_products(g.db, company)}
    for ln in json.loads(v["lines"]):
        p = products.get(ln["sku"])
        product_sum += ln["amount"] or 0
        # A product of this state shows its SKU and size and links to its page;
        # anything else (QuickBooks holds old items) shows its QuickBooks name only.
        detail = " · ".join(x for x in (ln["sku"], p["size"] if p else "") if x)
        lines.append({"name": ln["name"], "sku": ln["sku"], "in_catalog": p is not None,
                      "detail": detail,
                      "qty": _cases(ln["qty"]) if ln["qty"] is not None else "",
                      "price": money(ln["price"]) if ln["price"] is not None else "",
                      "amount": money(ln["amount"]) if ln["amount"] is not None else ""})
    adjustment = round((v["total"] or 0) - product_sum, 2)
    # Past due (red) or only open (green), by THE rule db.invoice_status(); the
    # due date is in the kept history (the owner, 2026-12-25, on the colours).
    due = next((x["due_date"] for x in db.get_customer_invoices(
        g.db, company, v["customer_id"], open_only=True) if x["id"] == v["id"]), None)
    late = db.invoice_status(v["balance"], due, v["txn_date"], _today().isoformat())[1]
    return render_template("invoice.html", v=v, lines=lines, date=_day(v["txn_date"]),
                           is_open=(v["balance"] or 0) > 0.004,
                           late=late,
                           adjustment=adjustment if abs(adjustment) >= 0.01 else None,
                           customer_name=c["name"], orders=_takes_orders(company),
                           company_name=_state_name(company),
                           sources=_qbo_sources((company,)),
                           # Email to customer: the address QuickBooks holds on the
                           # invoice, else the customer's; the person can type over it.
                           send_to=typed if typed is not None else (
                               db.invoice_bill_email(g.db, company, iid) or c["email"] or ""),
                           sends=[{"to": r["sent_to"], "by": r["by_name"], "when": _when(r["sent_at"])}
                                  for r in db.invoice_sends(g.db, company, iid)],
                           just_sent=sent, problem=problem), (200 if problem is None else 400)


# --- An invoice as a PDF: download it, or email it to the customer --------------
# The owner, 2026-12-14: "All users should be able to send an invoice pdf if it
# exists in QBO"; "Just to the customer ... for sure NOT the state"; "a. send
# invoice to customer, or b. download as pdf"; "Editable box, keep the record".
# The PDF is QuickBooks' own, read at the moment of the press (the one place a
# page waits on QuickBooks). The work is the library's invoice_pdf module, run
# in a separate `manage.py` process so this worker never loads the QuickBooks
# client; nothing in QuickBooks is changed.

MAX_INVOICES = 15     # ticked at once on the customer page: each PDF is a wait on QuickBooks


def _invoice_job(args, timeout=45):
    """Run `manage.py invoice-pdf` / `invoice-send` and return what it printed
    (a JSON object). Raises RuntimeError with a reason a person can read."""
    try:
        done = subprocess.run([sys.executable, str(db.ROOT / "manage.py"), *args],
                              capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise RuntimeError("QuickBooks took too long to answer.") from None
    if done.returncode != 0:
        raise RuntimeError((done.stderr or done.stdout or "no reason given").strip().splitlines()[-1][-400:])
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise RuntimeError("the answer could not be read.") from None


@app.route("/invoice/<company>/<iid>/pdf")
@login_required
def invoice_pdf(company, iid):
    """Download PDF: the invoice as QuickBooks prints it now."""
    v, _c = _invoice_of(company, iid)
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "invoice.pdf")
        try:
            info = _invoice_job(["invoice-pdf", company, out, v["id"]])
            with open(out, "rb") as f:
                data = f.read()
        except (RuntimeError, OSError) as e:
            app.logger.error("invoice PDF %s %s failed: %s", company, iid, e)
            return render_template("message.html", title="The PDF could not be fetched", message=(
                f"QuickBooks did not give the PDF of invoice {v['doc_number']}: {e}")), 502
    resp = Response(data, mimetype="application/pdf")
    resp.headers["Content-Disposition"] = f'attachment; filename="{info["filename"]}"'
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/invoice/<company>/<iid>/send", methods=["POST"])
@login_required
def invoice_send(company, iid):
    """Email to customer: the invoice's PDF to the address in the box, and to
    nobody else; replies go to the person who pressed Send. Each send is
    written down (db.record_invoice_send)."""
    v, _c = _invoice_of(company, iid)
    typed = (request.form.get("to") or "").strip()[:500]
    if not typed:
        return _invoice_page(company, iid, problem="Type the email address to send it to.", typed=typed)
    try:
        sent = _invoice_job(["invoice-send", company, v["id"], "--to=" + typed,
                             "--reply-to=" + g.real["email"], "--signed=" + g.real["name"],
                             "--customer=" + v["customer_id"]])
    except RuntimeError as e:
        app.logger.error("invoice send %s %s failed: %s", company, iid, e)
        return _invoice_page(company, iid, problem=str(e), typed=typed)
    db.record_invoice_send(g.db, company, v["id"], v["doc_number"], v["customer_id"],
                           sent["to"], g.real, sent.get("message_id"))
    return redirect(url_for("invoice", company=company, iid=iid, sent=1))


@app.route("/customer/<company>/<cid>/invoices", methods=["POST"])
@login_required
def customer_invoices(company, cid):
    """The ticked invoices of the customer page's list: `do=pdf` downloads
    them as ONE PDF, `do=send` emails them in ONE email (a PDF each) to the
    address in the box and to nobody else. Only this customer's invoices are
    taken; the library checks that again against QuickBooks."""
    _use_state(company)
    c = _customer(company, cid)
    back = url_for("customer", company=company, cid=cid)
    ids = []
    for iid in dict.fromkeys(request.form.getlist("iid")):
        v = db.invoice(g.db, company, iid)
        if v is None or v["customer_id"] != c["id"]:
            abort(404)
        ids.append(v)
    send = request.form.get("do") == "send"

    def failed(why):
        return render_template("message.html", message=why, back=back + "#invoices", back_text=c["name"],
                               title="Nothing was sent" if send else "No PDF was made"), 400

    if not ids:
        return failed("Tick at least one invoice first.")
    if len(ids) > MAX_INVOICES:
        return failed(f"That is {len(ids)} invoices; at most {MAX_INVOICES} at a time.")
    wait = 25 + 2 * len(ids)                       # under the web server's own 60 seconds
    if not send:
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "invoices.pdf")
            try:
                info = _invoice_job(["invoice-pdf", company, out, "--customer=" + c["id"],
                                     *[v["id"] for v in ids]], timeout=wait)
                with open(out, "rb") as f:
                    data = f.read()
            except (RuntimeError, OSError) as e:
                app.logger.error("invoice PDFs %s %s failed: %s", company, cid, e)
                return failed(f"QuickBooks did not give the PDF: {e}")
        resp = Response(data, mimetype="application/pdf")
        resp.headers["Content-Disposition"] = f'attachment; filename="{info["filename"]}"'
        resp.headers["Cache-Control"] = "no-store"
        return resp
    typed = (request.form.get("to") or "").strip()[:500]
    if not typed:
        return failed("Type the email address to send to.")
    try:
        sent = _invoice_job(["invoice-send", company, "--to=" + typed,
                             "--reply-to=" + g.real["email"], "--signed=" + g.real["name"],
                             "--customer=" + c["id"], *[v["id"] for v in ids]], timeout=wait)
    except RuntimeError as e:
        app.logger.error("invoices send %s %s failed: %s", company, cid, e)
        return failed(str(e))
    for v in ids:
        db.record_invoice_send(g.db, company, v["id"], v["doc_number"], v["customer_id"],
                               sent["to"], g.real, sent.get("message_id"))
    session["invoices_sent"] = {"cid": cid, "company": company, "to": ", ".join(sent["to"]),
                                "numbers": [v["doc_number"] for v in ids]}
    return redirect(back + "#invoices")


# --- New Order and Copy Order (Stage 3) ----------------------------------------
# The order is built in the salesman's browser (static/order.js) and is never
# stored here. Send posts it once; this side checks every line again against
# Catalog.db, writes the email and hands it to the library's mail_send.

def _order_products(company, cid, barred=False):
    """Every product of the customer's state as the order screen needs it:
    `reg` is the regular price per case in that state's QuickBooks company
    (None = cannot be ordered), `prev` is what this customer last paid, `hand`
    is cases on hand in that state's inventory. A product the state does not
    have is not listed, so it cannot be ordered there.

    A customer whose SPIRITS field in QuickBooks says No gets no spirits (the
    owner, 2026-12-14: "remove any spirits from the Ordering forms whne
    Spirits is set to NO"): they are left out, so New Order does not list
    them, Copy Order drops them and Send refuses them. `barred=True` keeps
    them in, marked `barred`, for the customer page, which still shows what
    was bought but never suggests one (insight.brief())."""
    bar = db.no_spirits(_customer(company, cid))
    prices = db.snapshot(g.db, db.qbo_source(company))["data"] or {}
    have = db.snapshot(g.db, db.inv_source(company))["data"] or {}
    last = db.last_prices(g.db, company, cid)
    out = []
    for r in db.state_products(g.db, company):
        sku = r["sku"]
        hand, prev = have[sku], last.get(sku)
        stop = bar and db.is_spirits(r)
        if stop and not barred:
            continue
        out.append({**({"barred": 1} if stop else {}), "sku": sku, "name": r["name"], "size": r["size"], "pack": _pack(r), "bpc": r["bottles_per_case"] or None, "brand": r["brand"],
                    "pv": r["photo_v"], "cat": r["category"], "grape": r["grape"], "country": r["country"],
                    "region": r["region"], "reg": (prices.get(sku) or {}).get("price"),
                    "hand": _cases(hand) if hand is not None else None,
                    **({"out": 1} if _out(have, sku) else {}),
                    "prev": _paid(prev)})
    return out


def _paid(prev):
    """What a customer last paid for a product, as the pages carry it: {p: the
    price per case, d: the day}, from a row of db.last_prices(); None for none."""
    return {"p": prev["price"], "d": _day(prev["date"])} if prev else None


def _order_sources(company):
    out = []
    for label, source in (("Regular prices: QuickBooks " + _state_name(company), db.qbo_source(company)),
                          ("On hand: " + g.states[company]["inventory"], db.inv_source(company))):
        snap = db.snapshot(g.db, source)
        out.append({"label": label, "as_of": _when(snap["fetched_at"]), "stale": not snap["ok"]})
    return out


# --- Orders (owner, 2026-12-25) ---------------------------------------------------

@app.route("/orders")
@login_required
def orders():
    """The Orders tab (the owner, 2026-12-25: "a page that shows all orders,
    reverse chronological order, and "New Order" button", with a drop-down of
    customer names to filter on). An order is a QuickBooks invoice (his answer
    the same day): the site keeps no order of its own, so this is every
    customer's "Order history" in one list, newest first, through the one call
    db.get_customer_invoices(). A salesman gets the invoices of their own
    customers only (db.customers(), the same rule as the Customers tab).
    ?c= one customer, ?back= how far back (INVOICE_SPANS, as on the customer
    page), ?show=open|late the All / Open / Past Due buttons (the owner,
    2026-12-25; every open invoice is in the list however old, so the buttons
    only narrow it), ?new=1 the drop-down picks the customer of a New Order."""
    if not _has_customers(g.state):
        return render_template("message.html", title="No orders here", message=(
            f"{_state_name(g.state)} has no customers for this login on this site. "
            "Use the switch at the top for a state's orders."))
    names = {r["id"]: r["name"] for r in db.customers(g.db, g.state, _whose())}
    cid = request.args.get("c") or None
    if cid is not None and cid not in names:
        abort(404)
    back = request.args.get("back", "")
    back = back if back in INVOICE_SPANS else next(iter(INVOICE_SPANS))
    rows = [{"id": v["id"], "doc_number": v["doc_number"], "date": _day(v["txn_date"]),
             "customer": names[v["customer_id"]], "items": len(json.loads(v["lines"])),
             "total": v["total"], "open": v["open"], "late": v["past_due"],
             "balance": v["balance"] or 0}
            for v in db.get_customer_invoices(g.db, g.state, cid, days=INVOICE_SPANS[back][1],
                                              today=_today().isoformat())
            if v["customer_id"] in names]
    show = request.args.get("show")
    show = show if show in ("open", "late") else None
    counts = {"all": len(rows), "open": sum(1 for v in rows if v["open"]),
              "late": sum(1 for v in rows if v["late"])}
    if show:
        rows = [v for v in rows if v[show]]
    takes = _takes_orders(g.state)
    return render_template("orders.html", invoices=rows, names=names, cid=cid, back=back,
                           show=show, counts=counts,
                           spans=INVOICE_SPANS, takes=takes,
                           choose=takes and cid is None and request.args.get("new") == "1",
                           sources=_qbo_sources((g.state,)))


@app.route("/order/<company>/<cid>")
@login_required
def order(company, cid):
    _use_state(company)
    if not _takes_orders(company):
        abort(404)
    c = _customer(company, cid)
    copy = None
    iid = request.args.get("copy")
    brief = _brief(company, cid)
    if request.args.get("due"):
        # From the customer page's "Start an order": the products that are due,
        # at their usual quantity. It uses the Copy Order path of order.js.
        due = brief["due"]
        if due:
            copy = {"doc": "", "label": "Started from the products that are due",
                    "lines": due}
    elif iid:
        v = db.invoice(g.db, company, iid)
        if v is None or v["customer_id"] != cid:
            abort(404)
        copy = {"doc": v["doc_number"],
                "lines": [{"sku": ln["sku"], "name": ln["name"], "qty": ln["qty"]}
                          for ln in json.loads(v["lines"])]}
    info = {"co": company, "id": cid, "name": c["name"], "state": _state_name(company),
            "to": _order_to(company), "me": g.real["email"], "copy": copy,
            "nospirits": db.no_spirits(c),
            "back": url_for("customer", company=company, cid=cid),
            "send": url_for("order_send", company=company, cid=cid),
            "nonce": secrets.token_urlsafe(12)}
    # What the list is sorted by (the owner, 2026-12-25: overdue items, then the
    # most frequently ordered, then all the rest): `n` = on how many days this
    # customer ever bought the product, `st` = where it stands against its
    # usual gap, both from the customer page's own figures (insight.brief()).
    products = _order_products(company, cid)
    bought = {m["sku"]: m for m in brief["ever"] if not m["gone"]}
    for p in products:
        m = bought.get(p["sku"])
        if m:
            p["n"] = m["times_ever"]
            if m["status"] in (insight.OVERDUE, insight.DUE):
                p["st"] = m["status"]
    info["overdue"], info["words"] = insight.OVERDUE, insight.STATUS_WORDS
    return render_template("order.html", c=c, info=info, sources=_order_sources(company),
                           products=products)


def _checked_order(company, cid, payload):
    """The posted order, checked line by line against Catalog.db. Returns
    (lines, note) or raises ValueError with a message for the salesman."""
    products = {p["sku"]: p for p in _order_products(company, cid)}
    raw = payload.get("lines")
    if not isinstance(raw, list) or not raw:
        raise ValueError("The order has no lines.")
    lines, seen = [], set()
    for ln in raw[:300]:
        p = products.get(str(ln.get("sku")))
        if p is None or p["sku"] in seen:
            raise ValueError("The order holds a product that is not in the "
                             f"{_state_name(company)} catalog.")
        seen.add(p["sku"])
        if p["reg"] is None:
            raise ValueError(f"{p['name']} has no regular price in QuickBooks "
                             f"{_state_name(company)}, so it cannot be ordered.")
        # Cases, and loose bottles beside them (the owner, 2026-12-25): a bottle
        # costs the price per case / the bottles per case.
        try:
            cases, price = round(float(ln.get("cases") or 0), 2), round(float(ln.get("price")), 2)
            bottles = int(ln.get("bottles") or 0)
        except (TypeError, ValueError):
            raise ValueError(f"{p['name']}: the cases, the bottles or the price is not a number.")
        if (not 0 <= cases <= 9999 or not 0 <= bottles <= 9999 or not cases + bottles > 0
                or not 0 <= price <= 99999):
            raise ValueError(f"{p['name']}: check the cases, the bottles and the price.")
        if bottles and not p["bpc"]:
            raise ValueError(f"{p['name']}: the bottles per case are not known, so it "
                             "can be ordered in cases only.")
        if p["prev"] and abs(price - p["prev"]["p"]) < 0.005:
            src = "previous price"
        elif abs(price - p["reg"]) < 0.005:
            src = "regular price"
        else:
            src = "typed price"
        lines.append({"p": p, "cases": cases, "bottles": bottles, "price": price, "src": src,
                      "total": round((cases + (bottles / p["bpc"] if bottles else 0)) * price, 2)})
    return lines, str(payload.get("note") or "").strip()[:2000]


def _order_qty(ln):
    """An order line's quantity as the email says it: "2 cases", "3 bottles
    (6 per case)" or "2 cases + 3 bottles (6 per case)"."""
    c, b = ln["cases"], ln["bottles"]
    parts = ([f"{_cases(c)} {'case' if c == 1 else 'cases'}"] if c else []) + (
        [f"{b} {'bottle' if b == 1 else 'bottles'} ({_cases(ln['p']['bpc'])} per case)"] if b else [])
    return " + ".join(parts)


def _order_email(c, company, lines, note):
    """(subject, body) of the order email, in the layout approved in the
    wireframes (screen 9)."""
    today = datetime.now(OFFICE_TZ).strftime("%b %-d, %Y")
    subject = f"New order — {c['name']} — {today}"
    rows = [f"{ln['p']['sku']}  {ln['p']['name']}"
            + (f" ({ln['p']['size']})" if ln['p']['size'] else "") + "\n"
            f"   {_order_qty(ln)} @ "
            f"{money(ln['price'])} per case ({ln['src']}) = {money(ln['total'])}" for ln in lines]
    body = (f"Customer: {c['name']} ({_state_name(company)})\n"
            f"Salesman: {g.real['name']} <{g.real['email']}>\n\n" + "\n".join(rows) +
            f"\n\nOrder total: {money(sum(ln['total'] for ln in lines))}\n"
            f"Note: {note or 'none'}\n")
    return subject, body


def _send_order_email(to, subject, body):
    """Send to `to` through the library (mail_send.send_mail). Returns None when
    sent, or the reason it was not. Sending stays off until the owner switches
    it on (`manage.py order-email on`): the message goes out from the business
    mailbox."""
    try:
        enabled = json.loads(CONFIG_PATH.read_text()).get("order_email") is True
    except (OSError, ValueError):
        enabled = False
    if not enabled:
        return "Sending order emails is not switched on yet."
    if not to:
        return "No address is set for this state's orders."
    if str(LIBRARY) not in sys.path:
        sys.path.insert(0, str(LIBRARY))
    import mail_send                               # stdlib only; no QuickBooks, no MMK
    from pipeline_errors import PipelineError
    try:
        mail_send.send_mail(to, subject, body, cc=g.real["email"],
                            reply_to=g.real["email"], from_name="Satla Catalog orders")
    except PipelineError as e:
        return str(e)
    return None


@app.route("/order/<company>/<cid>/send", methods=["POST"])
@login_required
def order_send(company, cid):
    _use_state(company)
    if not _takes_orders(company):
        abort(404)
    c = _customer(company, cid)
    back = url_for("order", company=company, cid=cid)
    ctx = {"c": c, "back": back, "to": _order_to(company), "cc": g.real["email"],
           "customer_url": url_for("customer", company=company, cid=cid),
           "draft_key": f"satla.order.v1.{company}.{cid}"}
    try:
        payload = json.loads(request.form.get("order") or "")
        lines, note = _checked_order(company, cid, payload)
    except (ValueError, AttributeError) as e:
        return render_template("sent.html", sent=False, problem=str(e), **ctx), 400
    nonce = str(payload.get("nonce") or "")
    if nonce and nonce in session.get("sent", []):
        return render_template("sent.html", sent=False, repeat=True, **ctx)
    subject, body = _order_email(c, company, lines, note)
    problem = _send_order_email(_order_to(company), subject, body)
    if problem is None and nonce:
        session["sent"] = (session.get("sent", []) + [nonce])[-5:]
    return render_template("sent.html", sent=problem is None, problem=problem,
                           subject=subject, body=body, **ctx)


# --- Admin: logins (owner, 2026-11-15) -----------------------------------------

# The snapshots the refresh keeps KOVAL's figures in (catalog_live.py, which
# this worker never loads: the names are repeated here, as plain words).
CHANNEL_NAME = "KOVAL"
CHANNEL_SOURCE, CHANNEL_MONTHS_SOURCE = "channel_koval", "channel_koval_months"
CHANNEL_OWED_SOURCE = "channel_koval_owed"


@app.route("/admin/dashboard")
@admin_required
def admin_dashboard():
    """Admin > Dashboard (the owner, 2026-12-17): "all the sales figures like
    on the general customers page but for IL / FL / MEAT / KOVAL, like four
    squares over two rows (2x2), and then underneath a fifth section where we
    combine all the info for a general Satla Spirits square". Each square has
    the Sales card and the money box ("Both sales and money box"), over every
    customer of the state.

    KOVAL is not a state: its square is its MMK orders (mmk_koval_orders: the
    totals only, the one exception to "no KOVAL orders on the site"), a sale
    being the invoice total, tax lines included, on the delivery day; in
    place of a money box it has the profit and loss the owner defined
    (insight.channel_months()). The Satla square counts KOVAL at its full
    sales, and says in small print what the total is with KOVAL at its profit
    only (his answer: "Koval as full sales? Can you write in small script
    somewhere with just profit only?")."""
    today, squares, merged, totals = _today(), [], {}, []
    # KOVAL's months first: the company that carries KOVAL in its books has
    # KOVAL's part taken out of its P&L (insight.company_pnl())
    rows = [(_date(d), c, t, i) for d, c, t, i in db.koval_orders(g.db)]
    months = insight.channel_months(
        rows, db.snapshot(g.db, CHANNEL_MONTHS_SOURCE)["data"] or {},
        (db.snapshot(g.db, CHANNEL_SOURCE)["data"] or {}).get("taxes", {}), today)
    for code in g.states:
        if not _has_customers(code):
            continue
        seen = db.customers(g.db, code, None)
        orders = _book(code)["orders"]
        ids = [r["id"] for r in seen]
        money = _money_box(code, seen)
        squares.append({"key": code, "name": _state_name(code), "money": money,
                        "sales": insight.sales(orders, ids, today),
                        "pnl": insight.company_pnl(
                            db.snapshot(g.db, db.pnl_source(code))["data"], today, months),
                        "balance": insight.balance(
                            db.snapshot(g.db, db.balance_source(code))["data"])})
        merged.update({(code, cid): orders[cid] for cid in ids if cid in orders})
        totals.append(money)
    # KOVAL: its orders as one "customer" of insight.sales()
    channel = {(CHANNEL_NAME,): [(d, i, 0.0, None) for d, _c, _t, i in rows]}
    year = [m for m in months if m["month"].startswith(str(today.year))]
    this = year[-1] if year and year[-1]["month"] == today.strftime("%Y-%m") else None
    whole = None if not year else {
        "label": str(today.year), "il_estimate": any(m["il_estimate"] for m in year),
        "settled": all(m["settled"] for m in year),
        "il_tax": sum(m["il_tax"] or 0 for m in year), "mmk": sum(m["mmk"] or 0 for m in year),
        "mmk_missing": [m["label"].split()[0] for m in year if m["mmk"] is None],
        **{k: round(sum(m[k] for m in year), 2) for k in ("sales", "city_tax", "cases", "profit", "cogs")}}
    # KOVAL's money box (the owner, 2026-12-18): what is unpaid on its orders,
    # as the library's own matching of deposits to orders gives it; invoices
    # only, no customer is kept. "Total due" and "Total open" are one figure.
    owed = db.snapshot(g.db, CHANNEL_OWED_SOURCE)["data"]
    kmoney = None if not owed else {
        "due": owed["open"], "due_customers": None, "open": owed["open"], "open_n": owed["open_n"],
        "open_customers": None, "late": owed["late"], "late_n": owed["late_n"],
        "late_customers": None, "check": owed["check"], "check_n": owed["check_n"],
        "late_since": _date(owed["late_since"]) if owed["late_since"] else None}
    if kmoney:
        totals.append({**kmoney, "due_customers": 0, "open_customers": 0, "late_customers": 0})
    koval = {"key": CHANNEL_NAME, "name": CHANNEL_NAME,
             "sales": insight.sales(channel, list(channel), today),
             "pnl": {"month": this, "ytd": whole}, "months": months, "money": kmoney}
    merged.update(channel)
    everything = insight.sales(merged, list(merged), today)
    late_since = [m["late_since"] for m in totals if m["late_since"]]
    both = {"key": "all", "name": "Satla Spirits",
            "sales": everything,
            "money": {**{k: sum(m[k] for m in totals) for k in (
                "due", "due_customers", "open", "open_n", "open_customers",
                "late", "late_customers", "late_n")},
                "late_since": min(late_since) if late_since else None},
            # the same totals with KOVAL at what Satla keeps on it, not its sales
            "lean": {"month": round(everything["month"]["now"] - koval["sales"]["month"]["now"]
                                    + (this["profit"] if this else 0), 2),
                     "ytd": round(everything["ytd"]["now"] - koval["sales"]["ytd"]["now"]
                                  + (whole["profit"] if whole else 0), 2)}}
    # The P&L of all of Satla (the owner, 2026-12-18: "Total - Include Koval
    # PnL"): the companies' own, KOVAL taken out of the one that carries it,
    # and KOVAL's by his definitions added.
    parts = [sq["pnl"] for sq in squares if sq["pnl"]]
    kpnl = {"month": insight.channel_pnl(this) if this else None,
            "ytd": insight.channel_pnl(whole) if whole else None}
    both["pnl"] = {span: {k: round(sum(p[span][k] for p in parts)
                                   + (kpnl[span][k] if kpnl[span] else 0.0), 2)
                          for k in ("income", "cogs", "gross", "expenses", "other", "net")}
                   for span in ("month", "ytd")} if parts else None
    # All of Satla's balance sheet: the companies' added up (what one company
    # owes another cancels out in "other assets"). KOVAL has no books of its own.
    sheets = [sq["balance"] for sq in squares if sq["balance"]]
    both["balance"] = {k: round(sum(b[k] for b in sheets), 2)
                       for k in insight.BALANCE_LINES} if sheets else None
    snap = db.snapshot(g.db, CHANNEL_SOURCE)
    return render_template(
        "dashboard.html", admin_page="dashboard", squares=squares, koval=koval, both=both,
        balance={sq["key"]: sq["balance"] for sq in squares + [both]},
        pnl={sq["key"]: sq["pnl"] for sq in squares + [both]},
        pnl_missing=[sq["name"] for sq in squares if not sq["pnl"]],
        names=[sq["name"] for sq in squares],
        sales={sq["key"]: sq["sales"] for sq in squares + [koval, both]},
        sources=_qbo_sources([sq["key"] for sq in squares]),
        books_asof=[(sq["name"], _when(db.snapshot(g.db, db.pnl_source(sq["key"]))["fetched_at"]))
                    for sq in squares],
        channel_asof={"as_of": _when(snap["fetched_at"]), "stale": not snap["ok"]})


@app.route("/admin/dashboard/refresh", methods=["POST"])
@admin_required
def admin_dashboard_refresh():
    """Refresh now (the owner, 2026-12-18): read every company's Profit and
    Loss and Balance Sheet from QuickBooks now. Like the customer page's
    Refresh, it runs as a separate short process (`manage.py books-refresh`)
    and the page waits for it. QuickBooks only: MMK is not touched."""
    back = url_for("admin_dashboard")
    try:
        _invoice_job(["books-refresh"], timeout=100)
    except RuntimeError as e:
        app.logger.error("dashboard refresh failed: %s", e)
        return render_template("message.html", title="Not refreshed", back=back, back_text="Dashboard",
                               message=f"QuickBooks could not be read just now: {e} "
                                       "The page still shows the last copy."), 502
    return redirect(back)


@app.route("/admin/users", methods=["GET", "POST"])
@admin_required
def admin_users():
    note = error = None
    if request.method == "POST":
        f = request.form
        action = f.get("action")
        states = [code for code in g.states if code in f.getlist("states")]
        if action == "add":
            name, email, pw = (f.get("name") or "").strip(), (f.get("email") or "").strip().lower(), f.get("password") or ""
            if not name or "@" not in email:
                error = "Enter a name and an email address."
            elif len(pw) < MIN_PASSWORD:
                error = f"The password needs at least {MIN_PASSWORD} characters."
            elif db.user_by_email(g.db, email):
                error = f"{email} already has a login."
            elif not states:
                error = "Tick at least one state for the login."
            else:
                db.add_user(g.db, name, email, generate_password_hash(pw),
                            f.get("is_admin") == "1", states)
                note = f"Login created for {name} ({', '.join(states)})."
        else:
            user = db.user_by_id(g.db, f.get("uid"))
            if user is None:
                abort(404)
            me = user["id"] == g.user["id"]
            if action == "password":
                pw = f.get("password") or ""
                if len(pw) < MIN_PASSWORD:
                    error = f"The password needs at least {MIN_PASSWORD} characters."
                else:
                    db.update_user(g.db, user["id"], password_hash=generate_password_hash(pw))
                    note = f"Password changed for {user['name']}."
            elif action == "states":
                if not states:
                    error = ("A login needs at least one state. "
                             "To stop someone signing in, switch the login off.")
                else:
                    db.update_user(g.db, user["id"], states=",".join(states))
                    note = f"{user['name']} can now use: {', '.join(states)}."
            elif action in ("active", "admin"):
                field = "active" if action == "active" else "is_admin"
                turn_on = f.get("value") == "1"
                if me and not turn_on:
                    error = "You cannot switch off your own login or your own admin rights."
                else:
                    db.update_user(g.db, user["id"], **{field: int(turn_on)})
                    what = "Login" if action == "active" else "Admin rights"
                    note = f"{what} switched {'on' if turn_on else 'off'} for {user['name']}."
            else:
                abort(400)
    counts = db.salesman_counts(g.db)
    users = [{**dict(u), "states": db.user_states(u),
              "sees": {code: counts.get((code, db.salesman_key(u["name"])), 0)
                       for code in db.user_states(u)}}
             for u in db.users(g.db)]
    return render_template("admin.html", users=users, note=note, error=error,
                           min_password=MIN_PASSWORD), (400 if error else 200)


# --- Admin: catalog items (owner, 2026-11-16) -----------------------------------
# "Can we discuss how we can create a "modify item" functionality for admins?"
# His answers: change the product name, "YES"; add an item, "YES, please
# include"; delete an item, "YES, FOR SURE"; who edits, "ONLY DOVID & YOEL".
# All of the work is in catalog_items.py; every change is recorded and can be
# undone from the History page. Nothing here touches QuickBooks or MMK.

def _note(text=None):
    """A one-time message for the next admin page: set it, or take it."""
    if text is None:
        return session.pop("note", None)
    session["note"] = text


def _posted_photos():
    """The photo pair the edit page made, as {kind: bytes}; {} when the admin
    ticked "remove the photo"; items.KEEP when the photo was left alone."""
    if request.form.get("photo_remove") == "1":
        return {}
    photos = {kind: f.read(items.MAX_PHOTO_BYTES + 1)
              for kind in items.PHOTO_SIZES
              if (f := request.files.get("photo_" + kind)) and f.filename}
    return photos or items.KEEP


@app.route("/admin/new-item", methods=["GET", "POST"], defaults={"sku": None})
@app.route("/admin/item/<path:sku>", methods=["GET", "POST"])
@admin_required
def admin_item(sku):
    """Edit a catalog item, or add one: the same form. A SKU with no catalog
    entry can be added only when a state's inventory system holds it, or from
    scratch through "Add new item" on Items > Add items (?new=1).

    With no SKU (/admin/new-item) the form opens before any item number is
    chosen (the owner, 2026-12-24: "get into the Add New Item screen adn see it
    without committing to an actual SKU ID"): the number is a box on the form,
    read when it is saved (_draft_sku())."""
    draft = sku is None
    if draft and g.state is None:
        abort(404)
    sku = "" if draft else sku
    row = None if draft else db.product(g.db, sku)
    adding = row is None
    scratch = draft or (adding and request.args.get("new") == "1" and items.clean_sku(sku) == sku)
    p = items.blank_item(g.db, sku, scratch=scratch) if adding else dict(row)
    if p is None:
        abort(404)
    scratch = adding and items.inventory_item(g.db, sku) is None
    # A price-list (meat) item: one only price lists hold, or a new one started
    # from scratch on a price list's tab. Its form shows items.LIST_FIELDS and
    # the meat fields, and nothing about drinks.
    held = items.catalog_states(g.db, sku)
    listed = (all(_price_list(st) for st in held) if held else
              scratch and bool(g.state) and _price_list(g.state))
    fields = items.LIST_FIELDS if listed else items.FIELDS
    meat = items.meat_of(g.db, sku) if listed else None
    source, matches = (None, []) if listed or draft or not adding else _copy_source(sku, p)
    if source:
        p = items.copied(g.db, source, p)
    problems = []
    if request.method == "POST":
        if request.form.get("action") == "delete":
            if adding:
                abort(400)
            if request.form.get("sure") != "1":
                problems.append("Tick the box to confirm, then press Delete.")
            else:
                items.save(g.db, sku, None, g.user, "delete")
                _note(f"{p['name']} ({sku}) was deleted from the catalog. "
                      "Undo is on this page if that was a mistake.")
                return redirect(url_for("admin_history"))
        else:
            values, problems = items.clean(request.form, fields)
            if draft:
                sku, problem = _draft_sku(listed)
                if problem:
                    problems.append(problem)
                p = dict(p, sku=sku)
            if listed:
                meat, more = items.clean_meat(g.db, request.form, values["category"])
                problems += more
            photos = _posted_photos()
            if photos is items.KEEP and source:
                photos = items.photos_of(source["sku"]) or items.KEEP   # the copy takes the photo too
            if photos is not items.KEEP and photos:
                problem = items.check_photos(photos)
                if problem:
                    problems.append(problem)
            if problems:
                p = dict(p, **values)              # show what was typed
            else:
                after = items.merged(p, values)
                if listed:
                    after["meat"] = meat
                items.save(g.db, sku, after, g.user, "add" if adding else "edit", photos=photos)
                if listed and scratch:
                    # Added by hand: it shows on the list's page at once.
                    pricelist.add_by_hand(g.db, g.state, sku, values["name"])
                if g.state and db.state_product(g.db, g.state, sku):
                    return redirect(url_for("product", sku=sku))
                _note(f"{values['name']} ({sku}) was saved. It is not in the "
                      f"{_state_name(g.state) if g.state else 'current'} catalog, "
                      "so its page is not shown here.")
                return redirect(url_for("admin_history"))
    photo_sku = source["sku"] if source else (None if adding else sku)
    has_photo = bool(photo_sku) and (PHOTO_DIR / "detail" / f"{photo_sku}.webp").exists()
    shown = not adding and bool(g.state and db.state_product(g.db, g.state, sku))
    return render_template("item.html", p=p, adding=adding, scratch=scratch, shown=shown, problems=problems,
                           draft=draft, typed_sku=request.form.get("new_sku", "") if draft else "",
                           listed=listed, meat=meat, meat_fields=items.MEAT_FIELDS, longest_choice=items.longest_choice,
                           choices=items.choices(g.db) if listed else None,
                           source=source, matches=[m for m in matches if not source or m["sku"] != source["sku"]],
                           photo_sku=photo_sku, photo_v=(source or p).get("photo_v"),
                           source_states="/".join(items.catalog_states(g.db, source["sku"])) if source else "",
                           # An item only a price list holds: its "size" is Pack / Weight (the list's Specs).
                           specs=listed,
                           fields=fields, suggest=items.suggestions(g.db),
                           names=items.system_names(g.db, sku), has_photo=has_photo,
                           sizes=items.PHOTO_SIZES), (400 if problems else 200)


def _draft_sku(listed):
    """The item number of a new item whose form was opened without one:
    (sku, problem). What was typed in the form's Item number box; left blank, a
    price-list item gets the next free number (items.new_sku()), and any other
    item is asked for one, since it shows only where QuickBooks or MMK hold the
    same number."""
    typed = " ".join((request.form.get("new_sku") or "").split())
    if not typed:
        if listed:
            return items.new_sku(g.db), None
        return "", ("Type the item number before saving: the item shows in a state's catalog only "
                    "when QuickBooks or MMK hold the same number.")
    sku = items.clean_sku(typed)
    if sku is None:
        return "", ("The item number can hold letters, digits, spaces and . _ / - only, "
                    "at most 40 characters.")
    if db.product(g.db, sku) or items.inventory_item(g.db, sku):
        return "", f"Item number {sku} is already in use. Type another, or open that item to edit it."
    return sku, None


def _copy_source(sku, p):
    """For the Add form: the catalog entry to fill it from, and the entries
    that may be the same item under another number in the other state's
    catalog (the owner, 2026-11-18: "check the opposite catalog to see if it's
    already there? If yes ... pre-populate the screen with that"). `?copy=<SKU>`
    names the entry (the product page's Copy button); `?copy=` starts blank;
    with neither, the best match fills the form only when it is strong
    (items.sure_match()); otherwise they are only offered."""
    inv = items.inventory_item(g.db, sku)
    mine = [inv["state"]] if inv else ([g.state] if g.state else [])
    other = [st for st in g.states if st not in mine and not _price_list(st)]
    matches = items.copy_matches(g.db, sku, (p.get("name") or "") if inv else "", other)
    asked = request.args.get("copy")
    if asked:
        row = db.product(g.db, asked)
        if row is None or asked == sku:
            abort(404)
        return dict(row), matches
    if asked is None and (sure := items.sure_match(matches)):
        return dict(db.product(g.db, sure["sku"])), matches
    return None, matches


@app.route("/admin/copy/<path:sku>", methods=["GET"])
@admin_required
def admin_copy(sku):
    """The product page's Copy button: put a copy of this catalog entry under
    the item number another state uses for the same item. Lists that state's
    items with no catalog entry, closest first, and takes any item number."""
    row = db.product(g.db, sku)
    to = request.args.get("to") or ""
    if row is None or to not in g.states or _price_list(to):
        abort(404)
    error = None
    number = items.clean_sku(request.args.get("number")) if "number" in request.args else None
    if "number" in request.args:
        if number is None:
            error = "Type an item number (letters, digits, spaces and . _ / - only, at most 40 characters)."
        elif db.product(g.db, number):
            error = f"{number} is already in the catalog ({db.product(g.db, number)['name']}). Open its page to edit it."
        else:
            args = {"copy": sku} | ({} if items.inventory_item(g.db, number) else {"new": 1})
            return redirect(url_for("admin_item", sku=number, **args))
    hidden = db.hidden_items(g.db)
    rows = [dict(r, hidden=r["sku"] in hidden) for r in items.other_items(g.db, sku, row["name"], to)]
    there = items.copy_matches(g.db, sku, row["name"], [to])
    return render_template("copy.html", p=row, to=to, to_name=_state_name(to), there=there,
                           inventory_name=g.states[to]["inventory"], rows=rows, error=error,
                           number=request.args.get("number") or ""), (400 if error else 200)


def _store_password():
    """The Kosher Wine World storefront password, from the site's private config."""
    return source.password(CONFIG_PATH)


def _found(found):
    """What a retailer's page gave, ready for the edit form: the picture goes
    through this site, and what the page has no field for is worked out: the
    brand from the names; the grape, and for spirits the category and type,
    from the page's product name when the page gave none; the country from
    the brand's other catalog products when they all agree."""
    if found["image"]:
        found["image"] = url_for("admin_source_image", u=found["image"])
    found["brand"] = items.brand_for(g.db, [found["name"], request.form.get("name")],
                                     found.pop("tags"))
    if not found.get("grape"):
        found["grape"] = items.grape_for(g.db, found["name"])
    if not found.get("category"):                # a spirits page gives no type at all
        found["category"], kind = items.kind_for(g.db, found["name"])
        found["type"] = found.get("type") or kind
    if not found.get("country") and found["brand"]:
        found["country"] = items.brand_country(g.db, found["brand"])
    return jsonify(found)


@app.route("/admin/source", methods=["POST"])
@admin_required
def admin_source():
    """The edit form's "Fill from Kosher Wine World" box: what that store holds
    for the product page whose address the admin pasted, as JSON. Nothing is
    saved: the page puts it into the form and the admin presses Save."""
    try:
        found = source.product(request.form.get("url"), _store_password())
    except source.SourceError as e:
        return jsonify(error=str(e)), 400
    return _found(found)


@app.route("/admin/source/paste", methods=["POST"])
@admin_required
def admin_source_paste():
    """The edit form's paste box: a product page of KosherWine.com or of any
    other site, which the admin copied in their own browser and pasted, read
    into the same JSON as admin_source(). No page is requested from such a
    site; only the product's picture is fetched."""
    try:
        found = source.pasted(request.form.get("text"), request.form.get("name") or "")
    except source.SourceError as e:
        return jsonify(error=str(e)), 400
    return _found(found)


@app.route("/admin/source/find", methods=["POST"])
@admin_required
def admin_source_find():
    """The edit form's Find button: the closest matches on Kosher Wine World and
    Kosher Wine Direct for an item number and / or a wine name, best first, from
    the copies of those stores' product lists the refresh keeps; and the address
    of the same search on KosherWine.com, for the admin to open in their own
    browser."""
    sku = " ".join((request.form.get("sku") or "").split())
    name = " ".join((request.form.get("name") or "").split())[:200]
    item = request.form.get("item") or ""
    if not sku and not name:
        return jsonify(error="Type an item number or a wine name first."), 400
    snaps = {label: db.snapshot(g.db, src) for label, src in
             (("Kosher Wine World", db.STORE_SOURCE), ("Kosher Wine Direct", db.KWD_SOURCE))}
    matches = source.rank([dict(p, store=p.get("store") or label)
                           for label, snap in snaps.items() for p in snap["data"] or []],
                          sku, name, limit=8)
    for m in matches:
        if m["image"]:
            m["thumb"] = m["image"] + ("&" if "?" in m["image"] else "?") + "width=160"
        # Their page filed under a DIFFERENT item's number: say which item that is here.
        others = [s for s in m["skus"] if s.upper() != item.upper()]
        if item and len(others) == len(m["skus"]):
            for s in others:
                row = db.product(g.db, s) or items.inventory_item(g.db, s)
                if row:
                    m["other"] = (f"Careful: their page is filed under item number {s}, "
                                  f"which here is {row['name']}.")
                    break
    said = " ".join(source.words(name))
    return jsonify(matches=matches, words=said,
                   listed={label: len(snap["data"] or []) for label, snap in snaps.items()},
                   as_of={label: (_when(snap["fetched_at"]) or {}).get("text", "")
                          for label, snap in snaps.items()},
                   kw_search=source.KW_SEARCH + quote_plus(said) if said else "")


@app.route("/admin/source/image")
@admin_required
def admin_source_image():
    """A Kosher Wine World product picture, passed through to the edit page's
    photo tool (a browser cannot read another site's picture into a canvas)."""
    try:
        data, kind = source.image(request.args.get("u"), _store_password())
    except source.SourceError as e:
        return jsonify(error=str(e)), 400
    return Response(data, mimetype=kind, headers={"Cache-Control": "private, max-age=300"})


@app.route("/admin/items", methods=["GET", "POST"])
@admin_required
def admin_items():
    """What can be added: the items of the current state's inventory that have
    no catalog entry, less those an admin hid (a Hide button on each row; they
    are then on Items > Inactive, and a hidden item is also off the catalog). Also
    "Add new item" from scratch, and the catalog items no inventory holds yet."""
    if g.state is None:
        abort(404)
    rows = sorted(db.uncataloged(g.db, g.state), key=lambda r: (r["name"] or "").casefold())
    if request.method == "POST" and request.form.get("action") == "new":
        if not (request.form.get("new_sku") or "").strip():
            return redirect(url_for("admin_item"))       # the form first, the number later
        sku = items.clean_sku(request.form.get("new_sku"))
        if sku is None:
            _note("Type the new item's number (letters, digits, spaces and . _ / - only, "
                  "at most 40 characters), then press Add new item.")
            return redirect(url_for("admin_items"))
        if db.product(g.db, sku) or items.inventory_item(g.db, sku):
            return redirect(url_for("admin_item", sku=sku))   # edit it, or add it from its inventory record
        return redirect(url_for("admin_item", sku=sku, new=1))
    if request.method == "POST":
        return _hide_item(rows, True, "admin_items")
    hidden = db.hidden_items(g.db)
    return render_template("items.html", rows=[r for r in rows if r["sku"] not in hidden],
                           state_name=_state_name(g.state), waiting=items.not_in_inventory(g.db),
                           listed=_price_list(g.state),
                           inventory_name=g.states[g.state]["inventory"], note=_note())


def _hide_item(rows, hide, back):
    """Hide the posted `sku` (one of `rows`) from Add items, or show it again,
    then go back to the page `back`."""
    sku = request.form.get("sku") or ""
    row = next((r for r in rows if r["sku"] == sku), None)
    if row is None:
        abort(400)
    db.hide_item(g.db, sku, g.user["name"], hidden=hide)
    _note(f"{row['name']} ({sku}) " + ("is now under Inactive." if hide else "is back on Add items."))
    return redirect(url_for(back))


@app.route("/admin/items/inactive", methods=["GET", "POST"])
@admin_required
def admin_inactive():
    """Items > Inactive (the owner, 2026-12-25): the items of the current
    state's inventory an admin hid on Add items, each with "Show again"."""
    if g.state is None:
        abort(404)
    hidden = db.hidden_items(g.db)
    rows = sorted((r for r in db.uncataloged(g.db, g.state) if r["sku"] in hidden),
                  key=lambda r: (r["name"] or "").casefold())
    if request.method == "POST":
        return _hide_item(rows, False, "admin_inactive")
    return render_template("inactive.html", rows=rows, state_name=_state_name(g.state),
                           inventory_name=g.states[g.state]["inventory"], note=_note())


@app.route("/admin/lists", methods=["GET", "POST"])
@admin_required
def admin_choices():
    """The lists a price-list (meat) item's form offers: the categories and the
    sub categories ("cuts") under each, the hechshers and the packagings. An admin adds to them (here, or
    with "+ Add New" in a drop-down of the item form: the owner, 2026-12-24),
    renames one (every item that holds it follows) and removes one no item
    holds (the owner, 2026-12-23: "This list today is just a starter, and it
    will keep building")."""
    if g.state is None or not _price_list(g.state):
        abort(404)
    error = None
    # "+ Add New" in a drop-down of the item form (static/item.js) adds through
    # this same route and is answered in JSON, so the form stays as it is.
    asked = request.headers.get("X-Requested-With") == "fetch"
    if request.method == "POST":
        f = request.form
        field, parent, value = f.get("field") or "", f.get("parent") or "", f.get("value") or ""
        try:
            if f.get("action") == "add":
                added = items.add_choice(g.db, field, value, parent)
                if asked:
                    return jsonify(ok=True, value=added)
                _note(f"{added} was added.")
            elif f.get("action") == "rename":
                n = items.rename_choice(g.db, field, value, f.get("new"), g.user, parent)
                _note(f"{value} is now {' '.join((f.get('new') or '').split())}"
                      + (f", on {n} item{'' if n == 1 else 's'}." if n else "."))
            elif f.get("action") == "remove":
                items.remove_choice(g.db, field, value, parent)
                _note(f"{value} was removed.")
            else:
                abort(400)
            return redirect(url_for("admin_choices"))
        except ValueError as e:
            if asked:
                return jsonify(ok=False, error=str(e)), 400
            error = str(e)
    return render_template("choices.html", choices=items.choices(g.db), use=items.choice_use(g.db),
                           state_name=_state_name(g.state), note=_note(), error=error,
                           longest=items.MAX_CHOICE), (400 if error else 200)


@app.route("/admin/history", methods=["GET", "POST"])
@admin_required
def admin_history():
    """Items > Item history: the changes to the current state's items (and to
    the items no state holds), newest first, with a search box that looks
    through all of them; the page shows HISTORY_ROWS at a time."""
    error = None
    q = " ".join((request.values.get("q") or "").split())[:80]
    if request.method == "POST":
        try:
            items.undo(g.db, request.form.get("id"), g.user)
            _note("The change was undone.")
            return redirect(url_for("admin_history", q=q or None))
        except ValueError as e:
            error = str(e)
    rows = [dict(c, when=_when(c["at"]))
            for c in items.changes(g.db, HISTORY_ROWS + 1, state=g.state, q=q)]
    return render_template("history.html", rows=rows[:HISTORY_ROWS], more=len(rows) > HISTORY_ROWS,
                           q=q, state_name=_state_name(g.state) if g.state else "",
                           note=_note(), error=error), (400 if error else 200)


HISTORY_ROWS = 200      # Item history shows this many changes; the search box reaches the rest


# --- photos (behind the login, like everything else) ---------------------------

@app.route("/photo/<any(grid, detail):kind>/<path:name>")
@login_required
def photo(kind, name):
    if not name.endswith(".webp"):
        abort(404)
    resp = send_from_directory(PHOTO_DIR / kind, name, max_age=86400)
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


@app.errorhandler(404)
def not_found(_e):
    if g.get("user") is None:
        return redirect(url_for("login"))
    return render_template("message.html", title="Not found",
                           message="That page or product does not exist."), 404
