import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.environ.get("LIFEHUB_DB_PATH", os.path.join(DATA_DIR, "life_hub.db"))


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def ensure_db_dir() -> None:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    ensure_db_dir()
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


DEFAULT_SETTINGS: Dict[str, str] = {
    "bark_enabled": "0",
    "bark_server_url": "https://api.day.app",
    "bark_device_key": "",
    "bark_group": "LifeHub",
    "bark_sound": "bell",
    "bark_push_on_update": "1",
    "extra_push_enabled": "1",
    "extra_push_urls": "https://api.chuckfang.com/f6281445/",
    "global_proxy_url": "",
    "global_proxy_enabled": "1",
    "ctrader_oauth_use_proxy": "1",
    "bark_use_proxy": "0",
    "ctrader_client_id": "",
    "ctrader_client_secret": "",
    "ctrader_access_token": "",
    "ctrader_refresh_token": "",
    "ctrader_token_expires_at": "",
    "ctrader_auto_refresh_enabled": "1",
    "ctrader_oauth_redirect_uri": "",
    "ctrader_account_id": "",
    "ctrader_environment": "demo",
    "ctrader_auto_sync_enabled": "0",
    "ctrader_sync_interval_sec": "60",
    "ctrader_bark_push_enabled": "0",
    "ctrader_daily_summary_enabled": "1",
    "ctrader_daily_summary_delay_min": "15",
    "ctrader_daily_summary_fixed_time": "",
    "ctrader_daily_summary_skip_empty": "0",
    "ctrader_daily_summary_last_session": "",
    "ctrader_market_enabled": "1",
    "ctrader_market_symbols": "XAUUSD,EURUSD",
    "ctrader_market_api_token": "",
    "app_api_token": "",
    "app_api_token_hash": "",
    "huawei_push_enabled": "0",
    "huawei_project_id": "",
    "huawei_client_id": "",
    "huawei_key_id": "",
    "huawei_client_secret": "",
    "huawei_message_category": "WORK",
    "huawei_use_proxy": "0",
}

_RETIRED_TABLES = (
    "reminders",
    "transactions",
    "recurring_bills",
    "settlements",
    "debt_operations",
    "credit_cards",
    "loans",
    "accounts",
    "email_attachments",
    "email_messages",
    "email_accounts",
    "email_sync_logs",
    "chat_messages",
    "ibkr_equity_snapshots",
    "ibkr_positions",
    "ibkr_trades",
    "ibkr_cash_transactions",
    "ibgw_orders",
    "stock_trades",
    "grid_strategies",
    "fleet_audit_logs",
)


def init_db(seed_demo: bool = True) -> None:
    ensure_db_dir()
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ctrader_deals (
                deal_id TEXT PRIMARY KEY,
                order_id TEXT DEFAULT '',
                position_id TEXT DEFAULT '',
                account_id TEXT NOT NULL DEFAULT '',
                symbol_id INTEGER DEFAULT 0,
                symbol_name TEXT DEFAULT '',
                side TEXT DEFAULT '',
                volume REAL NOT NULL DEFAULT 0,
                price REAL NOT NULL DEFAULT 0,
                commission REAL NOT NULL DEFAULT 0,
                swap REAL NOT NULL DEFAULT 0,
                gross_profit REAL NOT NULL DEFAULT 0,
                net_profit REAL NOT NULL DEFAULT 0,
                status TEXT DEFAULT '',
                label TEXT DEFAULT '',
                comment TEXT DEFAULT '',
                executed_at TEXT NOT NULL,
                execution_ms INTEGER NOT NULL DEFAULT 0,
                is_closing INTEGER NOT NULL DEFAULT 0,
                entry_price REAL NOT NULL DEFAULT 0,
                stop_loss REAL NOT NULL DEFAULT 0,
                take_profit REAL NOT NULL DEFAULT 0,
                account_balance REAL NOT NULL DEFAULT 0,
                pushed_at TEXT DEFAULT '',
                raw_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS phone_numbers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                label TEXT NOT NULL,
                phone_number TEXT NOT NULL,
                country_region TEXT NOT NULL DEFAULT '中国大陆 (+86)',
                carrier TEXT DEFAULT '',
                sim_type TEXT NOT NULL DEFAULT 'physical',
                device_slot TEXT DEFAULT '',
                monthly_fee REAL NOT NULL DEFAULT 0,
                currency TEXT NOT NULL DEFAULT 'CNY',
                cny_rate REAL NOT NULL DEFAULT 1.0,
                balance REAL NOT NULL DEFAULT 0,
                extra_comm_cost REAL NOT NULL DEFAULT 0,
                total_comm_spent REAL NOT NULL DEFAULT 0,
                billing_day INTEGER NOT NULL DEFAULT 1,
                keep_alive_rule TEXT DEFAULT '',
                keep_alive_cycle_days INTEGER NOT NULL DEFAULT 0,
                remind_before_days INTEGER NOT NULL DEFAULT 7,
                last_keep_alive_date TEXT DEFAULT '',
                next_keep_alive_date TEXT DEFAULT '',
                keep_alive_notified_date TEXT DEFAULT '',
                expiry_date TEXT DEFAULT '',
                bound_services TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                parent_phone_id INTEGER REFERENCES phone_numbers(id) ON DELETE SET NULL,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS auth_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS auth_sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES auth_users(id) ON DELETE CASCADE,
                username TEXT NOT NULL,
                remember_me INTEGER NOT NULL DEFAULT 1,
                user_agent TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS app_devices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                push_token TEXT NOT NULL UNIQUE,
                device_name TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS app_inbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                body TEXT NOT NULL DEFAULT '',
                group_name TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT '',
                reminder_id INTEGER,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_app_inbox_created ON app_inbox(created_at DESC, id DESC);
            """
        )

        from .services.hsbc_sync_service import ensure_hsbc_tables

        ensure_hsbc_tables(conn)

        from .services.auth_service import ensure_env_auth_user

        ensure_env_auth_user(conn)

        # Safe column migration for existing databases
        phone_cols = {r["name"] for r in conn.execute("PRAGMA table_info(phone_numbers)").fetchall()}
        if "remind_before_days" not in phone_cols:
            conn.execute("ALTER TABLE phone_numbers ADD COLUMN remind_before_days INTEGER NOT NULL DEFAULT 7")
        if "parent_phone_id" not in phone_cols:
            conn.execute("ALTER TABLE phone_numbers ADD COLUMN parent_phone_id INTEGER REFERENCES phone_numbers(id) ON DELETE SET NULL")
        if "keep_alive_notified_date" not in phone_cols:
            conn.execute("ALTER TABLE phone_numbers ADD COLUMN keep_alive_notified_date TEXT DEFAULT ''")

        ctrader_cols = {r["name"] for r in conn.execute("PRAGMA table_info(ctrader_deals)").fetchall()}
        if "label" not in ctrader_cols:
            conn.execute("ALTER TABLE ctrader_deals ADD COLUMN label TEXT DEFAULT ''")
        if "comment" not in ctrader_cols:
            conn.execute("ALTER TABLE ctrader_deals ADD COLUMN comment TEXT DEFAULT ''")
        if "execution_ms" not in ctrader_cols:
            conn.execute("ALTER TABLE ctrader_deals ADD COLUMN execution_ms INTEGER NOT NULL DEFAULT 0")
        if "is_closing" not in ctrader_cols:
            conn.execute("ALTER TABLE ctrader_deals ADD COLUMN is_closing INTEGER NOT NULL DEFAULT 0")
        if "entry_price" not in ctrader_cols:
            conn.execute("ALTER TABLE ctrader_deals ADD COLUMN entry_price REAL NOT NULL DEFAULT 0")
        if "stop_loss" not in ctrader_cols:
            conn.execute("ALTER TABLE ctrader_deals ADD COLUMN stop_loss REAL NOT NULL DEFAULT 0")
        if "take_profit" not in ctrader_cols:
            conn.execute("ALTER TABLE ctrader_deals ADD COLUMN take_profit REAL NOT NULL DEFAULT 0")
        if "account_balance" not in ctrader_cols:
            conn.execute("ALTER TABLE ctrader_deals ADD COLUMN account_balance REAL NOT NULL DEFAULT 0")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ctrader_deals_exec_ms ON ctrader_deals(account_id, execution_ms DESC)")

        # Migrate legacy ctrader_oauth_proxy -> global_proxy_url before dropping retired keys
        gp_row = conn.execute("SELECT value FROM settings WHERE key = 'global_proxy_url'").fetchone()
        if gp_row and not (gp_row["value"] or "").strip():
            for legacy_k in ("ctrader_oauth_proxy", "ibkr_proxy_url"):
                leg_row = conn.execute("SELECT value FROM settings WHERE key = ?", (legacy_k,)).fetchone()
                leg_val = (leg_row["value"] or "").strip() if leg_row else ""
                if leg_val:
                    conn.execute(
                        "UPDATE settings SET value = ?, updated_at = ? WHERE key = 'global_proxy_url'",
                        (leg_val, now_iso()),
                    )
                    break

        # Clean up retired feature tables & settings keys
        for table_name in _RETIRED_TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table_name}")
        conn.execute(
            """DELETE FROM settings WHERE
               key LIKE 'fleet_audit_%'
               OR key LIKE 'ai_%'
               OR key LIKE 'siyuan_%'
               OR key LIKE 'mcp_%'
               OR key LIKE 'email_%'
               OR key LIKE 'ibkr_%'
               OR key LIKE 'ibgw_%'
               OR key IN ('bark_push_on_create', 'bark_due_advance_min', 'ctrader_oauth_proxy')"""
        )

        ts = now_iso()
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                (k, v, ts),
            )

        # One-time migration: turn off legacy real-time per-deal cTrader Bark push in favor of daily summary
        mig_row = conn.execute("SELECT value FROM settings WHERE key = 'ctrader_realtime_push_defaulted_off_v1'").fetchone()
        if not mig_row:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES ('ctrader_bark_push_enabled', '0', ?)",
                (ts,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES ('ctrader_realtime_push_defaulted_off_v1', '1', ?)",
                (ts,),
            )

        # One-time migration: retain only cTrader deals from 2026-12-01 onwards
        cutoff_mig = conn.execute("SELECT value FROM settings WHERE key = 'ctrader_min_20261201_cleanup_v2'").fetchone()
        if not cutoff_mig:
            min_dec_ms = int(datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone(timedelta(hours=8))).timestamp() * 1000)
            conn.execute(
                """
                DELETE FROM ctrader_deals
                WHERE (execution_ms > 0 AND execution_ms < ?)
                   OR ((execution_ms IS NULL OR execution_ms <= 0) AND substr(executed_at, 1, 10) < '2026-12-01')
                """,
                (min_dec_ms,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES ('ctrader_min_20261201_cleanup_v2', '1', ?)",
                (ts,),
            )

        if seed_demo:
            seeded_flag = conn.execute("SELECT value FROM settings WHERE key = 'demo_seeded'").fetchone()
            if not seeded_flag:
                phone_count = conn.execute("SELECT COUNT(*) FROM phone_numbers").fetchone()[0]
                if phone_count == 0:
                    _seed_demo_data(conn)
                conn.execute(
                    "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES ('demo_seeded', '1', ?)",
                    (ts,),
                )


def _seed_demo_data(conn: sqlite3.Connection) -> None:
    now = datetime.now().astimezone()
    ts = now.isoformat(timespec="seconds")
    phones_data = [
        (
            "大陆主力号",
            "13800138000",
            "中国大陆 (+86)",
            "中国移动",
            "physical",
            "主力 iPhone 卡槽1",
            39.0,
            "CNY",
            1.0,
            128.5,
            12.0,
            240.0,
            1,
            "正常月租扣费即可，无需额外保号动作",
            0,
            now.strftime("%Y-%m-%d"),
            "",
            "",
            "微信、支付宝、招商银行、12306",
            "active",
            "已开通国际漫游接收短信",
            ts,
            ts,
        ),
        (
            "港卡保号副卡",
            "+852 6123 4567",
            "中国香港 (+852)",
            "ClubSIM",
            "esim",
            "主力 iPhone eSIM",
            0.0,
            "HKD",
            0.93,
            56.0,
            6.0,
            56.0,
            1,
            "每 365 天购买一次 HK$6 短信包即可续期保号",
            365,
            (now - timedelta(days=355)).strftime("%Y-%m-%d"),
            (now + timedelta(days=10)).strftime("%Y-%m-%d"),
            (now + timedelta(days=10)).strftime("%Y-%m-%d"),
            "Apple ID、港股券商、海外银行验证码",
            "standby",
            "平时关闭数据漫游，仅收验证码",
            ts,
            ts,
        ),
    ]
    conn.executemany(
        """INSERT INTO phone_numbers
        (label, phone_number, country_region, carrier, sim_type, device_slot, monthly_fee, currency, cny_rate, balance, extra_comm_cost, total_comm_spent, billing_day, keep_alive_rule, keep_alive_cycle_days, last_keep_alive_date, next_keep_alive_date, expiry_date, bound_services, status, notes, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        phones_data,
    )


def get_all_settings() -> Dict[str, str]:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        result = dict(DEFAULT_SETTINGS)
        for row in rows:
            result[row["key"]] = row["value"]
        return result


def update_settings(updates: Dict[str, Any]) -> Dict[str, str]:
    if "app_api_token" in updates and updates.get("app_api_token") is not None:
        updates = dict(updates)
        token = str(updates.get("app_api_token") or "").strip()
        updates["app_api_token"] = token
        updates["app_api_token_hash"] = hashlib.sha256(token.encode("utf-8")).hexdigest() if token else ""
    ts = now_iso()
    with get_conn() as conn:
        for k, v in updates.items():
            if v is None:
                continue
            val_str = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
            conn.execute(
                """INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
                (k, val_str, ts),
            )
    return get_all_settings()


def reset_all_data(reseed: bool = False) -> None:
    ts = now_iso()
    with get_conn() as conn:
        conn.executescript(
            """
            DELETE FROM phone_numbers;
            DELETE FROM app_inbox;
            DELETE FROM app_devices;
            """
        )
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES ('demo_seeded', '1', ?)",
            (ts,),
        )
        if reseed:
            _seed_demo_data(conn)
