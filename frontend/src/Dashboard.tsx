import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { api, CATEGORY, day, pct, times, type Row, type Rule, type Upcoming } from './api'
import { Actions, Err, Loading, Phase, StanceTag } from './ui'

const short = (n: string) => n.replace(/ (Limited|Ltd\.?)$/, '')
const href = (r: Row) => '#/ipo/' + encodeURIComponent(r.symbol)
const when = (r: Row) => ({ upcoming: `Opens ${day(r.start)}`, open: `Closes ${day(r.end)}`, last_day: 'Closes today', closed: `Allotment ${day(r.allotment_day)}`,
  allotment: `Lists ${day(r.listing_day)}`, listing: `Lists ${day(r.listing_day)}`, listed: r.result ? `Listed ${day(r.result.date)}` : '' }[r.phase])

/** Log scale, because demand runs from 0.1x to over 100x. The tick is your rule. */
function Meter({ name, value, rule }: { name: string; value: number | null | undefined; rule: number }) {
  const at = (v: number) => Math.min(100, Math.log10(1 + v) / Math.log10(101) * 100), met = (value ?? 0) >= rule
  return <div className="meter"><div className="row between"><span className="mute">{name}</span><span><b className="num">{times(value)}</b> <span className={met ? 'good' : 'mute'}>{met ? '✓ ' : ''}of {rule}x</span></span></div>
    <div className="rail" role="img" aria-label={`${name} ${times(value)}, your rule is ${rule}x`}>{value != null && <i className={met ? 'met' : ''} style={{ width: at(value) + '%' }} />}<u style={{ left: at(rule) + '%' }} /></div></div>
}

function Card({ r, rule, ai }: { r: Row; rule: Rule; ai: boolean }) {
  return <article className="card ipo">
    <a className="top" href={href(r)}><span className="mono" aria-hidden>{r.name[0]}</span><div><h2>{short(r.name)}</h2><span className="mute small num">₹{r.price_low}–{r.price_high} · {when(r)}</span></div><Phase phase={r.phase} label={r.phase_label} /></a>
    <div className="meters"><Meter name="QIB" value={r.snap?.qib} rule={rule.qib} /><Meter name="Big HNI" value={r.snap?.big_hni} rule={rule.big_hni} /></div>
    <div className="facts"><span className="mute">Grey market<b className={'num ' + ((r.gmp?.pct ?? 0) < 0 ? 'bad' : '')} style={{ color: (r.gmp?.pct ?? 0) < 0 ? undefined : 'var(--ink)' }}>{pct(r.gmp?.pct, true)}</b></span>
      {ai && <span className="mute">Score<b className="num" style={{ color: 'var(--ink)' }}>{r.card?.score ?? '–'}</b></span>}
      <span className="mute" style={{ textAlign: 'right' }}>Anant Ladha{r.video ? <span style={{ display: 'block' }}>{r.video.stance ? <StanceTag s={r.video.stance} source={r.video.source} /> : <a href={r.video.url} target="_blank" rel="noreferrer">Watch video</a>}</span> : <b>No video yet</b>}</span></div>
    <p className="todo">{r.next.text}</p></article>
}

function Countdown({ rows, time }: { rows: Row[]; time: string }) {
  const [now, tick] = useState(Date.now())
  useEffect(() => { const t = setInterval(() => tick(Date.now()), 1000); return () => clearInterval(t) }, [])
  const due = (r: Row) => new Date(`${r.end}T${time}:00+05:30`).getTime()
  const open = rows.filter(r => !['skipped', 'applied'].includes(r.mine?.status ?? '') && due(r) > now)
  if (!open.length) return null
  const t = Math.min(...open.map(due)), names = open.filter(r => due(r) === t).map(r => short(r.name)), s = Math.floor((t - now) / 1000)
  const parts: [number, string][] = [[Math.floor(s / 86400), 'days'], [Math.floor(s / 3600) % 24, 'hours'], [Math.floor(s / 60) % 60, 'min'], [s % 60, 'sec']]
  return <section className="card hero"><div className="stack" style={{ gap: 4 }}><span className="mute">Next decision, {new Date(t).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', weekday: 'long', hour: 'numeric', minute: '2-digit' })}</span><h1>{names.join(' and ')}</h1></div>
    <div className="clock num" role="timer">{parts.map(([v, n], i) => i === 0 && !v ? null : <div key={n}><b>{String(v).padStart(2, '0')}</b><span>{n}</span></div>)}</div></section>
}

export function Dashboard() {
  const q = useQuery({ queryKey: ['issues'], queryFn: () => api<{ issues: Row[]; pipeline: Upcoming[]; rule: Rule; ai: boolean; decision_time: string }>('issues'), refetchInterval: 30000 })
  if (!q.data) return q.error ? <Err e={q.error} /> : <Loading />
  const { issues, pipeline, rule, ai, decision_time } = q.data
  const yours = issues.filter(r => r.next.owner === 'you').sort((a, b) => +b.next.urgent - +a.next.urgent)
  const live = issues.filter(r => ['upcoming', 'open', 'last_day'].includes(r.phase)), rest = issues.filter(r => !live.includes(r)).reverse()
  return <>
    <Countdown rows={live} time={decision_time} />
    {yours.length > 0 && <section className="stack"><h2>Your next moves</h2>{yours.map(r => <div key={r.symbol} className={'card move' + (r.next.urgent ? ' urgent' : '')}>
      <div className="what"><h2><a href={href(r)}>{short(r.name)}</a></h2><p className={r.next.urgent ? '' : 'mute'}>{r.next.text}</p></div>
      <Actions symbol={r.symbol} next={r.next} lot={r.lot} price={r.price_high} video={r.video} /></div>)}</section>}
    <section className="stack"><div className="row between"><h2>Open and opening soon</h2><span className="mute small">NSE and BSE bids combined</span></div>
      {live.length ? <div className="cards">{live.map(r => <Card key={r.symbol} r={r} rule={rule} ai={ai} />)}</div> : <p className="card mute">No mainboard IPOs are open or listed as upcoming on NSE.</p>}</section>
    {pipeline.length > 0 && <section className="card stack"><div className="row between"><h2>Announced, not on NSE yet</h2><span className="mute small">From ipowatch.in</span></div>
      <div className="scroll"><table><thead><tr><th>IPO</th><th>Opens</th><th>Closes</th><th>Price band</th><th className="r">Grey market</th></tr></thead><tbody>
        {pipeline.map(p => <tr key={p.name}><td>{p.name}</td><td>{p.opens || 'Not set'}</td><td>{p.closes || 'Not set'}</td><td>{p.band?.match(/[1-9]/) ? p.band : 'Not set'}</td><td className="r num">{pct(p.pct, true)}</td></tr>)}</tbody></table></div></section>}
    {rest.length > 0 && <section className="card stack"><h2>Closed in the last 3 weeks</h2><div className="scroll"><table><thead><tr><th>IPO</th><th>Status</th><th className="r">QIB</th><th className="r">Big HNI</th><th className="r">Opened</th><th>What happened</th></tr></thead><tbody>
      {rest.map(r => <tr key={r.symbol}><td><a className="name" href={href(r)}>{short(r.name)}</a></td><td><Phase phase={r.phase} label={r.phase_label} /></td><td className="r num">{times(r.snap?.qib)}</td><td className="r num">{times(r.snap?.big_hni)}</td><td className={'r num ' + (!r.result ? '' : r.result.gain_open < 0 ? 'bad' : 'good')}>{pct(r.result?.gain_open, true)}</td><td className="mute">{r.next.text}{r.mine?.category && ` (${CATEGORY[r.mine.category]})`}</td></tr>)}</tbody></table></div></section>}
  </>
}
