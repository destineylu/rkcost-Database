/* Shared shell behaviour: mobile navigation and table row links. */
(function(){
  var toggle=document.querySelector('.menu-toggle');
  if(toggle){toggle.addEventListener('click',function(){
    var open=document.body.classList.toggle('nav-open');
    toggle.setAttribute('aria-expanded',open?'true':'false');
  });}
  document.addEventListener('keydown',function(e){
    if(e.key==='Escape'&&document.body.classList.contains('nav-open')){
      document.body.classList.remove('nav-open');if(toggle)toggle.setAttribute('aria-expanded','false');
    }
  });
  document.addEventListener('click',function(e){
    if(document.body.classList.contains('nav-open')&&!e.target.closest('.sidebar,.menu-toggle')){
      document.body.classList.remove('nav-open');if(toggle)toggle.setAttribute('aria-expanded','false');
    }
  });
  // Rows marked data-href open their primary link, without hijacking inner controls.
  document.addEventListener('click',function(e){
    var row=e.target.closest('tr[data-href]');
    if(!row||e.target.closest('a,button,input,select,textarea,label,summary'))return;
    window.location.href=row.getAttribute('data-href');
  });
  // Example chips fill a target field; search links carry the field text as q.
  document.addEventListener('click',function(e){
    var chip=e.target.closest('[data-fill]');
    if(chip){var field=document.getElementById(chip.getAttribute('data-fill'));
      if(field){field.value=chip.getAttribute('data-text')||chip.textContent;field.focus();}return;}
    var link=e.target.closest('a[data-search-from]');
    if(link){var source=document.getElementById(link.getAttribute('data-search-from'));
      var text=source?source.value.trim():'';
      var hint=document.getElementById(link.getAttribute('data-search-hint')||'');
      if(text.length>16||/[，。；,;]/.test(text)){
        // Long descriptions belong to the analysis; the price library matches keywords.
        e.preventDefault();
        if(hint){hint.hidden=false;}
        if(source){source.focus();}
        return;
      }
      if(text){e.preventDefault();
        window.location.href=link.getAttribute('href')+'?q='+encodeURIComponent(text.slice(0,200));}}
  });
})();
/* Long-running forms (AI questions) say they are working and cannot be sent twice. */
(function(){
  document.addEventListener('submit',function(e){
    var form=e.target.closest('form[data-busy]');if(!form)return;
    if(form.getAttribute('data-sent')){e.preventDefault();return;}
    form.setAttribute('data-sent','1');
    var button=form.querySelector('button:not([type=button])');
    if(button){button.disabled=true;button.textContent='处理中…';}
    var note=document.createElement('p');note.className='small muted busy-note';note.setAttribute('role','status');
    note.textContent=form.getAttribute('data-busy');form.appendChild(note);
  });
})();
/* AI 助手: a running question shows its progress and the answer as it is written, then the page reloads. */
(function(){
  var box=document.querySelector('.assistant-live[data-status-url]');if(!box)return;
  var url=box.getAttribute('data-status-url'),list=box.querySelector('.live-events'),partial=box.querySelector('.live-partial'),
      elapsed=box.querySelector('.live-elapsed'),state=box.querySelector('.live-state'),failures=0;
  function render(data){
    elapsed.textContent=Math.round(data.elapsed);
    list.textContent='';
    data.events.forEach(function(e){var li=document.createElement('li');li.textContent=e.text+'  ';
      var t=document.createElement('span');t.className='muted';t.textContent=e.t+' 秒';li.appendChild(t);list.appendChild(li);});
    partial.textContent=data.partial||'';
    if(data.status==='cancelling')state.textContent='正在取消…';
  }
  function poll(){
    fetch(url,{credentials:'same-origin',headers:{'Accept':'application/json'}}).then(function(r){return r.json();}).then(function(data){
      failures=0;render(data);
      if(data.status==='running'||data.status==='cancelling'){setTimeout(poll,1200);}
      else if(data.status==='failed'&&data.error){showError(data.error);}
      else{window.location.reload();}
    }).catch(function(){failures+=1;state.textContent='连接中断，正在重试…';setTimeout(poll,Math.min(10000,1500*failures));});
  }
  // A failed question says why in a dialog; closing it shows the page with the retry button.
  function showError(text){
    var d=document.createElement('dialog');d.className='error-dialog';
    var h=document.createElement('h2');h.textContent='大模型调用失败';d.appendChild(h);
    var p=document.createElement('p');p.textContent=text;d.appendChild(p);
    var n=document.createElement('p');n.className='small muted';n.textContent='已自动尝试备用模型。可点“重试”；如反复失败，请管理员在 系统设置 → 大模型 中检查连接。';d.appendChild(n);
    var b=document.createElement('button');b.className='button primary';b.textContent='知道了';b.addEventListener('click',function(){d.close();});d.appendChild(b);
    d.addEventListener('close',function(){window.location.reload();});
    document.body.appendChild(d);
    if(typeof d.showModal==='function'){d.showModal();}else{d.setAttribute('open','');}
  }
  box.scrollIntoView({block:'nearest'});poll();
})();
/* Error dialogs (model failures) open by themselves; showModal keeps focus inside until closed. */
(function(){
  document.querySelectorAll('dialog[data-autoshow]').forEach(function(d){
    if(typeof d.showModal==='function'){try{d.showModal();}catch(e){d.setAttribute('open','');}}else{d.setAttribute('open','');}
  });
})();

for(const area of document.querySelectorAll('.document-protected')){for(const event of ['copy','cut','contextmenu','dragstart']){area.addEventListener(event,e=>e.preventDefault());}}

/* Personnel editor: populate saved profile values when selecting a person.
   This prevents a blank form from accidentally clearing an existing name or email. */
(function(){
  var person=document.getElementById('permission-subject');
  if(!person)return;
  var display=document.getElementById('permission-display-name');
  var email=document.getElementById('permission-email');
  var active=document.getElementById('permission-active');
  function update(){
    var choice=person.options[person.selectedIndex];
    display.value=choice && choice.value ? (choice.getAttribute('data-display-name')||'') : '';
    email.value=choice && choice.value ? (choice.getAttribute('data-email')||'') : '';
    active.value=choice && choice.value ? (choice.getAttribute('data-active')||'yes') : 'yes';
  }
  person.addEventListener('change',update);
  update();
})();
