"""Admin > Pro & Channel: your own PRO Reseller price per plan, all users <-> reseller in one click, All Updates channel link."""
import re
from flask import request, redirect, flash, render_template

PAGE = """{% extends 'abase.html' %}{% block c %}<h2>{{ic('crown',24)}} Pro &amp; Channel</h2>
<div class=card><h3>All Updates channel <span class="pill {{'a' if on else 'e'}}">{{'ON' if on else 'OFF'}}</span></h3>
<form method=post><input type=hidden name=action value=channel>
<input name=link value="{{link}}" placeholder="https://t.me/yourchannel" autocapitalize=off style="width:100%">
<label style="display:flex;gap:8px;align-items:center;margin:10px 0"><input type=checkbox name=on value=1 style="width:auto" {{'checked' if on}}> Show on the website</label>
<button class=g>Save</button></form></div>
<div class=card><h3>All users &rarr; Reseller</h3><div class=mu>Users now: <b>{{users}}</b> &middot; made reseller by this button: <b>{{bulk}}</b>. Old resellers are never changed back.</div>
<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
<form method=post onsubmit="return confirm('Make ALL users resellers?')"><input type=hidden name=action value=all_up><button class=g>Make all users Reseller</button></form>
<form method=post onsubmit="return confirm('Turn them back into users?')"><input type=hidden name=action value=all_back><button class=r>Turn them back into Users</button></form></div></div>
<div class=card><h3>Pro Reseller prices</h3><div class=mu>Empty = automatic (as before). To make someone PRO, press the PRO button next to the reseller on the Resellers page.</div></div>
{% for p in prods %}<details class=card><summary><b>{{p.name}}</b></summary><form method=post><input type=hidden name=action value=prices>
{% for pl in p.plans %}<div style="margin-top:12px"><b>{{pl.name}}</b><div class=mu>User {{CURRENCY}}{{pl.u|money}} &middot; Reseller {{CURRENCY}}{{pl.price|money}}</div>
<input name="pro_{{pl.id}}" value="{{pl.pro_price if pl.pro_price else ''}}" inputmode=decimal placeholder="Pro Reseller price" style="width:100%"></div>{% endfor %}
<button class=g style="margin-top:12px">Save prices</button></form></details>{% endfor %}{% endblock %}"""

BANNER = """{% if channel_link() %}<a href="{{channel_link()}}" target="_blank" rel="noopener" class=card style="display:flex;align-items:center;gap:12px;padding:12px 16px;margin:12px 0;color:var(--tx);text-decoration:none;border:1px solid var(--ac)">
<span style="font-size:24px">&#128226;</span><span style="flex:1;min-width:0"><b>All Updates Channel</b><br><small class=mu>Get files and new updates</small></span><span class="pill p">Join</span></a>{% endif %}"""


def clean_link(v):
    v = (v or "").strip()
    if v.startswith("@"):
        v = "https://t.me/" + v[1:]
    elif v and not v.lower().startswith(("http://", "https://")):
        v = "https://" + v
    return v if re.match(r"^https?://[^\s\"'<>]+\.[^\s\"'<>]+$", v, re.I) else ""


def init(app, T, q, get_setting, set_setting, admin_required, user_price_of):
    def channel_link():
        return clean_link(get_setting("chan_link", "")) if get_setting("chan_on", "0") == "1" else ""

    app.jinja_env.globals["channel_link"] = channel_link
    T["admin_tools.html"] = PAGE
    for name in ("dashboard.html", "generate.html"):
        T[name] = T[name].replace("{% block c %}", "{% block c %}" + BANNER, 1)

    @app.route("/admin/tools", methods=["GET", "POST"])
    @admin_required
    def admin_tools():
        if request.method == "POST":
            f, a = request.form, request.form.get("action")
            if a == "channel":
                raw = f.get("link", "").strip()[:200]
                link = clean_link(raw)
                on = bool(f.get("on")) and bool(link)
                set_setting("chan_link", link or raw)
                set_setting("chan_on", "1" if on else "0")
                if f.get("on") and not link:
                    flash("Enter a valid channel link first", "err")
                else:
                    flash("Saved - channel is %s" % ("ON" if on else "OFF"), "ok")
            elif a == "all_up":
                q("UPDATE resellers SET role='reseller', bulk_up=1 WHERE role='user' AND deleted=0", commit=True)
                flash("All users are resellers now", "ok")
            elif a == "all_back":
                q("UPDATE resellers SET role='user', bulk_up=0 WHERE bulk_up=1 AND role='reseller'", commit=True)
                flash("They are users again. Old resellers are unchanged.", "ok")
            elif a == "prices":
                bad = 0
                for k, v in f.items():
                    if not re.fullmatch(r"pro_\d+", k):
                        continue
                    try:
                        price = float(v.strip() or 0)
                        if not 0 <= price < 10**7:
                            raise ValueError
                    except ValueError:
                        bad += 1
                        continue
                    q("UPDATE plans SET pro_price=? WHERE id=?", (price, int(k[4:])), commit=True)
                flash("Some prices were not numbers and were skipped" if bad else "Pro prices saved", "err" if bad else "ok")
            return redirect("/admin/tools")
        prods = []
        for p in q("SELECT id,name FROM products ORDER BY name"):
            plans = [dict(x, u=user_price_of(x)) for x in q("SELECT * FROM plans WHERE product_id=? ORDER BY days, id", (p["id"],))]
            if plans:
                prods.append(dict(name=p["name"], plans=plans))
        return render_template("admin_tools.html", link=get_setting("chan_link", ""), on=get_setting("chan_on", "0") == "1",
                               users=q("SELECT COUNT(*) FROM resellers WHERE role='user' AND deleted=0", one=True)[0],
                               bulk=q("SELECT COUNT(*) FROM resellers WHERE bulk_up=1 AND role='reseller' AND deleted=0", one=True)[0],
                               prods=prods, page="tools")
