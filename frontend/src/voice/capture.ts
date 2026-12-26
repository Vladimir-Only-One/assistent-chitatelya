export interface Capture {
  stop: () => Blob
  discard: () => void
}

export function wavBlob(chunks: Float32Array[], rate: number): Blob {
  const count = chunks.reduce((n, c) => n + c.length, 0)
  const buffer = new ArrayBuffer(44 + count * 2)
  const view = new DataView(buffer)
  const write = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i++) view.setUint8(offset + i, text.charCodeAt(i))
  }
  write(0, 'RIFF'); view.setUint32(4, 36 + count * 2, true); write(8, 'WAVE')
  write(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true)
  view.setUint16(22, 1, true); view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true)
  view.setUint16(32, 2, true); view.setUint16(34, 16, true); write(36, 'data')
  view.setUint32(40, count * 2, true)
  let pos = 44
  for (const chunk of chunks) for (const sample of chunk) {
    const value = Math.max(-1, Math.min(1, sample))
    view.setInt16(pos, value < 0 ? value * 32768 : value * 32767, true); pos += 2
  }
  return new Blob([buffer], { type: 'audio/wav' })
}

export async function startCapture(maxSeconds: number, maxBytes: number, limit: () => void, signal?: AbortSignal): Promise<Capture> {
  if (!navigator.mediaDevices?.getUserMedia || typeof AudioContext === 'undefined')
    throw new Error('Микрофон недоступен в этом браузере.')
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 }, video: false })
  if (signal?.aborted) {
    stream.getTracks().forEach(track => track.stop())
    throw new DOMException('Запись отменена.', 'AbortError')
  }
  let context: AudioContext | undefined
  let node: AudioWorkletNode | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  let closed = false
  const chunks: Float32Array[] = []
  function release() {
    if (closed) return
    closed = true
    signal?.removeEventListener('abort', release)
    clearTimeout(timer)
    if (node) { node.port.onmessage = null; node.disconnect() }
    stream.getTracks().forEach(track => track.stop())
    if (context && context.state !== 'closed') void context.close().catch(() => undefined)
  }
  signal?.addEventListener('abort', release, { once: true })
  try {
    context = new AudioContext()
    const rate = context.sampleRate
    if (rate < 8000 || rate > 48000 || !context.audioWorklet) throw new Error('Формат записи недоступен.')
    await context.audioWorklet.addModule('/voice-capture.js')
    if (closed) throw new DOMException('Запись отменена.', 'AbortError')
    node = new AudioWorkletNode(context, 'reader-capture', { numberOfInputs: 1, numberOfOutputs: 1,
      channelCount: 1, channelCountMode: 'explicit' })
    const source = context.createMediaStreamSource(stream)
    const mute = context.createGain()
    mute.gain.value = 0
    const maximum = Math.min(Math.floor(maxSeconds * rate), Math.floor((maxBytes - 44) / 2))
    let count = 0
    node.port.onmessage = (event: MessageEvent<Float32Array>) => {
      if (closed) return
      const chunk = event.data.subarray(0, Math.max(0, maximum - count))
      if (chunk.length) { chunks.push(chunk); count += chunk.length }
      if (count >= maximum) { clearTimeout(timer); queueMicrotask(limit) }
    }
    source.connect(node); node.connect(mute); mute.connect(context.destination)
    await context.resume()
    if (closed) throw new DOMException('Запись отменена.', 'AbortError')
    timer = setTimeout(limit, maxSeconds * 1000)
    return {
      stop: () => { release(); const blob = wavBlob(chunks, rate); chunks.length = 0; return blob },
      discard: () => { release(); chunks.length = 0 },
    }
  } catch (error) {
    release(); chunks.length = 0
    throw error
  }
}
