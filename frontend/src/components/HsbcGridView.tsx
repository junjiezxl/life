import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  BellRing,
  Link2,
  PauseCircle,
  PlayCircle,
  RefreshCw,
  Save,
  Unplug,
} from 'lucide-react';
import { api } from '../api';
import type { HsbcDashboard, HsbcGridRow, HsbcTrade } from '../types';
import { formatCurrency } from '../utils/format';

interface Props {
  onNotify: (msg: string) => void;
}

function usd(val: number | null | undefined, signed = false): string {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return '—';
  const num = Number(val);
  const formatted = formatCurrency(Math.abs(num), 'USD');
  if (signed) {
    if (num > 0) return `+${formatted}`;
    if (num < 0) return `-${formatted}`;
  }
  return num < 0 ? `-${formatted}` : formatted;
}

function pnlClass(val: number | null | undefined): string {
  const num = Number(val || 0);
  if (num > 0) return 'text-emerald-600';
  if (num < 0) return 'text-rose-600';
  return 'text-slate-600';
}

function formatShanghai(iso: string | null | undefined): string {
  if (!iso) return '尚未同步';
  return iso.replace('T', ' ').slice(0, 19);
}

function GridBar({ row }: { row: HsbcGridRow }) {
  const price = row.last_price;
  const buy = row.next_buy;
  const sell = row.next_sell;
  if (price == null || (buy == null && sell == null)) {
    return <div className="text-[11px] text-slate-400">暂无档位对照</div>;
  }
  const points = [buy, price, sell].filter((v): v is number => v != null);
  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = Math.max(max - min, 0.01);
  const pos = (v: number) => `${Math.min(100, Math.max(0, ((v - min) / span) * 100))}%`;
  return (
    <div className="space-y-1">
      <div className="relative h-2 rounded-full bg-slate-100">
        {buy != null && (
          <span className="absolute top-1/2 h-3 w-0.5 -translate-y-1/2 bg-emerald-500" style={{ left: pos(buy) }} title={`买档 ${buy}`} />
        )}
        {sell != null && (
          <span className="absolute top-1/2 h-3 w-0.5 -translate-y-1/2 bg-rose-500" style={{ left: pos(sell) }} title={`卖档 ${sell}`} />
        )}
        <span
          className="absolute top-1/2 h-3.5 w-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-indigo-600 shadow"
          style={{ left: pos(price) }}
          title={`现价 ${price}`}
        />
      </div>
      <div className="flex justify-between text-[10px] font-mono text-slate-500">
        <span>买 {buy != null ? buy.toFixed(2) : '—'}</span>
        <span>现 {price.toFixed(2)}</span>
        <span>卖 {sell != null ? sell.toFixed(2) : '—'}</span>
      </div>
    </div>
  );
}

export const HsbcGridView: React.FC<Props> = ({ onNotify }) => {
  const [data, setData] = useState<HsbcDashboard | null>(null);
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [pushing, setPushing] = useState(false);
  const [symbolFilter, setSymbolFilter] = useState('ALL');
  const [drafts, setDrafts] = useState<Record<string, { step: string; shares: string; active: boolean }>>({});
  const [imapEmail, setImapEmail] = useState('');
  const [imapPassword, setImapPassword] = useState('');
  const [imapBusy, setImapBusy] = useState(false);

  const applyDashboard = useCallback((dash: HsbcDashboard) => {
    setData(dash);
    const next: Record<string, { step: string; shares: string; active: boolean }> = {};
    for (const s of dash.settings || []) {
      next[s.symbol] = {
        step: String(s.step),
        shares: String(s.shares_per_level),
        active: Number(s.active) === 1,
      };
    }
    setDrafts(next);
    const savedEmail = dash.status?.gmail?.imap?.email || '';
    if (savedEmail) setImapEmail(savedEmail);
  }, []);

  const loadDashboard = useCallback(async () => {
    setLoading(true);
    try {
      const dash = await api.getHsbcDashboard();
      applyDashboard(dash);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '加载网格看板失败');
    } finally {
      setLoading(false);
    }
  }, [applyDashboard, onNotify]);

  useEffect(() => {
    loadDashboard();
    const params = new URLSearchParams(window.location.search);
    const flag = params.get('hsbc_gmail');
    if (flag === 'connected') onNotify('Gmail 已连接，可以立即同步汇丰成交');
    if (flag === 'error') onNotify('Gmail 授权未完成，请重试');
  }, [loadDashboard, onNotify]);

  const symbols = useMemo(() => {
    const set = new Set<string>();
    (data?.trades || []).forEach((t) => set.add(t.symbol));
    (data?.settings || []).forEach((s) => set.add(s.symbol));
    return Array.from(set).sort();
  }, [data]);

  const trades = useMemo(() => {
    const rows = data?.trades || [];
    if (symbolFilter === 'ALL') return rows;
    return rows.filter((t) => t.symbol === symbolFilter);
  }, [data, symbolFilter]);

  const handleConnect = async () => {
    try {
      const res = await api.connectHsbcGmail();
      window.location.href = res.url;
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '无法发起 Gmail 授权');
    }
  };

  const handleDisconnectOauth = async () => {
    try {
      await api.disconnectHsbcGmail();
      onNotify('已断开 Gmail OAuth 连接');
      await loadDashboard();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '断开失败');
    }
  };

  const handleSaveImap = async () => {
    setImapBusy(true);
    try {
      await api.saveHsbcImap({ email: imapEmail, app_password: imapPassword });
      setImapPassword('');
      onNotify('已保存 Gmail IMAP 应用专用密码');
      await loadDashboard();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存 IMAP 凭据失败');
    } finally {
      setImapBusy(false);
    }
  };

  const handleTestImap = async () => {
    setImapBusy(true);
    try {
      const res = await api.testHsbcImap({
        email: imapEmail,
        app_password: imapPassword,
      });
      onNotify(res.message || 'Gmail IMAP 连接成功');
      await loadDashboard();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Gmail IMAP 测试失败');
    } finally {
      setImapBusy(false);
    }
  };

  const handleDisconnectImap = async () => {
    setImapBusy(true);
    try {
      await api.disconnectHsbcImap();
      setImapEmail('');
      setImapPassword('');
      onNotify('已清除 Gmail IMAP 凭据');
      await loadDashboard();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '断开 IMAP 失败');
    } finally {
      setImapBusy(false);
    }
  };

  const handleSync = async (push: boolean) => {
    setSyncing(true);
    try {
      const dash = await api.syncHsbcTrades(push);
      applyDashboard(dash);
      const inserted = dash.sync?.inserted ?? 0;
      onNotify(push ? `同步完成，新增 ${inserted} 笔，并已尝试推送` : `同步完成，新增 ${inserted} 笔成交`);
      if (push && dash.bark && !dash.bark.ok) {
        onNotify(dash.bark.message || '同步完成，但 Bark 推送未成功');
      }
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '同步失败');
    } finally {
      setSyncing(false);
    }
  };

  const handleBarkToggle = async (enabled: boolean) => {
    try {
      const st = await api.setHsbcBarkDaily(enabled);
      setData((prev) => (prev ? { ...prev, status: { ...prev.status, ...st } } : prev));
      onNotify(enabled ? '已开启每日 Bark 晚间简报' : '已关闭每日 Bark 晚间简报');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '更新推送开关失败');
    }
  };

  const handleTestBark = async () => {
    setPushing(true);
    try {
      const res = await api.testHsbcBark();
      onNotify(res.ok ? '测试推送已发送' : res.message || '测试推送失败');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '测试推送失败');
    } finally {
      setPushing(false);
    }
  };

  const saveSetting = async (symbol: string) => {
    const draft = drafts[symbol];
    if (!draft) return;
    try {
      await api.updateHsbcGridSetting({
        symbol,
        step: Number(draft.step),
        shares_per_level: Number(draft.shares),
        active: draft.active,
      });
      onNotify(`${symbol} 网格参数已保存`);
      await loadDashboard();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '保存失败');
    }
  };

  const status = data?.status;
  const summary = data?.summary;
  const gmail = status?.gmail;
  const imap = gmail?.imap;
  const oauthConfigured = Boolean(gmail?.oauth_configured || gmail?.oauth?.configured);
  const imapConnected = Boolean(imap?.configured || gmail?.mode === 'imap');
  const connectionLabel = gmail?.connected
    ? `已连接 ${gmail.email || ''}（${gmail.mode === 'imap' ? 'IMAP 应用专用密码' : 'Google OAuth'}）`.trim()
    : '未连接';

  return (
    <div className="space-y-5">
      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">Gmail 连接与同步</h2>
            <p className="text-xs text-slate-500 mt-0.5">
              使用 Gmail 应用专用密码通过 IMAP 只读拉取汇丰香港成交通知（全部執行），无需 Google Cloud Console。工作日 21:00（Asia/Shanghai）自动同步。
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={syncing}
              onClick={() => handleSync(false)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-60 cursor-pointer"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`} />
              立即同步
            </button>
            <button
              type="button"
              disabled={syncing}
              onClick={() => handleSync(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2 text-xs font-medium text-amber-800 hover:bg-amber-100 disabled:opacity-60 cursor-pointer"
            >
              <BellRing className="h-3.5 w-3.5" />
              同步并推送
            </button>
          </div>
        </div>

        <div className="rounded-xl border border-slate-100 bg-slate-50/80 p-3.5 space-y-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="text-[11px] text-slate-500">
              Gmail 邮箱
              <input
                className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-800"
                value={imapEmail}
                onChange={(e) => setImapEmail(e.target.value)}
                placeholder="your.name@gmail.com"
                autoComplete="username"
              />
            </label>
            <label className="text-[11px] text-slate-500">
              应用专用密码
              <input
                type="password"
                className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-800"
                value={imapPassword}
                onChange={(e) => setImapPassword(e.target.value)}
                placeholder={imap?.password_set ? `已保存 ${imap.password_masked || '****************'}` : '16 位密码，空格会自动忽略'}
                autoComplete="new-password"
              />
            </label>
          </div>
          <p className="text-[11px] leading-relaxed text-slate-500">
            需先开启 Gmail 两步验证，再到{' '}
            <a
              href="https://myaccount.google.com/apppasswords"
              target="_blank"
              rel="noreferrer"
              className="text-indigo-600 hover:underline"
            >
              https://myaccount.google.com/apppasswords
            </a>{' '}
            生成 16 位应用专用密码。请勿填写 Google 登录密码。
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={imapBusy}
              onClick={handleSaveImap}
              className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-60 cursor-pointer"
            >
              <Save className="h-3.5 w-3.5" />
              保存
            </button>
            <button
              type="button"
              disabled={imapBusy}
              onClick={handleTestImap}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60 cursor-pointer"
            >
              <Link2 className="h-3.5 w-3.5" />
              测试连接
            </button>
            {imapConnected && (
              <button
                type="button"
                disabled={imapBusy}
                onClick={handleDisconnectImap}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60 cursor-pointer"
              >
                <Unplug className="h-3.5 w-3.5" />
                断开 IMAP
              </button>
            )}
          </div>
          {imap?.last_test_message && (
            <p className={`text-[11px] ${imap.last_test_ok ? 'text-emerald-600' : 'text-rose-600'}`}>{imap.last_test_message}</p>
          )}
        </div>

        {oauthConfigured && (
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-dashed border-slate-200 px-3 py-2.5">
            <span className="text-[11px] text-slate-500">可选：Google OAuth 只读授权</span>
            <button
              type="button"
              onClick={handleConnect}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 cursor-pointer"
            >
              <Link2 className="h-3.5 w-3.5" />
              {gmail?.oauth_connected ? '重新连接 OAuth' : '连接 OAuth'}
            </button>
            {gmail?.oauth_connected && (
              <button
                type="button"
                onClick={handleDisconnectOauth}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 cursor-pointer"
              >
                <Unplug className="h-3.5 w-3.5" />
                断开 OAuth
              </button>
            )}
          </div>
        )}

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 text-xs">
          <div className="rounded-xl bg-slate-50 px-3 py-2.5">
            <div className="text-slate-400">Gmail 状态</div>
            <div className="mt-1 font-medium text-slate-800">{connectionLabel}</div>
          </div>
          <div className="rounded-xl bg-slate-50 px-3 py-2.5">
            <div className="text-slate-400">上次同步（Asia/Shanghai）</div>
            <div className="mt-1 font-medium text-slate-800">{formatShanghai(status?.last_sync_at)}</div>
          </div>
          <div className="rounded-xl bg-slate-50 px-3 py-2.5">
            <div className="text-slate-400">成交笔数</div>
            <div className="mt-1 font-medium text-slate-800">{status?.trade_count ?? 0} 笔全部執行</div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-4 text-xs text-slate-700">
          <label className="inline-flex items-center gap-2 cursor-pointer">
            <input
              type="checkbox"
              checked={!!status?.bark_daily_enabled}
              onChange={(e) => handleBarkToggle(e.target.checked)}
            />
            <span>工作日 21:00 同步后发送 Bark 晚间简报</span>
          </label>
          <button
            type="button"
            disabled={pushing}
            onClick={handleTestBark}
            className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-100 disabled:opacity-60 cursor-pointer"
          >
            发送测试推送
          </button>
          <span className="text-slate-400">
            推送通道 {status?.bark_configured ? '已配置' : '未开启，请到系统设置检查 Bark / 附加推送'}
          </span>
        </div>
        {status?.last_sync_message && <p className="text-[11px] text-slate-500">{status.last_sync_message}</p>}
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {[
          { label: '持仓市值', value: usd(summary?.market_value) },
          { label: '持仓成本', value: usd(summary?.cost_basis) },
          { label: '未实现盈亏', value: usd(summary?.unrealized_pnl, true), cls: pnlClass(summary?.unrealized_pnl) },
          { label: '累计已实现盈亏', value: usd(summary?.realized_pnl, true), cls: pnlClass(summary?.realized_pnl) },
        ].map((card) => (
          <div key={card.label} className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-xs">
            <div className="text-[11px] text-slate-400">{card.label}</div>
            <div className={`mt-1 text-xl font-bold font-mono ${card.cls || 'text-slate-900'}`}>{card.value}</div>
          </div>
        ))}
      </div>

      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs space-y-3">
        <h3 className="text-sm font-semibold text-slate-900">今晚网格建议</h3>
        {loading && <p className="text-xs text-slate-500">正在加载看板...</p>}
        <div className="space-y-3">
          {(data?.recommendations || []).map((row) => (
            <div key={row.symbol} className="rounded-xl border border-slate-100 bg-slate-50/70 p-3.5 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-bold text-slate-900">{row.symbol}</span>
                  <span className="rounded-md bg-white px-2 py-0.5 text-[10px] text-slate-500 border border-slate-200">
                    间距 ${row.step} · 每档 {row.shares_per_level} 股 · {row.active ? '运行中' : '已暂停'}
                  </span>
                </div>
                <span className="text-[11px] font-mono text-slate-500">
                  {row.last_price != null ? `现价 ${row.last_price.toFixed(2)}` : '暂无报价'}
                  {row.quote_session === 'pre' ? ' · 盘前' : ''}
                </span>
              </div>
              <p className="text-xs text-slate-700 leading-relaxed">{row.recommendation}</p>
              <GridBar row={row} />
            </div>
          ))}
        </div>
      </div>

      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs overflow-x-auto">
        <h3 className="text-sm font-semibold text-slate-900 mb-1">当前 FIFO 持仓</h3>
        <p className="mb-3 text-[11px] text-slate-400 sm:hidden">左右滑动可查看现价与浮盈亏</p>
        <table className="min-w-full text-xs">
          <thead className="text-slate-400">
            <tr className="border-b border-slate-100">
              <th className="px-3 py-2 text-left font-medium whitespace-nowrap">代码</th>
              <th className="px-3 py-2 text-right font-medium whitespace-nowrap">股数</th>
              <th className="px-3 py-2 text-right font-medium whitespace-nowrap">成本均价</th>
              <th className="px-3 py-2 text-left font-medium whitespace-nowrap">剩余批次</th>
              <th className="px-3 py-2 text-right font-medium whitespace-nowrap">现价</th>
              <th className="px-3 py-2 text-right font-medium whitespace-nowrap">浮盈亏</th>
            </tr>
          </thead>
          <tbody>
            {(data?.holdings || []).map((h) => (
              <tr key={h.symbol} className="border-b border-slate-50">
                <td className="px-3 py-2 font-semibold text-slate-800 whitespace-nowrap">{h.symbol}</td>
                <td className="px-3 py-2 text-right font-mono whitespace-nowrap">{h.shares || 0}</td>
                <td className="px-3 py-2 text-right font-mono whitespace-nowrap">{h.avg_cost != null ? h.avg_cost.toFixed(2) : '—'}</td>
                <td className="px-3 py-2 text-slate-600 whitespace-nowrap">
                  {h.lots?.length ? h.lots.map((lot) => lot.price.toFixed(2)).join(' / ') : '已平仓'}
                </td>
                <td className="px-3 py-2 text-right font-mono whitespace-nowrap">{h.last_price != null ? h.last_price.toFixed(2) : '—'}</td>
                <td className={`px-3 py-2 text-right font-mono whitespace-nowrap ${pnlClass(h.unrealized_pnl)}`}>
                  {h.unrealized_pnl != null ? usd(h.unrealized_pnl, true) : '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-slate-900">网格参数</h3>
        </div>
        <div className="space-y-2">
          {(data?.settings || []).map((s) => {
            const draft = drafts[s.symbol] || { step: String(s.step), shares: String(s.shares_per_level), active: Number(s.active) === 1 };
            return (
              <div key={s.symbol} className="grid grid-cols-2 gap-2 rounded-xl border border-slate-100 p-3 sm:grid-cols-5 sm:items-end">
                <div>
                  <div className="text-[11px] text-slate-400">代码</div>
                  <div className="text-sm font-semibold">{s.symbol}</div>
                </div>
                <label className="text-[11px] text-slate-500">
                  间距（美元）
                  <input
                    className="mt-1 w-full rounded-lg border border-slate-200 px-2 py-1.5 text-xs"
                    value={draft.step}
                    onChange={(e) => setDrafts((prev) => ({ ...prev, [s.symbol]: { ...draft, step: e.target.value } }))}
                  />
                </label>
                <label className="text-[11px] text-slate-500">
                  每档股数
                  <input
                    className="mt-1 w-full rounded-lg border border-slate-200 px-2 py-1.5 text-xs"
                    value={draft.shares}
                    onChange={(e) => setDrafts((prev) => ({ ...prev, [s.symbol]: { ...draft, shares: e.target.value } }))}
                  />
                </label>
                <button
                  type="button"
                  onClick={() => setDrafts((prev) => ({ ...prev, [s.symbol]: { ...draft, active: !draft.active } }))}
                  className={`inline-flex items-center justify-center gap-1 rounded-lg px-2 py-1.5 text-xs font-medium cursor-pointer ${
                    draft.active ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-600'
                  }`}
                >
                  {draft.active ? <PlayCircle className="h-3.5 w-3.5" /> : <PauseCircle className="h-3.5 w-3.5" />}
                  {draft.active ? '运行中' : '已暂停'}
                </button>
                <button
                  type="button"
                  onClick={() => saveSetting(s.symbol)}
                  className="inline-flex items-center justify-center gap-1 rounded-lg bg-indigo-600 px-2 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 cursor-pointer"
                >
                  <Save className="h-3.5 w-3.5" />
                  保存
                </button>
              </div>
            );
          })}
        </div>
      </div>

      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs overflow-x-auto">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-slate-900">成交记录</h3>
          <select
            className="rounded-lg border border-slate-200 px-2 py-1.5 text-xs"
            value={symbolFilter}
            onChange={(e) => setSymbolFilter(e.target.value)}
          >
            <option value="ALL">全部代码</option>
            {symbols.map((sym) => (
              <option key={sym} value={sym}>
                {sym}
              </option>
            ))}
          </select>
        </div>
        <p className="text-[11px] text-slate-400 sm:hidden">左右滑动可查看成交价、交易编号与已实现盈亏</p>
        <table className="min-w-full text-xs">
          <thead className="text-slate-400">
            <tr className="border-b border-slate-100">
              <th className="px-3 py-2 text-left font-medium whitespace-nowrap">时间</th>
              <th className="px-3 py-2 text-left font-medium whitespace-nowrap">方向</th>
              <th className="px-3 py-2 text-left font-medium whitespace-nowrap">代码</th>
              <th className="px-3 py-2 text-right font-medium whitespace-nowrap">数量</th>
              <th className="px-3 py-2 text-right font-medium whitespace-nowrap">成交价</th>
              <th className="px-3 py-2 text-left font-medium whitespace-nowrap">交易编号</th>
              <th className="px-3 py-2 text-right font-medium whitespace-nowrap">已实现盈亏</th>
            </tr>
          </thead>
          <tbody>
            {trades.map((t: HsbcTrade) => (
              <tr key={t.order_id} className="border-b border-slate-50">
                <td className="px-3 py-2 font-mono text-slate-600 whitespace-nowrap">{formatShanghai(t.executed_at)}</td>
                <td className={`px-3 py-2 font-medium whitespace-nowrap ${t.side === 'buy' ? 'text-emerald-600' : 'text-rose-600'}`}>
                  {t.side === 'buy' ? '买入' : '卖出'}
                </td>
                <td className="px-3 py-2 font-semibold whitespace-nowrap">{t.symbol}</td>
                <td className="px-3 py-2 text-right font-mono whitespace-nowrap">{t.quantity}</td>
                <td className="px-3 py-2 text-right font-mono whitespace-nowrap">{Number(t.price).toFixed(2)}</td>
                <td className="px-3 py-2 font-mono whitespace-nowrap">{t.order_id}</td>
                <td className={`px-3 py-2 text-right font-mono whitespace-nowrap ${pnlClass(t.realized_pnl)}`}>
                  {t.side === 'sell' && t.realized_pnl != null ? usd(t.realized_pnl, true) : '—'}
                </td>
              </tr>
            ))}
            {trades.length === 0 && (
              <tr>
                <td colSpan={7} className="py-6 text-center text-slate-400">
                  暂无成交。保存 Gmail 应用专用密码后点击「立即同步」。
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
