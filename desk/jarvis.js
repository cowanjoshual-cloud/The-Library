let lastState, seen = new Set(JSON.parse(localStorage.getItem('jarvis.seen')||'[]'))
function post(url, data){
  return j('/api/jarvis'+url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})
}
function send(work=false){
  const text=$('inp').value.trim()
  if(!text)return
  $('inp').value=''
  sendJarvis(text,work)
}
async function sendJarvis(text, work) {
  addBubble(text,'user')
  $('inp').focus()
  try {
    const r=await (mic && !muted ? liveReply(text,work) : (work ? post('',{input:text,work:true}) : post('/chat',{input:text})))
    if(r.error)throw Error(r.error)
    const label=r.job?'Concierge · '+r.job.slice(0,6):['Concierge',r.model,r.difficulty].filter(Boolean).join(' · ')
    addBubble(r.final_answer,'assist',label,r.toolActions)
    if(!r.spoken) say(r.final_answer)
    refreshDesk()
    if(window.loadLibrarianWorkshop) loadLibrarianWorkshop()
  } catch(e) { addBubble(e.message,'assist','Concierge · Unable to respond') }
}
async function loadJarvisHistory(){
  try{
    const d=await j('/api/jarvis/chat')
    const box=$('messages')
    if(box && Array.isArray(d.history) && d.history.length){
      box.replaceChildren()
      for(const m of d.history){
        addBubble(m.text,m.role==='user'?'user':'assist',m.role==='user'?null:[m.sender||'Concierge',m.model,m.difficulty].filter(Boolean).join(' · '),m.toolActions)
      }
    }
  }catch{}
}
async function loadLibrarianWorkshop(){
  const log=$('libWorkshopLog'), vbox=$('libWorkshopVerif')
  if(!log && !vbox) return
  try{
    const d=await j('/api/librarian/chat')
    if(log){
      log.replaceChildren()
      const hist=Array.isArray(d.history)?d.history:[]
      if(!hist.length){
        const el=document.createElement('div');el.style.cssText='font-size:12px;color:var(--muted)';
        el.textContent=`The Librarian is ready on ${d.model}.`;
        log.appendChild(el)
      }else{
        for(const m of hist){
          const row=document.createElement('div');
          row.className='bubble '+(m.role==='user'?'user':'assist');
          row.style.maxWidth='100%';
          const meta=document.createElement('div');meta.className='meta';meta.textContent=(m.role==='user'?'You':(m.sender||'The Librarian'))+(m.model?' · '+m.model:'');
          const txt=document.createElement('div');txt.textContent=m.text||'';
          row.append(meta,txt);log.appendChild(row)
        }
      }
      log.scrollTop=log.scrollHeight
    }
    if(vbox){
      vbox.replaceChildren()
      const items=(d.verifications||[]).slice().reverse()
      if(!items.length){
        const el=document.createElement('div');el.style.cssText='font-size:12px;color:var(--muted)';
        el.textContent='No pending code verifications from the Concierge.';
        vbox.appendChild(el)
      }else{
        for(const v of items){
          const card=document.createElement('div');
          card.className='workItem';
          const hdr=document.createElement('span');
          hdr.textContent=`${v.kind||'task'} · ${v.status}`;
          const title=document.createElement('div');title.style.fontWeight='600';title.textContent=v.title||v.task||v.id;
          card.append(hdr,title);
          if(v.proposedCode){
            const pre=document.createElement('pre');
            pre.style.cssText='margin:6px 0;padding:6px;background:var(--bg);border-radius:6px;font-size:11px;max-height:90px;overflow:auto;white-space:pre-wrap';
            pre.textContent=v.proposedCode.slice(0,500);
            card.appendChild(pre);
          }
          if(v.status==='pending'){
            const row=document.createElement('div');row.style.cssText='display:flex;gap:6px;margin-top:6px;flex-wrap:wrap';
            const b1=document.createElement('button');b1.className='btn';b1.style.cssText='padding:5px 8px;font-size:11px';b1.textContent='Librarian Verify';
            b1.onclick=()=>decideWorkshopVerif(v.id,'review');
            const b2=document.createElement('button');b2.className='btn ghost';b2.style.cssText='padding:5px 8px;font-size:11px';b2.textContent='Approve';
            b2.onclick=()=>decideWorkshopVerif(v.id,'accepted');
            const b3=document.createElement('button');b3.className='btn ghost';b3.style.cssText='padding:5px 8px;font-size:11px';b3.textContent='Reject';
            b3.onclick=()=>decideWorkshopVerif(v.id,'rejected');
            row.append(b1,b2,b3);card.appendChild(row);
          }
          vbox.appendChild(card)
        }
      }
    }
  }catch{}
}
async function sendLibrarianWorkshop(){
  const inp=$('libWorkshopInput');if(!inp)return
  const text=inp.value.trim();if(!text)return
  inp.value=''
  try{
    await j('/api/librarian/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input:text})})
    await loadLibrarianWorkshop()
  }catch{}
}
async function decideWorkshopVerif(vid, mode){
  if(mode==='review'){
    await j('/api/verification/'+encodeURIComponent(vid)+'/librarian-review',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})
  }else{
    await j('/api/verification/'+encodeURIComponent(vid)+'/decide',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({verdict:mode})})
  }
  await loadLibrarianWorkshop()
  await loadPanels()
}
function appearance(config){
  for(const [key,value] of Object.entries(config)){
    const property=key==='background'?'bg':key
    document.documentElement.style.setProperty('--'+property,typeof value==='number'?value+'px':value)
  }
}
function renderJobs(jobs){
  const list=$('workList')
  if(!list)return
  list.replaceChildren()
  for(const job of [...jobs].reverse().slice(0,12)){
    const btn=document.createElement('button')
    btn.className='workItem'
    const label=document.createElement('span')
    label.textContent=(job.owner==='idle'?'Initiative':job.owner)+' · '+job.status
    btn.append(label,document.createTextNode(job.payload.text.slice(0,110)))
    btn.onclick=()=>{
      if(job.result?.entry_id)viewEntry(job.result.entry_id)
      else addBubble(job.result?.final_answer||job.payload.text,'assist',job.status)
    }
    list.appendChild(btn)
  }
}
let refreshing=false
async function refreshDesk(){
  if(refreshing)return
  refreshing=true
  try{
    const s=await j('/api/jarvis/status')
    lastState=s
    window.lastState=s
    appearance(s.appearance)
    $('status').textContent=s.phase+' · Router: '+s.jarvis+' · Librarian: '+s.librarian
    $('pauseWork').textContent=s.idle?'Pause idle work':'Resume idle work'
    $('mesh').textContent='Mesh · '+s.mesh
    if($('deskInfo'))$('deskInfo').textContent=(s.open_access?'Host account access':'Project access')+
      ' · Concierge Router '+(s.concierge||s.jarvis)+' · '+s.google.state+' · Librarian '+s.librarian+' · '+s.verification.pending+' verification(s)'
    renderJobs(s.jobs)
    for(const job of s.jobs){
      if(!job.result || seen.has(job.id))continue
      seen.add(job.id)
      localStorage.setItem('jarvis.seen',JSON.stringify([...seen].slice(-100)))
      const label=(job.owner==='idle'?'Librarian initiative':'Concierge')+
        ' · '+job.status+' · '+job.id.slice(0,6)
      addBubble(job.result.final_answer,'assist',label)
      if(job.owner==='concierge'||job.owner==='jarvis')say(job.result.final_answer)
    }
  }catch(e){$('status').textContent='Library offline · reconnecting'}
  finally{refreshing=false}
}
$('pauseWork').onclick=async()=>{
  if(lastState){await post('/idle',{paused:lastState.idle});refreshDesk()}
}
$('home').onclick=()=>selectPanel('chat')
$('panelsButton').onclick=()=>document.body.classList.toggle('showPanels')
if(window.LibrarySetup){
  window.LibrarySetup.init({ onComplete:()=>{ refreshDesk(); selectPanel('chat'); } })
}
loadJarvisHistory()
refreshDesk()
setInterval(refreshDesk,1500)
loadHealth()
loadPanels()
selectPanel('chat')
