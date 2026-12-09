import { useState } from 'react';
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Pause,
  Play,
  Square,
  X,
  XCircle,
} from 'lucide-react';
import type { BatchJob } from '../types';

interface JobMonitorDrawerProps {
  open: boolean;
  jobs: BatchJob[];
  onClose: () => void;
  onControl: (id: string, action: 'pause' | 'resume' | 'cancel') => Promise<void>;
}

const KIND_LABELS: Record<BatchJob['kind'], string> = {
  delete: '批量删除 QQ 收藏',
  upload: '批量导入到 QQ 收藏',
  reorder: '同步工作区排序到 QQ',
  'export-dir': '导出收藏表情到本地目录',
};

const STATUS_BADGES: Record<BatchJob['status'], { label: string; cls: string }> = {
  running: {
    label: '执行中',
    cls: 'bg-sky-500/15 text-sky-600 dark:text-sky-400',
  },
  paused: {
    label: '已暂停',
    cls: 'bg-amber-500/15 text-amber-600 dark:text-amber-400',
  },
  completed: {
    label: '已完成',
    cls: 'bg-emerald-500/15 text-emerald-600 dark:text-emerald-400',
  },
  cancelled: {
    label: '已取消',
    cls: 'bg-slate-500/15 text-slate-600 dark:text-slate-400',
  },
  failed: {
    label: '失败',
    cls: 'bg-rose-500/15 text-rose-600 dark:text-rose-400',
  },
};

export function JobMonitorDrawer({ open, jobs, onClose, onControl }: JobMonitorDrawerProps) {
  const [expandedId, setExpandedId] = useState<string | null>(null);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-950/50 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        className="flex h-full w-full max-w-lg flex-col border-l border-slate-200 bg-white shadow-2xl dark:border-slate-800 dark:bg-slate-950"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4 dark:border-slate-800">
          <div>
            <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
              批量任务监控中心
            </h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              实时跟踪批量上传、删除、排序与本地导出队列
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-3 overflow-y-auto p-4">
          {jobs.length === 0 ? (
            <div className="flex h-52 flex-col items-center justify-center rounded-2xl border border-dashed border-slate-200 text-xs text-slate-400 dark:border-slate-800">
              暂无批量任务记录
            </div>
          ) : (
            jobs.map((job) => {
              const badge = STATUS_BADGES[job.status];
              const percent = job.total > 0 ? Math.round((job.completed / job.total) * 100) : 100;
              const isExpanded = expandedId === job.id || job.status === 'running';
              const isActive = job.status === 'running' || job.status === 'paused';

              return (
                <div
                  key={job.id}
                  className="rounded-2xl border border-slate-200 bg-slate-50/60 p-3.5 dark:border-slate-800 dark:bg-slate-900/60"
                >
                  <div className="flex items-start justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => setExpandedId(isExpanded ? null : job.id)}
                      className="flex items-center gap-1.5 text-left"
                    >
                      {isExpanded ? (
                        <ChevronDown className="h-4 w-4 text-slate-400" />
                      ) : (
                        <ChevronRight className="h-4 w-4 text-slate-400" />
                      )}
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-semibold text-slate-900 dark:text-slate-100">
                            {KIND_LABELS[job.kind]}
                          </span>
                          <span className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${badge.cls}`}>
                            {badge.label}
                          </span>
                        </div>
                        <div className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                          {new Date(job.createdAt).toLocaleTimeString()} · 进度 {job.completed}/{job.total}（成功 {job.succeeded}
                          {job.skipped > 0 ? ` / 跳过 ${job.skipped}` : ''}
                          {job.failed > 0 ? ` / 失败 ${job.failed}` : ''}）
                        </div>
                      </div>
                    </button>

                    {isActive && (
                      <div className="flex items-center gap-1">
                        {job.status === 'running' ? (
                          <button
                            type="button"
                            onClick={() => onControl(job.id, 'pause')}
                            className="rounded-lg border border-slate-200 bg-white p-1.5 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                            title="暂停"
                          >
                            <Pause className="h-3.5 w-3.5" />
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => onControl(job.id, 'resume')}
                            className="rounded-lg border border-sky-500/40 bg-sky-500/10 p-1.5 text-sky-600 hover:bg-sky-500/20 dark:text-sky-400"
                            title="继续"
                          >
                            <Play className="h-3.5 w-3.5" />
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => onControl(job.id, 'cancel')}
                          className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-1.5 text-rose-600 hover:bg-rose-500/20 dark:text-rose-400"
                          title="取消任务"
                        >
                          <Square className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    )}
                  </div>

                  {/* Progress bar */}
                  <div className="mt-2.5">
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
                      <div
                        className={`h-full transition-all duration-300 ${
                          job.failed > 0 && job.status === 'failed'
                            ? 'bg-rose-500'
                            : job.status === 'completed'
                              ? 'bg-emerald-500'
                              : 'bg-sky-500'
                        }`}
                        style={{ width: `${percent}%` }}
                      />
                    </div>
                    {job.currentLabel && (
                      <div className="mt-1 truncate text-[11px] text-slate-500 dark:text-slate-400">
                        当前：{job.currentLabel}
                      </div>
                    )}
                  </div>

                  {/* Expanded logs */}
                  {isExpanded && (
                    <div className="mt-3 space-y-2 border-t border-slate-200/80 pt-2.5 dark:border-slate-800">
                      {job.errors.length > 0 && (
                        <div className="rounded-xl bg-rose-500/10 p-2 text-[11px] text-rose-700 dark:text-rose-300">
                          <div className="mb-1 flex items-center gap-1 font-semibold">
                            <XCircle className="h-3.5 w-3.5" />
                            <span>失败列表 ({job.errors.length})</span>
                          </div>
                          <ul className="max-h-24 space-y-0.5 overflow-y-auto">
                            {job.errors.map((err, i) => (
                              <li key={`${err.itemId}-${i}`} className="truncate">
                                • {err.label}: {err.error}
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}

                      <div className="max-h-40 space-y-1 overflow-y-auto rounded-xl bg-slate-900 p-2.5 font-mono text-[11px] text-slate-300">
                        {job.logs.slice(-40).map((entry, idx) => (
                          <div
                            key={`${entry.time}-${idx}`}
                            className={
                              entry.level === 'error'
                                ? 'text-rose-400'
                                : entry.level === 'warn'
                                  ? 'text-amber-300'
                                  : 'text-slate-300'
                            }
                          >
                            <span className="mr-2 opacity-50">
                              {new Date(entry.time).toLocaleTimeString()}
                            </span>
                            <span>{entry.message}</span>
                          </div>
                        ))}
                      </div>

                      {job.status === 'completed' && typeof job.resultMeta?.targetDir === 'string' && (
                        <div className="flex items-center gap-1.5 text-[11px] text-emerald-600 dark:text-emerald-400">
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          <span className="truncate">导出目录：{job.resultMeta.targetDir}</span>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
