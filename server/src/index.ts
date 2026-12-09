import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createMemeManagerApp } from './app.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, '..', '..');
const dataDir = process.env.MEMEMANAGER_DATA_DIR
  ? path.resolve(process.env.MEMEMANAGER_DATA_DIR)
  : path.join(rootDir, 'data');

const clientDistDir = path.join(rootDir, 'client', 'dist');
const staticDir = fs.existsSync(clientDistDir) ? clientDistDir : undefined;

const port = Number(process.env.PORT || 3456);
const host = process.env.HOST || '127.0.0.1';
const defaultMode = process.env.MEMEMANAGER_MODE === 'mock' ? 'mock' : undefined;

const { server, ctx } = await createMemeManagerApp({
  dataDir,
  staticDir,
  ...(defaultMode ? { initialConfig: { mode: defaultMode } } : {}),
});

server.listen(port, host, () => {
  const cfg = ctx.configStore.get();
  console.log(`MemeManager server running at http://${host}:${port}`);
  console.log(`Mode: ${cfg.mode} | SnowLuma: ${cfg.snowlumaUrl}`);
  if (!staticDir) {
    console.log('Note: client/dist not built yet; run `npm run build` or `npm run dev:client`.');
  }
});
