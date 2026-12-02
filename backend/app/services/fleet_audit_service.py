"""Automated forward-reconciliation & weekly health audit for zs500400 (21 active sub-engines).

Reuses the forensic parity & per-engine metrics model from
`gold_cbot/research/frozen_fleet_audit_20261128_zs500400/verify_zs500400_post_freeze.py`:
- Parses live/historical closed cTrader positions from `ctrader_deals` grouped by `position_id`.
- Extracts 4-digit sub-engine IDs (`s4`) from order labels (`zs100301`, `cs140201`, etc.).
- Validates Scheme B lot-size quotas (21 active engines totaling 0.37L, 1501=0.02L, 2105 disabled).
- Compares forward Win Rate, Profit Factor, Net PnL, Drawdown, and Losing Streak against each
  engine's frozen 2Y & 5Y native cTrader client benchmarks to detect structural decay early.
- Dispatches alerts & weekly digest summaries via Bark + MeoW (`send_bark_push`).
"""
from __future__ import annotations

import datetime
import json
import re
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from ..db import get_all_settings, get_conn, now_iso, update_settings
from .bark_service import has_any_push_channel, send_bark_push
from .ctrader_service import group_deals_into_trades

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
NY_TZ = ZoneInfo("America/New_York")

# Exact frozen benchmark attribution from `zs500400` Scheme B post-freeze audit (2020-2026 client test)
ZS500400_PORTFOLIO_BENCHMARK = {
    "series_code": "zs500400",
    "version": "1.1.0",
    "active_count": 21,
    "total_quota_lots": 0.37,
    "y5": {"n": 5317, "wr": 57.27, "pf": 1.86, "net": 34153.73, "day_dd": 439.66},
    "y2": {"n": 4071, "wr": 59.20, "pf": 2.01, "net": 33456.60, "day_dd": 362.57},
}

ZS500400_ENGINES: List[Dict[str, Any]] = [
    {"code": "1003", "name": "亚欧蓄势精滤阶梯突破", "lots": 0.03, "enabled": True, "exempt": False, "y5": {"n": 497, "wr": 68.41, "pf": 1.90, "net": 3351.58, "dd": 175.76}, "y2": {"n": 365, "wr": 69.59, "pf": 2.04, "net": 3280.69, "dd": 175.76}},
    {"code": "1004", "name": "早亚盘路径效率动量", "lots": 0.03, "enabled": True, "exempt": False, "y5": {"n": 113, "wr": 70.80, "pf": 2.76, "net": 1050.76, "dd": 145.83}, "y2": {"n": 88, "wr": 78.41, "pf": 3.68, "net": 1177.58, "dd": 73.81}},
    {"code": "1102", "name": "沪金蓄势精滤二阶段", "lots": 0.02, "enabled": True, "exempt": False, "y5": {"n": 374, "wr": 62.30, "pf": 1.93, "net": 1937.68, "dd": 114.92}, "y2": {"n": 280, "wr": 66.43, "pf": 2.10, "net": 1920.76, "dd": 114.92}},
    {"code": "1201", "name": "H1窄幅压缩蓄势突破", "lots": 0.01, "enabled": True, "exempt": False, "y5": {"n": 395, "wr": 52.15, "pf": 1.33, "net": 950.56, "dd": 219.99}, "y2": {"n": 289, "wr": 54.67, "pf": 1.45, "net": 1064.63, "dd": 107.25}},
    {"code": "1301", "name": "H2亚欧唐奇安突破", "lots": 0.02, "enabled": True, "exempt": False, "y5": {"n": 139, "wr": 62.59, "pf": 2.05, "net": 1678.02, "dd": 160.34}, "y2": {"n": 87, "wr": 67.82, "pf": 2.47, "net": 1532.86, "dd": 160.34}},
    {"code": "1401", "name": "H4宏观唐奇安波段", "lots": 0.02, "enabled": True, "exempt": False, "y5": {"n": 117, "wr": 74.36, "pf": 3.15, "net": 3392.86, "dd": 243.28}, "y2": {"n": 87, "wr": 78.16, "pf": 3.28, "net": 3053.96, "dd": 243.28}},
    {"code": "1402", "name": "H4内包K线蓄势突破", "lots": 0.01, "enabled": True, "exempt": True, "y5": {"n": 201, "wr": 59.70, "pf": 2.32, "net": 1708.78, "dd": 110.88}, "y2": {"n": 68, "wr": 70.59, "pf": 3.14, "net": 1371.42, "dd": 110.88}},
    {"code": "1501", "name": "M20 NR7 H1大奔跑", "lots": 0.02, "enabled": True, "exempt": True, "y5": {"n": 194, "wr": 30.41, "pf": 2.21, "net": 3526.19, "dd": 286.90}, "y2": {"n": 179, "wr": 30.17, "pf": 2.17, "net": 3282.14, "dd": 286.90}},
    {"code": "1601", "name": "M30唐奇安H1奔跑", "lots": 0.01, "enabled": True, "exempt": False, "y5": {"n": 124, "wr": 28.23, "pf": 1.92, "net": 999.63, "dd": 104.80}, "y2": {"n": 117, "wr": 29.91, "pf": 2.02, "net": 1049.97, "dd": 104.80}},
    {"code": "1701", "name": "M10脉冲效率锁利", "lots": 0.01, "enabled": True, "exempt": True, "y5": {"n": 82, "wr": 76.83, "pf": 2.43, "net": 324.81, "dd": 44.64}, "y2": {"n": 76, "wr": 76.32, "pf": 2.39, "net": 306.27, "dd": 44.64}},
    {"code": "2002", "name": "纽约ZScore极值反转", "lots": 0.03, "enabled": True, "exempt": False, "y5": {"n": 484, "wr": 56.20, "pf": 1.73, "net": 3499.33, "dd": 309.51}, "y2": {"n": 347, "wr": 60.52, "pf": 1.99, "net": 3680.22, "dd": 213.40}},
    {"code": "2201", "name": "伦敦定盘冲刺回归", "lots": 0.03, "enabled": True, "exempt": False, "y5": {"n": 282, "wr": 54.61, "pf": 1.55, "net": 1487.13, "dd": 329.98}, "y2": {"n": 205, "wr": 62.44, "pf": 1.85, "net": 1766.27, "dd": 122.35}},
    {"code": "3101", "name": "H1顺势IBS回踩反弹", "lots": 0.02, "enabled": True, "exempt": False, "y5": {"n": 339, "wr": 59.00, "pf": 1.75, "net": 2729.90, "dd": 237.76}, "y2": {"n": 245, "wr": 58.78, "pf": 1.78, "net": 2331.18, "dd": 237.76}},
    {"code": "3201", "name": "H1 ConnorsRSI2顺势", "lots": 0.01, "enabled": True, "exempt": False, "y5": {"n": 261, "wr": 67.05, "pf": 1.57, "net": 647.27, "dd": 107.72}, "y2": {"n": 184, "wr": 70.11, "pf": 1.73, "net": 654.99, "dd": 107.72}},
    {"code": "3301", "name": "M30机构VWAP收复", "lots": 0.01, "enabled": True, "exempt": False, "y5": {"n": 162, "wr": 53.09, "pf": 1.58, "net": 539.12, "dd": 98.59}, "y2": {"n": 135, "wr": 55.56, "pf": 1.65, "net": 538.63, "dd": 98.59}},
    {"code": "3401", "name": "M15周度VWAP深蹲", "lots": 0.02, "enabled": True, "exempt": False, "y5": {"n": 89, "wr": 58.43, "pf": 2.57, "net": 1234.58, "dd": 87.38}, "y2": {"n": 61, "wr": 65.57, "pf": 3.19, "net": 1264.10, "dd": 87.38}},
    {"code": "3402", "name": "M15日VWAP二阶回归", "lots": 0.02, "enabled": True, "exempt": False, "y5": {"n": 83, "wr": 71.08, "pf": 1.88, "net": 516.72, "dd": 94.58}, "y2": {"n": 77, "wr": 72.73, "pf": 2.08, "net": 563.96, "dd": 68.90}},
    {"code": "3601", "name": "M15趋势带IBS动态回归", "lots": 0.02, "enabled": True, "exempt": False, "y5": {"n": 618, "wr": 64.24, "pf": 1.47, "net": 1140.30, "dd": 144.84}, "y2": {"n": 563, "wr": 63.94, "pf": 1.48, "net": 1097.36, "dd": 144.84}},
    {"code": "3701", "name": "M20伦敦开盘VWAP穿越", "lots": 0.01, "enabled": True, "exempt": True, "y5": {"n": 340, "wr": 55.59, "pf": 1.52, "net": 972.73, "dd": 125.70}, "y2": {"n": 246, "wr": 55.69, "pf": 1.53, "net": 881.47, "dd": 125.70}},
    {"code": "3801", "name": "M30圣杯强距回踩奔跑", "lots": 0.01, "enabled": True, "exempt": False, "y5": {"n": 174, "wr": 37.36, "pf": 1.88, "net": 1209.37, "dd": 150.21}, "y2": {"n": 151, "wr": 40.40, "pf": 2.04, "net": 1288.49, "dd": 88.90}},
    {"code": "3901", "name": "M20欧美圣杯极小亏奔跑", "lots": 0.01, "enabled": True, "exempt": False, "y5": {"n": 249, "wr": 34.54, "pf": 1.76, "net": 1256.41, "dd": 142.94}, "y2": {"n": 221, "wr": 36.65, "pf": 1.90, "net": 1349.65, "dd": 133.07}},
    {"code": "2105", "name": "TD9时段守护反转(方案B已停用)", "lots": 0.01, "enabled": False, "exempt": False, "y5": {"n": 0, "wr": 0.0, "pf": 0.0, "net": 0.0, "dd": 0.0}, "y2": {"n": 0, "wr": 0.0, "pf": 0.0, "net": 0.0, "dd": 0.0}},
]

ENGINE_META_BY_CODE: Dict[str, Dict[str, Any]] = {e["code"]: e for e in ZS500400_ENGINES}


def extract_engine_code(label: str) -> str:
    """Extract 4-digit sub-engine code from standard labels like `zs100301`, `cs140201`, `zs150101_2`."""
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


def _to_float(val: Any, default: float) -> float:
    try:
        return float(str(val or "").strip())
    except (TypeError, ValueError):
        return default


def _to_int(val: Any, default: int) -> int:
    try:
        return int(float(str(val or "").strip()))
    except (TypeError, ValueError):
        return default


def _calc_trade_group_metrics(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute Profit Factor, Win Rate, Drawdown & Streaks strictly matching verify_zs500400_post_freeze.py."""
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


def compute_fleet_audit(
    *,
    window_days: Optional[int] = None,
    account_id: str = "",
    cfg: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    conf = cfg or get_all_settings()
    eff_window = _to_int(conf.get("fleet_audit_window_days"), 90) if window_days is None else int(window_days)
    min_trades = max(2, _to_int(conf.get("fleet_audit_min_trades"), 8))
    pf_warn = _to_float(conf.get("fleet_audit_pf_warn"), 1.10)
    pf_critical = _to_float(conf.get("fleet_audit_pf_critical"), 0.85)
    wr_drop_warn = _to_float(conf.get("fleet_audit_wr_drop_warn"), 15.0)
    wr_drop_critical = _to_float(conf.get("fleet_audit_wr_drop_critical"), 25.0)
    max_streak_thr = max(2, _to_int(conf.get("fleet_audit_max_loss_streak"), 5))

    cutoff_iso = ""
    if eff_window > 0:
        cutoff_dt = datetime.datetime.now(SHANGHAI_TZ) - datetime.timedelta(days=eff_window)
        cutoff_iso = cutoff_dt.strftime("%Y-%m-%d")

    sql = "SELECT * FROM ctrader_deals"
    params: List[Any] = []
    if (account_id or "").strip():
        sql += " WHERE account_id = ?"
        params.append(account_id.strip())
    sql += " ORDER BY executed_at ASC, execution_ms ASC"

    with get_conn() as conn:
        raw_deals = [dict(r) for r in conn.execute(sql, params).fetchall()]
        acct_rows = [
            str(r["account_id"])
            for r in conn.execute(
                "SELECT DISTINCT account_id FROM ctrader_deals WHERE account_id != '' ORDER BY account_id"
            ).fetchall()
        ]
        log_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, run_type, window_days, account_id, total_trades, active_engines_seen, "
                "overall_pf, overall_wr, overall_net, alert_count, critical_count, warn_count, "
                "summary_text, pushed, created_at "
                "FROM fleet_audit_logs ORDER BY id DESC LIMIT 20"
            ).fetchall()
        ]

    all_trades = group_deals_into_trades(raw_deals)
    closed_trades = [t for t in all_trades if t.get("status") != "open"]

    if cutoff_iso:
        window_trades = [
            t
            for t in closed_trades
            if str(t.get("closed_at") or t.get("executed_at") or "")[:10] >= cutoff_iso
        ]
    else:
        window_trades = closed_trades

    by_engine: Dict[str, List[Dict[str, Any]]] = {e["code"]: [] for e in ZS500400_ENGINES}
    other_trades: List[Dict[str, Any]] = []
    fleet_window_trades: List[Dict[str, Any]] = []
    non_standard_labels: set[str] = set()

    for t in window_trades:
        lbl = str(t.get("label") or "").strip()
        code = extract_engine_code(lbl)
        if code in by_engine:
            by_engine[code].append(t)
            if ENGINE_META_BY_CODE[code]["enabled"]:
                fleet_window_trades.append(t)
            if not lbl.lower().startswith("zs"):
                non_standard_labels.add(lbl)
        else:
            other_trades.append(t)

    portfolio_forward = _calc_trade_group_metrics(fleet_window_trades)
    engines_report: List[Dict[str, Any]] = []
    alerts: List[Dict[str, Any]] = []
    lot_mismatches: List[Dict[str, Any]] = []
    status_counts = {"ok": 0, "warn": 0, "critical": 0, "insufficient": 0, "idle": 0, "disabled_ok": 0}

    for meta in ZS500400_ENGINES:
        code = meta["code"]
        etrades = by_engine[code]
        m = _calc_trade_group_metrics(etrades)
        observed_lots = sorted({round(float(t.get("volume") or 0), 4) for t in etrades if float(t.get("volume") or 0) > 0})
        expected_lot = float(meta["lots"])
        lot_ok = (not observed_lots) or (observed_lots == [expected_lot])
        if meta["enabled"] and observed_lots and not lot_ok:
            lot_mismatches.append({"code": code, "expected": expected_lot, "observed": observed_lots})

        y2 = meta["y2"]
        wr_delta = round(m["wr_pct"] - float(y2["wr"]), 2) if m["trades"] > 0 else None
        reasons: List[str] = []
        severity = "ok"

        if not meta["enabled"]:
            if m["trades"] > 0:
                severity = "critical"
                reasons.append(f"方案B已停用引擎 {code} 意外成交 {m['trades']} 笔（Net ${m['net']:+.2f}）")
            else:
                severity = "disabled_ok"
        elif m["trades"] == 0:
            severity = "idle"
        else:
            if not lot_ok:
                severity = "warn"
                reasons.append(f"手数偏离方案B配额（应为 {expected_lot:.2f}L，实际 {observed_lots}）")

            # Low-winrate trend-runner engines (1501/1601/3801/3901) tolerate deeper losing streaks natively
            eff_streak_thr = max(max_streak_thr, 7 if float(y2["wr"]) < 45.0 else max_streak_thr)

            if m["trades"] >= min_trades:
                if m["pf"] < pf_critical and m["net"] < 0:
                    severity = "critical"
                    reasons.append(f"前向 PF={m['pf']:.2f} < {pf_critical:.2f} 且净亏 ${m['net']:.2f}")
                if wr_delta is not None and wr_delta <= -wr_drop_critical and m["pf"] < 1.0:
                    severity = "critical"
                    reasons.append(f"胜率 {m['wr_pct']:.1f}% 较基准 {y2['wr']:.1f}% 暴跌 {abs(wr_delta):.1f}pct")
                if m["cur_loss_streak"] >= eff_streak_thr and m["net"] < 0:
                    severity = "critical"
                    reasons.append(f"连续亏损 {m['cur_loss_streak']} 笔（阈值 {eff_streak_thr}）且净亏 ${m['net']:.2f}")

                if severity != "critical":
                    if m["pf"] < pf_warn:
                        severity = "warn"
                        reasons.append(f"前向 PF={m['pf']:.2f} 低于预警线 {pf_warn:.2f}")
                    if wr_delta is not None and wr_delta <= -wr_drop_warn:
                        severity = "warn"
                        reasons.append(f"胜率 {m['wr_pct']:.1f}% 较基准 {y2['wr']:.1f}% 下降 {abs(wr_delta):.1f}pct")
                    if m["cur_loss_streak"] >= max(3, eff_streak_thr - 1):
                        severity = "warn"
                        reasons.append(f"当前连亏 {m['cur_loss_streak']} 笔")
            elif m["trades"] >= max(4, min_trades - 3):
                if m["pf"] < pf_critical and m["net"] < 0 and m["cur_loss_streak"] >= 4:
                    severity = "warn"
                    reasons.append(f"样本累积期({m['trades']}笔)连亏{m['cur_loss_streak']}笔净亏${m['net']:.2f}")
                elif severity == "ok":
                    severity = "insufficient"
            else:
                if severity == "ok":
                    severity = "insufficient"

        status_counts[severity] = status_counts.get(severity, 0) + 1
        row_obj = {
            "code": code,
            "name": meta["name"],
            "expected_label": f"zs{code}01",
            "expected_lots": expected_lot,
            "enabled": meta["enabled"],
            "exempt": meta["exempt"],
            "forward": m,
            "observed_lots": observed_lots,
            "lot_ok": lot_ok,
            "baseline_2y": y2,
            "baseline_5y": meta["y5"],
            "wr_delta_2y": wr_delta,
            "status": severity,
            "reasons": reasons,
        }
        engines_report.append(row_obj)
        if severity in ("critical", "warn"):
            alerts.append(
                {
                    "code": code,
                    "name": meta["name"],
                    "severity": severity,
                    "trades": m["trades"],
                    "wr_pct": m["wr_pct"],
                    "pf": m["pf"],
                    "net": m["net"],
                    "cur_loss_streak": m["cur_loss_streak"],
                    "baseline_wr_2y": y2["wr"],
                    "baseline_pf_2y": y2["pf"],
                    "reasons": reasons,
                }
            )

    alerts.sort(key=lambda a: (0 if a["severity"] == "critical" else 1, a["net"]))

    critical_count = sum(1 for a in alerts if a["severity"] == "critical")
    warn_count = sum(1 for a in alerts if a["severity"] == "warn")
    active_seen = sum(1 for e in engines_report if e["enabled"] and e["forward"]["trades"] > 0)

    return {
        "generated_at": now_iso(),
        "window_days": eff_window,
        "cutoff_date": cutoff_iso,
        "account_id": account_id.strip(),
        "accounts": acct_rows,
        "thresholds": {
            "min_trades": min_trades,
            "pf_warn": pf_warn,
            "pf_critical": pf_critical,
            "wr_drop_warn": wr_drop_warn,
            "wr_drop_critical": wr_drop_critical,
            "max_loss_streak": max_streak_thr,
        },
        "portfolio_benchmark": ZS500400_PORTFOLIO_BENCHMARK,
        "portfolio_forward": portfolio_forward,
        "active_engines_total": 21,
        "active_engines_seen": active_seen,
        "status_counts": status_counts,
        "compliance": {
            "lot_mismatches": lot_mismatches,
            "non_zs_labels": sorted(non_standard_labels),
            "disabled_2105_trades": next((e["forward"]["trades"] for e in engines_report if e["code"] == "2105"), 0),
            "other_unmatched_trades": len(other_trades),
        },
        "alerts": alerts,
        "alert_count": len(alerts),
        "critical_count": critical_count,
        "warn_count": warn_count,
        "engines": engines_report,
        "logs": log_rows,
    }


def format_fleet_audit_push(report: Dict[str, Any], *, run_type: str = "weekly") -> Tuple[str, str]:
    pf_fwd = report["portfolio_forward"]
    alerts = report["alerts"]
    crit = int(report["critical_count"])
    warn = int(report["warn_count"])
    w_label = f"近 {report['window_days']} 天" if int(report["window_days"]) > 0 else "全量前向"
    prefix_tag = "周度巡检" if run_type == "weekly" else ("实时风控" if run_type == "realtime" else "手动巡检")

    if crit > 0:
        title = f"🚨 黄金21模{prefix_tag}异常：{crit}严重 / {warn}预警"
    elif warn > 0:
        title = f"⚠️ 黄金21模{prefix_tag}预警：{warn}个子引擎走弱"
    else:
        title = f"✅ 黄金21模{prefix_tag}健康（PF {pf_fwd['pf']:.2f} | WR {pf_fwd['wr_pct']:.1f}%）"

    lines: List[str] = [
        f"• 窗口：{w_label} | 活跃 {report['active_engines_seen']}/21 模 | 闭合 {pf_fwd['trades']} 笔",
        f"• 组合：WR {pf_fwd['wr_pct']:.1f}% | PF {pf_fwd['pf']:.2f} | 净利 {'+' if pf_fwd['net'] >= 0 else ''}${pf_fwd['net']:,.2f} | 日回撤 ${pf_fwd['day_dd']:,.2f}",
    ]

    if alerts:
        lines.append("• 异常/预警子引擎：")
        for a in alerts[:8]:
            tag = "[严重]" if a["severity"] == "critical" else "[预警]"
            lines.append(
                f"  {tag} {a['code']} {a['name']}：N={a['trades']} WR={a['wr_pct']:.1f}%(基{a['baseline_wr_2y']:.0f}%) PF={a['pf']:.2f} Net=${a['net']:+.2f}（{'；'.join(a['reasons'])}）"
            )
    else:
        top3 = sorted(
            [e for e in report["engines"] if e["enabled"] and e["forward"]["trades"] > 0],
            key=lambda e: -e["forward"]["net"],
        )[:3]
        if top3:
            top_txt = "、".join(f"{e['code']}(+${e['forward']['net']:.0f})" if e["forward"]["net"] >= 0 else f"{e['code']}(${e['forward']['net']:.0f})" for e in top3)
            lines.append(f"• 贡献前三：{top_txt}")
        lines.append("• 所有达标子引擎均未触发 PF/胜率退化或失血警报。")

    comp = report["compliance"]
    if comp["disabled_2105_trades"] > 0 or comp["lot_mismatches"]:
        lines.append(
            f"• 合规提示：2105误触发 {comp['disabled_2105_trades']} 笔 / 配额偏差 {len(comp['lot_mismatches'])} 项"
        )

    return title, "\n".join(lines)


async def run_fleet_audit_and_notify(
    *,
    run_type: str = "manual",
    window_days: Optional[int] = None,
    account_id: str = "",
    push_notify: bool = True,
    sync_first: bool = False,
) -> Dict[str, Any]:
    if sync_first:
        try:
            from .ctrader_service import sync_ctrader_deals

            await sync_ctrader_deals(days=7, push_new=False, mode="incremental", overlap_seconds=3)
        except Exception:
            pass

    cfg = get_all_settings()
    report = compute_fleet_audit(window_days=window_days, account_id=account_id, cfg=cfg)
    title, body = format_fleet_audit_push(report, run_type=run_type)

    should_push = False
    if push_notify and has_any_push_channel(cfg):
        if report["alert_count"] > 0:
            if run_type == "realtime":
                sig = "|".join(f"{a['code']}:{a['severity']}:{a['trades']}" for a in report["alerts"])
                if sig and sig != (cfg.get("fleet_audit_last_alert_sig") or ""):
                    should_push = True
                    update_settings({"fleet_audit_last_alert_sig": sig})
            else:
                should_push = True
        elif run_type == "manual":
            should_push = True
        elif run_type == "weekly" and (cfg.get("fleet_audit_notify_healthy") or "1") == "1":
            should_push = True

    pushed_ok = False
    push_result: Optional[Dict[str, Any]] = None
    if should_push:
        priority = "timeSensitive" if report["critical_count"] > 0 else "active"
        push_result = await send_bark_push(
            title=title,
            body=body,
            settings=cfg,
            priority=priority,
            group="zs500400巡检",
        )
        pushed_ok = bool(push_result.get("ok"))

    ts = now_iso()
    compact_payload = {
        "portfolio_forward": report["portfolio_forward"],
        "alerts": report["alerts"],
        "compliance": report["compliance"],
    }
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO fleet_audit_logs
            (run_type, window_days, account_id, total_trades, active_engines_seen,
             overall_pf, overall_wr, overall_net, alert_count, critical_count, warn_count,
             summary_text, report_json, pushed, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_type,
                report["window_days"],
                report["account_id"],
                report["portfolio_forward"]["trades"],
                report["active_engines_seen"],
                report["portfolio_forward"]["pf"],
                report["portfolio_forward"]["wr_pct"],
                report["portfolio_forward"]["net"],
                report["alert_count"],
                report["critical_count"],
                report["warn_count"],
                f"{title}\n{body}",
                json.dumps(compact_payload, ensure_ascii=False),
                1 if pushed_ok else 0,
                ts,
            ),
        )

    update_settings({"fleet_audit_last_run_at": ts})
    refreshed = compute_fleet_audit(window_days=window_days, account_id=account_id)
    return {
        "ok": True,
        "run_type": run_type,
        "pushed": pushed_ok,
        "push_result": push_result,
        "notification_title": title,
        "notification_body": body,
        "report": refreshed,
    }


# ---------------- DST-Adaptive Daily Session Summary (cTrader) ----------------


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
        # Caller specified Beijing morning settle date (e.g. 2026-12-02 morning close -> NY 2026-12-01 17:00 ET)
        bjt_day = datetime.date.fromisoformat(clean_sd[:10])
        ny_close_date = bjt_day - datetime.timedelta(days=1)
    else:
        # Current or latest NY 17:00 close date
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

    sql = "SELECT * FROM ctrader_deals"
    params: List[Any] = []
    if (account_id or "").strip():
        sql += " WHERE account_id = ?"
        params.append(account_id.strip())
    sql += " ORDER BY executed_at ASC, execution_ms ASC"

    with get_conn() as conn:
        raw_deals = [dict(r) for r in conn.execute(sql, params).fetchall()]
        acct_rows = [
            str(r["account_id"])
            for r in conn.execute(
                "SELECT DISTINCT account_id FROM ctrader_deals WHERE account_id != '' ORDER BY account_id"
            ).fetchall()
        ]

    all_trades = group_deals_into_trades(raw_deals)
    open_trades = [t for t in all_trades if t.get("status") in ("open", "partial")]
    closed_trades = [t for t in all_trades if t.get("status") != "open"]

    open_ms = win["open_ms"]
    close_ms_buf = win["close_ms_buffered"]
    session_closed: List[Dict[str, Any]] = []
    for t in closed_trades:
        cms = _trade_close_ms(t)
        if open_ms <= cms <= close_ms_buf:
            session_closed.append(t)

    overall = _calc_trade_group_metrics(session_closed)
    overall["total_lots"] = round(sum(float(t.get("volume") or 0) for t in session_closed), 4)

    # Extract latest known account balance from closing deals in window (or globally)
    latest_balance = 0.0
    for t in sorted(session_closed, key=_trade_close_ms, reverse=True):
        for d in reversed(t.get("deals") or []):
            bal = float(d.get("account_balance") or 0.0)
            if bal > 0:
                latest_balance = round(bal, 2)
                break
        if latest_balance > 0:
            break

    # Group by model label / sub-engine code
    model_buckets: Dict[str, List[Dict[str, Any]]] = {}
    for t in session_closed:
        lbl = str(t.get("label") or "").strip() or "手动订单"
        model_buckets.setdefault(lbl, []).append(t)

    models_list: List[Dict[str, Any]] = []
    for lbl, mtrades in model_buckets.items():
        code = extract_engine_code(lbl)
        meta = ENGINE_META_BY_CODE.get(code) if code else None
        display_name = meta["name"] if meta else ("手动/无标签订单" if lbl == "手动订单" else lbl)
        metrics = _calc_trade_group_metrics(mtrades)
        lots_sum = round(sum(float(t.get("volume") or 0) for t in mtrades), 4)
        models_list.append(
            {
                "label": lbl,
                "engine_code": code,
                "name": display_name,
                "total_lots": lots_sum,
                **metrics,
            }
        )

    models_list.sort(key=lambda m: (-m["net"], -m["trades"], m["label"]))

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
    }


def format_daily_session_push(report: Dict[str, Any]) -> Tuple[str, str]:
    win = report["window"]
    ov = report["overall"]
    models = report["models"]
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

    if models:
        lines.append(f"• 各模型明细（{len(models)} 个活跃模型）：")
        for m in models:
            tag = f"{m['engine_code']} {m['name']}" if m["engine_code"] and m["name"] != m["label"] else m["label"]
            m_sign = "+" if m["net"] >= 0 else ""
            lines.append(
                f"  - {tag}：{m['trades']}笔 {m['wins']}W/{m['losses']}L WR {m['wr_pct']:.0f}% PF {m['pf']:.2f} {m_sign}${m['net']:,.2f}"
            )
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
