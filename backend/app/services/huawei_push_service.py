"""Huawei Push Kit V3 (HarmonyOS NEXT) sender.

Auth is a service-account JWT (PS256), sent as
``Authorization: Bearer <jwt>`` to
``POST https://push-api.cloud.huawei.com/v3/{projectId}/messages:send``
with ``push-type: 0``. Secrets and push tokens are never logged.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from .proxy_service import build_httpx_kwargs

logger = logging.getLogger(__name__)
AsyncClient = httpx.AsyncClient

_PUSH_URL = "https://push-api.cloud.huawei.com/v3/{project_id}/messages:send"
_JWT_AUD = "https://oauth-login.cloud.huawei.com/oauth2/v3/token"
_JWT_TTL_SEC = 3600
_TOKEN_BATCH = 500
# Push Kit rejects testMessage requests that target more than 10 tokens.
_TEST_TOKEN_BATCH = 10
_jwt_cache: Dict[str, Tuple[str, int]] = {}


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _normalize_pem(raw: str) -> str:
    text = (raw or "").strip().strip('"').strip("'")
    if "\\n" in text:
        text = text.replace("\\n", "\n")
    return text


def _parse_service_account(secret: str) -> Optional[Dict[str, str]]:
    text = (secret or "").strip()
    if not text.startswith("{"):
        return None
    try:
        data = json.loads(text)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    private_key = data.get("private_key")
    if not isinstance(private_key, str) or "PRIVATE KEY" not in private_key:
        return None
    return {
        "project_id": str(data.get("project_id") or "").strip(),
        "key_id": str(data.get("key_id") or "").strip(),
        "sub_account": str(data.get("sub_account") or "").strip(),
        "private_key": private_key,
    }


def normalize_message_category(raw: Optional[str]) -> str:
    text = (raw or "").strip().upper()
    if not text:
        return "WORK"
    cleaned = "".join(ch for ch in text if ch.isalnum() or ch == "_")
    if not cleaned or len(cleaned) > 32:
        return "WORK"
    return cleaned


def resolve_huawei_credentials(settings: Dict[str, str]) -> Tuple[Optional[Dict[str, str]], str]:
    """Return credential dict or a safe error string. Never includes secret material."""
    secret = settings.get("huawei_client_secret") or ""
    parsed = _parse_service_account(secret)
    project_id = (settings.get("huawei_project_id") or "").strip()
    key_id = (settings.get("huawei_key_id") or "").strip()
    sub_account = (settings.get("huawei_client_id") or "").strip()
    if parsed:
        project_id = project_id or parsed["project_id"]
        key_id = key_id or parsed["key_id"]
        sub_account = sub_account or parsed["sub_account"]
        private_key = parsed["private_key"]
    else:
        private_key = secret
    private_key = _normalize_pem(private_key)
    missing: List[str] = []
    if not project_id:
        missing.append("Project ID")
    if not key_id:
        missing.append("Key ID")
    if not sub_account:
        missing.append("Client ID（sub_account）")
    if "PRIVATE KEY" not in private_key:
        missing.append("私钥")
    if missing:
        return None, "华为推送凭证不完整，请填写：" + "、".join(missing)
    return {
        "project_id": project_id,
        "key_id": key_id,
        "sub_account": sub_account,
        "private_key": private_key,
    }, ""


def build_push_jwt(creds: Dict[str, str], now: Optional[int] = None) -> str:
    issued = int(time.time() if now is None else now)
    header = {"kid": creds["key_id"], "typ": "JWT", "alg": "PS256"}
    payload = {
        "aud": _JWT_AUD,
        "iss": creds["sub_account"],
        "iat": issued,
        "exp": issued + _JWT_TTL_SEC,
    }
    signing_input = ".".join(
        (
            _b64url(json.dumps(header, separators=(",", ":"), ensure_ascii=True).encode("utf-8")),
            _b64url(json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")),
        )
    )
    key = serialization.load_pem_private_key(_normalize_pem(creds["private_key"]).encode("utf-8"), password=None)
    signature = key.sign(
        signing_input.encode("ascii"),
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
        hashes.SHA256(),
    )
    return f"{signing_input}.{_b64url(signature)}"


def _cached_jwt(creds: Dict[str, str]) -> str:
    material = f"{creds['key_id']}\n{creds['sub_account']}\n{creds['private_key']}".encode("utf-8")
    cache_key = hashlib.sha256(material).hexdigest()
    now = int(time.time())
    hit = _jwt_cache.get(cache_key)
    if hit and hit[1] - 120 > now:
        return hit[0]
    token = build_push_jwt(creds, now=now)
    _jwt_cache[cache_key] = (token, now + _JWT_TTL_SEC)
    if len(_jwt_cache) > 8:
        for stale in list(_jwt_cache.keys()):
            if _jwt_cache[stale][1] <= now:
                _jwt_cache.pop(stale, None)
    return token


def _category_rejected(code: str, msg: str) -> bool:
    text = f"{code} {msg}".lower()
    return any(token in text for token in ("category", "分类", "权益"))


def _parse_push_response(resp: httpx.Response) -> Dict[str, Any]:
    data: Dict[str, Any] = {}
    try:
        parsed = resp.json()
        if isinstance(parsed, dict):
            data = parsed
    except Exception:
        data = {}
    code = str(data.get("code") or "")
    msg = str(data.get("msg") or data.get("message") or "")[:300]
    ok = resp.status_code < 400 and code in ("", "80000000")
    if code and code != "80000000":
        ok = False
    if ok:
        message = ""
    elif msg:
        message = f"华为推送失败: {code} {msg}".strip()
    else:
        message = f"华为推送失败 (HTTP {resp.status_code})"
    return {
        "ok": ok,
        "code": code,
        "message": message,
        "category_rejected": (not ok) and _category_rejected(code, msg),
    }


def _notification_body(
    title: str,
    body: str,
    category: str,
    tokens: List[str],
    test_message: bool,
) -> Dict[str, Any]:
    clean_title = (title or "").strip()[:200] or "LifeHub"
    clean_body = (body or title or "").strip()[:1000] or clean_title
    payload: Dict[str, Any] = {
        "payload": {
            "notification": {
                "category": category,
                "title": clean_title,
                "body": clean_body,
                "clickAction": {
                    "actionType": 1,
                    "action": "lifehub.reminders",
                    "uri": "lifehub://reminders",
                    "data": {"tab": "reminders"},
                },
                "foregroundShow": True,
            }
        },
        "target": {"token": tokens},
    }
    if test_message:
        payload["pushOptions"] = {"testMessage": True}
    return payload


async def _post_batches(
    settings: Dict[str, str],
    creds: Dict[str, str],
    jwt_token: str,
    tokens: List[str],
    title: str,
    body: str,
    category: str,
    test_message: bool,
) -> Dict[str, Any]:
    from urllib.parse import quote

    url = _PUSH_URL.format(project_id=quote(creds["project_id"], safe=""))
    headers = {
        "Authorization": f"Bearer {jwt_token}",
        "push-type": "0",
    }
    sent = 0
    errors: List[str] = []
    category_rejected = False
    batch_size = _TEST_TOKEN_BATCH if test_message else _TOKEN_BATCH
    try:
        async with AsyncClient(**build_httpx_kwargs(15.0, "huawei_use_proxy", settings)) as client:
            for start in range(0, len(tokens), batch_size):
                batch = tokens[start : start + batch_size]
                resp = await client.post(
                    url,
                    json=_notification_body(title, body, category, batch, test_message),
                    headers=headers,
                )
                parsed = _parse_push_response(resp)
                if parsed["ok"]:
                    sent += len(batch)
                else:
                    errors.append(str(parsed["message"]))
                    if parsed.get("category_rejected"):
                        category_rejected = True
    except Exception:
        logger.warning("Huawei push request failed")
        return {"ok": False, "message": "华为推送请求失败", "category_rejected": False, "sent": sent}

    if sent and not errors:
        return {"ok": True, "message": f"华为推送已提交（{sent} 台设备）", "category_rejected": False, "sent": sent}
    if sent:
        return {
            "ok": True,
            "message": f"华为推送部分成功（{sent} 台）；" + "；".join(errors),
            "category_rejected": False,
            "sent": sent,
        }
    return {
        "ok": False,
        "message": "；".join(errors) or "华为推送失败",
        "category_rejected": category_rejected,
        "sent": 0,
    }


async def send_huawei_message(
    settings: Dict[str, str],
    tokens: List[str],
    title: str,
    body: str,
    *,
    test_message: bool = False,
) -> Dict[str, Any]:
    if settings.get("huawei_push_enabled", "0") != "1":
        return {"ok": False, "skipped": True, "message": "华为推送未开启"}
    creds, err = resolve_huawei_credentials(settings)
    if not creds:
        return {"ok": False, "message": err}
    clean_tokens = []
    seen = set()
    for token in tokens:
        item = (token or "").strip()
        if item and item not in seen:
            seen.add(item)
            clean_tokens.append(item)
    if not clean_tokens:
        return {"ok": False, "skipped": True, "message": "没有已注册的鸿蒙设备"}
    try:
        jwt_token = _cached_jwt(creds)
    except Exception:
        logger.warning("Huawei push JWT could not be signed")
        return {"ok": False, "message": "华为私钥无法用于签名"}

    category = normalize_message_category(settings.get("huawei_message_category"))
    result = await _post_batches(settings, creds, jwt_token, clean_tokens, title, body, category, test_message)
    if result.get("ok") or category == "MARKETING" or not result.get("category_rejected"):
        result.pop("category_rejected", None)
        result.pop("sent", None)
        return result

    fallback = await _post_batches(
        settings, creds, jwt_token, clean_tokens, title, body, "MARKETING", test_message
    )
    fallback.pop("category_rejected", None)
    fallback.pop("sent", None)
    if fallback.get("ok"):
        note = "未获服务与通讯自分类权益，已改用 MARKETING"
        fallback["message"] = f"{fallback.get('message') or '华为推送已提交'}（{note}）"
    return fallback
