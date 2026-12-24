import React, { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  CandlestickChart,
  LogOut,
  Menu,
  Settings,
  Smartphone,
  Sparkles,
  X,
} from 'lucide-react';
import { api, setUnauthorizedHandler } from './api';
import type { AuthStatus, CTraderMarketStatus, HealthResponse, TabKey } from './types';
import { CTraderOrdersView } from './components/CTraderOrdersView';
import { HsbcGridView } from './components/HsbcGridView';
import { LoginView } from './components/LoginView';
import { PhoneNumbersView } from './components/PhoneNumbersView';
import { SettingsTabKey, SettingsView } from './components/SettingsView';

const NAV_ITEMS: Array<{ key: TabKey; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { key: 'ctrader', label: 'cTrader 行情 & 订单', icon: Activity },
  { key: 'hsbc', label: '汇丰美股网格', icon: CandlestickChart },
  { key: 'phones', label: '手机号码管理', icon: Smartphone },
  { key: 'settings', label: '系统设置', icon: Settings },
];

export function App() {
  const [activeTab, setActiveTab] = useState<TabKey>(() => {
    const params = new URLSearchParams(window.location.search);
    return params.get('hsbc_gmail') ? 'settings' : 'ctrader';
  });
  const [settingsTab, setSettingsTab] = useState<SettingsTabKey>(() => {
    const params = new URLSearchParams(window.location.search);
    return params.get('hsbc_gmail') ? 'gmail' : 'ctrader';
  });
  const [buildInfo, setBuildInfo] = useState<HealthResponse['build'] | null>(null);
  const [marketStatus, setMarketStatus] = useState<CTraderMarketStatus | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const [authChecking, setAuthChecking] = useState(true);
  const [authStatus, setAuthStatus] = useState<AuthStatus>({
    authenticated: false,
    setup_required: false,
    username: null,
    active_sessions: 0,
  });
  const [authNotice, setAuthNotice] = useState<string | null>(null);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
  }, []);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 3500);
    return () => clearTimeout(t);
  }, [toast]);

  const loadHealth = useCallback(async () => {
    try {
      const h = await api.getHealth();
      setBuildInfo(h.build || null);
    } catch {
      // ignore
    }
  }, []);

  const loadMarketStatus = useCallback(async () => {
    try {
      const m = await api.getCTraderMarketStatus();
      setMarketStatus(m);
    } catch {
      // ignore
    }
  }, []);

  const checkAuth = useCallback(async () => {
    setAuthChecking(true);
    try {
      const st = await api.getAuthStatus();
      setAuthStatus(st);
    } catch {
      // ignore
    } finally {
      setAuthChecking(false);
    }
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setAuthNotice('登录状态已过期，请重新登录');
      setAuthStatus((prev) => ({ ...prev, authenticated: false }));
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    checkAuth();
    loadHealth();
  }, [checkAuth, loadHealth]);

  useEffect(() => {
    if (!authStatus.authenticated) return;
    loadMarketStatus();
    const timer = window.setInterval(loadMarketStatus, 15000);
    return () => window.clearInterval(timer);
  }, [authStatus.authenticated, loadMarketStatus]);

  const handleAuthenticated = async (username: string) => {
    setAuthNotice(null);
    setAuthStatus({
      authenticated: true,
      setup_required: false,
      username,
      active_sessions: 1,
    });
    await Promise.all([loadHealth(), loadMarketStatus()]);
  };

  const handleLogout = async () => {
    try {
      await api.logout();
    } catch {
      // ignore
    }
    setAuthNotice(null);
    setAuthStatus({
      authenticated: false,
      setup_required: false,
      username: null,
      active_sessions: 0,
    });
  };

  const handleNavClick = (key: TabKey) => {
    if (key === 'settings') {
      setSettingsTab('ctrader');
    }
    setActiveTab(key);
    setMobileMenuOpen(false);
  };

  const navigateSettings = (subTab: SettingsTabKey = 'ctrader') => {
    setSettingsTab(subTab);
    setActiveTab('settings');
    setMobileMenuOpen(false);
  };

  const renderPageTitle = () => {
    const found = NAV_ITEMS.find((i) => i.key === activeTab);
    return found ? found.label : 'LifeHub';
  };

  if (authChecking) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50 text-slate-500 text-sm">
        正在验证安全会话...
      </div>
    );
  }

  if (!authStatus.authenticated) {
    return (
      <LoginView
        setupRequired={authStatus.setup_required}
        notice={authNotice}
        onAuthenticated={handleAuthenticated}
      />
    );
  }

  const xauQuote = marketStatus?.quotes?.XAUUSD;

  return (
    <div className="min-h-screen flex bg-slate-50 text-slate-900">
      {/* Desktop Sidebar */}
      <aside className="hidden lg:flex w-64 flex-col border-r border-slate-200/80 bg-white">
        <div className="flex items-center gap-2.5 px-5 py-5 border-b border-slate-100">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-sm">
            <Sparkles className="h-5 w-5" />
          </div>
          <div>
            <div className="text-sm font-bold tracking-tight text-slate-900">LifeHub</div>
            <div className="text-[11px] text-slate-400">cTrader 量化与个人工具中心</div>
          </div>
        </div>

        <nav className="flex-1 p-3 space-y-1">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activeTab === item.key;
            return (
              <button
                key={item.key}
                onClick={() => handleNavClick(item.key)}
                className={`w-full flex items-center gap-3 rounded-xl px-3.5 py-2.5 text-sm font-medium transition cursor-pointer ${
                  active
                    ? 'bg-indigo-50 text-indigo-700'
                    : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900'
                }`}
              >
                <Icon className={`h-4 w-4 ${active ? 'text-indigo-600' : 'text-slate-400'}`} />
                <span className="flex-1 text-left">{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="p-4 border-t border-slate-100 text-[11px] text-slate-500 space-y-1.5">
          <div className="flex items-center justify-between">
            <span>行情连接</span>
            <span className="font-medium text-slate-700">
              {marketStatus?.status === 'streaming'
                ? '实时订阅中'
                : marketStatus?.configured
                  ? marketStatus.status
                  : '未配置'}
            </span>
          </div>
          <div className="flex items-center justify-between">
            <span>版本标识</span>
            <span className="font-mono text-slate-700">
              {buildInfo ? `${buildInfo.version} (${buildInfo.sha})` : 'dev'}
            </span>
          </div>
        </div>
      </aside>

      {/* Mobile Sidebar Drawer */}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div className="fixed inset-0 bg-slate-900/30" onClick={() => setMobileMenuOpen(false)} />
          <aside className="relative z-50 w-64 bg-white h-full flex flex-col border-r border-slate-200 p-4">
            <div className="flex items-center justify-between mb-4">
              <div className="flex items-center gap-2">
                <Sparkles className="h-5 w-5 text-indigo-600" />
                <span className="font-bold text-sm">LifeHub</span>
              </div>
              <button onClick={() => setMobileMenuOpen(false)} className="p-1 text-slate-500">
                <X className="h-5 w-5" />
              </button>
            </div>
            <nav className="space-y-1">
              {NAV_ITEMS.map((item) => {
                const Icon = item.icon;
                const active = activeTab === item.key;
                return (
                  <button
                    key={item.key}
                    onClick={() => handleNavClick(item.key)}
                    className={`w-full flex items-center gap-3 rounded-xl px-3.5 py-2.5 text-sm font-medium ${
                      active ? 'bg-indigo-50 text-indigo-700' : 'text-slate-600'
                    }`}
                  >
                    <Icon className="h-4 w-4" />
                    <span className="flex-1 text-left">{item.label}</span>
                  </button>
                );
              })}
            </nav>
          </aside>
        </div>
      )}

      {/* Main Content */}
      <div className="flex-1 flex flex-col min-w-0">
        <header className="sticky top-0 z-20 flex items-center justify-between border-b border-slate-200/80 bg-white/90 backdrop-blur px-4 sm:px-8 py-3.5">
          <div className="flex items-center gap-3">
            <button
              onClick={() => setMobileMenuOpen(true)}
              className="lg:hidden rounded-lg p-1.5 text-slate-600 hover:bg-slate-100"
            >
              <Menu className="h-5 w-5" />
            </button>
            <div>
              <h1 className="text-lg font-bold text-slate-900">{renderPageTitle()}</h1>
            </div>
          </div>

          <div className="flex items-center gap-2 text-xs">
            {xauQuote && (
              <button
                onClick={() => handleNavClick('ctrader')}
                className="hidden sm:inline-flex items-center gap-1.5 rounded-full bg-amber-50 border border-amber-200 px-3 py-1 font-mono text-amber-800 hover:bg-amber-100 cursor-pointer"
                title="点击查看 cTrader 实时 Tick 与订单"
              >
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse" />
                <span>XAU {xauQuote.bid.toFixed(2)}</span>
              </button>
            )}
            {authStatus.username && (
              <span className="hidden md:inline-flex items-center rounded-full bg-slate-100 px-2.5 py-1 text-slate-600">
                {authStatus.username}
              </span>
            )}
            <button
              onClick={handleLogout}
              title="退出登录"
              className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-2.5 py-1 text-slate-600 hover:bg-slate-50 cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">退出</span>
            </button>
          </div>
        </header>

        <main className="flex-1 p-4 sm:p-8 max-w-7xl w-full mx-auto">
          {activeTab === 'ctrader' && (
            <CTraderOrdersView
              onNotify={showToast}
              onNavigateSettings={() => navigateSettings('ctrader')}
            />
          )}

          {activeTab === 'hsbc' && (
            <HsbcGridView
              onNotify={showToast}
              onNavigateSettings={() => navigateSettings('gmail')}
            />
          )}

          {activeTab === 'phones' && (
            <PhoneNumbersView
              onRefreshDashboard={loadHealth}
              onNotify={showToast}
            />
          )}

          {activeTab === 'settings' && (
            <SettingsView
              currentUsername={authStatus.username || 'admin'}
              initialTab={settingsTab}
              onUsernameChanged={(newName) =>
                setAuthStatus((prev) => ({ ...prev, username: newName }))
              }
              onRefreshDashboard={loadHealth}
              onNotify={showToast}
            />
          )}
        </main>
      </div>

      {/* Toast */}
      {toast && (
        <div className="fixed bottom-5 right-5 z-50 rounded-xl bg-slate-900 px-4 py-2.5 text-xs font-medium text-white shadow-lg">
          {toast}
        </div>
      )}
    </div>
  );
}

export default App;
