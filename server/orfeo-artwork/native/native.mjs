import { Worker } from 'node:worker_threads';
import { availableParallelism } from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { encoder, qsvArgs } from './common.mjs';
import { route } from './scene.mjs';
import { chrome } from './chrome.mjs';

function supportsQsv() {
  const probe = spawnSync(
    'ffmpeg',
    [
      '-loglevel',
      'error',
      '-f',
      'lavfi',
      '-i',
      'color=size=1080x1440:rate=30',
      '-filter_threads',
      '1',
      '-vf',
      'format=nv12',
      ...qsvArgs,
      '-profile:v',
      'high',
      '-frames:v',
      '3',
      '-f',
      'null',
      '-',
    ],
    { windowsHide: true, timeout: 15000 },
  );
  return probe.status === 0;
}

async function stream(dir, task, out, name, count, codec, signal, progress) {
  const [w, h] = task.sizes[name];
  const poster = name === 'square' ? path.join(out, 'poster.jpg') : null;
  const total = Math.round(task.scene.loop * task.fps);
  const pool = [];
  const enc = encoder(path.join(out, name + '.mp4'), task.fps, { codec, w, h });
  // Only recycle buffers once the pipe has consumed them. At most one ready
  // frame per lane, ordered by frame number even if workers finish out of order.
  let fail;
  const stopped = new Promise((_, reject) => {
    fail = reject;
  });
  const abort = () => fail(signal.reason);
  signal.addEventListener('abort', abort);
  enc.done.catch(fail);
  function submit(worker, i, buffer) {
    const result = new Promise((resolve) => worker.once('message', resolve));
    worker.postMessage({ i, buffer }, [buffer]);
    return result;
  }
  try {
    for (let i = 0; i < Math.min(total, count); i++) {
      const worker = new Worker(new URL('./frames.mjs', import.meta.url), {
        workerData: { dir, task, name, poster },
      });
      worker.on('error', fail);
      worker.on('exit', (code) => fail(new Error('frame worker stopped: ' + code)));
      pool.push({ worker, result: submit(worker, i, new ArrayBuffer((w * h * 3) / 2)) });
    }
    for (let i = 0; i < total; i++) {
      const lane = pool[i % pool.length];
      const frame = await Promise.race([lane.result, stopped]);
      if (frame.i !== i) throw new Error('Frame sequence mismatch');
      await Promise.race([enc.write(new Uint8Array(frame.buffer)), stopped]);
      progress();
      if (i + count < total) lane.result = submit(lane.worker, i + count, frame.buffer);
    }
    await Promise.race([enc.end(), stopped]);
  } finally {
    signal.removeEventListener('abort', abort);
    enc.stop();
    await enc.done.catch(() => {});
    await Promise.all(pool.map((lane) => lane.worker.terminate()));
  }
}

export async function native(
  dir,
  task,
  out,
  { codec = process.env.ORFEO_CODEC || 'auto', signal, onProgress = () => {} } = {},
) {
  signal?.throwIfAborted();
  if (route(task) === 'chrome') {
    console.error('Using Chrome for custom/media layers');
    await chrome(dir, task, out, { signal, onProgress });
    return 'chrome';
  }
  if (codec === 'auto') codec = process.platform === 'win32' && supportsQsv() ? 'qsv' : 'cpu';
  if (!['cpu', 'qsv'].includes(codec)) throw new Error('Use auto, cpu or qsv');
  const cores = availableParallelism();
  const lanes = cores >= 10 ? 2 : 1;
  const controller = new AbortController();
  const stop = signal ? AbortSignal.any([signal, controller.signal]) : controller.signal;
  const total = 2 * Math.round(task.scene.loop * task.fps);
  let done = 0;
  const run = (name) => stream(dir, task, out, name, lanes, codec, stop, () => onProgress(++done / total));
  if (cores < 6) {
    await run('square');
    stop.throwIfAborted();
    await run('tall');
  } else {
    const streams = ['square', 'tall'].map(run);
    try {
      await Promise.all(streams);
    } catch (error) {
      controller.abort(error);
      await Promise.allSettled(streams);
      throw error;
    }
  }
  return codec;
}
