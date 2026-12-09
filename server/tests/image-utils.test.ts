import { describe, expect, it } from 'vitest';
import {
  computeMd5Hex,
  detectImageFormat,
  md5FromEmojiId,
  sanitizeFileNameSegment,
  stripFileExtension,
} from '../src/image-utils.js';

describe('image-utils', () => {
  it('sniffs PNG, GIF, JPEG, WebP, BMP, and unknown formats', () => {
    expect(detectImageFormat(Uint8Array.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]))).toEqual({
      mimeType: 'image/png',
      ext: 'png',
    });
    expect(detectImageFormat(Buffer.from('GIF89a...'))).toEqual({
      mimeType: 'image/gif',
      ext: 'gif',
    });
    expect(detectImageFormat(Uint8Array.from([0xff, 0xd8, 0xff, 0xe0]))).toEqual({
      mimeType: 'image/jpeg',
      ext: 'jpg',
    });
    expect(detectImageFormat(Buffer.from('RIFF1234WEBP'))).toEqual({
      mimeType: 'image/webp',
      ext: 'webp',
    });
    expect(detectImageFormat(Buffer.from('BM1234'))).toEqual({
      mimeType: 'image/bmp',
      ext: 'bmp',
    });
    expect(detectImageFormat(Buffer.from('plain text'))).toEqual({
      mimeType: 'application/octet-stream',
      ext: 'bin',
    });
  });

  it('extracts uppercase 32-hex MD5 from SnowLuma emoji_id', () => {
    const id = '2550419068_0_0_0_2765030d118f8e04b1bfb8dc773c343b_0_0';
    expect(md5FromEmojiId(id)).toBe('2765030D118F8E04B1BFB8DC773C343B');
    expect(md5FromEmojiId('invalid')).toBeNull();
  });

  it('computes uppercase MD5 and sanitizes filenames safely', () => {
    expect(computeMd5Hex(Buffer.from('abc'))).toBe('900150983CD24FB0D6963F7D28E17F72');
    expect(sanitizeFileNameSegment('  a/b:c*d?e"f<g>h|  ')).toBe('a_b_c_d_e_f_g_h_');
    expect(stripFileExtension('funny_cat.gif')).toBe('funny_cat');
  });
});
