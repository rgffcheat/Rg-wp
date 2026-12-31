"""PAYTM API (mini gateway built into the bot's website).
Section 1 in Settings: Paytm MID + UPI ID + shop name -> "Generate API token".
Section 2 in Settings: Server link + API token -> the payment system works.
The server link can be THIS bot's own link, or the link of another copy of this bot running on a host Paytm does not block
(Paytm's check is made from the server that holds the Paytm details).
Routes: GET /api/v1/account, GET /api/v1/gateways, POST /api/v1/payment/create, GET /api/v1/payment/status/<id>
"""
import time, hmac, secrets, threading
from decimal import Decimal
from flask import Blueprint, request, jsonify
import db, paysys

bp = Blueprint("ptapi", __name__)
_ready = {"ok": False}
_gap = {}
_lock = threading.Lock()


def _init():
    if _ready["ok"]:
        return
    with db.conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS pt_orders(pay_id TEXT PRIMARY KEY, order_id TEXT, amount REAL,
                     status TEXT DEFAULT 'PENDING', utr TEXT DEFAULT '', uri TEXT DEFAULT '', created REAL, expires REAL)""")
        c.execute("CREATE INDEX IF NOT EXISTS pt_orders_oid ON pt_orders(order_id)")
    _ready["ok"] = True


def new_token():
    t = "ptk_" + secrets.token_urlsafe(30)
    db.put("ps_pg_token", t)
    return t


def _auth():
    tok = (db.get("ps_pg_token") or "").strip()
    k = (request.headers.get("X-API-Key") or request.headers.get("Authorization", "").replace("Bearer ", "") or request.args.get("api_key", "")).strip()
    return bool(tok and k and hmac.compare_digest(tok, k))


def _ok_cfg():
    g = lambda k: (db.get(k) or "").strip()
    return bool(g("ps_pt_mid") and paysys.UPI_RE.match(g("ps_pt_upi")))


@bp.before_request
def _guard():
    _init()
    if not _auth():
        return jsonify(success=False, error="Invalid API key"), 401


def _row(oid):
    with db.conn() as c:
        return c.execute("SELECT * FROM pt_orders WHERE pay_id=? OR order_id=? ORDER BY created DESC LIMIT 1", (oid, oid)).fetchone()


@bp.route("/api/v1/account")
def account():
    return jsonify(success=True, username=(db.get("ps_pt_shop") or db.brand()), role="paytm-api")


@bp.route("/api/v1/gateways")
def gateways():
    return jsonify(success=True, gateways=[{"gateway": "paytm", "available": True, "enabled": _ok_cfg()},
                                           {"gateway": "fampay", "available": False, "enabled": False}])


@bp.route("/api/v1/payment/create", methods=["POST"])
def create():
    if not _ok_cfg():
        return jsonify(success=False, error="Paytm is not set up on this server (MID + UPI ID missing)"), 400
    b = request.get_json(silent=True) or {}
    try:
        amt = round(float(b.get("amount")), 2)
    except Exception:
        return jsonify(success=False, error="amount required"), 400
    if not (1 <= amt <= 100000):
        return jsonify(success=False, error="amount must be 1 to 100000"), 400
    mo = str(b.get("order_id") or "")[:80]
    exp_s = int(db.get("pay_expire", "5") or 5) * 60 + 120
    with _lock:
        if mo:
            ex = _row(mo)
            if ex and ex["order_id"] == mo:
                return jsonify(_out(ex))
        pid, uri = paysys._pt_create(mo or "x", amt)
        now = time.time()
        with db.conn() as c:
            c.execute("INSERT INTO pt_orders(pay_id,order_id,amount,created,expires,uri) VALUES(?,?,?,?,?,?)",
                      (pid, mo, amt, now, now + exp_s, uri))
    return jsonify(_out(_row(pid)))


def _out(r):
    return {"success": True, "order_id": r["order_id"] or r["pay_id"], "pay_id": r["pay_id"], "status": r["status"],
            "amount": r["amount"], "currency": "INR", "gateway": "paytm", "transaction_id": r["utr"], "upi_uri": r["uri"]}


@bp.route("/api/v1/payment/status/<oid>")
def status(oid):
    r = _row(oid)
    if not r:
        return jsonify(success=False, error="Order not found"), 404
    if r["status"] == "PENDING":
        if r["expires"] < time.time():
            _set(r["pay_id"], "EXPIRED")
        elif time.time() - _gap.get(r["pay_id"], 0) >= 2:
            _gap[r["pay_id"]] = time.time()
            if len(_gap) > 3000:
                _gap.clear()
            try:
                b = paysys._pt_status_raw((db.get("ps_pt_mid") or "").strip(), r["pay_id"])
                paysys.STATE["pt_err"] = ""
                if str(b.get("STATUS", "")) == "TXN_SUCCESS":
                    got = Decimal(str(b.get("TXNAMOUNT", "0"))).quantize(Decimal("0.01"))
                    if got == Decimal(str(r["amount"])).quantize(Decimal("0.01")):
                        _set(r["pay_id"], "SUCCESS", str(b.get("BANKTXNID") or b.get("TXNID") or ""))
            except Exception as e:
                paysys.STATE["pt_err"] = str(e)[:200]
        r = _row(r["pay_id"])
    return jsonify(_out(r))


def _set(pid, st, utr=""):
    with db.conn() as c:
        c.execute("UPDATE pt_orders SET status=?, utr=? WHERE pay_id=? AND status='PENDING'", (st, utr, pid))
