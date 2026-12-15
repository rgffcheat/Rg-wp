"""Buy through the AI (after a Confirm tap), full website guide, voice broadcast."""
import base64, io, secrets, time
from flask import request, jsonify, abort, send_file
import aisupport

GUIDE = """
BUYING: you can buy a key for him. Call price_list, make sure product, plan and price are clear, then call prepare_purchase (one key per call). He must tap Confirm; never say it is bought before that.
FULL GUIDE (explain step by step, one path per step; he may be a beginner). Website address: {base}
- Add balance: [/wallet] > amount > Continue with UPI > pay the exact amount in time.
- Buy: ask me, or [/generate] > product > validity > quantity > GENERATE KEYS. Old keys: [/history].
- API connect (his own bot / website): 1) open [/api-docs], copy the API token. 2) Base URL is {base}. 3) send header X-API-Key: <token> with every request.
  4) test: GET {base}/api/v1/balance  5) plan ids: GET {base}/api/v1/products  6) buy: POST {base}/api/v1/purchase with JSON {{"plan_id": 3}}  7) keys: GET {base}/api/v1/history
  Errors: 401 wrong token (copy again, no spaces; Regenerate makes the old one stop), 402 low balance, 400 wrong plan id / out of stock / account disabled.
  Never ask him to paste his token in this chat.
- Own Telegram bot: [/bot-make] > buy a plan > shop name, his numeric Telegram chat ID (from @userinfobot), panel username and password. Bot token comes from @BotFather (/newbot) and is entered in the bot's own panel.
- Also: [/settings] password, [/link-telegram], [/broadcast] announcements, [/upgrade] users become resellers, [/sub] sub-resellers.
If you do not know a screen's exact button, say so instead of inventing it."""

CARD = """<div class=card><h3>Voice broadcast</h3><p class=mu>Record, listen, then send. Up to 2 minutes.</p>
<button type=button class=g id=vr>Start recording</button><audio id=va controls style="display:none;width:100%;margin-top:10px"></audio>
<p class=mu>Send to</p><select id=vt><option value=all>All users and resellers</option>{% for x in rs %}<option value="{{x.id}}">{{x.username}}</option>{% endfor %}</select>
<input id=vh placeholder="Title (optional)" style="width:100%"><textarea id=vb placeholder="Text under the voice (optional)"></textarea>
<button type=button class=g id=vs style="display:none">Send voice</button></div>
<script>(function(){var R,S,blob,T,g=function(i){return document.getElementById(i)},r=g('vr');
r.onclick=function(){if(R&&R.state==='recording'){R.stop();return}
navigator.mediaDevices.getUserMedia({audio:true}).then(function(s){var m=MediaRecorder.isTypeSupported('audio/mp4')?'audio/mp4':'audio/webm',c=[];
R=new MediaRecorder(s,{mimeType:m,audioBitsPerSecond:48000});R.ondataavailable=function(e){c.push(e.data)};
R.onstop=function(){clearTimeout(T);s.getTracks().forEach(function(t){t.stop()});blob=new Blob(c,{type:m});g('va').src=URL.createObjectURL(blob);g('va').style.display=g('vs').style.display='';r.textContent='Record again'};
R.start();r.textContent='Stop recording';g('vs').style.display='none';T=setTimeout(function(){R.stop()},120000)}).catch(function(){alert('Please allow the microphone (https needed).')})};
g('vs').onclick=function(){if(!blob||!confirm('Send this voice message?'))return;var b=this,f=new FormData();b.disabled=true;
f.append('audio',blob,'v');f.append('target',g('vt').value);f.append('title',g('vh').value);f.append('body',g('vb').value);
fetch('/admin/voice-broadcast',{method:'POST',headers:{'X-AI':'1'},body:f}).then(function(x){return x.json()}).then(function(j){if(j.ok)location.reload();else{alert(j.a);b.disabled=false}}).catch(function(){alert('Could not send.');b.disabled=false})}})();</script>
"""


def init(app, g):
    q, buy, catalog = g["q"], g["buy"], g["catalog"]
    q("CREATE TABLE IF NOT EXISTS broadcast_voice(broadcast_id INTEGER PRIMARY KEY, mime TEXT, data TEXT)", commit=True)
    q("CREATE TABLE IF NOT EXISTS ai_buy(token TEXT PRIMARY KEY, rid INTEGER, plan_id INTEGER, price REAL, ts INTEGER)", commit=True)
    g["BACKUP_TABLES"].append("broadcast_voice")
    g["TEMPLATES"]["admin_broadcast.html"] = g["TEMPLATES"]["admin_broadcast.html"].replace('<div class="card tw">', CARD + '<div class="card tw">', 1).replace(
        "{{x.body}}</div></td>", '{{x.body}}</div>{% if x.voice %}<audio controls preload=none src="/voice/{{x.id}}"></audio>{% endif %}</td>')
    g["TEMPLATES"]["broadcast.html"] = g["TEMPLATES"]["broadcast.html"].replace(
        "<p>{{x.body}}</p>", '{% if x.voice %}<audio controls preload=metadata style="width:100%" src="/voice/{{x.id}}"></audio>{% endif %}<p style="white-space:pre-wrap">{{x.body}}</p>')

    def find(rid, plan_id):
        for p in catalog(rid):
            for pl in p["plans"]:
                if pl["id"] == plan_id:
                    return p, pl

    def prepare(args, r):
        try:
            hit = find(r["id"], int(args.get("plan_id")))
        except (TypeError, ValueError):
            hit = None
        if not hit or (hit[1]["mode"] == "stock" and not hit[1]["stock"]):
            return None, {"error": "Plan not found or out of stock."}
        p, pl = hit
        token = secrets.token_urlsafe(12)
        q("DELETE FROM ai_buy WHERE ts<?", (int(time.time()) - 600,), commit=True)
        q("INSERT INTO ai_buy VALUES(?,?,?,?,?)", (token, r["id"], pl["id"], pl["price"], int(time.time())), commit=True)
        text = "%s - %s\nPrice: Rs %s" % (p["name"], pl["name"], pl["price"])
        return {"id": token, "text": text}, {"status": "Confirm button shown, waiting for his tap", "order": text}

    aisupport.PREPARE = prepare

    @app.route("/ai/buy", methods=["POST"])
    @g["reseller_required"]
    def ai_buy():
        if request.headers.get("X-AI") != "1":
            abort(400)
        rid, token = request.r["id"], str((request.get_json(silent=True) or {}).get("id"))
        c = g["db"]()
        try:                                   # claim once: a double tap cannot buy twice
            row = c.execute("SELECT plan_id, price, ts FROM ai_buy WHERE token=? AND rid=?", (token, rid)).fetchone()
            ok = row and c.execute("DELETE FROM ai_buy WHERE token=?", (token,)).rowcount == 1
            c.commit()
        finally:
            c.close()
        if not ok or time.time() - row[2] > 600:
            return jsonify(ok=False, a="This order expired or was already used. Please ask again.")
        hit = find(rid, row[0])
        if not hit or hit[1]["price"] > row[1]:
            return jsonify(ok=False, a="The price or product changed. Please ask again.")
        try:
            out = buy(rid, row[0], via="ai")
        except ValueError as e:
            return jsonify(ok=False, a=str(e))
        except Exception as e:
            print("[ai-buy] %s" % type(e).__name__)
            return jsonify(ok=False, a="Something went wrong. Check your history before trying again.")
        return jsonify(ok=True, key=out["key"], a="Purchased: %s - %s\nBalance: Rs %s\nYour key:\n%s" % (out["product"], out["plan"], out["balance"], out["key"]))

    @app.route("/admin/voice-broadcast", methods=["POST"])
    @g["admin_required"]
    def voice_broadcast():
        f = request.files.get("audio")
        data = f.read(3 * 1024 * 1024 + 1) if f else b""
        if request.headers.get("X-AI") != "1" or not data or len(data) > 3 * 1024 * 1024 or not (f.mimetype or "").startswith("audio/"):
            return jsonify(ok=False, a="Recording missing or too large."), 400
        t = request.form.get("target", "all")
        rid = None if t == "all" else int(g["num"](t))
        bid = q("INSERT INTO broadcasts(reseller_id,title,body,created) VALUES(?,?,?,?)",
                (rid, request.form.get("title", "").strip()[:100] or "Voice message", request.form.get("body", "").strip()[:2000], int(time.time())), commit=True)
        q("INSERT OR REPLACE INTO broadcast_voice VALUES(?,?,?)", (bid, f.mimetype, base64.b64encode(data).decode()), commit=True)
        return jsonify(ok=True)

    @app.route("/voice/<int:bid>")
    def voice(bid):
        from flask import session
        row = q("SELECT v.mime, v.data, b.reseller_id FROM broadcast_voice v JOIN broadcasts b ON b.id=v.broadcast_id WHERE b.id=?", (bid,), one=True)
        if not row:
            abort(404)

        def send():
            return send_file(io.BytesIO(base64.b64decode(row["data"])), mimetype=row["mime"], conditional=True)
        rid = session.get("rid")
        if rid and row["reseller_id"] in (None, rid):
            return g["reseller_required"](send)()
        return g["admin_required"](send)()
