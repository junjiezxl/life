"""Per-symbol US-stock grid levels and Simplified Chinese recommendations."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

DEFAULT_GRID_SETTINGS: List[Dict[str, Any]] = [
    {"symbol": "GOOG", "step": 15.0, "shares_per_level": 1.0, "active": 1},
    {"symbol": "SPYM", "step": 5.0, "shares_per_level": 1.0, "active": 1},
    {"symbol": "NVDA", "step": 15.0, "shares_per_level": 1.0, "active": 1},
    {"symbol": "IAUM", "step": 1.0, "shares_per_level": 1.0, "active": 1},
]


def _px(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    return round(float(value), 4)


def compute_grid_levels(
    holding: Dict[str, Any],
    setting: Dict[str, Any],
) -> Dict[str, Any]:
    step = float(setting.get("step") or 0)
    shares_per_level = float(setting.get("shares_per_level") or 1)
    active = int(setting.get("active") if setting.get("active") is not None else 1) == 1
    shares = float(holding.get("shares") or 0)
    lots = list(holding.get("lots") or [])
    last_trade = holding.get("last_trade") or {}
    last_price = float(last_trade.get("price") or 0) if last_trade else 0.0
    last_side = str(last_trade.get("side") or "")
    quote_price = holding.get("last_price")

    next_buy = None
    next_buy_2 = None
    next_sell = None
    next_sell_2 = None

    if step > 0 and last_price > 0:
        next_buy = _px(last_price - step)
        next_buy_2 = _px(last_price - 2 * step)
        if shares > 0:
            if last_side == "buy":
                next_sell = _px(last_price + step)
                # Further sell uses the next remaining lot below the latest buy, if present.
                cheaper = [float(lot["price"]) for lot in lots if float(lot["price"]) < last_price - 1e-9]
                if cheaper:
                    next_sell_2 = _px(max(cheaper) + step)
                else:
                    next_sell_2 = _px(last_price + 2 * step)
            else:
                oldest = float(lots[0]["price"]) if lots else last_price
                next_sell = _px(oldest + step)
                if len(lots) > 1:
                    next_sell_2 = _px(float(lots[1]["price"]) + step)
                else:
                    next_sell_2 = _px(oldest + 2 * step)

    rec = build_recommendation(
        symbol=str(holding.get("symbol") or setting.get("symbol") or ""),
        shares=shares,
        active=active,
        shares_per_level=shares_per_level,
        quote_price=quote_price,
        next_buy=next_buy,
        next_sell=next_sell,
        next_buy_2=next_buy_2,
        next_sell_2=next_sell_2,
        closed=bool(holding.get("closed")),
    )
    rec.update(
        {
            "step": step,
            "shares_per_level": shares_per_level,
            "active": active,
            "next_buy": next_buy,
            "next_buy_2": next_buy_2,
            "next_sell": next_sell,
            "next_sell_2": next_sell_2,
            "last_fill_price": last_price or None,
            "last_fill_side": last_side or None,
        }
    )
    return rec


def _dist(price: Optional[float], level: Optional[float]) -> Optional[Dict[str, float]]:
    if price is None or level is None:
        return None
    delta = float(level) - float(price)
    pct = (delta / float(price) * 100.0) if price else 0.0
    return {"delta": round(delta, 4), "pct": round(pct, 2)}


def build_recommendation(
    *,
    symbol: str,
    shares: float,
    active: bool,
    shares_per_level: float,
    quote_price: Optional[float],
    next_buy: Optional[float],
    next_sell: Optional[float],
    next_buy_2: Optional[float],
    next_sell_2: Optional[float],
    closed: bool,
) -> Dict[str, Any]:
    qty = int(shares_per_level) if float(shares_per_level).is_integer() else shares_per_level
    buy_dist = _dist(quote_price, next_buy)
    sell_dist = _dist(quote_price, next_sell)

    if not active:
        action = "paused"
        text = f"{symbol}：网格已暂停，暂不给出买卖建议。"
    elif quote_price is None:
        action = "wait"
        text = f"{symbol}：暂无报价，待行情刷新后再判断。"
    elif closed or shares <= 0:
        if next_buy is not None and quote_price <= next_buy:
            action = "buy"
            text = f"{symbol}：已平仓，现价 {quote_price:.2f} 已触及回补买档 {next_buy:.2f}，可关注买入 {qty} 股。"
        elif next_buy is not None:
            action = "wait"
            gap = abs(buy_dist["delta"]) if buy_dist else 0
            text = (
                f"{symbol}：已平仓 / 观望（现价 {quote_price:.2f}，首档回补买价 {next_buy:.2f}，"
                f"尚差 {gap:.2f}）。"
            )
        else:
            action = "wait"
            text = f"{symbol}：已平仓，不设网格。"
    elif next_buy is not None and quote_price <= next_buy:
        action = "buy"
        extra = f"下一买档 {next_buy_2:.2f}" if next_buy_2 is not None else ""
        sell_txt = f"卖档 {next_sell:.2f}" if next_sell is not None else ""
        tail = "，".join(x for x in (extra, sell_txt) if x)
        text = (
            f"{symbol}：关注买入 {qty} 股（买档 {next_buy:.2f}，现价 {quote_price:.2f} 已低于买档"
            f"{('；' + tail) if tail else ''}）。"
        )
    elif next_sell is not None and quote_price >= next_sell:
        action = "sell"
        text = (
            f"{symbol}：关注卖出 {qty} 股（卖档 {next_sell:.2f}，现价 {quote_price:.2f} 已达到/高于卖档）。"
        )
    elif next_sell is not None and sell_dist and abs(sell_dist["pct"]) <= 2.0:
        action = "watch_sell"
        text = (
            f"{symbol}：观望 / 可挂卖 {qty} 股 @ {next_sell:.2f}"
            f"（距现价 {quote_price:.2f} 仅 {sell_dist['delta']:+.2f} / {sell_dist['pct']:+.2f}%"
            f"{f'，更上一档 {next_sell_2:.2f}' if next_sell_2 is not None else ''}"
            f"{f'；下一买档 {next_buy:.2f}' if next_buy is not None else ''}）。"
        )
    else:
        action = "wait"
        buy_txt = f"回补买档 {next_buy:.2f}" if next_buy is not None else "买档未定"
        sell_txt = f"卖档 {next_sell:.2f}" if next_sell is not None else "卖档未定"
        buy_gap = f" [{buy_dist['pct']:+.2f}%]" if buy_dist else ""
        sell_gap = f" [{sell_dist['pct']:+.2f}%]" if sell_dist else ""
        text = (
            f"{symbol}：观望（现价 {quote_price:.2f} 位于{buy_txt}{buy_gap} 与{sell_txt}{sell_gap} 中间，"
            f"可双边挂单 {qty} 股）。"
        )

    return {
        "symbol": symbol,
        "action": action,
        "recommendation": text,
        "buy_distance": buy_dist,
        "sell_distance": sell_dist,
    }


def merge_grid_rows(
    holdings: List[Dict[str, Any]],
    settings: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    holding_map = {h["symbol"]: h for h in holdings}
    setting_map = {str(s["symbol"]).upper(): s for s in settings}
    symbols = []
    for s in settings:
        sym = str(s["symbol"]).upper()
        if sym not in symbols:
            symbols.append(sym)
    for h in holdings:
        if h["symbol"] not in symbols:
            symbols.append(h["symbol"])

    rows = []
    for symbol in symbols:
        holding = holding_map.get(symbol) or {
            "symbol": symbol,
            "shares": 0,
            "lots": [],
            "closed": True,
            "last_trade": None,
            "last_price": None,
        }
        setting = setting_map.get(symbol) or {
            "symbol": symbol,
            "step": 1.0,
            "shares_per_level": 1.0,
            "active": 0,
        }
        row = dict(holding)
        row.update(compute_grid_levels(holding, setting))
        rows.append(row)
    return rows
