/* Presentation only. Eligibility, shared evidence and saves are rechecked by the server. */
'use strict';
const fileForm = document.querySelector('#file-review-form');
function fileSubmitFeedback(form,errors,message) {
  const hint=form.querySelector('.submission-feedback');hint.hidden=false;
  hint.classList.toggle('failed',errors.length>0);
  hint.textContent=errors.length ? '本次未提交：'+errors.map(e=>e.text).join('；')+'。' : message;
  if(errors[0]?.control){
    const control=errors[0].control;let parent=control.parentElement;
    while(parent){if(parent.tagName==='DETAILS')parent.open=true;parent=parent.parentElement;}
    control.focus({preventScroll:true});control.scrollIntoView({block:'center',behavior:'smooth'});
  }
}
if (fileForm) {
  fileForm.noValidate=true;
  let diagnostics = JSON.parse(document.querySelector('#file-diagnostics').textContent);
  const method = document.querySelector('#amount-method');
  const rows = [...document.querySelectorAll('[data-candidate]')];
  const labels = {HUMAN_CONFIRMED:'已人工确认',NEEDS_REVIEW:'已人工处理 · 资料待补',AWAITING_HUMAN_REVIEW:'待本人核对',EXCLUDED:'已排除'};
  function update() {
    let normal = 0, exceptions = 0, selected = 0, confirmed = 0, gapsReviewed=0;
    const list = document.querySelector('#exceptions-list'); list.replaceChildren();
    const gapList=document.querySelector('#reviewed-gaps-list');gapList.replaceChildren();
    rows.forEach(row => {
      const d = diagnostics.find(d => d.id === row.dataset.candidate);
      row.dataset.status = d.status;
      const done = ['HUMAN_CONFIRMED','EXCLUDED'].includes(d.status) || d.gap_reviewed;
      const issues = d[method.value]; const box = row.querySelector('[name="candidate_ids"]');
      box.disabled = !['AWAITING_HUMAN_REVIEW','NEEDS_REVIEW'].includes(d.status) || issues.length > 0;
      if (box.disabled) box.checked = d.status === 'HUMAN_CONFIRMED' || d.gap_reviewed;
      box.setAttribute('aria-label',d.gap_reviewed ? '第'+row.children[1].textContent+'行已核对原表缺项，不参与价格确认' : '选择第'+row.children[1].textContent+'行');
      normal += Number(!box.disabled); selected += Number(box.checked && !box.disabled);
      confirmed += Number(d.status === 'HUMAN_CONFIRMED');
      gapsReviewed += Number(Boolean(d.gap_reviewed));
      row.classList.toggle('file-row-exception', issues.length > 0 && !done);
      row.classList.toggle('file-row-reviewed-gap',Boolean(d.gap_reviewed));
      const status = row.querySelector('.file-status');status.textContent = d.gap_reviewed ? '人工核对已完成 · 原表缺项' : labels[d.status] || d.status;status.title = d.status;
      row.querySelector('.exception-open').hidden = done || !issues.length;
      const details = row.querySelector('.row-issues');
      details.querySelector('summary').textContent = d.gap_reviewed ? '已保存，无需重复核对；不作价格参考' : done ? (d.status === 'HUMAN_CONFIRMED' ? '价格已确认，无需重复保存' : '已排除') : issues.length ? issues.length + '项待处理 · ' + issues[0] + ' ▾' : '无行级阻塞项';
      const ul = details.querySelector('ul'); ul.replaceChildren();
      (issues.length ? issues : [done ? '保存的判断与原始诊断可在完整核对 / 历史查看。' : '未识别到行级异常；仍须本人核对原表。']).forEach(text => {
        const li = document.createElement('li'); li.textContent = text; ul.append(li);
      });
      if(d.gap_reviewed){
        const note=document.createElement('li');note.textContent='原资料缺项已人工记录；下列诊断为数据局限，不再作为操作任务。';ul.prepend(note);
        const li=document.createElement('li'),a=document.createElement('a');
        li.append(document.createTextNode('第'+row.children[1].textContent+'行 · 已核对原表缺项，不作价格参考。'));
        a.href=row.querySelector('a[href*="/human-review/"]').href;a.textContent='查看保存记录';li.append(a);gapList.append(li);
      }
      if (issues.length && !done) {
        exceptions++;
        const li = document.createElement('li'); const button = document.createElement('button');
        button.type = 'submit';button.name = 'action';button.value = 'exception:' + d.id;
        button.formTarget = '_blank';button.formNoValidate = true;button.className = 'text-button';
        button.textContent = '第' + row.children[1].textContent + '行 · 核对异常 ↗';
        li.append(button, document.createTextNode('：' + issues.join('；'))); list.append(li);
      }
    });
    document.querySelector('#normal-count').textContent = normal;
    document.querySelector('#selected-count').textContent = selected;
    document.querySelector('#exception-count').textContent = exceptions;
    document.querySelector('#confirmed-count').textContent = confirmed;
    document.querySelector('#gap-reviewed-count').textContent=gapsReviewed;
    document.querySelector('#reviewed-gaps').hidden=!gapsReviewed;
    document.querySelectorAll('[data-selected-count]').forEach(node=>{node.textContent=selected;});
    document.querySelector('#exception-heading').textContent = exceptions ? exceptions+'条待处理' : '无待处理异常';
  }
  let refreshing = false;
  async function refresh() {
    if (refreshing) return;refreshing = true;
    const hint = document.querySelector('#refresh-status');
    try {
      const response = await fetch(fileForm.dataset.stateUrl,{cache:'no-store'});
      if (!response.ok) throw new Error('无法读取最新状态');
      const data = await response.json();
      if (!data.rows || data.rows.length !== rows.length) throw new Error('清单已变化');
      data.rows.forEach(d => {
        const row = rows.find(row => row.dataset.candidate === d.id);
        if (!row) throw new Error('清单已变化');
        const prior = diagnostics.find(p => p.id === d.id);
        if (JSON.stringify(d.values) !== JSON.stringify(prior.values)) {
          row.querySelectorAll('[data-price-value]').forEach(span => {span.textContent = d.values[span.dataset.priceValue] ?? '原表未提供';});
          row.querySelectorAll('[data-edit-field]').forEach(input => {
            const wasClean = input.value === input.dataset.original;
            input.dataset.original = d.values[input.dataset.editField] ?? '';
            if (wasClean) input.value = input.dataset.original;
          });
        }
      });
      diagnostics = data.rows;fileForm.elements.context_token.value = data.context_token;update();
      hint.textContent = '已刷新保存状态；已确认价格和已核对原表缺项均无需重复保存。';
    } catch (_) {hint.textContent = '刷新失败，请重新打开文件页；当前显示可能尚未更新。';}
    finally {refreshing = false;}
  }
  window.addEventListener('focus',refresh);
  document.addEventListener('visibilitychange',() => {if (!document.hidden) refresh();});
  method.addEventListener('change', update);
  const clearFeedback=()=>{if(!submitting)fileForm.querySelector('.submission-feedback').hidden=true;};
  fileForm.addEventListener('input',clearFeedback);
  fileForm.addEventListener('change',clearFeedback);
  fileForm.addEventListener('change', event => {if (event.target.name === 'candidate_ids') update();});
  document.querySelector('#select-normal').addEventListener('click', () => {
    rows.forEach(row => {const box = row.querySelector('[name="candidate_ids"]'); if (!box.disabled) box.checked = true;}); update();clearFeedback();
  });
  document.querySelector('#clear-selection').addEventListener('click', () => {
    rows.forEach(row => {const box=row.querySelector('[name="candidate_ids"]');if (!box.disabled) box.checked = false;}); update();clearFeedback();
  });
  let submitting=false;
  fileForm.addEventListener('submit', event => {
    if(submitting){event.preventDefault();return;}
    // Explicit submitter avoids ambiguity with the legacy hidden action field.
    const exception=event.submitter?.value?.startsWith('exception:');
    fileForm.querySelector('input[name="action"]').value = exception ? event.submitter.value : 'preview';
    const errors=[];
    if(!exception && !rows.some(r=>{const b=r.querySelector('[name="candidate_ids"]');return b.checked && !b.disabled;}))errors.push({text:'请先选择至少一条可确认的价格；灰色已处理勾选不属于本次选择',control:document.querySelector('#select-normal')});
    for(const [key,label] of [['project_contract','项目 / 合同归属'],['stage','价格阶段']]){
      if(fileForm.querySelector('[data-linked-background="'+key+'"]'))continue;
      for(const [suffix,predicate,description] of [['_state',v=>v==='confirmed','请选择已核对'],['_value',v=>Boolean(v.trim()),'请填写明确值'],['_proof',v=>Boolean(v),'请选择共同原始依据'],['_reason',v=>Boolean(v.trim()),'请填写依据说明']]){
        const control=fileForm.elements[key+suffix];if(!predicate(control.value))errors.push({text:label+'：'+description,control});
      }
    }
    if(!fileForm.elements.background_checked.checked)errors.push({text:'请勾选本人已核对文件背景的声明',control:fileForm.elements.background_checked});
    if(!exception && !fileForm.elements.reason.value.trim())errors.push({text:'请填写本次文件核对结论',control:fileForm.elements.reason});
    if(errors.length){event.preventDefault();fileSubmitFeedback(fileForm,errors);return;}
    const edits = {};
    rows.forEach(row => {
      const box = row.querySelector('[name="candidate_ids"]');if (!box.checked || box.disabled) return;
      const values = {};
      row.querySelectorAll('[data-edit-field]').forEach(input => {
        if (input.value !== input.dataset.original) values[input.dataset.editField] = input.value;
      });
      if (Object.keys(values).length) edits[row.dataset.candidate] = {values, reason:row.querySelector('[data-edit-reason]').value};
    });
    document.querySelector('#edits-json').value = JSON.stringify(edits);
    if(!exception){submitting=true;fileSubmitFeedback(fileForm,[],'正在生成保存前预览，此步骤不会保存价格。');}
  });
  window.addEventListener('pageshow',()=>{submitting=false;});
  update();
}

const commitForm=document.querySelector('#file-commit-form');
if(commitForm){
  commitForm.noValidate=true;let submitting=false;
  commitForm.addEventListener('submit',event=>{
    if(submitting){event.preventDefault();return;}
    if(!commitForm.elements.human_checked.checked){event.preventDefault();fileSubmitFeedback(commitForm,[{text:'请勾选本人已核对预览子目的最终声明',control:commitForm.elements.human_checked}]);return;}
    submitting=true;fileSubmitFeedback(commitForm,[],'正在保存预览中的价格子目，请等待实际保存结果。');
  });
  window.addEventListener('pageshow',()=>{submitting=false;});
}
