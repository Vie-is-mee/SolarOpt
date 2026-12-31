from __future__ import annotations
import os
import math


try:
    from ortools.sat.python import cp_model
except Exception:  # Cho phép chạy demo tối thiểu trước khi cài OR-Tools
    cp_model = None

from app.services.layout_search import search_layouts, same_position, match_panels_1to1, score
from app.services.row_layout import arrange_rows
from app.services.design_policy import capacity, meets_target, select_for_target, target_cents
from app.services.energy import summarize, monthly_energy, month_hour_energy, model_note

from app.schemas import DesignMetrics, DesignRequest, DesignResult
from app.services.geometry import build_context


_same_position = same_position


def area_upper_bound(cfg, spec, ctx):
    """Panels that could fit by area alone: usable roof minus obstacle clearance, ignoring gaps,
    shading caps and budget. No layout can exceed it, so selected/bound is a conservative fill ratio."""
    free = ctx.usable_roof.buffer(-cfg.layout_edge_reserve_m, join_style=2) if cfg.layout_edge_reserve_m else ctx.usable_roof
    if ctx.obstacle_union is not None and not ctx.obstacle_union.is_empty:
        free = free.difference(ctx.obstacle_union)
    area = max(0.0, free.area)
    # Panels on slopes or tilted racks occupy only cos(tilt) of their area in plan; use the smallest
    # footprint so the bound stays an upper bound on every face.
    tilts = [s.mount_tilt if getattr(s, "mount", None) == "tilted_rack" else 0.0 if getattr(s, "mount", None) else s.tilt
             for s in ctx.surfaces if s.installable] or [0.0]
    footprint = spec.width_m * spec.height_m * min(math.cos(math.radians(t)) for t in tilts)
    return round(area, 2), int(area // footprint)


EXACT_TARGET_ABOVE = 300


def describe_production(cfg, obstacles, result):
    result.monthly_energy_kwh=monthly_energy(cfg,obstacles,result.panels)
    result.month_hour_kwh=month_hour_energy(cfg,obstacles,result.panels)
    result.target_energy_kwh_year=None
    result.target_met=None
    result.warnings=[w for w in result.warnings if not w.startswith(('Chưa đáp ứng điện năng mục tiêu','Dự phòng:'))]
    if result.objective=='min_cost':
        result.target_energy_kwh_year=cfg.target_energy_kwh_year
        result.target_met=meets_target(result.panels,result.target_energy_kwh_year)
        if not result.target_met:
            result.warnings.append('Chưa đáp ứng điện năng mục tiêu. Kiểm tra sản lượng, nhu cầu và ngân sách của phương án.')


def describe_goal(req, result):
    if isinstance(req, DesignRequest):result.objective=req.objective
    describe_production(req.config,req.obstacles,result)
    result.robustness_checks=[]
    on_tops = sum(1 for p in result.panels if (p.face_id or '').startswith('top-'))
    if on_tops:
        result.warnings.append(f'{on_tops} tấm đặt trên nóc vật cản: cần kỹ sư xác nhận kết cấu chịu tải, lối lên bảo trì, chống gió và chi phí khung riêng.')
    if result.objective=='robust':
        from app.schemas import StressRequest, RobustnessCheck
        from app.services.stress import run_stress_tests
        stress=run_stress_tests(StressRequest(config=req.config,panel=req.panel,obstacles=req.obstacles,design=result,sun=req.sun))
        result.robustness_checks=[RobustnessCheck(id=s.id,name=s.name,status=s.status,detail=s.detail) for s in stress.scenarios]
        result.warnings.append(f'Dự phòng: {stress.passed}/{stress.total} tình huống đạt không cảnh báo; {stress.warned} có cảnh báo, {stress.failed} không đạt. Có xét mái -2%, tấm +1%, lùi mép +15 cm và ngân sách -15%; chưa bảo đảm mọi sai số ngoài các tình huống đã thử.')
    return result

def generate_design(req: DesignRequest, *, zoned=True) -> DesignResult:
    cfg, spec = req.config, req.panel
    if (cfg.roof_width_m/(spec.width_m+cfg.panel_gap_m))*(cfg.roof_height_m/(spec.height_m+cfg.panel_gap_m)) > 10000:
        raise ValueError(f"Mái {cfg.roof_width_m:g} × {cfg.roof_height_m:g} m cần hơn 10.000 vị trí thử cho tấm pin, quá lớn cho một lần tính. Chia mái thành từng khu (mỗi khu khoảng 100 × 100 m trở xuống) và tính riêng từng khu.")
    # Hình học vật cản là ràng buộc cứng. Bóng che dùng nhiều thời điểm đại diện trong năm,
    # không phụ thuộc riêng thanh kéo giờ trên giao diện (thanh kéo chỉ để trực quan hóa).
    ctx = build_context(cfg, req.obstacles, None)
    shade_contexts = None   # hourly shadow raster with the bypass-diode substring model (energy.ShadeSeries)
    search_info={}
    candidates, layout_trials = search_layouts(req, ctx, shade_contexts, diagnostics=search_info, zoned=zoned)
    packed = next((t for t in layout_trials if t.get('cluster_count')), None)
    search_warnings=(["Đã đạt giới hạn thời gian tìm kiếm; chỉ so sánh các lưới đã tính hoàn tất. Có thể chọn góc xếp thủ công để tập trung tìm kiếm."] if search_info.get('limited') else [])

    if not candidates:
        return describe_goal(req, DesignResult(
            panels=[],
            metrics=DesignMetrics(
                panel_count=0, peak_power_kwp=0, annual_energy_kwh=0, annual_energy_mwh=0,
                estimated_cost_vnd=0, average_shading_loss_pct=0, roof_utilization_pct=0,
                preserved_panel_count=0, layout_preservation_rate_pct=0,
            ),
            warnings=search_warnings+["Không có vị trí khả thi trong phạm vi đã thử. Kiểm tra biên mái, vật cản, số đo và thông số tấm pin; không tự giảm ràng buộc an toàn."],
            solver_status="INFEASIBLE", layout_trials=layout_trials,
        ))

    # Ưu tiên CP-SAT. Nếu máy chưa cài OR-Tools, dùng greedy fallback để giao diện vẫn chạy;
    # README hướng dẫn cài OR-Tools trước khi quay/nộp demo chính thức.
    # Equal unit prices: when the target can be met, the highest-energy prefix is already the optimum. CP-SAT only
    # confirms it, and on a large roof the huge objective costs it 3 s and about 100 MB to give up and reach the same list.
    direct, reached = select_for_target(req, candidates) if req.objective == 'min_cost' and len(candidates) > EXACT_TARGET_ABOVE else (None, False)
    if packed:
        # This set has already been capped, scored and verified as a whole.
        selected, status_name = candidates, "FEASIBLE"
    elif reached:
        selected, status_name = direct, "OPTIMAL"
    elif cp_model is not None:
        model = cp_model.CpModel()
        xs = [model.NewBoolVar(c.id) for c in candidates]
        if spec.price_vnd > 0:
            model.Add(sum(xs) <= capacity(req))

        terms = []
        for var, c in zip(xs, candidates):
            terms.append(var * score(req,c))
        if req.objective=='min_cost' and select_for_target(req,candidates)[1]:
            cents=[round(c.annual_energy_kwh*100) for c in candidates]
            energy_expr=sum(var*e for var,e in zip(xs,cents))
            model.Add(energy_expr>=target_cents(cfg.target_energy_kwh_year))
            # Fewest equal-price panels first; energy is only the tie breaker.
            model.Minimize(sum(xs)*(sum(cents)+1)-energy_expr)
        else:
            model.Maximize(sum(terms))

        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = 3.0
        solver.parameters.num_search_workers = max(1, min(8, int(os.getenv("SOLAROPT_SOLVER_WORKERS", "2"))))
        status = solver.Solve(model)
        status_name = solver.StatusName(status)
        selected = [c for var, c in zip(xs, candidates) if solver.Value(var) == 1] if status in (cp_model.OPTIMAL, cp_model.FEASIBLE) else []
    if not packed and not reached and (cp_model is None or status not in (cp_model.OPTIMAL, cp_model.FEASIBLE)):
        max_count = min(len(candidates),capacity(req))
        selected = sorted((c for c in candidates if score(req,c)>0), key=lambda c:score(req,c), reverse=True)[:max_count]
        if req.objective=='min_cost':selected,_=select_for_target(req,candidates)
        if cp_model is not None:
            search_warnings.append(f'Bộ chọn kết thúc với trạng thái {status_name}; dùng bố trí khả thi theo thứ tự điện năng trên lưới đã chọn.')
        status_name = "GREEDY_FALLBACK"

    selected, given_up = arrange_rows(req, candidates, selected)
    if given_up > .0005:
        search_warnings.append(f'Tấm được xếp thành hàng liền, thẳng mép để dễ lắp và đi dây; đổi lại sản lượng thấp hơn {str(round(given_up*100, 1)).replace(".", ",")}% so với chọn rời từng vị trí nắng nhất.')
    preserved = len(match_panels_1to1(req.previous_panels, selected)) if req.previous_panels else 0
    roof_area = ctx.roof.area

    metrics = summarize(cfg, spec, selected, roof_area, preserved, len(req.previous_panels))
    metrics.usable_area_m2, metrics.area_upper_bound_panels = area_upper_bound(cfg, spec, ctx)
    # Row compaction and solver ties may change production after the grid comparison.
    chosen = next((trial for trial in layout_trials if trial['selected']), None)
    if chosen is not None:
        chosen.update(panel_count=len(selected), annual_energy_kwh=metrics.annual_energy_kwh)
        if req.objective == 'min_cost':
            chosen['target_met'] = meets_target(selected, cfg.target_energy_kwh_year)
    warnings: list[str] = search_warnings + ["Chi phí chỉ gồm tấm pin, chưa gồm inverter, khung, dây và thi công.", model_note(cfg)]
    grid_count = search_info.get('grid_count', len(layout_trials))
    if packed:
        delta = len(selected) - packed['baseline_panel_count']
        change = f"thêm {delta} tấm" if delta > 0 else f"bớt {-delta} tấm" if delta else "giữ nguyên số tấm"
        warnings.append(f"Đã so sánh {grid_count} lưới xoay/dịch và thử ghép cụm. "
                        f"Chọn {packed['cluster_count']} cụm, {change} so với phương án một lưới.")
    else:
        warnings.append(f"Đã so sánh {grid_count} lưới xoay/dịch; chọn theo mục tiêu trong các lưới đã thử, chưa phải tối ưu mọi cách xếp.")
    if len(selected) == 0:
        warnings.append("Solver không chọn được panel trong ngân sách/ràng buộc hiện tại.")
    return describe_goal(req, DesignResult(panels=selected, metrics=metrics, warnings=warnings, solver_status=status_name, layout_trials=layout_trials))
