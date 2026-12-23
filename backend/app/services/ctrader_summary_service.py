"""DST-adaptive cTrader daily session summary and per-model breakdown service."""
from __future__ import annotations

import datetime
import re
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from ..db import get_all_settings, get_conn, now_iso, update_settings
from .bark_service import has_any_push_channel, send_bark_push
from .ctrader_model_rules import SERIES_RULES_BY_CODE, resolve_ctrader_model_rule
from .ctrader_service import (
    CTRADER_MIN_START_DATE,
    get_min_order_ms,
    group_deals_into_trades,
    is_manual_order_label,
)

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
NY_TZ = ZoneInfo("America/New_York")

# Optional human-readable names for standard 4-digit sub-engine codes in order labels.
ENGINE_NAME_BY_CODE: Dict[str, str] = {code: meta["name"] for code, meta in SERIES_RULES_BY_CODE.items()}


def extract_engine_code(label: str) -> str:
    """Extract 4-digit engine code from standard labels like `zs100301`, `cs140201`, `zs150101_2`."""
    lbl = (label or "").strip().lower()
    if not lbl:
        return ""
    m = re.match(r"^(?:[a-z]{2})?(\d{4})\d{2}(?:_.*)?$", lbl)
    if m:
        return m.group(1)
    m4 = re.match(r"^(?:[a-z]{2})?(\d{4})$", lbl)
    if m4:
        return m4.group(1)
    return ""


def _to_int(val: Any, default: int) -> int:
    try:
        return int(float(str(val or "").strip()))
    except (TypeError, ValueError):
        return default


def _calc_trade_group_metrics(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute trade performance stats (WR, PF, PnL, drawdowns, streaks) for a closed-trade list."""
    if not trades:
        return {
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "wr_pct": 0.0,
            "pf": 0.0,
            "net": 0.0,
            "gross": 0.0,
            "swap": 0.0,
            "comm": 0.0,
            "tr_dd": 0.0,
            "day_dd": 0.0,
            "cur_loss_streak": 0,
            "max_loss_streak": 0,
            "worst_trade": 0.0,
            "best_trade": 0.0,
            "last_trade_at": "",
        }

    ordered = sorted(
        trades,
        key=lambda t: (
            str(t.get("closed_at") or t.get("executed_at") or ""),
            int(t.get("execution_ms") or 0),
        ),
    )

    wins = 0
    losses = 0
    gross_win = 0.0
    gross_loss = 0.0
    net_sum = 0.0
    gross_sum = 0.0
    swap_sum = 0.0
    comm_sum = 0.0
    eq = 0.0
    peak = 0.0
    tr_dd = 0.0
    max_cl = 0
    cur_cl = 0
    best_t = float("-inf")
    worst_t = float("inf")
    daily_pnl: Dict[str, float] = {}

    for t in ordered:
        net = float(t.get("net_profit") or 0.0)
        net_sum += net
        gross_sum += float(t.get("gross_profit") or 0.0)
        swap_sum += float(t.get("swap") or 0.0)
        comm_sum += float(t.get("commission") or 0.0)
        if net > 0:
            wins += 1
            gross_win += net
            cur_cl = 0
        elif net < 0:
            losses += 1
            gross_loss += -net
            cur_cl += 1
            if cur_cl > max_cl:
                max_cl = cur_cl
        if net > best_t:
            best_t = net
        if net < worst_t:
            worst_t = net

        eq += net
        if eq > peak:
            peak = eq
        if (peak - eq) > tr_dd:
            tr_dd = peak - eq

        day_key = str(t.get("closed_at") or t.get("executed_at") or "")[:10]
        if day_key:
            daily_pnl[day_key] = daily_pnl.get(day_key, 0.0) + net

    d_eq = 0.0
    d_peak = 0.0
    day_dd = 0.0
    for dk in sorted(daily_pnl.keys()):
        d_eq += daily_pnl[dk]
        if d_eq > d_peak:
            d_peak = d_eq
        if (d_peak - d_eq) > day_dd:
            day_dd = d_peak - d_eq

    n = len(ordered)
    pf = (gross_win / gross_loss) if gross_loss > 1e-9 else (99.9 if gross_win > 0 else 0.0)
    last_at = str(ordered[-1].get("closed_at") or ordered[-1].get("executed_at") or "")

    return {
        "trades": n,
        "wins": wins,
        "losses": losses,
        "wr_pct": round((wins / n) * 100.0, 2),
        "pf": round(min(99.9, pf), 2),
        "net": round(net_sum, 2),
        "gross": round(gross_sum, 2),
        "swap": round(swap_sum, 2),
        "comm": round(comm_sum, 2),
        "tr_dd": round(tr_dd, 2),
        "day_dd": round(day_dd, 2),
        "cur_loss_streak": cur_cl,
        "max_loss_streak": max_cl,
        "worst_trade": round(worst_t if worst_t != float("inf") else 0.0, 2),
        "best_trade": round(best_t if best_t != float("-inf") else 0.0, 2),
        "last_trade_at": last_at,
    }


def _trade_close_ms(trade: Dict[str, Any]) -> int:
    deals = trade.get("deals") or []
    closing = [d for d in deals if int(d.get("is_closing") or 0) == 1]
    target_rows = closing or deals
    ms_vals = [int(d.get("execution_ms") or 0) for d in target_rows if int(d.get("execution_ms") or 0) > 0]
    if ms_vals:
        return max(ms_vals)
    exec_ms = int(trade.get("execution_ms") or 0)
    if exec_ms > 0:
        return exec_ms
    ts_str = str(trade.get("closed_at") or trade.get("executed_at") or "").strip()
    if ts_str:
        try:
            dt = datetime.datetime.fromisoformat(ts_str.replace("Z", "+00:00").replace(" ", "T"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=SHANGHAI_TZ)
            return int(dt.timestamp() * 1000)
        except ValueError:
            pass
    return 0


def get_trading_session_window(
    *,
    session_date: str = "",
    ref_now_bjt: Optional[datetime.datetime] = None,
    delay_min: int = 15,
    fixed_time: str = "",
    walk_back_to_trading_day: bool = True,
) -> Dict[str, Any]:
    """Compute exact NY 18:00 Open -> NY 17:00 Close session bounds adapted automatically for EDT/EST.

    In Asia/Shanghai:
    - Summer (EDT, UTC-4): Yesterday 06:00 BJT Open -> Today 05:00 BJT Close
    - Winter (EST, UTC-5): Yesterday 07:00 BJT Open -> Today 06:00 BJT Close
    """
    now_bjt = (ref_now_bjt or datetime.datetime.now(SHANGHAI_TZ)).astimezone(SHANGHAI_TZ)
    now_ny = now_bjt.astimezone(NY_TZ)

    clean_sd = (session_date or "").strip()
    if clean_sd:
        bjt_day = datetime.date.fromisoformat(clean_sd[:10])
        ny_close_date = bjt_day - datetime.timedelta(days=1)
    else:
        ny_close_date = now_ny.date() if now_ny.hour >= 17 else (now_ny.date() - datetime.timedelta(days=1))
        if walk_back_to_trading_day:
            while ny_close_date.weekday() >= 5:
                ny_close_date -= datetime.timedelta(days=1)

    ny_open_date = ny_close_date - datetime.timedelta(days=1)
    open_ny = datetime.datetime(ny_open_date.year, ny_open_date.month, ny_open_date.day, 18, 0, 0, tzinfo=NY_TZ)
    close_ny = datetime.datetime(ny_close_date.year, ny_close_date.month, ny_close_date.day, 17, 0, 0, tzinfo=NY_TZ)

    open_bjt = open_ny.astimezone(SHANGHAI_TZ)
    close_bjt = close_ny.astimezone(SHANGHAI_TZ)

    is_dst = bool(close_ny.dst() and close_ny.dst().total_seconds() != 0)
    season_short = "夏令时 EDT" if is_dst else "冬令时 EST"

    eff_delay = max(1, min(240, int(delay_min)))
    trigger_bjt = close_bjt + datetime.timedelta(minutes=eff_delay)
    clean_ft = (fixed_time or "").strip()
    m_ft = re.match(r"^(\d{1,2}):(\d{2})$", clean_ft)
    if m_ft:
        fh, fm = int(m_ft.group(1)), int(m_ft.group(2))
        if 0 <= fh <= 23 and 0 <= fm <= 59:
            trigger_bjt = close_bjt.replace(hour=fh, minute=fm, second=0, microsecond=0)

    return {
        "ny_session_date": ny_close_date.isoformat(),
        "bjt_settle_date": close_bjt.date().isoformat(),
        "is_trading_day": ny_close_date.weekday() < 5,
        "is_dst": is_dst,
        "season_short": season_short,
        "season_label": "美东夏令时 (EDT, UTC-4 · 06:00开~次日05:00收)" if is_dst else "美东冬令时 (EST, UTC-5 · 07:00开~次日06:00收)",
        "open_bjt": open_bjt.strftime("%Y-%m-%d %H:%M"),
        "close_bjt": close_bjt.strftime("%Y-%m-%d %H:%M"),
        "open_ny": open_ny.strftime("%Y-%m-%d %H:%M"),
        "close_ny": close_ny.strftime("%Y-%m-%d %H:%M"),
        "trigger_bjt": trigger_bjt.strftime("%Y-%m-%d %H:%M"),
        "open_ms": int(open_ny.timestamp() * 1000),
        "close_ms": int(close_ny.timestamp() * 1000),
        "close_ms_buffered": int(close_ny.timestamp() * 1000) + 5 * 60 * 1000,
        "trigger_ms": int(trigger_bjt.timestamp() * 1000),
    }


def compute_daily_session_summary(
    *,
    session_date: str = "",
    account_id: str = "",
    cfg: Optional[Dict[str, str]] = None,
    ref_now_bjt: Optional[datetime.datetime] = None,
    walk_back_to_trading_day: bool = True,
) -> Dict[str, Any]:
    conf = cfg or get_all_settings()
    delay_min = _to_int(conf.get("ctrader_daily_summary_delay_min"), 15)
    fixed_time = (conf.get("ctrader_daily_summary_fixed_time") or "").strip()
    win = get_trading_session_window(
        session_date=session_date,
        ref_now_bjt=ref_now_bjt,
        delay_min=delay_min,
        fixed_time=fixed_time,
        walk_back_to_trading_day=walk_back_to_trading_day,
    )

    min_ms = get_min_order_ms()
    clauses = [
        "(execution_ms >= ? OR ((execution_ms IS NULL OR execution_ms <= 0) AND executed_at >= ?))"
    ]
    params: List[Any] = [min_ms, CTRADER_MIN_START_DATE]
    if (account_id or "").strip():
        clauses.append("account_id = ?")
        params.append(account_id.strip())
    sql = "SELECT * FROM ctrader_deals WHERE " + " AND ".join(clauses) + " ORDER BY executed_at ASC, execution_ms ASC"

    with get_conn() as conn:
        raw_deals = [dict(r) for r in conn.execute(sql, params).fetchall()]
        acct_rows = [
            str(r["account_id"])
            for r in conn.execute(
                "SELECT DISTINCT account_id FROM ctrader_deals WHERE account_id != '' AND (execution_ms >= ? OR ((execution_ms IS NULL OR execution_ms <= 0) AND executed_at >= ?)) ORDER BY account_id",
                (min_ms, CTRADER_MIN_START_DATE),
            ).fetchall()
        ]

    all_trades = [
        t
        for t in group_deals_into_trades(raw_deals)
        if not is_manual_order_label(str(t.get("label") or ""))
    ]
    open_trades = [t for t in all_trades if t.get("status") in ("open", "partial")]
    closed_trades = [t for t in all_trades if t.get("status") != "open"]

    eff_open_ms = max(win["open_ms"], min_ms)
    close_ms_buf = win["close_ms_buffered"]
    session_closed: List[Dict[str, Any]] = []
    for t in closed_trades:
        cms = _trade_close_ms(t)
        if eff_open_ms <= cms <= close_ms_buf:
            session_closed.append(t)

    overall = _calc_trade_group_metrics(session_closed)
    overall["total_lots"] = round(sum(float(t.get("volume") or 0) for t in session_closed), 4)

    latest_balance = 0.0
    for t in sorted(session_closed, key=_trade_close_ms, reverse=True):
        for d in reversed(t.get("deals") or []):
            bal = float(d.get("account_balance") or 0.0)
            if bal > 0:
                latest_balance = round(bal, 2)
                break
        if latest_balance > 0:
            break

    model_buckets: Dict[str, List[Dict[str, Any]]] = {}
    for t in session_closed:
        lbl = str(t.get("label") or "").strip() or "手动订单"
        model_buckets.setdefault(lbl, []).append(t)

    models_list: List[Dict[str, Any]] = []
    for lbl, mtrades in model_buckets.items():
        distinct_comments = {str(t.get("comment") or "").strip() for t in mtrades if str(t.get("comment") or "").strip()}
        single_cmt = next(iter(distinct_comments)) if len(distinct_comments) == 1 else ""
        rule = resolve_ctrader_model_rule("" if lbl == "手动订单" else lbl, single_cmt)
        code = (rule or {}).get("engine_code") or extract_engine_code(lbl)
        name_from_map = (rule or {}).get("name") or (ENGINE_NAME_BY_CODE.get(code, "") if code else "")
        display_name = name_from_map or ("手动/无标签订单" if lbl == "手动订单" else lbl)
        metrics = _calc_trade_group_metrics(mtrades)
        lots_sum = round(sum(float(t.get("volume") or 0) for t in mtrades), 4)
        models_list.append(
            {
                "label": lbl,
                "engine_code": code,
                "name": display_name,
                "total_lots": lots_sum,
                "sl_tp_rule": (rule or {}).get("sl_tp_rule", ""),
                "max_hold_rule": (rule or {}).get("max_hold_rule", ""),
                "rule_summary": (rule or {}).get("rule_summary", ""),
                **metrics,
            }
        )

    models_list.sort(key=lambda m: (-m["net"], -m["trades"], m["label"]))

    open_positions_info: List[Dict[str, Any]] = []
    for t in open_trades:
        lbl = str(t.get("label") or "").strip() or "手动订单"
        cmt = str(t.get("comment") or "").strip()
        rule = resolve_ctrader_model_rule("" if lbl == "手动订单" else lbl, cmt)
        code = (rule or {}).get("engine_code") or extract_engine_code(lbl)
        display_name = (rule or {}).get("name") or (ENGINE_NAME_BY_CODE.get(code, "") if code else "") or (
            "手动/无标签订单" if lbl == "手动订单" else lbl
        )
        open_positions_info.append(
            {
                "position_id": str(t.get("position_id") or ""),
                "symbol_name": str(t.get("symbol_name") or ""),
                "side": str(t.get("side") or ""),
                "volume": float(t.get("open_volume") or t.get("volume") or 0.0),
                "label": lbl,
                "engine_code": code,
                "name": display_name,
                "opened_at": str(t.get("opened_at") or ""),
                "sl_tp_rule": (rule or {}).get("sl_tp_rule", ""),
                "max_hold_rule": (rule or {}).get("max_hold_rule", ""),
                "rule_summary": (rule or {}).get("rule_summary", ""),
            }
        )

    return {
        "generated_at": now_iso(),
        "account_id": account_id.strip(),
        "accounts": acct_rows,
        "window": win,
        "overall": {
            **overall,
            "latest_balance": latest_balance,
            "open_position_count": len(open_trades),
            "open_position_lots": round(sum(float(t.get("open_volume") or t.get("volume") or 0) for t in open_trades), 4),
            "active_model_count": len(models_list),
        },
        "models": models_list,
        "open_positions": open_positions_info,
    }


def format_daily_session_push(report: Dict[str, Any]) -> Tuple[str, str]:
    win = report["window"]
    ov = report["overall"]
    models = report["models"]
    open_positions = report.get("open_positions") or []
    settle_day = win["bjt_settle_date"]
    net = float(ov["net"])
    sign = "+" if net >= 0 else ""

    if ov["trades"] == 0:
        title = f"⏸️ cTrader 每日汇总 ({settle_day})：今日 0 笔平仓"
    elif net >= 0:
        title = f"📊 cTrader 每日汇总 ({settle_day})：{sign}${net:,.2f} | {ov['trades']}笔 WR {ov['wr_pct']:.1f}%"
    else:
        title = f"📉 cTrader 每日汇总 ({settle_day})：-${abs(net):,.2f} | {ov['trades']}笔 WR {ov['wr_pct']:.1f}%"

    open_short = win["open_bjt"][5:]
    close_short = win["close_bjt"][5:]
    lines: List[str] = [
        f"• 交易时段：{open_short} ~ {close_short}（{win['season_short']}）",
        f"• 整体成交：{ov['trades']} 笔 ({ov['wins']}胜/{ov['losses']}负) | 胜率 {ov['wr_pct']:.1f}% | PF {ov['pf']:.2f} | {ov['total_lots']:.2f}手",
        f"• 整体盈亏：{sign}${net:,.2f} (毛利 ${ov['gross']:+,.2f} · 佣金 ${ov['comm']:,.2f} · 隔夜 ${ov['swap']:,.2f})",
        f"• 日内回撤：${ov['day_dd']:,.2f} | 最优 +${ov['best_trade']:,.2f} / 最差 ${ov['worst_trade']:,.2f}",
    ]
    if ov.get("latest_balance", 0) > 0:
        lines.append(f"• 最新余额：${ov['latest_balance']:,.2f}")
    if ov.get("open_position_count", 0) > 0:
        lines.append(f"• 收盘持仓：{ov['open_position_count']} 笔未平 ({ov['open_position_lots']:.2f} 手)")
        for op in open_positions:
            op_tag = f"{op['engine_code']} {op['name']}" if op.get("engine_code") and op.get("name") != op.get("label") else op.get("label", "")
            lines.append(f"  - [持仓] {op_tag} {op.get('side', '')} {op.get('volume', 0):.2f}手 {op.get('symbol_name', '')}")
            if op.get("sl_tp_rule") or op.get("max_hold_rule"):
                op_rules = []
                if op.get("sl_tp_rule"):
                    op_rules.append(f"止盈止损：{op['sl_tp_rule']}")
                if op.get("max_hold_rule"):
                    op_rules.append(f"最长持仓：{op['max_hold_rule']}")
                lines.append(f"    规则：{' | '.join(op_rules)}")

    if models:
        lines.append(f"• 各模型明细（{len(models)} 个活跃模型）：")
        for m in models:
            tag = f"{m['engine_code']} {m['name']}" if m["engine_code"] and m["name"] != m["label"] else m["label"]
            m_sign = "+" if m["net"] >= 0 else ""
            lines.append(
                f"  - {tag}：{m['trades']}笔 {m['wins']}W/{m['losses']}L WR {m['wr_pct']:.0f}% PF {m['pf']:.2f} {m_sign}${m['net']:,.2f}"
            )
            if m.get("sl_tp_rule") or m.get("max_hold_rule"):
                rule_parts = []
                if m.get("sl_tp_rule"):
                    rule_parts.append(f"止盈止损：{m['sl_tp_rule']}")
                if m.get("max_hold_rule"):
                    rule_parts.append(f"最长持仓：{m['max_hold_rule']}")
                lines.append(f"    规则：{' | '.join(rule_parts)}")
    else:
        lines.append("• 本交易日无已平仓模型记录（休眠或无触发）。")

    return title, "\n".join(lines)


async def send_daily_session_summary(
    *,
    session_date: str = "",
    account_id: str = "",
    push_notify: bool = True,
    sync_first: bool = False,
    record_session: bool = False,
) -> Dict[str, Any]:
    if sync_first:
        try:
            from .ctrader_service import sync_ctrader_deals

            await sync_ctrader_deals(days=3, push_new=False, mode="incremental", overlap_seconds=3)
        except Exception:
            pass

    cfg = get_all_settings()
    report = compute_daily_session_summary(
        session_date=session_date,
        account_id=account_id,
        cfg=cfg,
    )
    title, body = format_daily_session_push(report)

    pushed = False
    push_result: Optional[Dict[str, Any]] = None
    skip_empty = cfg.get("ctrader_daily_summary_skip_empty") == "1"
    if push_notify and has_any_push_channel(cfg):
        if not (skip_empty and report["overall"]["trades"] == 0 and session_date == ""):
            push_result = await send_bark_push(
                title=title,
                body=body,
                settings=cfg,
                priority="active",
                group="cTrader日报",
            )
            pushed = bool(push_result.get("ok"))

    if record_session:
        update_settings({"ctrader_daily_summary_last_session": report["window"]["ny_session_date"]})

    return {
        "ok": True,
        "pushed": pushed,
        "push_result": push_result,
        "notification_title": title,
        "notification_body": body,
        "report": report,
    }
