import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'

const {
  readDraft,
  writeDraft,
  draftSummary,
  designKey,
  electricalInputKey,
  draftFingerprint,
  MAX_DRAFT_JSON_BYTES,
} = await loadTs('projectDraft')
const {
  computeThumbViewport,
  projectToThumb,
  projectThumb,
  THUMB_WIDTH,
  THUMB_HEIGHT,
  THUMB_MARGIN,
} = await loadTs('projectThumb')
const {defaultEconomics, calculateEconomics} = await loadTs('economics')
const {defaultElectricalSettings} = await loadTs('electricalTypes')
const {emptySurvey} = await loadTs('siteSurvey')

const DEFAULT_CONFIG = {
  irradiance_reference_tilt_deg: 0,
  irradiance_reference_azimuth_deg: 180,
  project_name: 'Dự án mới',
  dimensions_source: 'assumed',
  dimensions_verified: false,
  calibration_reference_m: null,
  latitude: 10.7769,
  longitude: 106.7009,
  roof_width_m: 12,
  roof_height_m: 9,
  roof_azimuth_deg: 180,
  roof_tilt_deg: 0,
  north_rotation_deg: 0,
  roof_elevation_m: 6,
  roof_polygon: [],
  roof_faces: [],
  roof_openings: [],
  geometry_confirmed: false,
  setback_m: 0.35,
  panel_gap_m: 0.08,
  obstacle_clearance_m: 0.25,
  annual_irradiance_kwh_m2: 1581,
  performance_ratio: 0.82,
  budget_vnd: 120_000_000,
}

const DEFAULT_PANEL = {
  manufacturer: 'LONGi',
  model: 'Hi-MO 6 · 580 W',
  width_m: 1.134,
  height_m: 2.278,
  power_w: 580,
  price_vnd: 2_650_000,
  voc_v: 52.21,
  vmp_v: 44.06,
  imp_a: 13.17,
}

const DEFAULTS = {config: DEFAULT_CONFIG, panel: DEFAULT_PANEL}

function sampleDesign(panelCount = 12) {
  const panels = Array.from({length: panelCount}, (_, i) => ({
    id: `p-${i + 1}`,
    x: 0.5 + (i % 4) * 2.4,
    y: 0.5 + Math.floor(i / 4) * 1.3,
    width_m: 2.278,
    height_m: 1.134,
    rotation_deg: 0,
    annual_energy_kwh: 820,
    shading_loss_pct: 3.5,
    preserved: false,
  }))
  const kwp = (panelCount * 580) / 1000
  const kwh = panelCount * 820
  return {
    objective: 'max_energy',
    panels,
    metrics: {
      panel_count: panelCount,
      peak_power_kwp: kwp,
      annual_energy_kwh: kwh,
      annual_energy_mwh: kwh / 1000,
      estimated_cost_vnd: panelCount * 2_650_000,
      average_shading_loss_pct: 3.5,
      roof_utilization_pct: 48.2,
      preserved_panel_count: 0,
      layout_preservation_rate_pct: 0,
    },
    warnings: [],
    solver_status: 'OPTIMAL',
  }
}

function makeFullState() {
  const config = {
    ...DEFAULT_CONFIG,
    project_name: 'Nhà anh Minh',
    latitude: 10.8012345,
    longitude: 106.7123456,
    roof_width_m: 14,
    roof_height_m: 8,
    roof_polygon: [{x: 0, y: 0}, {x: 14, y: 0}, {x: 14, y: 8}, {x: 0, y: 8}],
    dimensions_source: 'reference',
    geometry_confirmed: true,
    target_energy_kwh_year: 9000,
  }
  const obstacles = [
    {
      id: 'tank-1',
      label: 'Bồn nước',
      kind: 'tank',
      x: 11,
      y: 6,
      width_m: 1.5,
      depth_m: 1.5,
      height_m: 1.4,
      scope: 'roof',
      source: 'manual',
      confidence: 1,
      confirmed: true,
    },
  ]
  const panel = {...DEFAULT_PANEL}
  const objective = 'max_energy'
  const result = sampleDesign(12)
  const designState = {
    result,
    key: designKey(config, obstacles, panel, objective),
    snapshot: {
      config: structuredClone(config),
      obstacles: structuredClone(obstacles),
      panel: structuredClone(panel),
      objective,
    },
  }
  const economics = {...defaultEconomics(), monthly_use_kwh: 650, sell_surplus: false}
  const siteSurvey = {...emptySurvey(), roof_material: 'metal', wind_zone: 'II', site_visit: true}
  const electricalSettings = {...defaultElectricalSettings(), grid_phase: 'single', home_run_m: 22}
  const electrical = {
    key: electricalInputKey(siteSurvey, economics.sell_surplus, electricalSettings),
    result: {
      valid: true,
      inverter: {
        id: 'inv-1',
        manufacturer: 'Sungrow',
        model: 'SG6.0RS',
        phase: 'single',
        ac_rated_w: 6000,
        max_dc_power_w: 9000,
        max_dc_voltage_v: 600,
        mppt_min_v: 80,
        mppt_max_v: 560,
        start_voltage_v: 100,
        mppt_count: 2,
        strings_per_mppt: 1,
        max_current_per_mppt_a: 16,
        max_short_circuit_per_mppt_a: 20,
        price_vnd: 18_000_000,
        source: 'ref',
      },
      inverter_count: 1,
      phase: 'single',
      dc_kwp: 6.96,
      ac_kw: 6,
      dc_ac_ratio: 1.16,
      string_min: 4,
      string_max: 11,
      strings: [],
      mppts: [],
      unassigned_panel_ids: [],
      checks: [],
      bom: [],
      cost_by_group: {},
      options: [],
      assumptions: [],
      summary: '1× SG6.0RS',
    },
  }
  return {
    config,
    obstacles,
    panel,
    sample: false,
    objective,
    designState,
    extras: {
      economics,
      siteSurvey,
      datum: {vertex_index: 2, description: 'Góc tường cầu thang'},
      electricalSettings,
      electrical,
      sourceName: 'drone.jpg',
      kind: 'drone',
      calibration: null,
      approved: 3,
      irradianceSource: 'PVGIS-SARAH3 · 1.620 kWh/m²/năm',
      sourceImage: 'data:image/png;base64,iVBORw0KGgo=',
      referenceImage: 'data:image/jpeg;base64,/9j/4AAQSkZJRg==',
    },
  }
}

test('draft rejects outdated electrical results while keeping edited settings and the layout', () => {
  const stored = writeDraft(makeFullState())
  const {electricalSettings, electrical, siteSurvey} = stored.extras
  const restore = changes => readDraft({...stored, extras: {...stored.extras, ...changes}}, DEFAULTS)
  for (const patch of [{inverter_id: 'different'}, {home_run_m: 32}, {ac_run_m: 50}, {grid_phase: 'three'}, {max_ac_kw: 4}]) {
    const edited = {...electricalSettings, ...patch}
    const restored = restore({electricalSettings: edited})
    assert.deepEqual(restored.extras.electricalSettings, edited)
    assert.equal(restored.extras.electrical, null)
    assert.ok(restored.designState)
  }
  assert.equal(restore({siteSurvey: null, electricalSettings: {...electricalSettings, grid_voltage_v: 230}}).extras.electrical, null)
  assert.equal(restore({siteSurvey: {...siteSurvey, site_visit: false}}).extras.electrical, null)
  assert.equal(restore({economics: {...stored.extras.economics, sell_surplus: true}}).extras.electrical, null)
  const legacy = {...electrical, key: JSON.stringify({survey: siteSurvey, zero: true})}
  assert.equal(restore({electrical: legacy}).extras.electrical, null)
  const settings = {...electricalSettings, custom_inverter: electrical.result.inverter}
  const key = electricalInputKey(siteSurvey, false, settings)
  assert.equal(key, electricalInputKey(siteSurvey, false, Object.fromEntries(Object.entries(settings).reverse())))
  assert.notEqual(key, electricalInputKey(siteSurvey, false, {...settings, custom_inverter: {...settings.custom_inverter, mppt_count: 3}}))
})

test('writeDraft -> JSON -> readDraft round-trip preserves content and keeps design fresh', () => {
  const state = makeFullState()
  const stored = writeDraft(state)
  // Scramble top-level config key order to simulate server serialization.
  const raw = JSON.parse(JSON.stringify(stored))
  raw.config = Object.fromEntries(Object.entries(raw.config).reverse())

  const restored = readDraft(raw, DEFAULTS)
  assert.equal(restored.config.project_name, 'Nhà anh Minh')
  assert.equal(restored.config.roof_width_m, 14)
  assert.equal(restored.obstacles.length, 1)
  assert.equal(restored.obstacles[0].id, 'tank-1')
  assert.equal(restored.objective, 'max_energy')
  assert.ok(restored.designState)
  assert.equal(restored.designState.result.metrics.panel_count, 12)

  // Must NOT be stale when inputs did not change.
  const currentKey = designKey(restored.config, restored.obstacles, restored.panel, restored.objective)
  assert.equal(restored.designState.key, currentKey)

  // Extras survive round-trip.
  assert.equal(restored.extras.economics.monthly_use_kwh, 650)
  assert.equal(restored.extras.economics.sell_surplus, false)
  assert.equal(restored.extras.siteSurvey?.roof_material, 'metal')
  assert.equal(restored.extras.siteSurvey?.wind_zone, 'II')
  assert.deepEqual(restored.extras.datum, {vertex_index: 2, description: 'Góc tường cầu thang'})
  assert.equal(restored.extras.electricalSettings.home_run_m, 22)
  assert.equal(restored.extras.electrical?.result.inverter.model, 'SG6.0RS')
  assert.equal(restored.extras.approved, 3)
  assert.equal(restored.extras.sourceName, 'drone.jpg')
  assert.equal(restored.extras.sourceImage, 'data:image/png;base64,iVBORw0KGgo=')
  assert.equal(restored.extras.referenceImage, 'data:image/jpeg;base64,/9j/4AAQSkZJRg==')
  assert.equal(draftFingerprint(writeDraft(restored)), draftFingerprint(stored))
})

test('writeDraft omits evidence images when draft JSON would exceed 2.5 MB', () => {
  const state = makeFullState()
  state.extras.sourceImage = 'data:image/jpeg;base64,' + 'A'.repeat(2_600_000)
  const stored = writeDraft(state)
  const bytes = new TextEncoder().encode(JSON.stringify(stored)).length
  assert.ok(bytes <= MAX_DRAFT_JSON_BYTES, `expected <= 2.5 MB, got ${bytes}`)
  assert.equal(stored.evidence?.source_image, null)
  assert.equal(stored.evidence?.reference_image, null)
})

test('readDraft handles genuinely stale design and preserves staleness', () => {
  const state = makeFullState()
  // Modify roof after generating design so it is legitimately stale.
  state.config = {...state.config, roof_elevation_m: 9, geometry_confirmed: false}
  const restored = readDraft(JSON.parse(JSON.stringify(writeDraft(state))), DEFAULTS)
  assert.ok(restored.designState)
  const currentKey = designKey(restored.config, restored.obstacles, restored.panel, restored.objective)
  assert.notEqual(restored.designState.key, currentKey)
})

test('readDraft tolerates corrupt, missing, wrong-type and NaN inputs without throwing', () => {
  for (const garbage of [null, undefined, 42, 'bad', [], {config: 'oops', obstacles: 'nope', panel: null}]) {
    const d = readDraft(garbage, DEFAULTS)
    assert.equal(d.config.project_name, DEFAULT_CONFIG.project_name)
    assert.equal(d.config.roof_width_m, DEFAULT_CONFIG.roof_width_m)
    assert.deepEqual(d.obstacles, [])
    assert.equal(d.panel.power_w, DEFAULT_PANEL.power_w)
    assert.equal(d.designState, null)
  }

  const corrupted = {
    config: {
      project_name: '   ',
      latitude: Number.NaN,
      longitude: Infinity,
      roof_width_m: -5,
      roof_height_m: '10',
      performance_ratio: 5,
      roof_polygon: [{x: 0, y: 0}, {x: Number.NaN, y: 2}],
      yield_losses: {temperature_pct: 8, soiling_pct: Number.NaN},
      weather: {source: 'bad', annual_ghi_kwh_m2: Number.NaN, ghi: 'nope'},
    },
    obstacles: [
      null,
      {id: 'bad', x: Number.NaN, y: 1, width_m: 1, depth_m: 1, height_m: 1},
      {id: 'ok', label: 'Tum', x: 2, y: 3, width_m: 1.2, depth_m: 1.1, height_m: 2, scope: 'roof', source: 'invalid', confirmed: 'yes'},
    ],
    panel: {manufacturer: 123, width_m: 0, power_w: Number.NaN},
    sample: 'true',
    objective: 'nonexistent',
    design: {result: {panels: [{id: 'p1', x: Number.NaN}], metrics: {panel_count: 1}}, key: 'k', snapshot: {}},
    extras: {
      approved: -2,
      datum: {vertex_index: -5, description: 999},
      economics: {years: Number.NaN, cost_mode: 'itemized', costs: [{name: 'Inverter', amount: null}]},
      electrical: {key: 'k', result: 'broken'},
    },
  }
  const d = readDraft(corrupted, DEFAULTS)
  assert.equal(d.config.project_name, DEFAULT_CONFIG.project_name)
  assert.equal(d.config.latitude, DEFAULT_CONFIG.latitude)
  assert.equal(d.config.longitude, DEFAULT_CONFIG.longitude)
  assert.equal(d.config.roof_width_m, DEFAULT_CONFIG.roof_width_m)
  assert.equal(d.config.roof_height_m, DEFAULT_CONFIG.roof_height_m)
  assert.equal(d.config.performance_ratio, DEFAULT_CONFIG.performance_ratio)
  assert.deepEqual(d.config.roof_polygon, [])
  assert.equal(d.config.yield_losses, undefined)
  assert.equal(d.config.weather, undefined)
  assert.equal(d.obstacles.length, 1)
  assert.equal(d.obstacles[0].id, 'ok')
  assert.equal(d.obstacles[0].source, 'manual')
  assert.equal(d.obstacles[0].confirmed, false)
  assert.equal(d.panel.power_w, DEFAULT_PANEL.power_w)
  assert.equal(d.panel.width_m, DEFAULT_PANEL.width_m)
  assert.equal(d.sample, false)
  assert.equal(d.objective, 'max_energy')
  assert.equal(d.designState, null)
  assert.equal(d.extras.approved, null)
  assert.deepEqual(d.extras.datum, {vertex_index: 0, description: ''})
  assert.equal(d.extras.economics.years, 25)
  assert.equal(d.extras.economics.cost_mode, 'per_kwp')
  assert.equal(d.extras.electrical, null)
})

test('draftSummary omits missing fields (never writes 0) and describes the right next step', () => {
  const empty = readDraft(null, DEFAULTS)
  const s0 = draftSummary(empty)
  assert.equal(s0.step, 'Chưa khoanh mái')
  assert.equal('roof_m2' in s0, false)
  assert.equal('panels' in s0, false)
  assert.equal('kwp' in s0, false)
  assert.equal('kwh_year' in s0, false)
  assert.equal('cost_vnd' in s0, false)
  assert.equal('payback_years' in s0, false)

  const unconfirmed = {
    ...empty,
    config: {
      ...empty.config,
      roof_polygon: [{x: 0, y: 0}, {x: 10, y: 0}, {x: 10, y: 8}, {x: 0, y: 8}],
      dimensions_source: 'reference',
      geometry_confirmed: false,
    },
  }
  const s1 = draftSummary(unconfirmed)
  assert.equal(s1.step, 'Chờ xác nhận mặt bằng')
  assert.equal(s1.roof_m2, 80)
  assert.equal('panels' in s1, false)

  const state = makeFullState()
  const unapproved = {...state, extras: {...state.extras, approved: null}}
  const econ = calculateEconomics(
    unapproved.extras.economics,
    unapproved.designState.result.metrics.estimated_cost_vnd,
    unapproved.designState.result.metrics.annual_energy_kwh,
    unapproved.designState.result.metrics.peak_power_kwp,
    {latitude: unapproved.config.latitude},
  )
  const s2 = draftSummary(unapproved, econ)
  assert.equal(s2.step, 'Đã xếp 12 tấm')
  assert.equal(s2.panels, 12)
  assert.equal(s2.kwp, 6.96)
  assert.equal(s2.kwh_year, 9840)
  assert.equal(s2.roof_m2, 112)
  assert.ok(typeof s2.cost_vnd === 'number' && s2.cost_vnd > 0)
  assert.ok(typeof s2.payback_years === 'number' && s2.payback_years > 0)

  const s3 = draftSummary(state, econ)
  assert.equal(s3.step, 'Đã duyệt bản #3')

  // Numeric saving fallback when extras.economics is omitted
  const s4 = draftSummary({
    config: unapproved.config,
    obstacles: unapproved.obstacles,
    panel: unapproved.panel,
    objective: unapproved.objective,
    designState: unapproved.designState,
  }, 10_000_000)
  assert.equal(s4.payback_years, 3.2)

  // Zero-panel design never writes 0 fields
  const zeroDesign = sampleDesign(0)
  const sZero = draftSummary({
    ...unapproved,
    designState: {...unapproved.designState, result: zeroDesign},
  })
  assert.equal('panels' in sZero, false)
  assert.equal('kwp' in sZero, false)
  assert.equal('kwh_year' in sZero, false)
  assert.equal('cost_vnd' in sZero, false)
})

test('the project list never totals obsolete capacity or costs after a roof edit', () => {
  const state = makeFullState()
  const changed = {...state, config: {...state.config, budget_vnd: 12345678}}
  const summary = draftSummary(changed, {total: 32000000, payback: 5})
  assert.deepEqual(summary, {roof_m2: 112, step: 'Cần cập nhật phương án'})
})

test('computeThumbViewport fits roof with 12% margin and flips Y axis cleanly', () => {
  // Wide roof: constrained horizontally -> exact 12% left/right margin
  const wide = computeThumbViewport({
    roof_width_m: 20,
    roof_height_m: 6,
    roof_polygon: [{x: 0, y: 0}, {x: 20, y: 0}, {x: 20, y: 6}, {x: 0, y: 6}],
    roof_faces: [],
  })
  assert.equal(wide.width, THUMB_WIDTH)
  assert.equal(wide.height, THUMB_HEIGHT)
  const tl = projectToThumb(wide, {x: 0, y: 6})
  const br = projectToThumb(wide, {x: 20, y: 0})
  assert.ok(Math.abs(tl.x - THUMB_WIDTH * THUMB_MARGIN) < 1e-6)
  assert.ok(Math.abs(br.x - THUMB_WIDTH * (1 - THUMB_MARGIN)) < 1e-6)
  assert.ok(tl.y >= THUMB_HEIGHT * THUMB_MARGIN - 1e-6)
  assert.ok(br.y <= THUMB_HEIGHT * (1 - THUMB_MARGIN) + 1e-6)
  assert.ok(tl.y < br.y, 'world +Y should map upward (smaller canvas Y)')

  // Tall roof: constrained vertically -> exact 12% top/bottom margin
  const tall = computeThumbViewport({
    roof_width_m: 6,
    roof_height_m: 20,
    roof_polygon: [{x: 0, y: 0}, {x: 6, y: 0}, {x: 6, y: 20}, {x: 0, y: 20}],
    roof_faces: [],
  })
  const tallTop = projectToThumb(tall, {x: 3, y: 20})
  const tallBot = projectToThumb(tall, {x: 3, y: 0})
  assert.ok(Math.abs(tallTop.y - THUMB_HEIGHT * THUMB_MARGIN) < 1e-6)
  assert.ok(Math.abs(tallBot.y - THUMB_HEIGHT * (1 - THUMB_MARGIN)) < 1e-6)
  assert.ok(Math.abs(tallTop.x - THUMB_WIDTH / 2) < 1e-6)

  // Offset polygon centers on polygon bbox, not frame origin
  const poly = [{x: 2, y: 1}, {x: 12, y: 1}, {x: 12, y: 9}, {x: 2, y: 9}]
  const vpPoly = computeThumbViewport({roof_width_m: 14, roof_height_m: 10, roof_polygon: poly, roof_faces: []})
  const center = projectToThumb(vpPoly, {x: 7, y: 5})
  assert.ok(Math.abs(center.x - THUMB_WIDTH / 2) < 1e-6)
  assert.ok(Math.abs(center.y - THUMB_HEIGHT / 2) < 1e-6)

  // Degenerate/NaN dimensions never throw or yield NaN
  const safe = computeThumbViewport({roof_width_m: Number.NaN, roof_height_m: 0, roof_polygon: [], roof_faces: []})
  assert.ok(Number.isFinite(safe.scale) && safe.scale > 0)
})

test('projectThumb returns null safely without throwing when canvas/DOM is absent', async () => {
  const thumb = await projectThumb({config: DEFAULT_CONFIG, obstacles: []})
  assert.equal(thumb, null)
})
