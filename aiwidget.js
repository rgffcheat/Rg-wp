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
document.head.appendChild(st);
function el(t,c,x){var e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}
function btn(c,x,f,label){var b=el('button',c,x);b.type='button';b.onclick=f;if(label)b.setAttribute('aria-label',label);return b}
var fab=btn('','✦',open,'AI Support');fab.id='aiF';var P=el('div');P.id='aiP';
var H=el('div','aiH'),title=el('span');title.appendChild(el('b','',C.brand+' AI'));title.appendChild(el('small','','● Online · বাংলা · हिन्दी · English'));
var sound=false,sb=btn('','🔇',function(){sound=!sound;sb.textContent=sound?'🔊':'🔇';if(!sound&&window.speechSynthesis)speechSynthesis.cancel()},'Read aloud');
var live=false,lb=btn('','🎧',function(){setLive(!live)},'Live voice chat');
H.appendChild(el('div','aiO'));H.appendChild(title);H.appendChild(lb);H.appendChild(sb);H.appendChild(btn('','🗑',function(){hist=[];save();draw()},'Clear chat'));H.appendChild(btn('','✕',close,'Close'));
var M=el('div','aiM'),V=el('div','aiV'),cv=el('canvas'),tm=el('span');V.appendChild(btn('chip','✕',function(){stop(true)},'Cancel'));V.appendChild(cv);V.appendChild(tm);
var B=el('div','aiB'),mic=btn('ic','🎤',toggle,'Voice'),ta=el('textarea');mic.id='aiMic';ta.placeholder='লিখুন বা 🎤 চেপে বলুন...';var go=btn('ic','➤',function(){if(on){stop(false,true);return}send(ta.value)},'Send');go.id='aiGo';
B.appendChild(mic);B.appendChild(ta);B.appendChild(go);[H,M,V,B].forEach(function(x){P.appendChild(x)});document.body.appendChild(fab);document.body.appendChild(P);
function save(){try{sessionStorage.setItem(KEY,JSON.stringify(hist.slice(-20)))}catch(e){}}
function bubble(who,text){var b=el('div','aiMsg '+who),links=[];
String(text).split(/(\*\*[^*]+\*\*|\[\/[a-z\-]+\])/).forEach(function(p){if(/^\*\*/.test(p))b.appendChild(el('b','',p.slice(2,-2)));else if(/^\[\//.test(p))links.push(p.slice(1,-1));else b.appendChild(document.createTextNode(p))});
links.filter(function(x,i){return links.indexOf(x)==i}).forEach(function(u){var a=el('a','chip',u.slice(1).replace('-',' ')+' →');a.href=u;b.appendChild(a)});M.appendChild(b);M.scrollTop=M.scrollHeight;return b}
function draw(){M.textContent='';var w=bubble('ai','👋 হ্যালো '+C.name+'! আমি আপনার AI সাপোর্ট। কী সমস্যা হচ্ছে বলুন।');
if(!hist.length)['💳 টাকা দিয়েছি, ব্যালেন্স আসেনি','🔑 কী কিনবো কীভাবে?','💰 আমার ব্যালেন্স কত?','🆘 অ্যাডমিনকে জানাতে চাই'].forEach(function(t){w.appendChild(btn('chip',t,function(){send(t)}))});
if(C.contact){var a=el('a','chip','✈️ Telegram admin');a.href=C.contact;a.target='_blank';a.rel='noopener';w.appendChild(a)}
hist.forEach(function(h){bubble(h.r,h.t)})}
function open(){P.classList.add('on');fab.style.display='none';draw()}
function close(){live=false;lb.style.background='';said++;stop(true);P.classList.remove('on');fab.style.display='';if(window.speechSynthesis)speechSynthesis.cancel()}
function post(u,body,json){var o={method:'POST',headers:{'X-AI':'1'},body:body,credentials:'same-origin'};if(json)o.headers['Content-Type']='application/json';return fetch(u,o).then(function(r){return r.json()})}
function listen(){if(live&&!on&&!busy&&!(window.speechSynthesis&&speechSynthesis.speaking))toggle()}
function setLive(v){live=v;lb.style.background=v?'#e11d48':'';if(v){sound=true;sb.textContent='🔊';if(window.speechSynthesis){speechSynthesis.cancel();speechSynthesis.speak(new SpeechSynthesisUtterance(' '))}
bubble('ai','🎧 লাইভ ভয়েস চালু। বলুন, আমি শুনছি। বন্ধ করতে আবার 🎧 চাপুন।');setTimeout(listen,500)}else{stop(true);if(window.speechSynthesis)speechSynthesis.cancel()}}
/* reads in short sentences (long ones get cut off on Android), then listens again in live mode */
var said=0;
function speak(t){var id=++said;if(!sound||!window.speechSynthesis){setTimeout(listen,800);return}speechSynthesis.cancel();
var lang=/[\u0980-\u09FF]/.test(t)?'bn-IN':/[\u0900-\u097F]/.test(t)?'hi-IN':'en-IN',q=t.replace(/\*|\[[^\]]*\]/g,'').match(/[^।.!?\n]{1,180}[।.!?\n]*/g)||[];
(function next(){if(id!==said||!live&&!sound)return;var x=q.shift();if(!x){setTimeout(listen,300);return}var u=new SpeechSynthesisUtterance(x);u.lang=lang;u.onend=next;u.onerror=next;speechSynthesis.speak(u)})()}
function send(t){t=String(t).trim();if(!t||busy)return;busy=true;ta.value='';var prev=hist.slice(-8);bubble('u',t);var w=bubble('ai','● ● ●');
post('/ai/ask',JSON.stringify({q:t,h:prev}),1).then(function(j){w.remove();var a=bubble('ai',j.a);if(j.ok){hist.push({r:'u',t:t},{r:'ai',t:j.a});save();speak(j.a)}else if(live)setTimeout(listen,2000);
if(j.report)a.appendChild(btn('chip','📨 Send to admin',function(){this.remove();post('/ai/report',JSON.stringify({id:j.report}),1).then(function(k){bubble('ai',k.a)}).catch(function(){bubble('ai','Network error.')})}))})
.catch(function(){w.remove();bubble('ai','⚠️ Network error. আবার চেষ্টা করুন।');ta.value=t;live=false;lb.style.background=''}).then(function(){busy=false})}
/* voice: record, show a live waveform, stop on silence, Gemini detects the language; text lands in the box */
var on=false,rec,actx,parts=[],cancel=false,auto=false,t0=0,heard=0,last=0;
function toggle(){if(on){stop();return}if(!window.isSecureContext||!(navigator.mediaDevices&&window.MediaRecorder)){bubble('ai','🎤 ভয়েসের জন্য Chrome বা Safari-তে https:// দিয়ে সাইট খুলুন।');return}
if(window.speechSynthesis)speechSynthesis.cancel();on=true;cancel=false;auto=false;
navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true}}).then(function(s){
if(!on){s.getTracks().forEach(function(x){x.stop()});return}
parts=[];rec=new MediaRecorder(s);rec.ondataavailable=function(e){if(e.data.size)parts.push(e.data)};
rec.onstop=function(){s.getTracks().forEach(function(x){x.stop()});actx.close();if(!cancel&&parts.length)upload(new Blob(parts,{type:rec.mimeType}))};rec.start();
V.classList.add('on');mic.classList.add('rec');mic.textContent='⏹';t0=Date.now();heard=last=0;
var AC=window.AudioContext||window.webkitAudioContext;actx=new AC();actx.resume();var an=actx.createAnalyser();an.fftSize=256;actx.createMediaStreamSource(s).connect(an);var d=new Uint8Array(an.fftSize),lv=[],g=cv.getContext('2d');
(function f(){if(!on)return;an.getByteTimeDomainData(d);var mx=0,i;for(i=0;i<d.length;i++)mx=Math.max(mx,Math.abs(d[i]-128)/128);var now=Date.now();if(mx>0.06){heard=1;last=now}
lv.push(mx);if(lv.length>48)lv.shift();cv.width=cv.clientWidth;cv.height=44;g.fillStyle='#a5b4fc';for(i=0;i<lv.length;i++){var h=Math.max(3,Math.min(44,lv[i]*130));g.fillRect(i*cv.width/48,22-h/2,cv.width/48-2,h)}
tm.textContent=heard?Math.floor((now-t0)/1000)+'s':'বলুন...';if(live&&!heard&&now-t0>20000){setLive(false);return}
if((heard&&now-last>(live?2000:2500))||now-t0>60000){stop(false,live);return}requestAnimationFrame(f)})()
}).catch(function(e){on=false;live=false;lb.style.background='';bubble('ai','🎤 মাইক চালু হলো না। ব্রাউজারে Microphone Allow করুন। ('+e.name+')')})}
function stop(c,andSend){if(!on)return;on=false;cancel=!!c;auto=!!andSend;V.classList.remove('on');mic.classList.remove('rec');mic.textContent='🎤';if(rec&&rec.state!='inactive')rec.stop()}
function wav(b){var n=b.length,o=new DataView(new ArrayBuffer(44+n*2)),i;function S(p,s){for(var k=0;k<s.length;k++)o.setUint8(p+k,s.charCodeAt(k))}
S(0,'RIFF');o.setUint32(4,36+n*2,true);S(8,'WAVEfmt ');o.setUint32(16,16,true);o.setUint16(20,1,true);o.setUint16(22,1,true);o.setUint32(24,16000,true);o.setUint32(28,32000,true);o.setUint16(32,2,true);o.setUint16(34,16,true);S(36,'data');o.setUint32(40,n*2,true);
for(i=0;i<n;i++){var v=Math.max(-1,Math.min(1,b[i]));o.setInt16(44+i*2,v<0?v*32768:v*32767,true)}return new Blob([o],{type:'audio/wav'})}
function upload(blob){ta.placeholder='⏳ লেখা হচ্ছে...';var AC=window.AudioContext||window.webkitAudioContext,x=new AC();
blob.arrayBuffer().then(function(a){return x.decodeAudioData(a)}).then(function(d){x.close();var oc=new (window.OfflineAudioContext||window.webkitOfflineAudioContext)(1,Math.ceil(d.duration*16000),16000),s=oc.createBufferSource();s.buffer=d;s.connect(oc.destination);s.start();return oc.startRendering()})
.then(function(r){var b=r.getChannelData(0),m=0,i;for(i=0;i<b.length;i++)m=Math.max(m,Math.abs(b[i]));if(m>0.005){var k=Math.min(20,.95/m);for(i=0;i<b.length;i++)b[i]*=k}var f=new FormData();f.append('audio',wav(b),'v.wav');return post('/ai/voice',f)})
.then(function(j){if(!j.ok){bubble('ai','🎤 '+j.t);setTimeout(listen,1500);return}ta.value=(ta.value+' '+j.t).trim();if(auto||live)send(ta.value)})
.catch(function(){bubble('ai','🎤 ভয়েস পাঠানো গেল না।');setTimeout(listen,2000)}).then(function(){ta.placeholder='লিখুন বা 🎤 চেপে বলুন...'})}
})();
