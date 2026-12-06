import { useEffect, useState } from 'react'
import { Check, KeyRound, RefreshCw, Save, Server, ShieldCheck, TriangleAlert } from 'lucide-react'
import { api, getApiToken, setApiToken } from '../services/api'
import { Badge, ErrorState, LoadingState, PageHeader } from '../components/UI'

function Row({ label, value }) {
  return <tr><td>{label}</td><td className="mono">{value == null ? '—' : String(value)}</td></tr>
}

export default function Settings() {
  const [token, setToken] = useState(getApiToken())
  const [saved, setSaved] = useState(false)
  const [health, setHealth] = useState(null)
  const [error, setError] = useState('')
  const [models, setModels] = useState(null)

  const load = () => {
    setError('')
    Promise.all([api.health(), api.models().catch(() => null)])
      .then(([h, m]) => { setHealth(h); setModels(m) })
      .catch((err) => setError(err.message))
  }
  useEffect(load, [])

  const save = () => {
    setApiToken(token.trim())
    setSaved(true)
    setTimeout(() => setSaved(false), 2500)
    load()
  }

  if (error) return <ErrorState message={error} retry={load} />
  if (!health) return <LoadingState full label="Reading deployment settings…" />

  const security = health.security || {}
  const limits = health.limitations || []

  return <>
    <PageHeader eyebrow="DEPLOYMENT CONTROLS" title="Project Settings"
      description="Authentication, rate limits and the runtime state reported by the live backend." />

    <div className="settings-grid">
      <section className="card">
        <div className="card-header"><div><h2>API token</h2>
          <p>Only needed when the deployment enables authentication</p></div><KeyRound /></div>
        <p className="muted-note"><ShieldCheck />
          {security.authentication_enabled
            ? 'This backend requires a bearer token. Requests without one return 401.'
            : 'This backend is running with authentication disabled (single-user academic demo). A token is not required, and is still sent if you provide one.'}
        </p>
        <div className="field-row">
          <input type="password" className="text-input" placeholder="paste deployment token"
            value={token} onChange={(event) => setToken(event.target.value)} aria-label="API token" />
          <button className="btn btn-primary" onClick={save}>{saved ? <Check /> : <Save />}{saved ? 'Saved' : 'Save token'}</button>
        </div>
        <p className="muted-note">The token is stored in this browser's localStorage only. It is never written to the
          repository and never returned by any endpoint.</p>
        {token && <button className="btn btn-ghost btn-sm" onClick={() => { setToken(''); setApiToken(''); load() }}>Clear token</button>}
      </section>

      <section className="card">
        <div className="card-header"><div><h2>Security state</h2><p>Reported by /api/health</p></div><ShieldCheck /></div>
        <div className="table-wrap"><table className="data-table">
          <tbody>
            <Row label="Authentication" value={security.authentication_enabled ? 'enabled' : 'disabled'} />
            <Row label="Configured tokens" value={security.configured_tokens} />
            <Row label="Roles in use" value={(security.roles || []).join(', ') || 'none'} />
            <Row label="Rate limiting" value={security.rate_limiting_enabled ? security.rate_limit : 'disabled'} />
            <Row label="Limitation" value={security.limitation} />
          </tbody>
        </table></div>
      </section>
    </div>

    <section className="card">
      <div className="card-header"><div><h2>Runtime</h2><p>Real values from the running API</p></div>
        <button className="btn btn-ghost btn-sm" onClick={load}><RefreshCw />Refresh</button></div>
      <div className="table-wrap"><table className="data-table">
        <tbody>
          <Row label="Status" value={health.status} />
          <Row label="Version" value={health.version} />
          <Row label="Database" value={`${health.database} (${health.database_engine || 'unknown engine'})`} />
          <Row label="Runtime mode" value={health.runtime_mode} />
          <Row label="Host execution of submitted code" value={health.untrusted_code_execution ? 'ENABLED' : 'disabled'} />
          <Row label="Sandbox execution" value={health.sandbox_execution_enabled ? 'enabled' : 'disabled'} />
        </tbody>
      </table></div>
      {limits.length > 0 && <ul className="limit-list" style={{ marginTop: 14 }}>
        {limits.map((line) => <li key={line}><TriangleAlert />{line}</li>)}
      </ul>}
    </section>

    {models?.models && <section className="card">
      <div className="card-header"><div><h2>Model state</h2><p>No fallback is ever hidden</p></div><Server /></div>
      <div className="table-wrap"><table className="data-table">
        <thead><tr><th>Model</th><th>State</th><th>Target</th><th>Message</th></tr></thead>
        <tbody>{Object.entries(models.models).map(([name, info]) => (
          <tr key={name}><td><strong>{name}</strong></td>
            <td><Badge tone={info.state === 'configured_lazy' ? 'green' : 'neutral'}>{info.state}</Badge></td>
            <td className="mono">{info.configured_target || '—'}</td><td>{info.message}</td></tr>
        ))}</tbody>
      </table></div>
    </section>}
  </>
}
