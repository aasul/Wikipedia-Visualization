import { useState, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { Background, Controls, MarkerType, Position, ReactFlow, type Edge, type Node } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import './styles.css'

const SEARCH_STATUSES = ['found', 'no_path', 'invalid_article', 'timeout', 'exploration_limit', 'upstream_error'] as const

type SearchResult = {
  status: typeof SEARCH_STATUSES[number]
  message: string | null
  path: string[] | null
  transitions: number | null
  explored_articles: number
  duration_ms: number
  graph: { nodes: string[]; edges: [string, string][]; edges_truncated?: boolean }
}

const MAX_GRAPH_PATH_NODES = 80
const MAX_EXPLORATION_NODES = 80
const MAX_EXPLORATION_EDGES = 180

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isTitleList(value: unknown): value is string[] {
  return Array.isArray(value) && value.every(title => typeof title === 'string' && title.length > 0)
}

function isSearchResult(value: unknown): value is SearchResult {
  if (!isRecord(value) || !SEARCH_STATUSES.some(status => status === value.status)) return false
  const { status, message, path, transitions, explored_articles, duration_ms, graph } = value
  if (status === 'found') {
    if (!isTitleList(path) || path.length === 0 || transitions !== path.length - 1) return false
  } else if (path !== null || transitions !== null || typeof message !== 'string') {
    return false
  }
  return (message === null || typeof message === 'string')
    && typeof explored_articles === 'number' && Number.isSafeInteger(explored_articles) && explored_articles >= 0
    && typeof duration_ms === 'number' && Number.isFinite(duration_ms) && duration_ms >= 0
    && isRecord(graph) && isTitleList(graph.nodes)
    && Array.isArray(graph.edges) && graph.edges.every(edge => isTitleList(edge) && edge.length === 2)
    && (graph.edges_truncated === undefined || typeof graph.edges_truncated === 'boolean')
}

function articleUrl(title: string) {
  return 'https://en.wikipedia.org/wiki/' + encodeURIComponent(title.replaceAll(' ', '_'))
}

function pathFootnote(path: string[]) {
  if (path.length === 1) return 'No travel was authorized.'

  const start = path[0]
  const target = path.at(-1)
  if (start === 'Chicken' && target === 'Egg') {
    return 'Order of appearance does not establish precedence.'
  }
  if (start === 'Bureaucracy' && target === 'Efficiency') {
    return 'Efficiency was reached through the usual channels.'
  }
}

function ArticleGraph({ result }: { result: SearchResult }) {
  const path = result.path ?? []
  const pathNodes = new Set(path)
  const neighboringTitles = new Set<string>()
  for (const [from, to] of result.graph.edges) {
    if (pathNodes.has(from) && !pathNodes.has(to)) neighboringTitles.add(to)
    if (pathNodes.has(to) && !pathNodes.has(from)) neighboringTitles.add(from)
  }
  const exploration = [...new Set([...neighboringTitles, ...result.graph.nodes])]
    .filter(title => !pathNodes.has(title))
    .slice(0, MAX_EXPLORATION_NODES)
  const nodes: Node[] = [...path, ...exploration].map((title, index) => {
    const onPath = index < path.length
    const gridIndex = index - path.length
    return {
      id: title,
      className: onPath ? 'article on-path' : 'article',
      data: { label: <a href={articleUrl(title)} target="_blank" rel="noreferrer">{title}</a> },
      sourcePosition: Position.Right,
      targetPosition: Position.Left,
      position: {
        x: (onPath ? index : gridIndex % 5) * 236,
        y: onPath ? 0 : Math.floor(gridIndex / 5) * 84 + (path.length ? 122 : 0),
      },
    }
  })

  const visible = new Set(nodes.map(node => node.id))
  const pathEdges = new Map(path.slice(0, -1).map((title, index) => [title, path[index + 1]]))
  const edges: Edge[] = []
  let shownExplorationEdges = 0
  for (const [from, to] of result.graph.edges) {
    if (!visible.has(from) || !visible.has(to)) continue
    const onPath = pathEdges.get(from) === to
    if (!onPath && shownExplorationEdges >= MAX_EXPLORATION_EDGES) continue
    if (!onPath) shownExplorationEdges++
    const color = onPath ? '#64dc99' : '#626d79'
    edges.push({
      id: JSON.stringify([from, to]),
      source: from,
      target: to,
      markerEnd: { type: MarkerType.ArrowClosed, color },
      style: { stroke: color, strokeWidth: onPath ? 2.5 : 1 },
      zIndex: onPath ? 1 : 0,
    })
  }

  return (
    <>
      <p className="graph-note">Showing {nodes.length} of {result.graph.nodes.length} discovered titles.
        {(result.graph.edges_truncated || result.graph.edges.length > edges.length) && ' Some explored links are hidden.'}
      </p>
      <div className="graph" aria-label="Directed Wikipedia hyperlink graph">
        <ReactFlow
          nodes={nodes}
          edges={edges}
          colorMode="dark"
          nodesDraggable={false}
          nodesConnectable={false}
          elementsSelectable={false}
          minZoom={0.12}
          fitView
          fitViewOptions={{ nodes: nodes.slice(0, path.length || 10), maxZoom: 1, padding: 0.22 }}
        >
          <Background gap={20} />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>
    </>
  )
}

function App() {
  const [start, setStart] = useState('Bread')
  const [target, setTarget] = useState('Barack Obama')
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState<SearchResult | null>(null)
  const [error, setError] = useState('')

  async function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (loading || !start.trim() || !target.trim()) return
    setLoading(true)
    setResult(null)
    setError('')
    try {
      const query = new URLSearchParams({ start: start.trim(), target: target.trim() })
      const response = await fetch('/path?' + query)
      const data: unknown = await response.json().catch(() => null)
      if (isSearchResult(data) && (response.ok
        || (response.status === 404 && data.status === 'invalid_article')
        || (response.status === 502 && data.status === 'upstream_error'))) {
        setResult(data)
      } else {
        setError(response.ok ? 'The search server returned an unexpected response.'
          : `The search server returned HTTP ${response.status}.`)
      }
    } catch {
      setError('Could not reach the search server. Check that both local services are running.')
    } finally {
      setLoading(false)
    }
  }

  const footnote = result?.path ? pathFootnote(result.path) : undefined

  return (
    <main>
      <h1>Wikipedia shortest path</h1>
      <form onSubmit={search}>
        <label>Starting article
          <input value={start} onChange={event => setStart(event.target.value)} required maxLength={255} disabled={loading} />
        </label>
        <label>Destination article
          <input value={target} onChange={event => setTarget(event.target.value)} required maxLength={255} disabled={loading} />
        </label>
        <button type="submit" disabled={loading || !start.trim() || !target.trim()}>Find Path</button>
      </form>
      {loading && <p className="status loading" role="status">Searching Wikipedia…</p>}
      {error && <p className="status error" role="alert">{error}</p>}
      {result && (
        <>
          <div className="summary" aria-live="polite">
            {result.status === 'found'
              ? <p className="found">Shortest path found</p>
              : <p className={result.status === 'no_path' ? 'status' : 'status error'}>{
                result.status === 'timeout' || result.status === 'exploration_limit' || result.status === 'upstream_error'
                  ? 'Incomplete search. ' + result.message
                  : result.message
              }</p>}
            <dl className="stats">
              <div><dt>Transitions</dt><dd>{result.transitions ?? '—'}</dd></div>
              <div><dt>Explored titles</dt><dd>{result.explored_articles.toLocaleString()}</dd></div>
              <div><dt>Search duration</dt><dd>{(result.duration_ms / 1000).toFixed(3)} s</dd></div>
            </dl>
            {result.path && <ol className="path" aria-label="Shortest path">
              {result.path.map(title => <li key={title}><a href={articleUrl(title)} target="_blank" rel="noreferrer">{title}</a></li>)}
            </ol>}
            {footnote && <p className="graph-note">{footnote}</p>}
          </div>
          {(result.path?.length ?? 0) > MAX_GRAPH_PATH_NODES
            ? <p className="graph-note">This path is too long to draw. All articles are listed above.</p>
            : result.graph.nodes.length > 0 && <ArticleGraph result={result} />}
        </>
      )}
    </main>
  )
}

createRoot(document.getElementById('root')!).render(<App />)
