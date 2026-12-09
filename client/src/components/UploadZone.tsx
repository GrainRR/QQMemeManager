import { useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Eye,
  FolderOpen,
  ImagePlus,
  Loader2,
  Maximize2,
  Minimize2,
  RotateCcw,
  Sparkles,
  Trash2,
  UploadCloud,
  X,
} from 'lucide-react';
import type { QQFaceItem, UploadQueueItem } from '../types';
import type { PreviewTarget } from './LightboxModal';

interface UploadZoneProps {
  items: UploadQueueItem[];
  qqFaces: QQFaceItem[];
  onChangeItems: (next: UploadQueueItem[]) => Promise<void>;
  onStageFiles: (files: File[]) => Promise<void>;
  onOpenScanDirModal: () => void;
  onStartUpload: (options: {
    skipDuplicates: boolean;
    preserveVisualOrder: boolean;
    verifyAfterUpload: boolean;
  }) => Promise<void>;
  onPreview: (target: PreviewTarget) => void;
  isExpanded: boolean;
  onToggleExpand: () => void;
}

const STATUS_STYLE: Record<
  UploadQueueItem['status'],
  { label: string; badgeCls: string; Icon: typeof Clock }
> = {
  pending: {
    label: '待导入',
    badgeCls: 'bg-slate-200/80 text-slate-700 dark:bg-slate-800 dark:text-slate-300',
    Icon: Clock,
  },
  uploading: {
    label: '上传中',
    badgeCls: 'bg-sky-500/20 text-sky-600 dark:text-sky-400',
    Icon: Loader2,
  },
  success: {
    label: '已收藏',
    badgeCls: 'bg-emerald-500/20 text-emerald-700 dark:text-emerald-400',
    Icon: CheckCircle2,
  },
  skipped: {
    label: '已跳过',
    badgeCls: 'bg-amber-500/20 text-amber-700 dark:text-amber-300',
    Icon: AlertCircle,
  },
  failed: {
    label: '失败',
    badgeCls: 'bg-rose-500/20 text-rose-600 dark:text-rose-400',
    Icon: AlertCircle,
  },
};

function formatBytes(bytes: number): string {
  if (!bytes) return '未知';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function UploadZone({
  items,
  qqFaces,
  onChangeItems,
  onStageFiles,
  onOpenScanDirModal,
  onStartUpload,
  onPreview,
  isExpanded,
  onToggleExpand,
}: UploadZoneProps) {
  const [skipDuplicates, setSkipDuplicates] = useState(true);
  const [preserveVisualOrder, setPreserveVisualOrder] = useState(true);
  const [verifyAfterUpload, setVerifyAfterUpload] = useState(true);
  const [dragOver, setDragOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const qqMd5Set = useMemo(() => new Set(qqFaces.map((f) => f.md5.toUpperCase())), [qqFaces]);

  const stats = useMemo(() => {
    let pending = 0;
    let failed = 0;
    let success = 0;
    let duplicates = 0;
    for (const item of items) {
      if (item.status === 'pending') pending++;
      if (item.status === 'failed') failed++;
      if (item.status === 'success') success++;
      if (qqMd5Set.has(item.md5.toUpperCase())) duplicates++;
    }
    return { pending, failed, success, duplicates };
  }, [items, qqMd5Set]);

  const handleDrop = async (e: React.DragEvent) => {
    if (!e.dataTransfer.files || e.dataTransfer.files.length === 0) return;
    e.preventDefault();
    setDragOver(false);
    const files = Array.from(e.dataTransfer.files).filter(
      (f) => f.type.startsWith('image/') || /\.(png|jpe?g|gif|webp|bmp)$/i.test(f.name),
    );
    if (files.length > 0) {
      await onStageFiles(files);
    }
  };

  const removeDuplicatesInQueue = () => {
    const seen = new Set<string>();
    const next = items.filter((item) => {
      const md5 = item.md5.toUpperCase();
      if (qqMd5Set.has(md5) || seen.has(md5)) return false;
      seen.add(md5);
      return true;
    });
    void onChangeItems(next);
  };

  const clearCompletedOrSkipped = () => {
    void onChangeItems(items.filter((i) => i.status !== 'success' && i.status !== 'skipped'));
  };

  const resetFailedToPending = () => {
    void onChangeItems(
      items.map((i) => (i.status === 'failed' ? { ...i, status: 'pending', error: undefined } : i)),
    );
  };

  const clearAllDescs = () => {
    void onChangeItems(items.map((i) => ({ ...i, desc: '' })));
  };

  const actionableCount = stats.pending + stats.failed;

  return (
    <section
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes('Files')) {
          e.preventDefault();
          setDragOver(true);
        }
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={handleDrop}
      className={`relative flex h-full min-h-[540px] flex-col rounded-2xl border bg-white shadow-sm transition dark:bg-slate-900/90 ${
        dragOver
          ? 'border-violet-500 ring-2 ring-violet-500/30'
          : 'border-slate-200/90 dark:border-slate-800'
      }`}
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-2 border-b border-slate-200/80 px-4 py-3 dark:border-slate-800">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-5 shrink-0 items-center rounded-md bg-violet-500/15 px-1.5 text-[10px] font-bold uppercase tracking-wider text-violet-700 dark:text-violet-400">
              Upload
            </span>
            <h2 className="truncate text-sm font-semibold text-slate-900 dark:text-slate-100">
              上传区 · 批量导入 QQ
            </h2>
            <span className="shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600 tabular-nums dark:bg-slate-800 dark:text-slate-300">
              {items.length}
            </span>
          </div>
          <p className="mt-0.5 truncate text-[11px] text-slate-500 dark:text-slate-400">
            拖入图片、扫描目录或接收工作区序列，批量导入并写备注
          </p>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          <input
            ref={fileInputRef}
            type="file"
            accept="image/*"
            multiple
            className="hidden"
            onChange={(e) => {
              const files = Array.from(e.target.files ?? []);
              if (files.length > 0) void onStageFiles(files);
              e.target.value = '';
            }}
          />
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            className="flex shrink-0 items-center gap-1 whitespace-nowrap rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
          >
            <ImagePlus className="h-3.5 w-3.5 text-violet-500" />
            <span>选择图片</span>
          </button>
          <button
            type="button"
            onClick={onToggleExpand}
            className="rounded-xl border border-slate-200 p-1.5 text-slate-500 hover:bg-slate-100 dark:border-slate-800 dark:text-slate-400 dark:hover:bg-slate-800"
            title={isExpanded ? '恢复三栏视图' : '全屏专注上传区'}
          >
            {isExpanded ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
          </button>
        </div>
      </div>

      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200/70 bg-slate-50/60 px-3.5 py-2 text-[11px] dark:border-slate-800/70 dark:bg-slate-950/40">
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={onOpenScanDirModal}
            className="flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200"
          >
            <FolderOpen className="h-3 w-3 text-violet-500" />
            <span>扫描文件夹</span>
          </button>
          {stats.duplicates > 0 && (
            <button
              type="button"
              onClick={removeDuplicatesInQueue}
              className="rounded-lg bg-amber-500/15 px-2 py-1 font-medium text-amber-700 hover:bg-amber-500/25 dark:text-amber-300"
            >
              移除重复项 ({stats.duplicates})
            </button>
          )}
          {stats.failed > 0 && (
            <button
              type="button"
              onClick={resetFailedToPending}
              className="flex items-center gap-1 rounded-lg bg-rose-500/15 px-2 py-1 font-medium text-rose-600 hover:bg-rose-500/25 dark:text-rose-400"
            >
              <RotateCcw className="h-3 w-3" />
              <span>重置失败 ({stats.failed})</span>
            </button>
          )}
        </div>

        <div className="flex items-center gap-2 text-slate-500 dark:text-slate-400">
          {items.length > 0 && (
            <button type="button" onClick={clearAllDescs} className="hover:text-sky-500">
              清空备注
            </button>
          )}
          {(stats.success > 0 || items.some((x) => x.status === 'skipped')) && (
            <button type="button" onClick={clearCompletedOrSkipped} className="hover:text-emerald-500">
              清理已完成
            </button>
          )}
          {items.length > 0 && (
            <button
              type="button"
              onClick={() => void onChangeItems([])}
              className="flex items-center gap-0.5 text-rose-500 hover:underline"
            >
              <Trash2 className="h-3 w-3" />
              <span>清空</span>
            </button>
          )}
        </div>
      </div>

      {/* Queue List */}
      <div className="flex-1 space-y-2 overflow-y-auto p-3.5">
        {items.length === 0 ? (
          <div className="flex h-64 flex-col items-center justify-center rounded-2xl border-2 border-dashed border-slate-200 px-6 text-center text-xs text-slate-400 dark:border-slate-800">
            <Sparkles className="mb-2 h-7 w-7 text-violet-400/70" />
            <p className="font-medium text-slate-600 dark:text-slate-300">
              拖拽图片到此处、点击「选择图片」、或直接 Ctrl+V 粘贴图片
            </p>
            <p className="mt-1 text-[11px] opacity-80">
              支持 PNG / JPG / GIF / WebP / BMP，自动与 QQ 现有收藏做 MD5 查重
            </p>
          </div>
        ) : (
          <div className={`grid gap-2 ${isExpanded ? 'grid-cols-1 md:grid-cols-2 lg:grid-cols-3' : 'grid-cols-1'}`}>
            {items.map((item, idx) => {
              const st = STATUS_STYLE[item.status];
              const StatusIcon = st.Icon;
              const existsInQQ = qqMd5Set.has(item.md5.toUpperCase());

              return (
                <div
                  key={item.id}
                  className="flex items-center gap-3 rounded-xl border border-slate-200/80 bg-white p-2.5 transition hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-slate-700"
                >
                  {/* Thumbnail */}
                  <div className="meme-checkerboard relative h-14 w-14 shrink-0 overflow-hidden rounded-lg border border-slate-200/70 p-1 dark:border-slate-800">
                    <img
                      src={item.previewUrl}
                      alt={item.desc || item.fileName}
                      className="h-full w-full object-contain"
                    />
                    <span className="absolute left-0.5 top-0.5 rounded bg-slate-950/65 px-1 text-[9px] font-semibold text-white tabular-nums">
                      #{idx + 1}
                    </span>
                  </div>

                  {/* Metadata & Remark Input */}
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-xs font-medium text-slate-800 dark:text-slate-200">
                        {item.fileName}
                      </span>
                      <div className="flex shrink-0 items-center gap-1">
                        {existsInQQ && item.status === 'pending' && (
                          <span className="rounded-md bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:text-amber-300">
                            QQ 已存在
                          </span>
                        )}
                        <span className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] font-medium ${st.badgeCls}`}>
                          <StatusIcon className={`h-3 w-3 ${item.status === 'uploading' ? 'animate-spin' : ''}`} />
                          {st.label}
                        </span>
                      </div>
                    </div>

                    <div className="flex items-center gap-2">
                      <input
                        type="text"
                        value={item.desc}
                        disabled={item.status === 'uploading' || item.status === 'success'}
                        onChange={(e) => {
                          const val = e.target.value;
                          void onChangeItems(
                            items.map((x) => (x.id === item.id ? { ...x, desc: val } : x)),
                          );
                        }}
                        placeholder="可选备注（导入后同步写入 QQ）"
                        className="w-full rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] text-slate-800 outline-none focus:border-violet-500 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
                      />
                      <span className="shrink-0 text-[10px] text-slate-400 tabular-nums">
                        {formatBytes(item.sizeBytes)}
                      </span>
                    </div>

                    {item.error && (
                      <div className="truncate text-[10px] text-rose-500" title={item.error}>
                        {item.error}
                      </div>
                    )}
                  </div>

                  {/* Row Actions */}
                  <div className="flex shrink-0 flex-col gap-1">
                    <button
                      type="button"
                      onClick={() =>
                        onPreview({
                          title: item.fileName,
                          previewUrl: item.previewUrl,
                          md5: item.md5,
                          emojiId: item.uploadedEmojiId,
                          desc: item.desc,
                          canEditDesc: item.status === 'pending' || item.status === 'failed',
                          onSaveDesc: (nextDesc) =>
                            onChangeItems(
                              items.map((x) => (x.id === item.id ? { ...x, desc: nextDesc } : x)),
                            ),
                        })
                      }
                      className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-sky-600 dark:hover:bg-slate-800"
                      title="预览大图"
                    >
                      <Eye className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => void onChangeItems(items.filter((x) => x.id !== item.id))}
                      className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-rose-500 dark:hover:bg-slate-800"
                      title="移除"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Drag Drop Overlay */}
      {dragOver && (
        <div className="pointer-events-none absolute inset-0 z-30 flex items-center justify-center rounded-2xl bg-violet-500/15 backdrop-blur-[2px]">
          <div className="rounded-2xl border border-violet-500 bg-white px-6 py-4 text-sm font-semibold text-violet-600 shadow-xl dark:bg-slate-900 dark:text-violet-400">
            松开鼠标即可加入上传队列
          </div>
        </div>
      )}

      {/* Upload Options & Trigger */}
      <div className="space-y-2.5 border-t border-slate-200/80 bg-slate-50/80 px-3.5 py-3 dark:border-slate-800 dark:bg-slate-950/50">
        <div className="space-y-1 text-[11px] text-slate-600 dark:text-slate-300">
          <label className="flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={skipDuplicates}
              onChange={(e) => setSkipDuplicates(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-300 text-violet-600"
            />
            <span>自动跳过 QQ 收藏夹中已存在的表情（MD5 查重）</span>
          </label>

          <label className="flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={preserveVisualOrder}
              onChange={(e) => setPreserveVisualOrder(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-300 text-violet-600"
            />
            <span>保持队列排列顺序（自动倒序上传，使 #1 最终位于 QQ 收藏最前）</span>
          </label>

          <label className="flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={verifyAfterUpload}
              onChange={(e) => setVerifyAfterUpload(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-300 text-violet-600"
            />
            <span>整批上传完成后二次拉取 QQ 列表核验落库情况</span>
          </label>
        </div>

        <button
          type="button"
          disabled={actionableCount === 0}
          onClick={() =>
            void onStartUpload({
              skipDuplicates,
              preserveVisualOrder,
              verifyAfterUpload,
            })
          }
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-violet-600 to-indigo-600 px-4 py-2.5 text-xs font-semibold text-white shadow-sm transition hover:from-violet-500 hover:to-indigo-500 disabled:opacity-40"
        >
          <UploadCloud className="h-4 w-4" />
          <span>开始批量导入 QQ 收藏 ({actionableCount} 项待执行)</span>
        </button>
      </div>
    </section>
  );
}
