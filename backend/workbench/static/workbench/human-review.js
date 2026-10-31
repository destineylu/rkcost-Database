/* Feedback only. The existing save service remains authoritative. No automatic decisions. */
'use strict';
(() => {
  const dataNode = document.querySelector('#review-feedback-data');
  if (!dataNode) return;
  const data = JSON.parse(dataNode.textContent), form = document.querySelector('#human-review-form');
  const panel = document.querySelector('#review-blockers'), list = document.querySelector('#blocking-list');
  let edited = false, blockers = [];
  const gaps = data.fields.filter(f => f.empty_original);
  const read = (key, suffix, fallback='') => form.elements[key + '_' + suffix]?.value ?? fallback;
  const comparable = text => typeof text === 'string' ? text.replace(/\r\n?/g,'\n') : text;
  const numeric = new Set(['quantity_raw','unit_price_raw','amount_raw']);
  function fits(value) {
    if (value.length > 120 || !/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(value)) return false;
    const [integer, fraction=''] = value.replace(/^[+-]/,'').split('.');
    return fraction.length <= 10 && integer.replace(/^0+/,'').length <= 18;
  }
  function why(f) {
    const state = read(f.key,'state',f.state), value = read(f.key,'value',f.value ?? '');
    if (state !== 'confirmed') return f.empty_original ? '原资料未提供可核对值，保持未知；可保存为需进一步核实' : state === 'unknown' ? '仍为未知，不能确认价格事实' : '尚未完成判断';
    if (!value.trim()) return '缺少可核对的明确值';
    if (!f.choices.some(p => p.id === read(f.key,'proof',f.evidence_id))) return '缺少本字段的原文确认依据';
    if (comparable(value) !== comparable(f.before.value) && !read(f.key,'reason',f.reason).trim()) return '已修改原值，尚未填写更正理由';
    if (numeric.has(f.key) && !fits(value)) return '数值格式或精度无法保存，请核对原值';
    return '';
  }
  function update() {
    blockers = data.fields.filter(f => !f.empty_original).map(f => ({...f, problem:why(f)})).filter(f => f.problem);
    list.replaceChildren();
    data.fields.forEach(f => {
      const row = document.querySelector('#field-' + f.key), problem = blockers.find(b => b.key === f.key)?.problem;
      if (!row) return;
      row.classList.toggle('has-blocker',Boolean(problem));
      row.querySelectorAll('.review-tag.conflict,.review-conflict-note,.review-unknown-note').forEach(node => {node.hidden = !problem;});
      if (!problem) row.classList.remove('has-conflict');
      const hint = row.querySelector('.field-blocker');
      if (hint) {hint.hidden = !problem; hint.textContent = problem ? '⚠ 待处理：' + problem : '';}
    });
    blockers.forEach(f => {
      const li = document.createElement('li'), link = document.createElement('a');
      li.append(document.createTextNode(f.label + '：' + f.problem + ' '));
      link.href = '#field-' + f.key; link.textContent = '去处理'; li.append(link); list.append(li);
    });
    panel.classList.toggle('has-blockers',blockers.length > 0);
    const persisted = {HUMAN_CONFIRMED:'已人工确认价格',NEEDS_REVIEW:data.gap_reviewed ? '人工核对已完成，原表缺项' : '尚有资料待核',EXCLUDED:'已排除'};
    const saved = !edited && !data.failed && data.saved === true;
    document.querySelector('#blocking-status').textContent = saved ? '已保存 · ' + (persisted[data.status] || '核对结果') : blockers.length ? '还有 ' + blockers.length + ' 项待处理' : gaps.length ? '可保存核对结果，保留原资料缺项' : '可以确认';
    const excluded = form.elements.disposition.value === 'exclude';
    document.querySelector('#blocking-heading').textContent = saved ? '本次核对记录已保存，可以继续下一条，无需重复填写结论或声明。' : excluded ? '本次选择排除，不形成已确认历史价格；原资料缺项继续保留。' : blockers.length ? '以下 ' + blockers.length + ' 项尚未完成核对；如资料不足，可保留待核并保存为需进一步核实。' : gaps.length ? '已有值的字段核对已完成。原资料缺项无需选择，不阻塞保存为需进一步核实。' : '核心条件已完成，可以保存为人工确认。';
    const gapList=document.querySelector('#source-limitations-list');gapList.replaceChildren();
    gaps.forEach(f => {const li=document.createElement('li');li.textContent=f.label+'：原资料未提供，保持未知；无需选择或补填。';gapList.append(li);});
    document.querySelector('#source-limitations').hidden = gaps.length === 0;
    document.querySelectorAll('.saved-continue').forEach(node => {node.hidden=!saved;});
    const missing = [];
    if (!form.elements.reason.value.trim()) missing.push('填写本次核对结论');
    if (form.elements.ordinary_checked && !form.elements.ordinary_checked.checked) missing.push('勾选普通字段对照声明');
    if (!form.elements.human_checked.checked) missing.push('勾选本人核对声明');
    const prerequisites = document.querySelector('#save-prerequisites'); prerequisites.replaceChildren();
    prerequisites.hidden = saved;
    prerequisites.append(document.createTextNode(missing.length ? '保存前还需：' + missing.join('、') + '。' : '保存声明和结论已填写；点击保存后才会产生新记录。'));
    if (missing.length) {const a=document.createElement('a');a.href='#review-conclusion';a.textContent='去填写';prerequisites.append(a);}
  }
  function locate(id) {
    const target = document.getElementById(id); if (!target) return;
    let p=target.parentElement; while (p) {if (p.tagName==='DETAILS') p.open=true;p=p.parentElement;}
    const field=blockers.find(b => 'field-' + b.key===id);
    const focus = field && !field.empty_original ? target.querySelector(field.problem.includes('依据') ? '[name$="_proof"]' : field.problem.includes('理由') ? '[name$="_reason"]' : field.problem.includes('值') || field.problem.includes('数值') ? '[name$="_value"]' : '[name$="_state"]') : target;
    if (focus) {let parent=focus.parentElement;while(parent && parent!==target){if(parent.tagName==='DETAILS')parent.open=true;parent=parent.parentElement;}focus.focus({preventScroll:true});}
    target.scrollIntoView({block:'center',behavior:'smooth'});
  }
  panel.addEventListener('click', e => {const a=e.target.closest('a[href^="#"]');if(a){e.preventDefault();locate(a.hash.slice(1));}});
  const outcome=document.querySelector('#save-outcome');
  function showOutcome(text,failed=false) {outcome.hidden=false;outcome.textContent=text;outcome.classList.toggle('failed',failed);}
  function markEdited() {edited=true;outcome.hidden=true;update();}
  form.addEventListener('input',markEdited);
  form.addEventListener('change',markEdited);
  // Replace silent native constraint validation with visible business-language feedback.
  // With JavaScript unavailable, native required controls and the server still validate.
  form.noValidate=true;
  let submitting=false;
  form.addEventListener('submit',event => {
    if(submitting){event.preventDefault();return;}
    if(data.saved && !data.failed && !edited){
      event.preventDefault();
      if(event.submitter?.name==='save_next'){
        const next=document.querySelector('.saved-continue a');if(next){next.click();return;}
      }
      showOutcome('此条已经保存（修订 '+data.revision+'，操作者 '+data.actor+'），无需重复保存。可点击“已保存，继续下一条”。');return;
    }
    const errors=[];
    if(!form.elements.reason.value.trim())errors.push({text:'请填写本次核对结论',control:form.elements.reason});
    if(form.elements.ordinary_checked && !form.elements.ordinary_checked.checked)errors.push({text:'请勾选已对照普通字段的声明',control:form.elements.ordinary_checked});
    if(!form.elements.human_checked.checked)errors.push({text:'请勾选本人已核对资料的声明',control:form.elements.human_checked});
    data.fields.filter(f=>!f.empty_original && read(f.key,'state',f.state)==='confirmed').forEach(f=>{
      const problem=why(f);if(problem)errors.push({text:f.label+'：'+problem,key:f.key});
    });
    if(errors.length){
      event.preventDefault();update();
      showOutcome('本次未保存：'+errors.map(e=>e.text).join('；')+'。',true);
      const first=errors[0];
      if(first.control){first.control.focus({preventScroll:true});first.control.scrollIntoView({block:'center',behavior:'smooth'});}else locate('field-'+first.key);
      return;
    }
    showOutcome('正在提交核对结果，请等待保存结果。');submitting=true;
    form.querySelectorAll('button[type="submit"]').forEach(b=>{b.setAttribute('aria-disabled','true');});
  });
  window.addEventListener('pageshow',()=>{submitting=false;form.querySelectorAll('button[type="submit"]').forEach(b=>b.removeAttribute('aria-disabled'));});
  form.addEventListener('invalid', e => {update();const control=e.target;const details=control.closest('details');if(details)details.open=true;},true);
  update();
  if (data.failed) locate(blockers.length ? 'field-' + blockers[0].key : 'review-conclusion');
})();
