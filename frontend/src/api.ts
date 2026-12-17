export type Category = 'big_hni' | 'small_hni' | 'retail' | 'shareholder'
export type Next = { owner: 'you' | 'app' | 'done'; text: string; urgent: boolean; buttons: string[] }
export type Snap = { ts: string; source_time: string | null; qib: number | null; big_hni: number | null; small_hni: number | null; retail: number | null; total: number | null }
export type Result = { date: string; open: number; close: number; gain_open: number; gain_close: number }
export type Row = {
  symbol: string; name: string; start: string; end: string; price_low: number; price_high: number; lot: number | null
  phase: string; phase_label: string; next: Next; checks: CheckRow[]; money: Money; headline: string; video: { id: string; url: string; title: string; stance: Stance | null; source: string | null } | null; gmp: { premium: number; pct: number; ts: string } | null; snap: Snap | null
  gain: number | null; funds: number | null; allotment_day: string; listing_day: string; verdict: string; crossed: boolean
  mine: { status: string; category?: Category; shares?: number } | null; result: Result | null
}
export type Stance = 'strong_positive' | 'positive' | 'neutral' | 'cautious' | 'negative'
export const STANCE: Record<Stance, [string, string]> = { strong_positive: ['good', 'Very positive'], positive: ['good', 'Positive'], neutral: ['', 'Neutral'], cautious: ['warn', 'Cautious'], negative: ['bad', 'Negative'] }
export type Rule = { qib: number; big_hni: number; gmp: number }
export type CheckRow = { name: string; value: number | null; need: number; unit: string; ok: boolean }
export type Money = { free: boolean; why: string | null; note: string | null }
export type Upcoming = { name: string; opens: string | null; closes: string | null; band: string | null; pct: number | null }
export type Option = { category: Category; shares_bid: number; amount: number; odds: number; expected_profit: number | null; profit_if_allotted: number | null; worst_case: number }
export type AlertRow = { _id: string; symbol: string; kind: string; subject: string; ts: string; email: string; phone?: string; error: string | null }
export type Detail = {
  i: { _id: string; name: string; start: string; end: string; price_low: number; price_high: number; lot: number | null; registrar?: string; mine?: Row['mine']; urls?: { rhp: string | null; anchor: string | null }; view?: { stance: Stance | null; video_id: string | null } }
  phase: string; phase_label: string; next: Next; checks: CheckRow[]; money: Money; crossed: boolean; headlines: { title: string; link: string }[]; videos: { id: string; title: string }[]; decision: { verdict: string; headline: string; reasons: string[] }
  video: null | { id: string; stance: Stance | null; source: 'you' | 'ai' | null; model?: string; several: boolean; captions: boolean; moments: { label: string; t: number; quote: string; url: string }[]; summary: string | null; rank: number | null; ranked_out_of: number | null; his_positives: string[]; his_risks: string[]; url: string; title: string }
  gmp: Row['gmp']; gmp_before: number | null; snap: Snap | null; estimates: Record<string, number>; gain: number | null; options: Option[]; show_odds: boolean
  funds: number | null
  allotment_day: string; listing_day: string; snapshots: Snap[]; gmp_series: { ts: string; pct: number; premium: number }[]; alerts: AlertRow[]; rule: Rule
}
export type Settings = {
  trigger_qib: number; trigger_big_hni: number; trigger_gmp: number; retail_min_qib: number; hni_slots: number; tax_pct: number
  decision_time: string; bank_cutoff: string; digest_on: boolean; digest_time: string; video_ai: string; video_model: string | null
  monthly_llm_budget_usd: number; youtube_channel_id: string; bad_listing_pct: number
}
export type Health = {
  jobs: { name: string; queue: string; ok: boolean | null; ts: string | null; last_ok: string | null; message: string | null; seconds: number | null; running: string | null }[]
  scheduler_minutes: number; ai: { using: string[]; wanted: string; keys: Record<string, boolean>; models: Record<string, string> }; keys: { email: boolean; phone: boolean }; sleep_gaps: { from: string; to: string; minutes: number }[]; spent: number; budget: number
  calls: { ts: string; subject: string; provider: string; model: string; usd: number; error: string | null }[]
}
type Stats = { n: number; mean?: number; median?: number; loss_pct?: number; worst?: number; rupees_each?: number }
export type Study = { study: null | { made: string; train: number; test: number; test_mean_abs_error: number; test_correlation: number; rules: { rule: string; before: Stats; after: Stats }[]; bands: ({ band: string } & Stats)[] }
  recent: { symbol: string; listing_date: string; qib: number; big_hni: number; retail: number; gain: number }[] }

export async function api<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const r = await fetch('/api/' + path, { method, headers: method === 'GET' ? {} : { 'X-IPO': '1', 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })
  const data = await r.json().catch(() => null)
  if (r.status === 401 && path !== 'login') dispatchEvent(new Event('signed-out'))
  if (!r.ok) throw new Error(typeof data?.detail === 'string' ? data.detail : `The server replied ${r.status}`)
  return data as T
}

export const CATEGORY: Record<Category, string> = { big_hni: 'Big HNI', small_hni: 'Small HNI', retail: 'Retail', shareholder: 'Shareholder' }
export const rupees = (x: number | null | undefined) => x == null ? '–' : (x < 0 ? '−' : '') + '₹' + Math.abs(Math.round(x)).toLocaleString('en-IN')
export const times = (x: number | null | undefined) => x == null ? '–' : (x >= 100 ? x.toFixed(0) : x.toFixed(1)) + 'x'
export const pct = (x: number | null | undefined, sign = false) => x == null ? '–' : (x < 0 ? '−' : sign ? '+' : '') + Math.abs(x).toFixed(1) + '%'
export const day = (s: string) => new Date(s.length === 10 ? s + 'T00:00:00' : s).toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' })
export const stamp = (s: string | null) => s ? new Date(s).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }) : 'never'
export const words = (s: string) => { const t = s.replace(/_/g, ' '); return t[0].toUpperCase() + t.slice(1) }
