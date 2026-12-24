"""Google OAuth 2.0 (Gmail read-only) for HSBC trade-email sync."""
from __future__ import annotations

import base64
import os
import secrets
import urllib.parse
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ..db import get_conn, now_iso
from .proxy_service import build_httpx_kwargs

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
OAUTH_SCOPES = "openid email https://www.googleapis.com/auth/gmail.readonly"
HSBC_GMAIL_QUERY = 'from:notification.hsbc.com.hk (subject:全部執行 OR subject:全部执行)'


def google_oauth_config() -> Dict[str, str]:
    return {
        "client_id": (os.environ.get("GOOGLE_CLIENT_ID") or "").strip(),
        "client_secret": (os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip(),
        "redirect_uri": (os.environ.get("GOOGLE_REDIRECT_URI") or "").strip(),
    }


def google_oauth_configured() -> bool:
    cfg = google_oauth_config()
    return bool(cfg["client_id"] and cfg["client_secret"] and cfg["redirect_uri"])


def _ensure_oauth_tables(conn: Any) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS hsbc_gmail_oauth (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            email TEXT NOT NULL DEFAULT '',
            access_token TEXT NOT NULL DEFAULT '',
            refresh_token TEXT NOT NULL DEFAULT '',
            token_expires_at TEXT NOT NULL DEFAULT '',
            scopes TEXT NOT NULL DEFAULT '',
            connected_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS hsbc_oauth_states (
            state TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
        """
    )


def get_gmail_connection() -> Dict[str, Any]:
    with get_conn() as conn:
        _ensure_oauth_tables(conn)
        row = conn.execute("SELECT * FROM hsbc_gmail_oauth WHERE id = 1").fetchone()
    cfg = google_oauth_config()
    if not row or not (row["refresh_token"] or row["access_token"]):
        return {
            "connected": False,
            "email": "",
            "configured": google_oauth_configured(),
            "redirect_uri": cfg["redirect_uri"],
            "connected_at": "",
        }
    return {
        "connected": True,
        "email": row["email"] or "",
        "configured": google_oauth_configured(),
        "redirect_uri": cfg["redirect_uri"],
        "connected_at": row["connected_at"] or "",
        "token_expires_at": row["token_expires_at"] or "",
    }


def create_oauth_state() -> str:
    state = secrets.token_urlsafe(24)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=15)
    with get_conn() as conn:
        _ensure_oauth_tables(conn)
        conn.execute("DELETE FROM hsbc_oauth_states WHERE expires_at < ?", (now.isoformat(),))
        conn.execute(
            "INSERT INTO hsbc_oauth_states (state, created_at, expires_at) VALUES (?, ?, ?)",
            (state, now.isoformat(), expires.isoformat()),
        )
    return state


def consume_oauth_state(state: str) -> bool:
    raw = (state or "").strip()
    if not raw:
        return False
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        _ensure_oauth_tables(conn)
        row = conn.execute("SELECT state, expires_at FROM hsbc_oauth_states WHERE state = ?", (raw,)).fetchone()
        conn.execute("DELETE FROM hsbc_oauth_states WHERE state = ?", (raw,))
        if not row:
            return False
        return str(row["expires_at"]) >= now


def build_google_authorize_url() -> str:
    cfg = google_oauth_config()
    if not google_oauth_configured():
        raise RuntimeError("尚未配置 GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET / GOOGLE_REDIRECT_URI")
    state = create_oauth_state()
    query = urllib.parse.urlencode(
        {
            "client_id": cfg["client_id"],
            "redirect_uri": cfg["redirect_uri"],
            "response_type": "code",
            "scope": OAUTH_SCOPES,
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
    )
    return f"{GOOGLE_AUTH_URL}?{query}"


def _save_tokens(
    *,
    email: str,
    access_token: str,
    refresh_token: str,
    expires_in: int,
    scopes: str,
) -> None:
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=max(60, int(expires_in or 3600)))).isoformat()
    ts = now_iso()
    with get_conn() as conn:
        _ensure_oauth_tables(conn)
        existing = conn.execute("SELECT refresh_token, connected_at FROM hsbc_gmail_oauth WHERE id = 1").fetchone()
        keep_refresh = refresh_token or (existing["refresh_token"] if existing else "")
        connected_at = (existing["connected_at"] if existing and existing["connected_at"] else ts)
        conn.execute(
            """
            INSERT INTO hsbc_gmail_oauth
                (id, email, access_token, refresh_token, token_expires_at, scopes, connected_at, updated_at)
            VALUES (1, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                email=excluded.email,
                access_token=excluded.access_token,
                refresh_token=excluded.refresh_token,
                token_expires_at=excluded.token_expires_at,
                scopes=excluded.scopes,
                updated_at=excluded.updated_at
            """,
            (email, access_token, keep_refresh, expires_at, scopes, connected_at, ts),
        )


def disconnect_gmail() -> None:
    with get_conn() as conn:
        _ensure_oauth_tables(conn)
        conn.execute("DELETE FROM hsbc_gmail_oauth")
        conn.execute("DELETE FROM hsbc_oauth_states")


async def exchange_authorization_code(code: str) -> Dict[str, Any]:
    cfg = google_oauth_config()
    if not google_oauth_configured():
        raise RuntimeError("尚未配置 Google OAuth 环境变量")
    kwargs = build_httpx_kwargs(20.0)
    async with httpx.AsyncClient(**kwargs) as client:
        token_resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "redirect_uri": cfg["redirect_uri"],
                "grant_type": "authorization_code",
            },
        )
        token_resp.raise_for_status()
        tokens = token_resp.json()
        access_token = tokens.get("access_token") or ""
        if not access_token:
            raise RuntimeError("Google 未返回 access_token")
        info_resp = await client.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        info_resp.raise_for_status()
        info = info_resp.json()
    email = (info.get("email") or "").strip()
    _save_tokens(
        email=email,
        access_token=access_token,
        refresh_token=tokens.get("refresh_token") or "",
        expires_in=int(tokens.get("expires_in") or 3600),
        scopes=tokens.get("scope") or OAUTH_SCOPES,
    )
    return {"ok": True, "email": email}


async def _refresh_access_token(refresh_token: str) -> Dict[str, Any]:
    cfg = google_oauth_config()
    kwargs = build_httpx_kwargs(20.0)
    async with httpx.AsyncClient(**kwargs) as client:
        resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "refresh_token": refresh_token,
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "grant_type": "refresh_token",
            },
        )
        resp.raise_for_status()
        return resp.json()


async def get_valid_access_token() -> str:
    with get_conn() as conn:
        _ensure_oauth_tables(conn)
        row = conn.execute("SELECT * FROM hsbc_gmail_oauth WHERE id = 1").fetchone()
    if not row:
        raise RuntimeError("尚未连接 Gmail，请先完成 Google 授权")
    access = (row["access_token"] or "").strip()
    refresh = (row["refresh_token"] or "").strip()
    expires_at = (row["token_expires_at"] or "").strip()
    needs_refresh = True
    if access and expires_at:
        try:
            exp = datetime.fromisoformat(expires_at)
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            needs_refresh = exp <= datetime.now(timezone.utc) + timedelta(seconds=90)
        except ValueError:
            needs_refresh = True
    if not needs_refresh:
        return access
    if not refresh:
        raise RuntimeError("Gmail 授权已过期，请重新连接")
    tokens = await _refresh_access_token(refresh)
    new_access = tokens.get("access_token") or ""
    if not new_access:
        raise RuntimeError("刷新 Gmail Token 失败，请重新连接")
    _save_tokens(
        email=row["email"] or "",
        access_token=new_access,
        refresh_token=tokens.get("refresh_token") or refresh,
        expires_in=int(tokens.get("expires_in") or 3600),
        scopes=tokens.get("scope") or row["scopes"] or OAUTH_SCOPES,
    )
    return new_access


def _decode_b64(data: str) -> str:
    raw = (data or "").encode("utf-8")
    pad = b"=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode(raw + pad).decode("utf-8", errors="replace")


def _walk_parts(payload: Dict[str, Any]) -> Tuple[str, str]:
    plain = ""
    html = ""
    mime = (payload.get("mimeType") or "").lower()
    body_data = ((payload.get("body") or {}).get("data") or "")
    if body_data:
        decoded = _decode_b64(body_data)
        if mime == "text/plain":
            plain = decoded
        elif mime == "text/html":
            html = decoded
    for part in payload.get("parts") or []:
        p, h = _walk_parts(part)
        plain = plain or p
        html = html or h
    return plain, html


def extract_gmail_bodies(message: Dict[str, Any]) -> Tuple[str, str, str, str]:
    payload = message.get("payload") or {}
    headers = {str(h.get("name") or "").lower(): str(h.get("value") or "") for h in payload.get("headers") or []}
    subject = headers.get("subject") or ""
    sender = headers.get("from") or ""
    date_hdr = headers.get("date") or ""
    received_at = ""
    if date_hdr:
        try:
            received_at = parsedate_to_datetime(date_hdr).isoformat()
        except Exception:
            received_at = ""
    if not received_at and message.get("internalDate"):
        try:
            received_at = datetime.fromtimestamp(int(message["internalDate"]) / 1000, tz=timezone.utc).isoformat()
        except Exception:
            received_at = ""
    plain, html = _walk_parts(payload)
    body = plain or html
    if not body and message.get("snippet"):
        body = str(message.get("snippet") or "")
    return subject, sender, received_at, body


async def list_hsbc_executed_messages(access_token: str) -> List[str]:
    ids: List[str] = []
    page_token = ""
    kwargs = build_httpx_kwargs(20.0)
    async with httpx.AsyncClient(**kwargs) as client:
        while True:
            params: Dict[str, Any] = {"q": HSBC_GMAIL_QUERY, "maxResults": 100}
            if page_token:
                params["pageToken"] = page_token
            resp = await client.get(
                f"{GMAIL_API}/messages",
                params=params,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            resp.raise_for_status()
            data = resp.json()
            for item in data.get("messages") or []:
                mid = item.get("id")
                if mid:
                    ids.append(mid)
            page_token = data.get("nextPageToken") or ""
            if not page_token:
                break
    return ids


async def fetch_gmail_message(access_token: str, message_id: str) -> Dict[str, Any]:
    kwargs = build_httpx_kwargs(20.0)
    async with httpx.AsyncClient(**kwargs) as client:
        resp = await client.get(
            f"{GMAIL_API}/messages/{message_id}",
            params={"format": "full"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        resp.raise_for_status()
        return resp.json()
