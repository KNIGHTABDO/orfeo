import { readFileSync } from 'node:fs';
import { randomUUID } from 'node:crypto';
import { gentle } from './common.mjs';
import { work } from './worker.mjs';

gentle();
const token = readFileSync(0, 'utf8').trim();
const controller = new AbortController();
for (const sig of ['SIGINT', 'SIGTERM']) process.once(sig, () => controller.abort());
const ok = await work({
  token, base: process.argv[2], once: true,
  signal: controller.signal, worker: 'oracle-' + randomUUID(),
});
if (!ok) process.exitCode = 1;
