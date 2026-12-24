import type { FormEvent } from 'react'
import { useEffect, useMemo, useState } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'
import { ArrowUpRight, CalendarClock, Check, ChevronLeft, ChevronRight, Clock3, Code2, Database, File, FileCode2, FileImage, FileJson2, FileSearch, FileText, Filter, Folder, HardDrive, History, LoaderCircle, RotateCcw, Search, Sparkles, X } from 'lucide-react'
import { api, type RegisteredDirectory, type SearchMode, type SearchResult } from './api'
import { recordLearningEvent } from './learningProgress'
import ContextHelp from './ContextHelp'
import './explore.css'

type HistoryItem = { query: string; mode: SearchMode; at: string }
const historyKey = 'searchify.explore.history.v1'
const suggestions = ['Python projects', 'Resume', 'YOLO training', 'Database configuration']
const readHistory = (): HistoryItem[] => {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(historyKey) ?? '[]')
    return Array.isArray(value) ? value.filter((item): item is HistoryItem => typeof item?.query === 'string' && (item.mode === 'lexical' || item.mode === 'semantic') && typeof item.at === 'string').slice(0, 12) : []
  } catch { return [] }
}
const writeHistory = (items: HistoryItem[]) => { try { localStorage.setItem(historyKey, JSON.stringify(items)) } catch { return } }
const clearHistoryStorage = () => { try { localStorage.removeItem(historyKey) } catch { return } }
const iconFor = (extension: string) => {
  if (['.py', '.js', '.ts', '.tsx', '.jsx', '.rs', '.go', '.java'].includes(extension)) return FileCode2
  if (['.json', '.toml', '.yaml', '.yml', '.ini'].includes(extension)) return FileJson2
  if (['.png', '.jpg', '.jpeg', '.gif', '.svg'].includes(extension)) return FileImage
  if (['.md', '.txt', '.pdf', '.doc', '.docx'].includes(extension)) return FileText
  return File
}
const formatSize = (bytes: number) => bytes < 1024 ? `${bytes} B` : bytes < 1024 * 1024 ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`
const dateLabel = (value: string) => { const date = new Date(value); return Number.isNaN(date.getTime()) ? 'Date unavailable' : date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) }
const shortTime = (value: string) => new Date(value).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })

type Props = { initialQuery?: string; defaultMode?: SearchMode; pageSize?: number }
export default function Explore({ initialQuery = '', defaultMode = 'lexical', pageSize: requestedPageSize = 30 }: Props) {
  const reduced = useReducedMotion()
  const [query, setQuery] = useState(initialQuery)
  const [mode, setMode] = useState<SearchMode>(defaultMode)
  const [directories, setDirectories] = useState<RegisteredDirectory[]>([])
  const [directory, setDirectory] = useState('')
  const [extension, setExtension] = useState('')
  const [maxSize, setMaxSize] = useState('')
  const [dateRange, setDateRange] = useState('')
  const [sort, setSort] = useState<'relevance' | 'name' | 'modified'>('relevance')
  const [results, setResults] = useState<SearchResult[]>([])
  const [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(0)
  const [loading, setLoading] = useState(false)
  const [searched, setSearched] = useState(false)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState<SearchResult | null>(null)
  const [opening, setOpening] = useState(false)
  const [openError, setOpenError] = useState('')
  const [history, setHistory] = useState<HistoryItem[]>(readHistory)
  const [showHistory, setShowHistory] = useState(false)
  const [moreFilters, setMoreFilters] = useState(false)
  const pageSize = requestedPageSize

  const activeFilters = useMemo(() => [
    directory && { key: 'directory', label: `Folder: ${directories.find((item) => String(item.id) === directory)?.path ?? directory}` },
    extension && { key: 'extension', label: `Type: ${extension}` },
    dateRange && { key: 'dateRange', label: `Modified: ${dateRange === '365' ? 'past year' : `past ${dateRange} days`}` },
    maxSize && { key: 'maxSize', label: `Size: ≤ ${formatSize(Number(maxSize))}` },
  ].filter((item): item is { key: string; label: string } => Boolean(item)), [dateRange, directories, directory, extension, maxSize])

  useEffect(() => { api.directories().then(setDirectories).catch(() => setDirectories([])) }, [])
  useEffect(() => { setQuery(initialQuery) }, [initialQuery])

  const search = async (event?: FormEvent, nextOffset = 0, prior?: HistoryItem) => {
    event?.preventDefault()
    const text = prior?.query ?? query.trim()
    const searchMode = prior?.mode ?? mode
    if (!text) { setError('Enter a filename or describe what you’re looking for.'); return }
    setLoading(true); setError(''); setSearched(true); setOffset(nextOffset); setShowHistory(false); setMoreFilters(false)
    const params = new URLSearchParams({ q: text, mode: searchMode, limit: String(pageSize), offset: String(nextOffset), sort })
    if (directory) params.set('directory', directory)
    if (extension) params.set('extension', extension)
    if (maxSize) params.set('max_size', maxSize)
    if (dateRange) params.set('modified_after', new Date(Date.now() - Number(dateRange) * 86400000).toISOString())
    try {
      const response = await api.search(params)
      setResults(response.results); setTotal(response.total)
      recordLearningEvent('search_completed')
      const item = { query: text, mode: searchMode, at: new Date().toISOString() }
      const updated = [item, ...history.filter((entry) => !(entry.query === text && entry.mode === searchMode))].slice(0, 12)
      setHistory(updated); writeHistory(updated)
    } catch (reason) {
      setResults([]); setTotal(0)
      setError(reason instanceof Error ? reason.message : 'Search failed. Check the local Searchify engine and try again.')
    } finally { setLoading(false) }
  }

  const replay = (item: HistoryItem) => { setQuery(item.query); setMode(item.mode); void search(undefined, 0, item) }
  const resetFilters = () => { setDirectory(''); setExtension(''); setDateRange(''); setMaxSize(''); setSort('relevance') }
  const removeFilter = (key: string) => {
    if (key === 'directory') setDirectory('')
    if (key === 'extension') setExtension('')
    if (key === 'dateRange') setDateRange('')
    if (key === 'maxSize') setMaxSize('')
  }
  const openOriginal = async () => {
    if (!selected) return
    setOpening(true); setOpenError('')
    try { await api.openFile(selected.path) } catch (reason) { setOpenError(reason instanceof Error ? reason.message : 'The file could not be opened.') } finally { setOpening(false) }
  }

  return <motion.div className="content explore-page" initial={reduced ? false : { opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .25 }}>
    <header className="explore-heading"><div><h1>Find your files.</h1><p>Search by filename, keywords, or simply describe what you’re looking for.</p></div><ContextHelp title="Search modes" what="Keyword search finds indexed text and filenames. AI semantic search compares meaning using available summaries and configured AI services." why="Use the mode that fits the information you remember." how="Choose a mode, enter a query and press Search. Filter results if needed." example="Keyword: config.toml · Semantic: the notes about planning the launch" tutorial="search-modes" onOpenTutorial={(id) => window.dispatchEvent(new CustomEvent('searchify:open-tutorial', { detail: { id } }))} /></header>

    <section className="discover-panel">
      <form className="discover-search" data-tour="search-input" onSubmit={(event) => void search(event)}>
        <Search size={23} aria-hidden="true" />
        <input id="explore-query" value={query} onChange={(event) => setQuery(event.target.value)} onFocus={() => history.length > 0 && setShowHistory(true)} onKeyDown={(event) => { if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') void search() }} placeholder="What are you looking for?" aria-label="Search indexed files" />
        <kbd className="search-key-hint">Ctrl / ⌘ ↵</kbd>
        <button type="submit" disabled={loading} aria-label="Search files">{loading ? <LoaderCircle className="spin" size={20} /> : <Search size={20} />}<span>Search</span></button>
      </form>
      <div className="mode-options" data-tour="search-modes" aria-label="Search mode">
        <button type="button" className={`mode-option ${mode === 'lexical' ? 'selected' : ''}`} onClick={() => { setMode('lexical'); if (searched) { setSearched(false); setResults([]); setTotal(0) } }} aria-pressed={mode === 'lexical'}>
          <span className="mode-option-icon keyword"><FileSearch size={19} /></span><span className="mode-option-copy"><b>Keyword search</b><small>Find files by filename and folder path.</small></span>{mode === 'lexical' && <Check size={16} className="mode-option-check" />}
        </button>
        <button type="button" className={`mode-option ${mode === 'semantic' ? 'selected' : ''}`} onClick={() => { setMode('semantic'); if (searched) { setSearched(false); setResults([]); setTotal(0) } }} aria-pressed={mode === 'semantic'}>
          <span className="mode-option-icon semantic"><Sparkles size={19} /></span><span className="mode-option-copy"><b>AI semantic search</b><small>Find files based on their meaning and context.</small></span>{mode === 'semantic' && <Check size={16} className="mode-option-check" />}
        </button>
      </div>
      {showHistory && history.length > 0 && <div className="history-popover"><div className="history-pop-head"><b>Recent searches</b><button type="button" onClick={() => { setHistory([]); clearHistoryStorage() }}>Clear history</button></div>{history.slice(0, 5).map((item) => <button type="button" key={`${item.at}${item.query}`} className="history-pop-item" onClick={() => replay(item)}><Clock3 size={15} /><span>{item.query}</span><small>{item.mode === 'semantic' ? 'AI semantic' : 'Keyword'} · {shortTime(item.at)}</small></button>)}</div>}
    </section>

    {!searched && <section className="suggestions-row"><span className="suggestions-title">Try searching for</span>{suggestions.map((suggestion, index) => <button type="button" key={suggestion} onClick={() => { setQuery(suggestion); document.getElementById('explore-query')?.focus() }}><span className={`suggestion-mark m${index}`}>{index === 0 ? <Code2 size={15} /> : index === 1 ? <FileText size={15} /> : index === 2 ? <Sparkles size={15} /> : <Database size={15} />}</span>{suggestion}</button>)}</section>}

    <section className="results-section" data-tour="search-results">
      <div className="results-toolbar">
        <div className="results-toolbar-title"><h2>{loading ? 'Searching…' : searched ? `${total} ${total === 1 ? 'file' : 'files'} found` : 'Your files'}</h2>{searched && !loading && <span>Searching registered folders</span>}</div>
        <div className="filter-toolbar">
          <label className="toolbar-select"><span>Folder</span><select aria-label="Filter by directory" value={directory} onChange={(event) => setDirectory(event.target.value)}><option value="">All folders</option>{directories.map((item) => <option key={item.id} value={item.id}>{item.path}</option>)}</select><ChevronRight size={14} /></label>
          <label className="toolbar-select"><span>File type</span><select aria-label="Filter by file type" value={extension} onChange={(event) => setExtension(event.target.value)}><option value="">All types</option>{['.py','.md','.txt','.pdf','.js','.ts','.tsx','.json','.yaml','.csv','.html','.css','.docx'].map((ext) => <option key={ext} value={ext}>{ext}</option>)}</select><ChevronRight size={14} /></label>
          <label className="toolbar-select"><span>Modified</span><select aria-label="Filter by modified date" value={dateRange} onChange={(event) => setDateRange(event.target.value)}><option value="">Any time</option><option value="7">Past week</option><option value="30">Past month</option><option value="90">Past 3 months</option><option value="365">Past year</option></select><ChevronRight size={14} /></label>
          <label className="toolbar-select sort-select"><span>Sort by</span><select aria-label="Sort results" value={sort} onChange={(event) => setSort(event.target.value as typeof sort)}><option value="relevance">{mode === 'semantic' ? 'Best match' : 'Name A–Z'}</option><option value="modified">Recently modified</option>{mode === 'semantic' && <option value="name">Name A–Z</option>}</select><ChevronRight size={14} /></label>
          <div className="more-filter-wrap"><button type="button" className={`more-filter-button ${moreFilters ? 'open' : ''}`} onClick={() => setMoreFilters((shown) => !shown)} aria-expanded={moreFilters}><Filter size={15} /> More filters</button>
            {moreFilters && <div className="more-filter-popover"><div className="more-filter-head"><b>More filters</b><button type="button" onClick={() => setMoreFilters(false)} aria-label="Close more filters"><X size={15} /></button></div><label htmlFor="filter-size">Maximum file size</label><select id="filter-size" value={maxSize} onChange={(event) => setMaxSize(event.target.value)}><option value="">Any size</option><option value="102400">100 KB</option><option value="1048576">1 MB</option><option value="2097152">2 MB</option></select><p>Only files at or below this size.</p><div className="more-filter-actions"><button type="button" onClick={resetFilters}><RotateCcw size={13} /> Reset filters</button><button type="button" onClick={() => { setMoreFilters(false); if (searched) void search() }}>Apply</button></div></div>}
          </div>
          {searched && <button className="apply-toolbar" onClick={() => void search()} type="button"><Check size={14} /> Apply</button>}
        </div>
      </div>

      {activeFilters.length > 0 && <div className="active-filter-row"><span>Filters</span>{activeFilters.map((item) => <button type="button" key={item.key} className="active-filter-chip" onClick={() => removeFilter(item.key)}>{item.label}<X size={13} /></button>)}<button type="button" className="reset-filter-link" onClick={resetFilters}>Reset filters</button></div>}
      {searched && !loading && !error && <div className="result-summary-line"><span>{mode === 'semantic' ? 'AI semantic search' : 'Keyword search'}</span><span className="summary-divider">·</span><span>Sorted by {sort === 'relevance' && mode === 'semantic' ? 'best match' : sort === 'modified' ? 'recently modified' : 'name'}</span></div>}

      {error && <div className="search-error"><span className="error-glyph">!</span><div><b>{error.includes('422') || error.includes('words') || error.includes('query') ? 'Check your search' : 'Search is unavailable'}</b><small>{error}{error.includes('temporarily') || error.includes('Failed to fetch') ? ' Make sure Searchify is running, then retry.' : ''}</small></div><button onClick={() => void search()} type="button">Retry</button></div>}
      {loading && <div className="result-list" aria-label="Searching"><div className="result-skeleton" /><div className="result-skeleton" /><div className="result-skeleton" /></div>}
      {!loading && !error && searched && total === 0 && <div className="result-empty"><div className="empty-orbit"><FileSearch size={25} /></div><h3>No matching files found.</h3><p>Try different keywords, change the search mode, or remove some filters.</p></div>}
      {!searched && <div className="result-empty initial"><div className="empty-orbit"><Search size={23} /></div><h3>Your search results will appear here.</h3><p>Search registered folders using file names and indexed metadata, or try AI semantic search for saved summaries.</p></div>}
      {!loading && !error && results.length > 0 && <div className="result-list"><AnimatePresence initial={false}>{results.map((result, index) => { const Icon = iconFor(result.extension); return <motion.article layout key={result.path} className={`result-card ${selected?.path === result.path ? 'selected' : ''}`} initial={reduced ? false : { opacity: 0, y: 7 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={{ duration: .18, delay: Math.min(index * .02, .15) }} onClick={() => { setSelected(result); setOpenError('') }} tabIndex={0} role="button" onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); setSelected(result) } }}><div className={`file-type ${result.extension === '.py' || result.extension === '.ts' ? 'code' : 'doc'}`}><Icon size={23} /><span>{result.extension || 'FILE'}</span></div><div className="result-info"><div className="result-title-line"><h3>{result.name}</h3>{mode === 'semantic' && result.relevance !== null && <span className="relevance-chip" title="Similarity ranking score"><Sparkles size={13} />Score {result.relevance.toFixed(3)}</span>}<ChevronRight size={17} className="result-chevron" /></div><div className="result-path"><Folder size={15} /><span>{result.path}</span></div>{result.summary && <p className="result-summary">{result.summary}</p>}<div className="result-metadata"><span><HardDrive size={14} />{formatSize(result.size)}</span><span><CalendarClock size={14} />{dateLabel(result.modified_at)}</span><span className="root-label">{result.directory}</span></div></div></motion.article> })}</AnimatePresence>
        {total > pageSize && <div className="pagination"><span>Showing {offset + 1}–{Math.min(offset + results.length, total)} of {total} files</span><div><button disabled={offset === 0 || loading} onClick={() => void search(undefined, Math.max(0, offset - pageSize))} aria-label="Previous results"><ChevronLeft size={17} /></button><button disabled={offset + pageSize >= total || loading} onClick={() => void search(undefined, offset + pageSize)} aria-label="Next results"><ChevronRight size={17} /></button></div></div>}</div>}
    </section>

    <div className="history-strip"><div className="history-strip-title"><History size={16} /><span>Recent searches</span></div>{history.length === 0 ? <span className="history-none">Searches are saved only in this browser.</span> : <div className="history-items">{history.slice(0, 4).map((item) => <button type="button" key={`${item.at}-${item.query}`} onClick={() => replay(item)}><span className="history-mode">{item.mode === 'semantic' ? 'AI' : 'KEYWORD'}</span>{item.query}<small>{shortTime(item.at)}</small><ChevronRight size={13} /></button>)}</div>}{history.length > 0 && <button className="clear-history" onClick={() => { setHistory([]); clearHistoryStorage() }} type="button">Clear</button>}</div>

    <AnimatePresence>{selected && <><motion.button className="preview-backdrop" aria-label="Close file preview" onClick={() => setSelected(null)} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} /><motion.aside className="preview-panel" initial={{ x: 40, opacity: 0 }} animate={{ x: 0, opacity: 1 }} exit={{ x: 30, opacity: 0 }} transition={{ duration: .2 }}><div className="preview-header"><span>File details</span><button onClick={() => setSelected(null)} aria-label="Close preview"><X size={18} /></button></div><div className="preview-file-icon">{(() => { const Icon = iconFor(selected.extension); return <Icon size={26} /> })()}</div><h2>{selected.name}</h2><p className="preview-path">{selected.path}</p><button className="open-original" onClick={() => void openOriginal()} disabled={opening}>{opening ? <LoaderCircle className="spin" size={16} /> : <ArrowUpRight size={17} />}{opening ? 'Opening…' : 'Open file'}</button>{openError && <p className="open-error">{openError}</p>}<div className="preview-section"><span>Summary</span>{selected.summary ? <p>{selected.summary}</p> : <p className="preview-muted">No AI summary is available for this file.</p>}</div><div className="preview-section"><span>File information</span><dl><dt>Location</dt><dd>{selected.directory}</dd><dt>File type</dt><dd>{selected.extension || 'Unknown'}</dd><dt>File size</dt><dd>{formatSize(selected.size)}</dd><dt>Last modified</dt><dd>{dateLabel(selected.modified_at)}</dd>{selected.relevance !== null && <><dt>Search score</dt><dd>{selected.relevance.toFixed(4)} <small>similarity ranking score</small></dd></>}</dl></div></motion.aside></>}</AnimatePresence>
  </motion.div>
}
