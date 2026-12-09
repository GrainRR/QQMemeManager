import fs from 'node:fs/promises';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { deflateSync } from 'node:zlib';
import JSZip from 'jszip';
import { afterEach, describe, expect, it } from 'vitest';
import { createMemeManagerApp } from '../src/app.js';
import { SnowLumaHttpBackend } from '../src/snowluma-client.js';
import type { BatchJob, QQFaceItem, StagedItem, UploadQueueItem } from '../src/types.js';

const tempDirs: string[] = [];
const servers: http.Server[] = [];

async function makeTempDir(): Promise<string> {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'mememanager-test-'));
  tempDirs.push(dir);
  return dir;
}

async function listenEphemeral(server: http.Server): Promise<string> {
  servers.push(server);
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const addr = server.address();
  if (!addr || typeof addr === 'string') {
    throw new Error('Unexpected server address');
  }
  return `http://127.0.0.1:${addr.port}`;
}

async function waitForJob(baseUrl: string, jobId: string): Promise<BatchJob> {
  for (let i = 0; i < 100; i++) {
    const resp = await fetch(`${baseUrl}/api/jobs/${jobId}`);
    const body = (await resp.json()) as { job: BatchJob };
    if (body.job.status !== 'running' && body.job.status !== 'paused') {
      return body.job;
    }
    await new Promise((r) => setTimeout(r, 20));
  }
  throw new Error(`Timed out waiting for job ${jobId}`);
}

function tinyValidPng(seedByte: number): Buffer {
  const raw = Buffer.from([0, seedByte & 0xff, (seedByte * 3) & 0xff, (seedByte * 7) & 0xff, 255]);
  const ihdr = Buffer.from([0, 0, 0, 1, 0, 0, 0, 1, 8, 6, 0, 0, 0]);
  const chunk = (type: string, data: Buffer) => {
    let c = 0xffffffff;
    const typeAndData = Buffer.concat([Buffer.from(type, 'ascii'), data]);
    for (const byte of typeAndData) {
      c ^= byte;
      for (let k = 0; k < 8; k++) c = (c >>> 1) ^ (c & 1 ? 0xedb88320 : 0);
    }
    const len = Buffer.alloc(4);
    len.writeUInt32BE(data.length, 0);
    const crc = Buffer.alloc(4);
    crc.writeUInt32BE((c ^ 0xffffffff) >>> 0, 0);
    return Buffer.concat([len, typeAndData, crc]);
  };
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk('IHDR', ihdr),
    chunk('IDAT', deflateSync(raw)),
    chunk('IEND', Buffer.alloc(0)),
  ]);
}

afterEach(async () => {
  while (servers.length > 0) {
    const srv = servers.pop()!;
    await new Promise<void>((resolve) => srv.close(() => resolve()));
  }
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop()!;
    await fs.rm(dir, { recursive: true, force: true }).catch(() => undefined);
  }
});

describe('MemeManager API end-to-end (Mock mode)', () => {
  it('supports fetch, proxy image, export dir/zip, local scan, workspace reorder sync, batch upload, and batch delete', async () => {
    const dataDir = await makeTempDir();
    const exportDir = path.join(dataDir, 'exported');
    const { server } = await createMemeManagerApp({
      dataDir,
      initialConfig: {
        mode: 'mock',
        requestDelayMs: 0,
        defaultExportDir: exportDir,
      },
    });
    const baseUrl = await listenEphemeral(server);

    // 1. Fetch QQ faces
    const listResp = await fetch(`${baseUrl}/api/qq/faces`);
    expect(listResp.status).toBe(200);
    const listJson = (await listResp.json()) as { items: QQFaceItem[] };
    expect(listJson.items.length).toBe(8);

    // 2. Fetch proxied media image
    const first = listJson.items[0]!;
    const mediaResp = await fetch(`${baseUrl}${first.proxyUrl}`);
    expect(mediaResp.status).toBe(200);
    expect(mediaResp.headers.get('content-type')).toBe('image/png');

    // 3. Export to directory
    const exportDirResp = await fetch(`${baseUrl}/api/qq/faces/export-dir`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ targetDir: exportDir, emojiIds: listJson.items.slice(0, 3).map((x) => x.emojiId) }),
    });
    expect(exportDirResp.status).toBe(202);
    const exportDirBody = (await exportDirResp.json()) as { job: BatchJob };
    const exportJob = await waitForJob(baseUrl, exportDirBody.job.id);
    expect(exportJob.status).toBe('completed');
    expect(exportJob.succeeded).toBe(3);

    const exportedFiles = await fs.readdir(exportDir);
    expect(exportedFiles).toContain('manifest.json');
    expect(exportedFiles.length).toBe(4);

    // 4. Export ZIP
    const zipResp = await fetch(`${baseUrl}/api/qq/faces/export-zip`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ emojiIds: listJson.items.slice(0, 2).map((x) => x.emojiId) }),
    });
    expect(zipResp.status).toBe(200);
    const zipBuf = Buffer.from(await zipResp.arrayBuffer());
    const parsedZip = await JSZip.loadAsync(zipBuf);
    expect(Object.keys(parsedZip.files)).toContain('manifest.json');
    expect(Object.keys(parsedZip.files).length).toBe(3);

    // 5. Scan exported directory into workspace
    const scanResp = await fetch(`${baseUrl}/api/local/scan-dir`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ folderPath: exportDir, target: 'workspace' }),
    });
    const scanJson = (await scanResp.json()) as { importedCount: number; items: StagedItem[] };
    expect(scanJson.importedCount).toBe(3);
    expect(scanJson.items[0]!.desc).toBe(listJson.items[0]!.desc);

    // 6. Load QQ faces into workspace, reverse them, and sync reorder to QQ
    await fetch(`${baseUrl}/api/workspace/items/from-qq`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ replace: true }),
    });
    const reversedIds = listJson.items.map((x) => x.emojiId).reverse();
    const syncResp = await fetch(`${baseUrl}/api/qq/faces/reorder/sync`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        targetEmojiIds: reversedIds,
        descUpdates: { [reversedIds[0]!]: '新置顶备注' },
      }),
    });
    const syncBody = (await syncResp.json()) as { job: BatchJob };
    const syncJob = await waitForJob(baseUrl, syncBody.job.id);
    expect(syncJob.status).toBe('completed');

    const afterSync = (await (await fetch(`${baseUrl}/api/qq/faces`)).json()) as { items: QQFaceItem[] };
    expect(afterSync.items.map((x) => x.emojiId)).toEqual(reversedIds);
    expect(afterSync.items[0]!.desc).toBe('新置顶备注');

    // 7. Stage 2 new images + 1 duplicate and batch upload preserving order
    const pngA = tinyValidPng(11);
    const pngB = tinyValidPng(77);
    const stageA = (await (
      await fetch(`${baseUrl}/api/files/stage`, {
        method: 'POST',
        headers: { 'X-File-Name': encodeURIComponent('第一张.png') },
        body: pngA,
      })
    ).json()) as { item: StagedItem };
    const stageB = (await (
      await fetch(`${baseUrl}/api/files/stage`, {
        method: 'POST',
        headers: { 'X-File-Name': encodeURIComponent('第二张.png') },
        body: pngB,
      })
    ).json()) as { item: StagedItem };

    const queue: UploadQueueItem[] = [
      { ...stageA.item, status: 'pending' },
      { ...stageB.item, status: 'pending' },
    ];
    await fetch(`${baseUrl}/api/workspace/upload-queue`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ items: queue }),
    });

    const uploadStart = (await (
      await fetch(`${baseUrl}/api/upload/start`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ skipDuplicates: true, preserveVisualOrder: true, verifyAfterUpload: true }),
      })
    ).json()) as { job: BatchJob };
    const uploadJob = await waitForJob(baseUrl, uploadStart.job.id);
    expect(uploadJob.status).toBe('completed');
    expect(uploadJob.succeeded).toBe(2);

    const afterUpload = (await (await fetch(`${baseUrl}/api/qq/faces`)).json()) as { items: QQFaceItem[] };
    expect(afterUpload.items.length).toBe(10);
    // Preserve visual order: 第一张 should be index 0, 第二张 index 1
    expect(afterUpload.items[0]!.desc).toBe('第一张');
    expect(afterUpload.items[1]!.desc).toBe('第二张');

    // 8. Batch delete 2 items
    const delIds = [afterUpload.items[0]!.emojiId, afterUpload.items[1]!.emojiId];
    const delResp = (await (
      await fetch(`${baseUrl}/api/qq/faces/delete`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ emojiIds: delIds }),
      })
    ).json()) as { job: BatchJob };
    const delJob = await waitForJob(baseUrl, delResp.job.id);
    expect(delJob.status).toBe('completed');
    expect(delJob.succeeded).toBe(2);

    const afterDelete = (await (await fetch(`${baseUrl}/api/qq/faces`)).json()) as { items: QQFaceItem[] };
    expect(afterDelete.items.length).toBe(8);
  });
});

describe('SnowLumaHttpBackend protocol mapping', () => {
  it('sends correct OneBot HTTP actions and Bearer authorization headers', async () => {
    const calls: Array<{ path: string; auth: string | undefined; body: unknown }> = [];
    const fakeSnowLuma = http.createServer((req, res) => {
      const chunks: Buffer[] = [];
      req.on('data', (c) => chunks.push(c));
      req.on('end', () => {
        const body = chunks.length ? JSON.parse(Buffer.concat(chunks).toString('utf8')) : {};
        calls.push({ path: req.url || '', auth: req.headers.authorization, body });

        let data: unknown = null;
        if (req.url === '/get_login_info') {
          data = { user_id: 2550419068, nickname: 'Tester' };
        } else if (req.url === '/get_status') {
          data = { online: true, good: true };
        } else if (req.url === '/fetch_custom_face_detail') {
          data = [
            {
              emoji_id: '2550419068_0_0_0_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA_0_0',
              url: 'https://p.qpic.cn/qq_expression/2550419068/2550419068_0_0_0_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA_0_0/0',
              md5: 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA',
              desc: '测试',
            },
          ];
        } else if (req.url === '/add_custom_face') {
          data = { emoji_id: '2550419068_0_0_0_BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB_0_0' };
        }
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ status: 'ok', retcode: 0, data }));
      });
    });

    const url = await listenEphemeral(fakeSnowLuma);
    const backend = new SnowLumaHttpBackend(() => ({
      mode: 'snowluma',
      snowlumaUrl: url,
      accessToken: 'secret-token',
      defaultFetchCount: 500,
      defaultExportDir: '',
      requestDelayMs: 0,
      timeoutMs: 5000,
    }));

    const status = await backend.checkConnection();
    expect(status.online).toBe(true);
    expect(status.uin).toBe('2550419068');

    const list = await backend.fetchCustomFaceDetails(200);
    expect(list).toHaveLength(1);
    expect(list[0]!.desc).toBe('测试');

    const added = await backend.addCustomFace('base64://AAAA', '新备注');
    expect(added.emojiId).toBe('2550419068_0_0_0_BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB_0_0');

    await backend.moveCustomFaceToFront('2550419068_0_0_0_BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB_0_0');
    await backend.deleteCustomFace('2550419068_0_0_0_BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB_0_0');

    expect(calls.every((c) => c.auth === 'Bearer secret-token')).toBe(true);
    expect(calls.map((c) => c.path)).toEqual([
      '/get_login_info',
      '/get_status',
      '/fetch_custom_face_detail',
      '/add_custom_face',
      '/modify_custom_face',
      '/move_custom_face_to_front',
      '/delete_custom_face',
    ]);
  });

  it('reports offline when SnowLuma endpoint is unreachable', async () => {
    const backend = new SnowLumaHttpBackend(() => ({
      mode: 'snowluma',
      snowlumaUrl: 'http://127.0.0.1:1',
      accessToken: '',
      defaultFetchCount: 500,
      defaultExportDir: '',
      requestDelayMs: 0,
      timeoutMs: 1000,
    }));
    const status = await backend.checkConnection();
    expect(status.online).toBe(false);
  });
});
