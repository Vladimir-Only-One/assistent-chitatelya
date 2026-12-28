import { createContext, useEffect, useState, type ReactNode } from 'react'
import { api, ApiError, errorText, setCsrfToken } from './api'

type Session = { mode: 'local' | 'cloud' | 'demo'; authenticated: boolean; csrf: string | null }
export const AccessModeContext = createContext<Session['mode']>('cloud')

export function AccessGate({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session>()
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)

  function apply(value: Session) {
    setCsrfToken(value.csrf)
    setSession(value)
    setError('')
  }
  useEffect(() => {
    let active = true
    api<Session>('/auth/session').then(value => {
      if (!active) return
      if (!['local', 'cloud', 'demo'].includes(value.mode) || typeof value.authenticated !== 'boolean'
          || (value.mode !== 'local' && value.authenticated && !value.csrf)) {
        setError('Не удалось проверить вход.'); return
      }
      apply(value)
    }).catch(problem => { if (active) setError(problem instanceof ApiError ? errorText(problem) : 'Сервер недоступен') })
    function expired() {
      setCsrfToken(null)
      setSession({ mode: 'cloud', authenticated: false, csrf: null })
      setError('Сеанс завершён. Войдите снова.')
    }
    window.addEventListener('reader-session-expired', expired)
    return () => { active = false; window.removeEventListener('reader-session-expired', expired) }
  }, [retry])

  async function login() {
    setBusy(true); setError('')
    try { apply(await api<Session>('/auth/login', { method: 'POST', body: { password } })) }
    catch (problem) { setError(errorText(problem)) }
    finally { setPassword(''); setBusy(false) }
  }
  async function logout() {
    setBusy(true); setError('')
    try { apply(await api<Session>('/auth/logout', { method: 'POST' })) }
    catch (problem) { setError(errorText(problem)) }
    finally { setBusy(false) }
  }
  if (!session) return <section>
    <p role="status">{error || 'Проверяем доступ…'}</p>
    {error && <button onClick={() => { setError(''); setRetry(retry + 1) }}>Повторить</button>}
  </section>
  if (!session.authenticated) return <section className="access-login">
    <h1>Вход в кабинет читателя</h1>
    <form onSubmit={event => { event.preventDefault(); void login() }}>
      <label>Пароль владельца<input type="password" autoComplete="current-password" required
        maxLength={1024} value={password} onChange={event => setPassword(event.target.value)} /></label>
      <button disabled={busy || !password}>Войти</button>
    </form>
    {error && <p role="alert">{error}</p>}
  </section>
  return <>
    {session.mode === 'demo' && <p role="status" className="notice">
      Публичный тестовый кабинет. Данные общие для всех посетителей. Не добавляйте личные сведения.
    </p>}
    {session.mode === 'cloud' && <div className="access-controls">
      <button disabled={busy} onClick={() => void logout()}>Выйти из кабинета</button>
      {error && <p role="alert">{error}</p>}
    </div>}
    <AccessModeContext.Provider value={session.mode}>{children}</AccessModeContext.Provider>
  </>
}
