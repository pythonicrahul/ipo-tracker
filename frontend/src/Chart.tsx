import { useState } from 'react'
import { stamp, times, type Rule, type Snap } from './api'

const W = 680, H = 250, L = 40, R = 116, T = 14, B = 28
const SERIES = [['qib', 'QIB', 'var(--s1)'], ['big_hni', 'Big HNI', 'var(--s2)']] as const

function ticks(max: number) {
  const raw = max / 4, p = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 5, 10].find(s => s * p >= raw)! * p
  return Array.from({ length: Math.ceil(max / step) + 1 }, (_, i) => +(i * step).toFixed(6))
}

export function DemandChart({ data, rule }: { data: Snap[]; rule: Rule }) {
  const [at, setAt] = useState<number | null>(null)
  const [table, setTable] = useState(false)
  const pts = data.map(d => ({ ...d, t: new Date(d.source_time ?? d.ts).getTime() }))
  if (pts.length < 2) return <p className="mute">{pts.length ? 'One reading so far. The chart starts with the second.' : 'No bids yet. Readings start when bidding opens.'}</p>
  const same = rule.qib === rule.big_hni
  const yt = ticks(Math.max(rule.qib, rule.big_hni, ...pts.flatMap(p => [p.qib ?? 0, p.big_hni ?? 0])) * 1.08), top = yt[yt.length - 1]
  const t0 = pts[0].t, t1 = pts[pts.length - 1].t
  const x = (t: number) => L + (t - t0) / (t1 - t0 || 1) * (W - L - R), y = (v: number) => T + (1 - v / top) * (H - T - B)
  const last = pts[pts.length - 1]
  const ends = SERIES.map(([k, n]) => ({ k, n, v: last[k] ?? 0, y: y(last[k] ?? 0) })).sort((a, b) => a.y - b.y)
  if (ends[1].y - ends[0].y < 16) { const mid = (ends[0].y + ends[1].y) / 2; ends[0].y = mid - 8; ends[1].y = mid + 8 }
  const p = at === null ? null : pts[at]
  const days = [...new Map(pts.map(p => [new Date(p.t).toDateString(), p.t])).values()]
  return <div className="stack">
    <div className="row between small"><span className="row">{SERIES.map(([k, n, c]) => <span key={k}><i className="key" style={{ background: c }} />{n}</span>)}</span>
      <button className="link small" onClick={() => setTable(!table)}>{table ? 'Show chart' : 'Show table'}</button></div>
    {table ? <div className="scroll"><table className="num small"><thead><tr><th>NSE time</th><th className="r">QIB</th><th className="r">Big HNI</th><th className="r">Small HNI</th><th className="r">Retail</th></tr></thead>
      <tbody>{[...pts].reverse().map(d => <tr key={d.ts}><td>{stamp(d.source_time)}</td>{(['qib', 'big_hni', 'small_hni', 'retail'] as const).map(k => <td key={k} className="r">{times(d[k])}</td>)}</tr>)}</tbody></table></div>
      : <div className="chart">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Subscription over time. QIB ${times(last.qib)}, big HNI ${times(last.big_hni)}.`} onPointerLeave={() => setAt(null)}
          onPointerMove={e => { const b = e.currentTarget.getBoundingClientRect(), mx = (e.clientX - b.left) / b.width * W; setAt(pts.reduce((m, q, i) => Math.abs(x(q.t) - mx) < Math.abs(x(pts[m].t) - mx) ? i : m, 0)) }}>
          {yt.map(v => <g key={v}><line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke="var(--line)" /><text x={L - 7} y={y(v) + 4} textAnchor="end" fontSize="12" fill="var(--mute)">{v}x</text></g>)}
          {days.map((t, i) => <text key={t} x={x(t)} y={H - 8} fontSize="12" fill="var(--mute)" textAnchor={i ? 'middle' : 'start'}>{new Date(t).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })}</text>)}
          {(same ? [['Your rule', rule.qib]] as const : [['QIB rule', rule.qib], ['HNI rule', rule.big_hni]] as const).map(([n, v]) => <g key={n}><line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke="var(--mute)" strokeWidth="1.5" strokeDasharray="6 4" /><text x={L + 6} y={y(v) - 5} fontSize="12" fill="var(--mute)">{n} {v}x</text></g>)}
          {p && <line x1={x(p.t)} x2={x(p.t)} y1={T} y2={H - B} stroke="var(--mute)" />}
          {SERIES.map(([k, , c]) => <g key={k}><polyline points={pts.map(q => `${x(q.t)},${y(q[k] ?? 0)}`).join(' ')} fill="none" stroke={c} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
            <circle cx={x((p ?? last).t)} cy={y((p ?? last)[k] ?? 0)} r="5" fill={c} stroke="var(--card)" strokeWidth="2" /></g>)}
          {ends.map(e => <text key={e.k} x={W - R + 10} y={e.y + 4} fontSize="13" fill="var(--ink)">{e.n} {times(e.v)}</text>)}
        </svg>
        {p && <div className="tip num" style={x(p.t) > W / 2 ? { right: `${100 - x(p.t) / W * 100 + 2}%` } : { left: `${x(p.t) / W * 100 + 2}%` }}><b>{stamp(p.source_time)}</b><br />QIB {times(p.qib)}<br />Big HNI {times(p.big_hni)}<br />Retail {times(p.retail)}</div>}
      </div>}
  </div>
}
