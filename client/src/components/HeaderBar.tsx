import {
  Activity,
  ArrowDownToLine,
  ArrowUpFromLine,
  Columns3,
  Layers,
  Moon,
  RefreshCw,
  Settings,
  Sun,
  Wifi,
  WifiOff,
} from 'lucide-react';
import type { BatchJob, ConnectionStatus, ViewLayoutMode } from '../types';

interface HeaderBarProps {
  connection: ConnectionStatus | null;
  testingConnection: boolean;
  viewMode: ViewLayoutMode;
  onChangeViewMode: (mode: ViewLayoutMode) => void;
  dark: boolean;
  onToggleDark: () => void;
  onOpenSettings: () => void;
  onRefreshConnection: () => void;
  activeJobs: BatchJob[];
  totalJobs: number;
  onOpenJobs: () => void;
  counts: {
    qq: number;
    workspace: number;
    upload: number;
  };
}

export function HeaderBar({
  connection,
  testingConnection,
  viewMode,
  onChangeViewMode,
  dark,
  onToggleDark,
  onOpenSettings,
  onRefreshConnection,
  activeJobs,
  totalJobs,
  onOpenJobs,
  counts,
}: HeaderBarProps) {
  const isMock = connection?.mode === 'mock';
  const isOnline = Boolean(connection?.online);
  const runningJob = activeJobs[0];

  const tabs: Array<{ id: ViewLayoutMode; label: string; badge?: number; icon: typeof Columns3 }> = [
    { id: 'split', label: '三区工作台', icon: Columns3 },
    { id: 'export', label: '导出区', badge: counts.qq, icon: ArrowDownToLine },
    { id: 'workspace', label: '工作区', badge: counts.workspace, icon: Layers },
    { id: 'upload', label: '上传区', badge: counts.upload, icon: ArrowUpFromLine },
  ];

  return (
    <header className="sticky top-0 z-30 border-b border-slate-200/80 bg-white/85 backdrop-blur-md dark:border-slate-800/80 dark:bg-slate-950/85">
      <div className="mx-auto flex max-w-[1920px] flex-wrap items-center justify-between gap-3 px-4 py-2.5">
        {/* Brand */}
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-sky-500 via-blue-600 to-indigo-600 text-white shadow-sm shadow-sky-500/25">
            <Layers className="h-5 w-5" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-base font-semibold tracking-tight text-slate-900 dark:text-slate-100">
                MemeManager
              </h1>
              <span className="rounded-full bg-sky-500/10 px-2 py-0.5 text-[11px] font-medium text-sky-600 dark:text-sky-400">
                QQNT 表情工坊
              </span>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              导出 · 拖拽排序 · 批量导入与清理
            </p>
          </div>
        </div>

        {/* View Mode Switcher */}
        <nav className="flex items-center rounded-xl border border-slate-200 bg-slate-100/80 p-1 dark:border-slate-800 dark:bg-slate-900/90">
          {tabs.map((tab) => {
            const Icon = tab.icon;
            const active = viewMode === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => onChangeViewMode(tab.id)}
                className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-all ${
                  active
                    ? 'bg-white text-slate-900 shadow-sm dark:bg-slate-800 dark:text-white'
                    : 'text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{tab.label}</span>
                {tab.badge !== undefined && (
                  <span
                    className={`rounded-full px-1.5 py-0.2 text-[10px] tabular-nums ${
                      active
                        ? 'bg-sky-500/15 text-sky-600 dark:text-sky-400'
                        : 'bg-slate-200/80 text-slate-600 dark:bg-slate-800 dark:text-slate-400'
                    }`}
                  >
                    {tab.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        {/* Right Controls */}
        <div className="flex items-center gap-2">
          {/* Connection Pill */}
          <div className="flex items-center rounded-xl border border-slate-200 bg-slate-50/90 pl-2.5 pr-1 py-1 text-xs dark:border-slate-800 dark:bg-slate-900">
            <button
              type="button"
              onClick={onOpenSettings}
              className="flex items-center gap-2 pr-2 text-left transition hover:opacity-85"
              title={connection?.message || '点击配置 SnowLuma 连接'}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  isOnline
                    ? isMock
                      ? 'bg-amber-500 shadow-[0_0_8px_rgba(245,158,11,0.65)]'
                      : 'bg-emerald-500 shadow-[0_0_8px_rgba(16,185,129,0.65)]'
                    : 'bg-rose-500'
                }`}
              />
              {isOnline ? (
                <Wifi className="h-3.5 w-3.5 text-slate-500 dark:text-slate-400" />
              ) : (
                <WifiOff className="h-3.5 w-3.5 text-rose-500" />
              )}
              <span className="max-w-[180px] truncate font-medium text-slate-700 dark:text-slate-200">
                {isMock
                  ? `Mock 演示 (${connection?.uin || '10001'})`
                  : isOnline
                    ? `${connection?.nickname || 'QQ'} (${connection?.uin})`
                    : '未连接 SnowLuma'}
              </span>
            </button>
            <button
              type="button"
              onClick={onRefreshConnection}
              disabled={testingConnection}
              className="rounded-lg p-1 text-slate-500 transition hover:bg-slate-200/70 hover:text-slate-800 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-200"
              title="重新检测连接"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${testingConnection ? 'animate-spin' : ''}`} />
            </button>
          </div>

          {/* Job Monitor Button */}
          <button
            type="button"
            onClick={onOpenJobs}
            className={`relative flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium transition ${
              runningJob
                ? 'border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300'
                : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800'
            }`}
          >
            <Activity className={`h-3.5 w-3.5 ${runningJob ? 'animate-pulse text-sky-500' : ''}`} />
            <span>
              {runningJob
                ? `执行中 ${runningJob.completed}/${runningJob.total}`
                : `任务记录 (${totalJobs})`}
            </span>
          </button>

          {/* Settings */}
          <button
            type="button"
            onClick={onOpenSettings}
            className="rounded-xl border border-slate-200 bg-white p-2 text-slate-600 transition hover:bg-slate-50 hover:text-slate-900 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
            title="连接与运行设置"
          >
            <Settings className="h-4 w-4" />
          </button>

          {/* Theme Toggle */}
          <button
            type="button"
            onClick={onToggleDark}
            className="rounded-xl border border-slate-200 bg-white p-2 text-slate-600 transition hover:bg-slate-50 hover:text-slate-900 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
            title={dark ? '切换到浅色模式' : '切换到深色模式'}
          >
            {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
        </div>
      </div>
    </header>
  );
}
