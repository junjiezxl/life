"""FIFO lot accounting for HSBC US-stock fills. Fees are excluded."""
from __future__ import annotations

from collections import defaultdict, deque
from copy import deepcopy
from typing import Any, Deque, Dict, Iterable, List, Optional, Tuple


def _round_money(value: float) -> float:
    return round(float(value) + 0.0, 4)


def compute_fifo_ledger(trades: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    ordered = sorted(
        list(trades),
        key=lambda t: (str(t.get("executed_at") or ""), str(t.get("order_id") or "")),
    )
    lots: Dict[str, Deque[Dict[str, Any]]] = defaultdict(deque)
    annotated: List[Dict[str, Any]] = []
    realized_total = 0.0
    realized_by_symbol: Dict[str, float] = defaultdict(float)

    for raw in ordered:
        trade = dict(raw)
        symbol = str(trade.get("symbol") or "").upper()
        side = str(trade.get("side") or "").lower()
        qty = float(trade.get("quantity") or 0)
        price = float(trade.get("price") or 0)
        trade["realized_pnl"] = None
        trade["matched_lots"] = []

        if side == "buy":
            lots[symbol].append(
                {
                    "quantity": qty,
                    "remaining": qty,
                    "price": price,
                    "order_id": trade.get("order_id") or "",
                    "executed_at": trade.get("executed_at") or "",
                }
            )
        elif side == "sell":
            remaining_to_sell = qty
            realized = 0.0
            matched: List[Dict[str, Any]] = []
            while remaining_to_sell > 1e-9 and lots[symbol]:
                lot = lots[symbol][0]
                take = min(remaining_to_sell, float(lot["remaining"]))
                pnl = take * (price - float(lot["price"]))
                realized += pnl
                matched.append(
                    {
                        "buy_order_id": lot.get("order_id") or "",
                        "buy_price": float(lot["price"]),
                        "quantity": take,
                        "pnl": _round_money(pnl),
                    }
                )
                lot["remaining"] = float(lot["remaining"]) - take
                remaining_to_sell -= take
                if lot["remaining"] <= 1e-9:
                    lots[symbol].popleft()
            trade["realized_pnl"] = _round_money(realized)
            trade["matched_lots"] = matched
            trade["unmatched_quantity"] = _round_money(max(0.0, remaining_to_sell))
            realized_total += realized
            realized_by_symbol[symbol] += realized
        annotated.append(trade)

    holdings: List[Dict[str, Any]] = []
    symbols = sorted(set(list(lots.keys()) + [str(t.get("symbol") or "").upper() for t in ordered]))
    for symbol in symbols:
        remaining_lots = [
            {
                "quantity": _round_money(lot["remaining"]),
                "price": float(lot["price"]),
                "order_id": lot.get("order_id") or "",
                "executed_at": lot.get("executed_at") or "",
            }
            for lot in lots.get(symbol, [])
            if float(lot["remaining"]) > 1e-9
        ]
        shares = sum(float(lot["quantity"]) for lot in remaining_lots)
        cost = sum(float(lot["quantity"]) * float(lot["price"]) for lot in remaining_lots)
        last_trade = next((t for t in reversed(annotated) if str(t.get("symbol") or "").upper() == symbol), None)
        holdings.append(
            {
                "symbol": symbol,
                "shares": _round_money(shares),
                "avg_cost": _round_money(cost / shares) if shares else None,
                "cost_basis": _round_money(cost),
                "lots": remaining_lots,
                "realized_pnl": _round_money(realized_by_symbol.get(symbol, 0.0)),
                "closed": shares <= 1e-9,
                "last_trade": deepcopy(last_trade) if last_trade else None,
            }
        )

    return {
        "trades": annotated,
        "holdings": holdings,
        "realized_pnl": _round_money(realized_total),
        "realized_by_symbol": {k: _round_money(v) for k, v in realized_by_symbol.items()},
    }


def apply_quotes_to_holdings(
    holdings: List[Dict[str, Any]],
    quotes: Dict[str, Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Optional[float]]]:
    total_cost = 0.0
    total_mv = 0.0
    total_unreal = 0.0
    quoted_cost = 0.0
    enriched: List[Dict[str, Any]] = []
    for holding in holdings:
        item = dict(holding)
        symbol = item["symbol"]
        quote = quotes.get(symbol) or {}
        price = quote.get("price")
        shares = float(item.get("shares") or 0)
        cost = float(item.get("cost_basis") or 0)
        item["quote"] = quote or None
        item["last_price"] = price
        item["prev_close"] = quote.get("prev_close")
        item["quote_time"] = quote.get("quote_time") or ""
        item["quote_session"] = quote.get("session") or ""
        if shares > 0:
            total_cost += cost
            if price is not None:
                mv = shares * float(price)
                unreal = mv - cost
                item["market_value"] = _round_money(mv)
                item["unrealized_pnl"] = _round_money(unreal)
                item["unrealized_pnl_pct"] = _round_money((unreal / cost) * 100) if cost else None
                total_mv += mv
                total_unreal += unreal
                quoted_cost += cost
            else:
                item["market_value"] = None
                item["unrealized_pnl"] = None
                item["unrealized_pnl_pct"] = None
        else:
            item["market_value"] = 0.0
            item["unrealized_pnl"] = None
            item["unrealized_pnl_pct"] = None
        enriched.append(item)

    summary = {
        "cost_basis": _round_money(total_cost),
        "market_value": _round_money(total_mv) if quoted_cost or total_mv else 0.0,
        "unrealized_pnl": _round_money(total_unreal),
        "unrealized_pnl_pct": _round_money((total_unreal / quoted_cost) * 100) if quoted_cost else None,
    }
    return enriched, summary
