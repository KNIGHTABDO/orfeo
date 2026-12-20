import { TMP } from './setup.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const { Queue } = await import('../src/db.mjs');
const { config } = await import('../src/config.mjs');
const { Worker } = await import('../src/pipeline.mjs');
const { createRemote } = await import('../src/remote.mjs');
const { critique, judge } = await import('../src/critic.mjs');
const { scanLibraryApple } = await import('../src/watcher.mjs');

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SCENE_HTML = path.resolve(HERE, '../render/scene.html');

test('scene.html preserves strict CSP and exposes fast capture + caches', () => {
  const html = fs.readFileSync(SCENE_HTML, 'utf8');
  assert.ok(html.includes("connect-src 'none'"), 'CSP connect-src none must stay intact');
  assert.ok(html.includes("getContext('2d', { alpha: false })"));
  assert.ok(html.includes('maskCache'));
  assert.ok(html.includes('vignetteCache'));
  assert.ok(html.includes('causticsDist = new Float32Array'));
  assert.ok(html.includes('window.__frameJpeg'));
  assert.ok(html.includes('window.__frameBatch'));
  assert.ok(html.includes('hasVideo'));
  assert.ok(html.includes('fastCapture: true'));
});

test('Worker runs up to workerConcurrency jobs concurrently and supports wake/cancel', async () => {
  const q = new Queue(path.join(TMP, 'concurrent.db'));
  const w = new Worker(q, {});
  config.workerConcurrency = 3;
  config.pauseOnBattery = false;
  config.cpuPausePercent = 100;

  let inFlight = 0, peak = 0;
  const started = [];
  w.step = async (job, _state, signal) => {
    inFlight++;
    peak = Math.max(peak, inFlight);
    started.push(job.id);
    await new Promise((resolve, reject) => {
      const t = setTimeout(resolve, 120);
      signal.addEventListener('abort', () => { clearTimeout(t); reject(signal.reason); }, { once: true });
    });
    inFlight--;
    q.setState(job.id, 'published', { published_at: Date.now() });
    return 'published';
  };

  q.enqueue({ albumId: 'C1', album: 'One' });
  q.enqueue({ albumId: 'C2', album: 'Two' });
  q.enqueue({ albumId: 'C3', album: 'Three' });
  const loop = w.run();
  await new Promise((r) => setTimeout(r, 60));
  assert.equal(w.busy, true);
  assert.ok(w.activeJobs().length >= 2, `expected concurrent active jobs, got ${w.activeJobs().length}`);
  assert.ok(w.current !== null);
  w.wake();
  await new Promise((r) => setTimeout(r, 250));
  await w.stop();
  await loop;
  assert.equal(peak, 3, `expected peak concurrency 3, got ${peak}`);
  assert.equal(started.length, 3);
  assert.equal(w.busy, false);
});

test('remote /render/scene.html returns ETag and 304 on matching If-None-Match', async () => {
  const q = new Queue(path.join(TMP, 'remote-etag.db'));
  const remote = createRemote({ queue: q, onWake: () => {} });
  let firstStatus = 0, firstHeaders = {};
  const fakeRes1 = {
    writeHead(s, h) { firstStatus = s; firstHeaders = h; },
    end() {},
  };
  await remote.handle(
    { method: 'GET', headers: {} },
    fakeRes1,
    '/render/scene.html',
    new URL('http://x/render/scene.html'),
    () => {},
    (_file, _type, extra) => { firstStatus = 200; firstHeaders = extra; },
    false,
  );
  assert.equal(firstStatus, 200);
  assert.ok(firstHeaders.ETag, 'ETag header expected');

  let secondStatus = 0;
  const fakeRes2 = {
    writeHead(s) { secondStatus = s; },
    end() {},
  };
  await remote.handle(
    { method: 'GET', headers: { 'if-none-match': firstHeaders.ETag } },
    fakeRes2,
    '/render/scene.html',
    new URL('http://x/render/scene.html'),
    () => {},
    () => { secondStatus = 200; },
    false,
  );
  assert.equal(secondStatus, 304);
  remote.stop();
});

test('scanLibraryApple sweeps catalog concurrently and caches hits/misses', async () => {
  const q = new Queue(path.join(TMP, 'scan.db'));
  const rows = Array.from({ length: 12 }, (_, i) => ({
    id: `alb-${i}`, name: `Album ${i}`, album_artist: `Artist ${i}`, plays: 100 - i,
  }));
  let inFlight = 0, peak = 0;
  const res = await scanLibraryApple(q, {
    concurrency: 4,
    albumsFn: () => rows,
    localCheckFn: () => false,
    lookupFn: async (artist) => {
      inFlight++;
      peak = Math.max(peak, inFlight);
      await new Promise((r) => setTimeout(r, 20));
      inFlight--;
      return Number(artist.split(' ')[1]) % 3 === 0 ? 'hit' : 'miss';
    },
  });
  assert.equal(res.total, 12);
  assert.equal(res.apple, 4);
  assert.equal(res.needsAi, 8);
  assert.equal(res.checked, 12);
  assert.ok(peak >= 2, `expected parallel m8tec lookups, got peak ${peak}`);
  assert.equal(res.topMissing.length, 8);

  const resCached = await scanLibraryApple(q, {
    concurrency: 4,
    albumsFn: () => rows,
    localCheckFn: () => false,
    lookupFn: async () => { throw new Error('should use cache'); },
  });
  assert.equal(resCached.cached, 12);
  assert.equal(resCached.checked, 0);
});

test('critic short-circuits LLM call when numeric dead-render gate fails', async () => {
  const dir = path.join(TMP, 'dead-render');
  fs.mkdirSync(dir, { recursive: true });
  const cover = path.join(dir, 'cover.jpg');
  const sq = path.join(dir, 'square.mp4');
  // Create a 2s flat static video + cover using local ffmpeg.
  execFileSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=gray:s=128x128:d=2:r=30',
    '-frames:v', '1', cover]);
  execFileSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=gray:s=128x128:d=2:r=30',
    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', sq]);

  let llmCalled = false;
  const c = await critique(
    dir,
    cover,
    { id: 'D1', name: 'Static', artist: 'Test' },
    { idea: 'test', concept: 'static', layers: [] },
    { passScore: 7, log: [], turnFn: async () => { llmCalled = true; return '{"score":10}'; } },
  );
  assert.equal(llmCalled, false, 'LLM critic must be skipped on dead render');
  assert.equal(c.ok, false);
  assert.ok(c.score <= 3);
  assert.ok(c.flags.includes('dead'));
  assert.equal(judge({ score: 9 }, { hard: [], dead: true, passScore: 7 }).ok, false);
});
