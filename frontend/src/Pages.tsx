import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { api, day, PART, pct, rupees, stamp, times, words, type AlertRow, type Health as H, type Model, type Settings as S, type Study } from './api'
import { Err, Loading, Modal } from './ui'

const Delivery = ({ a }: { a: AlertRow }) => {
  const by = ([['phone', 'Phone'], ['email', 'Email']] as const).filter(([k]) => a[k] && a[k] !== 'off')
  return <span className="row" title={a.error ?? ''}>{by.length ? by.map(([k, n]) => <span key={k} className={'tag ' + (a[k] === 'sent' ? 'good' : 'bad')}>{a[k] === 'sent' ? n : n + ' failed, will retry'}</span>) : <span className="tag">In app only</span>}</span>
}

export function AlertView({ id, onClose }: { id: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ['alert', id], queryFn: () => api<{ html: string; subject: string }>('alerts/' + encodeURIComponent(id)) })
  return <Modal wide label="Alert" onClose={onClose}><div className="stack">{q.data ? <iframe sandbox="allow-popups" srcDoc={q.data.html} title={q.data.subject} /> : <Loading />}<Err e={q.error} /><div><button className="btn" onClick={onClose}>Close</button></div></div></Modal>
}

export function Alerts() {
  const q = useQuery({ queryKey: ['alerts'], queryFn: () => api<AlertRow[]>('alerts'), refetchInterval: 30000 })
  const [open, setOpen] = useState<string | null>(null)
  if (!q.data) return q.error ? <Err e={q.error} /> : <Loading />
  return <section className="stack"><h1>Alerts</h1><div className="card">{q.data.length === 0 ? <p className="mute">No alerts yet. Research alerts go out by 10:30 AM on opening day, and the decision alert on the last day.</p> :
    <div className="scroll"><table><tbody>{q.data.map(a => <tr key={a._id}><td><button className="link" style={{ textAlign: 'left' }} onClick={() => setOpen(a._id)}>{a.subject}</button></td><td className="mute small">{stamp(a.ts)}</td><td><Delivery a={a} /></td></tr>)}</tbody></table></div>}</div>
    {open && <AlertView id={open} onClose={() => setOpen(null)} />}</section>
}

export function TrackRecord() {
  const q = useQuery({ queryKey: ['backtest'], queryFn: () => api<Study>('backtest') })
  if (!q.data) return q.error ? <Err e={q.error} /> : <Loading />
  const s = q.data.study
  return <><section className="stack"><h1>How these rules did on past IPOs</h1>
    {s ? <div className="card stack"><div className="scroll"><table className="num"><thead><tr><th rowSpan={2}>If you had applied to</th><th colSpan={4}>2026</th><th colSpan={3}>2022–2025</th></tr><tr><th className="r">IPOs</th><th className="r">Average gain</th><th className="r">Listed at a loss</th><th className="r">Profit per ₹10L bid</th><th className="r">IPOs</th><th className="r">Average gain</th><th className="r">Listed at a loss</th></tr></thead>
      <tbody>{s.rules.map(r => <tr key={r.rule}><td>{r.rule[0].toUpperCase() + r.rule.slice(1)}</td><td className="r">{r.after.n}</td><td className="r">{pct(r.after.mean, true)}</td><td className="r">{r.after.loss_pct ?? '–'}%</td><td className="r">{rupees(r.after.rupees_each)}</td><td className="r">{r.before.n}</td><td className="r">{pct(r.before.mean, true)}</td><td className="r">{r.before.loss_pct ?? '–'}%</td></tr>)}</tbody></table></div>
      <p className="mute small">Gain is issue price to opening price on listing day. Profit is the after-tax average per big HNI bid, counting the bids that get no shares. This uses final demand, which is higher than what you see at 2:30 PM. The gain model was fitted on {s.train} IPOs up to 2025 and is typically {s.test_mean_abs_error} points off on 2026 IPOs. Updated {stamp(s.made)}.</p></div> : <p className="card mute">Not calculated yet. Run “history” on the Health page.</p>}</section>
    {s?.bands && <section className="card stack"><h2>Among IPOs that passed 10x, stronger QIB demand did better</h2><div className="scroll"><table className="num"><thead><tr><th>Final QIB demand</th><th className="r">IPOs since 2022</th><th className="r">Average gain</th><th className="r">Median gain</th><th className="r">Listed at a loss</th><th className="r">Profit per ₹10L bid</th></tr></thead>
      <tbody>{s.bands.map(b => <tr key={b.band}><td>{b.band}</td><td className="r">{b.n}</td><td className="r">{pct(b.mean, true)}</td><td className="r">{pct(b.median, true)}</td><td className="r">{b.loss_pct ?? '–'}%</td><td className="r">{rupees(b.rupees_each)}</td></tr>)}</tbody></table></div></section>}
    <section className="card stack"><h2>2026 listings</h2><div className="scroll" style={{ maxHeight: 480 }}><table className="num"><thead><tr><th>Symbol</th><th>Listed</th><th className="r">QIB</th><th className="r">Big HNI</th><th className="r">Retail</th><th className="r">Opening gain</th></tr></thead>
      <tbody>{q.data.recent.map(r => <tr key={r.symbol}><td>{r.symbol}</td><td>{day(r.listing_date)}</td><td className="r">{times(r.qib)}</td><td className="r">{times(r.big_hni)}</td><td className="r">{times(r.retail)}</td><td className={'r ' + (r.gain < 0 ? 'bad' : 'good')}>{pct(r.gain, true)}</td></tr>)}</tbody></table></div></section></>
}

const TASK: Record<string, [string, string]> = { rhp: ['Prospectus (RHP)', 'Long English document. Accuracy matters most here.'], anchors: ['Anchor list', 'Usually a scan, so the model must read PDFs or images.'],
  video: ['Anant Ladha’s videos', 'Hindi captions, often misheard.'], news: ['News headlines', 'Short and easy. A cheap model is fine.'] }
const cost = (m?: Model) => m ? `$${+m.usd_in.toFixed(3)} in, $${+m.usd_out.toFixed(3)} out per million tokens` : 'Not in the list of supported models'

function ModelPick({ task, s, set, saved, models, keys }: { task: string; s: S; set: (s: S) => void; saved: S; models: Record<string, Model[]>; keys: H['keys'] }) {
  const c = s.models[task], info = models[c.provider].find(m => m.id === c.model), dirty = JSON.stringify(c) !== JSON.stringify(saved.models[task])
  const test = useMutation({ mutationFn: () => api<{ ok: boolean; message: string }>('test/model', 'POST', { task, ...c }) })
  const put = (n: Partial<typeof c>) => { test.reset(); set({ ...s, models: { ...s.models, [task]: { ...c, ...n } } }) }
  return <div className="field"><h3>{TASK[task][0]}</h3><span className="mute small">{TASK[task][1]}</span>
    <select aria-label={TASK[task][0] + ' provider'} value={c.provider} onChange={e => { const p = e.target.value as 'anthropic' | 'openrouter'; put({ provider: p, model: p === 'anthropic' ? 'claude-opus-5-5' : 'anthropic/claude-opus-5.5' }) }}><option value="anthropic">Anthropic</option><option value="openrouter">OpenRouter</option></select>
    <input aria-label={TASK[task][0] + ' model'} list={'m-' + c.provider} value={c.model} onChange={e => put({ model: e.target.value.trim() })} spellCheck={false} />
    <span className="mute small">{cost(info)}{task === 'anchors' && info && !info.pdf && '. Scans go through OCR first, at $2 per 1,000 pages'}</span>
    {!keys[c.provider] && <span className="small warn">{c.provider === 'anthropic' ? 'ANTHROPIC_API_KEY' : 'OPENROUTER_API_KEY'} is not set in .env</span>}
    <span className="row small"><button type="button" className="btn" disabled={dirty || test.isPending || !keys[c.provider]} onClick={() => test.mutate()}>{test.isPending ? 'Testing…' : 'Test'}</button>{dirty ? <span className="mute">Save first</span> : test.data && <span className={test.data.ok ? 'good' : 'bad'}>{test.data.message}</span>}</span><Err e={test.error} /></div>
}

export function Settings() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['settings'], queryFn: () => api<S>('settings') }), m = useQuery({ queryKey: ['models'], queryFn: () => api<Record<string, Model[]>>('models') }), h = useQuery({ queryKey: ['health'], queryFn: () => api<H>('health') })
  const [s, set] = useState<S | null>(null)
  useEffect(() => { if (q.data) set(q.data) }, [q.data])
  const save = useMutation({ mutationFn: (b: S) => api<S>('settings', 'PUT', b), onSuccess: d => { qc.setQueryData(['settings'], d); qc.invalidateQueries({ queryKey: ['issues'] }) } })
  const err = q.error ?? m.error ?? h.error
  if (!s || !q.data || !m.data || !h.data) return err ? <Err e={err} /> : <Loading />
  const num = (k: keyof S, label: string, step = 1, note = '') => <label>{label}<input type="number" step={step} value={s[k] as number} onChange={e => set({ ...s, [k]: Number(e.target.value) })} />{note && <span className="mute small">{note}</span>}</label>
  const weights = (k: 'weights_research' | 'weights_final') => <div className="form">{Object.entries(s[k]).map(([p, v]) => <label key={p}>{PART[p]}<input type="number" min={0} value={v} onChange={e => set({ ...s, [k]: { ...s[k], [p]: Number(e.target.value) } })} /></label>)}</div>
  const dirty = JSON.stringify(s) !== JSON.stringify(q.data)
  return <form className="stack" style={{ gap: 20 }} onSubmit={e => { e.preventDefault(); save.mutate(s) }}><h1>Settings</h1>
    <section className="card stack"><h2>When to alert and apply</h2><div className="form">
      {num('trigger_qib', 'QIB demand (x)', .5)}{num('trigger_big_hni', 'Big HNI demand (x)', .5, 'You are alerted when both are reached.')}{s.ai_enabled && num('min_score', 'Minimum score')}{num('min_expected_gain_pct', 'Minimum expected listing gain (%)', .5, s.ai_enabled ? '' : 'Below this you get a warning, not a Skip.')}
      <label>Decision time on the last day<input type="time" value={s.decision_time} onChange={e => set({ ...s, decision_time: e.target.value })} /></label>
      <label>Your bank’s cut-off for HNI bids<input type="time" value={s.bank_cutoff} onChange={e => set({ ...s, bank_cutoff: e.target.value })} /><span className="mute small">Check with your bank. It can be earlier than the exchange’s.</span></label>
      <label>Nightly update<input type="time" value={s.digest_time} disabled={!s.digest_on} onChange={e => set({ ...s, digest_time: e.target.value })} /><span className="check small"><input type="checkbox" checked={s.digest_on} onChange={e => set({ ...s, digest_on: e.target.checked })} aria-label="Send the nightly update" /><span className="mute">Demand and money to keep ready, for IPOs he has covered</span></span></label>
      {num('tax_pct', 'Tax on short-term gains (%)', .1)}</div></section>
    <section className="card stack"><h2>AI reading (optional)</h2>
      <label className="check"><input type="checkbox" checked={s.ai_enabled} onChange={e => set({ ...s, ai_enabled: e.target.checked })} /><span>Let AI read the prospectus, anchor list, videos and news</span></label>
      <p className="mute small">{s.ai_enabled ? 'On: adds a score. A low score, low expected gain or red flag can turn an Apply into a Skip.' : 'Off: your demand rule and his view decide. Nothing is sent to any AI service, and no key is needed.'}</p></section>
    {s.ai_enabled && <>    <section className="card stack"><h2>AI models</h2><p className="mute small">Models only read documents and captions. Scores and decisions are fixed rules. Keys go in the .env file, never here.</p>
      <datalist id="m-anthropic">{m.data.anthropic.map(x => <option key={x.id} value={x.id}>{cost(x)}</option>)}</datalist><datalist id="m-openrouter">{m.data.openrouter.map(x => <option key={x.id} value={x.id}>{cost(x)}</option>)}</datalist>
      <div className="form" style={{ gap: 24 }}>{Object.keys(TASK).map(t => <ModelPick key={t} task={t} s={s} set={set} saved={q.data} models={m.data} keys={h.data.keys} />)}</div>
      <div className="form">{num('monthly_llm_budget_usd', 'Monthly AI budget (US$)', 1, `$${h.data.spent.toFixed(2)} used this month. Reading stops at the limit.`)}</div></section>
    <section className="card stack"><h2>Score weights</h2><h3>Before bidding opens</h3>{weights('weights_research')}<h3>Once bids come in</h3>{weights('weights_final')}</section></>}
    <div className="row"><button className="btn main" disabled={!dirty || save.isPending}>{save.isPending ? 'Saving…' : 'Save'}</button>{dirty && <button type="button" className="btn" onClick={() => set(q.data)}>Discard changes</button>}{save.isSuccess && !dirty && <span className="good" role="status">Saved</span>}</div><Err e={save.error} /></form>
}

const JOB: Record<string, string> = { discover: 'Find IPOs', gmp: 'Grey market prices', watch: 'Check bids', demand_alerts: 'Demand and decision alerts', safety_net: 'Standby warnings on ntfy', follow_up: 'Allotment, listing and results', digest: 'Nightly update', videos: 'Find his videos', research: 'Headlines and documents', research_alerts: 'Research alerts', history: 'Update history' }

export function Health() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['health'], queryFn: () => api<H>('health'), refetchInterval: 5000 })
  const run = useMutation({ mutationFn: (j: string) => api('jobs/' + j, 'POST'), onSuccess: () => qc.invalidateQueries({ queryKey: ['health'] }) })
  const mail = useMutation({ mutationFn: () => api<{ ok: boolean; message: string }>('test/email', 'POST') })
  if (!q.data) return q.error ? <Err e={q.error} /> : <Loading />
  const h = q.data, K = ({ on, name }: { on: boolean; name: string }) => <span className={'tag ' + (on ? 'good' : 'warn')}>{name}: {on ? 'set up' : 'not set'}</span>
  return <><section className="stack"><h1>Health</h1>
    {h.scheduler_minutes > 3 && <p className="error">The scheduler last ran {h.scheduler_minutes > 9999 ? 'never' : `${Math.round(h.scheduler_minutes)} minutes ago`}. Check that the beat container is running.</p>}
    <div className="card stack"><div className="row"><K on={h.keys.phone} name="Phone alerts" /><span className={'tag ' + (h.keys.email ? 'good' : '')}>Email: {h.keys.email ? 'set up' : 'not used'}</span>{h.ai.on ? <><K on={h.keys.anthropic} name="Anthropic" /><K on={h.keys.openrouter} name="OpenRouter" /></> : <span className="tag">AI reading: off</span>}
      {h.keys.email && <button className="btn" disabled={mail.isPending} onClick={() => mail.mutate()}>Send a test email</button>}{mail.data && <span className={'small ' + (mail.data.ok ? 'good' : 'bad')}>{mail.data.message}</span>}</div>
      <p className="mute small"><a href="#/phone">Phone alerts</a> are set up in the app. Email and AI keys are optional: set them in .env, then run docker compose up -d.{h.ai.on && ` AI spending this month: $${h.spent.toFixed(2)} of $${h.budget}.`}</p></div></section>
    {h.sleep_gaps.length > 0 && <section className="card stack"><h2>Time missed during market hours</h2><ul className="plain num">{[...h.sleep_gaps].reverse().map(g => <li key={g.from}>{stamp(g.from)} to {new Date(g.to).toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata', hour: 'numeric', minute: '2-digit' })} <span className="mute">({g.minutes} minutes)</span></li>)}</ul>
      <p className="small">The app was not running or the computer was asleep.</p></section>}
    <section className="card stack"><h2>Jobs</h2><Err e={run.error} /><div className="scroll"><table><thead><tr><th>Job</th><th>State</th><th>Last run</th><th>Result</th><th /></tr></thead><tbody>
      {h.jobs.map(j => <tr key={j.name}><td>{JOB[j.name]}</td><td>{j.running ? <span className="tag info">Running</span> : j.ok == null ? <span className="tag">Not run yet</span> : j.ok ? <span className="tag good">OK</span> : <span className="tag bad">Failed</span>}</td><td className="small mute">{stamp(j.ts)}</td><td className="small">{j.message || '–'}</td><td><button className="btn small" disabled={!!j.running || run.isPending} onClick={() => run.mutate(j.name)}>Run now</button></td></tr>)}</tbody></table></div></section>
    {(h.ai.on || h.calls.length > 0) && <section className="card stack"><h2>Recent AI calls</h2>{h.calls.length === 0 ? <p className="mute">None yet.</p> : <div className="scroll"><table className="num small"><thead><tr><th>When</th><th>Task</th><th>For</th><th>Model</th><th className="r">Tokens in</th><th className="r">Tokens out</th><th className="r">Cost</th><th>Result</th></tr></thead><tbody>
      {h.calls.map((c, i) => <tr key={i}><td>{stamp(c.ts)}</td><td>{words(c.task)}</td><td>{c.subject}</td><td>{c.model}</td><td className="r">{c.tokens_in.toLocaleString()}</td><td className="r">{c.tokens_out.toLocaleString()}</td><td className="r">${c.usd.toFixed(3)}</td><td className={c.error ? 'bad' : 'good'}>{c.error ?? 'OK'}</td></tr>)}</tbody></table></div>}</section>}</>
}
