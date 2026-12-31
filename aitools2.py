"""AI Agent Part 2: payment connect, settings, keys, stock, products, categories, coupons, broadcast.
Passwords, tokens, key lists and broadcast text are cut out of the message BEFORE it goes to Gemini."""
import re, time
import db, bot, paysys


class Ask(Exception):
    pass


# ------------------------------------------------------------------ secrets / blocks stay on this server
_HEAD = re.compile(r"\bkeys?\b|কী|চাবি|की\b|broadcast|ব্রডকাস্ট|ब्रॉडकास्ट|message|মেসেজ|notice|নোটিশ", re.I)
_PWCTX = re.compile(r"gmail|password|passwo|fampay|জিমেল|পাসওয়ার্ড|जीमेल|पासवर्ड|@", re.I)
_TKCTX = re.compile(r"token|টোকেন|टोकन", re.I)
_RUN = re.compile(r"(?<![A-Za-z0-9@.])[A-Za-z]{4}(?:[ \t]+[A-Za-z]{4}(?![A-Za-z0-9@.]))+")
_WORDS = {"pass", "code", "word", "this", "that", "with", "diye", "dibo", "koro", "karo", "name", "shop", "amar", "mera", "hoye", "gelo", "dilm", "nilo"}


def redact(text, vault):
    """-> text with [SECRETn] / [BLOCKn]; vault keeps the real values (never sent to the AI)"""
    text = str(text or "")

    def keep(kind, value):
        tag = "[%s%d]" % (kind, len(vault) + 1)
        vault[tag] = value
        return tag
    first, _, rest = text.partition("\n")
    if rest.strip() and _HEAD.search(first):
        return first + "\n" + keep("BLOCK", rest.strip("\n"))
    if _PWCTX.search(text) or _RUN.fullmatch(text.strip()) or re.fullmatch(r"[a-z]{16}", text.strip()):
        def spaced(m):
            w = m.group(0).split()
            a, b = 0, len(w)
            while b - a > 4 and w[a].lower() in _WORDS:
                a += 1
            while b - a > 4 and w[b - 1].lower() in _WORDS:
                b -= 1
            if b - a != 4:
                return m.group(0)
            return " ".join(w[:a] + [keep("SECRET", "".join(w[a:b]))] + w[b:])
        text = _RUN.sub(spaced, text)
        text = re.sub(r"(?<![\w@./])(?=[a-z0-9]*[a-z])[a-z0-9]{16}(?![\w@.])", lambda m: keep("SECRET", m.group(0)), text)
    if _TKCTX.search(text):
        text = re.sub(r"(?<![\w/=.\-])(?=[\w\-]*\d)(?=[\w\-]*[A-Za-z])[\w\-]{20,}", lambda m: keep("SECRET", m.group(0)), text)
    return text


def real(v, vault):
    v = str(v or "").strip()
    if re.fullmatch(r"\[?(SECRET|BLOCK)\d+\]?", v):
        tag = "[%s]" % v.strip("[]")
        if tag not in vault:
            raise Ask("Please type that value again.")
        return vault[tag]
    return v


# ------------------------------------------------------------------ tool list
def _s(d=""):
    return {"type": "STRING", "description": d}


def _n(d=""):
    return {"type": "NUMBER", "description": d}


def _b(d=""):
    return {"type": "BOOLEAN", "description": d}


def _tool(name, desc, props=None, req=()):
    d = {"name": name, "description": desc}
    if props:
        d["parameters"] = {"type": "OBJECT", "properties": props, "required": list(req)}
    return d


ONOFF = ("maint", "rs_on", "rs_credit", "deep_bold", "pay_upi_on", "pay_binance_on", "verify_on", "support_tg_on", "support_wa_on")
NUMS = {"min_dep": (1, 1000000), "max_dep": (1, 1000000), "low_stock": (0, 100000), "pay_expire": (1, 60), "rs_price": (1, 1000000),
        "ref_reward": (0, 100000), "ref_percent": (0, 100)}
TEXTS = ("shop_name", "maint_text", "support_tg", "support_wa", "tutorial_url", "update_url", "rs_btn_text", "rs_group_url",
         "btn_color", "rs_btn_color", "binance_text", "pay_other_text", "cat_title")
SETTABLE = ONOFF + tuple(NUMS) + TEXTS

TOOLS = [
    _tool("get_settings", "Current shop settings and payment status."),
    _tool("change_settings", "Change shop settings. ON/OFF values are '1'/'0'. Keys: maint (maintenance), rs_* (Update to Reseller), "
          "verify_on (phone check), ref_reward (rupees per invite), ref_percent (commission), min_dep, max_dep, btn_color (auto/blue/green/red/plain).",
          {"changes": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {"key": {"type": "STRING", "enum": list(SETTABLE)}, "value": _s()},
                                                   "required": ["key", "value"]}}}, ["changes"]),
    _tool("connect_payment", "Set up / switch the automatic payment system. fampay = Gmail + 16-letter app password + UPI ID + shop name. "
          "paytm = Merchant ID + UPI ID + shop name. gateway = own gateway URL + token. Pass [SECRETn] placeholders unchanged.",
          {"system": {"type": "STRING", "enum": ["fampay", "paytm", "gateway", "off"]}, "gmail": _s(), "app_password": _s(), "upi_id": _s(),
           "shop_name": _s(), "merchant_id": _s(), "gateway_url": _s(), "gateway_token": _s(), "gateway_type": _s("paytm or fampay"),
           "expire_minutes": _n()}, ["system"]),
    _tool("add_keys", "Add the keys of the [BLOCKn] in the admin's message to one plan.", {"product_id": _n(), "duration": _s(), "block": _s()}, ["product_id", "duration", "block"]),
    _tool("set_stock", "Mark plans In stock / Out of Stock.", {"product_id": _n(), "duration": _s("empty = all plans"), "in_stock": _b()}, ["product_id", "in_stock"]),
    _tool("update_product", "Show/hide, rename or move a product to a category.",
          {"product_id": _n(), "new_name": _s(), "visible": _b(), "category": _s("category name, 'none' to remove")}, ["product_id"]),
    _tool("list_categories", "Categories of the shop."),
    _tool("add_category", "Create a category.", {"name": _s(), "emoji": _s()}, ["name"]),
    _tool("update_category", "Rename or show/hide a category.", {"name": _s(), "new_name": _s(), "visible": _b()}, ["name"]),
    _tool("list_coupons", "All coupons."),
    _tool("create_coupon", "Create a coupon.", {"code": _s(), "kind": {"type": "STRING", "enum": ["percent", "flat"]}, "value": _n(),
                                               "max_uses": _n("0 = unlimited"), "days": _n("0 = no expiry")}, ["code", "kind", "value"]),
    _tool("coupon_action", "Turn a coupon on/off or delete it.", {"code": _s(), "action": {"type": "STRING", "enum": ["on", "off", "delete"]}}, ["code", "action"]),
    _tool("broadcast", "Send a message to all verified users, or only to the owner as a test. Exact text is in [BLOCKn] if given.",
          {"to": {"type": "STRING", "enum": ["all", "me"]}, "text": _s("the message or [BLOCKn]")}, ["to", "text"]),
]


def rows(sql, args=()):
    with db.conn() as c:
        return c.execute(sql, args).fetchall()


def read_tool(name, a):
    if name == "get_settings":
        return {"settings": {k: db.get(k) for k in SETTABLE},
                "payment": {"on": db.get("ps_active") or "off", "connected": db.get("ps_connected") == "1", "error": paysys.status_line()[1]}}
    if name == "list_categories":
        return {"categories": [{"name": c["name"], "visible": bool(c["active"]), "products": c["nprod"]} for c in db.cats(False)]}
    if name == "list_coupons":
        return {"coupons": [{"code": r["code"], "kind": r["kind"], "value": r["value"], "used": r["used"], "max_uses": r["max_uses"],
                             "on": bool(r["active"])} for r in rows("SELECT * FROM coupons ORDER BY created DESC LIMIT 50")]}
    return None


# ------------------------------------------------------------------ previews
def _product(a):
    p = db.product(int(a.get("product_id") or 0))
    if not p:
        raise Ask("Product not found. Use list_products.")
    return p


def _plans(p, duration, same_plan):
    pls = db.plans_of(p["id"], False)
    hit = [x for x in pls if not duration or same_plan(duration, x["name"])]
    if not hit or (duration and len(hit) != 1):
        raise Ask("Cannot match plan '%s'. Plans: %s" % (duration, ", ".join(x["name"] for x in pls)))
    return hit


def _cat(name):
    r = rows("SELECT * FROM categories WHERE name=? COLLATE NOCASE", (str(name or "").strip(),))
    return r[0] if r else None


def _mask(v):
    return v[:2] + "•" * 6 + v[-2:] if len(v) > 5 else "••••"


def _code(a):
    return "".join(ch for ch in str(a.get("code") or "").upper() if ch.isalnum())[:32]


PAY_FIELDS = {"fampay": [("gmail", "ps_fp_gmail", "Gmail"), ("app_password", "ps_fp_pw", "App password"), ("upi_id", "ps_fp_upi", "UPI ID"), ("shop_name", "ps_fp_shop", "Shop name")],
              "paytm": [("merchant_id", "ps_pt_mid", "Merchant ID"), ("upi_id", "ps_pt_upi", "UPI ID"), ("shop_name", "ps_pt_shop", "Shop name")],
              "gateway": [("gateway_url", "ps_gw_url", "Gateway URL"), ("gateway_token", "ps_gw_token", "Token"), ("gateway_type", "ps_gw_type", "Gateway")],
              "off": []}


def prepare(name, a, vault, said, earlier, same_plan):
    """said = everything the admin typed; earlier = actions already in this preview. -> (text, args)"""
    if name == "change_settings":
        new, lines = {}, ["⚙️ SETTINGS change"]
        for ch in a.get("changes") or []:
            k, v = ch.get("key"), real(ch.get("value"), vault)
            if k not in SETTABLE:
                raise Ask("Setting %s cannot be changed by AI." % k)
            if k in ONOFF and v not in ("0", "1"):
                raise Ask("%s must be 1 or 0." % k)
            if k in NUMS:
                try:
                    n = float(v)
                except ValueError:
                    raise Ask("%s must be a number." % k)
                lo, hi = NUMS[k]
                if not lo <= n <= hi or (k != "ref_percent" and n != int(n)):
                    raise Ask("%s must be a whole number %s-%s." % (k, lo, hi))
                v = "%g" % n if k == "ref_percent" else str(int(n))
            if k.endswith("btn_color") and v not in ("auto", "blue", "green", "red", "plain"):
                raise Ask("Colour: auto, blue, green, red or plain.")
            if k == "shop_name" and not v:
                raise Ask("Name cannot be empty.")
            new[k] = v[:1000]
            lines.append("• %s: %s → %s" % (k, db.get(k) or "(empty)", new[k] or "(empty)"))
        if not new:
            raise Ask("What should be changed?")
        if float(new.get("min_dep", db.get("min_dep") or 1)) > float(new.get("max_dep", db.get("max_dep") or 10000)):
            raise Ask("Minimum deposit is bigger than maximum deposit.")
        return "\n".join(lines), {"new": new}
    if name == "connect_payment":
        kind = a.get("system")
        if kind not in PAY_FIELDS:
            raise Ask("Which system: FamPay, Paytm or Gateway?")
        new, lines = {"ps_active": "" if kind == "off" else kind}, ["💳 PAYMENT system: " + kind.upper()]
        for arg, key, label in PAY_FIELDS[kind]:
            v = real(a.get(arg), vault)
            if key == "ps_fp_pw":
                v = "".join(v.split())
                if v and len(v) != 16:
                    raise Ask("The Gmail app password must be 16 letters. Type it without spaces.")
            if key in ("ps_fp_upi", "ps_pt_upi", "ps_fp_gmail") and v and v.lower() not in said.lower() and v != db.get(key):
                raise Ask("%s '%s' is not in what you typed. Please type it exactly." % (label, v))
            if key in ("ps_fp_upi", "ps_pt_upi") and v and not paysys.UPI_RE.match(v):
                raise Ask("UPI ID is not valid.")
            if key == "ps_gw_url" and v:
                v = v.rstrip("/") if v.startswith(("http://", "https://")) else "https://" + v.rstrip("/")
            if key == "ps_gw_type":
                v = v.lower() if v.lower() in ("paytm", "fampay") else db.get(key) or "paytm"
            if v:
                new[key] = v
            shown = v or db.get(key)
            if not shown and not key.endswith("_shop"):
                raise Ask("Missing: " + label)
            if key.endswith(("_pw", "_token")):
                shown = _mask(shown)
            lines.append("• %s: %s%s" % (label, shown or "(shop name)", "" if v else " (saved)"))
        if a.get("expire_minutes"):
            m = int(a["expire_minutes"])
            if not 1 <= m <= 60:
                raise Ask("QR time must be 1-60 minutes.")
            new["pay_expire"] = str(m)
            lines.append("• QR valid: %d min" % m)
        if kind != "off":
            lines.append("⚠️ Check the UPI ID: customer money goes there.")
        return "\n".join(lines), {"new": new}
    if name == "add_keys":
        p = _product(a)
        pl = _plans(p, a.get("duration") or "?", same_plan)[0]
        block = real(a.get("block"), vault)
        if not re.fullmatch(r"\[?BLOCK\d+\]?", str(a.get("block") or "").strip()):
            raise Ask("Write the order on line 1 (with the word 'keys') and one key on each next line.")
        keys = list(dict.fromkeys(x.strip() for x in block.splitlines() if x.strip()))
        return ("🔑 ADD keys: %s / %s\n• %d key(s): %s … %s" % (p["name"], pl["name"], len(keys), _mask(keys[0]), _mask(keys[-1]))), {"plan": pl["id"], "keys": "\n".join(keys)}
    if name == "set_stock":
        p = _product(a)
        hit = _plans(p, a.get("duration"), same_plan)
        on = a.get("in_stock") is True
        return ("📦 %s\n• %s: %s" % (p["name"], ", ".join(x["name"] for x in hit), "In stock" if on else "Out of Stock")), {"ids": [x["id"] for x in hit], "oos": not on}
    if name == "update_product":
        p = _product(a)
        args, lines = {"pid": p["id"]}, ["📦 UPDATE product: " + p["name"]]
        if str(a.get("new_name") or "").strip():
            args["name"] = str(a["new_name"]).strip()[:80]
            lines.append("• New name: " + args["name"])
        if a.get("visible") is not None:
            args["active"] = 1 if a["visible"] else 0
            lines.append("• " + ("Visible" if a["visible"] else "Hidden"))
        cat = str(a.get("category") or "").strip()
        if cat:
            soon = any(n == "add_category" and x["name"].lower() == cat.lower() for n, x, _ in earlier)
            if cat.lower() != "none" and not _cat(cat) and not soon:
                raise Ask("No category '%s'. Create it with add_category first." % cat)
            args["cat"] = cat
            lines.append("• Category: " + cat)
        if len(lines) == 1:
            raise Ask("What should change?")
        return "\n".join(lines), args
    if name == "add_category":
        n = str(a.get("name") or "").strip()[:60]
        if not n or _cat(n):
            raise Ask("Category name is empty or already exists.")
        return "🗂️ NEW category: %s %s" % (a.get("emoji") or "", n), {"name": n, "emoji": str(a.get("emoji") or "")[:8]}
    if name == "update_category":
        c = _cat(a.get("name"))
        if not c:
            raise Ask("Category not found.")
        args = {"id": c["id"], "name": str(a.get("new_name") or "").strip()[:60] or c["name"],
                "active": c["active"] if a.get("visible") is None else int(bool(a["visible"]))}
        return "🗂️ Category %s\n• Name: %s | %s" % (c["name"], args["name"], "Visible" if args["active"] else "Hidden"), args
    if name == "create_coupon":
        code, kind = _code(a), "flat" if a.get("kind") == "flat" else "percent"
        val, mx, days = float(a.get("value") or 0), int(a.get("max_uses") or 0), int(a.get("days") or 0)
        if not code or val <= 0 or (kind == "percent" and val > 100) or mx < 0 or days < 0:
            raise Ask("Coupon code or value is not valid.")
        if rows("SELECT 1 FROM coupons WHERE code=?", (code,)):
            raise Ask("Coupon %s already exists. Delete it first or use another code." % code)
        return ("🎟️ NEW coupon %s\n• %s off | uses: %s | days: %s" % (code, "%g%%" % val if kind == "percent" else "₹%g" % val, mx or "unlimited", days or "no expiry"),
                {"code": code, "kind": kind, "value": val, "max": mx, "days": days})
    if name == "coupon_action":
        code = _code(a)
        if not rows("SELECT 1 FROM coupons WHERE code=?", (code,)) or a.get("action") not in ("on", "off", "delete"):
            raise Ask("Coupon not found.")
        return "🎟️ Coupon %s\n• %s" % (code, a["action"].upper()), {"code": code, "action": a["action"]}
    if name == "broadcast":
        text = real(a.get("text"), vault).strip()[:4000]
        if not text or a.get("to") not in ("all", "me"):
            raise Ask("What message, and to all users or only to you?")
        n = len(db.broadcast_targets()) if a["to"] == "all" else 1
        return "📣 BROADCAST to %s (%d)\n• Message:\n%s" % ("ALL users" if a["to"] == "all" else "only the owner (test)", n, text), {"to": a["to"], "text": text}
    return None


# ------------------------------------------------------------------ run (after Confirm)
def run(name, a):
    if name == "change_settings":
        for k, v in a["new"].items():
            db.put(k, v)
        return "Settings saved."
    if name == "connect_payment":
        old = {k: db.get(k) for k in list(a["new"]) + ["ps_connected"]}
        for k, v in a["new"].items():
            db.put(k, v)
        if not a["new"]["ps_active"]:
            db.put("ps_connected", "0")
            return "Automatic payment is OFF."
        try:
            ok, msg = paysys.connect_test()
        except Exception as e:
            ok, msg = False, str(e)[:150]
        if not ok:                               # a failed try must not break a working setup
            for k, v in old.items():
                db.put(k, v)
            raise Ask(msg + " (Old payment settings are kept.)")
        db.put("ps_connected", "1")
        return msg
    if name == "add_keys":
        return "%d key(s) added (duplicates skipped)." % db.add_keys(a["plan"], a["keys"])
    if name == "set_stock":
        db.set_oos(a["ids"], a["oos"])
        return "Stock updated."
    if name == "broadcast":
        ids = None if a["to"] == "all" else [bot.ADMIN_ID]
        owner = bot.ADMIN_ID
        bot.broadcast(a["text"], ids, lambda ok, fail: bot.safe(bot.send, owner, "📣 Broadcast done: delivered %d, failed %d" % (ok, fail)))
        return "Sending started. The result comes to the owner on Telegram."
    cat = None
    if name == "update_product" and a.get("cat") and a["cat"].lower() != "none":
        cat = _cat(a["cat"])
        if not cat:
            raise Ask("Category does not exist.")
    with db.conn() as c:
        if name == "update_product":
            if "name" in a:
                c.execute("UPDATE products SET name=? WHERE id=?", (a["name"], a["pid"]))
            if "active" in a:
                c.execute("UPDATE products SET active=? WHERE id=?", (a["active"], a["pid"]))
            if a.get("cat"):
                c.execute("UPDATE products SET cat_id=? WHERE id=?", (cat["id"] if cat else 0, a["pid"]))
        elif name == "add_category":
            c.execute("INSERT INTO categories(name,emoji) VALUES(?,?)", (a["name"], a["emoji"]))
        elif name == "update_category":
            c.execute("UPDATE categories SET name=?, active=? WHERE id=?", (a["name"], a["active"], a["id"]))
        elif name == "create_coupon":
            now = int(time.time())
            c.execute("INSERT INTO coupons(code,kind,value,max_uses,used,expires,active,created) VALUES(?,?,?,?,0,?,1,?)",
                      (a["code"], a["kind"], a["value"], a["max"], now + a["days"] * 86400 if a["days"] else 0, now))
        elif name == "coupon_action":
            if a["action"] == "delete":
                c.execute("DELETE FROM coupons WHERE code=?", (a["code"],))
            else:
                c.execute("UPDATE coupons SET active=? WHERE code=?", (1 if a["action"] == "on" else 0, a["code"]))
        else:
            raise Ask("Unknown action.")
    db.emoji_clear()
    return "Done."
