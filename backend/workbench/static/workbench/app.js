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
