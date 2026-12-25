import { mkdir, readdir, writeFile } from 'node:fs/promises';
import { createCanvas, loadImage } from '@napi-rs/canvas';
import { gentle, loadTask } from './common.mjs';
import { reference, launch } from './chrome.mjs';
import { prepare, route } from './scene.mjs';

// Non-overlapping 8x8 BT.601 luma windows, population variance. Compare
// uncompressed frames so JPEG and H.264 artifacts don't hide renderer errors.
export function similarity(a, b, w, h) {
  let score = 0,
    count = 0;
  for (let y = 0; y <= h - 8; y += 8)
    for (let x = 0; x <= w - 8; x += 8) {
      let aa = 0,
        bb = 0,
        ab = 0,
        sa = 0,
        sb = 0;
      for (let j = y; j < y + 8; j++)
        for (let i = 4 * (j * w + x), end = i + 32; i < end; i += 4) {
          const u = 0.299 * a[i] + 0.587 * a[i + 1] + 0.114 * a[i + 2];
          const v = 0.299 * b[i] + 0.587 * b[i + 1] + 0.114 * b[i + 2];
          sa += u;
          sb += v;
          aa += u * u;
          bb += v * v;
          ab += u * v;
        }
      const u = sa / 64,
        v = sb / 64;
      score +=
        ((2 * u * v + 6.5025) * (2 * (ab / 64 - u * v) + 58.5225)) /
        ((u * u + v * v + 6.5025) * ((aa + bb) / 64 - u * u - v * v + 58.5225));
      count++;
    }
  return score / count;
}

async function compare(browser, id, name, task, dir, times) {
  const size = task.sizes[name],
    [w, h] = size;
  const { page } = await reference(browser, dir, task, size);
  try {
    const render = route(task) === 'native' && (await prepare(dir, task, size));
    const a = createCanvas(w, h),
      sheet = createCanvas(w * 2, h * times.length);
    const rows = [];
    for (const [i, t] of times.entries()) {
      const png = await page.evaluate(async (t) => {
        await window.__frame(t);
        return document.getElementById('out').toDataURL().split(',')[1];
      }, t);
      a.getContext('2d').drawImage(await loadImage(Buffer.from(png, 'base64')), 0, 0);
      const b = render && render(t);
      const ssim = b ? similarity(a.data(), b.data(), w, h) : null;
      rows.push({ id, name, t, ssim, effects: task.scene.layers.map((l) => l.effect) });
      sheet.getContext('2d').drawImage(a, 0, i * h);
      if (b) sheet.getContext('2d').drawImage(b, w, i * h);
    }
    await writeFile('.work/proof/' + id + '-' + name + '.jpg', (render ? sheet : a).encodeSync('jpeg', 95));
    return rows;
  } finally {
    await page.close();
  }
}

async function main(ids) {
  gentle();
  await mkdir('.work/proof', { recursive: true });
  const isolated = ids[0] === '--effects';
  if (isolated) ids = ids.slice(1);
  const all = !ids.length;
  if (all) ids = (await readdir('../bench/tasks')).filter((id) => /^\d+$/.test(id)).sort();
  const browser = await launch(),
    results = [];
  const seen = new Set();
  try {
    for (const id of ids) {
      if (!/^\d+$/.test(id)) throw new Error('Invalid task directory');
      const dir = '../bench/tasks/' + id;
      const task = await loadTask(dir);
      const frames = Math.round(task.scene.loop * task.fps);
      if (isolated) {
        for (const layer of task.scene.layers) {
          const key = layer.effect;
          if (key === 'custom' || seen.has(key)) continue;
          seen.add(key);
          const sample = { ...task, scene: { ...task.scene, keep: [], layers: [layer] } };
          // Include an active bolt or the strong initial beat, not an idle frame.
          const frame =
            key === 'lightning'
              ? Math.ceil((0.3 * frames) / (layer.params?.strikes || 3))
              : key === 'glitch'
                ? 0
                : Math.floor(frames * 0.43);
          const [row] = await compare(browser, id + '-' + key, 'square', sample, dir, [frame / task.fps]);
          results.push(row);
          console.log(row.id, row.ssim.toFixed(6));
        }
        continue;
      }
      const times = (all ? [Math.floor(frames * 0.43)] : [0, Math.floor(frames * 0.43), frames - 1]).map(
        (i) => i / task.fps,
      );
      for (const name of ['square', 'tall']) {
        const rows = await compare(browser, id, name, task, dir, times);
        results.push(...rows);
        console.log(id, name, ...rows.map((r) => r.ssim?.toFixed(5) ?? 'Chrome'));
      }
    }
  } finally {
    await browser.close();
    const report = isolated ? (all ? 'effects' : 'isolated') : all ? 'queue' : 'selected';
    await writeFile('.work/' + report + '.json', JSON.stringify(results, null, 2));
  }
}
if (import.meta.main) await main(process.argv.slice(2));
