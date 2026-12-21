/* v18 - no more full page refresh: forms inside the page content are sent in the background and only the content is replaced */
(function () {
  if (window.__rgAjax) return; window.__rgAjax = 1;
  var busy = false, st = document.createElement('style');
  st.textContent = '.rgtoast{position:fixed;left:50%;top:14px;transform:translateX(-50%);z-index:99999;display:flex;flex-direction:column;gap:8px;width:min(92vw,460px);pointer-events:none}' +
    '.rgtoast div{pointer-events:auto;padding:12px 16px;border-radius:12px;font-size:14px;font-weight:600;color:#fff;background:#111827e6;border:1px solid #ffffff22;box-shadow:0 8px 30px #0008;backdrop-filter:blur(10px);animation:rgin .18s ease}' +
    '.rgtoast .ok{border-color:#34d399;background:#064e3bf0}.rgtoast .err{border-color:#f87171;background:#7f1d1df0}' +
    '@keyframes rgin{from{opacity:0;transform:translateY(-8px)}to{opacity:1;transform:none}}' +
    '.wrap.rgfull .card{content-visibility:visible!important}' +  /* real card heights after a save, not the 260px guess */
    '.rgbusy{opacity:.6;pointer-events:none;transition:opacity .15s}';
  document.head.appendChild(st);
  var tb = document.createElement('div'); tb.className = 'rgtoast'; document.body.appendChild(tb);
  function toast(msg, cls) {
    var d = document.createElement('div'); d.className = cls || ''; d.textContent = msg; tb.appendChild(d);
    setTimeout(function () { d.style.transition = 'opacity .3s'; d.style.opacity = 0; setTimeout(function () { d.remove(); }, 320); }, 3800);
  }
  window.rgToast = toast;
  function runScripts(root) {
    root.querySelectorAll('script').forEach(function (o) {
      var n = document.createElement('script');
      if (o.src) { n.src = o.src; }
      else { n.text = o.textContent.replace(/(^|[;\n])(\s*)(?:const|let)\s/g, '$1$2var '); }  /* re-running a page script must not fail on "already declared" */
      o.parentNode.replaceChild(n, o);
    });
  }
  function fileName(res) {
    var m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(res.headers.get('Content-Disposition') || '');
    return m ? decodeURIComponent(m[1]) : 'download';
  }
  /* keep the thing you were working on at the same place on the screen */
  function keyOf(el) {
    if (el.matches('tr.plrow')) return 'plan:' + el.getAttribute('data-id');
    var v = function (n) { var i = el.querySelector('input[name="' + n + '"]'); return i ? i.value : ''; };
    var id = v('plan_id') || v('product_id') || v('rid') || v('id');
    return id ? 'form:' + v('action') + ':' + id : '';
  }
  function marks(root) { return Array.prototype.slice.call(root.querySelectorAll('tr.plrow, form')).filter(keyOf); }
  function sameKey(list, key) { return list.filter(function (el) { return keyOf(el) === key; }); }  /* one product can have the same form twice on the page */
  function takeAnchors(form) {
    var w = document.querySelector('.wrap'); if (!w) return [];
    var all = marks(w), vis = all.filter(function (el) { var r = el.getBoundingClientRect(); return r.height && r.bottom > 0 && r.top < innerHeight; });
    if (form && vis.indexOf(form) > 0) { vis.splice(vis.indexOf(form), 1); vis.unshift(form); }  /* the pressed form first */
    return vis.map(function (el) { return { key: keyOf(el), n: sameKey(all, keyOf(el)).indexOf(el), top: el.getBoundingClientRect().top }; });
  }
  var anchors = [];
  function swap(html, url, same) {
    var d = new DOMParser().parseFromString(html, 'text/html');
    var nw = d.querySelector('.wrap'), ow = document.querySelector('.wrap');
    if (!nw || !ow) { location.reload(); return; }
    var y = window.scrollY, scripts = Array.prototype.slice.call(nw.querySelectorAll('script'));
    var flashes = Array.prototype.slice.call(nw.querySelectorAll(':scope > .flash'));
    flashes.forEach(function (f) { toast(f.textContent.trim(), /err/.test(f.className) ? 'err' : 'ok'); f.remove(); });
    if (!anchors.length) anchors = takeAnchors(null);
    var opened = Array.prototype.map.call(ow.querySelectorAll('details'), function (x) { return x.open; });
    var side = Array.prototype.map.call(ow.querySelectorAll('.tw'), function (x) { return x.scrollLeft; });
    ow.style.minHeight = ow.offsetHeight + 'px';          /* page must not collapse while the content is replaced */
    ow.classList.add('rgfull');
    ow.innerHTML = nw.innerHTML;
    runScripts(ow);
    if (same) {
      Array.prototype.forEach.call(ow.querySelectorAll('details'), function (x, i) { if (opened[i]) x.open = true; });
      Array.prototype.forEach.call(ow.querySelectorAll('.tw'), function (x, i) { if (side[i]) x.scrollLeft = side[i]; });
    }
    if (d.title) document.title = d.title;
    var sb = d.getElementById('sbal'), ob = document.getElementById('sbal'); if (sb && ob) ob.textContent = sb.textContent;
    var na = d.body.querySelectorAll('a[href]'), oa = document.body.querySelectorAll('a[href]');
    if (na.length === oa.length) { for (var i = 0; i < na.length; i++) { if (!ow.contains(oa[i]) && oa[i].className !== na[i].className) oa[i].className = na[i].className; } }
    /* the site CSS has scroll-behavior:smooth: scrollTo would first sit at the top and then glide down = the "page jumps down by itself" bug. Jump instantly instead. */
    var de = document.documentElement, sbv = de.style.scrollBehavior;
    de.style.scrollBehavior = 'auto';
    window.scrollTo(0, same ? y : 0);
    ow.style.minHeight = '';
    if (same) {
      var now = marks(ow);
      for (var k = 0; k < anchors.length; k++) {
        var hit = sameKey(now, anchors[k].key)[anchors[k].n];
        if (hit && hit.getBoundingClientRect().height) { window.scrollBy(0, hit.getBoundingClientRect().top - anchors[k].top); break; }
      }
    }
    anchors = [];
    setTimeout(function () { de.style.scrollBehavior = sbv; }, 60);
  }
  function go(url, opts, btn) {
    return fetch(url, opts).then(function (res) {
      var ct = res.headers.get('Content-Type') || '';
      if (res.headers.get('Content-Disposition') || !/text\/html/i.test(ct)) {
        return res.blob().then(function (b) {
          var a = document.createElement('a'); a.href = URL.createObjectURL(b); a.download = fileName(res);
          document.body.appendChild(a); a.click(); setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 4000);
          toast('Downloaded', 'ok');
        });
      }
      var here = location.pathname, there = new URL(res.url).pathname;
      return res.text().then(function (html) {
        if (!res.ok) {                                                   /* error page (404 / 500): keep the current page, just tell the user */
          if (res.status === 404 || res.status === 401 || res.status === 403) { toast('Page not found - opening Products', 'err'); setTimeout(function () { location.assign('/admin/products'); }, 900); }
          else { toast('Server error (' + res.status + ') - please try again', 'err'); }
          return;
        }
        if (res.redirected && there !== here) { location.assign(res.url); return; }       /* went to another page: open it normally */
        if (res.redirected) history.replaceState(null, '', res.url);
        swap(html, res.url, true);
      });
    });
  }
  window.rgReload = function () { return go(location.href, { credentials: 'same-origin', headers: { 'X-Requested-With': 'fetch' } }).catch(function () { location.reload(); }); };
  document.addEventListener('submit', function (e) {
    var f = e.target;
    if (e.defaultPrevented || !(f instanceof HTMLFormElement) || busy) { if (busy && f instanceof HTMLFormElement && !e.defaultPrevented && f.closest('.wrap')) e.preventDefault(); return; }
    /* v18.6: read attributes with getAttribute - a form that has a field named "action" (every admin form does) made f.action the <input> element, so the background POST went to /admin/[object HTMLInputElement] = Not Found and nothing was saved */
    if ((f.getAttribute('method') || 'get').toLowerCase() !== 'post' || f.getAttribute('target') || f.hasAttribute('data-noajax') || !f.closest('.wrap')) return;
    var act = new URL(f.getAttribute('action') || location.href, location.href);
    if (act.origin !== location.origin) return;
    e.preventDefault();
    var fd; try { fd = new FormData(f, e.submitter || undefined); } catch (x) { fd = new FormData(f); if (e.submitter && e.submitter.name) fd.append(e.submitter.name, e.submitter.value); }
    var btn = e.submitter, old = btn ? btn.innerHTML : '';
    anchors = takeAnchors(f);
    busy = true; f.classList.add('rgbusy'); if (btn) { btn.disabled = true; btn.innerHTML = '...'; }
    go(act.href, { method: 'POST', body: fd, credentials: 'same-origin', headers: { 'X-Requested-With': 'fetch' } })
      .catch(function () { toast('Network problem - please try again', 'err'); })
      .then(function () { busy = false; f.classList.remove('rgbusy'); if (btn && document.contains(btn)) { btn.disabled = false; btn.innerHTML = old; } });
  }, false);
})();
