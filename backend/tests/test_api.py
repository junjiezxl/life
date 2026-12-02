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
        self.assertEqual(self.client.get("/api/dashboard").status_code, 401)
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
        self.assertEqual(anon.get("/api/dashboard").status_code, 200)

        # Change password on self.client revokes anon's session
        chg = self.client.post(
            "/api/auth/change-password",
            json={"current_password": "initial_password_123", "new_password": "new_password_456"},
        )
        self.assertEqual(chg.status_code, 200)
        self.assertGreaterEqual(chg.json()["revoked_other_sessions"], 1)
        self.assertEqual(anon.get("/api/dashboard").status_code, 401)

        # Logout and re-login with new password on self.client
        self.assertEqual(self.client.post("/api/auth/logout").status_code, 200)
        self.assertEqual(self.client.get("/api/dashboard").status_code, 401)
        relogin = self.client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "new_password_456", "remember_me": True},
            headers={"x-forwarded-for": "198.51.100.99"},
        )
        self.assertEqual(relogin.status_code, 200)

    def test_01_dashboard_seeded(self):
        resp = self.client.get("/api/dashboard")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertGreaterEqual(data["reminders_summary"]["pending_count"], 1)
        self.assertIn("net_worth", data["finance_summary"])
        self.assertGreater(data["finance_summary"]["net_worth"], 0)

    def test_02_ai_chat_creates_reminder_and_transaction(self):
        resp = self.client.post(
            "/api/chat",
            json={"message": "明天下午3点提醒我交房租3200元，另外今天午饭花了42元"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data["created_reminders"]), 1)
        self.assertEqual(len(data["created_transactions"]), 1)
        self.assertEqual(data["created_transactions"][0]["amount"], 42.0)
        self.assertEqual(data["created_transactions"][0]["type"], "expense")
        self.assertIsNotNone(data["created_reminders"][0]["due_at"])

    def test_03_note_extraction_and_batch_import(self):
        raw_text = """
        - [ ] 周五前提交项目报销单 680元
        - [x] 已完成买菜
        提醒：下周一去医院复查
        """
        resp = self.client.post("/api/notes/extract", json={"notes": [], "raw_text": raw_text})
        self.assertEqual(resp.status_code, 200)
        candidates = resp.json()["candidates"]
        self.assertEqual(len(candidates), 2)

        imp = self.client.post("/api/reminders/batch-import", json={"reminders": candidates})
        self.assertEqual(imp.status_code, 200)
        self.assertEqual(imp.json()["imported_count"], 2)

    def test_04_settlement_checkout_flow(self):
        before = self.client.get("/api/transactions?settled=unsettled").json()
        unsettled_count_before = before["unsettled_summary"]["count"]
        self.assertGreater(unsettled_count_before, 0)

        settle_resp = self.client.post(
            "/api/settlements/settle",
            json={"period_label": "测试期结账"},
        )
        self.assertEqual(settle_resp.status_code, 200)
        settlement = settle_resp.json()
        self.assertEqual(settlement["period_label"], "测试期结账")
        self.assertEqual(settlement["tx_count"], unsettled_count_before)
        self.assertTrue(len(settlement["ai_summary"]) > 10)

        after = self.client.get("/api/transactions?settled=unsettled").json()
        self.assertEqual(after["unsettled_summary"]["count"], 0)

        # Inspect category stats & transactions inside the settlement
        details = self.client.get(f"/api/settlements/{settlement['id']}/transactions").json()
        self.assertEqual(len(details["transactions"]), unsettled_count_before)
        self.assertGreater(len(details["category_stats"]), 0)

        # Update an expense transaction's category and regenerate summary
        first_expense = next((t for t in details["transactions"] if t["type"] == "expense"), None)
        self.assertIsNotNone(first_expense)
        upd = self.client.patch(f"/api/transactions/{first_expense['id']}", json={"category": "医疗"})
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.json()["category"], "医疗")

        regen = self.client.post(f"/api/settlements/{settlement['id']}/regenerate", json={"period_label": "重算测试结账"})
        self.assertEqual(regen.status_code, 200)
        self.assertEqual(regen.json()["period_label"], "重算测试结账")
        self.assertIn("医疗", regen.json()["category_breakdown"])

        # Undo settlement releases transactions back to unsettled, then re-settle
        undo = self.client.delete(f"/api/settlements/{settlement['id']}")
        self.assertEqual(undo.status_code, 200)
        self.assertEqual(undo.json()["released_tx_count"], unsettled_count_before)
        restored = self.client.get("/api/transactions?settled=unsettled").json()
        self.assertEqual(restored["unsettled_summary"]["count"], unsettled_count_before)

        re_settle = self.client.post("/api/settlements/settle", json={"period_label": "测试期结账"})
        self.assertEqual(re_settle.status_code, 200)

    def test_05_recurring_bill_sync_and_complete_reminder(self):
        sync_resp = self.client.post("/api/recurring-bills/sync-reminders?force_all=true")
        self.assertEqual(sync_resp.status_code, 200)
        self.assertGreaterEqual(sync_resp.json()["created_count"], 1)

        rem = self.client.post(
            "/api/reminders",
            json={
                "title": "缴纳电费",
                "category": "finance",
                "priority": "high",
                "linked_amount": 150.0,
                "linked_tx_type": "expense",
            },
        ).json()
        comp = self.client.post(f"/api/reminders/{rem['id']}/complete-and-record")
        self.assertEqual(comp.status_code, 200)
        self.assertEqual(comp.json()["reminder"]["status"], "done")
        self.assertEqual(comp.json()["transaction"]["amount"], 150.0)

    def test_06_frontend_static_served(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("LifeHub", resp.text)

    def test_07_alipay_csv_and_wechat_zip_bill_parsing(self):
        # 1. Alipay CSV (GB18030 encoded with preamble)
        alipay_csv = (
            "支付宝交易明细证明\n"
            "-------------------------\n"
            "交易时间,交易分类,交易对方,商品说明,收/支,金额,收/付款方式,交易状态,交易订单号,商家订单号,备注\n"
            "2026-11-17 12:30:00,餐饮美食,瑞幸咖啡,生椰拿铁,支出,18.50,余额宝,交易成功,ALI202611170001,,\n"
            "2026-11-17 13:00:00,投资理财,余额宝,转入,不计收支,500.00,银行卡,交易成功,ALI202611170002,,\n"
        ).encode("gb18030")
        resp = self.client.post(
            "/api/bills/parse-upload",
            files={"file": ("alipay_record.csv", alipay_csv, "text/csv")},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data["transactions"]), 1)
        self.assertEqual(data["transactions"][0]["source_type"], "alipay")
        self.assertEqual(data["transactions"][0]["amount"], 18.5)
        self.assertEqual(data["transactions"][0]["category"], "餐饮")

        # Import and verify dedup on re-import
        imp = self.client.post(
            "/api/transactions/batch-import",
            json={"transactions": data["transactions"], "account_id": None, "skip_duplicates": True},
        )
        self.assertEqual(imp.status_code, 200)
        self.assertEqual(imp.json()["imported_tx_count"], 1)

        imp_again = self.client.post(
            "/api/transactions/batch-import",
            json={"transactions": data["transactions"], "account_id": None, "skip_duplicates": True},
        )
        self.assertEqual(imp_again.json()["imported_tx_count"], 0)
        self.assertEqual(imp_again.json()["skipped_duplicate_count"], 1)

        # 2. WeChat XLSX inside AES-encrypted ZIP
        import io
        import openpyxl
        import pyzipper

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["微信支付账单明细"])
        ws.append(["交易时间", "交易类型", "交易对方", "商品", "收/支", "金额(元)", "支付方式", "当前状态", "交易单号", "商户单号", "备注"])
        ws.append(["2026-11-17 19:20:00", "商户消费", "滴滴出行", "快车车费", "支出", "¥36.00", "零钱", "支付成功", "WX202611170001", "/", "/"])
        ws.append(["2026-11-17 20:00:00", "零钱提现", "零钱提现", "/", "/", "¥100.00", "零钱", "提现已到账", "WX202611170002", "/", "/"])
        xlsx_buf = io.BytesIO()
        wb.save(xlsx_buf)

        zip_buf = io.BytesIO()
        with pyzipper.AESZipFile(zip_buf, "w", compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES) as zf:
            zf.setpassword(b"123456")
            zf.writestr("wechat_bill.xlsx", xlsx_buf.getvalue())

        resp_wx = self.client.post(
            "/api/bills/parse-upload",
            files={"file": ("wechat.zip", zip_buf.getvalue(), "application/zip")},
            data={"zip_password": "123456"},
        )
        self.assertEqual(resp_wx.status_code, 200)
        wx_data = resp_wx.json()
        self.assertEqual(wx_data["errors"], [])
        self.assertEqual(len(wx_data["transactions"]), 1)
        self.assertEqual(wx_data["transactions"][0]["source_type"], "wechat")
        self.assertEqual(wx_data["transactions"][0]["category"], "交通")
        self.assertEqual(wx_data["transactions"][0]["amount"], 36.0)

    def test_08_email_text_parsing_and_import_dedup(self):
        # Credit card statement email -> reminder
        resp_bill = self.client.post(
            "/api/emails/parse-text",
            json={
                "subject": "招商银行信用卡11月电子账单",
                "sender": "cc@cmbchina.com",
                "body": "尊敬的持卡人，您本期应还金额人民币 3,420.00 元，最后还款日为 11月25日。",
            },
        )
        self.assertEqual(resp_bill.status_code, 200)
        bill_res = resp_bill.json()
        self.assertGreaterEqual(len(bill_res["reminders"]), 1)
        self.assertEqual(bill_res["reminders"][0]["linked_amount"], 3420.0)

        # Receipt email -> transaction
        resp_rcpt = self.client.post(
            "/api/emails/parse-text",
            json={
                "subject": "京东订单付款成功通知",
                "sender": "notice@jd.com",
                "body": "您的订单已完成付款成功，实付金额 299.00 元，商品：蓝牙键盘。",
            },
        )
        self.assertEqual(resp_rcpt.status_code, 200)
        rcpt_res = resp_rcpt.json()
        self.assertEqual(len(rcpt_res["transactions"]), 1)
        self.assertEqual(rcpt_res["transactions"][0]["amount"], 299.0)

        imp = self.client.post(
            "/api/emails/import",
            json={
                "transactions": rcpt_res["transactions"],
                "reminders": bill_res["reminders"],
                "account_id": None,
                "skip_duplicates": True,
                "email_logs": [
                    {
                        "message_uid": "msg-test-001",
                        "subject": "招商银行信用卡11月电子账单",
                        "sender": "cc@cmbchina.com",
                        "received_at": "2026-11-18 09:00",
                        "tx_imported": 1,
                        "rem_imported": 1,
                    }
                ],
            },
        )
        self.assertEqual(imp.status_code, 200)
        self.assertEqual(imp.json()["imported_tx_count"], 1)
        self.assertEqual(imp.json()["imported_rem_count"], 1)

        logs = self.client.get("/api/emails/logs").json()
        self.assertTrue(any(l["message_uid"] == "msg-test-001" for l in logs))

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
            json={"kind": "extra_cost", "amount": 0.3, "description": "发送保号短信", "sync_to_finance": True},
        )
        self.assertEqual(cost_res.status_code, 200)
        self.assertEqual(cost_res.json()["phone"]["extra_comm_cost"], 0.3)
        self.assertIsNotNone(cost_res.json()["transaction"])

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

        # Auto-generated advance reminder should already exist
        rems = self.client.get("/api/reminders?status=pending&source_type=phone_sim").json()
        self.assertTrue(any("菲律宾 Globe 主号" in r["title"] for r in rems))

        # Top up with mark_keep_alive=True -> advances keep-alive and closes pending reminder
        topup = self.client.post(
            f"/api/phone-numbers/{ph['id']}/record-cost",
            json={
                "kind": "topup",
                "amount": 50.0,
                "description": "Globe 充值保号",
                "sync_to_finance": True,
                "mark_keep_alive": True,
            },
        )
        self.assertEqual(topup.status_code, 200)
        self.assertEqual(topup.json()["phone"]["balance"], 70.0)
        self.assertGreater(topup.json()["phone"]["keep_alive_days_left"], 350)

    def test_11_bark_push_and_due_scheduler(self):
        from datetime import datetime, timedelta
        from unittest.mock import AsyncMock, patch

        # Configure Bark
        self.client.put(
            "/api/settings",
            json={
                "bark_enabled": "1",
                "bark_server_url": "https://api.day.app",
                "bark_device_key": "test_bark_key_123",
                "bark_group": "LifeHub",
                "bark_sound": "bell",
                "bark_push_on_create": "1",
                "bark_due_advance_min": "15",
                "extra_push_urls": "",
            },
        )

        class FakeResp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"code": 200, "message": "success"}

        due_soon = (datetime.now().astimezone() + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M")

        with patch("app.services.bark_service.httpx.AsyncClient.post", new=AsyncMock(return_value=FakeResp())) as mock_post:
            # 1. Creating reminder triggers immediate Bark confirmation push
            rem = self.client.post(
                "/api/reminders",
                json={
                    "title": "测试 Bark 提醒",
                    "description": "记得按时处理",
                    "due_at": due_soon,
                    "priority": "high",
                    "category": "life",
                },
            ).json()
            self.assertEqual(mock_post.call_count, 1)
            call_url = mock_post.call_args.args[0]
            self.assertEqual(call_url, "https://api.day.app/test_bark_key_123")
            payload = mock_post.call_args.kwargs["json"]
            self.assertEqual(payload["level"], "timeSensitive")
            self.assertEqual(payload["group"], "LifeHub")

            # 2. Due-check scheduler pushes due reminder ONCE, then skips on second run
            chk1 = self.client.post("/api/reminders/check-bark-due").json()
            self.assertGreaterEqual(chk1["pushed_count"], 1)
            calls_after_first = mock_post.call_count

            chk2 = self.client.post("/api/reminders/check-bark-due").json()
            self.assertEqual(chk2["pushed_count"], 0)
            self.assertEqual(mock_post.call_count, calls_after_first)

            # 3. Manual single reminder Bark push works
            manual = self.client.post(f"/api/reminders/{rem['id']}/push-bark").json()
            self.assertTrue(manual["ok"])
            self.assertEqual(mock_post.call_count, calls_after_first + 1)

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

    def test_13_credit_card_loan_and_optimal_repayment_planner(self):
        from datetime import datetime, timedelta

        today = datetime.now().astimezone().date()
        urgent_due_day = (today + timedelta(days=2)).day
        later_due_day = (today + timedelta(days=10)).day
        # Card B just passed statement day (e.g. yesterday) -> long interest-free period
        just_passed_stmt_day = (today - timedelta(days=2)).day
        # Card A statement day is upcoming so shorter free days
        upcoming_stmt_day = (today + timedelta(days=5)).day

        card_a = self.client.post(
            "/api/debt/cards",
            json={
                "name": "招行主力卡",
                "bank_name": "招商银行",
                "credit_limit": 30000,
                "current_debt": 22000,
                "statement_bill_amount": 8000,
                "statement_day": upcoming_stmt_day,
                "due_day": urgent_due_day,
                "swipe_fee_rate": 0.006,
            },
        ).json()
        card_b = self.client.post(
            "/api/debt/cards",
            json={
                "name": "广发周转卡",
                "bank_name": "广发银行",
                "credit_limit": 40000,
                "current_debt": 5000,
                "statement_bill_amount": 0,
                "statement_day": just_passed_stmt_day,
                "due_day": later_due_day,
                "swipe_fee_rate": 0.0055,
            },
        ).json()
        loan = self.client.post(
            "/api/debt/loans",
            json={
                "name": "消费信用贷",
                "lender": "微众银行",
                "total_principal": 50000,
                "remaining_principal": 30000,
                "monthly_payment": 2500,
                "due_day": urgent_due_day,
                "apr": 7.2,
            },
        ).json()

        ov = self.client.get("/api/debt/overview")
        self.assertEqual(ov.status_code, 200)
        self.assertEqual(ov.json()["summary"]["active_card_count"], 2)
        self.assertEqual(ov.json()["summary"]["active_loan_count"], 1)

        # Plan with 3000 cash -> 2500 covers rigid loan, 500 goes to Card A, remaining 7500 on Card A swiped from Card B
        plan_resp = self.client.post(
            "/api/debt/plan",
            json={
                "available_cash": 3000,
                "horizon_days": 30,
                "reserve_ratio": 0.05,
                "strategy": "balanced",
                "allow_relay": True,
            },
        )
        self.assertEqual(plan_resp.status_code, 200)
        plan = plan_resp.json()
        self.assertTrue(plan["summary"]["fully_covered"])
        self.assertEqual(plan["summary"]["cash_used"], 3000.0)
        self.assertEqual(plan["summary"]["swipe_used"], 7500.0)
        swipe_steps = [s for s in plan["steps"] if s["op_type"] == "swipe_repay_card"]
        self.assertEqual(len(swipe_steps), 1)
        self.assertEqual(swipe_steps[0]["source_id"], card_b["id"])
        self.assertEqual(swipe_steps[0]["target_id"], card_a["id"])
        self.assertEqual(swipe_steps[0]["amount"], 7500.0)

        # Execute swipe_repay_card step and verify card balances update
        step = swipe_steps[0]
        exec_resp = self.client.post(
            "/api/debt/operations",
            json={
                "op_type": step["op_type"],
                "source_card_id": step["source_id"],
                "target_card_id": step["target_id"],
                "amount": step["amount"],
                "fee_amount": step["fee_amount"],
                "sync_to_finance": True,
            },
        )
        self.assertEqual(exec_resp.status_code, 200)
        op_id = exec_resp.json()["id"]

        ov2 = self.client.get("/api/debt/overview").json()
        c_a2 = next(c for c in ov2["cards"] if c["id"] == card_a["id"])
        c_b2 = next(c for c in ov2["cards"] if c["id"] == card_b["id"])
        self.assertEqual(c_a2["remaining_bill"], 500.0)
        self.assertEqual(c_a2["current_debt"], 14500.0)
        self.assertEqual(c_b2["current_debt"], 12500.0)

        # Undo operation reverts balances cleanly
        self.assertEqual(self.client.delete(f"/api/debt/operations/{op_id}").status_code, 200)
        ov3 = self.client.get("/api/debt/overview").json()
        c_a3 = next(c for c in ov3["cards"] if c["id"] == card_a["id"])
        self.assertEqual(c_a3["remaining_bill"], 8000.0)
        self.assertEqual(c_a3["current_debt"], 22000.0)

        # Sync debt reminders creates reminders for upcoming card & loan
        sync_rem = self.client.post("/api/debt/sync-reminders?within_days=10")
        self.assertEqual(sync_rem.status_code, 200)
        self.assertGreaterEqual(sync_rem.json()["created_count"], 2)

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

        from_ms, to_ms = ctrader_service.parse_date_bounds_ms("2026-10-01", "2026-11-21")
        self.assertGreater(to_ms - from_ms, 50 * 86400 * 1000)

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
                # Verify 7-day chunk splitting would produce >= 8 chunks for Oct 1 -> Nov 21
                d1 = model_pb.ProtoOADeal(
                    dealId=101,
                    orderId=201,
                    positionId=301,
                    symbolId=1,
                    tradeSide=model_pb.BUY,
                    filledVolume=100,  # 1 oz = 0.01 lots for XAUUSD (lotSize=10000)
                    executionPrice=3500.0,
                    executionTimestamp=1760000000000,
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
                    executionTimestamp=1760000050000,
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
                    executionTimestamp=1760000055000,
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
            # 1. Range historical backfill from 2026-10-01 to 2026-11-21
            r1 = self.client.post(
                "/api/ctrader/sync",
                json={
                    "mode": "range",
                    "start_date": "2026-10-01",
                    "end_date": "2026-11-21",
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

            # 2. Default incremental sync starts from latest deal (1760000050000) - 3s = 1760000047000
            r2 = self.client.post("/api/ctrader/sync", json={"mode": "incremental"})
            self.assertEqual(r2.status_code, 200)
            body2 = r2.json()
            self.assertEqual(body2["sync_strategy"], "incremental_from_last")
            self.assertEqual(requested_windows[1][0], 1760000050000 - 3000)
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
        open_dt = datetime.datetime(2026, 11, 20, 23, 35, 0, tzinfo=cst)
        close_dt = datetime.datetime(2026, 11, 21, 1, 20, 0, tzinfo=cst)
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
                    "• 北京时间：2026-11-20 23:35:00",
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
                    "• 北京时间：2026-11-21 01:20:00",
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

    def test_20_ibkr_gateway_sync_and_daily_overview(self):
        from types import SimpleNamespace
        from datetime import datetime
        from app.db import get_conn, update_settings
        from app.services import ibgw_service

        with get_conn() as conn:
            conn.execute("DELETE FROM ibkr_equity_snapshots")
            conn.execute("DELETE FROM ibkr_positions")
            conn.execute("DELETE FROM ibkr_trades")
            conn.execute("DELETE FROM ibkr_cash_transactions")
            conn.execute("DELETE FROM ibgw_orders")

        update_settings(
            {
                "ibgw_enabled": "1",
                "ibgw_host": "127.0.0.1",
                "ibgw_port": "4002",
                "ibgw_client_id": "18",
                "ibgw_trading_mode": "paper",
                "ibgw_notify_fills": "0",
            }
        )

        class _FakeGatewayIB:
            def __init__(self):
                self._connected = False
                self.disconnectedEvent = []

            def isConnected(self):
                return self._connected

            async def connectAsync(self, host, port, clientId=18, timeout=12):
                self._connected = True

            def disconnect(self):
                self._connected = False

            def managedAccounts(self):
                return ["DU1234567"]

            async def accountSummaryAsync(self):
                return [
                    SimpleNamespace(account="DU1234567", tag="NetLiquidation", value="32000.00", currency="USD"),
                    SimpleNamespace(account="DU1234567", tag="TotalCashValue", value="10500.00", currency="USD"),
                    SimpleNamespace(account="DU1234567", tag="GrossPositionValue", value="21500.00", currency="USD"),
                ]

            def portfolio(self):
                return [
                    SimpleNamespace(
                        account="DU1234567",
                        contract=SimpleNamespace(conId=4815747, symbol="NVDA", secType="STK", currency="USD", localSymbol="NVDA"),
                        position=100.0,
                        marketPrice=148.0,
                        marketValue=14800.0,
                        averageCost=140.0,
                        unrealizedPNL=800.0,
                    )
                ]

            async def reqExecutionsAsync(self):
                return [
                    SimpleNamespace(
                        contract=SimpleNamespace(conId=265598, symbol="AAPL", secType="STK", currency="USD", localSymbol="AAPL"),
                        execution=SimpleNamespace(execId="GW_E1", acctNumber="DU1234567", orderId=55501, side="SLD", shares=10.0, price=230.0, time=datetime(2026, 11, 23, 10, 5, 1)),
                        commissionReport=SimpleNamespace(commission=1.0, realizedPNL=150.0),
                    ),
                    SimpleNamespace(
                        contract=SimpleNamespace(conId=272093, symbol="MSFT", secType="STK", currency="USD", localSymbol="MSFT"),
                        execution=SimpleNamespace(execId="GW_E2", acctNumber="DU1234567", orderId=55502, side="BOT", shares=5.0, price=420.0, time=datetime(2026, 11, 22, 15, 10, 0)),
                        commissionReport=SimpleNamespace(commission=1.05, realizedPNL=0.0),
                    ),
                ]

            async def reqAllOpenOrdersAsync(self):
                return []

            def openTrades(self):
                return []

        ibgw_service.reset_gateway_state_for_test()
        ibgw_service.set_ib_factory_for_test(lambda: _FakeGatewayIB())
        try:
            sync_resp = self.client.post("/api/ibkr/sync", json={"sync_grids": False})
            self.assertEqual(sync_resp.status_code, 200, sync_resp.text)
            sr = sync_resp.json()
            self.assertTrue(sr["ok"])
            self.assertEqual(sr["accounts"], ["DU1234567"])
            self.assertEqual(sr["trading_mode"], "paper")
            self.assertEqual(sr["equity_snapshots"], 1)
            self.assertEqual(sr["positions"], 1)
            self.assertEqual(sr["trades_inserted"], 2)

            ov = self.client.get("/api/ibkr/overview")
            self.assertEqual(ov.status_code, 200)
            body = ov.json()
            s = body["summary"]
            self.assertEqual(s["total_nav"], 32000.0)
            self.assertEqual(s["total_cash"], 10500.0)
            self.assertEqual(s["unrealized_pnl"], 800.0)
            self.assertEqual(s["total_realized_pnl"], 150.0)
            self.assertEqual(s["total_commission"], -2.05)
            self.assertEqual(s["total_net_pnl"], 147.95)
            self.assertTrue(body["gateway_status"]["connected"])
        finally:
            ibgw_service.set_ib_factory_for_test(None)
            ibgw_service.reset_gateway_state_for_test()
            update_settings({"ibgw_enabled": "0"})

    def test_21_global_proxy_switches_and_proxied_imap_gmail(self):
        import socket
        import threading
        from unittest.mock import patch
        from app.db import update_settings
        from app.services import email_service, proxy_service

        update_settings(
            {
                "global_proxy_url": "http://10.0.0.99:7890",
                "global_proxy_enabled": "1",
                "email_use_proxy": "1",
                "ai_use_proxy": "0",
                "ibkr_use_proxy": "1",
                "bark_use_proxy": "0",
                "ctrader_oauth_use_proxy": "1",
            }
        )
        self.assertEqual(proxy_service.resolve_proxy_url("email_use_proxy"), "http://10.0.0.99:7890")
        self.assertEqual(proxy_service.resolve_proxy_url("ai_use_proxy"), "")
        self.assertEqual(proxy_service.resolve_proxy_url("ibkr_use_proxy"), "http://10.0.0.99:7890")
        self.assertEqual(proxy_service.resolve_proxy_url("bark_use_proxy"), "")
        self.assertEqual(proxy_service.resolve_proxy_url("ctrader_oauth_use_proxy"), "http://10.0.0.99:7890")

        # Master switch off overrides all module switches
        update_settings({"global_proxy_enabled": "0"})
        self.assertEqual(proxy_service.resolve_proxy_url("email_use_proxy"), "")
        self.assertEqual(proxy_service.resolve_proxy_url("ctrader_oauth_use_proxy"), "")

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
                "imap.gmail.com",
                993,
                f"http://user1:pass1@127.0.0.1:{port}",
                timeout=5.0,
            )
            sock.close()
        finally:
            t.join(timeout=2)
            srv.close()

        self.assertEqual(len(captured_req), 1)
        self.assertIn("CONNECT imap.gmail.com:993 HTTP/1.1", captured_req[0])
        self.assertIn("Proxy-Authorization: Basic ", captured_req[0])

        # Verify Gmail-specific auth hint & test-proxy endpoint
        with patch.object(email_service, "_connect_imap", side_effect=Exception("[AUTHENTICATIONFAILED] Invalid credentials")):
            res = email_service.test_imap_connection(
                {"email_imap_host": "imap.gmail.com", "email_username": "u@gmail.com", "email_password": "bad"}
            )
            self.assertFalse(res["ok"])
            self.assertIn("应用专用密码", res["message"])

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

        update_settings({"global_proxy_url": "", "email_use_proxy": "0", "ibkr_use_proxy": "0"})

    def test_22_ai_chat_analyze_gmail_za_bank_hkd_and_bookkeep(self):
        from unittest.mock import patch
        from app.db import update_settings
        from app.services import email_service

        update_settings(
            {
                "ai_provider": "local_fallback",
                "email_imap_host": "imap.gmail.com",
                "email_imap_port": "993",
                "email_username": "june@gmail.com",
                "email_password": "app_password_16ch",
            }
        )

        za_email_body = (
            "众安银行\n"
            "你有一次「最股励」机会\n\n"
            "你好 June,\n"
            "你于 2026-11-24 12:14:11 使用 ZA Card (0720) 完成一笔以下消费\n\n"
            "消费金额:\n"
            "HKD 11.87\n"
            "消费商户: WECHAT PAY HONG KONG L\n\n"
            "你于此笔消费得到一次 4%「最股励」回赠机会，回赠机会将于 48 小时后失效。\n"
        )

        fake_raw = [
            {
                "uid": "<za-bank-20261124-001@za.group>",
                "imap_uid": "501",
                "subject": "你有一次「最股励」机会",
                "sender": "ZA Bank <no-reply@bank.za.group>",
                "received_at": "2026-11-24 12:15",
                "body": za_email_body,
                "attachments": [],
            }
        ]

        with patch.object(email_service, "_fetch_raw_emails_sync", return_value=fake_raw):
            r1 = self.client.post("/api/chat", json={"message": "分析邮件中的数据把消费的内容计入个人财务"})
            self.assertEqual(r1.status_code, 200, r1.text)
            b1 = r1.json()
            self.assertEqual(len(b1["created_transactions"]), 1)
            tx = b1["created_transactions"][0]
            self.assertEqual(tx["type"], "expense")
            self.assertAlmostEqual(tx["amount"], round(11.87 * 0.92, 2), places=2)
            self.assertEqual(tx["occurred_at"], "2026-11-24 12:14")
            self.assertIn("WECHAT PAY HONG KONG L", tx["description"])
            self.assertIn("ZA Card (0720)", tx["description"])
            self.assertIn("HKD 11.87", tx["description"])
            self.assertIn("已自动计入个人财务 1 笔", b1["message"]["content"])

            # Second identical chat request must deduplicate and not double-charge
            r2 = self.client.post("/api/chat", json={"message": "分析邮件中的数据把消费的内容计入个人财务"})
            self.assertEqual(r2.status_code, 200, r2.text)
            b2 = r2.json()
            self.assertEqual(len(b2["created_transactions"]), 0)
            self.assertIn("跳过重复入账 1 笔", b2["message"]["content"])

        update_settings({"email_imap_host": "", "email_username": "", "email_password": ""})

    def test_23_multi_email_accounts_crud_and_chat_aggregation(self):
        from unittest.mock import patch
        from app.db import get_conn, update_settings
        from app.services import email_service

        with get_conn() as conn:
            conn.execute("DELETE FROM email_accounts")
        update_settings({"ai_provider": "local_fallback", "global_proxy_url": "http://10.0.0.8:7890", "global_proxy_enabled": "1"})

        a1 = self.client.post(
            "/api/email-accounts",
            json={
                "name": "主Gmail",
                "imap_host": "imap.gmail.com",
                "imap_port": 993,
                "username": "june@gmail.com",
                "password": "gmail_app_pwd",
                "use_ssl": True,
                "use_proxy": True,
                "enabled": True,
            },
        )
        self.assertEqual(a1.status_code, 200, a1.text)
        id1 = a1.json()["id"]
        self.assertEqual(a1.json()["password"], "")
        self.assertTrue(a1.json()["has_password"])

        a2 = self.client.post(
            "/api/email-accounts",
            json={
                "name": "QQ账单",
                "imap_host": "imap.qq.com",
                "imap_port": 993,
                "username": "76870@qq.com",
                "password": "qq_auth_code",
                "use_ssl": True,
                "use_proxy": False,
                "enabled": True,
            },
        )
        self.assertEqual(a2.status_code, 200, a2.text)
        id2 = a2.json()["id"]

        # Update name with blank password keeps existing password
        upd = self.client.put(f"/api/email-accounts/{id2}", json={"name": "QQ主力账单", "password": ""})
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.json()["name"], "QQ主力账单")
        self.assertTrue(upd.json()["has_password"])

        seen_calls = []

        def _fake_fetch_raw(settings, days=14, limit=25, unread_only=False):
            user = settings["email_username"]
            seen_calls.append((user, settings.get("email_use_proxy")))
            if user == "june@gmail.com":
                return [
                    {
                        "uid": "<multi-gmail-001@gmail.com>",
                        "imap_uid": "10",
                        "subject": "众安银行消费通知",
                        "sender": "ZA Bank <no-reply@za.group>",
                        "received_at": "2026-11-24 10:00",
                        "body": "你于 2026-11-24 10:00:00 使用 ZA Card (0720) 完成一笔以下消费\n消费金额:\nHKD 100.00\n消费商户: APPLE STORE HK",
                        "attachments": [],
                    }
                ]
            return [
                {
                    "uid": "<multi-qq-001@qq.com>",
                    "imap_uid": "20",
                    "subject": "付款成功通知",
                    "sender": "Alipay <service@alipay.com>",
                    "received_at": "2026-11-24 11:00",
                    "body": "您于 2026-11-24 11:00 付款成功，实付金额：¥35.50，商户：瑞幸咖啡",
                    "attachments": [],
                }
            ]

        with patch.object(email_service, "_fetch_raw_emails_sync", side_effect=_fake_fetch_raw):
            # 1. Fetch all enabled mailboxes
            f_all = self.client.post("/api/emails/fetch-parse", json={"days": 7, "limit": 20})
            self.assertEqual(f_all.status_code, 200, f_all.text)
            body_all = f_all.json()
            self.assertEqual(len(body_all["emails"]), 2)
            self.assertEqual(len(body_all["transactions"]), 2)
            self.assertEqual(seen_calls, [("june@gmail.com", "1"), ("76870@qq.com", "0")])

            # 2. Fetch single specific mailbox
            seen_calls.clear()
            f_one = self.client.post("/api/emails/fetch-parse", json={"days": 7, "limit": 20, "account_id": id2})
            self.assertEqual(f_one.status_code, 200)
            self.assertEqual(len(f_one.json()["emails"]), 1)
            self.assertEqual(seen_calls, [("76870@qq.com", "0")])

            # 3. AI Chat aggregates & bookkeeps both mailboxes
            chat_res = self.client.post("/api/chat", json={"message": "分析邮件中的数据把消费的内容计入个人财务"})
            self.assertEqual(chat_res.status_code, 200, chat_res.text)
            cb = chat_res.json()
            self.assertEqual(len(cb["created_transactions"]), 2)
            self.assertIn("主Gmail", cb["message"]["content"])
            self.assertIn("QQ主力账单", cb["message"]["content"])

        # Cleanup
        self.assertEqual(self.client.delete(f"/api/email-accounts/{id1}").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/email-accounts/{id2}").status_code, 200)
        self.assertEqual(len(self.client.get("/api/email-accounts").json()), 0)
        update_settings({"global_proxy_url": ""})

    def test_24_multi_channel_bill_reconciliation_and_auto_cards(self):
        # Clean DB to test end-to-end Alipay + WeChat + Bank Email + Cash reconciliation cleanly
        from app.db import reset_all_data

        reset_all_data(reseed=False)

        # 1. Upload Alipay CSV with real combined payment methods & installment formats
        alipay_csv = (
            "支付宝交易记录明细查询\n"
            "交易时间,交易分类,交易对方,对方账号,商品说明,收/支,金额,收/付款方式,交易状态,交易订单号,商家订单号,备注\n"
            "2026-11-20 12:30:00,餐饮美食,瑞幸咖啡,luckin,生椰拿铁,支出,28.50,广发银行信用卡(3955)&红包,交易成功,ALI20261120001,,\n"
            "2026-11-21 18:10:00,数码电器,京东商城,jd,显示器,支出,1549.00,招商银行信用卡分期(9613) 12期&招商银行满减,交易成功,ALI20261121002,,\n"
            "2026-11-21 19:00:00,日用百货,便利店,store,矿泉水,支出,5.00,花呗,交易成功,ALI20261121003,,\n"
            "2026-11-21 20:00:00,信用借还,广发银行,cgb,还款,不计收支,2000.00,工商银行储蓄卡(1797),还款成功,ALI20261121004,,\n"
            "2026-11-21 21:00:00,家居家装,某店,shop,关闭订单,支出,99.00,广发银行信用卡(3955),交易关闭,ALI20261121005,,\n"
        ).encode("gb18030")

        p_ali = self.client.post(
            "/api/bills/parse-upload",
            files={"file": ("支付宝交易明细.csv", alipay_csv, "text/csv")},
        )
        self.assertEqual(p_ali.status_code, 200, p_ali.text)
        ali_body = p_ali.json()
        self.assertEqual(len(ali_body["transactions"]), 3)
        self.assertEqual(ali_body["transactions"][0]["card_last4"], "3955")
        self.assertEqual(ali_body["transactions"][0]["bank_name"], "广发银行")
        self.assertEqual(ali_body["transactions"][1]["card_last4"], "9613")
        self.assertEqual(ali_body["transactions"][1]["bank_name"], "招商银行")
        self.assertEqual(ali_body["transactions"][2]["account_display_name"], "支付宝花呗")
        self.assertGreaterEqual(len(ali_body["detected_cards"]), 3)

        # 2. Upload WeChat CSV sharing card (3955) + debit card (1797) + 零钱 + skipped full refund
        wechat_csv = (
            "微信支付账单明细\n"
            "交易时间,交易类型,交易对方,商品,收/支,金额(元),支付方式,当前状态,交易单号,商户单号,备注\n"
            "2026-11-22 19:15:00,商户消费,海底捞火锅,聚餐,支出,¥286.00,广发银行信用卡(3955),支付成功,WX20261122001,,\n"
            "2026-11-22 20:00:00,商户消费,山姆会员店,日用品,支出,¥199.00,工商银行储蓄卡(1797),支付成功,WX20261122002,,\n"
            "2026-11-22 21:00:00,商户消费,退单商户,退货,支出,¥88.00,广发银行信用卡(3955),已全额退款,WX20261122003,,\n"
            "2026-11-23 09:00:00,商户消费,早餐店,豆浆油条,支出,¥12.00,零钱,支付成功,WX20261123004,,\n"
        ).encode("utf-8-sig")

        p_wx = self.client.post(
            "/api/bills/parse-upload",
            files={"file": ("微信支付账单.csv", wechat_csv, "text/csv")},
        )
        self.assertEqual(p_wx.status_code, 200, p_wx.text)
        wx_body = p_wx.json()
        self.assertEqual(len(wx_body["transactions"]), 3)  # full refund skipped

        # 3. Parse bank credit card monthly statement email containing BOTH a WeChat-via-3955 duplicate AND a direct POS swipe!
        stmt_res = self.client.post(
            "/api/emails/parse-text",
            json={
                "subject": "广发银行信用卡11月电子账单（尾号3955）",
                "sender": "cgb@cgbchina.com.cn",
                "body": (
                    "本期应还金额：人民币 1,500.00 元，最后还款日：2026-12-10。\n"
                    "2026-11-22 财付通-海底捞火锅 3955 286.00\n"
                    "2026-11-23 中石化加油站POS 3955 320.00\n"
                    "2026-11-24 自动还款 3955 -1000.00\n"
                ),
            },
        )
        self.assertEqual(stmt_res.status_code, 200, stmt_res.text)
        stmt_body = stmt_res.json()
        self.assertEqual(len(stmt_body["reminders"]), 1)
        self.assertEqual(len(stmt_body["transactions"]), 2)  # auto repayment skipped, 2 swipes kept

        # 4. Parse ZA Card HKD direct swipe email (0720)
        za_res = self.client.post(
            "/api/emails/parse-text",
            json={
                "subject": "众安银行消费通知",
                "sender": "ZA Bank <no-reply@za.group>",
                "body": "你于 2026-11-24 12:14:11 使用 ZA Card (0720) 完成一笔以下消费\n消费金额:\nHKD 100.00\n消费商户: APPLE STORE HK",
            },
        )
        self.assertEqual(za_res.status_code, 200)
        za_txs = za_res.json()["transactions"]
        self.assertEqual(len(za_txs), 1)
        self.assertEqual(za_txs[0]["card_last4"], "0720")

        # 5. Batch import Alipay + WeChat + Bank Email transactions with auto_create_accounts & auto_reconcile
        all_import_txs = ali_body["transactions"] + wx_body["transactions"] + stmt_body["transactions"] + za_txs
        imp = self.client.post(
            "/api/emails/import",
            json={
                "transactions": all_import_txs,
                "reminders": stmt_body["reminders"],
                "account_id": None,
                "skip_duplicates": True,
                "auto_create_accounts": True,
                "auto_reconcile": True,
                "email_logs": [],
            },
        )
        self.assertEqual(imp.status_code, 200, imp.text)
        imp_body = imp.json()
        self.assertEqual(imp_body["imported_tx_count"], 9)
        self.assertEqual(imp_body["reconciliation"]["newly_matched_count"], 1)  # 海底捞 ¥286 matched across WeChat & CGB 3955!

        # 6. Verify auto-created credit_cards & accounts (no duplicates for card 3955 shared across Alipay, WeChat & Email!)
        debt_ov = self.client.get("/api/debt/overview").json()
        cc_last4s = [c["last4"] for c in debt_ov["cards"]]
        self.assertIn("3955", cc_last4s)
        self.assertIn("9613", cc_last4s)
        self.assertEqual(cc_last4s.count("3955"), 1)  # deduplicated across 3 sources!

        accs = self.client.get("/api/accounts").json()["accounts"]
        acc_names = [a["name"] for a in accs]
        self.assertTrue(any("1797" in n for n in acc_names))
        self.assertTrue(any("0720" in n for n in acc_names))
        self.assertTrue(any("微信零钱" in n for n in acc_names))

        # 7. Add a Cash transaction and verify auto-created 现金钱包
        cash_res = self.client.post(
            "/api/transactions",
            json={
                "type": "expense",
                "amount": 45.0,
                "category": "餐饮",
                "description": "菜市场买菜",
                "source_type": "cash",
                "payment_channel": "cash",
                "payment_method": "现金",
            },
        )
        self.assertEqual(cash_res.status_code, 200, cash_res.text)
        self.assertEqual(cash_res.json()["reconcile_status"], "cash")
        self.assertIn("现金", cash_res.json()["account_name"])

        # 8. Check unified reconciliation overview: zero double-counting of ¥286, direct swipes (¥320 + ¥92) & cash (¥45) included!
        ov = self.client.get("/api/bills/reconcile/overview").json()
        # Effective = 3 Alipay + 3 WeChat + 2 Direct Cards (¥320 + ¥92) + 1 Cash (¥45) = 9 (duplicate ¥286 excluded!)
        self.assertEqual(ov["summary"]["total_effective_count"], 9)
        self.assertEqual(ov["summary"]["matched_count"], 1)
        self.assertEqual(ov["summary"]["deduped_count"], 1)
        self.assertAlmostEqual(ov["summary"]["deduped_expense_saved"], 286.0, places=2)
        self.assertEqual(ov["summary"]["direct_card_count"], 2)
        self.assertEqual(ov["summary"]["cash_count"], 1)
        expected_total_exp = round(28.50 + 1549.00 + 5.00 + 286.00 + 199.00 + 12.00 + 320.00 + 92.00 + 45.00, 2)
        self.assertAlmostEqual(ov["summary"]["total_expense"], expected_total_exp, places=2)

        # Verify /api/transactions default unsettled_summary also excludes the duplicate ¥286!
        tx_list = self.client.get("/api/transactions").json()
        self.assertAlmostEqual(tx_list["unsettled_summary"]["expense"], expected_total_exp, places=2)

    def test_25_chinese_bank_html_statements_cgb_cmb_ignore_credit_limit(self):
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        from app.services.email_service import _extract_body_and_attachments
        from app.services.ai_service import _local_parse_email

        # 1. Realistic CGB (广发) nested HTML table e-statement with 个人消费额度 60,000 + tabular summary + detail rows
        cgb_html = """
        <html><body>
        <table><tr><td>
          <p>尊敬的先生，您好！以下是您2026年11月的信用卡账单：</p>
          <p>账单周期:2026/10/21-2026/11/20 账单日:2026/11/20 个人消费额度:60,000.00</p>
          <table>
            <tr><td>卡号末四位</td><td>本期账单金额</td><td>最低还款额</td><td>最后还款日</td><td>入账货币</td></tr>
            <tr><td>3955</td><td>3,373.45</td><td>337.35</td><td>2026/12/10</td><td>人民币</td></tr>
          </table>
          <table>
            <tr><td>交易日期</td><td>入账日期</td><td>交易摘要</td><td>交易币种</td><td>交易金额</td><td>入账金额</td></tr>
            <tr><td><div>2026/11/12</div></td><td><div>2026/11/13</div></td><td><div>支付宝-瑞幸咖啡</div></td><td>RMB</td><td>28.50</td><td>28.50</td></tr>
            <tr><td><div>2026/11/15</div></td><td><div>2026/11/16</div></td><td><div>中石化加油站POS</div></td><td>RMB</td><td>320.00</td><td>320.00</td></tr>
            <tr><td><div>2026/11/18</div></td><td><div>2026/11/18</div></td><td><div>支付宝还款</div></td><td>RMB</td><td>-1,000.00</td><td>-1,000.00</td></tr>
          </table>
        </td></tr></table>
        </body></html>
        """
        msg_cgb = MIMEMultipart("alternative")
        msg_cgb.attach(MIMEText("请使用支持HTML的客户端查看广发信用卡电子账单", "plain", "utf-8"))
        msg_cgb.attach(MIMEText(cgb_html, "html", "utf-8"))
        cgb_body, _ = _extract_body_and_attachments(msg_cgb)
        self.assertIn("\t", cgb_body)

        cgb_parsed = _local_parse_email(
            "广发信用卡 2026年11月电子账单",
            "广发银行 <creditcard@cgbchina.com.cn>",
            "2026-11-21 12:43",
            cgb_body,
        )
        self.assertEqual(len(cgb_parsed["reminders"]), 1)
        cgb_rem = cgb_parsed["reminders"][0]
        self.assertAlmostEqual(cgb_rem["linked_amount"], 3373.45, places=2)  # NOT 60000 credit limit!
        self.assertTrue((cgb_rem["due_at"] or "").startswith("2026-12-10"))  # NOT 2026-10-21 cycle start!
        self.assertIn("60,000.00", cgb_rem["description"])
        self.assertEqual(len(cgb_parsed["transactions"]), 2)  # repayment skipped, 2 swipes extracted!
        self.assertEqual(cgb_parsed["transactions"][0]["card_last4"], "3955")
        self.assertEqual(cgb_parsed["transactions"][0]["bank_name"], "广发银行")
        self.assertAlmostEqual(cgb_parsed["transactions"][0]["amount"], 28.50, places=2)
        self.assertAlmostEqual(cgb_parsed["transactions"][1]["amount"], 320.00, places=2)

        # 2. Realistic CMB (招行) nested HTML e-statement with 信用额度 ¥94,000.00 (MUST NOT become reminder amount!) & MMDD rows
        cmb_html = """
        <html><body>
        <table><tr><td>
          <p>尊敬的先生，您好！以下是您的个人消费卡账户 11月账单</p>
          <p>信用额度：¥94,000.00 可用额度：¥91,669.91</p>
          <p>本期应还金额：¥2,330.09 最后还款日：2026/12/09</p>
          <table>
            <tr><td>交易日</td><td>记账日</td><td>交易摘要</td><td>人民币金额</td><td>卡号末四位</td><td>交易地金额</td></tr>
            <tr><td>1112</td><td>1113</td><td>财付通-美团外卖</td><td>38.50</td><td>9613</td><td>38.50(CN)</td></tr>
            <tr><td>1115</td><td>1116</td><td>APPLE.COM/BILL</td><td>68.00</td><td>9613</td><td>68.00(CN)</td></tr>
          </table>
        </td></tr></table>
        </body></html>
        """
        msg_cmb = MIMEMultipart("alternative")
        msg_cmb.attach(MIMEText("您的招商银行信用卡电子账单已送达", "plain", "utf-8"))
        msg_cmb.attach(MIMEText(cmb_html, "html", "utf-8"))
        cmb_body, _ = _extract_body_and_attachments(msg_cmb)

        cmb_parsed = _local_parse_email(
            "招商银行信用卡电子账单",
            "招商银行信用卡 <ccsvc@message.cmbchina.com>",
            "2026-11-21 12:38",
            cmb_body,
        )
        self.assertEqual(len(cmb_parsed["reminders"]), 1)
        cmb_rem = cmb_parsed["reminders"][0]
        self.assertAlmostEqual(cmb_rem["linked_amount"], 2330.09, places=2)  # NOT 94000 credit limit!
        self.assertTrue((cmb_rem["due_at"] or "").startswith("2026-12-09"))
        self.assertIn("94,000.00", cmb_rem["description"])
        self.assertEqual(len(cmb_parsed["transactions"]), 2)
        self.assertEqual(cmb_parsed["transactions"][0]["card_last4"], "9613")
        self.assertEqual(cmb_parsed["transactions"][0]["bank_name"], "招商银行")
        self.assertEqual(cmb_parsed["transactions"][0]["occurred_at"], "2026-11-12 12:00")
        self.assertAlmostEqual(cmb_parsed["transactions"][0]["amount"], 38.50, places=2)

        # 3. Summary-only CMB email where ONLY 信用额度 ¥94,000.00 exists (no due amount) -> linked_amount MUST be None!
        cmb_limit_only = _local_parse_email(
            "招商银行信用卡电子账单",
            "招商银行信用卡 <ccsvc@message.cmbchina.com>",
            "2026-11-21 12:38",
            "尊敬的先生，您好！个人消费卡账户 11月账单，信用额度 ¥94,000.00，本期应还金额请登录App查看。",
        )
        self.assertEqual(len(cmb_limit_only["reminders"]), 1)
        self.assertIsNone(cmb_limit_only["reminders"][0]["linked_amount"])

    def test_26_stock_grid_trading_ledger_and_quotes(self):
        from unittest.mock import AsyncMock, patch
        from app.services import grid_service

        # 1. Create an A-share ETF arithmetic grid strategy (510300, 3.60 ~ 4.20, step 0.10, 1000 shares/grid)
        r_create = self.client.post(
            "/api/grids",
            json={
                "name": "沪深300ETF网格",
                "symbol": "510300",
                "market": "CN",
                "grid_type": "arithmetic",
                "lower_price": 3.60,
                "upper_price": 4.20,
                "step_value": 0.10,
                "shares_per_grid": 1000,
                "fee_rate": 0.0001,
                "min_fee": 0.0,
                "stamp_tax_rate": 0.0,
                "current_price": 4.00,
            },
        )
        self.assertEqual(r_create.status_code, 200, r_create.text)
        detail = r_create.json()
        sid = detail["strategy"]["id"]
        self.assertEqual(detail["summary"]["level_count"], 7)  # 3.6, 3.7, 3.8, 3.9, 4.0, 4.1, 4.2
        self.assertEqual(detail["summary"]["grid_count"], 6)

        # 2. Buy two grid tranches: 4.00 (level 4) and 3.90 (level 3)
        t1 = self.client.post(
            f"/api/grids/{sid}/trades",
            json={"side": "buy", "price": 4.00, "quantity": 1000, "traded_at": "2026-11-20 10:00"},
        )
        self.assertEqual(t1.status_code, 200, t1.text)
        self.assertAlmostEqual(t1.json()["trade"]["fee"], 0.40, places=2)

        t2 = self.client.post(
            f"/api/grids/{sid}/trades",
            json={"side": "buy", "price": 3.90, "quantity": 1000, "traded_at": "2026-11-21 10:00"},
        )
        self.assertEqual(t2.status_code, 200)
        d2 = t2.json()["detail"]
        self.assertEqual(d2["summary"]["holding_qty"], 2000.0)
        # Lowest held lot is level 3 (3.90) -> next buy is level 2 (3.80), next sell is level 4 (4.00)
        self.assertAlmostEqual(d2["signals"]["next_buy"]["price"], 3.80, places=4)
        self.assertAlmostEqual(d2["signals"]["next_sell"]["price"], 4.00, places=4)
        self.assertTrue(d2["signals"]["sell_triggered"])  # current_price=4.00 >= 4.00

        # 3. Sell 1000 shares at 4.00 -> pairs against 3.90 lot (highest buy < 4.00), NOT 4.00!
        t3 = self.client.post(
            f"/api/grids/{sid}/trades",
            json={"side": "sell", "price": 4.00, "quantity": 1000, "traded_at": "2026-11-22 14:30"},
        )
        self.assertEqual(t3.status_code, 200)
        d3 = t3.json()["detail"]
        self.assertEqual(d3["summary"]["holding_qty"], 1000.0)
        self.assertEqual(d3["summary"]["completed_grids"], 1)
        self.assertEqual(len(d3["pairs"]), 1)
        self.assertAlmostEqual(d3["pairs"][0]["buy_price"], 3.90, places=4)
        self.assertAlmostEqual(d3["pairs"][0]["sell_price"], 4.00, places=4)
        # Gross profit 100.00 - buy fee 0.39 - sell fee 0.40 = 99.21
        self.assertAlmostEqual(d3["summary"]["realized_pnl"], 99.21, places=2)
        self.assertEqual(d3["pairs"][0]["holding_days"], 1)

        # 4. Refresh quotes (mocked Tencent quote) -> price drops to 3.85, triggers buy at 3.90
        fake_quote_map = {
            "sh510300": {"name": "沪深300ETF", "price": 3.85, "prev_close": 3.95, "change_pct": -2.53}
        }
        with patch("app.main.fetch_tencent_quotes", new=AsyncMock(return_value=fake_quote_map)):
            r_q = self.client.post("/api/grids/refresh-quotes")
            self.assertEqual(r_q.status_code, 200, r_q.text)
            self.assertEqual(r_q.json()["updated_count"], 1)

        d4 = self.client.get(f"/api/grids/{sid}").json()
        self.assertAlmostEqual(d4["strategy"]["current_price"], 3.85, places=4)
        self.assertTrue(d4["signals"]["buy_triggered"])  # remaining lot at 4.00 -> next buy 3.90 >= 3.85

        # 4.1 Updating step_value (0.10 -> 0.05) recalculates levels AND re-maps existing buy trade grid_levels!
        r_patch = self.client.patch(f"/api/grids/{sid}", json={"step_value": 0.05})
        self.assertEqual(r_patch.status_code, 200, r_patch.text)
        dp = r_patch.json()
        self.assertAlmostEqual(dp["strategy"]["step_value"], 0.05, places=4)
        self.assertEqual(dp["summary"]["grid_count"], 12)  # 3.60..4.20 at 0.05 step
        # Remaining buy lot at 4.00 moves from old level 4 -> new level 8 (4.00), so next_buy=3.95, next_sell=4.05!
        self.assertAlmostEqual(dp["signals"]["next_buy"]["price"], 3.95, places=4)
        self.assertAlmostEqual(dp["signals"]["next_sell"]["price"], 4.05, places=4)
        # Restore step_value to 0.10 before cleanup assertions
        self.assertEqual(self.client.patch(f"/api/grids/{sid}", json={"step_value": 0.10}).status_code, 200)

        # 5. List portfolio overview + delete trade + delete strategy
        r_list = self.client.get("/api/grids")
        self.assertEqual(r_list.status_code, 200)
        self.assertEqual(r_list.json()["portfolio"]["completed_grids"], 1)
        self.assertEqual(r_list.json()["portfolio"]["triggered_count"], 1)

        # Verify Tencent quote text parser & code mapping directly
        self.assertEqual(grid_service.to_tencent_code("510300", "CN"), "sh510300")
        self.assertEqual(grid_service.to_tencent_code("000001", "CN"), "sz000001")
        self.assertEqual(grid_service.to_tencent_code("700", "HK"), "hk00700")
        self.assertEqual(grid_service.to_tencent_code("AAPL", "US"), "usAAPL")
        parsed_q = grid_service.parse_tencent_quote_text('v_sh510300="1~沪深300ETF~510300~3.880~3.900~";')
        self.assertAlmostEqual(parsed_q["sh510300"]["price"], 3.88, places=4)

        sell_tid = t3.json()["trade"]["id"]
        r_del_t = self.client.delete(f"/api/grids/trades/{sell_tid}")
        self.assertEqual(r_del_t.status_code, 200)
        self.assertEqual(r_del_t.json()["detail"]["summary"]["holding_qty"], 2000.0)

        r_del_s = self.client.delete(f"/api/grids/{sid}")
        self.assertEqual(r_del_s.status_code, 200)
        self.assertTrue(r_del_s.json()["deleted"])

    def test_27_ibkr_gateway_sync_to_stock_grids_and_quote_fallback(self):
        from types import SimpleNamespace
        from datetime import datetime
        from unittest.mock import AsyncMock, patch
        from app.db import get_conn, now_iso, update_settings
        from app.services import ibgw_service

        ts = now_iso()
        # Seed IBKR positions & trades (HK ETF 3152 -> canonical 03152)
        with get_conn() as conn:
            conn.execute("DELETE FROM ibkr_positions")
            conn.execute("DELETE FROM ibkr_trades")
            conn.execute(
                """INSERT INTO ibkr_positions
                (account_id, report_date, conid, symbol, asset_category, description, currency, fx_rate_to_base,
                 position, mark_price, position_value, position_value_base, open_price, cost_basis,
                 unrealized_pnl, unrealized_pnl_base, side, updated_at)
                VALUES ('DU21801100', '2026-11-25', '70001', '3152', 'STK', 'A博时港元ETF', 'HKD', 0.128,
                        20, 1085.5, 21710.0, 2778.88, 1060.0, 21200.0, 510.0, 65.28, 'Long', ?)""",
                (ts,),
            )
            conn.execute(
                """INSERT INTO ibkr_trades
                (trade_key, account_id, trade_id, order_id, conid, symbol, asset_category, description, currency,
                 fx_rate_to_base, side, open_close, quantity, trade_price, proceeds, proceeds_base, commission,
                 commission_base, realized_pnl, realized_pnl_base, trade_date, trade_time, report_date, executed_at, created_at)
                VALUES
                ('IBKR_T_001', 'DU21801100', '1001', 'O1', '70001', '3152', 'STK', 'A博时港元ETF', 'HKD', 0.128,
                 'BUY', 'O', 20, 1050.0, -21000.0, -2688.0, -18.5, -2.37, 0.0, 0.0, '2026-11-20', '10:15:00', '2026-11-20', '2026-11-20 10:15:00', ?),
                ('IBKR_T_002', 'DU21801100', '1002', 'O2', '70001', '3152', 'STK', 'A博时港元ETF', 'HKD', 0.128,
                 'SELL', 'C', -10, 1090.0, 10900.0, 1395.2, -12.0, -1.54, 400.0, 51.2, '2026-11-24', '14:20:00', '2026-11-24', '2026-11-24 14:20:00', ?)""",
                (ts, ts),
            )

        # 1. Candidates endpoint lists 03152 with 2 unimported trades
        cands = self.client.get("/api/grids/ibkr-candidates")
        self.assertEqual(cands.status_code, 200, cands.text)
        items = cands.json()["items"]
        hk_item = next(x for x in items if x["symbol"] == "03152")
        self.assertEqual(hk_item["market"], "HK")
        self.assertEqual(hk_item["unimported_trade_count"], 2)
        self.assertAlmostEqual(hk_item["mark_price"], 1085.5, places=2)

        # 2. One-click create grid & import trades from IBKR
        sync1 = self.client.post("/api/grids/sync-ibkr", json={"create_symbols": ["03152"], "default_step_pct": 3.0})
        self.assertEqual(sync1.status_code, 200, sync1.text)
        sb1 = sync1.json()
        self.assertEqual(len(sb1["created_strategies"]), 1)
        self.assertEqual(sb1["imported_trades"], 2)
        sid = sb1["created_strategies"][0]["id"]

        d1 = self.client.get(f"/api/grids/{sid}").json()
        self.assertEqual(d1["summary"]["holding_qty"], 10.0)
        self.assertEqual(d1["summary"]["completed_grids"], 1)
        self.assertAlmostEqual(d1["summary"]["total_fees"], 30.5, places=2)
        self.assertEqual(d1["trades"][0]["source_type"], "ibkr")

        # 3. Re-sync must be 100% deduplicated
        sync2 = self.client.post("/api/grids/sync-ibkr", json={"strategy_id": sid})
        self.assertEqual(sync2.status_code, 200)
        self.assertEqual(sync2.json()["imported_trades"], 0)
        self.assertEqual(sync2.json()["skipped_duplicates"], 2)

        # 4. Refresh quotes falls back to IBKR mark_price when Tencent returns empty
        self.client.patch(f"/api/grids/{sid}", json={"current_price": 0})
        with patch("app.main.fetch_tencent_quotes", new=AsyncMock(return_value={})):
            rq = self.client.post(f"/api/grids/refresh-quotes?strategy_id={sid}")
            self.assertEqual(rq.status_code, 200)
            self.assertEqual(rq.json()["updated_count"], 1)
            self.assertEqual(rq.json()["ibkr_fallback_count"], 1)
        d_q = self.client.get(f"/api/grids/{sid}").json()
        self.assertAlmostEqual(d_q["strategy"]["current_price"], 1085.5, places=2)

        # 5. Live IB Gateway sync automatically imports a new execution into the linked grid
        class _FakeExecIB:
            def isConnected(self):
                return True

            async def connectAsync(self, *a, **kw):
                return None

            def disconnect(self):
                pass

            def managedAccounts(self):
                return ["DU21801100"]

            async def accountSummaryAsync(self):
                return []

            def portfolio(self):
                return []

            async def reqExecutionsAsync(self):
                return [
                    SimpleNamespace(
                        contract=SimpleNamespace(conId=70001, symbol="3152", secType="STK", currency="HKD", localSymbol="3152"),
                        execution=SimpleNamespace(execId="1003", acctNumber="DU21801100", orderId=3, side="SLD", shares=10.0, price=1100.0, time=datetime(2026, 11, 25, 15, 0, 0)),
                        commissionReport=SimpleNamespace(commission=11.0, realizedPNL=500.0),
                    )
                ]

            async def reqAllOpenOrdersAsync(self):
                return []

            def openTrades(self):
                return []

        update_settings({"ibgw_enabled": "1", "ibgw_port": "4002", "ibgw_notify_fills": "0"})
        ibgw_service.reset_gateway_state_for_test()
        ibgw_service.set_ib_factory_for_test(lambda: _FakeExecIB())
        try:
            gw_sync = self.client.post("/api/ibgw/sync", json={"sync_grids": True})
            self.assertEqual(gw_sync.status_code, 200, gw_sync.text)
            self.assertEqual(gw_sync.json()["grid_trades_imported"], 1)
        finally:
            ibgw_service.set_ib_factory_for_test(None)
            ibgw_service.reset_gateway_state_for_test()
            update_settings({"ibgw_enabled": "0"})

        d_after = self.client.get(f"/api/grids/{sid}").json()
        self.assertEqual(d_after["summary"]["holding_qty"], 0.0)
        self.assertEqual(d_after["summary"]["completed_grids"], 2)

        # Cleanup
        self.assertEqual(self.client.delete(f"/api/grids/{sid}").status_code, 200)

    def test_28_init_db_migrates_legacy_grid_tables_without_new_columns(self):
        import sqlite3
        from contextlib import closing
        from app.db import DB_PATH, init_db

        # Simulate a database created before external_ref / ibkr_auto_sync were added
        with closing(sqlite3.connect(DB_PATH)) as raw_conn:
            with raw_conn:
                raw_conn.executescript(
                    """
                    DROP INDEX IF EXISTS idx_stock_trades_ext_ref;
                    DROP TABLE IF EXISTS stock_trades;
                    DROP TABLE IF EXISTS grid_strategies;
                    CREATE TABLE grid_strategies (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL DEFAULT '',
                        symbol TEXT NOT NULL,
                        market TEXT NOT NULL DEFAULT 'CN',
                        currency TEXT NOT NULL DEFAULT 'CNY',
                        grid_type TEXT NOT NULL DEFAULT 'arithmetic',
                        lower_price REAL NOT NULL DEFAULT 0,
                        upper_price REAL NOT NULL DEFAULT 0,
                        step_value REAL NOT NULL DEFAULT 0,
                        shares_per_grid REAL NOT NULL DEFAULT 100,
                        base_price REAL NOT NULL DEFAULT 0,
                        fee_rate REAL NOT NULL DEFAULT 0.00025,
                        min_fee REAL NOT NULL DEFAULT 5,
                        stamp_tax_rate REAL NOT NULL DEFAULT 0,
                        stamp_tax_side TEXT NOT NULL DEFAULT 'sell',
                        current_price REAL NOT NULL DEFAULT 0,
                        prev_close REAL NOT NULL DEFAULT 0,
                        quote_name TEXT DEFAULT '',
                        price_updated_at TEXT DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'active',
                        notes TEXT DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE stock_trades (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        strategy_id INTEGER NOT NULL REFERENCES grid_strategies(id) ON DELETE CASCADE,
                        side TEXT NOT NULL,
                        price REAL NOT NULL,
                        quantity REAL NOT NULL,
                        fee REAL NOT NULL DEFAULT 0,
                        tax REAL NOT NULL DEFAULT 0,
                        grid_level INTEGER,
                        traded_at TEXT NOT NULL,
                        note TEXT DEFAULT '',
                        created_at TEXT NOT NULL
                    );
                    """
                )
        # Must migrate cleanly without OperationalError: no such column: external_ref
        init_db(seed_demo=False)
        with closing(sqlite3.connect(DB_PATH)) as raw_conn:
            cols_g = {r[1] for r in raw_conn.execute("PRAGMA table_info(grid_strategies)").fetchall()}
            cols_t = {r[1] for r in raw_conn.execute("PRAGMA table_info(stock_trades)").fetchall()}
            self.assertIn("ibkr_auto_sync", cols_g)
            self.assertIn("external_ref", cols_t)
            self.assertIn("source_type", cols_t)

    def test_29_email_stock_grid_retired_while_bills_preserved(self):
        # 1. Retired email-to-stock-grid endpoints return 404/405
        self.assertIn(self.client.post("/api/grids/fetch-email-trades", json={"days": 7}).status_code, (404, 405))
        self.assertIn(self.client.post("/api/grids/import-email-trades", json={"trades": []}).status_code, (404, 405))

        # 2. General email bill parsing STILL works cleanly for credit cards & household expenses
        r_bill = self.client.post(
            "/api/emails/parse-text",
            json={
                "subject": "招商银行信用卡消费通知",
                "sender": "cmb@cmbchina.com",
                "body": "您尾号 8812 的招商银行信用卡于 2026-11-26 消费 RMB 128.50，商户：盒马鲜生。",
            },
        )
        self.assertEqual(r_bill.status_code, 200, r_bill.text)
        self.assertGreaterEqual(len(r_bill.json()["transactions"]), 1)

        # 3. /api/emails/import does NOT import stock_trades into stock_trades table anymore
        from app.db import get_conn
        before_cnt = 0
        with get_conn() as conn:
            before_cnt = conn.execute("SELECT COUNT(*) FROM stock_trades").fetchone()[0]
        imp = self.client.post(
            "/api/emails/import",
            json={
                "transactions": [],
                "reminders": [],
                "stock_trades": [
                    {
                        "symbol": "IAUM",
                        "name": "IAUM",
                        "market": "US",
                        "currency": "USD",
                        "side": "buy",
                        "price": 34.49,
                        "quantity": 1,
                        "broker": "HSBC",
                        "traded_at": "2026-11-26 10:00",
                    }
                ],
                "auto_create_grid_strategies": True,
            },
        )
        self.assertEqual(imp.status_code, 200, imp.text)
        self.assertEqual(imp.json()["stock_sync"], {})
        with get_conn() as conn:
            after_cnt = conn.execute("SELECT COUNT(*) FROM stock_trades").fetchone()[0]
        self.assertEqual(after_cnt, before_cnt)

    def test_30_local_email_cache_and_incremental_sync(self) -> None:
        """Verify emails are cached locally in SQLite, synced incrementally by IMAP UID, and reused across modules without IMAP."""
        from unittest.mock import patch
        from app.services import email_service
        from app.db import get_conn

        mb = self.client.post(
            "/api/email-accounts",
            json={"name": "本地缓存测试邮箱", "imap_host": "imap.qq.com", "imap_port": 993, "username": "cache_test@qq.com", "password": "pwd"},
        )
        self.assertEqual(mb.status_code, 200, mb.text)
        mb_id = mb.json()["id"]

        with get_conn() as conn:
            conn.execute("DELETE FROM email_attachments")
            conn.execute("DELETE FROM email_messages")

        all_server_mails = [
            {
                "uid": "<cache-tx-001@za.group>",
                "imap_uid": "501",
                "folder": "INBOX",
                "subject": "众安银行消费通知",
                "sender": "ZA Bank <no-reply@za.group>",
                "received_at": "2026-11-26 10:00",
                "body": "你于 2026-11-26 10:00:00 使用 ZA Card (0720) 完成一笔以下消费\n消费金额:\nHKD 50.00\n消费商户: CAFE TEST",
                "alt_body": "",
                "attachments": [],
            },
            {
                "uid": "<cache-hsbc-002@hsbc.com.hk>",
                "imap_uid": "502",
                "folder": "INBOX",
                "subject": "全部執行: 買入IAUM",
                "sender": "HSBC <hsbc@hsbc.com.hk>",
                "received_at": "2026-11-26 11:00",
                "body": "• 指示類別: 買入\n• 股票名稱/ 股票編號: ISHARES GOLD TRUST MICRO (IAUM)\n• 已成交數量(股/單位): 2\n• 成交價: USD34.50",
                "alt_body": "",
                "attachments": [],
            },
        ]

        seen_skip_sets = []

        def _fake_incremental(settings, days=30, limit=100, unread_only=False, keyword="", stock_only=False, skip_imap_uids=None):
            sk = set(skip_imap_uids or set())
            seen_skip_sets.append(sk)
            return [m for m in all_server_mails if (m["folder"], m["imap_uid"]) not in sk]

        with patch.object(email_service, "_fetch_raw_emails_sync", side_effect=_fake_incremental):
            # 1. Initial sync fetches both emails into SQLite cache
            s1 = self.client.post("/api/emails/sync", json={"days": 30, "account_id": mb_id})
            self.assertEqual(s1.status_code, 200, s1.text)
            self.assertEqual(s1.json()["fetched_new"], 2)
            self.assertEqual(s1.json()["total_cached"], 2)

            # 2. A new HSBC sell mail arrives; incremental sync skips 501 & 502 and downloads only 503!
            all_server_mails.append(
                {
                    "uid": "<cache-hsbc-003@hsbc.com.hk>",
                    "imap_uid": "503",
                    "folder": "INBOX",
                    "subject": "全部執行: 賣出03152",
                    "sender": "HSBC <hsbc@hsbc.com.hk>",
                    "received_at": "2026-11-26 12:00",
                    "body": "• 指示類別: 賣出\n• 股票名稱/ 股票編號: CSOP HKD MMF (03152)\n• 已成交數量(股/單位): 5\n• 成交價: HKD1086.00",
                    "alt_body": "",
                    "attachments": [],
                }
            )
            s2 = self.client.post("/api/emails/sync", json={"days": 30, "account_id": mb_id})
            self.assertEqual(s2.status_code, 200, s2.text)
            self.assertEqual(s2.json()["fetched_new"], 1)
            self.assertEqual(s2.json()["total_cached"], 3)
            self.assertIn(("INBOX", "501"), seen_skip_sets[1])
            self.assertIn(("INBOX", "502"), seen_skip_sets[1])

            # 2.1 Verify 2-year (730d) backfill sync accepts days=730 & limit=2000 + progress status endpoint
            s3 = self.client.post("/api/emails/sync", json={"days": 730, "limit": 2000, "account_id": mb_id})
            self.assertEqual(s3.status_code, 200, s3.text)
            self.assertEqual(s3.json()["fetched_new"], 0)
            self.assertEqual(s3.json()["total_cached"], 3)

            st_res = self.client.get("/api/emails/sync-status")
            self.assertEqual(st_res.status_code, 200, st_res.text)
            self.assertFalse(st_res.json()["running"])
            self.assertEqual(st_res.json()["phase"], "done")
            self.assertEqual(st_res.json()["total_cached"], 3)

        # 3. Verify cache-stats reflects 3 cached emails (2 with stock_hint)
        cs = self.client.get("/api/emails/cache-stats")
        self.assertEqual(cs.status_code, 200)
        self.assertEqual(cs.json()["total_cached"], 3)
        self.assertEqual(cs.json()["stock_hint_count"], 2)

        # 4. EmailBills parses strictly from local cache with ZERO IMAP calls!
        with patch.object(email_service, "_fetch_raw_emails_sync", side_effect=AssertionError("Should not hit IMAP on source=cache")):
            r_bills = self.client.post(
                "/api/emails/fetch-parse",
                json={"days": 30, "limit": 50, "account_id": mb_id, "source": "cache", "include_body_ai": True},
            )
            self.assertEqual(r_bills.status_code, 200, r_bills.text)
            self.assertTrue(r_bills.json()["from_cache"])
            self.assertEqual(len(r_bills.json()["emails"]), 3)
            self.assertGreaterEqual(len(r_bills.json()["transactions"]), 1)

        self.assertEqual(self.client.delete(f"/api/email-accounts/{mb_id}").status_code, 200)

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
                "bark_push_on_create": "1",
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
            rem = self.client.post(
                "/api/reminders",
                json={"title": "MeoW 独立测试", "description": "仅附加地址推送", "priority": "high", "category": "life"},
            )
            self.assertEqual(rem.status_code, 200, rem.text)
            self.assertEqual(mock_post.call_count, 1)
            self.assertEqual(mock_post.call_args.args[0], "https://api.chuckfang.com/f6281445/")
            self.assertIn("MeoW 独立测试", mock_post.call_args.kwargs["json"]["title"])
            self.client.delete(f"/api/reminders/{rem.json()['id']}")

        update_settings({"bark_enabled": "0", "bark_device_key": ""})

    def test_32_ib_gateway_auto_grid_orders_and_safety_guards(self) -> None:
        """Verify Paper-only safety guard, HK/US tick rounding, idempotent BUY/SELL grid orders, fill->advance, and cancel."""
        from types import SimpleNamespace
        from datetime import datetime
        from unittest.mock import AsyncMock, patch
        from app.db import get_conn, update_settings
        from app.services import ibgw_service

        # 1. HKEX & US tick / lot rounding sanity checks
        self.assertAlmostEqual(ibgw_service.round_price_to_tick(34.487, "HK", "buy"), 34.45, places=4)
        self.assertAlmostEqual(ibgw_service.round_price_to_tick(34.487, "HK", "sell"), 34.50, places=4)
        self.assertAlmostEqual(ibgw_service.round_price_to_tick(1085.3, "HK", "buy"), 1085.0, places=4)
        self.assertAlmostEqual(ibgw_service.round_price_to_tick(34.484, "US", "buy"), 34.48, places=4)
        self.assertAlmostEqual(ibgw_service.round_price_to_tick(34.484, "US", "sell"), 34.49, places=4)
        self.assertEqual(ibgw_service.normalize_lot_qty(250, "HK", custom_lot=100), 200.0)
        self.assertEqual(ibgw_service.normalize_ib_symbol("03152", "HK"), "3152")

        with get_conn() as conn:
            conn.execute("DELETE FROM ibgw_orders")
            conn.execute("DELETE FROM ibkr_trades")

        # 2. Paper-only guard MUST block Live port (4001) on dry_run test order & live place
        update_settings(
            {
                "ibgw_enabled": "1",
                "ibgw_port": "4001",
                "ibgw_trading_mode": "live",
                "ibgw_paper_only_guard": "1",
                "bark_enabled": "0",
                "extra_push_enabled": "0",
            }
        )
        blocked_res = self.client.post(
            "/api/ibgw/test-order",
            json={"symbol": "IAUM", "market": "US", "side": "buy", "quantity": 1, "lmt_price": 34.0, "dry_run": True},
        )
        self.assertEqual(blocked_res.status_code, 400)
        self.assertIn("仅模拟盘", blocked_res.json()["detail"])

        # Stateful fake IB client tracking live open orders, placements, cancellations, and fills
        class _StatefulMockIB:
            def __init__(self):
                self._connected = True
                self._next_oid = 9001
                self.open_trades = []
                self.executions = []
                self.placed_log = []
                self.cancelled_log = []

            def isConnected(self):
                return self._connected

            async def connectAsync(self, *a, **kw):
                self._connected = True

            def disconnect(self):
                self._connected = False

            def managedAccounts(self):
                return ["DU999888"]

            async def accountSummaryAsync(self):
                return [SimpleNamespace(account="DU999888", tag="NetLiquidation", value="50000", currency="USD")]

            def portfolio(self):
                return []

            async def reqExecutionsAsync(self):
                return list(self.executions)

            async def reqAllOpenOrdersAsync(self):
                return list(self.open_trades)

            def openTrades(self):
                return list(self.open_trades)

            def placeOrder(self, contract, order):
                oid = self._next_oid
                self._next_oid += 1
                order.orderId = oid
                order.permId = oid + 10000
                tr = SimpleNamespace(
                    contract=contract,
                    order=order,
                    orderStatus=SimpleNamespace(status="Submitted", filled=0.0, remaining=float(order.totalQuantity), avgFillPrice=0.0),
                )
                self.open_trades.append(tr)
                self.placed_log.append((order.orderRef, order.action, float(order.totalQuantity), float(order.lmtPrice)))
                return tr

            def cancelOrder(self, order):
                oid = getattr(order, "orderId", 0)
                self.cancelled_log.append((getattr(order, "orderRef", ""), oid))
                self.open_trades = [t for t in self.open_trades if getattr(t.order, "orderId", -1) != oid]

        fake_ib = _StatefulMockIB()
        ibgw_service.reset_gateway_state_for_test()
        ibgw_service.set_ib_factory_for_test(lambda: fake_ib)

        try:
            # 3. Switch to Paper mode (4002) and verify dry_run + Paper test order + cancel
            update_settings({"ibgw_port": "4002", "ibgw_trading_mode": "paper", "ibgw_paper_only_guard": "1"})
            dry = self.client.post(
                "/api/ibgw/test-order",
                json={"symbol": "IAUM", "market": "US", "side": "buy", "quantity": 1, "lmt_price": 33.124, "dry_run": True},
            )
            self.assertEqual(dry.status_code, 200, dry.text)
            self.assertAlmostEqual(dry.json()["lmt_price"], 33.12, places=2)

            live_test_ord = self.client.post(
                "/api/ibgw/test-order",
                json={"symbol": "IAUM", "market": "US", "side": "buy", "quantity": 1, "lmt_price": 31.50, "dry_run": False},
            )
            self.assertEqual(live_test_ord.status_code, 200, live_test_ord.text)
            test_ord_id = live_test_ord.json()["order"]["id"]
            c_res = self.client.post(f"/api/ibgw/orders/{test_ord_id}/cancel")
            self.assertEqual(c_res.status_code, 200, c_res.text)
            self.assertEqual(c_res.json()["order"]["status"], "Cancelled")

            # 4. Create auto-trade IAUM US Grid (30 ~ 38, step 2, 2 shares/grid, current 34, max_holding 4)
            cr = self.client.post(
                "/api/grids",
                json={
                    "name": "IAUM自动网格",
                    "symbol": "IAUM",
                    "market": "US",
                    "grid_type": "arithmetic",
                    "lower_price": 30.0,
                    "upper_price": 38.0,
                    "step_value": 2.0,
                    "shares_per_grid": 2.0,
                    "current_price": 34.0,
                    "auto_trade_enabled": True,
                    "max_holding_qty": 4.0,
                    "stop_buy_below_lower": True,
                    "fee_rate": 0.0,
                    "min_fee": 0.0,
                },
            )
            self.assertEqual(cr.status_code, 200, cr.text)
            sid = cr.json()["strategy"]["id"]

            # Seed initial buy at level 2 (price=34) -> next_buy=32 (level 1), next_sell=36 (level 3)
            self.client.post(
                f"/api/grids/{sid}/trades",
                json={"side": "buy", "price": 34.0, "quantity": 2.0, "grid_level": 2, "traded_at": "2026-11-26 10:00"},
            )

            # First reconcile places BUY @ 32 & SELL @ 36
            rec1 = self.client.post(f"/api/grids/{sid}/auto-sync-orders", json={"cancel_only": False})
            self.assertEqual(rec1.status_code, 200, rec1.text)
            r1 = rec1.json()
            self.assertEqual(r1["placed"], 2)
            self.assertEqual(r1["cancelled"], 0)
            refs_and_prices = {(o[0], o[1], o[3]) for o in fake_ib.placed_log}
            self.assertIn((f"LH_GRID_{sid}_BUY_1", "BUY", 32.0), refs_and_prices)
            self.assertIn((f"LH_GRID_{sid}_SELL_3", "SELL", 36.0), refs_and_prices)

            # Second reconcile MUST be 100% idempotent (0 placed, 0 cancelled, 2 kept)
            rec2 = self.client.post(f"/api/grids/{sid}/auto-sync-orders", json={"cancel_only": False})
            self.assertEqual(rec2.status_code, 200)
            self.assertEqual(rec2.json()["placed"], 0)
            self.assertEqual(rec2.json()["cancelled"], 0)
            self.assertEqual(rec2.json()["kept"], 2)

            # 5. Simulate BUY @ 32 filling via IB Gateway + verify MeoW notification fires!
            buy_tr = next(t for t in fake_ib.open_trades if t.order.action == "BUY")
            fake_ib.open_trades = [t for t in fake_ib.open_trades if t is not buy_tr]
            fake_ib.executions.append(
                SimpleNamespace(
                    contract=SimpleNamespace(conId=9911, symbol="IAUM", secType="STK", currency="USD", localSymbol="IAUM"),
                    execution=SimpleNamespace(execId="GW_FILL_BUY32", acctNumber="DU999888", orderId=buy_tr.order.orderId, side="BOT", shares=2.0, price=32.0, time=datetime(2026, 11, 26, 11, 0, 0)),
                    commissionReport=SimpleNamespace(commission=0.0, realizedPNL=0.0),
                )
            )
            update_settings({"bark_enabled": "1", "bark_device_key": "", "extra_push_enabled": "1", "extra_push_urls": "https://api.chuckfang.com/f6281445/", "ibgw_notify_fills": "1"})

            class _OkResp:
                def raise_for_status(self):
                    return None

                def json(self):
                    return {"status": 200}

            with patch("app.services.bark_service.httpx.AsyncClient.post", new=AsyncMock(return_value=_OkResp())) as mock_push:
                sync_after_fill = self.client.post("/api/ibgw/sync", json={"sync_grids": True, "reconcile_orders": True})
                self.assertEqual(sync_after_fill.status_code, 200, sync_after_fill.text)
                sj = sync_after_fill.json()
                self.assertEqual(sj["grid_trades_imported"], 1)
                self.assertGreaterEqual(mock_push.call_count, 1)
                self.assertIn("IBKR 成交回执", mock_push.call_args.kwargs["json"]["title"])

            # Now holding_qty == 4 == max_holding_qty, lowest lot is level 1 (price=32) -> SELL shifts to 34 (level 2), BUY paused due to max_holding_qty!
            open_refs = {(t.order.orderRef, t.order.action, float(t.order.lmtPrice)) for t in fake_ib.open_trades}
            self.assertEqual(open_refs, {(f"LH_GRID_{sid}_SELL_2", "SELL", 34.0)})

            # 6. Cancel all active grid orders via cancel_only=True
            rec_cancel = self.client.post(f"/api/grids/{sid}/auto-sync-orders", json={"cancel_only": True})
            self.assertEqual(rec_cancel.status_code, 200)
            self.assertEqual(rec_cancel.json()["cancelled"], 1)
            self.assertEqual(len(fake_ib.open_trades), 0)

            self.client.delete(f"/api/grids/{sid}")
        finally:
            ibgw_service.set_ib_factory_for_test(None)
            ibgw_service.reset_gateway_state_for_test()
            update_settings({"ibgw_enabled": "0", "ibgw_port": "4002", "ibgw_trading_mode": "paper", "bark_enabled": "0"})

    def test_33_zs500400_fleet_audit_and_weekly_push(self) -> None:
        """Verify zs500400 21-engine forward audit, lot/disabled compliance, bleed alerts, and Bark/MeoW push."""
        from datetime import datetime, timedelta
        from unittest.mock import AsyncMock, patch
        from app.db import get_conn, now_iso, update_settings

        ts = now_iso()
        now_dt = datetime.now()
        with get_conn() as conn:
            conn.execute("DELETE FROM ctrader_deals")
            conn.execute("DELETE FROM fleet_audit_logs")

            rows = []
            seq = 1

            def _add_pos(label: str, lots: float, net_list: list[float]):
                nonlocal seq
                for pnl in net_list:
                    seq += 1
                    exec_t = (now_dt - timedelta(days=2, hours=seq)).strftime("%Y-%m-%d %H:%M:%S")
                    ms = int((now_dt - timedelta(days=2, hours=seq)).timestamp() * 1000)
                    pid = f"P{seq}"
                    # Opening + closing deal matching group_deals_into_trades (opening deal has entry_price=0)
                    rows.append((f"D{seq}_O", f"O{seq}", pid, "ACT1", 1, "XAUUSD", "BUY", lots, 2650.0, 0.0, 0.0, 0.0, 0.0, "FILLED", label, "", exec_t, ms, 0, 0.0, 0.0, 0.0, 10000.0, "", "{}", ts))
                    rows.append((f"D{seq}_C", f"OC{seq}", pid, "ACT1", 1, "XAUUSD", "SELL", lots, 2655.0, -0.06, 0.0, round(pnl + 0.06, 2), round(pnl, 2), "FILLED", label, "", exec_t, ms + 60000, 1, 2650.0, 0.0, 0.0, 10000.0 + pnl, "", "{}", ts))

            # 1) Healthy 1003 (0.03L, 8 trades, 6W/2L -> PF ~ 3.0)
            _add_pos("zs100301", 0.03, [12.0, 10.0, -4.0, 11.0, 9.0, -4.0, 8.0, 10.0])
            # 2) Healthy low-WR trend-runner 1501 (0.02L, 8 trades, 3W/5L -> WR=37.5% vs 30.2% baseline, high payoff PF=3.0 -> must NOT false alarm!)
            _add_pos("zs150101", 0.02, [-8.0, -8.0, 40.0, -8.0, -8.0, 42.0, -8.0, 38.0])
            # 3) Bleeding 1201 (0.01L, 8 trades, 2W/6L -> PF < 0.85, Net < 0 -> MUST trigger critical bleed alert!)
            _add_pos("zs120101", 0.01, [5.0, -10.0, 4.0, -12.0, -11.0, -10.0, -9.0, -8.0])
            # 4) Disabled 2105 accidental trade -> MUST trigger critical compliance alert!
            _add_pos("zs210501", 0.01, [-5.0])
            # 5) Quota mismatch on 1401 (0.05L instead of 0.02L) -> MUST flag lot mismatch!
            _add_pos("zs140101", 0.05, [20.0, 18.0])

            conn.executemany(
                """INSERT INTO ctrader_deals
                (deal_id, order_id, position_id, account_id, symbol_id, symbol_name, side, volume, price,
                 commission, swap, gross_profit, net_profit, status, label, comment, executed_at, execution_ms,
                 is_closing, entry_price, stop_loss, take_profit, account_balance, pushed_at, raw_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )

        update_settings(
            {
                "fleet_audit_enabled": "1",
                "fleet_audit_window_days": "90",
                "fleet_audit_min_trades": "8",
                "fleet_audit_pf_warn": "1.10",
                "fleet_audit_pf_critical": "0.85",
                "bark_enabled": "1",
                "bark_device_key": "",
                "extra_push_enabled": "1",
                "extra_push_urls": "https://api.chuckfang.com/f6281445/",
            }
        )

        # Inspect GET /api/ctrader/fleet-audit
        r_get = self.client.get("/api/ctrader/fleet-audit?window_days=90")
        self.assertEqual(r_get.status_code, 200, r_get.text)
        rep = r_get.json()
        self.assertEqual(len(rep["engines"]), 22)  # 21 active + 2105 disabled control
        by_code = {e["code"]: e for e in rep["engines"]}
        self.assertEqual(by_code["1003"]["status"], "ok")
        self.assertEqual(by_code["1501"]["status"], "ok")
        self.assertEqual(by_code["1201"]["status"], "critical")
        self.assertEqual(by_code["2105"]["status"], "critical")
        self.assertEqual(rep["compliance"]["disabled_2105_trades"], 1)
        self.assertEqual(len(rep["compliance"]["lot_mismatches"]), 1)
        self.assertEqual(rep["compliance"]["lot_mismatches"][0]["code"], "1401")

        class _OkResp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"status": 200}

        with patch("app.services.bark_service.httpx.AsyncClient.post", new=AsyncMock(return_value=_OkResp())) as mock_push:
            r_run = self.client.post("/api/ctrader/fleet-audit/run", json={"window_days": 90, "push_notify": True, "sync_first": False})
            self.assertEqual(r_run.status_code, 200, r_run.text)
            rj = r_run.json()
            self.assertTrue(rj["pushed"])
            self.assertEqual(mock_push.call_count, 1)
            payload_sent = mock_push.call_args.kwargs["json"]
            self.assertIn("异常", payload_sent["title"])
            self.assertIn("1201", payload_sent["msg"])
            self.assertIn("2105", payload_sent["msg"])
            self.assertGreaterEqual(len(rj["report"]["logs"]), 1)

        with get_conn() as conn:
            conn.execute("DELETE FROM ctrader_deals")
            conn.execute("DELETE FROM fleet_audit_logs")
        update_settings({"bark_enabled": "0"})

    def test_34_harmony_app_api_and_huawei_push(self):
        import base64
        import json
        from datetime import datetime, timedelta
        from unittest.mock import AsyncMock, patch

        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa

        from app.db import get_conn, update_settings
        from app.services.app_notify_service import classify_stocks_state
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

        self.assertEqual(
            classify_stocks_state(
                {"summary": {"configured": False}, "positions": [], "sync_status": {}, "gateway_status": {}}
            ),
            "unconfigured",
        )
        sync_fail = {
            "summary": {"configured": True, "latest_report_date": "2026-01-01"},
            "positions": [{"symbol": "AAPL"}],
            "accounts": ["U1"],
            "sync_status": {"phase": "error", "last_error": "flex timeout"},
            "gateway_status": {"phase": "idle", "last_error": None},
        }
        self.assertEqual(classify_stocks_state(sync_fail), "sync_error")
        self.assertEqual(sync_fail["positions"][0]["symbol"], "AAPL")
        self.assertEqual(
            classify_stocks_state(
                {
                    "summary": {"configured": True},
                    "positions": [],
                    "accounts": [],
                    "trades": [],
                    "daily_equity": [],
                    "sync_status": {"phase": "idle", "last_error": None},
                    "gateway_status": {"phase": "idle", "last_error": None},
                }
            ),
            "empty",
        )
        self.assertEqual(
            classify_stocks_state(
                {
                    "summary": {"configured": True, "latest_report_date": "2026-01-01"},
                    "positions": [{"symbol": "AAPL"}],
                    "sync_status": {"phase": "completed", "last_error": None},
                }
            ),
            "ok",
        )

        anon = TestClient(app)
        self.assertEqual(anon.get("/api/app/gold").status_code, 401)
        self.assertEqual(anon.get("/api/app/inbox").status_code, 401)
        denied = anon.get("/api/app/stocks", headers={"Authorization": "Bearer not-the-real-token"})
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

        self.assertEqual(anon.get("/api/dashboard", headers=auth).status_code, 401)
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

        unconfigured = {
            "summary": {"configured": False, "latest_report_date": "", "total_nav": 0},
            "positions": [],
            "accounts": [],
            "trades": [],
            "daily_equity": [],
            "sync_status": {"phase": "idle", "last_error": None},
            "gateway_status": {"phase": "idle", "last_error": None, "enabled": False},
        }
        with patch("app.main.get_ibgw_overview", return_value=unconfigured):
            stocks = anon.get("/api/app/stocks", headers=auth)
            self.assertEqual(stocks.status_code, 200, stocks.text)
            self.assertEqual(stocks.json()["state"], "unconfigured")
            self.assertFalse(stocks.json()["configured"])
            self.assertEqual(stocks.json()["positions"], [])
            self.assertIn("summary", stocks.json())

        failed = dict(unconfigured)
        failed["summary"] = {"configured": True, "latest_report_date": "", "total_nav": 0}
        failed["sync_status"] = {"phase": "error", "last_error": "flex down"}
        with patch("app.main.get_ibgw_overview", return_value=failed):
            stocks_err = anon.get("/api/app/stocks", headers=auth)
            self.assertEqual(stocks_err.json()["state"], "sync_error")
            self.assertEqual(stocks_err.json()["sync_status"]["last_error"], "flex down")
            self.assertEqual(stocks_err.json()["positions"], [])

        with patch("app.main.get_ibgw_overview", side_effect=RuntimeError("overview down")):
            with self.assertRaises(RuntimeError):
                anon.get("/api/app/stocks", headers=auth)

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

        due_soon = (datetime.now().astimezone() + timedelta(minutes=8)).strftime("%Y-%m-%dT%H:%M")
        with patch("app.services.huawei_push_service.AsyncClient", HuaweiClient), patch(
            "app.services.bark_service.httpx.AsyncClient.post", new=AsyncMock(return_value=FakeResp())
        ) as bark_post:
            created = self.client.post(
                "/api/reminders",
                json={
                    "title": "鸿蒙收件箱提醒",
                    "description": "同时走 Bark 与华为",
                    "due_at": due_soon,
                    "priority": "high",
                    "category": "life",
                },
            )
            self.assertEqual(created.status_code, 200, created.text)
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
            self.assertEqual(inbox[0]["reminder_id"], created.json()["id"])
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
        from app.services import fleet_audit_service

        # 1. Default setting has realtime per-deal push disabled and daily summary enabled
        self.assertEqual(DEFAULT_SETTINGS["ctrader_bark_push_enabled"], "0")
        self.assertEqual(DEFAULT_SETTINGS["ctrader_daily_summary_enabled"], "1")

        # 2. DST adaptation: Summer EDT (2026-07-15 morning BJT) vs Winter EST (2026-12-02 morning BJT)
        win_summer = fleet_audit_service.get_trading_session_window(session_date="2026-07-15")
        self.assertTrue(win_summer["is_dst"])
        self.assertEqual(win_summer["open_bjt"], "2026-07-14 06:00")
        self.assertEqual(win_summer["close_bjt"], "2026-07-15 05:00")
        self.assertEqual(win_summer["trigger_bjt"], "2026-07-15 05:15")

        win_winter = fleet_audit_service.get_trading_session_window(session_date="2026-12-02")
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
        self.assertEqual(rep["models"][1]["engine_code"], "1501")
        self.assertAlmostEqual(rep["models"][1]["net"], -10.0, places=2)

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
            self.assertNotIn("1401", msg_json["msg"])

        with get_conn() as conn:
            conn.execute("DELETE FROM ctrader_deals")
        update_settings({"bark_enabled": "0"})


if __name__ == "__main__":
    unittest.main()
