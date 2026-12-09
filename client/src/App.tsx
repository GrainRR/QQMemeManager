import { useCallback, useEffect, useMemo, useState } from 'react';
import { AlertCircle, CheckCircle2, Info, Sparkles, X } from 'lucide-react';
import { api } from './api';
import { ConfirmDialog } from './components/ConfirmDialog';
import { DirPromptModal } from './components/DirPromptModal';
import { ExportZone } from './components/ExportZone';
import { HeaderBar } from './components/HeaderBar';
import { JobMonitorDrawer } from './components/JobMonitorDrawer';
import { LightboxModal, type PreviewTarget } from './components/LightboxModal';
import { SettingsModal } from './components/SettingsModal';
import { UploadZone } from './components/UploadZone';
import { WorkspaceZone } from './components/WorkspaceZone';
import type {
  AppConfig,
  BatchJob,
  ConnectionStatus,
  QQFaceItem,
  StagedItem,
  UploadQueueItem,
  ViewLayoutMode,
} from './types';

interface ToastMessage {
  id: number;
  kind: 'info' | 'success' | 'error';
  text: string;
}

const DEFAULT_CONFIG: AppConfig = {
  mode: 'snowluma',
  snowlumaUrl: 'http://127.0.0.1:3000',
  accessToken: '',
  defaultFetchCount: 500,
  defaultExportDir: '',
  requestDelayMs: 180,
  timeoutMs: 15000,
};

export default function App() {
  const [dark, setDark] = useState<boolean>(() => {
    const saved = localStorage.getItem('mememanager-theme');
    return saved ? saved === 'dark' : true;
  });
  const [viewMode, setViewMode] = useState<ViewLayoutMode>('split');

  const [config, setConfig] = useState<AppConfig>(DEFAULT_CONFIG);
  const [connection, setConnection] = useState<ConnectionStatus | null>(null);
  const [testingConnection, setTestingConnection] = useState(false);

  const [qqFaces, setQqFaces] = useState<QQFaceItem[]>([]);
  const [qqLoading, setQqLoading] = useState(false);
  const [qqError, setQqError] = useState('');
  const [selectedQQIds, setSelectedQQIds] = useState<Set<string>>(new Set());

  const [workspaceItems, setWorkspaceItems] = useState<StagedItem[]>([]);
  const [uploadQueue, setUploadQueue] = useState<UploadQueueItem[]>([]);

  const [jobs, setJobs] = useState<BatchJob[]>([]);
  const [jobsOpen, setJobsOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [previewTarget, setPreviewTarget] = useState<PreviewTarget | null>(null);

  const [confirmState, setConfirmState] = useState<{
    open: boolean;
    title: string;
    description: string;
    confirmLabel: string;
    danger: boolean;
    onConfirm: () => void;
  }>({
    open: false,
    title: '',
    description: '',
    confirmLabel: '确认',
    danger: false,
    onConfirm: () => undefined,
  });

  const [dirModal, setDirModal] = useState<{
    open: boolean;
    purpose: 'export' | 'scan-workspace' | 'scan-upload';
    emojiIds?: string[];
  }>({ open: false, purpose: 'export' });

  const [toasts, setToasts] = useState<ToastMessage[]>([]);

  const notify = useCallback((kind: ToastMessage['kind'], text: string) => {
    const id = Date.now() + Math.floor(Math.random() * 1000);
    setToasts((prev) => [...prev.slice(-3), { id, kind, text }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 4000);
  }, []);

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark);
    localStorage.setItem('mememanager-theme', dark ? 'dark' : 'light');
  }, [dark]);

  const refreshQQFaces = useCallback(async (fetchCount?: number) => {
    setQqLoading(true);
    setQqError('');
    try {
      const res = await api.fetchQQFaces(fetchCount);
      setQqFaces(res.items);
      setSelectedQQIds((prev) => {
        const valid = new Set(res.items.map((x) => x.emojiId));
        return new Set([...prev].filter((id) => valid.has(id)));
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setQqError(msg);
    } finally {
      setQqLoading(false);
    }
  }, []);

  const refreshWorkspace = useCallback(async () => {
    const res = await api.getWorkspace();
    setWorkspaceItems(res.state.workspaceItems);
    setUploadQueue(res.state.uploadQueue);
  }, []);

  const refreshConnectionAndData = useCallback(async () => {
    setTestingConnection(true);
    try {
      const [cfgRes, wsRes, jobsRes] = await Promise.all([
        api.getConfig(),
        api.getWorkspace(),
        api.listJobs(),
      ]);
      setConfig(cfgRes.config);
      setWorkspaceItems(wsRes.state.workspaceItems);
      setUploadQueue(wsRes.state.uploadQueue);
      setJobs(jobsRes.jobs);

      const connRes = await api.testConnection();
      setConnection(connRes.connection);
      if (connRes.connection.online) {
        await refreshQQFaces(cfgRes.config.defaultFetchCount);
      }
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    } finally {
      setTestingConnection(false);
    }
  }, [notify, refreshQQFaces]);

  useEffect(() => {
    void refreshConnectionAndData();
  }, [refreshConnectionAndData]);

  // Poll active jobs
  const activeJobs = useMemo(
    () => jobs.filter((j) => j.status === 'running' || j.status === 'paused'),
    [jobs],
  );

  useEffect(() => {
    if (activeJobs.length === 0) return;
    const prevRunningIds = new Set(activeJobs.map((j) => j.id));
    const timer = setInterval(() => {
      void (async () => {
        try {
          const res = await api.listJobs();
          setJobs(res.jobs);
          await refreshWorkspace();
          const stillRunning = res.jobs.some((j) => j.status === 'running' || j.status === 'paused');
          const finishedAny = res.jobs.some(
            (j) =>
              prevRunningIds.has(j.id) &&
              j.status !== 'running' &&
              j.status !== 'paused' &&
              (j.kind === 'delete' || j.kind === 'upload' || j.kind === 'reorder'),
          );
          if (finishedAny) {
            await refreshQQFaces(config.defaultFetchCount);
          }
          if (!stillRunning) {
            clearInterval(timer);
          }
        } catch {
          // Ignore transient polling failures
        }
      })();
    }, 600);
    return () => clearInterval(timer);
  }, [activeJobs, config.defaultFetchCount, refreshQQFaces, refreshWorkspace]);

  // Global Escape key handler for modals & drawers
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (previewTarget) setPreviewTarget(null);
      else if (confirmState.open) setConfirmState((s) => ({ ...s, open: false }));
      else if (dirModal.open) setDirModal((d) => ({ ...d, open: false }));
      else if (settingsOpen) setSettingsOpen(false);
      else if (jobsOpen) setJobsOpen(false);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [previewTarget, confirmState.open, dirModal.open, settingsOpen, jobsOpen]);

  // Global clipboard paste handler for images
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')) return;
      const items = e.clipboardData?.items;
      if (!items) return;
      const files: File[] = [];
      for (const item of Array.from(items)) {
        if (item.kind === 'file' && item.type.startsWith('image/')) {
          const file = item.getAsFile();
          if (file) files.push(file);
        }
      }
      if (files.length === 0) return;
      e.preventDefault();
      if (viewMode === 'workspace') {
        void stageFilesToWorkspace(files);
      } else {
        void stageFilesToUpload(files);
      }
    };
    window.addEventListener('paste', onPaste);
    return () => window.removeEventListener('paste', onPaste);
  });

  const trackNewJob = (job: BatchJob) => {
    setJobs((prev) => [job, ...prev.filter((j) => j.id !== job.id)]);
  };

  const stageFilesToWorkspace = async (files: File[]) => {
    try {
      const staged: StagedItem[] = [];
      for (const file of files) {
        staged.push(await api.stageBrowserFile(file));
      }
      const existingKeys = new Set(workspaceItems.map((x) => x.emojiId || x.md5));
      const deduped = staged.filter((item) => {
        if (existingKeys.has(item.md5)) return false;
        existingKeys.add(item.md5);
        return true;
      });
      const res = await api.setWorkspaceItems([...workspaceItems, ...deduped]);
      setWorkspaceItems(res.state.workspaceItems);
      notify('success', `已添加 ${deduped.length} 张图片到工作区`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const stageFilesToUpload = async (files: File[]) => {
    try {
      const staged: UploadQueueItem[] = [];
      for (const file of files) {
        const item = await api.stageBrowserFile(file);
        staged.push({ ...item, status: 'pending' });
      }
      const res = await api.setUploadQueue([...uploadQueue, ...staged]);
      setUploadQueue(res.state.uploadQueue);
      notify('success', `已加入 ${staged.length} 张图片到上传队列`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleSaveConfig = async (patch: Partial<AppConfig>) => {
    const res = await api.updateConfig(patch);
    setConfig(res.config);
    setConnection(res.connection);
    if (res.connection.online) {
      await refreshQQFaces(res.config.defaultFetchCount);
    } else {
      setQqFaces([]);
    }
    notify('success', '配置已保存');
    return res.connection;
  };

  const handleTestConnection = async (patch: Partial<AppConfig>) => {
    const res = await api.testConnection(patch);
    setConfig(res.config);
    setConnection(res.connection);
    return res.connection;
  };

  const handleQuickSwitchMock = async () => {
    await handleSaveConfig({ mode: 'mock' });
  };

  const handleBatchDelete = (emojiIds: string[]) => {
    setConfirmState({
      open: true,
      title: `确认从 QQ 收藏夹删除 ${emojiIds.length} 个表情？`,
      description:
        '此操作将调用 SnowLuma delete_custom_face 接口直接移除 QQ 账号云端收藏表情。\n建议先点击「导出ZIP」做好本地备份后再删除。',
      confirmLabel: `确认删除 (${emojiIds.length})`,
      danger: true,
      onConfirm: () => {
        setConfirmState((s) => ({ ...s, open: false }));
        void (async () => {
          try {
            const res = await api.deleteQQFaces(emojiIds);
            trackNewJob(res.job);
            setSelectedQQIds(new Set());
            notify('info', `已启动批量删除任务 (${emojiIds.length} 项)`);
          } catch (err) {
            notify('error', err instanceof Error ? err.message : String(err));
          }
        })();
      },
    });
  };

  const handleSyncOrderToQQ = async () => {
    const qqOrderIds = workspaceItems
      .filter((x) => x.source === 'qq' && x.emojiId)
      .map((x) => x.emojiId!);
    if (qqOrderIds.length === 0) return;

    const descUpdates: Record<string, string> = {};
    const qqMap = new Map(qqFaces.map((f) => [f.emojiId, f.desc]));
    for (const item of workspaceItems) {
      if (item.source === 'qq' && item.emojiId) {
        const oldDesc = qqMap.get(item.emojiId);
        if (oldDesc !== undefined && oldDesc !== item.desc) {
          descUpdates[item.emojiId] = item.desc;
        }
      }
    }

    try {
      const planRes = await api.planReorder(qqOrderIds);
      const localCount = workspaceItems.filter((x) => x.source === 'local').length;
      const moveCount = planRes.plan.moves.length;
      const remarkCount = Object.keys(descUpdates).length;

      if (moveCount === 0 && remarkCount === 0) {
        notify('info', '工作区中的 QQ 表情顺序与备注已和云端一致，无需同步');
        return;
      }

      const localTip =
        localCount > 0
          ? `\n\n注意：工作区中还有 ${localCount} 张本地新图尚未导入 QQ，本次仅同步已有的 ${qqOrderIds.length} 张 QQ 表情顺序。`
          : '';

      setConfirmState({
        open: true,
        title: '确认同步工作区排序到 QQ 收藏夹？',
        description:
          `系统已规划最短移动方案：\n` +
          `• 保留尾部有序表情：${planRes.plan.preservedSuffixCount} 个（无需移动）\n` +
          `• 需执行置顶操作 (move_custom_face_to_front)：${moveCount} 次\n` +
          `• 需更新备注 (modify_custom_face)：${remarkCount} 条` +
          localTip,
        confirmLabel: '开始同步排序',
        danger: false,
        onConfirm: () => {
          setConfirmState((s) => ({ ...s, open: false }));
          void (async () => {
            try {
              const res = await api.syncReorder(qqOrderIds, descUpdates);
              trackNewJob(res.job);
              notify('info', '已启动排序同步任务');
            } catch (err) {
              notify('error', err instanceof Error ? err.message : String(err));
            }
          })();
        },
      });
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleDirModalConfirm = async (folderPath: string, extraChecked: boolean) => {
    const purpose = dirModal.purpose;
    const emojiIds = dirModal.emojiIds;
    setDirModal((d) => ({ ...d, open: false }));

    try {
      if (purpose === 'export') {
        const res = await api.exportToDir({
          targetDir: folderPath,
          emojiIds,
          includeIndexPrefix: extraChecked,
          writeManifest: true,
        });
        trackNewJob(res.job);
        notify('info', `已启动本地导出任务 -> ${folderPath}`);
      } else {
        const target = purpose === 'scan-workspace' ? 'workspace' : 'upload';
        const res = await api.scanLocalDir(folderPath, target);
        setWorkspaceItems(res.workspace.workspaceItems);
        setUploadQueue(res.workspace.uploadQueue);
        notify(
          'success',
          `已从目录加载 ${res.importedCount} 张图片${res.skippedCount > 0 ? `（跳过非图片 ${res.skippedCount} 项）` : ''}`,
        );
      }
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const runningJob = activeJobs[0];

  return (
    <div className="min-h-screen bg-slate-100 text-slate-900 transition-colors dark:bg-slate-950 dark:text-slate-100">
      <HeaderBar
        connection={connection}
        testingConnection={testingConnection}
        viewMode={viewMode}
        onChangeViewMode={setViewMode}
        dark={dark}
        onToggleDark={() => setDark((d) => !d)}
        onOpenSettings={() => setSettingsOpen(true)}
        onRefreshConnection={() => void refreshConnectionAndData()}
        activeJobs={activeJobs}
        totalJobs={jobs.length}
        onOpenJobs={() => setJobsOpen(true)}
        counts={{
          qq: qqFaces.length,
          workspace: workspaceItems.length,
          upload: uploadQueue.length,
        }}
      />

      {/* Offline Helper Banner */}
      {connection && !connection.online && (
        <div className="mx-auto mt-3 max-w-[1920px] px-4">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-amber-500/30 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-800 dark:text-amber-200">
            <div className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0 text-amber-500" />
              <span>
                尚未连接到本地 SnowLuma 服务（<code>{config.snowlumaUrl}</code>）。请先启动 SnowLuma 并登录 QQNT，或点击右侧先体验离线演示模式。
              </span>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setSettingsOpen(true)}
                className="rounded-lg border border-amber-500/40 bg-white/80 px-3 py-1 font-medium text-amber-900 hover:bg-white dark:bg-slate-900 dark:text-amber-200"
              >
                配置连接
              </button>
              <button
                type="button"
                onClick={() => void handleQuickSwitchMock()}
                className="flex items-center gap-1 rounded-lg bg-amber-600 px-3 py-1 font-semibold text-white hover:bg-amber-500"
              >
                <Sparkles className="h-3.5 w-3.5" />
                <span>切换 Mock 演示模式</span>
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Main Three-Zone Workbench */}
      <main className="mx-auto max-w-[1920px] p-4">
        <div
          className={
            viewMode === 'split'
              ? 'grid grid-cols-1 gap-4 xl:h-[calc(100vh-110px)] xl:grid-cols-12'
              : 'h-[calc(100vh-110px)]'
          }
        >
          {(viewMode === 'split' || viewMode === 'export') && (
            <div className={viewMode === 'split' ? 'min-h-0 xl:col-span-4' : 'h-full'}>
              <ExportZone
                items={qqFaces}
                loading={qqLoading}
                error={qqError}
                selectedIds={selectedQQIds}
                onChangeSelected={setSelectedQQIds}
                onRefreshQQ={() => refreshQQFaces(config.defaultFetchCount)}
                onBatchDelete={handleBatchDelete}
                onExportZip={async (emojiIds) => {
                  try {
                    await api.downloadExportZip(emojiIds);
                    notify('success', 'ZIP 导出包已开始下载');
                  } catch (err) {
                    notify('error', err instanceof Error ? err.message : String(err));
                  }
                }}
                onOpenExportDirModal={(emojiIds) =>
                  setDirModal({ open: true, purpose: 'export', emojiIds })
                }
                onOpenImportExportedDirModal={() =>
                  setDirModal({ open: true, purpose: 'scan-workspace' })
                }
                onSendToWorkspace={async (emojiIds, replace) => {
                  try {
                    const res = await api.loadQQToWorkspace(emojiIds, replace);
                    setWorkspaceItems(res.state.workspaceItems);
                    notify('success', `已将 ${res.added} 个表情送入工作区`);
                  } catch (err) {
                    notify('error', err instanceof Error ? err.message : String(err));
                  }
                }}
                onMoveToFront={async (emojiId) => {
                  try {
                    await api.moveQQFaceToFront(emojiId);
                    await refreshQQFaces(config.defaultFetchCount);
                    notify('success', '已在 QQ 收藏夹中置顶');
                  } catch (err) {
                    notify('error', err instanceof Error ? err.message : String(err));
                  }
                }}
                onModifyDesc={async (emojiId, desc) => {
                  try {
                    await api.modifyQQFace(emojiId, desc);
                    await refreshQQFaces(config.defaultFetchCount);
                    notify('success', '备注已更新');
                  } catch (err) {
                    notify('error', err instanceof Error ? err.message : String(err));
                  }
                }}
                onPreview={setPreviewTarget}
                isExpanded={viewMode === 'export'}
                onToggleExpand={() => setViewMode(viewMode === 'export' ? 'split' : 'export')}
              />
            </div>
          )}

          {(viewMode === 'split' || viewMode === 'workspace') && (
            <div className={viewMode === 'split' ? 'min-h-0 xl:col-span-4' : 'h-full'}>
              <WorkspaceZone
                items={workspaceItems}
                onChangeItems={async (next) => {
                  setWorkspaceItems(next);
                  const res = await api.setWorkspaceItems(next);
                  setWorkspaceItems(res.state.workspaceItems);
                }}
                onStageFiles={stageFilesToWorkspace}
                onOpenScanDirModal={() => setDirModal({ open: true, purpose: 'scan-workspace' })}
                onSyncOrderToQQ={handleSyncOrderToQQ}
                onSendToUpload={async (itemIds, onlyLocal) => {
                  try {
                    const res = await api.sendWorkspaceToUpload({ itemIds, onlyLocal, replace: false });
                    setUploadQueue(res.state.uploadQueue);
                    notify('success', `已送入 ${res.added} 项到上传区`);
                  } catch (err) {
                    notify('error', err instanceof Error ? err.message : String(err));
                  }
                }}
                onPreview={setPreviewTarget}
                isExpanded={viewMode === 'workspace'}
                onToggleExpand={() => setViewMode(viewMode === 'workspace' ? 'split' : 'workspace')}
              />
            </div>
          )}

          {(viewMode === 'split' || viewMode === 'upload') && (
            <div className={viewMode === 'split' ? 'min-h-0 xl:col-span-4' : 'h-full'}>
              <UploadZone
                items={uploadQueue}
                qqFaces={qqFaces}
                onChangeItems={async (next) => {
                  setUploadQueue(next);
                  const res = await api.setUploadQueue(next);
                  setUploadQueue(res.state.uploadQueue);
                }}
                onStageFiles={stageFilesToUpload}
                onOpenScanDirModal={() => setDirModal({ open: true, purpose: 'scan-upload' })}
                onStartUpload={async (options) => {
                  try {
                    const res = await api.startUpload(options);
                    trackNewJob(res.job);
                    notify('info', `已启动批量导入任务 (${res.job.total} 项)`);
                  } catch (err) {
                    notify('error', err instanceof Error ? err.message : String(err));
                  }
                }}
                onPreview={setPreviewTarget}
                isExpanded={viewMode === 'upload'}
                onToggleExpand={() => setViewMode(viewMode === 'upload' ? 'split' : 'upload')}
              />
            </div>
          )}
        </div>
      </main>

      {/* Floating Active Job Bar */}
      {runningJob && !jobsOpen && (
        <button
          type="button"
          onClick={() => setJobsOpen(true)}
          className="fixed bottom-4 right-4 z-40 flex items-center gap-3 rounded-2xl border border-sky-500/40 bg-white/95 px-4 py-2.5 text-xs shadow-xl backdrop-blur-md transition hover:scale-[1.02] dark:bg-slate-900/95"
        >
          <span className="h-2.5 w-2.5 animate-ping rounded-full bg-sky-500" />
          <div className="text-left">
            <div className="font-semibold text-slate-900 dark:text-slate-100">
              正在执行批量任务 ({runningJob.completed}/{runningJob.total})
            </div>
            <div className="max-w-[240px] truncate text-[11px] text-slate-500 dark:text-slate-400">
              {runningJob.currentLabel || '处理中...'}
            </div>
          </div>
        </button>
      )}

      {/* Toast Stack */}
      <div className="pointer-events-none fixed bottom-4 left-4 z-50 space-y-2">
        {toasts.map((toast) => (
          <div
            key={toast.id}
            className={`pointer-events-auto flex items-center gap-2 rounded-xl border px-3.5 py-2.5 text-xs shadow-lg backdrop-blur-md ${
              toast.kind === 'error'
                ? 'border-rose-500/30 bg-rose-950/90 text-rose-100'
                : toast.kind === 'success'
                  ? 'border-emerald-500/30 bg-emerald-950/90 text-emerald-100'
                  : 'border-slate-700 bg-slate-900/95 text-slate-100'
            }`}
          >
            {toast.kind === 'error' ? (
              <AlertCircle className="h-4 w-4 text-rose-400" />
            ) : toast.kind === 'success' ? (
              <CheckCircle2 className="h-4 w-4 text-emerald-400" />
            ) : (
              <Info className="h-4 w-4 text-sky-400" />
            )}
            <span>{toast.text}</span>
            <button
              type="button"
              onClick={() => setToasts((prev) => prev.filter((t) => t.id !== toast.id))}
              className="ml-1 opacity-70 hover:opacity-100"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
      </div>

      {/* Modals & Drawers */}
      <SettingsModal
        open={settingsOpen}
        config={config}
        connection={connection}
        onClose={() => setSettingsOpen(false)}
        onSave={handleSaveConfig}
        onTest={handleTestConnection}
      />

      <JobMonitorDrawer
        open={jobsOpen}
        jobs={jobs}
        onClose={() => setJobsOpen(false)}
        onControl={async (id, action) => {
          const res = await api.controlJob(id, action);
          trackNewJob(res.job);
        }}
      />

      <LightboxModal target={previewTarget} onClose={() => setPreviewTarget(null)} />

      <ConfirmDialog
        open={confirmState.open}
        title={confirmState.title}
        description={confirmState.description}
        confirmLabel={confirmState.confirmLabel}
        danger={confirmState.danger}
        onCancel={() => setConfirmState((s) => ({ ...s, open: false }))}
        onConfirm={confirmState.onConfirm}
      />

      <DirPromptModal
        open={dirModal.open}
        title={
          dirModal.purpose === 'export'
            ? '导出 QQ 收藏表情到本地文件夹'
            : dirModal.purpose === 'scan-workspace'
              ? '从本地文件夹接收 / 导入到工作区'
              : '扫描本地文件夹到上传区'
        }
        subtitle={
          dirModal.purpose === 'export'
            ? '将原图与 manifest.json 元数据清单保存到本机磁盘'
            : '自动识别图片文件及 manifest.json（保留导出顺序与备注）'
        }
        defaultPath={config.defaultExportDir}
        confirmLabel={dirModal.purpose === 'export' ? '开始导出' : '扫描并导入'}
        extraCheckboxLabel={
          dirModal.purpose === 'export' ? '在文件名前添加序号前缀 (如 001_备注_md5.gif)' : undefined
        }
        onCancel={() => setDirModal((d) => ({ ...d, open: false }))}
        onConfirm={(folderPath, extra) => void handleDirModalConfirm(folderPath, extra)}
      />
    </div>
  );
}
