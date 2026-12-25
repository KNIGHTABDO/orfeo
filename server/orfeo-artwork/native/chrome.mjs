import { chromium } from 'playwright-core';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { writeFile } from 'node:fs/promises';
import { encoder } from './common.mjs';
import { availableParallelism } from 'node:os';

export async function launch() {
  return chromium.launch({
    ...(process.env.CHROME ? { executablePath: process.env.CHROME } : { channel: 'chrome' }),
    headless: true,
    chromiumSandbox: true,
    args: [
      '--allow-file-access-from-files',
      '--mute-audio',
      '--hide-scrollbars',
      '--autoplay-policy=no-user-gesture-required',
      '--disable-background-timer-throttling',
      '--disable-renderer-backgrounding',
    ],
  });
}

export async function reference(browser, dir, task, [width, height]) {
  const page = await browser.newPage({ viewport: { width, height } });
  await page.context().setOffline(true);
  // A lost canvas ignores all drawing without an error, so the loss is remembered (same check as colab/worker.py).
  await page.addInitScript(() => {
    window.__canvasLost = false;
    const get = HTMLCanvasElement.prototype.getContext, seen = new WeakSet();
    HTMLCanvasElement.prototype.getContext = function (...a) {
      const ctx = get.apply(this, a);
      if (ctx && !seen.has(this)) {
        seen.add(this);
        this.addEventListener('contextlost', () => { window.__canvasLost = true; });
      }
      return ctx;
    };
  });
  await page.goto(new URL('../render/scene.html', import.meta.url).href);
  const url = (name) => pathToFileURL(path.resolve(dir, name)).href;
  const scene = {
    ...task.scene,
    width,
    height,
    cover: url(task.scene.cover),
    layers: task.scene.layers.map((l) => (l.type !== 'code' ? { ...l, src: url(l.src) } : l)),
  };
  const info = await page.evaluate((s) => window.__load(s), scene);
  if (info.errors.length) throw new Error(info.errors.join(', '));
  return { page, video: info.hasVideo };
}

async function checkCanvases(page, name) {
  if (await page.evaluate(() => window.__canvasLost || outCtx.isContextLost()))
    throw new Error(name + ': the browser dropped the canvases');
}

async function size(browser, dir, task, out, name, progress, baseline) {
  const { page, video } = await reference(browser, dir, task, task.sizes[name]);
  const enc = encoder(path.join(out, name + '.mp4'), task.fps, { baseline });
  try {
    const frames = Math.round(task.fps * task.scene.loop);
    for (let i = 0; i < frames;) {
      let batch;
      if (video) {
        await page.evaluate((t) => window.__frame(t), i / task.fps);
        batch = [await page.screenshot({ type: 'jpeg', quality: 92 })];
      } else {
        const times = Array.from({ length: Math.min(4, frames - i) }, (_, j) => (i + j) / task.fps);
        batch = (await page.evaluate((ts) => window.__frameBatch(ts, 0.92), times)).map((s) =>
          Buffer.from(s, 'base64'),
        );
      }
      await checkCanvases(page, name);
      for (const data of batch) {
        if (!i && name === 'square') await writeFile(path.join(out, 'poster.jpg'), data);
        await enc.write(data);
        progress();
        i++;
      }
    }
    await new Promise((r) => setTimeout(r, 300));   // the event arrives a moment after the loss
    await checkCanvases(page, name);
    await enc.end();
  } finally {
    enc.stop();
    await enc.done.catch(() => {});
    await page.close();
  }
}

export async function chrome(dir, task, out, { signal, onProgress = () => {}, baseline = false } = {}) {
  const browser = await launch();
  const abort = () => browser.close().catch(() => {});
  signal?.addEventListener('abort', abort);
  let done = 0;
  const total = 2 * Math.round(task.fps * task.scene.loop);
  const run = (name) => size(browser, dir, task, out, name, () => onProgress(++done / total), baseline);
  try {
    signal?.throwIfAborted();
    if (availableParallelism() < 6) {
      await run('square');
      await run('tall');
    } else await Promise.all(['square', 'tall'].map(run));
  } finally {
    signal?.removeEventListener('abort', abort);
    await browser.close();
  }
}
