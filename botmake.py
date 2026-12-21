"""
BOT MAKE v2  -  resellers BUY a bot plan (1 / 3 / 7 / 30 ... days) from their wallet and get their own copy of the RG shop bot.

How it works
  * The bot code lives in the folder  rgbot/  (next to app.py).  It is the RG bot with its OWN admin website (web panel).
  * Admin > Bots > "Bot plans": the admin adds plans (days + price).  Nothing is hard coded.
  * Reseller > Bot Make:  1) tap a plan  2) press CONFIRM -> the price is taken from the wallet at once
                          3) type: bot name, Telegram chat ID (admin), panel username, panel password
                          4) the bot starts and the link of its admin panel appears:  /b/<instance_id>/
  * Every bot is a separate Python process started from  rgbot/rgbot_run.py  with its own folder  data/bot_instances/<id>/
        data.db        the bot's OWN database (token, products, users ... nobody else's data is ever mixed in)
        .bot_env.json  bot name, chat id, panel user / password, port (never shown to other resellers)
        bot.log        output of the bot (Admin > Bots > Log)
  * The bot's panel listens on a private local port.  This file serves it to the world through the website itself:
        https://your-site/b/<instance_id>/...      (reverse proxy; links / redirects / cookies are rewritten)
    so only ONE public port is needed (Render / Railway).
  * The reseller pastes his @BotFather token inside the panel (menu: Bot Token).  Nothing else is needed.
  * A watchdog restarts crashed bots and starts all bots again after the website restarts.
"""
import os, re, json, time, shutil, signal, socket, sqlite3, secrets, subprocess, sys, threading, zipfile, io, tempfile
from pathlib import Path
import requests
from flask import request, redirect, render_template, flash, Response, abort, session, stream_with_context

HERE = Path(__file__).resolve().parent
CODE_DIR = HERE / "rgbot"                    # the bot code (rgbot_run.py + modules)
DEFAULT_MAX_BOTS = 5
PREFIX = "/b"                                # public path of every bot panel:  /b/<instance_id>/

H = {}                                       # helpers handed over by app.py
_locks = {}
_locks_guard = threading.Lock()
_procs = {}                                  # instance_id -> Popen (only for processes started by this worker)
_gave_up = set()                             # instance ids the watchdog stopped retrying (crash loop)
_restarts = {}                               # instance_id -> [timestamps of automatic restarts]
_http = requests.Session()
_http.mount("http://", requests.adapters.HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=0))


# ------------------------------------------------------------------ small helpers
def _valid_code_dir(d):
    """a folder is bot code when it has the start file (rgbot_run.py, or the old name main.py) + bot.py + db.py + web.py"""
    try:
        d = Path(d)
        if not (d / "bot.py").is_file() or not (d / "db.py").is_file() or not (d / "web.py").is_file():
            return None
        for n in ("rgbot_run.py", "main.py"):             # main.py = the old name of the same file
            p = d / n
            if p.is_file() and p.stat().st_size > 500:
                return p
    except OSError:
        pass
    return None


def uploaded_dir():
    """bot code uploaded from Admin > Bots (kept in the data folder, so GitHub does not need the folder rgbot)"""
    return Path(H["data_dir"]).resolve() / "bot_code"


def code_dir():
    """1) code uploaded in the admin panel  2) folder rgbot next to app.py  3) bot files placed directly next to app.py"""
    for d in (uploaded_dir(), CODE_DIR):
        if _valid_code_dir(d):
            return d
    if (HERE / "rgbot_run.py").is_file() and _valid_code_dir(HERE):
        return HERE
    return None


def code_source():
    d = code_dir()
    if d is None:
        return "missing"
    return "uploaded" if d == uploaded_dir() else "github"


def code_main():
    d = code_dir()
    return _valid_code_dir(d) if d else None


def own_code_dir(iid):
    """code uploaded for ONE bot only (kept next to its database, never touches the database)"""
    return inst_dir(iid) / "code"


def code_main_for(iid):
    return _valid_code_dir(own_code_dir(iid)) or code_main()


def _lock(iid):
    with _locks_guard:
        return _locks.setdefault(iid, threading.RLock())


def root():
    p = Path(H["data_dir"]) / "bot_instances"
    p.mkdir(parents=True, exist_ok=True)
    return p.resolve()


def inst_dir(iid):
    if not re.fullmatch(r"[0-9a-f]{16}", str(iid or "")):
        raise ValueError("bad instance id")
    return root() / iid


def _read_env(iid):
    try:
        return json.loads((inst_dir(iid) / ".bot_env.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_env(iid, data):
    p = inst_dir(iid) / ".bot_env.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def _clean(text, *secrets_):
    text = str(text or "")
    for s in secrets_:
        if s and len(s) >= 4:
            text = text.replace(s, "***")
    return re.sub(r"\d{6,14}:[A-Za-z0-9_-]{30,60}", "***TOKEN***", text)


def _tail(path, n=6000):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - n))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def _owner_id():
    return re.sub(r"\D", "", str(H["owner_admin"]() or ""))


def get_max():
    try:
        return max(1, int(H["get_setting"]("bot_max") or DEFAULT_MAX_BOTS))
    except (TypeError, ValueError):
        return DEFAULT_MAX_BOTS


def rows():
    return H["q"]("SELECT * FROM reseller_bots ORDER BY id DESC")


def rows_of(rid):
    return H["q"]("SELECT * FROM reseller_bots WHERE reseller_id=? AND ver>=2 ORDER BY id DESC", (rid,))


def row_by_iid(iid):
    return H["q"]("SELECT * FROM reseller_bots WHERE instance_id=?", (iid,), one=True)


def plans(active_only=True):
    return H["q"]("SELECT * FROM bot_plans %s ORDER BY days" % ("WHERE active=1" if active_only else ""))


def slots_of(rid):
    """paid but not yet turned into a bot"""
    return H["q"]("SELECT * FROM bot_orders WHERE reseller_id=? AND status='paid' ORDER BY id", (rid,))


def used_capacity():
    n = H["q"]("SELECT COUNT(*) c FROM reseller_bots WHERE ver>=2", one=True)["c"]
    s = H["q"]("SELECT COUNT(*) c FROM bot_orders WHERE status IN ('paid','creating')", one=True)["c"]
    return n + s


def is_expired(row):
    """plan time is over (expires_at 0 = old record without a date: never expires)"""
    try:
        ea = int(row["expires_at"] or 0)
    except (TypeError, ValueError, KeyError, IndexError):
        return False
    return ea > 0 and int(row["ver"] or 1) >= 2 and time.time() >= ea


def left_text(expires_at, now=None):
    now = int(now or time.time())
    d = int(expires_at or 0) - now
    if d <= 0:
        return "expired"
    days, rem = divmod(d, 86400)
    hours, rem = divmod(rem, 3600)
    mins = rem // 60
    if days:
        return "%dd %dh left" % (days, hours)
    if hours:
        return "%dh %dm left" % (hours, mins)
    return "%dm left" % max(1, mins)


def days_text(d):
    d = int(d or 0)
    return "%d Day%s" % (d, "" if d == 1 else "s")


def init_table():
    q = H["q"]
    q("""CREATE TABLE IF NOT EXISTS reseller_bots(
        id INTEGER PRIMARY KEY, instance_id TEXT UNIQUE NOT NULL,
        reseller_id INTEGER REFERENCES resellers(id) ON DELETE SET NULL, reseller_name TEXT,
        bot_name TEXT NOT NULL, bot_username TEXT, admin_id TEXT NOT NULL,
        token_hash TEXT NOT NULL DEFAULT '', token_tail TEXT, desired TEXT NOT NULL DEFAULT 'running',
        created INTEGER NOT NULL, updated INTEGER NOT NULL, note TEXT DEFAULT '')""", commit=True)
    cols = {r["name"] for r in q("PRAGMA table_info(reseller_bots)")}
    fresh_v2 = "ver" not in cols
    for name, ddl in (("ver", "INTEGER NOT NULL DEFAULT 1"),            # 1 = bot of the OLD bot-maker (not compatible), 2 = new
                      ("panel_user", "TEXT DEFAULT ''"), ("plan_days", "INTEGER DEFAULT 0"),
                      ("expires_at", "INTEGER DEFAULT 0"), ("order_id", "INTEGER DEFAULT 0"),
                      ("warned", "INTEGER NOT NULL DEFAULT 0")):        # warned: 0 nothing sent, 1 = "ends in 24h" sent, 2 = "expired" sent
        if name not in cols:
            q("ALTER TABLE reseller_bots ADD COLUMN %s %s" % (name, ddl), commit=True)
    if fresh_v2:                                                        # old-system bots must never be started by the new code
        q("UPDATE reseller_bots SET desired='stopped', note='old bot-maker bot - not used any more (delete it)' WHERE ver=1", commit=True)
    q("""CREATE TABLE IF NOT EXISTS bot_plans(
        id INTEGER PRIMARY KEY, days INTEGER UNIQUE NOT NULL, price REAL NOT NULL,
        active INTEGER NOT NULL DEFAULT 1, created INTEGER NOT NULL)""", commit=True)
    q("""CREATE TABLE IF NOT EXISTS bot_orders(
        id INTEGER PRIMARY KEY, reseller_id INTEGER, reseller_name TEXT, plan_days INTEGER NOT NULL, price REAL NOT NULL,
        status TEXT NOT NULL DEFAULT 'paid', instance_id TEXT DEFAULT '', kind TEXT NOT NULL DEFAULT 'new', created INTEGER NOT NULL)""",
      commit=True)


# ------------------------------------------------------------------ site address (needed for payment links inside the bot)
def site_base():
    v = (H["get_setting"]("bot_site_url") or "").strip().rstrip("/")
    if not v:
        v = (os.environ.get("SITE_URL") or os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
    if not v and os.environ.get("RAILWAY_PUBLIC_DOMAIN"):
        v = "https://" + os.environ["RAILWAY_PUBLIC_DOMAIN"].strip()
    if not v:
        v = (H["get_setting"]("bot_site_seen") or "").strip().rstrip("/")
    return v


def remember_site():
    """called on page views: remembers the address the site is opened with (https://xxx)"""
    try:
        cur = request.url_root.rstrip("/")
        if cur and H["get_setting"]("bot_site_seen") != cur and "127.0.0.1" not in cur and "localhost" not in cur:
            H["set_setting"]("bot_site_seen", cur)
    except Exception:
        pass


def panel_path(iid):
    return "%s/%s/" % (PREFIX, iid)


# ------------------------------------------------------------------ process control
def _pid_of(iid):
    p = _procs.get(iid)
    if p is not None and p.poll() is None:
        return p.pid
    try:
        pid = int((inst_dir(iid) / ".pid").read_text().strip())
    except Exception:
        return None
    try:
        os.kill(pid, 0)
    except OSError:
        return None
    try:                                           # make sure this pid really is OUR bot (pids get reused)
        cmd = Path("/proc/%d/cmdline" % pid).read_bytes().decode("utf-8", "ignore")
        if "rgbot_run.py" not in cmd and "main.py" not in cmd:
            return None
    except OSError:
        pass
    return pid


def is_alive(iid):
    return _pid_of(iid) is not None


def _port_open(port):
    s = socket.socket()
    s.settimeout(0.6)
    try:
        s.connect(("127.0.0.1", int(port)))
        return True
    except (OSError, ValueError, TypeError):
        return False
    finally:
        s.close()


def is_ready(iid):
    """the bot's panel answers on its local port"""
    return _port_open(_read_env(iid).get("port") or 0)


def state_of(row):
    if int(row["ver"] or 1) < 2:
        return "old"
    iid = row["instance_id"]
    if is_expired(row):
        return "expired"                          # PART 3: plan over -> never "running" (the watchdog stops it within 30 seconds)
    if is_alive(iid):
        return "running" if is_ready(iid) else "starting"
    if row["desired"] == "stopped":
        return "stopped"
    return "gaveup" if iid in _gave_up else "down"


def _free_port():
    for _ in range(60):
        port = 20000 + secrets.randbelow(40000)
        if str(port) == os.environ.get("PORT"):
            continue
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            s.close()
    return 18000 + secrets.randbelow(1000)


def _can_bind(port):
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", int(port)))
        return True
    except (OSError, ValueError, TypeError):
        return False
    finally:
        s.close()


def _child_env(iid, saved):
    keep = ("PATH", "HOME", "TMPDIR", "TMP", "TEMP", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "PYTHONPATH",
            "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE")
    env = {k: v for k, v in os.environ.items() if k in keep}      # nothing secret of the website is passed on
    d = inst_dir(iid)
    base = site_base()
    pub = (base + panel_path(iid)).rstrip("/") if base else ""
    env.update({
        "PORT": str(saved["port"]),
        "SHOP_NAME": saved.get("name") or "MY SHOP",                # PART 2: shop name typed by the reseller (used A to Z inside the bot)
        "ADMIN_ID": str(saved.get("admin_id") or "0"),             # Telegram chat ID typed by the reseller
        "ADMIN_USER": saved.get("panel_user") or "admin",           # panel login typed by the reseller
        "ADMIN_PASS": saved.get("panel_pass") or secrets.token_urlsafe(12),
        "SECRET_KEY": saved.get("secret") or secrets.token_hex(24),
        "DB_PATH": str(d / "data.db"),
        "PYTHONUNBUFFERED": "1",
    })
    if pub:
        env["PUBLIC_URL"] = pub                                     # payment pages / web-app buttons point to  https://site/b/<id>
        if pub.startswith("https://"):
            env["RENDER_EXTERNAL_URL"] = pub                        # secure cookies + the bot's own keep-alive ping
    return env


def _kill_orphans(d):
    """an old copy of this bot that lost its .pid file would keep answering on Telegram with the OLD code"""
    mark = ("DB_PATH=%s" % (d / "data.db")).encode()
    for p in Path("/proc").glob("[0-9]*"):
        try:
            if int(p.name) != os.getpid() and mark in (p / "environ").read_bytes().split(b"\0"):
                os.kill(int(p.name), signal.SIGKILL)
        except (OSError, ValueError):
            pass


def spawn(iid, wait=25):
    """Start the bot process. Returns (ok, message)."""
    with _lock(iid):
        if is_alive(iid):
            return True, "already running"
        r = row_by_iid(iid)
        if not r or int(r["ver"] or 1) < 2:
            return False, "this is a bot of the old system"
        if is_expired(r):
            return False, "the bot plan has expired - renew it first"
        d = inst_dir(iid)
        saved = _read_env(iid)
        if not saved.get("panel_user"):
            return False, "this bot has no saved settings"
        if not code_main_for(iid):
            return False, "bot code is missing - Admin > Bots > Bot code: upload the bot code zip"
        if not saved.get("port") or not _can_bind(saved["port"]):
            saved["port"] = _free_port()
            _write_env(iid, saved)
        _kill_orphans(d)
        for f in (".pid",):
            try:
                (d / f).unlink()
            except OSError:
                pass
        log_path = d / "bot.log"
        try:
            if log_path.exists() and log_path.stat().st_size > 2_000_000:
                log_path.write_text(_tail(log_path, 200_000), encoding="utf-8")
        except OSError:
            pass
        log = open(log_path, "a", encoding="utf-8")
        try:
            log.write("\n===== start %s =====\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
            log.flush()
            proc = subprocess.Popen([sys.executable, "-u", str(code_main_for(iid))], cwd=str(d), env=_child_env(iid, saved),
                                    stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        except Exception as e:
            log.close()
            return False, "could not start: %s" % e
        finally:
            try:
                log.close()
            except Exception:
                pass
        _procs[iid] = proc
        try:
            (d / ".pid").write_text(str(proc.pid))
        except OSError:
            pass
        deadline = time.time() + wait
        while time.time() < deadline:
            if proc.poll() is not None:
                _procs.pop(iid, None)
                return False, "the bot stopped while starting: " + _clean(_tail(log_path, 1500).strip()[-700:],
                                                                         saved.get("panel_pass"))
            if _port_open(saved["port"]):
                return True, "running"
            time.sleep(0.4)
        return True, "starting (still loading)"


def stop(iid, grace=8):
    with _lock(iid):
        pid = _pid_of(iid)
        if pid is None:
            _procs.pop(iid, None)
            return True
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        end = time.time() + grace
        p = _procs.get(iid)
        while time.time() < end:
            if p is not None:
                if p.poll() is not None:
                    break
            else:
                try:
                    os.kill(pid, 0)
                except OSError:
                    break
            time.sleep(0.2)
        else:
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
            if p is not None:
                try:
                    p.wait(3)
                except Exception:
                    pass
        _procs.pop(iid, None)
        try:
            (inst_dir(iid) / ".pid").unlink()
        except OSError:
            pass
        return True


def set_desired(iid, value, note=""):
    H["q"]("UPDATE reseller_bots SET desired=?, updated=?, note=? WHERE instance_id=?",
           (value, int(time.time()), note, iid), commit=True)


def delete_bot(iid):
    with _lock(iid):
        stop(iid)
        r = row_by_iid(iid)
        archive_code(own_code_dir(iid), "%s_%s" % (r["bot_name"] if r else "bot", iid))
        H["q"]("DELETE FROM reseller_bots WHERE instance_id=?", (iid,), commit=True)
        H["q"]("UPDATE bot_orders SET instance_id='' WHERE instance_id=? AND status='used'", (iid,), commit=True)
        try:
            shutil.rmtree(inst_dir(iid), ignore_errors=True)
        except Exception:
            pass
        _gave_up.discard(iid)
        _restarts.pop(iid, None)


# ------------------------------------------------------------------ expiry (PART 3)
REMIND_BEFORE = 86400                                   # "your bot ends in 24 hours" message


def _tell_reseller(r, text):
    try:
        if r["reseller_id"] and H.get("notify_reseller"):
            H["notify_reseller"](r["reseller_id"], text)
    except Exception:
        pass


def remind_lead(plan_days):
    """how long BEFORE the end the 'plan ends soon' message is sent, by the length of the plan:
    1 day plan -> 2 hours before | 2-3 days -> 12 hours | 4-7 days -> 1 day | longer (e.g. 30 days) -> 2 days"""
    try:
        d = int(plan_days or 0)
    except (TypeError, ValueError):
        d = 0
    if d <= 1:
        return 2 * 3600
    if d <= 3:
        return 12 * 3600
    if d <= 7:
        return 86400
    return 2 * 86400


def _expiry_check(r):
    iid = r["instance_id"]
    ea = int(r["expires_at"] or 0)
    if ea <= 0:
        return
    now = time.time()
    warned = int(r["warned"] or 0)
    if now >= ea:
        if is_alive(iid):
            stop(iid)                                   # auto-stop: the bot (and its panel) go offline, the data stays
            print("[botmake] plan expired -> stopped %s" % iid, flush=True)
        if warned < 2:
            H["q"]("UPDATE reseller_bots SET warned=2, note=? WHERE instance_id=?", ("plan expired - renew to start again", iid), commit=True)
            _tell_reseller(r, "<blockquote>\u23F0 <b>BOT PLAN EXPIRED</b></blockquote>\n\U0001F4DB Shop: <b>%s</b>\n"
                              "Your bot is stopped. Open <b>Bot Make</b> and press <b>Renew</b> - all your data is kept."
                              % H["esc"](r["bot_name"]))
            try:
                H["notify_admin"]("<blockquote>\u23F0 <b>BOT EXPIRED</b></blockquote>\n\U0001F464 Reseller: <b>%s</b>\n\U0001F4DB Shop: <b>%s</b>"
                                  % (H["esc"](r["reseller_name"] or "-"), H["esc"](r["bot_name"])))
            except Exception:
                pass
    elif ea - now <= remind_lead(r["plan_days"]) and warned < 1:
        H["q"]("UPDATE reseller_bots SET warned=1 WHERE instance_id=?", (iid,), commit=True)
        _tell_reseller(r, "<blockquote>\u23F3 <b>BOT ENDS SOON</b></blockquote>\n\U0001F4DB Shop: <b>%s</b>\n"
                          "Your bot plan ends soon (%s). Renew it in <b>Bot Make</b> so it does not stop - the days are added to the end date, "
                          "and if it already stopped it starts again at once with all your data."
                          % (H["esc"](r["bot_name"]), left_text(ea)))


def renew_plan(r, iid, plan_id):
    """Takes the plan price from the wallet and adds the plan's days to the bot (from today, or from the old end date when it is still running).
    Returns (ok, message)."""
    row = row_by_iid(iid)
    if not row or int(row["ver"] or 1) < 2 or row["reseller_id"] != r["id"]:
        return False, "This bot was not found."
    plan = H["q"]("SELECT * FROM bot_plans WHERE id=? AND active=1", (plan_id,), one=True)
    if not plan:
        return False, "This plan is not available any more."
    price = round(float(plan["price"]), 2)
    if price < 0:
        return False, "Bad price."
    with _lock(iid):
        c = H["db"]()
        try:
            c.execute("BEGIN IMMEDIATE")
            cur = c.execute("UPDATE resellers SET balance=ROUND(balance-?,2) WHERE id=? AND balance>=?", (price, r["id"], price))
            if cur.rowcount != 1:
                c.execute("ROLLBACK")
                return False, "Not enough balance. Add money to your wallet first."
            now = int(time.time())
            old_end = int(c.execute("SELECT expires_at FROM reseller_bots WHERE instance_id=?", (iid,)).fetchone()[0] or 0)
            new_end = max(now, old_end) + int(plan["days"]) * 86400
            c.execute("UPDATE reseller_bots SET expires_at=?, plan_days=?, warned=0, updated=?, note='' WHERE instance_id=?",
                      (new_end, int(plan["days"]), now, iid))
            c.execute("INSERT INTO bot_orders(reseller_id,reseller_name,plan_days,price,status,instance_id,kind,created) VALUES(?,?,?,?,?,?,?,?)",
                      (r["id"], r["username"], plan["days"], price, "used", iid, "renew", now))
            c.execute("COMMIT")
        except Exception as e:
            try:
                c.execute("ROLLBACK")
            except Exception:
                pass
            return False, "Could not renew: %s" % e
        finally:
            c.close()
        _gave_up.discard(iid)
        _restarts.pop(iid, None)
        row = row_by_iid(iid)
        msg = "Renewed: +%s for %s. New end date: %s." % (days_text(plan["days"]), H["money_txt"](price),
                                                       time.strftime("%d %b %Y %H:%M", time.gmtime(new_end + H["tz_offset"])))
        if row["desired"] == "running" and not is_alive(iid):
            ok, m = spawn(iid, wait=25)
            msg += " Bot started." if ok else " Bot could not start right now (%s) - it will be retried automatically." % m
    try:
        H["notify_admin"]("<blockquote>\U0001F501 <b>BOT RENEWED</b></blockquote>\n\U0001F464 Reseller: <b>%s</b>\n\U0001F4DB Shop: <b>%s</b>\n"
                          "\u23F1 Added: <b>%s</b>\n\U0001F4B0 Paid: <b>%s</b>" % (H["esc"](r["username"]), H["esc"](row["bot_name"]),
                                                                              days_text(plan["days"]), H["money_txt"](price)))
    except Exception:
        pass
    return True, msg


def extend_days(iid, days):
    """admin: gift / correct days (negative days are allowed down to 'now')"""
    row = row_by_iid(iid)
    if not row or int(row["ver"] or 1) < 2:
        return False, "Bot not found."
    now = int(time.time())
    new_end = max(now, int(row["expires_at"] or 0)) + int(days) * 86400
    H["q"]("UPDATE reseller_bots SET expires_at=?, warned=0, updated=?, note='' WHERE instance_id=?", (new_end, now, iid), commit=True)
    row = row_by_iid(iid)
    if not is_expired(row) and row["desired"] == "running" and not is_alive(iid):
        _gave_up.discard(iid)
        spawn(iid, wait=25)
    return True, "New end date: %s" % time.strftime("%d %b %Y %H:%M", time.gmtime(new_end + H["tz_offset"]))


# ------------------------------------------------------------------ hourly backup to the owner (Telegram)
BACKUP_EVERY = 3600


def send_backup_now():
    """Sends ONE zip with every bot (database + login registry, same file as 'Backup all bots') to the owner chat.
    Too big for Telegram (50 MB)? then one file per bot. Returns (ok, message)."""
    if not H.get("send_doc_owner"):
        return False, "not connected"
    bots = [r for r in rows() if int(r["ver"] or 1) >= 2]
    if not bots:
        return True, "no bots yet"
    stamp = time.strftime("%Y%m%d_%H%M", time.gmtime(time.time() + H["tz_offset"]))
    when = time.strftime("%d %b %Y, %I:%M %p", time.gmtime(time.time() + H["tz_offset"]))
    blob = backup_all_zip()
    if len(blob) <= 45 * 1024 * 1024:
        cap = "\U0001F4BE <b>BOTS BACKUP</b> (every hour)\n\U0001F552 %s\n\U0001F916 Bots: <b>%d</b>\n\U0001F4E6 %s KB\n" \
              "Restore: Admin &gt; Bots &gt; Restore. Contains passwords - keep private." % (when, len(bots), round(len(blob) / 1024, 1))
        return H["send_doc_owner"]("bots_backup_%s.zip" % stamp, blob, cap)
    bad = 0
    for r in bots:
        try:
            one = snapshot_db(r["instance_id"])
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("data.db", one)
            cap = "\U0001F4BE <b>%s</b> backup\n\U0001F552 %s\n\U0001F464 %s" % (H["esc"](r["bot_name"]), when, H["esc"](r["reseller_name"] or "-"))
            ok, _m = H["send_doc_owner"]("%s_%s.zip" % (re.sub(r"\W+", "_", r["bot_name"])[:24], stamp), buf.getvalue(), cap)
            bad += 0 if ok else 1
        except Exception:
            bad += 1
        time.sleep(1.2)
    return bad == 0, "sent per bot%s" % ((", %d failed" % bad) if bad else "")


def _backup_loop():
    time.sleep(90)
    while True:
        try:
            last = int(H["get_setting"]("bot_backup_last") or 0)
            if time.time() - last >= BACKUP_EVERY:
                ok, msg = send_backup_now()
                H["set_setting"]("bot_backup_last", str(int(time.time())))
                H["set_setting"]("bot_backup_status", ("OK - " if ok else "FAILED - ") + msg)
        except Exception as e:
            print("[botmake] hourly backup error: %s" % e, flush=True)
        time.sleep(60)


# ------------------------------------------------------------------ watchdog
def _watchdog():
    time.sleep(6)
    first = True
    while True:
        try:
            for r in rows():
                iid = r["instance_id"]
                if int(r["ver"] or 1) >= 2:
                    try:
                        _expiry_check(r)                      # PART 3: auto-stop when the plan is over + reminders
                    except Exception as e:
                        print("[botmake] expiry check %s: %s" % (iid, e), flush=True)
                if int(r["ver"] or 1) < 2 or r["desired"] != "running" or is_alive(iid) or iid in _gave_up or is_expired(r):
                    continue
                r2 = row_by_iid(iid)                      # the list above can be stale (admin pressed Stop/Delete meanwhile)
                if not r2 or r2["desired"] != "running":
                    continue
                now = time.time()
                hist = [t for t in _restarts.get(iid, []) if now - t < 600]
                if not first and len(hist) >= 4:
                    _gave_up.add(iid)
                    set_desired(iid, "running", "crashes again and again - see Log, then press Start")
                    continue
                if not first:
                    hist.append(now)
                    _restarts[iid] = hist
                ok, msg = spawn(iid, wait=25)
                print("[botmake] %s %s: %s" % ("boot-start" if first else "auto-restart", iid, msg), flush=True)
                time.sleep(2)                       # start bots one after the other (memory)
            first = False
        except Exception as e:
            print("[botmake] watchdog error: %s" % e, flush=True)
        time.sleep(30)


# ------------------------------------------------------------------ buy + create
NAME_BAD = re.compile(r"[<>\x00-\x1f]")
USER_OK = re.compile(r"^[A-Za-z0-9_.@-]{3,32}$")


def buy_plan(r, plan_id):
    """Takes the plan price from the wallet at once. Returns (ok, message, order_id)."""
    plan = H["q"]("SELECT * FROM bot_plans WHERE id=? AND active=1", (plan_id,), one=True)
    if not plan:
        return False, "This plan is not available any more.", 0
    if used_capacity() >= get_max():
        return False, "Bot limit reached. Please contact the admin.", 0
    price = round(float(plan["price"]), 2)
    if price < 0:
        return False, "Bad price.", 0
    c = H["db"]()
    try:
        c.execute("BEGIN IMMEDIATE")
        cur = c.execute("UPDATE resellers SET balance=ROUND(balance-?,2) WHERE id=? AND balance>=?", (price, r["id"], price))
        if cur.rowcount != 1:
            c.execute("ROLLBACK")
            return False, "Not enough balance. Add money to your wallet first.", 0
        oid = c.execute("INSERT INTO bot_orders(reseller_id,reseller_name,plan_days,price,status,kind,created) VALUES(?,?,?,?,?,?,?)",
                        (r["id"], r["username"], plan["days"], price, "paid", "new", int(time.time()))).lastrowid
        c.execute("COMMIT")
    except Exception as e:
        try:
            c.execute("ROLLBACK")
        except Exception:
            pass
        return False, "Could not complete the purchase: %s" % e, 0
    finally:
        c.close()
    try:
        H["notify_admin"]("<blockquote>\U0001F916 <b>BOT PLAN BOUGHT</b></blockquote>\n\U0001F464 Reseller: <b>%s</b>\n"
                          "⏱ Plan: <b>%s</b>\n\U0001F4B0 Paid: <b>%s</b>" % (H["esc"](r["username"]), days_text(plan["days"]),
                                                                          H["money_txt"](price)))
    except Exception:
        pass
    return True, "Paid %s for a %s bot. Now fill the form to create it." % (H["money_txt"](price), days_text(plan["days"])), oid


def owner_enter_url(iid, base=""):
    """one-tap entry to a bot panel for the website owner: signed with the bot's own secret, valid 10 minutes"""
    import hmac, hashlib
    sec = _read_env(iid).get("secret") or ""
    exp = str(int(time.time()) + 600)
    sig = hmac.new(sec.encode(), ("owner-enter|" + exp).encode(), hashlib.sha256).hexdigest()
    return "%s%s/owner-enter?t=%s.%s" % (base, panel_path(iid).rstrip("/"), exp, sig)


def _enter_button(iid):
    """Telegram link button: goes through the website (admin login needed there), which opens the bot panel"""
    base = site_base()
    return [[("\U0001F513 Open bot panel (auto login)", base + "/admin/bots/%s/enter" % iid)]] if base else None


def _owner_card_send(title, reseller, name, days, chat_id, puser, ppass, iid, expires_at):
    H["notify_admin"](_login_card(title, reseller, name, days, chat_id, puser, ppass, iid, expires_at), buttons=_enter_button(iid))


def _login_card(title, reseller, shop, days, chat_id, puser, ppass, iid, expires_at):
    """message for the owner: everything about the bot, including the admin panel login"""
    e = H["esc"]
    base = site_base()
    link = (base + panel_path(iid)) if base else panel_path(iid)
    return ("<blockquote>\U0001F916 <b>%s</b></blockquote>\n"
            "\U0001F464 Reseller: <b>%s</b>\n\U0001F4DB Shop name: <b>%s</b>\n\u23F1 Plan: <b>%s</b>\n"
            "\U0001F4C5 Valid until: <b>%s</b>\n\U0001F194 Admin chat ID: <code>%s</code>\n"
            "\U0001F517 Panel: %s\n\U0001F511 Username: <code>%s</code>\n\U0001F510 Password: <code>%s</code>"
            % (title, e(reseller or "-"), e(shop), days_text(days),
               time.strftime("%d %b %Y %H:%M", time.gmtime(int(expires_at) + H["tz_offset"])), e(chat_id), e(link), e(puser), e(ppass)))


def create_bot(r, order_id, name, chat_id, puser, ppass):
    """Returns (ok, message). The bot is built from a PAID slot; if anything fails the slot stays unused (money is not lost)."""
    name = re.sub(r"\s+", " ", (name or "").strip())
    chat_id = re.sub(r"\s", "", chat_id or "")
    puser = (puser or "").strip()
    ppass = ppass or ""
    if not (1 <= len(name) <= 40) or NAME_BAD.search(name):
        return False, "Shop name must be 1-40 characters (no < > symbols)."
    if not re.fullmatch(r"\d{5,15}", chat_id):
        return False, "Telegram chat ID must be a number (digits only)."
    if not USER_OK.match(puser):
        return False, "Panel username: 3-32 letters, numbers or _ . @ - (no spaces)."
    if not (6 <= len(ppass) <= 64) or re.search(r"[\x00-\x1f\s]", ppass):
        return False, "Panel password: 6-64 characters, no spaces."
    if not code_main():
        return False, "Bot code is missing on the server. Please tell the admin (Admin > Bots > Bot code)."
    o = H["q"]("SELECT * FROM bot_orders WHERE id=? AND reseller_id=?", (order_id, r["id"]), one=True)
    if not o or o["status"] != "paid":
        return False, "This purchase was already used or does not exist."
    # claim the slot (double click / two tabs cannot build two bots from one purchase)
    claimed = H["db"]()
    try:
        cur = claimed.execute("UPDATE bot_orders SET status='creating' WHERE id=? AND status='paid'", (order_id,))
        claimed.commit()
        if cur.rowcount != 1:
            return False, "This purchase is being used right now."
    finally:
        claimed.close()

    iid = secrets.token_hex(8)
    d = inst_dir(iid)
    try:
        d.mkdir(parents=True, exist_ok=False)
        _write_env(iid, {"name": name, "admin_id": chat_id, "panel_user": puser, "panel_pass": ppass,
                         "secret": secrets.token_hex(24), "port": _free_port()})
        now = int(time.time())
        H["q"]("INSERT INTO reseller_bots(instance_id,reseller_id,reseller_name,bot_name,bot_username,admin_id,token_hash,token_tail,"
               "desired,created,updated,ver,panel_user,plan_days,expires_at,order_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (iid, r["id"], r["username"], name, "", chat_id, "", "", "running", now, now, 2, puser,
                int(o["plan_days"]), now + int(o["plan_days"]) * 86400, order_id), commit=True)
    except Exception as e:
        shutil.rmtree(d, ignore_errors=True)
        H["q"]("UPDATE bot_orders SET status='paid' WHERE id=?", (order_id,), commit=True)
        return False, "Could not create the bot folder: %s" % e
    ok, msg = spawn(iid, wait=25)
    if not ok:
        delete_bot(iid)
        H["q"]("UPDATE bot_orders SET status='paid' WHERE id=?", (order_id,), commit=True)
        return False, "The bot could not start (your payment is safe - the purchase is still unused, press CREATE again). %s" % msg
    H["q"]("UPDATE bot_orders SET status='used', instance_id=? WHERE id=?", (iid, order_id), commit=True)
    try:
        _owner_card_send("NEW BOT CREATED", r["username"], name, o["plan_days"], chat_id, puser, ppass, iid, now + int(o["plan_days"]) * 86400)
    except Exception:
        pass
    return True, iid


def update_settings(r, iid, name, chat_id, puser, ppass):
    """PART 2: the reseller changes shop name / admin chat ID / panel login of his own bot. Empty password = keep the old one.
    The bot is restarted (if it is running) so the new values are applied at once. Returns (ok, message)."""
    row = row_by_iid(iid)
    if not row or int(row["ver"] or 1) < 2 or row["reseller_id"] != r["id"]:
        return False, "This bot was not found."
    name = re.sub(r"\s+", " ", (name or "").strip())
    chat_id = re.sub(r"\s", "", chat_id or "")
    puser = (puser or "").strip()
    ppass = ppass or ""
    if not (1 <= len(name) <= 40) or NAME_BAD.search(name):
        return False, "Shop name must be 1-40 characters (no < > symbols)."
    if not re.fullmatch(r"\d{5,15}", chat_id):
        return False, "Telegram chat ID must be a number (digits only)."
    if not USER_OK.match(puser):
        return False, "Panel username: 3-32 letters, numbers or _ . @ - (no spaces)."
    if ppass and (not (6 <= len(ppass) <= 64) or re.search(r"[\x00-\x1f\s]", ppass)):
        return False, "Panel password: 6-64 characters, no spaces (leave it empty to keep the old one)."
    with _lock(iid):
        saved = _read_env(iid)
        saved.update({"name": name, "admin_id": chat_id, "panel_user": puser})
        if ppass:
            saved["panel_pass"] = ppass
        _write_env(iid, saved)
        H["q"]("UPDATE reseller_bots SET bot_name=?, admin_id=?, panel_user=?, updated=? WHERE instance_id=?",
               (name, chat_id, puser, int(time.time()), iid), commit=True)
        if is_alive(iid):
            stop(iid)
            _gave_up.discard(iid)
            ok, msg = spawn(iid, wait=25)
            if not ok:
                return True, "Saved, but the bot did not restart by itself (%s). The watchdog will try again." % msg
    try:
        env2 = _read_env(iid)
        _owner_card_send("BOT SETTINGS CHANGED", r["username"], name, row["plan_days"], chat_id, puser,
                         env2.get("panel_pass", ""), iid, row["expires_at"])
    except Exception:
        pass
    return True, "Saved. Shop name, chat ID and panel login are updated inside your bot."


# ------------------------------------------------------------------ database tools
def _find_db_bytes(upload):
    data = upload.read()
    if not data:
        raise ValueError("The file is empty.")
    if data[:16] == b"SQLite format 3\x00":
        return data
    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = [i for i in zf.infolist() if not i.is_dir() and i.filename.lower().endswith((".db", ".sqlite", ".sqlite3"))
                     and ".." not in i.filename]
            if not names:
                raise ValueError("No database file (.db) inside this zip.")
            names.sort(key=lambda i: (0 if os.path.basename(i.filename).lower() == "data.db" else 1, -i.file_size))
            blob = zf.read(names[0])
            if blob[:16] != b"SQLite format 3\x00":
                raise ValueError("The .db inside the zip is not a SQLite database.")
            return blob
    raise ValueError("Upload the bot's database (.db) or a .zip that contains it.")


def replace_db(iid, upload):
    blob = _find_db_bytes(upload)
    with _lock(iid):
        d = inst_dir(iid)
        tmp = d / "incoming.db"
        tmp.write_bytes(blob)
        try:
            c = sqlite3.connect(str(tmp))
            try:
                if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("The database is damaged (integrity check failed).")
                n = c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
                if not n:
                    raise ValueError("The database has no tables.")
            finally:
                c.close()
        except sqlite3.Error as e:
            tmp.unlink(missing_ok=True)
            raise ValueError("Not a valid database: %s" % e)
        except ValueError:
            tmp.unlink(missing_ok=True)
            raise
        was = is_alive(iid)
        stop(iid)
        cur = d / "data.db"
        if cur.exists():
            shutil.copy2(cur, d / ("data.db.before-%s" % time.strftime("%Y%m%d-%H%M%S")))
            olds = sorted(d.glob("data.db.before-*"))
            for o in olds[:-3]:                                         # keep only the last 3 safety copies
                o.unlink(missing_ok=True)
        for suf in ("-wal", "-shm", "-journal"):
            Path(str(cur) + suf).unlink(missing_ok=True)
        os.replace(tmp, cur)
        r = row_by_iid(iid)
        if was or (r and r["desired"] == "running"):
            _gave_up.discard(iid)
            return spawn(iid, wait=25)
        return True, "Database replaced (bot is stopped)."


def snapshot_db(iid):
    """Consistent copy of the bot's database as bytes."""
    src = inst_dir(iid) / "data.db"
    if not src.exists():
        raise FileNotFoundError("no database yet")
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        a = sqlite3.connect(str(src), timeout=20)
        b = sqlite3.connect(tmp)
        try:
            a.backup(b)
        finally:
            b.close()
            a.close()
        return Path(tmp).read_bytes()
    finally:
        Path(tmp).unlink(missing_ok=True)


# ------------------------------------------------------------------ BOT CODE UPLOAD (Admin > Bots > "Bot code")
CODE_MAX_FILES = 600
CODE_MAX_BYTES = 60 * 1024 * 1024
_CODE_SKIP = re.compile(r"(^|/)(__pycache__|__MACOSX|\.git|\.DS_Store)(/|$)|\.pyc$|(^|/)\._")


def code_info():
    d = code_dir()
    info = dict(source=code_source(), path=str(d) if d else "", files=0, kb=0, when=0, main="")
    if d:
        try:
            fs = [f for f in d.iterdir() if f.is_file()] if d != HERE else [f for f in d.glob("*.py")]
            info["files"] = len([f for f in fs if f.suffix == ".py"])
            info["kb"] = round(sum(f.stat().st_size for f in fs) / 1024, 1)
            info["when"] = int(max(f.stat().st_mtime for f in fs)) if fs else 0
            info["main"] = code_main().name if code_main() else ""
        except OSError:
            pass
    return info


def install_code_zip(upload, final=None, prev=None):
    """Takes the zip uploaded by the admin, checks it, and makes it the bot code. Returns (ok, message).
    The zip may hold the files directly OR inside one folder (for example the whole folder rgbot, or the whole website zip)."""
    data = upload.read()
    if not data or not zipfile.is_zipfile(io.BytesIO(data)):
        return False, "This is not a .zip file."
    base = uploaded_dir().parent
    base.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="botcode_", dir=str(base)))
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
            if len(infos) > CODE_MAX_FILES or sum(i.file_size for i in infos) > CODE_MAX_BYTES:
                return False, "The zip is too big for bot code (more than %d files or %d MB)." % (CODE_MAX_FILES, CODE_MAX_BYTES // 1048576)
            names = []
            for i in infos:
                n = i.filename.replace("\\", "/").lstrip("/")
                if ".." in n.split("/") or _CODE_SKIP.search(n):
                    continue
                names.append((n, i))
            if not names:
                return False, "The zip is empty."
            ex = tmp / "x"
            for n, i in names:
                t = (ex / n).resolve()
                if ex.resolve() not in t.parents:
                    continue
                t.parent.mkdir(parents=True, exist_ok=True)
                t.write_bytes(zf.read(i))
        # find the folder that holds the bot (shallowest one that is valid)
        cands = sorted({p.parent for p in ex.rglob("*.py")}, key=lambda p: (len(p.relative_to(ex).parts), str(p)))
        found = next((c for c in cands if _valid_code_dir(c)), None)
        if not found:
            return False, ("Bot code not found inside the zip. It must contain rgbot_run.py (or main.py) together with "
                           "bot.py, db.py and web.py (directly, or inside one folder).")
        bad = []
        for f in sorted(found.rglob("*.py")):
            try:
                compile(f.read_bytes(), str(f.name), "exec")
            except SyntaxError as e:
                bad.append("%s line %s" % (f.name, e.lineno))
            except Exception as e:
                bad.append("%s (%s)" % (f.name, str(e)[:40]))
        if bad:
            return False, "The code has a syntax error, nothing was changed: " + ", ".join(bad[:4])
        # install: old code is kept as bot_code_prev (one step back), new code goes live
        final, prev = final or uploaded_dir(), prev or base / "bot_code_prev"
        final.parent.mkdir(parents=True, exist_ok=True)
        if prev.exists():
            shutil.rmtree(prev, ignore_errors=True)
        if final.exists():
            final.rename(prev)
        shutil.copytree(found, final)
        n = len(list(final.glob("*.py")))
        return True, "Bot code installed (%d python files, start file %s)." % (n, _valid_code_dir(final).name)
    except zipfile.BadZipFile:
        return False, "The zip is damaged."
    except Exception as e:
        return False, "Could not install: %s" % str(e)[:120]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _zip_dir(d):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(d.glob("*.py") if d == HERE else d.rglob("*")):
            n = f.relative_to(d).as_posix()
            if f.is_file() and not _CODE_SKIP.search(n) and not re.search(r"\.(db|sqlite3?|db-wal|db-shm|log)$", n):
                zf.write(f, n)
    return buf.getvalue()


def code_zip_bytes():
    d = code_dir()
    return _zip_dir(d) if d else b""


def archive_dir():
    return Path(H["data_dir"]).resolve() / "code_archive"


def archive_code(d, label):
    """a saved copy of the code. It stays even when the bot is deleted."""
    try:
        if d and _valid_code_dir(d):
            archive_dir().mkdir(parents=True, exist_ok=True)
            name = "%s__%s.zip" % (re.sub(r"[^A-Za-z0-9_-]+", "_", label)[:60], time.strftime("%Y%m%d_%H%M%S"))
            (archive_dir() / name).write_bytes(_zip_dir(d))
    except Exception as e:
        print("[botmake] code archive: %s" % e, flush=True)


def archive_list():
    try:
        return sorted((f.name for f in archive_dir().glob("*.zip")), key=lambda n: n[-19:], reverse=True)[:40]
    except OSError:
        return []


def update_bot_code(iid, upload):
    """new code for ONE bot: install, restart at once, go back to the old code if it cannot start"""
    r = row_by_iid(iid)
    final, prev = own_code_dir(iid), inst_dir(iid) / "code_prev"
    had_own = final.exists()
    ok, msg = install_code_zip(upload, final, prev)
    if not ok:
        return False, msg
    label = "%s_%s" % (r["bot_name"], iid)
    archive_code(final, label)
    if is_expired(r):
        return True, msg + " The plan has expired, so the new code starts after Renew."
    try:                                            # safety copy of the database before the new code touches it
        (inst_dir(iid) / "data.before_update.db").write_bytes(snapshot_db(iid))
    except Exception:
        pass
    stop(iid)
    _gave_up.discard(iid)
    _restarts.pop(iid, None)
    set_desired(iid, "running")
    ok, why = spawn(iid, wait=25)
    if ok:
        time.sleep(4)                               # some errors show up a moment after the start
        ok = is_alive(iid)
        why = why if ok else _clean(_tail(inst_dir(iid) / "bot.log", 700), _read_env(iid).get("panel_pass"))
    if ok:
        return True, "New code is RUNNING now. The database is the same as before."
    stop(iid)
    shutil.rmtree(final, ignore_errors=True)
    if had_own and prev.exists():
        prev.rename(final)
    spawn(iid, wait=25)
    return False, "The new code did not start, so the old code was started again. Error: " + why[-500:]


def restart_all_async():
    ids = [r["instance_id"] for r in rows() if r["desired"] == "running" and int(r["ver"] or 1) >= 2]

    def work():
        for iid in ids:
            try:
                stop(iid)
                _gave_up.discard(iid)
                spawn(iid, wait=25)
            except Exception as e:
                print("[botmake] restart-all %s: %s" % (iid, e), flush=True)
    threading.Thread(target=work, daemon=True).start()
    return len(ids)


def backup_all_zip():
    buf = io.BytesIO()
    reg = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for r in rows():
            if int(r["ver"] or 1) < 2:
                continue
            iid = r["instance_id"]
            env = _read_env(iid)
            reg.append(dict(instance_id=iid, reseller_name=r["reseller_name"], bot_name=r["bot_name"], admin_id=r["admin_id"],
                            desired=r["desired"], created=r["created"], panel_user=env.get("panel_user", ""),
                            panel_pass=env.get("panel_pass", ""), secret=env.get("secret", ""), plan_days=r["plan_days"],
                            expires_at=r["expires_at"], order_id=r["order_id"]))
            try:
                if _valid_code_dir(own_code_dir(iid)):
                    zf.writestr("%s/code.zip" % iid, _zip_dir(own_code_dir(iid)))
                zf.writestr("%s/data.db" % iid, snapshot_db(iid))
            except Exception:
                pass
        try:
            if code_source() == "uploaded":
                zf.writestr("botcode.zip", code_zip_bytes())       # uploaded bot code travels with the backup (disk wipe safe)
        except Exception:
            pass
        zf.writestr("registry.json", json.dumps(dict(app="reseller-bots", version=2, bots=reg), ensure_ascii=False))
    return buf.getvalue()


def restore_all_zip(upload):
    data = upload.read()
    if not zipfile.is_zipfile(io.BytesIO(data)):
        raise ValueError("This is not a bots backup (.zip).")
    done = skipped = 0
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        try:
            reg = json.loads(zf.read("registry.json").decode("utf-8"))
        except Exception:
            raise ValueError("registry.json is missing - this is not a bots backup.")
        if reg.get("app") != "reseller-bots" or int(reg.get("version") or 1) < 2:
            raise ValueError("This is not a bots backup of this panel version (old-system backups cannot be restored).")
        try:
            if "botcode.zip" in zf.namelist() and code_source() == "missing":
                install_code_zip(io.BytesIO(zf.read("botcode.zip")))      # bot code was uploaded in the panel before: bring it back
        except Exception:
            pass
        for b in reg.get("bots", []):
            iid = str(b.get("instance_id") or "")
            if not re.fullmatch(r"[0-9a-f]{16}", iid) or not b.get("panel_user"):
                skipped += 1
                continue
            if row_by_iid(iid):
                skipped += 1
                continue
            if "%s/code.zip" % iid in zf.namelist():
                install_code_zip(io.BytesIO(zf.read("%s/code.zip" % iid)), own_code_dir(iid), inst_dir(iid) / "code_prev")
            res = H["q"]("SELECT id, username FROM resellers WHERE username=?", (b.get("reseller_name"),), one=True)
            d = inst_dir(iid)
            d.mkdir(parents=True, exist_ok=True)
            member = "%s/data.db" % iid
            if member in zf.namelist():
                (d / "data.db").write_bytes(zf.read(member))
            _write_env(iid, {"name": b.get("bot_name") or "BOT", "admin_id": str(b.get("admin_id") or ""),
                             "panel_user": b.get("panel_user"), "panel_pass": b.get("panel_pass") or secrets.token_urlsafe(10),
                             "secret": b.get("secret") or secrets.token_hex(24), "port": _free_port()})
            now = int(time.time())
            H["q"]("INSERT INTO reseller_bots(instance_id,reseller_id,reseller_name,bot_name,bot_username,admin_id,token_hash,token_tail,"
                   "desired,created,updated,ver,panel_user,plan_days,expires_at,order_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (iid, res["id"] if res else None, b.get("reseller_name") or "", b.get("bot_name") or "BOT", "",
                    str(b.get("admin_id") or ""), "", "", "stopped" if b.get("desired") == "stopped" else "running",
                    int(b.get("created") or now), now, 2, b.get("panel_user"), int(b.get("plan_days") or 0),
                    int(b.get("expires_at") or 0), int(b.get("order_id") or 0)), commit=True)
            done += 1
    return done, skipped          # the watchdog starts the restored bots within ~30 seconds


# ------------------------------------------------------------------ bots INSIDE the site's own backup (Admin > Backup)
def export_for_backup():
    """Everything needed to bring every reseller bot back from the site's ONE backup file:
    the bot rows, each bot's login settings (.bot_env.json) and each bot's own database (data.db, compressed),
    the bot plans / orders, and the bot code if it was uploaded in the panel. Never raises."""
    import base64, zlib
    out = dict(version=1, bots=[], plans=[], orders=[], code="")
    try:
        for r in rows():
            if int(r["ver"] or 1) < 2:
                continue
            iid = r["instance_id"]
            item = dict(row={k: r[k] for k in r.keys() if k != "id"}, env=_read_env(iid), db="")
            try:
                item["db"] = base64.b64encode(zlib.compress(snapshot_db(iid), 6)).decode("ascii")
            except Exception:
                pass
            if _valid_code_dir(own_code_dir(iid)):
                item["code"] = base64.b64encode(_zip_dir(own_code_dir(iid))).decode("ascii")
            out["bots"].append(item)
        out["plans"] = [dict(x) for x in H["q"]("SELECT * FROM bot_plans")]
        out["orders"] = [dict(x) for x in H["q"]("SELECT * FROM bot_orders")]
        if code_source() == "uploaded":
            out["code"] = base64.b64encode(code_zip_bytes()).decode("ascii")
    except Exception as e:
        print("[botmake] backup export error: %s" % e, flush=True)
    return out


def import_from_backup(p):
    """Restore the bots that are inside a site backup. A bot that already exists on this server is NOT touched
    (its live data is never overwritten). Returns (restored, skipped). The watchdog starts them within ~30 seconds."""
    import base64, zlib
    if not isinstance(p, dict):
        return 0, 0
    q = H["q"]
    try:
        if p.get("code") and code_source() == "missing":
            install_code_zip(io.BytesIO(base64.b64decode(p["code"])))
    except Exception as e:
        print("[botmake] backup code restore: %s" % e, flush=True)
    for table, key in (("bot_plans", "plans"), ("bot_orders", "orders")):
        try:
            cols = {r["name"] for r in q("PRAGMA table_info(%s)" % table)}
            for row in p.get(key) or []:
                ks = [k for k in row if k in cols]
                if ks:
                    q("INSERT OR IGNORE INTO %s(%s) VALUES(%s)" % (table, ",".join(ks), ",".join("?" * len(ks))),
                      [row[k] for k in ks], commit=True)
        except Exception as e:
            print("[botmake] backup %s restore: %s" % (table, e), flush=True)
    cols = {r["name"] for r in q("PRAGMA table_info(reseller_bots)")}
    done = skipped = 0
    for item in p.get("bots") or []:
        try:
            row, env = dict(item.get("row") or {}), dict(item.get("env") or {})
            iid = str(row.get("instance_id") or "")
            if not re.fullmatch(r"[0-9a-f]{16}", iid) or not env.get("panel_user") or int(row.get("ver") or 2) < 2:
                skipped += 1
                continue
            if row_by_iid(iid):
                skipped += 1
                continue
            res = None
            if row.get("reseller_id"):
                res = q("SELECT id FROM resellers WHERE id=?", (row["reseller_id"],), one=True)
            if not res and row.get("reseller_name"):
                res = q("SELECT id FROM resellers WHERE username=?", (row["reseller_name"],), one=True)
            d = inst_dir(iid)
            d.mkdir(parents=True, exist_ok=True)
            if item.get("db") and not (d / "data.db").exists():
                (d / "data.db").write_bytes(zlib.decompress(base64.b64decode(item["db"])))
            if item.get("code"):
                install_code_zip(io.BytesIO(base64.b64decode(item["code"])), own_code_dir(iid), d / "code_prev")
            env["port"] = _free_port()
            _write_env(iid, env)
            row["reseller_id"] = res["id"] if res else None
            row["updated"] = int(time.time())
            ks = [k for k in row if k in cols and k != "id"]
            q("INSERT INTO reseller_bots(%s) VALUES(%s)" % (",".join(ks), ",".join("?" * len(ks))), [row[k] for k in ks], commit=True)
            done += 1
        except Exception as e:
            skipped += 1
            print("[botmake] backup bot restore: %s" % e, flush=True)
    return done, skipped


# ------------------------------------------------------------------ reverse proxy: /b/<id>/...  ->  127.0.0.1:<bot port>
_ATTR = re.compile(r"""(\s(?:href|src|action|formaction|poster|data-href|data-src|data-url)\s*=\s*)(["'])/(?!/)""", re.I)
_JS_CALL = re.compile(r"""\b(fetch|location\.replace|location\.assign|window\.open)\(\s*(["'`])/(?!/)""")
_JS_ASSIGN = re.compile(r"""((?<![\w.$])location(?:\.href)?\s*=\s*)(["'])/(?!/)""")
_JS_XHR = re.compile(r"""(\.open\(\s*["'][A-Za-z]+["']\s*,\s*)(["'])/(?!/)""")
_JS_VAR = re.compile(r"""\blocation\.(replace|assign)\(\s*([A-Za-z_$][\w$.]*)\s*\)""")
_JS_VAR2 = re.compile(r"""((?<![\w.$])location(?:\.href)?\s*=\s*)([A-Za-z_$][\w$.\[\]]*)(?=\s*[;}\n)])""")
_CSS_URL = re.compile(r"""url\(\s*(["']?)/(?!/)""")
_HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "content-encoding", "te", "trailer", "upgrade",
        "proxy-authenticate", "proxy-authorization", "set-cookie", "location", "server", "date"}


def _rewrite_html(text, p):
    text = _ATTR.sub(lambda m: m.group(1) + m.group(2) + p + "/", text)
    text = _JS_CALL.sub(lambda m: m.group(1) + "(" + m.group(2) + p + "/", text)
    text = _JS_ASSIGN.sub(lambda m: m.group(1) + m.group(2) + p + "/", text)
    text = _JS_XHR.sub(lambda m: m.group(1) + m.group(2) + p + "/", text)
    used_fx = False

    def _v1(m):
        nonlocal used_fx
        used_fx = True
        return "location.%s(__rgfx(%s))" % (m.group(1), m.group(2))

    def _v2(m):
        nonlocal used_fx
        used_fx = True
        return "%s__rgfx(%s)" % (m.group(1), m.group(2))
    text = _JS_VAR.sub(_v1, text)
    text = _JS_VAR2.sub(_v2, text)
    text = _CSS_URL.sub(lambda m: "url(" + m.group(1) + p + "/", text)
    if used_fx:
        shim = ("<script>window.__rgfx=function(u){return(typeof u==='string'&&u.charAt(0)==='/'&&u.charAt(1)!=='/'"
                "&&u.indexOf('%s/')!==0)?'%s'+u:u};</script>" % (p, p))
        if re.search(r"<head[^>]*>", text, re.I):
            text = re.sub(r"(<head[^>]*>)", lambda m: m.group(1) + shim, text, count=1, flags=re.I)
        else:
            text = shim + text
    return text


def _fix_cookie(c, p, secure):
    parts = [x.strip() for x in c.split(";")]
    if not parts or "=" not in parts[0]:
        return None
    name, val = parts[0].split("=", 1)
    out = ["bp_%s=%s" % (name.strip(), val)]
    has_path = False
    for a in parts[1:]:
        k = a.split("=", 1)[0].strip().lower()
        if k == "path":
            out.append("Path=%s/" % p)
            has_path = True
        elif k in ("domain", "secure"):
            continue
        elif a:
            out.append(a)
    if not has_path:
        out.append("Path=%s/" % p)
    if secure:
        out.append("Secure")
    return "; ".join(out)


def _cookie_in():
    raw = request.headers.get("Cookie", "")
    out = []
    for part in raw.split(";"):
        part = part.strip()
        if part.startswith("bp_") and "=" in part:
            out.append(part[3:])                       # the website's own cookies (no "bp_" prefix) are never handed to a bot
    return "; ".join(out)


def _page(title, msg, code=503, refresh=0):
    html = ("<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>%s</title>%s<style>body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;"
            "background:#0a0c12;color:#e9edf8;font-family:system-ui,sans-serif;padding:20px}.b{max-width:420px;text-align:center;"
            "background:#131826;border:1px solid #222b41;border-radius:18px;padding:28px}h1{font-size:20px;margin:0 0 10px}"
            "p{color:#8a94ae;line-height:1.5;margin:0}</style></head><body><div class=b><h1>%s</h1><p>%s</p></div></body></html>"
            % (title, ('<meta http-equiv=refresh content="%d">' % refresh) if refresh else "", title, msg))
    return Response(html, code, mimetype="text/html", headers={"Cache-Control": "no-store"}, direct_passthrough=True)


def proxy(iid, sub):
    if not re.fullmatch(r"[0-9a-f]{16}", iid):
        abort(404)
    row = row_by_iid(iid)
    if not row or int(row["ver"] or 1) < 2:
        return _page("Not found", "This bot panel does not exist.", 404)
    st = state_of(row)
    saved = _read_env(iid)
    port = saved.get("port")
    if st not in ("running", "starting") or not port:
        msg = {"stopped": "This bot is stopped.", "expired": "This bot plan has expired. Renew it from the reseller website.",
               "gaveup": "This bot keeps crashing. Please contact the admin."}.get(st, "This bot is restarting. Please wait a few seconds.")
        return _page("Bot is not running", msg, 503, 6 if st in ("down", "starting") else 0)
    p = "%s/%s" % (PREFIX, iid)
    url = "http://127.0.0.1:%d/%s" % (int(port), sub)
    if request.query_string:
        url += "?" + request.query_string.decode("latin-1")
    h = {"Host": request.host, "X-Forwarded-For": request.remote_addr or "", "X-Forwarded-Proto": request.scheme,
         "Accept-Encoding": "identity", "Connection": "close"}
    for k in ("Content-Type", "Accept", "Accept-Language", "User-Agent", "X-Requested-With", "Referer", "Origin", "Range",
              "If-None-Match", "If-Modified-Since", "Cache-Control"):
        v = request.headers.get(k)
        if v:
            h[k] = v
    ck = _cookie_in()
    if ck:
        h["Cookie"] = ck
    body = request.get_data() if request.method in ("POST", "PUT", "PATCH", "DELETE") else None
    try:
        r = _http.request(request.method, url, headers=h, data=body, allow_redirects=False, stream=True, timeout=(4, 120))
    except requests.RequestException:
        return _page("Bot panel is starting", "Please wait a few seconds - this page reloads by itself.", 503, 5)
    out = []
    for k, v in r.headers.items():
        if k.lower() not in _HOP:
            out.append((k, v))
    try:
        cookies = r.raw.headers.getlist("Set-Cookie")
    except Exception:
        cookies = [r.headers["Set-Cookie"]] if r.headers.get("Set-Cookie") else []
    for c in cookies:
        fc = _fix_cookie(c, p, request.is_secure)
        if fc:
            out.append(("Set-Cookie", fc))
    loc = r.headers.get("Location")
    if loc:
        if loc.startswith("/") and not loc.startswith("//"):
            loc = p + loc
        elif loc.startswith("http://127.0.0.1:%d/" % int(port)):
            loc = request.host_url.rstrip("/") + p + loc[len("http://127.0.0.1:%d" % int(port)):]
        out.append(("Location", loc))
    ct = (r.headers.get("Content-Type") or "").lower()
    if request.method != "HEAD" and ("text/html" in ct or "text/css" in ct):
        raw = r.content
        r.close()
        enc = "utf-8"
        m = re.search(r"charset=([\w-]+)", ct)
        if m:
            enc = m.group(1)
        try:
            text = raw.decode(enc, "replace")
        except LookupError:
            text = raw.decode("utf-8", "replace")
        data = _rewrite_html(text, p).encode(enc if enc.lower() not in ("", "none") else "utf-8", "replace")
        resp = Response(data, r.status_code, direct_passthrough=True)
        resp.headers["Content-Length"] = str(len(data))
    else:
        def gen():
            try:
                for chunk in r.iter_content(65536):
                    if chunk:
                        yield chunk
            finally:
                r.close()
        resp = Response(stream_with_context(gen()), r.status_code, direct_passthrough=True)
        if r.headers.get("Content-Length") and request.method != "HEAD":
            resp.headers["Content-Length"] = r.headers["Content-Length"]
    for k, v in out:
        if k.lower() == "set-cookie":
            resp.headers.add(k, v)
        else:
            resp.headers[k] = v
    return resp


# ------------------------------------------------------------------ routes
def setup(app, **helpers):
    H.update(helpers)
    init_table()
    reseller_required, admin_required = H["reseller_required"], H["admin_required"]
    threading.Thread(target=_watchdog, daemon=True, name="bot-watchdog").start()
    threading.Thread(target=_backup_loop, daemon=True, name="bot-backup").start()

    @app.template_filter("botstate")
    def _botstate(r):
        return state_of(r)

    @app.template_filter("leftxt")
    def _leftxt(ts):
        return left_text(ts)

    @app.template_filter("daystxt")
    def _daystxt(d):
        return days_text(d)

    # ---------------- panel proxy (public: every bot panel has its own login, payment pages must be reachable)
    methods = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]

    @app.route(PREFIX + "/<iid>", methods=["GET"])
    def bp_root_noslash(iid):
        return redirect("%s/%s/" % (PREFIX, iid))

    @app.route(PREFIX + "/<iid>/", defaults={"sub": ""}, methods=methods)
    @app.route(PREFIX + "/<iid>/<path:sub>", methods=methods)
    def bp_proxy(iid, sub):
        return proxy(iid, sub)

    # ---------------- reseller
    def _ctx_list(rid):
        bl = rows_of(rid)
        return bl, {b["instance_id"]: state_of(b) for b in bl}

    @app.route("/bot-make")
    @reseller_required
    def bot_make():
        remember_site()
        r = request.r
        bl, states = _ctx_list(r["id"])
        envs = {b["instance_id"]: _read_env(b["instance_id"]) for b in bl}
        return render_template("bot_make.html", r=r, bots=bl, states=states, envs=envs, slots=slots_of(r["id"]),
                               plans=plans(), page="botmake", now=int(time.time()),
                               full=(used_capacity() >= get_max()))

    @app.route("/bot-make/buy/<int:plan_id>", methods=["GET", "POST"])
    @reseller_required
    def bot_buy(plan_id):
        r = request.r
        plan = H["q"]("SELECT * FROM bot_plans WHERE id=? AND active=1", (plan_id,), one=True)
        if not plan:
            flash("This plan is not available.", "err")
            return redirect("/bot-make")
        key = "bm_n_%d" % plan_id
        if request.method == "POST":
            if not session.get(key) or not secrets.compare_digest(str(session.pop(key, "")), request.form.get("nonce", "")):
                flash("This page expired (or you pressed twice). Nothing was taken - open the plan again.", "err")
                return redirect("/bot-make")
            if H["rl_blocked"]("botbuy:%s" % r["id"], 12, 600):
                flash("Too many tries. Wait a few minutes.", "err")
                return redirect("/bot-make")
            H["rl_hit"]("botbuy:%s" % r["id"])
            ok, msg, oid = buy_plan(r, plan_id)
            flash(msg, "ok" if ok else "err")
            return redirect("/bot-make/new/%d" % oid if ok else "/bot-make")
        nonce = secrets.token_urlsafe(16)
        session[key] = nonce
        return render_template("bot_buy.html", r=r, plan=plan, nonce=nonce, page="botmake",
                               enough=(float(r["balance"]) + 1e-9 >= float(plan["price"])))

    @app.route("/bot-make/new/<int:oid>", methods=["GET", "POST"])
    @reseller_required
    def bot_new(oid):
        r = request.r
        o = H["q"]("SELECT * FROM bot_orders WHERE id=? AND reseller_id=?", (oid, r["id"]), one=True)
        if not o or o["status"] != "paid":
            flash("This purchase is already used or does not exist.", "err")
            return redirect("/bot-make")
        f = {}
        if request.method == "POST":
            f = request.form
            if H["rl_blocked"]("botnew:%s" % r["id"], 20, 600):
                flash("Too many tries. Wait a few minutes.", "err")
                return redirect("/bot-make")
            H["rl_hit"]("botnew:%s" % r["id"])
            ok, res = create_bot(r, oid, f.get("name"), f.get("chat_id"), f.get("panel_user"), f.get("panel_pass"))
            if ok:
                flash("Bot created! Your admin panel link is ready below.", "ok")
                return redirect("/bot-make#bot-%s" % res)
            flash(res, "err")
        return render_template("bot_new.html", r=r, o=o, f=f, page="botmake")

    @app.route("/bot-make/<iid>/<action>", methods=["POST"])
    @reseller_required
    def bot_power(iid, action):
        """PART 3: start / stop / restart of his own bot"""
        r = request.r
        if action not in ("start", "stop", "restart", "delete") or not re.fullmatch(r"[0-9a-f]{16}", iid):
            abort(404)
        row = row_by_iid(iid)
        if not row or int(row["ver"] or 1) < 2 or row["reseller_id"] != r["id"]:
            flash("This bot was not found.", "err")
            return redirect("/bot-make")
        if H["rl_blocked"]("botpow:%s" % r["id"], 30, 600):
            flash("Too many tries. Wait a few minutes.", "err")
            return redirect("/bot-make")
        H["rl_hit"]("botpow:%s" % r["id"])
        if action == "delete":
            delete_bot(iid)
            flash("Bot deleted with all its data.", "ok")
            return redirect("/bot-make")
        if action == "stop":
            set_desired(iid, "stopped")
            stop(iid)
            flash("Bot stopped. Your plan time keeps running while it is stopped.", "ok")
        else:
            if is_expired(row):
                flash("This bot plan has expired. Renew it first.", "err")
                return redirect("/bot-make#bot-%s" % iid)
            _gave_up.discard(iid)
            _restarts.pop(iid, None)
            if action == "restart":
                stop(iid)
            set_desired(iid, "running")
            ok, msg = spawn(iid, wait=25)
            flash("Bot is running." if ok else "Could not start: %s" % msg, "ok" if ok else "err")
        return redirect("/bot-make#bot-%s" % iid)

    @app.route("/bot-make/<iid>/renew/<int:plan_id>", methods=["GET", "POST"])
    @reseller_required
    def bot_renew(iid, plan_id):
        r = request.r
        if not re.fullmatch(r"[0-9a-f]{16}", iid):
            abort(404)
        row = row_by_iid(iid)
        plan = H["q"]("SELECT * FROM bot_plans WHERE id=? AND active=1", (plan_id,), one=True)
        if not row or int(row["ver"] or 1) < 2 or row["reseller_id"] != r["id"] or not plan:
            flash("This bot or plan is not available.", "err")
            return redirect("/bot-make")
        key = "bm_r_%s_%d" % (iid, plan_id)
        if request.method == "POST":
            if not session.get(key) or not secrets.compare_digest(str(session.pop(key, "")), request.form.get("nonce", "")):
                flash("This page expired (or you pressed twice). Nothing was taken - open the plan again.", "err")
                return redirect("/bot-make#bot-%s" % iid)
            if H["rl_blocked"]("botbuy:%s" % r["id"], 12, 600):
                flash("Too many tries. Wait a few minutes.", "err")
                return redirect("/bot-make")
            H["rl_hit"]("botbuy:%s" % r["id"])
            ok, msg = renew_plan(r, iid, plan_id)
            flash(msg, "ok" if ok else "err")
            return redirect("/bot-make#bot-%s" % iid)
        nonce = secrets.token_urlsafe(16)
        session[key] = nonce
        now = int(time.time())
        base = max(now, int(row["expires_at"] or 0))
        return render_template("bot_renew.html", r=r, b=row, plan=plan, nonce=nonce, page="botmake",
                               enough=(float(r["balance"]) + 1e-9 >= float(plan["price"])),
                               new_end=base + int(plan["days"]) * 86400)

    @app.route("/bot-make/<iid>/settings", methods=["POST"])
    @reseller_required
    def bot_settings(iid):
        r = request.r
        if not re.fullmatch(r"[0-9a-f]{16}", iid):
            abort(404)
        if H["rl_blocked"]("botset:%s" % r["id"], 20, 600):
            flash("Too many tries. Wait a few minutes.", "err")
            return redirect("/bot-make")
        H["rl_hit"]("botset:%s" % r["id"])
        f = request.form
        ok, msg = update_settings(r, iid, f.get("name"), f.get("chat_id"), f.get("panel_user"), f.get("panel_pass"))
        flash(msg, "ok" if ok else "err")
        return redirect("/bot-make#bot-%s" % iid)

    # ---------------- admin
    @app.route("/admin/bots", methods=["GET", "POST"])
    @admin_required
    def admin_bots():
        remember_site()
        if request.method == "POST":
            a = request.form.get("action")
            if a == "max":
                try:
                    n = max(1, min(200, int(request.form.get("max", ""))))
                    H["set_setting"]("bot_max", str(n))
                    flash("Bot limit saved: %d" % n, "ok")
                except ValueError:
                    flash("Enter a number.", "err")
            elif a == "owner":
                v = re.sub(r"\D", "", request.form.get("owner_chat") or "")
                if not re.fullmatch(r"\d{5,15}", v):
                    flash("Telegram ID must be a number.", "err")
                else:
                    H["set_setting"]("bot_owner_chat", v)
                    flash("Saved. Bot alerts + hourly backups now go to %s." % v, "ok")
            elif a == "backup_now":
                ok, msg = send_backup_now()
                H["set_setting"]("bot_backup_last", str(int(time.time())))
                H["set_setting"]("bot_backup_status", ("OK - " if ok else "FAILED - ") + msg)
                flash(("Backup sent to Telegram." if ok else "Backup not sent: %s" % msg), "ok" if ok else "err")
            elif a == "site":
                v = (request.form.get("site") or "").strip().rstrip("/")
                if v and not re.fullmatch(r"https?://[A-Za-z0-9.\-:]+(/[\w\-./]*)?", v):
                    flash("Write the address like https://your-site.com", "err")
                else:
                    H["set_setting"]("bot_site_url", v)
                    flash("Site address saved. Press 'Restart all bots' so the bots learn it.", "ok")
            return redirect("/admin/bots")
        rs = rows()
        return render_template("admin_bots.html", saved=archive_list(), own={r["instance_id"] for r in rs if _valid_code_dir(own_code_dir(r["instance_id"]))}, rows=rs, states={r["instance_id"]: state_of(r) for r in rs},
                               envs={r["instance_id"]: _read_env(r["instance_id"]) for r in rs if int(r["ver"] or 1) >= 2},
                               maxb=get_max(), owner=_owner_id(), page="bots", plans=plans(False), code_ok=bool(code_main()), code=code_info(),
                               owner_chat=(H["owner_chat"]() if H.get("owner_chat") else ""),
                               bk_last=int(H["get_setting"]("bot_backup_last") or 0), bk_status=(H["get_setting"]("bot_backup_status") or ""),
                               site=site_base(), site_set=(H["get_setting"]("bot_site_url") or ""), now=int(time.time()),
                               orders=H["q"]("SELECT * FROM bot_orders ORDER BY id DESC LIMIT 30"))

    @app.route("/admin/bots/plan/add", methods=["POST"])
    @admin_required
    def admin_plan_add():
        try:
            days = int(request.form.get("days", ""))
            price = round(float(request.form.get("price", "")), 2)
            if not (1 <= days <= 3650) or price < 0:
                raise ValueError
        except ValueError:
            flash("Days must be 1-3650 and price a number.", "err")
            return redirect("/admin/bots")
        if H["q"]("SELECT 1 FROM bot_plans WHERE days=?", (days,), one=True):
            flash("A %s plan already exists - edit its price below." % days_text(days), "err")
        else:
            H["q"]("INSERT INTO bot_plans(days,price,active,created) VALUES(?,?,1,?)", (days, price, int(time.time())), commit=True)
            flash("Plan added: %s - %s" % (days_text(days), H["money_txt"](price)), "ok")
        return redirect("/admin/bots")

    @app.route("/admin/bots/plan/<int:pid>/<action>", methods=["POST"])
    @admin_required
    def admin_plan_action(pid, action):
        pl = H["q"]("SELECT * FROM bot_plans WHERE id=?", (pid,), one=True)
        if not pl:
            abort(404)
        if action == "save":
            try:
                price = round(float(request.form.get("price", "")), 2)
                if price < 0:
                    raise ValueError
            except ValueError:
                flash("Price must be a number.", "err")
                return redirect("/admin/bots")
            H["q"]("UPDATE bot_plans SET price=?, active=? WHERE id=?", (price, 1 if request.form.get("active") else 0, pid), commit=True)
            flash("Saved: %s - %s" % (days_text(pl["days"]), H["money_txt"](price)), "ok")
        elif action == "delete":
            H["q"]("DELETE FROM bot_plans WHERE id=?", (pid,), commit=True)
            flash("Plan deleted: %s (bots already bought are not affected)" % days_text(pl["days"]), "ok")
        else:
            abort(404)
        return redirect("/admin/bots")

    @app.route("/admin/bots/restart-all", methods=["POST"])
    @admin_required
    def admin_bots_restart_all():
        n = restart_all_async()
        flash("Restarting %d bot(s) one by one with the current bot code." % n, "ok")
        return redirect("/admin/bots")

    @app.route("/admin/bots/code/upload", methods=["POST"])
    @admin_required
    def admin_code_upload():
        f = request.files.get("file")
        if not f or not f.filename:
            flash("Choose the bot code zip first.", "err")
            return redirect("/admin/bots")
        ok, msg = install_code_zip(f)
        if ok:
            archive_code(uploaded_dir(), "ALL_BOTS")
            _gave_up.clear()
            if request.form.get("restart"):
                n = restart_all_async()
                msg += " Restarting %d running bot(s) with the new code." % n if n else " No bot is running yet."
            else:
                msg += " Press 'Restart all bots' to use it in running bots."
        flash(msg, "ok" if ok else "err")
        return redirect("/admin/bots")

    @app.route("/admin/bots/code/remove", methods=["POST"])
    @admin_required
    def admin_code_remove():
        d = uploaded_dir()
        if d.exists():
            prev = d.parent / "bot_code_prev"
            shutil.rmtree(prev, ignore_errors=True)
            d.rename(prev)
            flash("Uploaded bot code removed (kept one step back). Now using: %s." % ("folder rgbot" if code_source() == "github" else "NOTHING - upload the bot code zip"), "ok")
        return redirect("/admin/bots")

    @app.route("/admin/bots/code/download")
    @admin_required
    def admin_code_download():
        raw = code_zip_bytes()
        if not raw:
            abort(404)
        return Response(raw, mimetype="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="bot_code.zip"', "Cache-Control": "no-store"})

    @app.route("/admin/bots/<iid>/code", methods=["POST"])
    @admin_required
    def admin_bot_code_upload(iid):
        f = request.files.get("file")
        if not row_by_iid(iid) or not re.fullmatch(r"[0-9a-f]{16}", iid):
            abort(404)
        if not f or not f.filename:
            flash("Choose the code zip first.", "err")
        else:
            ok, msg = update_bot_code(iid, f)
            flash(msg, "ok" if ok else "err")
        return redirect("/admin/bots")

    @app.route("/admin/bots/<iid>/code.download")
    @admin_required
    def admin_bot_code_download(iid):
        if not row_by_iid(iid):
            abort(404)
        main = code_main_for(iid)
        if not main:
            abort(404)
        return Response(_zip_dir(main.parent), mimetype="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="code_%s.zip"' % iid, "Cache-Control": "no-store"})

    @app.route("/admin/bots/code/saved/<name>")
    @admin_required
    def admin_code_saved(name):
        if name not in archive_list():
            abort(404)
        return Response((archive_dir() / name).read_bytes(), mimetype="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="%s"' % name, "Cache-Control": "no-store"})

    @app.route("/admin/bots/<iid>/enter")
    @admin_required
    def admin_bot_enter(iid):
        r = row_by_iid(iid)
        if not r or int(r["ver"] or 1) < 2:
            abort(404)
        if state_of(r) not in ("running", "starting"):
            flash("This bot is not running (%s). Start it first." % state_of(r), "err")
            return redirect("/admin/bots")
        resp = redirect(owner_enter_url(iid))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/admin/bots/<iid>/resend", methods=["POST"])
    @admin_required
    def admin_bot_resend(iid):
        r = row_by_iid(iid)
        if not r or int(r["ver"] or 1) < 2:
            abort(404)
        e = _read_env(iid)
        _owner_card_send("BOT LOGIN DETAILS", r["reseller_name"], r["bot_name"], r["plan_days"], r["admin_id"],
                         e.get("panel_user", ""), e.get("panel_pass", ""), iid, r["expires_at"])
        flash("Login card sent to your Telegram.", "ok")
        return redirect("/admin/bots#bot-%s" % iid)

    @app.route("/admin/bots/<iid>/<action>", methods=["POST"])
    @admin_required
    def admin_bot_action(iid, action):
        r = row_by_iid(iid)
        if not r:
            abort(404)
        label = "%s (%s)" % (r["bot_name"], r["reseller_name"] or "-")
        if action == "delete":
            delete_bot(iid)
            flash("Deleted: %s (its database is deleted too)" % label, "ok")
            return redirect("/admin/bots")
        if int(r["ver"] or 1) < 2:
            flash("This is a bot of the old system - only Delete works.", "err")
            return redirect("/admin/bots")
        if action == "stop":
            set_desired(iid, "stopped")
            stop(iid)
            flash("Stopped: %s" % label, "ok")
        elif action in ("start", "restart"):
            _gave_up.discard(iid)
            _restarts.pop(iid, None)
            if action == "restart":
                stop(iid)
            set_desired(iid, "running")
            ok, msg = spawn(iid, wait=25)
            flash(("Started: %s" % label) if ok else ("Could not start %s: %s" % (label, msg)), "ok" if ok else "err")
        elif action == "extend":
            try:
                n = int(request.form.get("days", ""))
                if not (1 <= n <= 3650):
                    raise ValueError
            except ValueError:
                flash("Days must be 1-3650.", "err")
                return redirect("/admin/bots")
            ok, msg = extend_days(iid, n)
            flash(("+%s for %s. %s" % (days_text(n), label, msg)) if ok else msg, "ok" if ok else "err")
        elif action == "db":
            f = request.files.get("file")
            if not f or not f.filename:
                flash("Choose a database file first.", "err")
            else:
                try:
                    ok, msg = replace_db(iid, f)
                    flash(("Database added to %s. Bot: %s" % (label, msg)) if ok else ("Database saved but bot did not start: %s" % msg),
                          "ok" if ok else "err")
                except ValueError as e:
                    flash(str(e), "err")
        else:
            abort(404)
        return redirect("/admin/bots")

    @app.route("/admin/bots/<iid>/log")
    @admin_required
    def admin_bot_log(iid):
        r = row_by_iid(iid)
        if not r:
            abort(404)
        env = _read_env(iid)
        txt = _clean(_tail(inst_dir(iid) / "bot.log", 8000), env.get("panel_pass")) or "(no log yet)"
        return Response(txt, mimetype="text/plain; charset=utf-8", headers={"Cache-Control": "no-store"})

    @app.route("/admin/bots/<iid>/db.download")
    @admin_required
    def admin_bot_db_download(iid):
        r = row_by_iid(iid)
        if not r:
            abort(404)
        try:
            blob = snapshot_db(iid)
        except Exception as e:
            flash("No database to download: %s" % e, "err")
            return redirect("/admin/bots")
        return Response(blob, mimetype="application/octet-stream",
                        headers={"Content-Disposition": 'attachment; filename="%s_data.db"' % re.sub(r"\W+", "_", r["bot_name"])[:30],
                                 "Cache-Control": "no-store"})

    @app.route("/admin/bots/backup")
    @admin_required
    def admin_bots_backup():
        name = "bots_backup_%s.zip" % time.strftime("%Y%m%d_%H%M", time.gmtime(time.time() + H["tz_offset"]))
        return Response(backup_all_zip(), mimetype="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="%s"' % name, "Cache-Control": "no-store"})

    @app.route("/admin/bots/restore", methods=["POST"])
    @admin_required
    def admin_bots_restore():
        f = request.files.get("file")
        if not f or not f.filename:
            flash("Choose the bots backup (.zip).", "err")
            return redirect("/admin/bots")
        try:
            done, skipped = restore_all_zip(f)
            flash("Restored %d bot(s)%s. They start within 30 seconds." % (done, (", %d skipped (already exist)" % skipped) if skipped else ""), "ok")
        except ValueError as e:
            flash(str(e), "err")
        return redirect("/admin/bots")
