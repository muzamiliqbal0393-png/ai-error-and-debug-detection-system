import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, Check, CheckCheck, ChevronRight, ClipboardCheck, Code2, FileCode2, GraduationCap, LoaderCircle, RotateCcw, ShieldCheck, X } from 'lucide-react'
import { api } from '../services/api'
import { Badge, CategoryBadge, EmptyState, ErrorState, LoadingState, PageHeader } from '../components/UI'
import { useToast } from '../components/Toast'

const LANGUAGE_LABEL = { cpp: 'C++', python: 'Python', java: 'Java', javascript: 'JavaScript' }

/**
 * Review queue for developer-accepted fixes.
 *
 * Nothing here is cosmetic: an approval is what allows a fix to reach
 * ml/training/export_feedback.py and then the retraining corpus. The two checks a reviewer is
 * asked to make are exactly the two the exporter enforces - the patch must differ from the
 * original, and it must be a real improvement rather than a shuffle.
 */
export default function ReviewQueue() {
  const [pending, setPending] = useState(null)
  const [reviewed, setReviewed] = useState(null)
  const [error, setError] = useState('')
  const [selectedId, setSelectedId] = useState(null)
  const [busy, setBusy] = useState(null)
  const [note, setNote] = useState('')
  const [showReviewed, setShowReviewed] = useState(false)
  // Kept after a decision so the reviewer still sees the outcome banner for the item just judged,
  // instead of the panel silently jumping to the next item in the queue.
  const [justDecided, setJustDecided] = useState(null)
  const notify = useToast()

  const load = useCallback((keepId = null) => {
    setError('')
    Promise.all([api.pendingFeedback(), api.feedbackReviewed()])
      .then(([queue, done]) => {
        setPending(queue.items)
        setReviewed(done.items)
        setSelectedId((current) => {
          const wanted = keepId || current
          const all = [...queue.items, ...done.items]
          return all.find((item) => item.id === wanted)?.id || queue.items[0]?.id || done.items[0]?.id || null
        })
      })
      .catch((err) => setError(err.message))
  }, [])

  useEffect(() => { load() }, [load])

  const items = showReviewed ? (reviewed || []) : (pending || [])
  const selected = useMemo(() => items.find((item) => item.id === selectedId) || items[0] || null, [items, selectedId])

  const decide = async (decision) => {
    if (!selected) return
    setBusy(selected.id)
    try {
      const result = await api.reviewFeedback(selected.id, decision, note)
      notify(decision === 'approve'
        ? (result.eligible_for_training ? 'Approved - this fix can now enter the training corpus' : 'Approved, but it is not eligible: the patch is unchanged or empty')
        : 'Rejected - it will never reach training data', decision === 'approve' ? 'success' : 'error')
      setJustDecided({ id: selected.id, decision, eligible: result.eligible_for_training })
      setNote('')
      // The item leaves the pending queue the moment it is judged, so follow it into the
      // Reviewed tab — otherwise the panel silently swaps to an unrelated fix.
      setShowReviewed(true)
      load(selected.id)
    } catch (err) { notify(err.message, 'error') } finally { setBusy(null) }
  }

  const header = <PageHeader
    eyebrow="CONTROLLED LEARNING LOOP"
    title="Review Queue"
    description="Developer-accepted fixes wait here. Only what a reviewer approves is exported to the training corpus — a wrong fix taught back would make the next answer worse."
    actions={<div className="review-actions">
      <button className={`btn ${showReviewed ? 'btn-secondary' : 'btn-primary'}`} onClick={() => { setShowReviewed(false); setSelectedId(null) }}>
        <ClipboardCheck /> Pending {pending ? `(${pending.length})` : ''}
      </button>
      <button className={`btn ${showReviewed ? 'btn-primary' : 'btn-secondary'}`} onClick={() => { setShowReviewed(true); setSelectedId(null) }}>
        <CheckCheck /> Reviewed {reviewed ? `(${reviewed.length})` : ''}
      </button>
    </div>} />

  if (error) return <>{header}<ErrorState message={error} retry={load} /></>
  if (!pending || !reviewed) return <>{header}<LoadingState /></>

  return <>
    {header}
    <div className="review-layout">
      <section className="card review-list">
        <div className="review-list-head">
          <strong>{showReviewed ? 'Reviewed' : 'Waiting for a decision'}</strong>
          <span>{items.length} item{items.length === 1 ? '' : 's'}</span>
        </div>
        {!items.length
          ? <EmptyState icon={ClipboardCheck}
              title={showReviewed ? 'Nothing reviewed yet' : 'The queue is empty'}
              description={showReviewed
                ? 'Approve or reject a fix and it will be listed here with its training eligibility.'
                : 'Accept a suggested fix on an analysis page and it will arrive here for review.'}
              action={<Link to="/analyzer" className="btn btn-primary">Open the analyzer</Link>} />
          : <div className="review-items">{items.map((item) => <button key={item.id}
              className={`review-item ${selected?.id === item.id ? 'selected' : ''}`}
              onClick={() => setSelectedId(item.id)}>
              <div className="review-item-top">
                <Badge tone={item.action === 'accepted' ? 'low' : 'neutral'}>{item.action}</Badge>
                <CategoryBadge category={item.error_type} />
                {item.eligible_for_training && <Badge tone="category-syntax">training</Badge>}
                <span className="line-chip">{item.diff_lines} diff</span>
              </div>
              <strong>{item.analysis_filename || 'Untitled snippet'}</strong>
              <code>{LANGUAGE_LABEL[item.language] || item.language || 'unknown'} · {new Date(item.created_at).toLocaleString()}</code>
            </button>)}</div>}
      </section>

      <section className="card review-detail">
        {!selected ? <EmptyState icon={FileCode2} title="Select an item" description="Pick a fix on the left to review its diff." />
          : <>
            <div className="review-detail-head">
              <div>
                <div className="detail-badges">
                  <CategoryBadge category={selected.error_type} />
                  <Badge tone="neutral">{LANGUAGE_LABEL[selected.language] || selected.language}</Badge>
                  {selected.reviewed ? <Badge tone="low">reviewed</Badge> : <Badge tone="category-syntax">pending</Badge>}
                </div>
                <h2>{selected.analysis_filename || 'Untitled snippet'}</h2>
                <p className="review-sub">{selected.diff_lines} line{selected.diff_lines === 1 ? '' : 's'} differ ·
                  accepted {new Date(selected.created_at).toLocaleString()}</p>
              </div>
              <Link className="btn btn-secondary btn-sm" to={`/analysis/${selected.analysis_id}`}>
                <Code2 /> Full analysis <ChevronRight />
              </Link>
            </div>

            <div className="review-checks">
              <div className={selected.diff_lines ? 'ok' : 'bad'}>
                {selected.diff_lines ? <Check /> : <X />}
                <span><strong>Patch changes the code</strong>
                  <small>{selected.diff_lines ? `${selected.diff_lines} line(s) differ from the original` : 'identical to the original - nothing to learn'}</small></span>
              </div>
              <div className={selected.fixed_code?.trim() ? 'ok' : 'bad'}>
                {selected.fixed_code?.trim() ? <Check /> : <X />}
                <span><strong>Patch is not empty</strong>
                  <small>{selected.fixed_code?.trim() ? 'the suggested replacement exists' : 'there is nothing to approve'}</small></span>
              </div>
              <div className="ok">
                <ShieldCheck />
                <span><strong>Compile check at export</strong>
                  <small>the exporter re-compiles before training, so a broken patch is refused</small></span>
              </div>
            </div>

            <div className="review-diff">
              <div>
                <span className="diff-head"><i className="before-dot" /> REMOVED</span>
                <pre className="review-code removed">{selected.removed_lines?.length ? selected.removed_lines.join('\n') : '— no lines removed —'}</pre>
              </div>
              <div>
                <span className="diff-head"><i className="after-dot" /> ADDED</span>
                <pre className="review-code added">{selected.added_lines?.length ? selected.added_lines.join('\n') : '— no lines added —'}</pre>
              </div>
            </div>

            {selected.comment && <div className="review-comment"><strong>Developer note</strong><p>{selected.comment}</p></div>}

            {!selected.reviewed && <>
              <label className="review-note">
                <span>Reviewer note (optional, stored with the record)</span>
                <textarea rows={2} value={note} onChange={(event) => setNote(event.target.value)}
                  placeholder="Why you approved or rejected this fix" />
              </label>
              <div className="review-decide">
                <button className="btn btn-success" disabled={busy === selected.id} onClick={() => decide('approve')}>
                  {busy === selected.id ? <LoaderCircle className="spin" /> : <GraduationCap />} Approve for training
                </button>
                <button className="btn btn-danger-ghost" disabled={busy === selected.id} onClick={() => decide('reject')}>
                  <X /> Reject
                </button>
                <span className="review-hint"><AlertTriangle /> Approving adds this pair to the next export; it does not retrain anything by itself.</span>
              </div>
            </>}

            {justDecided?.id === selected.id && <div className={`review-outcome ${justDecided.decision === 'reject' ? 'ineligible' : ''}`}>
              <CheckCheck /><span><strong>{justDecided.decision === 'approve' ? 'Approved just now' : 'Rejected just now'}</strong>
                <small>Moved to the Reviewed tab. This is the decision that will be seen by the exporter.</small></span>
            </div>}

            {selected.reviewed && <div className={`review-outcome ${selected.eligible_for_training ? 'eligible' : 'ineligible'}`}>
              {selected.eligible_for_training
                ? <><GraduationCap /><span><strong>Eligible for training</strong>
                    <small>It will be exported by <code>ml/training/export_feedback.py</code> and re-compiled before it is used.</small></span></>
                : <><RotateCcw /><span><strong>Not eligible</strong>
                    <small>Approved but unusable — the patch is unchanged or empty, so it carries no signal.</small></span></>}
            </div>}
          </>}
      </section>
    </div>
  </>
}
