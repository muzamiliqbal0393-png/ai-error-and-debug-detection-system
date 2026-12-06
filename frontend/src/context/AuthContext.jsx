import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'

/**
 * Account session for the whole app.
 *
 * The token is kept in localStorage so a reload keeps the user signed in, and it is re-validated
 * against `GET /api/auth/me` on mount — a token that was revoked, expired, or signed by a previous
 * process (the backend reports `accounts.secret: "ephemeral"` when it has no configured secret) is
 * dropped rather than trusted. Until that check finishes the state is `loading`, and the route guard
 * waits rather than flashing the login page at a signed-in user.
 */
const AuthContext = createContext(null)

const TOKEN_KEY = 'debugmind.session'
const API_BASE = import.meta.env.VITE_API_BASE || ''

function readStoredToken() {
  try { return window.localStorage.getItem(TOKEN_KEY) || '' } catch { return '' }
}

function storeToken(token) {
  try {
    if (token) window.localStorage.setItem(TOKEN_KEY, token)
    else window.localStorage.removeItem(TOKEN_KEY)
  } catch { /* private mode: the session simply will not survive a reload */ }
}

async function authRequest(path, { method = 'GET', body, token } = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    method,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    ...(body ? { body: JSON.stringify(body) } : {}),
  })
  const contentType = response.headers.get('content-type') || ''
  const payload = contentType.includes('application/json') ? await response.json() : await response.text()
  if (!response.ok) {
    const detail = typeof payload === 'object' ? payload.detail : payload
    const error = new Error(typeof detail === 'string' ? detail : `Request failed (${response.status})`)
    error.status = response.status
    throw error
  }
  return payload
}

export function AuthProvider({ children }) {
  const [token, setToken] = useState(readStoredToken)
  const [account, setAccount] = useState(null)
  const [status, setStatus] = useState(token ? 'loading' : 'anonymous')

  const clear = useCallback(() => {
    storeToken('')
    setToken('')
    setAccount(null)
    setStatus('anonymous')
  }, [])

  // Re-validate a stored token once, on mount. Never trust localStorage on its own.
  useEffect(() => {
    if (!token) { setStatus('anonymous'); return }
    let cancelled = false
    authRequest('/api/auth/me', { token })
      .then((me) => { if (!cancelled) { setAccount(me); setStatus('authenticated') } })
      .catch(() => { if (!cancelled) clear() })
    return () => { cancelled = true }
  }, [token, clear])

  const register = useCallback(async ({ email, password, displayName }) => {
    const body = { email, password, ...(displayName ? { display_name: displayName } : {}) }
    const result = await authRequest('/api/auth/register', { method: 'POST', body })
    storeToken(result.access_token)
    setToken(result.access_token)
    setAccount(result.account || { email })
    setStatus('authenticated')
    return result
  }, [])

  const login = useCallback(async ({ email, password }) => {
    const result = await authRequest('/api/auth/login', { method: 'POST', body: { email, password } })
    storeToken(result.access_token)
    setToken(result.access_token)
    setAccount(result.account || { email })
    setStatus('authenticated')
    return result
  }, [])

  const logout = useCallback(async () => {
    try { await authRequest('/api/auth/logout', { method: 'POST', token }) } catch { /* already dead */ }
    clear()
  }, [token, clear])

  const value = useMemo(
    () => ({ token, account, status, isAuthenticated: status === 'authenticated',
             register, login, logout, sessionExpired: clear }),
    [token, account, status, register, login, logout, clear],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth() {
  const value = useContext(AuthContext)
  if (!value) throw new Error('useAuth must be used inside <AuthProvider>')
  return value
}

export function authHeader() {
  const token = readStoredToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}
