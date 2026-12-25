import { openAsBlob } from 'node:fs';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { randomUUID } from 'node:crypto';
import { native } from './native.mjs';
import { validate, outputs } from './common.mjs';

// One lease at a time. No pairing, credential discovery or remote runtime
// downloads. Only send credentials to the explicitly selected factory.
export async function work({
  base,
  token,
  once = false,
  render = native,
  heartbeatMs = 30000,
  worker = 'astra-' + randomUUID(),
  signal,
}) {
  const url = new URL(base);
  if (
    url.protocol !== 'https:' &&
    !(url.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname))
  )
    throw new Error('Use HTTPS or loopback');
  if (!token?.trim()) throw new Error('Set ORFEO_RENDER_TOKEN or supply a token file');
  if (url.search || url.hash || url.username || url.password) throw new Error('Use a plain factory URL');
  const prefix = url.href.replace(/\/$/, '') + '/render/';
  async function request(method, endpoint, { body, progress, stop = signal } = {}) {
    const target = new URL(prefix + endpoint);
    target.searchParams.set('worker', worker);
    if (progress !== undefined) target.searchParams.set('progress', progress.toFixed(4));
    const deadline = AbortSignal.timeout(endpoint.endsWith('/heartbeat') ? 15000 : 120000);
    const response = await fetch(target, {
      method,
      body,
      redirect: 'error',
      signal: stop ? AbortSignal.any([stop, deadline]) : deadline,
      headers: {
        Authorization: 'Bearer ' + token.trim(),
        ...(typeof body === 'string' ? { 'Content-Type': 'application/json' } : {}),
      },
    });
    if (!response.ok) {
      await response.body?.cancel();
      const error = new Error(method + ' ' + endpoint + ' HTTP ' + response.status);
      error.status = response.status;
      throw error;
    }
    return response;
  }

  async function handle(task) {
    if (!Number.isSafeInteger(task.id) || task.id <= 0) throw new Error('Bad task id');
    const root = 'tasks/' + task.id + '/';
    const dir = await mkdtemp(path.resolve('.work/claim-'));
    const lease = new AbortController();
    const stop = signal ? AbortSignal.any([signal, lease.signal]) : lease.signal;
    let progress = 0,
      beating;
    async function beat() {
      try {
        await (await request('POST', root + 'heartbeat', { progress, stop })).json();
      } catch (e) {
        if ([401, 403, 404, 409].includes(e.status)) lease.abort(e);
        else console.error('Heartbeat failed', e.message);
      }
    }
    const timer = setInterval(() => {
      if (!beating)
        beating = beat().finally(() => {
          beating = null;
        });
    }, heartbeatMs);
    let result;
    try {
      validate(task);
      await beat();
      stop.throwIfAborted();
      for (const file of task.files) {
        const res = await request('GET', root + 'files/' + encodeURIComponent(file), { stop });
        await writeFile(path.join(dir, file), res.body, { flag: 'wx', signal: stop });
      }
      const codec = await render(dir, task, dir, {
        signal: stop,
        onProgress: (p) => {
          progress = p;
        },
      });
      for (const file of outputs) {
        stop.throwIfAborted();
        const body = await openAsBlob(path.join(dir, file));
        await (await request('PUT', root + 'out/' + file, { body, stop })).json();
      }
      console.log('Uploaded task', task.id, codec);
      result = { ok: true };
    } catch (e) {
      if (e.status === 409) lease.abort(e);
      result = { ok: false, error: String(e.message).slice(0, 300) };
      console.error('Task', task.id, result.error);
    } finally {
      clearInterval(timer);
      await beating;
      await rm(dir, { recursive: true, force: true, maxRetries: 3 });
    }
    // Never convert a lost response to a successful /done into a second,
    // conflicting failure report. The server owns expiry and requeue.
    if (!stop.aborted) await (await request('POST', root + 'done', { body: JSON.stringify(result) })).json();
    return result.ok && !stop.aborted;
  }

  await mkdir('.work', { recursive: true });
  while (!signal?.aborted) {
    try {
      const { task } = await (await request('GET', 'next')).json();
      if (task) {
        const ok = await handle(task);
        if (once) return ok;
        continue;
      }
      if (once) return true;
    } catch (e) {
      if (once || [401, 403].includes(e.status)) throw e;
      console.error('Worker', e.message);
    }
    await sleep(10000, undefined, { signal });
  }
}
