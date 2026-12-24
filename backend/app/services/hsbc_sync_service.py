"""HSBC Gmail sync, dashboard assembly, grid settings, and daily scheduler helpers."""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from ..db import get_all_settings, get_conn, now_iso, update_settings
from .bark_service import has_any_push_channel
from .hsbc_bark import send_hsbc_bark_notification
from .hsbc_fifo import apply_quotes_to_holdings, compute_fifo_ledger
from .hsbc_gmail_imap import (
    fetch_hsbc_imap_messages_async,
    get_imap_credentials,
    get_imap_status,
)
from .hsbc_gmail_oauth import (
    extract_gmail_bodies,
    fetch_gmail_message,
    get_gmail_connection,
    get_valid_access_token,
    google_oauth_configured,
    list_hsbc_executed_messages,
)
from .hsbc_parser import is_hsbc_sender
from .hsbc_grid import DEFAULT_GRID_SETTINGS, merge_grid_rows
from .hsbc_parser import parse_hsbc_execution_email
from .hsbc_quotes import fetch_quotes

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
_sync_lock = asyncio.Lock()


def ensure_hsbc_tables(conn: Any) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS hsbc_trades (
            order_id TEXT PRIMARY KEY,
            symbol TEXT NOT NULL,
            name TEXT DEFAULT '',
            side TEXT NOT NULL,
            quantity REAL NOT NULL,
            price REAL NOT NULL,
            currency TEXT NOT NULL DEFAULT 'USD',
            executed_at TEXT NOT NULL,
            message_id TEXT DEFAULT '',
            subject TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_hsbc_trades_exec ON hsbc_trades(executed_at ASC, order_id ASC);
        CREATE INDEX IF NOT EXISTS idx_hsbc_trades_symbol ON hsbc_trades(symbol, executed_at ASC);

        CREATE TABLE IF NOT EXISTS hsbc_grid_settings (
            symbol TEXT PRIMARY KEY,
            step REAL NOT NULL DEFAULT 1,
            shares_per_level REAL NOT NULL DEFAULT 1,
            active INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS hsbc_module_state (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    ts = now_iso()
    for item in DEFAULT_GRID_SETTINGS:
        conn.execute(
            """
            INSERT OR IGNORE INTO hsbc_grid_settings (symbol, step, shares_per_level, active, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (item["symbol"], item["step"], item["shares_per_level"], item["active"], ts),
        )
    conn.execute(
        "INSERT OR IGNORE INTO hsbc_module_state (key, value, updated_at) VALUES ('bark_daily_enabled', '1', ?)",
        (ts,),
    )


def _state_get(conn: Any, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM hsbc_module_state WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else default


def _state_set(conn: Any, key: str, value: str) -> None:
    conn.execute(
        """
        INSERT INTO hsbc_module_state (key, value, updated_at) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
        """,
        (key, value, now_iso()),
    )


def list_trades(symbol: str = "") -> List[Dict[str, Any]]:
    with get_conn() as conn:
        ensure_hsbc_tables(conn)
        if symbol:
            rows = conn.execute(
                "SELECT * FROM hsbc_trades WHERE symbol = ? ORDER BY executed_at ASC, order_id ASC",
                (symbol.upper(),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM hsbc_trades ORDER BY executed_at ASC, order_id ASC"
            ).fetchall()
    return [dict(r) for r in rows]


def list_grid_settings() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        ensure_hsbc_tables(conn)
        traded = [
            str(r["symbol"]).upper()
            for r in conn.execute("SELECT DISTINCT symbol FROM hsbc_trades").fetchall()
        ]
        ts = now_iso()
        for symbol in traded:
            conn.execute(
                """
                INSERT OR IGNORE INTO hsbc_grid_settings (symbol, step, shares_per_level, active, updated_at)
                VALUES (?, 1, 1, 0, ?)
                """,
                (symbol, ts),
            )
        rows = conn.execute(
            "SELECT symbol, step, shares_per_level, active, updated_at FROM hsbc_grid_settings ORDER BY symbol"
        ).fetchall()
    return [dict(r) for r in rows]


def upsert_grid_setting(symbol: str, step: float, shares_per_level: float, active: bool) -> Dict[str, Any]:
    sym = (symbol or "").strip().upper()
    if not sym:
        raise ValueError("股票代码不能为空")
    if step <= 0:
        raise ValueError("网格间距必须大于 0")
    if shares_per_level <= 0:
        raise ValueError("每档股数必须大于 0")
    ts = now_iso()
    with get_conn() as conn:
        ensure_hsbc_tables(conn)
        conn.execute(
            """
            INSERT INTO hsbc_grid_settings (symbol, step, shares_per_level, active, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                step=excluded.step,
                shares_per_level=excluded.shares_per_level,
                active=excluded.active,
                updated_at=excluded.updated_at
            """,
            (sym, float(step), float(shares_per_level), 1 if active else 0, ts),
        )
        row = conn.execute("SELECT * FROM hsbc_grid_settings WHERE symbol = ?", (sym,)).fetchone()
    return dict(row)


def get_mail_connection() -> Dict[str, Any]:
    oauth = get_gmail_connection()
    imap = get_imap_status()
    mode = ""
    email = ""
    connected = False
    connected_at = ""
    if imap.get("configured"):
        mode = "imap"
        email = imap.get("email") or ""
        connected = True
        connected_at = imap.get("connected_at") or ""
    elif oauth.get("connected"):
        mode = "oauth"
        email = oauth.get("email") or ""
        connected = True
        connected_at = oauth.get("connected_at") or ""
    return {
        "connected": connected,
        "email": email,
        "mode": mode,
        "configured": bool(imap.get("configured") or oauth.get("configured")),
        "oauth_configured": bool(oauth.get("configured") or google_oauth_configured()),
        "oauth_connected": bool(oauth.get("connected")),
        "imap_configured": bool(imap.get("configured")),
        "redirect_uri": oauth.get("redirect_uri") or "",
        "connected_at": connected_at,
        "imap": imap,
        "oauth": oauth,
    }


def get_module_status() -> Dict[str, Any]:
    with get_conn() as conn:
        ensure_hsbc_tables(conn)
        last_sync_at = _state_get(conn, "last_sync_at")
        last_sync_message = _state_get(conn, "last_sync_message")
        last_sync_inserted = _state_get(conn, "last_sync_inserted", "0")
        bark_daily_enabled = _state_get(conn, "bark_daily_enabled", "1") == "1"
        last_scheduled = _state_get(conn, "last_scheduled_sync_date")
        trade_count = conn.execute("SELECT COUNT(*) FROM hsbc_trades").fetchone()[0]
    settings = get_all_settings()
    gmail = get_mail_connection()
    return {
        "gmail": gmail,
        "last_sync_at": last_sync_at,
        "last_sync_message": last_sync_message,
        "last_sync_inserted": int(last_sync_inserted or 0),
        "trade_count": int(trade_count or 0),
        "bark_daily_enabled": bark_daily_enabled,
        "bark_configured": has_any_push_channel(settings),
        "last_scheduled_sync_date": last_scheduled,
        "timezone": "Asia/Shanghai",
    }


def set_bark_daily_enabled(enabled: bool) -> Dict[str, Any]:
    with get_conn() as conn:
        ensure_hsbc_tables(conn)
        _state_set(conn, "bark_daily_enabled", "1" if enabled else "0")
    return get_module_status()


def _insert_fill(conn: Any, fill: Dict[str, Any]) -> bool:
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO hsbc_trades
            (order_id, symbol, name, side, quantity, price, currency, executed_at, message_id, subject, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            fill["order_id"],
            fill["symbol"],
            fill.get("name") or "",
            fill["side"],
            float(fill["quantity"]),
            float(fill["price"]),
            fill.get("currency") or "USD",
            fill["executed_at"],
            fill.get("message_id") or "",
            fill.get("subject") or "",
            now_iso(),
        ),
    )
    inserted = cur.rowcount > 0
    if inserted:
        conn.execute(
            """
            INSERT OR IGNORE INTO hsbc_grid_settings (symbol, step, shares_per_level, active, updated_at)
            VALUES (?, 1, 1, 0, ?)
            """,
            (fill["symbol"], now_iso()),
        )
    return inserted


async def _collect_oauth_fills() -> Tuple[int, int, int, List[Dict[str, Any]]]:
    access = await get_valid_access_token()
    message_ids = await list_hsbc_executed_messages(access)
    inserted_fills: List[Dict[str, Any]] = []
    parsed = 0
    skipped = 0
    for mid in message_ids:
        message = await fetch_gmail_message(access, mid)
        subject, sender, received_at, body = extract_gmail_bodies(message)
        if sender and not is_hsbc_sender(sender):
            skipped += 1
            continue
        fill = parse_hsbc_execution_email(
            subject=subject,
            body=body,
            sender=sender,
            received_at=received_at,
            message_id=mid,
        )
        if not fill:
            skipped += 1
            continue
        parsed += 1
        with get_conn() as conn:
            ensure_hsbc_tables(conn)
            if _insert_fill(conn, fill):
                inserted_fills.append(fill)
    return len(message_ids), parsed, skipped, inserted_fills


async def _collect_imap_fills() -> Tuple[int, int, int, List[Dict[str, Any]]]:
    messages = await fetch_hsbc_imap_messages_async()
    inserted_fills: List[Dict[str, Any]] = []
    parsed = 0
    skipped = 0
    for item in messages:
        sender = item.get("sender") or ""
        if sender and not is_hsbc_sender(sender):
            skipped += 1
            continue
        fill = parse_hsbc_execution_email(
            subject=item.get("subject") or "",
            body=item.get("body") or "",
            sender=sender,
            received_at=item.get("received_at") or "",
            message_id=item.get("message_id") or "",
        )
        if not fill:
            skipped += 1
            continue
        parsed += 1
        with get_conn() as conn:
            ensure_hsbc_tables(conn)
            if _insert_fill(conn, fill):
                inserted_fills.append(fill)
    return len(messages), parsed, skipped, inserted_fills


async def sync_hsbc_emails(*, trigger: str = "manual") -> Dict[str, Any]:
    async with _sync_lock:
        imap_ready = bool(get_imap_credentials())
        oauth = get_gmail_connection()
        if imap_ready:
            scanned, parsed, skipped, inserted_fills = await _collect_imap_fills()
            source = "IMAP"
        elif oauth.get("connected"):
            scanned, parsed, skipped, inserted_fills = await _collect_oauth_fills()
            source = "OAuth"
        else:
            raise RuntimeError("尚未连接 Gmail。请到系统设置填写 Gmail 地址和应用专用密码，或在已配置 Google OAuth 时完成授权。")

        msg = f"通过 {source} 扫描 {scanned} 封全部执行邮件，解析 {parsed} 笔，新增 {len(inserted_fills)} 笔"
        with get_conn() as conn:
            ensure_hsbc_tables(conn)
            _state_set(conn, "last_sync_at", datetime.now(SHANGHAI_TZ).isoformat(timespec="seconds"))
            _state_set(conn, "last_sync_message", msg)
            _state_set(conn, "last_sync_inserted", str(len(inserted_fills)))
            _state_set(conn, "last_sync_trigger", trigger)
        dashboard = await build_dashboard(refresh_quotes=True)
        dashboard["sync"] = {
            "ok": True,
            "scanned": scanned,
            "parsed": parsed,
            "inserted": len(inserted_fills),
            "skipped": skipped,
            "new_fills": inserted_fills,
            "message": msg,
            "trigger": trigger,
        }
        dashboard["new_fills"] = inserted_fills
        return dashboard


async def build_dashboard(*, refresh_quotes: bool = True, symbol: str = "") -> Dict[str, Any]:
    trades = list_trades()
    ledger = compute_fifo_ledger(trades)
    settings = list_grid_settings()
    symbols = {h["symbol"] for h in ledger["holdings"]} | {s["symbol"] for s in settings}
    quotes: Dict[str, Dict[str, Any]] = {}
    quote_error = ""
    if refresh_quotes and symbols:
        try:
            quotes = await fetch_quotes(sorted(symbols))
        except Exception as exc:
            quote_error = str(exc)
    holdings, money = apply_quotes_to_holdings(ledger["holdings"], quotes)
    grid_rows = merge_grid_rows(holdings, settings)
    trade_rows = ledger["trades"]
    if symbol:
        trade_rows = [t for t in trade_rows if t.get("symbol") == symbol.upper()]
        grid_rows = [r for r in grid_rows if r.get("symbol") == symbol.upper()]
        holdings = [h for h in holdings if h.get("symbol") == symbol.upper()]

    status = get_module_status()
    summary = {
        "market_value": money.get("market_value") or 0.0,
        "cost_basis": money.get("cost_basis") or 0.0,
        "unrealized_pnl": money.get("unrealized_pnl") or 0.0,
        "unrealized_pnl_pct": money.get("unrealized_pnl_pct"),
        "realized_pnl": ledger.get("realized_pnl") or 0.0,
        "trade_count": len(ledger["trades"]),
        "open_symbols": sum(1 for h in ledger["holdings"] if not h.get("closed")),
    }
    return {
        "status": status,
        "summary": summary,
        "holdings": holdings,
        "grid": grid_rows,
        "recommendations": grid_rows,
        "trades": list(reversed(trade_rows)),
        "settings": settings,
        "quotes": quotes,
        "quote_error": quote_error,
        "generated_at": datetime.now(SHANGHAI_TZ).isoformat(timespec="seconds"),
    }


def should_run_scheduled_sync(now: Optional[datetime] = None) -> bool:
    current = now.astimezone(SHANGHAI_TZ) if now else datetime.now(SHANGHAI_TZ)
    if current.weekday() >= 5:
        return False
    if current.hour != 21:
        return False
    today = current.strftime("%Y-%m-%d")
    with get_conn() as conn:
        ensure_hsbc_tables(conn)
        last = _state_get(conn, "last_scheduled_sync_date")
    return last != today


def mark_scheduled_sync_done(now: Optional[datetime] = None) -> None:
    current = now.astimezone(SHANGHAI_TZ) if now else datetime.now(SHANGHAI_TZ)
    with get_conn() as conn:
        ensure_hsbc_tables(conn)
        _state_set(conn, "last_scheduled_sync_date", current.strftime("%Y-%m-%d"))


async def run_scheduled_sync_and_push() -> Dict[str, Any]:
    dashboard = await sync_hsbc_emails(trigger="scheduled")
    mark_scheduled_sync_done()
    bark_result: Dict[str, Any] = {"ok": False, "skipped": True, "message": "每日 Bark 推送已关闭"}
    status = get_module_status()
    if status.get("bark_daily_enabled"):
        bark_result = await send_hsbc_bark_notification(
            dashboard,
            new_fills=dashboard.get("new_fills") or [],
            test=False,
            force=False,
        )
    dashboard["bark"] = bark_result
    return dashboard


async def hsbc_daily_sync_loop() -> None:
    await asyncio.sleep(20.0)
    while True:
        try:
            if should_run_scheduled_sync():
                gmail = get_mail_connection()
                if gmail.get("connected"):
                    await run_scheduled_sync_and_push()
                else:
                    mark_scheduled_sync_done()
        except Exception:
            pass
        await asyncio.sleep(30.0)
