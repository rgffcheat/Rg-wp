"""PRO RESELLER = USD: separate wallet, admin-set USD prices, exchange rate, CSRF, token reveal."""
import contextvars
import hmac
import json
import re
import secrets
import sqlite3
import time
from decimal import Decimal, ROUND_HALF_UP

from flask import request, session, redirect, render_template_string, flash, jsonify, abort

USD = contextvars.ContextVar("usd", default=False)     # True while we are serving a Pro account
H = {}


def cents(v):
    return float(Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _one(c, sql, args=()):
    return c.execute(sql, args).fetchone()


def rate(c=None):
    sql = "SELECT v FROM settings WHERE k='usd_inr_rate'"
    r = _one(c, sql) if c is not None else H["q"](sql, one=True)
    try:
        v = float(r[0]) if r else 0.0
    except ValueError:
        v = 0.0
    return v if 0 < v < 100000 else 0.0


def migrate(c):
    """Safe to run on every start: only adds what is missing."""
    for tbl, col, ddl in (("resellers", "usd_balance", "REAL NOT NULL DEFAULT 0"), ("plans", "pro_usd", "REAL NOT NULL DEFAULT 0"),
                          ("topups", "usd", "REAL"), ("topups", "fx_rate", "REAL"), ("license_keys", "usd", "REAL")):
        if col not in [r[1] for r in c.execute("PRAGMA table_info(%s)" % tbl)]:
            c.execute("ALTER TABLE %s ADD COLUMN %s %s" % (tbl, col, ddl))
    c.execute("CREATE TABLE IF NOT EXISTS pro_prices(reseller_id INTEGER NOT NULL, plan_id INTEGER NOT NULL, usd REAL NOT NULL, "
              "PRIMARY KEY(reseller_id, plan_id))")
    c.execute("CREATE TABLE IF NOT EXISTS fx_log(id INTEGER PRIMARY KEY, ts INTEGER, reseller_id INTEGER, kind TEXT, "
              "inr REAL, usd REAL, rate REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS api_idem(reseller_id INTEGER, k TEXT, ts INTEGER, PRIMARY KEY(reseller_id, k))")


def log(c, rid, kind, inr, usd, r):
    c.execute("INSERT INTO fx_log(ts,reseller_id,kind,inr,usd,rate) VALUES(?,?,?,?,?,?)", (int(time.time()), rid, kind, inr, usd, r))


def price(rid, plan_id, c=None):
    """USD selling price: individual, else default, else None (not for sale to this Pro). Supplier cost is never used."""
    for sql, args in (("SELECT usd FROM pro_prices WHERE reseller_id=? AND plan_id=?", (rid, plan_id)),
                      ("SELECT pro_usd FROM plans WHERE id=?", (plan_id,))):
        r = _one(c, sql, args) if c is not None else H["q"](sql, args, one=True)
        if r and r[0] and r[0] > 0:
            return float(r[0])
    return None


def price_for(rid, plan):
    """Used by price_for(): USD for the Pro himself, rupee equivalent for admin-side reports."""
    p = price(rid, plan["id"])
    if USD.get():
        return p if p is not None else float("inf")
    return cents(p * rate()) if p is not None and rate() else plan["price"]


def _tx(fn):
    c = sqlite3.connect(H["db"], timeout=20, isolation_level=None)
    c.row_factory = sqlite3.Row
    try:
        c.execute("BEGIN IMMEDIATE")
        out = fn(c)
        c.execute("COMMIT")
        return out
    except Exception:
        if c.in_transaction:
            c.execute("ROLLBACK")
        raise
    finally:
        c.close()


def convert(rid, to_pro):
    def go(c):
        r = _one(c, "SELECT * FROM resellers WHERE id=?", (rid,))
        fx = rate(c)
        if not r or r["deleted"] or int(r["parent_id"] or 0):
            raise ValueError("Only a main account can be changed")
        if not fx:
            raise ValueError("Set the USD exchange rate first (Admin > Pro USD)")
        if to_pro:
            if r["role"] == "pro":
                raise ValueError("Already a Pro Reseller")
            if _one(c, "SELECT 1 FROM resellers WHERE parent_id=? AND deleted=0", (rid,)):
                raise ValueError("This reseller has sub-resellers, so he cannot be made Pro")
            usd = cents(r["balance"] / fx)
            c.execute("UPDATE resellers SET role='pro', usd_balance=ROUND(usd_balance+?,2), balance=0, otp_on=1, bulk_up=0 WHERE id=?", (usd, rid))
            log(c, rid, "to_pro", r["balance"], usd, fx)
            return "%s is now a PRO Reseller: Rs %.2f became $%.2f" % (r["username"], r["balance"], usd)
        if r["role"] != "pro":
            raise ValueError("Not a Pro Reseller")
        inr = cents(r["usd_balance"] * fx)
        c.execute("UPDATE resellers SET role='reseller', balance=ROUND(balance+?,2), usd_balance=0, otp_on=1 WHERE id=?", (inr, rid))
        log(c, rid, "to_reseller", inr, r["usd_balance"], fx)
        return "%s is a normal Reseller again: $%.2f became Rs %.2f" % (r["username"], r["usd_balance"], inr)
    return _tx(go)


def credit(c, rid, inr, topup_id=None, fx_rate=None, usd_amount=None):
    """Credit Pro USD using the exchange-rate snapshot captured when the order was created."""
    r = _one(c, "SELECT role FROM resellers WHERE id=?", (rid,))
    if not r or r["role"] != "pro":
        c.execute("UPDATE resellers SET balance=balance+?, bulk_up=0 WHERE id=?", (inr, rid))
        return
    fx = float(fx_rate or rate(c))
    if not fx:
        raise ValueError("USD rate is not set")
    usd = cents(usd_amount if usd_amount is not None else inr / fx)
    c.execute("UPDATE resellers SET usd_balance=ROUND(usd_balance+?,2) WHERE id=?", (usd, rid))
    if topup_id:
        c.execute("UPDATE topups SET usd=?, fx_rate=? WHERE id=?", (usd, fx, topup_id))
    log(c, rid, "deposit", inr, usd, fx)


def view(r):
    """The logged-in row: for a Pro, 'balance' means the USD wallet everywhere on his pages."""
    USD.set(r["role"] == "pro")
    if r["role"] != "pro":
        return r
    d = dict(r)
    d["balance"] = r["usd_balance"]
    return d


def fmt_money(v):
    return "%.2f" % float(v or 0)


JS = """<script>(function(){var T="__T__",f=window.fetch;
window.fetch=function(u,o){o=o||{};if((o.method||'GET').toUpperCase()!=='GET'&&new URL(u.url||u,location.href).origin===location.origin){var h=new Headers(o.headers||{});h.set('X-CSRF-Token',T);o.headers=h}return f.call(this,u,o)};
var x=XMLHttpRequest.prototype,O=x.open,S=x.send;x.open=function(m,u){this._p=m.toUpperCase()!=='GET'&&new URL(u,location.href).origin===location.origin;return O.apply(this,arguments)};
x.send=function(){if(this._p)this.setRequestHeader('X-CSRF-Token',T);return S.apply(this,arguments)};
function add(m){if(m&&m.method&&m.method.toLowerCase()==='post'&&!m.querySelector('input[name=_csrf]')){var i=document.createElement('input');i.type='hidden';i.name='_csrf';i.value=T;m.appendChild(i)}}
var s=HTMLFormElement.prototype.submit;HTMLFormElement.prototype.submit=function(){add(this);return s.call(this)};
addEventListener('submit',function(e){add(e.target);if(e.defaultPrevented)return;if(e.target._sent){e.preventDefault();return}e.target._sent=1;setTimeout(function(){e.target._sent=0},4000)})})();</script>"""


def token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


PAGE = """{% extends 'abase.html' %}{% block c %}<h2>Pro Reseller (USD)</h2>
{% for c,m in get_flashed_messages(with_categories=true) %}<div class="flash {{c}}">{{m}}</div>{% endfor %}
<div class=card><h3>Exchange rate</h3><form method=post class=row><input type=hidden name=a value=rate>
<label>$1 = Rs <input name=rate type=number step=any min=0.01 value="{{fx or ''}}" required></label><button>Save</button></form>
{% if fx %}<p><b>A Rs 100 deposit gives a Pro Reseller ${{'%.2f'|format(100/fx)}}.</b></p>{% endif %}<p class=hint>Used only for new conversions and deposits. Wallets and USD prices do not change.</p></div>
<div class=card><h3>Pro minimum deposit</h3><form method=post class=row><input type=hidden name=a value=min_deposit><label>Minimum USD $ <input name=min_usd type=number min=0.01 max=100000 step=0.01 value="{{'%.2f'|format(min_usd)}}" required></label><button>Save minimum</button></form><p class=hint>Custom Pro deposits below this amount are rejected on the server.</p></div>
<div class=card><form method=get><label>Prices for <select name=rid onchange="this.form.submit()"><option value=0>Default (all Pro Resellers)</option>
{% for p in pros %}<option value={{p.id}} {{'selected' if p.id==rid}}>{{p.username}} (${{'%.2f'|format(p.usd_balance)}})</option>{% endfor %}</select></label></form></div>
<div class="card tw"><form method=post><input type=hidden name=a value=prices><input type=hidden name=rid value={{rid}}>
<table><tr><th>Product</th><th>Plan</th>{% if rid %}<th>Default $</th>{% endif %}<th>{{'Individual' if rid else 'Default'}} price $</th></tr>
{% for x in plans %}<tr><td>{{x.pname}}</td><td>{{x.name}}</td>{% if rid %}<td>{{'%.2f'|format(x.pro_usd) if x.pro_usd else '-'}}</td>{% endif %}
<td><input name="p{{x.id}}" type=number step=0.01 min=0 value="{{'%.2f'|format(x.val) if x.val else ''}}" style="width:100px"></td></tr>{% endfor %}</table>
<p class=hint>Empty = {{'use the default price' if rid else 'this plan is not sold to Pro Resellers'}}.</p><button>Save prices</button></form></div>{% endblock %}"""


def setup(app, q, db_path, admin_required, reseller_only, templates):
    H.update(q=q, db=db_path)
    app.jinja_env.globals["csrf_token"] = token
    app.jinja_env.filters["paid"] = lambda x: ("$" + fmt_money(x["usd"])) if "usd" in x.keys() and x["usd"] is not None else app.jinja_env.filters["inr_"](x["price"])
    app.jinja_env.filters["top"] = lambda t: "\u20b9%g" % t["amount"] + (" \u2192 $%.2f" % t["usd"] if t["usd"] is not None else "")

    @app.teardown_request
    def _reset(_e=None):
        USD.set(False)

    @app.context_processor
    def _ctx():
        return dict(MYCUR="$" if USD.get() else "\u20b9", PRO_FX=rate() if USD.get() else 0)

    @app.before_request
    def _csrf():
        USD.set(False)
        if request.method in ("GET", "HEAD", "OPTIONS") or request.path.startswith(("/api/v1/", "/bnpay/", "/media/")):
            return None
        if not (session.get("rid") or session.get("admin") or session.get("adm_pre")):
            return None
        sent = request.headers.get("X-CSRF-Token") or request.form.get("_csrf") or ""
        if not hmac.compare_digest(sent.encode(), token().encode()):
            abort(403, "Security check failed. Reload the page and try again.")

    @app.after_request
    def _inject(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        if resp.mimetype != "text/html" or resp.direct_passthrough or resp.is_streamed or request.path.startswith("/api/v1/"):
            return resp
        if not (session.get("rid") or session.get("admin") or session.get("adm_pre")):
            return resp
        t = token()
        html = resp.get_data(as_text=True)
        html = re.sub(r"(<form\b[^>]*\bmethod=[\"']?post\b[^>]*>)",
                      lambda m: m.group(1) + '<input type=hidden name=_csrf value="%s">' % t, html, flags=re.I)
        js = JS.replace("__T__", t)
        m = re.search(r"<head[^>]*>|<meta charset[^>]*>|<!doctype[^>]*>", html, re.I)
        i = m.end() if m else 0
        resp.set_data(html[:i] + js + html[i:])
        resp.headers["Cache-Control"] = "no-store"
        return resp

    templates["admin_reseller.html"] = templates["admin_reseller.html"].replace(
        "{% block c %}", "{% block c %}{% if r.role=='pro' %}<div class=card><b>PRO: USD wallet ${{'%.2f'|format(r.usd_balance)}}</b> &mdash; "
        "amounts added or removed here are in USD. Rupee custom prices do not apply. <a href=\"/admin/pro-usd?rid={{r.id}}\">Set USD prices</a></div>{% endif %}", 1)

    templates["wallet.html"] = templates["wallet.html"].replace(
        "{% block c %}", "{% block c %}{% if PRO_FX %}<div class=card><b>USD wallet.</b> You pay in rupees and receive dollars: $1 = \u20b9{{PRO_FX}}. "
        "Example: \u20b9500 = ${{'%.2f'|format(500/PRO_FX)}}</div>{% endif %}", 1)

    # Pro $ price sits beside the reseller price on Admin > Products
    t = templates["admin_products.html"]
    for old, new in (
            ("<th>User price</th>", "<th>User price</th><th>Pro price $</th>"),
            ('value="{{user_price_of(pl)}}" style="width:90px"></td>', 'value="{{user_price_of(pl)}}" style="width:90px"></td>'
             '<td><input name=pro_usd type=number step=0.01 min=0 value="{{\'%.2f\'|format(pl.pro_usd) if pl.pro_usd else \'\'}}" placeholder="Pro $" aria-label="Pro price in dollars" style="width:90px"></td>'),
            ('placeholder="User price (auto)" style="width:140px">', 'placeholder="User price (auto)" style="width:140px"><input name=pro_usd type=number step=0.01 min=0 placeholder="Pro price $" style="width:130px">'),
            ("input[name=user_price],select", "input[name=user_price],input[name=pro_usd],select"),
            ("user_price:val(tr,'user_price'),", "user_price:val(tr,'user_price'),pro_usd:val(tr,'pro_usd'),"),
            ("<td colspan=6>No plans", "<td colspan=7>No plans")):
        # Be safe when an earlier template layer already added the Pro USD field.
        # Apply each patch once; do not crash on an already-patched selector/header.
        if old in t:
            t = t.replace(old, new, 1)
        elif new in t:
            pass
        else:
            raise RuntimeError("Pro USD template patch target not found: %r" % (old,))
    templates["admin_products.html"] = t

    def save_usd(pid, raw):
        try:
            v = cents(str(raw).strip() or 0)
            if 0 <= v < 100000:
                q("UPDATE plans SET pro_usd=? WHERE id=?", (v, int(pid)), commit=True)
        except (ValueError, TypeError, ArithmeticError):
            flash("A Pro price was not a number and was skipped", "err")

    original = app.view_functions["admin_products"]

    @admin_required
    def products_with_usd():
        f, before = request.form, None
        if request.method == "POST":
            a = f.get("action")
            if a == "edit_plan" and "pro_usd" in f:
                save_usd(f.get("plan_id"), f["pro_usd"])
            elif a == "bulk_plans":
                try:
                    for x in json.loads(f.get("data") or "[]"):
                        if "pro_usd" in x:
                            save_usd(x["id"], x["pro_usd"])
                except (ValueError, KeyError, TypeError):
                    pass
            elif a == "plan" and (f.get("pro_usd") or "").strip():
                before = {r["id"] for r in q("SELECT id FROM plans")}
        resp = original()
        if before is not None:
            for r in q("SELECT id FROM plans"):
                if r["id"] not in before:
                    save_usd(r["id"], f["pro_usd"])
        return resp
    app.view_functions["admin_products"] = products_with_usd

    templates["admin_reseller.html"] = templates["admin_reseller.html"].replace(
        "{% block c %}", "{% block c %}{% if not r.parent_id %}<form method=post action=\"/admin/account/{{r.id}}/{{'unpro' if r.role=='pro' else 'pro'}}\">"
        "<input type=hidden name=next value=\"/admin/reseller/{{r.id}}\"><button class=g>{{'Remove Pro (back to Reseller, rupees)' if r.role=='pro' else 'Make Pro Reseller (dollars)'}}</button></form>{% endif %}", 1)

    @app.route("/api-docs/reveal", methods=["POST"])
    @reseller_only
    def reveal_token():
        resp = jsonify(token=request.r["api_key"])
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/admin/pro-usd", methods=["GET", "POST"])
    @admin_required
    def admin_pro_usd():
        rid = request.values.get("rid", 0, type=int)
        if rid and not q("SELECT 1 FROM resellers WHERE id=? AND role='pro' AND deleted=0", (rid,), one=True):
            abort(404)
        if request.method == "POST" and request.form.get("a") == "rate":
            try:
                v = float(request.form.get("rate", ""))
                if not 0 < v < 100000:
                    raise ValueError
            except ValueError:
                flash("Enter a valid rate", "err")
                return redirect("/admin/pro-usd")

            def save(c):
                first = not rate(c)
                c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES('usd_inr_rate',?)", ("%g" % v,))
                if first:     # accounts that were Pro before this update: move their rupees to the USD wallet once
                    for r in c.execute("SELECT id, balance FROM resellers WHERE role='pro' AND balance>0").fetchall():
                        usd = cents(r["balance"] / v)
                        c.execute("UPDATE resellers SET usd_balance=ROUND(usd_balance+?,2), balance=0 WHERE id=?", (usd, r["id"]))
                        log(c, r["id"], "upgrade", r["balance"], usd, v)
            _tx(save)
            H["clear"]()
            flash("Exchange rate saved", "ok")
            return redirect("/admin/pro-usd")
        if request.method == "POST" and request.form.get("a") == "min_deposit":
            try:
                v = cents(request.form.get("min_usd", ""))
                if not 0 < v <= 100000:
                    raise ValueError
                q("INSERT OR REPLACE INTO settings(k,v) VALUES('pro_min_deposit_usd',?)", ("%g" % v,), commit=True)
                H["clear"]()
                flash("Minimum Pro deposit saved", "ok")
            except (ValueError, TypeError, ArithmeticError):
                flash("Enter a valid minimum USD amount", "err")
            return redirect("/admin/pro-usd")
        if request.method == "POST":
            bad = 0
            for pl in q("SELECT id FROM plans"):
                raw = (request.form.get("p%d" % pl["id"]) or "").strip()
                try:
                    v = cents(raw) if raw else 0.0
                    if not 0 <= v < 100000:
                        raise ValueError
                except (ValueError, ArithmeticError):
                    bad += 1
                    continue
                if not rid:
                    q("UPDATE plans SET pro_usd=? WHERE id=?", (v, pl["id"]), commit=True)
                elif v:
                    q("INSERT OR REPLACE INTO pro_prices VALUES(?,?,?)", (rid, pl["id"], v), commit=True)
                else:
                    q("DELETE FROM pro_prices WHERE reseller_id=? AND plan_id=?", (rid, pl["id"]), commit=True)
            flash("Prices saved" + (" (%d invalid values skipped)" % bad if bad else ""), "ok")
            return redirect("/admin/pro-usd?rid=%d" % rid)
        mine = {r["plan_id"]: r["usd"] for r in q("SELECT plan_id, usd FROM pro_prices WHERE reseller_id=?", (rid,))}
        plans = [dict(x, val=mine.get(x["id"]) if rid else x["pro_usd"]) for x in
                 q("SELECT pl.id, pl.name, pl.pro_usd, pr.name pname FROM plans pl JOIN products pr ON pr.id=pl.product_id ORDER BY pr.name, pl.id")]
        return render_template_string(PAGE, page="pro", title="Pro USD", fx=rate(), min_usd=float((H["q"]("SELECT v FROM settings WHERE k='pro_min_deposit_usd'", one=True) or ["10"])[0]), rid=rid, plans=plans,
                                      pros=q("SELECT id, username, usd_balance FROM resellers WHERE role='pro' AND deleted=0 ORDER BY username"))
