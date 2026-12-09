import { randomUUID } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import JSZip from 'jszip';
import {
  detectImageFormat,
  sanitizeFileNameSegment,
  stripFileExtension,
} from './image-utils.js';
import type { MediaCache } from './media-cache.js';
import { computeMoveToFrontPlan } from './reorder-planner.js';
import type { CustomFaceBackend, RawCustomFace } from './snowluma-client.js';
import type {
  AppConfig,
  BatchJob,
  BatchJobKind,
  UploadQueueItem,
} from './types.js';
import type { WorkspaceStore } from './workspace-store.js';

function sleep(ms: number): Promise<void> {
  if (ms <= 0) return Promise.resolve();
  return new Promise((resolve) => setTimeout(resolve, ms));
}

interface JobControl {
  paused: boolean;
  cancelled: boolean;
  resumeResolvers: Array<() => void>;
}

export class JobManager {
  private readonly jobs = new Map<string, BatchJob>();
  private readonly controls = new Map<string, JobControl>();
  private readonly knownFaces = new Map<string, RawCustomFace>();

  constructor(
    private readonly getConfig: () => AppConfig,
    private readonly getBackend: () => CustomFaceBackend,
    private readonly workspaceStore: WorkspaceStore,
    private readonly mediaCache: MediaCache,
  ) {}

  rememberFaces(faces: readonly RawCustomFace[]): void {
    for (const face of faces) {
      this.knownFaces.set(face.emojiId, face);
    }
  }

  getKnownFace(emojiId: string): RawCustomFace | undefined {
    return this.knownFaces.get(emojiId);
  }

  listJobs(): BatchJob[] {
    return [...this.jobs.values()]
      .sort((a, b) => b.createdAt - a.createdAt)
      .slice(0, 30)
      .map((j) => ({ ...j, errors: [...j.errors], logs: [...j.logs] }));
  }

  getJob(id: string): BatchJob | undefined {
    const job = this.jobs.get(id);
    return job ? { ...job, errors: [...job.errors], logs: [...job.logs] } : undefined;
  }

  pauseJob(id: string): BatchJob | undefined {
    const job = this.jobs.get(id);
    const ctrl = this.controls.get(id);
    if (!job || !ctrl || job.status !== 'running') return this.getJob(id);
    ctrl.paused = true;
    job.status = 'paused';
    job.updatedAt = Date.now();
    this.appendLog(job, 'info', '任务已暂停');
    return this.getJob(id);
  }

  resumeJob(id: string): BatchJob | undefined {
    const job = this.jobs.get(id);
    const ctrl = this.controls.get(id);
    if (!job || !ctrl || job.status !== 'paused') return this.getJob(id);
    ctrl.paused = false;
    job.status = 'running';
    job.updatedAt = Date.now();
    this.appendLog(job, 'info', '任务已恢复');
    const waiters = ctrl.resumeResolvers.splice(0, ctrl.resumeResolvers.length);
    for (const resolve of waiters) resolve();
    return this.getJob(id);
  }

  cancelJob(id: string): BatchJob | undefined {
    const job = this.jobs.get(id);
    const ctrl = this.controls.get(id);
    if (!job || !ctrl || (job.status !== 'running' && job.status !== 'paused')) {
      return this.getJob(id);
    }
    ctrl.cancelled = true;
    ctrl.paused = false;
    job.status = 'cancelled';
    job.updatedAt = Date.now();
    this.appendLog(job, 'warn', '收到取消指令，即将停止剩余队列');
    const waiters = ctrl.resumeResolvers.splice(0, ctrl.resumeResolvers.length);
    for (const resolve of waiters) resolve();
    return this.getJob(id);
  }

  private createJob(kind: BatchJobKind, total: number, initialMessage: string): { job: BatchJob; ctrl: JobControl } {
    const now = Date.now();
    const job: BatchJob = {
      id: randomUUID(),
      kind,
      status: 'running',
      total,
      completed: 0,
      succeeded: 0,
      failed: 0,
      skipped: 0,
      currentLabel: '',
      errors: [],
      logs: [{ time: now, level: 'info', message: initialMessage }],
      createdAt: now,
      updatedAt: now,
    };
    const ctrl: JobControl = { paused: false, cancelled: false, resumeResolvers: [] };
    this.jobs.set(job.id, job);
    this.controls.set(job.id, ctrl);
    return { job, ctrl };
  }

  private appendLog(job: BatchJob, level: 'info' | 'warn' | 'error', message: string): void {
    job.logs.push({ time: Date.now(), level, message });
    if (job.logs.length > 300) {
      job.logs.splice(0, job.logs.length - 300);
    }
    job.updatedAt = Date.now();
  }

  private async waitIfPausedOrCancelled(ctrl: JobControl): Promise<boolean> {
    if (ctrl.cancelled) return false;
    if (!ctrl.paused) return true;
    await new Promise<void>((resolve) => {
      ctrl.resumeResolvers.push(resolve);
    });
    return !ctrl.cancelled;
  }

  private finalizeJob(job: BatchJob, ctrl: JobControl): void {
    if (ctrl.cancelled) {
      job.status = 'cancelled';
    } else if (job.succeeded === 0 && job.failed > 0) {
      job.status = 'failed';
    } else {
      job.status = 'completed';
    }
    job.currentLabel = '';
    job.updatedAt = Date.now();
  }

  startBatchDelete(emojiIds: string[]): BatchJob {
    const uniqueIds = [...new Set(emojiIds.map((x) => x.trim()).filter(Boolean))];
    const { job, ctrl } = this.createJob('delete', uniqueIds.length, `准备批量删除 ${uniqueIds.length} 个收藏表情`);

    void (async () => {
      const backend = this.getBackend();
      const delayMs = this.getConfig().requestDelayMs;

      for (const emojiId of uniqueIds) {
        if (!(await this.waitIfPausedOrCancelled(ctrl))) break;

        const face = this.knownFaces.get(emojiId);
        const label = face?.desc ? `${face.desc} (${emojiId.slice(-12)})` : emojiId;
        job.currentLabel = label;
        job.updatedAt = Date.now();

        try {
          await backend.deleteCustomFace(emojiId);
          await this.mediaCache.deleteKey(emojiId);
          this.knownFaces.delete(emojiId);
          job.succeeded++;
          this.appendLog(job, 'info', `已删除：${label}`);
        } catch (error) {
          const msg = error instanceof Error ? error.message : String(error);
          job.failed++;
          job.errors.push({ itemId: emojiId, label, error: msg });
          this.appendLog(job, 'error', `删除失败 ${label}: ${msg}`);
        } finally {
          job.completed++;
          job.updatedAt = Date.now();
        }

        if (delayMs > 0 && job.completed < job.total && !ctrl.cancelled) {
          await sleep(delayMs);
        }
      }

      this.finalizeJob(job, ctrl);
      this.appendLog(job, 'info', `批量删除结束：成功 ${job.succeeded}，失败 ${job.failed}`);
    })();

    return this.getJob(job.id)!;
  }

  startBatchUpload(options: {
    itemIds?: string[];
    skipDuplicates?: boolean;
    preserveVisualOrder?: boolean;
    verifyAfterUpload?: boolean;
  }): BatchJob {
    const state = this.workspaceStore.getState();
    const idFilter = options.itemIds ? new Set(options.itemIds) : null;
    const candidates = state.uploadQueue.filter((item) => {
      if (idFilter && !idFilter.has(item.id)) return false;
      return item.status === 'pending' || item.status === 'failed';
    });

    const skipDuplicates = options.skipDuplicates ?? true;
    const preserveVisualOrder = options.preserveVisualOrder ?? true;
    const verifyAfterUpload = options.verifyAfterUpload ?? true;

    // Because QQ add_custom_face inserts newly uploaded faces at position 0 (front),
    // uploading in reverse order ensures the visual #1 item ends up at index 0.
    const executionList = preserveVisualOrder ? candidates.slice().reverse() : candidates.slice();

    const { job, ctrl } = this.createJob(
      'upload',
      executionList.length,
      `准备批量导入 ${executionList.length} 个表情（${preserveVisualOrder ? '自动倒序以保持当前排列顺序' : '正序上传'}）`,
    );

    void (async () => {
      const backend = this.getBackend();
      const cfg = this.getConfig();
      const delayMs = cfg.requestDelayMs;
      const existingMd5s = new Set<string>();

      if (skipDuplicates) {
        try {
          const current = await backend.fetchCustomFaceDetails(Math.max(cfg.defaultFetchCount, 1000));
          this.rememberFaces(current);
          for (const face of current) {
            if (face.md5) existingMd5s.add(face.md5.toUpperCase());
          }
          this.appendLog(job, 'info', `已加载现有 QQ 收藏 ${current.length} 项用于 MD5 查重`);
        } catch (error) {
          this.appendLog(
            job,
            'warn',
            `查重拉取失败，将继续上传：${error instanceof Error ? error.message : String(error)}`,
          );
        }
      }

      const uploadedCheckList: Array<{ item: UploadQueueItem; emojiId: string }> = [];

      for (const item of executionList) {
        if (!(await this.waitIfPausedOrCancelled(ctrl))) break;

        const label = item.desc || item.fileName || item.md5;
        job.currentLabel = label;
        job.updatedAt = Date.now();

        if (skipDuplicates && existingMd5s.has(item.md5.toUpperCase())) {
          job.skipped++;
          job.completed++;
          await this.workspaceStore.updateUploadQueueItem(item.id, {
            status: 'skipped',
            error: 'QQ 收藏夹中已存在相同 MD5 的表情',
          });
          this.appendLog(job, 'warn', `跳过重复表情：${label} (${item.md5})`);
          continue;
        }

        await this.workspaceStore.updateUploadQueueItem(item.id, { status: 'uploading', error: undefined });

        try {
          let bytes: Buffer;
          if (item.localFileId) {
            const loaded = await this.workspaceStore.readLocalFile(item.localFileId);
            bytes = loaded.bytes;
          } else if (item.qqUrl || item.emojiId) {
            const cached = await this.mediaCache.getOrFetch(
              item.emojiId || item.md5,
              () => backend.fetchImageBytes({ emojiId: item.emojiId || '', url: item.qqUrl || '' }),
            );
            bytes = cached.bytes;
          } else {
            throw new Error('找不到本地文件或远程图片数据');
          }

          const source = `base64://${bytes.toString('base64')}`;
          const { emojiId } = await backend.addCustomFace(source, item.desc);
          existingMd5s.add(item.md5.toUpperCase());
          uploadedCheckList.push({ item, emojiId });

          await this.workspaceStore.updateUploadQueueItem(item.id, {
            status: 'success',
            uploadedEmojiId: emojiId,
            error: undefined,
          });
          job.succeeded++;
          this.appendLog(job, 'info', `导入成功：${label} -> ${emojiId}`);
        } catch (error) {
          const msg = error instanceof Error ? error.message : String(error);
          job.failed++;
          job.errors.push({ itemId: item.id, label, error: msg });
          await this.workspaceStore.updateUploadQueueItem(item.id, {
            status: 'failed',
            error: msg,
          });
          this.appendLog(job, 'error', `导入失败 ${label}: ${msg}`);
        } finally {
          job.completed++;
          job.updatedAt = Date.now();
        }

        if (delayMs > 0 && job.completed < job.total && !ctrl.cancelled) {
          await sleep(delayMs);
        }
      }

      if (verifyAfterUpload && uploadedCheckList.length > 0 && !ctrl.cancelled) {
        try {
          const latest = await backend.fetchCustomFaceDetails(Math.max(cfg.defaultFetchCount, 1000));
          this.rememberFaces(latest);
          const serverMd5s = new Set(latest.map((f) => f.md5.toUpperCase()));
          let missingCount = 0;
          for (const entry of uploadedCheckList) {
            if (!serverMd5s.has(entry.item.md5.toUpperCase())) {
              missingCount++;
              await this.workspaceStore.updateUploadQueueItem(entry.item.id, {
                status: 'failed',
                error: '接口未报错，但二次拉取收藏列表未检测到该表情（可能超过上限或被服务端拦截）',
              });
              job.succeeded = Math.max(0, job.succeeded - 1);
              job.failed++;
              job.errors.push({
                itemId: entry.item.id,
                label: entry.item.desc || entry.item.fileName,
                error: '二次拉取校验未在 QQ 收藏列表中找到',
              });
            }
          }
          if (missingCount > 0) {
            this.appendLog(job, 'warn', `二次校验发现 ${missingCount} 个表情未成功落库`);
          } else {
            this.appendLog(job, 'info', `二次校验通过：${uploadedCheckList.length} 个新增表情均已确认入库`);
          }
        } catch (error) {
          this.appendLog(
            job,
            'warn',
            `上传后二次校验拉取失败：${error instanceof Error ? error.message : String(error)}`,
          );
        }
      }

      this.finalizeJob(job, ctrl);
      this.appendLog(
        job,
        'info',
        `批量导入结束：成功 ${job.succeeded}，跳过 ${job.skipped}，失败 ${job.failed}`,
      );
    })();

    return this.getJob(job.id)!;
  }

  startReorderSync(options: {
    targetEmojiIds: string[];
    descUpdates?: Record<string, string>;
  }): BatchJob {
    const descEntries = Object.entries(options.descUpdates ?? {});
    const { job, ctrl } = this.createJob('reorder', 1, '正在获取 QQ 当前收藏顺序并规划最短移动序列...');

    void (async () => {
      const backend = this.getBackend();
      const cfg = this.getConfig();
      const delayMs = cfg.requestDelayMs;

      try {
        const currentFaces = await backend.fetchCustomFaceDetails(Math.max(cfg.defaultFetchCount, 2000));
        this.rememberFaces(currentFaces);
        const currentIds = currentFaces.map((f) => f.emojiId);
        const currentMap = new Map(currentFaces.map((f) => [f.emojiId, f]));

        // Filter remark updates to items that actually exist and changed
        const changedDescs = descEntries.filter(([id, newDesc]) => {
          const cur = currentMap.get(id);
          return cur !== undefined && cur.desc !== newDesc;
        });

        const plan = computeMoveToFrontPlan(currentIds, options.targetEmojiIds);
        job.total = plan.moves.length + changedDescs.length;
        job.resultMeta = {
          plannedMoves: plan.moves.length,
          preservedSuffixCount: plan.preservedSuffixCount,
          remarkUpdates: changedDescs.length,
        };
        this.appendLog(
          job,
          'info',
          `重排规划完成：保留尾部 ${plan.preservedSuffixCount} 项，需执行 ${plan.moves.length} 次置顶移动，需更新 ${changedDescs.length} 条备注`,
        );

        if (job.total === 0) {
          this.finalizeJob(job, ctrl);
          this.appendLog(job, 'info', '当前顺序与备注已与 QQ 收藏夹完全一致，无需操作');
          return;
        }

        for (const [emojiId, desc] of changedDescs) {
          if (!(await this.waitIfPausedOrCancelled(ctrl))) break;
          job.currentLabel = `更新备注: ${desc || '(清空)'}`;
          try {
            await backend.modifyCustomFace(emojiId, desc);
            job.succeeded++;
            this.appendLog(job, 'info', `已更新备注 ${emojiId} -> 「${desc}」`);
          } catch (error) {
            const msg = error instanceof Error ? error.message : String(error);
            job.failed++;
            job.errors.push({ itemId: emojiId, label: desc || emojiId, error: msg });
            this.appendLog(job, 'error', `更新备注失败 ${emojiId}: ${msg}`);
          } finally {
            job.completed++;
            job.updatedAt = Date.now();
          }
          if (delayMs > 0 && !ctrl.cancelled) await sleep(delayMs);
        }

        for (const emojiId of plan.moves) {
          if (!(await this.waitIfPausedOrCancelled(ctrl))) break;
          const face = currentMap.get(emojiId);
          const label = face?.desc ? `${face.desc} (${emojiId.slice(-10)})` : emojiId;
          job.currentLabel = `置顶移动: ${label}`;
          try {
            await backend.moveCustomFaceToFront(emojiId);
            job.succeeded++;
            this.appendLog(job, 'info', `已移至最前：${label}`);
          } catch (error) {
            const msg = error instanceof Error ? error.message : String(error);
            job.failed++;
            job.errors.push({ itemId: emojiId, label, error: msg });
            this.appendLog(job, 'error', `移动失败 ${label}: ${msg}`);
          } finally {
            job.completed++;
            job.updatedAt = Date.now();
          }
          if (delayMs > 0 && job.completed < job.total && !ctrl.cancelled) {
            await sleep(delayMs);
          }
        }
      } catch (error) {
        const msg = error instanceof Error ? error.message : String(error);
        job.failed++;
        job.errors.push({ itemId: 'plan', label: '排序同步初始化', error: msg });
        this.appendLog(job, 'error', `排序同步异常：${msg}`);
      }

      this.finalizeJob(job, ctrl);
      this.appendLog(job, 'info', `排序同步结束：成功 ${job.succeeded}，失败 ${job.failed}`);
    })();

    return this.getJob(job.id)!;
  }

  startExportToDirectory(options: {
    targetDir: string;
    emojiIds?: string[];
    includeIndexPrefix?: boolean;
    writeManifest?: boolean;
  }): BatchJob {
    const targetDir = path.resolve(options.targetDir || this.getConfig().defaultExportDir);
    const includeIndexPrefix = options.includeIndexPrefix ?? true;
    const writeManifest = options.writeManifest ?? true;
    const { job, ctrl } = this.createJob('export-dir', 1, `准备导出到目录：${targetDir}`);

    void (async () => {
      const backend = this.getBackend();
      const cfg = this.getConfig();

      try {
        await fs.mkdir(targetDir, { recursive: true });
        const allFaces = await backend.fetchCustomFaceDetails(Math.max(cfg.defaultFetchCount, 2000));
        this.rememberFaces(allFaces);
        const filterSet = options.emojiIds?.length ? new Set(options.emojiIds) : null;
        const selected = filterSet ? allFaces.filter((f) => filterSet.has(f.emojiId)) : allFaces;

        job.total = selected.length;
        job.resultMeta = { targetDir };

        const manifestItems: Array<{
          orderIndex: number;
          emojiId: string;
          md5: string;
          desc: string;
          fileName: string;
          sizeBytes: number;
        }> = [];
        const padWidth = Math.max(3, String(selected.length).length);

        for (let i = 0; i < selected.length; i++) {
          if (!(await this.waitIfPausedOrCancelled(ctrl))) break;
          const face = selected[i]!;
          const label = face.desc || face.md5.slice(0, 8);
          job.currentLabel = label;

          try {
            const cached = await this.mediaCache.getOrFetch(face.emojiId, () =>
              backend.fetchImageBytes(face),
            );
            const ext = cached.ext !== 'bin' ? cached.ext : detectImageFormat(cached.bytes).ext;
            const prefix = includeIndexPrefix ? `${String(i + 1).padStart(padWidth, '0')}_` : '';
            const descPart = face.desc ? `${sanitizeFileNameSegment(face.desc)}_` : '';
            const fileName = `${prefix}${descPart}${face.md5.slice(0, 8)}.${ext}`;
            await fs.writeFile(path.join(targetDir, fileName), cached.bytes);

            manifestItems.push({
              orderIndex: i,
              emojiId: face.emojiId,
              md5: face.md5,
              desc: face.desc,
              fileName,
              sizeBytes: cached.bytes.byteLength,
            });
            job.succeeded++;
            this.appendLog(job, 'info', `已导出：${fileName}`);
          } catch (error) {
            const msg = error instanceof Error ? error.message : String(error);
            job.failed++;
            job.errors.push({ itemId: face.emojiId, label, error: msg });
            this.appendLog(job, 'error', `导出失败 ${label}: ${msg}`);
          } finally {
            job.completed++;
            job.updatedAt = Date.now();
          }
        }

        if (writeManifest && !ctrl.cancelled) {
          const status = await backend.checkConnection().catch(() => ({ uin: '' }));
          await fs.writeFile(
            path.join(targetDir, 'manifest.json'),
            JSON.stringify(
              {
                exportedAt: new Date().toISOString(),
                uin: status.uin || '',
                count: manifestItems.length,
                items: manifestItems,
              },
              null,
              2,
            ),
            'utf8',
          );
          this.appendLog(job, 'info', '已写入 manifest.json 元数据清单');
        }
      } catch (error) {
        const msg = error instanceof Error ? error.message : String(error);
        job.failed++;
        job.errors.push({ itemId: 'export', label: targetDir, error: msg });
        this.appendLog(job, 'error', `导出初始化失败：${msg}`);
      }

      this.finalizeJob(job, ctrl);
      this.appendLog(job, 'info', `导出完成：成功 ${job.succeeded}，失败 ${job.failed}`);
    })();

    return this.getJob(job.id)!;
  }

  async buildExportZip(emojiIds?: string[]): Promise<{ buffer: Buffer; fileName: string; count: number }> {
    const backend = this.getBackend();
    const cfg = this.getConfig();
    const allFaces = await backend.fetchCustomFaceDetails(Math.max(cfg.defaultFetchCount, 2000));
    this.rememberFaces(allFaces);
    const filterSet = emojiIds?.length ? new Set(emojiIds) : null;
    const selected = filterSet ? allFaces.filter((f) => filterSet.has(f.emojiId)) : allFaces;

    const zip = new JSZip();
    const manifestItems: Array<{
      orderIndex: number;
      emojiId: string;
      md5: string;
      desc: string;
      fileName: string;
      sizeBytes: number;
    }> = [];
    const padWidth = Math.max(3, String(selected.length).length);

    for (let i = 0; i < selected.length; i++) {
      const face = selected[i]!;
      const cached = await this.mediaCache.getOrFetch(face.emojiId, () => backend.fetchImageBytes(face));
      const ext = cached.ext !== 'bin' ? cached.ext : detectImageFormat(cached.bytes).ext;
      const descPart = face.desc ? `${sanitizeFileNameSegment(face.desc)}_` : '';
      const fileName = `${String(i + 1).padStart(padWidth, '0')}_${descPart}${face.md5.slice(0, 8)}.${ext}`;
      zip.file(fileName, cached.bytes);
      manifestItems.push({
        orderIndex: i,
        emojiId: face.emojiId,
        md5: face.md5,
        desc: face.desc,
        fileName,
        sizeBytes: cached.bytes.byteLength,
      });
    }

    zip.file(
      'manifest.json',
      JSON.stringify(
        {
          exportedAt: new Date().toISOString(),
          count: manifestItems.length,
          items: manifestItems,
        },
        null,
        2,
      ),
    );

    const buffer = await zip.generateAsync({ type: 'nodebuffer', compression: 'DEFLATE' });
    const stamp = new Date().toISOString().slice(0, 10);
    return { buffer, fileName: `qq-memes-${stamp}.zip`, count: manifestItems.length };
  }

  async scanLocalDirectory(folderPath: string): Promise<{
    folderPath: string;
    items: Array<{ fileName: string; desc: string; sizeBytes: number; stagedId: string; item: Awaited<ReturnType<WorkspaceStore['saveLocalFile']>> }>;
    skipped: number;
  }> {
    const resolved = path.resolve(folderPath);
    const entries = await fs.readdir(resolved, { withFileTypes: true });

    // Read manifest.json if present so exported remarks and ordering are preserved
    const manifestDescByFile = new Map<string, string>();
    const manifestOrderByFile = new Map<string, number>();
    try {
      const manifestRaw = await fs.readFile(path.join(resolved, 'manifest.json'), 'utf8');
      const manifest = JSON.parse(manifestRaw) as {
        items?: Array<{ fileName?: string; desc?: string; orderIndex?: number }>;
      };
      manifest.items?.forEach((entry, idx) => {
        if (entry.fileName) {
          if (typeof entry.desc === 'string') manifestDescByFile.set(entry.fileName, entry.desc);
          manifestOrderByFile.set(entry.fileName, entry.orderIndex ?? idx);
        }
      });
    } catch {
      // No manifest.json present — sort alphabetically by filename
    }

    const fileEntries = entries
      .filter((e) => e.isFile() && e.name.toLowerCase() !== 'manifest.json')
      .sort((a, b) => {
        const oa = manifestOrderByFile.get(a.name);
        const ob = manifestOrderByFile.get(b.name);
        if (oa !== undefined && ob !== undefined) return oa - ob;
        if (oa !== undefined) return -1;
        if (ob !== undefined) return 1;
        return a.name.localeCompare(b.name, 'zh-CN');
      });

    const items: Array<{
      fileName: string;
      desc: string;
      sizeBytes: number;
      stagedId: string;
      item: Awaited<ReturnType<WorkspaceStore['saveLocalFile']>>;
    }> = [];
    let skipped = 0;

    for (const entry of fileEntries) {
      const fullPath = path.join(resolved, entry.name);
      try {
        const bytes = await fs.readFile(fullPath);
        const fmt = detectImageFormat(bytes);
        if (fmt.ext === 'bin') {
          skipped++;
          continue;
        }
        const desc = manifestDescByFile.get(entry.name) ?? stripFileExtension(entry.name);
        const staged = await this.workspaceStore.saveLocalFile(entry.name, bytes, desc);
        items.push({
          fileName: staged.fileName,
          desc: staged.desc,
          sizeBytes: staged.sizeBytes,
          stagedId: staged.id,
          item: staged,
        });
      } catch {
        skipped++;
      }
    }

    return { folderPath: resolved, items, skipped };
  }
}
