import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { LogIn, ShieldCheck, UserPlus } from 'lucide-react'
import { useAuth } from '../context/AuthContext'
import BrandMark from '../components/BrandMark'

/**
 * Sign in and create an account — the same page, two modes.
 *
 * Everything the server enforces is stated up front rather than discovered through an error: the
 * password minimum, and the fact that the same message comes back for a wrong password and an
 * unknown email (so an attacker cannot enumerate accounts).
 */
export default function Login({ mode = 'login' }) {
  const [isRegister, setIsRegister] = useState(mode === 'register')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const { login, register, isAuthenticated } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const next = new URLSearchParams(location.search).get('next') || '/analyzer'

  useEffect(() => { setIsRegister(mode === 'register'); setError('') }, [mode])
  useEffect(() => { if (isAuthenticated) navigate(next, { replace: true }) }, [isAuthenticated, next, navigate])

  async function submit(event) {
    event.preventDefault()
    setError('')
    setBusy(true)
    try {
      if (isRegister) await register({ email: email.trim(), password, displayName: displayName.trim() })
      else await login({ email: email.trim(), password })
      navigate(next, { replace: true })
    } catch (problem) {
      setError(problem.message || 'Could not sign in.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-card">
        <Link to="/" className="brand auth-brand"><BrandMark size={38} /><span>DebugMind <b>AI</b></span></Link>
        <h1>{isRegister ? 'Create your account' : 'Sign in'}</h1>
        <p className="auth-sub">
          {isRegister
            ? 'Your analyses and reports are tied to this account.'
            : 'Sign in to open the workspace.'}
        </p>

        <form onSubmit={submit} className="auth-form" noValidate>
          {isRegister && (
            <label htmlFor="display-name">
              Display name <span className="field-hint">(optional)</span>
              <input id="display-name" name="displayName" type="text" autoComplete="name"
                     value={displayName} onChange={(e) => setDisplayName(e.target.value)} maxLength={120} />
            </label>
          )}
          <label htmlFor="email">
            Email
            <input id="email" name="email" type="email" autoComplete="email" required
                   value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <label htmlFor="password">
            Password
            <input id="password" name="password" type="password" required minLength={8}
                   autoComplete={isRegister ? 'new-password' : 'current-password'}
                   value={password} onChange={(e) => setPassword(e.target.value)} />
            {isRegister && <span className="field-hint">At least 8 characters.</span>}
          </label>
          {!isRegister && (
            <div className="auth-forgot"><Link to="/forgot">Forgot your password?</Link></div>
          )}

          {error && <div className="auth-error" role="alert">{error}</div>}

          <button className="btn btn-primary auth-submit" type="submit" disabled={busy}>
            {busy ? 'Working…' : isRegister ? <><UserPlus size={16} /> Create account</> : <><LogIn size={16} /> Sign in</>}
          </button>
        </form>

        <div className="auth-switch">
          {isRegister
            ? <>Already have an account? <button type="button" className="link-btn" onClick={() => { setIsRegister(false); setError('') }}>Sign in</button></>
            : <>No account yet? <button type="button" className="link-btn" onClick={() => { setIsRegister(true); setError('') }}>Create one</button></>}
        </div>

        <div className="auth-note">
          <ShieldCheck size={15} />
          <span>
            A wrong password and an unknown email return the same message on purpose, so accounts
            cannot be enumerated. Password reset sends a single-use link that expires in 30 minutes —
            see <Link to="/about">the security notes</Link>.
          </span>
        </div>
      </div>
    </div>
  )
}
