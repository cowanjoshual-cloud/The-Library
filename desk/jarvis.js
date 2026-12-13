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
    const r=await (mic && !muted ? liveReply(text,work) : post('',{input:text,work}))
    if(r.error)throw Error(r.error)
    addBubble(r.final_answer,'assist',r.job?'Jarvis · '+r.job.slice(0,6):'Jarvis')
    if(!r.spoken) say(r.final_answer)
    refreshDesk()
  } catch(e) { addBubble(e.message,'assist','Jarvis · Unable to respond') }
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
    appearance(s.appearance)
    $('status').textContent=s.phase+' · '+s.queue+' waiting · '+(s.idle?'Autonomy on':'Idle work paused')
    $('pauseWork').textContent=s.idle?'Pause idle work':'Resume idle work'
    $('mesh').textContent='Mesh · '+s.mesh
    if($('deskInfo'))$('deskInfo').textContent=(s.open_access?'Host account access':'Project access')+
      ' · Google '+s.jarvis+' · '+s.google.state+' · '+s.memory.documents+' documents · '+s.memory.chunks+' passages · '+s.provider
    renderJobs(s.jobs)
    for(const job of s.jobs){
      if(!job.result || seen.has(job.id))continue
      seen.add(job.id)
      localStorage.setItem('jarvis.seen',JSON.stringify([...seen].slice(-100)))
      const label=(job.owner==='idle'?'Librarian initiative':'Jarvis')+
        ' · '+job.status+' · '+job.id.slice(0,6)
      addBubble(job.result.final_answer,'assist',label)
      if(job.owner==='jarvis')say(job.result.final_answer)
    }
  }catch(e){$('status').textContent='Library offline · reconnecting'}
  finally{refreshing=false}
}
$('pauseWork').onclick=async()=>{
  if(lastState){await post('/idle',{paused:lastState.idle});refreshDesk()}
}
$('home').onclick=()=>selectPanel('chat')
$('panelsButton').onclick=()=>document.body.classList.toggle('showPanels')
refreshDesk()
setInterval(refreshDesk,1200)
loadHealth()
loadPanels()
selectPanel('chat')
