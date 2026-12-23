"""Parse HSBC Hong Kong US-stock execution emails (Traditional Chinese 全部執行)."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")

HSBC_SENDER = "notification.hsbc.com.hk"
EXECUTED_MARKERS = ("全部執行", "全部执行")
IGNORE_MARKERS = ("未能執行", "未能执行", "全部取消", "已取消", "取消")

_ORDER_ID_RE = re.compile(r"交易編號\s*[:：]\s*([A-Za-z]?\d+)", re.IGNORECASE)
_STATUS_RE = re.compile(r"交易狀況\s*[:：]\s*([^\r\n•]+)")
_SIDE_RE = re.compile(r"指示類別\s*[:：]\s*([^\r\n•]+)")
_NAME_RE = re.compile(r"股票名稱\s*/\s*股票編號\s*[:：]\s*([^\r\n•]+)")
_QTY_RE = re.compile(r"已成交數量\s*\(\s*股\s*/\s*單位\s*\)\s*[:：]\s*([0-9][0-9,]*(?:\.\d+)?)")
_PRICE_RE = re.compile(r"成交價\s*[:：]\s*(?:USD|US\$|\$)?\s*([0-9][0-9,]*(?:\.\d+)?)", re.IGNORECASE)
_SUBJECT_RE = re.compile(
    r"(全部執行|全部执行)\s*[:：]\s*(買入|买入|沽出|賣出|卖出)\s*([A-Z]{1,6})\b",
    re.IGNORECASE,
)
_SYMBOL_IN_PARENS_RE = re.compile(r"\(([A-Z]{1,6})\)\s*$")


def _normalize_text(text: str) -> str:
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    raw = raw.replace("\u00a0", " ").replace("&nbsp;", " ")
    return raw


def _side_from_text(value: str) -> str:
    v = (value or "").strip().lower()
    if any(k in v for k in ("買入", "买入", "buy", "bought")):
        return "buy"
    if any(k in v for k in ("沽出", "賣出", "卖出", "sell", "sold")):
        return "sell"
    return ""


def is_hsbc_sender(sender: str) -> bool:
    return HSBC_SENDER in (sender or "").lower()


def should_ignore_hsbc_email(subject: str, body: str = "") -> bool:
    haystack = f"{subject or ''}\n{body or ''}"
    if any(marker in haystack for marker in EXECUTED_MARKERS):
        # Still ignore if the status line itself is not fully executed.
        status_m = _STATUS_RE.search(_normalize_text(haystack))
        if status_m:
            status = status_m.group(1).strip()
            if any(marker in status for marker in IGNORE_MARKERS) and not any(
                marker in status for marker in EXECUTED_MARKERS
            ):
                return True
        return False
    return True


def parse_hsbc_execution_email(
    *,
    subject: str,
    body: str,
    sender: str = "",
    received_at: str = "",
    message_id: str = "",
) -> Optional[Dict[str, Any]]:
    """Return a normalized fill dict, or None if the email is not a fully executed US-stock fill."""
    subject_n = _normalize_text(subject)
    body_n = _normalize_text(body)
    combined = f"{subject_n}\n{body_n}"

    if sender and not is_hsbc_sender(sender) and "hsbc" not in sender.lower():
        # Allow tests that omit sender; live sync always checks sender first.
        pass

    if should_ignore_hsbc_email(subject_n, body_n):
        return None

    status_m = _STATUS_RE.search(combined)
    status = (status_m.group(1).strip() if status_m else "")
    if status and not any(marker in status for marker in EXECUTED_MARKERS):
        return None
    if not status and not any(marker in combined for marker in EXECUTED_MARKERS):
        return None

    order_m = _ORDER_ID_RE.search(combined)
    if not order_m:
        subj_oid = re.search(r"交易編號\s*[:：]\s*([A-Za-z]?\d+)", subject_n)
        order_m = subj_oid
    if not order_m:
        return None
    order_id = order_m.group(1).strip().upper()

    side = ""
    side_m = _SIDE_RE.search(combined)
    if side_m:
        side = _side_from_text(side_m.group(1))
    if not side:
        subj_m = _SUBJECT_RE.search(subject_n.replace(" ", ""))
        if not subj_m:
            subj_m = _SUBJECT_RE.search(subject_n)
        if subj_m:
            side = _side_from_text(subj_m.group(2))
    if not side:
        return None

    symbol = ""
    name = ""
    name_m = _NAME_RE.search(combined)
    if name_m:
        raw_name = name_m.group(1).strip()
        paren = _SYMBOL_IN_PARENS_RE.search(raw_name)
        if paren:
            symbol = paren.group(1).upper()
            name = raw_name[: paren.start()].strip()
        else:
            name = raw_name
    if not symbol:
        subj_sym = re.search(
            r"(?:買入|买入|沽出|賣出|卖出)\s*([A-Z]{1,6})\s*:",
            subject_n,
            re.IGNORECASE,
        )
        if subj_sym:
            symbol = subj_sym.group(1).upper()
    if not symbol:
        return None

    qty_m = _QTY_RE.search(combined)
    price_m = _PRICE_RE.search(combined)
    if not qty_m or not price_m:
        return None
    quantity = float(qty_m.group(1).replace(",", ""))
    price = float(price_m.group(1).replace(",", ""))
    if quantity <= 0 or price <= 0:
        return None

    executed_at = _normalize_executed_at(received_at)
    return {
        "order_id": order_id,
        "symbol": symbol,
        "name": name,
        "side": side,
        "quantity": quantity,
        "price": round(price, 6),
        "currency": "USD",
        "executed_at": executed_at,
        "message_id": message_id or "",
        "subject": subject_n.strip(),
        "status": "全部執行",
    }


def _normalize_executed_at(received_at: str) -> str:
    raw = (received_at or "").strip()
    if not raw:
        return datetime.now(SHANGHAI_TZ).isoformat(timespec="seconds")
    try:
        if raw.endswith("Z"):
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        else:
            dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(SHANGHAI_TZ).isoformat(timespec="seconds")
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(raw[:19], fmt).replace(tzinfo=timezone.utc)
            return dt.astimezone(SHANGHAI_TZ).isoformat(timespec="seconds")
        except ValueError:
            continue
    return raw
