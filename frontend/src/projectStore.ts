import type {Config, Obstacle, Panel, Objective, ProjectEvidence} from './studioTypes'
import {accountIdentity, draftKey} from './draftOwner'
import {readEvidence} from './services/evidenceStore'

export type ProjectStatus = 'draft' | 'quoted' | 'signed' | 'installed' | 'lost'
export type ProjectSummary = {
  panels?: number
  kwp?: number
  kwh_year?: number
  cost_vnd?: number
  roof_m2?: number
  payback_years?: number | null
  step?: string
}
export type StoredDraft = {
  config: Config
  obstacles: Obstacle[]
  panel: Panel
  sample: boolean
  objective?: Objective
  design?: unknown
  evidence?: ProjectEvidence | null
}
export type Project = {
  id: string
  name: string
  place: string
  status: ProjectStatus
  archived: boolean
  created_at: number
  updated_at: number
  summary: ProjectSummary
  thumb: string | null
  draft: StoredDraft | null
  revision: number
  sync: 'local' | 'synced' | 'dirty' | 'conflict'
  sync_error?: string
}
export type Shelf = {
  all(owner: string): Promise<Project[]>
  get(owner: string, id: string): Promise<Project | null>
  put(owner: string, project: Project): Promise<void>
  delete(owner: string, id: string): Promise<void>
}
export type CreateProjectInput = {
  name: string
  place?: string
  draft: StoredDraft
  id?: string
}
export type ProjectPatch = Partial<Pick<Project, 'name' | 'place' | 'status' | 'summary' | 'thumb' | 'draft' | 'archived'>>
export type ProjectStoreOptions = {
  shelf?: Shelf
  call?: typeof fetch
  identity?: () => string
  now?: () => number
  uuid?: () => string
  delay?: number
  retryDelays?: number[]
  onlineTarget?: Pick<EventTarget, 'addEventListener' | 'removeEventListener'> | null
}
export type ProjectStore = {
  listProjects(): Promise<Project[]>
  openProject(id: string): Promise<Project | null>
  createProject(input: CreateProjectInput): Promise<Project>
  saveProject(id: string, patch: ProjectPatch): Promise<Project>
  duplicateProject(id: string): Promise<Project>
  removeProject(id: string): Promise<void>
  importOldDraft(): Promise<Project | null>
  syncProjects(): Promise<void>
  flushProjects(): Promise<void>
  adoptGuestProjects(): Promise<number>
  onProjectsChange(fn: () => void): () => void
}

type StoredRecord = Project & {_owner: string}
type ServerProject = {
  id: string
  name: string
  place?: string
  status?: ProjectStatus
  archived?: boolean
  created_at?: number
  updated_at?: number
  summary?: ProjectSummary
  thumb?: string | null
  draft?: StoredDraft | null
  revision?: number
}

const DB_NAME = 'solaropt-projects-v1'
const STORE_NAME = 'projects'
const CHANNEL_NAME = 'solaropt-projects-v1'
const DEFAULT_DELAY_MS = 1500
const DEFAULT_RETRY_DELAYS_MS = [5_000, 20_000, 60_000]
const DUPLICATE_SUFFIX = ' · bản sao'
const CONFLICT_SUFFIX = ' · bản trên máy này'

function apiBase(): string {
  return (import.meta as {env?: {VITE_API_BASE?: string}}).env?.VITE_API_BASE || ''
}

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1)
    req.onupgradeneeded = () => {
      const db = req.result
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        const store = db.createObjectStore(STORE_NAME, {keyPath: ['_owner', 'id']})
        store.createIndex('by_owner', '_owner', {unique: false})
      }
    }
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
    req.onblocked = () => reject(new Error('Kho dự án đang bị khóa bởi cửa sổ khác.'))
  })
}

function stripOwner(record: StoredRecord | undefined): Project | null {
  if (!record) return null
  const {_owner: _, ...project} = record
  return project
}

function createIndexedDbShelf(): Shelf {
  return {
    async all(owner: string): Promise<Project[]> {
      const db = await openDb()
      try {
        return await new Promise((resolve, reject) => {
          const tx = db.transaction(STORE_NAME, 'readonly')
          const req = tx.objectStore(STORE_NAME).index('by_owner').getAll(IDBKeyRange.only(owner))
          req.onsuccess = () => resolve((req.result as StoredRecord[]).map(r => stripOwner(r)!))
          req.onerror = () => reject(req.error)
        })
      } finally {
        db.close()
      }
    },
    async get(owner: string, id: string): Promise<Project | null> {
      const db = await openDb()
      try {
        return await new Promise((resolve, reject) => {
          const tx = db.transaction(STORE_NAME, 'readonly')
          const req = tx.objectStore(STORE_NAME).get([owner, id])
          req.onsuccess = () => resolve(stripOwner(req.result as StoredRecord | undefined))
          req.onerror = () => reject(req.error)
        })
      } finally {
        db.close()
      }
    },
    async put(owner: string, project: Project): Promise<void> {
      const db = await openDb()
      try {
        await new Promise<void>((resolve, reject) => {
          const tx = db.transaction(STORE_NAME, 'readwrite')
          tx.objectStore(STORE_NAME).put({...project, _owner: owner})
          tx.oncomplete = () => resolve()
          tx.onerror = () => reject(tx.error)
          tx.onabort = () => reject(tx.error || new Error('Không lưu được dự án trên máy này.'))
        })
      } finally {
        db.close()
      }
    },
    async delete(owner: string, id: string): Promise<void> {
      const db = await openDb()
      try {
        await new Promise<void>((resolve, reject) => {
          const tx = db.transaction(STORE_NAME, 'readwrite')
          tx.objectStore(STORE_NAME).delete([owner, id])
          tx.oncomplete = () => resolve()
          tx.onerror = () => reject(tx.error)
          tx.onabort = () => reject(tx.error || new Error('Không xóa được dự án trên máy này.'))
        })
      } finally {
        db.close()
      }
    },
  }
}

function appendSuffix(name: string, suffix: string): string {
  const base = name.trim() || 'Dự án'
  if (base.endsWith(suffix)) return base.slice(0, 80)
  const maxBase = 80 - suffix.length
  return `${base.slice(0, maxBase).trimEnd()}${suffix}`
}

function normalizeName(name: string): string {
  const trimmed = name.trim()
  if (!trimmed) throw new Error('Tên dự án không được để trống.')
  if (trimmed.length > 80) throw new Error('Tên dự án tối đa 80 ký tự.')
  return trimmed
}

function finiteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function polygonArea(points: unknown): number | null {
  if (!Array.isArray(points) || points.length < 3) return null
  let sum = 0
  for (let i = 0; i < points.length; i++) {
    const a = points[i] as {x?: unknown; y?: unknown} | null | undefined
    const b = points[(i + 1) % points.length] as {x?: unknown; y?: unknown} | null | undefined
    const ax = finiteNumber(a?.x)
    const ay = finiteNumber(a?.y)
    const bx = finiteNumber(b?.x)
    const by = finiteNumber(b?.y)
    if (ax === null || ay === null || bx === null || by === null) return null
    sum += ax * by - bx * ay
  }
  const area = Math.abs(sum) / 2
  return area > 0 ? area : null
}

export function deriveSummary(draft: StoredDraft): ProjectSummary {
  const summary: ProjectSummary = {}
  const polyArea = polygonArea(draft.config?.roof_polygon)
  if (polyArea !== null) {
    summary.roof_m2 = Math.round(polyArea * 10) / 10
  } else {
    const w = finiteNumber(draft.config?.roof_width_m)
    const h = finiteNumber(draft.config?.roof_height_m)
    if (w !== null && h !== null && w > 0 && h > 0) summary.roof_m2 = Math.round(w * h * 10) / 10
  }
  const metrics = (draft.design as {metrics?: Record<string, unknown>} | null | undefined)?.metrics
  if (metrics && typeof metrics === 'object') {
    const panels = finiteNumber(metrics.panel_count)
    const kwp = finiteNumber(metrics.peak_power_kwp)
    const kwh = finiteNumber(metrics.annual_energy_kwh)
    const cost = finiteNumber(metrics.estimated_cost_vnd)
    if (panels !== null) summary.panels = panels
    if (kwp !== null) summary.kwp = kwp
    if (kwh !== null) summary.kwh_year = kwh
    if (cost !== null) summary.cost_vnd = cost
  }
  return summary
}

function sortKeys(value: unknown): unknown {
  if (value === null || typeof value !== 'object') return value
  const maybeJson = value as {toJSON?: unknown}
  if (typeof maybeJson.toJSON === 'function') {
    return sortKeys((maybeJson as {toJSON(): unknown}).toJSON())
  }
  if (Array.isArray(value)) {
    return value.map(item => (item === undefined ? null : sortKeys(item)))
  }
  const obj = value as Record<string, unknown>
  const sorted: Record<string, unknown> = {}
  for (const key of Object.keys(obj).sort()) {
    const v = obj[key]
    if (v !== undefined) sorted[key] = sortKeys(v)
  }
  return sorted
}

function canonicalJson(value: unknown): string {
  return JSON.stringify(sortKeys(value)) ?? 'null'
}

function projectContentKey(p: Pick<Project, 'name' | 'place' | 'status' | 'archived' | 'summary' | 'thumb' | 'draft'>): string {
  return canonicalJson({
    name: p.name,
    place: p.place,
    status: p.status,
    archived: Boolean(p.archived),
    summary: p.summary ?? {},
    thumb: p.thumb ?? null,
    draft: p.draft ?? null,
  })
}

function sameSentPayload(
  sent: Pick<Project, 'name' | 'place' | 'status' | 'archived' | 'draft'>,
  remote: Pick<Project, 'name' | 'place' | 'status' | 'archived' | 'draft'>,
): boolean {
  const metaMatch =
    canonicalJson({
      name: sent.name,
      place: sent.place,
      status: sent.status,
      archived: Boolean(sent.archived),
    }) ===
    canonicalJson({
      name: remote.name,
      place: remote.place,
      status: remote.status,
      archived: Boolean(remote.archived),
    })
  if (!metaMatch) return false
  if (sent.draft === null) return true
  return canonicalJson(sent.draft) === canonicalJson(remote.draft)
}

function isTransientStatus(status: number): boolean {
  return status >= 500 || status === 408 || status === 429
}

async function readErrorDetail(res: Response): Promise<string> {
  try {
    const data = (await res.json()) as {detail?: unknown}
    if (typeof data?.detail === 'string' && data.detail.trim()) return data.detail.trim()
    if (Array.isArray(data?.detail) && data.detail.length > 0) {
      const first = data.detail[0] as {msg?: unknown} | string | undefined
      if (typeof first === 'string' && first.trim()) return first.trim()
      if (typeof first === 'object' && typeof first.msg === 'string' && first.msg.trim()) return first.msg.trim()
    }
  } catch {
    // Non-JSON error body; fall through to default Vietnamese message.
  }
  if (res.status === 413) return 'Dữ liệu dự án quá lớn, không thể đồng bộ lên máy chủ.'
  if (res.status === 409) return 'Không thể lưu dự án do xung đột hoặc đã đạt giới hạn.'
  if (res.status === 422) return 'Dữ liệu dự án không hợp lệ.'
  if (res.status === 401) return 'Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.'
  if (res.status === 403) return 'Bạn không có quyền thực hiện thao tác này.'
  if (res.status === 404) return 'Không tìm thấy dự án trên máy chủ.'
  return `Không đồng bộ được dự án (lỗi ${res.status}).`
}

function fromServer(raw: ServerProject, sync: Project['sync'] = 'synced'): Project {
  return {
    id: raw.id,
    name: raw.name,
    place: raw.place ?? '',
    status: raw.status ?? 'draft',
    archived: Boolean(raw.archived),
    created_at: Number(raw.created_at) || 0,
    updated_at: Number(raw.updated_at) || 0,
    summary: raw.summary && typeof raw.summary === 'object' ? raw.summary : {},
    thumb: raw.thumb ?? null,
    draft: raw.draft ?? null,
    revision: Number(raw.revision) || 1,
    sync,
  }
}

function cloneValue<T>(value: T): T {
  return typeof structuredClone === 'function' ? structuredClone(value) : JSON.parse(JSON.stringify(value))
}

function defaultUuid(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, c => {
    const r = (Math.random() * 16) | 0
    return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16)
  })
}

function legacyDraftKey(owner: string): string {
  if (owner === accountIdentity()) return draftKey()
  return owner === 'guest' ? 'solaropt-studio-v2' : `solaropt-studio-v2-user-${owner}`
}

function isRemoteNewer(remote: Pick<Project, 'revision' | 'updated_at'>, local: Pick<Project, 'revision' | 'updated_at'>): boolean {
  if (remote.revision !== local.revision) return remote.revision > local.revision
  return remote.updated_at > local.updated_at
}

export function createProjectStore(opts: ProjectStoreOptions = {}): ProjectStore {
  const shelf = opts.shelf ?? createIndexedDbShelf()
  const call: typeof fetch = opts.call ?? ((input, init) => fetch(input, init))
  const identity = opts.identity ?? accountIdentity
  const rawNow = opts.now ?? (() => Math.floor(Date.now() / 1000))
  const uuid = opts.uuid ?? defaultUuid
  const delay = opts.delay ?? DEFAULT_DELAY_MS
  const retryDelays = opts.retryDelays && opts.retryDelays.length > 0 ? opts.retryDelays : DEFAULT_RETRY_DELAYS_MS

  const itemLocks = new Map<string, Promise<void>>()
  const timers = new Map<string, ReturnType<typeof setTimeout>>()
  const retryAttempts = new Map<string, number>()
  const blocked4xxSeq = new Map<string, number>()
  const inFlight = new Map<string, Promise<void>>()
  const recheck = new Set<string>()
  const deleting = new Set<string>()
  const importing = new Map<string, Promise<Project | null>>()
  const editSeq = new Map<string, number>()
  const listeners = new Set<() => void>()
  let channel: BroadcastChannel | null = null

  function getLocalStorage(): Storage | null {
    try {
      return typeof globalThis.localStorage !== 'undefined' ? globalThis.localStorage : null
    } catch {
      return null
    }
  }

  function nowSec(): number {
    const value = Math.floor(rawNow())
    // Accept either epoch seconds or Date.now() milliseconds from callers.
    return value > 1e11 ? Math.floor(value / 1000) : value
  }

  function itemKey(owner: string, id: string): string {
    return `${owner}\0${id}`
  }

  function withItemLock<T>(owner: string, id: string, fn: () => Promise<T>): Promise<T> {
    const key = itemKey(owner, id)
    const prev = itemLocks.get(key) ?? Promise.resolve()
    const next = prev.then(fn, fn)
    const cleanup = next.then(
      () => {
        if (itemLocks.get(key) === cleanup) itemLocks.delete(key)
      },
      () => {
        if (itemLocks.get(key) === cleanup) itemLocks.delete(key)
      },
    )
    itemLocks.set(key, cleanup)
    return next
  }

  function bumpSeq(key: string): number {
    const next = (editSeq.get(key) ?? 0) + 1
    editSeq.set(key, next)
    return next
  }

  function isBlocked4xx(key: string, project: Project): boolean {
    if (!project.sync_error) return false
    const seq = editSeq.get(key) ?? 0
    const blockedAt = blocked4xxSeq.get(key)
    if (blockedAt !== undefined) return blockedAt === seq
    // A persisted sync_error from an earlier session stays blocked until a new edit bumps editSeq.
    return seq === 0
  }

  function notifyLocal(): void {
    for (const fn of [...listeners]) {
      try {
        fn()
      } catch {
        // One faulty subscriber must not block other listeners.
      }
    }
  }

  function emit(owner: string): void {
    notifyLocal()
    if (typeof BroadcastChannel === 'undefined') return
    try {
      if (channel) {
        channel.postMessage({owner})
      } else {
        const temp = new BroadcastChannel(CHANNEL_NAME)
        ;(temp as {unref?: () => void}).unref?.()
        temp.postMessage({owner})
        temp.close()
      }
    } catch {
      // Ignore BroadcastChannel errors in restricted environments.
    }
  }

  function cancelTimer(key: string): void {
    const timer = timers.get(key)
    if (timer !== undefined) {
      clearTimeout(timer)
      timers.delete(key)
    }
  }

  async function request(owner: string, path: string, method: 'GET' | 'POST' | 'PUT' | 'DELETE', body?: unknown): Promise<Response> {
    const headers: Record<string, string> = {'X-SolarOpt-Request': '1', 'X-SolarOpt-User': owner}
    const init: RequestInit = {credentials: 'include', method, headers}
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json'
      init.body = JSON.stringify(body)
    }
    const response = await call(apiBase() + path, init)
    if (response.status === 401 && typeof window !== 'undefined' && typeof window.dispatchEvent === 'function' && typeof CustomEvent !== 'undefined') {
      window.dispatchEvent(new CustomEvent('solaropt-auth-required', {detail: owner}))
    }
    return response
  }

  function schedulePush(owner: string, id: string): void {
    if (owner === 'guest') return
    const key = itemKey(owner, id)
    if (deleting.has(key)) return
    retryAttempts.delete(key)
    cancelTimer(key)
    const timer = setTimeout(() => {
      timers.delete(key)
      void pushOne(owner, id)
    }, delay)
    // Do not keep Node test processes alive on idle debounce timers.
    ;(timer as {unref?: () => void}).unref?.()
    timers.set(key, timer)
  }

  function scheduleRetry(owner: string, id: string): void {
    if (owner === 'guest') return
    const key = itemKey(owner, id)
    if (deleting.has(key)) return
    const attempt = retryAttempts.get(key) ?? 0
    const waitMs = retryDelays[Math.min(attempt, retryDelays.length - 1)]
    retryAttempts.set(key, attempt + 1)
    cancelTimer(key)
    const timer = setTimeout(() => {
      timers.delete(key)
      void pushOne(owner, id)
    }, waitMs)
    ;(timer as {unref?: () => void}).unref?.()
    timers.set(key, timer)
  }

  async function applyServerResponse(
    owner: string,
    id: string,
    key: string,
    sentContentKey: string,
    remote: Project,
  ): Promise<'stop' | 'done' | 'continue'> {
    return withItemLock(owner, id, async () => {
      const latest = await shelf.get(owner, id)
      if (!latest || deleting.has(key)) return 'stop'
      if (latest.revision > remote.revision || (latest.sync === 'synced' && latest.revision === remote.revision)) return 'stop'
      // The shelf is shared between tabs, but each tab has its own edit counter.
      const changed = projectContentKey(latest) !== sentContentKey
      // A repeated POST returns the existing row, possibly from before an offline edit.
      const replayed = latest.sync === 'local' && projectContentKey(remote) !== sentContentKey
      retryAttempts.delete(key)
      blocked4xxSeq.delete(key)
      cancelTimer(key)
      if (changed || replayed) {
        // Retry against the original revision so concurrent remote edits still trigger conflict handling.
        const next: Project = {...latest, revision: replayed ? latest.revision : remote.revision, sync: 'dirty'}
        delete next.sync_error
        await shelf.put(owner, next)
        return 'continue'
      }
      const next: Project = {...remote, draft: remote.draft ?? latest.draft, sync: 'synced'}
      delete next.sync_error
      await shelf.put(owner, next)
      return 'done'
    })
  }

  async function recordClientError(
    owner: string,
    id: string,
    key: string,
    seq: number,
    detail: string,
  ): Promise<'stop' | 'error' | 'continue'> {
    return withItemLock(owner, id, async () => {
      const latest = await shelf.get(owner, id)
      if (!latest || deleting.has(key)) return 'stop'
      if ((editSeq.get(key) ?? 0) !== seq) {
        // User already saved a newer revision while this failing request was in flight; retry with it.
        return 'continue'
      }
      const next: Project = {...latest, sync_error: detail}
      await shelf.put(owner, next)
      blocked4xxSeq.set(key, seq)
      retryAttempts.delete(key)
      cancelTimer(key)
      return 'error'
    })
  }

  function pushOne(owner: string, id: string): Promise<void> {
    if (owner === 'guest') return Promise.resolve()
    const key = itemKey(owner, id)
    const existing = inFlight.get(key)
    if (existing) {
      recheck.add(key)
      return existing
    }

    const task = (async () => {
      try {
        while (true) {
          recheck.delete(key)
          if (deleting.has(key)) break

          const snapshot = await withItemLock(owner, id, async () => {
            const cur = await shelf.get(owner, id)
            if (!cur || deleting.has(key)) return null
            const seq = editSeq.get(key) ?? 0
            return {
              cur: cloneValue(cur),
              seq,
              contentKey: projectContentKey(cur),
              blocked: isBlocked4xx(key, cur),
            }
          })
          if (!snapshot) break
          const {cur: current, seq, contentKey: sentContentKey, blocked} = snapshot
          if (current.sync === 'synced' || blocked) {
            if (recheck.has(key)) continue
            break
          }

          if (current.sync === 'conflict') {
            let res: Response
            try {
              res = await request(owner, `/api/studio/projects/${encodeURIComponent(id)}`, 'GET')
            } catch {
              scheduleRetry(owner, id)
              break
            }
            if (isTransientStatus(res.status)) {
              scheduleRetry(owner, id)
              break
            }
            if (res.ok) {
              const remote = fromServer(await res.json() as ServerProject, 'synced')
              const outcome = await withItemLock(owner, id, async () => {
                const latest = await shelf.get(owner, id)
                if (!latest || deleting.has(key)) return 'stop' as const
                retryAttempts.delete(key)
                blocked4xxSeq.delete(key)
                cancelTimer(key)
                if (latest.sync === 'conflict' && (editSeq.get(key) ?? 0) === seq) {
                  const synced: Project = {...remote, sync: 'synced'}
                  delete synced.sync_error
                  await shelf.put(owner, synced)
                  return 'done' as const
                }
                const next: Project = {...latest, revision: remote.revision, sync: 'dirty'}
                delete next.sync_error
                await shelf.put(owner, next)
                return 'continue' as const
              })
              if (outcome === 'stop') break
              emit(owner)
              if (outcome === 'continue' || recheck.has(key)) continue
              break
            }
            const detail = await readErrorDetail(res)
            const errOutcome = await recordClientError(owner, id, key, seq, detail)
            if (errOutcome === 'continue') continue
            if (errOutcome === 'error') emit(owner)
            break
          }

          if (current.sync === 'local') {
            if (!current.draft) break
            let res: Response
            try {
              res = await request(owner, '/api/studio/projects', 'POST', {
                id: current.id,
                name: current.name,
                place: current.place,
                latitude: finiteNumber(current.draft.config?.latitude),
                longitude: finiteNumber(current.draft.config?.longitude),
                status: current.status,
                archived: current.archived,
                summary: current.summary,
                draft: current.draft,
                thumb: current.thumb,
              })
            } catch {
              scheduleRetry(owner, id)
              break
            }
            if (res.ok) {
              const remote = fromServer(await res.json() as ServerProject, 'synced')
              const outcome = await applyServerResponse(owner, id, key, sentContentKey, remote)
              if (outcome === 'stop') break
              emit(owner)
              if (outcome === 'continue' || recheck.has(key)) continue
              break
            }
            if (isTransientStatus(res.status)) {
              scheduleRetry(owner, id)
              break
            }
            const detail = await readErrorDetail(res)
            const errOutcome = await recordClientError(owner, id, key, seq, detail)
            if (errOutcome === 'continue') continue
            if (errOutcome === 'error') emit(owner)
            break
          }

          // current.sync === 'dirty'
          const payload: Record<string, unknown> = {
            revision: current.revision,
            name: current.name,
            place: current.place,
            status: current.status,
            archived: current.archived,
            summary: current.summary,
            thumb: current.thumb,
          }
          if (current.draft !== null) {
            payload.draft = current.draft
            payload.latitude = finiteNumber(current.draft.config?.latitude)
            payload.longitude = finiteNumber(current.draft.config?.longitude)
          }

          let res: Response
          try {
            res = await request(owner, `/api/studio/projects/${encodeURIComponent(id)}`, 'PUT', payload)
          } catch {
            scheduleRetry(owner, id)
            break
          }

          if (res.ok) {
            const remote = fromServer(await res.json() as ServerProject, 'synced')
            const outcome = await applyServerResponse(owner, id, key, sentContentKey, remote)
            if (outcome === 'stop') break
            emit(owner)
            if (outcome === 'continue' || recheck.has(key)) continue
            break
          }

          if (res.status === 409) {
            let getRes: Response
            try {
              getRes = await request(owner, `/api/studio/projects/${encodeURIComponent(id)}`, 'GET')
            } catch {
              scheduleRetry(owner, id)
              break
            }
            if (isTransientStatus(getRes.status)) {
              scheduleRetry(owner, id)
              break
            }
            if (!getRes.ok) {
              const detail = await readErrorDetail(getRes)
              const errOutcome = await recordClientError(owner, id, key, seq, detail)
              if (errOutcome === 'continue') continue
              if (errOutcome === 'error') emit(owner)
              break
            }

            const remote = fromServer(await getRes.json() as ServerProject, 'synced')
            if (sameSentPayload(current, remote)) {
              // The previous PUT already landed on the server and only its response was lost; do not fork.
              const outcome = await applyServerResponse(owner, id, key, sentContentKey, remote)
              if (outcome === 'stop') break
              emit(owner)
              if (outcome === 'continue' || recheck.has(key)) continue
              break
            }

            const conflictOutcome = await withItemLock(owner, id, async () => {
              const latest = await shelf.get(owner, id)
              if (!latest || deleting.has(key)) return 'stop' as const
              retryAttempts.delete(key)
              blocked4xxSeq.delete(key)
              cancelTimer(key)
              if (sameSentPayload(latest, remote)) {
                const synced: Project = {...remote, draft: remote.draft ?? latest.draft, sync: 'synced'}
                delete synced.sync_error
                await shelf.put(owner, synced)
                return 'done' as const
              }
              const ts = nowSec()
              const fork: Project = {
                ...latest,
                id: uuid(),
                name: appendSuffix(latest.name, CONFLICT_SUFFIX),
                draft: latest.draft !== null ? latest.draft : (remote.draft !== null ? cloneValue(remote.draft) : null),
                revision: 1,
                sync: 'local',
                created_at: ts,
                updated_at: ts,
              }
              delete fork.sync_error
              await shelf.put(owner, fork)
              const syncedRemote: Project = {...remote, sync: 'synced'}
              delete syncedRemote.sync_error
              await shelf.put(owner, syncedRemote)
              bumpSeq(key)
              return 'done' as const
            })
            if (conflictOutcome === 'stop') break
            emit(owner)
            if (recheck.has(key)) continue
            break
          }

          if (isTransientStatus(res.status)) {
            scheduleRetry(owner, id)
            break
          }

          const detail = await readErrorDetail(res)
          const errOutcome = await recordClientError(owner, id, key, seq, detail)
          if (errOutcome === 'continue') continue
          if (errOutcome === 'error') emit(owner)
          break
        }
      } finally {
        inFlight.delete(key)
        recheck.delete(key)
      }
    })()

    inFlight.set(key, task)
    return task
  }

  async function listProjects(): Promise<Project[]> {
    const owner = identity()

    if (owner !== 'guest') {
      const beforeList = await shelf.all(owner)
      const seqSnapshot = new Map<string, number>()
      const beforeSyncedSeq = new Map<string, number>()
      for (const [k, v] of editSeq.entries()) {
        if (k.startsWith(`${owner}\0`)) seqSnapshot.set(k, v)
      }
      for (const item of beforeList) {
        if (item.sync === 'synced') {
          beforeSyncedSeq.set(item.id, editSeq.get(itemKey(owner, item.id)) ?? 0)
        }
      }

      try {
        const res = await request(owner, '/api/studio/projects', 'GET')
        if (res.ok) {
          const data = (await res.json()) as {projects?: ServerProject[]}
          const remoteIds = new Set<string>()
          for (const raw of data.projects ?? []) {
            const remote = fromServer(raw, 'synced')
            remoteIds.add(remote.id)
            await withItemLock(owner, remote.id, async () => {
              const key = itemKey(owner, remote.id)
              if (deleting.has(key)) return
              const local = await shelf.get(owner, remote.id)
              if (!local) {
                // Do not resurrect a project that was locally deleted while the list GET was in flight.
                if ((editSeq.get(key) ?? 0) !== (seqSnapshot.get(key) ?? 0)) return
                await shelf.put(owner, {...remote, draft: null, sync: 'synced'})
              } else if (local.sync === 'synced' && isRemoteNewer(remote, local)) {
                await shelf.put(owner, {...remote, draft: null, sync: 'synced'})
              }
            })
          }
          // Drop cached synced items deleted on another device; never drop unsynced or freshly edited local work.
          for (const [id, seqBefore] of beforeSyncedSeq.entries()) {
            if (!remoteIds.has(id)) {
              await withItemLock(owner, id, async () => {
                const key = itemKey(owner, id)
                const fresh = await shelf.get(owner, id)
                if (fresh && fresh.sync === 'synced' && (editSeq.get(key) ?? 0) === seqBefore) {
                  await shelf.delete(owner, id)
                }
              })
            }
          }
        }
      } catch {
        // Offline: show locally cached projects.
      }
    }

    const finalList = await shelf.all(owner)
    return finalList
      .map(p => ({...p, draft: null}))
      .sort((a, b) => (b.updated_at - a.updated_at) || (b.created_at - a.created_at))
  }

  async function openProject(id: string): Promise<Project | null> {
    const project = await loadProject(id)
    // A list row has no drawing. Editing it as a blank project would overwrite the server draft.
    if (project && !project.draft) throw new Error('Bản vẽ chưa được tải về máy. Kiểm tra kết nối rồi mở lại dự án.')
    return project
  }

  async function loadProject(id: string): Promise<Project | null> {
    const owner = identity()
    if (owner === 'guest') {
      return withItemLock(owner, id, () => shelf.get(owner, id))
    }

    const key = itemKey(owner, id)
    const seqBefore = editSeq.get(key) ?? 0

    try {
      const res = await request(owner, `/api/studio/projects/${encodeURIComponent(id)}`, 'GET')
      if (!res.ok) {
        return withItemLock(owner, id, () => shelf.get(owner, id))
      }
      const remote = fromServer(await res.json() as ServerProject, 'synced')
      return await withItemLock(owner, id, async () => {
        if (deleting.has(key)) return null
        const local = await shelf.get(owner, id)
        if (!local) {
          // Do not resurrect a project that was locally deleted while GET was in flight.
          if ((editSeq.get(key) ?? 0) !== seqBefore) return null
          await shelf.put(owner, remote)
          return remote
        }
        if (local.sync === 'local' || local.sync === 'dirty') {
          // Keep unsynced local edits; fill missing draft from server if local only had list metadata.
          if (local.draft !== null) return local
          const merged: Project = {...local, draft: remote.draft}
          await shelf.put(owner, merged)
          return merged
        }
        if (
          local.sync === 'conflict' ||
          (local.draft === null && remote.revision >= local.revision) ||
          isRemoteNewer(remote, local)
        ) {
          const synced: Project = {...remote, sync: 'synced'}
          delete synced.sync_error
          await shelf.put(owner, synced)
          return synced
        }
        return local
      })
    } catch {
      return withItemLock(owner, id, () => shelf.get(owner, id))
    }
  }

  async function createProject(input: CreateProjectInput): Promise<Project> {
    const owner = identity()
    const name = normalizeName(input.name)
    const ts = nowSec()
    const project: Project = {
      id: input.id ?? uuid(),
      name,
      place: (input.place ?? '').trim().slice(0, 160),
      status: 'draft',
      archived: false,
      created_at: ts,
      updated_at: ts,
      summary: deriveSummary(input.draft),
      thumb: null,
      draft: input.draft,
      revision: 1,
      sync: 'local',
    }
    const key = itemKey(owner, project.id)
    await withItemLock(owner, project.id, async () => {
      await shelf.put(owner, project)
      bumpSeq(key)
    })
    emit(owner)
    schedulePush(owner, project.id)
    return project
  }

  async function saveProject(id: string, patch: ProjectPatch): Promise<Project> {
    const owner = identity()
    const validatedName = patch.name !== undefined ? normalizeName(patch.name) : undefined
    const validatedPlace = patch.place !== undefined ? patch.place.trim().slice(0, 160) : undefined
    const key = itemKey(owner, id)

    const updated = await withItemLock(owner, id, async () => {
      const existing = await shelf.get(owner, id)
      if (!existing) throw new Error('Không tìm thấy dự án.')
      const next: Project = {
        ...existing,
        ...(patch.status !== undefined ? {status: patch.status} : {}),
        ...(patch.summary !== undefined ? {summary: patch.summary} : {}),
        ...(patch.thumb !== undefined ? {thumb: patch.thumb} : {}),
        ...(patch.draft !== undefined ? {draft: patch.draft} : {}),
        ...(patch.archived !== undefined ? {archived: patch.archived} : {}),
        name: validatedName !== undefined ? validatedName : existing.name,
        place: validatedPlace !== undefined ? validatedPlace : existing.place,
        updated_at: nowSec(),
        sync: existing.sync === 'local' ? 'local' : 'dirty',
      }
      await shelf.put(owner, next)
      bumpSeq(key)
      return next
    })

    emit(owner)
    schedulePush(owner, id)
    return updated
  }

  async function duplicateProject(id: string): Promise<Project> {
    const owner = identity()
    const source = await openProject(id)
    if (!source || !source.draft) throw new Error('Không tìm thấy dự án để nhân bản.')
    const ts = nowSec()
    const copy: Project = {
      id: uuid(),
      name: appendSuffix(source.name, DUPLICATE_SUFFIX),
      place: source.place,
      status: 'draft',
      archived: false,
      created_at: ts,
      updated_at: ts,
      summary: cloneValue(source.summary),
      thumb: source.thumb,
      draft: cloneValue(source.draft),
      revision: 1,
      sync: 'local',
    }
    const key = itemKey(owner, copy.id)
    await withItemLock(owner, copy.id, async () => {
      await shelf.put(owner, copy)
      bumpSeq(key)
    })
    emit(owner)
    schedulePush(owner, copy.id)
    return copy
  }

  async function removeProject(id: string): Promise<void> {
    const owner = identity()
    const key = itemKey(owner, id)

    const initial = await withItemLock(owner, id, async () => {
      const existing = await shelf.get(owner, id)
      if (!existing) throw new Error('Không tìm thấy dự án.')
      if (!existing.archived) throw new Error('Cần cất dự án vào kho lưu trữ trước khi xóa hẳn.')
      cancelTimer(key)
      return existing
    })

    if (owner !== 'guest') {
      // Flush a pending archive edit (or wait for an in-flight push) so the server sees archived=true before DELETE.
      if (initial.sync === 'dirty') {
        await pushOne(owner, id)
      } else {
        const running = inFlight.get(key)
        if (running) await running
      }

      const preDelete = await withItemLock(owner, id, async () => {
        const current = await shelf.get(owner, id)
        if (!current) return null
        if (!current.archived) throw new Error('Cần cất dự án vào kho lưu trữ trước khi xóa hẳn.')
        cancelTimer(key)
        deleting.add(key)
        return {needServerDelete: current.sync !== 'local'}
      })
      if (!preDelete) return

      try {
        const running = inFlight.get(key)
        if (running) await running

        if (preDelete.needServerDelete) {
          const res = await request(owner, `/api/studio/projects/${encodeURIComponent(id)}`, 'DELETE')
          if (!res.ok && res.status !== 404) {
            let detail = ''
            try {
              const data = (await res.json()) as {detail?: unknown}
              if (typeof data.detail === 'string') detail = data.detail
            } catch {}
            throw new Error(detail || `Không xóa được dự án (${res.status}).`)
          }
        }

        await withItemLock(owner, id, async () => {
          cancelTimer(key)
          retryAttempts.delete(key)
          blocked4xxSeq.delete(key)
          await shelf.delete(owner, id)
          bumpSeq(key)
        })
      } finally {
        deleting.delete(key)
      }
    } else {
      await withItemLock(owner, id, async () => {
        const current = await shelf.get(owner, id)
        if (!current) return
        if (!current.archived) throw new Error('Cần cất dự án vào kho lưu trữ trước khi xóa hẳn.')
        await shelf.delete(owner, id)
        bumpSeq(key)
      })
    }

    emit(owner)
  }

  async function importOldDraft(): Promise<Project | null> {
    const owner = identity()
    const pending = importing.get(owner)
    if (pending) {
      await pending
      return null
    }
    const run = (async (): Promise<Project | null> => {
      const storage = getLocalStorage()
      if (!storage) return null
      const key = legacyDraftKey(owner)
      const migratedKey = `${key}:imported-v1`
      if (storage.getItem(migratedKey)) return null
      const raw = storage.getItem(key)
      if (!raw) return null

      let parsed: Record<string, unknown>
      try {
        const value = JSON.parse(raw)
        if (!value || typeof value !== 'object') return null
        parsed = value as Record<string, unknown>
      } catch {
        return null
      }
      if (!parsed.config || typeof parsed.config !== 'object' || !parsed.panel || typeof parsed.panel !== 'object' || !Array.isArray(parsed.obstacles)) {
        return null
      }

      const config = parsed.config as Config
      const roofPolygonCount = Array.isArray(config.roof_polygon) ? config.roof_polygon.length : 0
      const roofFacesCount = Array.isArray(config.roof_faces) ? config.roof_faces.length : 0
      const obstaclesCount = parsed.obstacles.length
      if (roofPolygonCount < 3 && roofFacesCount === 0 && obstaclesCount === 0) {
        storage.setItem(migratedKey, 'empty')
        return null
      }

      let evidence = (parsed.evidence as ProjectEvidence | null | undefined) ?? null
      if (evidence === null && typeof indexedDB !== 'undefined') {
        try {
          const saved = await readEvidence()
          if (saved?.evidence) evidence = saved.evidence
        } catch {
          // Evidence store is optional; continue importing the draft without it.
        }
      }

      const draft: StoredDraft = {
        config,
        obstacles: parsed.obstacles as Obstacle[],
        panel: parsed.panel as Panel,
        sample: Boolean(parsed.sample),
        ...(parsed.objective ? {objective: parsed.objective as Objective} : {}),
        ...(parsed.design !== undefined ? {design: parsed.design} : {}),
        evidence,
      }
      const rawName = typeof config.project_name === 'string' ? config.project_name.trim() : ''
      const project = await createProject({
        name: (rawName || 'Dự án đã lưu').slice(0, 80),
        draft,
      })
      // Keep the old localStorage draft untouched; only record that migration ran.
      storage.setItem(migratedKey, project.id)
      return project
    })().finally(() => {
      importing.delete(owner)
    })
    importing.set(owner, run)
    return run
  }

  async function waitOwnerLocks(owner: string): Promise<void> {
    const prefix = `${owner}\0`
    const active = [...itemLocks.entries()]
      .filter(([k]) => k.startsWith(prefix))
      .map(([, lock]) => lock)
    if (active.length > 0) await Promise.all(active)
  }

  async function syncProjects(): Promise<void> {
    const owner = identity()
    if (owner === 'guest') return
    await waitOwnerLocks(owner)
    const prefix = `${owner}\0`
    for (const key of [...timers.keys()]) {
      if (key.startsWith(prefix)) cancelTimer(key)
    }
    const list = await shelf.all(owner)
    for (const project of list) {
      if (
        (project.sync === 'local' || project.sync === 'dirty' || project.sync === 'conflict') &&
        !isBlocked4xx(itemKey(owner, project.id), project)
      ) {
        await pushOne(owner, project.id)
      }
    }
  }

  async function flushProjects(): Promise<void> {
    const owner = identity()
    if (owner === 'guest') return
    await waitOwnerLocks(owner)
    const prefix = `${owner}\0`
    for (const key of [...timers.keys()]) {
      if (key.startsWith(prefix)) cancelTimer(key)
    }
    const list = await shelf.all(owner)
    const tasks: Promise<void>[] = []
    const seen = new Set<string>()
    for (const project of list) {
      const key = itemKey(owner, project.id)
      if (
        (project.sync === 'local' || project.sync === 'dirty' || project.sync === 'conflict') &&
        !isBlocked4xx(key, project)
      ) {
        seen.add(key)
        tasks.push(pushOne(owner, project.id))
      }
    }
    for (const [key, task] of inFlight.entries()) {
      if (key.startsWith(prefix) && !seen.has(key)) {
        tasks.push(task)
      }
    }
    if (tasks.length > 0) await Promise.all(tasks)
  }

  async function adoptGuestProjects(): Promise<number> {
    const owner = identity()
    if (owner === 'guest') return 0
    const guestProjects = await shelf.all('guest')
    if (guestProjects.length === 0) return 0

    for (const item of guestProjects) {
      const collision = await withItemLock(owner, item.id, () => shelf.get(owner, item.id))
      const targetId = collision ? uuid() : item.id
      const adopted: Project = {
        ...item,
        id: targetId,
        revision: 1,
        sync: 'local',
      }
      delete adopted.sync_error
      const key = itemKey(owner, targetId)
      await withItemLock(owner, targetId, async () => {
        await shelf.put(owner, adopted)
        bumpSeq(key)
      })
      await withItemLock('guest', item.id, () => shelf.delete('guest', item.id))
      schedulePush(owner, targetId)
    }
    emit(owner)
    return guestProjects.length
  }

  function onProjectsChange(fn: () => void): () => void {
    listeners.add(fn)
    if (!channel && typeof BroadcastChannel !== 'undefined') {
      try {
        channel = new BroadcastChannel(CHANNEL_NAME)
        ;(channel as {unref?: () => void}).unref?.()
        channel.onmessage = () => notifyLocal()
      } catch {
        channel = null
      }
    }
    return () => {
      listeners.delete(fn)
      if (listeners.size === 0 && channel) {
        channel.close()
        channel = null
      }
    }
  }

  const onlineTarget =
    opts.onlineTarget !== undefined
      ? opts.onlineTarget
      : typeof window !== 'undefined' && typeof window.addEventListener === 'function'
        ? window
        : typeof globalThis.addEventListener === 'function'
          ? globalThis
          : null

  if (onlineTarget) {
    onlineTarget.addEventListener('online', () => {
      const owner = identity()
      if (owner === 'guest') return
      const prefix = `${owner}\0`
      for (const key of [...retryAttempts.keys()]) {
        if (key.startsWith(prefix)) retryAttempts.delete(key)
      }
      void syncProjects()
    })
  }

  return {
    listProjects,
    openProject,
    createProject,
    saveProject,
    duplicateProject,
    removeProject,
    importOldDraft,
    syncProjects,
    flushProjects,
    adoptGuestProjects,
    onProjectsChange,
  }
}

const defaultStore = createProjectStore()

export const listProjects = () => defaultStore.listProjects()
export const openProject = (id: string) => defaultStore.openProject(id)
export const createProject = (input: CreateProjectInput) => defaultStore.createProject(input)
export const saveProject = (id: string, patch: ProjectPatch) => defaultStore.saveProject(id, patch)
export const duplicateProject = (id: string) => defaultStore.duplicateProject(id)
export const removeProject = (id: string) => defaultStore.removeProject(id)
export const importOldDraft = () => defaultStore.importOldDraft()
export const syncProjects = () => defaultStore.syncProjects()
export const flushProjects = () => defaultStore.flushProjects()
export const adoptGuestProjects = () => defaultStore.adoptGuestProjects()
export const onProjectsChange = (fn: () => void) => defaultStore.onProjectsChange(fn)

export default defaultStore
