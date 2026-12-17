import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { api, CATEGORY, day, PART, pct, rupees, STANCE, stamp, times, words, type Detail as D } from './api'
import { DemandChart } from './Chart'
import { AlertView } from './Pages'
import { Actions, Err, Loading, PHASES, Phase, StancePick } from './ui'

const List = ({ xs }: { xs: string[] }) => <ul className="plain">{xs.map((x, i) => <li key={i}>{x}</li>)}</ul>

function Rhp({ d }: { d: D }) {
  const r = d.rhp!
  const rows: [string, (number | null)[]][] = [['Revenue', r.revenue_cr], ['Profit after tax', r.profit_after_tax_cr], ['Operating cash flow', r.operating_cash_flow_cr]]
  return <section className="card stack"><h2>The business</h2><p>{r.business}</p>
    {r.shareholder_quota && <p className="notice"><b>Shareholder quota.</b> {r.shareholder_quota_terms ?? 'See the RHP for terms.'} If you qualify, this can be an extra application. Confirm it in the RHP.</p>}
    <h3>For</h3><List xs={r.positives} /><h3>Against</h3><List xs={r.risks} />
    <div className="scroll"><table className="num small"><thead><tr><th>₹ crore</th>{r.years.map(y => <th key={y} className="r">{y}</th>)}</tr></thead>
      <tbody>{rows.map(([n, v]) => <tr key={n}><td>{n}</td>{v.map((x, i) => <td key={i} className="r">{x == null ? '–' : x.toLocaleString('en-IN')}</td>)}</tr>)}</tbody></table></div>
    <p className="small">P/E {d.issue_pe?.toFixed(1) ?? 'not available'}{d.peers.length > 0 && ` against ${d.peers.map(p => `${p.name} ${p.pe.toFixed(1)}`).join(', ')}`}. Debt to equity {r.debt_to_equity ?? 'not available'}. Fresh issue {r.fresh_issue_cr ? `₹${r.fresh_issue_cr.toLocaleString('en-IN')} crore` : 'none'}, owners selling {r.offer_for_sale_cr ? `₹${r.offer_for_sale_cr.toLocaleString('en-IN')} crore` : 'none'}.</p>
    <p className="mute small">Read from {r.pages_read} selected pages of {r.pages_total}.{r.dropped.length > 0 && ` Ignored because the number was not found in the document: ${r.dropped.join(', ')}.`}</p></section>
}

const Check = ({ state, children }: { state: 'yes' | 'no' | 'wait'; children: ReactNode }) => <li><b className={{ yes: 'good', no: 'bad', wait: 'mute' }[state]} aria-label={{ yes: 'Passed', no: 'Not met', wait: 'Waiting' }[state]}>{{ yes: '✓', no: '✗', wait: '…' }[state]}</b><div>{children}</div></li>

function Video({ d }: { d: D }) {
  const qc = useQueryClient(), v = d.video, sym = d.i._id
  const pick = useMutation({ mutationFn: (id: string) => api(`issues/${encodeURIComponent(sym)}/view`, 'POST', { stance: null, video_id: id || null }), onSuccess: () => qc.invalidateQueries() })
  return <section className="card stack"><h2>Anant Ladha’s video</h2>
    {v ? <><a className="thumb" href={v.url} target="_blank" rel="noreferrer" aria-label={'Watch: ' + v.title}><img src={`https://i.ytimg.com/vi/${v.id}/hqdefault.jpg`} alt="" loading="lazy" /></a><p><a href={v.url} target="_blank" rel="noreferrer">{v.title}</a></p>
      {v.source === 'ai' && <p className="mute small">Read by AI. Pick one to overrule it.</p>}
      {v.summary && <p>{v.rank ? `Ranked ${v.rank} of ${v.ranked_out_of}. ` : ''}{v.summary}</p>}
      {v.his_positives.length > 0 && <><h3>He likes</h3><List xs={v.his_positives} /></>}{v.his_risks.length > 0 && <><h3>He warns about</h3><List xs={v.his_risks} /></>}
      {v.moments.length > 0 ? <details open={!v.summary}><summary>Jump to key moments</summary>{v.several && <p className="notice small">This video covers several IPOs, so some moments are about the others.</p>}
        <ul className="moments">{v.moments.map((m, j) => <li key={j}><a className="num" href={m.url} target="_blank" rel="noreferrer">{Math.floor(m.t / 60)}:{String(m.t % 60).padStart(2, '0')}</a><div><b>{m.label}</b><p lang="hi" className="small">{m.quote}</p></div></li>)}</ul>
        <p className="mute small">Found by keyword in YouTube’s automatic captions, which can be wrong.</p></details> : <p className="mute small">{v.captions ? 'No clear opinion found in the captions. This may be a short overview.' : 'No key moments: YouTube’s captions could not be read. They may not be ready yet, and YouTube does not give them to some servers.'}</p>}</>
      : <p className="mute">No video matched yet. The app checks his channel every hour.</p>}
    {v && <details><summary>Note his view (optional){v.stance ? ': ' + STANCE[v.stance][1].toLowerCase() : ''}</summary><div className="stack" style={{ marginTop: 10 }}><StancePick symbol={sym} current={v.stance} videoId={d.i.view?.video_id ?? null} /><p className="mute small">Only “Negative” changes anything: it turns the verdict to Skip.</p></div></details>}
    {d.videos.length > 0 && <details><summary>{v ? 'Wrong video?' : 'Choose a video yourself'}</summary><label className="field small" style={{ marginTop: 8 }}>Use this one
      <select value={d.i.view?.video_id ?? ''} disabled={pick.isPending} onChange={e => pick.mutate(e.target.value)}><option value="">Match automatically</option>{d.videos.map(x => <option key={x.id} value={x.id}>{x.title}</option>)}</select></label><Err e={pick.error} /></details>}
  </section>
}

export function Detail({ symbol }: { symbol: string }) {
  const q = useQuery({ queryKey: ['issue', symbol], queryFn: () => api<D>('issues/' + encodeURIComponent(symbol)), refetchInterval: 30000 })
  const again = useMutation({ mutationFn: () => api(`issues/${encodeURIComponent(symbol)}/reread`, 'POST') })
  const [open, setOpen] = useState<string | null>(null)
  if (!q.data) return q.error ? <Err e={q.error} /> : <Loading />
  const d = q.data, i = d.i, c = d.card, idx = PHASES.findIndex(p => p[0] === d.phase), gaps = Object.entries(d.gaps)
  return <>
    <section className="stack"><a href="#/" className="small">← All IPOs</a>
      <div className="row"><h1>{i.name}</h1><Phase phase={d.phase} label={d.phase_label} /></div>
      <p className="mute">{day(i.start)} to {day(i.end)} · ₹{i.price_low}–{i.price_high} · lot {i.lot ?? '–'} · allotment {day(d.allotment_day)}, listing {day(d.listing_day)} (expected)</p>
      <ol className="steps">{PHASES.map(([k, n], j) => <li key={k} className={j < idx ? 'done' : j === idx ? 'now' : ''} aria-current={j === idx ? 'step' : undefined}>{n}</li>)}</ol></section>
    <section className={'card move' + (d.next.urgent ? ' urgent' : '')}><div className="what"><h3 className="mute">{{ you: 'Your next move', app: 'Waiting on the app', done: 'Nothing to do' }[d.next.owner]}</h3><p style={{ fontSize: 17 }}>{d.next.text}</p></div>
      <Actions key={d.options[0]?.category} symbol={i._id} next={d.next} lot={i.lot} price={i.price_high} suggested={d.options[0]?.category} video={d.video} /></section>
    <div className="grid"><div className="stack" style={{ gap: 20 }}>
      <Video d={d} />
      <section className="card stack"><h2>Demand</h2><DemandChart data={d.snapshots} rule={d.rule} /></section>
      {d.phase === 'last_day' && <section className="card stack"><h2>Today’s verdict: {d.decision.headline}</h2><List xs={d.decision.reasons} /></section>}
      {d.show_odds ? d.options.length > 0 && <section className="card stack"><h2>What each application is worth now</h2>
        <div className="scroll"><table className="num"><thead><tr><th>Category</th><th className="r">You bid</th><th className="r">Chance</th><th className="r">Average profit</th><th className="r">If allotted</th><th className="r">Bad listing</th></tr></thead>
          <tbody>{d.options.map(o => <tr key={o.category}><td>{CATEGORY[o.category]}</td><td className="r">{rupees(o.amount)}<div className="mute small">{o.shares_bid.toLocaleString('en-IN')} shares</div></td><td className="r">{pct(o.odds * 100)}</td><td className="r">{rupees(o.expected_profit)}</td><td className="r">{rupees(o.profit_if_allotted)}</td><td className="r">{rupees(o.worst_case)}</td></tr>)}</tbody></table></div>
        <p className="mute small">{d.gain == null ? 'No listing-gain estimate, so profits are blank.' : <>After tax, assuming a {pct(d.gain, true)} listing gain, from {Object.entries(d.estimates).map(([k, v]) => `${k} (${pct(v, true)})`).join(' and ')}.</>} Chances fall as more bids arrive. Use one category only; HNI bids can’t be withdrawn or lowered.</p></section> : <section className="card stack"><h2>Odds and expected profit</h2><p className="mute">These appear on the last day. Most bids arrive then, so earlier figures look far better than they are.</p></section>}
      {d.rhp && <Rhp d={d} />}
    </div><div className="stack" style={{ gap: 20 }}>
      <section className="card stack"><h2>{c ? 'Main checks' : 'What decides'}</h2><ul className="checks">
        <Check state={d.crossed ? 'yes' : d.snap ? 'no' : 'wait'}>Demand rule<span className="mute small num">QIB {times(d.snap?.qib)} of {d.rule.qib}x, big HNI {times(d.snap?.big_hni)} of {d.rule.big_hni}x</span></Check>
        <Check state={!d.video?.stance ? 'wait' : d.video.stance === 'negative' ? 'no' : 'yes'}>Anant Ladha is not negative<span className="mute small">{d.video?.stance ? STANCE[d.video.stance][1] : d.video ? 'Not noted, so it does not count against it' : 'No video yet'}</span></Check></ul></section>
      {c && <section className="card stack"><h2>Score</h2>
        <div><span className="big num">{c.score ?? '–'}</span>{c.score != null && <span className="mute"> / 100</span>}<p className="mute small">{c.score == null ? `Only ${c.completeness}% of the inputs are in. A score appears at 40%.` : `Based on ${c.completeness}% of the inputs.`}</p></div>
        {c.flags.length > 0 && <p className="error"><b>Red flag.</b> {c.flags.join('; ')}{c.capped && '. Score capped at 45.'}</p>}
        <div className="parts">{Object.entries(c.parts).map(([k, v]) => <div key={k} style={{ display: 'contents' }} title={`Weight ${c.weights[k]}`}><span>{PART[k]}</span>{v == null ? <span className="mute small">missing</span> : <span className="bar"><i style={{ width: v + '%' }} /></span>}<span className="num">{v ?? '–'}</span></div>)}</div></section>}
      {d.ai && gaps.length > 0 && <section className="card stack"><h2>Still missing</h2><ul className="plain small">{gaps.map(([k, v]) => <li key={k}>{k}: <span className="mute">{v}</span></li>)}</ul></section>}
      <section className="card stack"><h2>Grey market premium</h2><p className="num">{d.gmp ? <>₹{d.gmp.premium} ({pct(d.gmp.pct, true)}){d.gmp_before != null && <span className="mute"> · was {pct(d.gmp_before, true)}</span>}</> : 'No quote'}</p><p className="mute small">Unofficial and easily moved.</p></section>
      {d.anchor && <section className="card stack"><h2>Anchor investors</h2>{d.anchor.warning && <p className="small warn">{d.anchor.warning}</p>}<ul className="plain small">{d.anchor.investors.slice(0, 15).map(a => <li key={a.name}>{a.name} <span className="mute">{a.percent_of_anchor_book != null ? pct(a.percent_of_anchor_book) + ', ' : ''}{words(a.kind).toLowerCase()}</span></li>)}</ul>{d.anchor.investors.length > 15 && <p className="mute small">and {d.anchor.investors.length - 15} more</p>}</section>}
      {d.news && <section className="card stack"><h2>News: {words(d.news.sentiment).toLowerCase()}</h2><List xs={d.news.key_points} /><ul className="plain small">{d.news.links.map(l => <li key={l.link}><a href={l.link} target="_blank" rel="noreferrer">{l.title}</a></li>)}</ul></section>}
      {!d.news && d.headlines.length > 0 && <section className="card stack"><h2>Headlines</h2><ul className="plain small">{d.headlines.map(l => <li key={l.link}><a href={l.link} target="_blank" rel="noreferrer">{l.title}</a></li>)}</ul></section>}
      {(d.i.urls?.rhp || d.i.urls?.anchor) && <section className="card stack"><h2>Documents from NSE</h2><ul className="plain small">{d.i.urls.rhp && <li><a href={d.i.urls.rhp}>Prospectus (RHP)</a></li>}{d.i.urls.anchor && <li><a href={d.i.urls.anchor}>Anchor investor list</a></li>}</ul><p className="mute small">Zip files. NSE adds the anchor list the evening before opening.</p></section>}
      {d.alerts.length > 0 && <section className="card stack"><h2>Alerts</h2>{d.alerts.map(a => <button key={a._id} className="link small" style={{ textAlign: 'left' }} onClick={() => setOpen(a._id)}>{a.subject} <span className="mute">{stamp(a.ts)}</span></button>)}</section>}
      {d.ai && <section className="stack small"><button className="btn" disabled={again.isPending || again.isSuccess} onClick={() => again.mutate()}>{again.isSuccess ? 'Queued' : 'Read documents again'}</button><p className="mute">Uses the models chosen in Settings. Unchanged documents come from the cache at no cost.</p><Err e={again.error} /></section>}
    </div></div>
    {open && <AlertView id={open} onClose={() => setOpen(null)} />}
    {d.snap && <p className="mute small">Retail {times(d.snap.retail)}, small HNI {times(d.snap.small_hni)} as of {stamp(d.snap.source_time)}.</p>}
  </>
}
