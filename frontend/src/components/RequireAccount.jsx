import { Navigate, useLocation } from 'react-router-dom'
import { LoadingState } from './UI'
import { useAuth } from '../context/AuthContext'

/**
 * Route guard for the workspace.
 *
 * Three states, and the distinction matters:
 *   loading       a stored token is being re-validated — render nothing rather than flash the login
 *                 page at a user who is in fact signed in
 *   anonymous     no token, or it was rejected — redirect to /login, remembering where they were
 *   authenticated render the page
 *
 * Without this the app was fully usable while signed out, which is what requirement FR-9 asks for.
 */
export default function RequireAccount({ children }) {
  const { status } = useAuth()
  const location = useLocation()

  if (status === 'loading') return <LoadingState full label="Checking your session…" />
  if (status !== 'authenticated') {
    const next = encodeURIComponent(location.pathname + location.search)
    return <Navigate to={`/login?next=${next}`} replace />
  }
  return children
}
