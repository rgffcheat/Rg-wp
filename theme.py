"""Admin panel look: colour modes, accent colour and premium line icons (replaces the plain emoji on the web panel only)."""
import json, re
from markupsafe import escape
import db

MODES = {  # key: (label, bg, side, card, card2, input, line, text, muted)
    "dark":     ("Dark",     "#0b0d12", "#0f1218", "#151922", "#1d222d", "#0d1017", "#272d3a", "#eef1f7", "#8d95a9"),
    "black":    ("Pure black", "#000000", "#060607", "#0e0e11", "#17171c", "#08080a", "#24242b", "#f4f4f6", "#8f8f9b"),
    "midnight": ("Midnight blue", "#070d1f", "#0a1228", "#101a36", "#182449", "#0a1127", "#26345e", "#eaf0ff", "#8f9dc4"),
    "premium":  ("Premium", "#0d0a14", "#120e1c", "#191426", "#221b33", "#100c19", "#382d52", "#f6f1ff", "#a59bbd"),
    "light":    ("White",    "#f4f5f8", "#ffffff", "#ffffff", "#eef0f5", "#ffffff", "#dfe3ec", "#171b26", "#5d6579"),
}
ACCENTS = {"Black": "#000000", "Orange": "#ff7a29", "Gold": "#e0a82e", "Green": "#19b879", "Blue": "#3b82f6",
           "Purple": "#8b5cf6", "Pink": "#ec4899", "Red": "#ef4444", "Cyan": "#06b6d4"}


def current():
    if not db.get("ui_bw_default"):          # one time only: every bot starts White + Black
        db.put("ui_mode", "light")
        db.put("ui_accent", "#000000")
        db.put("ui_bw_default", "1")
    mode = db.get("ui_mode") or "light"
    accent = db.get("ui_accent") or "#000000"
    if mode not in MODES:
        mode = "light"
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", accent):
        accent = "#000000"
    if mode != "light" and accent == "#000000":
        accent = "#ffffff"                   # black would be invisible on a dark theme
    return mode, accent


def save(mode, accent):
    if mode in MODES:
        db.put("ui_mode", mode)
    if re.fullmatch(r"#[0-9a-fA-F]{6}", accent or ""):
        db.put("ui_accent", accent.lower())


def ink(hex_):
    r, g, b = (int(hex_[i:i + 2], 16) for i in (1, 3, 5))
    return "#14100c" if (r * 299 + g * 587 + b * 114) / 1000 > 135 else "#ffffff"


def mix(a, b, p):
    """p (0..1) of colour a on top of colour b"""
    return "#" + "".join("%02x" % round(int(a[i:i + 2], 16) * p + int(b[i:i + 2], 16) * (1 - p)) for i in (1, 3, 5))


def rgb(h):
    return ",".join(str(int(h[i:i + 2], 16)) for i in (1, 3, 5))


def palette():
    mode, ac = current()
    light = mode == "light"
    tint = (.09, .06, .025, .11, .015, .20, 0, 0) if light else (.07, .09, .09, .14, .06, .24, .03, .10)
    keys = ("bg", "side", "card", "card2", "field", "line", "tx", "mu")
    p = {k: mix(ac, base, w) for k, base, w in zip(keys, MODES[mode][1:], tint)}
    p.update(ac=ac, ac2=mix("#ffffff", ac, .22), ink=ink(ac), link=mix("#000000", ac, .34) if light else mix("#ffffff", ac, .30))
    return mode, p


def css():
    mode, p = palette()
    light = mode == "light"
    extra = ("color-scheme:light;--ok:#0f8a5a;--no:#d03333;--wt:#a86a00" if light else
             "color-scheme:dark;--ok:#3ddc97;--no:#ff6b6b;--wt:#ffc247")
    a = rgb(p["ac"])
    out = ":root{%s;--acr:%s;%s}" % (";".join("--%s:%s" % kv for kv in p.items()), a, extra)
    if light:
        out += (".card{box-shadow:0 1px 2px #1018280a,0 10px 28px -18px #10182833}"
                ".toast{background:#e9fbf2;color:#0b4d30}.toast.bad{background:#fdecec;color:#7d1d1d}"
                ".side .out a.nl{color:#c62f2f}body.nav .side{box-shadow:0 0 60px #0004}")
    if mode == "premium":
        out += ("body{background-image:radial-gradient(900px 500px at 90%% -10%%,rgba(%s,.24),transparent 70%%),"
                "radial-gradient(700px 500px at 10%% 110%%,#6d3bd14d,transparent 70%%)}"
                ".card{background:linear-gradient(155deg,%s,%s);border-color:rgba(%s,.34)}" % (a, p["card2"], p["card"], a))
    return out


def extra_page_css(kind):
    """colours for the small stand-alone pages (payment, login approval, Telegram login)"""
    _, p = palette()
    out = "body{background:%(bg)s;color:%(tx)s}a{color:%(link)s}small{color:%(mu)s}.s{border-top-color:%(ac)s}" % p
    if kind == "pay":
        out += (".card{background:%(card)s;border-color:%(line)s}.btn{background:%(ac)s;color:%(ink)s}"
                ".row{border-color:%(line)s}.row span:first-child,.sub,.tm,.mu{color:%(mu)s}" % p)
    return "<style>%s</style>" % out


# ---------------- icons (24px line icons) ----------------
I = {
    "home": '<rect x="3" y="3" width="7" height="9" rx="2"/><rect x="14" y="3" width="7" height="5" rx="2"/><rect x="14" y="12" width="7" height="9" rx="2"/><rect x="3" y="16" width="7" height="5" rx="2"/>',
    "bag": '<path d="M5 8h14l-1 13H6z"/><path d="M9 10V6a3 3 0 016 0v4"/>',
    "folder": '<path d="M3 7a2 2 0 012-2h4l2 3h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z"/>',
    "plug": '<path d="M9 3v5M15 3v5M6 8h12v3a6 6 0 01-12 0zM12 17v4"/>',
    "ticket": '<path d="M3 7h18v3a2 2 0 000 4v3H3v-3a2 2 0 000-4z"/><path d="M14 7v10" stroke-dasharray="2 3"/>',
    "receipt": '<path d="M5 3h14v18l-3-2-2 2-2-2-2 2-2-2-3 2zM9 8h6M9 12h6"/>',
    "card": '<rect x="2" y="5" width="20" height="14" rx="3"/><path d="M2 10h20M6 15h4"/>',
    "wallet": '<path d="M4 7h15a1 1 0 011 1v11a1 1 0 01-1 1H5a2 2 0 01-2-2V6a2 2 0 012-2h12v3M16 14h.01"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
    "users": '<circle cx="9" cy="8" r="4"/><path d="M2 21a7 7 0 0114 0M16 4a4 4 0 010 8M18 14a6 6 0 014 7"/>',
    "user": '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0116 0"/>',
    "key": '<circle cx="8" cy="15" r="5"/><path d="M12 11l9-8M17 7l3 3"/>',
    "send": '<path d="M22 2L11 13M22 2l-7 20-4-9-9-4z"/>',
    "settings": '<path d="M4 6h10M18 6h2M4 12h2M10 12h10M4 18h12"/><circle cx="16" cy="6" r="2"/><circle cx="8" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
    "spark": '<path d="M12 3l2.5 6.5L21 12l-6.500 2.5L12 21l-2.500-6.500L3 12l6.500-2.500z"/>',
    "shield": '<path d="M12 3l8 3v6c0 5-3.500 8-8 9-4.500-1-8-4-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
    "bot": '<rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 4v4M9 13v1M15 13v1"/>',
    "save": '<path d="M5 3h12l4 4v14H3V5a2 2 0 012-2zM7 21v-7h10v7M8 3v5h7"/>',
    "out": '<path d="M9 21H5a2 2 0 01-2-2V5a2 2 0 012-2h4M16 17l5-5-5-5M21 12H9"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "check": '<circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/>',
    "x": '<path d="M6 6l12 12M18 6L6 18"/>',
    "trash": '<path d="M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14"/>',
    "refresh": '<path d="M20 11a8 8 0 00-14-4L4 9M4 4v5h5M4 13a8 8 0 0014 4l2-2M20 20v-5h-5"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 3"/>',
    "lock": '<rect x="4" y="11" width="16" height="10" rx="3"/><path d="M8 11V7a4 4 0 018 0v4"/>',
    "chart": '<path d="M3 17l6-6 4 4 8-8M15 7h6v6"/>',
    "bolt": '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
    "link": '<path d="M10 14a5 5 0 007 0l3-3a5 5 0 00-7-7l-1 1M14 10a5 5 0 00-7 0l-3 3a5 5 0 007 7l1-1"/>',
    "tool": '<path d="M14 7a5 5 0 016-4l-3 3 1 3 3 1 1-3a5 5 0 01-7 6l-8 8-3-3 8-8z"/>',
    "box": '<path d="M12 3l9 5v9l-9 5-9-5V8zM3 8l9 5 9-5M12 13v9"/>',
    "tag": '<path d="M3 3h8l10 10-8 8L3 11zM8 8h.01"/>',
    "bell": '<path d="M6 16V10a6 6 0 0112 0v6l2 2H4zM10 21h4"/>',
    "alert": '<path d="M12 3L2 20h20zM12 10v4M12 17h.01"/>',
    "game": '<rect x="2" y="7" width="20" height="11" rx="5"/><path d="M7 11v3M5.500 12.500h3M16 11h.01M18 14h.01"/>',
    "palette": '<path d="M12 3a9 9 0 100 18c2 0 2-1 1.500-2s0-3 2-3H18a3 3 0 003-3c0-5-4-10-9-10z"/><path d="M7.500 11h.01M10 7.500h.01M15 7.500h.01"/>',
    "phone": '<rect x="6" y="2" width="12" height="20" rx="3"/><path d="M11 18h2"/>',
    "globe": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c4 4 4 14 0 18-4-4-4-14 0-18"/>',
    "minus": '<path d="M5 12h14"/>',
    "menu": '<path d="M4 7h16M4 12h16M4 17h16"/>',
}
EMOJI = {"📊": "home", "🛍": "bag", "🗂": "folder", "🔌": "plug", "🎟": "ticket", "🧾": "receipt", "💳": "card", "💰": "wallet",
         "👛": "wallet", "💲": "tag", "💹": "chart", "📈": "chart", "🔎": "search", "🔍": "search", "👥": "users", "👤": "user",
         "🆕": "user", "🔑": "key", "📣": "send", "🚀": "send", "📤": "send", "⚙": "settings", "✨": "spark", "🌟": "spark", "⭐": "spark",
         "🛡": "shield", "🤖": "bot", "💾": "save", "🚪": "out", "➕": "plus", "✅": "check", "❌": "x", "🚫": "x", "🗑": "trash",
         "🔄": "refresh", "♻": "refresh", "⏳": "clock", "🕒": "clock", "🔒": "lock", "🔐": "lock", "🔓": "lock", "⚡": "bolt",
         "🔗": "link", "🛠": "tool", "📦": "box", "🔔": "bell", "⚠": "alert", "🎮": "game", "🎨": "palette", "☰": "menu",
         "📱": "phone", "📲": "phone", "📨": "send", "📡": "send", "🛒": "bag", "🏪": "bag", "🤝": "users", "🪪": "user", "🆔": "user", "👑": "user", "💎": "spark", "🔥": "spark", "🎯": "spark", "🎁": "spark", "🏷": "tag", "🚨": "alert", "📋": "receipt", "📝": "receipt", "⛔": "x", "🙈": "x", "⏱": "clock", "⏸": "clock", "🎧": "bell", "💬": "bell", "🗝": "key", "🧪": "tool", "🧩": "tool", "🧹": "tool", "📥": "save", "⬇": "save", "🏦": "wallet", "💸": "wallet", "💵": "wallet", "💱": "wallet", "🌐": "globe", "🖥": "globe", "➖": "minus", "🗿": "box"}

CSS = """.ic{width:1.15em;height:1.15em;flex:none;vertical-align:-.2em;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.side a.nl .ic{width:19px;height:19px}.side a.nl.on .ic{color:var(--ac)}.stat i,.brand i,.login .logo{color:var(--ac)}.stat i .ic{width:21px;height:21px}
.brand i,.login .logo{color:var(--ink)}.brand i .ic{width:23px;height:23px}.login .logo .ic{width:32px;height:32px}h1 .ic{color:var(--ac);margin-right:6px}h3 .ic{color:var(--ac)}
.qa .ic{width:20px;height:20px;color:var(--ac)}.chip .ic,.jump .ic,.top .ic,label .ic,p .ic,summary .ic,.bd .ic{margin-right:4px}button .ic{width:16px;height:16px}"""


def icons_js():
    """Swaps emoji for icons in interface elements only; inputs, options and table data are never touched."""
    return """(function(){var I=%s,E=%s;
var keys=Object.keys(E).join('|'),re=new RegExp('('+keys+')\\uFE0F?','gu');
var SEL='h1,h3,button,a,label,summary,p,.grp,.bd,.stat i,.brand i,.brand small,.logo,.side a span,.top span,.toast,.sec';
function svg(n){var s=document.createElementNS('http://www.w3.org/2000/svg','svg');s.setAttribute('viewBox','0 0 24 24');s.setAttribute('class','ic');s.setAttribute('aria-hidden','true');s.innerHTML=I[n];return s}
function swap(t){var p=t.parentElement;if(!p||!p.closest(SEL)||p.closest('script,style,textarea,select,td,code,svg'))return;
 var parts=t.nodeValue.split(re);if(parts.length<2)return;var f=document.createDocumentFragment();
 parts.forEach(function(x,i){if(i%%2)f.appendChild(svg(E[x]));else if(x)f.appendChild(document.createTextNode(x))});t.replaceWith(f)}
function run(r){var w=document.createTreeWalker(r,NodeFilter.SHOW_TEXT),a=[];while(w.nextNode())a.push(w.currentNode);a.forEach(swap)}
run(document.body);new MutationObserver(function(m){m.forEach(function(x){x.addedNodes.forEach(function(n){if(n.nodeType===1&&n.tagName.toLowerCase()!=='svg')run(n);else if(n.nodeType===3)swap(n)})})}).observe(document.body,{childList:true,subtree:true})})();""" % (json.dumps(I), json.dumps(EMOJI, ensure_ascii=False))


# ---------------- top-right quick theme button ----------------
def widget(token, path):
    mode, ac = current()
    modes = "".join('<button name="mode" value="%s" aria-pressed="%s"><i style="background:%s"></i>%s</button>'
                    % (k, "true" if k == mode else "false", m[1], m[0]) for k, m in MODES.items())
    dots = "".join('<button name="accent" value="%s" title="%s" aria-label="%s" style="background:%s"></button>' % (c, n, n, c)
                   for n, c in ACCENTS.items())
    return (WIDGET.replace("__M__", modes).replace("__D__", dots).replace("__AC__", ac)
            .replace("__T__", str(escape(token))).replace("__P__", str(escape(path))))


WIDGET = """<div id="tw"><button type="button" id="twb" aria-label="Theme and colour" aria-expanded="false">🎨</button>
<form id="twp" method="post" action="/theme" data-full="1" hidden><input type="hidden" name="csrf" value="__T__"><input type="hidden" name="next" value="__P__">
<b>Theme</b><div class="m">__M__</div><b>Colour</b><div class="d">__D__</div><label>Any colour<input type="color" name="custom" id="twc" value="__AC__"></label></form></div>
<style>#tw{position:fixed;right:14px;top:calc(9px + env(safe-area-inset-top,0px));z-index:40}
#tw button{margin:0;box-shadow:none}#twb{width:40px;height:40px;padding:0;border-radius:12px}#twb .ic{width:21px;height:21px;margin:0}
#twp{position:absolute;right:0;top:48px;width:264px;max-height:80vh;overflow:auto;background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px;box-shadow:0 20px 50px #0007}#twp[hidden]{display:none}
#twp .m{display:grid;grid-template-columns:1fr 1fr;gap:7px;margin:8px 0 14px}#tw .m button{justify-content:flex-start;background:var(--card2);color:var(--tx);border:1px solid var(--line);padding:8px;font-size:12.5px}
#tw .m button[aria-pressed=true]{border-color:var(--ac);box-shadow:0 0 0 1px var(--ac)}.m i{width:15px;height:15px;flex:none;border-radius:50%;border:1px solid #8886}
#twp .d{display:grid;grid-template-columns:repeat(4,34px);justify-content:space-between;gap:10px;margin:10px 0}#tw .d button{width:34px;height:34px;border-radius:50%;padding:0}
#twc{height:40px;padding:4px;margin-top:6px;cursor:pointer}@media(min-width:901px){main{padding-top:60px}}</style>
<script>(function(){var w=document.getElementById('tw'),b=document.getElementById('twb'),p=document.getElementById('twp'),c=document.getElementById('twc');
function open(o){p.hidden=!o;b.setAttribute('aria-expanded',o)}
b.onclick=function(){open(p.hidden)};document.addEventListener('click',function(e){if(!w.contains(e.target))open(false)});document.addEventListener('keydown',function(e){if(e.key==='Escape')open(false)});
c.onchange=function(){p.submit()};})();</script>"""
