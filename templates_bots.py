"""Pages for Bot Make v2 (plans -> buy with wallet -> create form -> panel link).
install(T, _P) is called from templates_ui2.py before the admin menu is turned into the hamburger drawer."""

BOT_ICON = ('<rect width="18" height="10" x="3" y="11" rx="2"/><circle cx="12" cy="5" r="2"/><path d="M12 7v4"/>'
            '<line x1="8" x2="8" y1="16" y2="16"/><line x1="16" x2="16" y1="16" y2="16"/>')

_CSS = """<style>
.bmp{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px;margin-top:12px}
.bmp a.pc{display:block;text-align:center;padding:18px 10px;border-radius:16px;border:1px solid var(--bd);background:rgba(139,92,246,.08);text-decoration:none;color:inherit;transition:.15s}
.bmp a.pc:hover{border-color:var(--ac);box-shadow:var(--gl);transform:translateY(-2px)}
.bmp .d{font-size:22px;font-weight:800}.bmp .p{font-size:17px;margin-top:6px;color:var(--ac2);font-weight:700}.bmp .s{font-size:12px;color:var(--mu);margin-top:6px}
.pg{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:12px;margin-top:14px}
.pg a{position:relative;overflow:hidden;display:flex;flex-direction:column;align-items:center;gap:6px;padding:22px 10px 12px;border-radius:20px;border:1px solid var(--bd);
background:linear-gradient(160deg,rgba(139,92,246,.18),rgba(34,211,238,.05));color:inherit;text-decoration:none;transition:.18s;box-shadow:0 8px 22px rgba(0,0,0,.18)}
.pg a::before{content:'';position:absolute;top:0;left:0;right:0;height:4px;background:linear-gradient(90deg,var(--ac),var(--ac2))}
.pg a:hover{transform:translateY(-3px);border-color:var(--ac)}.pg a.best{border:2px solid #f59e0b}
.pg em{font-style:normal;font-size:10px;font-weight:800;letter-spacing:.08em;background:#f59e0b;color:#111;border-radius:99px;padding:3px 9px}
.pg .d{font-size:13px;font-weight:700;text-transform:uppercase;letter-spacing:.08em;color:var(--mu)}.pg .p{font-size:27px;font-weight:900}.pg .s{font-size:12px;color:var(--mu)}
.pg .go{width:100%;text-align:center;margin-top:6px;padding:9px;border-radius:12px;font-weight:800;font-size:13px;color:#fff;background:linear-gradient(135deg,var(--ac),var(--ac2))}
.bact{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}.bact form{flex:1;min-width:120px}.bact button{width:100%;min-height:44px}
.bed>summary{cursor:pointer;list-style:none;text-align:center;margin-top:10px;padding:12px;border-radius:12px;border:1px solid var(--ac);font-weight:800}
.bmo{display:inline-flex;align-items:center;justify-content:center;gap:10px;width:100%;padding:15px;border-radius:14px;font-size:16px;font-weight:800;text-decoration:none;
background:linear-gradient(135deg,var(--ac),var(--ac2));color:#fff!important;margin-top:14px;letter-spacing:.04em}
.bmk{background:rgba(0,0,0,.25);border:1px dashed var(--bd);border-radius:12px;padding:10px 12px;margin-top:10px;word-break:break-all;font-size:13px}
.bmi{display:grid;gap:6px;margin-top:10px;font-size:13.5px}.bmi div{display:flex;justify-content:space-between;gap:10px;border-bottom:1px solid rgba(255,255,255,.06);padding:5px 0}
.bmi span:first-child{color:var(--mu)}
.bmf label{display:block;margin:14px 0 4px;font-size:13px;color:var(--mu)}.bmf input{width:100%}
.bmn{margin-top:12px;padding:12px;border-radius:12px;background:rgba(34,211,238,.08);border:1px solid rgba(34,211,238,.25);font-size:13px;line-height:1.55}
</style>"""

RESELLER_PAGE = r"""{% extends 'rbase.html' %}{% block c %}""" + _CSS + r"""
<div class=hd>{{ic('bot',24)}} BOT MAKE</div>
<div class=bal><small>WALLET BALANCE</small><b>{{r.balance|cur}}</b><span style="color:rgba(255,255,255,.85)"><a href="/wallet" style="color:#fff;text-decoration:underline">Add money</a></span></div>

{% if slots %}
<div class=card id=slots><h3>{{ic('check',20)}} Paid - create your bot now</h3>
<div class=mu>You already paid for these. Fill the small form to build the bot.</div>
{% for s in slots %}<div class=row style="margin-top:10px;gap:10px;flex-wrap:wrap;justify-content:space-between"><div><b>{{s.plan_days|daystxt}}</b> bot <span class=mu>- paid {{s.price|cur}} on {{s.created|dt}}</span></div>
<a class="btn" href="/bot-make/new/{{s.id}}">Create now</a></div>{% endfor %}</div>
{% endif %}

{% for b in bots %}{% set s=states[b.instance_id] %}{% set e=envs[b.instance_id] %}
<div class=card id="bot-{{b.instance_id}}">
<div style="display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;align-items:center">
<h3 style="margin:0">{{ic('bot',20)}} {{b.bot_name}}</h3>
<div>{% if s=='running' %}<span class="pill a">Running</span>{% elif s=='starting' %}<span class="pill c">Starting...</span>{% elif s=='stopped' %}<span class="pill e">Stopped</span>{% elif s=='expired' %}<span class="pill e">Expired</span>{% else %}<span class="pill c">Restarting...</span>{% endif %}</div></div>
{% if s=='expired' %}<div class="flash err" style="margin-top:12px">{{ic('x',18)}} <b>Plan expired.</b> Your bot is stopped and its panel is offline. Press <b>Renew</b> below - all your data is kept.</div>
{% else %}<a class=bmo href="/b/{{b.instance_id}}/" target=_blank rel=noopener>{{ic('arrow',20)}} OPEN ADMIN PANEL</a>{% endif %}
<div class=bmk><span class=mu>Panel link:</span> <span class=lnk data-p="/b/{{b.instance_id}}/"></span>
<button type=button class=o style="margin-left:8px;padding:4px 10px" onclick="var t=location.origin+this.parentNode.querySelector('.lnk').dataset.p;navigator.clipboard&&navigator.clipboard.writeText(t);this.textContent='Copied'">Copy</button></div>
<div class=bmi>
<div><span>Shop name</span><b>{{b.bot_name}}</b></div>
<div><span>Plan</span><b>{{b.plan_days|daystxt}}</b></div>
<div><span>Valid until</span><b>{{b.expires_at|dt}} <span class=mu>({{b.expires_at|leftxt}})</span></b></div>
<div><span>Admin chat ID</span><code>{{b.admin_id}}</code></div>
<div><span>Panel username</span><code>{{b.panel_user}}</code></div>
<div><span>Panel password</span><span><code class=pw data-v="{{e.get('panel_pass','')}}">••••••••</code> <a href="#" onclick="var c=this.parentNode.querySelector('.pw');if(c.textContent.indexOf('•')===0){c.textContent=c.dataset.v;this.textContent='hide'}else{c.textContent='••••••••';this.textContent='show'}return false">show</a></span></div>
</div>
<div class=bact>
{% if s!='expired' %}{% if s=='stopped' %}<form method=post action="/bot-make/{{b.instance_id}}/start"><button class=g>{{ic('check',16)}} Start bot</button></form>
{% else %}<form method=post action="/bot-make/{{b.instance_id}}/stop" onsubmit="return confirm('Stop your bot? Customers cannot use it until you start it again.')"><button class=r>Stop bot</button></form>
<form method=post action="/bot-make/{{b.instance_id}}/restart"><button class=o>Restart</button></form>{% endif %}{% endif %}
<form method=post action="/bot-make/{{b.instance_id}}/delete" onsubmit="return confirm('DELETE this bot? All its data is removed forever and no money is refunded.')"><button class=r>Delete bot</button></form></div>
<details class=bed><summary>Edit name / username / password</summary>
<form method=post action="/bot-make/{{b.instance_id}}/settings" class=bmf>
<label>Shop name</label><input name=name maxlength=40 required value="{{b.bot_name}}" autocomplete=off>
<label>Telegram chat ID (admin)</label><input name=chat_id required inputmode=numeric pattern="[0-9]{5,15}" value="{{b.admin_id}}" autocomplete=off>
<label>Admin panel username</label><input name=panel_user required minlength=3 maxlength=32 value="{{b.panel_user}}" autocomplete=off autocapitalize=off spellcheck=false>
<label>New panel password <span class=mu>(leave empty to keep the old one)</span></label><input name=panel_pass type=password minlength=6 maxlength=64 autocomplete=new-password>
<button class=genb style="margin-top:14px">SAVE &amp; APPLY</button></form>
<div class=mu style="margin-top:6px">The bot restarts for a few seconds so the new name shows everywhere.</div></details>
{% if plans %}<div style="margin-top:12px"><div class=mu style="margin-bottom:6px"><b>Renew</b> - the days are added to your bot{% if s!='expired' %} after the current end date{% endif %}:</div>
<div class=pg style="margin-top:0">{% for p in plans %}<a href="/bot-make/{{b.instance_id}}/renew/{{p.id}}"><span class=d>+{{p.days|daystxt}}</span><span class=p>{{p.price|cur}}</span><span class=go>Renew</span></a>{% endfor %}</div></div>{% endif %}

{% if s!='expired' %}<div class=bmn><b>Next step:</b> open the panel, log in with the username and password above, go to <b>Bot Token</b> in the menu and paste the token you got from <b>@BotFather</b>. Your bot starts working at once.</div>{% endif %}
{% if s in ('starting','down','gaveup') %}<script>setTimeout(function(){(window.rgReload?rgReload():location.reload())},6000)</script>{% endif %}
</div>
{% endfor %}
<script>document.querySelectorAll('.lnk').forEach(function(x){x.textContent=location.origin+x.dataset.p})</script>

<div class=card><h3>{{ic('plus',20)}} Buy a bot</h3>
{% if full %}<div class=hint>Bot creation is full right now. Please contact the admin.</div>
{% elif not plans %}<div class=hint>No bot plan is available yet. Please contact the admin.</div>
{% else %}<div class=mu>Choose a plan. The price is taken from your wallet only after you press <b>Confirm</b> on the next page.</div>
{% set low = namespace(v=None) %}{% for p in plans %}{% if low.v is none or p.price/p.days < low.v %}{% set low.v = p.price/p.days %}{% endif %}{% endfor %}
<div class=pg>{% for p in plans %}{% set top = plans|length > 1 and p.price/p.days == low.v %}<a href="/bot-make/buy/{{p.id}}" class="{{'best' if top}}">{% if top %}<em>BEST VALUE</em>{% endif %}<span class=d>{{p.days|daystxt}}</span><span class=p>{{p.price|cur}}</span><span class=s>{{(p.price/p.days)|cur}} per day</span><span class=go>Buy now</span></a>{% endfor %}</div>
{% endif %}</div>
{% endblock %}"""

BUY_PAGE = r"""{% extends 'rbase.html' %}{% block c %}""" + _CSS + r"""
<div class=hd>{{ic('bot',24)}} CONFIRM PURCHASE</div>
<div class=card><h3>{{plan.days|daystxt}} bot</h3>
<div class=bmi>
<div><span>Plan</span><b>{{plan.days|daystxt}}</b></div>
<div><span>Price</span><b>{{plan.price|cur}}</b></div>
<div><span>Your wallet</span><b>{{r.balance|cur}}</b></div>
<div><span>Wallet after payment</span><b {% if not enough %}style="color:#fb7185"{% endif %}>{{(r.balance-plan.price)|cur if enough else 'not enough'}}</b></div>
</div>
{% if enough %}
<form method=post><input type=hidden name=nonce value="{{nonce}}">
<button class=genb style="font-size:16px;letter-spacing:.06em" onclick="this.form.dataset.go=1">{{ic('check',20)}} CONFIRM &amp; PAY {{plan.price|cur}}</button></form>
<div class=mu style="margin-top:10px">{{plan.price|cur}} is taken from your wallet right now. Next you give your shop name and your Telegram chat ID.</div>
{% else %}
<div class="flash err" style="margin-top:12px">Your wallet has not enough money for this plan.</div>
<a class="btn" href="/wallet" style="margin-top:10px">Add money to wallet</a>
{% endif %}
<a class="btn o" href="/bot-make" style="margin-top:12px;background:none;border:1px solid var(--bd);box-shadow:none">Cancel</a>
</div>
{% endblock %}"""

NEW_PAGE = r"""{% extends 'rbase.html' %}{% block c %}""" + _CSS + r"""
<div class=hd>{{ic('bot',24)}} CREATE YOUR BOT</div>
<div class=card><h3>{{o.plan_days|daystxt}} bot - paid {{o.price|cur}}</h3>
<form method=post class=bmf id=bmf>
<label>Shop name <span class=mu>(this name appears everywhere inside your bot, from A to Z)</span></label>
<input name=name maxlength=40 required placeholder="e.g. My Cheat Shop" value="{{f.get('name','')}}" autocomplete=off>
<label>Telegram chat ID <span class=mu>(your numeric Telegram ID - this account becomes the bot's admin)</span></label>
<input name=chat_id required inputmode=numeric pattern="[0-9]{5,15}" placeholder="e.g. 123456789" value="{{f.get('chat_id','')}}" autocomplete=off>
<label>Admin panel username</label>
<input name=panel_user required minlength=3 maxlength=32 placeholder="e.g. myshop" value="{{f.get('panel_user','')}}" autocomplete=off autocapitalize=off spellcheck=false>
<label>Admin panel password <span class=mu>(at least 6 characters)</span></label>
<input name=panel_pass id=pp type=password required minlength=6 maxlength=64 autocomplete=new-password>
<label style="display:flex;align-items:center;gap:8px;margin-top:8px"><input type=checkbox style="width:auto" onclick="document.getElementById('pp').type=this.checked?'text':'password'"> show password</label>
<button class=genb id=bmb style="margin-top:18px">{{ic('bot',20)}} CREATE BOT</button>
</form>
<div class=bmn>After you press CREATE, your <b>admin panel link</b> appears. Make a bot in <b>@BotFather</b> if you do not have one yet - you paste its token inside the panel.</div>
<script>document.getElementById('bmf').addEventListener('submit',function(){var b=document.getElementById('bmb');setTimeout(function(){b.disabled=true;b.textContent='Creating... please wait'},0)})</script>
</div>
{% endblock %}"""

RENEW_PAGE = r"""{% extends 'rbase.html' %}{% block c %}""" + _CSS + r"""
<div class=hd>{{ic('bot',24)}} RENEW BOT</div>
<div class=card><h3>{{b.bot_name}} &nbsp;+&nbsp;{{plan.days|daystxt}}</h3>
<div class=bmi>
<div><span>Now valid until</span><b>{{b.expires_at|dt}} ({{b.expires_at|leftxt}})</b></div>
<div><span>Adding</span><b>{{plan.days|daystxt}}</b></div>
<div><span>New end date</span><b>{{new_end|dt}}</b></div>
<div><span>Price</span><b>{{plan.price|cur}}</b></div>
<div><span>Your wallet</span><b>{{r.balance|cur}}</b></div>
<div><span>Wallet after payment</span><b {% if not enough %}style="color:#fb7185"{% endif %}>{{(r.balance-plan.price)|cur if enough else 'not enough'}}</b></div>
</div>
{% if enough %}
<form method=post><input type=hidden name=nonce value="{{nonce}}">
<button class=genb style="font-size:16px;letter-spacing:.06em">{{ic('check',20)}} CONFIRM &amp; PAY {{plan.price|cur}}</button></form>
<div class=mu style="margin-top:10px">{{plan.price|cur}} is taken from your wallet right now. If the bot is expired it starts again at once.</div>
{% else %}
<div class="flash err" style="margin-top:12px">Your wallet has not enough money for this plan.</div>
<a class="btn" href="/wallet" style="margin-top:10px">Add money to wallet</a>
{% endif %}
<a class="btn o" href="/bot-make#bot-{{b.instance_id}}" style="margin-top:12px;background:none;border:1px solid var(--bd);box-shadow:none">Cancel</a>
</div>
{% endblock %}"""

ADMIN_PAGE = r"""{% extends 'abase.html' %}{% block c %}""" + _CSS + r"""<h2>{{ic('bot',24)}} Reseller Bots</h2>
{% if not code_ok %}<div class="flash err">Bot code is missing - no bot can start. Upload the bot code zip in the card "Bot code" below.</div>{% endif %}

<div class=card><h3>{{ic('bot',20)}} Bot code <span class=mu style="font-weight:400">(upload here - no GitHub needed)</span></h3>
<div class=row style="gap:8px;flex-wrap:wrap;margin-bottom:8px">
{% if code.source=='uploaded' %}<span class=pill style="background:#16a34a;color:#fff;padding:3px 10px;border-radius:99px">Using: UPLOADED code</span>
{% elif code.source=='github' %}<span class=pill style="background:#2563eb;color:#fff;padding:3px 10px;border-radius:99px">Using: folder rgbot (GitHub)</span>
{% else %}<span class=pill style="background:#dc2626;color:#fff;padding:3px 10px;border-radius:99px">Bot code MISSING</span>{% endif %}
{% if code.files %}<span class=mu>{{code.files}} python files, {{code.kb}} KB, start file <code>{{code.main}}</code>{% if code.when %}, changed {{code.when|dt}}{% endif %}</span>{% endif %}</div>
<form method=post action="/admin/bots/code/upload" enctype=multipart/form-data class=row style="gap:8px;flex-wrap:wrap">
<input type=file name=file accept=".zip" required>
<label class=mu style="display:flex;align-items:center;gap:6px"><input type=checkbox name=restart value=1 checked style="width:auto"> restart running bots</label>
<button class=g>Upload bot code</button></form>
<div class=mu style="margin-top:8px">Upload the bot zip (the files of the bot, or the whole folder <code>rgbot</code> zipped). It is checked first (start file + syntax); a broken zip changes nothing. The old code is kept one step back.
Uploaded code is used before the GitHub folder, and it is inside "Backup all bots (.zip)", so Restore brings it back after a redeploy.</div>
<div class=row style="margin-top:8px;gap:8px;flex-wrap:wrap">
{% if code.source!='missing' %}<a href="/admin/bots/code/download"><button type=button class=o>Download current bot code</button></a>{% endif %}
{% if code.source=='uploaded' %}<form method=post action="/admin/bots/code/remove" onsubmit="return confirm('Remove the uploaded code and use the folder rgbot again?')"><button class=r>Remove uploaded code</button></form>{% endif %}</div>
</div>

<div class=card><h3>{{ic('dollar',20)}} Bot plans <span class=mu style="font-weight:400">(what resellers can buy)</span></h3>
<div class=tw><table>
<tr><th>Days</th><th>Price</th><th>On sale</th><th></th></tr>
{% for p in plans %}<tr><form method=post action="/admin/bots/plan/{{p.id}}/save">
<td><b>{{p.days|daystxt}}</b></td>
<td><input name=price type=number step=any min=0 value="{{p.price|money}}" style="width:110px"></td>
<td><input type=checkbox name=active value=1 {{'checked' if p.active}} style="width:auto"></td>
<td style="white-space:nowrap"><button class=g>Save</button></form>
<form method=post action="/admin/bots/plan/{{p.id}}/delete" style="display:inline" onsubmit="return confirm('Delete this plan? Bots already bought stay.')"><button class=r>Delete</button></form></td></tr>
{% else %}<tr><td colspan=4 class=mu>No plan yet - add one below (example: 1 day, 3 days, 7 days, 30 days).</td></tr>{% endfor %}
</table></div>
<form method=post action="/admin/bots/plan/add" class=row style="margin-top:12px;gap:8px;flex-wrap:wrap">
<span class=mu>New plan:</span><input name=days type=number min=1 max=3650 required placeholder="days (7)" style="width:110px">
<input name=price type=number step=any min=0 required placeholder="price" style="width:110px"><button class=g>+ Add plan</button></form>
</div>

<div class=card>
<div class=mu>Every bot also needs a Telegram admin chat ID from its reseller. Your own ID (Admin &gt; Telegram) <code>{{owner or 'not set'}}</code> only gets the "new bot" alerts.</div>
<form method=post class=row style="margin-top:10px"><input type=hidden name=action value=max>
<span class=mu>Max bots (sold + unused):</span><input name=max value="{{maxb}}" inputmode=numeric style="width:90px"><button class=g>Save</button></form>
<form method=post class=row style="margin-top:10px;flex-wrap:wrap;gap:8px"><input type=hidden name=action value=owner>
<span class=mu>Telegram ID for bot alerts + hourly backup:</span><input name=owner_chat value="{{owner_chat}}" inputmode=numeric style="width:160px"><button class=g>Save</button></form>
<div class=row style="margin-top:6px;gap:10px;flex-wrap:wrap"><span class=mu>Every hour a zip of ALL bots (databases + logins) is sent there. Last: <b>{% if bk_last %}{{bk_last|dt}}{% else %}never{% endif %}</b> {% if bk_status %}- {{bk_status}}{% endif %}</span>
<form method=post style="display:inline"><input type=hidden name=action value=backup_now><button class=o>Send backup now</button></form></div>
<div class=mu>Open the site's Telegram bot and press /start with that ID once, otherwise Telegram cannot deliver.</div>
<form method=post class=row style="margin-top:10px;flex-wrap:wrap;gap:8px"><input type=hidden name=action value=site>
<span class=mu>Site address for bot links:</span><input name=site value="{{site_set}}" placeholder="{{site or 'https://your-site.com'}}" style="min-width:240px"><button class=g>Save</button></form>
<div class=mu style="margin-top:4px">Now used: <code>{{site or 'not known yet - open this page from your real site address'}}</code> (found automatically; type it only if payment links inside bots look wrong).</div>
<form method=post action="/admin/bots/restart-all" style="margin-top:12px" onsubmit="return confirm('Restart every running bot now?')"><button class=o>Restart all bots (apply new code / site address)</button></form>
<div class=row style="margin-top:12px;gap:10px;flex-wrap:wrap">
<a href="/admin/bots/backup"><button type=button class=o>{{ic('save',16)}} Backup all bots (.zip)</button></a>
<form method=post action="/admin/bots/restore" enctype=multipart/form-data class=row style="gap:8px"><input type=file name=file accept=".zip" required><button class=o onclick="return confirm('Restore bots from this backup?')">Restore</button></form></div>
<div class=mu style="margin-top:8px">Render free disk is wiped on every redeploy: download the bots backup after changes and restore it after a redeploy. The backup contains panel passwords and bot tokens - keep it private.</div>
</div>

{% for b in rows %}{% set s=states[b.instance_id] %}
<div class=card>
<div style="display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;align-items:center">
<div><b style="font-size:17px">{{b.bot_name}}</b>{% if b.ver<2 %} <span class="pill e">OLD SYSTEM</span>{% endif %}
<div class=mu>Reseller: <b>{{b.reseller_name or '-'}}</b> &middot; Chat ID: <code>{{b.admin_id}}</code> &middot; made {{b.created|dt}}
{% if b.ver>=2 %}&middot; {{b.plan_days|daystxt}} &middot; valid until <b>{{b.expires_at|dt}}</b> ({{b.expires_at|leftxt}}){% endif %}</div></div>
<div>{% if s=='running' %}<span class="pill a">Running</span>{% elif s=='starting' %}<span class="pill c">Starting</span>{% elif s=='stopped' %}<span class="pill e">Stopped</span>{% elif s=='expired' %}<span class="pill e">Expired</span>{% elif s=='gaveup' %}<span class="pill e">Crashing</span>{% elif s=='old' %}<span class="pill e">Old</span>{% else %}<span class="pill c">Restarting</span>{% endif %}</div></div>
{% if b.note %}<div class=hint style="margin-top:8px">{{b.note}}</div>{% endif %}
{% if b.ver>=2 %}{% set e=envs[b.instance_id] %}
<div class=row style="margin-top:10px;gap:8px;flex-wrap:wrap"><a class="btn" href="/admin/bots/{{b.instance_id}}/enter" target=_blank rel=noopener>Open panel (auto login)</a>
<form method=post action="/admin/bots/{{b.instance_id}}/resend" style="display:inline"><button class=o>Send login to my Telegram</button></form>
<span class=mu>login: <code>{{b.panel_user}}</code> / <code>{{e.get('panel_pass','')}}</code></span></div>
<div class=row style="margin-top:12px;gap:8px;flex-wrap:wrap">
{% if b.desired=='stopped' %}<form method=post action="/admin/bots/{{b.instance_id}}/start"><button class=g>Start</button></form>
{% else %}<form method=post action="/admin/bots/{{b.instance_id}}/stop" onsubmit="return confirm('Stop this bot?')"><button class=r>Stop</button></form>{% endif %}
<form method=post action="/admin/bots/{{b.instance_id}}/restart"><button class=o>Restart</button></form>
<form method=post action="/admin/bots/{{b.instance_id}}/extend" class=row style="gap:6px"><input name=days type=number min=1 max=3650 required placeholder="+ days" style="width:90px"><button class=g>Add days</button></form>
<a href="/admin/bots/{{b.instance_id}}/log" target=_blank><button type=button class=o>Log</button></a>
<a href="/admin/bots/{{b.instance_id}}/db.download"><button type=button class=o>{{ic('save',16)}} Database</button></a>
<form method=post action="/admin/bots/{{b.instance_id}}/delete" onsubmit="return confirm('DELETE this bot and its whole database? This cannot be undone.')"><button class=r>{{ic('x',16)}} Delete</button></form></div>
<form method=post action="/admin/bots/{{b.instance_id}}/db" enctype=multipart/form-data class=row style="margin-top:10px;gap:8px;flex-wrap:wrap" onsubmit="return confirm('Replace this bot database with the uploaded one? The bot restarts. A safety copy of the old database is kept.')">
<span class=mu>Add / restore database (.db or .zip):</span><input type=file name=file accept=".db,.sqlite,.sqlite3,.zip" required><button class=o>Upload</button></form>
<form method=post action="/admin/bots/{{b.instance_id}}/code" enctype=multipart/form-data class=row style="margin-top:10px;gap:8px;flex-wrap:wrap">
<span class=mu>Code of THIS bot only ({{'own code' if b.instance_id in own else 'common code'}}):</span><input type=file name=file accept=".zip" required><button class=g>Upload &amp; Run</button>
<a href="/admin/bots/{{b.instance_id}}/code.download"><button type=button class=o>Download code</button></a></form>
{% else %}
<div class=row style="margin-top:12px"><form method=post action="/admin/bots/{{b.instance_id}}/delete" onsubmit="return confirm('Delete this old bot?')"><button class=r>{{ic('x',16)}} Delete</button></form></div>
{% endif %}
</div>
{% else %}<div class=card><span class=mu>No reseller has made a bot yet.</span></div>{% endfor %}

{% if saved %}<div class=card><h3>Saved codes</h3><div class=mu>Every uploaded code is kept here, also after a bot is deleted.</div>
{% for n in saved %}<div style="margin-top:6px"><a href="/admin/bots/code/saved/{{n}}">{{n}}</a></div>{% endfor %}</div>{% endif %}

{% if orders %}<div class=card><h3>{{ic('history',20)}} Latest purchases</h3><div class=tw><table>
<tr><th>When</th><th>Reseller</th><th>Plan</th><th>Paid</th><th>Status</th></tr>
{% for o in orders %}<tr><td>{{o.created|dt}}</td><td>{{o.reseller_name}}</td><td>{{o.plan_days|daystxt}}</td><td>{{o.price|cur}}</td>
<td>{% if o.kind=='renew' %}<span class="pill a">Renewed</span>{% elif o.status=='used' %}<span class="pill a">Bot made</span>{% else %}<span class="pill c">Waiting for form</span>{% endif %}</td></tr>{% endfor %}
</table></div></div>{% endif %}
{% endblock %}"""


def install(T, _P):
    _P["bot"] = BOT_ICON
    T["bot_make.html"] = RESELLER_PAGE
    T["bot_buy.html"] = BUY_PAGE
    T["bot_new.html"] = NEW_PAGE
    T["bot_renew.html"] = RENEW_PAGE
    T["admin_bots.html"] = ADMIN_PAGE
    link = '<a href="/bot-make" class="{{\'on\' if page==\'botmake\'}}">{{ic(\'bot\')}} Bot Make</a>\n<a href="/security"'
    assert '<a href="/security"' in T["rbase.html"]
    T["rbase.html"] = T["rbase.html"].replace('<a href="/security"', link, 1)       # directly above Security
    alink = '<a href="/admin/bots" class="{{\'on\' if page==\'bots\'}}">Bots</a><a href="/admin/gateway"'
    assert '<a href="/admin/gateway"' in T["abase.html"]
    T["abase.html"] = T["abase.html"].replace('<a href="/admin/gateway"', alink, 1)
