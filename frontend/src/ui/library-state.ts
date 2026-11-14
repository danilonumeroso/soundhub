export type Asset = { id: string; name: string; duration_seconds: number | null; status: string; source_type?: 'imported' | 'local'; availability?: 'available' | 'missing' | 'invalid' | 'changed' }
export type Scan = { status: 'idle' | 'running' | 'completed' | 'cancelled' | 'failed'; scanned: number; code: string | null }
export type Library = { root: string; root_available: boolean; upload_enabled: false; scan: Scan; assets: Asset[]; loudness_pending?: number }

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

export function readScan(value: unknown): Scan {
  if (!record(value) || !['idle', 'running', 'completed', 'cancelled', 'failed'].includes(String(value.status)) || typeof value.scanned !== 'number' || !Number.isFinite(value.scanned) || !(value.code === null || typeof value.code === 'string')) throw new Error('invalid_scan_response')
  return value as Scan
}

export function readLibrary(value: unknown): Library {
  if (!record(value) || typeof value.root !== 'string' || typeof value.root_available !== 'boolean' || value.upload_enabled !== false || !Array.isArray(value.assets) || !value.assets.every((asset) => record(asset) && typeof asset.id === 'string' && typeof asset.name === 'string' && typeof asset.status === 'string' && (asset.duration_seconds === null || typeof asset.duration_seconds === 'number'))) throw new Error('invalid_library_response')
  return { ...value, scan: readScan(value.scan) } as Library
}

// Scan commands return only progress; the catalog comes from GET /library.
export function applyScan(library: Library | null, scan: Scan): Library | null {
  return library ? { ...library, scan } : null
}

export function scanMessage(scan: Scan): string {
  return scan.status === 'completed' ? `Libreria aggiornata: ${scan.scanned} file esaminati.` : scan.status === 'failed' ? 'Aggiornamento della libreria non riuscito.' : scan.status === 'cancelled' ? 'Aggiornamento della libreria annullato.' : scan.status === 'running' ? 'Aggiornamento della libreria in corso…' : ''
}
