import { useCallback, useEffect, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { CalendarDays, ChevronRight, Code2, Download, FileSearch, Filter, History as HistoryIcon, Search } from 'lucide-react'
import { api, downloadHistoryCsv, downloadJson } from '../services/api'
import { Badge, CategoryBadge, EmptyState, ErrorState, LoadingState, PageHeader } from '../components/UI'
import { useToast } from '../components/Toast'
import { useAuth } from '../context/AuthContext'

export default function History() {
  const [items, setItems] = useState(null), [error, setError] = useState(''), [q, setQ] = useState(''), [category, setCategory] = useState(''), [language, setLanguage] = useState(''), [severity, setSeverity] = useState('')
  const [exporting, setExporting] = useState(false), notify = useToast(), navigate = useNavigate(), location = useLocation()
  const { isAuthenticated } = useAuth()
  // 200 rows on one page produced a 12,000px-long document; paginate instead.
  const [page, setPage] = useState(0)
  const pageSize = 25
  const load = useCallback(() => { setError(''); api.history({ q, category, language, severity, limit: 200 }).then((data) => setItems(data.items)).catch((err) => setError(err.message)) }, [q, category, language, severity])
  useEffect(() => { setPage(0); const timer = setTimeout(load, 250); return () => clearTimeout(timer) }, [load])
  const requireSignUp = (fn) => {
    if (!isAuthenticated) {
      notify('Please sign up first — then your file will download.', 'info', 7000)
      navigate(`/register?next=${encodeURIComponent(location.pathname + location.search)}`)
      return
    }
    fn()
  }
  const exportCsv = () => requireSignUp(async () => {
    setExporting(true)
    try { await downloadHistoryCsv({ q, category, language, severity }); notify('Filtered CSV export downloaded') }
    catch (err) { notify(err.message, 'error') } finally { setExporting(false) }
  })
  return <>
    <PageHeader eyebrow="PERSISTED WORK" title="Analysis History" description="Search, filter, revisit, and export actual persisted analysis reports." actions={<button className="btn btn-primary" disabled={exporting || !items?.length} onClick={exportCsv}><Download /> {exporting ? 'Exporting…' : 'Export filtered CSV'}</button>} />
    <section className="card history-card scroll-reveal reveal-3d"><div className="history-filters"><label className="search-field"><Search /><input placeholder="Search filename or source…" value={q} onChange={(e) => setQ(e.target.value)} /></label><label><Filter /><select aria-label="Filter by error category" value={category} onChange={(e) => setCategory(e.target.value)}><option value="">All error categories</option><option value="syntax">Syntax</option><option value="runtime">Runtime</option><option value="logic">Logic</option><option value="security">Security</option></select></label><label><Code2 /><select aria-label="Filter by language" value={language} onChange={(e) => setLanguage(e.target.value)}><option value="">All languages</option><option value="python">Python</option><option value="java">Java</option><option value="cpp">C++</option><option value="javascript">JavaScript</option></select></label><label><Filter /><select aria-label="Filter by severity" value={severity} onChange={(e) => setSeverity(e.target.value)}><option value="">All severities</option><option value="critical">Critical</option><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option></select></label><span className="history-count">{items?.length || 0} reports</span></div>
      {error ? <ErrorState message={error} retry={load} /> : !items ? <LoadingState /> : items.length ? <div className="history-table-wrap"><table className="history-table"><thead><tr><th>Analysis</th><th>Language</th><th>Findings</th><th>Categories</th><th>Date</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>{items.slice(page * pageSize, page * pageSize + pageSize).map((item) => <tr key={item.id}><td><Link to={`/analysis/${item.id}`} className="history-name"><span className={`file-icon file-${item.language}`}><FileSearch /></span><span><strong>{item.filename || 'Untitled snippet'}</strong><small>ID {item.id.slice(0, 12)} · {item.duration_ms.toFixed(1)} ms</small></span></Link></td><td><Badge tone="neutral">{item.language === 'cpp' ? 'C++' : item.language === 'javascript' ? 'JavaScript' : item.language}</Badge></td><td><span className={item.summary.total ? 'table-issue-count' : 'table-clean'}>{item.summary.total || 'None'}</span></td><td><div className="table-tags">{Object.entries(item.summary.by_category || {}).filter(([, value]) => value).map(([name]) => <CategoryBadge key={name} category={name} />)}{!item.summary.total && '—'}</div></td><td><span className="table-date"><CalendarDays />{new Date(item.created_at).toLocaleDateString()}<small>{new Date(item.created_at).toLocaleTimeString()}</small></span></td><td><div className="row-actions"><button title="Download report" onClick={() => requireSignUp(async () => downloadJson(await api.analysis(item.id), `debugmind-${item.id.slice(0, 8)}.json`))}><Download /></button><Link to={`/analysis/${item.id}`} title="View report"><ChevronRight /></Link></div></td></tr>)}</tbody></table>{items.length > pageSize && <div className="history-pager">
          <span>Showing {page * pageSize + 1}–{Math.min(items.length, (page + 1) * pageSize)} of {items.length}</span>
          <div>
            <button className="btn btn-secondary btn-sm" disabled={page === 0} onClick={() => setPage((value) => Math.max(0, value - 1))}>Previous</button>
            <button className="btn btn-secondary btn-sm" disabled={(page + 1) * pageSize >= items.length} onClick={() => setPage((value) => value + 1)}>Next</button>
          </div>
        </div>}</div> : <EmptyState icon={HistoryIcon} title={q || category || language || severity ? 'No reports match these filters' : 'No analysis history yet'} description={q || category || language || severity ? 'Clear or change the filters to see other persisted reports.' : 'Your completed analyses will appear here with their categories, dates, and downloadable reports.'} action={<Link to="/analyzer" className="btn btn-primary">Start an analysis</Link>} />}
    </section>
  </>
}
