// Stream Gemini audio as it arrives. The microphone is gated during playback.
const liveAudio=new Set()
let nextFrame=0
function stopLiveAudio(){
  for(const node of liveAudio)node.stop()
  liveAudio.clear()
  nextFrame=0
}
function liveReply(input,work){
  const id=generation
  let spoken=false
  return new Promise((resolve,reject)=>{
    const wsProto=location.protocol==='https:'?'wss://':'ws://'
    const ws=new WebSocket(wsProto+location.host+'/api/concierge/talk')
    ws.onopen=()=>ws.send(JSON.stringify({input,work}))
    ws.onclose=()=>reject(Error('Voice disconnected'))
    ws.onmessage=e=>{
      const data=JSON.parse(e.data)
      if(!data.pcm){resolve({...data,spoken});return}
      if(muted||!mic||id!==generation)return
      const raw=Uint8Array.from(atob(data.pcm),c=>c.charCodeAt(0))
      const samples=new Int16Array(raw.buffer)
      const buffer=audioCtx.createBuffer(1,samples.length,24000)
      buffer.copyToChannel(Float32Array.from(samples,v=>v/32768),0)
      const node=audioCtx.createBufferSource()
      node.buffer=buffer
      node.connect(audioCtx.destination)
      liveAudio.add(node)
      node.onended=()=>liveAudio.delete(node)
      const at=Math.max(nextFrame,audioCtx.currentTime+.025)
      node.start(at)
      nextFrame=at+buffer.duration
      spoken=true
    }
  })
}
