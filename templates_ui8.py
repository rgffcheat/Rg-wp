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
TEMPLATES = T
