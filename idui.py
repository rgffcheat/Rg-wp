"""Admin > Products: ID list, 'Change IDs' forms, remembered old IDs, and Shown / Hidden product lists (template patch)."""

_COPY = """onclick="try{navigator.clipboard.writeText(this.dataset.v);if(window.rgToast)rgToast('Copied '+this.dataset.v,'ok')}catch(e){}" """

OVERVIEW = """<div class=card><h3>{{ic('key',20)}} Product ID &amp; Plan ID list</h3>
<p class=mu>Tap a number to copy it. Delete a product and add it again (Tahir / VIP / manual): if the name is the same the panel puts the old IDs back by itself. If it did not, open <b>Change IDs</b> inside that product and type the old IDs back (see the list of old IDs below).</p>
<div class=tw><table><tr><th>Product</th><th>Product ID</th><th>Plans &rarr; Plan ID</th></tr>
{% for x in prods %}<tr><td>{{x.p.name}}{% if x.p.hidden %} <span class="pill e">Hidden</span>{% endif %}</td>
<td><span class="pill c" style="cursor:pointer" data-v="{{x.p.id}}" COPY>{{x.p.id}}</span></td>
<td>{% for e in x.plans %}<span class="pill p" style="cursor:pointer;margin:2px 4px 2px 0;display:inline-block" data-v="{{e.pl.id}}" COPY>{{e.pl.name}} &middot; <b>{{e.pl.id}}</b></span>{% else %}<span class=mu>no plans</span>{% endfor %}</td></tr>
{% else %}<tr><td colspan=3>No products</td></tr>{% endfor %}</table></div>
{% if idmem %}<details style="margin-top:12px" open><summary style="cursor:pointer;font-weight:700">Old IDs of deleted products / plans ({{idmem|length}})</summary>
<p class=mu>The panel remembers these. Add the same product again and type these numbers in <b>Change IDs</b> if they did not come back by themselves. (Names are shown in lower case.)</p>
<div class=tw><table><tr><th>Product</th><th>Old Product ID</th><th>Old Plan IDs</th></tr>
{% for g in idmem %}<tr><td>{{g.name}} {% if g.alive %}<span class="pill a">on site</span>{% else %}<span class="pill e">deleted</span>{% endif %}</td>
<td><span class="pill c" style="cursor:pointer" data-v="{{g.pid}}" COPY>{{g.pid}}</span></td>
<td>{% for p in g.plans %}<span class="pill p" style="cursor:pointer;margin:2px 4px 2px 0;display:inline-block" data-v="{{p.id}}" COPY>{{p.name}} &middot; <b>{{p.id}}</b></span>{% else %}<span class=mu>-</span>{% endfor %}</td></tr>{% endfor %}</table></div></details>{% endif %}
</div>
""".replace("COPY", _COPY)

IDFORMS = """<details style="margin:6px 0 10px"><summary class=mu style="cursor:pointer">Change IDs (Product ID {{x.p.id}})</summary>
<p class=hint>Type the ID you want and press Set ID. Everything that uses it (plans, stock keys, special prices, unlimited passes, sub-reseller prices) moves with it. A number that another product / plan already uses is refused.</p>
<form method=post class=row style="margin-top:8px"><input type=hidden name=action value=set_product_id><input type=hidden name=product_id value="{{x.p.id}}">
<span class=mu style="min-width:150px"><b>Product ID</b></span><input name=new_id type=number min=1 value="{{x.p.id}}" style="width:120px"><button class=g>Set ID</button></form>
{% for e in x.plans %}<form method=post class=row style="margin-top:6px"><input type=hidden name=action value=set_plan_id><input type=hidden name=plan_id value="{{e.pl.id}}">
<span class=mu style="min-width:150px">Plan: {{e.pl.name}}</span><input name=new_id type=number min=1 value="{{e.pl.id}}" style="width:120px"><button class=g>Set ID</button></form>{% endfor %}
</details>
"""


def patch(TEMPLATES):
    t = TEMPLATES.get("admin_products.html", "")
    if not t or "Product ID &amp; Plan ID list" in t:
        return
    # 1) ID overview card on top
    head = "<h2>Products &amp; Plans</h2>"
    if head in t:
        t = t.replace(head, head + "\n" + OVERVIEW, 1)
    # 2) product cards -> two lists: SHOWN and HIDDEN
    a = t.find("{% for x in prods %}<div class=card><div style=\"display:flex;justify-content:space-between;align-items:center\">")
    b = t.find("<form method=post id=bulkf>")
    if a >= 0 and b > a:
        loop = t[a:b]
        end = loop.rfind("{% endfor %}")
        body = loop[len("{% for x in prods %}"):end]
        tail = loop[end + len("{% endfor %}"):]
        body = body.replace("{{x.p.name}} {% if x.p.hidden %}",
                            "{{x.p.name}} <span class=\"pill c\">ID {{x.p.id}}</span> {% if x.p.hidden %}", 1)
        k = "<div class=tw><table class=plans>"
        if k in body:
            body = body.replace(k, IDFORMS + k, 1)
        shown = ("<h2 style=\"margin-top:22px\">{{ic('box',22)}} Shown products ({{ prods|rejectattr('p.hidden')|list|length }})</h2>"
                 "{% for x in prods if not x.p.hidden %}" + body + "{% else %}<div class=card><p class=mu>No shown products.</p></div>{% endfor %}")
        hidden = ("<h2 style=\"margin-top:26px\">{{ic('box',22)}} Hidden products ({{ prods|selectattr('p.hidden')|list|length }})</h2>"
                  "<p class=mu>These are not shown to resellers / users / the bot. Press Unhide to show them again.</p>"
                  "{% for x in prods if x.p.hidden %}" + body + "{% else %}<div class=card><p class=mu>No hidden products.</p></div>{% endfor %}")
        t = t[:a] + shown + hidden + tail + t[b:]
    TEMPLATES["admin_products.html"] = t
