/* সম্মিলিত প্রয়াস — payment request form helpers (v7.2) */
(function () {
  'use strict';
  var form = document.getElementById('pay-form');
  if (!form) return;
  var amount = document.getElementById('amount');
  var warn = document.getElementById('amount-warn');
  var totalEl = document.getElementById('pay-total');
  var dirty = !!(amount && amount.value);
  if (amount) amount.addEventListener('input', function () { dirty = true; update(); });

  function fmt(n) { return Number(n).toLocaleString('en-IN'); }
  function expected() {
    var t = 0;
    form.querySelectorAll('#pay-picker input[type=checkbox]:checked').forEach(function (c) { t += parseFloat(c.dataset.amt) || 0; });
    form.querySelectorAll('#pay-picker input[data-other]').forEach(function (i) { t += parseFloat(i.value) || 0; });
    return t;
  }
  function update() {
    var exp = expected();
    if (totalEl) {
      var n = form.querySelectorAll('#pay-picker input[type=checkbox]:checked').length;
      totalEl.textContent = exp > 0 ? ('নির্বাচিত ' + n + 'টি মাস/ডাউন পেমেন্ট ও খাত অনুযায়ী মোট: ' + fmt(exp) + ' ৳') : '';
    }
    if (amount && !dirty && exp > 0) amount.value = exp;
    if (amount && warn) {
      var v = parseFloat(amount.value) || 0;
      if (exp > 0 && v > 0 && Math.abs(v - exp) > 0.5) {
        warn.hidden = false;
        warn.textContent = '⚠️ নির্বাচিত মাস/খাত অনুযায়ী মোট ' + fmt(exp) + ' ৳ হওয়ার কথা — টাকা মিলিয়ে দেখুন।';
      } else { warn.hidden = true; }
    }
  }
  form.addEventListener('change', update);
  form.addEventListener('input', function (e) { if (e.target.hasAttribute && e.target.hasAttribute('data-other')) update(); });

  // method-specific fields
  var method = document.getElementById('method');
  if (method) {
    var trx = document.getElementById('trx_id'), acc = document.getElementById('account_no'), toAcc = document.getElementById('to_account'), slip = document.getElementById('slip');
    var trxReq = document.getElementById('trx-req');
    var syncMethod = function () {
      var m = method.value, cash = m === 'cash', mobile = (m === 'bkash' || m === 'nagad' || m === 'rocket');
      form.querySelectorAll('[data-nocash]').forEach(function (el) { el.hidden = cash; });
      if (trx) trx.required = mobile && !cash;
      if (trxReq) trxReq.hidden = !mobile;
      if (acc) acc.required = !cash && !!m;
      if (toAcc) toAcc.required = !cash && !!m;
      if (slip) slip.required = !cash && !!m;
    };
    method.addEventListener('change', syncMethod); syncMethod();
  }
  update();
})();
