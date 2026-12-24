import { useEffect, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { ArrowLeft, ArrowRight, X } from 'lucide-react'
import './learning.css'

export type TourId = 'first-visit' | 'directory' | 'search' | 'ai'
const tours: Record<TourId, { title: string; steps: { page: string; selector: string; heading: string; body: string }[] }> = {
  'first-visit': { title: 'First-time workspace tour', steps: [
    { page: 'Overview', selector: '[data-tour="dashboard-hero"]', heading: 'Your workspace', body: 'The dashboard gathers real local index counts and health signals in one place.' },
    { page: 'Explore', selector: '[data-tour="search-input"]', heading: 'Find a file', body: 'Search registered folders by filename and indexed text or describe what you mean.' },
    { page: 'Directories', selector: '[data-tour="add-directory"]', heading: 'Choose what Searchify can see', body: 'Register only folders you explicitly select. Registration does not start a scan unless you opt in.' },
    { page: 'AI Control Room', selector: '[data-tour="ai-models"]', heading: 'Understand the AI services', body: 'Model and provider status comes from backend diagnostics. Open a stage to explore its role.' },
  ] },
  directory: { title: 'Directory walkthrough', steps: [
    { page: 'Directories', selector: '[data-tour="add-directory"]', heading: 'Add a directory', body: 'Use the local folder picker to explicitly choose a folder for Searchify.' },
    { page: 'Directories', selector: '[data-tour="directory-profile"]', heading: 'Choose a profile', body: 'After selecting a folder in the local picker, review the profile and rules. The profile selector appears in the real registration dialog.' },
    { page: 'Directories', selector: '[data-tour="initial-scan"]', heading: 'Choose whether to scan', body: 'Initial scanning is optional. Leave it off to register only, or opt in to start a scan after registration.' },
    { page: 'Directories', selector: '[data-tour="confirm-directory"]', heading: 'Confirm registration', body: 'This button submits the real registration to Searchify. The lesson event only records success after the backend confirms it.' },
  ] },
  search: { title: 'Search walkthrough', steps: [
    { page: 'Explore', selector: '[data-tour="search-input"]', heading: 'Start with what you know', body: 'Enter a filename, a few words, or a natural-language description.' },
    { page: 'Explore', selector: '[data-tour="search-modes"]', heading: 'Choose a search mode', body: 'Keyword search matches indexed text and names. AI semantic search compares meaning when its dependencies are available.' },
    { page: 'Explore', selector: '[data-tour="search-results"]', heading: 'Inspect actual results', body: 'Use filters and select a result to view available details or safely open the original file.' },
  ] },
  ai: { title: 'AI walkthrough', steps: [
    { page: 'AI Control Room', selector: '[data-tour="ai-models"]', heading: 'Check configured models', body: 'Review the actual configured summarization, embedding and routing services.' },
    { page: 'AI Control Room', selector: '[data-tour="ai-pipeline"]', heading: 'Follow the pipeline', body: 'Select pipeline stages to inspect local processing and optional remote storage.' },
    { page: 'AI Control Room', selector: '[data-tour="ai-vector"]', heading: 'Check remote vector storage', body: 'Supabase and pgvector status only reflects information verified by the backend.' },
  ] },
}

export function GuidedTour({ id, onNavigate, onClose }: { id: TourId; onNavigate: (page: string) => void; onClose: () => void }) {
  const tour = tours[id]
  const [index, setIndex] = useState(0)
  const step = tour.steps[index]
  const [target, setTarget] = useState<DOMRect | null>(null)
  useEffect(() => {
    setTarget(null)
    onNavigate(step.page)
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose() }
    window.addEventListener('keydown', escape)
    let attempts = 0
    let timerId = 0
    const locate = () => {
      const element = document.querySelector(step.selector)
      if (element) { element.scrollIntoView?.({ block: 'center', behavior: 'smooth' }); setTarget(element.getBoundingClientRect()) }
      else if (attempts++ < 20) timerId = window.setTimeout(locate, 100)
      else setTarget(null)
    }
    timerId = window.setTimeout(locate, 180)
    window.addEventListener('resize', locate)
    window.addEventListener('scroll', locate, true)
    return () => { window.clearTimeout(timerId); window.removeEventListener('resize', locate); window.removeEventListener('scroll', locate, true); window.removeEventListener('keydown', escape) }
  }, [index, onNavigate, step.page, step.selector])
  return <AnimatePresence><motion.div className="tour-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
    {target && <div className="tour-target-ring" style={{ top: target.top - 8, left: target.left - 8, width: target.width + 16, height: target.height + 16 }} />}
    <motion.section className="tour-card" role="dialog" aria-modal="true" aria-label={tour.title} initial={{ y: 16, opacity: 0 }} animate={{ y: 0, opacity: 1 }}><div className="tour-card-top"><span>{tour.title}</span><button aria-label="Exit tour" onClick={onClose}><X size={17} /></button></div><div className="tour-progress"><i style={{ width: `${((index + 1) / tour.steps.length) * 100}%` }} /></div><small>STEP {index + 1} OF {tour.steps.length}</small><h2>{step.heading}</h2><p>{step.body}</p>{!target && <span className="tour-target-note">The highlighted control is not currently visible. You can still continue the tour.</span>}<div className="tour-controls"><button onClick={() => index ? setIndex((value) => value - 1) : onClose()}>{index ? <><ArrowLeft size={15} /> Back</> : 'Exit tour'}</button><button className="tour-next" onClick={() => index + 1 < tour.steps.length ? setIndex((value) => value + 1) : onClose()}>{index + 1 === tour.steps.length ? 'Finish' : <>Next <ArrowRight size={15} /></>}</button></div><button className="tour-skip" onClick={onClose}>Skip walkthrough</button></motion.section>
  </motion.div></AnimatePresence>
}

export const tourCatalog: { id: TourId; title: string; description: string }[] = [
  { id: 'first-visit', title: 'First-time user', description: 'Meet the dashboard, search, folders and AI engine.' },
  { id: 'directory', title: 'Directory walkthrough', description: 'Learn how folder registration and scanning work.' },
  { id: 'search', title: 'Search walkthrough', description: 'Compare search modes and explore real results.' },
  { id: 'ai', title: 'AI walkthrough', description: 'Explore model configuration and pipeline diagnostics.' },
]
