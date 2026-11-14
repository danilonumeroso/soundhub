import { useEffect, useMemo, useState } from 'react'
import { coverStyle } from './icons'
import { uuid } from './uuid'

type Asset = { id: string; name: string; status: string; duration_seconds: number | null; availability?: string }
type Playlist = { id: string; name: string }
type SceneMusic = { source_kind: 'asset' | 'playlist'; source_id: string; gain: number; loop: boolean; loop_mode?: 'off' | 'track' | 'playlist'; shuffle: boolean; crossfade_seconds: number }
type SceneLayer = { id: string; asset_id: string; role: 'ambience'; gain: number; loop: true; fade_in_ms: number; fade_out_ms: number }
type SceneBinding = { id: string; asset_id: string; label: string; gain: number; retrigger: 'overlap' }
type Mix = { master_gain: number; music_gain: number; effects_gain: number; ambience_gain: number }
type Scene = { id: string; title: string; tags: string[]; music: SceneMusic | null; layers: SceneLayer[]; bindings: SceneBinding[]; mix: Mix; transition_ms: number; receiver_overrides: [] }
type Session = { selected_scene_id?: string | null; dirty?: boolean; pending_scene_command_id?: string | null }

const emptyMix = (): Mix => ({ master_gain: 1, music_gain: 1, effects_gain: 1, ambience_gain: 1 })
const sceneErrors: Record<string, string> = { scene_superseded: 'La richiesta è stata sostituita da una scena più recente.', asset_not_ready: 'Un file della scena non è pronto.', asset_unavailable: 'Un file della scena non è disponibile.', empty_playlist: 'La playlist scelta è vuota.', engine_unavailable: 'Il motore audio non è raggiungibile.', outcome_unknown: 'Non è possibile verificare l’esito del comando.', invalid_payload: 'La scena contiene impostazioni non valide.' }
const initialScene = (): Omit<Scene, 'id'> => ({ title: '', tags: [], music: null, layers: [], bindings: [], mix: emptyMix(), transition_ms: 1500, receiver_overrides: [] })
const available = (asset: Asset) => asset.status === 'ready' && (asset.availability ?? 'available') === 'available'
const makeId = () => uuid()

export default function SavedScenes({ assets, playlists, online, session, refresh }: { assets: Asset[]; playlists: Playlist[]; online: boolean; session?: Session; refresh: () => Promise<void> }) {
  const [scenes, setScenes] = useState<Scene[]>([])
  const [selectedId, setSelectedId] = useState('')
  const [draft, setDraft] = useState<Omit<Scene, 'id'>>(initialScene)
  const [editing, setEditing] = useState(false)
  const [editingSceneId, setEditingSceneId] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [scenesLoaded, setScenesLoaded] = useState(false)
  useEffect(() => { if (!message) return; const timer = window.setTimeout(() => setMessage(''), 7000); return () => window.clearTimeout(timer) }, [message])
  const readyAssets = useMemo(() => assets.filter(available), [assets])
  const effectAssets = readyAssets.filter((asset) => asset.duration_seconds != null && asset.duration_seconds <= 10)
  const selected = scenes.find((scene) => scene.id === selectedId)
  const musicAssets = readyAssets

  async function loadScenes() {
    try {
      const response = await fetch('/api/v1/scenes')
      if (!response.ok) throw new Error()
      const body = await response.json() as { scenes?: Scene[] }
      const next = body.scenes ?? []
      setScenes(next)
      setSelectedId((current) => next.some((scene) => scene.id === current) ? current : next[0]?.id ?? '')
      setScenesLoaded(true)
    } catch { setScenesLoaded(true); setMessage('Impossibile caricare le scene salvate.') }
  }
  useEffect(() => { void loadScenes() }, [])

  function startNew() { setDraft(initialScene()); setEditingSceneId(null); setEditing(true); setMessage('Nuova scena: le modifiche diventano persistenti solo dopo il salvataggio.') }
  function editSelected() { if (selected) { const { id: _id, ...copy } = structuredClone(selected); if (copy.music && !copy.music.loop_mode) copy.music.loop_mode = copy.music.loop ? (copy.music.source_kind === 'playlist' ? 'playlist' : 'track') : 'off'; setDraft(copy); setEditingSceneId(selected.id); setEditing(true); setMessage('Modifica della definizione salvata. La sessione attiva non cambia.') } }
  function patchDraft(change: Partial<Omit<Scene, 'id'>>) { setDraft((current) => ({ ...current, ...change })) }
  async function saveDefinition() {
    const title = draft.title.trim()
    if (!title) { setMessage('Inserisci il nome della scena.'); return }
    setBusy(true); setMessage('Salvataggio della scena…')
    try {
      const method = editingSceneId ? 'PUT' : 'POST'
      const path = method === 'PUT' ? `/api/v1/scenes/${encodeURIComponent(editingSceneId!)}` : '/api/v1/scenes'
      const response = await fetch(path, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...draft, title, tags: draft.tags.map((tag) => tag.trim()).filter(Boolean) }) })
      if (!response.ok) throw new Error()
      const saved = await response.json() as Scene
      await loadScenes(); setSelectedId(saved.id); setEditing(false); setMessage('Scena salvata. La sessione attiva non è stata modificata.')
    } catch { setMessage('Impossibile salvare la scena. Verifica i file scelti e riprova.') }
    finally { setBusy(false) }
  }
  async function saveSessionAs() {
    const title = window.prompt('Nome della nuova scena')?.trim()
    if (!title) return
    setBusy(true); setMessage('Salvataggio esplicito della sessione come nuova scena…')
    try {
      const response = await fetch('/api/v1/scenes/save-session', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title, tags: [] }) })
      if (!response.ok) throw new Error()
      const saved = await response.json() as Scene
      await loadScenes(); setSelectedId(saved.id); setMessage('Sessione salvata come nuova scena.')
    } catch { setMessage('Impossibile salvare la sessione come scena.') }
    finally { setBusy(false) }
  }
  async function duplicate() {
    if (!selected) return
    const { id: _id, ...copy } = structuredClone(selected)
    const title = window.prompt('Nome della copia', `${selected.title} — copia`)?.trim()
    if (!title) return
    setBusy(true); setMessage('Creazione della copia…')
    try {
      const response = await fetch('/api/v1/scenes', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...copy, title }) })
      if (!response.ok) throw new Error()
      const saved = await response.json() as Scene
      await loadScenes(); setSelectedId(saved.id); setMessage('Copia della scena creata.')
    } catch { setMessage('Impossibile duplicare la scena.') }
    finally { setBusy(false) }
  }
  async function remove() {
    if (!selected || !window.confirm(`Eliminare la scena «${selected.title}»?`)) return
    setBusy(true); setMessage('Eliminazione della scena…')
    try { const response = await fetch(`/api/v1/scenes/${encodeURIComponent(selected.id)}`, { method: 'DELETE' }); if (!response.ok) throw new Error(); setSelectedId(''); await loadScenes(); setMessage('Scena eliminata.') }
    catch { setMessage('Impossibile eliminare la scena.') }
    finally { setBusy(false) }
  }
  async function activate() {
    if (!selected) return
    setBusy(true); setMessage('Preparazione della scena richiesta…')
    try {
      const response = await fetch(`/api/v1/scenes/${encodeURIComponent(selected.id)}/activate`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
      const result = await response.json() as { status?: string; code?: string }
      if (!response.ok || ['rejected', 'failed', 'uncertain'].includes(result.status ?? '')) throw new Error(result.code ?? 'errore')
      setMessage(result.status === 'applied' ? 'Scena applicata dal motore. Questo stato non conferma l’audio udibile.' : 'Preparazione accettata; verifica dello stato in corso…')
      await refresh()
    } catch (error) { const code = error instanceof Error ? error.message : ''; setMessage(`Attivazione non completata${code && code !== 'errore' ? `: ${sceneErrors[code] ?? 'verifica i file e le impostazioni della scena.'}` : '.'}`) }
    finally { setBusy(false) }
  }
  function addLayer() { if (!readyAssets[0] || draft.layers.length >= 2) return; patchDraft({ layers: [...draft.layers, { id: makeId(), asset_id: readyAssets[0].id, role: 'ambience', gain: 0.7, loop: true, fade_in_ms: 0, fade_out_ms: 0 }] }) }
  function addBinding() { if (!effectAssets[0] || draft.bindings.length >= 8) return; const asset = effectAssets[0]; patchDraft({ bindings: [...draft.bindings, { id: makeId(), asset_id: asset.id, label: asset.name, gain: 0.8, retrigger: 'overlap' }] }) }
  const assetName = (id: string) => assets.find((asset) => asset.id === id)?.name ?? 'File non disponibile'

  return <section className="section scenes-panel" id="scenes" aria-labelledby="scenes-title">
    <div className="section-heading"><h2 id="scenes-title">Scene</h2><span className="muted">{scenes.length} salvate</span></div>
    {session?.dirty && <p className="scene-dirty" role="status">La sessione attiva è diversa dalla scena salvata. Salvala esplicitamente per conservarla.</p>}
    {session?.pending_scene_command_id && <p className="notice" role="status">Preparazione della scena in corso…</p>}
    <div className="scene-actions"><button className="secondary" disabled={!online || busy} onClick={startNew}>Nuova scena</button><button className="secondary" disabled={!online || busy || !session} onClick={() => void saveSessionAs()}>Salva come nuova scena</button></div>
    {!scenesLoaded ? <p className="notice">Caricamento delle scene…</p> : scenes.length === 0 ? <p className="notice">Non ci sono scene salvate. Crea una scena oppure salva la sessione attuale.</p> : <div className="scene-grid">{scenes.map((scene) => <button key={scene.id} className="scene-card" aria-pressed={scene.id === selectedId} onClick={() => { setSelectedId(scene.id); setEditing(false) }}><span className="scene-cover" aria-hidden="true" style={coverStyle(scene.id)} /><span className="scene-card-text"><strong>{scene.title}</strong><span className="muted small">{scene.music ? (scene.music.source_kind === 'playlist' ? 'Playlist' : 'Brano singolo') : 'Senza musica'} · {scene.layers.length} ambienti · {scene.bindings.length} effetti</span></span>{session?.selected_scene_id === scene.id && <span className="scene-active">In corso</span>}</button>)}</div>}
    {selected && !editing && <>
      <div className="scene-summary"><div><strong>{selected.title}</strong>{session?.selected_scene_id === selected.id && <span className="scene-active">Attiva</span>}<p className="footnote">{selected.tags.length ? selected.tags.join(' · ') : 'Nessun tag'} · dissolvenza {selected.transition_ms / 1000}s</p><p className="footnote">{selected.music ? `Musica: ${selected.music.source_kind === 'asset' ? assetName(selected.music.source_id) : playlists.find((item) => item.id === selected.music?.source_id)?.name ?? 'Playlist non disponibile'}` : 'Nessuna sorgente musicale'} · {selected.layers.length} ambienti · {selected.bindings.length} effetti disponibili</p></div></div>
      <div className="scene-actions"><button className="action" disabled={!online || busy} onClick={() => void activate()}>Attiva scena</button><button className="secondary" disabled={busy} onClick={editSelected}>Modifica</button><button className="secondary" disabled={busy} onClick={() => void duplicate()}>Duplica</button><button className="secondary" disabled={busy} onClick={() => void remove()}>Elimina</button></div>
    </>}
    {editing && <div className="scene-editor">
      <label>Nome<input value={draft.title} onChange={(event) => patchDraft({ title: event.target.value })} maxLength={120} /></label>
      <label>Tag separati da virgola<input value={draft.tags.join(', ')} onChange={(event) => patchDraft({ tags: event.target.value.split(',').map((tag) => tag.trim()).filter(Boolean) })} /></label>
      <label>Musica<select value={draft.music ? `${draft.music.source_kind}:${draft.music.source_id}` : ''} onChange={(event) => { const [kind, id] = event.target.value.split(':'); patchDraft({ music: kind && id ? { source_kind: kind as 'asset' | 'playlist', source_id: id, gain: 1, loop: false, shuffle: false, crossfade_seconds: 0 } : null }) }}><option value="">Nessuna</option><optgroup label="Brani">{musicAssets.map((asset) => <option key={asset.id} value={`asset:${asset.id}`}>{asset.name}</option>)}</optgroup><optgroup label="Playlist">{playlists.map((playlist) => <option key={playlist.id} value={`playlist:${playlist.id}`}>{playlist.name}</option>)}</optgroup></select></label>
      {draft.music && <>
        <Gain label="Volume musica" value={draft.music.gain} onChange={(gain) => patchDraft({ music: { ...draft.music!, gain } })} />
        <label>Ripetizione<select value={draft.music.loop_mode ?? (draft.music.loop ? (draft.music.source_kind === 'playlist' ? 'playlist' : 'track') : 'off')} onChange={(event) => { const loop_mode = event.target.value as 'off' | 'track' | 'playlist'; patchDraft({ music: { ...draft.music!, loop_mode, loop: loop_mode !== 'off' } }) }}><option value="off">Disattivata</option><option value="track">Brano</option>{draft.music.source_kind === 'playlist' && <option value="playlist">Playlist</option>}</select></label>
        {draft.music.source_kind === 'playlist' && <label className="scene-check"><input type="checkbox" checked={draft.music.shuffle} onChange={(event) => patchDraft({ music: { ...draft.music!, shuffle: event.target.checked } })} /> Ordine casuale</label>}
        <label>Dissolvenza tra brani: {draft.music.crossfade_seconds}s<input type="range" min="0" max="10" step="1" value={draft.music.crossfade_seconds} onChange={(event) => patchDraft({ music: { ...draft.music!, crossfade_seconds: Number(event.target.value) } })} /></label>
      </>}
      <div className="scene-subsection"><div className="soundboard-heading"><h3>Ambienti</h3><button className="secondary" disabled={draft.layers.length >= 2 || !readyAssets.length} onClick={addLayer}>Aggiungi ambiente</button></div>
        {draft.layers.map((layer) => <div className="scene-item" key={layer.id}><select aria-label="File ambiente" value={layer.asset_id} onChange={(event) => patchDraft({ layers: draft.layers.map((item) => item.id === layer.id ? { ...item, asset_id: event.target.value } : item) })}>{readyAssets.map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}</select><p className="footnote">Ripetizione continua · dissolvenze del livello non configurabili nel contratto corrente</p><Gain label={`Volume ${assetName(layer.asset_id)}`} value={layer.gain} onChange={(gain) => patchDraft({ layers: draft.layers.map((item) => item.id === layer.id ? { ...item, gain } : item) })} /><button className="secondary" onClick={() => patchDraft({ layers: draft.layers.filter((item) => item.id !== layer.id) })}>Rimuovi</button></div>)}
      </div>
      <div className="scene-subsection"><div className="soundboard-heading"><h3>Effetti rapidi</h3><button className="secondary" disabled={draft.bindings.length >= 8 || !effectAssets.length} onClick={addBinding}>Aggiungi effetto</button></div>
        {draft.bindings.map((binding) => <div className="scene-item" key={binding.id}><select aria-label="File effetto" value={binding.asset_id} onChange={(event) => { const asset = assets.find((item) => item.id === event.target.value); patchDraft({ bindings: draft.bindings.map((item) => item.id === binding.id ? { ...item, asset_id: event.target.value, label: asset?.name ?? item.label } : item) }) }}>{effectAssets.map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}</select><label>Etichetta<input value={binding.label} onChange={(event) => patchDraft({ bindings: draft.bindings.map((item) => item.id === binding.id ? { ...item, label: event.target.value } : item) })} /></label><Gain label={`Volume ${binding.label}`} value={binding.gain} onChange={(gain) => patchDraft({ bindings: draft.bindings.map((item) => item.id === binding.id ? { ...item, gain } : item) })} /><button className="secondary" onClick={() => patchDraft({ bindings: draft.bindings.filter((item) => item.id !== binding.id) })}>Rimuovi</button></div>)}
      </div>
      <div className="scene-subsection"><h3>Missaggio</h3><div className="scene-gains">{(['master_gain', 'music_gain', 'effects_gain', 'ambience_gain'] as const).map((key) => <Gain key={key} label={{ master_gain: 'Volume generale', music_gain: 'Musica', effects_gain: 'Effetti', ambience_gain: 'Ambienti' }[key]} value={draft.mix[key]} onChange={(value) => patchDraft({ mix: { ...draft.mix, [key]: value } })} />)}</div></div>
      <label>Dissolvenza all’attivazione: {draft.transition_ms / 1000}s<input type="range" min="0" max="10000" step="250" value={draft.transition_ms} onChange={(event) => patchDraft({ transition_ms: Number(event.target.value) })} /></label>
      <div className="scene-actions"><button className="action" disabled={!online || busy} onClick={() => void saveDefinition()}>Salva definizione</button><button className="secondary" disabled={busy} onClick={() => { setEditing(false); setMessage('Modifiche annullate.') }}>Annulla</button></div>
    </div>}
    {message && <p className="result" role="status">{message}</p>}
    <p className="footnote">Lo stato «applicata» indica il motore audio; non conferma che l’audio sia udibile.</p>
  </section>
}

function Gain({ label, value, onChange }: { label: string; value: number; onChange: (value: number) => void }) {
  return <label className="gain-control">{label}<span>{Math.round(value * 100)}%</span><input type="range" min="0" max="1" step="0.01" value={value} onChange={(event) => onChange(Number(event.target.value))} /></label>
}
