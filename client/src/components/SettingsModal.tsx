import { useEffect, useState } from 'react';
import { CheckCircle2, Loader2, PlugZap, Server, X, XCircle } from 'lucide-react';
import type { AppConfig, ConnectionStatus } from '../types';

interface SettingsModalProps {
  open: boolean;
  config: AppConfig;
  connection: ConnectionStatus | null;
  onClose: () => void;
  onSave: (patch: Partial<AppConfig>) => Promise<ConnectionStatus>;
  onTest: (patch: Partial<AppConfig>) => Promise<ConnectionStatus>;
}

export function SettingsModal({
  open,
  config,
  connection,
  onClose,
  onSave,
  onTest,
}: SettingsModalProps) {
  const [draft, setDraft] = useState<AppConfig>(config);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testResult, setTestResult] = useState<ConnectionStatus | null>(connection);
  const [error, setError] = useState('');

  useEffect(() => {
    if (open) {
      setDraft(config);
      setTestResult(connection);
      setError('');
    }
  }, [open, config, connection]);

  if (!open) return null;

  const handleTest = async () => {
    setTesting(true);
    setError('');
    try {
      const res = await onTest(draft);
      setTestResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setTesting(false);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError('');
    try {
      const res = await onSave(draft);
      setTestResult(res);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-sm">
      <div className="w-full max-w-xl rounded-2xl border border-slate-200 bg-white shadow-2xl dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4 dark:border-slate-800">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/10 text-sky-600 dark:text-sky-400">
              <Server className="h-4 w-4" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                SnowLuma 连接与工作台配置
              </h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                对接 SnowLuma OneBot v11 HTTP 接口，或切换本地 Mock 演示模式
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSave} className="space-y-4 p-5">
          {/* Mode selector */}
          <div className="grid grid-cols-2 gap-2.5">
            <button
              type="button"
              onClick={() => setDraft((d) => ({ ...d, mode: 'snowluma' }))}
              className={`rounded-xl border p-3 text-left transition ${
                draft.mode === 'snowluma'
                  ? 'border-sky-500 bg-sky-500/10 ring-1 ring-sky-500/40'
                  : 'border-slate-200 hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-slate-800/60'
              }`}
            >
              <div className="text-xs font-semibold text-slate-900 dark:text-slate-100">
                连接真实 QQNT (SnowLuma)
              </div>
              <div className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                通过 SnowLuma HTTP API 同步操作真实 QQ 账号收藏表情
              </div>
            </button>
            <button
              type="button"
              onClick={() => setDraft((d) => ({ ...d, mode: 'mock' }))}
              className={`rounded-xl border p-3 text-left transition ${
                draft.mode === 'mock'
                  ? 'border-amber-500 bg-amber-500/10 ring-1 ring-amber-500/40'
                  : 'border-slate-200 hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-slate-800/60'
              }`}
            >
              <div className="text-xs font-semibold text-slate-900 dark:text-slate-100">
                本地演示模式 (Mock)
              </div>
              <div className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                无需启动 QQ 客户端，离线体验导出、拖动排序、导入和删除流程
              </div>
            </button>
          </div>

          {draft.mode === 'snowluma' && (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="block">
                <span className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                  SnowLuma HTTP 地址
                </span>
                <input
                  type="url"
                  value={draft.snowlumaUrl}
                  onChange={(e) => setDraft((d) => ({ ...d, snowlumaUrl: e.target.value }))}
                  placeholder="http://127.0.0.1:3000"
                  className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900 outline-none focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
                />
              </label>

              <label className="block">
                <span className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                  Access Token（可选）
                </span>
                <input
                  type="password"
                  value={draft.accessToken}
                  onChange={(e) => setDraft((d) => ({ ...d, accessToken: e.target.value }))}
                  placeholder="Bearer Token（若未配置可留空）"
                  className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900 outline-none focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
                />
              </label>
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                默认拉取数量上限
              </span>
              <input
                type="number"
                min={1}
                max={2000}
                value={draft.defaultFetchCount}
                onChange={(e) =>
                  setDraft((d) => ({ ...d, defaultFetchCount: Number(e.target.value) || 500 }))
                }
                className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900 outline-none focus:border-sky-500 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
            </label>

            <label className="block">
              <span className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                批量操作间隔 (ms)
              </span>
              <input
                type="number"
                min={0}
                max={5000}
                value={draft.requestDelayMs}
                onChange={(e) =>
                  setDraft((d) => ({ ...d, requestDelayMs: Math.max(0, Number(e.target.value) || 0) }))
                }
                className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900 outline-none focus:border-sky-500 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
            </label>

            <label className="block">
              <span className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                单次请求超时 (ms)
              </span>
              <input
                type="number"
                min={1000}
                max={120000}
                value={draft.timeoutMs}
                onChange={(e) =>
                  setDraft((d) => ({ ...d, timeoutMs: Number(e.target.value) || 15000 }))
                }
                className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900 outline-none focus:border-sky-500 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
            </label>
          </div>

          <label className="block">
            <span className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
              默认本地导出文件夹路径
            </span>
            <input
              type="text"
              value={draft.defaultExportDir}
              onChange={(e) => setDraft((d) => ({ ...d, defaultExportDir: e.target.value }))}
              placeholder="E:\Code\projects\MemeManager\exports"
              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900 outline-none focus:border-sky-500 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            />
          </label>

          {/* Status Feedback */}
          {(testResult || error) && (
            <div
              className={`flex items-start gap-2.5 rounded-xl border px-3.5 py-2.5 text-xs ${
                error || !testResult?.online
                  ? 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
                  : 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
              }`}
            >
              {error || !testResult?.online ? (
                <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
              ) : (
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
              )}
              <div>
                <div className="font-medium">
                  {error
                    ? '检测失败'
                    : testResult?.online
                      ? `连接成功 · ${testResult.nickname || 'QQ'} (${testResult.uin})`
                      : '连接不可用'}
                </div>
                <div className="mt-0.5 opacity-90">{error || testResult?.message}</div>
              </div>
            </div>
          )}

          <div className="flex items-center justify-between pt-2">
            <button
              type="button"
              onClick={handleTest}
              disabled={testing}
              className="flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              {testing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <PlugZap className="h-3.5 w-3.5" />}
              <span>测试连接</span>
            </button>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onClose}
                className="rounded-xl px-4 py-2 text-xs font-medium text-slate-600 transition hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
              >
                取消
              </button>
              <button
                type="submit"
                disabled={saving}
                className="flex items-center gap-1.5 rounded-xl bg-sky-600 px-4 py-2 text-xs font-semibold text-white shadow-sm transition hover:bg-sky-500 disabled:opacity-60"
              >
                {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                <span>保存并应用</span>
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}
