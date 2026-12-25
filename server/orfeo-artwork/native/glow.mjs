import { createCanvas } from '@napi-rs/canvas';

// A full-surface blur per spark or bar dominates CPU cost. Draw the same
// seeded geometry twice, once as a small light field and once sharp. Keep
// coordinates and all position-dependent RNG identical on both passes.
function noShadow(ctx, canvas, boltMask = false) {
  return new Proxy(ctx, {
    get(target, key) {
      if (key === 'canvas') return canvas;
      // The lightning effect flashes the whole frame before enabling
      // shadows. Only the branching strokes should cast a halo.
      if (boltMask && key === 'fillRect') return () => {};
      const value = target[key];
      return typeof value === 'function' ? value.bind(target) : value;
    },
    set(target, key, value) {
      if (key !== 'shadowBlur' && key !== 'shadowColor') target[key] = value;
      return true;
    },
  });
}

function radius({ effect, params: q = {} }, width, height) {
  const u = Math.max(width, height) / 1080;
  switch (effect) {
    case 'neonTrails':
      return 22 * u;
    case 'lasers':
      return 16 * u;
    case 'stars':
      return 6 * u;
    case 'lightning':
      return 30 * u;
    case 'floorTiles':
      return (30 * width) / 1080;
    case 'flock':
      return q.glow ? 18 * u : 0;
    case 'dancers':
      return q.glow ? 20 * u : 0;
    case 'equalizer':
      return (q.glow ?? true) ? (16 * width) / 1080 : 0;
    case 'waves':
      return q.fill === false ? 16 : 0;
    case 'typography':
      return q.style === 'scroll' && (q.glow ?? true) ? 18 * u : 0;
    default:
      return 0;
  }
}

export function lighting(width, height) {
  const w = Math.ceil(width / 3),
    h = Math.ceil(height / 3);
  let field, blur;
  return (ctx, t, layer, paint) => {
    const r = radius(layer, width, height);
    const soft =
      ['ink', 'smoke', 'fog'].includes(layer.effect) &&
      ['screen', 'multiply'].includes(ctx.globalCompositeOperation);
    if (!r && !soft) return paint(ctx, t, layer);
    field ??= createCanvas(w, h);
    const f = field.getContext('2d');
    f.clearRect(0, 0, w, h);
    f.save();
    f.scale(w / width, h / height);
    f.globalAlpha = ctx.globalAlpha;
    f.globalCompositeOperation = ctx.globalCompositeOperation;
    const bolt = layer.effect === 'lightning';
    paint(noShadow(f, ctx.canvas, bolt), t, layer);
    const mode = f.globalCompositeOperation;
    f.restore();
    if (bolt) {
      f.save();
      f.globalCompositeOperation = 'source-in';
      f.fillStyle = layer.params?.color || '#cfe6ff';
      f.fillRect(0, 0, w, h);
      f.restore();
    }
    ctx.save();
    ctx.globalCompositeOperation = mode;
    ctx.globalAlpha = 1;
    if (r) {
      blur ??= createCanvas(w, h);
      const b = blur.getContext('2d');
      b.clearRect(0, 0, w, h);
      b.filter = 'blur(' + (r * w) / width / 2 + 'px)';
      b.drawImage(field, 0, 0);
      ctx.drawImage(blur, 0, 0, width, height);
    } else ctx.drawImage(field, 0, 0, width, height);
    ctx.restore();
    if (r) paint(noShadow(ctx, ctx.canvas), t, layer);
  };
}
