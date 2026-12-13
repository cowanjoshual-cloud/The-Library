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
