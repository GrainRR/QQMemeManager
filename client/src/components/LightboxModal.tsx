import { useEffect, useState } from 'react';
import { Check, Copy, Save, X } from 'lucide-react';

export interface PreviewTarget {
  title: string;
  previewUrl: string;
  md5: string;
  emojiId?: string;
  desc: string;
  canEditDesc?: boolean;
  onSaveDesc?: (nextDesc: string) => Promise<void> | void;
}

interface LightboxModalProps {
  target: PreviewTarget | null;
  onClose: () => void;
}

export function LightboxModal({ target, onClose }: LightboxModalProps) {
  const [desc, setDesc] = useState('');
  const [copiedField, setCopiedField] = useState<'id' | 'md5' | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (target) {
      setDesc(target.desc);
      setCopiedField(null);
    }
  }, [target]);

  if (!target) return null;

  const copyValue = async (val: string, field: 'id' | 'md5') => {
    await navigator.clipboard.writeText(val);
    setCopiedField(field);
    setTimeout(() => setCopiedField(null), 1500);
  };

  const handleSaveDesc = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!target.onSaveDesc) return;
    setSaving(true);
    try {
      await target.onSaveDesc(desc.trim());
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl dark:border-slate-800 dark:bg-slate-900"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3 dark:border-slate-800">
          <div className="truncate text-sm font-semibold text-slate-900 dark:text-slate-100">
            {target.title}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="meme-checkerboard flex max-h-[340px] min-h-[220px] items-center justify-center p-6">
          <img
            src={target.previewUrl}
            alt={target.desc || target.title}
            className="max-h-[290px] max-w-full rounded-xl object-contain shadow-md"
          />
        </div>

        <div className="space-y-3 border-t border-slate-200 p-4 text-xs dark:border-slate-800">
          {target.canEditDesc && target.onSaveDesc ? (
            <form onSubmit={handleSaveDesc} className="flex items-center gap-2">
              <input
                type="text"
                value={desc}
                onChange={(e) => setDesc(e.target.value)}
                placeholder="输入表情备注（用于搜索或区分）"
                className="flex-1 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900 outline-none focus:border-sky-500 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
              <button
                type="submit"
                disabled={saving}
                className="flex items-center gap-1 rounded-xl bg-sky-600 px-3 py-2 font-medium text-white hover:bg-sky-500 disabled:opacity-60"
              >
                <Save className="h-3.5 w-3.5" />
                <span>{saving ? '保存中' : '保存备注'}</span>
              </button>
            </form>
          ) : (
            <div className="rounded-xl bg-slate-100 px-3 py-2 text-slate-700 dark:bg-slate-800 dark:text-slate-200">
              备注：{target.desc || '（无备注）'}
            </div>
          )}

          <div className="space-y-1.5 font-mono text-[11px] text-slate-500 dark:text-slate-400">
            <div className="flex items-center justify-between gap-2 rounded-lg bg-slate-50 px-2.5 py-1.5 dark:bg-slate-800/70">
              <span className="truncate">MD5: {target.md5 || '未知'}</span>
              {target.md5 && (
                <button
                  type="button"
                  onClick={() => copyValue(target.md5, 'md5')}
                  className="shrink-0 text-slate-400 hover:text-sky-500"
                >
                  {copiedField === 'md5' ? <Check className="h-3.5 w-3.5 text-emerald-500" /> : <Copy className="h-3.5 w-3.5" />}
                </button>
              )}
            </div>
            {target.emojiId && (
              <div className="flex items-center justify-between gap-2 rounded-lg bg-slate-50 px-2.5 py-1.5 dark:bg-slate-800/70">
                <span className="truncate">emoji_id: {target.emojiId}</span>
                <button
                  type="button"
                  onClick={() => copyValue(target.emojiId!, 'id')}
                  className="shrink-0 text-slate-400 hover:text-sky-500"
                >
                  {copiedField === 'id' ? <Check className="h-3.5 w-3.5 text-emerald-500" /> : <Copy className="h-3.5 w-3.5" />}
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
