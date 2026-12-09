import { deflateSync } from 'node:zlib';
import { computeMd5Hex, md5FromEmojiId } from './image-utils.js';
import { downloadRemoteImage } from './media-cache.js';
import { applyMoveToFront } from './reorder-planner.js';
import type { AppConfig, ConnectionStatus } from './types.js';

export interface RawCustomFace {
  emojiId: string;
  md5: string;
  desc: string;
  url: string;
}

export interface CustomFaceBackend {
  checkConnection(): Promise<ConnectionStatus>;
  fetchCustomFaceDetails(count: number): Promise<RawCustomFace[]>;
  addCustomFace(fileSource: string, desc?: string): Promise<{ emojiId: string }>;
  deleteCustomFace(emojiId: string): Promise<void>;
  modifyCustomFace(emojiId: string, desc: string): Promise<void>;
  moveCustomFaceToFront(emojiId: string): Promise<void>;
  fetchImageBytes(face: Pick<RawCustomFace, 'emojiId' | 'url'>): Promise<Buffer>;
}

interface OneBotEnvelope<T = unknown> {
  status?: string;
  retcode?: number;
  data?: T;
  message?: string;
  wording?: string;
}

export class SnowLumaHttpBackend implements CustomFaceBackend {
  constructor(private readonly getConfig: () => AppConfig) {}

  private async callAction<T>(action: string, params: Record<string, unknown> = {}): Promise<T> {
    const cfg = this.getConfig();
    const base = cfg.snowlumaUrl.replace(/\/+$/, '');
    if (!base) {
      throw new Error('SnowLuma 地址未配置');
    }

    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
    };
    if (cfg.accessToken.trim()) {
      headers.Authorization = `Bearer ${cfg.accessToken.trim()}`;
    }

    const resp = await fetch(`${base}/${action}`, {
      method: 'POST',
      headers,
      body: JSON.stringify(params),
      signal: AbortSignal.timeout(cfg.timeoutMs),
    });

    const text = await resp.text();
    let payload: OneBotEnvelope<T>;
    try {
      payload = JSON.parse(text) as OneBotEnvelope<T>;
    } catch {
      throw new Error(`SnowLuma 响应不是有效 JSON (HTTP ${resp.status}): ${text.slice(0, 160)}`);
    }

    if (!resp.ok) {
      throw new Error(
        payload.wording || payload.message || `SnowLuma HTTP ${resp.status}: ${text.slice(0, 160)}`,
      );
    }

    if (payload.status && payload.status !== 'ok') {
      throw new Error(
        payload.wording || payload.message || `SnowLuma 调用失败 (retcode=${payload.retcode ?? -1})`,
      );
    }

    return (payload.data !== undefined ? payload.data : payload) as T;
  }

  async checkConnection(): Promise<ConnectionStatus> {
    try {
      const loginInfo = await this.callAction<{ user_id?: number | string; nickname?: string }>(
        'get_login_info',
      );
      const uin = String(loginInfo?.user_id || '');
      const nickname = String(loginInfo?.nickname || '');
      let online = Boolean(uin);
      try {
        const statusInfo = await this.callAction<{ online?: boolean; good?: boolean }>('get_status');
        if (typeof statusInfo?.online === 'boolean') {
          online = statusInfo.online;
        }
      } catch {
        // Older or restricted adapters may omit get_status; fall back to login info presence.
      }
      return {
        mode: 'snowluma',
        online,
        uin,
        nickname,
        message: online ? '已连接 SnowLuma' : 'SnowLuma 已连接，但 QQ 账号未在线',
      };
    } catch (error) {
      return {
        mode: 'snowluma',
        online: false,
        uin: '',
        nickname: '',
        message: error instanceof Error ? error.message : String(error),
      };
    }
  }

  async fetchCustomFaceDetails(count: number): Promise<RawCustomFace[]> {
    const data = await this.callAction<
      Array<{ emoji_id?: string; emojiId?: string; resId?: string; url?: string; md5?: string; desc?: string }>
    >('fetch_custom_face_detail', { count });

    if (!Array.isArray(data)) {
      return [];
    }

    return data
      .map((entry) => {
        const emojiId = String(entry.emoji_id || entry.emojiId || entry.resId || '').trim();
        const md5 = String(entry.md5 || md5FromEmojiId(emojiId) || '').toUpperCase();
        return {
          emojiId,
          md5,
          desc: String(entry.desc ?? ''),
          url: String(entry.url ?? ''),
        };
      })
      .filter((entry) => Boolean(entry.emojiId));
  }

  async addCustomFace(fileSource: string, desc?: string): Promise<{ emojiId: string }> {
    const result = await this.callAction<{ emoji_id?: string; emojiId?: string; resId?: string }>(
      'add_custom_face',
      { file: fileSource },
    );
    const emojiId = String(result?.emoji_id || result?.emojiId || result?.resId || '').trim();
    if (!emojiId) {
      throw new Error('SnowLuma add_custom_face 未返回 emoji_id');
    }
    if (desc !== undefined && desc.trim() !== '') {
      await this.modifyCustomFace(emojiId, desc.trim());
    }
    return { emojiId };
  }

  async deleteCustomFace(emojiId: string): Promise<void> {
    await this.callAction('delete_custom_face', { emoji_id: emojiId });
  }

  async modifyCustomFace(emojiId: string, desc: string): Promise<void> {
    await this.callAction('modify_custom_face', { emoji_id: emojiId, desc });
  }

  async moveCustomFaceToFront(emojiId: string): Promise<void> {
    await this.callAction('move_custom_face_to_front', { emoji_id: emojiId });
  }

  async fetchImageBytes(face: Pick<RawCustomFace, 'emojiId' | 'url'>): Promise<Buffer> {
    if (!face.url) {
      throw new Error(`表情 ${face.emojiId} 缺少下载 URL`);
    }
    return downloadRemoteImage(face.url, this.getConfig().timeoutMs);
  }
}

// ─────────────────────── Built-in Mock Backend (for local demo & tests) ───────────────────────

function crc32(buf: Uint8Array): number {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) {
    c ^= buf[i]!;
    for (let k = 0; k < 8; k++) {
      c = (c >>> 1) ^ (c & 1 ? 0xedb88320 : 0);
    }
  }
  return (c ^ 0xffffffff) >>> 0;
}

function pngChunk(type: string, data: Uint8Array): Buffer {
  const lenBuf = Buffer.alloc(4);
  lenBuf.writeUInt32BE(data.length, 0);
  const typeBuf = Buffer.from(type, 'ascii');
  const crcInput = Buffer.concat([typeBuf, Buffer.from(data)]);
  const crcBuf = Buffer.alloc(4);
  crcBuf.writeUInt32BE(crc32(crcInput), 0);
  return Buffer.concat([lenBuf, typeBuf, Buffer.from(data), crcBuf]);
}

function renderStickerPng(
  bg: [number, number, number],
  fg: [number, number, number],
  pattern: number,
): Buffer {
  const size = 96;
  const raw = Buffer.alloc(size * (1 + size * 4));
  const cx = size / 2;
  const cy = size / 2;

  for (let y = 0; y < size; y++) {
    const rowStart = y * (1 + size * 4);
    raw[rowStart] = 0;
    for (let x = 0; x < size; x++) {
      const px = rowStart + 1 + x * 4;
      const dx = x - cx;
      const dy = y - cy;
      const dist = Math.hypot(dx, dy);
      let r = 0;
      let g = 0;
      let b = 0;
      let a = 0;

      if (dist <= 40) {
        r = bg[0];
        g = bg[1];
        b = bg[2];
        a = 255;

        // Subtle highlight ring
        if (dist > 36) {
          r = Math.max(0, r - 30);
          g = Math.max(0, g - 30);
          b = Math.max(0, b - 30);
        }

        // Eyes
        const leftEye = Math.hypot(x - 34, y - 40) < 5;
        const rightEye = Math.hypot(x - 62, y - 40) < 5;
        if (leftEye || rightEye) {
          r = fg[0];
          g = fg[1];
          b = fg[2];
        }

        // Mouth variations per sticker
        if (pattern % 3 === 0 && dy > 8 && dy < 22 && Math.abs(dx) < 16 && dist > 14) {
          r = fg[0];
          g = fg[1];
          b = fg[2];
        } else if (pattern % 3 === 1 && Math.hypot(x - cx, y - 60) < 8) {
          r = fg[0];
          g = fg[1];
          b = fg[2];
        } else if (pattern % 3 === 2 && Math.abs(y - 60) <= 2 && Math.abs(dx) < 15) {
          r = fg[0];
          g = fg[1];
          b = fg[2];
        }

        // Cheeks
        if (Math.hypot(x - 24, y - 52) < 5 || Math.hypot(x - 72, y - 52) < 5) {
          r = 251;
          g = 113;
          b = 133;
        }
      }

      raw[px] = r;
      raw[px + 1] = g;
      raw[px + 2] = b;
      raw[px + 3] = a;
    }
  }

  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(size, 0);
  ihdr.writeUInt32BE(size, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // RGBA
  ihdr[10] = 0;
  ihdr[11] = 0;
  ihdr[12] = 0;

  const compressed = deflateSync(raw);
  const sig = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  return Buffer.concat([sig, pngChunk('IHDR', ihdr), pngChunk('IDAT', compressed), pngChunk('IEND', Buffer.alloc(0))]);
}

function decodeBase64Source(fileSource: string): Buffer {
  if (fileSource.startsWith('base64://')) {
    return Buffer.from(fileSource.slice(9), 'base64');
  }
  const match = fileSource.match(/^data:[^;,]*;base64,(.*)$/is);
  if (match) {
    return Buffer.from(match[1]!, 'base64');
  }
  throw new Error('Mock 模式仅支持 base64:// 或 data:;base64, 来源');
}

interface MockFaceRecord extends RawCustomFace {
  bytes: Buffer;
}

export class MockFaceBackend implements CustomFaceBackend {
  readonly uin = '10001';
  private faces: MockFaceRecord[] = [];

  constructor(seedDefaultSamples = true) {
    if (seedDefaultSamples) {
      const samples: Array<{ desc: string; bg: [number, number, number]; fg: [number, number, number] }> = [
        { desc: '开心摸鱼', bg: [253, 224, 71], fg: [30, 41, 59] },
        { desc: '震撼我妈', bg: [125, 211, 252], fg: [15, 23, 42] },
        { desc: '冷静吃瓜', bg: [134, 239, 172], fg: [20, 83, 45] },
        { desc: '打工人叹气', bg: [253, 186, 116], fg: [67, 20, 7] },
        { desc: '猫猫暗中观察', bg: [196, 181, 253], fg: [46, 16, 101] },
        { desc: '确实如此', bg: [249, 168, 212], fg: [80, 7, 36] },
        { desc: '收到老板', bg: [147, 197, 253], fg: [23, 37, 84] },
        { desc: '无语凝噎', bg: [203, 213, 225], fg: [15, 23, 42] },
      ];
      samples.forEach((sample, idx) => {
        const bytes = renderStickerPng(sample.bg, sample.fg, idx);
        const md5 = computeMd5Hex(bytes);
        const emojiId = `${this.uin}_0_0_0_${md5}_0_0`;
        this.faces.push({
          emojiId,
          md5,
          desc: sample.desc,
          url: `https://p.qpic.cn/qq_expression/${this.uin}/${emojiId}/0`,
          bytes,
        });
      });
    }
  }

  async checkConnection(): Promise<ConnectionStatus> {
    return {
      mode: 'mock',
      online: true,
      uin: this.uin,
      nickname: '本地演示账号 (Mock)',
      message: 'Mock 演示模式已就绪，可完整测试导出/排序/删除/导入流程',
    };
  }

  async fetchCustomFaceDetails(count: number): Promise<RawCustomFace[]> {
    return this.faces.slice(0, count).map(({ emojiId, md5, desc, url }) => ({
      emojiId,
      md5,
      desc,
      url,
    }));
  }

  async addCustomFace(fileSource: string, desc?: string): Promise<{ emojiId: string }> {
    const bytes = decodeBase64Source(fileSource);
    const md5 = computeMd5Hex(bytes);
    const emojiId = `${this.uin}_0_0_0_${md5}_0_0`;
    // Simulate QQ behavior: deduplicate existing MD5 or place newly added at front
    this.faces = this.faces.filter((f) => f.emojiId !== emojiId);
    this.faces.unshift({
      emojiId,
      md5,
      desc: (desc ?? '').trim(),
      url: `https://p.qpic.cn/qq_expression/${this.uin}/${emojiId}/0`,
      bytes,
    });
    return { emojiId };
  }

  async deleteCustomFace(emojiId: string): Promise<void> {
    const before = this.faces.length;
    this.faces = this.faces.filter((f) => f.emojiId !== emojiId);
    if (this.faces.length === before) {
      throw new Error(`Mock 收藏夹不存在 emoji_id: ${emojiId}`);
    }
  }

  async modifyCustomFace(emojiId: string, desc: string): Promise<void> {
    const hit = this.faces.find((f) => f.emojiId === emojiId);
    if (!hit) {
      throw new Error(`Mock 收藏夹不存在 emoji_id: ${emojiId}`);
    }
    hit.desc = desc;
  }

  async moveCustomFaceToFront(emojiId: string): Promise<void> {
    const reordered = applyMoveToFront(
      this.faces.map((f) => f.emojiId),
      emojiId,
    );
    const byId = new Map(this.faces.map((f) => [f.emojiId, f]));
    this.faces = reordered.map((id) => byId.get(id)!);
  }

  async fetchImageBytes(face: Pick<RawCustomFace, 'emojiId' | 'url'>): Promise<Buffer> {
    const hit = this.faces.find((f) => f.emojiId === face.emojiId);
    if (!hit) {
      throw new Error(`Mock 图片不存在: ${face.emojiId}`);
    }
    return hit.bytes;
  }
}
