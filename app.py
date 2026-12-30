import math, io, os, re, json, sqlite3, secrets, time, threading, base64, hmac, hashlib, zipfile, tempfile
import html as _html
import requests
from flask import (Flask, request, session, redirect, render_template, flash,
                   jsonify, send_from_directory, abort, Response, make_response, send_file, after_this_request)
from werkzeug.middleware.proxy_fix import ProxyFix
import tgbot
import idkeep
import ghbackup
from jinja2 import DictLoader
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

DATA_DIR = os.environ.get("DATA_DIR", "data")
MUSIC_DIR = os.path.join(DATA_DIR, "music")
os.makedirs(MUSIC_DIR, exist_ok=True)
DB = os.path.join(DATA_DIR, "panel.db")
ADMIN_USER = "ROHIT"  # fixed on purpose (env vars ignored) - change later
ADMIN_PASS = "909090"
CODE_ADMIN_USER = ADMIN_USER  # fallback when no username is saved in the database
TZ_OFFSET = int(os.environ.get("TZ_OFFSET_MIN", "330")) * 60  # default IST
MAX_MUSIC = 20

# Supported music-link metadata. YouTube/Spotify pages are not direct audio files;
# they are played through the providers' official embed players below.
def _music_link_info(raw_url):
    from urllib.parse import urlparse, quote
    raw_url = (raw_url or "").strip()
    try:
        u = urlparse(raw_url)
        host = (u.hostname or "").lower()
        if host in ("youtu.be", "www.youtu.be", "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"):
            if host.endswith("youtu.be"):
                video_id = u.path.strip("/").split("/")[0]
            elif u.path == "/watch":
                from urllib.parse import parse_qs
                video_id = (parse_qs(u.query).get("v") or [""])[0]
            else:
                bits = [x for x in u.path.split("/") if x]
                video_id = bits[1] if len(bits) > 1 and bits[0] in ("embed", "shorts", "live") else ""
            if not re.match(r"^[A-Za-z0-9_-]{6,20}$", video_id or ""):
                return None
            canonical = "https://www.youtube.com/watch?v=" + video_id
            title = ""
            try:
                rr = requests.get("https://www.youtube.com/oembed", params={"url": canonical, "format": "json"}, timeout=8)
                if rr.ok: title = str(rr.json().get("title") or "")[:200]
            except Exception: pass
            return {"kind": "youtube", "title": title, "url": canonical, "embed_url": "https://www.youtube.com/embed/" + video_id}
        if host in ("open.spotify.com", "www.open.spotify.com"):
            if host not in ("open.spotify.com", "www.open.spotify.com"): return None
            parts = [x for x in u.path.split("/") if x and x not in ("intl-en", "intl-de", "intl-es")]
            if len(parts) >= 2 and parts[0] in ("track", "album", "playlist", "episode", "show"):
                kind, item_id = parts[0], parts[1].split("?")[0]
                if not re.match(r"^[A-Za-z0-9]{10,30}$", item_id): return None
                canonical = "https://open.spotify.com/%s/%s" % (kind, item_id)
                title = ""
                try:
                    rr = requests.get("https://open.spotify.com/oembed", params={"url": canonical}, timeout=8)
                    if rr.ok: title = str(rr.json().get("title") or "")[:200]
                except Exception: pass
                return {"kind": "spotify", "title": title, "url": canonical, "embed_url": "https://open.spotify.com/embed/%s/%s" % (kind, item_id)}
    except Exception:
        return None
    return None


def _download_direct_audio(raw_url):
    """Download an administrator-supplied, publicly reachable direct audio URL.

    YouTube/Spotify URLs are intentionally handled by their official embeds and
    never downloaded here. Restrict hosts/IPs and file size to reduce SSRF risk.
    Returns (relative_media_url, suggested_title).
    """
    import ipaddress, socket, mimetypes
    from urllib.parse import urlparse, urljoin, unquote
    from email.message import Message

    allowed_ext = {".mp3", ".m4a", ".aac", ".wav", ".ogg", ".oga", ".opus", ".flac", ".webm", ".mp4"}
    mime_ext = {
        "audio/mpeg": ".mp3", "audio/mp3": ".mp3", "audio/mp4": ".m4a",
        "audio/aac": ".aac", "audio/wav": ".wav", "audio/x-wav": ".wav",
        "audio/ogg": ".ogg", "audio/flac": ".flac", "audio/x-flac": ".flac",
        "audio/webm": ".webm", "video/mp4": ".mp4", "application/ogg": ".ogg",
    }
    max_bytes = 50 * 1024 * 1024

    def public_url(value):
        p = urlparse(value)
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
            raise ValueError("Use a public HTTP/HTTPS direct audio URL.")
        if p.port not in (None, 80, 443):
            raise ValueError("Audio URL must use the standard HTTP/HTTPS port.")
        host = p.hostname.lower().rstrip(".")
        if host in ("localhost",) or host.endswith((".localhost", ".local", ".internal")):
            raise ValueError("Private/local network URLs are not allowed.")
        try:
            ip = ipaddress.ip_address(host)
            ips = [ip]
        except ValueError:
            try:
                ips = [ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM)]
            except Exception:
                raise ValueError("Could not resolve the audio URL host.")
        if not ips or any(not x.is_global for x in ips):
            raise ValueError("Private or non-public network addresses are not allowed.")
        return p

    current = raw_url.strip()
    response = None
    try:
        for hop in range(4):
            p = public_url(current)
            response = requests.get(current, stream=True, timeout=(8, 25), allow_redirects=False,
                                    headers={"User-Agent": "ResellerMusicImporter/1.0", "Accept": "audio/*,application/octet-stream;q=0.8,*/*;q=0.1"}, verify=True)
            if response.status_code in (301, 302, 303, 307, 308):
                loc = response.headers.get("Location")
                response.close(); response = None
                if not loc or hop >= 3:
                    raise ValueError("Audio URL redirected too many times or had no redirect target.")
                current = urljoin(current, loc)
                continue
            if response.status_code < 200 or response.status_code >= 300:
                raise ValueError("Audio host returned HTTP %s." % response.status_code)
            break
        else:
            raise ValueError("Could not follow the audio URL redirect.")

        content_type = (response.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        p = urlparse(current)
        url_name = unquote(os.path.basename(p.path.rstrip("/")))
        ext = os.path.splitext(url_name)[1].lower()
        if ext not in allowed_ext:
            ext = mime_ext.get(content_type, "")
        if content_type.startswith("text/") or content_type in ("text/html", "application/json", "application/xml"):
            raise ValueError("This URL returned a web page, not an audio file. Use a direct audio-file URL.")
        if not content_type.startswith("audio/") and content_type not in ("video/mp4", "application/ogg", "application/octet-stream", "binary/octet-stream"):
            raise ValueError("The URL does not appear to be an audio file.")
        if ext not in allowed_ext:
            raise ValueError("Unsupported audio format. Use MP3, M4A, AAC, WAV, OGG, OPUS or FLAC.")
        size_header = response.headers.get("Content-Length")
        if size_header and size_header.isdigit() and int(size_header) > max_bytes:
            raise ValueError("Audio file is larger than the 50 MB limit.")

        cd_name = ""
        cd = response.headers.get("Content-Disposition", "")
        if cd:
            msg = Message(); msg["content-disposition"] = cd
            cd_name = msg.get_filename() or ""
        suggested = os.path.splitext(os.path.basename(unquote(cd_name or url_name)))[0]
        suggested = re.sub(r"[\x00-\x1f]+", " ", suggested).strip()[:180]
        if not suggested:
            suggested = "Imported Music"

        name = secrets.token_hex(12) + ext
        dest = os.path.join(MUSIC_DIR, name)
        total = 0
        try:
            with open(dest, "wb") as out:
                for chunk in response.iter_content(chunk_size=64 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError("Audio file is larger than the 50 MB limit.")
                    out.write(chunk)
            if total == 0:
                raise ValueError("The audio URL returned an empty file.")
        except Exception:
            try: os.remove(dest)
            except OSError: pass
            raise
        return "/media/" + name, suggested
    except requests.RequestException as e:
        raise ValueError("Could not download the audio file: %s" % str(e)[:140])
    finally:
        if response is not None:
            response.close()

# ---- TELEGRAM BOT (edit here, nothing else to configure) ----------------------------------------
TG_BOT_TOKEN = ""   # NEVER write the bot token here (GitHub leak!). Set it in Admin > Telegram. Optional backup: Render env TG_BOT_TOKEN
TG_ADMIN_ID = "6739795427"      # default admin Chat ID (not secret). Admin > Telegram can change it any time
EMOJI_PACKS = [x for x in (os.environ.get("EMOJI_PACKS") or "RGCHEAT99,botd3,NewsEmoji").replace(" ", "").split(",") if x]   # premium emoji packs (first = highest priority)
BRAND = "OFFICIAL SELLER"      # name shown on login + panel header
CURRENCY = "₹"         # symbol shown before money amounts (all prices are INR)
DEFAULT_API_BASE = "https://adminshops.com/api/v1"   # TAHIR API SYSTEM server (fixed - only the token is entered in Admin)
DEFAULT_VSH_BASE = "https://whitexmodz.store/api/v1"   # VIP SELLER HUB API (base URL can be changed in Admin > VIP Seller Hub)
USD_TO_INR = 30.0                                     # provider price in USD x 30 = our cost in Rs
DEFAULT_MARKUP_RESELLER = 50    # % added on the main-API cost -> RESELLER price
DEFAULT_MARKUP_USER = 200       # % added on the main-API cost -> USER price

app = Flask(__name__)
def _load_secret_key():
    """Never derive the session key from the admin password (anybody knowing it could forge an admin cookie and skip the code).
    Use env SECRET_KEY, else a random key stored once in the data folder."""
    k = os.environ.get("SECRET_KEY", "").strip()
    if k:
        return k
    path = os.path.join(DATA_DIR, ".secret_key")
    try:
        with open(path) as fh:
            k = fh.read().strip()
    except OSError:
        k = ""
    if len(k) < 32:
        k = secrets.token_hex(32)
        try:
            with open(path, "w") as fh:
                fh.write(k)
            os.chmod(path, 0o600)
        except OSError:
            pass
    return k


app.secret_key = _load_secret_key()
app.config.update(SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER") or os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("RAILWAY_PUBLIC_DOMAIN")),
                  MAX_CONTENT_LENGTH=250 * 1024 * 1024)
ADMIN_TTL = 8 * 3600     # an admin session ends after 8 hours -> new password + new Telegram code
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)   # real client IP / https behind Render


import gzip as _gzip


@app.after_request
def gzip_response(resp):
    """v18: pages are sent compressed (a 100-product admin page shrinks from ~1.3 MB to ~60 KB)."""
    try:
        if (resp.status_code != 200 or resp.direct_passthrough or resp.headers.get("Content-Encoding")
                or "gzip" not in request.headers.get("Accept-Encoding", "")
                or resp.mimetype not in ("text/html", "application/javascript", "application/json", "text/css")):
            return resp
        data = resp.get_data()
        if len(data) < 1024:
            return resp
        resp.set_data(_gzip.compress(data, 5))
        resp.headers["Content-Encoding"] = "gzip"
        resp.headers["Vary"] = "Accept-Encoding"
        resp.headers["Content-Length"] = str(len(resp.get_data()))
    except Exception as e:
        print("[gzip] %s" % e)
    return resp


_WAL_SET = False


def db():
    global _WAL_SET
    c = sqlite3.connect(DB, timeout=20)
    c.row_factory = sqlite3.Row
    if not _WAL_SET:                         # v18: WAL is stored in the file, set it only once
        try:
            c.execute("PRAGMA journal_mode=WAL")
            _WAL_SET = True
        except sqlite3.Error:
            pass
    c.execute("PRAGMA synchronous=NORMAL")   # v18: much faster saves, still safe with WAL
    c.execute("PRAGMA busy_timeout=20000")
    c.execute("PRAGMA foreign_keys=ON")
    return c


def q(sql, args=(), one=False, commit=False):
    c = db()
    try:
        if commit:
            sql, args = idkeep.before(c, sql, args)      # same name -> same product / plan id as before (idkeep.py)
        cur = c.execute(sql, args)
        if commit:
            c.commit()
            return cur.lastrowid
        rows = cur.fetchall()
        return (rows[0] if rows else None) if one else rows
    finally:
        c.close()


import prousd  # noqa: E402


def init_db():
    c = db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS plans(id INTEGER PRIMARY KEY,
      product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
      name TEXT NOT NULL, days INTEGER NOT NULL, price REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS resellers(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
      pw TEXT NOT NULL, balance REAL NOT NULL DEFAULT 0, api_key TEXT UNIQUE NOT NULL,
      active INTEGER NOT NULL DEFAULT 1, created INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS custom_prices(
      reseller_id INTEGER REFERENCES resellers(id) ON DELETE CASCADE,
      plan_id INTEGER REFERENCES plans(id) ON DELETE CASCADE,
      price REAL NOT NULL, PRIMARY KEY(reseller_id, plan_id));
    CREATE TABLE IF NOT EXISTS license_keys(id INTEGER PRIMARY KEY,
      reseller_id INTEGER NOT NULL REFERENCES resellers(id) ON DELETE CASCADE,
      product_name TEXT, plan_name TEXT, key TEXT NOT NULL, price REAL NOT NULL,
      created INTEGER NOT NULL, expires INTEGER NOT NULL, via TEXT DEFAULT 'panel');
    CREATE TABLE IF NOT EXISTS music(id INTEGER PRIMARY KEY, title TEXT, url TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS stock(id INTEGER PRIMARY KEY,
      plan_id INTEGER NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
      key TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0, used_by TEXT, used_at INTEGER, created INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS topups(id INTEGER PRIMARY KEY,
      reseller_id INTEGER NOT NULL REFERENCES resellers(id) ON DELETE CASCADE,
      amount REAL NOT NULL, order_id TEXT, qr_url TEXT, upi_id TEXT, status TEXT NOT NULL DEFAULT 'pending',
      utr TEXT, created INTEGER NOT NULL, expires INTEGER, deadline INTEGER NOT NULL, paid_at INTEGER,
      last_check INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS broadcasts(id INTEGER PRIMARY KEY, reseller_id INTEGER,
      title TEXT, body TEXT NOT NULL, created INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS broadcast_reads(broadcast_id INTEGER NOT NULL, reseller_id INTEGER NOT NULL,
      PRIMARY KEY(broadcast_id, reseller_id));
    CREATE TABLE IF NOT EXISTS devices(id INTEGER PRIMARY KEY,
      reseller_id INTEGER NOT NULL REFERENCES resellers(id) ON DELETE CASCADE,
      dev_id TEXT NOT NULL, label TEXT, ip TEXT, status TEXT NOT NULL DEFAULT 'pending',
      created INTEGER NOT NULL, decided INTEGER, last_seen INTEGER);
    CREATE TABLE IF NOT EXISTS otps(reseller_id INTEGER PRIMARY KEY, h TEXT NOT NULL, exp INTEGER NOT NULL,
      tries INTEGER NOT NULL DEFAULT 0, sent INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS tg_seen(chat_id TEXT PRIMARY KEY, name TEXT, username TEXT, ts INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS sub_markup(child_id INTEGER NOT NULL, scope TEXT NOT NULL, ref_id INTEGER NOT NULL DEFAULT 0,
      kind TEXT NOT NULL, val REAL NOT NULL, PRIMARY KEY(child_id, scope, ref_id));
    CREATE TABLE IF NOT EXISTS sub_hidden(child_id INTEGER NOT NULL, product_id INTEGER NOT NULL, PRIMARY KEY(child_id, product_id));
    CREATE TABLE IF NOT EXISTS sub_log(id INTEGER PRIMARY KEY, parent_id INTEGER NOT NULL, child_id INTEGER NOT NULL,
      kind TEXT NOT NULL, amount REAL NOT NULL, note TEXT DEFAULT '', ts INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS unl_offers(id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL, price REAL NOT NULL, days INTEGER NOT NULL,
      enabled INTEGER NOT NULL DEFAULT 1, scope TEXT NOT NULL DEFAULT 'all', created INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS unl_scope(offer_id INTEGER NOT NULL, reseller_id INTEGER NOT NULL, PRIMARY KEY(offer_id, reseller_id));
    CREATE TABLE IF NOT EXISTS unl_access(reseller_id INTEGER NOT NULL, product_id INTEGER NOT NULL, offer_id INTEGER NOT NULL DEFAULT 0,
      started INTEGER NOT NULL, expires INTEGER NOT NULL, paid_total REAL NOT NULL DEFAULT 0, PRIMARY KEY(reseller_id, product_id));
    CREATE TABLE IF NOT EXISTS unl_sales(id INTEGER PRIMARY KEY, reseller_id INTEGER NOT NULL, product_id INTEGER NOT NULL,
      amount REAL NOT NULL, days INTEGER NOT NULL, via TEXT NOT NULL DEFAULT 'wallet', ts INTEGER NOT NULL);
    """)
    cols = [r[1] for r in c.execute("PRAGMA table_info(plans)")]
    for col, ddl in (("mode", "TEXT DEFAULT 'random'"), ("ext_url", "TEXT DEFAULT ''"),
                     ("ext_method", "TEXT DEFAULT 'POST'"), ("ext_headers", "TEXT DEFAULT ''"),
                     ("ext_body", "TEXT DEFAULT ''"), ("ext_path", "TEXT DEFAULT ''"),
                     ("prov_pid", "INTEGER"), ("hours", "INTEGER NOT NULL DEFAULT 0"),
                     ("user_price", "REAL DEFAULT 0"), ("cost", "REAL DEFAULT 0"), ("prov_src", "TEXT DEFAULT ''"), ("prov_meta", "TEXT DEFAULT ''"),
                     ("pro_price", "REAL NOT NULL DEFAULT 0")):
        if col not in cols:
            c.execute("ALTER TABLE plans ADD COLUMN %s %s" % (col, ddl))
    for r_ in c.execute("SELECT id,name FROM plans WHERE hours=0").fetchall():
        m_ = re.search(r"(\d+)\s*(hours?|hrs?|h)\b", (r_[1] or "").lower())
        if m_:
            c.execute("UPDATE plans SET hours=? WHERE id=?", (int(m_.group(1)), r_[0]))
    for tbl, cols_ in (("topups", (("provider", "TEXT NOT NULL DEFAULT 'fam'"), ("ref", "TEXT DEFAULT ''"), ("pay_uri", "TEXT DEFAULT ''"),
                                   ("checkout_url", "TEXT DEFAULT ''"), ("app_pay", "INTEGER NOT NULL DEFAULT 0"),
                                   ("purpose", "TEXT NOT NULL DEFAULT 'wallet'"), ("pay_amount", "REAL NOT NULL DEFAULT 0"))),
                       ("products", (("icon", "TEXT DEFAULT ''"), ("emoji_id", "TEXT DEFAULT ''"), ("icon_ver", "INTEGER NOT NULL DEFAULT 0"),
                                    ("pos", "INTEGER NOT NULL DEFAULT 0"), ("src_name", "TEXT DEFAULT ''"), ("hidden", "INTEGER NOT NULL DEFAULT 0")))):
        have = [r[1] for r in c.execute("PRAGMA table_info(%s)" % tbl)]
        for col, ddl in cols_:
            if col not in have:
                c.execute("ALTER TABLE %s ADD COLUMN %s %s" % (tbl, col, ddl))
    c.execute("CREATE TABLE IF NOT EXISTS zy_events(id TEXT PRIMARY KEY, ts INTEGER NOT NULL)")
    for _ix in ("CREATE INDEX IF NOT EXISTS ix_stock_plan ON stock(plan_id, used)",
                "CREATE INDEX IF NOT EXISTS ix_plans_prod ON plans(product_id)",
                "CREATE INDEX IF NOT EXISTS ix_plans_prov ON plans(prov_src, prov_pid)",
                "CREATE INDEX IF NOT EXISTS ix_keys_res ON license_keys(reseller_id, id)",
                "CREATE INDEX IF NOT EXISTS ix_topups_status ON topups(status)",
                "CREATE INDEX IF NOT EXISTS ix_topups_res ON topups(reseller_id)",
                "CREATE INDEX IF NOT EXISTS ix_devices_res ON devices(reseller_id, dev_id)",
                "CREATE INDEX IF NOT EXISTS ix_custom_res ON custom_prices(reseller_id)"):
        try:
            c.execute(_ix)
        except sqlite3.Error:
            pass
    for _ix in ("CREATE INDEX IF NOT EXISTS ix_res_parent ON resellers(parent_id)",
                "CREATE INDEX IF NOT EXISTS ix_sublog_parent ON sub_log(parent_id, id)",
                "CREATE INDEX IF NOT EXISTS ix_sublog_child ON sub_log(child_id, id)"):
        try:
            c.execute(_ix)
        except sqlite3.Error:
            pass
    c.execute("UPDATE products SET src_name=name WHERE src_name='' OR src_name IS NULL")   # remembers the ORIGINAL (provider) name
    rcols = [r[1] for r in c.execute("PRAGMA table_info(resellers)")]
    for col, ddl in (("theme", "TEXT DEFAULT ''"), ("tg_chat", "TEXT DEFAULT ''"),
                     ("otp_on", "INTEGER NOT NULL DEFAULT 1"), ("notify", "INTEGER NOT NULL DEFAULT 1"),
                     ("low_bal", "REAL NOT NULL DEFAULT 50"), ("tg_alert", "INTEGER NOT NULL DEFAULT 0"), ("role", "TEXT NOT NULL DEFAULT 'reseller'"),
                     ("deleted", "INTEGER NOT NULL DEFAULT 0"), ("deleted_at", "INTEGER NOT NULL DEFAULT 0"),
                     ("parent_id", "INTEGER NOT NULL DEFAULT 0"), ("sub_ban", "INTEGER NOT NULL DEFAULT 0"),
                     ("sub_perm", "INTEGER NOT NULL DEFAULT 0"), ("sub_fee_c", "REAL NOT NULL DEFAULT -1"),
                     ("bulk_up", "INTEGER NOT NULL DEFAULT 0")):
        if col not in rcols:
            c.execute("ALTER TABLE resellers ADD COLUMN %s %s" % (col, ddl))
    prousd.migrate(c)
    c.commit()
    c.close()


init_db()
try:                                          # stable product / plan ids: remember what exists now
    _c = db()
    idkeep.snapshot(_c)
    _c.commit()
    _c.close()
except Exception as _e:
    print("[idkeep] %s" % _e)


# ---------------------------------------------------------------- helpers
def new_api_key():
    return "rk_" + secrets.token_hex(20)


def fmt(ts):
    if not ts:
        return "-"
    return time.strftime("%d %b %Y %H:%M", time.gmtime(ts + TZ_OFFSET))


app.jinja_env.filters["dt"] = fmt
app.jinja_env.filters["dt2"] = lambda ts: time.strftime("%d/%m/%y %I:%M %p", time.gmtime(ts + TZ_OFFSET))
app.jinja_env.filters["money"] = lambda v: ("%.2f" % float(v)).rstrip("0").rstrip(".") if v is not None else "0"


def _cur(v):
    return ("$%.2f" % float(v or 0)) if prousd.USD.get() else CURRENCY + app.jinja_env.filters["money"](v)


app.jinja_env.filters["cur"] = _cur
app.jinja_env.filters["inr_"] = lambda v: CURRENCY + app.jinja_env.filters["money"](v)
app.jinja_env.globals.update(BRAND=BRAND, year=time.gmtime().tm_year, CURRENCY=CURRENCY)


def plan_label(days, hours=0):
    """'1 Hour' / '3 Hours' when hours>0, else '1 Day' / '7 Days'."""
    hours = int(hours or 0)
    if hours > 0:
        return "%d Hour%s" % (hours, "" if hours == 1 else "s")
    days = max(int(days), 1)
    return "%d Day%s" % (days, "" if days == 1 else "s")


def plan_secs(pl):
    """Real validity of a plan in seconds (hour plans use hours, others use days)."""
    try:
        h = int(pl["hours"] or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        h = 0
    return h * 3600 if h > 0 else max(int(pl["days"]), 1) * 86400


def validity_text(pl):
    """Text for bot alerts: '1 hours (1 HOURS)' or '1 days (1 DAYS)' - matches the real purchase."""
    try:
        h = int(pl["hours"] or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        h = 0
    if h > 0:
        return "%d hours (%d HOURS)" % (h, h)
    d = max(int(pl["days"]), 1)
    return "%d days (%d DAYS)" % (d, d)


def markups():
    return (max(num(get_setting("markup_reseller", str(DEFAULT_MARKUP_RESELLER)), DEFAULT_MARKUP_RESELLER), 0.0),
            max(num(get_setting("markup_user", str(DEFAULT_MARKUP_USER)), DEFAULT_MARKUP_USER), 0.0))


def auto_user_price(reseller_price):
    """User price for a plan that has no own user price: reseller price scaled by the markup difference."""
    mr, mu = markups()
    return round(float(reseller_price or 0) * (1 + mu / 100.0) / (1 + mr / 100.0), 2)


def user_price_of(pl):
    try:
        up = float(pl["user_price"] or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        up = 0
    return up if up > 0 else auto_user_price(pl["price"])


def role_of(rid):
    r = q("SELECT role FROM resellers WHERE id=?", (rid,), one=True)
    return (r["role"] if r else "reseller") or "reseller"


def parent_price(pid, plan_id, plan_price, c=None):
    """What a reseller pays for a plan: his custom price, else the normal reseller price."""
    sql, args = "SELECT price FROM custom_prices WHERE reseller_id=? AND plan_id=?", (pid, plan_id)
    cp = c.execute(sql, args).fetchone() if c is not None else q(sql, args, one=True)
    return cp["price"] if cp else plan_price


def sub_rules(cid, c=None):
    sql = "SELECT scope, ref_id, kind, val FROM sub_markup WHERE child_id=?"
    rows = c.execute(sql, (cid,)).fetchall() if c is not None else q(sql, (cid,))
    return {(r["scope"], r["ref_id"]): (r["kind"], r["val"]) for r in rows}


def sub_apply(base, rules, plan_id, product_id):
    """Price a parent charges his sub-reseller: plan rule (+Rs) beats product rule (+%) beats the 'all products' rule (+%)."""
    rule = rules.get(("plan", plan_id)) or rules.get(("product", product_id)) or rules.get(("all", 0))
    if not rule or rule[1] <= 0:
        return round(float(base), 2)
    kind, val = rule
    return round(float(base) * (1 + val / 100.0) if kind == "pct" else float(base) + val, 2)


def price_for(rid, plan):
    """(price, custom?)  USER accounts always pay the user price; sub-resellers pay their parent's price + markup;
    resellers pay custom price or reseller price."""
    if role_of(rid) == "pro":
        return (prousd.price_for(rid, plan), False)
    if role_of(rid) == "user":
        cpu = q("SELECT price FROM custom_prices WHERE reseller_id=? AND plan_id=?", (rid, plan["id"]), one=True)
        return (cpu["price"], True) if cpu else (user_price_of(plan), False)
    rr = q("SELECT parent_id FROM resellers WHERE id=?", (rid,), one=True)
    if rr and rr["parent_id"]:
        base = parent_price(rr["parent_id"], plan["id"], plan["price"])
        return (sub_apply(base, sub_rules(rid), plan["id"], plan["product_id"]), False)
    cp = q("SELECT price FROM custom_prices WHERE reseller_id=? AND plan_id=?", (rid, plan["id"]), one=True)
    if cp:
        return (cp["price"], True)
    return (plan["price"], False)


_SET_CACHE = {}          # v18: settings are cached in memory (the big background picture was re-read from disk on EVERY page)
_SET_TTL = 5.0


def get_setting(k, default=""):
    hit = _SET_CACHE.get(k)
    now = time.time()
    if hit is not None and now - hit[1] < _SET_TTL:
        v = hit[0]
    else:
        r = q("SELECT v FROM settings WHERE k=?", (k,), one=True)
        v = r["v"] if r else None
        _SET_CACHE[k] = (v, now)
    return v if v is not None else default


def set_setting(k, v):
    q("INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)", (k, v), commit=True)
    _SET_CACHE[k] = (v, time.time())


def clean_site_name(v):
    """Site name typed in Admin > Logo & Theme: 1-40 characters, no < > or control characters."""
    v = re.sub(r"\s+", " ", str(v or "")).strip()
    if not (1 <= len(v) <= 40) or re.search(r"[<>\x00-\x1f]", v):
        return ""
    return v


def brand_name():
    """The website name. Saved from the admin panel (settings key 'site_name'); falls back to the default BRAND."""
    try:
        return clean_site_name(get_setting("site_name", "")) or BRAND
    except Exception:
        return BRAND


def same(a, b):
    """constant-time compare that never crashes on non-ASCII text"""
    return secrets.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))


# ---- TAHIR API SYSTEM (adminshops.com: Authorization Bearer, GET /balance | /catalog, POST /generate)
class ProvUnknown(Exception):
    """purchase request was sent but the answer never came back -> outcome unknown, never refund blindly"""


def prov_base():
    return DEFAULT_API_BASE.rstrip("/")


def prov_token():
    return (get_setting("tahir_token") or "").strip()


def prov_headers():
    tok = prov_token()
    if not tok:
        raise ValueError("API token not set (Admin > Tahir API System)")
    return {"Authorization": "Bearer " + tok}


def prov_json(r):
    try:
        j = r.json()
    except ValueError:
        raise ValueError("Tahir API HTTP %s (not JSON)" % r.status_code)
    if not isinstance(j, dict):
        raise ValueError("Tahir API HTTP %s (unexpected answer)" % r.status_code)
    return j


def prov_err(j, r):
    e = j.get("error")
    if isinstance(e, dict):
        e = e.get("message")
    return str(e or j.get("message") or "Tahir API HTTP %s" % r.status_code)[:150]


def prov_get(path, **params):
    r = requests.get(prov_base() + path, headers=prov_headers(), params=params, timeout=30)
    j = prov_json(r)
    if not j.get("ok"):
        raise ValueError(prov_err(j, r))
    return j.get("data") or {}


def prov_generate(plan_id, idem):
    """Buy ONE key (POST /generate). The same idempotency_key is sent on a retry, so it can never charge twice."""
    last = None
    for attempt in range(2):
        try:
            r = requests.post(prov_base() + "/generate", headers=prov_headers(),
                              json={"product_id": int(plan_id), "quantity": 1, "idempotency_key": idem}, timeout=60)
        except requests.ConnectTimeout:
            raise ValueError("Tahir API not reachable")
        except requests.ConnectionError:
            raise ValueError("Tahir API not reachable")
        except requests.Timeout:
            last = ProvUnknown("The Tahir API took too long to answer")
            continue
        j = prov_json(r)
        keys = (j.get("data") or {}).get("keys") if j.get("ok") else None
        if not keys:
            raise ValueError(prov_err(j, r))
        return str(keys[0])
    raise last


def prov_status():
    """Connect test = GET /balance -> remembered in settings."""
    try:
        d = prov_get("/balance")
        st = dict(ok=True, balance=float(d.get("balance") or 0), balance_usd=float(d.get("balance_usd") or 0),
                  currency=str(d.get("currency") or "INR"), msg="Connect successful")
    except Exception as e:
        st = dict(ok=False, msg=str(e)[:150])
    st["ts"] = int(time.time())
    set_setting("tahir_status", json.dumps(st))
    return st


def load_catalog(refresh=False):
    """All products of the Tahir API (GET /catalog), grouped by product name. Cost = USD price x 30. Cached in settings."""
    if not refresh:
        try:
            return json.loads(get_setting("tahir_catalog"))
        except ValueError:
            pass
    d = prov_get("/catalog")
    rate = float(d.get("usd_rate") or 0)
    groups, order = {}, []
    for it in d.get("products") or []:
        try:
            pid = int(it["product_id"])
        except (KeyError, TypeError, ValueError):
            continue
        usd = it.get("price_usd")
        if usd is None and rate:
            usd = float(it.get("price") or 0) / rate
        cost = round(float(usd or 0) * tahir_rate(), 2)
        gname = str(it.get("product_name") or "Product %s" % pid).strip()
        if gname not in groups:
            groups[gname] = dict(product_id=len(order) + 1, name=gname, plans=[])
            order.append(gname)
        raw_duration = str(it.get("duration") or it.get("validity") or it.get("name") or "").strip()
        days, hours, display_name = duration_parts(raw_duration, it)
        groups[gname]["plans"].append(dict(plan_id=pid, name=display_name, days=days, hours=hours, price=cost, available=str(it.get("stock", it.get("available", it.get("in_stock", 1)))).lower() not in ("0", "false", "no", "out", "unavailable")))
    obj = dict(ts=int(time.time()), products=[groups[n] for n in order])
    set_setting("tahir_catalog", json.dumps(obj))
    api_mark_seen("tahir", obj)
    return obj


def catalog_plans(cat):
    """{plan_id: (product_dict, plan_dict)} from a cached catalog."""
    out = {}
    for p in (cat or {}).get("products", []):
        for pl in p.get("plans") or []:
            try:
                out[int(pl["plan_id"])] = (p, pl)
            except (KeyError, TypeError, ValueError):
                pass
    return out


# ---- VIP SELLER HUB API (header X-API-Token, GET balance.php | products.php, POST generate_key.php)
def vsh_base():
    return (get_setting("vsh_base") or DEFAULT_VSH_BASE).strip().rstrip("/")


def tahir_rate():
    """Rs per 1 USD for the Tahir API (set in Admin > Maintenance & Pro)."""
    r = num(get_setting("tahir_rate", "%g" % USD_TO_INR), USD_TO_INR)
    return r if r > 0 else USD_TO_INR


def vsh_token():
    return (get_setting("vsh_token") or "").strip()


def vsh_rate():
    """Multiplier applied to the prices of this API (1 = prices are already in INR)."""
    r = num(get_setting("vsh_rate", "1"), 1.0)
    return r if r > 0 else 1.0


def vsh_markups():
    mr, mu = markups()
    return (max(num(get_setting("vsh_markup_reseller", "%g" % mr), mr), 0.0),
            max(num(get_setting("vsh_markup_user", "%g" % mu), mu), 0.0))


def api_enabled(source):
    key = "api_%s_enabled" % (source if source in ("vsh", "lic", "elite") else "tahir")
    return get_setting(key, "1") != "0"


def vsh_call(endpoint, params=None, method="GET", _retried=False):
    """Call the VIP SELLER HUB API. The JSON field 'success' is always checked (Cloudflare wraps origin errors as HTTP 200)."""
    tok = vsh_token()
    if not tok:
        raise ValueError("API token not set (Admin > VIP Seller Hub)")
    url = vsh_base() + "/" + endpoint
    headers = {"X-API-Token": tok, "Accept": "application/json"}
    try:
        if method.upper() == "GET":
            r = requests.get(url, params=params or {}, headers=headers, timeout=30)
        else:
            r = requests.post(url, data=params or {}, headers=headers, timeout=60)
    except requests.ConnectTimeout:
        raise ValueError("VIP Seller Hub API not reachable (timeout)")
    except requests.ConnectionError:
        raise ValueError("VIP Seller Hub API not reachable - check the Base URL")
    except requests.Timeout:
        raise ProvUnknown("The VIP Seller Hub API took too long to answer")
    try:
        j = r.json()
    except ValueError:
        raise ValueError("VIP Seller Hub API HTTP %s (not JSON) - check the Base URL" % r.status_code)
    if not isinstance(j, dict):
        raise ValueError("VIP Seller Hub API HTTP %s (unexpected answer)" % r.status_code)
    err = str(j.get("error") or j.get("message") or "")[:150]
    if r.status_code == 401:
        raise ValueError(err or "Token invalid or revoked")
    if r.status_code == 403:
        raise ValueError(err or "Forbidden (IP not allowed?)")
    if r.status_code == 423:
        raise ValueError(err or "Key cap reached")
    if r.status_code == 429:
        if not _retried:
            ra = r.headers.get("Retry-After")
            time.sleep(min(20, max(1, int(ra))) if ra and ra.isdigit() else 5)
            return vsh_call(endpoint, params, method, _retried=True)
        raise ValueError(err or "Rate limit reached - try again in a minute")
    if r.status_code >= 500:
        raise ValueError("Server error %s: %s" % (r.status_code, err or "try again"))
    if j.get("success") is False or j.get("ok") is False:
        raise ValueError(err or "Request failed")
    return j


def _first_num(d, keys):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            try:
                return float(str(d[k]).replace(",", "").strip())
            except ValueError:
                pass
    return None


def vsh_status():
    """Connect test = balance.php -> remembered in settings."""
    raw = None
    try:
        raw = vsh_call("balance.php")
        d = raw.get("data") if isinstance(raw.get("data"), dict) else raw
        bal = _first_num(d, ("balance", "wallet", "credits", "credit", "amount"))
        if bal is None:
            bal = _first_num(raw, ("balance", "wallet", "credits", "credit", "amount"))
        st = dict(ok=True, balance=bal if bal is not None else 0.0, has_bal=bal is not None, msg="Connect successful",
                  cur=str((d.get("currency") if isinstance(d, dict) else "") or ""))
    except Exception as e:
        st = dict(ok=False, msg=str(e)[:150])
    st["ts"] = int(time.time())
    st["raw"] = json.dumps(raw, ensure_ascii=False)[:1500] if raw is not None else ""
    set_setting("vsh_status", json.dumps(st))
    return st


def _vsh_product_list(raw):
    """Accept data.products/products and common API response wrappers."""
    if isinstance(raw, list):
        return raw
    if not isinstance(raw, dict):
        return []
    for node in (raw.get("data"), raw.get("result"), raw.get("response"), raw):
        if isinstance(node, list):
            return node
        if isinstance(node, dict):
            for key in ("products", "items", "list", "catalog"):
                value = node.get(key)
                if isinstance(value, list):
                    return value
            for key in ("data", "result", "response"):
                nested = node.get(key)
                if isinstance(nested, dict):
                    for list_key in ("products", "items", "list", "catalog"):
                        value = nested.get(list_key)
                        if isinstance(value, list):
                            return value
    return []


def _vsh_variants(product):
    for key in ("variants", "plans", "options", "durations", "items"):
        value = product.get(key)
        if isinstance(value, list) and value:
            return value
    if any(product.get(k) not in (None, "") for k in ("id", "variant_id", "plan_id")):
        return [product]
    return []


def vsh_load_catalog(refresh=False):
    """Load every VIP Seller Hub product/variant; retain provider IDs verbatim."""
    if not refresh:
        try:
            cached = json.loads(get_setting("vsh_catalog"))
            if isinstance(cached, dict) and isinstance(cached.get("products"), list) and cached.get("products"):
                return cached
        except (ValueError, TypeError):
            pass
    raw = vsh_call("products.php")
    rate = vsh_rate()
    groups, by_name = [], {}      # v18.8: one card per PRODUCT (hack) - plans of the same product are merged together
    for n, p in enumerate(_vsh_product_list(raw), 1):
        if not isinstance(p, dict):
            continue
        variants = _vsh_variants(p)
        flat = len(variants) == 1 and variants[0] is p          # the API sent every plan as its own row
        if flat:
            gname = _vsh_flat_product_name(p) or "Product %s" % (p.get("product_id") or p.get("id") or n)
        else:
            gname = str(p.get("name") or p.get("title") or p.get("product_name") or
                        p.get("product") or "Product %s" % (p.get("id") or n)).strip()
        plans = []
        for v in variants:
            if not isinstance(v, dict):
                continue
            raw_id = v.get("variant_id", v.get("plan_id", v.get("id")))
            if raw_id in (None, ""):
                continue
            vid = str(raw_id).strip()
            if not vid:
                continue
            price = _first_num(v, ("price", "cost", "rate", "amount", "price_inr",
                                    "reseller_price", "selling_price", "base_price", "price_usd", "usd_price", "cost_usd"))
            if price is None:
                price = _first_num(p, ("price", "cost", "rate", "amount")) or 0.0
            if flat:
                raw_duration = (v.get("variant_name") or v.get("duration") or v.get("validity") or v.get("label") or
                                v.get("plan_name") or v.get("name") or v.get("title") or ("Variant %s" % vid))
            else:
                raw_duration = (v.get("name") or v.get("title") or v.get("duration") or
                                v.get("label") or v.get("validity") or ("Variant %s" % vid))
            vdays, vhours, vname = duration_parts(raw_duration, v)
            bala = bool(v.get("is_balamod", v.get("balamod", False)))
            mode = str(v.get("api_version_mode") or v.get("mode") or "") if bala else ""
            stock = v.get("stock", v.get("available", v.get("in_stock")))
            avail = True if stock in (None, "") else (str(stock).lower() not in ("0", "false", "no", "out", "unavailable"))
            plans.append(dict(plan_id=vid, name=vname, days=vdays, hours=vhours, price=round(price * rate, 2),
                              api_price=price, available=avail, balamod=bala, mode=mode))
        if plans:
            key = gname.lower()
            if key in by_name:                              # same hack again -> add its plans to the same card
                have = {x["plan_id"] for x in by_name[key]["plans"]}
                by_name[key]["plans"].extend(x for x in plans if x["plan_id"] not in have)
            else:
                g = dict(product_id="g%d" % (len(groups) + 1), name=gname, plans=plans)
                by_name[key] = g
                groups.append(g)
    obj = dict(ts=int(time.time()), products=groups, product_count=len(groups),
               variant_count=sum(len(x["plans"]) for x in groups),
               raw_preview=(json.dumps(raw, ensure_ascii=False)[:3500] if not groups else ""))
    set_setting("vsh_catalog", json.dumps(obj))
    api_mark_seen("vsh", obj)
    return obj


_DUR_TAIL = re.compile(r"[\s\-\|:/,(\[]*(\d+\s*(hours?|hrs?|h|days?|d|weeks?|w|months?|mo|years?|yrs?|y)\b|life\s*time|lifetime)[)\]\s]*$", re.I)


def _vsh_flat_product_name(p):
    """Product (hack) name of a plan row that was sent on its own."""
    for k in ("product_name", "product_title", "game_name", "group", "category"):
        v = p.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    v = p.get("product")
    if isinstance(v, dict):
        v = v.get("name") or v.get("title")
    if isinstance(v, str) and v.strip():
        return v.strip()
    nm = str(p.get("name") or p.get("title") or "").strip()
    cut = _DUR_TAIL.sub("", nm).strip(" -|:/,")          # "XYZ Hack - 7 Days" -> "XYZ Hack"
    return cut or nm


# ---- LICENSE API (licensepanel.shop style: header X-API-Key, GET /api/v1/connect | balance | products?ids=1,4, POST /api/v1/purchase)
def lic_base():
    return (get_setting("lic_base") or "").strip().rstrip("/")


def lic_token():
    return (get_setting("lic_token") or "").strip()


def lic_rate():
    """Multiplier applied to the prices of this API (1 = prices are already in INR)."""
    r = num(get_setting("lic_rate", "1"), 1.0)
    return r if r > 0 else 1.0


def lic_markups():
    mr, mu = markups()
    return (max(num(get_setting("lic_markup_reseller", "%g" % mr), mr), 0.0),
            max(num(get_setting("lic_markup_user", "%g" % mu), mu), 0.0))


def lic_ids():
    """Product IDs the admin wants to see (empty list = ALL products)."""
    out = []
    for x in re.split(r"[\s,;]+", get_setting("lic_ids") or ""):
        if x.isdigit() and int(x) not in out:
            out.append(int(x))
    return out


def lic_visible(cat):
    """Products of a catalog that match the Product IDs the admin typed (nothing typed = all products)."""
    ids = {str(i) for i in lic_ids()}
    prods = (cat or {}).get("products") or []
    return [p for p in prods if str(p.get("product_id")) in ids] if ids else list(prods)


def lic_call(path, params=None, method="GET", body=None, _retried=False):
    """Call the License API. Never retries a purchase; a timeout after the POST is reported as ProvUnknown."""
    tok, base = lic_token(), lic_base()
    if not base:
        raise ValueError("Server link not set (Admin > License API)")
    if not tok:
        raise ValueError("API token not set (Admin > License API)")
    headers = {"X-API-Key": tok, "Accept": "application/json"}
    try:
        if method.upper() == "GET":
            r = requests.get(base + path, params=params or {}, headers=headers, timeout=30)
        else:
            r = requests.post(base + path, json=body or {}, headers=headers, timeout=90)
    except requests.ConnectTimeout:
        raise ValueError("License API not reachable (timeout) - check the server link")
    except requests.ConnectionError:
        raise ValueError("License API not reachable - check the server link")
    except requests.Timeout:
        if method.upper() == "GET":
            raise ValueError("The License API took too long to answer")
        raise ProvUnknown("The License API took too long to answer")
    try:
        j = r.json()
    except ValueError:
        raise ValueError("License API HTTP %s (not JSON) - check the server link" % r.status_code)
    if not isinstance(j, dict):
        raise ValueError("License API HTTP %s (unexpected answer)" % r.status_code)
    err = str(j.get("error") or j.get("message") or "")[:150]
    if r.status_code == 401:
        raise ValueError(err or "Token invalid or revoked")
    if r.status_code == 403:
        raise ValueError(err or "Forbidden (IP not allowed?)")
    if r.status_code == 429:
        if not _retried and method.upper() == "GET":
            time.sleep(5)
            return lic_call(path, params, method, body, _retried=True)
        raise ValueError(err or "Rate limit reached - try again in a minute")
    if r.status_code >= 500:
        raise ValueError("Server error %s: %s" % (r.status_code, err or "try again"))
    return j


def lic_status():
    """Connect test = GET /api/v1/connect -> remembered in settings."""
    raw = None
    try:
        raw = lic_call("/api/v1/connect")
        if not raw.get("connected"):
            raise ValueError(str(raw.get("message") or raw.get("error") or "Not connected")[:150])
        bal = _first_num(raw, ("balance",))
        if bal is None:
            bal = _first_num(lic_call("/api/v1/balance"), ("balance",))
        st = dict(ok=True, balance=bal if bal is not None else 0.0, has_bal=bal is not None, msg="Connect successful",
                  cur="INR", username=str(raw.get("username") or ""))
    except Exception as e:
        st = dict(ok=False, msg=str(e)[:150])
    st["ts"] = int(time.time())
    st["raw"] = json.dumps(raw, ensure_ascii=False)[:1500] if raw is not None else ""
    set_setting("lic_status", json.dumps(st))
    return st


def lic_load_catalog(refresh=False):
    """Products of the License API (GET /api/v1/products, optionally only the IDs saved in lic_ids). Cached in settings."""
    if not refresh:
        try:
            cached = json.loads(get_setting("lic_catalog"))
            if isinstance(cached, dict) and isinstance(cached.get("products"), list) and cached.get("products"):
                return cached
        except (ValueError, TypeError):
            pass
    raw = lic_call("/api/v1/products")          # always the FULL list: stock / price checks of imported plans need it
    if raw.get("success") is False or raw.get("ok") is False:
        raise ValueError(str(raw.get("error") or raw.get("message") or "Request failed")[:150])
    rate = lic_rate()
    groups = []
    for n, p in enumerate(raw.get("products") or [], 1):
        if not isinstance(p, dict):
            continue
        pid = p.get("product_id", p.get("id", n))
        gname = str(p.get("name") or p.get("product_name") or "Product %s" % pid).strip()
        plans = []
        for v in p.get("plans") or []:
            if not isinstance(v, dict) or v.get("plan_id", v.get("id")) in (None, ""):
                continue
            vid = str(v.get("plan_id", v.get("id"))).strip()
            api_price = _first_num(v, ("price", "cost", "amount")) or 0.0
            vdays, vhours, vname = duration_parts(v.get("name") or v.get("duration") or ("Plan %s" % vid), v)
            stock = v.get("stock", v.get("available", v.get("in_stock")))
            avail = True if stock in (None, "") else (str(stock).lower() not in ("0", "false", "no", "out", "unavailable"))
            plans.append(dict(plan_id=vid, name=vname, days=vdays, hours=vhours, price=round(api_price * rate, 2),
                              api_price=api_price, available=avail))
        if plans:
            groups.append(dict(product_id=str(pid), name=gname, plans=plans))
    obj = dict(ts=int(time.time()), products=groups, product_count=len(groups),
               variant_count=sum(len(x["plans"]) for x in groups),
               raw_preview=(json.dumps(raw, ensure_ascii=False)[:3500] if not groups else ""))
    set_setting("lic_catalog", json.dumps(obj))
    api_mark_seen("lic", obj)
    return obj


def lic_generate_key(plan_id, idem=""):
    """Buy exactly ONE key (POST /api/v1/purchase). Never retried: a timeout = outcome unknown (ProvUnknown)."""
    try:
        pid = int(str(plan_id).strip())
    except ValueError:
        pid = str(plan_id).strip()
    r = lic_call("/api/v1/purchase", method="POST", body={"plan_id": pid})
    if not r.get("success"):
        raise ValueError(str(r.get("error") or r.get("message") or "failed")[:150])
    key = r.get("key")
    if isinstance(key, str) and key.strip():
        return key.strip()
    key = _extract_vsh_key(r)
    if not key:
        raise ValueError("License API did not return a key. Raw response: %s" % json.dumps(r, ensure_ascii=False)[:180])
    return key


# ---- ELITE API (EliteHaxX reseller API: header X-API-Key = ehx_..., GET /me | /products, POST /accounts with Idempotency-Key)
def elite_base():
    b = (get_setting("elite_base") or "").strip().rstrip("/")
    if b and not re.search(r"/api/v1$", b):
        b += "/api/v1"
    return b


def elite_token():
    return (get_setting("elite_token") or "").strip()


def elite_call(method, path, data=None, idem=None, _retried=False):
    """Call the EliteHaxX API. A purchase may be retried ONCE with the same Idempotency-Key (it can never charge twice)."""
    base, tok = elite_base(), elite_token()
    if not base:
        raise ValueError("Server link not set (Admin > Elite API)")
    if not tok:
        raise ValueError("API token not set (Admin > Elite API)")
    headers = {"Accept": "application/json", "Content-Type": "application/json", "X-API-Key": tok}
    if idem:
        headers["Idempotency-Key"] = idem
    try:
        r = requests.request(method.upper(), base + path, headers=headers,
                             json=data if data else None, timeout=30 if method.upper() == "GET" else 60)
    except requests.ConnectTimeout:
        raise ValueError("Elite API not reachable (timeout) - check the server link")
    except requests.ConnectionError:
        raise ValueError("Elite API not reachable - check the server link")
    except requests.Timeout:
        if idem and not _retried:
            return elite_call(method, path, data, idem, _retried=True)
        if method.upper() == "GET":
            raise ValueError("The Elite API took too long to answer")
        raise ProvUnknown("The Elite API took too long to answer")
    try:
        j = r.json()
    except ValueError:
        j = {}
    if not isinstance(j, dict):
        j = {}
    if r.status_code < 200 or r.status_code >= 300:
        msg = str(j.get("message") or j.get("error") or "")[:150]
        if r.status_code == 401:
            msg = msg or "API key is wrong, expired or revoked"
        elif r.status_code == 403:
            msg = msg or "API key has no permission (needs profile.read, catalog.read, accounts.write)"
        elif r.status_code == 422:
            msg = msg or "Invalid details or balance too low"
        if r.status_code >= 500 and idem and not _retried:
            time.sleep(2)
            return elite_call(method, path, data, idem, _retried=True)
        raise ValueError("Elite API %s: %s" % (r.status_code, msg or "request failed"))
    if not j:
        raise ValueError("Elite API HTTP %s (not JSON) - check the server link" % r.status_code)
    return j


def elite_status():
    """Connect test = GET /me -> balance in Coins (balance_minor / 100). Remembered in settings."""
    raw = None
    try:
        raw = elite_call("GET", "/me")
        u = raw.get("user") if isinstance(raw.get("user"), dict) else raw
        bm = _first_num(u, ("balance_minor",))
        bal = bm / 100.0 if bm is not None else _first_num(u, ("balance", "coins"))
        st = dict(ok=True, balance=bal if bal is not None else 0.0, has_bal=bal is not None, msg="Connect successful",
                  cur="Coins", username=str(u.get("username") or u.get("name") or u.get("email") or ""))
    except Exception as e:
        st = dict(ok=False, msg=str(e)[:150])
    st["ts"] = int(time.time())
    st["raw"] = json.dumps(raw, ensure_ascii=False)[:1500] if raw is not None else ""
    set_setting("elite_status", json.dumps(st))
    return st


def elite_load_catalog(refresh=False):
    """GET /products -> cached {products:[{product_id, name, plans:[{plan_id, name, price, available}]}]}."""
    if not refresh:
        try:
            cached = json.loads(get_setting("elite_catalog"))
            if isinstance(cached, dict) and cached.get("products"):
                return cached
        except (ValueError, TypeError):
            pass
    raw = elite_call("GET", "/products")
    groups = []
    for n, p in enumerate(raw.get("data") or raw.get("products") or [], 1):
        if not isinstance(p, dict) or p.get("id") in (None, ""):
            continue
        plans = []
        for v in p.get("plans") or []:
            if not isinstance(v, dict) or v.get("id") in (None, ""):
                continue
            pm = _first_num(v, ("price_minor", "cost_minor"))
            price = pm / 100.0 if pm is not None else (_first_num(v, ("price", "cost", "coins")) or 0.0)
            act = v.get("active", True)
            plans.append(dict(plan_id=str(v["id"]), name=str(v.get("name") or v["id"]), price=round(price, 2),
                              available=bool(act) and str(act).lower() not in ("0", "false", "no")))
        groups.append(dict(product_id=str(p["id"]), name=str(p.get("name") or "Product %s" % n).strip(), plans=plans))
    obj = dict(ts=int(time.time()), products=groups, product_count=len(groups),
               variant_count=sum(len(x["plans"]) for x in groups),
               raw_preview=(json.dumps(raw, ensure_ascii=False)[:3500] if not groups else ""))
    set_setting("elite_catalog", json.dumps(obj))
    return obj


def elite_product_of(plan_id):
    """The product that owns this plan (the API needs both ids, you only type the plan id)."""
    for refresh in (False, True):
        cat = elite_load_catalog(refresh=refresh)
        for p in cat.get("products", []):
            if any(str(x["plan_id"]) == str(plan_id) for x in p.get("plans") or []):
                return p["product_id"]
    raise ValueError("Elite plan ID not found in the Elite API product list - check the Plan ID")


def elite_generate_key(plan_id, idem):
    """Buy ONE key (POST /accounts). Same Idempotency-Key on the retry, so it can never charge twice."""
    pid = elite_product_of(plan_id)
    r = elite_call("POST", "/accounts", {"product_id": pid, "plan_id": str(plan_id), "count": 1}, idem=idem)
    accs = r.get("accounts") or r.get("data") or []
    key = accs[0].get("key") if accs and isinstance(accs[0], dict) else None
    if not (isinstance(key, str) and key.strip()):
        key = _extract_vsh_key(r)
    if not key:
        raise ValueError("Elite API did not return a key. Raw response: %s" % json.dumps(r, ensure_ascii=False)[:180])
    return key.strip()


# ---- v18.8: NEW hacks on top. The first time a product / plan is seen from an API is remembered.
NEW_SECS = 3 * 86400          # a product / plan is shown as NEW for 3 days after it first appears


def api_seen(src):
    try:
        d = json.loads(get_setting("%s_seen" % src) or "{}")
        return d if isinstance(d, dict) else {}
    except (ValueError, TypeError):
        return {}


def api_mark_seen(src, cat):
    """Remember when every product / plan of a freshly loaded catalog was seen for the first time."""
    try:
        prods = (cat or {}).get("products") or []
        if not prods:
            return
        d = api_seen(src)
        first = not d.get("init")                       # very first list: nothing is "new"
        ps, vs = d.setdefault("p", {}), d.setdefault("v", {})
        now, changed = int(time.time()), first
        for p in prods:
            k = (p.get("name") or "").strip().lower()
            if k and k not in ps:
                ps[k] = 0 if first else now
                changed = True
            for pl in p.get("plans") or []:
                v = str(pl.get("plan_id"))
                if v not in vs:
                    vs[v] = 0 if first else now
                    changed = True
        if changed:
            d["init"] = 1
            set_setting("%s_seen" % src, json.dumps(d))
    except Exception as e:
        print("[seen] %s" % e)


def api_new_sort(src, groups):
    """Mark NEW products / plans and put them at the very top (newest first)."""
    d, now = api_seen(src), time.time()
    ps, vs = d.get("p", {}), d.get("v", {})
    for g in groups:
        t = int(ps.get(g["name"].strip().lower()) or 0)
        g["new"] = bool(t and now - t < NEW_SECS)
        g["new_ts"] = t
        newest = 0
        for pl in g["plans"]:
            pt = int(vs.get(str(pl["pid"])) or 0)
            pl["new"] = bool(pt and now - pt < NEW_SECS)
            if pl["new"]:
                newest = max(newest, pt)
        g["new_plans"] = sum(1 for pl in g["plans"] if pl["new"])
        g["sort_ts"] = t if g["new"] else newest
    groups.sort(key=lambda g: (0 if g["new"] else 1 if g["new_plans"] else 2, -g["sort_ts"]))
    return groups


def is_hour_plan(dur):
    """True for durations like '1 Hour', '2 Hours', '3hr', '6 h'."""
    return bool(re.search(r"\d\s*(hours?|hrs?|h)\b", (dur or "").lower()))


def parse_hours(text):
    """Number of hours if the duration is an hour plan ('1 Hour', '3hr', '6 h'), else 0."""
    m = re.search(r"(\d+)\s*(hours?|hrs?|h)\b", (text or "").lower())
    return int(m.group(1)) if m else 0


def parse_days(text):
    s = (text or "").lower()
    if "life" in s:
        return 3650
    m = re.search(r"(\d+)\s*(hour|hr|h\b|day|d\b|week|w\b|month|mo|year|yr|y\b)?", s)
    if not m:
        return 1
    n, u = int(m.group(1)), (m.group(2) or "day")
    if u.startswith("h"):
        return max(1, -(-n // 24))
    if u.startswith("w"):
        return max(1, n * 7)
    if u.startswith("mo"):
        return max(1, n * 30)
    if u.startswith("y"):
        return max(1, n * 365)
    return max(1, n)


def duration_parts(label, raw=None):
    """Return (days, hours, display_name), preserving hour-based provider plans."""
    raw = raw if isinstance(raw, dict) else {}
    text = str(label or "").strip()
    unit = str(raw.get("duration_unit") or raw.get("validity_unit") or raw.get("unit") or raw.get("period_unit") or "").lower()
    explicit_hours = raw.get("duration_hours", raw.get("validity_hours", raw.get("hours")))
    explicit_days = raw.get("duration_days", raw.get("validity_days", raw.get("days")))
    hours = parse_hours(text)
    if not hours and explicit_hours not in (None, ""):
        try: hours = max(0, int(float(explicit_hours)))
        except (TypeError, ValueError): pass
    if not hours and unit in ("hour", "hours", "hr", "hrs", "h"):
        value = raw.get("duration", raw.get("validity", raw.get("duration_value", raw.get("period", ""))))
        try: hours = max(0, int(float(value)))
        except (TypeError, ValueError): hours = parse_days(str(value))
    if hours > 0:
        return max(1, -(-hours // 24)), hours, (text if is_hour_plan(text) else plan_label(1, hours))
    days = 0
    if explicit_days not in (None, ""):
        try: days = max(1, int(float(explicit_days)))
        except (TypeError, ValueError): pass
    if not days: days = parse_days(text)
    if not text or text.isdigit():
        text = plan_label(days, 0)
    return days, 0, text


def _extract_vsh_key(payload):
    """Extract a generated key from common VIP Seller Hub response envelopes."""
    key_names = ("key", "license_key", "license", "generated_key", "access_key", "code")
    def walk(node, depth=0):
        if depth > 6:
            return None
        if isinstance(node, dict):
            for k in key_names:
                value = node.get(k)
                if isinstance(value, str) and value.strip():
                    return value.strip()
            for k in ("keys", "data", "result", "order", "response", "items"):
                if k in node:
                    found = walk(node[k], depth + 1)
                    if found:
                        return found
        elif isinstance(node, list):
            for item in node:
                found = walk(item, depth + 1)
                if found:
                    return found
        elif isinstance(node, str) and node.strip():
            return node.strip()
        return None
    return walk(payload)


def vsh_generate_key(variant_id, idem, meta=""):
    """Purchase exactly one VIP Seller Hub variant; never retry an ambiguous POST."""
    try:
        details = json.loads(meta) if meta else {}
    except (ValueError, TypeError):
        details = {}
    mode = str(details.get("mode") or "").lower()
    if mode == "v1":
        raise ValueError("This VIP Seller Hub variant requires the buyer's Android ID; this checkout does not collect it yet.")
    body = {"variant_id": str(variant_id), "quantity": 1}
    if mode == "both":
        body["api_version"] = "v2"
    try:
        raw = vsh_call("generate_key.php", body, "POST")
    except ProvUnknown:
        raise
    except requests.Timeout:
        raise ProvUnknown("VIP Seller Hub timed out after the purchase request; contact admin before retrying.")
    key = _extract_vsh_key(raw)
    if not key:
        raise ValueError("VIP Seller Hub did not return a key. Raw response: %s" %
                         json.dumps(raw, ensure_ascii=False)[:180])
    return key


def next_prod_pos():
    r = q("SELECT MAX(MAX(pos), MAX(id)) FROM products", one=True)
    return int(r[0] or 0) + 1


def renumber_products(ids):
    c = db()
    try:
        c.executemany("UPDATE products SET pos=? WHERE id=?", [(n, pid) for n, pid in enumerate(ids, 1)])
        c.commit()
    finally:
        c.close()


def catalog(rid, with_unl=False):
    """v18: built with 4 queries in total (was 2-3 queries PER PLAN -> very slow with 100 products)."""
    out = []
    user = role_of(rid) == "user"
    pro = role_of(rid) == "pro"
    en = {"tahir": api_enabled("tahir"), "vsh": api_enabled("vsh"), "lic": api_enabled("lic"), "elite": api_enabled("elite")}
    stock = {r[0]: r[1] for r in q("SELECT plan_id, COUNT(*) FROM stock WHERE used=0 GROUP BY plan_id")}
    me_ = q("SELECT parent_id FROM resellers WHERE id=?", (rid,), one=True)
    par = int(me_["parent_id"] or 0) if (me_ and not user) else 0          # sub-reseller: price = parent's price + his markup
    custom = {r[0]: r[1] for r in q("SELECT plan_id, price FROM custom_prices WHERE reseller_id=?", (par or rid,))}
    rules = sub_rules(rid) if par else {}
    sub_hid = {r[0] for r in q("SELECT product_id FROM sub_hidden WHERE child_id=?", (rid,))} if par else set()
    unl_set = set(unl_map(rid)) if with_unl else set()          # products this account has UNLIMITED access to right now
    by_prod = {}
    for pl in q("SELECT * FROM plans ORDER BY (CASE WHEN hours>0 THEN hours*3600 ELSE days*86400 END), id"):
        by_prod.setdefault(pl["product_id"], []).append(pl)
    for p in q("SELECT * FROM products WHERE COALESCE(hidden,0)=0 ORDER BY (CASE WHEN pos>0 THEN pos ELSE id END), id"):
        if p["id"] in sub_hid:
            continue
        plans = []
        for pl in by_prod.get(p["id"], []):
            src = (pl["prov_src"] or "").lower()
            if pl["mode"] == "provider" and (src not in ("tahir", "vsh", "lic", "elite") or not en.get(src, True)) and not stock.get(pl["id"], 0):
                continue
            gone = pl["mode"] == "provider" and not stock.get(pl["id"], 0) and aiextra.out_of_stock(src, pl["prov_pid"])
            if pro:
                price, cst = prousd.price(rid, pl["id"]), False
                if price is None:
                    continue
            elif user:
                price, cst = (custom[pl["id"]], True) if pl["id"] in custom else (user_price_of(pl), False)
            elif par:
                price, cst = sub_apply(custom.get(pl["id"], pl["price"]), rules, pl["id"], p["id"]), False
            elif pl["id"] in custom:
                price, cst = custom[pl["id"]], True
            else:
                price, cst = pl["price"], False
            list_price = price
            if p["id"] in unl_set:
                price = 0.0
            plans.append(dict(id=pl["id"], name=pl["name"], days=pl["days"], hours=pl["hours"] or 0, price=price, custom=cst,
                              list_price=list_price, unl=(p["id"] in unl_set),
                              mode="stock" if gone else (pl["mode"] or "random"), stock=stock.get(pl["id"], 0),
                              provider=""))  # provider name is hidden from customers
        icon = ("/picon/%d?v=%d" % (p["id"], p["icon_ver"] or 0)) if p["icon"] else ("/emoji/" + p["emoji_id"] if p["emoji_id"] else "")
        out.append(dict(id=p["id"], name=p["name"], plans=plans, icon=icon))
    return out


def _dig(obj, path):
    for part in [p for p in path.split(".") if p]:
        obj = obj[int(part)] if isinstance(obj, list) else obj[part]
    return obj


def fetch_external(pl):
    """Call the provider API configured on the plan and return the key text."""
    import requests
    rep = {"{days}": str(pl["days"]), "{hours}": str(pl["hours"] or 0), "{plan}": pl["name"], "{product}": pl["pname"]}

    def sub(t):
        for k, v in rep.items():
            t = t.replace(k, v)
        return t
    headers = json.loads(sub(pl["ext_headers"])) if (pl["ext_headers"] or "").strip() else {}
    body = json.loads(sub(pl["ext_body"])) if (pl["ext_body"] or "").strip() else None
    m = (pl["ext_method"] or "POST").upper()
    kw = dict(headers=headers, timeout=25)
    if m == "GET":
        kw["params"] = body
    else:
        kw["json"] = body
    r = requests.request(m, sub(pl["ext_url"]), **kw)
    if r.status_code >= 400:
        raise ValueError("Provider HTTP %s" % r.status_code)
    if (pl["ext_path"] or "").strip():
        val = _dig(r.json(), pl["ext_path"].strip())
    else:
        val = r.text.strip()
    if not val:
        raise ValueError("Provider returned no key")
    return str(val)


def credit_margin(c, parent_id, child_id, margin, note):
    """The extra amount a sub-reseller paid on top of his parent's price goes to the parent (after the key exists)."""
    if parent_id and margin > 0:
        c.execute("UPDATE resellers SET balance=balance+? WHERE id=?", (margin, parent_id))
        c.execute("INSERT INTO sub_log(parent_id,child_id,kind,amount,note,ts) VALUES(?,?,?,?,?,?)",
                  (parent_id, child_id, "margin", margin, note[:80], int(time.time())))


def acct_blocked(r, c=None):
    """True when a sub-reseller was banned by his parent, or his parent's own account is banned / deleted."""
    try:
        if int(r["sub_ban"] or 0):
            return True
        pid = int(r["parent_id"] or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        return False
    if not pid:
        return False
    sql = "SELECT active, deleted FROM resellers WHERE id=?"
    p = c.execute(sql, (pid,)).fetchone() if c is not None else q(sql, (pid,), one=True)
    return (not p) or (not p["active"]) or bool(p["deleted"])


def buy(rid, plan_id, via="panel"):
    c = sqlite3.connect(DB, timeout=20, isolation_level=None)
    c.row_factory = sqlite3.Row
    try:
        c.execute("BEGIN IMMEDIATE")
        r = c.execute("SELECT * FROM resellers WHERE id=?", (rid,)).fetchone()
        pl = c.execute("SELECT pl.*, pr.name pname, COALESCE(pr.hidden,0) product_hidden "
                       "FROM plans pl JOIN products pr ON pr.id=pl.product_id WHERE pl.id=?",
                       (plan_id,)).fetchone()
        if not r or not r["active"] or acct_blocked(r, c):
            raise ValueError("Account disabled")
        if not pl:
            raise ValueError("Plan not found")
        # Enforce visibility at purchase time too: a reseller bot may still
        # hold an old/cached plan_id after the product has been hidden.
        if int(pl["product_hidden"] or 0):
            raise ValueError("This product is hidden by the administrator and cannot be purchased.")
        parent_id, margin = 0, 0.0
        is_pro = r["role"] == "pro"
        wallet = "usd_balance" if is_pro else "balance"
        if is_pro:
            price = prousd.price(rid, plan_id, c)
            if price is None:
                raise ValueError("This plan is not available for your account.")
        elif (r["role"] or "reseller") == "user":
            cpu = c.execute("SELECT price FROM custom_prices WHERE reseller_id=? AND plan_id=?", (rid, plan_id)).fetchone()
            price = cpu["price"] if cpu else user_price_of(pl)
        elif int(r["parent_id"] or 0):                       # sub-reseller: parent's price + the markup his parent set
            parent_id = int(r["parent_id"])
            if c.execute("SELECT 1 FROM sub_hidden WHERE child_id=? AND product_id=?", (rid, pl["product_id"])).fetchone():
                raise ValueError("This product is not available for your account.")
            base = parent_price(parent_id, plan_id, pl["price"], c)
            price = sub_apply(base, sub_rules(rid, c), plan_id, pl["product_id"])
            margin = round(price - base, 2)
        else:
            cp = c.execute("SELECT price FROM custom_prices WHERE reseller_id=? AND plan_id=?", (rid, plan_id)).fetchone()
            price = cp["price"] if cp else pl["price"]
        unlimited = bool(unl_active(rid, pl["product_id"], c))
        if unlimited:                                         # UNLIMITED PASS: this product costs nothing while the pass is running
            price, margin = 0.0, 0.0
        if price > 0 and r[wallet] + 1e-9 < price:
            raise ValueError("Insufficient balance")
        now = int(time.time())
        mode, key = (pl["mode"] or "random"), None
        provider_src = (pl["prov_src"] or "").lower()
        # v19 part 11: STOCK FIRST. A Tahir / VIP Seller Hub / External-API plan that also has manual keys sells those keys first;
        # when they are finished the plan keeps selling from the API by itself (nothing to switch).
        stock_row = None
        if mode in ("provider", "api"):
            stock_row = c.execute("SELECT * FROM stock WHERE plan_id=? AND used=0 ORDER BY id LIMIT 1", (plan_id,)).fetchone()
        if mode == "provider" and not stock_row:
            if not pl["prov_pid"] or provider_src not in ("tahir", "vsh", "lic", "elite"):
                raise ValueError("This plan is not linked to a supported API. Re-import it from the provider.")
            if not api_enabled(provider_src):
                raise ValueError("%s API is currently OFF. Please choose another provider plan." %
                                 {"vsh": "VIP Seller Hub", "lic": "License", "elite": "Elite"}.get(provider_src, "Tahir"))
        if mode == "provider" and not stock_row and aiextra.out_of_stock(provider_src, pl["prov_pid"]):
            raise ValueError("Out of stock")
        if stock_row is not None:
            key = stock_row["key"]
            c.execute("UPDATE stock SET used=1, used_by=?, used_at=? WHERE id=?", (r["username"], now, stock_row["id"]))
            mode = "stock"                      # sold from manual stock: no API call, nothing to refund
        elif mode == "stock":
            row = c.execute("SELECT * FROM stock WHERE plan_id=? AND used=0 ORDER BY id LIMIT 1", (plan_id,)).fetchone()
            if not row:
                raise ValueError("Out of stock")
            key = row["key"]
            c.execute("UPDATE stock SET used=1, used_by=?, used_at=? WHERE id=?", (r["username"], now, row["id"]))
        elif mode == "random":
            pre = re.sub(r"[^A-Z0-9]", "", pl["pname"].upper())[:6] or "KEY"
            raw = secrets.token_hex(8).upper()
            key = pre + "-" + "-".join(raw[i:i + 4] for i in range(0, 16, 4))
        exp = now + plan_secs(pl)
        c.execute("UPDATE resellers SET %s=ROUND(%s-?,2) WHERE id=?" % (wallet, wallet), (price, rid))
        if is_pro:                      # reports keep rupees in price; usd keeps what the Pro really paid
            usd, price_inr = price, prousd.cents(price * prousd.rate(c))
        else:
            usd, price_inr = None, price
        if key:
            c.execute("INSERT INTO license_keys(reseller_id,product_name,plan_name,key,price,created,expires,via) "
                      "VALUES(?,?,?,?,?,?,?,?)", (rid, pl["pname"], pl["name"], key, price_inr, now, exp, via))
            c.execute("UPDATE license_keys SET usd=? WHERE id=last_insert_rowid()", (usd,))
            credit_margin(c, parent_id, rid, margin, "%s %s" % (pl["pname"], pl["name"]))
        c.execute("COMMIT")
    except Exception:
        try:
            c.execute("ROLLBACK")
        except Exception:
            pass
        c.close()
        raise
    if mode in ("api", "provider"):  # balance already reserved; refund if the provider fails
        try:
            if mode == "provider":
                idem = "rs-%s-%s-%s-%s" % (rid, plan_id, now, secrets.token_hex(4))
                if provider_src == "vsh":
                    key = vsh_generate_key(pl["prov_pid"], idem, pl["prov_meta"] or "")
                elif provider_src == "lic":
                    key = lic_generate_key(pl["prov_pid"], idem)
                elif provider_src == "elite":
                    key = elite_generate_key(pl["prov_pid"], idem)
                else:
                    key = prov_generate(pl["prov_pid"], idem)
            else:
                key = fetch_external(pl)
        except ProvUnknown as e:      # request may have gone through -> do NOT refund automatically
            c.close()
            aiextra.delivery_failed(r["username"], pl["pname"], pl["name"], price, e, False)
            raise ValueError("%s. Your balance was NOT refunded automatically because the key may still be created - please contact admin." % e)
        except Exception as e:
            c.execute("UPDATE resellers SET %s=ROUND(%s+?,2) WHERE id=?" % (wallet, wallet), (price, rid))
            c.close()
            extras.check_later(provider_src if mode == "provider" else "")
            aiextra.delivery_failed(r["username"], pl["pname"], pl["name"], price, e, True)
            raise ValueError("Provider error, balance refunded: %s" % str(e)[:120])
        c.execute("INSERT INTO license_keys(reseller_id,product_name,plan_name,key,price,created,expires,via) "
                  "VALUES(?,?,?,?,?,?,?,?)", (rid, pl["pname"], pl["name"], key, price_inr, now, exp, via))
        c.execute("UPDATE license_keys SET usd=? WHERE id=last_insert_rowid()", (usd,))
        credit_margin(c, parent_id, rid, margin, "%s %s" % (pl["pname"], pl["name"]))
        extras.check_later(provider_src if mode == "provider" else "")
    c.close()
    bal = q("SELECT %s FROM resellers WHERE id=?" % wallet, (rid,), one=True)[0]
    mark = prousd.USD.set(is_pro)
    try:
        notify_purchase(r, pl, price, bal, key, via)
    except Exception:
        pass
    finally:
        prousd.USD.reset(mark)
    fb_post_async(r, pl, key)           # v18.9: masked post to the customer feedback channel
    return dict(key=key, price=price, expires=exp, balance=bal, product=pl["pname"], plan=pl["name"], unlimited=unlimited)


# ---- payment gateway (FamPay style: /api/create_order.php + /api/verify.php)
DEFAULT_AMOUNTS = [200, 500, 1000, 1500, 2000, 2500]   # used until the admin sets his own list (Admin > Gateway)


def wallet_amounts():
    out = []
    for x in re.split(r"[,\s]+", get_setting("wallet_amounts", "")):
        if x.isdigit() and 1 <= int(x) <= 100000 and int(x) not in out:
            out.append(int(x))
    return out[:12] or list(DEFAULT_AMOUNTS)
_HTTP = requests.Session()


# ---- PAYMENT SYSTEM (sitepay.py): Paytm = your gateway (URL + API token), FamPay = Gmail + 16-letter app password + UPI ID.
# No API, no gateway link, no token, no webhook. Admin > Gateway: fill the account, choose which one is ON, Save & Connect.
import sitepay  # noqa: E402
sitepay.init(lambda k, d="": get_setting(k, d), lambda *a, **kw: q(*a, **kw), lambda: brand_name())


def gw_active():
    return sitepay.active() or "off"


def gw_is_ready():
    return sitepay.configured()


def parse_iso(v):
    try:
        from datetime import datetime
        return int(datetime.fromisoformat(str(v)).timestamp())
    except Exception:
        return 0


def qr_matrix(data):
    import qrcode
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=1, border=2)
    qr.add_data(data)
    qr.make(fit=True)
    return qr.get_matrix()


def qr_svg(data):
    """Simple black-on-white QR (same look for both gateways), made locally from the exact payment_uri: instant, nothing is sent anywhere."""
    m = qr_matrix(data)
    n = len(m)
    path = []
    for y, row in enumerate(m):
        x = 0
        while x < n:
            if row[x]:
                x0 = x
                while x < n and row[x]:
                    x += 1
                path.append("M%d %dh%dv1h-%dz" % (x0, y, x - x0, x - x0))
            else:
                x += 1
    return Markup('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" shape-rendering="crispEdges" role="img" aria-label="UPI QR">'
                  '<rect width="%d" height="%d" fill="#fff"/><path d="%s" fill="#000"/></svg>' % (n, n, n, n, "".join(path)))


def qr_png(data):
    from PIL import Image
    import io
    m = qr_matrix(data)
    n, k = len(m), 12
    im = Image.new("L", (n * k, n * k), 255)
    px = im.load()
    for y, row in enumerate(m):
        for x, v in enumerate(row):
            if v:
                for dy in range(k):
                    for dx in range(k):
                        px[x * k + dx, y * k + dy] = 0
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def safe_svg(uri):
    try:
        return qr_svg(uri) if uri else None
    except Exception as e:
        print("[qr] %s" % e)
        return None


def credit_topup(tid, d):
    """Add the money exactly once (safe even if several workers verify the same order)."""
    c = sqlite3.connect(DB, timeout=20, isolation_level=None)
    c.row_factory = sqlite3.Row
    try:
        c.execute("BEGIN IMMEDIATE")
        t = c.execute("SELECT * FROM topups WHERE id=?", (tid,)).fetchone()
        utr = str(d.get("utr"))
        done = (not t or t["status"] == "paid"
                or c.execute("SELECT 1 FROM topups WHERE utr=? AND id!=?", (utr, tid)).fetchone())
        try:
            paid_amt = float(d.get("amount") or t["amount"])
        except Exception:
            paid_amt = t["amount"] if t else 0
        if done or paid_amt + 0.001 < t["amount"]:
            c.execute("COMMIT")
            return False
        c.execute("UPDATE topups SET status='paid', utr=?, paid_at=? WHERE id=?", (utr, int(time.time()), tid))
        upgrade = t["purpose"] == "upgrade"
        unl_info = None
        if (t["purpose"] or "").startswith("unl:"):          # paid UNLIMITED PASS: the money does NOT go to the wallet, the pass starts
            unl_info = unl_grant_paid(c, t)
        if unl_info:
            pass
        elif upgrade:                                         # paid "Full Reseller Upgrade": becomes a reseller AND the paid amount is added to the wallet
            c.execute("UPDATE resellers SET role='reseller', otp_on=1 WHERE id=? AND role='user'", (t["reseller_id"],))
            prousd.credit(c, t["reseller_id"], t["amount"], tid)
            c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)", ("upg_%d" % t["reseller_id"], "1"))
            _SET_CACHE.clear()
        else:
            prousd.credit(c, t["reseller_id"], t["amount"], tid, fx_rate=(t["fx_rate"] if t["fx_rate"] else None),
                          usd_amount=(t["usd"] if t["usd"] else None))
        c.execute("COMMIT")
        try:
            rr = c.execute("SELECT * FROM resellers WHERE id=?", (t["reseller_id"],)).fetchone()
            if unl_info:
                notify_unl(rr, unl_info, t["amount"], "UPI (auto)")
            elif upgrade:
                notify_upgrade(rr, t["amount"])
            else:
                notify_topup(rr, t["amount"])
        except Exception:
            pass
        return True
    except Exception:
        try:
            c.execute("ROLLBACK")
        except Exception:
            pass
        return False
    finally:
        c.close()


# ---- v17.10: BINANCE PAY (USDT) - automatic 24/7 verification. Money is credited ONLY after a signed "Query Order" says PAID.
BN_BASE = "https://bpay.binanceapi.com"


def bn_conf():
    key = (get_setting("bn_key") or os.environ.get("BINANCE_PAY_KEY") or "").strip()
    sec = (get_setting("bn_secret") or os.environ.get("BINANCE_PAY_SECRET") or "").strip()
    try:
        rate = float(get_setting("bn_rate", "0") or 0)
    except ValueError:
        rate = 0.0
    return key, sec, rate


def bn_ready():
    key, sec, rate = bn_conf()
    return get_setting("bn_on", "0") == "1" and bool(key and sec) and rate > 0


class BnError(Exception):
    pass


def bn_call(path, body):
    key, sec, _ = bn_conf()
    if not key or not sec:
        raise BnError("Binance Pay is not set up (Admin > Gateway)")
    ts = str(int(time.time() * 1000))
    nonce = "".join(secrets.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789") for _ in range(32))
    raw = json.dumps(body, separators=(",", ":"))
    sig = hmac.new(sec.encode(), (ts + "\n" + nonce + "\n" + raw + "\n").encode(), hashlib.sha512).hexdigest().upper()
    try:
        r = _HTTP.post(BN_BASE + path, data=raw.encode(), timeout=20, headers={
            "Content-Type": "application/json", "BinancePay-Timestamp": ts, "BinancePay-Nonce": nonce,
            "BinancePay-Certificate-SN": key, "BinancePay-Signature": sig})
        j = r.json()
    except ValueError:
        raise BnError("Binance HTTP %s (not JSON)" % r.status_code)
    except requests.RequestException as e:
        raise BnError("Could not reach Binance: %s" % str(e)[:80])
    if not isinstance(j, dict) or j.get("status") != "SUCCESS":
        msg = (j.get("errorMessage") or j.get("code") or "error") if isinstance(j, dict) else "error"
        raise BnError("Binance: %s (code %s)" % (str(msg)[:100], j.get("code") if isinstance(j, dict) else "?"))
    return j.get("data") or {}


def bn_usdt(inr):
    """Rupee amount -> USDT to pay (rounded UP to cents). Rate = Rs per 1 USDT, set by the admin."""
    rate = bn_conf()[2]
    return max(math.ceil(float(inr) / rate * 100 - 1e-9) / 100.0, 0.01)


def bn_create(order_id, usdt):
    body = {"env": {"terminalType": "WEB"}, "merchantTradeNo": order_id, "orderAmount": round(float(usdt), 2), "currency": "USDT",
            "goods": {"goodsType": "02", "goodsCategory": "6000", "referenceGoodsId": "wallet", "goodsName": "Wallet balance"},
            "webhookUrl": request.host_url.rstrip("/").replace("http://", "https://", 1) + "/bnpay/webhook"}
    d = bn_call("/binancepay/openapi/v2/order", body)
    if not d.get("prepayId"):
        raise BnError("Binance did not return an order id")
    return dict(ref=str(d["prepayId"]), pay_uri=str(d.get("qrContent") or ""), qr_url=str(d.get("qrcodeLink") or ""),
                checkout=str(d.get("checkoutUrl") or d.get("universalUrl") or ""), pay_amount=float(usdt))


def bn_check(t):
    """{'utr','amount'} ONLY when Binance says PAID, currency is USDT and the paid amount covers the order."""
    try:
        d = bn_call("/binancepay/openapi/v2/order/query", {"merchantTradeNo": t["order_id"]})
    except BnError:
        return None
    st = str(d.get("status") or "").upper()
    if st in ("EXPIRED", "CANCELED", "ERROR") and t["status"] == "pending":
        q("UPDATE topups SET status='expired' WHERE id=? AND status='pending'", (t["id"],), commit=True)
    if st != "PAID" or str(d.get("merchantTradeNo") or t["order_id"]) != t["order_id"]:
        return None
    try:
        if str(d.get("currency") or "USDT").upper() != "USDT" or float(d.get("orderAmount")) + 0.0001 < float(t["pay_amount"]):
            return None
    except (TypeError, ValueError):
        return None
    tx = str(d.get("transactionId") or d.get("prepayId") or t["ref"]).strip()
    return {"utr": "BN:" + tx, "amount": t["amount"]}


@app.route("/bnpay/webhook", methods=["POST"])
def bn_webhook():
    """Binance calls this the moment a customer pays. Nothing in the body is trusted: the order is re-checked with a SIGNED query."""
    ip = request.remote_addr or "?"
    if rl_blocked("bnwh:" + ip, 120, 600):
        return jsonify(returnCode="FAIL", returnMessage="rate limit"), 429
    rl_hit("bnwh:" + ip)
    try:
        j = json.loads(request.get_data().decode("utf-8"))
        data = j.get("data")
        data = json.loads(data) if isinstance(data, str) else (data or {})
        oid = re.sub(r"[^A-Za-z0-9]", "", str(data.get("merchantTradeNo") or ""))[:40]
    except Exception:
        return jsonify(returnCode="SUCCESS", returnMessage=None)
    if oid:
        t = q("SELECT * FROM topups WHERE provider='binance' AND order_id=?", (oid,), one=True)
        if t:
            threading.Thread(target=check_topup, args=(t,), daemon=True, name="bn-webhook").start()
    return jsonify(returnCode="SUCCESS", returnMessage=None)


def check_topup(t):
    """Verify one top-up with the gateway; returns its status (pending / paid / expired)."""
    if t["status"] == "paid":
        return "paid"
    now = int(time.time())
    if t["status"] == "pending" and now > t["deadline"]:
        q("UPDATE topups SET status='expired' WHERE id=? AND status='pending'", (t["id"],), commit=True)
    elif t["status"] == "expired" and now - t["created"] > 3600:
        return "expired"
    if t["provider"] in ("paytm", "phonepe", "fampay", "binance") and not t["ref"]:
        return t["status"]
    if t["provider"] not in ("paytm", "phonepe", "fampay", "binance"):      # payment made with the removed old gateways: nothing to check any more
        return t["status"]
    q("UPDATE topups SET last_check=? WHERE id=?", (now, t["id"]), commit=True)
    d = bn_check(t) if t["provider"] == "binance" else sitepay.check(t)
    if d and credit_topup(t["id"], d):
        return "paid"
    return q("SELECT status FROM topups WHERE id=?", (t["id"],), one=True)["status"]


def topup_worker():
    """Keeps verifying pending payments for 5 minutes even if the customer left the page."""
    while True:
        try:
            now = int(time.time())
            for t in q("SELECT * FROM topups WHERE status='pending'"):
                if now > t["deadline"]:
                    q("UPDATE topups SET status='expired' WHERE id=? AND status='pending'", (t["id"],), commit=True)
                elif now - (t["last_check"] or 0) >= 5:
                    check_topup(t)
        except Exception:
            pass
        time.sleep(4)


@app.context_processor
def inject_unread():
    rid = session.get("rid")
    if not rid:
        return {}
    n = q("SELECT COUNT(*) FROM broadcasts b WHERE (b.reseller_id IS NULL OR b.reseller_id=?) "
          "AND b.created>=(SELECT created FROM resellers WHERE id=?) "
          "AND NOT EXISTS(SELECT 1 FROM broadcast_reads x WHERE x.broadcast_id=b.id AND x.reseller_id=?)",
          (rid, rid, rid), one=True)[0]
    return dict(unread=n)


def reseller_required(f):
    from functools import wraps

    @wraps(f)
    def w(*a, **k):
        if not session.get("rid"):
            return redirect("/login")
        r = q("SELECT * FROM resellers WHERE id=?", (session["rid"],), one=True)
        if not r or not r["active"] or r["deleted"] or acct_blocked(r):
            session.clear()
            return redirect("/login")
        if session.get("pwh") and session["pwh"] != pw_fp(r):     # password was changed elsewhere
            session.clear()
            return redirect("/login")
        if (r["role"] == "user" and not (r["tg_chat"] or "").strip() and link_required()
                and not request.path.startswith(LINK_OK)):          # users must link Telegram first (website -> bot)
            return redirect("/link-telegram")
        request.r = prousd.view(r)
        return f(*a, **k)
    return w


def reseller_only(f):
    """Same as reseller_required, but normal USER accounts are sent back to their dashboard."""
    from functools import wraps

    @wraps(f)
    @reseller_required
    def w(*a, **k):
        if request.r["role"] == "user":
            return redirect("/dashboard")
        return f(*a, **k)
    return w


def _adm_dev_ok():
    """Part 1: a device that the admin REMOVED (or that is not approved) is logged out on its next click."""
    try:
        if not (tg_token() and tg_admin()):
            return True                                   # device system not set up yet
        dev = request.cookies.get("rgd", "")
        d = q("SELECT id, status, last_login FROM adm_devices WHERE dev_id=?", (dev,), one=True) if dev else None
        if not (d and d["status"] == "approved"):
            return False
        if not d["last_login"]:                           # device approved before this update: start its login history now
            n_ = int(time.time())
            q("UPDATE adm_devices SET last_login=?, first_login=?, logins=1 WHERE id=?", (n_, n_, d["id"]), commit=True)
        return True
    except Exception:
        return True


def adm_mark_login(force=False):
    """Remember WHEN this device logged in as admin (shown in Admin > Devices)."""
    try:
        dev = request.cookies.get("rgd", "")
        if not re.fullmatch(r"[0-9a-f]{32}", dev or ""):
            return
        n_ = int(time.time())
        d = q("SELECT * FROM adm_devices WHERE dev_id=?", (dev,), one=True)
        if d:
            q("UPDATE adm_devices SET last_login=?, first_login=COALESCE(first_login,?), logins=COALESCE(logins,0)+1, last_seen=?"
              + (", status='approved'" if force else "") + " WHERE id=?", (n_, n_, n_, d["id"]), commit=True)
        elif force:
            q("INSERT INTO adm_devices(dev_id,label,ip,status,created,decided,last_seen,last_login,first_login,logins) VALUES(?,?,?,?,?,?,?,?,?,1)",
              (dev, ua_label(request.headers.get("User-Agent", "")), request.remote_addr, "approved", n_, n_, n_, n_, n_), commit=True)
    except Exception as e:
        print("[devices] mark login failed:", e)


def admin_required(f):
    from functools import wraps

    @wraps(f)
    def w(*a, **k):
        if not session.get("admin") or time.time() - session.get("admin_ts", 0) > ADMIN_TTL:
            session.pop("admin", None)                    # keep a half-finished login (adm_pre) alive
            session.pop("admin_ts", None)
            return redirect("/admin/wait" if admin_pre() else "/admin/login")
        if not _adm_dev_ok():                             # device removed / blocked by the admin -> logged out now
            session.pop("admin", None)
            session.pop("admin_ts", None)
            return redirect("/admin/login")
        return f(*a, **k)
    return w


def num(v, default=0.0):
    try:
        return float(str(v).strip())
    except Exception:
        return default


# ---------------------------------------------------------------- telegram + security helpers
def tg_token():
    """Panel (Admin > Telegram) wins. Render env var TG_BOT_TOKEN is only the fallback (e.g. after a free-disk wipe)."""
    return (get_setting("tg_token") or os.environ.get("TG_BOT_TOKEN") or TG_BOT_TOKEN or "").strip()


def tg_token_source():
    if get_setting("tg_token"):
        return "panel"
    return "env" if (os.environ.get("TG_BOT_TOKEN") or TG_BOT_TOKEN) else ""


def tg_admin():
    return str(get_setting("tg_admin") or os.environ.get("ADMIN_TG_ID") or TG_ADMIN_ID or "").strip()


def emoji_overrides():
    """{plain emoji: custom_emoji_id} picked in Admin > Telegram > Premium emoji picker."""
    try:
        d = json.loads(get_setting("emoji_map", "{}") or "{}")
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


# every emoji the bot uses in its messages (the picker lets you choose a premium emoji for each one)
EMOJI_ROLES = [("\u2705", "Done / Product"), ("\u274C", "Reject / Error"), ("\U0001F6D2", "Quantity"),
               ("\U0001F4B0", "Balance"), ("\U0001F4B8", "Paid / Amount"),
               ("\u23F1", "Validity"), ("\U0001F552", "Time"), ("\U0001F6AB", "Paid by / Warning"),
               ("\U0001F511", "Key"), ("\U0001F464", "Reseller"), ("\U0001F4F1", "Device"),
               ("\U0001F310", "IP"), ("\U0001F514", "Notification"), ("\U0001F513", "Login"),
               ("\U0001F510", "Login code"), ("\U0001F6A8", "Low balance"), ("\U0001F4B3", "Method"),
               ("\U0001F44B", "Welcome")]


_CLAIMS = []


def admin_pw_ok(pw):
    """Admin password check: the password saved from Admin > Admin Login (hashed), else the one in the code."""
    h = get_setting("admin_pw_hash")
    if h:
        try:
            return check_password_hash(h, pw)
        except Exception:
            return False
    return same(pw, ADMIN_PASS)


def load_admin_user():
    """Re-read the admin username from the database (at startup and after a backup restore)."""
    global ADMIN_USER
    ADMIN_USER = get_setting("admin_user") or CODE_ADMIN_USER


def claim_admin(chat_id, secret):
    """Bot command '/admin <admin password>' makes that Telegram chat the admin (device requests go there)."""
    now = time.time()
    _CLAIMS[:] = [t for t in _CLAIMS if now - t < 600]
    if len(_CLAIMS) >= 5 or get_setting("adm_linked") == "1":      # after the first verified login the chat ID can only be changed inside the panel (with a code)
        return False
    if admin_pw_ok(secret.strip()):
        set_setting("tg_admin", str(chat_id))
        return True
    _CLAIMS.append(now)
    return False


def esc(v):
    return _html.escape(str(v if v is not None else ""))


def money_txt(v):
    return ("$%.2f" % float(v or 0)) if prousd.USD.get() else CURRENCY + app.jinja_env.filters["money"](v)


def device_decision(did, approve):
    if did < 0:                                           # ADMIN device (callback id is -row id)
        row = q("SELECT * FROM adm_devices WHERE id=?", (-did,), one=True)
        if not row:
            return "Request not found"
        q("UPDATE adm_devices SET status=?, decided=? WHERE id=?", ("approved" if approve else "denied", int(time.time()), -did), commit=True)
        return "Approved: admin device" if approve else "Rejected: admin device"
    d = q("SELECT d.*, r.username FROM devices d JOIN resellers r ON r.id=d.reseller_id WHERE d.id=?", (did,), one=True)
    if not d:
        return "Request not found"
    q("UPDATE devices SET status=?, decided=? WHERE id=?", ("approved" if approve else "denied", int(time.time()), did),
      commit=True)
    return ("Approved: " if approve else "Rejected: ") + d["username"]


def tg_seen(chat_id, name, username):
    """Remember everybody who pressed /start in the bot, so the admin can link them with one click."""
    q("INSERT OR REPLACE INTO tg_seen(chat_id,name,username,ts) VALUES(?,?,?,?)",
      (str(chat_id), (name or "")[:60], (username or "")[:40], int(time.time())), commit=True)


def otp_global_on():
    """Master switch (Admin > Telegram). OFF = nobody needs a code (use it if the bot is not delivering yet)."""
    return get_setting("otp_global", "1") == "1"


def mask_id(tc):
    tc = str(tc or "")
    return ("•" * max(len(tc) - 4, 0) + tc[-4:]) if tc else ""


bot = tgbot.Bot(tg_token, tg_admin, device_decision, brand_name, claim_admin, tg_seen,
                packs=EMOJI_PACKS, prem_on=lambda: get_setting("prem_on", "1") == "1", get_overrides=emoji_overrides, on_link=None)
bot.on_chat = lambda chat, present=True: fb_chat_seen(chat, present)   # v18.9 feedback channel auto-detect


def ua_label(ua):
    ua = ua or ""
    os_ = next((n for k, n in (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"),
                               ("Mac OS", "macOS"), ("Linux", "Linux")) if k in ua), "Unknown OS")
    br = next((n for k, n in (("Edg/", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung Browser"),
                              ("Firefox", "Firefox"), ("Chrome", "Chrome"), ("Safari", "Safari")) if k in ua), "Browser")
    return "%s on %s" % (br, os_)


def inr(v):
    return "%s %s" % (money_txt(v), "USD" if prousd.USD.get() else "INR")


def purchase_text(pname, validity, price, bal, key, via, buyer=None):
    line = "\u2500" * 16
    extra = ("\n\U0001F464 Bought by: <b>%s</b>\n\U0001F4B0 Reseller Current Balance: <b>%s</b>\n"
             % (esc(buyer), inr(bal))) if buyer else "\n"
    return ("<blockquote>\u2705 <b>NEW PURCHASE ALERT</b></blockquote>\n%s\n"
            "\u2705 Product: <b>%s</b>\n\U0001F6D2 Quantity: 1\n\U0001F4B0 Wallet Balance: <b>%s</b>\n"
            "\u23F1 Validity: %s\n\U0001F4B8 Paid: <b>%s</b>\n\U0001F6AB Paid by: Wallet (%s)\n"
            "\U0001F552 Time: %s\n"
            "\U0001F511 Key Issued: <code>%s</code>%s%s"
            % (line, esc(pname), inr(bal), esc(validity), inr(price),
               "API" if via == "api" else "Panel", fmt(time.time()), esc(key), extra, line))


def low_text(bal, lim):
    line = "\u2500" * 16
    return ("<blockquote>\U0001F6A8 <b>LOW BALANCE ALERT</b></blockquote>\n%s\n"
            "\U0001F4B0 Wallet Balance: <b>%s</b>\n\U0001F6A8 Low balance limit: <b>%s</b>\n"
            "\U0001F4B0 Please add funds to your wallet to continue purchasing keys.\n%s"
            % (line, inr(bal), inr(lim), line))


def alerts_on(r):
    """True only when the admin turned alerts ON for this account AND a Telegram Chat ID is saved."""
    try:
        return bool(r["tg_alert"]) and bool((r["tg_chat"] or "").strip()) and r["notify"] != 0
    except (KeyError, IndexError, TypeError):
        return False


def low_limit(r):
    try:
        return 50 if r["low_bal"] is None else float(r["low_bal"])
    except (KeyError, IndexError, TypeError, ValueError):
        return 50


# ---- v18.9: CUSTOMER FEEDBACK CHANNEL (every delivered purchase is posted, masked, to your channel)
FB_OLD_DEFAULT = ("\U0001F5FF <b>NEW PURCHASE DELIVERED</b>\n"
                   "\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\n\n"
                   "<b>Buyer:</b> {buyer}\n<b>User ID:</b> {uid}\n\n"
                   "\U0001F6D2 <b>Product:</b> {product}\n<b>Plan:</b> {plan}\n<b>Quantity:</b> {qty}\n\n"
                   "<b>Key:</b> <code>{key}</code>\n\u2705 <b>Status:</b> Delivered Successfully\n\n"
                   "\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501")

FB_DEFAULT_TEXT = ("{e_title} <b>NEW PURCHASE DELIVERED</b>\n"
                   "\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\n\n"
                   "{e_buyer} <b>Buyer:</b> {buyer}\n{e_uid} <b>User ID:</b> {uid}\n\n"
                   "{e_product} <b>Product:</b> {product}\n{e_plan} <b>Plan:</b> {plan}\n{e_qty} <b>Quantity:</b> {qty}\n\n"
                   "{e_key} <b>Key:</b> <code>{key}</code>\n{e_status} <b>Status:</b> Delivered Successfully\n\n"
                   "\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501")
# one premium-emoji slot per place in the message: (slot, normal emoji shown when no premium ID is set, label)
FB_SLOTS = [("title", "\U0001F5FF", "Title (top line)"), ("buyer", "", "Buyer"), ("uid", "", "User ID"),
            ("product", "\U0001F6D2", "Product"), ("plan", "", "Plan"), ("qty", "", "Quantity"),
            ("key", "", "Key"), ("status", "\u2705", "Status")]


def fb_template():
    t = get_setting("fb_text", "")
    return FB_DEFAULT_TEXT if (not t.strip() or t.strip() == FB_OLD_DEFAULT.strip()) else t


def fb_slot(name, plain=False):
    fb = dict((a, b) for a, b, _ in FB_SLOTS).get(name, "")
    eid = (get_setting("fb_e_" + name, "") or "").strip()
    if plain or not eid.isdigit():
        return fb
    return '<tg-emoji emoji-id="%s">%s</tg-emoji>' % (eid, fb or "\u2B50")


def fb_chat_seen(chat, present=True):
    """called by the bot when it is added to / removed from a channel (or sees a channel post)"""
    try:
        d = json.loads(get_setting("fb_chats", "{}") or "{}")
        cid = str(chat.get("id"))
        if present:
            d[cid] = chat.get("title") or chat.get("username") or cid
        else:
            d.pop(cid, None)
        set_setting("fb_chats", json.dumps(d))
    except Exception:
        pass


def fb_detected():
    try:
        d = json.loads(get_setting("fb_chats", "{}") or "{}")
        return [(k, v) for k, v in d.items()] if isinstance(d, dict) else []
    except Exception:
        return []


def fb_target():
    """(chat, topic) to post in: what the admin typed; a private invite link cannot be used, so then the channel
    the bot was added to (detected automatically) is used when there is exactly one"""
    c, th = fb_dest(get_setting("fb_chat", ""))
    if c:
        return c, th
    det = fb_detected()
    return (det[0][0], None) if len(det) == 1 else (None, None)


_FB_TAGS = ("b", "i", "u", "s", "code", "pre", "blockquote")
_FB_TOK = re.compile("([\u2190-\u2BFF\u2600-\u27BF\U0001F000-\U0001FAFF\uFE0F\u200D]{1,8})?\\{(\\d{6,25})\\}")


def fb_mask_edge(s, front=1, back=1):
    """first letter + one * for every hidden letter + last letter (real value, only the middle is hidden)"""
    s = str(s or "").strip()
    if len(s) <= front + back:
        return s
    return s[:front] + "*" * (len(s) - front - back) + s[-back:]


def fb_mask_name(name):
    name = str(name or "").strip()
    pure = "".join(ch for ch in name if ch.isalnum())
    return fb_mask_edge(pure if pure else name)


def fb_dest(v):
    """channel / group / TOPIC link, @name, chat id, or 'chatid:topicid'  ->  (chat, topic_id or None)"""
    v = (v or "").strip()
    if not v:
        return None, None
    m = re.match(r"^(-?\d+):(\d+)$", v)
    if m:
        return m.group(1), m.group(2)
    if v.lstrip("-").isdigit():
        return v, None
    m = re.match(r"^(?:https?://)?(?:t|telegram)\.me/c/(\d+)(?:/(\d+))?", v, re.I)
    if m:
        return "-100" + m.group(1), m.group(2)
    m = re.match(r"^(?:https?://)?(?:t|telegram)\.me/([A-Za-z0-9_]{4,})(?:/(\d+))?(?:/\d+)?/?(?:\?.*)?$", v, re.I)
    if m and m.group(1).lower() not in ("joinchat", "c", "addlist"):
        return "@" + m.group(1), m.group(2)
    if re.match(r"^@[A-Za-z0-9_]{4,}$", v):
        return v, None
    return None, None


def fb_chat_id(v):
    return fb_dest(v)[0]


def fb_plan_text(pl):
    try:
        h = int(pl["hours"] or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        h = 0
    if h > 0:
        return "%d HOURS" % h
    try:
        return "%d DAYS" % max(int(pl["days"]), 1)
    except (KeyError, IndexError, TypeError, ValueError):
        return str(pl["name"])


def fb_render(buyer, uid, product, plan, key, plain=False):
    """template from Admin > Feedback -> Telegram HTML (premium emoji, masked values)"""
    tpl = fb_template()
    t = _html.escape(tpl, quote=False)
    for tg in _FB_TAGS:                                    # admin may use <b> <i> <u> <s> <code> <pre> <blockquote>
        t = t.replace("&lt;%s&gt;" % tg, "<%s>" % tg).replace("&lt;/%s&gt;" % tg, "</%s>" % tg)
    t = _FB_TOK.sub(lambda m: (m.group(1) or "\u2B50") if plain else
                    '<tg-emoji emoji-id="%s">%s</tg-emoji>' % (m.group(2), m.group(1) or "\u2B50"), t)
    if not plain:
        try:
            t = bot.premium(t)                             # normal emoji -> premium (Admin > Telegram picker)
        except Exception:
            pass
    vals = {"buyer": esc(fb_mask_name(buyer)), "uid": esc(fb_mask_edge(uid)), "product": esc(product),
            "plan": esc(plan), "qty": "1", "key": esc(fb_mask_edge(key))}

    def put(m):
        if m.group(1):
            return vals[m.group(1)]
        e = fb_slot(m.group(2), plain)
        return e + (m.group(3) if e else "")           # empty slot: no emoji and no leftover space
    return re.sub(r"\{(buyer|uid|product|plan|qty|key)\}|\{e_(title|buyer|uid|product|plan|qty|key|status)\}( ?)", put, t)


def fb_markup():
    un = (get_setting("fb_bot", "") or "").strip()
    if not un:
        try:
            un = (bot.me_cached() or {}).get("username", "")
        except Exception:
            un = ""
    un = re.sub(r"^(?:https?://)?(?:t|telegram)\.me/", "", un, flags=re.I).lstrip("@").split("?")[0].strip("/")
    if not un:
        return None
    b = {"text": get_setting("fb_btn", "") or "Buy Your Keys", "url": "https://t.me/" + un}
    eid = (get_setting("fb_btn_emoji", "") or "").strip()
    if eid.isdigit():
        b["icon_custom_emoji_id"] = eid
    return {"inline_keyboard": [[b]]}


def fb_send(buyer, uid, product, plan, key, test=False):
    """post to the feedback channel (waits for Telegram). -> (ok, message). Never raises."""
    try:
        if not test and get_setting("fb_on", "0") != "1":
            return False, "Feedback channel is OFF"
        chat, thread = fb_target()
        if not chat:
            msg = ("Channel not found. A private invite link (t.me/+...) cannot be used. Add the bot as ADMIN of the channel "
                   "(it is then detected automatically - see 'Detected channels' below), or type the chat ID -100... / a public @channel")
            set_setting("fb_last", msg)
            return False, msg
        text = fb_render(buyer, uid, product, plan, key)
        kb = fb_markup()
        base = dict(chat_id=chat, parse_mode="HTML", disable_web_page_preview=True)
        tries = [dict(text=text, reply_markup=kb) if kb else dict(text=text)]
        if kb:
            kb2 = {"inline_keyboard": [[{k: v for k, v in b.items() if k != "icon_custom_emoji_id"} for b in kb["inline_keyboard"][0]]]}
            tries.append(dict(text=text, reply_markup=kb2))
        tries.append(dict(text=fb_render(buyer, uid, product, plan, key, plain=True), **({"reply_markup": kb2} if kb else {})))
        err = ""
        for extra in tries:
            for th in ([thread, None] if thread else [None]):      # topic link that is not a topic -> post without it
                try:
                    p = dict(base, **extra)
                    if th:
                        p["message_thread_id"] = int(th)
                    bot.api("sendMessage", _timeout=10, **p)
                    msg = "Posted OK " + fmt(time.time()) + (" (topic %s)" % th if th else "")
                    set_setting("fb_last", msg)
                    return True, msg
                except Exception as e:
                    err = str(e)[:150]
                    if th and "thread" not in err.lower() and "topic" not in err.lower():
                        break
        low = err.lower()
        msg = "FAILED: " + err + (" -> add THIS bot (@%s, the bot of Admin > Telegram) as ADMIN of the channel with permission Post messages"
                                  % ((bot.me_cached() or {}).get("username", "?"))
                                  if any(w in low for w in ("chat not found", "forbidden", "rights", "not enough", "member")) else "")
        set_setting("fb_last", msg)
        return False, msg
    except Exception as e:
        return False, "error: " + str(e)[:150]


def fb_post_async(r, pl, key):
    """called after every delivered purchase - background thread, never blocks, never raises.
    The outcome is always written to 'Last result' (Admin > Feedback), so a missing post can be explained."""
    try:
        if get_setting("fb_on", "0") != "1":
            set_setting("fb_last", "Purchase at %s: NOT posted because the switch is OFF" % fmt(time.time()))
            return
        who = r["username"]
        uid = (r["tg_chat"] or "").strip() or str(r["id"])
        threading.Thread(target=fb_send, args=(who, uid, pl["pname"], fb_plan_text(pl), key),
                         daemon=True, name="fb-post").start()
    except Exception as e:
        try:
            set_setting("fb_last", "Purchase hook error: %s" % str(e)[:150])
        except Exception:
            pass


def notify_purchase(r, pl, price, bal, key, via):
    """Telegram 'NEW PURCHASE ALERT' (+ low balance alert) to the reseller. Never raises, never blocks.
    Every outcome (sent / skipped / error) is written to the delivery log (Admin > Telegram)."""
    who = r["username"]
    try:                                                # admin always gets a copy (+ who bought, current balance)
        adm = tg_admin()
        if adm:
            bot.send(adm, purchase_text(pl["pname"], validity_text(pl), price, bal, key, via, buyer=who),
                     what="admin purchase alert (%s)" % who)
    except Exception as e:
        bot._note(False, "-", "admin purchase alert (%s)" % who, "error: %s" % str(e)[:150])
    # v18: the reseller gets his own alert ONLY if the admin switched "Telegram alerts" ON for him (Admin > Resellers > Manage)
    try:
        if not alerts_on(r):
            return
        items = [(purchase_text(pl["pname"], validity_text(pl), price, bal, key, via, buyer=who), None)]
        lim = low_limit(r)
        if lim > 0 and bal < lim:                       # wallet is under the limit -> warn after every purchase
            items.append((low_text(bal, lim), None))
        bot.send_many(r["tg_chat"], items, what="purchase alert (%s)" % who)
    except Exception as e:
        import traceback
        traceback.print_exc()
        bot._note(False, "-", "purchase alert (%s)" % who, "error: %s" % str(e)[:150])


def notify_upgrade(r, amount):
    if not r:
        return
    try:
        if tg_admin():
            bot.send(tg_admin(), "<blockquote>\U0001F195 <b>FULL RESELLER UPGRADE</b></blockquote>\n\U0001F464 User: <b>%s</b> is now a RESELLER\n"
                                 "\U0001F4B8 Paid: <b>%s</b>\n\U0001F552 %s" % (esc(r["username"]), inr(amount), fmt(time.time())),
                     what="reseller upgrade (%s)" % r["username"])
    except Exception:
        pass


def notify_topup(r, amount, how="UPI (auto)"):
    """BALANCE ADDED: admin always gets a copy (who, how much, current balance); the reseller gets one too."""
    if not r:
        return
    who = r["username"]
    line = "\u2500" * 16
    adm = tg_admin()
    try:
        if adm:
            bot.send(adm, "<blockquote>\U0001F4B0 <b>BALANCE ADDED</b></blockquote>\n%s\n"
                          "\U0001F464 Reseller: <b>%s</b>\n\u2705 Added: <b>%s</b>\n"
                          "\U0001F4B0 Current Balance: <b>%s</b>\n\U0001F4B3 Method: %s\n\U0001F552 Time: %s\n%s"
                     % (line, esc(who), inr(amount), inr(r["balance"]), esc(how), fmt(time.time()), line),
                     what="admin balance alert (%s)" % who)
    except Exception as e:
        bot._note(False, "-", "admin balance alert (%s)" % who, "error: %s" % str(e)[:150])
    try:
        if not alerts_on(r):                     # v18: only for accounts the admin switched ON
            return
        bot.send(r["tg_chat"], "<blockquote>\U0001F4B0 <b>BALANCE ADDED</b></blockquote>\n%s\n"
                               "\U0001F464 User: <b>%s</b>\n\u2705 Added: <b>%s</b>\n\U0001F4B0 Current Balance: <b>%s</b>\n"
                               "\U0001F4B3 Method: %s\n\U0001F552 Time: %s\n%s"
                 % (line, esc(who), inr(amount), inr(r["balance"]), esc(how), fmt(time.time()), line),
                 what="balance added (%s)" % who)
    except Exception as e:
        bot._note(False, "-", "balance alert (%s)" % who, "error: %s" % str(e)[:150])


# ---- login protection
_FAILS = {}


def rl_blocked(key, limit=8, window=600):
    now = time.time()
    _FAILS[key] = [t for t in _FAILS.get(key, []) if now - t < window]
    return len(_FAILS[key]) >= limit


def rl_hit(key):
    _FAILS.setdefault(key, []).append(time.time())


def otp_hash(rid, code):
    return hmac.new(app.secret_key.encode(), ("%d:%s" % (rid, code)).encode(), hashlib.sha256).hexdigest()


_OTP_STATE = {}          # reseller id -> {"state": "sending"|"ok"|"fail", "err": str}


def send_otp(r, force=False):
    """Make a NEW random 6-digit code and send it to the reseller's Telegram IN THE BACKGROUND.
    The login page never waits for Telegram (so it can never freeze); the verification page shows the result."""
    now = int(time.time())
    o = q("SELECT * FROM otps WHERE reseller_id=?", (r["id"],), one=True)
    if o and not force and now - o["sent"] < 30 and o["exp"] > now:
        return                                           # a fresh code was just sent
    code = "%06d" % secrets.randbelow(1000000)
    q("INSERT OR REPLACE INTO otps(reseller_id,h,exp,tries,sent) VALUES(?,?,?,?,?)",
      (r["id"], otp_hash(r["id"], code), now + 300, 0, now), commit=True)
    st = {"state": "sending", "err": "", "ts": now}
    _OTP_STATE[r["id"]] = st
    if r["id"] == 0:                                     # ADMIN login code
        text = ("<blockquote>\U0001F510 <b>ADMIN LOGIN CODE</b></blockquote>\n\n"
                "Someone entered the correct admin password for <b>%s</b>.\n"
                "\U0001F4F1 %s\n\U0001F310 IP: <code>%s</code>\n\U0001F552 %s\n\n"
                "<blockquote><code>%s</code></blockquote>\n\n\u23F1 Expires in <b>5 minutes</b>.\n"
                "\U0001F6AB If this was NOT you, do not share the code - change the admin password."
                % (esc(brand_name()), esc(ua_label(request.headers.get("User-Agent", ""))), esc(request.remote_addr),
                   fmt(now), code))
    elif r["id"] == -2:                                  # confirm a change of the admin USERNAME / PASSWORD
        text = ("<blockquote>\U0001F510 <b>CONFIRM ADMIN LOGIN CHANGE</b></blockquote>\n\n"
                "Someone asked to change the admin <b>username and password</b> of <b>%s</b>.\n"
                "\U0001F310 IP: <code>%s</code>\n\U0001F552 %s\n\n"
                "<blockquote><code>%s</code></blockquote>\n\n\u23F1 Expires in <b>5 minutes</b>.\n"
                "\U0001F6AB If this was NOT you, do not share the code."
                % (esc(brand_name()), esc(request.remote_addr), fmt(now), code))
    elif r["id"] == -1:                                  # confirm a NEW admin chat id
        text = ("<blockquote>\U0001F510 <b>CONFIRM ADMIN CHAT</b></blockquote>\n\n"
                "This chat will become the <b>admin chat</b> of <b>%s</b> (login codes + alerts come here).\n\n"
                "<blockquote><code>%s</code></blockquote>\n\n\u23F1 Expires in <b>5 minutes</b>." % (esc(brand_name()), code))
    else:
        text = ("<blockquote>\U0001F510 <b>Login verification</b></blockquote>\n\n"
                "Use this one-time code to sign in to <b>%s</b>.\n\n<blockquote><code>%s</code></blockquote>\n\n"
                "\u23F1 Expires in <b>5 minutes</b>.\n\U0001F6AB Keep this code private. Our team will never ask for it."
                % (esc(brand_name()), code))
    chat, uname, rid = r["tg_chat"], r["username"], r["id"]

    def work():
        try:
            ok, err = bot.send_now(chat, text, what="login code (%s)" % uname)
        except Exception as e:
            ok, err = False, str(e)[:150]
        st["state"], st["err"] = ("ok", "") if ok else ("fail", err)
        if not ok:
            try:
                q("DELETE FROM otps WHERE reseller_id=? AND sent=?", (rid, now), commit=True)   # nothing delivered = no valid code
            except Exception:
                pass
    threading.Thread(target=work, daemon=True, name="otp-send").start()


def check_otp(rid, code):
    o = q("SELECT * FROM otps WHERE reseller_id=?", (rid,), one=True)
    now = int(time.time())
    if not o or o["exp"] < now:
        return False, "Code expired. Press Resend to get a new one."
    if o["tries"] >= 5:
        q("DELETE FROM otps WHERE reseller_id=?", (rid,), commit=True)
        return False, "Too many wrong attempts. Please login again."
    if same(o["h"], otp_hash(rid, code.strip())):
        q("DELETE FROM otps WHERE reseller_id=?", (rid,), commit=True)
        return True, ""
    q("UPDATE otps SET tries=tries+1 WHERE reseller_id=?", (rid,), commit=True)
    return False, "Wrong code. %d attempt(s) left." % max(4 - o["tries"], 0)


# ---- device id (cookie issued by the server, bound to the reseller by the admin's approval)
def get_dev():
    d = request.cookies.get("rgd", "")
    return (d, False) if re.fullmatch(r"[0-9a-f]{32}", d) else (secrets.token_hex(16), True)


def set_dev_cookie(resp, dev, is_new):
    if is_new:
        resp.set_cookie("rgd", dev, max_age=63072000, httponly=True, samesite="Lax",
                        secure=request.is_secure)
    return resp


def blocked_page(msg=None):
    resp = make_response(render_template("blocked.html", msg=msg), 403)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def pw_fp(r):
    return hashlib.sha256((r["pw"] + app.secret_key).encode()).hexdigest()[:16]


def finish_login(r, dev, alert=False):
    """Final step: the browser becomes logged in. Returns the URL to go to."""
    session.clear()
    session["rid"] = r["id"]
    session["pwh"] = pw_fp(r)
    q("UPDATE devices SET last_seen=? WHERE reseller_id=? AND dev_id=?", (int(time.time()), r["id"], dev), commit=True)
    try:                                                # admin is told about EVERY successful reseller login
        adm = tg_admin()
        if adm:
            bot.send(adm, "<blockquote>\U0001F513 <b>RESELLER LOGIN</b></blockquote>\n\U0001F464 Reseller: <b>%s</b>\n"
                          "\U0001F4F1 %s\n\U0001F310 IP: <code>%s</code>\n\U0001F552 Time: %s\n"
                          "\U0001F4B0 Balance: <b>%s</b>"
                     % (esc(r["username"]), esc(ua_label(request.headers.get("User-Agent", ""))),
                        esc(request.remote_addr), fmt(time.time()), inr(r["balance"])),
                     what="admin login alert (%s)" % r["username"])
    except Exception:
        pass
    if False:       # v17.10: reseller gets NO message on login (only purchase + low balance)
        bot.send(r["tg_chat"], "<blockquote>\U0001F513 <b>NEW LOGIN</b></blockquote>\n\U0001F4F1 %s\n"
                               "\U0001F310 IP: <code>%s</code>\n\U0001F552 %s"
                 % (esc(ua_label(request.headers.get("User-Agent", ""))), esc(request.remote_addr), fmt(time.time())))
    return "/dashboard"


def next_step(r, dev, fresh=False):
    """After password (+ device approval): code check if enabled, otherwise straight in. Returns a URL."""
    if False and otp_global_on() and r["otp_on"] and r["tg_chat"] and tg_token():      # v17.10: no login code for resellers
        session.clear()
        session["pre"] = dict(rid=r["id"], dev=dev, ts=int(time.time()))
        send_otp(r, force=fresh)                 # fresh=True: every new login gets its own brand-new code
        return "/login/verify"
    return finish_login(r, dev, alert=True)


def with_theme(resp, r):
    if r["theme"]:
        resp.set_cookie("rg_theme", r["theme"][1:], max_age=31536000, samesite="Lax")
    return resp


PRE_TTL = 900


def pre_reseller():
    p = session.get("pre")
    if not p or time.time() - p.get("ts", 0) > PRE_TTL:
        return None, None
    r = q("SELECT * FROM resellers WHERE id=? AND active=1 AND deleted=0", (p["rid"],), one=True)
    return (r, p) if r else (None, None)



# ---------------------------------------------------------------- admin security (password + Telegram code, every login)
def admin_pre():
    p = session.get("adm_pre")
    return p if p and time.time() - p.get("ts", 0) <= PRE_TTL else None


def admin_pseudo(kind=0, chat=None):
    """send_otp()/check_otp() work with a dict: id 0 = admin login code, id -1 = 'confirm new admin chat' code."""
    return {"id": kind, "tg_chat": chat or tg_admin(), "username": ADMIN_USER}


def admin_enter():
    session.clear()
    session["admin"] = True
    session["admin_ts"] = int(time.time())
    set_setting("adm_linked", "1")
    adm_mark_login()


def admin_next_step(fresh=False, dev=None):
    """v17.10: NO login code. Known (approved) browser -> straight in. New browser -> Accept / Reject in the admin's Telegram."""
    if not tg_token() or not tg_admin():
        return "/admin/setup"                                    # first time: bot token has to be connected
    dev = dev or request.cookies.get("rgd", "")
    if not re.fullmatch(r"[0-9a-f]{32}", dev or ""):
        dev = get_dev()[0]
    d = q("SELECT * FROM adm_devices WHERE dev_id=?", (dev,), one=True)
    now = int(time.time())
    if d and d["status"] == "approved":
        q("UPDATE adm_devices SET last_seen=? WHERE id=?", (now, d["id"]), commit=True)
        admin_enter()
        return "/admin"
    label = ua_label(request.headers.get("User-Agent", ""))
    if d and d["status"] == "pending" and now - d["created"] < 120:
        did = d["id"]                                            # request was sent a moment ago
    else:
        if d:
            did = d["id"]
            q("UPDATE adm_devices SET status='pending', created=?, label=?, ip=? WHERE id=?",
              (now, label, request.remote_addr, did), commit=True)
        else:
            did = q("INSERT INTO adm_devices(dev_id,label,ip,status,created) VALUES(?,?,?,?,?)",
                    (dev, label, request.remote_addr, "pending", now), commit=True)
        bot.send(tg_admin(),
                 "<blockquote>\U0001F514 <b>ADMIN LOGIN REQUEST</b></blockquote>\n\n"
                 "Someone entered the correct admin username + password.\n\U0001F4F1 Device: %s\n"
                 "\U0001F310 IP: <code>%s</code>\n\U0001F552 Time: %s\n\nIs this YOU (the admin)?"
                 % (esc(label), esc(request.remote_addr), fmt(now)),
                 [[("\u2705 Approve", "dv:a:%d" % -did), ("\u274C Reject", "dv:d:%d" % -did)]], what="admin device request")
    session["adm_pre"] = dict(ts=now, dev=dev)
    return "/admin/wait"


@app.route("/admin/wait")
def admin_wait():
    if not admin_pre():
        return redirect("/login")
    return render_template("admin_wait.html", title="Approval needed")


@app.route("/admin/wait/status")
def admin_wait_status():
    p = admin_pre()
    if not p:
        return jsonify(status="gone", next="/login")
    d = q("SELECT * FROM adm_devices WHERE dev_id=?", (p.get("dev", ""),), one=True)
    if not d or request.cookies.get("rgd") != p.get("dev"):
        return jsonify(status="gone", next="/login")
    if d["status"] == "approved":
        admin_enter()
        return jsonify(status="approved", next="/admin")
    if d["status"] == "denied":
        session.clear()
        return jsonify(status="denied", next="/login")
    if int(time.time()) - d["created"] > 600:
        return jsonify(status="expired", next="/login")
    return jsonify(status="pending")


@app.route("/admin/setup", methods=["GET", "POST"])
def admin_setup():
    """FIRST TIME only (no bot token saved yet): paste the bot API token -> it is linked -> a code is sent."""
    if not admin_pre():
        return redirect("/login")
    need_token = not tg_token()
    if not need_token and tg_admin():
        return redirect(admin_next_step())
    chat = request.form.get("chat_id", tg_admin() or TG_ADMIN_ID).strip() if request.method == "POST" else (tg_admin() or TG_ADMIN_ID)
    if request.method == "POST":
        tok = request.form.get("token", "").strip()
        err = None
        if rl_blocked("setup:" + (request.remote_addr or "?"), 8, 600):
            err = "Too many attempts. Please wait 10 minutes."
        elif not re.fullmatch(r"-?\d{5,15}", chat):
            err = "Chat ID must be numbers only"
        elif need_token and not re.fullmatch(r"\d{6,12}:[\w-]{30,60}", tok):
            err = "That does not look like a bot token (get it from @BotFather)"
        if not err and need_token:
            ok, info = bot.check_token(tok)
            if not ok and ("unauthorized" in info.lower() or "not found" in info.lower()):
                err = "Telegram rejected this token (%s)" % info
            else:
                set_setting("tg_token", tok)
                bot.token_changed()                              # bot is linked and running right now
        if err:
            rl_hit("setup:" + (request.remote_addr or "?"))
            flash(err, "err")
        else:
            set_setting("tg_admin", chat)
            session["adm_pre"] = dict(ts=int(time.time()))
            return redirect(admin_next_step(fresh=True))
    return render_template("admin_setup.html", title="Connect bot", need_token=need_token, chat_id=chat)


@app.route("/admin/verify", methods=["GET", "POST"])
def admin_verify():
    return redirect("/admin/wait" if admin_pre() else "/login")      # v17.10: no admin login code any more


def _old_admin_verify():
    if not admin_pre():
        return redirect("/login")
    if not tg_token() or not tg_admin():
        return redirect("/admin/setup")
    mk, ip = mask_id(tg_admin()), request.remote_addr or "?"
    page = lambda: render_template("admin_verify.html", title="Admin verification", tg_mask=mk)
    if request.method == "POST":
        if request.form.get("action") == "resend":
            if rl_blocked("otp-send:0", 6, 600):
                flash("Too many codes requested. Wait a few minutes.", "err")
            else:
                rl_hit("otp-send:0")
                send_otp(admin_pseudo(), force=True)
                flash("A new code is being sent to the admin Telegram.", "ok")
            return page()
        if rl_blocked("otp:0", 6, 600) or rl_blocked("otpip:" + ip, 8, 600):
            flash("Too many wrong codes. Please wait 10 minutes.", "err")
            return page()
        ok, msg = check_otp(0, request.form.get("code", ""))
        if ok:
            set_setting("adm_linked", "1")
            session.clear()
            session["admin"] = True
            session["admin_ts"] = int(time.time())
            adm_mark_login(force=True)
            try:
                bot.send(tg_admin(), "<blockquote>\U0001F513 <b>ADMIN LOGIN</b></blockquote>\n\U0001F4F1 %s\n\U0001F310 IP: <code>%s</code>\n\U0001F552 %s"
                         % (esc(ua_label(request.headers.get("User-Agent", ""))), esc(ip), fmt(time.time())), what="admin login alert")
            except Exception:
                pass
            return redirect("/admin")
        rl_hit("otp:0")
        rl_hit("otpip:" + ip)
        flash(msg, "err")
    return page()


@app.route("/admin/otp_status")
def admin_otp_status():
    if not admin_pre() and not session.get("admin"):
        return jsonify(state="gone")
    st = _OTP_STATE.get(-1 if request.args.get("k") == "-1" else 0) or {"state": "ok", "err": ""}
    return jsonify(state=st["state"], err=st["err"][:200])


# ---------------------------------------------------------------- public
@app.route("/health")
def health():
    return "ok"


@app.route("/")
def index():
    return redirect("/admin" if session.get("admin") else "/dashboard" if session.get("rid") else "/login")


def do_login():
    """ONE login for everybody: admin credentials -> admin panel, reseller credentials -> reseller panel
    (reseller: password -> device approval by admin -> 6 digit Telegram code -> dashboard)."""
    dev, is_new = get_dev()
    ip = request.remote_addr or "?"

    def out(resp):
        return set_dev_cookie(resp, dev, is_new)
    if tg_admin() and tg_token() and q("SELECT 1 FROM adm_devices WHERE dev_id=? AND status='denied'", (dev,), one=True):
        return out(blocked_page())                          # admin-rejected browser (admin login only); resellers have NO device approval
    if request.method == "POST":
        u = request.form.get("username", "").strip()
        raw = request.form.get("password", "")
        pw = raw.strip()
        if rl_blocked("ip:" + ip):
            flash("Too many attempts. Please wait 10 minutes.", "err")
            return out(make_response(render_template("login.html", title="Login", action=request.path, signup=(request.path == "/login" and signup_on()), u=request.args.get("u", ""))))
        if same(u.upper(), ADMIN_USER.upper()) and admin_pw_ok(pw):
            session.clear()                               # password alone NEVER opens the admin panel (code from Telegram needed)
            session["adm_pre"] = dict(ts=int(time.time()))
            return out(redirect(admin_next_step(fresh=True, dev=dev)))
        if extras.maint_on():                             # maintenance: only the admin may log in
            return out(make_response(extras.maint_page()))
        for r in q("SELECT * FROM resellers WHERE lower(username)=lower(?) AND deleted=0", (u,)):
            if check_password_hash(r["pw"], raw) or (pw != raw and check_password_hash(r["pw"], pw)):
                if not r["active"] or acct_blocked(r):
                    flash("Your account is disabled. Please contact admin." if not r["parent_id"] else
                          "Your account is disabled. Please contact the person who gave you this account.", "err")
                    break
                if r["role"] == "user":                    # USER: username + password only (no device check, no code)
                    session.clear()
                    session["rid"] = r["id"]
                    session["pwh"] = pw_fp(r)
                    return out(with_theme(redirect("/dashboard"), r))
                return out(with_theme(redirect(next_step(r, dev, fresh=True)), r))
        else:
            rl_hit("ip:" + ip)
            flash("Invalid username or password", "err")
    return out(make_response(render_template("login.html", title="Login", action=request.path, signup=(request.path == "/login" and signup_on()), u=request.args.get("u", ""))))


@app.route("/login/otp_status")
def login_otp_status():
    r, p = pre_reseller()
    if not r:
        return jsonify(state="gone")
    st = _OTP_STATE.get(r["id"]) or {"state": "ok", "err": ""}
    return jsonify(state=st["state"], err=st["err"][:200])


@app.route("/login/cancel")
def login_cancel():
    session.clear()
    return redirect("/login")


@app.route("/login/verify", methods=["GET", "POST"])
def login_verify():
    r, p = pre_reseller()
    if not r or request.cookies.get("rgd") != p["dev"]:
        return redirect("/login")
    if not (otp_global_on() and r["otp_on"] and r["tg_chat"]):
        return redirect("/login")                        # code was switched OFF meanwhile -> log in again, no code needed
    mk = mask_id(r["tg_chat"])
    if request.method == "POST":
        if request.form.get("action") == "resend":
            if rl_blocked("otp-send:%d" % r["id"], 5, 600):
                flash("Too many codes requested. Wait a few minutes.", "err")
            else:
                rl_hit("otp-send:%d" % r["id"])
                send_otp(r, force=True)
                flash("A new code is being sent to your Telegram.", "ok")
            return render_template("login_verify.html", title="Verification", tg_mask=mk)
        if rl_blocked("otp:%d" % r["id"], 10, 600):
            flash("Too many wrong codes. Please wait 10 minutes.", "err")
            return render_template("login_verify.html", title="Verification", tg_mask=mk)
        ok, msg = check_otp(r["id"], request.form.get("code", ""))
        if ok:
            return with_theme(redirect(finish_login(r, p["dev"])), r)
        rl_hit("otp:%d" % r["id"])
        flash(msg, "err")
    return render_template("login_verify.html", title="Verification", tg_mask=mk)


@app.route("/login", methods=["GET", "POST"])
def login():
    return do_login()


def signup_on():
    return get_setting("signup_on", "1") != "0"


@app.route("/signup", methods=["GET", "POST"])
def signup():
    dev, is_new = get_dev()
    ip = request.remote_addr or "?"

    def out(resp):
        return set_dev_cookie(resp, dev, is_new)
    if session.get("rid"):
        return redirect("/dashboard")
    if not signup_on():
        flash("New accounts are closed right now. Please contact admin.", "err")
        return out(redirect("/login"))
    u = request.form.get("username", "").strip()
    if request.method == "POST":
        p, cf = request.form.get("password", ""), request.form.get("confirm", "")
        err = None
        if rl_blocked("signup:" + ip, 6, 3600):
            err = "Too many accounts created from this network. Try again later."
        elif not re.fullmatch(r"[A-Za-z0-9_.\-]{3,24}", u):
            err = "Username: 3-24 characters, only letters, numbers, _ . -"
        elif same(u.upper(), ADMIN_USER.upper()):
            err = "This username is not available"
        elif len(p) < 6:
            err = "Password must be at least 6 characters"
        elif p != cf:
            err = "Password and confirm password do not match"
        elif q("SELECT 1 FROM resellers WHERE lower(username)=lower(?)", (u,), one=True):
            err = "This username is already taken"
        if not err:
            try:
                q("INSERT INTO resellers(username,pw,balance,api_key,created,role,otp_on) VALUES(?,?,?,?,?,?,?)",
                  (u, generate_password_hash(p), 0, new_api_key(), int(time.time()), "user", 0), commit=True)
            except sqlite3.IntegrityError:
                err = "This username is already taken"
        if not err:
            rl_hit("signup:" + ip)
            try:
                if tg_admin():
                    bot.send(tg_admin(), "<blockquote>\U0001F195 <b>NEW USER ACCOUNT</b></blockquote>\n\U0001F464 User: <b>%s</b>\n"
                                         "\U0001F310 IP: <code>%s</code>\n\U0001F552 %s" % (esc(u), esc(ip), fmt(time.time())),
                             what="new user alert (%s)" % u)
            except Exception:
                pass
            flash("Account created successfully. Now login with your username and password.", "ok")
            return out(redirect("/login?u=" + u))
        flash(err, "err")
    return out(make_response(render_template("signup.html", title="Create Account", u=u)))


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/login")


# ---------------------------------------------------------------- reseller panel
def support_link():
    """Telegram link for the floating Support button on the dashboard (Admin > Logo & Theme > Support button). '' = button hidden."""
    v = (get_setting("support_tg", "") or "").strip()
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", v):
        return "https://t.me/" + v
    if re.fullmatch(r"\d{5,15}", v):
        return "tg://user?id=" + v
    return ""


@app.route("/dashboard")
@reseller_required
def dashboard():
    import calendar
    rid, now = request.r["id"], int(time.time())
    lt = time.gmtime(now + TZ_OFFSET)
    midnight = now - ((now + TZ_OFFSET) % 86400)
    week_start = midnight - lt.tm_wday * 86400          # Monday 00:00 (local)
    month_start = calendar.timegm((lt.tm_year, lt.tm_mon, 1, 0, 0, 0)) - TZ_OFFSET
    cnt = lambda since: q("SELECT COUNT(*) FROM license_keys WHERE reseller_id=? AND created>=?", (rid, since), one=True)[0]
    stats = dict(
        today=cnt(midnight), week=cnt(week_start), month=cnt(month_start), total=cnt(0),
        month_spent=q("SELECT COALESCE(SUM(%s),0)" % ("usd" if request.r["role"] == "pro" else "price") + " FROM license_keys WHERE reseller_id=? AND created>=?",
                      (rid, month_start), one=True)[0],
        products=q("SELECT COUNT(*) FROM products", one=True)[0],
        month_name=time.strftime("%B %Y", lt))
    recent = q("SELECT * FROM license_keys WHERE reseller_id=? ORDER BY id DESC LIMIT 5", (rid,))
    return render_template("dashboard.html", r=request.r, st=stats, recent=recent, support_url=support_link(), page="dashboard")


@app.route("/generate")
@reseller_required
def generate():
    cat = [p for p in catalog(request.r["id"], with_unl=True) if p["plans"]]
    return render_template("generate.html", r=request.r, cat=cat, page="generate")


@app.route("/generate/one", methods=["POST"])
@reseller_required
def generate_one():
    try:
        res = buy(request.r["id"], int(request.form.get("plan_id", 0)))
        return jsonify(ok=True, key=res["key"], balance=res["balance"])
    except Exception as e:
        return jsonify(ok=False, error=str(e))


PRESETS = [10, 20, 30, 50, 70, 100, 200, 300, 500, 1000, 2000, 5000, 10000]


@app.route("/history")
@reseller_required
def history():
    rid = request.r["id"]
    rows = q("SELECT * FROM license_keys WHERE reseller_id=? ORDER BY id DESC LIMIT 5000", (rid,))
    total = q("SELECT COUNT(*) FROM license_keys WHERE reseller_id=?", (rid,), one=True)[0]
    return render_template("history.html", r=request.r, rows=rows, total=total,
                           opts=[n for n in PRESETS if n < total], page="history")


@app.route("/history/plain")
@reseller_required
def history_plain():
    n, s_ = int(num(request.args.get("n"), 0)), request.args.get("q", "").strip().lower()
    rows = q("SELECT key, product_name FROM license_keys WHERE reseller_id=? ORDER BY id DESC", (request.r["id"],))
    keys = [x["key"] for x in rows if not s_ or s_ in (x["key"] + " " + (x["product_name"] or "")).lower()]
    if n > 0:
        keys = keys[:n]
    return jsonify(count=len(keys), text="\n".join(keys))


@app.route("/theme", methods=["POST"])
@reseller_required
def set_theme():
    c = request.form.get("color", "").strip().lower()
    if not re.match(r"^#[0-9a-f]{6}$", c):
        return jsonify(ok=False), 400
    q("UPDATE resellers SET theme=? WHERE id=?", (c, request.r["id"]), commit=True)
    resp = jsonify(ok=True)
    resp.set_cookie("rg_theme", c[1:], max_age=31536000, samesite="Lax")
    return resp


# ---- security (reseller)
@app.route("/settings", methods=["GET", "POST"])
@reseller_required
def settings():
    r = request.r
    if request.method == "POST":
        key = "pw:%d" % r["id"]
        cur = request.form.get("current", "")
        new = request.form.get("new", "").strip()
        con = request.form.get("confirm", "").strip()
        if rl_blocked(key, 5, 600):
            flash("Too many wrong attempts. Try again in 10 minutes.", "err")
        elif not (check_password_hash(r["pw"], cur) or check_password_hash(r["pw"], cur.strip())):
            rl_hit(key)
            flash("Current password is wrong", "err")
        elif len(new) < 6:
            flash("New password must be at least 6 characters", "err")
        elif new != con:
            flash("New password and confirm password do not match", "err")
        elif check_password_hash(r["pw"], new):
            flash("New password must be different from the current one", "err")
        else:
            q("UPDATE resellers SET pw=? WHERE id=?", (generate_password_hash(new), r["id"]), commit=True)
            extra = ""
            if request.form.get("newkey"):
                q("UPDATE resellers SET api_key=? WHERE id=?", (new_api_key(), r["id"]), commit=True)
                extra = " A new API key was generated too (old key stopped working)."
            r2 = q("SELECT * FROM resellers WHERE id=?", (r["id"],), one=True)
            session["pwh"] = pw_fp(r2)            # this browser stays logged in, all other browsers are logged out
            try:
                if False:      # v17.10: reseller bot gets only purchase + low balance messages
                    bot.send(r2["tg_chat"], "<blockquote>\U0001F511 <b>PASSWORD CHANGED</b></blockquote>\n"
                             "\U0001F310 IP: <code>%s</code>\n\U0001F552 %s\n\nIf this was not you, contact admin at once."
                             % (esc(request.remote_addr), fmt(time.time())))
            except Exception:
                pass
            flash("Password changed. Other logged-in browsers were logged out." + extra, "ok")
        return redirect("/settings")
    return render_template("settings.html", r=r, page="settings")


# ---------------------------------------------------------------- v18.10: SUB-RESELLERS
# A full reseller can create his own resellers (costs sub_fee, default Rs 300, which becomes the new account's first balance),
# move balance to / from them, ban them, hide products and add his own markup (% per product or Rs per plan).
# One level only: a sub-reseller cannot create resellers himself.
def sub_on():
    return get_setting("sub_on", "1") != "0"


def sub_fee(r=None):
    """Creation fee: this reseller's own fee when the admin set one for him, else the global fee (default Rs 300; 0 = free)."""
    try:
        if r is not None and r["sub_fee_c"] is not None and float(r["sub_fee_c"]) >= 0:
            return float(r["sub_fee_c"])
    except (KeyError, IndexError, TypeError, ValueError):
        pass
    return max(num(get_setting("sub_fee", "300"), 300.0), 0.0)


def sub_max():
    """Most sub-resellers one reseller may have (0 = no limit)."""
    return max(int(num(get_setting("sub_max", "0"), 0)), 0)


def sub_default_all():
    return get_setting("sub_default", "all") != "none"


def sub_allowed(r):
    """Admin master switch ON, a full reseller (not a sub-reseller himself), and permitted:
    perm 1 = always, perm -1 = never, perm 0 = follow the default (all resellers / none)."""
    try:
        if not sub_on() or (r["role"] or "reseller") in ("user", "pro") or int(r["parent_id"] or 0) != 0:
            return False
        perm = int(r["sub_perm"] or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        return False
    return perm == 1 or (perm == 0 and sub_default_all())


app.jinja_env.globals["sub_allowed"] = sub_allowed


def sub_log_add(c, parent_id, child_id, kind, amount, note=""):
    c.execute("INSERT INTO sub_log(parent_id,child_id,kind,amount,note,ts) VALUES(?,?,?,?,?,?)",
              (parent_id, child_id, kind, amount, note[:80], int(time.time())))


def sub_transfer(parent_id, child_id, amt, direction):
    """direction 'add': parent -> child.  'take': child -> parent.  Atomic.  Returns False when the sender has too little."""
    c = sqlite3.connect(DB, timeout=20, isolation_level=None)
    c.row_factory = sqlite3.Row
    try:
        c.execute("BEGIN IMMEDIATE")
        src, dst = (parent_id, child_id) if direction == "add" else (child_id, parent_id)
        bal = c.execute("SELECT balance FROM resellers WHERE id=?", (src,)).fetchone()["balance"]
        if bal + 1e-9 < amt:
            c.execute("ROLLBACK")
            return False
        c.execute("UPDATE resellers SET balance=balance-? WHERE id=?", (amt, src))
        c.execute("UPDATE resellers SET balance=balance+? WHERE id=?", (amt, dst))
        sub_log_add(c, parent_id, child_id, direction, amt)
        c.execute("COMMIT")
        return True
    except Exception:
        try:
            c.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        c.close()


def sub_gate():
    """(me, None) for a reseller who may use the system, else (None, redirect)."""
    me = request.r
    if not sub_allowed(me):
        return None, redirect("/dashboard")
    return me, None


@app.route("/sub")
@reseller_only
def sub_home():
    me, bad = sub_gate()
    if bad:
        return bad
    rows = q("SELECT c.*, (SELECT COUNT(*) FROM license_keys k WHERE k.reseller_id=c.id) kc, "
             "(SELECT COALESCE(SUM(amount),0) FROM sub_log l WHERE l.child_id=c.id AND l.kind='margin') earned "
             "FROM resellers c WHERE c.parent_id=? AND c.deleted=0 ORDER BY c.id DESC", (me["id"],))
    earned = q("SELECT COALESCE(SUM(amount),0) FROM sub_log WHERE parent_id=? AND kind='margin'", (me["id"],), one=True)[0]
    return render_template("sub_home.html", r=me, rows=rows, fee=sub_fee(me), earned=earned, mx=sub_max(), page="sub")


@app.route("/sub/create", methods=["POST"])
@reseller_only
def sub_create():
    me, bad = sub_gate()
    if bad:
        return bad
    u, p = request.form.get("username", "").strip(), request.form.get("password", "").strip()
    fee = sub_fee(me)
    mx = sub_max()
    if mx and q("SELECT COUNT(*) FROM resellers WHERE parent_id=? AND deleted=0", (me["id"],), one=True)[0] >= mx:
        flash("You can have at most %d resellers." % mx, "err")
    elif not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", u):
        flash("Username must be 3-32 characters: letters, numbers, dot, dash or underscore", "err")
    elif len(p) < 6 or len(p) > 64:
        flash("Password must be at least 6 characters", "err")
    elif same(u.upper(), ADMIN_USER.upper()):
        flash("This username is reserved", "err")
    else:
        c = sqlite3.connect(DB, timeout=20, isolation_level=None)
        c.row_factory = sqlite3.Row
        cid = None
        try:
            c.execute("BEGIN IMMEDIATE")
            bal = c.execute("SELECT balance FROM resellers WHERE id=?", (me["id"],)).fetchone()["balance"]
            if c.execute("SELECT 1 FROM resellers WHERE lower(username)=lower(?)", (u,)).fetchone():
                c.execute("ROLLBACK")
                flash("Username already exists. Choose another one.", "err")
            elif bal + 1e-9 < fee:
                c.execute("ROLLBACK")
                flash("You need at least %s in your balance to create a reseller. Add balance first." % money_txt(fee), "err")
            else:
                c.execute("UPDATE resellers SET balance=balance-? WHERE id=?", (fee, me["id"]))
                cur = c.execute("INSERT INTO resellers(username,pw,balance,api_key,created,role,otp_on,parent_id) VALUES(?,?,?,?,?,?,?,?)",
                                (u, generate_password_hash(p), fee, new_api_key(), int(time.time()), "reseller", 0, me["id"]))
                cid = cur.lastrowid
                sub_log_add(c, me["id"], cid, "create", fee, "Account created")
                c.execute("COMMIT")
        except Exception:
            try:
                c.execute("ROLLBACK")
            except Exception:
                pass
            flash("Could not create the account. Try again.", "err")
            cid = None
        finally:
            c.close()
        if cid:
            flash("Reseller created. Username: %s  Password: %s  (%s was taken from your balance and added to this account). "
                  "Save the password now." % (u, p, money_txt(fee)), "ok")
            return redirect("/sub/%d" % cid)
    return redirect("/sub")


def _pct(v, hi=1000.0):
    """'' -> None (no rule); a number 0..hi -> float; anything else -> False."""
    v = (v or "").strip().replace(",", ".")
    if v == "":
        return None
    try:
        x = float(v)
    except ValueError:
        return False
    return round(x, 2) if 0 <= x <= hi else False


@app.route("/sub/<int:cid>", methods=["GET", "POST"])
@reseller_only
def sub_manage(cid):
    me, bad = sub_gate()
    if bad:
        return bad
    ch = q("SELECT * FROM resellers WHERE id=? AND parent_id=? AND deleted=0", (cid, me["id"]), one=True) or abort(404)
    cat = catalog(me["id"])                                   # exactly what the parent himself can sell, at his own prices
    if request.method == "POST":
        f = request.form
        a = f.get("action", "")
        if a in ("add", "take"):
            amt = round(num(f.get("amount")), 2)
            if amt <= 0 or amt > 10000000:
                flash("Enter a valid amount", "err")
            elif sub_transfer(me["id"], cid, amt, a):
                flash(("Added %s to %s. It was taken from your balance." if a == "add" else
                       "Took %s back from %s. It is in your balance now.") % (money_txt(amt), ch["username"]), "ok")
            else:
                flash("Not enough balance in %s account." % ("your" if a == "add" else ch["username"] + "'s"), "err")
        elif a in ("ban", "unban"):
            q("UPDATE resellers SET sub_ban=? WHERE id=?", (1 if a == "ban" else 0, cid), commit=True)
            flash("%s is %s" % (ch["username"], "BANNED (cannot login, API stops)" if a == "ban" else "unbanned"), "ok")
        elif a == "password":
            p = f.get("password", "").strip()
            if len(p) < 6 or len(p) > 64:
                flash("Password must be at least 6 characters", "err")
            else:
                q("UPDATE resellers SET pw=? WHERE id=?", (generate_password_hash(p), cid), commit=True)
                flash("New password saved: %s" % p, "ok")
        elif a == "products":
            rules, err = [], False
            v = _pct(f.get("all_pct"))
            if v is False:
                err = True
            elif v is not None:
                rules.append(("all", 0, "pct", v))
            for p_ in cat:
                v = _pct(f.get("pp_%d" % p_["id"]))
                if v is False:
                    err = True
                elif v is not None:
                    rules.append(("product", p_["id"], "pct", v))
                for pl in p_["plans"]:
                    v = _pct(f.get("pf_%d" % pl["id"]), 100000.0)
                    if v is False:
                        err = True
                    elif v is not None:
                        rules.append(("plan", pl["id"], "flat", v))
            if err:
                flash("Prices not saved: use only positive numbers (percent up to 1000, rupees up to 100000)", "err")
            else:
                c = db()
                try:
                    c.execute("DELETE FROM sub_markup WHERE child_id=?", (cid,))
                    c.executemany("INSERT INTO sub_markup(child_id,scope,ref_id,kind,val) VALUES(?,?,?,?,?)",
                                  [(cid,) + x for x in rules])
                    for p_ in cat:
                        c.execute("DELETE FROM sub_hidden WHERE child_id=? AND product_id=?", (cid, p_["id"]))
                        if not f.get("vis_%d" % p_["id"]):
                            c.execute("INSERT INTO sub_hidden(child_id,product_id) VALUES(?,?)", (cid, p_["id"]))
                    c.commit()
                finally:
                    c.close()
                flash("Products and prices saved for %s" % ch["username"], "ok")
        return redirect("/sub/%d" % cid)
    rules = sub_rules(cid)
    hid = {r[0] for r in q("SELECT product_id FROM sub_hidden WHERE child_id=?", (cid,))}
    view = []
    for p_ in cat:
        pr = rules.get(("product", p_["id"]))
        plans = []
        for pl in p_["plans"]:
            fr = rules.get(("plan", pl["id"]))
            plans.append(dict(id=pl["id"], name=pl["name"], base=pl["price"], flat=("" if not fr else money_plain(fr[1])),
                              price=sub_apply(pl["price"], rules, pl["id"], p_["id"])))
        view.append(dict(id=p_["id"], name=p_["name"], visible=p_["id"] not in hid, pct=("" if not pr else money_plain(pr[1])), plans=plans))
    ar = rules.get(("all", 0))
    st = q("SELECT COUNT(*) n, COALESCE(SUM(price),0) spent FROM license_keys WHERE reseller_id=?", (cid,), one=True)
    earned = q("SELECT COALESCE(SUM(amount),0) FROM sub_log WHERE child_id=? AND kind='margin'", (cid,), one=True)[0]
    keys = q("SELECT * FROM license_keys WHERE reseller_id=? ORDER BY id DESC LIMIT 20", (cid,))
    log = q("SELECT * FROM sub_log WHERE child_id=? ORDER BY id DESC LIMIT 40", (cid,))
    return render_template("sub_manage.html", r=me, ch=ch, view=view, all_pct=("" if not ar else money_plain(ar[1])), st=st,
                           earned=earned, keys=keys, log=log, page="sub")


def money_plain(v):
    return ("%.2f" % float(v)).rstrip("0").rstrip(".")


@app.route("/admin/subs", methods=["GET", "POST"])
@admin_required
def admin_subs():
    """Admin control centre of the sub-reseller system: ON/OFF, creation fee, limit, who may create, every sub-account."""
    if request.method == "POST":
        f = request.form
        a = f.get("action", "")
        if a == "system":
            fee, mx = num(f.get("sub_fee"), -1), num(f.get("sub_max"), -1)
            if not (0 <= fee <= 100000) or not (0 <= mx <= 10000):
                flash("Fee must be 0-100000 and the limit 0-10000", "err")
            else:
                set_setting("sub_on", "1" if f.get("sub_on") else "0")
                set_setting("sub_fee", money_plain(fee))
                set_setting("sub_max", str(int(mx)))
                set_setting("sub_default", "all" if f.get("sub_default") == "all" else "none")
                flash("Saved. The system is now %s. Creation fee: %s." % ("ON" if f.get("sub_on") else "OFF", money_txt(fee) if fee else "FREE"), "ok")
        elif a == "perm":
            rid = int(num(f.get("rid")))
            perm = {"allow": 1, "block": -1}.get(f.get("perm"), 0)
            fv = (f.get("fee") or "").strip()
            fee_c = -1.0 if fv == "" else num(fv, -2)
            if fee_c < -1 or fee_c > 100000:
                flash("Fee must be 0-100000 (leave empty to use the default fee)", "err")
            elif not q("SELECT 1 FROM resellers WHERE id=? AND role!='user' AND parent_id=0", (rid,), one=True):
                flash("Reseller not found", "err")
            else:
                q("UPDATE resellers SET sub_perm=?, sub_fee_c=? WHERE id=?", (perm, fee_c, rid), commit=True)
                flash("Saved for this reseller", "ok")
        return redirect("/admin/subs" + ("?q=" + request.form.get("q", "") if request.form.get("q") else ""))
    sq = request.args.get("q", "").strip().lower()
    args = ["%" + sq + "%"] if sq else []
    parents = q("SELECT r.*, (SELECT COUNT(*) FROM resellers c WHERE c.parent_id=r.id AND c.deleted=0) subs FROM resellers r "
                "WHERE r.role!='user' AND r.parent_id=0 AND r.deleted=0 " + ("AND lower(r.username) LIKE ? " if sq else "") +
                "ORDER BY subs DESC, r.id DESC LIMIT 300", args)
    kids = q("SELECT c.*, p.username pname, (SELECT COUNT(*) FROM license_keys k WHERE k.reseller_id=c.id) kc, "
             "(SELECT COALESCE(SUM(amount),0) FROM sub_log l WHERE l.child_id=c.id AND l.kind='margin') earned "
             "FROM resellers c JOIN resellers p ON p.id=c.parent_id WHERE c.parent_id>0 AND c.deleted=0 " +
             ("AND (lower(c.username) LIKE ? OR lower(p.username) LIKE ?) " if sq else "") + "ORDER BY c.id DESC LIMIT 300",
             args * 2 if sq else [])
    tot = q("SELECT (SELECT COUNT(*) FROM resellers WHERE parent_id>0 AND deleted=0) n, "
            "(SELECT COALESCE(SUM(amount),0) FROM sub_log WHERE kind='create') fees, "
            "(SELECT COALESCE(SUM(amount),0) FROM sub_log WHERE kind='margin') margin, "
            "(SELECT COALESCE(SUM(balance),0) FROM resellers WHERE parent_id>0 AND deleted=0) bal", one=True)
    return render_template("admin_subs.html", on=sub_on(), fee=money_plain(sub_fee()), mx=sub_max(), dflt=sub_default_all(),
                           parents=parents, kids=kids, tot=tot, sq=sq, page="subs")


@app.route("/security", methods=["GET", "POST"])
@reseller_only
def security():
    return redirect("/dashboard")          # the old device-approval page is gone


# ---- wallet (UPI top-up)
def my_topup(tid):
    return q("SELECT * FROM topups WHERE id=? AND reseller_id=?", (tid, request.r["id"]), one=True) or abort(404)


@app.route("/wallet")
@reseller_required
def wallet():
    tops = q("SELECT * FROM topups WHERE reseller_id=? AND purpose='wallet' ORDER BY id DESC LIMIT 8", (request.r["id"],))
    fx = prousd.rate() if request.r["role"] == "pro" else 0
    min_usd = float(num(get_setting("pro_min_deposit_usd", "10"), 10))
    amts = wallet_amounts()
    if request.r["role"] == "pro" and fx:
        amts = [a for a in amts if prousd.cents(a / fx) >= min_usd]
    return render_template("wallet.html", r=request.r, amts=amts, tops=tops,
                           cmin=custom_min(), cmax=CUSTOM_MAX, ready=gw_is_ready(), bn_ok=bn_ready(), bn_rate=bn_conf()[2],
                           pro_min_usd=min_usd, pro_fx=fx, page="wallet")


def start_payment(rid, amt, purpose, method=""):
    """Create a payment on the ON account (Paytm or FamPay, built in) and save it. Returns topup id. Raises on error."""
    now, prov = int(time.time()), (method if method == "binance" or method in sitepay.enabled() else gw_active())
    owner = q("SELECT role FROM resellers WHERE id=?", (rid,), one=True)
    ex = None if owner and owner["role"] == "pro" else q(
        "SELECT id FROM topups WHERE reseller_id=? AND amount=? AND purpose=? AND provider=? AND status='pending' AND deadline>? "
        "ORDER BY id DESC", (rid, amt, purpose, prov, now), one=True)
    if ex:
        return ex["id"]
    if q("SELECT COUNT(*) FROM topups WHERE reseller_id=? AND status='pending' AND deadline>?", (rid, now), one=True)[0] >= 5:
        raise ValueError("Too many pending payments. Please wait a few minutes.")
    if prov == "binance":
        if not bn_ready():
            raise ValueError("Binance payment is not available right now")
        usdt = bn_usdt(amt)
        oid = "NP%d%s" % (rid, secrets.token_hex(6))
        tid = q("INSERT INTO topups(reseller_id,amount,order_id,qr_url,upi_id,status,created,expires,deadline,provider,purpose,pay_amount) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (rid, amt, oid, "", "", "pending", now, now + 3600, now + 3600, "binance", purpose, usdt), commit=True)
        try:
            d = bn_create(oid, usdt)
        except Exception:
            q("DELETE FROM topups WHERE id=?", (tid,), commit=True)
            raise
        q("UPDATE topups SET ref=?, pay_uri=?, qr_url=?, checkout_url=?, pay_amount=? WHERE id=?",
          (d["ref"], d["pay_uri"], d["qr_url"], d["checkout"], d["pay_amount"], tid), commit=True)
        return tid
    if prov in ("paytm", "phonepe", "fampay"):
        mins = sitepay.minutes()
        oid = "NP%d%s" % (rid, secrets.token_hex(6))          # unique, stable order id (saved BEFORE the QR is made)
        tid = q("INSERT INTO topups(reseller_id,amount,order_id,qr_url,upi_id,status,created,expires,deadline,provider,purpose) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (rid, amt, oid, "", "", "pending", now, now + mins * 60, now + mins * 60, prov, purpose), commit=True)
        try:
            d = sitepay.create(oid, amt, prov)
        except Exception:
            q("DELETE FROM topups WHERE id=?", (tid,), commit=True)
            raise
        q("UPDATE topups SET ref=?, pay_uri=?, qr_url=?, app_pay=?, checkout_url=?, pay_amount=?, expires=?, deadline=? WHERE id=?",
          (d["ref"], d["pay_uri"], d["qr_url"], d["app_pay"], d["checkout"], d["pay_amount"], d["exp"], d["exp"], tid), commit=True)
        return tid
    raise ValueError("Payment System is not set up (Admin > Gateway).")


CUSTOM_MAX = 100000


def pick_gateway(amount):
    """-> (method, None), or (None, page) when more than one QR is ON and the customer has not chosen yet."""
    on = sitepay.enabled()
    g = request.form.get("gw", "")
    if g in on:
        return g, None
    if len(on) < 2:
        return "", None
    keep = [(k, v) for k, v in request.form.items(multi=True) if k != "gw"]
    return None, render_template("choose_gw.html", r=request.r, amount=amount, methods=on, keep=keep, page="wallet")


def custom_min():
    return max(int(num(get_setting("wallet_custom_min", "10"), 10)), 1)


@app.route("/wallet/create", methods=["POST"])
@reseller_required
def wallet_create():
    is_pro = request.r["role"] == "pro"
    if is_pro and request.form.get("custom_usd") == "1":
        try:
            usd_req = prousd.cents(request.form.get("usd_amount", ""))
            minimum_usd = float(num(get_setting("pro_min_deposit_usd", "10"), 10))
            fx = prousd.rate()
            if not fx:
                raise ValueError("USD exchange rate is not configured")
            if usd_req < minimum_usd or usd_req <= 0 or usd_req > 100000:
                raise ValueError("Minimum Pro deposit is $%.2f" % minimum_usd)
            amt = prousd.cents(usd_req * fx)
            if amt < 1 or amt > CUSTOM_MAX:
                raise ValueError("Calculated INR amount is outside the allowed range")
        except (ValueError, TypeError, ArithmeticError) as e:
            flash(str(e) or "Enter a valid USD amount", "err")
            return redirect("/wallet")
        method, chooser = pick_gateway(amt)
        if chooser:
            return chooser
        try:
            tid = start_payment(request.r["id"], amt, "wallet", method)
            q("UPDATE topups SET usd=?, fx_rate=? WHERE id=?", (usd_req, fx, tid), commit=True)
        except Exception as e:
            flash("Could not create the QR: %s" % e, "err")
            return redirect("/wallet")
        return redirect("/wallet/pay/%d" % tid)
    amt = int(num(request.form.get("amount")))
    if request.form.get("custom") == "1":
        if is_pro:
            flash("Pro Resellers must use Custom USD Deposit", "err")
            return redirect("/wallet")
        if not (custom_min() <= amt <= CUSTOM_MAX):
            flash("Enter an amount from %d to %d" % (custom_min(), CUSTOM_MAX), "err")
            return redirect("/wallet")
    elif amt not in wallet_amounts():
        flash("Please choose one of the listed amounts", "err")
        return redirect("/wallet")
    elif is_pro:
        fx = prousd.rate()
        minimum_usd = float(num(get_setting("pro_min_deposit_usd", "10"), 10))
        if not fx or prousd.cents(amt / fx) < minimum_usd:
            flash("Minimum Pro deposit is $%.2f" % minimum_usd, "err")
            return redirect("/wallet")
    method = "binance" if request.form.get("method") == "binance" else ""
    if not method:
        method, chooser = pick_gateway(amt)
        if chooser:
            return chooser
    try:
        tid = start_payment(request.r["id"], amt, "wallet", method)
        if request.r["role"] == "pro":
            fx = prousd.rate()
            if not fx:
                raise ValueError("USD exchange rate is not configured")
            usd_amount = prousd.cents(amt / fx)
            q("UPDATE topups SET usd=?, fx_rate=? WHERE id=?", (usd_amount, fx, tid), commit=True)
    except Exception as e:
        flash("Could not create the QR: %s" % e, "err")
        return redirect("/wallet")
    return redirect("/wallet/pay/%d" % tid)


def upgrade_price():
    return int(num(get_setting("upgrade_price", "0")))


@app.route("/upgrade", methods=["GET", "POST"])
@reseller_required
def upgrade():
    r = request.r
    if r["role"] != "user":
        return redirect("/dashboard")
    price = upgrade_price()
    if request.method == "POST":
        if price <= 0 or not gw_is_ready():
            flash("Full Reseller Upgrade is not available right now.", "err")
            return redirect("/upgrade")
        method, chooser = pick_gateway(price)
        if chooser:
            return chooser
        try:
            tid = start_payment(r["id"], price, "upgrade", method)
        except Exception as e:
            flash("Could not create the QR: %s" % e, "err")
            return redirect("/upgrade")
        return redirect("/wallet/pay/%d" % tid)
    return render_template("upgrade.html", r=r, price=price, ready=gw_is_ready(), page="upgrade")


@app.route("/wallet/pay/<int:tid>")
@reseller_required
def wallet_pay(tid):
    t = my_topup(tid)                                   # no gateway call here: the page opens instantly, polling does the checking
    r = prousd.view(q("SELECT * FROM resellers WHERE id=?", (request.r["id"],), one=True))
    svg = None
    if t["provider"] in ("paytm", "phonepe", "fampay", "binance") and (t["pay_uri"] or "").strip():
        try:
            svg = qr_svg(t["pay_uri"])
        except Exception as e:
            print("[qr] %s" % e)
    pay_uri = t["pay_uri"] if (t["pay_uri"] or "").lower().startswith("upi:") and t["app_pay"] else ""
    chk = t["checkout_url"] if (t["checkout_url"] or "").startswith("https://") else ""
    return render_template("wallet_pay.html", r=r, t=t, left=max(int(t["deadline"] - time.time()), 0), qr_svg=svg,
                           pay_uri=pay_uri, checkout=chk, mins=max(int(round((t["deadline"] - t["created"]) / 60.0)), 1), page="upgrade" if t["purpose"] == "upgrade" else "wallet")


@app.route("/wallet/status/<int:tid>")
@reseller_required
def wallet_status(tid):
    st = check_topup(my_topup(tid))
    me = q("SELECT balance, role FROM resellers WHERE id=?", (request.r["id"],), one=True)
    return jsonify(status=st, balance=me["usd_balance"] if me["role"] == "pro" else me["balance"], role=me["role"])


@app.route("/wallet/qr/<int:tid>")
@reseller_required
def wallet_qr(tid):
    t = my_topup(tid)
    name = re.sub(r"\W", "", t["order_id"] or "qr")
    if t["provider"] in ("paytm", "phonepe", "fampay", "binance") and (t["pay_uri"] or "").strip():
        try:
            return Response(qr_png(t["pay_uri"]), mimetype="image/png",
                            headers={"Content-Disposition": 'attachment; filename="%s.png"' % name})
        except Exception:
            abort(502)
    abort(404)                                          # the QR is always made here from the UPI link


@app.route("/broadcast")
@reseller_required
def broadcast():
    rid = request.r["id"]
    rows = q("SELECT b.*, EXISTS(SELECT 1 FROM broadcast_reads x WHERE x.broadcast_id=b.id AND x.reseller_id=?) rd, EXISTS(SELECT 1 FROM broadcast_voice v WHERE v.broadcast_id=b.id) voice "
             "FROM broadcasts b WHERE (b.reseller_id IS NULL OR b.reseller_id=?) AND b.created>=? "
             "ORDER BY b.id DESC LIMIT 100", (rid, rid, request.r["created"]))
    html = render_template("broadcast.html", r=request.r, rows=rows, page="broadcast")
    for x in rows:
        if not x["rd"]:
            q("INSERT OR IGNORE INTO broadcast_reads(broadcast_id,reseller_id) VALUES(?,?)", (x["id"], rid), commit=True)
    return html


@app.route("/api-docs", methods=["GET", "POST"])
@reseller_required
def api_docs():
    if request.r["role"] == "user":
        return redirect("/upgrade")
    if request.method == "POST":
        q("UPDATE resellers SET api_key=? WHERE id=?", (new_api_key(), request.r["id"]), commit=True)
        flash("New API key generated. Old key no longer works.", "ok")
        return redirect("/api-docs")
    return render_template("api.html", r=request.r, base=request.host_url.rstrip("/"), page="api")


@app.route("/music.json")
@reseller_required
def music_json():
    items = []
    for m in q("SELECT * FROM music ORDER BY pos, id"):
        info = _music_link_info(m["url"])
        saved_title = str(m["title"] or "").strip()
        detected_title = str((info or {}).get("title") or "").strip()
        if detected_title and (not saved_title or saved_title.lower() in ("youtube song", "spotify song", "music")):
            saved_title = detected_title
        items.append(dict(title=saved_title or m["url"], url=m["url"], kind=(info or {}).get("kind", "audio"),
                          embed_url=(info or {}).get("embed_url", "")))
    return jsonify(items)


@app.route("/media/<path:name>")
def media(name):
    return send_from_directory(MUSIC_DIR, name)


# ---------------------------------------------------------------- reseller API
def api_token():
    """Token can come as X-API-Key header, Authorization: Bearer, ?api_key= / ?token= or in the body."""
    k = request.headers.get("X-API-Key") or ""
    if not k:
        a = request.headers.get("Authorization", "")
        if a.lower().startswith("bearer "):
            k = a[7:]
    if not k:
        k = request.args.get("api_key") or request.args.get("token") or ""
    if not k:
        d = request.get_json(silent=True)
        if isinstance(d, dict):
            k = str(d.get("api_key") or d.get("token") or "")
        elif request.form:
            k = request.form.get("api_key") or request.form.get("token") or ""
    return k.strip()


def api_auth():
    k = api_token()
    r = q("SELECT * FROM resellers WHERE api_key=?", (k,), one=True) if k else None
    if not r or not r["active"] or r["deleted"] or acct_blocked(r):          # API works for resellers and users
        return None
    return prousd.view(r)


def api_guard(f):
    from functools import wraps

    @wraps(f)
    def w(*a, **k):
        r = api_auth()
        if not r:
            return jsonify(success=False, connected=False, error="INVALID_API_KEY",
                           message="Not connected: API token is wrong, missing or the account is disabled."), 401
        request.r = r
        return f(*a, **k)
    return w


@app.after_request
def api_cors(resp):
    if request.path.startswith("/api/v1/"):
        resp.headers["Access-Control-Allow-Origin"] = "*"      # token based (no cookies) so this is safe
        resp.headers["Access-Control-Allow-Headers"] = "X-API-Key, Authorization, Content-Type"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/v1/health")
def api_health():
    return jsonify(success=True, status="online")


@app.route("/api/v1/connect", methods=["GET", "POST"])
@api_guard
def api_connect():
    """Used by a bot when the reseller enters Server URL + API token: 'Connect successful' / 'Not connected'."""
    r = request.r
    return jsonify(success=True, connected=True, message="Connect successful",
                   username=r["username"], balance=r["balance"], currency="USD" if r["role"] == "pro" else "INR",
                   server=request.host_url.rstrip("/"))


@app.route("/api/v1/balance")
@api_guard
def api_balance():
    return jsonify(success=True, username=request.r["username"], balance=request.r["balance"], currency="USD" if request.r["role"] == "pro" else "INR")


def _id_list(raw):
    out = []
    if isinstance(raw, (list, tuple)):
        parts = raw
    else:
        parts = re.split(r"[,\s]+", str(raw or ""))
    for x in parts:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            pass
    return out


@app.route("/api/v1/products", methods=["GET", "POST"])
@api_guard
def api_products():
    """All products (default) or only the selected ones: ?ids=1,2,3  (or POST {"product_ids":[1,2,3]})."""
    raw = request.args.get("ids") or request.args.get("product_ids")
    body = request.get_json(silent=True) if request.method == "POST" else None
    if raw is None and isinstance(body, dict):
        raw = body.get("product_ids") or body.get("ids")
    want = _id_list(raw)
    cat = catalog(request.r["id"], with_unl=True)
    missing = []
    if want and not str(request.args.get("all", "")).lower() in ("1", "true", "yes"):
        have = {p["id"] for p in cat}
        missing = [i for i in want if i not in have]
        cat = [p for p in cat if p["id"] in want]
    ccy = "USD" if request.r["role"] == "pro" else "INR"
    return jsonify(success=True, currency=ccy, count=len(cat), missing_ids=missing, products=[
        dict(product_id=p["id"], name=p["name"], position=n,
             plans=[dict(plan_id=x["id"], name=x["name"], days=x["days"], hours=x["hours"], price=x.get("list_price", x["price"]),
                         your_price=x["price"], unlimited=bool(x.get("unl")), currency=ccy, available=(x["stock"] > 0 if x["mode"] == "stock" else True))
                    for x in p["plans"]])
        for n, p in enumerate(cat, 1)])


@app.route("/api/v1/purchase", methods=["POST"])
@api_guard
def api_purchase():
    d = request.get_json(silent=True) or request.form
    idem = (request.headers.get("Idempotency-Key") or "")[:80]
    if idem:
        try:
            q("INSERT INTO api_idem VALUES(?,?,?)", (request.r["id"], idem, int(time.time())), commit=True)
        except sqlite3.IntegrityError:
            return jsonify(success=False, error="DUPLICATE_REQUEST"), 409
    try:
        pid = int(d.get("plan_id"))
    except Exception:
        return jsonify(success=False, error="plan_id required"), 400
    try:
        res = buy(request.r["id"], pid, via="api")
    except ValueError as e:
        code = 402 if "Insufficient" in str(e) else 400
        return jsonify(success=False, error=str(e)), code
    return jsonify(success=True, key=res["key"], product=res["product"], plan=res["plan"],
                   price=res["price"], expires_at=res["expires"], balance=res["balance"])


@app.route("/api/v1/history")
@api_guard
def api_history():
    rows = q("SELECT * FROM license_keys WHERE reseller_id=? ORDER BY id DESC LIMIT 100", (request.r["id"],))
    rows = [dict(x, price=x["usd"] if x["usd"] is not None else x["price"], currency="USD" if x["usd"] is not None else "INR") for x in rows]
    return jsonify(success=True, keys=[dict(key=x["key"], product=x["product_name"], plan=x["plan_name"],
                                            price=x["price"], created_at=x["created"], expires_at=x["expires"]) for x in rows])


# ---------------------------------------------------------------- admin
@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    return do_login()


@app.route("/admin/logout")
def admin_logout():
    session.clear()
    return redirect("/admin/login")


@app.route("/admin")
@admin_required
def admin_home():
    now = int(time.time())
    st = dict(resellers=q("SELECT COUNT(*) FROM resellers WHERE role!='user' AND deleted=0", one=True)[0],
              users=q("SELECT COUNT(*) FROM resellers WHERE role='user' AND deleted=0", one=True)[0],
              products=q("SELECT COUNT(*) FROM products", one=True)[0],
              keys=q("SELECT COUNT(*) FROM license_keys", one=True)[0],
              revenue=q("SELECT COALESCE(SUM(price),0) FROM license_keys", one=True)[0],
              credit=q("SELECT COALESCE(SUM(balance),0) FROM resellers WHERE deleted=0", one=True)[0])
    recent = q("SELECT k.*, r.username FROM license_keys k JOIN resellers r ON r.id=k.reseller_id ORDER BY k.id DESC LIMIT 15")
    return render_template("admin_home.html", st=st, recent=recent, now=now, page="home")


def link_check(src, pid):
    """Hand-typed provider ID for key source elite / vsh / tahir. Returns an error text, or "" when fine."""
    rx = {"elite": r"[A-Za-z0-9_\-]{4,80}", "vsh": r"[A-Za-z0-9_\-]{1,80}", "tahir": r"[0-9]{1,18}"}[src]
    if re.fullmatch(rx, pid):
        return ""
    return {"elite": "Type the Elite Plan ID of this plan (letters, numbers and dashes only).",
            "vsh": "Type the VIP Seller Hub Product ID of this plan.",
            "tahir": "Type the Tahir Product ID of this plan (numbers only)."}[src]


def link_plan(plid, src, pid):
    """Connect one plan to a provider ID. VIP also needs the variant details + cost from the saved product list."""
    meta, cost = "", None
    if src == "vsh":
        try:
            for g in json.loads(get_setting("vsh_catalog") or "{}").get("products", []):
                for v in g.get("plans", []):
                    if str(v.get("plan_id")) == pid:
                        meta = json.dumps(dict(balamod=bool(v.get("balamod")), mode=v.get("mode") or ""))
                        cost = float(v.get("price") or 0)
        except (ValueError, TypeError, AttributeError):
            pass
    old = q("SELECT prov_src,prov_pid FROM plans WHERE id=?", (plid,), one=True)
    if old and old["prov_src"] == src and str(old["prov_pid"]) == pid:
        return                                   # unchanged link: keep its saved details
    q("UPDATE plans SET prov_src=?, prov_pid=?, prov_meta=?, cost=? WHERE id=?",
      (src, pid, meta, cost or 0, plid), commit=True)


@app.route("/admin/products", methods=["GET", "POST"])
@admin_required
def admin_products():
    if request.method == "POST":
        a = request.form.get("action")
        if a == "product_full":                       # name + all plans, one Save
            f = request.form
            nm = f.get("name", "").strip()[:80]
            cols = [f.getlist(k) for k in ("p_days", "p_unit", "p_user_price", "p_price", "p_pro_usd", "p_mode", "p_pid")]
            rows_, bad = [], "" if nm and cols[0] and len({len(c) for c in cols}) == 1 else "Enter the product name and at least one plan."
            for days_, unit, uprice_, price_, pro_usd_, mode, pid_ in (zip(*cols) if not bad else []):
                n, price, src = int(num(days_)), num(price_), ""
                pid_ = re.sub(r"\s+", "", pid_)
                if mode in ("elite", "vsh", "tahir"):
                    bad = bad or link_check(mode, pid_)
                    src, mode = mode, "provider"
                elif mode not in ("stock", "api", "random"):
                    mode = "stock"
                if n < 1 or price <= 0:
                    bad = bad or "Every plan needs a time and a reseller price."
                hours = n if unit == "hours" else 0
                days = max(-(-n // 24), 1) if hours else n
                pro_usd = num(pro_usd_)
                if pro_usd < 0 or pro_usd >= 100000:
                    bad = bad or "Pro Reseller USD price must be between 0 and 99999.99."
                rows_.append((days, hours, price, num(uprice_) or auto_user_price(price), pro_usd, mode, src, pid_))
            if bad:
                flash(bad, "err")
            else:
                prid = q("INSERT INTO products(name,src_name,pos) VALUES(?,?,?)", (nm, nm, next_prod_pos()), commit=True)
                for days, hours, price, uprice, pro_usd, mode, src, pid_ in rows_:
                    plid = q("INSERT INTO plans(product_id,name,days,hours,price,user_price,pro_usd,mode) VALUES(?,?,?,?,?,?,?,?)",
                             (prid, plan_label(days, hours), days, hours, price, uprice, pro_usd, mode), commit=True)
                    if src:
                        link_plan(plid, src, pid_)
                flash("%s saved with %d plan(s)" % (nm, len(rows_)), "ok")
        elif a == "product" and request.form.get("name", "").strip():
            nm = request.form["name"].strip()
            q("INSERT INTO products(name,src_name,pos) VALUES(?,?,?)", (nm, nm, next_prod_pos()), commit=True)
        elif a == "rename_product":
            nm = request.form.get("name", "").strip()[:80]
            if nm and q("SELECT 1 FROM products WHERE id=?", (int(num(request.form.get("product_id"))),), one=True):
                q("UPDATE products SET name=? WHERE id=?", (nm, int(num(request.form.get("product_id")))), commit=True)
                flash("Product name saved", "ok")
            else:
                flash("Enter a name", "err")
        elif a in ("move_product", "set_pos"):
            pid = int(num(request.form.get("product_id")))
            ids = [r["id"] for r in q("SELECT id FROM products ORDER BY (CASE WHEN pos>0 THEN pos ELSE id END), id")]
            if pid in ids:
                ids.remove(pid)
                if a == "set_pos":
                    at = min(max(int(num(request.form.get("pos"), 1)), 1), len(ids) + 1) - 1
                else:
                    cur = [r["id"] for r in q("SELECT id FROM products ORDER BY (CASE WHEN pos>0 THEN pos ELSE id END), id")].index(pid)
                    d = request.form.get("dir")
                    at = 0 if d == "top" else len(ids) if d == "bottom" else max(cur - 1, 0) if d == "up" else min(cur + 1, len(ids))
                ids.insert(at, pid)
                renumber_products(ids)
                flash("Order saved", "ok")
        elif a == "plan":
            try:
                n = max(int(num(request.form.get("days"), 1)), 1)
                hours = n if request.form.get("unit") == "hours" else 0
                days = max(-(-n // 24), 1) if hours else n
                price = num(request.form.get("price"))
                uprice = num(request.form.get("user_price")) or auto_user_price(price)
                pro_usd = num(request.form.get("pro_usd"))
                if pro_usd < 0 or pro_usd >= 100000:
                    raise ValueError("Pro Reseller USD price must be between 0 and 99999.99.")
                mode, src = request.form.get("mode", "stock"), ""
                pid_ = re.sub(r"\s+", "", request.form.get("elite_pid", ""))
                if mode in ("elite", "vsh", "tahir"):
                    bad = link_check(mode, pid_)
                    if bad:
                        raise ValueError(bad)
                    src, mode = mode, "provider"
                plid = q("INSERT INTO plans(product_id,name,days,hours,price,user_price,pro_usd,mode) VALUES(?,?,?,?,?,?,?,?)",
                         (int(request.form["product_id"]), plan_label(days, hours), days, hours,
                          price, uprice, pro_usd, mode), commit=True)
                if src:
                    link_plan(plid, src, pid_)
            except Exception as e:
                flash("Error: %s" % e, "err")
        elif a == "edit_plan":
            n = max(int(num(request.form.get("days"), 1)), 1)
            hours = n if request.form.get("unit") == "hours" else 0
            days = max(-(-n // 24), 1) if hours else n
            plid = int(request.form["plan_id"])
            old = q("SELECT days,hours,name,prov_pid,prov_src FROM plans WHERE id=?", (plid,), one=True)
            mode = request.form.get("mode", "stock")
            epid, src = "", ""
            if mode in ("elite", "vsh", "tahir"):    # the provider ID is typed by hand
                epid = re.sub(r"\s+", "", request.form.get("elite_pid", ""))
                bad = link_check(mode, epid)
                if bad:
                    flash(bad, "err")
                    mode = None
                else:
                    src, mode = mode, "provider"
            if mode is None:
                pass
            elif old and mode == "provider" and not epid and (not old["prov_pid"] or old["prov_src"] not in ("tahir", "vsh", "lic", "elite")):
                flash("This plan is not linked to Tahir, VIP Seller Hub, License API or Elite API. Import it from the correct API first.", "err")
            elif old:
                same = old["days"] == days and (old["hours"] or 0) == hours
                name = old["name"] if same else plan_label(days, hours)
                price = num(request.form.get("price"))
                uprice = num(request.form.get("user_price")) or auto_user_price(price)
                pro_usd = num(request.form.get("pro_usd"))
                if pro_usd < 0 or pro_usd >= 100000:
                    flash("Pro Reseller USD price must be between 0 and 99999.99.", "err")
                    return redirect("/admin/products")
                q("UPDATE plans SET name=?, days=?, hours=?, price=?, user_price=?, pro_usd=?, mode=? WHERE id=?",
                  (name, days, hours, price, uprice, pro_usd, mode, plid), commit=True)
                if src:
                    link_plan(plid, src, epid)
        elif a == "bulk_plans":                 # v18.8: every changed plan saved with ONE button
            try:
                rows_ = json.loads(request.form.get("data") or "[]")
            except ValueError:
                rows_ = []
            n_ok, n_bad = 0, 0
            for it in rows_ if isinstance(rows_, list) else []:
                try:
                    plid = int(it.get("id"))
                    n = max(int(num(it.get("days"), 1)), 1)
                    hours = n if it.get("unit") == "hours" else 0
                    days = max(-(-n // 24), 1) if hours else n
                    old = q("SELECT days,hours,name,prov_pid,prov_src,mode FROM plans WHERE id=?", (plid,), one=True)
                    if not old:
                        continue
                    mode = it.get("mode") or old["mode"] or "stock"
                    epid, src = "", ""
                    if mode in ("elite", "vsh", "tahir"):
                        epid = re.sub(r"\s+", "", str(it.get("elite_pid") or ""))
                        if link_check(mode, epid):
                            n_bad += 1
                            continue
                        src, mode = mode, "provider"
                    if mode not in ("stock", "api", "random", "provider"):
                        mode = old["mode"] or "stock"
                    if mode == "provider" and not epid and (not old["prov_pid"] or old["prov_src"] not in ("tahir", "vsh", "lic", "elite")):
                        n_bad += 1
                        continue
                    same = old["days"] == days and (old["hours"] or 0) == hours
                    name = old["name"] if same else plan_label(days, hours)
                    price = num(it.get("price"))
                    uprice = num(it.get("user_price")) or auto_user_price(price)
                    pro_usd = num(it.get("pro_usd"))
                    if pro_usd < 0 or pro_usd >= 100000:
                        n_bad += 1
                        continue
                    q("UPDATE plans SET name=?, days=?, hours=?, price=?, user_price=?, pro_usd=?, mode=? WHERE id=?",
                      (name, days, hours, price, uprice, pro_usd, mode, plid), commit=True)
                    if src:
                        link_plan(plid, src, epid)
                    n_ok += 1
                except (TypeError, ValueError, AttributeError):
                    n_bad += 1
            if n_ok:
                flash("Saved %d plan(s) at once." % n_ok, "ok")
            if n_bad:
                flash("%d plan(s) could not be saved (check the values)." % n_bad, "err")
            if not n_ok and not n_bad:
                flash("Nothing changed.", "ok")
        elif a == "del_plan":
            q("DELETE FROM plans WHERE id=?", (int(request.form["plan_id"]),), commit=True)
        elif a == "product_icon":
            pid = int(num(request.form.get("product_id")))
            cid = request.form.get("emoji_id", "").strip()
            if cid and not re.fullmatch(r"\d{5,25}", cid):
                flash("Premium emoji ID must be numbers only (5-25 digits)", "err")
            elif q("SELECT 1 FROM products WHERE id=?", (pid,), one=True):
                q("UPDATE products SET emoji_id=?, icon_ver=icon_ver+1 WHERE id=?", (cid, pid), commit=True)
                fl = request.files.get("icon")
                if request.form.get("remove_icon"):
                    q("UPDATE products SET icon='' WHERE id=?", (pid,), commit=True)
                elif fl and fl.filename:
                    try:
                        from PIL import Image
                        import io
                        im = Image.open(fl.stream)
                        im.load()
                        im = im.convert("RGBA")
                        im.thumbnail((128, 128))
                        buf = io.BytesIO()
                        im.save(buf, "PNG")
                        q("UPDATE products SET icon=? WHERE id=?", (base64.b64encode(buf.getvalue()).decode(), pid), commit=True)
                    except Exception:
                        flash("That file is not a picture", "err")
                flash("Product icon saved", "ok")
        elif a == "toggle_hidden":
            pid = int(num(request.form.get("product_id")))
            q("UPDATE products SET hidden=CASE WHEN COALESCE(hidden,0)=0 THEN 1 ELSE 0 END WHERE id=?", (pid,), commit=True)
            flash("Product visibility updated", "ok")
        elif a == "del_product":
            q("DELETE FROM products WHERE id=?", (int(request.form["product_id"]),), commit=True)
        elif a in ("set_product_id", "set_plan_id"):
            _kind = "p" if a == "set_product_id" else "l"
            _c = db()
            try:
                idkeep.change_id(_c, _kind, request.form.get("product_id" if _kind == "p" else "plan_id"), request.form.get("new_id"))
                _SET_CACHE.clear()
                flash("%s ID saved: %s" % ("Product" if _kind == "p" else "Plan", int(request.form.get("new_id"))), "ok")
            except ValueError as _e:
                flash(str(_e), "err")
            except sqlite3.Error as _e:
                flash("Could not change the ID: %s" % _e, "err")
            finally:
                _c.close()
        return redirect("/admin/products")
    stock_n = {r[0]: r[1] for r in q("SELECT plan_id, COUNT(*) FROM stock WHERE used=0 GROUP BY plan_id")}
    by_prod = {}
    for pl in q("SELECT * FROM plans ORDER BY (CASE WHEN hours>0 THEN hours*3600 ELSE days*86400 END), id"):
        by_prod.setdefault(pl["product_id"], []).append(dict(pl=pl, stock=stock_n.get(pl["id"], 0)))
    prods = [dict(p=p, plans=by_prod.get(p["id"], []))
             for p in q("SELECT * FROM products ORDER BY (CASE WHEN pos>0 THEN pos ELSE id END), id")]
    try:
        _c = db()
        try:
            idmem = idkeep.remembered(_c)
        finally:
            _c.close()
    except Exception as _e:
        print("[idkeep] %s" % _e)
        idmem = []
    return render_template("admin_products.html", prods=prods, idmem=idmem, page="products")



@app.errorhandler(404)
def admin_404(e):
    """v18.3: a missing admin page (deleted plan, stale link after a restart) never shows a bare 'Not Found'."""
    if request.path.startswith("/admin/") and request.method in ("GET", "POST"):
        if session.get("admin"):
            flash("That page / plan no longer exists - opened Products instead.", "err")
            return redirect("/admin/products")
        return redirect("/admin/login")
    return e


@app.route("/admin/stock/<int:pid>", methods=["GET", "POST"])
@admin_required
def admin_stock(pid):
    pl = q("SELECT pl.*, pr.name pname FROM plans pl JOIN products pr ON pr.id=pl.product_id WHERE pl.id=?",
           (pid,), one=True)
    if not pl:
        flash("This plan no longer exists - opened Products instead.", "err")
        return redirect("/admin/products")
    if request.method == "POST":
        a = request.form.get("action")
        try:
            if a == "add":
                keys = [k.strip() for k in (request.form.get("keys", "") or "").replace("\r", "\n").split("\n") if k.strip()]
                if not keys:
                    flash("Paste at least one key", "err")
                else:
                    now = int(time.time())
                    c_ = db()
                    try:
                        c_.executemany("INSERT INTO stock(plan_id,key,created) VALUES(?,?,?)", [(pid, k, now) for k in keys])
                        c_.commit()
                    finally:
                        c_.close()
                    flash("%d key(s) added" % len(keys), "ok")
            elif a == "edit":
                q("UPDATE stock SET key=? WHERE id=? AND plan_id=? AND used=0",
                  (request.form.get("key", "").strip(), int(request.form["id"]), pid), commit=True)
                flash("Key updated", "ok")
            elif a == "delete":
                q("DELETE FROM stock WHERE id=? AND plan_id=?", (int(request.form["id"]), pid), commit=True)
                flash("Key deleted", "ok")
            elif a == "clear_used":
                q("DELETE FROM stock WHERE plan_id=? AND used=1", (pid,), commit=True)
                flash("Used keys cleared", "ok")
        except Exception as e:
            flash("Could not save: %s" % e, "err")
        return redirect("/admin/stock/%d" % pid)
    rows = q("SELECT * FROM stock WHERE plan_id=? ORDER BY used, id DESC", (pid,))
    return render_template("admin_stock.html", pl=pl, rows=rows, page="products")


# ---- v18.5: separate "Manual Keys" section: pick a product -> its plans -> paste keys (plain page, no background submit)
@app.route("/admin/manual-keys")
@admin_required
def admin_manual_keys():
    stock_n = {r[0]: r[1] for r in q("SELECT plan_id, COUNT(*) FROM stock WHERE used=0 GROUP BY plan_id")}
    prods = q("SELECT * FROM products ORDER BY (CASE WHEN pos>0 THEN pos ELSE id END), id")
    plans_by = {}
    for pl in q("SELECT * FROM plans ORDER BY (CASE WHEN hours>0 THEN hours*3600 ELSE days*86400 END), id"):
        plans_by.setdefault(pl["product_id"], []).append(dict(pl=pl, stock=stock_n.get(pl["id"], 0)))
    sel = int(num(request.args.get("p"), 0))
    cur = next((p for p in prods if p["id"] == sel), None)
    rows = [dict(p=p, n=len(plans_by.get(p["id"], [])), stock=sum(x["stock"] for x in plans_by.get(p["id"], [])))
            for p in prods]
    return render_template("admin_manual_keys.html", rows=rows, cur=cur, plans=plans_by.get(sel, []) if cur else [],
                           page="mkeys")


@app.route("/admin/manual-keys/add", methods=["POST"])
@admin_required
def admin_manual_keys_add():
    try:
        plid = int(request.form.get("plan_id", "0"))
    except ValueError:
        plid = 0
    pl = q("SELECT * FROM plans WHERE id=?", (plid,), one=True)
    if not pl:
        flash("Plan not found", "err")
        return redirect("/admin/manual-keys")
    back = "/admin/manual-keys?p=%d" % pl["product_id"]
    keys = [k.strip() for k in (request.form.get("keys", "") or "").replace("\r", "\n").split("\n") if k.strip()]
    if not keys:
        flash("Paste at least one key", "err")
        return redirect(back)
    try:
        now = int(time.time())
        c_ = db()
        try:
            c_.executemany("INSERT INTO stock(plan_id,key,created) VALUES(?,?,?)", [(plid, k, now) for k in keys])
            c_.commit()
        finally:
            c_.close()
        msg = "%d key(s) added to %s" % (len(keys), pl["name"])
        if request.form.get("make_manual") and (pl["mode"] or "random") == "random":
            q("UPDATE plans SET mode='stock' WHERE id=?", (plid,), commit=True)
            msg += " - plan switched to Manual keys"
        flash(msg, "ok")
    except Exception as e:
        flash("Could not save keys: %s" % e, "err")
    return redirect(back)


@app.route("/admin/plan-api/<int:pid>", methods=["GET", "POST"])
@admin_required
def admin_plan_api(pid):
    pl = q("SELECT pl.*, pr.name pname FROM plans pl JOIN products pr ON pr.id=pl.product_id WHERE pl.id=?",
           (pid,), one=True) or abort(404)
    if request.method == "POST":
        f = request.form
        try:
            for fld in ("ext_headers", "ext_body"):
                if f.get(fld, "").strip():
                    json.loads(f[fld].replace("{days}", "1").replace("{plan}", "x").replace("{product}", "x"))
        except ValueError:
            flash("Headers/Body must be valid JSON", "err")
            return redirect("/admin/plan-api/%d" % pid)
        q("UPDATE plans SET ext_url=?, ext_method=?, ext_headers=?, ext_body=?, ext_path=? WHERE id=?",
          (f.get("ext_url", "").strip(), f.get("ext_method", "POST"), f.get("ext_headers", "").strip(),
           f.get("ext_body", "").strip(), f.get("ext_path", "").strip(), pid), commit=True)
        flash("API settings saved. Set the plan mode to 'External API' on the Products page to use it.", "ok")
        return redirect("/admin/plan-api/%d" % pid)
    return render_template("admin_plan_api.html", pl=pl, page="products")


@app.route("/admin/keys")
@admin_required
def admin_keys():
    rows = q("SELECT k.*, r.username FROM license_keys k JOIN resellers r ON r.id=k.reseller_id ORDER BY k.id DESC LIMIT 500")
    return render_template("admin_keys.html", rows=rows, now=int(time.time()), page="keys")


def send_bounded(chat_id, text, what, wait=7):
    """Send now but NEVER make the page wait longer than `wait` seconds (the send goes on in the background)."""
    box = {}

    def work():
        box["r"] = bot.send_now(chat_id, text, what=what)
    t = threading.Thread(target=work, daemon=True, name="tg-bounded")
    t.start()
    t.join(wait)
    if "r" in box:
        return box["r"]
    return False, ("Telegram did not answer within %d seconds - this server cannot reach Telegram right now "
                   "(see Admin > Telegram > Delivery log)" % wait)


def link_notice(chat_id, username):
    """Tell a freshly linked chat that it is linked; returns (delivered, error) - this IS the delivery test."""
    return send_bounded(chat_id, "✅ <b>%s</b>\n\nYour account <b>%s</b> is now linked. Login codes and purchase "
                                 "alerts will arrive here." % (esc(brand_name()), esc(username)), what="link test (%s)" % username)


def seen_unlinked():
    """People who pressed /start in the bot and are not linked to any reseller yet (newest first)."""
    return q("SELECT * FROM tg_seen WHERE chat_id NOT IN (SELECT tg_chat FROM resellers WHERE tg_chat<>'') "
             "ORDER BY ts DESC LIMIT 12")


@app.route("/admin/resellers", methods=["GET", "POST"])
@admin_required
def admin_resellers():
    if request.method == "POST":
        u, p = request.form.get("username", "").strip(), request.form.get("password", "").strip()
        if not u or not p:
            flash("Username and password required", "err")
        elif same(u.upper(), ADMIN_USER.upper()):
            flash("This username is reserved for the admin", "err")
        elif q("SELECT 1 FROM resellers WHERE lower(username)=lower(?)", (u,), one=True):
            flash("Username already exists", "err")
        else:
            tg = ""                                     # v17.10: resellers are never linked to the bot
            role = "user" if request.form.get("role") == "user" else "reseller"
            if tg and not re.fullmatch(r"-?\d{5,15}", tg):
                flash("Telegram Chat ID must be numbers only", "err")
                return redirect("/admin/resellers")
            try:
                q("INSERT INTO resellers(username,pw,balance,api_key,created,tg_chat,role,otp_on) VALUES(?,?,?,?,?,?,?,?)",
                  (u, generate_password_hash(p), num(request.form.get("credit")), new_api_key(), int(time.time()), tg, role,
                   0 if role == "user" else 1), commit=True)
                if tg:
                    ok, err = link_notice(tg, u)
                    flash("Reseller created. " + ("Telegram linked - test message delivered." if ok
                                                  else "Telegram saved BUT delivery failed: %s" % err), "ok" if ok else "err")
                else:
                    flash("Reseller created", "ok")
            except sqlite3.IntegrityError:
                flash("Username already exists", "err")
        return redirect("/admin/resellers")
    if request.args.get("role") == "user":
        return redirect("/admin/users")
    return render_accounts("reseller")


def render_accounts(kind):
    """ONE list for resellers and ONE for users (never mixed): tabs Active / Banned / Deleted + search."""
    st = request.args.get("st", "active")
    st = st if st in ("active", "banned", "deleted") else "active"
    sq = request.args.get("q", "").strip()
    roles = "r.role='user'" if kind == "user" else "r.role!='user'"
    cond = {"active": "r.deleted=0 AND r.active=1", "banned": "r.deleted=0 AND r.active=0", "deleted": "r.deleted=1"}[st]
    args = []
    if sq:
        cond += " AND lower(r.username) LIKE ?"
        args.append("%" + sq.lower() + "%")
    rows = q("SELECT r.*, (SELECT COUNT(*) FROM license_keys k WHERE k.reseller_id=r.id) kc FROM resellers r "
             "WHERE %s AND %s ORDER BY r.id DESC LIMIT 500" % (roles, cond), args)
    c = q("SELECT SUM(deleted=0 AND active=1) a, SUM(deleted=0 AND active=0) b, SUM(deleted=1) d FROM resellers r WHERE %s" % roles, one=True)
    cnt = dict(active=c["a"] or 0, banned=c["b"] or 0, deleted=c["d"] or 0)
    rows = [dict(x, display_balance=("$%.2f" % float(x["usd_balance"] or 0)) if x["role"] == "pro" else money_txt(x["balance"])) for x in rows]
    return render_template("admin_accounts.html", pro_day=get_setting("pro_add_day", "1"), pro_hour=get_setting("pro_add_hour", "0"), kind=kind, rows=rows, st=st, sq=sq, cnt=cnt, seen=seen_unlinked(),
                           base="/admin/users" if kind == "user" else "/admin/resellers",
                           page="users" if kind == "user" else "resellers")


@app.route("/admin/users", methods=["GET", "POST"])
@admin_required
def admin_users():
    if request.method == "POST":
        u, p = request.form.get("username", "").strip(), request.form.get("password", "").strip()
        if not u or not p:
            flash("Username and password required", "err")
        elif same(u.upper(), ADMIN_USER.upper()):
            flash("This username is reserved for the admin", "err")
        elif q("SELECT 1 FROM resellers WHERE lower(username)=lower(?)", (u,), one=True):
            flash("Username already exists", "err")
        else:
            try:
                q("INSERT INTO resellers(username,pw,balance,api_key,created,role,otp_on) VALUES(?,?,?,?,?,?,?)",
                  (u, generate_password_hash(p), num(request.form.get("credit")), new_api_key(), int(time.time()), "user", 0), commit=True)
                flash("User created", "ok")
            except sqlite3.IntegrityError:
                flash("Username already exists", "err")
        return redirect("/admin/users")
    return render_accounts("user")


@app.route("/admin/account/<int:rid>/<act>", methods=["POST"])
@admin_required
def admin_account_action(rid, act):
    """Ban / Unban / Delete (soft, can be undone) / Restore / Delete forever (only from the Deleted tab)."""
    r = q("SELECT * FROM resellers WHERE id=?", (rid,), one=True) or abort(404)
    if act == "ban":
        q("UPDATE resellers SET active=0 WHERE id=?", (rid,), commit=True)
        flash("%s is BANNED (cannot login, API stops)" % r["username"], "ok")
    elif act == "unban":
        q("UPDATE resellers SET active=1 WHERE id=?", (rid,), commit=True)
        flash("%s is unbanned" % r["username"], "ok")
    elif act == "delete":
        q("UPDATE resellers SET deleted=1, deleted_at=? WHERE id=?", (int(time.time()), rid), commit=True)
        flash("%s moved to Deleted. You can restore it any time." % r["username"], "ok")
    elif act in ("pro", "unpro"):
        try:
            flash(prousd.convert(rid, act == "pro"), "ok")
        except ValueError as e:
            flash(str(e), "err")
    elif act == "restore":
        q("UPDATE resellers SET deleted=0, deleted_at=0 WHERE id=?", (rid,), commit=True)
        flash("%s restored" % r["username"], "ok")
    elif act == "purge":
        if not r["deleted"]:
            flash("Delete the account first, then you can delete it forever", "err")
        else:
            q("DELETE FROM resellers WHERE id=?", (rid,), commit=True)
            flash("%s deleted forever" % r["username"], "ok")
    nxt = request.form.get("next", "")
    return redirect(nxt if nxt.startswith("/admin/") and "//" not in nxt else ("/admin/users" if r["role"] == "user" else "/admin/resellers"))


@app.route("/admin/reseller/<int:rid>", methods=["GET", "POST"])
@admin_required
def admin_reseller(rid):
    r = q("SELECT * FROM resellers WHERE id=?", (rid,), one=True) or abort(404)
    if request.method == "POST":
        a = request.form.get("action")
        if a == "credit":
            amt = abs(num(request.form.get("amount")))
            op = request.form.get("op", "add")
            if op == "sub":
                amt = -amt
            elif num(request.form.get("amount")) < 0:          # old behaviour: a negative number also deducts
                amt = num(request.form.get("amount"))
            if amt == 0:
                flash("Enter an amount", "err")
            else:
                wallet = "usd_balance" if r["role"] == "pro" else "balance"
                prousd.USD.set(r["role"] == "pro")
                before = r[wallet]
                q("UPDATE resellers SET %s=ROUND(MAX(%s+?,0),2) WHERE id=?" % (wallet, wallet), (amt, rid), commit=True)
                after = q("SELECT %s FROM resellers WHERE id=?" % wallet, (rid,), one=True)[0]
                if amt > 0:
                    try:
                        notify_topup(q("SELECT * FROM resellers WHERE id=?", (rid,), one=True), amt, "Admin panel")
                    except Exception:
                        pass
                    flash("Added %s. New balance %s" % (money_txt(amt), money_txt(after)), "ok")
                elif before + amt < 0:
                    flash("Balance cannot go below 0 - deducted only %s. New balance %s" % (money_txt(before - after), money_txt(after)), "ok")
                else:
                    flash("Deducted %s. New balance %s" % (money_txt(-amt), money_txt(after)), "ok")
        elif a == "password" and request.form.get("password", "").strip():
            q("UPDATE resellers SET pw=? WHERE id=?", (generate_password_hash(request.form["password"].strip()), rid), commit=True)
            flash("Password changed", "ok")
        elif a == "toggle":
            q("UPDATE resellers SET active=1-active WHERE id=?", (rid,), commit=True)
        elif a == "make_reseller" and r["role"] == "user":
            q("UPDATE resellers SET role='reseller', otp_on=1, bulk_up=0 WHERE id=?", (rid,), commit=True)
            set_setting("upg_%d" % rid, "1")
            flash("%s is a RESELLER now" % r["username"], "ok")
        elif a in ("tg", "tg_test"):
            flash("Telegram linking of resellers / users is removed. Only the admin is linked to the bot.", "err")
        elif a == "tg_old":
            tg = request.form.get("tg_chat", "").strip()
            if tg and not re.fullmatch(r"-?\d{5,15}", tg):
                flash("Telegram Chat ID must be numbers only", "err")
            else:
                q("UPDATE resellers SET tg_chat=? WHERE id=?", (tg, rid), commit=True)
                if tg:
                    ok, err = link_notice(tg, r["username"])
                    flash("Telegram linked - test message delivered to that chat." if ok else
                          "Chat ID saved BUT the test message failed: %s" % err, "ok" if ok else "err")
                else:
                    flash("Telegram unlinked", "ok")
        elif a == "tg_alert_toggle":
            if not (r["tg_chat"] or "").strip() and not r["tg_alert"]:
                flash("Save the Telegram Chat ID first, then switch alerts ON", "err")
            else:
                q("UPDATE resellers SET tg_alert=1-COALESCE(tg_alert,0) WHERE id=?", (rid,), commit=True)
                flash("Telegram alerts are now %s for %s" % ("OFF" if r["tg_alert"] else "ON", r["username"]), "ok")
        elif a == "tg_low":
            q("UPDATE resellers SET low_bal=? WHERE id=?", (max(num(request.form.get("low_bal"), 50), 0), rid), commit=True)
            flash("Low balance limit saved", "ok")
        elif a == "tg_test_old":
            if not r["tg_chat"]:
                flash("No Chat ID saved for this reseller yet", "err")
            else:
                ok, err = link_notice(r["tg_chat"], r["username"])
                flash("Test message delivered" if ok else "Delivery failed: %s" % err, "ok" if ok else "err")
        elif a == "otp_toggle":
            q("UPDATE resellers SET otp_on=1-otp_on WHERE id=?", (rid,), commit=True)
            flash("Login verification changed", "ok")
        elif a == "prices":
            for pl in q("SELECT id FROM plans"):
                v = request.form.get("p_%d" % pl["id"], "").strip()
                if r["role"] == "pro":
                    if v == "":
                        q("DELETE FROM pro_prices WHERE reseller_id=? AND plan_id=?", (rid, pl["id"]), commit=True)
                    else:
                        q("INSERT OR REPLACE INTO pro_prices(reseller_id,plan_id,usd) VALUES(?,?,?)",
                          (rid, pl["id"], max(num(v), 0)), commit=True)
                elif v == "":
                    q("DELETE FROM custom_prices WHERE reseller_id=? AND plan_id=?", (rid, pl["id"]), commit=True)
                else:
                    q("INSERT OR REPLACE INTO custom_prices(reseller_id,plan_id,price) VALUES(?,?,?)",
                      (rid, pl["id"], num(v)), commit=True)
            flash("Pro USD prices saved" if r["role"] == "pro" else "Custom INR prices saved", "ok")
        elif a in ("delete", "restore", "purge"):
            return admin_account_action(rid, a)
        return redirect("/admin/reseller/%d" % rid)
    cat = catalog(rid)
    pinfo = {x["id"]: dict(cost=float(x["cost"] or 0), norm=float(user_price_of(x) if r["role"] == "user" else ((prousd.price(rid, x["id"]) or 0) if r["role"] == "pro" else x["price"]) or 0))
             for x in q("SELECT * FROM plans")}
    r = prousd.view(r)
    return render_template("admin_reseller.html", r=r, cat=cat, pinfo=pinfo, seen=seen_unlinked(), page="resellers")


@app.route("/admin/gateway", methods=["GET", "POST"])
@admin_required
def admin_gateway():
    test = None
    if request.method == "POST":
        f = request.form
        a = f.get("action")
        if a == "set_ps":                               # each button switches its own method ON / OFF
            gw, sel = f.get("gw", ""), sitepay.selected()
            if gw not in sitepay.METHODS:
                sel = []
            elif gw in sel:
                sel.remove(gw)
            else:
                if gw == "phonepe" and sitepay._ready(gw):
                    good, why = sitepay.gateway_has(gw)
                    if not good:
                        flash(why, "err")
                        return redirect("/admin/gateway")
                sel.append(gw)
            set_setting("ps_on", ",".join(sel) or "none")
            set_setting("ps_active", "")
            if gw in sel and gw not in sitepay.enabled():
                flash("%s is ON, but its details are not complete yet. Fill them and press Save & Connect." % sitepay.NAMES[gw], "err")
            else:
                flash("ON now: " + (" + ".join(sitepay.NAMES[m] for m in sitepay.enabled()) or "nothing (Payment System is OFF)"), "ok")
            return redirect("/admin/gateway")
        if a == "save_bn":
            if f.get("bn_key", "").strip():
                set_setting("bn_key", f["bn_key"].strip())
            if f.get("bn_secret", "").strip():
                set_setting("bn_secret", f["bn_secret"].strip())
            try:
                rate = float(f.get("bn_rate", "0") or 0)
            except ValueError:
                rate = 0
            if rate <= 0:
                flash("Enter the rate: how many Rs = 1 USDT (for example 92)", "err")
            else:
                set_setting("bn_rate", str(rate))
                set_setting("bn_on", "1" if f.get("bn_on") else "0")
                flash("Binance settings saved", "ok")
            return redirect("/admin/gateway")
        if a == "test_bn":
            try:
                d = bn_create("TEST%s" % secrets.token_hex(6), 1)
                test = dict(ok=True, svg=safe_svg(d["pay_uri"]) if d["pay_uri"] else "", img=d["qr_url"], order="Binance test (1 USDT, never credited)",
                            who="Binance", note="Connected successfully. Binance Pay API accepted the signed request.")
            except Exception as e:
                test = dict(ok=False, msg=str(e), who="Binance")
        if a == "save_common":
            amts = sorted({int(x) for x in re.split(r"[,\s]+", f.get("amounts", "")) if x.isdigit() and 1 <= int(x) <= 100000})
            if amts:
                set_setting("wallet_amounts", ",".join(str(x) for x in amts[:12]))
            up = f.get("upgrade_price", "").strip()
            if up == "" or up.isdigit():
                set_setting("upgrade_price", up or "0")
            flash("Saved", "ok")
            return redirect("/admin/gateway")
        if a == "save_ps":                              # save the accounts, then test them (Save & Connect)
            set_setting("ps_on", ",".join(m for m in f.getlist("ps_on") if m in sitepay.METHODS) or "none")
            set_setting("ps_active", "")
            for k, mx in (("ps_gw_url", 200), ("ps_fp_gmail", 120), ("ps_fp_upi", 80), ("ps_fp_shop", 60)):
                if k in f:
                    set_setting(k, f.get(k, "").strip()[:mx])
            u0 = get_setting("ps_gw_url", "").strip().rstrip("/")
            if u0 and not u0.startswith(("http://", "https://")):
                set_setting("ps_gw_url", "https://" + u0)
            if f.get("ps_gw_token", "").strip():        # empty = keep the saved token
                set_setting("ps_gw_token", f["ps_gw_token"].strip()[:200])
            if f.get("ps_fp_pw", "").strip():           # empty = keep the saved password
                set_setting("ps_fp_pw", "".join(f["ps_fp_pw"].split())[:40])
            try:
                mn = min(max(int(float(f.get("ps_minutes", "5") or 5)), 2), 30)
            except ValueError:
                mn = 5
            set_setting("ps_minutes", str(mn))
            ok, msg, uri = sitepay.connect_test()
            set_setting("ps_connected", "1" if ok else "0")
            who = " + ".join(sitepay.NAMES[m] for m in sitepay.selected()) or "Payment"
            if "phonepe" in sitepay.selected() and sitepay._ready("phonepe") and not sitepay.gateway_has("phonepe")[0]:
                set_setting("ps_on", ",".join(m for m in sitepay.selected() if m != "phonepe") or "none")   # never show a broken choice
            test = dict(ok=ok, msg=msg, note=msg, svg=safe_svg(uri) if (ok and uri) else "", img="", order="TEST (never credited)", who=who)
    tops = q("SELECT t.*, r.username FROM topups t JOIN resellers r ON r.id=t.reseller_id ORDER BY t.id DESC LIMIT 20")
    ps_on, ps_err = sitepay.status_line()
    pw_saved = bool("".join(get_setting("ps_fp_pw").split()))
    return render_template("admin_gateway.html", ps_on=ps_on, ps_err=ps_err, ps_conn=get_setting("ps_connected") == "1", ps_pw_saved=pw_saved,
                           ps_list=sitepay.selected(), ps_gw_url=get_setting("ps_gw_url"),
                           ps_gw_tok_saved=bool(get_setting("ps_gw_token").strip()), ps_fp_gmail=get_setting("ps_fp_gmail"), ps_fp_upi=get_setting("ps_fp_upi"),
                           ps_fp_shop=get_setting("ps_fp_shop"), ps_minutes=sitepay.minutes(),
                           test=test, tops=tops, amounts=", ".join(str(x) for x in wallet_amounts()), active=gw_active(),
                           upgrade_price=upgrade_price(),
                           bn_hook=request.host_url.rstrip("/").replace("http://", "https://", 1) + "/bnpay/webhook",
                           bn_tail=bn_conf()[0][-4:], bn_sec=bool(bn_conf()[1]), bn_rate=bn_conf()[2], bn_on=get_setting("bn_on", "0") == "1", page="gateway")


@app.route("/admin/telegram", methods=["GET", "POST"])
@admin_required
def admin_telegram():
    if request.method == "POST":
        f = request.form
        a = f.get("action")
        if a == "save":
            tok = f.get("token", "").strip()
            adm_id = f.get("admin_id", "").strip()
            if adm_id and not re.fullmatch(r"-?\d{5,15}", adm_id):
                flash("Admin Chat ID must be numbers only", "err")
                return redirect("/admin/telegram")
            if tok:
                if not re.fullmatch(r"\d{6,12}:[\w-]{30,60}", tok):
                    flash("That does not look like a bot token (from @BotFather)", "err")
                    return redirect("/admin/telegram")
                ok, info = bot.check_token(tok)            # ask Telegram BEFORE saving
                if not ok and ("unauthorized" in info.lower() or "not found" in info.lower()):
                    flash("Telegram rejected this token - not saved. (%s)" % info, "err")
                    return redirect("/admin/telegram")
                if tok != tg_token():
                    set_setting("tg_token", tok)
                    bot.token_changed()                    # the bot switches to the new token right now
                if ok:
                    flash("New token saved - @%s is running now. No redeploy needed." % info.get("username", "bot"), "ok")
                else:
                    flash("Token saved, but Telegram could not be reached to check it (%s)." % info, "err")
            set_setting("otp_global", "1" if f.get("otp_global") else "0")
            set_setting("prem_on", "1" if f.get("prem_on") else "0")
            if not tok:
                flash("Telegram settings saved", "ok")
        elif a == "clear_token":
            flash("For security the bot token cannot be removed - paste a NEW token and press Save to replace it.", "err")
        elif a == "chatid_start":
            new = f.get("new_chat", "").strip()
            if not re.fullmatch(r"-?\d{5,15}", new):
                flash("Chat ID must be numbers only", "err")
            elif rl_blocked("otp-send:-1", 5, 600):
                flash("Too many codes requested. Wait a few minutes.", "err")
            else:
                rl_hit("otp-send:-1")
                session["adm_newchat"] = dict(id=new, ts=int(time.time()))
                send_otp(admin_pseudo(-1, new), force=True)
                flash("A confirm code is being sent to the NEW chat. That chat must have pressed START in the bot.", "ok")
        elif a == "chatid_confirm":
            pend = session.get("adm_newchat")
            if not pend or time.time() - pend["ts"] > 600:
                session.pop("adm_newchat", None)
                flash("Request expired. Start again.", "err")
            elif rl_blocked("otp:-1", 6, 600):
                flash("Too many wrong codes. Wait 10 minutes.", "err")
            else:
                ok, msg = check_otp(-1, f.get("code", ""))
                if ok:
                    old = tg_admin()
                    set_setting("tg_admin", pend["id"])
                    session.pop("adm_newchat", None)
                    note = "<blockquote>\U0001F510 <b>ADMIN CHAT CHANGED</b></blockquote>\nAdmin login codes and alerts now go to the chat ending <code>%s</code>." % esc(pend["id"][-4:])
                    if old and old != pend["id"]:
                        bot.send(old, note, what="admin chat changed (old)")
                    bot.send(pend["id"], note, what="admin chat changed (new)")
                    flash("Admin Chat ID changed. Login codes now go to the new chat.", "ok")
                else:
                    rl_hit("otp:-1")
                    flash(msg, "err")
        elif a == "chatid_cancel":
            session.pop("adm_newchat", None)
        elif a == "reset_emoji":
            set_setting("emoji_map", "{}")
            bot.refresh_map()
            schedule_emoji_backup()
            flash("Emoji choices reset to automatic", "ok")
        elif a == "test_alert":
            ok, err = send_bounded(tg_admin(), purchase_text("SAMPLE PRODUCT", 1, 20, 824.44, "5456242 : 49892697",
                                                             "panel", buyer=brand_name()), what="sample alert")
            flash("Sample alert sent to your Telegram" if ok else "Could not send: %s" % err, "ok" if ok else "err")
        elif a == "test":
            ok, err = send_bounded(tg_admin(), "\u2705 <b>%s</b>\nTest message - the bot is connected." % esc(brand_name()),
                                   what="admin test")
            flash("Test message sent to your Telegram" if ok else "Could not send: %s" % err, "ok" if ok else "err")
        elif a == "test_reseller" and False:
            r = q("SELECT * FROM resellers WHERE id=?", (int(num(f.get("id"))),), one=True)
            if r and r["tg_chat"]:
                ok, err = link_notice(r["tg_chat"], r["username"])
                flash(("Delivered to %s" % r["username"]) if ok else "%s: delivery FAILED - %s" % (r["username"], err),
                      "ok" if ok else "err")
            else:
                flash("That reseller has no Chat ID", "err")
        return redirect("/admin/telegram")
    me = bot.me_cached() if tg_token() else None
    rs = q("SELECT id, username, tg_chat, otp_on, notify, active FROM resellers ORDER BY (tg_chat='' OR tg_chat IS NULL), username")
    return render_template("admin_telegram.html", me=me, has_token=bool(tg_token()), tail=tg_token()[-4:],
                           admin_id=tg_admin(),
                           otp_global=otp_global_on(), rs=rs, log=list(bot.log), poll_err=bot.poll_err, me_err=bot.me_err,
                           sent_ok=bot.sent_ok, sent_fail=bot.sent_fail, seen=seen_unlinked(),
                           tok_src=tg_token_source(), roles=emoji_roles(), extras=emoji_extras(),
                           cat=bot.catalog(), n_over=len(emoji_overrides()),
                           prem_on=get_setting("prem_on", "1") == "1", prem=bot.status(), page="telegram",
                           chat_pending=mask_id((session.get("adm_newchat") or {}).get("id", "")), admin_mask=mask_id(tg_admin()))


def emoji_roles():
    ov, out = emoji_overrides(), []
    for em, label in EMOJI_ROLES:
        cid = ov.get(em) or bot.emap.get(em.replace("\ufe0f", "")) or ""
        out.append(dict(em=em, label=label, cid=cid, manual=bool(ov.get(em)), mine=ov.get(em) or ""))
    return out


def emoji_extras():
    """Emoji added by the admin that are not in the fixed list (Admin > Telegram > Emoji ID manager > Add any emoji)."""
    known = {e for e, _ in EMOJI_ROLES}
    return [dict(em=k, cid=v) for k, v in emoji_overrides().items() if k not in known]


def valid_emoji_key(k):
    """A plain emoji (1-12 characters, no letters/digits/spaces) that can be replaced by a premium emoji."""
    k = (k or "").strip()
    return 0 < len(k) <= 12 and not re.search(r"[A-Za-z0-9\s<>&]", k) and any(ord(c) > 0x2000 for c in k)


@app.route("/picon/<int:pid>")
def product_icon(pid):
    r = q("SELECT icon FROM products WHERE id=?", (pid,), one=True)
    if not r or not r["icon"]:
        abort(404)
    resp = make_response(base64.b64decode(r["icon"]))
    resp.headers["Content-Type"] = "image/png"
    resp.headers["Cache-Control"] = "public, max-age=604800"
    return resp


@app.route("/emoji/<cid>")
def public_emoji(cid):
    """Picture of a Telegram premium emoji (product icon). Only for logged-in people."""
    if not (session.get("rid") or session.get("admin")) or not re.fullmatch(r"\d{5,25}", cid):
        abort(404)
    return admin_emoji_thumb.__wrapped__(cid)


@app.route("/admin/emoji/thumb/<cid>")
@admin_required
def admin_emoji_thumb(cid):
    if not re.fullmatch(r"\d{5,25}", cid):
        abort(404)
    try:
        t = bot.thumb(cid)
    except Exception:
        t = None
    if not t:
        abort(404)
    resp = make_response(t[0])
    resp.headers["Content-Type"] = t[1]
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


@app.route("/admin/emoji/set", methods=["POST"])
@admin_required
def admin_emoji_set():
    """Set / clear the premium emoji ID of ONE plain emoji (any emoji, not only the fixed list)."""
    d = request.get_json(silent=True) or {}
    role, cid = str(d.get("role") or "").strip(), re.sub(r"\D", "", str(d.get("cid") or ""))
    if not valid_emoji_key(role) or (cid and not re.fullmatch(r"\d{5,25}", cid)):
        return jsonify(ok=False, msg="Wrong emoji or ID (the ID is only digits, e.g. 5368324170671202286)"), 400
    found = None
    if cid:
        try:                                    # ask Telegram if this ID really exists (so a typo is caught at once)
            found = bool(bot.lookup(cid))
        except Exception:
            found = None                        # Telegram not reachable now: still save it
    m = emoji_overrides()
    if cid:
        m[role] = cid
    else:
        m.pop(role, None)
    set_setting("emoji_map", json.dumps(m))
    bot.refresh_map()
    schedule_emoji_backup()
    return jsonify(ok=True, cid=cid or bot.emap.get(role.replace("\ufe0f", ""), ""), found=found)


@app.route("/admin/emoji/bulk", methods=["POST"])
@admin_required
def admin_emoji_bulk():
    """Paste many lines like  '✅ 5368324170671202286'  (exactly what the bot's /emojis reply gives)."""
    txt = str((request.get_json(silent=True) or {}).get("text") or "")
    m, n = emoji_overrides(), 0
    for line in txt.splitlines():
        mm = re.match(r"^\s*(\S{1,12}?)\s*[:=>\-\u2192]*\s*(\d{5,25})\s*$", line)
        if mm and valid_emoji_key(mm.group(1)):
            m[mm.group(1)] = mm.group(2)
            n += 1
    if n:
        set_setting("emoji_map", json.dumps(m))
        bot.refresh_map()
        schedule_emoji_backup()
    return jsonify(ok=bool(n), n=n)


@app.route("/admin/broadcast", methods=["GET", "POST"])
@admin_required
def admin_broadcast():
    if request.method == "POST":
        f = request.form
        if f.get("action") == "delete":
            bid = int(num(f.get("id")))
            q("DELETE FROM broadcasts WHERE id=?", (bid,), commit=True)
            q("DELETE FROM broadcast_reads WHERE broadcast_id=?", (bid,), commit=True)
        elif not f.get("body", "").strip():
            flash("Write a message first", "err")
        else:
            tgt = f.get("target", "all")
            rid = None if tgt == "all" else int(num(tgt))
            q("INSERT INTO broadcasts(reseller_id,title,body,created) VALUES(?,?,?,?)",
              (rid, f.get("title", "").strip(), f["body"].strip(), int(time.time())), commit=True)
            flash("Broadcast sent to %s" % ("all resellers" if rid is None else "1 reseller"), "ok")
        return redirect("/admin/broadcast")
    rows = q("SELECT b.*, r.username, EXISTS(SELECT 1 FROM broadcast_voice v WHERE v.broadcast_id=b.id) voice FROM broadcasts b LEFT JOIN resellers r ON r.id=b.reseller_id ORDER BY b.id DESC LIMIT 50")
    return render_template("admin_broadcast.html", rows=rows, rs=q("SELECT id, username FROM resellers ORDER BY username"),
                           page="broadcast")


@app.route("/admin/music/metadata", methods=["POST"])
@admin_required
def admin_music_metadata():
    info = _music_link_info(request.form.get("url", ""))
    if not info:
        return jsonify({"ok": False, "error": "Paste a valid YouTube or Spotify link."}), 400
    return jsonify({"ok": True, "title": info.get("title") or "", "kind": info["kind"], "url": info["url"], "embed_url": info.get("embed_url", "")})


@app.route("/admin/music", methods=["GET", "POST"])
@admin_required
def admin_music():
    if request.method == "POST":
        if request.form.get("action") == "delete":
            m = q("SELECT * FROM music WHERE id=?", (int(request.form["id"]),), one=True)
            if m:
                if m["url"].startswith("/media/"):
                    try:
                        os.remove(os.path.join(MUSIC_DIR, m["url"][7:]))
                    except OSError:
                        pass
                q("DELETE FROM music WHERE id=?", (m["id"],), commit=True)
        elif request.form.get("action") == "move":
            rows_ = [x["id"] for x in q("SELECT id FROM music ORDER BY pos, id")]
            try:
                i = rows_.index(int(request.form.get("id", "0")))
            except ValueError:
                i = -1
            j = i - 1 if request.form.get("dir") == "up" else i + 1
            if i >= 0 and 0 <= j < len(rows_):
                rows_[i], rows_[j] = rows_[j], rows_[i]
                for n_, mid_ in enumerate(rows_, 1):
                    q("UPDATE music SET pos=? WHERE id=?", (n_, mid_), commit=True)
        elif q("SELECT COUNT(*) FROM music", one=True)[0] >= MAX_MUSIC:
            flash("Maximum %d songs allowed" % MAX_MUSIC, "err")
        else:
            title = request.form.get("title", "").strip()
            f = request.files.get("file")
            url = request.form.get("url", "").strip()
            if f and f.filename:
                ext = os.path.splitext(f.filename)[1].lower()
                if ext not in (".mp3", ".m4a", ".aac", ".wav", ".ogg", ".oga", ".opus", ".flac", ".webm", ".mp4"):
                    flash("Audio files only (mp3, m4a, wav, ogg, flac ...)", "err")
                    return redirect("/admin/music")
                name = "%s_%s%s" % (secrets.token_hex(4), secure_filename(os.path.splitext(f.filename)[0])[:60], ext)
                try:
                    f.save(os.path.join(MUSIC_DIR, name))
                except OSError as e:
                    flash("Could not save the file: %s" % str(e)[:100], "err")
                    return redirect("/admin/music")
                # an uploaded file is added straight away (it must NOT go through the "download from URL" step below)
                q("INSERT INTO music(title,url,pos) VALUES(?,?,(SELECT COALESCE(MAX(pos),0)+1 FROM music))",
                  (title or os.path.splitext(f.filename)[0][:200], "/media/" + name), commit=True)
                flash("Song uploaded and added to Music.", "ok")
                return redirect("/admin/music")
            if url:
                link_info = _music_link_info(url)
                if link_info:
                    # YouTube and Spotify remain on their official embed players.
                    url = link_info["url"]
                    title = title or link_info.get("title") or ("YouTube song" if link_info["kind"] == "youtube" else "Spotify song")
                    q("INSERT INTO music(title,url,pos) VALUES(?,?,(SELECT COALESCE(MAX(pos),0)+1 FROM music))", (title, url), commit=True)
                    flash("Song link added. It will play using the official provider player.", "ok")
                else:
                    # A direct audio file URL is downloaded into this website's server storage.
                    try:
                        local_url, detected_title = _download_direct_audio(url)
                        q("INSERT INTO music(title,url,pos) VALUES(?,?,(SELECT COALESCE(MAX(pos),0)+1 FROM music))", (title or detected_title, local_url), commit=True)
                        flash("Audio downloaded to website storage and added to Music.", "ok")
                    except ValueError as e:
                        flash(str(e), "err")
            else:
                flash("Upload a file or paste a direct audio URL", "err")
        return redirect("/admin/music")
    return render_template("admin_music.html", rows=q("SELECT * FROM music ORDER BY pos, id"), mx=MAX_MUSIC, page="music")


# ---------------------------------------------------------------- admin: main API
@app.route("/admin/main-api", methods=["GET", "POST"])
@admin_required
def admin_main_api():
    if request.method == "POST":
        if request.form.get("action") == "toggle":
            set_setting("api_tahir_enabled", "0" if api_enabled("tahir") else "1")
            flash("Tahir API is now %s." % ("ON" if api_enabled("tahir") else "OFF"), "ok")
            return redirect("/admin/main-api")
        if request.form.get("action") == "save":
            tok = request.form.get("token", "").strip()
            if tok and tok != prov_token():
                set_setting("tahir_token", tok)
                set_setting("tahir_catalog", "")          # other account -> old product list is useless
        st = prov_status()
        if st["ok"]:
            flash("Connect successful - balance %s (USD %s)" % (_cur(st["balance"]), "%g" % st.get("balance_usd", 0)), "ok")
        else:
            flash("Not connected: %s" % st["msg"], "err")
        return redirect("/admin/main-api")
    try:
        st = json.loads(get_setting("tahir_status"))
    except ValueError:
        st = None
    tok = prov_token()
    return render_template("admin_mapi.html", tail=tok[-4:] if tok else "", st=st, enabled=api_enabled("tahir"), page="mapi")


@app.route("/admin/main-api/products", methods=["GET", "POST"])
@admin_required
def admin_main_api_products():
    mr0, mu0 = markups()
    if request.method == "POST":
        mr = max(num(request.form.get("mk_res"), mr0), 0.0)
        mu = max(num(request.form.get("mk_user"), mu0), 0.0)
        set_setting("markup_reseller", ("%g" % mr))
        set_setting("markup_user", ("%g" % mu))
        scope = request.form.get("scope")
        try:
            cat = load_catalog(refresh=(scope in ("sync", "new")))      # "new" always asks the API for its newest list
        except Exception as e:
            flash("Could not load products: %s" % e, "err")
            return redirect("/admin/main-api/products")
        rows = catalog_plans(cat)

        def prices(cost):
            return round(cost * (1 + mr / 100.0), 2), round(cost * (1 + mu / 100.0), 2)
        if scope == "sync":                      # re-price every plan already imported, using fresh costs
            n = 0
            for pl in q("SELECT id, prov_pid FROM plans WHERE prov_src='tahir'"):
                hit = rows.get(pl["prov_pid"])
                if hit:
                    cost = float(hit[1].get("price") or 0)
                    rp, up = prices(cost)
                    d_days, d_hours, d_name = duration_parts(hit[1].get("name"), hit[1])
                    q("UPDATE plans SET name=?, days=?, hours=?, cost=?, price=?, user_price=? WHERE id=?",
                      (d_name, d_days, d_hours, cost, rp, up, pl["id"]), commit=True)
                    n += 1
            flash("Prices updated for %d imported plan(s): reseller +%g%%, user +%g%%." % (n, mr, mu), "ok")
            return redirect("/admin/main-api/products")
        have = set()
        for r_ in q("SELECT prov_pid FROM plans WHERE prov_src='tahir'"):
            try:
                have.add(int(r_[0]))
            except (TypeError, ValueError):
                pass
        if scope == "all":
            ids = list(rows)
        elif scope == "new":                     # v18.2: only plans that are not on the site yet
            ids = [pid_ for pid_ in rows if pid_ not in have]
            if not ids:
                flash("No new products - everything from the Tahir API is already on your site.", "ok")
                return redirect("/admin/main-api/products")
        else:                                    # selected (plan ids are numbers, the form sends text)
            ids = []
            for x in request.form.getlist("pid"):
                try:
                    if int(x) in rows and int(x) not in ids:
                        ids.append(int(x))
                except (TypeError, ValueError):
                    pass
        if not ids:
            flash("Nothing selected. Tick the products / plans you want to add.", "err")
            return redirect("/admin/main-api/products")
        overwrite = bool(request.form.get("overwrite"))
        new_pl = upd = skip = new_pr = 0
        for pid in ids:
            p, pl = rows[pid]
            cost = float(pl.get("price") or 0)
            rp, up = prices(cost)
            ex = q("SELECT id FROM plans WHERE prov_pid=? AND prov_src='tahir'", (pid,), one=True)
            if ex:
                d_days, d_hours, d_name = duration_parts(pl.get("name"), pl)
                if overwrite:
                    q("UPDATE plans SET name=?, days=?, hours=?, cost=?, price=?, user_price=? WHERE id=?",
                      (d_name, d_days, d_hours, cost, rp, up, ex["id"]), commit=True)
                    upd += 1
                else:
                    q("UPDATE plans SET name=?, days=?, hours=? WHERE id=?", (d_name, d_days, d_hours, ex["id"]), commit=True)
                    skip += 1
                continue
            pname = (p.get("name") or "Product %s" % p.get("product_id")).strip()
            pr = q("SELECT id FROM products WHERE lower(src_name)=lower(?) OR lower(name)=lower(?) ORDER BY id", (pname, pname), one=True)
            if pr:
                prid = pr["id"]
            else:
                prid = q("INSERT INTO products(name,src_name,pos) VALUES(?,?,?)", (pname, pname, next_prod_pos()), commit=True)
                new_pr += 1
            days, hours, name = duration_parts(pl.get("name"), pl)
            q("INSERT INTO plans(product_id,name,days,hours,price,user_price,cost,mode,prov_pid,prov_src) VALUES(?,?,?,?,?,?,?,?,?,?)",
              (prid, name, max(days, 1), hours, rp, up, cost, "provider", pid, "tahir"), commit=True)
            new_pl += 1
        flash("Added %d plan(s) (%d new product(s)). Prices updated: %d. Already there (skipped): %d."
              % (new_pl, new_pr, upd, skip), "ok")
        return redirect("/admin/main-api/products")
    cat, err = None, None
    try:
        stale = True
        try:
            stale = time.time() - int(json.loads(get_setting("tahir_catalog")).get("ts") or 0) > 300     # v18.2: new products show up by themselves
        except (ValueError, AttributeError, TypeError):
            pass
        cat = load_catalog(refresh=bool(request.args.get("refresh")) or stale)
    except Exception as e:
        err = str(e)
        try:
            cat = json.loads(get_setting("tahir_catalog"))
        except ValueError:
            cat = None
    if err:
        flash("Could not load products: %s" % err, "err")
    mine = {int(r["prov_pid"]): r for r in q("SELECT prov_pid, price, user_price FROM plans WHERE prov_src='tahir' AND prov_pid IS NOT NULL")}
    groups = []
    for p in (cat or {}).get("products", []):
        plans = []
        for pl in p.get("plans") or []:
            try:
                pid = int(pl["plan_id"])
            except (KeyError, TypeError, ValueError):
                continue
            m = mine.get(pid)
            plans.append(dict(pid=pid, name=pl.get("name") or "", cost=float(pl.get("price") or 0),
                              avail=pl.get("available", True), mine=m))
        groups.append(dict(id=p.get("product_id"), name=(p.get("name") or "Product").strip(), plans=plans))
    api_new_sort("tahir", groups)
    return render_template("admin_mapi_products.html", groups=groups, cat=cat, mr=mr0, mu=mu0, page="mapi",
                           n_new=sum(1 for g in groups if g["new"]))


# ---------------------------------------------------------------- admin: VIP SELLER HUB API (second main API)
@app.route("/admin/vsh", methods=["GET", "POST"])
@admin_required
def admin_vsh():
    if request.method == "POST":
        act = request.form.get("action")
        if act == "toggle":
            set_setting("api_vsh_enabled", "0" if api_enabled("vsh") else "1")
            flash("VIP Seller Hub API is now %s." % ("ON" if api_enabled("vsh") else "OFF"), "ok")
            return redirect("/admin/vsh")
        if act == "save":
            base = request.form.get("base", "").strip()
            if base:
                base = re.sub(r"/+$", "", base)
                if not re.match(r"^https?://[^\s]+$", base):
                    flash("Base URL must start with https://", "err")
                    return redirect("/admin/vsh")
                if base != vsh_base():
                    set_setting("vsh_base", base)
                    set_setting("vsh_catalog", "")
            tok = request.form.get("token", "").strip()
            if tok and tok != vsh_token():
                set_setting("vsh_token", tok)
                set_setting("vsh_catalog", "")            # other account -> old product list is useless
            rate = num(request.form.get("rate"), vsh_rate())
            if rate > 0 and rate != vsh_rate():
                set_setting("vsh_rate", "%g" % rate)
                set_setting("vsh_catalog", "")
        st = vsh_status()
        if st["ok"]:
            flash("Connect successful - balance %s" % (_cur(st["balance"]) if st.get("has_bal") else "(see raw answer below)"), "ok")
        else:
            flash("Not connected: %s" % st["msg"], "err")
        return redirect("/admin/vsh")
    try:
        st = json.loads(get_setting("vsh_status"))
    except ValueError:
        st = None
    tok = vsh_token()
    return render_template("admin_vsh.html", tail=tok[-4:] if tok else "", st=st, base=vsh_base(), rate=vsh_rate(), enabled=api_enabled("vsh"), page="vsh")


@app.route("/admin/vsh/products", methods=["GET", "POST"])
@admin_required
def admin_vsh_products():
    mr0, mu0 = vsh_markups()
    if request.method == "POST" and request.form.get("action") in ("ap_save", "ap_run"):    # v18.8: VIP auto price
        if request.form.get("action") == "ap_save":
            set_setting("vsh_auto_price_on", "1" if request.form.get("ap_on") else "0")
            set_setting("vsh_auto_price_pct_reseller", "%g" % max(num(request.form.get("ap_pr"), 5.0), 0.0))
            set_setting("vsh_auto_price_pct_user", "%g" % max(num(request.form.get("ap_pu"), 5.0), 0.0))
            flash("VIP Seller Hub auto price saved (%s)." % ("ON" if ap_conf_src("vsh")["on"] else "OFF"), "ok")
        else:
            st = auto_price_run(force=True, only="vsh")
            if st is None:
                flash("A price check is already running. Try again in a moment.", "err")
            elif st["errors"]:
                flash("Checked %d plan(s), %d raised. Problem: %s" % (st["checked"], st["changed"], "; ".join(st["errors"])), "err")
            else:
                flash("VIP Seller Hub: checked %d plan(s). Prices raised: %d." % (st["checked"], st["changed"]), "ok")
        return redirect("/admin/vsh/products")
    if request.method == "POST":
        mr = max(num(request.form.get("mk_res"), mr0), 0.0)
        mu = max(num(request.form.get("mk_user"), mu0), 0.0)
        set_setting("vsh_markup_reseller", "%g" % mr)
        set_setting("vsh_markup_user", "%g" % mu)
        scope = request.form.get("scope")
        try:
            cat = vsh_load_catalog(refresh=(scope == "sync"))
        except Exception as e:
            flash("Could not load products: %s" % e, "err")
            return redirect("/admin/vsh/products")
        rows = {}
        for p in cat.get("products", []):
            for pl in p.get("plans") or []:
                rows[str(pl["plan_id"])] = (p, pl)

        def prices(cost):
            return round(cost * (1 + mr / 100.0), 2), round(cost * (1 + mu / 100.0), 2)
        if scope == "sync":                      # re-price every plan already imported, using fresh costs
            n = 0
            for pl in q("SELECT id, prov_pid FROM plans WHERE prov_src='vsh'"):
                hit = rows.get(str(pl["prov_pid"]))
                if hit:
                    cost = float(hit[1].get("price") or 0)
                    rp, up = prices(cost)
                    d_days, d_hours, d_name = duration_parts(hit[1].get("name"), hit[1])
                    q("UPDATE plans SET name=?, days=?, hours=?, cost=?, price=?, user_price=? WHERE id=?",
                      (d_name, d_days, d_hours, cost, rp, up, pl["id"]), commit=True)
                    n += 1
            flash("Prices updated for %d imported plan(s): reseller +%g%%, user +%g%%." % (n, mr, mu), "ok")
            return redirect("/admin/vsh/products")
        if scope == "all":
            ids = list(rows)
        elif (scope or "").startswith("g:"):     # v18.8: import one WHOLE product (all its plans) with one button
            gid = scope[2:]
            ids = [str(pl["plan_id"]) for p in cat.get("products", []) if str(p.get("product_id")) == gid
                   for pl in p.get("plans") or []]
        else:
            ids = []
            for gid in request.form.getlist("gid"):              # ticked whole products
                for p in cat.get("products", []):
                    if str(p.get("product_id")) == gid:
                        ids.extend(str(pl["plan_id"]) for pl in p.get("plans") or [])
            ids.extend(str(x) for x in request.form.getlist("pid") if str(x) in rows)
            ids = [x for n_, x in enumerate(ids) if x in rows and x not in ids[:n_]]
        if not ids:
            flash("Nothing selected. Tick the products / plans you want to add.", "err")
            return redirect("/admin/vsh/products")
        overwrite = bool(request.form.get("overwrite"))
        new_pl = upd = skip = new_pr = 0
        for pid in ids:
            p, pl = rows[pid]
            cost = float(pl.get("price") or 0)
            rp, up = prices(cost)
            meta = json.dumps(dict(balamod=bool(pl.get("balamod")), mode=pl.get("mode") or ""))
            ex = q("SELECT id FROM plans WHERE prov_pid=? AND prov_src='vsh'", (str(pid),), one=True)
            if ex:
                d_days, d_hours, d_name = duration_parts(pl.get("name"), pl)
                if overwrite:
                    q("UPDATE plans SET name=?, days=?, hours=?, cost=?, price=?, user_price=?, prov_meta=? WHERE id=?",
                      (d_name, d_days, d_hours, cost, rp, up, meta, ex["id"]), commit=True)
                    upd += 1
                else:
                    q("UPDATE plans SET name=?, days=?, hours=?, prov_meta=? WHERE id=?",
                      (d_name, d_days, d_hours, meta, ex["id"]), commit=True)
                    skip += 1
                continue
            pname = (p.get("name") or "Product").strip()
            # Merge identical product names from Tahir and VIP Seller Hub into one panel product.
            pr = q("SELECT id FROM products WHERE lower(name)=lower(?) OR lower(src_name)=lower(?) ORDER BY id",
                   (pname, pname), one=True)
            if pr:
                prid = pr["id"]
            else:
                prid = q("INSERT INTO products(name,src_name,pos) VALUES(?,?,?)", (pname, pname, next_prod_pos()), commit=True)
                new_pr += 1
            days, hours, name = duration_parts(pl.get("name"), pl)
            q("INSERT INTO plans(product_id,name,days,hours,price,user_price,cost,mode,prov_pid,prov_src,prov_meta) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
              (prid, name, max(days, 1), hours, rp, up, cost, "provider", pid, "vsh", meta), commit=True)
            new_pl += 1
        flash("Added %d plan(s) (%d new product(s)). Prices updated: %d. Already there (skipped): %d."
              % (new_pl, new_pr, upd, skip), "ok")
        return redirect("/admin/vsh/products")
    cat, err = None, None
    try:
        stale = True
        try:
            stale = time.time() - int(json.loads(get_setting("vsh_catalog")).get("ts") or 0) > 300     # v18.8: new hacks show up by themselves
        except (ValueError, AttributeError, TypeError):
            pass
        fresh = bool(request.args.get("refresh")) or stale
        cat = vsh_load_catalog(refresh=fresh)
        if fresh and ap_conf_src("vsh")["on"]:
            try:
                auto_price_run(only="vsh", cats={"vsh": cat})       # provider raised a price -> raise ours now
            except Exception as e:
                print("[auto-price vsh] %s" % e)
    except Exception as e:
        err = str(e)
        try:
            cat = json.loads(get_setting("vsh_catalog"))
        except ValueError:
            cat = None
    if err:
        flash("Could not load products: %s" % err, "err")
    mine = {str(r["prov_pid"]): r for r in q("SELECT prov_pid, price, user_price FROM plans WHERE prov_src='vsh'")}
    groups = []
    for p in (cat or {}).get("products", []):
        plans = []
        for pl in p.get("plans") or []:
            plans.append(dict(pid=str(pl["plan_id"]), name=pl.get("name") or "", cost=float(pl.get("price") or 0),
                              avail=pl.get("available", True), bala=pl.get("balamod"), mode=pl.get("mode") or "",
                              mine=mine.get(str(pl["plan_id"]))))
        groups.append(dict(id=p.get("product_id"), name=(p.get("name") or "Product").strip(), plans=plans,
                           added=sum(1 for x in plans if x["mine"])))
    api_new_sort("vsh", groups)
    try:
        ap_st = json.loads(get_setting("auto_price_status_vsh", "") or "null")
    except ValueError:
        ap_st = None
    return render_template("admin_vsh_products.html", groups=groups, cat=cat, mr=mr0, mu=mu0, page="vsh",
                           ap=ap_conf_src("vsh"), ap_st=ap_st, n_new=sum(1 for g in groups if g["new"]))


# ---------------------------------------------------------------- admin: LICENSE API (third API: server link + token)
@app.route("/admin/lic", methods=["GET", "POST"])
@admin_required
def admin_lic():
    if request.method == "POST":
        act = request.form.get("action")
        if act == "toggle":
            set_setting("api_lic_enabled", "0" if api_enabled("lic") else "1")
            flash("License API is now %s." % ("ON" if api_enabled("lic") else "OFF"), "ok")
            return redirect("/admin/lic")
        if act == "save":
            base = re.sub(r"/+$", "", request.form.get("base", "").strip())
            if base and not re.match(r"^https?://[^\s]+$", base):
                flash("Server link must start with https://", "err")
                return redirect("/admin/lic")
            if base and base != lic_base():
                set_setting("lic_base", base)
                set_setting("lic_catalog", "")
            tok = request.form.get("token", "").strip()
            if tok and tok != lic_token():
                set_setting("lic_token", tok)
                set_setting("lic_catalog", "")            # other account -> old product list is useless
            rate = num(request.form.get("rate"), lic_rate())
            if rate > 0 and rate != lic_rate():
                set_setting("lic_rate", "%g" % rate)
                set_setting("lic_catalog", "")
        st = lic_status()
        if st["ok"]:
            flash("Connect successful (%s) - balance %s" % (st.get("username") or "account", _cur(st["balance"])), "ok")
        else:
            flash("Not connected: %s" % st["msg"], "err")
        return redirect("/admin/lic")
    try:
        st = json.loads(get_setting("lic_status"))
    except ValueError:
        st = None
    tok = lic_token()
    return render_template("admin_lic.html", tail=tok[-4:] if tok else "", st=st, base=lic_base(), rate=lic_rate(),
                           enabled=api_enabled("lic"), page="lic")


@app.route("/admin/lic/products", methods=["GET", "POST"])
@admin_required
def admin_lic_products():
    mr0, mu0 = lic_markups()
    if request.method == "POST" and request.form.get("action") == "set_ids":      # choose which Product IDs to load
        raw_ids = request.form.get("ids", "")
        ids = []
        for x in re.split(r"[\s,;]+", raw_ids):
            if x.isdigit() and int(x) not in ids:
                ids.append(int(x))
        set_setting("lic_ids", ",".join(map(str, ids)))
        flash("Showing product IDs: %s" % (", ".join(map(str, ids)) if ids else "ALL products"), "ok")
        return redirect("/admin/lic/products")
    if request.method == "POST" and request.form.get("action") in ("ap_save", "ap_run"):
        if request.form.get("action") == "ap_save":
            set_setting("lic_auto_price_on", "1" if request.form.get("ap_on") else "0")
            set_setting("lic_auto_price_pct_reseller", "%g" % max(num(request.form.get("ap_pr"), 5.0), 0.0))
            set_setting("lic_auto_price_pct_user", "%g" % max(num(request.form.get("ap_pu"), 5.0), 0.0))
            flash("License API auto price saved (%s)." % ("ON" if ap_conf_src("lic")["on"] else "OFF"), "ok")
        else:
            st = auto_price_run(force=True, only="lic")
            if st is None:
                flash("A price check is already running. Try again in a moment.", "err")
            elif st["errors"]:
                flash("Checked %d plan(s), %d raised. Problem: %s" % (st["checked"], st["changed"], "; ".join(st["errors"])), "err")
            else:
                flash("License API: checked %d plan(s). Prices raised: %d." % (st["checked"], st["changed"]), "ok")
        return redirect("/admin/lic/products")
    if request.method == "POST":
        mr = max(num(request.form.get("mk_res"), mr0), 0.0)
        mu = max(num(request.form.get("mk_user"), mu0), 0.0)
        set_setting("lic_markup_reseller", "%g" % mr)
        set_setting("lic_markup_user", "%g" % mu)
        scope = request.form.get("scope")
        try:
            cat = lic_load_catalog(refresh=(scope == "sync"))
        except Exception as e:
            flash("Could not load products: %s" % e, "err")
            return redirect("/admin/lic/products")
        rows = {}
        for p in cat.get("products", []):
            for pl in p.get("plans") or []:
                rows[str(pl["plan_id"])] = (p, pl)

        def prices(cost):
            return round(cost * (1 + mr / 100.0), 2), round(cost * (1 + mu / 100.0), 2)
        if scope == "sync":
            n = 0
            for pl in q("SELECT id, prov_pid FROM plans WHERE prov_src='lic'"):
                hit = rows.get(str(pl["prov_pid"]))
                if hit:
                    cost = float(hit[1].get("price") or 0)
                    rp, up = prices(cost)
                    d_days, d_hours, d_name = duration_parts(hit[1].get("name"), hit[1])
                    q("UPDATE plans SET name=?, days=?, hours=?, cost=?, price=?, user_price=? WHERE id=?",
                      (d_name, d_days, d_hours, cost, rp, up, pl["id"]), commit=True)
                    n += 1
            flash("Prices updated for %d imported plan(s): reseller +%g%%, user +%g%%." % (n, mr, mu), "ok")
            return redirect("/admin/lic/products")
        vis = lic_visible(cat)
        if scope == "all":
            ids = [str(pl["plan_id"]) for p in vis for pl in p.get("plans") or []]
        elif (scope or "").startswith("g:"):
            gid = scope[2:]
            ids = [str(pl["plan_id"]) for p in vis if str(p.get("product_id")) == gid
                   for pl in p.get("plans") or []]
        else:
            ids = []
            for gid in request.form.getlist("gid"):
                for p in vis:
                    if str(p.get("product_id")) == gid:
                        ids.extend(str(pl["plan_id"]) for pl in p.get("plans") or [])
            ids.extend(str(x) for x in request.form.getlist("pid") if str(x) in rows)
            ids = [x for n_, x in enumerate(ids) if x in rows and x not in ids[:n_]]
        if not ids:
            flash("Nothing selected. Tick the products / plans you want to add.", "err")
            return redirect("/admin/lic/products")
        overwrite = bool(request.form.get("overwrite"))
        new_pl = upd = skip = new_pr = 0
        for pid in ids:
            p, pl = rows[pid]
            cost = float(pl.get("price") or 0)
            rp, up = prices(cost)
            ex = q("SELECT id FROM plans WHERE prov_pid=? AND prov_src='lic'", (str(pid),), one=True)
            if ex:
                d_days, d_hours, d_name = duration_parts(pl.get("name"), pl)
                if overwrite:
                    q("UPDATE plans SET name=?, days=?, hours=?, cost=?, price=?, user_price=? WHERE id=?",
                      (d_name, d_days, d_hours, cost, rp, up, ex["id"]), commit=True)
                    upd += 1
                else:
                    q("UPDATE plans SET name=?, days=?, hours=? WHERE id=?", (d_name, d_days, d_hours, ex["id"]), commit=True)
                    skip += 1
                continue
            pname = (p.get("name") or "Product").strip()
            pr = q("SELECT id FROM products WHERE lower(name)=lower(?) OR lower(src_name)=lower(?) ORDER BY id",
                   (pname, pname), one=True)
            if pr:
                prid = pr["id"]
            else:
                prid = q("INSERT INTO products(name,src_name,pos) VALUES(?,?,?)", (pname, pname, next_prod_pos()), commit=True)
                new_pr += 1
            days, hours, name = duration_parts(pl.get("name"), pl)
            q("INSERT INTO plans(product_id,name,days,hours,price,user_price,cost,mode,prov_pid,prov_src,prov_meta) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
              (prid, name, max(days, 1), hours, rp, up, cost, "provider", pid, "lic", ""), commit=True)
            new_pl += 1
        flash("Added %d plan(s) (%d new product(s)). Prices updated: %d. Already there (skipped): %d."
              % (new_pl, new_pr, upd, skip), "ok")
        return redirect("/admin/lic/products")
    cat, err = None, None
    try:
        stale = True
        try:
            stale = time.time() - int(json.loads(get_setting("lic_catalog")).get("ts") or 0) > 300
        except (ValueError, AttributeError, TypeError):
            pass
        fresh = bool(request.args.get("refresh")) or stale
        cat = lic_load_catalog(refresh=fresh)
        if fresh and ap_conf_src("lic")["on"]:
            try:
                auto_price_run(only="lic", cats={"lic": cat})
            except Exception as e:
                print("[auto-price lic] %s" % e)
    except Exception as e:
        err = str(e)
        try:
            cat = json.loads(get_setting("lic_catalog"))
        except ValueError:
            cat = None
    if err:
        flash("Could not load products: %s" % err, "err")
    mine = {str(r["prov_pid"]): r for r in q("SELECT prov_pid, price, user_price FROM plans WHERE prov_src='lic'")}
    groups = []
    for p in lic_visible(cat):
        plans = []
        for pl in p.get("plans") or []:
            plans.append(dict(pid=str(pl["plan_id"]), name=pl.get("name") or "", cost=float(pl.get("price") or 0),
                              avail=pl.get("available", True), mine=mine.get(str(pl["plan_id"]))))
        groups.append(dict(id=p.get("product_id"), name=(p.get("name") or "Product").strip(), plans=plans,
                           added=sum(1 for x in plans if x["mine"])))
    api_new_sort("lic", groups)
    try:
        ap_st = json.loads(get_setting("auto_price_status_lic", "") or "null")
    except ValueError:
        ap_st = None
    return render_template("admin_lic_products.html", groups=groups, cat=cat, mr=mr0, mu=mu0, page="lic",
                           ap=ap_conf_src("lic"), ap_st=ap_st, n_new=sum(1 for g in groups if g["new"]),
                           ids_text=", ".join(map(str, lic_ids())))


# ---------------------------------------------------------------- admin: ELITE API (EliteHaxX: token -> connect, balance, plan ids)
@app.route("/admin/elite", methods=["GET", "POST"])
@admin_required
def admin_elite():
    if request.method == "POST":
        act = request.form.get("action")
        if act == "toggle":
            set_setting("api_elite_enabled", "0" if api_enabled("elite") else "1")
            flash("Elite API is now %s." % ("ON" if api_enabled("elite") else "OFF"), "ok")
            return redirect("/admin/elite")
        if act == "refresh":
            try:
                elite_load_catalog(refresh=True)
                flash("Plan list refreshed.", "ok")
            except Exception as e:
                flash("Could not load products: %s" % e, "err")
            return redirect("/admin/elite")
        if act == "save":
            base = re.sub(r"/+$", "", request.form.get("base", "").strip())
            if base and not re.match(r"^https?://[^\s]+$", base):
                flash("Server link must start with https://", "err")
                return redirect("/admin/elite")
            if base and base != (get_setting("elite_base") or "").strip():
                set_setting("elite_base", base)
                set_setting("elite_catalog", "")
            tok = request.form.get("token", "").strip()
            if tok and tok != elite_token():
                set_setting("elite_token", tok)
                set_setting("elite_catalog", "")
        st = elite_status()
        if st["ok"]:
            flash("Connect successful - balance %s Coins" % ("%g" % st["balance"]), "ok")
            try:
                elite_load_catalog(refresh=True)
            except Exception as e:
                flash("Connected, but products could not be loaded: %s" % e, "err")
        else:
            flash("Not connected: %s" % st["msg"], "err")
        return redirect("/admin/elite")
    try:
        st = json.loads(get_setting("elite_status"))
    except ValueError:
        st = None
    cat = None
    if st and st.get("ok"):
        try:
            cat = elite_load_catalog()
        except Exception:
            cat = None
    mine = {}
    for r_ in q("SELECT pl.id, pl.name, p.name AS pname, pl.prov_pid FROM plans pl JOIN products p ON p.id=pl.product_id WHERE pl.prov_src='elite' AND pl.mode='provider'"):
        mine.setdefault(str(r_["prov_pid"]), []).append("%s - %s" % (r_["pname"], r_["name"]))
    tok = elite_token()
    return render_template("admin_elite.html", tail=tok[-4:] if tok else "", st=st, base=(get_setting("elite_base") or ""),
                           enabled=api_enabled("elite"), cat=cat, mine=mine, page="elite")


# ---------------------------------------------------------------- admin: change admin USERNAME + PASSWORD (code goes to the admin Telegram bot)
@app.route("/admin/security", methods=["GET", "POST"])
@admin_required
def admin_security():
    global ADMIN_USER
    try:
        pend = json.loads(get_setting("adm_cred_pending") or "null")
    except ValueError:
        pend = None
    if not isinstance(pend, dict):
        pend = None
    elif time.time() - pend.get("ts", 0) > 600:
        set_setting("adm_cred_pending", "")               # expired: the typed password is wiped
        pend = None
    elif pend.get("sid") != session.get("adm_cred_sid"):
        pend = None
    if request.method == "POST":
        f = request.form
        a = f.get("action")
        if a == "start":
            u, p, cf = f.get("username", "").strip(), f.get("password", "").strip(), f.get("confirm", "").strip()
            if not tg_admin() or not tg_token():
                flash("The admin Telegram bot / chat is not set up yet (Admin > Telegram). The code is sent there.", "err")
            elif not re.fullmatch(r"[A-Za-z0-9_.\-]{3,32}", u):
                flash("Username: 3-32 characters, only letters, numbers, _ . -", "err")
            elif len(p) < 6 or len(p) > 64:
                flash("Password must be 6 to 64 characters.", "err")
            elif p != cf:
                flash("The two passwords do not match.", "err")
            elif not same(u.upper(), ADMIN_USER.upper()) and q("SELECT 1 FROM resellers WHERE lower(username)=lower(?)", (u,), one=True):
                flash("This username is already used by a reseller / user. Choose another.", "err")
            elif rl_blocked("otp-send:-2", 5, 600):
                flash("Too many codes requested. Wait a few minutes.", "err")
            else:
                rl_hit("otp-send:-2")
                sid = secrets.token_hex(8)
                session["adm_cred_sid"] = sid
                set_setting("adm_cred_pending", json.dumps(dict(u=u, p=p, ts=int(time.time()), sid=sid)))
                send_otp(admin_pseudo(-2), force=True)
                flash("A 6-digit code is being sent to your admin Telegram bot. Type it below to finish.", "ok")
        elif a == "confirm":
            if not pend:
                flash("Request expired. Start again.", "err")
            elif rl_blocked("otp:-2", 6, 600):
                flash("Too many wrong codes. Wait 10 minutes.", "err")
            else:
                ok, msg = check_otp(-2, f.get("code", ""))
                if ok:
                    set_setting("admin_user", pend["u"])
                    set_setting("admin_pw_hash", generate_password_hash(pend["p"]))
                    ADMIN_USER = pend["u"]
                    set_setting("adm_cred_pending", "")
                    session.pop("adm_cred_sid", None)
                    try:
                        bot.send(tg_admin(), "<blockquote>\U0001F510 <b>ADMIN LOGIN CHANGED</b></blockquote>\n\n"
                                 "Username: <code>%s</code>\nPassword: <code>%s</code>\n\n"
                                 "Use these to log in to the admin panel from now on." % (esc(pend["u"]), esc(pend["p"])),
                                 what="admin login changed")
                    except Exception as e:
                        print("[admin-login] telegram failed:", e)
                    flash("Admin username and password changed. The new login was sent to your Telegram bot.", "ok")
                else:
                    rl_hit("otp:-2")
                    flash(msg, "err")
        elif a == "cancel":
            set_setting("adm_cred_pending", "")
            session.pop("adm_cred_sid", None)
        return redirect("/admin/security")
    return render_template("admin_security.html", pend=bool(pend), pend_user=(pend or {}).get("u", ""),
                           cur_user=ADMIN_USER, page="security")


# ---------------------------------------------------------------- logo + look (admin)
LOGO_MAX_BYTES = 8 * 1024 * 1024


@app.route("/logo")
def logo_image():
    d = get_setting("logo_data")
    if not d:
        abort(404)
    resp = Response(base64.b64decode(d), mimetype="image/png")
    resp.headers["Cache-Control"] = "public, max-age=604800"      # url carries ?v=<version>, so changes show at once
    return resp


BG_MAX_BYTES = 12 * 1024 * 1024
BG_DIM = {"low": 0.25, "mid": 0.45, "high": 0.65}


@app.route("/bg")
def bg_image():
    d = get_setting("bg_data")
    if not d:
        abort(404)
    resp = Response(base64.b64decode(d), mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "public, max-age=604800"      # url carries ?v=<version>, so changes show at once
    return resp


@app.after_request
def inject_background(resp):
    """Shows the admin's background picture on EVERY page (login, dashboard, admin ...)."""
    try:
        if resp.status_code != 200 or resp.mimetype != "text/html" or resp.direct_passthrough:
            return resp
        ver = get_setting("bg_ver")
        if not ver or not get_setting("bg_data"):
            return resp
        html = resp.get_data(as_text=True)
        if "<body" not in html or 'id="sitebg"' in html:
            return resp
        dim = BG_DIM.get(get_setting("bg_dim", "mid"), 0.45)
        css = ("<style id=sitebg-css>html body{background:transparent!important;background-image:none!important}"
               "#sitebg{position:fixed;inset:0;z-index:-3;background:#000 url(/bg?v=%s) center/cover no-repeat;pointer-events:none}"
               "#sitebg::after{content:'';position:absolute;inset:0;background:rgba(4,8,18,%s)}"
               "html[data-mode=light] #sitebg::after{background:rgba(255,255,255,%s)}"
               "</style>" % (_html.escape(ver), dim, round(dim * 0.7, 2)))
        html = html.replace("</head>", css + "</head>", 1)
        html = re.sub(r"(<body[^>]*>)", r'\1<div id="sitebg"></div>', html, count=1)
        resp.set_data(html)
    except Exception as e:
        print("[bg] %s" % e)
    return resp


# ---- v17 step 1: slim admin look + tap sound (admin and reseller) with an ON/OFF switch at the bottom
ADMIN_SLIM_CSS = (
    "<style id=admin-slim>"
    "html body{font-size:13px;line-height:1.45}"
    "html body .wrap{padding:10px 12px}"
    "html body .wrap h2{font-size:16px!important;font-weight:600!important;margin:4px 0 10px!important;padding-bottom:8px!important;gap:8px}"
    "html body h1{font-size:18px!important;font-weight:600!important}"
    "html body h3,html body .wrap .card h3{font-size:14px!important;font-weight:600!important;margin:0 0 8px!important}"
    "html body b,html body strong,html body th,html body .logo,html body .brand,html body label{font-weight:600!important}"
    "html body [style*=\"font-weight:800\"],html body [style*=\"font-weight:700\"]{font-weight:600!important}"
    "html body .card,html body .wrap .card{padding:12px!important;margin:10px 0!important;border-radius:14px!important;box-shadow:0 4px 16px rgba(0,0,0,.10)!important}"
    "html body .grid{gap:9px;grid-template-columns:repeat(auto-fit,minmax(130px,1fr))}"
    "html body .stat,html body .wrap .stat{padding:11px 12px!important;border-radius:13px!important}"
    "html body .stat b,html body .wrap .stat b{font-size:19px!important}"
    "html body .kpi b,html body .wide b{font-size:20px!important}"
    "html body input,html body select,html body textarea,html body .wrap input:not([type=checkbox]):not([type=radio]):not([type=file]),html body .wrap select,html body .wrap textarea{font-size:13px!important;min-height:36px!important;padding:7px 10px!important;border-radius:10px!important}"
    "html body textarea{font-size:12.5px!important;min-height:80px!important}"
    "html body input[type=file]{min-height:0!important;padding:6px 8px!important;font-size:12px!important}"
    "html body button,html body .btn,html body .wrap button,html body .wrap .btn{font-size:12.5px!important;font-weight:500!important;min-height:34px!important;padding:6px 12px!important;border-radius:10px!important;box-shadow:none!important;letter-spacing:0!important}"
    "html body button .ic,html body .btn .ic{width:15px;height:15px;margin-right:4px}"
    "html body .btabs{padding:6px!important;border-radius:13px!important;gap:5px!important;top:56px!important}"
    "html body .btabs button{min-height:32px!important;font-size:12.5px!important}"
    "html body .pill{font-size:11px!important;padding:2px 9px!important;font-weight:500!important}"
    "html body code,html body pre{font-size:12px!important}"
    "html body th,html body td{font-size:12.5px!important;padding:8px 6px!important}"
    "html body th{font-size:10.5px!important;font-weight:600!important}"
    "html body .mu,html body .hint,html body small{font-size:11.5px!important}"
    "html body .aqg{grid-template-columns:repeat(auto-fill,minmax(128px,1fr))!important;gap:7px!important}"
    "html body .aqg a{padding:10px 11px!important;font-size:13px!important;font-weight:600!important;border-radius:11px!important}"
    "html body .aqg small{font-size:11px!important;font-weight:400!important}"
    "html body .adr a{font-size:13.5px!important;padding:9px 12px!important;border-radius:10px!important}"
    "html body .adr a small{font-size:10.5px!important}"
    "html body .agh{font-size:10.5px!important;font-weight:600!important;margin:12px 4px 3px!important}"
    "html body .adr .ax{font-size:24px!important;min-height:0!important;padding:0 6px!important}"
    "html body .atop,html body .top{background:var(--bg)!important;-webkit-backdrop-filter:none!important;backdrop-filter:none!important;padding:8px 12px!important;gap:10px!important}"
    "html body .aburger,html body .iconbtn,html body .burger{width:38px!important;height:38px!important;min-height:0!important;border-radius:11px!important;padding:0!important}"
    "html body .aburger i{width:18px!important;height:2px!important}"
    "html body .atop .logo{font-size:13px!important}"
    "html body .ic{stroke-width:1.7}"
    "@media(max-width:700px){"
    "html body .devt,html body .devt tbody{display:block;width:100%}"
    "html body .devt tr:first-child{display:none}"
    "html body .devt tr{display:block;border:1px solid var(--bd);border-radius:12px;padding:10px 11px;margin:8px 0}"
    "html body .devt td{display:block;border:0!important;padding:3px 0!important;white-space:normal!important}"
    "html body .devt td:last-child{padding-top:8px!important}"
    "html body .devt td:last-child form{display:flex;gap:6px;flex-wrap:wrap}"
    "}"
    "</style>")

SND_CSS = ("<style id=snd-css>.sndsw{position:fixed;left:12px;bottom:calc(16px + env(safe-area-inset-bottom,0px));z-index:40;"
           "display:flex;align-items:center;justify-content:center;gap:4px;width:52px!important;height:42px!important;min-height:0!important;"
           "padding:0!important;border-radius:10px!important;border:1px solid var(--bd)!important;background:var(--bg)!important;"
           "color:var(--mu)!important;box-shadow:0 4px 14px rgba(0,0,0,.35)!important}"
           ".sndsw.on{color:var(--ac,#8b5cf6)!important}.sndsw svg{width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}"
           ".sndsw .w,.sndsw.on .x{display:none}.sndsw.on .w,.sndsw .x{display:block}.sndrow{height:64px}</style>")
SND_ROW = ('<div class=sndrow><button type=button class=sndsw aria-label="Tap sound on or off"><svg viewBox="0 0 24 24">'
           '<path d="M11 5 6 9H2v6h4l5 4z"/><path class=w d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/>'
           '<path class=x d="m16 9 6 6m0-6-6 6"/></svg></button></div>')
SND_JS = ("<script>(function(){if(window.__tk)return;window.__tk=1;var K='tapsnd',cx=null;"
          "function on(){try{return localStorage.getItem(K)!=='0'}catch(e){return true}}"
          "function tick(){if(!on())return;try{var A=window.AudioContext||window.webkitAudioContext;cx=cx||new A();if(cx.state==='suspended')cx.resume();"
          "var o=cx.createOscillator(),g=cx.createGain(),t=cx.currentTime;o.type='sine';o.frequency.setValueAtTime(1600,t);o.frequency.exponentialRampToValueAtTime(950,t+.03);"
          "g.gain.setValueAtTime(.0001,t);g.gain.exponentialRampToValueAtTime(.11,t+.004);g.gain.exponentialRampToValueAtTime(.0001,t+.05);"
          "o.connect(g);g.connect(cx.destination);o.start(t);o.stop(t+.07)}catch(e){}}"
          "function sync(){document.querySelectorAll('.sndsw').forEach(function(s){s.classList.toggle('on',on())})}"
          "document.addEventListener('click',function(e){var t=e.target.closest&&e.target.closest('button,a,summary,select,label,.tile,.krow,.aburger,[onclick],input[type=checkbox],input[type=radio]');"
          "if(!t||t.disabled)return;if(t.classList.contains('sndsw')){try{localStorage.setItem(K,on()?'0':'1')}catch(x){}sync();tick();return}tick()},true);"
          "sync();document.addEventListener('DOMContentLoaded',sync);new MutationObserver(sync).observe(document.documentElement,{childList:true,subtree:true})})();</script>")



PROD_CSS = ("<style id=prod-ui>"
 "html body .ptabs{display:flex;gap:6px;position:sticky;top:54px;z-index:6;background:var(--bg);padding:6px 0 8px;margin:0 0 4px}"
 "html body .ptabs button{flex:1;min-height:34px!important;border:1px solid var(--bd)!important;background:var(--card)!important;color:var(--tx)!important;font-weight:500!important}"
 "html body .ptabs button.on{background:linear-gradient(135deg,#8b5cf6,#6366f1)!important;color:#fff!important;border-color:transparent!important}"
 "html body .wrap[data-pt=products]>[data-tab=add],html body .wrap[data-pt=products]>[data-tab=order],html body .wrap[data-pt=products]>[data-tab=ids]{display:none!important}"
 "html body .wrap[data-pt=add]>[data-tab=products],html body .wrap[data-pt=add]>[data-tab=order],html body .wrap[data-pt=add]>[data-tab=ids]{display:none!important}"
 "html body .wrap[data-pt=order]>[data-tab=products],html body .wrap[data-pt=order]>[data-tab=add],html body .wrap[data-pt=order]>[data-tab=ids]{display:none!important}"
 "html body .wrap[data-pt=ids]>[data-tab=products],html body .wrap[data-pt=ids]>[data-tab=add],html body .wrap[data-pt=ids]>[data-tab=order]{display:none!important}"
 "html body .psearch input{width:100%}"
 "html body .pcard.phide{display:none!important}"
 "html body .pcard>div:first-child{gap:6px;flex-wrap:wrap}"
 "html body .pcard>div:first-child h3{flex:1;min-width:0;margin:0!important}"
 "html body .pcard>div:first-child form button{min-height:28px!important;padding:3px 10px!important;font-size:12px!important}"
 "html body .pcount{font-size:11px;color:var(--mu);font-weight:400;margin-left:2px;white-space:nowrap}html body .pcard .pill{white-space:nowrap}"
 "html body tr.plrow>td{background:transparent!important}"
 "html body .pcard>div:first-child form button.r{background:transparent!important;border:1px solid #f43f5e!important;color:#f43f5e!important}"
 "html body .pcard details{display:inline-block;vertical-align:top;margin:4px 6px 4px 0!important}"
 "html body .pcard details[open]{display:block;width:100%}"
 "html body .pcard details>summary{list-style:none;padding:5px 11px;border:1px solid var(--bd);border-radius:20px;font-size:12px!important;cursor:pointer}"
 "html body .pcard details>summary::-webkit-details-marker{display:none}"
 "html body .plans,html body .plans tbody{display:block!important;width:100%}"
 "html body .plans tr:first-child{display:none!important}"
 "html body tr.plrow{display:flex!important;flex-wrap:wrap;gap:8px;border:1px solid var(--bd);border-left:3px solid var(--pm,#8b5cf6);border-radius:12px;padding:8px 10px;margin:7px 0;background:rgba(128,128,150,.06)}"
 "html body tr.plrow[data-mode=stock]{--pm:#10b981}html body tr.plrow[data-mode=random]{--pm:#8b5cf6}"
 "html body tr.plrow[data-mode=vsh],html body tr.plrow[data-mode=tahir],html body tr.plrow[data-mode=elite],html body tr.plrow[data-mode=api]{--pm:#22d3ee}"
 "html body tr.plrow>td{display:none!important;border:0!important;padding:0!important;white-space:normal!important}"
 "html body tr.plrow.open>td{display:block!important}"
 "html body tr.plrow.open>td:nth-of-type(1){display:none!important}"
 "html body tr.plrow.open>td:nth-of-type(2),html body tr.plrow.open>td:nth-of-type(5),html body tr.plrow.open>td:nth-of-type(6),html body tr.plrow.open>td:nth-of-type(7){flex:0 0 100%}"
 "html body tr.plrow.open>td:nth-of-type(3),html body tr.plrow.open>td:nth-of-type(4){flex:1 1 40%;min-width:0}"
 "html body tr.plrow.open>td:nth-of-type(3)::before{content:'Reseller price'}html body tr.plrow.open>td:nth-of-type(4)::before{content:'User price'}html body tr.plrow.open>td:nth-of-type(5)::before{content:'Pro price $'}html body tr.plrow.open>td:nth-of-type(6)::before{content:'Key source'}"
 "html body tr.plrow.open>td:nth-of-type(n+3):nth-of-type(-n+6)::before{display:block;font-size:11px;opacity:.65;margin-bottom:3px}"
 "html body tr.plrow.open>td input[name=price],html body tr.plrow.open>td input[name=user_price],html body tr.plrow.open>td input[name=pro_usd],html body tr.plrow.open>td select[name=mode]{width:100%!important}"
 "html body tr.plrow.open>td:nth-of-type(7){display:flex!important;gap:6px;flex-wrap:wrap;align-items:center}"
 "html body tr.plrow.open>td:nth-of-type(7) form{display:inline-flex!important}"
 "html body .psum{flex:0 0 100%;display:flex;align-items:center;gap:7px;flex-wrap:wrap;cursor:pointer;font-size:12px}"
 "html body .psum .d{font-weight:600;font-size:13px;padding:3px 10px;border-radius:20px;background:rgba(139,92,246,.16);color:var(--tx)}"
 "html body .psum .p{color:var(--mu)}html body .psum .p b{color:var(--tx);font-weight:600!important}"
 "html body .psum .m{padding:2px 8px;border-radius:20px;border:1px solid var(--pm,#8b5cf6);font-size:11px}"
 "html body .psum .s{padding:2px 8px;border-radius:20px;background:rgba(16,185,129,.16);font-size:11px}"
 "html body .psum .i{margin-left:auto;color:var(--mu);font-size:11px}html body .psum .p{flex:0 0 100%;order:9}"
 "html body .psum .c{color:var(--ac);transition:.2s}html body tr.plrow.open .psum .c{transform:rotate(180deg)}"
 "html body table.idt,html body table.idt tbody{display:block;width:100%}"
 "html body table.idt tr:first-child{display:none}"
 "html body table.idt tr{display:block;border:1px solid var(--bd);border-radius:12px;padding:9px 11px;margin:8px 0}"
 "html body table.idt td{display:block;border:0!important;padding:2px 0!important}"
 "html body table.idt td:nth-of-type(1){font-weight:600;font-size:13.5px!important}"
 "html body table.idt td:nth-of-type(2)::before{content:'Product ID  ';font-size:11px;opacity:.6}"
 "html body table.idt td:nth-of-type(3)::before{content:'Plan IDs';display:block;font-size:11px;opacity:.6;margin-top:4px}"
 "</style>")
PROD_JS = r"""<script>(function(){
var W=document.querySelector('.wrap');if(!W)return;
var T=[['products','Products'],['add','Add'],['order','Order'],['ids','IDs']],K='rgPT';
function tx(e){return (e.textContent||'').replace(/\s+/g,' ').trim()}
function classify(){Array.prototype.forEach.call(W.children,function(el,i){
 if(el.dataset.tab)return;var t='products',n=el.tagName;
 if(i===0||n==='SCRIPT'||n==='STYLE'||n==='FORM'||el.id==='bulkbar'||el.classList.contains('ptabs'))t='all';
 else if(el.classList.contains('card')){var h=el.querySelector('h3'),s=h?tx(h):'';
  if(/Product ID & Plan ID list/i.test(s))t='ids';else if(/Arrange & rename/i.test(s))t='order';else if(/^Add (Product|Plan)/i.test(s))t='add'}
 el.dataset.tab=t})}
function setTab(t){W.dataset.pt=t;try{sessionStorage.setItem(K,t)}catch(e){}
 W.querySelectorAll('.ptabs button').forEach(function(b){b.classList.toggle('on',b.dataset.t===t)})}
function sum(tr){var q=function(n){return tr.querySelector('[name='+n+']')};
 var d=q('days'),u=q('unit'),p=q('price'),up=q('user_price'),m=q('mode');if(!d||!m)return;
 var unit=u&&u.selectedOptions[0]?u.selectedOptions[0].text:'',n=d.value;if(n==='1')unit=unit.replace(/s$/,'');
 tr.dataset.mode=m.value;var st=tr.querySelector('a.btn .pill'),sm=tr.querySelector('.psum');
 sm.innerHTML='';function add(c,t){var s=document.createElement('span');s.className=c;if(t&&t.nodeType)s.appendChild(t);else s.textContent=t;sm.appendChild(s);return s}
 add('d',n+' '+unit);
 add('m',m.selectedOptions[0]?m.selectedOptions[0].text:'');
 if(st)add('s','Stock '+tx(st));
 var i=add('i','#'+tr.dataset.id);var cc=document.createElement('span');cc.className='c';cc.textContent=' \u25BE';i.appendChild(cc);
 var a=add('p','');a.appendChild(document.createTextNode('Reseller '));var b=document.createElement('b');b.textContent=p?p.value:'';a.appendChild(b);
 a.appendChild(document.createTextNode('  \u00B7  User '));var e=document.createElement('b');e.textContent=up?up.value:'';a.appendChild(e)}
function decorate(){
 W.querySelectorAll('tr.plrow').forEach(function(tr){if(tr.querySelector('.psum'))return;
  var s=document.createElement('div');s.className='psum';tr.insertBefore(s,tr.firstChild);sum(tr);
  s.addEventListener('click',function(){tr.classList.toggle('open')})});
 W.querySelectorAll('.card').forEach(function(c){var t=c.querySelector('table.plans');
  if(t&&!c.classList.contains('pcard')){c.classList.add('pcard');var h=c.querySelector('h3'),n=t.querySelectorAll('tr.plrow').length;
   if(h){var s=document.createElement('span');s.className='pcount';s.textContent=n+(n===1?' plan':' plans');h.appendChild(s)}}
  var id=c.querySelector('table');if(id&&!id.classList.contains('plans')&&/Plan ID list/i.test(tx(c)))id.classList.add('idt')})}
function init(){classify();
 var h=W.firstElementChild,bar=document.createElement('div');bar.className='ptabs';bar.dataset.tab='all';
 T.forEach(function(x){var b=document.createElement('button');b.type='button';b.dataset.t=x[0];b.textContent=x[1];b.onclick=function(){setTab(x[0])};bar.appendChild(b)});
 h.after(bar);
 var first=W.querySelector('.card:has(table.plans)'),box=document.createElement('div');box.className='psearch card';box.dataset.tab='products';
 box.style.padding='8px';box.innerHTML='<input type=search placeholder="Search products..." autocomplete=off>';
 if(first)first.before(box);else bar.after(box);
 box.querySelector('input').oninput=function(){var v=this.value.toLowerCase();W.querySelectorAll('.pcard').forEach(function(c){var h=c.querySelector('h3');c.classList.toggle('phide',v&&tx(h).toLowerCase().indexOf(v)<0)})};
 decorate();var t='products';try{t=sessionStorage.getItem(K)||t}catch(e){}setTab(t)}
W.addEventListener('input',function(e){var tr=e.target.closest&&e.target.closest('tr.plrow');if(tr&&tr.querySelector('.psum'))sum(tr)});
W.addEventListener('change',function(e){var tr=e.target.closest&&e.target.closest('tr.plrow');if(tr&&tr.querySelector('.psum'))sum(tr)});
var pend=0;new MutationObserver(function(){if(pend)return;pend=1;requestAnimationFrame(function(){pend=0;
 if(!W.querySelector(':scope>.ptabs'))init();else{classify();decorate()}})}).observe(W,{childList:true});
init()})();</script>"""


BOT_CSS = ("<style id=bot-ui>"
 "html body .btabs{gap:5px!important;padding:6px!important;flex-wrap:nowrap!important}"
 "html body .btabs button{flex:1 1 0!important;min-width:0!important;font-size:11.5px!important;padding:6px 3px!important;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}"
 "html body .bcard{border-left:3px solid var(--bd)!important}"
 "html body .bcard[data-st=ok]{border-left-color:#10b981!important}html body .bcard[data-st=wait]{border-left-color:#f59e0b!important}html body .bcard[data-st=bad]{border-left-color:#f43f5e!important}"
 "html body .bcard>div:first-child>div:first-child>b:first-child{font-size:14px!important}html body .bcard>div:first-child .mu b{font-size:inherit!important;color:var(--tx);font-weight:600!important}"
 "html body .bcard>div:first-child .mu{font-size:11.5px!important;line-height:1.55;margin-top:3px}"
 "html body .bcard>div:first-child code{font-size:11px!important;padding:1px 6px}"
 "html body .bsec{font-size:10.5px;letter-spacing:.1em;text-transform:uppercase;color:var(--ac);font-weight:600;margin:14px 0 6px}"
 "html body .bacc{gap:6px!important;margin-top:0!important}"
 "html body .bacc>a,html body .bacc>form{flex:1 1 44%}"
 "html body .bacc>a .btn,html body .bacc>a.btn,html body .bacc>form button{width:100%;text-align:center}"
 "html body .bacc>a.btn{display:flex;align-items:center;justify-content:center;min-height:34px}"
 "html body .blogin{flex:0 0 100%;padding:7px 10px;border:1px dashed var(--bd);border-radius:10px;font-size:12px!important}"
 "html body .blogin code{cursor:pointer;word-break:break-all}"
 "html body .bctl{display:grid!important;grid-template-columns:repeat(4,1fr);gap:6px!important;margin-top:0!important}"
 "html body .bctl>form,html body .bctl>a{margin:0;min-width:0}html body .bctl>form button,html body .bctl>a button{width:100%;padding:6px 2px!important}"
 "html body .bctl .ic{display:none}"
 "html body .bctl>.bext{grid-column:1/-1;order:9;display:flex!important;gap:0!important}"
 "html body .bext input{flex:1;width:auto!important;border-radius:10px 0 0 10px!important}"
 "html body .bctl>.bext{flex-wrap:nowrap!important}html body .bctl>.bext button{width:auto!important;flex:0 0 auto;padding:6px 16px!important;border-radius:0 10px 10px 0!important;white-space:nowrap}"
 "html body .bfiles{margin-top:12px}"
 "html body .bfiles>summary{list-style:none;display:inline-block;padding:5px 12px;border:1px solid var(--bd);border-radius:20px;font-size:12px;cursor:pointer}"
 "html body .bfiles>summary::-webkit-details-marker{display:none}"
 "html body .bfiles form{display:flex!important;flex-direction:column;align-items:stretch;gap:6px!important;margin-top:10px!important;padding:10px;border:1px solid var(--bd);border-radius:12px}"
 "html body .bfiles form input[type=file]{width:100%!important;max-width:100%}"
 "html body .bfiles form a{display:block}html body .bfiles form a button{width:100%}"
 "html body .bdanger{margin-top:14px;padding-top:10px;border-top:1px solid var(--bd);display:flex;justify-content:flex-end}"
 "html body .bdanger button.r{background:transparent!important;border:1px solid #f43f5e!important;color:#f43f5e!important}"
 "html body .bdanger .ic{width:14px;height:14px}"
 "</style>")
BOT_JS = r"""<script>(function(){
var W=document.querySelector('.wrap'),h=W&&W.querySelector('h2');if(!W||!h||!/Reseller Bots/i.test(h.textContent))return;
function copy(t){try{navigator.clipboard.writeText(t);if(window.rgToast)rgToast('Copied '+t,'ok')}catch(e){}}
function lab(el,t){var d=document.createElement('div');d.className='bsec';d.textContent=t;el.before(d)}
function enh(){W.querySelectorAll(':scope>.card').forEach(function(c){
 if(c.dataset.benh)return;var del=c.querySelector('form[action$="/delete"]');if(!del)return;c.dataset.benh='1';c.classList.add('bcard');
 var head=c.firstElementChild,pl=head&&head.querySelector('.pill');
 if(pl)c.dataset.st=pl.classList.contains('a')?'ok':(pl.classList.contains('c')?'wait':'bad');
 var rows=c.querySelectorAll(':scope>div.row'),acc=rows[0],ctl=rows[1];
 if(acc&&ctl){acc.classList.add('bacc');ctl.classList.add('bctl');lab(acc,'Panel access');lab(ctl,'Control');
  var lg=acc.querySelector('span.mu');if(lg){lg.classList.add('blogin');lg.querySelectorAll('code').forEach(function(k){k.title='Tap to copy';k.onclick=function(){copy(k.textContent)}})}
  var ex=ctl.querySelector('form[action$="/extend"]');if(ex)ex.classList.add('bext');
  var dz=document.createElement('div');dz.className='bdanger';if(del.parentNode===ctl)dz.appendChild(del);c.appendChild(dz);
  var fl=c.querySelectorAll(':scope>form[enctype]');
  if(fl.length){var d=document.createElement('details');d.className='bfiles';var s=document.createElement('summary');s.textContent='Database & bot code';d.appendChild(s);
   fl.forEach(function(f){d.appendChild(f)});c.insertBefore(d,dz)}}})}
var pend=0;new MutationObserver(function(){if(pend)return;pend=1;requestAnimationFrame(function(){pend=0;enh()})}).observe(W,{childList:true});
enh()})();</script>"""

@app.after_request
def slim_admin(resp):
    try:
        if resp.status_code != 200 or resp.mimetype != "text/html" or resp.direct_passthrough:
            return resp
        html = resp.get_data(as_text=True)
        i = html.rfind("</body>")
        if i < 0 or "id=snd-css" in html:
            return resp
        admin = request.path.startswith("/admin")
        shell = ("class=atop" in html or 'class="atop"' in html or "class=top" in html or 'class="top"' in html)
        if not shell:
            return resp
        extra = (ADMIN_SLIM_CSS if admin else "") + SND_CSS + SND_ROW + SND_JS
        if admin and request.path.rstrip("/") == "/admin/products":
            extra += PROD_CSS + PROD_JS
        if admin and request.path.rstrip("/") == "/admin/bots":
            extra += BOT_CSS + BOT_JS
        resp.set_data(html[:i] + extra + html[i:])
    except Exception as e:
        print("[slim] %s" % e)
    return resp


# ---- v18: forms are sent in the background (no full page refresh) -> nav.js
try:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "nav.js"), encoding="utf-8") as _fh:
        NAV_JS = _fh.read()
except OSError:
    NAV_JS = ""
NAV_VER = str(len(NAV_JS))


@app.route("/_nav.js")
def nav_js():
    resp = Response(NAV_JS, mimetype="application/javascript")
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.after_request
def inject_nav(resp):
    try:
        if (NAV_JS and resp.status_code == 200 and resp.mimetype == "text/html" and not resp.direct_passthrough):
            html = resp.get_data(as_text=True)
            if "</body>" in html and "/_nav.js" not in html and 'class="wrap"' in html.replace("class=wrap", 'class="wrap"'):
                resp.set_data(html.replace("</body>", '<script src="/_nav.js?v=%s" defer></script></body>' % NAV_VER, 1))
    except Exception as e:
        print("[nav] %s" % e)
    return resp


@app.route("/admin/branding", methods=["GET", "POST"])
@admin_required
def admin_branding():
    if request.method == "POST":
        a = request.form.get("action")
        if a == "logo":
            f = request.files.get("logo")
            raw = f.read(LOGO_MAX_BYTES + 1) if f and f.filename else b""
            if not raw:
                flash("Choose an image first", "err")
            elif len(raw) > LOGO_MAX_BYTES:
                flash("Image is too big (max 8 MB)", "err")
            else:
                try:
                    import io
                    from PIL import Image
                    im = Image.open(io.BytesIO(raw))
                    im.load()
                    im = im.convert("RGBA")
                    im.thumbnail((256, 256))
                    buf = io.BytesIO()
                    im.save(buf, "PNG", optimize=True)
                    set_setting("logo_data", base64.b64encode(buf.getvalue()).decode())
                    set_setting("logo_ver", str(int(time.time())))
                    flash("Logo saved. It now shows in the menu, on the login page and on the dashboard.", "ok")
                except Exception:
                    flash("This file is not a valid image (use PNG, JPG, WEBP or GIF)", "err")
        elif a == "remove":
            set_setting("logo_data", "")
            set_setting("logo_ver", "")
            flash("Logo removed - the default icon is shown again", "ok")
        elif a == "bg":
            f = request.files.get("bg")
            raw = f.read(BG_MAX_BYTES + 1) if f and f.filename else b""
            if not raw:
                flash("Choose an image first", "err")
            elif len(raw) > BG_MAX_BYTES:
                flash("Image is too big (max 12 MB)", "err")
            else:
                try:
                    import io
                    from PIL import Image, ImageOps
                    im = Image.open(io.BytesIO(raw))
                    im.load()
                    im = ImageOps.exif_transpose(im).convert("RGB")
                    im.thumbnail((1600, 1600))
                    buf = io.BytesIO()
                    im.save(buf, "JPEG", quality=82, optimize=True)
                    set_setting("bg_data", base64.b64encode(buf.getvalue()).decode())
                    set_setting("bg_ver", str(int(time.time())))
                    flash("Background saved. It now shows on every page (login, dashboard, admin).", "ok")
                except Exception:
                    flash("This file is not a valid image (use PNG, JPG, WEBP or GIF)", "err")
        elif a == "bg_dim":
            set_setting("bg_dim", request.form.get("dim") if request.form.get("dim") in BG_DIM else "mid")
            flash("Saved", "ok")
        elif a == "bg_remove":
            set_setting("bg_data", "")
            set_setting("bg_ver", "")
            flash("Background removed", "ok")
        elif a == "site_name":
            nm = clean_site_name(request.form.get("site_name"))
            if request.form.get("reset"):
                set_setting("site_name", "")
                flash("Site name reset to the default: %s" % BRAND, "ok")
            elif not nm:
                flash("Site name must be 1-40 characters (no < > symbols)", "err")
            else:
                set_setting("site_name", nm)
                flash("Site name saved: %s. It is now used everywhere on the website." % nm, "ok")
        elif a == "support":
            v = request.form.get("support_tg", "").strip()
            v = re.sub(r"^(https?://)?(www\.)?(t\.me|telegram\.me)/", "", v, flags=re.I).lstrip("@").split("?")[0].strip("/")
            if not v:
                set_setting("support_tg", "")
                flash("Support button removed from the dashboard", "ok")
            elif re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", v) or re.fullmatch(r"\d{5,15}", v):
                set_setting("support_tg", v)
                flash("Support button saved. It now shows on the dashboard.", "ok")
            else:
                flash("Enter your Telegram username (like @yourname) or a t.me link", "err")
        elif a == "look":
            set_setting("site_mode", "light" if request.form.get("mode") == "light" else "dark")
            set_setting("signup_on", "1" if request.form.get("signup") else "0")
            flash("Saved", "ok")
        return redirect("/admin/branding")
    return render_template("admin_branding.html", site_name=brand_name(), default_name=BRAND, has_logo=bool(get_setting("logo_data")), has_bg=bool(get_setting("bg_data")), bg_dim=get_setting("bg_dim", "mid"),
                           mode=get_setting("site_mode", "dark"), signup=signup_on(), support_tg=get_setting("support_tg", ""), page="branding")


# ---------------------------------------------------------------- admin: backup / restore
RESTORE_KEEP = ("tg_token", "tg_admin", "adm_linked", "tg_link_required", "gh_repo", "gh_token", "gh_status")
BACKUP_TABLES = ["products", "plans", "resellers", "custom_prices", "license_keys", "stock", "settings",
                 "topups", "broadcasts", "broadcast_reads", "devices", "sub_markup", "sub_hidden", "sub_log", "id_memory"]      # music has its OWN backup (below)


@app.route("/admin/backup")
@admin_required
def admin_backup():
    counts = {t: q("SELECT COUNT(*) FROM %s" % t, one=True)[0] for t in BACKUP_TABLES}
    songs = q("SELECT * FROM music ORDER BY pos, id")
    size = 0
    for m in songs:
        try:
            size += os.path.getsize(os.path.join(MUSIC_DIR, os.path.basename(m["url"]))) if m["url"].startswith("/media/") else 0
        except OSError:
            pass
    last = int(get_setting("auto_backup_last", "0") or 0)
    repo, gtok = gh_cfg()
    return render_template("admin_backup.html", gh_repo=repo, gh_on=bool(repo and gtok), gh_files=ghbackup.files(repo, gtok),
                           gh_status=get_setting("gh_status", ""), counts=counts, songs=len(songs), msize=round(size / 1048576, 1), page="backup",
                           ab_on=auto_backup_on(), ab_hours=auto_backup_hours(), ab_status=get_setting("auto_backup_status", ""),
                           ab_last=time.strftime("%d %b %Y, %I:%M %p", time.gmtime(last + TZ_OFFSET)) if last else "",
                           ab_files=sorted(os.listdir(AUTO_BACKUP_DIR))[-AUTO_BACKUP_KEEP:][::-1] if os.path.isdir(AUTO_BACKUP_DIR) else [])


def gh_cfg():
    return (get_setting("gh_repo", "") or "").strip(), (get_setting("gh_token", "") or "").strip()


def build_backup():
    """Whole-panel snapshot (same format the Restore button reads). Music is NOT inside."""
    out = dict(app="reseller-panel", version=1, created=int(time.time()), tables={})
    for t in BACKUP_TABLES:
        out["tables"][t] = [dict(r) for r in q("SELECT * FROM %s" % t)]
    # the GitHub token must never be inside a backup file
    out["tables"]["settings"] = [r for r in out["tables"]["settings"] if not str(r["k"]).startswith("gh_")]
    try:                                                    # every reseller bot (with its own database) travels inside this ONE file
        out["bots"] = botmake.export_for_backup()
    except Exception:
        pass
    name = "backup_%s.json" % time.strftime("%Y%m%d_%H%M", time.gmtime(time.time() + TZ_OFFSET))
    return name, json.dumps(out, ensure_ascii=False).encode("utf-8")


# ---- AUTOMATIC backup every 12 hours: saved on the server + sent to the admin's Telegram chat
AUTO_BACKUP_DIR = os.path.join(DATA_DIR, "auto_backups")
AUTO_BACKUP_KEEP = 48                                                    # newest files kept on the server
AUTO_BACKUP_LOCK = threading.Lock()


def auto_backup_hours():
    try:
        return max(1, min(168, int(get_setting("auto_backup_hours", "1"))))
    except ValueError:
        return 12


def auto_backup_on():
    return get_setting("auto_backup", "1") == "1"


def run_auto_backup():
    """Make one backup now. Returns (ok, message). Never raises."""
    if not AUTO_BACKUP_LOCK.acquire(blocking=False):
        return False, "A backup is already running"
    try:
        name, raw = build_backup()
        os.makedirs(AUTO_BACKUP_DIR, exist_ok=True)
        with open(os.path.join(AUTO_BACKUP_DIR, name), "wb") as f:
            f.write(raw)
        files = sorted(x for x in os.listdir(AUTO_BACKUP_DIR) if x.startswith("backup_") and x.endswith(".json"))
        for old_f in files[:-AUTO_BACKUP_KEEP]:
            try:
                os.remove(os.path.join(AUTO_BACKUP_DIR, old_f))
            except OSError:
                pass
        set_setting("auto_backup_last", str(int(time.time())))
        repo, gtok = gh_cfg()
        if repo and gtok:
            if q("SELECT COUNT(*) FROM products", one=True)[0]:     # an empty new server is not uploaded
                _, gmsg = ghbackup.upload(repo, gtok, name, raw)
            else:
                gmsg = "Skipped: no products yet"
            set_setting("gh_status", gmsg)
        tok, adm = tg_token(), tg_admin()
        if not tok or not adm:
            set_setting("auto_backup_status", "Saved on server only - connect the Telegram bot + admin chat to receive it")
            return False, "Saved on the server, but Telegram bot / admin chat is not set"
        send_name, send_raw, mime = name, raw, "application/json"
        if len(raw) > 45 * 1024 * 1024:                                   # Telegram bot upload limit is 50 MB
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr(name, raw)
            send_name, send_raw, mime = name[:-5] + ".zip", bio.getvalue(), "application/zip"
        cap = "\U0001F4BE <b>%s</b> - AUTO BACKUP\n\U0001F552 %s\n\U0001F4E6 %s KB" % (
            esc(brand_name()), time.strftime("%d %b %Y, %I:%M %p", time.gmtime(time.time() + TZ_OFFSET)), round(len(send_raw) / 1024, 1))
        import requests
        r = requests.post("https://api.telegram.org/bot%s/sendDocument" % tok,
                          data={"chat_id": adm, "caption": cap, "parse_mode": "HTML"},
                          files={"document": (send_name, send_raw, mime)}, timeout=(10, 90))
        ok = r.status_code == 200 and r.json().get("ok")
        set_setting("auto_backup_status", "Sent to Telegram" if ok else "Telegram refused the file (HTTP %s)" % r.status_code)
        return bool(ok), ("Backup sent to your Telegram" if ok else "Telegram did not accept the file (HTTP %s)" % r.status_code)
    except Exception as e:
        set_setting("auto_backup_status", "Failed: %s" % str(e)[:80])
        return False, "Backup failed: %s" % str(e)[:80]
    finally:
        AUTO_BACKUP_LOCK.release()


def backup_worker():
    time.sleep(120)                                        # let the site finish starting first
    while True:
        try:
            if auto_backup_on():
                last = int(get_setting("auto_backup_last", "0") or 0)
                if time.time() - last >= auto_backup_hours() * 3600:
                    run_auto_backup()
        except Exception:
            pass
        time.sleep(60)                                     # check every minute (works even after a Render restart)


@app.route("/admin/backup/auto", methods=["POST"])
@admin_required
def admin_backup_auto():
    act = request.form.get("action")
    if act == "now":
        ok, msg = run_auto_backup()
        flash(msg, "ok" if ok else "err")
    else:
        set_setting("auto_backup", "1" if request.form.get("on") == "1" else "0")
        try:
            set_setting("auto_backup_hours", str(max(1, min(168, int(request.form.get("hours", "12"))))))
        except ValueError:
            pass
        flash("Auto backup settings saved", "ok")
    return redirect("/admin/backup")


@app.route("/admin/backup/github", methods=["POST"])
@admin_required
def admin_backup_github():
    old_repo, old_tok = gh_cfg()
    repo = (request.form.get("repo") or "").strip().replace("https://github.com/", "").strip("/")
    repo = repo[:-4] if repo.endswith(".git") else repo
    tok = (request.form.get("token") or "").strip() or old_tok
    ok, msg = ghbackup.check(repo, tok)
    if ok:
        set_setting("gh_repo", repo)
        set_setting("gh_token", tok)
        msg += ". Press 'Backup now' to send the first backup"
    flash(msg, "ok" if ok else "err")
    return redirect("/admin/backup")


@app.route("/admin/backup/download")
@admin_required
def admin_backup_download():
    name, raw = build_backup()
    return Response(raw, mimetype="application/json",
                    headers={"Content-Disposition": 'attachment; filename="%s"' % name,
                             "Cache-Control": "no-store"})


@app.route("/admin/backup/file/<name>")
@admin_required
def admin_backup_file(name):
    name = os.path.basename(name)
    p = os.path.join(AUTO_BACKUP_DIR, name)
    if not (name.startswith("backup_") and name.endswith(".json") and os.path.isfile(p)):
        return "Not found", 404
    with open(p, "rb") as f:
        raw = f.read()
    return Response(raw, mimetype="application/json", headers={"Content-Disposition": 'attachment; filename="%s"' % name, "Cache-Control": "no-store"})


@app.route("/admin/backup/restore", methods=["POST"])
@admin_required
def admin_backup_restore():
    f = request.files.get("file")
    try:
        gh_file = request.form.get("gh_file")
        if gh_file:
            raw = ghbackup.fetch(*gh_cfg(), gh_file)
        else:
            raw = f.read() if f and f.filename else b"null"
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or data.get("app") != "reseller-panel" or not isinstance(data.get("tables"), dict):
            raise ValueError("This is not a backup file of this panel")
        tables = data["tables"]
    except (ValueError, UnicodeDecodeError, OSError) as e:
        flash("Restore failed: %s" % (e if isinstance(e, ValueError) and "backup" in str(e) else "invalid file"), "err")
        return redirect("/admin/backup")
    c = sqlite3.connect(DB, timeout=20, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=OFF")
    try:
        c.execute("BEGIN IMMEDIATE")
        keep = {r_["k"]: r_["v"] for r_ in c.execute("SELECT k,v FROM settings WHERE k IN (%s)" % ",".join("?" * len(RESTORE_KEEP)), RESTORE_KEEP)}
        for t in reversed(BACKUP_TABLES):
            c.execute("DELETE FROM %s" % t)
        total = 0
        for t in BACKUP_TABLES:          # table names come from the fixed list above
            cols = [r[1] for r in c.execute("PRAGMA table_info(%s)" % t)]
            for row in tables.get(t) or []:
                keys = [k for k in row if k in cols]      # only known column names are ever used
                if not keys:
                    continue
                vals = [row[k] for k in keys]
                if any(isinstance(v, (dict, list)) for v in vals):
                    raise ValueError("bad value in table %s" % t)
                c.execute("INSERT INTO %s(%s) VALUES(%s)" % (t, ",".join(keys), ",".join("?" * len(keys))), vals)
                total += 1
        for k_, v_ in keep.items():                  # this server's bot token / admin chat stay as they are
            if v_:
                c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)", (k_, v_))
        c.execute("UPDATE resellers SET tg_chat=''")  # a backup never brings reseller / user Telegram links back
        c.execute("DELETE FROM tg_link")
        c.execute("COMMIT")
        _SET_CACHE.clear()
        load_admin_user()                               # restored username works at once, no restart needed
        try:
            idkeep.ensure(c)
            idkeep.snapshot(c)                              # old backups have no id memory: remember the restored ids
        except Exception:
            pass
        try:
            bot.refresh_map()                                   # premium emoji choices come back to life at once
        except Exception:
            pass
        bots_msg = ""
        try:                                                # bring back the reseller bots (their own data, token, users ...) - they start by themselves
            n_b, n_s = botmake.import_from_backup(data.get("bots"))
            if n_b or n_s:
                bots_msg = " Bots: %d restored%s%s." % (n_b, " and starting now" if n_b else "", (", %d already existed (untouched)" % n_s) if n_s else "")
        except Exception as e_:
            bots_msg = " Bots could not be restored (%s) - use Admin > Bots > Restore." % str(e_)[:60]
        flash("Backup restored (%d records).%s Music is not part of this backup - restore it from the Music backup below." % (total, bots_msg), "ok")
    except Exception as e:
        try:
            c.execute("ROLLBACK")
        except Exception:
            pass
        flash("Restore failed, nothing was changed: %s" % str(e)[:120], "err")
    finally:
        c.close()
    return redirect("/admin/backup")


# ---- separate MUSIC backup (one .zip: song list + the uploaded audio files)
@app.route("/admin/music/backup")
@admin_required
def admin_music_backup():
    rows = [dict(r) for r in q("SELECT title, url FROM music ORDER BY pos, id")]
    fd, path = tempfile.mkstemp(suffix=".zip", dir=DATA_DIR)
    os.close(fd)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:          # audio is already compressed
        z.writestr("music.json", json.dumps(dict(app="reseller-panel-music", version=1, rows=rows), ensure_ascii=False))
        for m in rows:
            if m["url"].startswith("/media/"):
                fp = os.path.join(MUSIC_DIR, os.path.basename(m["url"]))
                if os.path.isfile(fp):
                    z.write(fp, "files/" + os.path.basename(m["url"]))

    @after_this_request
    def _rm(resp):
        try:
            os.remove(path)
        except OSError:
            pass
        return resp
    name = "music_backup_%s.zip" % time.strftime("%Y%m%d_%H%M", time.gmtime(time.time() + TZ_OFFSET))
    return send_file(path, as_attachment=True, download_name=name, mimetype="application/zip", max_age=0)


@app.route("/admin/music/restore", methods=["POST"])
@admin_required
def admin_music_restore():
    f = request.files.get("file")
    try:
        z = zipfile.ZipFile(f.stream)
        meta = json.loads(z.read("music.json").decode("utf-8"))
        if meta.get("app") != "reseller-panel-music" or not isinstance(meta.get("rows"), list):
            raise ValueError("bad")
    except Exception:
        flash("This is not a music backup file of this panel", "err")
        return redirect("/admin/backup")
    for m in q("SELECT * FROM music"):                                  # replace the current library
        if m["url"].startswith("/media/"):
            try:
                os.remove(os.path.join(MUSIC_DIR, os.path.basename(m["url"])))
            except OSError:
                pass
    q("DELETE FROM music", commit=True)
    names = {n for n in z.namelist() if n.startswith("files/") and not n.endswith("/")}
    n_files = n_rows = 0
    for n in names:
        safe = secure_filename(os.path.basename(n))
        if safe:
            with z.open(n) as src, open(os.path.join(MUSIC_DIR, safe), "wb") as dst:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    dst.write(chunk)
            n_files += 1
    for m in meta["rows"]:
        url = str(m.get("url") or "")
        if url.startswith("/media/") and not os.path.isfile(os.path.join(MUSIC_DIR, secure_filename(os.path.basename(url)))):
            continue                                                    # file missing inside the zip
        q("INSERT INTO music(title,url,pos) VALUES(?,?,(SELECT COALESCE(MAX(pos),0)+1 FROM music))", (str(m.get("title") or "")[:200], url), commit=True)
        n_rows += 1
    flash("Music restored: %d song(s), %d audio file(s)." % (n_rows, n_files), "ok")
    return redirect("/admin/backup")


# ---------------------------------------------------------------- v17: ACCESS (Bot Make switch, Telegram link for users, Google login)
def _v17_schema():
    c = db()
    try:
        cols = [r[1] for r in c.execute("PRAGMA table_info(resellers)")]
        for col in ("gid", "email"):
            if col not in cols:
                c.execute("ALTER TABLE resellers ADD COLUMN %s TEXT DEFAULT ''" % col)
        mcols = [r[1] for r in c.execute("PRAGMA table_info(music)")]
        if "pos" not in mcols:
            c.execute("ALTER TABLE music ADD COLUMN pos INTEGER NOT NULL DEFAULT 0")
            for n_, r_ in enumerate(c.execute("SELECT id FROM music ORDER BY id").fetchall(), 1):
                c.execute("UPDATE music SET pos=? WHERE id=?", (n_, r_[0]))
        c.execute("CREATE TABLE IF NOT EXISTS tg_link(token TEXT PRIMARY KEY, rid INTEGER NOT NULL, ts INTEGER NOT NULL)")
        c.execute("UPDATE resellers SET tg_chat='' WHERE tg_chat IS NOT NULL AND tg_chat<>''")     # v17.10: no reseller/user Telegram links
        c.execute("DELETE FROM tg_link")
        c.execute("CREATE TABLE IF NOT EXISTS adm_devices(id INTEGER PRIMARY KEY, dev_id TEXT NOT NULL, label TEXT, ip TEXT, "
                  "status TEXT NOT NULL DEFAULT 'pending', created INTEGER NOT NULL, decided INTEGER, last_seen INTEGER)")
        c.commit()
    finally:
        c.close()


_v17_schema()


# ---- Bot Make ON / OFF (global switch + one switch per reseller)
def bm_allowed(r):
    try:
        if r["role"] == "user":                             # Bot Make is for resellers only
            return False
        if get_setting("botmake_on", "1") == "0":
            return False
        return get_setting("bm_off_%d" % r["id"], "0") != "1"
    except Exception:
        return True


app.jinja_env.globals["bm_allowed"] = bm_allowed
app.jinja_env.globals["bm_global_on"] = lambda: get_setting("botmake_on", "1") != "0"


@app.before_request
def _bm_gate():
    if request.path.startswith("/bot-make") and session.get("rid"):
        r = q("SELECT * FROM resellers WHERE id=?", (session["rid"],), one=True)
        if r and r["role"] == "user":
            return redirect("/upgrade")
        if r and not bm_allowed(r):
            flash("Bot Make is turned off by the admin.", "err")
            return redirect("/dashboard")


# ---- Telegram link for USER accounts: website -> bot (/start link_<token>) -> account linked automatically
LINK_OK = ("/link-telegram", "/logout", "/theme", "/music.json", "/media/")
_BOT_UN = {}


def link_required():
    return False        # v17.10: users create an account directly, no Telegram link needed


def tg_bot_username():
    m = re.search(r"(?:t\.me/|telegram\.me/|^@)([A-Za-z0-9_]{4,32})", (get_setting("tg_bot_link") or "").strip())
    if m:
        return m.group(1)
    tok = tg_token()
    if tok in _BOT_UN:
        return _BOT_UN[tok]
    try:
        me = bot.api("getMe", _timeout=6)
        un = str((me or {}).get("username") or "") if isinstance(me, dict) else ""
    except Exception:
        un = ""
    if un:
        _BOT_UN[tok] = un
    return un


def tg_link_claim(cid, token, frm):
    """Called by the bot when someone sends /start link_<token>. Returns (ok, html text for the chat)."""
    row = q("SELECT * FROM tg_link WHERE token=?", (token,), one=True)
    if not row or time.time() - row["ts"] > 1800:
        return False, "\u274C This link has expired.\nGo back to the website and press the Telegram button again."
    r = q("SELECT * FROM resellers WHERE id=? AND deleted=0", (row["rid"],), one=True)
    if not r:
        return False, "\u274C Account not found."
    other = q("SELECT username FROM resellers WHERE tg_chat=? AND id<>? AND deleted=0", (str(cid), r["id"]), one=True)
    if other:
        return False, "\u274C This Telegram account is already linked to another account."
    q("UPDATE resellers SET tg_chat=? WHERE id=?", (str(cid), r["id"]), commit=True)
    q("DELETE FROM tg_link WHERE rid=?", (r["id"],), commit=True)
    try:
        if tg_admin():
            bot.send(tg_admin(), "<blockquote>\U0001F517 <b>TELEGRAM LINKED</b></blockquote>\n\U0001F464 User: <b>%s</b>\n"
                                 "\U0001F194 Chat ID: <code>%s</code>" % (esc(r["username"]), esc(cid)), what="telegram linked")
    except Exception:
        pass
    return True, ("\u2705 <b>%s</b>\n\nYour account <b>%s</b> is now linked.\nGo back to the website &mdash; it opens by itself. "
                  "Purchase alerts will arrive here." % (esc(brand_name()), esc(r["username"])))


@app.route("/link-telegram")
@reseller_required
def link_telegram():
    return redirect("/dashboard")        # v17.10: Telegram link page removed
    r = request.r
    un = tg_bot_username()
    row = q("SELECT * FROM tg_link WHERE rid=?", (r["id"],), one=True)
    if row and time.time() - row["ts"] < 1500:
        token = row["token"]
    else:
        token = secrets.token_hex(12)
        q("DELETE FROM tg_link WHERE rid=? OR ts<?", (r["id"], int(time.time()) - 3600), commit=True)
        q("INSERT INTO tg_link(token,rid,ts) VALUES(?,?,?)", (token, r["id"], int(time.time())), commit=True)
    url = ("https://t.me/%s?start=link_%s" % (un, token)) if un else ""
    return render_template("link_tg.html", title="Link Telegram", url=url, uname=un, who=r["username"])


@app.route("/link-telegram/status")
@reseller_required
def link_telegram_status():
    return jsonify(linked=bool((request.r["tg_chat"] or "").strip()))


# ---- Google sign-up / login (OAuth 2.0, needs Client ID + Secret from Google Cloud Console)
def google_conf():
    return (get_setting("google_client_id", "").strip(), get_setting("google_client_secret", "").strip())


def google_on():
    cid, sec = google_conf()
    return bool(cid and sec) and get_setting("google_on", "1") != "0"


app.jinja_env.globals["google_on"] = google_on


def google_redirect_uri():
    base = (get_setting("public_url") or "").strip().rstrip("/") or request.host_url.rstrip("/")
    return base + "/auth/google/callback"


@app.route("/auth/google", strict_slashes=False)
def auth_google():
    if request.args.get("code") and request.args.get("state"):       # Google sent the user back to this address
        return auth_google_callback()
    if not google_on():
        flash("Google sign-in is not available right now.", "err")
        return redirect("/login")
    if session.get("rid"):
        return redirect("/dashboard")
    from urllib.parse import urlencode
    state = secrets.token_urlsafe(24)
    session["g_state"] = state
    qs = urlencode(dict(client_id=google_conf()[0], redirect_uri=google_redirect_uri(), response_type="code",
                        scope="openid email profile", state=state, prompt="select_account"))
    return redirect("https://accounts.google.com/o/oauth2/v2/auth?" + qs)


@app.route("/auth/google/callback", strict_slashes=False)
@app.route("/auth/google/<path:rest>")                               # tolerate a slightly different callback address
def auth_google_callback(rest=None):
    import requests
    dev, is_new = get_dev()
    ip = request.remote_addr or "?"

    def out(resp):
        return set_dev_cookie(resp, dev, is_new)
    st = session.pop("g_state", None)
    if request.args.get("error") or not st or not same(st, request.args.get("state", "")) or not request.args.get("code"):
        flash("Google sign-in was cancelled or expired. Please try again.", "err")
        return out(redirect("/login"))
    if rl_blocked("gauth:" + ip, 20, 600):
        flash("Too many attempts. Please wait 10 minutes.", "err")
        return out(redirect("/login"))
    rl_hit("gauth:" + ip)
    cid, sec = google_conf()
    try:
        tj = requests.post("https://oauth2.googleapis.com/token", timeout=12, data=dict(
            code=request.args["code"], client_id=cid, client_secret=sec,
            redirect_uri=google_redirect_uri(), grant_type="authorization_code")).json()
        at = tj.get("access_token")
        if not at:
            raise ValueError(tj.get("error_description") or tj.get("error") or "no token")
        info = requests.get("https://openidconnect.googleapis.com/v1/userinfo", timeout=12,
                            headers={"Authorization": "Bearer " + at}).json()
    except Exception as e:
        flash("Google sign-in failed: %s" % str(e)[:100], "err")
        return out(redirect("/login"))
    sub, email = str(info.get("sub") or ""), str(info.get("email") or "").strip().lower()
    if not sub or not email or info.get("email_verified") is False:
        flash("Google did not give a verified email. Please try again.", "err")
        return out(redirect("/login"))
    r = q("SELECT * FROM resellers WHERE gid=? AND deleted=0", (sub,), one=True)
    if not r:
        if rl_blocked("signup:" + ip, 6, 3600):
            flash("Too many accounts created from this network. Try again later.", "err")
            return out(redirect("/login"))
        base = re.sub(r"[^A-Za-z0-9_.\-]", "", email.split("@")[0])[:20]
        if len(base) < 3:
            base = (base + "user")[:20]
        name = base
        while same(name.upper(), ADMIN_USER.upper()) or q("SELECT 1 FROM resellers WHERE lower(username)=lower(?)", (name,), one=True):
            name = "%s%d" % (base[:19], secrets.randbelow(9000) + 1000)
        try:
            q("INSERT INTO resellers(username,pw,balance,api_key,created,role,otp_on,gid,email) VALUES(?,?,?,?,?,?,?,?,?)",
              (name, generate_password_hash(secrets.token_urlsafe(24)), 0, new_api_key(), int(time.time()), "user", 0, sub, email), commit=True)
        except sqlite3.IntegrityError:
            flash("Could not create the account. Please try again.", "err")
            return out(redirect("/login"))
        rl_hit("signup:" + ip)
        r = q("SELECT * FROM resellers WHERE username=?", (name,), one=True)
        try:
            if tg_admin():
                bot.send(tg_admin(), "<blockquote>\U0001F195 <b>NEW USER ACCOUNT (Google)</b></blockquote>\n\U0001F464 User: <b>%s</b>\n"
                                     "\U0001F4E7 %s\n\U0001F310 IP: <code>%s</code>\n\U0001F552 %s" % (esc(name), esc(email), esc(ip), fmt(time.time())),
                         what="new google user (%s)" % name)
        except Exception:
            pass
    if not r["active"]:
        flash("Your account is disabled. Please contact admin.", "err")
        return out(redirect("/login"))
    if r["role"] == "user":                                  # USER: Google is the login (no device check, no code)
        session.clear()
        session["rid"] = r["id"]
        session["pwh"] = pw_fp(r)
        return out(with_theme(redirect("/dashboard"), r))
    return out(with_theme(redirect(next_step(r, dev, fresh=True)), r))


# ---- Admin > Access (Bot Make switch, Telegram link, Google)
@app.route("/admin/access", methods=["GET", "POST"])
@admin_required
def admin_access():
    if request.method == "POST":
        a = request.form.get("action")
        if a == "bm_global":
            set_setting("botmake_on", "1" if request.form.get("on") == "1" else "0")
            flash("Bot Make is now %s for everybody." % ("ON" if get_setting("botmake_on", "1") != "0" else "OFF"), "ok")
        elif a == "bm_one":
            rid = int(num(request.form.get("rid")))
            off = get_setting("bm_off_%d" % rid, "0") == "1"
            set_setting("bm_off_%d" % rid, "0" if off else "1")
            flash("Bot Make turned %s for that reseller." % ("ON" if off else "OFF"), "ok")
        elif a == "link":
            set_setting("tg_link_required", "1" if request.form.get("on") else "0")
            set_setting("tg_bot_link", request.form.get("bot_link", "").strip()[:120])
            _BOT_UN.clear()
            flash("Telegram link settings saved.", "ok")
        elif a == "signup_toggle":
            set_setting("signup_on", "1" if request.form.get("on") == "1" else "0")
            flash("Create New Account is now %s." % ("ON" if request.form.get("on") == "1" else "OFF (hidden everywhere)"), "ok")
        elif a == "google_toggle":
            set_setting("google_on", "1" if request.form.get("on") == "1" else "0")
            flash("Google sign-up / login is now %s." % ("ON" if request.form.get("on") == "1" else "OFF (hidden everywhere)"), "ok")
        elif a == "google":
            cid, sec = request.form.get("cid", "").strip(), request.form.get("secret", "").strip()
            if cid:
                set_setting("google_client_id", cid)
            if sec:
                set_setting("google_client_secret", sec)
            set_setting("public_url", request.form.get("public_url", "").strip().rstrip("/")[:120])
            flash("Google settings saved.", "ok")
        nxt = request.form.get("next", "")
        return redirect(nxt if nxt.startswith("/admin/") and not nxt.startswith("//") else "/admin/access")
    sec = google_conf()[1]
    rs = q("SELECT id, username FROM resellers WHERE role<>'user' AND deleted=0 ORDER BY username")
    return render_template("admin_access.html", page="access", bm_on=get_setting("botmake_on", "1") != "0",
                           rs=[dict(id=x["id"], username=x["username"], off=get_setting("bm_off_%d" % x["id"], "0") == "1") for x in rs],
                           link_on=get_setting("tg_link_required", "1") != "0", bot_link=get_setting("tg_bot_link", ""),
                           bot_un=tg_bot_username() if tg_token() else "", has_token=bool(tg_token()),
                           su_on=signup_on(), g_cid=google_conf()[0], g_tail=sec[-4:] if sec else "", g_on=get_setting("google_on", "1") != "0",
                           public_url=get_setting("public_url", ""), redirect_uri=google_redirect_uri())


# ---- premium emoji: a change is sent to the admin's Telegram as a fresh backup a minute later
_emoji_bk = [None]


def schedule_emoji_backup():
    def go():
        _emoji_bk[0] = None
        try:
            if auto_backup_on():
                run_auto_backup()
        except Exception as e:
            print("[emoji-backup]", e)
    t = _emoji_bk[0]
    if t:
        t.cancel()
    t = threading.Timer(60, go)
    t.daemon = True
    _emoji_bk[0] = t
    t.start()


# ---------------------------------------------------------------- AUTO PRICE PROTECTION (v16.1)
# When Tahir API or VIP Seller Hub RAISES the price of a plan that is imported here, the selling prices
# (reseller + user) are raised automatically so they are never below  new provider cost + X %.
# Prices are only ever raised by this feature, never lowered. Runs in the background + "Check now" button.
_ap_lock = threading.Lock()


def ap_conf():
    return dict(on=get_setting("auto_price_on", "1") != "0",
                pr=max(num(get_setting("auto_price_pct_reseller", "5"), 5.0), 0.0),
                pu=max(num(get_setting("auto_price_pct_user", "5"), 5.0), 0.0),
                mins=6)   # every 6 minutes, so the provider APIs do not block us


def ap_conf_src(src):
    """v18.8: settings for one API. VIP Seller Hub has its own switch + % (set on its All Products page);
    until they are saved there it uses the same values as the Auto Price page."""
    cf = ap_conf()
    if src in ("vsh", "lic"):
        g = cf
        cf = dict(cf)
        cf["on"] = get_setting("%s_auto_price_on" % src, "1" if g["on"] else "0") != "0"
        cf["pr"] = max(num(get_setting("%s_auto_price_pct_reseller" % src, "%g" % g["pr"]), g["pr"]), 0.0)
        cf["pu"] = max(num(get_setting("%s_auto_price_pct_user" % src, "%g" % g["pu"]), g["pu"]), 0.0)
    return cf


def _ap_costs(src, cat=None):
    """{provider plan id (str): fresh cost in INR} from a FRESH catalog, or None if the API is not set up."""
    if src == "tahir":
        if not (get_setting("tahir_token") or "").strip():
            return None
        cat = cat or load_catalog(refresh=True)
        return {str(pid): float(pl.get("price") or 0) for pid, (_p, pl) in catalog_plans(cat).items()}
    if src == "lic":
        if not lic_token() or not lic_base():
            return None
        cat = cat or lic_load_catalog(refresh=True)
        return {str(pl["plan_id"]): float(pl.get("price") or 0) for p in cat.get("products", []) for pl in p.get("plans") or []}
    if not vsh_token():
        return None
    cat = cat or vsh_load_catalog(refresh=True)
    out = {}
    for p in cat.get("products", []):
        for pl in p.get("plans") or []:
            out[str(pl["plan_id"])] = float(pl.get("price") or 0)
    return out


def auto_price_run(force=False, only=None, cats=None):
    """One check of both APIs (or only one: only="tahir" / "vsh"). cats = {src: catalog already loaded}
    so a page refresh does not call the API twice. Returns the status dict (also saved for the admin page)."""
    if not _ap_lock.acquire(blocking=False):
        return None
    try:
        cats = cats or {}
        changes, errors, checked = [], [], 0
        ran = False
        for src, label in (("tahir", "Tahir API"), ("vsh", "VIP Seller Hub"), ("lic", "License API")):
            if only and src != only:
                continue
            cf = ap_conf_src(src)
            if not api_enabled(src):   # auto price OFF still keeps the cost fresh (Pro price follows it)
                continue
            ran = True
            try:
                costs = _ap_costs(src, cats.get(src))
            except Exception as e:
                errors.append("%s: %s" % (label, str(e)[:120]))
                continue
            if costs is None:
                continue
            for pl in q("SELECT pl.*, p.name AS pname FROM plans pl JOIN products p ON p.id=pl.product_id "
                        "WHERE pl.prov_src=? AND pl.mode='provider'", (src,)):
                new = costs.get(str(pl["prov_pid"]))
                if new is None or new <= 0:
                    continue
                checked += 1
                old = float(pl["cost"] or 0)
                if abs(new - old) < 0.005:
                    continue
                if old <= 0 or new < old or not (cf["on"] or force):   # first time seen, or provider got cheaper:
                    q("UPDATE plans SET cost=? WHERE id=?", (new, pl["id"]), commit=True)   # remember cost only
                    continue
                cur_rp = float(pl["price"] or 0)
                cur_up = float(user_price_of(pl))
                new_rp = max(cur_rp, round(new * (1 + cf["pr"] / 100.0), 2))
                new_up = max(cur_up, round(new * (1 + cf["pu"] / 100.0), 2))
                q("UPDATE plans SET cost=?, price=?, user_price=? WHERE id=?", (new, new_rp, new_up, pl["id"]), commit=True)
                q("UPDATE custom_prices SET price=? WHERE plan_id=? AND price<?", (new_rp, pl["id"], new_rp), commit=True)
                changes.append(dict(src=label, product=pl["pname"], plan=pl["name"], old_cost=old, new_cost=new,
                                    old_rp=cur_rp, new_rp=new_rp, old_up=cur_up, new_up=new_up))
        if not ran and not force:
            return None
        st = dict(ts=int(time.time()), checked=checked, changed=len(changes), errors=errors, forced=bool(force))
        set_setting("auto_price_status" if not only else "auto_price_status_%s" % only, json.dumps(st))
        if not only:
            set_setting("auto_price_status_vsh", json.dumps(st))
        if changes:
            try:
                old_log = json.loads(get_setting("auto_price_log", "[]") or "[]")
            except ValueError:
                old_log = []
            stamped = [dict(c, ts=st["ts"]) for c in changes]
            set_setting("auto_price_log", json.dumps((stamped + old_log)[:60]))
            if tg_admin():
                lines = ["<blockquote>\U0001F4C8 <b>PRICE AUTO-UPDATED</b></blockquote>",
                         "Provider raised %d plan price(s). Your selling prices were raised automatically:" % len(changes)]
                for c in changes[:12]:
                    lines.append("\n<b>%s</b> - %s (%s)\nProvider: %.2f \u2192 %.2f INR\nReseller: %.2f \u2192 %.2f INR\nUser: %.2f \u2192 %.2f INR"
                                 % (esc(c["product"]), esc(c["plan"]), esc(c["src"]), c["old_cost"], c["new_cost"],
                                    c["old_rp"], c["new_rp"], c["old_up"], c["new_up"]))
                if len(changes) > 12:
                    lines.append("\n...and %d more (see Admin > Auto Price)" % (len(changes) - 12))
                try:
                    bot.send(tg_admin(), "\n".join(lines), what="auto price update")
                except Exception as e:
                    print("[auto-price] telegram failed:", e)
        return st
    finally:
        _ap_lock.release()


def auto_price_worker():
    time.sleep(20)
    while True:
        try:
            auto_price_run()
        except Exception as e:
            print("[auto-price] error:", e)
        try:
            extras.check_balances()
        except Exception as e:
            print("[low-balance] error:", e)
        time.sleep(360)


@app.route("/admin/auto-price", methods=["GET", "POST"])
@admin_required
def admin_auto_price():
    if request.method == "POST":
        a = request.form.get("action")
        if a == "save":
            set_setting("auto_price_on", "1" if request.form.get("on") else "0")
            set_setting("auto_price_pct_reseller", "%g" % max(num(request.form.get("pr"), 5.0), 0.0))
            set_setting("auto_price_pct_user", "%g" % max(num(request.form.get("pu"), 5.0), 0.0))
            set_setting("auto_price_mins", str(min(max(int(num(request.form.get("mins"), 30)), 5), 1440)))
            flash("Auto price settings saved.", "ok")
        elif a == "run":
            st = auto_price_run(force=True)
            if st is None:
                flash("A check is already running. Try again in a moment.", "err")
            elif st["errors"]:
                flash("Checked %d plan(s), %d raised. Problem: %s" % (st["checked"], st["changed"], "; ".join(st["errors"])), "err")
            else:
                flash("Checked %d plan(s). Prices raised: %d." % (st["checked"], st["changed"]), "ok")
        return redirect("/admin/auto-price")
    try:
        st = json.loads(get_setting("auto_price_status", "") or "null")
    except ValueError:
        st = None
    try:
        log = json.loads(get_setting("auto_price_log", "[]") or "[]")
    except ValueError:
        log = []
    return render_template("admin_auto_price.html", cf=ap_conf(), st=st, log=log, page="autoprice")


@app.route("/admin/bulk-price", methods=["GET", "POST"])
@admin_required
def admin_bulk_price():
    """Raise (or lower) ALL reseller prices and/or ALL user prices by a percentage, in one click."""
    if request.method == "POST":
        pct = num(request.form.get("pct"), 0.0)
        tgt = request.form.get("target", "")
        if not (-90 <= pct <= 1000) or pct == 0:
            flash("Enter a percentage between -90 and 1000 (not 0).", "err")
            return redirect("/admin/bulk-price")
        if tgt not in ("reseller", "user", "both"):
            flash("Choose what to change.", "err")
            return redirect("/admin/bulk-price")
        f = 1 + pct / 100.0
        n = 0
        c = db()
        try:
            for pl in c.execute("SELECT * FROM plans").fetchall():
                rp = float(pl["price"] or 0)
                up = user_price_of(pl)
                new_rp, new_up = rp, round(up, 2)      # a side that is not selected keeps its current price
                if tgt in ("reseller", "both"):
                    new_rp = round(rp * f, 2)
                if tgt in ("user", "both"):
                    new_up = round(up * f, 2)
                c.execute("UPDATE plans SET price=?, user_price=? WHERE id=?", (new_rp, new_up, pl["id"]))
                n += 1
            if tgt in ("reseller", "both") and request.form.get("custom"):
                for cp in c.execute("SELECT * FROM custom_prices").fetchall():
                    c.execute("UPDATE custom_prices SET price=? WHERE reseller_id=? AND plan_id=?",
                              (round(float(cp["price"] or 0) * f, 2), cp["reseller_id"], cp["plan_id"]))
            c.commit()
        finally:
            c.close()
        flash("Done: %d plan(s) changed by %+g%% (%s)." % (n, pct, {"reseller": "Reseller price", "user": "User price",
                                                                     "both": "Reseller + User price"}[tgt]), "ok")
        return redirect("/admin/bulk-price")
    cnt = q("SELECT COUNT(*) FROM plans", one=True)[0]
    return render_template("admin_bulk_price.html", cnt=cnt, page="bulkprice")


threading.Thread(target=topup_worker, daemon=True, name="topup-worker").start()
threading.Thread(target=backup_worker, daemon=True, name="auto-backup").start()
threading.Thread(target=auto_price_worker, daemon=True, name="auto-price").start()
bot.start()                                   # Telegram bot (login codes, alerts, device approval)

from templates_ui8 import TEMPLATES, ic  # noqa: E402
from markupsafe import Markup  # noqa: E402
app.jinja_env.globals["ic"] = ic


def brand_mark(icon="crown", size=22):
    """The uploaded logo (Admin > Logo & Theme) or, if none, the default icon."""
    v = get_setting("logo_ver")
    if v and get_setting("logo_data"):
        return Markup('<img class="brandimg" src="/logo?v=%s" alt="">' % _html.escape(v))
    return ic(icon, size)


app.jinja_env.globals["brand_mark"] = brand_mark
app.jinja_env.globals["user_price_of"] = user_price_of


@app.context_processor
def inject_site():
    return dict(site_mode=get_setting("site_mode", "dark"), BRAND=brand_name())

# ---- v18.4: "Customize" amount button on Add Balance (users + resellers) and plain-POST key form
def _patch_tpl(name, old, new):
    t = TEMPLATES.get(name, "")
    if old in t and new not in t:
        TEMPLATES[name] = t.replace(old, new, 1)


_patch_tpl("wallet.html", "{% endfor %}</div>\n<input type=hidden name=amount id=am",
           "{% endfor %}<button type=button class=\"amt\" id=cbtn data-a=\"\">{{ic('qr',16)}} Customize</button></div>\n"
           "<div id=cbox style=\"display:none;margin:10px 0\"><div class=mu style=\"margin-bottom:6px\">Enter your own amount ({{CURRENCY}}{{cmin}} - {{CURRENCY}}{{cmax}})</div>"
           "<input type=number id=cin inputmode=numeric min=\"{{cmin}}\" max=\"{{cmax}}\" step=1 placeholder=\"Amount\" style=\"width:100%;font-size:18px\"></div>\n"
           "<input type=hidden name=custom id=cflag value=0>\n<input type=hidden name=amount id=am")
_patch_tpl("wallet.html", "</script>\n{% if tops %}",
           "</script>\n<script>(function(){var am=document.getElementById('am'),fl=document.getElementById('cflag'),bx=document.getElementById('cbox'),"
           "bt=document.getElementById('cbtn'),inp=document.getElementById('cin');if(!bt)return;var first=document.querySelector('.amt');"
           "function sync(){am.value=inp.value||'';fl.value='1'}"
           "bt.addEventListener('click',function(){bx.style.display='block';fl.value='1';sync();inp.focus()});"
           "document.querySelectorAll('.amt').forEach(function(b){if(b!==bt)b.addEventListener('click',function(){bx.style.display='none';fl.value='0'})});"
           "inp.addEventListener('input',sync);"
           "var f=am.form;f.addEventListener('submit',function(e){if(fl.value==='1'){var v=parseInt(inp.value,10);"
           "if(!(v>={{cmin}}&&v<={{cmax}})){e.preventDefault();if(window.rgToast)rgToast('Enter an amount from {{cmin}} to {{cmax}}','err');else alert('Enter an amount from {{cmin}} to {{cmax}}')}}})})()</script>\n{% if tops %}")
# key form: normal POST with explicit action (no background submit)
_patch_tpl("admin_stock.html", "<form method=post><input type=hidden name=action value=add>",
           "<form method=post action=\"/admin/stock/{{pl.id}}\" data-noajax><input type=hidden name=action value=add>")

# v19 part 11: STOCK FIRST - API / Tahir / VIP Seller Hub plans get a "Stock" button (manual keys are sold first, then the API)
_STK = ("""<a class=btn href="/admin/stock/{{pl.id}}" style="padding:8px 12px" title="Manual keys are sold first, then the API">"""
        """{{ic('key',16)}}Stock <span class="pill c">{{e.stock}}</span></a>""")
_pm = TEMPLATES.get("admin_products.html", "")
_o1 = "{{ic('code',16)}}API</a>{% elif pl.mode=='provider' %}"
_o2 = "#{{pl.prov_pid}}</span>{% endif %}\n<form method=post style=\"display:inline\" onsubmit=\"return confirm('Delete plan?')\">"
if _o1 in _pm:
    _pm = _pm.replace(_o1, "{{ic('code',16)}}API</a> " + _STK + "{% elif pl.mode=='provider' %}", 1)
if _o2 in _pm:
    _pm = _pm.replace(_o2, "#{{pl.prov_pid}}</span> " + _STK + "{% endif %}\n<form method=post style=\"display:inline\" onsubmit=\"return confirm('Delete plan?')\">", 1)
TEMPLATES["admin_products.html"] = _pm
import idui  # noqa: E402
idui.patch(TEMPLATES)

TEMPLATES["admin_manual_keys.html"] = """{% extends 'abase.html' %}{% block c %}
{% if cur %}<a href="/admin/manual-keys">{{ic('back',16)}} All products</a><h2>{{ic('key',24)}} {{cur.name}}</h2>
<div class=mu>Paste keys under the plan you want (one key per line).</div>
{% for e in plans %}{% set pl=e.pl %}<div class=card><div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap"><h3>{{pl.name}}</h3>
<span><span class="pill p">{{ {'stock':'Manual keys','api':'External API','random':'Auto-generate','provider':'Main API'}[pl.mode or 'random'] }}</span> <span class="pill c">{{e.stock}} available</span></span></div>
{% if (pl.mode or 'random') in ('provider','api') %}<div class=mu>STOCK FIRST: keys you add here are sold first. When they are finished this plan keeps selling from its API automatically.</div>{% endif %}
<form method=post action="/admin/manual-keys/add" data-noajax><input type=hidden name=plan_id value="{{pl.id}}">
<textarea name=keys placeholder="One key per line" required style="width:100%;min-height:90px"></textarea>
{% if (pl.mode or 'random')=='random' %}<label class=mu style="display:flex;gap:8px;align-items:center;margin-top:8px"><input type=checkbox name=make_manual value=1 checked> Also switch this plan to "Manual keys"</label>{% endif %}
<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px"><button class=g>{{ic('plus')}} Add Keys</button><a class=btn href="/admin/stock/{{pl.id}}">{{ic('key',16)}} View / edit keys</a></div></form></div>
{% else %}<div class=card>No plans in this product yet. Add a plan on the Products page first.</div>{% endfor %}
{% else %}<h2>{{ic('key',24)}} Manual Keys</h2><div class=mu>Choose a product, then add keys to its plans.</div>
{% for e in rows %}<a class=card href="/admin/manual-keys?p={{e.p.id}}" style="display:flex;justify-content:space-between;align-items:center;gap:8px;text-decoration:none;color:inherit"><b>{{e.p.name}}</b><span><span class="pill p">{{e.n}} plans</span> <span class="pill c">{{e.stock}} keys</span></span></a>
{% else %}<div class=card>No products yet.</div>{% endfor %}{% endif %}{% endblock %}"""
_patch_tpl("abase.html", '<a href="/admin/products" class="{{\'on\' if page==\'products\'}}">Products</a>',
           '<a href="/admin/products" class="{{\'on\' if page==\'products\'}}">Products</a><a href="/admin/manual-keys" class="{{\'on\' if page==\'mkeys\'}}">Manual Keys</a>')

# ---- v18.7: admin panel speed - no always-animated blurred blobs, no blur on every card, skip painting off-screen cards
_ADMIN_FAST_CSS = ("/* v18.7 speed */body::before,body::after{animation:none!important;filter:none!important;will-change:auto}"
                   "body::before{background:radial-gradient(circle,var(--ac) 0%,transparent 70%)!important}"
                   "body::after{background:radial-gradient(circle,var(--ac2) 0%,transparent 70%)!important}"
                   ".card,.stat,.flash{backdrop-filter:none!important;-webkit-backdrop-filter:none!important}"
                   ".card{content-visibility:auto;contain-intrinsic-size:auto 260px}"
                   "button:hover,.btn:hover{filter:none!important}")
_t = TEMPLATES.get("abase.html", "")
if "v18.7 speed" not in _t and "</style>" in _t:
    TEMPLATES["abase.html"] = _t.replace("</style>", _ADMIN_FAST_CSS + "</style>", 1)

TEMPLATES["admin_feedback.html"] = r"""{% extends 'abase.html' %}{% block c %}<h2>{{ic('send',24)}} Customer Feedback Channel</h2>
<div class=card><p class=mu>Every delivered purchase (panel or API) is posted to your channel. Buyer name, user ID and key are <b>hidden</b> (D***n). Panel / API is never shown. Add your Telegram bot (Admin &gt; Telegram) as <b>admin</b> of the channel first.</p>
<p class=mu>Posting to: <b>{{ target or 'CHANNEL NOT FOUND - see below' }}</b><br>Posting bot: <b>{% if me %}@{{ me }}{% else %}not connected (Admin &gt; Telegram){% endif %}</b> &mdash; this exact bot must be <b>admin</b> of the channel.</p>
{% if det %}<p class=mu>Detected channels (bot is admin there):</p>{% for cid, title in det %}<form method=post style="display:inline"><input type=hidden name=action value=use><input type=hidden name=chat value="{{ cid }}"><button class=btn>Use: {{ title }}</button></form> {% endfor %}{% else %}<p class=mu>No channel detected yet. Add the bot as admin of the channel (or post any message in the channel after that) and reload this page.</p>{% endif %}
<form method=post><input type=hidden name=action value=save>
<p class=mu>Post purchases to the channel</p><select name=fb_on style="width:100%"><option value="1" {{ 'selected' if v.fb_on=='1' }}>ON</option><option value="0" {{ 'selected' if v.fb_on!='1' }}>OFF</option></select>
<p class=mu>Channel link or chat ID (https://t.me/yourchannel, @yourchannel or -100...)</p><input name=fb_chat value="{{ v.fb_chat }}" placeholder="https://t.me/yourchannel" style="width:100%">
<p class=mu>Your shop bot username for the button (people tap it and go straight to that bot)</p><input name=fb_bot value="{{ v.fb_bot }}" placeholder="@YourShopBot" style="width:100%">
<p class=mu>Button text</p><input name=fb_btn value="{{ v.fb_btn }}" placeholder="Buy Your Keys" style="width:100%">
<p class=mu>Button premium emoji ID (optional, digits only)</p><input name=fb_btn_emoji value="{{ v.fb_btn_emoji }}" style="width:100%">
<p class=mu><b>Premium emoji, one for each place</b> (digits only; empty = normal emoji / none)</p>
{% for a, fb, lab in slots %}<p class=mu>{{ fb }} {{ lab }}</p><input name="fb_e_{{ a }}" value="{{ v['fb_e_' ~ a] }}" placeholder="premium emoji ID" style="width:100%">{% endfor %}
<p class=mu>Message text (put <code>{e_title}</code> <code>{e_buyer}</code> <code>{e_uid}</code> <code>{e_product}</code> <code>{e_plan}</code> <code>{e_qty}</code> <code>{e_key}</code> <code>{e_status}</code> where each emoji should appear)</p><textarea name=fb_text rows=12 style="width:100%">{{ v.fb_text }}</textarea>
<p class=mu>Fill-ins: <code>{buyer}</code> <code>{uid}</code> <code>{product}</code> <code>{plan}</code> <code>{qty}</code> <code>{key}</code>. Bold etc.: <code>&lt;b&gt;text&lt;/b&gt;</code>, <code>&lt;code&gt;{key}&lt;/code&gt;</code>.<br>
<b>Premium emoji:</b> write a normal emoji + its ID in braces, e.g. <code>&#128511;{PREMIUM_ID}</code> (digits instead of PREMIUM_ID). Emoji from Admin &gt; Telegram &gt; Premium emoji picker also turn premium by themselves.</p>
<p class=mu>Last result: <b>{{ v.fb_last or '-' }}</b></p>
<button class=btn>Save</button> <button class=btn name=action value=test>Save + send a test post</button></form></div>{% endblock %}"""
_t2 = TEMPLATES.get("abase.html", "")
_a = '<a href="/admin/telegram" class="{{\'on\' if page==\'telegram\'}}">Telegram</a>'
if _a in _t2 and "/admin/feedback" not in _t2:
    TEMPLATES["abase.html"] = _t2.replace(_a, _a + '<a href="/admin/feedback" class="{{\'on\' if page==\'feedback\'}}">Feedback</a>', 1)


# ---- built-in payment system: Admin > Gateway page (Paytm MID + UPI / FamPay Gmail + app password + UPI), same as the RG bot
_GW_NEW = """<div class=card><h3>{{ic('qr',20)}} Payment System <span class="pill {{'g' if ps_conn and ps_on else 'e'}}">{{ (ps_on|upper ~ ' ON') if ps_conn and ps_on else 'Not connected' }}</span></h3>
<p class=mu>Paytm works through your gateway (URL + API token); FamPay is built in. Fill the account, choose which one is <b>ON</b>, press <b>Save &amp; Connect</b>. The QR is made from the ON account, the payment is detected automatically and the balance is added at once.</p>
{% if ps_err %}<div class="flash err">{{ps_err}}</div>{% endif %}
<form method=post autocomplete=off><input type=hidden name=action value=save_ps>
<p class=mu>Switch ON one or more. If more than one is ON, the customer chooses.</p>
{% for v,n in [('paytm','Paytm QR'),('phonepe','PhonePe QR'),('fampay','FamPay UPI')] %}<label style="display:flex;gap:8px;align-items:center;margin:6px 0"><input type=checkbox name=ps_on value="{{v}}" style="width:auto" {{'checked' if v in ps_list}}> {{n}}</label>{% endfor %}
<p class=hint>PhonePe uses the same Gateway URL + API token below. PhonePe must be set up and enabled on your gateway site.</p>
<p class=mu style="margin-top:16px"><b>PAYTM</b> &mdash; your payment gateway: URL + API token only (Paytm MID / UPI ID / shop name are saved on the gateway site)</p>
<p class=mu>Gateway URL</p><input name=ps_gw_url value="{{ps_gw_url}}" placeholder="http://paygatway.shop" autocomplete=off autocapitalize=off style="width:100%">
<p class=mu style="margin-top:10px">API token{% if ps_gw_tok_saved %} &mdash; saved. Leave empty to keep it.{% endif %}</p><input name=ps_gw_token type=password placeholder="paste the API key" autocomplete=new-password style="width:100%">
<p class=mu style="margin-top:16px"><b>FAMPAY</b> &mdash; Gmail + 16-letter app password + UPI ID</p>
<p class=mu>FamPay Gmail</p><input name=ps_fp_gmail value="{{ps_fp_gmail}}" placeholder="you@gmail.com" autocomplete=off autocapitalize=off style="width:100%">
<p class=mu style="margin-top:10px">Gmail App Password (16 letters){% if ps_pw_saved %} &mdash; saved. Leave empty to keep it.{% endif %}</p><input name=ps_fp_pw type=password placeholder="xxxx xxxx xxxx xxxx" autocomplete=new-password style="width:100%">
<p class=mu style="margin-top:10px">FamPay UPI ID</p><input name=ps_fp_upi value="{{ps_fp_upi}}" placeholder="name@fam" autocomplete=off autocapitalize=off style="width:100%">
<p class=mu style="margin-top:10px">FamPay shop name</p><input name=ps_fp_shop value="{{ps_fp_shop}}" placeholder="shown to the customer in the UPI app" autocomplete=off style="width:100%">
<p class=mu style="margin-top:16px"><b>Timer</b></p>
<p class=mu>Payment valid for (minutes)</p><input name=ps_minutes value="{{ps_minutes}}" inputmode=numeric style="width:120px">
<button class=g style="margin-top:14px">{{ic('save')}} Save &amp; Connect</button>
<p class=hint>Paytm: the site creates the QR through your gateway, asks the gateway about the order and credits only on SUCCESS with the exact amount. FamPay: the site reads the &ldquo;money received&rdquo; mail in the Gmail (IMAP must be ON), only real FamPay mails count, and every open order gets its own amount (a few paise are added when two orders would have the same amount). Many payments at the same time are fine.</p></form>
<form method=post style="margin-top:10px;display:flex;gap:10px;flex-wrap:wrap"><input type=hidden name=action value=set_ps>
{% for v,n in [('paytm','Paytm'),('phonepe','PhonePe'),('fampay','FamPay')] %}<button name=gw value="{{v}}" class="{{'g' if v in ps_list else 'o'}}">{{n}} {{'&#9679; ON'|safe if v in ps_list else 'OFF'}}</button>{% endfor %}
<button name=gw value="" class=o>All OFF</button></form></div>
"""
_g0 = TEMPLATES["admin_gateway.html"]
_i0 = _g0.index("<div class=card><h3>Gateway Base URL</h3>")
_i1 = _g0.index("<div class=card><h3>Amounts &amp;")
_g0 = _g0[:_i0] + _GW_NEW + _g0[_i1:]
_g0 = _g0.replace("{{'Binance (USDT)' if t.provider=='binance' else 'My gateway' if t.provider=='pgw' else ('Paytm (old)' if t.provider=='zyvo' else 'Fampay (old)')}}",
                  "{{'Binance (USDT)' if t.provider=='binance' else 'Paytm' if t.provider=='paytm' else 'PhonePe' if t.provider=='phonepe' else 'FamPay' if t.provider=='fampay' else 'Old gateway'}}")
_g0 = _g0.replace("<h2>{{ic('qr',24)}} Payment Gateway</h2>", "<h2>{{ic('qr',24)}} Payment System</h2>", 1)
TEMPLATES["admin_gateway.html"] = _g0
TEMPLATES["choose_gw.html"] = """{% extends 'rbase.html' %}{% block c %}
<h2 style="margin-top:14px">{{CURRENCY}}{{amount}}</h2><div class=mu>Choose your QR</div>
<form class=card method=post action="{{request.path}}" data-noajax>{% for k,v in keep %}<input type=hidden name="{{k}}" value="{{v}}">{% endfor %}
{% for m in methods %}<button class=genb name=gw value="{{m}}" style="font-size:17px;margin-top:10px;background:{{ {'paytm':'#0a5fb4','phonepe':'#5f259f','fampay':'#b45309'}[m] }};color:#fff">{{ic('qr',20)}} {{ {'paytm':'Paytm UPI QR','phonepe':'PhonePe UPI QR','fampay':'FamPay UPI QR'}[m] }}</button>{% endfor %}
</form><a class="btn o" href="{{'/upgrade' if request.path=='/upgrade' else '/unlimited' if request.path.startswith('/unlimited') else '/wallet'}}">Back</a>{% endblock %}"""
_wp = TEMPLATES["wallet_pay.html"]
_wp = _wp.replace("<div class=qrbox", "{% if t.provider in ('paytm','phonepe','fampay') %}<h3 style=\"justify-content:center\">{{ {'paytm':'Paytm','phonepe':'PhonePe','fampay':'FamPay'}[t.provider] }} QR</h3>{% endif %}\n<div class=qrbox", 1)
_wp = _wp.replace("Verification runs automatically for 5 minutes, even after you leave this page.{% endif %}",
                  "Verification runs automatically for {{mins}} minutes, even after you leave this page.{% endif %}")
TEMPLATES["wallet_pay.html"] = _wp


# ================================================================ v19 part 15: UNLIMITED PASS (per product)
# Admin sets: product + price + days. A reseller/user pays (wallet or QR) and then gets that ONE product for FREE
# (price 0, any quantity) until the days end. After that the normal price is charged again. Other products are always charged.
# Admin can switch an offer ON/OFF and show it to everybody / only chosen accounts / everybody except chosen accounts.
def unl_active(rid, product_id, c=None):
    """Expiry (unix time) of a running pass of this account for this product, else 0."""
    sql = "SELECT expires FROM unl_access WHERE reseller_id=? AND product_id=? AND expires>?"
    a = (rid, product_id, int(time.time()))
    row = c.execute(sql, a).fetchone() if c is not None else q(sql, a, one=True)
    return int(row[0]) if row else 0


def unl_map(rid):
    """{product_id: expires} of every running pass of this account."""
    return {r[0]: r[1] for r in q("SELECT product_id, expires FROM unl_access WHERE reseller_id=? AND expires>?", (rid, int(time.time())))}


def unl_offer_visible(o, rid, ids):
    if not int(o["enabled"] or 0):
        return False
    if o["scope"] == "only":
        return rid in ids
    if o["scope"] == "except":
        return rid not in ids
    return True


def unl_offers_for(rid):
    """Offers this account may see (ON + inside the show/hide rule)."""
    out = []
    sc = {}
    for r in q("SELECT offer_id, reseller_id FROM unl_scope"):
        sc.setdefault(r[0], set()).add(r[1])
    for o in q("SELECT o.*, p.name pname FROM unl_offers o JOIN products p ON p.id=o.product_id "
               "WHERE COALESCE(p.hidden,0)=0 ORDER BY o.id"):
        if unl_offer_visible(o, rid, sc.get(o["id"], set())):
            out.append(o)
    return out


def unl_menu(r):
    """True when the 'Unlimited' menu link should be shown for this account."""
    try:
        rid = int(r["id"])
        return bool(unl_map(rid)) or bool(unl_offers_for(rid))
    except Exception:
        return False


app.jinja_env.globals["unl_menu"] = unl_menu


def unl_grant(c, rid, offer_id, product_id, days, paid, via):
    """Start or extend a pass (inside the caller's transaction). Returns the new end time."""
    now = int(time.time())
    row = c.execute("SELECT expires FROM unl_access WHERE reseller_id=? AND product_id=?", (rid, product_id)).fetchone()
    base = row[0] if (row and row[0] > now) else now            # buying again while it runs = the days are ADDED
    exp = base + int(days) * 86400
    if row:
        c.execute("UPDATE unl_access SET expires=?, offer_id=?, paid_total=paid_total+?, started=CASE WHEN expires>? THEN started ELSE ? END "
                  "WHERE reseller_id=? AND product_id=?", (exp, offer_id, paid, now, now, rid, product_id))
    else:
        c.execute("INSERT INTO unl_access(reseller_id,product_id,offer_id,started,expires,paid_total) VALUES(?,?,?,?,?,?)",
                  (rid, product_id, offer_id, now, exp, paid))
    c.execute("INSERT INTO unl_sales(reseller_id,product_id,amount,days,via,ts) VALUES(?,?,?,?,?,?)", (rid, product_id, paid, int(days), via, now))
    return exp


def unl_grant_paid(c, t):
    """QR payment verified (called inside credit_topup's transaction). purpose = 'unl:<offer_id>:<days>'."""
    try:
        _, oid, days = (t["purpose"] or "").split(":")
        oid, days = int(oid), int(days)
    except Exception:
        return None
    o = c.execute("SELECT o.*, p.name pname FROM unl_offers o JOIN products p ON p.id=o.product_id WHERE o.id=?", (oid,)).fetchone()
    if not o:
        return None                       # offer was deleted meanwhile: credit_topup puts the money in the wallet instead
    exp = unl_grant(c, t["reseller_id"], oid, o["product_id"], days, t["amount"], "qr")
    return dict(product=o["pname"], days=days, expires=exp)


def notify_unl(r, info, amount, how):
    if not r:
        return
    try:
        if tg_admin():
            bot.send(tg_admin(), "<blockquote>\U0001F48E <b>UNLIMITED PASS BOUGHT</b></blockquote>\n\U0001F464 <b>%s</b>\n\U0001F4E6 %s &middot; %s days\n"
                                 "\U0001F4B8 Paid: <b>%s</b> (%s)\n\u23F3 Until: %s" % (esc(r["username"]), esc(info["product"]), info["days"], inr(amount), how, fmt(info["expires"])),
                     what="unlimited pass (%s)" % r["username"])
    except Exception:
        pass


def _unl_scope_ids(oid):
    return {r[0] for r in q("SELECT reseller_id FROM unl_scope WHERE offer_id=?", (oid,))}


@app.route("/unlimited")
@reseller_required
def unlimited_page():
    r = request.r
    mine = unl_map(r["id"])
    names = {p["id"]: p["name"] for p in q("SELECT id, name FROM products")}
    offers = unl_offers_for(r["id"])
    rows = [dict(id=o["id"], product=o["pname"], price=o["price"], days=o["days"], active=bool(mine.get(o["product_id"])),
                 until=fmt(mine[o["product_id"]]) if mine.get(o["product_id"]) else "") for o in offers]
    shown = {o["product_id"] for o in offers}
    extra = [dict(product=names.get(pid, "?"), until=fmt(exp)) for pid, exp in mine.items() if pid not in shown]   # pass still running, offer hidden/removed
    return render_template("unlimited.html", r=r, rows=rows, extra=extra, ready=gw_is_ready(), page="unlimited")


@app.route("/unlimited/buy", methods=["POST"])
@reseller_required
def unlimited_buy():
    r = request.r
    if r["role"] == "pro":
        flash("Unlimited offers are priced in rupees and are not available to Pro (USD) accounts.", "err")
        return redirect("/unlimited")
    oid = int(num(request.form.get("offer_id")))
    o = q("SELECT o.*, p.name pname FROM unl_offers o JOIN products p ON p.id=o.product_id WHERE o.id=? AND COALESCE(p.hidden,0)=0", (oid,), one=True)
    if not o or not unl_offer_visible(o, r["id"], _unl_scope_ids(oid)):
        flash("This offer is not available.", "err")
        return redirect("/unlimited")
    price, days = int(round(o["price"])), int(o["days"])
    if request.form.get("method") == "wallet":
        c = sqlite3.connect(DB, timeout=20, isolation_level=None)
        c.row_factory = sqlite3.Row
        try:
            c.execute("BEGIN IMMEDIATE")
            cur = c.execute("UPDATE resellers SET balance=balance-? WHERE id=? AND active=1 AND balance>=?", (price, r["id"], price))
            if cur.rowcount != 1:
                c.execute("ROLLBACK")
                flash("Not enough wallet balance. Add balance or pay by QR.", "err")
                return redirect("/unlimited")
            exp = unl_grant(c, r["id"], oid, o["product_id"], days, price, "wallet")
            c.execute("COMMIT")
        except Exception as e:
            try:
                c.execute("ROLLBACK")
            except Exception:
                pass
            flash("Could not activate: %s" % e, "err")
            return redirect("/unlimited")
        finally:
            c.close()
        notify_unl(r, dict(product=o["pname"], days=days, expires=exp), price, "wallet")
        flash("Unlimited %s is ON until %s. Generate as many keys as you want, no balance is cut." % (o["pname"], fmt(exp)), "ok")
        return redirect("/unlimited")
    if not gw_is_ready():
        flash("QR payment is not set up. Pay from your wallet.", "err")
        return redirect("/unlimited")
    method, chooser = pick_gateway(price)
    if chooser:
        return chooser
    try:
        tid = start_payment(r["id"], price, "unl:%d:%d" % (oid, days), method)
    except Exception as e:
        flash("Could not create the QR: %s" % e, "err")
        return redirect("/unlimited")
    return redirect("/wallet/pay/%d" % tid)


def _unl_parse_names(txt):
    ids, bad = [], []
    for nm in re.split(r"[,\s]+", (txt or "").strip()):
        if not nm:
            continue
        row = q("SELECT id FROM resellers WHERE lower(username)=? AND deleted=0", (nm.lower(),), one=True)
        (ids if row else bad).append(row["id"] if row else nm)
    return ids, bad


@app.route("/admin/unlimited", methods=["GET", "POST"])
@admin_required
def admin_unlimited():
    if request.method == "POST":
        f, a = request.form, request.form.get("action", "")
        oid = int(num(f.get("offer_id")))
        if a in ("create", "save"):
            price, days = int(num(f.get("price"), 0)), int(num(f.get("days"), 0))
            scope = f.get("scope") if f.get("scope") in ("all", "only", "except") else "all"
            ids, bad = _unl_parse_names(f.get("names"))
            if not (1 <= price <= 100000) or not (1 <= days <= 3650):
                flash("Price must be 1-100000 and days 1-3650.", "err")
                return redirect("/admin/unlimited")
            if a == "create":
                pid = int(num(f.get("product_id")))
                if not q("SELECT 1 FROM products WHERE id=?", (pid,), one=True):
                    flash("Choose a product.", "err")
                    return redirect("/admin/unlimited")
                oid = q("INSERT INTO unl_offers(product_id,price,days,enabled,scope,created) VALUES(?,?,?,?,?,?)",
                        (pid, price, days, 1 if f.get("enabled") else 0, scope, int(time.time())), commit=True)
            else:
                q("UPDATE unl_offers SET price=?, days=?, enabled=?, scope=? WHERE id=?", (price, days, 1 if f.get("enabled") else 0, scope, oid), commit=True)
            q("DELETE FROM unl_scope WHERE offer_id=?", (oid,), commit=True)
            for i in set(ids):
                q("INSERT OR IGNORE INTO unl_scope(offer_id,reseller_id) VALUES(?,?)", (oid, i), commit=True)
            flash("Saved." + (" Not found (ignored): %s" % ", ".join(bad) if bad else ""), "ok" if not bad else "err")
        elif a == "toggle":
            q("UPDATE unl_offers SET enabled=1-enabled WHERE id=?", (oid,), commit=True)
            flash("Done.", "ok")
        elif a == "delete":
            q("DELETE FROM unl_offers WHERE id=?", (oid,), commit=True)
            q("DELETE FROM unl_scope WHERE offer_id=?", (oid,), commit=True)
            flash("Offer deleted. Passes already bought keep running until they end.", "ok")
        elif a == "revoke":
            q("DELETE FROM unl_access WHERE reseller_id=? AND product_id=?", (int(num(f.get("rid"))), int(num(f.get("pid")))), commit=True)
            flash("Pass removed.", "ok")
        return redirect("/admin/unlimited")
    now = int(time.time())
    prods = q("SELECT id, name FROM products ORDER BY (CASE WHEN pos>0 THEN pos ELSE id END), id")
    offers = []
    for o in q("SELECT o.*, p.name pname FROM unl_offers o JOIN products p ON p.id=o.product_id ORDER BY o.id DESC"):
        nm = q("SELECT r.username FROM unl_scope s JOIN resellers r ON r.id=s.reseller_id WHERE s.offer_id=? ORDER BY r.username", (o["id"],))
        offers.append(dict(o=o, names=", ".join(x[0] for x in nm)))
    live = [dict(rid=x["reseller_id"], pid=x["product_id"], user=x["username"], product=x["pname"], until=fmt(x["expires"]), paid=x["paid_total"])
            for x in q("SELECT a.*, r.username, p.name pname FROM unl_access a JOIN resellers r ON r.id=a.reseller_id "
                       "JOIN products p ON p.id=a.product_id WHERE a.expires>? ORDER BY a.expires DESC LIMIT 200", (now,))]
    sales = [dict(user=x["username"], product=x["pname"], amount=x["amount"], days=x["days"], via=x["via"], ts=fmt(x["ts"]))
             for x in q("SELECT s.*, r.username, p.name pname FROM unl_sales s JOIN resellers r ON r.id=s.reseller_id "
                        "JOIN products p ON p.id=s.product_id ORDER BY s.id DESC LIMIT 30")]
    return render_template("admin_unlimited.html", prods=prods, offers=offers, live=live, sales=sales, page="unlimited")


_UNL_CSS = "<style>.ucard{border:1px solid var(--bd);border-radius:14px;padding:14px;margin:12px 0}.ucard h3{margin:0 0 6px}.ufl{display:flex;gap:10px;flex-wrap:wrap;align-items:center}</style>"

TEMPLATES["unlimited.html"] = _UNL_CSS + r"""{% extends 'rbase.html' %}{% block c %}
<h2 style="margin-top:14px">{{ic('bolt',24)}} Unlimited Pass</h2>
<div class=mu>Pay once for a product and generate it <b>unlimited times for FREE</b> until the days end. Only that product is free; other products are charged as usual. After the pass ends the normal price is charged again.</div>
<div class=bal><small>YOUR WALLET</small><b>{{r.balance|cur}}</b></div>
{% for x in extra %}<div class=card><h3>{{x.product}} <span class="pill a">UNLIMITED ON</span></h3><div class=mu>Running until {{x.until}}</div></div>{% endfor %}
{% for x in rows %}<div class=card><h3>{{x.product}} {% if x.active %}<span class="pill a">UNLIMITED ON</span>{% endif %}</h3>
<div style="font-size:30px;font-weight:800">{{CURRENCY}}{{x.price|money}} <span class=mu style="font-size:15px">for {{x.days}} day{{'s' if x.days!=1}}</span></div>
{% if x.active %}<div class=mu style="margin:4px 0">Running until {{x.until}}. Buying again adds {{x.days}} more days after that.</div>{% endif %}
<form method=post action="/unlimited/buy" class=ufl style="margin-top:10px"><input type=hidden name=offer_id value="{{x.id}}">
<button name=method value=wallet class=g {{'disabled' if r.balance < x.price}}>{{ic('wallet',18)}} Pay from wallet</button>
{% if ready %}<button name=method value=qr>{{ic('qr',18)}} Pay by QR</button>{% endif %}</form>
{% if r.balance < x.price %}<div class=hint>Wallet balance is lower than the price. <a href="/wallet">Add balance</a> or pay by QR.</div>{% endif %}</div>
{% else %}{% if not extra %}<div class=card><div class=mu>No offer is available right now.</div></div>{% endif %}{% endfor %}
{% endblock %}"""

TEMPLATES["admin_unlimited.html"] = _UNL_CSS + r"""{% extends 'abase.html' %}{% block c %}<h2>{{ic('bolt',24)}} Unlimited Pass</h2>
<p class=mu>Make any product unlimited for a price and a number of days. A buyer pays by wallet or QR and then gets <b>only that product</b> free (no balance cut) until the days end. Turn an offer OFF to hide it; passes already bought keep running.</p>
<form class=card method=post><input type=hidden name=action value=create><h3>{{ic('plus',20)}} New offer</h3>
<div class=ufl><label>Product<br><select name=product_id>{% for p in prods %}<option value="{{p.id}}">{{p.name}}</option>{% endfor %}</select></label>
<label>Price ({{CURRENCY}})<br><input name=price type=number min=1 max=100000 step=1 required style="width:130px"></label>
<label>Days<br><input name=days type=number min=1 max=3650 step=1 required style="width:100px"></label></div>
<div class=ufl style="margin-top:10px"><label>Show to<br><select name=scope><option value=all>Everybody</option><option value=only>Only the accounts listed below</option><option value=except>Everybody EXCEPT the accounts listed below</option></select></label>
<label style="display:flex;gap:8px;align-items:center"><input type=checkbox name=enabled value=1 checked style="width:auto"> ON</label></div>
<p class=mu style="margin-top:10px">Usernames for the show/hide rule (comma or space separated, optional)</p><textarea name=names rows=2 style="width:100%" placeholder="user1, user2"></textarea>
<button class=g style="margin-top:10px">{{ic('save')}} Create offer</button></form>
{% for e in offers %}{% set o=e.o %}<form class=ucard method=post><input type=hidden name=offer_id value="{{o.id}}">
<h3>{{o.pname}} <span class="pill {{'a' if o.enabled else 'e'}}">{{'ON' if o.enabled else 'OFF (hidden)'}}</span></h3>
<div class=ufl><label>Price ({{CURRENCY}})<br><input name=price type=number min=1 max=100000 step=1 value="{{o.price|money}}" style="width:130px"></label>
<label>Days<br><input name=days type=number min=1 max=3650 step=1 value="{{o.days}}" style="width:100px"></label>
<label>Show to<br><select name=scope><option value=all {{'selected' if o.scope=='all'}}>Everybody</option><option value=only {{'selected' if o.scope=='only'}}>Only listed accounts</option><option value=except {{'selected' if o.scope=='except'}}>Everybody except listed</option></select></label>
<label style="display:flex;gap:8px;align-items:center"><input type=checkbox name=enabled value=1 {{'checked' if o.enabled}} style="width:auto"> ON</label></div>
<p class=mu style="margin-top:8px">Listed usernames</p><textarea name=names rows=2 style="width:100%">{{e.names}}</textarea>
<div class=ufl style="margin-top:10px"><button name=action value=save class=g>{{ic('save')}} Save</button>
<button name=action value=toggle class=o>{{'Hide (OFF)' if o.enabled else 'Show (ON)'}}</button>
<button name=action value=delete class=o onclick="return confirm('Delete this offer? Passes already bought keep running.')">Delete</button></div></form>
{% else %}<div class=card><div class=mu>No offers yet.</div></div>{% endfor %}
<div class="card tw"><h3>Running passes ({{live|length}})</h3><table><tr><th>Account</th><th>Product</th><th>Until</th><th>Paid</th><th></th></tr>
{% for x in live %}<tr><td><b>{{x.user}}</b></td><td>{{x.product}}</td><td>{{x.until}}</td><td>{{x.paid|cur}}</td>
<td><form method=post style="display:inline" onsubmit="return confirm('Remove this pass?')"><input type=hidden name=action value=revoke><input type=hidden name=rid value="{{x.rid}}"><input type=hidden name=pid value="{{x.pid}}"><button class=o style="padding:3px 10px">Remove</button></form></td></tr>
{% else %}<tr><td class=mu>None.</td></tr>{% endfor %}</table></div>
<div class="card tw"><h3>Latest sales</h3><table><tr><th>Account</th><th>Product</th><th>Paid</th><th>Days</th><th>Via</th><th>Time</th></tr>
{% for x in sales %}<tr><td>{{x.user}}</td><td>{{x.product}}</td><td>{{x.amount|cur}}</td><td>{{x.days}}</td><td>{{x.via|upper}}</td><td>{{x.ts}}</td></tr>
{% else %}<tr><td class=mu>None.</td></tr>{% endfor %}</table></div>{% endblock %}"""
# the <style> must sit INSIDE the block, so move it there
for _n in ("unlimited.html", "admin_unlimited.html"):
    _t = TEMPLATES[_n]
    _t = _t.replace(_UNL_CSS, "", 1).replace("{% block c %}", "{% block c %}" + _UNL_CSS, 1)
    TEMPLATES[_n] = _t

# menu links
_patch_tpl("rbase.html", """<a href="/wallet" class="{{'on' if page=='wallet'}}">{{ic('wallet')}} Add Balance</a>""",
           """<a href="/wallet" class="{{'on' if page=='wallet'}}">{{ic('wallet')}} Add Balance</a>
{% if unl_menu(r) %}<a href="/unlimited" class="{{'on' if page=='unlimited'}}">{{ic('bolt')}} Unlimited</a>{% endif %}""")
_patch_tpl("abase.html", """<a href="/admin/subs" class="{{'on' if page=='subs'}}">Sub-Resellers</a>""",
           """<a href="/admin/subs" class="{{'on' if page=='subs'}}">Sub-Resellers</a><a href="/admin/unlimited" class="{{'on' if page=='unlimited'}}">Unlimited</a>""")
# generate page: show UNLIMITED instead of the price for a running pass
_patch_tpl("generate.html", "x.name.toUpperCase()+' - '+CU+x.price", "x.name.toUpperCase()+' - '+(x.unl?'UNLIMITED (FREE)':CU+x.price)")
# payment page texts for a paid pass
_wp2 = TEMPLATES["wallet_pay.html"]
_wp2 = _wp2.replace("{{'Full Reseller Upgrade' if t.purpose=='upgrade' else 'Add wallet balance'}}",
                    "{{'Full Reseller Upgrade' if t.purpose=='upgrade' else 'Unlimited Pass' if t.purpose.startswith('unl:') else 'Add wallet balance'}}")
_wp2 = _wp2.replace("{{'/upgrade' if t.purpose=='upgrade' else '/wallet'}}", "{{'/upgrade' if t.purpose=='upgrade' else '/unlimited' if t.purpose.startswith('unl:') else '/wallet'}}")
_wp2 = _wp2.replace("{% if t.purpose=='upgrade' %} to become a reseller{% else %} to add it to your wallet{% endif %}",
                    "{% if t.purpose=='upgrade' %} to become a reseller{% elif t.purpose.startswith('unl:') %} to start your Unlimited Pass{% else %} to add it to your wallet{% endif %}")
_wp2 = _wp2.replace("{% if t.purpose=='upgrade' %}<h3 style=\"justify-content:center\">You are a Reseller now</h3>",
                    "{% if t.purpose.startswith('unl:') %}<h3 style=\"justify-content:center\">Unlimited Pass is ON</h3><div class=mu>Payment verified. That product is free for you until the days end.</div><a class=btn href=\"/generate\" style=\"margin-top:12px\">{{ic('bolt',18)}} Generate keys</a>{% elif t.purpose=='upgrade' %}<h3 style=\"justify-content:center\">You are a Reseller now</h3>")
TEMPLATES["wallet_pay.html"] = _wp2



# ---- upgrade: say that the money is added to the wallet; API & Docs menu only for resellers
_api = """<a href="/api-docs" class="{{'on' if page=='api'}}">{{ic('code')}} API &amp; Docs</a>"""
_patch_tpl("rbase.html", _api, "{% if r.role!='user' %}" + _api + "{% endif %}")
_patch_tpl("upgrade.html", "<div>&#10003; Reseller prices (cheaper than user prices)</div>",
           "<div>&#10003; <b>{{CURRENCY}}{{price}} is added to your wallet balance</b></div><div>&#10003; Reseller prices (cheaper than user prices)</div>")
TEMPLATES["wallet_pay.html"] = TEMPLATES["wallet_pay.html"].replace(
    "Payment verified. Reseller prices, API &amp; Docs and Bot Make are open.",
    "Payment verified. {{CURRENCY}}{{t.amount|money}} is added to your wallet. Reseller prices, API &amp; Docs and Bot Make are open.")

app.jinja_env.loader = DictLoader(TEMPLATES)


def _fb_target_text():
    c, th = fb_target()
    return ("%s (topic %s)" % (c, th) if th else c) if c else ""


@app.route("/admin/feedback", methods=["GET", "POST"])
@admin_required
def admin_feedback():
    keys = ("fb_on", "fb_chat", "fb_bot", "fb_btn", "fb_btn_emoji", "fb_text") + tuple("fb_e_" + a for a, _, _ in FB_SLOTS)
    if request.method == "POST":
        f = request.form
        for k in keys:
            if k in f:
                v = f[k].strip()
                if k == "fb_on" and v not in ("0", "1"):
                    continue
                if (k == "fb_btn_emoji" or k.startswith("fb_e_")) and v and not v.isdigit():
                    flash("Premium emoji ID must be digits only (%s)" % k, "err")
                    continue
                set_setting(k, v)
        if f.get("action") == "use" and f.get("chat"):
            _, th0 = fb_dest(get_setting("fb_chat", ""))
            set_setting("fb_chat", f.get("chat").strip() + (":" + th0 if th0 else ""))
            flash("Channel selected", "ok")
            return redirect("/admin/feedback")
        if f.get("action") == "test":
            ok, msg = fb_send("Sample User", "5012345679", "SAMPLE PRODUCT", "1 HOURS", "RE1234567890ABCD4X", test=True)
            flash(("Test post sent to the channel. " if ok else "Test failed: ") + msg, "ok" if ok else "err")
        else:
            flash("Saved", "ok")
        return redirect("/admin/feedback")
    v = {k: get_setting(k, "") for k in keys + ("fb_last",)}
    v["fb_text"] = fb_template()
    v["fb_btn"] = v["fb_btn"] or "Buy Your Keys"
    try:
        me = (bot.me_cached() or {}).get("username", "")
    except Exception:
        me = ""
    return render_template("admin_feedback.html", v=v, page="feedback", slots=FB_SLOTS, det=fb_detected(), me=me, target=_fb_target_text())


# ---- v19: BOT MAKE (resellers BUY a bot plan with the wallet and get their own RG bot + admin panel) -> botmake.py + rgbot/
import botmake  # noqa: E402


def _bm_notify_admin(text):
    if tg_admin():
        bot.send(tg_admin(), text, what="new reseller bot")


BM_OWNER_DEFAULT = "8440040652"        # Telegram ID that gets every bot alert + the hourly backup (changeable: Admin > Bots)


def _bm_owner_chat():
    return re.sub(r"\D", "", str(get_setting("bot_owner_chat") or "")) or BM_OWNER_DEFAULT


def _bm_notify_owner(text, buttons=None):
    """bot-maker alerts (new bot with login, renewals, expiry) -> bot owner chat (and the site admin chat when it is a different one)"""
    ids = []
    for c in (_bm_owner_chat(), re.sub(r"\D", "", str(tg_admin() or ""))):
        if c and c not in ids:
            ids.append(c)
    for c in ids:
        bot.send(c, text, buttons=buttons, what="reseller bot alert")


def _bm_send_doc_owner(name, raw, caption):
    """sends a file (hourly backup) to the bot owner chat through the site's Telegram bot. Returns (ok, message)."""
    tok = tg_token()
    if not tok:
        return False, "Telegram bot token is not set (Admin > Telegram)"
    import requests
    try:
        mime = "application/zip" if name.endswith(".zip") else "application/octet-stream"
        r = requests.post("https://api.telegram.org/bot%s/sendDocument" % tok,
                          data={"chat_id": _bm_owner_chat(), "caption": caption[:1000], "parse_mode": "HTML"},
                          files={"document": (name, raw, mime)}, timeout=(10, 120))
        j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code == 200 and j.get("ok"):
            return True, "sent"
        return False, "Telegram: %s" % (j.get("description") or r.status_code)
    except Exception as e:
        return False, str(e)[:100]


def _bm_notify_reseller(rid, text):
    """bot reminders for the reseller: only when the admin switched his Telegram alerts ON (same rule as purchase alerts)"""
    r = q("SELECT * FROM resellers WHERE id=?", (rid,), one=True)
    if r and alerts_on(r):
        bot.send(r["tg_chat"], text, what="bot plan reminder")


botmake.setup(app, data_dir=DATA_DIR, q=q, db=db, get_setting=get_setting, set_setting=set_setting, notify_reseller=_bm_notify_reseller,
              send_doc_owner=_bm_send_doc_owner, owner_chat=_bm_owner_chat,
              reseller_required=reseller_required, admin_required=admin_required,      # users AND resellers can buy a bot
              owner_admin=tg_admin, esc=esc, money_txt=money_txt, rl_blocked=rl_blocked, rl_hit=rl_hit,
              tz_offset=TZ_OFFSET, notify_admin=_bm_notify_owner)

try:
    load_admin_user()                                        # saved from Admin > Admin Login
except Exception as _e:
    print("[admin-user] %s" % _e)
import extras  # noqa: E402
extras.setup(app, q=q, get_setting=get_setting, set_setting=set_setting, admin_required=admin_required,
             api_enabled=api_enabled, status={"tahir": prov_status, "vsh": vsh_status, "lic": lic_status}, rates={"tahir": tahir_rate, "vsh": vsh_rate, "lic": lic_rate}, resync=lambda: auto_price_run(),
             send=lambda text: bool(tg_admin()) and bot.send(tg_admin(), text, what="low API balance"))

# ---- RESET SYSTEM (per-product reset API) -> resetsys.py
import resetsys  # noqa: E402
resetsys.setup(app, q=q, db=db, get_setting=get_setting, set_setting=set_setting,
               reseller_required=reseller_required, admin_required=admin_required, api_guard=api_guard,
               tz_offset=TZ_OFFSET)

# ---- PART 1: Price Control (% per product / per account + below-cost alert) and Admin Devices (login time, remove = logout)
import adminplus  # noqa: E402
adminplus.setup(app, q=q, db=db, get_setting=get_setting, set_setting=set_setting, admin_required=admin_required,
                user_price_of=user_price_of, price_for=price_for, esc=esc,
                tg_send=lambda text: (bot.send(tg_admin(), text, what="price alert") if tg_admin() else None))

TEMPLATES["abase.html"] = TEMPLATES["abase.html"].replace('<a href="/admin/vsh"',
    '<a href="/admin/pro" class="{{\'on\' if page==\'pro\'}}">Maintenance &amp; Pro</a><a href="/admin/vsh"', 1)

# ---- Premium AI Support for users and resellers -> aisupport.py + aiwidget.js
import aisupport  # noqa: E402
aisupport.setup(app, q=q, get_setting=get_setting, set_setting=set_setting, user_required=reseller_required, admin_required=admin_required,
                catalog=catalog, brand=brand_name, esc=esc, contact=support_link, templates=TEMPLATES,
                notify=lambda text: bool(tg_admin()) and bot.send(tg_admin(), text, what="AI support report"))
TEMPLATES["abase.html"] = TEMPLATES["abase.html"].replace('<a href="/admin/vsh"',
    '<a href="/admin/ai" class="{{\'on\' if page==\'ai\'}}">AI Support</a><a href="/admin/vsh"', 1)

# ---- PART 2: Premium ADMIN AI (talk to the AI, it does the admin work after your Confirm tap) -> adminai.py + adminaiwidget.js
import adminai  # noqa: E402
import aiextra  # noqa: E402
aiextra.init(app, globals())
import aimore  # noqa: E402
aimore.init(app, globals())
adminai.setup(app, q=q, db=db, get_setting=get_setting, set_setting=set_setting, admin_required=admin_required, esc=esc, brand=brand_name,
              num=num, plan_label=plan_label, next_prod_pos=next_prod_pos, auto_user_price=auto_user_price, user_price_of=user_price_of,
              price_for=price_for, new_api_key=new_api_key, notify_topup=notify_topup, money_txt=money_txt, hash_pw=generate_password_hash,
              admin_name=ADMIN_USER, adminplus=adminplus, credit_topup=credit_topup, run_backup=run_auto_backup, clean_name=clean_site_name, tz_offset=TZ_OFFSET)
TEMPLATES["abase.html"] = TEMPLATES["abase.html"].replace('<a href="/admin/vsh"',
    '<a href="/admin/ai-log" class="{{\'on\' if page==\'ailog\'}}">Admin AI</a><a href="/admin/vsh"', 1)

prousd.H["clear"] = _SET_CACHE.clear
prousd.setup(app, q=q, db_path=DB, admin_required=admin_required, reseller_only=reseller_only, templates=TEMPLATES)
import adminmenu
import protools  # noqa: E402
protools.init(app, TEMPLATES, q, get_setting, set_setting, admin_required, user_price_of)
_tg = """<a href="/admin/telegram" class="{{'on' if page=='telegram'}}">Telegram</a>"""
_patch_tpl("abase.html", _tg, _tg + """<a href="/admin/tools" class="{{'on' if page=='tools'}}">Pro &amp; Channel</a>""")
adminmenu.organize(TEMPLATES)          # last, so every link added above is included


_patch_tpl("admin_backup.html", "<div class=card><h3>Download Backup</h3>", """<div class=card><h3>GitHub Backup</h3>
<p class=mu>Every auto backup is also saved to your <b>private</b> GitHub repository.{% if gh_status %} Last: <b>{{gh_status}}</b>{% endif %}</p>
<form method=post action="/admin/backup/github"><input name=repo placeholder="username/repo" value="{{gh_repo}}" required>
<input type=password name=token placeholder="{{'Token saved (leave empty to keep)' if gh_on else 'GitHub token'}}" autocomplete=off>
<button class=btn>Save GitHub settings</button></form>
{% if gh_files %}<form method=post action="/admin/backup/restore" style="margin-top:12px" onsubmit="return confirm('This will REPLACE all current data with the backup. Continue?')">
<select name=gh_file>{% for n in gh_files %}<option>{{n}}</option>{% endfor %}</select> <button class=r>Restore from GitHub</button></form>{% endif %}</div>
<div class=card><h3>Download Backup</h3>""")

# ---- first start on an empty server: load the backup shipped in seed/ (runs once, never over existing data)
def load_seed_backup():
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seed", "seed_backup.json")
    mark = os.path.join(DATA_DIR, ".seed_done")
    if os.path.exists(mark) or not os.path.isfile(src):
        return
    c = sqlite3.connect(DB, timeout=20, isolation_level=None)
    c.row_factory = sqlite3.Row
    try:
        if c.execute("SELECT COUNT(*) FROM products").fetchone()[0] or c.execute("SELECT COUNT(*) FROM license_keys").fetchone()[0]:
            print("[seed] skipped: this server already has data", flush=True)
            return
        with open(src, encoding="utf-8") as fh:
            data = json.load(fh)
        c.execute("PRAGMA foreign_keys=OFF")
        c.execute("BEGIN IMMEDIATE")
        for t in BACKUP_TABLES:
            cols = [r[1] for r in c.execute("PRAGMA table_info(%s)" % t)]
            c.execute("DELETE FROM %s" % t)
            for row in data["tables"].get(t) or []:
                keys = [k for k in row if k in cols]
                if keys:
                    c.execute("INSERT INTO %s(%s) VALUES(%s)" % (t, ",".join(keys), ",".join("?" * len(keys))), [row[k] for k in keys])
        for k_, v_ in (("auto_backup", "1"), ("auto_backup_hours", "1"), ("auto_backup_last", "0")):
            c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)", (k_, v_))
        c.execute("COMMIT")
        with open(mark, "w") as fh:
            fh.write("ok")
        _SET_CACHE.clear()
        load_admin_user()
        idkeep.ensure(c)
        idkeep.snapshot(c)
        try:
            bot.refresh_map()
        except Exception:
            pass
        botmake.import_from_backup(data.get("bots"))
        print("[seed] backup loaded", flush=True)
    except Exception as e:
        if c.in_transaction:
            c.execute("ROLLBACK")
        print("[seed] failed: %s" % e, flush=True)
    finally:
        c.close()


load_seed_backup()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
