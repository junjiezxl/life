"""Gmail IMAP + App Password access for HSBC trade-email sync."""
from __future__ import annotations

import asyncio
import email
import html
import imaplib
import re
import ssl
from email.header import decode_header
from email.message import Message
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..db import get_all_settings, get_conn, now_iso
from .hsbc_parser import EXECUTED_MARKERS, HSBC_SENDER
from .proxy_service import create_proxied_socket, resolve_proxy_url

IMAP_HOST = "imap.gmail.com"
IMAP_PORT = 993
IMAP_TIMEOUT = 20.0
ALL_MAIL_FALLBACKS = ("[Gmail]/All Mail", "[Google Mail]/All Mail")
HSBC_FROM_QUERY = f'FROM "{HSBC_SENDER}"'
HSBC_GM_RAW_QUERY = f"from:{HSBC_SENDER}"

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_APP_PASSWORD_RE = re.compile(r"^[A-Za-z0-9]{16}$")

ImapFactory = Callable[[str, str], imaplib.IMAP4]


def normalize_gmail_address(raw: str) -> str:
    return (raw or "").strip().lower()


def normalize_app_password(raw: str) -> str:
    return re.sub(r"\s+", "", raw or "")


def mask_app_password(raw: str) -> str:
    pwd = normalize_app_password(raw)
    if not pwd:
        return ""
    if len(pwd) <= 4:
        return "•" * len(pwd)
    return ("•" * (len(pwd) - 4)) + pwd[-4:]


def validate_imap_credentials(email_addr: str, app_password: str, *, require_password: bool = True) -> Tuple[str, str]:
    email_n = normalize_gmail_address(email_addr)
    pwd_n = normalize_app_password(app_password)
    if not email_n or not _EMAIL_RE.match(email_n):
        raise ValueError("请填写有效的 Gmail 邮箱地址")
    if require_password or pwd_n:
        if not pwd_n:
            raise ValueError("请填写 16 位 Gmail 应用专用密码")
        if not _APP_PASSWORD_RE.match(pwd_n):
            raise ValueError("应用专用密码应为 16 位字母或数字（空格会自动忽略）")
    return email_n, pwd_n


def _ensure_imap_table(conn: Any) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS hsbc_gmail_imap (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            email TEXT NOT NULL DEFAULT '',
            app_password TEXT NOT NULL DEFAULT '',
            connected_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT '',
            last_tested_at TEXT NOT NULL DEFAULT '',
            last_test_ok INTEGER NOT NULL DEFAULT 0,
            last_test_message TEXT NOT NULL DEFAULT ''
        )
        """
    )


def _row_to_status(row: Any) -> Dict[str, Any]:
    if not row:
        return {
            "configured": False,
            "connected": False,
            "email": "",
            "password_set": False,
            "password_masked": "",
            "connected_at": "",
            "updated_at": "",
            "last_tested_at": "",
            "last_test_ok": False,
            "last_test_message": "",
            "mode": "imap",
        }
    email_n = (row["email"] or "").strip()
    pwd = row["app_password"] or ""
    configured = bool(email_n and pwd)
    return {
        "configured": configured,
        "connected": configured,
        "email": email_n,
        "password_set": bool(pwd),
        "password_masked": mask_app_password(pwd) if pwd else "",
        "connected_at": row["connected_at"] or "",
        "updated_at": row["updated_at"] or "",
        "last_tested_at": row["last_tested_at"] or "",
        "last_test_ok": bool(row["last_test_ok"]),
        "last_test_message": row["last_test_message"] or "",
        "mode": "imap",
    }


def get_imap_status() -> Dict[str, Any]:
    with get_conn() as conn:
        _ensure_imap_table(conn)
        row = conn.execute("SELECT * FROM hsbc_gmail_imap WHERE id = 1").fetchone()
    return _row_to_status(row)


def get_imap_credentials() -> Optional[Dict[str, str]]:
    with get_conn() as conn:
        _ensure_imap_table(conn)
        row = conn.execute("SELECT email, app_password FROM hsbc_gmail_imap WHERE id = 1").fetchone()
    if not row:
        return None
    email_n = normalize_gmail_address(row["email"] or "")
    pwd = normalize_app_password(row["app_password"] or "")
    if not email_n or not pwd:
        return None
    return {"email": email_n, "app_password": pwd}


def save_imap_credentials(email_addr: str, app_password: str = "") -> Dict[str, Any]:
    existing = get_imap_credentials()
    require_password = not (existing and existing.get("app_password") and not normalize_app_password(app_password))
    email_n, pwd_n = validate_imap_credentials(email_addr, app_password, require_password=require_password)
    if not pwd_n and existing:
        pwd_n = existing["app_password"]
        if existing["email"] != email_n and not normalize_app_password(app_password):
            raise ValueError("更换 Gmail 邮箱时请同时填写应用专用密码")
    ts = now_iso()
    with get_conn() as conn:
        _ensure_imap_table(conn)
        prev = conn.execute("SELECT connected_at FROM hsbc_gmail_imap WHERE id = 1").fetchone()
        connected_at = (prev["connected_at"] if prev and prev["connected_at"] else ts)
        conn.execute(
            """
            INSERT INTO hsbc_gmail_imap
                (id, email, app_password, connected_at, updated_at, last_tested_at, last_test_ok, last_test_message)
            VALUES (1, ?, ?, ?, ?, '', 0, '')
            ON CONFLICT(id) DO UPDATE SET
                email=excluded.email,
                app_password=excluded.app_password,
                updated_at=excluded.updated_at
            """,
            (email_n, pwd_n, connected_at, ts),
        )
    return get_imap_status()


def clear_imap_credentials() -> Dict[str, Any]:
    with get_conn() as conn:
        _ensure_imap_table(conn)
        conn.execute("DELETE FROM hsbc_gmail_imap")
    return get_imap_status()


def _record_imap_test(ok: bool, message: str) -> None:
    with get_conn() as conn:
        _ensure_imap_table(conn)
        conn.execute(
            """
            UPDATE hsbc_gmail_imap
            SET last_tested_at = ?, last_test_ok = ?, last_test_message = ?, updated_at = ?
            WHERE id = 1
            """,
            (now_iso(), 1 if ok else 0, message, now_iso()),
        )


class _ProxiedIMAP4SSL(imaplib.IMAP4_SSL):
    def __init__(self, host: str, port: int, proxy_url: str, timeout: float = IMAP_TIMEOUT):
        self._proxy_url = proxy_url
        super().__init__(host, port, timeout=timeout)

    def _create_socket(self, timeout):
        sock = create_proxied_socket(self.host, self.port, self._proxy_url, timeout or IMAP_TIMEOUT)
        context = getattr(self, "ssl_context", None) or ssl.create_default_context()
        return context.wrap_socket(sock, server_hostname=self.host)


def _imap_proxy_url() -> str:
    return resolve_proxy_url("", get_all_settings())


def connect_gmail_imap(email_addr: str, app_password: str) -> imaplib.IMAP4:
    email_n, pwd_n = validate_imap_credentials(email_addr, app_password, require_password=True)
    proxy_url = _imap_proxy_url()
    if proxy_url:
        client: imaplib.IMAP4 = _ProxiedIMAP4SSL(IMAP_HOST, IMAP_PORT, proxy_url, timeout=IMAP_TIMEOUT)
    else:
        client = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=IMAP_TIMEOUT)
    try:
        client.login(email_n, pwd_n)
    except Exception:
        try:
            client.logout()
        except Exception:
            pass
        raise
    return client


def _imap_error_text(exc: Exception) -> str:
    if isinstance(exc, imaplib.IMAP4.error) and exc.args:
        arg = exc.args[0]
        if isinstance(arg, (bytes, bytearray)):
            return bytes(arg).decode("utf-8", errors="replace").strip()
        text = str(arg).strip()
        if text:
            return text
    err = str(exc).strip() or type(exc).__name__
    if (err.startswith("b'") and err.endswith("'")) or (err.startswith('b"') and err.endswith('"')):
        try:
            raw = err[2:-1].encode("utf-8").decode("unicode_escape")
            if raw:
                return raw
        except Exception:
            pass
    return err


def _imap_error_hint(exc: Exception) -> str:
    err = _imap_error_text(exc)
    low = err.lower()
    hint = ""
    if any(k in low for k in ("login", "auth", "password", "invalid credentials", "application-specific")):
        hint = "请确认已开启 Gmail 两步验证，并使用 16 位应用专用密码，而不是登录密码。"
    elif any(k in low for k in ("timeout", "timed out", "refused", "unreachable", "name or service")):
        hint = "无法连接 imap.gmail.com:993。若服务器在受限网络，请在系统设置中配置全局代理。"
    return f"{err} {hint}".strip()


def _logout(client: Optional[imaplib.IMAP4]) -> None:
    if not client:
        return
    try:
        client.logout()
    except Exception:
        try:
            client.shutdown()
        except Exception:
            pass


def test_imap_connection(
    email_addr: str = "",
    app_password: str = "",
    *,
    imap_factory: Optional[ImapFactory] = None,
) -> Dict[str, Any]:
    saved = get_imap_credentials()
    use_email = normalize_gmail_address(email_addr) or (saved["email"] if saved else "")
    use_pwd = normalize_app_password(app_password) or (saved["app_password"] if saved else "")
    try:
        validate_imap_credentials(use_email, use_pwd, require_password=True)
    except ValueError as exc:
        return {"ok": False, "message": str(exc), "email": use_email, "folders": []}

    client = None
    try:
        factory = imap_factory or connect_gmail_imap
        client = factory(use_email, use_pwd)
        folders = discover_imap_folders(client)
        opened: List[str] = []
        inbox_count = 0
        for folder in folders:
            status, data = _select_folder(client, folder)
            if status != "OK":
                continue
            opened.append(folder)
            if folder.upper() == "INBOX" and data and data[0]:
                try:
                    inbox_count = int(data[0])
                except (TypeError, ValueError):
                    inbox_count = 0
        if not opened:
            raise RuntimeError("已登录 Gmail，但无法打开 INBOX 或 All Mail")
        folder_txt = "、".join(opened)
        message = f"Gmail IMAP 连接成功：{use_email}，已打开 {folder_txt}"
        if inbox_count:
            message += f"（收件箱 {inbox_count} 封）"
        if saved and saved["email"] == use_email and saved["app_password"] == use_pwd:
            _record_imap_test(True, message)
        return {"ok": True, "message": message, "email": use_email, "folders": opened, "inbox_count": inbox_count}
    except Exception as exc:
        message = f"Gmail IMAP 连接失败：{_imap_error_hint(exc)}"
        if saved and saved["email"] == use_email and (not app_password or saved["app_password"] == normalize_app_password(app_password)):
            _record_imap_test(False, message)
        return {"ok": False, "message": message, "email": use_email, "folders": []}
    finally:
        _logout(client)


async def test_imap_connection_async(email_addr: str = "", app_password: str = "") -> Dict[str, Any]:
    return await asyncio.to_thread(test_imap_connection, email_addr, app_password)


def _decode_mime_str(raw: Optional[str]) -> str:
    if not raw:
        return ""
    decoded: List[str] = []
    for chunk, charset in decode_header(raw):
        if isinstance(chunk, bytes):
            enc = charset or "utf-8"
            try:
                decoded.append(chunk.decode(enc, errors="replace"))
            except LookupError:
                decoded.append(chunk.decode("utf-8", errors="replace"))
        else:
            decoded.append(str(chunk))
    return "".join(decoded).strip()


def _decode_bytes_with_charset(payload: bytes, charset: Optional[str]) -> str:
    enc = (charset or "utf-8").strip().lower() or "utf-8"
    if enc in ("gb2312", "gbk", "x-gbk"):
        enc = "gb18030"
    elif enc in ("big5", "big5-tw"):
        enc = "big5hkscs"
    for cand in (enc, "utf-8", "gb18030", "big5hkscs"):
        try:
            return payload.decode(cand)
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", errors="replace")


class _HTMLToText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self._out: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "head", "title"):
            self._skip += 1
            return
        if self._skip:
            return
        if t in ("br", "p", "div", "tr", "li", "h1", "h2", "h3", "table"):
            self._out.append("\n")
        elif t in ("td", "th"):
            self._out.append(" ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "head", "title"):
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if t in ("p", "div", "tr", "li", "h1", "h2", "h3", "table"):
            self._out.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip or not data:
            return
        self._out.append(data.replace("\xa0", " ").replace("\u3000", " "))

    def get_text(self) -> str:
        raw = "".join(self._out)
        lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in raw.splitlines()]
        return "\n".join(ln for ln in lines if ln).strip()


def html_to_text(raw_html: str) -> str:
    try:
        parser = _HTMLToText()
        parser.feed(raw_html or "")
        parser.close()
        parsed = parser.get_text()
        if parsed:
            return parsed
    except Exception:
        pass
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw_html or "")
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_bodies(msg: Message) -> Tuple[str, str]:
    plain_parts: List[str] = []
    html_parts: List[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            if part.is_multipart():
                continue
            ctype = (part.get_content_type() or "").lower()
            disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            text = _decode_bytes_with_charset(payload, part.get_content_charset())
            if ctype == "text/plain":
                plain_parts.append(text)
            elif ctype == "text/html":
                html_parts.append(text)
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            text = _decode_bytes_with_charset(payload, msg.get_content_charset())
            if (msg.get_content_type() or "").lower() == "text/html":
                html_parts.append(text)
            else:
                plain_parts.append(text)
    plain = "\n".join(p.strip() for p in plain_parts if p.strip())
    html_body = html_to_text("\n".join(html_parts)) if html_parts else ""
    return plain, html_body


def parse_rfc822_message(raw: bytes, *, fallback_id: str = "") -> Dict[str, str]:
    msg = email.message_from_bytes(raw or b"")
    subject = _decode_mime_str(msg.get("Subject"))
    sender = _decode_mime_str(msg.get("From"))
    date_hdr = msg.get("Date") or ""
    received_at = ""
    if date_hdr:
        try:
            received_at = parsedate_to_datetime(date_hdr).isoformat()
        except Exception:
            received_at = ""
    message_id = (msg.get("Message-ID") or msg.get("Message-Id") or "").strip() or fallback_id
    plain, html_body = _extract_bodies(msg)
    if html_body and (not plain or len(html_body) >= max(80, int(len(plain) * 0.8))):
        body = html_body
    else:
        body = plain or html_body
    return {
        "subject": subject,
        "sender": sender,
        "received_at": received_at,
        "body": body,
        "plain": plain,
        "html": html_body,
        "message_id": message_id,
    }


def _select_folder(client: imaplib.IMAP4, folder: str) -> Tuple[str, Any]:
    name = folder or "INBOX"
    mailbox = name
    if (any(ch in name for ch in ' []/') or " " in name) and not (name.startswith('"') and name.endswith('"')):
        mailbox = f'"{name}"'
    return client.select(mailbox, readonly=True)


def discover_imap_folders(client: imaplib.IMAP4) -> List[str]:
    folders: List[str] = []
    all_mail = ""
    try:
        typ, lines = client.list()
        if typ == "OK" and lines:
            for raw_ln in lines:
                if not raw_ln:
                    continue
                line = raw_ln.decode("utf-8", errors="ignore") if isinstance(raw_ln, (bytes, bytearray)) else str(raw_ln)
                m = re.match(r'^\(([^)]*)\)\s+"?[^"\s]*"?\s+(.+)$', line.strip())
                if not m:
                    continue
                flags_low = m.group(1).lower()
                name = m.group(2).strip()
                if name.startswith('"') and name.endswith('"') and len(name) >= 2:
                    name = name[1:-1].replace('\\"', '"')
                if "\\noselect" in flags_low:
                    continue
                if "\\all" in flags_low or "all mail" in name.lower() or name.lower().endswith("/all mail"):
                    all_mail = name
    except Exception:
        all_mail = ""
    if all_mail:
        folders.append(all_mail)
    else:
        folders.extend(ALL_MAIL_FALLBACKS)
    folders.append("INBOX")
    # Keep order, drop duplicates.
    seen = set()
    ordered: List[str] = []
    for item in folders:
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(item)
    return ordered


def _uid_search(client: imaplib.IMAP4) -> List[bytes]:
    attempts = [
        ("X-GM-RAW", f'"{HSBC_GM_RAW_QUERY}"'),
        ("CHARSET", "UTF-8", "FROM", HSBC_SENDER),
        (None, "FROM", HSBC_SENDER),
        (None, "FROM", f'"{HSBC_SENDER}"'),
    ]
    for args in attempts:
        try:
            if args[0] is None:
                typ, data = client.uid("SEARCH", None, *args[1:])
            else:
                typ, data = client.uid("SEARCH", *args)
            if typ == "OK":
                if data and data[0]:
                    return data[0].split()
                return []
        except Exception:
            continue
    return []


def _fetch_uid_bytes(client: imaplib.IMAP4, uid: bytes) -> bytes:
    typ, msg_data = client.uid("FETCH", uid, "(RFC822)")
    if typ != "OK" or not msg_data:
        return b""
    for part in msg_data:
        if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], (bytes, bytearray)):
            return bytes(part[1])
    return b""


def _looks_like_hsbc_executed(subject: str, sender: str, body: str) -> bool:
    hay = f"{subject or ''}\n{body or ''}"
    sender_l = (sender or "").lower()
    if HSBC_SENDER not in sender_l and "hsbc" not in sender_l:
        return False
    return any(marker in hay for marker in EXECUTED_MARKERS)


def fetch_hsbc_imap_messages(
    email_addr: str = "",
    app_password: str = "",
    *,
    imap_factory: Optional[ImapFactory] = None,
) -> List[Dict[str, str]]:
    creds = get_imap_credentials() or {}
    use_email = normalize_gmail_address(email_addr) or creds.get("email") or ""
    use_pwd = normalize_app_password(app_password) or creds.get("app_password") or ""
    validate_imap_credentials(use_email, use_pwd, require_password=True)

    factory = imap_factory or connect_gmail_imap
    try:
        client = factory(use_email, use_pwd)
    except Exception as exc:
        raise RuntimeError(f"Gmail IMAP 登录失败：{_imap_error_hint(exc)}") from exc
    fetched: List[Dict[str, str]] = []
    seen: set[str] = set()
    opened_any = False
    try:
        folders = discover_imap_folders(client)
        for folder in folders:
            try:
                status, _ = _select_folder(client, folder)
            except Exception:
                continue
            if status != "OK":
                continue
            opened_any = True
            for uid in _uid_search(client):
                raw = _fetch_uid_bytes(client, uid)
                if not raw:
                    continue
                uid_s = uid.decode("utf-8", errors="ignore") if isinstance(uid, (bytes, bytearray)) else str(uid)
                parsed = parse_rfc822_message(raw, fallback_id=f"imap:{folder}:{uid_s}")
                mid = parsed.get("message_id") or f"imap:{folder}:{uid_s}"
                if mid in seen:
                    continue
                if not _looks_like_hsbc_executed(parsed.get("subject") or "", parsed.get("sender") or "", parsed.get("body") or ""):
                    continue
                seen.add(mid)
                parsed["folder"] = folder
                parsed["imap_uid"] = uid_s
                fetched.append(parsed)
        if not opened_any:
            raise RuntimeError("无法打开 Gmail 的 INBOX 或 All Mail")
    finally:
        _logout(client)
    return fetched


async def fetch_hsbc_imap_messages_async() -> List[Dict[str, str]]:
    return await asyncio.to_thread(fetch_hsbc_imap_messages)
