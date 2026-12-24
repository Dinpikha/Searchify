import { useCallback, useEffect, useState } from 'react'
import { motion, useReducedMotion } from 'framer-motion'
import { Activity, AlertTriangle, ChevronLeft, ChevronRight, Clock3, FileClock, Folder, LoaderCircle, RefreshCw, Search, ShieldCheck, Sparkles, UploadCloud, X, XCircle } from 'lucide-react'
import { api, type ActivityEvent } from './api'
import './sync-center.css'

const operationOptions = [
  ['', 'All recorded operations'], ['sync_run', 'Synchronization'], ['sync_started', 'Sync started'],
  ['sync_completed', 'Sync completed'], ['sync_failed', 'Sync failures'], ['sync_recovery', 'Recovery'],
  ['directory_scan', 'Directory scans'], ['directory_registered', 'Directory registration'],
  ['directory_removed', 'Directory removal'], ['directory_rules_updated', 'Rules updated'],
  ['summary_generation', 'Summary generation'], ['embedding_generation', 'Embedding generation'],
]
const statusName: Record<string, string> = { queued: 'Pending', processing: 'Processing', completed: 'Completed', failed: 'Failed', dry_run: 'Preview', stale: 'Stale' }
const time = (value: string) => { const date = new Date(value); return Number.isNaN(date.getTime()) ? 'Timestamp unavailable' : date.toLocaleString() }

function EventIcon({ event }: { event: ActivityEvent }) {
  if (event.status === 'failed') return <XCircle size={17} />
  if (event.category.includes('summary')) return <Sparkles size={17} />
  if (event.category.includes('embedding')) return <Activity size={17} />
  if (event.category.includes('directory')) return <Folder size={17} />
  if (event.category.includes('sync')) return <UploadCloud size={17} />
  return <FileClock size={17} />
}

export default function ActivityMonitor() {
  const reduced = useReducedMotion()
  const [events, setEvents] = useState<ActivityEvent[]>([])
  const [total, setTotal] = useState(0)
  const [query, setQuery] = useState('')
  const [appliedQuery, setAppliedQuery] = useState('')
  const [status, setStatus] = useState('')
  const [operation, setOperation] = useState('')
  const [after, setAfter] = useState('')
  const [before, setBefore] = useState('')
  const [offset, setOffset] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const limit = 20

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true)
    try {
      const params = new URLSearchParams({ limit: String(limit), offset: String(offset) })
      if (appliedQuery) params.set('q', appliedQuery)
      if (status) params.set('status', status)
      if (operation) params.set('operation', operation)
      if (after) params.set('after', `${after}T00:00:00Z`)
      if (before) params.set('before', `${before}T23:59:59Z`)
      const page = await api.activity(params)
      setEvents(page.events); setTotal(page.total); setError('')
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'The local Searchify API is unavailable.') }
    finally { if (!quiet) setLoading(false) }
  }, [after, appliedQuery, before, offset, operation, status])
  useEffect(() => { void load() }, [load])
  const active = events.some((event) => event.status === 'queued' || event.status === 'processing')
  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => void load(true), 6000)
    return () => window.clearInterval(timer)
  }, [active, load])
  const pageCount = Math.max(1, Math.ceil(total / limit))
  const pageNumber = Math.floor(offset / limit) + 1

  return <motion.main className="content sync-page activity-page" initial={reduced ? false : { opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .28 }}>
    <header className="sync-page-heading"><div><span className="sync-overline"><span /> RECORDED WORKSPACE EVENTS</span><h1>Activity, <em>in context.</em></h1><p>A chronological view of recorded sync runs, directory scans, and workspace actions.</p></div><button className="sync-refresh" onClick={() => void load()} disabled={loading}><RefreshCw size={16} className={loading ? 'sync-spin' : ''} /> Refresh activity</button></header>
    {error && <div className="sync-alert" role="alert"><AlertTriangle size={18} /><span><b>Activity could not be loaded.</b>{error}</span><button onClick={() => void load()}>Try again</button></div>}
    <section className="activity-filter-panel"><form onSubmit={(event) => { event.preventDefault(); setAppliedQuery(query.trim()); setOffset(0) }} className="activity-filter-search"><Search size={17} /><input aria-label="Search by job ID or directory" placeholder="Search jobs, folders, or recorded details" value={query} onChange={(event) => setQuery(event.target.value)} /><button>Search</button></form><div className="activity-filter-row"><label>Status<select value={status} onChange={(event) => { setStatus(event.target.value); setOffset(0) }}><option value="">All statuses</option><option value="queued">Pending</option><option value="processing">Processing</option><option value="completed">Completed</option><option value="failed">Failed</option><option value="dry_run">Preview</option></select></label><label>Operation<select value={operation} onChange={(event) => { setOperation(event.target.value); setOffset(0) }}>{operationOptions.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label><label>From<input type="date" value={after} onChange={(event) => { setAfter(event.target.value); setOffset(0) }} /></label><label>Through<input type="date" value={before} onChange={(event) => { setBefore(event.target.value); setOffset(0) }} /></label><button className="activity-reset" onClick={() => { setQuery(''); setAppliedQuery(''); setStatus(''); setOperation(''); setAfter(''); setBefore(''); setOffset(0) }}><X size={14} /> Reset filters</button></div></section>
    <section className="activity-timeline-panel"><div className="activity-list-head"><div><span className="sync-overline">LATEST FIRST</span><h2>Workspace timeline</h2></div><span>{total.toLocaleString()} recorded events</span></div>
      {loading && !events.length ? <div className="activity-loading"><LoaderCircle className="sync-spin" size={22} />Loading recorded activity…</div> : events.length ? <div className="activity-timeline">{events.map((event) => <article className={`activity-event ${event.status}`} key={event.id}><span className="activity-event-icon"><EventIcon event={event} /></span><span className="activity-event-rail" /><div className="activity-event-content"><div className="activity-event-top"><div><h3>{event.operation}</h3><span className="activity-event-status"><i />{statusName[event.status] ?? event.status}</span></div><time><Clock3 size={14} />{time(event.occurred_at)}</time></div><p>{event.detail}</p><div className="activity-event-meta">{event.directory && <span><Folder size={13} />{event.directory}</span>}{event.root_id !== null && <span>Directory #{event.root_id}</span>}{event.job_id && <span><FileClock size={13} />Job {event.job_id.slice(0, 12)}</span>}<span className="activity-event-source"><ShieldCheck size={13} />{event.source}</span></div></div></article>)}</div> : <div className="activity-empty"><div><Activity size={21} /></div><b>{loading ? 'Loading activity…' : 'No recorded events match these filters.'}</b><span>Searchify shows saved reports and job records. It does not invent historical events that were never persisted.</span></div>}
      <footer className="activity-pagination"><span>Page {pageNumber} of {pageCount}</span><div><button onClick={() => setOffset(Math.max(0, offset - limit))} disabled={offset === 0} aria-label="Previous activity page"><ChevronLeft size={16} /></button><button onClick={() => setOffset(offset + limit)} disabled={offset + limit >= total} aria-label="Next activity page"><ChevronRight size={16} /></button></div></footer>
    </section>
    <p className="sync-privacy-note"><ShieldCheck size={15} />History comes from browser activity records, saved directory scan jobs, and validated sync reports. Searches and older command-line indexing steps are not separately recorded.</p>
  </motion.main>
}
