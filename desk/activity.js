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
    const res=await Promise.all(models.map(m=>j('/api/panel/'+encodeURIComponent(pid)+'/test_model',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:m,input:v})})));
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
