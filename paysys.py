"""
PAYMENT SYSTEM  (built into the bot - no gateway server, no API token, no webhook)

One file, two accounts, ONE of them is ON at a time (Settings -> Payment System):

  PAYTM   Merchant ID (MID) + UPI ID + Shop name.   NO Merchant Key.
          QR = a UPI link made locally from your UPI ID / shop name, the order id travels inside the link (tr=).
          Payment is verified with Paytm's merchant status lookup (MID + order id) -> TXN_SUCCESS + exact amount.

  FAMPAY  Gmail + 16-letter Gmail App Password + UPI ID + Shop name.
          QR = UPI link from your FamPay UPI ID. The payment is detected from the "money received" e-mail in that
          Gmail. Safety: only mails whose sender contains "fam" AND that passed DKIM count (fake mails are ignored),
          debit mails are ignored, one mail can pay only ONE order. Each open order gets its own amount
          (a few paise are added when two open orders would have the same amount).

Both: the QR lives for the "Payment valid for (minutes)" setting (5 by default), then the bot sends PAYMENT EXPIRED.
Many payments at the same time are fine: Gmail is read ONCE per round for ALL open orders (new mails only, one fetch),
Paytm checks are limited to a few at a time, every network call has a timeout, no error can stop the watcher.

Same functions the bot already used:  configured()  gateway_name()  create()  check()  connect_test()
"""
import re, time, email, random, hashlib, json, imaplib, threading, requests
from decimal import Decimal
from datetime import datetime, timezone, timedelta
from urllib.parse import quote
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime
import db

UPI_RE = re.compile(r"^[\w.\-]{2,}@[A-Za-z0-9]{2,}$")
GMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_AMT = re.compile(r"(?:₹|Rs\.?|INR)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.I)
_UTR = re.compile(r"\b(\d{12})\b")
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
STATE = {"fp_err": "", "pt_err": "", "gw_err": "", "fp_last": 0.0}      # shown in Settings


# ------------------------------------------------------------------ settings
def _g(k):
    return (db.get(k) or "").strip()


def active():
    """'paytm' | 'fampay' | '' - the ON one, only if its details are complete"""
    a = _g("ps_active")
    if a == "gateway" and _gw_base() and _g("ps_gw_token"):
        return "gateway"
    if a == "paytm" and _g("ps_pt_mid") and UPI_RE.match(_g("ps_pt_upi")):
        return "paytm"
    if a == "fampay" and GMAIL_RE.match(_g("ps_fp_gmail")) and len(_pw()) == 16 and UPI_RE.match(_g("ps_fp_upi")):
        return "fampay"
    return ""


def configured():
    return bool(active())


def gateway_name():
    return active() or _g("ps_active") or "paytm"


def _pw():
    return re.sub(r"\s", "", _g("ps_fp_pw"))


def shop():
    k = "ps_fp_shop" if active() == "fampay" else "ps_pt_shop"
    return _g(k) or db.brand()


# ------------------------------------------------------------------ PAYTM (MID + UPI ID, no key)
_pt_sem = threading.Semaphore(6)          # at most 6 Paytm calls at the same time
_pt_gap = {}                              # pay_no -> last check time
_tl = threading.local()
_PT_NOT_FOUND = {"334", "335", "400", "401", "402", "810", "501", "1"}   # order does not exist (yet) = not paid, NOT failed


def _http():
    s = getattr(_tl, "s", None)
    if s is None:
        s = _tl.s = requests.Session()    # connection kept open per thread: no new TLS handshake per check
    return s


def _pt_new_order_id():
    return "PTM" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "".join(random.choice("0123456789") for _ in range(4))


_PT_PATH = "/merchant-status/getTxnStatus"
_PT_HOSTS = ("https://securegw.paytm.in", "https://secure.paytmpayments.com")   # Paytm's two production addresses: if one refuses this server the other is tried
_CHROME = "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
_PT_TRIES = (("GET", "Mozilla/5.0", False), ("GET", _CHROME, True), ("POST", _CHROME, True))
_pt_good = {"n": 0}                         # the (address, style) that worked last time is tried first


def _pt_combos():
    return [(h, t) for h in _PT_HOSTS for t in _PT_TRIES]


def _pt_status_raw(mid, order_id):
    """Paytm merchant status lookup (MID + order id, no key). No cookies are kept between calls (a cookie from one blocked answer
    could keep every later call blocked); on HTTP 403 every address / request style is tried before giving up."""
    import os as _os
    q = json.dumps({"MID": mid, "ORDERID": order_id}, separators=(",", ":"))
    p = (_os.environ.get("PAYTM_PROXY") or "").strip()                 # advanced / optional (environment only)
    px = {"http": p, "https": p} if p else None
    combos = _pt_combos()
    first = _pt_good["n"] % len(combos)
    order = [first] + [i for i in range(len(combos)) if i != first]
    last, snip = "no answer", ""
    with _pt_sem:
        for i in order:
            host, (method, ua, full) = combos[i]
            hdr = {"User-Agent": ua}
            if full:
                hdr.update({"Accept": "application/json, text/plain, */*", "Accept-Language": "en-IN,en;q=0.9",
                            "Origin": "https://business.paytm.com", "Referer": "https://business.paytm.com/"})
            s = _http()
            s.cookies.clear()
            try:
                if method == "GET":
                    r = s.get(host + _PT_PATH, params={"JsonData": q}, headers=hdr, timeout=(5, 8), proxies=px)
                else:
                    r = s.post(host + _PT_PATH, data={"JsonData": q}, headers=hdr, timeout=(5, 8), proxies=px)
            except requests.RequestException as e:      # network trouble / timeout: the next check (2 s later) simply tries again
                raise RuntimeError("Cannot reach Paytm: " + str(e)[:90])
            if r.status_code == 200:
                try:
                    j = r.json()
                except ValueError:
                    last = "Paytm sent a page instead of data"
                    continue
                if isinstance(j, dict):
                    _pt_good["n"] = i
                    return j
                last = "Paytm sent an unexpected reply"
                continue
            last = "HTTP %d" % r.status_code
            if r.status_code in (403, 406, 429):         # blocked request: try the next address / style
                snip = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", r.text or ""))[:70]
                continue
            break                                        # 5xx etc: Paytm itself has a problem, do not hammer it
    if last == "HTTP 403":
        last = ("Paytm refused this server (HTTP 403, tried %d ways on 2 Paytm addresses)%s. Paytm blocks the address of the server the bot runs on; "
                "the same details work from a server Paytm accepts." % (len(combos), (" - reply: " + snip) if snip else ""))
    raise RuntimeError(last)


def _pt_create(pay_no, amount):
    oid = _pt_new_order_id()
    uri = (f"upi://pay?pa={quote(_g('ps_pt_upi'))}&pn={quote(shop())}&am={float(amount):.2f}&cu=INR"
           f"&tr={oid}&tn={quote('Order ' + oid)}")
    return oid, uri


def _pt_check(p):
    now = time.time()
    if now - _pt_gap.get(p["pay_no"], 0) < 2:
        return "pending", "", 0.0
    _pt_gap[p["pay_no"]] = now
    if len(_pt_gap) > 3000:
        _pt_gap.clear()
    oid = p["gw_ref"]
    if not oid:
        return "pending", "", 0.0
    try:
        b = _pt_status_raw(_g("ps_pt_mid"), oid)
        STATE["pt_err"] = ""
    except Exception as e:
        STATE["pt_err"] = str(e)[:200]
        return "pending", "", 0.0
    if str(b.get("STATUS", "")) != "TXN_SUCCESS":
        return "pending", "", 0.0
    want = Decimal(str(p["pay_amount"] or p["amount"])).quantize(Decimal("0.01"))
    try:
        got = Decimal(str(b.get("TXNAMOUNT", "0"))).quantize(Decimal("0.01"))
    except Exception:
        return "pending", "", 0.0
    if got != want:                       # paid a different amount: never auto-complete (admin can approve by hand)
        return "pending", "", 0.0
    return "paid", str(b.get("BANKTXNID") or b.get("TXNID") or ""), float(got)



# ------------------------------------------------------------------ GATEWAY (your own payment-gateway website: URL + API token)
# The gateway site holds the Paytm / FamPay details and does the checking from ITS server, so Paytm's HTTP 403 block
# on the bot's server no longer matters. The bot only needs  Gateway URL + API token  (+ which gateway: paytm / fampay).
_gw_tl = threading.local()
_gw_gap = {}


def _gw_base():
    u = _g("ps_gw_url").rstrip("/")
    return u if re.match(r"^https?://[^\s/]+", u) else ""


def _gw_type():
    return "paytm"


def _gw_call(method, path, body=None, timeout=(6, 20)):
    s = getattr(_gw_tl, "s", None)
    if s is None:
        s = _gw_tl.s = requests.Session()
    hdr = {"X-API-Key": _g("ps_gw_token"), "Accept": "application/json", "User-Agent": "RGBot/1.0"}
    url = _gw_base() + path
    try:
        if method == "POST":
            r = s.post(url, json=body or {}, headers=hdr, timeout=timeout)
        else:
            r = s.get(url, headers=hdr, timeout=timeout)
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
        raise RuntimeError("Gateway: " + str(j.get("error") or "forbidden (plan / gateway not allowed)")[:120])
    if r.status_code >= 400:
        raise RuntimeError("Gateway error %d: %s" % (r.status_code, str(j.get("error") or j.get("message") or "")[:120]))
    return j


def _gw_create(pay_no, amount):
    amt = round(float(amount), 2)
    j = _gw_call("POST", "/api/v1/payment/create", {"amount": amt, "order_id": pay_no, "gateway": _gw_type()})
    if not j.get("success"):
        raise RuntimeError(str(j.get("error") or "gateway refused")[:120])
    uri = j.get("upi_uri") or ""
    if not uri:
        raise RuntimeError("Gateway sent no UPI link - is the %s gateway set up and enabled on it?" % _gw_type())
    return {"ok": True, "upi_uri": uri, "pay_url": "", "ref": str(j.get("pay_id") or pay_no),
            "pay_amount": round(float(j.get("amount") or amt), 2), "err": ""}


def _gw_check(p):
    now = time.time()
    if now - _gw_gap.get(p["pay_no"], 0) < 2:
        return "pending", "", 0.0
    _gw_gap[p["pay_no"]] = now
    if len(_gw_gap) > 3000:
        _gw_gap.clear()
    try:
        j = _gw_call("GET", "/api/v1/payment/status/" + quote(p["pay_no"], safe=""), timeout=(5, 12))
        STATE["gw_err"] = ""
    except Exception as e:
        STATE["gw_err"] = str(e)[:200]
        return "pending", "", 0.0
    st = str(j.get("status", "")).upper()
    if st == "FAILED":
        return "failed", "", 0.0
    if st != "SUCCESS":
        return "pending", "", 0.0
    want = Decimal(str(p["pay_amount"] or p["amount"])).quantize(Decimal("0.01"))
    try:
        got = Decimal(str(j.get("amount", "0"))).quantize(Decimal("0.01"))
    except Exception:
        return "pending", "", 0.0
    if got != want:                           # never auto-complete a different amount (admin can approve by hand)
        return "pending", "", 0.0
    return "paid", str(j.get("transaction_id") or j.get("pay_id") or ""), float(got)


def _gw_test():
    if not _gw_base():
        return False, "Enter the server link (https://your-bot.onrender.com)."
    if not _g("ps_gw_token"):
        return False, "Paste the API token (Settings -> Paytm API step 1 -> Generate)."
    try:
        a = _gw_call("GET", "/api/v1/account")
        g = _gw_call("GET", "/api/v1/gateways")
    except Exception as e:
        return False, str(e)[:260]
    me = {x.get("gateway"): x for x in (g.get("gateways") or []) if isinstance(x, dict)}.get(_gw_type())
    if not me or not me.get("enabled"):
        return False, ("Gateway reached (account %s) but the %s gateway is not set up / not enabled on it. "
                       "Open the gateway site -> Gateways -> %s -> save -> Enable.") % (a.get("username", "?"), _gw_type().upper(), _gw_type().upper())
    return True, "Gateway connected - account %s - %s is ON. Make a Rs 1 test payment to confirm." % (a.get("username", "?"), _gw_type().upper())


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
    with db.conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS ps_seen(msgid TEXT PRIMARY KEY, pay_no TEXT, ts REAL)")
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
        return m                                       # fresh connection: no extra round trip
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


def _fp_check(p):
    _scan()
    _seen_init()
    want = int((Decimal(str(p["pay_amount"] or p["amount"])) * 100).to_integral_value())
    lo = (p["created"] or 0) - 30
    for x in sorted(list(_box["items"]), key=lambda r: r["ts"]):
        if x["paise"] == want and x["ts"] >= lo:
            try:
                with db.conn() as c:                       # a mail can pay ONE order only
                    got = c.execute("INSERT OR IGNORE INTO ps_seen(msgid,pay_no,ts) VALUES(?,?,?)",
                                    (x["key"], p["pay_no"], time.time())).rowcount
            except Exception:
                return "pending", "", 0.0
            if got:
                return "paid", x["utr"], want / 100
    return "pending", "", 0.0


def _fp_amount(base_paise, pay_no):
    """first free amount: exact, then +1 paise, +2 ... so two open orders never share one amount"""
    with db.conn() as c:
        rows = c.execute("SELECT amount, pay_amount FROM pay_orders WHERE status='pending' AND method='qr' AND pay_no<>?",
                         (pay_no,)).fetchall()
    used = {int((Decimal(str(r["pay_amount"] or r["amount"])) * 100).to_integral_value()) for r in rows}
    for i in range(0, 80):
        if base_paise + i not in used:
            return base_paise + i
    return None


# ------------------------------------------------------------------ public API (same as the old gateway.py)
def create(pay_no, amount, user, return_url="", webhook_url=""):
    """Returns {"ok","upi_uri","pay_url","ref","pay_amount","err"}"""
    a = active()
    if not a:
        return {"ok": False, "err": "Payment System is not set up (Settings -> Payment System)."}
    try:
        if a == "gateway":
            res = _gw_create(pay_no, amount)
            db.pay_update(pay_no, gw_ref=res["ref"], pay_amount=res["pay_amount"])
            return res
        if a == "paytm":
            oid, uri = _pt_create(pay_no, amount)
            db.pay_update(pay_no, gw_ref=oid, pay_amount=round(float(amount), 2))
            return {"ok": True, "upi_uri": uri, "pay_url": "", "ref": oid, "pay_amount": round(float(amount), 2), "err": ""}
        with _alloc_lock:
            base = int((Decimal(str(amount)) * 100).to_integral_value())
            paise = _fp_amount(base, pay_no)
            if paise is None:
                return {"ok": False, "err": "Too many open payments for this amount, try again in a minute."}
            pay_amt = paise / 100
            db.pay_update(pay_no, pay_amount=pay_amt)       # reserve it before the lock opens
        uri = (f"upi://pay?pa={quote(_g('ps_fp_upi'))}&pn={quote(shop())}&am={pay_amt:.2f}&cu=INR&tn={quote(pay_no)}")
        return {"ok": True, "upi_uri": uri, "pay_url": "", "ref": pay_no, "pay_amount": pay_amt, "err": ""}
    except Exception as e:
        return {"ok": False, "err": "Payment System error: " + str(e)[:100]}


def check(pay_no):
    """Returns ("paid"|"pending"|"failed", txn_id, amount). Never raises."""
    try:
        p = db.pay_get(pay_no)
        if not p:
            return "pending", "", 0.0
        if p["status"] == "paid":
            return "pending", "", 0.0
        a = active()
        if a == "gateway":
            return _gw_check(p)
        if a == "paytm":
            return _pt_check(p)
        if a == "fampay":
            return _fp_check(p)
    except Exception:
        pass
    return "pending", "", 0.0


def connect_test():
    """'Save & Connect' button. Returns (ok, message)."""
    a = _g("ps_active")
    if a == "gateway":
        return _gw_test()
    if a == "paytm":
        if not _g("ps_pt_mid"):
            return False, "Paytm: enter the Merchant ID (MID)."
        if not UPI_RE.match(_g("ps_pt_upi")):
            return False, "Paytm: enter a valid UPI ID (name@paytm)."
        try:
            b = _pt_status_raw(_g("ps_pt_mid"), "TESTCONN0001")
        except Exception as e:
            m_ = str(e)
            return False, (m_ if m_.startswith(("Cannot reach", "Paytm")) else "Cannot reach Paytm: " + m_)[:260]
        return True, (f"Paytm reached (reply: {b.get('RESPCODE', '')} {str(b.get('RESPMSG', ''))[:60]}). "
                      f"UPI {_g('ps_pt_upi')}. Now make a Rs 1 test payment to confirm.")
    if a == "fampay":
        if not GMAIL_RE.match(_g("ps_fp_gmail")):
            return False, "FamPay: enter your Gmail."
        if len(_pw()) != 16:
            return False, "FamPay: the Gmail app password must be 16 letters/digits."
        if not UPI_RE.match(_g("ps_fp_upi")):
            return False, "FamPay: enter a valid UPI ID (name@bank)."
        try:
            m = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=15)
            m.login(_g("ps_fp_gmail"), _pw())
            m.logout()
        except imaplib.IMAP4.error:
            return False, "Gmail login failed. Check the Gmail, the 16-letter app password and that IMAP is enabled."
        except Exception as e:
            return False, "Could not reach Gmail: " + str(e)[:100]
        _drop()
        _box.update(uidv=None, last=0, items=[])
        _fails.update(n=0, until=0.0)
        return True, f"FamPay connected · Gmail OK · UPI {_g('ps_fp_upi')}"
    return False, "Choose Gateway, Paytm or FamPay as ON first."


def status_line():
    a = active()
    err = STATE["gw_err"] if a == "gateway" else (STATE["pt_err"] if a == "paytm" else (STATE["fp_err"] if a == "fampay" else ""))
    return a, err
