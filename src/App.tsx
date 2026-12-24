import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from 'react'
import { motion, useReducedMotion } from 'framer-motion'
import { Activity, ArrowDownRight, ArrowUpRight, AudioLines, Blocks, Check, ChevronRight, CircleHelp, Command, Cpu, Database, FileSearch, Folder, Gauge, HardDrive, Hexagon, Layers3, LoaderCircle, RefreshCw, Search, Settings2, ShieldCheck, Sparkles, Zap } from 'lucide-react'
import { api, type HealthSnapshot, type WorkspaceSnapshot } from './api'
import Explore from './Explore'
import Directories from './Directories'
import { readAppPreferences, type AppPreferences } from './appPreferences'
import './settings.css'
import './theme.css'

const CoreVisual = lazy(() => import('./CoreVisual'))
const AIControlRoom = lazy(() => import('./AIControlRoom'))
const SyncCenter = lazy(() => import('./SyncCenter'))
const ActivityMonitor = lazy(() => import('./ActivityMonitor'))
const Learn = lazy(() => import('./Learn'))
const GuidedTour = lazy(() => import('./GuidedTour').then((module) => ({ default: module.GuidedTour })))
const Settings = lazy(() => import('./Settings'))
import type { TourId } from './GuidedTour'

type Page = 'Overview' | 'Explore' | 'Directories' | 'AI Control Room' | 'Sync center' | 'Activity' | 'Learn' | 'Settings'

const nav: { name: Page; icon: typeof Layers3 }[] = [
  { name: 'Overview', icon: Blocks }, { name: 'Explore', icon: FileSearch }, { name: 'Directories', icon: Folder },
  { name: 'AI Control Room', icon: Cpu }, { name: 'Sync center', icon: Database }, { name: 'Activity', icon: Activity },
  { name: 'Learn', icon: AudioLines }, { name: 'Settings', icon: Settings2 },
]

const value = (v: number | null | undefined) => v === null || v === undefined ? '—' : new Intl.NumberFormat().format(v)
const timeAgo = (iso?: string | null) => {
  if (!iso) return 'No recorded activity'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return 'Timestamp unavailable'
  const minutes = Math.max(0, Math.floor((Date.now() - date.getTime()) / 60000))
  return minutes < 1 ? 'Just now' : minutes < 60 ? `${minutes}m ago` : `${Math.floor(minutes / 60)}h ago`
}

function App() {
  const [preferences, setPreferences] = useState<AppPreferences>(readAppPreferences)
  const [systemTheme, setSystemTheme] = useState<'light' | 'dark'>(() => window.matchMedia?.('(prefers-color-scheme: light)').matches ? 'light' : 'dark')
  const [page, setPage] = useState<Page>(() => readAppPreferences().landingPage)
  const [workspace, setWorkspace] = useState<WorkspaceSnapshot | null>(null)
  const [health, setHealth] = useState<HealthSnapshot | null>(null)
  const [apiError, setApiError] = useState('')
  const [query, setQuery] = useState('')
  const [busy, setBusy] = useState(false)
  const [tour, setTour] = useState<TourId | null>(null)
  const [learningTarget, setLearningTarget] = useState<string | undefined>()
  const reduced = useReducedMotion()
  const statusCount = useMemo(() => workspace?.statuses ?? {}, [workspace])
  const navigate = useCallback((name: string) => { setPage(name as Page) }, [])

  useEffect(() => {
    const handler = (event: Event) => {
      const id = (event as CustomEvent<{ id?: TourId }>).detail?.id
      if (id) setTour(id)
    }
    window.addEventListener('searchify:start-tour', handler)
    return () => window.removeEventListener('searchify:start-tour', handler)
  }, [])
  useEffect(() => {
    const media = window.matchMedia?.('(prefers-color-scheme: light)')
    if (!media) return
    const updateTheme = () => setSystemTheme(media.matches ? 'light' : 'dark')
    media.addEventListener?.('change', updateTheme)
    return () => media.removeEventListener?.('change', updateTheme)
  }, [])
  useEffect(() => {
    const handler = () => setPreferences(readAppPreferences())
    window.addEventListener('searchify:preferences', handler)
    window.addEventListener('storage', handler)
    return () => { window.removeEventListener('searchify:preferences', handler); window.removeEventListener('storage', handler) }
  }, [])
  useEffect(() => {
    const handler = (event: Event) => {
      const id = (event as CustomEvent<{ id?: string }>).detail?.id
      if (id) { setLearningTarget(id); setPage('Learn') }
    }
    window.addEventListener('searchify:open-tutorial', handler)
    return () => window.removeEventListener('searchify:open-tutorial', handler)
  }, [])

  const refresh = async () => {
    setBusy(true)
    try {
      const [snapshot, diagnostics] = await Promise.all([api.workspace(), api.health()])
      setWorkspace(snapshot); setHealth(diagnostics); setApiError('')
    } catch (error) {
      setApiError(error instanceof Error ? error.message : 'Local engine unavailable')
    } finally { setBusy(false) }
  }

  useEffect(() => { void refresh(); const timer = window.setInterval(() => void refresh(), 30000); return () => window.clearInterval(timer) }, [])
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); setPage('Explore'); document.getElementById('global-search')?.focus() }
    }
    window.addEventListener('keydown', handler); return () => window.removeEventListener('keydown', handler)
  }, [])

  const startSearch = (event: React.FormEvent) => { event.preventDefault(); setPage('Explore') }
  const engineStatus = health ? 'Connected · verified' : apiError ? 'Engine offline' : 'Checking engine'

  const activeTheme = preferences.theme === 'system' ? systemTheme : preferences.theme
  return <div className="app-shell" data-theme={activeTheme} data-density={preferences.density} data-animations={preferences.animations ? 'on' : 'off'}>
    <aside className="sidebar">
      <a className="brand" href="#overview" onClick={(event) => { event.preventDefault(); setPage('Overview') }}><span className="brand-mark"><Hexagon size={22} strokeWidth={1.7} /><i /></span><span>searchify<span className="brand-version">WORKSPACE / 2.0</span></span></a>
      <div className="side-label">WORKSPACE</div>
      <nav>{nav.map(({ name, icon: Icon }) => <button key={name} className={`nav-item ${page === name ? 'active' : ''}`} onClick={() => setPage(name)}><Icon size={17} strokeWidth={1.8} /><span>{name}</span>{name === 'Activity' && (statusCount.failed ?? 0) > 0 && <b className="nav-alert" />}{page === name && <ChevronRight size={14} className="nav-chevron" />}</button>)}</nav>
      <div className="sidebar-bottom"><div className={`local-card ${apiError ? 'offline' : ''}`}><div className="local-icon"><ShieldCheck size={16} /></div><div><strong>Local first</strong><span>{engineStatus}</span></div><span className="status-dot" /></div><div className="sidebar-foot"><span>SEARCHIFY CORE</span><span>v2.0.0</span></div></div>
    </aside>
    <main className="main-area">
      <header className="topbar"><div className="breadcrumb"><button className="breadcrumb-home" onClick={() => setPage('Overview')}>Workspace</button><ChevronRight size={13} /><strong>{page}</strong></div><div className="top-actions"><div className="top-engine"><span className={`status-dot ${health ? '' : 'muted'}`} />{engineStatus}</div><button className="icon-button" aria-label="Refresh workspace" onClick={() => void refresh()}>{busy ? <LoaderCircle className="spin" size={17} /> : <RefreshCw size={16} />}</button><button className="help-button" aria-label="Help and tutorials" onClick={() => { setLearningTarget(undefined); setPage('Learn') }}><CircleHelp size={16} /></button><div className="avatar">S</div></div></header>
      {page === 'Overview' ? <motion.div className="content" initial={reduced ? false : { opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.35 }}>
        <div className="welcome-row"><div><div className="eyebrow"><span className="eyebrow-line" /> PERSONAL FILE INTELLIGENCE</div><h1>Your workspace,<br /><em>in focus.</em></h1><p className="welcome-copy">A clearer way to find what matters across your files.</p></div><div className="date-chip"><span className="date-pulse" /> LIVE WORKSPACE <span className="date-divider" /> LOCAL INDEX</div></div>
        <section className="hero-panel" data-tour="dashboard-hero">
          <div className="hero-grid" />
          <div className="hero-copy"><div className="hero-kicker"><span className="tiny-spark"><Sparkles size={13} /></span> SEARCHIFY INTELLIGENCE</div><h2>What are you<br />looking <em>for?</em></h2><p>Search your indexed workspace with a thought, a phrase, or a filename.</p>
            <form className="hero-search" onSubmit={startSearch}><Search size={19} /><input id="global-search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Try ‘the notes about launch planning’" /><button type="submit" aria-label="Explore search"><ArrowUpRight size={18} /></button></form>
            <div className="search-hint"><span>OPEN SEARCH</span><kbd><Command size={11} /> K</kbd><span className="hint-dot">·</span><span>LOCAL FILE DISCOVERY</span></div>
          </div>
          <div className="hero-art"><div className="orbit orbit-one" /><div className="orbit orbit-two" /><Suspense fallback={<div className="core-fallback" />}><CoreVisual /></Suspense><div className="core-label"><span className="core-signal" /><span><b>AI CORE</b><small>{health ? 'DIAGNOSTICS READY' : apiError ? 'API NOT REACHABLE' : 'VERIFYING RUNTIME'}</small></span></div><div className="float-tag tag-top"><span className="tag-glyph">∿</span> SEMANTIC <i>·</i> LOCAL</div><div className="float-tag tag-bottom"><span className="tag-glyph cyan">⌘</span> INDEX <i>·</i> {value(workspace?.indexed)} FILES</div></div>
          <div className="hero-foot"><span><span className="pulse-dot" /> ENGINE {health ? 'READY' : apiError ? 'UNAVAILABLE' : 'CHECKING'}</span><span>YOUR FILES STAY YOURS <ShieldCheck size={13} /></span></div>
        </section>
        <div className="section-heading"><div><span className="section-overline">A GLANCE</span><h3>Workspace signals</h3></div><span className="updated-label">{apiError ? 'Waiting for local API' : 'AUTO-REFRESH · 30 SEC'}</span></div>
        <section className="signal-grid">
          <article className="signal-card files-card"><div className="signal-top"><span className="signal-icon violet"><Layers3 size={16} /></span><span className="signal-caption">LOCAL INDEX</span><ArrowUpRight size={14} className="signal-arrow" /></div><div className="signal-number">{value(workspace?.indexed)}</div><div className="signal-bottom"><span>Indexed files</span><span className="signal-meta"><span className="mini-bars"><i /><i /><i /><i /><i /><i /><i /></span>{workspace?.database === 'available' ? 'INDEX READY' : workspace?.database ?? 'UNKNOWN'}</span></div></article>
          <article className="signal-card roots-card"><div className="signal-top"><span className="signal-icon cyan"><Folder size={16} /></span><span className="signal-caption">REGISTERED SCOPE</span><ArrowUpRight size={14} className="signal-arrow" /></div><div className="signal-number">{value(workspace?.registered_roots)}</div><div className="signal-bottom"><span>Directories</span><span className="signal-meta"><span className="micro-ring"><i /></span>EXPLICIT ROOTS</span></div></article>
          <article className="signal-card activity-card"><div className="signal-top"><span className="signal-icon amber"><Activity size={16} /></span><span className="signal-caption">INDEX ACTIVITY</span><ArrowDownRight size={14} className="signal-arrow" /></div><div className="signal-time">{timeAgo(workspace?.last_indexed_at)}</div><div className="signal-bottom"><span>Last recorded index</span><span className="signal-meta">{workspace?.last_indexed_at ? new Date(workspace.last_indexed_at).toLocaleDateString() : 'NO RECORD'}</span></div></article>
          <article className="signal-card health-card"><div className="signal-top"><span className="signal-icon green"><Gauge size={16} /></span><span className="signal-caption">LOCAL ENGINE</span><span className="health-check"><Check size={11} /></span></div><div className="health-state"><span className={`health-orb ${health ? '' : 'dim'}`} />{health ? 'Verified' : apiError ? 'Unavailable' : 'Checking'}</div><div className="signal-bottom"><span>Provider diagnostics</span><span className="signal-meta">{health ? 'HEALTH CHECK OK' : 'NO ASSUMPTIONS'}</span></div></article>
        </section>
        <div className="lower-grid"><section className="activity-panel"><div className="panel-head"><div><span className="section-overline">RECENT SIGNAL</span><h3>Index health</h3></div><button className="text-action" onClick={() => setPage('Activity')}>View activity <ChevronRight size={14} /></button></div><div className="index-line"><div className="index-line-icon"><HardDrive size={17} /></div><div className="index-line-copy"><strong>Recorded file states</strong><span>From the local processing journal</span></div><span className="index-total">{value(workspace?.indexed)} <small>files</small></span></div><div className="status-breakdown">{['completed', 'pending', 'processing', 'failed'].map((item) => <div className="status-row" key={item}><span className={`state-key ${item}`} /><span>{item}</span><b>{value(statusCount[item] as number | undefined)}</b></div>)}</div>{apiError && <div className="api-note"><span className="warning-mark">!</span><span><b>Local engine not connected</b>Start `searchify-web` to load live workspace data.</span></div>}</section>
          <section className="pipeline-panel"><div className="pipeline-bg" /><div className="panel-head"><div><span className="section-overline">HOW IT FLOWS</span><h3>From file to findable</h3></div><button className="pipeline-link" onClick={() => setPage('AI Control Room')}><Zap size={14} /></button></div><div className="pipeline-list">{[{n:'01',t:'File discovery',s:'Local folders',c:'violet'}, {n:'02',t:'AI processing',s:'Ollama runtime',c:'blue'}, {n:'03',t:'Vector search',s:'Supabase · optional',c:'cyan'}].map((step, index) => <div className="pipeline-step" key={step.n}><span className={`step-node ${step.c}`}>{step.n}</span><span className="step-copy"><b>{step.t}</b><small>{step.s}</small></span>{index < 2 && <span className="step-connector" />}</div>)}</div><div className="privacy-note"><ShieldCheck size={14} /><span>Local by default. Cloud sync is separately configured.</span></div></section></div>
      </motion.div> : page === 'Explore' ? <Explore initialQuery={query} defaultMode={preferences.searchMode} pageSize={preferences.resultsPerPage} /> : page === 'Directories' ? <Directories /> : page === 'AI Control Room' ? <div data-tour="ai-room"><Suspense fallback={<div className="content ai-loading"><LoaderCircle className="spin" size={26} />Loading AI Control Room…</div>}><AIControlRoom /></Suspense></div> : page === 'Sync center' ? <Suspense fallback={<div className="content ai-loading"><LoaderCircle className="spin" size={26} />Loading Sync Center…</div>}><SyncCenter /></Suspense> : page === 'Activity' ? <Suspense fallback={<div className="content ai-loading"><LoaderCircle className="spin" size={26} />Loading activity…</div>}><ActivityMonitor /></Suspense> : page === 'Learn' ? <Suspense fallback={<div className="content ai-loading"><LoaderCircle className="spin" size={26} />Loading learning centre…</div>}><Learn onNavigate={navigate} onStartTour={setTour} openTutorialId={learningTarget} onTutorialOpened={() => setLearningTarget(undefined)} /></Suspense> : page === 'Settings' ? <Suspense fallback={<div className="content ai-loading"><LoaderCircle className="spin" size={26} />Loading preferences…</div>}><Settings onNavigate={navigate} /></Suspense> : <motion.div className="content secondary-page" initial={reduced ? false : { opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }}><div className="eyebrow"><span className="eyebrow-line" /> SEARCHIFY WORKSPACE</div><h1>{page}<br /><em>workspace.</em></h1><p className="welcome-copy">This workspace area is ready for live Searchify controls as its service contract is connected.</p><div className="explore-card"><div className="explore-empty"><div className="empty-symbol"><Cpu size={22} /></div><strong>{page} controls are not connected yet</strong><span>Current engine status: {engineStatus}. This view will only show controls once they call the existing Searchify service.</span><button className="outline-action" onClick={() => void refresh()}><RefreshCw size={14} /> Refresh live status</button></div></div></motion.div>}
      {tour && <Suspense fallback={null}><GuidedTour id={tour} onNavigate={navigate} onClose={() => setTour(null)} /></Suspense>}
      <footer className="main-footer"><span>SEARCHIFY / LOCAL FILE INTELLIGENCE</span><span><span className="footer-shield"><ShieldCheck size={12} /></span> PRIVATE BY DESIGN</span></footer>
    </main>
  </div>
}

export default App
