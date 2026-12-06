import { useEffect, useState } from 'react'
import { BarChart3, CheckCircle2, Info, TriangleAlert } from 'lucide-react'
import { api } from '../services/api'
import { Badge, EmptyState, ErrorState, LoadingState, PageHeader } from '../components/UI'

const LABELS = ['syntax', 'runtime', 'logic', 'security', 'no_error']
const pct = (value) => `${(value * 100).toFixed(1)}%`

function Metric({ label, value, hint }) {
  return <div className="metric-cell" title={hint}>
    <strong>{typeof value === 'number' ? pct(value) : value}</strong>
    <span>{label}</span>
  </div>
}

export default function Evaluation() {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [training, setTraining] = useState(null)

  useEffect(() => {
    let active = true
    Promise.all([api.metrics().catch(() => null), api.models().catch(() => null)])
      .then(([metrics, models]) => {
        if (!active) return
        setData(metrics)
        setTraining(models)
      })
      .catch((err) => active && setError(err.message))
    return () => { active = false }
  }, [])

  if (error) return <ErrorState message={error} />
  if (!data) return <LoadingState full label="Loading evaluation artifacts…" />

  const comparison = data.comparison
  const codebert = data.codebert_metrics

  return <>
    <PageHeader eyebrow="MEASURED, NOT ESTIMATED" title="Evaluation Results"
      description="Held-out performance of the trained CodeBERT adapter, compared against static-only and hybrid analysis." />

    {!comparison && !codebert && <EmptyState title="No evaluation artifacts yet"
      message="Run ml/evaluation/evaluate_v2.py after training to generate real metrics. Nothing is displayed until measurements exist." />}

    {comparison && <>
      <section className="card">
        <div className="card-header"><div><h2>Static vs AI vs Hybrid</h2>
          <p>{comparison.held_out_records} held-out records · checkpoint: {comparison.checkpoint}</p></div>
          <Badge tone="violet">held-out test split</Badge></div>
        <div className="table-wrap"><table className="data-table">
          <thead><tr><th>System</th><th>Accuracy</th><th>Precision (macro)</th><th>Recall (macro)</th><th>F1 (macro)</th></tr></thead>
          <tbody>{Object.entries(comparison.systems).map(([name, metrics]) => (
            <tr key={name}>
              <td><strong>{name}</strong></td>
              <td>{pct(metrics.accuracy)}</td>
              <td>{pct(metrics.precision_macro)}</td>
              <td>{pct(metrics.recall_macro)}</td>
              <td><strong>{pct(metrics.f1_macro)}</strong></td>
            </tr>
          ))}</tbody>
        </table></div>
        <p className="muted-note"><Info /> {comparison.method}</p>
      </section>

      <div className="eval-grid">
        <section className="card">
          <div className="card-header"><div><h2>Per-class F1 (AI only)</h2><p>Where the model actually works</p></div><BarChart3 /></div>
          <div className="table-wrap"><table className="data-table">
            <thead><tr><th>Class</th><th>Precision</th><th>Recall</th><th>F1</th><th>Support</th></tr></thead>
            <tbody>{LABELS.map((label) => {
              const row = comparison.systems['AI Models Only'].per_class[label]
              if (!row) return null
              const weak = row['f1-score'] < 0.4
              return <tr key={label} className={weak ? 'weak-row' : ''}>
                <td><strong>{label}</strong></td>
                <td>{pct(row.precision)}</td><td>{pct(row.recall)}</td>
                <td>{pct(row['f1-score'])} {weak && <TriangleAlert className="inline-icon" />}</td>
                <td>{row.support}</td>
              </tr>
            })}</tbody>
          </table></div>
        </section>

        <section className="card">
          <div className="card-header"><div><h2>Confusion matrix</h2><p>Rows = actual, columns = predicted</p></div></div>
          <div className="table-wrap"><table className="data-table matrix">
            <thead><tr><th />{LABELS.map((label) => <th key={label}>{label.slice(0, 6)}</th>)}</tr></thead>
            <tbody>{comparison.systems['AI Models Only'].confusion_matrix.map((row, i) => (
              <tr key={LABELS[i]}>
                <th>{LABELS[i]}</th>
                {row.map((value, j) => <td key={j} className={value ? (i === j ? 'diag' : 'offdiag') : ''}>{value}</td>)}
              </tr>
            ))}</tbody>
          </table></div>
        </section>
      </div>

      <section className="card limitations-card">
        <div className="card-header"><div><h2>Stated limitations</h2><p>Read these before quoting any number</p></div><TriangleAlert /></div>
        <ul>{comparison.limitations.map((line) => <li key={line}><TriangleAlert />{line}</li>)}</ul>
      </section>
    </>}

    {data.latest_models && <section className="card">
      <div className="card-header"><div><h2>Latest trained models (Colab GPU + 3-Language)</h2>
        <p>Measured validation &amp; held-out scores from current checkpoints on disk</p></div>
        <Badge tone="green">verified checkpoints</Badge></div>
      <div className="table-wrap"><table className="data-table">
        <thead><tr><th>Model</th><th>Scope</th><th>Records</th><th>Accuracy</th><th>F1</th></tr></thead>
        <tbody>{Object.entries(data.latest_models).map(([name, info]) => (
          <tr key={name}>
            <td><strong>{name}</strong></td>
            <td>{info.scope || '—'}</td>
            <td>{info.records ?? '—'}</td>
            <td>{typeof info.accuracy === 'number' ? pct(info.accuracy) : '—'}</td>
            <td><strong>{typeof info.f1_macro === 'number' ? pct(info.f1_macro) : '—'}</strong></td>
          </tr>
        ))}</tbody>
      </table></div>
    </section>}

    {codebert && !comparison && <section className="card">
      <div className="card-header"><div><h2>CodeBERT metrics</h2><p>Saved artifact</p></div><CheckCircle2 /></div>
      <div className="stats-grid compact">
        <Metric label="accuracy" value={codebert.accuracy} />
        <Metric label="precision (macro)" value={codebert.precision_macro} />
        <Metric label="recall (macro)" value={codebert.recall_macro} />
        <Metric label="F1 (macro)" value={codebert.f1_macro} />
      </div>
    </section>}

    {training?.models && <section className="card">
      <div className="card-header"><div><h2>Model provenance</h2><p>Reported by the live backend, not the UI</p></div></div>
      <div className="table-wrap"><table className="data-table">
        <thead><tr><th>Model</th><th>State</th><th>Configured target</th><th>Message</th></tr></thead>
        <tbody>{Object.entries(training.models).map(([name, info]) => (
          <tr key={name}><td><strong>{name}</strong></td><td><Badge tone={info.state === 'configured_lazy' ? 'green' : 'neutral'}>{info.state}</Badge></td>
            <td className="mono">{info.configured_target || '—'}{info.checkpoint_kind ? ` (${info.checkpoint_kind})` : ''}</td>
            <td>{info.message}</td></tr>
        ))}</tbody>
      </table></div>
    </section>}
  </>
}
