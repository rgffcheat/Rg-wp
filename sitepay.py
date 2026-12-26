"""
WEBSITE PAYMENT SYSTEM

  PAYTM    through YOUR payment gateway website: Gateway URL + API token (Admin > Gateway). Paytm MID / UPI ID / shop name
           are saved once on the gateway site. QR = upi_uri returned by the gateway; the site polls the gateway status and
           credits only on SUCCESS with the exact amount. (stored as provider 'paytm', ps_active = 'paytm')

  FAMPAY   Gmail + 16-letter Gmail App Password + UPI ID + Shop name.
           QR = UPI link from your FamPay UPI ID. The payment is detected from the "money received" e-mail in that
           Gmail. Safety: only mails whose sender contains "fam" AND that passed DKIM count (fake mails are ignored),
           debit mails are ignored, one mail can pay only ONE order. Each open order gets its own amount
           (a few paise are added when two open orders would have the same amount).

Settings (table `settings`, same as everything else on the site):
  ps_active   '' | 'paytm' | 'fampay'
  ps_gw_url, ps_gw_token   (Paytm gateway)
  ps_fp_gmail, ps_fp_pw, ps_fp_upi, ps_fp_shop
  ps_minutes  how long a QR is valid (default 5)
  ps_connected '1' after a successful "Save & Connect"

The module does not import app.py (no circular import): app.py calls  sitepay.init(get_setting, q, brand_name)  once.
"""
import re, time, email, random, hashlib, json, imaplib, threading, sqlite3, requests
from decimal import Decimal
from datetime import datetime, timezone, timedelta
from urllib.parse import quote
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime

UPI_RE = re.compile(r"^[\w.\-]{2,}@[A-Za-z0-9]{2,}$")
GMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
STATE = {"fp_err": "", "pt_err": "", "fp_last": 0.0}      # shown in Admin > Gateway

_H = {"get": None, "q": None, "brand": None}


def init(get_setting, q, brand_name=None):
    _H["get"], _H["q"], _H["brand"] = get_setting, q, brand_name


def _g(k):
    return (str(_H["get"](k, "") or "")).strip()


def _q(*a, **kw):
    return _H["q"](*a, **kw)


# ------------------------------------------------------------------ settings
# ps_on = the methods that are ON, comma separated ("paytm,phonepe"). Old sites only have ps_active: still works.
METHODS = ("paytm", "phonepe", "fampay")
NAMES = {"paytm": "Paytm", "phonepe": "PhonePe", "fampay": "FamPay"}


def selected():
    """methods the admin switched ON (complete or not)"""
    raw = (_g("ps_on") or _g("ps_active")).replace("gateway", "paytm").split(",")
    return [m for m in METHODS if m in raw]


def _ready(m):
    if m in ("paytm", "phonepe"):                       # both work through your gateway (URL + API token)
        return bool(_gw_base() and _g("ps_gw_token"))
    return bool(GMAIL_RE.match(_g("ps_fp_gmail")) and len(_pw()) == 16 and UPI_RE.match(_g("ps_fp_upi")))


def enabled():
    """ON and details complete: the customer chooses one of these"""
    return [m for m in selected() if _ready(m)]


def active():
    return (enabled() or [""])[0]


def configured():
    return bool(enabled())


def gateway_has(m):
    """(True, '') if this method is set up and enabled on the gateway site"""
    try:
        gws = _gw_call("GET", "/api/v1/gateways")
    except Exception as e:
        return False, str(e)[:160]
    me = {x.get("gateway"): x for x in (gws.get("gateways") or []) if isinstance(x, dict)}.get(m)
    if not me or not me.get("enabled"):
        return False, "%s is not set up / not enabled on your gateway site (Gateways -> %s -> save -> Enable)." % (NAMES[m], NAMES[m])
    return True, ""


def _pw():
    return re.sub(r"\s", "", _g("ps_fp_pw"))


def minutes():
    try:
        m = int(float(_g("ps_minutes") or 5))
    except ValueError:
        m = 5
    return min(max(m, 2), 30)


def shop():
    k = "ps_fp_shop"
    b = ""
    try:
        b = _H["brand"]() if _H["brand"] else ""
    except Exception:
        b = ""
    return _g(k) or b or "Store"


def status_line():
    on = enabled()
    errs = []
    if "paytm" in on or "phonepe" in on:
        errs.append(STATE["pt_err"])
    if "fampay" in on:
        errs.append(STATE["fp_err"])
    return " + ".join(NAMES[m] for m in on), " ".join(e for e in errs if e)


# ------------------------------------------------------------------ PAYTM through YOUR payment gateway (Server URL + API token)
# Paytm MID / UPI ID / shop name are saved on the gateway site. The website only needs  URL + API token.
# API: POST /api/v1/payment/create , GET /api/v1/payment/status/<order id> , GET /api/v1/account , GET /api/v1/gateways
_pt_gap = {}                              # order id -> last check time
_tl = threading.local()


def _http():
    s = getattr(_tl, "s", None)
    if s is None:
        s = _tl.s = requests.Session()
    return s


def _gw_base():
    u = _g("ps_gw_url").rstrip("/")
    return u if re.match(r"^https?://[^\s/]+", u) else ""


def _gw_call(method, path, body=None, timeout=(6, 20)):
    hdr = {"X-API-Key": _g("ps_gw_token"), "Accept": "application/json", "User-Agent": "ResellerSite/1.0"}
    try:
        if method == "POST":
            r = _http().post(_gw_base() + path, json=body or {}, headers=hdr, timeout=timeout)
        else:
            r = _http().get(_gw_base() + path, headers=hdr, timeout=timeout)
    except requests.RequestException as e:
        raise RuntimeError("Cannot reach your gateway: " + str(e)[:90])
    try:
        j = r.json()
    except ValueError:
        j = None
    if not isinstance(j, dict):
        raise RuntimeError("Gateway sent a page instead of data (HTTP %d) - check the Gateway URL." % r.status_code)
    if r.status_code == 401:
        raise RuntimeError("Invalid API token (gateway said 401).")
    if r.status_code == 403:
        raise RuntimeError("Gateway: " + str(j.get("error") or "forbidden (plan does not include Paytm / limit reached)")[:120])
    if r.status_code >= 400:
        raise RuntimeError("Gateway error %d: %s" % (r.status_code, str(j.get("error") or j.get("message") or "")[:120]))
    return j


def _pt_create(order_id, amount, gw="paytm"):
    """-> (gateway pay id, upi uri, pay_amount, payment_url)"""
    amt = round(float(amount), 2)
    j = _gw_call("POST", "/api/v1/payment/create", {"amount": amt, "order_id": order_id, "gateway": gw})
    if not j.get("success"):
        raise RuntimeError(str(j.get("error") or "gateway refused")[:120])
    uri, purl = j.get("upi_uri") or "", j.get("payment_url") or ""
    if not uri and not purl:
        raise RuntimeError("Gateway sent no QR / payment link - is %s set up and enabled on the gateway site?" % NAMES[gw])
    return str(j.get("pay_id") or order_id), uri, round(float(j.get("amount") or amt), 2), purl


def _pt_check(t):
    now = time.time()
    oid = t["order_id"]
    if not oid:
        return None
    if now - _pt_gap.get(oid, 0) < 2:
        return None
    _pt_gap[oid] = now
    if len(_pt_gap) > 3000:
        _pt_gap.clear()
    try:
        j = _gw_call("GET", "/api/v1/payment/status/" + quote(oid, safe=""), timeout=(5, 12))
        STATE["pt_err"] = ""
    except Exception as e:
        STATE["pt_err"] = str(e)[:150]
        return None
    if str(j.get("status", "")).upper() != "SUCCESS":
        return None
    want = Decimal(str(t["pay_amount"] or t["amount"])).quantize(Decimal("0.01"))
    try:
        got = Decimal(str(j.get("amount", "0"))).quantize(Decimal("0.01"))
    except Exception:
        return None
    if got != want:                       # paid a different amount: never auto-complete
        return None
    utr = str(j.get("transaction_id") or "").strip()
    return {"utr": utr or ("PT:" + oid), "amount": float(t["amount"])}


# ------------------------------------------------------------------ FAMPAY (Gmail)
_CREDIT = re.compile(r"(received|credited|paid you|sent you|payment from)", re.I)
_DEBIT = re.compile(r"(debited|you paid|you sent|paid to|sent to)", re.I)
_AMT = re.compile(r"(?:₹|Rs\.?|INR)\s*([\d,]+(?:\.\d{1,2})?)", re.I)
_UTR = re.compile(r"\b(\d{12})\b")
_scan_lock = threading.Lock()
_alloc_lock = threading.Lock()
_conn = {"m": None, "t": 0.0}
_box = {"uidv": None, "last": 0, "items": []}      # parsed credit mails of the last day
_fails = {"n": 0, "until": 0.0}
_seen_ready = {"ok": False}


def _seen_init():
    if _seen_ready["ok"]:
        return
    _q("CREATE TABLE IF NOT EXISTS ps_seen(msgid TEXT PRIMARY KEY, order_id TEXT, ts REAL)", commit=True)
    _seen_ready["ok"] = True


def _mail_text(msg):
    parts = []
    for p in (msg.walk() if msg.is_multipart() else [msg]):
        ct = p.get_content_type()
        if ct not in ("text/plain", "text/html"):
            continue
        try:
            s = p.get_payload(decode=True).decode(p.get_content_charset() or "utf-8", "ignore")
        except Exception:
            continue
        parts.append(re.sub(r"<[^>]+>", " ", s) if ct == "text/html" else s)
    return re.sub(r"\s+", " ", " ".join(parts))


def _parse(raw):
    """a 'money received' mail -> {key, paise, ts, utr}; anything else (debit, fake, other sender) -> None"""
    msg = email.message_from_bytes(raw)
    frm = str(make_header(decode_header(msg.get("From", "")))).lower()
    subj = str(make_header(decode_header(msg.get("Subject", ""))))
    if (_g("ps_fp_sender") or "fam").lower() not in frm:
        return None
    body = subj + " " + _mail_text(msg)
    if not _CREDIT.search(body) or _DEBIT.search(subj):
        return None
    auth = " ".join(msg.get_all("Authentication-Results") or []).lower()
    if "dkim=pass" not in auth:                       # fake / spoofed mail: never counts
        return None
    m = _AMT.search(body)                              # FIRST amount only (later ones can be balances)
    if not m:
        return None
    try:
        paise = int((Decimal(m.group(1).replace(",", "")) * 100).to_integral_value())
        ts = parsedate_to_datetime(msg.get("Date"))
        ts = (ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)).timestamp()
    except Exception:
        return None
    mid = msg.get("Message-ID") or raw[:200].decode("latin1")
    key = hashlib.sha1(mid.encode()).hexdigest()[:24]
    ut = _UTR.search(body)
    return {"key": key, "paise": paise, "ts": ts, "utr": ut.group(1) if ut else "MSG" + key[:12].upper()}


def _imap():
    m = _conn["m"]
    if m and time.time() - _conn["t"] < 20:
        return m
    if m:
        try:
            m.noop()
            _conn["t"] = time.time()
            return m
        except Exception:
            _drop()
    m = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=20)
    m.login(_g("ps_fp_gmail"), _pw())
    _conn["m"], _conn["t"] = m, time.time()
    return m


def _drop():
    m = _conn["m"]
    _conn["m"] = None
    if m:
        try:
            m.logout()
        except Exception:
            pass


def _fetch_new(m):
    m.select("INBOX", readonly=True)
    try:
        uidv = (m.response("UIDVALIDITY")[1] or [None])[0]
    except Exception:
        uidv = None
    if _box["uidv"] != uidv:
        _box.update(uidv=uidv, last=0, items=[])
    if _box["last"]:
        typ, data = m.uid("SEARCH", None, "UID", f"{_box['last'] + 1}:*")
    else:
        since = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%d-%b-%Y")
        typ, data = m.uid("SEARCH", None, "SINCE", since)
    uids = sorted(int(x) for x in (data[0].split() if typ == "OK" and data and data[0] else []))
    uids = [u for u in uids if u > _box["last"]][-80:]
    if uids:
        t, d = m.uid("FETCH", ",".join(map(str, uids)), "(BODY.PEEK[])")     # all new mails in ONE request
        for part in (d if t == "OK" and d else []):
            if isinstance(part, tuple) and part[1]:
                r = _parse(part[1])
                if r and all(x["key"] != r["key"] for x in _box["items"]):
                    _box["items"].append(r)
        _box["last"] = max(uids)
    cut = time.time() - 86400
    _box["items"] = [x for x in _box["items"] if x["ts"] >= cut]


def _scan(force=False):
    """read the Gmail ONCE for every open order. Never raises."""
    now = time.time()
    if not force and (now - STATE["fp_last"] < 0.8 or now < _fails["until"]):
        return
    if not _scan_lock.acquire(blocking=False):           # someone is already reading: use their result
        return
    try:
        STATE["fp_last"] = time.time()
        _seen_init()
        try:
            _fetch_new(_imap())
        except (imaplib.IMAP4.abort, OSError):           # connection dropped: reconnect once
            _drop()
            _fetch_new(_imap())
        _fails.update(n=0, until=0.0)
        STATE["fp_err"] = ""
    except imaplib.IMAP4.error:
        _drop()
        _fails["n"] += 1
        _fails["until"] = time.time() + min(60, _fails["n"] * 5)
        STATE["fp_err"] = "Gmail login failed - check Gmail / 16-letter app password / IMAP enabled."
    except Exception as e:
        _drop()
        _fails["n"] += 1
        _fails["until"] = time.time() + min(60, _fails["n"] * 5)
        STATE["fp_err"] = "Gmail check error: " + str(e)[:100]
    finally:
        _scan_lock.release()


def _fp_check(t):
    _scan()
    _seen_init()
    want = int((Decimal(str(t["pay_amount"] or t["amount"])) * 100).to_integral_value())
    lo = (t["created"] or 0) - 30
    for x in sorted(list(_box["items"]), key=lambda r: r["ts"]):
        if x["paise"] == want and x["ts"] >= lo:
            try:
                row = _q("SELECT order_id FROM ps_seen WHERE msgid=?", (x["key"],), one=True)
                if row:
                    if row["order_id"] != t["order_id"]:       # this mail already paid ANOTHER order
                        continue
                else:
                    _q("INSERT INTO ps_seen(msgid,order_id,ts) VALUES(?,?,?)", (x["key"], t["order_id"], time.time()), commit=True)
            except sqlite3.IntegrityError:
                continue                                         # somebody else took it a moment ago
            except Exception:
                return None
            return {"utr": x["utr"], "amount": float(t["amount"])}
    return None


def _fp_alloc(base_paise, order_id):
    """first free amount: exact, then +1 paise, +2 ... so two open orders never share one amount. Call under _alloc_lock."""
    rows = _q("SELECT amount, pay_amount FROM topups WHERE provider='fampay' AND status='pending' AND deadline>? AND order_id<>?",
              (int(time.time()), order_id))
    used = {int((Decimal(str(r["pay_amount"] or r["amount"])) * 100).to_integral_value()) for r in rows}
    for i in range(0, 80):
        if base_paise + i not in used:
            return base_paise + i
    return None


# ------------------------------------------------------------------ public API
def provider():
    """value stored in topups.provider for new payments"""
    return active()


def create(order_id, amount, method=""):
    """Returns dict(ref, pay_uri, qr_url, app_pay, checkout, exp, pay_amount). Raises ValueError with a readable message."""
    a = method if method in enabled() else active()
    if not a:
        raise ValueError("Payment System is not set up (Admin > Gateway).")
    now = int(time.time())
    exp = now + minutes() * 60
    if a in ("paytm", "phonepe"):
        pid, uri, pay_amt, purl = _pt_create(order_id, amount, a)
        _q("UPDATE topups SET pay_amount=? WHERE order_id=?", (pay_amt, order_id), commit=True)
        return dict(ref=pid, pay_uri=uri, qr_url="", app_pay=1 if uri else 0, checkout="" if uri else purl, exp=exp, pay_amount=pay_amt)
    with _alloc_lock:
        base = int((Decimal(str(amount)) * 100).to_integral_value())
        paise = _fp_alloc(base, order_id)
        if paise is None:
            raise ValueError("Too many open payments for this amount, try again in a minute.")
        pay_amt = paise / 100
        _q("UPDATE topups SET pay_amount=? WHERE order_id=?", (pay_amt, order_id), commit=True)      # reserve it before the lock opens
    uri = f"upi://pay?pa={quote(_g('ps_fp_upi'))}&pn={quote(shop())}&am={pay_amt:.2f}&cu=INR&tn={quote(order_id)}"
    return dict(ref=order_id, pay_uri=uri, qr_url="", app_pay=1, checkout="", exp=exp, pay_amount=pay_amt)


def check(t):
    """t = topups row. Returns {'utr','amount'} ONLY when the money really arrived (exact amount), else None. Never raises."""
    try:                                                # by the method the QR was made with, even if switched off later
        if t["provider"] in ("paytm", "phonepe") and _ready("paytm"):
            return _pt_check(t)
        if t["provider"] == "fampay" and GMAIL_RE.match(_g("ps_fp_gmail")) and len(_pw()) == 16:
            return _fp_check(t)
    except Exception:
        pass
    return None


def connect_test():
    """'Save & Connect': tests every method that is ON. Returns (ok, message, uri_for_test_qr)."""
    sel = selected()
    if not sel:
        return False, "Switch on Paytm, PhonePe or FamPay first.", ""
    res = [(m,) + _test_one(m) for m in sel]
    ok = all(r[1] for r in res)
    uri = next((r[3] for r in res if r[1] and r[3]), "")
    return ok, " | ".join("%s: %s" % (NAMES[r[0]], r[2]) for r in res), uri


def _test_one(a):
    if a in ("paytm", "phonepe"):
        if not _gw_base():
            return False, "Enter the Gateway URL (for example http://paygatway.shop).", ""
        if not _g("ps_gw_token"):
            return False, "Paste the API token (gateway site -> API Keys).", ""
        good, why = gateway_has(a)
        if not good:
            return False, why, ""
        try:
            _p, uri, _a, purl = _pt_create("TEST" + "".join(random.choice("0123456789") for _ in range(8)), 1, a)
        except Exception as e:
            return False, str(e)[:200], ""
        return True, "connected. Scan the Rs 1 test QR to confirm (never credited).", uri or purl
    if a == "fampay":
        if not GMAIL_RE.match(_g("ps_fp_gmail")):
            return False, "FamPay: enter your Gmail.", ""
        if len(_pw()) != 16:
            return False, "FamPay: the Gmail app password must be 16 letters/digits.", ""
        if not UPI_RE.match(_g("ps_fp_upi")):
            return False, "FamPay: enter a valid UPI ID (name@bank).", ""
        try:
            m = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=15)
            m.login(_g("ps_fp_gmail"), _pw())
            m.logout()
        except imaplib.IMAP4.error:
            return False, "Gmail login failed. Check the Gmail, the 16-letter app password and that IMAP is enabled.", ""
        except Exception as e:
            return False, "Could not reach Gmail: " + str(e)[:100], ""
        _drop()
        _box.update(uidv=None, last=0, items=[])
        _fails.update(n=0, until=0.0)
        uri = f"upi://pay?pa={quote(_g('ps_fp_upi'))}&pn={quote(shop())}&am=1.00&cu=INR&tn=TEST"
        return True, f"FamPay connected · Gmail OK · UPI {_g('ps_fp_upi')}", uri
    return False, "Unknown method.", ""
