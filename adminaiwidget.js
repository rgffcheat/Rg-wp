(function(){
var C=window.ADMAI,SR=null,KEY='admai_chat',hist=[],busy=false,live=false,sound=false,cards={};
try{hist=JSON.parse(sessionStorage.getItem(KEY)||'[]')}catch(e){}
var st=document.createElement('style');st.textContent=
'#adF{position:fixed;right:16px;bottom:calc(16px + env(safe-area-inset-bottom,0px));width:62px;height:62px;border-radius:50%;border:0;padding:0;margin:0;z-index:900;cursor:pointer;color:#fff;font-size:26px;background:conic-gradient(from 200deg,#f59e0b,#ef4444,#d946ef,#f59e0b);box-shadow:0 10px 30px #f59e0baa;animation:adG 3s ease-in-out infinite}'+
'#adF small{position:absolute;bottom:-4px;left:50%;transform:translateX(-50%);background:#0a0d1c;border:1px solid #f59e0b;border-radius:99px;font:700 9px system-ui;padding:1px 6px;letter-spacing:.5px}'+
'@keyframes adG{50%{box-shadow:0 10px 44px #ef4444cc;transform:translateY(-3px)}}'+
'#adP{position:fixed;z-index:901;right:14px;bottom:14px;width:min(440px,calc(100vw - 20px));height:min(720px,calc(100dvh - 28px));display:none;flex-direction:column;border-radius:26px;overflow:hidden;color:#fff7ed;background:radial-gradient(120% 60% at 0 0,#7c2d12 0,transparent 60%),radial-gradient(90% 50% at 100% 0,#701a75 0,transparent 55%),#0b0a12;border:1px solid #ffffff22;box-shadow:0 30px 80px #000c;font:14px/1.55 system-ui,sans-serif}'+
'#adP.on{display:flex;animation:adU .28s ease-out}@keyframes adU{from{opacity:0;transform:translateY(24px) scale(.96)}}'+
'#adP button{width:auto;min-width:0;margin:0;box-shadow:none;font:inherit;color:inherit;cursor:pointer}'+
'.adH{display:flex;align-items:center;gap:9px;padding:14px 16px;border-bottom:1px solid #ffffff18}.adH b{display:block;font-size:15px}.adH small{color:#fcd34d}.adH span{flex:1;min-width:0}.adH button,.adB button.ic{background:#ffffff14;border:0;border-radius:50%;width:36px;height:36px;padding:0;flex:none}.adH button.on{background:#f59e0b55}'+
'.adO{width:38px;height:38px;border-radius:50%;flex:none;background:conic-gradient(#f59e0b,#ef4444,#d946ef,#f59e0b);animation:adS 5s linear infinite}@keyframes adS{to{transform:rotate(1turn)}}'+
'.adM{flex:1;overflow:auto;padding:14px;display:flex;flex-direction:column;gap:10px;overscroll-behavior:contain}'+
'.adMsg{max-width:90%;padding:10px 14px;border-radius:18px;white-space:pre-wrap;word-break:break-word;animation:adU .2s}.adMsg.ai{align-self:flex-start;background:#ffffff12;border:1px solid #ffffff16;border-bottom-left-radius:5px}.adMsg.u{align-self:flex-end;background:linear-gradient(135deg,#ea580c,#be185d);border-bottom-right-radius:5px}'+
'#adP .chip{display:inline-block;margin:6px 6px 0 0;padding:6px 13px;border-radius:99px;background:#f59e0b2e;border:1px solid #fbbf2477;text-decoration:none;color:#ffedd5;font-size:13px}'+
'.adC{align-self:stretch;border-radius:18px;border:1px solid #fbbf2455;background:#ffffff0d;padding:12px 14px}.adC.high{border-color:#f87171;background:#7f1d1d33}.adC h4{margin:0 0 6px;font-size:14px}.adC div.l{font-size:13px;color:#fde68a;margin:2px 0}.adC .bt{display:flex;gap:8px;margin-top:10px}.adC .bt button{flex:1;padding:9px;border-radius:12px;border:0;font-weight:700}.adC .y{background:linear-gradient(135deg,#16a34a,#059669)}.adC.high .y{background:linear-gradient(135deg,#dc2626,#be185d)}.adC .n{background:#ffffff1c}'+
'.adV{display:none;align-items:center;gap:10px;padding:10px 16px}.adV.on{display:flex}.adV canvas{flex:1;height:44px;min-width:0}'+
'.adB{display:flex;gap:8px;align-items:flex-end;padding:12px}.adB textarea{flex:1;min-width:0;margin:0;resize:none;height:44px;max-height:110px;border-radius:22px;padding:11px 15px;background:#ffffff12;border:1px solid #ffffff22;color:#fff;font:inherit}'+
'.adB button.ic{width:44px;height:44px;font-size:18px}#adMic.rec{background:#e11d48;animation:adG 1s infinite}#adGo{background:linear-gradient(135deg,#f59e0b,#ef4444)!important}'+
'@media(max-width:520px){#adP{right:0;bottom:0;width:100vw;height:100dvh;border-radius:0}}';
st.textContent+=":host{all:initial}*{box-sizing:border-box}button,textarea{-webkit-tap-highlight-color:transparent}\n#adP{background:linear-gradient(180deg,#14141f,#0b0b12)!important;font-family:Inter,system-ui,sans-serif!important;border:1px solid #ffffff14!important}\n#adF{background:linear-gradient(135deg,#f5b942,#f0567a)!important;display:grid;place-items:center}#adF small{color:#fff}\n.adH{gap:8px!important;background:#ffffff05}.adH b{letter-spacing:.2px}.adH small{color:#4ade80!important;font-size:12px}\n.adO{animation:none!important;background:linear-gradient(135deg,#f5b942,#f0567a)!important;box-shadow:0 0 22px #f5b94266;border-radius:14px!important}\n#adP .adH button,#adP .adB button.ic{width:40px!important;height:40px!important;min-height:0!important;padding:0!important;border-radius:50%!important;border:0;display:grid;place-items:center;flex:none;background:#ffffff0f;color:#e5e7f5}\n#adP .adB{margin:10px 12px 14px;padding:6px!important;gap:6px;align-items:center!important;background:#ffffff0d;border:1px solid #ffffff1c;border-radius:30px}\n#adP .adB textarea{height:40px;min-height:0;max-height:110px;background:transparent!important;border:0!important;outline:0;color:#f4f4fb!important;padding:9px 6px!important;margin:0;font:15px/22px system-ui,sans-serif}\n#adP .adB textarea::placeholder{color:#8b8ea8}\n#adP #adGo{background:linear-gradient(135deg,#f5b942,#f0567a)!important;color:#fff}#adP #adMic.rec{background:#e11d48!important}\n.adMsg{font-size:14.5px}.adMsg.u{background:linear-gradient(135deg,#f5b942,#f0567a)!important}";
function svg(n){var p={spark:'<path d="M12 2l2.2 6.6L21 11l-6.8 2.4L12 20l-2.2-6.6L3 11l6.8-2.4z"/><path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z"/>',head:'<path d="M4 15v-3a8 8 0 0116 0v3"/><rect x="3" y="14" width="4" height="7" rx="2"/><rect x="17" y="14" width="4" height="7" rx="2"/>',trash:'<path d="M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14"/>',x:'<path d="M6 6l12 12M18 6L6 18"/>',mic:'<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0014 0M12 18v3"/>',send:'<path d="M12 20V5M5 12l7-7 7 7"/>',stop:'<rect x="6" y="6" width="12" height="12" rx="2"/>',vol:'<path d="M4 9v6h4l5 4V5L8 9zM17 9a5 5 0 010 6"/>',mute:'<path d="M4 9v6h4l5 4V5L8 9zM17 9l5 6M22 9l-5 6"/>'}[n];return '<svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'+p+'</svg>'}
st.textContent+='.adH span{min-width:0}.adH b{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:14px!important}#adP .adH button{width:36px!important;height:36px!important}.adH{padding:12px 10px!important}.adO{display:grid;place-items:center;color:#fff;width:36px!important;height:36px!important}.hero{margin:auto auto 8px;width:84px;height:84px;flex:none;border-radius:28px;display:grid;place-items:center;color:#fff;background:linear-gradient(135deg,#f5b942,#f0567a);box-shadow:0 14px 45px #f5b94266;animation:hf 3s ease-in-out infinite}.hero svg{width:44px;height:44px}@keyframes hf{50%{transform:translateY(-8px)}}.hero~.adMsg{align-self:center!important;text-align:center;background:none!important;border:0!important;font-size:18px!important;font-weight:600;margin-bottom:auto}';
var host=document.createElement('div');document.body.appendChild(host);var root=host.attachShadow({mode:'open'});root.appendChild(st);

function el(t,c,x){var e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}
function btn(c,x,f,label){var b=el('button',c,x);if(x&&x.charAt(0)==='#')b.innerHTML=svg(x.slice(1));b.type='button';b.onclick=f;if(label)b.setAttribute('aria-label',label);return b}
var fab=btn('','#spark',open,'Admin AI');fab.id='adF';fab.appendChild(el('small','','ADMIN'));var P=el('div');P.id='adP';
var H=el('div','adH'),title=el('span');title.appendChild(el('b','','Admin AI'));title.appendChild(el('small','','Online'));
var lb=btn('','#head',function(){setLive(!live)},'Live voice'),sb=btn('','#mute',function(){sound=!sound;sb.innerHTML=svg(sound?'vol':'mute');sb.className=sound?'on':'';if(!sound&&window.speechSynthesis)speechSynthesis.cancel()},'Read aloud');
H.appendChild((function(o){o.innerHTML=svg('spark');return o})(el('div','adO')));H.appendChild(title);H.appendChild(lb);H.appendChild(sb);H.appendChild(btn('','#trash',function(){hist=[];save();draw()},'Clear'));H.appendChild(btn('','#x',close,'Close'));
var M=el('div','adM'),V=el('div','adV'),cv=el('canvas'),tm=el('span');V.appendChild(btn('chip','#x',function(){stop(true)},'Cancel'));V.appendChild(cv);V.appendChild(tm);
var B=el('div','adB'),mic=btn('ic','#mic',toggle,'Voice'),ta=el('textarea');mic.id='adMic';ta.placeholder='Tell me what to do…';
var go=btn('ic','#send',function(){if(on){stop(false,true);return}send(ta.value)},'Send');go.id='adGo';
ta.addEventListener('keydown',function(e){if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();send(ta.value)}});
B.appendChild(mic);B.appendChild(ta);B.appendChild(go);[H,M,V,B].forEach(function(x){P.appendChild(x)});root.appendChild(fab);root.appendChild(P);
function save(){try{sessionStorage.setItem(KEY,JSON.stringify(hist.slice(-24)))}catch(e){}}
function bubble(who,text){var b=el('div','adMsg '+who),links=[];
String(text).split(/(\*\*[^*]+\*\*|\[\/[A-Za-z0-9_\-\/]+\])/).forEach(function(p){if(/^\*\*/.test(p))b.appendChild(el('b','',p.slice(2,-2)));else if(/^\[\//.test(p))links.push(p.slice(1,-1));else b.appendChild(document.createTextNode(p))});
links.filter(function(x,i){return links.indexOf(x)==i}).forEach(function(u){var a=el('a','chip',u.replace(/^\/(admin\/)?/,'').replace(/[\/\-_]/g,' ')+' →');a.href=u;b.appendChild(a)});M.appendChild(b);M.scrollTop=M.scrollHeight;return b}
function refreshChip(b){b.appendChild(btn('chip','Refresh page',function(){location.reload()}))}
var QUICK=[['📊 আজকের রিপোর্ট','আজকের সেলস, ব্যালেন্স আর কোনো সমস্যা থাকলে সংক্ষেপে জানাও'],['🔎 অ্যাকাউন্ট খুঁজুন','',' কে খুঁজে বের করো'],['💰 ব্যালেন্স যোগ','',' কে  টাকা ব্যালেন্স দাও'],['🏷 দাম বদলান','','সব প্রোডাক্টের দাম % বাড়াও'],['🚫 Ban / Unban','',' কে ban করো'],['⬇️ Unreseller','',' কে রিসেলার থেকে সরাও'],['➕ প্রোডাক্ট যোগ','','নতুন প্রোডাক্ট বানাও: '],['⚠️ লসে থাকা দাম','কোন কোন দাম প্রোভাইডারের দামের নিচে আছে?']];
function draw(){M.textContent='';if(!hist.length){var h=el('div','hero');h.innerHTML=svg('spark');M.appendChild(h)}
var w=bubble('ai','Hello Admin! What should I do for you? Every change waits for your confirmation.');
hist.forEach(function(h){bubble(h.r,h.t)});
fetch('/admin/ai/pending',{headers:{'X-AI':'1'},credentials:'same-origin'}).then(function(r){return r.json()}).then(function(j){if(j&&j.actions)j.actions.forEach(showCard)}).catch(function(){})}
function open(){P.classList.add('on');fab.style.display='none';draw()}
function close(){setLive(false);stop(true);P.classList.remove('on');fab.style.display='';if(window.speechSynthesis)speechSynthesis.cancel()}
function post(u,body,json){var o={method:'POST',headers:{'X-AI':'1'},body:body,credentials:'same-origin'};if(json)o.headers['Content-Type']='application/json';
return fetch(u,o).then(function(r){return r.text()}).then(function(t){try{return JSON.parse(t)}catch(e){throw new Error('login')}})}
function nets(e){return e&&e.message==='login'?'Admin session ended. Reload and sign in again.':'Network error. Please try again.'}
/* ---------- confirm cards (made by the server, not by the AI) ---------- */
function pendingCount(){return Object.keys(cards).length}
function showCard(c){if(cards[c.id])return;var d=el('div','adC'+(c.risk==='high'?' high':'')),armed=false;d.appendChild(el('h4','',c.title+(c.risk==='high'?'  ⚠️':'')));
c.lines.forEach(function(l){d.appendChild(el('div','l',l))});var bt=el('div','bt'),y=btn('y','Confirm',function(){
if(c.risk==='high'&&!armed){armed=true;y.textContent='Sure? Tap again';setTimeout(function(){armed=false;y.textContent='Confirm'},6000);return}answer(c.id,true,d)},'Confirm');
bt.appendChild(y);bt.appendChild(btn('n','Cancel',function(){answer(c.id,false,d)},'Cancel'));d.appendChild(bt);d.dataset.id=c.id;d.dataset.risk=c.risk;cards[c.id]=d;M.appendChild(d);M.scrollTop=M.scrollHeight}
function answer(id,yes,d){if(!cards[id])return;d.querySelectorAll('button').forEach(function(b){b.disabled=true});
return post('/admin/ai/do',JSON.stringify({id:id,ok:yes}),1).then(function(j){delete cards[id];d.remove();var b=bubble('ai',j.a);hist.push({r:'ai',t:j.a});save();if(j.done)refreshChip(b);speak(j.a)})
.catch(function(e){d.querySelectorAll('button').forEach(function(b){b.disabled=false});bubble('ai',nets(e))})}
/* ---------- voice words: "confirm" / "cancel" work by voice for NORMAL cards only (risky cards need a tap) ---------- */
var YES=/^\s*(কনফার্ম|কনফার্ম করো|হ্যাঁ|হ্যা|হাঁ|করে দাও|করো|ওকে|ঠিক আছে|confirm|yes|ok|okay|do it|haan|ha|हाँ|हां|कर दो|करो|ठीक है)[\s.!।]*$/i,NO=/^\s*(বাতিল|না|থাক|cancel|no|stop|नहीं|रहने दो|कैंसल)[\s.!।]*$/i;
function voiceCmd(t){var ids=Object.keys(cards);if(!ids.length)return false;
if(NO.test(t)){ids.forEach(function(i){answer(i,false,cards[i])});return true}
if(YES.test(t)){var safe=ids.filter(function(i){return cards[i].dataset.risk!=='high'});if(safe.length!==ids.length){bubble('ai','Risky actions cannot be confirmed by voice. Tap Confirm on screen.');return true}
ids.forEach(function(i){answer(i,true,cards[i])});return true}return false}
/* ---------- chat ---------- */
function speak(t){if(!sound||!window.speechSynthesis){if(live&&!busy)setTimeout(listen,300);return}speechSynthesis.cancel();
var u=new SpeechSynthesisUtterance(String(t).replace(/\*|\[[^\]]*\]|[✅❌⚠️🔄✖➕➖💰🚫🗑📈📉🏷🎯↩️🔑👤⭐⬇️♻️]/g,''));u.lang=/[ঀ-৿]/.test(t)?'bn-IN':/[ऀ-ॿ]/.test(t)?'hi-IN':'en-IN';
u.onend=function(){if(live&&!busy&&!on)setTimeout(listen,300)};speechSynthesis.speak(u)}
function send(t,fromVoice){t=String(t).trim();if(!t||busy)return;ta.value='';if(fromVoice&&voiceCmd(t)){bubble('u',t);if(live)setTimeout(listen,900);return}
busy=true;var prev=hist.slice(-10);bubble('u',t);var w=bubble('ai','● ● ●');
post('/admin/ai/ask',JSON.stringify({q:t,h:prev}),1).then(function(j){w.remove();var a=bubble('ai',j.a);hist.push({r:'u',t:t},{r:'ai',t:j.a});save();(j.actions||[]).forEach(showCard);
if(j.actions&&j.actions.length>1)a.appendChild(btn('chip','Confirm all',function(){this.remove();Object.keys(cards).forEach(function(i){var c=cards[i];if(c.dataset.risk==='high'){return}answer(i,true,c)})}));
speak(j.a)}).catch(function(e){w.remove();bubble('ai',nets(e));ta.value=t}).then(function(){busy=false})}
/* ---------- voice: record, live waveform, stop on silence, Gemini hears Bengali/Hindi/English ---------- */
var on=false,rec,actx,parts=[],cancel=false,auto=false,t0=0,heard=0,last=0;
function setLive(v){live=v;lb.className=v?'on':'';if(v){sound=true;sb.innerHTML=svg('vol');sb.className='on';if(!P.classList.contains('on'))open();bubble('ai','Live voice is on. Speak now. Tap the headphones again to stop.');listen()}else{stop(true)}}
function listen(){if(live&&!on&&!busy)toggle(true)}
function toggle(fromLive){if(on){stop();return}if(!window.isSecureContext||!(navigator.mediaDevices&&window.MediaRecorder)){bubble('ai','For voice, open the site over https:// in Chrome or Safari.');live=false;lb.className='';return}
if(window.speechSynthesis)speechSynthesis.cancel();on=true;cancel=false;auto=(fromLive===true);
navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true}}).then(function(s){
if(!on){s.getTracks().forEach(function(x){x.stop()});return}
parts=[];rec=new MediaRecorder(s);rec.ondataavailable=function(e){if(e.data.size)parts.push(e.data)};
rec.onstop=function(){s.getTracks().forEach(function(x){x.stop()});try{actx.close()}catch(e){}if(!cancel&&parts.length)upload(new Blob(parts,{type:rec.mimeType}))};rec.start();
V.classList.add('on');mic.classList.add('rec');mic.innerHTML=svg('stop');t0=Date.now();heard=last=0;
var AC=window.AudioContext||window.webkitAudioContext;actx=new AC();actx.resume();var an=actx.createAnalyser();an.fftSize=256;actx.createMediaStreamSource(s).connect(an);var d=new Uint8Array(an.fftSize),lv=[],g=cv.getContext('2d');
(function f(){if(!on)return;an.getByteTimeDomainData(d);var mx=0,i;for(i=0;i<d.length;i++)mx=Math.max(mx,Math.abs(d[i]-128)/128);var now=Date.now();if(mx>0.06){heard=1;last=now}
lv.push(mx);if(lv.length>48)lv.shift();cv.width=cv.clientWidth;cv.height=44;g.fillStyle='#fcd34d';for(i=0;i<lv.length;i++){var h=Math.max(3,Math.min(44,lv[i]*130));g.fillRect(i*cv.width/48,22-h/2,cv.width/48-2,h)}
tm.textContent=heard?Math.floor((now-t0)/1000)+'s':'Listening…';
if((heard&&now-last>2200)||now-t0>60000||(!heard&&live&&now-t0>20000)){if(!heard)cancel=true;stop(!heard,heard);return}requestAnimationFrame(f)})()
}).catch(function(e){on=false;live=false;lb.className='';bubble('ai','Microphone did not start. Please allow it in your browser. ('+e.name+')')})}
function stop(c,andSend){if(!on)return;on=false;cancel=!!c;auto=!!andSend||auto;V.classList.remove('on');mic.classList.remove('rec');mic.innerHTML=svg('mic');if(rec&&rec.state!='inactive')rec.stop();if(c&&live&&!andSend)setTimeout(listen,400)}
function wav(b){var n=b.length,o=new DataView(new ArrayBuffer(44+n*2)),i;function S(p,s){for(var k=0;k<s.length;k++)o.setUint8(p+k,s.charCodeAt(k))}
S(0,'RIFF');o.setUint32(4,36+n*2,true);S(8,'WAVEfmt ');o.setUint32(16,16,true);o.setUint16(20,1,true);o.setUint16(22,1,true);o.setUint32(24,16000,true);o.setUint32(28,32000,true);o.setUint16(32,2,true);o.setUint16(34,16,true);S(36,'data');o.setUint32(40,n*2,true);
for(i=0;i<n;i++){var v=Math.max(-1,Math.min(1,b[i]));o.setInt16(44+i*2,v<0?v*32768:v*32767,true)}return new Blob([o],{type:'audio/wav'})}
function upload(blob){ta.placeholder='Transcribing…';var AC=window.AudioContext||window.webkitAudioContext,x=new AC(),sendNow=auto;auto=false;
blob.arrayBuffer().then(function(a){return x.decodeAudioData(a)}).then(function(d){x.close();var oc=new (window.OfflineAudioContext||window.webkitOfflineAudioContext)(1,Math.ceil(d.duration*16000),16000),s=oc.createBufferSource();s.buffer=d;s.connect(oc.destination);s.start();return oc.startRendering()})
.then(function(r){var b=r.getChannelData(0),m=0,i;for(i=0;i<b.length;i++)m=Math.max(m,Math.abs(b[i]));if(m>0.005){var k=Math.min(20,.95/m);for(i=0;i<b.length;i++)b[i]*=k}var f=new FormData();f.append('audio',wav(b),'v.wav');return post('/admin/ai/voice',f)})
.then(function(j){if(!j.ok){bubble('ai',''+j.t);if(live)setTimeout(listen,800);return}if(sendNow||live)send((ta.value+' '+j.t).trim(),true);else ta.value=(ta.value+' '+j.t).trim()})
.catch(function(e){bubble('ai',e&&e.message==='login'?nets(e):'Voice could not be sent.');if(live)setTimeout(listen,1500)}).then(function(){ta.placeholder='Tell me what to do…'})}
})();
