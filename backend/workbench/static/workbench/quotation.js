/* Same-page quotation flow. All amounts come from the existing Decimal service. */
(() => {
  const root = document.querySelector('.quotation');
  const searchForm = document.querySelector('#quote-search-form');
  const allSearchForm = document.querySelector('#quote-all-search-form');
  if (!root || !searchForm) return;
  const feedback = document.querySelector('#quote-operation-feedback');
  const searchFeedback = document.querySelector('#quote-search-feedback');
  const endpoint = window.location.pathname;
  let version = document.querySelector('#quote-lines-form input[name=version]').value;
  let dirty = false, epoch = 0, timer, writes = 0, locked = false;
  let chain = Promise.resolve(), searchController;
  function announce(message, error = false) {
    feedback.textContent = message;
    feedback.className = 'notice ' + (error ? 'warning' : 'success');
    feedback.setAttribute('role', error ? 'alert' : 'status');
  }
  function enqueue(job) {
    const run = chain.then(job);
    chain = run.catch(() => {});
    return run;
  }
  function lock(value) {
    locked = value;
    root.setAttribute('aria-busy', String(value));
    document.querySelectorAll('#quote-lines-form input:not([type=hidden]), #quote-lines-form select, #quote-lines-form button, .quote-reference-form button').forEach(el => el.disabled = value);
  }
  function setVersion(value) {
    version = String(value);
    document.querySelector('#quote-version').textContent = version;
    document.querySelectorAll('.quotation input[name=version]').forEach(el => el.value = version);
  }
  function focusLine(id) {
    const row = document.getElementById('quote-line-' + id);
    if (!row) return;
    row.scrollIntoView({block: 'center', behavior: 'smooth'});
    row.classList.add('quote-located');
    row.querySelector('.quote-quantity').focus({preventScroll: true});
    setTimeout(() => row.classList.remove('quote-located'), 2200);
  }
  async function post(data) {
    data.set('version', version);
    writes++;
    try {
      const response = await fetch(endpoint, {method: 'POST', body: data, credentials: 'same-origin', headers: {'X-Requested-With': 'XMLHttpRequest'}});
      let result;
      try { result = await response.json(); }
      catch (_) { throw new Error('未收到保存结果，输入仍保留。请重新打开核对是否已保存；不要连续重复操作。'); }
      if (!response.ok || !result.ok) throw new Error(result.message || '本次未保存，请重新打开报价核对。');
      setVersion(result.version);
      return result;
    } catch (error) {
      if (error instanceof TypeError) throw new Error('连接中断，尚未取得保存结果，输入仍保留。请恢复连接后重新打开核对。');
      throw error;
    } finally { writes--; }
  }
  function applyAmounts(result) {
    document.querySelector('#quote-totals').innerHTML = result.totals_html;
    Object.entries(result.amounts).forEach(([id, amount]) => {
      const cell = document.querySelector(`[data-line-amount="${id}"]`);
      if (cell) cell.textContent = amount === null ? '待填写工程量' : amount;
    });
    document.querySelector('#quote-totals').classList.remove('quote-calculation-pending');
  }
  async function saveDirty() {
    clearTimeout(timer);
    while (dirty) {
      const submittedEpoch = epoch;
      const data = new FormData(document.querySelector('#quote-lines-form'));
      data.set('action', 'save');
      announce('正在保存工程量并计算，金额与汇总尚未更新…');
      const result = await post(data);
      if (submittedEpoch === epoch) {
        dirty = false;
        applyAmounts(result);
        announce(result.message);
      }
    }
  }
  function failure(error) {
    announce(error.message || '保存失败，输入仍保留，请重试或重新打开核对。', true);
  }
  function changed(event) {
    if (locked || !event.target.matches('#quote-lines-form .quote-quantity, #quote-lines-form select')) return;
    dirty = true; epoch++;
    const row = event.target.closest('[data-line-id]');
    if (row) row.querySelector('[data-line-amount]').textContent = '待计算 / 未保存';
    document.querySelector('#quote-totals').classList.add('quote-calculation-pending');
    announce('工程量或专业已修改，正在等待自动保存；汇总暂为上次保存结果。');
    clearTimeout(timer);
    timer = setTimeout(() => enqueue(saveDirty).catch(failure), 450);
  }
  root.addEventListener('input', changed);
  root.addEventListener('change', event => { if (event.target.tagName === 'SELECT') changed(event); });
  async function mutate(action, revision, candidate) {
    await saveDirty();
    if (action === 'reference' && candidate) {
      const existing = Array.from(document.querySelectorAll('[data-line-id]')).find(row => row.dataset.candidate === candidate);
      if (existing) {
        announce('该历史子目已经加入当前报价单，已定位已有行。');
        focusLine(existing.dataset.lineId);
        return;
      }
    }
    lock(true);
    try {
      announce(action === 'reference' ? '正在引用历史子目并保存来源…' : '正在移除子目并更新汇总…');
      const data = new FormData();
      data.set('csrfmiddlewaretoken', document.querySelector('#quote-lines-form input[name=csrfmiddlewaretoken]').value);
      data.set('action', action);
      if (action.startsWith('remove:')) data.set('confirm_remove', 'yes');
      if (revision) data.set('revision_id', revision);
      const result = await post(data);
      if (result.lines_html) document.querySelector('#quote-lines').innerHTML = result.lines_html;
      setVersion(result.version);
      applyAmounts(result);
      announce(result.message);
      lock(false);
      if (result.focus_id) focusLine(result.focus_id);
    } finally { lock(false); }
  }
  root.addEventListener('submit', event => {
    const form = event.target;
    if (form.matches('.quote-reference-form')) {
      event.preventDefault();
      if (locked) return;
      const revision = form.querySelector('[name=revision_id]').value;
      enqueue(() => mutate('reference', revision, form.closest('.quote-search-row').dataset.candidate)).catch(failure);
    } else if (form.id === 'quote-lines-form') {
      event.preventDefault();
      if (locked) return;
      dirty = true;
      enqueue(saveDirty).catch(failure);
    }
  });
  // Enter saves the quantity and moves down the bill; it never reaches a row action.
  root.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || !event.target.matches('#quote-lines-form .quote-quantity')) return;
    event.preventDefault();
    if (locked || event.isComposing) return;
    enqueue(saveDirty).catch(failure);
    const inputs = Array.from(document.querySelectorAll('#quote-lines-form .quote-quantity'));
    const next = inputs[inputs.indexOf(event.target) + 1];
    if (next) { next.focus(); next.select(); }
  });
  function askRemoval(button, asking) {
    const actions = button.closest('.row-actions');
    const ask = actions.querySelector('.quote-delete');
    const confirmation = actions.querySelector('.quote-delete-confirm');
    ask.hidden = asking;
    confirmation.hidden = !asking;
    (asking ? confirmation.querySelector('.quote-delete-no') : ask).focus();
  }
  root.addEventListener('dblclick', event => {
    if (locked || event.target.closest('a,button,summary,details,input,select')) return;
    const row = event.target.closest('.quote-search-row');
    if (row) { event.preventDefault(); enqueue(() => mutate('reference', row.dataset.reference, row.dataset.candidate)).catch(failure); }
  });
  root.addEventListener('click', event => {
    const page = event.target.closest('.quote-search-page');
    if (page) {
      event.preventDefault();
      loadSearch(new URL(page.href).searchParams);
      return;
    }
    if (event.target.matches('.quote-delete')) { if (!locked) askRemoval(event.target, true); return; }
    if (event.target.matches('.quote-delete-no')) { askRemoval(event.target, false); return; }
    if (event.target.matches('.quote-delete-yes')) {
      if (!locked) enqueue(() => mutate('remove:' + event.target.dataset.line)).catch(failure);
      return;
    }
    const link = event.target.closest('a[href*="replace="]');
    if (!link) return;
    event.preventDefault();
    if (!locked) enqueue(async () => { await saveDirty(); window.location.assign(link.href); }).catch(failure);
  });
  async function loadSearch(query) {
    if (searchController) searchController.abort();
    searchController = new AbortController();
    const controller = searchController;
    query.set('fragment', 'search');
    searchFeedback.textContent = '正在搜索已人工确认历史子目…';
    try {
      const response = await fetch(endpoint + '?' + query, {signal: controller.signal, credentials: 'same-origin'});
      if (!response.ok || response.redirected) throw new Error('搜索未完成，请检查登录状态后重试；不会使用待核价格。');
      const html = await response.text();
      if (controller !== searchController) return;
      document.querySelector('#quote-search-results').innerHTML = html;
      setVersion(version);
      if (locked) lock(true);
      searchFeedback.textContent = '搜索完成。双击所需子目或点击“引用”，已添加的子目会定位已有行。';
    } catch (error) {
      if (error.name !== 'AbortError') searchFeedback.textContent = error instanceof TypeError ? '连接中断，搜索未完成，请恢复连接后重试。' : error.message;
    }
  }
  // The main search uses the full Excel index inside this quotation page.
  // Save pending quantity edits before rendering inline choices.
  if (allSearchForm) allSearchForm.addEventListener('submit', event => {
    event.preventDefault();
    if (locked) return;
    enqueue(async () => {
      await saveDirty();
      const destination = new URL(allSearchForm.action, window.location.href);
      destination.search = new URLSearchParams(new FormData(allSearchForm)).toString();
      destination.hash = 'quote-excel-results';
      window.location.assign(destination.toString());
    }).catch(failure);
  });
  searchForm.addEventListener('submit', event => {
    event.preventDefault();
    loadSearch(new URLSearchParams(new FormData(searchForm)));
  });
  window.addEventListener('beforeunload', event => {
    if (dirty || writes) { event.preventDefault(); event.returnValue = ''; }
  });
  const focus = new URLSearchParams(window.location.search).get('focus');
  if (focus) focusLine(focus);
})();
