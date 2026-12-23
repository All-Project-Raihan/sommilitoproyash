/* সম্মিলিত প্রয়াস — enable/disable phone & browser notifications (Web Push, free) */
(function () {
  'use strict';
  var box = document.getElementById('push-box'); if (!box) return;
  var msg = box.querySelector('.push-msg'), on = box.querySelector('.push-on'), off = box.querySelector('.push-off'), test = box.querySelector('.push-test');
  function say(t) { msg.textContent = t; }
  function show(state) { on.hidden = state !== 'off'; off.hidden = state !== 'on'; test.hidden = state !== 'on'; }
  function b64(s) { var p = '='.repeat((4 - s.length % 4) % 4), r = atob((s + p).replace(/-/g, '+').replace(/_/g, '/')), o = new Uint8Array(r.length); for (var i = 0; i < r.length; i++) o[i] = r.charCodeAt(i); return o; }
  function post(url, body) { return fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }); }
  show('none');
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
    var ios = /iphone|ipad|ipod/i.test(navigator.userAgent);
    say(ios ? 'iPhone/iPad-এ নোটিফিকেশন পেতে আগে সাইটটি "Add to Home Screen" করে অ্যাপ হিসেবে খুলুন (iOS 16.4+)।' : 'এই ব্রাউজারে পুশ নোটিফিকেশন সমর্থিত নয়।');
    return;
  }
  var keyInfo = null, reg = null;
  fetch('/pay/push/key', { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (k) {
    keyInfo = k;
    if (!k.enabled) { say('সার্ভারে নোটিফিকেশন এখনো চালু করা হয়নি — অ্যাডমিন সেটিংস থেকে কী বসাতে হবে।'); return null; }
    return navigator.serviceWorker.ready;
  }).then(function (r) {
    if (!r) return; reg = r;
    return reg.pushManager.getSubscription().then(function (sub) {
      // Subscription made with an older/different VAPID key -> drop it and re-subscribe with the current key
      var want = b64(keyInfo.key);
      if (sub && sub.options && sub.options.applicationServerKey && Notification.permission === 'granted') {
        var have = new Uint8Array(sub.options.applicationServerKey), same = have.length === want.length;
        for (var i = 0; same && i < have.length; i++) if (have[i] !== want[i]) same = false;
        if (!same) {
          var oldEp = sub.endpoint;
          return sub.unsubscribe().then(function () { return post('/pay/push/unsubscribe', { endpoint: oldEp }); })
            .then(function () { return reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: want }); })
            .then(function (ns) { return post('/pay/push/subscribe', ns.toJSON()); })
            .then(function () { say('🔔 নোটিফিকেশন নতুন কী দিয়ে আবার চালু করা হয়েছে। এবার টেস্ট পাঠান।'); show('on'); });
        }
      }
      if (Notification.permission === 'denied') { say('ব্রাউজারে এই সাইটের নোটিফিকেশন বন্ধ (Blocked)। ব্রাউজারের সাইট সেটিংস থেকে Allow করুন।'); return; }
      say(sub ? '🔔 এই ডিভাইসে নোটিফিকেশন চালু আছে।' : 'নতুন রিকোয়েস্ট বা আপডেট হলে ফোনে জানতে নোটিফিকেশন চালু করুন।');
      show(sub ? 'on' : 'off');
      if (sub) { // make sure the server really has this device (idempotent)
        post('/pay/push/subscribe', sub.toJSON()).then(function (r) { return r.json().catch(function () { return {}; }); })
          .then(function (d) { if (d && d.ok === false) say('⚠️ ' + (d.error || 'সার্ভারে ডিভাইস সংরক্ষণ হয়নি।')); });
      }
    });
  }).catch(function () { say('নোটিফিকেশন অবস্থা জানা যায়নি।'); });

  on.addEventListener('click', function () {
    if (!keyInfo || !reg) return;
    Notification.requestPermission().then(function (p) {
      if (p !== 'granted') { say('অনুমতি দেওয়া হয়নি।'); return; }
      return reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64(keyInfo.key) }).then(function (sub) {
        return post('/pay/push/subscribe', sub.toJSON()).then(function (r) {
          return r.json().catch(function () { return {}; }).then(function (d) {
            if (!r.ok || d.ok === false) { say('⚠️ ' + (d.error || 'চালু করা যায়নি।')); return; }
            say('🔔 এই ডিভাইসে নোটিফিকেশন চালু হয়েছে।'); show('on');
          });
        });
      });
    }).catch(function () { say('চালু করা যায়নি। একটু পরে আবার চেষ্টা করুন।'); });
  });
  off.addEventListener('click', function () {
    reg.pushManager.getSubscription().then(function (sub) {
      if (!sub) return; var ep = sub.endpoint;
      return sub.unsubscribe().then(function () { return post('/pay/push/unsubscribe', { endpoint: ep }); });
    }).then(function () { say('নোটিফিকেশন বন্ধ করা হয়েছে।'); show('off'); });
  });
  test.addEventListener('click', function () {
    post('/pay/push/test').then(function (r) { return r.json(); }).then(function (d) {
      if (d.sent) { say('✅ টেস্ট নোটিফিকেশন পাঠানো হয়েছে (' + d.sent + 'টি ডিভাইসে)।'); return; }
      var why = (d.errors && d.errors.length) ? d.errors[0]
        : (d.devices === 0 ? 'সার্ভারে এই অ্যাকাউন্টের কোনো ডিভাইস সংরক্ষিত নেই — "বন্ধ করুন" চেপে আবার "চালু করুন" চাপুন।' : 'অজানা কারণে পাঠানো যায়নি।');
      say('❌ পাঠানো যায়নি: ' + why);
    });
  });
})();
