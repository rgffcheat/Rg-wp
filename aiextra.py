"""Auto out-of-stock, delivery-failed alert, username watermark, extra Admin AI tools."""
import json, re, secrets, threading, time
from urllib.parse import quote
from flask import request, session
import adminai
from adminai import Err, _tool, _prop, S, N, I

A = {}   # app.py's globals, filled by init()


def out_of_stock(src, pid):
    """True when the provider's last catalog no longer offers this plan. No/empty catalog = unknown = False."""
    try:
        cat = json.loads(A["get_setting"]("%s_catalog" % src) or "{}")
        have = {str(x["plan_id"]): x.get("available", True) for p in cat.get("products", []) for x in p.get("plans", [])}
    except (ValueError, KeyError, TypeError, AttributeError):
        return False
    return bool(have) and not have.get(str(pid), False)


def watch():
    while True:
        time.sleep(120)
        for src, load in (("tahir", "load_catalog"), ("vsh", "vsh_load_catalog")):
            try:
                if A["api_enabled"](src):
                    A[load](refresh=True)
            except Exception as e:
                print("[stock] %s %s" % (src, type(e).__name__))


def delivery_failed(user, product, plan, price, why, refunded):
    esc = A["esc"]
    text = ("❌ <b>KEY DELIVERY FAILED</b>\nUser: <b>%s</b>\nProduct: %s - %s\nPrice: %s\nTime: %s\nReason: %s\n%s" % (
        esc(user), esc(product), esc(plan), price, time.strftime("%d %b %Y, %I:%M %p", time.gmtime(time.time() + A["TZ_OFFSET"])),
        esc(str(why)[:200]), "Balance refunded." if refunded else "⚠️ NOT refunded - check this order by hand."))

    def go():
        try:
            if A["tg_admin"]():
                A["bot"].send(A["tg_admin"](), text, what="delivery failed")
        except Exception as e:
            print("[alert] %s" % type(e).__name__)
    threading.Thread(target=go, daemon=True).start()


def catalog_of(src):
    if src not in ("tahir", "vsh"):
        raise Err("Source must be tahir or vsh.")
    try:
        return A["load_catalog" if src == "tahir" else "vsh_load_catalog"](refresh=True)
    except Exception as e:
        raise Err("Provider did not answer: %s" % str(e)[:100])


def t_provider(a):
    s = str(a.get("search") or "").lower()
    return {"products": [{"name": p["name"], "plans": [{"name": x["name"], "cost": x["price"], "available": x.get("available", True)} for x in p["plans"]]}
                         for p in catalog_of(a.get("source"))["products"] if s in p["name"].lower()][:40]}


def p_import(a):
    src, name = a.get("source"), str(a.get("product") or "").strip().lower()
    all_ = catalog_of(src)["products"]
    hit = [p for p in all_ if p["name"].lower() == name] or [p for p in all_ if name and name in p["name"].lower()]
    if len(hit) != 1:
        raise Err("Need exactly one product. Matches: %s" % ", ".join(p["name"] for p in hit[:10]))
    try:
        rp = float(a["reseller_pct"])
        up = float(a["user_pct"]) if a.get("user_pct") is not None else rp
    except (KeyError, TypeError, ValueError):
        raise Err("Ask the owner how much percent profit to add.")
    if not (0 <= rp <= 1000 and 0 <= up <= 1000):
        raise Err("Percent must be 0 to 1000.")
    lines = ["%s: cost %s -> reseller %.2f / user %.2f" % (x["name"], x["price"], x["price"] * (1 + rp / 100), x["price"] * (1 + up / 100)) for x in hit[0]["plans"]]
    return dict(title="📦 Add %s (%s)" % (hit[0]["name"], src), lines=lines, risk="low", params={"src": src, "name": hit[0]["name"], "rp": rp, "up": up})


def e_import(p):
    q, src, added = A["q"], p["src"], 0
    g = next((x for x in catalog_of(src)["products"] if x["name"] == p["name"]), None)
    if not g:
        raise Err("The provider no longer has this product.")
    pr = q("SELECT id FROM products WHERE lower(name)=lower(?) ORDER BY id", (g["name"],), one=True)
    prid = pr["id"] if pr else q("INSERT INTO products(name,src_name,pos) VALUES(?,?,?)", (g["name"], g["name"], A["next_prod_pos"]()), commit=True)
    for x in g["plans"]:
        if x["price"] <= 0 or q("SELECT 1 FROM plans WHERE prov_pid=? AND prov_src=?", (str(x["plan_id"]), src), one=True):
            continue
        meta = json.dumps(dict(balamod=bool(x.get("balamod")), mode=x.get("mode") or "")) if src == "vsh" else ""
        q("INSERT INTO plans(product_id,name,days,hours,price,user_price,cost,mode,prov_pid,prov_src,prov_meta) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
          (prid, x["name"], max(x["days"], 1), x["hours"], round(x["price"] * (1 + p["rp"] / 100), 2), round(x["price"] * (1 + p["up"] / 100), 2),
           x["price"], "provider", str(x["plan_id"]), src, meta), commit=True)
        added += 1
    return "✅ %s: %d plan(s) added (existing ones skipped)." % (g["name"], added), "imported %s from %s" % (g["name"], src)


def p_bot(a):
    u = str(a.get("account") or "").strip()
    r = A["q"]("SELECT * FROM resellers WHERE lower(username)=lower(?) AND deleted=0", (u,), one=True)
    if not r:
        raise Err("No account with this username.")
    name, chat = str(a.get("shop_name") or "").strip(), str(a.get("chat_id") or "").strip()
    if not name or not re.fullmatch(r"\d{5,15}", chat):
        raise Err("Ask the owner for the shop name and the Telegram chat ID (digits).")
    days = max(1, min(365, int(a.get("days") or 30)))
    user = re.sub(r"[^\w.@-]", "", r["username"])[:28] + "_bot"
    return dict(title="🤖 Create bot (free)", risk="high", params={"rid": r["id"], "name": name, "chat": chat, "days": days, "user": user},
                lines=["For %s: %s, %d days, chat ID %s" % (r["username"], name, days, chat)])


def e_bot(p):
    q = A["q"]
    r = q("SELECT * FROM resellers WHERE id=?", (p["rid"],), one=True)
    oid = q("INSERT INTO bot_orders(reseller_id,reseller_name,plan_days,price,status,kind,created) VALUES(?,?,?,0,'paid','new',?)",
            (r["id"], r["username"], p["days"], int(time.time())), commit=True)
    pw = secrets.token_urlsafe(9)
    ok, msg = A["botmake"].create_bot(r, oid, p["name"], p["chat"], p["user"], pw)
    if not ok:
        q("DELETE FROM bot_orders WHERE id=? AND status='paid'", (oid,), commit=True)
        raise Err(msg)
    return "✅ %s\nPanel user: %s\nPassword: %s" % (msg, p["user"], pw), "bot created for %s" % r["username"]


def p_botbk(a):
    return dict(title="🤖 Bot backup", risk="low", params={}, lines=["All reseller bots, sent to your Telegram."])


def e_botbk(p):
    ok, msg = A["botmake"].send_backup_now()
    if not ok:
        raise Err(msg)
    return "✅ " + msg, "bot backup: " + msg


SRC = _prop(S, "Provider", ["tahir", "vsh"])
NEW = [
    _tool("import_products", "Prepare: add a product with all plans from the Tahir or VIP Seller Hub API.",
          {"source": SRC, "product": _prop(S, "Provider product name"), "reseller_pct": _prop(N, "Profit % for reseller price"),
           "user_pct": _prop(N, "Profit % for user price (optional)")}, ["source", "product", "reseller_pct"]),
    _tool("create_bot", "Prepare: create a free Telegram shop bot for an account.",
          {"account": _prop(S, "Username"), "shop_name": _prop(S, "Shop name"), "chat_id": _prop(S, "Owner's Telegram chat ID"), "days": _prop(I, "Days, default 30")},
          ["account", "shop_name", "chat_id"]),
    _tool("send_bot_backup", "Prepare: send the backup of all bots to the owner's Telegram."),
]
adminai.TOOLS += [_tool("provider_products", "Products in the Tahir / VIP Seller Hub API with cost and availability.", {"source": SRC, "search": _prop(S, "Name part")}, ["source"])] + NEW
adminai.ACTION_NAMES |= {t["name"] for t in NEW}
READ = {"provider_products": t_provider}
ACTIONS = {"import_products": (p_import, e_import), "create_bot": (p_bot, e_bot), "send_bot_backup": (p_botbk, e_botbk)}
adminai.GUIDE += "\nYou can ALSO add products from the Tahir / VIP Seller Hub API (import_products), create bots (create_bot) and send bot backups (send_bot_backup)."


def init(app, g):
    A.update(g)
    threading.Thread(target=watch, daemon=True).start()

    @app.after_request
    def watermark(resp):
        rid = session.get("rid")
        if rid and resp.status_code == 200 and resp.mimetype == "text/html" and not resp.direct_passthrough and not request.path.startswith(("/admin", "/b/", "/login")):
            r = A["q"]("SELECT username FROM resellers WHERE id=?", (rid,), one=True)
            if r:
                label = (r["username"] + " #%d" % rid).replace("&", "").replace("<", "")
                svg = ("<svg xmlns='http://www.w3.org/2000/svg' width='220' height='140'><text x='10' y='90' transform='rotate(-25 110 70)' "
                       "font-family='sans-serif' font-size='15' font-weight='700' fill='#888' fill-opacity='.17'>%s</text></svg>") % label
                mark = '<div aria-hidden="true" style="position:fixed;inset:0;pointer-events:none;z-index:899;background:url(&quot;data:image/svg+xml,%s&quot;)"></div>' % quote(svg)
                resp.set_data(resp.get_data(as_text=True).replace("</body>", mark + "</body>", 1))
        return resp
