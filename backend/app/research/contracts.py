"""Typed, immutable data contracts and canonical hashing for SolarOpt Research Edition.

Enforces:
- schema_version = 1 on all contracts
- extra = "forbid", allow_inf_nan = False, frozen = True
- canonical UTF-8 JSON with sorted keys and -0.0 normalized to 0.0
- strict geometric topology & scale-confirmation invariants
- strict separation of solver raw status, scope, and bounds
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from shapely.geometry import Polygon

from app.research import PUBLICATION_STATE_DEFAULT, RESEARCH_SCHEMA_VERSION

# ---------------------------------------------------------------------------
# Strict limits (P0 defaults, never looser than production API limits)
# ---------------------------------------------------------------------------
MAX_IMAGE_BYTES = 12 * 1024 * 1024  # 12 MiB
MAX_DECODED_PIXELS = 20_000_000     # 20 MP
MAX_IMAGE_CHANNELS = 4
MAX_FACES_P0 = 12
MAX_OBSTACLES_P0 = 64
MAX_OPENINGS_P0 = 24
MAX_VERTICES_PER_RING = 512
MAX_CANDIDATES_P0 = 1000
MAX_CONFLICT_EDGES_P0 = 200_000

# ---------------------------------------------------------------------------
# Controlled vocabularies
# ---------------------------------------------------------------------------
EvidenceKind = Literal[
    "REAL_CPU",
    "REAL_GPU",
    "SYNTHETIC_REAL_ALGORITHM",
    "REPLAY",
    "MOCK_CONTRACT",
    "HUMAN_FIELD_MEASURED",
]

CorpusOrigin = Literal["real", "synthetic"]

RightsStatus = Literal[
    "APPROVED_LOCAL_OFFLINE",
    "APPROVED_SYNTHETIC",
    "BLOCKED_RIGHTS",
    "BLOCKED_ASSETS_AND_HW",
    "BLOCKED_PRIVACY_CONSENT",
    "PROHIBITED",
]

PromptProtocol = Literal[
    "GT_BOX",
    "JITTER_BOX",
    "HUMAN_BOX",
    "FULL_TILE",
    "ORACLE_CLICK_DIAGNOSTIC",
]

CalibrationMode = Literal[
    "UNSCALED",
    "ORTHO_AFFINE",
    "MEASURED_SIMILARITY",
    "PLANAR_HOMOGRAPHY",
]

ConfirmationState = Literal[
    "UNCONFIRMED_DRAFT",
    "SYNTHETIC_GROUND_TRUTH",
    "ENGINEER_CONFIRMED",
]

ProvenanceSource = Literal[
    "MEASURED",
    "REFERENCE",
    "ASSUMED",
    "UNKNOWN",
    "SYNTHETIC_ORACLE",
]

RawSolverStatus = Literal[
    "OPTIMAL",
    "FEASIBLE",
    "INFEASIBLE",
    "UNKNOWN",
    "MODEL_INVALID",
    "EXACT_DISJOINT_GRID",
    "EXACT_EXHAUSTIVE",
    "GREEDY_HEURISTIC",
    "LOCAL_SWAP_HEURISTIC",
    "GREEDY_FALLBACK",
    "NO_CANDIDATE_IN_SEARCH",
    "EMPTY_FEASIBLE",
    "INFEASIBLE_IN_UNIVERSE",
    "SEARCH_LIMIT",
    "TIMEOUT",
]

SolverScope = Literal[
    "SINGLE_DISJOINT_GRID",
    "FINITE_CONFLICT_UNIVERSE",
    "EXACT_SMALL_ORACLE",
    "LOCAL_REPAIR_NEIGHBORHOOD",
    "LEGACY_ADAPTER",
]

CheckStatus = Literal["PASS", "WARN", "FAIL", "NOT_EVALUATED"]

PublicationState = Literal["DRAFT_RESEARCH"]

RunStatus = Literal[
    "PENDING",
    "RUNNING",
    "SUCCESS",
    "PARTIAL",
    "FAILED",
    "TIMEOUT",
    "NO_CANDIDATE_IN_SEARCH",
    "INFEASIBLE_IN_UNIVERSE",
    "EMPTY_FEASIBLE",
    "SKIPPED_RIGHTS",
    "BLOCKED",
    "NOT_RUN",
]


# ---------------------------------------------------------------------------
# Canonical JSON & SHA-256 helpers (never use Python's salted hash())
# ---------------------------------------------------------------------------
def _normalize_value(value: Any) -> Any:
    """Normalize -0.0 to 0.0 and validate finiteness recursively."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite float forbidden in canonical payload: {value!r}")
        return 0.0 if value == 0.0 else value
    if isinstance(value, int):
        return value
    if isinstance(value, str) or value is None:
        return value
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("Timestamps must be timezone-aware UTC/offset datetimes.")
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, BaseModel):
        return _normalize_value(value.model_dump(mode="python"))
    if isinstance(value, dict):
        return {str(k): _normalize_value(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_normalize_value(item) for item in value]
    raise TypeError(f"Unsupported type for canonical JSON serialization: {type(value).__name__}")


def canonical_json(obj: Any) -> str:
    """Serialize object to deterministic UTF-8 canonical JSON (sorted keys, no NaN/Inf, no -0.0)."""
    normalized = _normalize_value(obj)
    return json.dumps(normalized, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def sha256_canonical(obj: Any) -> str:
    """SHA-256 hex digest of canonical JSON bytes."""
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    """SHA-256 hex digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _check_finite_point(pt: tuple[float, float]) -> tuple[float, float]:
    x, y = float(pt[0]), float(pt[1])
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError("Point coordinates must be finite.")
    return (0.0 if x == 0.0 else x, 0.0 if y == 0.0 else y)


def _validate_ring(ring: list[tuple[float, float]], min_area: float = 1e-9, label: str = "ring") -> Polygon:
    if len(ring) < 3:
        raise ValueError(f"{label} requires at least 3 vertices.")
    if len(ring) > MAX_VERTICES_PER_RING:
        raise ValueError(f"{label} exceeds vertex limit {MAX_VERTICES_PER_RING}.")
    pts = [_check_finite_point(p) for p in ring]
    poly = Polygon(pts)
    if not poly.is_valid:
        raise ValueError(f"{label} is topologically invalid (self-intersecting or degenerate).")
    if poly.area <= min_area:
        raise ValueError(f"{label} must have positive area > {min_area}.")
    return poly


# ---------------------------------------------------------------------------
# Base immutable strict contract
# ---------------------------------------------------------------------------
class ResearchModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False,
        frozen=True,
        validate_default=True,
    )
    schema_version: int = Field(default=RESEARCH_SCHEMA_VERSION, ge=1, le=1)

    def canonical_json(self) -> str:
        return canonical_json(self)

    def content_sha256(self) -> str:
        return sha256_canonical(self)


# ---------------------------------------------------------------------------
# 1. AssetRef
# ---------------------------------------------------------------------------
class AssetRef(ResearchModel):
    asset_id: str = Field(min_length=1, max_length=128)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bytes: int = Field(ge=1)
    media_type: str = Field(min_length=3, max_length=64)
    width_px: int | None = Field(default=None, ge=1)
    height_px: int | None = Field(default=None, ge=1)
    channels: int | None = Field(default=None, ge=1, le=MAX_IMAGE_CHANNELS)
    origin: CorpusOrigin
    source_revision: str = Field(min_length=1, max_length=128)
    license: str = Field(min_length=1, max_length=128)
    rights_status: RightsStatus
    location_group: str = Field(min_length=1, max_length=128)
    relative_path: str = Field(min_length=1, max_length=512)

    @field_validator("relative_path")
    @classmethod
    def reject_unsafe_path(cls, v: str) -> str:
        norm = v.replace("\\", "/")
        if norm.startswith("/") or ":" in norm or ".." in norm.split("/"):
            raise ValueError(f"Asset relative_path must be a safe root-relative path: {v!r}")
        return norm

    @model_validator(mode="after")
    def check_image_limits(self) -> "AssetRef":
        if self.media_type.startswith("image/"):
            if self.bytes > MAX_IMAGE_BYTES and self.origin != "real":
                raise ValueError(f"Encoded asset exceeds max {MAX_IMAGE_BYTES} bytes.")
            if self.width_px is not None and self.height_px is not None:
                if self.width_px * self.height_px > MAX_DECODED_PIXELS:
                    raise ValueError(f"Decoded pixel count exceeds limit {MAX_DECODED_PIXELS}.")
        return self


# ---------------------------------------------------------------------------
# 2. PixelFrame
# ---------------------------------------------------------------------------
class PixelFrame(ResearchModel):
    """Explicit pixel coordinate frame and affine transform chain.

    Convention: x right, y down, origin upper-left, continuous pixel-edge [0, W] x [0, H],
    pixel centers at (i + 0.5, j + 0.5).
    Matrices are 2x3 row-major affine transforms [[a, b, tx], [c, d, ty]] mapping source -> dest.
    """
    frame_id: str = Field(min_length=1, max_length=128)
    width_px: int = Field(ge=1)
    height_px: int = Field(ge=1)
    pixel_convention: Literal["pixel_edge_0_to_wh_center_plus_half"] = "pixel_edge_0_to_wh_center_plus_half"
    axis_convention: Literal["x_right_y_down_origin_ul"] = "x_right_y_down_origin_ul"
    exif_orientation_applied: int = Field(default=1, ge=1, le=8)
    raw_to_oriented: list[list[float]] = Field(
        default_factory=lambda: [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
        min_length=2,
        max_length=2,
    )
    oriented_to_crop: list[list[float]] = Field(
        default_factory=lambda: [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
        min_length=2,
        max_length=2,
    )
    crop_to_model: list[list[float]] = Field(
        default_factory=lambda: [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
        min_length=2,
        max_length=2,
    )
    crs_epsg: int | None = Field(default=None, ge=1000, le=999999)
    crs_wkt: str | None = Field(default=None, max_length=4096)
    pixel_to_geo: list[list[float]] | None = Field(default=None, min_length=2, max_length=2)
    gsd_m_per_px: float | None = Field(default=None, gt=0, le=100.0)
    nodata_value: float | None = None

    @model_validator(mode="after")
    def validate_matrices(self) -> "PixelFrame":
        if self.width_px * self.height_px > MAX_DECODED_PIXELS:
            raise ValueError(f"PixelFrame exceeds {MAX_DECODED_PIXELS} pixels.")
        for name in ("raw_to_oriented", "oriented_to_crop", "crop_to_model", "pixel_to_geo"):
            mat = getattr(self, name)
            if mat is None:
                continue
            if len(mat) != 2 or any(len(row) != 3 for row in mat):
                raise ValueError(f"{name} must be a 2x3 affine matrix.")
            det = mat[0][0] * mat[1][1] - mat[0][1] * mat[1][0]
            if abs(det) < 1e-18:
                raise ValueError(f"{name} is singular (det={det}); invertible affine required.")
        return self


# ---------------------------------------------------------------------------
# 3. PromptSpec
# ---------------------------------------------------------------------------
class PromptPoint(ResearchModel):
    x_px: float
    y_px: float
    label: Literal[0, 1]  # 1 = foreground, 0 = background


class PromptStroke(ResearchModel):
    points_px: list[tuple[float, float]] = Field(min_length=1, max_length=400)
    radius_px: float = Field(gt=0, le=500)
    label: Literal[0, 1]


class PromptSpec(ResearchModel):
    case_id: str = Field(min_length=1, max_length=128)
    instance_id: str = Field(min_length=1, max_length=128)
    frame_id: str = Field(min_length=1, max_length=128)
    protocol: PromptProtocol
    box_xyxy_px: tuple[float, float, float, float] | None = None
    points: list[PromptPoint] = Field(default_factory=list, max_length=100)
    strokes: list[PromptStroke] = Field(default_factory=list, max_length=80)
    generation_source: str = Field(min_length=1, max_length=128)
    seed: int = Field(ge=0)
    click_count: int = Field(default=0, ge=0)
    interaction_time_s: float | None = Field(default=None, ge=0)
    prompt_hash: str = Field(default="")

    @model_validator(mode="after")
    def validate_protocol(self) -> "PromptSpec":
        if self.protocol == "FULL_TILE":
            if self.box_xyxy_px is not None or self.points or self.strokes:
                raise ValueError("FULL_TILE protocol forbids GT boxes, points, or strokes.")
        else:
            if self.box_xyxy_px is not None:
                x0, y0, x1, y1 = self.box_xyxy_px
                if x1 <= x0 or y1 <= y0:
                    raise ValueError(f"Invalid box_xyxy_px: {self.box_xyxy_px}; requires x1>x0 and y1>y0.")
        expected_hash = sha256_canonical({
            "case_id": self.case_id,
            "instance_id": self.instance_id,
            "frame_id": self.frame_id,
            "protocol": self.protocol,
            "box_xyxy_px": list(self.box_xyxy_px) if self.box_xyxy_px else None,
            "points": [p.model_dump() for p in self.points],
            "strokes": [s.model_dump() for s in self.strokes],
            "seed": self.seed,
        })
        if self.prompt_hash and self.prompt_hash != expected_hash:
            raise ValueError("Provided prompt_hash does not match canonical prompt contents.")
        object.__setattr__(self, "prompt_hash", expected_hash)
        return self


# ---------------------------------------------------------------------------
# 4. MaskResult
# ---------------------------------------------------------------------------
class MaskResult(ResearchModel):
    case_id: str = Field(min_length=1, max_length=128)
    arm_id: str = Field(min_length=1, max_length=128)
    frame_id: str = Field(min_length=1, max_length=128)
    width_px: int = Field(ge=1)
    height_px: int = Field(ge=1)
    status: Literal["OK", "EMPTY", "FAILED", "TIMEOUT"]
    failure_reason: str | None = None
    raw_mask_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    vector_mask_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    raw_mask_ref: str | None = None
    outer_polygons_px: list[list[tuple[float, float]]] = Field(default_factory=list)
    hole_polygons_px: list[list[tuple[float, float]]] = Field(default_factory=list)
    discarded_region_count: int = Field(default=0, ge=0)
    topology_valid: bool = True
    topology_notes: list[str] = Field(default_factory=list)
    score_kind: str = Field(default="none", max_length=64)
    score_value: float | None = None
    model_revision: str = Field(min_length=1, max_length=128)
    timings_ms: dict[str, float] = Field(default_factory=dict)
    needs_review: bool = True
    publication_state: PublicationState = PUBLICATION_STATE_DEFAULT


# ---------------------------------------------------------------------------
# 5. Calibration
# ---------------------------------------------------------------------------
class ControlPointPair(ResearchModel):
    image_xy_px: tuple[float, float]
    world_xy_m: tuple[float, float]
    role: Literal["control", "independent_check"]


class Calibration(ResearchModel):
    calibration_id: str = Field(min_length=1, max_length=128)
    mode: CalibrationMode
    control_points: list[ControlPointPair] = Field(default_factory=list)
    transform_matrix: list[list[float]] | None = None  # 2x3 affine or 3x3 homography
    scale_m_per_px: float | None = Field(default=None, gt=0)
    control_residual_rmse_m: float | None = Field(default=None, ge=0)
    check_residual_rmse_m: float | None = Field(default=None, ge=0)
    scale_uncertainty_rel: float | None = Field(default=None, ge=0, le=1.0)
    confirmation_state: ConfirmationState = "UNCONFIRMED_DRAFT"
    source: ProvenanceSource = "UNKNOWN"
    measured_at_utc: datetime | None = None

    @model_validator(mode="after")
    def enforce_scale_confirmation_invariant(self) -> "Calibration":
        if self.mode == "UNSCALED":
            if self.confirmation_state == "ENGINEER_CONFIRMED":
                raise ValueError("UNSCALED calibration cannot be marked ENGINEER_CONFIRMED.")
            if self.scale_m_per_px is not None:
                raise ValueError("UNSCALED calibration must not carry scale_m_per_px.")
        else:
            if self.scale_m_per_px is None and self.transform_matrix is None:
                raise ValueError(f"Calibration mode {self.mode} requires scale_m_per_px or transform_matrix.")
            if self.mode == "PLANAR_HOMOGRAPHY":
                controls = [p for p in self.control_points if p.role == "control"]
                if len(controls) < 4:
                    raise ValueError("PLANAR_HOMOGRAPHY requires at least 4 coplanar control points.")
        return self


# ---------------------------------------------------------------------------
# 6. RoofGeometry
# ---------------------------------------------------------------------------
class RoofFaceSpec(ResearchModel):
    face_id: str = Field(min_length=1, max_length=64)
    label: str = Field(default="Roof face", max_length=128)
    outer_ring_m: list[tuple[float, float]] = Field(min_length=3, max_length=MAX_VERTICES_PER_RING)
    holes_m: list[list[tuple[float, float]]] = Field(default_factory=list, max_length=MAX_OPENINGS_P0)
    elevation_m: float = Field(default=6.0, ge=0.0, le=300.0)
    origin_xy_m: tuple[float, float] = (0.0, 0.0)
    tilt_deg: float = Field(default=0.0, ge=0.0, le=60.0)
    azimuth_deg: float = Field(default=180.0, ge=0.0, le=360.0)
    installable: bool = True
    group: str | None = Field(default=None, max_length=40)
    mount: Literal["flush", "tilted_rack", "tracker"] = "flush"
    confirmed: bool = False

    @model_validator(mode="after")
    def validate_topology(self) -> "RoofFaceSpec":
        outer = _validate_ring(self.outer_ring_m, min_area=0.01, label=f"face[{self.face_id}].outer")
        hole_polys: list[Polygon] = []
        for idx, hring in enumerate(self.holes_m):
            hpoly = _validate_ring(hring, min_area=0.01, label=f"face[{self.face_id}].hole[{idx}]")
            if not outer.buffer(1e-6).covers(hpoly):
                raise ValueError(f"face[{self.face_id}].hole[{idx}] is not contained in outer ring.")
            if any(hpoly.intersection(prev).area > 1e-6 for prev in hole_polys):
                raise ValueError(f"face[{self.face_id}].hole[{idx}] overlaps another hole.")
            hole_polys.append(hpoly)
        return self


class ObstacleSpec(ResearchModel):
    obstacle_id: str = Field(min_length=1, max_length=64)
    label: str = Field(default="Obstacle", max_length=128)
    footprint_m: list[tuple[float, float]] = Field(min_length=3, max_length=MAX_VERTICES_PER_RING)
    base_z_m: float | None = Field(default=None, ge=0.0, le=500.0)
    height_m: float = Field(ge=0.0, le=500.0)
    scope: Literal["roof", "neighbor"] = "roof"
    top_installable: bool = False
    top_confirmed: bool = False
    source: ProvenanceSource = "UNKNOWN"
    confirmed: bool = False

    @model_validator(mode="after")
    def validate_obstacle(self) -> "ObstacleSpec":
        _validate_ring(self.footprint_m, min_area=1e-4, label=f"obstacle[{self.obstacle_id}]")
        if self.top_installable and not self.top_confirmed and self.source != "SYNTHETIC_ORACLE":
            raise ValueError(
                f"obstacle[{self.obstacle_id}] top_installable=True requires explicit top_confirmed=True."
            )
        return self


class RoofGeometry(ResearchModel):
    geometry_id: str = Field(min_length=1, max_length=128)
    units: Literal["m"] = "m"
    calibration: Calibration
    north_rotation_deg: float = Field(default=0.0, ge=0.0, lt=360.0)
    outer_rings_m: list[list[tuple[float, float]]] = Field(min_length=1, max_length=MAX_FACES_P0)
    holes_m: list[list[tuple[float, float]]] = Field(default_factory=list, max_length=MAX_OPENINGS_P0)
    no_go_rings_m: list[list[tuple[float, float]]] = Field(default_factory=list, max_length=MAX_OBSTACLES_P0)
    faces: list[RoofFaceSpec] = Field(min_length=1, max_length=MAX_FACES_P0)
    obstacles: list[ObstacleSpec] = Field(default_factory=list, max_length=MAX_OBSTACLES_P0)
    confirmation_state: ConfirmationState = "UNCONFIRMED_DRAFT"
    needs_review: bool = True

    @model_validator(mode="after")
    def validate_roof_geometry(self) -> "RoofGeometry":
        if self.calibration.mode == "UNSCALED":
            raise ValueError("RoofGeometry with metric units='m' requires a calibrated (non-UNSCALED) Calibration.")
        if self.confirmation_state == "ENGINEER_CONFIRMED" and self.calibration.confirmation_state != "ENGINEER_CONFIRMED":
            raise ValueError("RoofGeometry cannot be ENGINEER_CONFIRMED when Calibration is unconfirmed.")
        outer_polys = [
            _validate_ring(r, min_area=0.1, label=f"outer_ring[{i}]")
            for i, r in enumerate(self.outer_rings_m)
        ]
        for i in range(len(outer_polys)):
            for j in range(i + 1, len(outer_polys)):
                if outer_polys[i].intersection(outer_polys[j]).area > 1e-6:
                    raise ValueError(f"Multipart outer rings {i} and {j} overlap.")
        hole_polys: list[Polygon] = []
        for idx, hring in enumerate(self.holes_m):
            hpoly = _validate_ring(hring, min_area=0.01, label=f"roof_hole[{idx}]")
            if not any(op.buffer(1e-6).covers(hpoly) for op in outer_polys):
                raise ValueError(f"roof_hole[{idx}] must lie inside one of the outer roof rings.")
            if any(hpoly.intersection(prev).area > 1e-6 for prev in hole_polys):
                raise ValueError(f"roof_hole[{idx}] overlaps another roof hole.")
            hole_polys.append(hpoly)
        for idx, ng in enumerate(self.no_go_rings_m):
            _validate_ring(ng, min_area=1e-4, label=f"no_go[{idx}]")
        face_ids: set[str] = set()
        face_polys: list[Polygon] = []
        for face in self.faces:
            if face.face_id in face_ids:
                raise ValueError(f"Duplicate face_id: {face.face_id}")
            face_ids.add(face.face_id)
            fpoly = Polygon(face.outer_ring_m)
            if any(fpoly.intersection(prev).area > max(1e-3, 1e-4 * fpoly.area) for prev in face_polys):
                raise ValueError(f"Roof face {face.face_id} overlaps another face.")
            face_polys.append(fpoly)
        obs_ids = [o.obstacle_id for o in self.obstacles]
        if len(obs_ids) != len(set(obs_ids)):
            raise ValueError("Duplicate obstacle_id detected.")
        return self


# ---------------------------------------------------------------------------
# 7. WeatherRef
# ---------------------------------------------------------------------------
class WeatherRef(ResearchModel):
    weather_id: str = Field(min_length=1, max_length=128)
    latitude: float = Field(ge=-89.0, le=89.0)
    longitude: float = Field(ge=-180.0, le=180.0)
    timezone_name: str = Field(min_length=1, max_length=64)
    utc_offset_hours: float = Field(ge=-12.0, le=14.0)
    source: str = Field(min_length=1, max_length=128)
    source_version: str = Field(min_length=1, max_length=64)
    radiation_db: str = Field(min_length=1, max_length=64)
    data_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    irradiance_units: Literal["W/m2"] = "W/m2"
    temperature_units: Literal["C"] = "C"
    wind_units: Literal["m/s"] = "m/s"
    missing_policy: Literal["reject", "explicit_mask"] = "reject"
    period_label: str = Field(min_length=1, max_length=64)
    rights_status: RightsStatus
    is_measured_field_data: bool = False


# ---------------------------------------------------------------------------
# 8. SceneSnapshot (immutable revisioned scene)
# ---------------------------------------------------------------------------
class ResearchPanelSpec(ResearchModel):
    spec_revision: str = Field(min_length=1, max_length=64)
    manufacturer: str = Field(default="Generic", max_length=64)
    model: str = Field(default="Synthetic-580W", max_length=64)
    width_m: float = Field(gt=0.0, le=10.0)
    height_m: float = Field(gt=0.0, le=10.0)
    power_w: float = Field(gt=0.0, le=2000.0)
    price_vnd: int = Field(ge=1)  # Strictly positive integer VND
    voc_v: float = Field(default=52.1, gt=0.0)
    vmp_v: float = Field(default=43.6, gt=0.0)
    imp_a: float = Field(default=13.3, gt=0.0)
    symmetric_180: bool = True


class DesignRules(ResearchModel):
    setback_m: float = Field(default=0.35, ge=0.0, le=10.0)
    layout_edge_reserve_m: float = Field(default=0.0, ge=0.0, le=5.0)
    panel_gap_m: float = Field(default=0.08, ge=0.0, le=5.0)
    obstacle_clearance_m: float = Field(default=0.25, ge=0.0, le=10.0)
    budget_vnd: int = Field(ge=0)
    target_energy_kwh_year: float | None = Field(default=None, gt=0.0, le=10_000_000.0)
    max_shading_loss_pct: float = Field(default=70.0, ge=0.0, le=100.0)
    layout_angle_deg: float | None = Field(default=None, ge=-180.0, le=180.0)
    fire_code: bool = False
    parapet: bool = False


class SolverConfig(ResearchModel):
    objective: Literal["max_energy", "min_cost", "epsilon_repair", "robust_max_min"] = "max_energy"
    solver_time_s: float = Field(default=3.0, gt=0.0, le=120.0)
    candidate_gen_budget_s: float = Field(default=10.0, gt=0.0, le=120.0)
    threads: int = Field(default=1, ge=1, le=8)
    seed: int = Field(default=20261206, ge=0)
    top_k_grids: int = Field(default=3, ge=1, le=12)
    max_candidates: int = Field(default=MAX_CANDIDATES_P0, ge=1, le=5000)
    max_edges: int = Field(default=MAX_CONFLICT_EDGES_P0, ge=1, le=1_000_000)
    energy_regret_delta: float = Field(default=0.03, ge=0.0, le=0.5)


class SceneSnapshot(ResearchModel):
    project_scope: str = Field(min_length=1, max_length=128)
    project_name: str = Field(default="Research Scene", max_length=128)
    revision: int = Field(ge=1)
    previous_revision: int | None = Field(default=None, ge=1)
    geometry: RoofGeometry
    panel_spec: ResearchPanelSpec
    rules: DesignRules
    weather_ref: WeatherRef
    annual_irradiance_kwh_m2: float = Field(default=1581.0, gt=0.0, le=4000.0)
    performance_ratio: float = Field(default=0.82, gt=0.0, le=1.0)
    solver_config: SolverConfig = Field(default_factory=SolverConfig)
    scenario_hash: str = Field(default="nominal")
    identity_hash: str = Field(default="")
    compute_hash: str = Field(default="")

    @model_validator(mode="after")
    def validate_revisions_and_hashes(self) -> "SceneSnapshot":
        if self.previous_revision is not None and self.previous_revision >= self.revision:
            raise ValueError(
                f"Revision must increase monotonically: revision={self.revision}, previous={self.previous_revision}."
            )
        id_hash = sha256_canonical({
            "project_scope": self.project_scope,
            "project_name": self.project_name,
            "revision": self.revision,
            "previous_revision": self.previous_revision,
        })
        comp_hash = sha256_canonical({
            "geometry": self.geometry.model_dump(mode="python"),
            "panel_spec": self.panel_spec.model_dump(mode="python"),
            "rules": self.rules.model_dump(mode="python"),
            "weather_ref_sha": self.weather_ref.data_sha256,
            "weather_lat": self.weather_ref.latitude,
            "weather_lon": self.weather_ref.longitude,
            "annual_irradiance_kwh_m2": self.annual_irradiance_kwh_m2,
            "performance_ratio": self.performance_ratio,
            "solver_config": self.solver_config.model_dump(mode="python"),
            "scenario_hash": self.scenario_hash,
        })
        if self.identity_hash and self.identity_hash != id_hash:
            raise ValueError("identity_hash mismatch.")
        if self.compute_hash and self.compute_hash != comp_hash:
            raise ValueError("compute_hash mismatch.")
        object.__setattr__(self, "identity_hash", id_hash)
        object.__setattr__(self, "compute_hash", comp_hash)
        return self

    def with_updates(self, **updates: Any) -> "SceneSnapshot":
        """Create a validated immutable copy with recomputed identity_hash and compute_hash."""
        data = self.model_dump(mode="python")
        for k, v in updates.items():
            data[k] = v.model_dump(mode="python") if isinstance(v, BaseModel) else v
        data["identity_hash"] = ""
        data["compute_hash"] = ""
        return SceneSnapshot.model_validate(data)


# ---------------------------------------------------------------------------
# 9. CandidatePanel & 10. CandidateUniverse
# ---------------------------------------------------------------------------
def canonical_candidate_id(
    spec_revision: str,
    face_id: str,
    center_x_m: float,
    center_y_m: float,
    rotation_deg: float,
    projected_w_m: float,
    projected_h_m: float,
    mount: str,
    symmetric_180: bool = True,
    disambiguator: str = "",
) -> str:
    """Stable SHA-256 candidate identity quantized to 1 mm and canonical angle."""
    cx_mm = int(round(center_x_m * 1000.0))
    cy_mm = int(round(center_y_m * 1000.0))
    pw_mm = int(round(projected_w_m * 1000.0))
    ph_mm = int(round(projected_h_m * 1000.0))
    rot_mod = rotation_deg % (180.0 if symmetric_180 else 360.0)
    if abs(rot_mod - (180.0 if symmetric_180 else 360.0)) < 1e-4:
        rot_mod = 0.0
    rot_centideg = int(round(rot_mod * 100.0))
    payload = {
        "spec": spec_revision,
        "face": face_id,
        "cx_mm": cx_mm,
        "cy_mm": cy_mm,
        "pw_mm": pw_mm,
        "ph_mm": ph_mm,
        "rot_cdeg": rot_centideg,
        "mount": mount,
        "d": disambiguator,
    }
    return "cand_" + sha256_canonical(payload)[:16]


class CandidatePanel(ResearchModel):
    candidate_id: str = Field(min_length=1, max_length=64)
    face_id: str = Field(min_length=1, max_length=64)
    spec_revision: str = Field(min_length=1, max_length=64)
    polygon_m: list[tuple[float, float]] = Field(min_length=4, max_length=16)
    center_xy_m: tuple[float, float]
    origin_xy_m: tuple[float, float]
    rotation_deg: float = Field(ge=-180.0, le=360.0)
    physical_dims_m: tuple[float, float]
    projected_dims_m: tuple[float, float]
    mount: Literal["flush", "tilted_rack", "tracker"] = "flush"
    cost_vnd: int = Field(ge=1)
    annual_energy_kwh: float = Field(ge=0.0)
    energy_centi_kwh: int = Field(ge=0)
    shading_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    source_grid_tags: list[str] = Field(default_factory=list)
    eligible: bool = True
    eligibility_reasons: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_candidate(self) -> "CandidatePanel":
        _validate_ring(self.polygon_m, min_area=1e-4, label=f"candidate[{self.candidate_id}]")
        if self.physical_dims_m[0] <= 0 or self.physical_dims_m[1] <= 0:
            raise ValueError("physical_dims_m must be strictly positive.")
        if self.projected_dims_m[0] <= 0 or self.projected_dims_m[1] <= 0:
            raise ValueError("projected_dims_m must be strictly positive.")
        return self


class CandidateUniverse(ResearchModel):
    scene_compute_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    candidates: list[CandidatePanel] = Field(default_factory=list)
    conflict_edges: list[tuple[int, int]] = Field(default_factory=list)  # sorted undirected (u < v)
    universe_sha: str = Field(default="")
    truncated: bool = False
    truncation_reason: str | None = None
    partial_universe: bool = False
    search_budget_reached: bool = False
    raw_candidate_count_before_cap: int = Field(default=0, ge=0)
    generator_config: dict[str, Any] = Field(default_factory=dict)
    generation_timings_ms: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_universe(self) -> "CandidateUniverse":
        ids = [c.candidate_id for c in self.candidates]
        if len(ids) != len(set(ids)):
            raise ValueError("CandidateUniverse contains duplicate candidate_ids.")
        if ids != sorted(ids):
            raise ValueError("CandidateUniverse.candidates must be sorted deterministically by candidate_id.")
        n = len(self.candidates)
        prev_edge: tuple[int, int] | None = None
        for u, v in self.conflict_edges:
            if not (0 <= u < v < n):
                raise ValueError(f"Invalid conflict edge {(u, v)} for n={n}; requires 0 <= u < v < n.")
            if prev_edge is not None and (u, v) <= prev_edge:
                raise ValueError("conflict_edges must be strictly sorted and unique.")
            prev_edge = (u, v)
        expected_sha = sha256_canonical({
            "scene_compute_hash": self.scene_compute_hash,
            "candidates": [c.model_dump(mode="python") for c in self.candidates],
            "conflict_edges": [list(e) for e in self.conflict_edges],
        })
        if self.universe_sha and self.universe_sha != expected_sha:
            raise ValueError("universe_sha mismatch.")
        object.__setattr__(self, "universe_sha", expected_sha)
        return self


# ---------------------------------------------------------------------------
# 11. SolveResult
# ---------------------------------------------------------------------------
class SolveResult(ResearchModel):
    arm_id: str = Field(min_length=1, max_length=64)
    raw_status: RawSolverStatus
    scope: SolverScope
    chosen_ids: list[str] = Field(default_factory=list)
    panel_count: int = Field(default=0, ge=0)
    energy_centi_kwh: int = Field(default=0, ge=0)
    annual_energy_kwh: float = Field(default=0.0, ge=0.0)
    panel_only_cost_vnd: int = Field(default=0, ge=0)
    objective_components: dict[str, float | int | None] = Field(default_factory=dict)
    bound_kind: Literal["NONE", "SOLVER_UPPER_BOUND", "SOLVER_LOWER_BOUND", "EXACT_ORACLE", "EXACT_SORT"] = "NONE"
    bound_value: float | int | None = None
    absolute_gap: float | int | None = None
    relative_gap: float | None = None
    solver_backend: str = Field(min_length=1, max_length=64)
    attempts: int = Field(default=1, ge=1)
    elapsed_wall_ms: float = Field(ge=0.0)
    timed_out: bool = False
    seed: int = Field(default=20261206, ge=0)
    workers: int = Field(default=1, ge=1)
    universe_sha: str = Field(pattern=r"^[0-9a-f]{64}$")
    scenario_sha: str = Field(default="nominal")
    notes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_consistency(self) -> "SolveResult":
        if len(self.chosen_ids) != len(set(self.chosen_ids)):
            raise ValueError("SolveResult.chosen_ids must not contain duplicates.")
        if self.panel_count != len(self.chosen_ids):
            raise ValueError("panel_count must equal len(chosen_ids).")
        if self.raw_status in ("GREEDY_HEURISTIC", "GREEDY_FALLBACK", "LOCAL_SWAP_HEURISTIC"):
            if self.bound_kind == "EXACT_ORACLE" or (self.relative_gap == 0.0 and self.bound_kind == "NONE"):
                raise ValueError("Heuristic/fallback solver must not claim gap=0 without an independent exact bound.")
        return self


# ---------------------------------------------------------------------------
# 12. VerificationReport
# ---------------------------------------------------------------------------
class CheckItem(ResearchModel):
    check_id: str = Field(min_length=1, max_length=64)
    status: CheckStatus
    detail: str
    affected_ids: list[str] = Field(default_factory=list)
    witness: dict[str, Any] | None = None


class VerificationReport(ResearchModel):
    verifier_lane: Literal["production_recheck", "independent_verifier", "reference_oracle"]
    scene_compute_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    universe_sha: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    revision: int = Field(ge=1)
    solver_scope: SolverScope
    valid_in_scope: bool
    hard_failure_count: int = Field(ge=0)
    checks: list[CheckItem] = Field(min_length=1)
    recomputed_panel_count: int = Field(ge=0)
    recomputed_energy_centi_kwh: int = Field(ge=0)
    recomputed_annual_energy_kwh: float = Field(ge=0.0)
    recomputed_cost_vnd: int = Field(ge=0)
    numeric_tolerances: dict[str, float] = Field(default_factory=dict)
    publication_state: PublicationState = PUBLICATION_STATE_DEFAULT

    @model_validator(mode="after")
    def verify_valid_flag(self) -> "VerificationReport":
        hard_fails = sum(1 for c in self.checks if c.status == "FAIL")
        if self.hard_failure_count != hard_fails:
            raise ValueError("hard_failure_count must equal number of FAIL checks.")
        if self.valid_in_scope and hard_fails > 0:
            raise ValueError("valid_in_scope cannot be True when any check has status FAIL.")
        return self


# ---------------------------------------------------------------------------
# 13. ArtifactNode & EditEvent
# ---------------------------------------------------------------------------
class ArtifactNode(ResearchModel):
    node_id: str = Field(min_length=1, max_length=64)
    node_version: str = Field(min_length=1, max_length=32)
    impl_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    parent_hashes: dict[str, str] = Field(default_factory=dict)
    input_projection_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    cache_key: str = Field(pattern=r"^[0-9a-f]{64}$")
    scope: str = Field(min_length=1, max_length=128)
    payload_bytes: int = Field(ge=0)
    data_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    cache_status: Literal["HIT_MEM", "HIT_DISK", "MISS_COMPUTED", "BYPASSED_CAPACITY", "INVALIDATED_MISMATCH"]
    hash_ms: float = Field(default=0.0, ge=0.0)
    lookup_ms: float = Field(default=0.0, ge=0.0)
    build_ms: float = Field(default=0.0, ge=0.0)
    evictions: int = Field(default=0, ge=0)


class EditEvent(ResearchModel):
    edit_id: str = Field(min_length=1, max_length=128)
    base_revision: int = Field(ge=1)
    base_compute_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    field_path: str = Field(min_length=1, max_length=128)
    old_value_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    new_value: Any
    actor: str = Field(default="research_benchmark", max_length=64)
    reason: str = Field(default="", max_length=256)


# ---------------------------------------------------------------------------
# 14. RunManifest
# ---------------------------------------------------------------------------
class RunManifest(ResearchModel):
    run_id: str = Field(min_length=1, max_length=128)
    experiment: str = Field(min_length=2, max_length=32)
    split: str = Field(min_length=1, max_length=32)
    started_at_utc: datetime
    ended_at_utc: datetime | None = None
    code_sha: str = Field(min_length=7, max_length=64)
    env_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    config_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    dataset_sha: str = Field(pattern=r"^[0-9a-f]{64}$")
    arms: list[str] = Field(min_length=1)
    seeds: list[int] = Field(min_length=1)
    mode: str = Field(default="offline_cpu")
    actual_backend: str = Field(min_length=1, max_length=128)
    evidence_kind: EvidenceKind
    rights_status: RightsStatus
    status: RunStatus
    n_requested: int = Field(ge=0)
    n_excluded_predeclared: int = Field(default=0, ge=0)
    n_eligible: int = Field(ge=0)
    n_completed: int = Field(default=0, ge=0)
    n_failed: int = Field(default=0, ge=0)
    n_scored: int = Field(default=0, ge=0)
    status_counts: dict[str, int] = Field(default_factory=dict)
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)
    resource_measurements: dict[str, Any] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    output_hashes: dict[str, str] = Field(default_factory=dict)
    publication_state: PublicationState = PUBLICATION_STATE_DEFAULT

    @model_validator(mode="after")
    def validate_counts_and_timestamps(self) -> "RunManifest":
        if self.started_at_utc.tzinfo is None:
            raise ValueError("started_at_utc must be timezone-aware.")
        if self.ended_at_utc is not None:
            if self.ended_at_utc.tzinfo is None:
                raise ValueError("ended_at_utc must be timezone-aware.")
            if self.ended_at_utc < self.started_at_utc:
                raise ValueError("ended_at_utc cannot precede started_at_utc.")
        if self.n_eligible + self.n_excluded_predeclared != self.n_requested:
            raise ValueError("n_eligible + n_excluded_predeclared must equal n_requested.")
        return self
