import { useCallback, useEffect, useState } from 'react'
import SavedScenes from './SavedScenes'

type Health = {
  status: string
  integrations: Record<string, { status: string; code?: string; reason?: string }>
}
type Capabilities = { volume: boolean; mute: boolean; grouping: boolean; synchronized_playback: boolean; latency_reporting: 'none' | 'measured' | 'estimated'; sample_formats: string[] }
type Receiver = { id: string; title: string; connected: boolean; volume_percent: number | null; muted: boolean | null; capabilities: Capabilities }
type ReceiverList = { status: string; code: string; devices: Receiver[] }
type CommandResult = { status: string; code?: string | null }
type Asset = { id: string; name: string; duration_seconds: number | null; status: string; source_type?: 'imported' | 'local'; availability?: 'available' | 'missing' | 'invalid' | 'changed' }
type Library = {
  root: string
  root_available: boolean
  upload_enabled: false
  scan: { status: 'idle' | 'running' | 'completed' | 'cancelled' | 'failed'; scanned: number; code: string | null }
  assets: Array<Asset & { source_type: 'imported' | 'local'; availability: 'available' | 'missing' | 'invalid' | 'changed' }>
}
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
  voice_limit: 'Tutti gli effetti disponibili sono già in riproduzione', layer_limit: 'Puoi aggiungere al massimo due ambienti',
  effect_too_long: 'Questo file è troppo lungo per un effetto', cache_capacity: 'Memoria effetti esaurita', decoder_capacity: 'Motore audio occupato',
  layer_exists: 'Questo ambiente è già attivo',
  outcome_unknown: 'Esito non verificabile', unsupported_capability: 'Funzione non supportata dal ricevitore',
  receiver_offline: 'Ricevitore non connesso',
}
const explain = (code?: string | null) => code ? (codeText[code] ?? `Operazione non riuscita (${code})`) : 'Comando applicato dal motore; questo non conferma l’audio udibile.'
const playerStatusText = (status?: string | null) => ({ playing: 'In riproduzione', buffering: 'Preparazione del brano', paused: 'In pausa', idle: 'In attesa', stopped: 'Fermato', ended: 'Fine playlist', degraded: 'Connessione degradata', unavailable: 'Lettore non disponibile' }[status ?? ''] ?? 'Stato non disponibile')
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

  const refresh = useCallback(async (signal?: AbortSignal) => {
    try {
      const [healthResponse, receiverResponse, libraryResponse, playerResponse, playlistsResponse] = await Promise.all([fetch('/api/v1/health', { signal }), fetch('/api/v1/receivers', { signal }), fetch('/api/v1/library', { signal }), fetch('/api/v1/player', { signal }), fetch('/api/v1/playlists', { signal })])
      if (!healthResponse.ok || !receiverResponse.ok) throw new Error()
      setHealth(await healthResponse.json() as Health)
      setReceivers(await receiverResponse.json() as ReceiverList)
      if (libraryResponse.ok) {
        const nextLibrary = await libraryResponse.json() as Library
        setLibrary(nextLibrary)
        setAssets(nextLibrary.assets)
        if (nextLibrary.scan.status === 'running') setScanning(true)
        else if (scanning) {
          setScanning(false)
          setScanMessage(nextLibrary.scan.status === 'completed' ? `Libreria aggiornata: ${nextLibrary.scan.scanned} file esaminati.` : nextLibrary.scan.status === 'failed' ? 'Aggiornamento della libreria non riuscito.' : nextLibrary.scan.status === 'cancelled' ? 'Aggiornamento della libreria annullato.' : '')
        }
      } else {
        setLibrary(null)
        setAssets([])
      }
      if (playerResponse.ok) {
        const nextPlayer = await playerResponse.json() as PlayerFull
        setPlayer(nextPlayer)
        if (typeof nextPlayer.crossfade_seconds === 'number') setCrossfadeValue(nextPlayer.crossfade_seconds)
      }
      if (playlistsResponse.ok) {
        const body = await playlistsResponse.json() as { playlists?: Playlist[] } | Playlist[]
        const nextPlaylists = Array.isArray(body) ? body : body.playlists ?? []
        setPlaylists(nextPlaylists)
        setSelectedPlaylistId((current) => nextPlaylists.some((playlist) => playlist.id === current) ? current : nextPlaylists[0]?.id ?? '')
      }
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
    setBusy(true); setMessage('Invio del comando…')
    try {
      const { response, result: value } = await postJSON('/api/v1/commands', { command_id: crypto.randomUUID(), type, payload })
      const result = value as CommandResult
      if (!response.ok) {
        const detail = (value as { detail?: string })?.detail
        throw new Error(detail && codeText[detail] ? detail : response.status === 503 ? 'engine_unavailable' : 'outcome_unknown')
      }
      setMessage(result.status === 'rejected' ? explain(result.code) : result.status === 'applied' ? explain() : result.status === 'accepted' ? 'Comando accettato; preparazione in corso.' : result.status === 'uncertain' ? explain('outcome_unknown') : `Comando non completato: ${result.status === 'failed' ? 'operazione non riuscita' : 'stato non disponibile'}${result.code ? ` — ${explain(result.code)}` : ''}`)
      if (result.status === 'applied') await refresh()
    } catch (error) { setMessage(error instanceof Error && codeText[error.message] ? explain(error.message) : explain('outcome_unknown')) }
    finally { setBusy(false) }
  }

  async function sendAtmosphereCommand(type: string, payload: Record<string, unknown>, key = type) {
    setAtmospherePending((current) => [...current, key])
    setAtmosphereMessage('Invio del comando…')
    try {
      const { response, result } = await postJSON('/api/v1/commands', { command_id: crypto.randomUUID(), type, payload })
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
        setAtmosphereMessage(command.status === 'accepted' ? 'Comando accettato; aggiornamento dello stato in corso.' : 'Comando applicato; lo stato audio è in aggiornamento.')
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
      setMessage('Playlist salvata.')
    } catch { setMessage('Impossibile salvare la playlist.') }
    finally { setPlaylistBusy(false) }
  }

  async function createPlaylist() {
    const name = window.prompt('Nome della playlist')?.trim()
    if (!name) return
    await savePlaylist({ id: crypto.randomUUID(), name, entries: [] }, 'POST')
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
      setMessage('Playlist eliminata.')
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

  async function seek(position: number) { await sendCommand('seek_music', { position_seconds: position }) }
  async function playbackOptions(change: { loop?: 'off' | 'track' | 'playlist'; shuffle?: boolean; crossfade_seconds?: number }) {
    setBusy(true)
    try {
      const { response, result } = await postJSON('/api/v1/commands', { command_id: crypto.randomUUID(), type: 'set_playback_options', payload: change })
      if (!response.ok || (result as CommandResult).status === 'rejected') throw new Error()
      await refresh()
    } catch { setMessage('Impostazione di riproduzione non applicata.') }
    finally { setBusy(false) }
  }

  async function refreshLibrary() {
    setScanning(true); setScanMessage('Aggiornamento della libreria in corso…')
    try {
      const response = await fetch('/api/v1/library/refresh', { method: 'POST' })
      const result = await response.json() as Library
      if (!response.ok) throw new Error(response.status === 409 ? 'scan_busy' : 'scan_failed')
      setLibrary(result)
      setAssets(result.assets)
      if (result.scan.status !== 'running') {
        setScanning(false)
        setScanMessage(`Libreria aggiornata: ${result.scan.scanned} file esaminati.`)
      }
    } catch (error) {
      setScanning(false)
      setScanMessage(error instanceof Error && error.message === 'scan_busy' ? 'È già in corso un aggiornamento della libreria.' : 'Impossibile aggiornare la libreria. Verifica che la cartella sia disponibile.')
    }
  }

  async function cancelLibraryRefresh() {
    try {
      const response = await fetch('/api/v1/library/cancel', { method: 'POST' })
      const result = await response.json() as { status: Library['scan']['status']; scanned: number; code: string | null }
      if (!response.ok) throw new Error()
      setLibrary((current) => current ? { ...current, scan: result } : current)
      setScanning(result.status === 'running')
      setScanMessage(result.status === 'running' ? 'Annullamento dell’aggiornamento in corso…' : 'Aggiornamento della libreria annullato.')
    } catch {
      setScanMessage('Impossibile annullare l’aggiornamento della libreria.')
    }
  }

  async function setReceiver(id: string, change: { volume_percent?: number; muted?: boolean }) {
    setBusy(true)
    try {
      const { response, result } = await postJSON(`/api/v1/receivers/${encodeURIComponent(id)}/control`, change)
      const body = result as { results?: Array<{ status: string; code?: string }> }
      if (!response.ok) throw new Error(explain((body as { detail?: string }).detail))
      const item = body.results?.[0]
      setMessage(item?.status === 'applied' ? 'Controllo ricevitore applicato.' : explain(item?.code))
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
  return (
    <main className="shell">
      <header className="topbar">
        <a className="brand" href="#home" aria-label="SoundHub, pagina iniziale"><span className="brand-mark" aria-hidden="true">S</span><span>SoundHub</span></a>
        <span className="connection" role="status"><span className={`dot ${online ? 'online' : ''}`} />{online ? 'Server connesso' : 'Server non raggiungibile'}</span>
      </header>
      <section className="welcome" id="home">
        <p className="eyebrow">SOUNDHUB · RIPRODUZIONE LOCALE</p>
        <h1>La tua musica,<br />in tutta casa.</h1>
        <p className="intro">Aggiorna la libreria locale e avvia la musica sui ricevitori configurati.</p>
        <section className="library" aria-labelledby="library-title">
          <div className="receiver-heading"><h2 id="library-title">Libreria</h2><span>{assets.length} file</span></div>
          {library?.root && <p className="footnote">Cartella sorgente: <code>{library.root}</code></p>}
          <div className="player-actions"><button className="secondary" disabled={!online || scanning} onClick={() => void refreshLibrary()}>{scanning ? 'Aggiornamento in corso…' : 'Aggiorna libreria'}</button>{scanning && <button className="secondary" disabled={!online} onClick={() => void cancelLibraryRefresh()}>Annulla aggiornamento</button>}</div>
          {!library ? <p className="notice">Libreria non disponibile. Controlla la connessione con il server.</p> : !library.root_available && <p className="notice">La cartella della libreria non è disponibile. Controlla la configurazione sul server.</p>}
          {library && assets.length === 0 && <p className="notice">La libreria è vuota. Aggiungi file audio nella cartella sorgente e aggiorna la libreria.</p>}
          <SavedScenes assets={assets} playlists={playlists} online={Boolean(online)} session={atmosphere ?? undefined} refresh={() => refresh()} />
          {assets.length > 0 && <ul className="receiver-list">{assets.map((asset) => {
              const availability = asset.availability ?? 'available'
              const availabilityText = availability === 'missing' ? 'File mancante nella cartella sorgente' : availability === 'invalid' ? 'Formato audio non valido' : availability === 'changed' ? 'File modificato; aggiorna la libreria' : asset.source_type === 'local' ? 'File locale' : 'File importato'
              const localFolderUnavailable = asset.source_type === 'local' && library?.root_available === false
              return <li className="receiver track" key={asset.id}><div><strong>{asset.name}</strong><p className="footnote">{asset.duration_seconds == null ? 'Durata non disponibile' : formatTime(asset.duration_seconds)} · {localFolderUnavailable ? 'Cartella sorgente non disponibile' : availabilityText}</p></div><div className="player-actions"><button className="secondary" disabled={!online || busy || scanning || localFolderUnavailable || availability !== 'available' || asset.status !== 'ready'} onClick={() => void sendCommand('play_asset', { asset_id: asset.id })}>Play</button><button className="secondary" disabled={!selectedPlaylistId || playlistBusy || availability !== 'available' || asset.status !== 'ready'} onClick={() => editPlaylistEntries((entries) => [...entries, { id: crypto.randomUUID(), asset_id: asset.id }])}>Aggiungi</button></div></li>
            })}</ul>}
          <section className="atmosphere-panel" aria-labelledby="atmosphere-title">
            <div className="receiver-heading"><h2 id="atmosphere-title">Atmosfera</h2><span>{atmosphere?.active_effect_ids.length ?? 0} effetti attivi</span></div>
            {!player?.session ? <p className="notice">Stato audio non disponibile. Collega il motore per usare effetti e ambienti.</p> : <>
              <p className="footnote">Effetti e ambienti si sovrappongono alla musica. I comandi mostrano lo stato del motore, non confermano che l’audio sia udibile.</p>
              <div className="atmosphere-controls">
                <label>Volume generale <span>{Math.round(mix.master_gain * 100)}%</span><input type="range" min="0" max="1" step="0.01" value={mix.master_gain} disabled={!online || atmospherePending.includes('mix-master_gain')} onChange={(event) => setPlayer((current) => current?.session ? { ...current, session: { ...current.session, mix: { ...mix, master_gain: Number(event.target.value) } } } : current)} onPointerUp={(event) => void updateMix('master_gain', Number(event.currentTarget.value))} onKeyUp={(event) => void updateMix('master_gain', Number((event.currentTarget as HTMLInputElement).value))} /></label>
                <label>Musica <span>{Math.round(mix.music_gain * 100)}%</span><input aria-label="Volume musica" type="range" min="0" max="1" step="0.01" value={mix.music_gain} disabled={!online || atmospherePending.includes('mix-music_gain')} onChange={(event) => setPlayer((current) => current?.session ? { ...current, session: { ...current.session, mix: { ...mix, music_gain: Number(event.target.value) } } } : current)} onPointerUp={(event) => void updateMix('music_gain', Number(event.currentTarget.value))} onKeyUp={(event) => void updateMix('music_gain', Number((event.currentTarget as HTMLInputElement).value))} /></label>
                <label>Effetti <span>{Math.round(mix.effects_gain * 100)}%</span><input aria-label="Volume effetti" type="range" min="0" max="1" step="0.01" value={mix.effects_gain} disabled={!online || atmospherePending.includes('mix-effects_gain')} onChange={(event) => setPlayer((current) => current?.session ? { ...current, session: { ...current.session, mix: { ...mix, effects_gain: Number(event.target.value) } } } : current)} onPointerUp={(event) => void updateMix('effects_gain', Number(event.currentTarget.value))} onKeyUp={(event) => void updateMix('effects_gain', Number((event.currentTarget as HTMLInputElement).value))} /></label>
                <label>Ambienti <span>{Math.round(mix.ambience_gain * 100)}%</span><input aria-label="Volume ambienti" type="range" min="0" max="1" step="0.01" value={mix.ambience_gain} disabled={!online || atmospherePending.includes('mix-ambience_gain')} onChange={(event) => setPlayer((current) => current?.session ? { ...current, session: { ...current.session, mix: { ...mix, ambience_gain: Number(event.target.value) } } } : current)} onPointerUp={(event) => void updateMix('ambience_gain', Number(event.currentTarget.value))} onKeyUp={(event) => void updateMix('ambience_gain', Number((event.currentTarget as HTMLInputElement).value))} /></label>
              </div>
              {atmosphere?.mix_error && <p className="notice" role="alert">Errore del motore audio: {codeText[atmosphere.mix_error] ?? 'decodifica o missaggio non riusciti'}.</p>}
              <div className="soundboard-heading"><h3>Effetti sonori</h3><button className="secondary" disabled={!online || (atmosphere?.active_effect_ids.length ?? 0) === 0 || atmospherePending.includes('stop_effects')} onClick={() => void sendAtmosphereCommand('stop_effects', { fade_ms: 150 }, 'stop_effects')}>Ferma effetti</button></div>
              {effectAssets.length === 0 ? <p className="notice">Nessun effetto pronto. Aggiungi file audio di massimo 10 secondi nella cartella sorgente.</p> : <>
                <label className="gain-control">Volume al tocco <span>{Math.round(effectGain * 100)}%</span><input aria-label="Volume dei nuovi effetti" type="range" min="0" max="1" step="0.01" value={effectGain} onChange={(event) => setEffectGain(Number(event.target.value))} /></label>
                <div className="soundboard-grid">{(atmosphere?.bindings?.length ? atmosphere.bindings.map((binding) => ({ asset: assets.find((item) => item.id === binding.asset_id), binding })) : effectAssets.map((asset) => ({ asset, binding: null }))).filter((item): item is { asset: Asset; binding: NonNullable<typeof item.binding> } | { asset: Asset; binding: null } => Boolean(item.asset)).map(({ asset, binding }) => {
                  const pending = atmospherePending.includes(`effect-${binding?.id ?? asset.id}`)
                  const label = binding?.label ?? asset.name
                  return <button className={`sound-tile ${pending ? 'pending' : ''}`} key={binding?.id ?? asset.id} disabled={!online} aria-label={`Riproduci effetto ${label}`} onClick={() => void sendAtmosphereCommand('trigger_effect', { asset_id: asset.id, gain: binding?.gain ?? effectGain }, `effect-${binding?.id ?? asset.id}`)}><span aria-hidden="true">♪</span><strong>{label}</strong><small>{pending ? 'Invio…' : `${formatTime(asset.duration_seconds ?? 0)} · Riproduci`}</small></button>
                })}</div>
              </>}
              <div className="ambience-section">
                <div className="soundboard-heading"><h3>Ambienti in ciclo</h3><span>{activeLayers.length}/2</span></div>
                {activeLayers.length === 0 ? <p className="notice">Nessun ambiente attivo.</p> : <ul className="active-layers">{activeLayers.map((layer) => <li key={layer.id}><span>{assets.find((asset) => asset.id === layer.asset_id)?.name ?? 'File non presente in libreria'}</span><button className="secondary" disabled={!online || atmospherePending.includes(`layer-${layer.id}`)} onClick={() => void sendAtmosphereCommand('stop_ambience', { layer_id: layer.id, fade_ms: 250 }, `layer-${layer.id}`)}>Rimuovi</button></li>)}</ul>}
                {readyAssets.length === 0 ? <p className="notice">Nessun file audio pronto nella libreria.</p> : <div className="add-ambience"><label htmlFor="ambience-select">Aggiungi dalla libreria</label><select id="ambience-select" value={ambienceSelection || readyAssets[0]?.id || ''} onChange={(event) => setAmbienceSelection(event.target.value)}>{readyAssets.map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}</select><label className="gain-control">Volume iniziale <span>{Math.round(ambienceGain * 100)}%</span><input aria-label="Volume iniziale ambiente" type="range" min="0" max="1" step="0.01" value={ambienceGain} onChange={(event) => setAmbienceGain(Number(event.target.value))} /></label><button className="secondary" disabled={!online || activeLayers.length >= 2 || !ambienceSelection && !readyAssets[0]} onClick={() => { const assetId = ambienceSelection || readyAssets[0]?.id; if (assetId) void sendAtmosphereCommand('start_ambience', { asset_id: assetId, gain: ambienceGain }, `ambience-${assetId}`) }}>Aggiungi ambiente</button></div>}
              </div>
              <div className="session-actions"><button className="secondary" disabled={!online || atmospherePending.includes('stop_session')} onClick={() => void sendAtmosphereCommand('stop_session', { fade_ms: 350 }, 'stop_session')}>Ferma tutta la sessione</button></div>
              {atmosphereMessage && <p className="result" role="status">{atmosphereMessage}</p>}
            </>}
          </section>
          <section className="playlist-panel" aria-labelledby="playlists-title">
            <div className="receiver-heading"><h2 id="playlists-title">Playlist</h2><div className="player-actions"><button className="secondary" disabled={playlistBusy} onClick={() => void createPlaylist()}>Nuova playlist</button><button className="secondary" disabled={!selectedPlaylistId || playlistBusy} onClick={() => void deletePlaylist()}>Elimina</button></div></div>
            {playlists.length === 0 ? <p className="notice">Crea una playlist per salvare l’ordine dei brani.</p> : <>
              <label className="playlist-select">Playlist salvate<select value={selectedPlaylistId} onChange={(event) => setSelectedPlaylistId(event.target.value)}>{playlists.map((playlist) => <option key={playlist.id} value={playlist.id}>{playlist.name}</option>)}</select></label>
              {(() => { const selected = playlists.find((item) => item.id === selectedPlaylistId); return selected ? <>
                <div className="playlist-heading"><strong>{selected.name}</strong><button className="secondary" disabled={!online || busy || playlistBusy || selected.entries.length === 0} onClick={() => void playPlaylist()}>Riproduci playlist</button></div>
                {selected.entries.length === 0 ? <p className="notice">Playlist vuota. Aggiungi brani dalla libreria qui sopra.</p> : <ol className="queue-list">{selected.entries.map((entry, index) => {
                  const asset = assets.find((item) => item.id === entry.asset_id)
                  return <li key={entry.id} className="queue-entry"><span className="queue-number">{index + 1}</span><span className="queue-name">{asset?.name ?? 'File non presente in libreria'}</span><button aria-label={`Sposta ${asset?.name ?? 'brano'} in alto`} disabled={playlistBusy || index === 0} onClick={() => editPlaylistEntries((entries) => { const copy = [...entries]; [copy[index - 1], copy[index]] = [copy[index], copy[index - 1]]; return copy })}>↑</button><button aria-label={`Sposta ${asset?.name ?? 'brano'} in basso`} disabled={playlistBusy || index === selected.entries.length - 1} onClick={() => editPlaylistEntries((entries) => { const copy = [...entries]; [copy[index], copy[index + 1]] = [copy[index + 1], copy[index]]; return copy })}>↓</button><button aria-label={`Rimuovi ${asset?.name ?? 'brano'}`} disabled={playlistBusy} onClick={() => editPlaylistEntries((entries) => entries.filter((item) => item.id !== entry.id))}>Rimuovi</button></li>
                })}</ol>}
              </> : null })()}
            </>}
          </section>
          <section className="player" aria-label="Lettore condiviso">
            <div className="player-top"><div><strong>{player?.current_asset_id ? assets.find((asset) => asset.id === player.current_asset_id)?.name ?? 'Traccia in riproduzione' : 'Nessuna traccia'}</strong><p className="footnote">Stato: {playerStatusText(player?.status)} · Uscita PCM: {health?.integrations.audio_output?.status ?? 'non disponibile'}{player?.error ? ` · ${codeText[player.error] ?? 'Errore del lettore'}` : ''}</p></div>
              <div className="transport-controls"><button className="secondary" aria-label="Brano precedente" disabled={!online || busy || !(player?.queue?.length)} onClick={() => void sendCommand('previous_music')}>Precedente</button><button className="secondary" disabled={!online || busy || player?.status !== 'playing'} onClick={() => void sendCommand('pause_music')}>Pausa</button><button className="secondary" disabled={!online || busy || player?.status !== 'paused'} onClick={() => void sendCommand('resume_session')}>Riprendi</button><button className="secondary" aria-label="Brano successivo" disabled={!online || busy || !(player?.queue?.length)} onClick={() => void sendCommand('next_music')}>Successivo</button><button className="secondary" disabled={!online || busy || !player?.current_asset_id} onClick={() => void sendCommand('stop_music')}>Ferma musica</button><button className="secondary" disabled={!online || busy || !player?.current_asset_id} onClick={() => void sendCommand('stop_session', { fade_ms: 0 })}>Ferma tutto</button></div></div>
            <label className="seek-control">Posizione <span>{player?.position_seconds == null ? '—:—' : formatTime(player.position_seconds)}</span><input aria-label="Posizione del brano" type="range" min="0" max={player?.duration_seconds ?? 0} step="1" value={Math.min(player?.position_seconds ?? 0, player?.duration_seconds ?? 0)} disabled={!online || busy || player?.duration_seconds == null || !player.current_asset_id} onChange={(event) => setPlayer((current) => current ? { ...current, position_seconds: Number(event.target.value) } : current)} onPointerUp={(event) => void seek(Number(event.currentTarget.value))} onKeyUp={(event) => void seek(Number(event.currentTarget.value))} /><span>{player?.duration_seconds == null ? 'Durata non disponibile' : formatTime(player.duration_seconds)}</span></label>
            <div className="playback-options"><label>Ripetizione<select value={player?.loop ?? 'off'} disabled={!online || busy} onChange={(event) => void playbackOptions({ loop: event.target.value as 'off' | 'track' | 'playlist' })}><option value="off">Disattivata</option><option value="track">Brano</option><option value="playlist">Playlist</option></select></label><label className="toggle-label"><input type="checkbox" checked={player?.shuffle ?? false} disabled={!online || busy} onChange={(event) => void playbackOptions({ shuffle: event.target.checked })} /> Riproduzione casuale</label><label className="crossfade-control">Dissolvenza tra brani <span>{crossfadeValue}s</span><input type="range" min="0" max="10" step="1" value={crossfadeValue} disabled={!online || busy} onChange={(event) => setCrossfadeValue(Number(event.target.value))} onPointerUp={(event) => void playbackOptions({ crossfade_seconds: Number(event.currentTarget.value) })} onKeyUp={(event) => void playbackOptions({ crossfade_seconds: Number(event.currentTarget.value) })} /></label></div>
            <p className="footnote">Lo stato del comando non conferma da solo che l’audio sia udibile.</p>
          </section>
          {(message || scanMessage) && <p className="result" role="status">{scanMessage || message}</p>}
          <p className="footnote">Il comando applicato non conferma da solo che l’audio sia udibile.</p>
        </section>
        <section className="receivers" aria-labelledby="receivers-title">
          <div className="receiver-heading"><h2 id="receivers-title">Ricevitori</h2><span>{receivers?.devices.length ?? 0}</span></div>
          {!receivers || receivers.status !== 'ready' ? <p className="notice">{explain(receivers?.code ?? 'not_configured')}</p> : receivers.devices.length === 0 ? <p className="notice">Nessun ricevitore trovato.</p> : <ul className="receiver-list">
            {receivers.devices.map((device) => <li className="receiver" key={device.id}>
              <div className="receiver-title"><span className={`dot ${device.connected ? 'online' : ''}`} /><strong>{device.title}</strong><span>{device.connected ? 'Online' : 'Offline'}</span></div>
              {device.capabilities.volume && <label>Volume ricevitore <input key={`${device.id}:${device.volume_percent}`} type="range" min="0" max="100" defaultValue={device.volume_percent ?? 0} disabled={!device.connected || busy} onPointerUp={(event) => void setReceiver(device.id, { volume_percent: Number(event.currentTarget.value) })} onKeyUp={(event) => void setReceiver(device.id, { volume_percent: Number(event.currentTarget.value) })} /><span>{device.volume_percent ?? '—'}%</span></label>}
              {device.capabilities.mute && <button className="secondary" disabled={!device.connected || busy} onClick={() => void setReceiver(device.id, { muted: !device.muted })}>{device.muted ? 'Riattiva audio' : 'Disattiva audio'}</button>}
            </li>)}
          </ul>}
          <p className="footnote">Lo stato del comando non conferma che l’audio sia udibile.</p>
        </section>
        <p className="security-note">Controllo locale in sviluppo, limitato a questa origine. Non esporre il server su una rete pubblica.</p>
      </section>
    </main>
  )
}
