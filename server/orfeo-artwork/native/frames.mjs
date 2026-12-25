import { parentPort, workerData } from 'node:worker_threads';
import { fileURLToPath } from 'node:url';
import { writeFile } from 'node:fs/promises';
import koffi from 'koffi';
import { prepare } from './scene.mjs';

const lib = koffi.load(
  fileURLToPath(
    new URL(process.platform === 'win32' ? '.work/pixels.dll' : '.work/pixels.so', import.meta.url),
  ),
);
const convert = lib.func('bool nv12(const uint8_t *,size_t,uint8_t *,size_t,size_t,size_t)');
const { dir, task, name, poster } = workerData;
const [w, h] = task.sizes[name];
const render = await prepare(dir, task, [w, h]);
parentPort.on('message', async ({ i, buffer }) => {
  const surface = render(i / task.fps);
  if (poster && i === 0) await writeFile(poster, surface.encodeSync('jpeg', 96));
  const rgba = surface.data();
  const dst = new Uint8Array(buffer);
  if (!convert(rgba, rgba.length, dst, dst.length, w, h)) throw new Error('Invalid frame buffer');
  parentPort.postMessage({ i, buffer }, [buffer]);
});
