async function readRecord(id){
  const flowEl=$('recFlow'); const mdEl=$('recContent'); const tabs=$('recDetailTabs');
  if(tabs) tabs.style.display='flex';
  if(flowEl){ flowEl.style.display='block'; flowEl.innerHTML='Loading flow for '+esc(id)+'...'; }
  if(mdEl) mdEl.style.display='none';
  try{
    const d=await j('/api/records/detail/'+encodeURIComponent(id));
    const steps=d.steps||[];
    if(flowEl){
      flowEl.innerHTML='<div style="margin-bottom:8px;font-weight:600">Folio Flow: '+esc(id)+' ('+steps.length+' passes)</div>'
        +(steps.length?'<div class="chain-nodes" style="flex-direction:column;align-items:stretch">'
          +steps.map(s=>'<div class="chain-node" style="max-width:none">'
            +'<div class="cn-head"><span class="cn-idx">'+s.index+'</span><b>'+esc(s.panel)+'</b><span class="badge" style="margin-left:auto">'+esc(s.action)+'</span></div>'
            +(s.timestamp?'<div style="font-size:10px;color:var(--muted);margin-bottom:4px">'+esc(s.timestamp)+'</div>':'')
            +'<div class="cn-fn">'+esc(s.functioning)+'</div>'
            +(s.input?'<details class="cn-out"><summary style="cursor:pointer;color:var(--muted);font-size:10px">input</summary><pre>'+esc(s.input.slice(0,1200))+'</pre></details>':'')
            +(s.output?'<details class="cn-out"><summary style="cursor:pointer;color:var(--muted);font-size:10px">output</summary><pre>'+esc(s.output.slice(0,1200))+'</pre></details>':'')
            +'</div>').join('')+'</div>':'<div style="color:var(--muted)">No parsed step blocks in this folio. View raw markdown tab.</div>');
    }
    if(mdEl){
      mdEl.innerHTML=window.marked?window.marked.parse(d.content||''):'<pre>'+esc(d.content||'')+'</pre>';
    }
  }catch(e){ if(flowEl) flowEl.textContent='ERROR: '+e.message; }
}
async function runTerminal(){
  const cmd=$('termCmd').value;
  const out=$('termStdout');const err=$('termStderr');const st=$('termStatus');
  if(out)out.textContent='Running...';if(err)err.textContent='';
  try{
    const r=await j('/api/panel/terminal/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input:cmd,command:cmd})});
    const d=r.data||r;
    if(out)out.textContent=d.stdout||'';
    if(err)err.textContent=d.stderr||'';
    if(st)st.textContent='exit code: '+(d.exit_code!=null?d.exit_code:'?')+' · '+(d.exit_code===0?'ok':'failed');
    // history
    const h=$('termHistory');
    if(h){const prev=h.textContent;h.textContent=(prev?prev+'  |  ':'')+cmd.slice(0,40);}
  }catch(e){ if(out)out.textContent='ERROR: '+e.message; }
}
function clearTerminal(){const o=$('termStdout');const e=$('termStderr');const s=$('termStatus');if(o)o.textContent='';if(e)e.textContent='';if(s)s.textContent='';}
async function runCodeRunner(){
  const code=$('codeBox').value;
  const so=$('codeStdout');const se=$('codeStderr');const st=$('codeStatus');
  if(so)so.textContent='Running...';if(se)se.textContent='';if(st)st.textContent='';
  try{
    const r=await j('/api/panel/code_runner/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input:code,code:code})});
    const d=r.data||r;
    if(so)so.textContent=d.stdout||'(no stdout)';
    if(se)se.textContent=d.stderr||'';
    if(st)st.textContent='exit code: '+(d.exit_code!=null?d.exit_code:'?')+' · '+(d.exit_code===0?'ok':'failed');
  }catch(e){ if(so)so.textContent='ERROR: '+e.message; }
}
function clearCodeBox(){const c=$('codeBox');if(c)c.value='';const so=$('codeStdout');const se=$('codeStderr');const st=$('codeStatus');if(so)so.textContent='';if(se)se.textContent='';if(st)st.textContent='';}
async function runPanel(id){
  const v=$('panelInput').value.trim();
  const m=$('panelModel').value;
  const out=$('panelResult')||$('panelOut');
  if(out) out.textContent='Running...';
  try{
    const r=await j('/api/panel/'+encodeURIComponent(id)+'/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input:v,model:m})});
    const data=r.data||r;
    if(id==='terminal'){
      const consoleEl=document.querySelector('#console');
      if(consoleEl) consoleEl.textContent=(data.stdout||data.output||JSON.stringify(data,null,2));
      if(out) out.textContent=data.stdout||data.output||JSON.stringify(data,null,2);
    } else if(id==='code_runner'){
      const cb=document.querySelector('#codeBox');
      if(cb && v) cb.value=v;
      const so=data.stdout||''; const se=data.stderr||data.error||'';
      if(out) out.textContent='stdout:\n'+so+'\nstderr:\n'+se;
    } else if(id==='search_panel'){
      const sr=document.querySelector('#searchResults');
      const results=data.results||data;
      if(sr) sr.innerHTML='<pre>'+esc(JSON.stringify(results,null,2))+'</pre>';
      if(out) out.textContent=JSON.stringify(results,null,2);
    } else if(id==='memory'){
      if(out) out.textContent=JSON.stringify(data,null,2);
    } else {
      if(out) out.textContent=r.data?JSON.stringify(r.data,null,2):JSON.stringify(r,null,2);
    }
  }catch(e){ if(out) out.textContent='ERROR: '+e.message; }
}
async function setPanelModel(id,model){ await j('/api/panel/'+encodeURIComponent(id)+'/model',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:model})}); }
async function changePanelModel(id){
  const m=$('panelModel').value;
  await j('/api/panel/'+encodeURIComponent(id)+'/model',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:m})});
  $('curModel').textContent=m;
}
async function savePanelCode(id){ return savePanelCodeImpl(id); }
async function savePanelCodeRetry(){;}
function usePanel(id){
  $('inp').value='Use the '+id+' panel: ';
  $('inp').focus();
}
function addBubble(text,cls,meta,toolActions){
  const b=document.createElement('div');b.className='bubble '+cls;
  if(meta){const m=document.createElement('div');m.className='meta';m.textContent=meta;b.appendChild(m);}
  const t=document.createElement('div');t.textContent=text;b.appendChild(t);
  if(Array.isArray(toolActions)&&toolActions.length){
    const tb=document.createElement('div');tb.className='meta';tb.style.marginTop='6px';
    tb.textContent=toolActions.map(a=>`[${a.panel}] ${a.summary}${a.pendingVerificationId?' (Pending Librarian verification)':''}`).join(' · ');
    b.appendChild(tb);
  }
  $('messages').appendChild(b);$('messages').scrollTop=$('messages').scrollHeight;
}

async function setChatModel(m){ window._chatModel=m; await j('/api/chat/model',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:m})}); }
async function changeChatModel(){ const m=$('chatModel').value; await setChatModel(m); if($('curChatModel')) $('curChatModel').textContent=m; if(window.loadLibrarianWorkshop) window.loadLibrarianWorkshop(); }
async function populateChatModel(){}
