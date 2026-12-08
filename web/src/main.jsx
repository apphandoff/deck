import React, { useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Layers2, Radio, Plus } from 'lucide-react'
import { api, isActive, sessionPath } from './api'
import { Composer, SessionCard, Space, FrameInspector } from './studio'
import { Channels, Health } from './overlays'
import './index.css'

const currentRoute = () => {
  const [page, id] = location.hash.slice(1).split('/')
  return { page: page === 'space' ? 'space' : 'flow', id: id || null }
}

function TopBar({ page, active, health, onHealth, onChannels, navigate }) {
  return <header className="topbar">
    <button className="wordmark" aria-label="Deck home" onClick={() => navigate('flow')}>
      <span className="brand-icon"><Layers2 size={16}/></span><span>deck</span>
    </button>
    <nav className="segments nav-pill" aria-label="Workspace">
      <span className={'nav-slider ' + (page === 'space' ? 'shift' : '')}/>
      <button type="button" aria-current={page === 'flow' ? 'page' : undefined} onClick={() => navigate('flow')}>
        flow {active && <span className="live-dot" aria-label="Sessions running"/>}
      </button>
      <button type="button" aria-current={page === 'space' ? 'page' : undefined} onClick={() => navigate('space')}>space</button>
    </nav>
    <div className="flex items-center gap-2 justify-self-end">
      <button className="pill utility" type="button" onClick={onChannels}><Radio size={16}/><span>Channels</span></button>
      <Health health={health} refresh={onHealth}/>
    </div>
  </header>
}

function SessionFeed({ id, hydrate, preview }) {
  useEffect(() => {
    let stream, timer, alive = true
    const update = () => {
      clearTimeout(timer)
      timer = setTimeout(() => hydrate(id).catch(() => {}), 120)
    }
    const connect = async () => {
      let row
      try { row = await hydrate(id) } catch { return }
      if (!alive || !isActive(row.status)) return
      stream = new EventSource('/api' + sessionPath(id) + '/events?after=' + (row.event_cursor || 0))
      for (const name of ['step', 'plan_ready', 'frame_ready', 'compiled', 'error', 'cancelled', 'rerolling', 'qa_reroll']) {
        stream.addEventListener(name, event => {
          if (!event.data) return
          if (name === 'frame_ready') preview(id, { index: JSON.parse(event.data).index, url: null })
          update()
        })
      }
      stream.addEventListener('frame_preview', event => preview(id, JSON.parse(event.data)))
      stream.onopen = update
    }
    connect()
    return () => { alive = false; clearTimeout(timer); stream?.close() }
  }, [id, hydrate, preview])
  return null
}

function App() {
  const [route, setRoute] = useState(currentRoute)
  const [genres, setGenres] = useState([])
  const [rows, setRows] = useState([])
  const [health, setHealth] = useState(null)
  const [error, setError] = useState('')
  const [details, setDetails] = useState({})
  const [previews, setPreviews] = useState({})
  const [inspector, setInspector] = useState(null)
  const [channels, setChannels] = useState(false)
  const refresh = useCallback(async () => setRows((await api('/sessions')).sessions), [])
  const refreshHealth = useCallback(async () => setHealth(await api('/health')), [])
  const remember = useCallback(row => {
    setRows(previous => [row, ...previous.filter(item => item.id !== row.id)].sort((a, b) => b.created_at - a.created_at))
    if (row.frames) setDetails(previous => ({ ...previous, [row.id]: row }))
  }, [])
  const hydrate = useCallback(async id => {
    const row = await api(sessionPath(id))
    remember(row)
    return row
  }, [remember])
  const preview = useCallback((id, frame) => setPreviews(items => ({
    ...items, [id]: { ...items[id], [frame.index]: frame.url },
  })), [])

  useEffect(() => {
    const read = () => setRoute(currentRoute())
    addEventListener('hashchange', read)
    return () => removeEventListener('hashchange', read)
  }, [])
  useEffect(() => {
    Promise.all([api('/genres').then(({ genres }) => setGenres(genres)), refresh(), refreshHealth()])
      .catch(problem => setError(problem.message))
  }, [refresh, refreshHealth])
  useEffect(() => {
    if (route.id) hydrate(route.id).catch(problem => setError(problem.message))
  }, [route.id, hydrate])

  function navigate(page, id = null) {
    const hash = '#' + page + (id ? '/' + id : '')
    if (location.hash !== hash) history.pushState(null, '', hash)
    setRoute({ page, id })
    setError('')
    window.scrollTo({ top: 0, behavior: 'instant' })
  }

  const active = rows.filter(row => isActive(row.status))
  const selected = route.id && details[route.id]
  const studioRows = rows.filter(row => row.id !== route.id &&
    (isActive(row.status) || ['failed', 'cancelled'].includes(row.status)))
  const openFrame = (session, index) => setInspector({ id: session.id, index })
  const inspected = inspector && details[inspector.id]

  return <>
    <TopBar page={route.page} active={active.length > 0} health={health} onHealth={refreshHealth}
      onChannels={() => setChannels(true)} navigate={navigate}/>
    <main id="workspace">
      {error && <p className="notice max-w-[780px] mx-auto" role="alert">{error}</p>}
      {route.page === 'flow' && <section className="flow">
        {!selected && <Composer genres={genres} defaults={health} onCreate={row => { remember(row); navigate('flow', row.id) }}/>}
        {selected && <>
          <h1 className="sr-only">Flow</h1>
          <SessionCard key={selected.id} session={selected} livePreviews={previews[selected.id]}
            hydrate={hydrate} inspect={openFrame} move={id => navigate('space', id)}/>
          <button type="button" className="pill mx-auto mt-5" onClick={() => navigate('flow')}><Plus size={15}/>New video</button>
        </>}
        {studioRows.map(row => <SessionCard key={row.id} session={details[row.id] || row}
          livePreviews={previews[row.id]} hydrate={hydrate} inspect={openFrame} move={id => navigate('space', id)}/>)}
      </section>}
      {route.page === 'space' && <Space genres={genres} sessions={rows.filter(row => row.video_url || !isActive(row.status))}
        session={selected} open={id => navigate('space', id)} close={() => navigate('space')}
        inspect={openFrame} hydrate={hydrate} livePreviews={selected && previews[selected.id]}
        remove={id => { setRows(old => old.filter(row => row.id !== id)); navigate('space') }}/>}
    </main>
    {active.map(row => <SessionFeed key={row.id} id={row.id} hydrate={hydrate} preview={preview}/>)}
    <Channels open={channels} close={() => setChannels(false)} genres={genres} version={rows}
      onBatch={refresh} openSession={id => { setChannels(false); navigate('flow', id) }}/>
    {inspected && <FrameInspector key={inspector.id + '/' + inspector.index}
      session={inspected} index={inspector.index} preview={previews[inspector.id]?.[inspector.index]}
      close={() => setInspector(null)} hydrate={hydrate}/>}
  </>
}

createRoot(document.getElementById('root')).render(<App/>)
