import type { CSSProperties, ReactNode } from 'react'
import { ChevronDownIcon, ChevronUpIcon, coverStyle, HomeIcon, LibraryIcon, MusicIcon, MutedIcon, NextIcon, PauseIcon, PlayIcon, PlusIcon, PrevIcon, ReceiversIcon, RepeatIcon, ScenesIcon, ShuffleIcon, SoundboardIcon, StopIcon, tileHue, VolumeIcon } from './icons'
import { useCallback, useEffect, useState } from 'react'
import SavedScenes from './SavedScenes'
import { uuid } from './uuid'
import { applyScan, readLibrary, readScan, scanMessage as describeScan } from './library-state'
import type { Asset, Library } from './library-state'

type Health = {
  status: string
  integrations: Record<string, { status: string; code?: string; reason?: string }>
}
type Capabilities = { volume: boolean; mute: boolean; grouping: boolean; synchronized_playback: boolean; latency_reporting: 'none' | 'measured' | 'estimated'; sample_formats: string[] }
type Receiver = { id: string; title: string; connected: boolean; volume_percent: number | null; muted: boolean | null; capabilities: Capabilities }
type ReceiverList = { status: string; code: string; devices: Receiver[] }
type CommandResult = { status: string; code?: string | null }
type Player = { status: string; current_asset_id: string | null; position_seconds: number | null; duration_seconds: number | null; code?: string | null }
type Mix = { master_gain: number; music_gain: number; effects_gain: number; ambience_gain: number }
type AmbienceLayer = { id: string; asset_id: string; role: 'ambience'; gain: number; loop: true; fade_in_ms: number; fade_out_ms: number }
type Atmosphere = { layers: AmbienceLayer[]; active_effect_ids: string[]; mix?: Mix; mix_peak?: number; mix_error?: string | null; selected_scene_id?: string | null; dirty?: boolean; pending_scene_command_id?: string | null; bindings?: Array<{ id: string; asset_id: string; label: string; gain: number; retrigger: 'overlap' }> }
type PlaylistEntry = { id: string; asset_id: string }
type Playlist = { id: string; name: string; entries: PlaylistEntry[] }
type PlayerFull = Player & { queue?: PlaylistEntry[]; current_queue_entry_id?: string | null; loop?: 'off' | 'track' | 'playlist'; shuffle?: boolean; crossfade_seconds?: number; error?: string | null; session?: Atmosphere }

const codeText: Record<string, string> = {
  not_configured: 'Ricevitori non configurati', provider_unavailable: 'Servizio ricevitori non raggiungibile',
  asset_not_ready: 'Brano non disponibile o non pronto', engine_unavailable: 'Motore audio non raggiungibile',
  asset_unavailable: 'File non disponibile o non ancora pronto', asset_not_found: 'File non trovato nella libreria', invalid_payload: 'Comando non valido',
  voice_limit: 'Tutti gli effetti disponibili sono già in riproduzione', layer_limit: 'Puoi aggiungere al massimo due sottofondi',
  effect_too_long: 'Questo file è troppo lungo per un effetto', cache_capacity: 'Memoria effetti esaurita', decoder_capacity: 'Motore audio occupato',
  layer_exists: 'Questo sottofondo è già attivo',
  outcome_unknown: 'Esito non verificabile', unsupported_capability: 'Funzione non supportata dal ricevitore',
  receiver_offline: 'Ricevitore non connesso',
}
// Only failed or cancelled scans deserve a message; progress and success are visible in the interface itself.
const scanProblem = (scan: Parameters<typeof describeScan>[0]) => scan.status === 'failed' || scan.status === 'cancelled' ? describeScan(scan) : ''
const explain = (code?: string | null) => code ? (codeText[code] ?? `Operazione non riuscita (${code})`) : 'Comando applicato dal motore; questo non conferma l’audio udibile.'
const playerStatusText = (status?: string | null) => ({ playing: 'In riproduzione', buffering: 'Preparazione del brano', paused: 'In pausa', idle: 'In attesa', stopped: 'Fermato', ended: 'Fine playlist', degraded: 'Connessione degradata', unavailable: 'Lettore non disponibile' }[status ?? ''] ?? 'Stato non disponibile')
type View = 'home' | 'library' | 'scenes' | 'soundboard' | 'receivers' | 'playlist'
const views: View[] = ['home', 'library', 'scenes', 'soundboard', 'receivers', 'playlist']
type SceneSummary = { id: string; title: string; tags: string[]; layers: unknown[]; bindings: unknown[]; music: unknown | null }
type RegiaTab = 'effects' | 'ambience' | 'queue'
// The page hash keeps the current view across reloads.
const readView = (): View => views.find((item) => window.location.hash === `#${item}`) ?? 'home'
async function fetchWithTimeout(path: string, init: RequestInit = {}) {
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), 15000)
  try { return await fetch(path, { ...init, signal: controller.signal }) }
  finally { window.clearTimeout(timeout) }
}
const formatTime = (seconds: number) => {
  const total = Math.max(0, Math.floor(seconds))
  const minutes = Math.floor(total / 60)
  const remainder = String(total % 60).padStart(2, '0')
  return minutes >= 60
    ? `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, '0')}:${remainder}`
    : `${minutes}:${remainder}`
}
async function postJSON(path: string, body: unknown) {
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), 15000)
  try {
    const response = await fetch(path, { method: 'POST', signal: controller.signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    const result: unknown = await response.json()
    return { response, result }
  } finally { window.clearTimeout(timeout) }
}

export default function App() {
  const [lightBusy, setLightBusy] = useState(false)
  const [lightMessage, setLightMessage] = useState('')
  async function controlLight(action: 'music' | 'off') {
    setLightBusy(true)
    setLightMessage('')
    try {
      const { response } = await postJSON('/api/v1/wled/' + action, {})
      if (response.status === 503) setLightMessage('Configura SOUNDHUB_WLED_URL sul server.')
      else if (!response.ok) setLightMessage('Comando luci non riuscito. Controlla la connessione a WLED.')
      else setLightMessage(action === 'music' ? 'WLED ha accettato il preset musicale.' : 'WLED ha accettato lo spegnimento.')
    } catch {
      setLightMessage('Server non raggiungibile.')
    } finally { setLightBusy(false) }
  }
  const [health, setHealth] = useState<Health | null>(null)
  const [receivers, setReceivers] = useState<ReceiverList | null>(null)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [assets, setAssets] = useState<Asset[]>([])
  const [player, setPlayer] = useState<PlayerFull | null>(null)
  const [playlists, setPlaylists] = useState<Playlist[]>([])
  const [selectedPlaylistId, setSelectedPlaylistId] = useState('')
  const [playlistBusy, setPlaylistBusy] = useState(false)
  const [crossfadeValue, setCrossfadeValue] = useState(0)
  const [library, setLibrary] = useState<Library | null>(null)
  const [scanMessage, setScanMessage] = useState('')
  const [scanning, setScanning] = useState(false)
  const [ambienceSelection, setAmbienceSelection] = useState('')
  const [effectGain, setEffectGain] = useState(0.8)
  const [ambienceGain, setAmbienceGain] = useState(0.7)
  const [atmospherePending, setAtmospherePending] = useState<string[]>([])
  const [atmosphereMessage, setAtmosphereMessage] = useState('')
  const [view, setView] = useState<View>(() => readView())
  const [scenes, setScenes] = useState<SceneSummary[]>([])
  const [regiaOpen, setRegiaOpen] = useState(false)
  const [regiaTab, setRegiaTab] = useState<RegiaTab>('effects')
  const [scenePending, setScenePending] = useState('')
  // The engine reports the position only on each poll; between polls the bar advances locally (display only).
  const [playerAt, setPlayerAt] = useState(0)
  const [, setClock] = useState(0)
  const [dragPosition, setDragPosition] = useState<number | null>(null)
  const playingNow = player?.status === 'playing'
  useEffect(() => {
    if (!playingNow) return
    const timer = window.setInterval(() => setClock(performance.now()), 250)
    return () => window.clearInterval(timer)
  }, [playingNow])
  const go = (next: View) => setView(next)
  useEffect(() => { const sync = () => setView(readView()); window.addEventListener("hashchange", sync); return () => window.removeEventListener("hashchange", sync) }, [])

  // Status messages are transient toasts: clear them after a while so they never occupy layout space.
  useEffect(() => { if (!message) return; const timer = window.setTimeout(() => setMessage(''), 7000); return () => window.clearTimeout(timer) }, [message])
  useEffect(() => { if (!scanMessage || scanning) return; const timer = window.setTimeout(() => setScanMessage(''), 7000); return () => window.clearTimeout(timer) }, [scanMessage, scanning])
  useEffect(() => { if (!atmosphereMessage) return; const timer = window.setTimeout(() => setAtmosphereMessage(''), 7000); return () => window.clearTimeout(timer) }, [atmosphereMessage])

  const refresh = useCallback(async (signal?: AbortSignal) => {
    try {
      const [healthResponse, receiverResponse, libraryResponse, playerResponse, playlistsResponse] = await Promise.all([fetch('/api/v1/health', { signal }), fetch('/api/v1/receivers', { signal }), fetch('/api/v1/library', { signal }), fetch('/api/v1/player', { signal }), fetch('/api/v1/playlists', { signal })])
      if (!healthResponse.ok || !receiverResponse.ok) throw new Error()
      setHealth(await healthResponse.json() as Health)
      setReceivers(await receiverResponse.json() as ReceiverList)
      if (libraryResponse.ok) {
        try {
          const nextLibrary = readLibrary(await libraryResponse.json())
          setLibrary(nextLibrary)
          setAssets(nextLibrary.assets)
          if (nextLibrary.scan.status === 'running') setScanning(true)
          else if (scanning) {
            setScanning(false)
            setScanMessage(scanProblem(nextLibrary.scan))
          }
        } catch {
          setScanMessage('Risposta della libreria non valida. Riprova tra qualche istante.')
        }
      } else {
        setScanMessage('Impossibile leggere la libreria. Riprova tra qualche istante.')
      }
      if (playerResponse.ok) {
        const nextPlayer = await playerResponse.json() as PlayerFull
        setPlayer(nextPlayer)
        setPlayerAt(performance.now())
        if (typeof nextPlayer.crossfade_seconds === 'number') setCrossfadeValue(nextPlayer.crossfade_seconds)
      }
      if (playlistsResponse.ok) {
        const body = await playlistsResponse.json() as { playlists?: Playlist[] } | Playlist[]
        const nextPlaylists = Array.isArray(body) ? body : body.playlists ?? []
        setPlaylists(nextPlaylists)
        setSelectedPlaylistId((current) => nextPlaylists.some((playlist) => playlist.id === current) ? current : nextPlaylists[0]?.id ?? '')
      }
      // Scenes feed the home shelf and the quick switch in the control view; failures leave the old list.
      try {
        const scenesResponse = await fetch('/api/v1/scenes', { signal })
        if (scenesResponse.ok) setScenes(((await scenesResponse.json()) as { scenes?: SceneSummary[] }).scenes ?? [])
      } catch { /* keep the previous list */ }
    } catch {
      setHealth(null)
      setReceivers(null)
    }
  }, [scanning])
  useEffect(() => {
    let active = true
    let timer = 0
    let controller: AbortController | undefined
    const poll = async () => {
      controller = new AbortController()
      const timeout = window.setTimeout(() => controller?.abort(), 8000)
      await refresh(controller.signal)
      window.clearTimeout(timeout)
      if (active) timer = window.setTimeout(() => void poll(), 5000)
    }
    void poll()
    return () => { active = false; window.clearTimeout(timer); controller?.abort() }
  }, [refresh])

  async function sendCommand(type: string, payload: Record<string, unknown> = {}) {
    // Controls stay visually enabled while a command is in flight (no dimming flash); repeated clicks are ignored instead.
    if (busy) return
    setBusy(true); setMessage('')
    try {
      const { response, result: value } = await postJSON('/api/v1/commands', { command_id: uuid(), type, payload })
      const result = value as CommandResult
      if (!response.ok) {
        const detail = (value as { detail?: string })?.detail
        throw new Error(detail && codeText[detail] ? detail : response.status === 503 ? 'engine_unavailable' : 'outcome_unknown')
      }
      setMessage(result.status === 'rejected' ? explain(result.code) : result.status === 'applied' ? '' : result.status === 'accepted' ? '' : result.status === 'uncertain' ? explain('outcome_unknown') : `Comando non completato: ${result.status === 'failed' ? 'operazione non riuscita' : 'stato non disponibile'}${result.code ? ` — ${explain(result.code)}` : ''}`)
      if (result.status === 'applied') await refresh()
    } catch (error) { setMessage(error instanceof Error && codeText[error.message] ? explain(error.message) : explain('outcome_unknown')) }
    finally { setBusy(false) }
  }

  async function sendAtmosphereCommand(type: string, payload: Record<string, unknown>, key = type) {
    setAtmospherePending((current) => [...current, key])
    setAtmosphereMessage('')
    try {
      const { response, result } = await postJSON('/api/v1/commands', { command_id: uuid(), type, payload })
      const command = result as CommandResult
      if (!response.ok) {
        const detail = (result as { detail?: string })?.detail
        throw new Error(detail ?? (response.status === 503 ? 'engine_unavailable' : 'outcome_unknown'))
      }
      if (command.status === 'rejected' || command.status === 'failed') {
        setAtmosphereMessage(explain(command.code))
      } else if (command.status === 'uncertain') {
        setAtmosphereMessage(explain('outcome_unknown'))
      } else {
        setAtmosphereMessage('')
        await refresh()
      }
    } catch (error) {
      const code = error instanceof Error ? error.message : 'outcome_unknown'
      setAtmosphereMessage(explain(code))
    } finally {
      setAtmospherePending((current) => current.filter((item) => item !== key))
    }
  }

  async function updateMix(key: keyof Mix, value: number) {
    const current = player?.session?.mix ?? { master_gain: 1, music_gain: 1, effects_gain: 1, ambience_gain: 1 }
    await sendAtmosphereCommand('set_mix', { ...current, [key]: value, fade_ms: 100 }, `mix-${key}`)
  }

  async function savePlaylist(playlist: Playlist, method: 'POST' | 'PUT' = 'PUT') {
    setPlaylistBusy(true)
    try {
      const path = method === 'POST' ? '/api/v1/playlists' : `/api/v1/playlists/${encodeURIComponent(playlist.id)}`
      const response = await fetchWithTimeout(path, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: playlist.name, entries: playlist.entries }) })
      if (!response.ok) throw new Error()
      const saved = await response.json() as Playlist
      setPlaylists((current) => method === 'POST' ? [...current, saved] : current.map((item) => item.id === saved.id ? saved : item))
      setSelectedPlaylistId(saved.id)
      setMessage('')
    } catch { setMessage('Impossibile salvare la playlist.') }
    finally { setPlaylistBusy(false) }
  }

  async function createPlaylist() {
    const name = window.prompt('Nome della playlist')?.trim()
    if (!name) return
    await savePlaylist({ id: uuid(), name, entries: [] }, 'POST')
  }

  async function deletePlaylist() {
    const playlist = playlists.find((item) => item.id === selectedPlaylistId)
    if (!playlist || !window.confirm(`Eliminare la playlist «${playlist.name}»?`)) return
    setPlaylistBusy(true)
    try {
      const response = await fetchWithTimeout(`/api/v1/playlists/${encodeURIComponent(playlist.id)}`, { method: 'DELETE' })
      if (!response.ok) throw new Error()
      setPlaylists((current) => current.filter((item) => item.id !== playlist.id))
      setSelectedPlaylistId('')
      setMessage('')
    } catch { setMessage('Impossibile eliminare la playlist.') }
    finally { setPlaylistBusy(false) }
  }

  function editPlaylistEntries(update: (entries: PlaylistEntry[]) => PlaylistEntry[]) {
    const playlist = playlists.find((item) => item.id === selectedPlaylistId)
    if (playlist) void savePlaylist({ ...playlist, entries: update(playlist.entries) })
  }

  async function playPlaylist() {
    const playlist = playlists.find((item) => item.id === selectedPlaylistId)
    if (!playlist || !playlist.entries.length) return
    await sendCommand('set_queue', { entries: playlist.entries, current_entry_id: playlist.entries[0].id })
  }

  async function activateScene(id: string) {
    if (scenePending) return
    setScenePending(id); setMessage('')
    try {
      const { response, result } = await postJSON(`/api/v1/scenes/${encodeURIComponent(id)}/activate`, {})
      const outcome = result as CommandResult
      if (!response.ok || ['rejected', 'failed', 'uncertain'].includes(outcome.status)) setMessage(`Scena non attivata: ${explain(outcome.code ?? 'outcome_unknown')}`)
      else await refresh()
    } catch { setMessage(explain('outcome_unknown')) }
    finally { setScenePending('') }
  }

  async function seek(position: number) { await sendCommand('seek_music', { position_seconds: position }) }
  async function playbackOptions(change: { loop?: 'off' | 'track' | 'playlist'; shuffle?: boolean; crossfade_seconds?: number }) {
    if (busy) return
    setBusy(true)
    try {
      const { response, result } = await postJSON('/api/v1/commands', { command_id: uuid(), type: 'set_playback_options', payload: change })
      if (!response.ok || (result as CommandResult).status === 'rejected') throw new Error()
      await refresh()
    } catch { setMessage('Impostazione di riproduzione non applicata.') }
    finally { setBusy(false) }
  }

  async function refreshLibrary() {
    setScanning(true); setScanMessage('')
    try {
      const response = await fetchWithTimeout('/api/v1/library/refresh', { method: 'POST' })
      if (!response.ok) throw new Error(response.status === 409 ? 'scan_busy' : 'scan_failed')
      const scan = readScan(await response.json())
      setLibrary((current) => applyScan(current, scan))
      setScanning(scan.status === 'running')
      setScanMessage(scanProblem(scan))
    } catch (error) {
      setScanning(error instanceof Error && error.message === 'scan_busy')
      setScanMessage(error instanceof Error && error.message === 'scan_busy' ? 'È già in corso un aggiornamento della libreria.' : 'Impossibile aggiornare la libreria. Verifica che la cartella sia disponibile.')
    }
  }

  async function cancelLibraryRefresh() {
    try {
      const response = await fetchWithTimeout('/api/v1/library/cancel', { method: 'POST' })
      if (!response.ok) throw new Error()
      const result = readScan(await response.json())
      setLibrary((current) => applyScan(current, result))
      setScanning(result.status === 'running')
      setScanMessage(result.status === 'running' ? '' : scanProblem(result))
    } catch {
      setScanMessage('Impossibile annullare l’aggiornamento della libreria.')
    }
  }

  async function setReceiver(id: string, change: { volume_percent?: number; muted?: boolean }) {
    if (busy) return
    setBusy(true)
    try {
      const { response, result } = await postJSON(`/api/v1/receivers/${encodeURIComponent(id)}/control`, change)
      const body = result as { results?: Array<{ status: string; code?: string }> }
      if (!response.ok) throw new Error(explain((body as { detail?: string }).detail))
      const item = body.results?.[0]
      setMessage(item?.status === 'applied' ? '' : explain(item?.code))
      const controller = new AbortController()
      const timeout = window.setTimeout(() => controller.abort(), 8000)
      try { await refresh(controller.signal) } finally { window.clearTimeout(timeout) }
    } catch { setMessage(explain('outcome_unknown')) }
    finally { setBusy(false) }
  }

  const online = health?.status === 'ok'
  const readyAssets = assets.filter((asset) => asset.status === 'ready' && (asset.availability ?? 'available') === 'available' && !(asset.source_type === 'local' && library?.root_available === false))
  const effectAssets = readyAssets.filter((asset) => asset.duration_seconds != null && asset.duration_seconds <= 10)
  const atmosphere = player?.session
  const mix = atmosphere?.mix ?? { master_gain: 1, music_gain: 1, effects_gain: 1, ambience_gain: 1 }
  const activeLayers = atmosphere?.layers ?? []
  const currentAsset = assets.find((asset) => asset.id === player?.current_asset_id)
  const isPlaying = player?.status === 'playing'
  const reportedPosition = player?.position_seconds ?? null
  const shownPosition = reportedPosition == null ? null : Math.min(player?.duration_seconds ?? Infinity, isPlaying ? reportedPosition + Math.max(0, performance.now() - playerAt) / 1000 : reportedPosition)
  // Seek only after the user actually moved the slider (a plain Tab or key release must not re-seek).
  async function commitSeek(position: number) { if (dragPosition === null) return; await seek(position); setDragPosition(null) }
  const isPaused = player?.status === 'paused'
  const loopMode = player?.loop ?? 'off'
  const nextLoopMode = loopMode === 'off' ? 'playlist' : loopMode === 'playlist' ? 'track' : 'off'
  const loopLabel = loopMode === 'off' ? 'Ripetizione disattivata' : loopMode === 'track' ? 'Ripeti il brano' : 'Ripeti la playlist'
  const selectedPlaylist = playlists.find((item) => item.id === selectedPlaylistId)
  const hasTrack = Boolean(player?.current_asset_id)
  const toggleMain = () => void sendCommand(isPlaying ? 'pause_music' : 'resume_session')
  const mixSlider = (key: keyof Mix, label: string, ariaLabel: string) => (
    <label>{label} <span>{Math.round(mix[key] * 100)}%</span>
      <input aria-label={ariaLabel} type="range" min="0" max="1" step="0.01" value={mix[key]} disabled={!online || atmospherePending.includes(`mix-${key}`)}
        onChange={(event) => setPlayer((current) => current?.session ? { ...current, session: { ...current.session, mix: { ...mix, [key]: Number(event.target.value) } } } : current)}
        onPointerUp={(event) => void updateMix(key, Number(event.currentTarget.value))}
        onKeyUp={(event) => void updateMix(key, Number((event.currentTarget as HTMLInputElement).value))} />
    </label>
  )

  // Effect pads and active background loops are shown both in Soundboard and in the control view.
  const padItems = (atmosphere?.bindings?.length ? atmosphere.bindings.map((binding) => ({ asset: assets.find((item) => item.id === binding.asset_id), binding })) : effectAssets.map((asset) => ({ asset, binding: null })))
    .filter((item): item is { asset: Asset; binding: NonNullable<typeof item.binding> } | { asset: Asset; binding: null } => Boolean(item.asset))
  const pads = padItems.length === 0 ? <p className="notice">Nessun effetto pronto. Aggiungi file audio di massimo 10 secondi nella cartella sorgente.</p> : <div className="soundboard-grid">{padItems.map(({ asset, binding }) => {
    const pending = atmospherePending.includes(`effect-${binding?.id ?? asset.id}`)
    const label = binding?.label ?? asset.name
    const hue = tileHue(asset.id)
    return <button className={`sound-tile ${pending ? 'pending' : ''}`} style={{ '--tile': `hsl(${hue} 45% 22%)` } as CSSProperties} key={binding?.id ?? asset.id} disabled={!online} aria-label={`Riproduci effetto ${label}`} onClick={() => void sendAtmosphereCommand('trigger_effect', { asset_id: asset.id, gain: binding?.gain ?? effectGain }, `effect-${binding?.id ?? asset.id}`)}><strong>{label}</strong><small>{formatTime(asset.duration_seconds ?? 0)}</small></button>
  })}</div>
  const layerList = activeLayers.length > 0 && <ul className="active-layers">{activeLayers.map((layer) => <li key={layer.id}><span className="cover" aria-hidden="true" style={coverStyle(layer.asset_id)} /><span className="layer-name">{assets.find((asset) => asset.id === layer.asset_id)?.name ?? 'File non presente in libreria'}</span><button className="pill" disabled={!online || atmospherePending.includes(`layer-${layer.id}`)} onClick={() => void sendAtmosphereCommand('stop_ambience', { layer_id: layer.id, fade_ms: 250 }, `layer-${layer.id}`)}>Rimuovi</button></li>)}</ul>
  const activeScene = scenes.find((scene) => scene.id === atmosphere?.selected_scene_id)
  const sceneSubtitle = (scene: SceneSummary) => [scene.music ? 'Musica' : null, scene.layers.length ? `${scene.layers.length} ${scene.layers.length === 1 ? 'sottofondo' : 'sottofondi'}` : null, scene.bindings.length ? `${scene.bindings.length} effetti` : null].filter(Boolean).join(' · ') || 'Scena vuota'
  const queueEntries = player?.queue ?? []

  const nav: Array<{ id: View; label: string; icon: ReactNode }> = [
    { id: 'home', label: 'Home', icon: <HomeIcon /> },
    { id: 'library', label: 'Libreria', icon: <LibraryIcon /> },
    { id: 'scenes', label: 'Scene', icon: <ScenesIcon /> },
    { id: 'soundboard', label: 'Soundboard', icon: <SoundboardIcon /> },
    { id: 'receivers', label: 'Ricevitori', icon: <ReceiversIcon /> },
  ]
  const title = view === 'playlist' ? selectedPlaylist?.name ?? 'Playlist' : nav.find((item) => item.id === view)?.label ?? 'Libreria'
  const outputIssue = Boolean(online) && player !== null && (health?.integrations.audio_output?.status ?? "unavailable") !== "ready"

  return (
    <div className="app">
      <div className="app-body">
        <nav className="sidebar" aria-label="Navigazione principale">
          <div className="panel nav-panel">
            <a className="brand" href="#home" aria-label="SoundHub, home" onClick={() => go('home')}><span className="brand-mark" aria-hidden="true">S</span><span>SoundHub</span></a>
            {nav.map((item) => <a key={item.id} className={`nav-item ${view === item.id ? 'active' : ''}`} href={`#${item.id}`} aria-current={view === item.id ? 'page' : undefined} onClick={() => go(item.id)}>{item.icon}{item.label}</a>)}
          </div>
          <div className="panel playlist-nav">
            <div className="panel-heading"><h2>Playlist</h2><button className="icon-button" aria-label="Nuova playlist" disabled={playlistBusy} onClick={() => void createPlaylist()}><PlusIcon /></button></div>
            <ul className="playlist-nav-list">
              {playlists.map((playlist) => <li key={playlist.id}>
                <a className={`playlist-link ${view === 'playlist' && playlist.id === selectedPlaylistId ? 'selected' : ''}`} href={`#playlist`} onClick={() => { setSelectedPlaylistId(playlist.id); go('playlist') }}>
                  <span className="cover" aria-hidden="true" style={coverStyle(playlist.id)} />
                  <span className="playlist-link-text"><strong>{playlist.name}</strong><span className="muted small">{playlist.entries.length} {playlist.entries.length === 1 ? 'brano' : 'brani'}</span></span>
                </a>
              </li>)}
            </ul>
          </div>
        </nav>

        <main className="content">
          <header className="content-bar">
            <h1>{title}</h1>
            <div className="bar-actions">
              {view === 'library' && (library?.loudness_pending ?? 0) > 0 && !scanning && <span className="muted small" role="status">Analisi del volume: {library?.loudness_pending} da fare</span>}
              {view === 'library' && scanning && <button className="pill" disabled={!online} onClick={() => void cancelLibraryRefresh()}>Annulla</button>}
              {view === 'library' && <button className="pill" disabled={!online || scanning} onClick={() => void refreshLibrary()}>{scanning ? 'Aggiornamento…' : 'Aggiorna'}</button>}
              {view === 'soundboard' && player?.session && <button className="pill" disabled={!online || (atmosphere?.active_effect_ids.length ?? 0) === 0 || atmospherePending.includes('stop_effects')} onClick={() => void sendAtmosphereCommand('stop_effects', { fade_ms: 150 }, 'stop_effects')}>Ferma effetti</button>}
              {view === 'playlist' && selectedPlaylist && <>
                <button className="pill" disabled={playlistBusy} onClick={() => void deletePlaylist()}>Elimina</button>
                <button className="action" disabled={!online || playlistBusy || selectedPlaylist.entries.length === 0} onClick={() => void playPlaylist()}>Riproduci</button>
              </>}
              <span className="connection" role="status" title={online ? 'Server connesso' : 'Server non raggiungibile'}><span className={`dot ${online ? 'online' : ''}`} /><span className="sr-only">{online ? 'Server connesso' : 'Server non raggiungibile'}</span></span>
            </div>
          </header>
          {(message || scanMessage) && <p className="result" role="status">{scanMessage || message}</p>}

          {view === 'home' && <section aria-label="Home" className="home">
            <div className="shelf-block">
              <div className="shelf-heading"><div><span className="muted small">Pronte da avviare</span><h2>Le tue scene</h2></div><a className="pill small" href="#scenes" onClick={() => go('scenes')}>Gestisci</a></div>
              {scenes.length === 0 ? <p className="notice">Nessuna scena salvata. Creane una in Scene.</p> : <div className="shelf">{scenes.map((scene) => {
                const live = scene.id === atmosphere?.selected_scene_id
                return <button key={scene.id} className="scene-tile" disabled={!online || Boolean(scenePending)} aria-label={`Attiva la scena ${scene.title}`} onClick={() => void activateScene(scene.id)}>
                  <span className="scene-art" style={{ '--tile': `hsl(${tileHue(scene.id)} 45% 28%)` } as CSSProperties}>
                    <span className="scene-initial" aria-hidden="true">{scene.title.slice(0, 1).toUpperCase()}</span>
                    {live && <span className="live-tag">In onda</span>}
                    <span className="art-play" aria-hidden="true">{scenePending === scene.id ? '…' : <PlayIcon size={18} />}</span>
                  </span>
                  <strong>{scene.title}</strong>
                  <span className="muted small">{sceneSubtitle(scene)}</span>
                </button>
              })}</div>}
            </div>
            <div className="shelf-block">
              <div className="shelf-heading"><div><span className="muted small">Dalla cartella del Pi</span><h2>Ascolto rapido</h2></div><a className="pill small" href="#library" onClick={() => go('library')}>Libreria</a></div>
              {readyAssets.length === 0 ? <p className="notice">Nessun brano pronto.</p> : <div className="quick-grid">{readyAssets.slice(0, 12).map((asset) => {
                const current = asset.id === player?.current_asset_id
                return <button key={asset.id} className={`quick-row ${current ? 'current' : ''}`} disabled={!online || scanning} aria-label={`Riproduci ${asset.name}`} onClick={() => void sendCommand('play_asset', { asset_id: asset.id })}>
                  <span className="cover" aria-hidden="true" style={coverStyle(asset.id)} />
                  <span className="quick-text"><strong>{asset.name}</strong><span className="muted small">{asset.duration_seconds == null ? '—:—' : formatTime(asset.duration_seconds)}</span></span>
                </button>
              })}</div>}
            </div>
          </section>}

          {view === 'library' && <section aria-label="Libreria">
            {!online && !library ? <p className="notice">Server non raggiungibile.</p> : library && !library.root_available ? <p className="notice">La cartella della libreria non è disponibile.</p> : library && assets.length === 0 ? <p className="notice">La libreria è vuota. Aggiungi file audio nella cartella sorgente e premi Aggiorna.</p> : null}
            {assets.length > 0 && <ul className="track-list">{assets.map((asset, index) => {
              const availability = asset.availability ?? 'available'
              const problem = availability === 'missing' ? 'File mancante' : availability === 'invalid' ? 'Formato non valido' : availability === 'changed' ? 'File modificato: aggiorna la libreria' : null
              const localFolderUnavailable = asset.source_type === 'local' && library?.root_available === false
              const current = asset.id === player?.current_asset_id
              const playingThis = current && isPlaying
              const unplayable = !online || scanning || localFolderUnavailable || availability !== 'available' || asset.status !== 'ready'
              const onPlay = () => void (playingThis ? sendCommand('pause_music') : current && isPaused ? sendCommand('resume_session') : sendCommand('play_asset', { asset_id: asset.id }))
              return <li className={`track-row track ${current ? 'current' : ''}`} key={asset.id}>
                <button className="track-play" aria-label={`${playingThis ? 'Metti in pausa' : 'Riproduci'} ${asset.name}`} disabled={unplayable} onClick={onPlay}><span className="track-number">{index + 1}</span><span className="track-icon">{playingThis ? <PauseIcon size={18} /> : <PlayIcon size={18} />}</span></button>
                <div className="track-title"><span className="cover" aria-hidden="true" style={coverStyle(asset.id)} /><span className="track-name"><strong>{asset.name}</strong>{(problem || localFolderUnavailable) && <span className="problem small">{localFolderUnavailable ? 'Cartella non disponibile' : problem}</span>}</span></div>
                <span className="muted tabular">{asset.duration_seconds == null ? '—:—' : formatTime(asset.duration_seconds)}</span>
                {selectedPlaylistId ? <button className="icon-button row-action" aria-label={`Aggiungi ${asset.name} a ${playlists.find((item) => item.id === selectedPlaylistId)?.name ?? 'playlist'}`} title="Aggiungi alla playlist" disabled={playlistBusy || availability !== 'available' || asset.status !== 'ready'} onClick={() => editPlaylistEntries((entries) => [...entries, { id: uuid(), asset_id: asset.id }])}><PlusIcon /></button> : <span />}
              </li>
            })}</ul>}
          </section>}

          {view === 'playlist' && <section aria-label="Playlist">
            {!selectedPlaylist ? <p className="notice">Crea una playlist con il + nella barra laterale, poi aggiungi brani dalla libreria.</p> : <>
              {selectedPlaylist.entries.length === 0 ? <p className="notice">Playlist vuota. Aggiungi brani dalla libreria con il +.</p> : <ol className="queue-list">{selectedPlaylist.entries.map((entry, index) => {
                const asset = assets.find((item) => item.id === entry.asset_id)
                return <li key={entry.id} className="queue-entry"><span className="queue-number">{index + 1}</span><span className="queue-name">{asset?.name ?? 'File non presente in libreria'}</span><button aria-label={`Sposta ${asset?.name ?? 'brano'} in alto`} disabled={playlistBusy || index === 0} onClick={() => editPlaylistEntries((entries) => { const copy = [...entries]; [copy[index - 1], copy[index]] = [copy[index], copy[index - 1]]; return copy })}>↑</button><button aria-label={`Sposta ${asset?.name ?? 'brano'} in basso`} disabled={playlistBusy || index === selectedPlaylist.entries.length - 1} onClick={() => editPlaylistEntries((entries) => { const copy = [...entries]; [copy[index], copy[index + 1]] = [copy[index + 1], copy[index]]; return copy })}>↓</button><button aria-label={`Rimuovi ${asset?.name ?? 'brano'}`} disabled={playlistBusy} onClick={() => editPlaylistEntries((entries) => entries.filter((item) => item.id !== entry.id))}>Rimuovi</button></li>
              })}</ol>}
              <label className="crossfade-control">Dissolvenza tra brani <span className="tabular">{crossfadeValue}s</span><input aria-label="Dissolvenza tra brani" type="range" min="0" max="10" step="1" value={crossfadeValue} disabled={!online} onChange={(event) => setCrossfadeValue(Number(event.target.value))} onPointerUp={(event) => void playbackOptions({ crossfade_seconds: Number(event.currentTarget.value) })} onKeyUp={(event) => void playbackOptions({ crossfade_seconds: Number(event.currentTarget.value) })} /></label>
            </>}
          </section>}

          {view === 'scenes' && <section className="panel" aria-label="Luci WLED">
            <h2>Luci WLED</h2>
            <p>Il preset musicale segue il suono ricevuto dal controller WLED.</p>
            <button disabled={lightBusy} onClick={() => void controlLight('music')}>Attiva preset musicale</button>
            <button disabled={lightBusy} onClick={() => void controlLight('off')}>Spegni luci</button>
            <p role="status">{lightMessage}</p>
          </section>}

          {view === 'scenes' && <SavedScenes assets={assets} playlists={playlists} online={Boolean(online)} session={atmosphere ?? undefined} refresh={() => refresh()} />}

          {view === 'soundboard' && <section aria-label="Soundboard">
            {!player?.session ? <p className="notice">Motore audio non raggiungibile.</p> : <>
              {atmosphere?.mix_error && <p className="notice" role="alert">Errore del motore audio: {codeText[atmosphere.mix_error] ?? 'decodifica o missaggio non riusciti'}.</p>}
              {pads}

              <details className="more">
                <summary>Mixer e sottofondi</summary>
                <div className="atmosphere-grid">
                  <div className="card">
                    <h3>Mixer</h3>
                    <div className="atmosphere-controls">
                      {mixSlider('music_gain', 'Musica', 'Volume musica')}
                      {mixSlider('ambience_gain', 'Sottofondi', 'Volume sottofondi')}
                      {mixSlider('effects_gain', 'Effetti', 'Volume effetti')}
                      <label className="gain-control-row">Volume al tocco <span>{Math.round(effectGain * 100)}%</span><input aria-label="Volume dei nuovi effetti" type="range" min="0" max="1" step="0.01" value={effectGain} onChange={(event) => setEffectGain(Number(event.target.value))} /></label>
                    </div>
                    <div className="session-actions"><button className="pill" disabled={!online || atmospherePending.includes('stop_session')} onClick={() => void sendAtmosphereCommand('stop_session', { fade_ms: 350 }, 'stop_session')}>Ferma tutta la sessione</button></div>
                  </div>
                  <div className="card">
                    <h3>Sottofondi <span className="muted">{activeLayers.length}/2</span></h3>
                    {layerList}
                    {readyAssets.length === 0 ? <p className="notice">Nessun file audio pronto nella libreria.</p> : <div className="add-ambience"><label htmlFor="ambience-select" className="sr-only">Aggiungi sottofondo dalla libreria</label><select id="ambience-select" value={ambienceSelection || readyAssets[0]?.id || ''} onChange={(event) => setAmbienceSelection(event.target.value)}>{readyAssets.map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}</select><label className="gain-control">Volume iniziale <span>{Math.round(ambienceGain * 100)}%</span><input aria-label="Volume iniziale sottofondo" type="range" min="0" max="1" step="0.01" value={ambienceGain} onChange={(event) => setAmbienceGain(Number(event.target.value))} /></label><button className="pill" disabled={!online || activeLayers.length >= 2 || !ambienceSelection && !readyAssets[0]} onClick={() => { const assetId = ambienceSelection || readyAssets[0]?.id; if (assetId) void sendAtmosphereCommand('start_ambience', { asset_id: assetId, gain: ambienceGain }, `ambience-${assetId}`) }}>Aggiungi sottofondo</button></div>}
                  </div>
                </div>
              </details>
              {atmosphereMessage && <p className="result" role="status">{atmosphereMessage}</p>}
            </>}
          </section>}

          {view === 'receivers' && <section aria-label="Ricevitori">
            {!receivers || receivers.status !== 'ready' ? <p className="notice">{explain(receivers?.code ?? 'not_configured')}</p> : receivers.devices.length === 0 ? <p className="notice">Nessun ricevitore trovato.</p> : <ul className="receiver-list">
              {receivers.devices.map((device) => <li className="receiver" key={device.id}>
                {device.capabilities.mute
                  ? <button className={`receiver-icon ${device.connected ? 'online' : ''} ${device.muted ? 'muted' : ''}`} aria-label={device.muted ? `Riattiva l’audio di ${device.title}` : `Silenzia ${device.title}`} aria-pressed={Boolean(device.muted)} title={device.muted ? 'Riattiva audio' : 'Silenzia'} disabled={!device.connected} onClick={() => void setReceiver(device.id, { muted: !device.muted })}>{device.muted ? <MutedIcon /> : <VolumeIcon />}</button>
                  : <span className={`receiver-icon ${device.connected ? 'online' : ''}`} aria-hidden="true"><VolumeIcon /></span>}
                <div className="receiver-title"><strong>{device.title}</strong><span className="muted small">{device.connected ? 'Online' : 'Offline'}</span></div>
                {device.capabilities.volume && <label className="receiver-volume"><span className="sr-only">Volume {device.title}</span><input key={`${device.id}:${device.volume_percent}`} type="range" min="0" max="100" defaultValue={device.volume_percent ?? 0} disabled={!device.connected} onPointerUp={(event) => void setReceiver(device.id, { volume_percent: Number(event.currentTarget.value) })} onKeyUp={(event) => void setReceiver(device.id, { volume_percent: Number(event.currentTarget.value) })} /><span>{device.volume_percent ?? '—'}%</span></label>}
              </li>)}
            </ul>}
          </section>}
        </main>
      </div>

      {regiaOpen && <section className="regia" aria-label="Regia">
        <header className="regia-bar">
          <button className="icon-button" aria-label="Chiudi la regia" onClick={() => setRegiaOpen(false)}><ChevronDownIcon /></button>
          <strong className="regia-title">Regia</strong>
          <span className="muted small regia-receivers"><span className={`dot ${online ? 'online' : ''}`} />{receivers?.devices.filter((device) => device.connected).length ?? 0} ricevitori in ascolto</span>
          <button className="stop-all" disabled={!online || atmospherePending.includes('stop_session')} onClick={() => void sendAtmosphereCommand('stop_session', { fade_ms: 350 }, 'stop_session')}><StopIcon />Ferma tutto</button>
        </header>
        <div className="regia-body">
          <div className="regia-now">
            <div className="regia-art" style={{ '--tile': `hsl(${tileHue(activeScene?.id ?? player?.current_asset_id ?? 'soundhub')} 45% 28%)` } as CSSProperties}>
              <span className="scene-initial" aria-hidden="true">{(activeScene?.title ?? currentAsset?.name ?? 'S').slice(0, 1).toUpperCase()}</span>
              {activeScene && <span className="live-tag">Scena attiva{atmosphere?.dirty ? ' · modificata' : ''}</span>}
            </div>
            <div><h2 className="regia-name">{activeScene?.title ?? currentAsset?.name ?? 'Nessuna scena'}</h2><span className="muted">{activeScene ? currentAsset?.name ?? 'Senza musica' : playerStatusText(player?.status)}</span></div>
            <div className="regia-transport">
              <button className="icon-button" aria-label="Brano precedente" disabled={!online || !queueEntries.length} onClick={() => void sendCommand('previous_music')}><PrevIcon /></button>
              <button className="play-button large" aria-label={isPlaying ? 'Pausa' : 'Riprendi'} disabled={!online || !(isPlaying || isPaused)} onClick={toggleMain}>{isPlaying ? <PauseIcon size={28} /> : <PlayIcon size={28} />}</button>
              <button className="icon-button" aria-label="Brano successivo" disabled={!online || !queueEntries.length} onClick={() => void sendCommand('next_music')}><NextIcon /></button>
            </div>
          </div>
          <div className="regia-side">
            <div className="tabs" role="tablist">
              {([['effects', 'Effetti'], ['ambience', 'Sottofondi'], ['queue', 'In coda']] as Array<[RegiaTab, string]>).map(([id, label]) => <button key={id} role="tab" aria-selected={regiaTab === id} className={regiaTab === id ? 'active' : ''} onClick={() => setRegiaTab(id)}>{label}</button>)}
            </div>
            <div className="tab-panel" role="tabpanel">
              {regiaTab === 'effects' && <>{pads}<div className="tab-actions"><button className="pill small" disabled={!online || (atmosphere?.active_effect_ids.length ?? 0) === 0} onClick={() => void sendAtmosphereCommand('stop_effects', { fade_ms: 150 }, 'stop_effects')}>Ferma effetti</button></div></>}
              {regiaTab === 'ambience' && <>
                {layerList || <p className="notice">Nessun sottofondo attivo. Aggiungili dalla Soundboard o attiva una scena.</p>}
                <div className="atmosphere-controls">{mixSlider('music_gain', 'Musica', 'Volume musica')}{mixSlider('ambience_gain', 'Sottofondi', 'Volume sottofondi')}{mixSlider('effects_gain', 'Effetti', 'Volume effetti')}</div>
              </>}
              {regiaTab === 'queue' && (queueEntries.length === 0 ? <p className="notice">Coda vuota.</p> : <ol className="queue-list">{queueEntries.map((entry, index) => <li key={entry.id} className={`queue-entry ${entry.id === player?.current_queue_entry_id ? 'current' : ''}`}><span className="queue-number">{index + 1}</span><span className="queue-name">{assets.find((asset) => asset.id === entry.asset_id)?.name ?? 'File non presente in libreria'}</span></li>)}</ol>)}
            </div>
            {scenes.length > 0 && <div className="scene-switch"><span className="muted small">Cambia scena</span><div>{scenes.map((scene) => <button key={scene.id} className={`scene-chip ${scene.id === atmosphere?.selected_scene_id ? 'active' : ''}`} disabled={!online || Boolean(scenePending)} onClick={() => void activateScene(scene.id)}><span style={{ background: `hsl(${tileHue(scene.id)} 45% 28%)` }} aria-hidden="true">{scene.title.slice(0, 1).toUpperCase()}</span>{scene.title}</button>)}</div></div>}
          </div>
        </div>
        {atmosphereMessage && <p className="result" role="status">{atmosphereMessage}</p>}
      </section>}

      <nav className="bottom-nav" aria-label="Navigazione">
        {nav.filter((item) => item.id !== 'receivers').map((item) => <a key={item.id} className={view === item.id ? 'active' : ''} href={`#${item.id}`} aria-current={view === item.id ? 'page' : undefined} onClick={() => go(item.id)}>{item.icon}<span>{item.label}</span></a>)}
      </nav>

      <section className="playerbar" aria-label="Lettore condiviso">
        <div className="now-playing" onClick={() => setRegiaOpen(true)}>
          <span className="cover large" aria-hidden="true" style={player?.current_asset_id ? coverStyle(player.current_asset_id) : undefined}>{player?.current_asset_id ? null : <MusicIcon />}</span>
          <div className="now-text"><strong>{player?.current_asset_id ? currentAsset?.name ?? 'Traccia in riproduzione' : 'Nessuna traccia'}</strong>{activeScene && <span className="muted small">Scena {activeScene.title}{activeLayers.length ? ` · ${activeLayers.length} ${activeLayers.length === 1 ? 'sottofondo' : 'sottofondi'}` : ''}</span>}{(player?.error || outputIssue || (player?.status && !['playing', 'idle', 'stopped'].includes(player.status))) && <span className="muted small">{player?.error ? codeText[player.error] ?? 'Errore del lettore' : outputIssue ? 'Uscita audio non pronta' : playerStatusText(player?.status)}</span>}</div>
        </div>

        <div className="transport">
          <div className="transport-controls">
            <button className={`icon-button ${player?.shuffle ? 'active' : ''}`} aria-label="Riproduzione casuale" aria-pressed={player?.shuffle ?? false} disabled={!online} onClick={() => void playbackOptions({ shuffle: !(player?.shuffle ?? false) })}><ShuffleIcon /></button>
            <button className="icon-button" aria-label="Brano precedente" disabled={!online || !(player?.queue?.length)} onClick={() => void sendCommand('previous_music')}><PrevIcon /></button>
            <button className="play-button" aria-label={isPlaying ? 'Pausa' : 'Riprendi'} disabled={!online || !(isPlaying || isPaused)} onClick={toggleMain}>{isPlaying ? <PauseIcon /> : <PlayIcon />}</button>
            <button className="icon-button" aria-label="Brano successivo" disabled={!online || !(player?.queue?.length)} onClick={() => void sendCommand('next_music')}><NextIcon /></button>
            <button className={`icon-button ${loopMode !== 'off' ? 'active' : ''}`} aria-label={`${loopLabel}. Cambia modalità`} disabled={!online} onClick={() => void playbackOptions({ loop: nextLoopMode })}><RepeatIcon />{loopMode === 'track' && <span className="badge" aria-hidden="true">1</span>}</button>
          </div>
          <label className="seek-control"><span className="tabular">{(dragPosition ?? shownPosition) == null ? '—:—' : formatTime((dragPosition ?? shownPosition) as number)}</span><input aria-label="Posizione del brano" type="range" min="0" max={player?.duration_seconds ?? 0} step="1" value={Math.min(dragPosition ?? shownPosition ?? 0, player?.duration_seconds ?? 0)} disabled={!online || player?.duration_seconds == null || !player.current_asset_id} onChange={(event) => setDragPosition(Number(event.target.value))} onPointerUp={(event) => void commitSeek(Number(event.currentTarget.value))} onKeyUp={(event) => void commitSeek(Number(event.currentTarget.value))} /><span className="tabular">{player?.duration_seconds == null ? '—:—' : formatTime(player.duration_seconds)}</span></label>
        </div>

        <div className="player-side">
          <span className="master"><VolumeIcon />{player?.session ? <input aria-label="Volume generale" type="range" min="0" max="1" step="0.01" value={mix.master_gain} disabled={!online || atmospherePending.includes('mix-master_gain')} onChange={(event) => setPlayer((current) => current?.session ? { ...current, session: { ...current.session, mix: { ...mix, master_gain: Number(event.target.value) } } } : current)} onPointerUp={(event) => void updateMix('master_gain', Number(event.currentTarget.value))} onKeyUp={(event) => void updateMix('master_gain', Number((event.currentTarget as HTMLInputElement).value))} /> : <input aria-label="Volume generale" type="range" min="0" max="1" value="1" disabled readOnly />}</span>
          <button className="icon-button" aria-label="Ferma tutto" title="Ferma tutto" disabled={!online || !hasTrack} onClick={() => void sendCommand('stop_session', { fade_ms: 0 })}><StopIcon /></button>
          <button className="icon-button" aria-label="Apri la regia" title="Regia" aria-expanded={regiaOpen} onClick={() => setRegiaOpen((open) => !open)}>{regiaOpen ? <ChevronDownIcon /> : <ChevronUpIcon />}</button>
        </div>
      </section>
    </div>
  )
}
