"""Authoritative rule metadata for Gold cBot models (extracted from gold_cbot C# sources).

Provides dynamic SL/TP, trailing/breakeven lock, dynamic EMA/VWAP exit, mothership
risk overlays, and maximum holding time rules keyed by order label/comment so
cTrader daily summaries, real-time trade pushes, and API payloads display exact
per-model risk rules.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional


def _fmt_hold(minutes: int, *, daily_flat_utc: str = "", friday_flat_utc: str = "周五20:00 UTC清仓") -> str:
    if minutes <= 0:
        base = "无固定超时上限"
    elif minutes < 60:
        base = f"{minutes}分钟"
    elif minutes % 60 == 0:
        base = f"{minutes}分钟 ({minutes // 60}小时)"
    else:
        base = f"{minutes}分钟 ({minutes // 60}小时{minutes % 60}分钟)"
    extras = []
    if daily_flat_utc:
        extras.append(f"每日{daily_flat_utc}零掉期强平")
    if friday_flat_utc:
        extras.append(friday_flat_utc)
    if extras:
        return f"{base}；{' / '.join(extras)}"
    return base


# 6-digit standard series rules (e.g. zs100301 / cs140201), strictly verified from C# source defaults.
SERIES_RULES_BY_CODE: Dict[str, Dict[str, str]] = {
    "1003": {
        "name": "亚欧蓄势精滤阶梯突破",
        "sl_tp_rule": "初始止损 2.5x / 止盈 4.0x M5 ATR；浮盈达 1.5x ATR 自动上移止损锁 +0.20x 保本",
        "max_hold_rule": _fmt_hold(240),
    },
    "1004": {
        "name": "早亚盘路径效率动量",
        "sl_tp_rule": "初始止损 2.2x / 止盈 3.4x M5 ATR（上限 0.90%）；一阶 1.2x->+0.35x、二阶 2.2x->+1.20x 分阶锁利",
        "max_hold_rule": _fmt_hold(180),
    },
    "1102": {
        "name": "沪金蓄势精滤二阶段",
        "sl_tp_rule": "初始止损 2.2x / 止盈 4.5x M5 ATR；一阶 1.8x->+0.20x、二阶 2.8x->+1.50x 递进锁利",
        "max_hold_rule": _fmt_hold(240),
    },
    "1201": {
        "name": "H1窄幅压缩蓄势突破",
        "sl_tp_rule": "初始止损 1.5x / 止盈 1.8x H1 ATR（上限 0.90%）；母舰统一防回吐：浮盈达 0.75% 锁 +0.10% 保本",
        "max_hold_rule": _fmt_hold(480),
    },
    "1301": {
        "name": "H2亚欧唐奇安突破",
        "sl_tp_rule": "动态止损 1.5x / 止盈 2.8x H2 ATR（风暴上限 0.80%）",
        "max_hold_rule": _fmt_hold(600, daily_flat_utc="20:50 UTC"),
    },
    "1401": {
        "name": "H4宏观唐奇安波段",
        "sl_tp_rule": "初始止损 1.5x / 止盈 3.2x H4 ATR（母舰上限 1.00%）；一阶 1.1x->+0.30x、二阶 2.0x->+1.10x 锁利（叠加 0.75%->+0.10% 防回吐）",
        "max_hold_rule": _fmt_hold(1440),
    },
    "1402": {
        "name": "H4内包K线蓄势突破",
        "sl_tp_rule": "动态止损 1.4x / 止盈 2.8x H4 ATR（独立版上限 1.80%，母舰截断上限 1.10%）",
        "max_hold_rule": _fmt_hold(1440),
    },
    "1501": {
        "name": "M20 NR7 H1大奔跑",
        "sl_tp_rule": "紧止损 1.1x / 大止盈 6.5x M20 ATR（风暴上限 0.56%，大趋势奔跑不设早保本干扰）",
        "max_hold_rule": _fmt_hold(1440),
    },
    "1601": {
        "name": "M30唐奇安H1奔跑",
        "sl_tp_rule": "紧止损 1.2x / 大止盈 8.0x M30 ATR（风暴上限 0.48%，全奔跑让利润充分发酵）",
        "max_hold_rule": _fmt_hold(1440),
    },
    "1701": {
        "name": "M10脉冲效率锁利",
        "sl_tp_rule": "初始止损 1.90x / 止盈 3.40x M10 ATR（上限 $20.50 或 0.58%）；浮盈达 1.20x ATR 锁 +0.32x 保本",
        "max_hold_rule": _fmt_hold(180, daily_flat_utc="20:50 UTC"),
    },
    "2002": {
        "name": "纽约ZScore极值反转",
        "sl_tp_rule": "初始止损 2.0x / 止盈 3.0x M5 ATR；浮盈达 1.7x ATR 上移止损锁 +0.15x 保本",
        "max_hold_rule": _fmt_hold(105),
    },
    "2105": {
        "name": "TD9时段守护反转",
        "sl_tp_rule": "动态止损 1.75x / 止盈 2.00x M5 ATR",
        "max_hold_rule": _fmt_hold(120),
    },
    "2107": {
        "name": "TD9双核低波防御空",
        "sl_tp_rule": "双核纯空：核心1 SL 1.65x / 核心3 SL 1.75x，TP 均为 2.00x M5 ATR",
        "max_hold_rule": _fmt_hold(120),
    },
    "2201": {
        "name": "伦敦定盘冲刺均值回归",
        "sl_tp_rule": "动态止损 2.5x / 止盈 3.0x M5 ATR（风暴上限 0.60%）",
        "max_hold_rule": _fmt_hold(120),
    },
    "2301": {
        "name": "欧盘箱体精滤高胜率",
        "sl_tp_rule": "初始止损 2.0x / 止盈 2.8x M5 ATR；浮盈达 1.3x ATR 推进止损锁 +0.40x 保本",
        "max_hold_rule": _fmt_hold(95),
    },
    "2302": {
        "name": "欧美重叠箱体精滤高胜率",
        "sl_tp_rule": "初始止损 2.0x / 止盈 3.2x M5 ATR；浮盈达 1.3x ATR 推进止损锁 +0.40x 保本",
        "max_hold_rule": _fmt_hold(95),
    },
    "3001": {
        "name": "H1顺势回踩企稳狙击",
        "sl_tp_rule": "初始止损 1.4x / 止盈 2.0x H1 ATR（上限 0.80%）；浮盈达 1.05x ATR 锁 +0.35x 净利",
        "max_hold_rule": _fmt_hold(480),
    },
    "3101": {
        "name": "H1顺势极值IBS反冲",
        "sl_tp_rule": "初始止损 1.8x / 止盈 2.5x H1 ATR（母舰上限 0.80%）；母舰防回吐：浮盈达 0.60% 锁 +0.10% 保本",
        "max_hold_rule": _fmt_hold(360, daily_flat_utc="20:50 UTC"),
    },
    "3201": {
        "name": "H1 ConnorsRSI2顺势",
        "sl_tp_rule": "保护止损 1.8x / 硬止盈 3.5x H1 ATR（上限 1.10%）+ 收盘动态回归 H1 EMA8 提前止盈 + 母舰 0.75%->+0.10% 保本",
        "max_hold_rule": _fmt_hold(360),
    },
    "3301": {
        "name": "M30机构成交量VWAP收复",
        "sl_tp_rule": "动态止损 1.6x / 止盈 2.8x M30 ATR（风暴上限 0.65%）",
        "max_hold_rule": _fmt_hold(300, daily_flat_utc="20:50 UTC"),
    },
    "3401": {
        "name": "M15周度VWAP深蹲",
        "sl_tp_rule": "动态止损 2.0x / 止盈 3.2x M15 ATR（风暴上限 1.00%）",
        "max_hold_rule": _fmt_hold(300, daily_flat_utc="20:50 UTC"),
    },
    "3402": {
        "name": "M15日内VWAP二阶回归",
        "sl_tp_rule": "初始止损 1.85x / 硬止盈 3.50x M15 ATR（上限 $22 / 0.62%）；浮盈 1.15x 锁 +0.30x 保本 + 回归日内VWAP动态平仓",
        "max_hold_rule": _fmt_hold(240, daily_flat_utc="20:50 UTC"),
    },
    "3601": {
        "name": "M15顺势趋势带极值IBS回归",
        "sl_tp_rule": "保护止损 1.6x / 硬止盈 3.0x M15 ATR（上限 0.56%）+ 收盘穿越 M15 EMA8 动态止盈",
        "max_hold_rule": _fmt_hold(210, daily_flat_utc="20:50 UTC"),
    },
    "3701": {
        "name": "M20伦敦开盘VWAP穿越",
        "sl_tp_rule": "初始止损 1.6x / 止盈 3.2x M20 ATR（上限 0.58%）；浮盈达 1.80x ATR 锁 +0.25x 保本",
        "max_hold_rule": _fmt_hold(270, daily_flat_utc="20:50 UTC"),
    },
    "3801": {
        "name": "M30圣杯强距回踩奔跑",
        "sl_tp_rule": "初始止损 1.2x / 大止盈 8.0x M30 ATR（上限 0.52%）；大浮盈 3.2x->+1.5x 锁利 + 母舰 0.75%->+0.10% 保本",
        "max_hold_rule": _fmt_hold(1440),
    },
    "3901": {
        "name": "M20欧美圣杯极小亏奔跑",
        "sl_tp_rule": "紧止损 1.1x / 大止盈 7.0x M20 ATR（上限 0.46%）；大浮盈 3.0x ATR 时锁 +1.3x 利润",
        "max_hold_rule": _fmt_hold(1440),
    },
    "4001": {
        "name": "美元4H跨资产共振盾",
        "sl_tp_rule": "保护性动态止损 5.0x M5 ATR / 不设固定止盈（到期平仓）",
        "max_hold_rule": _fmt_hold(240, friday_flat_utc=""),
    },
    "4101": {
        "name": "急跌恐慌超卖恢复做多",
        "sl_tp_rule": "动态止损 2.0x / 止盈 2.5x M5 ATR",
        "max_hold_rule": _fmt_hold(180, friday_flat_utc=""),
    },
    "4102": {
        "name": "纽约时段与周末保护双向",
        "sl_tp_rule": "多头 SL 1.6x / TP 3.4x ATR；空头 SL 1.6x / TP 2.5x ATR（单笔预估最大亏 $100）",
        "max_hold_rule": "多头 360分钟 (6小时) / 空头 240分钟 (4小时)；纽约周五15:00强平",
    },
    "4103": {
        "name": "时段噪音屏蔽双向对冲",
        "sl_tp_rule": "多头 SL 2.0x / TP 3.0x ATR；空头 SL 1.6x / TP 2.5x ATR（单笔预估最大亏 $100）",
        "max_hold_rule": "多头 360分钟 (6小时) / 空头 240分钟 (4小时)；纽约周五15:00强平",
    },
    "4104": {
        "name": "伦敦收盘晚美盘均值反转盾",
        "sl_tp_rule": "动态止损 3.5x / 止盈 4.0x M5 ATR",
        "max_hold_rule": _fmt_hold(120, friday_flat_utc=""),
    },
    "4401": {
        "name": "美指同向主权脉冲",
        "sl_tp_rule": "初始止损 1.10x / 止盈 2.60x H1 ATR（上限 0.50%）；一阶 1.00x->+0.18x、二阶 1.80x->+0.90x 锁利",
        "max_hold_rule": _fmt_hold(600),
    },
    "4402": {
        "name": "美指时段精滤主权脉冲",
        "sl_tp_rule": "初始止损 1.10x / 止盈 2.60x H1 ATR（上限 0.45%）；一阶 1.00x->+0.18x、二阶 1.80x->+0.90x 锁利",
        "max_hold_rule": _fmt_hold(600),
    },
    "4701": {
        "name": "跨资产抗震荡双核盾",
        "sl_tp_rule": "腿1 SMT：H1 ATR SL 1.0x(0.25~0.70%)/TP 1.8x(0.45~1.40%)，达止损距 70% 锁 +0.06% 保本；腿2 DualU：M15 ATR SL 1.5x/TP 2.2x(上限0.75%)",
        "max_hold_rule": "腿1 最长 360分钟 (6小时) / 腿2 最长 240分钟 (4小时)；腿2 每日20:50 UTC零掉期强平；周五20:00 UTC清仓",
    },
}

# Specific leg overrides for multi-leg models identified via order comment (e.g. 470100:L1_SMT).
LEG_RULES_BY_TAG: Dict[str, Dict[str, str]] = {
    "4701:L1_SMT": {
        "name": "跨资产抗震荡双核盾·腿1(金银SMT)",
        "sl_tp_rule": "H1 ATR 止损 1.00x（0.25%~0.70%）/ 止盈 1.80x（0.45%~1.40%）；浮盈达止损距 70% 锁 +0.06% 保本",
        "max_hold_rule": _fmt_hold(360),
    },
    "4701:L2_DUALU": {
        "name": "跨资产抗震荡双核盾·腿2(M15双未确认)",
        "sl_tp_rule": "M15 ATR 动态止损 1.50x / 止盈 2.20x（风暴上限 0.75%）",
        "max_hold_rule": _fmt_hold(240, daily_flat_utc="20:50 UTC"),
    },
    "4701:L3_UFADE": {
        "name": "跨资产抗震荡双核盾·腿3(M30静默回归)",
        "sl_tp_rule": "M30 ATR 动态止损 1.50x / 止盈 2.20x（风暴上限 0.75%）",
        "max_hold_rule": _fmt_hold(240, daily_flat_utc="20:50 UTC"),
    },
}

# Legacy 4-digit frozen models (`Gold1003`, `GL1041`, etc.) before 6-digit unification.
LEGACY_RULES_BY_CODE: Dict[str, Dict[str, str]] = {
    "1003": {
        "name": "TD9极值反转 (旧1003)",
        "sl_tp_rule": "动态止损 1.75x / 止盈 1.50x M5 ATR",
        "max_hold_rule": _fmt_hold(90, friday_flat_utc=""),
    },
    "1016": {
        "name": "TD11极值反转 (旧1016)",
        "sl_tp_rule": "动态止损 1.75x / 止盈 3.00x M5 ATR",
        "max_hold_rule": _fmt_hold(120, friday_flat_utc=""),
    },
    "1041": {
        "name": "TD11耗竭动态保本奔跑 (旧1041)",
        "sl_tp_rule": "初始止损 1.75x / 止盈 3.00x M5 ATR；追踪移动止损（保本锁 +0.25x，追踪距离 1.25x ATR）",
        "max_hold_rule": _fmt_hold(210, friday_flat_utc=""),
    },
    "1043": SERIES_RULES_BY_CODE["4101"],
    "1056": SERIES_RULES_BY_CODE["4102"],
    "1088": SERIES_RULES_BY_CODE["4103"],
    "1089": SERIES_RULES_BY_CODE["4104"],
    "1090": SERIES_RULES_BY_CODE["4001"],
    "1091": {
        "name": "两阶段ZScore均值反转 (旧1091)",
        "sl_tp_rule": "动态止损 2.0x / 止盈 2.8x M5 ATR",
        "max_hold_rule": "最长 18根M5 (90分钟)",
    },
    "1107": {
        "name": "亚欧路径效率比顺势突破 (旧1107)",
        "sl_tp_rule": "动态止损 2.5x / 止盈 3.5x M5 ATR",
        "max_hold_rule": _fmt_hold(240, friday_flat_utc=""),
    },
    "1108": {
        "name": "沪金定盘区间脉冲突破 (旧1108)",
        "sl_tp_rule": "动态止损 2.0x / 止盈 3.0x M5 ATR",
        "max_hold_rule": _fmt_hold(180, friday_flat_utc=""),
    },
    "1109": SERIES_RULES_BY_CODE["3001"],
    "1110": SERIES_RULES_BY_CODE["1201"],
    "1111": {
        "name": "TD9极值脉冲即时反转 (旧1111)",
        "sl_tp_rule": "动态止损 1.75x / 止盈 2.00x M5 ATR",
        "max_hold_rule": _fmt_hold(120, friday_flat_utc=""),
    },
    "1112": SERIES_RULES_BY_CODE["2105"],
    "1114": SERIES_RULES_BY_CODE["2301"],
    "1117": {
        "name": "亚欧效率精滤二阶段锁利 (旧1117)",
        "sl_tp_rule": "初始止损 2.5x / 止盈 4.0x M5 ATR；浮盈达 1.3x ATR 上移止损锁 +0.40x 保本",
        "max_hold_rule": _fmt_hold(240),
    },
    "1118": SERIES_RULES_BY_CODE["2302"],
    "1119": SERIES_RULES_BY_CODE["2002"],
    "1120": SERIES_RULES_BY_CODE["1003"],
    "1121": SERIES_RULES_BY_CODE["1102"],
    "1122": SERIES_RULES_BY_CODE["2201"],
    "1123": SERIES_RULES_BY_CODE["1004"],
}


def resolve_ctrader_model_rule(label: str, comment: str = "") -> Optional[Dict[str, str]]:
    """Resolve authoritative SL/TP & max-hold rules from order label and optional comment.

    Distinguishes 6-digit labels (e.g. `zs100301`, `cs470101`) from legacy 4-digit labels
    (`Gold1003`, `GL1041`) and extracts specific sub-leg tags (e.g. `470100:L1_SMT`).
    """
    raw_lbl = (label or "").strip()
    raw_cmt = (comment or "").strip()
    if not raw_lbl and not raw_cmt:
        return None

    # 1. Check multi-leg comment tags first (e.g. "470100:L1_SMT", "470100:L2_DUALU")
    m_leg = re.search(r"(4701)(?:00)?\s*[:_]\s*(L\d+_[A-Z]+)", raw_cmt, re.IGNORECASE)
    if m_leg:
        key = f"{m_leg.group(1)}:{m_leg.group(2).upper()}"
        leg_meta = LEG_RULES_BY_TAG.get(key)
        if leg_meta:
            return {
                "engine_code": m_leg.group(1),
                "name": leg_meta["name"],
                "sl_tp_rule": leg_meta["sl_tp_rule"],
                "max_hold_rule": leg_meta["max_hold_rule"],
                "rule_summary": f"动态风控：{leg_meta['sl_tp_rule']} | 最长持仓：{leg_meta['max_hold_rule']}",
            }

    lower = raw_lbl.lower()

    # 2. Match 6-digit standard format: <cs|zs><FFSS><PP>[_suffix]
    m6 = re.match(r"^(?:cs|zs)?(\d{4})\d{2}(?:_.*)?$", lower)
    if m6:
        code = m6.group(1)
        meta = SERIES_RULES_BY_CODE.get(code)
        if meta:
            return {
                "engine_code": code,
                "name": meta["name"],
                "sl_tp_rule": meta["sl_tp_rule"],
                "max_hold_rule": meta["max_hold_rule"],
                "rule_summary": f"动态风控：{meta['sl_tp_rule']} | 最长持仓：{meta['max_hold_rule']}",
            }

    # 3. Match legacy 4-digit format: Gold1003.xxx, GL1041.xxx, or bare 4-digit
    m_legacy = re.match(r"^(?:gold|gl)?(\d{4})(?:[._].*)?$", lower)
    if m_legacy:
        code = m_legacy.group(1)
        meta = LEGACY_RULES_BY_CODE.get(code) or SERIES_RULES_BY_CODE.get(code)
        if meta:
            return {
                "engine_code": code,
                "name": meta["name"],
                "sl_tp_rule": meta["sl_tp_rule"],
                "max_hold_rule": meta["max_hold_rule"],
                "rule_summary": f"动态风控：{meta['sl_tp_rule']} | 最长持仓：{meta['max_hold_rule']}",
            }

    return None
