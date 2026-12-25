import { mkdir } from 'node:fs/promises';
import { loadTask, gentle } from './common.mjs';
import { chrome } from './chrome.mjs';

gentle();
const [engine, ...ids] = process.argv.slice(2);
if (!['native', 'chrome'].includes(engine) || !ids.length || ids.some((id) => !/^\d+$/.test(id)))
  throw new Error('Use bench.mjs chrome|native 010 012 005');
const render = engine === 'chrome' ? chrome : (await import('./native.mjs')).native;
for (const id of ids) {
  const dir = '../bench/tasks/' + id,
    out = '.work/' + engine + '/' + id;
  const task = await loadTask(dir);
  await mkdir(out, { recursive: true });
  const start = performance.now();
  console.log('start', engine, id, task.album);
  const codec = await render(dir, task, out, { baseline: engine === 'chrome' });
  console.log(JSON.stringify({ engine, id, codec, seconds: (performance.now() - start) / 1000 }));
}
