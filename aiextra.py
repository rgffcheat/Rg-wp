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
        for src, load in (("tahir", "load_catalog"), ("vsh", "vsh_load_catalog"), ("lic", "lic_load_catalog"), ("elite", "elite_load_catalog")):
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
    if src not in ("tahir", "vsh", "lic"):
        raise Err("Source must be tahir, vsh or lic.")
    try:
        return A[{"tahir": "load_catalog", "vsh": "vsh_load_catalog", "lic": "lic_load_catalog"}[src]](refresh=True)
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


# ---------------------------------------------------------------- rebuild_products: delete ALL products and add the same ones again
def _srcs():
    return ("tahir", "vsh", "lic")


def _cols(c, t):
    return [r[1] for r in c.execute("PRAGMA table_info(%s)" % t)]


def _snapshot(c, only=None):
    prods = [dict(r) for r in c.execute("SELECT * FROM products ORDER BY id")]
    if only is not None:
        prods = [x for x in prods if x["id"] in only]
    ids = {x["id"] for x in prods}
    plans = [dict(r) for r in c.execute("SELECT * FROM plans ORDER BY id") if r["product_id"] in ids]
    return {"products": prods, "plans": plans}


def _pct(v, name):
    if v is None or v == "":
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise Err("%s must be a number." % name)
    if not (0 <= v <= 1000):
        raise Err("%s must be 0 to 1000." % name)
    return v


def _compute(snap, a, fresh=True):
    """New plan rows: SAME id / name / order / days / mode; cost comes from the provider's catalog; prices by the owner's percent
    (no percent given = the prices stay exactly as they are). Nothing new from the provider is added."""
    base_r, base_u = _pct(a.get("reseller_pct"), "reseller_pct"), _pct(a.get("user_pct"), "user_pct")
    if base_r is not None and base_u is None:
        base_u = base_r
    pct = {}
    for s_ in _srcs():
        r_, u_ = _pct(a.get(s_ + "_reseller_pct"), s_ + "_reseller_pct"), _pct(a.get(s_ + "_user_pct"), s_ + "_user_pct")
        if r_ is not None and u_ is None:
            u_ = r_
        pct[s_] = (base_r if r_ is None else r_, base_u if u_ is None else u_)
    need = {(x["prov_src"] or "").lower() for x in snap["plans"] if x["mode"] == "provider" and (x["prov_src"] or "").lower() in _srcs()}
    cats = {}
    for s_ in need:
        cats[s_] = {str(x["plan_id"]): x for p in catalog_of(s_)["products"] for x in p["plans"]}
    out, stat = [], dict(found=0, missing=[], changed=0, below=0, sample=[])
    name_of = {p["id"]: p["name"] for p in snap["products"]}
    for pl in snap["plans"]:
        row, src = dict(pl), (pl["prov_src"] or "").lower()
        if pl["mode"] == "provider" and src in cats:
            it = cats[src].get(str(pl["prov_pid"]))
            if it and float(it["price"]) > 0:
                stat["found"] += 1
                row["cost"] = float(it["price"])
                rp, up = pct[src]
                if rp is not None:
                    row["price"], row["user_price"] = round(row["cost"] * (1 + rp / 100), 2), round(row["cost"] * (1 + up / 100), 2)
                if (row["price"], row["user_price"], row["cost"]) != (pl["price"], pl["user_price"], pl["cost"]):
                    stat["changed"] += 1
                    if len(stat["sample"]) < 4:
                        stat["sample"].append("%s - %s: cost %s -> %s, price %s -> %s" % (name_of.get(pl["product_id"], "?"), pl["name"], pl["cost"], row["cost"], pl["price"], row["price"]))
            else:
                stat["missing"].append("%s - %s" % (name_of.get(pl["product_id"], "?"), pl["name"]))
        if row.get("cost") and row["price"] < row["cost"]:
            stat["below"] += 1
        out.append(row)
    return out, stat, pct


def _replace(snap, plans):
    """ONE transaction: delete the products + plans, put them back with the SAME ids. Stock keys, special prices, history stay untouched."""
    c = A["db"]()
    try:
        c.execute("PRAGMA foreign_keys=OFF")           # no cascade: stock keys and special prices are not touched
        ids = [x["id"] for x in snap["products"]]
        m = ",".join("?" * len(ids)) or "0"
        c.execute("DELETE FROM plans WHERE product_id IN (%s)" % m, ids)
        c.execute("DELETE FROM products WHERE id IN (%s)" % m, ids)
        for t, rows in (("products", snap["products"]), ("plans", plans)):
            cols = _cols(c, t)
            for row in rows:
                ks = [k for k in row if k in cols]
                c.execute("INSERT INTO %s(%s) VALUES(%s)" % (t, ",".join(ks), ",".join("?" * len(ks))), [row[k] for k in ks])
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def _only(a, c):
    s = str(a.get("product") or "").strip().lower()
    if not s or s in ("all", "everything", "sab", "সব"):
        return None, "ALL products"
    ids = {r["id"] for r in c.execute("SELECT id, name FROM products") if s in r["name"].lower()}
    if not ids:
        raise Err("No product matches '%s'." % s)
    return ids, "%d product(s) matching '%s'" % (len(ids), s)


def p_rebuild(a):
    c = A["db"]()
    try:
        only, label = _only(a, c)
        snap = _snapshot(c, only)
    finally:
        c.close()
    if not snap["products"]:
        raise Err("There are no products.")
    plans, st, pct = _compute(snap, a)
    lines = ["Scope: %s (%d products, %d plans)" % (label, len(snap["products"]), len(snap["plans"])),
             "Deleted and added again with the SAME names, the SAME order (line by line), hidden/visible, icons and the SAME ids.",
             "Only these products come back - nothing new is added from the API.",
             "Provider cost refreshed from the API for %d plan(s); %d plan(s) change." % (st["found"], st["changed"])]
    if any(v[0] is not None for v in pct.values()):
        lines.append("Prices by your percent: " + "; ".join("%s reseller +%s%% / user +%s%%" % (k, v[0], v[1]) for k, v in pct.items() if v[0] is not None))
    else:
        lines.append("No percent given: every price stays exactly as it is now.")
    if st["missing"]:
        lines.append("Not found in the API now (kept as they are): %d - %s" % (len(st["missing"]), "; ".join(st["missing"][:4])))
    if st["below"]:
        lines.append("⚠️ %d plan(s) would be priced BELOW provider cost." % st["below"])
    lines += st["sample"][:3]
    lines.append("Stock keys, special prices and key history are not touched. You can undo this afterwards.")
    return dict(title="♻️ Delete + add products again", lines=lines, risk="high", params={k: a[k] for k in a if k in (
        "product", "reseller_pct", "user_pct", "tahir_reseller_pct", "tahir_user_pct", "vsh_reseller_pct", "vsh_user_pct") and a[k] not in (None, "")})


def e_rebuild(p):
    c = A["db"]()
    try:
        only, label = _only(p, c)
        snap = _snapshot(c, only)
    finally:
        c.close()
    if not snap["products"]:
        raise Err("There are no products.")
    plans, st, _ = _compute(snap, p)                      # provider is asked BEFORE anything is deleted
    q = A["q"]
    q("CREATE TABLE IF NOT EXISTS rebuild_snap(id INTEGER PRIMARY KEY, ts INTEGER, data TEXT)", commit=True)
    sid = q("INSERT INTO rebuild_snap(ts,data) VALUES(?,?)", (int(time.time()), json.dumps(snap)), commit=True)
    q("DELETE FROM rebuild_snap WHERE id<=?", (sid - 3,), commit=True)
    _replace(snap, plans)
    if adminai.SET_UNDO:
        adminai.SET_UNDO({"k": "rebuild", "snap": sid})
    try:
        A["adminplus"].loss_check()
    except Exception:
        pass
    msg = "✅ %d products and %d plans deleted and added again, same ids and order. Cost refreshed for %d plan(s), %d changed." % (
        len(snap["products"]), len(snap["plans"]), st["found"], st["changed"])
    if st["missing"]:
        msg += " Not in the API now (kept): %d." % len(st["missing"])
    return msg, "rebuilt %d products" % len(snap["products"])


def undo_rebuild(sid):
    row = A["q"]("SELECT data FROM rebuild_snap WHERE id=?", (sid,), one=True)
    if not row:
        raise Err("The old copy is no longer stored.")
    snap = json.loads(row["data"])
    _replace(snap, snap["plans"])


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


SRC = _prop(S, "Provider", ["tahir", "vsh", "lic"])
NEW = [
    _tool("import_products", "Prepare: add a product with all plans from the Tahir or VIP Seller Hub API.",
          {"source": SRC, "product": _prop(S, "Provider product name"), "reseller_pct": _prop(N, "Profit % for reseller price"),
           "user_pct": _prop(N, "Profit % for user price (optional)")}, ["source", "product", "reseller_pct"]),
    _tool("create_bot", "Prepare: create a free Telegram shop bot for an account.",
          {"account": _prop(S, "Username"), "shop_name": _prop(S, "Shop name"), "chat_id": _prop(S, "Owner's Telegram chat ID"), "days": _prop(I, "Days, default 30")},
          ["account", "shop_name", "chat_id"]),
    _tool("rebuild_products", "Prepare: DELETE all products (or the ones matching 'product') and ADD THE SAME ones again from the Tahir / VIP Seller Hub API data: same names, same line-by-line order, same ids, hidden/visible and icons kept. Cost is refreshed from the API. Nothing else is added. Prices follow the percent the owner says (profit over provider cost); no percent = prices stay as they are.",
          {"product": _prop(S, "Optional: only products whose name contains this; empty = all"), "reseller_pct": _prop(N, "Profit % for reseller price, all providers"),
           "user_pct": _prop(N, "Profit % for user price (empty = same as reseller_pct)"),
           "tahir_reseller_pct": _prop(N, "Only for Tahir plans (optional)"), "tahir_user_pct": _prop(N, "Only for Tahir plans (optional)"),
           "vsh_reseller_pct": _prop(N, "Only for VIP Seller Hub plans (optional)"), "vsh_user_pct": _prop(N, "Only for VIP Seller Hub plans (optional)")}),
    _tool("send_bot_backup", "Prepare: send the backup of all bots to the owner's Telegram."),
]
adminai.TOOLS += [_tool("provider_products", "Products in the Tahir / VIP Seller Hub API with cost and availability.", {"source": SRC, "search": _prop(S, "Name part")}, ["source"])] + NEW
adminai.ACTION_NAMES |= {t["name"] for t in NEW}
READ = {"provider_products": t_provider}
ACTIONS = {"rebuild_products": (p_rebuild, e_rebuild), "import_products": (p_import, e_import), "create_bot": (p_bot, e_bot), "send_bot_backup": (p_botbk, e_botbk)}
adminai.GUIDE += "\nYou can ALSO add products from the Tahir / VIP Seller Hub API (import_products), create bots (create_bot) and send bot backups (send_bot_backup).\nREBUILD: when the owner says 'delete all products and add them again / same to same / jerokom chilo' use rebuild_products ONCE (never delete_product many times). It brings back exactly the products that existed, same names and order, from the Tahir / VIP API data. Percent: pass reseller_pct / user_pct ONLY with the numbers the owner said (tahir_* / vsh_* if he gives different ones per API). If he gave no percent, call it without percent (prices stay) and say so. Never add other products. After the tool say in one line what you prepared and that he must tap Confirm."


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
