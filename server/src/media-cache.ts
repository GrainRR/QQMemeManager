import fs from 'node:fs/promises';
import path from 'node:path';
import { detectImageFormat, extFromMimeType } from './image-utils.js';

export interface CachedMediaEntry {
  bytes: Buffer;
  mimeType: string;
  ext: string;
}

const BROWSER_UA =
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36';

export class MediaCache {
  private readonly cacheDir: string;
  private readonly inFlight = new Map<string, Promise<CachedMediaEntry>>();

  constructor(dataDir: string) {
    this.cacheDir = path.join(dataDir, 'cache');
  }

  async init(): Promise<void> {
    await fs.mkdir(this.cacheDir, { recursive: true });
  }

  async getOrFetch(key: string, fetcher: () => Promise<Buffer>): Promise<CachedMediaEntry> {
    const safeKey = key.replace(/[^a-zA-Z0-9._-]/g, '_');
    const cachedPath = path.join(this.cacheDir, safeKey);

    try {
      const existing = await fs.readFile(cachedPath);
      if (existing.length > 0) {
        const format = detectImageFormat(existing);
        return { bytes: existing, mimeType: format.mimeType, ext: format.ext };
      }
    } catch {
      // Cache miss — fall through to fetch.
    }

    const pending = this.inFlight.get(safeKey);
    if (pending) {
      return pending;
    }

    const task = (async () => {
      const bytes = await fetcher();
      const format = detectImageFormat(bytes);
      await fs.mkdir(this.cacheDir, { recursive: true });
      await fs.writeFile(cachedPath, bytes);
      return { bytes, mimeType: format.mimeType, ext: format.ext };
    })();

    this.inFlight.set(safeKey, task);
    try {
      return await task;
    } finally {
      this.inFlight.delete(safeKey);
    }
  }

  async deleteKey(key: string): Promise<void> {
    const safeKey = key.replace(/[^a-zA-Z0-9._-]/g, '_');
    await fs.unlink(path.join(this.cacheDir, safeKey)).catch(() => undefined);
  }
}

export async function downloadRemoteImage(url: string, timeoutMs = 15000): Promise<Buffer> {
  const tryFetch = async (headers: Record<string, string>) => {
    const resp = await fetch(url, {
      headers,
      redirect: 'follow',
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!resp.ok) {
      throw new Error(`HTTP ${resp.status} while downloading ${url}`);
    }
    const buf = Buffer.from(await resp.arrayBuffer());
    if (buf.length === 0) {
      throw new Error(`Empty image body returned by ${url}`);
    }
    const format = detectImageFormat(buf);
    if (format.ext === 'bin') {
      const ctExt = extFromMimeType(resp.headers.get('content-type'));
      if (!ctExt) {
        throw new Error(`Downloaded payload is not a supported image (${url})`);
      }
    }
    return buf;
  };

  try {
    return await tryFetch({ 'User-Agent': BROWSER_UA, Accept: '*/*' });
  } catch {
    return tryFetch({ 'User-Agent': BROWSER_UA, Accept: '*/*', Referer: url });
  }
}
