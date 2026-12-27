"""Preliminary member checks. Loads in kPa, line loads in N/mm, sections in mm."""
from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas import DesignResult, PanelSpec, ProjectConfig
from app.services import site
from app.services.geometry import roof_polygon
from app.site_evidence import SiteSurvey


class Inputs(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    @field_validator("*", mode="wrap")
    @classmethod
    def readable(cls, value, handler, info):
        if info.field_name in ("config", "panel", "design", "survey", "measured"):
            return handler(value)
        try:
            return handler(value)
        except ValueError:
            raise ValueError("Số đo hoặc lựa chọn không hợp lệ. Kiểm tra đơn vị và giới hạn nhập.") from None


class Measured(Inputs):
    roof_type: Literal["metal_purlin", "metal_wood", "tile_steel", "tile_wood", "slab", "unknown"] | None = None
    purlin_shape: Literal["C", "Z", "box", "wood"] | None = None
    purlin_height_mm: float | None = Field(None, ge=25, le=500, strict=True)
    purlin_width_mm: float | None = Field(None, ge=15, le=300, strict=True)
    purlin_lip_mm: float | None = Field(None, ge=0, le=80, strict=True)
    purlin_thickness_mm: float | None = Field(None, ge=.5, le=10, strict=True)
    purlin_spacing_m: float | None = Field(None, ge=.1, le=4, strict=True)
    purlin_span_m: float | None = Field(None, ge=.3, le=15, strict=True)
    purlin_continuous: bool | None = Field(None, strict=True)
    sag_rods: bool | None = Field(None, strict=True)
    slab_thickness_mm: float | None = Field(None, ge=40, le=600, strict=True)
    slab_short_span_m: float | None = Field(None, ge=.5, le=20, strict=True)
    slab_long_span_m: float | None = Field(None, ge=.5, le=40, strict=True)
    slab_year: int | None = Field(None, ge=1900, le=2026, strict=True)
    steel_grade_mpa: float | None = Field(None, ge=150, le=550, strict=True)
    wood_group: Literal["I", "II", "III", "IV", "V", "VI", "VII", "VIII"] | None = None
    corrosion: Literal["none", "surface", "deep"] | None = None
    existing_load: Literal["none", "ceiling", "tank", "other"] | None = None
    sag_mm: float | None = Field(None, ge=0, le=500, strict=True)
    cracked_weld: bool | None = Field(None, strict=True)
    leak: bool | None = Field(None, strict=True)

    @model_validator(mode="after")
    def geometry(self):
        h, b, t, lip = self.purlin_height_mm, self.purlin_width_mm, self.purlin_thickness_mm, self.purlin_lip_mm
        if (h and lip and 2*lip >= h) or (t and b and 2*t >= b):
            raise ValueError("Mép gập phải ngắn hơn nửa chiều cao. Kiểm tra bề dày và bề rộng.")
        if self.slab_short_span_m and self.slab_long_span_m and self.slab_short_span_m > self.slab_long_span_m:
            raise ValueError("Nhịp ngắn không được lớn hơn nhịp dài.")
        if self.roof_type not in (None, "unknown", "slab") and self.purlin_shape:
            if self.roof_type.endswith("wood") != (self.purlin_shape == "wood"):
                raise ValueError("Vật liệu xà gồ không khớp loại mái.")
        return self


class StrengthRequest(Inputs):
    config: ProjectConfig
    panel: PanelSpec
    design: DesignResult | None = None
    survey: SiteSurvey | None = None
    panel_mass_kg: float | None = Field(None, ge=1, le=100, strict=True)
    measured: Measured = Field(default_factory=Measured)

    @model_validator(mode="after")
    def dimensions(self):
        if min(self.panel.width_m, self.panel.height_m, self.config.roof_width_m, self.config.roof_height_m) < .1:
            raise ValueError("Kiểm tra kích thước mái và tấm pin theo mét.")
        if self.design and len({p.id for p in self.design.panels}) != len(self.design.panels):
            raise ValueError("Mỗi tấm pin cần một mã riêng.")
        return self


class Check(BaseModel):
    value: float
    limit: float
    ratio: float
    now_ratio: float
    added: float
    text: str


class Utilisation(BaseModel):
    bending_down: Check | None = None
    deflection_down: Check | None = None
    bending_up: Check | None = None
    feet_pullout: Check | None = None


class Measure(BaseModel):
    field: str
    label: str
    how: str
    why: str
    swing: float


class Change(BaseModel):
    text: str
    ratio: float


class PanelRisk(BaseModel):
    id: str
    ratio: float
    reason: Literal["edge_wind", "span", "feet", "load_reference"]


class RoofStrength(BaseModel):
    verdict: Literal["enough", "near_limit", "needs_measure", "too_weak", "unknown"]
    headline: str
    utilisation: Utilisation
    ratio_low: float | None = None
    ratio_high: float | None = None
    max_extra_load_kg_m2: float | None = None
    max_panels: int | None = None
    max_purlin_span_m: float | None = None
    panel_count: int
    loads: dict[str, float]
    suggestions: list[Change] = []
    per_panel: list[PanelRisk] = []
    measure_next: list[Measure] = []
    warning_signs: list[str]
    assumptions: list[str]
    sources: list[str]


def section(shape, h, b, lip=0, t=0):
    # Non-overlapping rectangles, outside dimensions, sharp corners.
    if shape == "wood":
        parts = [(0, 0, b, h)]
    elif shape == "box":
        parts = [(0, 0, b, h), (0, 0, -(b-2*t), h-2*t)]
    else:
        parts = [(0, 0, t, h)]
        for side in (-1, 1):
            direction = side if shape == "Z" else 1
            parts.append((direction*b/2, side*(h-t)/2, b-t, t))
            if lip > t:
                parts.append((direction*(b-t), side*(h-lip-t)/2, t, lip-t))
    area = sum(w*d for x, y, w, d in parts)
    cx = sum(x*w*d for x, y, w, d in parts)/area
    ix = sum(w*d*(d*d/12+y*y) for x, y, w, d in parts)
    iy = sum(w*d*(w*w/12+(x-cx)**2) for x, y, w, d in parts)
    ixy = sum(w*d*(x-cx)*y for x, y, w, d in parts)
    xmax = b/2 if shape in ("box", "wood") else b-t/2-cx
    return area, ix, iy, ixy, ix/(h/2), iy/xmax


def moment(q, span_m):
    return q*(span_m*1000)**2/8


def deflection(q, span_m, e, inertia):
    return 5*q*(span_m*1000)**4/(384*e*inertia)


# Typical residential/light-roof values, not survey statistics or extreme bounds.
RANGES = {
    "purlin_span_m": (3.0, 4.5, "Nhịp xà gồ", "Đo từ tim vì kèo này đến tim vì kèo kế tiếp.", "Độ võng tăng theo lũy thừa bốn của nhịp."),
    "purlin_spacing_m": (0.8, 1.2, "Bước xà gồ", "Đo khoảng cách tim hai xà gồ dọc dốc mái.", "Bước rộng làm mỗi thanh gánh nhiều tải."),
    "purlin_height_mm": (80, 120, "Chiều cao xà gồ", "Đo từ mặt ngoài cánh trên xuống cánh dưới.", "Chiều cao chi phối độ cứng."),
    "purlin_width_mm": (40, 60, "Bề rộng xà gồ", "Đo ngang mặt cánh từ mép ngoài đến mép ngoài.", "Cánh rộng giúp chịu uốn ngang."),
    "purlin_thickness_mm": (1.4, 2.0, "Bề dày thép", "Dùng thước cặp đo mép thép nguyên ở đầu thanh.", "Thép mỏng dễ mất ổn định."),
    "purlin_lip_mm": (12, 20, "Mép gập", "Đo từ lưng cánh đến đầu mép gập, nhập 0 nếu phẳng.", "Mép gập tăng độ cứng cánh."),
    "purlin_shape": ("C", "box", "Dạng xà gồ", "Chụp đầu thanh để nhận ra C, Z hoặc hộp.", "Dạng thanh làm đổi trục uốn."),
    "sag_rods": (False, True, "Ty giằng", "Chụp ty nối và hai đầu neo giữa nhịp.", "Giằng hạn chế uốn ngang."),
    "corrosion": ("none", "surface", "Rỉ thép", "Chụp cận chỗ rỉ nặng nhất cạnh thước.", "Rỉ làm mỏng thành thép."),
    "existing_load": ("none", "ceiling", "Tải treo", "Chụp trần, bồn và vật treo bên dưới mái.", "Tải sẵn có làm giảm phần còn lại."),
    "wood_group": ("III", "VI", "Nhóm gỗ", "Chụp chứng từ ghi nhóm gỗ để kỹ sư đối chiếu.", "Nhóm gỗ ảnh hưởng sức uốn và độ cứng."),
}
HARMFUL = {"purlin_span_m", "purlin_spacing_m", "corrosion", "existing_load", "wood_group"}
NUMERIC_FIELDS = {
    "purlin_span_m", "purlin_spacing_m", "purlin_height_mm",
    "purlin_width_mm", "purlin_thickness_mm", "purlin_lip_mm",
}
MAX_DISPLAY_RATIO = 3.0


def push_coefficient(degrees):
    if degrees <= 5:
        return 0.
    if degrees <= 15:
        return .2*(degrees-5)/10
    return min(.7, .2+.5*(degrees-15)/15)


def member_suction(wind, mode, length, spacing, edge_width):
    center, edge = site.C_NET[mode]
    local_share = 1 - min(1, max(0, math.log10(length*spacing)))
    return wind*(center + (edge-center)*local_share*min(1, edge_width/length))


def screen_strength(req: StrengthRequest) -> RoofStrength:
    m, cfg, p = req.measured, req.config, req.panel
    s = req.survey or SiteSurvey()
    kind = m.roof_type or "unknown"
    wood = kind.endswith("wood") or (kind == "unknown" and m.purlin_shape == "wood")
    material = {"slab": "concrete", "unknown": "unknown"}.get(kind, kind.split("_")[0])
    survey = req.survey
    if survey and kind != "unknown":
        survey = s.model_copy(update={
            "roof_material": material if s.roof_material == "unknown" else s.roof_material,
            "purlin": ("wood" if wood else "steel") if s.purlin == "unknown" else s.purlin,
        })
    plan = site.mounting_plan(cfg, p, survey)
    panels = sorted(req.design.panels, key=lambda a: a.id) if req.design else []
    n = len(panels)
    edges = site.edge_panel_ids(cfg, req.design, plan.edge_zone_m) if n else set()
    edge = bool(edges) or not n
    area = p.width_m*p.height_m
    roof_area = roof_polygon(cfg).area
    mode = "rack" if site._rack(cfg) else "flush"
    rack = site.RACK_MASS[mode]
    mass = (req.panel_mass_kg or 11*area)/area + rack
    wind = plan.w0_kpa*plan.k_z*site.GAMMA_WIND
    degrees = max([cfg.roof_tilt_deg, *(f.tilt_deg for f in cfg.roof_faces if f.installable)])
    tilt = math.radians(degrees)
    push = push_coefficient(degrees)*wind
    trib = max(p.width_m, p.height_m)/2

    def suction(at_edge):
        return plan.q_edge_kpa if at_edge else plan.q_center_kpa

    def pull(at_edge):
        step = plan.foot_spacing_edge_m if at_edge else plan.foot_spacing_center_m
        return suction(at_edge)*trib*step

    zones = {a.id in edges for a in panels} or {True}
    foot = max(map(pull, zones))
    cap = plan.foot_capacity_kn
    util = Utilisation(feet_pullout=Check(value=foot, limit=cap, ratio=foot/cap, now_ratio=0, added=foot/cap, text="Lực nhổ mỗi chân (kN)."))
    notes = [
        "Chỉ sàng lọc sơ bộ, chưa kiểm vì kèo, liên kết và móng. Kỹ sư kết cấu phải kiểm tra và ký trước khi lắp.",
        f"Tấm {site.vn(mass-rack)} kg/m²{' (ước tính)' if req.panel_mass_kg is None else ''}, ray và chân {site.vn(rack)} kg/m². Chưa tính đối trọng.",
        f"Gió vùng {plan.wind_zone}{' (giả định)' if plan.zone_assumed else ''}, k(z) = {site.vn(plan.k_z,3)}. Dải mép {site.vn(plan.edge_zone_m)} m.",
        f"Bước chân giữa/mép {site.vn(plan.foot_spacing_center_m)}/{site.vn(plan.foot_spacing_edge_m)} m. Sức nhổ {site.vn(cap)} kN{' (giả định)' if s.foot_capacity_kn is None else ''}.",
    ]
    if not n:
        notes.append("Chưa có tấm trong bố trí. Thử một vùng phủ kín ở mép mái.")
    signs = []
    if m.cracked_weld or s.roof_defects:
        signs.append("Dừng để kiểm tra mối hàn nứt, võng, rỉ và dột." if s.roof_defects else "Dừng vì mối hàn nứt.")
    if m.leak:
        signs.append("Dừng để xử lý mái dột.")
    if m.corrosion == "deep":
        signs.append("Dừng vì rỉ sâu. Đo lại phần thép còn tốt.")
    if m.existing_load in ("tank", "other"):
        signs.append("Dừng để kiểm tải tập trung của bồn hoặc vật khác.")
    if (s.roof_material not in ("unknown", material) and kind != "unknown") or s.roof_material == "combustible":
        signs.append("Dừng để xác minh vật liệu mái trong khảo sát.")
    if kind not in ("unknown", "slab") and s.purlin not in ("unknown", "wood" if wood else "steel"):
        signs.append("Dừng để xác minh vật liệu xà gồ.")
    span = m.slab_short_span_m if kind == "slab" else m.purlin_span_m
    if span and (m.sag_mm or 0) > span*1000/150:
        signs.append("Dừng vì độ võng đo được vượt L/150.")
    if not roof_area or n*area > roof_area*1.001:
        signs.append("Kiểm tra lại diện tích mái và số tấm đã chọn.")
    if max([cfg.roof_elevation_m, *(f.elevation_m for f in cfg.roof_faces)]) > 60:
        signs.append("Mái cao hơn phạm vi bảng gió 60 m. Cần tính gió riêng.")
    has_damage = bool(
        m.cracked_weld or s.roof_defects or m.leak or m.corrosion == "deep"
        or (span and (m.sag_mm or 0) > span*1000/150)
    )
    stop_headline = (
        "Dừng lắp: mái có dấu hiệu hư hỏng, cần kiểm tra tại chỗ."
        if has_damage else
        "Dừng lắp: mái có điều kiện bất thường, cần kiểm tra tại chỗ."
    )
    loads = dict(pv_kg_m2=mass, array_kg=n*area*mass, wind_up_kpa=suction(edge), wind_down_kpa=push)
    sources = ["SolarOpt site.py — vùng gió, k(z), mép mái, chân đỡ, ray và hoạt tải tham khảo.",
               "TCVN 2737:2023 — định hướng xét tải trọng. Các tổ hợp dưới đây là lựa chọn sàng lọc."]
    result = RoofStrength(
        verdict="unknown",
        headline=stop_headline if signs else "Mái chưa rõ loại để kết luận. Chọn loại mái trước.",
        panel_count=n, utilisation=util, loads=loads, warning_signs=signs, assumptions=notes, sources=sources,
    )
    if kind == "slab":
        reference = site.ROOF_LIVE["concrete"]*.01
        share = mass*.00981/reference
        result.loads.update(reference_kpa=reference, reference_ratio=share)
        if not signs:
            result.headline = (
                "Tải pin vượt mốc tham khảo cho sàn bê tông, cần bản vẽ hoặc siêu âm cốt thép."
                if share > 1 else
                "Sàn bê tông chưa rõ cốt thép, cần bản vẽ hoặc siêu âm cốt thép trước khi lắp."
            )
        result.assumptions.extend([
            f"So với hoạt tải mái {site.vn(reference,2)} kPa. Đây không phải phần tải còn dư.",
            "Bề dày, nhịp và năm xây chưa cho biết cốt thép. Neo nhẹ hơn đối trọng nhưng phải dò thép, kiểm nhổ và chống thấm.",
        ])
        result.per_panel = [PanelRisk(id=a.id, ratio=max(share, pull(a.id in edges)/cap),
                                      reason="load_reference" if share >= pull(a.id in edges)/cap else "feet") for a in panels]
        return result

    if kind == "unknown":
        notes.append("Chưa rõ mái. Dải dưới đây chỉ minh họa mái tôn trên xà gồ " + ("gỗ." if wood else "thép."))
    cover = .55 if material == "tile" else .06
    live = site.ROOF_LIVE["metal"]*.01
    grade = m.steel_grade_mpa or 235
    ranges = dict(RANGES)
    if not tilt and (wood or material == "tile"):
        ranges.pop("sag_rods")
    if wood:
        for key in ("purlin_shape", "purlin_thickness_mm", "purlin_lip_mm", "corrosion"):
            ranges.pop(key)
    else:
        ranges.pop("wood_group")
        if m.purlin_shape == "box":
            ranges.pop("purlin_lip_mm")
    missing = {k: v for k, v in ranges.items() if getattr(m, k) is None}
    mid = m.model_dump()
    for key, (lo, hi, *_) in missing.items():
        mid[key] = (lo+hi)/2 if type(lo) in (int, float) else ("IV" if key == "wood_group" else lo)
    if wood:
        mid["purlin_shape"] = "wood"
    if "purlin_height_mm" in missing:
        mid["purlin_height_mm"] = max(mid["purlin_height_mm"], 2*(m.purlin_lip_mm or 0)+1)

    def covered(d):
        bay = min(roof_area, d["purlin_span_m"]*d["purlin_spacing_m"])
        return min(1, n*area/bay) if n and bay else 1

    coverage = covered(mid)

    def calc(d, pv=None, at_edge=edge, feet=foot, before=False):
        if pv is None:
            pv = mass*covered(d)
        length, spacing = d["purlin_span_m"], d["purlin_spacing_m"]
        shape, h, b = d["purlin_shape"], d["purlin_height_mm"], d["purlin_width_mm"]
        t = (d["purlin_thickness_mm"] or 0)*{"none": 1, "surface": .9, "deep": .65, None: 1}[d["corrosion"]]
        lip = min(d["purlin_lip_mm"] or 0, h/2)
        a, ix, iy, ixy, wx, wy = section(shape, h, b, lip, t)
        if wood:
            group = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII").index(d["wood_group"])
            e, strength = 11000-700*group, 12-group
        else:
            e, strength = 200000, grade
        # Invert the inertia tensor for unsymmetric Z. Envelope both orientations.
        det = ix*iy-ixy**2
        normal = math.cos(tilt)
        lateral = math.sin(tilt)*(.5 if d["sag_rods"] else 1)
        dead = cover + (.15 if d["existing_load"] == "ceiling" else 0) + a*1e-6*(700 if wood else 7850)*.00981/spacing
        g = dead + pv*.00981
        width = plan.edge_zone_m if at_edge else 0
        pressure = member_suction(wind, "flush" if before else mode, length, spacing, width)
        up = max(0, pressure-.9*dead*normal)
        local = 1 if wood else min(.75, 50*t/h, 25*t/b)
        limit = strength*local
        restrained = material == "metal" and d["sag_rods"]
        uplift_limit = limit*(1 if wood else .8 if restrained else .65)

        def components(qx, qy):
            return ((iy*qx+abs(ixy)*qy)/det, (ix*qy+abs(ixy)*qx)/det)

        def stress(qx, qy):
            x, y = components(qx*spacing, qy*spacing)
            return moment(x*ix/wx + y*iy/wy, length)

        def sag_mm(gravity, pressure):
            x, y = components((gravity*normal+pressure)*spacing, gravity*lateral*spacing)
            return deflection(math.hypot(x, y), length, e, 1)

        down = 1.1*g + 1.3*live
        bend = max(stress(down*normal, down*lateral),
                   stress(1.1*g*normal+push, 1.1*g*lateral))
        # Do not credit PV as ballast. Check the same roof gravity on both axes.
        lift = stress(up, .9*dead*lateral)
        sag = max(sag_mm(g+live, 0), sag_mm(g, push/site.GAMMA_WIND))
        sag_limit = length*1000/150
        ratios = (bend/limit, sag/sag_limit, lift/uplift_limit, feet/cap)
        return ratios, (bend, sag, lift), (limit, sag_limit, uplift_limit), dead, pressure

    def score(d, **options):
        return max(calc(d, **options)[0])

    ratios, values, limits, dead, pressure = calc(mid)
    baseline = calc(mid, pv=0, feet=0, before=True)
    now = baseline[0]
    peak = max(ratios)
    for i, (key, label) in enumerate([("bending_down", "Uốn xuống (MPa)."), ("deflection_down", "Võng xuống (mm)."),
                                       ("bending_up", "Uốn khi gió hút (MPa).")]):
        setattr(util, key, Check(value=values[i], limit=limits[i], ratio=ratios[i], now_ratio=now[i], added=ratios[i]-now[i], text=label))
    design_dead = 1.1*(dead+mass*coverage*.00981)
    loads.update(dead_kpa=dead, maintenance_kpa=live, coverage=coverage,
                 purlin_up_kpa=pressure, purlin_now_up_kpa=baseline[-1],
                 down_full_kpa=design_dead+max(1.3*live, push),
                 down_reduced_kpa=design_dead+max(1.3*live*(1-.5*coverage), push))
    notes.extend([
        f"Tải lớp mái {site.vn(cover,2)} kPa cộng tự trọng thanh. Trần treo cộng 0,15 kPa nếu có.",
        f"Xét riêng 1,1G + 1,3Q và 1,1G + gió đẩy vuông góc mái ({site.vn(push_coefficient(degrees),3)} × 1,2W₀k). Võng xét G + Q và G + gió tiêu chuẩn.",
        "Q dưới pin thử 0,30 và 0,15 kPa, lấy trường hợp bất lợi. Áp lực đẩy giữ hệ số 0,7 từ 30° trở lên.",
        "Chân dùng hút cục bộ. Xà gồ nội suy theo log10(nhịp × bước) từ 1 đến 10 m² về hệ số giữa mái. Giả định nhịp biên cắt một dải mép ở một đầu.",
        "Mái cũ dùng hệ số pin sát mái. Giá nghiêng dùng hệ số riêng trên cả ô. Khi hút chỉ tính 0,9 lần tự trọng cũ trên hai trục, bỏ qua trọng lượng pin.",
        "Võng dùng tải không nhân hệ số. L/150 là ngưỡng sàng lọc do dự án chọn. Độ võng đo tại chỗ kiểm riêng.",
        "Dầm chịu tải đều, M = qL²/8 kể cả nhiều nhịp. Không giảm nhờ liên tục. Ty giằng giả định giảm nửa thành phần ngang.",
        "Thép 7.850 kg/m³. Tính uốn theo hai trục, lấy chiều bất lợi cho chữ Z." if not wood else "Tính uốn theo hai trục thanh gỗ.",
        "Dồn diện tích pin vào một ô nhịp × bước, tối đa phủ kín, lấy dốc lớn nhất. Chưa có vị trí gối và tải điểm.",
    ])
    if wood:
        notes.append("Gỗ đặc 700 kg/m³. Nhóm I đến VIII giả định sức uốn 12 đến 5 MPa, giảm 1 mỗi nhóm. E từ 11.000 giảm 700 MPa mỗi nhóm. Chưa kiểm mục, ẩm.")
    else:
        notes.extend([f"Thép {grade:g} MPa{' (giả định)' if m.steel_grade_mpa is None else ''}, E = 200.000 MPa. Góc vuông, bỏ bán kính uốn. Rỉ mặt trừ 10%, rỉ sâu trừ 35% bề dày.",
                      "Ổn định cục bộ giả định lấy nhỏ nhất của 0,75, 50t/h và 25t/b. Chưa kiểm xoắn.",
                      ("Giả định tôn bắt vít giữ cánh trên, uốn xuống không giảm thêm. Khi hút cánh dưới chịu nén, giả định nhân 0,65 hoặc 0,8 nếu có ty giằng."
                       if material == "metal" else "Khi hút giả định nhân thêm 0,65 cho ổn định tổng thể.")])
    sources.append("Sức bền vật liệu — cộng hình chữ nhật theo định lý trục song song, uốn xiên và võng dầm đơn 5qL⁴/(384EI).")
    def range_of(keys, base):
        if not keys:
            val = score(base)
            return val, val
        vals = [score(base)]
        for weak in (False, True):
            case = base.copy()
            for key in keys:
                lo, hi = ranges[key][:2]
                harmful = key in HARMFUL
                case[key] = hi if weak == harmful else lo
            vals.append(score(case))
            if "existing_load" in keys:
                alt = "none" if case["existing_load"] == "ceiling" else "ceiling"
                vals.append(score(case | {"existing_load": alt}))
        return min(vals), max(vals)

    raw_low, raw_high = range_of(list(missing), mid)
    fixed_results = []
    for key, (lo, hi, label, how, why) in missing.items():
        if type(lo) in (int, float):
            choices = [lo, (lo+hi)/2, hi]
        elif key == "wood_group":
            choices = [lo, "IV", hi]
        else:
            choices = [lo, hi]
        rem = [k for k in missing if k != key]
        widths = []
        for v in choices:
            lo_v, hi_v = range_of(rem, mid | {key: v})
            raw_low = min(raw_low, lo_v)
            raw_high = max(raw_high, hi_v)
            widths.append(hi_v-lo_v)
        fixed_results.append((key, label, how, why, widths))

    full_width = raw_high-raw_low
    for key, label, how, why, widths in fixed_results:
        avg_width = sum(widths)/len(widths)
        narrowing = max(0., full_width-avg_width)
        result.measure_next.append(Measure(field=key, label=label, how=how, why=why,
                                           swing=round(100*narrowing, 2)))
    result.measure_next.sort(key=lambda item: (-item.swing, item.field))

    wide_range = bool(missing) and (
        raw_high > MAX_DISPLAY_RATIO
        or (raw_low > 0 and raw_high/raw_low > 4.)
        or (raw_low == 0 and raw_high > 0)
    )
    if missing:
        notes.append("Các thông số chưa đo được quét bằng khoảng giá trị thường gặp (giả định cho mái dân dụng, không quét cực biên). Mức thu hẹp khoảng tính theo điểm phần trăm khi thử cố định từng thông số.")
        for key, (lo, hi, label, *_) in missing.items():
            if type(lo) in (int, float):
                notes.append(f"{label} giả định từ {site.vn(lo)} đến {site.vn(hi)} {'mm' if key.endswith('_mm') else 'm'}.")
        discrete_notes = []
        if "purlin_shape" in missing:
            discrete_notes.append("dạng xà gồ giả định chữ C hoặc hộp thường gặp")
        if "sag_rods" in missing:
            discrete_notes.append("ty giằng giả định có hoặc không")
        if "corrosion" in missing:
            discrete_notes.append("rỉ thép giả định từ không rỉ đến rỉ mặt nhẹ, chưa tính rỉ sâu")
        if "existing_load" in missing:
            discrete_notes.append("tải treo giả định không có hoặc trần nhẹ")
        if "wood_group" in missing:
            discrete_notes.append("nhóm gỗ giả định từ nhóm III đến VI")
        if discrete_notes:
            notes.append("Các mục định tính chưa đo: " + "; ".join(discrete_notes) + ".")
        if wide_range:
            notes.append("Khoảng ước tính còn quá rộng (vượt 3 lần giới hạn hoặc chênh trên 4 lần), nên chưa thể kết luận và giới hạn mức hiển thị tối đa 300%.")
    if wide_range:
        result.ratio_low = min(raw_low, MAX_DISPLAY_RATIO)
        result.ratio_high = min(raw_high, MAX_DISPLAY_RATIO)
        result.measure_next = result.measure_next[:1]
    else:
        result.ratio_low, result.ratio_high = raw_low, raw_high
    result.assumptions = notes
    result.loads = loads
    result.sources = sources
    local = {z: calc(mid, at_edge=z, feet=pull(z))[0] for z in zones}
    for a in panels:
        z = a.id in edges
        r = local[z]
        reason = "feet" if max(r) == r[3] else "edge_wind" if z and max(r) == r[2] else "span"
        result.per_panel.append(PanelRisk(id=a.id, ratio=max(r), reason=reason))

    if kind == "unknown":
        return result
    uncertain = bool(missing) or not n or plan.zone_assumed or not s.foot_capacity_kn
    labels = ("Uốn xuống", "Độ võng", "Uốn khi gió hút", "Lực nhổ chân")
    existing = [i for i, r in enumerate(ratios) if r > 1 and now[i] > 1 and r-now[i] < .03]
    failures = [i for i, r in enumerate(ratios) if r > 1 and i not in existing]
    for i in existing:
        result.warning_signs.append(
            f"{labels[i]}: mái hiện tại đã vượt mức sàng lọc trước khi lắp pin, pin không làm nặng thêm đáng kể. Cần kỹ sư kiểm tra.")

    if not signs and not missing:
        def threshold(high, ok):
            low = 0.
            for _ in range(48):
                x = (low+high)/2
                if ok(x):
                    low = x
                else:
                    high = x
            return low

        length = mid["purlin_span_m"]
        max_mass = threshold(1e6, lambda load: score(mid, pv=load) <= 1)
        result.max_extra_load_kg_m2 = max(0, max_mass-mass*coverage)
        bay = min(roof_area, length*mid["purlin_spacing_m"])
        result.max_panels = math.floor(roof_area/area) if max_mass >= mass else math.floor(max_mass/mass*bay/area)
        result.max_purlin_span_m = threshold(15, lambda length: score(mid | {"purlin_span_m": length}) <= 1)
        notes.append(f"Bố trí {n} tấm, mốc theo tải {result.max_panels} tấm nếu giữ cùng vùng gió. Chưa trừ lối đi và vật cản. Tải dư tính sau lắp. Nhịp thử tối đa 15 m.")
        if peak > 1 and max_mass == 0:
            notes.append("Mốc 0 tấm do có mục vượt giới hạn ngay cả khi bỏ tải trọng pin, giữ nguyên gió và chân neo.")
        notes.append("Các phương án là giả thiết để kỹ sư kiểm lại đường truyền lực. Tính lại hút theo diện tích truyền tải khi đổi nhịp hoặc bước.")
        options = [
            ("Bỏ bớt tấm giữa nhịp để giảm một nửa tải pin trên thanh.", score(mid, pv=mass*coverage*.5)),
            (f"Thêm xà gồ xen, bước còn {site.vn(mid['purlin_spacing_m']/2,3)} m.", score(mid | {"purlin_spacing_m": mid["purlin_spacing_m"]/2})),
            ("Gấp đôi chân vào các thanh khác nếu chia đều được tải pin và lực nhổ.", score(mid, pv=mass*coverage*.5, feet=foot/2)),
            ("Đặt chân sát vì kèo hoặc tường, thử khi toàn bộ tải pin truyền thẳng vào gối.", score(mid, pv=0)),
        ]
        if not mid["sag_rods"]:
            options.append(("Thêm ty giằng có neo hai đầu.", score(mid | {"sag_rods": True})))
        if length >= .6:
            options.append((f"Thêm gối đỡ giữa nhịp, nhịp còn {site.vn(length/2,3)} m.",
                            score(mid | {"purlin_span_m": length/2})))
        result.suggestions = [Change(text=text, ratio=r) for text, r in options if r < peak-1e-9]

    def pct(ratio: float) -> str:
        return f"{round(ratio*100)}%"

    def next_step(item: Measure) -> str:
        verb = "Đo" if item.field in NUMERIC_FIELDS else "Kiểm tra"
        return f"{verb} {item.label.lower()} trước."

    if signs:
        result.verdict = "needs_measure"
        result.headline = stop_headline
    elif uncertain:
        result.verdict = "needs_measure"
        if result.measure_next:
            result.headline = f"Chưa đủ số đo để kết luận. {next_step(result.measure_next[0])}"
        elif not n:
            result.headline = "Bản vẽ chưa có tấm pin để kết luận. Xếp thử tấm pin lên mái trước."
        elif plan.zone_assumed and not s.foot_capacity_kn:
            result.headline = "Chưa đủ thông tin vùng gió và sức nhổ chân để kết luận. Bổ sung khảo sát trước."
        elif plan.zone_assumed:
            result.headline = "Chưa có vùng gió thực tế để kết luận. Bổ sung vùng gió trước."
        else:
            result.headline = "Chưa có số liệu sức nhổ chân để kết luận. Kiểm tra sức nhổ chân bắt trước."
    elif failures:
        result.verdict = "too_weak"
        decision = max(failures, key=ratios.__getitem__)
        r = ratios[decision]
        causes = (
            f"xà gồ chịu uốn xuống {pct(r)} sức chịu",
            f"xà gồ bị võng {pct(r)} giới hạn",
            f"xà gồ chịu gió hút {pct(r)} sức chịu",
            f"chân bắt chịu lực nhổ {pct(r)} sức chịu",
        )
        if result.max_panels is not None and 0 < result.max_panels < n:
            tail = f" Tối đa {result.max_panels} tấm."
        elif decision == 3:
            tail = " Cần tăng số chân bắt hoặc nâng sức nhổ chân trước khi lắp."
        else:
            tail = " Cần gia cường mái trước khi lắp."
        result.headline = f"Không nên lắp {n} tấm: {causes[decision]}.{tail}"
    elif existing:
        result.verdict = "near_limit"
        decision = max(existing, key=ratios.__getitem__)
        if ratios[decision]-now[decision] >= .005:
            result.headline = (f"Mái cũ đã chịu {pct(now[decision])} sức chịu trước khi lắp, "
                               f"thêm pin lên {pct(ratios[decision])}, cần kỹ sư kiểm tra.")
        else:
            result.headline = f"Mái cũ đã chịu {pct(now[decision])} sức chịu trước khi lắp pin, cần kỹ sư kiểm tra."
    else:
        result.verdict = "enough"
        decision = max(range(4), key=ratios.__getitem__)
        result.headline = f"Mái chịu được {n} tấm, chỗ căng nhất dùng {pct(ratios[decision])} sức chịu."
    return result
