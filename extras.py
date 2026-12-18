"""Maintenance mode + PRO RESELLER (role='pro') + screen protection for pro accounts.
Admin page: /admin/pro"""
import threading
import time

from flask import request, session, redirect, render_template_string, flash, jsonify
from markupsafe import escape

H = {}

# Always reachable during maintenance: admin panel and payment callbacks
OPEN = ("/admin", "/bnpay/webhook", "/media/", "/favicon.ico")


def maint_on():
    return H["get_setting"]("maint_on", "0") == "1"


def maint_page():
    msg = H["get_setting"]("maint_msg", "") or "We are updating the website. Please come back soon."
    return ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>Under Maintenance</title><body style='margin:0;min-height:100vh;display:flex;align-items:center;"
            "justify-content:center;background:#07070f;color:#eee;font-family:sans-serif;text-align:center;padding:24px'>"
            "<div><div style='font-size:64px'>&#128736;</div><h1>Under Maintenance</h1><p>%s</p></div>" % escape(msg)), 503


def pro_price(pl):
    """Provider cost + Rs 1 (day plans) or + Rs 0 (hour plans). No known cost -> normal reseller price."""
    try:
        cost, hours = float(pl["cost"] or 0), int(pl["hours"] or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        return pl["price"]
    if cost <= 0:
        return pl["price"]
    key, dflt = ("pro_add_hour", "0") if hours > 0 else ("pro_add_day", "1")
    return round(cost + float(H["get_setting"](key, dflt)), 2)


PROTECT = """<style>body{-webkit-user-select:none;user-select:none;-webkit-touch-callout:none}input,textarea{-webkit-user-select:text;user-select:text}
#pwm{position:fixed;inset:0;pointer-events:none;z-index:99990;overflow:hidden;opacity:.13;color:#fff;mix-blend-mode:difference;font:bold 14px sans-serif;display:flex;flex-wrap:wrap;align-content:space-around;justify-content:space-around}
#pwm span{transform:rotate(-28deg);padding:38px 14px;white-space:nowrap}
#pblk{position:fixed;inset:0;background:#000;z-index:99999;display:none}@media print{body{display:none!important}}</style>
<div id=pwm></div><div id=pblk></div>
<script>(function(){var t=__WHO__+' '+new Date().toLocaleString(),w=document.getElementById('pwm'),k=document.getElementById('pblk');
for(var i=0;i<40;i++){var s=document.createElement('span');s.textContent=t;w.appendChild(s)}
function b(v){k.style.display=v?'block':'none'}
addEventListener('blur',function(){b(1)});addEventListener('focus',function(){b(0)});k.onclick=function(){b(0)};
document.addEventListener('visibilitychange',function(){b(document.hidden)});
addEventListener('keyup',function(e){if(e.key==='PrintScreen'){b(1);setTimeout(function(){b(0)},2000)}});
['contextmenu','copy','cut','dragstart'].forEach(function(n){document.addEventListener(n,function(e){e.preventDefault()})})})();</script>"""

PAGE = """{% extends 'abase.html' %}{% block c %}<h2>Maintenance &amp; Pro Reseller</h2>
{% for c,m in get_flashed_messages(with_categories=true) %}<p><b>{{m}}</b></p>{% endfor %}
<div class=card><h3>Maintenance mode: {{'ON' if on else 'OFF'}}</h3><form method=post><input type=hidden name=a value=maint>
<input name=msg value="{{msg}}" placeholder="Message shown to visitors" style="width:100%">
<p><button name=on value=1>Turn ON</button> <button name=on value=0 class=g>Turn OFF</button></p></form></div>
<div class=card><h3>Pro price (added on provider cost, Rs)</h3><form method=post class=row><input type=hidden name=a value=price>
<label>Day plans <input name=day type=number step=any min=0 value="{{day}}" style="width:90px"></label>
<label>Hour plans <input name=hour type=number step=any min=0 value="{{hour}}" style="width:90px"></label><button>Save</button></form>
{% if nocost %}<p class=hint>{{nocost}} plan(s) have no provider cost, so Pro accounts pay the normal reseller price on them.</p>{% endif %}</div>
<div class=card><h3>Dollar rate (Rs for 1 USD)</h3><form method=post class=row><input type=hidden name=a value=rate>
<label>Tahir <input name=tahir type=number step=any min=0.01 value="{{rt}}" style="width:90px"></label>
<label>VIP Seller Hub <input name=vsh type=number step=any min=0.01 value="{{rv}}" style="width:90px"></label>
<label>License API <input name=lic type=number step=any min=0.01 value="{{rl}}" style="width:90px"></label><button>Save &amp; update prices</button></form>
<p class=hint>If VIP Seller Hub already sends prices in Rs, keep its value 1.</p></div>
<div class=card><h3>API low balance alert (Rs)</h3><form method=post class=row><input type=hidden name=a value=wallet>
<input name=limit type=number step=any min=0 value="{{limit}}" style="width:120px"><button>Save</button></form></div>
<div class="card tw"><h3>Accounts</h3><table><tr><th>Username</th><th>Type</th><th></th></tr>
{% for r in rows %}<tr><td>{{r.username}}</td><td>{{ {'pro':'PRO RESELLER','user':'User'}.get(r.role,'Reseller') }}</td><td>
<form method=post><input type=hidden name=a value=role><input type=hidden name=id value="{{r.id}}">
{% if r.role=='pro' %}<button name=role value=reseller class=g>Remove Pro</button>{% else %}<button name=role value=pro>Make Pro</button>{% endif %}</form></td></tr>{% endfor %}</table></div>{% endblock %}"""


_bal_lock = threading.Lock()
_last = {}


def check_balances(only=None):
    """Telegram alert to the admin when a provider wallet drops below the limit (once per drop)."""
    get, put = H["get_setting"], H["set_setting"]
    with _bal_lock:
        for src, label in (("tahir", "Tahir API"), ("vsh", "VIP Seller Hub"), ("lic", "License API")):
            if (only and src != only) or not H["api_enabled"](src) or not (get("%s_token" % src) or "").strip():
                continue
            if only and time.time() - _last.get(src, 0) < 60:     # many purchases: do not flood the API
                continue
            _last[src] = time.time()
            st = H["status"][src]()
            if not st.get("ok") or not st.get("has_bal", True):
                continue
            bal = float(st["balance"])
            cur = str(st.get("currency") or st.get("cur") or "").upper()
            rate = H["rates"][src]()
            if cur == "USD" or (src == "vsh" and not cur and rate != 1):   # wallet is in dollars
                bal *= rate
            limit = float(get("low_wallet_limit", "100"))
            flag = "low_wallet_%s" % src
            if bal >= limit:
                put(flag, "0")                                    # recharged: ready to alert again
            elif get(flag, "0") != "1":
                if H["send"]("\u26A0\uFE0F <b>LOW API BALANCE</b>\n%s: <b>Rs %.2f</b> left (below Rs %g).\nPlease recharge." % (label, bal, limit)):
                    put(flag, "1")


def check_later(src):
    if src in ("tahir", "vsh", "lic"):
        threading.Thread(target=check_balances, args=(src,), daemon=True).start()


def setup(app, q, get_setting, set_setting, admin_required, api_enabled, status, send, rates, resync):
    H.update(q=q, get_setting=get_setting, set_setting=set_setting, api_enabled=api_enabled,
             status=status, send=send, rates=rates, resync=resync)

    @app.before_request
    def _maintenance():
        if not maint_on() or request.path.startswith(OPEN) or session.get("admin"):
            return None
        if request.path.startswith("/api/"):
            return jsonify(success=False, ok=False, error="Under maintenance"), 503
        return maint_page()

    @app.after_request
    def _protect(resp):
        rid = session.get("rid")
        if rid and resp.status_code == 200 and resp.mimetype == "text/html" and not resp.direct_passthrough:
            r = q("SELECT username, role FROM resellers WHERE id=?", (rid,), one=True)
            if r and r["role"] == "pro" and not request.path.startswith("/admin"):
                import json
                who = json.dumps(r["username"]).replace("<", "\\u003c")
                html = resp.get_data(as_text=True)
                i = html.rfind("</body>")
                i = len(html) if i < 0 else i
                resp.set_data(html[:i] + PROTECT.replace("__WHO__", who) + html[i:])
                resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/admin/pro", methods=["GET", "POST"])
    @admin_required
    def admin_pro():
        if request.method == "POST":
            f = request.form
            if f.get("a") == "maint":
                set_setting("maint_msg", f.get("msg", "").strip()[:300])
                set_setting("maint_on", "1" if f.get("on") == "1" else "0")
            elif f.get("a") == "price":
                for key, name in (("pro_add_day", "day"), ("pro_add_hour", "hour")):
                    try:
                        set_setting(key, "%g" % max(float(f.get(name, "")), 0))
                    except ValueError:
                        pass
            elif f.get("a") == "rate":
                for name in ("tahir", "vsh", "lic"):
                    try:
                        val = float(f.get(name, ""))
                    except ValueError:
                        continue
                    if 0 < val < 1000:
                        set_setting("%s_rate" % name, "%g" % val)
                st = H["resync"]()                                 # recalculate Rs costs right now
                if st is None or st.get("errors"):
                    flash("Rate saved. Prices will update at the next check (within 6-7 minutes) "
                          "if the API is reachable and enabled.", "ok")
                    return redirect("/admin/pro")
            elif f.get("a") == "wallet":
                try:
                    set_setting("low_wallet_limit", "%g" % max(float(f.get("limit", "")), 0))
                    set_setting("low_wallet_tahir", "0")
                    set_setting("low_wallet_vsh", "0")
                    set_setting("low_wallet_lic", "0")
                except ValueError:
                    pass
            elif f.get("a") == "role" and f.get("role") in ("pro", "reseller"):
                q("UPDATE resellers SET role=?, otp_on=1 WHERE id=? AND deleted=0", (f["role"], f.get("id")), commit=True)
            flash("Saved", "ok")
            return redirect("/admin/pro")
        return render_template_string(
            PAGE, page="pro", title="Pro Reseller", on=maint_on(), msg=get_setting("maint_msg", ""),
            day=get_setting("pro_add_day", "1"), hour=get_setting("pro_add_hour", "0"),
            rt="%g" % H["rates"]["tahir"](), rv="%g" % H["rates"]["vsh"](), rl="%g" % H["rates"]["lic"](),
            limit=get_setting("low_wallet_limit", "100"),
            nocost=q("SELECT COUNT(*) FROM plans WHERE COALESCE(cost,0)<=0", one=True)[0],
            rows=q("SELECT id, username, role FROM resellers WHERE deleted=0 AND COALESCE(parent_id,0)=0 ORDER BY username"))
