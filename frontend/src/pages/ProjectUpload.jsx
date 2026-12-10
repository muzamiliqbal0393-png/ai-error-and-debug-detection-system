import { useCallback, useRef, useState } from 'react'
import { Archive, FileCode2, FolderTree, Loader2, ShieldAlert, Upload, TriangleAlert } from 'lucide-react'
import { api } from '../services/api'
import { Badge, EmptyState, PageHeader, SeverityBadge } from '../components/UI'

const LIMITS = [
  'Archives are extracted in memory — nothing is written to disk, imported, or executed.',
  'Path traversal, absolute paths, symlinks, binary entries, and ZIP-bomb ratios are rejected.',
  'Build output, dependency folders, and non-source files are skipped and listed, never silently dropped.',
]

export default function ProjectUpload() {
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [dragging, setDragging] = useState(false)
  const input = useRef(null)

  const send = useCallback(async (file) => {
    if (!file) return
    setBusy(true); setError(''); setResult(null)
    try {
      const data = await api.projectUpload(file)
      setResult(data)
    } catch (err) {
      setError(err.message)
    } finally { setBusy(false) }
  }, [])

  const onDrop = (event) => {
    event.preventDefault(); setDragging(false)
    send(event.dataTransfer.files?.[0])
  }

  return <>
    <PageHeader eyebrow="MULTI-FILE ANALYSIS" title="Project Upload"
      description="Zip a Python, Java, or C++ project and analyze every source file together with a real dependency map." />

    <div className="project-grid">
      <section className="card scroll-reveal reveal-left">
        <div className="card-header"><div><h2>Upload a .zip archive</h2><p>Safe extraction with per-file findings</p></div><Archive /></div>
        <div className={`dropzone ${dragging ? 'dragging' : ''}`}
          onDragOver={(e) => { e.preventDefault(); setDragging(true) }}
          onDragLeave={() => setDragging(false)} onDrop={onDrop}
          onClick={() => input.current?.click()} role="button" tabIndex={0}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') input.current?.click() }}>
          <input ref={input} type="file" accept=".zip" hidden onChange={(e) => send(e.target.files?.[0])} />
          {busy ? <Loader2 className="spin" /> : <Upload />}
          <strong>{busy ? 'Extracting and analyzing…' : 'Drop a project archive here'}</strong>
          <span>or click to choose a file · .zip only · max 20 MB</span>
        </div>
        <ul className="limit-list">{LIMITS.map((line) => <li key={line}><ShieldAlert />{line}</li>)}</ul>
        {error && <div className="inline-error"><TriangleAlert />{error}</div>}
      </section>

      <section className="card">
        <div className="card-header"><div><h2>What gets analyzed</h2><p>Supported languages per file</p></div></div>
        <div className="lang-chips">
          {['.py', '.java', '.cpp', '.cc', '.cxx', '.h', '.hpp', '.js'].map((ext) => <span key={ext}><FileCode2 />{ext}</span>)}
        </div>
        <p className="muted-note">Language is detected per file from its extension, so mixed-language projects work.
          Files are analyzed independently and then linked through imports and shared symbols.</p>
      </section>
    </div>

    {result && <>
      <section className="card">
        <div className="card-header"><div><h2>Project summary</h2><p>{result.filename} · {result.totals.files_analyzed} of {result.totals.files} files analyzed</p></div>
          <Badge tone="neutral">not executed</Badge></div>
        <div className="stats-grid compact">
          <div className="stat"><strong>{result.totals.files}</strong><span>source files</span></div>
          <div className="stat"><strong>{result.totals.findings}</strong><span>findings</span></div>
          <div className="stat"><strong>{Object.keys(result.languages).length}</strong><span>languages</span></div>
          <div className="stat"><strong>{result.totals.skipped_count}</strong><span>skipped entries</span></div>
        </div>
        <div className="severity-row">
          {Object.entries(result.totals.by_severity).map(([name, count]) => (
            <span key={name}><SeverityBadge severity={name} /><strong>{count}</strong></span>
          ))}
          {!Object.keys(result.totals.by_severity).length && <span className="muted-note">No findings in these files.</span>}
        </div>
      </section>

      <section className="card">
        <div className="card-header"><div><h2>Files</h2><p>Findings are attributed to their real path</p></div><FolderTree /></div>
        <div className="table-wrap"><table className="data-table">
          <thead><tr><th>File</th><th>Language</th><th>Lines</th><th>Findings</th></tr></thead>
          <tbody>{result.files.map((file) => (
            <tr key={file.path}><td className="mono">{file.path}</td><td><Badge tone="neutral">{file.language}</Badge></td>
              <td>{file.lines}</td><td>{file.findings}</td></tr>
          ))}</tbody>
        </table></div>
      </section>

      <section className="card">
        <div className="card-header"><div><h2>Dependency map</h2><p>Imports and shared symbols detected across files</p></div></div>
        {result.dependency_map.edges.length
          ? <div className="table-wrap"><table className="data-table">
            <thead><tr><th>From</th><th>To</th><th>Kind</th><th>Symbol</th></tr></thead>
            <tbody>{result.dependency_map.edges.map((edge, index) => (
              <tr key={`${edge.from}-${edge.to}-${edge.symbol}-${index}`}>
                <td className="mono">{edge.from}</td><td className="mono">{edge.to}</td>
                <td><Badge tone="neutral">{edge.kind}</Badge></td><td className="mono">{edge.symbol}</td>
              </tr>
            ))}</tbody>
          </table></div>
          : <EmptyState title="No cross-file references found" message="The files may be independent units; per-file findings are still listed above." />}
      </section>

      {result.totals.skipped.length > 0 && <section className="card">
        <div className="card-header"><div><h2>Skipped entries</h2><p>Reported so nothing disappears silently</p></div></div>
        <div className="table-wrap"><table className="data-table">
          <thead><tr><th>Entry</th><th>Reason</th></tr></thead>
          <tbody>{result.totals.skipped.map((item) => (
            <tr key={item.path}><td className="mono">{item.path}</td><td>{item.reason}</td></tr>
          ))}</tbody>
        </table></div>
      </section>}
    </>}
  </>
}
