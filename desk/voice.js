// User-initiated streaming microphone, local playback, independent mute and stop.
const byId = (id) => document.getElementById(id);
let mic, stream, audioCtx, socket, playback, generation = 0
let speaking = false, muted = false, chain = Promise.resolve()
function silence(){
  generation++
  stopLiveAudio()
  if(playback){ playback.pause(); playback.onended?.() }
  speaking=false
}
function say(text) {
  if (!mic || muted || !text) return
  const id=generation
  const chunks=text.slice(0,1200).match(/[^.!?\n]+[.!?]?/g)||[]
  for(const chunk of chunks) {
    if(!chunk.trim())continue
    chain=chain.then(async()=>{
      if(!mic||muted||id!==generation)return
      const response=await fetch('/api/concierge/speech',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({text:chunk})})
      if(!response.ok) throw Error('Voice playback unavailable')
      const blob=await response.blob()
      if(!mic||muted||id!==generation)return
      const url=URL.createObjectURL(blob)
      speaking=true
      try {
        playback=new Audio(url)
        await new Promise((ok,fail)=>{playback.onended=ok; playback.onerror=fail; playback.play().catch(fail)})
      } finally { speaking=false; URL.revokeObjectURL(url); playback=null }
    }).catch(()=>{byId('heard').textContent='Speech playback failed. Check browser audio permissions.'})
  }
}
function stopVoice() {
  mic=false
  silence()
  stream?.getTracks().forEach(t=>t.stop())
  if(audioCtx && audioCtx.state!=='closed')audioCtx.close()
  if(socket && socket.readyState<2)socket.close()
  byId('listen').textContent='Voice'
  byId('listen').setAttribute('aria-pressed','false')
  byId('heard').textContent=''
  byId('quiet').hidden=true
}
async function toggleVoice(){
  if(mic){stopVoice();return}
  try {
    mic=true
    byId('listen').textContent='Stop voice'
    byId('listen').setAttribute('aria-pressed','true')
    byId('heard').textContent='Starting local speech…'
    byId('quiet').hidden=false
    stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true}})
    if(!mic){stopVoice();return}
    audioCtx=new AudioContext({sampleRate:16000})
    await audioCtx.resume()
    await audioCtx.audioWorklet.addModule('/desk/pcm.js')
    const source=audioCtx.createMediaStreamSource(stream)
    const node=new AudioWorkletNode(audioCtx,'microphone')
    const wsProto=location.protocol==='https:'?'wss://':'ws://'
    socket=new WebSocket(wsProto+location.host+'/api/concierge/listen')
    socket.onmessage=e=>{
      const data=JSON.parse(e.data)
      if(data.ready) {
        byId('heard').textContent='Listening'
        source.connect(node);node.connect(audioCtx.destination)
        node.port.onmessage=event=>{
          if(socket.readyState===1)socket.send((speaking||liveAudio.size)?new Int16Array(1600):event.data)
        }
      } else if(data.text?.trim()){
        byId('heard').textContent='Listening'
        sendJarvis(data.text.trim(), typeof libraryVoiceWork==='function' && libraryVoiceWork())
      } else byId('heard').textContent=data.partial||'Listening'
    }
    socket.onclose=()=>{if(mic){stopVoice();byId('heard').textContent='Speech disconnected.'}}
  } catch(e) { stopVoice(); byId('heard').textContent=e.message }
}
byId('listen').onclick=toggleVoice
byId('quiet').onclick=()=>{silence();muted=!muted;byId('quiet').textContent=muted?'Unmute':'Mute'}
window.addEventListener('pagehide',stopVoice)
