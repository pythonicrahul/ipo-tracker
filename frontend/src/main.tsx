import '@fontsource-variable/ibm-plex-sans'
import { QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { StrictMode, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { api, type Health as H } from './api'
import { Dashboard } from './Dashboard'
import { Detail } from './Detail'
import { Alerts, Health, Settings, TrackRecord } from './Pages'
import { Phone } from './Phone'
import './styles.css'
import { Err } from './ui'

const NAV: [string, string, string][] = [['', 'IPOs', 'M3 17 9 11l4 4 8-9M15 6h6v6'], ['alerts', 'Alerts', 'M6 9a6 6 0 0 1 12 0c0 6 3 7 3 7H3s3-1 3-7M10 20a2 2 0 0 0 4 0'], ['phone', 'Phone', 'M8 2h8a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2M11 18h2'],
  ['record', 'History', 'M4 20V10M10 20V4M16 20v-7M22 20H2'], ['settings', 'Settings', 'M4 7h10M18 7h2M4 17h2M10 17h10M16 5v4M8 15v4'], ['health', 'Health', 'M2 12h5l3-8 4 16 3-8h5']]
const read = () => location.hash.replace(/^#\/?/, '').split('/')
type Session = { signed_in: boolean; password: boolean }

function Login() {
  const qc = useQueryClient(), [password, set] = useState('')
  const m = useMutation({ mutationFn: () => api<Session>('login', 'POST', { password }), onSuccess: () => qc.resetQueries() })
  return <div className="login"><form className="card" onSubmit={e => { e.preventDefault(); m.mutate() }}><img src={import.meta.env.BASE_URL + "icon.svg"} alt="" /><div><h1>IPO tracker</h1><p className="mute">Sign in to see your IPOs.</p></div>
    <input type="text" name="username" autoComplete="username" value="ipo" readOnly hidden /><label className="field">Password<input type="password" autoComplete="current-password" autoFocus required value={password} onChange={e => set(e.target.value)} /></label>
    <Err e={m.error} /><button className="btn main" disabled={m.isPending}>{m.isPending ? 'Signing in…' : 'Sign in'}</button><a href="/" className="small">What is IPO tracker?</a></form></div>
}

function Shell({ session }: { session: Session }) {
  const qc = useQueryClient(), [[page, arg], go] = useState(read)
  useEffect(() => { const f = () => { go(read()); scrollTo(0, 0) }; addEventListener('hashchange', f); return () => removeEventListener('hashchange', f) }, [])
  const h = useQuery({ queryKey: ['health'], queryFn: () => api<H>('health'), refetchInterval: 60000 }).data
  const out = useMutation({ mutationFn: () => api('logout', 'POST'), onSuccess: () => qc.resetQueries() })
  const failed = h?.jobs.filter(j => j.ok === false).length ?? 0
  return <div className="shell"><header className="side"><a className="brand" href="#/"><img src={import.meta.env.BASE_URL + "icon.svg"} alt="" />IPO tracker</a>
    <nav>{NAV.map(([k, n, d]) => <a key={k} href={'#/' + k} aria-current={k === page || (k === '' && page === 'ipo') ? 'page' : undefined}><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d={d} /></svg>{n}</a>)}</nav>
    <div className="foot">{h && <a href="#/health"><i className={'dot ' + (h.scheduler_minutes > 3 ? 'bad' : failed ? 'warn' : '')} />{h.scheduler_minutes > 3 ? 'Not running' : failed ? `${failed} job${failed > 1 ? 's' : ''} failing` : 'Running normally'}</a>}
      {session.password && <button className="link small" style={{ justifySelf: 'start', color: 'inherit' }} onClick={() => out.mutate()}>Sign out</button>}</div></header>
    <main>{h && h.ai.on && h.ai.missing.length > 0 && <p className="notice">AI reading is on, but {h.ai.missing.join(' and ')} {h.ai.missing.length > 1 ? 'are' : 'is'} not set in .env. Add it, or turn AI reading off in <a href="#/settings">Settings</a>.</p>}
      {h && !h.keys.phone && !h.keys.email && page !== 'phone' && <p className="notice">Alerts only show up in this app for now. <a href="#/phone">Send them to your phone</a></p>}
      {page === 'ipo' && arg ? <Detail key={arg} symbol={decodeURIComponent(arg)} /> : page === 'alerts' ? <Alerts /> : page === 'phone' ? <Phone /> : page === 'record' ? <TrackRecord /> : page === 'settings' ? <Settings /> : page === 'health' ? <Health /> : <Dashboard />}</main></div>
}

function App() {
  const s = useQuery({ queryKey: ['session'], queryFn: () => api<Session>('session'), staleTime: Infinity })
  useEffect(() => { const f = () => s.refetch(); addEventListener('signed-out', f); return () => removeEventListener('signed-out', f) }, [s])
  if (!s.data) return s.error ? <main><Err e={s.error} /></main> : null
  return s.data.signed_in ? <Shell session={s.data} /> : <Login />
}

createRoot(document.getElementById('root')!).render(<StrictMode><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: 1, staleTime: 5000 } } })}><App /></QueryClientProvider></StrictMode>)
