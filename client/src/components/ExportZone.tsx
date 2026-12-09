import { useMemo, useRef, useState } from 'react';
import {
  ArrowRight,
  ArrowUpToLine,
  Check,
  Download,
  Eye,
  FolderDown,
  FolderInput,
  Loader2,
  Maximize2,
  Minimize2,
  RefreshCw,
  Search,
  Trash2,
} from 'lucide-react';
import type { QQFaceItem } from '../types';
import type { PreviewTarget } from './LightboxModal';

interface ExportZoneProps {
  items: QQFaceItem[];
  loading: boolean;
  error: string;
  selectedIds: Set<string>;
  onChangeSelected: (next: Set<string>) => void;
  onRefreshQQ: () => Promise<void>;
  onBatchDelete: (emojiIds: string[]) => void;
  onExportZip: (emojiIds?: string[]) => Promise<void>;
  onOpenExportDirModal: (emojiIds?: string[]) => void;
  onOpenImportExportedDirModal: () => void;
  onSendToWorkspace: (emojiIds: string[], replace: boolean) => Promise<void>;
  onMoveToFront: (emojiId: string) => Promise<void>;
  onModifyDesc: (emojiId: string, desc: string) => Promise<void>;
  onPreview: (target: PreviewTarget) => void;
  isExpanded: boolean;
  onToggleExpand: () => void;
}

type FilterTab = 'all' | 'no-desc' | 'duplicate';

export function ExportZone({
  items,
  loading,
  error,
  selectedIds,
  onChangeSelected,
  onRefreshQQ,
  onBatchDelete,
  onExportZip,
  onOpenExportDirModal,
  onOpenImportExportedDirModal,
  onSendToWorkspace,
  onMoveToFront,
  onModifyDesc,
  onPreview,
  isExpanded,
  onToggleExpand,
}: ExportZoneProps) {
  const [query, setQuery] = useState('');
  const [filterTab, setFilterTab] = useState<FilterTab>('all');
  const [zipLoading, setZipLoading] = useState(false);
  const [replaceOnSend, setReplaceOnSend] = useState(false);
  const lastClickedIndexRef = useRef<number | null>(null);

  const duplicateMd5Set = useMemo(() => {
    const counts = new Map<string, number>();
    for (const item of items) {
      if (!item.md5) continue;
      counts.set(item.md5, (counts.get(item.md5) ?? 0) + 1);
    }
    const dups = new Set<string>();
    for (const [md5, count] of counts) {
      if (count > 1) dups.add(md5);
    }
    return dups;
  }, [items]);

  const filteredItems = useMemo(() => {
    const q = query.trim().toLowerCase();
    return items.filter((item) => {
      if (filterTab === 'no-desc' && item.desc.trim() !== '') return false;
      if (filterTab === 'duplicate' && !duplicateMd5Set.has(item.md5)) return false;
      if (!q) return true;
      return (
        item.desc.toLowerCase().includes(q) ||
        item.md5.toLowerCase().includes(q) ||
        item.emojiId.toLowerCase().includes(q)
      );
    });
  }, [items, query, filterTab, duplicateMd5Set]);

  const selectedList = useMemo(
    () => items.filter((item) => selectedIds.has(item.emojiId)).map((item) => item.emojiId),
    [items, selectedIds],
  );

  const toggleItem = (emojiId: string, idx: number, shiftKey: boolean) => {
    const next = new Set(selectedIds);
    if (shiftKey && lastClickedIndexRef.current !== null) {
      const start = Math.min(lastClickedIndexRef.current, idx);
      const end = Math.max(lastClickedIndexRef.current, idx);
      const shouldSelect = !selectedIds.has(emojiId);
      for (let i = start; i <= end; i++) {
        const target = filteredItems[i];
        if (target) {
          if (shouldSelect) next.add(target.emojiId);
          else next.delete(target.emojiId);
        }
      }
    } else {
      if (next.has(emojiId)) next.delete(emojiId);
      else next.add(emojiId);
    }
    lastClickedIndexRef.current = idx;
    onChangeSelected(next);
  };

  const selectAllFiltered = () => {
    const next = new Set(selectedIds);
    for (const item of filteredItems) next.add(item.emojiId);
    onChangeSelected(next);
  };

  const invertFiltered = () => {
    const next = new Set(selectedIds);
    for (const item of filteredItems) {
      if (next.has(item.emojiId)) next.delete(item.emojiId);
      else next.add(item.emojiId);
    }
    onChangeSelected(next);
  };

  const selectDuplicateExtras = () => {
    const seen = new Set<string>();
    const next = new Set<string>();
    for (const item of items) {
      if (!item.md5) continue;
      if (seen.has(item.md5)) {
        next.add(item.emojiId);
      } else {
        seen.add(item.md5);
      }
    }
    onChangeSelected(next);
  };

  const handleZip = async () => {
    setZipLoading(true);
    try {
      await onExportZip(selectedList.length > 0 ? selectedList : undefined);
    } finally {
      setZipLoading(false);
    }
  };

  return (
    <section className="flex h-full min-h-[540px] flex-col rounded-2xl border border-slate-200/90 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900/90">
      {/* Zone Header */}
      <div className="flex items-center justify-between gap-2 border-b border-slate-200/80 px-4 py-3 dark:border-slate-800">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-5 shrink-0 items-center rounded-md bg-emerald-500/15 px-1.5 text-[10px] font-bold uppercase tracking-wider text-emerald-700 dark:text-emerald-400">
              Export
            </span>
            <h2 className="truncate text-sm font-semibold text-slate-900 dark:text-slate-100">
              导出区 · QQ 收藏夹
            </h2>
            <span className="shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600 tabular-nums dark:bg-slate-800 dark:text-slate-300">
              {items.length}
            </span>
          </div>
          <p className="mt-0.5 truncate text-[11px] text-slate-500 dark:text-slate-400">
            拉取并接收 QQ 收藏表情、批量导出备份或清理云端收藏
          </p>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          <button
            type="button"
            onClick={onRefreshQQ}
            disabled={loading}
            className="flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-xl bg-sky-600 px-3 py-1.5 text-xs font-medium text-white shadow-sm transition hover:bg-sky-500 disabled:opacity-60"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>{loading ? '拉取中' : '从 QQ 拉取'}</span>
          </button>
          <button
            type="button"
            onClick={onToggleExpand}
            className="rounded-xl border border-slate-200 p-1.5 text-slate-500 hover:bg-slate-100 dark:border-slate-800 dark:text-slate-400 dark:hover:bg-slate-800"
            title={isExpanded ? '恢复三栏视图' : '全屏专注导出区'}
          >
            {isExpanded ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
          </button>
        </div>
      </div>

      {/* Search & Filters */}
      <div className="space-y-2 border-b border-slate-200/70 bg-slate-50/60 px-3.5 py-2.5 dark:border-slate-800/70 dark:bg-slate-950/40">
        <div className="flex items-center gap-2">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索备注 / MD5 / emoji_id..."
              className="w-full rounded-xl border border-slate-200 bg-white py-1.5 pl-8 pr-3 text-xs text-slate-900 outline-none focus:border-sky-500 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-100"
            />
          </div>
          <button
            type="button"
            onClick={onOpenImportExportedDirModal}
            className="flex shrink-0 items-center gap-1 rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-[11px] font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
            title="从本地已导出的文件夹接收/恢复表情到工作区"
          >
            <FolderInput className="h-3.5 w-3.5 text-emerald-500" />
            <span>接收本地导出目录</span>
          </button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
          <div className="flex items-center gap-1">
            {(
              [
                { id: 'all', label: `全部 (${items.length})` },
                { id: 'no-desc', label: '无备注' },
                { id: 'duplicate', label: `重复MD5 (${duplicateMd5Set.size})` },
              ] as const
            ).map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setFilterTab(tab.id)}
                className={`rounded-lg px-2 py-1 font-medium transition ${
                  filterTab === tab.id
                    ? 'bg-sky-500/15 text-sky-700 dark:text-sky-300'
                    : 'text-slate-500 hover:bg-slate-200/60 dark:text-slate-400 dark:hover:bg-slate-800'
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-1.5 text-slate-500 dark:text-slate-400">
            <button type="button" onClick={selectAllFiltered} className="hover:text-sky-500">
              全选
            </button>
            <span>·</span>
            <button type="button" onClick={invertFiltered} className="hover:text-sky-500">
              反选
            </button>
            {duplicateMd5Set.size > 0 && (
              <>
                <span>·</span>
                <button type="button" onClick={selectDuplicateExtras} className="text-amber-600 hover:underline dark:text-amber-400">
                  选中重复项
                </button>
              </>
            )}
            {selectedList.length > 0 && (
              <>
                <span>·</span>
                <button
                  type="button"
                  onClick={() => onChangeSelected(new Set())}
                  className="text-rose-500 hover:underline"
                >
                  清空({selectedList.length})
                </button>
              </>
            )}
          </div>
        </div>
      </div>

      {/* Error Notice */}
      {error && (
        <div className="mx-3.5 mt-3 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
          {error}
        </div>
      )}

      {/* Grid Content */}
      <div className="flex-1 overflow-y-auto p-3.5">
        {loading && items.length === 0 ? (
          <div className="flex h-64 flex-col items-center justify-center gap-2 text-xs text-slate-400">
            <Loader2 className="h-6 w-6 animate-spin text-sky-500" />
            <span>正在从 QQ 拉取收藏表情...</span>
          </div>
        ) : filteredItems.length === 0 ? (
          <div className="flex h-64 flex-col items-center justify-center rounded-2xl border border-dashed border-slate-200 px-4 text-center text-xs text-slate-400 dark:border-slate-800">
            <p>{items.length === 0 ? '暂无已加载的表情，请点击右上角「从 QQ 拉取」' : '没有符合筛选条件的表情'}</p>
            <p className="mt-1 text-[11px] opacity-80">按住 Shift 点击可连续多选</p>
          </div>
        ) : (
          <div
            className={`grid gap-2.5 ${
              isExpanded
                ? 'grid-cols-3 sm:grid-cols-5 md:grid-cols-7 lg:grid-cols-9'
                : 'grid-cols-3 sm:grid-cols-4'
            }`}
          >
            {filteredItems.map((item, idx) => {
              const selected = selectedIds.has(item.emojiId);
              const isDup = duplicateMd5Set.has(item.md5);
              return (
                <div
                  key={item.emojiId}
                  onClick={(e) => toggleItem(item.emojiId, idx, e.shiftKey)}
                  className={`group relative flex cursor-pointer flex-col overflow-hidden rounded-xl border transition-all ${
                    selected
                      ? 'border-sky-500 bg-sky-500/5 ring-2 ring-sky-500/30'
                      : 'border-slate-200/80 bg-white hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-slate-700'
                  }`}
                >
                  <div className="meme-checkerboard relative aspect-square w-full overflow-hidden p-1.5">
                    <img
                      src={item.proxyUrl}
                      alt={item.desc || item.md5}
                      loading="lazy"
                      className="h-full w-full object-contain transition-transform duration-200 group-hover:scale-105"
                    />
                    {/* Index badge */}
                    <span className="absolute left-1.5 top-1.5 rounded-md bg-slate-950/65 px-1.5 py-0.5 text-[10px] font-medium text-white tabular-nums backdrop-blur-sm">
                      #{item.orderIndex + 1}
                    </span>
                    {/* Checkbox */}
                    <span
                      className={`absolute right-1.5 top-1.5 flex h-5 w-5 items-center justify-center rounded-md border transition ${
                        selected
                          ? 'border-sky-500 bg-sky-500 text-white'
                          : 'border-white/70 bg-slate-950/40 text-transparent group-hover:border-white'
                      }`}
                    >
                      <Check className="h-3 w-3" />
                    </span>

                    {isDup && (
                      <span className="absolute bottom-1.5 left-1.5 rounded bg-amber-500/90 px-1 py-0.2 text-[9px] font-semibold text-white">
                        重复
                      </span>
                    )}

                    {/* Hover quick actions */}
                    <div
                      className="absolute bottom-1.5 right-1.5 flex items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <button
                        type="button"
                        onClick={() =>
                          onPreview({
                            title: `QQ 收藏 #${item.orderIndex + 1}`,
                            previewUrl: item.proxyUrl,
                            md5: item.md5,
                            emojiId: item.emojiId,
                            desc: item.desc,
                            canEditDesc: true,
                            onSaveDesc: (nextDesc) => onModifyDesc(item.emojiId, nextDesc),
                          })
                        }
                        className="rounded-lg bg-slate-950/75 p-1 text-white backdrop-blur-sm hover:bg-sky-600"
                        title="查看大图与编辑备注"
                      >
                        <Eye className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => onMoveToFront(item.emojiId)}
                        className="rounded-lg bg-slate-950/75 p-1 text-white backdrop-blur-sm hover:bg-indigo-600"
                        title="在 QQ 中置顶此表情"
                      >
                        <ArrowUpToLine className="h-3 w-3" />
                      </button>
                    </div>
                  </div>

                  <div className="border-t border-slate-100 px-2 py-1.5 text-[11px] dark:border-slate-800/80">
                    <div className="truncate font-medium text-slate-700 dark:text-slate-200">
                      {item.desc || <span className="italic text-slate-400">无备注</span>}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Bottom Action Bar */}
      <div className="space-y-2 border-t border-slate-200/80 bg-slate-50/80 px-3.5 py-3 dark:border-slate-800 dark:bg-slate-950/50">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={handleZip}
              disabled={items.length === 0 || zipLoading}
              className="flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              {zipLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
              <span>{selectedList.length > 0 ? `导出ZIP (${selectedList.length})` : '导出全部ZIP'}</span>
            </button>

            <button
              type="button"
              onClick={() => onOpenExportDirModal(selectedList.length > 0 ? selectedList : undefined)}
              disabled={items.length === 0}
              className="flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              <FolderDown className="h-3.5 w-3.5" />
              <span>导出到本地目录</span>
            </button>
          </div>

          <button
            type="button"
            onClick={() => onBatchDelete(selectedList)}
            disabled={selectedList.length === 0}
            className="flex items-center gap-1 rounded-xl bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white shadow-sm transition hover:bg-rose-500 disabled:opacity-40"
          >
            <Trash2 className="h-3.5 w-3.5" />
            <span>批量删除 ({selectedList.length})</span>
          </button>
        </div>

        <div className="flex items-center justify-between gap-2 pt-0.5">
          <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-500 dark:text-slate-400">
            <input
              type="checkbox"
              checked={replaceOnSend}
              onChange={(e) => setReplaceOnSend(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-300 text-sky-600"
            />
            <span>送入时覆盖工作区现有列表</span>
          </label>

          <button
            type="button"
            disabled={items.length === 0}
            onClick={() =>
              onSendToWorkspace(
                selectedList.length > 0 ? selectedList : items.map((x) => x.emojiId),
                replaceOnSend,
              )
            }
            className="flex items-center gap-1.5 rounded-xl bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white shadow-sm transition hover:bg-indigo-500 disabled:opacity-40"
          >
            <span>
              {selectedList.length > 0 ? `送入工作区 (${selectedList.length})` : '全部送入工作区'}
            </span>
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </section>
  );
}
