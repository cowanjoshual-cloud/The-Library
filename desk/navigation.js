const $=id=>document.getElementById(id);
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
// For interpolation into a JS single-quoted string literal inside a
// double-quoted HTML attribute (onclick="fn('...')"): escape the JS
// string first, then HTML-escape — the browser entity-decodes the
// attribute before the JS parser sees the quotes. (esc() alone was
// not enough: it left ' untouched, so an id containing a quote broke
// out of the handler.)
function escJs(s){return String(s||'').replace(/\\/g,'\\\\').replace(/'/g,"\\'").replace(/\n/g,'\\n').replace(/\r/g,'\\r').replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
async function j(u,o){const r=await fetch(u,o);return r.json();}

async function loadHealth(){try{const d=await j('/api/health');$('health').textContent=d.panels+' panels';}catch(e){$('health').textContent='offline';}}

async function loadPanels(){
  const d=await j('/api/panels');
  const items=[{id:'chat',name:'Concierge',description:'Chat, voice and work requests.',capabilities:[]}].concat(d);
  $('panels').innerHTML=items.map(p=>`
    <div class="item${window._currentPanelId===p.id?' active':''}" onclick="selectPanel('${escJs(p.id)}')">
      <div><b>${esc(p.id)}</b></div>
      <div class="sub">${esc(p.name||'')}</div>
    </div>`).join('');
}

async function addPanel(){
  const pid=$('p-id').value.trim();
  if(!pid){alert('panel_id is required');return;}
  const body={
    panel_id:pid,
    name:$('p-name').value.trim(),
    description:$('p-desc').value.trim(),
    capabilities:$('p-caps').value.split(',').map(s=>s.trim()).filter(Boolean)
  };
  const r=await j('/api/panels',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  if(r.ok){
    ['p-id','p-name','p-desc','p-caps'].forEach(i=>$(i).value='');
    await loadHealth();
    await loadPanels();
    selectPanel(r.panel_id||pid);
  }
  else alert(r.error||'failed');
}

async function removePanel(id){
  if(!confirm('Remove '+id+'?'))return;
  await j('/api/panels/'+encodeURIComponent(id),{method:'DELETE'});
  await loadHealth();
  if(window._currentPanelId===id){
    await loadPanels();
    selectPanel('chat');
  } else {
    await loadPanels();
  }
}

async function loadEntries(){
  const d=await j('/api/entries');
  $('entries').innerHTML=d.map(e=>`<div class="item" onclick="viewEntry('${escJs(e)}')"><div>${esc(e)}</div></div>`).join('');
}

async function viewEntry(id){
  const d=await j('/api/entry/'+encodeURIComponent(id));
  $('folio').textContent=d.content||d.error||'';
}

async function selectPanel(id){
  window._currentPanelId=id;
  document.body.classList.remove('showPanels');
  loadPanels();
  const codeView=document.querySelector('#codeView');
  if(codeView) codeView.style.display='none';
  if(id==='chat'){
    _stopActivityPoll();
    const models=await j('/api/models').catch(()=>[]);
    const cur=await j('/api/chat/model').catch(()=>({model:null}));
    let curModel=cur.model;
    const selectable=(Array.isArray(models)?models:[]).filter(m=>!/embed|bge/i.test(m));
    if(!curModel && selectable.length){ curModel=selectable[0]; }
    const opts=selectable.map(m=>'<option value="'+esc(m)+'"'+(m===curModel?' selected':'')+'>'+esc(m)+'</option>').join('');
    $('panelView').style.display='none';
    $('chatView').style.display='flex';
    $('panelView').innerHTML='';
    $('folio').innerHTML='<div style="display:flex;flex-direction:column;gap:12px">'
      +'<div id="deskInfo"></div>'
      +'<div><b>Librarian model</b><br><span id="curChatModel">'+esc(curModel||'none loaded')+'</span></div>'
      +(!cur.pinned && selectable.length?'<select id="chatModel" onchange="changeChatModel()" style="padding:8px;border-radius:8px;background:var(--bg);color:var(--text);border:1px solid var(--border);width:100%">'+opts+'</select>':'')
      +'<div style="border-top:1px solid var(--border);padding-top:10px;display:flex;flex-direction:column;gap:8px">'
      +'<h2 style="margin:0">The Librarian Chat (Separate)</h2>'
      +'<div id="libWorkshopLog" style="max-height:220px;overflow:auto;display:flex;flex-direction:column;gap:8px;padding:8px;background:var(--bg);border:1px solid var(--border);border-radius:8px"></div>'
      +'<div style="display:flex;gap:6px"><input id="libWorkshopInput" placeholder="Message The Librarian directly…" style="flex:1;min-width:0;padding:8px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text)" onkeydown="if(event.key===\'Enter\')sendLibrarianWorkshop()"/><button class="btn" type="button" onclick="sendLibrarianWorkshop()">Send</button></div>'
      +'</div>'
      +'<div style="border-top:1px solid var(--border);padding-top:10px"><h2 style="margin:0 0 8px">Code &amp; Task Verification</h2><div id="libWorkshopVerif" style="display:flex;flex-direction:column;gap:8px"></div></div>'
      +'<h2 style="margin:4px 0 0">Work and reports</h2><div id="workList"></div></div>';
    if(window.loadLibrarianWorkshop) window.loadLibrarianWorkshop();
    if(window.lastState) renderJobs(window.lastState.jobs);
    return;
  }
  const d=await j('/api/panels');
  const p=d.find(x=>x.id===id);
  if(!p)return;
  const models=await j('/api/models');
  const cur=await j('/api/panel/'+encodeURIComponent(id)+'/model');
  const curModel=cur.model||'';
  const modelOpts=(Array.isArray(models)?models:[]).filter(m=>!/embed|bge/i.test(m)).map(m=>'<option value="'+esc(m)+'"'+(m===curModel?' selected':'')+'>'+esc(m)+'</option>').join('');
  let code='';
  try{ const c=await j('/api/panel/'+encodeURIComponent(id)+'/code'); code=c.code||c.error||''; }catch(e){code='';}
  $('chatView').style.display='none';
  $('panelView').style.display='flex';
  $('panelView').style.flexDirection='column';
  $('panelView').innerHTML='<div style="display:flex;flex-direction:column;gap:12px;height:100%">'
    +'<div style="border-bottom:1px solid var(--border);padding-bottom:10px;display:flex;justify-content:space-between;align-items:flex-start">'
    +'<div><h2 style="margin:0 0 4px">'+esc(p.name||p.id)+' <span style="font-size:12px;color:var(--muted);font-weight:normal">(`'+esc(p.id)+'`)</span></h2>'
    +'<p style="margin:0 0 6px;color:var(--muted);font-size:13px">'+esc(p.description||'')+'</p>'
    +'<div style="display:flex;gap:4px;flex-wrap:wrap">'+(p.capabilities||[]).map(c=>'<span class="badge" style="background:#1a1e28">'+esc(c)+'</span>').join('')+'</div>'
    +'</div>'
    +'<div style="display:flex;gap:6px"><button class="btn ghost" style="padding:6px 10px;font-size:11px" onclick="showCode(\''+escJs(p.id)+'\')">📝 Full Code</button><button class="btn danger" style="padding:6px 10px;font-size:11px" onclick="removePanel(\''+escJs(p.id)+'\')">✕ Delete</button></div>'
    +'</div>'
    +'<div id="panelExtra" style="display:flex;flex-direction:column;gap:10px"></div>'
    +'<div style="flex:1;display:flex;flex-direction:column;gap:8px;min-height:200px;border-top:1px solid var(--border);padding-top:10px">'
    +'<div style="display:flex;justify-content:space-between;align-items:center"><div style="font-weight:600;font-size:12px;color:var(--muted)">Activity & Decision Stream</div><span id="panelLiveBadge" class="badge">idle</span></div>'
    +'<div id="activityLog" style="flex:1;background:var(--panel2);border:1px solid var(--border);border-radius:8px;padding:10px;overflow:auto;font-family:monospace;font-size:12px;white-space:pre-wrap">Ready.</div>'
    +'<div style="font-weight:600;font-size:12px;color:var(--muted)">Run History</div>'
    +'<div id="runHistory" style="max-height:160px;overflow:auto;background:var(--panel2);border:1px solid var(--border);border-radius:8px;padding:10px;font-size:12px">No runs yet.</div>'
    +'</div></div>';
  $('folio').innerHTML='<div style="display:flex;flex-direction:column;gap:10px">'
    +'<h2>'+esc(p.id)+' — Management</h2>'
    +'<p><b>Current model:</b> <span id="curModel">'+esc(curModel)+'</span></p>'
    +'<label>Model:</label><select id="panelModel" onchange="changePanelModel(\''+escJs(p.id)+'\')" style="padding:8px;border-radius:8px;background:var(--bg);color:var(--text);border:1px solid var(--border);width:100%">'+modelOpts+'</select>'
    +'<div class="row"><button class="btn" onclick="changePanelModel(\''+escJs(p.id)+'\')">Change Model</button><button class="btn ghost" onclick="testPanelModel(\''+escJs(p.id)+'\')">Model Test</button><button class="btn ghost" onclick="comparePanelModels(\''+escJs(p.id)+'\')">Compare Models</button></div>'
    +'<div id="modelTestOut" class="panel-result" style="background:var(--panel2);padding:12px;border-radius:8px;white-space:pre-wrap;max-height:200px;overflow:auto">—</div>'
+'<div id="routerRulesBlock" style="display:none;margin-top:10px"><label>Routing rules (JSON):</label><textarea id="routingRules" style="min-height:160px;padding:10px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-family:monospace;font-size:11px;width:100%"></textarea><div class="row"><button class="btn" onclick="applyRoutingRules()">Apply</button></div></div>'
    +'<label>Input:</label><textarea id="panelInput" placeholder="Test prompt..." style="min-height:80px;padding:11px 14px;border-radius:10px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-size:14px;resize:vertical;width:100%"></textarea>'
    +'<div class="row"><button class="btn" onclick="runPanel(\''+escJs(p.id)+'\')">Run</button></div>'
    +'<label>Result:</label><div id="panelResult" class="panel-result" style="background:var(--panel2);padding:12px;border-radius:8px;white-space:pre-wrap;max-height:300px;overflow:auto">—</div>'
    +'<label>Panel code (apply on save):</label><textarea id="panelCodeEditor" style="min-height:160px;padding:10px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-family:monospace;font-size:12px;width:100%">'+esc(code)+'</textarea>'
    +'<div class="row"><button class="btn" onclick="testCode(\'panel\')">Test</button><button class="btn ghost" onclick="savePanelCode(\''+escJs(p.id)+'\')">Apply</button></div>'
    +'<pre id="panelCodeOut" style="background:var(--panel2);padding:12px;border-radius:8px;white-space:pre-wrap;max-height:200px;overflow:auto">—</pre>'
    +'<p><b>Capabilities:</b> '+(p.capabilities||[]).map(esc).join(', ')+'</p>'
    +'</div>';
  // smooth scrolling
  requestAnimationFrame(()=>{ try{loadPanelExtra(p.id);}catch(e){} });
  if(p.id==='router'){ const rb=document.getElementById('routerRulesBlock'); if(rb) rb.style.display='block'; loadRoutingRules(); } else { const rb=document.getElementById('routerRulesBlock'); if(rb) rb.style.display='none'; }
  _stopActivityPoll(); _actPoll=setInterval(()=>{try{loadPanelActivity(p.id);}catch(e){}},2000); loadPanelActivity(p.id);
}
