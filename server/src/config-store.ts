import fs from 'node:fs/promises';
import path from 'node:path';
import type { AppConfig } from './types.js';

export function defaultConfig(dataDir: string): AppConfig {
  return {
    mode: 'snowluma',
    snowlumaUrl: 'http://127.0.0.1:3000',
    accessToken: '',
    defaultFetchCount: 500,
    defaultExportDir: path.resolve(dataDir, '..', 'exports'),
    requestDelayMs: 180,
    timeoutMs: 15000,
  };
}

export class ConfigStore {
  private readonly filePath: string;
  private current: AppConfig;

  constructor(private readonly dataDir: string, initial?: Partial<AppConfig>) {
    this.filePath = path.join(dataDir, 'config.json');
    this.current = { ...defaultConfig(dataDir), ...initial };
  }

  async init(): Promise<AppConfig> {
    await fs.mkdir(this.dataDir, { recursive: true });
    try {
      const raw = await fs.readFile(this.filePath, 'utf8');
      const parsed = JSON.parse(raw) as Partial<AppConfig>;
      this.current = this.normalize({ ...defaultConfig(this.dataDir), ...parsed });
    } catch {
      await this.save();
    }
    return this.get();
  }

  get(): AppConfig {
    return { ...this.current };
  }

  async update(patch: Partial<AppConfig>): Promise<AppConfig> {
    this.current = this.normalize({ ...this.current, ...patch });
    await this.save();
    return this.get();
  }

  private normalize(cfg: AppConfig): AppConfig {
    const mode = cfg.mode === 'mock' ? 'mock' : 'snowluma';
    const snowlumaUrl = String(cfg.snowlumaUrl || 'http://127.0.0.1:3000')
      .trim()
      .replace(/\/+$/, '');
    const defaultFetchCount = Math.max(1, Math.min(2000, Math.trunc(Number(cfg.defaultFetchCount) || 500)));
    const requestDelayMs = Math.max(0, Math.min(5000, Math.trunc(Number(cfg.requestDelayMs) || 0)));
    const timeoutMs = Math.max(1000, Math.min(120000, Math.trunc(Number(cfg.timeoutMs) || 15000)));
    const defaultExportDir = String(cfg.defaultExportDir || defaultConfig(this.dataDir).defaultExportDir).trim();
    return {
      mode,
      snowlumaUrl,
      accessToken: String(cfg.accessToken ?? ''),
      defaultFetchCount,
      defaultExportDir,
      requestDelayMs,
      timeoutMs,
    };
  }

  private async save(): Promise<void> {
    await fs.mkdir(this.dataDir, { recursive: true });
    await fs.writeFile(this.filePath, JSON.stringify(this.current, null, 2), 'utf8');
  }
}
