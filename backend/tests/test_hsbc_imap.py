import os
import tempfile
import unittest
from email.message import EmailMessage
from unittest.mock import AsyncMock, patch

if not os.environ.get("LIFEHUB_DB_PATH"):
    tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp_db.close()
    os.environ["LIFEHUB_DB_PATH"] = tmp_db.name

from app.db import get_conn, init_db  # noqa: E402
from app.services.hsbc_gmail_imap import (  # noqa: E402
    clear_imap_credentials,
    fetch_hsbc_imap_messages,
    get_imap_credentials,
    get_imap_status,
    html_to_text,
    normalize_app_password,
    parse_rfc822_message,
    save_imap_credentials,
    test_imap_connection,
)
from app.services.hsbc_parser import parse_hsbc_execution_email  # noqa: E402
from app.services.hsbc_sync_service import get_mail_connection, list_trades, sync_hsbc_emails  # noqa: E402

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

HSBC_CANCELLED = """
全部取消: 沽出IAUM: ISHARES GOLD TRUST MICRO的股/單位(交易編號: S615544)
• 交易編號: S615544
• 交易狀況: 全部取消
• 指示類別: 沽出
• 股票名稱/ 股票編號: ISHARES GOLD TRUST MICRO (IAUM)
"""


def _rfc822(
    *,
    subject: str,
    body: str,
    message_id: str,
    html_body: str = "",
    sender: str = "HSBC <HSBC@notification.hsbc.com.hk>",
    date: str = "Mon, 21 Dec 2026 14:30:23 +0000",
) -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["Subject"] = subject
    msg["Date"] = date
    msg["Message-ID"] = message_id
    if html_body:
        msg.set_content(body or " ")
        msg.add_alternative(html_body, subtype="html")
    else:
        msg.set_content(body)
    return msg.as_bytes()


class FakeIMAP:
    def __init__(self, messages_by_folder):
        self.messages_by_folder = messages_by_folder
        self.selected = ""
        self.logged_in = None
        self.logged_out = False

    def login(self, username, password):
        if " " in password:
            raise AssertionError("App Password must be stored/used without spaces")
        self.logged_in = (username, password)
        return "OK", [b"Logged in"]

    def list(self):
        return "OK", [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"',
        ]

    def select(self, mailbox, readonly=True):
        name = mailbox.strip('"')
        if name not in self.messages_by_folder and name != "INBOX":
            return "NO", [b"missing"]
        self.selected = name
        count = len(self.messages_by_folder.get(name) or {})
        return "OK", [str(count).encode("ascii")]

    def uid(self, command, *args):
        folder_msgs = self.messages_by_folder.get(self.selected) or {}
        if command == "SEARCH":
            uids = b" ".join(sorted(folder_msgs.keys()))
            return "OK", [uids]
        if command == "FETCH":
            uid = args[0]
            raw = folder_msgs.get(uid)
            if not raw:
                return "NO", [None]
            return "OK", [(b"1 (RFC822 {%d}" % len(raw), raw)]
        return "NO", [None]

    def logout(self):
        self.logged_out = True
        return "OK", [b"bye"]


class TestHsbcImap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db(seed_demo=False)

    def setUp(self):
        clear_imap_credentials()
        with get_conn() as conn:
            conn.execute("DELETE FROM hsbc_trades")

    def test_imap_auth_error_is_decoded_from_bytes(self):
        import imaplib

        def factory(email_addr, password):
            raise imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials (Failure)")

        save_imap_credentials("trader@gmail.com", "abcd efgh ijkl mnop")
        result = test_imap_connection(imap_factory=factory)
        self.assertFalse(result["ok"])
        self.assertIn("AUTHENTICATIONFAILED", result["message"])
        self.assertNotIn("b'", result["message"])
        self.assertIn("应用专用密码", result["message"])

    def test_normalize_app_password_strips_spaces(self):
        self.assertEqual(normalize_app_password("abcd efgh ijkl mnop"), "abcdefghijklmnop")
        self.assertEqual(normalize_app_password("  abcd\tefgh ijkl mnop  "), "abcdefghijklmnop")

    def test_save_masks_password_and_strips_spaces(self):
        status = save_imap_credentials("User.Name@Gmail.com", "abcd efgh ijkl mnop")
        self.assertTrue(status["configured"])
        self.assertEqual(status["email"], "user.name@gmail.com")
        self.assertTrue(status["password_set"])
        self.assertEqual(status["password_masked"], "••••••••••••mnop")
        dumped = str(status)
        self.assertNotIn("abcdefghijklmnop", dumped)
        self.assertNotIn("abcd efgh ijkl mnop", dumped)
        self.assertNotIn("app_password", status)

        creds = get_imap_credentials()
        self.assertEqual(creds["app_password"], "abcdefghijklmnop")

        kept = save_imap_credentials("user.name@gmail.com", "")
        self.assertTrue(kept["password_set"])
        self.assertEqual(get_imap_credentials()["app_password"], "abcdefghijklmnop")

        cleared = clear_imap_credentials()
        self.assertFalse(cleared["configured"])
        self.assertIsNone(get_imap_credentials())
        self.assertEqual(get_imap_status()["email"], "")

    def test_html_and_mime_headers_decode(self):
        html_body = """
        <html><body>
        <p>全部執行: 沽出GOOG: ALPHABET INC-CL C的股/單位(交易編號: S779316)</p>
        <div>• 交易編號: S779316</div>
        <div>• 交易狀況: 全部執行</div>
        <div>• 指示類別: 沽出</div>
        <div>• 股票名稱/ 股票編號: ALPHABET INC-CL C (GOOG)</div>
        <div>• 已成交數量(股/單位): 1</div>
        <div>• 成交價: USD290.00</div>
        </body></html>
        """
        raw = _rfc822(
            subject="=?UTF-8?B?5YWo6YOo5Z+36KGMOiDms5Xlh7pHT09HOiBBTFBIQUJFVC?= =?UTF-8?B?SU5DLUNMIEM=?=",
            body="stub",
            html_body=html_body,
            message_id="<s779316@hsbc>",
        )
        parsed = parse_rfc822_message(raw)
        self.assertIn("全部執行", parsed["subject"] + parsed["body"])
        self.assertIn("notification.hsbc.com.hk", parsed["sender"].lower())
        self.assertIn("S779316", parsed["body"])
        self.assertIn("全部執行", html_to_text(html_body))
        fill = parse_hsbc_execution_email(
            subject=parsed["subject"] or "全部執行: 沽出GOOG: ALPHABET INC-CL C的股/單位(交易編號: S779316)",
            body=parsed["body"],
            sender=parsed["sender"],
            received_at=parsed["received_at"],
            message_id=parsed["message_id"],
        )
        self.assertIsNotNone(fill)
        self.assertEqual(fill["order_id"], "S779316")
        self.assertEqual(fill["symbol"], "GOOG")

    def test_mocked_imap_fetch_parse_dedup_and_ignore_cancel(self):
        executed = _rfc822(
            subject="全部執行: 沽出GOOG: ALPHABET INC-CL C的股/單位(交易編號: S779316)",
            body=HSBC_SELL_GOOG,
            message_id="<s779316@hsbc>",
        )
        cancelled = _rfc822(
            subject="全部取消: 沽出IAUM: ISHARES GOLD TRUST MICRO的股/單位(交易編號: S615544)",
            body=HSBC_CANCELLED,
            message_id="<s615544@hsbc>",
        )
        fake = FakeIMAP(
            {
                "[Gmail]/All Mail": {b"11": executed, b"12": cancelled},
                "INBOX": {b"21": executed},
            }
        )

        def factory(email_addr, password):
            client = fake
            client.login(email_addr, password)
            return client

        save_imap_credentials("trader@gmail.com", "abcd efgh ijkl mnop")
        messages = fetch_hsbc_imap_messages(imap_factory=factory)
        self.assertEqual(fake.logged_in, ("trader@gmail.com", "abcdefghijklmnop"))
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["message_id"], "<s779316@hsbc>")
        fill = parse_hsbc_execution_email(
            subject=messages[0]["subject"],
            body=messages[0]["body"],
            sender=messages[0]["sender"],
            received_at=messages[0]["received_at"],
            message_id=messages[0]["message_id"],
        )
        self.assertEqual(fill["order_id"], "S779316")
        self.assertAlmostEqual(fill["price"], 290.00)

        test_res = test_imap_connection(imap_factory=factory)
        self.assertTrue(test_res["ok"], test_res)
        self.assertIn("[Gmail]/All Mail", test_res["folders"])
        self.assertIn("INBOX", test_res["folders"])

    def test_imap_sync_inserts_trade_without_oauth_env(self):
        executed = _rfc822(
            subject="全部執行: 沽出GOOG: ALPHABET INC-CL C的股/單位(交易編號: S779316)",
            body=HSBC_SELL_GOOG,
            message_id="<s779316@hsbc>",
        )
        fake = FakeIMAP({"[Gmail]/All Mail": {b"11": executed}, "INBOX": {b"21": executed}})

        def factory(email_addr, password):
            fake.login(email_addr, password)
            return fake

        save_imap_credentials("trader@gmail.com", "abcd efgh ijkl mnop")
        parsed = fetch_hsbc_imap_messages(imap_factory=factory)

        async def _run():
            with patch.dict(os.environ, {"GOOGLE_CLIENT_ID": "", "GOOGLE_CLIENT_SECRET": "", "GOOGLE_REDIRECT_URI": ""}):
                with patch(
                    "app.services.hsbc_sync_service.fetch_hsbc_imap_messages_async",
                    new=AsyncMock(return_value=parsed),
                ):
                    with patch("app.services.hsbc_sync_service.fetch_quotes", new=AsyncMock(return_value={})):
                        return await sync_hsbc_emails(trigger="manual")

        import asyncio

        dashboard = asyncio.run(_run())
        self.assertEqual(dashboard["sync"]["inserted"], 1)
        self.assertIn("IMAP", dashboard["sync"]["message"])
        trades = list_trades()
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["order_id"], "S779316")
        status = get_mail_connection()
        self.assertTrue(status["connected"])
        self.assertEqual(status["mode"], "imap")
        self.assertEqual(status["email"], "trader@gmail.com")
        self.assertNotIn("abcdefghijklmnop", str(status))

        dashboard2 = asyncio.run(_run())
        self.assertEqual(dashboard2["sync"]["inserted"], 0)
        self.assertEqual(len(list_trades()), 1)


if __name__ == "__main__":
    unittest.main()
