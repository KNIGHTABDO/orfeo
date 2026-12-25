import { mkdir, mkdtemp, readFile, readdir, rename, rm } from 'node:fs/promises';
import path from 'node:path';
import { gentle, loadTask, outputs } from './common.mjs';
import { native } from './native.mjs';
import { work } from './worker.mjs';

gentle();
const [command, input, dest, ...extra] = process.argv.slice(2);
const controller = new AbortController();
for (const sig of ['SIGINT', 'SIGTERM']) process.once(sig, () => controller.abort());
const { signal } = controller;
async function renderFolder(dir, out) {
  const task = await loadTask(dir);
  await mkdir(out, { recursive: true });
  const tmp = await mkdtemp(path.join(out, '.partial-'));
  const start = performance.now();
  try {
    const codec = await native(dir, task, tmp, { signal });
    for (const file of outputs) await rename(path.join(tmp, file), path.join(out, file));
    console.log(out, codec, ((performance.now() - start) / 1000).toFixed(2) + 's');
  } finally {
    await rm(tmp, { recursive: true, force: true, maxRetries: 3 });
  }
}
if (command === 'render' && input) {
  await renderFolder(input, path.resolve(dest || path.join('out', path.basename(path.resolve(input)))));
} else if (command === 'batch' && input) {
  const folders = (await readdir(input, { withFileTypes: true }))
    .filter((e) => e.isDirectory() && /^\d+$/.test(e.name))
    .map((e) => e.name)
    .sort();
  if (!folders.length) throw new Error('No numbered tasks in ' + input);
  for (const id of folders) {
    signal.throwIfAborted();
    try {
      await renderFolder(path.join(input, id), path.resolve(dest || 'out', id));
    } catch (error) {
      console.error('Failed task', id, error.message);
      process.exitCode = 1;
    }
  }
} else if (command === 'worker' && input) {
  const once = dest === '--once' || extra.includes('--once');
  const file = dest && dest !== '--once' ? dest : process.env.ORFEO_RENDER_TOKEN_FILE;
  const token = file ? await readFile(file, 'utf8') : process.env.ORFEO_RENDER_TOKEN;
  delete process.env.ORFEO_RENDER_TOKEN;
  delete process.env.ORFEO_RENDER_TOKEN_FILE;
  if (!(await work({ base: input, token, once, signal }))) process.exitCode = 1;
} else {
  throw new Error(
    'Use render TASK_DIR [OUT_DIR], batch TASK_ROOT [OUT_DIR] or worker FACTORY_V1_URL [TOKEN_FILE] [--once]',
  );
}
