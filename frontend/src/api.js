// All calls to the FastAPI backend go through here.
// Locally paths are relative ("/api/..."): Vite proxies them to :8000.
// Hosted, the backend lives on another address, given at build time in
// VITE_API_URL (e.g. https://port-logistics-api.onrender.com).
// The login token (set by auth.jsx) is attached to every request.

const BASE = (import.meta.env.VITE_API_URL ?? '').replace(/\/$/, '')
export const apiUrl = (path) => `${BASE}/api${path}`

let token = null
let stepUpToken = null                      // short-lived: proves the password was re-entered
let onUnauthorized = () => {}
let onStepUp = null                         // opens the password popup; resolves with a step-up token

export function setToken(t) { token = t; stepUpToken = null }
export function setUnauthorizedHandler(fn) { onUnauthorized = fn }
export function setStepUpHandler(fn) { onStepUp = fn }
export function authHeaders() {
  return {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(stepUpToken ? { 'X-Step-Up': stepUpToken } : {}),
  }
}

async function send(path, options) {
  const isForm = options.body instanceof FormData        // file upload: the browser sets the type
  const res = await fetch(apiUrl(path), {
    ...options,
    headers: { ...(isForm ? {} : { 'Content-Type': 'application/json' }), ...authHeaders(), ...options.headers },
  })
  return { res, body: await res.json().catch(() => null) }
}

async function request(path, options = {}) {
  let { res, body } = await send(path, options)

  // 428: the hosted version wants the password again before this action.
  // Ask for it, then repeat the same request once with the step-up token.
  if (res.status === 428 && body?.detail === 'step_up_required' && onStepUp) {
    stepUpToken = await onStepUp()          // throws if the user cancels
    ;({ res, body } = await send(path, options))
  }

  if (!res.ok) {
    // 400: the database rejected the change -> detail is its message.
    // 401: not logged in / session expired   -> log out.
    // 403: logged in, but the role may not do this.
    // 422: FastAPI input validation          -> detail is a list of problems.
    // 429: too many requests (hosted limits)  -> detail says how long to wait.
    const detail = body?.detail
    const message = typeof detail === 'string'
      ? detail
      : detail?.[0]?.msg ?? `Request failed (HTTP ${res.status})`
    if (res.status === 401 && path !== '/auth/login') onUnauthorized()
    throw new Error(message)
  }
  return body
}

export const get = (path) => request(path)
export const post = (path, data) =>
  request(path, { method: 'POST', body: data === undefined ? undefined : JSON.stringify(data) })
export const postForm = (path, form) => request(path, { method: 'POST', body: form })

// The popup calls this with the typed password; the token is kept in memory
// only (gone on reload) and expires on the server after a few minutes.
export async function confirmPassword(password) {
  const { res, body } = await send('/auth/step-up', { method: 'POST', body: JSON.stringify({ password }) })
  if (!res.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : `Request failed (HTTP ${res.status})`)
  return body.step_up_token
}
