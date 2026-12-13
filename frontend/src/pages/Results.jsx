import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { ArrowLeft, BookOpen, Bot, CheckCircle2, ChevronRight, CircleAlert, Copy, Download, FileCheck2, FileText, GitCompareArrows, Info, Lightbulb, Link2, LoaderCircle, MessageSquareText, Search, ShieldCheck, Sparkles, ThumbsDown, ThumbsUp, WandSparkles } from 'lucide-react'
import { api, downloadAnalysisMarkdown, downloadAnalysisPdf, downloadJson, downloadText } from '../services/api'
import { Badge, CategoryBadge, EmptyState, ErrorState, LoadingState, PageHeader, SeverityBadge } from '../components/UI'
import CodeEditor from '../editor/CodeEditor'
import { useToast } from '../components/Toast'
import { useAuth } from '../context/AuthContext'

const extensions = { python: 'py', java: 'java', cpp: 'cpp', javascript: 'js' }
const severityRank = { critical: 0, high: 1, medium: 2, low: 3 }

export default function Results() {
  const { id } = useParams(), notify = useToast(), navigate = useNavigate(), location = useLocation()
  const { isAuthenticated } = useAuth()
  const [report, setReport] = useState(null), [error, setError] = useState(''), [selectedId, setSelectedId] = useState(null)
  const [fixedPreview, setFixedPreview] = useState(''), [fixLoading, setFixLoading] = useState(false), [applied, setApplied] = useState(false)
  const [explanation, setExplanation] = useState(null), [explainLoading, setExplainLoading] = useState(false), [feedback, setFeedback] = useState(null)
  const [filter, setFilter] = useState('all'), [severityFilter, setSeverityFilter] = useState('all')
  const [query, setQuery] = useState(''), [sort, setSort] = useState('severity'), [exporting, setExporting] = useState(false), [manualGuidance, setManualGuidance] = useState(null)
  const load = useCallback(() => api.analysis(id).then((data) => { setReport(data); setSelectedId(data.findings[0]?.id || null) }).catch((err) => setError(err.message)), [id])
  useEffect(() => { load() }, [load])
  const selected = report?.findings.find((item) => item.id === selectedId)
  useEffect(() => {
    const pendingKey = `debugmind.pendingFix.${id}`
    const pending = isAuthenticated ? sessionStorage.getItem(pendingKey) : null
    if (pending && report?.source_code && pending !== report.source_code) {
      setFixedPreview(pending)
      setApplied(true)
      sessionStorage.removeItem(pendingKey)
      notify('Signed in! Your fixed code is restored — click Corrected code to download.', 'success', 7000)
    } else {
      setFixedPreview(report?.source_code || '')
      setApplied(false)
    }
    setExplanation(null); setFeedback(null); setManualGuidance(null)
  }, [selectedId, report?.source_code, id, isAuthenticated, notify])
  const visible = useMemo(() => {
    if (!report) return []
    const needle = query.trim().toLowerCase()
    return report.findings.filter((item) => {
      if (filter !== 'all' && item.category !== filter) return false
      if (severityFilter !== 'all' && item.severity !== severityFilter) return false
      if (needle && !`${item.description} ${item.code} ${item.reason} ${item.suggestion} ${item.source} ${item.line}`.toLowerCase().includes(needle)) return false
      return true
    }).sort((a, b) => {
      if (sort === 'line') return a.line - b.line || (severityRank[a.severity] ?? 9) - (severityRank[b.severity] ?? 9)
      if (sort === 'confidence') return b.confidence - a.confidence || a.line - b.line
      return (severityRank[a.severity] ?? 9) - (severityRank[b.severity] ?? 9) || a.line - b.line
    })
  }, [report, filter, severityFilter, query, sort])
  useEffect(() => {
    if (!visible.some((item) => item.id === selectedId)) setSelectedId(visible[0]?.id || null)
  }, [visible, selectedId])
  if (error) return <ErrorState message={error} retry={load} />
  if (!report) return <LoadingState full label="Loading persisted analysis report…" />
  const requestFix = async () => {
    setFixLoading(true)
    try {
      const result = await api.fix({ analysis_id: report.id, error_id: selected.id, use_ai: true })
      if (result.manual_only || !result.fixed_code) {
        setManualGuidance({ line: selected.line, suggestion: result.suggestion || selected.suggestion, message: result.message })
        notify(result.message || 'Apply the written suggestion manually for this finding.', 'info', 8000)
      } else {
        setManualGuidance(null)
        setFixedPreview(result.fixed_code); setApplied(true)
        notify(`${result.fix_source === 'codet5' ? 'CodeT5' : 'Deterministic'} patch generated—review before accepting`)
      }
    }
    catch (err) { notify(err.message, 'error', 8000) } finally { setFixLoading(false) }
  }
  const autoFixAll = async () => {
    setFixLoading(true)
    try {
      const base = fixedPreview && fixedPreview !== report.source_code ? fixedPreview : report.source_code
      const result = await api.repairLoop({ code: base, language: report.language, filename: report.filename, max_iterations: 4, use_ai_repair: true })
      if (result.code && result.code !== base) {
        setFixedPreview(result.code); setApplied(true)
        notify(`Auto-repaired ${result.resolved_findings || 0} issue(s) across the file—review diff before accepting`)
      } else {
        notify('No additional automated rewrites applied beyond current fixes', 'info', 7000)
      }
    }
    catch (err) { notify(err.message, 'error', 8000) } finally { setFixLoading(false) }
  }
  const explain = async () => {
    setExplainLoading(true)
    try { const result = await api.explain({ code: report.source_code, language: report.language, category: selected.category, description: selected.description, line: selected.line, suggestion: selected.suggestion }); setExplanation(result) }
    catch (err) { notify(err.message, 'error') } finally { setExplainLoading(false) }
  }
  const sendFeedback = async (action) => {
    try { await api.feedback({ analysis_id: report.id, error_id: selected.id, action, original_code: report.source_code, fixed_code: fixedPreview, error_type: selected.category }); setFeedback(action); notify(action === 'accepted' ? 'Fix accepted and stored for controlled review' : 'Fix rejection recorded for controlled review') }
    catch (err) { notify(err.message, 'error') }
  }
  const requireAccountForDownload = (actionFn) => {
    if (!isAuthenticated) {
      try { sessionStorage.setItem(`debugmind.pendingFix.${report.id}`, fixedPreview) } catch { /* ignore */ }
      notify('Please sign up first — then your file will download.', 'info', 7000)
      navigate(`/register?next=${encodeURIComponent(location.pathname + location.search)}`)
      return
    }
    actionFn()
  }
  const exportMarkdown = () => requireAccountForDownload(async () => {
    setExporting(true)
    try { await downloadAnalysisMarkdown(report.id); notify('Markdown report downloaded') }
    catch (err) { notify(err.message, 'error') } finally { setExporting(false) }
  })
  const exportPdf = () => requireAccountForDownload(async () => {
    setExporting(true)
    try { await downloadAnalysisPdf(report.id); notify('PDF report downloaded') }
    catch (err) { notify(err.message, 'error') } finally { setExporting(false) }
  })
  const exportJson = () => requireAccountForDownload(() => downloadJson(report, `debugmind-report-${report.id.slice(0, 8)}.json`))
  const downloadCorrected = () => requireAccountForDownload(() => downloadText(fixedPreview, `fixed-${filename}`))
  const filename = report.filename || `corrected.${extensions[report.language]}`
  return <>
    <div className="results-back"><Link to="/analyzer"><ArrowLeft /> New analysis</Link><span>/</span><span>Report {report.id.slice(0, 8)}</span></div>
    <PageHeader eyebrow="STRUCTURED DEBUGGING REPORT" title={report.filename || 'Source analysis'} description={`${report.language === 'cpp' ? 'C++' : report.language === 'javascript' ? 'JavaScript' : report.language} · ${new Date(report.created_at).toLocaleString()} · ${report.duration_ms.toFixed(1)} ms`} actions={<div className="results-actions"><button className="btn btn-secondary" onClick={async () => { try { await navigator.clipboard.writeText(`${window.location.origin}/analysis/${report.id}`); notify('Shareable report link copied') } catch (err) { notify(err.message, 'error') } }}><Link2 /> Share</button><button className="btn btn-secondary" disabled={exporting} onClick={exportPdf}>{exporting ? <LoaderCircle className="spin" /> : <FileText />} PDF</button><button className="btn btn-secondary" disabled={exporting} onClick={exportMarkdown}>{exporting ? <LoaderCircle className="spin" /> : <FileText />} {exporting ? 'Exporting…' : 'Markdown'}</button><button className="btn btn-secondary" onClick={exportJson}><Download /> JSON</button><button className="btn btn-primary" disabled={!fixedPreview || fixedPreview === report.source_code} onClick={downloadCorrected}><FileCheck2 /> Corrected code</button></div>} />
    <div className="result-summary-grid"><div className="summary-total card"><div className={`summary-score ${report.summary.total ? '' : 'clean'}`}>{report.summary.total}</div><div><strong>Total findings</strong><span>{report.summary.analysis_mode.replaceAll('_', ' ')}</span></div></div>{['critical', 'high', 'medium', 'low'].map((severity) => <div className="summary-severity card" key={severity}><SeverityBadge severity={severity} /><strong>{report.summary.by_severity[severity] || 0}</strong><span>{severity} severity</span></div>)}</div>
    <div className="report-integrity"><ShieldCheck /><span><strong>Host execution:</strong> disabled</span><i /><span><strong>Analysis mode:</strong> {report.summary.analysis_mode.replaceAll('_', ' ')}</span><i /><span><strong>Fixes available:</strong> {report.summary.fixes_available}</span><i /><span><strong>AI class:</strong> {report.model_status.ai_classification ? `${report.model_status.ai_classification.label} (${(report.model_status.ai_classification.confidence * 100).toFixed(1)}%)` : 'not run'}</span></div>
    {!report.findings.length ? <section className="card"><EmptyState icon={CheckCircle2} title="No findings from the enabled analyzers" description="This is not a proof that the code is defect-free. Review analyzer coverage and add focused tests for runtime behavior." action={<Link to="/analyzer" className="btn btn-primary">Analyze another file</Link>} /></section> : <div className="results-layout">
      <section className="card findings-panel"><div className="findings-header"><div className="findings-title"><h2>Detected issues</h2><Badge tone="neutral">{visible.length} / {report.findings.length}</Badge></div><div className="finding-tools"><label className="finding-search"><Search /><input aria-label="Search findings" placeholder="Search findings, code, or source…" value={query} onChange={(e) => setQuery(e.target.value)} /></label><div className="finding-filters"><select aria-label="Filter by category" value={filter} onChange={(e) => setFilter(e.target.value)}><option value="all">All categories</option><option value="syntax">Syntax</option><option value="runtime">Runtime</option><option value="logic">Logic</option><option value="security">Security</option></select><select aria-label="Filter by severity" value={severityFilter} onChange={(e) => setSeverityFilter(e.target.value)}><option value="all">All severities</option><option value="critical">Critical</option><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option></select><select aria-label="Sort findings" value={sort} onChange={(e) => setSort(e.target.value)}><option value="severity">Severity first</option><option value="line">Line number</option><option value="confidence">Confidence</option></select></div></div></div>{visible.length ? <div className="finding-list">{visible.map((finding) => <button key={finding.id} onClick={() => setSelectedId(finding.id)} className={`finding-list-item ${selectedId === finding.id ? 'selected' : ''}`}><div className="finding-item-top"><SeverityBadge severity={finding.severity} /><CategoryBadge category={finding.category} /><span className="line-chip">Line {finding.line}</span></div><strong>{finding.description}</strong><code>{finding.code || 'No source excerpt'}</code><div><span>{finding.source}</span><ChevronRight /></div></button>)}</div> : <EmptyState compact icon={Search} title="No matching findings" description="Clear the search or adjust category and severity filters." />}</section>
      {selected && <section className="finding-detail">
        <div className="card detail-card"><div className="detail-heading"><div><div className="detail-badges"><SeverityBadge severity={selected.severity} /><CategoryBadge category={selected.category} /><Badge tone="neutral">Line {selected.line}{selected.column ? `:${selected.column}` : ''}</Badge></div><h2>{selected.description}</h2></div><span className="confidence" title="Confidence of the producing tool or model">{Math.round(selected.confidence * 100)}%<small>confidence</small></span></div>
          <div className="problem-code"><div><span>PROBLEMATIC CODE</span><button onClick={() => { navigator.clipboard.writeText(selected.code); notify('Problematic line copied') }}><Copy /></button></div><pre><span>{selected.line}</span><code>{selected.code}</code></pre></div>
          <div className="explanation-grid"><div><span><CircleAlert /> Why it happens</span><p>{selected.reason}</p></div><div><span><Lightbulb /> Suggested solution</span><p>{selected.suggestion}</p></div></div>
          {selected.explanation && <div className="ai-explanation"><div><BookOpen /><strong>In plain words</strong><Badge tone="neutral">{selected.severity.toUpperCase()}</Badge></div><p>{selected.explanation.in_plain_words}</p><div><strong>What to change</strong><p>{selected.explanation.what_to_change}</p></div>{selected.explanation.example && <div><strong>Smallest fix, for example</strong><pre className="plain-example">{selected.explanation.example.code}</pre><small>{selected.explanation.example.comment}</small></div>}</div>}
          {selected.metadata?.location_precision && <div className="inline-note note-warning"><Info /> This line was inferred by CodeBERT and requires manual validation; it is not a parser-confirmed location.</div>}
          <button className="btn btn-secondary btn-sm" onClick={explain} disabled={explainLoading}>{explainLoading ? <LoaderCircle className="spin" /> : <MessageSquareText />} {explanation ? 'Refresh explanation' : 'Generate detailed explanation'}</button>
          {explanation && <div className="ai-explanation"><div><Bot /><strong>Detailed explanation</strong><Badge tone={explanation.model_generated ? 'category-syntax' : 'neutral'}>{explanation.model_generated ? 'StarCoder2 generated' : 'Rule-based fallback'}</Badge></div><p>{explanation.explanation}</p></div>}
        </div>
        <div className="card patch-card"><div className="card-header"><div><h2><GitCompareArrows /> Before / after</h2><p>Review the complete source—not only the changed line</p></div>{selected.fix_source && <Badge tone={selected.fix_source === 'codet5' ? 'category-syntax' : 'low'}>{selected.fix_source === 'codet5' ? 'CodeT5 patch' : 'Deterministic patch'}</Badge>}
            {selected.metadata?.patch_verified === true && <Badge tone="low">Compiled after patch</Badge>}
            {selected.metadata?.patch_rejected && <Badge tone="category-syntax">Patch rejected: would not compile</Badge>}
            {!selected.corrected_code && selected.metadata?.patch_review_required && <Badge tone="neutral">Manual fix required</Badge>}</div>
          <div className="diff-labels"><span><i className="before-dot" /> BEFORE · {filename}</span><span><i className="after-dot" /> AFTER · review required</span></div>
          <div className="diff-editors"><div><CodeEditor value={report.source_code} language={report.language} readOnly highlightLines={[selected.line]} markers={[selected]} height="340px" /></div><div><CodeEditor value={fixedPreview} onChange={setFixedPreview} language={report.language} height="340px" /></div></div>
          <div className="patch-actions"><div>{selected.corrected_code && !applied ? <button className="btn btn-primary" onClick={() => { setFixedPreview(selected.corrected_code); setApplied(true); notify('Suggested patch loaded into the after editor') }}><WandSparkles /> Apply Fix</button> : <button className="btn btn-primary" onClick={requestFix} disabled={fixLoading}>{fixLoading ? <LoaderCircle className="spin" /> : <Sparkles />} {applied ? 'Regenerate fix' : 'Request fix'}</button>}<button className="btn btn-secondary" onClick={autoFixAll} disabled={fixLoading}><WandSparkles /> Auto-fix all safe</button><button className="btn btn-secondary" onClick={() => { navigator.clipboard.writeText(fixedPreview); notify('Fixed code copied') }}><Copy /> Copy fixed code</button></div><div className="feedback-actions"><button className="btn btn-success" disabled={feedback !== null || fixedPreview === report.source_code} onClick={() => sendFeedback('accepted')}><ThumbsUp /> {feedback === 'accepted' ? 'Accepted' : 'Accept Fix'}</button><button className="btn btn-danger-ghost" disabled={feedback !== null || fixedPreview === report.source_code} onClick={() => sendFeedback('rejected')}><ThumbsDown /> {feedback === 'rejected' ? 'Rejected' : 'Reject Fix'}</button></div></div>
          {manualGuidance && <div className="inline-note note-warning"><Lightbulb /> <span><strong>Line {manualGuidance.line} guidance:</strong> {manualGuidance.suggestion}</span></div>}
          {selected.metadata?.patch_explanation && <div className="patch-disclaimer"><Info /> {selected.metadata.patch_explanation}</div>}
          <div className="patch-disclaimer"><Info /> Accepting stores feedback only. It does not trigger automatic retraining; a separate reviewer must approve eligibility.</div>
        </div>
      </section>}
    </div>}
  </>
}
