"""Format and dispatch HSBC grid Bark notifications via the existing push service."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..db import get_all_settings
from .bark_service import send_bark_push


def _usd(value: Optional[float], signed: bool = False) -> str:
    if value is None:
        return "—"
    num = float(value)
    if signed:
        sign = "+" if num > 0 else ""
        return f"{sign}{num:.2f}"
    return f"{num:.2f}"


def format_hsbc_bark_message(
    dashboard: Dict[str, Any],
    *,
    new_fills: Optional[List[Dict[str, Any]]] = None,
    test: bool = False,
) -> Dict[str, str]:
    summary = dashboard.get("summary") or {}
    fills = new_fills if new_fills is not None else (dashboard.get("new_fills") or [])
    recs = dashboard.get("recommendations") or dashboard.get("grid") or []

    title = "汇丰美股网格 · 测试推送" if test else "汇丰美股网格 · 晚间简报"
    lines: List[str] = []

    if fills:
        lines.append("新成交：")
        for fill in fills[:6]:
            side = "买入" if fill.get("side") == "buy" else "卖出"
            lines.append(
                f"{fill.get('symbol')} {side} {fill.get('quantity'):g}股 @ {_usd(fill.get('price'))}"
                f"（{fill.get('order_id')}）"
            )
        if len(fills) > 6:
            lines.append(f"另有 {len(fills) - 6} 笔新成交")
    else:
        lines.append("新成交：无")

    lines.append(
        "持仓市值 ${mv} · 成本 ${cost} · 浮盈亏 {upnl} · 累计已实现 {rpnl}".format(
            mv=_usd(summary.get("market_value")),
            cost=_usd(summary.get("cost_basis")),
            upnl=_usd(summary.get("unrealized_pnl"), signed=True),
            rpnl=_usd(summary.get("realized_pnl"), signed=True),
        )
    )

    advice_lines: List[str] = []
    for row in recs:
        action = row.get("action") or ""
        symbol = row.get("symbol") or ""
        qty = row.get("shares_per_level") or 1
        if action == "buy" and row.get("next_buy") is not None:
            advice_lines.append(f"{symbol} 关注买入 {qty:g}股 @ {float(row['next_buy']):.2f}")
        elif action in ("sell", "watch_sell") and row.get("next_sell") is not None:
            verb = "关注卖出" if action == "sell" else "可挂卖"
            advice_lines.append(f"{symbol} {verb} {qty:g}股 @ {float(row['next_sell']):.2f}")
        elif action == "paused":
            advice_lines.append(f"{symbol} 网格已暂停")
        else:
            buy = f"买 {float(row['next_buy']):.2f}" if row.get("next_buy") is not None else ""
            sell = f"卖 {float(row['next_sell']):.2f}" if row.get("next_sell") is not None else ""
            levels = " / ".join(x for x in (buy, sell) if x)
            closed = "已平仓，" if row.get("closed") else ""
            advice_lines.append(f"{symbol} {closed}观望" + (f"（{levels}）" if levels else ""))

    if advice_lines:
        lines.append("今晚建议：")
        lines.extend(advice_lines)

    body = "\n".join(lines).strip()
    if len(body) > 500:
        body = body[:497] + "..."
    return {"title": title, "body": body}


async def send_hsbc_bark_notification(
    dashboard: Dict[str, Any],
    *,
    new_fills: Optional[List[Dict[str, Any]]] = None,
    test: bool = False,
    force: bool = False,
) -> Dict[str, Any]:
    settings = get_all_settings()
    msg = format_hsbc_bark_message(dashboard, new_fills=new_fills, test=test)
    result = await send_bark_push(
        title=msg["title"],
        body=msg["body"],
        settings=settings,
        priority="high" if (new_fills or test) else "medium",
        group=settings.get("bark_group") or "LifeHub",
        force=force or test,
        source="hsbc_grid_test" if test else "hsbc_grid",
    )
    result["title"] = msg["title"]
    result["body"] = msg["body"]
    return result
