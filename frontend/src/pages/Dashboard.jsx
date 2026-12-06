import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Activity, ArrowRight, Bug, CheckCircle2, CircleAlert, Clock3, Code2, FileWarning, Plus, ShieldAlert, Sparkles, TriangleAlert } from 'lucide-react'
import { api } from '../services/api'
import { Badge, EmptyState, ErrorState, LoadingState, PageHeader, SeverityBadge, StatCard } from '../components/UI'
import { lazy, Suspense } from 'react'

// recharts is ~440 kB of the bundle and only needed once a chart is on screen, so the chart
// module (and recharts with it) is fetched on demand instead of on first paint.
const CategoryChart = lazy(() => import('../charts/DistributionChart').then((module) => ({ default: module.CategoryChart })))

import { useHealth } from '../hooks/useHealth'

const SEVERITY_ORDER = { critical: 0, high: 1, medium: 2, low: 3 }

export default function Dashboard() {
  const { engine } = useHealth()
  const [data, setData] = useState(null), [models, setModels] = useState(null), [metrics, setMetrics] = useState(null)
  const [error, setError] = useState('')
  const load = useCallback(() => {
    setError('')
    Promise.all([api.dashboard(), api.models(), api.metrics()]).then(([summary, modelData, metricData]) => { setData(summary); setModels(modelData); setMetrics(metricData) }).catch((err) => setError(err.message))
  }, [])
  useEffect(() => { load() }, [load])
  if (error) return <ErrorState message={error} retry={load} />
  if (!data) return <LoadingState full />
  const totals = data.totals
  const totalSeverity = Object.values(data.severities || {}).reduce((sum, value) => sum + value, 0)
  return <>
    <PageHeader eyebrow="WORKSPACE OVERVIEW" title="Good code starts with clarity." description="A live view of your persisted analyses, findings, and model readiness." actions={<Link to="/analyzer" className="btn btn-primary"><Plus /> New analysis</Link>} />
    <div className="stats-grid">
      <StatCard icon={Activity} label="Total analyses" value={totals.analyses} detail={`Persisted in ${engine}`} tone="violet" />
      <StatCard icon={Bug} label="Bugs detected" value={totals.bugs} detail="Across all reports" tone="blue" />
      <StatCard icon={ShieldAlert} label="Critical errors" value={totals.critical} detail="Highest severity findings" tone="red" />
      <StatCard icon={CheckCircle2} label="Accepted fixes" value={totals.fixed} detail="Developer-approved code" tone="green" />
    </div>
    <div className="dashboard-grid">
      <section className="card chart-card"><div className="card-header"><div><h2>Error distribution</h2><p>Actual findings by category</p></div><Badge tone="neutral">All time</Badge></div><Suspense fallback={<div className="chart-skeleton" />}><CategoryChart data={data.categories} /></Suspense></section>
      <section className="card chart-card"><div className="card-header"><div><h2>Severity profile</h2><p>Review priorities at a glance</p></div></div><div className="severity-chart-wrap"><Suspense fallback={<div className="chart-skeleton" />}><CategoryChart data={data.severities} type="pie" height={190} /></Suspense><div className="chart-legend">{Object.entries(data.severities)
            // A review queue reads left-to-right by urgency, not alphabetically.
            .sort(([a], [b]) => (SEVERITY_ORDER[a] ?? 9) - (SEVERITY_ORDER[b] ?? 9))
            .map(([name, value]) => <div key={name}><SeverityBadge severity={name} /><strong>{value}</strong><span className="legend-share">{Math.round(value / (totalSeverity || 1) * 100)}%</span></div>)}{!Object.keys(data.severities).length && <span>No severity records yet.</span>}</div></div></section>
    </div>
    <div className="dashboard-lower">
      <section className="card recent-card"><div className="card-header"><div><h2>Recent analyses</h2><p>Your latest debugging activity</p></div><Link to="/history" className="text-link">View all <ArrowRight /></Link></div>
        {data.recent.length ? <div className="analysis-list">{data.recent.map((item) => <Link to={`/analysis/${item.id}`} className="analysis-row" key={item.id}><div className={`file-icon file-${item.language}`}><Code2 /></div><div className="analysis-main"><strong>{item.filename || `Untitled ${item.language} snippet`}</strong><span><Clock3 /> {new Date(item.created_at).toLocaleString()} · {item.language}</span></div><div className="analysis-tags">{Object.entries(item.summary.by_category || {}).filter(([, count]) => count).slice(0, 2).map(([name]) => <Badge key={name} tone={`category-${name}`}>{name}</Badge>)}</div><span className={`issue-count ${item.summary.total ? 'has-issues' : 'clean'}`}>{item.summary.total ? `${item.summary.total} issue${item.summary.total > 1 ? 's' : ''}` : 'No findings'}</span><ArrowRight /></Link>)}</div> : <EmptyState icon={Code2} title="Your workspace is ready" description="Run your first analysis to populate real charts and history." action={<Link className="btn btn-primary" to="/analyzer">Analyze source code</Link>} />}
      </section>
      <section className="card model-overview"><div className="card-header"><div><h2>Model readiness</h2><p>Live runtime—not simulated status</p></div><BrainStatus enabled={models?.runtime?.enabled} /></div><div className="model-list">{models?.items.map((model) => <div className="model-row" key={model.name}><div className="model-logo">{model.name === 'codebert' ? 'CB' : model.name === 'codet5' ? 'T5' : 'SC'}</div><div><strong>{model.name === 'starcoder' ? 'StarCoder2' : model.name === 'codet5' ? 'CodeT5' : 'CodeBERT'}</strong><span>{model.task}</span></div><Badge tone={model.runtime?.state === 'configured_lazy' ? 'medium' : 'neutral'}>{model.runtime?.state?.replaceAll('_', ' ') || 'unknown'}</Badge></div>)}</div><div className="evaluation-status"><Activity /><div><strong>Evaluation: {metrics?.status === 'evaluated' ? 'reports available' : 'not run yet'}</strong><p>{metrics?.status === 'evaluated' ? 'Open the training workspace to inspect actual held-out results.' : 'No accuracy is displayed until a held-out evaluation creates a report.'}</p></div></div><Link to="/training" className="btn btn-secondary btn-block">Open ML workspace <ArrowRight /></Link></section>
    </div>
  </>
}

function BrainStatus({ enabled }) { return <Badge tone={enabled ? 'low' : 'neutral'} dot>{enabled ? 'AI enabled' : 'Static active'}</Badge> }
