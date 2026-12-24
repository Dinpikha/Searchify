export type LearningEvent = 'directory_registered' | 'scan_completed' | 'search_completed'
export type LearningProgress = {
  steps: Record<string, number>
  completed: string[]
  accessed: { id: string; at: string }[]
  confirmedEvents: Record<string, LearningEvent[]>
  lastAccessed?: string
}

const key = 'searchify.learning.progress.v1'
const empty = (): LearningProgress => ({ steps: {}, completed: [], accessed: [], confirmedEvents: {} })

export function readLearningProgress(): LearningProgress {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(key) ?? 'null')
    if (!parsed || typeof parsed !== 'object') return empty()
    const value = parsed as Partial<LearningProgress>
    const allowedEvents: LearningEvent[] = ['directory_registered', 'scan_completed', 'search_completed']
    const confirmedEvents = value.confirmedEvents && typeof value.confirmedEvents === 'object'
      ? Object.fromEntries(Object.entries(value.confirmedEvents).map(([id, events]) => [id, Array.isArray(events) ? events.filter((event): event is LearningEvent => allowedEvents.includes(event as LearningEvent)) : []]))
      : {}
    return {
      steps: value.steps && typeof value.steps === 'object' ? value.steps : {},
      completed: Array.isArray(value.completed) ? value.completed.filter((id): id is string => typeof id === 'string') : [],
      accessed: Array.isArray(value.accessed) ? value.accessed.filter((item) => item && typeof item.id === 'string' && typeof item.at === 'string').slice(0, 20) : [],
      confirmedEvents,
      lastAccessed: typeof value.lastAccessed === 'string' ? value.lastAccessed : undefined,
    }
  } catch { return empty() }
}

function write(value: LearningProgress) {
  try { localStorage.setItem(key, JSON.stringify(value)) } catch { /* local progress is optional when storage is unavailable */ }
  window.dispatchEvent(new Event('searchify:learning-progress'))
}

export function accessTutorial(id: string) {
  const current = readLearningProgress()
  write({ ...current, lastAccessed: id, accessed: [{ id, at: new Date().toISOString() }, ...current.accessed.filter((item) => item.id !== id)].slice(0, 20) })
}

export function setTutorialStep(id: string, step: number) {
  const current = readLearningProgress()
  write({ ...current, steps: { ...current.steps, [id]: Math.max(0, step) }, lastAccessed: id })
}

export function completeTutorial(id: string) {
  const current = readLearningProgress()
  write({ ...current, completed: [...new Set([...current.completed, id])], lastAccessed: id })
}

export function confirmTutorialEvent(id: string, event: LearningEvent) {
  const current = readLearningProgress()
  const confirmedEvents = current.confirmedEvents ?? {}
  write({ ...current, confirmedEvents: { ...confirmedEvents, [id]: [...new Set([...(confirmedEvents[id] ?? []), event])] } })
}

export function recordLearningEvent(type: LearningEvent) {
  window.dispatchEvent(new CustomEvent('searchify:learning-event', { detail: { type } }))
}
