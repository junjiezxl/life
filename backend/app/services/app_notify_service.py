"""HarmonyOS app pairing, device registry, inbox, and push fan-out.

Bark delivery stays in bark_service. This module records inbox history and
sends Huawei Push Kit when a notification is actually attempted.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Any, Dict, List, Optional

from ..db import get_all_settings, get_conn, now_iso
from .huawei_push_service import resolve_huawei_credentials, send_huawei_message

logger = logging.getLogger(__name__)


def app_token_matches(presented: str) -> bool:
    raw = (presented or "").strip()
    if not raw or len(raw) > 512:
        return False
    settings = get_all_settings()
    stored_hash = (settings.get("app_api_token_hash") or "").strip().lower()
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    if stored_hash:
        try:
            return hmac.compare_digest(digest, stored_hash)
        except Exception:
            return False
    stored = (settings.get("app_api_token") or "").strip()
    if not stored:
        return False
    try:
        return hmac.compare_digest(raw, stored)
    except Exception:
        return False


def count_app_devices() -> int:
    try:
        with get_conn() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM app_devices").fetchone()[0])
    except Exception:
        return 0


def huawei_channel_ready(settings: Dict[str, str]) -> bool:
    if settings.get("huawei_push_enabled", "0") != "1":
        return False
    creds, _err = resolve_huawei_credentials(settings)
    if not creds:
        return False
    return count_app_devices() > 0


def list_push_tokens() -> List[str]:
    try:
        with get_conn() as conn:
            rows = conn.execute("SELECT push_token FROM app_devices ORDER BY id ASC").fetchall()
    except Exception:
        return []
    tokens: List[str] = []
    seen = set()
    for row in rows:
        token = (row["push_token"] or "").strip()
        if token and token not in seen:
            seen.add(token)
            tokens.append(token)
    return tokens


def upsert_device(push_token: str, device_name: str) -> str:
    token = (push_token or "").strip()
    if not token:
        raise ValueError("push_token 不能为空")
    if len(token) > 4096:
        raise ValueError("push_token 过长")
    name = (device_name or "").strip()[:120]
    ts = now_iso()
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO app_devices (push_token, device_name, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(push_token) DO UPDATE SET
                device_name = excluded.device_name,
                updated_at = excluded.updated_at""",
            (token, name, ts, ts),
        )
        row = conn.execute("SELECT id FROM app_devices WHERE push_token = ?", (token,)).fetchone()
    return str(row["id"])


def _coerce_reminder_id(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def insert_inbox(
    title: str,
    body: str,
    group: str,
    source: str,
    reminder_id: Optional[int],
) -> None:
    ts = now_iso()
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO app_inbox (title, body, group_name, source, reminder_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (
                (title or "").strip()[:300] or "LifeHub",
                (body or "").strip()[:2000],
                (group or "").strip()[:80] or "LifeHub",
                (source or "").strip()[:40] or "push",
                _coerce_reminder_id(reminder_id),
                ts,
            ),
        )


def list_inbox(limit: int = 100) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit or 100), 500))
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT id, title, body, group_name, source, reminder_id, created_at
            FROM app_inbox ORDER BY created_at DESC, id DESC LIMIT ?""",
            (safe_limit,),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "title": row["title"],
            "body": row["body"],
            "group": row["group_name"],
            "created_at": row["created_at"],
            "source": row["source"],
            "reminder_id": row["reminder_id"],
        }
        for row in rows
    ]


def classify_stocks_state(overview: Dict[str, Any]) -> str:
    """Distinguish unconfigured, sync failure, and an empty book.

    Positions and errors already present on the overview are left untouched.
    """
    summary = overview.get("summary") or {}
    sync = overview.get("sync_status") or {}
    gateway = overview.get("gateway_status") or {}
    configured = bool(summary.get("configured"))
    positions = overview.get("positions") or []
    has_book = bool(
        positions
        or summary.get("latest_report_date")
        or overview.get("trades")
        or overview.get("daily_equity")
        or overview.get("accounts")
    )
    flex_failed = bool(sync.get("last_error")) or str(sync.get("phase") or "") == "error"
    gateway_failed = str(gateway.get("phase") or "") == "error" and bool(gateway.get("last_error"))
    if not configured and not has_book:
        return "unconfigured"
    if flex_failed or (gateway_failed and not has_book):
        return "sync_error"
    if not configured:
        return "ok" if has_book else "unconfigured"
    if not has_book:
        return "empty"
    return "ok"


async def apply_harmony_fanout(
    bark_res: Dict[str, Any],
    *,
    title: str,
    body: str,
    settings: Dict[str, str],
    group: str,
    source: str,
    reminder_id: Optional[int],
    huawei_test_message: bool,
    force_huawei: bool,
) -> Dict[str, Any]:
    """Persist inbox and send Huawei without changing a Bark-only result."""
    bark_disabled = bool(bark_res.get("skipped")) and bark_res.get("message") == "消息推送未开启"
    huawei_enabled = settings.get("huawei_push_enabled", "0") == "1"
    if bark_disabled and not huawei_enabled and not force_huawei:
        return bark_res

    huawei_res: Optional[Dict[str, Any]] = None
    if huawei_enabled:
        huawei_res = await send_huawei_message(
            settings,
            list_push_tokens(),
            title,
            body,
            test_message=huawei_test_message,
        )
    elif force_huawei:
        huawei_res = {"ok": False, "skipped": True, "message": "华为推送未开启"}

    delivered = bool(bark_res.get("ok")) or bool(huawei_res and huawei_res.get("ok"))
    if delivered or force_huawei:
        try:
            clean_source = (source or "").strip() or (group or "").strip() or "push"
            insert_inbox(title, body, group, clean_source, reminder_id)
        except Exception:
            logger.warning("Failed to store app inbox row")

    if huawei_res is None:
        return bark_res
    return _merge_push_result(bark_res, huawei_res)


def _merge_push_result(bark: Dict[str, Any], huawei: Dict[str, Any]) -> Dict[str, Any]:
    ok = bool(bark.get("ok") or huawei.get("ok"))
    messages: List[str] = []
    bark_msg = str(bark.get("message") or "").strip()
    huawei_msg = str(huawei.get("message") or "").strip()
    if bark_msg and (bark.get("ok") or not bark.get("skipped")):
        messages.append(bark_msg)
    if huawei_msg:
        messages.append(huawei_msg)
    channels = list(bark.get("channels") or [])
    if huawei_msg:
        channels.append(huawei_msg)
    return {
        "ok": ok,
        "message": "；".join(messages) if messages else bark_msg or huawei_msg,
        "channels": channels,
    }
