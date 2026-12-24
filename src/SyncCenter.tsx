import { useCallback, useEffect, useMemo, useState } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'
import { AlertTriangle, CheckCircle2, ChevronLeft, ChevronRight, CircleHelp, Cloud, Database, FileClock, Folder, LoaderCircle, RefreshCw, RotateCcw, ShieldCheck, Sparkles, UploadCloud, X } from 'lucide-react'
import { api, type RegisteredDirectory, type SyncJob, type SyncOverview } from './api'
import './sync-center.css'

const stamp = (value?: string | null) => value ? new Date(value).toLocaleString() : 'No recorded activity'
const count = (value?: number | null) => value === null || value === undefined ? 'Unavailable' : new Intl.NumberFormat().format(value)
const statusNames: Record<string, string> = { queued: 'Pending', processing: 'Processing', completed: 'Completed', failed: 'Failed', dry_run: 'Preview complete', available: 'API reachable', unavailable: 'Disconnected', 'not configured': 'Not configured', unknown: 'Unknown', 'not created': 'Not created' }

function Status({ value }: { value: string }) { return <span className={`sync-status ${value.replace(/\s/g, '-')}`}><i />{statusNames[value] ?? value}</span> }

function JobDetails({ job, onClose, onRetry }: { job: SyncJob; onClose: () => void; onRetry: () => void }) {
  return <div className="sync-modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}><motion.section className="sync-modal" role="dialog" aria-modal="true" aria-labelledby="job-detail-title" initial={{ opacity: 0, y: 10, scale: .98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 8, scale: .98 }}>
    <button className="sync-modal-close" onClick={onClose} aria-label="Close job details"><X size={18} /></button><span className="sync-overline">SYNC JOB DETAILS</span><h2 id="job-detail-title">Run <code>{job.id.slice(0, 12)}</code></h2><Status value={job.status} />
    <div className="sync-detail-grid"><div><span>Directory</span><b>{job.directory}</b></div><div><span>Run type</span><b>{job.dry_run ? 'Dry-run preview · no remote writes' : job.retry_failed ? 'Retry failed eligible files' : 'Synchronization'}</b></div><div><span>Files discovered</span><b>{count(job.discovered)}</b></div><div><span>Files processed</span><b>{count(job.processed)}</b></div><div><span>Files failed</span><b>{count(job.failed)}</b></div><div><span>Created</span><b>{stamp(job.created_at)}</b></div><div><span>Started</span><b>{stamp(job.started_at)}</b></div><div><span>Finished</span><b>{stamp(job.finished_at)}</b></div></div>
    {job.error && <p className="sync-job-error"><AlertTriangle size={16} />{job.error}</p>}
    {job.recovery_state && <p className="sync-job-recovery"><ShieldCheck size={16} />The job lease expired. A later approved run can recover eligible per-file claims through Searchify’s existing recovery flow.</p>}
    {job.retry_of && <p className="sync-muted">Retry of job {job.retry_of}</p>}
    {job.status === 'failed' && !job.dry_run && <button className="sync-primary sync-retry-detail" onClick={onRetry}><RotateCcw size={16} /> Retry eligible files</button>}
  </motion.section></div>
}

export default function SyncCenter() {
  const reduced = useReducedMotion()
  const [overview, setOverview] = useState<SyncOverview | null>(null)
  const [directories, setDirectories] = useState<RegisteredDirectory[]>([])
  const [jobs, setJobs] = useState<SyncJob[]>([])
  const [total, setTotal] = useState(0)
  const [status, setStatus] = useState('')
  const [query, setQuery] = useState('')
  const [appliedQuery, setAppliedQuery] = useState('')
  const [rootId, setRootId] = useState('')
  const [offset, setOffset] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [confirm, setConfirm] = useState<'sync' | 'preview' | 'retry' | null>(null)
  const [selected, setSelected] = useState<SyncJob | null>(null)
  const [busy, setBusy] = useState(false)
  const pageSize = 8

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true)
    try {
      const params = new URLSearchParams({ limit: String(pageSize), offset: String(offset) })
      if (status) params.set('status', status)
      if (appliedQuery) params.set('q', appliedQuery)
      const [nextOverview, jobPage, roots] = await Promise.all([api.syncOverview(), api.syncJobs(params), api.directories()])
      setOverview(nextOverview); setJobs(jobPage.jobs); setTotal(jobPage.total); setDirectories(roots); setError('')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'The local Searchify API is unavailable.')
    } finally { if (!quiet) setLoading(false) }
  }, [appliedQuery, offset, status])

  useEffect(() => { void load() }, [load])
  const hasActive = jobs.some((job) => job.status === 'queued' || job.status === 'processing') || (overview?.active_jobs ?? 0) > 0
  useEffect(() => {
    if (!hasActive) return
    const timer = window.setInterval(() => void load(true), 5000)
    return () => window.clearInterval(timer)
  }, [hasActive, load])
  const pages = Math.max(1, Math.ceil(total / pageSize))
  const currentPage = Math.floor(offset / pageSize) + 1
  const syncable = useMemo(() => directories.filter((directory) => directory.rules.sync_enabled), [directories])

  const runAction = async () => {
    setBusy(true); setError(''); setNotice('')
    try {
      if (confirm === 'retry' && selected) {
        const job = await api.retrySync(selected.id)
        setNotice(`Retry queued: ${job.id.slice(0, 12)}.`)
      } else {
        const job = await api.startSync(rootId ? Number(rootId) : null, confirm === 'preview')
        setNotice(confirm === 'preview' ? `Preview queued: ${job.id.slice(0, 12)}. No remote records will be written.` : `Sync queued: ${job.id.slice(0, 12)}.`)
      }
      setConfirm(null); setSelected(null); setOffset(0); await load(true)
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'The operation could not be started.') }
    finally { setBusy(false) }
  }

  const localOk = overview?.local_status === 'available'
  const remoteAvailable = overview?.supabase_status === 'available'
  return <motion.main className="content sync-page" initial={reduced ? false : { opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .28 }}>
    <header className="sync-page-heading"><div><span className="sync-overline"><span /> LOCAL-FIRST OPERATIONS</span><h1>Your data, <em>in sync.</em></h1><p>Monitor and manage how your local index connects with your remote search workspace.</p></div><button className="sync-refresh" onClick={() => void load()} disabled={loading}><RefreshCw size={16} className={loading ? 'sync-spin' : ''} /> Refresh status</button></header>
    {error && <div className="sync-alert" role="alert"><AlertTriangle size={18} /><span><b>Sync Center could not load or complete that request.</b>{error}</span><button onClick={() => void load()}>Try again</button></div>}
    {notice && <div className="sync-notice" role="status"><CheckCircle2 size={17} />{notice}<button aria-label="Dismiss notice" onClick={() => setNotice('')}><X size={15} /></button></div>}
    <div className={`sync-link-visual ${remoteAvailable ? 'connected' : 'disconnected'}`}><div className="sync-link-node local"><Database size={21} /><span><b>Local workspace</b><small>SQLite · {localOk ? 'available' : overview?.local_status ?? 'checking'}</small></span></div><div className="sync-link-track"><span className="sync-link-line" />{hasActive && <i className="sync-data-packet" />}<span className="sync-link-caption">{hasActive ? 'SYNC RUN ACTIVE' : remoteAvailable ? 'OPTIONAL CONNECTION' : overview?.supabase_status === 'not configured' ? 'CLOUD NOT CONFIGURED' : 'REMOTE API UNAVAILABLE'}</span></div><div className="sync-link-node remote"><Cloud size={21} /><span><b>Remote workspace</b><small>Supabase API · {overview?.supabase_status ? statusNames[overview.supabase_status] ?? overview.supabase_status : 'checking'}</small></span></div><p className="sync-link-foot"><ShieldCheck size={15} />Local indexing continues independently. Only directories with remote sync enabled are included in an approved run.</p></div>
    <section className="sync-workspace-panels"><article className="sync-surface local"><div className="sync-surface-head"><span className="sync-large-icon"><Database size={21} /></span><div><span className="sync-overline">LOCAL WORKSPACE</span><h2>Your private index</h2></div><Status value={overview?.local_status ?? 'unknown'} /></div><div className="sync-surface-metrics"><div><b>{count(overview?.local_records)}</b><span>Indexed records</span></div><div><b>{count(overview?.directories)}</b><span>Registered folders</span></div></div><div className="sync-surface-foot"><span>Last index activity</span><b>{stamp(overview?.last_indexed_at)}</b></div></article>
      <article className="sync-surface remote"><div className="sync-surface-head"><span className="sync-large-icon"><Cloud size={21} /></span><div><span className="sync-overline">REMOTE WORKSPACE</span><h2>Optional semantic store</h2></div><Status value={overview?.supabase_status ?? 'unknown'} /></div><div className="sync-surface-metrics"><div><b>{count(overview?.remote_records)}</b><span>Remote records</span></div><div><b>{count(overview?.recorded_completed)}</b><span>Locally recorded complete</span></div></div><p className="sync-remote-note">{overview?.remote_records_note ?? 'Remote counts are not available.'} A completed local journal state is not a live remote verification.</p><div className="sync-surface-foot"><span>Last successful sync</span><b>{stamp(overview?.last_successful_sync)}</b></div></article></section>
    <section className="sync-metric-strip"><div><span className="sync-metric-icon violet"><FileClock size={18} /></span><b>{count(overview?.eligible_records)}</b><span>Eligible records</span></div><div><span className="sync-metric-icon cyan"><FileClock size={18} /></span><b>{count(overview?.pending)}</b><span>Pending records</span></div><div><span className="sync-metric-icon rose"><AlertTriangle size={18} /></span><b>{count(overview?.failed)}</b><span>Failed records</span></div><div><span className="sync-metric-icon violet"><LoaderCircle size={18} /></span><b>{count(overview?.active_jobs)}</b><span>Active sync jobs</span></div><div><span className="sync-metric-icon green"><Sparkles size={18} /></span><b>{count(overview?.recorded_completed)}</b><span>Completed in local journal</span></div></section>

    <section className="sync-controls"><div><span className="sync-overline">EXPLICIT CLOUD ACTION</span><h2>Choose what to run</h2><p>Sync Now sends eligible derived records for enabled directories through Searchify’s existing sync service. Original file bodies are not stored in Supabase; summary processing follows the configured AI policy.</p></div><label className="sync-scope">Folder scope<select value={rootId} onChange={(event) => setRootId(event.target.value)}><option value="">All enabled folders</option>{syncable.map((directory) => <option key={directory.id} value={directory.id}>{directory.name}</option>)}</select></label><div className="sync-action-buttons"><button className="sync-preview" onClick={() => setConfirm('preview')} disabled={busy || !!hasActive}><FileClock size={16} /> Preview first</button><button className="sync-primary" onClick={() => setConfirm('sync')} disabled={busy || !!hasActive}><UploadCloud size={16} /> Sync now</button></div><div className="sync-controls-foot"><CircleHelp size={15} />Preview uses Searchify’s dry-run mode and makes no remote writes. Sync Now uses the existing workspace lock and file-level recovery rules.</div></section>

    <section className="sync-jobs-section"><div className="sync-section-title"><div><span className="sync-overline">BACKGROUND OPERATIONS</span><h2>Sync jobs</h2><p>Actual runs created by this workspace, including previews and retries.</p></div><span className="sync-total-count">{count(total)} jobs recorded</span></div><div className="sync-job-toolbar"><div className="sync-job-tabs">{[['', 'All jobs'], ['queued', 'Pending'], ['processing', 'Processing'], ['completed', 'Completed'], ['failed', 'Failed']].map(([value, label]) => <button key={value} className={status === value ? 'active' : ''} onClick={() => { setStatus(value); setOffset(0) }}>{label}</button>)}</div><form className="sync-job-search" onSubmit={(event) => { event.preventDefault(); setAppliedQuery(query.trim()); setOffset(0) }}><input aria-label="Search jobs by ID or directory" placeholder="Search job or folder" value={query} onChange={(event) => setQuery(event.target.value)} /><button aria-label="Apply job search"><RefreshCw size={14} /></button></form></div>
      <div className="sync-table-wrap"><table className="sync-job-table"><thead><tr><th>Job</th><th>Directory</th><th>Status</th><th>Discovered</th><th>Processed</th><th>Failed</th><th>Created</th><th /></tr></thead><tbody>{jobs.map((job) => <tr key={job.id} onClick={() => setSelected(job)}><td><button className="sync-job-id" onClick={() => setSelected(job)}>{job.id.slice(0, 12)}</button>{job.dry_run && <small>Preview</small>}{job.retry_of && <small>Retry</small>}</td><td className="sync-job-dir"><Folder size={15} />{job.directory}</td><td><Status value={job.status} /></td><td>{count(job.discovered)}</td><td>{count(job.processed)}</td><td>{count(job.failed)}</td><td>{stamp(job.created_at)}</td><td>{job.status === 'failed' && !job.dry_run && <button className="sync-row-retry" onClick={(event) => { event.stopPropagation(); setSelected(job); setConfirm('retry') }} aria-label={`Retry job ${job.id}`}><RotateCcw size={15} /></button>}</td></tr>)}</tbody></table>
        {!jobs.length && <div className="sync-empty"><div><FileClock size={22} /></div><b>{loading ? 'Loading saved jobs…' : 'No jobs match this view.'}</b><span>Jobs appear here after you explicitly preview or start a sync.</span></div>}</div>
      <div className="sync-pagination"><span>Page {currentPage} of {pages}</span><div><button onClick={() => setOffset(Math.max(0, offset - pageSize))} disabled={offset === 0} aria-label="Previous jobs"><ChevronLeft size={16} /></button><button onClick={() => setOffset(offset + pageSize)} disabled={offset + pageSize >= total} aria-label="Next jobs"><ChevronRight size={16} /></button></div></div>
    </section>
    {overview && <p className="sync-privacy-note"><ShieldCheck size={15} />Local-first by default. Remote totals are unavailable unless Searchify can verify them; source-file contents are not returned to this screen.</p>}
    <AnimatePresence>{selected && !confirm && <JobDetails job={selected} onClose={() => setSelected(null)} onRetry={() => setConfirm('retry')} />}{confirm && <div className="sync-modal-backdrop"><motion.section className="sync-confirm-modal" role="dialog" aria-modal="true" aria-labelledby="sync-confirm-title" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 8 }}><button className="sync-modal-close" onClick={() => setConfirm(null)} aria-label="Close confirmation"><X size={18} /></button><span className="sync-overline">REVIEW BEFORE STARTING</span><h2 id="sync-confirm-title">{confirm === 'preview' ? 'Preview this sync?' : confirm === 'retry' ? 'Retry this failed job?' : 'Start synchronization?'}</h2><p>{confirm === 'preview' ? 'Searchify will scan the selected registered scope and show what would be processed. Dry-run skips AI calls and remote writes.' : confirm === 'retry' ? 'Searchify will retry eligible failed records through its normal SyncService workflow. Permanent failures remain protected unless separately approved in the CLI.' : 'Searchify will scan enabled registered folders, reconcile eligible derived records with Supabase, and run the existing local AI and persistence pipeline. Original file bodies are not stored in Supabase; summary processing follows the configured AI policy.'}</p><div className="sync-confirm-scope"><Folder size={16} />{rootId ? directories.find((row) => row.id === Number(rootId))?.path : 'All registered folders with sync enabled'}</div><div className="sync-confirm-actions"><button className="sync-cancel" onClick={() => setConfirm(null)} disabled={busy}>Cancel</button><button className="sync-primary" onClick={() => void runAction()} disabled={busy}>{busy ? <LoaderCircle className="sync-spin" size={15} /> : confirm === 'preview' ? <FileClock size={15} /> : confirm === 'retry' ? <RotateCcw size={15} /> : <UploadCloud size={15} />}{busy ? 'Starting…' : confirm === 'preview' ? 'Run preview' : confirm === 'retry' ? 'Retry eligible files' : 'Start sync'}</button></div></motion.section></div>}</AnimatePresence>
  </motion.main>
}
