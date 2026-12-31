import {roofStrengthFields,type RoofMeasurements} from './roofStrength'
import type {CalibrationRecord, Config, Design, Objective, Obstacle, Panel, PlacedPanel, Point, ProjectEvidence, RoofFace} from './studioTypes'
import type {ProjectSummary, StoredDraft} from './projectStore'
import {calculateEconomics, defaultEconomics, type CostItem, type CustomerType, type Economics} from './economics'
import {defaultElectricalSettings, type Electrical, type ElectricalSettings} from './electricalTypes'
import {emptySurvey, type SiteSurvey, type WindZone} from './siteSurvey'
import type {Datum} from './components/InstallationGuide'
import {inputFingerprint} from './projectArchive'
import {ringArea} from './roofEdit'
import {outerRoof} from './editorGeometry'

export type Snapshot = {config: Config; obstacles: Obstacle[]; panel: Panel; objective: Objective}
export type DesignState = {result: Design; key: string; snapshot: Snapshot}
export type SavedElectrical = {result: Electrical; key: string}
/** `works`: what must be done on the real roof before this drawing is true (chosen in "Nếu mà"). */
export type RoofInputs={measured:RoofMeasurements;panelMass:number|null;works?:string[]}
export type DraftExtras = {
  roof: RoofInputs
  economics: Economics
  siteSurvey: SiteSurvey | null
  datum: Datum
  electricalSettings: ElectricalSettings
  electrical: SavedElectrical | null
  sourceName: string
  kind: 'drone' | 'plan' | 'partial'
  calibration: CalibrationRecord | null
  approved: number | null
  irradianceSource: string
  sourceImage: string | null
  referenceImage: string | null
}
export type DraftState = {
  config: Config
  obstacles: Obstacle[]
  panel: Panel
  sample: boolean
  objective: Objective
  designState: DesignState | null
  extras: DraftExtras
}
export type DraftDefaults = {
  config: Config
  panel: Panel
  objective?: Objective
  economics?: Economics
  electricalSettings?: ElectricalSettings
}
export type StoredDraftWithExtras = StoredDraft & {extras?: Partial<DraftExtras>}
export type SummaryEconomics =
  | number
  | null
  | undefined
  | {
      payback?: number | null
      payback_years?: number | null
      total?: number | null
      cost_vnd?: number | null
      missing?: string[]
    }

export const MAX_DRAFT_JSON_BYTES = 2_500_000
export const DEFAULT_IRRADIANCE_SOURCE = 'Giả định ban đầu · có thể thay bằng PVGIS'

const OBJECTIVES: readonly Objective[] = ['balanced', 'max_energy', 'durability', 'min_cost', 'robust']
const DIM_SOURCES = ['assumed', 'reference', 'measured'] as const
const MOUNTINGS = ['flush', 'tilted_rack', 'tracker'] as const
const OBS_SOURCES = ['manual', 'groq', 'ollama', 'gemini', 'openai', 'demo'] as const
const OBS_SHAPES = ['rect', 'ellipse', 'polygon'] as const
const INPUT_KINDS = ['drone', 'plan', 'partial'] as const
const CUSTOMER_TYPES: readonly CustomerType[] = ['residential', 'business', 'industrial']
const ROOF_MATERIALS: readonly SiteSurvey['roof_material'][] = ['metal', 'concrete', 'tile', 'combustible', 'unknown']
const PURLINS: readonly SiteSurvey['purlin'][] = ['steel', 'wood', 'concrete', 'unknown']
const WIND_ZONES: readonly WindZone[] = ['I', 'II', 'III', 'IV', 'V']
const TERRAINS: readonly SiteSurvey['terrain'][] = ['A', 'B', 'C']
const IMAGE_SOURCES: readonly NonNullable<SiteSurvey['image_source']>[] = ['satellite', 'drone', 'drawing', 'site']
const GRID_PHASES: readonly ElectricalSettings['grid_phase'][] = ['auto', 'single', 'three']

const encoder = new TextEncoder()
const utf8Bytes = (text: string): number => encoder.encode(text).length
const isRecord = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const isFiniteNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v)
const num = (v: unknown, fallback: number, min = -Infinity, max = Infinity): number =>
  isFiniteNum(v) && v >= min && v <= max ? v : fallback
const posNum = (v: unknown, fallback: number, max = Infinity): number =>
  isFiniteNum(v) && v > 0 && v <= max ? v : fallback
const optNum = (v: unknown, min = -Infinity, max = Infinity): number | undefined =>
  isFiniteNum(v) && v >= min && v <= max ? v : undefined
const nullableNum = (v: unknown, fallback: number | null = null, min = -Infinity, max = Infinity): number | null =>
  v === null ? null : isFiniteNum(v) && v >= min && v <= max ? v : fallback
const bool = (v: unknown, fallback: boolean): boolean => (typeof v === 'boolean' ? v : fallback)
const str = (v: unknown, fallback: string): string => (typeof v === 'string' ? v : fallback)
const oneOf = <T extends string>(v: unknown, list: readonly T[], fallback: T): T =>
  typeof v === 'string' && (list as readonly string[]).includes(v) ? (v as T) : fallback
const dataImage = (v: unknown): string | null =>
  typeof v === 'string' && v.startsWith('data:image/') ? v : null

function cloneJson<T>(v: T): T {
  return JSON.parse(JSON.stringify(v)) as T
}

export function migrateEconomics(e?: Economics | null): Economics {
  if (!e) return defaultEconomics()
  return (e.cost_mode ?? 'itemized') === 'itemized' && e.costs.every(c => c.amount == null)
    ? {...e, cost_mode: 'per_kwp'}
    : e
}

/** Order-independent key for a design's inputs so JSON key reordering or added defaults never cause false staleness. */
// Immutable React inputs. Keep the large weather series at the end so moving an
// obstacle only builds a short prefix, even when geometry_confirmed changes.
const keys=new WeakMap<object,string>(),configKeys=new WeakMap<Config,string>()
function part(value:object){
  let key=keys.get(value)
  if(key===undefined){key=inputFingerprint(value);keys.set(value,key)}
  return key
}
export function layoutKey(config:Config,obstacles:Obstacle[],panel:Panel){
  let key=configKeys.get(config)
  if(key===undefined){
    const {weather,...rest}=config
    key=weather?inputFingerprint(rest)+'|'+part(weather):part(config)
    configKeys.set(config,key)
  }
  return part(obstacles)+'|'+part(panel)+'|'+key
}
export function designKey(config: Config, obstacles: Obstacle[], panel: Panel, objective: Objective): string {
  return objective+'|'+layoutKey(config,obstacles,panel)
}

export function electricalInputKey(survey: SiteSurvey | null, sellSurplus: Economics['sell_surplus'], settings: ElectricalSettings) {
  return inputFingerprint({survey, zero: sellSurplus === false, settings})
}

export function draftFingerprint(draft: StoredDraft): string {
  return inputFingerprint(draft)
}

export function hasRoofOf(config: Config): boolean {
  return (
    config.roof_polygon.length >= 3 ||
    (config.roof_faces?.length ?? 0) > 0 ||
    config.dimensions_source === 'measured' ||
    config.dimensions_source === 'reference'
  )
}

function sanitizePoints(raw: unknown): Point[] {
  if (!Array.isArray(raw)) return []
  const out: Point[] = []
  for (const item of raw) {
    if (isRecord(item) && isFiniteNum(item.x) && isFiniteNum(item.y)) {
      out.push({x: item.x, y: item.y})
    }
  }
  return out.length >= 3 ? out : []
}

function sanitizeFaces(raw: unknown): RoofFace[] {
  if (!Array.isArray(raw)) return []
  const out: RoofFace[] = []
  for (const item of raw) {
    if (!isRecord(item)) continue
    const polygon = sanitizePoints(item.polygon)
    if (polygon.length < 3) continue
    if (typeof item.id !== 'string' || !item.id) continue
    out.push({
      id: item.id,
      label: str(item.label, 'Mặt mái'),
      polygon,
      elevation_m: num(item.elevation_m, 6, 0),
      tilt_deg: num(item.tilt_deg, 0, 0, 89),
      azimuth_deg: num(item.azimuth_deg, 180, -360, 720),
      installable: bool(item.installable, true),
      ...(typeof item.group === 'string' || item.group === null ? {group: item.group} : {}),
    })
  }
  return out
}

function sanitizeOpenings(raw: unknown): Point[][] {
  if (!Array.isArray(raw)) return []
  const out: Point[][] = []
  for (const ring of raw) {
    const pts = sanitizePoints(ring)
    if (pts.length >= 3) out.push(pts)
  }
  return out
}

const YIELD_LOSS_KEYS = [
  'temperature_pct',
  'soiling_pct',
  'iam_pct',
  'module_pct',
  'mismatch_pct',
  'dc_cable_pct',
  'inverter_pct',
  'ac_cable_pct',
  'availability_pct',
  'temp_coeff_pct',
] as const
const SPREAD_KEYS = [
  'capex_pct',
  'yield_pct',
  'self_use_pts',
  'buy_price_pct',
  'price_growth_pts',
  'degradation_pts',
  'sell_price_pct',
  'om_pct',
  'discount_pts',
] as const

function isNumArray(v: unknown): v is number[] {
  return Array.isArray(v) && v.every(isFiniteNum)
}

function sanitizeWeather(raw: unknown): Config['weather'] {
  if (raw === null) return null
  if (!isRecord(raw)) return undefined
  if (
    typeof raw.source !== 'string' ||
    !isFiniteNum(raw.latitude) ||
    !isFiniteNum(raw.longitude) ||
    !isFiniteNum(raw.annual_ghi_kwh_m2) ||
    !isNumArray(raw.ghi) ||
    !isNumArray(raw.dni) ||
    !isNumArray(raw.dhi) ||
    !isNumArray(raw.temp_air) ||
    !isNumArray(raw.wind)
  ) return undefined
  return {
    source: raw.source,
    latitude: raw.latitude,
    longitude: raw.longitude,
    ghi: [...raw.ghi],
    dni: [...raw.dni],
    dhi: [...raw.dhi],
    temp_air: [...raw.temp_air],
    wind: [...raw.wind],
    annual_ghi_kwh_m2: raw.annual_ghi_kwh_m2,
  }
}

function sanitizeYieldLosses(raw: unknown): Config['yield_losses'] {
  if (raw === null) return null
  if (!isRecord(raw)) return undefined
  for (const k of YIELD_LOSS_KEYS) {
    if (!isFiniteNum(raw[k])) return undefined
  }
  return cloneJson(raw as unknown as NonNullable<Config['yield_losses']>)
}

function sanitizeSpread(raw: unknown): Economics['spread_low'] {
  if (raw === null) return null
  if (!isRecord(raw)) return undefined
  for (const k of SPREAD_KEYS) {
    if (!isFiniteNum(raw[k])) return undefined
  }
  if (raw.load_pct !== undefined && !isFiniteNum(raw.load_pct)) return undefined
  return cloneJson(raw as unknown as NonNullable<Economics['spread_low']>)
}

function sanitizeConfig(raw: unknown, def: Config): Config {
  const base = cloneJson(def)
  if (!isRecord(raw)) return base
  const nameRaw = typeof raw.project_name === 'string' ? raw.project_name : ''
  const next: Config = {
    ...base,
    project_name: nameRaw.trim() ? nameRaw.slice(0, 80) : base.project_name,
    latitude: num(raw.latitude, base.latitude, -90, 90),
    longitude: num(raw.longitude, base.longitude, -180, 180),
    roof_width_m: posNum(raw.roof_width_m, base.roof_width_m),
    roof_height_m: posNum(raw.roof_height_m, base.roof_height_m),
    roof_azimuth_deg: num(raw.roof_azimuth_deg, base.roof_azimuth_deg),
    roof_tilt_deg: num(raw.roof_tilt_deg, base.roof_tilt_deg, 0, 89),
    north_rotation_deg: num(raw.north_rotation_deg, base.north_rotation_deg),
    roof_elevation_m: num(raw.roof_elevation_m, base.roof_elevation_m, 0),
    roof_polygon: sanitizePoints(raw.roof_polygon),
    roof_faces: sanitizeFaces(raw.roof_faces),
    roof_openings: sanitizeOpenings(raw.roof_openings),
    geometry_confirmed: bool(raw.geometry_confirmed, base.geometry_confirmed),
    setback_m: num(raw.setback_m, base.setback_m, 0),
    panel_gap_m: posNum(raw.panel_gap_m, base.panel_gap_m),
    obstacle_clearance_m: num(raw.obstacle_clearance_m, base.obstacle_clearance_m, 0),
    annual_irradiance_kwh_m2: posNum(raw.annual_irradiance_kwh_m2, base.annual_irradiance_kwh_m2),
    performance_ratio: posNum(raw.performance_ratio, base.performance_ratio, 1),
    budget_vnd: num(raw.budget_vnd, base.budget_vnd, 0),
    dimensions_source: oneOf(raw.dimensions_source, DIM_SOURCES, base.dimensions_source ?? 'assumed'),
    dimensions_verified: bool(raw.dimensions_verified, base.dimensions_verified ?? false),
    calibration_reference_m: nullableNum(raw.calibration_reference_m, base.calibration_reference_m ?? null, 0),
    irradiance_reference_tilt_deg: num(raw.irradiance_reference_tilt_deg, base.irradiance_reference_tilt_deg ?? 0, 0, 90),
    irradiance_reference_azimuth_deg: num(raw.irradiance_reference_azimuth_deg, base.irradiance_reference_azimuth_deg ?? 180),
  }
  if ('measurement_image_width_px' in raw) next.measurement_image_width_px = nullableNum(raw.measurement_image_width_px, null, 0)
  if ('measurement_image_height_px' in raw) next.measurement_image_height_px = nullableNum(raw.measurement_image_height_px, null, 0)
  if ('target_energy_kwh_year' in raw) next.target_energy_kwh_year = nullableNum(raw.target_energy_kwh_year, null, 0)
  if ('layout_edge_reserve_m' in raw) {
    const v = optNum(raw.layout_edge_reserve_m, 0)
    if (v !== undefined) next.layout_edge_reserve_m = v
  }
  if ('layout_angle_deg' in raw) next.layout_angle_deg = nullableNum(raw.layout_angle_deg, null, -360, 360)
  if (typeof raw.fire_code === 'boolean') next.fire_code = raw.fire_code
  if (typeof raw.parapet === 'boolean') next.parapet = raw.parapet
  if (typeof raw.mounting === 'string' && (MOUNTINGS as readonly string[]).includes(raw.mounting)) {
    next.mounting = raw.mounting as Config['mounting']
  }
  const rackTilt = optNum(raw.rack_tilt_deg, 0, 89)
  if (rackTilt !== undefined) next.rack_tilt_deg = rackTilt
  const rackAz = optNum(raw.rack_azimuth_deg, -360, 720)
  if (rackAz !== undefined) next.rack_azimuth_deg = rackAz
  const gcr = optNum(raw.tracker_gcr, 0.05, 1)
  if (gcr !== undefined) next.tracker_gcr = gcr
  const maxAng = optNum(raw.tracker_max_angle_deg, 0, 89)
  if (maxAng !== undefined) next.tracker_max_angle_deg = maxAng
  const weather = sanitizeWeather(raw.weather)
  if (weather !== undefined) next.weather = weather
  const losses = sanitizeYieldLosses(raw.yield_losses)
  if (losses !== undefined) next.yield_losses = losses
  return next
}

function sanitizePanel(raw: unknown, def: Panel): Panel {
  const base = cloneJson(def)
  if (!isRecord(raw)) return base
  return {
    manufacturer: str(raw.manufacturer, base.manufacturer) || base.manufacturer,
    model: str(raw.model, base.model) || base.model,
    width_m: posNum(raw.width_m, base.width_m),
    height_m: posNum(raw.height_m, base.height_m),
    power_w: posNum(raw.power_w, base.power_w),
    price_vnd: posNum(raw.price_vnd, base.price_vnd),
    voc_v: posNum(raw.voc_v, base.voc_v),
    vmp_v: posNum(raw.vmp_v, base.vmp_v),
    imp_a: posNum(raw.imp_a, base.imp_a),
  }
}

function sanitizeObstacles(raw: unknown): Obstacle[] {
  if (!Array.isArray(raw)) return []
  const out: Obstacle[] = []
  for (let i = 0; i < raw.length; i++) {
    const item = raw[i]
    if (!isRecord(item)) continue
    if (
      !isFiniteNum(item.x) ||
      !isFiniteNum(item.y) ||
      !isFiniteNum(item.width_m) || item.width_m <= 0 ||
      !isFiniteNum(item.depth_m) || item.depth_m <= 0 ||
      !isFiniteNum(item.height_m) || item.height_m < 0
    ) continue
    const id = typeof item.id === 'string' && item.id ? item.id : `obs-${i + 1}`
    const o: Obstacle = {
      id,
      label: str(item.label, 'Vật cản').slice(0, 60),
      x: item.x,
      y: item.y,
      width_m: item.width_m,
      depth_m: item.depth_m,
      height_m: item.height_m,
      scope: item.scope === 'neighbor' ? 'neighbor' : 'roof',
      source: oneOf(item.source, OBS_SOURCES, 'manual'),
      confidence: num(item.confidence, 1, 0, 1),
      confirmed: bool(item.confirmed, false),
    }
    if ('floors' in item) o.floors = nullableNum(item.floors, null, 0)
    if (typeof item.shape === 'string' && (OBS_SHAPES as readonly string[]).includes(item.shape)) {
      o.shape = item.shape as Obstacle['shape']
    }
    const rot = optNum(item.rotation_deg)
    if (rot !== undefined) o.rotation_deg = rot
    if ('points' in item) {
      const pts = sanitizePoints(item.points)
      if (pts.length >= 3) o.points = pts
    }
    if ('base_elevation_m' in item) o.base_elevation_m = nullableNum(item.base_elevation_m, null, 0)
    if (typeof item.top_installable === 'boolean') o.top_installable = item.top_installable
    if (typeof item.kind === 'string' || item.kind === null) o.kind = item.kind
    if (typeof item.roof_exit === 'boolean' || item.roof_exit === null) o.roof_exit = item.roof_exit
    if (typeof item.ai_ref === 'string' || item.ai_ref === null) o.ai_ref = item.ai_ref
    if (typeof item.ai_edited === 'boolean') o.ai_edited = item.ai_edited
    if (typeof item.height_assumed === 'boolean') o.height_assumed = item.height_assumed
    if (typeof item.position_assumed === 'boolean') o.position_assumed = item.position_assumed
    const clearH = optNum(item.clear_height_m, 0)
    if (clearH !== undefined) o.clear_height_m = clearH
    out.push(o)
  }
  return out
}

function sanitizePlacedPanel(raw: unknown): PlacedPanel | null {
  if (!isRecord(raw)) return null
  if (
    typeof raw.id !== 'string' || !raw.id ||
    !isFiniteNum(raw.x) || !isFiniteNum(raw.y) ||
    !isFiniteNum(raw.width_m) || raw.width_m <= 0 ||
    !isFiniteNum(raw.height_m) || raw.height_m <= 0
  ) return null
  return {
    id: raw.id,
    x: raw.x,
    y: raw.y,
    width_m: raw.width_m,
    height_m: raw.height_m,
    annual_energy_kwh: num(raw.annual_energy_kwh, 0, 0),
    shading_loss_pct: num(raw.shading_loss_pct, 0, 0, 100),
    preserved: bool(raw.preserved, false),
    ...(isFiniteNum(raw.rotation_deg) ? {rotation_deg: raw.rotation_deg} : {}),
    ...(typeof raw.face_id === 'string' || raw.face_id === null ? {face_id: raw.face_id} : {}),
  }
}

function sanitizeDesign(raw: unknown): Design | null {
  if (!isRecord(raw) || !Array.isArray(raw.panels) || !isRecord(raw.metrics)) return null
  const panels: PlacedPanel[] = []
  for (const item of raw.panels) {
    const p = sanitizePlacedPanel(item)
    if (!p) return null
    panels.push(p)
  }
  const m = raw.metrics
  if (
    !isFiniteNum(m.panel_count) || m.panel_count < 0 ||
    !isFiniteNum(m.peak_power_kwp) || m.peak_power_kwp < 0 ||
    !isFiniteNum(m.annual_energy_kwh) || m.annual_energy_kwh < 0 ||
    !isFiniteNum(m.estimated_cost_vnd) || m.estimated_cost_vnd < 0
  ) return null
  const design: Design = {
    panels,
    metrics: {
      panel_count: m.panel_count,
      peak_power_kwp: m.peak_power_kwp,
      annual_energy_kwh: m.annual_energy_kwh,
      annual_energy_mwh: num(m.annual_energy_mwh, m.annual_energy_kwh / 1000, 0),
      estimated_cost_vnd: m.estimated_cost_vnd,
      average_shading_loss_pct: num(m.average_shading_loss_pct, 0, 0, 100),
      roof_utilization_pct: num(m.roof_utilization_pct, 0, 0, 100),
      preserved_panel_count: num(m.preserved_panel_count, 0, 0),
      layout_preservation_rate_pct: num(m.layout_preservation_rate_pct, 0, 0, 100),
      ...(isFiniteNum(m.maximum_shading_loss_pct) ? {maximum_shading_loss_pct: m.maximum_shading_loss_pct} : {}),
      ...('usable_area_m2' in m ? {usable_area_m2: nullableNum(m.usable_area_m2, null, 0)} : {}),
      ...('area_upper_bound_panels' in m ? {area_upper_bound_panels: nullableNum(m.area_upper_bound_panels, null, 0)} : {}),
    },
    warnings: Array.isArray(raw.warnings) ? raw.warnings.filter((w): w is string => typeof w === 'string') : [],
    solver_status: str(raw.solver_status, 'FEASIBLE'),
  }
  if (typeof raw.objective === 'string' && (OBJECTIVES as readonly string[]).includes(raw.objective)) {
    design.objective = raw.objective as Objective
  }
  if ('target_energy_kwh_year' in raw) design.target_energy_kwh_year = nullableNum(raw.target_energy_kwh_year, null, 0)
  if (typeof raw.target_met === 'boolean' || raw.target_met === null) design.target_met = raw.target_met
  if (Array.isArray(raw.robustness_checks)) design.robustness_checks = cloneJson(raw.robustness_checks as Design['robustness_checks'])
  if (Array.isArray(raw.layout_trials)) design.layout_trials = cloneJson(raw.layout_trials as Design['layout_trials'])
  if (Array.isArray(raw.monthly_energy_kwh) && raw.monthly_energy_kwh.every(isFiniteNum)) {
    design.monthly_energy_kwh = [...raw.monthly_energy_kwh]
  }
  if (Array.isArray(raw.month_hour_kwh) && raw.month_hour_kwh.every(isFiniteNum)) {
    design.month_hour_kwh = [...raw.month_hour_kwh]
  }
  return design
}

function sanitizeDesignState(raw: unknown, defaults: DraftDefaults): DesignState | null {
  if (!isRecord(raw) || !isRecord(raw.snapshot)) return null
  const result = sanitizeDesign(raw.result)
  if (!result) return null
  const snap = raw.snapshot
  if (!isRecord(snap.config) || !isRecord(snap.panel) || !Array.isArray(snap.obstacles)) return null
  const config = sanitizeConfig(snap.config, defaults.config)
  const obstacles = sanitizeObstacles(snap.obstacles)
  const panel = sanitizePanel(snap.panel, defaults.panel)
  const objective = oneOf(snap.objective, OBJECTIVES, defaults.objective ?? 'max_energy')
  const key = designKey(config, obstacles, panel, objective)
  return {result, key, snapshot: {config, obstacles, panel, objective}}
}

function sanitizeEconomics(raw: unknown, fallback: Economics): Economics {
  const base = cloneJson(fallback)
  if (!isRecord(raw)) return base
  const costs: CostItem[] = Array.isArray(raw.costs)
    ? raw.costs
        .filter((c): c is Record<string, unknown> => isRecord(c) && typeof c.name === 'string')
        .map(c => ({name: c.name as string, amount: nullableNum(c.amount, null, 0)}))
    : base.costs
  const next: Economics = {
    ...base,
    costs: costs.length ? costs : base.costs,
    contingency_pct: nullableNum(raw.contingency_pct, base.contingency_pct, 0),
    markup_pct: nullableNum(raw.markup_pct, base.markup_pct, 0),
    vat_pct: nullableNum(raw.vat_pct, base.vat_pct, 0),
    self_use_pct: nullableNum(raw.self_use_pct, base.self_use_pct, 0, 100),
    buy_price: nullableNum(raw.buy_price, base.buy_price, 0),
    sell_price: nullableNum(raw.sell_price, base.sell_price, 0),
    maintenance_year: nullableNum(raw.maintenance_year, base.maintenance_year, 0),
    degradation_pct: nullableNum(raw.degradation_pct, base.degradation_pct, 0, 100),
    price_growth_pct: nullableNum(raw.price_growth_pct, base.price_growth_pct, 0, 100),
    discount_pct: nullableNum(raw.discount_pct, base.discount_pct, 0, 100),
    years: Math.trunc(num(raw.years, base.years, 1, 40)),
    replacement_year: Math.trunc(num(raw.replacement_year, base.replacement_year, 1, 40)),
    replacement_cost: nullableNum(raw.replacement_cost, base.replacement_cost, 0),
    loan_amount: nullableNum(raw.loan_amount, base.loan_amount, 0),
    loan_rate_pct: nullableNum(raw.loan_rate_pct, base.loan_rate_pct, 0, 100),
    loan_years: Math.trunc(num(raw.loan_years, base.loan_years, 1, 40)),
    source: str(raw.source, base.source),
    cost_mode: raw.cost_mode === 'itemized' ? 'itemized' : 'per_kwp',
    capex_million_per_kwp: nullableNum(raw.capex_million_per_kwp, base.capex_million_per_kwp ?? null, 0),
    customer_type:
      raw.customer_type === null
        ? null
        : oneOf(raw.customer_type, CUSTOMER_TYPES, base.customer_type ?? 'residential'),
  }
  if ('daytime_use_kwh_month' in raw) next.daytime_use_kwh_month = nullableNum(raw.daytime_use_kwh_month, null, 0)
  if ('monthly_use_kwh' in raw) next.monthly_use_kwh = nullableNum(raw.monthly_use_kwh, null, 0)
  if ('monthly_bill_vnd' in raw) next.monthly_bill_vnd = nullableNum(raw.monthly_bill_vnd, null, 0)
  if ('extra_daytime_kwh_month' in raw) next.extra_daytime_kwh_month = nullableNum(raw.extra_daytime_kwh_month, null, 0)
  for(const key of ['battery_kwh','battery_dod_pct','battery_efficiency_pct','battery_reserve_pct','battery_power_kw','battery_price_kwh','battery_life_years','battery_fade_pct'] as const)if(key in raw)next[key]=typeof raw[key]==='number'&&Number.isFinite(raw[key])?raw[key]:null
  if (typeof raw.load_profile === 'string' || raw.load_profile === null) next.load_profile = raw.load_profile as Economics['load_profile']
  if (raw.voltage === 'low' || raw.voltage === 'medium' || raw.voltage === null) next.voltage = raw.voltage
  if (typeof raw.sell_surplus === 'boolean' || raw.sell_surplus === null) next.sell_surplus = raw.sell_surplus
  const spreadLow = sanitizeSpread(raw.spread_low)
  if (spreadLow !== undefined) next.spread_low = spreadLow
  const spreadHigh = sanitizeSpread(raw.spread_high)
  if (spreadHigh !== undefined) next.spread_high = spreadHigh
  return migrateEconomics(next)
}

function sanitizeSiteSurvey(raw: unknown): SiteSurvey | null {
  if (!isRecord(raw)) return null
  const base = emptySurvey()
  return {
    roof_material: oneOf(raw.roof_material, ROOF_MATERIALS, base.roof_material),
    roof_age_years: nullableNum(raw.roof_age_years, null, 0),
    purlin: oneOf(raw.purlin, PURLINS, base.purlin),
    roof_defects: bool(raw.roof_defects, base.roof_defects),
    wind_zone: typeof raw.wind_zone === 'string' && (WIND_ZONES as readonly string[]).includes(raw.wind_zone) ? (raw.wind_zone as WindZone) : null,
    terrain: oneOf(raw.terrain, TERRAINS, base.terrain),
    coast_km: nullableNum(raw.coast_km, null, 0),
    industrial_air: bool(raw.industrial_air, base.industrial_air),
    foot_capacity_kn: nullableNum(raw.foot_capacity_kn, null, 0),
    grid_connected: bool(raw.grid_connected, base.grid_connected),
    pccc_listed: bool(raw.pccc_listed, base.pccc_listed),
    public_property: bool(raw.public_property, base.public_property),
    image_source:
      typeof raw.image_source === 'string' && (IMAGE_SOURCES as readonly string[]).includes(raw.image_source)
        ? (raw.image_source as NonNullable<SiteSurvey['image_source']>)
        : null,
    image_date: typeof raw.image_date === 'string' ? raw.image_date : null,
    tilt_measured: bool(raw.tilt_measured, base.tilt_measured),
    site_visit: bool(raw.site_visit, base.site_visit),
  }
}

function sanitizeDatum(raw: unknown): Datum {
  if (!isRecord(raw)) return {vertex_index: 0, description: ''}
  const idx = isFiniteNum(raw.vertex_index) && raw.vertex_index >= 0 ? Math.trunc(raw.vertex_index) : 0
  return {vertex_index: idx, description: str(raw.description, '')}
}

function sanitizeElectricalSettings(raw: unknown, fallback: ElectricalSettings): ElectricalSettings {
  const base = cloneJson(fallback)
  if (!isRecord(raw)) return base
  return {
    inverter_id: typeof raw.inverter_id === 'string' ? raw.inverter_id : null,
    custom_inverter: isRecord(raw.custom_inverter) && typeof raw.custom_inverter.id === 'string'
      ? cloneJson(raw.custom_inverter as ElectricalSettings['custom_inverter'])
      : null,
    grid_phase: oneOf(raw.grid_phase, GRID_PHASES, base.grid_phase),
    min_ambient_c: nullableNum(raw.min_ambient_c, base.min_ambient_c),
    max_ambient_c: num(raw.max_ambient_c, base.max_ambient_c, -40, 90),
    cell_rise_c: num(raw.cell_rise_c, base.cell_rise_c, 0, 80),
    voc_coeff_pct: num(raw.voc_coeff_pct, base.voc_coeff_pct, -2, 0),
    vmp_coeff_pct: num(raw.vmp_coeff_pct, base.vmp_coeff_pct, -2, 0),
    isc_a: nullableNum(raw.isc_a, base.isc_a, 0),
    home_run_m: num(raw.home_run_m, base.home_run_m, 0),
    ac_run_m: num(raw.ac_run_m, base.ac_run_m, 0),
    max_ac_kw: nullableNum(raw.max_ac_kw, base.max_ac_kw, 0),
    grid_voltage_v: nullableNum(raw.grid_voltage_v, base.grid_voltage_v ?? null, 0),
  }
}

function sanitizeSavedElectrical(raw: unknown): SavedElectrical | null {
  if (!isRecord(raw) || typeof raw.key !== 'string' || !isRecord(raw.result)) return null
  const r = raw.result
  if (typeof r.valid !== 'boolean' || !isRecord(r.inverter) || !Array.isArray(r.strings)) return null
  return {result: cloneJson(r as unknown as Electrical), key: raw.key}
}

function sanitizeCalibration(raw: unknown): CalibrationRecord | null {
  if (!isRecord(raw)) return null
  if (!isFiniteNum(raw.result_width_m) || !isFiniteNum(raw.result_height_m) || typeof raw.method !== 'string') return null
  return cloneJson(raw as unknown as CalibrationRecord)
}

export function readRoof(raw:unknown):RoofInputs{
  const roof=isRecord(raw)?raw:{},data=isRecord(roof.measured)?roof.measured:{},measured:RoofMeasurements={}
  for(const {field,options,min,max} of roofStrengthFields){
    if(field==='panel_mass_kg')continue
    const v=data[field]
    const valid=options?('true' in options?typeof v==='boolean':typeof v==='string'&&Object.prototype.hasOwnProperty.call(options,v))
      :isFiniteNum(v)&&v>=min!&&v<=max!&&(field!=='slab_year'||Number.isInteger(v))
    if(valid||v===null||field==='purlin_shape'&&v==='wood')Object.assign(measured,{[field]:v})
  }
  const works=Array.isArray(roof.works)?roof.works.filter((w):w is string=>typeof w==='string'&&!!w.trim()).slice(0,12).map(w=>w.slice(0,220)):[]
  return {measured,panelMass:nullableNum(roof.panelMass,null,1,100),...(works.length?{works}:{})}
}

export function readDraft(stored: unknown, defaults: DraftDefaults): DraftState {
  const defaultObj: Objective = defaults.objective ?? 'max_energy'
  const defaultEcon = defaults.economics ?? defaultEconomics()
  const defaultElec = defaults.electricalSettings ?? defaultElectricalSettings()
  const raw = isRecord(stored) ? stored : {}
  const rawExtras = isRecord(raw.extras) ? raw.extras : {}
  const rawEvidence = isRecord(raw.evidence) ? raw.evidence : {}

  const config = sanitizeConfig(raw.config, defaults.config)
  const obstacles = sanitizeObstacles(raw.obstacles)
  const panel = sanitizePanel(raw.panel, defaults.panel)
  const sample = bool(raw.sample, false)
  const objective = oneOf(raw.objective, OBJECTIVES, defaultObj)
  const designState = sanitizeDesignState(raw.design, defaults)

  const approvedRaw = rawExtras.approved
  const approved = isFiniteNum(approvedRaw) && Number.isInteger(approvedRaw) && approvedRaw > 0 ? approvedRaw : null

  const extras: DraftExtras = {
    roof: readRoof(rawExtras.roof),
    economics: sanitizeEconomics(rawExtras.economics ?? rawEvidence.economic_assumptions, defaultEcon),
    siteSurvey: sanitizeSiteSurvey(rawExtras.siteSurvey ?? rawEvidence.site_survey),
    datum: sanitizeDatum(rawExtras.datum ?? rawEvidence.layout_datum),
    electricalSettings: sanitizeElectricalSettings(rawExtras.electricalSettings, defaultElec),
    electrical: sanitizeSavedElectrical(rawExtras.electrical),
    sourceName: str(rawExtras.sourceName ?? rawEvidence.source_name, ''),
    kind: oneOf(rawExtras.kind ?? rawEvidence.input_kind, INPUT_KINDS, 'drone'),
    calibration: sanitizeCalibration(rawExtras.calibration ?? rawEvidence.calibration),
    approved,
    irradianceSource: str(rawExtras.irradianceSource, '') || DEFAULT_IRRADIANCE_SOURCE,
    sourceImage: dataImage(rawEvidence.source_image ?? rawExtras.sourceImage),
    referenceImage: dataImage(rawEvidence.reference_image ?? rawExtras.referenceImage),
  }

  // Older results did not record inverter or cable settings. Recalculate them on the next visit.
  if (!designState || extras.electrical?.key !== electricalInputKey(extras.siteSurvey, extras.economics.sell_surplus, extras.electricalSettings)) {
    extras.electrical = null
  }
  return {config, obstacles, panel, sample, objective, designState, extras}
}

export function writeDraft(state: DraftState): StoredDraftWithExtras {
  const sourceImg = dataImage(state.extras.sourceImage)
  const refImg = dataImage(state.extras.referenceImage)
  const evidence: ProjectEvidence = {
    economic_assumptions: state.extras.economics,
    layout_datum: state.extras.datum,
    site_survey: state.extras.siteSurvey,
    source_name: state.extras.sourceName,
    input_kind: state.extras.kind,
    source_image: sourceImg,
    reference_image: refImg,
    calibration: state.extras.calibration,
  }
  const extras: Partial<DraftExtras> = {
    roof: state.extras.roof ?? readRoof(null),
    economics: state.extras.economics,
    siteSurvey: state.extras.siteSurvey,
    datum: state.extras.datum,
    electricalSettings: state.extras.electricalSettings,
    electrical: state.extras.electrical,
    sourceName: state.extras.sourceName,
    kind: state.extras.kind,
    calibration: state.extras.calibration,
    approved: state.extras.approved,
    irradianceSource: state.extras.irradianceSource,
  }
  const draft: StoredDraftWithExtras = {
    config: state.config,
    obstacles: state.obstacles,
    panel: state.panel,
    sample: state.sample,
    objective: state.objective,
    ...(state.designState ? {design: state.designState} : {}),
    evidence,
    extras,
  }
  if ((sourceImg || refImg) && utf8Bytes(JSON.stringify(draft)) > MAX_DRAFT_JSON_BYTES) {
    draft.evidence = {...evidence, source_image: null, reference_image: null}
  }
  return draft
}

export function draftSummary(
  state: Pick<DraftState, 'config' | 'obstacles' | 'panel' | 'objective' | 'designState'> & {
    extras?: Partial<DraftExtras>
    approved?: number | null
  },
  saving?: SummaryEconomics,
): ProjectSummary {
  const summary: ProjectSummary = {}
  const {config, obstacles, panel, objective, designState} = state
  const hasRoof = hasRoofOf(config)

  if (hasRoof) {
    const area =
      config.roof_polygon.length >= 3
        ? ringArea(config.roof_polygon)
        : config.roof_faces.length > 0
          ? config.roof_faces.reduce((s, f) => s + ringArea(f.polygon), 0)
          : ringArea(outerRoof(config))
    if (Number.isFinite(area) && area > 0) summary.roof_m2 = Math.round(area * 10) / 10
  }

  const design = designState?.result ?? null
  const currentKey = designKey(config, obstacles, panel, objective)
  const stale = !!designState && designState.key !== currentKey
  const confirmed = config.geometry_confirmed && obstacles.every(o => o.confirmed)
  const approved = state.approved ?? state.extras?.approved ?? null

  if (design && !stale) {
    const m = design.metrics
    if (isFiniteNum(m.panel_count) && m.panel_count > 0) summary.panels = Math.round(m.panel_count)
    if (isFiniteNum(m.peak_power_kwp) && m.peak_power_kwp > 0) summary.kwp = Math.round(m.peak_power_kwp * 100) / 100
    if (isFiniteNum(m.annual_energy_kwh) && m.annual_energy_kwh > 0) summary.kwh_year = Math.round(m.annual_energy_kwh)

    let totalCost: number | null = isFiniteNum(m.estimated_cost_vnd) && m.estimated_cost_vnd > 0 ? m.estimated_cost_vnd : null
    let payback: number | null = null

    if (isRecord(saving)) {
      const missing = Array.isArray(saving.missing) ? saving.missing : []
      if (missing.length === 0) {
        const sTotal = isFiniteNum(saving.total) ? saving.total : isFiniteNum(saving.cost_vnd) ? saving.cost_vnd : null
        if (sTotal !== null && sTotal > 0) totalCost = sTotal
        const sPayback = isFiniteNum(saving.payback) ? saving.payback : isFiniteNum(saving.payback_years) ? saving.payback_years : null
        if (sPayback !== null && sPayback > 0) payback = sPayback
      }
    } else if (state.extras?.economics) {
      const econ = calculateEconomics(
        state.extras.economics,
        m.estimated_cost_vnd,
        m.annual_energy_kwh,
        m.peak_power_kwp,
        {profile: design.month_hour_kwh, latitude: config.latitude},
      )
      if (econ.missing.length === 0) {
        if (isFiniteNum(econ.total) && econ.total > 0) totalCost = econ.total
        if (isFiniteNum(econ.payback) && econ.payback > 0) payback = econ.payback
      }
    }

    if (payback === null && isFiniteNum(saving) && saving > 0 && totalCost !== null && totalCost > 0) {
      payback = totalCost / saving
    }
    if (totalCost !== null && totalCost > 0) summary.cost_vnd = Math.round(totalCost)
    if (payback !== null && Number.isFinite(payback) && payback > 0) summary.payback_years = Math.round(payback * 10) / 10
  }

  if (!hasRoof) {
    summary.step = 'Chưa khoanh mái'
  } else if (!confirmed) {
    summary.step = 'Chờ xác nhận mặt bằng'
  } else if (!design) {
    summary.step = 'Sẵn sàng xếp tấm pin'
  } else if (stale) {
    summary.step = 'Cần cập nhật phương án'
  } else if (approved && Number.isInteger(approved) && approved > 0) {
    summary.step = `Đã duyệt bản #${approved}`
  } else if (summary.panels && summary.panels > 0) {
    summary.step = `Đã xếp ${summary.panels} tấm`
  } else {
    summary.step = 'Chưa xếp được tấm nào'
  }

  return summary
}
