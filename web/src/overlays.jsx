import React, { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { ArrowRight, CircleAlert, Folder, LoaderCircle, Plus, X } from 'lucide-react'
import { api, efforts, post, titleCase } from './api'

export function Modal({ open, close, title, children, className = '' }) {
  const id = useId()
  const dialog = useRef(null)
  useLayoutEffect(() => {
    const element = dialog.current
    if (open && !element.open) element.showModal()
    if (!open && element.open) element.close()
  }, [open])
  return <dialog ref={dialog} aria-labelledby={id} closedby="any" className={'modal ' + className}
    onClose={close} onClick={event => {
      if ('closedBy' in event.currentTarget || event.target !== event.currentTarget) return
      const rect = event.currentTarget.getBoundingClientRect()
      if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) {
        event.currentTarget.close()
      }
    }}>
    <header className="overlay-heading">
      <h2 id={id}>{title}</h2>
      <form method="dialog"><button className="icon-button" aria-label="Close"><X size={19}/></button></form>
    </header>
    {children}
  </dialog>
}

export function Health({ health, refresh }) {
  const id = useId()
  const state = health?.status === 'ready' ? 'ready' : health ? 'setup' : 'unknown'
  const [login, setLogin] = useState(null)
  const [error, setError] = useState('')
  const [confirmLogout, setConfirmLogout] = useState(false)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!['pending', 'starting'].includes(login?.status)) return
    const tick = setInterval(async () => {
      try {
        const result = await api('/auth/status')
        setLogin(result.login)
        if (result.login?.status === 'completed') refresh().catch(() => {})
      } catch (problem) { setLogin(null); setError(problem.message) }
    }, 1800)
    return () => clearInterval(tick)
  }, [login?.status, refresh])

  async function act(action) {
    setBusy(true)
    setError('')
    try {
      const result = await post('/auth/' + action)
      setLogin(action === 'login' ? result : null)
      setConfirmLogout(false)
      await refresh()
    } catch (problem) { setError(problem.message) }
    finally { setBusy(false) }
  }

  async function open() {
    try {
      await refresh()
      const result = await api('/auth/status')
      setLogin(result.login)
    } catch (problem) { setError(problem.message) }
  }

  return <>
    <button className="icon-button health" type="button" popovertarget={id}
      aria-label="Provider status" title="Provider status" onClick={open}><span className="health-dot" data-status={state}/></button>
    <section id={id} popover="auto" className="health-pop" aria-label="Provider status">
      <h2 className="section-title mb-3">Provider status</h2>
      <dl className="health-list">
        <dt>ChatGPT</dt><dd>{health?.codex?.authenticated ? 'Connected' : health?.codex?.status === 'refresh_needed' ? 'Refresh needed' : 'Sign-in needed'}</dd>
        <dt>Groq</dt><dd>{health?.groq_key_count || 0} keys configured</dd>
        <dt>FFmpeg</dt><dd>{health?.ffmpeg ? 'Ready' : 'Unavailable'}</dd>
        <dt>Parallel work</dt><dd>{health?.max_concurrent_sessions || 2} sessions · {health?.image_workers || 4} image workers</dd>
      </dl>
      {login?.status === 'pending' && <div className="mt-4 text-sm">
        <a href={login.url} rel="noreferrer" target="_blank" className="pill primary">Open ChatGPT sign-in <ArrowRight size={15}/></a>
        {login.code && <p className="mt-2">Device code <code className="font-bold select-all">{login.code}</code></p>}
      </div>}
      {login?.status === 'starting' && <p className="text-sm mt-3" role="status">Preparing sign-in…</p>}
      {(login?.message || error) && <p className="notice mt-3" role="alert">{login?.message || error}</p>}
      {confirmLogout ? <div className="mt-4">
        <p className="text-sm text-quiet mb-2">This signs out the shared Codex credential.</p>
        <div className="flex gap-2"><button className="pill" onClick={() => setConfirmLogout(false)}>Keep connected</button>
          <button className="pill danger" disabled={busy} onClick={() => act('logout')}>Sign out</button></div>
      </div> : health?.codex?.authenticated ?
        <button className="pill mt-4" onClick={() => setConfirmLogout(true)}>Sign out</button> :
        !['pending', 'starting'].includes(login?.status) &&
          <button className="pill mt-4" disabled={busy} onClick={() => act('login')}>Sign in with ChatGPT</button>}
    </section>
  </>
}

export function Channels({ open, close, genres, version, onBatch, openSession }) {
  const [channels, setChannels] = useState([])
  const [jobs, setJobs] = useState([])
  const [adding, setAdding] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [report, setReport] = useState('')
  const versionKey = version.filter(row => row.channel_slug).map(row => row.id + ':' + row.status).join(',')

  async function load() {
    const [profiles, queue] = await Promise.all([api('/youtube/channels'), api('/youtube/jobs?today=true')])
    setChannels(profiles.channels)
    setJobs(queue.jobs)
    if (profiles.errors.length) setError(profiles.errors.map(row => row.channel + ' · ' + row.message).join('\n'))
  }
  useEffect(() => {
    if (open) load().catch(problem => setError(problem.message))
  }, [open, versionKey])

  async function act(action, payload) {
    setBusy(true)
    setError('')
    setReport('')
    try {
      const response = await post('/youtube/' + action, payload)
      if (action === 'run') {
        setReport(response.queued.length + ' queued · ' + response.existing.length + ' already in the queue')
        if (response.errors.length) setError(response.errors.map(item => (
          (item.filename || item.channel) + ' · ' + item.message)).join('\n'))
        await onBatch()
      } else setAdding(false)
      await load()
    } catch (problem) { setError(problem.message) }
    finally { setBusy(false) }
  }

  return <Modal open={open} close={close} title="Channels" className="drawer">
    <p className="text-sm text-quiet mb-5">Turn dated MP3 drops in your local channel folders into finished videos.</p>
    <div className="space-y-2">
      {channels.map(channel => <div className="channel-row" key={channel.slug} title={channel.folder}>
        <Folder size={19}/><div className="min-w-0"><strong className="block truncate">{channel.name}</strong>
          <span className="text-xs text-quiet">{genres.find(genre => genre.id === channel.genre_id)?.name || channel.genre_id}
            {' · '}{channel.language === 'hi' ? 'Hindi' : 'English'}{' · '}{titleCase(channel.reasoning_effort)}</span>
          <code className="block truncate text-xs text-quiet mt-0.5">youtube/{channel.slug}/</code>
        </div>
      </div>)}
      {!channels.length && <div className="channel-row"><Folder size={19}/><span className="text-sm text-quiet">No local channels yet</span></div>}
    </div>
    {adding ? <form className="channel-form" onSubmit={event => {
      event.preventDefault()
      act('channels', Object.fromEntries(new FormData(event.currentTarget)))
    }}>
      <label>Name<input name="name" required placeholder="Channel name"/></label>
      <label>Folder name<input name="slug" pattern="[a-z0-9]+(-[a-z0-9]+)*" maxLength="60" required placeholder="my-channel"/></label>
      <label>Visual style<select name="genre_id" required>{genres.map(g => <option key={g.id} value={g.id}>{g.name}</option>)}</select></label>
      <div className="grid grid-cols-2 gap-3">
        <label>Language<select name="language"><option value="en">English</option><option value="hi">Hindi</option></select></label>
        <label>Reasoning<select name="reasoning_effort" defaultValue="low">{efforts.map(e => <option key={e} value={e}>{titleCase(e)}</option>)}</select></label>
      </div>
      <div className="flex gap-2"><button className="pill primary" disabled={busy || !genres.length}>Save channel</button>
        <button type="button" className="pill" onClick={() => setAdding(false)}>Cancel</button></div>
    </form> : <button className="pill mt-3" onClick={() => setAdding(true)}><Plus size={16}/>Add Channel</button>}
    <button className="pill primary mt-6 w-full" disabled={busy || !channels.length} onClick={() => act('run')}>
      {busy && <LoaderCircle size={16} className="spin"/>}Run Today’s Batch
    </button>
    <p className="text-xs text-quiet mt-2">File format <code>DD-MM-YY_1.mp3</code></p>
    {report && <p className="text-sm mt-3" role="status">{report}</p>}
    {error && <p className="notice mt-3" role="alert"><CircleAlert size={15}/>{error}</p>}
    <h3 className="section-title mt-8 mb-3">Today’s queue</h3>
    {!jobs.length && <p className="text-sm text-quiet">No videos queued today.</p>}
    {jobs.map(job => <button className="channel-row job" key={job.session_id} onClick={() => openSession(job.session_id)}>
      <span className="min-w-0 grow text-left"><strong className="block truncate">{job.name}</strong>
        <span className="text-xs text-quiet">{job.slug} · {job.delivered ? 'Delivered' : titleCase(job.status)}</span>
        {job.error && <span className="block text-xs text-red-700">{job.error}</span>}
      </span><ArrowRight size={16}/>
    </button>)}
  </Modal>
}
