"""Stable Product IDs and Plan IDs.

The panel remembers  product NAME -> product id  and  (product, plan name, days, hours) -> plan id.
When a product (or plan) is deleted and later added / imported again with the SAME name, it gets its OLD id back,
so every reseller bot / API connection that uses those ids keeps working. A brand new name always gets a brand new
id that was never used before (an id is never handed to a different product).  Works for every way of adding:
manual, import from provider, AI.  The memory is part of the backup file (table id_memory)."""
import re

_SQL_P = re.compile(r"^\s*INSERT\s+INTO\s+products\s*\(([^)]*)\)\s*VALUES\s*\(([^)]*)\)\s*$", re.I | re.S)
_SQL_L = re.compile(r"^\s*INSERT\s+INTO\s+plans\s*\(([^)]*)\)\s*VALUES\s*\(([^)]*)\)\s*$", re.I | re.S)
_DEL = re.compile(r"^\s*DELETE\s+FROM\s+(products|plans)\b", re.I)


def norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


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


def _pick(c, kind, table, key):
    row = c.execute("SELECT id FROM id_memory WHERE kind=? AND k=?", (kind, key)).fetchone()
    if row and not c.execute("SELECT 1 FROM %s WHERE id=?" % table, (row[0],)).fetchone():
        return row[0]                                   # the old id is free -> take it back
    top = max(c.execute("SELECT COALESCE(MAX(id),0) FROM %s" % table).fetchone()[0],
              c.execute("SELECT COALESCE(MAX(id),0) FROM id_memory WHERE kind=?", (kind,)).fetchone()[0])
    return top + 1                                      # never an id that was used before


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
        nid = _pick(c, "p", "products", key)
        table = "products"
    else:
        if "product_id" not in cols:
            return sql, args
        g = lambda n: args[cols.index(n)] if n in cols else 0
        key = "%s|%s|%s|%s" % (_n(g("product_id")), norm(g("name")), _n(g("days")), _n(g("hours")))
        nid = _pick(c, "l", "plans", key)
        table = "plans"
    c.execute("INSERT OR IGNORE INTO id_memory(kind,k,id) VALUES(?,?,?)", (kind, key, nid))
    return "INSERT INTO %s(id,%s) VALUES(?,%s)" % (table, m.group(1), m.group(2)), (nid,) + tuple(args)
