import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, stamp } from './api'
import { Err, Loading } from './ui'

type P = { on: boolean; server: string; topic: string | null; standby: { at: string; title: string; text: string }[] }

export function Phone() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['phone'], queryFn: () => api<P>('phone'), refetchInterval: 10000 })
  const [server, setServer] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const save = useMutation({ mutationFn: (b: { on: boolean; server: string; new_topic?: boolean }) => api<P>('phone', 'PUT', b),
    onSuccess: d => { setServer(null); setCopied(false); qc.setQueryData(['phone'], d); qc.invalidateQueries({ queryKey: ['health'] }) } })
  const test = useMutation({ mutationFn: () => api<{ ok: boolean; message: string }>('test/phone', 'POST') })
  if (!q.data) return q.error ? <Err e={q.error} /> : <Loading />
  const p = q.data, own = p.server !== 'https://ntfy.sh'
  if (!p.on) return <section className="stack"><h1>Phone alerts</h1><div className="card stack">
    <p>Get alerts on your phone with <a href="https://ntfy.sh" target="_blank" rel="noreferrer">ntfy</a>, a free, open-source app. No account needed.</p>
    <p className="mute small">Messages pass through ntfy’s public server under a random name only you know. They contain IPO names, demand and the verdict, never your holdings.</p>
    <div><button className="btn main" disabled={save.isPending} onClick={() => save.mutate({ on: true, server: p.server })}>Turn on phone alerts</button></div><Err e={save.error} /></div></section>
  return <><section className="stack"><h1>Phone alerts</h1><div className="card stack">
    <ol className="setup">
      <li><b>Install ntfy</b><div className="row"><a href="https://play.google.com/store/apps/details?id=io.heckel.ntfy" target="_blank" rel="noreferrer">Android</a><a href="https://apps.apple.com/us/app/ntfy/id1625396347" target="_blank" rel="noreferrer">iPhone</a></div></li>
      <li><b>In the app, tap + and enter this topic</b><div className="row"><code className="topic">{p.topic}</code><button className="btn" onClick={() => navigator.clipboard.writeText(p.topic!).then(() => setCopied(true))}>{copied ? 'Copied' : 'Copy'}</button></div>
        <span className="mute small">Treat it like a password: anyone who has it can read your alerts.{own && ` Choose “Use another server” and enter ${p.server}.`}</span></li>
      <li><b>Allow notifications</b><span className="mute small">On Android, also turn on “Instant delivery” for this topic and exclude ntfy from battery saving. Otherwise alerts can arrive late.</span></li>
      <li><b>Check that it works</b><div className="row"><button className="btn main" disabled={test.isPending} onClick={() => test.mutate()}>Send a test</button>{test.data && <span className={'small ' + (test.data.ok ? 'good' : 'bad')} role="status">{test.data.message}</span>}</div><Err e={test.error} /></li>
    </ol></div></section>
    <section className="card stack"><h2>If the app goes offline</h2><p>These warnings are already waiting on the ntfy server. The app cancels each one when it does its job in time, so you only get them if something went wrong.</p>
      {p.standby.length ? <div className="scroll"><table><thead><tr><th>Arrives</th><th>Message</th></tr></thead><tbody>{p.standby.map(m => <tr key={m.at + m.title}><td className="num" style={{ whiteSpace: 'nowrap' }}>{stamp(m.at)}</td><td><b>{m.title}</b><div className="mute small">{m.text}</div></td></tr>)}</tbody></table></div>
        : <p className="mute">None right now. They are added up to 3 days before an IPO closes.</p>}</section>
    <details className="card"><summary>Change or turn off</summary><div className="stack" style={{ marginTop: 14 }}>
      <label className="field">ntfy server<input value={server ?? p.server} onChange={e => setServer(e.target.value)} /><span className="mute small">Only change this if you run your own. It must be reachable from your phone, and best run somewhere other than this app so it can warn you if the app goes down.</span></label>
      <div className="row">{server !== null && server !== p.server && <button className="btn main" onClick={() => save.mutate({ on: true, server })}>Save server</button>}
        <button className="btn" onClick={() => save.mutate({ on: true, server: p.server, new_topic: true })}>New topic</button><button className="btn" onClick={() => save.mutate({ on: false, server: p.server })}>Turn off</button></div>
      <p className="mute small">A new topic stops anyone using the old one. You will need to subscribe again on your phone.</p><Err e={save.error} /></div></details></>
}
