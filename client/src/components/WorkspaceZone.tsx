import {
  DndContext,
  DragOverlay,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DragStartEvent,
} from '@dnd-kit/core';
import {
  SortableContext,
  arrayMove,
  rectSortingStrategy,
  sortableKeyboardCoordinates,
  useSortable,
} from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { useMemo, useRef, useState } from 'react';
import {
  ArrowDownToLine,
  ArrowRight,
  ArrowUpDown,
  ArrowUpToLine,
  Check,
  CloudUpload,
  Eye,
  FolderOpen,
  GripVertical,
  ImagePlus,
  Maximize2,
  Minimize2,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react';
import type { StagedItem } from '../types';
import type { PreviewTarget } from './LightboxModal';

interface WorkspaceZoneProps {
  items: StagedItem[];
  onChangeItems: (next: StagedItem[]) => Promise<void>;
  onStageFiles: (files: File[]) => Promise<void>;
  onOpenScanDirModal: () => void;
  onSyncOrderToQQ: () => Promise<void>;
  onSendToUpload: (itemIds: string[] | undefined, onlyLocal: boolean) => Promise<void>;
  onPreview: (target: PreviewTarget) => void;
  isExpanded: boolean;
  onToggleExpand: () => void;
}

interface SortableCardProps {
  item: StagedItem;
  index: number;
  selected: boolean;
  onToggleSelect: (id: string, index: number, shiftKey: boolean) => void;
  onRemove: (id: string) => void;
  onUpdateDesc: (id: string, desc: string) => void;
  onPreview: (target: PreviewTarget) => void;
}

function SortableWorkspaceCard({
  item,
  index,
  selected,
  onToggleSelect,
  onRemove,
  onUpdateDesc,
  onPreview,
}: SortableCardProps) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: item.id,
  });
  const [editing, setEditing] = useState(false);
  const [draftDesc, setDraftDesc] = useState(item.desc);

  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
  };

  const commitDesc = () => {
    setEditing(false);
    const trimmed = draftDesc.trim();
    if (trimmed !== item.desc) {
      onUpdateDesc(item.id, trimmed);
    }
  };

  return (
    <div
      ref={setNodeRef}
      style={style}
      className={`group relative flex flex-col overflow-hidden rounded-xl border transition-shadow ${
        isDragging
          ? 'z-20 scale-[1.03] border-sky-500 opacity-50 shadow-xl'
          : selected
            ? 'border-sky-500 bg-sky-500/5 ring-2 ring-sky-500/30'
            : 'border-slate-200/80 bg-white hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-slate-700'
      }`}
    >
      {/* Image + drag handle */}
      <div
        className="meme-checkerboard relative aspect-square w-full cursor-grab overflow-hidden p-1.5 active:cursor-grabbing"
        {...attributes}
        {...listeners}
      >
        <img
          src={item.previewUrl}
          alt={item.desc || item.fileName}
          draggable={false}
          className="h-full w-full select-none object-contain"
        />

        {/* Order Index Badge */}
        <span className="absolute left-1.5 top-1.5 inline-flex items-center gap-0.5 rounded-md bg-slate-950/70 px-1.5 py-0.5 text-[10px] font-semibold text-white tabular-nums backdrop-blur-sm">
          <GripVertical className="h-2.5 w-2.5 opacity-75" />
          #{index + 1}
        </span>

        {/* Source pill */}
        <span
          className={`absolute bottom-1.5 left-1.5 rounded px-1.5 py-0.5 text-[9px] font-semibold ${
            item.source === 'qq'
              ? 'bg-sky-600/85 text-white'
              : 'bg-violet-600/85 text-white'
          }`}
        >
          {item.source === 'qq' ? 'QQ云端' : '本地新图'}
        </span>

        {/* Multi-select checkbox (stop drag propagation) */}
        <button
          type="button"
          onPointerDown={(e) => e.stopPropagation()}
          onClick={(e) => {
            e.stopPropagation();
            onToggleSelect(item.id, index, e.shiftKey);
          }}
          className={`absolute right-1.5 top-1.5 flex h-5 w-5 items-center justify-center rounded-md border transition ${
            selected
              ? 'border-sky-500 bg-sky-500 text-white'
              : 'border-white/75 bg-slate-950/40 text-transparent group-hover:border-white'
          }`}
          title="选择（支持 Shift 连选）"
        >
          <Check className="h-3 w-3" />
        </button>

        {/* Hover preview & remove */}
        <div
          className="absolute bottom-1.5 right-1.5 flex items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100"
          onPointerDown={(e) => e.stopPropagation()}
        >
          <button
            type="button"
            onClick={() =>
              onPreview({
                title: `工作区 #${index + 1}`,
                previewUrl: item.previewUrl,
                md5: item.md5,
                emojiId: item.emojiId,
                desc: item.desc,
                canEditDesc: true,
                onSaveDesc: (next) => onUpdateDesc(item.id, next),
              })
            }
            className="rounded-lg bg-slate-950/75 p-1 text-white backdrop-blur-sm hover:bg-sky-600"
            title="查看大图"
          >
            <Eye className="h-3 w-3" />
          </button>
          <button
            type="button"
            onClick={() => onRemove(item.id)}
            className="rounded-lg bg-slate-950/75 p-1 text-white backdrop-blur-sm hover:bg-rose-600"
            title="从工作区移除"
          >
            <X className="h-3 w-3" />
          </button>
        </div>
      </div>

      {/* Inline Remark Editor */}
      <div className="border-t border-slate-100 px-2 py-1.5 text-[11px] dark:border-slate-800/80">
        {editing ? (
          <input
            type="text"
            autoFocus
            value={draftDesc}
            onChange={(e) => setDraftDesc(e.target.value)}
            onBlur={commitDesc}
            onKeyDown={(e) => {
              if (e.key === 'Enter') commitDesc();
              if (e.key === 'Escape') {
                setDraftDesc(item.desc);
                setEditing(false);
              }
            }}
            className="w-full rounded border border-sky-500 bg-white px-1.5 py-0.5 text-[11px] text-slate-900 outline-none dark:bg-slate-800 dark:text-slate-100"
          />
        ) : (
          <button
            type="button"
            onClick={() => {
              setDraftDesc(item.desc);
              setEditing(true);
            }}
            className="block w-full truncate text-left font-medium text-slate-700 hover:text-sky-600 dark:text-slate-200 dark:hover:text-sky-400"
            title="点击修改备注"
          >
            {item.desc || <span className="italic text-slate-400">点击添加备注</span>}
          </button>
        )}
      </div>
    </div>
  );
}

export function WorkspaceZone({
  items,
  onChangeItems,
  onStageFiles,
  onOpenScanDirModal,
  onSyncOrderToQQ,
  onSendToUpload,
  onPreview,
  isExpanded,
  onToggleExpand,
}: WorkspaceZoneProps) {
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [activeId, setActiveId] = useState<string | null>(null);
  const [dragOverFiles, setDragOverFiles] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const lastClickedRef = useRef<number | null>(null);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const qqCount = useMemo(() => items.filter((x) => x.source === 'qq').length, [items]);
  const localCount = items.length - qqCount;
  const activeItem = useMemo(() => items.find((x) => x.id === activeId) ?? null, [items, activeId]);

  const handleDragStart = (event: DragStartEvent) => {
    setActiveId(String(event.active.id));
  };

  const handleDragEnd = (event: DragEndEvent) => {
    setActiveId(null);
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const oldIndex = items.findIndex((i) => i.id === active.id);
    const newIndex = items.findIndex((i) => i.id === over.id);
    if (oldIndex < 0 || newIndex < 0) return;
    void onChangeItems(arrayMove(items, oldIndex, newIndex));
  };

  const handleToggleSelect = (id: string, idx: number, shiftKey: boolean) => {
    const next = new Set(selectedIds);
    if (shiftKey && lastClickedRef.current !== null) {
      const start = Math.min(lastClickedRef.current, idx);
      const end = Math.max(lastClickedRef.current, idx);
      const shouldSelect = !selectedIds.has(id);
      for (let i = start; i <= end; i++) {
        const t = items[i];
        if (t) {
          if (shouldSelect) next.add(t.id);
          else next.delete(t.id);
        }
      }
    } else {
      if (next.has(id)) next.delete(id);
      else next.add(id);
    }
    lastClickedRef.current = idx;
    setSelectedIds(next);
  };

  const moveSelectedToEdge = (edge: 'top' | 'bottom') => {
    if (selectedIds.size === 0) return;
    const picked = items.filter((i) => selectedIds.has(i.id));
    const rest = items.filter((i) => !selectedIds.has(i.id));
    void onChangeItems(edge === 'top' ? [...picked, ...rest] : [...rest, ...picked]);
  };

  const removeSelected = () => {
    if (selectedIds.size === 0) return;
    const next = items.filter((i) => !selectedIds.has(i.id));
    setSelectedIds(new Set());
    void onChangeItems(next);
  };

  const deduplicateByMd5 = () => {
    const seen = new Set<string>();
    const next = items.filter((i) => {
      if (seen.has(i.md5)) return false;
      seen.add(i.md5);
      return true;
    });
    void onChangeItems(next);
  };

  const sortByDesc = () => {
    const next = items.slice().sort((a, b) => (a.desc || a.fileName).localeCompare(b.desc || b.fileName, 'zh-CN'));
    void onChangeItems(next);
  };

  const reverseOrder = () => {
    void onChangeItems(items.slice().reverse());
  };

  const handleDropFiles = async (e: React.DragEvent) => {
    if (!e.dataTransfer.files || e.dataTransfer.files.length === 0) return;
    e.preventDefault();
    setDragOverFiles(false);
    const files = Array.from(e.dataTransfer.files).filter((f) => f.type.startsWith('image/') || /\.(png|jpe?g|gif|webp|bmp)$/i.test(f.name));
    if (files.length > 0) {
      await onStageFiles(files);
    }
  };

  const selectedArray = useMemo(
    () => items.filter((i) => selectedIds.has(i.id)).map((i) => i.id),
    [items, selectedIds],
  );

  return (
    <section
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes('Files')) {
          e.preventDefault();
          setDragOverFiles(true);
        }
      }}
      onDragLeave={() => setDragOverFiles(false)}
      onDrop={handleDropFiles}
      className={`relative flex h-full min-h-[540px] flex-col rounded-2xl border bg-white shadow-sm transition dark:bg-slate-900/90 ${
        dragOverFiles
          ? 'border-sky-500 ring-2 ring-sky-500/30'
          : 'border-slate-200/90 dark:border-slate-800'
      }`}
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-2 border-b border-slate-200/80 px-4 py-3 dark:border-slate-800">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-5 shrink-0 items-center rounded-md bg-indigo-500/15 px-1.5 text-[10px] font-bold uppercase tracking-wider text-indigo-700 dark:text-indigo-400">
              Workspace
            </span>
            <h2 className="truncate text-sm font-semibold text-slate-900 dark:text-slate-100">
              工作区 · 拖拽排序与编排
            </h2>
            <span className="shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600 tabular-nums dark:bg-slate-800 dark:text-slate-300">
              {items.length}
            </span>
          </div>
          <p className="mt-0.5 truncate text-[11px] text-slate-500 dark:text-slate-400">
            自由拖动排顺序（QQ {qqCount} · 本地 {localCount}），支持同步 QQ 或送往上传区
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
            <ImagePlus className="h-3.5 w-3.5 text-indigo-500" />
            <span>添加本地图片</span>
          </button>
          <button
            type="button"
            onClick={onToggleExpand}
            className="rounded-xl border border-slate-200 p-1.5 text-slate-500 hover:bg-slate-100 dark:border-slate-800 dark:text-slate-400 dark:hover:bg-slate-800"
            title={isExpanded ? '恢复三栏视图' : '全屏专注工作区'}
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
            <FolderOpen className="h-3 w-3 text-indigo-500" />
            <span>扫描文件夹</span>
          </button>
          <button
            type="button"
            onClick={sortByDesc}
            disabled={items.length < 2}
            className="flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 font-medium text-slate-600 hover:bg-slate-100 disabled:opacity-40 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300"
          >
            <ArrowUpDown className="h-3 w-3" />
            <span>按备注排序</span>
          </button>
          <button
            type="button"
            onClick={reverseOrder}
            disabled={items.length < 2}
            className="rounded-lg border border-slate-200 bg-white px-2 py-1 font-medium text-slate-600 hover:bg-slate-100 disabled:opacity-40 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300"
          >
            倒序反转
          </button>
          <button
            type="button"
            onClick={deduplicateByMd5}
            disabled={items.length < 2}
            className="rounded-lg border border-slate-200 bg-white px-2 py-1 font-medium text-slate-600 hover:bg-slate-100 disabled:opacity-40 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300"
          >
            MD5 去重
          </button>
        </div>

        <div className="flex items-center gap-1.5">
          {selectedArray.length > 0 && (
            <>
              <button
                type="button"
                onClick={() => moveSelectedToEdge('top')}
                className="flex items-center gap-0.5 rounded-lg bg-sky-500/15 px-2 py-1 font-medium text-sky-700 hover:bg-sky-500/25 dark:text-sky-300"
              >
                <ArrowUpToLine className="h-3 w-3" />
                <span>置顶选中</span>
              </button>
              <button
                type="button"
                onClick={() => moveSelectedToEdge('bottom')}
                className="flex items-center gap-0.5 rounded-lg bg-sky-500/15 px-2 py-1 font-medium text-sky-700 hover:bg-sky-500/25 dark:text-sky-300"
              >
                <ArrowDownToLine className="h-3 w-3" />
                <span>置底选中</span>
              </button>
              <button
                type="button"
                onClick={removeSelected}
                className="flex items-center gap-0.5 rounded-lg bg-rose-500/15 px-2 py-1 font-medium text-rose-600 hover:bg-rose-500/25 dark:text-rose-400"
              >
                <Trash2 className="h-3 w-3" />
                <span>移除 ({selectedArray.length})</span>
              </button>
            </>
          )}
          {items.length > 0 && (
            <button
              type="button"
              onClick={() => {
                setSelectedIds(new Set());
                void onChangeItems([]);
              }}
              className="rounded-lg px-2 py-1 text-slate-400 hover:text-rose-500"
            >
              清空工作区
            </button>
          )}
        </div>
      </div>

      {/* Sortable Grid */}
      <div className="flex-1 overflow-y-auto p-3.5">
        {items.length === 0 ? (
          <div className="flex h-64 flex-col items-center justify-center rounded-2xl border-2 border-dashed border-slate-200 px-6 text-center text-xs text-slate-400 dark:border-slate-800">
            <Sparkles className="mb-2 h-7 w-7 text-indigo-400/70" />
            <p className="font-medium text-slate-600 dark:text-slate-300">
              工作区为空 · 从左侧「导出区」送入 QQ 表情，或将本地图片拖放到这里
            </p>
            <p className="mt-1 text-[11px] opacity-80">
              支持网格卡片自由拖动排序、多选批量置顶/置底、以及一键同步排序回 QQ 收藏夹
            </p>
          </div>
        ) : (
          <DndContext
            sensors={sensors}
            collisionDetection={closestCenter}
            onDragStart={handleDragStart}
            onDragEnd={handleDragEnd}
          >
            <SortableContext items={items.map((x) => x.id)} strategy={rectSortingStrategy}>
              <div
                className={`grid gap-2.5 ${
                  isExpanded
                    ? 'grid-cols-3 sm:grid-cols-5 md:grid-cols-7 lg:grid-cols-9'
                    : 'grid-cols-3 sm:grid-cols-4'
                }`}
              >
                {items.map((item, idx) => (
                  <SortableWorkspaceCard
                    key={item.id}
                    item={item}
                    index={idx}
                    selected={selectedIds.has(item.id)}
                    onToggleSelect={handleToggleSelect}
                    onRemove={(id) => {
                      const nextSel = new Set(selectedIds);
                      nextSel.delete(id);
                      setSelectedIds(nextSel);
                      void onChangeItems(items.filter((x) => x.id !== id));
                    }}
                    onUpdateDesc={(id, desc) => {
                      void onChangeItems(items.map((x) => (x.id === id ? { ...x, desc } : x)));
                    }}
                    onPreview={onPreview}
                  />
                ))}
              </div>
            </SortableContext>

            <DragOverlay>
              {activeItem ? (
                <div className="w-28 overflow-hidden rounded-xl border-2 border-sky-500 bg-white shadow-2xl dark:bg-slate-900">
                  <div className="meme-checkerboard aspect-square p-1.5">
                    <img
                      src={activeItem.previewUrl}
                      alt={activeItem.desc}
                      className="h-full w-full object-contain"
                    />
                  </div>
                  <div className="truncate border-t border-slate-100 px-2 py-1 text-[11px] font-medium dark:border-slate-800">
                    {activeItem.desc || activeItem.fileName}
                  </div>
                </div>
              ) : null}
            </DragOverlay>
          </DndContext>
        )}
      </div>

      {/* Drag Drop Hint Overlay */}
      {dragOverFiles && (
        <div className="pointer-events-none absolute inset-0 z-30 flex items-center justify-center rounded-2xl bg-sky-500/15 backdrop-blur-[2px]">
          <div className="rounded-2xl border border-sky-500 bg-white px-6 py-4 text-sm font-semibold text-sky-600 shadow-xl dark:bg-slate-900 dark:text-sky-400">
            松开鼠标即可导入图片到工作区
          </div>
        </div>
      )}

      {/* Bottom Actions */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200/80 bg-slate-50/80 px-3.5 py-3 dark:border-slate-800 dark:bg-slate-950/50">
        <button
          type="button"
          onClick={onSyncOrderToQQ}
          disabled={qqCount === 0}
          className="flex items-center gap-1.5 rounded-xl bg-sky-600 px-3.5 py-2 text-xs font-semibold text-white shadow-sm transition hover:bg-sky-500 disabled:opacity-40"
          title="计算最少置顶次数并同步工作区中 QQ 表情的顺序与备注"
        >
          <CloudUpload className="h-3.5 w-3.5" />
          <span>同步排序到 QQ ({qqCount})</span>
        </button>

        <div className="flex items-center gap-1.5">
          {localCount > 0 && (
            <button
              type="button"
              onClick={() => onSendToUpload(selectedArray.length > 0 ? selectedArray : undefined, true)}
              className="flex items-center gap-1 rounded-xl border border-violet-500/30 bg-violet-500/10 px-3 py-2 text-xs font-semibold text-violet-700 transition hover:bg-violet-500/20 dark:text-violet-300"
            >
              <span>仅送本地新图入上传区 ({localCount})</span>
            </button>
          )}
          <button
            type="button"
            onClick={() => onSendToUpload(selectedArray.length > 0 ? selectedArray : undefined, false)}
            disabled={items.length === 0}
            className="flex items-center gap-1.5 rounded-xl bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white shadow-sm transition hover:bg-indigo-500 disabled:opacity-40"
          >
            <span>{selectedArray.length > 0 ? `选中送入上传区 (${selectedArray.length})` : '按序送入上传区'}</span>
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </section>
  );
}
