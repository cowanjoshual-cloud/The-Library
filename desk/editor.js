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
