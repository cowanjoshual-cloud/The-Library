// Catalog display is read-only except for queuing another Librarian audit.
function appendText(parent,tag,text,cls=''){
  const node=document.createElement(tag)
  node.textContent=text
  node.className=cls
  parent.appendChild(node)
  return node
}
async function showCatalog(){
  const modal=$('catalog')
  if(!modal.open)modal.showModal()
  const snapshot=await j('/api/jarvis/models')
  const summary=$('modelSummary'),body=$('modelRows')
  summary.replaceChildren()
  body.replaceChildren()
  const time=t=>t?new Date(t*1000).toLocaleString():'Pending'
  appendText(summary,'p','Last inventory · '+time(snapshot.checked)+' · Next check · '+time(snapshot.next))
  for(const [role,model] of Object.entries(snapshot.assignments)){
    appendText(summary,'div',role+' → '+model,'assignment')
  }
  const chosen=Object.values(snapshot.assignments)
  const providers=new Set(chosen.map(id=>snapshot.models[id].provider))
  appendText(summary,'p',chosen.length
    ? new Set(chosen).size+' selected models across '+providers.size+' provider route'+(providers.size===1?'':'s')
    : 'Local execution while assignments are pending or unavailable.')
  if(Object.keys(snapshot.errors).length)appendText(summary,'p','Discovery errors · '+JSON.stringify(snapshot.errors))
  const rotation=snapshot.rotation
  if(rotation&&Object.keys(rotation.models||{}).length){
    const entries=Object.entries(rotation.models)
    const free=entries.filter(([,m])=>m.state==='candidate').length
    const assigned=Object.entries(rotation.assigned||{})
    appendText(summary,'p','Nvidia rotation family · '+free+' of '+entries.length+' free-route members'+
      (assigned.length?' · assigned: '+assigned.map(([r,t])=>r+' → '+rotation.models[t].model).join(', ')
                      :' · none assigned yet'))
  }
  for(const [id,m] of Object.entries(snapshot.models).sort()){
    const tr=document.createElement('tr')
    body.appendChild(tr)
    const label=appendText(tr,'td',m.provider)
    appendText(label,'div',m.model,'catalogModel')
    const state=appendText(tr,'td',m.error||m.state)
    if(m.rotating)appendText(state,'div','rotation family')
    if(m.retry>Date.now()/1000)appendText(state,'div','Retry after '+time(m.retry))
    const detail=appendText(tr,'td',m.tested?m.passes.length+'/5 · '+m.ms+' ms':'—')
    if(m.tested){
      appendText(detail,'div',m.passes.join(', '))
      detail.title='Tested '+time(m.tested)+' · Panel calls '+(m.uses||0)
    }
    const quota=appendText(tr,'td',m.limits)
    if(m.daily!==undefined)appendText(quota,'div',m.remaining+' / '+m.daily+' left')
    for(const [k,v] of Object.entries(m.observed||{}))appendText(quota,'div',k+' '+v)
    if(m.source.startsWith('https://')){
      const link=appendText(quota,'a','Source')
      link.href=m.source
      link.target='_blank'
      link.rel='noreferrer'
    }
  }
}
$('showModels').onclick=showCatalog
$('modelReload').onclick=showCatalog
$('modelAudit').onclick=async()=>{
  const res=await post('/models',{})
  $('modelAction').textContent=res.final_answer||res.error
}
