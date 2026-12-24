import type { SearchMode } from './api'

export type AppPreferences = {
  theme: 'dark' | 'light' | 'system'
  density: 'comfortable' | 'compact'
  animations: boolean
  landingPage: 'Overview' | 'Explore' | 'Directories' | 'AI Control Room' | 'Sync center' | 'Activity' | 'Learn'
  searchMode: SearchMode
  resultsPerPage: number
  indexProfile: string
  maxFileSizeMb: number
  extensions: string[]
  include: string[]
  exclude: string[]
}

export const defaultPreferences: AppPreferences = {
  theme: 'dark', density: 'comfortable', animations: true, landingPage: 'Overview', searchMode: 'lexical', resultsPerPage: 30,
  indexProfile: 'source', maxFileSizeMb: 2,
  extensions: [],
  include: [], exclude: [],
}
const key = 'searchify.preferences.v1'
const pages = ['Overview', 'Explore', 'Directories', 'AI Control Room', 'Sync center', 'Activity', 'Learn']

export function readAppPreferences(): AppPreferences {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(key) ?? 'null')
    if (!raw || typeof raw !== 'object') return defaultPreferences
    const value = raw as Partial<AppPreferences>
    return {
      ...defaultPreferences,
      ...value,
      theme: ['dark', 'light', 'system'].includes(value.theme ?? '') ? value.theme! : defaultPreferences.theme,
      density: ['comfortable', 'compact'].includes(value.density ?? '') ? value.density! : defaultPreferences.density,
      landingPage: pages.includes(value.landingPage ?? '') ? value.landingPage! : defaultPreferences.landingPage,
      searchMode: value.searchMode === 'semantic' ? 'semantic' : 'lexical',
      resultsPerPage: [10, 20, 30, 50].includes(value.resultsPerPage ?? 30) ? value.resultsPerPage! : 30,
      maxFileSizeMb: Math.min(2, Math.max(0.1, Number(value.maxFileSizeMb) || 2)),
      extensions: Array.isArray(value.extensions) ? value.extensions.filter((item): item is string => typeof item === 'string' && /^\.[a-z\d]{1,12}$/i.test(item)).slice(0, 100) : defaultPreferences.extensions,
      include: Array.isArray(value.include) ? value.include.filter((item): item is string => typeof item === 'string').slice(0, 100) : [],
      exclude: Array.isArray(value.exclude) ? value.exclude.filter((item): item is string => typeof item === 'string').slice(0, 100) : [],
    }
  } catch { return defaultPreferences }
}

export function saveAppPreferences(value: AppPreferences) {
  localStorage.setItem(key, JSON.stringify(value))
  window.dispatchEvent(new CustomEvent('searchify:preferences', { detail: value }))
}
