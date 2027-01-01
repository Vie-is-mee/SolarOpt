from __future__ import annotations

from datetime import date
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, BaseModel, Field, ConfigDict, field_validator, model_validator
from app.evidence import ProjectEvidence

Objective = Literal["max_energy", "min_cost", "robust", "balanced", "durability"]


class StrictModel(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)


class Point(StrictModel):
    x: float
    y: float


class RectObstacle(StrictModel):
    id: str
    label: str = "Vật cản"
    x: float = Field(description="Tọa độ x theo mét, gốc trái dưới của mái")
    y: float = Field(description="Tọa độ y theo mét, gốc trái dưới của mái")
    width_m: float = Field(default=1.0, gt=0, le=200)
    depth_m: float = Field(default=1.0, gt=0, le=200)
    height_m: float = Field(default=1.0, ge=0, le=500)
    confidence: float = Field(default=1.0, ge=0, le=1)
    source: Literal["manual", "gemini", "groq", "ollama", "openai", "demo"] = "manual"
    scope: Literal["roof", "neighbor"] = "roof"
    confirmed: bool = True
    floors: int | None = Field(default=None, ge=1, le=100)
    shape: Literal["rect", "ellipse", "polygon"] = "rect"
    rotation_deg: float = Field(default=0, ge=-360, le=360)
    points: list[Point] = Field(default_factory=list, max_length=80, description="Local footprint coordinates before rotation")
    base_elevation_m: float | None = Field(default=None, ge=0, le=500)
    top_installable: bool = Field(default=False, description="Flat top may carry panels, e.g. stair housing or shed roof; engineer confirms structure and access")
    kind: str | None = Field(default=None, max_length=30, description="Asset type for display (tank, tree_round, house...); shading uses the footprint prism")
    ai_ref: str | None = Field(default=None, max_length=60, description="Placed by the image reading; which box it came from")
    ai_edited: bool = Field(default=False, description="The engineer changed this object, so a new reading must leave it alone")
    height_assumed: bool = Field(default=False, description="Height is a library value, not read or measured")
    position_assumed: bool = Field(default=False, description="Position is a temporary spot, not read from the image")
    clear_height_m: float = Field(default=0, ge=0, le=100, description="Open height under a tree crown: sun passes below it. 0 treats the whole tree as solid (conservative)")
    roof_exit: bool | None = Field(default=None, description="Roof exit (stair housing, hatch); None infers it from the kind or label. Fire rules keep panels 3 m away")

    @model_validator(mode="after")
    def validate_footprint(self):
        if self.shape == "polygon":
            from shapely.geometry import Polygon
            if len(self.points)<3 or not Polygon([(p.x,p.y) for p in self.points]).is_valid:
                raise ValueError("Vật cản đa giác cần ít nhất 3 điểm, không tự cắt.")
            if Polygon([(p.x,p.y) for p in self.points]).area<0.001:
                raise ValueError("Vật cản không có diện tích.")
        return self


def _distinct_obstacles(items: list[RectObstacle]) -> list[RectObstacle]:
    if len({item.id for item in items}) != len(items) or any(not item.id.strip() for item in items):
        raise ValueError("Mỗi vật cản cần một mã riêng, không được để trống hoặc trùng nhau.")
    return items


ObstacleList = Annotated[list[RectObstacle], Field(max_length=100), AfterValidator(_distinct_obstacles)]


class RoofFace(StrictModel):
    id: str
    label: str = "Phần mái"
    polygon: list[Point] = Field(min_length=3, max_length=200)
    elevation_m: float = Field(default=6, ge=0, le=300)
    tilt_deg: float = Field(default=0, ge=0, le=60)
    azimuth_deg: float = Field(default=180, ge=0, le=360)
    installable: bool = True
    group: str | None = Field(default=None, max_length=40, description="Faces in one group form a continuous surface (e.g. vault strips): edge setback applies only around the group")


class PanelSpec(StrictModel):
    manufacturer: str = "LONGi"
    model: str = "Hi-MO 6 580W"
    width_m: float = Field(default=1.134, gt=0, le=10)
    height_m: float = Field(default=2.278, gt=0, le=10)
    power_w: float = Field(default=580.0, gt=0, le=2000)
    price_vnd: float = Field(default=2_650_000, ge=1)   # LONGi Hi-MO 6 580 W, Solar Saigon 26/05/2026
    voc_v: float = Field(default=52.1, gt=0)
    vmp_v: float = Field(default=43.6, gt=0)
    imp_a: float = Field(default=13.3, gt=0)

    @model_validator(mode="after")
    def validate_voltages(self):
        if self.vmp_v >= self.voc_v:
            raise ValueError("Vmp phải nhỏ hơn Voc.")
        return self


LOSS_FIELDS = ("temperature_pct", "soiling_pct", "iam_pct", "module_pct", "mismatch_pct", "dc_cable_pct",
               "inverter_pct", "ac_cable_pct", "availability_pct")


class YieldLosses(StrictModel):
    """Itemised losses from in-plane irradiance to energy at the meter (percent of what reaches each stage).
    Defaults are conservative planning values for rooftops in Việt Nam; the temperature loss is computed from
    the site's typical-year weather when that is loaded (services/weather.py). The product is the
    performance ratio; the frontend (src/yieldLosses.ts) uses the same formula."""
    temperature_pct: float = Field(default=8.0, ge=0, le=30, description="Cell temperature above 25 °C")
    soiling_pct: float = Field(default=4.0, ge=0, le=30, description="Dust, bird droppings; rain cleans part of the year")
    iam_pct: float = Field(default=2.5, ge=0, le=10, description="Reflection at oblique incidence")
    module_pct: float = Field(default=2.0, ge=0, le=10, description="First-year LID/LeTID and power tolerance")
    mismatch_pct: float = Field(default=1.5, ge=0, le=10)
    dc_cable_pct: float = Field(default=1.5, ge=0, le=10)
    inverter_pct: float = Field(default=2.5, ge=0, le=15, description="1 − weighted (Euro) efficiency")
    ac_cable_pct: float = Field(default=1.0, ge=0, le=10)
    availability_pct: float = Field(default=2.0, ge=0, le=30, description="Downtime and grid over-voltage trips at the end of LV lines")
    temp_coeff_pct: float = Field(default=-0.32, ge=-1, le=0, description="Pmax temperature coefficient, %/°C (PERC ≈ −0,35, TOPCon ≈ −0,30)")

    def performance_ratio(self) -> float:
        ratio = 1.0
        for name in LOSS_FIELDS:
            ratio *= 1 - getattr(self, name) / 100
        return round(ratio, 4)


class WeatherYear(StrictModel):
    """Typical-year weather on the 12 × 24 month-hour grid (index month*24 + local hour, values at HH:30)."""
    source: str = Field(max_length=200)
    latitude: float = Field(ge=-89, le=89)
    longitude: float = Field(ge=-180, le=180)
    ghi: list[float] = Field(min_length=288, max_length=288)
    dni: list[float] = Field(min_length=288, max_length=288)
    dhi: list[float] = Field(min_length=288, max_length=288)
    temp_air: list[float] = Field(min_length=288, max_length=288)
    wind: list[float] = Field(min_length=288, max_length=288)
    annual_ghi_kwh_m2: float = Field(gt=0, le=4000)

    @model_validator(mode="after")
    def physical(self):
        if any(v < 0 or v > 1500 for series in (self.ghi, self.dni, self.dhi) for v in series):
            raise ValueError("Dữ liệu thời tiết có bức xạ ngoài khoảng 0–1.500 W/m².")
        return self


class ProjectConfig(StrictModel):
    project_name: str = "SolarOpt Demo"
    latitude: float = Field(default=10.7769, ge=-89, le=89)
    longitude: float = Field(default=106.7009, ge=-180, le=180)
    roof_width_m: float = Field(default=10.0, gt=0, le=300)
    roof_height_m: float = Field(default=8.0, gt=0, le=300)
    roof_azimuth_deg: float = Field(default=180.0, ge=0, le=360)
    roof_tilt_deg: float = Field(default=0.0, ge=0, le=60)
    layout_edge_reserve_m: float = Field(default=0, ge=0, le=5, description="Additional packing reserve; independent of mandatory setback")
    layout_angle_deg: float | None = Field(default=None, ge=-180, le=180, description="In-plane panel angle; None searches roof-edge directions")
    north_rotation_deg: float = Field(default=0.0, ge=0, lt=360, description="Azimuth of the drawing's +Y axis, clockwise from true north")
    roof_elevation_m: float = Field(default=6.0, ge=0, le=300)
    roof_polygon: list[Point] = Field(default_factory=list, max_length=50)
    roof_faces: list[RoofFace] = Field(default_factory=list, max_length=24)
    roof_openings: list[list[Point]] = Field(default_factory=list, max_length=24)
    geometry_confirmed: bool = False
    dimensions_source: Literal["assumed", "reference", "measured"] = "assumed"
    measurement_image_width_px: float | None = Field(default=None, gt=0, le=40000)
    measurement_image_height_px: float | None = Field(default=None, gt=0, le=40000)
    dimensions_verified: bool = False
    calibration_reference_m: float | None = Field(default=None, gt=0, le=300)
    setback_m: float = Field(default=0.35, ge=0, le=10)
    panel_gap_m: float = Field(default=0.08, ge=0.02, le=5)
    obstacle_clearance_m: float = Field(default=0.25, ge=0, le=10)
    annual_irradiance_kwh_m2: float = Field(default=1581.0, gt=0, le=4000)
    irradiance_reference_tilt_deg: float = Field(default=0, ge=0, le=60)
    irradiance_reference_azimuth_deg: float = Field(default=180, ge=0, le=360)
    performance_ratio: float = Field(default=0.82, gt=0, le=1)
    budget_vnd: float = Field(default=100_000_000, ge=0)
    target_energy_kwh_year: float | None = Field(default=None, gt=0, le=10_000_000)
    # Mounting on flat faces (sloped faces stay flush): tilted racks in rows, or 1-axis N-S trackers.
    mounting: Literal["flush", "tilted_rack", "tracker"] = "flush"
    rack_tilt_deg: float = Field(default=15.0, ge=1, le=45)
    rack_azimuth_deg: float = Field(default=180.0, ge=0, le=360)
    tracker_gcr: float = Field(default=0.4, ge=0.2, le=0.8, description="Panel width across the axis / row pitch")
    tracker_max_angle_deg: float = Field(default=55.0, ge=20, le=70)
    # Typical-year weather replaces the clear-sky model for transposition, seasonality and shading weights.
    weather: WeatherYear | None = None
    # When present, the performance ratio is the product of these losses (set by the validator below).
    yield_losses: YieldLosses | None = None
    # Fire-safety layout of the Fire Police guidance 3288/C07-P4 (08/9/2020, replaced by 207/C07-P4 of 09/8/2024): groups of at most 40 × 40 m
    # with 1,5 m breaks, nothing within 3 m of roof exits, 2,5 m from a perimeter parapet (services/geometry.py).
    fire_code: bool = False
    parapet: bool = Field(default=False, description="Roof has a railing or parapet around its perimeter")

    @model_validator(mode="after")
    def validate_weather_and_losses(self):
        if self.weather and (abs(self.weather.latitude - self.latitude) > .1 or abs(self.weather.longitude - self.longitude) > .1):
            raise ValueError("Dữ liệu thời tiết thuộc vị trí khác (lệch hơn khoảng 10 km); tải lại dữ liệu thời tiết cho vị trí mới.")
        if self.yield_losses:
            self.performance_ratio = self.yield_losses.performance_ratio()
        return self

    @model_validator(mode="after")
    def validate_polygon(self):
        from shapely.geometry import Polygon, box
        boundary = box(0,0,self.roof_width_m,self.roof_height_m)
        if self.roof_polygon:
            poly = Polygon([(p.x, p.y) for p in self.roof_polygon]) if len(self.roof_polygon) >= 3 else None
            if poly is None or not poly.is_valid or poly.area < 0.1:
                raise ValueError("Đường viền mái cần ít nhất 3 điểm, không tự cắt và có diện tích dương.")
            if any(p.x < 0 or p.y < 0 or p.x > self.roof_width_m or p.y > self.roof_height_m for p in self.roof_polygon):
                raise ValueError("Điểm biên mái phải nằm trong kích thước khung mái.")
            boundary = poly
        # Coordinates travel rounded (4–5 decimals), so a face cut along a slanted traced edge can sit a few
        # hundredths of a millimetre outside it. 1 mm is far below any measurement and keeps real errors out.
        slack=boundary.buffer(1e-3,join_style=2)
        faces=[]
        ids=set()
        for face in self.roof_faces:
            poly=Polygon([(p.x,p.y) for p in face.polygon])
            if not poly.is_valid or poly.area<0.01:
                raise ValueError(f"Phần mái “{face.label}” bị tự cắt hoặc gần như không có diện tích; vẽ lại phần mái này.")
            if not slack.covers(poly):
                raise ValueError(f"Phần mái “{face.label}” vượt ra ngoài biên mái; kéo các đỉnh của nó vào trong biên.")
            if face.id in ids or any(poly.intersection(old).area>max(1e-3,1e-4*poly.area) for old in faces):
                raise ValueError("Các phần mái không được trùng tên định danh hoặc chồng diện tích.")
            faces.append(poly);ids.add(face.id)
        for points in self.roof_openings:
            if len(points)<3 or len(points)>80:
                raise ValueError("Khoảng trống mái cần 3–80 điểm.")
            poly=Polygon([(p.x,p.y) for p in points])
            if not poly.is_valid or poly.area<.01 or not slack.covers(poly):
                raise ValueError("Khoảng trống phải nằm trong biên mái và không tự cắt.")
        return self


class SunRequest(StrictModel):
    latitude: float = Field(default=10.7769, ge=-90, le=90)
    longitude: float = Field(default=106.7009, ge=-180, le=180)
    date: date
    hour_local: float = Field(ge=0, le=23.99)
    timezone: str = "Asia/Ho_Chi_Minh"

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Múi giờ không hợp lệ.") from exc
        return value


class SunPosition(StrictModel):
    altitude_deg: float
    azimuth_deg: float
    zenith_deg: float
    source: str = "pvlib"


class CandidatePanel(StrictModel):
    id: str
    x: float
    y: float
    width_m: float = Field(gt=0, le=10)
    height_m: float = Field(gt=0, le=10)
    rotation_deg: float = Field(default=0, ge=-180, le=180)
    annual_energy_kwh: float = Field(ge=0)
    shading_loss_pct: float = Field(ge=0, le=100)
    preserved: bool = False
    face_id: str = "base"
    placement: float = Field(default=0, ge=0, le=1, description="1 at the centre of its roof face, 0 at the farthest usable edge; tie-breaker only")


class DesignRequest(BaseModel):
    evidence: ProjectEvidence | None = None
    config: ProjectConfig
    panel: PanelSpec
    obstacles: ObstacleList = Field(default_factory=list)
    sun: SunPosition | None = None
    objective: Objective = "balanced"
    previous_panels: list[CandidatePanel] = []
    minimal_repair_weight: float = 0.0

    @model_validator(mode="after")
    def require_energy_target(self):
        if self.objective == "min_cost" and self.config.target_energy_kwh_year is None:
            raise ValueError("Nhập điện năng mục tiêu (kWh/năm) để tính phương án giảm chi phí.")
        return self


class DesignMetrics(StrictModel):
    panel_count: int
    peak_power_kwp: float
    annual_energy_kwh: float
    annual_energy_mwh: float
    estimated_cost_vnd: float
    average_shading_loss_pct: float
    maximum_shading_loss_pct: float = 0
    roof_utilization_pct: float
    preserved_panel_count: int = 0
    layout_preservation_rate_pct: float = 0.0
    usable_area_m2: float | None = None
    area_upper_bound_panels: int | None = None


class LayoutTrial(BaseModel):
    search_stage: Literal["coarse", "refined"] = "coarse"
    angle_deg: float
    offset_x_m: float
    offset_y_m: float
    candidate_count: int
    geometry_candidate_count: int = 0
    shading_rejected_count: int = 0
    robustness_rejected_count: int = 0
    target_met: bool | None = None
    panel_count: int
    annual_energy_kwh: float
    objective_score: float
    selected: bool = False
    cluster_count: int | None = None
    single_panel_count: int | None = None
    baseline_panel_count: int | None = None


class RobustnessCheck(BaseModel):
    id: str
    name: str
    status: Literal["PASS", "WARN", "FAIL"]
    detail: str


class DesignResult(BaseModel):
    panels: list[CandidatePanel]
    metrics: DesignMetrics
    warnings: list[str] = []
    solver_status: str = "UNKNOWN"
    layout_trials: list[LayoutTrial] = Field(default_factory=list)
    objective: Objective | None = None
    target_energy_kwh_year: float | None = None
    target_met: bool | None = None
    robustness_checks: list[RobustnessCheck] = Field(default_factory=list)
    monthly_energy_kwh: list[float] = Field(default_factory=list, description="Annual energy spread by month (clear-sky seasonality)")
    month_hour_kwh: list[float] = Field(default_factory=list, description="Energy of a typical day of each month, hour by hour (index month*24 + local hour), kWh")


class VerifyRequest(BaseModel):
    evidence: ProjectEvidence | None = None
    config: ProjectConfig
    panel: PanelSpec
    obstacles: ObstacleList = Field(default_factory=list)
    design: DesignResult
    sun: SunPosition | None = None


class CheckResult(BaseModel):
    id: str
    label: str
    status: Literal["PASS", "FAIL", "WARN"]
    detail: str
    affected_panel_ids: list[str] = Field(default_factory=list)


class VerifyResult(BaseModel):
    valid: bool
    checks: list[CheckResult]


class StressRequest(BaseModel):
    config: ProjectConfig
    panel: PanelSpec
    obstacles: ObstacleList = Field(default_factory=list)
    design: DesignResult
    sun: SunPosition | None = None


class StressPreviewRequest(StressRequest):
    scenario_id: Literal['base','obs20','obs30','roof2','panel1','irr15','setback','budget']
    date: date
    hour_local: float = Field(ge=0, le=23.99)


class StressScenarioResult(BaseModel):
    id: str
    name: str
    status: Literal["PASS", "WARN", "FAIL"]
    panel_count: int
    annual_energy_kwh: float
    detail: str
    failed_checks: list[CheckResult] = Field(default_factory=list)
    warning_checks: list[CheckResult] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    affected_panel_ids: list[str] = Field(default_factory=list)


class ReviewQuestion(BaseModel):
    question_id: str
    criticality: Literal["CRITICAL", "HIGH", "MEDIUM"]
    trigger_code: str
    scenario_witness_id: str
    metric_value: float = 0.0
    prompt: str


class StressResult(BaseModel):
    passed: int
    total: int
    warned: int = 0
    failed: int = 0
    scenarios: list[StressScenarioResult]
    review_gate: Literal["ASK_ENGINEER", "PROCEED_WITH_ADVISORY_CHECKS"] = "PROCEED_WITH_ADVISORY_CHECKS"
    review_triggers: list[str] = Field(default_factory=list)
    ranked_questions: list[ReviewQuestion] = Field(default_factory=list)
    worst_case_energy_kwh: float | None = None
    energy_swing_pct: float = 0.0


class RobustAuditArmSummary(BaseModel):
    arm_id: str
    raw_status: str
    panel_count: int
    nominal_energy_kwh: float
    price_of_robustness_pct: float = 0.0
    design_hard_feasible_rate: float
    heldout_hard_feasible_rate: float
    design_worst_case_kwh: float
    heldout_worst_case_kwh: float
    solve_ms: float


class RobustAuditResult(BaseModel):
    scope: str = "DRAFT_RESEARCH_PRELIMINARY_SCREENING"
    n_candidates: int
    n_conflict_edges: int
    design_scenario_count: int
    heldout_scenario_count: int
    nominal: RobustAuditArmSummary
    robust_maxmin: RobustAuditArmSummary
    robust_panels: list[CandidatePanel] = Field(default_factory=list)
    review_gate: Literal["ASK_ENGINEER", "PROCEED_WITH_ADVISORY_CHECKS"]
    review_triggers: list[str] = Field(default_factory=list)
    ranked_questions: list[ReviewQuestion] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)


class RepairRequest(BaseModel):
    evidence: ProjectEvidence | None = None
    config: ProjectConfig
    panel: PanelSpec
    previous_config: ProjectConfig | None = None
    previous_panel: PanelSpec | None = None
    obstacles_before: ObstacleList
    obstacles_after: ObstacleList
    previous_design: DesignResult
    sun: SunPosition | None = None
    objective: Objective = "balanced"
    minimal_repair_weight: float = 250.0


class DependencyImpact(BaseModel):
    changed_input: str
    affected_nodes: list[str]
    reused_nodes: list[str]
    recomputation_ratio_pct: float


class RepairResult(BaseModel):
    impact: DependencyImpact
    design: DesignResult
    verification: VerifyResult


class NormalizedPoint(StrictModel):
    x: float = Field(ge=0, le=100)
    y: float = Field(ge=0, le=100)


class VisionObstacle(StrictModel):
    id: str
    label: str
    kind: str = Field(default="other", max_length=30)
    scope: Literal["roof", "around"] = "roof"
    # Percent of the roof box; objects around the roof fall outside 0-100.
    x_pct: float = Field(ge=-1000, le=1100)
    y_pct: float = Field(ge=-1000, le=1100)
    width_pct: float = Field(ge=0, le=1000)
    depth_pct: float = Field(ge=0, le=1000)
    height_m: float | None = Field(default=None, ge=0, le=500)
    confidence: float = Field(ge=0, le=1)
    observation: str = ""
    requires_placement: bool = False


class DimensionLabel(StrictModel):
    text: str = Field(default="", max_length=40)
    value_m: float | None = Field(default=None, gt=0, le=10000)
    interpretation: str = Field(default="", max_length=80)
    axis: Literal["horizontal", "vertical", "other"] = "other"
    start: NormalizedPoint | None = None
    end: NormalizedPoint | None = None
    length_px: float | None = None
    m_per_px: float | None = None
    outlier: bool = False


class DimensionCheck(StrictModel):
    labels: list[DimensionLabel] = Field(default_factory=list, max_length=20)
    scale_m_per_px: float | None = None
    scale_spread_pct: float | None = None
    consistent: bool | None = None
    suggested_width_m: float | None = Field(default=None, gt=0, le=300)
    suggested_height_m: float | None = Field(default=None, gt=0, le=300)
    width_basis: str = ""
    height_basis: str = ""
    notes: list[str] = []


class VisionResult(StrictModel):
    mode: Literal["gemini", "groq", "ollama", "openai", "manual", "demo"]
    model: str = ""
    roof_width_m: float | None = Field(default=None, gt=0, le=300)
    roof_height_m: float | None = Field(default=None, gt=0, le=300)
    roof_confidence: float = Field(default=0, ge=0, le=1)
    obstacles: list[VisionObstacle]
    extracted_text: list[str] = []
    notes: list[str] = []
    roof_polygon_pct: list[NormalizedPoint] = Field(default_factory=list, max_length=50)
    events: list[dict] = []
    cached: bool = False
    replay: str = Field(default="", description="Set when a demo recording was replayed instead of calling the model")
    elapsed_ms: float = 0
    input_kind: str = "drone"
    preview_data_url: str | None = None
    roof_polygon_image_pct: list[NormalizedPoint] = Field(default_factory=list, max_length=80)
    roof_crop_data_url: str | None = None
    roof_aspect_ratio: float | None = None
    coordinate_version: int = 1
    relevant: bool = True
    image_type: Literal["roof_photo", "roof_drawing", "partial_roof", "other", ""] = ""
    reject_reason: str = Field(default="", max_length=300)
    dimensions: DimensionCheck | None = None
    roof_shape: Literal["flat", "shed", "gable", "hip", "barrel", "parabolic", "other", "unknown"] = "unknown"
    ridge_axis: Literal["horizontal", "vertical", "unknown"] = "unknown"
    rise_m: float | None = Field(default=None, gt=0, le=50)

    @model_validator(mode="after")
    def validate_extraction(self):
        if self.roof_polygon_pct:
            from shapely.geometry import Polygon
            if len(self.roof_polygon_pct) < 3:
                raise ValueError("Đường biên AI thiếu điểm.")
            polygon = Polygon([(p.x, p.y) for p in self.roof_polygon_pct])
            if not polygon.is_valid or polygon.area <= 0:
                raise ValueError("Đường biên AI tự cắt hoặc không có diện tích.")
        return self


class SceneRequest(BaseModel):
    config: ProjectConfig
    obstacles: ObstacleList = Field(default_factory=list)
    date: date
    hour_local: float = Field(ge=0, le=23.99)
    heatmap: bool = True


class SunMapRequest(BaseModel):
    config: ProjectConfig
    obstacles: ObstacleList = Field(default_factory=list)


class IrradianceResult(BaseModel):
    source: Literal["PVGIS", "fallback"]
    annual_irradiance_kwh_m2: float
    specific_yield_kwh_kwp: float
    detail: str
    reference_tilt_deg: float = 0
    reference_azimuth_deg: float = 180
    # PVGIS yield / plane irradiance: its own temperature, angular and system losses as one ratio.
    # Pair it with this irradiance; pairing PVGIS irradiance with a generic 0.82 overstates the yield.
    performance_ratio: float | None = None

class UncertaintyRequest(BaseModel):
    config: ProjectConfig
    panel: PanelSpec
    obstacles: ObstacleList
    obstacle_id: str
    low_height_m: float
    high_height_m: float
    objective: Objective = "balanced"


class UncertaintyResult(BaseModel):
    obstacle_id: str
    low_design: DesignResult
    high_design: DesignResult
    layout_difference_pct: float
    energy_difference_pct: float
    validity_changed: bool
    impact_score: float
    action: Literal["AUTO_CONTINUE", "ASK_ENGINEER"]
    explanation: str
