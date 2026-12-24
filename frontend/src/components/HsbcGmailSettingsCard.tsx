import React, { useCallback, useEffect, useState } from 'react';
import { Link2, Mail, Save, Unplug } from 'lucide-react';
import { api } from '../api';
import type { HsbcGmailStatus } from '../types';

interface Props {
  onNotify: (msg: string) => void;
}

export const HsbcGmailSettingsCard: React.FC<Props> = ({ onNotify }) => {
  const [gmail, setGmail] = useState<HsbcGmailStatus | null>(null);
  const [imapEmail, setImapEmail] = useState('');
  const [imapPassword, setImapPassword] = useState('');
  const [imapBusy, setImapBusy] = useState(false);
  const [loading, setLoading] = useState(true);

  const applyGmail = useCallback((next: HsbcGmailStatus) => {
    setGmail(next);
    const savedEmail = next.imap?.email || '';
    if (savedEmail) setImapEmail(savedEmail);
  }, []);

  const loadStatus = useCallback(async () => {
    setLoading(true);
    try {
      const status = await api.getHsbcStatus();
      applyGmail(status.gmail);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '加载 Gmail 配置失败');
    } finally {
      setLoading(false);
    }
  }, [applyGmail, onNotify]);

  useEffect(() => {
    loadStatus();
    const params = new URLSearchParams(window.location.search);
    const flag = params.get('hsbc_gmail');
    if (flag === 'connected') onNotify('Gmail 已连接，可以立即同步汇丰成交');
    if (flag === 'error') onNotify('Gmail 授权未完成，请重试');
  }, [loadStatus, onNotify]);

  const handleSaveImap = async () => {
    setImapBusy(true);
    try {
      await api.saveHsbcImap({ email: imapEmail, app_password: imapPassword });
      setImapPassword('');
      onNotify('已保存 Gmail IMAP 应用专用密码');
      await loadStatus();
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
      await loadStatus();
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
      await loadStatus();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '断开 IMAP 失败');
    } finally {
      setImapBusy(false);
    }
  };

  const handleConnectOauth = async () => {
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
      await loadStatus();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '断开失败');
    }
  };

  const imap = gmail?.imap;
  const oauthConfigured = Boolean(gmail?.oauth_configured || gmail?.oauth?.configured);
  const imapConnected = Boolean(imap?.configured || gmail?.mode === 'imap');
  const connectionLabel = gmail?.connected
    ? `已连接 ${gmail.email || ''}`.trim()
    : '未配置邮箱';
  const passwordStatus = imap?.password_set
    ? `已保存 ${imap.password_masked || '****************'}`
    : '尚未保存应用专用密码';

  return (
    <div className="rounded-2xl border border-slate-200/80 bg-white p-6 shadow-xs space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
        <div className="flex items-start gap-2">
          <Mail className="mt-0.5 h-5 w-5 shrink-0 text-indigo-600" />
          <div>
            <h3 className="text-base font-semibold text-slate-900">Gmail 邮箱配置（汇丰美股网格成交通知同步）</h3>
            <p className="text-xs text-slate-500">
              使用 Gmail 应用专用密码通过 IMAP 只读拉取汇丰香港「全部執行」成交通知。凭据只保存在本机，页面不会回显明文密码。
            </p>
          </div>
        </div>
      </div>

      {loading && <p className="text-xs text-slate-500">正在加载邮箱配置...</p>}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 text-xs">
        <div className="rounded-xl bg-slate-50 px-3 py-2.5">
          <div className="text-slate-400">连接状态</div>
          <div className="mt-1 font-medium text-slate-800">{connectionLabel}</div>
        </div>
        <div className="rounded-xl bg-slate-50 px-3 py-2.5">
          <div className="text-slate-400">应用专用密码</div>
          <div className="mt-1 font-medium font-mono text-slate-800">{passwordStatus}</div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div>
          <label className="block text-xs font-medium text-slate-700 mb-1">Gmail 邮箱</label>
          <input
            type="email"
            value={imapEmail}
            onChange={(e) => setImapEmail(e.target.value)}
            placeholder="your.name@gmail.com"
            autoComplete="username"
            className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-indigo-500"
          />
        </div>
        <div>
          <label className="block text-xs font-medium text-slate-700 mb-1">16 位应用专用密码</label>
          <input
            type="password"
            value={imapPassword}
            onChange={(e) => setImapPassword(e.target.value)}
            placeholder={imap?.password_set ? `已保存 ${imap.password_masked || '****************'}` : '16 位密码，空格会自动忽略'}
            autoComplete="new-password"
            className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm font-mono outline-none focus:border-indigo-500"
          />
        </div>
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
          className="inline-flex items-center gap-1.5 rounded-xl border border-indigo-200 bg-indigo-50 px-3.5 py-2 text-xs font-medium text-indigo-700 hover:bg-indigo-100 disabled:opacity-60 cursor-pointer"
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
            断开
          </button>
        )}
      </div>

      {imap?.last_test_message && (
        <p className={`text-[11px] ${imap.last_test_ok ? 'text-emerald-600' : 'text-rose-600'}`}>{imap.last_test_message}</p>
      )}

      {oauthConfigured && (
        <div className="rounded-xl border border-dashed border-slate-200 px-3.5 py-3 space-y-2">
          <div className="text-xs font-semibold text-slate-800">可选：Google OAuth 只读授权</div>
          <p className="text-[11px] text-slate-500">
            仅在已配置 Google OAuth 环境变量时显示。若同时保存了 IMAP 凭据，同步会优先使用 IMAP。
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handleConnectOauth}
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
            {gmail?.oauth_connected && (
              <span className="text-[11px] text-slate-500">OAuth 已连接 {gmail.oauth?.email || gmail.email || ''}</span>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
