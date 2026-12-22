"""
resetsys.py  -  key reset through each product's own reset API.

Admin > Reset System : numbered slots (1, 2, 3 ...), each with product name + base URL + API token.
User / reseller      : pick the product, paste the key, press Reset.
Limit                : successful resets per account, per key, per day (user 2, reseller 10).

API: POST <reset URL>   headers: Accept: application/json, X-API-Key: <token>   body: {"key": "<customer key>"}
Type 2: POST <reset URL>   headers: Authorization: Bearer <token>, X-API-Secret: <secret>   body: {"username": "<key>"}
Type 3: POST <reset URL>   headers: Authorization: Bearer <token>   body: {"license_key": "<key>"}
Extra tokens (table reset_tokens) are tried one after another until one of them resets the key.
A slot with a name, reset URL, token (and secret for type 2) is live.
"""
import threading, time
import requests

H = {}
_cool = {}
_cool_lock = threading.Lock()


def init_tables():
    q = H["q"]
    q("CREATE TABLE IF NOT EXISTS reset_slots(n INTEGER PRIMARY KEY, name TEXT DEFAULT '',"
      " base_url TEXT DEFAULT '', token TEXT DEFAULT '')", commit=True)
    have = [r["name"] for r in q("PRAGMA table_info(reset_slots)")]
    if "secret" not in have:
        q("ALTER TABLE reset_slots ADD COLUMN secret TEXT DEFAULT ''", commit=True)
    if "kind" not in have:
        q("ALTER TABLE reset_slots ADD COLUMN kind INTEGER DEFAULT 0", commit=True)   # 0 = same as slot default
    if "own" not in have:          # per product: only keys bought on this site (keeps the old global choice)
        q("ALTER TABLE reset_slots ADD COLUMN own INTEGER DEFAULT 1", commit=True)
        q("UPDATE reset_slots SET own=?", (1 if H["get_setting"]("reset_own_only", "1") == "1" else 0,), commit=True)
    q("CREATE TABLE IF NOT EXISTS reset_tokens(id INTEGER PRIMARY KEY, slot INTEGER, label TEXT, token TEXT,"
      " secret TEXT DEFAULT '')", commit=True)
    if H["get_setting"]("reset_url3_set", "") != "1":
        q("INSERT OR IGNORE INTO reset_slots(n) VALUES(3)", commit=True)
        q("UPDATE reset_slots SET base_url=? WHERE n=3 AND base_url=''",
          ("http://140.245.202.76/api/seller/reset-hwid",), commit=True)
        H["set_setting"]("reset_url3_set", "1")
    q("CREATE TABLE IF NOT EXISTS reset_history(id INTEGER PRIMARY KEY, reseller_id INTEGER, slot INTEGER,"
      " key TEXT, state TEXT, detail TEXT, ts INTEGER)", commit=True)


def limits():
    g = H["get_setting"]
    return int(g("reset_limit_user", "2")), int(g("reset_limit_reseller", "10"))


def kind_of(s):
    return s["kind"] or {2: 2, 3: 3}.get(s["n"], 1)


def call_api(url, token, key, kind=1, secret=""):
    """returns (ok, raw answer for the admin log)"""
    if kind == 2:
        head, body = {"Authorization": "Bearer " + token, "X-API-Secret": secret}, {"username": key}
    elif kind == 3:
        head, body = {"Authorization": "Bearer " + token}, {"license_key": key}
    else:
        head, body = {"X-API-Key": token}, {"key": key}
    head["Accept"] = "application/json"
    r = requests.post(url, headers=head, json=body, timeout=15, allow_redirects=False)   # token never follows a redirect
    detail = "HTTP %d %s" % (r.status_code, r.text[:250])
    if not 200 <= r.status_code < 300:
        return False, detail
    try:
        d = r.json()
    except ValueError:
        return False, detail                                  # a web page, not the API: wrong URL
    if not isinstance(d, dict):
        return False, detail
    status = str(d.get("status", "")).lower()
    bad = (d.get("success") is False or d.get("ok") is False or bool(d.get("error"))
           or status in ("fail", "failed", "error", "false"))
    return not bad, detail


def try_tokens(s, key):
    """main token first, then the extra ones; stops at the first success"""
    kind = kind_of(s)
    pairs = [("Main", s["token"], s["secret"])] + [
        (x["label"], x["token"], x["secret"])
        for x in H["q"]("SELECT * FROM reset_tokens WHERE slot=? ORDER BY id", (s["n"],))]
    notes, start = [], time.time()
    for label, token, secret in pairs:
        if kind == 2 and not secret:
            continue
        if time.time() - start > 60:          # gunicorn gives up at 120 s
            notes.append("time over, remaining tokens not tried")
            break
        try:
            ok, detail = call_api(s["base_url"], token, key, kind, secret)
        except Exception as e:
            ok, detail = False, "error: %s" % type(e).__name__
        for hidden in (token, secret):
            if hidden:
                detail = detail.replace(hidden, "***")
        notes.append("%s: %s" % (label, detail[:150]))
        if ok:
            return True, notes[-1]
    return False, " | ".join(notes)[:600]


def ready_slots():
    rows = H["q"]("SELECT * FROM reset_slots WHERE name<>'' AND base_url<>'' AND token<>'' ORDER BY n")
    return [r for r in rows if kind_of(r) != 2 or r["secret"]]


def _day_start(now):
    off = H["tz_offset"]
    return now - (now + off) % 86400          # midnight in the site's time zone, not UTC


def _reserve(rid, slot, key, limit, now):
    """count + insert in one locked transaction, so fast double taps cannot pass the limit"""
    c = H["db"]()
    try:
        c.execute("BEGIN IMMEDIATE")
        used = c.execute(
            "SELECT COUNT(*) FROM reset_history WHERE reseller_id=? AND slot=? AND key=? AND ts>=?"
            " AND (state='ok' OR (state='wait' AND ts>?))",
            (rid, slot, key, _day_start(now), now - 120)).fetchone()[0]
        if used >= limit:
            c.rollback()
            return None
        rowid = c.execute("INSERT INTO reset_history(reseller_id,slot,key,state,detail,ts) VALUES(?,?,?,'wait','',?)",
                          (rid, slot, key, now)).lastrowid
        c.commit()
        return rowid
    finally:
        c.close()


def do_reset(acc, slot, key):
    """acc = resellers row.  returns (ok, message shown to the customer)"""
    key = (key or "").strip()
    s = next((x for x in ready_slots() if str(x["n"]) == str(slot) or x["name"] == slot), None)
    if not s:
        return False, "Select a product."
    if not key or len(key) > 200 or any(ch.isspace() for ch in key):
        return False, "Paste one valid key."
    rid, now = acc["id"], int(time.time())
    if s["own"]:
        if not H["q"]("SELECT 1 FROM license_keys WHERE reseller_id=? AND key=? AND expires>? LIMIT 1",
                      (rid, key, now), one=True):
            return False, "This key is not in your history or it has expired."
    with _cool_lock:
        if now - _cool.get(rid, 0) < 5:
            return False, "Please wait a few seconds."
        _cool[rid] = now
    user_lim, res_lim = limits()
    limit = user_lim if acc["role"] == "user" else res_lim
    rowid = _reserve(rid, s["n"], key, limit, now)
    if rowid is None:
        return False, "Reset failed. This key already used today's %d resets." % limit
    ok, detail = try_tokens(s, key)
    H["q"]("UPDATE reset_history SET state=?, detail=? WHERE id=?",
           ("ok" if ok else "fail", detail, rowid), commit=True)          # failed tries are not counted
    return (True, "Reset successful") if ok else (False, "Reset failed")


RESET_HTML = """{% extends 'rbase.html' %}{% block c %}
<div class=card><h3>{{ic('key',22)}} Key Reset</h3>
{% if not slots %}<p>No product is available for reset right now.</p>{% else %}
<p>Daily limit: {{limit}} resets for each key.</p>
<form id=rf>
<label for=p>Product</label><select id=p name=slot required style="width:100%;margin:6px 0 12px"><option value="">Select product</option>
{% for s in slots %}<option value="{{s.n}}">{{s.name}}</option>{% endfor %}</select>
<label for=k>Key</label><input id=k name=key required autocomplete=off placeholder="Paste your key" style="width:100%;margin:6px 0">
<button type=button id=pst>Paste</button> <button id=b>Reset</button></form>
<div id=o role=status style="margin-top:14px;font-weight:700"></div>
<script>(function(){var f=document.getElementById('rf'),o=document.getElementById('o'),b=document.getElementById('b'),k=document.getElementById('k');
document.getElementById('pst').onclick=function(){k.focus();if(navigator.clipboard&&navigator.clipboard.readText)navigator.clipboard.readText().then(function(t){k.value=t.trim()}).catch(function(){})};
f.onsubmit=function(e){e.preventDefault();b.disabled=true;o.style.color='';o.textContent='Resetting...';
fetch('/reset/do',{method:'POST',body:new URLSearchParams(new FormData(f))}).then(function(r){return r.json()}).then(function(d){
o.style.color=d.ok?'#22c55e':'#ef4444';o.textContent=d.message}).catch(function(){o.style.color='#ef4444';o.textContent='Reset failed'}).then(function(){b.disabled=false})}})();</script>
{% endif %}</div>{% endblock %}"""

ADMIN_HTML = """{% extends 'abase.html' %}{% block c %}
<h2>{{ic('key',22)}} Reset System</h2>
{% for m in msgs %}<p><b>{{m}}</b></p>{% endfor %}
{% for s in slots %}<div class=card><h3>{{s.n}} number</h3>
<form method=post><input type=hidden name=a value=slot><input type=hidden name=n value="{{s.n}}">
<p>API type<br><select name=kind style="width:100%">
<option value=1 {{'selected' if (s.kind or {2:2,3:3}.get(s.n,1))==1}}>Type 1: X-API-Key + key</option>
<option value=2 {{'selected' if (s.kind or {2:2,3:3}.get(s.n,1))==2}}>Type 2: Bearer token + Secret + username</option>
<option value=3 {{'selected' if (s.kind or {2:2,3:3}.get(s.n,1))==3}}>Type 3: Bearer token + license_key</option></select></p>
<p>Product name<br><input name=name value="{{s.name}}" style="width:100%"></p>
<p>Reset URL (full address)<br><input name=base_url value="{{s.base_url}}" placeholder="https://..." style="width:100%"></p>
<p>API token<br><input name=token type=password autocomplete=new-password placeholder="{{'Saved - leave empty to keep' if s.token else 'Paste token'}}" style="width:100%"></p>
<p>API secret (Type 2 only)<br><input name=secret type=password autocomplete=new-password placeholder="{{'Saved - leave empty to keep' if s.secret else 'Paste secret'}}" style="width:100%"></p>
<p>{% if s.name and s.base_url and s.token and (s.secret or (s.kind or {2:2,3:3}.get(s.n,1))!=2) %}Live for customers.{% else %}Fill all the boxes.{% endif %}</p>
<p><label><input type=checkbox name=own value=1 {{'checked' if s.own}}> Allow only keys bought on this site</label></p>
<button>Save</button> <button name=clear value=1 formnovalidate>Clear</button></form>
<h3 style="margin-top:18px">Extra API tokens</h3>
{% for t in tokens if t.slot==s.n %}<form method=post style="margin:6px 0"><input type=hidden name=a value=deltoken><input type=hidden name=id value="{{t.id}}">
{{t.label}} (ends {{t.token[-4:]}}) <button>Remove</button></form>{% endfor %}
<details><summary style="cursor:pointer;font-weight:700">+ Add API token</summary><form method=post>
<input type=hidden name=a value=addtoken><input type=hidden name=n value="{{s.n}}">
<p><input name=label placeholder="Whose token (e.g. friend)" style="width:100%"></p>
<p><input name=token type=password required autocomplete=new-password placeholder="API token" style="width:100%"></p>
<p><input name=secret type=password autocomplete=new-password placeholder="API secret (Type 2 only)" style="width:100%"></p>
<button>Add</button></form></details></div>{% endfor %}
<form method=post><input type=hidden name=a value=add><button>Add another number</button></form>
<div class=card><h3>Daily limits</h3><form method=post><input type=hidden name=a value=limits>
<p>User, per key <input name=user type=number min=0 value="{{user_lim}}"></p>
<p>Reseller, per key <input name=reseller type=number min=0 value="{{res_lim}}"></p>
<button>Save</button></form></div>
<div class=card><h3>Last 50 resets</h3><div style="overflow-x:auto"><table><tr><th>Time</th><th>Account</th><th>No.</th><th>Key</th><th>Result</th><th>API answer</th></tr>
{% for x in log %}<tr><td>{{x.ts|reset_ts}}</td><td>{{x.username or x.reseller_id}}</td><td>{{x.slot}}</td><td>{{x.key}}</td><td>{{x.state}}</td><td>{{x.detail}}</td></tr>{% endfor %}
</table></div></div>{% endblock %}"""


def setup(app, **helpers):
    H.update(helpers)
    init_tables()
    from flask import request, jsonify, render_template, redirect
    from templates_ui7 import TEMPLATES as T
    q, reseller_required, admin_required = H["q"], H["reseller_required"], H["admin_required"]

    T["reset.html"] = RESET_HTML
    T["admin_reset.html"] = ADMIN_HTML
    a_link = '<a href="/admin/bots" class="{{\'on\' if page==\'bots\'}}">Bots</a>'
    T["abase.html"] = T["abase.html"].replace(
        a_link, a_link + '<a href="/admin/reset-system" class="{{\'on\' if page==\'resetsys\'}}">Reset System</a>', 1)
    r_link = '<a href="/history" class="{{\'on\' if page==\'history\'}}">{{ic(\'history\')}} Key History</a>'
    T["rbase.html"] = T["rbase.html"].replace(
        r_link, r_link + '<a href="/reset" class="{{\'on\' if page==\'reset\'}}">{{ic(\'key\')}} Key Reset</a>', 1)

    @app.template_filter("reset_ts")
    def _ts(v):
        return time.strftime("%d %b %H:%M", time.gmtime(int(v) + H["tz_offset"]))

    @app.route("/reset")
    @reseller_required
    def reset_page():
        user_lim, res_lim = limits()
        return render_template("reset.html", r=request.r, page="reset", slots=ready_slots(),
                               limit=user_lim if request.r["role"] == "user" else res_lim)

    @app.route("/reset/do", methods=["POST"])
    @reseller_required
    def reset_do():
        ok, msg = do_reset(request.r, request.form.get("slot", ""), request.form.get("key", ""))
        return jsonify(ok=ok, message=msg)

    @app.route("/api/v1/reset", methods=["POST"])
    @H["api_guard"]
    def api_reset():
        d = request.get_json(silent=True) or request.form
        ok, msg = do_reset(request.r, str(d.get("product", "")), str(d.get("key", "")))
        return jsonify(success=ok, status="success" if ok else "failed", message=msg), (200 if ok else 400)

    @app.route("/admin/reset-system", methods=["GET", "POST"])
    @admin_required
    def admin_reset_system():
        msgs = []
        f = request.form
        if request.method == "POST":
            a = f.get("a")
            if a == "slot":
                n = int(f["n"])
                url = f.get("base_url", "").strip()
                if f.get("clear"):
                    q("UPDATE reset_slots SET name='',base_url='',token='',secret='',kind=0 WHERE n=?", (n,), commit=True)
                    q("DELETE FROM reset_tokens WHERE slot=?", (n,), commit=True)
                    msgs.append("%d number cleared." % n)
                elif url and not url.lower().startswith(("https://", "http://")):
                    msgs.append("Reset URL must start with https://")
                else:
                    q("UPDATE reset_slots SET name=?, base_url=?, token=CASE WHEN ?='' THEN token ELSE ? END WHERE n=?",
                      (f.get("name", "").strip(), url, f.get("token", "").strip(), f.get("token", "").strip(), n), commit=True)
                    sec = f.get("secret", "").strip()
                    q("UPDATE reset_slots SET kind=?, secret=CASE WHEN ?='' THEN secret ELSE ? END WHERE n=?",
                      (int(f.get("kind")) if f.get("kind") in ("2", "3") else 1, sec, sec, n), commit=True)
                    q("UPDATE reset_slots SET own=? WHERE n=?", (1 if f.get("own") else 0, n), commit=True)
                    msgs.append("%d number saved." % n)
            elif a == "addtoken":
                tok = f.get("token", "").strip()
                if tok:
                    q("INSERT INTO reset_tokens(slot,label,token,secret) VALUES(?,?,?,?)",
                      (int(f["n"]), f.get("label", "").strip() or "Extra", tok, f.get("secret", "").strip()), commit=True)
                    msgs.append("Token added.")
            elif a == "deltoken":
                q("DELETE FROM reset_tokens WHERE id=?", (int(f["id"]),), commit=True)
                msgs.append("Token removed.")
            elif a == "add":
                q("INSERT INTO reset_slots(n) SELECT COALESCE(MAX(n),0)+1 FROM reset_slots", commit=True)
            elif a == "limits":
                H["set_setting"]("reset_limit_user", str(max(0, f.get("user", 2, type=int))))
                H["set_setting"]("reset_limit_reseller", str(max(0, f.get("reseller", 10, type=int))))
                msgs.append("Limits saved.")
        for n in (1, 2, 3):
            q("INSERT OR IGNORE INTO reset_slots(n) VALUES(?)", (n,), commit=True)
        user_lim, res_lim = limits()
        return render_template(
            "admin_reset.html", page="resetsys", msgs=msgs, 
            slots=q("SELECT * FROM reset_slots ORDER BY n"), user_lim=user_lim, res_lim=res_lim,
            tokens=q("SELECT * FROM reset_tokens ORDER BY id"),
            log=q("SELECT h.*, r.username FROM reset_history h LEFT JOIN resellers r ON r.id=h.reseller_id"
                  " ORDER BY h.id DESC LIMIT 50"))
