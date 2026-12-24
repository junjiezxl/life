from typing import Literal, Optional
from pydantic import BaseModel, Field


class SettingsUpdateRequest(BaseModel):
    bark_enabled: Optional[str] = None
    bark_server_url: Optional[str] = None
    bark_device_key: Optional[str] = None
    bark_group: Optional[str] = None
    bark_sound: Optional[str] = None
    bark_push_on_update: Optional[str] = None
    extra_push_enabled: Optional[str] = None
    extra_push_urls: Optional[str] = None
    global_proxy_url: Optional[str] = None
    global_proxy_enabled: Optional[str] = None
    ctrader_oauth_use_proxy: Optional[str] = None
    bark_use_proxy: Optional[str] = None
    app_api_token: Optional[str] = None
    huawei_push_enabled: Optional[str] = None
    huawei_project_id: Optional[str] = None
    huawei_client_id: Optional[str] = None
    huawei_key_id: Optional[str] = None
    huawei_client_secret: Optional[str] = None
    huawei_message_category: Optional[str] = None
    huawei_use_proxy: Optional[str] = None
    ctrader_client_id: Optional[str] = None
    ctrader_client_secret: Optional[str] = None
    ctrader_access_token: Optional[str] = None
    ctrader_refresh_token: Optional[str] = None
    ctrader_token_expires_at: Optional[str] = None
    ctrader_auto_refresh_enabled: Optional[str] = None
    ctrader_oauth_redirect_uri: Optional[str] = None
    ctrader_account_id: Optional[str] = None
    ctrader_environment: Optional[str] = None
    ctrader_auto_sync_enabled: Optional[str] = None
    ctrader_sync_interval_sec: Optional[str] = None
    ctrader_bark_push_enabled: Optional[str] = None
    ctrader_daily_summary_enabled: Optional[str] = None
    ctrader_daily_summary_delay_min: Optional[str] = None
    ctrader_daily_summary_fixed_time: Optional[str] = None
    ctrader_daily_summary_skip_empty: Optional[str] = None
    ctrader_market_enabled: Optional[str] = None
    ctrader_market_symbols: Optional[str] = None
    ctrader_market_api_token: Optional[str] = None


class CTraderDailySummaryRequest(BaseModel):
    session_date: str = ""
    account_id: str = ""
    push_notify: bool = True
    sync_first: bool = False


class CTraderSyncRequest(BaseModel):
    mode: Literal["incremental", "range"] = "incremental"
    days: int = Field(default=7, ge=1, le=3650)
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    overlap_seconds: int = Field(default=3, ge=0, le=300)
    push_new: Optional[bool] = None
    background: bool = False


class CTraderMarketActionRequest(BaseModel):
    symbols: Optional[str] = None


class CTraderOAuthExchangeRequest(BaseModel):
    code_or_url: str = Field(..., min_length=1, max_length=2000)
    redirect_uri: str = ""


class CTraderOAuthRefreshRequest(BaseModel):
    refresh_token: Optional[str] = None


class PhoneNumberCreate(BaseModel):
    label: str = Field(..., min_length=1, max_length=120)
    phone_number: str = Field(..., min_length=3, max_length=60)
    country_region: str = "中国大陆 (+86)"
    carrier: str = ""
    sim_type: str = "physical"  # physical | esim | virtual
    device_slot: str = ""
    monthly_fee: float = Field(0.0, ge=0)
    currency: str = "CNY"
    cny_rate: float = Field(1.0, gt=0)
    balance: float = 0.0
    extra_comm_cost: float = Field(0.0, ge=0)
    total_comm_spent: float = Field(0.0, ge=0)
    billing_day: int = Field(1, ge=1, le=31)
    keep_alive_rule: str = ""
    keep_alive_cycle_days: int = Field(0, ge=0, le=3650)
    remind_before_days: int = Field(7, ge=0, le=180)
    last_keep_alive_date: str = ""
    next_keep_alive_date: str = ""
    expiry_date: str = ""
    bound_services: str = ""
    status: str = "active"  # active | standby | paused | cancelled
    parent_phone_id: Optional[int] = None
    notes: str = ""


class PhoneNumberUpdate(BaseModel):
    label: Optional[str] = None
    phone_number: Optional[str] = None
    country_region: Optional[str] = None
    carrier: Optional[str] = None
    sim_type: Optional[str] = None
    device_slot: Optional[str] = None
    monthly_fee: Optional[float] = None
    currency: Optional[str] = None
    cny_rate: Optional[float] = None
    balance: Optional[float] = None
    extra_comm_cost: Optional[float] = None
    total_comm_spent: Optional[float] = None
    billing_day: Optional[int] = None
    keep_alive_rule: Optional[str] = None
    keep_alive_cycle_days: Optional[int] = None
    remind_before_days: Optional[int] = None
    last_keep_alive_date: Optional[str] = None
    next_keep_alive_date: Optional[str] = None
    expiry_date: Optional[str] = None
    bound_services: Optional[str] = None
    status: Optional[str] = None
    parent_phone_id: Optional[int] = None
    notes: Optional[str] = None


class PhoneCommRecordRequest(BaseModel):
    kind: str = "topup"  # topup | monthly_fee | extra_cost
    amount: float = Field(..., gt=0)
    description: str = ""
    mark_keep_alive: bool = False


class AppDeviceRegister(BaseModel):
    push_token: str = Field(..., min_length=1, max_length=4096)
    device_name: str = Field("", max_length=120)


class AuthSetupRequest(BaseModel):
    username: str = Field("admin", min_length=1, max_length=64)
    password: str = Field(..., min_length=6, max_length=128)


class AuthLoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)
    remember_me: bool = True


class AuthChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: Optional[str] = Field(None, max_length=128)
    new_username: Optional[str] = Field(None, max_length=64)


class HsbcGridSettingUpdate(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=12)
    step: float = Field(..., gt=0)
    shares_per_level: float = Field(1.0, gt=0)
    active: bool = True


class HsbcBarkToggleRequest(BaseModel):
    enabled: bool = True


class HsbcSyncRequest(BaseModel):
    push: bool = False


class HsbcImapSaveRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    app_password: str = Field("", max_length=64)


class HsbcImapTestRequest(BaseModel):
    email: str = Field("", max_length=254)
    app_password: str = Field("", max_length=64)
