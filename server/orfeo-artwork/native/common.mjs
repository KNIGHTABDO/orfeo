import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { readFile } from 'node:fs/promises';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

export const outputs = ['square.mp4', 'tall.mp4', 'poster.jpg'];

export function gentle() {
  os.setPriority(0, os.constants.priority.PRIORITY_BELOW_NORMAL);
  const tmp = fileURLToPath(new URL('.work/', import.meta.url));
  mkdirSync(tmp, { recursive: true });
  process.env.TMPDIR = process.env.TEMP = process.env.TMP = tmp;
}

export async function loadTask(dir) {
  const task = JSON.parse(await readFile(path.join(dir, 'task.json'), 'utf8'));
  return validate(task);
}

export function validate(task) {
  const { scene, fps, sizes, files } = task;
  if (
    !Number.isFinite(fps) ||
    fps <= 0 ||
    fps > 120 ||
    !Number.isFinite(scene?.loop) ||
    scene.loop <= 0 ||
    Math.round(scene.loop * fps) < 1 ||
    !Array.isArray(scene.layers)
  )
    throw new Error('Invalid timing or scene');
  for (const key of ['square', 'tall']) {
    const size = sizes?.[key];
    if (
      !Array.isArray(size) ||
      size.length !== 2 ||
      !size.every((d) => Number.isInteger(d) && d >= 2 && d <= 8192 && d % 2 === 0)
    )
      throw new Error('Invalid ' + key + ' dimensions');
  }
  const assets = [scene.cover, ...scene.layers.filter((l) => l.type !== 'code').map((l) => l.src)];
  if (files && (!Array.isArray(files) || assets.some((f) => !files.includes(f))))
    throw new Error('Missing asset');
  for (const file of [...assets, ...(files || [])]) {
    if (
      typeof file !== 'string' ||
      !/^[\w-][\w.-]*\.[a-z0-9]+$/i.test(file) ||
      [...outputs, 'task.json'].includes(file.toLowerCase())
    )
      throw new Error('Unsafe asset name');
  }
  return task;
}

export const qsvArgs = ['-c:v', 'h264_qsv', '-preset', 'fast', '-global_quality', '15', '-look_ahead', '0'];

export function encoder(file, fps, { codec, w, h, baseline = false } = {}) {
  const input = codec
    ? ['-f', 'rawvideo', '-pix_fmt', 'nv12', '-s', w + 'x' + h]
    : ['-f', 'image2pipe', '-c:v', 'mjpeg'];
  const output =
    codec === 'qsv'
      ? qsvArgs
      : [
          '-c:v',
          'libx264',
          '-preset',
          codec ? 'veryfast' : 'fast',
          '-crf',
          codec ? '17' : '20',
          '-threads',
          os.availableParallelism() <= 4 ? '1' : '2',
          '-pix_fmt',
          'yuv420p',
        ];
  const child = spawn(
    'ffmpeg',
    [
      '-hide_banner',
      '-loglevel',
      'error',
      '-y',
      '-filter_threads',
      '1',
      '-threads',
      '1',
      ...input,
      '-framerate',
      String(fps),
      '-i',
      '-',
      // Players take untagged 1080p for BT.709; the raw path converts with BT.601 (pixels.rs), so say so.
      ...(codec ? ['-colorspace', 'smpte170m', '-color_range', 'tv'] : []),
      ...(!codec && !baseline
        ? ['-vf', 'scale=in_range=full:out_range=limited,format=yuv420p', '-color_range', 'tv']
        : []),
      ...output,
      '-profile:v',
      'high',
      '-movflags',
      '+faststart',
      '-an',
      file,
    ],
    { stdio: ['pipe', 'ignore', 'inherit'], windowsHide: true },
  );
  const done = once(child, 'close').then(([code]) => {
    if (code !== 0) throw new Error('ffmpeg exit ' + code);
  });
  done.catch(() => {});
  child.stdin.on('error', () => {});
  return {
    done,
    write: (data) =>
      new Promise((resolve, reject) => child.stdin.write(data, (err) => (err ? reject(err) : resolve()))),
    async end() {
      child.stdin.end();
      await done;
    },
    stop() {
      child.kill();
    },
  };
}
