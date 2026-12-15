import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { Code2, KeyRound, MailCheck, ShieldAlert } from 'lucide-react'
import { api } from '../services/api'

/**
 * Two pages in one file, because they are one flow:
 *   /forgot  ask for a reset link
 *   /reset   redeem the token from the link with a new password
 *
 * The wording is careful on purpose. The request step says "if that address has an account" because
 * the API answers identically either way — saying more would turn this page into a way to find out
 * which emails are registered.
 */
export default function ForgotPassword({ mode = 'forgot' }) {
  return mode === 'reset' ? <ResetForm /> : <ForgotForm />
}

function Shell({ children }) {
  return (
    <div className="auth-page">
      <div className="auth-card">
        <Link to="/" className="auth-brand"><span className="brand-mark"><Code2 /></span>DebugMind <b>AI</b></Link>
        {children}
      </div>
    </div>
  )
}

function ForgotForm() {
  const [email, setEmail] = useState('')
  const [sent, setSent] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(event) {
    event.preventDefault()
    setBusy(true); setError('')
    try {
      setSent(await api.forgotPassword(email.trim()))
    } catch (problem) {
      setError(problem.message || 'Could not start the reset.')
    } finally { setBusy(false) }
  }

  if (sent) {
    const failed = typeof sent.delivery === 'string' && sent.delivery.startsWith('failed:')
    return <Shell>
      <h1>{sent.delivery === 'emailed' ? 'Check your inbox' : 'Password reset status'}</h1>
      <p className="auth-sub">{sent.message}</p>
      {sent.delivery === 'emailed' && (
        <div className="auth-note" role="status">
          <MailCheck size={16} />
          <span>Email sent! Open the link in your inbox (also check Spam/Promotions).</span>
        </div>
      )}
      {failed && (
        <div className="auth-error" role="alert">
          <strong>Email delivery failed ({sent.delivery}).</strong>{' '}
          {sent.note || 'Please verify the email provider key/webhook on the backend.'}
        </div>
      )}
      {sent.delivery === 'not_configured' && (
        <div className="auth-error" role="status">
          <strong>Email sending is not enabled on this server yet.</strong>{' '}
          Set an HTTPS email webhook or API key (<code>DEBUG_RESET_EMAIL_WEBHOOK_URL</code>,{' '}
          <code>DEBUG_RESEND_API_KEY</code>, or <code>DEBUG_BREVO_API_KEY</code>) on the backend so
          reset links arrive directly in user inboxes. Right now the link is written only to server logs.
        </div>
      )}
      <p className="auth-sub" style={{ marginTop: 16 }}>
        The link works once and expires in {sent.expires_in_minutes} minutes.
      </p>
      <div className="auth-switch"><Link className="link-btn" to="/login">Back to sign in</Link></div>
    </Shell>
  }

  return <Shell>
    <h1>Reset your password</h1>
    <p className="auth-sub">Enter the email on your account and we will send a single-use link.</p>
    <form onSubmit={submit} className="auth-form" noValidate>
      <label htmlFor="email">
        Email
        <input id="email" name="email" type="email" autoComplete="email" required
               value={email} onChange={(e) => setEmail(e.target.value)} />
      </label>
      {error && <div className="auth-error" role="alert">{error}</div>}
      <button className="btn btn-primary auth-submit" type="submit" disabled={busy}>
        {busy ? 'Sending…' : <><MailCheck size={16} /> Send reset link</>}
      </button>
    </form>
    <div className="auth-switch"><Link className="link-btn" to="/login">Back to sign in</Link></div>
  </Shell>
}

function ResetForm() {
  const [params] = useSearchParams()
  const token = params.get('token') || ''
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const navigate = useNavigate()

  async function submit(event) {
    event.preventDefault()
    setError('')
    if (password !== confirm) { setError('The two passwords do not match.'); return }
    if (password.length < 8) { setError('Use at least 8 characters.'); return }
    setBusy(true)
    try {
      await api.resetPassword(token, password)
      navigate('/login', { replace: true })
    } catch (problem) {
      setError(problem.message || 'This link is not usable.')
    } finally { setBusy(false) }
  }

  if (!token) {
    return <Shell>
      <h1>Link is incomplete</h1>
      <p className="auth-sub">This page needs the token from the reset email.</p>
      <div className="auth-note"><ShieldAlert size={15} /><span>Request a new link and open it from the message.</span></div>
      <div className="auth-switch"><Link className="link-btn" to="/forgot">Request a new link</Link></div>
    </Shell>
  }

  return <Shell>
    <h1>Choose a new password</h1>
    <p className="auth-sub">The link works once. Pick something at least 8 characters long.</p>
    <form onSubmit={submit} className="auth-form" noValidate>
      <label htmlFor="new-password">
        New password
        <input id="new-password" name="password" type="password" autoComplete="new-password"
               required minLength={8} value={password} onChange={(e) => setPassword(e.target.value)} />
      </label>
      <label htmlFor="confirm-password">
        Repeat it
        <input id="confirm-password" name="confirm" type="password" autoComplete="new-password"
               required minLength={8} value={confirm} onChange={(e) => setConfirm(e.target.value)} />
      </label>
      {error && <div className="auth-error" role="alert">{error}</div>}
      <button className="btn btn-primary auth-submit" type="submit" disabled={busy}>
        {busy ? 'Saving…' : <><KeyRound size={16} /> Set new password</>}
      </button>
    </form>
  </Shell>
}
