import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, CATEGORY, day, pct, rupees, stamp, times, type Detail as D } from './api'
import { DemandChart } from './Chart'
import { AlertView } from './Pages'
import { Actions, Err, Loading, Checks, PHASES, Phase, StancePick, StanceTag } from './ui'

const List = ({ xs }: { xs: string[] }) => <ul className="plain">{xs.map((x, i) => <li key={i}>{x}</li>)}</ul>

function Video({ d }: { d: D }) {
  const qc = useQueryClient(), v = d.video, sym = d.i._id
  const read = useMutation({ mutationFn: () => api<{ ok: boolean; message: string }>(`videos/${v!.id}/reread`, 'POST'), onSuccess: () => qc.invalidateQueries() })
  const pick = useMutation({ mutationFn: (id: string) => api(`issues/${encodeURIComponent(sym)}/view`, 'POST', { stance: null, video_id: id || null }), onSuccess: () => qc.invalidateQueries() })
  return <section className="card stack"><h2>Anant Ladha’s video</h2>
    {v ? <><a className="thumb" href={v.url} target="_blank" rel="noreferrer" aria-label={'Watch: ' + v.title}><img src={`https://i.ytimg.com/vi/${v.id}/hqdefault.jpg`} alt="" loading="lazy" /></a><p><a href={v.url} target="_blank" rel="noreferrer">{v.title}</a></p>
      {v.stance && <p><StanceTag s={v.stance} source={v.source} />{v.source === 'ai' && <span className="mute small"> {v.model}</span>}</p>}
      {v.summary && <p>{v.rank ? `Ranked ${v.rank} of ${v.ranked_out_of}. ` : ''}{v.summary}</p>}
      {v.his_positives.length > 0 && <><h3>He likes</h3><List xs={v.his_positives} /></>}{v.his_risks.length > 0 && <><h3>He warns about</h3><List xs={v.his_risks} /></>}
      {v.moments.length > 0 ? <details open={!v.summary}><summary>Jump to key moments</summary>{v.several && <p className="notice small">This video covers several IPOs, so some moments are about the others.</p>}
        <ul className="moments">{v.moments.map((m, j) => <li key={j}><a className="num" href={m.url} target="_blank" rel="noreferrer">{Math.floor(m.t / 60)}:{String(m.t % 60).padStart(2, '0')}</a><div><b>{m.label}</b><p lang="hi" className="small">{m.quote}</p></div></li>)}</ul>
        <p className="mute small">Found by keyword in YouTube’s automatic captions, which can be wrong.</p></details> : <p className="mute small">{v.captions ? 'No clear opinion found in the captions. This may be a short overview.' : 'No key moments: YouTube’s captions could not be read. They may not be ready yet, and YouTube does not give them to some servers.'}</p>}</>
      : <p className="mute">No video matched yet. The app checks his channel every hour.</p>}
    {v && <details><summary>{v.source === 'ai' ? 'Disagree with the AI?' : 'Note his view (optional)'}</summary><div className="stack" style={{ marginTop: 10 }}><StancePick symbol={sym} current={v.stance} videoId={d.i.view?.video_id ?? null} /><p className="mute small">Your choice beats the AI’s. Only “Negative” changes the verdict: it means Skip.</p><div className="row"><button type="button" className="btn" disabled={read.isPending} onClick={() => read.mutate()}>{read.isPending ? 'Listening, up to 5 minutes…' : 'Ask the AI again'}</button>{read.data && <span className={'small ' + (read.data.ok ? 'good' : 'bad')}>{read.data.message}</span>}</div><Err e={read.error} /></div></details>}
    {d.videos.length > 0 && <details><summary>{v ? 'Wrong video?' : 'Choose a video yourself'}</summary><label className="field small" style={{ marginTop: 8 }}>Use this one
      <select value={d.i.view?.video_id ?? ''} disabled={pick.isPending} onChange={e => pick.mutate(e.target.value)}><option value="">Match automatically</option>{d.videos.map(x => <option key={x.id} value={x.id}>{x.title}</option>)}</select></label><Err e={pick.error} /></details>}
  </section>
}

export function Detail({ symbol }: { symbol: string }) {
  const q = useQuery({ queryKey: ['issue', symbol], queryFn: () => api<D>('issues/' + encodeURIComponent(symbol)), refetchInterval: 30000 })
  const [open, setOpen] = useState<string | null>(null)
  if (!q.data) return q.error ? <Err e={q.error} /> : <Loading />
  const d = q.data, i = d.i, idx = PHASES.findIndex(p => p[0] === d.phase)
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
    </div><div className="stack" style={{ gap: 20 }}>
      <section className="card stack"><h2>Big HNI rule</h2><Checks rows={d.checks} />
        {d.crossed && !d.money.free && <p className="notice small">{d.money.why}. Retail is suggested instead.</p>}{d.money.note && <p className="notice small">{d.money.note}.</p>}
        <p className="mute small">All three pass: big HNI. Otherwise one retail lot if demand is decent, else skip. He can stop a bid by being negative, but never start one.</p></section>
      <section className="card stack"><h2>Grey market premium</h2><p className="num">{d.gmp ? <>₹{d.gmp.premium} ({pct(d.gmp.pct, true)}){d.gmp_before != null && <span className="mute"> · was {pct(d.gmp_before, true)}</span>}</> : 'No quote'}</p><p className="mute small">Unofficial and easily moved.</p></section>
      {d.headlines.length > 0 && <section className="card stack"><h2>Headlines</h2><ul className="plain small">{d.headlines.map(l => <li key={l.link}><a href={l.link} target="_blank" rel="noreferrer">{l.title}</a></li>)}</ul></section>}
      {(d.i.urls?.rhp || d.i.urls?.anchor) && <section className="card stack"><h2>Documents from NSE</h2><ul className="plain small">{d.i.urls.rhp && <li><a href={d.i.urls.rhp}>Prospectus (RHP)</a></li>}{d.i.urls.anchor && <li><a href={d.i.urls.anchor}>Anchor investor list</a></li>}</ul><p className="mute small">Zip files. NSE adds the anchor list the evening before opening.</p></section>}
      {d.alerts.length > 0 && <section className="card stack"><h2>Alerts</h2>{d.alerts.map(a => <button key={a._id} className="link small" style={{ textAlign: 'left' }} onClick={() => setOpen(a._id)}>{a.subject} <span className="mute">{stamp(a.ts)}</span></button>)}</section>}
    </div></div>
    {open && <AlertView id={open} onClose={() => setOpen(null)} />}
    {d.snap && <p className="mute small">Retail {times(d.snap.retail)}, small HNI {times(d.snap.small_hni)} as of {stamp(d.snap.source_time)}.</p>}
  </>
}
