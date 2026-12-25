import './setup.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { agyTurn } from '../src/agy.mjs';
import { config } from '../src/config.mjs';

const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'orfeo-limit-'));
const cli = (name, body) => {
  const f = path.join(dir, name);
  fs.writeFileSync(f, `#!/bin/sh\n${body}\n`, { mode: 0o755 });
  return f;
};
fs.chmodSync(dir, 0o755);

test('both models at their limit: the turn says how long to wait, and asks nobody until then', async () => {
  config.agy = cli('agy', 'echo "RESOURCE_EXHAUSTED (code 429) Resets in 20m0s." >&2; exit 3');
  config.claude = cli('claude', `echo x >> ${dir}/asked; echo "You've hit your session limit"`);
  fs.writeFileSync(path.join(dir, 'asked'), ''); fs.chmodSync(path.join(dir, 'asked'), 0o666);
  for (let i = 0; i < 2; i++) {
    await assert.rejects(agyTurn('hi'), (e) => e.aiLimitMs >= 60_000 && e.aiLimitMs <= 1_200_000);
  }
  assert.equal(fs.readFileSync(path.join(dir, 'asked'), 'utf8').trim().split('\n').length, 1);
});
