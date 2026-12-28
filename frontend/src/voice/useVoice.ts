import { useEffect, useRef, useState } from 'react'
import { api, apiFetch, errorText } from '../api'
import { type Capture, startCapture } from './capture'

export interface VoiceSettings {
  enabled: boolean; version: number; provider: string; max_bytes: number; max_seconds: number
  request_limit: number; budget: number | string; used_requests: number; used_cost: number | string
}
interface Clip { id: string; duration_ms: number; created_at: string; expires_at: string }
type Phase = 'idle' | 'requesting' | 'recording' | 'review' | 'processing' | 'retention' | 'saving'

export function useVoice(session: string, privateSession: boolean, onText: (text: string) => void) {
  const [open, setOpen] = useState(false)
  const [settings, setSettings] = useState<VoiceSettings>()
  const [phase, setPhase] = useState<Phase>('idle')
  const [error, setError] = useState('')
  const [speaking, setSpeaking] = useState(false)
  const [clips, setClips] = useState<Clip[]>()
  const [deleting, setDeleting] = useState<string>()
  const [retainedDays, setRetainedDays] = useState<0 | 1 | 7>(0)
  const capture = useRef<Capture | null>(null)
  const audio = useRef<Blob | null>(null)
  const generation = useRef(0)
  const speechGeneration = useRef(0)
  const utterance = useRef<SpeechSynthesisUtterance | null>(null)
  const abort = useRef<AbortController | null>(null)
  const callback = useRef(onText)
  callback.current = onText

  function stopSpeech() {
    speechGeneration.current++
    if (utterance.current && 'speechSynthesis' in window) window.speechSynthesis.cancel()
    utterance.current = null
    setSpeaking(false)
  }
  function release() {
    generation.current++
    capture.current?.discard(); capture.current = null
    audio.current = null
    abort.current?.abort(); abort.current = null
  }
  function cancel() {
    release(); setPhase('idle'); setRetainedDays(0)
  }
  useEffect(() => {
    function hide() { release(); stopSpeech(); setPhase('idle'); setRetainedDays(0) }
    window.addEventListener('pagehide', hide)
    return () => {
      window.removeEventListener('pagehide', hide)
      release()
      speechGeneration.current++
      if (utterance.current && 'speechSynthesis' in window) window.speechSynthesis.cancel()
      utterance.current = null
    }
  }, [])

  async function show() {
    setOpen(true); setError('')
    if ('speechSynthesis' in window) window.speechSynthesis?.getVoices?.()
    try { setSettings(await api<VoiceSettings>('/voice/settings')) } catch (e) { setError(errorText(e)) }
  }
  function close() { cancel(); stopSpeech(); setOpen(false); setClips(undefined); setDeleting(undefined); setError('') }
  async function enable(enabled: boolean) {
    if (!settings) return
    cancel(); stopSpeech(); setError('')
    try { setSettings(await api<VoiceSettings>('/voice/settings', { method: 'PUT', body: { enabled, version: settings.version } })) }
    catch (e) { setError(errorText(e)) }
  }
  function stopRecording() {
    if (!capture.current) return
    audio.current = capture.current.stop(); capture.current = null
    if (audio.current.size <= 44) { audio.current = null; setPhase('idle'); setError('Запись пуста.'); return }
    setPhase('review')
  }
  async function record() {
    if (!settings?.enabled || settings.provider === 'disabled' || phase !== 'idle') return
    setError(''); setRetainedDays(0); setPhase('requesting')
    const token = ++generation.current
    const controller = new AbortController(); abort.current = controller
    try {
      const handle = await startCapture(settings.max_seconds, settings.max_bytes, () => {
        if (token === generation.current) stopRecording()
      }, controller.signal)
      if (token !== generation.current) { handle.discard(); return }
      abort.current = null; capture.current = handle; setPhase('recording')
    } catch (e) {
      if (token !== generation.current) return
      abort.current = null
      setPhase('idle')
      setError(e instanceof DOMException && e.name === 'NotAllowedError'
        ? 'Доступ к микрофону запрещён. Текстовый ввод доступен.' :
        e instanceof Error ? e.message : 'Не удалось включить микрофон.')
    }
  }
  async function transcribe() {
    if (!audio.current || phase !== 'review') return
    const token = ++generation.current
    const controller = new AbortController(); abort.current = controller
    setPhase('processing'); setError('')
    const params = new URLSearchParams({ session_id: session, private_session: String(privateSession), consent: 'true' })
    try {
      const response = await apiFetch('/api/voice/transcribe?' + params, { method: 'POST',
        headers: { 'Content-Type': 'audio/wav' }, body: audio.current, signal: controller.signal, cache: 'no-store' })
      const data = await response.json()
      if (!response.ok) throw new Error(data?.error?.message ?? 'Не удалось распознать запись.')
      if (token === generation.current) {
        callback.current(data.text)
        if (retainedDays && !privateSession) setPhase('retention')
        else { audio.current = null; setPhase('idle'); setRetainedDays(0) }
      }
    } catch (e) {
      if (token === generation.current) {
        audio.current = null; setPhase('idle'); setRetainedDays(0)
        setError(e instanceof Error ? e.message : 'Ошибка обработки записи.')
      }
    } finally {
      if (token === generation.current) abort.current = null
    }
  }
  async function saveClip() {
    if (!audio.current || !retainedDays || privateSession || phase !== 'retention') return
    const token = ++generation.current
    const params = new URLSearchParams({ session_id: session, consent: 'true', days: String(retainedDays) })
    setPhase('saving'); setError('')
    try {
      const response = await apiFetch('/api/voice/clips?' + params, { method: 'POST',
        headers: { 'Content-Type': 'audio/wav' }, body: audio.current, cache: 'no-store' })
      if (!response.ok) {
        const data = await response.json()
        throw new Error(data?.error?.message ?? 'Не удалось сохранить аудио.')
      }
      if (token === generation.current) setClips(undefined)
    } catch (e) { if (token === generation.current) setError(e instanceof Error ? e.message : 'Ошибка сохранения аудио.') }
    finally {
      if (token === generation.current) { audio.current = null; setRetainedDays(0); setPhase('idle') }
    }
  }
  async function speak(message?: string) {
    if (!settings?.enabled || settings.provider === 'disabled') return
    stopSpeech(); setError('')
    if (!('speechSynthesis' in window) || !('SpeechSynthesisUtterance' in window)) {
      setError('Локальное озвучивание недоступно в браузере.'); return
    }
    const voices = window.speechSynthesis.getVoices().filter(v => v.localService)
    const voice = voices.find(v => v.lang.toLowerCase().startsWith('ru')) ?? voices[0]
    if (!voice) { setError('Локальный голос недоступен. Проверьте голоса Windows и браузера.'); return }
    const token = ++speechGeneration.current
    try {
      const plan = await api<{ engine: string; text: string }>('/voice/speech', { method: 'POST',
        body: { session_id: session, message_id: message ?? null, private_session: privateSession, consent: true } })
      if (token !== speechGeneration.current) return
      if (plan.engine !== 'browser_local') throw new Error('Локальное озвучивание недоступно.')
      const value = new SpeechSynthesisUtterance(plan.text)
      value.voice = voice; value.lang = voice.lang
      value.onend = () => { if (utterance.current === value) { utterance.current = null; setSpeaking(false) } }
      value.onerror = () => {
        if (utterance.current === value) { utterance.current = null; setSpeaking(false); setError('Ошибка локального озвучивания.') }
      }
      utterance.current = value; setSpeaking(true); window.speechSynthesis.speak(value)
    } catch (e) { if (token === speechGeneration.current) setError(e instanceof Error ? e.message : errorText(e)) }
  }
  async function loadClips() {
    setError('')
    try { setClips(await api<Clip[]>('/voice/clips')) } catch (e) { setError(errorText(e)) }
  }
  async function deleteClip(id: string) {
    try {
      await api('/voice/clips/' + id + '?confirmed=true', { method: 'DELETE' })
      setClips(current => current?.filter(c => c.id !== id)); setDeleting(undefined)
    } catch (e) { setError(errorText(e)) }
  }
  return { open, settings, phase, error, speaking, clips, deleting, setDeleting, retainedDays, setRetainedDays,
    show, close, enable, record, stopRecording, cancel, transcribe, saveClip, speak, stopSpeech, loadClips, deleteClip }
}
export type VoiceController = ReturnType<typeof useVoice>
