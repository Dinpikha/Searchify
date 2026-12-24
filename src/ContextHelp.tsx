import { useState } from 'react'
import { CircleHelp, X } from 'lucide-react'
import './learning.css'

type Props = { title: string; what: string; why: string; how: string; example: string; tutorial?: string; onOpenTutorial?: (id: string) => void }
export default function ContextHelp({ title, what, why, how, example, tutorial, onOpenTutorial }: Props) {
  const [open, setOpen] = useState(false)
  return <span className="context-help-wrap"><button type="button" className="context-help-button" aria-label={`Help: ${title}`} aria-expanded={open} onClick={() => setOpen((value) => !value)}><CircleHelp size={16} /></button>{open && <div className="context-help-pop" role="dialog" aria-label={`${title} help`}><button type="button" className="context-help-close" aria-label="Close help" onClick={() => setOpen(false)}><X size={15} /></button><h3>{title}</h3><dl><dt>What it does</dt><dd>{what}</dd><dt>Why it exists</dt><dd>{why}</dd><dt>How to use it</dt><dd>{how}</dd><dt>Example</dt><dd>{example}</dd></dl>{tutorial && <button type="button" className="learn-inline-link" onClick={() => { setOpen(false); onOpenTutorial?.(tutorial) }}>Open related tutorial</button>}</div>}</span>
}
