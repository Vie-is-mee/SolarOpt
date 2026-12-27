export type RoofType = 'metal_purlin' | 'metal_wood' | 'tile_steel' | 'tile_wood' | 'slab' | 'unknown'
export type Measured = {
  roof_type: RoofType
  purlin_shape: 'C' | 'Z' | 'box' | 'wood'
  purlin_height_mm: number
  purlin_width_mm: number
  purlin_lip_mm: number
  purlin_thickness_mm: number
  purlin_spacing_m: number
  purlin_span_m: number
  purlin_continuous: boolean
  sag_rods: boolean
  slab_thickness_mm: number
  slab_short_span_m: number
  slab_long_span_m: number
  slab_year: number
  steel_grade_mpa: number
  wood_group: 'I' | 'II' | 'III' | 'IV' | 'V' | 'VI' | 'VII' | 'VIII'
  corrosion: 'none' | 'surface' | 'deep'
  existing_load: 'none' | 'ceiling' | 'tank' | 'other'
  sag_mm: number
  cracked_weld: boolean
  leak: boolean
}
export type RoofMeasurements = { [K in keyof Measured]?: Measured[K] | null }
export type StrengthCheck = {
  value: number
  limit: number
  ratio: number
  now_ratio: number
  added: number
  text: string
}
export type RoofStrength = {
  verdict: 'enough' | 'near_limit' | 'needs_measure' | 'too_weak' | 'unknown'
  headline: string
  utilisation: Record<'bending_down' | 'deflection_down' | 'bending_up' | 'feet_pullout', StrengthCheck | null>
  ratio_low: number | null
  ratio_high: number | null
  max_extra_load_kg_m2: number | null
  max_panels: number | null
  max_purlin_span_m: number | null
  panel_count: number
  loads: Record<string, number>
  suggestions: { text: string, ratio: number }[]
  per_panel: { id: string, ratio: number, reason: 'edge_wind' | 'span' | 'feet' | 'load_reference' }[]
  measure_next: { field: keyof Measured, label: string, how: string, why: string, swing: number }[]
  warning_signs: string[]
  assumptions: string[]
  sources: string[]
}

export type StrengthField = {
  field: keyof Measured | 'panel_mass_kg'
  label: string
  roofTypes: RoofType[]
  unit?: string
  min?: number
  max?: number
  options?: Record<string, string>
  shapes?: Measured['purlin_shape'][]
}
const steel: RoofType[] = ['metal_purlin', 'tile_steel']
const wood: RoofType[] = ['metal_wood', 'tile_wood']
const beams = [...steel, ...wood]
const slab: RoofType[] = ['slab']
const all: RoofType[] = [...beams, 'slab', 'unknown']
const yesNo = { true: 'Có', false: 'Không' }
const numberField = (field: StrengthField['field'], label: string, roofTypes: RoofType[],
                     unit: string, min: number, max: number): StrengthField =>
  ({field, label, roofTypes, unit, min, max})

export const roofStrengthFields: StrengthField[] = [
  {field: 'roof_type', label: 'Loại mái', roofTypes: all, options: {
    metal_purlin: 'Tôn trên thép', metal_wood: 'Tôn trên gỗ', tile_steel: 'Ngói trên thép',
    tile_wood: 'Ngói trên gỗ', slab: 'Sàn bê tông', unknown: 'Chưa rõ'
  }},
  numberField('panel_mass_kg', 'Khối lượng một tấm', all, 'kg', 1, 100),
  {field: 'purlin_shape', label: 'Tiết diện xà gồ', roofTypes: steel, options: {C: 'Chữ C', Z: 'Chữ Z', box: 'Hộp'}},
  numberField('purlin_height_mm', 'Chiều cao xà gồ', beams, 'mm', 25, 500),
  numberField('purlin_width_mm', 'Bề rộng xà gồ', beams, 'mm', 15, 300),
  {...numberField('purlin_lip_mm', 'Mép gập', steel, 'mm', 0, 80), shapes: ['C', 'Z']},
  numberField('purlin_thickness_mm', 'Bề dày thép', steel, 'mm', .5, 10),
  numberField('purlin_spacing_m', 'Bước xà gồ', beams, 'm', .1, 4),
  numberField('purlin_span_m', 'Nhịp giữa hai gối đỡ', beams, 'm', .3, 15),
  {field: 'purlin_continuous', label: 'Liên tục qua nhiều nhịp', roofTypes: beams, options: yesNo},
  {field: 'sag_rods', label: 'Ty giằng có neo', roofTypes: beams, options: yesNo},
  numberField('steel_grade_mpa', 'Giới hạn chảy của thép', steel, 'MPa', 150, 550),
  {field: 'corrosion', label: 'Rỉ thép', roofTypes: steel, options: {none: 'Không', surface: 'Rỉ mặt', deep: 'Rỉ sâu'}},
  {field: 'wood_group', label: 'Nhóm gỗ', roofTypes: wood,
   options: {I:'I', II:'II', III:'III', IV:'IV', V:'V', VI:'VI', VII:'VII', VIII:'VIII'}},
  numberField('slab_thickness_mm', 'Bề dày sàn', slab, 'mm', 40, 600),
  numberField('slab_short_span_m', 'Nhịp ngắn', slab, 'm', .5, 20),
  numberField('slab_long_span_m', 'Nhịp dài', slab, 'm', .5, 40),
  numberField('slab_year', 'Năm đổ sàn', slab, 'năm', 1900, 2026),
  {field: 'existing_load', label: 'Tải hiện có', roofTypes: all,
   options: {none: 'Không', ceiling: 'Trần treo', tank: 'Bồn nước', other: 'Khác'}},
  numberField('sag_mm', 'Độ võng giữa nhịp', all, 'mm', 0, 500),
  {field: 'cracked_weld', label: 'Mối hàn nứt', roofTypes: steel, options: yesNo},
  {field: 'leak', label: 'Mái dột', roofTypes: all, options: yesNo},
]
