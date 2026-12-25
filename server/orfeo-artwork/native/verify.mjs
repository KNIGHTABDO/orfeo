import { execFileSync, spawnSync } from 'node:child_process';
import { open } from 'node:fs/promises';
import { gentle, loadTask } from './common.mjs';
import assert from 'node:assert/strict';

gentle();
const ids = process.argv.slice(2);
if (!ids.length) throw new Error('Use verify.mjs 010 012 005');
for (const id of ids) {
  if (!/^\d+$/.test(id)) throw new Error('Invalid task id');
  const task = await loadTask('../bench/tasks/' + id);
  const base = '.work/native/' + id + '/';
  for (const name of ['square', 'tall', 'poster']) {
    const file = name + (name === 'poster' ? '.jpg' : '.mp4');
    const dst = base + file;
    const [s] = JSON.parse(
      execFileSync('ffprobe', ['-v', 'error', '-show_streams', '-of', 'json', dst], { windowsHide: true }),
    ).streams;
    assert.deepEqual([s.width, s.height], task.sizes[name === 'poster' ? 'square' : name]);
    if (name === 'poster') {
      assert.equal(s.codec_name, 'mjpeg');
      continue;
    }
    assert.deepEqual([s.codec_name, s.profile, s.pix_fmt], ['h264', 'High', 'yuv420p']);
    assert.equal(Number(s.nb_frames), Math.round(task.scene.loop * task.fps));
    const [n, d] = s.avg_frame_rate.split('/').map(Number);
    assert.equal(n / d, task.fps);
    const fd = await open(dst);
    try {
      // Walk top-level boxes so a matching byte string in the payload
      // cannot pass for a real MP4 header.
      let offset = 0;
      const header = Buffer.alloc(16);
      for (;;) {
        const { bytesRead } = await fd.read(header, 0, 16, offset);
        assert.ok(bytesRead >= 8, 'missing MP4 movie header');
        const box = header.toString('ascii', 4, 8);
        assert.notEqual(box, 'mdat', 'faststart');
        if (box === 'moov') break;
        const length = header.readUInt32BE();
        const bytes = length === 1 ? Number(header.readBigUInt64BE(8)) : length;
        assert.ok(Number.isSafeInteger(bytes) && bytes >= 8, 'bad MP4 box');
        offset += bytes;
      }
    } finally {
      await fd.close();
    }
    // Normalize range before measuring. Recent FFmpeg can tag the old
    // MJPEG -> x264 path as full-range even with -pix_fmt yuv420p.
    const ff = spawnSync(
      'ffmpeg',
      [
        '-nostats',
        '-threads',
        '1',
        '-i',
        '.work/chrome/' + id + '/' + file,
        '-threads',
        '1',
        '-i',
        dst,
        '-filter_complex_threads',
        '1',
        '-filter_complex',
        '[0:v]scale=out_range=limited,format=yuv420p[a];[a][1:v]ssim',
        '-f',
        'null',
        '-',
      ],
      { windowsHide: true, encoding: 'utf8' },
    );
    if (ff.status !== 0) throw new Error(ff.stderr);
    const score = ff.stderr.match(/All:([\d.]+)/);
    assert.ok(score, ff.stderr);
    console.log(id, name, s.nb_frames, score[1]);
  }
}
