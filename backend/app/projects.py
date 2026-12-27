"""Multi-project store for SolarOpt Studio.

Projects are scoped to the billing owner (a paid team pools access across its members, matching project history).
Saving a project does not consume plan quota: quota is only charged on design computations. Note: billing.py's
storage expiration/hiding for project_versions is intentionally not wired into studio_projects yet.
"""
from __future__ import annotations

import base64
import json
import re
import sqlite3
import time
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.auth import require_user, same_origin
from app.billing import scope, team_member_ids, team_of
from app.database import connect

ProjectStatus = Literal["draft", "quoted", "signed", "installed", "lost"]

MAX_PROJECTS_PER_OWNER = 300
MAX_SUMMARY_BYTES = 4 * 1024
MAX_DRAFT_BYTES = 3 * 1024 * 1024
MAX_THUMB_BYTES = 160 * 1024
MAX_OBSTACLES = 100
DUPLICATE_SUFFIX = " · bản sao"

_THUMB_RE = re.compile(r"^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/]+={0,2}$")
_LIST_COLUMNS = "id, owner, name, place, latitude, longitude, status, archived, created_at, updated_at, revision, summary, thumb"
_FULL_COLUMNS = f"{_LIST_COLUMNS}, draft"


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(prefix="/api/studio/projects", tags=["projects"], dependencies=[Depends(_no_store)])


def _owner(user: dict) -> str:
    return scope(user)[0]


def _visible_owners(user: dict) -> list[str]:
    """Owners whose projects this user may read or edit: self plus paid-team pool and teammates."""
    owners = {_owner(user), f"u:{user['id']}"}
    team = team_of(user["id"])
    if team and team[3] != "free":
        owners.add(f"o:{team[0]}")
        owners.update(f"u:{uid}" for uid in team_member_ids(user["id"]))
    return sorted(owners)


def _normalize_name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Tên dự án không được để trống.")
    if len(cleaned) > 80:
        raise ValueError("Tên dự án tối đa 80 ký tự.")
    return cleaned


def _normalize_place(value: str) -> str:
    cleaned = value.strip()
    if len(cleaned) > 160:
        raise ValueError("Địa điểm tối đa 160 ký tự.")
    return cleaned


def _normalize_uuid(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return str(uuid.UUID(value.strip()))
    except (ValueError, AttributeError) as exc:
        raise ValueError("Mã dự án phải là UUID hợp lệ.") from exc


def _validate_draft(draft: Any) -> str:
    if not isinstance(draft, dict):
        raise HTTPException(422, "Bản nháp dự án phải là đối tượng JSON.")
    if not isinstance(draft.get("config"), dict):
        raise HTTPException(422, "Bản nháp thiếu thông số cấu hình (config).")
    if not isinstance(draft.get("panel"), dict):
        raise HTTPException(422, "Bản nháp thiếu thông số tấm pin (panel).")
    obstacles = draft.get("obstacles")
    if not isinstance(obstacles, list) or len(obstacles) > MAX_OBSTACLES:
        raise HTTPException(422, f"Danh sách vật cản phải là mảng tối đa {MAX_OBSTACLES} phần tử.")
    try:
        raw = json.dumps(draft, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "Bản nháp chứa giá trị không hợp lệ.") from exc
    if len(raw.encode("utf-8")) > MAX_DRAFT_BYTES:
        raise HTTPException(413, "Bản nháp dự án tối đa 3 MB.")
    return raw


def _validate_summary(summary: Any) -> str:
    if not isinstance(summary, dict):
        raise HTTPException(422, "Tóm tắt dự án phải là đối tượng JSON.")
    try:
        raw = json.dumps(summary, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "Tóm tắt dự án chứa giá trị không hợp lệ.") from exc
    if len(raw.encode("utf-8")) > MAX_SUMMARY_BYTES:
        raise HTTPException(413, "Tóm tắt dự án tối đa 4 KB.")
    return raw


def _validate_thumb(thumb: str | None) -> str | None:
    if thumb is None:
        return None
    if len(thumb.encode("utf-8")) > MAX_THUMB_BYTES:
        raise HTTPException(413, "Ảnh thu nhỏ tối đa 160 KB.")
    if not _THUMB_RE.match(thumb):
        raise HTTPException(422, "Ảnh thu nhỏ phải là ảnh PNG, JPEG hoặc WEBP dạng base64.")
    payload = thumb.split(",", 1)[1]
    try:
        decoded = base64.b64decode(payload, validate=True)
    except Exception as exc:
        raise HTTPException(422, "Ảnh thu nhỏ base64 không hợp lệ.") from exc
    if not decoded:
        raise HTTPException(422, "Ảnh thu nhỏ không có dữ liệu.")
    return thumb


def _row_to_project(row: sqlite3.Row, include_draft: bool) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": row["id"],
        "owner": row["owner"],
        "name": row["name"],
        "place": row["place"],
        "latitude": row["latitude"],
        "longitude": row["longitude"],
        "status": row["status"],
        "archived": bool(row["archived"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "revision": row["revision"],
        "summary": json.loads(row["summary"]),
        "thumb": row["thumb"],
    }
    if include_draft:
        item["draft"] = json.loads(row["draft"])
    return item


def _duplicate_name(original: str) -> str:
    base = original.strip() or "Dự án"
    max_base = 80 - len(DUPLICATE_SUFFIX)
    if len(base) > max_base:
        base = base[:max_base].rstrip()
    return f"{base}{DUPLICATE_SUFFIX}"


class ProjectCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    id: str | None = None
    name: str
    place: str = ""
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    status: ProjectStatus = "draft"
    archived: bool = False
    summary: dict[str, Any] = Field(default_factory=dict)
    draft: dict[str, Any]
    thumb: str | None = None

    @field_validator("id")
    @classmethod
    def check_id(cls, value: str | None) -> str | None:
        return _normalize_uuid(value)

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        return _normalize_name(value)

    @field_validator("place")
    @classmethod
    def check_place(cls, value: str) -> str:
        return _normalize_place(value)


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    revision: int = Field(ge=1)
    name: str | None = None
    place: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    status: ProjectStatus | None = None
    archived: bool | None = None
    summary: dict[str, Any] | None = None
    draft: dict[str, Any] | None = None
    thumb: str | None = None

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str | None) -> str | None:
        return None if value is None else _normalize_name(value)

    @field_validator("place")
    @classmethod
    def check_place(cls, value: str | None) -> str | None:
        return None if value is None else _normalize_place(value)


class ProjectDuplicate(BaseModel):
    name: str | None = None

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str | None) -> str | None:
        return None if value is None else _normalize_name(value)


@router.get("")
def list_projects(user=Depends(require_user)):
    owners = _visible_owners(user)
    marks = ",".join("?" * len(owners))
    with connect() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"SELECT {_LIST_COLUMNS} FROM studio_projects WHERE owner IN ({marks}) ORDER BY updated_at DESC, rowid DESC",
            tuple(owners),
        ).fetchall()
    return {"projects": [_row_to_project(row, include_draft=False) for row in rows]}


@router.post("", dependencies=[Depends(same_origin)], status_code=201)
def create_project(body: ProjectCreate, user=Depends(require_user)):
    summary_json = _validate_summary(body.summary)
    draft_json = _validate_draft(body.draft)
    thumb = _validate_thumb(body.thumb)

    owner = _owner(user)
    visible = set(_visible_owners(user))
    project_id = body.id or str(uuid.uuid4())
    now = int(time.time())

    with connect() as conn:
        conn.row_factory = sqlite3.Row
        existing = conn.execute(f"SELECT {_FULL_COLUMNS} FROM studio_projects WHERE id=?", (project_id,)).fetchone()
        if existing is not None:
            if existing["owner"] in visible:
                return _row_to_project(existing, include_draft=True)
            raise HTTPException(409, "Mã dự án đã tồn tại.")

        count = conn.execute("SELECT COUNT(*) FROM studio_projects WHERE owner=?", (owner,)).fetchone()[0]
        if count >= MAX_PROJECTS_PER_OWNER:
            raise HTTPException(409, f"Đã đạt giới hạn tối đa {MAX_PROJECTS_PER_OWNER} dự án. Vui lòng xóa bớt dự án đã cất trước khi tạo mới.")

        try:
            conn.execute(
                "INSERT INTO studio_projects(id, owner, name, place, latitude, longitude, status, archived, created_at, updated_at, revision, summary, draft, thumb) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,1,?,?,?)",
                (project_id, owner, body.name, body.place, body.latitude, body.longitude, body.status, int(body.archived), now, now, summary_json, draft_json, thumb),
            )
        except sqlite3.IntegrityError as exc:
            # Handle concurrent idempotent retry with the same UUID.
            existing = conn.execute(f"SELECT {_FULL_COLUMNS} FROM studio_projects WHERE id=?", (project_id,)).fetchone()
            if existing is not None and existing["owner"] in visible:
                return _row_to_project(existing, include_draft=True)
            raise HTTPException(409, "Mã dự án đã tồn tại.") from exc

        row = conn.execute(f"SELECT {_FULL_COLUMNS} FROM studio_projects WHERE id=?", (project_id,)).fetchone()
    return _row_to_project(row, include_draft=True)


@router.get("/{project_id}")
def get_project(project_id: str, user=Depends(require_user)):
    owners = _visible_owners(user)
    marks = ",".join("?" * len(owners))
    with connect() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            f"SELECT {_FULL_COLUMNS} FROM studio_projects WHERE id=? AND owner IN ({marks})",
            (project_id, *owners),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Không tìm thấy dự án.")
    return _row_to_project(row, include_draft=True)


@router.put("/{project_id}", dependencies=[Depends(same_origin)])
def update_project(project_id: str, body: ProjectUpdate, user=Depends(require_user)):
    fields = body.model_fields_set
    updates: list[str] = []
    params: list[Any] = []

    if "name" in fields:
        if body.name is None:
            raise HTTPException(422, "Tên dự án không được để trống.")
        updates.append("name=?")
        params.append(body.name)
    if "place" in fields:
        if body.place is None:
            raise HTTPException(422, "Địa điểm không hợp lệ.")
        updates.append("place=?")
        params.append(body.place)
    if "latitude" in fields:
        updates.append("latitude=?")
        params.append(body.latitude)
    if "longitude" in fields:
        updates.append("longitude=?")
        params.append(body.longitude)
    if "status" in fields:
        if body.status is None:
            raise HTTPException(422, "Trạng thái dự án không hợp lệ.")
        updates.append("status=?")
        params.append(body.status)
    if "archived" in fields:
        if body.archived is None:
            raise HTTPException(422, "Trạng thái lưu trữ không hợp lệ.")
        updates.append("archived=?")
        params.append(int(body.archived))
    if "summary" in fields:
        updates.append("summary=?")
        params.append(_validate_summary(body.summary))
    if "draft" in fields:
        updates.append("draft=?")
        params.append(_validate_draft(body.draft))
    if "thumb" in fields:
        updates.append("thumb=?")
        params.append(_validate_thumb(body.thumb))

    now = int(time.time())
    updates.append("updated_at=?")
    params.append(now)
    updates.append("revision=revision+1")

    owners = _visible_owners(user)
    marks = ",".join("?" * len(owners))
    set_clause = ", ".join(updates)

    with connect() as conn:
        conn.row_factory = sqlite3.Row
        # Atomic optimistic-lock check and update in a single transaction.
        cur = conn.execute(
            f"UPDATE studio_projects SET {set_clause} WHERE id=? AND owner IN ({marks}) AND revision=?",
            (*params, project_id, *owners, body.revision),
        )
        if cur.rowcount == 0:
            current = conn.execute(
                f"SELECT revision FROM studio_projects WHERE id=? AND owner IN ({marks})",
                (project_id, *owners),
            ).fetchone()
            if current is None:
                raise HTTPException(404, "Không tìm thấy dự án.")
            raise HTTPException(
                409,
                "Dự án đã được cập nhật ở nơi khác. Vui lòng tải lại trước khi lưu.",
                headers={"X-Project-Revision": str(current["revision"])},
            )
        row = conn.execute(f"SELECT {_FULL_COLUMNS} FROM studio_projects WHERE id=?", (project_id,)).fetchone()
    return _row_to_project(row, include_draft=True)


@router.post("/{project_id}/duplicate", dependencies=[Depends(same_origin)], status_code=201)
def duplicate_project(project_id: str, body: ProjectDuplicate | None = None, user=Depends(require_user)):
    owners = _visible_owners(user)
    marks = ",".join("?" * len(owners))
    owner = _owner(user)
    new_id = str(uuid.uuid4())
    now = int(time.time())

    with connect() as conn:
        conn.row_factory = sqlite3.Row
        source = conn.execute(
            f"SELECT {_FULL_COLUMNS} FROM studio_projects WHERE id=? AND owner IN ({marks})",
            (project_id, *owners),
        ).fetchone()
        if source is None:
            raise HTTPException(404, "Không tìm thấy dự án.")

        count = conn.execute("SELECT COUNT(*) FROM studio_projects WHERE owner=?", (owner,)).fetchone()[0]
        if count >= MAX_PROJECTS_PER_OWNER:
            raise HTTPException(409, f"Đã đạt giới hạn tối đa {MAX_PROJECTS_PER_OWNER} dự án. Vui lòng xóa bớt dự án đã cất trước khi tạo mới.")

        name = body.name if (body is not None and body.name is not None) else _duplicate_name(source["name"])
        conn.execute(
            "INSERT INTO studio_projects(id, owner, name, place, latitude, longitude, status, archived, created_at, updated_at, revision, summary, draft, thumb) "
            "VALUES(?,?,?,?,?,?,'draft',0,?,?,1,?,?,?)",
            (new_id, owner, name, source["place"], source["latitude"], source["longitude"], now, now, source["summary"], source["draft"], source["thumb"]),
        )
        row = conn.execute(f"SELECT {_FULL_COLUMNS} FROM studio_projects WHERE id=?", (new_id,)).fetchone()
    return _row_to_project(row, include_draft=True)


@router.delete("/{project_id}", dependencies=[Depends(same_origin)])
def delete_project(project_id: str, user=Depends(require_user)):
    owners = _visible_owners(user)
    marks = ",".join("?" * len(owners))
    with connect() as conn:
        cur = conn.execute(
            f"DELETE FROM studio_projects WHERE id=? AND owner IN ({marks}) AND archived=1",
            (project_id, *owners),
        )
        if cur.rowcount == 0:
            exists = conn.execute(
                f"SELECT 1 FROM studio_projects WHERE id=? AND owner IN ({marks})",
                (project_id, *owners),
            ).fetchone()
            if exists is None:
                raise HTTPException(404, "Không tìm thấy dự án.")
            raise HTTPException(409, "Cần cất dự án vào kho lưu trữ trước khi xóa hẳn.")
    return {"ok": True, "id": project_id}
