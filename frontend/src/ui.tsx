import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { api, CATEGORY, pct, rupees, STANCE, times, type Category, type CheckRow, type Next, type Stance } from './api'

export const Err = ({ e }: { e: unknown }) => e ? <p className="error" role="alert">{e instanceof Error ? e.message : String(e)}</p> : null
export const Loading = () => <p className="mute">Loading…</p>

export function Modal({ onClose, children, wide, label }: { onClose: () => void; children: ReactNode; wide?: boolean; label: string }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { ref.current?.showModal() }, [])
  return <dialog ref={ref} className={wide ? 'wide' : ''} aria-label={label} onClose={onClose}
    onClick={e => { if (e.target === ref.current) ref.current?.close() }}>{children}</dialog>
}

export const PHASES = [['upcoming', 'Opens soon'], ['open', 'Open'], ['last_day', 'Last day'], ['closed', 'Closed'], ['allotment', 'Allotment'], ['listing', 'Listing'], ['listed', 'Listed']]
const TONE: Record<string, string> = { open: 'info', last_day: 'warn', allotment: 'info', listing: 'info' }
export const Phase = ({ phase, label }: { phase: string; label: string }) => <span className={'tag ' + (TONE[phase] ?? '')}>{label}</span>

export const StanceTag = ({ s, source }: { s: Stance | null; source?: string | null }) => s ? <span className={'tag ' + STANCE[s][0]}>{STANCE[s][1]}{source === 'ai' && ', by AI'}</span> : <span className="tag">Not recorded</span>

/** One click after watching. Your reading always beats the AI's. */
export function StancePick({ symbol, current, videoId, onDone }: { symbol: string; current: Stance | null; videoId: string | null; onDone?: () => void }) {
  const qc = useQueryClient()
  const m = useMutation({ mutationFn: (stance: Stance | null) => api(`issues/${symbol}/view`, 'POST', { stance, video_id: videoId }), onSuccess: () => { qc.invalidateQueries(); onDone?.() } })
  return <div className="stack"><div className="row" role="group" aria-label="His view">{(Object.keys(STANCE) as Stance[]).map(k =>
    <button key={k} type="button" className={'btn' + (k === current ? ' main' : '')} aria-pressed={k === current} disabled={m.isPending} onClick={() => m.mutate(k === current ? null : k)}>{STANCE[k][1]}</button>)}</div><Err e={m.error} /></div>
}

const LABEL: Record<string, string> = {  applied: 'I applied', skip: 'Skip it', allotted: 'Got shares', not_allotted: 'No shares', undo: 'Undo' }

/** The buttons the rules allow right now. Recording something here never places or cancels a bid. */
export function Actions({ symbol, next, lot, price, suggested, video }: { video?: { id: string; url: string; title: string } | null; symbol: string; next: Next; lot: number | null; price: number; suggested?: Category }) {
  const qc = useQueryClient()
  const [ask, setAsk] = useState<string | null>(null)
  const [category, setCategory] = useState<Category>(suggested ?? 'big_hni')
  const least = lot ? (Math.floor(200000 / (price * lot)) + 1) * lot : 0
  const [shares, setShares] = useState(String(least || ''))
  const m = useMutation({
    mutationFn: (b: { action: string; category?: string; shares?: number }) => api(`issues/${symbol}/action`, 'POST', b),
    onSuccess: () => { setAsk(null); qc.invalidateQueries() },
  })
  const seen = useMutation({ mutationFn: () => api(`issues/${symbol}/view`, 'POST', { watched: true }), onSuccess: () => qc.invalidateQueries() })
  if (!next.buttons.length) return null
  return <div className="row">
    {next.buttons.map(b => b === 'watch' ? video && <span key={b} className="row"><a className={'btn' + (next.urgent ? '' : ' main')} href={video.url} target="_blank" rel="noreferrer">Watch</a><button className="btn" disabled={seen.isPending} onClick={() => seen.mutate()}>Seen it</button></span> : <button key={b} disabled={m.isPending} className={b === 'undo' ? 'link' : 'btn' + (next.urgent && (b === 'applied' || b === 'allotted') ? ' main' : '')}
      onClick={() => b === 'applied' || b === 'allotted' ? setAsk(b) : m.mutate({ action: b })}>{LABEL[b]}</button>)}
    {!ask && <Err e={m.error} />}
    {ask && <Modal label={LABEL[ask]} onClose={() => setAsk(null)}>
      <form className="stack" onSubmit={e => { e.preventDefault(); m.mutate(ask === 'applied' ? { action: ask, category } : { action: ask, shares: Number(shares) }) }}>
        {ask === 'applied' ? <>
          <h2>Record your application</h2>
          <p className="mute small">This only updates the tracker. Place the bid itself through your bank or broker.</p>
          <label className="field">Category<select value={category} onChange={e => setCategory(e.target.value as Category)}>
            {Object.entries(CATEGORY).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        </> : <>
          <h2>Shares you received</h2>
          <label className="field">Number of shares<input autoFocus type="number" min={1} value={shares} onChange={e => setShares(e.target.value)} required /></label>
          <p className="mute small">Worth {rupees(Number(shares) * price)} at the issue price.</p>
        </>}
        <Err e={m.error} />
        <div className="row"><button className="btn main" disabled={m.isPending}>Save</button><button type="button" className="btn" onClick={() => setAsk(null)}>Cancel</button></div>
      </form>
    </Modal>}
  </div>
}

export const checkText = (c: CheckRow) => c.value == null ? 'unknown' : c.unit === '%' ? pct(c.value, true) : times(c.value)

export function Checks({ rows }: { rows: CheckRow[] }) {
  return <ul className="checks">{rows.map(c => <li key={c.name}><b className={c.ok ? 'good' : 'bad'} aria-label={c.ok ? 'Passed' : 'Not met'}>{c.ok ? '✓' : '✗'}</b><div>{c.name}<span className="mute small num">{checkText(c)}, needs {c.need}{c.unit}</span></div></li>)}</ul>
}
