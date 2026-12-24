import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'
import { Activity, AlertTriangle, ArrowDown, ArrowUpRight, BookOpen, CircleHelp, Clock3, Cpu, Database, HardDrive, Layers3, LoaderCircle, Network, RefreshCw, Router, Search, Server, ShieldCheck, Sparkles, Waves, X } from 'lucide-react'
import { api, type AIControlRoom as Snapshot, type AIPipelineStage, type AIModelStatus } from './api'
import './ai-control-room.css'
import './ai-embedding.css'

const AICoreVisual = lazy(() => import('./AICoreVisual'))

const stateLabel: Record<string, string> = { online: 'Verified available', offline: 'Offline', missing: 'Model not installed', not_configured: 'Not configured', unknown: 'Not verified', degraded: 'Degraded', completed: 'Completed', failed: 'Failed', dry_run: 'Preview only' }
const time = (stamp?: string | null) => stamp ? new Date(stamp).toLocaleString() : 'No recorded activity'
const duration = (seconds?: number | null) => seconds === null || seconds === undefined ? 'Not measured' : seconds < 60 ? `${seconds.toFixed(1)} sec` : `${Math.floor(seconds / 60)}m ${Math.round(seconds % 60)}s`
const bytes = (value?: number | null) => value === null || value === undefined ? 'Not exposed' : new Intl.NumberFormat().format(value)
const stageIcon = [Layers3, FileIcon, Sparkles, Waves, Database, Search]

function FileIcon({ size = 20 }: { size?: number }) { return <HardDrive size={size} /> }

function HealthPill({ state }: { state: string }) { return <span className={`ai-health ${state}`}><i />{stateLabel[state] ?? state}</span> }

function ModelCard({ model, index, onInspect }: { model: AIModelStatus; index: number; onInspect: () => void }) {
  const [open, setOpen] = useState(false)
  const Icon = [Sparkles, Waves, Router, Cpu][index] ?? Cpu
  return <motion.article className="ai-model-card" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: index * 0.05, duration: 0.28 }}>
    <div className="ai-model-top"><span className={`ai-model-icon model-${model.role}`}><Icon size={19} /></span><HealthPill state={model.state} /></div>
    <span className="ai-model-role">{model.label}</span><h3>{model.model}</h3><div className="ai-model-provider">{model.provider} <span>·</span> {model.dimensions ? `${model.dimensions} dimensions` : model.role === 'routing' ? 'Workflow classification' : 'Language model'}</div>
    <p>{model.purpose}</p>
    <div className="ai-model-actions"><button onClick={() => { setOpen(!open); onInspect() }} aria-expanded={open}>{open ? <X size={14} /> : <CircleHelp size={14} />}{open ? 'Hide details' : 'Model details'}</button></div>
    <AnimatePresence>{open && <motion.div className="ai-model-detail" initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }}><p>{model.detail}</p>{model.routes && <div><b>Supported routes</b><span>{model.routes.join(' · ')}</span></div>}</motion.div>}</AnimatePresence>
  </motion.article>
}

function PipelineNode({ stage, index, selected, onClick }: { stage: AIPipelineStage; index: number; selected: boolean; onClick: () => void }) {
  const Icon = stageIcon[index] ?? Activity
  const kind = stage.kind === 'remote_optional' ? 'REMOTE · OPTIONAL' : stage.kind === 'local_or_opt_in_cloud' ? 'LOCAL · CLOUD OPT-IN' : 'LOCAL'
  return <button className={`ai-stage ${selected ? 'selected' : ''} ${stage.health}`} onClick={onClick} aria-pressed={selected}>
    <span className="ai-stage-index">0{index + 1}</span><span className="ai-stage-icon"><Icon size={19} /></span><span className="ai-stage-copy"><b>{stage.label}</b><small>{kind}</small></span><span className={`ai-stage-light ${stage.health}`} />
  </button>
}

export default function AIControlRoom() {
  const [data, setData] = useState<Snapshot | null>(null)
  const [selected, setSelected] = useState('summarization')
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [expanded, setExpanded] = useState(false)
  const reduced = useReducedMotion()

  const refresh = useCallback(async (quiet = false) => {
    if (!quiet) setBusy(true)
    try { setData(await api.aiControlRoom()); setError('') }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'AI diagnostics are unavailable.') }
    finally { if (!quiet) setBusy(false) }
  }, [])
  useEffect(() => { void refresh(); const interval = window.setInterval(() => void refresh(true), 30000); return () => window.clearInterval(interval) }, [refresh])

  const selectedStage = data?.pipeline.find((item) => item.id === selected) ?? data?.pipeline[0]
  const coreState = data?.workspace.processing_now ? 'processing' : data?.runtime.state === 'offline' ? 'error' : 'idle'
  const statusCounts = useMemo(() => data?.activity.reduce((sum, run) => ({ summaries: sum.summaries + run.summaries_generated, embeddings: sum.embeddings + run.embeddings_generated }), { summaries: 0, embeddings: 0 }) ?? { summaries: 0, embeddings: 0 }, [data])

  return <motion.div className="content ai-room" initial={reduced ? false : { opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }}>
    <div className="ai-room-heading"><div><div className="eyebrow"><span className="eyebrow-line" /> SEARCHIFY INTELLIGENCE</div><h1>Inside the AI core.</h1><p>See how Searchify processes files, checks its models, and finds meaning.</p></div><button className="ai-refresh" onClick={() => void refresh()} disabled={busy}><RefreshCw size={16} className={busy ? 'ai-spin' : ''} />{busy ? 'Checking systems' : 'Refresh diagnostics'}</button></div>
    {error && <div className="ai-error-banner" role="alert"><AlertTriangle size={18} /><span><b>Could not load AI diagnostics</b>{error}</span><button onClick={() => void refresh()}>Try again</button></div>}
    {!data && busy && <div className="ai-loading"><LoaderCircle className="ai-spin" size={26} />Checking configured providers and the local index…</div>}
    {data && <>
      <section className={`ai-hero ${coreState}`} aria-label="Searchify AI system status">
        <div className="ai-hero-glow" /><div className="ai-hero-copy"><span className="ai-kicker"><span /> SYSTEM STATE · {coreState === 'error' ? 'ATTENTION' : coreState.toUpperCase()}</span><h2>Your intelligence,<br /><em>made visible.</em></h2><p>{coreState === 'processing' ? `${data.workspace.processing_now} file operation${data.workspace.processing_now === 1 ? ' is' : 's are'} currently processing. The exact AI stage is not exposed by the active worker.` : coreState === 'error' ? 'Ollama did not respond to the latest health check. Model availability is unverified.' : 'No active file processing is recorded. The core is standing by.'}</p>
          <div className="ai-hero-facts"><span><Database size={15} /> Local index <b>{data.local_database === 'available' ? 'Available' : data.local_database}</b></span><span><Server size={15} /> Ollama <b>{stateLabel[data.runtime.state] ?? data.runtime.state}</b></span><span><ShieldCheck size={15} /> AI policy <b>{data.ai_policy}</b></span></div>
        </div><div className="ai-core-stage"><div className="ai-orbit orbit-a" /><div className="ai-orbit orbit-b" /><div className="ai-orbit orbit-c" /><Suspense fallback={<div className="ai-core-fallback" aria-label="AI core visualization loading" />}><AICoreVisual state={coreState} /></Suspense><div className="ai-core-caption"><span className={`ai-core-dot ${coreState}`} />{coreState === 'processing' ? 'REAL WORK DETECTED' : coreState === 'error' ? 'RUNTIME NEEDS ATTENTION' : 'AMBIENT · IDLE'}</div><span className="ai-float-tag tag-model"><Cpu size={12} /> {data.models.find((model) => model.role === 'embeddings')?.model ?? 'Embedding model'}</span><span className="ai-float-tag tag-vector"><Network size={12} /> 768D VECTOR SPACE</span></div>
        <div className="ai-hero-footer"><span><span className="ai-live-bead" /> VERIFIED SNAPSHOT · {time(data.checked_at)}</span><button onClick={() => setExpanded(!expanded)}>{expanded ? 'Hide system notes' : 'How this state is determined'} <ArrowUpRight size={14} /></button></div>
        {expanded && <div className="ai-system-note">The live state combines the processing count from Searchify’s local journal with the Ollama health probe. When a file is processing, Searchify does not expose a cross-process per-stage signal, so no individual stage is highlighted.</div>}
      </section>

      <section className="ai-pipeline-section" data-tour="ai-pipeline"><div className="ai-section-heading"><div><span className="section-overline">THE PROCESSING PATH</span><h2>From local file to semantic match</h2><p>Stages run only when the selected Searchify workflow needs them. Select a stage to inspect its implementation and health.</p></div><span className="ai-pipeline-legend"><i className="local" /> Local <i className="remote" /> Remote optional</span></div>
        <div className="ai-pipeline-grid">{data.pipeline.map((stage, index) => <PipelineNode key={stage.id} stage={stage} index={index} selected={selected === stage.id} onClick={() => setSelected(stage.id)} />)}</div>
        {selectedStage && <AnimatePresence mode="wait"><motion.article key={selectedStage.id} className="ai-stage-detail" initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18 }}><div className="ai-stage-detail-title"><span className="ai-stage-icon large">{(() => { const Icon = stageIcon[data.pipeline.indexOf(selectedStage)] ?? Activity; return <Icon size={23} /> })()}</span><div><span className="section-overline">SELECTED PIPELINE STAGE</span><h3>{selectedStage.label}</h3></div><HealthPill state={selectedStage.health} /></div><p>{selectedStage.purpose}</p><div className="ai-stage-detail-grid"><div><span>Handled by</span><code>{selectedStage.module}</code></div><div><span>Model or service</span><b>{selectedStage.model ?? (selectedStage.kind === 'remote_optional' ? data.vector_store.provider : 'Searchify local engine')}</b></div><div><span>Last recorded activity</span><b>{selectedStage.activity === null || selectedStage.activity === undefined ? 'Not recorded for this stage' : typeof selectedStage.activity === 'string' ? time(selectedStage.activity) : `${selectedStage.activity} generated in recent reports`}</b></div><div><span>Execution note</span><b>{selectedStage.detail}</b></div></div></motion.article></AnimatePresence>}
      </section>

      <section className="ai-model-section" data-tour="ai-models"><div className="ai-section-heading"><div><span className="section-overline">MODEL CONFIGURATION</span><h2>Models powering Searchify</h2><p>Names come from the current configuration; availability comes from the Ollama model list.</p></div><button className="ai-link-button" onClick={() => void refresh()}><RefreshCw size={14} /> Check model availability</button></div><div className="ai-model-grid">{data.models.map((model, index) => <ModelCard key={model.role} model={model} index={index} onInspect={() => undefined} />)}</div>
      </section>

      <section className="ai-lower-grid">
        <article className="ai-provider-panel"><div className="ai-panel-heading"><div><span className="section-overline">LOCAL INFERENCE</span><h2>Ollama runtime</h2></div><HealthPill state={data.runtime.state} /></div><div className="ai-provider-line"><span className="ai-provider-symbol"><Server size={19} /></span><div><b>{data.runtime.provider}</b><span>{data.runtime.base_url ?? 'Local host configuration unavailable'}</span></div><button aria-label="Check Ollama connection" onClick={() => void refresh()}><RefreshCw size={14} /></button></div><p className="ai-provider-note">{data.runtime.status_note} This check sends no prompts or file content.</p><div className="ai-installed-list"><div><b>Available models</b><span>{data.runtime.available_models.length ? `${data.runtime.available_models.length} reported by runtime` : 'Model list unavailable'}</span></div>{data.runtime.available_models.length ? <div className="ai-tag-list">{data.runtime.available_models.map((model) => <span key={model}>{model}</span>)}</div> : <div className="ai-no-models"><AlertTriangle size={15} />No model names are shown until Ollama responds.</div>}</div></article>
        <article className="ai-vector-panel" data-tour="ai-vector"><div className="ai-panel-heading"><div><span className="section-overline">SEMANTIC MEMORY</span><h2>Vector storage & retrieval</h2></div><HealthPill state={data.vector_store.state} /></div><div className="ai-vector-flow"><span className="vector-local"><HardDrive size={17} /> Local SQLite index</span><ArrowDown size={15} /><span className="vector-cloud"><Database size={17} /> Supabase + pgvector</span></div><div className="ai-embedding-visual"><svg viewBox="0 0 240 96" role="img" aria-label="Conceptual vector neighborhood illustration; these are not actual file coordinates"><path d="M24 66 68 27 107 58 151 22 213 55M68 27l23 54 60-59 20 55M24 66l67 15 62-59 58 33" fill="none" stroke="url(#vectorGlow)" strokeWidth="1.5"/><defs><linearGradient id="vectorGlow"><stop stopColor="#a477ff"/><stop offset="1" stopColor="#52dce7"/></linearGradient></defs><circle cx="24" cy="66" r="5" fill="#a477ff"/><circle cx="68" cy="27" r="4" fill="#66dce8"/><circle cx="91" cy="81" r="3" fill="#9580ff"/><circle cx="107" cy="58" r="6" fill="#be8cff"/><circle cx="151" cy="22" r="5" fill="#66dce8"/><circle cx="171" cy="77" r="4" fill="#a477ff"/><circle cx="213" cy="55" r="6" fill="#69e2e5"/></svg><div><b>Meaning becomes geometry</b><span>Illustrative relationships only. Searchify does not expose real vector coordinates.</span></div></div><div className="ai-vector-specs"><div><span>Dimensions</span><b>{data.vector_store.dimensions}</b></div><div><span>Similarity</span><b>{data.vector_store.similarity}</b></div><div><span>Index</span><b>{data.vector_store.index}</b></div><div><span>Stored vectors</span><b>{bytes(data.vector_store.vector_count)}</b></div></div><p className="ai-vector-note"><AlertTriangle size={15} />{data.vector_store.status_note} HNSW and cosine are the repository migration configuration; live schema introspection is not performed.</p><details className="ai-learn"><summary><BookOpen size={15} /> What does this mean?</summary><p>An embedding places a summary at a point in a 768-value space. Cosine similarity compares direction to find related meaning. HNSW is the configured graph index used to narrow vector lookup. The actual vector values are not exposed here.</p></details><div className="ai-sync-foot"><span>Last successful sync</span><b>{time(data.vector_store.last_successful_sync)}</b></div></article>
      </section>

      <section className="ai-activity-section"><div className="ai-section-heading"><div><span className="section-overline">RECORDED OPERATIONS</span><h2>AI & processing activity</h2><p>{data.activity_note}</p></div><span className="ai-activity-totals"><Sparkles size={14} /> {statusCounts.summaries} summaries · {statusCounts.embeddings} embeddings generated in recent reports</span></div>
        {data.activity.length ? <div className="ai-activity-list">{data.activity.map((run) => <article key={run.id}><span className={`ai-activity-icon ${run.status}`}><Activity size={17} /></span><div className="ai-activity-main"><div><b>{run.operation}</b><HealthPill state={run.status} /></div><span>{time(run.started_at)}{run.finished_at ? ` · Finished ${time(run.finished_at)}` : ''}</span><small>{run.completed_files} files completed · {run.failed_files} failed · {run.summaries_generated} summaries generated · {run.embeddings_generated} embeddings generated</small></div><div className="ai-duration"><Clock3 size={14} />{duration(run.duration_seconds)}</div></article>)}</div> : <div className="ai-no-activity"><Clock3 size={18} /><span><b>No saved processing reports yet</b>Searchify has no report-backed AI activity to show. Diagnostics above are live provider checks.</span></div>}
        {data.invalid_report_count > 0 && <p className="ai-report-warning"><AlertTriangle size={14} />{data.invalid_report_count} unreadable report{data.invalid_report_count === 1 ? '' : 's'} were excluded from this view.</p>}
      </section>
      <div className="ai-privacy-line"><ShieldCheck size={15} /> Provider credentials and file contents are not included in these diagnostics.</div>
    </>}
  </motion.div>
}
