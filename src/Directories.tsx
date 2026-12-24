import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'
import { Activity, AlertCircle, ArrowLeft, Check, ChevronRight, Clock3, File, FileCode2, FileText, Folder, FolderPlus, HardDrive, LoaderCircle, Play, RefreshCw, Settings2, ShieldCheck, SlidersHorizontal, Trash2, X } from 'lucide-react'
import { api, type DirectoryFile, type DirectoryJob, type DirectoryRules, type RegisteredDirectory } from './api'
import { recordLearningEvent } from './learningProgress'
import ContextHelp from './ContextHelp'
import { readAppPreferences } from './appPreferences'
import './directories.css'
import './directories-more.css'

const formatDate = (value?: string | null) => value ? new Date(value).toLocaleString() : 'No scan recorded'
const size = (bytes: number) => bytes < 1024 ? `${bytes} B` : bytes < 1048576 ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1048576).toFixed(1)} MB`
const ago = (value?: string | null) => value ? new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' }).format(-Math.floor((Date.now() - new Date(value).getTime()) / 3600000), 'hour') : 'Never scanned'
const lines = (value: string) => value.split('\n').map((item) => item.trim()).filter(Boolean)
const linesText = (value: string[]) => value.join('\n')

function DirectoryIcon({ extension }: { extension?: string }) {
  if (['.py', '.js', '.ts', '.tsx', '.jsx', '.java', '.cpp', '.c', '.rs'].includes(extension ?? '')) return <FileCode2 />
  if (['.md', '.txt', '.rst', '.csv'].includes(extension ?? '')) return <FileText />
  return <File />
}

function RulesEditor({ value, onChange }: { value: DirectoryRules; onChange: (rules: DirectoryRules) => void }) {
  const chooseProfile = async (profile: string) => {
    try {
      const presets = await api.directoryProfiles()
      onChange({ ...presets[profile], ai: value.ai })
    } catch { onChange({ ...value, profile }) }
  }
  return <div className="dm-rules-form">
    <label>Directory profile<span>Start with settings made for this kind of folder.</span><select data-tour="directory-profile" aria-label="Directory profile" value={value.profile} onChange={(event) => void chooseProfile(event.target.value)}><option value="source">Code and project files</option><option value="documents">Documents</option><option value="android">Android project</option></select></label>
    <label>AI processing<span>Choose whether this folder follows workspace AI policy.</span><select aria-label="AI processing policy" value={value.ai} onChange={(event) => onChange({ ...value, ai: event.target.value as DirectoryRules['ai'] })}><option value="inherit">Use workspace setting</option><option value="local-only">Local only</option></select></label>
    <div className="dm-rule-columns">
      <label>Include patterns<span>Only process files matching these patterns.</span><textarea aria-label="Include patterns" value={linesText(value.include)} onChange={(event) => onChange({ ...value, include: lines(event.target.value) })} spellCheck={false} /></label>
      <label>Exclude patterns<span>Skip files and folders matching these patterns.</span><textarea aria-label="Exclude patterns" value={linesText(value.exclude)} onChange={(event) => onChange({ ...value, exclude: lines(event.target.value) })} spellCheck={false} /></label>
    </div>
    <label>Allowed file extensions<span>Comma separated. The engine checks which formats it can read.</span><input aria-label="Allowed extensions" value={value.extensions.join(', ')} onChange={(event) => onChange({ ...value, extensions: event.target.value.split(',').map((item) => item.trim()).filter(Boolean) })} /></label>
    <label>Maximum file size<span>Files larger than this are skipped. Searchify allows up to 2 MB.</span><div className="dm-size-input"><input aria-label="Maximum file size in megabytes" type="number" min="0.01" max="2" step="0.1" value={+(value.max_size / 1048576).toFixed(2)} onChange={(event) => onChange({ ...value, max_size: Math.max(1, Math.round(Number(event.target.value) * 1048576)) })} /><b>MB</b></div></label>
    <div className="dm-rule-note"><ShieldCheck size={16} /> Secret files, protected folders and symlinks stay excluded automatically.</div>
  </div>
}

export default function Directories() {
  const [directories, setDirectories] = useState<RegisteredDirectory[]>([])
  const [jobs, setJobs] = useState<DirectoryJob[]>([])
  const [selected, setSelected] = useState<RegisteredDirectory | null>(null)
  const [files, setFiles] = useState<DirectoryFile[]>([])
  const [fileTotal, setFileTotal] = useState(0)
  const [fileSort, setFileSort] = useState('name')
  const [extension, setExtension] = useState('')
  const [loadingMore, setLoadingMore] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [modal, setModal] = useState<'add' | 'rules' | 'remove' | null>(null)
  const [selection, setSelection] = useState<{ selection_id: string; path: string; name: string } | null>(null)
  const [draft, setDraft] = useState<DirectoryRules | null>(null)
  const [initialScan, setInitialScan] = useState(false)
  const [busy, setBusy] = useState(false)
  const [tab, setTab] = useState<'files' | 'activity' | 'rules'>('files')
  const reduced = useReducedMotion()
  const observedJobs = useRef<Map<string, string> | null>(null)

  const refresh = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true)
    try {
      const [roots, activity] = await Promise.all([api.directories(), api.directoryJobsAll()])
      setDirectories(roots)
      const nextJobs = activity as DirectoryJob[]
      if (observedJobs.current === null) observedJobs.current = new Map(nextJobs.map((job) => [job.id, job.status]))
      else {
        for (const job of nextJobs) {
          const previous = observedJobs.current.get(job.id)
          if ((previous === 'pending' || previous === 'processing') && job.status === 'completed') recordLearningEvent('scan_completed')
          observedJobs.current.set(job.id, job.status)
        }
      }
      setJobs(nextJobs)
      setSelected((current) => current ? roots.find((root) => root.id === current.id) ?? null : null)
      setError('')
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Searchify could not load directory information.') }
    finally { if (!quiet) setLoading(false) }
  }, [])

  useEffect(() => { void refresh(); const timer = window.setInterval(() => void refresh(true), 4000); return () => window.clearInterval(timer) }, [refresh])
  useEffect(() => {
    if (!selected) return
    const params = new URLSearchParams({ sort: fileSort, limit: '100' }); if (extension) params.set('extension', extension)
    let alive = true
    void Promise.all([api.directoryFiles(selected.id, params), api.directoryJobs(selected.id)]).then(([result, recent]) => {
      if (alive) { setFiles(result.files); setFileTotal(result.total); setJobs((all) => [...recent, ...all.filter((job) => job.root_id !== selected.id)]) }
    }).catch((reason) => alive && setError(reason instanceof Error ? reason.message : 'Could not load directory details.'))
    return () => { alive = false }
  }, [selected?.id, selected?.files, selected?.last_scan, fileSort, extension])

  const activeCount = useMemo(() => jobs.filter((job) => job.status === 'pending' || job.status === 'processing').length, [jobs])
  const indexedTotal = directories.reduce((sum, root) => sum + root.files, 0)
  const scanTimes = directories.map((root) => root.last_scan).filter(Boolean).sort()
  const lastScan = scanTimes[scanTimes.length - 1]

  const addDirectory = async () => {
    setBusy(true); setError('')
    try {
      const picked = await api.pickDirectory()
      const presets = await api.directoryProfiles()
      const preferences = readAppPreferences()
      const preset = presets[preferences.indexProfile] ?? presets.source
      setSelection(picked); setDraft({ ...preset, extensions: preferences.extensions.length ? preferences.extensions : preset.extensions, max_size: Math.round(preferences.maxFileSizeMb * 1048576), include: preferences.include.length ? preferences.include : preset.include, exclude: preferences.exclude.length ? preferences.exclude : preset.exclude }); setInitialScan(false); setModal('add')
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'The system folder picker could not open.') }
    finally { setBusy(false) }
  }
  const register = async () => {
    if (!selection || !draft) return
    setBusy(true)
    try {
      const root = await api.registerDirectory(selection.selection_id, draft, initialScan)
      recordLearningEvent('directory_registered')
      setModal(null); setSelection(null); await refresh(); if (root.scan_job) setJobs((current) => [root.scan_job!, ...current]); setSelected(root)
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not register this folder.') }
    finally { setBusy(false) }
  }
  const editRules = () => { if (selected) { setDraft(structuredClone(selected.rules)); setModal('rules') } }
  const saveRules = async () => {
    if (!selected || !draft) return
    setBusy(true)
    try { const root = await api.updateDirectoryRules(selected.id, draft); setSelected(root); setDirectories((all) => all.map((item) => item.id === root.id ? root : item)); setModal(null); setError('') }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not save these rules.') }
    finally { setBusy(false) }
  }
  const scan = async (root: RegisteredDirectory) => {
    setBusy(true); setError('')
    try { const job = await api.scanDirectory(root.id); observedJobs.current?.set(job.id, job.status); setJobs((all) => [job, ...all.filter((item) => item.id !== job.id)]) }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not start the scan.') }
    finally { setBusy(false) }
  }
  const remove = async () => {
    if (!selected) return
    setBusy(true)
    try { await api.removeDirectory(selected.id); setModal(null); setSelected(null); await refresh() }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not remove this registration.') }
    finally { setBusy(false) }
  }

  return <motion.div className="content dm-page" initial={reduced ? false : { opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }}>
    <div className="dm-heading"><div><div className="eyebrow"><span className="eyebrow-line" /> LOCAL FILE SCOPE</div><h1>Your directories</h1><p>Manage the folders Searchify monitors and controls what gets indexed.</p></div><div className="dm-heading-actions"><ContextHelp title="Registered directories" what="A registered directory is a folder Searchify may index under configured rules." why="Explicit registration limits the workspace to folders you chose." how="Add a folder with the local picker, review its rules, and start a scan when ready." example="Use the Documents profile for a folder of reports." tutorial="register-directory" onOpenTutorial={(id) => window.dispatchEvent(new CustomEvent('searchify:open-tutorial', { detail: { id } }))} /><button data-tour="add-directory" className="dm-primary" onClick={() => void addDirectory()} disabled={busy}><FolderPlus size={19} /> Add directory</button></div></div>
    {error && <div className="dm-alert" role="alert"><AlertCircle size={18} />{error}<button aria-label="Dismiss message" onClick={() => setError('')}><X size={15} /></button></div>}
    <section className="dm-metrics" aria-label="Directory workspace statistics">
      <article><span className="dm-metric-icon violet"><Folder size={19} /></span><div><b>{directories.length}</b><span>Registered directories</span></div></article>
      <article><span className="dm-metric-icon cyan"><HardDrive size={19} /></span><div><b>{indexedTotal.toLocaleString()}</b><span>Indexed files</span></div></article>
      <article><span className="dm-metric-icon amber"><Clock3 size={19} /></span><div><b className="dm-metric-time">{ago(lastScan)}</b><span>Last successful scan</span></div></article>
      <article><span className="dm-metric-icon green"><Activity size={19} /></span><div><b>{activeCount}</b><span>Active scan jobs</span></div></article>
    </section>
    <div className="dm-list-head"><div><h2>Registered folders</h2><p>Only folders you choose are included in the local index.</p></div><button className="dm-refresh" aria-label="Refresh directories" onClick={() => void refresh()}><RefreshCw size={16} /></button></div>
    {loading ? <div className="dm-loading"><LoaderCircle className="spin" size={25} />Loading your registered folders…</div> : directories.length === 0 ? <div className="dm-empty"><div><FolderPlus size={26} /></div><h3>No directories yet</h3><p>Choose a local folder to create your first Searchify scope. It will not be scanned until you start a scan.</p><button className="dm-primary" onClick={() => void addDirectory()}><FolderPlus size={17} /> Add your first directory</button></div> : <div className="dm-directory-list" data-tour="directory-list">{directories.map((root) => {
      const latest = jobs.find((job) => job.root_id === root.id && ['pending', 'processing'].includes(job.status))
      return <motion.article key={root.id} className={`dm-root-card ${!root.available ? 'unavailable' : ''}`} whileHover={reduced ? undefined : { y: -2 }} transition={{ duration: 0.18 }}>
        <button className="dm-root-main" onClick={() => { setSelected(root); setTab('files'); setExtension('') }} aria-label={`Open directory ${root.name}`}><span className="dm-folder-art"><Folder size={28} fill="currentColor" /></span><span className="dm-root-info"><span className="dm-root-title"><strong>{root.name}</strong><span className={`dm-status ${latest ? 'working' : root.available ? 'ready' : 'missing'}`}><i />{latest ? 'Scanning' : root.available ? root.scan_status === 'completed' ? 'Ready' : 'Not scanned' : 'Unavailable'}</span></span><span className="dm-root-path">{root.path}</span><span className="dm-root-meta"><span><HardDrive size={14} /> {root.files.toLocaleString()} indexed files</span><span><Clock3 size={14} /> {ago(root.last_scan)}</span><span className="dm-profile"><SlidersHorizontal size={13} /> {root.rules.profile} profile</span></span></span><ChevronRight className="dm-root-chevron" size={20} /></button>
        <div className="dm-root-actions"><button onClick={() => void scan(root)} disabled={Boolean(latest) || busy} aria-label={`Scan ${root.name}`}><Play size={15} /> {latest ? 'Scan running' : 'Scan now'}</button><button onClick={() => { setSelected(root); setDraft(structuredClone(root.rules)); setModal('rules') }} aria-label={`Configure ${root.name}`}><Settings2 size={15} /> Rules</button></div>
      </motion.article>
    })}</div>}

    <AnimatePresence>{selected && <motion.div className="dm-overlay" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onMouseDown={(event) => { if (event.target === event.currentTarget) setSelected(null) }}><motion.aside className="dm-detail" initial={{ x: 40, opacity: 0 }} animate={{ x: 0, opacity: 1 }} exit={{ x: 40, opacity: 0 }} transition={{ duration: 0.22 }} aria-label={`${selected.name} details`}>
      <header className="dm-detail-head"><button className="dm-back" onClick={() => setSelected(null)}><ArrowLeft size={17} /> All directories</button><button aria-label="Close directory details" className="dm-close" onClick={() => setSelected(null)}><X size={19} /></button></header>
      <div className="dm-detail-title"><span className="dm-folder-art large"><Folder size={32} fill="currentColor" /></span><div><h2>{selected.name}</h2><p>{selected.path}</p></div></div>
      <div className="dm-detail-stats"><div><b>{selected.files.toLocaleString()}</b><span>Indexed files</span></div><div><b>{ago(selected.last_scan)}</b><span>Last scan</span></div><div><b>{selected.scan_status}</b><span>Scan status</span></div></div>
      <div className="dm-detail-actions"><button className="dm-primary" onClick={() => void scan(selected)} disabled={busy || selected.scan_status === 'processing' || selected.scan_status === 'pending'}><Play size={16} /> Scan now</button><button className="dm-secondary" onClick={editRules}><Settings2 size={16} /> Configure rules</button><button className="dm-danger" onClick={() => setModal('remove')} aria-label="Remove directory registration"><Trash2 size={16} /></button></div>
      <div className="dm-tabs" role="tablist"><button role="tab" aria-selected={tab === 'files'} className={tab === 'files' ? 'active' : ''} onClick={() => setTab('files')}>Indexed files <span>{fileTotal}</span></button><button role="tab" aria-selected={tab === 'activity'} className={tab === 'activity' ? 'active' : ''} onClick={() => setTab('activity')}>Scan history</button><button role="tab" aria-selected={tab === 'rules'} className={tab === 'rules' ? 'active' : ''} onClick={() => setTab('rules')}>Rules</button></div>
      <div className="dm-detail-body">
        {tab === 'files' && <><div className="dm-file-controls"><label>File type<select aria-label="Filter indexed files by extension" value={extension} onChange={(event) => setExtension(event.target.value)}><option value="">All file types</option>{selected.rules.extensions.map((ext) => <option key={ext} value={ext}>{ext}</option>)}</select></label><label>Sort by<select aria-label="Sort indexed files" value={fileSort} onChange={(event) => setFileSort(event.target.value)}><option value="name">Name</option><option value="modified">Recently modified</option><option value="indexed">Recently indexed</option></select></label></div>{files.length ? <><div className="dm-files">{files.map((file) => <article key={file.path}><span className="dm-file-icon"><DirectoryIcon extension={file.extension} /></span><div><b>{file.name}</b><span>{file.path}</span><small>{file.extension || 'File'} · {size(file.size)} · Modified {new Date(file.modified_at).toLocaleDateString()}</small></div><span className="dm-file-state">{file.status}</span></article>)}</div>{files.length < fileTotal && <button className="dm-load-more" disabled={loadingMore} onClick={async () => { setLoadingMore(true); try { const params = new URLSearchParams({ sort: fileSort, limit: '100', offset: String(files.length) }); if (extension) params.set('extension', extension); const next = await api.directoryFiles(selected.id, params); setFiles((current) => [...current, ...next.files]); setFileTotal(next.total) } catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not load more files.') } finally { setLoadingMore(false) } }}>{loadingMore ? 'Loading…' : 'Load more files'} <span>{fileTotal - files.length} remaining</span></button>}</> : <div className="dm-detail-empty"><File size={20} />{fileTotal ? 'No indexed files match this file type.' : 'No files have been indexed in this folder yet.'}</div>}</>}
        {tab === 'activity' && <div className="dm-job-list">{jobs.filter((job) => job.root_id === selected.id).length ? jobs.filter((job) => job.root_id === selected.id).map((job) => <article key={job.id}><span className={`dm-job-orb ${job.status}`} /> <div><b>{job.status === 'completed' ? 'Scan completed' : job.status === 'failed' ? 'Scan failed' : 'Scan in progress'}</b><span>{formatDate(job.started_at)}</span>{job.finished_at && <small>Finished {formatDate(job.finished_at)}</small>}{job.error && <p>{job.error}</p>}</div><strong>{job.processed.toLocaleString()}<small> processed</small></strong></article>) : <div className="dm-detail-empty"><Clock3 size={20} />No scan activity recorded yet.</div>}</div>}
        {tab === 'rules' && <div className="dm-rule-summary"><div><span>Profile</span><b>{selected.rules.profile}</b></div><div><span>AI processing</span><b>{selected.rules.ai === 'local-only' ? 'Local only' : 'Workspace setting'}</b></div><div><span>Maximum file size</span><b>{size(selected.rules.max_size)}</b></div><div><span>Cloud synchronization</span><b>{selected.rules.sync_enabled ? 'Enabled' : 'Off'}</b></div><div><span>File extensions</span><p>{selected.rules.extensions.join(', ')}</p></div><div><span>Include patterns</span><p>{selected.rules.include.join('\n')}</p></div><div><span>Exclude patterns</span><p>{selected.rules.exclude.join('\n')}</p></div><div className="dm-recursive"><Check size={15} /> Searchify scans nested folders automatically.</div><button className="dm-secondary" onClick={editRules}><Settings2 size={15} /> Edit indexing rules</button></div>}
      </div>
    </motion.aside></motion.div>}</AnimatePresence>

    <AnimatePresence>{modal && <motion.div className="dm-modal-scrim" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) setModal(null) }}><motion.section className="dm-modal" initial={{ opacity: 0, y: 12, scale: .98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 8, scale: .98 }} aria-modal="true" role="dialog" aria-labelledby="dm-modal-title">
      <header><div><span className="section-overline">{modal === 'add' ? 'NEW DIRECTORY' : modal === 'rules' ? 'INDEXING SETTINGS' : 'REMOVE REGISTRATION'}</span><h2 id="dm-modal-title">{modal === 'add' ? 'Review your folder' : modal === 'rules' ? 'Configure indexing rules' : 'Remove this directory?'}</h2></div><button aria-label="Close dialog" onClick={() => setModal(null)}><X size={18} /></button></header>
      {modal === 'add' && selection && draft && <><div className="dm-selected-path"><Folder size={19} /><div><b>{selection.name}</b><span>{selection.path}</span></div><Check size={17} /></div><div className="dm-step-label"><span>Step 2 of 3</span><i /><b>Review rules</b><span>·</span><span>Confirm registration</span></div><RulesEditor value={draft} onChange={setDraft} /><label className="dm-scan-consent" data-tour="initial-scan"><input type="checkbox" checked={initialScan} onChange={(event) => setInitialScan(event.target.checked)} /><span><b>Start an initial scan after registration</b><small>Leave this off to register the folder without scanning it yet.</small></span></label><div className="dm-modal-foot"><button className="dm-secondary" onClick={() => setModal(null)}>Cancel</button><button data-tour="confirm-directory" className="dm-primary" onClick={() => void register()} disabled={busy}>{busy ? <LoaderCircle className="spin" size={16} /> : <Check size={16} />} Register directory</button></div></>}
      {modal === 'rules' && draft && <><RulesEditor value={draft} onChange={setDraft} /><div className="dm-modal-foot"><button className="dm-secondary" onClick={() => setModal(null)}>Cancel</button><button className="dm-primary" onClick={() => void saveRules()} disabled={busy}>{busy ? <LoaderCircle className="spin" size={16} /> : <Check size={16} />} Save rules</button></div></>}
      {modal === 'remove' && selected && <><div className="dm-remove-copy"><span><Trash2 size={21} /></span><p>This removes <b>{selected.name}</b> from Searchify and deletes its local indexed metadata. The original files on disk are preserved. Existing remote records are not removed by this action.</p><code>{selected.path}</code></div><div className="dm-modal-foot"><button className="dm-secondary" onClick={() => setModal(null)}>Keep directory</button><button className="dm-danger-confirm" onClick={() => void remove()} disabled={busy}>{busy ? <LoaderCircle className="spin" size={16} /> : <Trash2 size={16} />} Remove registration</button></div></>}
    </motion.section></motion.div>}</AnimatePresence>
  </motion.div>
}
