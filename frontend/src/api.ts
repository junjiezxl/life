import type {
  AppSettings,
  AuthStatus,
  CTraderDailySummaryReport,
  CTraderDailySummarySendResponse,
  CTraderDealsResponse,
  CTraderMarketStatus,
  CTraderRecentTicksResponse,
  CTraderSyncResponse,
  CTraderSyncStatus,
  HealthResponse,
  HsbcDashboard,
  HsbcGridSetting,
  HsbcImapStatus,
  HsbcModuleStatus,
  PhoneNumber,
  PhoneNumbersResponse,
} from './types';

let unauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(handler: (() => void) | null) {
  unauthorizedHandler = handler;
}

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', ...(options?.headers || {}) },
    ...options,
  });
  if (!resp.ok) {
    if (resp.status === 401 && !url.startsWith('/api/auth/')) {
      unauthorizedHandler?.();
    }
    let msg = `请求失败 (${resp.status})`;
    try {
      const data = await resp.json();
      msg = data.detail || data.message || msg;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return resp.json();
}

export const api = {
  getHealth: () => request<HealthResponse>('/api/health'),

  // Auth
  getAuthStatus: () => request<AuthStatus>('/api/auth/status'),
  setupAuth: (username: string, password: string) =>
    request<{ ok: boolean; username: string; expires_at: string }>('/api/auth/setup', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  login: (username: string, password: string, rememberMe = true) =>
    request<{ ok: boolean; username: string; expires_at: string }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password, remember_me: rememberMe }),
    }),
  logout: () => request<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),
  logoutAll: (includeCurrent = false) =>
    request<{ ok: boolean; revoked_count: number }>(`/api/auth/logout-all?include_current=${includeCurrent}`, {
      method: 'POST',
    }),
  changePassword: (payload: { current_password: string; new_password?: string; new_username?: string }) =>
    request<{ ok: boolean; username: string; revoked_other_sessions: number }>('/api/auth/change-password', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // Phone Numbers
  listPhoneNumbers: () => request<PhoneNumbersResponse>('/api/phone-numbers'),
  createPhoneNumber: (payload: Partial<PhoneNumber>) =>
    request<PhoneNumber>('/api/phone-numbers', { method: 'POST', body: JSON.stringify(payload) }),
  updatePhoneNumber: (id: number, payload: Partial<PhoneNumber>) =>
    request<PhoneNumber>(`/api/phone-numbers/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  deletePhoneNumber: (id: number) => request<{ deleted: boolean }>(`/api/phone-numbers/${id}`, { method: 'DELETE' }),
  keepAlivePhone: (id: number) => request<PhoneNumber>(`/api/phone-numbers/${id}/keep-alive`, { method: 'POST' }),
  recordPhoneCost: (
    id: number,
    payload: {
      kind: 'topup' | 'monthly_fee' | 'extra_cost';
      amount: number;
      description: string;
      mark_keep_alive?: boolean;
    },
  ) =>
    request<{ phone: PhoneNumber }>(`/api/phone-numbers/${id}/record-cost`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  syncPhoneReminders: (withinDays?: number) =>
    request<{ created_count: number; reminders: Array<{ phone_id: number; title: string; body: string }> }>(
      `/api/phone-numbers/sync-reminders${withinDays ? `?within_days=${withinDays}` : ''}`,
      { method: 'POST' },
    ),

  // Settings & Push
  getSettings: () => request<AppSettings>('/api/settings'),
  updateSettings: (updates: Partial<AppSettings>) =>
    request<AppSettings>('/api/settings', { method: 'PUT', body: JSON.stringify(updates) }),
  testProxy: () => request<{ ok: boolean; message: string }>('/api/settings/test-proxy', { method: 'POST' }),
  testBark: () => request<{ ok: boolean; message: string }>('/api/settings/test-bark', { method: 'POST' }),
  rotateHarmonyToken: () =>
    request<{ ok: boolean; app_api_token: string }>('/api/settings/harmony/rotate-token', { method: 'POST' }),
  testHarmonyPush: () => request<{ ok: boolean; message: string }>('/api/app/test-push', { method: 'POST' }),
  resetData: (reseed = false) =>
    request<{ ok: boolean; reseeded: boolean }>(`/api/settings/reset-data?reseed=${reseed}`, { method: 'POST' }),

  // cTrader Orders, Summary & Market
  getCTraderDeals: (limit = 5000) => request<CTraderDealsResponse>(`/api/ctrader/deals?limit=${limit}`),
  getCTraderSyncStatus: () => request<CTraderSyncStatus>('/api/ctrader/sync/status'),
  syncCTraderDeals: (options?: {
    mode?: 'incremental' | 'range';
    days?: number;
    start_date?: string;
    end_date?: string;
    overlap_seconds?: number;
    push_new?: boolean;
    background?: boolean;
  }) =>
    request<CTraderSyncResponse>('/api/ctrader/sync', {
      method: 'POST',
      body: JSON.stringify({
        mode: options?.mode ?? 'incremental',
        days: options?.days ?? 7,
        start_date: options?.start_date || undefined,
        end_date: options?.end_date || undefined,
        overlap_seconds: options?.overlap_seconds ?? 3,
        push_new: options?.push_new,
        background: options?.background ?? false,
      }),
    }),
  testCTrader: () =>
    request<{ ok: boolean; account_id: string; environment: string; message: string }>('/api/ctrader/test', {
      method: 'POST',
    }),
  getCTraderDailySummary: (sessionDate = '', accountId = '') => {
    const qs = new URLSearchParams();
    if (sessionDate) qs.set('session_date', sessionDate);
    if (accountId) qs.set('account_id', accountId);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request<CTraderDailySummaryReport>(`/api/ctrader/daily-summary${suffix}`);
  },
  sendCTraderDailySummary: (payload?: {
    session_date?: string;
    account_id?: string;
    push_notify?: boolean;
    sync_first?: boolean;
  }) =>
    request<CTraderDailySummarySendResponse>('/api/ctrader/daily-summary/send', {
      method: 'POST',
      body: JSON.stringify(payload || {}),
    }),
  getCTraderAuthorizeUrl: (redirectUri: string, scope: 'accounts' | 'trading' = 'accounts') =>
    request<{ ok: boolean; url: string }>(
      `/api/ctrader/oauth/authorize-url?redirect_uri=${encodeURIComponent(redirectUri)}&scope=${encodeURIComponent(scope)}`,
    ),
  exchangeCTraderCode: (codeOrUrl: string, redirectUri?: string) =>
    request<{ ok: boolean; expires_in: number; expires_at: string; has_refresh_token: boolean; message: string }>(
      '/api/ctrader/oauth/exchange',
      {
        method: 'POST',
        body: JSON.stringify({ code_or_url: codeOrUrl, redirect_uri: redirectUri || '' }),
      },
    ),
  refreshCTraderToken: (refreshToken?: string) =>
    request<{ ok: boolean; already_rotated?: boolean; expires_at?: string; message: string }>(
      '/api/ctrader/oauth/refresh',
      {
        method: 'POST',
        body: JSON.stringify(refreshToken ? { refresh_token: refreshToken } : {}),
      },
    ),
  getCTraderMarketStatus: () => request<CTraderMarketStatus>('/api/ctrader/market/status'),
  getCTraderRecentTicks: (symbol = '', limit = 50) =>
    request<CTraderRecentTicksResponse>(
      `/api/ctrader/market/ticks?symbol=${encodeURIComponent(symbol)}&limit=${limit}`,
    ),
  startCTraderMarket: (symbols?: string) =>
    request<{ ok: boolean; status: CTraderMarketStatus }>('/api/ctrader/market/start', {
      method: 'POST',
      body: JSON.stringify(symbols !== undefined ? { symbols } : {}),
    }),
  stopCTraderMarket: () =>
    request<{ ok: boolean; status: CTraderMarketStatus }>('/api/ctrader/market/stop', { method: 'POST' }),
  restartCTraderMarket: () =>
    request<{ ok: boolean; status: CTraderMarketStatus }>('/api/ctrader/market/restart', { method: 'POST' }),

  // HSBC US-stock grid
  getHsbcDashboard: () => request<HsbcDashboard>('/api/hsbc/dashboard'),
  getHsbcStatus: () => request<HsbcModuleStatus>('/api/hsbc/status'),
  connectHsbcGmail: () => request<{ ok: boolean; url: string }>('/api/hsbc/gmail/oauth/connect'),
  disconnectHsbcGmail: () => request<{ ok: boolean; connected: boolean }>('/api/hsbc/gmail/oauth/disconnect', { method: 'POST' }),
  saveHsbcImap: (payload: { email: string; app_password: string }) =>
    request<HsbcImapStatus & { ok: boolean }>('/api/hsbc/gmail/imap', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  testHsbcImap: (payload?: { email?: string; app_password?: string }) =>
    request<{ ok: boolean; message: string; email?: string; folders?: string[] }>('/api/hsbc/gmail/imap/test', {
      method: 'POST',
      body: JSON.stringify(payload || {}),
    }),
  disconnectHsbcImap: () =>
    request<HsbcImapStatus & { ok: boolean }>('/api/hsbc/gmail/imap/disconnect', { method: 'POST' }),
  syncHsbcTrades: (push = false) =>
    request<HsbcDashboard>('/api/hsbc/sync', { method: 'POST', body: JSON.stringify({ push }) }),
  updateHsbcGridSetting: (payload: { symbol: string; step: number; shares_per_level: number; active: boolean }) =>
    request<{ ok: boolean; setting: HsbcGridSetting }>('/api/hsbc/grid-settings', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  setHsbcBarkDaily: (enabled: boolean) =>
    request<HsbcModuleStatus>('/api/hsbc/bark-daily', { method: 'PUT', body: JSON.stringify({ enabled }) }),
  testHsbcBark: () => request<{ ok: boolean; message?: string; title?: string; body?: string }>('/api/hsbc/bark/test', { method: 'POST' }),
};
