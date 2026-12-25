// Each stream has a private scene closure. Only compile checked-in code. Never
// evaluate task text in Node, even if a future plan includes a custom layer.
import { readFileSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { lighting } from './glow.mjs';
import { createCanvas, loadImage, setTextRenderer } from '@napi-rs/canvas';

setTextRenderer('system');
const html = readFileSync(new URL('../render/scene.html', import.meta.url), 'utf8');
function section(from, to) {
  const a = html.indexOf(from),
    b = html.indexOf(to, a);
  if (a < 0 || b < 0) throw new Error('scene.html changed, check native bindings: ' + from);
  return html.slice(a, b);
}
// Share math, random streams, effect commands and mask construction with the
// browser. Supply native surfaces, local buffers and our own compositor.
const runtime = new Function(
  'canvas',
  'loadImage',
  'out',
  'window',
  `
  "use strict";
  ${section('let S = null;', 'function canvas(')}
  ${section('function coverRect(', 'async function drawLayer(')}
  ${section('window.__load =', '  const errors = [];')}
  };
  return {load: window.__load, effects:EFFECTS, lights:LIGHTS, drawMask, cover,
    image: () => media.get('__cover'), scratch: () => scratch,
    begin(ctx,t) { S.zoom = zoomAt(t); underSrc = ctx.canvas; return S.zoom; }};
`,
);

export const effects = Object.keys(runtime(null, null, null, {}).effects);
export function route(task) {
  let fallback = false;
  for (const l of task.scene.layers) {
    if (l.type === 'code') {
      if (!effects.includes(l.effect)) throw new Error('Unknown effect ' + l.effect);
      if (l.effect === 'custom' && (typeof l.code !== 'string' || !l.code.trim()))
        throw new Error('Missing custom code');
      if (l.effect === 'custom') fallback = true;
    } else if (l.type === 'video' || l.type === 'image') fallback = true;
    else throw new Error('Unknown layer ' + l.type);
  }
  return fallback ? 'chrome' : 'native';
}

export async function prepare(dir, task, [width, height]) {
  if (route(task) !== 'native') throw new Error('Scene requires Chrome');
  const scene = { ...task.scene, width, height };
  const out = createCanvas(width, height);
  const api = runtime(createCanvas, async (name) => loadImage(await readFile(path.join(dir, name))), out, {});
  await api.load(scene);
  const { layers, keep = [], loop, fade } = scene;
  const back = fade > 0 && createCanvas(width, height);
  const scratch = api.scratch().getContext('2d');
  const first = layers[0];
  // The opaque first parallax layer covers every pixel even at minimum zoom.
  const replacesCover =
    first?.effect === 'coverParallax' &&
    !first.mask &&
    (first.opacity ?? 1) === 1 &&
    (!first.blend || first.blend === 'normal') &&
    Math.abs(first.params?.amount ?? 1) <= 1;
  const steady = !layers.some((l) => l.effect === 'beatPulse');
  const plate = !replacesCover && steady && createCanvas(width, height);
  const overlay = keep.length && steady && createCanvas(width, height);

  function cut(mask) {
    scratch.save();
    scratch.globalCompositeOperation = 'destination-in';
    scratch.drawImage(api.drawMask(mask, width, height), 0, 0);
    scratch.restore();
  }
  function restoreCover(ctx) {
    for (const k of keep) {
      scratch.save();
      scratch.globalCompositeOperation = 'copy';
      api.cover(scratch, api.image(), scene.zoom);
      scratch.restore();
      cut({ feather: 0.006, ...k });
      ctx.drawImage(scratch.canvas, 0, 0);
    }
  }
  if (steady) {
    api.begin(out.getContext('2d'), 0);
    if (plate) api.cover(plate.getContext('2d'), api.image());
    if (overlay) restoreCover(overlay.getContext('2d'));
  }

  const light = lighting(width, height);
  function draw(ctx, t) {
    const zoom = api.begin(ctx, t);
    if (plate) ctx.drawImage(plate, 0, 0);
    else if (!replacesCover) api.cover(ctx, api.image(), zoom);
    for (const layer of layers) {
      const { effect, mask, opacity = 1, blend } = layer;
      const mode =
        blend && blend !== 'normal' ? blend : mask && api.lights.has(effect) ? 'screen' : 'source-over';
      ctx.save();
      ctx.globalCompositeOperation = mode;
      ctx.globalAlpha = opacity;
      if (mask) {
        scratch.clearRect(0, 0, width, height);
        scratch.save();
        api.effects[effect](scratch, t, layer);
        scratch.restore();
        cut(mask);
        ctx.drawImage(scratch.canvas, 0, 0);
      } else light(ctx, t, layer, api.effects[effect]);
      ctx.restore();
    }
    if (overlay) ctx.drawImage(overlay, 0, 0);
    else if (keep.length) restoreCover(ctx);
  }

  const ctx = out.getContext('2d');
  return (t) => {
    draw(ctx, t);
    if (back && t < fade) {
      draw(back.getContext('2d'), t + loop);
      ctx.save();
      ctx.globalAlpha = 1 - t / fade;
      ctx.drawImage(back, 0, 0);
      ctx.restore();
    }
    return out;
  };
}
