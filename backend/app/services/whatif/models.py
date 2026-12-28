"""Shapes shared by the engine (numbers) and the brain (ideas). Neither side imports the other."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.advisor.models import AdvisorRequest

ChangeKind = Literal["move_obstacle", "remove_obstacle", "lower_obstacle", "panels_on_top", "mounting", "budget", "load_shift"]
NEEDS_OBSTACLE = {"move_obstacle", "remove_obstacle", "lower_obstacle", "panels_on_top"}
MAX_CHANGES = 30
MAX_PICKS = 3


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Change(Strict):
    """One edit to the problem. The engine picks the destination of a move; the model never gives coordinates."""
    kind: ChangeKind
    obstacle_id: str | None = Field(default=None, max_length=60)
    new_height_m: float | None = Field(default=None, ge=0, le=100, description="lower_obstacle: total height after the work")
    mounting: Literal["flush", "tilted_rack"] | None = None
    budget_vnd: float | None = Field(default=None, gt=0, le=1e12, description="budget: new all-in investment cap")
    shift_kwh_year: float | None = Field(default=None, gt=0, le=1_000_000, description="load_shift: existing use moved from night to daytime")

    @model_validator(mode="after")
    def complete(self):
        need = {"lower_obstacle": self.new_height_m, "mounting": self.mounting, "budget": self.budget_vnd, "load_shift": self.shift_kwh_year}
        if self.kind in NEEDS_OBSTACLE and not self.obstacle_id:
            raise ValueError("Thiếu obstacle_id.")
        if self.kind in need and need[self.kind] is None:
            raise ValueError(f"Thiếu tham số cho {self.kind}.")
        return self


class Idea(Strict):
    """A change worth testing, with the reason it can really be done. Costs are the proposer's estimate, never a quote."""
    id: str = Field(pattern=r"^N\d{1,2}$")
    title: str = Field(min_length=3, max_length=120)
    changes: list[Change] = Field(min_length=1, max_length=3)
    evidence: str = Field(min_length=3, max_length=400, description="What in the notes, photos or data shows this is possible")
    who: str = Field(default="", max_length=160, description="Who has to do or allow it")
    cost_low_vnd: float = Field(default=0, ge=0, le=1e10)
    cost_high_vnd: float = Field(default=0, ge=0, le=1e10)
    doubt: str = Field(default="", max_length=300, description="What must be checked on site first")

    @model_validator(mode="after")
    def ordered(self):
        if self.cost_high_vnd < self.cost_low_vnd:
            raise ValueError("Chi phí cao phải lớn hơn hoặc bằng chi phí thấp.")
        return self


class Outcome(Strict):
    """What the project looks like in one state. All numbers come from the optimizer and the cash flow."""
    panel_count: int
    peak_power_kwp: float
    annual_energy_kwh: float
    shading_loss_pct: float
    investment_vnd: float
    annual_saving_vnd: float
    payback_years: float | None
    npv_vnd: float


class Tested(Strict):
    idea_id: str
    status: Literal["ok", "no_gain", "rejected", "not_run"]
    reason: str = ""
    outcome: Outcome | None = None
    delta_panels: int = 0
    delta_energy_kwh: float = 0
    delta_saving_vnd: float = 0
    delta_npv_vnd: float = Field(default=0, description="Before the cost of doing the change")
    net_low_vnd: float = Field(default=0, description="delta_npv minus cost_high")
    net_high_vnd: float = Field(default=0, description="delta_npv minus cost_low")
    moved_to: dict[str, tuple[float, float]] = Field(default_factory=dict, description="Obstacle id to its new x, y")


class Pick(Strict):
    idea_id: str
    pitch: str = Field(min_length=3, max_length=600, description="One or two sentences the home owner understands")
    refs: list[str] = Field(default_factory=list, max_length=12)


class Dossier(Strict):
    """Everything the model may see. `photos` are data URLs; `field_notes` is what the engineer saw or heard on site."""
    request: AdvisorRequest
    field_notes: str = Field(default="", max_length=20_000)
    photos: list[str] = Field(default_factory=list, max_length=8)


class WhatIfReport(Strict):
    mode: Literal["llm", "rules"]
    model: str = ""
    base: Outcome
    ideas: list[Idea]
    tested: list[Tested]
    picks: list[Pick]
    questions: list[str] = Field(default_factory=list, max_length=8)
    calls: int = 0
    notice: str = ""
    elapsed_ms: float = 0
