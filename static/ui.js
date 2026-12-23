/* সম্মিলিত প্রয়াস — shared UI layer (v7.0)
 * Loaded on every page. Provides:
 *  1. Display settings panel: Dark/Light theme, Bengali font choice, English/Bengali digits
 *  2. Number (Indian grouping) and date (Bengali) formatting
 *  3. Mobile-first tables (card layout on small screens)
 *  4. Auto logout after inactivity (with a warning countdown)
 *  5. Admin confirmation dialogs for risky actions
 *  6. Cross-tab logout
 */
(function () {
  'use strict';

  var doc = document, root = doc.documentElement;
  var LS = {
    get: function (k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set: function (k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } },
    del: function (k) { try { localStorage.removeItem(k); } catch (e) { /* ignore */ } }
  };
  function meta(name) { var m = doc.querySelector('meta[name="' + name + '"]'); return m ? m.content : ''; }
  var ROLE = meta('sp-auth') || 'none';
  var IS_REPORT = false; // set once DOM is ready

  /* ------------------------------------------------------------------ */
  /* 1. Settings: theme / font / digits                                  */
  /* ------------------------------------------------------------------ */
  var FONTS = [
    { id: 'hind', name: 'হিন্দ শিলিগুড়ি', css: "'Hind Siliguri'" },
    { id: 'noto', name: 'নোটো স্যান্স বাংলা', css: "'Noto Sans Bengali'" }
  ];
  var SAMPLE = 'সম্মিলিত প্রয়াস — জমা ১২,৫০০ ৳';

  function getTheme() { return root.getAttribute('data-theme') === 'dark' ? 'dark' : 'light'; }
  function setTheme(t) {
    if (t === 'dark') root.setAttribute('data-theme', 'dark'); else root.removeAttribute('data-theme');
    LS.set('sp_theme', t);
    syncPanel();
    window.dispatchEvent(new Event('sp-theme'));
  }
  function getFont() { var f = LS.get('sp_font'); return (f === 'noto') ? 'noto' : 'hind'; }
  function setFont(f) {
    root.setAttribute('data-font', f); LS.set('sp_font', f); syncPanel();
  }
  function getDigits() { return LS.get('sp_digits') === 'bn' ? 'bn' : 'en'; }
  function setDigits(d) {
    LS.set('sp_digits', d); syncPanel(); formatAll(doc.body);
    window.dispatchEvent(new Event('resize')); // redraw canvas charts
  }
  root.setAttribute('data-font', getFont());

  var panel, fab, themeBtn;
  function buildPanel() {
    var nav = doc.querySelector('header nav');
    fab = doc.createElement('button');
    fab.type = 'button'; fab.setAttribute('aria-label', 'প্রদর্শন সেটিংস');
    fab.setAttribute('aria-expanded', 'false'); fab.title = 'ফন্ট ও সংখ্যার ধরন';
    fab.className = nav ? 'sp-nav-btn sp-nav-aa' : 'sp-fab sp-fab-top';
    fab.innerHTML = '<span aria-hidden="true">Aa</span>';
    if (nav) {
      // quick dark-mode switch in the header, right beside Login / Logout
      themeBtn = doc.createElement('button');
      themeBtn.type = 'button'; themeBtn.className = 'sp-nav-btn sp-nav-theme';
      themeBtn.addEventListener('click', function () { setTheme(getTheme() === 'dark' ? 'light' : 'dark'); });
      nav.appendChild(makeInstallBtn('sp-nav-btn sp-nav-install', '<span aria-hidden="true">📲</span> <span class="sp-install-txt">ইন্সটল</span>'));
      nav.appendChild(themeBtn); nav.appendChild(fab);
    }

    panel = doc.createElement('div');
    panel.className = 'sp-panel' + (nav ? ' sp-panel-top' : ' sp-panel-corner'); panel.hidden = true; panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', 'প্রদর্শন সেটিংস');

    var fontOpts = FONTS.map(function (f) {
      return '<button type="button" class="sp-opt sp-font-opt" data-font="' + f.id + '" style="font-family:' + f.css + ',sans-serif">' +
        '<b>' + f.name + '</b><span>' + SAMPLE + '</span></button>';
    }).join('');

    panel.innerHTML =
      '<div class="sp-panel-head"><strong>প্রদর্শন সেটিংস</strong><button type="button" class="sp-close" aria-label="বন্ধ করুন">×</button></div>' +
      '<div class="sp-group"><span class="sp-label">থিম</span><div class="sp-seg">' +
        '<button type="button" class="sp-opt" data-theme-set="light">☀️ লাইট</button>' +
        '<button type="button" class="sp-opt" data-theme-set="dark">🌙 ডার্ক</button></div></div>' +
      '<div class="sp-group"><span class="sp-label">বাংলা ফন্ট</span><div class="sp-fonts">' + fontOpts + '</div></div>' +
      '<div class="sp-group"><span class="sp-label">সংখ্যা</span><div class="sp-seg">' +
        '<button type="button" class="sp-opt" data-digits-set="en">123 ইংরেজি</button>' +
        '<button type="button" class="sp-opt" data-digits-set="bn">১২৩ বাংলা</button></div></div>' +
      '<div class="sp-group sp-install-group"><span class="sp-label">অ্যাপ</span></div>' +
      '<p class="sp-hint">পছন্দ এই ব্রাউজারে সংরক্ষিত থাকবে।</p>';
    panel.querySelector('.sp-install-group').appendChild(makeInstallBtn('sp-opt sp-install-opt', '📲 অ্যাপ ইন্সটল করুন'));

    if (!nav) doc.body.appendChild(fab);
    doc.body.appendChild(panel);

    fab.addEventListener('click', function () { togglePanel(panel.hidden); });
    panel.addEventListener('click', function (e) {
      var t = e.target.closest('button'); if (!t) return;
      if (t.classList.contains('sp-close')) return togglePanel(false);
      if (t.dataset.themeSet) setTheme(t.dataset.themeSet);
      else if (t.dataset.font) setFont(t.dataset.font);
      else if (t.dataset.digitsSet) setDigits(t.dataset.digitsSet);
    });
    doc.addEventListener('keydown', function (e) { if (e.key === 'Escape' && !panel.hidden) togglePanel(false); });
    doc.addEventListener('click', function (e) {
      if (!panel.hidden && !panel.contains(e.target) && !fab.contains(e.target)) togglePanel(false);
    });
    syncPanel();
  }
  function togglePanel(show) {
    panel.hidden = !show; fab.setAttribute('aria-expanded', show ? 'true' : 'false');
    if (show) { var b = panel.querySelector('.sp-opt'); if (b) b.focus(); }
  }
  function syncPanel() {
    if (!panel) return;
    if (themeBtn) {
      var dk = getTheme() === 'dark';
      themeBtn.innerHTML = '<span aria-hidden="true">' + (dk ? '☀️' : '🌙') + '</span>';
      themeBtn.title = dk ? 'লাইট মোডে যান' : 'ডার্ক মোডে যান';
      themeBtn.setAttribute('aria-label', themeBtn.title);
    }
    var t = getTheme(), f = getFont(), d = getDigits();
    panel.querySelectorAll('[data-theme-set]').forEach(function (b) { b.classList.toggle('on', b.dataset.themeSet === t); });
    panel.querySelectorAll('[data-font]').forEach(function (b) { b.classList.toggle('on', b.dataset.font === f); });
    panel.querySelectorAll('[data-digits-set]').forEach(function (b) { b.classList.toggle('on', b.dataset.digitsSet === d); });
  }

  /* ------------------------------------------------------------------ */
  /* 1b. App install (PWA)                                               */
  /* ------------------------------------------------------------------ */
  var deferredInstall = null, installBtns = [];
  var isStandalone = (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) || window.navigator.standalone === true;
  var UA = navigator.userAgent || '';
  var IS_IOS = /iphone|ipad|ipod/i.test(UA) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);

  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault(); deferredInstall = e; refreshInstallUi();
  });
  window.addEventListener('appinstalled', function () {
    deferredInstall = null; isStandalone = true; refreshInstallUi();
    dialog({ title: 'অ্যাপ ইন্সটল হয়েছে', level: 'info', noCancel: true, okText: 'ঠিক আছে',
      html: 'এখন হোম স্ক্রিন / অ্যাপ লিস্ট থেকে <b>সম্মিলিত প্রয়াস</b> খুলতে পারবেন।' });
  });

  function refreshInstallUi() {
    installBtns.forEach(function (b) { b.hidden = isStandalone; });
  }
  function makeInstallBtn(cls, html) {
    var b = doc.createElement('button');
    b.type = 'button'; b.className = cls; b.innerHTML = html;
    b.title = 'সম্মিলিত প্রয়াস অ্যাপ হিসেবে ইন্সটল করুন'; b.setAttribute('aria-label', b.title);
    b.hidden = isStandalone;
    b.addEventListener('click', installApp);
    installBtns.push(b); return b;
  }
  function installApp() {
    if (deferredInstall) {
      var ev = deferredInstall; deferredInstall = null;
      ev.prompt();
      if (ev.userChoice) ev.userChoice.then(function () { refreshInstallUi(); });
      return;
    }
    var steps = IS_IOS
      ? '<ol class="sp-steps"><li>Safari-র নিচে <b>Share</b> বাটন (⬆️) চাপুন</li><li>নিচে স্ক্রল করে <b>“Add to Home Screen”</b> চাপুন</li><li>ডানে উপরে <b>Add</b> চাপুন</li></ol><p class="sp-hint">iPhone/iPad-এ শুধু Safari ব্রাউজার থেকে ইন্সটল করা যায়।</p>'
      : '<ol class="sp-steps"><li>ব্রাউজারের মেনু (⋮) খুলুন</li><li><b>“Install app”</b> বা <b>“Add to Home screen”</b> চাপুন</li><li>নিশ্চিত করুন</li></ol><p class="sp-hint">Chrome / Edge / Samsung Internet-এ এই অপশন পাওয়া যায়। অপশন না দেখালে পেজটি একবার রিফ্রেশ করে আবার চেষ্টা করুন।</p>';
    dialog({ title: 'অ্যাপ ইন্সটল করুন', level: 'info', noCancel: true, okText: 'বুঝেছি', html: steps });
  }
  if ('serviceWorker' in navigator && (location.protocol === 'https:' || location.hostname === 'localhost' || location.hostname === '127.0.0.1')) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(function () { /* ignore */ });
    });
  }

  /* ------------------------------------------------------------------ */
  /* 2. Number & date formatting                                         */
  /* ------------------------------------------------------------------ */
  var BN_DIGITS = '০১২৩৪৫৬৭৮৯';
  var MONTHS_BN = ['জানুয়ারি', 'ফেব্রুয়ারি', 'মার্চ', 'এপ্রিল', 'মে', 'জুন', 'জুলাই', 'আগস্ট', 'সেপ্টেম্বর', 'অক্টোবর', 'নভেম্বর', 'ডিসেম্বর'];
  var SKIP_TAGS = { SCRIPT: 1, STYLE: 1, TEXTAREA: 1, INPUT: 1, SELECT: 1, OPTION: 1, CODE: 1, PRE: 1, NOSCRIPT: 1 };

  function toBnDigits(s) { return s.replace(/[0-9]/g, function (d) { return BN_DIGITS[+d]; }); }

  // 1,250,000 -> 12,50,000 (lakh/crore grouping used in Bangladesh)
  function indianGroup(str) {
    var parts = str.replace(/,/g, '').split('.'), n = parts[0];
    if (n.length > 3) {
      var last3 = n.slice(-3), rest = n.slice(0, -3);
      n = rest.replace(/\B(?=(\d{2})+(?!\d))/g, ',') + ',' + last3;
    }
    return parts.length > 1 ? n + '.' + parts[1] : n;
  }

  function periodBn(h) {
    if (h < 4) return 'রাত'; if (h < 6) return 'ভোর'; if (h < 12) return 'সকাল';
    if (h < 16) return 'দুপুর'; if (h < 18) return 'বিকাল'; if (h < 20) return 'সন্ধ্যা'; return 'রাত';
  }
  function fmtDateOnly(y, m, d) { return (+d) + ' ' + MONTHS_BN[(+m) - 1] + ' ' + y; }

  // Timestamps from the database are UTC; show them in Bangladesh time.
  var TS_RE = /\b(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?\s?(Z|[+-]\d{2}(?::?\d{2})?)?/g;
  var DATE_RE = /\b(\d{4})-(\d{2})-(\d{2})\b/g;
  var COMMA_NUM_RE = /\d{1,3}(?:,\d{3})+(?:\.\d+)?/g;

  function fmtTimestamp(m, y, mo, d, hh, mm, ss, tz) {
    var dt;
    if (tz) {
      var z = tz === 'Z' ? 'Z' : (/^[+-]\d{2}$/.test(tz) ? tz + ':00' : tz.replace(/^([+-]\d{2})(\d{2})$/, '$1:$2'));
      dt = new Date(y + '-' + mo + '-' + d + 'T' + hh + ':' + mm + ':' + (ss || '00') + z);
      if (isNaN(dt)) return m;
      dt = new Date(dt.getTime() + 6 * 3600 * 1000); // Asia/Dhaka = UTC+6
      var H = dt.getUTCHours(), M = dt.getUTCMinutes();
      return fmtDateOnly(dt.getUTCFullYear(), dt.getUTCMonth() + 1, dt.getUTCDate()) + ', ' + clock(H, M);
    }
    return fmtDateOnly(y, mo, d) + ', ' + clock(+hh, +mm);
  }
  function clock(H, M) {
    var h12 = H % 12 || 12;
    return periodBn(H) + ' ' + h12 + ':' + (M < 10 ? '0' + M : M);
  }

  function formatText(s, digits) {
    var out = s;
    if (/\d{4}-\d{2}-\d{2}/.test(out)) {
      out = out.replace(TS_RE, fmtTimestamp).replace(DATE_RE, function (m, y, mo, d) {
        return (+mo >= 1 && +mo <= 12) ? fmtDateOnly(y, mo, d) : m;
      });
    }
    if (out.indexOf(',') > -1) out = out.replace(COMMA_NUM_RE, indianGroup);
    if (digits === 'bn') out = toBnDigits(out);
    return out;
  }

  var state = new WeakMap(); // text node -> {orig, out}
  var busy = false;
  function processNode(node, digits) {
    var rec = state.get(node);
    var orig = (rec && node.data === rec.out) ? rec.orig : node.data;
    if (!/[0-9০-৯]/.test(orig)) return;
    var out = formatText(orig, digits);
    if (out !== node.data) { busy = true; node.data = out; busy = false; }
    if (out !== orig) state.set(node, { orig: orig, out: out }); else if (rec) state.delete(node);
  }
  function skipEl(el) {
    for (var e = el; e && e !== doc.body; e = e.parentElement) {
      if (SKIP_TAGS[e.tagName] || e.hasAttribute('data-nofmt') || e.isContentEditable) return true;
    }
    return false;
  }
  function formatAll(rootEl) {
    if (!rootEl || IS_REPORT) return;
    var digits = getDigits();
    var w = doc.createTreeWalker(rootEl, NodeFilter.SHOW_TEXT, null), n, list = [];
    while ((n = w.nextNode())) {
      if (n.parentElement && !skipEl(n.parentElement)) list.push(n);
    }
    list.forEach(function (t) { processNode(t, digits); });
  }
  function observeChanges() {
    var pending = new Set(), scheduled = false;
    function flush() {
      scheduled = false; var d = getDigits();
      pending.forEach(function (n) { if (n.isConnected && n.parentElement && !skipEl(n.parentElement)) processNode(n, d); });
      pending.clear();
    }
    new MutationObserver(function (muts) {
      if (busy) return;
      muts.forEach(function (m) {
        if (m.type === 'characterData') pending.add(m.target);
        else m.addedNodes.forEach(function (a) {
          if (a.nodeType === 3) pending.add(a);
          else if (a.nodeType === 1 && !(a.classList && a.classList.contains('sp-panel'))) {
            var w = doc.createTreeWalker(a, NodeFilter.SHOW_TEXT, null), t;
            while ((t = w.nextNode())) pending.add(t);
          }
        });
      });
      if (!scheduled && pending.size) { scheduled = true; requestAnimationFrame(flush); }
    }).observe(doc.body, { childList: true, subtree: true, characterData: true });
  }

  /* ------------------------------------------------------------------ */
  /* 3. Mobile-first tables                                              */
  /* ------------------------------------------------------------------ */
  function responsiveTables() {
    doc.querySelectorAll('.table-wrap table').forEach(function (tbl) {
      if (tbl.closest('.print-report')) return;
      var heads = [];
      var hr = tbl.querySelector('thead tr');
      if (!hr) return;
      hr.querySelectorAll('th').forEach(function (th) {
        // keep the visible heading but drop trailing <small> hints
        var c = th.cloneNode(true); c.querySelectorAll('small').forEach(function (s) { s.remove(); });
        heads.push(c.textContent.trim());
      });
      tbl.classList.add('rt');
      if (heads.length > 8) tbl.classList.add('rt-grid');
      tbl.querySelectorAll('tbody tr').forEach(function (tr) {
        Array.prototype.forEach.call(tr.children, function (td, i) {
          if (td.tagName === 'TD' && !td.hasAttribute('data-label')) td.setAttribute('data-label', heads[i] || '');
        });
      });
    });
  }

  /* ------------------------------------------------------------------ */
  /* Dialog helper (used by idle warning and admin confirmations)        */
  /* ------------------------------------------------------------------ */
  function dialog(opts) {
    // opts: title, html, level (danger|warn|info), okText, cancelText, skipKey, typeToConfirm, onOk, onCancel, noCancel
    var ov = doc.createElement('div'); ov.className = 'sp-overlay';
    var box = doc.createElement('div'); box.className = 'sp-dialog sp-' + (opts.level || 'info');
    box.setAttribute('role', 'alertdialog'); box.setAttribute('aria-modal', 'true');
    var icon = { danger: '⚠️', warn: '❗', info: 'ℹ️' }[opts.level || 'info'];
    box.innerHTML =
      '<div class="sp-dialog-icon" aria-hidden="true">' + icon + '</div>' +
      '<h3 class="sp-dialog-title"></h3><div class="sp-dialog-body"></div>' +
      (opts.typeToConfirm ? '<label class="sp-type">নিশ্চিত করতে নিচে <b></b> লিখুন<input type="text" autocomplete="off" inputmode="text"></label>' : '') +
      (opts.skipKey ? '<label class="sp-skip"><input type="checkbox"> এই পেজ বন্ধ না করা পর্যন্ত আর জিজ্ঞেস করবেন না</label>' : '') +
      '<div class="sp-dialog-actions">' +
        (opts.noCancel ? '' : '<button type="button" class="sp-btn sp-cancel"></button>') +
        '<button type="button" class="sp-btn sp-ok ' + (opts.level === 'danger' ? 'sp-ok-danger' : '') + '"></button></div>';
    box.querySelector('.sp-dialog-title').textContent = opts.title || '';
    box.querySelector('.sp-dialog-body').innerHTML = opts.html || '';
    var ok = box.querySelector('.sp-ok'), cancel = box.querySelector('.sp-cancel');
    ok.textContent = opts.okText || 'হ্যাঁ, নিশ্চিত';
    if (cancel) cancel.textContent = opts.cancelText || 'বাতিল';
    var typed = box.querySelector('.sp-type input');
    if (typed) {
      box.querySelector('.sp-type b').textContent = opts.typeToConfirm;
      ok.disabled = true;
      typed.addEventListener('input', function () {
        ok.disabled = typed.value.trim().replace(/[০-৯]/g, function (c) { return BN_DIGITS.indexOf(c); }) !== String(opts.typeToConfirm);
      });
    }
    ov.appendChild(box); doc.body.appendChild(ov);
    var prevFocus = doc.activeElement;
    function close() { ov.remove(); doc.removeEventListener('keydown', onKey, true); if (prevFocus && prevFocus.focus) try { prevFocus.focus(); } catch (e) { /* ignore */ } }
    function onKey(e) {
      if (e.key === 'Escape' && !opts.noCancel) { e.stopPropagation(); close(); if (opts.onCancel) opts.onCancel(); }
    }
    doc.addEventListener('keydown', onKey, true);
    ok.addEventListener('click', function () {
      var skip = box.querySelector('.sp-skip input');
      if (opts.skipKey && skip && skip.checked) { try { sessionStorage.setItem(opts.skipKey, '1'); } catch (e) { /* ignore */ } }
      close(); if (opts.onOk) opts.onOk();
    });
    if (cancel) cancel.addEventListener('click', function () { close(); if (opts.onCancel) opts.onCancel(); });
    setTimeout(function () { (typed || (cancel && opts.level === 'danger' ? cancel : ok)).focus(); }, 30);
    return { close: close, box: box };
  }

  /* ------------------------------------------------------------------ */
  /* 4. Auto logout after inactivity                                     */
  /* ------------------------------------------------------------------ */
  function setupIdle() {
    if (ROLE !== 'admin' && ROLE !== 'member') return;
    var cfg = (meta('sp-idle') || '600,60').split(',');
    var LIMIT = (+cfg[0] || 600) * 1000, WARN = (+cfg[1] || 60) * 1000;
    var KEY = 'sp_last_activity', PING_EVERY = 60 * 1000;
    var lastPing = Date.now(), warnDlg = null, loggingOut = false;

    function mark() { LS.set(KEY, String(Date.now())); }
    function last() { return +(LS.get(KEY) || Date.now()); }
    mark();

    var thr = 0;
    function onActivity() {
      if (warnDlg) return; // while the warning is open only the button counts
      var now = Date.now(); if (now - thr < 1000) return; thr = now; mark();
      if (now - lastPing > PING_EVERY) ping();
    }
    ['mousemove', 'mousedown', 'keydown', 'scroll', 'touchstart', 'click', 'input'].forEach(function (ev) {
      window.addEventListener(ev, onActivity, { passive: true, capture: true });
    });

    function loginUrl() { return (ROLE === 'admin' ? '/login' : '/member-login') + '?expired=1'; }
    function ping() {
      lastPing = Date.now();
      return fetch('/session/keepalive', { method: 'POST', credentials: 'same-origin', cache: 'no-store' })
        .then(function (r) { if (r.status === 401) expireNow(true); })
        .catch(function () { /* offline: the timer still logs out locally */ });
    }
    function expireNow(alreadyServerSide) {
      if (loggingOut) return; loggingOut = true;
      if (warnDlg) warnDlg.close();
      LS.set('sp_logout', String(Date.now()));
      var go = function () { window.location.replace(loginUrl()); };
      if (alreadyServerSide) return go();
      fetch('/logout', { method: 'POST', credentials: 'same-origin', redirect: 'manual' }).then(go, go);
    }
    function showWarning(remainMs) {
      var secs = Math.max(0, Math.ceil(remainMs / 1000));
      warnDlg = dialog({
        level: 'warn', title: 'আপনি কি এখনও আছেন?', noCancel: true, okText: 'হ্যাঁ, আমি আছি',
        html: 'নিষ্ক্রিয় থাকায় নিরাপত্তার জন্য <b class="sp-count"></b> সেকেন্ড পর স্বয়ংক্রিয়ভাবে লগআউট হবে।',
        onOk: function () { warnDlg = null; mark(); ping(); }
      });
    }
    setInterval(function () {
      if (loggingOut) return;
      var idle = Date.now() - last(), remain = LIMIT - idle;
      if (remain <= 0) return expireNow(false);
      if (remain <= WARN) {
        if (!warnDlg) showWarning(remain);
        var c = warnDlg && warnDlg.box.querySelector('.sp-count');
        if (c) { var v = String(Math.ceil(remain / 1000)); c.textContent = getDigits() === 'bn' ? toBnDigits(v) : v; }
      } else if (warnDlg) { // activity in another tab
        warnDlg.close(); warnDlg = null;
      }
    }, 1000);
    doc.addEventListener('visibilitychange', function () { if (!doc.hidden && Date.now() - last() >= LIMIT) expireNow(false); });

    // keep the server session alive while the person is active on this page
    setTimeout(ping, 1500);
  }

  /* ------------------------------------------------------------------ */
  /* 5. Logout: cross-tab + no stale pages                               */
  /* ------------------------------------------------------------------ */
  function setupLogout() {
    doc.addEventListener('submit', function (e) {
      var f = e.target;
      if (f && f.getAttribute && f.getAttribute('action') === '/logout') LS.set('sp_logout', String(Date.now()));
    }, true);
    window.addEventListener('storage', function (e) {
      if (e.key === 'sp_logout' && ROLE !== 'none') window.location.replace('/');
    });
  }

  /* ------------------------------------------------------------------ */
  /* 6. Admin confirmations                                              */
  /* ------------------------------------------------------------------ */
  function rowInfo(form) {
    var td = form.closest('td'), tr = form.closest('tr'), table = form.closest('table');
    if (!td || !tr || !table) return null;
    var name = (tr.firstElementChild && tr.firstElementChild.textContent || '').trim();
    var idx = Array.prototype.indexOf.call(tr.children, td);
    var th = table.querySelectorAll('thead th')[idx];
    var label = '';
    if (th) { var c = th.cloneNode(true); c.querySelectorAll('small').forEach(function (s) { s.remove(); }); label = c.textContent.trim(); }
    var btn = form.querySelector('button.toggle');
    return { name: name, label: label, paid: !!(btn && btn.classList.contains('paid')) };
  }
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }

  var RULES = [
    { re: /^\/admin\/toggle\//, level: 'warn', skipKey: 'sp_skip_toggle', title: 'জমার অবস্থা পরিবর্তন',
      msg: function (f) { var r = rowInfo(f); if (!r) return 'জমার অবস্থা পরিবর্তন করবেন?';
        return '<b>' + esc(r.name) + '</b> — <b>' + esc(r.label) + '</b> মাস<br>' + (r.paid ? '“জমা হয়েছে” থেকে <b>“জমা হয়নি”</b>' : '“জমা হয়নি” থেকে <b>“জমা হয়েছে”</b>') + ' করা হবে। এতে সদস্যের জমা-বকেয়া হিসাব বদলাবে।'; } },
    { re: /^\/admin\/down-payment\//, level: 'warn', skipKey: 'sp_skip_toggle', title: 'ডাউন পেমেন্টের অবস্থা পরিবর্তন',
      msg: function (f) { var r = rowInfo(f); return (r ? '<b>' + esc(r.name) + '</b> — ' : '') + 'ডাউন পেমেন্টের অবস্থা পরিবর্তন করবেন? এতে জমা-বকেয়া হিসাব বদলাবে।'; } },
    { re: /^\/admin\/dps\/\d+\/toggle-payment/, level: 'warn', skipKey: 'sp_skip_toggle', title: 'DPS কিস্তির অবস্থা পরিবর্তন',
      msg: function () { return 'এই DPS কিস্তির অবস্থা পরিবর্তন করলে বর্তমান হিসাবকৃত ব্যালান্স বদলাবে। চালিয়ে যাবেন?'; } },
    { re: /^\/admin\/delete-year/, level: 'danger', title: 'পুরো বছর মুছে ফেলা হচ্ছে!',
      msg: function (f) { var y = (f.querySelector('[name="year"]') || {}).value || '';
        return '<b>' + esc(y) + '</b> সালের সব জমার তথ্য ও সেটিংস <b>স্থায়ীভাবে মুছে যাবে</b>। এটি ফেরানো যাবে না। আগে Full Backup নিয়েছেন তো?'; },
      confirmText: function (f) { return (f.querySelector('[name="year"]') || {}).value || ''; } },
    { re: /^\/admin\/member\/\d+\/toggle-status/, level: 'danger', title: 'সদস্যের স্ট্যাটাস পরিবর্তন',
      msg: function (f) { var r = rowInfo(f); var b = f.querySelector('button'); var rem = b && /remove/i.test(b.textContent);
        return '<b>' + esc(r ? r.name : '') + '</b>-কে ' + (rem ? '<b>নিষ্ক্রিয় (Remove)</b> করা হবে। তিনি সদস্য তালিকা ও হিসাব থেকে বাদ পড়বেন।' : '<b>সক্রিয়</b> করা হবে।'); } },
    { re: /\/delete$/, level: 'danger', title: 'মুছে ফেলার নিশ্চিতকরণ',
      msg: function () { return 'এই তথ্যটি <b>স্থায়ীভাবে মুছে যাবে</b>। এটি ফেরানো যাবে না।'; } },
    { re: /^\/admin\/constitution\/remove/, level: 'danger', title: 'গঠনতন্ত্র সরানো হচ্ছে', msg: function () { return 'সংরক্ষিত গঠনতন্ত্র PDF সরিয়ে ফেলা হবে।'; } },
    { re: /^\/admin\/site-assets\/clear/, level: 'warn', title: 'ব্যাকগ্রাউন্ড ছবি সরানো', msg: function () { return 'বর্তমান ব্যাকগ্রাউন্ড ছবিটি সরিয়ে ফেলা হবে।'; } },
    { re: /^\/admin\/admin-password/, level: 'danger', title: 'Admin Password পরিবর্তন', msg: function () { return 'Admin Password বদলাতে যাচ্ছেন। নতুন পাসওয়ার্ডটি মনে রাখুন বা নিরাপদ জায়গায় লিখে রাখুন।'; } },
    { re: /^\/admin\/member-login-settings/, level: 'danger', title: 'সদস্যদের লগইন তথ্য পরিবর্তন', msg: function () { return 'এতে <b>সব সদস্যের</b> ইমেইল/পাসওয়ার্ড বদলে যেতে পারে। সদস্যদের নতুন তথ্য জানাতে হবে।'; } },
    { re: /^\/admin\/year-settings/, level: 'warn', title: 'বছরের সেটিংস সংরক্ষণ', msg: function () { return 'মাসিক চাঁদা, Mandatory মাস বা Down Payment বদলালে <b>সব সদস্যের জমা-বকেয়া নতুন করে হিসাব হবে</b>। সংরক্ষণ করবেন?'; } },
    { re: /^\/admin\/investment-settings/, level: 'warn', title: 'বিনিয়োগ/ব্যালান্স সংরক্ষণ', msg: function () { return 'জমি ক্রয়, ব্যাংক ব্যালান্স ইত্যাদি বদলালে সবার দেখা আর্থিক সারাংশ বদলাবে। সংরক্ষণ করবেন?'; } },
    { re: /^\/admin\/(fdr|dps)\/\d+\/edit/, level: 'warn', title: 'FDR/DPS পরিবর্তন সংরক্ষণ', msg: function () { return 'FDR/DPS-এর তথ্য বদলালে বর্তমান ব্যালান্স বদলাবে। সংরক্ষণ করবেন?'; } },
    { re: /^\/admin\/member\/\d+$/, level: 'warn', title: 'সদস্যের তথ্য সংরক্ষণ', msg: function () { return 'সদস্যের তথ্য (মাসিক চাঁদাসহ) পরিবর্তন সংরক্ষণ করবেন?'; } },
    { re: /^\/admin\/add-year/, level: 'warn', title: 'নতুন বছর যোগ', msg: function (f) { var y = (f.querySelector('[name="year"]') || {}).value || ''; return '<b>' + esc(y) + '</b> সাল যোগ করা হবে। সঠিক বছর দিয়েছেন তো?'; } },
    { re: /^\/admin\/(home-content|reminder-settings|committee\/\d+\/edit|meeting\/\d+\/edit|notice\/\d+\/edit)/, level: 'info', title: 'পরিবর্তন সংরক্ষণ', msg: function () { return 'আপনার পরিবর্তনগুলো সংরক্ষণ করবেন?'; } }
  ];

  function setupAdminConfirm() {
    if (ROLE !== 'admin') return;
    doc.addEventListener('submit', function (e) {
      var form = e.target;
      if (!form || form.tagName !== 'FORM' || (form.method || '').toLowerCase() !== 'post') return;
      if (form.dataset.spOk === '1') { delete form.dataset.spOk; return; }
      var onsub = form.getAttribute('onsubmit') || '';
      if (/confirm\(/.test(onsub)) return; // page already has its own confirmation
      var action = (form.getAttribute('action') || '').split('?')[0];
      if (!/^\/admin(\/|$)/.test(action)) return;
      var rule = null;
      for (var i = 0; i < RULES.length; i++) { if (RULES[i].re.test(action)) { rule = RULES[i]; break; } }
      if (!rule) return;
      if (rule.skipKey) { try { if (sessionStorage.getItem(rule.skipKey) === '1') return; } catch (err) { /* ignore */ } }
      e.preventDefault(); e.stopImmediatePropagation();
      var submitter = e.submitter;
      dialog({
        level: rule.level, title: rule.title, html: rule.msg(form), skipKey: rule.skipKey,
        typeToConfirm: rule.confirmText ? rule.confirmText(form) : null,
        okText: rule.level === 'danger' ? 'হ্যাঁ, নিশ্চিত' : 'হ্যাঁ, চালিয়ে যান',
        onOk: function () {
          form.dataset.spOk = '1';
          if (form.requestSubmit) { try { form.requestSubmit(submitter || undefined); return; } catch (err) { /* fall through */ } }
          form.submit();
        }
      });
    }, true);
  }


  /* ------------------------------------------------------------------ */
  /* 7. Payment requests: header link + pending banner + confirm forms   */
  /* ------------------------------------------------------------------ */
  function setupPayNav() {
    var info = meta('sp-pay'); if (!info) return;
    var parts = info.split('|'), kind = parts[0], count = parseInt(parts[1], 10) || 0;
    var nav = doc.querySelector('header nav');
    var onPay = location.pathname.indexOf('/pay') === 0;
    if (nav && !IS_REPORT) {
      var a = doc.createElement('a');
      a.href = '/pay'; a.className = 'sp-nav-pay';
      a.innerHTML = '💳 জমা' + (count > 0 ? '<span class="sp-badge" aria-label="' + count + 'টি অপেক্ষমাণ">' + count + '</span>' : '');
      nav.insertBefore(a, nav.firstChild);
    }
    if (count > 0 && !onPay && !IS_REPORT) {
      var main = doc.querySelector('main'); if (!main) return;
      var msg = kind === 'admin' ? count + 'টি জমার রিকোয়েস্ট আপনার চূড়ান্ত অনুমোদনের অপেক্ষায়'
        : kind === 'treasurer' ? count + 'টি আইটেম আপনার নজরে আছে — যাচাইয়ের অপেক্ষমাণ রিকোয়েস্ট বা আপডেট'
        : 'আপনার জমার রিকোয়েস্টে ' + count + 'টি নতুন আপডেট আছে';
      var b = doc.createElement('div'); b.className = 'sp-pay-banner';
      b.innerHTML = '<a href="/pay"><span>⏳ ' + msg + '</span><span>দেখুন →</span></a>';
      main.insertBefore(b, main.firstChild);
    }
  }
  function setupUserChip() {
    var info = meta('sp-user'); if (!info || IS_REPORT) return;
    var nav = doc.querySelector('header nav'); if (!nav || nav.querySelector('.sp-user')) return;
    var p = info.split('|'), kind = p[0], id = p[1], name = p[2] || '', photo = p[3] || '', badge = p[4] || '';
    var el = doc.createElement(kind === 'viewer' ? 'span' : 'a');
    el.className = 'sp-user sp-user-' + kind;
    if (kind === 'admin') el.href = '/admin'; else if (kind !== 'viewer') el.href = '/member/' + id;
    el.title = name + (id && id !== '0' ? ' — সদস্য নং ' + (('0' + id).slice(-2)) : '') + ' — ' + badge;
    var av = doc.createElement('span'); av.className = 'sp-user-av';
    var initial = kind === 'admin' ? '🛡️' : kind === 'viewer' ? '👥' : (name.trim().charAt(0) || '?');
    if (photo) {
      var img = doc.createElement('img'); img.alt = ''; img.src = photo; img.referrerPolicy = 'no-referrer';
      img.onerror = function () { img.remove(); av.textContent = initial; };
      av.appendChild(img);
    } else { av.textContent = initial; }
    var tx = doc.createElement('span'); tx.className = 'sp-user-tx';
    var n = doc.createElement('b'); n.textContent = name;
    var s = doc.createElement('small');
    s.textContent = (kind === 'admin' || kind === 'viewer') ? badge : ('সদস্য নং ' + ('0' + id).slice(-2) + (kind === 'treasurer' ? ' · কোষাধ্যক্ষ' : ''));
    tx.appendChild(n); tx.appendChild(s);
    el.appendChild(av); el.appendChild(tx);
    nav.appendChild(el);
  }
  function setupDataConfirm() {
    doc.addEventListener('submit', function (e) {
      var form = e.target;
      if (!form || form.tagName !== 'FORM' || !form.hasAttribute('data-sp-confirm')) return;
      if (form.dataset.spPayOk === '1') { delete form.dataset.spPayOk; return; }
      if (!form.checkValidity()) return; // let the browser show its own messages first
      e.preventDefault(); e.stopImmediatePropagation();
      var submitter = e.submitter;
      dialog({ level: 'warn', title: 'নিশ্চিত করুন', html: '', okText: 'হ্যাঁ, চালিয়ে যান',
        onOk: function () {
          form.dataset.spPayOk = '1';
          if (form.requestSubmit) { try { form.requestSubmit(submitter || undefined); return; } catch (err) { /* fall through */ } }
          delete form.dataset.spPayOk; form.submit();
        } }).box.querySelector('.sp-dialog-body').textContent = form.getAttribute('data-sp-confirm');
    }, true);
  }

  /* ------------------------------------------------------------------ */
  function init() {
    IS_REPORT = !!doc.querySelector('.print-report');
    if (!IS_REPORT) buildPanel();
    formatAll(doc.body);
    observeChanges();
    responsiveTables();
    setupLogout();
    setupIdle();
    setupAdminConfirm();
    setupDataConfirm();
    setupPayNav();
    setupUserChip();
    // animate progress bars when they appear
    requestAnimationFrame(function () { doc.body.classList.add('sp-ready'); });
  }
  if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', init); else init();

  // tiny public hook for other scripts (charts)
  window.SP = { digits: getDigits, toBn: toBnDigits, group: indianGroup, dialog: dialog };
})();
