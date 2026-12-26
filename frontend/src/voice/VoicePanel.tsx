import { useEffect, useState } from 'react'
import type { VoiceController } from './useVoice'
import './voice.css'

export function VoicePanel({ voice: v, privateSession, active }: {
  voice: VoiceController; privateSession: boolean; active: boolean
}) {
  const [ack, setAck] = useState(false)
  useEffect(() => { if (v.phase !== 'idle' || !v.open) setAck(false) }, [v.phase, v.open])
  useEffect(() => { if (!active) v.cancel() }, [active])
  if (!v.open) return <button type="button" onClick={() => void v.show()}>Голосовой режим</button>
  return <section className="voice-panel" aria-label="Голосовой режим">
    <h4>Голосовой режим</h4>
    {v.error && <p role="alert">{v.error}</p>}
    {!v.settings ? v.error ? <button type="button" onClick={() => void v.show()}>Повторить загрузку</button> : <p role="status">Загрузка настроек…</p> : <>
      <p>Провайдер {v.settings.provider === 'fixture' ? 'локальный тестовый' : 'отключён'}.
        {' '}После подтверждения аудио WAV передаётся локальному серверу. Тестовый адаптер возвращает заранее заданную расшифровку.
        {' '}Озвучивание использует доступный локальный голос браузера.</p>
      <p>До {v.settings.max_seconds} сек., {Math.round(v.settings.max_bytes / 1024)} КиБ.
        {' '}Запросы сегодня {v.settings.used_requests}/{v.settings.request_limit}, расход {v.settings.used_cost}/{v.settings.budget}.</p>
      <p>Запись удаляется из памяти после отмены или обработки. Сохранение обычной записи требует отдельного разрешения.</p>
      {privateSession && <p role="status">Приватная беседа. Аудио и расшифровка не сохраняются в базе. При будущем подключении внешнего провайдера аудио будет передаваться ему после отдельного согласия.</p>}
      {!v.settings.enabled ? <button type="button" disabled={v.settings.provider === 'disabled'}
        onClick={() => void v.enable(true)}>Включить голосовой режим</button> : <>
        {v.phase === 'idle' && v.settings.provider !== 'disabled' && <>
          <label><input type="checkbox" checked={ack} onChange={e => setAck(e.target.checked)} />
            {' '}Согласен на локальную обработку следующей записи</label>
          <button type="button" disabled={!ack || !active} onClick={() => { setAck(false); void v.record() }}>Записать</button>
        </>}
        {v.phase === 'requesting' && <p role="status">Ожидаем разрешение микрофона…</p>}
        {v.phase === 'recording' && <>
          <p role="status">Идёт запись…</p>
          <button type="button" onClick={v.stopRecording}>Остановить запись</button>
        </>}
        {v.phase === 'review' && <>
          <p role="status">Запись остановлена. Подтвердите обработку.</p>
          {!privateSession && <label><input type="checkbox" checked={v.retainedDays !== 0}
            onChange={e => v.setRetainedDays(e.target.checked ? 1 : 0)} /> Разрешаю сохранить аудио отдельно</label>}
          {v.retainedDays !== 0 && !privateSession && <label>Срок хранения
            <select value={v.retainedDays} onChange={e => v.setRetainedDays(Number(e.target.value) as 1 | 7)}>
              <option value={1}>1 день</option><option value={7}>7 дней</option>
            </select></label>}
          <button type="button" onClick={() => void v.transcribe()}>Подтвердить распознавание</button>
        </>}
        {v.phase === 'processing' && <p role="status">Обрабатываем запись…</p>}
        {v.phase === 'retention' && <>
          <p>Расшифровка готова. Аудио пока находится в памяти.</p>
          <button type="button" onClick={() => void v.saveClip()}>Сохранить аудио на {v.retainedDays} дн.</button>
          <button type="button" onClick={v.cancel}>Удалить временное аудио</button>
        </>}
        {v.phase === 'saving' && <p role="status">Сохраняем аудио…</p>}
        {['requesting', 'recording', 'review', 'processing'].includes(v.phase) &&
          <button type="button" onClick={v.cancel}>Отменить запись</button>}
        {v.speaking && <button type="button" onClick={v.stopSpeech}>Остановить озвучивание</button>}
        <button type="button" onClick={() => void v.enable(false)}>Выключить голосовой режим</button>
      </>}
      {!privateSession && <button type="button" disabled={v.phase === 'saving'}
        onClick={() => void v.loadClips()}>Сохранённые аудиозаписи</button>}
      {!privateSession && v.clips && <div>
        {!v.clips.length && <p>Сохранённых аудиозаписей нет.</p>}
        {v.clips.map(c => <p key={c.id}>{new Date(c.created_at).toLocaleString('ru-RU')} · {c.duration_ms} мс ·
          {' '}до {new Date(c.expires_at).toLocaleString('ru-RU')}{' '}
          {v.deleting === c.id ? <>
            <button type="button" onClick={() => void v.deleteClip(c.id)}>Подтвердить удаление аудио</button>{' '}
            <button type="button" onClick={() => v.setDeleting(undefined)}>Отмена</button>
          </> : <button type="button" onClick={() => v.setDeleting(c.id)}>Удалить аудио</button>}
        </p>)}
      </div>}
    </>}
    <button type="button" onClick={v.close}>Закрыть голосовую панель</button>
  </section>
}

export function SpeakButton({ voice, message }: { voice: VoiceController; message?: string }) {
  if (!voice.open || !voice.settings?.enabled || voice.settings.provider === 'disabled') return null
  return <button type="button" onClick={() => void voice.speak(message)}>Озвучить ответ</button>
}
