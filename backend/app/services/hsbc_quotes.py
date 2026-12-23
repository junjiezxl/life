"""Fetch latest / premarket US stock quotes from Yahoo Finance chart API."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional
from zoneinfo import ZoneInfo

import httpx

from .proxy_service import build_httpx_kwargs

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; LifeHub/1.0; +https://github.com/junjiezxl/life)",
    "Accept": "application/json",
}


def _session_from_timestamps(meta: Dict[str, Any], ts: Optional[int]) -> str:
    if not ts:
        return "regular"
    periods = meta.get("currentTradingPeriod") or {}
    pre = periods.get("pre") or {}
    post = periods.get("post") or {}
    regular = periods.get("regular") or {}
    if pre.get("start") and pre.get("end") and pre["start"] <= ts < pre["end"]:
        return "pre"
    if post.get("start") and post.get("end") and post["start"] <= ts <= post["end"]:
        return "post"
    if regular.get("start") and regular.get("end") and regular["start"] <= ts <= regular["end"]:
        return "regular"
    # Before regular open on a session day, treat as premarket.
    if regular.get("start") and ts < regular["start"]:
        return "pre"
    return "regular"


def parse_yahoo_chart(symbol: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    result = ((payload or {}).get("chart") or {}).get("result") or []
    if not result:
        return None
    node = result[0] or {}
    meta = node.get("meta") or {}
    timestamps = node.get("timestamp") or []
    closes = (((node.get("indicators") or {}).get("quote") or [{}])[0] or {}).get("close") or []

    last_price = None
    last_ts = None
    for ts, close in zip(timestamps, closes):
        if close is None:
            continue
        last_price = float(close)
        last_ts = int(ts)

    regular = meta.get("regularMarketPrice")
    if last_price is None and regular is not None:
        last_price = float(regular)
        last_ts = int(meta.get("regularMarketTime") or 0) or None
    if last_price is None:
        return None

    session = _session_from_timestamps(meta, last_ts)
    # During premarket the 1-minute includePrePost series is the live print.
    if session == "pre" and last_price is not None:
        price = last_price
    elif session == "regular" and regular is not None:
        price = float(regular)
        last_ts = int(meta.get("regularMarketTime") or last_ts or 0) or last_ts
    else:
        price = last_price

    quote_time = ""
    if last_ts:
        quote_time = datetime.fromtimestamp(int(last_ts), tz=timezone.utc).astimezone(SHANGHAI_TZ).isoformat(timespec="seconds")

    prev_close = meta.get("previousClose")
    if prev_close is None:
        prev_close = meta.get("chartPreviousClose")

    return {
        "symbol": symbol.upper(),
        "price": round(float(price), 4),
        "prev_close": round(float(prev_close), 4) if prev_close is not None else None,
        "regular_price": round(float(regular), 4) if regular is not None else None,
        "session": session,
        "quote_time": quote_time,
        "currency": meta.get("currency") or "USD",
        "source": "yahoo",
    }


async def fetch_quote(symbol: str) -> Optional[Dict[str, Any]]:
    url = YAHOO_CHART.format(symbol=symbol.upper())
    params = {"interval": "1m", "range": "1d", "includePrePost": "true"}
    kwargs = build_httpx_kwargs(12.0, headers=_HEADERS)
    async with httpx.AsyncClient(**kwargs) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        return parse_yahoo_chart(symbol, resp.json())


async def fetch_quotes(symbols: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    unique: List[str] = []
    for raw in symbols:
        sym = (raw or "").strip().upper()
        if sym and sym not in unique:
            unique.append(sym)
    if not unique:
        return out
    kwargs = build_httpx_kwargs(12.0, headers=_HEADERS)
    async with httpx.AsyncClient(**kwargs) as client:
        for sym in unique:
            try:
                resp = await client.get(
                    YAHOO_CHART.format(symbol=sym),
                    params={"interval": "1m", "range": "1d", "includePrePost": "true"},
                )
                resp.raise_for_status()
                parsed = parse_yahoo_chart(sym, resp.json())
                if parsed:
                    out[sym] = parsed
            except Exception:
                continue
    return out
