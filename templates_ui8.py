"""v10: LICENSE API (third API): server link + API token, balance, All Products with Product ID filter, import with % markup."""
from templates_ui7 import TEMPLATES as T, ic, VTABS  # noqa: F401

# ---- admin menu: new item next to VIP Seller Hub
_old = '<a href="/admin/vsh" class="{{\'on\' if page==\'vsh\'}}">VIP Seller Hub</a>'
assert _old in T["abase.html"]
T["abase.html"] = T["abase.html"].replace(
    _old, _old + '<a href="/admin/lic" class="{{\'on\' if page==\'lic\'}}">License API</a>', 1)

# ---- provider label on the admin Products page: Tahir / VIP Seller Hub / License API
_lab_old = "{{'VIP Seller Hub' if pl.prov_src=='vsh' else 'Tahir API'}}"
_lab_new = "{{'VIP Seller Hub' if pl.prov_src=='vsh' else ('License API' if pl.prov_src=='lic' else 'Tahir API')}}"
for _k, _v in list(T.items()):
    if _lab_old in _v:
        T[_k] = _v.replace(_lab_old, _lab_new)
    _lab_old2 = "{{\\'VIP Seller Hub\\' if pl.prov_src==\\'vsh\\' else \\'Tahir API\\'}}"
    if _lab_old2 in T[_k]:
        T[_k] = T[_k].replace(_lab_old2, _lab_new)

LTABS = """<div style="display:flex;gap:8px;flex-wrap:wrap;margin:6px 0 4px">
<a class=btn href="/admin/lic" style="{{'' if page2=='c' else 'background:transparent;border:1px solid var(--bd);box-shadow:none'}}">{{ic('key',16)}}Connection</a>
<a class=btn href="/admin/lic/products" style="{{'' if page2=='p' else 'background:transparent;border:1px solid var(--bd);box-shadow:none'}}">{{ic('box',16)}}All Products</a></div>"""

T["admin_lic.html"] = """{% extends 'abase.html' %}{% block c %}{% set page2='c' %}<h2>{{ic('code',24)}} License API</h2>""" + LTABS + """
<div class=card><h3>{{ic('key',20)}} Connect</h3>
<form method=post style="margin-bottom:12px"><input type=hidden name=action value=toggle><button class="{{'g' if enabled else 'r'}}">{{'Turn License API OFF' if enabled else 'Turn License API ON'}}</button> <span class="pill {{'a' if enabled else 'e'}}">{{'ON' if enabled else 'OFF'}}</span></form>
<p class=mu>Type the <b>Server link</b> and the <b>API token</b>, then press <b>Connect</b>. That is all.</p>
<form method=post><input type=hidden name=action value=save>
<p class=mu>Server link (example: https://licensepanel.shop)</p>
<input name=base value="{{base}}" placeholder="https://your-license-server.com" autocomplete=off autocapitalize=off style="width:100%" required>
<p class=mu style="margin-top:10px">API Token{% if tail %} &mdash; saved (ends with <code>{{tail}}</code>). Leave empty to keep it.{% endif %}</p>
<input name=token type=password autocomplete=off placeholder="Paste your API token" style="width:100%" {{'' if tail else 'required'}}>
<p class=mu style="margin-top:10px">Price multiplier (1 = the prices on that server are already in {{CURRENCY}})</p>
<input name=rate type=number step=any min=0.0001 value="{{rate|money}}" style="width:140px">
<br><button class=g style="margin-top:12px">{{ic('check')}} Connect</button></form></div>
<div class=card><h3>{{ic('wallet',20)}} Status &amp; Balance</h3>
{% if st %}{% if st.ok %}<span class="pill a">Connect successful</span>{% if st.username %} <span class=mu>{{st.username}}</span>{% endif %}
{% if st.has_bal %}<div style="font-size:30px;font-weight:800;color:#34d399;margin:8px 0 2px">{{st.balance|cur}}</div>{% endif %}
{% else %}<span class="pill e">Not connected</span><div class=mu style="margin:8px 0">{{st.msg}}</div>{% endif %}
<div class=mu style="margin-top:6px">Last checked: {{st.ts|dt}}</div>
{% if st.raw %}<details style="margin-top:8px"><summary class=mu style="cursor:pointer">Raw answer (for testing)</summary><pre style="white-space:pre-wrap;word-break:break-all;font-size:12px">{{st.raw}}</pre></details>{% endif %}
{% else %}<div class=mu>Not checked yet. Enter the server link + token and press Connect.</div>{% endif %}
<form method=post style="margin-top:12px"><input type=hidden name=action value=check><button>{{ic('wallet')}} Check Balance</button></form></div>
{% if st and st.ok %}<a class=btn href="/admin/lic/products">{{ic('box',16)}} Open All Products &rarr;</a>{% endif %}
{% endblock %}"""

# All Products page = the VIP page, re-pointed to /admin/lic and extended with the Product ID filter
_v = T["admin_vsh_products.html"]
_p = (_v.replace(VTABS, LTABS).replace("VIP Seller Hub &mdash; All Products", "License API &mdash; All Products")
        .replace("/admin/vsh/products", "/admin/lic/products")
        .replace("Auto Price (VIP Seller Hub)", "Auto Price (License API)")
        .replace("Auto price for VIP Seller Hub is ON", "Auto price for License API is ON")
        .replace("When VIP Seller Hub RAISES", "When the License API RAISES")
        .replace("Check VIP prices now", "Check License API prices now")
        .replace("the price on VIP Seller Hub", "the price on the License API")
        .replace("Import ALL products from VIP Seller Hub?", "Import ALL shown products from the License API?")
        .replace("Raw products.php response (diagnostic)", "Raw /api/v1/products response (diagnostic)"))
_p = _p.replace("{% set page2='p' %}", "{% set page2='p' %}", 1)
_ids = """<div class=card><h3>{{ic('box',20)}} Product IDs</h3>
<p class=mu>Type the Product IDs you want to see and import (example: <code>1, 4</code>). Leave empty = ALL products. Each card below shows its <b>Product ID</b> and every <b>Plan ID</b>.</p>
<form method=post style="display:flex;gap:8px;flex-wrap:wrap;align-items:center"><input type=hidden name=action value=set_ids>
<input name=ids value="{{ids_text}}" placeholder="1, 4  (empty = all)" autocomplete=off style="width:240px"><button class=g>{{ic('check')}} Show these IDs</button></form></div>
"""
_marker = "{% if not cat %}"
assert _marker in _p
_p = _p.replace(_marker, _ids + _marker, 1)
_p = _p.replace("<h3 style=\"margin:0\">{{g.name}}", "<h3 style=\"margin:0\"><span class=\"pill c\">ID {{g.id}}</span> {{g.name}}", 1)
T["admin_lic_products.html"] = _p


# ======================= v10.1: ELITE API + ADMIN LOGIN CHANGE =======================
# ---- menu
_old = '<a href="/admin/lic" class="{{\'on\' if page==\'lic\'}}">License API</a>'
assert _old in T["abase.html"]
T["abase.html"] = T["abase.html"].replace(
    _old, _old + '<a href="/admin/elite" class="{{\'on\' if page==\'elite\'}}">Elite API</a>'
    '<a href="/admin/security" class="{{\'on\' if page==\'security\'}}">Admin Login</a>', 1)

# ---- provider label (3 places) now knows Elite API
_l3 = "{{'VIP Seller Hub' if pl.prov_src=='vsh' else ('License API' if pl.prov_src=='lic' else 'Tahir API')}}"
_l4 = "{{'VIP Seller Hub' if pl.prov_src=='vsh' else ('License API' if pl.prov_src=='lic' else ('Elite API' if pl.prov_src=='elite' else 'Tahir API'))}}"
for _k in list(T):
    if _l3 in T[_k]:
        T[_k] = T[_k].replace(_l3, _l4)

# ---- Products page: key source "Elite API" + hand-typed Elite Plan ID
import re
_pr = T["admin_products.html"]
_a = "{% if pl.prov_pid %}<option value=\"provider\" {{'selected' if pl.mode=='provider'}}>"
assert _a in _pr
_hand = "".join("<option value=\"%s\" {{'selected' if pl.mode=='provider' and pl.prov_src=='%s'}}>%s</option>" % (v, v, l)
                for v, l in (("vsh", "VIP Seller Hub"), ("tahir", "Tahir API"), ("elite", "Elite API")))
_pr = _pr.replace(_a, _hand + "{% if pl.prov_pid and pl.prov_src not in ('elite','vsh','tahir') %}<option value=\"provider\" {{'selected' if pl.mode=='provider'}}>", 1)
_b = "</option>{% endif %}</select></td>"
assert _b in _pr
_pr = _pr.replace(_b, "</option>{% endif %}</select>\n<input name=elite_pid class=epid value=\"{{pl.prov_pid if (pl.prov_src in ('elite','vsh','tahir') and pl.mode=='provider') else ''}}\" placeholder=\"Product ID\" autocomplete=off style=\"width:100%;margin-top:6px;display:none;font-size:12px\"></td>", 1)
# show the Plan ID box only when "Elite API" is chosen
_js = """<script>(function(){var L={vsh:'VIP Product ID',tahir:'Tahir Product ID',elite:'Elite Plan ID'};
function sync(s){var w=s.closest('tr')||s.form,b=w&&w.querySelector('.epid');if(!b)return;b.style.display=L[s.value]?'block':'none';b.placeholder=L[s.value]||''}
document.querySelectorAll('select[name=mode]').forEach(function(s){var b=(s.closest('tr')||s.form).querySelector('.epid'),was=s.value,id=b?b.value:'';sync(s);
s.addEventListener('change',function(){if(b)b.value=s.value===was?id:'';sync(s)})})})();</script>"""
# Add Plan form: same three sources + ID box
_c = "<option value=random>Auto-generate</option></select>"
assert _c in _pr
_pr = _pr.replace(_c, "<option value=random>Auto-generate</option><option value=vsh>VIP Seller Hub</option><option value=tahir>Tahir API</option><option value=elite>Elite API</option></select><input name=elite_pid class=epid autocomplete=off style=\"display:none;width:170px\">", 1)
_k = _pr.rfind("{% endblock %}")
_pr = _pr[:_k] + _js + _pr[_k:]
# bulk save: also watch + send the Elite Plan ID
_pr = _pr.replace("input[name=pro_usd],select[name=mode]')}", "input[name=pro_usd],select[name=mode],input[name=elite_pid]')}", 1)
_pr = _pr.replace("mode:val(tr,'mode')}}", "mode:val(tr,'mode'),elite_pid:val(tr,'elite_pid')}}", 1)
assert "elite_pid:val" in _pr and "input[name=elite_pid]" in _pr
# ---- Add Product: name + any number of plans in ONE form
_card = """<div class=card><h3>{{ic('box',20)}} Add Product</h3><form method=post id=pfull><input type=hidden name=action value=product_full>
<input name=name placeholder="Product name" maxlength=80 required style="width:100%">
<div id=prows></div>
<button type=button class=o id=padd style="margin-top:10px">{{ic('plus')}} Add plan</button>
<button class=g style="margin-top:10px">Save product</button></form>
<template id=ptpl><div class=prow style="border-top:1px solid var(--bd);margin-top:10px;padding-top:10px;display:flex;flex-wrap:wrap;gap:6px">
<input name=p_days type=number min=1 placeholder="Days" required style="width:90px"><select name=p_unit style="width:100px"><option value=days>Days</option><option value=hours>Hours</option></select><button type=button class="r pdel" aria-label="Remove plan">&times;</button>
<input name=p_user_price type=number step=any min=0.01 placeholder="User price (₹)" required style="flex:1;min-width:110px"><input name=p_price type=number step=any min=0.01 placeholder="Reseller price (₹)" required style="flex:1;min-width:110px"><input name=p_pro_usd type=number step=0.01 min=0 placeholder="Pro Reseller price ($)" style="flex:1;min-width:110px">
<select name=p_mode style="width:100%"><option value=stock>Manual keys</option><option value=api>External API</option><option value=random>Auto-generate</option><option value=vsh>VIP Seller Hub</option><option value=tahir>Tahir API</option><option value=elite>Elite API</option></select>
<input name=p_pid autocomplete=off style="display:none;width:100%"></div></template></div>
<script>(function(){var box=document.getElementById('prows'),tpl=document.getElementById('ptpl');if(!box||!tpl)return;
var L={vsh:['VIP Product ID','[A-Za-z0-9_\\-]{1,80}'],tahir:['Tahir Product ID','[0-9]{1,18}'],elite:['Elite Plan ID','[A-Za-z0-9_\\-]{4,80}']};
function add(){var r=tpl.content.firstElementChild.cloneNode(true),m=r.querySelector('[name=p_mode]'),id=r.querySelector('[name=p_pid]');
m.addEventListener('change',function(){var x=L[m.value];id.value='';id.style.display=x?'block':'none';id.required=!!x;if(x){id.placeholder=x[0];id.pattern=x[1]}else id.removeAttribute('pattern')});
r.querySelector('.pdel').addEventListener('click',function(){if(box.children.length>1)r.remove()});box.appendChild(r)}
document.getElementById('padd').addEventListener('click',add);add()})();</script>"""
_pr, _n = re.subn(r"<div class=card><h3>Add Product</h3><form.*?</form></div>", lambda m: _card, _pr, count=1, flags=re.S)
assert _n == 1
T["admin_products.html"] = _pr

ETABS = """<div class=card><h3>{{ic('code',20)}} Elite API</h3>
<form method=post style="margin-bottom:12px"><input type=hidden name=action value=toggle><button class="{{'g' if enabled else 'r'}}">{{'Turn Elite API OFF' if enabled else 'Turn Elite API ON'}}</button> <span class="pill {{'a' if enabled else 'e'}}">{{'ON' if enabled else 'OFF'}}</span></form>"""

T["admin_elite.html"] = """{% extends 'abase.html' %}{% block c %}<h2>{{ic('code',24)}} Elite API</h2>
""" + ETABS + """
<p class=mu>Type the <b>API token</b> (starts with <code>ehx_</code>) and press <b>Connect</b>. The server link is typed only the first time.</p>
<form method=post><input type=hidden name=action value=save>
<p class=mu>Server link (the EliteHaxX website address, example: https://your-elite-site.com)</p>
<input name=base value="{{base}}" placeholder="https://your-elite-site.com" autocomplete=off autocapitalize=off style="width:100%" {{'' if base else 'required'}}>
<p class=mu style="margin-top:10px">API Token{% if tail %} &mdash; saved (ends with <code>{{tail}}</code>). Leave empty to keep it.{% endif %}</p>
<input name=token type=password autocomplete=off placeholder="ehx_..." style="width:100%" {{'' if tail else 'required'}}>
<br><button class=g style="margin-top:12px">{{ic('check')}} Connect</button></form></div>
<div class=card><h3>{{ic('wallet',20)}} Status &amp; Balance</h3>
{% if st %}{% if st.ok %}<span class="pill a">Connect successful</span>{% if st.username %} <span class=mu>{{st.username}}</span>{% endif %}
{% if st.has_bal %}<div style="font-size:30px;font-weight:800;color:#34d399;margin:8px 0 2px">{{'%g'|format(st.balance)}} Coins</div>{% endif %}
{% else %}<span class="pill e">Not connected</span><div class=mu style="margin:8px 0">{{st.msg}}</div>{% endif %}
<div class=mu style="margin-top:6px">Last checked: {{st.ts|dt}}</div>
{% if st.raw %}<details style="margin-top:8px"><summary class=mu style="cursor:pointer">Raw answer (for testing)</summary><pre style="white-space:pre-wrap;word-break:break-all;font-size:12px">{{st.raw}}</pre></details>{% endif %}
{% else %}<div class=mu>Not checked yet. Enter the token and press Connect.</div>{% endif %}
<form method=post style="margin-top:12px"><input type=hidden name=action value=check><button>{{ic('wallet')}} Check Balance</button></form></div>
<div class=card><h3>{{ic('box',20)}} How to use</h3>
<p class=mu>1) Products &rarr; add a product (example <b>Elite Haxs</b>) and its plans as usual.<br>2) In each plan choose Key source = <b>Elite API</b> and type the <b>Elite Plan ID</b> in the small box, then Save.<br>3) Customers / resellers / bots now get a real ELITE key from the Elite API when they buy. Plan IDs are listed below &mdash; tap one to copy it.</p></div>
{% if cat %}<div class=card><div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap"><h3 style="margin:0">Elite products &amp; Plan IDs</h3>
<form method=post style="margin:0"><input type=hidden name=action value=refresh><button class=o>Refresh</button></form></div>
<div class=mu style="margin-top:6px">{{cat.product_count}} product(s) / {{cat.variant_count}} plan(s). Fetched: {{cat.ts|dt}}</div></div>
{% for g in cat.products %}<div class=card><h3 style="margin:0">{{g.name}}</h3><div class=mu>Product ID: <code>{{g.product_id}}</code> (not needed - only the Plan ID is typed)</div>
<div class=tw><table><tr><th>Plan</th><th>Plan ID (tap to copy)</th><th>Price</th><th>Status</th></tr>
{% for p in g.plans %}<tr><td>{{p.name}}</td><td><code style="cursor:pointer;word-break:break-all" onclick="navigator.clipboard&&navigator.clipboard.writeText('{{p.plan_id}}');this.style.color='#34d399'">{{p.plan_id}}</code></td><td>{% if p.price %}{{'%g'|format(p.price)}} Coins{% else %}-{% endif %}</td>
<td>{% if p.available %}<span class="pill a">Active</span>{% else %}<span class="pill e">Off</span>{% endif %}{% if mine.get(p.plan_id) %} <span class="pill c">Used: {{mine[p.plan_id]|join(', ')}}</span>{% endif %}</td></tr>{% else %}<tr><td colspan=4 class=mu>No plans</td></tr>{% endfor %}</table></div></div>
{% endfor %}{% endif %}
{% endblock %}"""

T["admin_security.html"] = """{% extends 'abase.html' %}{% block c %}<h2>{{ic('shield2',24)}} Admin Login</h2>
<div class=card><h3>Change admin username &amp; password</h3>
<p class=mu>Current username: <b>{{cur_user}}</b>. Type the new username and password. A <b>6-digit code</b> is sent to your admin Telegram bot; the change is made only after you type that code here. The new username + password are then sent to the bot automatically.</p>
{% if pend %}
<div class=mu style="margin:10px 0">New username: <b>{{pend_user}}</b> &mdash; waiting for the code from your bot (valid 5 minutes).</div>
<form method=post><input type=hidden name=action value=confirm>
<input name=code inputmode=numeric autocomplete=one-time-code maxlength=6 placeholder="6-digit code" style="width:180px" required>
<button class=g style="margin-left:6px">{{ic('check')}} Confirm change</button></form>
<form method=post style="margin-top:10px"><input type=hidden name=action value=cancel><button class=o>Cancel / start again</button></form>
{% else %}
<form method=post><input type=hidden name=action value=start>
<p class=mu>New username</p><input name=username value="{{cur_user}}" autocomplete=off autocapitalize=off style="width:100%" required>
<p class=mu style="margin-top:10px">New password (6 or more characters)</p><input name=password type=password autocomplete=new-password style="width:100%" required>
<p class=mu style="margin-top:10px">New password again</p><input name=confirm type=password autocomplete=new-password style="width:100%" required>
<br><button class=g style="margin-top:12px">{{ic('bolt')}} Send code to my bot</button></form>
{% endif %}</div>{% endblock %}"""

# ---- Pro USD deposit presentation: never expose INR amounts in Pro-facing UI.
# The submitted hidden amount remains INR for the existing gateway/server-side flow.
_pro_old = r"""{{CURRENCY}}{{a}}{% if r.role=='pro' and pro_fx %}<small style="display:block">${{'%.2f'|format(a/pro_fx)}}</small>{% endif %}"""
_pro_new = r"""{% if r.role=='pro' and pro_fx %}${{'%.2f'|format(a/pro_fx)}}{% else %}{{CURRENCY}}{{a}}{% endif %}"""
assert _pro_old in T["wallet.html"], "Pro wallet amount display template not found"
T["wallet.html"] = T["wallet.html"].replace(_pro_old, _pro_new, 1)

# On the QR page, Pro users see only the USD amount they will receive.
# Normal users/resellers retain the exact existing INR display.
_pay_old = r"""{% if t.provider=='binance' %}{{'%.2f'|format(t.pay_amount)}} USDT <span class=mu style="font-size:15px">= {{CURRENCY}}{{t.amount|money}}</span>{% else %}{{CURRENCY}}{{(t.pay_amount or t.amount)|money}}{% endif %}"""
_pay_new = r"""{% if r.role=='pro' and t.usd %}${{'%.2f'|format(t.usd)}} USD{% elif t.provider=='binance' %}{{'%.2f'|format(t.pay_amount)}} USDT <span class=mu style="font-size:15px">= {{CURRENCY}}{{t.amount|money}}</span>{% else %}{{CURRENCY}}{{(t.pay_amount or t.amount)|money}}{% endif %}"""
assert _pay_old in T["wallet_pay.html"], "Payment page amount heading not found"
T["wallet_pay.html"] = T["wallet_pay.html"].replace(_pay_old, _pay_new, 1)

_scan_old = r"""{% if t.provider=='binance' %}Open <b>Binance</b> app &rarr; Scan, and pay exactly <b>{{'%.2f'|format(t.pay_amount)}} USDT</b>{% else %}Scan and pay exactly <b>{{CURRENCY}}{{(t.pay_amount or t.amount)|money}}</b>{% endif %}{% if t.purpose=='upgrade' %} to become a reseller{% else %} to add it to your wallet{% endif %}."""
_scan_new = r"""{% if r.role=='pro' and t.usd %}Scan the QR to pay the INR amount shown in your UPI app and receive <b>${{'%.2f'|format(t.usd)}} USD</b>{% elif t.provider=='binance' %}Open <b>Binance</b> app &rarr; Scan, and pay exactly <b>{{'%.2f'|format(t.pay_amount)}} USDT</b>{% else %}Scan and pay exactly <b>{{CURRENCY}}{{(t.pay_amount or t.amount)|money}}</b>{% endif %}{% if t.purpose=='upgrade' %} to become a reseller{% else %} to add it to your wallet{% endif %}."""
assert _scan_old in T["wallet_pay.html"], "Payment page scan instruction not found"
T["wallet_pay.html"] = T["wallet_pay.html"].replace(_scan_old, _scan_new, 1)

_success_old = "{{CURRENCY}}{{t.amount|money}} added. New balance: <b id=nb style=\"color:#34d399\">{{r.balance|cur}}</b>"
_success_new = "{% if r.role=='pro' and t.usd %}${{'%.2f'|format(t.usd)}} USD added. New balance: <b id=nb style=\"color:#34d399\">${{'%.2f'|format(r.usd_balance or 0)}}</b>{% else %}{{CURRENCY}}{{t.amount|money}} added. New balance: <b id=nb style=\"color:#34d399\">{{r.balance|cur}}</b>{% endif %}"
assert _success_old in T["wallet_pay.html"], "Payment success amount text not found"
T["wallet_pay.html"] = T["wallet_pay.html"].replace(_success_old, _success_new, 1)

# The active payment template has no gateway-brand heading (e.g. "Paytm QR"); keep it that way.
assert "Paytm QR" not in T["wallet_pay.html"]

TEMPLATES = T
