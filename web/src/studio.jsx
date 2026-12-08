import React, { useEffect, useRef, useState } from 'react'
import {
  ArrowDownToLine, ArrowLeft, ArrowRight, AudioLines, Check, ChevronDown, CirclePlay,
  Film, Images, Layers2, LoaderCircle, Plus, RotateCw, Search, Trash2, Upload, X,
} from 'lucide-react'
import { api, date, download, efforts, isActive, post, sessionPath, time, titleCase, transitions } from './api'
import { Modal } from './overlays'

function GenrePicker({ genres, chosen, choose }) {
  return <fieldset className="genre-picker">
    <legend>Visual style</legend>
    <div className="flex flex-wrap justify-center gap-2">
      {genres.map(genre => <label key={genre.id} title={genre.description} className="genre-pill">
        <input type="radio" name="genre_id" value={genre.id} checked={chosen === genre.id}
          onChange={() => choose(genre.id)} className="sr-only"/>
        <span className="genre-icon" style={{ '--genre-color': genre.accent_color }}><Layers2 size={17}/></span>
        <span>{genre.name}</span>
        <span className="genre-mark">{chosen === genre.id ? <Check size={12}/> : <Plus size={12}/>}</span>
      </label>)}
    </div>
    {!genres.length && <p className="mt-2 text-sm text-sky-950">No visual styles loaded.</p>}
  </fieldset>
}

export function Composer({ genres, defaults, onCreate }) {
  const [audio, setAudio] = useState(null)
  const [duration, setDuration] = useState(null)
  const [genre, setGenre] = useState('')
  const [drag, setDrag] = useState(false)
  const [qa, setQa] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const input = useRef(null)

  useEffect(() => {
    setDuration(null)
    if (!audio) return
    const player = document.createElement('audio')
    const url = URL.createObjectURL(audio)
    const loaded = () => { if (Number.isFinite(player.duration)) setDuration(player.duration) }
    player.addEventListener('loadedmetadata', loaded)
    player.preload = 'metadata'
    player.src = url
    return () => { player.removeEventListener('loadedmetadata', loaded); player.removeAttribute('src'); URL.revokeObjectURL(url) }
  }, [audio])

  function pick(file) {
    if (!file) return
    if (!/\.(mp3|wav|m4a|aac|flac|ogg|opus|webm)$/i.test(file.name)) {
      setError('Choose an audio recording such as MP3, WAV, M4A or FLAC.')
      return
    }
    setAudio(file)
    setError('')
  }

  async function create(event) {
    event.preventDefault()
    if (!audio || !genre || busy) return
    const data = new FormData(event.currentTarget)
    data.set('audio', audio)
    data.set('vision_qa', String(qa ?? defaults?.vision_qa ?? true))
    if (!data.get('image_workers')) data.delete('image_workers')
    setBusy(true)
    setError('')
    try { onCreate(await post('/sessions', data)) }
    catch (problem) { setError(problem.message) }
    finally { setBusy(false) }
  }

  return <section className="sky hero">
    <h1>Turn audio into <em>video.</em></h1>
    <form onSubmit={create} className="composer">
      <input ref={input} className="hidden" type="file" accept="audio/*,.mp3,.wav,.m4a,.flac,.webm" onChange={event => {
        pick(event.target.files[0]); event.target.value = ''
      }}/>
      <div className={'dropzone ' + (drag ? 'drag ' : '') + (audio ? 'has-audio' : '')}
        onDragOver={event => { event.preventDefault(); if (!busy) setDrag(true) }}
        onDragLeave={() => setDrag(false)} onDrop={event => {
          event.preventDefault(); setDrag(false); if (!busy) pick(event.dataTransfer.files[0])
        }}>
        {audio ? <div className="audio-pill">
          <span className="drop-icon"><AudioLines size={22}/></span>
          <button className="min-w-0 grow text-left" type="button" disabled={busy} onClick={() => input.current?.click()} title="Replace recording">
            <strong className="block truncate">{audio.name}</strong>
            <span className="text-xs text-quiet">{duration !== null ? time(duration) : 'Audio recording'}</span>
          </button>
          <button type="button" className="icon-button" disabled={busy} onClick={() => setAudio(null)} aria-label="Remove audio"><X size={18}/></button>
        </div> : <button className="drop-action" type="button" disabled={busy} onClick={() => input.current?.click()}>
          <span className="drop-icon"><Upload size={22}/></span>
          <span className="text-[15px] font-semibold">Drop audio here <span className="font-normal">or</span> browse</span>
          <span className="text-xs text-sky-950/75">MP3, WAV, M4A or FLAC</span>
        </button>}
      </div>
      <GenrePicker genres={genres} chosen={genre} choose={setGenre}/>
      <div className="composer-controls">
        <fieldset className="segments languages">
          <legend className="sr-only">Narration language</legend>
          <label><input className="sr-only" type="radio" name="language" value="en" defaultChecked/>English</label>
          <label><input className="sr-only" type="radio" name="language" value="hi"/>Hindi</label>
        </fieldset>
        <details className="more">
          <summary>More <ChevronDown size={14}/></summary>
          <div className="advanced">
            <label>Reasoning effort<select name="reasoning_effort" defaultValue="low">{efforts.map(value =>
              <option key={value} value={value}>{titleCase(value)}</option>)}</select></label>
            <label>Image workers<input name="image_workers" type="number" min="1" max="8" placeholder={String(defaults?.image_workers || 4)}/></label>
            <label>Transition<select name="transition"><option value="">Genre default</option>
              {transitions.map(value => <option key={value} value={value}>{titleCase(value)}</option>)}</select></label>
            <label className="flex items-center justify-between gap-3 self-end rounded-xl bg-ivory p-3">
              Vision QA<input type="checkbox" name="vision_qa" checked={qa ?? defaults?.vision_qa ?? true} onChange={event => setQa(event.target.checked)}/>
            </label>
            <label className="col-span-full">Creative note<textarea name="custom_note" rows="2" maxLength="2000" placeholder="Optional direction for the visuals"/></label>
          </div>
        </details>
      </div>
      {error && <p className="notice" role="alert">{error}</p>}
      <button className="pill primary create" disabled={!audio || !genre || busy}>
        {busy ? <LoaderCircle className="spin" size={17}/> : null} {busy ? 'Preparing audio…' : 'Create Video'}
        {!busy && <ArrowRight size={16}/>}
      </button>
    </form>
  </section>
}

const steps = [
  ['probe', 'Probe audio', 'Probed audio'], ['transcribe', 'Transcribe narration', 'Transcribed narration'],
  ['plan', 'Plan story & continuity', 'Planned story & continuity'],
  ['references', 'Build reference sheets', 'Built reference sheets'],
  ['images', 'Generate frames', 'Generated frames'], ['qa', 'Vision QA check', 'Vision QA check'],
  ['compile', 'Compile video', 'Compiled video'],
]

function Timeline({ session }) {
  return <ol className="timeline">
    {steps.filter(([id]) => id !== 'references' || session.genre.continuity).map(([id, label, done]) => {
      const step = session.steps?.[id]
      return <li key={id} data-state={step?.state || 'pending'}>
        <span className="step-node"/>
        <div><strong>{step?.state === 'done' ? done : label}</strong>
          {step?.detail && <p>{step.detail}</p>}
          {step?.state === 'skipped' && <p>Turned off for this video</p>}
        </div>
      </li>
    })}
  </ol>
}

function Filmstrip({ session, previews, open, stripRef }) {
  if (!session.frames?.length) return null
  return <div ref={stripRef} className="film-area" tabIndex={-1}>
    <div className="flex items-center justify-between gap-4 mb-3">
      <h3 className="section-title">Frames</h3>
      <span className="text-xs text-quiet">{session.frames.filter(frame => frame.url).length} / {session.frames.length}</span>
    </div>
    <div className="filmstrip" aria-label="Storyboard frames">
      {session.frames.map(frame => {
        const source = session.reroll === frame.index ? (previews?.[frame.index] || frame.url) : (frame.url || previews?.[frame.index])
        return <button className="film-frame" key={frame.index} onClick={() => open(session, frame.index)}
          aria-label={'Inspect frame ' + frame.index + ' at ' + time(frame.start)}>
          {source ? <img key={source} src={source} alt="" loading="lazy" onError={event => {
            if (frame.url && event.currentTarget.src !== new URL(frame.url, location.origin).href) event.currentTarget.src = frame.url
          }}/> : <span className="placeholder" aria-hidden="true"/>}
          <span className="timecode">{time(frame.start)}</span>
        </button>
      })}
    </div>
  </div>
}

export function SessionCard({ session, livePreviews, hydrate, inspect, move, archive = false }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [now, setNow] = useState(Date.now() / 1000)
  const strip = useRef(null)
  const active = isActive(session.status)
  const verified = session.status === 'completed'
  useEffect(() => {
    if (!active) return
    const tick = setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => clearInterval(tick)
  }, [active])
  async function act(action) {
    setBusy(true)
    try { await post(sessionPath(session.id) + '/' + action); await hydrate(session.id); setError('') }
    catch (problem) { setError(problem.message) }
    finally { setBusy(false) }
  }
  return <article className="session-card">
    <header className={'session-header ' + (active ? 'sky' : '')}>
      <span className={'status-icon ' + (verified ? 'text-green-700' : '')}>
        {verified ? <Check size={19}/> : active ? <LoaderCircle size={19} className="spin"/> : <AudioLines size={19}/>}
      </span>
      <div className="min-w-0 grow">
        <h2 className="section-title truncate" title={session.title}>{session.title}</h2>
        <p className="text-xs mt-0.5 text-quiet">
          {titleCase(session.status)}{active ? ' · ' + time(Math.max(0, now - session.created_at)) + ' elapsed' : ' · ' + time(session.duration)}
          {session.frame_count ? ' · ' + (session.frames?.filter(frame => frame.url).length ?? session.frame_count) + ' / ' + session.frame_count + ' frames' : ''}
        </p>
      </div>
      <span className="tag">{session.genre.name}</span>
      {active && <button className="icon-button" disabled={busy} aria-label="Cancel session" onClick={() => act('cancel')}><X size={17}/></button>}
    </header>
    <div className="session-body">
      {session.video_url && <>
        <video className="player" key={session.video_url} src={session.video_url} preload="metadata" controls playsInline aria-label={session.title}/>
        <div className="flex flex-wrap gap-2 mt-4">
          <a className="pill" href={download(session.video_url)}><ArrowDownToLine size={16}/>Download MP4</a>
          {session.frames?.length > 0 && <button type="button" className="pill" onClick={() => {
            strip.current?.scrollIntoView({ block: 'nearest' }); strip.current?.focus({ preventScroll: true })
          }}><Images size={16}/>Inspect Frames</button>}
          {!archive && verified && <button className="pill" onClick={() => move(session.id)}>Move to Space <ArrowRight size={15}/></button>}
        </div>
      </>}
      {(!verified || !session.video_url) && <Timeline session={session}/>}
      {(error || session.error) && <p className="notice mt-4" role="alert">{error || session.error}</p>}
      {(session.qa_issues?.length > 0) && <p className="text-sm text-amber-800 mt-3">Vision QA flagged {session.qa_issues.length} frames for review.</p>}
      {['failed', 'cancelled'].includes(session.status) && <button className="pill mt-4" disabled={busy} onClick={() => act('retry')}><RotateCw size={15}/>Retry</button>}
      <Filmstrip session={session} open={inspect} previews={livePreviews} stripRef={strip}/>
    </div>
  </article>
}

export function FrameInspector({ session, index, preview, close, hydrate }) {
  const frame = session.frames.find(item => item.index === index)
  const [prompt, setPrompt] = useState(frame?.image_prompt || '')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  if (!frame) return null
  const rerolling = session.reroll === index && isActive(session.status)
  const source = rerolling ? (preview || frame.url) : (frame.url || preview)
  async function reroll(event) {
    event.preventDefault()
    setSending(true)
    setError('')
    try {
      await post(sessionPath(session.id) + '/frames/' + index + '/reroll', { image_prompt: prompt.trim() || null })
      await hydrate(session.id)
    } catch (problem) { setError(problem.message) }
    finally { setSending(false) }
  }
  return <Modal open close={close} title={'Frame ' + index} className="inspector">
    <div className="relative aspect-video bg-ivory rounded-2xl overflow-hidden">
      {source && <img className="w-full h-full object-contain" src={source} alt={frame.scene_beat}/>}
      {!source && <span className="placeholder"/>}
    </div>
    <p className="time-label mt-3">{time(frame.start)} – {time(frame.end)}</p>
    {frame.spoken_text && <blockquote className="quote">“{frame.spoken_text}”</blockquote>}
    <form onSubmit={reroll} className="mt-4">
      <label htmlFor="frame-prompt">Visual prompt</label>
      <textarea id="frame-prompt" rows="4" value={prompt} maxLength="6000" onChange={event => setPrompt(event.target.value)} />
      {(error || session.error) && <p className="notice mt-2" role="alert">{error || session.error}</p>}
      <button className="pill primary mt-4" disabled={sending || session.status !== 'completed'}>
        {rerolling ? <LoaderCircle size={16} className="spin"/> : <RotateCw size={16}/>}
        {rerolling ? 'Rerolling…' : 'Reroll Frame'}
      </button>
    </form>
  </Modal>
}

export function Space({ genres, sessions, session, open, close, remove, inspect, hydrate, livePreviews }) {
  const [filter, setFilter] = useState('*')
  const [search, setSearch] = useState('')
  const [confirm, setConfirm] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => { setConfirm(false); setError('') }, [session?.id])

  const visible = sessions.filter(row => {
    const eligible = filter === '*' || (filter === '@youtube' ? row.channel_slug : row.genre.id === filter)
    const words = (row.title + ' ' + row.filename).toLowerCase()
    return eligible && words.includes(search.trim().toLowerCase())
  })

  async function deleteSession() {
    setDeleting(true)
    try { await api(sessionPath(session.id), { method: 'DELETE' }); remove(session.id) }
    catch (problem) { setError(problem.message) }
    finally { setDeleting(false) }
  }

  return <section className="space-page">
    {session ? <div className="detail">
      <h1 className="sr-only">{session.title}</h1>
      <button className="pill mb-5" onClick={close}><ArrowLeft size={16}/>Space</button>
      <SessionCard session={session} livePreviews={livePreviews} hydrate={hydrate} inspect={inspect} archive/>
      <div className="flex flex-wrap gap-2 mt-4">
        {['transcript', 'plan'].filter(name => session[name + '_url']).map(name =>
          <a key={name} className="pill" href={download(session[name + '_url'])}><ArrowDownToLine size={15}/>{titleCase(name)}</a>)}
        <button className="pill text-red-700 ml-auto" disabled={isActive(session.status)} onClick={() => setConfirm(true)}>
          <Trash2 size={15}/>Delete
        </button>
      </div>
      <Modal open={confirm} close={() => setConfirm(false)} title="Delete this project?" className="max-w-[430px]">
        <p className="text-sm text-quiet">This removes the project and its local session files from Deck.</p>
        {error && <p className="notice mt-3" role="alert">{error}</p>}
        <div className="flex gap-2 justify-end mt-6">
          <button className="pill" onClick={() => setConfirm(false)}>Keep project</button>
          <button className="pill danger" disabled={deleting} onClick={deleteSession}>Delete project</button>
        </div>
      </Modal>
    </div> : <>
      <h1>Space</h1>
      <div className="filters">
        <div className="flex flex-wrap gap-2" aria-label="Filter projects">
          {[{ id: '*', name: 'All' }, ...genres, { id: '@youtube', name: 'YouTube' }].map(genre =>
            <button key={genre.id} type="button" aria-pressed={filter === genre.id} className="pill filter"
              onClick={() => setFilter(genre.id)}>{genre.name}</button>)}
        </div>
        <label className="search"><Search size={16}/><input type="search" value={search} onChange={e => setSearch(e.target.value)}
          className="min-w-0" aria-label="Search videos" placeholder="Search videos"/></label>
      </div>
      {!visible.length ? <div className="empty-library"><Film size={26}/><p>{sessions.length ? 'No matching videos' : 'No projects yet'}</p></div> :
        <div className="archive-grid">
          {visible.map(row => <button className="media-card" key={row.id} onClick={() => open(row.id)}>
            <span className="cover">
              {row.cover_url ? <img src={row.cover_url} alt="" loading="lazy"/> : <Film size={24}/>}
              {row.video_url && <CirclePlay className="play-overlay" size={34}/>}
              <span className="duration">{time(row.duration)}</span>
            </span>
            <strong className="block truncate" title={row.title}>{row.title}</strong>
            <span className="media-meta">{row.genre.name} · {row.frame_count ? row.frame_count + ' frames' : titleCase(row.status)} · {date(row.created_at)}</span>
          </button>)}
        </div>}
    </>}
  </section>
}
