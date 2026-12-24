import asyncio
import json
import os
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .db import get_all_settings, get_conn, init_db, now_iso, reset_all_data, update_settings
from .models import (
    AppDeviceRegister,
    AuthChangePasswordRequest,
    AuthLoginRequest,
    AuthSetupRequest,
    CTraderDailySummaryRequest,
    CTraderMarketActionRequest,
    CTraderOAuthExchangeRequest,
    CTraderOAuthRefreshRequest,
    CTraderSyncRequest,
    HsbcBarkToggleRequest,
    HsbcGridSettingUpdate,
    HsbcImapSaveRequest,
    HsbcImapTestRequest,
    HsbcSyncRequest,
    PhoneCommRecordRequest,
    PhoneNumberCreate,
    PhoneNumberUpdate,
    SettingsUpdateRequest,
)
from .services.auth_service import (
    SESSION_COOKIE_NAME,
    LoginRateLimiter,
    authenticate_user,
    count_active_sessions,
    create_session,
    create_user,
    delete_other_sessions,
    delete_session,
    get_session_user,
    has_any_user,
    update_user_credentials,
)
from .services.bark_service import has_any_push_channel, send_bark_push
from .services.ctrader_market_service import market_service
from .services.ctrader_oauth_service import (
    build_authorize_url,
    ensure_fresh_ctrader_token,
    exchange_authorization_code,
    refresh_ctrader_token,
)
from .services.ctrader_service import (
    get_ctrader_sync_status,
    list_ctrader_deals,
    repair_legacy_deals_if_needed,
    start_background_ctrader_sync,
    sync_ctrader_deals,
    test_ctrader_connection,
)
from .services.ctrader_summary_service import (
    SHANGHAI_TZ,
    compute_daily_session_summary,
    get_trading_session_window,
    send_daily_session_summary,
)
from .services.hsbc_bark import send_hsbc_bark_notification
from .services.hsbc_gmail_imap import (
    clear_imap_credentials,
    get_imap_status,
    save_imap_credentials,
    test_imap_connection_async,
)
from .services.hsbc_gmail_oauth import (
    build_google_authorize_url,
    consume_oauth_state,
    disconnect_gmail,
    exchange_authorization_code as exchange_gmail_authorization_code,
    google_oauth_configured,
)
from .services.hsbc_sync_service import (
    build_dashboard,
    hsbc_daily_sync_loop,
    set_bark_daily_enabled,
    sync_hsbc_emails,
    upsert_grid_setting,
)
from .services.proxy_service import test_proxy_connection

app = FastAPI(title="LifeHub API", version="1.0.0")

_PUBLIC_API_PATHS = {
    "/api/health",
    "/api/auth/status",
    "/api/auth/setup",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/hsbc/gmail/oauth/callback",
}
_login_limiter = LoginRateLimiter()


def _extract_session_token(request: Request) -> str:
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token:
        return cookie_token.strip()
    auth_header = request.headers.get("authorization") or ""
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return ""


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for") or ""
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _is_https_request(request: Request) -> bool:
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return request.url.scheme == "https" or proto == "https"


def _set_session_cookie(response: Response, request: Request, token: str, remember_me: bool, max_age: int) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
        max_age=max_age if remember_me else None,
    )


@app.middleware("http")
async def auth_middleware(request: Request, call_next: Any) -> Response:
    path = request.url.path
    if request.method == "OPTIONS" or not path.startswith("/api/"):
        return await call_next(request)

    token = _extract_session_token(request)
    session_user = None
    if token:
        with get_conn() as conn:
            session_user = get_session_user(conn, token)
    request.state.auth_user = session_user
    request.state.auth_token = token

    if path in _PUBLIC_API_PATHS:
        return await call_next(request)

    if path.startswith("/api/app/") or path == "/api/app":
        if session_user:
            return await call_next(request)
        bearer = ""
        auth_header = request.headers.get("authorization") or ""
        if auth_header.lower().startswith("bearer "):
            bearer = auth_header[7:].strip()
        from .services.app_notify_service import app_token_matches

        if bearer and app_token_matches(bearer):
            request.state.app_client = True
            return await call_next(request)
        return JSONResponse(status_code=401, content={"detail": "未授权：请登录网站或提供有效的 App 令牌"})

    if not session_user:
        return JSONResponse(status_code=401, content={"detail": "未登录或登录已过期，请先登录"})

    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _row_to_dict(row: Any) -> Dict[str, Any]:
    return dict(row) if row is not None else {}


# ---------------- Background Loops & Build Info ----------------


async def _ctrader_auto_sync_loop() -> None:
    while True:
        await asyncio.sleep(30)
        try:
            settings = get_all_settings()
            if settings.get("ctrader_auto_sync_enabled") != "1":
                continue
            interval_sec = max(15, int(settings.get("ctrader_sync_interval_sec") or "60"))
            await sync_ctrader_deals(days=3, push_new=True, mode="incremental", overlap_seconds=3)
            await asyncio.sleep(max(0, interval_sec - 30))
        except Exception:
            pass


def _format_update_message(raw_msg: str) -> str:
    msg = (raw_msg or "").strip()
    if not msg:
        return ""
    prefix_map = {
        "feat:": "新功能：",
        "fix:": "修复：",
        "style:": "界面优化：",
        "refactor:": "优化重构：",
        "chore:": "维护：",
        "docs:": "文档：",
        "perf:": "性能优化：",
        "ci:": "构建部署：",
    }
    lower = msg.lower()
    for eng, chn in prefix_map.items():
        if lower.startswith(eng):
            rest = msg[len(eng) :].strip()
            return f"{chn}{rest}" if rest else chn.rstrip("：")
    return msg


def get_build_info() -> Dict[str, str]:
    env_sha = os.environ.get("LIFEHUB_BUILD_SHA")
    if env_sha is not None and env_sha.strip():
        version = (os.environ.get("LIFEHUB_VERSION") or "v1.0.0-dev").strip() or "v1.0.0-dev"
        sha = env_sha.strip()
        raw_msg = (os.environ.get("LIFEHUB_BUILD_MSG") or "").strip()
        return {
            "version": version,
            "sha": sha,
            "build_time": (os.environ.get("LIFEHUB_BUILD_TIME") or "").strip(),
            "commit_msg": _format_update_message(raw_msg),
        }

    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    meta_path = os.path.join(repo_root, ".build_meta.json")
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as fh:
                meta = json.load(fh)
            sha = str(meta.get("sha") or "").strip()
            if sha:
                return {
                    "version": str(meta.get("version") or "v1.0.0").strip(),
                    "sha": sha,
                    "build_time": str(meta.get("build_time") or "").strip(),
                    "commit_msg": _format_update_message(str(meta.get("commit_msg") or "")),
                }
        except Exception:
            pass

    if os.path.isdir(os.path.join(repo_root, ".git")):
        try:
            import subprocess

            def _git(*args: str) -> str:
                return subprocess.check_output(
                    ["git", "-C", repo_root, *args],
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                ).decode("utf-8", errors="ignore").strip()

            sha = _git("rev-parse", "--short=7", "HEAD")
            if sha:
                count = int(_git("rev-list", "--count", "HEAD") or "0")
                patch = max(0, count - 31)
                msg = _git("log", "-1", "--pretty=%s")
                btime = _git("log", "-1", "--pretty=%cd", "--date=format:%Y-%m-%d %H:%M:%S")
                return {
                    "version": f"v1.0.{patch}",
                    "sha": sha,
                    "build_time": btime,
                    "commit_msg": _format_update_message(msg),
                }
        except Exception:
            pass

    return {
        "version": (os.environ.get("LIFEHUB_VERSION") or "v1.0.0-dev").strip() or "v1.0.0-dev",
        "sha": "dev",
        "build_time": (os.environ.get("LIFEHUB_BUILD_TIME") or "").strip(),
        "commit_msg": _format_update_message((os.environ.get("LIFEHUB_BUILD_MSG") or "").strip()),
    }


async def check_and_notify_version_update() -> Dict[str, Any]:
    build = get_build_info()
    build_version = build["version"]
    build_sha = build["sha"]
    if not build_sha or build_sha == "dev":
        return {"notified": False, "reason": "dev_build"}

    notify_key = f"{build_version}:{build_sha}"
    settings = get_all_settings()
    if settings.get("bark_push_on_update", "1") != "1":
        return {"notified": False, "reason": "disabled"}
    if not has_any_push_channel(settings):
        return {"notified": False, "reason": "bark_unconfigured"}
    if settings.get("last_notified_build_id", "") == notify_key:
        return {"notified": False, "reason": "already_notified"}

    lines = [f"新版本 {build_version} 已部署并启动完成。"]
    if build["commit_msg"]:
        lines.append(f"更新内容：{build['commit_msg']}")
    if build["build_time"]:
        lines.append(f"构建时间：{build['build_time']}")
    lines.append(f"上线时间：{datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S')}")

    res = await send_bark_push(
        title=f"🚀 LifeHub 已更新上线 ({build_version})",
        body="\n".join(lines),
        settings=settings,
        priority="high",
        group="LifeHub",
        source="version",
    )
    if res.get("ok"):
        update_settings({"last_notified_build_id": notify_key})
        return {"notified": True, "version": build_version, "sha": build_sha}
    return {"notified": False, "reason": res.get("message") or "push_failed"}


async def _startup_update_notify_task() -> None:
    await asyncio.sleep(2.0)
    try:
        res = await check_and_notify_version_update()
        if not res.get("notified") and res.get("reason") not in ("dev_build", "disabled", "bark_unconfigured", "already_notified"):
            await asyncio.sleep(15.0)
            await check_and_notify_version_update()
    except Exception:
        pass


async def _startup_legacy_deals_repair_task() -> None:
    await asyncio.sleep(5.0)
    try:
        await repair_legacy_deals_if_needed()
    except Exception:
        pass


async def _ctrader_token_auto_refresh_loop() -> None:
    await asyncio.sleep(15.0)
    while True:
        try:
            res = await ensure_fresh_ctrader_token()
            if res.get("refreshed"):
                await market_service.on_settings_updated()
        except Exception:
            pass
        await asyncio.sleep(3600.0)


async def _ctrader_daily_summary_loop() -> None:
    await asyncio.sleep(35.0)
    while True:
        try:
            settings = get_all_settings()
            if settings.get("ctrader_daily_summary_enabled", "1") == "1":
                now_sh = datetime.now(SHANGHAI_TZ)
                delay_min = int(settings.get("ctrader_daily_summary_delay_min") or "15")
                fixed_time = (settings.get("ctrader_daily_summary_fixed_time") or "").strip()
                win = get_trading_session_window(
                    ref_now_bjt=now_sh,
                    delay_min=delay_min,
                    fixed_time=fixed_time,
                    walk_back_to_trading_day=False,
                )
                now_ms = int(now_sh.timestamp() * 1000)
                trig_ms = int(win["trigger_ms"])
                last_sess = (settings.get("ctrader_daily_summary_last_session") or "").strip()
                if (
                    win["is_trading_day"]
                    and trig_ms <= now_ms <= trig_ms + 6 * 3600 * 1000
                    and last_sess != win["ny_session_date"]
                ):
                    has_ct = bool((settings.get("ctrader_access_token") or "").strip())
                    await send_daily_session_summary(
                        session_date=win["bjt_settle_date"],
                        push_notify=True,
                        sync_first=has_ct,
                        record_session=True,
                    )
        except Exception:
            pass
        await asyncio.sleep(60.0)


async def _phone_keep_alive_loop() -> None:
    await asyncio.sleep(45.0)
    while True:
        try:
            with get_conn() as conn:
                alerts = _sync_phone_keep_alive_conn(conn)
            if alerts:
                await _push_phone_keep_alive_alerts(alerts)
        except Exception:
            pass
        await asyncio.sleep(6 * 3600.0)


@app.on_event("startup")
async def on_startup() -> None:
    init_db(seed_demo=True)
    asyncio.create_task(_ctrader_auto_sync_loop())
    asyncio.create_task(_ctrader_token_auto_refresh_loop())
    asyncio.create_task(_ctrader_daily_summary_loop())
    asyncio.create_task(_phone_keep_alive_loop())
    asyncio.create_task(_startup_update_notify_task())
    asyncio.create_task(_startup_legacy_deals_repair_task())
    asyncio.create_task(hsbc_daily_sync_loop())
    await market_service.ensure_started_from_settings()


@app.on_event("shutdown")
async def on_shutdown() -> None:
    await market_service.stop()


# ---------------- Auth & Health ----------------


@app.get("/api/health")
def health_check() -> Dict[str, Any]:
    return {"ok": True, "status": "ok", "time": now_iso(), "build": get_build_info()}


@app.get("/api/auth/status")
def auth_status(request: Request) -> Dict[str, Any]:
    user = getattr(request.state, "auth_user", None)
    with get_conn() as conn:
        setup_required = not has_any_user(conn)
        active_sessions = count_active_sessions(conn, user["user_id"]) if user else 0
    return {
        "authenticated": bool(user),
        "setup_required": setup_required,
        "username": user["username"] if user else None,
        "active_sessions": active_sessions,
    }


@app.post("/api/auth/setup")
def auth_setup(payload: AuthSetupRequest, request: Request, response: Response) -> Dict[str, Any]:
    user_agent = request.headers.get("user-agent") or ""
    with get_conn() as conn:
        if has_any_user(conn):
            raise HTTPException(status_code=403, detail="已完成初始化，请直接登录")
        try:
            user = create_user(conn, payload.username, payload.password)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        token, expires_at, max_age = create_session(conn, user["id"], user["username"], remember_me=True, user_agent=user_agent)

    _set_session_cookie(response, request, token, remember_me=True, max_age=max_age)
    return {"ok": True, "username": user["username"], "expires_at": expires_at}


@app.post("/api/auth/login")
def auth_login(payload: AuthLoginRequest, request: Request, response: Response) -> Dict[str, Any]:
    ip = _client_ip(request)
    wait_s = _login_limiter.check_blocked(ip)
    if wait_s > 0:
        raise HTTPException(status_code=429, detail=f"登录尝试次数过多，请 {wait_s} 秒后再试")

    user_agent = request.headers.get("user-agent") or ""
    with get_conn() as conn:
        if not has_any_user(conn):
            raise HTTPException(status_code=400, detail="尚未初始化管理员账号，请先设置登录密码")
        user = authenticate_user(conn, payload.username, payload.password)
        if not user:
            locked_s = _login_limiter.record_failure(ip)
            if locked_s > 0:
                raise HTTPException(status_code=429, detail=f"密码错误次数过多，已暂时锁定 {locked_s} 秒")
            raise HTTPException(status_code=401, detail="用户名或密码错误")

        _login_limiter.reset(ip)
        token, expires_at, max_age = create_session(
            conn, user["id"], user["username"], remember_me=payload.remember_me, user_agent=user_agent
        )

    _set_session_cookie(response, request, token, remember_me=payload.remember_me, max_age=max_age)
    return {"ok": True, "username": user["username"], "expires_at": expires_at}


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response) -> Dict[str, bool]:
    token = getattr(request.state, "auth_token", "")
    if token:
        with get_conn() as conn:
            delete_session(conn, token)
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"ok": True}


@app.post("/api/auth/logout-all")
def auth_logout_all(request: Request, include_current: bool = Query(False)) -> Dict[str, Any]:
    user = request.state.auth_user
    token = getattr(request.state, "auth_token", "")
    with get_conn() as conn:
        revoked = delete_other_sessions(
            conn,
            user["user_id"],
            except_raw_token=None if include_current else token,
        )
    return {"ok": True, "revoked_count": revoked}


@app.post("/api/auth/change-password")
def auth_change_password(payload: AuthChangePasswordRequest, request: Request) -> Dict[str, Any]:
    user = request.state.auth_user
    token = getattr(request.state, "auth_token", "")
    with get_conn() as conn:
        try:
            updated = update_user_credentials(
                conn,
                user["user_id"],
                current_password=payload.current_password,
                new_password=payload.new_password,
                new_username=payload.new_username,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        revoked = delete_other_sessions(conn, user["user_id"], except_raw_token=token)
    return {"ok": True, "username": updated["username"], "revoked_other_sessions": revoked}


# ---------------- cTrader Orders & Live Market Tick ----------------


def _is_market_authorized(
    headers: Any,
    query_params: Any,
    cookies: Any,
    session_user: Any = None,
) -> bool:
    configured = market_service.get_api_token()
    if not configured:
        return True
    if session_user:
        return True
    cookie_token = (cookies.get(SESSION_COOKIE_NAME) or "").strip() if cookies else ""
    if cookie_token:
        with get_conn() as conn:
            if get_session_user(conn, cookie_token):
                return True
    auth_header = (headers.get("authorization") or "") if headers else ""
    scheme, _, bearer = auth_header.partition(" ")
    supplied = bearer.strip() if scheme.lower() == "bearer" else ""
    if not supplied and headers:
        supplied = (headers.get("x-api-key") or "").strip()
    if not supplied and query_params:
        supplied = (query_params.get("token") or "").strip()
    if not supplied:
        return False
    return secrets.compare_digest(supplied.encode("utf-8"), configured.encode("utf-8"))


@app.get("/api/ctrader/deals")
def api_ctrader_deals(limit: int = 5000) -> Dict[str, Any]:
    return list_ctrader_deals(limit=limit)


@app.get("/api/ctrader/sync/status")
def api_ctrader_sync_status() -> Dict[str, Any]:
    return get_ctrader_sync_status()


@app.post("/api/ctrader/sync")
async def api_ctrader_sync(payload: CTraderSyncRequest) -> Dict[str, Any]:
    try:
        if payload.background:
            return start_background_ctrader_sync(
                days=payload.days,
                push_new=payload.push_new,
                mode=payload.mode,
                start_date=payload.start_date,
                end_date=payload.end_date,
                overlap_seconds=payload.overlap_seconds,
            )
        return await sync_ctrader_deals(
            days=payload.days,
            push_new=payload.push_new,
            mode=payload.mode,
            start_date=payload.start_date,
            end_date=payload.end_date,
            overlap_seconds=payload.overlap_seconds,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/ctrader/test")
async def api_ctrader_test() -> Dict[str, Any]:
    try:
        return await test_ctrader_connection()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/ctrader/daily-summary")
def api_ctrader_daily_summary(
    session_date: str = "",
    account_id: str = "",
) -> Dict[str, Any]:
    try:
        return compute_daily_session_summary(session_date=session_date, account_id=account_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"日期格式无效：{exc}") from exc


@app.post("/api/ctrader/daily-summary/send")
async def api_ctrader_daily_summary_send(payload: Optional[CTraderDailySummaryRequest] = None) -> Dict[str, Any]:
    req = payload or CTraderDailySummaryRequest()
    try:
        return await send_daily_session_summary(
            session_date=req.session_date,
            account_id=req.account_id,
            push_notify=req.push_notify,
            sync_first=req.sync_first,
            record_session=False,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc).strip() or repr(exc)) from exc


@app.get("/api/ctrader/oauth/authorize-url")
def api_ctrader_oauth_authorize_url(
    redirect_uri: str = Query(...),
    scope: str = Query("accounts"),
) -> Dict[str, Any]:
    try:
        cfg = get_all_settings()
        url = build_authorize_url(
            client_id=cfg.get("ctrader_client_id", ""),
            redirect_uri=redirect_uri,
            scope=scope,
        )
        return {"ok": True, "url": url}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/ctrader/oauth/exchange")
async def api_ctrader_oauth_exchange(payload: CTraderOAuthExchangeRequest) -> Dict[str, Any]:
    try:
        res = await exchange_authorization_code(
            code_or_url=payload.code_or_url,
            redirect_uri=payload.redirect_uri or "",
        )
        await market_service.on_settings_updated()
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc).strip() or repr(exc)) from exc


@app.post("/api/ctrader/oauth/refresh")
async def api_ctrader_oauth_refresh(
    payload: Optional[CTraderOAuthRefreshRequest] = None,
) -> Dict[str, Any]:
    try:
        res = await refresh_ctrader_token(
            refresh_token_override=payload.refresh_token if payload else None,
            notify_bark=False,
        )
        await market_service.on_settings_updated()
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc).strip() or repr(exc)) from exc


@app.get("/api/ctrader/oauth/callback", response_class=HTMLResponse)
async def api_ctrader_oauth_callback(
    request: Request,
    code: str = Query(""),
    error: str = Query(""),
    error_description: str = Query(""),
) -> HTMLResponse:
    import html as _html

    if error or not code:
        err_msg = _html.escape(error_description or error or "未收到 cTrader 返回的授权 code")
        return HTMLResponse(
            status_code=400,
            content=f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>cTrader 授权失败</title></head>
<body style="font-family:system-ui,sans-serif;max-width:560px;margin:60px auto;padding:24px;line-height:1.6;">
<h2 style="color:#dc2626;">cTrader OAuth 授权失败</h2>
<p>{err_msg}</p>
<p style="color:#64748b;font-size:14px;">请检查 cTrader 应用后台的 Redirect URI 是否与当前地址完全一致，或返回 LifeHub 设置页重试。</p>
<p><a href="/" style="color:#d97706;">返回 LifeHub</a></p>
</body></html>""",
        )

    try:
        callback_url = str(request.url.replace(query=""))
        saved_redirect = (get_all_settings().get("ctrader_oauth_redirect_uri") or "").strip() or callback_url
        res = await exchange_authorization_code(code_or_url=code, redirect_uri=saved_redirect)
        await market_service.on_settings_updated()
        exp_at = _html.escape(str(res.get("expires_at") or ""))
        return HTMLResponse(
            content=f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>cTrader 授权成功</title></head>
<body style="font-family:system-ui,sans-serif;max-width:560px;margin:60px auto;padding:24px;line-height:1.6;">
<h2 style="color:#059669;">cTrader OAuth 授权成功</h2>
<p>已成功保存 Access Token 与 Refresh Token，到期前系统将自动为您续期。</p>
<p>当前有效期至：<strong>{exp_at}</strong></p>
<p style="color:#64748b;font-size:14px;">您可以关闭此页面并回到 LifeHub 设置页刷新查看。</p>
<p><a href="/" style="color:#d97706;">返回 LifeHub</a></p>
</body></html>""",
        )
    except Exception as exc:
        err_msg = _html.escape(str(exc).strip() or repr(exc))
        return HTMLResponse(
            status_code=400,
            content=f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>cTrader Token 换取失败</title></head>
<body style="font-family:system-ui,sans-serif;max-width:560px;margin:60px auto;padding:24px;line-height:1.6;">
<h2 style="color:#dc2626;">Token 换取失败</h2>
<p>{err_msg}</p>
<p><a href="/" style="color:#d97706;">返回 LifeHub</a></p>
</body></html>""",
        )


@app.get("/api/ctrader/market/status")
def api_ctrader_market_status() -> Dict[str, Any]:
    return market_service.get_detailed_status()


@app.get("/api/ctrader/market/ticks")
def api_ctrader_market_ticks(symbol: str = "", limit: int = Query(50, ge=1, le=300)) -> Dict[str, Any]:
    return {
        "symbol": symbol.upper().strip() or "ALL",
        "ticks": market_service.get_recent_ticks(symbol=symbol, limit=limit),
        "status": market_service.get_detailed_status(),
    }


@app.post("/api/ctrader/market/start")
async def api_ctrader_market_start(payload: Optional[CTraderMarketActionRequest] = None) -> Dict[str, Any]:
    updates: Dict[str, str] = {"ctrader_market_enabled": "1"}
    if payload and payload.symbols is not None and payload.symbols.strip():
        updates["ctrader_market_symbols"] = payload.symbols.strip()
    update_settings(updates)
    await market_service.restart()
    return {"ok": True, "status": market_service.get_detailed_status()}


@app.post("/api/ctrader/market/stop")
async def api_ctrader_market_stop() -> Dict[str, Any]:
    update_settings({"ctrader_market_enabled": "0"})
    await market_service.stop()
    return {"ok": True, "status": market_service.get_detailed_status()}


@app.post("/api/ctrader/market/restart")
async def api_ctrader_market_restart() -> Dict[str, Any]:
    update_settings({"ctrader_market_enabled": "1"})
    await market_service.restart()
    return {"ok": True, "status": market_service.get_detailed_status()}


# ---------------- Public / Token-Protected Market Feed APIs (gold.36xt.com compat) ----------------


@app.get("/status")
def market_public_status(request: Request) -> Dict[str, Any]:
    if not _is_market_authorized(request.headers, request.query_params, request.cookies, getattr(request.state, "auth_user", None)):
        raise HTTPException(status_code=401, detail="访问实时行情接口需要有效的 Token")
    return market_service.get_public_status()


@app.get("/quotes")
def market_public_quotes(request: Request) -> Dict[str, Any]:
    if not _is_market_authorized(request.headers, request.query_params, request.cookies, getattr(request.state, "auth_user", None)):
        raise HTTPException(status_code=401, detail="访问实时行情接口需要有效的 Token")
    return market_service.get_all_quotes()


@app.get("/quote/{symbol}")
def market_public_single_quote(symbol: str, request: Request) -> Dict[str, Any]:
    if not _is_market_authorized(request.headers, request.query_params, request.cookies, getattr(request.state, "auth_user", None)):
        raise HTTPException(status_code=401, detail="访问实时行情接口需要有效的 Token")
    res = market_service.get_single_quote(symbol)
    if res is None:
        raise HTTPException(status_code=404, detail=f"Symbol '{symbol.upper().strip()}' not found in memory cache.")
    return res


@app.websocket("/ws")
async def market_ws_all(ws: WebSocket) -> None:
    if not _is_market_authorized(ws.headers, ws.query_params, ws.cookies):
        await ws.close(code=1008, reason="Unauthorized")
        return
    await ws.accept()
    market_service.bind_loop(asyncio.get_running_loop())
    market_service.all_subscribers.add(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        market_service.all_subscribers.discard(ws)


@app.websocket("/ws/{symbol}")
async def market_ws_symbol(ws: WebSocket, symbol: str) -> None:
    if not _is_market_authorized(ws.headers, ws.query_params, ws.cookies):
        await ws.close(code=1008, reason="Unauthorized")
        return
    sym = symbol.upper().strip()
    await ws.accept()
    market_service.bind_loop(asyncio.get_running_loop())
    subs = market_service.symbol_subscribers.setdefault(sym, set())
    subs.add(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        subs.discard(ws)


# ---------------- Phone Numbers (手机号码管理) ----------------


def _calc_next_keep_alive(last_date: str, cycle_days: int) -> str:
    if cycle_days <= 0:
        return ""
    try:
        base = datetime.strptime(last_date[:10], "%Y-%m-%d") if last_date else datetime.now()
    except ValueError:
        base = datetime.now()
    return (base + timedelta(days=cycle_days)).strftime("%Y-%m-%d")


def _phone_days_left(next_date_str: str) -> Optional[int]:
    if not next_date_str:
        return None
    try:
        target = datetime.strptime(next_date_str[:10], "%Y-%m-%d").date()
        return (target - datetime.now().date()).days
    except ValueError:
        return None


def _sync_phone_keep_alive_conn(conn: Any, override_within_days: Optional[int] = None) -> List[Dict[str, Any]]:
    ts = now_iso()
    alerts: List[Dict[str, Any]] = []
    rows = conn.execute("SELECT * FROM phone_numbers WHERE status IN ('active', 'standby')").fetchall()
    for r in rows:
        p = _row_to_dict(r)
        next_ka = p.get("next_keep_alive_date") or ""
        days_left = _phone_days_left(next_ka)
        threshold = (
            override_within_days
            if override_within_days is not None
            else int(p.get("remind_before_days") if p.get("remind_before_days") is not None else 7)
        )
        if next_ka and days_left is not None and days_left <= threshold:
            already_notified = (p.get("keep_alive_notified_date") or "").strip() == next_ka
            if not already_notified or override_within_days is not None:
                conn.execute(
                    "UPDATE phone_numbers SET keep_alive_notified_date = ?, updated_at = ? WHERE id = ?",
                    (next_ka, ts, p["id"]),
                )
                alerts.append(
                    {
                        "phone_id": p["id"],
                        "title": f"手机保号充值提醒：{p['label']}（{p['country_region']}）",
                        "body": f"号码：{p['phone_number']} | 截止日：{next_ka}（提前{threshold}天提醒）| 规则：{p.get('keep_alive_rule') or '按期充值或活跃保号'}",
                        "next_keep_alive_date": next_ka,
                    }
                )
    return alerts


async def _push_phone_keep_alive_alerts(alerts: List[Dict[str, Any]], prefix: str = "📱 保号提前提醒：") -> None:
    if not alerts:
        return
    settings = get_all_settings()
    if not has_any_push_channel(settings):
        return
    for item in alerts:
        await send_bark_push(
            title=f"{prefix}{item['title']}",
            body=item["body"],
            settings=settings,
            priority="high",
            source="phone_keep_alive",
        )


def _validate_parent_phone(conn: Any, parent_phone_id: Optional[int], current_phone_id: Optional[int] = None) -> Optional[int]:
    if parent_phone_id is None:
        return None
    if current_phone_id is not None and parent_phone_id == current_phone_id:
        raise HTTPException(status_code=400, detail="不能将号码设为自己的副卡")
    parent_row = conn.execute(
        "SELECT id, parent_phone_id FROM phone_numbers WHERE id = ?",
        (parent_phone_id,),
    ).fetchone()
    if not parent_row:
        raise HTTPException(status_code=404, detail="所选归属主号不存在")
    if parent_row["parent_phone_id"] is not None:
        raise HTTPException(status_code=400, detail="所选号码本身是副卡，请选择主卡作为归属主号")
    if current_phone_id is not None:
        has_children = conn.execute(
            "SELECT 1 FROM phone_numbers WHERE parent_phone_id = ? LIMIT 1",
            (current_phone_id,),
        ).fetchone()
        if has_children:
            raise HTTPException(status_code=400, detail="该主卡名下已挂有副卡，请先移除副卡关联再修改")
    return parent_phone_id


@app.get("/api/phone-numbers")
async def list_phone_numbers() -> Dict[str, Any]:
    with get_conn() as conn:
        alerts = _sync_phone_keep_alive_conn(conn)
        rows = conn.execute(
            "SELECT * FROM phone_numbers ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'standby' THEN 1 WHEN 'paused' THEN 2 ELSE 3 END, id DESC"
        ).fetchall()
        items = []
        for r in rows:
            d = _row_to_dict(r)
            d["monthly_fee_cny"] = round(float(d.get("monthly_fee") or 0) * float(d.get("cny_rate") or 1.0), 2)
            d["keep_alive_days_left"] = _phone_days_left(d.get("next_keep_alive_date") or "")
            d["remind_before_days"] = int(d.get("remind_before_days") if d.get("remind_before_days") is not None else 7)
            items.append(d)

    by_id = {p["id"]: p for p in items}
    children_map: Dict[int, List[Dict[str, Any]]] = {}
    for p in items:
        pid = p.get("parent_phone_id")
        if pid and pid in by_id:
            parent = by_id[pid]
            p["parent_label"] = parent["label"]
            p["parent_number"] = parent["phone_number"]
            children_map.setdefault(pid, []).append(
                {
                    "id": p["id"],
                    "label": p["label"],
                    "phone_number": p["phone_number"],
                    "status": p["status"],
                    "monthly_fee_cny": p["monthly_fee_cny"],
                    "sim_type": p["sim_type"],
                    "device_slot": p.get("device_slot") or "",
                }
            )
        else:
            p["parent_phone_id"] = None
            p["parent_label"] = ""
            p["parent_number"] = ""

    for p in items:
        subs = children_map.get(p["id"], [])
        p["sub_cards"] = subs
        p["sub_cards_count"] = len(subs)

    if alerts:
        await _push_phone_keep_alive_alerts(alerts)

    active_items = [p for p in items if p["status"] in ("active", "standby")]
    monthly_cny_total = round(sum(p["monthly_fee_cny"] for p in active_items), 2)
    extra_cny_total = round(sum(float(p.get("extra_comm_cost") or 0) * float(p.get("cny_rate") or 1.0) for p in active_items), 2)
    urgent_keep_alive = [
        p for p in active_items
        if p["keep_alive_days_left"] is not None and p["keep_alive_days_left"] <= p["remind_before_days"]
    ]
    sub_card_count = sum(1 for p in items if p.get("parent_phone_id"))

    return {
        "items": items,
        "summary": {
            "total_count": len(items),
            "active_count": len(active_items),
            "sub_card_count": sub_card_count,
            "monthly_cny_total": monthly_cny_total,
            "annual_cny_total": round(monthly_cny_total * 12, 2),
            "extra_cny_total": extra_cny_total,
            "urgent_keep_alive_count": len(urgent_keep_alive),
        },
    }


@app.post("/api/phone-numbers")
async def create_phone_number(payload: PhoneNumberCreate) -> Dict[str, Any]:
    ts = now_iso()
    last_ka = payload.last_keep_alive_date.strip()
    if payload.keep_alive_cycle_days > 0 and not last_ka:
        last_ka = datetime.now().strftime("%Y-%m-%d")
    next_ka = payload.next_keep_alive_date.strip() or _calc_next_keep_alive(last_ka, payload.keep_alive_cycle_days)

    with get_conn() as conn:
        parent_id = _validate_parent_phone(conn, payload.parent_phone_id)
        cur = conn.execute(
            """INSERT INTO phone_numbers
            (label, phone_number, country_region, carrier, sim_type, device_slot, monthly_fee, currency, cny_rate, balance, extra_comm_cost, total_comm_spent, billing_day, keep_alive_rule, keep_alive_cycle_days, remind_before_days, last_keep_alive_date, next_keep_alive_date, expiry_date, bound_services, status, parent_phone_id, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                payload.label.strip(),
                payload.phone_number.strip(),
                payload.country_region.strip(),
                payload.carrier.strip(),
                payload.sim_type,
                payload.device_slot.strip(),
                round(payload.monthly_fee, 2),
                payload.currency.strip().upper() or "CNY",
                round(payload.cny_rate, 4),
                round(payload.balance, 2),
                round(payload.extra_comm_cost, 2),
                round(payload.total_comm_spent, 2),
                payload.billing_day,
                payload.keep_alive_rule.strip(),
                payload.keep_alive_cycle_days,
                payload.remind_before_days,
                last_ka,
                next_ka,
                payload.expiry_date.strip(),
                payload.bound_services.strip(),
                payload.status,
                parent_id,
                payload.notes.strip(),
                ts,
                ts,
            ),
        )
        alerts = _sync_phone_keep_alive_conn(conn)
        d = _row_to_dict(conn.execute("SELECT * FROM phone_numbers WHERE id = ?", (cur.lastrowid,)).fetchone())
        d["monthly_fee_cny"] = round(float(d["monthly_fee"]) * float(d["cny_rate"]), 2)
        d["keep_alive_days_left"] = _phone_days_left(d.get("next_keep_alive_date") or "")
    if alerts:
        await _push_phone_keep_alive_alerts(alerts)
    return d


@app.patch("/api/phone-numbers/{phone_id}")
async def update_phone_number(phone_id: int, payload: PhoneNumberUpdate) -> Dict[str, Any]:
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail="无更新字段")

    with get_conn() as conn:
        existing_row = conn.execute("SELECT * FROM phone_numbers WHERE id = ?", (phone_id,)).fetchone()
        if not existing_row:
            raise HTTPException(status_code=404, detail="号码记录不存在")
        existing = _row_to_dict(existing_row)

        if "parent_phone_id" in updates:
            updates["parent_phone_id"] = _validate_parent_phone(conn, updates["parent_phone_id"], current_phone_id=phone_id)

        if (
            ("keep_alive_cycle_days" in updates or "last_keep_alive_date" in updates)
            and "next_keep_alive_date" not in updates
        ):
            cycle = int(updates.get("keep_alive_cycle_days", existing["keep_alive_cycle_days"]))
            last_d = str(updates.get("last_keep_alive_date", existing["last_keep_alive_date"]))
            updates["next_keep_alive_date"] = _calc_next_keep_alive(last_d, cycle)

        if "next_keep_alive_date" in updates and updates["next_keep_alive_date"] != existing.get("next_keep_alive_date"):
            updates["keep_alive_notified_date"] = ""

        updates["updated_at"] = now_iso()
        sets = ", ".join(f"{k} = ?" for k in updates.keys())
        params = list(updates.values()) + [phone_id]
        conn.execute(f"UPDATE phone_numbers SET {sets} WHERE id = ?", params)
        alerts = _sync_phone_keep_alive_conn(conn)

        d = _row_to_dict(conn.execute("SELECT * FROM phone_numbers WHERE id = ?", (phone_id,)).fetchone())
        d["monthly_fee_cny"] = round(float(d["monthly_fee"]) * float(d["cny_rate"]), 2)
        d["keep_alive_days_left"] = _phone_days_left(d.get("next_keep_alive_date") or "")
    if alerts:
        await _push_phone_keep_alive_alerts(alerts)
    return d


@app.delete("/api/phone-numbers/{phone_id}")
def delete_phone_number(phone_id: int) -> Dict[str, bool]:
    with get_conn() as conn:
        conn.execute("UPDATE phone_numbers SET parent_phone_id = NULL WHERE parent_phone_id = ?", (phone_id,))
        cur = conn.execute("DELETE FROM phone_numbers WHERE id = ?", (phone_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="号码记录不存在")
        return {"deleted": True}


@app.post("/api/phone-numbers/{phone_id}/keep-alive")
def keep_alive_phone(phone_id: int) -> Dict[str, Any]:
    today = datetime.now().strftime("%Y-%m-%d")
    ts = now_iso()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM phone_numbers WHERE id = ?", (phone_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="号码记录不存在")
        p = _row_to_dict(row)
        cycle = int(p.get("keep_alive_cycle_days") or 0)
        next_date = _calc_next_keep_alive(today, cycle) if cycle > 0 else p.get("next_keep_alive_date", "")
        conn.execute(
            "UPDATE phone_numbers SET last_keep_alive_date = ?, next_keep_alive_date = ?, keep_alive_notified_date = '', updated_at = ? WHERE id = ?",
            (today, next_date, ts, phone_id),
        )
        d = _row_to_dict(conn.execute("SELECT * FROM phone_numbers WHERE id = ?", (phone_id,)).fetchone())
        d["monthly_fee_cny"] = round(float(d["monthly_fee"]) * float(d["cny_rate"]), 2)
        d["keep_alive_days_left"] = _phone_days_left(d.get("next_keep_alive_date") or "")
        return d


@app.post("/api/phone-numbers/{phone_id}/record-cost")
def record_phone_cost(phone_id: int, payload: PhoneCommRecordRequest) -> Dict[str, Any]:
    ts = now_iso()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM phone_numbers WHERE id = ?", (phone_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="号码记录不存在")
        p = _row_to_dict(row)
        amt = round(float(payload.amount), 2)
        bal = float(p.get("balance") or 0)
        extra = float(p.get("extra_comm_cost") or 0)
        spent = float(p.get("total_comm_spent") or 0)

        if payload.kind == "topup":
            bal = round(bal + amt, 2)
            spent = round(spent + amt, 2)
        elif payload.kind == "monthly_fee":
            bal = round(bal - amt, 2)
            spent = round(spent + amt, 2)
        else:
            extra = round(extra + amt, 2)
            spent = round(spent + amt, 2)

        conn.execute(
            "UPDATE phone_numbers SET balance = ?, extra_comm_cost = ?, total_comm_spent = ?, updated_at = ? WHERE id = ?",
            (bal, extra, spent, ts, phone_id),
        )

        if payload.mark_keep_alive:
            today = datetime.now().strftime("%Y-%m-%d")
            cycle = int(p.get("keep_alive_cycle_days") or 0)
            next_date = _calc_next_keep_alive(today, cycle) if cycle > 0 else p.get("next_keep_alive_date", "")
            conn.execute(
                "UPDATE phone_numbers SET last_keep_alive_date = ?, next_keep_alive_date = ?, keep_alive_notified_date = '', updated_at = ? WHERE id = ?",
                (today, next_date, ts, phone_id),
            )

        updated_phone = _row_to_dict(conn.execute("SELECT * FROM phone_numbers WHERE id = ?", (phone_id,)).fetchone())
        updated_phone["monthly_fee_cny"] = round(float(updated_phone["monthly_fee"]) * float(updated_phone["cny_rate"]), 2)
        updated_phone["keep_alive_days_left"] = _phone_days_left(updated_phone.get("next_keep_alive_date") or "")
        return {"phone": updated_phone}


@app.post("/api/phone-numbers/sync-reminders")
async def sync_phone_reminders(within_days: Optional[int] = Query(None, ge=1, le=180)) -> Dict[str, Any]:
    with get_conn() as conn:
        alerts = _sync_phone_keep_alive_conn(conn, override_within_days=within_days)
    if alerts:
        await _push_phone_keep_alive_alerts(alerts)
    return {"created_count": len(alerts), "reminders": alerts}


# ---------------- Settings ----------------


@app.get("/api/settings")
def get_settings_endpoint() -> Dict[str, str]:
    settings = get_all_settings()
    settings.pop("app_api_token_hash", None)
    return settings


@app.put("/api/settings")
async def update_settings_endpoint(payload: SettingsUpdateRequest) -> Dict[str, str]:
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    saved = update_settings(updates)
    if any(k.startswith("ctrader_") for k in updates):
        await market_service.on_settings_updated()
    saved.pop("app_api_token_hash", None)
    return saved


@app.post("/api/settings/test-proxy")
async def test_proxy_endpoint() -> Dict[str, Any]:
    return await test_proxy_connection(get_all_settings())


@app.post("/api/settings/test-bark")
async def test_bark_endpoint() -> Dict[str, Any]:
    settings = get_all_settings()
    return await send_bark_push(
        title="LifeHub 推送测试",
        body="恭喜！你的 cTrader 交易报告、系统更新与保号通知现在都会通过已配置的推送通道发送到手机。",
        settings=settings,
        priority="high",
        force=True,
        source="bark_test",
        huawei_test_message=True,
    )


@app.post("/api/settings/harmony/rotate-token")
def rotate_harmony_token() -> Dict[str, Any]:
    token = secrets.token_urlsafe(32)
    saved = update_settings({"app_api_token": token})
    return {"ok": True, "app_api_token": saved.get("app_api_token") or token}


# ---------------- HarmonyOS app (Bearer app token or website session) ----------------


@app.post("/api/app/device")
def app_register_device(payload: AppDeviceRegister) -> Dict[str, Any]:
    from .services.app_notify_service import upsert_device

    try:
        device_id = upsert_device(payload.push_token, payload.device_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "device_id": device_id}


@app.get("/api/app/inbox")
def app_inbox(limit: int = Query(100, ge=1, le=500)) -> Dict[str, Any]:
    from .services.app_notify_service import list_inbox

    return {"items": list_inbox(limit)}


@app.get("/api/app/gold")
def app_gold() -> Dict[str, Any]:
    book = list_ctrader_deals(limit=5000)
    trades = book.get("trades") or []
    open_deals = [item for item in trades if item.get("status") in ("open", "partial")]
    return {
        "market": market_service.get_detailed_status(),
        "open_deals": open_deals,
        "deals": book,
    }


@app.post("/api/app/test-push")
async def app_test_push() -> Dict[str, Any]:
    settings = get_all_settings()
    return await send_bark_push(
        title="LifeHub 鸿蒙推送测试",
        body="这是一条鸿蒙 App 测试通知。已开启的 Bark 会同时收到；华为 Push Kit 以测试消息发送，不占用资讯营销每日配额。",
        settings=settings,
        priority="high",
        group="LifeHub",
        force=settings.get("bark_enabled", "0") == "1",
        source="test",
        huawei_test_message=True,
        force_huawei=True,
    )


@app.post("/api/settings/reset-data")
def reset_data_endpoint(reseed: bool = Query(False)) -> Dict[str, Any]:
    reset_all_data(reseed=reseed)
    return {"ok": True, "reseeded": reseed}


# ---------------- HSBC US-stock grid ----------------


def _hsbc_oauth_html(title: str, heading: str, body: str, ok: bool) -> HTMLResponse:
    import html as _html

    color = "#059669" if ok else "#dc2626"
    return HTMLResponse(
        status_code=200 if ok else 400,
        content=f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>{_html.escape(title)}</title></head>
<body style="font-family:system-ui,sans-serif;max-width:560px;margin:60px auto;padding:24px;line-height:1.6;">
<h2 style="color:{color};">{_html.escape(heading)}</h2>
<p>{body}</p>
<p><a href="/?hsbc_gmail={'connected' if ok else 'error'}" style="color:#4f46e5;">返回汇丰美股网格</a></p>
</body></html>""",
    )


@app.get("/api/hsbc/dashboard")
async def api_hsbc_dashboard(symbol: str = Query("")) -> Dict[str, Any]:
    return await build_dashboard(refresh_quotes=True, symbol=symbol)


@app.get("/api/hsbc/status")
def api_hsbc_status() -> Dict[str, Any]:
    from .services.hsbc_sync_service import get_module_status

    return get_module_status()


@app.get("/api/hsbc/gmail/oauth/connect")
def api_hsbc_gmail_oauth_connect() -> Dict[str, Any]:
    try:
        url = build_google_authorize_url()
        return {"ok": True, "url": url, "configured": True}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/hsbc/gmail/oauth/callback", response_class=HTMLResponse)
async def api_hsbc_gmail_oauth_callback(
    code: str = Query(""),
    state: str = Query(""),
    error: str = Query(""),
    error_description: str = Query(""),
) -> HTMLResponse:
    import html as _html

    if error or not code:
        err_msg = _html.escape(error_description or error or "未收到 Google 返回的授权 code")
        return _hsbc_oauth_html("Gmail 授权失败", "Gmail 授权失败", err_msg, False)
    if not consume_oauth_state(state):
        return _hsbc_oauth_html("Gmail 授权失败", "Gmail 授权失败", "授权状态无效或已过期，请回到页面重新连接。", False)
    try:
        res = await exchange_gmail_authorization_code(code)
        email = _html.escape(str(res.get("email") or ""))
        return _hsbc_oauth_html(
            "Gmail 授权成功",
            "Gmail 授权成功",
            f"已连接只读 Gmail：<strong>{email or '已授权账号'}</strong>。现在可以同步汇丰成交通知。",
            True,
        )
    except Exception as exc:
        return _hsbc_oauth_html("Gmail Token 换取失败", "Token 换取失败", _html.escape(str(exc)), False)


@app.post("/api/hsbc/gmail/oauth/disconnect")
def api_hsbc_gmail_oauth_disconnect() -> Dict[str, Any]:
    disconnect_gmail()
    return {"ok": True, "connected": False}


@app.get("/api/hsbc/gmail/imap")
def api_hsbc_gmail_imap_status() -> Dict[str, Any]:
    return get_imap_status()


@app.post("/api/hsbc/gmail/imap")
def api_hsbc_gmail_imap_save(payload: HsbcImapSaveRequest) -> Dict[str, Any]:
    try:
        status = save_imap_credentials(payload.email, payload.app_password)
        return {"ok": True, **status}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/hsbc/gmail/imap/test")
async def api_hsbc_gmail_imap_test(payload: Optional[HsbcImapTestRequest] = None) -> Dict[str, Any]:
    req = payload or HsbcImapTestRequest()
    result = await test_imap_connection_async(req.email, req.app_password)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message") or "Gmail IMAP 连接失败")
    return result


@app.post("/api/hsbc/gmail/imap/disconnect")
def api_hsbc_gmail_imap_disconnect() -> Dict[str, Any]:
    status = clear_imap_credentials()
    return {"ok": True, **status}


@app.post("/api/hsbc/sync")
async def api_hsbc_sync(payload: Optional[HsbcSyncRequest] = None) -> Dict[str, Any]:
    req = payload or HsbcSyncRequest()
    try:
        dashboard = await sync_hsbc_emails(trigger="manual")
        if req.push:
            dashboard["bark"] = await send_hsbc_bark_notification(
                dashboard,
                new_fills=dashboard.get("new_fills") or [],
                test=False,
                force=False,
            )
        return dashboard
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc).strip() or repr(exc)) from exc


@app.put("/api/hsbc/grid-settings")
def api_hsbc_grid_settings(payload: HsbcGridSettingUpdate) -> Dict[str, Any]:
    try:
        saved = upsert_grid_setting(payload.symbol, payload.step, payload.shares_per_level, payload.active)
        return {"ok": True, "setting": saved}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/hsbc/bark-daily")
def api_hsbc_bark_daily(payload: HsbcBarkToggleRequest) -> Dict[str, Any]:
    return set_bark_daily_enabled(payload.enabled)


@app.post("/api/hsbc/bark/test")
async def api_hsbc_bark_test() -> Dict[str, Any]:
    dashboard = await build_dashboard(refresh_quotes=True)
    return await send_hsbc_bark_notification(dashboard, new_fills=[], test=True, force=True)


@app.get("/api/hsbc/oauth/config")
def api_hsbc_oauth_config() -> Dict[str, Any]:
    return {"configured": google_oauth_configured(), "imap": get_imap_status()}


# Mount built frontend if present
FRONTEND_DIST = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "frontend", "dist")
if os.path.isdir(FRONTEND_DIST):
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
