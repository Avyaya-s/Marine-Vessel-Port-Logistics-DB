// "Confirm your password" popup for the hosted version.
//
// Before an action that changes data (allocate a berth, record an
// inspection, clear customs, save an uploaded shipment ...) or runs the
// language model, the hosted backend answers 428 until the password has been
// confirmed with the user's ACTION password: a second password, different
// from the login password (set with backend/manage_users.py).  api.js then
// calls the handler registered here, which opens this
// popup and resolves with a single-use step-up token; api.js repeats the
// action with it once, so every action asks again.  Locally the backend never asks, so the popup never shows.

import { useEffect, useRef, useState } from 'react'
import { confirmPassword, setStepUpHandler } from './api.js'
import { useAuth } from './auth.jsx'

export default function StepUpDialog() {
  const { user } = useAuth()
  const [open, setOpen] = useState(false)
  const [password, setPassword] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const pending = useRef(null)            // { promise, resolve, reject } shared by parallel requests
  const dialog = useRef(null)

  useEffect(() => {
    setStepUpHandler(() => {
      if (!pending.current) {
        let resolve, reject
        const promise = new Promise((res, rej) => { resolve = res; reject = rej })
        pending.current = { promise, resolve, reject }
        setPassword(''); setError(null); setOpen(true)
      }
      return pending.current.promise
    })
    return () => setStepUpHandler(null)
  }, [])

  useEffect(() => {
    const d = dialog.current
    if (!d) return
    if (open && !d.open) d.showModal()
    if (!open && d.open) d.close()
  }, [open])

  function finish(fn, value) {
    const p = pending.current
    pending.current = null
    setOpen(false); setPassword('')
    p?.[fn](value)
  }

  async function submit(e) {
    e.preventDefault()
    setBusy(true); setError(null)
    try {
      finish('resolve', await confirmPassword(password))
    } catch (err) {
      setError(err.message)                // wrong password / locked: stay open
    } finally {
      setBusy(false)
    }
  }

  return (
    <dialog ref={dialog} className="stepup card" aria-labelledby="stepup-title"
            onCancel={(e) => { e.preventDefault(); finish('reject', new Error('Action cancelled: password not confirmed.')) }}>
      <form onSubmit={submit} className="login-form">
        <div>
          <h2 id="stepup-title" className="stepup-title">Confirm it’s you</h2>
          <p className="muted small">
            This action changes port data. Enter the <strong>action password</strong> for{' '}
            <strong>{user?.username}</strong> (not your login password). It is asked for every change.
          </p>
        </div>
        <label className="field"><span>Action password</span>
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                 autoComplete="off" autoFocus required />
        </label>
        {error && <p className="login-error" role="alert">{error}</p>}
        <div className="stepup-actions">
          <button type="button" className="btn-outline" disabled={busy}
                  onClick={() => finish('reject', new Error('Action cancelled: password not confirmed.'))}>Cancel</button>
          <button type="submit" disabled={busy || !password}>{busy ? 'Checking…' : 'Confirm'}</button>
        </div>
      </form>
    </dialog>
  )
}
