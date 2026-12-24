import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from app.services.hsbc_bark import format_hsbc_bark_message
from app.services.hsbc_fifo import compute_fifo_ledger
from app.services.hsbc_grid import compute_grid_levels
from app.services.hsbc_parser import parse_hsbc_execution_email
from app.services.hsbc_quotes import parse_yahoo_chart

SHANGHAI = ZoneInfo("Asia/Shanghai")

HSBC_SELL_GOOG = """
全部執行: 沽出GOOG: ALPHABET INC-CL C的股/單位(交易編號: S779316)
親愛的客戶
我們想通知您交易訂單的執行結果，詳情如下:
• 交易編號: S779316
• 交易狀況: 全部執行
• 指示類別: 沽出
• 股票名稱/ 股票編號: ALPHABET INC-CL C (GOOG)
• 已成交數量(股/單位): 1
• 成交價: USD290.00
• 共成交數量(股/單位): 1
• 餘下數量(股/單位): 0
"""

HSBC_BUY_SPYM = """
全部執行: 買入SPYM: STATE STR SPDR POR S AND P的股/單位(交易編號: P137413)
• 交易編號: P137413
• 交易狀況: 全部執行
• 指示類別: 買入
• 股票名稱/ 股票編號: STATE STR SPDR POR S AND P (SPYM)
• 已成交數量(股/單位): 1
• 成交價: USD81.82
• 共成交數量(股/單位): 1
• 餘下數量(股/單位): 0
"""

HSBC_SELL_NVDA_3 = """
全部執行: 沽出NVDA: NVIDIA CORP的股/單位(交易編號: S746168)
• 交易編號: S746168
• 交易狀況: 全部執行
• 指示類別: 沽出
• 股票名稱/ 股票編號: NVIDIA CORP (NVDA)
• 已成交數量(股/單位): 3
• 成交價: USD140.00
"""

HSBC_FAILED = """
未能執行: 沽出GOOG: ALPHABET INC-CL C的股/單位(交易編號: S553087)
• 交易編號: S553087
• 交易狀況: 未能執行
• 指示類別: 沽出
• 股票名稱/ 股票編號: ALPHABET INC-CL C (GOOG)
"""

HSBC_CANCELLED = """
全部取消: 沽出IAUM: ISHARES GOLD TRUST MICRO的股/單位(交易編號: S615544)
• 交易編號: S615544
• 交易狀況: 全部取消
• 指示類別: 沽出
• 股票名稱/ 股票編號: ISHARES GOLD TRUST MICRO (IAUM)
"""

DOCUMENTED_FILLS = [
    {"order_id": "P617836", "symbol": "SPYM", "side": "buy", "quantity": 1, "price": 88.90, "executed_at": "2026-11-11T22:30:00+08:00"},
    {"order_id": "P671264", "symbol": "NVDA", "side": "buy", "quantity": 1, "price": 159.79, "executed_at": "2026-11-12T22:30:00+08:00"},
    {"order_id": "P720120", "symbol": "GOOG", "side": "buy", "quantity": 1, "price": 299.00, "executed_at": "2026-11-13T22:30:00+08:00"},
    {"order_id": "P735631", "symbol": "GOOG", "side": "buy", "quantity": 1, "price": 290.84, "executed_at": "2026-11-13T23:00:00+08:00"},
    {"order_id": "P771662", "symbol": "GOOG", "side": "buy", "quantity": 1, "price": 289.00, "executed_at": "2026-11-16T22:30:00+08:00"},
    {"order_id": "P818771", "symbol": "GOOG", "side": "buy", "quantity": 1, "price": 280.00, "executed_at": "2026-11-17T22:30:00+08:00"},
    {"order_id": "P866998", "symbol": "SPYM", "side": "buy", "quantity": 1, "price": 86.18, "executed_at": "2026-11-18T22:30:00+08:00"},
    {"order_id": "P187815", "symbol": "ANT", "side": "buy", "quantity": 1, "price": 87.00, "executed_at": "2026-11-20T22:30:00+08:00"},
    {"order_id": "P187952", "symbol": "IAUM", "side": "buy", "quantity": 1, "price": 35.30, "executed_at": "2026-11-20T22:31:00+08:00"},
    {"order_id": "P188582", "symbol": "GOOG", "side": "buy", "quantity": 1, "price": 268.00, "executed_at": "2026-11-20T23:00:00+08:00"},
    {"order_id": "S261496", "symbol": "NVDA", "side": "sell", "quantity": 1, "price": 164.92, "executed_at": "2026-11-23T22:30:00+08:00"},
    {"order_id": "P302707", "symbol": "IAUM", "side": "buy", "quantity": 1, "price": 36.00, "executed_at": "2026-11-24T22:30:00+08:00"},
    {"order_id": "P353813", "symbol": "IAUM", "side": "buy", "quantity": 1, "price": 34.49, "executed_at": "2026-11-25T22:30:00+08:00"},
    {"order_id": "S366238", "symbol": "ANT", "side": "sell", "quantity": 1, "price": 89.88, "executed_at": "2026-11-27T22:30:00+08:00"},
    {"order_id": "S289647", "symbol": "GOOG", "side": "sell", "quantity": 1, "price": 289.00, "executed_at": "2026-11-30T22:30:00+08:00"},
    {"order_id": "S222883", "symbol": "GOOG", "side": "sell", "quantity": 1, "price": 295.00, "executed_at": "2026-12-01T22:30:00+08:00"},
    {"order_id": "P573477", "symbol": "NVDA", "side": "buy", "quantity": 1, "price": 139.63, "executed_at": "2026-12-04T22:30:00+08:00"},
    {"order_id": "P705795", "symbol": "SPYM", "side": "buy", "quantity": 1, "price": 84.00, "executed_at": "2026-12-10T22:30:00+08:00"},
    {"order_id": "P573462", "symbol": "SPYM", "side": "buy", "quantity": 1, "price": 84.00, "executed_at": "2026-12-10T22:30:01+08:00"},
    {"order_id": "P844442", "symbol": "NVDA", "side": "buy", "quantity": 1, "price": 127.00, "executed_at": "2026-12-11T22:30:00+08:00"},
    {"order_id": "P137413", "symbol": "SPYM", "side": "buy", "quantity": 1, "price": 81.82, "executed_at": "2026-12-15T22:58:00+08:00"},
    {"order_id": "S668937", "symbol": "IAUM", "side": "sell", "quantity": 1, "price": 36.83, "executed_at": "2026-12-15T23:11:00+08:00"},
    {"order_id": "P705781", "symbol": "NVDA", "side": "buy", "quantity": 1, "price": 120.00, "executed_at": "2026-12-15T23:15:00+08:00"},
    {"order_id": "P137316", "symbol": "NVDA", "side": "buy", "quantity": 1, "price": 120.00, "executed_at": "2026-12-15T23:15:31+08:00"},
    {"order_id": "S693095", "symbol": "NVDA", "side": "sell", "quantity": 1, "price": 122.21, "executed_at": "2026-12-16T22:51:00+08:00"},
    {"order_id": "S746168", "symbol": "NVDA", "side": "sell", "quantity": 3, "price": 140.00, "executed_at": "2026-12-19T04:01:24+08:00"},
    {"order_id": "S779316", "symbol": "GOOG", "side": "sell", "quantity": 1, "price": 290.00, "executed_at": "2026-12-21T22:30:23+08:00"},
]


class TestHsbcParserFifoGrid(unittest.TestCase):
    def test_parse_executed_sell_and_buy(self):
        sell = parse_hsbc_execution_email(
            subject="全部執行: 沽出 GOOG: ALPHABET INC-CL C 的股/單位(交易編號: S779316)",
            body=HSBC_SELL_GOOG,
            sender="HSBC <HSBC@notification.hsbc.com.hk>",
            received_at="2026-12-21T14:30:23Z",
            message_id="1a29902ca6aa4a30",
        )
        self.assertIsNotNone(sell)
        self.assertEqual(sell["order_id"], "S779316")
        self.assertEqual(sell["symbol"], "GOOG")
        self.assertEqual(sell["side"], "sell")
        self.assertEqual(sell["quantity"], 1)
        self.assertAlmostEqual(sell["price"], 290.00)
        self.assertTrue(sell["executed_at"].startswith("2026-12-21T22:30:23"))

        buy = parse_hsbc_execution_email(
            subject="全部執行: 買入 SPYM: STATE STR SPDR POR S AND P 的股/單位(交易編號: P137413)",
            body=HSBC_BUY_SPYM,
            sender="HSBC <HSBC@notification.hsbc.com.hk>",
            received_at="2026-12-15T14:58:51Z",
        )
        self.assertEqual(buy["order_id"], "P137413")
        self.assertEqual(buy["side"], "buy")
        self.assertAlmostEqual(buy["price"], 81.82)

        nvda = parse_hsbc_execution_email(
            subject="全部執行: 沽出 NVDA: NVIDIA CORP 的股/單位(交易編號: S746168)",
            body=HSBC_SELL_NVDA_3,
            received_at="2026-12-18T20:01:24Z",
        )
        self.assertEqual(nvda["quantity"], 3)
        self.assertAlmostEqual(nvda["price"], 140.00)

    def test_ignore_failed_and_cancelled(self):
        self.assertIsNone(
            parse_hsbc_execution_email(
                subject="未能執行: 沽出 GOOG: ALPHABET INC-CL C 的股/單位(交易編號: S553087)",
                body=HSBC_FAILED,
            )
        )
        self.assertIsNone(
            parse_hsbc_execution_email(
                subject="全部取消: 沽出 IAUM: ISHARES GOLD TRUST MICRO 的股/單位(交易編號: S615544)",
                body=HSBC_CANCELLED,
            )
        )

    def test_fifo_matches_documented_holdings(self):
        ledger = compute_fifo_ledger(DOCUMENTED_FILLS)
        by_sym = {h["symbol"]: h for h in ledger["holdings"]}

        self.assertEqual(by_sym["GOOG"]["shares"], 2)
        self.assertAlmostEqual(by_sym["GOOG"]["avg_cost"], 274.00, places=2)
        self.assertEqual([lot["price"] for lot in by_sym["GOOG"]["lots"]], [280.00, 268.00])

        self.assertEqual(by_sym["IAUM"]["shares"], 2)
        self.assertAlmostEqual(by_sym["IAUM"]["avg_cost"], 35.245, places=3)
        self.assertEqual([lot["price"] for lot in by_sym["IAUM"]["lots"]], [36.00, 34.49])

        self.assertEqual(by_sym["SPYM"]["shares"], 5)
        self.assertAlmostEqual(by_sym["SPYM"]["avg_cost"], 84.98, places=2)
        self.assertEqual(
            [lot["price"] for lot in by_sym["SPYM"]["lots"]],
            [88.90, 86.18, 84.00, 84.00, 81.82],
        )

        self.assertEqual(by_sym["NVDA"]["shares"], 0)
        self.assertTrue(by_sym["NVDA"]["closed"])
        self.assertEqual(by_sym["ANT"]["shares"], 0)

        goog_sell = next(t for t in ledger["trades"] if t["order_id"] == "S779316")
        self.assertAlmostEqual(goog_sell["realized_pnl"], 1.00, places=2)
        nvda_close = next(t for t in ledger["trades"] if t["order_id"] == "S746168")
        self.assertAlmostEqual(nvda_close["realized_pnl"], 53.00, places=2)

        open_cost = sum(h["cost_basis"] for h in ledger["holdings"] if not h["closed"])
        self.assertAlmostEqual(open_cost, 1043.39, places=2)

    def test_grid_levels_match_confirmed_parameters(self):
        ledger = compute_fifo_ledger(DOCUMENTED_FILLS)
        by_sym = {h["symbol"]: h for h in ledger["holdings"]}

        goog = compute_grid_levels(
            {**by_sym["GOOG"], "last_price": 282.78},
            {"symbol": "GOOG", "step": 15, "shares_per_level": 1, "active": 1},
        )
        self.assertAlmostEqual(goog["next_buy"], 275.00)
        self.assertAlmostEqual(goog["next_sell"], 295.00)
        self.assertIn("观望", goog["recommendation"])

        spym = compute_grid_levels(
            {**by_sym["SPYM"], "last_price": 85.52},
            {"symbol": "SPYM", "step": 5, "shares_per_level": 1, "active": 1},
        )
        self.assertAlmostEqual(spym["next_buy"], 76.82)
        self.assertAlmostEqual(spym["next_sell"], 86.82)
        self.assertIn(spym["action"], ("watch_sell", "wait"))

        iaum = compute_grid_levels(
            {**by_sym["IAUM"], "last_price": 35.61},
            {"symbol": "IAUM", "step": 1, "shares_per_level": 1, "active": 1},
        )
        self.assertAlmostEqual(iaum["next_buy"], 35.83)
        self.assertEqual(iaum["action"], "buy")
        self.assertIn("关注买入", iaum["recommendation"])

        nvda = compute_grid_levels(
            {**by_sym["NVDA"], "last_price": 133.82},
            {"symbol": "NVDA", "step": 15, "shares_per_level": 1, "active": 1},
        )
        self.assertAlmostEqual(nvda["next_buy"], 125.00)
        self.assertIsNone(nvda["next_sell"])
        self.assertIn("已平仓", nvda["recommendation"])

        paused = compute_grid_levels(
            {**by_sym["GOOG"], "last_price": 282.78},
            {"symbol": "GOOG", "step": 15, "shares_per_level": 1, "active": 0},
        )
        self.assertEqual(paused["action"], "paused")

    def test_yahoo_chart_prefers_premarket_last_print(self):
        payload = {
            "chart": {
                "result": [
                    {
                        "meta": {
                            "currency": "USD",
                            "regularMarketPrice": 285.87,
                            "previousClose": 285.87,
                            "regularMarketTime": 1797973201,
                            "currentTradingPeriod": {
                                "pre": {"start": 1798016400, "end": 1798036200},
                                "regular": {"start": 1798036200, "end": 1798059600},
                                "post": {"start": 1798059600, "end": 1798074000},
                            },
                        },
                        "timestamp": [1798016400, 1798028045],
                        "indicators": {"quote": [{"close": [287.59, 287.365]}]},
                    }
                ]
            }
        }
        quote = parse_yahoo_chart("GOOG", payload)
        self.assertAlmostEqual(quote["price"], 287.365)
        self.assertEqual(quote["session"], "pre")

    def test_bark_message_contains_fills_pnl_and_advice(self):
        dashboard = {
            "summary": {
                "market_value": 1064.38,
                "cost_basis": 1043.39,
                "unrealized_pnl": 20.99,
                "realized_pnl": 12.34,
            },
            "recommendations": [
                {
                    "symbol": "IAUM",
                    "action": "buy",
                    "shares_per_level": 1,
                    "next_buy": 35.83,
                    "next_sell": 37.00,
                    "closed": False,
                },
                {
                    "symbol": "SPYM",
                    "action": "watch_sell",
                    "shares_per_level": 1,
                    "next_buy": 76.82,
                    "next_sell": 86.82,
                    "closed": False,
                },
                {
                    "symbol": "GOOG",
                    "action": "wait",
                    "shares_per_level": 1,
                    "next_buy": 275.00,
                    "next_sell": 295.00,
                    "closed": False,
                },
            ],
        }
        fills = [{"symbol": "GOOG", "side": "sell", "quantity": 1, "price": 290.0, "order_id": "S779316"}]
        msg = format_hsbc_bark_message(dashboard, new_fills=fills)
        self.assertIn("晚间简报", msg["title"])
        self.assertIn("S779316", msg["body"])
        self.assertIn("1064.38", msg["body"])
        self.assertIn("IAUM 关注买入", msg["body"])
        self.assertIn("86.82", msg["body"])
        self.assertIn("GOOG", msg["body"])
        self.assertLessEqual(len(msg["body"]), 500)

        test_msg = format_hsbc_bark_message(dashboard, new_fills=[], test=True)
        self.assertIn("测试推送", test_msg["title"])
        self.assertIn("新成交：无", test_msg["body"])

    def test_scheduler_window_weekday_2100(self):
        from app.db import init_db
        from app.services.hsbc_sync_service import should_run_scheduled_sync

        init_db(seed_demo=False)
        friday_2100 = datetime(2026, 12, 18, 21, 0, tzinfo=SHANGHAI)
        saturday_2100 = datetime(2026, 12, 19, 21, 0, tzinfo=SHANGHAI)
        friday_2000 = datetime(2026, 12, 18, 20, 0, tzinfo=SHANGHAI)
        self.assertTrue(should_run_scheduled_sync(friday_2100))
        self.assertFalse(should_run_scheduled_sync(saturday_2100))
        self.assertFalse(should_run_scheduled_sync(friday_2000))


if __name__ == "__main__":
    unittest.main()
