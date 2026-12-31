"""AI Agent Part 3: everything else in the admin panel (delete, orders, payments, admins, backup, panel API).
Actions are sent to the panel's own pages, so the panel's own checks and rules apply."""
import re, time
import db, bot, backup, secure, aitools2
from aitools2 import Ask, real, rows

ACTIONS = """product_delete(product_id) | plan_delete(plan_id) | plan_add(product_id,duration,user_price,reseller_price) | all_products_delete()
category_delete(name) | keys_clear(plan_id) | key_delete(plan_id,text=key) | price_percent(value=percent, product_id optional=all)
product_link(product_id optional=all, text=update group link) | order_replace_key(ref=order no, text=new key, empty=from stock)
user_message(user,text) | custom_price(user,plan_id,value) | custom_price_reset(user) | refund_approve(user) | refund_deduct(user) | api_new_token(user)
bulk_reseller(on) | payment_approve(ref=pay no) | payment_reject(ref) | deposit_approve(ref=deposit id) | deposit_reject(ref)
admin_add(ref=telegram id) | admin_remove(ref) | backup_now() | backup_send() | backup_auto(ref=chat id,value=hours,on)
panel_connect(text=token, ref=url optional) | panel_markup(user_percent,reseller_percent,on=apply to existing) | panel_sync() | currency_rate(ref=currency,value)"""
DELETES = ("product_delete", "plan_delete", "all_products_delete", "category_delete", "keys_clear", "key_delete")
OWNER = ("all_products_delete", "admin_add", "admin_remove", "panel_connect")


def _s(d=""):
    return {"type": "STRING", "description": d}


def _n():
    return {"type": "NUMBER"}


TOOLS = [
    {"name": "admin_action", "description": "Do an admin panel action. Actions and their fields:\n" + ACTIONS, "parameters": {
        "type": "OBJECT", "required": ["action"], "properties": {
            "action": {"type": "STRING", "enum": re.findall(r"(\w+)\(", ACTIONS)}, "product_id": _n(), "plan_id": _n(), "user": _s(), "ref": _s(),
            "text": _s("may be [SECRETn]/[BLOCKn]"), "value": _n(), "on": {"type": "BOOLEAN"}, "name": _s(), "duration": _s(),
            "user_price": _n(), "reseller_price": _n(), "user_percent": _n(), "reseller_percent": _n()}}},
    {"name": "lookup", "description": "Read data: plans (ids, key counts; query=product name), order (query=order/txn/user id), report (sales totals), "
     "pending (waiting payments and deposits), admins.", "parameters": {"type": "OBJECT", "required": ["what"], "properties": {
         "what": {"type": "STRING", "enum": ["plans", "order", "report", "pending", "admins"]}, "query": _s()}}},
]


def read_tool(name, a):
    if name != "lookup":
        return None
    w, q = a.get("what"), str(a.get("query") or "").strip()
    if w == "plans":
        return {"plans": [dict(r) for r in rows(
            "SELECT p.id product_id, p.name product, pl.id plan_id, pl.name duration, pl.price user_price, pl.rprice reseller_price,"
            " (SELECT COUNT(*) FROM keys k WHERE k.plan_id=pl.id AND k.used=0) keys_left FROM plans pl JOIN products p ON p.id=pl.product_id"
            " WHERE p.name LIKE ? ORDER BY p.id, pl.sort LIMIT 100", ("%" + q + "%",))]}
    if w == "order":
        return {"orders": [dict(r) for r in rows(
            "SELECT order_no, user_id, product, plan, price, datetime(created,'unixepoch','+330 minutes') time FROM orders"
            " WHERE order_no=? OR CAST(user_id AS TEXT)=? ORDER BY id DESC LIMIT 10", (q, q))], "payments": db.find_order(q)[:8]}
    if w == "report":
        out, now = {}, int(time.time())
        today = (now + 19800) // 86400 * 86400 - 19800          # midnight IST
        for label, since in (("today", today), ("last_7_days", now - 7 * 86400), ("last_30_days", now - 30 * 86400), ("all_time", 0)):
            r = rows("SELECT COUNT(*) n, ROUND(COALESCE(SUM(price),0),2) s FROM orders WHERE created>=?", (since,))[0]
            out[label] = {"sales": r["n"], "amount": r["s"]}
        out["users"] = rows("SELECT COUNT(*) FROM users")[0][0]
        return out
    if w == "pending":
        return {"payments": [dict(r) for r in rows("SELECT pay_no, user_id, amount, status, txn, title FROM pay_orders WHERE status IN ('pending','review') ORDER BY id DESC LIMIT 20")],
                "deposits": [dict(r) for r in rows("SELECT id, user_id, amount, status, utr FROM deposits WHERE status IN ('pending','review') ORDER BY id DESC LIMIT 20")]}
    return {"owner": secure.owner_id(), "admins": secure.admin_ids()}


def _product(a):
    return aitools2._product(a)


def _plan(a):
    pl = db.plan(int(a.get("plan_id") or 0))
    if not pl:
        raise Ask("Plan not found. Use lookup plans.")
    return pl


def _num(a, k, lo=0, hi=1000000):
    try:
        v = float(a.get(k))
    except (TypeError, ValueError):
        raise Ask("Missing number: " + k)
    if not lo <= v <= hi:
        raise Ask("%s must be between %g and %g." % (k, lo, hi))
    return v


def prepare(a, vault, owner_ok, one_user, who):
    """-> (preview, {path, form, delete})"""
    act = a.get("action")
    if act in OWNER and not owner_ok:
        raise Ask("Only the owner can do this.")
    text, ref = real(a.get("text"), vault).strip(), real(a.get("ref"), vault).strip()

    def done(title, path, **form):
        head = ("🗑️ DELETE - " if act in DELETES else "⚙️ ") + title
        if act in DELETES:
            head += "\n(a backup is made first)"
        return head, {"path": path, "form": form, "delete": act in DELETES}

    if act == "product_delete":
        p = _product(a)
        return done("Product: %s (#%d) with all its plans and unsold keys" % (p["name"], p["id"]), "/products/%d" % p["id"], a="del")
    if act == "all_products_delete":
        return done("ALL %d PRODUCTS, plans and unsold keys" % len(db.products(False)), "/products/bulk", a="delall", confirm="DELETE")
    if act == "plan_delete":
        pl = _plan(a)
        return done("Plan: %s / %s with its unsold keys" % (pl["pname"], pl["name"]), "/products/%d" % pl["product_id"], a="delplan", plan_id=pl["id"])
    if act == "plan_add":
        p, up = _product(a), _num(a, "user_price", 0.01)
        m = re.fullmatch(r"\s*(\d+)\s*(hours?|days?)\s*", str(a.get("duration")), re.I)
        if not m:
            raise Ask("Duration like '3 days' or '5 hours'.")
        rp = _num(a, "reseller_price", 0.01) if a.get("reseller_price") else up
        return done("New plan in %s: %s | User ₹%g | Reseller ₹%g" % (p["name"], a["duration"], up, rp), "/products/%d" % p["id"],
                    a="addplans", dur=m.group(1), unit="hours" if m.group(2).lower().startswith("h") else "days", uprice=up, rprice=rp)
    if act == "category_delete":
        c = aitools2._cat(a.get("name"))
        if not c:
            raise Ask("Category not found.")
        return done("Category: %s (its products are kept)" % c["name"], "/categories", a="del", cid=c["id"])
    if act in ("keys_clear", "key_delete"):
        pl = _plan(a)
        label = "%s / %s" % (pl["pname"], pl["name"])
        if act == "keys_clear":
            n = rows("SELECT COUNT(*) FROM keys WHERE plan_id=? AND used=0", (pl["id"],))[0][0]
            return done("ALL %d unsold keys of %s" % (n, label), "/plans/%d" % pl["id"], a="clear")
        k = rows("SELECT id FROM keys WHERE plan_id=? AND code=? AND used=0", (pl["id"], text))
        if not k:
            raise Ask("That unsold key was not found in this plan.")
        return done("One key of " + label, "/plans/%d" % pl["id"], a="delkey", kid=k[0]["id"])
    if act in ("price_percent", "product_link"):
        p = _product(a) if a.get("product_id") else None
        name = p["name"] if p else "ALL products"
        extra = {"pid": p["id"]} if p else {}
        if act == "price_percent":
            v = _num(a, "value", -90, 1000)
            return done("All prices of %s: %+g%%" % (name, v), "/products/bulk", a="pct_sel" if p else "pct_all", pct=v, **extra)
        if not text:
            raise Ask("Which link?")
        return done("Update group link of %s: %s" % (name, text), "/products/bulk", a="link_sel" if p else "link_all", ulink=text, **extra)
    if act == "order_replace_key":
        o = rows("SELECT * FROM orders WHERE order_no=?", (ref,))
        if not o:
            raise Ask("Order not found.")
        return done("Replace key of order %s (%s, user %s). New key: %s" % (ref, o[0]["product"], o[0]["user_id"], text or "from stock"),
                    "/orders/%s/key" % ref, code=text)
    if act in ("user_message", "custom_price", "custom_price_reset", "refund_approve", "refund_deduct", "api_new_token"):
        u = one_user(a.get("user"))
        path = "/users/%d" % u["id"]
        if act == "user_message":
            if not text:
                raise Ask("What message?")
            return done("Message to %s:\n%s" % (who(u), text), path, a="msg", text=text)
        if act == "custom_price":
            pl, v = _plan(a), _num(a, "value", 0.01)
            return done("Special price for %s: %s / %s = ₹%g" % (who(u), pl["pname"], pl["name"], v), path, a="prices", **{"cp_%d" % pl["id"]: v})
        code = {"custom_price_reset": "prices_reset", "refund_approve": "rok", "refund_deduct": "rno", "api_new_token": "rgapi_regen"}[act]
        return done("%s for %s" % (act.replace("_", " "), who(u)), path, a=code)
    if act == "bulk_reseller":
        on = a.get("on") is True
        return done("Make ALL users reseller" if on else "Undo one-click reseller", "/users/bulk-role", on="1" if on else "0")
    if act in ("payment_approve", "payment_reject"):
        p = db.pay_get(ref)
        if not p:
            raise Ask("Payment not found. Use lookup pending.")
        ok = act.endswith("approve")
        return done("%s payment %s: ₹%g, user %s, %s" % ("APPROVE and deliver" if ok else "REJECT", ref, p["amount"], p["user_id"], p["status"]),
                    "/payments/" + p["pay_no"], a="ok" if ok else "no")
    if act in ("deposit_approve", "deposit_reject"):
        d = db.dep_get(int(ref)) if ref.isdigit() else None
        if not d:
            raise Ask("Deposit not found. Use lookup pending.")
        ok = act.endswith("approve")
        return done("%s deposit #%s: ₹%g, user %s" % ("APPROVE" if ok else "REJECT", ref, d["amount"], d["user_id"]), "/deposits/" + ref, a="ok" if ok else "no")
    if act in ("admin_add", "admin_remove"):
        if not ref.isdigit():
            raise Ask("Give the numeric Telegram ID.")
        return done("%s admin %s" % ("ADD" if act == "admin_add" else "REMOVE", ref), "/admins/" + act[6:], uid=ref)
    if act in ("backup_now", "backup_send"):
        return done("Backup " + ("now" if act == "backup_now" else "and send to the saved chat"), "/backup", a=act[7:])
    if act == "backup_auto":
        on, h = a.get("on") is not False, _num(a, "value", 0.25, 720)
        chat = ref or str(backup.auto_info()["chat"])
        return done("Auto backup %s: every %g hour(s) to %s" % ("ON" if on else "OFF", h, chat), "/backup", a="auto", chat=chat, hours=h, on="1" if on else "0")
    if act == "panel_connect":
        url = ref or db.get("panel_url")
        token = text or db.get("panel_token")
        if not token:
            raise Ask("Type the panel API token.")
        return done("Connect Panel API\n• URL: %s\n• Token: %s" % (url, aitools2._mask(token)), "/panel/connect", panel_url=url, panel_token=token)
    if act == "panel_markup":
        u, r = _num(a, "user_percent", 0, 10000), _num(a, "reseller_percent", 0, 10000)
        ap = a.get("on") is True
        return done("Panel prices: User +%g%%, Reseller +%g%%%s" % (u, r, " and apply to ALL (overwrites hand prices)" if ap else ""),
                    "/panel/markup", mk_user=u, mk_reseller=r, a="apply" if ap else "save")
    if act == "panel_sync":
        return done("Sync panel prices now", "/panel/sync")
    if act == "currency_rate":
        cur = ref.upper()
        if cur not in db.RATES:
            raise Ask("Currencies: " + ", ".join(db.RATES))
        v = _num(a, "value", 0.000001)
        return done("Rate: 1 INR = %g %s" % (v, cur), "/settings", **{"rate_" + cur: "%g" % v})
    raise Ask("Unknown action.")


def safety_backup():
    """saved on the server AND (if possible) sent to the owner, before anything is deleted"""
    path = "%s.before_ai_delete_%s.gz" % (db.DB_PATH, time.strftime("%Y%m%d_%H%M%S_") + str(time.time_ns())[-9:])
    with open(path, "wb") as f:
        f.write(backup.snapshot())
    bot.safe(backup.send_backup, bot.send_doc_to, bot.ADMIN_ID)


def run(app, uid, args):
    if args["delete"]:
        safety_backup()              # if this fails, nothing is deleted
    c = app.test_client()
    base = "https://localhost"
    with c.session_transaction(base_url=base) as s:
        s["ok"], s["csrf"] = True, "ai-internal"
        if uid:
            s["uid"] = uid
    r = c.post(args["path"], data=dict(args["form"], csrf="ai-internal"), base_url=base)
    if r.status_code >= 400 or "/login" in r.headers.get("Location", ""):
        raise Ask("The panel refused (HTTP %s)." % r.status_code)
    with c.session_transaction(base_url=base) as s:
        msgs = [m for _, m in s.get("_flashes", [])]
    return " ".join(msgs) or "Done."
