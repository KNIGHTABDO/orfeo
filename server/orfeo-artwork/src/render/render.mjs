// The renderer: our own headless Brave (not kapi's signed-in one), niced, started for a render and stopped
// after it. Renders square (1080x1080) and tall (1080x1440) CONCURRENTLY in two tabs using batched canvas
// JPEG export (with automatic fast CDP fallback for video layers).
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL, fileURLToPath } from 'node:url';
import { config } from '../config.mjs';
import { NICE } from '../gentle.mjs';
import { cdpAlive, openTab, closeTab } from '../cdp.mjs';
import { logger } from '../log.mjs';
import { encoder, write } from './encode.mjs';

const log = logger('render');
const SCENE = pathToFileURL(path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../render/scene.html')).href;
export const SIZES = { square: [1080, 1080], tall: [1080, 1440] };
const BATCH_FRAMES = 4;
// The scene page is made of local files: the browser that draws it gets no way out.
const NO_NETWORK = ['--proxy-server=127.0.0.1:9', '--proxy-bypass-list=<-loopback>',
  '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'];

function killGroup(p, sig) { try { process.kill(-p.pid, sig); } catch {} }

async function startBrave(signal) {
  const profile = path.join(config.dataDir, 'renderer-profile');
  fs.mkdirSync(profile, { recursive: true });
  const [cmd, ...pre] = NICE;
  const proc = spawn(cmd, [...pre, config.brave, '--headless=new', `--remote-debugging-port=${config.rendererPort}`,
    `--user-data-dir=${profile}`, '--no-first-run', '--mute-audio', '--hide-scrollbars', '--allow-file-access-from-files',
    '--autoplay-policy=no-user-gesture-required', '--disable-background-networking', '--disable-extensions',
    ...NO_NETWORK, 'about:blank'],
    { stdio: 'ignore', detached: true });
  for (let i = 0; i < 40; i++) {
    if (signal?.aborted) break;
    if (await cdpAlive(config.rendererPort)) return proc;
    await new Promise((r) => setTimeout(r, 500));
  }
  killGroup(proc, 'SIGKILL');
  throw new Error('renderer Brave did not start');
}

async function renderOneSize(name, [w, h], base, outDir, fps, frames, signal, onFrame) {
  const tab = await openTab(config.rendererPort, SCENE);
  const s = tab.session;
  const stop = () => s.close();
  signal?.addEventListener('abort', stop, { once: true });
  try {
    for (let i = 0; ; i++) {
      if (await s.eval(`typeof window.__load === 'function'`, 5_000).catch(() => false)) break;
      if (i >= 60) throw new Error('the scene page did not load');
      await new Promise((r) => setTimeout(r, 500));
    }
    await s.send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: false });
    const info = await s.eval(`__load(${JSON.stringify({ ...base, width: w, height: h })})`, 120_000);
    log.info(`${name}: ${frames} frames`, info);
    if (info?.errors?.length) throw new Error(`code layer does not compile: ${info.errors.join('; ')}`);

    let useCanvas = !!info?.fastCapture && !info?.hasVideo;
    const tmp = path.join(outDir, `.${name}.tmp.mp4`);
    const enc = encoder(tmp, fps);
    try {
      let f = 0;
      while (f < frames) {
        if (signal?.aborted) throw new Error('render aborted');
        if (useCanvas) {
          const n = Math.min(BATCH_FRAMES, frames - f);
          const times = Array.from({ length: n }, (_, i) => (f + i) / fps);
          let batch;
          try {
            batch = await s.eval(`__frameBatch(${JSON.stringify(times)}, 0.92)`, 60_000);
          } catch (e) {
            if (/SecurityError|tainted|__frameBatch/i.test(String(e?.message || e))) {
              useCanvas = false;
              continue;
            }
            throw e;
          }
          for (let i = 0; i < batch.length; i++) {
            const buf = Buffer.from(batch[i], 'base64');
            if (name === 'square' && f + i === 0) fs.writeFileSync(path.join(outDir, 'poster.jpg'), buf);
            await write(enc, buf);
            onFrame();
          }
          f += n;
        } else {
          await s.eval(`__frame(${f / fps})`, 30_000);
          const { data } = await s.send('Page.captureScreenshot', { format: 'jpeg', quality: 92, optimizeForSpeed: true,
            clip: { x: 0, y: 0, width: w, height: h, scale: 1 } }, 30_000);
          const buf = Buffer.from(data, 'base64');
          if (name === 'square' && f === 0) fs.writeFileSync(path.join(outDir, 'poster.jpg'), buf);
          await write(enc, buf);
          onFrame();
          f += 1;
        }
      }
      enc.stdin.end();
      await enc.done;
    } catch (e) {
      enc.kill('SIGKILL');
      throw e;
    }
    fs.renameSync(tmp, path.join(outDir, `${name}.mp4`));
  } finally {
    signal?.removeEventListener('abort', stop);
    await closeTab(config.rendererPort, tab).catch(() => {});
  }
}

/**
 * scene: {cover: path, loop, fade, layers:[{id, type: video|image|code, file?, effect?, params?, blend?, kind?}]}
 * Writes <outDir>/square.mp4, tall.mp4, poster.jpg. onProgress(0..1).
 */
export async function render(scene, outDir, { signal, onProgress = () => {} } = {}) {
  fs.mkdirSync(outDir, { recursive: true });
  const fps = config.renderFps, frames = Math.round(scene.loop * fps);
  const base = { loop: scene.loop, fade: scene.fade, keep: scene.keep || [], cover: pathToFileURL(scene.cover).href,
    layers: scene.layers.map((l) => ({ ...l, src: l.file ? pathToFileURL(l.file).href : undefined })) };
  const brave = await startBrave(signal);
  try {
    let done = 0;
    const total = frames * Object.keys(SIZES).length;
    const onFrame = () => onProgress(++done / total);
    await Promise.all(
      Object.entries(SIZES).map(([name, dims]) => renderOneSize(name, dims, base, outDir, fps, frames, signal, onFrame))
    );
  } finally {
    killGroup(brave, 'SIGTERM');
    setTimeout(() => killGroup(brave, 'SIGKILL'), 3000).unref();
  }
  return { square: path.join(outDir, 'square.mp4'), tall: path.join(outDir, 'tall.mp4'), poster: path.join(outDir, 'poster.jpg') };
}
