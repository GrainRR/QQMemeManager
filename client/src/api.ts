import type {
  AppConfig,
  BatchJob,
  ConnectionStatus,
  QQFaceItem,
  ReorderPlan,
  StagedItem,
  UploadQueueItem,
  WorkspaceState,
} from './types';

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  const text = await resp.text();
  let data: T & { ok?: boolean; error?: string };
  try {
    data = JSON.parse(text) as T & { ok?: boolean; error?: string };
  } catch {
    throw new Error(`HTTP ${resp.status}: ${text.slice(0, 160)}`);
  }
  if (!resp.ok || data.ok === false) {
    throw new Error(data.error || `请求失败 (HTTP ${resp.status})`);
  }
  return data;
}

export const api = {
  getConfig() {
    return requestJson<{ config: AppConfig }>('/api/config');
  },

  updateConfig(patch: Partial<AppConfig>) {
    return requestJson<{ config: AppConfig; connection: ConnectionStatus }>('/api/config', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });
  },

  testConnection(patch?: Partial<AppConfig>) {
    return requestJson<{ connection: ConnectionStatus; config: AppConfig }>('/api/connection/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch ?? {}),
    });
  },

  fetchQQFaces(count?: number) {
    const qs = count ? `?count=${count}` : '';
    return requestJson<{ mode: string; total: number; items: QQFaceItem[] }>(`/api/qq/faces${qs}`);
  },

  deleteQQFaces(emojiIds: string[]) {
    return requestJson<{ job: BatchJob }>('/api/qq/faces/delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ emojiIds }),
    });
  },

  modifyQQFace(emojiId: string, desc: string) {
    return requestJson<{ ok: true }>('/api/qq/faces/modify', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ emojiId, desc }),
    });
  },

  moveQQFaceToFront(emojiId: string) {
    return requestJson<{ ok: true }>('/api/qq/faces/move-to-front', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ emojiId }),
    });
  },

  planReorder(targetEmojiIds: string[]) {
    return requestJson<{ currentCount: number; plan: ReorderPlan }>('/api/qq/faces/reorder/plan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ targetEmojiIds }),
    });
  },

  syncReorder(targetEmojiIds: string[], descUpdates?: Record<string, string>) {
    return requestJson<{ job: BatchJob }>('/api/qq/faces/reorder/sync', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ targetEmojiIds, descUpdates }),
    });
  },

  exportToDir(params: {
    targetDir: string;
    emojiIds?: string[];
    includeIndexPrefix?: boolean;
    writeManifest?: boolean;
  }) {
    return requestJson<{ job: BatchJob }>('/api/qq/faces/export-dir', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(params),
    });
  },

  async downloadExportZip(emojiIds?: string[]): Promise<void> {
    const resp = await fetch('/api/qq/faces/export-zip', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ emojiIds }),
    });
    if (!resp.ok) {
      const errText = await resp.text();
      throw new Error(errText || `导出 ZIP 失败 (HTTP ${resp.status})`);
    }
    const blob = await resp.blob();
    const disposition = resp.headers.get('content-disposition') || '';
    const match = disposition.match(/filename="([^"]+)"/i);
    const fileName = match?.[1] || 'qq-memes.zip';
    const objectUrl = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = objectUrl;
    a.download = fileName;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(objectUrl);
  },

  scanLocalDir(folderPath: string, target: 'workspace' | 'upload') {
    return requestJson<{
      folderPath: string;
      importedCount: number;
      skippedCount: number;
      items: StagedItem[];
      workspace: WorkspaceState;
    }>('/api/local/scan-dir', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ folderPath, target }),
    });
  },

  async stageBrowserFile(file: File, desc?: string): Promise<StagedItem> {
    const buf = await file.arrayBuffer();
    const headers: Record<string, string> = {
      'Content-Type': 'application/octet-stream',
      'X-File-Name': encodeURIComponent(file.name),
    };
    if (desc !== undefined) {
      headers['X-File-Desc'] = encodeURIComponent(desc);
    }
    const res = await requestJson<{ item: StagedItem }>('/api/files/stage', {
      method: 'POST',
      headers,
      body: buf,
    });
    return res.item;
  },

  getWorkspace() {
    return requestJson<{ state: WorkspaceState }>('/api/workspace');
  },

  setWorkspaceItems(items: StagedItem[]) {
    return requestJson<{ state: WorkspaceState }>('/api/workspace/items', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ items }),
    });
  },

  loadQQToWorkspace(emojiIds?: string[], replace = false) {
    return requestJson<{ added: number; state: WorkspaceState }>('/api/workspace/items/from-qq', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ emojiIds, replace }),
    });
  },

  setUploadQueue(items: UploadQueueItem[]) {
    return requestJson<{ state: WorkspaceState }>('/api/workspace/upload-queue', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ items }),
    });
  },

  sendWorkspaceToUpload(options: { itemIds?: string[]; onlyLocal?: boolean; replace?: boolean }) {
    return requestJson<{ added: number; state: WorkspaceState }>(
      '/api/workspace/upload-queue/from-workspace',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(options),
      },
    );
  },

  startUpload(options: {
    itemIds?: string[];
    skipDuplicates?: boolean;
    preserveVisualOrder?: boolean;
    verifyAfterUpload?: boolean;
  }) {
    return requestJson<{ job: BatchJob }>('/api/upload/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(options),
    });
  },

  listJobs() {
    return requestJson<{ jobs: BatchJob[] }>('/api/jobs');
  },

  getJob(id: string) {
    return requestJson<{ job: BatchJob }>(`/api/jobs/${encodeURIComponent(id)}`);
  },

  controlJob(id: string, action: 'pause' | 'resume' | 'cancel') {
    return requestJson<{ job: BatchJob }>(`/api/jobs/${encodeURIComponent(id)}/${action}`, {
      method: 'POST',
    });
  },
};
