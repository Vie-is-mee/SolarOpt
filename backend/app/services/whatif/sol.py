"""Long-running streaming chat client and PII redactor for the 'Nếu mà' what-if brain."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
import re
import sqlite3
import time
from typing import Any
from urllib.parse import quote

import requests

from app.database import connect
from app.services.advisor.llm import LLMError

logger = logging.getLogger(__name__)

DEFAULT_DAILY_CALLS = 15
DEFAULT_READ_TIMEOUT_S = 240.0
# The read timeout restarts with every byte, so a gateway sending keep-alives could hold the single worker forever.
# Measured 339s with good output on a complex house; 240s cut it off, so allow 420s.
DEFAULT_TOTAL_TIMEOUT_S = 420.0
DEFAULT_REASONING_EFFORT = "high"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
VN_TZ = timezone(timedelta(hours=7))

# PII redaction patterns (order matters: EVN code and 12-digit CCCD before 10-11 digit phone numbers).
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_EVN_CODE_RE = re.compile(r"(?<![A-Za-z0-9])P[ABCDEHKMNP]\d{5,15}(?![A-Za-z0-9])", re.IGNORECASE)
_LABELED_CCCD_RE = re.compile(
    r"(?i)\b(cccd|cmnd|căn\s*cước(?:\s*công\s*dân)?)\s*([:#-]?)\s*\d(?:[ .\-]?\d){8,11}(?!\d)"
)
_BARE_CCCD_RE = re.compile(r"(?<![\d.,])0\d(?:[ \-]?\d){10}(?!\d)")
_PHONE_INTL_MOBILE_RE = re.compile(
    r"(?<![\d.,])(?:\(\+84\)[ .\-]?|\+84[ .\-]?)[35789](?:[ .\-]?\d){8}(?![\d:])"
)
_PHONE_LOCAL_MOBILE_RE = re.compile(
    r"(?<![\d.,])0[35789](?:\d{8}|\d[ .\-]\d{3}[ .\-]\d{4}|\d[ .\-]\d{4}[ .\-]\d{3}|\d\d[ .\-]\d{3}[ .\-]\d{3}|\d[ .\-]\d{7}|\d\d[ .\-]\d{6})(?![\d:])"
)
_PHONE_MOBILE_84_RE = re.compile(r"(?<![\d.,])84[35789]\d{8}(?!\d)")
_PHONE_INTL_LANDLINE_RE = re.compile(
    r"(?<![\d.,])(?:\(\+84\)[ .\-]?|\+84[ .\-]?)2(?:[ .\-]?\d){9}(?![\d:])"
)
_PHONE_LOCAL_LANDLINE_RE = re.compile(
    r"(?<![\d.,])02(?:\d{9}|\d[ .\-]\d{4}[ .\-]\d{4}|\d[ .\-]\d{3}[ .\-]\d{5}|\d\d[ .\-]\d{3}[ .\-]\d{4}|\d\d[ .\-]\d{4}[ .\-]\d{3}|\d[ .\-]\d{8}|\d\d[ .\-]\d{7})(?![\d:])"
)
_PHONE_LANDLINE_84_RE = re.compile(r"(?<![\d.,])842\d{9}(?!\d)")
_BEARER_RE = re.compile(r"(?i)(Bearer\s+)[^\s,;\"']+")
_SK_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b")


def redact(text: str) -> str:
    """Mask Vietnamese phone numbers, emails, CCCD IDs and EVN customer codes without harming measurements or money."""
    if not text:
        return text
    out = _EMAIL_RE.sub("[EMAIL]", text)
    out = _EVN_CODE_RE.sub("[MA_KH]", out)
    out = _LABELED_CCCD_RE.sub(r"\1\2 [CCCD]", out)
    out = _BARE_CCCD_RE.sub("[CCCD]", out)
    out = _PHONE_INTL_MOBILE_RE.sub("[SDT]", out)
    out = _PHONE_LOCAL_MOBILE_RE.sub("[SDT]", out)
    out = _PHONE_MOBILE_84_RE.sub("[SDT]", out)
    out = _PHONE_INTL_LANDLINE_RE.sub("[SDT]", out)
    out = _PHONE_LOCAL_LANDLINE_RE.sub("[SDT]", out)
    out = _PHONE_LANDLINE_84_RE.sub("[SDT]", out)
    return out


def _now() -> datetime:
    """Current Vietnam time; isolated for deterministic tests."""
    return datetime.now(VN_TZ)


def quota_day(now: datetime | None = None) -> str:
    """Quota day key (YYYY-MM-DD) rolling over at 23:00 Vietnam time (UTC+7)."""
    current = now if now is not None else _now()
    vn_dt = current.replace(tzinfo=VN_TZ) if current.tzinfo is None else current.astimezone(VN_TZ)
    return (vn_dt + timedelta(hours=1)).date().isoformat()


def daily_call_limit() -> int:
    """Configured daily call cap from WHATIF_DAILY_CALLS (default 15)."""
    raw = os.getenv("WHATIF_DAILY_CALLS", "").strip()
    if not raw:
        return DEFAULT_DAILY_CALLS
    try:
        return max(0, int(raw))
    except ValueError:
        return DEFAULT_DAILY_CALLS


def used_calls_today(now: datetime | None = None) -> int:
    """Read-only count of what-if AI calls already used for the current quota day."""
    day = quota_day(now)
    try:
        with connect() as conn:
            row = conn.execute("SELECT calls FROM whatif_daily_calls WHERE day = ?", (day,)).fetchone()
            return int(row[0]) if row else 0
    except sqlite3.OperationalError:
        return 0


def remaining_runs_today(limit: int | None = None, now: datetime | None = None) -> int:
    """Read-only count of full 2-call AI runs left today; never mutates the table."""
    cap = daily_call_limit() if limit is None else max(0, int(limit))
    return max(0, cap - used_calls_today(now)) // 2


def reserve_daily_call(limit: int | None = None, now: datetime | None = None) -> int:
    """Atomically reserve one call slot in SQLite before sending; raises LLMError when the daily cap is reached."""
    cap = daily_call_limit() if limit is None else max(0, int(limit))
    day = quota_day(now)
    with connect() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS whatif_daily_calls ("
            "day TEXT PRIMARY KEY, "
            "calls INTEGER NOT NULL DEFAULT 0)"
        )
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT OR IGNORE INTO whatif_daily_calls(day, calls) VALUES(?, 0)", (day,))
        cur = conn.execute(
            "UPDATE whatif_daily_calls SET calls = calls + 1 WHERE day = ? AND calls < ?",
            (day, cap),
        )
        if cur.rowcount != 1:
            raise LLMError(
                f"Đã hết hạn mức {cap} lượt gọi AI mỗi ngày cho tính năng 'Nếu mà' "
                "(mở lại lúc 23:00 giờ Việt Nam)."
            )
        row = conn.execute("SELECT calls FROM whatif_daily_calls WHERE day = ?", (day,)).fetchone()
        return int(row[0]) if row else cap


def _scrub_key(message: str, key: str) -> str:
    """Ensure API credentials can never appear in error messages."""
    clean = str(message or "")
    if key:
        clean = clean.replace(key, "[KEY]")
        encoded = quote(key, safe="")
        if encoded and encoded != key:
            clean = clean.replace(encoded, "[KEY]")
    clean = _BEARER_RE.sub(r"\1[KEY]", clean)
    clean = _SK_KEY_RE.sub("[KEY]", clean)
    return clean


def _is_usage_option_error(body: str) -> bool:
    low = (body or "").lower()
    return "stream_option" in low or "include_usage" in low


def _merge_tool_call_delta(store: dict[int, dict[str, Any]], delta_calls: list[dict[str, Any]]) -> None:
    for pos, tc in enumerate(delta_calls):
        if not isinstance(tc, dict):
            continue
        idx = tc.get("index", pos)
        entry = store.setdefault(
            idx,
            {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
        )
        if tc.get("id"):
            entry["id"] = str(tc["id"])
        if tc.get("type"):
            entry["type"] = str(tc["type"])
        fn = tc.get("function")
        if isinstance(fn, dict):
            if fn.get("name"):
                entry["function"]["name"] += str(fn["name"])
            if fn.get("arguments"):
                entry["function"]["arguments"] += str(fn["arguments"])


class SolClient:
    """Streaming OpenAI-compatible client for long-reasoning what-if calls with a shared SQLite daily cap."""

    def __init__(
        self,
        base: str,
        key: str,
        model: str,
        *,
        reasoning_effort: str = DEFAULT_REASONING_EFFORT,
        read_timeout: float = DEFAULT_READ_TIMEOUT_S,
        total_timeout: float = DEFAULT_TOTAL_TIMEOUT_S,
        daily_calls: int | None = None,
    ):
        self.url = base.rstrip("/") + "/chat/completions"
        self.key = key
        self.model = model
        self.reasoning_effort = reasoning_effort
        self.read_timeout = float(read_timeout)
        self.total_timeout = float(total_timeout)
        self.daily_calls = daily_calls
        self._include_usage = True
        self.last_usage: dict[str, Any] | None = None
        self.usages: list[dict[str, Any]] = []

    def chat(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        json_mode: bool = False,
    ) -> dict:
        """Send one streaming chat request and assemble the assistant message."""
        return self._send(messages, tools=tools, json_mode=json_mode, include_usage=self._include_usage)

    def _send(
        self,
        messages: list[dict],
        *,
        tools: list[dict] | None,
        json_mode: bool,
        include_usage: bool,
        retry: bool = True,
    ) -> dict:
        reserve_daily_call(limit=self.daily_calls)
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": True,
        }
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        if include_usage:
            body["stream_options"] = {"include_usage": True}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        headers = {
            "Accept": "text/event-stream",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        }
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"

        deadline = time.monotonic() + self.total_timeout
        try:
            response = requests.post(
                self.url,
                json=body,
                headers=headers,
                timeout=(15, self.read_timeout),
                stream=True,
            )
        except requests.RequestException as exc:
            # Dropped before any answer: worth one more try. A timeout is not, it may still be working.
            if retry and isinstance(exc, requests.ConnectionError) and not isinstance(exc, requests.Timeout):
                return self._send(messages, tools=tools, json_mode=json_mode, include_usage=include_usage, retry=False)
            detail = _scrub_key(exc.__class__.__name__, self.key)
            raise LLMError(f"không kết nối được tới máy chủ AI ({detail})") from None

        try:
            if response.status_code == 400 and include_usage and _is_usage_option_error(response.text):
                self._include_usage = False
                response.close()
                # Count this retry call too: _send reserves another slot before posting.
                return self._send(messages, tools=tools, json_mode=json_mode, include_usage=False)
            if response.status_code == 429:
                raise LLMError("máy chủ AI đang giới hạn số lượt gọi (429)")
            if not response.ok:
                snippet = _scrub_key(response.text[:200], self.key)
                raise LLMError(f"lỗi {response.status_code}: {snippet}")

            content_type = (response.headers.get("content-type") or "").lower()
            if "application/json" in content_type and "text/event-stream" not in content_type:
                return self._parse_json_response(response)
            return self._read_sse(response, deadline)
        except LLMError:
            raise
        except requests.RequestException as exc:
            detail = _scrub_key(exc.__class__.__name__, self.key)
            raise LLMError(f"mất kết nối khi đọc phản hồi AI ({detail})") from None
        finally:
            response.close()

    def _record_usage(self, usage: dict[str, Any] | None) -> None:
        if isinstance(usage, dict) and usage:
            self.last_usage = usage
            self.usages.append(usage)
            logger.info("whatif.sol usage model=%s usage=%s", self.model, usage)

    def _parse_json_response(self, response: requests.Response) -> dict:
        try:
            data = response.json()
            if isinstance(data, dict) and data.get("error"):
                err = data["error"]
                msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                raise LLMError(_scrub_key(msg[:200], self.key))
            self._record_usage(data.get("usage"))
            message = data["choices"][0]["message"]
        except LLMError:
            raise
        except (KeyError, IndexError, TypeError, ValueError):
            raise LLMError("phản hồi AI không đúng định dạng") from None
        out: dict[str, Any] = {
            "content": message.get("content") or "",
            "tool_calls": message.get("tool_calls") or [],
        }
        if isinstance(data.get("usage"), dict) and data["usage"]:
            out["usage"] = data["usage"]
        return out

    def _read_sse(self, response: requests.Response, deadline: float) -> dict:
        parts: list[str] = []
        tool_store: dict[int, dict[str, Any]] = {}
        usage: dict[str, Any] | None = None
        for raw_line in response.iter_lines(chunk_size=1, decode_unicode=False):  # 512 would hold short keep-alives back
            if time.monotonic() > deadline:
                raise LLMError(f"AI trả lời quá {self.total_timeout:.0f} giây nên đã ngừng chờ")
            if not raw_line:
                continue
            line = (
                raw_line.decode("utf-8", errors="replace")
                if isinstance(raw_line, (bytes, bytearray))
                else str(raw_line)
            ).strip()
            if not line or line.startswith(":") or not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                chunk = json.loads(payload)
            except ValueError:
                continue
            if not isinstance(chunk, dict):
                continue
            if chunk.get("error"):
                err = chunk["error"]
                msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                raise LLMError(_scrub_key(msg[:200], self.key))
            if isinstance(chunk.get("usage"), dict):
                usage = chunk["usage"]
            choices = chunk.get("choices") or []
            if not choices or not isinstance(choices[0], dict):
                continue
            delta = choices[0].get("delta") or {}
            if not isinstance(delta, dict):
                continue
            piece = delta.get("content")
            if isinstance(piece, str):
                parts.append(piece)
            if isinstance(delta.get("tool_calls"), list):
                _merge_tool_call_delta(tool_store, delta["tool_calls"])

        self._record_usage(usage)
        tool_calls = [tool_store[idx] for idx in sorted(tool_store)]
        out: dict[str, Any] = {"content": "".join(parts), "tool_calls": tool_calls}
        if usage is not None:
            out["usage"] = usage
        return out


def sol_client() -> SolClient | None:
    """Create a SolClient from WHATIF_BASE_URL, WHATIF_API_KEY and WHATIF_MODEL, or None when incomplete."""
    base = os.getenv("WHATIF_BASE_URL", "").strip()
    key = os.getenv("WHATIF_API_KEY", "").strip()
    model = os.getenv("WHATIF_MODEL", "").strip()
    if not (base and key and model):
        return None
    effort = os.getenv("WHATIF_REASONING_EFFORT", DEFAULT_REASONING_EFFORT).strip() or DEFAULT_REASONING_EFFORT
    return SolClient(base, key, model, reasoning_effort=effort)
