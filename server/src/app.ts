import fs from 'node:fs/promises';
import http, { type IncomingMessage, type ServerResponse } from 'node:http';
import path from 'node:path';
import { ConfigStore } from './config-store.js';
import { md5FromEmojiId } from './image-utils.js';
import { JobManager } from './job-manager.js';
import { MediaCache } from './media-cache.js';
import { computeMoveToFrontPlan } from './reorder-planner.js';
import {
  MockFaceBackend,
  SnowLumaHttpBackend,
  type CustomFaceBackend,
  type RawCustomFace,
} from './snowluma-client.js';
import type {
  AppConfig,
  QQFaceItem,
  StagedItem,
  UploadQueueItem,
} from './types.js';
import { WorkspaceStore } from './workspace-store.js';

export interface ServerAppContext {
  configStore: ConfigStore;
  workspaceStore: WorkspaceStore;
  mediaCache: MediaCache;
  jobManager: JobManager;
  getBackend: () => CustomFaceBackend;
}

export interface CreateAppOptions {
  dataDir: string;
  staticDir?: string;
  snowlumaBackend?: CustomFaceBackend;
  mockBackend?: CustomFaceBackend;
  initialConfig?: Partial<AppConfig>;
}

const STATIC_MIME: Record<string, string> = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
};

function sendJson(res: ServerResponse, status: number, payload: unknown): void {
  const body = Buffer.from(JSON.stringify(payload), 'utf8');
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': body.byteLength,
    'Cache-Control': 'no-store',
  });
  res.end(body);
}

async function readBodyBuffer(req: IncomingMessage, maxBytes = 64 * 1024 * 1024): Promise<Buffer> {
  const chunks: Buffer[] = [];
  let total = 0;
  for await (const chunk of req) {
    const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    total += buf.byteLength;
    if (total > maxBytes) {
      throw new Error(`Payload exceeds ${maxBytes} bytes`);
    }
    chunks.push(buf);
  }
  return Buffer.concat(chunks);
}

async function readJsonBody<T = Record<string, unknown>>(req: IncomingMessage): Promise<T> {
  const buf = await readBodyBuffer(req, 10 * 1024 * 1024);
  if (buf.length === 0) return {} as T;
  return JSON.parse(buf.toString('utf8')) as T;
}

function toQQFaceItem(raw: RawCustomFace, index: number): QQFaceItem {
  return {
    emojiId: raw.emojiId,
    md5: raw.md5,
    desc: raw.desc,
    url: raw.url,
    proxyUrl: `/api/media/qq/${encodeURIComponent(raw.emojiId)}`,
    orderIndex: index,
  };
}

function fallbackUrlForEmojiId(emojiId: string): string | null {
  const parts = emojiId.split('_');
  const uin = parts[0];
  if (!uin || !/^\d+$/.test(uin) || !md5FromEmojiId(emojiId)) return null;
  return `https://p.qpic.cn/qq_expression/${uin}/${emojiId}/0`;
}

export async function createMemeManagerApp(options: CreateAppOptions): Promise<{
  server: http.Server;
  ctx: ServerAppContext;
}> {
  const configStore = new ConfigStore(options.dataDir, options.initialConfig);
  const workspaceStore = new WorkspaceStore(options.dataDir);
  const mediaCache = new MediaCache(options.dataDir);

  await Promise.all([configStore.init(), workspaceStore.init(), mediaCache.init()]);

  const snowlumaBackend = options.snowlumaBackend ?? new SnowLumaHttpBackend(() => configStore.get());
  const mockBackend = options.mockBackend ?? new MockFaceBackend(true);
  const getBackend = (): CustomFaceBackend =>
    configStore.get().mode === 'mock' ? mockBackend : snowlumaBackend;

  const jobManager = new JobManager(() => configStore.get(), getBackend, workspaceStore, mediaCache);
  const ctx: ServerAppContext = { configStore, workspaceStore, mediaCache, jobManager, getBackend };

  const handleApi = async (req: IncomingMessage, res: ServerResponse, url: URL): Promise<boolean> => {
    const pathname = url.pathname;
    const method = (req.method || 'GET').toUpperCase();

    if (!pathname.startsWith('/api/')) {
      return false;
    }

    try {
      // ─── Health & Config ───
      if (method === 'GET' && pathname === '/api/health') {
        sendJson(res, 200, { ok: true, time: Date.now() });
        return true;
      }

      if (method === 'GET' && pathname === '/api/config') {
        sendJson(res, 200, { ok: true, config: configStore.get() });
        return true;
      }

      if (method === 'PUT' && pathname === '/api/config') {
        const body = await readJsonBody<Partial<AppConfig>>(req);
        const updated = await configStore.update(body);
        const status = await getBackend().checkConnection();
        sendJson(res, 200, { ok: true, config: updated, connection: status });
        return true;
      }

      if (method === 'POST' && pathname === '/api/connection/test') {
        const body = await readJsonBody<Partial<AppConfig>>(req);
        if (Object.keys(body).length > 0) {
          await configStore.update(body);
        }
        const status = await getBackend().checkConnection();
        sendJson(res, 200, { ok: true, connection: status, config: configStore.get() });
        return true;
      }

      // ─── QQ Collection (Export Zone) ───
      if (method === 'GET' && pathname === '/api/qq/faces') {
        const cfg = configStore.get();
        const count = Math.max(1, Math.min(2000, Number(url.searchParams.get('count')) || cfg.defaultFetchCount));
        const raw = await getBackend().fetchCustomFaceDetails(count);
        jobManager.rememberFaces(raw);
        sendJson(res, 200, {
          ok: true,
          mode: cfg.mode,
          total: raw.length,
          items: raw.map((item, idx) => toQQFaceItem(item, idx)),
        });
        return true;
      }

      if (method === 'POST' && pathname === '/api/qq/faces/delete') {
        const body = await readJsonBody<{ emojiIds?: string[] }>(req);
        const emojiIds = Array.isArray(body.emojiIds) ? body.emojiIds : [];
        if (emojiIds.length === 0) {
          sendJson(res, 400, { ok: false, error: '请选择至少一个要删除的表情' });
          return true;
        }
        const job = jobManager.startBatchDelete(emojiIds);
        sendJson(res, 202, { ok: true, job });
        return true;
      }

      if (method === 'POST' && pathname === '/api/qq/faces/modify') {
        const body = await readJsonBody<{ emojiId?: string; desc?: string }>(req);
        const emojiId = String(body.emojiId || '').trim();
        if (!emojiId) {
          sendJson(res, 400, { ok: false, error: 'emojiId 不能为空' });
          return true;
        }
        await getBackend().modifyCustomFace(emojiId, String(body.desc ?? ''));
        sendJson(res, 200, { ok: true });
        return true;
      }

      if (method === 'POST' && pathname === '/api/qq/faces/move-to-front') {
        const body = await readJsonBody<{ emojiId?: string }>(req);
        const emojiId = String(body.emojiId || '').trim();
        if (!emojiId) {
          sendJson(res, 400, { ok: false, error: 'emojiId 不能为空' });
          return true;
        }
        await getBackend().moveCustomFaceToFront(emojiId);
        sendJson(res, 200, { ok: true });
        return true;
      }

      if (method === 'POST' && pathname === '/api/qq/faces/reorder/plan') {
        const body = await readJsonBody<{ targetEmojiIds?: string[] }>(req);
        const cfg = configStore.get();
        const current = await getBackend().fetchCustomFaceDetails(Math.max(cfg.defaultFetchCount, 2000));
        jobManager.rememberFaces(current);
        const plan = computeMoveToFrontPlan(
          current.map((f) => f.emojiId),
          Array.isArray(body.targetEmojiIds) ? body.targetEmojiIds : [],
        );
        sendJson(res, 200, { ok: true, currentCount: current.length, plan });
        return true;
      }

      if (method === 'POST' && pathname === '/api/qq/faces/reorder/sync') {
        const body = await readJsonBody<{
          targetEmojiIds?: string[];
          descUpdates?: Record<string, string>;
        }>(req);
        const targetEmojiIds = Array.isArray(body.targetEmojiIds) ? body.targetEmojiIds : [];
        const job = jobManager.startReorderSync({
          targetEmojiIds,
          descUpdates: body.descUpdates,
        });
        sendJson(res, 202, { ok: true, job });
        return true;
      }

      if (method === 'POST' && pathname === '/api/qq/faces/export-dir') {
        const body = await readJsonBody<{
          targetDir?: string;
          emojiIds?: string[];
          includeIndexPrefix?: boolean;
          writeManifest?: boolean;
        }>(req);
        const targetDir = String(body.targetDir || configStore.get().defaultExportDir).trim();
        const job = jobManager.startExportToDirectory({
          targetDir,
          emojiIds: Array.isArray(body.emojiIds) ? body.emojiIds : undefined,
          includeIndexPrefix: body.includeIndexPrefix,
          writeManifest: body.writeManifest,
        });
        sendJson(res, 202, { ok: true, job });
        return true;
      }

      if (method === 'POST' && pathname === '/api/qq/faces/export-zip') {
        const body = await readJsonBody<{ emojiIds?: string[] }>(req);
        const { buffer, fileName } = await jobManager.buildExportZip(
          Array.isArray(body.emojiIds) ? body.emojiIds : undefined,
        );
        res.writeHead(200, {
          'Content-Type': 'application/zip',
          'Content-Disposition': `attachment; filename="${fileName}"`,
          'Content-Length': buffer.byteLength,
        });
        res.end(buffer);
        return true;
      }

      // ─── Local Directory Scan & File Staging ───
      if (method === 'POST' && pathname === '/api/local/scan-dir') {
        const body = await readJsonBody<{ folderPath?: string; target?: 'workspace' | 'upload' }>(req);
        const folderPath = String(body.folderPath || '').trim();
        if (!folderPath) {
          sendJson(res, 400, { ok: false, error: '请输入要扫描的本地文件夹路径' });
          return true;
        }
        const scanned = await jobManager.scanLocalDirectory(folderPath);
        const stagedItems = scanned.items.map((x) => x.item);

        if (body.target === 'workspace') {
          await workspaceStore.appendWorkspaceItems(stagedItems);
        } else if (body.target === 'upload') {
          const uploadItems: UploadQueueItem[] = stagedItems.map((item) => ({
            ...item,
            status: 'pending',
          }));
          await workspaceStore.appendUploadQueue(uploadItems);
        }

        sendJson(res, 200, {
          ok: true,
          folderPath: scanned.folderPath,
          importedCount: stagedItems.length,
          skippedCount: scanned.skipped,
          items: stagedItems,
          workspace: workspaceStore.getState(),
        });
        return true;
      }

      if (method === 'POST' && pathname === '/api/files/stage') {
        const rawName = decodeURIComponent(String(req.headers['x-file-name'] || 'meme.png'));
        const rawDescHeader = req.headers['x-file-desc'];
        const desc = typeof rawDescHeader === 'string' ? decodeURIComponent(rawDescHeader) : undefined;
        const bytes = await readBodyBuffer(req, 32 * 1024 * 1024);
        const item = await workspaceStore.saveLocalFile(rawName, bytes, desc);
        sendJson(res, 200, { ok: true, item });
        return true;
      }

      // ─── Workspace & Upload Queue State ───
      if (method === 'GET' && pathname === '/api/workspace') {
        sendJson(res, 200, { ok: true, state: workspaceStore.getState() });
        return true;
      }

      if (method === 'PUT' && pathname === '/api/workspace/items') {
        const body = await readJsonBody<{ items?: StagedItem[] }>(req);
        const next = await workspaceStore.setWorkspaceItems(Array.isArray(body.items) ? body.items : []);
        sendJson(res, 200, { ok: true, state: next });
        return true;
      }

      if (method === 'POST' && pathname === '/api/workspace/items/from-qq') {
        const body = await readJsonBody<{ emojiIds?: string[]; replace?: boolean }>(req);
        const cfg = configStore.get();
        const faces = await getBackend().fetchCustomFaceDetails(Math.max(cfg.defaultFetchCount, 2000));
        jobManager.rememberFaces(faces);
        const filterSet = body.emojiIds?.length ? new Set(body.emojiIds) : null;
        const picked = filterSet ? faces.filter((f) => filterSet.has(f.emojiId)) : faces;

        const staged: StagedItem[] = picked.map((face) => ({
          id: `qq:${face.emojiId}`,
          source: 'qq',
          emojiId: face.emojiId,
          md5: face.md5,
          desc: face.desc,
          fileName: `${face.desc || face.md5.slice(0, 8)}.img`,
          mimeType: 'image/unknown',
          ext: 'img',
          sizeBytes: 0,
          qqUrl: face.url,
          previewUrl: `/api/media/qq/${encodeURIComponent(face.emojiId)}`,
          addedAt: Date.now(),
        }));

        const next = body.replace
          ? await workspaceStore.setWorkspaceItems(staged)
          : await workspaceStore.appendWorkspaceItems(staged, true);
        sendJson(res, 200, { ok: true, added: staged.length, state: next });
        return true;
      }

      if (method === 'PUT' && pathname === '/api/workspace/upload-queue') {
        const body = await readJsonBody<{ items?: UploadQueueItem[] }>(req);
        const next = await workspaceStore.setUploadQueue(Array.isArray(body.items) ? body.items : []);
        sendJson(res, 200, { ok: true, state: next });
        return true;
      }

      if (method === 'POST' && pathname === '/api/workspace/upload-queue/from-workspace') {
        const body = await readJsonBody<{ itemIds?: string[]; onlyLocal?: boolean; replace?: boolean }>(req);
        const state = workspaceStore.getState();
        const idFilter = body.itemIds?.length ? new Set(body.itemIds) : null;
        const picked = state.workspaceItems.filter((item) => {
          if (idFilter && !idFilter.has(item.id)) return false;
          if (body.onlyLocal && item.source !== 'local') return false;
          return true;
        });
        const queued: UploadQueueItem[] = picked.map((item) => ({
          ...item,
          id: `upload:${item.id}:${Date.now()}`,
          status: 'pending',
          error: undefined,
          uploadedEmojiId: undefined,
        }));
        const next = body.replace
          ? await workspaceStore.setUploadQueue(queued)
          : await workspaceStore.appendUploadQueue(queued);
        sendJson(res, 200, { ok: true, added: queued.length, state: next });
        return true;
      }

      if (method === 'POST' && pathname === '/api/upload/start') {
        const body = await readJsonBody<{
          itemIds?: string[];
          skipDuplicates?: boolean;
          preserveVisualOrder?: boolean;
          verifyAfterUpload?: boolean;
        }>(req);
        const job = jobManager.startBatchUpload(body);
        sendJson(res, 202, { ok: true, job });
        return true;
      }

      // ─── Jobs ───
      if (method === 'GET' && pathname === '/api/jobs') {
        sendJson(res, 200, { ok: true, jobs: jobManager.listJobs() });
        return true;
      }

      const jobMatch = pathname.match(/^\/api\/jobs\/([^/]+)(?:\/(pause|resume|cancel))?$/);
      if (jobMatch) {
        const jobId = decodeURIComponent(jobMatch[1]!);
        const action = jobMatch[2];
        if (method === 'GET' && !action) {
          const job = jobManager.getJob(jobId);
          if (!job) {
            sendJson(res, 404, { ok: false, error: '任务不存在' });
            return true;
          }
          sendJson(res, 200, { ok: true, job });
          return true;
        }
        if (method === 'POST' && action) {
          const job =
            action === 'pause'
              ? jobManager.pauseJob(jobId)
              : action === 'resume'
                ? jobManager.resumeJob(jobId)
                : jobManager.cancelJob(jobId);
          if (!job) {
            sendJson(res, 404, { ok: false, error: '任务不存在' });
            return true;
          }
          sendJson(res, 200, { ok: true, job });
          return true;
        }
      }

      // ─── Media Proxy & Local Preview ───
      if (method === 'GET' && pathname.startsWith('/api/media/qq/')) {
        const emojiId = decodeURIComponent(pathname.slice('/api/media/qq/'.length));
        const known = jobManager.getKnownFace(emojiId);
        const remoteUrl = known?.url || fallbackUrlForEmojiId(emojiId) || '';
        const entry = await mediaCache.getOrFetch(emojiId, () =>
          getBackend().fetchImageBytes({ emojiId, url: remoteUrl }),
        );
        res.writeHead(200, {
          'Content-Type': entry.mimeType,
          'Content-Length': entry.bytes.byteLength,
          'Cache-Control': 'public, max-age=86400',
        });
        res.end(entry.bytes);
        return true;
      }

      if (method === 'GET' && pathname.startsWith('/api/media/local/')) {
        const fileId = decodeURIComponent(pathname.slice('/api/media/local/'.length));
        const { bytes, mimeType } = await workspaceStore.readLocalFile(fileId);
        res.writeHead(200, {
          'Content-Type': mimeType,
          'Content-Length': bytes.byteLength,
          'Cache-Control': 'public, max-age=86400',
        });
        res.end(bytes);
        return true;
      }

      sendJson(res, 404, { ok: false, error: `未知接口: ${method} ${pathname}` });
      return true;
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      sendJson(res, 500, { ok: false, error: message });
      return true;
    }
  };

  const serveStatic = async (res: ServerResponse, url: URL): Promise<void> => {
    if (!options.staticDir) {
      sendJson(res, 404, { ok: false, error: 'Static UI directory not configured' });
      return;
    }
    const safeRel = path.normalize(decodeURIComponent(url.pathname)).replace(/^(\.\.[/\\])+/, '');
    const candidate = path.join(options.staticDir, safeRel === '/' || safeRel === '\\' ? 'index.html' : safeRel);

    const tryServeFile = async (filePath: string): Promise<boolean> => {
      try {
        const stat = await fs.stat(filePath);
        if (!stat.isFile()) return false;
        const bytes = await fs.readFile(filePath);
        const ext = path.extname(filePath).toLowerCase();
        res.writeHead(200, {
          'Content-Type': STATIC_MIME[ext] ?? 'application/octet-stream',
          'Content-Length': bytes.byteLength,
        });
        res.end(bytes);
        return true;
      } catch {
        return false;
      }
    };

    if (await tryServeFile(candidate)) return;
    if (await tryServeFile(path.join(options.staticDir, 'index.html'))) return;
    sendJson(res, 404, { ok: false, error: 'Not Found' });
  };

  const server = http.createServer((req, res) => {
    const url = new URL(req.url || '/', 'http://127.0.0.1');
    void (async () => {
      const handled = await handleApi(req, res, url);
      if (!handled) {
        await serveStatic(res, url);
      }
    })().catch((error) => {
      if (!res.headersSent) {
        sendJson(res, 500, { ok: false, error: error instanceof Error ? error.message : String(error) });
      }
    });
  });

  return { server, ctx };
}
