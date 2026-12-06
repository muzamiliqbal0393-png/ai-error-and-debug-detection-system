import { AlertTriangle, CheckCircle2, Inbox, LoaderCircle, SearchX } from 'lucide-react'

export function Badge({ children, tone = 'neutral', dot = false, className = '' }) {
  return <span className={`badge badge-${tone} ${className}`}>{dot && <i />}{children}</span>
}

export function SeverityBadge({ severity }) { return <Badge tone={severity}>{severity}</Badge> }
export function CategoryBadge({ category }) { return <Badge tone={`category-${category}`}>{category?.replace('_', ' ')}</Badge> }

export function PageHeader({ eyebrow, title, description, actions }) {
  return <div className="page-header"><div><div className="eyebrow">{eyebrow}</div><h1>{title}</h1>{description && <p>{description}</p>}</div>{actions && <div className="page-actions">{actions}</div>}</div>
}

export function StatCard({ icon: Icon, label, value, detail, tone = 'violet' }) {
  return <div className="stat-card card"><div className={`stat-icon stat-${tone}`}><Icon /></div><div className="stat-content"><span>{label}</span><strong>{value}</strong>{detail && <small>{detail}</small>}</div></div>
}

export function EmptyState({ icon: Icon = Inbox, title, description, action, compact = false }) {
  return <div className={`empty-state ${compact ? 'empty-compact' : ''}`}><div className="empty-icon"><Icon /></div><h3>{title}</h3><p>{description}</p>{action}</div>
}

export function LoadingState({ label = 'Loading actual project data…', full = false }) {
  return <div className={`loading-state ${full ? 'loading-full' : ''}`}><LoaderCircle className="spin" /><span>{label}</span></div>
}

export function ErrorState({ message, retry }) {
  return <div className="empty-state error-state"><div className="empty-icon"><AlertTriangle /></div><h3>Unable to load this view</h3><p>{message}</p>{retry && <button className="btn btn-secondary" onClick={retry}>Try again</button>}</div>
}

export function SuccessNote({ children }) { return <div className="inline-note note-success"><CheckCircle2 />{children}</div> }
export function InfoNote({ children }) { return <div className="inline-note note-info"><SearchX />{children}</div> }
