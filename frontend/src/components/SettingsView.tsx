import React, { useEffect, useState } from 'react';
import {
  Activity,
  BellRing,
  CheckCircle2,
  Copy,
  Database,
  ExternalLink,
  Globe,
  KeyRound,
  LogOut,
  Mail,
  RefreshCw,
  Save,
  ShieldCheck,
  Smartphone,
  XCircle,
} from 'lucide-react';
import { api } from '../api';
import type { AppSettings } from '../types';
import { HsbcGmailSettingsCard } from './HsbcGmailSettingsCard';

export type SettingsTabKey = 'ctrader' | 'push' | 'gmail' | 'harmony' | 'proxy' | 'security';

const SETTINGS_TABS: Array<{ key: SettingsTabKey; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { key: 'ctrader', label: 'cTrader', icon: Activity },
  { key: 'push', label: '消息推送', icon: BellRing },
  { key: 'gmail', label: 'Gmail 邮箱', icon: Mail },
  { key: 'harmony', label: '鸿蒙 App', icon: Smartphone },
  { key: 'proxy', label: '全局代理', icon: Globe },
  { key: 'security', label: '账号 & 数据', icon: ShieldCheck },
];

interface Props {
  currentUsername: string;
  initialTab?: SettingsTabKey;
  onUsernameChanged: (username: string) => void;
  onRefreshDashboard: () => void;
  onNotify: (msg: string) => void;
}

export const SettingsView: React.FC<Props> = ({
  currentUsername,
  initialTab = 'ctrader',
  onUsernameChanged,
  onRefreshDashboard,
  onNotify,
}) => {
  const [activeSection, setActiveSection] = useState<SettingsTabKey>(initialTab);
  const [settings, setSettings] = useState<AppSettings>({});
  const [saving, setSaving] = useState(false);
  const [barkTestResult, setBarkTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [harmonyTestResult, setHarmonyTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [harmonyTesting, setHarmonyTesting] = useState(false);
  const [harmonyRotating, setHarmonyRotating] = useState(false);
  const [showHarmonyToken, setShowHarmonyToken] = useState(false);
  const [proxyTestResult, setProxyTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [proxyTesting, setProxyTesting] = useState(false);
  const [ctraderTestResult, setCtraderTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [ctraderOAuthScope, setCtraderOAuthScope] = useState<'accounts' | 'trading'>('accounts');
  const [ctraderOAuthCode, setCtraderOAuthCode] = useState('');
  const [ctraderRefreshing, setCtraderRefreshing] = useState(false);
  const [ctraderExchanging, setCtraderExchanging] = useState(false);

  // Account security state
  const [newUsername, setNewUsername] = useState(currentUsername);
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmNewPassword, setConfirmNewPassword] = useState('');
  const [updatingAuth, setUpdatingAuth] = useState(false);
  const [activeSessions, setActiveSessions] = useState<number>(1);
  const [authFeedback, setAuthFeedback] = useState<{ ok: boolean; message: string } | null>(null);

  useEffect(() => {
    api
      .getSettings()
      .then((data) => {
        const defaultUri =
          typeof window !== 'undefined' ? `${window.location.origin}/api/ctrader/oauth/callback` : '';
        if (!data.ctrader_oauth_redirect_uri && defaultUri) {
          setSettings({ ...data, ctrader_oauth_redirect_uri: defaultUri });
        } else {
          setSettings(data);
        }
      })
      .catch(() => {});
    api.getAuthStatus().then((st) => setActiveSessions(st.active_sessions || 1)).catch(() => {});
  }, []);

  useEffect(() => {
    setNewUsername(currentUsername);
  }, [currentUsername]);

  useEffect(() => {
    setActiveSection(initialTab);
  }, [initialTab]);

  const updateField = (key: string, value: string) => {
    setSettings((prev) => ({ ...prev, [key]: value }));
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      const updated = await api.updateSettings(settings);
      setSettings(updated);
      onNotify('配置已保存');
      onRefreshDashboard();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存失败');
    } finally {
      setSaving(false);
    }
  };

  const handleTestProxy = async () => {
    setProxyTesting(true);
    setProxyTestResult(null);
    try {
      await api.updateSettings(settings);
      const res = await api.testProxy();
      setProxyTestResult(res);
    } catch (err) {
      setProxyTestResult({
        ok: false,
        message: err instanceof Error ? err.message : '代理测试失败',
      });
    } finally {
      setProxyTesting(false);
    }
  };

  const handleTestBark = async () => {
    await api.updateSettings(settings);
    const res = await api.testBark();
    setBarkTestResult(res);
  };

  const handleRotateHarmonyToken = async () => {
    if ((settings.app_api_token || '').trim() && !window.confirm('轮换后，已配对的鸿蒙 App 需要重新粘贴新令牌。继续？')) {
      return;
    }
    setHarmonyRotating(true);
    try {
      const res = await api.rotateHarmonyToken();
      setSettings((prev) => ({ ...prev, app_api_token: res.app_api_token }));
      onNotify('已生成新的配对令牌，请复制到鸿蒙 App');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '生成配对令牌失败');
    } finally {
      setHarmonyRotating(false);
    }
  };

  const handleCopyHarmonyToken = async () => {
    const token = (settings.app_api_token || '').trim();
    if (!token) {
      onNotify('请先生成配对令牌');
      return;
    }
    try {
      await navigator.clipboard.writeText(token);
      onNotify('配对令牌已复制');
    } catch {
      onNotify('复制失败，请在输入框中手动选择');
    }
  };

  const handleTestHarmony = async () => {
    setHarmonyTesting(true);
    setHarmonyTestResult(null);
    try {
      await api.updateSettings(settings);
      const res = await api.testHarmonyPush();
      setHarmonyTestResult(res);
    } catch (err) {
      setHarmonyTestResult({
        ok: false,
        message: err instanceof Error ? err.message : '测试推送失败',
      });
    } finally {
      setHarmonyTesting(false);
    }
  };

  const handleTestCTrader = async () => {
    await api.updateSettings(settings);
    try {
      const res = await api.testCTrader();
      setCtraderTestResult({ ok: res.ok, message: res.message });
    } catch (err) {
      setCtraderTestResult({
        ok: false,
        message: err instanceof Error ? err.message : 'cTrader 连接失败',
      });
    }
  };

  const defaultCTraderRedirectUri =
    typeof window !== 'undefined' ? `${window.location.origin}/api/ctrader/oauth/callback` : '';

  const effectiveCTraderRedirectUri =
    (settings.ctrader_oauth_redirect_uri || '').trim() || defaultCTraderRedirectUri;

  const handleOpenCTraderAuthorize = async () => {
    setCtraderTestResult(null);
    try {
      const updated = await api.updateSettings({
        ...settings,
        ctrader_oauth_redirect_uri: effectiveCTraderRedirectUri,
      });
      setSettings(updated);
      const res = await api.getCTraderAuthorizeUrl(effectiveCTraderRedirectUri, ctraderOAuthScope);
      window.open(res.url, '_blank', 'noopener,noreferrer');
      onNotify('已打开 cTrader OAuth 授权页，授权完成后将自动回填 Token');
    } catch (err) {
      setCtraderTestResult({
        ok: false,
        message: err instanceof Error ? err.message : '生成 cTrader 授权链接失败',
      });
    }
  };

  const handleExchangeCTraderCode = async () => {
    if (!ctraderOAuthCode.trim()) {
      setCtraderTestResult({ ok: false, message: '请先粘贴 cTrader 回调链接或 code 参数' });
      return;
    }
    setCtraderExchanging(true);
    setCtraderTestResult(null);
    try {
      await api.updateSettings({
        ...settings,
        ctrader_oauth_redirect_uri: effectiveCTraderRedirectUri,
      });
      const res = await api.exchangeCTraderCode(ctraderOAuthCode.trim(), effectiveCTraderRedirectUri);
      const latest = await api.getSettings();
      setSettings(latest);
      setCtraderOAuthCode('');
      setCtraderTestResult({ ok: true, message: res.message });
      onNotify('cTrader Token 已换取并保存');
    } catch (err) {
      setCtraderTestResult({
        ok: false,
        message: err instanceof Error ? err.message : 'cTrader 授权码换取 Token 失败',
      });
    } finally {
      setCtraderExchanging(false);
    }
  };

  const handleRefreshCTraderToken = async () => {
    setCtraderRefreshing(true);
    setCtraderTestResult(null);
    try {
      await api.updateSettings(settings);
      const res = await api.refreshCTraderToken();
      const latest = await api.getSettings();
      setSettings(latest);
      setCtraderTestResult({ ok: true, message: res.message });
      onNotify('cTrader Token 续期成功');
    } catch (err) {
      setCtraderTestResult({
        ok: false,
        message: err instanceof Error ? err.message : 'cTrader Token 续期失败',
      });
    } finally {
      setCtraderRefreshing(false);
    }
  };

  const renderCTraderExpiryHint = () => {
    const raw = (settings.ctrader_token_expires_at || '').trim();
    if (!raw) {
      return (
        <span className="text-slate-400">
          尚未记录过期时间（通过下方 OAuth 授权或续期后将自动追踪并在到期前 5 天续期）
        </span>
      );
    }
    const ts = Date.parse(raw);
    if (Number.isNaN(ts)) {
      return <span className="text-slate-500">预计过期：{raw}</span>;
    }
    const diffDays = Math.round(((ts - Date.now()) / 86400000) * 10) / 10;
    const formatted = new Date(ts).toLocaleString('zh-CN', { hour12: false });
    if (diffDays <= 0) {
      return <span className="font-medium text-rose-600">已过期（{formatted}），请点击「立即续期 Token」或重新授权</span>;
    }
    if (diffDays <= 5) {
      return <span className="font-medium text-amber-600">即将到期（{formatted}，剩余 {diffDays} 天，后台将自动续期）</span>;
    }
    return <span className="text-emerald-600">有效至 {formatted}（剩余 {diffDays} 天，到期前 5 天自动续期）</span>;
  };

  const handleReset = async (reseed: boolean) => {
    const label = reseed ? '恢复默认示例数据' : '清空个人数据';
    if (!window.confirm(`确定要${label}吗？`)) return;
    await api.resetData(reseed);
    onNotify(reseed ? '已恢复初始示例数据' : '已清空手机号码与消息收件箱数据');
    onRefreshDashboard();
  };

  const handleChangeCredentials = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthFeedback(null);
    if (!currentPassword) {
      setAuthFeedback({ ok: false, message: '请输入当前密码进行验证' });
      return;
    }
    if (newPassword && newPassword.length < 6) {
      setAuthFeedback({ ok: false, message: '新密码长度至少需要 6 位' });
      return;
    }
    if (newPassword !== confirmNewPassword) {
      setAuthFeedback({ ok: false, message: '两次输入的新密码不一致' });
      return;
    }
    const trimmedUser = newUsername.trim();
    if (!trimmedUser) {
      setAuthFeedback({ ok: false, message: '用户名不能为空' });
      return;
    }

    setUpdatingAuth(true);
    try {
      const res = await api.changePassword({
        current_password: currentPassword,
        new_password: newPassword || undefined,
        new_username: trimmedUser !== currentUsername ? trimmedUser : undefined,
      });
      onUsernameChanged(res.username);
      setCurrentPassword('');
      setNewPassword('');
      setConfirmNewPassword('');
      setActiveSessions(1);
      setAuthFeedback({
        ok: true,
        message: `账号凭证已更新（已自动下线其他 ${res.revoked_other_sessions} 个会话）`,
      });
      onNotify('登录账号/密码已更新');
    } catch (err) {
      setAuthFeedback({
        ok: false,
        message: err instanceof Error ? err.message : '更新失败',
      });
    } finally {
      setUpdatingAuth(false);
    }
  };

  const handleLogoutOthers = async () => {
    try {
      const res = await api.logoutAll(false);
      setActiveSessions(1);
      setAuthFeedback({
        ok: true,
        message: `已下线其他 ${res.revoked_count} 台设备的登录会话`,
      });
      onNotify('已清理其他设备登录态');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '操作失败');
    }
  };

  return (
    <div className="space-y-5 max-w-4xl">
      {/* Top horizontal section tabs */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-slate-200/80 bg-white p-2 shadow-xs">
        <div className="flex flex-wrap items-center gap-1.5">
          {SETTINGS_TABS.map((tab) => {
            const Icon = tab.icon;
            const active = activeSection === tab.key;
            return (
              <button
                key={tab.key}
                type="button"
                onClick={() => setActiveSection(tab.key)}
                className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-medium transition cursor-pointer ${
                  active
                    ? 'bg-slate-900 text-white shadow-xs'
                    : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>
        {activeSection !== 'security' && activeSection !== 'gmail' && (
          <button
            type="button"
            disabled={saving}
            onClick={(e) => handleSave(e as unknown as React.FormEvent)}
            className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50 cursor-pointer"
          >
            <Save className="h-3.5 w-3.5" />
            <span>{saving ? '保存中...' : '保存设置'}</span>
          </button>
        )}
      </div>

      {activeSection === 'gmail' && <HsbcGmailSettingsCard onNotify={onNotify} />}

      {activeSection !== 'security' && activeSection !== 'gmail' && (
        <form onSubmit={handleSave} className="space-y-6">
          {/* Global Outbound Proxy Config */}
          {activeSection === 'proxy' && (
            <div className="rounded-2xl border border-slate-200/80 bg-white p-6 shadow-xs space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
                <div className="flex items-center gap-2">
                  <Globe className="h-5 w-5 text-cyan-600" />
                  <div>
                    <h3 className="text-base font-semibold text-slate-900">全局网络代理配置（独立出站网关）</h3>
                    <p className="text-xs text-slate-500">
                      统一管理代理服务器地址，并可按功能独立控制哪些服务走代理（例如 cTrader OAuth、Bark、华为推送）
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={handleTestProxy}
                  disabled={proxyTesting}
                  className="rounded-xl border border-cyan-200 bg-cyan-50 px-3.5 py-1.5 text-xs font-medium text-cyan-700 hover:bg-cyan-100 disabled:opacity-50 cursor-pointer"
                >
                  {proxyTesting ? '测试中...' : '测试代理连通性'}
                </button>
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3 items-end">
                <div className="sm:col-span-2">
                  <label className="block text-xs font-medium text-slate-700 mb-1">
                    全局代理服务器地址（推荐 HTTP 代理端口）
                  </label>
                  <input
                    type="text"
                    value={settings.global_proxy_url || ''}
                    onChange={(e) => updateField('global_proxy_url', e.target.value)}
                    placeholder="例如 http://10.0.0.x:7890"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm font-mono outline-none focus:border-cyan-500"
                  />
                </div>
                <div className="pb-2">
                  <label className="inline-flex items-center gap-2 text-xs font-semibold text-slate-800 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={settings.global_proxy_enabled !== '0'}
                      onChange={(e) => updateField('global_proxy_enabled', e.target.checked ? '1' : '0')}
                    />
                    <span>启用全局代理总开关</span>
                  </label>
                </div>
              </div>

              <div className="rounded-xl border border-slate-200/80 bg-slate-50/70 p-3.5 space-y-2">
                <div className="text-xs font-semibold text-slate-700">按功能开启代理（勾选后对应功能将通过上方代理出站）：</div>
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3 text-xs text-slate-700">
                  <label className="inline-flex items-center gap-2 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={settings.ctrader_oauth_use_proxy !== '0'}
                      onChange={(e) => updateField('ctrader_oauth_use_proxy', e.target.checked ? '1' : '0')}
                    />
                    <span>cTrader OAuth Token 续期</span>
                  </label>
                  <label className="inline-flex items-center gap-2 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={settings.bark_use_proxy === '1'}
                      onChange={(e) => updateField('bark_use_proxy', e.target.checked ? '1' : '0')}
                    />
                    <span>Bark 消息推送</span>
                  </label>
                  <label className="inline-flex items-center gap-2 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={settings.huawei_use_proxy === '1'}
                      onChange={(e) => updateField('huawei_use_proxy', e.target.checked ? '1' : '0')}
                    />
                    <span>华为 Push Kit</span>
                  </label>
                </div>
              </div>

              {proxyTestResult && (
                <div
                  className={`flex items-center gap-2 rounded-xl px-4 py-2.5 text-xs ${
                    proxyTestResult.ok ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'
                  }`}
                >
                  {proxyTestResult.ok ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}
                  <span>{proxyTestResult.message}</span>
                </div>
              )}
            </div>
          )}

          {/* Bark & Extra Push Config */}
          {activeSection === 'push' && (
            <div className="rounded-2xl border border-slate-200/80 bg-white p-6 shadow-xs space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
                <div className="flex items-center gap-2">
                  <BellRing className="h-5 w-5 text-rose-600" />
                  <div>
                    <h3 className="text-base font-semibold text-slate-900">消息推送配置（Bark & 附加通道）</h3>
                    <p className="text-xs text-slate-500">
                      cTrader 每日收盘汇总、汇丰美股网格晚间简报、手机保号提醒与版本更新均通过这里推送到手机
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={handleTestBark}
                  className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-100 cursor-pointer"
                >
                  发送测试推送
                </button>
              </div>

              <div className="flex flex-wrap items-center gap-6 text-xs text-slate-700">
                <label className="inline-flex items-center gap-2 font-medium cursor-pointer">
                  <input
                    type="checkbox"
                    checked={settings.bark_enabled === '1'}
                    onChange={(e) => updateField('bark_enabled', e.target.checked ? '1' : '0')}
                  />
                  <span>启用消息推送（Bark / 附加通道）</span>
                </label>
                <label className="inline-flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={settings.extra_push_enabled !== '0'}
                    onChange={(e) => updateField('extra_push_enabled', e.target.checked ? '1' : '0')}
                  />
                  <span>同时推送附加地址（MeoW / Chuckfang 等）</span>
                </label>
                <label className="inline-flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={settings.bark_push_on_update !== '0'}
                    onChange={(e) => updateField('bark_push_on_update', e.target.checked ? '1' : '0')}
                  />
                  <span>版本更新上线后自动发送通知（同一版本只推一次）</span>
                </label>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">
                  附加推送地址（每行一个或逗号分隔；支持 MeoW <code className="text-slate-600">api.chuckfang.com</code>、其他 Bark 地址或 Webhook）
                </label>
                <textarea
                  rows={2}
                  value={settings.extra_push_urls ?? 'https://api.chuckfang.com/f6281445/'}
                  onChange={(e) => updateField('extra_push_urls', e.target.value)}
                  placeholder="https://api.chuckfang.com/f6281445/"
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs font-mono"
                />
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">Bark 服务器地址</label>
                  <input
                    type="text"
                    value={settings.bark_server_url || 'https://api.day.app'}
                    onChange={(e) => updateField('bark_server_url', e.target.value)}
                    placeholder="https://api.day.app 或自建域名"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm font-mono"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">
                    Bark Device Key（或直接粘贴完整 Bark 推送链接）
                  </label>
                  <input
                    type="password"
                    value={settings.bark_device_key || ''}
                    onChange={(e) => updateField('bark_device_key', e.target.value)}
                    placeholder="例如：AbCdEfGhIjK12345"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm font-mono"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">推送分组名称 (group)</label>
                  <input
                    type="text"
                    value={settings.bark_group || 'LifeHub'}
                    onChange={(e) => updateField('bark_group', e.target.value)}
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">提示铃声</label>
                  <select
                    value={settings.bark_sound || 'bell'}
                    onChange={(e) => updateField('bark_sound', e.target.value)}
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                  >
                    <option value="bell">bell（清脆铃声）</option>
                    <option value="alarm">alarm（强提醒）</option>
                    <option value="calypso">calypso</option>
                    <option value="minuet">minuet</option>
                    <option value="">系统默认</option>
                  </select>
                </div>
              </div>

              {barkTestResult && (
                <div
                  className={`flex items-center gap-2 rounded-xl px-4 py-2.5 text-xs ${
                    barkTestResult.ok ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'
                  }`}
                >
                  {barkTestResult.ok ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}
                  <span>{barkTestResult.message}</span>
                </div>
              )}
            </div>
          )}

          {/* cTrader OpenAPI */}
          {activeSection === 'ctrader' && (
            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900">cTrader OpenAPI 配置（订单拉取与每日汇总推送）</h3>
                  <p className="text-xs text-slate-500">
                    管理 cTrader API Key、OAuth 自动续期、订单自动同步与每日早间汇总推送。
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={handleRefreshCTraderToken}
                    disabled={ctraderRefreshing}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-1.5 text-xs font-medium text-emerald-700 hover:bg-emerald-100 disabled:opacity-50 cursor-pointer"
                  >
                    <RefreshCw className={`h-3.5 w-3.5 ${ctraderRefreshing ? 'animate-spin' : ''}`} />
                    <span>{ctraderRefreshing ? '续期中...' : '立即续期 Token'}</span>
                  </button>
                  <button
                    type="button"
                    onClick={handleTestCTrader}
                    className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-1.5 text-xs font-medium text-amber-700 hover:bg-amber-100 cursor-pointer"
                  >
                    测试连接
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-6 text-xs text-slate-700">
                <label className="inline-flex items-center gap-2 font-medium cursor-pointer">
                  <input
                    type="checkbox"
                    checked={settings.ctrader_auto_sync_enabled === '1'}
                    onChange={(e) => updateField('ctrader_auto_sync_enabled', e.target.checked ? '1' : '0')}
                  />
                  <span>开启后台自动拉取新订单</span>
                </label>
                <label className="inline-flex items-center gap-2 font-medium cursor-pointer">
                  <input
                    type="checkbox"
                    checked={settings.ctrader_bark_push_enabled === '1'}
                    onChange={(e) => updateField('ctrader_bark_push_enabled', e.target.checked ? '1' : '0')}
                  />
                  <span>每笔成交实时推送（默认关闭，改用下方每日早晨汇总）</span>
                </label>
                <label className="inline-flex items-center gap-2 font-medium cursor-pointer">
                  <input
                    type="checkbox"
                    checked={settings.ctrader_market_enabled !== '0'}
                    onChange={(e) => updateField('ctrader_market_enabled', e.target.checked ? '1' : '0')}
                  />
                  <span>开启实时 Tick 行情订阅与对外接口</span>
                </label>
                <label className="inline-flex items-center gap-2 font-medium cursor-pointer">
                  <input
                    type="checkbox"
                    checked={settings.ctrader_auto_refresh_enabled !== '0'}
                    onChange={(e) => updateField('ctrader_auto_refresh_enabled', e.target.checked ? '1' : '0')}
                  />
                  <span>Access Token 到期前自动续期</span>
                </label>
                <label className="inline-flex items-center gap-2 font-medium cursor-pointer">
                  <input
                    type="checkbox"
                    checked={settings.ctrader_oauth_use_proxy !== '0'}
                    onChange={(e) => updateField('ctrader_oauth_use_proxy', e.target.checked ? '1' : '0')}
                  />
                  <span>OAuth 换取/续期走全局代理</span>
                </label>
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-600">Client ID</label>
                  <input
                    type="text"
                    value={settings.ctrader_client_id || ''}
                    onChange={(e) => updateField('ctrader_client_id', e.target.value)}
                    placeholder="cTrader OpenAPI Client ID"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-amber-500"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-600">Client Secret</label>
                  <input
                    type="password"
                    value={settings.ctrader_client_secret || ''}
                    onChange={(e) => updateField('ctrader_client_secret', e.target.value)}
                    placeholder="cTrader OpenAPI Client Secret"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-amber-500"
                  />
                </div>
                <div>
                  <div className="mb-1 flex items-center justify-between gap-2">
                    <label className="text-xs font-medium text-slate-600">Access Token（约 30 天有效）</label>
                  </div>
                  <input
                    type="password"
                    value={settings.ctrader_access_token || ''}
                    onChange={(e) => updateField('ctrader_access_token', e.target.value)}
                    placeholder="cTrader OpenAPI Access Token"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-amber-500"
                  />
                  <p className="mt-1 text-[11px]">{renderCTraderExpiryHint()}</p>
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-600">
                    Refresh Token（官方支持无限次轮换自动续期）
                  </label>
                  <input
                    type="password"
                    value={settings.ctrader_refresh_token || ''}
                    onChange={(e) => updateField('ctrader_refresh_token', e.target.value)}
                    placeholder="通过下方 OAuth 一键授权自动获取，也可手动填入"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-amber-500"
                  />
                  <p className="mt-1 text-[11px] text-slate-400">
                    每次续期都会自动保存新 Access Token 与新 Refresh Token，遇失效错误也会自动无缝重试。
                  </p>
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-600">Account ID（账户号 / ctidTraderAccountId）</label>
                  <input
                    type="text"
                    value={settings.ctrader_account_id || ''}
                    onChange={(e) => updateField('ctrader_account_id', e.target.value)}
                    placeholder="例如 1396743"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-amber-500"
                  />
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="mb-1 block text-xs font-medium text-slate-600">环境</label>
                    <select
                      value={settings.ctrader_environment || 'demo'}
                      onChange={(e) => updateField('ctrader_environment', e.target.value)}
                      className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm outline-none focus:border-amber-500"
                    >
                      <option value="demo">Demo（模拟）</option>
                      <option value="live">Live（实盘）</option>
                    </select>
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-slate-600">轮询间隔（秒）</label>
                    <input
                      type="number"
                      min={15}
                      value={settings.ctrader_sync_interval_sec || '60'}
                      onChange={(e) => updateField('ctrader_sync_interval_sec', e.target.value)}
                      className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-amber-500"
                    />
                  </div>
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-600">
                    实时 Tick 订阅品种（逗号分隔）
                  </label>
                  <input
                    type="text"
                    value={settings.ctrader_market_symbols ?? 'XAUUSD,EURUSD'}
                    onChange={(e) => updateField('ctrader_market_symbols', e.target.value)}
                    placeholder="XAUUSD,EURUSD"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-amber-500"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-600">
                    对外行情接口访问 Token（可选，留空则直接开放 /quotes 与 /ws）
                  </label>
                  <input
                    type="password"
                    value={settings.ctrader_market_api_token || ''}
                    onChange={(e) => updateField('ctrader_market_api_token', e.target.value)}
                    placeholder="留空不校验；填写后支持 Bearer / X-API-Key / ?token="
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-amber-500"
                  />
                </div>
              </div>

              <div className="rounded-xl border border-slate-200/80 bg-slate-50/70 p-3.5 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h4 className="text-xs font-semibold text-slate-800">
                      OAuth 2.0 一键授权（首次获取 Refresh Token，之后永久自动续期）
                    </h4>
                    <p className="text-[11px] text-slate-500">
                      cTrader 严格校验 Redirect URI 一致性：请先将下方回调地址添加到 OpenAPI 应用后台（openapi.ctrader.com/apps → Edit → Redirect URIs），或直接填写后台已有的回调地址后粘贴带 ?code= 的跳转链接。
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <select
                      value={ctraderOAuthScope}
                      onChange={(e) => setCtraderOAuthScope(e.target.value as 'accounts' | 'trading')}
                      className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-amber-500"
                    >
                      <option value="accounts">权限：accounts（行情与订单同步）</option>
                      <option value="trading">权限：trading（含交易指令）</option>
                    </select>
                    <button
                      type="button"
                      onClick={handleOpenCTraderAuthorize}
                      className="inline-flex items-center gap-1 rounded-xl bg-amber-500 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-600 cursor-pointer"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                      <span>前往 cTrader 授权</span>
                    </button>
                  </div>
                </div>

                <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                  <div>
                    <label className="mb-1 block text-[11px] font-medium text-slate-600">
                      Redirect URI（必须与 cTrader 应用后台配置完全一致）
                    </label>
                    <div className="flex gap-2">
                      <input
                        type="text"
                        value={settings.ctrader_oauth_redirect_uri ?? defaultCTraderRedirectUri}
                        onChange={(e) => updateField('ctrader_oauth_redirect_uri', e.target.value)}
                        placeholder={defaultCTraderRedirectUri}
                        className="flex-1 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-amber-500"
                      />
                      <button
                        type="button"
                        onClick={() => {
                          navigator.clipboard?.writeText(effectiveCTraderRedirectUri);
                          onNotify('已复制 Redirect URI，请粘贴到 cTrader OpenAPI 应用后台');
                        }}
                        className="inline-flex items-center gap-1 rounded-xl border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 cursor-pointer"
                        title="复制回调地址"
                      >
                        <Copy className="h-3.5 w-3.5" />
                        <span>复制</span>
                      </button>
                    </div>
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] font-medium text-slate-600">
                      手动粘贴回调 URL 或 code（若授权后未自动回填可使用）
                    </label>
                    <div className="flex gap-2">
                      <input
                        type="text"
                        value={ctraderOAuthCode}
                        onChange={(e) => setCtraderOAuthCode(e.target.value)}
                        placeholder="粘贴 ?code=... 完整链接或 code 值"
                        className="flex-1 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-amber-500"
                      />
                      <button
                        type="button"
                        onClick={handleExchangeCTraderCode}
                        disabled={ctraderExchanging}
                        className="rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50 cursor-pointer"
                      >
                        {ctraderExchanging ? '换取中...' : '换取 Token'}
                      </button>
                    </div>
                  </div>
                </div>
              </div>

              {ctraderTestResult && (
                <div
                  className={`flex items-center gap-2 rounded-xl px-4 py-2.5 text-xs ${
                    ctraderTestResult.ok ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'
                  }`}
                >
                  {ctraderTestResult.ok ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}
                  <span>{ctraderTestResult.message}</span>
                </div>
              )}

              <div className="rounded-xl border border-amber-200/80 bg-amber-50/40 p-4 space-y-3">
                <div>
                  <h4 className="text-xs font-semibold text-amber-950">
                    每日清晨交易汇总推送（冬令时 / 夏令时自动自适应）
                  </h4>
                  <p className="text-[11px] text-slate-600 mt-0.5">
                    严格按美东时间（18:00 开盘 → 次日 17:00 停盘）自适应换算：夏令时自动统计昨日 06:00 ~ 今日 05:00（默认 05:15 推送），冬令时自动统计昨日 07:00 ~ 今日 06:00（默认 06:15 推送），汇总整体盈亏与各模型明细。
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-5 text-xs text-slate-700">
                  <label className="inline-flex items-center gap-1.5 font-medium cursor-pointer">
                    <input
                      type="checkbox"
                      checked={settings.ctrader_daily_summary_enabled !== '0'}
                      onChange={(e) => updateField('ctrader_daily_summary_enabled', e.target.checked ? '1' : '0')}
                    />
                    <span>开启每日早间收盘汇总推送（周二至周六清晨）</span>
                  </label>
                  <label className="inline-flex items-center gap-1.5 font-medium cursor-pointer">
                    <input
                      type="checkbox"
                      checked={settings.ctrader_daily_summary_skip_empty === '1'}
                      onChange={(e) => updateField('ctrader_daily_summary_skip_empty', e.target.checked ? '1' : '0')}
                    />
                    <span>当日 0 笔平仓时不发送推送</span>
                  </label>
                </div>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <div>
                    <label className="mb-1 block text-[11px] text-slate-600">停盘后延迟推送（分钟）</label>
                    <input
                      type="number"
                      min={1}
                      max={240}
                      value={settings.ctrader_daily_summary_delay_min || '15'}
                      onChange={(e) => updateField('ctrader_daily_summary_delay_min', e.target.value)}
                      className="w-full rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-mono"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] text-slate-600">可选固定早晨推送时刻（留空则按停盘后自动）</label>
                    <input
                      type="text"
                      value={settings.ctrader_daily_summary_fixed_time || ''}
                      onChange={(e) => updateField('ctrader_daily_summary_fixed_time', e.target.value)}
                      placeholder="留空自适应（或填 07:30）"
                      className="w-full rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-mono"
                    />
                  </div>
                  <div className="flex items-end pb-1 text-[11px] text-slate-500">
                    <span>当前推送渠道：Bark + MeoW 双端同步</span>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* HarmonyOS App & Huawei Push Kit */}
          {activeSection === 'harmony' && (
            <div className="rounded-2xl border border-slate-200/80 bg-white p-6 shadow-xs space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
                <div className="flex items-center gap-2">
                  <Smartphone className="h-5 w-5 text-red-600" />
                  <div>
                    <h3 className="text-base font-semibold text-slate-900">鸿蒙 App 配对与华为 Push Kit</h3>
                    <p className="text-xs text-slate-500">
                      App 不使用网站账号。把本站地址和下面的配对令牌填进 App 一次即可。开启华为推送后会同时写入收件箱并调用 Push Kit。
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={handleTestHarmony}
                  disabled={harmonyTesting}
                  className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-1.5 text-xs font-medium text-red-700 hover:bg-red-100 disabled:opacity-50 cursor-pointer"
                >
                  {harmonyTesting ? '发送中...' : '发送测试推送'}
                </button>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">App 配对令牌（只在本机设置里保存，不会写入代码仓库）</label>
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type={showHarmonyToken ? 'text' : 'password'}
                    autoComplete="off"
                    value={settings.app_api_token || ''}
                    onChange={(e) => updateField('app_api_token', e.target.value)}
                    placeholder="点击「生成 / 轮换」后复制到鸿蒙 App"
                    className="min-w-[16rem] flex-1 rounded-xl border border-slate-200 px-3 py-2 text-sm font-mono"
                  />
                  <button
                    type="button"
                    onClick={() => setShowHarmonyToken((prev) => !prev)}
                    className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 cursor-pointer"
                  >
                    {showHarmonyToken ? '隐藏' : '显示'}
                  </button>
                  <button
                    type="button"
                    onClick={handleCopyHarmonyToken}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 cursor-pointer"
                  >
                    <Copy className="h-3.5 w-3.5" />
                    复制
                  </button>
                  <button
                    type="button"
                    onClick={handleRotateHarmonyToken}
                    disabled={harmonyRotating}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 cursor-pointer"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    {harmonyRotating ? '生成中...' : '生成 / 轮换'}
                  </button>
                </div>
              </div>

              <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={settings.huawei_push_enabled === '1'}
                  onChange={(e) => updateField('huawei_push_enabled', e.target.checked ? '1' : '0')}
                />
                <span>启用华为 Push Kit（需至少一台已注册设备，且凭证完整）</span>
              </label>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">Project ID（AppGallery Connect 项目设置）</label>
                  <input
                    type="text"
                    autoComplete="off"
                    value={settings.huawei_project_id || ''}
                    onChange={(e) => updateField('huawei_project_id', e.target.value)}
                    placeholder="AGC 项目 ID"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm font-mono"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">Client ID（服务账号 JSON 的 sub_account）</label>
                  <input
                    type="text"
                    autoComplete="off"
                    value={settings.huawei_client_id || ''}
                    onChange={(e) => updateField('huawei_client_id', e.target.value)}
                    placeholder="sub_account，粘贴整份 JSON 时可留空"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm font-mono"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">Key ID（服务账号 JSON 的 key_id）</label>
                  <input
                    type="text"
                    autoComplete="off"
                    value={settings.huawei_key_id || ''}
                    onChange={(e) => updateField('huawei_key_id', e.target.value)}
                    placeholder="key_id，粘贴整份 JSON 时可留空"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm font-mono"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">通知 category</label>
                  <input
                    type="text"
                    value={settings.huawei_message_category || 'WORK'}
                    onChange={(e) => updateField('huawei_message_category', e.target.value)}
                    placeholder="WORK"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm font-mono"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">
                  Client Secret（私钥 PEM，或直接粘贴服务账号 JSON）
                </label>
                <textarea
                  rows={4}
                  autoComplete="off"
                  spellCheck={false}
                  value={settings.huawei_client_secret || ''}
                  onChange={(e) => updateField('huawei_client_secret', e.target.value)}
                  placeholder="-----BEGIN PRIVATE KEY----- 或整份服务账号 JSON"
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs font-mono"
                />
              </div>

              <label className="inline-flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={settings.huawei_use_proxy === '1'}
                  onChange={(e) => updateField('huawei_use_proxy', e.target.checked ? '1' : '0')}
                />
                <span>通过全局代理连接 push-api.cloud.huawei.com</span>
              </label>

              {harmonyTestResult && (
                <div
                  className={`flex items-center gap-2 rounded-xl px-4 py-2.5 text-xs ${
                    harmonyTestResult.ok ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'
                  }`}
                >
                  {harmonyTestResult.ok ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}
                  <span>{harmonyTestResult.message}</span>
                </div>
              )}
            </div>
          )}

          {/* Bottom Save bar */}
          <div className="flex items-center justify-end rounded-2xl border border-slate-200/80 bg-white p-4 shadow-xs">
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-xl bg-slate-900 px-5 py-2.5 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
            >
              <Save className="h-4 w-4" />
              {saving ? '保存中...' : '保存全部设置'}
            </button>
          </div>
        </form>
      )}

      {/* Account & Public Security + Data Management */}
      {activeSection === 'security' && (
        <>
          <form onSubmit={handleChangeCredentials} className="rounded-2xl border border-slate-200/80 bg-white p-6 shadow-xs space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
              <div className="flex items-center gap-2">
                <ShieldCheck className="h-5 w-5 text-indigo-600" />
                <div>
                  <h3 className="text-base font-semibold text-slate-900">登录账号与公网访问安全</h3>
                  <p className="text-xs text-slate-500">
                    当前账号 <span className="font-medium text-slate-700">{currentUsername}</span> · 活跃登录设备/会话：{activeSessions} 个（密码错误 5 次自动锁定 5 分钟）
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={handleLogoutOthers}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 cursor-pointer"
              >
                <LogOut className="h-3.5 w-3.5" />
                下线其他设备
              </button>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">登录用户名</label>
                <input
                  type="text"
                  value={newUsername}
                  onChange={(e) => setNewUsername(e.target.value)}
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">当前密码（验证身份）*</label>
                <input
                  type="password"
                  autoComplete="current-password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  placeholder="请输入当前登录密码"
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">新密码（不改密码可留空）</label>
                <input
                  type="password"
                  autoComplete="new-password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="至少 6 位"
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">确认新密码</label>
                <input
                  type="password"
                  autoComplete="new-password"
                  value={confirmNewPassword}
                  onChange={(e) => setConfirmNewPassword(e.target.value)}
                  placeholder="再次输入新密码"
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                />
              </div>
            </div>

            {authFeedback && (
              <div
                className={`flex items-center gap-2 rounded-xl px-4 py-2.5 text-xs ${
                  authFeedback.ok ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'
                }`}
              >
                {authFeedback.ok ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}
                <span>{authFeedback.message}</span>
              </div>
            )}

            <div className="flex justify-end">
              <button
                type="submit"
                disabled={updatingAuth}
                className="inline-flex items-center gap-1.5 rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-2 text-xs font-medium text-indigo-700 hover:bg-indigo-100 cursor-pointer"
              >
                <KeyRound className="h-3.5 w-3.5" />
                {updatingAuth ? '更新中...' : '修改用户名 / 密码'}
              </button>
            </div>
          </form>

          <div className="rounded-2xl border border-slate-200/80 bg-white p-6 shadow-xs space-y-3">
            <div className="flex items-center gap-2 border-b border-slate-100 pb-3">
              <Database className="h-5 w-5 text-slate-600" />
              <div>
                <h3 className="text-base font-semibold text-slate-900">数据初始化与重置管理</h3>
                <p className="text-xs text-slate-500">清空手机号码与消息记录，或恢复默认示例手机号码</p>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-3 text-xs">
              <button
                type="button"
                onClick={() => handleReset(false)}
                className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 font-medium text-rose-600 hover:bg-rose-100 cursor-pointer"
              >
                清空示例数据（开始真实使用）
              </button>
              <button
                type="button"
                onClick={() => handleReset(true)}
                className="rounded-xl border border-slate-200 bg-white px-4 py-2 font-medium text-slate-600 hover:bg-slate-50 cursor-pointer"
              >
                恢复演示数据
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
};
