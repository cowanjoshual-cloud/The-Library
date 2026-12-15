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
      +'<button class="btn" onclick="runCustomPanel(\''+escJs(id)+'\')">▶ Execute</button></div>'
      +'<pre id="customPanelOut" style="background:var(--panel2);border:1px solid var(--border);padding:10px;border-radius:8px;max-height:240px;overflow:auto;margin:0;white-space:pre-wrap">—</pre>';
  }
}
