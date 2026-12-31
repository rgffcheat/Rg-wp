import os, time, secrets, hmac
from flask import Flask, request, session, redirect, url_for, render_template_string, flash, Response, g, jsonify
from datetime import datetime, timezone, timedelta
from jinja2 import DictLoader
import io, csv, threading
import json
import db, bot, backup, paysys, panel, secure, rgapi, ptapi, theme, aihelp, aiagent
try:
    import segno
except Exception:
    segno = None

app = Flask(__name__)
app.register_blueprint(ptapi.bp)
app.register_blueprint(rgapi.bp)          # V20: API (/api/v1/* and /rgapi/*) has its own token / Telegram sign-in
def _stable_secret():
    """SECRET_KEY from the environment, else one random key kept in the database - so a restart / redeploy / second worker
    does NOT log the admin out (a new random key each start was the cause of 'Session expired or bad request')."""
    k = os.getenv("SECRET_KEY")
    if k:
        return k
    try:
        db.init()
        k = db.get("web_secret_key")
        if not k or len(k) < 32:
            k = secrets.token_hex(32)
            db.put("web_secret_key", k)
        return k
    except Exception:
        pth = os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), ".web_secret")
        try:
            if os.path.exists(pth):
                return open(pth).read().strip() or secrets.token_hex(32)
            k = secrets.token_hex(32)
            open(pth, "w").write(k)
            return k
        except Exception:
            return secrets.token_hex(32)


app.secret_key = _stable_secret()
ADMIN_USER = os.getenv("ADMIN_USER") or "admin"
ADMIN_PASS = os.getenv("ADMIN_PASS") or "909090"
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=os.getenv("RENDER_EXTERNAL_URL", "").startswith("https"),
                  PERMANENT_SESSION_LIFETIME=12 * 3600, MAX_CONTENT_LENGTH=60 * 1024 * 1024)
FAILS = {}  # ip -> [count, locked_until]


def client_ip():
    return (request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote_addr or "?")


@app.after_request
def secure_headers(r):
    if request.endpoint in ("pay_page", "login_wait", "tg_login") and r.mimetype == "text/html" and not r.direct_passthrough:
        h = r.get_data(as_text=True)
        if 'id="th"' not in h:
            r.set_data(h.replace("</head>", theme.extra_page_css("pay" if request.endpoint == "pay_page" else "") + "</head>", 1))
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["Cache-Control"] = "no-store"
    if getattr(g, "newdev", None):
        r.set_cookie("rg_dev", g.newdev, max_age=365 * 86400, httponly=True, samesite="Lax",
                     secure=os.getenv("RENDER_EXTERNAL_URL", "").startswith("https"))
    return r

BASE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="{{ theme_bg() }}">
<title>{{ title or (gs('shop_name') ~ ' Admin') }}</title><link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin><link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet"><style>
:root{--bg:#0b0d12;--side:#0f1218;--card:#151922;--card2:#1d222d;--line:#272d3a;--tx:#eef1f7;--mu:#8d95a9;--ac:#ff7a29;--ac2:#ffb040;--ok:#3ddc97;--no:#ff6b6b;--wt:#ffc247;--r:14px;--ink:#1a0e05}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);background-image:radial-gradient(900px 420px at 85% -120px,rgba(var(--acr),0.09),transparent 70%);background-attachment:fixed;color:var(--tx);font-family:'Plus Jakarta Sans',Inter,system-ui,'Segoe UI',Roboto,sans-serif;font-size:14.5px;line-height:1.5;-webkit-text-size-adjust:100%;-webkit-font-smoothing:antialiased}
a{color:inherit}.app{display:flex;min-height:100vh}
:focus-visible{outline:2px solid var(--ac2);outline-offset:2px}
/* sidebar */
.side{width:256px;flex:none;background:var(--side);border-right:1px solid var(--line);position:sticky;top:0;height:100vh;overflow-y:auto;padding:18px 12px 14px;z-index:30;display:flex;flex-direction:column;scrollbar-width:thin;scrollbar-color:var(--line) transparent}
.brand{display:flex;align-items:center;gap:12px;padding:4px 8px 16px;margin-bottom:6px;border-bottom:1px solid var(--line)}
.brand i{font-style:normal;flex:none;width:42px;height:42px;border-radius:13px;background:linear-gradient(145deg,var(--ac2),var(--ac));display:flex;align-items:center;justify-content:center;font-size:21px;box-shadow:0 8px 22px rgba(var(--acr),0.22),inset 0 1px 0 #ffffff55}
.brand b{display:block;font-size:15.5px;font-weight:800;line-height:1.2;word-break:break-word}.brand small{display:block;color:var(--mu);font-size:12px;margin-top:2px}
.grp{font-size:12px;font-weight:700;color:var(--mu);padding:16px 12px 6px}
.side a.nl{position:relative;display:flex;align-items:center;gap:11px;color:var(--mu);text-decoration:none;padding:9px 12px;border-radius:11px;font-size:14px;font-weight:500;margin-bottom:2px;transition:background .15s,color .15s}
.side a.nl:hover{background:var(--card2);color:var(--tx)}
.side a.nl.on{background:linear-gradient(90deg,rgba(var(--acr),0.16),rgba(var(--acr),0.03));color:var(--tx);font-weight:700}
.side a.nl.on:before{content:"";position:absolute;left:-12px;top:8px;bottom:8px;width:4px;border-radius:0 4px 4px 0;background:var(--ac)}
.side a.nl span{width:24px;text-align:center;font-size:16px}
.side .out{margin-top:auto;padding-top:12px}.side .out a.nl{border:1px solid var(--line);color:var(--no)}.side .out a.nl:hover{background:#ff6b6b1f;border-color:#ff6b6b66}
.content{flex:1;min-width:0}.top{display:none}
main{max-width:1080px;margin:0 auto;padding:28px 26px 100px}
h1{font-size:24px;margin:2px 0 18px;font-weight:800;letter-spacing:-.2px;line-height:1.25}
h3{margin:0 0 12px;font-size:15.5px;font-weight:700;display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.ph{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:18px}.ph h1{margin:0}
/* cards */
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:20px;margin-bottom:18px;box-shadow:0 1px 0 #ffffff08 inset,0 12px 30px -18px #000c}
.card>p:last-child{margin-bottom:0}.card>h3:first-child{padding-bottom:12px;border-bottom:1px solid var(--line);margin-bottom:14px}
label{display:block;color:var(--mu);font-size:13px;margin:14px 0 6px;font-weight:600}
textarea,input,select{width:100%;padding:11px 13px;background:var(--field);border:1px solid var(--line);border-radius:11px;color:var(--tx);font-size:14.5px;font-family:inherit;outline:0;transition:border .15s,box-shadow .15s,background .15s}
textarea{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13.5px}
input::placeholder,textarea::placeholder{color:#59617a}
textarea:hover,input:hover,select:hover{border-color:var(--mu)}
textarea:focus,input:focus,select:focus{border-color:var(--ac);box-shadow:0 0 0 3px rgba(var(--acr),0.20);background:var(--field)}
select{appearance:none;background-image:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='12' height='8' viewBox='0 0 12 8'><path d='M1 1.5l5 5 5-5' fill='none' stroke='%238d95a9' stroke-width='1.8' stroke-linecap='round'/></svg>");background-repeat:no-repeat;background-position:right 13px center;padding-right:34px}
input[type=checkbox]{width:19px!important;height:19px;padding:0;accent-color:var(--ac);vertical-align:middle;flex:none;cursor:pointer}
/* buttons */
button{display:inline-flex;align-items:center;justify-content:center;gap:7px;background:linear-gradient(145deg,var(--ac2),var(--ac));color:var(--ink);border:0;padding:10px 18px;border-radius:11px;font-size:14px;font-weight:700;cursor:pointer;margin-top:12px;font-family:inherit;box-shadow:0 6px 16px -6px rgba(var(--acr),0.60),inset 0 1px 0 #ffffff55;transition:transform .08s,filter .15s,box-shadow .15s}
button:hover{filter:brightness(1.07);box-shadow:0 8px 20px -6px rgba(var(--acr),0.73),inset 0 1px 0 #ffffff55}button:active{transform:scale(.97)}button[disabled]{opacity:.55;cursor:wait}
button.red{background:linear-gradient(145deg,#ff6b6b,#e03a3a);color:#fff;box-shadow:0 6px 16px -6px #e03a3a99,inset 0 1px 0 #ffffff44}
button.sec{background:var(--card2);border:1px solid var(--line);color:var(--tx);box-shadow:none}button.sec:hover{border-color:var(--mu);filter:none}
button.grn{background:linear-gradient(145deg,#4ae8a3,#17b374);color:#03241a;box-shadow:0 6px 16px -6px #17b37499,inset 0 1px 0 #ffffff55}
/* dashboard */
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px;margin-bottom:18px}.grid .card{margin:0}
.stat{position:relative;overflow:hidden;padding:18px 18px 16px;display:flex;flex-direction:column;gap:2px}
.stat i{font-style:normal;order:-1;width:40px;height:40px;border-radius:12px;background:rgba(var(--acr),0.13);display:flex;align-items:center;justify-content:center;font-size:20px;margin-bottom:10px}
.stat b{font-size:27px;display:block;font-weight:800;letter-spacing:-.5px;line-height:1.15}.stat span{color:var(--mu);font-size:13px;font-weight:500}
.hello{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;background:linear-gradient(120deg,rgba(var(--acr),0.15),#ffb04010 60%,transparent),var(--card);border:1px solid rgba(var(--acr),0.25);border-radius:var(--r);padding:20px 22px;margin-bottom:18px}
.hello h1{margin:0 0 4px;font-size:22px}.hello p{margin:0;color:var(--mu)}
/* tables */
table{width:100%;border-collapse:collapse;font-size:13.5px}
th{color:var(--mu);font-weight:700;font-size:12.5px;white-space:nowrap}
td,th{padding:11px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:middle}
thead th,tr:first-child>th{background:var(--card2)}
tr:last-child td{border-bottom:0}table tr:hover td{background:#8881}.tw{overflow-x:auto;-webkit-overflow-scrolling:touch}
/* chips, badges, text */
.mu{color:var(--mu);font-size:13px}.bd{padding:3px 11px;border-radius:99px;background:var(--card2);font-size:12px;font-weight:700;display:inline-block;border:1px solid var(--line)}
.ok{color:var(--ok)}.no{color:var(--no)}.wt{color:var(--wt)}a.lk{color:var(--link);text-decoration:none;font-weight:600}a.lk:hover{text-decoration:underline}
.bd.ok{background:#3ddc971a;border-color:#3ddc9733}.bd.no{background:#ff6b6b1a;border-color:#ff6b6b33}.bd.wt{background:#ffc2471a;border-color:#ffc24733}
.row{display:flex;gap:8px;align-items:center}.row input{flex:1}.row button{margin-top:0}
.flash{display:none}
#toasts{position:fixed;left:50%;transform:translateX(-50%);bottom:22px;z-index:99;display:flex;flex-direction:column;gap:8px;align-items:center;width:min(94vw,520px);pointer-events:none}
.toast{pointer-events:auto;background:#0e2a20;border:1px solid #1f7a52;color:#d9ffe9;padding:13px 16px;border-radius:13px;box-shadow:0 14px 36px #000b;white-space:pre-line;width:100%;animation:up .25s;cursor:pointer;font-size:14px;font-weight:500}
.toast.bad{background:#341518;border-color:#8a2f36;color:#ffe0e0}.toast.out{opacity:0;transform:translateY(8px);transition:.3s}@keyframes up{from{opacity:0;transform:translateY(12px)}}
.chips{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 16px}.chip{padding:7px 14px;border-radius:99px;background:var(--card);border:1px solid var(--line);color:var(--mu);text-decoration:none;font-size:13px;font-weight:600;white-space:nowrap;transition:border .15s}
.chip b{color:var(--mu);font-weight:700;margin-left:5px}.chip:hover{border-color:var(--ac);color:var(--tx)}.chip.on{background:linear-gradient(145deg,var(--ac2),var(--ac));border-color:transparent;color:var(--ink)}.chip.on b{color:var(--ink)}
.bar{position:sticky;top:0;z-index:20;background:var(--side);backdrop-filter:blur(10px);border:1px solid var(--line);border-radius:14px;padding:10px 12px;margin-bottom:14px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.bar select,.bar input[type=search]{width:auto;min-width:150px;flex:1}.bar button{margin:0;padding:9px 14px}.chk{display:flex;align-items:center;gap:8px;margin:0;color:var(--tx);font-size:14px;cursor:pointer;white-space:nowrap;font-weight:500}
.pick{display:flex;align-items:center;gap:12px;padding:13px 15px;background:var(--card);border:1px solid var(--line);border-radius:12px;margin-bottom:8px;cursor:pointer;margin-top:0;color:var(--tx);font-size:15px}
.pick:hover{border-color:var(--ac)}.pick.sel{background:rgba(var(--acr),0.14);border-color:var(--ac)}.pick .mu{margin-left:auto;font-size:12px;white-space:nowrap}
.savebar{position:sticky;bottom:0;z-index:20;padding:14px 0 2px;background:linear-gradient(transparent,var(--bg) 40%)}.savebar button{margin:0;width:100%;padding:14px;font-size:15px}
.jump{display:flex;gap:7px;flex-wrap:wrap;margin-bottom:16px}.jump a{padding:7px 13px;border-radius:99px;background:var(--card);border:1px solid var(--line);color:var(--mu);text-decoration:none;font-size:13px;font-weight:600}.jump a:hover{border-color:var(--ac);color:var(--tx)}
.card[id]{scroll-margin-top:14px}details.card>summary{cursor:pointer;font-weight:700;font-size:15px}details.card[open]>summary{margin-bottom:6px}
code{background:var(--field);border:1px solid var(--line);padding:2px 7px;border-radius:7px;font-size:12.5px;word-break:break-all;color:var(--link)}
.qa{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px}.qa a{display:flex;align-items:center;gap:10px;padding:13px 15px;background:var(--card2);border:1px solid var(--line);border-radius:12px;text-decoration:none;color:var(--tx);font-weight:600;transition:border .15s,transform .1s}.qa a:hover{border-color:var(--ac);transform:translateY(-1px)}
hr{border:0;border-top:1px solid var(--line);margin:16px 0}
::-webkit-scrollbar{width:9px;height:9px}::-webkit-scrollbar-thumb{background:var(--line);border-radius:9px}
/* login */
.login{min-height:calc(100vh - 140px);display:flex;align-items:center;justify-content:center}
.login .card{width:100%;max-width:400px;padding:30px 28px;margin:0;border-color:rgba(var(--acr),0.25);box-shadow:0 30px 80px -30px rgba(var(--acr),0.33),0 1px 0 #ffffff0a inset}
.login .logo{width:62px;height:62px;border-radius:18px;margin:0 auto 14px;background:linear-gradient(145deg,var(--ac2),var(--ac));display:flex;align-items:center;justify-content:center;font-size:31px;box-shadow:0 14px 34px rgba(var(--acr),0.33),inset 0 1px 0 #ffffff66}
.login h1{text-align:center;margin:0 0 4px;font-size:23px}.login .sub2{text-align:center;color:var(--mu);margin:0 0 8px}
.login button{width:100%;margin-top:20px;padding:13px;font-size:15px}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important;scroll-behavior:auto!important}}
@media(max-width:900px){
.side{position:fixed;left:0;top:0;transform:translateX(-102%);transition:transform .22s;box-shadow:none;width:272px}
body.nav .side{transform:none;box-shadow:0 0 60px #000}body.nav:after{content:"";position:fixed;inset:0;background:#000a;z-index:25}
.top{display:flex;align-items:center;gap:12px;position:sticky;top:0;z-index:20;background:var(--side);backdrop-filter:blur(10px);border-bottom:1px solid var(--line);padding:10px 14px;font-weight:800}
.top button{margin:0;padding:7px 13px;font-size:18px;background:var(--card2);border:1px solid var(--line);color:var(--tx);box-shadow:none}
main{padding:18px 14px 100px}h1{font-size:20px}.bar{top:56px}.card{padding:16px}.stat b{font-size:23px}.grid{grid-template-columns:repeat(2,1fr);gap:10px}
.row{flex-wrap:wrap}.login .card{padding:24px 20px}}

main code.cpy{cursor:pointer;display:inline-flex;align-items:center;gap:8px;max-width:260px;padding:6px 10px;border-radius:9px;font-family:ui-monospace,Menlo,Consolas,monospace;word-break:normal;white-space:nowrap;vertical-align:middle}
main code.cpy span{overflow:hidden;text-overflow:ellipsis}main code.cpy:after{content:"📋";font-size:12px}main code.cpy:hover{border-color:var(--ac)}main code.cpy.done:after{content:"✅"}
.copyrow{display:flex;gap:8px}.copyrow input{flex:1;min-width:0}.copyrow button{margin:0}
.who{display:flex;align-items:center;gap:10px}.who>i{font-style:normal;width:36px;height:36px;flex:none;border-radius:11px;background:rgba(var(--acr),.16);display:flex;align-items:center;justify-content:center;font-weight:800}
.plans{display:grid;grid-template-columns:repeat(auto-fill,minmax(270px,1fr));gap:12px}.plan{background:var(--card2);border:1px solid var(--line);border-radius:14px;padding:14px}.plan.oos{border-color:var(--no)}
.plan .two{display:grid;grid-template-columns:1fr 1fr;gap:8px}.plan label{margin:8px 0 4px}.plan button{margin:10px 6px 0 0;padding:7px 12px}
input.chg{border-color:var(--ok);box-shadow:0 0 0 2px rgba(61,220,151,.2)}.pct{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.pct input,.pct select,.bar input.pc_in{width:130px;flex:none;min-width:0}.pct button{margin:0}

.keys{display:grid;grid-template-columns:repeat(auto-fill,minmax(270px,1fr));gap:12px}.kc{background:var(--card2);border:1px solid var(--line);border-radius:14px;padding:13px;min-width:0}
.kc .top1{display:flex;justify-content:space-between;gap:8px}.kc .meta{display:flex;gap:6px;flex-wrap:wrap;margin:7px 0 9px}
main .kc code.cpy{display:flex;justify-content:space-between;max-width:none;width:100%;white-space:normal;word-break:break-all;font-size:14px;padding:10px 12px}main .kc code.cpy span{overflow:visible}

{{ theme_icons_css|safe }}
</style><style id="th">{{ theme_css()|safe }}</style></head><body>
{% if session.get('ok') %}{% set nav = [('Overview',[('home','/','📊','Dashboard'),('reports','/reports','📈','Reports')]),('Store',[('products','/products','🛍️','Products'),('categories','/categories','🗂️','Categories'),('panel','/panel','🔌','Panel API'),('coupons','/coupons','🎟️','Coupons')]),('Sales',[('orders','/orders','🧾','Orders'),('payments','/payments','💳','QR Payments'),('deposits','/deposits','💰','Deposits'),('find','/find','🔎','Find Order')]),('Customers',[('users','/users','👥','Users'),('rgapi','/rgapi-admin','🔑','API Access'),('broadcast','/broadcast','📣','Broadcast')]),('System',[('settings','/settings','⚙️','Settings'),('emojis','/emojis','✨','Premium Emoji'),('admins','/admins','🛡️','Admins'),('botcfg','/botcfg','🤖','Bot Token'),('backup','/backup','💾','Backup')])] %}
<div class="app"><aside class="side"><div class="brand"><i>🎮</i><div><b>{{ gs('shop_name') }}</b><small>🛡️ Admin Panel</small></div></div>
{% for g, items in nav %}<div class="grp">{{ g }}</div>{% for k, u, ic, nm in items %}<a class="nl {{ 'on' if tab==k }}" href="{{ u }}"><span>{{ ic }}</span>{{ nm }}</a>{% endfor %}{% endfor %}
<div class="out"><a class="nl" href="/logout"><span>🚪</span>Logout</a></div></aside>
<div class="content"><header class="top"><button type="button" onclick="document.body.classList.toggle('nav')">☰</button><span>🎮 {{ gs('shop_name') }}</span></header>{% endif %}
<main>{% for m in get_flashed_messages() %}<div class="flash">{{ m }}</div>{% endfor %}{% block body %}{% endblock %}</main>
{% if session.get('ok') %}</div></div>{% endif %}
{% if session.get('ok') %}{{ theme_widget(csrf(), request.path)|safe }}{{ ai_widget(csrf())|safe }}{% endif %}
<div id="toasts"></div>
<script>
(function(){
var T=document.getElementById('toasts');
function toast(t){if(!t)return;var d=document.createElement('div');var bad=t.indexOf('❌')===0||t.indexOf('⚠')===0;d.className='toast'+(bad?' bad':'');d.textContent=t;T.appendChild(d);
 var k=function(){d.classList.add('out');setTimeout(function(){d.remove()},300)};setTimeout(k,bad?7000:4500);d.onclick=k}
function eat(root){var out=[];root.querySelectorAll('.flash').forEach(function(e){out.push(e.textContent.trim());e.remove()});return out}
function jump(){var h=document.querySelector('[data-jump]');if(!h)return;var cs=document.querySelectorAll('main form .card>h3, main form details.card>summary');if(cs.length<3)return;
 var box=document.createElement('div');box.className='jump';cs.forEach(function(x,i){var c=x.parentNode;if(!c.id)c.id='sec'+i;var a=document.createElement('a');a.href='#'+c.id;a.textContent=x.textContent.replace(/[(][0-9]+[)]/,'').trim();box.appendChild(a)});h.replaceWith(box)}
try{var s=sessionStorage.getItem('rg_toast');if(s){sessionStorage.removeItem('rg_toast');JSON.parse(s).forEach(toast)}}catch(e){}
eat(document).forEach(toast);jump();wrapT();copyable();
function copyText(t,el){function ok(){if(el){el.classList.add('done');setTimeout(function(){el.classList.remove('done')},1200)}toast('✅ Copied')}
 function fb(){var a=document.createElement('textarea');a.value=t;document.body.appendChild(a);a.select();try{document.execCommand('copy');ok()}catch(e){prompt('Copy this:',t)}a.remove()}
 if(navigator.clipboard&&window.isSecureContext)navigator.clipboard.writeText(t).then(ok,fb);else fb()}
function copyable(){document.querySelectorAll('main code').forEach(function(c){var t=c.textContent.trim();if(c.classList.contains('cpy')||!t||t==='-')return;
 var s=document.createElement('span');s.textContent=t;c.textContent='';c.appendChild(s);c.classList.add('cpy');c.title=t;c.dataset.copy=t})}
window.copyKeys=copyText;
document.addEventListener('click',function(e){var c=e.target.closest('[data-copy]');if(!c)return;e.preventDefault();var t=c.dataset.copy;
 if(t.charAt(0)==='#'){var i=document.querySelector(t);t=i?i.value:''}copyText(t,c)});
function wrapT(){document.querySelectorAll('main table').forEach(function(t){if(t.parentNode.classList.contains('tw'))return;var w=document.createElement('div');w.className='tw';t.parentNode.insertBefore(w,t);w.appendChild(t)})}
function same(a,b){try{var x=new URL(a,location.href),y=new URL(b,location.href);return x.pathname===y.pathname&&x.search===y.search}catch(e){return false}}
function swap(doc){var nm=doc.querySelector('main'),cm=document.querySelector('main');if(!nm||!cm){location.reload();return}
 var y=window.scrollY;eat(nm);cm.innerHTML=nm.innerHTML;
 cm.querySelectorAll('script').forEach(function(o){var n=document.createElement('script');n.text=o.textContent;o.replaceWith(n)});jump();wrapT();copyable();window.scrollTo(0,y)}
function busy(b,on){if(!b)return;if(on){b.dataset.t=b.innerHTML;b.disabled=true;if(b.textContent.length<40)b.textContent='⏳ '+b.textContent}else{b.disabled=false;if(b.dataset.t)b.innerHTML=b.dataset.t}}
document.addEventListener('submit',function(e){
 var f=e.target;if(!f||f.tagName!=='FORM'||e.defaultPrevented)return;
 if((f.method||'').toLowerCase()!=='post'||f.hasAttribute('data-full')||(f.enctype||'').indexOf('multipart')>=0)return;
 e.preventDefault();if(f.dataset.busy)return;
 var sb=e.submitter,fd;try{fd=new FormData(f,sb)}catch(x){fd=new FormData(f);if(sb&&sb.name)fd.append(sb.name,sb.value)}
 var url=(sb&&sb.getAttribute('formaction'))?sb.formAction:(f.getAttribute('action')?f.action:location.href);
 f.dataset.busy='1';busy(sb,true);
 fetch(url,{method:'POST',body:fd,credentials:'same-origin',headers:{'X-Requested-With':'fetch'}})
 .then(function(r){return r.text().then(function(h){return{u:r.url,h:h,ok:r.ok}})})
 .then(function(x){var doc=new DOMParser().parseFromString(x.h,'text/html');
  if(!x.ok&&!doc.querySelector('main')){toast('❌ Session expired or bad request - reload the page and try again.');return}
  if(same(x.u,location.href)){var m=eat(doc);swap(doc);m.forEach(toast)}
  else{try{sessionStorage.setItem('rg_toast',JSON.stringify(eat(doc)))}catch(_){}location.href=x.u}})
 .catch(function(){toast('❌ Network problem - nothing was lost, try again.')})
 .then(function(){delete f.dataset.busy;busy(sb,false)});
});
document.addEventListener('click',function(e){if(document.body.classList.contains('nav')&&!e.target.closest('.side,.top'))document.body.classList.remove('nav')});
})();
</script><script>{{ theme_js()|safe }}</script></body></html>"""


LOGIN = """{% extends 'base.html' %}{% block body %}<div class="login"><div class="card"><div class="logo">🎮</div>
<h1>{{ gs('shop_name') }}</h1><p class="sub2">🔐 Admin login</p><form method="post" data-full="1"><input type="hidden" name="csrf" value="{{ csrf() }}">
<label>👤 Username</label><input name="u" autocomplete="username" placeholder="Enter username">
<label>🔒 Password</label><input name="p" type="password" autocomplete="current-password" placeholder="Enter password">
<button>🚀 Login</button></form></div></div>{% endblock %}"""

HOME = """{% extends 'base.html' %}{% block body %}<div class="hello"><div><h1>📊 Dashboard</h1><p>Welcome back! Here is how <b>{{ gs('shop_name') }}</b> is doing right now.</p></div>
<a href="/products/new"><button type="button" style="margin:0">➕ Add product</button></a></div>
<div class="grid">
<div class="card stat"><i>👥</i><b>{{ s.users }}</b><span>Total users</span></div><div class="card stat"><i>✅</i><b>{{ s.ver }}</b><span>Verified users</span></div>
<div class="card stat"><i>🧾</i><b>{{ s.orders }}</b><span>Total orders</span></div><div class="card stat"><i>👛</i><b>₹{{ '%.2f'|format(s.bal) }}</b><span>Total wallet balance</span></div>
<div class="card stat"><i>⏳</i><b><a class="lk" href="/payments">{{ s.pend }}</a></b><span>Deposits to review</span></div>
<div class="card stat"><i>🔑</i><b>{{ s.stock }}</b><span>Keys in stock</span></div>
<div class="card stat"><i>📈</i><b>{{ s.o_today }}</b><span>Orders today</span></div><div class="card stat"><i>🆕</i><b>{{ s.u_today }}</b><span>New users today</span></div></div>
<div class="card"><h3>⚡ Quick actions</h3><div class="qa">
<a href="/products/new">➕ Add product</a><a href="/products">🛍️ Products</a><a href="/categories">🗂️ Categories</a><a href="/panel/products">🔌 Panel products</a>
<a href="/orders">🧾 Orders</a><a href="/users">👥 Users</a><a href="/broadcast">📣 Broadcast</a><a href="/settings">⚙️ Settings</a></div></div>
<div class="card"><h3>🔗 Connections</h3><div style="display:flex;gap:10px;flex-wrap:wrap">
<span class="bd {{ 'ok' if gs('panel_connected')=='1' else 'no' }}">🔌 Panel API · {{ 'Connected' if gs('panel_connected')=='1' else 'Not connected' }}</span>
<span class="bd {{ 'ok' if gs('ps_connected')=='1' else 'no' }}">💳 Payment System · {{ (gs('ps_active')|upper ~ ' ON') if gs('ps_connected')=='1' else 'Not connected' }}</span>
<span class="bd {{ 'wt' if gs('maint')=='1' else 'ok' }}">🛠️ Maintenance · {{ 'ON' if gs('maint')=='1' else 'OFF' }}</span></div></div>{% endblock %}"""

EMOJIS = """{% extends 'base.html' %}{% block body %}<h1>✨ Premium Emoji</h1>
<div class="card"><p class="mu"><b>How to get an emoji ID:</b> open the bot with your admin Telegram account (Premium) and send any premium emoji as a message.
The bot replies with the ID. Paste it in the slot you want. Leave blank to use the normal emoji. <b>Every button / line has its own slot</b> - changing one never changes another.
Emoji for products and plans are set in the <a class="lk" href="/products">Products</a> page.</p></div>
<div class="card"><h3>🧪 Premium emoji check</h3><p>Status: <b class="{{ 'no' if gs('emoji_mode')=='blocked' else 'ok' }}">{{ 'BLOCKED by Telegram (normal emoji shown)' if gs('emoji_mode')=='blocked' else 'enabled' }}</b></p>
<p class="mu">Sends one test message to your admin Telegram and tells you exactly why premium emoji do or do not show. You can also send /emojitest to the bot.</p>
<form method="post" action="/emojis/test" style="display:inline"><input type="hidden" name="csrf" value="{{ csrf() }}"><button>🧪 Test premium emoji now</button></form>
<form method="post" action="/emojis/preview" style="display:inline"><input type="hidden" name="csrf" value="{{ csrf() }}"><button>Send main menu / shop / referral / tutorial to my Telegram</button></form></div>
<form method="post" action="/emojis"><input type="hidden" name="csrf" value="{{ csrf() }}">
{% for title, rows in groups %}<details class="card" {{ 'open' if loop.index == 1 }}><summary style="cursor:pointer;font-weight:600">{{ title }} <span class="mu">({{ rows|length }})</span></summary><div class="tw" style="margin-top:10px"><table>
<tr><th>Used in</th><th>Normal emoji</th><th>Premium emoji ID</th><th></th></tr>
{% for e in rows %}<tr><td>{{ e.note }}</td>
<td><input name="fb_{{ e.k }}" value="{{ e.fallback }}" style="width:70px"></td>
<td><input name="id_{{ e.k }}" value="{{ e.eid }}" placeholder="e.g. 5368324170671202286" inputmode="numeric" autocomplete="off"></td>
<td><a class="mu" href="/emojis/clear/{{ e.k }}" onclick="return confirm('Remove premium ID?')">clear</a></td></tr>{% endfor %}
</table></div></details>{% endfor %}
<button>💾 Save all</button></form>{% endblock %}"""

SETTINGS = """{% extends 'base.html' %}{% block body %}<div class="ph"><h1>⚙️ Settings</h1></div><form method="post"><input type="hidden" name="csrf" value="{{ csrf() }}">
<div class="card"><h3>🏪 Store</h3><label>Shop name (main menu title)</label><input name="shop_name" value="{{ gs('shop_name') }}">
<label>Minimum deposit</label><input name="min_dep" value="{{ gs('min_dep') }}"><label>Maximum deposit</label><input name="max_dep" value="{{ gs('max_dep') }}">
<label>Referral reward (when friend verifies phone)</label><input name="ref_reward" value="{{ gs('ref_reward') }}"></div>
<div class="card"><h3>🎨 Look &amp; feel (bot buttons and titles)</h3>
<label>Button colour - ONE colour for ALL buttons in the bot</label><select name="btn_color">
<option value="auto" {{ 'selected' if gs('btn_color') not in ('blue','green','red','plain') }}>Auto (each button as designed: blue / green / red)</option>
<option value="blue" {{ 'selected' if gs('btn_color')=='blue' }}>All BLUE</option><option value="green" {{ 'selected' if gs('btn_color')=='green' }}>All GREEN</option>
<option value="red" {{ 'selected' if gs('btn_color')=='red' }}>All RED</option><option value="plain" {{ 'selected' if gs('btn_color')=='plain' }}>All WHITE / normal (no colour)</option></select>
<label>Deep bold titles (shop name in the main menu, shop and category screens)</label><select name="deep_bold"><option value="1" {{ 'selected' if gs('deep_bold')!='0' }}>ON (extra thick letters)</option><option value="0" {{ 'selected' if gs('deep_bold')=='0' }}>OFF (normal bold)</option></select>
<p class="mu">Changes show in the bot within a few seconds. Use Categories &rarr; "Send to my Telegram" to preview.</p></div>
<div class="card"><h3>💵 Payment (deposits)</h3><label>UPI ID (India users get a QR for this)</label><input name="upi_id" value="{{ gs('upi_id') }}" placeholder="name@bank">
<label>UPI payee name</label><input name="upi_name" value="{{ gs('upi_name') }}">
<label>Payment instructions for other countries (bKash / bank / crypto etc.)</label><textarea name="pay_other_text" rows="4">{{ gs('pay_other_text') }}</textarea></div>
<div class="card"><h3>💱 Currency rates (1 INR = ?)</h3><p class="mu">Product prices are set in INR. Users in other countries see price × rate.</p>
<div class="grid">{% for c in rate_keys %}<div><label>{{ c }}</label><input name="rate_{{ c }}" value="{{ gs('rate_' ~ c) }}"></div>{% endfor %}</div></div>
<div class="card"><h3>🧩 Extras</h3><label>Referral commission % on friend's purchases (0 = off)</label><input name="ref_percent" value="{{ gs('ref_percent') }}">
<label>Low-stock alert at (keys left)</label><input name="low_stock" value="{{ gs('low_stock') }}">
<label>Maintenance mode (users cannot use the bot)</label><select name="maint"><option value="0" {{ 'selected' if gs('maint')!='1' }}>OFF</option><option value="1" {{ 'selected' if gs('maint')=='1' }}>ON</option></select>
<label>Maintenance message</label><input name="maint_text" value="{{ gs('maint_text') }}"></div>
<div class="card"><h3>🎧 Support</h3>
<label>Telegram support</label><select name="support_tg_on"><option value="1" {{ 'selected' if gs('support_tg_on')=='1' }}>ON</option><option value="0" {{ 'selected' if gs('support_tg_on')!='1' }}>OFF</option></select>
<label>Telegram username or link</label><input name="support_tg" value="{{ gs('support_tg') }}" placeholder="@username">
<label>WhatsApp support</label><select name="support_wa_on"><option value="1" {{ 'selected' if gs('support_wa_on')=='1' }}>ON</option><option value="0" {{ 'selected' if gs('support_wa_on')!='1' }}>OFF</option></select>
<label>WhatsApp number (with country code)</label><input name="support_wa" value="{{ gs('support_wa') }}" placeholder="919XXXXXXXXX"></div>
<div class="card"><h3>⭐ Update to Reseller (button above Support)</h3>
<p class="mu">Users tap the big button, see the Reseller Plan screen, pay by QR. After payment they become a <b>Reseller</b> instantly and (if ticked below) the paid amount is added to their wallet. Premium emoji for this button and screen: <b>Premium Emoji</b> page &rarr; group <b>Update to Reseller</b>.</p>
<label>Update to Reseller button (ON = shown above Support, OFF = hidden)</label><select name="rs_on"><option value="1" {{ 'selected' if gs('rs_on')=='1' }}>ON</option><option value="0" {{ 'selected' if gs('rs_on')!='1' }}>OFF</option></select>
<label>Reseller price (INR) - shown on the screen and charged by QR</label><input name="rs_price" value="{{ gs('rs_price') }}" placeholder="699">
<label>Button text</label><input name="rs_btn_text" value="{{ gs('rs_btn_text') }}" placeholder="Update to Reseller">
<label>Button colour</label><select name="rs_btn_color"><option value="green" {{ 'selected' if gs('rs_btn_color') not in ('blue','red','plain','auto') }}>GREEN</option><option value="blue" {{ 'selected' if gs('rs_btn_color')=='blue' }}>BLUE</option><option value="red" {{ 'selected' if gs('rs_btn_color')=='red' }}>RED</option><option value="plain" {{ 'selected' if gs('rs_btn_color')=='plain' }}>WHITE / normal</option><option value="auto" {{ 'selected' if gs('rs_btn_color')=='auto' }}>Follow the global button colour</option></select>
<label>Add the paid price to the user's wallet after unlock</label><select name="rs_credit"><option value="1" {{ 'selected' if gs('rs_credit')!='0' }}>YES (paid amount is added to wallet)</option><option value="0" {{ 'selected' if gs('rs_credit')=='0' }}>NO</option></select>
<label>Update group link (opened by "Join Update Group" after unlock; empty = All Update File link)</label><input name="rs_group_url" value="{{ gs('rs_group_url') }}" placeholder="https://t.me/...">
<label>Example lines on the Reseller screen (one per line)</label><textarea name="rs_examples" rows="3">{{ gs('rs_examples') }}</textarea></div>
<div class="card"><h3>📲 Payment System (UPI QR, automatic)</h3>
<p class="mu">Choose <b>Gateway</b> (URL + API token of your gateway site) or the built-in Paytm / FamPay. Fill the account(s), choose which one is <b>ON</b>, press <b>Save &amp; Connect</b>. The QR is made from the ON account, the payment is detected automatically, then the key is delivered / wallet is credited.</p>
<label>ON account (QR is created from this one)</label><select name="ps_active"><option value="" {{ 'selected' if gs('ps_active') not in ('gateway','paytm','fampay') }}>OFF</option><option value="gateway" {{ 'selected' if gs('ps_active')=='gateway' }}>Paytm API (token + server link)</option><option value="paytm" {{ 'selected' if gs('ps_active')=='paytm' }}>Paytm (direct)</option><option value="fampay" {{ 'selected' if gs('ps_active')=='fampay' }}>FamPay</option></select>
<p class="mu" style="margin-top:14px"><b>PAYTM API - step 1: make the token</b> (fill the PAYTM fields below: MID, UPI ID, shop name, then press the button)</p>
<button type="submit" formaction="/paysys/token">🔑 Generate / change API token</button>
<label>Your Paytm API token (copy it into step 2)</label><input value="{{ gs('ps_pg_token') }}" readonly onclick="this.select()" placeholder="press Generate">
<p class="mu" style="margin-top:14px"><b>PAYTM API - step 2: use it</b> (ON account = "Paytm API"). Server link = this bot's link, or the link of another copy of this bot on a host Paytm does not block.</p>
<label>Server link</label><input name="ps_gw_url" value="{{ gs('ps_gw_url') or public_url() }}" placeholder="https://your-bot.onrender.com" autocomplete="off">
<label>API token</label><input name="ps_gw_token" type="password" value="{{ gs('ps_gw_token') }}" placeholder="paste the token" autocomplete="off">
<p class="mu" style="margin-top:14px"><b>PAYTM details</b> (MID + UPI ID + shop name - used by the token above, or by direct mode)</p>
<label>Paytm Merchant ID (MID)</label><input name="ps_pt_mid" value="{{ gs('ps_pt_mid') }}" autocomplete="off">
<label>Paytm UPI ID</label><input name="ps_pt_upi" value="{{ gs('ps_pt_upi') }}" placeholder="name@paytm" autocomplete="off">
<label>Paytm shop name</label><input name="ps_pt_shop" value="{{ gs('ps_pt_shop') }}" placeholder="{{ gs('shop_name') }}">
<p class="mu" style="margin-top:14px"><b>FAMPAY</b></p>
<label>FamPay Gmail</label><input name="ps_fp_gmail" value="{{ gs('ps_fp_gmail') }}" placeholder="you@gmail.com" autocomplete="off">
<label>Gmail App Password (16 letters)</label><input name="ps_fp_pw" type="password" value="{{ gs('ps_fp_pw') }}" autocomplete="off">
<label>FamPay UPI ID</label><input name="ps_fp_upi" value="{{ gs('ps_fp_upi') }}" placeholder="name@fam" autocomplete="off">
<label>FamPay shop name</label><input name="ps_fp_shop" value="{{ gs('ps_fp_shop') }}" placeholder="{{ gs('shop_name') }}">
<p class="mu" style="margin-top:14px"><b>Timer</b></p>
<label>Payment valid for (minutes)</label><input name="pay_expire" value="{{ gs('pay_expire') }}">
<button type="submit" formaction="/paysys/connect">🔗 Save &amp; Connect</button>
<p class="mu">Status: <b class="{{ 'ok' if gs('ps_connected')=='1' else 'no' }}">{{ ('Connected - ' ~ (gs('ps_active')|upper) ~ ' is ON') if gs('ps_connected')=='1' else ('Saved - press Save & Connect' if gw_on() else 'Not connected / OFF') }}</b>{% if ps_err() %}<br><span class="no">{{ ps_err() }}</span>{% endif %}</p></div>
<div class="card"><h3>🔔 Admin notifications</h3>
<p class="mu">You get a Telegram message for every new purchase, wallet top-up, failed key delivery and new verified user. Each message has a <b>Contact User</b> button.</p>
<label>Send notifications to (chat ID of a group / channel - empty = your admin Telegram)</label><input name="notify_chat" value="{{ gs('notify_chat') }}" placeholder="e.g. -1001234567890">
<label>New purchase (user or reseller)</label><select name="notify_purchase"><option value="1" {{ 'selected' if gs('notify_purchase')!='0' }}>ON</option><option value="0" {{ 'selected' if gs('notify_purchase')=='0' }}>OFF</option></select>
<label>Wallet balance added</label><select name="notify_topup"><option value="1" {{ 'selected' if gs('notify_topup')!='0' }}>ON</option><option value="0" {{ 'selected' if gs('notify_topup')=='0' }}>OFF</option></select>
<label>Key delivery failed</label><select name="notify_fail"><option value="1" {{ 'selected' if gs('notify_fail')!='0' }}>ON</option><option value="0" {{ 'selected' if gs('notify_fail')=='0' }}>OFF</option></select>
<label>New user verified</label><select name="notify_newuser"><option value="1" {{ 'selected' if gs('notify_newuser')!='0' }}>ON</option><option value="0" {{ 'selected' if gs('notify_newuser')=='0' }}>OFF</option></select>
<button type="submit" formaction="/notifications/test">📨 Send sample messages to my Telegram</button></div>
<div class="card"><h3>💬 Customer feedback channel</h3>
<p class="mu">Every delivered purchase is posted to your channel with the buyer name, user ID and key <b>hidden</b> (AB******YZ). The payment method / API is never shown. Add the bot as <b>admin</b> of the channel first.</p>
<p class="mu">Posting bot: <b>@{{ fb_me }}</b> &mdash; this exact bot must be <b>admin</b> of the channel.
{% if fb_det %}<br>Detected channels: {% for cid, title in fb_det %}<button type="submit" formaction="/feedback/use?chat={{ cid }}">Use: {{ title }}</button> {% endfor %}{% else %}<br>No channel detected yet: add the bot as admin of the channel (or post any message there) and reload this page.{% endif %}</p>
<label>Post purchases to the channel</label><select name="fb_on"><option value="1" {{ 'selected' if gs('fb_on')=='1' }}>ON</option><option value="0" {{ 'selected' if gs('fb_on')!='1' }}>OFF</option></select>
<label>Channel link or chat ID (https://t.me/yourchannel, @yourchannel or -100...)</label><input name="fb_chat" value="{{ gs('fb_chat') }}" placeholder="https://t.me/yourchannel">
<label>Bot username for the button (empty = this bot)</label><input name="fb_bot" value="{{ gs('fb_bot') }}" placeholder="@YourBotUsername">
<label>Button text</label><input name="fb_btn" value="{{ gs('fb_btn') }}" placeholder="Buy Your Keys">
<label>Button premium emoji ID (optional)</label><input name="fb_btn_emoji" value="{{ gs('fb_btn_emoji') }}" placeholder="digits only">
<p class="mu"><b>Premium emoji, one for each place</b> (digits only; empty = normal emoji / none)</p>
{% for a, fbk, lab in fb_slots %}<label>{{ fbk }} {{ lab }}</label><input name="fb_e_{{ a }}" value="{{ gs('fb_e_' ~ a) }}" placeholder="premium emoji ID">{% endfor %}
<label>Message text (put <code>{e_title}</code> <code>{e_buyer}</code> <code>{e_uid}</code> <code>{e_product}</code> <code>{e_plan}</code> <code>{e_qty}</code> <code>{e_key}</code> <code>{e_status}</code> where each emoji should appear)</label><textarea name="fb_text" rows="12">{{ fb_text_now }}</textarea>
<p class="mu">Fill-ins: <code>{buyer}</code> <code>{uid}</code> <code>{product}</code> <code>{plan}</code> <code>{qty}</code> <code>{key}</code>. Bold etc: <code>&lt;b&gt;text&lt;/b&gt;</code>, <code>&lt;code&gt;{key}&lt;/code&gt;</code>.<br>
<b>Premium emoji:</b> write <code>🗿{5368324170671202286}</code> (normal emoji + <b>{premium ID}</b>) anywhere in the text.</p>
<p class="mu">Last result: <b>{{ gs('fb_last') or '-' }}</b></p>
<button type="submit" formaction="/feedback/test">Save first, then press: send a test post to the channel</button></div>
<div class="card"><h3>🖥️ Store screen &amp; sign-up</h3>
<label>Phone number verification at /start</label><select name="verify_on"><option value="1" {{ 'selected' if gs('verify_on')!='0' }}>ON (ask phone number)</option><option value="0" {{ 'selected' if gs('verify_on')=='0' }}>OFF (no phone needed)</option></select>
<label>Shop screen lines (one per line, shown under "Product Lineup")</label><textarea name="shop_bullets" rows="5">{{ gs('shop_bullets') }}</textarea>
<p class="mu"><b>Premium emoji:</b> type a normal emoji (🔑 🔥 🛡 🚫 💎 ...) - if that emoji has a premium ID in rgbot_run.py it becomes premium automatically.
Or write <code>🔥{6141106778563158041}</code> (emoji + <b>{premium ID}</b>) to use any premium emoji you want.</p></div>
<div class="card"><h3>🏦 Manual payments (UPI / Binance)</h3>
<p class="mu">Customer pays, taps <b>I Have Paid</b>, sends the transaction ID, and YOU get a notification with Approve / Reject.</p>
<label>Pay UPI button (needs the UPI ID in "Payment (deposits)")</label><select name="pay_upi_on"><option value="1" {{ 'selected' if gs('pay_upi_on')=='1' }}>ON</option><option value="0" {{ 'selected' if gs('pay_upi_on')!='1' }}>OFF</option></select>
<label>Pay Binance button</label><select name="pay_binance_on"><option value="1" {{ 'selected' if gs('pay_binance_on')=='1' }}>ON</option><option value="0" {{ 'selected' if gs('pay_binance_on')!='1' }}>OFF</option></select>
<label>Binance payment details shown to customer (Binance Pay ID / UID / wallet address + network). Empty = button hidden.</label>
<textarea name="binance_text" rows="4">{{ gs('binance_text') }}</textarea></div>
<div class="card"><h3>🔗 Links</h3><label>Tutorial video link (Watch Guide Video)</label><input name="tutorial_url" value="{{ gs('tutorial_url') }}" placeholder="https://youtube.com/...">
<label>All Update File link</label><input name="update_url" value="{{ gs('update_url') }}" placeholder="https://t.me/... or drive link"></div>
<div class="savebar"><button>💾 Save settings</button></div></form>{% endblock %}"""

USERS = """{% extends 'base.html' %}{% block body %}<div class="ph"><h1>👥 Users</h1><span class="mu">{{ total }} found</span></div>
<div class="card"><h3>👑 One-click reseller</h3>
<p class="mu">Resellers you made one by one, and resellers who paid, always stay resellers. People who join later start as normal users.</p>
<form method="post" action="/users/bulk-role" data-full="1" style="display:flex;gap:10px;flex-wrap:wrap"><input type="hidden" name="csrf" value="{{ csrf() }}">
<button name="on" value="1" style="margin:0" onclick="return confirm('Make ALL users resellers?')">👑 Make all users Reseller</button>
<button name="on" value="0" class="sec" style="margin:0" onclick="return confirm('Turn {{ bulk }} one-click resellers back into users?')">👤 Back to User ({{ bulk }})</button></form></div>
<form class="row" method="get"><input name="q" value="{{ q }}" placeholder="Search Telegram ID / chat ID / phone number / @username / name" autofocus>
<input type="hidden" name="f" value="{{ f }}"><select name="sort" style="width:auto;flex:none" onchange="this.form.submit()"><option value="new" {{ 'selected' if sort=='new' }}>Newest</option><option value="spent" {{ 'selected' if sort=='spent' }}>Top spenders</option><option value="orders" {{ 'selected' if sort=='orders' }}>Most hacks bought</option><option value="bal" {{ 'selected' if sort=='bal' }}>Highest balance</option></select>
<button style="margin:0">🔍 Search</button></form><br>
<div class="chips">{% for k,lab in [('all','All'),('usr','Users'),('res','Resellers'),('unv','Not verified'),('ban','Banned')] %}<a class="chip {{ 'on' if f==k }}" href="/users?f={{ k }}&sort={{ sort }}&q={{ q|urlencode }}">{{ lab }} <b>{{ cnt[k] }}</b></a>{% endfor %}</div>
<div class="card tw"><table><tr><th>Telegram ID</th><th>Name</th><th>Phone</th><th>Account</th><th>Hacks bought</th><th>Spent</th><th>Balance</th><th></th></tr>
{% for u in rows %}<tr><td><code>{{ u.id }}</code></td><td><div class="who"><i>{{ (u.name or '?')[:1]|upper }}</i><div><a class="lk" href="/users/{{ u.id }}"><b>{{ u.name }}</b></a>{% if u.username %}<br><span class="mu">@{{ u.username }}</span>{% endif %}</div></div></td><td>{% if u.phone %}<code>{{ u.phone }}</code>{% else %}-{% endif %}</td>
<td><span class="bd {{ 'no' if u.banned else 'ok' }}">{{ 'banned' if u.banned else u.role }}</span>{% if not u.verified %}<br><span class="mu">not verified</span>{% endif %}</td><td>{{ u.hacks }}</td><td>{{ u.symbol }}{{ '%.2f'|format(u.spent) }}</td>
<td>{{ u.symbol }}{{ '%.2f'|format(u.balance) }}{% set h_ = [[u.refund_hold or 0, u.balance]|min, 0]|max %}{% if h_ > 0 %}<br><span class="wt">Refund hold: {{ '%.2f'|format(h_) }}</span>{% endif %}</td>
<td><a href="/users/{{ u.id }}"><button type="button" style="margin:0">🪪 Profile</button></a></td></tr>{% endfor %}
{% if not rows %}<tr><td colspan="8" class="mu">No users found.</td></tr>{% endif %}</table></div>
<div class="row" style="justify-content:center">{% if pg > 1 %}<a href="/users?f={{ f }}&sort={{ sort }}&q={{ q|urlencode }}&p={{ pg-1 }}"><button type="button" class="sec">← Prev</button></a>{% endif %}<span class="mu">Page {{ pg }} / {{ pages }}</span>{% if pg < pages %}<a href="/users?f={{ f }}&sort={{ sort }}&q={{ q|urlencode }}&p={{ pg+1 }}"><button type="button" class="sec">Next →</button></a>{% endif %}</div>{% endblock %}"""

PROFILE = """{% extends 'base.html' %}{% block body %}{% set u = d.u %}
<div class="ph"><h1>{{ u.name }} <span class="bd {{ 'no' if u.banned else 'ok' }}">{{ 'banned' if u.banned else u.role }}</span></h1><a href="/users"><button type="button" class="sec" style="margin:0">← All users</button></a></div>
<div class="grid">
<div class="card stat"><i>🛒</i><b>{{ d.hacks }}</b><span>Hacks bought</span></div><div class="card stat"><i>💸</i><b>{{ u.symbol }}{{ '%.2f'|format(d.spent) }}</b><span>Total spent</span></div>
<div class="card stat"><i>👛</i><b>{{ u.symbol }}{{ '%.2f'|format(u.balance) }}</b><span>Wallet balance</span></div><div class="card stat"><i>📥</i><b>{{ u.symbol }}{{ '%.2f'|format(d.deposited) }}</b><span>Total deposited</span></div>
<div class="card stat"><i>🎁</i><b>{{ u.symbol }}{{ '%.2f'|format(u.ref_balance or 0) }}</b><span>Referral balance</span></div><div class="card stat"><i>👥</i><b>{{ d.nrefs }}</b><span>People referred</span></div></div>
<div class="card"><h3>🪪 Profile</h3><div class="tw"><table>
<tr><td class="mu">Telegram ID / Chat ID</td><td><code>{{ u.id }}</code></td></tr>
<tr><td class="mu">Username</td><td>{% if u.username %}<a class="lk" href="https://t.me/{{ u.username }}" target="_blank" rel="noopener">@{{ u.username }}</a> <button type="button" class="sec" style="margin:0;padding:5px 10px" data-copy="@{{ u.username }}">📋</button>{% else %}-{% endif %}</td></tr>
<tr><td class="mu">Phone</td><td>{% if u.phone %}<code>{{ u.phone }}</code>{% else %}-{% endif %}</td></tr><tr><td class="mu">Country</td><td>{{ u.country }} · {{ u.currency }}</td></tr>
<tr><td class="mu">Account type</td><td>{{ u.role }}</td></tr><tr><td class="mu">Verified</td><td>{{ 'Yes' if u.verified else 'No' }}</td></tr><tr><td class="mu">Banned</td><td>{{ 'YES' if u.banned else 'No' }}</td></tr>
<tr><td class="mu">Joined</td><td>{{ u.joined|dts }}</td></tr>
<tr><td class="mu">First / last purchase</td><td>{{ d.first|dts if d.first else '-' }}{% if d.last %} &nbsp;→&nbsp; {{ d.last|dts }}{% endif %}</td></tr>
<tr><td class="mu">Referred by</td><td>{% if d.refby %}<a class="lk" href="/users/{{ d.refby.id }}">{{ d.refby.name }} ({{ d.refby.id }})</a>{% else %}-{% endif %}</td></tr>
{% set h_ = [[u.refund_hold or 0, u.balance]|min, 0]|max %}{% if h_ > 0 %}<tr><td class="mu">Refund hold</td><td class="wt">{{ '%.2f'|format(h_) }}</td></tr>{% endif %}</table></div></div>
<div class="card"><h3>🛠️ Actions</h3><form method="post" action="/users/{{ u.id }}" class="row" style="flex-wrap:wrap"><input type="hidden" name="csrf" value="{{ csrf() }}">
<input name="amt" placeholder="+100 / -50" style="width:100px;flex:none"><label style="margin:0;display:flex;align-items:center;gap:4px;white-space:nowrap"><input type="checkbox" name="hold" value="1" style="width:auto"> refund hold</label><button name="a" value="bal" style="margin:0">Balance</button>
{% if (u.refund_hold or 0) > 0 and u.balance > 0 %}<button name="a" value="rok" style="margin:0" onclick="return confirm('Approve the refunded money?')">✅ Approve refund</button><button name="a" value="rno" class="red" style="margin:0" onclick="return confirm('Take the refunded money back?')">➖ Deduct refund</button>{% endif %}
<button name="a" value="role" style="margin:0">{{ 'Make user' if u.role=='reseller' else 'Make reseller' }}</button><button name="a" value="ban" class="red" style="margin:0">{{ 'Unban' if u.banned else 'Ban' }}</button></form>
<form method="post" action="/users/{{ u.id }}" class="row" style="margin-top:12px"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="a" value="msg"><input name="text" placeholder="Send a message to this user on Telegram..." required><button style="margin:0">📤 Send</button></form></div>
<div class="card"><h3>🛒 Hacks bought - by product</h3><div class="tw"><table><tr><th>Product</th><th>Times</th><th>Spent</th></tr>{% for r in d.by_product %}<tr><td>{{ r.product }}</td><td>{{ r.n }}</td><td>{{ u.symbol }}{{ '%.2f'|format(r.s) }}</td></tr>{% endfor %}{% if not d.by_product %}<tr><td colspan="3" class="mu">No purchases yet.</td></tr>{% endif %}</table></div></div>
<div class="card"><h3>🔑 Keys bought ({{ d.hacks }})</h3>
<div class="row" style="flex-wrap:wrap;margin-bottom:12px"><input type="search" id="kq" placeholder="Search hack, plan, key, date..." style="min-width:180px"><button type="button" id="kall" class="sec" style="margin:0">Copy shown keys</button></div>
<div class="keys">{% for o in d.orders %}<div class="kc"><div class="top1"><b>{{ o.product }}</b><b class="ok">{{ u.symbol }}{{ '%.2f'|format(o.price) }}</b></div>
<div class="meta"><span class="bd">⏳ {{ o.plan }}</span><span class="bd">🕒 {{ o.created|dts }}</span></div><code>{{ o.key }}</code><div class="mu" style="margin-top:7px">Order {{ o.order_no }}</div><details style="margin-top:8px"><summary class="mu" style="cursor:pointer">♻️ Replace this key</summary><form method="post" action="/orders/{{ o.order_no }}/key" onsubmit="return confirm('Replace the key and send the new one to the user?')"><input type="hidden" name="csrf" value="{{ csrf() }}"><input name="code" placeholder="New key (empty = take from stock)" style="margin-top:8px"><button>♻️ Replace</button></form></details></div>{% endfor %}</div>
{% if not d.orders %}<p class="mu">No orders yet.</p>{% endif %}
<script>(function(){var q=document.getElementById('kq');function cards(){return [].slice.call(document.querySelectorAll('.kc'))}
q.oninput=function(){var s=q.value.toLowerCase().trim();cards().forEach(function(c){c.style.display=c.textContent.toLowerCase().indexOf(s)>=0?'':'none'})};
document.getElementById('kall').onclick=function(){var L=cards().filter(function(c){return c.style.display!=='none'}).map(function(c){return c.querySelector('code').textContent.trim()});
if(L.length)copyKeys(L.join(String.fromCharCode(10)),this)}})();</script></div>
<div class="card"><h3>💰 Deposit history</h3><div class="tw"><table><tr><th>Date</th><th>Amount</th><th>Status</th><th>Transaction / UTR</th></tr>{% for x in d.deposits %}<tr><td>{{ x.created|dts }}</td><td>{{ u.symbol }}{{ '%.2f'|format(x.amount) }}</td><td><span class="bd {{ 'ok' if x.status=='paid' else 'no' if x.status in ('rejected','cancelled') else '' }}">{{ x.status }}</span></td><td><code>{{ x.utr or '-' }}</code></td></tr>{% endfor %}{% if not d.deposits %}<tr><td colspan="4" class="mu">No deposits.</td></tr>{% endif %}</table></div></div>
{% if d.refs %}<div class="card"><h3>🤝 People referred ({{ d.nrefs }})</h3><div class="tw"><table><tr><th>ID</th><th>Name</th><th>Joined</th></tr>{% for r in d.refs %}<tr><td><a class="lk" href="/users/{{ r.id }}"><code>{{ r.id }}</code></a></td><td>{{ r.name }}{% if r.username %} <span class="mu">@{{ r.username }}</span>{% endif %}</td><td>{{ r.joined|dts }}</td></tr>{% endfor %}</table></div></div>{% endif %}
<div class="card" id="rgapi"><h3>🔑 API System (reseller API)</h3>
<p class="mu">Status: <b class="{{ 'ok' if u.api_on else 'no' }}">{{ 'ON' if u.api_on else 'OFF' }}</b>{% if u.api_on %} &middot; API orders: <b>{{ u.api_cnt or 0 }}</b> &middot; last used: {{ u.api_last|dts if u.api_last else 'never' }}{% if u.api_ip %} ({{ u.api_ip }}){% endif %}{% endif %}</p>
{% if u.api_on %}<label>Server URL</label><div class="copyrow"><input id="cp_url" readonly value="{{ public_url() }}"><button type="button" data-copy="#cp_url">📋 Copy</button></div><label>API token</label><div class="copyrow"><input id="cp_tok" readonly value="{{ u.api_token }}"><button type="button" data-copy="#cp_tok">📋 Copy</button></div>
<p class="mu">He sees a <b>API System</b> button in My Profile (above Back) with his token, product / plan IDs and the API docs.</p>{% endif %}
<form method="post" action="/users/{{ u.id }}" class="row"><input type="hidden" name="csrf" value="{{ csrf() }}">
{% if u.api_on %}<button name="a" value="rgapi_off" class="red">⏸️ Turn OFF</button><button name="a" value="rgapi_regen" onclick="return confirm('New token? The old one stops working at once.')">🔑 New token</button>{% else %}<button name="a" value="rgapi_on">▶️ Turn ON API</button>{% endif %}</form></div>
<div class="card" id="custom"><h3>🎯 Product Customize</h3>
<p class="mu">Set a special price for THIS {{ u.role }} only. Leave a box empty = normal price. Prices are in ₹ (base currency); the bot converts to his currency automatically. {% if ncust %}<b>{{ ncust }} custom price(s) active.</b>{% endif %}</p>
<details {{ 'open' if ncust else '' }}><summary style="cursor:pointer;font-weight:700;margin-bottom:10px">Show all products &amp; plans ({{ prods|length }})</summary>
<form method="post" action="/users/{{ u.id }}"><input type="hidden" name="csrf" value="{{ csrf() }}">
{% for p in prods %}<div style="margin:12px 0 4px"><b>{{ p.name }}</b></div>
<div class="tw"><table><tr><th>Plan</th><th>Normal price</th><th>Custom price</th></tr>
{% for pl in p.plans %}<tr><td>{{ pl.name }}{% if not pl.active %} <span class="mu">(hidden)</span>{% endif %}</td><td>₹{{ '%g'|format(pl.dflt) }}</td>
<td><input name="cp_{{ pl.id }}" value="{{ '%g'|format(pl.cust) if pl.cust else '' }}" placeholder="normal" inputmode="decimal" style="width:110px;{{ 'border-color:#22c55e' if pl.cust else '' }}"></td></tr>{% endfor %}</table></div>{% endfor %}
{% if not prods %}<p class="mu">No products yet.</p>{% endif %}
<button name="a" value="prices" style="margin-top:14px">💾 Save all prices</button>
{% if ncust %}<button name="a" value="prices_reset" class="red" onclick="return confirm('Remove ALL custom prices of this user?')">↩️ Reset all to normal</button>{% endif %}
</form></details></div>
{% endblock %}"""

PRODUCTS = """{% extends 'base.html' %}{% block body %}<div class="ph"><h1>🛍️ Products</h1><a href="/products/new"><button type="button" style="margin:0">➕ Add product</button></a></div>
<div class="chips"><a class="chip {{ 'on' if cf=='all' }}" href="/products">All <b>{{ n_all }}</b></a>{% for c in cats() %}<a class="chip {{ 'on' if cf==c.id|string }}" href="/products?cat={{ c.id }}">{{ c.name }} <b>{{ c.nprod }}</b></a>{% endfor %}<a class="chip {{ 'on' if cf=='none' }}" href="/products?cat=none">No category <b>{{ n_none }}</b></a></div>
<form id="bulk" method="post" action="/products/bulk"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="confirm" id="dc" value=""></form>
<div class="card"><h3>🔗 Update group link - all products at once</h3>
<p class="mu">Paste ONE link here. It is set as the "Join Update Group" link of every product (or only the ticked ones). After a purchase the buyer gets a button that opens this group.</p>
<div class="row" style="flex-wrap:wrap;gap:6px"><input name="ulink" form="bulk" placeholder="https://t.me/yourgroup" style="flex:1;min-width:220px">
<button form="bulk" name="a" value="link_all" onclick="var v=document.getElementsByName('ulink')[0].value.trim();if(!v){alert('Paste the group link first');return false}return confirm('Set this link on ALL products? Links already set on products will be replaced.')">Set on ALL products</button>
<button form="bulk" name="a" value="link_sel" class="sec" onclick="var v=document.getElementsByName('ulink')[0].value.trim();if(!v){alert('Paste the group link first');return false}if(!document.querySelectorAll('.pc:checked').length){alert('Tick at least one product first');return false}return true">Set on ticked only</button>
<button form="bulk" name="a" value="link_clear" class="red" onclick="return confirm('Remove the update group link from ALL products?')">🧹 Clear ALL</button></div></div>
<div class="bar"><label class="chk"><input type="checkbox" id="selall"> Select all</label><span class="mu" id="cnt">0 selected</span>
<input type="search" id="q" placeholder="Search product..." autocomplete="off">
<select name="cat_id" form="bulk"><option value="">Move selected to category...</option><option value="0">- no category -</option>{% for c in cats() %}<option value="{{ c.id }}">{{ c.name }}</option>{% endfor %}</select>
<button form="bulk" name="a" value="move">Move</button><button form="bulk" name="a" value="show" class="sec">Show</button><button form="bulk" name="a" value="hide" class="sec">🙈 Hide</button>
<button form="bulk" name="a" value="del" class="red" onclick="var n=document.querySelectorAll('.pc:checked').length;if(!n){alert('Tick at least one product first');return false}return confirm('Delete '+n+' selected product(s) with all their plans and unsold keys? This cannot be undone.')">🗑️ Delete selected</button>
<button type="button" class="grn" onclick="cpAll()">🔗 Copy ALL links</button>
<button form="bulk" name="a" value="delall" class="red" onclick="var t=prompt('This deletes ALL products (every category) with their plans and unsold keys.\\nType DELETE to confirm:');if(t!=='DELETE'){return false}document.getElementById('dc').value=t;return true">🗑️ Delete ALL</button></div>
<div class="card"><h3>📊 Change prices by percent</h3><p class="mu">Applies to user and reseller prices of every plan. Custom per-user prices are not touched.</p>
<div class="pct"><input name="pct" form="bulk" type="number" step="any" placeholder="e.g. 10 or -10"><button form="bulk" name="a" value="pct_sel" onclick="return confirm('Change prices of the TICKED products?')">Apply to ticked</button><button form="bulk" name="a" value="pct_all" class="red" onclick="return confirm('Change prices of ALL products?')">Apply to ALL</button></div></div>
<div class="card tw"><table id="ptab"><tr><th></th><th>Name</th><th>Category</th><th>Plans</th><th>Stock</th><th>Status</th><th>Link</th><th></th></tr>
{% for p in rows %}<tr data-n="{{ p.name|lower }}" data-l="{{ plink(p.id) }}"><td><input class="pc" type="checkbox" name="pid" value="{{ p.id }}" form="bulk"></td><td><a class="lk" href="/products/{{ p.id }}"><b>{{ p.name }}</b></a></td>
<td><form method="post" action="/products/{{ p.id }}" class="row"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="a" value="setcat"><select name="cat_id" style="min-width:140px" onchange="this.form.requestSubmit()"><option value="0">- none -</option>{% for c in cats() %}<option value="{{ c.id }}" {{ 'selected' if p.cat_id==c.id }}>{{ c.name }}</option>{% endfor %}</select></form></td>
<td>{{ p.nplans }}</td><td>{{ 'API (auto)' if p.stock >= 999999 else p.stock }}</td><td><span class="bd {{ 'ok' if p.active else 'no' }}">{{ 'Visible' if p.active else 'Hidden' }}</span></td><td><button type="button" class="sec" style="margin:0" onclick="cp('{{ plink(p.id) }}',this)">📋 Copy link</button></td><td><a class="lk" href="/products/{{ p.id }}">Open</a></td></tr>{% endfor %}
{% if not rows %}<tr><td colspan="8" class="mu">No products here.</td></tr>{% endif %}</table></div>
<script>function cp(t,b){if(!t){alert('Bot username not loaded yet - start the bot / save the Bot Token first.');return}
function ok(){var o=b?b.textContent:'';if(b){b.textContent='✅ Copied';setTimeout(function(){b.textContent=o},1500)}else alert('Copied')}
if(navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(t).then(ok,function(){fb()})}else fb();
function fb(){var a=document.createElement('textarea');a.value=t;document.body.appendChild(a);a.select();try{document.execCommand('copy');ok()}catch(e){prompt('Copy this:',t)}a.remove()}}
function cpAll(){var L=[];document.querySelectorAll('#ptab tr[data-n]').forEach(function(r){if(r.style.display!=='none'&&r.getAttribute('data-l'))L.push(r.cells[1].innerText.trim()+' - '+r.getAttribute('data-l'))});
if(!L.length){alert('No links (is the bot running?)');return}cp(L.join('\\n'),null)}</script>
<script>(function(){var all=document.getElementById('selall'),cnt=document.getElementById('cnt'),q=document.getElementById('q');
function vis(){return [].filter.call(document.querySelectorAll('#ptab tr[data-n]'),function(r){return r.style.display!=='none'})}
function upd(){var n=document.querySelectorAll('.pc:checked').length;cnt.textContent=n+' selected'}
all.onchange=function(){vis().forEach(function(r){r.querySelector('.pc').checked=all.checked});upd()};
document.querySelectorAll('.pc').forEach(function(c){c.onchange=upd});
q.oninput=function(){var s=q.value.toLowerCase().trim();document.querySelectorAll('#ptab tr[data-n]').forEach(function(r){r.style.display=r.getAttribute('data-n').indexOf(s)>=0?'':'none'})};})();</script>
<div class="card"><h3>✨ Premium emoji for products &amp; plans</h3>
<p class="mu">Paste a premium emoji ID (send the emoji to the bot to get it). <b>One emoji for all products</b> / <b>one emoji for all plans</b> is used everywhere automatically.
An emoji set on a single product (open the product) wins over the "all products" emoji.</p>
<form method="post" action="/products/emoji"><input type="hidden" name="csrf" value="{{ csrf() }}">
<label>One emoji for ALL products</label><input name="emoji_all_products" value="{{ gs('emoji_all_products') }}" inputmode="numeric" placeholder="premium emoji ID" autocomplete="off">
<label>One emoji for ALL plans (A to Z)</label><input name="emoji_all_plans" value="{{ gs('emoji_all_plans') }}" inputmode="numeric" placeholder="premium emoji ID" autocomplete="off">
<button name="a" value="save">💾 Save</button>
<button name="a" value="apply" class="red" onclick="return confirm('Remove every single-product emoji so the ONE emoji is used for all products?')">Save &amp; use for ALL products</button></form></div>{% endblock %}"""

ASSIGN = """{% extends 'base.html' %}{% block body %}<div class="ph"><h1>🗂️ {{ c.name }} &middot; choose products</h1><a class="lk" href="/categories">&larr; Categories</a></div>
<p class="mu" style="margin-top:-6px">Tick every product that should be inside <b>{{ c.name }}</b>, then press the Save button. Unticked products leave this category.</p>
<form method="post"><input type="hidden" name="csrf" value="{{ csrf() }}">
<div class="bar"><label class="chk"><input type="checkbox" id="selall"> Select all</label><span class="mu" id="cnt"></span><input type="search" id="q" placeholder="Search product..." autocomplete="off"></div>
{% for p in rows %}<label class="pick {{ 'sel' if p.cat_id==c.id }}" data-n="{{ p.name|lower }}"><input class="pc" type="checkbox" name="pid" value="{{ p.id }}" {{ 'checked' if p.cat_id==c.id }}><span>{{ p.name }}</span>
<span class="mu">{% if p.cat_id and p.cat_id!=c.id and names.get(p.cat_id) %}now in: {{ names.get(p.cat_id) }}{% elif not p.active %}hidden{% endif %}</span></label>{% endfor %}
{% if not rows %}<div class="card mu">No products yet.</div>{% endif %}
<div class="savebar"><button id="sv">💾 Save</button></div></form>
<script>(function(){var all=document.getElementById('selall'),cnt=document.getElementById('cnt'),q=document.getElementById('q'),sv=document.getElementById('sv');
function rows(){return [].filter.call(document.querySelectorAll('.pick'),function(r){return r.style.display!=='none'})}
function upd(){var n=document.querySelectorAll('.pc:checked').length;cnt.textContent=n+' selected';sv.textContent='Save ('+n+' selected)';
 document.querySelectorAll('.pick').forEach(function(r){r.classList.toggle('sel',r.querySelector('.pc').checked)})}
all.onchange=function(){rows().forEach(function(r){r.querySelector('.pc').checked=all.checked});upd()};
document.querySelectorAll('.pc').forEach(function(c){c.onchange=upd});
q.oninput=function(){var s=q.value.toLowerCase().trim();document.querySelectorAll('.pick').forEach(function(r){r.style.display=r.getAttribute('data-n').indexOf(s)>=0?'':'none'})};upd();})();</script>{% endblock %}"""

PRODUCT = """{% extends 'base.html' %}{% block body %}<h1>📦 {{ p.name }}</h1>
<div class="card"><h3>🔗 Direct link of this product</h3><p class="mu">Share this link anywhere. When a customer taps it, the bot opens and shows THIS product directly (no searching).</p>
{% if plink(p.id) %}<input readonly value="{{ plink(p.id) }}" onclick="this.select()"><button type="button" onclick="var i=this.previousElementSibling;i.select();try{navigator.clipboard.writeText(i.value)}catch(e){document.execCommand('copy')}this.textContent='✅ Copied'">📋 Copy link</button>
{% else %}<p class="no">Bot username not loaded yet - save the Bot Token / start the bot, then refresh.</p>{% endif %}</div>
<div class="card"><h3>📦 Product</h3>{% if p.api_pid %}<p class="mu">Connected to panel product <b>#{{ p.api_pid }}</b> - keys are bought from the panel automatically. Prices follow the Panel API percentages unless you edit a price by hand.</p>{% endif %}<form method="post"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="a" value="edit">
<label>Name</label><input name="name" value="{{ p.name }}"><label>Description</label><input name="descr" value="{{ p.descr }}">
<label>Update group link (Join Telegram button after purchase)</label><input name="link" value="{{ p.link or '' }}" placeholder="https://t.me/yourgroup">
<label>Premium emoji ID for THIS product (empty = use the "all products" emoji)</label><input name="emoji_id" value="{{ p.emoji_id or '' }}" inputmode="numeric" placeholder="premium emoji ID" autocomplete="off">
<label>Category (shown after the customer picks a category in Shop Now)</label><select name="cat_id"><option value="0">- none -</option>{% for c in cats() %}<option value="{{ c.id }}" {{ 'selected' if p.cat_id==c.id }}>{{ c.name }}</option>{% endfor %}</select>
<label>Sort order (small = first)</label><input name="sort" value="{{ p.sort }}">
<label>Visibility</label><select name="active"><option value="1" {{ 'selected' if p.active }}>Visible</option><option value="0" {{ 'selected' if not p.active }}>Hidden</option></select>
<button>💾 Save</button></form>
<form method="post" onsubmit="return confirm('Delete this product, its plans and unsold keys?')"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="a" value="del"><button class="red">🗑️ Delete product</button></form></div>
<div class="card"><h3>💲 Plans (prices in INR)</h3>
<p class="mu">Change any plans you like, then press <b>Save all plans</b> once. Panel API plans whose price you change stop auto-syncing until you press Auto.</p>
<div class="pct"><input id="pv" type="number" min="0" step="any" placeholder="Percent %"><select id="pt"><option value="both">Both prices</option><option value="price">User only</option><option value="rprice">Reseller only</option></select>
<button type="button" class="grn" data-s="1">⬆️ Increase</button><button type="button" class="red" data-s="-1">⬇️ Decrease</button><button type="button" class="sec" id="undo">Undo</button></div><hr>
<form method="post" id="pf"><input type="hidden" name="csrf" value="{{ csrf() }}"><button name="a" value="saveall" style="display:none"></button>
<div class="plans">{% for pl in plans %}{% set i = pl.id %}{% set pp_ = pl.name|pp %}<div class="plan {{ 'oos' if pl.oos }}">
<b>{{ pl.name }}</b> <span class="mu">· sold {{ pl.sold }}{% if pl.api_plan_id %} · cost ₹{{ '%.2f'|format(pl.base_price) }} · API #{{ pl.api_plan_id }} · {{ 'manual price' if pl.manual else 'auto price' }}{% else %} · stock {{ pl.stock }}{% endif %}</span>
<div class="two">{% if pp_ %}<div><label>Duration</label><input name="dur_{{ i }}" value="{{ pp_[0] }}"></div><div><label>Unit</label><select name="unit_{{ i }}"><option value="hours" {{ 'selected' if pp_[1]=='hours' }}>Hours</option><option value="days" {{ 'selected' if pp_[1]=='days' }}>Days</option></select></div>{% else %}<div style="grid-column:1/-1"><label>Name</label><input name="name_{{ i }}" value="{{ pl.name }}"></div>{% endif %}
<div><label>User price ₹</label><input class="pr" data-k="price" name="price_{{ i }}" inputmode="decimal" value="{{ pl.price }}"></div><div><label>Reseller price ₹</label><input class="pr" data-k="rprice" name="rprice_{{ i }}" inputmode="decimal" value="{{ pl.rprice }}"></div>
<div><label>Show in bot</label><select name="active_{{ i }}"><option value="1" {{ 'selected' if pl.active }}>Yes</option><option value="0" {{ 'selected' if not pl.active }}>No</option></select></div><div><label>Stock</label><select name="oos_{{ i }}"><option value="0" {{ 'selected' if not pl.oos }}>In stock</option><option value="1" {{ 'selected' if pl.oos }}>Out of Stock</option></select></div></div>
<a href="/plans/{{ i }}"><button type="button" class="sec">🔑 Keys</button></a>{% if pl.api_plan_id and pl.manual %}<button name="a" value="autoprice:{{ i }}" class="sec">Auto price</button>{% endif %}<button name="a" value="delplan:{{ i }}" class="red" onclick="return confirm('Delete this plan and its unsold keys?')">🗑️</button></div>{% endfor %}</div>
{% if plans %}<div class="savebar"><button name="a" value="saveall" id="sa">💾 Save all plans</button></div>{% else %}<p class="mu">No plans yet. Add them below.</p>{% endif %}</form>
<form method="post" class="row" style="margin-top:10px"><input type="hidden" name="csrf" value="{{ csrf() }}"><button name="a" value="alloos" class="red" onclick="return confirm('Mark ALL plans Out of Stock?')">All Out of Stock</button><button name="a" value="allin" class="grn">All In stock</button></form>
<script>(function(){var f=document.getElementById('pf'),sa=document.getElementById('sa');
function mark(){var n=0;f.querySelectorAll('input,select').forEach(function(x){if(x.type==='hidden')return;var d=x.tagName==='SELECT'?!x.options[x.selectedIndex].defaultSelected:x.value!==x.defaultValue;x.classList.toggle('chg',d);if(d)n++});if(sa)sa.textContent='💾 Save all plans'+(n?' ('+n+' changes)':'')}
f.oninput=mark;f.onchange=mark;
document.querySelectorAll('[data-s]').forEach(function(b){b.onclick=function(){var v=parseFloat(document.getElementById('pv').value),t=document.getElementById('pt').value,s=+b.dataset.s;
if(!(v>0)||(s<0&&v>=100)){alert('Enter a valid percent (decrease must be below 100)');return}
f.querySelectorAll('.pr').forEach(function(x){var n=parseFloat(x.value);if(n>0&&(t==='both'||t===x.dataset.k))x.value=Math.round(n*(100+s*v))/100});mark()}});
document.getElementById('undo').onclick=function(){f.reset();mark()}})();</script></div>
<div class="card"><h3>➕ Add plans</h3><form method="post"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="a" value="addplans">
<div id="rows"></div><button type="button" onclick="addRow()" style="margin:6px 0">➕ Add another plan</button>
<script>function addRow(){var d=document.createElement('div');d.className='row';d.style.cssText='flex-wrap:wrap;gap:6px;margin:8px 0';
d.innerHTML='<input name="dur" type="number" min="1" step="1" placeholder="Duration" style="width:95px;flex:none" required><select name="unit" style="width:95px;flex:none"><option value="hours">Hours</option><option value="days" selected>Days</option></select><input name="uprice" placeholder="User price" style="width:110px;flex:none" required><input name="rprice" placeholder="Reseller price" style="width:125px;flex:none"><button type="button" class="red" style="margin:0" onclick="this.parentNode.remove()">X</button>';
document.getElementById('rows').appendChild(d)}addRow();</script>
<button>💾 Save plans</button></form></div>{% endblock %}"""

PLAN = """{% extends 'base.html' %}{% block body %}<h1>🔑 {{ pl.pname }} · {{ pl.name }}</h1>
<p class="mu"><a class="lk" href="/products/{{ pl.product_id }}">← back to product</a> · Manual keys left: <b>{{ keys_left }}</b></p>
{% if pl.api_plan_id %}<p class="mu">Manual keys are delivered first. When they run out, keys are bought from the panel API automatically.</p>{% endif %}
<div class="card"><h3>🔑 Add keys</h3><form method="post"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="a" value="add">
<label>One key per line (duplicates are skipped)</label><textarea name="keys" rows="8" required></textarea><button>🔑 Add keys</button></form></div>
<div class="card"><h3>🗝️ Unsold keys (first 200)</h3><p class="mu">Change a key and press Save, or delete it.</p>
{% for k in keys %}<form method="post" class="row" style="margin-bottom:8px;flex-wrap:nowrap"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="kid" value="{{ k.id }}">
<input name="code" value="{{ k.code }}" style="font-family:monospace;min-width:0"><button name="a" value="editkey">💾</button><button type="button" class="sec" style="margin:0" data-copy="{{ k.code }}">📋</button><button name="a" value="delkey" class="red" style="margin:0">🗑️</button></form>{% else %}<p class="mu">No unsold keys.</p>{% endfor %}</div>
<div class="card"><h3>♻️ Replace all unsold keys</h3><form method="post" onsubmit="return confirm('Remove all unsold keys and add these instead?')"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="a" value="replaceall">
<textarea name="keys" rows="6" required placeholder="One new key per line"></textarea><button>♻️ Replace all</button></form>
<form method="post" onsubmit="return confirm('Delete ALL unsold keys of this plan?')"><input type="hidden" name="csrf" value="{{ csrf() }}"><button name="a" value="clear" class="red">🗑️ Delete all unsold keys</button></form></div>{% endblock %}"""

DEPOSITS = """{% extends 'base.html' %}{% block body %}<h1>💰 Deposits</h1>
<p>{% for k,l in tabs %}<a class="lk" href="/deposits?s={{ k }}" style="margin-right:12px;{{ 'font-weight:bold' if k==s }}">{{ l }}</a>{% endfor %}</p>
<div class="card tw"><table><tr><th>#</th><th>User</th><th>Amount</th><th>UTR</th><th>Proof</th><th>Status</th><th>Time</th><th></th></tr>
{% for d in rows %}<tr><td>{{ d.id }}</td><td><code>{{ d.user_id }}</code><br><span class="mu">{{ d.name }}</span></td><td>{{ d.symbol }}{{ '%.2f'|format(d.amount) }}</td><td><code>{{ d.utr or '-' }}</code></td>
<td>{% if d.proof %}<a class="lk" target="_blank" href="/proof/{{ d.id }}">view</a>{% else %}-{% endif %}</td><td><span class="bd {{ 'ok' if d.status=='paid' else 'no' if d.status in ('rejected','cancelled') else 'wt' }}">{{ d.status }}</span></td><td>{{ d.created|ts }}</td>
<td>{% if d.status in ('pending','review') %}<form method="post" action="/deposits/{{ d.id }}" class="row"><input type="hidden" name="csrf" value="{{ csrf() }}">
<button name="a" value="ok" style="margin:0" onclick="return confirm('Credit {{ d.symbol }}{{ d.amount }} to user?')">✅ Approve</button><button name="a" value="no" class="red" style="margin:0">❌ Reject</button></form>{% endif %}</td></tr>{% endfor %}</table></div>{% endblock %}"""

ORDERS = """{% extends 'base.html' %}{% block body %}<h1>🧾 Orders</h1><p><a class="lk" href="/orders.csv">Export all as CSV</a></p><form class="row" method="get"><input name="q" value="{{ q }}" placeholder="User ID or order number"><button style="margin:0">🔍 Search</button></form><br>
<div class="card"><div class="row" style="flex-wrap:wrap;margin-bottom:12px"><input type="search" id="kq" placeholder="Search hack, plan, key, date..." style="min-width:180px"><button type="button" id="kall" class="sec" style="margin:0">Copy shown keys</button></div>
<div class="keys">{% for o in rows %}<div class="kc"><div class="top1"><b>{{ o.product }}</b><b class="ok">{{ o.price }}</b></div>
<div class="meta"><span class="bd">⏳ {{ o.plan }}</span><span class="bd">🕒 {{ o.created|dts }}</span></div><div class="mu" style="margin-bottom:8px">User <a class="lk" href="/users/{{ o.user_id }}">{{ o.user_id }}</a></div><code>{{ o.key }}</code><div class="mu" style="margin-top:7px">Order {{ o.order_no }}</div><details style="margin-top:8px"><summary class="mu" style="cursor:pointer">♻️ Replace this key</summary><form method="post" action="/orders/{{ o.order_no }}/key" onsubmit="return confirm('Replace the key and send the new one to the user?')"><input type="hidden" name="csrf" value="{{ csrf() }}"><input name="code" placeholder="New key (empty = take from stock)" style="margin-top:8px"><button>♻️ Replace</button></form></details></div>{% endfor %}</div>
{% if not rows %}<p class="mu">No orders yet.</p>{% endif %}
<script>(function(){var q=document.getElementById('kq');function cards(){return [].slice.call(document.querySelectorAll('.kc'))}
q.oninput=function(){var s=q.value.toLowerCase().trim();cards().forEach(function(c){c.style.display=c.textContent.toLowerCase().indexOf(s)>=0?'':'none'})};
document.getElementById('kall').onclick=function(){var L=cards().filter(function(c){return c.style.display!=='none'}).map(function(c){return c.querySelector('code').textContent.trim()});
if(L.length)copyKeys(L.join(String.fromCharCode(10)),this)}})();</script></div>{% endblock %}"""

BACKUP = """{% extends 'base.html' %}{% block body %}<h1>💾 Backup &amp; Restore</h1>
<div class="card"><h3>📡 Status</h3><p>GitHub backup: <b class="{{ 'ok' if gh else 'no' }}">{{ 'configured' if gh else 'NOT configured' }}</b><br>
Last successful backup: <b>{{ st.last_ok|ts if st.last_ok else 'never' }}</b> {% if st.size %}({{ (st.size/1024)|round(1) }} KB){% endif %}<br>
{% if st.last_err %}<span class="no">Last error: {{ st.last_err }}</span>{% endif %}</p>
{% if not gh %}<p class="mu">Add env vars on Render: <b>GH_TOKEN</b> (fine-grained token, Contents: read &amp; write), <b>GH_REPO</b> (e.g. yourname/rg-backup — keep it PRIVATE). Without it, data is lost when Render restarts.</p>{% endif %}
<form method="post"><input type="hidden" name="csrf" value="{{ csrf() }}"><button name="a" value="now">💾 Backup now</button>
<button name="a" value="send">📤 Send Backup</button></form>
{% if bu %}<p style="margin-top:12px">Sending bot: <code>@{{ bu }}</code></p><a href="https://t.me/{{ bu }}?start=backup" target="_blank" rel="noopener"><button type="button" class="sec" style="margin:0">▶️ Open bot and press Start</button></a>{% endif %}
<p class="mu">"Send Backup" makes a backup and sends the file to the Chat ID saved below.</p></div>
<div class="card"><h3>⏱ Auto Backup Timer</h3>
<p>Status: <b class="{{ 'ok' if ac.on else 'no' }}">{{ 'ON' if ac.on else 'OFF' }}</b>
{% if ac.on and ac.chat %} &middot; every <b>{{ ac.hours }}</b> hour(s) &rarr; <code>{{ ac.chat }}</code>{% endif %}<br>
{% if ac.on and ac.next %}Next auto backup: <b>{{ ac.next|ts }}</b><br>{% endif %}
{% if ac.last %}Last auto backup: <b>{{ ac.last|ts }}</b><br>{% endif %}
{% if st.auto_err %}<span class="no">Auto backup error: {{ st.auto_err }} (retrying every 5 min)</span>{% endif %}</p>
<form method="post"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="a" value="auto">
<label>Chat ID (user, group or channel)</label><input name="chat" value="{{ ac.chat }}" placeholder="e.g. 123456789 or -1001234567890" required>
<label>Send a backup every (hours)</label><input name="hours" value="{{ ac.hours }}" placeholder="e.g. 1, 6, 12, 24, 0.5" required>
<label><input type="checkbox" name="on" value="1" {{ 'checked' if ac.on else '' }}> Turn automatic backup ON</label>
<button>💾 Save</button></form>
<p class="mu">A personal Chat ID needs you to press /start on the bot first. For a group or channel, add the bot there (channel: as admin). Minimum 0.25 hour (15 min). First backup is sent within a minute after you turn it ON.</p></div>
<div class="card"><h3>⬇️ Download</h3><a class="lk" href="/backup/download">Download database file (.db.gz)</a><p class="mu">This saves the file on this phone only. To get it in Telegram, use Send Backup.</p></div>
<div class="card"><h3>♻️ Restore</h3><p class="mu">Upload a .db or .db.gz backup. This REPLACES all current data.</p>
<form method="post" enctype="multipart/form-data" onsubmit="return confirm('Replace ALL current data with this backup?')"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="a" value="restore">
<input type="file" name="f" required><button class="red">♻️ Restore</button></form></div>{% endblock %}"""

BROADCAST = """{% extends 'base.html' %}{% block body %}<h1>📣 Broadcast</h1>
<div class="card"><form method="post"><input type="hidden" name="csrf" value="{{ csrf() }}">
<label>Message (Telegram HTML allowed: &lt;b&gt;bold&lt;/b&gt;, &lt;i&gt;italic&lt;/i&gt;, &lt;code&gt;code&lt;/code&gt;)</label><textarea name="text" rows="7" required></textarea>
<label>Send to</label><select name="to"><option value="me">Only me (test)</option><option value="all">All verified users</option></select>
<button>📤 Send</button></form>{% if last %}<p class="mu">Last broadcast: {{ last }}</p>{% endif %}</div>{% endblock %}"""

PAYMENTS = '{% extends \'base.html\' %}{% block body %}<h1>💳 QR / Manual Payments</h1><form class="row" method="get" action="/payments"><input name="q" value="{{ qs }}" placeholder="Search order ID / txn ID / user ID / name"><button style="margin:0">🔍 Search</button></form><br>\n<p>{% for k,l in tabs %}<a class="lk" href="/payments?s={{ k }}" style="margin-right:12px;{{ \'font-weight:bold\' if k==s }}">{{ l }}</a>{% endfor %}</p>\n<div class="card tw"><table><tr><th>Order ID</th><th>User</th><th>Method</th><th>For</th><th>Amount</th><th>Txn ID</th><th>Proof</th><th>Status</th><th>Time</th><th></th></tr>\n{% for p in rows %}<tr><td><code>{{ p.pay_no }}</code></td><td><code>{{ p.user_id }}</code><br><span class="mu">{{ p.name }}</span></td><td>{{ p.method }}</td><td>{{ p.title }}</td><td>{{ p.symbol }}{{ \'%.2f\'|format(p.amount) }}</td><td><code>{{ p.txn or \'-\' }}</code></td>\n<td>{% if p.proof %}<a class="lk" target="_blank" href="/payproof/{{ p.pay_no }}">view</a>{% else %}-{% endif %}</td>\n<td><span class="bd {{ \'ok\' if p.status==\'paid\' else \'no\' if p.status in (\'cancelled\',\'rejected\') else \'wt\' }}">{{ p.status }}</span></td><td>{{ p.created|ts }}</td>\n<td>{% if p.status in (\'pending\',\'expired\',\'review\') %}<form method="post" action="/payments/{{ p.pay_no }}" class="row"><input type="hidden" name="csrf" value="{{ csrf() }}">\n<button name="a" value="ok" style="margin:0" onclick="return confirm(\'Mark as PAID and deliver to the user?\')">✅ Approve</button><button name="a" value="no" class="red" style="margin:0">❌ Reject</button></form>{% endif %}</td></tr>{% endfor %}</table></div>{% endblock %}'
COUPONS = '{% extends \'base.html\' %}{% block body %}<h1>🎟️ Coupons</h1>\n<div class="card"><h3>🎟️ Create coupon</h3><p class="mu">A coupon gives a discount on one purchase. Each user can use a coupon once.</p>\n<form method="post"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="a" value="add">\n<label>Code (letters/numbers)</label><input name="code" required placeholder="RG50">\n<label>Type</label><select name="kind"><option value="percent">Percent off (%)</option><option value="flat">Flat off (INR)</option></select>\n<label>Value</label><input name="value" required placeholder="10">\n<label>Max total uses (0 = unlimited)</label><input name="max_uses" value="0">\n<label>Valid for days (0 = no expiry)</label><input name="days" value="0"><button>🎟️ Create coupon</button></form></div>\n<div class="card tw"><table><tr><th>Code</th><th>Discount</th><th>Used</th><th>Expires</th><th>Status</th><th></th></tr>\n{% for c in rows %}<tr><td><b>{{ c.code }}</b></td><td>{{ (c.value|string + \'%\') if c.kind==\'percent\' else (\'₹\' + c.value|string) }}</td><td>{{ c.used }} / {{ c.max_uses or \'∞\' }}</td>\n<td>{{ c.expires|ts if c.expires else \'never\' }}</td><td>{{ \'Active\' if c.active else \'Off\' }}</td>\n<td><form method="post" class="row"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="code" value="{{ c.code }}">\n<button name="a" value="toggle" style="margin:0">{{ \'Turn off\' if c.active else \'Turn on\' }}</button><button name="a" value="del" class="red" style="margin:0" onclick="return confirm(\'Delete coupon?\')">🗑️ Delete</button></form></td></tr>{% endfor %}</table></div>{% endblock %}'
PAYPAGE = '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">\n<title>{{ shop }} · Payment</title><style>\n*{box-sizing:border-box}body{margin:0;min-height:100vh;background:radial-gradient(circle at 50% -10%,#1b2a4a 0,#0a0e17 55%);color:#eaf0ff;font-family:system-ui,Segoe UI,Roboto,sans-serif;display:flex;justify-content:center;padding:18px}\n.card{width:100%;max-width:410px;background:#111827;border:1px solid #223049;border-radius:20px;padding:22px;box-shadow:0 20px 60px #0008;align-self:flex-start;margin-top:10px}\n.top{display:flex;align-items:center;justify-content:space-between;margin-bottom:14px}.shop{font-weight:700;font-size:16px}.sec{font-size:12px;color:#7ee0a0;background:#12301f;padding:4px 10px;border-radius:99px}\n.amt{text-align:center;margin:10px 0 4px;font-size:38px;font-weight:800}.sub{text-align:center;color:#8b96b3;font-size:13px;margin-bottom:14px}\n.qr{background:#fff;border-radius:16px;padding:14px;width:240px;height:240px;margin:0 auto;display:flex;align-items:center;justify-content:center}.qr svg{width:100%;height:100%}\n.row{display:flex;justify-content:space-between;gap:10px;padding:10px 0;border-bottom:1px solid #1d2940;font-size:14px}.row span:first-child{color:#8b96b3}.row b{text-align:right;word-break:break-all}\n.btn{display:block;text-align:center;text-decoration:none;background:#3b82f6;color:#fff;padding:13px;border-radius:12px;font-weight:600;margin-top:16px}.btn.g{background:#16a34a}\n.wait{display:flex;align-items:center;justify-content:center;gap:10px;margin-top:16px;color:#ffd166;font-size:14px}.dot{width:10px;height:10px;border-radius:50%;background:#ffd166;animation:p 1s infinite}@keyframes p{50%{opacity:.25}}\n.tm{text-align:center;color:#8b96b3;font-size:13px;margin-top:8px}.ok{width:84px;height:84px;border-radius:50%;background:#16a34a;margin:6px auto 14px;display:flex;align-items:center;justify-content:center;animation:pop .5s}\n@keyframes pop{0%{transform:scale(.3);opacity:0}100%{transform:scale(1);opacity:1}}.ok svg{width:46px;height:46px}.big{text-align:center;font-size:22px;font-weight:800}.bad{background:#dc2626}\n.mu{color:#8b96b3;font-size:12px;text-align:center;margin-top:14px}\n</style></head><body><div class="card">\n<div class="top"><div class="shop">{{ shop }}</div><div class="sec">🔒 Secure UPI</div></div>\n{% if p.status == \'paid\' %}\n<div class="ok"><svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7"/></svg></div>\n<div class="big">Payment Successful</div><div class="sub">{{ sym }}{{ \'%.2f\'|format(p.pay_amount or p.amount) }} received</div>\n<div class="row"><span>Order ID</span><b>{{ p.pay_no }}</b></div>\n<div class="row"><span>Transaction ID</span><b>{{ p.txn or \'-\' }}</b></div>\n<div class="row"><span>{{ \'Wallet\' if p.kind==\'topup\' else \'Item\' }}</span><b>{{ \'Recharge added to wallet\' if p.kind==\'topup\' else (\'Reseller unlocked + wallet credit\' if p.kind==\'reseller\' else p.title) }}</b></div>\n<div class="row"><span>Paid on</span><b>{{ p.paid_at|ts }} IST</b></div>\n<div class="row"><span>Status</span><b style="color:#4ade80">SUCCESS</b></div>\n<p class="sub" style="margin-top:14px">{{ \'Your wallet balance is updated.\' if p.kind==\'topup\' else (\'You are a Reseller now. Check Telegram.\' if p.kind==\'reseller\' else \'Your key has been sent in Telegram.\') }}</p>\n{% if bot_user %}<a class="btn g" href="https://t.me/{{ bot_user }}">Back to Telegram</a>{% endif %}\n{% elif p.status in (\'expired\',\'cancelled\') %}\n<div class="ok bad"><svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="3.2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg></div>\n<div class="big">Payment {{ \'Expired\' if p.status==\'expired\' else \'Cancelled\' }}</div><div class="sub">Order {{ p.pay_no }}<br>If you already paid, it will be added automatically.</div>\n{% if bot_user %}<a class="btn" href="https://t.me/{{ bot_user }}">Back to Telegram</a>{% endif %}\n{% else %}\n<div class="amt">{{ sym }}{{ \'%.2f\'|format(p.pay_amount or p.amount) }}</div><div class="sub">{{ p.title }}</div>\n<div class="qr">{{ qr|safe if qr else \'QR not available\' }}</div>\n<div class="tm">Expires in <b id="t">--:--</b></div>\n<div class="wait"><span class="dot"></span> Waiting for payment…</div>\n{% if p.upi_uri %}<a class="btn" href="{{ p.upi_uri }}">Pay with UPI App</a>{% elif p.pay_url %}<a class="btn" href="{{ p.pay_url }}">Open payment link</a>{% endif %}\n<div class="row" style="margin-top:14px"><span>Order ID</span><b>{{ p.pay_no }}</b></div>\n<p class="mu">Scan with PhonePe, Google Pay, Paytm or any UPI app.<br>Do not close this page — it updates automatically.</p>\n<script>var left={{ left }};function f(){var m=Math.floor(left/60),s=left%60;document.getElementById(\'t\').textContent=(m<10?\'0\':\'\')+m+\':\'+(s<10?\'0\':\'\')+s;if(left<=0){location.reload();return}left--}f();setInterval(f,1000);\nsetInterval(function(){fetch(\'status\').then(function(r){return r.json()}).then(function(j){if(j.status!==\'pending\')location.reload()}).catch(function(){})},3000);</script>\n{% endif %}\n</div></body></html>'

CATS = """{% extends 'base.html' %}{% block body %}<h1>🗂️ Categories</h1>
<div class="card"><p class="mu">When you add categories, <b>Shop Now</b> first shows the category buttons (e.g. NON ROOT PANEL, ROOT PANEL, iPHONE PANEL, PC PANEL, FF GUILD GLORY ...).
The customer taps a category and sees only the products of that category. Make as many categories as you want. Assign a product to a category in
<a class="lk" href="/products">Products</a> (drop-down in the list). Products with no category appear under the "other" button. No categories = Shop Now shows all products like before.</p>
<form method="post" action="/categories/preview" style="display:inline"><input type="hidden" name="csrf" value="{{ csrf() }}"><button>Send category screen + shop to my Telegram</button></form></div>
<div class="card"><h3>➕ Add category</h3><form method="post"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="a" value="add">
<label>Name (button text)</label><input name="name" required placeholder="e.g. NON ROOT PANEL">
<label>Normal emoji (optional - turns premium automatically if it has a premium ID)</label><input name="emoji" placeholder="e.g. 📱">
<label>Premium emoji ID for the button (optional - wins over the normal emoji)</label><input name="eid" inputmode="numeric" placeholder="premium emoji ID" autocomplete="off">
<label>Sort order (small = first)</label><input name="sort" value="0"><button>➕ Add category</button></form></div>
<div class="card tw"><h3>🗂️ Your categories</h3><table><tr><th>Name</th><th>Emoji</th><th>Premium ID</th><th>Sort</th><th>Show</th><th>Products</th><th></th></tr>
{% for c in rows %}{% set fid = 'catf' ~ c.id %}<tr>
<td><input form="{{ fid }}" name="name" value="{{ c.name }}" style="min-width:150px"></td><td><input form="{{ fid }}" name="emoji" value="{{ c.emoji }}" style="width:60px"></td>
<td><input form="{{ fid }}" name="eid" value="{{ c.eid }}" inputmode="numeric" style="min-width:150px" autocomplete="off"></td><td><input form="{{ fid }}" name="sort" value="{{ c.sort }}" style="width:60px"></td>
<td><select form="{{ fid }}" name="active"><option value="1" {{ 'selected' if c.active }}>Yes</option><option value="0" {{ 'selected' if not c.active }}>No</option></select></td><td>{{ c.nprod }}</td>
<td style="white-space:nowrap"><form id="{{ fid }}" method="post" style="display:inline;margin:0"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="cid" value="{{ c.id }}"><button name="a" value="save" style="margin:0">💾 Save</button> <a href="/categories/{{ c.id }}/assign"><button type="button" class="grn" style="margin:0">Products</button></a> <button name="a" value="del" class="red" style="margin:0" onclick="return confirm('Delete this category? Its products are kept (they move to the other button).')">X</button></form></td></tr>{% endfor %}
{% if not rows %}<tr><td colspan="7" class="mu">No category yet.</td></tr>{% endif %}</table></div>
<div class="card"><h3>📝 Category screen text</h3><form method="post"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="a" value="text">
<label>Title (empty = shop name)</label><input name="cat_title" value="{{ gs('cat_title') }}" placeholder="{{ gs('shop_name') }}">
<label>Lines under the title (one per line)</label><textarea name="cat_text" rows="4">{{ gs('cat_text') }}</textarea>
<p class="mu"><b>Premium emoji in the lines:</b> type a normal emoji - if it has a premium ID in rgbot_run.py it becomes premium automatically. Or write <code>🔥{6141106778563158041}</code> (emoji + <b>{premium ID}</b>) for any premium emoji you want.</p>
<label>Button name for products without a category</label><input name="cat_other_name" value="{{ gs('cat_other_name') }}">
<button>💾 Save text</button></form></div>{% endblock %}"""
NEWPRODUCT = '{% extends \'base.html\' %}{% block body %}<h1>➕ Add product</h1>\n<div class="card"><form method="post"><input type="hidden" name="csrf" value="{{ csrf() }}">\n<label>Product name</label><input name="name" required placeholder="e.g. Br Mods Pc Emulator">\n<label>Update group link (Join Telegram button after purchase) - optional</label><input name="link" placeholder="https://t.me/yourgroup">\n<label>Premium emoji ID for this product - optional</label><input name="emoji_id" inputmode="numeric" placeholder="premium emoji ID">\n<label>Category - optional</label><select name="cat_id"><option value="0">- none -</option>{% for c in cats() %}<option value="{{ c.id }}">{{ c.name }}</option>{% endfor %}</select>\n<h3>💲 Plans</h3><p class="mu">Duration + Hours/Days, then User price and Reseller price (INR). Press <b>+ Add another plan</b> for more. Reseller price empty = same as user price.</p>\n<div id="rows"></div><button type="button" onclick="addRow()" style="margin:6px 0">➕ Add another plan</button>\n<script>function addRow(){var d=document.createElement(\'div\');d.className=\'row\';d.style.cssText=\'flex-wrap:wrap;gap:6px;margin:8px 0\';\nd.innerHTML=\'<input name="dur" type="number" min="1" step="1" placeholder="Duration" style="width:95px;flex:none" required><select name="unit" style="width:95px;flex:none"><option value="hours">Hours</option><option value="days" selected>Days</option></select><input name="uprice" placeholder="User price" style="width:110px;flex:none" required><input name="rprice" placeholder="Reseller price" style="width:125px;flex:none"><button type="button" class="red" style="margin:0" onclick="this.parentNode.remove()">X</button>\';\ndocument.getElementById(\'rows\').appendChild(d)}addRow();</script>\n<button>💾 Save product</button></form></div>{% endblock %}'
FIND = '{% extends \'base.html\' %}{% block body %}<h1>🔎 Find order</h1>\n<form class="row" method="get"><input name="q" value="{{ q }}" placeholder="Order ID (ORD… / WAL…), transaction ID or user ID" autofocus><button style="margin:0">🔎 Find user</button></form><br>\n{% if q and not hits %}<div class="card">Nothing found for <b>{{ q }}</b>.</div>{% endif %}\n{% for h in hits %}<div class="card"><h3>{{ h.kind }}</h3>\n<p><b>Order ID:</b> {{ h.ref }}</p>\n{% for k, v in h.info %}<p class="mu">{{ k }}: <b>{{ v }}</b></p>{% endfor %}\n<p><b>User:</b> {{ h.uname or \'-\' }} · <b>ID:</b> {{ h.uid }} · <b>Username:</b> {{ (\'@\' + h.username) if h.username else \'-\' }}<br><b>Phone:</b> {{ h.phone or \'-\' }} · <b>Wallet:</b> ₹{{ \'%.2f\'|format(h.balance) }}</p>\n<a class="lk" href="/users?q={{ h.uid }}">Open user</a></div>{% endfor %}{% endblock %}'
PANEL = '{% extends \'base.html\' %}{% block body %}<h1>🔌 Panel API</h1>\n<div class="card"><h3>🔌 1. Connect to your panel</h3>\n<p class="mu">Paste the API token of your main website and press <b>Save &amp; Connect</b>. You can change the token or the server URL any time.</p>\n<form method="post" action="/panel/connect"><input type="hidden" name="csrf" value="{{ csrf() }}">\n<label>Server URL</label><input name="panel_url" value="{{ gs(\'panel_url\') }}" placeholder="Paste your panel link here" autocomplete="off">\n<label>API token</label><input name="panel_token" value="{{ gs(\'panel_token\') }}" autocomplete="off" placeholder="paste API token">\n<button>🔗 Save &amp; Connect</button> <button type="submit" formaction="/panel/balance">💰 Check Balance</button>\n<a class="lk" href="/panel/products"><button type="button">📦 Show Products</button></a></form>\n<p class="mu">Status: <b class="{{ \'ok\' if gs(\'panel_connected\')==\'1\' else \'no\' }}">{{ \'Connected\' if gs(\'panel_connected\')==\'1\' else (\'Token saved - press Save & Connect\' if gs(\'panel_token\') else \'Not connected\') }}</b></p></div>\n<div class="card"><h3>💹 2. Your prices (percentage on the panel price)</h3>\n<p class="mu">Every product you add gets its prices automatically: <b>panel price + your %</b>. Change the % and press <b>Save &amp; apply</b> - all products are updated at once, no need to edit each price.</p>\n<form method="post" action="/panel/markup"><input type="hidden" name="csrf" value="{{ csrf() }}">\n<label>Reseller % (reseller price = panel price + this %)</label><input name="mk_reseller" value="{{ rp }}">\n<label>User % (user price = panel price + this %)</label><input name="mk_user" value="{{ up }}">\n<p class="mu">Example: panel price ₹100 &rarr; reseller <b>₹{{ \'%.2f\'|format(ex_r) }}</b> &middot; user <b>₹{{ \'%.2f\'|format(ex_u) }}</b></p>\n<button name="a" value="save">Save %</button>\n<button name="a" value="apply" class="red" onclick="return confirm(\'Recalculate the price of ALL panel products with these percentages? Prices you edited by hand are overwritten too.\')">Save &amp; apply to ALL products</button></form></div>\n<div class="card"><h3>📦 3. Your panel products</h3>\n<p class="mu">In the shop: <b>{{ np }}</b> panel product(s), <b>{{ nl }}</b> plan(s). Press <b>Show Products</b> above to see everything on your panel and add the ones you want (or all).</p>\n<form method="post" action="/panel/auto"><input type="hidden" name="csrf" value="{{ csrf() }}">\n<label>Auto price sync (keeps panel prices up to date, then applies your %)</label>\n<select name="panel_autosync"><option value="1" {{ \'selected\' if gs(\'panel_autosync\')!=\'0\' }}>ON</option><option value="0" {{ \'selected\' if gs(\'panel_autosync\')==\'0\' }}>OFF</option></select>\n<label>Sync every (minutes, 5 - 1440)</label><input name="panel_sync_min" value="{{ gs(\'panel_sync_min\') }}">\n<button>💾 Save</button> <button type="submit" formaction="/panel/sync">🔄 Sync prices now</button></form>\n<p class="mu">Last sync: {{ (gs(\'panel_last_sync\')|int)|ts if gs(\'panel_last_sync\')|int else \'never\' }}</p></div>{% endblock %}'
PANELPROD = """{% extends 'base.html' %}{% block body %}<div class="ph"><h1>🔌 Panel products</h1><a href="/panel/products"><button type="button" style="margin:0">🔄 Refresh</button></a></div>
<p class="mu"><a class="lk" href="/panel">&larr; back to Panel API</a> &middot; Percentages now: reseller <b>+{{ rp }}%</b>, user <b>+{{ up }}%</b> &middot; Every time you open or refresh this page the list is read fresh from your panel.</p>
<form method="post" action="/panel/add" id="pf"><input type="hidden" name="csrf" value="{{ csrf() }}">
<div class="chips"><button type="button" class="chip on" data-m="all">All <b>{{ rows|length }}</b></button><button type="button" class="chip" data-m="new">🆕 New <b>{{ n_new }}</b></button><button type="button" class="chip" data-m="added">✅ Added <b>{{ rows|length - n_new }}</b></button></div>
<div class="bar"><label class="chk"><input type="checkbox" id="selall"> Select all</label><span class="mu" id="cnt">0 selected</span>
<input type="search" id="q" placeholder="Search product..." autocomplete="off">
<select name="cat_id"><option value="0">Category for new products...</option>{% for c in cats() %}<option value="{{ c.id }}">{{ c.name }}</option>{% endfor %}</select>
<button name="a" value="selected">➕ Add selected</button><button name="a" value="allnew" class="grn" onclick="return confirm('Add all {{ n_new }} NEW product(s) to your shop?')">➕ Add all NEW</button></div>
{% for r in rows %}<div class="card pcard" data-n="{{ r.name|lower }}" data-new="{{ 0 if r.added else 1 }}"><label style="margin:0;color:var(--tx);font-size:15px"><input class="pc" type="checkbox" name="pid" value="{{ r.id }}" style="width:auto"> <b>{{ r.name }}</b> <span class="mu">(panel #{{ r.id }})</span> {% if r.added %}<span class="bd ok">Added</span>{% else %}<span class="bd" style="background:#f59e0b;color:#111">🆕 NEW</span>{% endif %}</label>
<div class="tw"><table><tr><th>Plan</th><th>Panel price</th><th>Reseller price</th><th>User price</th></tr>
{% for pl in r.plans %}<tr><td>{{ pl.name }}</td><td>₹{{ '%.2f'|format(pl.base) }}</td><td>₹{{ '%.2f'|format(pl.res) }}</td><td>₹{{ '%.2f'|format(pl.usr) }}</td></tr>{% endfor %}</table></div></div>{% endfor %}
{% if not rows %}<div class="card">No products found on the panel.</div>{% endif %}</form>
<script>(function(){var q=document.getElementById('q'),all=document.getElementById('selall'),cnt=document.getElementById('cnt'),mode='all';
function cards(){return [].slice.call(document.querySelectorAll('.pcard'))}
function vis(){return cards().filter(function(c){return c.style.display!=='none'})}
function upd(){cnt.textContent=document.querySelectorAll('.pc:checked').length+' selected'}
function apply(){var s=q.value.toLowerCase().trim();cards().forEach(function(c){var n=c.getAttribute('data-new')==='1';var ok=c.getAttribute('data-n').indexOf(s)>=0&&(mode==='all'||(mode==='new'&&n)||(mode==='added'&&!n));c.style.display=ok?'':'none'})}
q.oninput=apply;q.onkeydown=function(e){if(e.key==='Enter')e.preventDefault()};
all.onchange=function(){vis().forEach(function(c){c.querySelector('.pc').checked=all.checked});upd()};
document.querySelectorAll('.pc').forEach(function(c){c.onchange=upd});
document.querySelectorAll('.chip[data-m]').forEach(function(b){b.onclick=function(){mode=b.getAttribute('data-m');document.querySelectorAll('.chip[data-m]').forEach(function(x){x.classList.toggle('on',x===b)});apply()}});
})();</script>{% endblock %}"""
BOTCFG = """{% extends 'base.html' %}{% block body %}<h1>🤖 Bot Token &amp; Admin</h1>
<div class="card"><h3>📡 Status</h3><p>Bot: <b class="{{ 'ok' if running else 'no' }}">{{ status }}</b></p>
<p class="mu">Telegram bot token: <b>{{ tok }}</b> &nbsp;·&nbsp; Admin ID: <b>{{ admin }}</b></p></div>
<div class="card"><h3>🔐 1) Bot token</h3><p class="mu">Token leaked or regenerated in @BotFather? Paste the NEW token here and press the button - the bot restarts on the new token at once, no redeploy and no code change. The old token stops working.</p>
<form method="post" action="/botcfg/token"><input type="hidden" name="csrf" value="{{ csrf() }}"><label>New bot token</label><input name="token" placeholder="123456789:AAxxxxxxxx" autocomplete="off" required>
<button>Save &amp; run bot with this token</button></form></div>
<div class="card"><h3>🆔 2) Admin ID</h3><p class="mu">The Telegram user ID of the admin (gets all alerts, can use /find etc). Send /start to @userinfobot to see an ID.</p>
<form method="post" action="/botcfg/admin"><input type="hidden" name="csrf" value="{{ csrf() }}"><label>Admin Telegram ID</label><input name="admin_id" value="{{ admin }}" inputmode="numeric" required>
<button>💾 Save admin ID</button></form></div>
<div class="card"><h3>🏷️ 3) Bot name</h3><p class="mu">Shop name = the title in the main menu. Tick the box to also change the name shown on the bot's Telegram profile.</p>
<form method="post" action="/botcfg/name"><input type="hidden" name="csrf" value="{{ csrf() }}"><label>Bot / shop name</label><input name="shop_name" value="{{ gs('shop_name') }}" required>
<label style="display:block;margin:8px 0"><input type="checkbox" name="tg" value="1" style="width:auto"> Also change the Telegram profile name of the bot</label>
<button>💾 Save name</button></form></div>{% endblock %}"""

TG_LOGIN = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ gs('shop_name') }} Admin</title><script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>body{margin:0;background:#090b11;color:#e9edf8;font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;text-align:center}
.c{padding:24px}.s{width:38px;height:38px;border:4px solid #222b41;border-top-color:#6366f1;border-radius:50%;margin:0 auto 14px;animation:r 1s linear infinite}@keyframes r{to{transform:rotate(360deg)}}
a{color:#8b9cff}</style></head><body><div class="c"><div class="s" id="sp"></div><div id="m">Signing in…</div></div>
<script>
(function(){var m=document.getElementById('m'),sp=document.getElementById('sp');
function fail(t){sp.style.display='none';m.innerHTML='🚫 '+t+'<br><br><a href="/login">Login with username &amp; password</a>'}
try{var w=window.Telegram&&Telegram.WebApp;if(!w||!w.initData){fail('Open this page from the bot (/website).');return}
w.ready();w.expand&&w.expand();
fetch('/tg-auth',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({d:w.initData})})
.then(function(r){return r.json()}).then(function(j){if(j.ok){var nx=new URLSearchParams(location.search).get('next')||'/';if(nx.charAt(0)!=='/'||nx.charAt(1)==='/')nx='/';location.replace(nx)}else{fail(j.err||'Not allowed.')}})
.catch(function(){fail('Network error. Try again.')})}catch(e){fail('Error. Try again.')}})();
</script></body></html>"""

LOGIN_WAIT = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Waiting for approval</title><style>body{margin:0;background:#090b11;color:#e9edf8;font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;text-align:center}
.c{max-width:340px;padding:28px;background:#131826;border:1px solid #222b41;border-radius:16px}.s{width:42px;height:42px;border:4px solid #222b41;border-top-color:#fbbf24;border-radius:50%;margin:0 auto 16px;animation:r 1s linear infinite}
@keyframes r{to{transform:rotate(360deg)}}a{color:#8b9cff}small{color:#8a94ae}</style></head><body><div class="c"><div class="s" id="sp"></div>
<h3 id="t" style="margin:0 0 8px">Waiting for owner approval</h3><div id="m"><small>A device alert was sent to the owner on Telegram. Please wait…</small></div></div>
<script>
var r={{ rid|tojson }};
function tick(){fetch('/login/status?r='+encodeURIComponent(r),{cache:'no-store'}).then(function(x){return x.json()}).then(function(j){
if(j.st==='ok'){location.replace('/')}
else if(j.st==='no'){location.replace('/login')}
else if(j.st==='wait'){setTimeout(tick,2000)}
else{document.getElementById('sp').style.display='none';document.getElementById('t').textContent='Request expired';
document.getElementById('m').innerHTML='<a href="/login">Back to login</a>'}}).catch(function(){setTimeout(tick,3000)})}
tick();
</script></body></html>"""

BANNED_PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ACCESS BLOCKED</title><style>body{margin:0;background:#7f0d0d;color:#fff;font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;text-align:center;animation:p 1.2s ease-in-out infinite}
@keyframes p{0%,100%{background:#7f0d0d}50%{background:#c81e1e}}.c{padding:28px;max-width:380px}h1{font-size:30px;margin:10px 0}.i{font-size:64px}</style></head>
<body><div class="c"><div class="i">🚨</div><h1>🚫 ACCESS BLOCKED</h1><p>This device has been <b>banned</b>.<br>The owner denied this login attempt.</p></div></body></html>"""

RGAPIADM = """{% extends 'base.html' %}{% block body %}<div class="ph"><h1>🔑 API</h1><span class="mu">{{ on|length }} active</span></div>
<div class="card"><h3>🎨 API button &amp; page text</h3>
<form method="post" action="/rgapi-admin/style"><input type="hidden" name="csrf" value="{{ csrf() }}">
<label>Bot button name</label><input name="api_btn_text" maxlength="40" value="{{ gs('api_btn_text') }}" placeholder="API System">
<label>Bot button colour</label><select name="api_btn_color">{% for v,n in [('primary','Blue'),('success','Green'),('danger','Red'),('plain','Default')] %}<option value="{{ v }}" {{ 'selected' if (gs('api_btn_color') or 'primary')==v }}>{{ n }}</option>{% endfor %}</select>
<label>Button premium emoji ID (optional)</label><input name="api_btn_emoji" inputmode="numeric" value="{{ gs('api_btn_emoji') }}">
<label>API page title</label><input name="api_title" maxlength="30" value="{{ gs('api_title') }}" placeholder="API">
<label>Docs tab name</label><input name="api_docs_title" maxlength="30" value="{{ gs('api_docs_title') }}" placeholder="API Docs">
<label>Your own text at the top of the docs</label><textarea name="api_docs_note" rows="5" style="font-family:inherit">{{ gs('api_docs_note') }}</textarea>
<button>💾 Save</button></form></div>
<div class="card"><h3>📘 API docs &amp; Python files</h3><p>Server URL <code>{{ public_url() }}</code></p><a href="/rgapi/download/api-docs.md"><button type="button">⬇️ Docs</button></a> <a href="/rgapi/download/rgapi_client.py"><button type="button" class="sec">⬇️ Python client</button></a> <a href="/rgapi/download/example_bot.py"><button type="button" class="sec">⬇️ Example bot</button></a></div>
<div class="card"><h3>🔑 Give a user / reseller API access</h3>
<p class="mu">Search by Telegram (chat) ID, name, @username or phone number, then press <b>Turn ON</b>. He gets an <b>API System</b> button in My Profile (above Back). His bot connects with: <b>Server URL</b> <code>{{ public_url() }}</code> + his <b>API token</b>.</p>
<form class="row" method="get"><input name="q" value="{{ q }}" placeholder="Chat ID / name / phone / @username" autofocus><button style="margin:0">🔍 Search</button></form>
{% if q %}<div class="tw"><table><tr><th>ID</th><th>Name</th><th>Phone</th><th>Account</th><th>API</th><th></th></tr>
{% for u in found %}<tr><td><a class="lk" href="/users/{{ u.id }}"><code>{{ u.id }}</code></a></td><td><b>{{ u.name }}</b>{% if u.username %}<br><span class="mu">@{{ u.username }}</span>{% endif %}</td><td>{{ u.phone or '-' }}</td><td>{{ u.role }}</td>
<td><span class="bd {{ 'ok' if u.api_on else 'no' }}">{{ 'ON' if u.api_on else 'OFF' }}</span></td>
<td><form method="post" action="/users/{{ u.id }}" style="margin:0"><input type="hidden" name="csrf" value="{{ csrf() }}">{% if u.api_on %}<button name="a" value="rgapi_off" class="red" style="margin:0">⏸️ Turn OFF</button>{% else %}<button name="a" value="rgapi_on" style="margin:0">▶️ Turn ON</button>{% endif %}</form></td></tr>{% endfor %}
{% if not found %}<tr><td colspan="6" class="mu">Nobody found.</td></tr>{% endif %}</table></div>{% endif %}</div>
<div class="card"><h3>✅ Users with API ON</h3><div class="tw"><table><tr><th>ID</th><th>Name</th><th>Account</th><th>Balance</th><th>API orders</th><th>API spent</th><th>Last used</th><th></th></tr>
{% for u in on %}<tr><td><a class="lk" href="/users/{{ u.id }}#rgapi"><code>{{ u.id }}</code></a></td><td><b>{{ u.name }}</b>{% if u.username %}<br><span class="mu">@{{ u.username }}</span>{% endif %}</td><td>{{ u.role }}</td><td>{{ u.symbol }}{{ '%.2f'|format(u.balance) }}</td><td>{{ u.api_orders }}</td><td>{{ u.symbol }}{{ '%.2f'|format(u.api_spent) }}</td>
<td>{{ u.api_last|dts if u.api_last else 'never' }}{% if u.api_ip %}<br><span class="mu">{{ u.api_ip }}</span>{% endif %}</td>
<td><form method="post" action="/users/{{ u.id }}" style="margin:0"><input type="hidden" name="csrf" value="{{ csrf() }}"><button name="a" value="rgapi_off" class="red" style="margin:0">⏸️ Turn OFF</button></form></td></tr>{% endfor %}
{% if not on %}<tr><td colspan="8" class="mu">Nobody yet. Search a user above and turn API ON.</td></tr>{% endif %}</table></div></div>{% endblock %}"""

ADMINSPG = """{% extends 'base.html' %}{% block body %}<div class="ph"><h1>👥 Admins</h1><span class="mu">{{ ids|length + 1 }} total</span></div>
<div class="card"><h3>👑 Owner</h3><p class="mu">The main admin (set when the bot was made). Cannot be removed here.</p><b><code>{{ owner }}</code></b> <span class="mu">{{ owner_name }}</span></div>
<div class="card"><h3>🛡 Extra admins</h3>
<p class="mu">An extra admin (your second ID, a friend or a partner) can use /admin and /website in the bot, see orders and handle users. Only the owner can add or remove admins.</p>
<div class="tw"><table><tr><th>Telegram ID</th><th>Name</th><th></th></tr>
{% for i, nm in ids %}<tr><td><code>{{ i }}</code></td><td>{{ nm }}</td><td><form method="post" action="/admins/remove" style="margin:0" onsubmit="return confirm('Remove this admin?')"><input type="hidden" name="csrf" value="{{ csrf() }}"><input type="hidden" name="uid" value="{{ i }}"><button class="red">➖ Remove</button></form></td></tr>
{% else %}<tr><td colspan="3" class="mu">No extra admin yet.</td></tr>{% endfor %}</table></div></div>
<div class="card"><h3>➕ Add admin</h3>
<form method="post" action="/admins/add"><input type="hidden" name="csrf" value="{{ csrf() }}"><label>Telegram ID (numbers only)</label><input name="uid" inputmode="numeric" pattern="[0-9]{5,15}" required placeholder="e.g. 123456789">
<button>➕ Add admin</button></form>
<p class="mu">He must press /start in this bot once so the bot can message him. After adding he gets a message and the /admin /website commands.</p></div>{% endblock %}"""

REPORTS = """{% extends 'base.html' %}{% block body %}
<div class="hello"><div><h1>📈 Sales report</h1><p>{{ label }} · India time</p></div><a href="/reports.csv?r={{ r }}&d={{ day }}&m={{ month }}"><button type="button" style="margin:0">⬇️ Download CSV</button></a></div>
<div class="chips"><a class="chip {{ 'on' if r=='today' }}" href="/reports">Today</a><a class="chip {{ 'on' if r=='month' }}" href="/reports?r=month">This month</a></div>
<form class="row" method="get" style="margin-bottom:8px"><input type="date" name="d" value="{{ day }}"><button name="r" value="day">Show day</button></form>
<form class="row" method="get" style="margin-bottom:16px"><input type="month" name="m" value="{{ month }}"><button name="r" value="month">Show month</button></form>
<div class="grid"><div class="card stat"><i>💰</i><b>{{ sales }}</b><span>Sales</span></div><div class="card stat"><i>🧾</i><b>{{ orders|length }}</b><span>Keys sold</span></div>
<div class="card stat"><i>👛</i><b>{{ added }}</b><span>Balance added ({{ deps|length }})</span></div><div class="card stat"><i>👑</i><b>{{ res|length }}</b><span>Reseller upgrades</span></div>
<div class="card stat"><i>👥</i><b>{{ new|length }}</b><span>New users</span></div></div>
<div class="card"><h3>📊 Keys sold per {{ 'day' if r=='month' else 'hour' }}</h3><div style="display:flex;align-items:flex-end;gap:2px;height:150px">
{% for lab,n in bars %}<div title="{{ lab }}: {{ n }}" style="flex:1;min-width:0;text-align:center;font-size:10px;color:var(--mu)">{% if n %}{{ n }}{% endif %}<div style="height:{{ (n*120/peak)|round|int + 2 }}px;border-radius:5px 5px 0 0;background:linear-gradient(var(--ac2),var(--ac));opacity:{{ 1 if n else 0.2 }}"></div></div>{% endfor %}</div>
<div class="row mu" style="justify-content:space-between"><span>{{ bars[0][0] }}</span><span>{{ bars[-1][0] }}</span></div></div>
{% if top %}<div class="card"><h3>🔥 Best sellers</h3>{% for name,n in top %}<div style="margin-bottom:10px"><div class="row" style="justify-content:space-between"><b>{{ name }}</b><span>{{ n }}</span></div><div style="height:7px;border-radius:9px;background:var(--card2)"><div style="height:7px;border-radius:9px;width:{{ n*100//top[0][1] }}%;background:var(--ac)"></div></div></div>{% endfor %}</div>{% endif %}
{% for title, rows in sections %}<details class="card" {{ 'open' if loop.first }}><summary>{{ title }} ({{ rows|length }})</summary>
{% for x in rows[:300] %}<div style="border-top:1px solid var(--line);padding:11px 0"><div class="row" style="justify-content:space-between"><a class="lk" href="/users/{{ x.uid }}">{{ x.name or x.uid }}</a><b>{{ x.amt }}</b></div><div>{{ x.what }}</div><div class="mu">{{ x.ts|dts }}</div><code>{{ x.uid }}</code>{% if x.key %} <code>{{ x.key }}</code>{% endif %}</div>{% else %}<p class="mu">Nothing in this period.</p>{% endfor %}
{% if rows|length > 300 %}<p class="mu">Showing 300. Download the CSV for all.</p>{% endif %}</details>{% endfor %}{% endblock %}"""


def report_data():
    r = request.args.get("r", "today")
    now = datetime.now(IST)
    day, month = request.args.get("d") or now.strftime("%Y-%m-%d"), request.args.get("m") or now.strftime("%Y-%m")
    try:
        if r == "month":
            start = datetime.strptime(month, "%Y-%m").replace(tzinfo=IST)
            end = (start + timedelta(days=32)).replace(day=1)
        else:
            start = datetime.strptime(day if r == "day" else now.strftime("%Y-%m-%d"), "%Y-%m-%d").replace(tzinfo=IST)
            end = start + timedelta(days=1)
    except ValueError:
        r, start = "today", now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
    span = (int(start.timestamp()), int(end.timestamp()))

    def q(sql):
        with db.conn() as c:
            return c.execute(sql, span).fetchall()

    join = " LEFT JOIN users u ON u.id=x.%s "
    who = "u.name name, u.symbol symbol, "
    sold = q("SELECT x.*, " + who + "x.user_id uid FROM orders x" + join % "user_id" + "WHERE x.created>=? AND x.created<? ORDER BY x.id DESC")
    dep = q("SELECT x.*, " + who + "x.user_id uid FROM deposits x" + join % "user_id" + "WHERE x.status='paid' AND x.created>=? AND x.created<? ORDER BY x.id DESC")
    res = q("SELECT x.*, " + who + "x.user_id uid FROM pay_orders x" + join % "user_id" + "WHERE x.status='paid' AND x.kind='reseller' AND x.paid_at>=? AND x.paid_at<? ORDER BY x.paid_at DESC")
    new = q("SELECT id uid, name, joined FROM users WHERE joined>=? AND joined<? ORDER BY joined DESC")
    act = q("SELECT x.*, u.name name, x.user_id uid FROM activity x" + join % "user_id" + "WHERE x.ts>=? AND x.ts<? ORDER BY x.id DESC")

    def total(rows, field):
        t = {}
        for x in rows:
            s = x["symbol"] or "₹"
            t[s] = t.get(s, 0) + (x[field] or 0)
        return " + ".join(f"{s}{v:,.0f}" for s, v in t.items()) or "0"

    def money(x, field):
        return f"{x['symbol'] or '₹'}{x[field] or 0:.2f}"

    def row(x, ts, what, amt="", key=""):
        return {"uid": x["uid"], "name": x["name"], "ts": ts, "what": what, "amt": amt, "key": key}

    sections = [
        ("🛒 Who bought what", [row(x, x["created"], f"{x['product']} · {x['plan']}" + (" · API" if x["src"] == "api" else ""), money(x, "price"), x["key"]) for x in sold]),
        ("👛 Balance added", [row(x, x["created"], "Balance added" + (f" · {x['utr']}" if x["utr"] else ""), money(x, "amount")) for x in dep]),
        ("👑 Reseller premium", [row(x, x["paid_at"], "Bought reseller plan", money(x, "amount")) for x in res]),
        ("👥 New users", [row(x, x["joined"], "Joined the bot") for x in new]),
        ("🛠️ Admin changes", [row(x, x["ts"], f"{x['kind']}: {x['info']}") for x in act]),
    ]
    n = (end - start).days
    counts = [0] * (n if r == "month" else 24)
    top = {}
    for x in sold:
        t = datetime.fromtimestamp(x["created"], IST)
        counts[t.day - 1 if r == "month" else t.hour] += 1
        top[x["product"]] = top.get(x["product"], 0) + 1
    bars = [(str(i + 1) if r == "month" else f"{i:02d}:00", v) for i, v in enumerate(counts)]
    return dict(r=r, day=day, month=month, label=start.strftime("%B %Y" if r == "month" else "%d %B %Y"), orders=sold, deps=dep,
                res=res, new=new, sales=total(sold, "price"), added=total(dep, "amount"), sections=sections, bars=bars,
                peak=max(counts) or 1, top=sorted(top.items(), key=lambda i: -i[1])[:5])


@app.route("/reports")
def reports():
    return page("reports", tab="reports", **report_data())


@app.route("/reports.csv")
def reports_csv():
    out = io.StringIO()
    wr = csv.writer(out)
    wr.writerow(["Section", "Date (IST)", "User ID", "Name", "Details", "Amount", "Key"])

    def safe(v):
        v = str(v or "")
        return "'" + v if v[:1] in ("=", "+", "-", "@") else v

    for title, rows in report_data()["sections"]:
        for x in rows:
            wr.writerow([safe(v) for v in (title[2:], datetime.fromtimestamp(x["ts"] or 0, IST).strftime("%d-%m-%Y %H:%M"),
                                           x["uid"], x["name"], x["what"], x["amt"], x["key"])])
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=report.csv"})


AIPAGE = """{% extends 'base.html' %}{% block body %}<h1>🤖 AI Support settings</h1>
<p class="mu">The chat is the round robot button at the bottom-right of every page.</p>
<div class="card"><h3>🔑 Gemini API key</h3>
<p class="mu">Status: <b class="{{ 'ok' if has_key else 'no' }}">{{ 'key saved' if has_key else 'NOT set' }}</b>{% if env_key %} (from server variable GEMINI_API_KEY){% endif %}. Get a free key at aistudio.google.com/apikey</p>
<form method="post" action="/ai/save"><input type="hidden" name="csrf" value="{{ csrf() }}">
<label>API key</label><input name="key" type="password" placeholder="AIza..." autocomplete="off">
<label>Model (empty = gemini-2.5-flash)</label><input name="model" value="{{ model }}" placeholder="gemini-2.5-flash">
<label>Extra notes for the AI (new features, shop rules - it will follow these)</label><textarea name="notes" rows="5">{{ notes }}</textarea>
<button>💾 Save</button></form></div>
<div class="card"><h3>👎 Answers customers disliked</h3><p class="mu">Add the correct information to "Extra notes for the AI" above so it answers better next time.</p>
{% for x in fb %}<div style="margin-bottom:12px"><b>Q:</b> {{ x.q }}<br><span class="mu">A: {{ x.a }}</span></div>{% else %}<p class="mu">Nothing yet.</p>{% endfor %}</div>
{% endblock %}"""

AIWIDGET = r"""<style>
#aib{position:fixed;right:14px;bottom:16px;z-index:60;width:64px;height:64px;border-radius:50%;border:0;cursor:pointer;color:#fff;font-size:28px;line-height:1;display:flex;align-items:center;justify-content:center;background:linear-gradient(135deg,#ff9a2e,#ff5a1f);box-shadow:0 8px 24px #ff5a1f66,0 0 0 4px #ffffff55;margin:0;padding:0}
#aibl{position:fixed;right:14px;bottom:84px;z-index:60;font:700 11px system-ui;background:#111;color:#fff;border-radius:99px;padding:3px 9px;pointer-events:none;opacity:.92}
#aip{position:fixed;right:10px;bottom:10px;z-index:70;width:min(400px,95vw);height:min(600px,84vh);background:var(--card,#fff);color:inherit;border-radius:20px;box-shadow:0 20px 60px #0007;display:none;flex-direction:column;overflow:hidden;border:1px solid #8884}
#aip.on{display:flex}#aib.hide,#aibl.hide{display:none}
#aih{display:flex;align-items:center;gap:8px;padding:12px 14px;background:linear-gradient(135deg,#ff9a2e,#ff5a1f);color:#fff;font-weight:700}
#aih span{flex:1}#aih button{background:#0003;border:0;color:#fff;border-radius:50%;width:30px;height:30px;margin:0;padding:0;cursor:pointer}
#aic{flex:1;overflow:auto;padding:12px;display:flex;flex-direction:column;gap:12px}
#aic .mw{display:flex;flex-direction:column;max-width:92%}#aic .mw.user{align-self:flex-end;align-items:flex-end}#aic .mw.ai{align-self:flex-start}
#aic .bb{padding:9px 12px;border-radius:14px;white-space:pre-wrap;font-size:14px;line-height:1.5;word-break:break-word}
#aic .user .bb{background:#ff7a1a33}#aic .ai .bb{background:#8883}
#aic .ac{display:flex;gap:4px;margin-top:4px;flex-wrap:wrap}
#aic .ac button{background:#8882;border:1px solid #8883;border-radius:99px;padding:3px 10px;font-size:12px;margin:0;cursor:pointer;color:inherit;width:auto;min-width:0;box-shadow:none}
#aic .ac button.on{background:#ff7a1a55;border-color:#ff7a1a}
#aic .ed{width:min(300px,70vw)}#aic .ed textarea{width:100%;min-height:70px;margin:0}
#aif{display:flex;gap:6px;padding:10px;border-top:1px solid #8883;align-items:center}
#aif textarea{margin:0;min-width:0;min-height:42px;max-height:120px;resize:vertical}#aif button{margin:0;flex:none;padding:8px 12px}
@keyframes aipulse{50%{opacity:.2}}#aio{flex-wrap:wrap;padding:0 12px 10px;font-size:12px;display:flex;gap:6px;align-items:center}#aio input{width:auto;margin:0}
</style>
<button type="button" id="aib" title="AI Support">🤖</button><div id="aibl">✨ AI Support</div>
<div id="aip"><div id="aih"><span>🤖 ✨ AI Support</span><button type="button" id="aix">✕</button></div><div id="aic"></div>
<div id="aio"><input type="checkbox" id="aiv"><label for="aiv">🔊 Read aloud</label><select id="ail" style="display:none"><option value="bn-IN">বাংলা</option><option value="hi-IN">हिन्दी</option><option value="en-IN">English</option></select><input type="checkbox" id="aig2" style="display:none"></div>
<div id="aist" style="display:none;padding:8px 12px;font-size:13px;background:#d222;color:inherit;border-top:1px solid #8883;align-items:center;gap:8px"><b id="aidot" style="animation:aipulse 1s infinite">🔴</b><span style="flex:1"><span id="aimsg"></span> <span id="aitm"></span><span style="display:block;height:6px;background:#8883;border-radius:9px;overflow:hidden"><span id="ailv" style="display:block;height:100%;width:0;background:#2b2"></span></span></span><a href="#" id="aicn" style="color:#d22;font-weight:700">Cancel</a></div>
<div id="aif"><button type="button" id="aim">🎤</button><textarea id="aiq" rows="1" placeholder="✨ Ask here..." style="flex:1"></textarea><button type="button" id="aig">📤</button></div></div>
<script>(function(){var csrf="__CSRF__",hist=[],c=document.getElementById('aic'),q=document.getElementById('aiq'),p=document.getElementById('aip'),b=document.getElementById('aib'),bl=document.getElementById('aibl'),first=true;
function esc(t){return String(t).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')}
function fmt(t){return esc(t).replace(/\*\*(.+?)\*\*/g,'<b>$1</b>').replace(/`([^`]+)`/g,'<code>$1</code>')}
function btn(txt,fn,title){var x=document.createElement('button');x.type='button';x.textContent=txt;if(title)x.title=title;x.onclick=function(){fn(x)};return x}
function msg(role,text,idx){var w=document.createElement('div');w.className='mw '+role;w._idx=idx;var bb=document.createElement('div');bb.className='bb';bb.innerHTML=fmt(text);w.appendChild(bb);var ac=document.createElement('div');ac.className='ac';w.appendChild(ac);c.appendChild(w);c.scrollTop=c.scrollHeight;w._bb=bb;w._ac=ac;w._text=text;return w}
function setText(w,t){w._text=t;w._bb.innerHTML=fmt(t)}
function clean(t){return t.replace(/[*_`#]/g,'').replace(/[\u{1F000}-\u{1FFFF}\u{2600}-\u{27BF}\u{FE0F}]/gu,'')}
function say(t,x){if(!window.speechSynthesis)return;speechSynthesis.cancel();var u=new SpeechSynthesisUtterance(clean(t));u.lang=/[\u0980-\u09FF]/.test(t)?'bn-BD':(/[\u0900-\u097F]/.test(t)?'hi-IN':'en-IN');speechSynthesis.speak(u)}
function aiActions(w,question){var ac=w._ac;ac.innerHTML='';
ac.appendChild(btn('🔊 Listen',function(){if(window.speechSynthesis&&speechSynthesis.speaking){speechSynthesis.cancel()}else say(w._text)}));
function fb(v,x,o){if(x.classList.contains('on'))return;x.classList.add('on');o.classList.remove('on');var fd=new FormData();fd.append('csrf',csrf);fd.append('v',v);fd.append('q',question);fd.append('a',w._text);fetch('/ai/fb',{method:'POST',body:fd})}
var up=btn('👍',function(x){fb('up',x,dn)},'Helpful'),dn=btn('👎',function(x){fb('down',x,up)},'Not helpful');ac.appendChild(up);ac.appendChild(dn)}
function planBtns(w,id){if(!id)return;var box=document.createElement('div');box.className='ac';
function go(yes){box.innerHTML='...';var fd=new FormData();fd.append('csrf',csrf);fd.append('plan',id);fd.append('yes',yes);
fetch('/ai/confirm',{method:'POST',body:fd}).then(function(r){return r.json()}).then(function(j){box.remove();msg('ai',j.a,0);hist.push({r:'user',t:yes=='1'?'Confirm':'Cancel'},{r:'ai',t:j.a})}).catch(function(){box.textContent='Network error - check the panel before asking again.'})}
box.appendChild(btn('✅ Confirm',function(){go('1')}));box.appendChild(btn('❌ Cancel',function(){go('0')}));w.appendChild(box);c.scrollTop=c.scrollHeight}
function userActions(w){var ac=w._ac;ac.innerHTML='';ac.appendChild(btn('✏️ Edit',function(){edit(w)}))}
function edit(w){var old=w._text;w._bb.style.display='none';w._ac.style.display='none';var e=document.createElement('div');e.className='ed';var ta=document.createElement('textarea');ta.value=old;e.appendChild(ta);var r=document.createElement('div');r.className='ac';
r.appendChild(btn('✅ Send again',function(){var t=ta.value.trim();if(!t)return;var i=w._idx;while(w.nextSibling)c.removeChild(w.nextSibling);c.removeChild(w);hist=hist.slice(0,i);sendText(t)}));
r.appendChild(btn('✖ Cancel',function(){w.removeChild(e);w._bb.style.display='';w._ac.style.display=''}));e.appendChild(r);w.insertBefore(e,w._ac);ta.focus()}
function done(u,a,t,question,ok,voice){if(!ok){return}hist.push({r:'user',t:t},{r:'ai',t:a});userActions(u);aiActions(a,question)}
function open_(){p.classList.add('on');b.classList.add('hide');bl.classList.add('hide');if(first){first=false;msg('ai','👋 Hi! Ask, or give an order: add a product, set prices, reseller, balance, ban, API. Type or tap the mic. ✨')}setTimeout(function(){q.focus()},50)}
b.onclick=open_;document.getElementById('aix').onclick=function(){p.classList.remove('on');b.classList.remove('hide');bl.classList.remove('hide');if(window.speechSynthesis)speechSynthesis.cancel()};
function sendText(t){var u=msg('user',t,hist.length),a=msg('ai','...',0);var fd=new FormData();fd.append('csrf',csrf);fd.append('q',t);fd.append('h',JSON.stringify(hist));
fetch('/ai/ask',{method:'POST',body:fd}).then(function(r){return r.json()}).then(function(j){setText(a,j.a);if(j.ok){hist.push({r:'user',t:t},{r:'ai',t:j.a});userActions(u);aiActions(a,t);planBtns(a,j.plan);if(document.getElementById('aiv').checked)say(j.a)}else userActions(u)}).catch(function(){setText(a,'Network error, try again.');userActions(u)})}
function send(){if(on){disc=true;stop()}var t=q.value.trim();if(!t)return;if(typed&&scriptOf(t))setLang(scriptOf(t));typed=false;q.value='';sendText(t)}
document.getElementById('aig').onclick=send;q.onkeydown=function(e){if(e.key=='Enter'&&!e.shiftKey&&!matchMedia('(pointer:coarse)').matches){e.preventDefault();send()}};
function wav(buf){var n=buf.length,o=new DataView(new ArrayBuffer(44+n*2));function S(p,s){for(var i=0;i<s.length;i++)o.setUint8(p+i,s.charCodeAt(i))}
S(0,'RIFF');o.setUint32(4,36+n*2,true);S(8,'WAVEfmt ');o.setUint32(16,16,true);o.setUint16(20,1,true);o.setUint16(22,1,true);o.setUint32(24,16000,true);o.setUint32(28,32000,true);o.setUint16(32,2,true);o.setUint16(34,16,true);S(36,'data');o.setUint32(40,n*2,true);
for(var i=0;i<n;i++){var v=Math.max(-1,Math.min(1,buf[i]));o.setInt16(44+i*2,v<0?v*32768:v*32767,true)}return new Blob([o],{type:'audio/wav'})}
var m=document.getElementById('aim'),st_=document.getElementById('aist'),$=function(i){return document.getElementById(i)},SR=window.SpeechRecognition||window.webkitSpeechRecognition;
var on=false,rec=null,sr=null,ac=null,chunks=[],tick=null,t0=0,base='',said='',disc=false,peak=0,srBad=false;
var NAMES={'bn-IN':'বাংলা','hi-IN':'हिन्दी','en-IN':'English'};
function setLang(v){$('ail').value=v;try{localStorage.setItem('ailang',v)}catch(e){}}
function scriptOf(t){return /[\u0980-\u09FF]/.test(t)?'bn-IN':/[\u0900-\u097F]/.test(t)?'hi-IN':''}
(function(){var v='';try{v=localStorage.getItem('ailang')}catch(e){}
if(!NAMES[v]){var p=String(navigator.language||'').slice(0,2);v=p=='hi'?'hi-IN':p=='en'?'en-IN':'bn-IN'}$('ail').value=v})();
var typed=false;q.addEventListener('input',function(){typed=true});
var held=false,ht=null;function lift(){clearTimeout(ht)}
m.addEventListener('pointerdown',function(){held=false;ht=setTimeout(function(){if(on)return;held=true;var k=Object.keys(NAMES),v=k[(k.indexOf($('ail').value)+1)%k.length];setLang(v);q.placeholder='🎤 '+NAMES[v]},600)});
['pointerup','pointerleave','pointercancel'].forEach(function(n){m.addEventListener(n,lift)});
m.addEventListener('contextmenu',function(e){e.preventDefault()});
function note(t){$('aimsg').textContent=t}
function ui(v){on=v;m.textContent=v?'⏹️':'🎤';m.style.background=v?'#d22':'';st_.style.display=v?'flex':'none';clearInterval(tick);$('ailv').style.width='0';
if(v){t0=Date.now();tick=setInterval(function(){var s=Math.floor((Date.now()-t0)/1000);$('aitm').textContent=s+'s';if(s>=90)stop()},500)}}
function put(t){q.value=(base?base+' ':'')+t;q.scrollTop=q.scrollHeight}
function live(){said='';sr=new SR();sr.lang=$('ail').value;sr.interimResults=true;sr.continuous=false;var part='';
sr.onresult=function(e){var f='';part='';for(var i=0;i<e.results.length;i++){if(e.results[i].isFinal)f+=e.results[i][0].transcript;else part+=e.results[i][0].transcript}
if(f){said=(said+' '+f).trim();part=''}if(!disc)put((said+' '+part).trim());note('✍️ লেখা হচ্ছে...');$('ailv').style.width='80%'};
sr.onspeechstart=function(){note('👂 শুনছি...');$('ailv').style.width='50%'};sr.onspeechend=function(){$('ailv').style.width='0'};
sr.onerror=function(e){if(e.error=='no-speech'||e.error=='aborted')return;srBad=true;on=false;ui(false);msg('ai','🎤 লাইভ লেখা চালু হলো না ('+e.error+')। আবার 🎤 চাপুন, রেকর্ড করে লেখা হবে।',0)};
var old=said;sr.onend=function(){if(part){said=(said+' '+part).trim();part=''}if(on&&!disc){var keep=said;live();said=keep}};
sr.start()}
function level(st){var AC=window.AudioContext||window.webkitAudioContext;ac=new AC();ac.resume();var an=ac.createAnalyser();an.fftSize=512;ac.createMediaStreamSource(st).connect(an);var d=new Uint8Array(an.fftSize);
(function f(){if(!on){ac.close();return}an.getByteTimeDomainData(d);var mx=0;for(var i=0;i<d.length;i++)mx=Math.max(mx,Math.abs(d[i]-128)/128);peak=Math.max(peak,mx);$('ailv').style.width=Math.min(100,mx*250)+'%';
note(peak<0.03&&Date.now()-t0>2500?'⚠️ আওয়াজ পাচ্ছি না, জোরে বলুন':'রেকর্ড হচ্ছে, বলুন...');requestAnimationFrame(f)})()}
function record(){if(!(navigator.mediaDevices&&window.MediaRecorder)){msg('ai','🎤 এই ব্রাউজারে রেকর্ড হয় না। Chrome-এ খুলুন।',0);return}
navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true}}).then(function(st){chunks=[];peak=0;rec=new MediaRecorder(st);rec.ondataavailable=function(e){if(e.data.size)chunks.push(e.data)};
rec.onstop=function(){st.getTracks().forEach(function(t){t.stop()});if(!disc&&chunks.length)upload(new Blob(chunks,{type:rec.mimeType||'audio/webm'}))};rec.start();ui(true);level(st)}).catch(function(e){msg('ai','🎤 মাইক চালু হলো না ('+e.name+')। ব্রাউজারে এই সাইটের Microphone Allow করুন।',0)})}
function upload(blob){var AC=window.AudioContext||window.webkitAudioContext,ctx=new AC(),old=q.placeholder;q.placeholder='⏳ লেখা হচ্ছে...';
blob.arrayBuffer().then(function(ab){return ctx.decodeAudioData(ab)}).then(function(d){ctx.close();var oc=new (window.OfflineAudioContext||window.webkitOfflineAudioContext)(1,Math.ceil(d.duration*16000),16000),s=oc.createBufferSource();s.buffer=d;s.connect(oc.destination);s.start();return oc.startRendering()})
.then(function(r){var b=r.getChannelData(0),mx=0,i;for(i=0;i<b.length;i++)mx=Math.max(mx,Math.abs(b[i]));if(mx>0.005){var g=Math.min(20,0.95/mx);for(i=0;i<b.length;i++)b[i]*=g}
var fd=new FormData();fd.append('csrf',csrf);fd.append('lang',$('ail').value);fd.append('audio',wav(b),'v.wav');return fetch('/ai/transcribe',{method:'POST',body:fd})})
.then(function(r){return r.json()}).then(function(j){q.placeholder=old;if(j.ok){put(j.t)}else msg('ai','🎤 '+j.t,0)}).catch(function(){q.placeholder=old;msg('ai','🎤 ভয়েস পাঠানো গেল না, আবার চেষ্টা করুন।',0)})}
function stop(){if(!on)return;ui(false);if(sr){sr.stop();sr=null}if(rec&&rec.state!='inactive')rec.stop()}
$('aicn').onclick=function(e){e.preventDefault();disc=true;stop();q.value=base};
$('aix').addEventListener('click',function(){disc=true;stop()});
m.onclick=function(){if(held){held=false;return}if(on){stop();return}if(!window.isSecureContext){msg('ai','🎤 মাইকের জন্য সাইট https:// দিয়ে খুলতে হবে।',0);return}
disc=false;base=q.value.trim();if(window.speechSynthesis)speechSynthesis.cancel();
if(SR&&!srBad&&!$('aig2').checked){rec=null;ui(true);note('বলুন...');try{live()}catch(e){srBad=true;ui(false);record()}}else{sr=null;record()}};
})();</script>"""

app.jinja_loader = DictLoader({"reports.html": REPORTS, "adminspg.html": ADMINSPG, "rgapiadm.html": RGAPIADM, "categories.html": CATS, "botcfg.html": BOTCFG, "panel.html": PANEL, "panelprod.html": PANELPROD, "find.html": FIND, "newproduct.html": NEWPRODUCT, "payments.html": PAYMENTS, "coupons.html": COUPONS, "backup.html": BACKUP, "ai.html": AIPAGE, "broadcast.html": BROADCAST,"products.html": PRODUCTS, "assign.html": ASSIGN, "product.html": PRODUCT, "plan.html": PLAN, "deposits.html": DEPOSITS, "orders.html": ORDERS,"base.html": BASE, "login.html": LOGIN, "home.html": HOME, "emojis.html": EMOJIS, "settings.html": SETTINGS, "users.html": USERS, "profile.html": PROFILE})


def csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


IST = timezone(timedelta(hours=5, minutes=30))
def public_url():
    return (bot.PUBLIC_URL or request.host_url.rstrip("/"))


app.jinja_env.globals.update(ai_widget=lambda c: AIWIDGET.replace('__CSRF__', c), public_url=public_url, csrf=csrf, gs=lambda k: db.get(k), plink=bot.product_link, cats=lambda: db.cats(False), gw_on=paysys.configured,
                             ps_err=lambda: paysys.status_line()[1])
app.jinja_env.filters["dts"] = lambda t: datetime.fromtimestamp(t or 0, IST).strftime("%d %b %Y %H:%M") if t else "-"
app.jinja_env.filters["ts"] = lambda t: datetime.fromtimestamp(t or 0, IST).strftime("%d %b %H:%M")


def dev_id():
    d = request.cookies.get("rg_dev", "")
    if len(d) != 32 or not d.isalnum():
        d = secrets.token_hex(16)
        g.newdev = d
    return d


@app.before_request
def guard():
    if request.endpoint in ("health", "static", "pay_page", "pay_status") or request.blueprint in ("rgapi", "ptapi"):
        return
    dev = dev_id()
    # Telegram-verified admins (tg_login / tg_auth) are never blocked by a ban made against somebody else
    if request.endpoint in ("tg_login", "tg_auth", "owner_enter"):
        return
    if not session.get("ok") and secure.is_blocked(dev, client_ip()):      # signed-in admins are never locked out by a shared-IP ban
        return Response(BANNED_PAGE, 403, mimetype="text/html")
    if request.endpoint == "login_status":
        return
    if request.method == "POST" and not hmac.compare_digest(request.form.get("csrf", ""), session.get("csrf", "x")):
        return "Bad request", 400
    if request.endpoint in ("login", "login_wait"):
        return
    if not session.get("ok"):
        return redirect(url_for("login"))
    uid = session.get("uid")          # logged in through Telegram: the access ends the moment he is removed as admin
    if uid and not secure.is_admin(uid):
        session.clear()
        return redirect(url_for("login"))


app.jinja_env.globals.update(theme_css=theme.css, theme_widget=theme.widget, theme_js=theme.icons_js, theme_icons_css=theme.CSS,
                             theme_bg=lambda: theme.MODES[theme.current()[0]][1])


@app.route("/theme", methods=["POST"])
def theme_page():
    f = request.form
    if f.get("mode"):
        theme.save(f["mode"], "")
    else:
        theme.save("", f.get("accent") or f.get("custom", ""))
    nxt = f.get("next", "/")
    if not nxt.startswith("/") or nxt.startswith("//") or "\\" in nxt:
        nxt = "/"
    return redirect(nxt)


def page(name, **kw):
    return render_template_string("{% extends '" + name + ".html' %}", **kw)


@app.route("/ai")
def ai_page():
    return page("ai", tab="ai", has_key=bool(aihelp.api_key()), env_key=bool(os.environ.get("GEMINI_API_KEY")),
                model=db.get("gemini_model"), notes=db.get("ai_notes"), fb=[x for x in json.loads(db.get("ai_fb") or "[]") if x.get("v") == "down"][::-1][:20])


@app.route("/ai/save", methods=["POST"])
def ai_save():
    f = request.form
    if f.get("key", "").strip():
        db.put("gemini_key", f["key"].strip())
    db.put("gemini_model", f.get("model", "").strip())
    db.put("ai_notes", f.get("notes", "").strip()[:4000])
    flash("✅ AI Help saved")
    return redirect("/ai")


@app.route("/ai/fb", methods=["POST"])
def ai_fb():
    f = request.form
    try:
        cur = json.loads(db.get("ai_fb") or "[]")
    except Exception:
        cur = []
    cur.append({"v": "up" if f.get("v") == "up" else "down", "q": aiagent.aitools2.redact(f.get("q", ""), {})[:300], "a": f.get("a", "")[:800], "t": int(time.time())})
    db.put("ai_fb", json.dumps(cur[-60:], ensure_ascii=False))
    return jsonify(ok=True)


@app.route("/ai/ask", methods=["POST"])
def ai_ask():
    import base64
    try:
        hist = json.loads(request.form.get("h", "[]"))
        if not isinstance(hist, list):
            hist = []
    except Exception:
        hist = []
    f = request.files.get("audio")
    audio = base64.b64encode(f.read(6 * 1024 * 1024)).decode() if f else ""
    ok, ans, heard, plan = aiagent.ask(ai_actor(), hist, request.form.get("q", "").strip(), audio)
    return jsonify(ok=ok, a=ans, t=heard or "", s=heard is None, plan=plan)


def ai_actor():
    """a preview belongs to the login session that asked for it"""
    return "%s:%s" % (session.get("uid") or "pw", session.get("csrf", ""))


@app.route("/ai/transcribe", methods=["POST"])
def ai_transcribe():
    import base64
    f = request.files.get("audio")
    if not f:
        return jsonify(ok=False, t="No audio.")
    ok, t = aiagent.transcribe(base64.b64encode(f.read(6 * 1024 * 1024)).decode(), request.form.get("lang", "bn-IN"))
    return jsonify(ok=ok, t=t)


@app.route("/ai/confirm", methods=["POST"])
def ai_confirm():
    ok, msg = aiagent.decide(ai_actor(), request.form.get("plan", ""), request.form.get("yes") == "1", app)
    return jsonify(ok=ok, a=msg)


@app.route("/health")
def health():
    return "ok"


@app.route("/login", methods=["GET", "POST"])
def login():
    ip = client_ip()
    f = FAILS.get(ip, [0, 0])
    if request.method == "POST":
        if f[1] > time.time():
            flash(f"Too many attempts. Try again in {int((f[1] - time.time()) // 60) + 1} min.")
            return page("login", title="Login")
        ok = hmac.compare_digest(request.form.get("u", ""), ADMIN_USER) & hmac.compare_digest(request.form.get("p", ""), ADMIN_PASS)
        if ok:
            FAILS.pop(ip, None)
            dev = dev_id()
            ua = request.headers.get("User-Agent", "")
            if secure.device_trusted(dev) or not secure.trusted():
                first = not secure.trusted()          # very first login ever = trusted at once
                secure.trust(dev, ip, ua)
                session.clear()
                session["ok"] = True
                session.permanent = True
                if first:
                    bot.safe(bot.send, bot.ADMIN_ID, "🔓 <b>First admin login</b> on the website — this device is now trusted.\n"
                             f"📱 {bot.esc(secure.short_ua(ua))} · 🌐 <code>{bot.esc(ip)}</code>")
                return redirect("/")
            rid = secure.new_request(dev, ip, ua)      # new device -> the owner must approve in Telegram
            session.clear()
            session["pend"] = rid
            return redirect("/login/wait")
        f[0] += 1
        if f[0] >= 5:
            f = [0, time.time() + 900]
        FAILS[ip] = f
        time.sleep(1.5)
        flash("Wrong username or password")
    return page("login", title="Login")


@app.route("/login/wait")
def login_wait():
    rid = session.get("pend")
    if not rid or not secure.get_request(rid):
        return redirect("/login")
    return render_template_string(LOGIN_WAIT, rid=rid)


@app.route("/login/status")
def login_status():
    rid = request.args.get("r", "")
    if not rid or session.get("pend") != rid:
        return jsonify(st="none")
    p = secure.get_request(rid)
    if not p:
        return jsonify(st="none")
    if p["st"] == "ok" and p["dev"] == dev_id():
        session.pop("pend", None)
        session["ok"] = True
        session.permanent = True
        return jsonify(st="ok")
    if p["st"] == "no":
        session.clear()
        return jsonify(st="no")
    return jsonify(st=p["st"])


@app.route("/owner-enter")
def owner_enter():
    """v19 part 10: the website OWNER enters this bot panel with one tap (no password, no device approval).
    The link is made by the website (Admin > Bots > Open panel) and is signed with this bot's own secret; valid 10 minutes."""
    t = request.args.get("t", "")
    try:
        exp, sig = t.split(".", 1)
        good = hmac.new((app.secret_key or "").encode(), ("owner-enter|" + exp).encode(), "sha256").hexdigest()
        if int(exp) < time.time() or not hmac.compare_digest(sig, good):
            raise ValueError
    except Exception:
        return Response("This owner link is expired or wrong. Open it again from the website (Admin > Bots > Open panel).", 403, mimetype="text/plain")
    session.clear()
    session["ok"] = True
    session["owner"] = True
    session.permanent = True
    return redirect("/")


@app.route("/tg-login")
def tg_login():
    return Response(TG_LOGIN, mimetype="text/html")


@app.route("/tg-auth", methods=["POST"])
def tg_auth():
    d = (request.get_json(silent=True) or {}).get("d", "")
    uid = secure.verify_init_data(d)
    if not uid or not secure.is_admin(uid):
        return jsonify(ok=False, err="This Telegram account is not an admin.")
    session.clear()
    session["ok"] = True
    session["uid"] = uid
    session.permanent = True
    return jsonify(ok=True)


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/login")


@app.route("/")
def home():
    day0 = int(datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    with db.conn() as c:
        s = {"users": c.execute("SELECT COUNT(*) FROM users").fetchone()[0],
             "ver": c.execute("SELECT COUNT(*) FROM users WHERE verified=1").fetchone()[0],
             "orders": c.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
             "bal": c.execute("SELECT COALESCE(SUM(balance),0) FROM users").fetchone()[0],
             "pend": c.execute("SELECT COUNT(*) FROM deposits WHERE status='review'").fetchone()[0] + c.execute("SELECT COUNT(*) FROM pay_orders WHERE status='review'").fetchone()[0],
             "stock": c.execute("SELECT COUNT(*) FROM keys WHERE used=0").fetchone()[0],
             "o_today": c.execute("SELECT COUNT(*) FROM orders WHERE created>=?", (day0,)).fetchone()[0],
             "u_today": c.execute("SELECT COUNT(*) FROM users WHERE joined>=?", (day0,)).fetchone()[0]}
    return page("home", s=s, tab="home")


@app.route("/emojis", methods=["GET", "POST"])
def emojis():
    if request.method == "POST":
        used, dups = {}, []
        with db.conn() as c:
            for r in c.execute("SELECT k, note FROM emojis").fetchall():
                k = r["k"]
                eid = request.form.get("id_" + k, "").strip()
                if eid and not eid.isdigit():
                    continue
                c.execute("UPDATE emojis SET eid=?, fallback=? WHERE k=?", (eid, request.form.get("fb_" + k, "").strip() or "▫️", k))
                if eid:
                    if eid in used:
                        dups.append(f"{used[eid]}  =  {r['note']}")
                    else:
                        used[eid] = r["note"]
        db.put("emoji_mode", "ok")
        db.emoji_clear()
        with db.conn() as c:
            ids = [r["eid"] for r in c.execute("SELECT eid FROM emojis WHERE eid<>''")]
        bad = bot.emoji_invalid(ids)
        msg = "Saved" + (f" - but {len(bad)} ID(s) are not valid in Telegram: " + ", ".join(bad[:5]) if bad else ". Now press 'Test premium emoji now'.")
        if dups:
            msg += "\nNote - the SAME emoji ID is used in more than one place:\n" + "\n".join(dups[:8])
        flash(msg)
        return redirect("/emojis")
    with db.conn() as c:
        rows = c.execute("SELECT * FROM emojis ORDER BY rowid").fetchall()
    byk = {r["k"]: r for r in rows}
    groups, seen = [], set()
    for title, keys in db.EMOJI_GROUPS:
        seen.update(keys)
        part = [byk[k] for k in keys if k in byk]
        if part:
            groups.append((title, part))
    rest = [r for r in rows if r["k"] not in seen]
    if rest:
        groups.append(("Other", rest))
    return page("emojis", groups=groups, tab="emojis")


@app.route("/emojis/preview", methods=["POST"])
def emoji_preview_route():
    flash("Sent to your Telegram - check the bot chat." if bot.send_menu_preview() else "ADMIN_ID is not set.")
    return redirect("/emojis")


@app.route("/notifications/test", methods=["POST"])
def notifications_test():
    flash("Sample messages sent to your Telegram." if bot.send_samples() else "ADMIN_ID is not set.")
    return redirect("/settings")


@app.route("/feedback/use", methods=["POST"])
def feedback_use():
    c = request.args.get("chat", "").strip()
    if c.lstrip("-").isdigit():
        _, th0 = bot.fb_dest(db.get("fb_chat"))
        db.put("fb_chat", c + (":" + th0 if th0 else ""))
        flash("Channel selected.")
    return redirect("/settings")


@app.route("/feedback/test", methods=["POST"])
def feedback_test_route():
    for k in ("fb_on", "fb_chat", "fb_bot", "fb_btn", "fb_btn_emoji", "fb_text") + tuple("fb_e_" + a for a, _, _ in db.FB_SLOTS):
        if k in request.form:
            db.put(k, request.form[k].strip())
    ok, msg = bot.feedback_test()
    flash(("Test post sent to the channel. " if ok else "Test failed: ") + msg)
    return redirect("/settings")


@app.route("/products/emoji", methods=["POST"])
def products_emoji():
    f = request.form
    for k in ("emoji_all_products", "emoji_all_plans"):
        v = f.get(k, "").strip()
        if v and not v.isdigit():
            flash("Emoji ID must be digits only.")
            return redirect("/products")
        db.put(k, v)
    if f.get("a") == "apply":
        with db.conn() as c:
            c.execute("UPDATE products SET emoji_id=''")
        flash("Saved. All products now use the ONE emoji.")
    else:
        flash("Saved.")
    db.emoji_clear()
    return redirect("/products")


@app.route("/emojis/test", methods=["POST"])
def emoji_test_route():
    ok, rep = bot.emoji_test()
    flash(("OK: " if ok else "PROBLEM: ") + rep)
    return redirect("/emojis")


@app.route("/emojis/clear/<k>")
def emoji_clear(k):
    with db.conn() as c:
        c.execute("UPDATE emojis SET eid='' WHERE k=?", (k,))
    db.emoji_clear()
    return redirect("/emojis")


@app.route("/admins")
def admins_page():
    ids = [(i, bot._name(i)) for i in secure.admin_ids()]
    return page("adminspg", tab="admins", ids=ids, owner=secure.owner_id() or "-", owner_name=bot._name(secure.owner_id()) if secure.owner_id() else "",
                title="Admins")


@app.route("/admins/add", methods=["POST"])
def admins_add():
    uid = (request.form.get("uid") or "").strip()
    if not re.fullmatch(r"\d{5,15}", uid):
        flash("Telegram ID must be 5-15 digits.")
        return redirect("/admins")
    ok, msg = secure.add_admin(int(uid))
    if not ok:
        flash("⚠️ " + msg)
        return redirect("/admins")
    r = bot.send(int(uid), "✅ <b>You are now an admin.</b>\nPress /start — then use /admin or /website.")
    bot.safe(secure.sync_commands, int(uid))
    flash("✅ Admin added: %s" % uid + ("" if (r or {}).get("ok") else " — Telegram could not message him yet: he must press /start in this bot once."))
    return redirect("/admins")


@app.route("/admins/remove", methods=["POST"])
def admins_remove():
    uid = (request.form.get("uid") or "").strip()
    if uid.isdigit() and secure.remove_admin(int(uid)):
        bot.safe(secure.sync_commands, int(uid))
        bot.safe(bot.send, int(uid), "⛔ Your admin access was removed.")
        flash("Admin removed: %s" % uid)
    else:
        flash("That ID is not an extra admin.")
    return redirect("/admins")


@app.route("/botcfg")
def botcfg():
    t = bot.TOKEN or ""
    tok = (t.split(":")[0] + ":" + "•" * 6 + t[-4:]) if ":" in t else "(not set)"
    st = bot.STATUS["v"]
    return page("botcfg", tab="botcfg", tok=tok, admin=bot.ADMIN_ID or "", status=st, running=st.startswith("running"))


@app.route("/botcfg/token", methods=["POST"])
def botcfg_token():
    ok, msg = bot.set_token(request.form.get("token", ""))
    flash(msg)
    return redirect("/botcfg")


@app.route("/botcfg/admin", methods=["POST"])
def botcfg_admin():
    ok, msg = bot.set_admin(request.form.get("admin_id", ""))
    flash(msg)
    return redirect("/botcfg")


@app.route("/botcfg/name", methods=["POST"])
def botcfg_name():
    n = request.form.get("shop_name", "").strip()
    if not n:
        flash("Name cannot be empty.")
        return redirect("/botcfg")
    db.put("shop_name", n)
    msg = "Name saved."
    if request.form.get("tg"):
        ok, d = bot.set_bot_display_name(n)
        msg += " Telegram profile name changed." if ok else " Telegram profile name NOT changed: " + d
    flash(msg)
    return redirect("/botcfg")


@app.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        for k in db.SETTINGS_DEFAULTS:
            if k in request.form:
                v = request.form[k].strip()
                if k in ("min_dep", "max_dep") and not v.isdigit():
                    continue
                if k == "low_stock" and not v.isdigit():
                    continue
                if k == "notify_chat" and v and not v.lstrip("-").isdigit():
                    continue
                if k == "pay_expire" and not (v.isdigit() and 1 <= int(v) <= 60):
                    continue
                if k == "ps_connected":
                    continue
                if k.startswith("ps_") and v != db.get(k):
                    db.put("ps_connected", "0")
                if k == "ps_active" and v not in ("", "paytm", "fampay"):
                    continue
                if k == "ps_fp_pw":
                    v = "".join(v.split())
                if k == "btn_color" and v not in ("auto", "blue", "green", "red", "plain"):
                    continue
                if k == "rs_btn_color" and v not in ("auto", "blue", "green", "red", "plain"):
                    continue
                if k in ("rs_on", "rs_credit") and v not in ("0", "1"):
                    continue
                if k == "rs_price":
                    try:
                        if float(v) <= 0:
                            continue
                    except ValueError:
                        continue
                if (k == "fb_btn_emoji" or k.startswith("fb_e_")) and v and not v.isdigit():
                    flash("Premium emoji ID must be digits only (%s)" % k)
                    continue
                if k == "deep_bold" and v not in ("0", "1"):
                    continue
                if k == "ref_percent":
                    try:
                        if not 0 <= float(v) <= 100:
                            continue
                    except ValueError:
                        continue
                if k.startswith("rate_"):
                    try:
                        if float(v) <= 0:
                            continue
                    except ValueError:
                        continue
                db.put(k, v)
        flash("Saved")
        return redirect("/settings")
    return page("settings", tab="settings", rate_keys=list(db.RATES), fb_slots=db.FB_SLOTS, fb_text_now=bot.fb_template(),
                fb_det=bot.fb_detected(), fb_me=bot.BOT_USERNAME.get("v") or "?")


@app.route("/users/bulk-role", methods=["POST"])
def users_bulk_role():
    on = request.form.get("on") == "1"
    n = db.bulk_reseller(on)
    flash(f"✅ {n} user(s) are now resellers" if on else f"✅ {n} account(s) are normal users again")
    return redirect("/users")


@app.route("/users")
def users():
    q = request.args.get("q", "").strip()
    f = request.args.get("f", "all")
    sort = request.args.get("sort", "new")
    try:
        pg = max(int(request.args.get("p", "1")), 1)
    except ValueError:
        pg = 1
    per = 30
    rows, total = db.search_users(q, f, sort, per, (pg - 1) * per)
    if q and total == 1 and pg == 1:              # one match -> open the profile directly
        return redirect(f"/users/{rows[0]['id']}")
    pages = max((total + per - 1) // per, 1)
    return page("users", rows=rows, q=q, f=f, sort=sort, pg=pg, pages=pages, total=total, cnt=db.user_counts(), bulk=db.bulk_count(), tab="users")


@app.route("/users/<int:uid>", methods=["GET"])
def user_profile(uid):
    d = db.user_profile(uid)
    if not d:
        flash("User not found")
        return redirect("/users")
    cust = db.user_prices(uid)
    prods = []
    for p in db.products(False):
        pls = []
        for pl in db.plans_of(p["id"], False):
            dflt = pl["rprice"] if (d["u"]["role"] == "reseller" and pl["rprice"] and pl["rprice"] > 0) else pl["price"]
            pls.append({"id": pl["id"], "name": pl["name"], "dflt": dflt, "cust": cust.get(pl["id"]), "active": pl["active"]})
        if pls:
            prods.append({"name": p["name"], "plans": pls})
    return page("profile", d=d, tab="users", title=d["u"]["name"], prods=prods, ncust=len(cust))


@app.route("/users/<int:uid>", methods=["POST"])
def user_action(uid):
    a = request.form.get("a")
    with db.conn() as c:
        if a in ("bal", "role") and (a == "role" or request.form.get("amt", "").strip()):
            c.execute("INSERT INTO activity(ts,user_id,kind,info) VALUES(strftime('%s','now'),?,?,?)",
                      (uid, "Admin balance change" if a == "bal" else "Admin changed role", request.form.get("amt", "")[:20] if a == "bal" else "user / reseller switched"))
        if a == "bal":
            try:
                amt = float(request.form.get("amt", "0"))
                c.execute("UPDATE users SET balance=balance+? WHERE id=?", (amt, uid))
                if amt > 0 and request.form.get("hold") == "1":
                    c.execute("UPDATE users SET refund_hold=ROUND(COALESCE(refund_hold,0)+?,2) WHERE id=?", (amt, uid))
            except ValueError:
                flash("Invalid amount")
        elif a in ("rok", "rno"):
            pass                        # handled below (needs its own connection)
        elif a == "role":
            c.execute("UPDATE users SET role=CASE role WHEN 'reseller' THEN 'user' ELSE 'reseller' END, bulk_rs=0 WHERE id=?", (uid,))
        elif a == "ban":
            c.execute("UPDATE users SET banned=1-banned WHERE id=?", (uid,))
    if a in ("prices", "prices_reset"):                    # V18: Product Customize -> one Save for all prices
        if a == "prices_reset":
            with db.conn() as c:
                c.execute("DELETE FROM user_prices WHERE user_id=?", (uid,))
            flash("All custom prices removed - this user pays the normal prices again")
        else:
            vals = {int(k[3:]): v for k, v in request.form.items() if k.startswith("cp_") and k[3:].isdigit()}
            s, cl, bad = db.save_user_prices(uid, vals)
            flash(f"✅ Saved {s} custom price(s)" + (f", {cl} reset to normal" if cl else "") + (f", {bad} invalid ignored (use a number above 0)" if bad else ""))
    if a in ("rgapi_on", "rgapi_off", "rgapi_regen"):            # V20: API switch on a user's profile / the API page
        if a == "rgapi_on":
            if rgapi.enable(uid):
                flash("✅ API is ON for this user. He now sees the API System button in My Profile.")
                bot.safe(bot.send, uid, "🔑 <b>API System activated!</b>\nOpen <b>My Profile</b> → <b>API System</b> to get your API token, product IDs and connection guide.")
        elif a == "rgapi_off":
            rgapi.disable(uid)
            flash("API turned OFF - his token stops working at once.")
        else:
            rgapi.regen(uid)
            flash("✅ New API token created. The old token no longer works.")
    if a == "msg":
        txt = request.form.get("text", "").strip()
        r = bot.send(uid, bot.esc(txt)) if txt else {"ok": False}
        flash("Message sent." if r.get("ok") else "Could not send (the user blocked the bot or never started it).")
    if a in ("rok", "rno"):
        ok = a == "rok"
        amt = db.hold_decide(uid, ok)
        if amt > 0:
            bot.safe(bot.refund_user_msg, uid, ok, amt, 0)
        flash(("Refund approved: " if ok else "Refund deducted: ") + f"{amt:.2f}")
    return redirect(request.referrer or "/users")


def num(x, default=0.0):
    try:
        return max(float(x), 0.0)
    except (TypeError, ValueError):
        return default


import re


def plan_parts(name):
    """'10 days' -> ('10','days');  anything else -> None (shown as free text)"""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(hours?|hrs?|days?)\s*", name or "", re.I)
    if not m:
        return None
    n = float(m.group(1))
    return (str(int(n)) if n == int(n) else str(n), "hours" if m.group(2).lower().startswith("h") else "days")


def plan_name(n, unit):
    n = num(n)
    return f"{int(n) if n == int(n) else n} {'hours' if unit == 'hours' else 'days'}" if n > 0 else ""


app.jinja_env.filters["pp"] = plan_parts


def parse_plan_rows(f):
    out = []
    for dur, unit, up, rp in zip(f.getlist("dur"), f.getlist("unit"), f.getlist("uprice"), f.getlist("rprice")):
        name, price = plan_name(dur, unit), num(up)
        if name and price > 0:
            out.append((name, price, num(rp)))
    return out


def cat_of(f):
    """category id from a form (0 = none / unknown id)"""
    try:
        cid = int(f.get("cat_id") or 0)
    except ValueError:
        return 0
    return cid if cid and db.cat(cid) else 0


def eid_ok(v):
    v = (v or "").strip()
    return v if v.isdigit() else ""


@app.route("/categories", methods=["GET", "POST"])
def categories():
    if request.method == "POST":
        f, a = request.form, request.form.get("a")
        with db.conn() as c:
            if a == "add" and f.get("name", "").strip():
                if f.get("eid", "").strip() and not eid_ok(f.get("eid")):
                    flash("Premium emoji ID must be digits only - category added without it.")
                c.execute("INSERT INTO categories(name,emoji,eid,sort) VALUES(?,?,?,?)",
                          (f["name"].strip(), f.get("emoji", "").strip(), eid_ok(f.get("eid")), int(num(f.get("sort")))))
                flash("Category added")
            elif a == "save" and f.get("cid", "").isdigit():
                if f.get("eid", "").strip() and not eid_ok(f.get("eid")):
                    flash("Premium emoji ID must be digits only - ID not saved.")
                c.execute("UPDATE categories SET name=?, emoji=?, eid=?, sort=?, active=? WHERE id=?",
                          (f.get("name", "").strip() or "Category", f.get("emoji", "").strip(), eid_ok(f.get("eid")),
                           int(num(f.get("sort"))), 1 if f.get("active") == "1" else 0, int(f["cid"])))
                flash("Saved")
            elif a == "del" and f.get("cid", "").isdigit():
                c.execute("UPDATE products SET cat_id=0 WHERE cat_id=?", (int(f["cid"]),))
                c.execute("DELETE FROM categories WHERE id=?", (int(f["cid"]),))
                flash("Category deleted (its products are now under the other button)")
            elif a == "text":
                for k in ("cat_title", "cat_text", "cat_other_name"):
                    if k in f:
                        db.put(k, f[k].strip())
                flash("Saved")
        db.emoji_clear()
        return redirect("/categories")
    return page("categories", rows=db.cats(False), tab="categories")


@app.route("/categories/preview", methods=["POST"])
def categories_preview():
    flash("Sent to your Telegram - check the bot chat." if bot.send_cat_preview() else "ADMIN_ID is not set.")
    return redirect("/categories")


@app.route("/products/new", methods=["GET", "POST"])
def product_new():
    if request.method == "POST":
        f = request.form
        name = f.get("name", "").strip()
        plans = parse_plan_rows(f)
        if not name:
            flash("Enter the product name")
            return redirect("/products/new")
        with db.conn() as c:
            eid = f.get("emoji_id", "").strip()
            cur = c.execute("INSERT INTO products(name,link,emoji_id,cat_id) VALUES(?,?,?,?)", (name, f.get("link", "").strip(), eid if eid.isdigit() else "", cat_of(f)))
            pid = cur.lastrowid
            for n, (pn, pr, rp) in enumerate(plans):
                c.execute("INSERT INTO plans(product_id,name,price,rprice,sort) VALUES(?,?,?,?,?)", (pid, pn, pr, rp, n))
        flash(f"Product added with {len(plans)} plan(s). Now open a plan and add its keys.")
        return redirect(f"/products/{pid}")
    return page("newproduct", tab="products")


@app.route("/products", methods=["GET", "POST"])
def products():
    if request.method == "POST" and request.form.get("name", "").strip():
        with db.conn() as c:
            c.execute("INSERT INTO products(name,descr) VALUES(?,?)", (request.form["name"].strip(), request.form.get("descr", "").strip()))
        flash("Product added")
        return redirect("/products")
    allrows = db.products(False)
    valid = {c["id"] for c in db.cats(False)}
    none_ = [p for p in allrows if not p["cat_id"] or p["cat_id"] not in valid]
    cf = request.args.get("cat", "all")
    if cf == "none":
        rows = none_
    elif cf.isdigit() and int(cf) in valid:
        rows = [p for p in allrows if p["cat_id"] == int(cf)]
    else:
        cf, rows = "all", allrows
    return page("products", rows=rows, tab="products", cf=cf, n_all=len(allrows), n_none=len(none_))


@app.route("/products/bulk", methods=["POST"])
def products_bulk():
    a = request.form.get("a", "")
    if a in ("pct_sel", "pct_all"):
        try:
            pct = float(request.form.get("pct", ""))
            if not -90 <= pct <= 1000 or pct == 0:
                raise ValueError
        except ValueError:
            flash("❌ Enter a percent between -90 and 1000")
            return redirect("/products")
        sql = ("UPDATE plans SET price=ROUND(price*?,2), rprice=ROUND(COALESCE(rprice,0)*?,2), "
               "manual=CASE WHEN api_plan_id>0 THEN 1 ELSE manual END")
        args = [1 + pct / 100] * 2
        if a == "pct_sel":
            ids = [int(x) for x in request.form.getlist("pid") if x.isdigit()]
            if not ids:
                flash("❌ Tick at least one product first")
                return redirect("/products")
            sql += " WHERE product_id IN (%s)" % ",".join("?" * len(ids))
            args += ids
        with db.conn() as c:
            n = c.execute(sql, args).rowcount
        flash(f"✅ {pct:+g}% applied to {n} plan(s)")
        return redirect("/products")
    """tick many products -> move them to a category / show / hide in ONE tap"""
    f, a = request.form, request.form.get("a")
    ids = [int(x) for x in f.getlist("pid") if x.isdigit()][:900]
    back = request.referrer or "/products"
    if a == "delall":                                   # V18: delete EVERY product (must type DELETE)
        if f.get("confirm", "").strip() != "DELETE":
            flash("⚠️ Nothing deleted - you did not confirm")
            return redirect(back)
        with db.conn() as c:
            n = c.execute("SELECT COUNT(*) FROM products").fetchone()[0]
            c.execute("DELETE FROM keys WHERE used=0 AND plan_id IN (SELECT id FROM plans)")
            c.execute("DELETE FROM plans")
            c.execute("DELETE FROM products")
        db.emoji_clear()
        flash(f"🗑️ ALL {n} product(s) deleted")
        return redirect("/products")
    if a in ("link_all", "link_sel", "link_clear"):      # one update-group link -> many products
        lk = f.get("ulink", "").strip()
        if lk.startswith("@"):
            lk = "https://t.me/" + lk[1:]
        elif lk.lower().startswith(("t.me/", "telegram.me/")):
            lk = "https://" + lk
        if a != "link_clear":
            if not lk.lower().startswith(("https://", "http://")):
                flash("⚠️ Paste a full link like https://t.me/yourgroup")
                return redirect(back)
        else:
            lk = ""
        with db.conn() as c:
            if a == "link_sel":
                if not ids:
                    flash("⚠️ Tick at least one product first")
                    return redirect(back)
                q = ",".join("?" * len(ids))
                c.execute(f"UPDATE products SET link=? WHERE id IN ({q})", [lk] + ids)
                n = len(ids)
            else:
                c.execute("UPDATE products SET link=?", (lk,))
                n = c.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        flash(f"✅ Update group link {'removed from' if not lk else 'set on'} {n} product(s)")
        return redirect(back)
    if not ids:
        flash("⚠️ Tick at least one product first")
        return redirect(back)
    q = ",".join("?" * len(ids))
    with db.conn() as c:
        if a == "del":
            c.execute(f"DELETE FROM keys WHERE used=0 AND plan_id IN (SELECT id FROM plans WHERE product_id IN ({q}))", ids)
            c.execute(f"DELETE FROM plans WHERE product_id IN ({q})", ids)
            c.execute(f"DELETE FROM products WHERE id IN ({q})", ids)
            flash(f"🗑️ {len(ids)} product(s) deleted")
        elif a == "move":
            if f.get("cat_id", "") == "":
                flash("⚠️ Choose a category in the box first")
                return redirect(back)
            cid = cat_of(f)
            c.execute(f"UPDATE products SET cat_id=? WHERE id IN ({q})", [cid] + ids)
            name = db.cat(cid)["name"] if cid else "no category"
            flash(f"✅ {len(ids)} product(s) moved to {name}")
        elif a in ("show", "hide"):
            c.execute(f"UPDATE products SET active=? WHERE id IN ({q})", [1 if a == "show" else 0] + ids)
            flash(f"✅ {len(ids)} product(s) are now {'visible' if a == 'show' else 'hidden'}")
    db.emoji_clear()
    return redirect(back)


@app.route("/categories/<int:cid>/assign", methods=["GET", "POST"])
def category_assign(cid):
    c_ = db.cat(cid)
    if not c_:
        return redirect("/categories")
    if request.method == "POST":
        ids = {int(x) for x in request.form.getlist("pid") if x.isdigit()}
        with db.conn() as c:
            c.execute("UPDATE products SET cat_id=0 WHERE cat_id=?", (cid,))          # unticked leave
            for i in list(ids)[:900]:
                c.execute("UPDATE products SET cat_id=? WHERE id=?", (cid, i))
        db.emoji_clear()
        flash(f"✅ Saved - {len(ids)} product(s) are in {c_['name']}")
        return redirect(f"/categories/{cid}/assign")
    names = {x["id"]: x["name"] for x in db.cats(False)}
    return page("assign", c=c_, rows=db.products(False), names=names, tab="categories")


def save_all_plans(c, pid, f):
    """save every plan card of the product page in one go"""
    n = 0
    for old in c.execute("SELECT * FROM plans WHERE product_id=?", (pid,)).fetchall():
        i = old["id"]
        if f"price_{i}" not in f:
            continue
        name = plan_name(f.get(f"dur_{i}"), f.get(f"unit_{i}")) if f.get(f"dur_{i}") else f.get(f"name_{i}", "").strip()
        price = num(f.get(f"price_{i}"), old["price"])
        rprice = num(f.get(f"rprice_{i}"), old["rprice"] or 0)
        manual = old["manual"]
        if old["api_plan_id"] and (abs(price - old["price"]) > 0.001 or abs(rprice - (old["rprice"] or 0)) > 0.001):
            manual = 1
        c.execute("UPDATE plans SET name=?, price=?, rprice=?, active=?, manual=?, oos=? WHERE id=?",
                  (name or old["name"], price, rprice, 1 if f.get(f"active_{i}") == "1" else 0, manual,
                   1 if f.get(f"oos_{i}") == "1" else 0, i))
        n += 1
    return n


@app.route("/products/<int:pid>", methods=["GET", "POST"])
def product_page(pid):
    p = db.product(pid)
    if not p:
        return redirect("/products")
    if request.method == "POST":
        a, f = request.form.get("a"), request.form
        with db.conn() as c:
            act, _, target = (a or "").partition(":")
            if act == "saveall" or (target and act in ("delplan", "autoprice")):
                n = save_all_plans(c, pid, f)
                if act == "saveall":
                    flash(f"✅ Saved {n} plan(s)")
                else:
                    f, a = {"plan_id": target}, act
            if a == "edit":
                eid = f.get("emoji_id", "").strip()
                if eid and not eid.isdigit():
                    eid = p["emoji_id"] or ""
                    flash("Emoji ID must be digits only - emoji not changed")
                c.execute("UPDATE products SET name=?, descr=?, link=?, active=?, sort=?, emoji_id=?, cat_id=? WHERE id=?",
                          (f.get("name", "").strip() or p["name"], f.get("descr", "").strip(), f.get("link", "").strip(), 1 if f.get("active") == "1" else 0, int(num(f.get("sort"))), eid, cat_of(f), pid))
                flash("Saved")
            elif a == "setcat":
                c.execute("UPDATE products SET cat_id=? WHERE id=?", (cat_of(f), pid))
                flash("Category saved")
                return redirect(request.referrer or "/products")
            elif a == "del":
                c.execute("DELETE FROM keys WHERE used=0 AND plan_id IN (SELECT id FROM plans WHERE product_id=?)", (pid,))
                c.execute("DELETE FROM plans WHERE product_id=?", (pid,))
                c.execute("DELETE FROM products WHERE id=?", (pid,))
                flash("Product deleted")
                return redirect("/products")
            elif a == "addplans":
                rows_ = parse_plan_rows(f)
                base = c.execute("SELECT COALESCE(MAX(sort),0) FROM plans WHERE product_id=?", (pid,)).fetchone()[0]
                for n, (pn, pr, rp) in enumerate(rows_, 1):
                    c.execute("INSERT INTO plans(product_id,name,price,rprice,sort) VALUES(?,?,?,?,?)", (pid, pn, pr, rp, base + n))
                flash(f"{len(rows_)} plan(s) added" if rows_ else "Enter duration and price")
            elif a == "addplan" and f.get("name", "").strip():
                c.execute("INSERT INTO plans(product_id,name,price,rprice) VALUES(?,?,?,?)",
                          (pid, f["name"].strip(), num(f.get("price")), num(f.get("rprice"))))
                flash("Plan added")
            elif a == "saveplan":
                pname = plan_name(f.get("dur"), f.get("unit")) if f.get("dur") else f.get("name", "").strip()
                old = c.execute("SELECT price, rprice, api_plan_id, manual FROM plans WHERE id=? AND product_id=?", (int(f.get("plan_id", 0)), pid)).fetchone()
                manual = old["manual"] if old else 0
                if old and old["api_plan_id"] and (abs(num(f.get("price")) - old["price"]) > 0.001 or abs(num(f.get("rprice")) - old["rprice"]) > 0.001):
                    manual = 1                      # price edited by hand: auto-sync will not overwrite it
                oos = 1 if f.get("oos") == "1" else 0
                c.execute("UPDATE plans SET name=?, price=?, rprice=?, active=?, manual=?, oos=? WHERE id=? AND product_id=?",
                          (pname or "Plan", num(f.get("price")), num(f.get("rprice")), 1 if f.get("active") == "1" else 0, manual, oos, int(f.get("plan_id", 0)), pid))
                flash("Plan saved" + (" - ❌ Out of Stock" if oos else ""))
            elif a in ("outstock", "instock"):          # V22: one-tap Out of Stock / In stock
                c.execute("UPDATE plans SET oos=? WHERE id=? AND product_id=?", (1 if a == "outstock" else 0, int(f.get("plan_id", 0)), pid))
                flash("❌ Plan marked Out of Stock" if a == "outstock" else "✅ Plan is In stock again")
            elif a in ("alloos", "allin"):              # V22: whole product
                c.execute("UPDATE plans SET oos=? WHERE product_id=?", (1 if a == "alloos" else 0, pid))
                flash("❌ All plans are Out of Stock" if a == "alloos" else "✅ All plans are In stock")
            elif a == "autoprice":
                row = c.execute("SELECT base_price FROM plans WHERE id=? AND product_id=? AND api_plan_id>0", (int(f.get("plan_id", 0)), pid)).fetchone()
                if row:
                    up_, rp_ = panel.calc(row["base_price"])
                    c.execute("UPDATE plans SET price=?, rprice=?, manual=0 WHERE id=?", (up_, rp_, int(f.get("plan_id", 0))))
                    flash("Price is automatic again")
            elif a == "delplan":
                plid = int(f.get("plan_id", 0))
                c.execute("DELETE FROM keys WHERE plan_id=? AND used=0", (plid,))
                c.execute("DELETE FROM plans WHERE id=? AND product_id=?", (plid, pid))
                flash("Plan deleted")
        return redirect(f"/products/{pid}")
    return page("product", p=p, plans=db.plans_of(pid, False), tab="products")


@app.route("/plans/<int:plid>", methods=["GET", "POST"])
def plan_page(plid):
    pl = db.plan(plid)
    if not pl:
        return redirect("/products")
    if request.method == "POST":
        a = request.form.get("a")
        if a == "add":
            n = db.add_keys(plid, request.form.get("keys", ""))
            flash(f"{n} key(s) added")
        elif a == "delkey":
            with db.conn() as c:
                c.execute("DELETE FROM keys WHERE id=? AND plan_id=? AND used=0", (int(request.form.get("kid", 0)), plid))
        elif a == "editkey":
            code = request.form.get("code", "").strip()
            kid = int(request.form.get("kid", 0))
            with db.conn() as c:
                if not code or c.execute("SELECT 1 FROM keys WHERE plan_id=? AND code=? AND id<>?", (plid, code, kid)).fetchone():
                    flash("❌ Key is empty or already exists")
                else:
                    c.execute("UPDATE keys SET code=? WHERE id=? AND plan_id=? AND used=0", (code, kid, plid))
                    flash("✅ Key updated")
        elif a == "replaceall":
            text = request.form.get("keys", "")
            if text.strip():
                with db.conn() as c:
                    c.execute("DELETE FROM keys WHERE plan_id=? AND used=0", (plid,))
                flash(f"✅ Replaced with {db.add_keys(plid, text)} new key(s)")
        elif a == "clear":
            with db.conn() as c:
                c.execute("DELETE FROM keys WHERE plan_id=? AND used=0", (plid,))
            flash("Unsold keys deleted")
        return redirect(f"/plans/{plid}")
    with db.conn() as c:
        keys = c.execute("SELECT id, code FROM keys WHERE plan_id=? AND used=0 ORDER BY id LIMIT 200", (plid,)).fetchall()
    with db.conn() as c:
        left = c.execute("SELECT COUNT(*) FROM keys WHERE plan_id=? AND used=0", (plid,)).fetchone()[0]
    return page("plan", pl=pl, keys=keys, keys_left=left, tab="products")


@app.route("/deposits")
def deposits():
    tabs = [("review", "To review"), ("pending", "Waiting for user"), ("paid", "Approved"), ("rejected", "Rejected"), ("cancelled", "Cancelled")]
    st = request.args.get("s", "review")
    if st not in dict(tabs):
        st = "review"
    with db.conn() as c:
        rows = c.execute("""SELECT d.*, u.name, u.symbol FROM deposits d LEFT JOIN users u ON u.id=d.user_id
                            WHERE d.status=? ORDER BY d.id DESC LIMIT 100""", (st,)).fetchall()
    return page("deposits", rows=rows, s=st, tabs=tabs, tab="deposits")


@app.route("/deposits/<int:did>", methods=["POST"])
def deposit_action(did):
    d = bot.approve_deposit(did, request.form.get("a") == "ok")
    flash("Done" if d else "Already handled")
    return redirect(request.referrer or "/deposits")


@app.route("/proof/<int:did>")
def proof(did):
    d = db.dep_get(did)
    data = bot.fetch_file(d["proof"]) if d and d["proof"] else None
    if not data:
        return "No proof", 404
    return Response(data, mimetype="image/jpeg")


@app.route("/orders")
def orders():
    q = request.args.get("q", "").strip()
    with db.conn() as c:
        if q:
            rows = c.execute("SELECT * FROM orders WHERE CAST(user_id AS TEXT)=? OR order_no LIKE ? ORDER BY id DESC LIMIT 200", (q, f"%{q}%")).fetchall()
        else:
            rows = c.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 200").fetchall()
    return page("orders", rows=rows, q=q, tab="orders")


@app.route("/backup", methods=["GET", "POST"])
def backup_page():
    if request.method == "POST":
        a = request.form.get("a")
        if a == "now":
            ok, msg = backup.run_now()
            flash(msg)
        elif a == "send":                      # V18: Send Backup -> goes to the saved Chat ID
            chat = backup.auto_info()["chat"]
            bad = chat and bot.chat_problem(chat)
            if bad:
                flash("❌ " + bad)
            else:
                ok, msg = backup.send_backup(bot.send_doc_to)
                flash(msg if ok else "❌ " + msg)
        elif a == "auto":                      # V18: timer settings
            ok, msg = backup.save_auto(request.form.get("chat"), request.form.get("hours"), request.form.get("on") == "1")
            flash(msg if ok else "❌ " + msg)
            bad = ok and bot.chat_problem(backup.auto_info()["chat"])
            if bad:
                flash("⚠️ Saved, but the bot cannot send there yet. " + bad)
        elif a == "restore":
            f = request.files.get("f")
            if f and backup.restore_bytes(f.read()):
                db.init()
                db.emoji_clear()
                flash("Restored successfully")
            else:
                flash("Restore failed: not a valid backup file")
        return redirect("/backup")
    return page("backup", bu=bot.bot_name(), st=backup.STATUS, gh=backup.enabled(), ac=backup.auto_info(), tab="backup")


@app.route("/backup/download")
def backup_download():
    return Response(backup.snapshot(), mimetype="application/gzip",
                    headers={"Content-Disposition": "attachment; filename=backup_" + time.strftime("%Y%m%d_%H%M") + ".db.gz"})


BC = {"last": ""}


@app.route("/broadcast", methods=["GET", "POST"])
def broadcast_page():
    if request.method == "POST":
        text = request.form.get("text", "").strip()
        if text:
            ids = None if request.form.get("to") == "all" else [bot.ADMIN_ID]
            n = len(ids or db.broadcast_targets())
            BC["last"] = f"sending to {n} user(s)..."

            def done(ok, fail):
                BC["last"] = f"{time.strftime('%H:%M')} - delivered {ok}, failed {fail}"
            bot.broadcast(text, ids, done)
            flash(f"Broadcast started for {n} user(s)")
        return redirect("/broadcast")
    return page("broadcast", last=BC["last"], tab="broadcast")


@app.route("/orders/<order_no>/key", methods=["POST"])
def order_replace_key(order_no):
    back = request.referrer or "/orders"
    new = request.form.get("code", "").strip()
    with db.conn() as c:
        o = c.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
        if not o:
            flash("❌ Order not found")
            return redirect(back)
        if not new:
            sold = c.execute("SELECT plan_id FROM keys WHERE order_no=?", (order_no,)).fetchone()
            if not sold:
                sold = c.execute("SELECT pl.id plan_id FROM plans pl JOIN products p ON p.id=pl.product_id WHERE p.name=? AND pl.name=?",
                                 (o["product"], o["plan"])).fetchone()
            k = sold and c.execute("SELECT id, code FROM keys WHERE plan_id=? AND used=0 ORDER BY id LIMIT 1", (sold["plan_id"],)).fetchone()
            if not k or not c.execute("UPDATE keys SET used=1, order_no=? WHERE id=? AND used=0", (order_no, k["id"])).rowcount:
                flash("❌ No key in stock for this plan. Type the new key instead.")
                return redirect(back)
            new = k["code"]
        c.execute("UPDATE orders SET key=? WHERE order_no=?", (new, order_no))
    db.log_activity(o["user_id"], "Key replaced", f"{o['product']} · {o['plan']} · {order_no} · old: {o['key']}")
    bot.safe(bot.send, o["user_id"], f"♻️ <b>Your key was replaced</b>\n{bot.esc(o['product'])} · {bot.esc(o['plan'])}\nOrder: <code>{bot.esc(order_no)}</code>\n\n🔑 <code>{bot.esc(new)}</code>")
    flash("✅ Key replaced and sent to the user")
    return redirect(back)


@app.route("/orders.csv")
def orders_csv():
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["order_no", "user_id", "product", "plan", "price", "key", "time"])
    with db.conn() as c:
        for o in c.execute("SELECT * FROM orders ORDER BY id DESC"):
            w.writerow([o["order_no"], o["user_id"], o["product"], o["plan"], o["price"], o["key"], o["created"]])
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=orders.csv"})


# ------------------------------------------------------------------ Part 4: QR payment page, webhook, payments, coupons
@app.route("/pay/<token>")
def pay_page(token):
    p = db.pay_by_token(token)
    if not p:
        return "Payment not found", 404
    u = db.user(p["user_id"])
    exp = int(db.get("pay_expire", "10") or 10) * 60
    left = max(int(p["created"] + exp - time.time()), 0)
    if p["status"] == "pending" and left <= 0:
        db.pay_update(p["pay_no"], status="expired")
        p = db.pay_get(p["pay_no"])
    qr = ""
    if p["status"] == "pending" and segno and (p["upi_uri"] or p["pay_url"]):
        qr = segno.make(p["upi_uri"] or p["pay_url"], error="m").svg_inline(scale=6, border=1, dark="#000", light="#fff")
    return render_template_string(PAYPAGE, p=p, qr=qr, left=left, shop=db.get("pay_name") or db.get("shop_name"),
                                  sym=u["symbol"] if u else "₹", bot_user=bot.BOT_USERNAME["v"])


@app.route("/pay/<token>/status")
def pay_status(token):
    p = db.pay_by_token(token)
    return {"status": p["status"] if p else "none"}


@app.route("/paysys/token", methods=["POST"])
def paysys_token():
    f = request.form
    for k in ("ps_pt_mid", "ps_pt_upi", "ps_pt_shop"):
        if k in f:
            db.put(k, f[k].strip())
    if not db.get("ps_pt_mid") or not paysys.UPI_RE.match(db.get("ps_pt_upi")):
        flash("❌ Fill the Paytm Merchant ID and a valid UPI ID first, then press Generate.")
        return redirect("/settings")
    t = ptapi.new_token()
    if not db.get("ps_gw_token"):
        db.put("ps_gw_token", t)
    flash("✅ Paytm API token created. Copy it into step 2 (if empty it is filled for you), choose ON account = Paytm API, press Save & Connect.")
    return redirect("/settings")


@app.route("/paysys/connect", methods=["POST"])
def paysys_connect():
    f = request.form
    keys = ("ps_active", "ps_gw_url", "ps_gw_token", "ps_pt_mid", "ps_pt_upi", "ps_pt_shop",
            "ps_fp_gmail", "ps_fp_pw", "ps_fp_upi", "ps_fp_shop", "pay_expire")
    for k in keys:
        if k not in f:
            continue
        v = f[k].strip()
        if k == "ps_active" and v not in ("", "gateway", "paytm", "fampay"):
            continue
        if k == "ps_gw_type" and v not in ("paytm", "fampay"):
            continue
        if k == "ps_gw_url":
            v = v.rstrip("/")
            if v and not v.startswith(("http://", "https://")):
                v = "https://" + v
        if k == "pay_expire" and not (v.isdigit() and 1 <= int(v) <= 60):
            continue
        if k == "ps_fp_pw":
            v = "".join(v.split())
        db.put(k, v)
    ok, msg = paysys.connect_test()
    db.put("ps_connected", "1" if ok else "0")
    flash(("✅ " if ok else "❌ ") + msg)
    return redirect("/settings")


@app.route("/find")
def find_page():
    q = request.args.get("q", "").strip()
    return page("find", q=q, hits=db.find_order(q) if q else [], tab="find")


@app.route("/payments")
def payments():
    tabs = [("review", "To review"), ("pending", "Waiting"), ("paid", "Paid"), ("rejected", "Rejected"), ("expired", "Expired"), ("cancelled", "Cancelled"), ("all", "All")]
    st = request.args.get("s", "review")
    q = """SELECT p.*, u.name, u.symbol FROM pay_orders p LEFT JOIN users u ON u.id=p.user_id"""
    qs = request.args.get("q", "").strip()
    conds, args = [], []
    if qs:
        st = "all"
        conds.append("(p.pay_no LIKE ? OR p.txn LIKE ? OR u.name LIKE ? OR CAST(p.user_id AS TEXT)=?)")
        args += [f"%{qs}%", f"%{qs}%", f"%{qs}%", qs]
    elif st != "all":
        conds.append("p.status=?")
        args.append(st)
    with db.conn() as c:
        rows = c.execute(q + (" WHERE " + " AND ".join(conds) if conds else "") + " ORDER BY p.id DESC LIMIT 150", args).fetchall()
    return page("payments", rows=rows, s=st, tabs=tabs, tab="payments", qs=qs)


@app.route("/payments/<no>", methods=["POST"])
def payment_action(no):
    if request.form.get("a") == "ok":
        pp = db.pay_get(no)
        p = bot.complete_pay(no, (pp["txn"] if pp else "") or "ADMIN-" + time.strftime("%H%M%S"))
        flash("Approved and delivered" if p else "Already handled")
    else:
        p = bot.reject_pay(no)
        flash("Rejected, user informed" if p else "Already handled")
    return redirect(request.referrer or "/payments")


@app.route("/payproof/<no>")
def payproof(no):
    p = db.pay_get(no)
    data = bot.fetch_file(p["proof"]) if p and p["proof"] else None
    if not data:
        return "No proof", 404
    return Response(data, mimetype="image/jpeg")


@app.route("/coupons", methods=["GET", "POST"])
def coupons():
    if request.method == "POST":
        a, f = request.form.get("a"), request.form
        code = "".join(ch for ch in f.get("code", "").upper() if ch.isalnum())[:32]
        with db.conn() as c:
            if a == "add" and code:
                kind = "flat" if f.get("kind") == "flat" else "percent"
                val = num(f.get("value"))
                if val <= 0 or (kind == "percent" and val > 100):
                    flash("Invalid value")
                else:
                    days = int(num(f.get("days")))
                    c.execute("INSERT OR REPLACE INTO coupons(code,kind,value,max_uses,used,expires,active,created) VALUES(?,?,?,?,COALESCE((SELECT used FROM coupons WHERE code=?),0),?,1,?)",
                              (code, kind, val, int(num(f.get("max_uses"))), code, int(time.time()) + days * 86400 if days else 0, int(time.time())))
                    flash("Coupon saved")
            elif a == "toggle" and code:
                c.execute("UPDATE coupons SET active=1-active WHERE code=?", (code,))
            elif a == "del" and code:
                c.execute("DELETE FROM coupons WHERE code=?", (code,))
        return redirect("/coupons")
    with db.conn() as c:
        rows = c.execute("SELECT * FROM coupons ORDER BY created DESC").fetchall()
    return page("coupons", rows=rows, tab="coupons")


# ------------------------------------------------------------------ PART 10: Panel API
def _panel_counts():
    with db.conn() as c:
        return (c.execute("SELECT COUNT(*) FROM products WHERE api_pid>0").fetchone()[0],
                c.execute("SELECT COUNT(*) FROM plans WHERE api_plan_id>0").fetchone()[0])


@app.route("/panel")
def panel_page():
    rp, up = panel.markups()
    ex_u, ex_r = panel.calc(100, rp, up)
    np_, nl = _panel_counts()
    return page("panel", tab="panel", rp=rp, up=up, ex_r=ex_r, ex_u=ex_u, np=np_, nl=nl, default_url=panel.DEFAULT_URL)


@app.route("/panel/connect", methods=["POST"])
def panel_connect():
    f = request.form
    url = f.get("panel_url", "").strip().rstrip("/")
    if url and not url.startswith("http"):
        url = "https://" + url
    if not url:
        flash("❌ Paste your panel link (Server URL) first.")
        return redirect("/panel")
    db.put("panel_url", url)
    db.put("panel_token", f.get("panel_token", "").strip())
    ok, msg = panel.connect_test()
    db.put("panel_connected", "1" if ok else "0")
    flash(("✅ " if ok else "❌ ") + msg)
    return redirect("/panel")


@app.route("/panel/balance", methods=["POST"])
def panel_balance():
    f = request.form
    if f.get("panel_token", "").strip() and f.get("panel_token").strip() != db.get("panel_token"):
        db.put("panel_token", f.get("panel_token").strip())      # token typed but not saved yet
    try:
        flash("💰 Panel balance: ₹%.2f" % panel.balance())
    except panel.PanelError as e:
        flash("❌ " + e.msg)
    return redirect("/panel")


@app.route("/panel/markup", methods=["POST"])
def panel_markup():
    f = request.form
    try:
        r, u = float(f.get("mk_reseller", "")), float(f.get("mk_user", ""))
        if not (0 <= r <= 10000 and 0 <= u <= 10000):
            raise ValueError
    except ValueError:
        flash("Enter the percentages as numbers (0 or more)")
        return redirect("/panel")
    db.put("panel_mk_reseller", ("%g" % r))
    db.put("panel_mk_user", ("%g" % u))
    if f.get("a") == "apply":
        flash(f"Saved. Reseller +{r:g}% · User +{u:g}% applied to {panel.reprice_all(force=True)} plan(s).")
    else:
        flash("Percentages saved. New products use them. Press 'Save & apply to ALL products' to update the existing ones.")
    return redirect("/panel")


@app.route("/panel/auto", methods=["POST"])
def panel_auto():
    f = request.form
    db.put("panel_autosync", "0" if f.get("panel_autosync") == "0" else "1")
    v = f.get("panel_sync_min", "").strip()
    if v.isdigit() and 5 <= int(v) <= 1440:
        db.put("panel_sync_min", v)
    flash("Saved")
    return redirect("/panel")


@app.route("/panel/sync", methods=["POST"])
def panel_sync():
    try:
        ul, nl, miss = panel.sync_existing()
        flash(f"✅ Synced: {ul} plan price(s) refreshed, {nl} new plan(s) added" + (f", ⚠️ {miss} plan(s) no longer on the panel (buying them will fail - hide them)" if miss else ""))
    except panel.PanelError as e:
        flash("❌ " + e.msg)
    return redirect("/panel")


@app.route("/panel/products")
def panel_products():
    try:
        plist = panel.products()
    except panel.PanelError as e:
        flash("❌ " + e.msg)
        return redirect("/panel")
    with db.conn() as c:
        have = {r["api_pid"] for r in c.execute("SELECT api_pid FROM products WHERE api_pid>0")}
    rp, up = panel.markups()
    rows = []
    for p in plist:
        try:
            pid = int(p.get("product_id"))
        except (TypeError, ValueError):
            continue
        pls = []
        for pl in (p.get("plans") or []):
            base = panel._f(pl.get("price"))
            u_, r_ = panel.calc(base, rp, up)
            pls.append({"name": pl.get("name"), "base": base, "usr": u_, "res": r_})
        rows.append({"id": pid, "name": p.get("name") or f"Product {pid}", "plans": pls, "added": pid in have})
    rows.sort(key=lambda r: r["added"])                 # NEW products first
    return page("panelprod", tab="panel", rows=rows, rp=("%g" % rp), up=("%g" % up), n_new=sum(1 for r in rows if not r["added"]))


@app.route("/rgapi-admin/style", methods=["POST"])
def rgapi_style():
    f = request.form
    color = f.get("api_btn_color", "primary")
    eid = f.get("api_btn_emoji", "").strip()
    if eid and not eid.isdigit():
        flash("❌ Emoji ID must be digits only")
        return redirect("/rgapi-admin")
    db.put("api_btn_color", color if color in ("primary", "success", "danger", "plain") else "primary")
    db.put("api_btn_emoji", eid)
    for k, n in (("api_btn_text", 40), ("api_title", 30), ("api_docs_title", 30), ("api_docs_note", 2000)):
        db.put(k, f.get(k, "").strip()[:n])
    flash("✅ Saved")
    return redirect("/rgapi-admin")


@app.route("/rgapi-admin")
def rgapi_admin():
    q = request.args.get("q", "").strip()
    found = db.search_users(q, "all", "new", 15, 0)[0] if q else []
    return page("rgapiadm", q=q, found=found, on=rgapi.enabled_users(), tab="rgapi", title="API")


@app.route("/panel/add", methods=["POST"])
def panel_add():
    f = request.form
    ids, plist = None, None
    if f.get("a") == "allnew":                           # V18: every product that is not in the shop yet
        try:
            plist = panel.products()
        except panel.PanelError as e:
            flash("❌ " + e.msg)
            return redirect("/panel/products")
        with db.conn() as c:
            have = {r["api_pid"] for r in c.execute("SELECT api_pid FROM products WHERE api_pid>0")}
        ids = [int(p["product_id"]) for p in plist if str(p.get("product_id", "")).isdigit() and int(p["product_id"]) not in have]
        if not ids:
            flash("No new products - everything on the panel is already in your shop")
            return redirect("/panel/products")
    elif f.get("a") != "all":
        ids = [int(x) for x in f.getlist("pid") if x.isdigit()]
        if not ids:
            flash("Select at least one product")
            return redirect("/panel/products")
    try:
        np_, nl, ul = panel.import_products(ids, plist)   # read fresh from the panel
    except panel.PanelError as e:
        flash("❌ " + e.msg)
        return redirect("/panel/products")
    cid = cat_of(f)
    if cid:
        with db.conn() as c:
            cond = "cat_id=0 OR cat_id NOT IN (SELECT id FROM categories)"
            if ids is None:
                c.execute(f"UPDATE products SET cat_id=? WHERE api_pid>0 AND ({cond})", (cid,))
            elif ids:
                c.execute(f"UPDATE products SET cat_id=? WHERE api_pid IN ({','.join('?' * len(ids))}) AND ({cond})", [cid] + ids)
        db.emoji_clear()
    flash(f"✅ {np_} new product(s), {nl} new plan(s) added, {ul} existing plan(s) refreshed. Prices are set by your % automatically.")
    return redirect("/products")
