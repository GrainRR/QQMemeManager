export type BackendMode = 'snowluma' | 'mock';

export interface AppConfig {
  mode: BackendMode;
  snowlumaUrl: string;
  accessToken: string;
  defaultFetchCount: number;
  defaultExportDir: string;
  requestDelayMs: number;
  timeoutMs: number;
}

export interface ConnectionStatus {
  mode: BackendMode;
  online: boolean;
  uin: string;
  nickname: string;
  message: string;
}

export interface QQFaceItem {
  emojiId: string;
  md5: string;
  desc: string;
  url: string;
  proxyUrl: string;
  orderIndex: number;
}

export type ItemSource = 'qq' | 'local';

export interface StagedItem {
  id: string;
  source: ItemSource;
  emojiId?: string;
  md5: string;
  desc: string;
  fileName: string;
  mimeType: string;
  ext: string;
  sizeBytes: number;
  localFileId?: string;
  qqUrl?: string;
  previewUrl: string;
  addedAt: number;
}

export type UploadStatus = 'pending' | 'uploading' | 'success' | 'skipped' | 'failed';

export interface UploadQueueItem extends StagedItem {
  status: UploadStatus;
  error?: string;
  uploadedEmojiId?: string;
}

export interface WorkspaceState {
  workspaceItems: StagedItem[];
  uploadQueue: UploadQueueItem[];
  updatedAt: number;
}

export type BatchJobKind = 'delete' | 'upload' | 'reorder' | 'export-dir';
export type BatchJobStatus = 'running' | 'paused' | 'completed' | 'cancelled' | 'failed';

export interface JobErrorEntry {
  itemId: string;
  label: string;
  error: string;
}

export interface JobLogEntry {
  time: number;
  level: 'info' | 'warn' | 'error';
  message: string;
}

export interface BatchJob {
  id: string;
  kind: BatchJobKind;
  status: BatchJobStatus;
  total: number;
  completed: number;
  succeeded: number;
  failed: number;
  skipped: number;
  currentLabel: string;
  errors: JobErrorEntry[];
  logs: JobLogEntry[];
  createdAt: number;
  updatedAt: number;
  resultMeta?: Record<string, unknown>;
}

export interface ReorderPlan {
  finalOrder: string[];
  moves: string[];
  preservedSuffixCount: number;
}

export type ViewLayoutMode = 'split' | 'export' | 'workspace' | 'upload';
