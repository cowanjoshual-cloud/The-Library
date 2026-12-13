from model_defaults import compatible_base_url, default_model, list_models
"""Professional web GUI for The Library agent.

Run:  python3 gui.py   -> http://localhost:8765
"""
import json
import os
import time
from pathlib import Path
from typing import Any, Dict

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from main import TheLibrary

BASE = str(Path(__file__).resolve().parent)
lib = TheLibrary(base_dir=BASE)




HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>The Library</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
<script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
<style>
:root{
  --bg:#0b0d12;--panel:#13161e;--panel2:#1a1e28;--border:#262b38;
  --text:#e6e8ee;--muted:#8a90a3;--accent:#5b8cff;--accent2:#7aa2ff;
  --ok:#3dd68c;--warn:#f5a524;--err:#ff5d5d;
  --radius:10px;--shadow:0 8px 24px rgba(0,0,0,.35);
}
*{box-sizing:border-box}
html,body{margin:0;height:100%;font-family:Inter,system-ui,sans-serif;background:var(--bg);color:var(--text)}
.layout{display:grid;grid-template-columns:280px 1fr 360px;height:100vh}
.col{display:flex;flex-direction:column;min-height:0}
aside{background:var(--panel);border-right:1px solid var(--border)}
.right{background:var(--panel);border-left:1px solid var(--border)}
header{padding:14px 16px;border-bottom:1px solid var(--border);display:flex;align-items:center;gap:10px}
header h1{font-size:16px;margin:0;font-weight:600;letter-spacing:.3px}
.badge{font-size:11px;padding:2px 8px;border-radius:999px;background:var(--panel2);color:var(--muted);border:1px solid var(--border)}
main{flex:1;overflow:auto;padding:16px}
.section-title{font-size:11px;text-transform:uppercase;letter-spacing:1.2px;color:var(--muted);margin:14px 0 6px;font-weight:600}
.list{display:flex;flex-direction:column;gap:4px}
.item{padding:9px 11px;border-radius:8px;cursor:pointer;border:1px solid transparent;font-size:13px;transition:.15s}
.item:hover{background:var(--panel2);border-color:var(--border)}
.item.active{background:var(--panel2);border-color:var(--accent)}
.item .sub{font-size:11px;color:var(--muted);margin-top:2px}
.chat{display:flex;flex-direction:column;height:100%}
.messages{flex:1;overflow:auto;padding:18px;display:flex;flex-direction:column;gap:12px}
.bubble{max-width:78%;padding:11px 14px;border-radius:12px;font-size:14px;line-height:1.5;white-space:pre-wrap;word-break:break-word;box-shadow:var(--shadow)}
.bubble.user{align-self:flex-end;background:var(--accent);color:#fff;border-bottom-right-radius:4px}
.bubble.assist{align-self:flex-start;background:var(--panel2);border:1px solid var(--border);border-bottom-left-radius:4px}
.bubble .meta{font-size:11px;opacity:.7;margin-bottom:4px}
.composer{padding:12px 16px;border-top:1px solid var(--border);display:flex;gap:8px;background:var(--panel)}
.composer input{flex:1;padding:11px 14px;border-radius:10px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-size:14px;outline:none}
.composer input:focus{border-color:var(--accent)}
.btn{padding:11px 16px;border-radius:10px;border:none;background:var(--accent);color:#fff;font-weight:600;cursor:pointer;transition:.15s}
.btn:hover{background:var(--accent2)}
.btn.ghost{background:transparent;border:1px solid var(--border);color:var(--text)}
.btn.danger{background:var(--err)}
.folio{padding:14px;font-size:13px;line-height:1.6}
.folio h1,.folio h2,.folio h3{margin-top:14px}
.folio pre{background:var(--bg);padding:10px;border-radius:8px;overflow:auto;font-family:'JetBrains Mono',monospace;font-size:12px}
.folio code{font-family:'JetBrains Mono',monospace;font-size:12px;background:var(--bg);padding:1px 5px;border-radius:4px}
.panel-form{display:flex;flex-direction:column;gap:6px;padding:10px;border:1px solid var(--border);border-radius:8px;margin-top:8px;background:var(--panel2)}
.panel-form input{padding:8px 10px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-size:13px}
.row{display:flex;gap:6px}
.status{font-size:12px;color:var(--muted);padding:6px 0}
.status.ok{color:var(--ok)} .status.err{color:var(--err)}
.spinner{display:inline-block;width:12px;height:12px;border:2px solid var(--border);border-top-color:var(--accent);border-radius:50%;animation:spin .8s linear infinite;vertical-align:middle;margin-right:6px}
@keyframes spin{to{transform:rotate(360deg)}}
.chain{align-self:stretch;max-width:100%;padding:10px 12px;border:1px solid var(--border);border-radius:10px;background:var(--panel);margin-top:4px}
.chain-title{font-size:11px;text-transform:uppercase;letter-spacing:1.2px;color:var(--muted);margin-bottom:8px;font-weight:600}
.chain-nodes{display:flex;flex-wrap:wrap;align-items:center;gap:6px}
.chain-node{background:var(--panel2);border:1px solid var(--border);border-radius:8px;padding:8px 10px;min-width:160px;max-width:260px;font-size:12px}
.cn-head{display:flex;align-items:center;gap:6px;margin-bottom:4px}
.cn-idx{background:var(--accent);color:#fff;border-radius:999px;width:18px;height:18px;display:inline-flex;align-items:center;justify-content:center;font-size:10px;font-weight:700}
.cn-fn{color:var(--muted);font-size:11px;line-height:1.4;margin-bottom:4px}
.cn-out pre{font-size:11px;max-height:160px;overflow:auto;margin:4px 0 0}
.chain-arrow{color:var(--accent);font-weight:700}
@media(max-width:980px){.layout{grid-template-columns:1fr}.col.side{display:none}}
</style>
</head>
<body>
<div class="layout">
  <aside class="col">
    <header><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="var(--accent)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/><path d="M8 7h8M8 11h8M8 15h5"/></svg><h1>The Library</h1><span class="badge" id="health">…</span></header>
    <main>
      <div class="section-title">Panels</div>
      <div class="list" id="panels"></div>
      <div class="section-title">Add panel</div>
      <div class="panel-form">
        <input id="p-id" placeholder="panel_id"/>
        <input id="p-name" placeholder="display name"/>
        <input id="p-desc" placeholder="description"/>
        <input id="p-caps" placeholder="capabilities (comma)"/>
        <button class="btn" onclick="addPanel()">Register</button>
      </div>
  <!-- entries list removed; access via Librarian panel -->
    </main>
  </aside>
  <section class="col">
    <header><h1>Work Area</h1><span class="badge">GUI_Session</span></header>
    <div class="chat" id="chatView" style="display:flex;flex-direction:column;flex:1;min-height:0">
      <div class="messages" id="messages"></div>
    </div>
    <div id="panelView" style="display:none;flex:1;overflow:auto;padding:14px"></div>
      <div id="status" class="status" style="padding:4px 8px;font-size:12px;color:var(--muted)"></div>
      <div class="composer">
        <input id="inp" placeholder="Ask The Library…" onkeydown="if(event.key==='Enter')send()"/>
        <button class="btn" id="sendbtn" onclick="send()">Send</button>
      </div>
  </section>
  <div class="right col">
    <header><h1>Pipeline</h1></header>
    <main id="panelManager" style="overflow:auto;padding:14px">
      <div id="folio"></div>
    </main>
  </div>
</div>
<script>
const $=id=>document.getElementById(id);
function esc(s){return (s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}
async function j(u,o){const r=await fetch(u,o);return r.json();}

async function loadHealth(){try{const d=await j('/api/health');$('health').textContent=d.panels+' panels';}catch(e){$('health').textContent='offline';}}

async function loadPanels(){
  const d=await j('/api/panels');
  const items=[{id:'chat',name:'Chat',description:'Conversational chat with The Library.',capabilities:[]}].concat(d);
  $('panels').innerHTML=items.map(p=>`
    <div class="item${window._currentPanelId===p.id?' active':''}" onclick="selectPanel('${esc(p.id)}')">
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
  $('entries').innerHTML=d.map(e=>`<div class="item" onclick="viewEntry('${esc(e)}')"><div>${esc(e)}</div></div>`).join('');
}

async function viewEntry(id){
  const d=await j('/api/entry/'+encodeURIComponent(id));
  $('folio').innerHTML=window.marked?window.marked.parse(d.content||''):esc(d.content||'');
}

async function selectPanel(id){
  window._currentPanelId=id;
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
    $('folio').innerHTML='<div style="display:flex;flex-direction:column;gap:10px">'
      +'<h2>Chat — Pipeline & Model</h2>'
      +'<p style="margin:0;color:var(--muted);font-size:13px">Send a message in Chat to watch every router reflection, panel call, and folio saved in real time.</p>'
      +'<div><b>Synthesis / Chat Model:</b> <span id="curChatModel">'+esc(curModel||'none loaded')+'</span></div>'
      +(selectable.length?'<select id="chatModel" onchange="changeChatModel()" style="padding:8px;border-radius:8px;background:var(--bg);color:var(--text);border:1px solid var(--border);width:100%">'+opts+'</select>':'')
      +'</div>';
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
    +'<div style="display:flex;gap:6px"><button class="btn ghost" style="padding:6px 10px;font-size:11px" onclick="showCode(\''+esc(p.id)+'\')">📝 Full Code</button><button class="btn danger" style="padding:6px 10px;font-size:11px" onclick="removePanel(\''+esc(p.id)+'\')">✕ Delete</button></div>'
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
    +'<label>Model:</label><select id="panelModel" onchange="changePanelModel(\''+esc(p.id)+'\')" style="padding:8px;border-radius:8px;background:var(--bg);color:var(--text);border:1px solid var(--border);width:100%">'+modelOpts+'</select>'
    +'<div class="row"><button class="btn" onclick="changePanelModel(\''+esc(p.id)+'\')">Change Model</button><button class="btn ghost" onclick="testPanelModel(\''+esc(p.id)+'\')">Model Test</button><button class="btn ghost" onclick="comparePanelModels(\''+esc(p.id)+'\')">Compare Models</button></div>'
    +'<div id="modelTestOut" class="panel-result" style="background:var(--panel2);padding:12px;border-radius:8px;white-space:pre-wrap;max-height:200px;overflow:auto">—</div>'
+'<div id="routerRulesBlock" style="display:none;margin-top:10px"><label>Routing rules (JSON):</label><textarea id="routingRules" style="min-height:160px;padding:10px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-family:monospace;font-size:11px;width:100%"></textarea><div class="row"><button class="btn" onclick="applyRoutingRules()">Apply</button></div></div>'
    +'<label>Input:</label><textarea id="panelInput" placeholder="Test prompt..." style="min-height:80px;padding:11px 14px;border-radius:10px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-size:14px;resize:vertical;width:100%"></textarea>'
    +'<div class="row"><button class="btn" onclick="runPanel(\''+esc(p.id)+'\')">Run</button></div>'
    +'<label>Result:</label><div id="panelResult" class="panel-result" style="background:var(--panel2);padding:12px;border-radius:8px;white-space:pre-wrap;max-height:300px;overflow:auto">—</div>'
    +'<label>Panel code (apply on save):</label><textarea id="panelCodeEditor" style="min-height:160px;padding:10px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-family:monospace;font-size:12px;width:100%">'+esc(code)+'</textarea>'
    +'<div class="row"><button class="btn" onclick="testCode(\'panel\')">Test</button><button class="btn ghost" onclick="savePanelCode(\''+esc(p.id)+'\')">Apply</button></div>'
    +'<pre id="panelCodeOut" style="background:var(--panel2);padding:12px;border-radius:8px;white-space:pre-wrap;max-height:200px;overflow:auto">—</pre>'
    +'<p><b>Capabilities:</b> '+(p.capabilities||[]).map(esc).join(', ')+'</p>'
    +'</div>';
  // smooth scrolling
  requestAnimationFrame(()=>{ try{loadPanelExtra(p.id);}catch(e){} });
  if(p.id==='router'){ const rb=document.getElementById('routerRulesBlock'); if(rb) rb.style.display='block'; loadRoutingRules(); } else { const rb=document.getElementById('routerRulesBlock'); if(rb) rb.style.display='none'; }
  _stopActivityPoll(); _actPoll=setInterval(()=>{try{loadPanelActivity(p.id);}catch(e){}},2000); loadPanelActivity(p.id);
}
async function showCode(id){
  _stopActivityPoll();
  const c=await j('/api/panel/'+encodeURIComponent(id)+'/code');
  const code=c.code||'';
  const container=document.querySelector('section.col');
  const chatDiv=container.querySelector('#chatView');
  const panelDiv=container.querySelector('#panelView');
  if(chatDiv) chatDiv.style.display='none';
  if(panelDiv) panelDiv.style.display='none';
  let codeDiv=container.querySelector('#codeView');
  if(!codeDiv){ codeDiv=document.createElement('div'); codeDiv.id='codeView'; codeDiv.style.cssText='flex:1;overflow:auto;padding:18px;display:flex;flex-direction:column;gap:10px'; container.insertBefore(codeDiv, $('status')); }
  codeDiv.style.display='flex';
  codeDiv.innerHTML='<h2>'+esc(id)+' — Code</h2>'
    +'<textarea id="codeEditor" style="flex:1;min-height:300px;padding:11px 14px;border-radius:10px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-family:monospace;font-size:12px;resize:vertical;width:100%">'+esc(code)+'</textarea>'
    +'<div class="row"><button class="btn" onclick="testCode(\'full\')">Test</button><button class="btn ghost" onclick="saveCode(\''+esc(id)+'\')">Save &amp; Hotload</button><button class="btn ghost" onclick="selectPanel(\''+esc(id)+'\')">Back to Panel</button><button class="btn ghost" onclick="backToChat()">Back to Chat</button></div>'
    +'<pre id="codeOut" style="background:var(--panel2);padding:12px;border-radius:8px;white-space:pre-wrap;max-height:200px;overflow:auto">—</pre>';
}
async function testCode(mode){
  const ed = (mode==='panel') ? $('panelCodeEditor') : ($('codeEditor')||$('panelCodeEditor'));
  const out = (mode==='panel') ? $('panelCodeOut') : ($('codeOut')||$('panelCodeOut'));
  if(!ed || !out) return;
  const code=ed.value;
  out.textContent='Testing...';
  try{
    const r=await j('/api/panel/code_runner/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input:code})});
    out.textContent=r.data?JSON.stringify(r.data,null,2):JSON.stringify(r,null,2);
  }catch(e){ out.textContent='ERROR: '+e.message; }
}
async function saveCode(id){
  const code=$('codeEditor').value;
  const r=await j('/api/panel/'+encodeURIComponent(id)+'/code',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code:code})});
  if($('codeOut')) $('codeOut').textContent=r.note||JSON.stringify(r);
  if(r.applied) loadPanels();
}
function backToChat(){
  selectPanel('chat');
}
async function loadPanelExtra(id){
  const extra=$('panelExtra'); if(!extra) return;
  extra.innerHTML='';
  if(id==='memory'){
    try{
      const d=await j('/api/memory');
      const entries=await j('/api/entries');
      const summary=Array.isArray(d.summary)?d.summary:[];
      extra.innerHTML='<div style="display:flex;justify-content:space-between;align-items:center"><h3 style="margin:0">Living Memory ('+summary.length+' nodes)</h3><span class="badge">Entries on disk: '+(Array.isArray(entries)?entries.length:0)+'</span></div>'
        +'<div style="max-height:240px;overflow:auto;background:var(--panel2);border:1px solid var(--border);border-radius:8px;padding:8px">'
        +summary.slice(0,30).map(s=>'<div style="padding:4px 6px;border-bottom:1px solid var(--border);font-size:12px;display:flex;justify-content:space-between"><b>'+esc(s.entry_id||s.id||'')+'</b><span style="color:var(--muted)">act:'+(s.activation||0).toFixed(1)+' · q:'+(s.quality_score||0).toFixed(1)+'</span></div>').join('')
        +'</div>';
    }catch(e){ extra.innerHTML='ERROR: '+esc(e.message); }
  } else if(id==='records'){
    try{
      const r=await j('/api/panel/records/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input:'',action:'list'})});
      const data=r.data||{};
      const records=data.records||[];
      const folios=data.folios||[];
      window._allRecords=records.length?records:folios.map(f=>({id:f,title:f,timestamp:'',steps_count:0}));
      extra.innerHTML='<div style="display:flex;justify-content:space-between;align-items:center;gap:8px">'
        +'<h3 style="margin:0">Library Records & Decision Flow ('+folios.length+')</h3>'
        +'<button class="btn ghost" style="padding:6px 10px;font-size:12px" onclick="loadGlobalFlow()">⚡ Live Library Flow</button>'
        +'</div>'
        +'<input id="recFilter" placeholder="Filter folios by title or ID..." oninput="filterRecords()" style="padding:8px 10px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-size:13px"/>'
        +'<div id="recList" style="max-height:200px;overflow:auto;background:var(--panel2);border:1px solid var(--border);border-radius:8px;padding:6px"></div>'
        +'<div id="recDetailTabs" style="display:none;gap:6px;margin-top:4px">'
        +'<button class="btn" style="padding:6px 12px;font-size:12px" onclick="showRecTab(\'flow\')">🧭 Decision Flow</button>'
        +'<button class="btn ghost" style="padding:6px 12px;font-size:12px" onclick="showRecTab(\'md\')">📄 Markdown Folio</button>'
        +'</div>'
        +'<div id="recFlow" class="panel-result" style="background:var(--panel2);border:1px solid var(--border);padding:12px;border-radius:8px;max-height:360px;overflow:auto">Select a folio above to watch every pass, reflection, and decision.</div>'
        +'<div id="recContent" class="panel-result folio" style="display:none;background:var(--panel2);border:1px solid var(--border);padding:12px;border-radius:8px;max-height:360px;overflow:auto"></div>';
      filterRecords();
    }catch(e){ extra.innerHTML='ERROR: '+esc(e.message); }
  } else if(id==='search_panel'){
    extra.innerHTML='<div style="font-size:12px;color:var(--muted)">LLM-Powered Smart Answer & Verification Machine (Internet Research + LLM Confirmation)</div>'
      +'<div style="display:flex;gap:8px">'
      +'<input id="searchInput" placeholder="Ask a question or research topic..." onkeydown="if(event.key===\'Enter\')runSearchPanel()" style="flex:1;padding:10px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text)"/>'
      +'<button class="btn" onclick="runSearchPanel()">🔍 Research & Confirm</button></div>'
      +'<div id="searchSpinner" style="display:none;color:var(--accent2);font-size:12px"><span class="spinner"></span>Searching internet, gathering evidence, and confirming answer with LLM…</div>'
      +'<div id="searchResults" class="search-results"></div>'
      +'<div id="searchHistory" style="font-size:12px;color:var(--muted)"></div>';
  } else if(id==='computer_use'){
    extra.innerHTML='<div style="display:flex;gap:8px;flex-wrap:wrap">'
      +'<button class="btn" style="padding:7px 12px;font-size:12px" onclick="runComputerUse(\'system_info\')">🖥 System Vitals</button>'
      +'<button class="btn ghost" style="padding:7px 12px;font-size:12px" onclick="runComputerUse(\'process_list\')">⚙ Active Processes</button>'
      +'<button class="btn ghost" style="padding:7px 12px;font-size:12px" onclick="runComputerUse(\'screen_info\')">🖵 Display Info</button>'
      +'</div>'
      +'<div id="cuOut" style="background:var(--panel2);border:1px solid var(--border);padding:12px;border-radius:8px;max-height:320px;overflow:auto;font-size:12px">Loading system vitals...</div>';
    runComputerUse('system_info');
  } else if(id==='file_manager'){
    extra.innerHTML='<div style="display:flex;gap:8px">'
      +'<input id="fileInput" value="." placeholder="Directory or file path..." style="flex:1;padding:8px 10px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text)"/>'
      +'<button class="btn" onclick="runFileManager()">Browse</button></div>'
      +'<div style="display:flex;gap:8px">'
      +'<input id="fileSearchInput" placeholder="Search text inside workspace files..." onkeydown="if(event.key===\'Enter\')searchFiles()" style="flex:1;padding:8px 10px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text)"/>'
      +'<button class="btn ghost" onclick="searchFiles()">Search</button></div>'
      +'<div id="fileList" style="background:var(--panel2);border:1px solid var(--border);border-radius:8px;padding:10px;max-height:240px;overflow:auto"></div>'
      +'<pre id="filePreview" style="display:none;background:#0b1020;color:#e6edf3;padding:10px;border-radius:8px;max-height:240px;overflow:auto;font-size:12px;margin:0"></pre>';
    runFileManager();
  } else if(id==='web_reader'){
    extra.innerHTML='<div style="font-size:12px;color:var(--muted)">URL</div>'
      +'<div style="display:flex;gap:8px"><input id="webInput" placeholder="https://..." style="flex:1;padding:10px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text)"/>'
      +'<button class="btn" onclick="runWebReader()">Read</button></div>'
      +'<div id="webOut" style="background:#0b1020;color:#c9d1d9;padding:12px;border-radius:8px;max-height:300px;overflow:auto;white-space:pre-wrap">—</div>';
  } else if(id==='librarian'){
    extra.innerHTML='<div id="libOut" class="panel-result" style="background:var(--panel2);padding:12px;border-radius:8px;white-space:pre-wrap;max-height:300px;overflow:auto">—</div>'
      +'<div class="row"><button class="btn" onclick="runLibrarian()">Consolidate Memory</button></div>';
  } else if(id==='model_selector'){
    extra.innerHTML='<div id="modelOut" class="panel-result" style="background:var(--panel2);padding:12px;border-radius:8px;white-space:pre-wrap;max-height:300px;overflow:auto">—</div>'
      +'<div class="row"><button class="btn" onclick="runModelSelector()">List Models</button></div>';
  } else if(id==='router'){
    extra.innerHTML='<div id="routerOut" class="panel-result" style="background:var(--panel2);padding:12px;border-radius:8px;white-space:pre-wrap;max-height:300px;overflow:auto">—</div>'
      +'<div class="row"><button class="btn" onclick="runRouterPanel()">Show Routing Trace</button></div>';
  } else if(id==='prompt_optimizer'){
    extra.innerHTML='<div style="display:flex;gap:8px"><input id="poInput" placeholder="Prompt to optimize..." style="flex:1;padding:8px 10px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text)"/><button class="btn" onclick="runPromptOptimizer()">Optimize</button></div>'
      +'<div id="poOut" class="panel-result" style="background:var(--panel2);padding:12px;border-radius:8px;white-space:pre-wrap;max-height:300px;overflow:auto">—</div>';
  } else if(id==='self_modifier'){
    extra.innerHTML='<div style="display:flex;gap:8px;flex-wrap:wrap">'
      +'<button class="btn" style="padding:7px 12px;font-size:12px" onclick="runSelfMod(\'list_source\')">📁 List Source Files</button>'
      +'<button class="btn ghost" style="padding:7px 12px;font-size:12px" onclick="runSelfMod(\'git_snapshot\')">📸 Git Snapshot</button>'
      +'</div>'
      +'<div style="display:flex;gap:8px"><input id="smIn" placeholder=\'JSON payload e.g. {"action":"read_source","path":"panels.py"}\' style="flex:1;padding:8px 10px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text)"/>'
      +'<button class="btn" onclick="runCustomPanel(\'self_modifier\',\'smIn\',\'smOut\')">▶ Run Action</button></div>'
      +'<pre id="smOut" style="background:var(--panel2);border:1px solid var(--border);padding:10px;border-radius:8px;max-height:280px;overflow:auto;margin:0;white-space:pre-wrap">—</pre>';
  } else if(id==='terminal'){
    extra.innerHTML='<div style="font-size:12px;color:var(--muted)">Command</div>'
      +'<textarea id="termCmd" rows="3" style="width:100%;font-family:monospace;background:#0b1020;color:#7ee787;padding:10px;border-radius:8px;border:1px solid var(--border);resize:vertical" placeholder="$ command..."></textarea>'
      +'<div class="row" style="gap:8px"><button class="btn" onclick="runTerminal()">▶ Run</button><button class="btn ghost" onclick="clearTerminal()">Clear</button></div>'
      +'<div style="font-size:12px;color:var(--muted)">stdout</div>'
      +'<pre id="termStdout" style="background:#0b1020;color:#7ee787;padding:10px;border-radius:8px;max-height:220px;overflow:auto;margin:0;white-space:pre-wrap"></pre>'
      +'<div style="font-size:12px;color:var(--muted)">stderr</div>'
      +'<pre id="termStderr" style="background:#0b1020;color:#f85149;padding:10px;border-radius:8px;max-height:220px;overflow:auto;margin:0;white-space:pre-wrap"></pre>'
      +'<div id="termStatus" style="font-size:12px;color:var(--muted)"></div>';
  } else if(id==='code_runner'){
    extra.innerHTML='<label style="font-weight:600">Python code:</label>'
      +'<textarea id="codeBox" style="font-family:monospace;min-height:180px;width:100%;background:#0b1020;color:#e6edf3;padding:10px;border-radius:8px;border:1px solid var(--border);resize:vertical"></textarea>'
      +'<div class="row" style="gap:8px">'
      +'<button class="btn" onclick="runCodeRunner()">▶ Run</button>'
      +'<button class="btn ghost" onclick="clearCodeBox()">Clear</button></div>'
      +'<div id="codeResult" class="result-card" style="background:var(--panel2);padding:12px;border-radius:8px">'
      +'<div style="font-size:12px;color:var(--muted);margin-bottom:6px">stdout</div>'
      +'<pre id="codeStdout" style="background:#0b1020;color:#7ee787;padding:10px;border-radius:6px;max-height:220px;overflow:auto;margin:0;white-space:pre-wrap"></pre>'
      +'<div style="font-size:12px;color:var(--muted);margin:8px 0 6px">stderr</div>'
      +'<pre id="codeStderr" style="background:#0b1020;color:#f85149;padding:10px;border-radius:6px;max-height:220px;overflow:auto;margin:0;white-space:pre-wrap"></pre>'
      +'<div id="codeStatus" style="font-size:12px;color:var(--muted);margin-top:6px"></div></div>';
  } else {
    extra.innerHTML='<div style="font-size:12px;color:var(--muted)">Dynamic / Custom Panel Direct Execution</div>'
      +'<div style="display:flex;gap:8px"><input id="customPanelIn" placeholder="Input text or JSON..." style="flex:1;padding:8px 10px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text)"/>'
      +'<button class="btn" onclick="runCustomPanel(\''+esc(id)+'\')">▶ Execute</button></div>'
      +'<pre id="customPanelOut" style="background:var(--panel2);border:1px solid var(--border);padding:10px;border-radius:8px;max-height:240px;overflow:auto;margin:0;white-space:pre-wrap">—</pre>';
  }
}
function filterRecords(){
  const q=($('recFilter')?$('recFilter').value.toLowerCase():'');
  const list=$('recList'); if(!list) return;
  const recs=(window._allRecords||[]).filter(r=>(r.id||'').toLowerCase().includes(q)||(r.title||'').toLowerCase().includes(q));
  list.innerHTML=recs.length?recs.map(r=>'<div class="item" style="padding:6px 8px;display:flex;justify-content:space-between;align-items:center" onclick="readRecord(\''+esc(r.id)+'\')">'
    +'<div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:75%"><b>'+esc(r.title||r.id)+'</b><div class="sub">'+esc(r.id)+'</div></div>'
    +'<span class="badge">'+(r.steps_count||0)+' steps</span></div>').join(''):'<div style="padding:8px;color:var(--muted);font-size:12px">No matching records.</div>';
}
function showRecTab(tab){
  const f=$('recFlow'); const c=$('recContent');
  if(!f||!c) return;
  f.style.display=tab==='flow'?'block':'none';
  c.style.display=tab==='md'?'block':'none';
}
async function loadGlobalFlow(){
  const f=$('recFlow'); if(!f) return;
  $('recDetailTabs').style.display='none';
  f.style.display='block'; if($('recContent')) $('recContent').style.display='none';
  f.innerHTML='Loading live library flow...';
  try{
    const d=await j('/api/records/flow');
    const tl=d.timeline||[];
    f.innerHTML='<h4 style="margin:0 0 8px">Live Library Execution Stream ('+tl.length+' recent events)</h4>'
      +(tl.length?tl.map(e=>'<div style="padding:6px 8px;border-bottom:1px solid var(--border);font-size:12px">'
        +'<div style="display:flex;justify-content:space-between"><b>'+esc(e.panel)+'</b><span class="badge" style="color:'+(e.status==='error'?'var(--err)':'var(--ok)')+'">'+esc(e.status)+' · '+(e.duration_ms||0)+'ms</span></div>'
        +'<div style="color:var(--muted);font-size:11px">'+esc(e.ts)+' · caller: '+esc(e.caller||'direct')+'</div>'
        +'<div style="margin-top:4px;font-family:monospace;font-size:11px;color:var(--text)">in: '+esc(JSON.stringify(e.input||'').slice(0,140))+'</div>'
        +'<div style="font-family:monospace;font-size:11px;color:var(--muted)">out: '+esc(JSON.stringify(e.output||'').slice(0,160))+'</div>'
        +'</div>').join(''):'No events recorded yet.');
  }catch(e){ f.textContent='ERROR: '+e.message; }
}
async function runCustomPanel(id, inId, outId){
  const inEl=$(inId||'customPanelIn');
  const raw=inEl?inEl.value.trim():'';
  const out=$(outId||'customPanelOut'); if(out) out.textContent='Running...';
  let body={input:raw};
  if(raw.startsWith('{')){ try{ body=JSON.parse(raw); }catch(e){} }
  try{
    const r=await j('/api/panel/'+encodeURIComponent(id)+'/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    if(out) out.textContent=JSON.stringify(r,null,2);
  }catch(e){ if(out) out.textContent='ERROR: '+e.message; }
}
async function runSelfMod(action){
  const out=$('smOut'); if(out) out.textContent='Running '+action+'...';
  try{
    const r=await j('/api/panel/self_modifier/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:action})});
    if(out) out.textContent=JSON.stringify(r.data||r,null,2);
  }catch(e){ if(out) out.textContent='ERROR: '+e.message; }
}
async function runComputerUse(action){
  const out=$('cuOut'); if(out) out.innerHTML='<span class="spinner"></span>Running '+esc(action)+'...';
  try{
    const r=await j('/api/panel/computer_use/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:action})});
    const d=r.data||r;
    if(action==='system_info'){
      const mem=d.memory||{}; const disk=d.disk||{};
      out.innerHTML='<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:8px">'
        +'<div style="background:var(--bg);padding:10px;border-radius:8px;border:1px solid var(--border)"><div style="color:var(--muted);font-size:11px">OS / Arch</div><b>'+esc(d.os||'')+'</b><div style="font-size:11px;color:var(--muted)">'+esc(d.machine||'')+'</div></div>'
        +'<div style="background:var(--bg);padding:10px;border-radius:8px;border:1px solid var(--border)"><div style="color:var(--muted);font-size:11px">CPU Cores</div><b>'+esc(String(d.cpu_count||''))+' cores</b><div style="font-size:11px;color:var(--muted)">Load: '+(d.load_avg?d.load_avg.join(', '):'n/a')+'</div></div>'
        +'<div style="background:var(--bg);padding:10px;border-radius:8px;border:1px solid var(--border)"><div style="color:var(--muted);font-size:11px">Memory</div><b>'+(mem.percent_used||0)+'% used</b><div style="font-size:11px;color:var(--muted)">'+Math.round(mem.used_mb||0)+' / '+Math.round(mem.total_mb||0)+' MB</div></div>'
        +'<div style="background:var(--bg);padding:10px;border-radius:8px;border:1px solid var(--border)"><div style="color:var(--muted);font-size:11px">Disk</div><b>'+(disk.percent_used||0)+'% used</b><div style="font-size:11px;color:var(--muted)">'+(disk.free_gb||0)+' GB free</div></div>'
        +'</div>';
    } else if(action==='process_list'){
      const procs=d.processes||[];
      out.innerHTML='<table style="width:100%;border-collapse:collapse;font-size:11px"><thead><tr style="color:var(--muted);text-align:left;border-bottom:1px solid var(--border)"><th>PID</th><th>User</th><th>CPU%</th><th>MEM%</th><th>Command</th></tr></thead><tbody>'
        +procs.map(p=>'<tr style="border-bottom:1px solid var(--border)"><td>'+p.pid+'</td><td>'+esc(p.user)+'</td><td>'+p.cpu_percent+'%</td><td>'+p.mem_percent+'%</td><td style="font-family:monospace">'+esc(p.command)+'</td></tr>').join('')
        +'</tbody></table>';
    } else {
      out.innerHTML='<pre style="margin:0;white-space:pre-wrap">'+esc(JSON.stringify(d,null,2))+'</pre>';
    }
  }catch(e){ if(out) out.textContent='ERROR: '+e.message; }
}
async function runSearchPanel(){
  const v=($('searchInput')?$('searchInput').value.trim():$('panelInput').value.trim());
  if(!v)return;
  const out=$('searchResults');const sp=$('searchSpinner');
  if(sp)sp.style.display='block'; if(out)out.innerHTML='';
  if($('panelInput'))$('panelInput').value=v;
  try{
    const r=await j('/api/panel/search_panel/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input:v,query:v})});
    const d=r.data||r;
    const res=d.result||d.answer||'';
    const ev=d.raw_evidence||[];
    const badge=d.confirmed?'<span class="badge" style="background:#1e3a2f;color:#3dd68c">✓ Confirmed · '+esc(d.source||'Web + LLM')+'</span>':'<span class="badge">Unconfirmed</span>';
    if(out) out.innerHTML='<div class="result-card" style="background:var(--panel2);border:1px solid var(--border);padding:14px;border-radius:8px">'
      +'<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px"><span style="font-size:12px;color:var(--muted)">Smart Answer</span>'+badge+'</div>'
      +'<div style="line-height:1.6;font-size:14px;white-space:pre-wrap">'+esc(res)+'</div>'
      +(ev.length?'<details style="margin-top:10px;font-size:12px"><summary style="cursor:pointer;color:var(--muted)">Live Web Evidence ('+ev.length+' snippets)</summary><ul style="margin:6px 0 0;padding-left:18px;color:var(--muted)">'+ev.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul></details>':'')
      +'</div>';
    if($('searchHistory')){const h=$('searchHistory');h.innerHTML='Last research query: <b>'+esc(v)+'</b>';}
  }catch(e){ if(out) out.textContent='ERROR: '+e.message; }
  if(sp)sp.style.display='none';
}
async function runFileManager(){
  const v=($('fileInput')?$('fileInput').value.trim():($('panelInput')?$('panelInput').value.trim():'.'));
  const out=$('fileList'); if(out) out.textContent='Listing...';
  if($('filePreview')) $('filePreview').style.display='none';
  try{
    const r=await j('/api/panel/file_manager/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input:v,action:'list',path:v})});
    const data=r.data||r; const items=data.items||[];
    if(out) out.innerHTML=items.length?'<div style="display:flex;flex-direction:column;gap:4px">'+items.map(i=>{
      const fullPath=(v&&v!=='.')?(v.replace(/\/$/,'')+'/'+i.name):i.name;
      if(i.type==='directory'){
        return '<div class="item" style="padding:4px 8px" onclick="$(\'fileInput\').value=\''+esc(fullPath)+'\';runFileManager()">📁 <b>'+esc(i.name)+'</b></div>';
      }
      return '<div class="item" style="padding:4px 8px;display:flex;justify-content:space-between" onclick="previewFile(\''+esc(fullPath)+'\')"><span>📄 '+esc(i.name)+'</span><span style="color:var(--muted);font-size:11px">'+(i.size_bytes!=null?i.size_bytes+'B':'')+'</span></div>';
    }).join('')+'</div>':'<span style="color:var(--muted)">(empty directory)</span>';
  }catch(e){ if(out) out.textContent='ERROR: '+e.message; }
}
async function searchFiles(){
  const q=$('fileSearchInput')?$('fileSearchInput').value.trim():'';
  const p=$('fileInput')?$('fileInput').value.trim():'.';
  if(!q)return;
  const out=$('fileList'); if(out) out.textContent='Searching...';
  try{
    const r=await j('/api/panel/file_manager/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'search',path:p==='.'?'':p,query:q})});
    const d=r.data||{}; const matches=d.matches||[];
    out.innerHTML=matches.length?'<div style="font-size:12px;color:var(--muted);margin-bottom:6px">Found '+matches.length+' matches:</div>'
      +matches.map(m=>'<div class="item" style="padding:4px 8px;font-size:12px" onclick="previewFile(\''+esc(m.file)+'\')"><b>'+esc(m.file)+':'+m.line+'</b> <span style="color:var(--muted)">'+esc(m.content)+'</span></div>').join(''):'<span style="color:var(--muted)">No matches found.</span>';
  }catch(e){ out.textContent='ERROR: '+e.message; }
}
async function previewFile(path){
  const pv=$('filePreview'); if(!pv)return;
  pv.style.display='block'; pv.textContent='Reading '+path+'...';
  try{
    const r=await j('/api/panel/file_manager/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'read',path:path})});
    const d=r.data||{};
    pv.textContent=d.content||d.result||JSON.stringify(d,null,2);
  }catch(e){ pv.textContent='ERROR: '+e.message; }
}
async function runWebReader(){
  const v=($('webInput')?$('webInput').value.trim():$('panelInput').value.trim());
  const out=$('webOut'); if(out) out.textContent='Reading...';
  try{
    const r=await j('/api/panel/web_reader/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input:v,url:v})});
    const d=r.data||r; if(out) out.innerHTML='<h4 style="margin:0 0 6px">'+esc(d.title||v)+'</h4><pre style="white-space:pre-wrap;margin:0">'+esc((d.result||d.content||'').slice(0,2000))+'</pre>';
  }catch(e){ if(out) out.textContent='ERROR: '+e.message; }
}
async function runLibrarian(){const out=$('libOut');if(out)out.textContent='Running...';try{const r=await j('/api/panel/librarian/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input:'consolidate'})});const d=r.data||r;if(out)out.innerHTML='<div class="result-card" style="background:var(--panel2);padding:12px;border-radius:8px"><div style="font-size:12px;color:var(--muted);margin-bottom:6px">Librarian</div><div style="line-height:1.5">'+esc(d.summary||d.result||d.message||JSON.stringify(d))+'</div></div>';}catch(e){if(out)out.textContent='ERROR: '+e.message;}}
async function runModelSelector(){const out=$('modelOut');if(out)out.textContent='Loading...';try{const r=await j('/api/models');if(out)out.innerHTML='<div class="result-card" style="background:var(--panel2);padding:12px;border-radius:8px"><div style="font-size:12px;color:var(--muted);margin-bottom:6px">Models ('+r.length+')</div><div style="display:flex;flex-wrap:wrap;gap:6px">'+(Array.isArray(r)?r:[]).filter(m=>!/embed|bge/i.test(m)).map(m=>'<span class="badge">'+esc(m)+'</span>').join('')+'</div></div>';}catch(e){if(out)out.textContent='ERROR: '+e.message;}}
async function runRouterPanel(){const out=$('routerOut');if(out)out.textContent='Loading...';try{const r=await j('/api/panel/router/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input:'routing'})});const d=r.data||r;const panels=d.panels||[];const trace=d.routing_trace||[];if(out)out.innerHTML='<div class="result-card" style="background:var(--panel2);padding:12px;border-radius:8px"><div style="font-size:12px;color:var(--muted);margin-bottom:6px">Panels ('+panels.length+')</div><ul>'+panels.map(p=>'<li><b>'+esc(p.id)+'</b> <span style="color:var(--muted)">'+esc(p.name||'')+'</span></li>').join('')+'</ul><div style="font-size:12px;color:var(--muted);margin:8px 0 6px">Routing trace ('+trace.length+')</div><ul>'+trace.map(t=>'<li>'+esc(JSON.stringify(t))+'</li>').join('')+'</ul></div>';}catch(e){if(out)out.textContent='ERROR: '+e.message;}}
async function runPromptOptimizer(){const v=(($('poInput')&&$('poInput').value.trim())||($('panelInput')&&$('panelInput').value.trim())||'');const out=$('poOut');if(out)out.textContent='Optimizing...';try{const r=await j('/api/panel/prompt_optimizer/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input:v,prompt:v,target_panel:'search_panel'})});const d=r.data||r;if(out)out.innerHTML='<div class="result-card" style="background:var(--panel2);padding:12px;border-radius:8px"><div style="font-size:12px;color:var(--muted);margin-bottom:6px">Optimized prompt</div><div style="line-height:1.5">'+esc(d.optimized_query||d.optimized_prompt||d.result||JSON.stringify(d))+'</div></div>';}catch(e){if(out)out.textContent='ERROR: '+e.message;}}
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
  alert('Model changed to '+m);
}
async function savePanelCode(id){ return savePanelCodeImpl(id); }
async function savePanelCodeRetry(){;}
function usePanel(id){
  $('inp').value='Use the '+id+' panel: ';
  $('inp').focus();
}
function addBubble(text,cls,meta){
  const b=document.createElement('div');b.className='bubble '+cls;
  if(meta){const m=document.createElement('div');m.className='meta';m.textContent=meta;b.appendChild(m);}
  const t=document.createElement('div');t.textContent=text;b.appendChild(t);
  $('messages').appendChild(b);$('messages').scrollTop=$('messages').scrollHeight;
}

async function setChatModel(m){ window._chatModel=m; await j('/api/chat/model',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:m})}); }
async function changeChatModel(){ const m=$('chatModel').value; await setChatModel(m); $('curChatModel').textContent=m; alert('Chat model changed to '+m); }
async function populateChatModel(){}
async function send(){
  const v=$('inp').value.trim();if(!v)return;
  addBubble(v,'user');$('inp').value='';
  const btn=$('sendbtn');btn.disabled=true;btn.innerHTML='<span class="spinner"></span>';
  const status=$('status');status.textContent='Working…';status.className='status';
  let final=null;
  try{
    const cm=$('chatModel');
    const m=cm?cm.value:(window._chatModel||'');
    const res=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input:v,model:m})});
    const reader=res.body.getReader();const dec=new TextDecoder();let buf='';
    while(true){
      const {value,done}=await reader.read();if(done)break;
      buf+=dec.decode(value,{stream:true});
      const parts=buf.split('\n\n');buf=parts.pop();
      for(const p of parts){
        const lines=p.split('\n');let ev='message',data='';
        for(const l of lines){if(l.startsWith('event:'))ev=l.slice(6).trim();if(l.startsWith('data:'))data=l.slice(5).trim();}
        if(!data)continue;
        const obj=JSON.parse(data);
        if(ev==='status'){status.textContent=obj.message||obj.stage;}
        if(ev==='result'){final=obj;}
        if(ev==='error'){status.textContent=obj.error;status.className='status err';}
      }
    }
    if(final){
      addBubble(final.final_answer||'(no answer)','assist','');
      if(final.memory_candidate){
        const m=final.memory_candidate;
        const state=m.already_recorded?'already has a matching record':'candidate created';
        addBubble('Memory '+state+' ('+m.type+'). It stays out of normal recall until you confirm it in the Memory panel. ID: '+m.id,'assist','Memory review');
      } else if(final.memory_capture_error){
        addBubble('The folio was saved, but the memory candidate could not be recorded: '+final.memory_capture_error,'assist','Memory review');
      }
      const chain=document.createElement('div');chain.className='chain';
      chain.innerHTML='<div class="chain-title" style="display:flex;justify-content:space-between;align-items:center"><span>Pipeline · '+(final.steps_count||0)+' steps</span><a href="#" onclick="viewEntry(\''+esc(final.entry_id)+'\');return false;" style="color:var(--accent);font-size:11px;text-transform:none">📄 View Markdown Folio</a></div><div class="chain-nodes"></div>';
      const nodes=chain.querySelector('.chain-nodes');
      (final.panel_trace||[]).forEach((x,i,arr)=>{
        const n=document.createElement('div');n.className='chain-node';
        const inStr=x.input_data?JSON.stringify(x.input_data,null,2):'';
        const outStr=x.output_data?JSON.stringify(x.output_data,null,2):'';
        let badge='';
        if(x.panel==='AutonomousRouter') badge='<span class="badge" style="background:#2a2b3d;color:#7aa2ff;margin-left:auto">🧭 Router</span>';
        else if(x.panel==='prompt_optimizer') {
          const mCount=(x.output_data&&x.output_data.injected_memory)?x.output_data.injected_memory.length:0;
          badge='<span class="badge" style="background:#1e3a2f;color:#3dd68c;margin-left:auto">🧠 '+mCount+' injected</span>';
        }
        n.innerHTML='<div class="cn-head"><span class="cn-idx">'+(i+1)+'</span><b>'+esc(x.panel||'')+'</b>'+badge+'</div>'
          +'<div class="cn-fn">'+esc(x.functioning||'')+'</div>'
          +(inStr?'<details class="cn-out"><summary style="cursor:pointer;color:var(--muted);font-size:10px">input</summary><pre>'+esc(inStr.slice(0,1200))+'</pre></details>':'')
          +(outStr?'<details class="cn-out"><summary style="cursor:pointer;color:var(--muted);font-size:10px">output</summary><pre>'+esc(outStr.slice(0,1200))+'</pre></details>':'');
        nodes.appendChild(n);
        if(i<arr.length-1){const a=document.createElement('div');a.className='chain-arrow';a.textContent='→';nodes.appendChild(a);}
      });
      $('folio').innerHTML='';
      $('folio').appendChild(chain);
      status.textContent='Done · '+ (final.steps_count||0)+' steps';status.className='status ok';
    }
  }catch(e){status.textContent=e.message;status.className='status err';}
  finally{btn.disabled=false;btn.textContent='Send';loadMemory();}
}

async function loadMemory(){ const el=document.getElementById('memory'); if(!el) return; try { const d=await j('/api/memory'); el.textContent=JSON.stringify(d,null,2).slice(0,3000);}catch(e){el.textContent='ERR: '+e.message;} }


// --- Live activity polling for the selected panel ---
let _actPoll = null;
function _stopActivityPoll(){ if(_actPoll){ clearInterval(_actPoll); _actPoll=null; } }
async function loadPanelActivity(id){
  const el=$('activityLog'); const hist=$('runHistory'); const badge=$('panelLiveBadge');
  if(!el) return;
  let ev=[];
  try{
    const d=await j('/api/panel/'+encodeURIComponent(id)+'/activity');
    ev=d.events||[];
    if(badge && d.live){
      const st=d.live.status||'idle';
      badge.textContent=st;
      badge.style.color=st==='running'?'var(--accent2)':(st==='error'?'var(--err)':'var(--ok)');
    }
    el.innerHTML = ev.length? ev.map(e=>'<div style="padding:6px;border-bottom:1px solid var(--border)">'
      +'<b>'+esc(e.caller||'direct')+'</b> · '+esc(e.status)+' · '+esc((e.duration_ms||0)+'ms')+' · '+esc(e.ts)
      +'<div style="color:var(--muted)">in: '+esc(JSON.stringify(e.input||'').slice(0,140))+'</div>'
      +'<div style="color:var(--muted)">out: '+esc(JSON.stringify(e.output||'').slice(0,160))+'</div>'
      +'</div>').join('') : '<span style="color:var(--muted)">No runs yet — use the panel from chat or the Run button.</span>';
  }catch(e){ if(el) el.textContent='ERR: '+e.message; }
  if(hist){
    hist.innerHTML = ev.length? '<ul style="margin:0;padding-left:18px">'+ev.map(e=>'<li>'+esc(e.ts)+' · '+esc(e.caller||'direct')+' → '+esc(e.status)+'</li>').join('')+'</ul>' : 'No runs yet.';
  }
}
async function testPanelModel(id){
  const m = $('panelModel').value; const v=$('panelInput').value.trim();
  const out=$('modelTestOut'); if(out) out.textContent='Testing...';
  try{
    const r=await j('/api/panel/'+encodeURIComponent(id)+'/test_model',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:m,input:v})});
    if(out) out.innerHTML='<div style="font-size:12px;color:var(--muted);margin-bottom:4px">'+esc(m)+' · '+esc((r.elapsed_ms||0)+'ms')+'</div>'+esc(r.response||r.error||'');
  }catch(e){ if(out) out.textContent='ERROR: '+e.message; }
}
async function comparePanelModels(pid){
  const v=$('panelInput').value.trim();
  const out=$('modelTestOut'); if(out) out.textContent='Testing all models...';
  try{
    const models=(await j('/api/models')).filter(m=>!/embed|bge/i.test(m));
    const res=await Promise.all(models.map(m=>j('/api/panel/'+encodeURIComponent(pid)+'/test_model',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:m,input:v})}));
    const rows=res.map((r,i)=>'<tr><td style="padding:4px 6px"><b>'+esc(models[i])+'</b></td><td style="padding:4px 6px;white-space:pre-wrap">'+esc(r.response||r.error||'')+'</td><td style="padding:4px 6px">'+esc((r.elapsed_ms||0)+'ms')+'</td></tr>').join('');
    if(out) out.innerHTML='<table style="width:100%;border-collapse:collapse"><thead><tr><th align="left">model</th><th align="left">response</th><th>time</th></tr></thead><tbody>'+rows+'</tbody></table>';
  }catch(e){ if(out) out.textContent='ERROR: '+e.message; }
}
async function savePanelCodeImpl(id){
  const code=$('panelCodeEditor').value;
  const boxOut=$('panelCodeOut'); if(boxOut) boxOut.textContent='Applying...';
  try{
    const r=await j('/api/panel/'+encodeURIComponent(id)+'/code',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code:code})});
    if(r.applied){ if(boxOut) boxOut.textContent='Hot-reloaded live · next run uses new code'; }
    else { if(boxOut) boxOut.textContent='Saved only: '+(r.error||r.note||''); }
  }catch(e){ if(boxOut) boxOut.textContent='ERROR: '+e.message; }
}
// bind global alias for onclick use
window.loadPanelActivity=loadPanelActivity;
window.testPanelModel=testPanelModel;
window.savePanelCode=savePanelCodeImpl;
window.comparePanelModels=comparePanelModels;
// routing rules (router panel)
async function loadRoutingRules(){ const ed=$('routingRules'); if(!ed) return;
  try{ const d=await j('/api/routing_rules'); ed.value=JSON.stringify(d.rules||d,null,2); }catch(e){}
}
async function applyRoutingRules(){ const ed=$('routingRules'); if(!ed) return;
  let parsed={}; try{ parsed=JSON.parse(ed.value); }catch(e){ alert('Invalid JSON'); return; }
  const rules=parsed.rules||parsed;
  const r=await j('/api/routing_rules',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({rules:rules})});
  alert(r.ok?'Routing rules applied':(r.error||'Failed'));
  await loadRoutingRules();
}
// activity poll on panel change is started in selectPanel
loadHealth();loadPanels();selectPanel('chat');
</script>
</body></html>"""

import json as _json, os as _os
_CHAT_MODEL_FILE = os.path.join(os.path.dirname(__file__), "config", "chat_model.json")

def _load_chat_model():
    try:
        with open(_CHAT_MODEL_FILE) as f:
            return _json.load(f).get("model")
    except Exception:
        return None

def _save_chat_model(m):
    try:
        os.makedirs(os.path.dirname(_CHAT_MODEL_FILE), exist_ok=True)
        with open(_CHAT_MODEL_FILE, "w") as f:
            _json.dump({"model": m}, f)
    except Exception:
        pass


app = FastAPI(title="The Library", version="1.0.0")
def _panels() -> list:
    return lib.list_panels()


def _entries() -> list:
    d = os.path.join(BASE, "library", "entries")
    return sorted((f.replace(".md", "") for f in os.listdir(d) if f.endswith(".md")), reverse=True)


# ------------------------------------------------------------------ routes
@app.get("/", response_class=HTMLResponse)
def index():
    return HTML


@app.get("/api/health")
def health():
    return {"status": "ok", "panels": len(_panels()), "entries": len(_entries())}


@app.get("/api/panels")
def api_panels():
    return _panels()


@app.post("/api/panels")
async def api_add_panel(req: Request):
    data = await req.json()
    pid = data.get("panel_id") or data.get("id")
    if not pid:
        return JSONResponse({"error": "panel_id required"}, status_code=400)
    name = data.get("name", pid)
    description = data.get("description", "")
    capabilities = data.get("capabilities", [])
    code = data.get("code")
    inst, err = lib.create_panel(pid, name=name, description=description, capabilities=capabilities, code=code)
    if inst:
        return {"ok": True, "panel_id": pid}
    return JSONResponse({"error": err or "Failed to create live panel"}, status_code=400)


@app.patch("/api/panels/{pid}")
async def api_modify_panel(pid: str, req: Request):
    data = await req.json()
    ok = lib.modify_panel(pid, **data)
    return {"ok": bool(ok)}


@app.delete("/api/panels/{pid}")
def api_remove_panel(pid: str):
    ok = lib.remove_panel(pid)
    return {"ok": bool(ok)}


@app.get("/api/records/flow")
def api_records_flow():
    rec = lib.panel_registry.get("records")
    if rec:
        return rec.execute({"action": "flow"}).get("data", {})
    return {}


@app.get("/api/records/detail/{eid}")
def api_records_detail(eid: str):
    rec = lib.panel_registry.get("records")
    if rec:
        return rec.execute({"action": "read", "folio_id": eid}).get("data", {})
    content = lib.read_entry(eid)
    return {"folio_id": eid, "content": content}


@app.get("/api/entries")
def api_entries():
    return _entries()


@app.get("/api/entry/{eid}")
def api_entry(eid: str):
    content = lib.read_entry(eid)
    if content is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    return {"id": eid, "content": content}


@app.get("/api/memory")
def api_memory():
    try:
        return {"summary": lib.get_memory_summary(), "status": lib.get_memory_status()}
    except Exception as e:
        return {"error": str(e)}


@app.post("/api/chat")
async def api_chat(req: Request):
    data = await req.json()
    prompt = (data.get("input") or "").strip()
    model = data.get("model") or getattr(lib, "chat_model", None)
    if not prompt:
        return JSONResponse({"error": "empty input"}, status_code=400)

    def gen():
        yield "event: status\ndata: " + json.dumps({"stage": "opened", "message": "Opening folio..."}) + "\n\n"
        time.sleep(0.05)
        try:
            res = lib.process_input("GUI_Session", prompt, model=model)
            yield "event: result\ndata: " + json.dumps(res, default=str) + "\n\n"
        except Exception as e:
            yield "event: error\ndata: " + json.dumps({"error": str(e)}) + "\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/api/chat/model")
def api_chat_model_get():
    m = _load_chat_model() or getattr(lib, "chat_model", None) or default_model()
    if compatible_base_url() and (os.environ.get("LIBRARY_OPENAI_COMPATIBLE_MODEL") or m not in list_models()):
        m = default_model()
    lib.chat_model = m
    return {"model": m}

@app.post("/api/chat/model")
async def api_chat_model_set(req: Request):
    data = await req.json()
    m = data.get("model", getattr(lib, "chat_model", None) or default_model())
    pinned_model = os.environ.get("LIBRARY_OPENAI_COMPATIBLE_MODEL", "").strip()
    if compatible_base_url() and pinned_model and m != pinned_model:
        return JSONResponse({"error": "Model selection is pinned by LIBRARY_OPENAI_COMPATIBLE_MODEL."}, status_code=400)
    if compatible_base_url() and m not in list_models() and m != default_model():
        return JSONResponse({"error": "Model is not available from the configured provider."}, status_code=400)
    lib.chat_model = m
    _save_chat_model(m)
    return {"ok": True, "model": lib.chat_model}

@app.post("/api/panel/{pid}/run")
async def api_run_panel(pid: str, req: Request):
    data = await req.json()
    panel = lib.panel_registry.get(pid)
    if not panel:
        return JSONResponse({"error": "unknown panel"}, status_code=404)
    # Build input payload based on panel and retain all custom fields
    payload = dict(data)
    inp = data.get("input", "")
    if isinstance(inp, str) and inp.strip().startswith("{") and "action" not in payload:
        try:
            parsed_inp = json.loads(inp)
            if isinstance(parsed_inp, dict):
                payload.update(parsed_inp)
        except Exception:
            pass
    model = data.get("model")
    if pid == "code_runner" and "code" not in payload:
        payload["code"] = inp
    elif pid == "file_manager":
        if "action" not in payload:
            payload["action"] = "list"
        if "path" not in payload:
            payload["path"] = inp or "."
    elif pid == "web_reader" and "url" not in payload:
        payload["url"] = inp
    elif pid == "search_panel" and "query" not in payload:
        payload["query"] = inp
    elif pid == "computer_use" and "action" not in payload:
        payload["action"] = inp or "system_info"
    elif pid == "prompt_optimizer" and "prompt" not in payload:
        payload["prompt"] = inp
        payload.setdefault("target_panel", "search_panel")
    elif pid == "terminal" and "command" not in payload:
        payload["command"] = inp
    elif pid == "memory" and "action" not in payload:
        payload["action"] = "recall" if inp else "status"
        if inp and "query" not in payload:
            payload["query"] = inp
    elif pid == "records" and "action" not in payload:
        payload["action"] = "read" if inp else "list"
        if inp and "folio_id" not in payload:
            payload["folio_id"] = inp
    elif pid == "librarian" and "action" not in payload:
        payload["action"] = inp if inp in ("consolidate", "prepare_lora", "status") else "consolidate"
    elif pid == "self_modifier" and "action" not in payload:
        payload["action"] = "list_source"
        if inp:
            payload["query"] = inp
    if model:
        payload["model"] = model
    import time as _t, activity
    activity.set_live(pid, "running")
    _ts = _t.time()
    try:
        res = panel.execute(payload, context={"caller": "gui"})
        return res
    except Exception as e:
        _dur = int((_t.time()-_ts)*1000)
        activity.log_run(pid, "gui", payload, str(e), _dur, "error")
        return JSONResponse({"error": str(e)}, status_code=500)
    finally:
        activity.set_live(pid, "idle")

@app.get("/api/activity/state")
def api_activity_state():
    import activity
    return activity.get_state()

@app.get("/api/activity/{pid}")
def api_activity_recent(pid: str, limit: int = 50):
    import activity
    return {"panel": pid, "runs": activity.recent(pid, limit=limit), "state": activity.get_state(pid)}

@app.get("/api/models")
def api_models():
    return list_models()

@app.get("/api/panel/{pid}/code")
def api_panel_code(pid: str):
    import hot_panels
    live = hot_panels.read_source(pid)
    if live is not None:
        return {"code": live, "live": True}
    src = open(os.path.join(BASE, "panels.py")).read()
    import re as _re
    for cm in _re.finditer(r"class (\w+)(?:\([^)]*\))?:\n.*?panel_id=['\"]" + _re.escape(pid) + r"['\"].*?(?=\nclass |\Z)", src, _re.S):
        cls_name = cm.group(1)
        cls_src = cm.group(0).rstrip()
        panel_obj = lib.panel_registry.get(pid)
        if cls_name in ("LibrarianPanel", "RecordsPanel", "MemoryPanel"):
            ctor = f"{cls_name}(memory, gateway)"
        elif cls_name == "RouterPanel":
            ctor = f"{cls_name}(registry, gateway)"
        elif cls_name == "ModelSelectionPanel":
            ctor = f"{cls_name}(registry)"
        elif cls_name == "PromptOptimizerPanel":
            ctor = f"{cls_name}(registry, gateway, memory=memory)"
        else:
            ctor = f"{cls_name}(registry, gateway)"
        wrapped = (
            "from typing import Any, Dict, List, Optional, Callable, Tuple\n"
            "from panels import BasePanel, ModelRegistry, ToolGateway\n"
            "from model_defaults import default_model, role_model\n"
            "import os, json, re, datetime\n\n\n"
            f"{cls_src}\n\n\n"
            "def build(registry, gateway, memory, panel_id):\n"
            f"    return {ctor}\n"
        )
        return {"code": wrapped, "live": False}
    panel_obj = lib.panel_registry.get(pid)
    p_name = getattr(panel_obj, "name", pid)
    p_desc = getattr(panel_obj, "description", "")
    p_caps = getattr(panel_obj, "capabilities", [])
    return {"code": hot_panels.template(pid, p_name, p_desc, p_caps), "live": False}

@app.post("/api/panel/{pid}/code")
async def api_panel_code_save(pid: str, req: Request):
    data = await req.json()
    code = data.get("code", "")
    apply = bool(data.get("apply", True))
    if not code:
        return JSONResponse({"error": "code required"}, status_code=400)
    try:
        compile(code, "<live>", "exec")
    except SyntaxError as e:
        return JSONResponse({"error": f"SyntaxError at line {e.lineno}: {e.msg}"}, status_code=400)
    inst, err = None, None
    if apply:
        try:
            import hot_panels
            old = lib.panel_registry.get(pid)
            ctx = {"registry": lib.panel_registry.model_registry, "gateway": lib.gateway,
                   "memory": lib.memory, "_rm": None}
            inst, err = hot_panels.apply(pid, code, ctx)
        except Exception as e:
            err = str(e)
    import hot_panels as _hp
    try:
        _hp.os.makedirs(_hp.os.path.dirname(_hp.live_path(pid)), exist_ok=True)
        with open(_hp.live_path(pid), "w", encoding="utf-8") as f:
            f.write(code)
    except Exception as e:
        err = (err or "") + f"\nSave error: {e}"
    if inst is not None:
        old = lib.panel_registry.get(pid)
        old_model = getattr(old, "model_name", None) if old else None
        lib.panel_registry._panels[pid] = inst
        for cap in getattr(inst, "capabilities", []):
            lib.gateway.grant_permission(pid, cap)
        if old_model is not None and hasattr(inst, "model_name"):
            inst.model_name = old_model
    return {"ok": err is None and inst is not None, "applied": inst is not None,
            "error": err,
            "note": ("Hot-reloaded live" if inst is not None
                     else ("Saved (compile OK) - APPLY ERROR: " + (err or "")))}
@app.get("/api/panel/{pid}/model")
def api_panel_model_get(pid: str):
    panel = lib.panel_registry.get(pid)
    if not panel:
        return JSONResponse({"error": "unknown panel"}, status_code=404)
    return {"model": getattr(panel, "model_name", None)}

@app.post("/api/panel/{pid}/model")
async def api_panel_model_set(pid: str, req: Request):
    data = await req.json()
    panel = lib.panel_registry.get(pid)
    if not panel:
        return JSONResponse({"error": "unknown panel"}, status_code=404)
    model = data.get("model")
    if model:
        panel.modify(model_name=model)
        try:
            import json as _j, os as _o
            _f = os.path.join(BASE, "config", "panel_models.json")
            _saved = {}
            if _o.path.exists(_f):
                with open(_f) as fh:
                    _saved = _j.load(fh)
            _saved[pid] = model
            _o.makedirs(_o.path.dirname(_f), exist_ok=True)
            with open(_f, "w") as fh:
                _j.dump(_saved, fh)
        except Exception:
            pass
    return {"ok": True, "model": getattr(panel, "model_name", None)}
@app.get("/api/panel/{pid}/activity")
def api_panel_activity(pid: str, limit: int = 50):
    import activity
    return {"events": activity.recent(pid, limit), "live": activity.get_state(pid)}


@app.post("/api/routing_rules")
async def api_routing_rules_set(req: Request):
    import json as _j
    data = await req.json()
    rules = data.get("rules") if isinstance(data, dict) and isinstance(data.get("rules"), dict) else data
    if not isinstance(rules, dict):
        return JSONResponse({"error": "rules must be a JSON object"}, status_code=400)
    try:
        os.makedirs(os.path.join(BASE, "config"), exist_ok=True)
        with open(os.path.join(BASE, "config", "routing_rules.json"), "w") as f:
            _j.dump({"rules": rules}, f, indent=2)
        lib.router.reload_routing_rules()
        return {"ok": True, "rules": lib.router.routing_rules}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.get("/api/routing_rules")
def api_routing_rules_get():
    p = os.path.join(BASE, "config", "routing_rules.json")
    if not os.path.exists(p):
        return {"rules": {}}
    try:
        with open(p) as f:
            return json.load(f)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.post("/api/panel/{pid}/test_model")
async def api_panel_test_model(pid: str, req: Request):
    data = await req.json()
    model = data.get("model")
    prompt = data.get("input") or data.get("prompt") or ""
    if not model:
        return JSONResponse({"error": "model required"}, status_code=400)
    import time as _t
    t0 = _t.time()
    result = lib.gateway.execute("library_core", "ai_completion", {
        "model": model, "prompt": f"Panel {pid} test: {prompt}",
        "temperature": 0.2, "num_predict": 200,
    })
    if "error" in result:
        return JSONResponse({"error": result["error"]}, status_code=500)
    return {"ok": True, "model": model, "response": result.get("response", ""),
            "elapsed_ms": int((_t.time() - t0) * 1000)}


if __name__ == "__main__":
    import threading, time, webbrowser
    gui_host = os.environ.get("LIBRARY_GUI_HOST", "127.0.0.1")
    if gui_host not in ("127.0.0.1", "localhost", "::1"):
        print(f"[Library] WARNING: GUI bound to {gui_host}. The panel API has no auth; "
              f"use a reverse proxy with login or keep it on localhost.")
    def _open():
        time.sleep(2)
        webbrowser.open("http://127.0.0.1:8765")
    threading.Thread(target=_open, daemon=True).start()
    import uvicorn
    uvicorn.run(app, host=gui_host, port=8765)


# ------------------------------------------------------------------ frontend

HTML = HTML