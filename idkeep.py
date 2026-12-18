"""Stable Product IDs and Plan IDs.

The panel remembers  product NAME -> product id  and  (product, plan name, days, hours) -> plan id.
When a product (or plan) is deleted and later added / imported again with the SAME name, it gets its OLD id back,
so every reseller bot / API connection that uses those ids keeps working. A brand new name always gets a brand new
id that was never used before (an id is never handed to a different product).  Works for every way of adding:
manual, import from provider, AI.  The memory is part of the backup file (table id_memory).

v2 (Tahir <-> VIP API switch): matching is now tolerant.
  * product: exact name first, then a "loose" name (no case / spaces / symbols, bracket text and the words
    vip / tahir / api / hub / seller removed), so "PUBG Mobile" == "Pubg-Mobile [VIP]".
  * plan: exact (name, days, hours) first, then the SAME product + SAME duration (days, hours) - the plan name written
    by Tahir and by VIP often differs ("1 Day" / "1 Days" / "Day 1"), the duration does not."""
import re

_SQL_P = re.compile(r"^\s*INSERT\s+INTO\s+products\s*\(([^)]*)\)\s*VALUES\s*\(([^)]*)\)\s*$", re.I | re.S)
_SQL_L = re.compile(r"^\s*INSERT\s+INTO\s+plans\s*\(([^)]*)\)\s*VALUES\s*\(([^)]*)\)\s*$", re.I | re.S)
_DEL = re.compile(r"^\s*DELETE\s+FROM\s+(products|plans)\b", re.I)


def norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


_DROP = re.compile(r"\[[^\]]*\]|\([^)]*\)")
_WORDS = re.compile(r"\b(vip|tahir|api|hub|seller|vsh|lic|license|key|keys|panel)\b")


def loose(s):
    """Very tolerant name: lower case, bracket text and provider words removed, only letters + digits kept."""
    t = _WORDS.sub(" ", _DROP.sub(" ", str(s or "").lower()))
    t = re.sub(r"[\W_]+", "", t, flags=re.U)
    return t or re.sub(r"[\W_]+", "", str(s or "").lower(), flags=re.U)


def _n(v):
    try:
        return str(int(float(v)))
    except (TypeError, ValueError):
        return "0"


def ensure(c):
    c.execute("CREATE TABLE IF NOT EXISTS id_memory(kind TEXT NOT NULL, k TEXT NOT NULL, id INTEGER NOT NULL, PRIMARY KEY(kind,k))")


def snapshot(c):
    """Remember every product / plan that exists right now (first name seen for an id wins)."""
    ensure(c)
    for p in c.execute("SELECT id, name FROM products").fetchall():
        c.execute("INSERT OR IGNORE INTO id_memory(kind,k,id) VALUES('p',?,?)", (norm(p[1]), p[0]))
    for l in c.execute("SELECT id, product_id, name, days, hours FROM plans").fetchall():
        c.execute("INSERT OR IGNORE INTO id_memory(kind,k,id) VALUES('l',?,?)",
                  ("%s|%s|%s|%s" % (l[1], norm(l[2]), _n(l[3]), _n(l[4])), l[0]))


def _free(c, table, i):
    return not c.execute("SELECT 1 FROM %s WHERE id=?" % table, (i,)).fetchone()


def _fresh(c, kind, table):
    top = max(c.execute("SELECT COALESCE(MAX(id),0) FROM %s" % table).fetchone()[0],
              c.execute("SELECT COALESCE(MAX(id),0) FROM id_memory WHERE kind=?", (kind,)).fetchone()[0])
    return top + 1                                      # never an id that was used before


def _pick_product(c, name):
    key = norm(name)
    row = c.execute("SELECT id FROM id_memory WHERE kind='p' AND k=?", (key,)).fetchone()
    if row and _free(c, "products", row[0]):
        return row[0]                                   # exact name: the old id is free -> take it back
    if not row:                                         # no exact name: same name after removing VIP / Tahir / symbols
        lk = loose(name)
        if lk:
            for r in c.execute("SELECT k, id FROM id_memory WHERE kind='p' ORDER BY id").fetchall():
                if loose(r[0]) == lk and _free(c, "products", r[1]):
                    return r[1]
    return _fresh(c, "p", "products")


def _pick_plan(c, key):
    row = c.execute("SELECT id FROM id_memory WHERE kind='l' AND k=?", (key,)).fetchone()
    if row and _free(c, "plans", row[0]):
        return row[0]
    if not row:                                         # same product + same duration, whatever the provider called it
        pid, name, days, hours = (key.split("|") + ["", "", "", ""])[:4]
        cand = []
        for r in c.execute("SELECT k, id FROM id_memory WHERE kind='l' AND k LIKE ? ORDER BY id", (pid + "|%",)).fetchall():
            parts = r[0].split("|")
            if len(parts) >= 4 and parts[-2] == days and parts[-1] == hours and _free(c, "plans", r[1]) \
                    and r[1] not in [x[1] for x in cand]:
                cand.append((parts[1], r[1]))
        if cand:
            lk = loose("|".join(key.split("|")[1:-2]))
            for nm, i in cand:                          # prefer a similar name, else the lowest free id
                if loose(nm) == lk:
                    return i
            return cand[0][1]
    return _fresh(c, "l", "plans")


def before(c, sql, args):
    """Called by q() on the same connection. Returns (sql, args), with an explicit id when it is an INSERT into products / plans."""
    if _DEL.match(sql):
        snapshot(c)                                     # remember everything before something is removed
        return sql, args
    m = _SQL_P.match(sql)
    kind = "p"
    if not m:
        m = _SQL_L.match(sql)
        kind = "l"
    if not m:
        return sql, args
    cols = [x.strip().lower() for x in m.group(1).split(",")]
    if "id" in cols or "name" not in cols or len(cols) != len(args):
        return sql, args
    ensure(c)
    if kind == "p":
        key = norm(args[cols.index("name")])
        nid = _pick_product(c, args[cols.index("name")])
        table = "products"
    else:
        if "product_id" not in cols:
            return sql, args
        g = lambda n: args[cols.index(n)] if n in cols else 0
        key = "%s|%s|%s|%s" % (_n(g("product_id")), norm(g("name")), _n(g("days")), _n(g("hours")))
        nid = _pick_plan(c, key)
        table = "plans"
    c.execute("INSERT OR IGNORE INTO id_memory(kind,k,id) VALUES(?,?,?)", (kind, key, nid))
    return "INSERT INTO %s(id,%s) VALUES(?,%s)" % (table, m.group(1), m.group(2)), (nid,) + tuple(args)


# ------------------------------------------------------------------ manual ID control (Admin > Products)
def _tables_with(c, col):
    out = []
    for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        t = r[0]
        if t == "id_memory":
            continue
        if any(x[1] == col for x in c.execute('PRAGMA table_info("%s")' % t).fetchall()):
            out.append(t)
    return out


def change_id(c, kind, old, new):
    """Give a product (kind 'p') or a plan (kind 'l') another id and move every table that points to it
    (plans, custom prices, stock, unlimited offers, sub-reseller rules ...). c = a FRESH connection with no open transaction.
    Raises ValueError with a readable message."""
    table, col, scope = ("products", "product_id", "product") if kind == "p" else ("plans", "plan_id", "plan")
    try:
        old, new = int(old), int(new)
    except (TypeError, ValueError):
        raise ValueError("ID must be a number")
    if new < 1 or new > 2000000000:
        raise ValueError("ID must be a number from 1 to 2000000000")
    if old == new:
        raise ValueError("That is already the ID")
    if not c.execute("SELECT 1 FROM %s WHERE id=?" % table, (old,)).fetchone():
        raise ValueError("Not found (maybe deleted already)")
    occ = c.execute("SELECT name FROM %s WHERE id=?" % table, (new,)).fetchone()
    if occ:
        raise ValueError("ID %d is already used by \"%s\". Change that one to a free number first." % (new, occ[0]))
    ensure(c)
    c.execute("PRAGMA foreign_keys=OFF")                # ids are parents of other tables: move them all in ONE step
    try:
        c.execute("BEGIN")
        c.execute("UPDATE %s SET id=? WHERE id=?" % table, (new, old))
        for t in _tables_with(c, col):
            c.execute('UPDATE "%s" SET %s=? WHERE %s=?' % (t, col, col), (new, old))
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sub_markup'").fetchone():
            c.execute("UPDATE sub_markup SET ref_id=? WHERE scope=? AND ref_id=?", (new, scope, old))
        # the memory must say the NEW id now
        if kind == "p":
            nm = c.execute("SELECT name FROM products WHERE id=?", (new,)).fetchone()[0]
            c.execute("DELETE FROM id_memory WHERE kind='p' AND (id IN (?,?) OR k=?)", (old, new, norm(nm)))
            c.execute("DELETE FROM id_memory WHERE kind='l' AND id IN (SELECT id FROM plans WHERE product_id=?)", (new,))
        else:
            pl = c.execute("SELECT product_id, name, days, hours FROM plans WHERE id=?", (new,)).fetchone()
            key = "%s|%s|%s|%s" % (pl[0], norm(pl[1]), _n(pl[2]), _n(pl[3]))
            c.execute("DELETE FROM id_memory WHERE kind='l' AND (id IN (?,?) OR k=?)", (old, new, key))
        snapshot(c)
        c.execute("COMMIT")
    except Exception:
        try:
            c.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        c.execute("PRAGMA foreign_keys=ON")


def remembered(c):
    """Old ids of products / plans that are NOT on the site any more: [{pid, name, alive, plans:[{name,days,hours,id}]}]"""
    ensure(c)
    live_p = {r[0]: r[1] for r in c.execute("SELECT id, name FROM products").fetchall()}
    live_l = {r[0] for r in c.execute("SELECT id FROM plans").fetchall()}
    mem_p = {}
    for r in c.execute("SELECT k, id FROM id_memory WHERE kind='p' ORDER BY rowid").fetchall():
        mem_p.setdefault(r[1], r[0])
    groups = {}

    def grp(pid):
        if pid not in groups:
            alive = pid in live_p
            groups[pid] = dict(pid=pid, alive=alive, name=live_p.get(pid) or mem_p.get(pid) or "Product", plans=[])
        return groups[pid]

    for pid in mem_p:
        if pid not in live_p:
            grp(pid)
    seen = set()
    for r in c.execute("SELECT k, id FROM id_memory WHERE kind='l' ORDER BY rowid").fetchall():
        if r[1] in live_l or r[1] in seen:
            continue
        parts = r[0].split("|")
        if len(parts) < 4:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        seen.add(r[1])
        grp(pid)["plans"].append(dict(name="|".join(parts[1:-2]), days=parts[-2], hours=parts[-1], id=r[1]))
    out = sorted(groups.values(), key=lambda g: g["pid"])
    for g in out:
        g["plans"].sort(key=lambda p: p["id"])
    return out
