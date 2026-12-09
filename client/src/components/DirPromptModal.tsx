import { useEffect, useState } from 'react';
import { FolderOpen, X } from 'lucide-react';

interface DirPromptModalProps {
  open: boolean;
  title: string;
  subtitle: string;
  defaultPath: string;
  confirmLabel: string;
  extraCheckboxLabel?: string;
  extraCheckboxDefault?: boolean;
  onCancel: () => void;
  onConfirm: (folderPath: string, extraChecked: boolean) => void;
}

export function DirPromptModal({
  open,
  title,
  subtitle,
  defaultPath,
  confirmLabel,
  extraCheckboxLabel,
  extraCheckboxDefault = true,
  onCancel,
  onConfirm,
}: DirPromptModalProps) {
  const [folderPath, setFolderPath] = useState(defaultPath);
  const [extraChecked, setExtraChecked] = useState(extraCheckboxDefault);

  useEffect(() => {
    if (open) {
      setFolderPath(defaultPath);
      setExtraChecked(extraCheckboxDefault);
    }
  }, [open, defaultPath, extraCheckboxDefault]);

  if (!open) return null;

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!folderPath.trim()) return;
    onConfirm(folderPath.trim(), extraChecked);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-sm">
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-5 shadow-2xl dark:border-slate-800 dark:bg-slate-900"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-sky-500/15 text-sky-600 dark:text-sky-400">
              <FolderOpen className="h-4.5 w-4.5" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{title}</h3>
              <p className="text-xs text-slate-500 dark:text-slate-400">{subtitle}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onCancel}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <label className="mt-4 block">
          <span className="mb-1.5 block text-xs font-medium text-slate-700 dark:text-slate-300">
            本地文件夹绝对路径
          </span>
          <input
            type="text"
            autoFocus
            value={folderPath}
            onChange={(e) => setFolderPath(e.target.value)}
            placeholder="例如 E:\Memes\QQExport"
            className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900 outline-none focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          />
        </label>

        {extraCheckboxLabel && (
          <label className="mt-3 flex cursor-pointer items-center gap-2 text-xs text-slate-600 dark:text-slate-300">
            <input
              type="checkbox"
              checked={extraChecked}
              onChange={(e) => setExtraChecked(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-300 text-sky-600 focus:ring-sky-500"
            />
            <span>{extraCheckboxLabel}</span>
          </label>
        )}

        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={onCancel}
            className="rounded-xl px-4 py-2 text-xs font-medium text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
          >
            取消
          </button>
          <button
            type="submit"
            className="rounded-xl bg-sky-600 px-4 py-2 text-xs font-semibold text-white shadow-sm hover:bg-sky-500"
          >
            {confirmLabel}
          </button>
        </div>
      </form>
    </div>
  );
}
