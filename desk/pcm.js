class Microphone extends AudioWorkletProcessor {
  constructor() {
    super()
    this.pcm = new Int16Array(1600)
    this.index = 0
  }
  process(inputs) {
    const channel = inputs[0]?.[0]
    if (!channel) return true
    for (const sample of channel) {
      this.pcm[this.index++] = Math.round(Math.max(-1, Math.min(1, sample)) * 32767)
      if (this.index === this.pcm.length) {
        this.port.postMessage(this.pcm)
        this.index = 0
      }
    }
    return true
  }
}
registerProcessor('microphone', Microphone)
