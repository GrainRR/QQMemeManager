import { createHash } from 'node:crypto';
import path from 'node:path';

export interface SniffedImageFormat {
  mimeType: string;
  ext: string;
}

const MIME_TO_EXT: Record<string, string> = {
  'image/png': 'png',
  'image/gif': 'gif',
  'image/jpeg': 'jpg',
  'image/webp': 'webp',
  'image/bmp': 'bmp',
};

export function detectImageFormat(bytes: Uint8Array): SniffedImageFormat {
  if (
    bytes.length >= 8 &&
    bytes[0] === 0x89 &&
    bytes[1] === 0x50 &&
    bytes[2] === 0x4e &&
    bytes[3] === 0x47
  ) {
    return { mimeType: 'image/png', ext: 'png' };
  }

  if (
    bytes.length >= 6 &&
    bytes[0] === 0x47 &&
    bytes[1] === 0x49 &&
    bytes[2] === 0x46 &&
    bytes[3] === 0x38 &&
    (bytes[4] === 0x37 || bytes[4] === 0x39) &&
    bytes[5] === 0x61
  ) {
    return { mimeType: 'image/gif', ext: 'gif' };
  }

  if (bytes.length >= 3 && bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) {
    return { mimeType: 'image/jpeg', ext: 'jpg' };
  }

  if (
    bytes.length >= 12 &&
    bytes[0] === 0x52 &&
    bytes[1] === 0x49 &&
    bytes[2] === 0x46 &&
    bytes[3] === 0x46 &&
    bytes[8] === 0x57 &&
    bytes[9] === 0x45 &&
    bytes[10] === 0x42 &&
    bytes[11] === 0x50
  ) {
    return { mimeType: 'image/webp', ext: 'webp' };
  }

  if (bytes.length >= 2 && bytes[0] === 0x42 && bytes[1] === 0x4d) {
    return { mimeType: 'image/bmp', ext: 'bmp' };
  }

  return { mimeType: 'application/octet-stream', ext: 'bin' };
}

export function extFromMimeType(mimeType: string | null | undefined): string | null {
  if (!mimeType) return null;
  const normalized = mimeType.split(';')[0]?.trim().toLowerCase() ?? '';
  return MIME_TO_EXT[normalized] ?? null;
}

export function computeMd5Hex(bytes: Uint8Array): string {
  return createHash('md5').update(bytes).digest('hex').toUpperCase();
}

export function md5FromEmojiId(emojiId: string): string | null {
  const parts = emojiId.split('_');
  const candidate = parts[4];
  if (candidate && /^[0-9a-fA-F]{32}$/.test(candidate)) {
    return candidate.toUpperCase();
  }
  return null;
}

export function sanitizeFileNameSegment(raw: string, fallback = 'meme'): string {
  const cleaned = raw
    .replace(/[<>:"/\\|?*\x00-\x1f]/g, '_')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/[. ]+$/g, '');
  if (!cleaned) return fallback;
  return cleaned.slice(0, 64);
}

export function stripFileExtension(fileName: string): string {
  const base = path.basename(fileName);
  const ext = path.extname(base);
  return ext ? base.slice(0, base.length - ext.length) : base;
}

export function isSupportedImageBytes(bytes: Uint8Array): boolean {
  return detectImageFormat(bytes).ext !== 'bin';
}
