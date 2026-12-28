"""Deterministic proposals using only the public survey. Prices are planning ranges."""
from __future__ import annotations

import re

from app.services.advisor.scenarios import ScenarioBook, consumption
from app.services.object_kinds import plain, resolve_kind
from .models import MAX_CHANGES, MAX_PICKS, Change, Dossier, Idea, Pick, Tested

# Million VND per job, including access, fixings, pipe or cable extensions.
COSTS = {
    "tank": (1.0, 2.8), "tank_flat": (1.4, 3.5), "drying": (.25, .8),
    "ac": (1.1, 2.5), "dish": (.35, .9), "solar_heater": (2.2, 4.5),
    "tree": (.6, 1.8), "large_tree": (1.5, 3.8), "strip": (.25, .85),
    "timer": (0, .45), "manual": (0, 0), "rack": (1.5, 3.5),
    "flush": (0, .8), "budget": (0, 0), "top": (2, 5),
}

# Match condition words only in sentences naming the same type of equipment.
ALIASES = {
    "ac": ("may lanh", "dieu hoa", "cuc nong", "dan nong", "cuc tren san"),
    "drying": ("gian phoi", "day phoi", "sao phoi"),
    "dish": ("ang-ten", "ang ten", "chao thu", "dau thu", "cap dong truc"),
    "solar_heater": ("nuoc nong", "dan ong", "binh nong", "binh nuoc"),
    "tank": ("bon ", "be nuoc"),
}


def _equipment_notes(notes, kind, label):
    terms = (label, *ALIASES.get("tank" if kind == "tank_flat" else kind, ()))
    return " ".join(s for s in re.split(r"[.!?\n]", notes) if any(t and t in s for t in terms))


def ablation(dossier: Dossier) -> list[Idea]:
    items = [o for o in dossier.request.obstacles if o.scope == "roof"]
    return [
        Idea(id=f"N{i}", title=f"Bỏ thử {o.label}"[:120],
             changes=[Change(kind="remove_obstacle", obstacle_id=o.id)],
             evidence="Đo ảnh hưởng của vật trên mái khi bỏ riêng vật này.",
             doubt="Chưa kiểm tra công năng, quyền tháo hoặc chi phí.")
        for i, o in enumerate(items)
    ]


def rules(dossier: Dossier) -> list[Idea]:
    req = dossier.request
    cfg, customer = req.config, req.customer
    notes = plain(dossier.field_notes)
    ideas = []

    def add(title, price, change, reason, check, who="Chủ nhà và thợ lắp đặt"):
        if len(ideas) >= MAX_CHANGES:
            return
        lo, hi = COSTS[price]
        ideas.append(Idea(id=f"N{len(ideas)+1}", title=title[:120], evidence=reason[:400],
                          changes=[change], cost_low_vnd=lo*1e6, cost_high_vnd=hi*1e6,
                          doubt=check, who=who))

    cons = consumption(req)
    business = customer.tariff == "business"
    if cons.annual_kwh and cons.daytime_share_pct < (80 if business else 65):
        night = cons.annual_kwh - cons.daytime_kwh_year
        # One flexible appliance, or part of a workshop's evening shift.
        amount = int(min(night * (.12 if business else .1), 1800 if business else 550,
                         cons.annual_kwh * (.08 if cons.daytime_share_pct < 40 else .05)))
        if amount and not any(w in notes for w in ("khong doi gio", "khong doi ca")):
            add("Hẹn tải đang chạy tối sang giờ có nắng",
                "manual" if "hen gio" in notes else "timer",
                Change(kind="load_shift", shift_kwh_year=amount),
                f"Ban ngày dùng {cons.daytime_share_pct:g}%. Thử chuyển {amount} kWh/năm từ tải đêm.",
                "Đo riêng tải linh hoạt và kiểm tra giờ có người vận hành.", "Người sử dụng")

    if customer.budget_vnd and cons.daytime_kwh_year and not any(
            w in notes for w in ("khong vay", "khong tang von", "tran cung")):
        book = ScenarioBook(req)
        roof_cap = book.investment(book.area_bound * req.panel.power_w / 1000)
        target = min(roof_cap, round(customer.budget_vnd * 1.25 / 1e6) * 1e6)
        if target > customer.budget_vnd and book.investment(
                cons.daytime_kwh_year / (cfg.annual_irradiance_kwh_m2 * cfg.performance_ratio)) > customer.budget_vnd * .7:
            add("Nới hạn mức đầu tư", "budget", Change(kind="budget", budget_vnd=target),
                f"Trần hiện tại {customer.budget_vnd/1e6:g} triệu, tải ngày {cons.daytime_kwh_year:g} kWh/năm.",
                "Xác nhận nguồn tiền. Chi phí hệ đã nằm trong dòng tiền.", "Chủ đầu tư")

    if not cfg.roof_faces and cfg.roof_tilt_deg <= 1 and cfg.mounting in ("flush", "tilted_rack"):
        flush = cfg.mounting == "tilted_rack"
        add("Thử lắp sát mái" if flush else "Thử khung nghiêng hướng nắng",
            "flush" if flush else "rack", Change(kind="mounting", mounting="flush" if flush else "tilted_rack"),
            f"Mái dốc {cfg.roof_tilt_deg:g}°, cần so sản lượng với phần diện tích mất do cách hàng.",
            "Kiểm tra thoát nước, tải gió và liên kết.")

    for o in req.obstacles:
        k, label = resolve_kind(o.kind, o.label), plain(o.label)
        detail = _equipment_notes(notes, k, label)
        area = o.width_m * o.depth_m
        reason = f"{o.label} chiếm khoảng {area:.1f} m², cao {o.height_m:g} m."
        if k in ("tree_round", "tree_cone") and o.height_m > 3:
            if any(w in notes for w in ("khong cho tia", "cay cong cong", "khong cho cat")):
                continue
            h = round(max(o.clear_height_m + .5, o.height_m * .75, 2.5), 1)
            if h < o.height_m and (o.scope == "roof" or o.height_m + (o.base_elevation_m or 0) > cfg.roof_elevation_m):
                add(f"Tỉa {o.label} còn {h:g} m", "large_tree" if o.height_m > 10 else "tree",
                    Change(kind="lower_obstacle", obstacle_id=o.id, new_height_m=h),
                    reason, "Xác nhận chủ cây, sức cây và đường dây.", "Chủ cây và đội cây xanh")
        elif o.scope != "roof" or "thang may" in label or k in ("stair", "chimney", "hatch", "lightning"):
            continue
        elif k in ("ac", "dish", "solar_heater", "drying") and any(
                w in detail for w in ("bo khong", "ngung dung", "da thao ong", "ngat dien tu",
                                      "khong con dung", "thung binh", "da dut", "hong han")):
            add(f"Thu hồi {o.label}", "strip", Change(kind="remove_obstacle", obstacle_id=o.id),
                reason + " Ghi chép có nhắc thiết bị ngừng sử dụng.", "Đối chiếu đúng thiết bị và cô lập nguồn.")
        elif k in ("tank", "tank_flat", "ac", "dish", "drying", "solar_heater") and area <= 6 and o.height_m <= 3.5:
            if any(w in detail + " " + label for w in ("be xay", "do be tong giu", "bon be tong",
                                                      "han lien", "cam thao", "cam sua", "khong cho cat")):
                continue
            add(f"Đổi vị trí {o.label}", k, Change(kind="move_obstacle", obstacle_id=o.id),
                reason, "Kiểm tra chân đỡ, tải trọng, chiều dài đường ống và lối thao tác.")
        elif k == "other" and not o.top_installable and any(w in label for w in ("mai", "kho", "phong")):
            inner = sorted((o.width_m - 2*cfg.setback_m, o.depth_m - 2*cfg.setback_m))
            if all(a >= b for a, b in zip(inner, sorted((req.panel.width_m, req.panel.height_m)))):
                add(f"Lắp trên nóc {o.label}", "top", Change(kind="panels_on_top", obstacle_id=o.id),
                    reason, "Kỹ sư xác nhận nóc phẳng, chịu tải và có đường tiếp cận.")
    return ideas


def pick(ideas: list[Idea], tested: list[Tested]) -> list[Pick]:
    by_id = {i.id: i for i in ideas}
    selected, used = [], set()
    for t in sorted(tested, key=lambda r: -r.net_low_vnd):
        if t.status != "ok" or t.net_low_vnd <= 0 or t.idea_id not in by_id:
            continue
        idea = by_id[t.idea_id]
        keys = {("obj", c.obstacle_id) if c.obstacle_id else ("param", c.kind) for c in idea.changes}
        if used & keys:
            continue
        selected.append(Pick(idea_id=idea.id, pitch=f"{idea.title}. {idea.doubt}".strip()))
        used.update(keys)
        if len(selected) == MAX_PICKS:
            break
    return selected
