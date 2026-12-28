"""Single-worker background job queue, obstacle ID aliasing and report cleanup for 'Nếu mà'."""
from __future__ import annotations

from collections import Counter, deque
from contextlib import contextmanager
from dataclasses import dataclass
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import traceback
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app import compute as compute_mod
from app.billing import ProjectQuota, record_ai
from app.database import WHATIF_RESTART_ERROR, connect
from app.memory import release_memory
from app.services.advisor.models import AdvisorRequest
from app.services.whatif import brain, sol
from app.services.whatif.models import Dossier, Idea, Pick, Tested, WhatIfReport

logger = logging.getLogger(__name__)

JobStatus = Literal["queued", "thinking", "computing", "choosing", "done", "failed", "cancelled"]
ACTIVE_STATUSES = ("queued", "thinking", "computing", "choosing")
TERMINAL_STATUSES = ("done", "failed", "cancelled")

MAX_QUEUE = 5
RETENTION_SECONDS = 7 * 24 * 60 * 60
BACKGROUND_TIME_BUDGET_S = 400.0
RESTART_ERROR = WHATIF_RESTART_ERROR
GENERIC_ERROR = "Có lỗi khi phân tích phương án. Vui lòng thử lại sau."
GUEST_NOTICE = "Đăng nhập để dùng trợ lý AI; kết quả dưới đây do bộ quy tắc của SolarOpt lập từ cùng số liệu."

_GOP_RE = re.compile(r"(?<!\w)GOP(?!\w)")
_FLUSH_RE = re.compile(r"(?i)(?<!\w)(?:`flush`|flush)(?!\w)")
_TILTED_RE = re.compile(r"(?i)(?<!\w)(?:`tilted_rack`|tilted_rack)(?!\w)")
_FIELD_NOTES_RE = re.compile(r"(?i)</?\s*field_notes\s*>|(?<!\w)(?:`field_notes`|field_notes)(?!\w)")
_SHORT_ID_RE = re.compile(r"(?i)^v\d+$")


class WhatIfStatus(BaseModel):
    llm: bool
    left_today: int
    signed_in: bool


class WhatIfJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    request: AdvisorRequest
    field_notes: str = Field(default="", max_length=20_000)
    use_llm: bool = True


class WhatIfJob(BaseModel):
    id: str
    status: JobStatus
    ideas_done: int = 0
    ideas_total: int = 0
    elapsed_s: int = 0
    error: str = ""
    report: WhatIfReport | None = None


@dataclass(frozen=True)
class ObstacleAlias:
    short_id: str
    real_id: str
    label: str
    base_label: str


@dataclass
class _Task:
    job_id: str
    owner: str
    user: dict | None
    dossier: Dossier
    use_llm: bool
    guest_downgraded: bool
    quota: ProjectQuota
    cancel_event: threading.Event


class _JobCancelled(Exception):
    pass


_cond = threading.Condition(threading.Lock())
_queue: deque[_Task] = deque()
_cancel_events: dict[str, threading.Event] = {}
_running_job_id: str | None = None
_worker: threading.Thread | None = None


# ---- Obstacle ID aliasing & display text cleanup ------------------------------------------------

def _base_label(raw: str) -> str:
    cleaned = " ".join((raw or "").strip().split())
    return cleaned or "Vật cản"


def prepare_aliases(dossier: Dossier) -> tuple[Dossier, list[ObstacleAlias]]:
    """Return a copy of dossier with short obstacle IDs (v1, v2...) and numbered duplicate labels."""
    obstacles = dossier.request.obstacles
    counts = Counter(_base_label(o.label).lower() for o in obstacles)
    seen: dict[str, int] = {}
    used_ids = {o.id for o in obstacles}
    next_idx = 1

    aliases: list[ObstacleAlias] = []
    aliased_obstacles = []
    for obs in obstacles:
        base = _base_label(obs.label)
        key = base.lower()
        if counts[key] > 1:
            seen[key] = seen.get(key, 0) + 1
            display = f"{base} {seen[key]}"
        else:
            display = base
        while f"v{next_idx}" in used_ids:
            next_idx += 1
        short_id = f"v{next_idx}"
        used_ids.add(short_id)
        next_idx += 1
        aliases.append(ObstacleAlias(short_id=short_id, real_id=obs.id, label=display, base_label=base))
        aliased_obstacles.append(obs.model_copy(update={"id": short_id, "label": display}))

    req_copy = dossier.request.model_copy(deep=True)
    req_copy.obstacles = aliased_obstacles
    return Dossier(request=req_copy, field_notes=dossier.field_notes, photos=[]), aliases


def rewrite_text(text: str, aliases: list[ObstacleAlias]) -> str:
    """Replace obstacle IDs with readable labels and technical tokens with Vietnamese terms."""
    if not text:
        return text
    out = text.replace("\x00", "")
    labels = [a.label for a in aliases]
    targets: list[tuple[str, int, ObstacleAlias]] = []
    for idx, alias in enumerate(aliases):
        targets.append((alias.short_id, idx, alias))
        if alias.real_id != alias.short_id and (len(alias.real_id) >= 4 or _SHORT_ID_RE.match(alias.real_id)):
            targets.append((alias.real_id, idx, alias))
    targets.sort(key=lambda item: len(item[0]), reverse=True)

    for code, idx, alias in targets:
        sentinel = f"\x00{idx}\x00"
        esc_code = re.escape(code)
        label_alts = [re.escape(alias.label)]
        if alias.base_label.lower() != alias.label.lower():
            label_alts.append(re.escape(alias.base_label))
        label_group = "|".join(label_alts)

        # 1. Label immediately followed by parenthetical code: "Bồn nước (v1)" -> "Bồn nước 1"
        out = re.sub(
            rf"(?i)(?<!\w)(?:{label_group})\s*\(\s*(?:(?:id|mã(?:\s+số)?|vật(?:\s+cản)?)\s*[:=]?\s*)?{esc_code}\s*\)",
            sentinel,
            out,
        )
        # 2. Code followed by parenthetical label: "vật v1 (Bồn nước 1)" -> "Bồn nước 1"
        out = re.sub(
            rf"(?i)(?<!\w)(?:(?:id|mã(?:\s+số)?|vật(?:\s+cản)?)\s*[:=]?\s*)?{esc_code}\s*\(\s*(?:{label_group})\s*\)",
            sentinel,
            out,
        )
        # 3. Standalone parenthetical code: "(v1)", "(id v1)", "(vật v1)" -> label
        out = re.sub(
            rf"(?i)\(\s*(?:(?:id|mã(?:\s+số)?|vật(?:\s+cản)?)\s*[:=]?\s*)?{esc_code}\s*\)",
            lambda m, s=sentinel: (" " if m.start() > 0 and m.string[m.start() - 1].isalnum() else "") + s,
            out,
        )
        # 4. Prefixed code: "id v1", "id=v1", "id: v1", "vật v1", "vật cản v1", "mã v1" -> label
        out = re.sub(
            rf"(?i)(?<!\w)(?:id(?:\s*[:=]\s*|\s+)|mã(?:\s+số)?(?:\s*[:=]\s*|\s+)|vật(?:\s+cản)?\s+){esc_code}(?!\w)",
            sentinel,
            out,
        )
        # 5. Bare whole-word code: "v1" -> label
        out = re.sub(rf"(?i)(?<!\w){esc_code}(?!\w)", sentinel, out)

    out = _GOP_RE.sub("phương án gộp", out)
    out = _FLUSH_RE.sub("lắp sát mái", out)
    out = _TILTED_RE.sub("giàn nghiêng", out)
    out = _FIELD_NOTES_RE.sub("ghi chép", out)

    for idx, label in enumerate(labels):
        out = out.replace(f"\x00{idx}\x00", label)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out.strip()


def _clamp_min(cleaned: str, original: str, max_len: int) -> str:
    clipped = cleaned[:max_len].strip()
    if len(clipped) >= 3:
        return clipped
    return original[:max_len]


def restore_report(report: WhatIfReport, aliases: list[ObstacleAlias]) -> WhatIfReport:
    """Map short obstacle IDs back to real project IDs and replace codes/jargon in all display text."""
    short_to_real = {a.short_id: a.real_id for a in aliases}

    restored_ideas: list[Idea] = []
    for idea in report.ideas:
        changes = [
            c.model_copy(
                update={
                    "obstacle_id": short_to_real.get(c.obstacle_id, c.obstacle_id)
                    if c.obstacle_id is not None
                    else None
                }
            )
            for c in idea.changes
        ]
        restored_ideas.append(
            idea.model_copy(
                update={
                    "title": _clamp_min(rewrite_text(idea.title, aliases), idea.title, 120),
                    "changes": changes,
                    "evidence": _clamp_min(rewrite_text(idea.evidence, aliases), idea.evidence, 400),
                    "who": rewrite_text(idea.who, aliases)[:160],
                    "doubt": rewrite_text(idea.doubt, aliases)[:300],
                }
            )
        )

    restored_tested: list[Tested] = []
    for t in report.tested:
        moved_to = {short_to_real.get(k, k): v for k, v in t.moved_to.items()}
        restored_tested.append(
            t.model_copy(
                update={
                    "reason": rewrite_text(t.reason, aliases),
                    "moved_to": moved_to,
                }
            )
        )

    restored_picks: list[Pick] = [
        p.model_copy(update={"pitch": _clamp_min(rewrite_text(p.pitch, aliases), p.pitch, 600)})
        for p in report.picks
    ]

    questions = [rewrite_text(q, aliases)[:300] for q in report.questions]
    questions = [q for q in questions if q][:8]

    scrubbed_notice = sol._scrub_key(report.notice, os.getenv("WHATIF_API_KEY", "").strip())
    notice = rewrite_text(scrubbed_notice, aliases)

    return report.model_copy(
        update={
            "ideas": restored_ideas,
            "tested": restored_tested,
            "picks": restored_picks,
            "questions": questions,
            "notice": notice,
        }
    )


# ---- SQLite helpers -----------------------------------------------------------------------------

def _owner_allowed(row_owner: str, user: dict | None) -> bool:
    if row_owner.startswith("u:"):
        return user is not None and f"u:{user['id']}" == row_owner
    # Guest jobs are authorized by the unguessable 128-bit job id.
    return True


def _fetch_authorized_row(job_id: str, user: dict | None) -> sqlite3.Row | None:
    with connect() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT id, owner, status, ideas_done, ideas_total, report_json, error, created_at, updated_at "
            "FROM whatif_jobs WHERE id=?",
            (job_id,),
        ).fetchone()
    if row is None or not _owner_allowed(row["owner"], user):
        return None
    return row


def _row_to_job(row: sqlite3.Row) -> WhatIfJob:
    status: JobStatus = row["status"]
    created_at = float(row["created_at"])
    updated_at = float(row["updated_at"])
    end_ts = updated_at if status in TERMINAL_STATUSES else time.time()
    elapsed_s = max(0, int(end_ts - created_at))
    report = WhatIfReport.model_validate_json(row["report_json"]) if row["report_json"] else None
    return WhatIfJob(
        id=row["id"],
        status=status,
        ideas_done=int(row["ideas_done"]),
        ideas_total=int(row["ideas_total"]),
        elapsed_s=elapsed_s,
        error=str(row["error"] or ""),
        report=report,
    )


def _is_cancelled(task: _Task) -> bool:
    if task.cancel_event.is_set():
        return True
    with connect() as conn:
        row = conn.execute("SELECT status FROM whatif_jobs WHERE id=?", (task.job_id,)).fetchone()
    return row is None or row[0] == "cancelled"


def _update_status(job_id: str, status: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE whatif_jobs SET status=?, updated_at=? "
            "WHERE id=? AND status IN ('queued', 'thinking', 'computing', 'choosing')",
            (status, time.time(), job_id),
        )
        return cur.rowcount == 1


def _update_progress(job_id: str, done: int, total: int) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE whatif_jobs SET ideas_done=?, ideas_total=?, updated_at=? "
            "WHERE id=? AND status IN ('queued', 'thinking', 'computing', 'choosing')",
            (int(done), int(total), time.time(), job_id),
        )
        return cur.rowcount == 1


def _finish_done(job_id: str, report: WhatIfReport) -> bool:
    payload = report.model_dump_json()
    with connect() as conn:
        cur = conn.execute(
            "UPDATE whatif_jobs SET status='done', report_json=?, error='', updated_at=? "
            "WHERE id=? AND status IN ('queued', 'thinking', 'computing', 'choosing')",
            (payload, time.time(), job_id),
        )
        return cur.rowcount == 1


def _finish_failed(job_id: str, message: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE whatif_jobs SET status='failed', error=?, updated_at=? "
            "WHERE id=? AND status IN ('queued', 'thinking', 'computing', 'choosing')",
            (message, time.time(), job_id),
        )
        return cur.rowcount == 1


def _log_worker_error(job_id: str, exc: BaseException) -> None:
    key = os.getenv("WHATIF_API_KEY", "").strip()
    tb = sol._scrub_key(traceback.format_exc(), key)
    logger.error("whatif job %s failed (%s):\n%s", job_id, type(exc).__name__, tb)


# ---- Worker thread ------------------------------------------------------------------------------

def _run_task(task: _Task) -> None:
    global _running_job_id
    try:
        if _is_cancelled(task):
            return
        aliased_dossier, aliases = prepare_aliases(task.dossier)
        client = sol.sol_client() if task.use_llm else None

        def check_cancelled() -> None:
            if _is_cancelled(task):
                raise _JobCancelled()

        def on_stage(stage: str) -> None:
            check_cancelled()
            if not _update_status(task.job_id, stage):
                raise _JobCancelled()

        def on_progress(done: int, total: int) -> None:
            check_cancelled()
            if not _update_progress(task.job_id, done, total):
                raise _JobCancelled()

        @contextmanager
        def around():
            check_cancelled()
            with compute_mod.background_slot():
                check_cancelled()
                yield

        report = brain.what_if(
            aliased_dossier,
            client=client,
            time_budget_s=BACKGROUND_TIME_BUDGET_S,
            around=around,
            on_progress=on_progress,
            on_stage=on_stage,
        )
        check_cancelled()
        if task.guest_downgraded and report.mode == "rules":
            report = report.model_copy(update={"notice": GUEST_NOTICE})
        clean_report = restore_report(report, aliases)
        # Hold _cond across final cancellation check, quota recording and status='done' so
        # cancel_job cannot race with completion and callers polling 'done' see updated quotas.
        with _cond:
            if _is_cancelled(task):
                raise _JobCancelled()
            try:
                task.quota.record()
            except Exception as exc:
                _log_worker_error(task.job_id, exc)
            if task.user is not None and clean_report.mode == "llm":
                try:
                    record_ai(task.user)
                except Exception as exc:
                    _log_worker_error(task.job_id, exc)
            _finish_done(task.job_id, clean_report)
    except _JobCancelled:
        pass
    except Exception as exc:
        _log_worker_error(task.job_id, exc)
        _finish_failed(task.job_id, GENERIC_ERROR)
    finally:
        release_memory()
        with _cond:
            _cancel_events.pop(task.job_id, None)
            if _running_job_id == task.job_id:
                _running_job_id = None
            _cond.notify_all()


def _worker_loop() -> None:
    global _running_job_id
    while True:
        try:
            with _cond:
                while not _queue:
                    _cond.wait()
                task = _queue.popleft()
                _running_job_id = task.job_id
            _run_task(task)
        except Exception as exc:
            _log_worker_error("worker", exc)


def _ensure_worker_locked() -> None:
    global _worker
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_worker_loop, name="whatif-worker", daemon=True)
        _worker.start()


# ---- Public job API -----------------------------------------------------------------------------

def submit_job(owner: str, user: dict | None, body: WhatIfJobRequest, quota: ProjectQuota) -> WhatIfJob:
    """Validate concurrency limits, persist a queued job row, and enqueue it for the single worker."""
    effective_use_llm = bool(body.use_llm) and (user is not None)
    guest_downgraded = bool(body.use_llm) and (user is None)
    req_copy = body.request.model_copy(deep=True)
    req_copy.use_llm = effective_use_llm
    dossier = Dossier(request=req_copy, field_notes=body.field_notes, photos=[])

    with _cond:
        now = time.time()
        with connect() as conn:
            conn.execute("DELETE FROM whatif_jobs WHERE created_at < ?", (now - RETENTION_SECONDS,))
            active = conn.execute(
                "SELECT 1 FROM whatif_jobs WHERE owner=? AND status IN ('queued', 'thinking', 'computing', 'choosing') LIMIT 1",
                (owner,),
            ).fetchone()
            if active is not None:
                raise HTTPException(
                    409,
                    "Bạn đang có một phân tích 'Nếu mà' đang chạy. Hãy đợi xong hoặc hủy việc hiện tại trước khi chạy lại.",
                )
            if len(_queue) >= MAX_QUEUE:
                raise HTTPException(
                    429,
                    f"Hàng đợi phân tích 'Nếu mà' đang đầy (tối đa {MAX_QUEUE} việc). Vui lòng thử lại sau ít phút.",
                    headers={"Retry-After": "30"},
                )
            job_id = secrets.token_urlsafe(16)
            conn.execute(
                "INSERT INTO whatif_jobs(id, owner, status, ideas_done, ideas_total, report_json, error, created_at, updated_at) "
                "VALUES(?, ?, 'queued', 0, 0, NULL, '', ?, ?)",
                (job_id, owner, now, now),
            )
        cancel_event = threading.Event()
        _cancel_events[job_id] = cancel_event
        _queue.append(
            _Task(
                job_id=job_id,
                owner=owner,
                user=user,
                dossier=dossier,
                use_llm=effective_use_llm,
                guest_downgraded=guest_downgraded,
                quota=quota,
                cancel_event=cancel_event,
            )
        )
        _ensure_worker_locked()
        _cond.notify()

    return WhatIfJob(id=job_id, status="queued", ideas_done=0, ideas_total=0, elapsed_s=0, error="", report=None)


def get_job(job_id: str, user: dict | None) -> WhatIfJob:
    row = _fetch_authorized_row(job_id, user)
    if row is None:
        raise HTTPException(404, "Không tìm thấy tác vụ.")
    return _row_to_job(row)


def cancel_job(job_id: str, user: dict | None) -> WhatIfJob:
    with _cond:
        row = _fetch_authorized_row(job_id, user)
        if row is None:
            raise HTTPException(404, "Không tìm thấy tác vụ.")
        if row["status"] in ACTIVE_STATUSES:
            ev = _cancel_events.get(job_id)
            if ev is not None:
                ev.set()
            if any(t.job_id == job_id for t in _queue):
                kept = [t for t in _queue if t.job_id != job_id]
                _queue.clear()
                _queue.extend(kept)
                _cancel_events.pop(job_id, None)
            with connect() as conn:
                conn.execute(
                    "UPDATE whatif_jobs SET status='cancelled', updated_at=? "
                    "WHERE id=? AND status IN ('queued', 'thinking', 'computing', 'choosing')",
                    (time.time(), job_id),
                )
        updated = _fetch_authorized_row(job_id, user)
    if updated is None:
        raise HTTPException(404, "Không tìm thấy tác vụ.")
    return _row_to_job(updated)
