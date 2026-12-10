import { useEffect, useState } from 'react'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { BarChart3, BookOpen, BrainCircuit, ChevronRight, Code2, FolderTree, History, LogIn, LogOut, Menu, ShieldCheck, X } from 'lucide-react'
// Paused MLOps nav icons retained for future re-enablement:
// ClipboardCheck, Database, FlaskConical, Settings as SettingsIcon
import { useHealth } from '../hooks/useHealth'
import { useAuth } from '../context/AuthContext'
import { useScrollReveal } from '../hooks/useScrollReveal'
import BrandMark from './BrandMark'
// import { docsUrl } from '../services/api'

const navigation = [
  { to: '/dashboard', label: 'Overview', icon: BarChart3 },
  { to: '/analyzer', label: 'Code Analyzer', icon: Code2 },
  { to: '/history', label: 'Analysis History', icon: History },
  // { to: '/review', label: 'Review Queue', icon: ClipboardCheck },
  // { to: '/training', label: 'Model Training', icon: BrainCircuit },
  // { to: '/datasets', label: 'Datasets', icon: Database },
  { to: '/project', label: 'Project Upload', icon: FolderTree },
  // { to: '/evaluation', label: 'Evaluation', icon: FlaskConical },
  // { to: '/settings', label: 'Project Settings', icon: SettingsIcon },
  { to: '/about', label: 'About Project', icon: BookOpen },
]

export function Brand({ compact = false }) {
  return <Link to="/" className="brand"><BrandMark size={34} />{!compact && <span>DebugMind <b>AI</b></span>}</Link>
}

export default function Layout() {
  const [open, setOpen] = useState(false)
  const { health, engine } = useHealth()
  const { account, logout } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  useScrollReveal(location.pathname)
  async function signOut() {
    await logout()
    navigate('/login', { replace: true })
  }
  useEffect(() => { setOpen(false) }, [location.pathname])
  return <div className="app-shell">
    {open && <button className="sidebar-backdrop" onClick={() => setOpen(false)} aria-label="Close menu" />}
    <aside className={`sidebar ${open ? 'sidebar-open' : ''}`}>
      <div className="sidebar-top"><Brand /><button className="icon-btn mobile-only" onClick={() => setOpen(false)}><X /></button></div>
      <div className="nav-ai-card" aria-hidden="true">
        <img src="/images/ai-debugging-hero.webp" alt="" loading="lazy" />
        <div><span>Hybrid AI Core</span><small>Self-learning active</small></div>
      </div>
      <div className="workspace-label">WORKSPACE</div>
      <nav className="sidebar-nav">
        {navigation.map(({ to, label, icon: Icon }) => <NavLink key={to} to={to} className={({ isActive }) => isActive ? 'active' : ''}><Icon /><span>{label}</span><ChevronRight className="nav-arrow" /></NavLink>)}
      </nav>
      <div className="sidebar-spacer" />
      <div className="integrity-card"><div><ShieldCheck /><strong>Safe by design</strong></div><p>Submitted code is parsed, never executed on the API host.</p><Link to="/about">Security architecture <ChevronRight /></Link></div>
      <div className="sidebar-account">
        {account ? <>
          <div className="account-ident">
            <span className="account-avatar" aria-hidden="true">{(account?.display_name || account?.email || '?').slice(0, 1).toUpperCase()}</span>
            <div><strong title={account?.email}>{account?.display_name || account?.email || 'Signed in'}</strong><small>{account?.email || ''}</small></div>
          </div>
          <button className="icon-btn" onClick={signOut} title="Sign out" aria-label="Sign out"><LogOut /></button>
        </> : <>
          <div className="account-ident">
            <span className="account-avatar" aria-hidden="true">G</span>
            <div><strong>Guest workspace</strong><small>Sign up to download fixed files</small></div>
          </div>
          <Link className="icon-btn" to={`/register?next=${encodeURIComponent(location.pathname + location.search)}`} title="Sign up / Sign in" aria-label="Sign up"><LogIn /></Link>
        </>}
      </div>
      <div className="sidebar-footer"><span className={`status-dot ${health?.status === 'ok' ? 'online' : 'offline'}`} /><div><strong>{health?.status === 'ok' ? 'Backend connected' : health?.status === 'degraded' ? 'Backend degraded' : 'Backend unavailable'}</strong><small>FastAPI · {engine}</small></div><span className="version">v1.0</span></div>
    </aside>
    <main className="main-shell">
      <header className="topbar"><button className="icon-btn mobile-only" onClick={() => setOpen(true)}><Menu /></button><div className="breadcrumb"><span>DebugMind AI</span><ChevronRight /><b>{navigation.find((item) => location.pathname.startsWith(item.to))?.label || (location.pathname.startsWith('/analysis') ? 'Analysis Results' : 'Workspace')}</b></div><div className="topbar-actions">{/* <a href={docsUrl} target="_blank" rel="noreferrer" className="topbar-link"><BookOpen /> API docs</a> */}<BadgeStatus health={health} /></div></header>
      <div className="page-container"><div className="page-transition-stage" key={location.pathname}><Outlet /></div></div>
    </main>
  </div>
}

function BadgeStatus({ health }) {
  const ai = health?.models?.enabled
  return <span className="engine-status" title="AI model state is reported explicitly by the backend"><img src="/images/ai-debugging-hero.webp" alt="" className="topbar-ai-thumb" /><BrainCircuit /><span>{ai ? 'Hybrid AI enabled' : 'Static engine active'}</span><i className={ai ? 'violet' : ''} /></span>
}

export function PublicHeader() {
  return <header className="public-header"><Brand /><nav><a href="/#features">Features</a><a href="/#workflow">How it works</a><a href="/#technology">Technology</a><Link to="/about">About</Link></nav><div><span className="public-ai-pill"><img src="/images/ai-debugging-hero.webp" alt="" /><span>AI Powered</span></span><Link to="/analyzer" className="btn btn-secondary btn-sm">Open Workspace</Link><Link to="/login" className="btn btn-primary btn-sm">Sign in <ChevronRight /></Link></div></header>
}
