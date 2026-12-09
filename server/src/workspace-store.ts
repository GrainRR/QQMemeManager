import { randomUUID } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import {
  computeMd5Hex,
  detectImageFormat,
  stripFileExtension,
} from './image-utils.js';
import type { StagedItem, UploadQueueItem, WorkspaceState } from './types.js';

export class WorkspaceStore {
  private readonly statePath: string;
  private readonly stagedDir: string;
  private state: WorkspaceState = {
    workspaceItems: [],
    uploadQueue: [],
    updatedAt: Date.now(),
  };

  constructor(private readonly dataDir: string) {
    this.statePath = path.join(dataDir, 'workspace.json');
    this.stagedDir = path.join(dataDir, 'staged');
  }

  async init(): Promise<WorkspaceState> {
    await fs.mkdir(this.stagedDir, { recursive: true });
    try {
      const raw = await fs.readFile(this.statePath, 'utf8');
      const parsed = JSON.parse(raw) as Partial<WorkspaceState>;
      this.state = {
        workspaceItems: Array.isArray(parsed.workspaceItems) ? parsed.workspaceItems : [],
        uploadQueue: Array.isArray(parsed.uploadQueue) ? parsed.uploadQueue : [],
        updatedAt: typeof parsed.updatedAt === 'number' ? parsed.updatedAt : Date.now(),
      };
    } catch {
      await this.save();
    }
    return this.getState();
  }

  getState(): WorkspaceState {
    return {
      workspaceItems: this.state.workspaceItems.map((x) => ({ ...x })),
      uploadQueue: this.state.uploadQueue.map((x) => ({ ...x })),
      updatedAt: this.state.updatedAt,
    };
  }

  async saveLocalFile(fileName: string, bytes: Uint8Array, desc?: string): Promise<StagedItem> {
    const format = detectImageFormat(bytes);
    if (format.ext === 'bin') {
      throw new Error(`Unsupported or unrecognized image format: ${fileName}`);
    }

    const fileId = randomUUID();
    const diskName = `${fileId}.${format.ext}`;
    await fs.mkdir(this.stagedDir, { recursive: true });
    await fs.writeFile(path.join(this.stagedDir, diskName), bytes);

    const md5 = computeMd5Hex(bytes);
    const cleanName = path.basename(fileName) || `image.${format.ext}`;
    return {
      id: randomUUID(),
      source: 'local',
      md5,
      desc: (desc ?? stripFileExtension(cleanName)).trim(),
      fileName: cleanName,
      mimeType: format.mimeType,
      ext: format.ext,
      sizeBytes: bytes.byteLength,
      localFileId: diskName,
      previewUrl: `/api/media/local/${encodeURIComponent(diskName)}`,
      addedAt: Date.now(),
    };
  }

  async readLocalFile(localFileId: string): Promise<{ bytes: Buffer; mimeType: string }> {
    const safeName = path.basename(localFileId);
    const fullPath = path.join(this.stagedDir, safeName);
    const bytes = await fs.readFile(fullPath);
    const { mimeType } = detectImageFormat(bytes);
    return { bytes, mimeType };
  }

  async setWorkspaceItems(items: StagedItem[]): Promise<WorkspaceState> {
    this.state.workspaceItems = items.map((x) => ({ ...x }));
    this.state.updatedAt = Date.now();
    await this.save();
    await this.pruneUnusedStagedFiles();
    return this.getState();
  }

  async appendWorkspaceItems(items: StagedItem[], deduplicateByKey = true): Promise<WorkspaceState> {
    const next = this.state.workspaceItems.slice();
    const existingKeys = new Set(next.map((item) => item.emojiId || item.md5));
    for (const item of items) {
      const key = item.emojiId || item.md5;
      if (deduplicateByKey && existingKeys.has(key)) {
        continue;
      }
      existingKeys.add(key);
      next.push({ ...item });
    }
    return this.setWorkspaceItems(next);
  }

  async setUploadQueue(items: UploadQueueItem[]): Promise<WorkspaceState> {
    this.state.uploadQueue = items.map((x) => ({ ...x }));
    this.state.updatedAt = Date.now();
    await this.save();
    await this.pruneUnusedStagedFiles();
    return this.getState();
  }

  async appendUploadQueue(items: UploadQueueItem[]): Promise<WorkspaceState> {
    const next = this.state.uploadQueue.slice();
    for (const item of items) {
      next.push({ ...item });
    }
    return this.setUploadQueue(next);
  }

  async updateUploadQueueItem(id: string, patch: Partial<UploadQueueItem>): Promise<void> {
    const idx = this.state.uploadQueue.findIndex((item) => item.id === id);
    if (idx < 0) return;
    this.state.uploadQueue[idx] = { ...this.state.uploadQueue[idx]!, ...patch };
    this.state.updatedAt = Date.now();
    await this.save();
  }

  private async pruneUnusedStagedFiles(): Promise<void> {
    const referenced = new Set<string>();
    for (const item of this.state.workspaceItems) {
      if (item.localFileId) referenced.add(path.basename(item.localFileId));
    }
    for (const item of this.state.uploadQueue) {
      if (item.localFileId) referenced.add(path.basename(item.localFileId));
    }
    try {
      const entries = await fs.readdir(this.stagedDir);
      await Promise.all(
        entries
          .filter((name) => !referenced.has(name))
          .map((name) => fs.unlink(path.join(this.stagedDir, name)).catch(() => undefined)),
      );
    } catch {
      // Ignore cleanup errors when staged dir is missing.
    }
  }

  private async save(): Promise<void> {
    await fs.mkdir(this.dataDir, { recursive: true });
    await fs.writeFile(this.statePath, JSON.stringify(this.state, null, 2), 'utf8');
  }
}
