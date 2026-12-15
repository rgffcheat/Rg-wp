(function(){
var C=window.AICFG,SR=window.SpeechRecognition||window.webkitSpeechRecognition,KEY='aichat_'+C.name,hist=[],busy=false;
try{hist=JSON.parse(sessionStorage.getItem(KEY)||'[]')}catch(e){}
var st=document.createElement('style');st.textContent=
'#aiF{position:fixed;right:16px;bottom:calc(16px + env(safe-area-inset-bottom,0px));width:62px;height:62px;border-radius:50%;border:0;padding:0;margin:0;z-index:900;cursor:pointer;color:#fff;font-size:27px;background:conic-gradient(from 200deg,#22d3ee,#6366f1,#d946ef,#22d3ee);box-shadow:0 10px 30px #6366f1aa;animation:aiG 3s ease-in-out infinite}'+
'@keyframes aiG{50%{box-shadow:0 10px 44px #d946efcc;transform:translateY(-3px)}}'+
'#aiP{position:fixed;z-index:901;right:14px;bottom:14px;width:min(420px,calc(100vw - 20px));height:min(680px,calc(100dvh - 28px));display:none;flex-direction:column;border-radius:26px;overflow:hidden;color:#eef2ff;background:radial-gradient(120% 60% at 0 0,#312e81 0,transparent 60%),radial-gradient(90% 50% at 100% 0,#701a75 0,transparent 55%),#0a0d1c;border:1px solid #ffffff22;box-shadow:0 30px 80px #000c;font:14px/1.55 system-ui,sans-serif}'+
'#aiP.on{display:flex;animation:aiU .28s ease-out}@keyframes aiU{from{opacity:0;transform:translateY(24px) scale(.96)}}'+
'#aiP button{width:auto;min-width:0;margin:0;box-shadow:none;font:inherit;color:inherit;cursor:pointer}'+
'.aiH{display:flex;align-items:center;gap:11px;padding:14px 16px;border-bottom:1px solid #ffffff18}.aiH b{display:block;font-size:15px}.aiH small{color:#86efac}.aiH span{flex:1}.aiH button,.aiB button.ic{background:#ffffff14;border:0;border-radius:50%;width:38px;height:38px;padding:0;flex:none}'+
'.aiO{width:40px;height:40px;border-radius:50%;background:conic-gradient(#22d3ee,#6366f1,#d946ef,#22d3ee);animation:aiS 5s linear infinite}@keyframes aiS{to{transform:rotate(1turn)}}'+
'.aiM{flex:1;overflow:auto;padding:14px;display:flex;flex-direction:column;gap:10px;overscroll-behavior:contain}'+
'.aiMsg{max-width:88%;padding:10px 14px;border-radius:18px;white-space:pre-wrap;word-break:break-word;animation:aiU .2s}.aiMsg.ai{align-self:flex-start;background:#ffffff12;border:1px solid #ffffff16;border-bottom-left-radius:5px}.aiMsg.u{align-self:flex-end;background:linear-gradient(135deg,#4f46e5,#9333ea);border-bottom-right-radius:5px}'+
'#aiP .chip{display:inline-block;margin:6px 6px 0 0;padding:6px 13px;border-radius:99px;background:#6366f133;border:1px solid #818cf866;text-decoration:none;color:#e0e7ff;font-size:13px}'+
'.aiV{display:none;align-items:center;gap:10px;padding:10px 16px}.aiV.on{display:flex}.aiV canvas{flex:1;height:44px;min-width:0}'+
'.aiB{display:flex;gap:8px;align-items:flex-end;padding:12px}.aiB textarea{flex:1;min-width:0;margin:0;resize:none;height:44px;max-height:110px;border-radius:22px;padding:11px 15px;background:#ffffff12;border:1px solid #ffffff22;color:#fff;font:inherit}'+
'.aiB button.ic{width:44px;height:44px;font-size:18px}#aiMic.rec{background:#e11d48;animation:aiG 1s infinite}#aiGo{background:linear-gradient(135deg,#06b6d4,#6366f1)!important}'+
'@media(max-width:520px){#aiP{right:0;bottom:0;width:100vw;height:100dvh;border-radius:0}}';
st.textContent+=":host{all:initial}*{box-sizing:border-box}button,textarea{-webkit-tap-highlight-color:transparent}\n#aiP{background:linear-gradient(180deg,#14141f,#0b0b12)!important;font-family:Inter,system-ui,sans-serif!important;border:1px solid #ffffff14!important}\n#aiF{background:linear-gradient(135deg,#7c5cff,#22d3ee)!important;display:grid;place-items:center}#aiF small{color:#fff}\n.aiH{gap:8px!important;background:#ffffff05}.aiH b{letter-spacing:.2px}.aiH small{color:#4ade80!important;font-size:12px}\n.aiO{animation:none!important;background:linear-gradient(135deg,#7c5cff,#22d3ee)!important;box-shadow:0 0 22px #7c5cff66;border-radius:14px!important}\n#aiP .aiH button,#aiP .aiB button.ic{width:40px!important;height:40px!important;min-height:0!important;padding:0!important;border-radius:50%!important;border:0;display:grid;place-items:center;flex:none;background:#ffffff0f;color:#e5e7f5}\n#aiP .aiB{margin:10px 12px 14px;padding:6px!important;gap:6px;align-items:center!important;background:#ffffff0d;border:1px solid #ffffff1c;border-radius:30px}\n#aiP .aiB textarea{height:40px;min-height:0;max-height:110px;background:transparent!important;border:0!important;outline:0;color:#f4f4fb!important;padding:9px 6px!important;margin:0;font:15px/22px system-ui,sans-serif}\n#aiP .aiB textarea::placeholder{color:#8b8ea8}\n#aiP #aiGo{background:linear-gradient(135deg,#7c5cff,#22d3ee)!important;color:#fff}#aiP #aiMic.rec{background:#e11d48!important}\n.aiMsg{font-size:14.5px}.aiMsg.u{background:linear-gradient(135deg,#7c5cff,#22d3ee)!important}";
function svg(n){var p={spark:'<path d="M12 2l2.2 6.6L21 11l-6.8 2.4L12 20l-2.2-6.6L3 11l6.8-2.4z"/><path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z"/>',head:'<path d="M4 15v-3a8 8 0 0116 0v3"/><rect x="3" y="14" width="4" height="7" rx="2"/><rect x="17" y="14" width="4" height="7" rx="2"/>',trash:'<path d="M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14"/>',x:'<path d="M6 6l12 12M18 6L6 18"/>',mic:'<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0014 0M12 18v3"/>',send:'<path d="M12 20V5M5 12l7-7 7 7"/>',stop:'<rect x="6" y="6" width="12" height="12" rx="2"/>',vol:'<path d="M4 9v6h4l5 4V5L8 9zM17 9a5 5 0 010 6"/>',mute:'<path d="M4 9v6h4l5 4V5L8 9zM17 9l5 6M22 9l-5 6"/>'}[n];return '<svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'+p+'</svg>'}
st.textContent+='#aiF{bottom:calc(34px + env(safe-area-inset-bottom,0px))!important}#aiL{position:fixed;right:10px;bottom:calc(12px + env(safe-area-inset-bottom,0px));width:74px;z-index:900;text-align:center;font:600 11px/1 Inter,system-ui,sans-serif;letter-spacing:.2px;color:#fff;background:#14141fe6;border:1px solid #ffffff22;border-radius:99px;padding:5px 0;cursor:pointer;box-shadow:0 4px 14px #0007;-webkit-tap-highlight-color:transparent}';
st.textContent+='.aiK{align-self:stretch;max-width:100%!important;padding:10px!important}.aiK .kh{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px}.aiK .kh button{padding:6px 12px;border-radius:99px;background:#7c5cff33;border:1px solid #818cf866;font-size:12.5px;color:#e0e7ff}.aiK .kp{margin-top:8px;font-weight:700;display:flex;gap:8px;align-items:center;flex-wrap:wrap}.aiK .kl{display:flex;gap:8px;align-items:center;justify-content:space-between;padding:4px 0 4px 10px;font-size:13px;color:#cbd5e1}.aiK .id{display:inline-block;min-width:44px;text-align:center;padding:3px 10px;border-radius:8px;background:#22d3ee22;border:1px solid #22d3ee66;color:#a5f3fc;font-weight:700;font-size:13px;cursor:pointer}.aiK .id.ok{background:#16a34a55;border-color:#4ade80;color:#fff}.aiK .kn{color:#8b8ea8;font-size:12px;margin-top:6px}';
st.textContent+='.aiH span{min-width:0}.aiH b{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:14px!important}#aiP .aiH button{width:36px!important;height:36px!important}.aiH{padding:12px 10px!important}.aiO{display:grid;place-items:center;color:#fff;width:36px!important;height:36px!important}.hero{margin:auto auto 8px;width:84px;height:84px;flex:none;border-radius:28px;display:grid;place-items:center;color:#fff;background:linear-gradient(135deg,#7c5cff,#22d3ee);box-shadow:0 14px 45px #7c5cff77;animation:hf 3s ease-in-out infinite}.hero svg{width:44px;height:44px}@keyframes hf{50%{transform:translateY(-8px)}}.hero~.aiMsg{align-self:center!important;text-align:center;background:none!important;border:0!important;font-size:18px!important;font-weight:600;margin-bottom:auto}';
var host=document.createElement('div');document.body.appendChild(host);var root=host.attachShadow({mode:'open'});root.appendChild(st);

function el(t,c,x){var e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}
function btn(c,x,f,label){var b=el('button',c,x);if(x&&x.charAt(0)==='#')b.innerHTML=svg(x.slice(1));b.type='button';b.onclick=f;if(label)b.setAttribute('aria-label',label);return b}
var fab=btn('','#spark',open,'AI Support');fab.id='aiF';var P=el('div');P.id='aiP';
var H=el('div','aiH'),title=el('span');title.appendChild(el('b','','AI Assistant'));title.appendChild(el('small','','Online'));
var sound=false,sb=btn('','#mute',function(){sound=!sound;sb.innerHTML=svg(sound?'vol':'mute');if(!sound&&window.speechSynthesis)speechSynthesis.cancel()},'Read aloud');
var live=false,lb=btn('','#head',function(){setLive(!live)},'Live voice chat');
H.appendChild((function(o){o.innerHTML=svg('spark');return o})(el('div','aiO')));H.appendChild(title);H.appendChild(lb);H.appendChild(sb);H.appendChild(btn('','#trash',function(){hist=[];save();draw()},'Clear chat'));H.appendChild(btn('','#x',close,'Close'));
var M=el('div','aiM'),V=el('div','aiV'),cv=el('canvas'),tm=el('span');V.appendChild(btn('chip','#x',function(){stop(true)},'Cancel'));V.appendChild(cv);V.appendChild(tm);
var B=el('div','aiB'),mic=btn('ic','#mic',toggle,'Voice'),ta=el('textarea');mic.id='aiMic';ta.placeholder='Ask anything…';var go=btn('ic','#send',function(){if(on){stop(false,true);return}send(ta.value)},'Send');go.id='aiGo';
B.appendChild(mic);B.appendChild(ta);B.appendChild(go);[H,M,V,B].forEach(function(x){P.appendChild(x)});var lab=el('div','','AI Support');lab.id='aiL';lab.onclick=open;root.appendChild(fab);root.appendChild(lab);root.appendChild(P);
function save(){try{sessionStorage.setItem(KEY,JSON.stringify(hist.slice(-20)))}catch(e){}}
function bubble(who,text){var b=el('div','aiMsg '+who),links=[];
String(text).split(/(\*\*[^*]+\*\*|\[\/[a-z\-]+\])/).forEach(function(p){if(/^\*\*/.test(p))b.appendChild(el('b','',p.slice(2,-2)));else if(/^\[\//.test(p))links.push(p.slice(1,-1));else b.appendChild(document.createTextNode(p))});
links.filter(function(x,i){return links.indexOf(x)==i}).forEach(function(u){var a=el('a','chip',u.slice(1).replace('-',' ')+' →');a.href=u;b.appendChild(a)});M.appendChild(b);M.scrollTop=M.scrollHeight;return b}
/* copy-ready Product ID / Plan ID list (filled by the server, never typed by the AI) */
function cp(t,b){var d=function(){var o=b.textContent;b.classList.add('ok');b.textContent=b.dataset.n==='1'?o:'Copied';setTimeout(function(){b.classList.remove('ok');b.textContent=o},1100)};
try{navigator.clipboard.writeText(t).then(d,fb)}catch(e){fb()}function fb(){var x=document.createElement('textarea');x.value=t;x.style.cssText='position:fixed;opacity:0';document.body.appendChild(x);x.select();try{document.execCommand('copy');d()}catch(e){}x.remove()}}
function idcard(L){var b=el('div','aiMsg ai aiK'),h=el('div','kh'),txt=[],js=[],n=0;
L.forEach(function(p){txt.push(p.name+'  |  Product ID: '+p.id);var o={product_id:p.id,name:p.name,plans:[]};p.plans.forEach(function(l){txt.push('   '+l.name+'  |  Plan ID: '+l.id);o.plans.push({plan_id:l.id,name:l.name});n++});js.push(o)});
var all=txt.join('\n'),ids=[];L.forEach(function(p){p.plans.forEach(function(l){ids.push(l.id)})});
var c1=el('button','','Copy all');c1.type='button';c1.onclick=function(){cp(all,c1)};
var c2=el('button','','Copy JSON');c2.type='button';c2.onclick=function(){cp(JSON.stringify(js,null,2),c2)};
var c3=el('button','','Copy plan IDs');c3.type='button';c3.onclick=function(){cp(ids.join(','),c3)};
h.appendChild(c1);h.appendChild(c2);h.appendChild(c3);b.appendChild(h);
L.forEach(function(p){var r=el('div','kp');r.appendChild(el('span','',p.name));var i=el('span','id',String(p.id));i.dataset.n='1';i.title='Product ID - tap to copy';i.onclick=function(){cp(String(p.id),i)};r.appendChild(el('small','','Product ID'));r.appendChild(i);b.appendChild(r);
p.plans.forEach(function(l){var x=el('div','kl');x.appendChild(el('span','',l.name+(l.out?'  (out of stock)':'')));var j=el('span','id',String(l.id));j.dataset.n='1';j.title='Plan ID - tap to copy';j.onclick=function(){cp(String(l.id),j)};x.appendChild(j);b.appendChild(x)})});
b.appendChild(el('div','kn',L.length+' products, '+n+' plans. Tap any number to copy it.'));M.appendChild(b);M.scrollTop=M.scrollHeight;return b}
function draw(){M.textContent='';if(!hist.length){var h=el('div','hero');h.innerHTML=svg('spark');M.appendChild(h)}
var w=bubble('ai','Hello '+C.name+'! How can I help you today?');
hist.forEach(function(h){bubble(h.r,h.t)})}
function open(){P.classList.add('on');fab.style.display='none';lab.style.display='none';draw()}
function close(){live=false;lb.style.background='';said++;stop(true);P.classList.remove('on');fab.style.display='';lab.style.display='';if(window.speechSynthesis)speechSynthesis.cancel()}
function post(u,body,json){var o={method:'POST',headers:{'X-AI':'1'},body:body,credentials:'same-origin'};if(json)o.headers['Content-Type']='application/json';return fetch(u,o).then(function(r){return r.json()})}
function listen(){if(live&&!on&&!busy&&!(window.speechSynthesis&&speechSynthesis.speaking))toggle()}
function setLive(v){live=v;lb.style.background=v?'#e11d48':'';if(v){sound=true;sb.innerHTML=svg('vol');if(window.speechSynthesis){speechSynthesis.cancel();speechSynthesis.speak(new SpeechSynthesisUtterance(' '))}
bubble('ai','Live voice is on. Speak now. Tap the headphones again to stop.');setTimeout(listen,500)}else{stop(true);if(window.speechSynthesis)speechSynthesis.cancel()}}
/* reads in short sentences (long ones get cut off on Android), then listens again in live mode */
var said=0;
function speak(t){var id=++said;if(!sound||!window.speechSynthesis){setTimeout(listen,800);return}speechSynthesis.cancel();
var lang=/[\u0980-\u09FF]/.test(t)?'bn-IN':/[\u0900-\u097F]/.test(t)?'hi-IN':'en-IN',q=t.replace(/\*|\[[^\]]*\]/g,'').match(/[^।.!?\n]{1,180}[।.!?\n]*/g)||[];
(function next(){if(id!==said||!live&&!sound)return;var x=q.shift();if(!x){setTimeout(listen,300);return}var u=new SpeechSynthesisUtterance(x);u.lang=lang;u.onend=next;u.onerror=next;speechSynthesis.speak(u)})()}
function send(t){t=String(t).trim();if(!t||busy)return;busy=true;ta.value='';var prev=hist.slice(-8);bubble('u',t);var w=bubble('ai','● ● ●');
post('/ai/ask',JSON.stringify({q:t,h:prev}),1).then(function(j){w.remove();var a=bubble('ai',j.a);if(j.ok){hist.push({r:'u',t:t},{r:'ai',t:j.a});save();speak(j.a)}else if(live)setTimeout(listen,2000);
if(j.ids&&j.ids.length)idcard(j.ids);
if(j.buy){var o=bubble('ai',j.buy.text);o.appendChild(btn('chip','Confirm purchase',function(){var k=this;k.disabled=true;k.textContent='Buying…';post('/ai/buy',JSON.stringify({id:j.buy.id}),1).then(function(x){k.remove();var m=bubble('ai',x.a);if(x.key)m.appendChild(btn('chip','Copy key',function(){navigator.clipboard.writeText(x.key);this.textContent='Copied'}))}).catch(function(){k.remove();bubble('ai','Network error. Check your history before trying again.')})}));o.appendChild(btn('chip','Cancel',function(){o.remove()}))}
if(j.report)a.appendChild(btn('chip','Send to admin',function(){this.remove();post('/ai/report',JSON.stringify({id:j.report}),1).then(function(k){bubble('ai',k.a)}).catch(function(){bubble('ai','Network error.')})}))})
.catch(function(){w.remove();bubble('ai','Network error. Please try again.');ta.value=t;live=false;lb.style.background=''}).then(function(){busy=false})}
/* voice: record, show a live waveform, stop on silence, Gemini detects the language; text lands in the box */
var on=false,rec,actx,parts=[],cancel=false,auto=false,t0=0,heard=0,last=0;
function toggle(){if(on){stop();return}if(!window.isSecureContext||!(navigator.mediaDevices&&window.MediaRecorder)){bubble('ai','For voice, open the site over https:// in Chrome or Safari.');return}
if(window.speechSynthesis)speechSynthesis.cancel();on=true;cancel=false;auto=false;
navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true}}).then(function(s){
if(!on){s.getTracks().forEach(function(x){x.stop()});return}
parts=[];rec=new MediaRecorder(s);rec.ondataavailable=function(e){if(e.data.size)parts.push(e.data)};
rec.onstop=function(){s.getTracks().forEach(function(x){x.stop()});actx.close();if(!cancel&&parts.length)upload(new Blob(parts,{type:rec.mimeType}))};rec.start();
V.classList.add('on');mic.classList.add('rec');mic.innerHTML=svg('stop');t0=Date.now();heard=last=0;
var AC=window.AudioContext||window.webkitAudioContext;actx=new AC();actx.resume();var an=actx.createAnalyser();an.fftSize=256;actx.createMediaStreamSource(s).connect(an);var d=new Uint8Array(an.fftSize),lv=[],g=cv.getContext('2d');
(function f(){if(!on)return;an.getByteTimeDomainData(d);var mx=0,i;for(i=0;i<d.length;i++)mx=Math.max(mx,Math.abs(d[i]-128)/128);var now=Date.now();if(mx>0.06){heard=1;last=now}
lv.push(mx);if(lv.length>48)lv.shift();cv.width=cv.clientWidth;cv.height=44;g.fillStyle='#a5b4fc';for(i=0;i<lv.length;i++){var h=Math.max(3,Math.min(44,lv[i]*130));g.fillRect(i*cv.width/48,22-h/2,cv.width/48-2,h)}
tm.textContent=heard?Math.floor((now-t0)/1000)+'s':'Listening…';if(live&&!heard&&now-t0>20000){setLive(false);return}
if((heard&&now-last>(live?2000:2500))||now-t0>60000){stop(false,live);return}requestAnimationFrame(f)})()
}).catch(function(e){on=false;live=false;lb.style.background='';bubble('ai','Microphone did not start. Please allow it in your browser. ('+e.name+')')})}
function stop(c,andSend){if(!on)return;on=false;cancel=!!c;auto=!!andSend;V.classList.remove('on');mic.classList.remove('rec');mic.innerHTML=svg('mic');if(rec&&rec.state!='inactive')rec.stop()}
function wav(b){var n=b.length,o=new DataView(new ArrayBuffer(44+n*2)),i;function S(p,s){for(var k=0;k<s.length;k++)o.setUint8(p+k,s.charCodeAt(k))}
S(0,'RIFF');o.setUint32(4,36+n*2,true);S(8,'WAVEfmt ');o.setUint32(16,16,true);o.setUint16(20,1,true);o.setUint16(22,1,true);o.setUint32(24,16000,true);o.setUint32(28,32000,true);o.setUint16(32,2,true);o.setUint16(34,16,true);S(36,'data');o.setUint32(40,n*2,true);
for(i=0;i<n;i++){var v=Math.max(-1,Math.min(1,b[i]));o.setInt16(44+i*2,v<0?v*32768:v*32767,true)}return new Blob([o],{type:'audio/wav'})}
function upload(blob){ta.placeholder='Transcribing…';var AC=window.AudioContext||window.webkitAudioContext,x=new AC();
blob.arrayBuffer().then(function(a){return x.decodeAudioData(a)}).then(function(d){x.close();var oc=new (window.OfflineAudioContext||window.webkitOfflineAudioContext)(1,Math.ceil(d.duration*16000),16000),s=oc.createBufferSource();s.buffer=d;s.connect(oc.destination);s.start();return oc.startRendering()})
.then(function(r){var b=r.getChannelData(0),m=0,i;for(i=0;i<b.length;i++)m=Math.max(m,Math.abs(b[i]));if(m>0.005){var k=Math.min(20,.95/m);for(i=0;i<b.length;i++)b[i]*=k}var f=new FormData();f.append('audio',wav(b),'v.wav');return post('/ai/voice',f)})
.then(function(j){if(!j.ok){bubble('ai',''+j.t);setTimeout(listen,1500);return}ta.value=(ta.value+' '+j.t).trim();if(auto||live)send(ta.value)})
.catch(function(){bubble('ai','Voice could not be sent.');setTimeout(listen,2000)}).then(function(){ta.placeholder='Ask anything…'})}
})();
