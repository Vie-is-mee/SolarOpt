import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'

const {createProjectStore, deriveSummary} = await loadTs('projectStore')
const {setDraftOwner, draftKey} = await loadTs('draftOwner')

function memoryShelf() {
  const buckets = new Map()
  const bucket = owner => {
    if (!buckets.has(owner)) buckets.set(owner, new Map())
    return buckets.get(owner)
  }
  return {
    buckets,
    async all(owner) { return [...bucket(owner).values()].map(v => structuredClone(v)) },
    async get(owner, id) { const v = bucket(owner).get(id); return v ? structuredClone(v) : null },
    async put(owner, project) { bucket(owner).set(project.id, structuredClone(project)) },
    async delete(owner, id) { bucket(owner).delete(id) },
  }
}

function makeDraft(name = 'Nhà mẫu', extraConfig = {}, obstacles = []) {
  return {
    config: {
      project_name: name,
      latitude: 10.78,
      longitude: 106.7,
      roof_width_m: 10,
      roof_height_m: 8,
      ...extraConfig,
    },
    obstacles,
    panel: {manufacturer: 'LONGi', model: '580W', power_w: 580},
    sample: false,
  }
}

function fakeServer() {
  const rows = new Map()
  const requests = []
  let online = true
  let clock = 1_700_000_000

  function response(status, body, extraHeaders = {}) {
    const hdrs = new Headers(extraHeaders)
    return {ok: status >= 200 && status < 300, status, headers: hdrs, async json() { return structuredClone(body) }}
  }

  async function call(url, init = {}) {
    const reqInfo = {url, method: init.method || 'GET', headers: init.headers || {}, credentials: init.credentials, body: init.body ? JSON.parse(init.body) : undefined, status: null}
    requests.push(reqInfo)
    if (!online) throw new TypeError('Failed to fetch')
    const owner = init.headers?.['X-SolarOpt-User'] || 'guest'
    assert.equal(init.credentials, 'include')
    assert.equal(init.headers?.['X-SolarOpt-Request'], '1')
    const method = init.method || 'GET'
    const payload = init.body ? JSON.parse(init.body) : undefined

    const reply = (status, body, extraHeaders = {}) => {
      reqInfo.status = status
      return response(status, body, extraHeaders)
    }

    if (url === '/api/studio/projects' && method === 'GET') {
      const projects = [...rows.values()].filter(r => r.owner === owner).map(({draft: _, ...rest}) => rest)
      return reply(200, {projects})
    }
    if (url === '/api/studio/projects' && method === 'POST') {
      const existing = rows.get(payload.id)
      if (existing) return existing.owner === owner ? reply(201, existing) : reply(409, {detail: 'Trùng mã.'})
      const now = ++clock
      const record = {
        id: payload.id, owner, name: payload.name, place: payload.place || '',
        status: payload.status || 'draft', archived: Boolean(payload.archived),
        created_at: now, updated_at: now, revision: 1,
        summary: payload.summary || {}, draft: payload.draft, thumb: payload.thumb ?? null,
      }
      rows.set(record.id, record)
      return reply(201, record)
    }
    const match = url.match(/^\/api\/studio\/projects\/([^/]+)$/)
    if (match) {
      const id = decodeURIComponent(match[1])
      const existing = rows.get(id)
      if (!existing || existing.owner !== owner) return reply(404, {detail: 'Không tìm thấy dự án.'})
      if (method === 'GET') return reply(200, existing)
      if (method === 'PUT') {
        if (payload.revision !== existing.revision) {
          return reply(409, {detail: 'Dự án đã thay đổi ở nơi khác.'}, {'X-Project-Revision': String(existing.revision)})
        }
        const updated = {
          ...existing,
          ...(payload.name !== undefined ? {name: payload.name} : {}),
          ...(payload.place !== undefined ? {place: payload.place} : {}),
          ...(payload.status !== undefined ? {status: payload.status} : {}),
          ...(payload.archived !== undefined ? {archived: Boolean(payload.archived)} : {}),
          ...(payload.summary !== undefined ? {summary: payload.summary} : {}),
          ...(payload.draft !== undefined ? {draft: payload.draft} : {}),
          ...(payload.thumb !== undefined ? {thumb: payload.thumb} : {}),
          updated_at: ++clock,
          revision: existing.revision + 1,
        }
        rows.set(id, updated)
        return reply(200, updated)
      }
      if (method === 'DELETE') {
        if (!existing.archived) return reply(409, {detail: 'Cần cất dự án trước khi xóa.'})
        rows.delete(id)
        return reply(200, {ok: true})
      }
    }
    return reply(404, {detail: 'Not found'})
  }

  return {call, rows, requests, setOnline(v) { online = v }}
}

function deferred() {
  let resolve, reject
  const promise = new Promise((res, rej) => { resolve = res; reject = rej })
  return {promise, resolve, reject}
}

function mulberry32(seed) {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6D2B79F5) >>> 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))
const flushTicks = async (n = 50) => {
  for (let i = 0; i < n; i++) await Promise.resolve()
}

function withMockLocalStorage(fn) {
  const bag = new Map()
  const prevDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    writable: true,
    value: {
      getItem: k => (bag.has(k) ? bag.get(k) : null),
      setItem: (k, v) => { bag.set(k, String(v)) },
      removeItem: k => { bag.delete(k) },
    },
  })
  return Promise.resolve().then(() => fn(bag)).finally(() => {
    if (prevDescriptor) Object.defineProperty(globalThis, 'localStorage', prevDescriptor)
    else delete globalThis.localStorage
  })
}

test('create, save, list (without draft) and open keep data in sync', async () => {
  const shelf = memoryShelf()
  const server = fakeServer()
  let seq = 0, tick = 1_700_000_000
  const store = createProjectStore({
    shelf, call: server.call, identity: () => '1', now: () => ++tick,
    uuid: () => `00000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`, delay: 10, onlineTarget: null,
  })

  let changes = 0
  const unsub = store.onProjectsChange(() => { changes++ })
  const created = await store.createProject({name: 'Mái nhà A', place: 'Quận 7', draft: makeDraft('Mái nhà A')})
  assert.equal(created.sync, 'local')
  await store.syncProjects()

  const saved = await store.saveProject(created.id, {name: 'Mái nhà A+', status: 'quoted'})
  assert.equal(saved.sync, 'dirty')
  await store.syncProjects()

  const list = await store.listProjects()
  assert.equal(list.length, 1)
  assert.equal(list[0].draft, null)
  assert.equal(list[0].name, 'Mái nhà A+')
  assert.equal(list[0].sync, 'synced')
  assert.equal(list[0].revision, 2)

  const opened = await store.openProject(created.id)
  assert.equal(opened.draft.config.project_name, 'Mái nhà A')
  assert.ok(changes >= 2)
  unsub()
})

test('offline project list entries never open as blank editable drafts', async () => {
  const server = fakeServer(), shelf = memoryShelf()
  const options = {call: server.call, identity: () => '1', delay: 60_000, onlineTarget: null}
  const original = createProjectStore({...options, shelf: memoryShelf()})
  const project = await original.createProject({name: 'Mái', draft: makeDraft('Mái')})
  await original.syncProjects()
  const other = createProjectStore({...options, shelf})
  await other.listProjects()
  server.setOnline(false)
  await assert.rejects(other.openProject(project.id), /chưa tải|chưa được tải/i)
  server.setOnline(true)
  assert.deepEqual((await other.openProject(project.id)).draft, project.draft)
  server.setOnline(false)
  assert.deepEqual((await other.openProject(project.id)).draft, project.draft)
})

test('lost POST reply followed by an offline edit sends the newer draft after idempotent create', async () => {
  const server = fakeServer(), shelf = memoryShelf()
  let lost = false
  const call = async (...args) => {
    const res = await server.call(...args)
    if (!lost) { lost = true; throw new TypeError('Lost reply') }
    return res
  }
  const store = createProjectStore({shelf, call, identity: () => '1', delay: 60_000, onlineTarget: null})
  const p = await store.createProject({name: 'Mái', draft: makeDraft()})
  await store.syncProjects()
  const draft = makeDraft('Mái', {roof_width_m: 24})
  await store.saveProject(p.id, {draft})
  await store.syncProjects()
  assert.deepEqual(server.requests.map(r => r.method), ['POST', 'POST', 'PUT'])
  assert.deepEqual(server.rows.get(p.id).draft, draft)
  assert.deepEqual((await shelf.get('1', p.id)).draft, draft)
})

test('a delayed response from one tab cannot discard newer edits made in another tab', async () => {
  const server = fakeServer(), shelf = memoryShelf(), started = deferred(), release = deferred()
  const options = {shelf, identity: () => '1', delay: 60_000, onlineTarget: null}
  const a = createProjectStore({...options, call: async (...args) => {
    const res = await server.call(...args)
    started.resolve()
    await release.promise
    return res
  }})
  const b = createProjectStore({...options, call: server.call})
  const p = await a.createProject({name: 'Mái', draft: makeDraft()})
  const saving = a.syncProjects()
  await started.promise
  await b.saveProject(p.id, {name: 'Mái sửa'})
  release.resolve()
  await saving
  await b.syncProjects()
  assert.equal((await shelf.get('1', p.id)).name, 'Mái sửa')
  assert.equal(server.rows.get(p.id).name, 'Mái sửa')
})

test('offline edits stay dirty and push once connection returns', async () => {
  const shelf = memoryShelf()
  const server = fakeServer()
  let seq = 0, tick = 1_700_000_100
  const store = createProjectStore({
    shelf, call: server.call, identity: () => '1', now: () => ++tick,
    uuid: () => `10000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`, delay: 10, onlineTarget: null,
  })

  const p = await store.createProject({name: 'Kho Tây Ninh', draft: makeDraft('Kho Tây Ninh')})
  await store.syncProjects()
  assert.equal((await shelf.get('1', p.id)).sync, 'synced')

  server.setOnline(false)
  const edited = await store.saveProject(p.id, {name: 'Kho Tây Ninh (ngoại tuyến)'})
  assert.equal(edited.sync, 'dirty')
  await store.syncProjects()
  assert.equal((await shelf.get('1', p.id)).sync, 'dirty')
  // Opening offline or while dirty preserves unsynced local changes.
  assert.equal((await store.openProject(p.id)).name, 'Kho Tây Ninh (ngoại tuyến)')

  server.setOnline(true)
  await store.syncProjects()
  const synced = await shelf.get('1', p.id)
  assert.equal(synced.sync, 'synced')
  assert.equal(synced.revision, 2)
  assert.equal(server.rows.get(p.id).name, 'Kho Tây Ninh (ngoại tuyến)')
})

test('409 conflict keeps local edits as a new local project and restores server copy at old id', async () => {
  const shelf = memoryShelf()
  const server = fakeServer()
  let seq = 0, tick = 1_700_000_200
  const store = createProjectStore({
    shelf, call: server.call, identity: () => '1', now: () => ++tick,
    uuid: () => `20000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`, delay: 10, onlineTarget: null,
  })

  const p = await store.createProject({name: 'Xưởng Bình Dương', draft: makeDraft('Bản gốc')})
  await store.syncProjects()

  // Another device updates the server to revision 2.
  const remote = server.rows.get(p.id)
  server.rows.set(p.id, {...remote, name: 'Xưởng Bình Dương (máy khác)', draft: makeDraft('Bản máy khác'), revision: 2, updated_at: remote.updated_at + 5})

  // This device edits while still holding revision 1.
  await store.saveProject(p.id, {name: 'Xưởng Bình Dương', draft: makeDraft('Bản máy này')})
  await store.syncProjects()

  const list = await store.listProjects()
  assert.equal(list.length, 2)

  const original = await store.openProject(p.id)
  assert.equal(original.sync, 'synced')
  assert.equal(original.revision, 2)
  assert.equal(original.name, 'Xưởng Bình Dương (máy khác)')
  assert.equal(original.draft.config.project_name, 'Bản máy khác')

  const forkMeta = list.find(item => item.id !== p.id)
  assert.ok(forkMeta)
  assert.equal(forkMeta.name, 'Xưởng Bình Dương · bản trên máy này')
  assert.equal(forkMeta.sync, 'local')
  assert.equal(forkMeta.revision, 1)
  const forkFull = await shelf.get('1', forkMeta.id)
  assert.equal(forkFull.draft.config.project_name, 'Bản máy này')
})

test('two rapid saves coalesce into a single server push', async () => {
  const shelf = memoryShelf()
  const server = fakeServer()
  let seq = 0, tick = 1_700_000_300
  const store = createProjectStore({
    shelf, call: server.call, identity: () => '1', now: () => ++tick,
    uuid: () => `30000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`, delay: 30, onlineTarget: null,
  })

  const p = await store.createProject({name: 'Ban đầu', draft: makeDraft('Ban đầu')})
  await store.syncProjects()
  const beforePuts = server.requests.filter(r => r.method === 'PUT').length

  await store.saveProject(p.id, {name: 'Sửa lần 1'})
  await store.saveProject(p.id, {name: 'Sửa lần 2'})
  await sleep(70)

  const puts = server.requests.filter(r => r.method === 'PUT')
  assert.equal(puts.length - beforePuts, 1)
  assert.equal(puts.at(-1).body.name, 'Sửa lần 2')
  assert.equal(server.rows.get(p.id).revision, 2)
})

test('users and guests are isolated and guest projects require explicit adoption', async () => {
  const shelf = memoryShelf()
  const server = fakeServer()
  let who = 'guest', seq = 0, tick = 1_700_000_400
  const store = createProjectStore({
    shelf, call: server.call, identity: () => who, now: () => ++tick,
    uuid: () => `40000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`, delay: 10, onlineTarget: null,
  })

  const guestProj = await store.createProject({name: 'Bản khách', draft: makeDraft('Bản khách')})
  await store.syncProjects()
  assert.equal(server.requests.length, 0)

  // Signing in as user 1 must not automatically absorb guest projects.
  who = '1'
  assert.deepEqual(await store.listProjects(), [])
  assert.equal(await store.openProject(guestProj.id), null)

  // Explicit adoption moves guest projects to user 1 only once.
  assert.equal(await store.adoptGuestProjects(), 1)
  assert.equal(await store.adoptGuestProjects(), 0)
  assert.equal((await store.listProjects()).length, 1)
  await store.syncProjects()
  assert.equal(server.rows.size, 1)

  // User 2 cannot see user 1's projects.
  who = '2'
  assert.deepEqual(await store.listProjects(), [])
})

test('importOldDraft migrates localStorage draft once without deleting the original', async () => {
  await withMockLocalStorage(async () => {
    setDraftOwner(null)
    const oldPayload = JSON.stringify({
      ...makeDraft('Mái cũ từ localStorage', {
        roof_polygon: [{x: 0, y: 0}, {x: 10, y: 0}, {x: 10, y: 8}, {x: 0, y: 8}],
      }),
      sample: false,
    })
    globalThis.localStorage.setItem(draftKey(), oldPayload)

    const shelf = memoryShelf()
    const server = fakeServer()
    let seq = 0
    const store = createProjectStore({
      shelf, call: server.call, now: () => 1_700_000_500,
      uuid: () => `50000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`, delay: 10, onlineTarget: null,
    })

    const [first, concurrent] = await Promise.all([store.importOldDraft(), store.importOldDraft()])
    assert.ok(first)
    assert.equal(concurrent, null)
    assert.equal(first.name, 'Mái cũ từ localStorage')
    assert.equal(globalThis.localStorage.getItem(draftKey()), oldPayload)
    assert.equal(await store.importOldDraft(), null)
    assert.equal((await store.listProjects()).length, 1)
  })
})

test('removeProject requires archived flag and duplicate creates a draft copy', async () => {
  const shelf = memoryShelf()
  const server = fakeServer()
  let seq = 0, tick = 1_700_000_600
  const store = createProjectStore({
    shelf, call: server.call, identity: () => '1', now: () => ++tick,
    uuid: () => `60000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`, delay: 10, onlineTarget: null,
  })

  const p = await store.createProject({name: 'Nhà anh Sơn', draft: makeDraft('Nhà anh Sơn')})
  await store.syncProjects()
  const dup = await store.duplicateProject(p.id)
  assert.equal(dup.name, 'Nhà anh Sơn · bản sao')
  assert.equal(dup.status, 'draft')
  assert.equal(dup.revision, 1)

  await assert.rejects(() => store.removeProject(p.id), /cất dự án/i)
  await store.saveProject(p.id, {archived: true})
  await store.removeProject(p.id)
  assert.equal(await store.openProject(p.id), null)
  assert.equal(server.rows.has(p.id), false)
})

test('concurrent sync calls never push the same project twice in parallel', async () => {
  const shelf = memoryShelf()
  const server = fakeServer()
  let active = 0, maxActive = 0, seq = 0, tick = 1_700_000_700
  const slowCall = async (url, init) => {
    active++
    maxActive = Math.max(maxActive, active)
    await sleep(25)
    try {
      return await server.call(url, init)
    } finally {
      active--
    }
  }
  const store = createProjectStore({
    shelf, call: slowCall, identity: () => '1', now: () => ++tick,
    uuid: () => `70000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`, delay: 10, onlineTarget: null,
  })

  const p = await store.createProject({name: 'Đồng bộ đơn tuyến', draft: makeDraft('Đồng bộ đơn tuyến')})
  await Promise.all([store.syncProjects(), store.syncProjects()])
  assert.equal(maxActive, 1)
  assert.equal(server.requests.filter(r => r.method === 'POST').length, 1)
  assert.equal((await shelf.get('1', p.id)).sync, 'synced')
})

// ── Vòng 2 tests (items 1..7) ───────────────────────────────────────────────

test('item 1: controlled interleavings never lose concurrent edits or cause spurious 409 forks', async () => {
  const baseShelf = memoryShelf()
  const server = fakeServer()

  let nextGetGate = null
  let nextPutFetchGate = null
  let getCount = 0

  const controlledShelf = {
    all: owner => baseShelf.all(owner),
    async get(owner, id) {
      getCount++
      if (nextGetGate) {
        const gate = nextGetGate
        nextGetGate = null
        gate.started.resolve()
        await gate.release.promise
      }
      return baseShelf.get(owner, id)
    },
    put: (owner, project) => baseShelf.put(owner, project),
    delete: (owner, id) => baseShelf.delete(owner, id),
  }

  const controlledCall = async (url, init) => {
    if ((init?.method || 'GET') === 'PUT' && nextPutFetchGate) {
      const gate = nextPutFetchGate
      nextPutFetchGate = null
      gate.started.resolve()
      await gate.release.promise
    }
    return server.call(url, init)
  }

  let seq = 0, tick = 1_700_001_000
  const store = createProjectStore({
    shelf: controlledShelf,
    call: controlledCall,
    identity: () => '1',
    now: () => ++tick,
    uuid: () => `80000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`,
    delay: 1_000_000,
    onlineTarget: null,
  })

  const p = await store.createProject({name: 'Ban đầu', draft: makeDraft('Ban đầu')})
  await store.syncProjects()

  // Interleaving A: two concurrent saveProject calls (draft vs thumb) while the first pauses inside shelf.get.
  const thumbData = 'data:image/png;base64,iVBORw0KGgo='
  const draftA = makeDraft('Nháp mới A')
  const gateA = {started: deferred(), release: deferred()}
  nextGetGate = gateA
  const saveDraftTask = store.saveProject(p.id, {draft: draftA})
  await gateA.started.promise
  const saveThumbTask = store.saveProject(p.id, {thumb: thumbData})
  await flushTicks(10)
  gateA.release.resolve()
  await Promise.all([saveDraftTask, saveThumbTask])

  const afterA = await baseShelf.get('1', p.id)
  assert.deepEqual(afterA.draft, draftA)
  assert.equal(afterA.thumb, thumbData)
  await store.syncProjects()
  assert.equal(server.rows.get(p.id).thumb, thumbData)
  assert.deepEqual(server.rows.get(p.id).draft, draftA)

  // Interleaving B: saveProject pauses mid-shelf.get while in-flight PUT finishes -> pushOne waits for lock,
  // sees the new content, updates only revision + keeps 'dirty', and pushes the new edit with no 409/fork.
  await store.saveProject(p.id, {name: 'Bản 1'})
  const putGateB = {started: deferred(), release: deferred()}
  nextPutFetchGate = putGateB
  const syncTaskB = store.syncProjects()
  await putGateB.started.promise

  const saveGateB = {started: deferred(), release: deferred()}
  nextGetGate = saveGateB
  const saveTaskB = store.saveProject(p.id, {name: 'Bản 2'})
  await saveGateB.started.promise

  // Let PUT('Bản 1') resolve while saveProject('Bản 2') holds the per-item lock mid-get.
  putGateB.release.resolve()
  await flushTicks(15)
  saveGateB.release.resolve()
  await Promise.all([saveTaskB, syncTaskB])

  const afterB = await baseShelf.get('1', p.id)
  assert.equal(afterB.name, 'Bản 2')
  assert.equal(afterB.sync, 'synced')
  assert.equal(server.rows.get(p.id).name, 'Bản 2')
  assert.equal((await baseShelf.all('1')).length, 1)
  assert.equal(server.requests.filter(r => r.status === 409).length, 0)

  // Interleaving C: pushOne holds the lock mid-shelf.get while applying PUT response; saveProject queues
  // behind it so it reads the new revision and never sends a stale revision.
  await store.saveProject(p.id, {name: 'Bản 3'})
  const putGateC = {started: deferred(), release: deferred()}
  nextPutFetchGate = putGateC
  const syncTaskC = store.syncProjects()
  await putGateC.started.promise

  const applyGateC = {started: deferred(), release: deferred()}
  nextGetGate = applyGateC
  putGateC.release.resolve()
  await applyGateC.started.promise

  const getsBeforeSaveC = getCount
  const saveTaskC = store.saveProject(p.id, {name: 'Bản 4'})
  await flushTicks(15)
  // saveProject must still be waiting on the lock, not reading stale state in parallel.
  assert.equal(getCount, getsBeforeSaveC)

  applyGateC.release.resolve()
  await Promise.all([syncTaskC, saveTaskC])
  await store.syncProjects()

  const afterC = await baseShelf.get('1', p.id)
  assert.equal(afterC.name, 'Bản 4')
  assert.equal(afterC.sync, 'synced')
  assert.equal(afterC.revision, server.rows.get(p.id).revision)
  assert.equal(server.rows.get(p.id).name, 'Bản 4')
  assert.equal((await baseShelf.all('1')).length, 1)
  assert.equal(server.requests.filter(r => r.status === 409).length, 0)
})

test('item 1: 200 seeded randomized concurrency rounds match last save on shelf and server with zero forks', async () => {
  const rng = mulberry32(0x501a4097)
  const statuses = ['draft', 'quoted', 'signed', 'installed', 'lost']

  for (let round = 0; round < 200; round++) {
    const baseShelf = memoryShelf()
    const server = fakeServer()
    const queue = []

    const yieldStep = () => {
      const d = deferred()
      queue.push(() => d.resolve())
      return d.promise
    }

    const asyncShelf = {
      async all(owner) {
        await yieldStep()
        const res = await baseShelf.all(owner)
        await yieldStep()
        return res
      },
      async get(owner, id) {
        await yieldStep()
        const res = await baseShelf.get(owner, id)
        await yieldStep()
        return res
      },
      async put(owner, project) {
        await yieldStep()
        await baseShelf.put(owner, project)
        await yieldStep()
      },
      async delete(owner, id) {
        await yieldStep()
        await baseShelf.delete(owner, id)
        await yieldStep()
      },
    }

    const asyncCall = async (url, init) => {
      await yieldStep()
      const res = await server.call(url, init)
      await yieldStep()
      return res
    }

    const drainUntil = async promise => {
      let done = false
      let failure = null
      const tracked = promise.then(
        () => { done = true },
        err => { done = true; failure = err },
      )
      let steps = 0
      while (!done) {
        for (let k = 0; k < 8; k++) await Promise.resolve()
        if (done) break
        if (queue.length === 0) {
          await new Promise(resolve => setImmediate(resolve))
          if (done) break
          if (queue.length === 0) throw new Error(`Round ${round}: scheduler stalled with empty queue`)
        }
        const pick = Math.floor(rng() * queue.length)
        const [run] = queue.splice(pick, 1)
        run()
        if (++steps > 50_000) throw new Error(`Round ${round}: scheduler step limit exceeded`)
      }
      await tracked
      if (failure) throw failure
    }

    let seq = 0, tick = 1_700_100_000 + round * 100
    const store = createProjectStore({
      shelf: asyncShelf,
      call: asyncCall,
      identity: () => '1',
      now: () => ++tick,
      uuid: () => `81000000-0000-4000-8000-${String(round * 100 + (++seq)).padStart(12, '0')}`,
      delay: 1_000_000,
      onlineTarget: null,
    })

    const initialDraft = makeDraft(`R${round}-init`)
    const createPromise = store.createProject({name: `R${round}-init`, place: 'TP.HCM', draft: initialDraft})
    await drainUntil(createPromise)
    const created = await createPromise

    if (rng() < 0.5) {
      await drainUntil(store.syncProjects())
    }

    const expected = {
      name: created.name,
      place: created.place,
      status: created.status,
      archived: created.archived,
      thumb: created.thumb,
      draft: structuredClone(created.draft),
    }

    const opCount = 5 + Math.floor(rng() * 6)
    const tasks = []
    let launched = 0
    let saveCounter = 0

    while (launched < opCount || queue.length > 0) {
      if (launched < opCount && (queue.length === 0 || rng() < 0.45)) {
        const roll = rng()
        if (roll < 0.58) {
          saveCounter++
          const patch = {}
          const mode = Math.floor(rng() * 5)
          if (mode === 0 || rng() < 0.35) {
            patch.name = `R${round}-S${saveCounter}`
            expected.name = patch.name
          }
          if (mode === 1 || rng() < 0.3) {
            patch.draft = makeDraft(`R${round}-D${saveCounter}`, {roof_width_m: 10 + saveCounter})
            expected.draft = structuredClone(patch.draft)
          }
          if (mode === 2 || rng() < 0.3) {
            patch.thumb = saveCounter % 2 === 0 ? null : `data:image/png;base64,${Buffer.from(`r${round}s${saveCounter}`).toString('base64')}`
            expected.thumb = patch.thumb
          }
          if (mode === 3 || rng() < 0.25) {
            patch.status = statuses[Math.floor(rng() * statuses.length)]
            expected.status = patch.status
          }
          if (mode === 4 || rng() < 0.2) {
            patch.place = `Khu ${saveCounter}`
            expected.place = patch.place
            patch.archived = saveCounter % 3 === 0
            expected.archived = patch.archived
          }
          tasks.push(store.saveProject(created.id, patch))
        } else if (roll < 0.76) {
          tasks.push(store.syncProjects())
        } else if (roll < 0.86) {
          tasks.push(store.flushProjects())
        } else if (roll < 0.93) {
          tasks.push(store.openProject(created.id))
        } else {
          tasks.push(store.listProjects())
        }
        launched++
      } else {
        const pick = Math.floor(rng() * queue.length)
        const [run] = queue.splice(pick, 1)
        run()
      }
      for (let k = 0; k < 6; k++) await Promise.resolve()
    }

    await drainUntil(Promise.all(tasks))
    await drainUntil(store.syncProjects())

    const allLocal = await baseShelf.all('1')
    assert.equal(allLocal.length, 1, `Round ${round}: expected 1 local project (no forks), got ${allLocal.length}`)
    assert.equal(server.rows.size, 1, `Round ${round}: expected 1 server project (no forks), got ${server.rows.size}`)
    assert.equal(server.requests.filter(r => r.status === 409).length, 0, `Round ${round}: unexpected 409`)

    const localFinal = allLocal[0]
    const serverFinal = server.rows.get(created.id)
    assert.equal(localFinal.sync, 'synced', `Round ${round}: local should be synced`)
    assert.equal(localFinal.sync_error, undefined, `Round ${round}: unexpected sync_error`)
    assert.equal(localFinal.revision, serverFinal.revision, `Round ${round}: revision mismatch`)

    for (const field of ['name', 'place', 'status', 'archived', 'thumb']) {
      assert.equal(localFinal[field], expected[field], `Round ${round}: local.${field} mismatch`)
      assert.equal(serverFinal[field], expected[field], `Round ${round}: server.${field} mismatch`)
    }
    assert.deepEqual(localFinal.draft, expected.draft, `Round ${round}: local.draft mismatch`)
    assert.deepEqual(serverFinal.draft, expected.draft, `Round ${round}: server.draft mismatch`)
  }
})

test('item 2: lost PUT response causing 409 recognizes identical server payload (key-order independent) without forking', async () => {
  const shelf = memoryShelf()
  const server = fakeServer()
  let dropFirstPutResponse = true

  const flakyCall = async (url, init) => {
    const res = await server.call(url, init)
    if ((init?.method || 'GET') === 'PUT' && dropFirstPutResponse) {
      dropFirstPutResponse = false
      // Scramble JSON object key order on the server copy to prove comparison is key-order independent.
      const id = decodeURIComponent(url.split('/').pop())
      const stored = server.rows.get(id)
      const reorderedDraft = {
        sample: stored.draft.sample,
        panel: {power_w: stored.draft.panel.power_w, model: stored.draft.panel.model, manufacturer: stored.draft.panel.manufacturer},
        obstacles: stored.draft.obstacles,
        config: {
          roof_height_m: stored.draft.config.roof_height_m,
          roof_width_m: stored.draft.config.roof_width_m,
          longitude: stored.draft.config.longitude,
          latitude: stored.draft.config.latitude,
          project_name: stored.draft.config.project_name,
        },
      }
      server.rows.set(id, {...stored, draft: reorderedDraft})
      throw new TypeError('Connection reset after server commit')
    }
    return res
  }

  let seq = 0, tick = 1_700_002_000
  const store = createProjectStore({
    shelf, call: flakyCall, identity: () => '1', now: () => ++tick,
    uuid: () => `82000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`, delay: 1_000_000, onlineTarget: null,
  })

  const p = await store.createProject({name: 'Kho Đồng Nai', place: 'Biên Hòa', draft: makeDraft('Kho Đồng Nai')})
  await store.syncProjects()

  await store.saveProject(p.id, {
    name: 'Kho Đồng Nai v2',
    place: 'Long Thành',
    status: 'quoted',
    archived: true,
    draft: makeDraft('Kho Đồng Nai v2'),
  })

  // First sync: PUT commits on server (rev 2) but response is dropped.
  await store.syncProjects()
  assert.equal((await shelf.get('1', p.id)).sync, 'dirty')
  assert.equal((await shelf.get('1', p.id)).revision, 1)
  assert.equal(server.rows.get(p.id).revision, 2)

  // Second sync: PUT gets 409, fetches server copy, sees identical content -> marks synced without forking!
  await store.syncProjects()
  const all = await shelf.all('1')
  assert.equal(all.length, 1)
  assert.equal(all[0].id, p.id)
  assert.equal(all[0].sync, 'synced')
  assert.equal(all[0].revision, 2)
  assert.equal(all[0].name, 'Kho Đồng Nai v2')
  assert.equal(all[0].sync_error, undefined)
})

test('item 3a: 4xx errors store Vietnamese sync_error, stop retrying until edited, and clear once pushed', async () => {
  const shelf = memoryShelf()
  const server = fakeServer()
  let forced4xx = {status: 413, detail: 'Bản nháp dự án tối đa 3 MB.'}
  let postAttempts = 0

  const call = async (url, init) => {
    if ((init?.method || 'GET') === 'POST') {
      postAttempts++
      if (forced4xx) {
        const err = forced4xx
        return {ok: false, status: err.status, headers: new Headers(), async json() { return {detail: err.detail} }}
      }
    }
    return server.call(url, init)
  }

  const onlineTarget = new EventTarget()
  let seq = 0, tick = 1_700_003_000
  const store = createProjectStore({
    shelf, call, identity: () => '1', now: () => ++tick,
    uuid: () => `83000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`, delay: 1_000_000, onlineTarget,
  })

  const p = await store.createProject({name: 'Bản quá cỡ', draft: makeDraft('Bản quá cỡ')})
  await store.syncProjects()
  assert.equal(postAttempts, 1)
  assert.equal((await shelf.get('1', p.id)).sync_error, 'Bản nháp dự án tối đa 3 MB.')

  // Repeated syncProjects, flushProjects, and online events must NOT retry a 4xx-blocked project.
  await store.syncProjects()
  await store.flushProjects()
  onlineTarget.dispatchEvent(new Event('online'))
  await flushTicks(30)
  assert.equal(postAttempts, 1)

  // Editing unblocks retry; test 409 (300-project limit) as well.
  forced4xx = {status: 409, detail: 'Đã đạt giới hạn tối đa 300 dự án.'}
  await store.saveProject(p.id, {name: 'Bản quá cỡ (đã rút gọn)'})
  await store.syncProjects()
  assert.equal(postAttempts, 2)
  assert.equal((await shelf.get('1', p.id)).sync_error, 'Đã đạt giới hạn tối đa 300 dự án.')
  await store.syncProjects()
  assert.equal(postAttempts, 2)

  // Another edit + 422 validation error, then fix and succeed -> sync_error clears.
  forced4xx = {status: 422, detail: 'Bản nháp thiếu thông số tấm pin (panel).'}
  await store.saveProject(p.id, {name: 'Thử 422'})
  await store.syncProjects()
  assert.equal(postAttempts, 3)
  assert.equal((await shelf.get('1', p.id)).sync_error, 'Bản nháp thiếu thông số tấm pin (panel).')

  forced4xx = null
  await store.saveProject(p.id, {name: 'Bản hợp lệ'})
  await store.syncProjects()
  assert.equal(postAttempts, 4)
  const finalProj = await shelf.get('1', p.id)
  assert.equal(finalProj.sync, 'synced')
  assert.equal(finalProj.sync_error, undefined)
})

test('item 3b: 5xx and network failures retry at 5s, 20s, 60s, then every 60s and immediately on online', async () => {
  const scheduled = []
  const activeTimers = new Map()
  const origSetTimeout = globalThis.setTimeout
  const origClearTimeout = globalThis.clearTimeout
  let fakeId = 1

  globalThis.setTimeout = (fn, ms) => {
    const handle = {id: fakeId++, unref() {}}
    activeTimers.set(handle, {fn, ms})
    scheduled.push({handle, fn, ms})
    return handle
  }
  globalThis.clearTimeout = handle => {
    activeTimers.delete(handle)
  }

  const onlineTarget = new EventTarget()
  try {
    const shelf = memoryShelf()
    const server = fakeServer()
    let mode = '500'

    const call = async (url, init) => {
      if (mode === '500') return {ok: false, status: 503, headers: new Headers(), async json() { return {detail: 'Tạm gián đoạn'} }}
      if (mode === 'offline') throw new TypeError('Failed to fetch')
      return server.call(url, init)
    }

    let seq = 0, tick = 1_700_003_500
    const store = createProjectStore({
      shelf, call, identity: () => '1', now: () => ++tick,
      uuid: () => `84000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`,
      delay: 1500,
      onlineTarget,
    })

    const p = await store.createProject({name: 'Thử lại tự động', draft: makeDraft('Thử lại tự động')})
    await store.syncProjects()

    const retryDelaysSeen = []
    for (let i = 0; i < 4; i++) {
      const latest = scheduled.at(-1)
      assert.ok(activeTimers.has(latest.handle), `expected active retry timer on attempt ${i}`)
      retryDelaysSeen.push(latest.ms)
      activeTimers.delete(latest.handle)
      latest.fn()
      await flushTicks(50)
    }
    assert.deepEqual(retryDelaysSeen, [5000, 20000, 60000, 60000])
    assert.equal((await shelf.get('1', p.id)).sync_error, undefined)

    // Network failure continues retrying every 60s.
    mode = 'offline'
    const offlineTimer = scheduled.at(-1)
    assert.equal(offlineTimer.ms, 60000)
    activeTimers.delete(offlineTimer.handle)
    offlineTimer.fn()
    await flushTicks(50)
    const pendingBeforeOnline = scheduled.at(-1)
    assert.equal(pendingBeforeOnline.ms, 60000)
    assert.ok(activeTimers.has(pendingBeforeOnline.handle))

    // Firing 'online' immediately pushes without waiting for the 60s timer.
    mode = 'ok'
    onlineTarget.dispatchEvent(new Event('online'))
    await flushTicks(60)

    assert.equal(activeTimers.has(pendingBeforeOnline.handle), false)
    const synced = await shelf.get('1', p.id)
    assert.equal(synced.sync, 'synced')
    assert.equal(server.rows.get(p.id).name, 'Thử lại tự động')
  } finally {
    globalThis.setTimeout = origSetTimeout
    globalThis.clearTimeout = origClearTimeout
  }
})

test('item 4: importOldDraft skips empty drafts without roof or obstacles and marks migrated', async () => {
  await withMockLocalStorage(async () => {
    setDraftOwner(null)
    const emptyDraft = makeDraft('Bản rỗng', {
      roof_polygon: [{x: 0, y: 0}, {x: 5, y: 0}],
      roof_faces: [],
    }, [])
    globalThis.localStorage.setItem(draftKey(), JSON.stringify(emptyDraft))

    const shelf = memoryShelf()
    const server = fakeServer()
    let seq = 0
    const store = createProjectStore({
      shelf, call: server.call, now: () => 1_700_004_000,
      uuid: () => `85000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`, delay: 10, onlineTarget: null,
    })

    const result = await store.importOldDraft()
    assert.equal(result, null)
    assert.equal((await shelf.all('guest')).length, 0)
    assert.ok(globalThis.localStorage.getItem(`${draftKey()}:imported-v1`))

    // Already marked migrated: a later call returns null even if localStorage changes.
    const filledDraft = makeDraft('Có mái', {
      roof_polygon: [{x: 0, y: 0}, {x: 10, y: 0}, {x: 10, y: 8}, {x: 0, y: 8}],
    })
    globalThis.localStorage.setItem(draftKey(), JSON.stringify(filledDraft))
    assert.equal(await store.importOldDraft(), null)
    assert.equal((await shelf.all('guest')).length, 0)

    // Draft with roof_faces (even without roof_polygon) or with obstacles IS imported for another user.
    setDraftOwner(42)
    const facesOnlyDraft = makeDraft('Có roof_faces', {
      roof_polygon: [],
      roof_faces: [{id: 'f1', label: 'Mái Đông', polygon: [{x: 0, y: 0}, {x: 5, y: 0}, {x: 5, y: 4}], elevation_m: 3, tilt_deg: 10, azimuth_deg: 90, installable: true}],
    })
    globalThis.localStorage.setItem(draftKey(), JSON.stringify(facesOnlyDraft))
    const importedFaces = await store.importOldDraft()
    assert.ok(importedFaces)
    assert.equal(importedFaces.name, 'Có roof_faces')

    setDraftOwner(43)
    const obstacleOnlyDraft = makeDraft('Có vật cản', {roof_polygon: [], roof_faces: []}, [{id: 'o1', label: 'Bồn nước', x: 1, y: 1, width_m: 1, depth_m: 1, height_m: 2, scope: 'roof', source: 'manual', confidence: 1, confirmed: true}])
    globalThis.localStorage.setItem(draftKey(), JSON.stringify(obstacleOnlyDraft))
    const importedObs = await store.importOldDraft()
    assert.ok(importedObs)
    assert.equal(importedObs.name, 'Có vật cản')
    setDraftOwner(null)
  })
})

test('item 5: deriveSummary calculates polygon area for L-shaped roofs instead of bounding box', async () => {
  // L-shaped roof inside a 10x10 bounding box (bbox = 100 m2, true polygon area = 64 m2).
  const lShape = [
    {x: 0, y: 0},
    {x: 10, y: 0},
    {x: 10, y: 4},
    {x: 4, y: 4},
    {x: 4, y: 10},
    {x: 0, y: 10},
  ]
  const lDraft = makeDraft('Mái chữ L', {roof_width_m: 10, roof_height_m: 10, roof_polygon: lShape})
  assert.equal(deriveSummary(lDraft).roof_m2, 64)

  const shelf = memoryShelf()
  const server = fakeServer()
  let seq = 0
  const store = createProjectStore({
    shelf, call: server.call, identity: () => '1', now: () => 1_700_005_000,
    uuid: () => `86000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`, delay: 10, onlineTarget: null,
  })
  const created = await store.createProject({name: 'Mái chữ L', draft: lDraft})
  assert.equal(created.summary.roof_m2, 64)

  // When roof_polygon has fewer than 3 points, fall back to roof_width_m * roof_height_m.
  const rectDraft = makeDraft('Mái chưa vẽ đa giác', {roof_width_m: 10, roof_height_m: 8, roof_polygon: [{x: 0, y: 0}, {x: 10, y: 0}]})
  assert.equal(deriveSummary(rectDraft).roof_m2, 80)
})

test('item 6: conflict state self-heals to synced on subsequent push without creating a second fork', async () => {
  const shelf = memoryShelf()
  const server = fakeServer()
  let failGet = true

  const call = async (url, init) => {
    if ((init?.method || 'GET') === 'GET' && failGet) {
      return {ok: false, status: 502, headers: new Headers(), async json() { return {detail: 'Bad gateway'} }}
    }
    return server.call(url, init)
  }

  let seq = 0, tick = 1_700_006_000
  const store = createProjectStore({
    shelf, call, identity: () => '1', now: () => ++tick,
    uuid: () => `87000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`,
    delay: 1_000_000,
    retryDelays: [1_000_000],
    onlineTarget: null,
  })

  const origId = '87000000-0000-4000-8000-000000000099'
  const forkId = '87000000-0000-4000-8000-000000000100'
  server.rows.set(origId, {
    id: origId, owner: '1', name: 'Bản máy chủ mới nhất', place: 'Đà Nẵng',
    status: 'signed', archived: false, created_at: 1_700_005_900, updated_at: 1_700_005_950,
    revision: 4, summary: {roof_m2: 80}, draft: makeDraft('Bản máy chủ mới nhất'), thumb: null,
  })
  await shelf.put('1', {
    id: origId, name: 'Bản cũ xung đột', place: 'Đà Nẵng', status: 'draft', archived: false,
    created_at: 1_700_005_900, updated_at: 1_700_005_910, revision: 1, summary: {roof_m2: 80},
    draft: makeDraft('Bản cũ xung đột'), thumb: null, sync: 'conflict',
  })
  await shelf.put('1', {
    id: forkId, name: 'Bản cũ xung đột · bản trên máy này', place: 'Đà Nẵng', status: 'draft', archived: false,
    created_at: 1_700_005_920, updated_at: 1_700_005_920, revision: 1, summary: {roof_m2: 80},
    draft: makeDraft('Bản tách sẵn'), thumb: null, sync: 'synced',
  })

  // While GET fails with 502, conflict stays marked and does NOT create another fork.
  await store.syncProjects()
  assert.equal((await shelf.get('1', origId)).sync, 'conflict')
  assert.equal((await shelf.all('1')).length, 2)

  // Once server is reachable, next push heals 'conflict' -> 'synced' with server copy and zero extra forks.
  failGet = false
  await store.syncProjects()
  const healed = await shelf.get('1', origId)
  assert.equal(healed.sync, 'synced')
  assert.equal(healed.revision, 4)
  assert.equal(healed.name, 'Bản máy chủ mới nhất')
  assert.equal(healed.draft.config.project_name, 'Bản máy chủ mới nhất')
  assert.equal((await shelf.all('1')).length, 2)
})

test('item 7: flushProjects immediately pushes pending debounced saves without waiting 1.5s', async () => {
  const shelf = memoryShelf()
  const server = fakeServer()
  let seq = 0, tick = 1_700_007_000
  const store = createProjectStore({
    shelf, call: server.call, identity: () => '1', now: () => ++tick,
    uuid: () => `88000000-0000-4000-8000-${String(++seq).padStart(12, '0')}`,
    delay: 1500,
    onlineTarget: null,
  })

  const p1 = await store.createProject({name: 'Dự án 1', draft: makeDraft('Dự án 1')})
  const p2 = await store.createProject({name: 'Dự án 2', draft: makeDraft('Dự án 2')})
  assert.equal(server.rows.size, 0)

  const t0 = Date.now()
  await store.flushProjects()
  assert.ok(Date.now() - t0 < 500, 'flushProjects must not wait for 1.5s debounce')
  assert.equal(server.rows.size, 2)

  // Save inside the 1.5s debounce window, then flush immediately (as on visibilitychange=hidden).
  await store.saveProject(p1.id, {name: 'Dự án 1 · lưu gấp'})
  await store.saveProject(p2.id, {status: 'quoted'})
  assert.equal(server.rows.get(p1.id).name, 'Dự án 1')

  await store.flushProjects()
  assert.equal(server.rows.get(p1.id).name, 'Dự án 1 · lưu gấp')
  assert.equal(server.rows.get(p2.id).status, 'quoted')
  assert.equal((await shelf.get('1', p1.id)).sync, 'synced')
  assert.equal((await shelf.get('1', p2.id)).sync, 'synced')
})
