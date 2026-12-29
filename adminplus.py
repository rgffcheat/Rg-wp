"""
adminplus.py  -  PART 1
  1) Admin > Price Control : raise / lower prices by % for ONE product or ALL products, for ALL accounts
                              or for ONE reseller / user. Preview first. Below-provider-cost alert (page + Telegram).
  2) Admin > Devices        : every browser that logged in as admin (device, IP, login time). Remove = logged out at once.
"""
import re
import threading
import time

H = {}
_lock = threading.Lock()


def _now():
    return int(time.time())


def init_schema():
    c = H["db"]()
    try:
        cols = [r[1] for r in c.execute("PRAGMA table_info(adm_devices)")]
        for col, ddl in (("last_login", "INTEGER"), ("first_login", "INTEGER"), ("logins", "INTEGER NOT NULL DEFAULT 0")):
            if col not in cols:
                c.execute("ALTER TABLE adm_devices ADD COLUMN %s %s" % (col, ddl))
        c.commit()
    finally:
        c.close()


# ------------------------------------------------------------------ below provider cost
def loss_rows():
    """Every price that is lower than what the provider (Tahir / VIP Seller Hub) charges us."""
    q, upo = H["q"], H["user_price_of"]
    out = []
    for pl in q("SELECT pl.*, p.name AS pname FROM plans pl JOIN products p ON p.id=pl.product_id WHERE COALESCE(pl.cost,0)>0"):
        cost = float(pl["cost"] or 0)
        rp = float(pl["price"] or 0)
        up = float(upo(pl))
        if rp < cost - 0.004:
            out.append(dict(plan_id=pl["id"], product=pl["pname"], plan=pl["name"], who="Reseller price (all)", price=rp, cost=cost))
        if up < cost - 0.004:
            out.append(dict(plan_id=pl["id"], product=pl["pname"], plan=pl["name"], who="User price (all)", price=up, cost=cost))
    for cp in q("SELECT cp.price AS cprice, r.username, r.role, pl.id AS pid, pl.name AS plname, pl.cost AS cost, p.name AS pname "
                "FROM custom_prices cp JOIN resellers r ON r.id=cp.reseller_id JOIN plans pl ON pl.id=cp.plan_id "
                "JOIN products p ON p.id=pl.product_id WHERE COALESCE(pl.cost,0)>0 AND cp.price < pl.cost - 0.004"):
        out.append(dict(plan_id=cp["pid"], product=cp["pname"], plan=cp["plname"], who="%s (%s)" % (cp["username"], cp["role"] or "reseller"),
                        price=float(cp["cprice"]), cost=float(cp["cost"])))
    return out


def alert_loss(rows, title="PRICE BELOW PROVIDER COST"):
    esc = H["esc"]
    if not rows or not H["tg_send"]:
        return
    lines = ["<blockquote>\u26A0\uFE0F <b>%s</b></blockquote>" % title,
             "%d price(s) are lower than the provider price (you lose money on every sale):" % len(rows)]
    for r in rows[:15]:
        lines.append("\n<b>%s</b> - %s\n%s: %.2f INR  |  Provider: %.2f INR" % (esc(r["product"]), esc(r["plan"]), esc(r["who"]), r["price"], r["cost"]))
    if len(rows) > 15:
        lines.append("\n...and %d more (see Admin > Price Control)" % (len(rows) - 15))
    try:
        H["tg_send"]("\n".join(lines))
    except Exception as e:
        print("[price-control] telegram failed:", e)


def loss_check(force_alert=False):
    """Alert ONLY when the list of losing prices changed since the last check (no spam)."""
    rows = loss_rows()
    sig = "|".join(sorted("%s:%s:%.2f" % (r["plan_id"], r["who"], r["price"]) for r in rows))
    old = H["get_setting"]("pc_loss_sig", "")
    if sig != old or (force_alert and rows):
        H["set_setting"]("pc_loss_sig", sig)
        if rows:
            alert_loss(rows)
    return rows


def _loss_worker():
    time.sleep(150)
    while True:
        try:
            loss_check()
        except Exception as e:
            print("[price-control] loss check error:", e)
        time.sleep(20 * 60)


# ------------------------------------------------------------------ price change plan
def _f(v, d=0.0):
    try:
        return float(str(v).strip())
    except Exception:
        return d


def build_changes(form):
    """Returns (changes, error). A change = dict(plan_id, product, plan, side, old, new, cost, rid)."""
    q, upo, price_for = H["q"], H["user_price_of"], H["price_for"]
    pct = _f(form.get("pct"))
    if pct == 0 or not (-90 <= pct <= 1000):
        return [], "Enter a percentage between -90 and 1000 (not 0)."
    f = 1 + pct / 100.0
    acct = form.get("acct", "all")
    prod = form.get("prod", "all")
    side = form.get("side", "both")
    sql = "SELECT pl.*, p.name AS pname FROM plans pl JOIN products p ON p.id=pl.product_id"
    args = ()
    if prod != "all":
        if not prod.isdigit():
            return [], "Choose a product."
        sql += " WHERE pl.product_id=?"
        args = (int(prod),)
    plans = q(sql + " ORDER BY p.id, pl.id", args)
    ch = []
    if acct == "all":
        if side not in ("both", "reseller", "user", "pro", "all"):
            return [], "Choose what to change."
        for pl in plans:
            cost = float(pl["cost"] or 0)
            if side in ("both", "reseller", "all"):
                old = float(pl["price"] or 0)
                ch.append(dict(plan_id=pl["id"], product=pl["pname"], plan=pl["name"], side="reseller", old=old,
                               new=round(max(old * f, 0), 2), cost=cost, rid=0))
            if side in ("both", "user", "all"):
                old = float(upo(pl))
                ch.append(dict(plan_id=pl["id"], product=pl["pname"], plan=pl["name"], side="user", old=old,
                               new=round(max(old * f, 0), 2), cost=cost, rid=0))
            if side in ("pro", "all"):
                old = float(pl["pro_usd"] or 0)
                ch.append(dict(plan_id=pl["id"], product=pl["pname"], plan=pl["name"], side="pro", old=old,
                               new=round(max(old * f, 0), 2), cost=0, rid=0))
        return ch, None
    if not acct.isdigit():
        return [], "Choose an account."
    r = q("SELECT * FROM resellers WHERE id=?", (int(acct),), one=True)
    if not r:
        return [], "Account not found."
    if int(r["parent_id"] or 0):
        return [], "This is a sub-reseller: his price follows his parent's price + the parent's markup. Change the parent instead."
    if r["role"] == "pro":
        for pl in plans:
            cp = q("SELECT usd FROM pro_prices WHERE reseller_id=? AND plan_id=?", (r["id"], pl["id"]), one=True)
            old = float(cp["usd"] if cp and cp["usd"] else (pl["pro_usd"] or 0))
            ch.append(dict(plan_id=pl["id"], product=pl["pname"], plan=pl["name"], side="pro_account", old=old,
                           new=round(max(old * f, 0), 2), cost=0, rid=r["id"]))
    else:
        for pl in plans:
            old = float(price_for(r["id"], pl)[0])
            ch.append(dict(plan_id=pl["id"], product=pl["pname"], plan=pl["name"], side="account", old=old,
                           new=round(max(old * f, 0), 2), cost=float(pl["cost"] or 0), rid=r["id"]))
    return ch, None


def apply_changes(ch, form):
    db = H["db"]
    c = db()
    n = 0
    try:
        f = 1 + _f(form.get("pct")) / 100.0
        for x in ch:
            if x["side"] == "reseller":
                c.execute("UPDATE plans SET price=? WHERE id=?", (x["new"], x["plan_id"]))
            elif x["side"] == "user":
                c.execute("UPDATE plans SET user_price=? WHERE id=?", (x["new"], x["plan_id"]))
            elif x["side"] == "pro":
                c.execute("UPDATE plans SET pro_usd=? WHERE id=?", (x["new"], x["plan_id"]))
            elif x["side"] == "pro_account":
                c.execute("INSERT OR REPLACE INTO pro_prices(reseller_id,plan_id,usd) VALUES(?,?,?)",
                          (x["rid"], x["plan_id"], x["new"]))
            else:
                c.execute("INSERT OR REPLACE INTO custom_prices(reseller_id,plan_id,price) VALUES(?,?,?)",
                          (x["rid"], x["plan_id"], x["new"]))
            n += 1
        if form.get("acct", "all") == "all" and form.get("side", "both") in ("both", "reseller") and form.get("custom"):
            ids = sorted({x["plan_id"] for x in ch})
            if ids:
                marks = ",".join("?" * len(ids))
                for cp in c.execute("SELECT * FROM custom_prices WHERE plan_id IN (%s)" % marks, ids).fetchall():
                    c.execute("UPDATE custom_prices SET price=? WHERE reseller_id=? AND plan_id=?",
                              (round(max(float(cp["price"] or 0) * f, 0), 2), cp["reseller_id"], cp["plan_id"]))
        c.commit()
    finally:
        c.close()
    return n


# ------------------------------------------------------------------ templates
PRICE_HTML = """{% extends 'abase.html' %}{% block c %}<h2>{{ic('wallet',24)}} Price Control</h2>
<div class=card><h3>{{ic('bell',20)}} Below provider price</h3>
{% if loss %}<p class=mu style=\"color:#f87171\"><b>{{loss|length}}</b> price(s) are lower than the price you pay your API provider. You lose money on these:</p>
<div class=tw><table><tr><th>Product</th><th>Plan</th><th>Who</th><th>Your price</th><th>Provider</th></tr>
{% for r in loss[:60] %}<tr><td>{{r.product}}</td><td>{{r.plan}}</td><td>{{r.who}}</td><td><span class=\"pill e\">{{'%.2f'|format(r.price)}}</span></td><td>{{'%.2f'|format(r.cost)}}</td></tr>{% endfor %}</table></div>
{% if loss|length>60 %}<p class=mu>...and {{loss|length-60}} more.</p>{% endif %}
{% else %}<span class=\"pill a\">All prices are above the provider price</span>{% endif %}
<form method=post style=\"margin-top:10px\"><input type=hidden name=action value=check><button class=o>{{ic('check',16)}} Check now + send Telegram alert</button></form>
<p class=hint>Checked automatically every 20 minutes. A Telegram alert is sent to you when a new price drops below the provider price.</p></div>

<div class=card><h3>{{ic('wallet',20)}} Change prices by %</h3>
<form method=post>
<input type=hidden name=action value=preview>
<p class=mu>Which product</p>
<select name=prod style=\"width:100%\"><option value=all {{'selected' if f.prod=='all'}}>ALL products</option>
{% for p in products %}<option value=\"{{p.id}}\" {{'selected' if f.prod==p.id|string}}>{{p.name}}</option>{% endfor %}</select>
<p class=mu style=\"margin-top:10px\">Which account</p>
<select name=acct id=acct style=\"width:100%\"><option value=all {{'selected' if f.acct=='all'}}>EVERYBODY (normal prices of the plans)</option>
{% for a in accts %}<option value=\"{{a.id}}\" {{'selected' if f.acct==a.id|string}}>{{a.username}} ({{a.role or 'reseller'}})</option>{% endfor %}</select>
<div id=sidebox><p class=mu style=\"margin-top:10px\">What to change (only for EVERYBODY)</p>
<select name=side style=\"width:100%\"><option value=both {{'selected' if f.side=='both'}}>Reseller price + User price</option><option value=reseller {{'selected' if f.side=='reseller'}}>Only Reseller price</option><option value=user {{'selected' if f.side=='user'}}>Only User price (INR)</option><option value=pro {{'selected' if f.side=='pro'}}>Only Pro Reseller price (USD)</option><option value=all {{'selected' if f.side=='all'}}>All 3 prices (INR + USD)</option></select>
<label class=mu style=\"display:flex;gap:8px;align-items:center;margin-top:10px\"><input type=checkbox name=custom value=1 style=\"width:auto\" {{'checked' if f.custom}}> Also change resellers' special (custom) prices</label></div>
<p class=mu style=\"margin-top:10px\">Percentage (%) &mdash; plus raises, minus lowers (e.g. 10 or -10)</p>
<input name=pct type=number step=any min=-90 max=1000 value=\"{{f.pct}}\" required style=\"width:160px\">
<br><button class=g style=\"margin-top:12px\">{{ic('check')}} Preview</button></form>
<p class=hint>For ONE account the change is saved as that account's own price (other accounts are not touched). It is calculated from the price he pays right now, so doing +10% twice gives +21%.</p>
<script>(function(){var a=document.getElementById('acct'),b=document.getElementById('sidebox');function s(){b.style.display=a.value==='all'?'block':'none'}a.addEventListener('change',s);s()})()</script></div>

{% if prev %}<div class=card><h3>{{ic('check',20)}} Preview &mdash; nothing is saved yet</h3>
<p class=mu><b>{{prev|length}}</b> price(s) will change by <b>{{'%+g'|format(f.pct|float)}}%</b>.{% if bad %} <span class=\"pill e\">{{bad}} will be BELOW provider price</span>{% endif %}</p>
<div class=tw><table><tr><th>Product</th><th>Plan</th><th>Price</th><th>Now</th><th>New</th></tr>
{% for x in prev[:150] %}<tr><td>{{x.product}}</td><td>{{x.plan}}</td><td>{{ {'reseller':'Reseller (INR)','user':'User (INR)','pro':'Pro (USD)','pro_account':'This Pro account (USD)','account':'This account (INR)'}[x.side] }}</td><td>{{'%.2f'|format(x.old)}}</td>
<td>{{'%.2f'|format(x.new)}}{% if x.cost>0 and x.new < x.cost-0.004 %} <span class=\"pill e\">LOSS (provider {{'%.2f'|format(x.cost)}})</span>{% endif %}</td></tr>{% endfor %}</table></div>
{% if prev|length>150 %}<p class=mu>Showing the first 150 of {{prev|length}}.</p>{% endif %}
<form method=post style=\"margin-top:12px\"><input type=hidden name=action value=apply>
<input type=hidden name=prod value=\"{{f.prod}}\"><input type=hidden name=acct value=\"{{f.acct}}\"><input type=hidden name=side value=\"{{f.side}}\"><input type=hidden name=pct value=\"{{f.pct}}\">
{% if f.custom %}<input type=hidden name=custom value=1>{% endif %}
<button class=g {% if bad %}onclick=\"return confirm('{{bad}} price(s) will be below the provider price. Apply anyway?')\"{% endif %}>{{ic('check')}} Apply now</button></form></div>{% endif %}

<div class=card><h3>{{ic('trash',20)}} Remove one account's special prices</h3>
<form method=post onsubmit=\"return confirm('Delete the special prices of this account? He pays the normal prices again.')\">
<input type=hidden name=action value=reset>
<select name=acct style=\"width:100%\" required><option value=\"\">Choose account</option>{% for a in accts %}<option value=\"{{a.id}}\">{{a.username}} ({{a.role or 'reseller'}}) &mdash; {{a.nc}} special price(s)</option>{% endfor %}</select>
<select name=prod style=\"width:100%;margin-top:8px\"><option value=all>ALL products</option>{% for p in products %}<option value=\"{{p.id}}\">{{p.name}}</option>{% endfor %}</select>
<button class=r style=\"margin-top:10px\">Reset to normal price</button></form></div>{% endblock %}"""

DEV_HTML = """{% extends 'abase.html' %}{% block c %}<h2>{{ic('phone',24)}} Admin Devices</h2>
<div class=card><p class=mu>Every browser that logged in to the admin panel. <b>Remove</b> logs that device out immediately and it can only come back after you approve it again in Telegram. <b>Block</b> stops it for good.</p>
<div class=tw><table class=devt><tr><th>Device</th><th>Status</th><th>Logged in</th><th></th></tr>
{% for d in rows %}<tr><td><b>{{d.label or 'Unknown'}}</b>{% if d.dev_id==me %} <span class=\"pill p\">This device</span>{% endif %}<div class=mu>{{d.ip}}</div></td>
<td>{% if d.status=='approved' %}<span class=\"pill a\">Approved</span>{% elif d.status=='pending' %}<span class=\"pill c\">Waiting</span>{% else %}<span class=\"pill e\">Blocked</span>{% endif %}</td>
<td>{% if d.last_login %}{{d.last_login|dt}}<div class=mu>{{d.logins or 1}} login(s) &middot; first {{(d.first_login or d.created)|dt}}</div>{% else %}<span class=mu>never logged in</span><div class=mu>asked {{d.created|dt}}</div>{% endif %}
{% if d.last_seen %}<div class=mu>last used {{d.last_seen|dt}}</div>{% endif %}</td>
<td style=\"white-space:nowrap\"><form method=post style=\"display:inline\"><input type=hidden name=id value=\"{{d.id}}\">
{% if d.status!='approved' %}<button class=g name=action value=approve>Approve</button> {% endif %}
{% if d.status!='denied' %}<button class=o name=action value=deny onclick=\"return confirm('Block this device?')\">Block</button> {% endif %}
<button class=r name=action value=remove onclick=\"return confirm('{{'This is the device you are using now. You will be logged out. Continue?' if d.dev_id==me else 'Remove this device and log it out now?'}}')\">{{ic('trash',16)}} Remove</button></form></td></tr>
{% else %}<tr><td colspan=4>No devices yet.</td></tr>{% endfor %}</table></div>
{% if rows|length>1 %}<form method=post style=\"margin-top:12px\" onsubmit=\"return confirm('Log out and remove ALL other devices?')\"><input type=hidden name=action value=remove_others><button class=r>Remove all other devices</button></form>{% endif %}</div>{% endblock %}"""


PROD_PRICES_HTML = """<div class=card id=prices><h3>{{ic('wallet',20)}} Prices of {{r.username}}</h3>
{% if r.parent_id %}<p class=mu>This is a <b>sub-reseller</b>: he pays his parent's price + the markup his parent set. Change it from the parent's profile.</p>
{% else %}<p class=mu>Every product below has its own box. Type a <b>%</b> and press <b>Raise</b> or <b>Lower</b> to change ALL plans of that product for this account only (it works from the price he pays now). Or type an exact price in a plan's box and press <b>Save</b>. Empty box = normal price. A red mark means the price is below your provider price.</p>
{% for p in cat %}<form method=post action="/admin/reseller/{{r.id}}/price-edit" id="prod{{p.id}}" style="border:1px solid rgba(255,255,255,.1);border-radius:14px;padding:12px;margin:12px 0">
<input type=hidden name=prod value="{{p.id}}">
<div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between"><b>{{p.name}}</b>
<span style="display:flex;gap:6px;align-items:center;flex-wrap:wrap"><input name=pct type=number step=any min=0 max=1000 placeholder="%" style="width:80px">
<button class=g name=action value=pct_up onclick="return pcChk(this.form,'raise')">+ Raise</button>
<button class=o name=action value=pct_down onclick="return pcChk(this.form,'lower')">&minus; Lower</button>
<button class=r name=action value=reset onclick="return confirm('Remove this account\\'s special prices of {{p.name}}?')">Reset</button></span></div>
<div class=tw><table><tr><th>Plan</th><th>Normal</th><th>He pays</th><th>Set price</th></tr>
{% for pl in p.plans %}{% set i = pinfo.get(pl.id) %}<tr><td>{{pl.name}}</td><td>{{'%.2f'|format(i.norm if i else pl.price)}}</td>
<td><b {% if i and i.cost>0 and pl.list_price < i.cost-0.004 %}style="color:#f87171"{% endif %}>{{'%.2f'|format(pl.list_price)}}</b>{% if pl.custom %} <span class="pill p">special</span>{% endif %}{% if i and i.cost>0 and pl.list_price < i.cost-0.004 %} <span class="pill e">LOSS &middot; provider {{'%.2f'|format(i.cost)}}</span>{% endif %}</td>
<td><input name="p_{{pl.id}}" type=number step=any min=0 value="{{pl.list_price if pl.custom}}" placeholder="normal" style="width:110px"></td></tr>{% endfor %}</table></div>
<button class=g name=action value=save style="margin-top:8px">Save {{p.name}} prices</button></form>{% endfor %}
<script>function pcChk(f,w){var v=parseFloat(f.pct.value);if(!(v>0)){alert('Type a percentage first (for example 10).');return false}return confirm(w+' every plan of this product by '+v+'% for this account?')}</script>{% endif %}</div>"""


def _swap_prices_card(T):
    t = T.get("admin_reseller.html", "")
    a = t.find("{% if r.role!='user' %}<div class=card><h3>Custom Prices</h3>")
    b = t.find("{% endif %}\n{% if r.role=='user' and not r.deleted %}", a if a >= 0 else 0)
    if a >= 0 and b > a:
        T["admin_reseller.html"] = t[:a] + "{% if r.role!='pro' %}" + PROD_PRICES_HTML + "{% endif %}" + t[b + len("{% endif %}"):]


def _link(T, before_href, new_href, label, page):
    marker = '<a href="%s"' % new_href
    if marker in T["abase.html"]:
        return
    anchor = T["abase.html"].find('<a href="%s"' % before_href)
    if anchor < 0:
        return
    end = T["abase.html"].index("</a>", anchor) + 4
    T["abase.html"] = T["abase.html"][:end] + '<a href="%s" class="{{\'on\' if page==\'%s\'}}">%s</a>' % (new_href, page, label) + T["abase.html"][end:]


def setup(app, **helpers):
    H.update(helpers)
    init_schema()
    from flask import request, render_template, redirect, flash
    from templates_ui7 import TEMPLATES as T
    admin_required, q = H["admin_required"], H["q"]

    T["admin_price_control.html"] = PRICE_HTML
    T["admin_devices.html"] = DEV_HTML
    _link(T, "/admin/bulk-price", "/admin/price-control", "Price Control", "pricectl")
    _link(T, "/admin/price-control", "/admin/devices", "Devices", "devices")

    def _ctx(form=None, prev=None, bad=0):
        form = form or {}
        f = dict(prod=form.get("prod", "all"), acct=form.get("acct", "all"), side=form.get("side", "both"),
                 pct=form.get("pct", ""), custom=bool(form.get("custom")))
        products = q("SELECT id, name FROM products ORDER BY (CASE WHEN pos>0 THEN pos ELSE id END), id")
        accts = q("SELECT r.id, r.username, r.role, (SELECT COUNT(*) FROM custom_prices c WHERE c.reseller_id=r.id) AS nc "
                  "FROM resellers r WHERE COALESCE(r.parent_id,0)=0 ORDER BY r.username COLLATE NOCASE")
        return dict(f=f, products=products, accts=accts, prev=prev, bad=bad, loss=loss_rows(), page="pricectl")

    @app.route("/admin/price-control", methods=["GET", "POST"])
    @admin_required
    def admin_price_control():
        if request.method == "POST":
            a = request.form.get("action")
            if a == "check":
                rows = loss_check(force_alert=True)
                flash("%d price(s) below provider price." % len(rows) if rows else "All prices are above the provider price.", "err" if rows else "ok")
                return redirect("/admin/price-control")
            if a == "reset":
                acct, prod = request.form.get("acct", ""), request.form.get("prod", "all")
                if not acct.isdigit():
                    flash("Choose an account.", "err")
                    return redirect("/admin/price-control")
                if prod.isdigit():
                    q("DELETE FROM custom_prices WHERE reseller_id=? AND plan_id IN (SELECT id FROM plans WHERE product_id=?)",
                      (int(acct), int(prod)), commit=True)
                else:
                    q("DELETE FROM custom_prices WHERE reseller_id=?", (int(acct),), commit=True)
                flash("Special prices removed. The account pays the normal prices again.", "ok")
                return redirect("/admin/price-control")
            if a in ("preview", "apply"):
                ch, err = build_changes(request.form)
                if err:
                    flash(err, "err")
                    return render_template("admin_price_control.html", **_ctx(request.form))
                if not ch:
                    flash("Nothing to change (no plans found).", "err")
                    return render_template("admin_price_control.html", **_ctx(request.form))
                if a == "preview":
                    bad = sum(1 for x in ch if x["cost"] > 0 and x["new"] < x["cost"] - 0.004)
                    return render_template("admin_price_control.html", **_ctx(request.form, prev=ch, bad=bad))
                with _lock:
                    n = apply_changes(ch, request.form)
                rows = loss_check(force_alert=True)
                flash("Done: %d price(s) changed by %+g%%." % (n, _f(request.form.get("pct"))), "ok")
                if rows:
                    flash("WARNING: %d price(s) are now below the provider price (Telegram alert sent)." % len(rows), "err")
                return redirect("/admin/price-control")
            return redirect("/admin/price-control")
        return render_template("admin_price_control.html", **_ctx())

    @app.route("/admin/devices", methods=["GET", "POST"])
    @admin_required
    def admin_devices_page():
        me = request.cookies.get("rgd", "")
        if request.method == "POST":
            a = request.form.get("action")
            did = request.form.get("id", "")
            if a == "remove_others":
                q("DELETE FROM adm_devices WHERE dev_id<>?", (me,), commit=True)
                flash("All other devices were removed and logged out.", "ok")
            elif did.isdigit():
                d = q("SELECT * FROM adm_devices WHERE id=?", (int(did),), one=True)
                if d:
                    if a == "remove":
                        q("DELETE FROM adm_devices WHERE id=?", (d["id"],), commit=True)
                        flash("Device removed. It is logged out now.", "ok")
                        if d["dev_id"] == me:
                            return redirect("/admin/login")
                    elif a == "deny":
                        q("UPDATE adm_devices SET status='denied', decided=? WHERE id=?", (_now(), d["id"]), commit=True)
                        flash("Device blocked.", "ok")
                    elif a == "approve":
                        q("UPDATE adm_devices SET status='approved', decided=? WHERE id=?", (_now(), d["id"]), commit=True)
                        flash("Device approved.", "ok")
            return redirect("/admin/devices")
        rows = q("SELECT * FROM adm_devices ORDER BY COALESCE(last_login, last_seen, created) DESC")
        return render_template("admin_devices.html", rows=rows, me=me, page="devices")


    _swap_prices_card(T)

    @app.route("/admin/reseller/<int:rid>/price-edit", methods=["POST"])
    @admin_required
    def admin_reseller_price_edit(rid):
        from flask import abort
        r = q("SELECT * FROM resellers WHERE id=?", (rid,), one=True) or abort(404)
        back = "/admin/reseller/%d" % rid
        if r["role"] == "pro":
            flash("Pro Reseller prices are USD. Use the Pro USD price settings.", "err")
            return redirect("/admin/pro-usd?rid=%d" % rid)
        if int(r["parent_id"] or 0):
            flash("Sub-reseller prices follow his parent. Change the parent instead.", "err")
            return redirect(back)
        prod = request.form.get("prod", "")
        if not prod.isdigit():
            return redirect(back)
        back += "#prod" + prod
        a = request.form.get("action", "")
        plans = q("SELECT * FROM plans WHERE product_id=?", (int(prod),))
        pname = (q("SELECT name FROM products WHERE id=?", (int(prod),), one=True) or {"name": ""})["name"]
        price_for = H["price_for"]
        n = 0
        with _lock:
            if a == "save":
                for pl in plans:
                    k = "p_%d" % pl["id"]
                    if k not in request.form:
                        continue
                    v = request.form.get(k, "").strip()
                    if v == "":
                        q("DELETE FROM custom_prices WHERE reseller_id=? AND plan_id=?", (rid, pl["id"]), commit=True)
                    else:
                        q("INSERT OR REPLACE INTO custom_prices(reseller_id,plan_id,price) VALUES(?,?,?)",
                          (rid, pl["id"], round(max(_f(v), 0), 2)), commit=True)
                    n += 1
                flash("%s: prices saved." % pname, "ok")
            elif a == "reset":
                for pl in plans:
                    q("DELETE FROM custom_prices WHERE reseller_id=? AND plan_id=?", (rid, pl["id"]), commit=True)
                flash("%s: back to the normal prices." % pname, "ok")
            elif a in ("pct_up", "pct_down"):
                pct = _f(request.form.get("pct"))
                if not (0 < pct <= 1000) or (a == "pct_down" and pct >= 100):
                    flash("Type a percentage (lower: less than 100).", "err")
                    return redirect(back)
                f = 1 + pct / 100.0 if a == "pct_up" else 1 - pct / 100.0
                for pl in plans:
                    cur = float(price_for(rid, pl)[0])
                    q("INSERT OR REPLACE INTO custom_prices(reseller_id,plan_id,price) VALUES(?,?,?)",
                      (rid, pl["id"], round(max(cur * f, 0), 2)), commit=True)
                    n += 1
                flash("%s: %d plan(s) %s by %g%% for %s." % (pname, n, "raised" if a == "pct_up" else "lowered", pct, r["username"]), "ok")
            else:
                return redirect(back)
        bad = [x for x in loss_rows() if x["who"].startswith(r["username"] + " (") and x["product"] == pname]
        if bad:
            flash("WARNING: %d price(s) of %s are now below the provider price." % (len(bad), pname), "err")
            loss_check(force_alert=True)
        return redirect(back)

    threading.Thread(target=_loss_worker, daemon=True, name="price-loss-check").start()
