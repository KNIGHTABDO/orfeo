// Knight's eyes and pen: one agy turn (Gemini, the same model as the brain) in a scratch folder holding the
// files he must look at (cover, rendered video). Returns the reply text; json() pulls the JSON out of it.
// agy is free (Antigravity), so the director and the critic never touch the paid Gemini API.
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { config } from './config.mjs';
import { NICE } from './gentle.mjs';
import { logger } from './log.mjs';
import { ffmpeg, probe } from './media.mjs';

const log = logger('agy');

const BLOCKED = /RESOURCE_EXHAUSTED|\b429\b|quota|rate.?limit|(?:usage|session|weekly|hour) limit|hit your (?:\w+ )?limit|authentication|not logged in|\/login|credentials/i;
let agyPausedUntil = 0, claudePausedUntil = 0;

/** ms to leave agy alone after this error, 0 when it isn't about quota or sign-in. At most an hour: asking again is cheap. */
export function blockedMs(message) {
  if (!BLOCKED.test(message)) return 0;
  const m = /resets? in ((?:\d+[dhms]\s*)+)/i.exec(message);
  if (!m) return 600_000;
  const unit = { d: 86400, h: 3600, m: 60, s: 1 };
  let s = 0;
  for (const [, n, u] of m[1].matchAll(/(\d+)([dhms])/gi)) s += n * unit[u.toLowerCase()];
  return Math.min(3600, s) * 1000;
}

/** Every model is out of quota or signed out. The job waits (see pipeline fail()) instead of going on unjudged. */
function limitError(cause) {
  const until = Math.min(...[agyPausedUntil, claudePausedUntil].filter((t) => t > Date.now()));
  return Object.assign(new Error(`every AI is at its limit: ${cause}`.slice(0, 400)),
    { aiLimitMs: Math.max(60_000, Number.isFinite(until) ? until - Date.now() : 600_000) });
}

/** In the container we are root but the sign-in files belong to the host user: run the CLIs as that user, or a token
 *  refresh leaves the files root-only and signs Knight's brain out. */
function cliOwner() {
  if (process.getuid?.() !== 0) return {};
  try {
    const { uid, gid } = fs.statSync(path.join(os.homedir(), '.gemini'));
    return uid ? { uid, gid } : {};
  } catch { return {}; }
}

function runCli(name, bin, args, { dir, timeoutMs, signal }) {
  const [cmd, ...pre] = NICE;
  return new Promise((resolve, reject) => {
    const p = spawn(cmd, [...pre, bin, ...args], { cwd: dir, stdio: ['ignore', 'pipe', 'pipe'], ...cliOwner() });
    let out = '', err = '';
    p.stdout.on('data', (d) => { out += d; });
    p.stderr.on('data', (d) => { err = (err + d).slice(-2000); });
    const kill = () => p.kill('SIGTERM');
    const timer = setTimeout(kill, timeoutMs);
    signal?.addEventListener('abort', kill, { once: true });
    const done = () => { clearTimeout(timer); signal?.removeEventListener('abort', kill); };
    p.on('error', (e) => { done(); reject(e); });
    p.on('close', (code) => {
      done();
      if (code === 0 && out.trim()) resolve(out.trim());
      else reject(new Error(`${name} exit ${code}: ${(err.trim() || out.trim()).slice(-600)}`));
    });
  });
}

/** Claude can't open videos, so it gets evenly spaced frames of each one. */
async function framesOf(dir, names, signal) {
  const notes = [];
  for (const name of names.filter((n) => n.endsWith('.mp4'))) {
    const base = name.replace(/\.mp4$/, '');
    const { duration } = await probe(path.join(dir, name));
    const count = 10, step = (duration || 10) / count;
    await ffmpeg(['-i', path.join(dir, name), '-vf', `fps=1/${step.toFixed(4)}`, '-frames:v', String(count), path.join(dir, `${base}-frame-%02d.jpg`)], { signal });
    notes.push(`${name}: look at ${base}-frame-01.jpg to ${base}-frame-${count}.jpg in order, ${step.toFixed(1)} s apart`);
  }
  return notes.length ? `\n\nYou can't play videos. Read these still frames instead and judge the motion from how they differ:\n${notes.join('\n')}` : '';
}

/** files: {name: absolutePath} copied into the scratch folder. Throws on timeout or an empty reply. */
export async function agyTurn(prompt, { files = {}, timeoutMs = config.agyTimeoutMinutes * 60_000, signal } = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'orfeo-agy-'));
  try {
    for (const [name, src] of Object.entries(files)) fs.copyFileSync(src, path.join(dir, name));
    const t0 = Date.now(), opts = { dir, timeoutMs, signal };
    const claudeReady = !!config.claude && fs.existsSync(config.claude);
    const own = () => {
      const { uid, gid } = cliOwner();
      if (uid) for (const f of [dir, ...fs.readdirSync(dir).map((n) => path.join(dir, n))]) fs.chownSync(f, uid, gid);
    };
    let text, by = 'agy';
    if (Date.now() >= agyPausedUntil || !claudeReady) {
      own();
      try {
        text = await runCli('agy', config.agy, ['-p', prompt, '--model', config.agyModel, '--dangerously-skip-permissions',
          '--print-timeout', `${Math.round(timeoutMs / 1000) - 10}s`], opts);
      } catch (e) {
        const pause = blockedMs(e.message);
        if (signal?.aborted || !pause) throw e;
        agyPausedUntil = Date.now() + pause;
        if (!claudeReady) throw limitError(e.message);
        log.warn(`agy unavailable, Claude takes over for ${Math.round(pause / 60_000)} min`, e.message);
      }
    }
    if (!text) {
      by = 'claude';
      if (Date.now() < claudePausedUntil) throw limitError('waiting for a reset');
      const extra = await framesOf(dir, Object.keys(files), signal);
      own();
      // It only has to look at the files in this folder and answer, so Read is the one tool it gets.
      const ask = () => runCli('claude', config.claude, ['-p', '--model', config.claudeModel, '--effort', config.claudeEffort,
        '--tools', 'Read', '--allowedTools', 'Read', '--no-session-persistence', '--', prompt + extra], opts);
      try {
        text = await ask();
        if (text.length < 300 && !text.includes('{') && blockedMs(text)) throw new Error(text);   // a limit notice, not an answer
      } catch (e) {
        const pause = blockedMs(e.message);
        if (signal?.aborted || !pause) throw e;
        claudePausedUntil = Date.now() + pause;
        throw limitError(e.message);
      }
    }
    log.info(`${by} turn ok in ${Math.round((Date.now() - t0) / 1000)} s`);
    return text;
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

/** The largest JSON object or array in a reply (models wrap it in prose or ``` fences). */
export function json(text) {
  const s = String(text).replace(/```(?:json)?/g, '');
  let best = null, bestLen = 0;
  for (let i = 0; i < s.length; i++) {
    if (s[i] !== '{' && s[i] !== '[') continue;
    let depth = 0, inStr = false, esc = false;
    for (let j = i; j < s.length; j++) {
      const c = s[j];
      if (inStr) { if (esc) esc = false; else if (c === '\\') esc = true; else if (c === '"') inStr = false; continue; }
      if (c === '"') inStr = true;
      else if (c === '{' || c === '[') depth++;
      else if ((c === '}' || c === ']') && --depth === 0) {
        if (j + 1 - i > bestLen) { try { best = JSON.parse(s.slice(i, j + 1)); bestLen = j + 1 - i; } catch {} }
        break;
      }
    }
  }
  if (best === null) throw new Error('the reply had no JSON');
  return best;
}
