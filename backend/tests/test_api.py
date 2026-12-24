import os
import tempfile
import unittest

# Isolate DB for tests
tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
tmp_db.close()
os.environ["LIFEHUB_DB_PATH"] = tmp_db.name

from fastapi.testclient import TestClient  # noqa: E402
from app.db import init_db, reset_all_data  # noqa: E402
from app.main import app  # noqa: E402


class TestLifeHubAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db(seed_demo=True)
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        if os.path.exists(tmp_db.name):
            os.remove(tmp_db.name)

    def test_00_auth_setup_login_and_protection(self):
        # Unauthenticated requests to protected APIs must be rejected
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        self.assertEqual(self.client.get("/api/ctrader/deals").status_code, 401)
        self.assertEqual(self.client.get("/api/settings").status_code, 401)

        st0 = self.client.get("/api/auth/status")
        self.assertEqual(st0.status_code, 200)
        self.assertFalse(st0.json()["authenticated"])
        self.assertTrue(st0.json()["setup_required"])

        # First-time setup
        setup_resp = self.client.post(
            "/api/auth/setup",
            json={"username": "admin", "password": "initial_password_123"},
        )
        self.assertEqual(setup_resp.status_code, 200)
        self.assertEqual(setup_resp.json()["username"], "admin")

        # Subsequent setup must be forbidden
        second_setup = self.client.post(
            "/api/auth/setup",
            json={"username": "hacker", "password": "hack_password_123"},
        )
        self.assertEqual(second_setup.status_code, 403)

        # Separate client tests brute-force rate limiting & login
        anon = TestClient(app)
        for _ in range(4):
            bad = anon.post(
                "/api/auth/login",
                json={"username": "admin", "password": "wrong_password"},
                headers={"x-forwarded-for": "198.51.100.42"},
            )
            self.assertEqual(bad.status_code, 401)
        locked = anon.post(
            "/api/auth/login",
            json={"username": "admin", "password": "wrong_password"},
            headers={"x-forwarded-for": "198.51.100.42"},
        )
        self.assertEqual(locked.status_code, 429)

        # Login from normal IP succeeds
        ok_login = anon.post(
            "/api/auth/login",
            json={"username": "admin", "password": "initial_password_123", "remember_me": True},
            headers={"x-forwarded-for": "198.51.100.99"},
        )
        self.assertEqual(ok_login.status_code, 200)
        self.assertEqual(anon.get("/api/ctrader/deals").status_code, 200)

        # Change password on self.client revokes anon's session
        chg = self.client.post(
            "/api/auth/change-password",
            json={"current_password": "initial_password_123", "new_password": "new_password_456"},
        )
        self.assertEqual(chg.status_code, 200)
        self.assertGreaterEqual(chg.json()["revoked_other_sessions"], 1)
        self.assertEqual(anon.get("/api/ctrader/deals").status_code, 401)

        # Logout and re-login with new password on self.client
        self.assertEqual(self.client.post("/api/auth/logout").status_code, 200)
        self.assertEqual(self.client.get("/api/ctrader/deals").status_code, 401)
        relogin = self.client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "new_password_456", "remember_me": True},
            headers={"x-forwarded-for": "198.51.100.99"},
        )
        self.assertEqual(relogin.status_code, 200)

    def test_06_frontend_static_served(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("LifeHub", resp.text)

    def test_09_phone_number_management_and_keep_alive(self):
        from datetime import datetime, timedelta

        last_ka = (datetime.now() - timedelta(days=170)).strftime("%Y-%m-%d")
        created = self.client.post(
            "/api/phone-numbers",
            json={
                "label": "英国保号卡",
                "phone_number": "+44 7700 900123",
                "country_region": "英国 (+44)",
                "carrier": "giffgaff",
                "sim_type": "esim",
                "monthly_fee": 6.0,
                "currency": "GBP",
                "cny_rate": 9.15,
                "balance": 15.0,
                "keep_alive_rule": "每180天发一条短信保号",
                "keep_alive_cycle_days": 180,
                "remind_before_days": 15,
                "last_keep_alive_date": last_ka,
                "bound_services": "Wise, 银行验证码",
            },
        )
        self.assertEqual(created.status_code, 200)
        phone = created.json()
        self.assertLessEqual(phone["keep_alive_days_left"], 15)

        listing = self.client.get("/api/phone-numbers").json()
        self.assertGreaterEqual(listing["summary"]["urgent_keep_alive_count"], 1)

        sync_rem = self.client.post("/api/phone-numbers/sync-reminders?within_days=15").json()
        self.assertGreaterEqual(sync_rem["created_count"], 1)

        cost_res = self.client.post(
            f"/api/phone-numbers/{phone['id']}/record-cost",
            json={"kind": "extra_cost", "amount": 0.3, "description": "发送保号短信"},
        )
        self.assertEqual(cost_res.status_code, 200)
        self.assertEqual(cost_res.json()["phone"]["extra_comm_cost"], 0.3)

        ka_res = self.client.post(f"/api/phone-numbers/{phone['id']}/keep-alive")
        self.assertEqual(ka_res.status_code, 200)
        self.assertGreater(ka_res.json()["keep_alive_days_left"], 150)

    def test_10_philippines_auto_advance_reminder_and_topup_keep_alive(self):
        from datetime import datetime, timedelta

        last_ka = (datetime.now() - timedelta(days=350)).strftime("%Y-%m-%d")
        ph_res = self.client.post(
            "/api/phone-numbers",
            json={
                "label": "菲律宾 Globe 主号",
                "phone_number": "+63 917 123 4567",
                "country_region": "菲律宾 (+63)",
                "carrier": "Globe",
                "sim_type": "physical",
                "monthly_fee": 0.0,
                "currency": "PHP",
                "cny_rate": 0.125,
                "balance": 20.0,
                "keep_alive_rule": "每 365 天至少充值一次 ₱50 防止销号",
                "keep_alive_cycle_days": 365,
                "remind_before_days": 20,
                "last_keep_alive_date": last_ka,
            },
        )
        self.assertEqual(ph_res.status_code, 200)
        ph = ph_res.json()
        self.assertEqual(ph["remind_before_days"], 20)
        self.assertLessEqual(ph["keep_alive_days_left"], 20)

        # Urgent alert should trigger on keep-alive sync without needing reminders table
        sync_res = self.client.post("/api/phone-numbers/sync-reminders?within_days=20").json()
        self.assertTrue(any("菲律宾 Globe 主号" in r["title"] for r in sync_res["reminders"]))

        # Top up with mark_keep_alive=True -> advances keep-alive and clears urgent flag
        topup = self.client.post(
            f"/api/phone-numbers/{ph['id']}/record-cost",
            json={
                "kind": "topup",
                "amount": 50.0,
                "description": "Globe 充值保号",
                "mark_keep_alive": True,
            },
        )
        self.assertEqual(topup.status_code, 200)
        self.assertEqual(topup.json()["phone"]["balance"], 70.0)
        self.assertGreater(topup.json()["phone"]["keep_alive_days_left"], 350)

    def test_12_phone_number_subcards(self):
        primary = self.client.post(
            "/api/phone-numbers",
            json={
                "label": "移动主卡",
                "phone_number": "+86 13800138000",
                "country_region": "中国大陆 (+86)",
                "carrier": "中国移动",
                "monthly_fee": 99.0,
            },
        ).json()
        sub = self.client.post(
            "/api/phone-numbers",
            json={
                "label": "移动副卡1",
                "phone_number": "+86 13800138001",
                "country_region": "中国大陆 (+86)",
                "carrier": "中国移动",
                "monthly_fee": 10.0,
                "parent_phone_id": primary["id"],
            },
        )
        self.assertEqual(sub.status_code, 200)
        sub_id = sub.json()["id"]

        # Reject nesting a sub-card under another sub-card
        nested = self.client.post(
            "/api/phone-numbers",
            json={
                "label": "套娃副卡",
                "phone_number": "+86 13800138002",
                "parent_phone_id": sub_id,
            },
        )
        self.assertEqual(nested.status_code, 400)

        # Listing enriches parent & sub_cards metadata
        listing = self.client.get("/api/phone-numbers").json()
        self.assertGreaterEqual(listing["summary"]["sub_card_count"], 1)
        p_item = next(p for p in listing["items"] if p["id"] == primary["id"])
        s_item = next(p for p in listing["items"] if p["id"] == sub_id)
        self.assertEqual(p_item["sub_cards_count"], 1)
        self.assertEqual(p_item["sub_cards"][0]["id"], sub_id)
        self.assertEqual(s_item["parent_phone_id"], primary["id"])
        self.assertEqual(s_item["parent_label"], "移动主卡")

        # Deleting primary detaches sub-card cleanly instead of failing or deleting sub-card
        self.assertEqual(self.client.delete(f"/api/phone-numbers/{primary['id']}").status_code, 200)
        listing_after = self.client.get("/api/phone-numbers").json()
        s_after = next(p for p in listing_after["items"] if p["id"] == sub_id)
        self.assertIsNone(s_after["parent_phone_id"])

    def test_14_ctrader_live_market_ticks_and_external_apis(self):
        from app.services.ctrader_market_service import _CTraderSpotClient, market_service
        from ctrader_open_api.messages import OpenApiMessages_pb2 as msg_pb

        # Reset in-memory market state for deterministic assertions
        market_service.market_cache.clear()
        market_service.tick_counts.clear()
        market_service.recent_ticks.clear()
        self.client.put("/api/settings", json={"ctrader_market_api_token": ""})

        # 1. Decode ProtoOASpotEvent with partial bid/ask updates
        received = []
        spot_client = _CTraderSpotClient("id", "sec", "tok", "123", "demo", on_tick=received.append)
        spot_client._id_to_symbol[1] = "XAUUSD.PRO"
        spot_client._handle_spot_event(msg_pb.ProtoOASpotEvent(symbolId=1, bid=265055000))
        self.assertEqual(len(received), 0)  # Ask not known yet
        spot_client._handle_spot_event(msg_pb.ProtoOASpotEvent(symbolId=1, bid=265055000, ask=265085000, timestamp=1740000000123))
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0]["symbol"], "XAUUSD.PRO")
        self.assertEqual(received[0]["bid"], 2650.55)
        self.assertEqual(received[0]["ask"], 2650.85)
        self.assertEqual(received[0]["spread"], 0.3)

        # Feed ticks into market_service
        market_service.on_tick_received(received[0])
        market_service.on_tick_received(
            {
                "source": "ctrader",
                "symbol": "EURUSD",
                "bid": 1.0851,
                "ask": 1.0853,
                "spread": 0.0002,
                "timestamp": 1740000000500,
                "datetime_utc": "2026-11-21 12:00:00.500",
            }
        )

        # 2. External public endpoints (/status, /quotes, /quote/{symbol}) work without login
        anon = TestClient(app)
        st = anon.get("/status")
        self.assertEqual(st.status_code, 200)
        self.assertEqual(st.json()["tick_counts"]["XAUUSD.PRO"], 1)

        quotes = anon.get("/quotes")
        self.assertEqual(quotes.status_code, 200)
        self.assertEqual(quotes.json()["count"], 2)
        self.assertEqual(quotes.json()["data"]["XAUUSD.PRO"]["bid"], 2650.55)

        # Prefix match XAUUSD -> XAUUSD.PRO
        single = anon.get("/quote/XAUUSD")
        self.assertEqual(single.status_code, 200)
        self.assertEqual(single.json()["data"]["symbol"], "XAUUSD.PRO")
        self.assertEqual(anon.get("/quote/UNKNOWN").status_code, 404)

        # 3. Authenticated LifeHub UI endpoints
        mkt_st = self.client.get("/api/ctrader/market/status")
        self.assertEqual(mkt_st.status_code, 200)
        self.assertEqual(mkt_st.json()["total_ticks"], 2)

        recent = self.client.get("/api/ctrader/market/ticks?symbol=XAUUSD&limit=10")
        self.assertEqual(recent.status_code, 200)
        self.assertEqual(len(recent.json()["ticks"]), 1)
        self.assertEqual(recent.json()["ticks"][0]["symbol"], "XAUUSD.PRO")

        # 4. Token protection when ctrader_market_api_token is configured
        self.client.put("/api/settings", json={"ctrader_market_api_token": "secret-mkt-token"})
        self.assertEqual(anon.get("/quotes").status_code, 401)
        self.assertEqual(anon.get("/status").status_code, 401)
        self.assertEqual(anon.get("/quote/XAUUSD").status_code, 401)
        self.assertEqual(
            anon.get("/quotes", headers={"Authorization": "Bearer secret-mkt-token"}).status_code,
            200,
        )
        self.assertEqual(anon.get("/quote/XAUUSD?token=secret-mkt-token").status_code, 200)
        # Authenticated LifeHub session user still allowed
        self.assertEqual(self.client.get("/quotes").status_code, 200)

        # 5. WebSocket /ws/{symbol} receives live ticks
        with anon.websocket_connect("/ws/XAUUSD?token=secret-mkt-token") as ws:
            market_service.on_tick_received(
                {
                    "source": "ctrader",
                    "symbol": "XAUUSD.PRO",
                    "bid": 2651.1,
                    "ask": 2651.4,
                    "spread": 0.3,
                    "timestamp": 1740000001000,
                    "datetime_utc": "2026-11-21 12:00:01.000",
                }
            )
            msg = ws.receive_json()
            self.assertEqual(msg["symbol"], "XAUUSD.PRO")
            self.assertEqual(msg["bid"], 2651.1)

        # Clear token setting cleanly
        self.client.put("/api/settings", json={"ctrader_market_api_token": ""})

    def test_15_ctrader_incremental_and_chunked_history_sync(self):
        from unittest.mock import patch
        from ctrader_open_api.messages import OpenApiModelMessages_pb2 as model_pb
        from app.db import get_conn
        from app.services import ctrader_service

        # Configure dummy cTrader credentials
        self.client.put(
            "/api/settings",
            json={
                "ctrader_client_id": "cid",
                "ctrader_client_secret": "csec",
                "ctrader_access_token": "tok",
                "ctrader_account_id": "999001",
                "ctrader_environment": "demo",
            },
        )
        with get_conn() as conn:
            conn.execute("DELETE FROM ctrader_deals")

        # Verify 2026-12-01 cutoff enforcement & date bounds clamping
        min_ms = ctrader_service.get_min_order_ms()
        clamped_from, clamped_to = ctrader_service.parse_date_bounds_ms("2026-10-01", "2026-12-21")
        self.assertEqual(clamped_from, min_ms)
        self.assertGreater(clamped_to - clamped_from, 19 * 86400 * 1000)
        with self.assertRaises(ValueError):
            ctrader_service.parse_date_bounds_ms("2026-10-01", "2026-11-21")

        ts_open = min_ms + 86400 * 1000 + 100000  # 2026-12-02+
        ts_close = ts_open + 50000
        ts_new = ts_open + 55000

        requested_windows = []
        label_calls = []

        orig_client_cls = ctrader_service._CTraderAsyncClient

        class FakeAsyncClient:
            def __init__(self, **kwargs):
                self.ctid_trader_account_id = 999001
                self.environment = "demo"

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return None

            async def fetch_symbols(self):
                return {1: "XAUUSD"}

            async def fetch_symbol_lot_sizes(self, symbol_ids):
                return {1: 10000}

            async def fetch_raw_deals_chunked(self, start_ms, end_ms, progress_cb=None):
                requested_windows.append((start_ms, end_ms))
                d1 = model_pb.ProtoOADeal(
                    dealId=101,
                    orderId=201,
                    positionId=301,
                    symbolId=1,
                    tradeSide=model_pb.BUY,
                    filledVolume=100,  # 1 oz = 0.01 lots for XAUUSD (lotSize=10000)
                    executionPrice=3500.0,
                    executionTimestamp=ts_open,
                    dealStatus=model_pb.FILLED,
                    moneyDigits=2,
                    commission=-8,
                )
                # Breakeven close deal (grossProfit=0, swap=-50 -> -$0.50, commission=-8 -> -$0.08)
                d2 = model_pb.ProtoOADeal(
                    dealId=102,
                    orderId=202,
                    positionId=301,
                    symbolId=1,
                    tradeSide=model_pb.SELL,
                    filledVolume=100,
                    executionPrice=3500.0,
                    executionTimestamp=ts_close,
                    dealStatus=model_pb.FILLED,
                    moneyDigits=2,
                    closePositionDetail=model_pb.ProtoOAClosePositionDetail(
                        entryPrice=3500.0,
                        grossProfit=0,
                        swap=-50,
                        commission=-8,
                        balance=1000000,
                        moneyDigits=2,
                    ),
                )
                if progress_cb:
                    progress_cb(1, 1, 2)
                if len(requested_windows) == 1:
                    return [d1, d2]
                # Second call (incremental): return d2 again (same-timestamp overlap) + new deal d3
                d3 = model_pb.ProtoOADeal(
                    dealId=103,
                    orderId=203,
                    positionId=302,
                    symbolId=1,
                    tradeSide=model_pb.BUY,
                    filledVolume=1000,
                    executionPrice=3510.0,
                    executionTimestamp=ts_new,
                    dealStatus=model_pb.FILLED,
                    moneyDigits=2,
                )
                return [d2, d3]

            async def fetch_order_labels(self, order_ids, progress_cb=None):
                label_calls.append(list(order_ids))
                res = {}
                for oid in order_ids:
                    if oid == 201:
                        res["201"] = ("GS2.1117.abc", "")
                    elif oid == 203:
                        res["203"] = ("GS2.1122.xyz", "")
                    else:
                        res[str(oid)] = ("", "")
                if progress_cb:
                    progress_cb(len(order_ids), len(order_ids))
                return res

            def decode_raw_deals(self, raw_deals, symbol_map, order_meta, lot_sizes=None):
                return orig_client_cls.decode_raw_deals(self, raw_deals, symbol_map, order_meta, lot_sizes=lot_sizes)

        with patch.object(ctrader_service, "_CTraderAsyncClient", FakeAsyncClient):
            # 1. Range historical backfill from 2026-12-01 to 2026-12-21
            r1 = self.client.post(
                "/api/ctrader/sync",
                json={
                    "mode": "range",
                    "start_date": "2026-12-01",
                    "end_date": "2026-12-21",
                    "background": False,
                },
            )
            self.assertEqual(r1.status_code, 200, r1.text)
            body1 = r1.json()
            self.assertEqual(body1["mode"], "range")
            self.assertEqual(body1["fetched"], 2)
            self.assertEqual(body1["inserted"], 2)
            self.assertEqual(body1["pushed"], 0)  # silent backfill by default

            # Verify breakeven close deal kept swap+commission (-0.58) & inherited position label
            resp1 = self.client.get("/api/ctrader/deals").json()
            deals1 = resp1["deals"]
            trades1 = resp1["trades"]
            self.assertEqual(len(deals1), 2)
            self.assertEqual(len(trades1), 1)
            self.assertEqual(trades1[0]["status"], "closed")
            self.assertEqual(trades1[0]["side"], "BUY")
            self.assertEqual(trades1[0]["volume"], 0.01)
            self.assertEqual(trades1[0]["open_price"], 3500.0)
            self.assertEqual(trades1[0]["close_price"], 3500.0)
            self.assertEqual(trades1[0]["net_profit"], -0.58)  # not double-charging opening commission
            self.assertEqual(trades1[0]["deal_count"], 2)
            close_deal = next(d for d in deals1 if d["deal_id"] == "102")
            self.assertEqual(close_deal["net_profit"], -0.58)
            self.assertEqual(close_deal["label"], "GS2.1117.abc")

            # 2. Default incremental sync starts from latest deal (ts_close) - 3s
            r2 = self.client.post("/api/ctrader/sync", json={"mode": "incremental"})
            self.assertEqual(r2.status_code, 200)
            body2 = r2.json()
            self.assertEqual(body2["sync_strategy"], "incremental_from_last")
            self.assertEqual(requested_windows[1][0], ts_close - 3000)
            self.assertEqual(body2["inserted"], 1)
            self.assertEqual(body2["updated"], 1)  # overlapping deal 102 updated without duplicating

            # Cached order 202/201 were not re-queried if labeled; only new 203 queried
            self.assertNotIn(201, label_calls[1])
            self.assertIn(203, label_calls[1])

            deals2 = self.client.get("/api/ctrader/deals").json()
            self.assertEqual(deals2["stats"]["total_deals"], 3)
            self.assertEqual(deals2["stats"]["total_trades"], 2)
            self.assertEqual(deals2["stats"]["closed_trades"], 1)
            self.assertEqual(deals2["stats"]["open_trades"], 1)
            self.assertEqual(deals2["stats"]["total_net_profit"], -0.58)

        st_resp = self.client.get("/api/ctrader/sync/status")
        self.assertEqual(st_resp.status_code, 200)
        self.assertEqual(st_resp.json()["phase"], "completed")

    def test_16_startup_version_update_bark_notification(self):
        import asyncio
        from unittest.mock import AsyncMock, patch
        from app import main as main_mod

        self.client.put(
            "/api/settings",
            json={
                "bark_enabled": "1",
                "bark_server_url": "https://api.day.app",
                "bark_device_key": "test_bark_key_upd",
                "bark_group": "LifeHub",
                "bark_push_on_update": "1",
                "extra_push_urls": "",
            },
        )

        class FakeResp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"code": 200, "message": "success"}

        with patch.dict(os.environ, {"LIFEHUB_BUILD_SHA": "dev"}):
            res_dev = asyncio.run(main_mod.check_and_notify_version_update())
            self.assertFalse(res_dev["notified"])
            self.assertEqual(res_dev["reason"], "dev_build")

        with (
            patch.dict(
                os.environ,
                {
                    "LIFEHUB_VERSION": "v1.0.0",
                    "LIFEHUB_BUILD_SHA": "a1b2c3d",
                    "LIFEHUB_BUILD_TIME": "2026-11-22 10:40:00",
                    "LIFEHUB_BUILD_MSG": "fix: 修复黄金手数换算问题",
                },
            ),
            patch("app.services.bark_service.httpx.AsyncClient.post", new=AsyncMock(return_value=FakeResp())) as mock_post,
        ):
            res1 = asyncio.run(main_mod.check_and_notify_version_update())
            self.assertTrue(res1["notified"])
            self.assertEqual(mock_post.call_count, 1)
            payload = mock_post.call_args.kwargs["json"]
            self.assertIn("v1.0.0", payload["title"])
            self.assertIn("修复：修复黄金手数换算问题", payload["body"])

            # Same version restart must not duplicate notification
            res2 = asyncio.run(main_mod.check_and_notify_version_update())
            self.assertFalse(res2["notified"])
            self.assertEqual(res2["reason"], "already_notified")
            self.assertEqual(mock_post.call_count, 1)

            health = self.client.get("/api/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json()["build"]["version"], "v1.0.0")
            self.assertEqual(health.json()["build"]["sha"], "a1b2c3d")

    def test_17_legacy_zero_volume_trade_prices_and_child_flags(self):
        from app.services.ctrader_service import group_deals_into_trades

        legacy_deals = [
            {
                "deal_id": "349451814",
                "order_id": "1",
                "position_id": "9001",
                "account_id": "100",
                "symbol_name": "XAUUSD",
                "side": "SELL",
                "volume": 0.0,
                "price": 3591.6,
                "commission": -0.07,
                "swap": 0.0,
                "gross_profit": 0.0,
                "net_profit": -0.07,
                "label": "",
                "comment": "",
                "executed_at": "2026-11-20T19:01:52+08:00",
                "execution_ms": 1795172512000,
                "is_closing": 0,
                "entry_price": 0.0,
                "pushed_at": "",
            },
            {
                "deal_id": "349465138",
                "order_id": "2",
                "position_id": "9001",
                "account_id": "100",
                "symbol_name": "XAUUSD",
                "side": "BUY",
                "volume": 0.0,
                "price": 3577.44,
                "commission": -0.14,
                "swap": 0.0,
                "gross_profit": 28.32,
                "net_profit": 28.18,
                "label": "",
                "comment": "",
                "executed_at": "2026-11-20T20:20:39+08:00",
                "execution_ms": 1795177239000,
                "is_closing": 0,
                "entry_price": 0.0,
                "pushed_at": "",
            },
        ]
        trades = group_deals_into_trades(legacy_deals)
        self.assertEqual(len(trades), 1)
        t = trades[0]
        self.assertEqual(t["status"], "closed")
        self.assertEqual(t["side"], "SELL")
        self.assertEqual(t["open_price"], 3591.6)
        self.assertEqual(t["close_price"], 3577.44)
        self.assertEqual(t["net_profit"], 28.18)
        self.assertEqual(t["deals"][0]["is_closing"], 0)
        self.assertEqual(t["deals"][1]["is_closing"], 1)

    def test_18_ctrader_oauth_exchange_and_auto_refresh(self):
        import asyncio
        import datetime
        from unittest.mock import patch
        from app.db import get_all_settings, update_settings
        from app.services import ctrader_oauth_service, ctrader_service

        self.assertEqual(
            ctrader_oauth_service.parse_oauth_code("https://life.example.com/api/ctrader/oauth/callback?code=AUTH_CODE_123&state=x"),
            "AUTH_CODE_123",
        )
        self.assertEqual(ctrader_oauth_service.parse_oauth_code("RAW_CODE_999"), "RAW_CODE_999")
        self.assertTrue(ctrader_oauth_service.is_token_expired_error("CH_ACCESS_TOKEN_INVALID: expired"))

        update_settings(
            {
                "ctrader_client_id": "cid_test_1",
                "ctrader_client_secret": "csec_test_1",
                "ctrader_account_id": "1396743",
                "ctrader_environment": "demo",
                "ctrader_auto_refresh_enabled": "1",
            }
        )

        auth_url_resp = self.client.get(
            "/api/ctrader/oauth/authorize-url",
            params={"redirect_uri": "https://life.example.com/api/ctrader/oauth/callback", "scope": "accounts"},
        )
        self.assertEqual(auth_url_resp.status_code, 200)
        auth_url = auth_url_resp.json()["url"]
        self.assertIn("https://openapi.ctrader.com/apps/auth?", auth_url)
        self.assertIn("client_id=cid_test_1", auth_url)

        calls = []

        class _MockResp:
            def __init__(self, payload, status_code=200):
                self._payload = payload
                self.status_code = status_code

            def json(self):
                return self._payload

        class _MockAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def get(self, url, params=None):
                calls.append((url, dict(params or {})))
                gt = (params or {}).get("grant_type")
                if gt == "authorization_code":
                    return _MockResp(
                        {
                            "accessToken": "AT_INITIAL_1",
                            "refreshToken": "RT_INITIAL_1",
                            "expiresIn": 2628000,
                            "tokenType": "bearer",
                        }
                    )
                if gt == "refresh_token":
                    n = len(calls)
                    return _MockResp(
                        {
                            "accessToken": f"AT_ROTATED_{n}",
                            "refreshToken": f"RT_ROTATED_{n}",
                            "expiresIn": 2628000,
                            "tokenType": "bearer",
                        }
                    )
                return _MockResp({"errorCode": "INVALID_GRANT"}, status_code=400)

        with patch("app.services.ctrader_oauth_service.httpx.AsyncClient", _MockAsyncClient):
            ex_resp = self.client.post(
                "/api/ctrader/oauth/exchange",
                json={
                    "code_or_url": "https://life.example.com/api/ctrader/oauth/callback?code=CODE_ABC",
                    "redirect_uri": "https://life.example.com/api/ctrader/oauth/callback",
                },
            )
            self.assertEqual(ex_resp.status_code, 200)
            self.assertTrue(ex_resp.json()["ok"])
            self.assertTrue(ex_resp.json()["has_refresh_token"])

            cfg1 = get_all_settings()
            self.assertEqual(cfg1["ctrader_access_token"], "AT_INITIAL_1")
            self.assertEqual(cfg1["ctrader_refresh_token"], "RT_INITIAL_1")
            self.assertEqual(cfg1["ctrader_oauth_redirect_uri"], "https://life.example.com/api/ctrader/oauth/callback")

            # Still valid (> 5 days remaining) -> skip proactive refresh
            check_valid = asyncio.run(ctrader_oauth_service.ensure_fresh_ctrader_token())
            self.assertFalse(check_valid["refreshed"])
            self.assertEqual(check_valid["reason"], "still_valid")

            # Expire within 2 days -> proactive auto-refresh rotates token
            soon_exp = (datetime.datetime.now().astimezone() + datetime.timedelta(days=2)).isoformat(timespec="seconds")
            update_settings({"ctrader_token_expires_at": soon_exp})
            check_renew = asyncio.run(ctrader_oauth_service.ensure_fresh_ctrader_token())
            self.assertTrue(check_renew["refreshed"])
            cfg2 = get_all_settings()
            self.assertEqual(cfg2["ctrader_access_token"], "AT_ROTATED_2")
            self.assertEqual(cfg2["ctrader_refresh_token"], "RT_ROTATED_2")

            # Reactive recovery inside _connect_with_auto_refresh on CH_ACCESS_TOKEN_INVALID
            seen_tokens = []

            class _FakeCTraderClient:
                def __init__(self, **creds):
                    self.access_token = creds["access_token"]

                async def __aenter__(self):
                    seen_tokens.append(self.access_token)
                    if len(seen_tokens) == 1:
                        raise RuntimeError("cTrader error CH_ACCESS_TOKEN_INVALID: Access token expired")
                    return self

                async def __aexit__(self, exc_type, exc, tb):
                    return False

            with patch.object(ctrader_service, "_CTraderAsyncClient", _FakeCTraderClient):
                client, new_cfg = asyncio.run(ctrader_service._connect_with_auto_refresh(get_all_settings()))
                self.assertEqual(seen_tokens, ["AT_ROTATED_2", "AT_ROTATED_3"])
                self.assertEqual(client.access_token, "AT_ROTATED_3")
                self.assertEqual(new_cfg["ctrader_refresh_token"], "RT_ROTATED_3")

        # Verify proxy parameter forwarding and descriptive network timeout error
        import httpx as _httpx

        proxy_seen = []

        class _MockTimeoutClient:
            def __init__(self, *args, **kwargs):
                proxy_seen.append(kwargs.get("proxy"))

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def get(self, url, params=None):
                raise _httpx.ConnectTimeout("")

        update_settings({"ctrader_oauth_proxy": "http://10.0.0.88:7890"})
        with patch("app.services.ctrader_oauth_service.httpx.AsyncClient", _MockTimeoutClient):
            err_resp = self.client.post("/api/ctrader/oauth/refresh")
            self.assertEqual(err_resp.status_code, 400)
            self.assertIn("ConnectTimeout", err_resp.json()["detail"])
            self.assertIn("全局网络代理配置", err_resp.json()["detail"])
        self.assertEqual(proxy_seen, ["http://10.0.0.88:7890"])
        update_settings({"ctrader_oauth_proxy": ""})

    def test_19_ctrader_bark_open_and_close_push_format(self):
        import asyncio
        import datetime
        from unittest.mock import patch
        from ctrader_open_api.messages import OpenApiModelMessages_pb2 as model_pb
        from app.db import get_conn, update_settings
        from app.services import ctrader_service

        cst = datetime.timezone(datetime.timedelta(hours=8))
        open_dt = datetime.datetime(2026, 12, 20, 23, 35, 0, tzinfo=cst)
        close_dt = datetime.datetime(2026, 12, 21, 1, 20, 0, tzinfo=cst)
        open_ms = int(open_dt.timestamp() * 1000)
        close_ms = int(close_dt.timestamp() * 1000)

        # 1. Direct formatter checks (open + close loss + close profit)
        t_open, b_open = ctrader_service.format_ctrader_deal_bark_message(
            {
                "deal_id": "9001",
                "order_id": "403576173",
                "position_id": "663450252",
                "symbol_name": "XAUUSD",
                "side": "BUY",
                "volume": 0.02,
                "price": 3547.20,
                "stop_loss": 3523.21,
                "take_profit": 3583.18,
                "label": "GL1119.237cadc2-deadbeef",
                "executed_at": open_dt.isoformat(),
                "execution_ms": open_ms,
                "is_closing": 0,
            }
        )
        self.assertEqual(t_open, "🟢【开仓提醒】Gold1119 BUY XAUUSD")
        self.assertEqual(
            b_open,
            "\n".join(
                [
                    "• 策略模型：Gold1119",
                    "• 交易方向：做多 (BUY)",
                    "• 开仓价格：$3,547.20",
                    "• 止损价格：$3,523.21 (距开仓 $23.99)",
                    "• 止盈价格：$3,583.18 (距开仓 $35.98)",
                    "• 成交手数：0.02 手 (XAUUSD)",
                    "• 订单/持仓：#403576173 / #663450252",
                    "• 北京时间：2026-12-20 23:35:00",
                    "• 模型名称：纽约ZScore极值反转",
                    "• 动态风控：初始止损 2.0x / 止盈 3.0x M5 ATR；浮盈达 1.7x ATR 上移止损锁 +0.15x 保本",
                    "• 最长持仓：105分钟 (1小时45分钟)；周五20:00 UTC清仓",
                ]
            ),
        )

        t_loss, b_loss = ctrader_service.format_ctrader_deal_bark_message(
            {
                "deal_id": "9002",
                "order_id": "403580000",
                "position_id": "663450252",
                "symbol_name": "XAUUSD",
                "side": "SELL",
                "volume": 0.02,
                "price": 3531.25,
                "gross_profit": -31.90,
                "net_profit": -32.04,
                "account_balance": 506.23,
                "label": "Gold1119",
                "executed_at": close_dt.isoformat(),
                "execution_ms": close_ms,
                "is_closing": 1,
            }
        )
        self.assertEqual(t_loss, "🔻【平仓亏损】Gold1119 -$32.04")
        self.assertEqual(
            b_loss,
            "\n".join(
                [
                    "• 策略模型：Gold1119",
                    "• 结算净利：$-32.04 (毛利：$-31.90，费用：$-0.14)",
                    "• 账户余额：$506.23",
                    "• 平仓动作：平多 (SELL)",
                    "• 平仓价格：$3,531.25",
                    "• 成交手数：0.02 手 (XAUUSD)",
                    "• 持仓编号：#663450252",
                    "• 北京时间：2026-12-21 01:20:00",
                    "• 模型名称：纽约ZScore极值反转",
                    "• 止盈止损：初始止损 2.0x / 止盈 3.0x M5 ATR；浮盈达 1.7x ATR 上移止损锁 +0.15x 保本",
                    "• 最长持仓：105分钟 (1小时45分钟)；周五20:00 UTC清仓",
                ]
            ),
        )

        t_win, b_win = ctrader_service.format_ctrader_deal_bark_message(
            {
                "deal_id": "9003",
                "position_id": "663450999",
                "symbol_name": "XAUUSD",
                "side": "BUY",
                "volume": 0.02,
                "price": 3520.10,
                "gross_profit": 2.16,
                "net_profit": 2.02,
                "account_balance": 538.27,
                "label": "Gold1119",
                "executed_at": close_dt.isoformat(),
                "execution_ms": close_ms,
                "is_closing": 1,
            }
        )
        self.assertEqual(t_win, "💰【平仓盈利】Gold1119 +$2.02")
        self.assertIn("• 结算净利：+$2.02 (毛利：$2.16，费用：$-0.14)", b_win)
        self.assertIn("• 平仓动作：平空 (BUY)", b_win)

        # 2. End-to-end sync_ctrader_deals enrichment + Bark push
        with get_conn() as conn:
            conn.execute("DELETE FROM ctrader_deals")
        update_settings(
            {
                "ctrader_client_id": "cid",
                "ctrader_client_secret": "csec",
                "ctrader_access_token": "tok",
                "ctrader_account_id": "999001",
                "ctrader_environment": "demo",
                "ctrader_bark_push_enabled": "1",
                "bark_enabled": "1",
                "bark_device_key": "dummy_bark_key",
            }
        )

        orig_client_cls = ctrader_service._CTraderAsyncClient

        class _RichFakeClient:
            def __init__(self, **kwargs):
                self.ctid_trader_account_id = 999001
                self.environment = "demo"
                self._order_risk_cache = {}

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return None

            async def fetch_symbols(self):
                return {1: "XAUUSD"}

            async def fetch_symbol_lot_sizes(self, symbol_ids):
                return {1: 10000}

            async def fetch_raw_deals_chunked(self, start_ms, end_ms, progress_cb=None):
                d_open = model_pb.ProtoOADeal(
                    dealId=9101,
                    orderId=403576173,
                    positionId=663450252,
                    symbolId=1,
                    tradeSide=model_pb.BUY,
                    filledVolume=200,
                    executionPrice=3547.20,
                    executionTimestamp=open_ms,
                    dealStatus=model_pb.FILLED,
                    moneyDigits=2,
                )
                d_close = model_pb.ProtoOADeal(
                    dealId=9102,
                    orderId=403580000,
                    positionId=663450252,
                    symbolId=1,
                    tradeSide=model_pb.SELL,
                    filledVolume=200,
                    executionPrice=3531.25,
                    executionTimestamp=close_ms,
                    dealStatus=model_pb.FILLED,
                    moneyDigits=2,
                    closePositionDetail=model_pb.ProtoOAClosePositionDetail(
                        entryPrice=3547.20,
                        grossProfit=-3190,
                        swap=0,
                        commission=-14,
                        balance=50623,
                        moneyDigits=2,
                    ),
                )
                return [d_open, d_close]

            async def fetch_order_labels(self, order_ids, progress_cb=None):
                out = {}
                for oid in order_ids:
                    if oid == 403576173:
                        out[str(oid)] = ("GL1119.237cadc2-test", "")
                        self._order_risk_cache[str(oid)] = (3523.21, 3583.18)
                    else:
                        out[str(oid)] = ("", "")
                return out

            async def fetch_reconcile_state(self):
                return {"positions": {}, "orders": {}}

            async def fetch_trader_balance(self):
                return 506.23

            def decode_raw_deals(self, raw_deals, symbol_map, order_meta, lot_sizes=None):
                return orig_client_cls.decode_raw_deals(self, raw_deals, symbol_map, order_meta, lot_sizes=lot_sizes)

        sent_pushes = []

        async def _fake_send_bark(**kwargs):
            sent_pushes.append(kwargs)
            return {"ok": True}

        with (
            patch.object(ctrader_service, "_CTraderAsyncClient", _RichFakeClient),
            patch.object(ctrader_service, "send_bark_push", side_effect=_fake_send_bark),
        ):
            res = asyncio.run(ctrader_service.sync_ctrader_deals(days=7, push_new=True, mode="incremental"))

        self.assertEqual(res["pushed"], 2)
        self.assertEqual(len(sent_pushes), 2)
        self.assertEqual(sent_pushes[0]["title"], "🟢【开仓提醒】Gold1119 BUY XAUUSD")
        self.assertIn("• 止损价格：$3,523.21 (距开仓 $23.99)", sent_pushes[0]["body"])
        self.assertIn("• 止盈价格：$3,583.18 (距开仓 $35.98)", sent_pushes[0]["body"])
        self.assertEqual(sent_pushes[1]["title"], "🔻【平仓亏损】Gold1119 -$32.04")
        self.assertIn("• 账户余额：$506.23", sent_pushes[1]["body"])
        self.assertIn("• 结算净利：$-32.04 (毛利：$-31.90，费用：$-0.14)", sent_pushes[1]["body"])

        update_settings({"bark_enabled": "0", "bark_device_key": ""})

    def test_21_global_proxy_switches(self):
        import socket
        import threading
        from unittest.mock import patch
        from app.db import update_settings
        from app.services import proxy_service

        update_settings(
            {
                "global_proxy_url": "http://10.0.0.99:7890",
                "global_proxy_enabled": "1",
                "bark_use_proxy": "0",
                "ctrader_oauth_use_proxy": "1",
                "huawei_use_proxy": "1",
            }
        )
        self.assertEqual(proxy_service.resolve_proxy_url("bark_use_proxy"), "")
        self.assertEqual(proxy_service.resolve_proxy_url("ctrader_oauth_use_proxy"), "http://10.0.0.99:7890")
        self.assertEqual(proxy_service.resolve_proxy_url("huawei_use_proxy"), "http://10.0.0.99:7890")

        # Master switch off overrides all module switches
        update_settings({"global_proxy_enabled": "0"})
        self.assertEqual(proxy_service.resolve_proxy_url("ctrader_oauth_use_proxy"), "")
        self.assertEqual(proxy_service.resolve_proxy_url("huawei_use_proxy"), "")

        # Verify pure-stdlib HTTP CONNECT tunnel handshake with loopback server
        captured_req = []
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def _serve_connect():
            conn, _ = srv.accept()
            data = conn.recv(4096).decode("ascii", errors="ignore")
            captured_req.append(data)
            conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            conn.close()

        t = threading.Thread(target=_serve_connect, daemon=True)
        t.start()
        try:
            sock = proxy_service.create_proxied_socket(
                "openapi.ctrader.com",
                443,
                f"http://user1:pass1@127.0.0.1:{port}",
                timeout=5.0,
            )
            sock.close()
        finally:
            t.join(timeout=2)
            srv.close()

        self.assertEqual(len(captured_req), 1)
        self.assertIn("CONNECT openapi.ctrader.com:443 HTTP/1.1", captured_req[0])
        self.assertIn("Proxy-Authorization: Basic ", captured_req[0])

        update_settings({"global_proxy_url": "http://127.0.0.1:7890", "global_proxy_enabled": "1"})

        class _ProxyMockResp:
            def __init__(self, code):
                self.status_code = code

        class _ProxyMockClient:
            def __init__(self, *args, **kwargs):
                self.proxy = kwargs.get("proxy")

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def get(self, url):
                return _ProxyMockResp(204 if "google" in url else 200)

        with patch("app.services.proxy_service.httpx.AsyncClient", _ProxyMockClient):
            tp = self.client.post("/api/settings/test-proxy")
            self.assertEqual(tp.status_code, 200)
            self.assertTrue(tp.json()["ok"])
            self.assertIn("Google: HTTP 204", tp.json()["message"])

        update_settings({"global_proxy_url": "", "huawei_use_proxy": "0"})

    def test_31_extra_push_chuckfang_meow(self) -> None:
        """Verify notifications dispatch to both Bark and extra MeoW/Chuckfang URLs cleanly."""
        from unittest.mock import AsyncMock, patch
        from app.db import DEFAULT_SETTINGS, update_settings

        # 1. Default settings include https://api.chuckfang.com/f6281445/ enabled out-of-the-box
        self.assertIn("https://api.chuckfang.com/f6281445/", DEFAULT_SETTINGS["extra_push_urls"])
        self.assertEqual(DEFAULT_SETTINGS["extra_push_enabled"], "1")

        update_settings(
            {
                "bark_enabled": "1",
                "bark_server_url": "https://api.day.app",
                "bark_device_key": "test_bark_key_dual",
                "bark_group": "LifeHub",
                "extra_push_enabled": "1",
                "extra_push_urls": "https://api.chuckfang.com/f6281445/",
            }
        )

        class FakeResp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"status": 200, "code": 200, "data": True, "msg": "发送成功"}

        with patch("app.services.bark_service.httpx.AsyncClient.post", new=AsyncMock(return_value=FakeResp())) as mock_post:
            # 2. Test-bark triggers BOTH Bark and https://api.chuckfang.com/f6281445/
            res = self.client.post("/api/settings/test-bark")
            self.assertEqual(res.status_code, 200, res.text)
            self.assertTrue(res.json()["ok"], res.json())
            self.assertEqual(mock_post.call_count, 2)
            urls = [c.args[0] for c in mock_post.call_args_list]
            self.assertEqual(urls[0], "https://api.day.app/test_bark_key_dual")
            self.assertEqual(urls[1], "https://api.chuckfang.com/f6281445/")
            meow_payload = mock_post.call_args_list[1].kwargs["json"]
            self.assertIn("title", meow_payload)
            self.assertIn("msg", meow_payload)
            self.assertNotIn("body", meow_payload)

            # 3. Works standalone with only extra_push_urls even when bark_device_key is blank
            mock_post.reset_mock()
            update_settings({"bark_device_key": ""})
            res_meow = self.client.post("/api/settings/test-bark")
            self.assertEqual(res_meow.status_code, 200, res_meow.text)
            self.assertEqual(mock_post.call_count, 1)
            self.assertEqual(mock_post.call_args.args[0], "https://api.chuckfang.com/f6281445/")
            self.assertIn("LifeHub", mock_post.call_args.kwargs["json"]["title"])

        update_settings({"bark_enabled": "0", "bark_device_key": ""})

    def test_34_harmony_app_api_and_huawei_push(self):
        import base64
        import json
        from datetime import datetime, timedelta
        from unittest.mock import AsyncMock, patch

        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa

        from app.db import get_conn, update_settings
        from app.services.bark_service import send_bark_push
        from app.services.ctrader_market_service import market_service

        auth_status = self.client.get("/api/auth/status").json()
        if auth_status.get("setup_required"):
            setup = self.client.post(
                "/api/auth/setup",
                json={"username": "admin", "password": "harmony_test_password"},
            )
            self.assertEqual(setup.status_code, 200, setup.text)
        elif not auth_status.get("authenticated"):
            logged_in = False
            for password in ("new_password_456", "initial_password_123", "harmony_test_password"):
                login = self.client.post(
                    "/api/auth/login",
                    json={"username": "admin", "password": password, "remember_me": True},
                )
                if login.status_code == 200:
                    logged_in = True
                    break
            self.assertTrue(logged_in, "website session required for settings routes")

        anon = TestClient(app)
        self.assertEqual(anon.get("/api/app/gold").status_code, 401)
        self.assertEqual(anon.get("/api/app/inbox").status_code, 401)
        denied = anon.get("/api/app/inbox", headers={"Authorization": "Bearer not-the-real-token"})
        self.assertEqual(denied.status_code, 401)
        self.assertNotIn("not-the-real-token", denied.text)

        rotated = self.client.post("/api/settings/harmony/rotate-token")
        self.assertEqual(rotated.status_code, 200, rotated.text)
        token = rotated.json()["app_api_token"]
        self.assertGreaterEqual(len(token), 32)
        settings_body = self.client.get("/api/settings").json()
        self.assertNotIn("app_api_token_hash", settings_body)
        self.assertEqual(settings_body.get("app_api_token"), token)
        auth = {"Authorization": f"Bearer {token}"}

        self.assertEqual(anon.get("/api/ctrader/deals", headers=auth).status_code, 401)
        self.assertEqual(anon.get("/api/settings", headers=auth).status_code, 401)
        self.assertEqual(self.client.get("/api/app/inbox").status_code, 200)

        reg1 = anon.post("/api/app/device", json={"push_token": "harmony-device-token-1", "device_name": "Mate"}, headers=auth)
        self.assertEqual(reg1.status_code, 200, reg1.text)
        self.assertTrue(reg1.json()["ok"])
        reg2 = anon.post(
            "/api/app/device",
            json={"push_token": "harmony-device-token-1", "device_name": "Mate 70"},
            headers=auth,
        )
        self.assertEqual(reg2.json()["device_id"], reg1.json()["device_id"])
        with get_conn() as conn:
            name = conn.execute(
                "SELECT device_name FROM app_devices WHERE push_token = ?",
                ("harmony-device-token-1",),
            ).fetchone()["device_name"]
        self.assertEqual(name, "Mate 70")

        empty_inbox = anon.get("/api/app/inbox?limit=100", headers=auth)
        self.assertEqual(empty_inbox.status_code, 200, empty_inbox.text)
        self.assertIsInstance(empty_inbox.json()["items"], list)

        with patch.object(
            market_service,
            "get_detailed_status",
            return_value={"configured": False, "last_error": "auth failed", "quotes": {}},
        ):
            gold = anon.get("/api/app/gold", headers=auth)
            self.assertEqual(gold.status_code, 200, gold.text)
            body = gold.json()
            self.assertEqual(body["market"]["last_error"], "auth failed")
            self.assertEqual(body["market"]["quotes"], {})
            self.assertIn("trades", body["deals"])
            self.assertIn("deals", body["deals"])
            self.assertIsInstance(body["open_deals"], list)

        with patch.object(market_service, "get_detailed_status", side_effect=RuntimeError("tick upstream down")):
            with self.assertRaises(RuntimeError):
                anon.get("/api/app/gold", headers=auth)

        with patch("app.main.list_ctrader_deals", side_effect=RuntimeError("deals upstream down")):
            with self.assertRaises(RuntimeError):
                anon.get("/api/app/gold", headers=auth)

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("utf-8")
        from app.services.huawei_push_service import resolve_huawei_credentials

        missing, missing_err = resolve_huawei_credentials(
            {
                "huawei_project_id": "",
                "huawei_client_id": "",
                "huawei_key_id": "",
                "huawei_client_secret": "not-a-key",
            }
        )
        self.assertIsNone(missing)
        self.assertIn("Project ID", missing_err)
        self.assertNotIn("not-a-key", missing_err)
        parsed_creds, parsed_err = resolve_huawei_credentials(
            {
                "huawei_project_id": "explicit-project",
                "huawei_client_id": "",
                "huawei_key_id": "",
                "huawei_client_secret": json.dumps(
                    {
                        "project_id": "from-json",
                        "key_id": "json-key",
                        "sub_account": "json-sub",
                        "private_key": pem,
                    }
                ),
            }
        )
        self.assertEqual(parsed_err, "")
        self.assertIsNotNone(parsed_creds)
        self.assertEqual(parsed_creds["project_id"], "explicit-project")
        self.assertEqual(parsed_creds["key_id"], "json-key")
        self.assertEqual(parsed_creds["sub_account"], "json-sub")
        self.assertNotIn("private_key", parsed_err)

        update_settings(
            {
                "bark_enabled": "1",
                "bark_server_url": "https://api.day.app",
                "bark_device_key": "harmony_bark_key",
                "bark_group": "LifeHub",
                "bark_push_on_create": "1",
                "extra_push_enabled": "0",
                "extra_push_urls": "",
                "huawei_push_enabled": "1",
                "huawei_project_id": "project-test",
                "huawei_client_id": "sub-account-test",
                "huawei_key_id": "key-test",
                "huawei_client_secret": pem,
                "huawei_message_category": "WORK",
                "huawei_use_proxy": "0",
            }
        )

        captured = []

        class HuaweiResp:
            def __init__(self, code: str, msg: str):
                self.status_code = 200
                self._code = code
                self._msg = msg

            def json(self):
                return {"code": self._code, "msg": self._msg}

        class HuaweiClient:
            def __init__(self, *args, **kwargs):
                self.kwargs = kwargs

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return None

            async def post(self, url, json=None, headers=None):
                captured.append({"url": url, "json": json, "headers": headers or {}})
                category = ((json or {}).get("payload") or {}).get("notification", {}).get("category")
                if category == "WORK":
                    return HuaweiResp("80100016", "category WORK is not entitled")
                return HuaweiResp("80000000", "Success")

        class FakeResp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"code": 200, "message": "success"}

        with patch("app.services.huawei_push_service.AsyncClient", HuaweiClient), patch(
            "app.services.bark_service.httpx.AsyncClient.post", new=AsyncMock(return_value=FakeResp())
        ) as bark_post:
            import asyncio
            from app.db import get_all_settings

            push_res = asyncio.run(
                send_bark_push(
                    title="📌 新提醒：鸿蒙收件箱提醒",
                    body="同时走 Bark 与华为",
                    settings=get_all_settings(),
                    priority="high",
                    source="reminder",
                    reminder_id=1,
                )
            )
            self.assertTrue(push_res["ok"], push_res)
            bark_urls = [call.args[0] for call in bark_post.call_args_list]
            self.assertIn("https://api.day.app/harmony_bark_key", bark_urls)
            self.assertTrue(all("push-api.cloud.huawei.com" not in url for url in bark_urls))
            self.assertGreaterEqual(len(captured), 2)
            self.assertTrue(captured[0]["url"].endswith("/v3/project-test/messages:send"))
            self.assertEqual(captured[0]["headers"].get("push-type"), "0")
            self.assertEqual(captured[0]["json"]["payload"]["notification"]["category"], "WORK")
            self.assertEqual(captured[1]["json"]["payload"]["notification"]["category"], "MARKETING")
            self.assertEqual(captured[1]["json"]["target"]["token"], ["harmony-device-token-1"])
            click = captured[1]["json"]["payload"]["notification"]["clickAction"]
            self.assertEqual(click["actionType"], 1)
            self.assertEqual(click["action"], "lifehub.reminders")
            self.assertEqual(click["uri"], "lifehub://reminders")
            self.assertEqual(click["data"]["tab"], "reminders")
            jwt_token = captured[0]["headers"]["Authorization"].split(" ", 1)[1]
            self.assertTrue(captured[0]["headers"]["Authorization"].startswith("Bearer "))
            self.assertEqual(jwt_token.count("."), 2)
            header_b64, payload_b64, sig_b64 = jwt_token.split(".")
            def _decode(part: str):
                return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
            header = json.loads(_decode(header_b64))
            payload = json.loads(_decode(payload_b64))
            self.assertEqual(header["alg"], "PS256")
            self.assertEqual(header["kid"], "key-test")
            self.assertEqual(payload["iss"], "sub-account-test")
            self.assertEqual(payload["aud"], "https://oauth-login.cloud.huawei.com/oauth2/v3/token")
            key.public_key().verify(
                _decode(sig_b64),
                f"{header_b64}.{payload_b64}".encode("ascii"),
                padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
                hashes.SHA256(),
            )

            inbox = anon.get("/api/app/inbox?limit=5", headers=auth).json()["items"]
            self.assertGreaterEqual(len(inbox), 1)
            self.assertEqual(inbox[0]["title"], "📌 新提醒：鸿蒙收件箱提醒")
            self.assertEqual(inbox[0]["source"], "reminder")
            self.assertEqual(inbox[0]["reminder_id"], 1)
            self.assertEqual(inbox[0]["group"], "LifeHub")

            captured.clear()
            tested = anon.post("/api/app/test-push", headers=auth)
            self.assertEqual(tested.status_code, 200, tested.text)
            self.assertTrue(tested.json()["ok"], tested.json())
            self.assertTrue(captured[-1]["json"]["pushOptions"]["testMessage"])
            latest = anon.get("/api/app/inbox?limit=1", headers=auth).json()["items"][0]
            self.assertEqual(latest["source"], "test")
            self.assertIn("测试", latest["title"])

        update_settings(
            {
                "bark_enabled": "0",
                "bark_device_key": "",
                "huawei_push_enabled": "0",
                "huawei_project_id": "",
                "huawei_client_id": "",
                "huawei_key_id": "",
                "huawei_client_secret": "",
                "app_api_token": "",
            }
        )
        self.assertEqual(anon.get("/api/app/inbox", headers=auth).status_code, 401)

    def test_35_huawei_test_message_batches_at_most_ten_tokens(self):
        import asyncio
        from unittest.mock import patch

        from app.services import huawei_push_service as hw

        captured = []

        class Resp:
            status_code = 200

            def json(self):
                return {"code": "80000000", "msg": "Success"}

        class Client:
            def __init__(self, *args, **kwargs):
                return None

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return None

            async def post(self, url, json=None, headers=None):
                captured.append((json or {}).get("target", {}).get("token") or [])
                return Resp()

        settings = {
            "huawei_push_enabled": "1",
            "huawei_project_id": "project-test",
            "huawei_client_id": "sub-account-test",
            "huawei_key_id": "key-test",
            "huawei_client_secret": "-----BEGIN PRIVATE KEY-----\nunused\n-----END PRIVATE KEY-----\n",
            "huawei_message_category": "MARKETING",
            "huawei_use_proxy": "0",
        }
        tokens = [f"device-token-{index}" for index in range(11)]
        with patch.object(hw, "AsyncClient", Client), patch.object(hw, "_cached_jwt", return_value="header.payload.sig"):
            test_result = asyncio.run(
                hw.send_huawei_message(settings, tokens, "测试", "内容", test_message=True)
            )
            self.assertTrue(test_result["ok"], test_result)
            self.assertEqual([len(batch) for batch in captured], [10, 1])
            self.assertTrue(all(len(batch) <= 10 for batch in captured))

            captured.clear()
            live_result = asyncio.run(
                hw.send_huawei_message(settings, tokens, "提醒", "内容", test_message=False)
            )
        self.assertTrue(live_result["ok"], live_result)
        self.assertEqual([len(batch) for batch in captured], [11])

    def test_35_ctrader_daily_summary_dst_and_realtime_switch(self) -> None:
        """Verify cTrader realtime push defaults OFF with toggle, DST-adaptive open/close bounds, per-model & overall daily summary."""
        from datetime import datetime
        from unittest.mock import AsyncMock, patch
        from zoneinfo import ZoneInfo
        from app.db import DEFAULT_SETTINGS, get_conn, now_iso, update_settings
        from app.services import ctrader_summary_service

        # 1. Default setting has realtime per-deal push disabled and daily summary enabled
        self.assertEqual(DEFAULT_SETTINGS["ctrader_bark_push_enabled"], "0")
        self.assertEqual(DEFAULT_SETTINGS["ctrader_daily_summary_enabled"], "1")

        # 2. DST adaptation: Summer EDT (2026-07-15 morning BJT) vs Winter EST (2026-12-02 morning BJT)
        win_summer = ctrader_summary_service.get_trading_session_window(session_date="2026-07-15")
        self.assertTrue(win_summer["is_dst"])
        self.assertEqual(win_summer["open_bjt"], "2026-07-14 06:00")
        self.assertEqual(win_summer["close_bjt"], "2026-07-15 05:00")
        self.assertEqual(win_summer["trigger_bjt"], "2026-07-15 05:15")

        win_winter = ctrader_summary_service.get_trading_session_window(session_date="2026-12-02")
        self.assertFalse(win_winter["is_dst"])
        self.assertEqual(win_winter["open_bjt"], "2026-12-01 07:00")
        self.assertEqual(win_winter["close_bjt"], "2026-12-02 06:00")
        self.assertEqual(win_winter["trigger_bjt"], "2026-12-02 06:15")

        # 3. Seed closed deals: 2 inside 2026-12-01 07:00 ~ 2026-12-02 06:00 BJT, 1 strictly outside (before 07:00 open)
        sh_tz = ZoneInfo("Asia/Shanghai")
        ts = now_iso()

        def _ms(y, m, d, hh, mm):
            return int(datetime(y, m, d, hh, mm, tzinfo=sh_tz).timestamp() * 1000)

        with get_conn() as conn:
            conn.execute("DELETE FROM ctrader_deals")
            deals = [
                # Trade A (inside): zs100301 closed at 2026-12-01 15:30 BJT (+$25.00)
                ("DS1_O", "OS1", "PS1", "ACT1", 1, "XAUUSD", "BUY", 0.03, 2650.0, 0.0, 0.0, 0.0, 0.0, "FILLED", "zs100301", "", "2026-12-01T14:00:00", _ms(2026, 12, 1, 14, 0), 0, 0.0, 0.0, 0.0, 0.0, "", "{}", ts),
                ("DS1_C", "OCS1", "PS1", "ACT1", 1, "XAUUSD", "SELL", 0.03, 2658.0, -0.18, 0.0, 25.18, 25.0, "FILLED", "zs100301", "", "2026-12-01T15:30:00", _ms(2026, 12, 1, 15, 30), 1, 2650.0, 0.0, 0.0, 10525.0, "", "{}", ts),
                # Trade B (inside, near close): zs150101 closed at 2026-12-02 05:45 BJT (-$10.00)
                ("DS2_O", "OS2", "PS2", "ACT1", 1, "XAUUSD", "SELL", 0.02, 2660.0, 0.0, 0.0, 0.0, 0.0, "FILLED", "zs150101", "", "2026-12-02T01:00:00", _ms(2026, 12, 2, 1, 0), 0, 0.0, 0.0, 0.0, 0.0, "", "{}", ts),
                ("DS2_C", "OCS2", "PS2", "ACT1", 1, "XAUUSD", "BUY", 0.02, 2665.0, -0.12, -0.20, -9.68, -10.0, "FILLED", "zs150101", "", "2026-12-02T05:45:00", _ms(2026, 12, 2, 5, 45), 1, 2660.0, 0.0, 0.0, 10515.0, "", "{}", ts),
                # Trade C (outside): closed at 2026-12-01 06:50 BJT (before 07:00 Winter open!) -> MUST NOT count
                ("DS3_O", "OS3", "PS3", "ACT1", 1, "XAUUSD", "BUY", 0.02, 2640.0, 0.0, 0.0, 0.0, 0.0, "FILLED", "zs140101", "", "2026-12-01T06:10:00", _ms(2026, 12, 1, 6, 10), 0, 0.0, 0.0, 0.0, 0.0, "", "{}", ts),
                ("DS3_C", "OCS3", "PS3", "ACT1", 1, "XAUUSD", "SELL", 0.02, 2670.0, -0.12, 0.0, 60.12, 60.0, "FILLED", "zs140101", "", "2026-12-01T06:50:00", _ms(2026, 12, 1, 6, 50), 1, 2640.0, 0.0, 0.0, 10500.0, "", "{}", ts),
            ]
            conn.executemany(
                """INSERT INTO ctrader_deals
                (deal_id, order_id, position_id, account_id, symbol_id, symbol_name, side, volume, price,
                 commission, swap, gross_profit, net_profit, status, label, comment, executed_at, execution_ms,
                 is_closing, entry_price, stop_loss, take_profit, account_balance, pushed_at, raw_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                deals,
            )

        r_get = self.client.get("/api/ctrader/daily-summary?session_date=2026-12-02")
        self.assertEqual(r_get.status_code, 200, r_get.text)
        rep = r_get.json()
        self.assertEqual(rep["overall"]["trades"], 2)
        self.assertEqual(rep["overall"]["wins"], 1)
        self.assertEqual(rep["overall"]["losses"], 1)
        self.assertAlmostEqual(rep["overall"]["net"], 15.0, places=2)
        self.assertAlmostEqual(rep["overall"]["pf"], 2.5, places=2)
        self.assertEqual(rep["overall"]["latest_balance"], 10515.0)
        self.assertEqual(len(rep["models"]), 2)
        self.assertEqual(rep["models"][0]["engine_code"], "1003")
        self.assertAlmostEqual(rep["models"][0]["net"], 25.0, places=2)
        self.assertIn("2.5x", rep["models"][0]["sl_tp_rule"])
        self.assertIn("240分钟", rep["models"][0]["max_hold_rule"])
        self.assertEqual(rep["models"][1]["engine_code"], "1501")
        self.assertAlmostEqual(rep["models"][1]["net"], -10.0, places=2)
        self.assertIn("6.5x", rep["models"][1]["sl_tp_rule"])
        self.assertIn("1440分钟", rep["models"][1]["max_hold_rule"])

        # Also verify multi-leg 470100 comment matching and legacy vs 6-digit distinction
        from app.services.ctrader_model_rules import resolve_ctrader_model_rule
        r_leg1 = resolve_ctrader_model_rule("zs470101", "470100:L1_SMT")
        self.assertIsNotNone(r_leg1)
        self.assertIn("360分钟", r_leg1["max_hold_rule"])
        r_old_1003 = resolve_ctrader_model_rule("Gold1003.abc", "")
        self.assertIsNotNone(r_old_1003)
        self.assertIn("90分钟", r_old_1003["max_hold_rule"])

        update_settings(
            {
                "bark_enabled": "1",
                "bark_device_key": "",
                "extra_push_enabled": "1",
                "extra_push_urls": "https://api.chuckfang.com/f6281445/",
            }
        )

        class _OkResp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"status": 200}

        with patch("app.services.bark_service.httpx.AsyncClient.post", new=AsyncMock(return_value=_OkResp())) as mock_push:
            r_send = self.client.post("/api/ctrader/daily-summary/send", json={"session_date": "2026-12-02", "push_notify": True})
            self.assertEqual(r_send.status_code, 200, r_send.text)
            sj = r_send.json()
            self.assertTrue(sj["pushed"])
            self.assertEqual(mock_push.call_count, 1)
            msg_json = mock_push.call_args.kwargs["json"]
            self.assertIn("2026-12-02", msg_json["title"])
            self.assertIn("+$15.00", msg_json["title"])
            self.assertIn("冬令时 EST", msg_json["msg"])
            self.assertIn("1003", msg_json["msg"])
            self.assertIn("1501", msg_json["msg"])
            self.assertIn("止盈止损：", msg_json["msg"])
            self.assertIn("最长持仓：240分钟", msg_json["msg"])
            self.assertNotIn("1401", msg_json["msg"])

        with get_conn() as conn:
            conn.execute("DELETE FROM ctrader_deals")
        update_settings({"bark_enabled": "0"})

    def test_36_ctrader_cutoff_20261201_and_hide_manual_orders(self) -> None:
        """Verify pre-2026-12-01 deals are never fetched/shown and manual (unlabeled) orders are hidden everywhere."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from app.db import get_conn, now_iso

        sh_tz = ZoneInfo("Asia/Shanghai")
        ts = now_iso()

        def _ms(y, m, d, hh, mm):
            return int(datetime(y, m, d, hh, mm, tzinfo=sh_tz).timestamp() * 1000)

        with get_conn() as conn:
            conn.execute("DELETE FROM ctrader_deals")
            deals = [
                # 1. Pre-2026-12-01 bot order -> MUST be hidden
                ("C_OLD_O", "OO1", "PO1", "ACT1", 1, "XAUUSD", "BUY", 0.02, 2650.0, 0.0, 0.0, 0.0, 0.0, "FILLED", "zs100301", "", "2026-11-30T10:00:00", _ms(2026, 11, 30, 10, 0), 0, 0.0, 0.0, 0.0, 0.0, "", "{}", ts),
                ("C_OLD_C", "OC1", "PO1", "ACT1", 1, "XAUUSD", "SELL", 0.02, 2660.0, -0.10, 0.0, 20.10, 20.0, "FILLED", "zs100301", "", "2026-11-30T12:00:00", _ms(2026, 11, 30, 12, 0), 1, 2650.0, 0.0, 0.0, 10020.0, "", "{}", ts),
                # 2. Post-2026-12-01 manual order (empty label) -> MUST be hidden
                ("C_MAN_O", "OM1", "PM1", "ACT1", 1, "XAUUSD", "BUY", 0.10, 2655.0, 0.0, 0.0, 0.0, 0.0, "FILLED", "", "", "2026-12-01T14:00:00", _ms(2026, 12, 1, 14, 0), 0, 0.0, 0.0, 0.0, 0.0, "", "{}", ts),
                ("C_MAN_C", "OCM1", "PM1", "ACT1", 1, "XAUUSD", "SELL", 0.10, 2650.0, -0.50, 0.0, -50.0, -50.50, "FILLED", "", "", "2026-12-01T15:00:00", _ms(2026, 12, 1, 15, 0), 1, 2655.0, 0.0, 0.0, 9969.50, "", "{}", ts),
                # 3. Post-2026-12-01 bot order -> MUST be shown
                ("C_BOT_O", "OB1", "PB1", "ACT1", 1, "XAUUSD", "BUY", 0.03, 2650.0, 0.0, 0.0, 0.0, 0.0, "FILLED", "zs100301", "", "2026-12-01T16:00:00", _ms(2026, 12, 1, 16, 0), 0, 0.0, 0.0, 0.0, 0.0, "", "{}", ts),
                ("C_BOT_C", "OCB1", "PB1", "ACT1", 1, "XAUUSD", "SELL", 0.03, 2662.0, -0.18, 0.0, 36.18, 36.0, "FILLED", "zs100301", "", "2026-12-01T17:30:00", _ms(2026, 12, 1, 17, 30), 1, 2650.0, 0.0, 0.0, 10036.0, "", "{}", ts),
            ]
            conn.executemany(
                """INSERT INTO ctrader_deals
                (deal_id, order_id, position_id, account_id, symbol_id, symbol_name, side, volume, price,
                 commission, swap, gross_profit, net_profit, status, label, comment, executed_at, execution_ms,
                 is_closing, entry_price, stop_loss, take_profit, account_balance, pushed_at, raw_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                deals,
            )

        r_deals = self.client.get("/api/ctrader/deals").json()
        self.assertEqual(r_deals["stats"]["total_trades"], 1)
        self.assertEqual(r_deals["stats"]["total_deals"], 2)
        self.assertAlmostEqual(r_deals["stats"]["total_net_profit"], 36.0, places=2)
        self.assertEqual(r_deals["trades"][0]["label"], "zs100301")

        r_sum = self.client.get("/api/ctrader/daily-summary?session_date=2026-12-02").json()
        self.assertEqual(r_sum["overall"]["trades"], 1)
        self.assertAlmostEqual(r_sum["overall"]["net"], 36.0, places=2)
        self.assertEqual(len(r_sum["models"]), 1)
        self.assertEqual(r_sum["models"][0]["label"], "zs100301")

        with get_conn() as conn:
            conn.execute("DELETE FROM ctrader_deals")

    def test_12_hsbc_grid_api_auth_settings_oauth_and_bark(self):
        from unittest.mock import AsyncMock, patch

        anon = TestClient(app)
        self.assertEqual(anon.get("/api/hsbc/dashboard").status_code, 401)
        self.assertEqual(anon.post("/api/hsbc/sync").status_code, 401)
        self.assertEqual(
            anon.put("/api/hsbc/grid-settings", json={"symbol": "GOOG", "step": 15, "shares_per_level": 1, "active": True}).status_code,
            401,
        )
        self.assertEqual(anon.post("/api/hsbc/bark/test").status_code, 401)

        dash = self.client.get("/api/hsbc/dashboard")
        self.assertEqual(dash.status_code, 200, dash.text)
        settings = {row["symbol"]: row for row in dash.json()["settings"]}
        self.assertEqual(settings["GOOG"]["step"], 15)
        self.assertEqual(settings["SPYM"]["step"], 5)
        self.assertEqual(settings["NVDA"]["step"], 15)
        self.assertEqual(settings["IAUM"]["step"], 1)

        upd = self.client.put(
            "/api/hsbc/grid-settings",
            json={"symbol": "IAUM", "step": 1.5, "shares_per_level": 1, "active": False},
        )
        self.assertEqual(upd.status_code, 200, upd.text)
        self.assertEqual(upd.json()["setting"]["step"], 1.5)
        self.assertEqual(upd.json()["setting"]["active"], 0)
        self.client.put(
            "/api/hsbc/grid-settings",
            json={"symbol": "IAUM", "step": 1, "shares_per_level": 1, "active": True},
        )

        toggle = self.client.put("/api/hsbc/bark-daily", json={"enabled": False})
        self.assertEqual(toggle.status_code, 200)
        self.assertFalse(toggle.json()["bark_daily_enabled"])
        self.client.put("/api/hsbc/bark-daily", json={"enabled": True})

        with patch.dict(os.environ, {"GOOGLE_CLIENT_ID": "", "GOOGLE_CLIENT_SECRET": "", "GOOGLE_REDIRECT_URI": ""}):
            resp = self.client.get("/api/hsbc/gmail/oauth/connect")
            self.assertEqual(resp.status_code, 400)

        with patch.dict(
            os.environ,
            {
                "GOOGLE_CLIENT_ID": "demo-client",
                "GOOGLE_CLIENT_SECRET": "demo-secret",
                "GOOGLE_REDIRECT_URI": "http://127.0.0.1:8000/api/hsbc/gmail/oauth/callback",
            },
        ):
            resp = self.client.get("/api/hsbc/gmail/oauth/connect")
            self.assertEqual(resp.status_code, 200, resp.text)
            url = resp.json()["url"]
            self.assertIn("accounts.google.com", url)
            self.assertIn("gmail.readonly", url)
            self.assertIn("access_type=offline", url)
            self.assertIn("prompt=consent", url)

        fake = {"ok": True, "message": "Bark 推送成功"}
        with patch("app.services.hsbc_bark.send_bark_push", new=AsyncMock(return_value=fake)) as mocked:
            with patch("app.services.hsbc_sync_service.fetch_quotes", new=AsyncMock(return_value={})):
                bark = self.client.post("/api/hsbc/bark/test")
        self.assertEqual(bark.status_code, 200, bark.text)
        self.assertTrue(bark.json()["ok"])
        self.assertGreaterEqual(mocked.await_count, 1)
        self.assertIn("测试推送", mocked.await_args.kwargs["title"])
        self.assertTrue(mocked.await_args.kwargs["force"])

        sync_unconnected = self.client.post("/api/hsbc/sync", json={"push": False})
        self.assertEqual(sync_unconnected.status_code, 400)
        self.assertNotIn("GOOGLE_CLIENT_ID", sync_unconnected.text)

        save = self.client.post(
            "/api/hsbc/gmail/imap",
            json={"email": "grid.user@gmail.com", "app_password": "abcd efgh ijkl mnop"},
        )
        self.assertEqual(save.status_code, 200, save.text)
        saved = save.json()
        self.assertTrue(saved["configured"])
        self.assertEqual(saved["email"], "grid.user@gmail.com")
        self.assertTrue(saved["password_set"])
        self.assertNotIn("abcdefghijklmnop", save.text)
        self.assertNotIn("abcd efgh ijkl mnop", save.text)
        self.assertNotIn("app_password", saved)

        status = self.client.get("/api/hsbc/gmail/imap")
        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual(status.json()["email"], "grid.user@gmail.com")
        self.assertNotIn("abcdefghijklmnop", status.text)

        dash_imap = self.client.get("/api/hsbc/status")
        self.assertEqual(dash_imap.status_code, 200, dash_imap.text)
        gmail = dash_imap.json()["gmail"]
        self.assertTrue(gmail["connected"])
        self.assertEqual(gmail["mode"], "imap")
        self.assertEqual(gmail["email"], "grid.user@gmail.com")
        self.assertNotIn("abcdefghijklmnop", dash_imap.text)

        with patch(
            "app.services.hsbc_gmail_imap.connect_gmail_imap",
            side_effect=RuntimeError("imap mock"),
        ):
            bad_test = self.client.post("/api/hsbc/gmail/imap/test", json={})
        self.assertEqual(bad_test.status_code, 400)

        disconnect = self.client.post("/api/hsbc/gmail/imap/disconnect")
        self.assertEqual(disconnect.status_code, 200, disconnect.text)
        self.assertFalse(disconnect.json()["configured"])
        self.assertNotIn("abcdefghijklmnop", disconnect.text)


if __name__ == "__main__":
    unittest.main()
