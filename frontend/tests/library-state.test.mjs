import assert from 'node:assert/strict'
import test from 'node:test'
import { applyScan, readLibrary, readScan, scanMessage } from '../src/ui/library-state.ts'

const asset = { id: 'track', name: 'Track', duration_seconds: 12, status: 'ready' }
const library = { root: '/music', root_available: true, upload_enabled: false, scan: { status: 'idle', scanned: 0, code: null }, assets: [asset] }

test('refresh and cancel scan responses preserve the loaded catalog', () => {
  const loaded = readLibrary(library)
  const scanning = applyScan(loaded, readScan({ status: 'running', scanned: 0, code: null }))
  assert.equal(scanning.assets, loaded.assets)
  assert.equal(scanning.assets.filter((item) => item.status === 'ready').length, 1)
  const cancelled = applyScan(scanning, readScan({ status: 'cancelled', scanned: 1, code: null }))
  assert.equal(cancelled.assets, loaded.assets)
  assert.equal(cancelled.root, '/music')
  assert.equal(applyScan(null, cancelled.scan), null)
})

test('a scan response cannot be used as a library snapshot', () => {
  assert.throws(() => readLibrary({ status: 'running', scanned: 0, code: null }), /invalid_library_response/)
  assert.throws(() => readLibrary({ ...library, assets: undefined }), /invalid_library_response/)
  assert.throws(() => readScan({ status: 'unknown', scanned: 0, code: null }), /invalid_scan_response/)
  assert.throws(() => readScan({ status: 'running', scanned: 0 }), /invalid_scan_response/)
})

test('completion snapshots replace assets and failed scans never report success', () => {
  const completed = readLibrary({ ...library, assets: [], scan: { status: 'completed', scanned: 1, code: null } })
  assert.deepEqual(completed.assets, [])
  assert.match(scanMessage(completed.scan), /1 file esaminati/)
  assert.match(scanMessage({ status: 'failed', scanned: 0, code: 'library_root_unavailable' }), /non riuscito/)
})
