import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { api, day, pct, rupees, stamp, times, type AlertRow, type Health as H, type Settings as S, type Study } from './api'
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

const AI: Record<string, [string, string, string]> = {
  gemini: ['Gemini', 'GEMINI_API_KEY', 'Free. Listens to the video itself, so it works on a server.'], groq: ['Groq', 'GROQ_API_KEY', 'Free. Reads the captions, which YouTube refuses to many servers.'],
  anthropic: ['Claude', 'ANTHROPIC_API_KEY', 'Paid. Reads the captions.'], openrouter: ['OpenRouter', 'OPENROUTER_API_KEY', 'Paid. Reads the captions.'] }

export function Settings() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['settings'], queryFn: () => api<S>('settings') }), h = useQuery({ queryKey: ['health'], queryFn: () => api<H>('health') })
  const [s, set] = useState<S | null>(null)
  useEffect(() => { if (q.data) set(q.data) }, [q.data])
  const save = useMutation({ mutationFn: (b: S) => api<S>('settings', 'PUT', b), onSuccess: d => { qc.setQueryData(['settings'], d); qc.invalidateQueries() } })
  const err = q.error ?? h.error
  if (!s || !q.data || !h.data) return err ? <Err e={err} /> : <Loading />
  const ai = h.data.ai, paid = s.video_ai === 'anthropic' || s.video_ai === 'openrouter'
  const num = (k: keyof S, label: string, step = 1, note = '') => <label>{label}<input type="number" step={step} value={s[k] as number} onChange={e => set({ ...s, [k]: Number(e.target.value) })} />{note && <span className="mute small">{note}</span>}</label>
  const time = (k: 'decision_time' | 'bank_cutoff', label: string, note = '') => <label>{label}<input type="time" value={s[k]} onChange={e => set({ ...s, [k]: e.target.value })} />{note && <span className="mute small">{note}</span>}</label>
  const dirty = JSON.stringify(s) !== JSON.stringify(q.data)
  return <form className="stack" style={{ gap: 20 }} onSubmit={e => { e.preventDefault(); save.mutate(s) }}><h1>Settings</h1>
    <section className="card stack"><h2>When to bid ₹10 lakh in big HNI</h2><p className="mute small">All three must pass.</p><div className="form">
      {num('trigger_qib', 'QIB demand (x)')}{num('trigger_big_hni', 'Big HNI demand (x)')}{num('trigger_gmp', 'Grey market premium (%)')}
      {num('hni_slots', 'Big HNI bids you can fund at once', 1, 'When they overlap, the better one gets the money and the rest go to retail.')}</div></section>
    <section className="card stack"><h2>Otherwise</h2><div className="form">
      {num('retail_min_qib', 'Retail when QIB is at least (x)', 1, 'Or when the grey market passes the limit above. Below that, skip. Set 0 to bid retail on everything.')}</div></section>
    <section className="card stack"><h2>Times</h2><div className="form">{time('decision_time', 'Decision on the last day')}{time('bank_cutoff', 'Your bank’s cut-off for HNI bids', 'Check with your bank. It can be earlier than the exchange’s.')}
      <label>Nightly update<input type="time" value={s.digest_time} disabled={!s.digest_on} onChange={e => set({ ...s, digest_time: e.target.value })} /><span className="check small"><input type="checkbox" checked={s.digest_on} onChange={e => set({ ...s, digest_on: e.target.checked })} aria-label="Send the nightly update" /><span className="mute">On</span></span></label>
      {num('tax_pct', 'Tax on short-term gains (%)', .1)}</div></section>
    <section className="card stack"><h2>AI for his videos</h2><p className="mute small">It only tells you whether he likes an IPO and why. Fixed rules make every decision. Keys go in the .env file on the server.</p>
      <div className="form"><label>Who reads them<select value={s.video_ai} onChange={e => set({ ...s, video_ai: e.target.value, video_model: null })}><option value="auto">Automatic, free ones only</option>{Object.entries(AI).map(([k, [n]]) => <option key={k} value={k}>{n}</option>)}<option value="off">Nobody</option></select></label>
        {AI[s.video_ai] && <label>Model<input value={s.video_model ?? ''} placeholder={ai.models[s.video_ai]} onChange={e => set({ ...s, video_model: e.target.value.trim() || null })} spellCheck={false} /><span className="mute small">Leave empty for the usual one.</span></label>}
        {paid && num('monthly_llm_budget_usd', 'Monthly budget (US$)', 1, `$${h.data.spent.toFixed(2)} used this month.`)}</div>
      <ul className="checks">{Object.entries(AI).filter(([k]) => s.video_ai === 'auto' ? k === 'gemini' || k === 'groq' : k === s.video_ai).map(([k, [n, key, note]]) => <li key={k}><b className={ai.keys[k] ? 'good' : 'mute'}>{ai.keys[k] ? '✓' : '–'}</b><div>{n}: {ai.keys[k] ? 'key is set' : <>add <code>{key}</code></>}<span className="mute small">{note}</span></div></li>)}</ul></section>
    <div className="row"><button className="btn main" disabled={!dirty || save.isPending}>{save.isPending ? 'Saving…' : 'Save'}</button>{dirty && <button type="button" className="btn" onClick={() => set(q.data)}>Discard changes</button>}{save.isSuccess && !dirty && <span className="good" role="status">Saved</span>}</div><Err e={save.error} /></form>
}

const JOB: Record<string, string> = { discover: 'Find IPOs', gmp: 'Grey market prices', watch: 'Check bids', demand_alerts: 'Demand and decision alerts', safety_net: 'Standby warnings on ntfy', follow_up: 'Allotment, listing and results', digest: 'Nightly update', videos: 'Find his videos', headlines: 'Headlines', research_alerts: 'Research alerts', history: 'Update history' }

export function Health() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['health'], queryFn: () => api<H>('health'), refetchInterval: 5000 })
  const run = useMutation({ mutationFn: (j: string) => api('jobs/' + j, 'POST'), onSuccess: () => qc.invalidateQueries({ queryKey: ['health'] }) })
  const mail = useMutation({ mutationFn: () => api<{ ok: boolean; message: string }>('test/email', 'POST') })
  if (!q.data) return q.error ? <Err e={q.error} /> : <Loading />
  const h = q.data, K = ({ on, name }: { on: boolean; name: string }) => <span className={'tag ' + (on ? 'good' : 'warn')}>{name}: {on ? 'set up' : 'not set'}</span>
  return <><section className="stack"><h1>Health</h1>
    {h.scheduler_minutes > 3 && <p className="error">The scheduler last ran {h.scheduler_minutes > 9999 ? 'never' : `${Math.round(h.scheduler_minutes)} minutes ago`}. Check that the beat container is running.</p>}
    <div className="card stack"><div className="row"><K on={h.keys.phone} name="Phone alerts" /><span className={'tag ' + (h.keys.email ? 'good' : '')}>Email: {h.keys.email ? 'set up' : 'not used'}</span><span className={'tag ' + (h.ai.using.length ? 'good' : '')}>AI for videos: {h.ai.using.length ? h.ai.using.map(p => AI[p][0]).join(', then ') : 'no key'}</span>
      {h.keys.email && <button className="btn" disabled={mail.isPending} onClick={() => mail.mutate()}>Send a test email</button>}{mail.data && <span className={'small ' + (mail.data.ok ? 'good' : 'bad')}>{mail.data.message}</span>}</div>
      <p className="mute small"><a href="#/phone">Phone alerts</a> are set up in the app. Email and AI keys are optional: set them in .env, then run docker compose up -d.</p></div></section>
    {h.sleep_gaps.length > 0 && <section className="card stack"><h2>Time missed during market hours</h2><ul className="plain num">{[...h.sleep_gaps].reverse().map(g => <li key={g.from}>{stamp(g.from)} to {new Date(g.to).toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata', hour: 'numeric', minute: '2-digit' })} <span className="mute">({g.minutes} minutes)</span></li>)}</ul>
      <p className="small">The app was not running or the computer was asleep.</p></section>}
    <section className="card stack"><h2>Jobs</h2><Err e={run.error} /><div className="scroll"><table><thead><tr><th>Job</th><th>State</th><th>Last run</th><th>Result</th><th /></tr></thead><tbody>
      {h.jobs.map(j => <tr key={j.name}><td>{JOB[j.name]}</td><td>{j.running ? <span className="tag info">Running</span> : j.ok == null ? <span className="tag">Not run yet</span> : j.ok ? <span className="tag good">OK</span> : <span className="tag bad">Failed</span>}</td><td className="small mute">{stamp(j.ts)}</td><td className="small">{j.message || '–'}</td><td><button className="btn small" disabled={!!j.running || run.isPending} onClick={() => run.mutate(j.name)}>Run now</button></td></tr>)}</tbody></table></div></section>
    {h.calls.length > 0 && <section className="card stack"><h2>Recent AI calls</h2><div className="scroll"><table className="num small"><thead><tr><th>When</th><th>Video</th><th>Model</th><th className="r">Cost</th><th>Result</th></tr></thead><tbody>
      {h.calls.map((c, i) => <tr key={i}><td>{stamp(c.ts)}</td><td>{c.subject}</td><td>{c.model}</td><td className="r">{c.usd ? '$' + c.usd.toFixed(3) : 'Free'}</td><td className={c.error ? 'bad' : 'good'}>{c.error ?? 'OK'}</td></tr>)}</tbody></table></div></section>}</>
}
