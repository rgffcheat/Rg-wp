"""Admin panel menu: links sorted into clear groups, with a short explanation + search. Home page gets the same as shortcut tiles."""
import re

GROUPS = [
    ("Start", [("", "Home", "Sales and totals"), ("broadcast", "Broadcast", "Send a message to everyone")]),
    ("Products & Keys", [("products", "Products", "Add products, plans, prices"), ("manual-keys", "Manual Keys", "Add your own keys"),
                         ("keys", "Sold Keys", "Keys already sold")]),
    ("Prices", [("price-control", "Price Control", ""), ("bulk-price", "Bulk Price %", "Change many prices by percent"),
                ("auto-price", "Auto Price", "Prices set automatically")]),
    ("People", [("resellers", "Resellers", "Balance, ban, manage"), ("subs", "Sub-Resellers", "Resellers under resellers"),
                ("users", "Users", "Your customers"), ("tools", "Pro & Channel", "Pro prices, all users reseller, channel link"), ("unlimited", "Unlimited", "Unlimited passes"), ("feedback", "Feedback", "Messages from people")]),
    ("API Connections", [("main-api", "Tahir API", "Connect and import"), ("vsh", "VIP Seller Hub", "Connect and import"),
                         ("lic", "License API", "Connect and import"), ("elite", "Elite API", "Connect"), ("reset-system", "Reset System", "Key reset APIs")]),
    ("Payment & Bots", [("gateway", "Gateway", "Payment settings"), ("telegram", "Telegram", "Telegram bot"), ("bots", "Bots", "")]),
    ("AI", [("ai", "AI Support", "Help for customers"), ("ai-log", "Admin AI", "Your assistant")]),
    ("Security", [("security", "Admin Login", "Username and password"), ("access", "Access & Login", "Who can log in"),
                  ("devices", "Devices", "Logged-in devices")]),
    ("Website Settings", [("branding", "Logo & Theme", "Look of the site"), ("music", "Music", ""),
                          ("backup", "Backup", "Save or restore data")]),
    ("Maintenance", [("pro", "Maintenance", "Close the site, dollar rate, low balance alert")]),
]

CSS = ("<style>.adr{gap:2px}.adr>*{flex-shrink:0}.agh{margin:14px 4px 4px;font-size:11px;font-weight:800;letter-spacing:.1em;text-transform:uppercase;color:var(--ac)}"
       ".adr a small{display:block;font-size:11px;opacity:.65;line-height:1.3}.adr a{padding:9px 12px;font-size:15px}"
       ".adr input{width:100%;margin:4px 0}"
       ".aqg{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:8px}"
       ".aqg a{display:block;border:1px solid var(--bd);border-radius:12px;padding:12px;color:var(--tx);font-weight:700}"
       ".aqg small{display:block;font-weight:400;font-size:12px;opacity:.65}</style>")
JS = ("<script>(function(){var q=document.getElementById('amq');if(!q)return;q.oninput=function(){var v=q.value.toLowerCase();"
      "document.querySelectorAll('#aD .ag').forEach(function(g){var n=0;g.querySelectorAll('a').forEach(function(a){"
      "var ok=(g.firstChild.textContent+' '+a.textContent).toLowerCase().indexOf(v)>-1;a.style.display=ok?'':'none';if(ok)n++});g.style.display=n?'':'none'})}})();</script>")


# ---- premium look for every admin page (colours come from the theme, so light + dark both work)
PRO = ("<style>.wrap h2{display:flex;align-items:center;gap:10px;font-size:23px;letter-spacing:-.01em;margin:6px 0 16px;padding-bottom:12px;border-bottom:1px solid var(--bd)}"
       ".wrap .card{border-radius:20px;padding:18px;margin:16px 0;box-shadow:0 10px 30px rgba(0,0,0,.18),inset 0 1px 0 rgba(255,255,255,.05)}"
       ".wrap .card h3{margin:0 0 12px;font-size:17px;display:flex;align-items:center;gap:9px}"
       ".wrap input:not([type=checkbox]):not([type=radio]):not([type=file]),.wrap select,.wrap textarea{min-height:44px;border-radius:12px}"
       ".wrap input:focus,.wrap select:focus,.wrap textarea:focus{outline:2px solid var(--ac);outline-offset:1px}"
       ".wrap button,.wrap .btn{min-height:42px;border-radius:12px;font-weight:700}"
       ".wrap .stat{border-radius:18px;padding:16px;box-shadow:inset 0 3px 0 var(--ac),0 8px 24px rgba(0,0,0,.16)}.wrap .stat b{display:block;font-size:28px;margin-top:4px}"
       ".wrap table{border-collapse:collapse}.wrap th{font-size:11px;text-transform:uppercase;letter-spacing:.08em;opacity:.7;text-align:left}"
       ".wrap th,.wrap td{padding:11px 9px;border-bottom:1px solid var(--bd)}"
       ".aqg a{transition:transform .15s,border-color .15s}.aqg a:hover{transform:translateY(-2px);border-color:var(--ac)}"
       ".fold>:first-child{cursor:pointer}.fold>:first-child::after{content:'\\25BE';margin-left:auto;padding:0 4px;font-size:20px;color:var(--ac);transition:transform .2s}"
       ".fold.shut>:first-child{margin-bottom:0}.fold.shut>:first-child::after{transform:rotate(-90deg)}.fold.shut>:not(:first-child){display:none!important}"
       "@media(max-width:700px){.wrap table.plans,.plans tbody{display:block;width:100%}.plans tr{display:none}"
       ".plans tr.plrow{display:flex;flex-wrap:wrap;gap:8px;border:1px solid var(--bd);border-radius:14px;padding:12px;margin:10px 0}"
       ".plans tr.plrow td{display:block;border:0;padding:0;white-space:normal!important}"
       ".plans tr.plrow td:nth-of-type(1){width:100%;font-size:12px;opacity:.6}.plans tr.plrow td:nth-of-type(1)::before{content:'Plan ID '}"
       ".plans tr.plrow td:nth-of-type(2),.plans tr.plrow td:nth-of-type(5),.plans tr.plrow td:nth-of-type(6){width:100%}"
       ".plans tr.plrow td:nth-of-type(3),.plans tr.plrow td:nth-of-type(4){flex:1;min-width:0}"
       ".plans td:nth-of-type(3)::before{content:'Reseller price'}.plans td:nth-of-type(4)::before{content:'User price'}.plans td:nth-of-type(5)::before{content:'Key source'}"
       ".plans td:nth-of-type(n+3):nth-of-type(-n+5)::before{display:block;font-size:11px;opacity:.7;margin-bottom:4px}"
       ".plans tr.plrow td:nth-of-type(3) input,.plans tr.plrow td:nth-of-type(4) input,.plans tr.plrow td:nth-of-type(5) select{width:100%!important}}</style>")

# Products page: every product card opens / closes; what is open stays open after a Save
FOLD = """<script>(function(){var K='rgOpenCards',open={};try{open=JSON.parse(sessionStorage.getItem(K)||'{}')}catch(e){}
document.querySelectorAll('.wrap .card').forEach(function(c){var h=c.firstElementChild;if(!h)return;var key='';
if(c.querySelector('table.plans')){var i=c.querySelector('input[name=product_id]');key=i?'p'+i.value:''}else if(c.querySelector('input[value=rename_product]'))key='arrange';
if(!key)return;c.classList.add('fold');c.classList.toggle('shut',!open[key]);
h.addEventListener('click',function(e){if(e.target.closest('button,input,select,a,form,label'))return;var shut=c.classList.toggle('shut');open[key]=!shut;try{sessionStorage.setItem(K,JSON.stringify(open))}catch(x){}})})})();</script>"""


# Bots page: four tabs + each bot opens / closes
BOTS = """<style>.btabs{display:flex;gap:6px;flex-wrap:wrap;position:sticky;top:70px;z-index:5;padding:8px;border-radius:16px;background:var(--card);border:1px solid var(--bd);backdrop-filter:blur(14px)}
.btabs button{flex:1;min-width:120px;background:transparent;border:1px solid var(--bd);box-shadow:none;color:var(--tx)}.btabs button.on{background:linear-gradient(135deg,#8b5cf6,#6366f1);color:#fff}</style>
<script>(function(){var w=document.querySelector('.wrap'),h=w&&w.querySelector('h2');if(!h)return;
var cards=Array.prototype.filter.call(w.children,function(c){return c.classList.contains('card')}),open={},tab='bots';
try{open=JSON.parse(sessionStorage.getItem('rgBotsOpen')||'{}');tab=sessionStorage.getItem('rgBotTab')||'bots'}catch(e){}
function group(c){var t=((c.querySelector('h3')||{}).textContent||'').trim();
if(t.indexOf('Bot code')===0||t==='Saved codes')return 'code';if(t.indexOf('Bot plans')===0||t==='Latest purchases')return 'plans';
if(t==='Bot Make switch'||c.querySelector('input[name=action][value=max]'))return 'set';return 'bots'}
var names=[['bots','Bots'],['plans','Plans & Sales'],['code','Bot Code'],['set','Settings']],bar=document.createElement('div'),n=0;bar.className='btabs';
cards.forEach(function(c){c.dataset.g=group(c);var f=c.querySelector('form[action*="/delete"]');if(c.dataset.g!=='bots'||!f)return;n++;
var k=f.getAttribute('action'),head=c.firstElementChild;c.classList.add('fold');c.classList.toggle('shut',!open[k]);
head.addEventListener('click',function(e){if(e.target.closest('button,input,a,form'))return;open[k]=!c.classList.toggle('shut');try{sessionStorage.setItem('rgBotsOpen',JSON.stringify(open))}catch(x){}})});
function show(t){tab=t;cards.forEach(function(c){c.style.display=c.dataset.g===t?'':'none'});
Array.prototype.forEach.call(bar.children,function(b){b.classList.toggle('on',b.dataset.t===t)});try{sessionStorage.setItem('rgBotTab',t)}catch(x){}}
names.forEach(function(x){var b=document.createElement('button');b.type='button';b.dataset.t=x[0];b.textContent=x[1]+(x[0]==='bots'?' ('+n+')':'');b.onclick=function(){show(x[0])};bar.appendChild(b)});
h.after(bar);show(tab)})();</script>"""

# Resellers page: Pro Reseller button beside every main reseller + the Pro price
PROBTN = """{% if kind!='user' and not x.parent_id %}<form method=post action="/admin/account/{{x.id}}/{{'unpro' if x.role=='pro' else 'pro'}}" style="display:inline"><input type=hidden name=next value="{{base}}?st={{st}}"><button class="{{'g' if x.role=='pro' else 'o'}}">{{'Remove Pro' if x.role=='pro' else 'Make Pro Reseller'}}</button></form>{% endif %}
"""
PROCARD = """{% if kind!='user' %}<div class=card><h3>Pro Reseller price (added on the provider cost, Rs)</h3><form method=post action="/admin/pro" class=row><input type=hidden name=a value=price>
<label>Day plans <input name=day type=number step=any min=0 value="{{pro_day}}" style="width:90px"></label>
<label>Hour plans <input name=hour type=number step=any min=0 value="{{pro_hour}}" style="width:90px"></label><button>Save</button></form></div>{% endif %}
"""


def organize(T):
    base = T.get("abase.html", "")
    m = re.search(r"(<aside class=adr id=aD><button[^>]*>.*?</button>)(.*?)(<div class=lo>.*?</div>)?</aside>", base, re.S)
    if not m:
        return
    links = {}
    for a in re.findall(r'<a href="/admin[^"]*"[^>]*>.*?</a>', m.group(2), re.S):
        links[re.match(r'<a href="/admin/?([^"]*)"', a).group(1)] = a
    out, tiles = [], []
    for title, items in GROUPS:
        row, tl = [], []
        for slug, name, hint in items:
            a = links.pop(slug, None)
            if a is None:
                continue
            small = "<small>%s</small>" % hint if hint else ""
            row.append(a[:a.index(">", a.index("class=") if "class=" in a else 0) + 1] + name.replace("&", "&amp;") + small + "</a>")
            if slug:
                tl.append('<a href="/admin/%s">%s%s</a>' % (slug, name.replace("&", "&amp;"), small))
        if row:
            out.append('<div class=ag><div class=agh>%s</div>%s</div>' % (title.replace("&", "&amp;"), "".join(row)))
        if tl:
            tiles.append('<div class=card><h3>%s</h3><div class=aqg>%s</div></div>' % (title.replace("&", "&amp;"), "".join(tl)))
    if links:                                   # anything new that is not in a group yet is never lost
        out.append('<div class=ag><div class=agh>Other</div>%s</div>' % "".join(links.values()))
    new = CSS + PRO + m.group(1) + '<input id=amq placeholder="Search menu..." autocomplete=off>' + "".join(out) + (m.group(3) or "") + "</aside>" + JS
    T["abase.html"] = base[:m.start()] + new + base[m.end():]
    page = T.get("admin_products.html", "")
    end = page.rfind("{% endblock %}")
    if end > -1:
        T["admin_products.html"] = page[:end] + FOLD + page[end:]
    bots = T.get("admin_bots.html", "")
    end = bots.rfind("{% endblock %}")
    if end > -1:
        T["admin_bots.html"] = bots[:end] + BOTS + bots[end:]
    acc = T.get("admin_accounts.html", "")
    manage = '<a class=btn href="/admin/reseller/{{x.id}}">Manage</a>\n'
    if manage in acc:
        acc = acc.replace(manage, manage + PROBTN, 1)
        acc = acc.replace("<td>{{x.username}}</td>", "<td>{{x.username}}{% if x.role=='pro' %} <span class=\"pill p\">PRO</span>{% endif %}</td>", 1)
        end = acc.rfind("{% endblock %}")
        T["admin_accounts.html"] = acc[:end] + PROCARD + acc[end:]
    home = T.get("admin_home.html", "")
    mark = '<div class="card tw"><h3>Recent Sales</h3>'
    if mark in home:
        T["admin_home.html"] = home.replace(mark, "".join(tiles) + mark, 1)
