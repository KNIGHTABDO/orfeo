// Standalone validator & isolated sandboxed offline Chromium renderer for Knight Motion evaluation.
// Never executes generated/candidate JS in Node; normalizePlan only syntax-compiles via new Function.
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { cdpAlive, openTab, closeTab } from '../src/cdp.mjs';
import { normalizePlan, HEROES } from '../src/planner.mjs';
import { heroOf, lookOf } from '../src/concepts.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SCENE_URL = pathToFileURL(path.resolve(HERE, '../render/scene.html')).href;

function parseArgs(argv) {
  const args = { size: 540, allowStripExternal: false, dense: 0 };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--batch') args.batch = argv[++i];
    else if (a === '--out') args.out = argv[++i];
    else if (a === '--size') args.size = Math.max(256, Math.min(1080, Number(argv[++i]) || 540));
    else if (a === '--allow-strip-external') args.allowStripExternal = true;
    else if (a === '--dense') args.dense = Math.round(Math.max(192, Math.min(576, Number(argv[++i]) || 288)) / 96) * 96;
  }
  if (!args.batch || !args.out) {
    throw new Error('Usage: node eval_render.mjs --batch <tasks.json> --out <results.json> [--size 540] [--allow-strip-external]');
  }
  return args;
}

function findBrowser() {
  const candidates = [
    process.env.EVAL_CHROME,
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files\\BraveSoftware\\Brave-Browser\\Application\\brave.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  ].filter(Boolean);
  for (const c of candidates) {
    if (fs.existsSync(c)) return c;
  }
  throw new Error('No Chromium binary found');
}

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.listen(0, '127.0.0.1', () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
    srv.on('error', reject);
  });
}

async function launchBrowser(port, profileDir) {
  const exe = findBrowser();
  const proc = spawn(exe, [
    '--headless=new',
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${profileDir}`,
    '--no-first-run',
    '--no-default-browser-check',
    '--mute-audio',
    '--hide-scrollbars',
    '--allow-file-access-from-files',
    '--autoplay-policy=no-user-gesture-required',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-extensions',
    '--disable-sync',
    'about:blank',
  ], { stdio: 'ignore' });

  for (let i = 0; i < 60; i++) {
    if (await cdpAlive(port)) return proc;
    await new Promise((r) => setTimeout(r, 250));
  }
  try { proc.kill('SIGKILL'); } catch {}
  throw new Error('Isolated evaluation Chromium did not start');
}

function buildSceneLayers(plan, allowStripExternal) {
  const stripped = [];
  const layers = [];
  for (const l of plan.layers) {
    if (['video', 'plate', 'still', 'cutout'].includes(l.kind)) {
      if (allowStripExternal) {
        stripped.push(`${l.id}:${l.kind}`);
        continue;
      }
      throw new Error(`unsupported offline layer kind "${l.kind}" (${l.id})`);
    }
    const common = { id: l.id, blend: l.blend || 'normal', opacity: l.opacity ?? 1, kind: l.kind };
    if (l.mask) common.mask = l.mask;
    if (l.kind === 'code') {
      layers.push({ ...common, type: 'code', effect: 'custom', code: l.code, params: l.params || {} });
    } else if (l.kind === 'shader') {
      layers.push({ ...common, type: 'code', effect: l.effect, params: l.params || {} });
    }
  }
  return { layers, stripped };
}

function sampleSchedule(loop) {
  const pts = [0, 1 / 30];
  for (let t = 0.5; t < loop - 0.05; t += 0.5) pts.push(Number(t.toFixed(4)));
  pts.push(Number((loop - 1 / 30).toFixed(6)));
  pts.push(loop);
  return pts;
}

async function renderViewport(port, sceneBase, w, h, times, saveDir, prefix) {
  const tab = await openTab(port, 'about:blank');
  const s = tab.session;
  const runtimeErrors = [];
  const unsub = s.on((msg) => {
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = msg.params?.exceptionDetails;
      runtimeErrors.push(String(d?.exception?.description || d?.text || 'exception').slice(0, 300));
    } else if (msg.method === 'Runtime.consoleAPICalled' && msg.params?.type === 'error') {
      const txt = (msg.params.args || []).map((a) => a.value ?? a.description ?? '').join(' ');
      if (txt) runtimeErrors.push(`console.error: ${txt.slice(0, 300)}`);
    }
  });
  try {
    await s.send('Network.enable');
    await s.send('Network.emulateNetworkConditions', {
      offline: true, latency: 0, downloadThroughput: 0, uploadThroughput: 0,
    });
    await s.send('Runtime.enable');
    await s.send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: false });
    await s.send('Page.navigate', { url: SCENE_URL });
    for (let i = 0; ; i++) {
      if (await s.eval(`typeof window.__load === 'function'`, 5_000).catch(() => false)) break;
      if (i >= 40) throw new Error('scene.html did not load');
      await new Promise((r) => setTimeout(r, 150));
    }
    const info = await s.eval(`window.__load(${JSON.stringify({ ...sceneBase, width: w, height: h })})`, 30_000);
    if (info?.errors?.length) {
      return { ok: false, compileErrors: info.errors, runtimeErrors, msPerFrame: null, saved: [] };
    }
    const t0 = performance.now();
    const frames = await s.eval(`window.__frameBatch(${JSON.stringify(times)}, 0.90)`, 60_000);
    const msPerFrame = (performance.now() - t0) / Math.max(1, times.length);
    const saved = [];
    if (saveDir) {
      fs.mkdirSync(saveDir, { recursive: true });
      for (let i = 0; i < times.length; i++) {
        const fname = `${prefix}_${String(i).padStart(2, '0')}.jpg`;
        fs.writeFileSync(path.join(saveDir, fname), Buffer.from(frames[i], 'base64'));
        saved.push({ idx: i, t: times[i], file: fname });
      }
    }
    return { ok: runtimeErrors.length === 0, compileErrors: [], runtimeErrors, msPerFrame: Number(msPerFrame.toFixed(2)), saved };
  } finally {
    unsub();
    await closeTab(port, tab).catch(() => {});
  }
}

// Page-side probe: renders each time and returns small grayscale frames as one base64 byte string,
// so the loop checker can look at every 1/30 s step without saving hundreds of JPEGs.
const GRAY_PROBE = `window.__grayBatch = async (times, gw, gh) => {
  // Reads the output canvas directly and block-averages it (copying it into a second canvas
  // returned black frames after a few hundred copies in headless Chrome).
  const W = out.width, H = out.height, fx = Math.round(W / gw), fy = Math.round(H / gh), n = gw * gh;
  const bytes = new Uint8Array(times.length * n), acc = new Float32Array(n), area = fx * fy;
  for (let i = 0; i < times.length; i++) {
    await renderFrameToOut(times[i]);
    if (outCtx.isContextLost && outCtx.isContextLost()) throw new Error('canvas context lost at t=' + times[i]);
    const d = outCtx.getImageData(0, 0, W, H).data;
    acc.fill(0);
    for (let y = 0; y < gh * fy; y++) {
      const row = (y / fy | 0) * gw;
      for (let x = 0; x < gw * fx; x++) {
        const o = 4 * (y * W + x);
        acc[row + (x / fx | 0)] += 0.299 * d[o] + 0.587 * d[o + 1] + 0.114 * d[o + 2];
      }
    }
    for (let j = 0; j < n; j++) bytes[i * n + j] = acc[j] / area;
  }
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(s);
}; true`;

/** Dense pass: every 1/30 s over one loop, then t=loop, then t=0 again (state leak), plus a still
 *  frame of the bare cover in the same viewport. Writes raw uint8 frames for loopcheck.py. */
async function renderDense(port, sceneBase, w, h, gw, gh, saveDir, prefix) {
  const tab = await openTab(port, 'about:blank');
  const s = tab.session;
  const runtimeErrors = [];
  const unsub = s.on((msg) => {
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = msg.params?.exceptionDetails;
      runtimeErrors.push(String(d?.exception?.description || d?.text || 'exception').slice(0, 300));
    }
  });
  try {
    await s.send('Network.enable');
    await s.send('Network.emulateNetworkConditions', { offline: true, latency: 0, downloadThroughput: 0, uploadThroughput: 0 });
    await s.send('Runtime.enable');
    await s.send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: false });
    await s.send('Page.navigate', { url: SCENE_URL });
    for (let i = 0; ; i++) {
      if (await s.eval(`typeof window.__load === 'function'`, 5_000).catch(() => false)) break;
      if (i >= 40) throw new Error('scene.html did not load');
      await new Promise((r) => setTimeout(r, 150));
    }
    await s.eval(GRAY_PROBE, 5_000);
    const still = await s.eval(`window.__load(${JSON.stringify({ ...sceneBase, layers: [], keep: [], width: w, height: h })})`, 30_000);
    if (still?.errors?.length) throw new Error(`still load: ${still.errors.join('; ')}`);
    const stillB64 = await s.eval(`window.__grayBatch([0], ${gw}, ${gh})`, 30_000);
    const info = await s.eval(`window.__load(${JSON.stringify({ ...sceneBase, width: w, height: h })})`, 30_000);
    if (info?.errors?.length) return { ok: false, compileErrors: info.errors, runtimeErrors };
    const n = Math.round(sceneBase.loop * 30);
    const times = Array.from({ length: n }, (_, k) => k / 30).concat([sceneBase.loop, 0]);
    // Warm-up: the first pixel reads move the canvas from GPU to CPU drawing, which shifts
    // antialiasing slightly, so frame 0 must be drawn after that switch like every other frame.
    await s.eval(`window.__grayBatch([0, 0, 0], ${gw}, ${gh})`, 60_000);
    const t0 = performance.now();
    const parts = [];
    for (let i = 0; i < times.length; i += 40) {
      parts.push(Buffer.from(await s.eval(`window.__grayBatch(${JSON.stringify(times.slice(i, i + 40))}, ${gw}, ${gh})`, 120_000), 'base64'));
    }
    const msPerFrame = (performance.now() - t0) / times.length;
    fs.mkdirSync(saveDir, { recursive: true });
    fs.writeFileSync(path.join(saveDir, `${prefix}.u8`), Buffer.concat(parts));
    fs.writeFileSync(path.join(saveDir, `${prefix}_still.u8`), Buffer.from(stillB64, 'base64'));
    return { ok: runtimeErrors.length === 0, compileErrors: [], runtimeErrors, msPerFrame: Number(msPerFrame.toFixed(2)),
      file: `${prefix}.u8`, still: `${prefix}_still.u8`, gw, gh, frames: times.length, perLoop: n };
  } finally {
    unsub();
    await closeTab(port, tab).catch(() => {});
  }
}

async function main() {
  const args = parseArgs(process.argv);
  const tasks = JSON.parse(fs.readFileSync(args.batch, 'utf8'));
  const sqSize = args.size;
  const tallH = Math.round(sqSize * 4 / 3);

  const results = [];
  const runnable = [];

  for (const task of tasks) {
    const rec = {
      id: task.id,
      albumId: task.albumId ?? String(task.id),
      validPlan: false,
      planError: null,
      hero: null,
      look: [],
      layerCount: 0,
      hasCode: false,
      hasVideoOrPlate: false,
      strippedExternalLayers: [],
      keepCount: 0,
      codeChars: 0,
      loop: 8,
      renderOk: false,
      square: null,
      tall: null,
      renderError: null,
    };
    try {
      const rawPlan = task.plan;
      const rawLayers = Array.isArray(rawPlan?.layers) ? rawPlan.layers : [];
      rec.hasVideoOrPlate = rawLayers.some((l) => ['video', 'plate', 'still', 'cutout'].includes(l?.kind));
      const plan = normalizePlan(rawPlan, rec.albumId);
      rec.validPlan = true;
      rec.hero = heroOf(plan, HEROES);
      rec.look = lookOf(plan);
      rec.layerCount = plan.layers.length;
      rec.hasCode = plan.layers.some((l) => l.kind === 'code');
      rec.keepCount = (plan.keep || []).length;
      rec.codeChars = plan.layers.filter((l) => l.kind === 'code').reduce((a, l) => a + (l.code || '').length, 0);
      rec.loop = plan.seconds || 8;
      const { layers, stripped } = buildSceneLayers(plan, args.allowStripExternal);
      rec.strippedExternalLayers = stripped;
      if (!layers.length) throw new Error('no offline-renderable layers remain after stripping external layers');
      runnable.push({ task, rec, plan, layers });
    } catch (e) {
      rec.planError = String(e?.message || e).slice(0, 400);
    }
    results.push(rec);
  }

  if (runnable.length) {
    const port = await freePort();
    const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'orfeo-eval-chrome-'));
    let proc = null;
    try {
      proc = await launchBrowser(port, profileDir);
      for (const { task, rec, plan, layers } of runnable) {
        try {
          const times = sampleSchedule(rec.loop);
          const coverUrl = pathToFileURL(path.resolve(task.coverPath)).href;
          const sceneBase = {
            loop: rec.loop,
            fade: 0,
            keep: plan.keep || [],
            cover: coverUrl,
            layers,
          };
          const sqDir = task.outDir || null;
          rec.square = await renderViewport(port, sceneBase, sqSize, sqSize, times, sqDir, 'sq');
          rec.tall = await renderViewport(port, sceneBase, sqSize, tallH, [0, rec.loop * 0.3125, rec.loop * 0.6875], sqDir, 'tall');
          rec.renderOk = Boolean(rec.square.ok && rec.tall.ok);
          rec.times = times;
          if (args.dense && rec.renderOk && sqDir) {
            const d = args.dense, th = Math.round(d * 4 / 3);
            rec.denseSquare = await renderDense(port, sceneBase, d, d, 96, 96, sqDir, 'dense_sq');
            rec.denseTall = await renderDense(port, sceneBase, d, th, 96, 128, sqDir, 'dense_tall');
            rec.renderOk = Boolean(rec.denseSquare.ok && rec.denseTall.ok);
          }
        } catch (e) {
          rec.renderError = String(e?.message || e).slice(0, 400);
        }
      }
    } finally {
      if (proc && proc.pid) {
        try {
          if (process.platform === 'win32') {
            spawn('taskkill', ['/PID', String(proc.pid), '/T', '/F'], { stdio: 'ignore' });
          } else {
            proc.kill('SIGTERM');
          }
        } catch {}
        await new Promise((r) => setTimeout(r, 600));
        try { proc.kill('SIGKILL'); } catch {}
      }
      for (let attempt = 0; attempt < 3; attempt++) {
        try {
          fs.rmSync(profileDir, { recursive: true, force: true });
          break;
        } catch {
          await new Promise((r) => setTimeout(r, 300));
        }
      }
    }
  }

  fs.mkdirSync(path.dirname(path.resolve(args.out)), { recursive: true });
  fs.writeFileSync(args.out, JSON.stringify({ generatedAt: new Date().toISOString(), size: sqSize, results }, null, 2));
  const validCount = results.filter((r) => r.validPlan).length;
  const renderCount = results.filter((r) => r.renderOk).length;
  console.log(`EVAL_RENDER_DONE total=${results.length} validPlan=${validCount} renderOk=${renderCount}`);
}

main().catch((e) => {
  console.error('EVAL_RENDER_FATAL:', e);
  process.exit(1);
});
