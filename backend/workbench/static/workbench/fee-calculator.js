/* 费用测算: live recalculation of the quote summary while rates are edited.
   Mirrors backend/quotation/services.pricing_summary exactly: decimal amounts as integer cents (BigInt), rates as
   exact decimals, every fee rounded half-up to the cent on its own. The server recalculates on save. */
(function () {
  'use strict';
  var dataNode = document.getElementById('fee-data');
  var form = document.getElementById('fee-form');
  if (!dataNode || !form) return;
  var data = JSON.parse(dataNode.textContent);
  var SCALE = 10000000000n;                 // rates kept to 10 decimal places, like the server's input check

  function field(name) { return form.querySelector('[data-fee="' + name + '"]'); }
  function text(input) { return input ? String(input.value || '').trim().replace(/,/g, '') : ''; }
  function valid(t) { return /^\d+(\.\d+)?$/.test(t); }
  function scaled(t, places) {             // "6.21" -> 621000... as BigInt scaled by 10^places (truncated beyond)
    var parts = t.split('.'); var frac = (parts[1] || '').slice(0, places);
    while (frac.length < places) frac += '0';
    return BigInt(parts[0]) * (10n ** BigInt(places)) + BigInt(frac || '0');
  }
  function cents(t) {                      // decimal text -> cents, half-up like Decimal.quantize(ROUND_HALF_UP)
    var thousandths = scaled(t, 3);
    return (thousandths + 5n) / 10n;
  }
  function rate(t) { return valid(t) ? scaled(t, 10) : null; }
  function share(baseCents, rateScaled) {  // round_half_up(base * rate / 100)
    var denominator = 100n * SCALE;
    var product = baseCents * rateScaled;
    return product >= 0n ? (2n * product + denominator) / (2n * denominator) : -((-2n * product + denominator) / (2n * denominator));
  }
  function money(c) {
    var negative = c < 0n; if (negative) c = -c;
    var whole = c / 100n, frac = (c % 100n).toString().padStart(2, '0');
    return (negative ? '-' : '') + whole.toString() + '.' + frac;
  }
  function pct(r) {
    var whole = r / SCALE, frac = (r % SCALE).toString().padStart(10, '0').replace(/0+$/, '');
    return whole.toString() + (frac ? '.' + frac : '');
  }
  function set(id, value) { var el = document.getElementById(id); if (el) el.textContent = value; }

  var reco = data.recommended, defaults = data.defaults, methods = data.methods;

  function compute() {
    var base = cents(data.base), feeBase = cents(data.fee_base), exempt = cents(data.tax_exempt);
    var amountT = text(field('amount')), safetyT = text(field('safety')), otherT = text(field('other'));
    var safetyAmountT = text(field('safetyamount')), legacyT = text(field('legacyrate'));
    var safety = null, safetyRate = null, measures, measuresRate = null, explicit = true, note;
    if (valid(amountT)) {
      measures = cents(amountT); note = '已设置固定金额';
    } else if (valid(safetyT) || valid(otherT) || valid(safetyAmountT)) {
      safetyRate = rate(safetyT) || 0n; var otherRate = rate(otherT) || 0n;
      safety = valid(safetyAmountT) ? cents(safetyAmountT) : share(feeBase, safetyRate);
      measures = safety + share(feeBase, otherRate);
      measuresRate = valid(safetyAmountT) ? null : safetyRate + otherRate;
      if (valid(safetyAmountT)) safetyRate = null;
      note = '按本报价参数';
    } else if (valid(legacyT)) {
      measuresRate = rate(legacyT); measures = share(feeBase, measuresRate); note = '按清单合计 ' + pct(measuresRate) + '%';
    } else if (reco) {
      explicit = false;
      safetyRate = reco.safety_rate === '' ? null : rate(reco.safety_rate);
      var recoOther = rate(reco.other_measures_rate);
      safety = safetyRate === null ? null : share(feeBase, safetyRate);
      measures = (safety || 0n) + share(feeBase, recoOther);
      measuresRate = (safetyRate || 0n) + recoOther;
      note = '按同类历史样本中位数推荐（历史样本推荐值，未经确认）';
    } else {
      explicit = false; measuresRate = rate(defaults.quote_measures_rate);
      measures = share(feeBase, measuresRate); note = '缺少可靠历史样本，暂按系统默认费率估算';
    }
    var otherItemsT = text(field('otheritems'));
    var otherItems = valid(otherItemsT) ? cents(otherItemsT) : 0n;
    var feesT = text(field('fees'));
    var feesRate = valid(feesT) ? rate(feesT) : rate(defaults.quote_fees_rate);
    var fees = share(feeBase, feesRate);
    var method = field('method').value, taxRate;
    if (method === 'included') taxRate = 0n;
    else if (method === 'custom') taxRate = rate(text(field('taxrate'))) || 0n;
    else if (method) taxRate = rate(methods[method]);
    else taxRate = rate(defaults.quote_vat_rate);
    var tax = method === 'included' ? 0n : share(base - exempt + measures + otherItems + fees, taxRate);
    var total = base + measures + otherItems + fees + tax;

    set('fv-measures', money(measures));
    set('fn-measures', measuresRate === null ? (valid(amountT) ? '固定金额' : '含核定金额') : pct(measuresRate) + '%');
    set('fv-safety', safety === null ? '—' : money(safety));
    set('fn-safety', valid(safetyAmountT) && !valid(amountT) ? '核定金额' : safetyRate === null ? '未单列' : pct(safetyRate) + '%');
    set('fv-other', money(measures - (safety || 0n)));
    set('fv-otheritems', money(otherItems));
    set('fv-fees', money(fees)); set('fn-fees', pct(feesRate) + '%');
    set('fv-tax', money(tax)); set('fn-tax', pct(taxRate) + '%');
    set('fv-total', money(total));
    var formal = explicit && method !== '' && data.complete;
    var state = document.getElementById('fee-state');
    if (state) {
      state.textContent = formal ? '参数已确认' : '估算';
      state.className = 'tag ' + (formal ? 'tag-ok' : 'tag-warn');
    }
    set('fee-note', note + '。修改即时重算；保存后写入报价汇总与 Excel。是否符合计价规定以“计价规定核对”记录为准。');
    var warn = document.getElementById('fee-safety-warn');
    if (warn) warn.hidden = !(valid(safetyT) && !valid(safetyAmountT) && data.safety_min !== '' && rate(safetyT) < rate(data.safety_min));
    var rateRow = document.getElementById('fee-tax-rate-row');
    if (rateRow) rateRow.hidden = method !== 'custom';
  }

  form.addEventListener('input', compute);
  form.addEventListener('change', compute);
  var adopt = document.getElementById('fee-adopt');
  if (adopt && reco) {
    adopt.addEventListener('click', function () {
      if (field('amount')) field('amount').value = '';
      if (field('safety')) field('safety').value = reco.safety_rate;
      if (field('other')) field('other').value = reco.other_measures_rate;
      compute();
    });
  }
  var category = document.getElementById('fee-category');
  var reload = document.getElementById('fee-reload');
  if (category && reload) {
    category.addEventListener('change', function () {
      reload.href = category.value ? '?category=' + encodeURIComponent(category.value) : '?';
    });
  }
  compute();
})();
