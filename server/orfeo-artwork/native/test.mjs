import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { mkdtemp, rm, writeFile, readFile } from 'node:fs/promises';
import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { createCanvas, loadImage } from '@napi-rs/canvas';
import { prepare, route } from './scene.mjs';
import { gentle, validate, outputs } from './common.mjs';
import { similarity } from './compare.mjs';
import { native } from './native.mjs';
import { work } from './worker.mjs';

gentle();
const task = {
  id: 12,
  fps: 10,
  sizes: { square: [160, 160], tall: [160, 216] },
  files: ['cover.jpg'],
  scene: {
    cover: 'cover.jpg',
    loop: 0.63,
    fade: 0,
    keep: [{ x: 0, y: 0, w: 0.25, h: 0.25 }],
    layers: [
      { type: 'code', id: 'petals', effect: 'petals', params: { seed: 17, count: 100, size: 0.08 } },
      {
        type: 'code',
        id: 'light',
        effect: 'lightSweep',
        blend: 'screen',
        mask: { shape: 'ellipse', x: 0, y: 0, w: 1, h: 1 },
      },
    ],
  },
};
const cover = createCanvas(160, 160);
cover.getContext('2d').fillRect(0, 0, 160, 160);
const jpeg = cover.encodeSync('jpeg', 95);

async function fixture(t) {
  const dir = await mkdtemp(path.resolve('.work/test-'));
  t.after(() => rm(dir, { recursive: true, force: true, maxRetries: 3 }));
  await writeFile(path.join(dir, 'cover.jpg'), jpeg);
  return dir;
}

test('seeded animation is seekable, moves and wraps at its loop', async (t) => {
  const dir = await fixture(t);
  const frame = await prepare(dir, task, task.sizes.square);
  const start = frame(0).data();
  const mid = frame(0.2).data();
  assert.ok(similarity(start, mid, 160, 160) < 0.98);
  assert.ok(similarity(start, frame(task.scene.loop).data(), 160, 160) > 0.9999);
  assert.deepEqual(mid, frame(0.2).data());
  const other = structuredClone(task);
  other.scene.layers[0].params.seed++;
  assert.notDeepEqual(mid, (await prepare(dir, other, task.sizes.square))(0.2).data());
});

test('only the bolt casts a halo, the sky flashes once', async (t) => {
  const dir = await fixture(t);
  const scene = {
    cover: 'cover.jpg',
    loop: 10,
    fade: 0,
    layers: [
      { type: 'code', id: 'bolt', effect: 'lightning', params: { x: 0.1, color: '#ffffff', strikes: 3 } },
    ],
  };
  const frame = await prepare(dir, { ...task, scene }, task.sizes.square);
  const topRight = 4 * (12 * 160 + 150);
  assert.equal(frame(0).data()[topRight], 0);
  const flash = frame(1).data()[topRight];
  assert.ok(Math.abs(flash - 0.35 * 255) < 2, 'single flash, got ' + flash);
});

test('reject unsafe names, invalid frames and unimplemented or empty layers', () => {
  for (const name of ['../token', 'a\\b', 'C:secret', 'square.mp4', 'task.json'])
    assert.throws(() => validate({ ...task, files: [...task.files, name] }), /Unsafe/);
  assert.throws(() => validate({ ...task, fps: 0 }));
  assert.throws(() => validate({ ...task, sizes: { ...task.sizes, square: [3, 4] } }));
  for (const effect of ['missing', 'custom', 'constructor']) {
    assert.throws(() => route({ scene: { layers: [{ type: 'code', effect }] } }));
  }
});

async function server(t, callback) {
  const calls = [];
  const http = createServer(async (req, res) => {
    const url = new URL(req.url, 'http://localhost');
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const call = {
      url,
      path: url.pathname,
      method: req.method,
      auth: req.headers.authorization,
      body: Buffer.concat(chunks),
    };
    calls.push(call);
    const response = callback(call, res, calls) ?? {};
    res.end(Buffer.isBuffer(response) ? response : JSON.stringify(response));
  });
  http.listen(0, '127.0.0.1');
  await once(http, 'listening');
  t.after(() => http.close());
  const base = 'http://127.0.0.1:' + http.address().port + '/artwork/v1';
  return { calls, options: { base, token: 'fake', once: true, heartbeatMs: 50, worker: 'loop back' } };
}

function checkMp4(file, size) {
  const probe = execFileSync('ffprobe', ['-v', 'error', '-show_streams', '-of', 'json', file], {
    windowsHide: true,
  });
  const [s] = JSON.parse(probe).streams;
  assert.deepEqual(
    [s.codec_name, s.profile, s.pix_fmt, s.width, s.height, s.nb_frames, s.r_frame_rate],
    ['h264', 'High', 'yuv420p', ...size, '6', '10/1'],
  );
}

test('real CPU encode and worker lease, raw files, progress, auth, completion', async (t) => {
  const dir = await fixture(t);
  const { calls, options } = await server(t, ({ path }) => {
    if (path.endsWith('/next')) return { task };
    if (path.endsWith('/cover.jpg')) return jpeg;
    return { ok: true };
  });
  assert.equal(
    await work({
      ...options,
      render: (dir, task, out, opts) => native(dir, task, out, { ...opts, codec: 'cpu' }),
    }),
    true,
  );
  assert.ok(calls.every((c) => c.auth === 'Bearer fake' && c.url.searchParams.get('worker') === 'loop back'));
  assert.equal(calls[0].path, '/artwork/v1/render/next');
  assert.ok(calls.filter((c) => c.path.endsWith('/heartbeat') && c.method === 'POST').length >= 2);
  for (const file of outputs) {
    const { body } = calls.find(
      (c) => c.method === 'PUT' && c.path === '/artwork/v1/render/tasks/12/out/' + file,
    );
    assert.ok(body.length > 1000);
    const dst = path.join(dir, file);
    await writeFile(dst, body);
    if (file.endsWith('.mp4')) {
      assert.ok(body.indexOf('moov') > 0 && body.indexOf('moov') < body.indexOf('mdat'));
      checkMp4(dst, task.sizes[file.split('.')[0]]);
    } else assert.equal((await loadImage(body)).width, 160);
  }
  assert.equal(calls.at(-1).path, '/artwork/v1/render/tasks/12/done');
  assert.deepEqual(JSON.parse(calls.at(-1).body), { ok: true });
});

test('lost lease aborts before uploading or completing', async (t) => {
  const { options, calls } = await server(t, ({ path }, res, calls) => {
    if (path.endsWith('/next')) return { task };
    if (path.endsWith('/cover.jpg')) return jpeg;
    if (calls.length > 2) res.statusCode = 409;
  });
  const render = async (dir, task, out, { signal }) => {
    await once(signal, 'abort');
    signal.throwIfAborted();
  };
  assert.equal(await work({ ...options, render }), false);
  assert.ok(!calls.some((c) => c.method === 'PUT' || c.path.endsWith('done')));
});

test('render error reports failure and no output', async (t) => {
  const { options, calls } = await server(t, ({ path }) =>
    path.endsWith('next') ? { task } : path.endsWith('jpg') ? jpeg : {},
  );
  await work({
    ...options,
    render: async () => {
      throw new Error('deliberate');
    },
  });
  assert.deepEqual(JSON.parse(calls.at(-1).body), { ok: false, error: 'deliberate' });
  assert.ok(!calls.some((c) => c.method === 'PUT'));
});

test(
  'custom JS paints a real Chrome poster and both videos',
  { skip: !process.env.TEST_CHROME },
  async (t) => {
    const dir = await fixture(t);
    const custom = structuredClone(task);
    custom.scene.layers = [
      { id: 'paint', effect: 'custom', type: 'code', code: "ctx.fillStyle='red';ctx.fillRect(0,0,W,H)" },
    ];
    assert.equal(route(custom), 'chrome');
    await assert.rejects(prepare(dir, custom, task.sizes.square), /Chrome/);
    assert.equal(await native(dir, custom, dir), 'chrome');
    for (const name of ['square', 'tall']) checkMp4(path.join(dir, name + '.mp4'), task.sizes[name]);
    cover.getContext('2d').drawImage(await loadImage(await readFile(path.join(dir, 'poster.jpg'))), 0, 0);
    assert.ok(cover.data()[(80 * 160 + 80) * 4] > 245);
  },
);
